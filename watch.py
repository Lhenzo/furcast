"""Live watch of dangerous weather, written in a GitHub issue. See docs/usage.md.

python watch.py once "Paris, Nice"            print one check
python watch.py ISSUE END "Paris, Nice"       check every 10 minutes until END (such as 2027-01-01T18:00+01:00)

The cities can be left empty: those of the alert, or else all of config.toml. Lightning needs Pillow.
"""

import io
import json
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import alert
import forecast as f
from alert import read

EVERY = 10  # minutes
JOB_HOURS = 5.5  # GitHub stops a job after 6 hours: the next one takes over
CALM_HOURS = 2  # without danger, before the same danger is announced again
NEAR, OVER = 30, 10  # km from the center: radar
FLASH_NEAR, FLASH_OVER = 50, 20  # km from the center: lightning
RAIN_DBZ, HEAVY_DBZ, HAIL_DBZ = 20, 45, 55  # radar echo
# Below 15°C, melting snow above the city makes plain rain look heavy.
# Seen on 29 December 2026: up to 51.5 over northern England, under light showers
COLD, COLD_HEAVY_DBZ = 15, 52
HEAVY_CELLS, HAIL_CELLS = 10, 5  # of 1 km²: fewer can be a false echo
STATE = "<!-- watch: {} -->"
ROWS = {
    "wind": "💨 Measured gusts",
    "rain": "🌧️ Heavy rain",
    "lightning": "⚡ Lightning",
    "hail": "🧊 Hail",
    "official": "📢 Official warning",
    "soon": "🔭 Next 3 hours",
}
SIGNS = ("", "🟠 ", "🔴 ")
CREDITS = (
    "Not an official warning. Gusts at airports: [aviationweather.gov](https://aviationweather.gov/), every 30 minutes. "
    "Radar: EUMETNET OPERA, CC BY 4.0, processed. Lightning: contains modified EUMETSAT Meteosat data {year}. "
    "Next hours: AROME by Météo-France, from [Open-Meteo.com](https://open-meteo.com/). Warnings: Météo-France.\n\n"
    "Look for yourself: [Keraunos](https://www.keraunos.org/), [Blitzortung](https://map.blitzortung.org/)."
)


def direction(dx, dy):
    """Such as "south-west", from distances to the east and to the north."""
    names = ("north", "north-east", "east", "south-east")
    names += ("south", "south-west", "west", "north-west")
    return names[round(math.degrees(math.atan2(dx, dy)) / 45) % 8]


# Measured at airports


def airports(city, now):
    """Reports of the last 70 minutes from airports about 40 km around."""
    lat, lon = city["lat"], city["lon"]
    box = f"{lat - 0.4:.2f},{lon - 0.55:.2f},{lat + 0.4:.2f},{lon + 0.55:.2f}"
    reply = read(
        "https://aviationweather.gov/api/data/metar",
        {"bbox": box, "format": "json", "hours": 2},
    )
    reports = [
        {
            "place": re.sub(r"\s+(Arpt|Intl|Fld)?,.*", "", r["name"]),
            "time": datetime.fromtimestamp(r["obsTime"], UTC),
            # no gust is reported when it is close to the mean wind
            "gust": round(max(r.get("wgst") or 0, r.get("wspd") or 0) * 1.852),
            "temp": r.get("temp"),
            # what is happening now: after the airport code and time, before the forecast
            "now": re.sub(
                r"^.*?\d{6}Z | (?:TEMPO|BECMG|NOSIG|RMK)\b.*", "", r["rawOb"]
            ),
        }
        for r in json.loads(reply or "[]")
    ]
    reports = [r for r in reports if now - r["time"] <= timedelta(minutes=70)]
    if not reports:
        raise RuntimeError("no recent airport report")
    return reports


def wind(city, reports):
    top = max(reports, key=lambda r: r["gust"])
    limits = f.CONFIG["alerts"]["gust"]
    return {
        "level": sum(top["gust"] >= limit for limit in limits),
        "value": top["gust"],
        "text": f"{top['gust']} km/h at {top['place']}, {clock(top['time'], city)}",
    }


def clock(moment, city):
    return f"{moment.astimezone(f.ZoneInfo(city['tz'])):%H:%M}"


def reported(reports, pattern):
    """Airports whose current weather holds a code, such as TS for a thunderstorm."""
    return sorted({
        r["place"] for r in reports if re.search(rf"(?<!\S){pattern}(?!\S)", r["now"])
    })


# Radar


