"""Run with: python3 test_forecast.py"""

import contextlib
import io
import json
import os
import sys
import tempfile
import types
from datetime import date, datetime, timedelta
from email.message import Message
from pathlib import Path
from zoneinfo import ZoneInfo

import forecast as f

for name in ("CITIES", "SAVED", "DAILY"):  # set by the workflow
    os.environ.pop(name, None)
TODAY = datetime.now(ZoneInfo("Europe/Paris")).date()
DAYS = [(date(2026, 12, 27) + timedelta(n)).isoformat() for n in range(8)]


def fake(rain):
    """Every model gives the same mild weather, rain chosen per model."""
    data = {
        "days": DAYS,
        "rain": {m["id"]: [rain(m)] * 8 for m in f.MODELS},
        **{k: {} for k in ("rain3h", "rain1h", "gust1h", "temp1h", "cloud1h", "snow")},
        **{k: [None] * 8 for k in ("temp6h", "cloud6h", "gust6h")},
    }
    for key, value in {"gust": 40, "tmax": 9, "tmin": -0.3, "cloud": 20}.items():
        data[key] = {m["id"]: [value] * 8 for m in f.MODELS}
    return data


def by_hour(rain):
    """The same weather, known for each hour."""
    data = fake(rain)
    for key, hourly in {"gust": "gust1h", "cloud": "cloud1h", "tmax": "temp1h"}.items():
        data[hourly] = {i: v[:1] * 191 for i, v in data[key].items()}
    data["rain1h"] = {i: [v[0] / 24] * 191 for i, v in data["rain"].items()}
    data["rain3h"] = {i: [v[0] / 8] * 64 for i, v in data["rain"].items()}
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
temps = {m["id"]: [5] * 6 + [6] * 6 + [9] * 6 + [7] * 6 for m in f.MODELS}
temps |= {m["id"]: [30] * 20 + [None] * 4 for m in f.MODELS[:12]}
assert f.by_part(temps, 0, f.mean) == [5, 6, 9, 7]
assert f.by_part(temps, 0, f.mean, 13) == [None, None, 9, 7]
assert f.by_part(temps, 1, f.mean) is None

# Winter: dark until 8:00 and from 17:00
hourly = {f"is_day_{f.MODELS[3]['id']}": [0] * 9 + [1] * 8 + [0] * 7}
assert f.day_nights(hourly, 0) == [True, False, False, True]
assert f.day_nights(hourly, 1) is None

# Strongest gust of each part, without the models that give none
gusts = [20] * 5 + [30] + [10] * 6 + [70] * 6 + [40] * 5
gusts = {m["id"]: gusts for m in f.MODELS[1:]}
assert f.by_part(gusts, 0, max) == [30, 10, 70, 40]  # the last hour is never known
assert f.by_part(gusts, 1, max) is None

# Wind from 350° and 10° makes north, not south
for n, m in enumerate(f.MODELS[1:]):
    hourly[f"wind_gusts_10m_{m['id']}"] = [20] * 25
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

assert f.three_hours([0, 0, 1] + [0] * 20) == [1, 0, 0, 0, 0, 0, 0, 0]
assert f.three_hours([None] * 23) == [None] * 8

# 1 mm stamped 3:00 fell before 3:00, so in the first block. A model can give -0.1
DAILY = {"rain": 4, "gust": 40, "tmax": 9, "tmin": 1, "cloud": 20}
reply = {"daily": {"time": DAYS}, "hourly": {}}
for m in f.MODELS:
    for key, value in DAILY.items():
        reply["daily"][f"{f.VARS[key][0]}_{m['id']}"] = [value] * 8
    reply["hourly"][f"precipitation_{m['id']}"] = [-0.1, 0, 0, 1] + [-0.1] * 188
    reply["hourly"][f"wind_gusts_10m_{m['id']}"] = [99] + [20.4] * 191
