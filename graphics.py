from __future__ import annotations

import io
import os
from datetime import datetime, timezone
from functools import lru_cache
from typing import Optional
from zoneinfo import ZoneInfo

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from config import GOAL_HEADLINES, TEAM_ART
from nhl import GameCard, ScoringPlay, Standing
from shotmap import _rgb, team_colors
from teams import TEAM_COLORS, TEAM_NAMES

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
EASTERN = ZoneInfo("America/New_York")

SS = 2                      # drawn at 2x, scaled down for smooth edges
WIDTH = 1000
BG = (11, 17, 32)
STRIP = (17, 24, 42)
ZEBRA = (15, 22, 40)
TEXT = (236, 240, 246)
MUTED = (148, 160, 178)
AMBER = (245, 183, 0)
LIVE_RED = (225, 29, 72)

LIVE_STATES = {"LIVE", "CRIT"}
DONE_STATES = {"FINAL", "OFF"}


@lru_cache(maxsize=16)
def font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(os.path.join(ASSETS, "fonts", f"BarlowCondensed-{weight}.ttf"), size * SS)


@lru_cache(maxsize=96)
def logo(abbrev: str, height: int, max_width: Optional[int] = None) -> Optional[Image.Image]:
    path = os.path.join(ASSETS, "logos", f"{abbrev}.png")
    if not os.path.exists(path):
        return None
    im = Image.open(path).convert("RGBA")
    scale = height * SS / im.height
    if max_width:
        scale = min(scale, max_width * SS / im.width)
    return im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.Resampling.LANCZOS)


TWO_WORD_NICKNAMES = ("Red Wings", "Maple Leafs", "Blue Jackets", "Golden Knights")


def nickname(abbrev: str) -> str:
    name = TEAM_NAMES.get(abbrev, abbrev)
    for nick in TWO_WORD_NICKNAMES:
        if name.endswith(nick):
            return nick
    return name.split()[-1]


