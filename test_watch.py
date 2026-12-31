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

# Reports: only what happens now, and never the code of an airport (EGSS holds GS)
reply = [
    {"name": f"{name}/Any Arpt, XX, YY", "obsTime": NOW.timestamp() - ago, **wind}
    | {"rawOb": f"METAR {raw}", "temp": 9}
    for name, ago, wind, raw in (
        ("Stansted", 600, {"wspd": 23, "wgst": 25}, "EGSS 010850Z 23023G25KT 9999 -RA"),
        ("Orly", 600, {"wspd": 30, "wgst": 50}, "LFPO 010850Z 27030G50KT TEMPO TSGR"),
        ("Old", 9000, {"wspd": 90}, "LFPX 010630Z 27090KT +TSGR"),
    )
]
w.read = lambda url, query=None: json.dumps(reply).encode()
reports = w.airports(PARIS, NOW)
assert len(reports) == 2
assert w.wind(PARIS, reports) == {
    "level": 2,
    "value": 93,
    "text": "93 km/h at Orly/Any, 09:50",
}
assert w.hail([], reports)["level"] == w.lightning([], reports)["level"] == 0
reports[0]["now"] = "27030KT +TSGRRA BKN018CB"
assert w.hail([], reports)["level"] == w.lightning([], reports)["level"] == 2

# Radar: a few strong cells can be a false echo
cells = [(20 + n / 10, "west", 50) for n in range(9)]
assert w.rain(cells, None)["level"] == 0
assert w.rain([*cells, (12, "west", 46)], None) == {
    "level": 1,
    "value": 10,
    "text": "10 km², nearest 12 km to the west",
}
assert w.rain([(n, "west", 50) for n in range(12)], None)["level"] == 2
assert w.rain([(n, "west", 50) for n in range(12)], [{"temp": 9}])["level"] == 0
assert w.rain([(n, "west", 53) for n in range(12)], [{"temp": 9}])["level"] == 2
assert w.rain([(5, "west", float("nan"))], None)["text"] == "no rain within 30 km"
assert w.hail([(5, "west", 56)] * 4, None)["level"] == 0
assert "possible 5 km" in w.hail([(5, "west", 56)] * 5, None)["text"]

# Lightning
assert [w.lightning(x, None)["level"] for x in ([], [(40, "west")], [(8, "west")])] == [
    0,
    1,
    2,
]

# A source that fails is unknown, not calm
with contextlib.redirect_stdout(io.StringIO()):
    assert w.attempt("x", w.lightning, None, None) is None
    assert w.attempt("x", w.hail, None, reports[1:]) is None


def rows(level, **others):
    base = {"wind": {"level": level, "value": 60 + 20 * level, "text": f"L{level}"}}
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
text = w.status([PARIS], rows(0, rain=None), memory, NOW, "Next.")
assert "| 🌧️ Heavy rain | ❔ no data |  |" in text and "🔴 L2 (seen 10:30)" in text, text

# Cities: those asked for, those of the alert, or all
body = "Alert " + alert.STATE.format('{"Nice": {"2027-01-01": {"gust": 1}}}')
assert w.cities_of("Paris", body) == [PARIS]
assert w.cities_of("", body) == [NICE]
assert w.cities_of("", "no state") == w.f.CONFIG["cities"]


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

    def check(cities, now):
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
assert timedelta(hours=5.3) < Clock.time - NOW < timedelta(hours=5.6)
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
