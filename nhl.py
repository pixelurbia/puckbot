import asyncio
import logging
import aiohttp
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

BASE = "https://api-web.nhle.com/v1"
log = logging.getLogger(__name__)


@dataclass
class TeamInfo:
    abbrev: str
    name: str
    score: int
    team_id: int


@dataclass
class LiveGame:
    game_id: int
    state: str       # FUT PRE LIVE CRIT FINAL OFF
    period: int
    period_type: str # REG OT SO
    clock: str
    home: TeamInfo
    away: TeamInfo


@dataclass
class GoalDetails:
    scorer: str
    scorer_goals: int
    assist1: Optional[str]
    assist2: Optional[str]
    period: int
    period_type: str
    time: str
    empty_net: bool = False


@dataclass
class ScheduledGame:
    game_id: int
    game_type: int          # 1 preseason, 2 regular season, 3 playoffs
    state: str              # FUT PRE LIVE CRIT FINAL OFF
    date: str               # local date at the venue, YYYY-MM-DD
    start_utc: datetime
    venue: str
    neutral_site: bool
    home_abbrev: str
    away_abbrev: str
    home_score: Optional[int]
    away_score: Optional[int]
    last_period_type: str   # REG OT SO (finished games only)


@dataclass
class ScoringPlay:
    team: str
    scorer: str
    goals_to_date: int
    assists: list[str]
    period: int
    period_type: str
    time: str
    strength: str           # ev pp sh
    empty_net: bool
    highlight_url: Optional[str]


@dataclass
class Penalty:
    team: str
    player: str
    desc: str
    minutes: int
    period: int
    period_type: str
    time: str


@dataclass
class Shot:
    team: str
    kind: str       # goal, shot-on-goal, missed-shot, blocked-shot
    x: float        # rotated so the home team always attacks toward +x
    y: float


@dataclass
class GoalieLine:
    team: str
    name: str
    saves: int
    shots: int


@dataclass
class GameCard:
    game_id: int
    game_type: int
    state: str
    start_utc: datetime
    venue: str
    away: str
    home: str
    away_record: str
    home_record: str
    away_score: int
    home_score: int
    period: int
    period_type: str
    clock: str
    in_intermission: bool
    situation: str                      # latest situationCode, e.g. "1451"
    goals: list[ScoringPlay]            # shootout goals excluded
    penalties: list[Penalty]
    three_stars: list[str]
    tv: list[str]
    stats: dict[str, tuple]             # category -> (away, home), e.g. "sog": (22, 33)
    referees: list[str]
    linesmen: list[str]
    coaches: tuple[str, str]
    series: tuple[int, int]             # season-series wins (away, home)
    season_stats: dict[str, tuple]      # pregame only: key -> ((away, rank), (home, rank))
    leaders: list[tuple[str, str, str]] # pregame only: (category, away leader, home leader)
    goalie_leaders: tuple[list[str], list[str]]
    shots: list[Shot]
    goalies: list[GoalieLine]


@dataclass
class Standing:
    abbrev: str
    conference: str
    division: str
    games_played: int
    points: int
    record: str
    l10: str
    streak: str
    division_rank: int
    conference_rank: int
    wildcard_rank: int     # 0 for the top three in each division


def _full_name(p: dict) -> str:
    first = p.get("firstName", {}).get("default", "")
    last = p.get("lastName", {}).get("default", "")
    return f"{first} {last}".strip() or p.get("name", {}).get("default", "Unknown")


def _team_name(t: dict) -> str:
    name = t.get("name", {})
    if isinstance(name, dict) and name.get("default"):
        return name["default"]
    place = t.get("placeName", {}).get("default", "")
    common = t.get("commonName", {}).get("default", "")
    if place and common:
        return f"{place} {common}"
    return t.get("abbrev", "")


async def get_scores(session: aiohttp.ClientSession) -> list[LiveGame]:
    async with session.get(f"{BASE}/score/now") as r:
        r.raise_for_status()
        data = await r.json(content_type=None)

    games: list[LiveGame] = []
    for g in data.get("games", []):
        ht = g.get("homeTeam", {})
        at = g.get("awayTeam", {})
        clock = g.get("clock", {})
        pd = g.get("periodDescriptor", {})
        games.append(LiveGame(
            game_id=g["id"],
            state=g.get("gameState", ""),
            period=g.get("period", pd.get("number", 0)),
            period_type=pd.get("periodType", "REG"),
            clock=clock.get("timeRemaining", ""),
            home=TeamInfo(
                abbrev=ht.get("abbrev", ""),
                name=_team_name(ht),
                score=ht.get("score", 0),
                team_id=ht.get("id", 0),
            ),
            away=TeamInfo(
                abbrev=at.get("abbrev", ""),
                name=_team_name(at),
                score=at.get("score", 0),
                team_id=at.get("id", 0),
            ),
        ))
    return games


