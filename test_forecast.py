"""Run with: python3 test_forecast.py"""

import json
import tempfile
from datetime import date, timedelta
from pathlib import Path

import forecast as f

DAYS = [(date(2026, 12, 27) + timedelta(n)).isoformat() for n in range(8)]


def fake(rain):
    """Every model gives the same mild weather, rain chosen per model."""
    data = {
        "days": DAYS,
        "rain": {m["id"]: [rain(m)] * 8 for m in f.MODELS},
        "rain3h": {},
        "rain1h": {},
    }
    for key, value in {"gust": 40, "tmax": 9, "tmin": -0.3, "cloud": 20}.items():
        data[key] = {m["id"]: [value] * 8 for m in f.MODELS}
    return data


# Weighted median: one heavy vote beats two light ones
assert f.weighted_median([(0, 3), (5, 1), (9, 1)]) == 0
assert f.weighted_median([]) is None

# Coarse models wet, fine-mesh dry: the day must be flagged
flags = f.checks(fake(lambda m: 0 if m["fine"] else 4), range(1, 8))
assert flags.startswith("1. **Mon 28**: Rain or dry? The coarse models see rain"), flags

# One model far from the others is not worth a look, half of the votes are
wide = fake(lambda m: 0)
assert f.checks(wide, range(1, 8)).startswith("Nothing unusual")
wide["gust"]["jma_gsm"] = [120] * 8
assert f.checks(wide, range(1, 8)).startswith("Nothing unusual")
for n, m in enumerate(f.MODELS):
    wide["gust"][m["id"]] = [40 + 40 * (n % 2)] * 8
flags = f.checks(wide, range(1, 8))
assert (
    "How windy? Most votes say 40 to 80 km/h, the draft 40." in flags
    and flags.count("**") == 2 * f.SHOWN_CHECKS
)
assert flags.endswith("also unsure: Thu 31, Fri 1, Sat 2, Sun 3."), flags

# Temperatures by part of the day skip models that stop before the end of it
hourly = {
    f"temperature_2m_{m['id']}": [5] * 6 + [6] * 6 + [9] * 6 + [7] * 6 for m in f.MODELS
}
hourly[f"temperature_2m_{f.MODELS[0]['id']}"] = [30] * 20 + [None] * 4
assert f.day_averages(hourly, "temperature_2m", 0) == [5, 6, 9, 7]
assert f.day_averages(hourly, "temperature_2m", 1) is None

# Winter: dark until 8:00 and from 17:00, so the morning is a day and the evening a night
hourly = {f"is_day_{f.MODELS[3]['id']}": [0] * 9 + [1] * 8 + [0] * 7}
assert f.day_nights(hourly, 0) == [True, False, False, True]
assert f.day_nights(hourly, 1) is None

# Gusts: the strongest of each part, stamped at the end of the hour. Models without gusts are skipped
hourly = {
    f"wind_gusts_10m_{m['id']}": [99] + [20] * 5 + [30] + [10] * 6 + [70] * 6 + [40] * 6
    for m in f.MODELS[1:]
}
assert f.day_gusts(hourly, 0) == [30, 10, 70, 40]
assert f.day_gusts(hourly, 1) is None

# Direction of the strongest gust: 350° and 10° make north, not south. No arrow when models disagree
for n, m in enumerate(f.MODELS[1:]):
    hourly[f"wind_direction_10m_{m['id']}"] = (
        [0] + [350 + 20 * (n % 2)] * 6 + [90] * 6 + [180 * (n % 2)] * 6 + [270] * 6
    )
north, east, unsure, west = f.day_directions(hourly, 0)
assert min(north, 360 - north) <= 10 and (east, unsure, west) == (90, None, 270)
assert f.day_directions(hourly, 1) == [None] * 4

# A short-range model has no vote on day 6
assert all(not m["fine"] for _, _, m in f.votes(fake(lambda m: 0), "rain", 6))

