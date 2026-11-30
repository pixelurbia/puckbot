import asyncio
import logging
import discord
from discord.ext import commands

from config import CONFIG_PATH, DISCORD_TOKEN, SCORES_CHANNEL_ID
from state import BotState
from cogs.subscriptions import Subscriptions
from cogs.monitor import Monitor
from cogs.games import Games
from cogs.score import Score
from cogs.gamecard import GameCards
from cogs.rank import Rank

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger(__name__)

intents = discord.Intents.default()
intents.guilds = True

bot = commands.Bot(command_prefix="!", intents=intents)
state = BotState()


@bot.event
async def on_ready():
    log.info("PuckBot online as %s (ID %s)", bot.user, bot.user.id)
    try:
        synced = await bot.tree.sync()
        log.info("Synced %d slash command(s)", len(synced))
    except Exception:
        log.exception("Failed to sync slash commands")


async def main():
    if not DISCORD_TOKEN:
        raise SystemExit("DISCORD_TOKEN is not set. Copy .env.example to .env and add your bot token.")
    if not SCORES_CHANNEL_ID:
        raise SystemExit(f"channel_id is not set in {CONFIG_PATH}. Copy config.example.yaml to config.yaml and fill it in.")
    async with bot:
        await bot.add_cog(Subscriptions(bot, state))
        await bot.add_cog(Monitor(bot, state))
        await bot.add_cog(Games(bot))
        await bot.add_cog(GameCards(bot, state))
        await bot.add_cog(Score(bot))
        await bot.add_cog(Rank(bot, state))
        await bot.start(DISCORD_TOKEN)


asyncio.run(main())