async def get_team_schedule(session: aiohttp.ClientSession, abbrev: str) -> list[ScheduledGame]:
    """All games of the team's current season, in date order."""
    async with session.get(f"{BASE}/club-schedule-season/{abbrev}/now") as r:
        r.raise_for_status()
        data = await r.json(content_type=None)

    games: list[ScheduledGame] = []
    for g in data.get("games", []):
        ht = g.get("homeTeam", {})
        at = g.get("awayTeam", {})
        games.append(ScheduledGame(
            game_id=g["id"],
            game_type=g.get("gameType", 0),
            state=g.get("gameState", ""),
            date=g.get("gameDate", ""),
            start_utc=datetime.fromisoformat(g["startTimeUTC"].replace("Z", "+00:00")),
            venue=g.get("venue", {}).get("default", ""),
            neutral_site=bool(g.get("neutralSite")),
            home_abbrev=ht.get("abbrev", ""),
            away_abbrev=at.get("abbrev", ""),
            home_score=ht.get("score"),
            away_score=at.get("score"),
            last_period_type=g.get("gameOutcome", {}).get("lastPeriodType", "REG"),
        ))
    games.sort(key=lambda x: x.start_utc)
    return games


async def _get_json(session: aiohttp.ClientSession, url: str) -> dict:
    async with session.get(url) as r:
        r.raise_for_status()
        return await r.json(content_type=None)


def _short_name(p: dict) -> str:
    return p.get("name", {}).get("default") or _full_name(p)


def _default(d: Optional[dict]) -> str:
    return (d or {}).get("default", "")


SHOT_KINDS = {"goal", "shot-on-goal", "missed-shot", "blocked-shot"}


def _scoring(landing: dict) -> list[ScoringPlay]:
    goals = []
    for period in landing.get("summary", {}).get("scoring", []):
        pd = period.get("periodDescriptor", {})
        if pd.get("periodType") == "SO":
            continue
        for goal in period.get("goals", []):
            goals.append(ScoringPlay(
                team=_default(goal.get("teamAbbrev")),
                scorer=_full_name(goal),
                goals_to_date=goal.get("goalsToDate", 0),
                assists=[_short_name(a) for a in goal.get("assists", [])],
                period=pd.get("number", 0),
                period_type=pd.get("periodType", "REG"),
                time=goal.get("timeInPeriod", ""),
                strength=goal.get("strength", "ev"),
                empty_net=goal.get("goalModifier") == "empty-net",
                highlight_url=goal.get("highlightClipSharingUrl"),
            ))
    return goals


def _penalties(landing: dict) -> list[Penalty]:
    out = []
    for period in landing.get("summary", {}).get("penalties", []):
        pd = period.get("periodDescriptor", {})
        for p in period.get("penalties", []):
            who = p.get("committedByPlayer") or {}
            if isinstance(who, dict) and who:
                player = f"{_default(who.get('firstName'))} {_default(who.get('lastName'))}".strip()
            else:
                served = p.get("servedBy")
                player = f"bench (served by {served if isinstance(served, str) else _default(served)})" if served else "bench"
            out.append(Penalty(
                team=_default(p.get("teamAbbrev")),
                player=player,
                desc=(p.get("descKey") or "penalty").replace("-", " "),
                minutes=p.get("duration", 0),
                period=pd.get("number", 0),
                period_type=pd.get("periodType", "REG"),
                time=p.get("timeInPeriod", ""),
            ))
    return out


def _three_stars(landing: dict) -> list[str]:
    stars = []
    for s in landing.get("summary", {}).get("threeStars", []):
        line = f"{_default(s.get('name'))} ({s.get('teamAbbrev', '')})"
        if s.get("position") == "G" and s.get("savePctg") is not None:
            line += f" · {float(s['savePctg']):.3f} SV%"
        elif s.get("points") is not None:
            line += f" · {s.get('goals', 0)}G {s.get('assists', 0)}A"
        stars.append(line)
    return stars