real = f.get_json
f.get_json = lambda url, query: reply
got = f.fetch(f.CONFIG["cities"][0])
f.get_json = real
assert got["rain3h"]["ecmwf_ifs"] == [1] + [0] * 63
assert got["gust1h"]["ecmwf_ifs"] == [20] * 191 and got["gust6h"] == [[20] * 4] * 8
assert got["temp6h"] == [None] * 8 and got["temp1h"] == {}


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
            **by_hour(lambda m: 0),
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

    first_day = f.first_day
    # The final keeps the run and the draft it corrects, whatever ran since
    f.save("raw", "9999-01-01T0000Z", {"Paris": {"draft": "later"}})
    (f.ROOT / "body.md").write_text(body.replace("0/9°C", "1/9°C"), encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        f.final(f.ROOT / "body.md", TODAY.isoformat())
    kept = json.loads(next((f.ROOT / "data/final").glob("*.json")).read_text("utf-8"))
    kept = kept["cities"]["Paris"]
    assert kept["run"] == run and kept["draft"] == kept["text"].replace("1/9", "0/9")
    assert kept["draft"] != kept["text"]

    # The first hour shown is read in the issue: another run can use the same data
    start, seen = f"{TODAY}T11:00", {}
    cards = types.ModuleType("cards")
    cards.draw = lambda name, text, models, path: seen.update({name: models})
    sys.modules["cards"] = cards
    f.fetch = lambda city: {
        **by_hour(lambda m: 4),
        "days": days,
        "temp6h": [[1, 2, 3, 4]] * 8,
    }
    days = [(TODAY + timedelta(n)).isoformat() for n in range(8)]
    os.environ["CITIES"] = "Paris, Nice"
    f.first_day = lambda now: (TODAY, 11)
    with contextlib.redirect_stdout(io.StringIO()):
        f.draft()
        body = (f.ROOT / "draft.md").read_text(encoding="utf-8")
        f.first_day, f.fetch = first_day, real
        os.environ |= {"SAVED": "true", "DAILY": "true"}
        f.draft()
        del os.environ["SAVED"], os.environ["DAILY"]
        (f.ROOT / "body.md").write_text(body, encoding="utf-8")
        f.final(f.ROOT / "body.md", TODAY.isoformat())
    kept = json.loads((f.ROOT / f"data/final/{TODAY}.json").read_text("utf-8"))
    assert {c["from"] for c in kept["cities"].values()} == {start}
    assert seen["Nice"][str(TODAY.day)]["over"] == 1 and len(seen) == 2
    assert "start:" not in (f.ROOT / "draft.md").read_text(encoding="utf-8")
    del sys.modules["cards"]

# Alert issue: opened once, commented only when something changes
import alert

os.environ["CITIES"] = ""


def run_alert(values, *issues, city="Paris", key="gust", day=3, hour="1200"):
    """What alert.py does when all models say `values` on one day: [(action, title or number, text)]."""
    data = fake(lambda m: 0)
    data["days"] = [(TODAY + timedelta(n)).isoformat() for n in range(8)]
    values = values if isinstance(values, list) else [values] * len(f.MODELS)
    calm = {"gust": 30, "rain": 0, "tmin": 5, "tmax": 15, "snow": 0}
    for name, usual in calm.items():
        data[name] = {
            m["id"]: [v if name == key and n == day else usual for n in range(8)]
            for m, v in zip(f.MODELS, values, strict=True)
        }
    data["gust1h"] = {
        m["id"]: [
            data["gust"][m["id"]][day] if n == day * 24 + 10 else 20 for n in range(191)
        ]
        for m in f.MODELS
    }
    data["fetched"] = "2026-12-29T20:00+01:00"
    f.save("raw", f"{TODAY}T{hour}Z", {city: data})
    done = []

    def gh(*args, body=None):
        if args[1] == "list":
            keys = ("number", "state", "body")
            return json.dumps([dict(zip(keys, i, strict=True)) for i in issues])
        done.append((args[1], args[3] if args[1] == "create" else args[2], body))
        return ""

    alert.gh = gh
    with contextlib.redirect_stdout(io.StringIO()):
        alert.main()
    return done


# First day: the rest of today before 18:00, tomorrow after. The daily run shows whole days
for hour, daily, day, first in (
    (0, "", 1, 0),
    (11, "", 1, 11),
    (17, "false", 1, 17),
    (18, "false", 2, 0),
    (23, "", 2, 0),
    (1, "true", 1, 0),
    (15, "true", 2, 0),
    (21, "true", 2, 0),
):
    os.environ["DAILY"] = daily
    found = f.first_day(datetime(2027, 1, 1, hour, 59))
    assert found == (date(2027, 1, day), first), (hour, daily, found)
del os.environ["DAILY"]

# The rest of a day: what came before is gone, the other days stay
full_day = fake(lambda m: 9)
steps = range(len(DAYS) * 24 - 1)
for m in f.MODELS:
    i = m["id"]
    full_day["rain1h"][i] = [1 if n % 24 in (3, 4, 20) else 0 for n in steps]
    full_day["rain3h"][i] = [0, 2, 0, 0, 0, 0, 1, 0] * 8
    full_day["gust1h"][i] = [90 if n % 24 == 9 else 30 for n in steps]
    full_day["temp1h"][i] = [n % 24 for n in range(48)]
    full_day["cloud1h"][i] = [100 if n % 24 > 17 else 0 for n in range(48)]
    full_day["snow"][i] = [9] * 8
full_day |= {"gust6h": [[30, 90, 30, 30] for _ in DAYS]}
full_day |= {"temp6h": [[2, 8, 14, 20] for _ in DAYS]}
before = json.dumps(full_day)
part = f.left_of(full_day, DAYS[1], 18)
assert json.dumps(full_day) == before  # the original is untouched
got = {
    k: part[k]["ecmwf_ifs"][:3]
    for k in ("rain", "gust", "tmin", "tmax", "cloud", "snow")
}
assert got == {
    "rain": [9, 1, 9],
    "gust": [40, 30, 40],
    "tmin": [-0.3, 18, -0.3],
    "tmax": [9, 23, 9],
    "cloud": [20, 100, 20],
    "snow": [9, 1, 9],
}, got
assert part["gust6h"][:2] == [[30, 90, 30, 30], [None, None, None, 30]], part["gust6h"]
assert part["temp6h"][1] == [None, None, None, 20.5]
assert part["rain3h"]["ecmwf_ifs"][8:16] == [None] * 6 + [1, 0]
night = f.left_of(full_day, DAYS[1], 4)["rain3h"]["ecmwf_ifs"]
assert night[8:16] == [None, 1, 0, 0, 0, 0, 1, 0]  # cut in the middle of a block
text = f.message(part, range(1, 8))
assert (
    "Mon 28: 🌦️ 18/23°C, moderate rain in the evening (1 mm), gusts 30 km/h\n" in text
), text
assert "\n\nMon 28: from 18:00.\n" in text and text.count("°C") == 7
days = f.parse_final(f"## Paris\n\n```text\n{text}\n```", date(2026, 12, 28))
assert (
    days["Paris"]["days"][DAYS[1]]["when"] == ["evening"]
    and len(days["Paris"]["days"]) == 7
)
late_morning = f.left_of(full_day, DAYS[1], 11)
assert late_morning["temp6h"][1] == [
    None,
    11,
    14.5,
    20.5,
]  # one hour left of the morning
assert late_morning["gust6h"][1] == [None, 30, 30, 30]  # the 90 km/h came before
assert "Mon 28: 🌦️ 11/23°C, moderate rain in the evening (1 mm), gusts 30 km/h\n" in (
    f.message(late_morning, range(1, 8))
)

with tempfile.TemporaryDirectory() as folder, contextlib.chdir(folder):
    f.ROOT = Path(folder)
    third = (TODAY + timedelta(3)).isoformat()
    alert.vigilance = lambda: (
        {"75": {third: (2, {"wind": 2})}},
        datetime(2026, 12, 29, 16, tzinfo=alert.PARIS),
    )
    f.save("final", "2026-12-27", {"Paris": {"days": {third: {"gust": 49}}}})
    assert run_alert(60) == []  # nothing dangerous, no issue
    [(action, title, body)] = run_alert(75)
    assert action == "create" and title == f"Alert: Paris, {f.label(third)}", title
    for words in (
        "Gusts **75 km/h**",
        f"🟠 **{alert.full(third)}**: gusts 75 km/h",
        "from 10:00 to 11:00",
        "said: gusts 49 km/h",
        "🟡 yellow** for wind",
        "⚠️ *Paris",
    ):
        assert words in body, (words, body)
    assert body.index("meteoblue") < body.index("###")  # links first
    [(action, number, same)] = run_alert(77, (7, "OPEN", body))
    assert (action, number) == ("edit", "7")
    [(_, _, worse), (action, number, news)] = run_alert(95, (7, "OPEN", body))
    assert (action, number) == ("comment", "7") and news.startswith("@")
    assert "very strong wind, worse" in news, news
    news = run_alert(75, (7, "OPEN", worse))[1][2]
    assert news.count("strong wind, less severe") == 1
    [(_, _, over), (_, _, news)] = run_alert(40, (7, "OPEN", body))
    assert "can be closed" in over and "strong wind, no longer expected" in news
    assert len(run_alert(40, (7, "OPEN", over))) == 1
    # Closed by hand: silent until it gets worse. The newest issue of a city is its own
    assert run_alert(75, (7, "CLOSED", body)) == []
    assert run_alert(95, (7, "CLOSED", body))[0][0] == "create"
    assert run_alert(75, (9, "OPEN", body), (7, "CLOSED", over))[0][1] == "9"
    # An issue labelled by hand is left alone
    assert run_alert(75, (22, "OPEN", "my own notes"))[0][0] == "create"

    # Other cities: big events only, when the median says so. Paris is calm in its last run
    run_alert(40)
    low, high = len(f.MODELS) * 2 // 3, len(f.MODELS) - len(f.MODELS) * 2 // 3
    for key, values, opens in (
        ("gust", 75, False),
        ("gust", [60] * low + [95] * high, False),
        ("gust", 92, True),
        ("rain", 80, False),
        ("snow", 2, False),
        ("snow", 6, True),
        ("tmax", 36, False),
        ("tmax", 39, True),
        ("tmin", -4, False),
        ("tmin", -5, True),
    ):
        done = run_alert(values, city="Nice", key=key, hour="1300")
        assert bool(done) == opens, (key, values, done)
        if done:
            assert done[0][1] == f"Alert: Nice, {f.label(third)}", done
    for key, value in (("rain", 40), ("snow", 2), ("tmax", 35), ("tmin", -5)):
        assert run_alert(value, key=key, hour="1310"), key  # all of them for Paris
    run_alert(40, hour="1320")
    # One issue per city, each on its own
    [(action, title, nice)] = run_alert(92, city="Nice", hour="1400")
    assert json.loads(alert.re.search(alert.STATE.format("(.*?)"), nice)[1]) == {
        "Nice": {third: {"gust": 2}}
    }
    done = run_alert(95, (8, "OPEN", nice), (7, "OPEN", body), hour="1410")
    assert [d[:2] for d in done] == [
        ("edit", "7"),
        ("comment", "7"),
        ("edit", "8"),
    ], done
    # Once its issue is open, a city follows the rules of Paris
    run_alert(40, hour="1420")
    done = run_alert(75, (8, "OPEN", nice), city="Nice", hour="1430")
    assert "less severe" in done[1][2], done
    assert run_alert(75, (8, "CLOSED", nice), city="Nice", hour="1440") == []

    # Typed by hand: same rules as Paris, even after closing an earlier issue
    os.environ["CITIES"] = "Nice"
    assert (
        run_alert(75, (8, "CLOSED", nice), city="Nice", hour="1450")[0][0] == "create"
    )
    assert run_alert(40, city="Nice", hour="1500") == []
    # A city outside config.toml: later daily runs keep its open alert
    lyon = {"name": "Lyon", "tz": "Europe/Paris", "department": "75"}
    lyon["warnings"] = "https://example.com"
    f.search = lambda name: lyon
    os.environ["CITIES"] = "lyon"
    [(action, title, lyon_body)] = run_alert(75, city="Lyon", hour="1510")
    assert title.startswith("Alert: Lyon") and "🟡 yellow" in lyon_body, lyon_body
    os.environ["CITIES"] = ""
    done = run_alert(40, (9, "OPEN", lyon_body), hour="1520")
    assert [d[:2] for d in done] == [("edit", "9")], done
    # A failure for one city does not stop the others
    good = alert.write_issue
    alert.write_issue = lambda city, *a: (
        1 / 0 if city["name"] == "Paris" else good(city, *a)
    )
    try:
        run_alert(40, (9, "OPEN", lyon_body), hour="1530")
        raise AssertionError("must fail")
    except SystemExit as error:
        assert "Paris" in str(error) and "Lyon" not in str(error)
    alert.write_issue = good
    # After 18:00, the danger of today stays until midnight, and nothing says that it is over
    midnight = datetime.combine(TODAY, datetime.min.time(), alert.PARIS)
    late = midnight + timedelta(hours=20)
    issue = {"number": 7, "state": "OPEN", "days": {str(TODAY): {"gust": 2}}}
    run_alert(40, hour="1540")
    paris = f.CONFIG["cities"][0]
    data, sent = f.saved(["Paris"], TODAY)[1]["Paris"], []
    alert.gh = lambda *args, body=None: sent.append((args[1], args[4:5], body)) or ""
    with contextlib.redirect_stdout(io.StringIO()):
        alert.write_issue(paris, data, issue, False, None, late)
        alert.write_issue(paris, data, issue, False, None, late + timedelta(hours=10))
        alert.write_issue(paris, data, {**issue, "state": "CLOSED"}, False, None, late)
    assert [s[0] for s in sent] == ["edit", "edit"], sent
    assert "today: very strong wind, as announced" in sent[0][2], sent[0][2]
    assert sent[0][1] == (f"Alert: Paris, {f.label(str(TODAY))}",), sent[0][1]
    assert "can be closed" in sent[1][2] and sent[1][1] == ("Alert: Paris, over",)
    # Warnings by Météo-France: they open an alert anywhere, rain included, but not for avalanches
    nice = next(c for c in f.CONFIG["cities"] if c["name"] == "Nice")
    days = [str(TODAY + timedelta(n)) for n in range(2)]
    morning = midnight + timedelta(hours=9)
    run_alert(40, city="Nice", hour="1550")
    data = f.saved(["Nice"], TODAY)[1]["Nice"]

    def warn(now, *colors, state="CLOSED", announced=None, data=data, city=nice):
        """What is sent for the warnings of today and tomorrow."""
        sent.clear()
        alert.gh = lambda *args, body=None: sent.append((args[1], args[4:5], body))
        found = {day: (max(c.values(), default=1), c) for day, c in zip(days, colors)}
        issue = {"number": 8, "state": state, "days": announced or {}}
        warnings = ({"06": found}, late) if colors else None
        with contextlib.redirect_stdout(io.StringIO()):
            alert.write_issue(city, data, issue, False, warnings, now)
        return [s[2] for s in sent]

    flood = {"rain and floods": 4, "wind": 2}
    for now in (morning, late):
        [text] = warn(now, {}, flood)
        assert f"🔴 **{alert.full(days[1])}**: red warning for rain and floods" in text
        assert "**🔴 red** for rain and floods, **🟡 yellow** for wind" in text, text
        assert "- The models say: gusts 30 km/h, rain in the day 0 mm." in text
        state = json.loads(alert.re.search(alert.STATE.format("(.*?)"), text)[1])
        assert state == {"Nice": {days[1]: {"rain and floods": 2}}}, state
        [text] = warn(now, {"wind": 3}, {})
        assert f"🟠 **{alert.full(days[0])}**, today: orange warning for wind" in text
        assert "⚠️ *Nice" in text and "Warning by Météo-France." in text
        assert warn(now, {"avalanches": 4}, {"wind": 2}) == []
        # closed by hand: silent, until it gets worse
        told = {days[0]: {"wind": 1}}
        assert warn(now, {"wind": 3}, {}, announced=told) == []
        assert warn(now, {"wind": 4}, {}, announced=told)
        # open: what changes is announced, and an unread warning stands
        opened = {"state": "OPEN", "announced": told}
        assert "red warning for wind, worse" in warn(now, {"wind": 4}, {}, **opened)[1]
        over, news = warn(now, {}, {}, **opened)
        assert "can be closed" in over and "no longer expected" in news
        [text] = warn(now, **opened)
        assert "orange warning for wind" in text and "can be closed" not in text
        # without data from the models
        [text] = warn(now, {}, flood, data=None)
        assert (
            "red warning for rain and floods" in text and "The models say" not in text
        )
    # a danger seen by the models and the warning go together
    run_alert(95, city="Nice", day=1, hour="1555")
    data = f.saved(["Nice"], TODAY)[1]["Nice"]
    [text] = warn(late, {}, {"wind": 3}, data=data)
    assert "gusts 95 km/h, orange warning for wind" in text, text
    assert "🟠 Météo-France: orange warning for wind." in text
    assert warn(late, {}, flood, city={"name": "London", "tz": "Europe/London"}) == []
    # No data since yesterday: unknown, not safe
    for path in (f.ROOT / "data/raw").glob("*.json"):
        path.unlink()
    [(_, _, text)] = run_alert(40, (9, "OPEN", lyon_body), city="Nice")
    assert "No new data" in text and third in text, text
print("ok")
