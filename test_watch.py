"""Run with: python3 test_watch.py. No network needed."""

import contextlib
import io
import json
import re
from datetime import UTC, datetime, timedelta

import alert
import watch as w

PARIS, NICE = w.f.pick_cities("Paris, Nice")
NOW = datetime(2027, 1, 1, 9, 0, tzinfo=UTC)

# Corners of the radar grid, as published: 3800 x 4400 km
for lat, lon, col, row in (
    (67.02283275, -39.53578641, 0, 0),
    (67.62103710, 57.81196475, 3800, 0),
    (31.74621532, -10.43457684, 0, 4400),
    (31.98765028, 29.42103864, 3800, 4400),
):
    found = w.grid(lat, lon)
    assert abs(found[0] - col) < 0.01 and abs(found[1] - row) < 0.01, found
assert [w.direction(*d) for d in ((0, 5), (5, 0), (-5, -5))] == [
    "north",
    "east",
    "south-west",
]

# Airports: only what happens now, and never the code of an airport (EGSS holds GS)
reply = [
    {"name": f"{name} Arpt, XX, YY", "obsTime": NOW.timestamp() - ago, **wind}
    | {"rawOb": f"METAR {raw}", "temp": 9, "lat": 48.7, "lon": 2.4}
    for name, ago, wind, raw in (
        ("Stansted", 600, {"wspd": 23, "wgst": 25}, "EGSS 010850Z 02325G25KT -RA"),
        ("Paris/Orly", 600, {"wspd": 30, "wgst": 50}, "LFPO 010850Z 27050KT TEMPO TS"),
        ("Paris/Orly", 4200, {"wspd": 30}, "LFPO 010750Z 27030KT"),
        ("Old/Field", 9000, {"wspd": 90}, "LFPX 010630Z 27090KT +TSGR"),
    )
]
w.read = lambda url, query=None: json.dumps(reply).encode()
reports = w.recent(w.airports(PARIS), NOW)
assert [(r["place"], r["gust"], r["before"], r["km"]) for r in reports] == [
    ("Stansted", 46, None, 17),
    ("Orly", 93, 56, 17),
], reports
assert w.hail([], reports)["level"] == w.lightning([], reports)["level"] == 0
# On 1 January 2027, the last reports came 74 minutes late: better than nothing
for late, kept in ((74, ["Villacoublay"]), (101, [])):
    when = {"name": "Villacoublay, ID, FR", "obsTime": NOW.timestamp() - late * 60}
    reply = [{**reply[0], **when}]
    assert [r["place"] for r in w.recent(w.airports(PARIS), NOW)] == kept

# Stations: names, units, false values, two entries for one place, one or several stations
ranges = {
    "wind_speed_of_gust:10.0:point:PT10M": [10, None],
    "wind_speed_of_gust:10.0:point:PT1H": [15, 20],
    "air_temperature:2.0:point:PT10M": [-273, -273],
    "air_temperature:1.2:point:PT0S": [9, 8.2],
    "precipitation_amount:0.0:sum:PT1H": [-0.1, 1.2],
    "precipitation_amount:2.0:point:PT12H": [30, 30],
}
coverage = {
    "metocean:wigosId": "0-250-0-07156",
    "domain": {
        "axes": {
            "x": {"values": [2.338]},
            "y": {"values": [48.822]},
            "t": {"values": ["2027-01-01T08:00:00Z", "2027-01-01T09:00:00Z"]},
        }
    },
    "ranges": {k: {"values": v} for k, v in ranges.items()},
}
names = {"0-250-0-07156": "PARIS_MONTSOURIS", "b": "KEW_GARDENS_AUTOMATI"}
names = [{"id": k, "properties": {"name": v}} for k, v in names.items()]
for answer in (
    coverage,
    {"coverages": [coverage, {**coverage, "metocean:wigosId": "b"}]},
):
    w.read = lambda url, query=None, answer=answer: json.dumps(
        {"features": names} if "locations" in url else answer
    ).encode()
    found = w.recent(w.stations(PARIS, NOW), NOW)
    assert len(found) == len(answer.get("coverages", "1"))
    first = {k: found[0][k] for k in ("place", "gust", "before", "temp", "mm", "km")}
    assert first == {
        **{"place": "Montsouris", "gust": 72, "before": 54},
        **{"temp": 8.2, "mm": 1.2, "km": 4},
    }, first
assert found[1]["place"] == "Kew Gardens"


def seen(place, km, gust=None, *, station=False, before=None, **values):
    """Report of a place to the east."""
    found = w.report(PARIS, place, PARIS["lat"], PARIS["lon"], NOW, gust=gust, **values)
    return {**found, "x": km, "km": abs(km), "station": station, "before": before}


