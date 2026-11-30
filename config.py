"""Settings for one Discord server, read from config.yaml (see config.example.yaml).

config.yaml is not checked in: it holds your server's channel and role IDs plus any
community extras such as team art and custom goal headlines.
"""
from __future__ import annotations

import os
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv

load_dotenv()

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.environ.get("PUCKBOT_CONFIG", os.path.join(HERE, "config.yaml"))


def _load() -> dict:
    if not os.path.exists(CONFIG_PATH):
        return {}
    with open(CONFIG_PATH) as f:
        return yaml.safe_load(f) or {}


def _int(value) -> int | None:
    return int(value) if value not in (None, "") else None


_cfg = _load()

DISCORD_TOKEN: str | None = os.environ.get("DISCORD_TOKEN")

# Channel where alerts, game-day headers and live cards are posted
SCORES_CHANNEL_ID: int | None = _int(_cfg.get("channel_id"))
# Role allowed to /add and /remove teams (server owner and admins always can)
ALLOWED_ROLE_ID: int | None = _int(_cfg.get("manager_role_id"))
# Server ID, only used by backfill_follows.py
GUILD_ID: int | None = _int(_cfg.get("guild_id"))

# The morning game-day post goes out at this hour, in this time zone, for that local date's games
TIMEZONE = ZoneInfo(_cfg.get("timezone") or "America/New_York")
AUTOPOST_HOUR: int = int(_cfg.get("autopost_hour", 6))

# Optional fan art drawn over a team's colour wash: {ABBR: {focus: [x, y], opacity: 0..1}}
# with the drawing at assets/art/<ABBR>.png or .jpg
TEAM_ART: dict[str, dict] = {
    abbrev.upper(): {"focus": tuple(art.get("focus", (0.5, 0.5))), "opacity": float(art.get("opacity", 0.7))}
    for abbrev, art in (_cfg.get("team_art") or {}).items()
}

# Optional per-team replacements for "GOAL!" on goal banners, one entry per line
GOAL_HEADLINES: dict[str, tuple[str, ...]] = {
    abbrev.upper(): tuple(lines) if isinstance(lines, (list, tuple)) else (str(lines),)
    for abbrev, lines in (_cfg.get("goal_headlines") or {}).items()
}
