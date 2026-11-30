from __future__ import annotations

from datetime import datetime
from typing import Optional

import discord

from embeds import _period_str
from nhl import GameCard, ScoringPlay
from teams import TEAM_COLORS, TEAM_NAMES

LIVE_STATES = {"LIVE", "CRIT"}
DONE_STATES = {"FINAL", "OFF"}

# Discord caps the text of all components in one message at 4000 characters
GOALS_BUDGET = 2200
PENALTY_BUDGET = 600
MATCHUP_BUDGET = 1500
SLOTS = ("scoreboard", "tape", "shotmap", "standings")


def is_pregame(card: GameCard) -> bool:
    return card.state not in LIVE_STATES | DONE_STATES


def _ts(card: GameCard) -> int:
    return int(card.start_utc.timestamp())


def period_label(card: GameCard, period: Optional[int] = None, period_type: Optional[str] = None) -> str:
    period = card.period if period is None else period
    period_type = card.period_type if period_type is None else period_type
    if period_type == "OT" and card.game_type == 3 and period > 4:
        return f"{period - 3}OT"
    return _period_str(period, period_type)


def status_line(card: GameCard) -> str:
    if card.state in LIVE_STATES:
        if card.in_intermission:
            return f"{period_label(card)} intermission"
        return f"{period_label(card)} · {card.clock} left"
    if card.state in DONE_STATES:
        return f"Final ({card.period_type})" if card.period_type in ("OT", "SO") else "Final"
    return f"Puck drop <t:{_ts(card)}:t> · <t:{_ts(card)}:R>"


def strength_line(card: GameCard) -> Optional[str]:
    code = card.situation
    if card.state not in LIVE_STATES or card.in_intermission or len(code) != 4 or not code.isdigit():
        return None
    away_goalie, away_sk, home_sk, home_goalie = (int(c) for c in code)
    if away_goalie == 0:
        return f"{card.away} net empty ({away_sk}-on-{home_sk})"
    if home_goalie == 0:
        return f"{card.home} net empty ({home_sk}-on-{away_sk})"
    if home_sk > away_sk:
        return f"{card.home} power play ({home_sk}-on-{away_sk})"
    if away_sk > home_sk:
        return f"{card.away} power play ({away_sk}-on-{home_sk})"
    if away_sk < 5:
        return f"{away_sk}-on-{home_sk}"
    return None


def _fit(lines: list[str], nouns: tuple[str, str], limit: int) -> list[str]:
    """Drop the oldest lines until they fit, noting how many were dropped."""
    kept = list(lines)
    while kept and len("\n".join(kept)) > limit - 40:
        kept.pop(0)
    dropped = len(lines) - len(kept)
    if dropped:
        kept.insert(0, f"-# …{dropped} earlier {nouns[dropped != 1]}")
    return kept


def _team(abbrev: str, emojis: dict[str, str]) -> str:
    return f"{emojis[abbrev]} **{abbrev}**" if abbrev in emojis else f"**{abbrev}**"


def _tags(g: ScoringPlay) -> list[str]:
    return [t for t, on in (("PP", g.strength == "pp"), ("SH", g.strength == "sh"), ("EN", g.empty_net)) if on]


def _goal_line(g: ScoringPlay, emojis: dict[str, str]) -> str:
    tags = _tags(g)
    line = f"`{g.time}` {_team(g.team, emojis)} {g.scorer} ({g.goals_to_date})"
    if tags:
        line += f" {'/'.join(tags)}"
    line += f" · {', '.join(g.assists) if g.assists else 'unassisted'}"
    if g.highlight_url:
        line += f" · [clip]({g.highlight_url})"
    return line


def goals_text(card: GameCard, emojis: dict[str, str]) -> str:
    if not card.goals:
        return "### Goals\nNo goals yet."
    lines, last = [], None
    for g in card.goals:
        key = (g.period, g.period_type)
        if key != last:
            lines.append(f"**{period_label(card, *key)} period**" if g.period_type == "REG" else f"**{period_label(card, *key)}**")
            last = key
        lines.append(_goal_line(g, emojis))
    kept = _fit(lines, ("line", "lines"), GOALS_BUDGET)
    return "### Goals\n" + "\n".join(kept)