# Gusts: 1 January 2027, Montsouris is the reference and Melun the distant peak
home = seen("Montsouris", 4, 81, station=True, before=55)
melun = seen("Melun", 36, 102)
x = w.wind(PARIS, [seen("Airport", 2, 60), home, melun])
assert (x["level"], x["value"]) == (2, 102), x
assert (
    x["text"]
    == "81 km/h at Montsouris (4 km), 10:00 · peak 102 at Melun (36 km), 10:00"
)
assert (
    x["say"]
    == "gusts are increasing, 81 km/h at Montsouris at 10:00 (55 an hour before), peak 102 at Melun"
)
calm = seen("Montsouris", 4, 40, station=True, before=60)
twice = [melun, seen("Melun", 35, 96, station=True)]  # one place, seen twice
x = w.wind(PARIS, [calm, *twice])
assert (
    x["level"] == 0
    and "one-off 102 at Melun (36 km), 10:00, not confirmed" in x["text"]
)
assert "gusts are easing, 40" in x["say"] and "Melun" not in x["say"]
assert w.wind(PARIS, [calm, *twice], backed=True)["level"] == 2
assert w.wind(PARIS, [calm, *twice, seen("Pontoise", -35, 75)])["level"] == 2
assert w.wind(PARIS, [melun])["level"] == 2  # nothing nearer: it is the reference
assert "gusts of 81" in w.wind(PARIS, [{**home, "before": 75}])["say"]

# Weather codes: nearby, further out, further out and confirmed
storm, far = (seen("Orly", 15, now="+TSGRRA"), seen("Melun", 36, now="27030KT +TSGR"))
other = seen("Pontoise", -35, now="TSGR")
for function in (w.hail, w.lightning):
    levels = [
        function([], r, b)["level"]
        for r, b in (([storm], 0), ([far], 0), ([far], 1), ([far, other], 0))
    ]
    assert levels == [2, 2, 2, 2], levels  # alone, the nearest report counts
    near = seen("Orly", 15, now="27010KT")
    levels = [
        function([], [near, *r], b)["level"]
        for r, b in (([storm], 0), ([far], 0), ([far], 1), ([far, other], 0))
    ]
    assert levels == [2, 0, 1, 1], levels
assert "not confirmed" in w.hail([], [near, far])["text"]
assert w.hail([(20, "east", 46)] * 5, [near, far])["level"] == 1  # the radar confirms

# Snow, ice, heat and cold
for code, level, words in (
    ("-SN", 1, "snow"),
    ("SHRASN", 1, "snow"),
    ("+SN", 2, "heavy snow"),
    ("-FZRA", 2, "freezing rain"),
    ("FZFG BLSN", 0, "none"),
):
    x = w.snow([seen("Orly", 15, now=f"27010KT {code} M01/M02", temp=-1)])
    assert x["level"] == level and x["text"].startswith(words), (code, x)
    assert x.get("quiet", False) == (not level)
assert (
    "snow reported at Orly (15 km), 0°C at Montsouris"
    in (
        w.snow([
            seen("Orly", 15, now="SN"),
            seen("Montsouris", 4, temp=0.2, station=True),
        ])["say"]
    )
)
for temp, level in ((-10, 2), (-5, 1), (-4, 0), (20, 0), (34, 1), (38.2, 2)):
    assert w.temperature(PARIS, [seen("M", 4, temp=temp)])["level"] == level, temp

# Radar: a few strong cells can be a false echo
cells = [(20 + n / 10, "west", 50) for n in range(9)]
assert w.rain(PARIS, cells, [])["level"] == 0
x = w.rain(PARIS, [*cells, (12, "west", 46)], [])
assert (x["level"], x["value"]) == (1, 10)
assert x["text"] == "10 km², nearest 12 km to the west" and not x["raining"]
cool = [seen("M", 4, temp=9, mm=0.2)]
assert w.rain(PARIS, [(n, "west", 50) for n in range(12)], [])["level"] == 2
assert w.rain(PARIS, [(n, "west", 50) for n in range(12)], cool)["level"] == 0
assert w.rain(PARIS, [(n, "west", 53) for n in range(12)], cool)["level"] == 2
assert w.rain(PARIS, [(1, "west", 25)] * 10, cool)["raining"]
assert w.rain(PARIS, [(5, "west", float("nan"))], [])["text"] == "no rain within 30 km"
# measured at a station, even without radar
x = w.rain(PARIS, None, [seen("Montsouris", 4, mm=12), seen("Melun", 36, mm=40)])
assert x["level"] == 1 and x["say"] == "12 mm of rain in an hour at Montsouris", x
assert w.hail([(5, "west", 56)] * 4, [])["level"] == 0
assert "possible 5 km" in w.hail([(5, "west", 56)] * 5, [])["text"]

# Lightning
assert [w.lightning(x, [])["level"] for x in ([], [(40, "west")], [(8, "west")])] == [
    0,
    1,
    2,
]