def grid(lat, lon):
    """Column and row of a place on the OPERA grid: 1 km cells, equal-area projection centered on 55°N 10°E."""
    a, e2 = 6378137.0, 0.0066943799901413165
    e = math.sqrt(e2)

    def q(p):
        s = math.sin(p)
        return (1 - e2) * (
            s / (1 - e2 * s * s) - math.log((1 - e * s) / (1 + e * s)) / (2 * e)
        )

    p, p0, dl = math.radians(lat), math.radians(55), math.radians(lon - 10)
    pole = q(math.pi / 2)
    b, b0 = math.asin(q(p) / pole), math.asin(q(p0) / pole)
    radius = a * math.sqrt(pole / 2)
    d = a * math.cos(p0) / math.sqrt(1 - e2 * math.sin(p0) ** 2)
    d /= radius * math.cos(b0)
    k = 1 + math.sin(b0) * math.sin(b) + math.cos(b0) * math.cos(b) * math.cos(dl)
    k = radius * math.sqrt(2 / k)
    x = k * d * math.cos(b) * math.sin(dl)
    y = k / d
    y *= math.cos(b0) * math.sin(b) - math.sin(b0) * math.cos(b) * math.cos(dl)
    return (x + 1950000) / 1000, (2100000 - y) / 1000


class Radar:
    """Last radar picture of Europe. Tiles are only unpacked where needed."""

    def __init__(self, now):
        store = "https://s3.r1.cloud.eumetsat.int/openradar-24h/"
        now -= timedelta(minutes=now.minute % 5)
        for back in range(5, 45, 5):
            self.time = now - timedelta(minutes=back)
            name = f"{self.time:%Y/%m/%d}/OPERA/COMP/OPERA@{self.time:%Y%m%dT%H%M}@0@DBZH.tiff"
            try:
                self.raw = read(store + name)
                break
            except OSError:
                continue
        else:
            raise RuntimeError("no radar picture for 40 minutes")
        self.tiles, self.tags = {}, self.header()
        # what this reader expects: compressed 512 x 512 tiles of two 32-bit numbers
        shape = [self.tags.get(k, (0,))[0] for k in (256, 257, 259, 277, 317, 322)]
        if shape not in ([3800, 4400, 8, 2, 1, 512], [3800, 4400, 8, 2, 0, 512]):
            raise RuntimeError(f"radar file changed: {shape}")

    def header(self):
        raw, tags = self.raw, {}
        start = struct.unpack("<I", raw[4:8])[0]
        for i in range(struct.unpack("<H", raw[start : start + 2])[0]):
            at = start + 2 + 12 * i
            tag, kind, count, value = struct.unpack("<HHI4s", raw[at : at + 12])
            size, code = {3: (2, "H"), 4: (4, "I")}.get(kind, (0, ""))
            if code:
                if size * count > 4:
                    at = struct.unpack("<I", value)[0]
                    value = raw[at : at + size * count]
                tags[tag] = struct.unpack(f"<{count}{code}", value[: size * count])
        return tags

    def cell(self, col, row):
        """Echo in dBZ, nan when the radar sees nothing, -9999000 out of its reach."""
        n = row // 512 * -(-3800 // 512) + col // 512
        if n not in self.tiles:
            start, size = self.tags[324][n], self.tags[325][n]
            self.tiles[n] = zlib.decompress(self.raw[start : start + size])
        at = (row % 512 * 512 + col % 512) * 8
        return struct.unpack_from("<f", self.tiles[n], at)[0]

    def around(self, city):
        """[(km, direction, dBZ)] within NEAR km."""
        x, y = grid(city["lat"], city["lon"])
        found = []
        for col in range(int(x) - NEAR, int(x) + NEAR + 1):
            for row in range(int(y) - NEAR, int(y) + NEAR + 1):
                dx, dy = col + 0.5 - x, y - row - 0.5
                if math.hypot(dx, dy) <= NEAR:
                    found.append((
                        math.hypot(dx, dy),
                        direction(dx, dy),
                        self.cell(col, row),
                    ))
        blind = sum(v < -1000 for *_, v in found)
        if blind > len(found) / 2:
            raise RuntimeError("no radar here")
        return found


def rain(cells, reports):
    temps = [r["temp"] for r in reports or [] if r["temp"] is not None]
    limit = COLD_HEAVY_DBZ if temps and max(temps) < COLD else HEAVY_DBZ
    heavy = sorted(c for c in cells if c[2] >= limit)
    near, over = len(heavy), sum(km <= OVER for km, *_ in heavy)
    level = (near >= HEAVY_CELLS) + (over >= HEAVY_CELLS)
    if over >= HEAVY_CELLS:
        text = f"over the city, {near} km² within {NEAR} km"
    elif level:
        text = f"{near} km², nearest {heavy[0][0]:.0f} km to the {heavy[0][1]}"
    elif sum(v >= RAIN_DBZ for *_, v in cells) >= HEAVY_CELLS:
        text = f"rain within {NEAR} km, not heavy"
    else:
        text = f"no rain within {NEAR} km"
    return {"level": level, "value": near + 10000 * (level == 2), "text": text}


