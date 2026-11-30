import logging
from datetime import date

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from nhl import ScheduledGame, get_team_schedule
from teams import TEAM_CITY, TEAM_NAMES, VENUE_CITY, resolve_team, team_autocomplete, unknown_team_message

log = logging.getLogger(__name__)

COUNT = 5
SEASON_TYPES = {2, 3}   # regular season + playoffs; preseason is skipped
DONE_STATES = {"FINAL", "OFF"}
LIVE_STATES = {"LIVE", "CRIT"}


def _date(g: ScheduledGame) -> str:
    d = date.fromisoformat(g.date)
    return f"{d:%a, %b} {d.day}"


def _location(g: ScheduledGame) -> str:
    if g.venue in VENUE_CITY:
        return VENUE_CITY[g.venue]
    if g.neutral_site or g.home_abbrev not in TEAM_CITY:
        return g.venue
    return TEAM_CITY[g.home_abbrev]


def _opponent(g: ScheduledGame, team: str) -> str:
    return g.away_abbrev if g.home_abbrev == team else g.home_abbrev


def _result(g: ScheduledGame, team: str) -> str:
    us, them = (g.home_score, g.away_score) if g.home_abbrev == team else (g.away_score, g.home_score)
    if us is None or them is None:
        return ""
    suffix = f" {g.last_period_type}" if g.last_period_type in ("OT", "SO") else ""
    return f"**{'W' if us > them else 'L'} {us}–{them}{suffix}** - "


def schedule_line(g: ScheduledGame, team: str, past: bool) -> str:
    matchup = f"{team} vs {_opponent(g, team)}"
    if past:
        return f"{_result(g, team)}{matchup} - {_date(g)} - {_location(g)}"
    return f"{matchup} - {_date(g)} <t:{int(g.start_utc.timestamp())}:t> - {_location(g)}"


class Games(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="games", description="Show a team's last 5 and next 5 games")
    @app_commands.describe(team="Start typing a team name or city")
    @app_commands.autocomplete(team=team_autocomplete)
    async def games(self, interaction: discord.Interaction, team: str):
        abbrev = resolve_team(team)
        if abbrev is None:
            await interaction.response.send_message(unknown_team_message(team), ephemeral=True)
            return

        await interaction.response.defer()
        try:
            async with aiohttp.ClientSession() as session:
                schedule = await get_team_schedule(session, abbrev)
        except Exception:
            log.exception("Failed to fetch schedule for %s", abbrev)
            await interaction.followup.send("Couldn't reach the NHL schedule right now. Try again in a minute.")
            return

        season = [g for g in schedule if g.game_type in SEASON_TYPES]
        past = [g for g in season if g.state in DONE_STATES][-COUNT:]
        live = [g for g in season if g.state in LIVE_STATES]
        upcoming = [g for g in season if g.state not in DONE_STATES | LIVE_STATES][:COUNT]

        embed = discord.Embed(title=f"🏒  {TEAM_NAMES[abbrev]}", color=0x1F4E79)
        if live:
            embed.add_field(
                name="Live now",
                value="\n".join(f"{abbrev} vs {_opponent(g, abbrev)} - {_location(g)}" for g in live),
                inline=False,
            )
        embed.add_field(
            name=f"Last {len(past)} games" if past else "Last games",
            value="\n".join(schedule_line(g, abbrev, past=True) for g in reversed(past)) or "No games played yet this season.",
            inline=False,
        )
        embed.add_field(
            name=f"Next {len(upcoming)} games" if upcoming else "Next games",
            value="\n".join(schedule_line(g, abbrev, past=False) for g in upcoming) or "No more games scheduled this season.",
            inline=False,
        )
        embed.set_footer(text="Regular season & playoffs · start times shown in your local time")
        await interaction.followup.send(embed=embed)
