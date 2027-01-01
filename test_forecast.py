"""Run with: python3 test_forecast.py"""

import contextlib
import io
import json
import os
import tempfile
from datetime import date, datetime, timedelta
from email.message import Message
from pathlib import Path
from zoneinfo import ZoneInfo

import forecast as f

TODAY = datetime.now(ZoneInfo("Europe/Paris")).date()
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

# Coarse models wet, fine ones dry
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

# Dangerous days come first, from the median or from 30% of extreme votes
storm = fake(lambda m: 0)
assert f.dangers(storm, range(1, 8)) == {}
for m in f.MODELS:
    storm["gust"][m["id"]] = [40, 40, 40, 40, 40, 75, 95, 40]
found = f.dangers(storm, range(1, 8))
assert {d: x["gust"]["level"] for d, x in found.items()} == {5: 1, 6: 2}
lines = f.checks(storm, range(1, 8)).split("\n")
assert lines[0].startswith("1. **Sat 2**: ⚠️ very strong wind. Gusts 95 km/h"), lines
assert lines[1].startswith("2. **Fri 1**: ⚠️ strong wind. Gusts 75 km/h"), lines
total = seen = 0
for m in sorted(f.MODELS, key=lambda m: m["weight"][2]):
    total += m["weight"][2]
goal = 0.3 * total
for m in f.MODELS:
    storm["gust"][m["id"]] = [40] * 8
    if m["weight"][2] and seen < goal:
        storm["gust"][m["id"]] = [40] * 6 + [91, 40]
        seen += m["weight"][2]
assert f.dangers(storm, range(1, 8))[6]["gust"]["level"] == 1
storm["tmin"] = {m["id"]: [-7] * 7 + [-12] for m in f.MODELS}
storm["snow"] = {m["id"]: [0] * 7 + [6] for m in f.MODELS[:2]}  # too few models
storm["rain1h"] = {m["id"]: ([0] * 23 + [12]) * 7 + [0] * 23 for m in f.MODELS}
found = f.dangers(storm, [6, 7])
assert {k: x["level"] for k, x in found[6].items()} == {"gust": 1, "hour": 1, "tmin": 1}
assert {k: x["level"] for k, x in found[7].items()} == {"tmin": 2}

# Averages skip models that stop before the end of the day
hourly = {
    f"temperature_2m_{m['id']}": [5] * 6 + [6] * 6 + [9] * 6 + [7] * 6 for m in f.MODELS
}
hourly[f"temperature_2m_{f.MODELS[0]['id']}"] = [30] * 20 + [None] * 4
assert f.day_averages(hourly, "temperature_2m", 0) == [5, 6, 9, 7]
assert f.day_averages(hourly, "temperature_2m", 1) is None

# Winter: dark until 8:00 and from 17:00
hourly = {f"is_day_{f.MODELS[3]['id']}": [0] * 9 + [1] * 8 + [0] * 7}
assert f.day_nights(hourly, 0) == [True, False, False, True]
assert f.day_nights(hourly, 1) is None

# Strongest gust of each part, without the models that give none
hourly = {
    f"wind_gusts_10m_{m['id']}": [99] + [20] * 5 + [30] + [10] * 6 + [70] * 6 + [40] * 6
    for m in f.MODELS[1:]
}
assert f.day_gusts(hourly, 0) == [30, 10, 70, 40]
assert f.day_gusts(hourly, 1) is None

# Wind from 350° and 10° makes north, not south
for n, m in enumerate(f.MODELS[1:]):
    hourly[f"wind_direction_10m_{m['id']}"] = (
        [0] + [350 + 20 * (n % 2)] * 6 + [90] * 6 + [180 * (n % 2)] * 6 + [270] * 6
    )
north, east, unsure, west = f.day_directions(hourly, 0)
assert min(north, 360 - north) <= 10 and (east, unsure, west) == (90, None, 270)
assert f.day_directions(hourly, 1) == [None] * 4

# A short-range model has no vote on day 6
assert all(not m["fine"] for _, _, m in f.votes(fake(lambda m: 0), "rain", 6))

