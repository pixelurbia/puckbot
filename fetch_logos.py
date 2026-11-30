"""Download the 32 NHL team logos into assets/logos/ as PNGs (run once after install).

Team logos are NHL trademarks, so they aren't included in this repo. This fetches the
dark-background versions from the NHL's own asset server and converts them to 256px-tall PNGs.

    pip install resvg_py          # SVG renderer, only needed for this script
    python fetch_logos.py         # skips logos you already have; --force to redo them
"""
from __future__ import annotations

import io
import os
import sys
import urllib.request

from PIL import Image

from teams import TEAM_NAMES

URL = "https://assets.nhle.com/logos/nhl/svg/{abbrev}_dark.svg"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "logos")
HEIGHT = 256


def main() -> None:
    try:
        import resvg_py
    except ImportError:
        raise SystemExit("This script needs resvg_py:  pip install resvg_py")
    force = "--force" in sys.argv
    os.makedirs(OUT, exist_ok=True)
    failed = []
    for abbrev in sorted(TEAM_NAMES):
        path = os.path.join(OUT, f"{abbrev}.png")
        if os.path.exists(path) and not force:
            continue
        try:
            # the NHL's server rejects Python's default User-Agent
            req = urllib.request.Request(URL.format(abbrev=abbrev), headers={"User-Agent": "PuckBot logo fetcher"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                svg = resp.read().decode()
            png = bytes(resvg_py.svg_to_bytes(svg_string=svg, height=HEIGHT * 3))
            img = Image.open(io.BytesIO(png)).convert("RGBA")
            img = img.crop(img.getbbox() or (0, 0, *img.size))  # trim the SVG's empty margin
            img = img.resize((round(img.width * HEIGHT / img.height), HEIGHT), Image.Resampling.LANCZOS)
            img.save(path, optimize=True)
            print(f"{abbrev}  ok")
        except Exception as exc:
            failed.append(abbrev)
            print(f"{abbrev}  failed: {exc}")
    have = len([f for f in os.listdir(OUT) if f.endswith(".png")])
    print(f"\n{have} logos in {OUT}" + (f"; failed: {', '.join(failed)}" if failed else ""))
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
