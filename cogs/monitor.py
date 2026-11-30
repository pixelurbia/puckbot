import asyncio
import logging
import aiohttp
import discord
from discord.ext import commands, tasks

from config import SCORES_CHANNEL_ID
from state import BotState
from cards import ping_line
from nhl import get_scores, LiveGame, TeamInfo

log = logging.getLogger(__name__)

LIVE_STATES = {"LIVE", "CRIT"}
FINAL_STATES = {"FINAL", "OFF"}

POLL_ACTIVE = 30    # seconds — during live games
POLL_IDLE = 300     # seconds — no games active or warming up (check every 5 min)


class Monitor(commands.Cog):
    def __init__(self, bot: commands.Bot, state: BotState):
        self.bot = bot
        self.state = state
        self.session: aiohttp.ClientSession | None = None
        self._fast_mode = True
        self._alerts: set[asyncio.Task] = set()
        self.poller.start()

    def cog_unload(self):
        self.poller.cancel()

    @tasks.loop(seconds=POLL_ACTIVE)
    async def poller(self):
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession()
        await self._check_scores()

    @poller.before_loop
    async def before_poller(self):
        await self.bot.wait_until_ready()

    async def _check_scores(self):
        try:
            games = await get_scores(self.session)
        except Exception:
            log.exception("Failed to fetch NHL scores")
            return

        channel = self.bot.get_channel(SCORES_CHANNEL_ID)
        if not channel:
            log.warning("Scores channel %s not found", SCORES_CHANNEL_ID)
            return

        any_live = False

        for game in games:
            # warmups count, so the puck drop alert goes out within 30 s of the game starting
            if game.state in LIVE_STATES or game.state == "PRE":
                any_live = True

            home_ab = game.home.abbrev
            away_ab = game.away.abbrev
            watching_home = home_ab in self.state.watched_teams
            watching_away = away_ab in self.state.watched_teams
            if not watching_home and not watching_away:
                continue

            cached = self.state.game_cache.get(game.game_id)

            if cached is None:
                # First time we've seen this game — seed the cache, no alert
                self.state.game_cache[game.game_id] = {
                    "home_score": game.home.score,
                    "away_score": game.away.score,
                    "state": game.state,
                    "period": game.period,
                }
                continue

            prev_home = cached["home_score"]
            prev_away = cached["away_score"]

            if game.state in LIVE_STATES and cached["state"] not in LIVE_STATES | FINAL_STATES:
                await self._post_puck_drop(channel, game)

            # Only check for goals when the game is actually in progress or just finished
            if game.state in LIVE_STATES | FINAL_STATES:
                if watching_home and game.home.score > prev_home:
                    self._alert(self._post_goal(channel, game, game.home, game.home.score, game.away.score))
                if watching_away and game.away.score > prev_away:
                    self._alert(self._post_goal(channel, game, game.away, game.home.score, game.away.score))

            # each new overtime period (playoffs can have several); shootouts are period type SO and skipped
            if (game.state in LIVE_STATES and game.period_type == "OT"
                    and game.period > cached.get("period", game.period)):
                self._alert(self._post_overtime(channel, game))

            if game.state in FINAL_STATES and cached["state"] in LIVE_STATES and game.home.score != game.away.score:
                self._alert(self._post_final(channel, game))

            self.state.game_cache[game.game_id] = {
                "home_score": game.home.score,
                "away_score": game.away.score,
                "state": game.state,
                "period": game.period,
            }

        # Throttle polling when no games are live
        if any_live and not self._fast_mode:
            self._fast_mode = True
            self.poller.change_interval(seconds=POLL_ACTIVE)
        elif not any_live and self._fast_mode:
            self._fast_mode = False
            self.poller.change_interval(seconds=POLL_IDLE)

    def _alert(self, coro):
        # goal alerts can wait a couple of minutes for the NHL's details, so they run beside the poller
        task = asyncio.create_task(coro)
        self._alerts.add(task)
        task.add_done_callback(self._alerts.discard)

    def _cards(self):
        return self.bot.get_cog("GameCards")

    async def _post_puck_drop(self, channel: discord.abc.Messageable, game: LiveGame):
        cog = self._cards()
        try:
            if cog:
                await cog.post_puck_drop(channel, game.game_id)
                return
        except Exception:
            log.exception("Failed to post the puck drop alert for game %s", game.game_id)
        ping = ping_line(self.state.followers_of(game.away.abbrev, game.home.abbrev))
        await channel.send(f"🏒  **{game.away.name} at {game.home.name}** is underway" + (f"\n{ping}" if ping else ""))

    async def _post_goal(
        self,
        channel: discord.abc.Messageable,
        game: LiveGame,
        scoring_team: TeamInfo,
        home_score: int,
        away_score: int,
    ):
        cog = self._cards()
        try:
            if cog and await cog.post_goal_alert(channel, game.game_id, scoring_team.abbrev, away_score, home_score):
                return
        except Exception:
            log.exception("Failed to post the goal alert for game %s", game.game_id)
        # Fallback plain message if neither NHL feed has the goal yet
        score_line = f"{game.away.abbrev}  {game.away.score}  —  {game.home.score}  {game.home.abbrev}"
        await channel.send(
            f"🚨  **GOAL — {scoring_team.name}**\n```{score_line}```"
            + (f"\n{ping}" if (ping := ping_line(self.state.followers_of(scoring_team.abbrev))) else "")
        )

    async def _post_final(self, channel: discord.abc.Messageable, game: LiveGame):
        # let any goal alerts still waiting on the NHL's details go out first
        pending = [t for t in self._alerts if t is not asyncio.current_task()]
        if pending:
            await asyncio.wait(pending, timeout=180)
        cog = self._cards()
        try:
            if cog:
                await cog.post_final(channel, game.game_id, game.away.score, game.home.score)
                return
        except Exception:
            log.exception("Failed to post the final alert for game %s", game.game_id)
        winner = game.away if game.away.score > game.home.score else game.home
        score_line = f"{game.away.abbrev}  {game.away.score}  —  {game.home.score}  {game.home.abbrev}"
        ping = ping_line(self.state.followers_of(winner.abbrev))
        await channel.send(f"🏁  **FINAL — {winner.name} win**\n```{score_line}```" + (f"\n{ping}" if ping else ""))

    async def _post_overtime(self, channel: discord.abc.Messageable, game: LiveGame):
        cog = self._cards()
        try:
            if cog:
                await cog.post_overtime(channel, game.game_id, game.away.score, game.home.score, game.period)
                return
        except Exception:
            log.exception("Failed to post the overtime alert for game %s", game.game_id)
        ping = ping_line(self.state.followers_of(game.away.abbrev, game.home.abbrev))
        await channel.send(
            f"⏱️  **FREE HOCKEY!**  {game.away.abbrev} {game.away.score} – {game.home.score} {game.home.abbrev} heads to overtime"
            + (f"\n{ping}" if ping else "")
        )
