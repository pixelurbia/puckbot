_PERIOD_NAMES = {1: "1st", 2: "2nd", 3: "3rd"}


def _period_str(period: int, period_type: str) -> str:
    if period_type == "OT":
        return "OT"
    if period_type == "SO":
        return "SO"
    return _PERIOD_NAMES.get(period, f"P{period}")