def _tv(landing: dict) -> list[str]:
    seen = []
    for b in sorted(landing.get("tvBroadcasts", []), key=lambda b: b.get("sequenceNumber", 0)):
        net = b.get("network")
        if net and net not in seen:
            seen.append(net)
    return seen


def _pregame(landing: dict, rail: dict):
    matchup = landing.get("matchup", {})
    leaders = []
    for c in matchup.get("skaterComparison", {}).get("leaders", []):
        a, h = c.get("awayLeader") or {}, c.get("homeLeader") or {}
        leaders.append((c.get("category", ""), f"{_short_name(a)} {a.get('value', '')}", f"{_short_name(h)} {h.get('value', '')}"))

    def goalies(side: dict) -> list[str]:
        out = []
        for g in sorted(side.get("leaders", []), key=lambda g: -g.get("gamesPlayed", 0))[:2]:
            sv = g.get("savePctg")
            out.append(f"{_short_name(g)} {g.get('record', '')} · {g.get('gaa') or 0:.2f} GAA · {sv:.3f}" if sv is not None else _short_name(g))
        return out

    gc = matchup.get("goalieComparison", {})
    season = {}
    ts = rail.get("teamSeasonStats", {})
    a, h = ts.get("awayTeam") or {}, ts.get("homeTeam") or {}
    for key in ("goalsForPerGamePlayed", "goalsAgainstPerGamePlayed", "ppPctg", "pkPctg", "faceoffWinningPctg"):
        if key in a and key in h:
            season[key] = ((a[key], a.get(f"{key}Rank")), (h[key], h.get(f"{key}Rank")))
    return leaders, (goalies(gc.get("awayTeam", {})), goalies(gc.get("homeTeam", {}))), season


def _shots_and_goalies(pbp: dict, away: str, home: str) -> tuple[list[Shot], list[GoalieLine], str]:
    team_by_id = {pbp.get("awayTeam", {}).get("id"): away, pbp.get("homeTeam", {}).get("id"): home}
    roster = {p.get("playerId"): p for p in pbp.get("rosterSpots", [])}
    shots: list[Shot] = []
    against: dict[int, list[int]] = {}   # goalie id -> [saves, shots]
    situation = ""
    for play in pbp.get("plays", []):
        situation = play.get("situationCode") or situation
        kind = play.get("typeDescKey")
        if kind not in SHOT_KINDS or play.get("periodDescriptor", {}).get("periodType") == "SO":
            continue
        d = play.get("details", {})
        team = team_by_id.get(d.get("eventOwnerTeamId"))
        if team is None:
            continue
        if kind in ("goal", "shot-on-goal") and d.get("goalieInNetId"):
            rec = against.setdefault(d["goalieInNetId"], [0, 0])
            rec[1] += 1
            if kind == "shot-on-goal":
                rec[0] += 1
        if d.get("xCoord") is None or d.get("yCoord") is None:
            continue
        x, y = float(d["xCoord"]), float(d["yCoord"])
        side = play.get("homeTeamDefendingSide")
        if side not in ("left", "right"):
            # no side given: a shot from the offensive zone is on the shooter's attacking end
            shooter_attacks_right = (x > 0) == (d.get("zoneCode") != "D")
            side = "left" if shooter_attacks_right == (team == home) else "right"
        if side == "right":
            x, y = -x, -y
        shots.append(Shot(team=team, kind=kind, x=x, y=y))

    goalies = []
    for gid, (saves, total) in against.items():
        p = roster.get(gid, {})
        goalies.append(GoalieLine(team=team_by_id.get(p.get("teamId"), ""), name=_full_name(p), saves=saves, shots=total))
    return shots, goalies, situation