# A source that fails is unknown, not calm
with contextlib.redirect_stdout(io.StringIO()):
    assert w.attempt("x", w.lightning, None, []) is None
    assert w.attempt("x", w.hail, None, reports) is None
    assert w.attempt("x", w.rain, PARIS, None, reports) is None
    assert w.attempt("x", w.wind, PARIS, []) is None
    assert w.attempt("x", w.snow, [home]) is None

# Next hour: 15-minute steps, each before its time. The one that is over is left out
late = NOW + timedelta(minutes=5)


def steps(mm, snow=0):
    times = [f"2027-01-01T{t}" for t in ("09:00", "09:15", "09:30", "09:45", "10:00")]
    found = {"time": times, "precipitation": mm, "wind_gusts_10m": [99, 50, 60, 94, 70]}
    found["snowfall"] = [snow] * 5
    w.read = lambda url, query=None: json.dumps({"minutely_15": found}).encode()
    return w.soon(PARIS, late)


x = steps([5, 0, 0, 0.6, 0.6])
assert (x["gust"], x["wait"], x["kind"]) == (94, 25, "rain"), x
assert x["text"] == "gusts up to 94 km/h, 1 mm of rain starting in about 25 min", x
assert steps([5, 0.3, 0, 0, 0])["wait"] == 0 and steps([5, 0, 0, 0, 0])["wait"] is None
assert "about 1 cm on the ground" in steps([0, 1, 1, 1, 1], 0.2)["text"]
with contextlib.redirect_stdout(io.StringIO()):
    assert w.attempt("x", steps, [None] * 5) is None

# Official warning: the phenomena of its highest color, without the avalanches of the mountains
today = {"wind": 3, "floods": 2}
warn = lambda what: w.warning(PARIS, ({"75": {"2027-01-01": (4, what)}}, NOW), NOW)
assert warn(today)["text"] == "orange for wind, published 10:00"
assert warn(today)["say"] == "🟠 Météo-France: orange warning for wind."
assert warn({"avalanches": 4})["level"] == 0

# Message to share
storm = {
    "wind": w.wind(PARIS, [home, melun]),
    "rain": w.rain(PARIS, [(20, "west", 25)] * 10, []),
    "soon": steps([5, 0, 0, 0.6, 0.6]),
    "official": warn(today),
}
assert w.share(PARIS, storm, "wind", NOW) == (
    "💨 *Paris, 10:00*: gusts are increasing, 81 km/h at Montsouris at 10:00 (55 an hour before), peak 102 at Melun.\n"
    "Up to 94 km/h expected in the next hour. Rain expected in about 25 minutes.\n"
    "🟠 Météo-France: orange warning for wind."
), w.share(PARIS, storm, "wind", NOW)
quiet = {"wind": w.wind(PARIS, [calm]), "soon": {**steps([0] * 5), "gust": 30}}
storm = {**quiet, "hail": w.hail([(5, "west", 56)] * 5, [])}
assert (
    w.share(PARIS, storm, "hail", NOW)
    == "🧊 *Paris, 10:00*: hail possible 5 km to the west."
)
wet = {"rain": w.rain(PARIS, [(1, "west", 25)] * 10, []), "soon": None}
text = w.share(PARIS, {**wet, "official": warn(today)}, "official", NOW)
assert text.splitlines() == [
    "📢 *Paris, 10:00*",
    "Rain over the city now.",
    "🟠 Météo-France: orange warning for wind.",
], text
snowy = w.snow([seen("Orly", 15, now="SN", temp=0)])
text = w.share(PARIS, {**wet, "snow": snowy}, "snow", NOW)
assert "Rain" not in text and text.startswith("❄️"), text
assert w.glance(quiet).startswith("🟢 **Nothing dangerous seen.** Next hour: gusts")
assert w.glance({"wind": None}) == (
    "❔ **Nothing dangerous seen.** No data: measured gusts."
)


def rows(level, **others):
    base = {"wind": {"level": level, "value": 60 + 20 * level, "text": f"L{level}"}}
    base["wind"]["say"] = f"gusts L{level}"
    return {"Paris": {**base, **others}}


# Announced once per level, and again after two calm hours
memory, told = {}, []
for minutes, level in ((0, 0), (10, 1), (20, 1), (30, 2), (40, 1), (150, 2), (170, 0)):
    news = w.update(memory, rows(level), NOW + timedelta(minutes=minutes))
    told += [(minutes, x["level"]) for _, _, x in news]