# Issue text survives the round trip, including a human edit, month change and Windows line ends
city = {"name": "Paris", "meteoblue": "https://example.com"}
body = f.build_issue([(city, fake(lambda m: 0))], range(1, 8))
assert "-0/" not in body
edited = body.replace(
    "Mon 28: ☀️ 0/9°C, dry, gusts 40 km/h",
    "Mon 28: 🌧️ -2/7°C, heavy rain in the morning (6 mm), gusts 65 km/h, stay in this evening!",
)
assert edited != body
days = f.parse_final(edited.replace("\n", "\r\n"), date(2026, 12, 27))["Paris"]["days"]
assert len(days) == 7 and "2027-01-03" in days, days
assert days["2026-12-28"] == {
    "tmin": -2,
    "tmax": 7,
    "gust": 65,
    "rain": 6.0,
    "level": "heavy",
    "when": ["morning"],
    "maybe": False,
}
assert days["2026-12-29"]["rain"] == 0
assert (
    f.parse_rain(", rain 2 mm, gusts 40 km/h")["rain"] == 2
)  # issues opened before rain was in words
assert f.parse_rain(", hail in the afternoon, thunderstorms in the evening")[
    "when"
] == ["afternoon", "evening"]
assert f.parse_rain(", dry, no rain in the evening")["rain"] == 0
assert f.falling("Train to Lyon, no more snow, hail and thunderstorms") == {
    "hail",
    "thunder",
}
assert f.parse_rain(", dry in the morning, heavy showers in the afternoon")["when"] == [
    "afternoon"
]

# Title gives the dates, with both months when the week crosses one
assert f.title("2026-12-23", "2026-12-29") == "Wed 23 to Tue 29 December"
assert body.count("*Mon 28 December to Sun 3 January*") == 1

# With charts, the images replace the timing table and the message is still read back
drawn = f.build_issue(
    [({"name": "Saint Malo", "meteoblue": ""}, fake(lambda m: 0))],
    range(1, 8),
    "2026-12-27-1523",
)
assert (
    "(../blob/main/data/charts/2026-12-27-1523-Saint-Malo-rain.png?raw=true)" in drawn
)
assert "**Rain timing**" not in drawn and "**Rain timing**" in body
assert len(f.parse_final(drawn, date(2026, 12, 27))["Saint Malo"]["days"]) == 7

# Hourly rain is stamped at the end of the hour: 1 mm at 03:00 fell before 03:00, so it is in the first block
hours = [0] * 24
hours[3] = 1
assert f.three_hours(hours) == [1, 0, 0, 0, 0, 0, 0, 0]
assert f.three_hours([None] * 24) == [None] * 8


# Same 7 mm: one hour in the morning, or seven hours from noon
def seven(hours):
    data = fake(lambda m: 7)
    data["rain1h"] = {
        m["id"]: ([7 / len(hours) if h in hours else 0 for h in range(24)] * 8)[:-1]
        for m in f.MODELS
    }
    return data


for hours, words in (
    ([8], "heavy rain in the morning (7 mm)"),
    (range(12, 19), "moderate rain in the afternoon and evening (7 mm)"),
):
    line = f.message(seven(hours), range(1, 8))
    assert line.count(words) == 7, line
three = f.rain_text(seven([1, 8, 14]), 1, {"wet": 0.5, "tmax": 9, "unsure": True})
assert (
    three == "maybe moderate rain in the early hours and morning and afternoon (7 mm)"
), three
assert f.parse_rain(f", {three}, gusts 9 km/h") == {
    "rain": 7,
    "level": "moderate",
    "when": list(f.PARTS[:3]),
    "maybe": True,
}

# Models agree on the amount but not on when
spread = seven([8])
for n, m in enumerate(f.MODELS):
    spread["rain1h"][m["id"]] = ([7 if h == n % 4 * 6 else 0 for h in range(24)] * 8)[
        :-1
    ]
words = f.rain_text(spread, 6, f.summary(spread, 6))
assert words == "heavy rain at some point (7 mm)", words
assert f.parse_rain(f", {words}") == {
    "rain": 7,
    "level": "heavy",
    "when": [],
    "maybe": False,
}

# Same night, half the votes before midnight and half after: timing is unsure, rain is not
night = fake(lambda m: 0)
before = True
for m in f.MODELS:
    d, block = (3, 31) if before else (4, 32)
    night["rain"][m["id"]] = [4 if n == d else 0 for n in range(8)]
    night["rain3h"][m["id"]] = [4 if n == block else 0 for n in range(64)]
    night["rain1h"][m["id"]] = [4 if n == block * 3 else 0 for n in range(191)]
    before = not before