def penalties_text(card: GameCard) -> Optional[str]:
    if not card.penalties:
        return None
    lines = [
        f"`{period_label(card, p.period, p.period_type)} {p.time}` **{p.team}** {p.player} · {p.desc} ({p.minutes})"
        for p in card.penalties
    ]
    return "### Penalties\n" + "\n".join(_fit(lines, ("penalty", "penalties"), PENALTY_BUDGET))


def stars_text(card: GameCard) -> Optional[str]:
    if card.state not in DONE_STATES or not card.three_stars:
        return None
    return "### Three stars\n" + "\n".join(f"{'⭐' * (i + 1)} {s}" for i, s in enumerate(card.three_stars))


def goalies_text(card: GameCard, emojis: dict[str, str]) -> Optional[str]:
    parts = [
        f"{_team(g.team, emojis)} {g.name} {g.saves}/{g.shots} ({f'{g.saves / g.shots:.3f}'.lstrip('0')})"
        for g in sorted((g for g in card.goalies if g.shots), key=lambda g: g.team != card.away)
    ]
    attempts = [sum(1 for s in card.shots if s.team == t) for t in (card.away, card.home)]
    if sum(attempts):
        parts.append(f"Corsi {card.away} {100 * attempts[0] / sum(attempts):.0f}% · {card.home} {100 * attempts[1] / sum(attempts):.0f}%")
    return "-# Goalies: " + " · ".join(parts) if parts else None


SEASON_LABELS = {
    "goalsForPerGamePlayed": ("Goals for/gm", lambda v: f"{v:.2f}"),
    "goalsAgainstPerGamePlayed": ("Goals ag/gm", lambda v: f"{v:.2f}"),
    "ppPctg": ("Power play", lambda v: f"{v * 100:.1f}%"),
    "pkPctg": ("Penalty kill", lambda v: f"{v * 100:.1f}%"),
    "faceoffWinningPctg": ("Faceoffs", lambda v: f"{v * 100:.1f}%"),
}


def matchup_text(card: GameCard, emojis: dict[str, str]) -> Optional[str]:
    blocks = []
    if card.season_stats:
        rows = [f"{'':<13}{card.away:>11}{card.home:>11}"]
        for key, ((av, ar), (hv, hr)) in card.season_stats.items():
            label, fmt = SEASON_LABELS[key]
            a = f"{fmt(av)}{f' ({ar})' if ar else ''}"
            h = f"{fmt(hv)}{f' ({hr})' if hr else ''}"
            rows.append(f"{label:<13}{a:>11}{h:>11}")
        blocks.append("**Season stats** (league rank)\n```\n" + "\n".join(rows) + "\n```")
    if card.leaders:
        blocks.append("**Hot · last 5 games**\n" + "\n".join(
            f"{cat.title()}: {_team(card.away, emojis)} {a} · {_team(card.home, emojis)} {h}" for cat, a, h in card.leaders
        ))
    away_g, home_g = card.goalie_leaders
    if away_g or home_g:
        lines = [f"{_team(card.away, emojis)} {g}" for g in away_g] + [f"{_team(card.home, emojis)} {g}" for g in home_g]
        blocks.append("**Goalies**\n" + "\n".join(lines))
    if not blocks:
        return None
    text = "### Matchup\n" + "\n\n".join(blocks)
    while len(text) > MATCHUP_BUDGET and len(blocks) > 1:
        blocks.pop()
        text = "### Matchup\n" + "\n\n".join(blocks)
    return text