def hail(cells, reports):
    if places := reported(
        reports or [], r"[-+]?(?:VC)?(?:SH|TS)?(?:RA|SN)*G[RS](?:RA|SN)*"
    ):
        return {"level": 2, "value": 9999, "text": f"reported at {', '.join(places)}"}
    if cells is None:
        raise RuntimeError("no radar")
    strong = sorted(c for c in cells if c[2] >= HAIL_DBZ)
    if len(strong) >= HAIL_CELLS:
        text = f"possible {strong[0][0]:.0f} km to the {strong[0][1]} (very strong radar echo)"
        return {"level": 1, "value": len(strong), "text": text}
    return {"level": 0, "value": 0, "text": "no sign"}


# Lightning


def flash_time():
    """Time of the last complete lightning picture. The newest one can still be filling up."""
    page = read(
        "https://view.eumetsat.int/geoserver/mtg_fd/li_afa/wms",
        {"service": "WMS", "version": "1.3.0", "request": "GetCapabilities"},
    ).decode()
    last = re.search(r'<Dimension name="time" default="([^"]+)"', page)
    last = datetime.fromisoformat(last[1]) - timedelta(minutes=5)
    if datetime.now(UTC) - last > timedelta(minutes=45):
        raise RuntimeError(f"last lightning picture at {last:%H:%M} UTC")
    return last