# Corrected text is read back, with a change of month and Windows line ends
city = {"name": "Paris", "meteoblue": "https://example.com"}
body = f.build_issue([(city, fake(lambda m: 0), range(1, 8))])
assert "-0/" not in body
edited = body.replace(
    "Mon 28: ☀️ 0/9°C, dry, gusts 40 km/h",
    "Mon 28: 🌧️ -2/7°C, heavy rain in the morning (6 mm), gusts 65 km/h, stay in this evening!",
)
assert edited != body
several = "\n\n".join(
    f"## {name}\n\n🔎 [links](x)\n\n```text\nMon 28: 4/9°C, dry\n```\n\nCharts"
    for name in ("Paris", "Nice", "London")
)
several = f.parse_final(several, date(2026, 12, 27))
assert list(several) == ["Paris", "Nice", "London"], several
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

# Both months in the title when the week crosses one
assert f.title("2026-12-23", "2026-12-29") == "Wed 23 to Tue 29 December"
assert body.count("*Mon 28 December to Sun 3 January*") == 1

# With charts, the message is still read back
drawn = f.build_issue(
    [({"name": "Saint Malo", "meteoblue": ""}, fake(lambda m: 0), range(1, 8))],
    "2026-12-27-1523",
)
assert (
    "(../blob/main/data/charts/2026-12-27-1523-Saint-Malo-rain.png?raw=true)" in drawn
)
assert "data/charts" not in body
assert len(f.parse_final(drawn, date(2026, 12, 27))["Saint Malo"]["days"]) == 7

# 1 mm stamped 3:00 fell before 3:00, so in the first block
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

# Half of the votes before midnight, half after: the rain itself is sure
night = fake(lambda m: 0)
before = True
for m in f.MODELS:
    d, block = (3, 31) if before else (4, 32)
    night["rain"][m["id"]] = [4 if n == d else 0 for n in range(8)]
    night["rain3h"][m["id"]] = [4 if n == block else 0 for n in range(64)]
    night["rain1h"][m["id"]] = [4 if n == block * 3 else 0 for n in range(191)]
    before = not before
assert f.midnight_rain(night, range(1, 8)) == [3]
text = f.message(night, range(1, 8))
assert "Night of Wed 30 to Thu 31: rain likely" in text
assert (
    len(
        f.parse_final(f.build_issue([(city, night, range(1, 8))]), date(2026, 12, 27))[
            "Paris"
        ]["days"]
    )
    == 7
)

# Cards, only where matplotlib is installed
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
    # The models give the shape of the day, the text its numbers
    assert cards.day_curve({"tmin": 4, "tmax": 10}, [9.4, 8.8, 8.0, 5.4]) == [
        10,
        9,
        8,
        4,
    ]
    assert cards.day_curve({"tmin": 4, "tmax": 10}, None) is None
    assert cards.day_gusts({"gust": 80}, [20, 30, 40, 10]) == [40, 60, 80, 20]
    assert cards.day_gusts({"gust": 80}, None) is None
    # What falls comes from the text and emoji, the sky from the models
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


# Too many requests: wait as told when it is short, give up at once when it is long
def refuse(after, times):
    """Open-Meteo that refuses the first calls: (result or error, seconds waited)."""
    waited, calls = [], []

    def urlopen(url, timeout):
        calls.append(url)
        if len(calls) > times:
            return io.BytesIO(b'{"ok": 1}')
        headers = Message()
        headers["Retry-After"] = after
        raise f.urllib.error.HTTPError(
            url, 429, "Too Many Requests", headers, io.BytesIO(b"limit exceeded")
        )

    real, f.urllib.request.urlopen = f.urllib.request.urlopen, urlopen
    sleep, f.time.sleep = f.time.sleep, waited.append
    try:
        return f.get_json("https://example.com", {}), waited
    except RuntimeError as error:
        return str(error), waited
    finally:
        f.urllib.request.urlopen, f.time.sleep = real, sleep


