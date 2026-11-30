from typing import Optional

from discord import app_commands

TEAM_NAMES = {
    "ANA": "Anaheim Ducks",       "BOS": "Boston Bruins",
    "BUF": "Buffalo Sabres",      "CGY": "Calgary Flames",
    "CAR": "Carolina Hurricanes", "CHI": "Chicago Blackhawks",
    "COL": "Colorado Avalanche",  "CBJ": "Columbus Blue Jackets",
    "DAL": "Dallas Stars",        "DET": "Detroit Red Wings",
    "EDM": "Edmonton Oilers",     "FLA": "Florida Panthers",
    "LAK": "Los Angeles Kings",   "MIN": "Minnesota Wild",
    "MTL": "Montreal Canadiens",  "NSH": "Nashville Predators",
    "NJD": "New Jersey Devils",   "NYI": "New York Islanders",
    "NYR": "New York Rangers",    "OTT": "Ottawa Senators",
    "PHI": "Philadelphia Flyers", "PIT": "Pittsburgh Penguins",
    "SJS": "San Jose Sharks",     "SEA": "Seattle Kraken",
    "STL": "St. Louis Blues",     "TBL": "Tampa Bay Lightning",
    "TOR": "Toronto Maple Leafs", "UTA": "Utah Mammoth",
    "VAN": "Vancouver Canucks",   "VGK": "Vegas Golden Knights",
    "WSH": "Washington Capitals", "WPG": "Winnipeg Jets",
}

NHL_TEAMS = set(TEAM_NAMES)

# Home arena city — the NHL schedule API only gives the arena name
TEAM_CITY = {
    "ANA": "Anaheim, CA",       "BOS": "Boston, MA",        "BUF": "Buffalo, NY",
    "CGY": "Calgary, AB",       "CAR": "Raleigh, NC",       "CHI": "Chicago, IL",
    "COL": "Denver, CO",        "CBJ": "Columbus, OH",      "DAL": "Dallas, TX",
    "DET": "Detroit, MI",       "EDM": "Edmonton, AB",      "FLA": "Sunrise, FL",
    "LAK": "Los Angeles, CA",   "MIN": "Saint Paul, MN",    "MTL": "Montreal, QC",
    "NSH": "Nashville, TN",     "NJD": "Newark, NJ",        "NYI": "Elmont, NY",
    "NYR": "New York, NY",      "OTT": "Ottawa, ON",        "PHI": "Philadelphia, PA",
    "PIT": "Pittsburgh, PA",    "SJS": "San Jose, CA",      "SEA": "Seattle, WA",
    "STL": "St. Louis, MO",     "TBL": "Tampa, FL",         "TOR": "Toronto, ON",
    "UTA": "Salt Lake City, UT", "VAN": "Vancouver, BC",    "VGK": "Las Vegas, NV",
    "WSH": "Washington, DC",    "WPG": "Winnipeg, MB",
}

# (primary, secondary) colours for the shot map; the secondary is used when both teams' primaries clash
TEAM_COLORS = {
    "ANA": ("#F47A38", "#000000"), "BOS": ("#FFB81C", "#000000"), "BUF": ("#003087", "#FFB81C"),
    "CGY": ("#C8102E", "#F1BE48"), "CAR": ("#CE1126", "#000000"), "CHI": ("#CF0A2C", "#000000"),
    "COL": ("#6F263D", "#236192"), "CBJ": ("#002654", "#CE1126"), "DAL": ("#006847", "#8F8F8C"),
    "DET": ("#CE1126", "#000000"), "EDM": ("#041E42", "#FF4C00"), "FLA": ("#C8102E", "#041E42"),
    "LAK": ("#111111", "#A2AAAD"), "MIN": ("#154734", "#A6192E"), "MTL": ("#AF1E2D", "#192168"),
    "NSH": ("#FFB81C", "#041E42"), "NJD": ("#CE1126", "#000000"), "NYI": ("#00539B", "#F47D30"),
    "NYR": ("#0038A8", "#CE1126"), "OTT": ("#DA1A32", "#000000"), "PHI": ("#F74902", "#000000"),
    "PIT": ("#FCB514", "#000000"), "SJS": ("#006D75", "#EA7200"), "SEA": ("#001628", "#68A2B9"),
    "STL": ("#002F87", "#FCB514"), "TBL": ("#002868", "#6B7280"), "TOR": ("#00205B", "#A2AAAD"),
    "UTA": ("#6CACE4", "#010101"), "VAN": ("#00205B", "#00843D"), "VGK": ("#B4975A", "#333F42"),
    "WSH": ("#C8102E", "#041E42"), "WPG": ("#041E42", "#AC162C"),
}

# Neutral-site / outdoor venues (Global Series, Stadium Series, Winter Classic, Heritage Classic)
VENUE_CITY = {
    "Veikkaus Arena": "Tampere, Finland",
    "PSD Bank Dome": "Düsseldorf, Germany",
    "Rice-Eccles Stadium": "Salt Lake City, UT",
    "AT&T Stadium": "Arlington, TX",
    "Princess Auto Stadium": "Winnipeg, MB",
}


def _norm(text: str) -> str:
    return " ".join(text.lower().replace(".", " ").replace("-", " ").split())


def _search_text(abbrev: str) -> str:
    # full name + arena city, so "raleigh" or "saint paul" also find their team
    return _norm(f"{abbrev} {TEAM_NAMES[abbrev]} {TEAM_CITY[abbrev].split(',')[0]}")


def match_teams(query: str, pool: Optional[set[str]] = None) -> list[str]:
    """Team codes matching a code, name, nickname or city fragment, best matches first."""
    pool = NHL_TEAMS if pool is None else pool
    q = _norm(query)
    if not q:
        return sorted(pool, key=lambda a: TEAM_NAMES[a])

    def rank(a: str) -> Optional[int]:
        text = _search_text(a)
        if a.lower() == q:
            return 0
        if _norm(TEAM_NAMES[a]).startswith(q):
            return 1
        if any(word.startswith(q) for word in text.split()):
            return 2
        if q in text:
            return 3
        return None

    ranked = [(r, TEAM_NAMES[a], a) for a in pool if (r := rank(a)) is not None]
    return [a for _, _, a in sorted(ranked)]


def resolve_team(text: str, pool: Optional[set[str]] = None) -> Optional[str]:
    """Turn what the user typed into a team code, or None if it's unknown or ambiguous."""
    matches = match_teams(text, pool)
    if not matches:
        return None
    if len(matches) == 1 or matches[0].lower() == text.strip().lower():
        return matches[0]
    exact = [a for a in matches if _norm(TEAM_NAMES[a]) == _norm(text)]
    return exact[0] if exact else None


def unknown_team_message(text: str) -> str:
    return f"Couldn't find one team matching `{text}`. Start typing a team name or city and pick it from the list."


def team_choices(current: str, pool: Optional[set[str]] = None) -> list[app_commands.Choice[str]]:
    # Discord shows at most 25 autocomplete options
    return [app_commands.Choice(name=f"{TEAM_NAMES[a]} ({a})", value=a) for a in match_teams(current, pool)[:25]]


async def team_autocomplete(interaction, current: str) -> list[app_commands.Choice[str]]:
    return team_choices(current)
