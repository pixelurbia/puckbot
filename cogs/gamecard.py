from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import io
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import aiohttp
import discord
from discord.ext import commands, tasks

import cards
import graphics
import shotmap
from config import AUTOPOST_HOUR, SCORES_CHANNEL_ID, TIMEZONE
from nhl import (GameCard, ScheduledGame, ScoringPlay, Standing, get_game_card, get_goal_details,
                 get_standings, get_team_schedule)
from state import BotState
from teams import TEAM_NAMES

log = logging.getLogger(__name__)

SEASON_TYPES = {2, 3}
PUCK_DROP_EARLY = 60     # seconds before the scheduled start to begin watching for puck drop
GIVE_UP_AFTER = timedelta(hours=8)
SCHEDULE_TTL = 900
STANDINGS_TTL = 600
EMOJI_PREFIX = "nhl_"
GOAL_RETRIES = (0, 8, 15, 20, 30, 45)  # seconds between looks for a goal's details, about 2 min in all


def _digest(*parts) -> str:
    return hashlib.sha1(repr(parts).encode()).hexdigest()


class KeptImage:
    """An image already on the message; sending its id back on an edit keeps it without re-uploading."""

    def __init__(self, attachment_id: int, filename: str):
        self.id = attachment_id
        self.filename = filename

    def to_dict(self) -> dict:
        return {"id": self.id, "filename": self.filename}


def _media_ids(components) -> dict[str, int]:
    # Components V2 messages leave message.attachments empty; the ids live on the media gallery items
    found = {}
    for comp in components or []:
        for item in getattr(comp, "items", None) or []:
            media = getattr(item, "media", None)
            if media is not None and media.attachment_id:
                found[media.url.split("?", 1)[0].rsplit("/", 1)[-1]] = media.attachment_id
        found.update(_media_ids(getattr(comp, "children", None)))
    return found


