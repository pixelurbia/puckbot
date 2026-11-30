from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from cogs.games import DONE_STATES, LIVE_STATES, SEASON_TYPES, _date, _opponent
from nhl import ScheduledGame
from teams import TEAM_NAMES, resolve_team, team_autocomplete, unknown_team_message

log = logging.getLogger(__name__)

PREGAME_WINDOW = timedelta(hours=3)


def default_game(schedule: list[ScheduledGame]) -> Optional[ScheduledGame]:
    """Live game, else one starting within 3 hours, else the last final, else the next game."""
    now = datetime.now(timezone.utc)
    live = [g for g in schedule if g.state in LIVE_STATES]
    if live:
        return live[0]
    upcoming = [g for g in schedule if g.state not in DONE_STATES]
    if upcoming and upcoming[0].start_utc - now <= PREGAME_WINDOW:
        return upcoming[0]
    done = [g for g in schedule if g.state in DONE_STATES]
    if done:
        return done[-1]
    return upcoming[0] if upcoming else None


def game_label(g: ScheduledGame, team: str) -> str:
    matchup = f"{team} vs {_opponent(g, team)}"
    if g.state in LIVE_STATES:
        return f"LIVE · {matchup}"
    if g.state in DONE_STATES and g.home_score is not None and g.away_score is not None:
        us, them = (g.home_score, g.away_score) if g.home_abbrev == team else (g.away_score, g.home_score)
        suffix = f" {g.last_period_type}" if g.last_period_type in ("OT", "SO") else ""
        return f"{_date(g)} · {matchup} · {'W' if us > them else 'L'} {us}–{them}{suffix}"
    return f"{_date(g)} · {matchup} · upcoming"


class Score(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @property
    def cards(self):
        return self.bot.get_cog("GameCards")

    @app_commands.command(name="score", description="Post a live game card for a team's current, next or recent game")
    @app_commands.describe(team="Start typing a team name or city", game="Pick a specific game (defaults to the live or most relevant one)")
    @app_commands.autocomplete(team=team_autocomplete)
    async def score(self, interaction: discord.Interaction, team: str, game: Optional[str] = None):
        abbrev = resolve_team(team)
        if abbrev is None:
            await interaction.response.send_message(unknown_team_message(team), ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            schedule = [g for g in await self.cards.schedule(abbrev) if g.game_type in SEASON_TYPES]
        except Exception:
            log.exception("Failed to fetch schedule for %s", abbrev)
            await interaction.followup.send("Couldn't reach the NHL schedule right now. Try again in a minute.", ephemeral=True)
            return

        if game:
            chosen = next((g for g in schedule if str(g.game_id) == game), None)
            if chosen is None:
                await interaction.followup.send("Pick a game from the list, or leave `game` empty.", ephemeral=True)
                return
        else:
            chosen = default_game(schedule)
            if chosen is None:
                await interaction.followup.send(f"**{TEAM_NAMES[abbrev]}** have no games this season yet.", ephemeral=True)
                return

        existing = self.cards.existing_card(chosen.game_id, interaction.channel_id)
        if existing:
            link = f"https://discord.com/channels/{interaction.guild_id or '@me'}/{interaction.channel_id}/{existing}"
            await interaction.followup.send(f"This game already has a live card here: {link}", ephemeral=True)
            return

        try:
            await self.cards.post_card(interaction.channel, chosen.game_id)
        except discord.Forbidden:
            await interaction.followup.send("I don't have permission to post in this channel.", ephemeral=True)
            return
        except Exception:
            log.exception("Failed to post card for game %s", chosen.game_id)
            await interaction.followup.send("Couldn't reach the NHL right now. Try again in a minute.", ephemeral=True)
            return
        await interaction.delete_original_response()

    @score.autocomplete("game")
    async def game_autocomplete(self, interaction: discord.Interaction, current: str):
        abbrev = resolve_team(interaction.namespace.team or "")
        if abbrev is None:
            return []
        try:
            schedule = [g for g in await self.cards.schedule(abbrev) if g.game_type in SEASON_TYPES]
        except Exception:
            return []
        live = [g for g in schedule if g.state in LIVE_STATES]
        upcoming = [g for g in schedule if g.state not in DONE_STATES | LIVE_STATES][:5]
        recent = [g for g in schedule if g.state in DONE_STATES][-15:][::-1]
        q = current.lower().strip()
        choices = []
        for g in live + upcoming + recent:
            label = game_label(g, abbrev)
            if q in label.lower():
                choices.append(app_commands.Choice(name=label[:100], value=str(g.game_id)))
        return choices[:25]