assert refuse("45", 1) == ({"ok": 1}, [46])
assert refuse("3500", 1) == ("HTTP 429, limit exceeded", [])
assert refuse("5", 9) == ("HTTP 429, limit exceeded", [6, 6])

# City list: any case or spacing, no doubles
assert [c["name"] for c in f.pick_cities(" nice,PARIS , Nice,")] == ["Nice", "Paris"]
assert f.pick_cities(" ") == f.CONFIG["cities"]

# Just after midnight in Paris, London's data still starts the day before
assert f.shown_days({"days": DAYS}, date(2026, 12, 27)) == range(0, 7)
assert f.shown_days({"days": DAYS}, date(2026, 12, 28)) == range(1, 8)
assert f.shown_days({"days": DAYS}, date(2026, 12, 29)) == range(1, 8)
assert f.shown_days({"days": DAYS}, date(2026, 12, 26)) == range(0, 7)

# Cities saved one by one share the file of their run
with tempfile.TemporaryDirectory() as folder:
    f.ROOT = Path(folder)
    f.save("raw", "2026-12-27", {"Paris": 1, "Nice": 1})
    f.save("raw", "2026-12-27", {"Nice": 2})
    assert json.loads((f.ROOT / "data/raw/2026-12-27.json").read_text())["cities"] == {
        "Paris": 1,
        "Nice": 2,
    }
    # Latest run with every city, at most one day old
    f.save("raw", "2026-12-28T0600Z", {"Nice": 3})
    f.save("raw", "2026-12-28T1900Z", {"Nice": 4})
    day = date(2026, 12, 28)
    assert f.saved(["Nice"], day) == ("2026-12-28T1900Z", {"Nice": 4})
    assert f.saved(["Nice", "Paris"], day)[0] == "2026-12-27"
    assert f.saved(["Paris"], date(2026, 12, 29)) == (None, {})

    # One city fails: the others are saved, the issue is written, the run is reported
    def fetch(city):
        if city["name"] == "London":
            raise RuntimeError("down")
        return {
            **fake(lambda m: 0),
            "days": [(TODAY + timedelta(n)).isoformat() for n in range(8)],
        }

    real, f.fetch = f.fetch, fetch
    os.environ.pop("SAVED", None)
    os.environ["CITIES"] = "Paris, London, Nice"
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            f.draft()
        raise AssertionError("a missing city must fail the run")
    except SystemExit as error:
        assert "London" in str(error)
    f.fetch = real
    body = (f.ROOT / "draft.md").read_text(encoding="utf-8")
    assert "No data for **London**" in body and "## Nice" in body
    run = max((f.ROOT / "data/raw").glob("*.json")).stem
    assert f.RUN.format(run) in body

    # The final keeps the run and the draft it corrects, whatever ran since
    f.save("raw", "9999-01-01T0000Z", {"Paris": {"draft": "later"}})
    (f.ROOT / "body.md").write_text(body.replace("0/9°C", "1/9°C"), encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        f.final(f.ROOT / "body.md", TODAY.isoformat())
    kept = json.loads(next((f.ROOT / "data/final").glob("*.json")).read_text("utf-8"))
    kept = kept["cities"]["Paris"]
    assert kept["run"] == run and kept["draft"] == kept["text"].replace("1/9", "0/9")
    assert kept["draft"] != kept["text"]

# Alert issue: opened once, commented only when something changes
import alert

os.environ["CITIES"] = ""


def run_alert(folder, gusts, state, issue_body, day=3, hour="1200", cities=("Paris",)):
    """What alert.py does with these gusts on one day: (printed, issue, comment)."""
    data = fake(lambda m: 0)
    data["days"] = [(TODAY + timedelta(n)).isoformat() for n in range(8)]
    data["gust"] = {
        m["id"]: [gusts if n == day else 30 for n in range(8)] for m in f.MODELS
    }
    data["gust1h"] = {
        m["id"]: [gusts if n == day * 24 + 10 else 20 for n in range(191)]
        for m in f.MODELS
    }
    data["fetched"] = "2026-12-29T20:00+01:00"
    f.save("raw", f"{TODAY}T{hour}Z", {c: data for c in cities})
    old = [{"number": 7, "state": state, "body": issue_body}] if state else []
    Path("old.json").write_text(json.dumps(old), encoding="utf-8")
    for name in ("alert.md", "news.md"):
        Path(name).unlink(missing_ok=True)
    with contextlib.redirect_stdout(io.StringIO()) as printed:
        alert.main("old.json")
    texts = [
        Path(n).read_text("utf-8") if Path(n).exists() else ""
        for n in ("alert.md", "news.md")
    ]
    return printed.getvalue(), *texts


with tempfile.TemporaryDirectory() as folder, contextlib.chdir(folder):
    f.ROOT = Path(folder)
    third = (TODAY + timedelta(3)).isoformat()
    alert.vigilance = lambda: (
        {"75": {third: (3, ["wind"])}},
        datetime(2026, 12, 29, 16, tzinfo=alert.PARIS),
    )
    f.save("final", "2026-12-27", {"Paris": {"days": {third: {"gust": 49}}}})
    printed, body, news = run_alert(folder, 60, None, "")
    assert (printed, body) == ("", "")  # nothing dangerous, no issue
    printed, body, news = run_alert(folder, 75, None, "")
    assert "action=open" in printed and "title=Alert: Paris" in printed and not news
    for words in (
        "Gusts **75 km/h**",
        "from 10:00 to 11:00",
        "said: gusts 49 km/h",
        "🟠 orange** for wind",
        "⚠️ *Paris",
    ):
        assert words in body, (words, body)
    printed, same, news = run_alert(folder, 77, "OPEN", body)
    assert "action=update" in printed and "number=7" in printed and not news
    printed, worse, news = run_alert(folder, 95, "OPEN", body)
    assert "very strong wind, worse" in news and news.startswith("@"), news
    assert (
        run_alert(folder, 75, "OPEN", worse)[2].count("strong wind, less severe") == 1
    )
    printed, over, news = run_alert(folder, 40, "OPEN", body)
    assert "title=Alert: over" in printed and "strong wind, no longer expected" in news
    assert run_alert(folder, 40, "OPEN", over)[2] == ""
    # Closed by hand: silent until it gets worse
    assert run_alert(folder, 75, "CLOSED", body)[0] == ""
    assert "action=open" in run_alert(folder, 95, "CLOSED", body)[0]
    # Each city keeps its own last run: a run for Nice alone changes nothing for Paris
    printed, body, news = run_alert(
        folder, 40, "OPEN", body, hour="2300", cities=("Nice",)
    )
    assert "action=update" in printed and "### Paris" in body and "Gusts **95" in body

    # Typed by hand: the alert opens for that city, even after closing an earlier one
    os.environ["CITIES"] = "Paris"
    printed, body, news = run_alert(folder, 75, "CLOSED", body, hour="2310")
    assert "action=open" in printed and "title=Alert: Paris" in printed, printed
    assert run_alert(folder, 40, "CLOSED", "", hour="2320")[0] == ""
    # A city outside config.toml joins the open alert, and later daily runs keep it
    toulouse = {"name": "Toulouse", "tz": "Europe/Paris", "department": "75"}
    toulouse["warnings"] = "https://example.com"
    f.search = lambda name: toulouse
    os.environ["CITIES"] = "toulouse"
    args = {"hour": "2330", "cities": ("Toulouse",)}
    printed, both, news = run_alert(folder, 95, "OPEN", body, **args)
    assert "**Toulouse, " in news, news
    assert "### Toulouse" in both and "🟠 orange" in both, both
    os.environ["CITIES"] = ""
    printed, body, news = run_alert(folder, 40, "OPEN", both, hour="2340")
    assert "### Toulouse" in body and "Toulouse" not in news, news
    # No data for a city of the alert since yesterday: unknown, not safe
    for path in (f.ROOT / "data/raw").glob("*.json"):
        path.unlink()
    printed, body, news = run_alert(folder, 40, "OPEN", both, cities=("Nice",))
    assert "### Toulouse\n\nNo new data" in body and "Toulouse" not in news, body
print("ok")