def logo_png(abbrev: str, size: int = 128) -> Optional[bytes]:
    """Square, padded logo for a Discord emoji."""
    path = os.path.join(ASSETS, "logos", f"{abbrev}.png")
    if not os.path.exists(path):
        return None
    im = Image.open(path).convert("RGBA")
    im.thumbnail((size, size), Image.Resampling.LANCZOS)
    square = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    square.alpha_composite(im, ((size - im.width) // 2, (size - im.height) // 2))
    return _png(square)


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _finish(img: Image.Image) -> bytes:
    return _png(img.convert("RGB").resize((img.width // SS, img.height // SS), Image.Resampling.LANCZOS))


def _bar_rgb(hex_color: str) -> tuple[int, int, int]:
    rgb = _rgb(hex_color)
    return rgb if sum(rgb) > 90 else (90, 110, 140)   # near-black team colours vanish on the dark background


def _text(d: ImageDraw.ImageDraw, xy, s: str, f, fill, anchor: str):
    d.text(xy, s, font=f, fill=fill, anchor=anchor)


def _gradient(img: Image.Image, color: str, left: bool):
    r, g, b = _rgb(color)
    half = img.width // 2
    # linear_gradient runs 0 (top) -> 255 (bottom); turn it so 255 sits on the team's outer edge
    alpha = Image.linear_gradient("L").rotate(-90 if left else 90, expand=True).resize((half, img.height))
    alpha = alpha.point(lambda v: int(150 * (v / 255) ** 1.6))
    panel = Image.new("RGBA", (half, img.height), (r, g, b, 0))
    panel.putalpha(alpha)
    img.alpha_composite(panel, (0 if left else half, 0))


def _period(card: GameCard) -> str:
    if card.period_type == "SO":
        return "SO"
    if card.period_type == "OT":
        return f"{card.period - 3}OT" if card.game_type == 3 and card.period > 4 else "OT"
    return {1: "1ST", 2: "2ND", 3: "3RD"}.get(card.period, f"P{card.period}")


def _strength(card: GameCard) -> Optional[str]:
    code = card.situation
    if card.state not in LIVE_STATES or card.in_intermission or len(code) != 4 or not code.isdigit():
        return None
    ag, ask, hsk, hg = (int(c) for c in code)
    if ag == 0:
        return f"{card.away} EMPTY NET"
    if hg == 0:
        return f"{card.home} EMPTY NET"
    if hsk > ask:
        return f"{card.home} PP {hsk}-ON-{ask}"
    if ask > hsk:
        return f"{card.away} PP {ask}-ON-{hsk}"
    if ask < 5:
        return f"{ask}-ON-{hsk}"
    return None


def _day_label(start_utc: datetime, now: Optional[datetime] = None) -> str:
    now = (now or datetime.now(timezone.utc)).astimezone(EASTERN).date()
    day = start_utc.astimezone(EASTERN).date()
    if day == now:
        return "TONIGHT" if start_utc.astimezone(EASTERN).hour >= 17 else "TODAY"
    if (day - now).days == 1:
        return "TOMORROW"
    return f"{start_utc.astimezone(EASTERN):%a %b} {day.day}".upper()


def _live_label(d: ImageDraw.ImageDraw, cx: int, y: int, label: str):
    """Red dot plus a label, centred on cx."""
    f = font("SemiBold", 28)
    _text(d, (cx + 9 * SS, y), label, f, MUTED, "mm")
    dot_x = cx + 9 * SS - d.textlength(label, font=f) / 2 - 14 * SS
    d.ellipse((dot_x - 6 * SS, y - 6 * SS, dot_x + 6 * SS, y + 6 * SS), fill=LIVE_RED)


# Fan art drawn over a team's colour wash: assets/art/<ABBR>.jpg|png, a dark-ink drawing on light paper,
# turned on per team by team_art in config.yaml. The drawing fills the width of the team's side; focus is the
# point of it kept in view (fractions of width, height).


@lru_cache(maxsize=8)
def _art_ink(abbrev: str) -> Optional[Image.Image]:
    """The drawing's ink as a mask: paper goes clear, pen strokes opaque."""
    for ext in ("png", "jpg"):
        path = os.path.join(ASSETS, "art", f"{abbrev}.{ext}")
        if os.path.exists(path):
            with Image.open(path) as src:
                gray = src.convert("L")
            # compare each pixel with the paper around it, so uneven light across the photo stays clear
            paper = gray.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(20))
            ink = ImageChops.subtract(paper, gray, 1, -30).point(lambda v: min(255, v * 255 // 70))
            return ink.crop(ink.point(lambda v: 255 if v > 60 else 0).getbbox() or (0, 0, *ink.size))
    return None


def _art(img: Image.Image, abbrev: str, color: str, left: bool, height: int, width: Optional[int] = None) -> bool:
    """Draw the team's drawing, zoomed to fill its side and faded toward the middle, over the top `height` px."""
    cfg = TEAM_ART.get(abbrev)
    ink = _art_ink(abbrev) if cfg else None
    if ink is None:
        return False
    span = width or img.width // 2
    scale = max(span / ink.width, height / ink.height)
    sized = ink.resize((round(ink.width * scale), round(ink.height * scale)), Image.Resampling.LANCZOS)
    fx, fy = cfg["focus"]
    x0 = min(max(int(sized.width * fx - span / 2), 0), sized.width - span)
    y0 = min(max(int(sized.height * fy - height / 2), 0), sized.height - height)
    mask = sized.crop((x0, y0, x0 + span, y0 + height))
    # fade out toward the middle so the clock and score stay clean
    fade = Image.linear_gradient("L").rotate(-90 if left else 90, expand=True).resize((span, height))
    fade = fade.point(lambda v: int(255 * cfg["opacity"] * min(1, (v / 255) * 2.2)))
    r, g, b = _bar_rgb(color)
    tint = tuple(int(c + (255 - c) * 0.55) for c in (r, g, b))  # team colour lifted toward white to read on navy
    layer = Image.new("RGBA", (span, height), tint + (0,))
    layer.putalpha(ImageChops.multiply(mask, fade))
    img.alpha_composite(layer, (0 if left else img.width - span, 0))
    return True


def scoreboard(card: GameCard, puck_drop: bool = False) -> bytes:
    """The card's header. With puck_drop, the pregame layout announces that the game has started."""
    W, H = WIDTH * SS, 250 * SS
    away_c, home_c = team_colors(card.away, card.home)
    img = Image.new("RGBA", (W, H), BG + (255,))
    body_h = H - 56 * SS
    for abbrev, color, left in ((card.away, away_c, True), (card.home, home_c, False)):
        _gradient(img, color, left)
        _art(img, abbrev, color, left, body_h)
    d = ImageDraw.Draw(img)

    mid = body_h // 2
    pregame = puck_drop or card.state not in LIVE_STATES | DONE_STATES
    box_w = 160 * SS
    name_edge = {}
    for abbrev, left in ((card.away, True), (card.home, False)):
        lg = logo(abbrev, 150, 160)
        x = 28 * SS
        if lg:
            lx = x + (box_w - lg.width) // 2
            img.alpha_composite(lg, (lx if left else W - lx - lg.width, mid - lg.height // 2))
        x += box_w + 18 * SS
        nx = x if left else W - x
        anchor = "ls" if left else "rs"
        _text(d, (nx, mid + 2 * SS), abbrev, font("Bold", 52), TEXT, anchor)
        if pregame:
            sub = (card.away_record if abbrev == card.away else card.home_record) or nickname(abbrev).upper()
        else:
            sub = nickname(abbrev).upper()
        _text(d, (nx, mid + 34 * SS), sub or "", font("Medium", 24), MUTED, anchor)
        width = max(d.textlength(abbrev, font=font("Bold", 52)), d.textlength(sub or "", font=font("Medium", 24)))
        name_edge[abbrev] = nx + width if left else nx - width

    cx = W // 2
    if puck_drop:
        _live_label(d, cx, mid - 30 * SS, "LIVE NOW")
        _text(d, (cx, mid + 14 * SS), "PUCK DROP", font("Bold", 60), TEXT, "mm")
        if card.tv:
            _text(d, (cx, mid + 56 * SS), " · ".join(card.tv[:3]), font("Medium", 22), MUTED, "mm")
    elif pregame:
        local = card.start_utc.astimezone(EASTERN)
        _text(d, (cx, mid - 30 * SS), "WARMUPS" if card.state == "PRE" else _day_label(card.start_utc), font("SemiBold", 26), MUTED, "mm")
        _text(d, (cx, mid + 14 * SS), f"{local:%I:%M %p}".lstrip("0") + " ET", font("Bold", 60), TEXT, "mm")
        if card.tv:
            _text(d, (cx, mid + 56 * SS), " · ".join(card.tv[:3]), font("Medium", 22), MUTED, "mm")
    else:
        a_lead, h_lead = card.away_score >= card.home_score, card.home_score >= card.away_score
        center_half = 82 * SS
        for abbrev, score, lead, left in ((card.away, card.away_score, a_lead, True), (card.home, card.home_score, h_lead, False)):
            lo, hi = (name_edge[abbrev], cx - center_half) if left else (cx + center_half, name_edge[abbrev])
            size = 128
            while size > 60 and d.textlength(str(score), font=font("Bold", size)) > (hi - lo) - 16 * SS:
                size -= 8
            _text(d, ((lo + hi) / 2, mid + 4 * SS), str(score), font("Bold", size), TEXT if lead else MUTED, "mm")
        if card.state in LIVE_STATES:
            _live_label(d, cx, mid - 40 * SS, f"{_period(card)} INT" if card.in_intermission else _period(card))
            _text(d, (cx, mid + 2 * SS), card.clock or "", font("Bold", 58), TEXT, "mm")
            strength = _strength(card)
            if strength:
                f = font("Bold", 22)
                tw = d.textlength(strength, font=f)
                box = (cx - tw / 2 - 12 * SS, mid + 34 * SS, cx + tw / 2 + 12 * SS, mid + 64 * SS)
                d.rounded_rectangle(box, radius=6 * SS, fill=AMBER)
                _text(d, (cx, (box[1] + box[3]) / 2), strength, f, BG, "mm")
        else:
            suffix = f"/{card.period_type}" if card.period_type in ("OT", "SO") else ""
            _text(d, (cx, mid), f"FINAL{suffix}", font("Bold", 50), TEXT, "mm")

    y0 = body_h
    d.rectangle((0, y0, W, H), fill=STRIP)
    sog = card.stats.get("sog")
    if not pregame and sog and None not in sog:
        a, h = sog
        bx, bar_w = 180 * SS, W - 360 * SS
        by = y0 + 24 * SS
        split = bx + bar_w * (a / (a + h) if a + h else 0.5)
        d.rounded_rectangle((bx, by, bx + bar_w, by + 10 * SS), radius=5 * SS, fill=_bar_rgb(home_c))
        d.rounded_rectangle((bx, by, split, by + 10 * SS), radius=5 * SS, fill=_bar_rgb(away_c))
        f = font("Bold", 26)
        _text(d, (bx - 16 * SS, by + 5 * SS), str(a), f, TEXT, "rm")
        _text(d, (bx + bar_w + 16 * SS, by + 5 * SS), str(h), f, TEXT, "lm")
        _text(d, (bx - 56 * SS, by + 5 * SS), "SHOTS", font("SemiBold", 22), MUTED, "rm")
        pp = card.stats.get("powerPlay")
        if pp and None not in pp:
            _text(d, (bx + bar_w + 56 * SS, by + 5 * SS), f"PP {pp[0]} · {pp[1]}", font("SemiBold", 22), MUTED, "lm")
    else:
        parts = [p for p in (card.venue, f"Season series {card.series[0]}–{card.series[1]}") if p]
        _text(d, (cx, y0 + 28 * SS), "  ·  ".join(parts), font("Medium", 24), MUTED, "mm")
    return _finish(img)


def _seed(s: Standing) -> str:
    """Playoff spot as it stands: division letter + place (top three), or WC1/WC2; blank if out."""
    if s.wildcard_rank == 0 and 1 <= s.division_rank <= 3:
        return f"{s.division[:1].upper()}{s.division_rank}"
    if s.wildcard_rank in (1, 2):
        return f"WC{s.wildcard_rank}"
    return ""


def conference_standings(rows: list[Standing], highlight: set[str], updated: datetime) -> Optional[bytes]:
    """Both conferences side by side, ordered by points, with each team's current playoff spot."""
    confs = sorted({s.conference for s in rows if s.conference})
    if not confs:
        return None
    tables = [(c, sorted((s for s in rows if s.conference == c), key=lambda s: s.conference_rank)) for c in confs]
    col_w, pad, head = 480 * SS, 13 * SS, 96 * SS
    title_h, hdr_h, row_h, foot = 40 * SS, 26 * SS, 36 * SS, 46 * SS
    n = max(len(t) for _, t in tables)
    W, H = WIDTH * SS, head + title_h + hdr_h + row_h * n + 12 * SS + foot
    img = Image.new("RGBA", (W, H), BG + (255,))
    # a soft wash across the top, in the theme of the game headers
    wash = Image.linear_gradient("L").resize((W, head)).point(lambda v: int(70 * (1 - v / 255) ** 1.5))
    top = Image.new("RGBA", (W, head), (*_rgb("#C8102E"), 0))
    top.putalpha(wash)
    img.alpha_composite(top)
    d = ImageDraw.Draw(img)
    _text(d, (W // 2, 40 * SS), "NHL STANDINGS", font("Bold", 44), TEXT, "mm")
    _text(d, (W // 2, 76 * SS), f"{updated.astimezone(EASTERN):%A, %B} {updated.astimezone(EASTERN).day}".upper(),
          font("Medium", 20), MUTED, "mm")

    cols = [("#", 26, "rm"), ("", 58, "mm"), ("TEAM", 84, "lm"), ("SPOT", 196, "mm"), ("GP", 262, "rm"),
            ("PTS", 322, "rm"), ("L10", 392, "mm"), ("STRK", 462, "rm")]
    for ci, (conf, teams) in enumerate(tables):
        x0 = pad + ci * (col_w + pad)
        y = head
        _text(d, (x0 + 8 * SS, y + title_h // 2), f"{conf.upper()} CONFERENCE", font("Bold", 26), TEXT, "lm")
        y += title_h
        for label, cx, anchor in cols:
            _text(d, (x0 + cx * SS, y + hdr_h // 2), label, font("SemiBold", 17), MUTED, anchor)
        y += hdr_h
        for i, s in enumerate(teams, 1):
            ry = y + (i - 1) * row_h
            mid = ry + row_h // 2
            seed = _seed(s)
            strong = s.abbrev in highlight
            if strong:
                color = TEAM_COLORS.get(s.abbrev, ("#1F4E79",))[0]
                tint = tuple(int(c * 0.35 + bgc * 0.65) for c, bgc in zip(_bar_rgb(color), BG))
                d.rounded_rectangle((x0, ry + 2 * SS, x0 + col_w, ry + row_h - 2 * SS), radius=6 * SS, fill=tint)
            elif i % 2 == 0:
                d.rectangle((x0, ry, x0 + col_w, ry + row_h), fill=ZEBRA)
            out = not seed
            dim = MUTED if out and not strong else TEXT
            f = font("SemiBold", 22)
            _text(d, (x0 + 26 * SS, mid), str(i), f, MUTED, "rm")
            lg = logo(s.abbrev, 26)
            if lg:
                if out and not strong:
                    lg = lg.copy()
                    lg.putalpha(lg.getchannel("A").point(lambda v: v * 55 // 100))
                img.alpha_composite(lg, (int(x0 + 58 * SS - lg.width / 2), int(mid - lg.height / 2)))
            _text(d, (x0 + 84 * SS, mid), s.abbrev, font("Bold", 22), dim, "lm")
            if seed:
                sf = font("Bold", 17)
                tw = d.textlength(seed, font=sf)
                cx = x0 + 196 * SS
                fill = AMBER if seed.startswith("WC") else (58, 70, 96)
                d.rounded_rectangle((cx - tw / 2 - 8 * SS, mid - 11 * SS, cx + tw / 2 + 8 * SS, mid + 11 * SS),
                                    radius=5 * SS, fill=fill)
                _text(d, (cx, mid), seed, sf, BG if seed.startswith("WC") else TEXT, "mm")
            _text(d, (x0 + 262 * SS, mid), str(s.games_played), f, dim if strong or not out else MUTED, "rm")
            _text(d, (x0 + 322 * SS, mid), str(s.points), font("Bold", 22), dim, "rm")
            _text(d, (x0 + 392 * SS, mid), s.l10, f, MUTED, "mm")
            _text(d, (x0 + 462 * SS, mid), s.streak, f, MUTED, "rm")

    d.rectangle((0, H - foot, W, H), fill=STRIP)
    divs = sorted({s.division for s in rows if s.division})
    key = "  ·  ".join(f"{dv[:1].upper()} {dv.upper()}" for dv in divs) + "  ·  WC WILD CARD"
    _text(d, (W // 2, H - foot // 2), key, font("SemiBold", 19), MUTED, "mm")
    return _finish(img)


GOAL_TAGS = (("pp", "POWER PLAY"), ("sh", "SHORTHANDED"))


def _goal_period(card: GameCard, goal: ScoringPlay) -> str:
    if goal.period_type == "OT":
        return f"{goal.period - 3}OT" if card.game_type == 3 and goal.period > 4 else "OVERTIME"
    return {1: "1ST PERIOD", 2: "2ND PERIOD", 3: "3RD PERIOD"}.get(goal.period, f"PERIOD {goal.period}")


def goal_banner(card: GameCard, goal: ScoringPlay) -> bytes:
    """GOAL! banner for an alert: the scorer's team, who scored, and the score after the goal."""
    team = goal.team
    W, H = WIDTH * SS, 300 * SS
    # the team's own colour; no need to dodge the opponent's here
    r, g, b = _bar_rgb(TEAM_COLORS.get(team, ("#1F4E79",))[0])
    img = Image.new("RGBA", (W, H), BG + (255,))
    # the scoring team's colour washes in from the left
    alpha = Image.linear_gradient("L").rotate(-90, expand=True).resize((W, H))
    alpha = alpha.point(lambda v: int(190 * (v / 255) ** 1.4))
    wash = Image.new("RGBA", (W, H), (r, g, b, 0))
    wash.putalpha(alpha)
    img.alpha_composite(wash)
    body_h = H - 56 * SS
    _art(img, team, TEAM_COLORS.get(team, ("#1F4E79",))[0], True, body_h, int(W * 0.6))
    d = ImageDraw.Draw(img)

    mid = body_h // 2
    box = 190 * SS
    lg = logo(team, 180, 190)
    x = 30 * SS
    if lg:
        img.alpha_composite(lg, (x + (box - lg.width) // 2, mid - lg.height // 2))
    x += box + 28 * SS

    # score block on the right, scoring team's line in full white
    sx = W - 34 * SS
    row_h = 74 * SS
    top = mid - row_h
    for i, (abbrev, score) in enumerate(((card.away, card.away_score), (card.home, card.home_score))):
        cy = top + i * row_h + row_h // 2
        strong = abbrev == team
        if strong:
            d.rounded_rectangle((sx - 236 * SS, cy - 32 * SS, sx + 14 * SS, cy + 32 * SS), radius=10 * SS, fill=tuple(c + (255 - c) // 9 for c in BG))
        _text(d, (sx, cy + 2 * SS), str(score), font("Bold", 64), TEXT if strong else MUTED, "rm")
        _text(d, (sx - 76 * SS, cy + 2 * SS), abbrev, font("Bold", 36), TEXT if strong else MUTED, "rm")
        small = logo(abbrev, 44, 56)
        if small:
            img.alpha_composite(small, (sx - 196 * SS - small.width // 2, cy - small.height // 2))
    text_right = sx - 260 * SS

    _text(d, (x, mid - 62 * SS), TEAM_NAMES.get(team, team).upper(), font("SemiBold", 28), (232, 236, 242), "ls")
    lines = GOAL_HEADLINES.get(team, ("GOAL!",))
    tags = [label for key, label in GOAL_TAGS if goal.strength == key] + (["EMPTY NET"] if goal.empty_net else [])
    tag_f = font("Bold", 22)

    def pills(tx, ty, step_x, step_y, right):
        for label in tags[:2]:
            tw = d.textlength(label, font=tag_f)
            if tx + tw + 24 * SS > right:
                break
            d.rounded_rectangle((tx, ty - 15 * SS, tx + tw + 24 * SS, ty + 15 * SS), radius=6 * SS, fill=AMBER)
            _text(d, (tx + 12 * SS, ty), label, tag_f, BG, "lm")
            tx += (tw + 34 * SS) * step_x
            ty += step_y

    if len(lines) == 1:
        goal_font = font("Bold", 124)
        _text(d, (x - 4 * SS, mid + 46 * SS), lines[0], goal_font, TEXT, "ls")
        pills(x + d.textlength(lines[0], font=goal_font) + 18 * SS, mid - 8 * SS, 0, 38 * SS, text_right)
        tags_left = False
    else:
        # longer custom headlines stack, all lines at the size the widest one fits
        step = (104 // len(lines)) * SS
        size = min(124, int(step / SS / 0.82))   # Barlow's capitals are ~0.7 of the size; leave a gap between lines
        while size > 32 and max(d.textlength(l, font=font("Bold", size)) for l in lines) > text_right - x:
            size -= 2
        f = font("Bold", size)
        for i, line in enumerate(lines):
            _text(d, (x - 2 * SS, mid + 52 * SS - (len(lines) - 1 - i) * step), line, f, TEXT, "ls")
        tags_left = True

    name_f, count_f = font("Bold", 40), font("Medium", 30)
    scorer = goal.scorer
    count = f"  ({goal.goals_to_date})" if goal.goals_to_date else ""
    while scorer and x + d.textlength(scorer, font=name_f) + d.textlength(count, font=count_f) > text_right:
        scorer = scorer[:-2] + "…"
    _text(d, (x, mid + 94 * SS), scorer, name_f, TEXT, "ls")
    _text(d, (x + d.textlength(scorer, font=name_f), mid + 94 * SS), count, count_f, (210, 216, 226), "ls")
    if tags_left:
        # no room beside a stacked headline, so the tags follow the scorer's name
        end = x + d.textlength(scorer, font=name_f) + d.textlength(count, font=count_f) + 16 * SS
        pills(end, mid + 80 * SS, 1, 0, sx - 250 * SS)

    y0 = body_h
    d.rectangle((0, y0, W, H), fill=STRIP)
    cy = y0 + 28 * SS
    _text(d, (34 * SS, cy), f"{_goal_period(card, goal)}  ·  {goal.time}", font("SemiBold", 24), TEXT, "lm")
    assists = ", ".join(goal.assists) if goal.assists else "Unassisted"
    label_f, assist_f = font("SemiBold", 22), font("Medium", 24)
    assists_x = W // 2 - 40 * SS
    _text(d, (assists_x, cy), "ASSISTS" if goal.assists else "", label_f, MUTED, "lm")
    ax = assists_x + (d.textlength("ASSISTS", font=label_f) + 14 * SS if goal.assists else 0)
    while len(assists) > 1 and ax + d.textlength(assists, font=assist_f) > W - 34 * SS:
        assists = assists[:-2] + "…"
    _text(d, (ax, cy), assists, assist_f, TEXT, "lm")
    return _finish(img)


def ot_banner(card: GameCard, period: int) -> bytes:
    """FREE HOCKEY! banner for when a tied game heads to overtime."""
    W, H = WIDTH * SS, 300 * SS
    away_c, home_c = team_colors(card.away, card.home)
    img = Image.new("RGBA", (W, H), BG + (255,))
    body_h = H - 56 * SS
    mid = body_h // 2
    for abbrev, color, left in ((card.away, away_c, True), (card.home, home_c, False)):
        _gradient(img, color, left)
        _art(img, abbrev, color, left, body_h)
        lg = logo(abbrev, 170, 180)
        if lg:
            x = 30 * SS + (180 * SS - lg.width) // 2
            img.alpha_composite(lg, (x if left else W - x - lg.width, mid - lg.height // 2))
    d = ImageDraw.Draw(img)

    cx = W // 2
    playoffs = card.game_type == 3
    label = f"{period - 3}OT" if playoffs and period > 4 else "OVERTIME"
    _live_label(d, cx, mid - 74 * SS, label)
    room = W - 2 * 236 * SS
    size = 120
    while size > 60 and d.textlength("FREE HOCKEY!", font=font("Bold", size)) > room:
        size -= 4
    _text(d, (cx, mid + 2 * SS), "FREE HOCKEY!", font("Bold", size), TEXT, "mm")
    score = f"{card.away}  {card.away_score} – {card.home_score}  {card.home}"
    _text(d, (cx, mid + 74 * SS), score, font("SemiBold", 34), (232, 236, 242), "mm")

    d.rectangle((0, body_h, W, H), fill=STRIP)
    rules = "5-ON-5  ·  20:00  ·  SUDDEN DEATH" if playoffs else "3-ON-3  ·  5:00  ·  SUDDEN DEATH  ·  THEN A SHOOTOUT"
    _text(d, (cx, body_h + 28 * SS), rules, font("SemiBold", 24), MUTED, "mm")
    return _finish(img)


LOWER_IS_BETTER = {"Penalty minutes", "Giveaways"}


def tape(card: GameCard) -> Optional[bytes]:
    st = card.stats
    attempts = [sum(1 for s in card.shots if s.team == t) for t in (card.away, card.home)]

    def pct(v):
        return f"{float(v) * 100:.0f}%"

    rows = []
    for label, key, shown, weight in (
        ("Shots on goal", "sog", None, None),
        ("Shot attempts", None, attempts, attempts),
        ("Faceoffs", "faceoffWinningPctg", pct, None),
        ("Power play", "powerPlay", None, "powerPlayPctg"),
        ("Hits", "hits", None, None),
        ("Blocked shots", "blockedShots", None, None),
        ("Penalty minutes", "pim", None, None),
        ("Giveaways", "giveaways", None, None),
        ("Takeaways", "takeaways", None, None),
    ):
        if key is None:
            if sum(attempts):
                rows.append((label, attempts[0], attempts[1], attempts[0], attempts[1]))
            continue
        vals = st.get(key)
        if not vals or None in vals:
            continue
        a_txt, h_txt = (shown(vals[0]), shown(vals[1])) if callable(shown) else vals
        if isinstance(weight, str):
            w = st.get(weight) or (0, 0)
        else:
            w = vals
        try:
            a_w, h_w = float(w[0] or 0), float(w[1] or 0)
        except (TypeError, ValueError):
            a_w = h_w = 0.0
        rows.append((label, a_txt, h_txt, a_w, h_w))
    if not rows:
        return None

    away_c, home_c = team_colors(card.away, card.home)
    W, head, row_h = WIDTH * SS, 92 * SS, 54 * SS
    H = head + row_h * len(rows) + 14 * SS
    img = Image.new("RGBA", (W, H), BG + (255,))
    d = ImageDraw.Draw(img)
    for abbrev, left in ((card.away, True), (card.home, False)):
        lg = logo(abbrev, 60)
        x = 28 * SS
        if lg:
            img.alpha_composite(lg, (x if left else W - x - lg.width, (head - lg.height) // 2))
            x += lg.width + 14 * SS
        _text(d, (x if left else W - x, head // 2), abbrev, font("Bold", 40), TEXT, "lm" if left else "rm")
    _text(d, (W // 2, head // 2 - 12 * SS), "TALE OF THE TAPE", font("Bold", 30), TEXT, "mm")
    if card.state in LIVE_STATES:
        # no clock here, so the image only changes when the numbers do
        status = f"LIVE · {_period(card)}"
    else:
        status = "FINAL"
    _text(d, (W // 2, head // 2 + 18 * SS), f"{status}  ·  {card.away} {card.away_score} – {card.home_score} {card.home}", font("Medium", 22), MUTED, "mm")

    bx0, bx1 = 150 * SS, W - 150 * SS
    for i, (label, a_txt, h_txt, a_w, h_w) in enumerate(rows):
        y = head + i * row_h
        if i % 2 == 0:
            d.rectangle((0, y, W, y + row_h), fill=ZEBRA)
        share = 0.5 if a_w + h_w == 0 else a_w / (a_w + h_w)
        a_best, h_best = a_w > h_w, h_w > a_w
        if label in LOWER_IS_BETTER:
            a_best, h_best = h_best, a_best
        _text(d, (W // 2, y + 18 * SS), label.upper(), font("SemiBold", 20), MUTED, "mm")
        by = y + 34 * SS
        split = bx0 + (bx1 - bx0) * share
        d.rounded_rectangle((bx0, by, bx1, by + 8 * SS), radius=4 * SS, fill=_bar_rgb(home_c))
        d.rounded_rectangle((bx0, by, split, by + 8 * SS), radius=4 * SS, fill=_bar_rgb(away_c))
        d.line((W // 2, by - 3 * SS, W // 2, by + 11 * SS), fill=TEXT, width=SS)
        vf = font("Bold", 34)
        _text(d, (bx0 - 24 * SS, y + row_h // 2), str(a_txt), vf, TEXT if a_best else MUTED, "rm")
        _text(d, (bx1 + 24 * SS, y + row_h // 2), str(h_txt), vf, TEXT if h_best else MUTED, "lm")
    return _finish(img)


def race_tables(card: GameCard, rows: list[Standing]) -> list[tuple[str, list[Standing], int]]:
    """(title, teams in order, playoff-cut position) for each table the matchup touches."""
    by_team = {s.abbrev: s for s in rows}
    teams = [t for t in (card.away, card.home) if t in by_team]
    tables = []
    seen = set()
    for t in teams:
        div = by_team[t].division
        if div not in seen:
            seen.add(div)
            tables.append((f"{div} Division", sorted((s for s in rows if s.division == div), key=lambda s: s.division_rank), 3))
    for t in teams:
        conf = by_team[t].conference
        if conf not in seen:
            seen.add(conf)
            wc = sorted((s for s in rows if s.conference == conf and s.wildcard_rank > 0), key=lambda s: s.wildcard_rank)
            shown = wc[:5] + [s for s in wc[5:] if s.abbrev in (card.away, card.home)]
            tables.append((f"{conf} wild card", shown, 2))
    return tables


def standings(card: GameCard, rows: list[Standing]) -> Optional[bytes]:
    tables = race_tables(card, rows)
    if not tables:
        return None
    colors = dict(zip((card.away, card.home), team_colors(card.away, card.home)))
    col_w, pad, head = 480 * SS, 13 * SS, 64 * SS
    title_h, hdr_h, row_h = 36 * SS, 24 * SS, 34 * SS

    def table_h(t):
        return title_h + hdr_h + row_h * len(t[1]) + 18 * SS

    grid = [tables[i:i + 2] for i in range(0, len(tables), 2)]
    H = head + sum(max(table_h(t) for t in pair) for pair in grid) + 10 * SS
    W = WIDTH * SS
    img = Image.new("RGBA", (W, H), BG + (255,))
    d = ImageDraw.Draw(img)
    _text(d, (W // 2, head // 2), "STANDINGS RACE", font("Bold", 30), TEXT, "mm")

    cols = [("#", 26, "rm"), ("", 60, "mm"), ("TEAM", 86, "lm"), ("GP", 268, "rm"), ("PTS", 330, "rm"), ("L10", 400, "mm"), ("STRK", 462, "rm")]
    y = head
    for pair in grid:
        for ci, (title, teams, cut) in enumerate(pair):
            x0 = pad + ci * (col_w + pad)
            ty = y
            _text(d, (x0 + 8 * SS, ty + title_h // 2), title.upper(), font("Bold", 24), TEXT, "lm")
            _text(d, (x0 + col_w - 8 * SS, ty + title_h // 2), f"TOP {cut} IN", font("Medium", 18), MUTED, "rm")
            ty += title_h
            for label, cx, anchor in cols:
                _text(d, (x0 + cx * SS, ty + hdr_h // 2), label, font("SemiBold", 17), MUTED, anchor)
            ty += hdr_h
            for i, s in enumerate(teams, 1):
                ry = ty + (i - 1) * row_h
                if s.abbrev in colors:
                    tint = tuple(int(c * 0.35 + bgc * 0.65) for c, bgc in zip(_bar_rgb(colors[s.abbrev]), BG))
                    d.rounded_rectangle((x0, ry + 2 * SS, x0 + col_w, ry + row_h - 2 * SS), radius=6 * SS, fill=tint)
                elif i % 2 == 0:
                    d.rectangle((x0, ry, x0 + col_w, ry + row_h), fill=ZEBRA)
                mid = ry + row_h // 2
                f = font("SemiBold", 22)
                strong = s.abbrev in colors
                _text(d, (x0 + 26 * SS, mid), str(i), f, MUTED, "rm")
                lg = logo(s.abbrev, 24)
                if lg:
                    img.alpha_composite(lg, (int(x0 + 60 * SS - lg.width / 2), int(mid - lg.height / 2)))
                _text(d, (x0 + 86 * SS, mid), s.abbrev, font("Bold", 22), TEXT, "lm")
                _text(d, (x0 + 268 * SS, mid), str(s.games_played), f, TEXT if strong else MUTED, "rm")
                _text(d, (x0 + 330 * SS, mid), str(s.points), font("Bold", 22), TEXT, "rm")
                _text(d, (x0 + 400 * SS, mid), s.l10, f, TEXT if strong else MUTED, "mm")
                _text(d, (x0 + 462 * SS, mid), s.streak, f, TEXT if strong else MUTED, "rm")
            if cut < len(teams):
                ly = ty + cut * row_h
                for dx in range(0, col_w, 12 * SS):
                    d.line((x0 + dx, ly, x0 + dx + 6 * SS, ly), fill=(110, 120, 140), width=SS)
        y += max(table_h(t) for t in pair)
    return _finish(img)