def info_text(card: GameCard) -> str:
    parts = []
    if is_pregame(card):
        parts.append(f"Puck drop <t:{_ts(card)}:F> (<t:{_ts(card)}:R>)")
    parts.append(f"Season series {card.away} {card.series[0]}–{card.series[1]} {card.home}")
    if any(card.coaches):
        parts.append(f"Coaches {card.coaches[0] or '—'} · {card.coaches[1] or '—'}")
    if card.referees:
        parts.append(f"Refs {', '.join(card.referees)} · Lines {', '.join(card.linesmen)}")
    if card.tv:
        parts.append(f"TV {', '.join(card.tv)}")
    return "-# " + " · ".join(parts)


def sections(card: GameCard, emojis: dict[str, str]) -> dict[str, Optional[str]]:
    """Every text block on the card, keyed by where it goes. Also the basis for change detection."""
    if is_pregame(card):
        return {"matchup": matchup_text(card, emojis), "info": info_text(card)}
    return {
        "goals": goals_text(card, emojis),
        "penalties": penalties_text(card),
        "stars": stars_text(card),
        "goalies": goalies_text(card, emojis),
        "info": info_text(card),
    }


def footer(card: GameCard, updated: datetime) -> str:
    if card.state in DONE_STATES:
        return "-# Final"
    cadence = "updates every 30 s" if card.state in LIVE_STATES else "updates from puck drop"
    return f"-# {'Live' if card.state in LIVE_STATES else 'Pregame'} · {cadence} · last change <t:{int(updated.timestamp())}:t>"


def accent(card: GameCard) -> int:
    return int(TEAM_COLORS.get(card.home, ("#1F4E79",))[0].lstrip("#"), 16)


def layout(card: GameCard, text: dict[str, Optional[str]], images: set[str], updated: datetime) -> discord.ui.LayoutView:
    def gallery(slot: str, description: str):
        return discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{slot}.png", description=description))

    items: list[discord.ui.Item] = []

    def sep():
        if items and not isinstance(items[-1], discord.ui.Separator):
            items.append(discord.ui.Separator())

    def add_text(key: str):
        if text.get(key):
            items.append(discord.ui.TextDisplay(text[key]))

    matchup = f"{card.away} at {card.home}"
    if "scoreboard" in images:
        items.append(gallery("scoreboard", f"Scoreboard: {matchup}, {status_line(card) if not is_pregame(card) else 'pregame'}"))
    if is_pregame(card):
        add_text("matchup")
    else:
        add_text("goals")
        if text.get("penalties") or text.get("stars"):
            sep()
            add_text("penalties")
            add_text("stars")
        if "tape" in images:
            sep()
            items.append(gallery("tape", f"Team stats comparison for {matchup}"))
            add_text("goalies")
        if "shotmap" in images:
            sep()
            items.append(gallery("shotmap", f"Shot map for {matchup}"))
    if "standings" in images:
        sep()
        items.append(gallery("standings", "Division and wild card standings for both teams"))
    sep()
    add_text("info")
    items.append(discord.ui.TextDisplay(footer(card, updated)))

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(*items, accent_colour=accent(card)))
    return view


# ---- alerts: a drawn banner on top, a few lines of text under it

def find_goal(card: GameCard, team: str, total: int) -> Optional[ScoringPlay]:
    """The goal that made it `total` goals in all, if the game summary has caught up to it."""
    if len(card.goals) < total:
        return None
    for g in reversed(card.goals[:total]):
        if g.team == team:
            return g
    return None


MAX_PINGS = 90  # keeps the mention line well under Discord's 4000-character text limit


def ping_line(user_ids) -> Optional[str]:
    """A small line tagging followers, or None when nobody follows the team."""
    ids = sorted(user_ids)[:MAX_PINGS]
    return "-# 🔔 " + " ".join(f"<@{u}>" for u in ids) if ids else None


def _alert(banner: str, description: str, lines: list[str], colour: str,
           ping: Optional[str] = None) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(
        discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{banner}", description=description)),
        discord.ui.TextDisplay("\n".join(lines)),
        accent_colour=int(colour.lstrip("#"), 16),
    ))
    if ping:
        view.add_item(discord.ui.TextDisplay(ping))
    return view


