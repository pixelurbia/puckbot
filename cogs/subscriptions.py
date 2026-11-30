import discord
from discord import app_commands
from discord.ext import commands

from permissions import can_manage_teams
from state import BotState
from teams import TEAM_NAMES, resolve_team, team_autocomplete, team_choices, unknown_team_message

NO_PERMISSION = (
    "You need the designated role, admin permissions, or be the server owner to manage the watch list."
)


class Subscriptions(commands.Cog):
    def __init__(self, bot: commands.Bot, state: BotState):
        self.bot = bot
        self.state = state

    @app_commands.command(name="add", description="Add a team to the goal-alert watch list")
    @app_commands.describe(team="Start typing a team name or city")
    @app_commands.autocomplete(team=team_autocomplete)
    async def add(self, interaction: discord.Interaction, team: str):
        if not can_manage_teams(interaction):
            await interaction.response.send_message(NO_PERMISSION, ephemeral=True)
            return

        abbrev = resolve_team(team)
        if abbrev is None:
            await interaction.response.send_message(unknown_team_message(team), ephemeral=True)
            return

        full_name = TEAM_NAMES[abbrev]
        # whoever adds a team wants its alerts, so they follow it too
        followed = self.state.follow(abbrev, interaction.user.id)
        note = f"\n-# 🔔 You'll be tagged on {full_name} alerts. `/unfollow` to stop." if followed else ""
        if self.state.add_team(abbrev):
            await interaction.response.send_message(f"✅ Now watching **{full_name}** (`{abbrev}`).{note}")
        else:
            await interaction.response.send_message(f"**{full_name}** is already on the watch list.{note}", ephemeral=True)

    @app_commands.command(name="remove", description="Remove a team from the goal-alert watch list")
    @app_commands.describe(team="Pick a team from the watch list")
    async def remove(self, interaction: discord.Interaction, team: str):
        if not can_manage_teams(interaction):
            await interaction.response.send_message(NO_PERMISSION, ephemeral=True)
            return

        abbrev = resolve_team(team, self.state.watched_teams)
        if abbrev is None:
            await interaction.response.send_message(
                f"`{team}` isn't on the watch list. Use `/teams` to see who's being watched.", ephemeral=True
            )
            return

        self.state.remove_team(abbrev)
        await interaction.response.send_message(f"✅ Removed **{TEAM_NAMES[abbrev]}** (`{abbrev}`) from the watch list.")

    @remove.autocomplete("team")
    async def remove_autocomplete(self, interaction: discord.Interaction, current: str):
        return team_choices(current, self.state.watched_teams)

    @app_commands.command(name="teams", description="Show all currently watched teams")
    async def teams(self, interaction: discord.Interaction):
        if not self.state.watched_teams:
            await interaction.response.send_message("No teams are being watched yet. Use `/add` to add one.")
            return
        lines = []
        for t in sorted(self.state.watched_teams):
            n = len(self.state.followers.get(t, ()))
            lines.append(f"**{TEAM_NAMES.get(t, t)}** (`{t}`)" + (f" · {n} follower{'s' if n != 1 else ''}" if n else ""))
        await interaction.response.send_message("**Currently watching:**\n" + "\n".join(lines))

    # ---- personal follows: anyone can follow a team to be tagged on its alerts

    @app_commands.command(name="follow", description="Get tagged when a team has a puck drop or goal alert")
    @app_commands.describe(team="Start typing a team name or city")
    @app_commands.autocomplete(team=team_autocomplete)
    async def follow(self, interaction: discord.Interaction, team: str):
        abbrev = resolve_team(team)
        if abbrev is None:
            await interaction.response.send_message(unknown_team_message(team), ephemeral=True)
            return
        full_name = TEAM_NAMES[abbrev]
        if not self.state.follow(abbrev, interaction.user.id):
            await interaction.response.send_message(f"You already follow **{full_name}**.", ephemeral=True)
            return
        msg = f"🔔 You'll be tagged on **{full_name}** puck drops and goals."
        if abbrev not in self.state.watched_teams:
            msg += (f"\n-# {full_name} isn't on the watch list, so you'll only be tagged when they play a watched "
                    "team's game. Ask a mod to `/add` them for every game.")
        await interaction.response.send_message(msg, ephemeral=True)

    @app_commands.command(name="unfollow", description="Stop getting tagged for a team")
    @app_commands.describe(team="Pick one of the teams you follow")
    async def unfollow(self, interaction: discord.Interaction, team: str):
        mine = self.state.followed_by(interaction.user.id)
        abbrev = resolve_team(team, mine) if mine else None
        if abbrev is None or not self.state.unfollow(abbrev, interaction.user.id):
            await interaction.response.send_message(
                f"You don't follow `{team}`. Use `/following` to see your teams.", ephemeral=True
            )
            return
        await interaction.response.send_message(f"🔕 You won't be tagged for **{TEAM_NAMES[abbrev]}** anymore.", ephemeral=True)

    @unfollow.autocomplete("team")
    async def unfollow_autocomplete(self, interaction: discord.Interaction, current: str):
        return team_choices(current, self.state.followed_by(interaction.user.id))

    @app_commands.command(name="following", description="Show the teams you get tagged for")
    async def following(self, interaction: discord.Interaction):
        mine = sorted(self.state.followed_by(interaction.user.id), key=lambda t: TEAM_NAMES.get(t, t))
        if not mine:
            await interaction.response.send_message("You don't follow any teams yet. Use `/follow` to pick one.", ephemeral=True)
            return
        lines = [
            f"**{TEAM_NAMES.get(t, t)}** (`{t}`)" + ("" if t in self.state.watched_teams else " · not on the watch list")
            for t in mine
        ]
        await interaction.response.send_message("**You're tagged for:**\n" + "\n".join(lines), ephemeral=True)
