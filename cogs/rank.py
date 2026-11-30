from __future__ import annotations

import asyncio
import io
import logging

import discord
from discord import app_commands
from discord.ext import commands

import graphics
from state import BotState

log = logging.getLogger(__name__)


class Rank(commands.Cog):
    def __init__(self, bot: commands.Bot, state: BotState):
        self.bot = bot
        self.state = state

    @app_commands.command(name="rank", description="Show the current standings for both conferences")
    async def rank(self, interaction: discord.Interaction):
        await interaction.response.defer(thinking=True)
        cards = self.bot.get_cog("GameCards")
        rows = await cards.standings() if cards else None
        if not rows:
            await interaction.followup.send("Couldn't get the standings from the NHL right now. Try again in a minute.")
            return
        now = discord.utils.utcnow()
        png = await asyncio.to_thread(graphics.conference_standings, rows, set(self.state.watched_teams), now)
        if png is None:
            await interaction.followup.send("The NHL didn't send any standings. Try again in a minute.")
            return
        view = discord.ui.LayoutView(timeout=None)
        view.add_item(discord.ui.Container(
            discord.ui.MediaGallery(discord.MediaGalleryItem(
                "attachment://standings.png", description="NHL standings for the Eastern and Western conferences")),
            discord.ui.TextDisplay(f"-# Watched teams highlighted · as of <t:{int(now.timestamp())}:R>"),
            accent_colour=0x1F4E79,
        ))
        await interaction.followup.send(view=view, files=[discord.File(io.BytesIO(png), filename="standings.png")])