def flashes(city, moment):
    """[(km, direction)] of the lightning seen from space in the 10 minutes before."""
    from PIL import Image

    size = 2 * FLASH_NEAR // 2  # pixels of 2 km, as the satellite sees
    dlat = FLASH_NEAR / 111.2
    dlon = dlat / math.cos(math.radians(city["lat"]))
    lat, lon, found = city["lat"], city["lon"], []
    for back in (0, 5):
        picture = read(
            "https://view.eumetsat.int/geoserver/wms",
            {
                "service": "WMS",
                "version": "1.3.0",
                "request": "GetMap",
                "layers": "mtg_fd:li_afa",
                "styles": "",
                "crs": "EPSG:4326",
                "bbox": f"{lat - dlat:.4f},{lon - dlon:.4f},{lat + dlat:.4f},{lon + dlon:.4f}",
                "width": size,
                "height": size,
                "format": "image/png",
                "transparent": "true",
                "time": f"{moment - timedelta(minutes=back):%Y-%m-%dT%H:%M}:00.000Z",
            },
        )
        # an error comes as text, which Pillow refuses
        opacity = Image.open(io.BytesIO(picture)).convert("RGBA").getchannel("A")
        for n, seen in enumerate(opacity.tobytes()):
            dx = (n % size + 0.5) * 2 - FLASH_NEAR
            dy = FLASH_NEAR - (n // size + 0.5) * 2
            if seen and math.hypot(dx, dy) <= FLASH_NEAR:
                found.append((math.hypot(dx, dy), direction(dx, dy)))
    return sorted(found)


def lightning(found, reports):
    if places := reported(reports or [], r"[-+]?(?:VC)?TS\w*"):
        return {
            "level": 2,
            "value": 9999,
            "text": f"thunderstorm reported at {', '.join(places)}",
        }
    if found is None:
        raise RuntimeError("no lightning data")
    if not found:
        return {"level": 0, "value": 0, "text": f"none within {FLASH_NEAR} km"}
    km, side = found[0]
    where = f"about {km:.0f} km to the {side}" if km > 5 else "over the city"
    level = 2 if km <= FLASH_OVER else 1
    return {"level": level, "value": 1000 - km, "text": where}


# Next hours and official warnings


def soon(city):
    reply = json.loads(
        read(
            "https://api.open-meteo.com/v1/forecast",
            {
                "latitude": city["lat"],
                "longitude": city["lon"],
                "minutely_15": "precipitation,wind_gusts_10m",
                "forecast_minutely_15": 12,
                "models": "meteofrance_arome_france_hd_15min",
            },
        )
    )["minutely_15"]
    gusts = [v for v in reply["wind_gusts_10m"] if v is not None]
    mm = [max(0, v) for v in reply["precipitation"] if v is not None]
    if not gusts or not mm:
        raise RuntimeError("AROME does not cover this place")
    return {
        "level": 0,
        "value": max(gusts),
        "text": f"gusts up to {max(gusts):.0f} km/h, {sum(mm):.0f} mm of rain",
    }


def warning(city, warnings, now):
    found, when = warnings
    today = now.astimezone(alert.PARIS).date().isoformat()
    if today not in found.get(city["department"], {}):
        raise RuntimeError("no warning published for today")
    color, what = found[city["department"]][today]
    text = alert.COLORS[color] + (f" for {', '.join(what)}" if what else "")
    text += f", published {clock(when, city)}"
    return {"level": max(0, color - 2), "value": color, "text": text}


# One check


def attempt(what, function, *args):
    """Result of a source, or None when it fails: shown as "no data", never as "nothing"."""
    try:
        return function(*args)
    except Exception as error:
        print(f"::warning::{what}: {error!r}", flush=True)
        return None


def check(cities, now):
    """{city: {row: {"level", "value", "text"} or None}}"""
    radar = attempt("radar", Radar, now)
    moment = attempt("lightning", flash_time)
    warnings = None
    if any("department" in c for c in cities):
        warnings = attempt("Vigilance", alert.vigilance)

    def one(city):
        name = city["name"]
        reports = attempt(f"{name}, airports", airports, city, now)
        cells = radar and attempt(f"{name}, radar", radar.around, city)
        seen = moment and attempt(f"{name}, lightning", flashes, city, moment)
        rows = {
            "wind": reports and wind(city, reports),
            "rain": cells and rain(cells, reports),
            "lightning": attempt(f"{name}, lightning", lightning, seen, reports),
            "hail": attempt(f"{name}, hail", hail, cells, reports),
            "soon": attempt(f"{name}, next hours", soon, city),
        }
        if "department" in city:
            rows["official"] = warnings and attempt(
                f"{name}, Vigilance", warning, city, warnings, now
            )
        return name, rows

    with ThreadPoolExecutor(4) as pool:
        return dict(pool.map(one, cities))


def update(memory, found, now):
    """Keep the worst of each row in `memory`, and return what to announce."""
    news = []
    for name, rows in found.items():
        for row, x in rows.items():
            if x is None or row == "soon":
                continue
            m = memory.setdefault(name, {}).setdefault(row, {"told": 0, "worst": None})
            if m["told"] and x["level"] < m["told"]:
                calm = now - datetime.fromisoformat(m["seen"])
                if calm >= timedelta(hours=CALM_HOURS):
                    m["told"] = x["level"]
            if x["level"] > m["told"]:
                m["told"] = x["level"]
                news.append((name, row, x))
            if x["level"] and x["level"] >= m["told"]:
                m["seen"] = now.isoformat()
            if not m["worst"] or x["value"] > m["worst"]["value"]:
                m["worst"] = {**x, "at": now.isoformat()}
    return news


def status(cities, found, memory, now, following):
    """Text of the comment that is rewritten after each check."""
    parts = [
        f"**Live watch**, last check {now.astimezone(alert.PARIS):%a %d %b at %H:%M}. {following}"
    ]
    for city in cities:
        name = city["name"]
        lines = [f"### {name}", "", "| | Now | Worst so far |", "|---|---|---|"]
        for row, title in ROWS.items():
            if row not in found[name]:
                continue
            x, worst = found[name][row], memory.get(name, {}).get(row, {}).get("worst")
            cell = SIGNS[x["level"]] + x["text"] if x else "❔ no data"
            past = ""
            if worst and worst["level"]:
                at = clock(datetime.fromisoformat(worst["at"]), city)
                past = f"{SIGNS[worst['level']]}{worst['text']} (seen {at})"
            elif worst and row == "wind":
                past = worst["text"]
            lines.append(f"| {title} | {cell} | {past} |")
        if city.get("warnings"):
            lines.append(f"\n[Official warnings]({city['warnings']})")
        parts.append("\n".join(lines))
    parts.append(f"<sub>{CREDITS.format(year=now.year)}</sub>")
    return "\n\n".join(parts)


def announce(news, now):
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER", "owner")
    lines = [
        f"- {SIGNS[x['level']]}**{name}**, {ROWS[row].split(' ', 1)[1].lower()}: {x['text']}"
        for name, row, x in sorted(news, key=lambda n: -n[2]["level"])
    ]
    return f"@{owner} At {now.astimezone(alert.PARIS):%H:%M}:\n\n" + "\n".join(lines)


# GitHub


def gh(*args, body=None):
    """Run the GitHub command line, tried three times."""
    with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8") as file:
        if body is not None:
            file.write(body)
            file.flush()
            args = [a.replace("BODY", file.name) for a in args]
        for n in range(3):
            done = subprocess.run(["gh", *args], capture_output=True, text=True)
            if done.returncode == 0:
                return done.stdout
            time.sleep(5 * n)
    raise RuntimeError(f"gh {args[0]} {args[1]}: {done.stderr.strip()}")


def last_comment(issue, now):
    """Status comment and memory of a watch that stopped less than an hour ago, to carry on."""
    pages = gh(
        "api",
        "--paginate",
        f"repos/{{owner}}/{{repo}}/issues/{issue}/comments",
        "--jq",
        # anyone can comment: only trust this workflow
        '.[] | select(.user.login == "github-actions[bot]") | {id, body} | @json',
    )
    for line in reversed(pages.splitlines()):
        comment = json.loads(line)
        if state := re.search(STATE.format("(.*?)"), comment["body"]):
            state = json.loads(state[1])
            if now - datetime.fromisoformat(state["at"]) < timedelta(hours=1):
                return comment["id"], state["memory"]
            break
    return None, {}


def cities_of(names, body):
    """Cities asked for, or else those of the alert, or else all."""
    if not names.strip():
        state = re.search(alert.STATE.format("(.*?)"), body)
        names = ", ".join(json.loads(state[1])) if state else ""
    return f.pick_cities(names)


def follow(issue, end, names):
    def view():
        return json.loads(gh("issue", "view", issue, "--json", "state,labels,body"))

    def write(body):
        """Rewrite the status comment, or create it the first time."""
        nonlocal comment
        if comment:
            path = f"repos/{{owner}}/{{repo}}/issues/comments/{comment}"
            gh("api", "-X", "PATCH", path, "-F", "body=@BODY", body=body)
        else:
            url = gh("issue", "comment", issue, "--body-file", "BODY", body=body)
            comment = url.strip().rsplit("-", 1)[1]

    begin, failures = datetime.now(UTC), 0
    cities = cities_of(names, view()["body"])
    comment, memory = last_comment(issue, begin)
    while True:
        now = datetime.now(UTC)
        due = now + timedelta(seconds=EVERY * 60 - now.timestamp() % (EVERY * 60))
        found = check(cities, now)
        news = update(memory, found, now)
        try:
            if news:  # first: this is the message that matters
                text = announce(news, now)
                gh("issue", "comment", issue, "--body-file", "BODY", body=text)
                news = []
            seen = view()
            labels = [x["name"] for x in seen["labels"]]
            stopped = seen["state"] != "OPEN" or "watch" not in labels
            if stopped:
                following = "Stopped by hand."
            elif due >= end:
                following = "The watch is over. To restart it, remove the label `watch` and add it again."
            else:
                following = (
                    f"Next at {due.astimezone(alert.PARIS):%H:%M}, until {end.astimezone(alert.PARIS):%a %H:%M}. "
                    "To stop, close the issue or remove the label `watch`."
                )
            state = STATE.format(json.dumps({"at": now.isoformat(), "memory": memory}))
            write(f"{status(cities, found, memory, now, following)}\n\n{state}")
            if stopped or due >= end:
                return
            failures = 0
        except RuntimeError as error:
            print(f"::warning::{error}", flush=True)
            failures += 1
            if failures == 3:  # the workflow says so in the issue
                raise
            for name, row, _ in news:  # not announced: try again next time
                memory[name][row]["told"] = 0
        if due >= begin + timedelta(hours=JOB_HOURS):
            inputs = {
                "issue": issue,
                "end": end.isoformat(),
                "cities": ", ".join(c["name"] for c in cities),
            }
            fields = [x for k, v in inputs.items() for x in ("-f", f"{k}={v}")]
            gh("workflow", "run", "watch.yml", *fields)
            return
        time.sleep(max(0, (due - datetime.now(UTC)).total_seconds()))


if __name__ == "__main__":
    if len(sys.argv) in (2, 3) and sys.argv[1] == "once":
        picked = f.pick_cities("".join(sys.argv[2:]))
        moment = datetime.now(UTC)
        results, memory = check(picked, moment), {}
        told = update(memory, results, moment)
        print(status(picked, results, memory, moment, "Single check."))
        print(
            "\n---\n" + announce(told, moment)
            if told
            else "\n---\nNothing to announce."
        )
    elif len(sys.argv) == 4:
        follow(sys.argv[1], datetime.fromisoformat(sys.argv[2]), sys.argv[3])
    else:
        raise SystemExit(__doc__)