def goal_alert(card: GameCard, goal: ScoringPlay, emojis: dict[str, str], card_url: Optional[str],
               ping: Optional[str] = None) -> discord.ui.LayoutView:
    tags = _tags(goal)
    count = f" ({goal.goals_to_date})" if goal.goals_to_date else ""
    links = [f"[clip]({goal.highlight_url})"] if goal.highlight_url else []
    if card_url:
        links.append(f"[live card]({card_url})")
    lines = [
        f"🚨 {_team(goal.team, emojis)} **{goal.scorer}**{count}{' ' + '/'.join(tags) if tags else ''}",
        f"Assists: {', '.join(goal.assists)}" if goal.assists else "Unassisted",
        f"-# {period_label(card, goal.period, goal.period_type)} {goal.time} · "
        f"{card.away} {card.away_score}–{card.home_score} {card.home}" + "".join(f" · {l}" for l in links),
    ]
    description = f"Goal {goal.team}: {goal.scorer}. {card.away} {card.away_score}, {card.home} {card.home_score}"
    return _alert("goal.png", description, lines, TEAM_COLORS.get(goal.team, ("#C8102E",))[0], ping)


def puck_drop_alert(card: GameCard, emojis: dict[str, str], card_url: Optional[str],
                    ping: Optional[str] = None) -> discord.ui.LayoutView:
    extra = [f"TV {', '.join(card.tv)}"] if card.tv else []
    if card_url:
        extra.append(f"[live card]({card_url})")
    lines = [f"🏒 {_team(card.away, emojis)} at {_team(card.home, emojis)} is underway"]
    if extra:
        lines.append("-# " + " · ".join(extra))
    return _alert("puckdrop.png", f"Puck drop: {card.away} at {card.home}", lines, TEAM_COLORS.get(card.home, ("#1F4E79",))[0], ping)


def final_alert(card: GameCard, emojis: dict[str, str], card_url: Optional[str],
                ping: Optional[str] = None) -> discord.ui.LayoutView:
    """Game over: the final score, led by the winner."""
    won_away = card.away_score > card.home_score
    winner, loser = (card.away, card.home) if won_away else (card.home, card.away)
    w_score, l_score = max(card.away_score, card.home_score), min(card.away_score, card.home_score)
    suffix = f" ({card.period_type})" if card.period_type in ("OT", "SO") else ""
    lines = [
        f"🏁 Final{suffix}: {_team(winner, emojis)} **{TEAM_NAMES.get(winner, winner)} win** "
        f"{w_score}–{l_score} over {_team(loser, emojis)}",
    ]
    if card_url:
        lines.append(f"-# [live card]({card_url})")
    description = f"Final: {card.away} {card.away_score}, {card.home} {card.home_score}"
    return _alert("final.png", description, lines, TEAM_COLORS.get(winner, ("#1F4E79",))[0], ping)


def game_day(card: GameCard) -> discord.ui.LayoutView:
    """Morning announcement: just the header graphic, plus the start in each reader's own time zone."""
    lines = [f"-# Puck drop <t:{_ts(card)}:t> your time · live card posts at puck drop"]
    description = f"Today: {card.away} at {card.home}"
    return _alert("gameday.png", description, lines, TEAM_COLORS.get(card.home, ("#1F4E79",))[0])


def ot_alert(card: GameCard, emojis: dict[str, str], card_url: Optional[str],
             ping: Optional[str] = None) -> discord.ui.LayoutView:
    """Tied after regulation (or another OT in the playoffs): free hockey."""
    lines = [f"⏱️ {_team(card.away, emojis)} {card.away_score}–{card.home_score} {_team(card.home, emojis)} "
             f"is headed to **overtime**"]
    if card_url:
        lines.append(f"-# [live card]({card_url})")
    description = f"Free hockey! {card.away} and {card.home} tied {card.away_score}-{card.home_score}, going to overtime"
    return _alert("overtime.png", description, lines, "#F5B700", ping)