assert [d for d, _ in f.midnight_rain(night, range(1, 8))] == [3]
text = f.message(night, range(1, 8))
assert "Night of Wed 30 to Thu 31: rain likely" in text
assert "Wed 30 21:00 to Thu 31 00:00 (4.0 mm, max 4.0 mm/h)" in f.timing_table(
    night, range(1, 8)
)
short = fake(lambda m: 0)
short["rain3h"] = {f.MODELS[0]["id"]: [0] * 20 + [None] * 44}
assert "dry, no data after Tue 29 12:00" in f.timing_table(short, range(1, 8))
assert (
    len(
        f.parse_final(f.build_issue([(city, night)], range(1, 8)), date(2026, 12, 27))[
            "Paris"
        ]["days"]
    )
    == 7
)

# The image shows your own words, without mm or emoji (checked only where matplotlib is installed)
try:
    import cards
except ImportError:
    cards = None
if cards:
    head, (day,), notes = cards.read(
        "*My week*\nMon 28: 🌧️ -2/7°C, heavy rain in the morning (6 mm), gusts 65 km/h ❓, stay in! 🙂\n\n🌙 Wet night\n❓ = models disagree on rain"
    )
    assert (head, notes, day["words"]) == (
        "My week",
        ["Wet night"],
        "heavy rain in the morning, stay in!",
    ), day
    assert (day["tmin"], day["gust"], day["when"]) == (-2, 65, ["morning"])
    # The models give the shape of the day, your text gives the coldest and warmest values
    assert cards.day_curve({"tmin": 4, "tmax": 10}, [9.4, 8.8, 8.0, 5.4]) == [
        10,
        9,
        8,
        4,
    ]
    assert cards.day_curve({"tmin": 4, "tmax": 10}, None) is None
    # Same for gusts: raise the number in your text and the four values follow
    assert cards.day_gusts({"gust": 80}, [20, 30, 40, 10]) == [40, 60, 80, 20]
    assert cards.day_gusts({"gust": 80}, None) is None
    # Icons: what falls comes from your text and emoji, the sky from the models unless your emoji disagrees
    day["sky"] = "⛈️"
    assert cards.fallen(day, "morning") == ({"rain", "thunder"}, False)
    assert cards.fallen(day, "evening") == (set(), False)
    only = {
        "sky": "🌧️",
        "words": "",
        "level": None,
        "rain": None,
        "when": [],
        "maybe": False,
    }
    assert cards.fallen(only, "morning") == ({"rain"}, True)
    assert cards.fallen({**only, "words": "dry"}, "morning") == (set(), False)
    assert cards.skies({"sky": "⛅"}, [10, 50, 90, 90]) == [0, 1, 2, 2]
    assert cards.skies({"sky": "⛅"}, [10, 10, 90, 90]) == [0, 0, 2, 2]
    assert cards.skies({"sky": "☀️"}, [40, 50, 90, 90]) == [0] * 4
    assert cards.skies({"sky": "🌧️"}, None) == [2] * 4
    fog = {"sky": "☁️", "words": "fog in the morning, dry"}
    assert [cards.foggy(fog, p) for p in f.PARTS] == [False, True, False, False]

# One-shot list: any case or spacing, no doubles, empty means every city of config.toml
assert [c["name"] for c in f.pick_cities(" nice,PARIS , Nice,")] == ["Nice", "Paris"]
assert f.pick_cities(" ") == f.CONFIG["cities"]

# A run for one city keeps the others saved that day
with tempfile.TemporaryDirectory() as folder:
    f.ROOT = Path(folder)
    f.save("raw", "2026-12-27", {"Paris": 1, "Nice": 1})
    f.save("raw", "2026-12-27", {"Nice": 2})
    assert json.loads((f.ROOT / "data/raw/2026-12-27.json").read_text())["cities"] == {
        "Paris": 1,
        "Nice": 2,
    }
    # Saved data: the latest day that has every city, at most one day old
    f.save("raw", "2026-12-28", {"Nice": 3})
    assert f.saved(["Nice"], date(2026, 12, 28))["Nice"] == 3
    assert f.saved(["Nice", "Paris"], date(2026, 12, 28))["Nice"] == 2
    assert f.saved(["Paris"], date(2026, 12, 29)) == {}
print("ok")