assert told == [(10, 1), (30, 2)], told
assert w.update(memory, {"Paris": {"wind": None}}, NOW + timedelta(hours=9)) == []
w.update(memory, rows(0), NOW + timedelta(hours=9))
assert len(w.update(memory, rows(1), NOW + timedelta(hours=10))) == 1
assert memory["Paris"]["wind"]["worst"]["text"] == "L2"
cold = {"level": 0, "value": 20, "text": "-4°C", "quiet": True}
text = w.status([PARIS], rows(0, rain=None, temp=cold), memory, NOW, "Next.")
assert "-4°C" not in text and text.index("meteoblue") < text.index("| | Now")
assert "| 🌧️ Heavy rain | ❔ no data |  |" in text and "🔴 L2 (seen 10:30)" in text, text

# Cities: those asked for, those of the alert, or the first one
body = "Alert " + alert.STATE.format('{"Nice": {"2027-01-01": {"gust": 1}}}')
assert w.cities_of("Paris", body) == [PARIS]
assert w.cities_of("", body) == [NICE]
assert w.cities_of("", "no state") == [PARIS]

# One issue and one watch per city. The issue remembers its city
calls = []
w.gh = lambda *args, body=None: (
    calls.append((args, body)) or f"https://github.com/x/y/issues/{len(calls)}\n"
)
with contextlib.redirect_stdout(io.StringIO()):
    w.start("Paris, Nice", "3")
assert [a[:2] for a, _ in calls] == [("issue", "create"), ("workflow", "run")] * 2
assert w.cities_of("", calls[2][1]) == [NICE]
assert calls[3][0][-5:] == ("issue=3", "-f", "cities=Nice", "-f", "hours=3")


class Clock(datetime):
    """Time that only moves when the watch sleeps."""

    time = NOW

    @classmethod
    def now(cls, tz=None):
        return cls.time.astimezone(tz)


class GitHub:
    """Issue 7, kept in memory."""

    def __init__(self, stop_after=None, fail=()):
        self.comments, self.edits, self.started = [], 0, []
        self.views, self.stop_after, self.fail, self.calls = 0, stop_after, fail, 0

    def __call__(self, *args, body=None):
        self.calls += 1
        if self.calls in self.fail:
            raise RuntimeError("GitHub is down")
        if args[:2] == ("issue", "view"):
            self.views += 1
            state = "CLOSED" if self.views == self.stop_after else "OPEN"
            labels = [{"name": "watch"}]
            return json.dumps({"state": state, "labels": labels, "body": ""})
        if args[:2] == ("issue", "comment"):
            self.comments.append(body)
            return (
                f"https://github.com/x/y/issues/7#issuecomment-{len(self.comments)}\n"
            )
        if "PATCH" in args:
            self.edits += 1
            self.comments[int(args[3].rsplit("/", 1)[1]) - 1] = body
        elif args[0] == "api":
            return "\n".join(
                json.dumps({"id": n, "body": c}) for n, c in enumerate(self.comments, 1)
            )
        elif args[0] == "workflow":
            self.started.append(dict(a.split("=", 1) for a in args if "=" in a))
        return ""


def play(github, levels, hours, start=NOW):
    """Run a watch where the wind level changes with time: {hour: level}."""
    Clock.time, w.gh = start, github

    def check(cities, now, expected):
        passed = (now - NOW).total_seconds() / 3600
        return rows(levels[max(h for h in levels if h <= passed)])

    w.check = check
    with contextlib.redirect_stdout(io.StringIO()):
        w.follow("7", NOW + timedelta(hours=hours), "Paris")
    return github


w.datetime = Clock
w.time.sleep = lambda s: setattr(Clock, "time", Clock.time + timedelta(seconds=s))
# 11 hours: one status comment, one comment per level, and a second job
github = play(GitHub(), {0: 0, 2: 1, 7: 2}, 11)
assert len(github.comments) == 2 and len(github.started) == 1, github.comments
job = github.started[0]
assert job["issue"] == "7" and job["cities"] == "Paris", job
assert timedelta(hours=5.2) < Clock.time - NOW < timedelta(hours=5.6)
github = play(github, {0: 0, 2: 1, 7: 2}, 11, start=Clock.time + timedelta(minutes=12))
mentions = [c for c in github.comments if c.startswith("@")]
assert len(github.comments) == 3 and len(mentions) == 2, github.comments
assert len(github.started) == 1 and "The watch is over" in github.comments[0]
assert "at" in json.loads(re.search(w.STATE.format("(.*?)"), github.comments[0])[1])
assert Clock.time - NOW <= timedelta(hours=11)
# Closing the issue stops it at the next check
github = play(GitHub(stop_after=4), {0: 0}, 11)
assert "Stopped by hand" in github.comments[0] and github.edits == 2
assert not github.started
# An announcement lost to a failure is sent at the next check
github = play(GitHub(fail=(3,)), {0: 2}, 1)
assert sum(c.startswith("@") for c in github.comments) == 1
# Three failures in a row stop the job, which the workflow reports
try:
    play(GitHub(fail=range(3, 99)), {0: 0}, 3)
    raise AssertionError("must fail")
except RuntimeError:
    pass
print("ok")
