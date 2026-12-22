"""Run with: python3 test_forecast.py"""

from datetime import date, timedelta

import forecast as f

DAYS = [(date(2026, 12, 27) + timedelta(n)).isoformat() for n in range(8)]


def fake(rain):
    """Every model gives the same mild weather, rain chosen per model."""
    data = {"days": DAYS, "rain": {m["id"]: [rain(m)] * 8 for m in f.MODELS}}
    for key, value in {"gust": 40, "tmax": 9, "tmin": -0.3, "cloud": 20}.items():
        data[key] = {m["id"]: [value] * 8 for m in f.MODELS}
    return data


# Weighted median: one heavy vote beats two light ones
assert f.weighted_median([(0, 3), (5, 1), (9, 1)]) == 0
assert f.weighted_median([]) is None

# Coarse models wet, fine-mesh dry: the day must be flagged
flags = f.checks(fake(lambda m: 0 if m["fine"] else 4), range(1, 8))
assert "only the coarse models see rain" in flags[0], flags

# A short-range model has no vote on day 6
assert all(not m["fine"] for _, _, m in f.votes(fake(lambda m: 0), "rain", 6))

# Issue text survives the round trip, including a human edit, month change and Windows line ends
city = {"name": "Paris", "meteoblue": "https://example.com"}
body = f.build_issue([(city, fake(lambda m: 0))], range(1, 8))
assert "-0/" not in body
edited = body.replace("Mon 28: ☀️ 0/9°C, rain 0 mm, gusts 40 km/h", "Mon 28: 🌧️ -2/7°C, rain 6 mm, gusts 65 km/h, stay in!")
assert edited != body
days = f.parse_final(edited.replace("\n", "\r\n"), date(2026, 12, 27))["Paris"]["days"]
assert len(days) == 7 and "2027-01-03" in days, days
assert days["2026-12-28"] == {"tmin": -2, "tmax": 7, "rain": 6.0, "gust": 65}
print("ok")
