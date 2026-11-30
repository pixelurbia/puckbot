import json
import os

STATE_FILE = "state.json"
AUTOPOSTED_KEEP = 200


class BotState:
    def __init__(self):
        data = self._load()
        self.watched_teams: set[str] = set(data.get("watched_teams", []))
        # game_id -> {"home_score": int, "away_score": int, "state": str}
        self.game_cache: dict[int, dict] = {}
        # game_id -> [[channel_id, message_id], ...] for live cards still being edited
        self.cards: dict[int, list[list[int]]] = {int(k): v for k, v in data.get("cards", {}).items()}
        # game IDs already auto-posted, so a restart or a second watched team doesn't post again
        self.autoposted: list[int] = data.get("autoposted", [])
        # team abbrev -> Discord user IDs who want to be tagged on that team's alerts
        self.followers: dict[str, set[int]] = {
            team: set(ids) for team, ids in data.get("followers", {}).items() if ids
        }

    def add_team(self, abbrev: str) -> bool:
        abbrev = abbrev.upper()
        if abbrev in self.watched_teams:
            return False
        self.watched_teams.add(abbrev)
        self._save()
        return True

    def remove_team(self, abbrev: str) -> bool:
        abbrev = abbrev.upper()
        if abbrev not in self.watched_teams:
            return False
        self.watched_teams.discard(abbrev)
        self._save()
        return True

    def add_card(self, game_id: int, channel_id: int, message_id: int):
        self.cards.setdefault(game_id, []).append([channel_id, message_id])
        self._save()

    def drop_message(self, game_id: int, channel_id: int, message_id: int):
        remaining = [m for m in self.cards.get(game_id, []) if m != [channel_id, message_id]]
        if remaining:
            self.cards[game_id] = remaining
        else:
            self.cards.pop(game_id, None)
        self._save()

    def drop_card(self, game_id: int):
        if self.cards.pop(game_id, None) is not None:
            self._save()

    def mark_autoposted(self, game_id: int):
        if game_id not in self.autoposted:
            self.autoposted = (self.autoposted + [game_id])[-AUTOPOSTED_KEEP:]
            self._save()

    def follow(self, abbrev: str, user_id: int) -> bool:
        abbrev = abbrev.upper()
        users = self.followers.setdefault(abbrev, set())
        if user_id in users:
            return False
        users.add(user_id)
        self._save()
        return True

    def unfollow(self, abbrev: str, user_id: int) -> bool:
        abbrev = abbrev.upper()
        users = self.followers.get(abbrev)
        if not users or user_id not in users:
            return False
        users.discard(user_id)
        if not users:
            del self.followers[abbrev]
        self._save()
        return True

    def followed_by(self, user_id: int) -> set[str]:
        return {team for team, users in self.followers.items() if user_id in users}

    def followers_of(self, *abbrevs: str) -> set[int]:
        out: set[int] = set()
        for abbrev in abbrevs:
            out |= self.followers.get(abbrev.upper(), set())
        return out

    def _load(self) -> dict:
        if os.path.exists(STATE_FILE):
            with open(STATE_FILE) as f:
                text = f.read()
            return json.loads(text) if text.strip() else {}
        return {}

    def _save(self):
        # written in place: the service may only write this one file, not create new ones beside it
        with open(STATE_FILE, "w") as f:
            json.dump({
                "watched_teams": sorted(self.watched_teams),
                "cards": {str(k): v for k, v in self.cards.items()},
                "autoposted": self.autoposted,
                "followers": {team: sorted(users) for team, users in sorted(self.followers.items())},
            }, f, indent=2)
