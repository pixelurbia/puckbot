import discord
from config import ALLOWED_ROLE_ID


def can_manage_teams(interaction: discord.Interaction) -> bool:
    """True if the user is an admin, server owner, or has the designated role."""
    member = interaction.user
    if not isinstance(member, discord.Member):
        return False
    if interaction.guild and member.id == interaction.guild.owner_id:
        return True
    if member.guild_permissions.administrator:
        return True
    return ALLOWED_ROLE_ID is not None and any(role.id == ALLOWED_ROLE_ID for role in member.roles)