async def get_game_card(session: aiohttp.ClientSession, game_id: int) -> GameCard:
    landing, rail, pbp = await asyncio.gather(
        _get_json(session, f"{BASE}/gamecenter/{game_id}/landing"),
        _get_json(session, f"{BASE}/gamecenter/{game_id}/right-rail"),
        _get_json(session, f"{BASE}/gamecenter/{game_id}/play-by-play"),
    )
    at, ht = landing.get("awayTeam", {}), landing.get("homeTeam", {})
    away, home = at.get("abbrev", ""), ht.get("abbrev", "")
    shots, goalies, situation = _shots_and_goalies(pbp, away, home)
    leaders, goalie_leaders, season = _pregame(landing, rail)
    info = rail.get("gameInfo", {})
    wins = rail.get("seasonSeriesWins", {})
    pd = landing.get("periodDescriptor", {})
    clock = landing.get("clock", {})
    venue = ", ".join(v for v in (_default(landing.get("venue")), _default(landing.get("venueLocation"))) if v)

    return GameCard(
        game_id=game_id,
        game_type=landing.get("gameType", 0),
        state=landing.get("gameState", ""),
        start_utc=datetime.fromisoformat(landing["startTimeUTC"].replace("Z", "+00:00")),
        venue=venue,
        away=away,
        home=home,
        away_record=at.get("record", ""),
        home_record=ht.get("record", ""),
        away_score=at.get("score") or 0,
        home_score=ht.get("score") or 0,
        period=pd.get("number", 0),
        period_type=pd.get("periodType", "REG"),
        clock=clock.get("timeRemaining", ""),
        in_intermission=bool(clock.get("inIntermission")),
        situation=situation,
        goals=_scoring(landing),
        penalties=_penalties(landing),
        three_stars=_three_stars(landing),
        tv=_tv(landing),
        stats={s["category"]: (s.get("awayValue"), s.get("homeValue")) for s in rail.get("teamGameStats", [])},
        referees=[_default(r.get("fullName")) for r in info.get("referees", [])],
        linesmen=[_default(r.get("fullName")) for r in info.get("linesmen", [])],
        coaches=(_default(info.get("awayTeam", {}).get("headCoach")), _default(info.get("homeTeam", {}).get("headCoach"))),
        series=(wins.get("awayTeamWins", 0), wins.get("homeTeamWins", 0)),
        season_stats=season,
        leaders=leaders,
        goalie_leaders=goalie_leaders,
        shots=shots,
        goalies=goalies,
    )


async def get_standings(session: aiohttp.ClientSession) -> list[Standing]:
    data = await _get_json(session, f"{BASE}/standings/now")
    out = []
    for s in data.get("standings", []):
        out.append(Standing(
            abbrev=_default(s.get("teamAbbrev")),
            conference=s.get("conferenceName", ""),
            division=s.get("divisionName", ""),
            games_played=s.get("gamesPlayed", 0),
            points=s.get("points", 0),
            record=f"{s.get('wins', 0)}-{s.get('losses', 0)}-{s.get('otLosses', 0)}",
            l10=f"{s.get('l10Wins', 0)}-{s.get('l10Losses', 0)}-{s.get('l10OtLosses', 0)}",
            streak=f"{s.get('streakCode', '')}{s.get('streakCount', '')}",
            division_rank=s.get("divisionSequence", 0),
            conference_rank=s.get("conferenceSequence", 0),
            wildcard_rank=s.get("wildcardSequence", 0),
        ))
    return out


async def get_goal_details(
    session: aiohttp.ClientSession,
    game_id: int,
    home_score: int,
    away_score: int,
) -> Optional[GoalDetails]:
    """Find the goal event matching the exact score line."""
    async with session.get(f"{BASE}/gamecenter/{game_id}/play-by-play") as r:
        r.raise_for_status()
        data = await r.json(content_type=None)

    roster: dict[int, str] = {}
    for p in data.get("rosterSpots", []):
        pid = p.get("playerId")
        fn = p.get("firstName", {}).get("default", "")
        ln = p.get("lastName", {}).get("default", "")
        if pid:
            roster[pid] = f"{fn} {ln}".strip()

    # Search from the end — find the goal with matching score line
    for play in reversed(data.get("plays", [])):
        if play.get("typeDescKey") != "goal":
            continue
        details = play.get("details", {})
        if details.get("homeScore") == home_score and details.get("awayScore") == away_score:
            pd = play.get("periodDescriptor", {})
            scorer_id = details.get("scoringPlayerId")
            a1_id = details.get("assist1PlayerId")
            a2_id = details.get("assist2PlayerId")
            return GoalDetails(
                scorer=roster.get(scorer_id, "Unknown") if scorer_id else "Unknown",
                scorer_goals=details.get("scoringPlayerTotal", 0),
                assist1=roster.get(a1_id) if a1_id else None,
                assist2=roster.get(a2_id) if a2_id else None,
                period=pd.get("number", 0),
                period_type=pd.get("periodType", "REG"),
                time=play.get("timeInPeriod", ""),
                empty_net=details.get("goalieInNetId") is None,
            )

    log.warning("No matching goal found for game %s at score %s-%s", game_id, home_score, away_score)
    return None
