"""One-off: add followers to state.json from a list of Discord usernames and teams.

Input file, a username then one or more teams per line:
    someuser, Wild, Stars
    somefan, DAL
    # comments and blank lines are skipped

Names are looked up in the server by username, display name or nickname. Anything that
doesn't match exactly one member is reported and skipped, never guessed.

    venv/bin/python backfill_follows.py follows.txt            # dry run: show what would change
    systemctl stop puckbot
    venv/bin/python backfill_follows.py follows.txt --apply    # write state.json
    systemctl start puckbot

The bot must be stopped for --apply: it keeps state in memory and would overwrite the file.
"""
from __future__ import annotations

import argparse
import asyncio
import os

import aiohttp
from dotenv import load_dotenv

from config import GUILD_ID
from teams import TEAM_NAMES, resolve_team
API = "https://discord.com/api/v10"


def parse(path: str) -> list[tuple[int, str, str]]:
    rows = []
    with open(path) as f:
        for n, line in enumerate(f, 1):
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            parts = [p.strip() for p in line.split(",")]
            if len(parts) == 1:
                parts = line.rsplit(" ", 1)
            name, teams = parts[0].lstrip("@"), [t for t in parts[1:] if t]
            rows.extend((n, name, team) for team in teams)
    return rows


async def find_member(session: aiohttp.ClientSession, name: str) -> tuple[int | None, str]:
    async with session.get(f"{API}/guilds/{GUILD_ID}/members/search",
                           params={"query": name, "limit": 25}) as resp:
        if resp.status == 429:
            await asyncio.sleep((await resp.json()).get("retry_after", 2))
            return await find_member(session, name)
        resp.raise_for_status()
        members = await resp.json()
    want = name.casefold()
    by_username = [m for m in members if m["user"]["username"].casefold() == want]
    hits = by_username or [
        m for m in members
        if want in {(m.get("nick") or "").casefold(), (m["user"].get("global_name") or "").casefold()}
    ]
    if len(hits) == 1:
        return int(hits[0]["user"]["id"]), hits[0]["user"]["username"]
    if not hits:
        close = ", ".join(m["user"]["username"] for m in members[:5])
        return None, "no exact match" + (f" (similar: {close})" if close else "")
    return None, "matches several members: " + ", ".join(m["user"]["username"] for m in hits)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--apply", action="store_true", help="write state.json (stop the bot first)")
    args = ap.parse_args()

    load_dotenv()
    if not GUILD_ID:
        raise SystemExit("Set guild_id in config.yaml first.")
    headers = {"Authorization": f"Bot {os.environ['DISCORD_TOKEN']}"}
    rows = parse(args.file)
    plan: list[tuple[int, str, str]] = []
    problems = 0

    async with aiohttp.ClientSession(headers=headers) as session:
        ids: dict = {}
        for n, name, team_text in rows:
            abbrev = resolve_team(team_text)
            if abbrev is None:
                print(f"line {n}: skip {name!r}: unknown team {team_text!r}")
                problems += 1
                continue
            if name not in ids:
                ids[name] = await find_member(session, name)
            user_id, info = ids[name]
            if user_id is None:
                print(f"line {n}: skip {name!r}: {info}")
                problems += 1
                continue
            plan.append((user_id, info, abbrev))

    from state import BotState  # imported late so a dry run never touches the file
    state = BotState()
    new = [(u, name, t) for u, name, t in plan if u not in state.followers.get(t, set())]
    for u, name, t in new:
        print(f"follow  {name} ({u}) -> {TEAM_NAMES[t]}")
    print(f"\n{len(new)} new follow(s), {len(plan) - len(new)} already in place, {problems} skipped")

    if not args.apply:
        print("Dry run; nothing written. Re-run with --apply after `systemctl stop puckbot`.")
        return
    for u, _, t in new:
        state.follow(t, u)  # saves after each one, in place
    print("state.json updated. Start the bot again: systemctl start puckbot")


if __name__ == "__main__":
    asyncio.run(main())
