from __future__ import annotations

import io
import math

from PIL import Image, ImageDraw, ImageFont

from nhl import GameCard
from teams import TEAM_COLORS

SS = 2                 # supersampling factor for smooth edges
FT = 5 * SS            # pixels per foot
PAD = 16 * SS
LEGEND = 56 * SS
W = 200 * FT + 2 * PAD
H = 85 * FT + 2 * PAD + LEGEND

ICE = "#F5F8FB"
BOARDS = "#8A96A3"
RED = "#E39A9A"
BLUE = "#9DB8E0"
CREASE = "#D8E6F7"
BG = "#0B1120"
TEXT = "#E6EAF0"


def _px(x: float, y: float) -> tuple[float, float]:
    return PAD + (x + 100) * FT, PAD + (42.5 - y) * FT


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def team_colors(away: str, home: str) -> tuple[str, str]:
    a1, a2 = TEAM_COLORS.get(away, ("#1F4E79", "#000000"))
    h1, _ = TEAM_COLORS.get(home, ("#C8102E", "#000000"))
    if math.dist(_rgb(a1), _rgb(h1)) < 120:
        a1 = a2
    return a1, h1


def _font(size: int):
    try:
        return ImageFont.load_default(size=size * SS)
    except TypeError:  # Pillow < 10.1 has only the fixed bitmap font
        return ImageFont.load_default()


def _rink(d: ImageDraw.ImageDraw):
    x0, y0 = _px(-100, 42.5)
    x1, y1 = _px(100, -42.5)
    d.rounded_rectangle((x0, y0, x1, y1), radius=28 * FT, fill=ICE, outline=BOARDS, width=3 * SS)

    def vline(x, color, width_ft):
        half = 42.5 if abs(x) < 72 else math.sqrt(28 ** 2 - (abs(x) - 72) ** 2) + 14.5
        a, b = _px(x, half - 0.5), _px(x, -half + 0.5)
        d.line((a, b), fill=color, width=max(1, int(width_ft * FT)))

    vline(0, RED, 1)
    vline(-25, BLUE, 1)
    vline(25, BLUE, 1)
    vline(-89, RED, 0.3)
    vline(89, RED, 0.3)

    def circle(cx, cy, r, outline, width=1, fill=None):
        a, b = _px(cx - r, cy + r), _px(cx + r, cy - r)
        d.ellipse((a, b), outline=outline, width=width * SS, fill=fill)

    circle(0, 0, 15, BLUE, 2)
    for sx in (-1, 1):
        for sy in (-1, 1):
            circle(sx * 69, sy * 22, 15, RED, 2)
            circle(sx * 69, sy * 22, 1, RED, 1, fill=RED)
            circle(sx * 20, sy * 22, 1, RED, 1, fill=RED)
        # crease and net
        cx = sx * 89
        a, b = _px(cx - 6, 6), _px(cx + 6, -6)
        start, end = (90, 270) if sx > 0 else (270, 90)
        d.pieslice((a, b), start, end, fill=CREASE, outline=RED, width=SS)
        n0, n1 = _px(cx, 3), _px(cx + sx * 3.5, -3)
        d.rectangle((min(n0[0], n1[0]), n0[1], max(n0[0], n1[0]), n1[1]), outline=BOARDS, width=SS)


def _star(d: ImageDraw.ImageDraw, x: float, y: float, r: float, fill: str, outline: str):
    pts = []
    for i in range(10):
        rad = r if i % 2 == 0 else r * 0.45
        ang = -math.pi / 2 + i * math.pi / 5
        pts.append((x + rad * math.cos(ang), y + rad * math.sin(ang)))
    d.polygon(pts, fill=fill, outline=outline)


def _marker(d: ImageDraw.ImageDraw, kind: str, x: float, y: float, r: float, c: str, outline: str = "#FFFFFF"):
    if kind == "goal":
        _star(d, x, y, r * 1.9, c, "#111111" if outline == "#FFFFFF" else outline)
    elif kind == "shot-on-goal":
        d.ellipse((x - r, y - r, x + r, y + r), fill=c, outline=outline, width=SS)
    elif kind == "missed-shot":
        d.ellipse((x - r, y - r, x + r, y + r), outline=c, width=2 * SS)
    else:
        k = r * 0.8
        d.line((x - k, y - k, x + k, y + k), fill=c, width=2 * SS)
        d.line((x - k, y + k, x + k, y - k), fill=c, width=2 * SS)


def render(card: GameCard) -> bytes:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    _rink(d)

    away_c, home_c = team_colors(card.away, card.home)
    color = {card.away: away_c, card.home: home_c}

    label_font = _font(44)
    for team, x in ((card.away, -50), (card.home, 50)):
        cx, cy = _px(x, 0)
        r, g, b = _rgb(color[team])
        faint = tuple(int(c * 0.18 + 245 * 0.82) for c in (r, g, b))
        d.text((cx, cy), team, fill=faint, font=label_font, anchor="mm")

    r = 1.7 * FT
    order = {"blocked-shot": 0, "missed-shot": 1, "shot-on-goal": 2, "goal": 3}
    for s in sorted(card.shots, key=lambda s: order[s.kind]):
        x, y = _px(s.x, s.y)
        _marker(d, s.kind, x, y, r, color.get(s.team, "#555555"))

    legend_font = _font(15)
    ly = H - LEGEND / 2
    for team, x_frac, anchor in ((card.away, 0.02, "lm"), (card.home, 0.98, "rm")):
        mine = [s for s in card.shots if s.team == team]
        goals = sum(1 for s in mine if s.kind == "goal")
        on_goal = goals + sum(1 for s in mine if s.kind == "shot-on-goal")
        text = f"{team}  {goals} G · {on_goal} on goal · {len(mine)} attempts"
        d.text((W * x_frac, ly), text, fill=color[team] if _luma(color[team]) > 60 else TEXT, font=legend_font, anchor=anchor)

    # the bundled font has no ★●○✕ glyphs, so the key draws the same markers used on the ice
    items = [("goal", "goal"), ("shot-on-goal", "on goal"), ("missed-shot", "missed"), ("blocked-shot", "blocked")]
    gap, mr = 8 * SS, 6 * SS
    widths = [2 * mr + gap + d.textlength(label, font=legend_font) for _, label in items]
    x = W / 2 - (sum(widths) + 3 * 3 * gap) / 2
    for (kind, label), w in zip(items, widths):
        _marker(d, kind, x + mr, ly, mr, TEXT, outline=BG)
        d.text((x + 2 * mr + gap, ly), label, fill=TEXT, font=legend_font, anchor="lm")
        x += w + 3 * gap

    img = img.resize((W // SS, H // SS), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _luma(hex_color: str) -> float:
    r, g, b = _rgb(hex_color)
    return 0.299 * r + 0.587 * g + 0.114 * b