class GameCards(commands.Cog):
    def __init__(self, bot: commands.Bot, state: BotState):
        self.bot = bot
        self.state = state
        self.session: Optional[aiohttp.ClientSession] = None
        self.emojis: dict[str, str] = {}
        self._cards: dict[int, tuple[float, GameCard]] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        self._schedules: dict[str, tuple[float, list[ScheduledGame]]] = {}
        self._standings: Optional[tuple[float, list[Standing]]] = None
        self._images: dict[tuple[int, str], tuple[str, bytes]] = {}       # (game, slot) -> (input key, png)
        self._uploaded: dict[int, dict[str, tuple[str, KeptImage]]] = {}  # message -> slot -> (key, image)
        self._rendered: dict[int, str] = {}
        self._next_edit: dict[int, float] = {}

    async def cog_load(self):
        self.session = aiohttp.ClientSession()
        self.updater.start()
        self.autoposter.start()

    async def cog_unload(self):
        self.updater.cancel()
        self.autoposter.cancel()
        if self.session:
            await self.session.close()

    # ---- data, cached so every card for a game shares one fetch

    async def card(self, game_id: int, max_age: float = 25) -> GameCard:
        lock = self._locks.setdefault(game_id, asyncio.Lock())
        async with lock:
            cached = self._cards.get(game_id)
            if cached and time.monotonic() - cached[0] <= max_age:
                return cached[1]
            card = await get_game_card(self.session, game_id)
            self._cards[game_id] = (time.monotonic(), card)
            return card

    async def schedule(self, abbrev: str) -> list[ScheduledGame]:
        cached = self._schedules.get(abbrev)
        if cached and time.monotonic() - cached[0] <= SCHEDULE_TTL:
            return cached[1]
        games = await get_team_schedule(self.session, abbrev)
        self._schedules[abbrev] = (time.monotonic(), games)
        return games

    async def standings(self) -> Optional[list[Standing]]:
        if self._standings and time.monotonic() - self._standings[0] <= STANDINGS_TTL:
            return self._standings[1]
        try:
            rows = await get_standings(self.session)
        except Exception:
            log.exception("Failed to fetch standings; the card goes out without them")
            return self._standings[1] if self._standings else None
        self._standings = (time.monotonic(), rows)
        return rows

    # ---- team logo emoji, uploaded once to the bot's own application

    async def ensure_emojis(self):
        try:
            existing = {e.name: e for e in await self.bot.fetch_application_emojis()}
            for abbrev in sorted(TEAM_NAMES):
                name = f"{EMOJI_PREFIX}{abbrev}"
                emoji = existing.get(name)
                if emoji is None:
                    png = graphics.logo_png(abbrev)
                    if png is None:
                        continue
                    emoji = await self.bot.create_application_emoji(name=name, image=png)
                    log.info("Uploaded team emoji %s", name)
                self.emojis[abbrev] = str(emoji)
        except Exception:
            log.exception("Couldn't set up team logo emoji; cards will use plain team codes")

    # ---- rendering

    def _draw(self, card: GameCard, standings: Optional[list[Standing]]) -> dict[str, tuple[str, bytes]]:
        """Images for the card, re-drawn only when what they show has changed."""
        wanted: dict[str, tuple[str, object]] = {
            "scoreboard": (_digest(card.state, card.period, card.period_type, card.clock, card.in_intermission,
                                   card.away_score, card.home_score, card.situation, card.stats.get("sog"),
                                   card.stats.get("powerPlay"), card.away_record, card.home_record, card.tv,
                                   card.venue, card.series, card.start_utc),
                           graphics.scoreboard),
        }
        if not cards.is_pregame(card):
            wanted["tape"] = (_digest(card.state, card.period, card.away_score, card.home_score, sorted(card.stats.items()), len(card.shots)), graphics.tape)
            if card.shots:
                wanted["shotmap"] = (_digest(len(card.shots), card.shots[-1]), shotmap.render)
        if standings:
            wanted["standings"] = (_digest(standings), lambda c: graphics.standings(c, standings))

        out = {}
        for slot, (key, draw) in wanted.items():
            cached = self._images.get((card.game_id, slot))
            if cached and cached[0] == key:
                out[slot] = cached
                continue
            png = draw(card)
            if png:
                self._images[(card.game_id, slot)] = (key, png)
                out[slot] = (key, png)
        return out

    async def _render(self, card: GameCard):
        standings = await self.standings()
        images = await asyncio.to_thread(self._draw, card, standings)
        text = cards.sections(card, self.emojis)
        key = json.dumps({"text": text, "images": {s: k for s, (k, _) in images.items()}}, sort_keys=True)
        view = cards.layout(card, text, set(images), discord.utils.utcnow())
        return view, images, key

    def _attachments(self, message_id: Optional[int], images: dict[str, tuple[str, bytes]]) -> list:
        """Reuse images Discord already has for this message; upload only the ones that changed."""
        kept = self._uploaded.get(message_id, {}) if message_id else {}
        out, fresh = [], []
        for slot, (key, png) in images.items():
            prev = kept.get(slot)
            if prev and prev[0] == key:
                out.append(prev[1])
            else:
                out.append(discord.File(io.BytesIO(png), filename=f"{slot}.png"))
                fresh.append(slot)
        if message_id and fresh:
            log.debug("Card %s: uploading %s, keeping %s", message_id, fresh, sorted(set(images) - set(fresh)))
        return out

    def _remember(self, message: discord.Message, images: dict[str, tuple[str, bytes]]):
        ids = _media_ids(message.components)
        ids.update({a.filename: a.id for a in message.attachments})
        self._uploaded[message.id] = {
            slot: (images[slot][0], KeptImage(ids[f"{slot}.png"], f"{slot}.png"))
            for slot in images if f"{slot}.png" in ids
        }
        if len(self._uploaded[message.id]) < len(images):
            log.warning("Card %s: couldn't find ids for %s; they'll be uploaded again next edit",
                        message.id, sorted(set(images) - set(self._uploaded[message.id])))

    # ---- posting and editing

    def existing_card(self, game_id: int, channel_id: int) -> Optional[int]:
        for ch, msg in self.state.cards.get(game_id, []):
            if ch == channel_id:
                return msg
        return None

    async def post_card(self, channel: discord.abc.Messageable, game_id: int,
                        ping: Optional[str] = None) -> discord.Message:
        card = await self.card(game_id, max_age=0)
        view, images, _ = await self._render(card)
        if ping:
            # only on the first post: mentions notify when sent, and later edits drop the line
            view.add_item(discord.ui.TextDisplay(ping))
        message = await channel.send(view=view, files=self._attachments(None, images))
        self._remember(message, images)
        if card.state != "OFF":
            self.state.add_card(game_id, message.channel.id, message.id)
        return message

    def _forget(self, game_id: int):
        for _, message_id in self.state.cards.get(game_id, []):
            self._uploaded.pop(message_id, None)
        self.state.drop_card(game_id)
        for cache in (self._cards, self._locks, self._rendered, self._next_edit):
            cache.pop(game_id, None)
        for slot in cards.SLOTS:
            self._images.pop((game_id, slot), None)

    async def _edit_all(self, card: GameCard):
        view, images, key = await self._render(card)
        if self._rendered.get(card.game_id) == key:
            return
        for channel_id, message_id in list(self.state.cards.get(card.game_id, [])):
            channel = self.bot.get_channel(channel_id)
            try:
                if channel is None:
                    channel = await self.bot.fetch_channel(channel_id)
                message = await channel.get_partial_message(message_id).edit(
                    view=view, attachments=self._attachments(message_id, images),
                )
                self._remember(message, images)
            except (discord.NotFound, discord.Forbidden):
                log.info("Card %s in channel %s is gone or not editable; dropping it", message_id, channel_id)
                self.state.drop_message(card.game_id, channel_id, message_id)
                self._uploaded.pop(message_id, None)
            except discord.HTTPException:
                log.exception("Failed to edit card %s", message_id)
                return
        self._rendered[card.game_id] = key

    # ---- alerts (goal, puck drop): one-off posts with a drawn banner

    def card_url(self, game_id: int, channel: discord.abc.Messageable) -> Optional[str]:
        message_id = self.existing_card(game_id, channel.id)
        return channel.get_partial_message(message_id).jump_url if message_id else None

    async def _find_goal(self, game_id: int, team: str, away_score: int, home_score: int):
        """Wait for the goal to reach the game summary or the play-by-play; both can trail the scoreboard by a minute."""
        card = None
        for wait in GOAL_RETRIES:
            await asyncio.sleep(wait)
            card = await self.card(game_id, max_age=0)
            goal = cards.find_goal(card, team, away_score + home_score)
            if goal:
                return card, goal
            details = await get_goal_details(self.session, game_id, home_score, away_score)
            if details:
                return card, ScoringPlay(
                    team=team, scorer=details.scorer, goals_to_date=details.scorer_goals,
                    assists=[a for a in (details.assist1, details.assist2) if a],
                    period=details.period, period_type=details.period_type, time=details.time,
                    strength="", empty_net=details.empty_net, highlight_url=None,
                )
        return card, None

    async def post_goal_alert(self, channel, game_id: int, team: str, away_score: int, home_score: int) -> bool:
        """Post the GOAL! alert. False if neither NHL feed has the goal after GOAL_RETRIES."""
        card, goal = await self._find_goal(game_id, team, away_score, home_score)
        if goal is None:
            log.warning("Goal for %s in game %s never showed up in the game feeds", team, game_id)
            return False
        card = dataclasses.replace(card, away_score=away_score, home_score=home_score)
        png = await asyncio.to_thread(graphics.goal_banner, card, goal)
        ping = cards.ping_line(self.state.followers_of(team))
        view = cards.goal_alert(card, goal, self.emojis, self.card_url(game_id, channel), ping)
        await channel.send(view=view, files=[discord.File(io.BytesIO(png), filename="goal.png")])
        return True

    async def post_puck_drop(self, channel, game_id: int):
        card = await self.card(game_id, max_age=0)
        if not (card.away_record and card.home_record):
            # the game summary stops carrying records once the game starts
            records = {s.abbrev: s.record for s in await self.standings() or []}
            card = dataclasses.replace(card, away_record=card.away_record or records.get(card.away, ""),
                                       home_record=card.home_record or records.get(card.home, ""))
        ping = cards.ping_line(self.state.followers_of(card.away, card.home))
        if not self.existing_card(game_id, channel.id):
            # the live card is the puck drop announcement
            await self.post_card(channel, game_id, ping)
            log.info("Posted live card at puck drop for game %s (%s @ %s)", game_id, card.away, card.home)
            return
        # someone already put a live card up with /score; announce the start and link to it
        png = await asyncio.to_thread(graphics.scoreboard, card, True)
        view = cards.puck_drop_alert(card, self.emojis, self.card_url(game_id, channel), ping)
        await channel.send(view=view, files=[discord.File(io.BytesIO(png), filename="puckdrop.png")])

    async def post_game_day(self, channel, game_id: int):
        """The morning announcement: the pregame header graphic only."""
        card = await self.card(game_id, max_age=0)
        png = await asyncio.to_thread(graphics.scoreboard, card)
        await channel.send(view=cards.game_day(card), files=[discord.File(io.BytesIO(png), filename="gameday.png")])

    async def post_overtime(self, channel, game_id: int, away_score: int, home_score: int, period: int):
        """FREE HOCKEY! banner, tagging both teams' followers."""
        card = await self.card(game_id, max_age=0)
        card = dataclasses.replace(card, away_score=away_score, home_score=home_score)
        png = await asyncio.to_thread(graphics.ot_banner, card, period)
        ping = cards.ping_line(self.state.followers_of(card.away, card.home))
        view = cards.ot_alert(card, self.emojis, self.card_url(game_id, channel), ping)
        await channel.send(view=view, files=[discord.File(io.BytesIO(png), filename="overtime.png")])

    async def post_final(self, channel, game_id: int, away_score: int, home_score: int):
        """Final score alert, tagging the winning team's followers."""
        card = await self.card(game_id, max_age=0)
        # the game summary can trail the scoreboard; trust the scoreboard's final score
        card = dataclasses.replace(card, away_score=away_score, home_score=home_score,
                                   state=card.state if card.state in cards.DONE_STATES else "FINAL")
        winner = card.away if away_score > home_score else card.home
        png = await asyncio.to_thread(graphics.scoreboard, card)
        ping = cards.ping_line(self.state.followers_of(winner))
        view = cards.final_alert(card, self.emojis, self.card_url(game_id, channel), ping)
        await channel.send(view=view, files=[discord.File(io.BytesIO(png), filename="final.png")])

    @tasks.loop(seconds=30)
    async def updater(self):
        now = time.monotonic()
        utcnow = datetime.now(timezone.utc)
        for game_id in list(self.state.cards):
            if now < self._next_edit.get(game_id, 0):
                continue
            try:
                card = await self.card(game_id, max_age=0)
                # a pregame card stays as posted; its first edit is at puck drop
                if not cards.is_pregame(card):
                    await self._edit_all(card)
            except Exception:
                log.exception("Failed to update the card for game %s", game_id)
                continue
            until_start = (card.start_utc - utcnow).total_seconds() - PUCK_DROP_EARLY
            if card.state == "OFF" or utcnow - card.start_utc > GIVE_UP_AFTER:
                self._forget(game_id)
            elif cards.is_pregame(card) and until_start > 0:
                self._next_edit[game_id] = now + until_start
            else:
                self._next_edit.pop(game_id, None)

    @updater.before_loop
    async def before_updater(self):
        await self.bot.wait_until_ready()
        await self.ensure_emojis()

    @tasks.loop(minutes=1)
    async def autoposter(self):
        now = datetime.now(timezone.utc)
        local = now.astimezone(TIMEZONE)
        if local.hour < AUTOPOST_HOUR:
            return
        channel = self.bot.get_channel(SCORES_CHANNEL_ID)
        if channel is None:
            log.warning("Scores channel %s not found; skipping card auto-post", SCORES_CHANNEL_ID)
            return
        for team in sorted(self.state.watched_teams):
            try:
                games = await self.schedule(team)
            except Exception:
                log.exception("Failed to fetch schedule for %s", team)
                continue
            for g in games:
                if (
                    g.game_type not in SEASON_TYPES
                    or g.game_id in self.state.autoposted
                    or g.state in cards.DONE_STATES
                    or g.start_utc.astimezone(TIMEZONE).date() != local.date()
                    or now - g.start_utc > GIVE_UP_AFTER
                ):
                    continue
                self.state.mark_autoposted(g.game_id)
                if self.existing_card(g.game_id, channel.id):
                    continue
                try:
                    await self.post_game_day(channel, g.game_id)
                    log.info("Posted game day header for game %s", g.game_id)
                except Exception:
                    log.exception("Failed to post the game day header for game %s", g.game_id)

    @autoposter.before_loop
    async def before_autoposter(self):
        await self.bot.wait_until_ready()
