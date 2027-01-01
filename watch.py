"""Live watch of dangerous weather, written in a GitHub issue. See docs/usage.md.

python watch.py once "Paris, Nice"            print one check
python watch.py start "Paris, Lyon" 11        open one issue per city and start a watch for each, for 11 hours
python watch.py ISSUE END "Paris"             check every 15 minutes until END (such as 2027-01-01T18:00+01:00)

The cities can be left empty: those of the alert, or else the first of config.toml. Lightning needs Pillow.
"""

import functools
import io
import json
import math
import os
import re
import struct
import sys
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import alert
import forecast as f
from alert import gh, read

EVERY = 15  # minutes
JOB_HOURS = 5.5  # GitHub stops a job after 6 hours: the next one takes over
CALM_HOURS = 2  # without danger, before the same danger is announced again
CLOSE = 25  # km from the center: a report counts by itself. Further out, something must confirm it
SAME = (
    3  # km: two reports closer than this are one place, and cannot confirm each other
)
FRESH = {
    True: 100,
    False: 70,
}  # minutes: stations publish every hour, airports every 30 minutes
TREND = 10  # km/h in an hour: below, the wind is steady
NEAR, OVER = 30, 10  # km from the center: radar
FLASH_NEAR, FLASH_OVER = 50, 20  # km from the center: lightning
# Weather codes of airport reports
THUNDER = r"[-+]?(?:VC)?TS\w*"
HAIL = r"[-+]?(?:VC)?(?:SH|TS)?(?:RA|SN)*G[RS](?:RA|SN)*"
SNOW = {  # words: (code, highest level)
    "freezing rain": (r"[-+]?FZ(?:RA|DZ)\w*", 2),
    "heavy snow": (r"\+(?:SH|TS)?(?:RA)*SN\w*", 2),
    "snow": (r"[-+]?(?:VC)?(?:SH|TS)?(?:RA|DZ)*(?:SN|SG|PL)\w*", 1),
}
RAIN_DBZ, HEAVY_DBZ, HAIL_DBZ = 20, 45, 55  # radar echo
# Below 15°C, melting snow above the city makes plain rain look heavy.
# Seen on 29 December 2026: up to 51.5 over northern England, under light showers
COLD, COLD_HEAVY_DBZ = 15, 52
HEAVY_CELLS, HAIL_CELLS = 10, 5  # of 1 km²: fewer can be a false echo
STATE = "<!-- watch: {} -->"
STATIONS = "https://api.meteogate.eu/eu-eumetnet-surface-observations/collections/observations/"
ROWS = {
    "wind": "💨 Measured gusts",
    "rain": "🌧️ Heavy rain",
    "lightning": "⚡ Lightning",
    "hail": "🧊 Hail",
    "snow": "❄️ Snow and ice",
    "temp": "🌡️ Heat and cold",
    "official": "📢 Official warning",
    "soon": "🔭 Next hour",
}
SIGNS = ("", "🟠 ", "🔴 ")
CREDITS = (
    "Not an official warning. Weather stations: national weather services, from [EUMETNET](https://api.meteogate.eu/), CC BY 4.0, every hour or more often. "
    "Airports: [aviationweather.gov](https://aviationweather.gov/), every 30 minutes. "
    "Radar: EUMETNET OPERA, CC BY 4.0, processed. Lightning: contains modified EUMETSAT Meteosat data {year}. "
    "Next hour: AROME by Météo-France, from [Open-Meteo.com](https://open-meteo.com/). Warnings: Météo-France."
)


def direction(dx, dy):
    """Such as "south-west", from distances to the east and to the north."""
    names = ("north", "north-east", "east", "south-east")
    names += ("south", "south-west", "west", "north-west")
    return names[round(math.degrees(math.atan2(dx, dy)) / 45) % 8]


# Measured at weather stations and airports


def around(city):
    """South, west, north and east of a box about 40 km around."""
    lat, lon = city["lat"], city["lon"]
    return lat - 0.4, lon - 0.55, lat + 0.4, lon + 0.55


def report(city, place, lat, lon, time, **values):
    x = (lon - city["lon"]) * 111.2 * math.cos(math.radians(city["lat"]))
    y = (lat - city["lat"]) * 111.2
    # "Paris/Orly" is Orly, "Melun/Villaroche" is Melun
    place = re.sub(rf"^{re.escape(city['name'])}[ ,/]+(?=\w)", "", place, flags=re.I)
    place = place.split("/")[0]
    return {
        **{"place": place, "x": x, "y": y, "km": round(math.hypot(x, y)), "time": time},
        **{"station": False, "gust": None, "temp": None, "mm": None, "now": ""},
        **values,
    }


def airports(city):
    """Airport reports of the last 3 hours."""
    reply = read(
        "https://aviationweather.gov/api/data/metar",
        {
            "bbox": ",".join(f"{v:.2f}" for v in around(city)),
            "format": "json",
            "hours": 3,
        },
    )
    return [
        report(
            city,
            re.sub(r"\s+(Arpt|Intl|Fld)?,.*", "", r["name"]),
            r["lat"],
            r["lon"],
            datetime.fromtimestamp(r["obsTime"], UTC),
            # no gust is reported when it is close to the mean wind
            gust=round(max(r.get("wgst") or 0, r.get("wspd") or 0) * 1.852),
            temp=r.get("temp"),
            # what is happening now: after the airport code and time, before the forecast
            now=re.sub(r"^.*?\d{6}Z | (?:TEMPO|BECMG|NOSIG|RMK)\b.*", "", r["rawOb"]),
        )
        for r in json.loads(reply or "[]")
    ]


@functools.cache
def station_names(box):
    found = json.loads(read(STATIONS + "locations", {"bbox": box}))
    return {s["id"]: s["properties"]["name"] for s in found["features"]}


def stations(city, now):
    """Official weather stations of the last 3 hours, every hour or more often. Europe only."""
    south, west, north, east = around(city)
    names = station_names(f"{west:.2f},{south:.2f},{east:.2f},{north:.2f}")
    corners = ((west, south), (east, south), (east, north), (west, north))
    corners = ",".join(f"{x:.2f} {y:.2f}" for x, y in (*corners, corners[0]))
    reply = json.loads(
        read(
            STATIONS + "area",
            {
                "coords": f"POLYGON(({corners}))",
                "datetime": f"{now - timedelta(hours=3):%Y-%m-%dT%H:%M:%SZ}/{now:%Y-%m-%dT%H:%M:%SZ}",
                "standard_names": "wind_speed_of_gust,air_temperature,precipitation_amount",
            },
        )
    )
    reports = []
    for c in reply.get("coverages", [reply]):
        axes = c["domain"]["axes"]
        name = names.get(c.get("metocean:wigosId"), "the station")
        name = re.sub(r"_AUTOM.*", "", name).replace("_", " ").title()

        def value(n, what, ends, low, high):
            """Largest value at a time. Some stations send 0 K for a missing temperature."""
            found = [
                v["values"][n]
                for k, v in c["ranges"].items()
                if k.startswith(what + ":") and k.endswith(ends)
            ]
            found = [v for v in found if v is not None and low <= v <= high]
            return max(found, default=None)

        for n, moment in enumerate(axes["t"]["values"]):
            gust = value(n, "wind_speed_of_gust", ("PT10M", "PT1H"), 0, 90)
            mm = value(n, "precipitation_amount", "PT1H", -1, 200)
            reports.append(
                report(
                    city,
                    name,
                    axes["y"]["values"][0],
                    axes["x"]["values"][0],
                    datetime.fromisoformat(moment),
                    station=True,
                    gust=None if gust is None else round(gust * 3.6),
                    temp=value(n, "air_temperature", "PT0S", -60, 60),
                    mm=None if mm is None else max(0, mm),
                )
            )
    return reports


def recent(reports, now):
    """Last reports of each place, over 45 minutes, each with its gust an hour before."""
    fresh, last = [], {}
    for r in reports:
        key = r["place"], r["station"]
        last[key] = max(last.get(key, r["time"]), r["time"])
    for r in reports:
        oldest = last[r["place"], r["station"]] - timedelta(minutes=45)
        oldest = max(oldest, now - timedelta(minutes=FRESH[r["station"]]))
        if r["time"] < oldest:
            continue
        before = [
            p["gust"]
            for p in reports
            if (p["place"], p["station"]) == (r["place"], r["station"])
            and p["gust"] is not None
            and 45 <= (r["time"] - p["time"]).total_seconds() / 60 <= 75
        ]
        fresh.append({**r, "before": max(before, default=None)})
    return fresh


def nearest(reports, what):
    """Report of the reference, the strongest gust if it has several: the nearest weather station, or else the nearest airport."""
    known = [r for r in reports if r[what] is not None]
    return min(
        known,
        key=lambda r: (
            not (r["station"] and r["km"] <= CLOSE),
            r["km"],
            -(r["gust"] or 0),
            -r["time"].timestamp(),
        ),
        default=None,
    )


def split(reports, found):
    """Reports of `found` that count by themselves, and those too far for that."""
    close = max(CLOSE, min((r["km"] for r in reports), default=0))
    return [r for r in found if r["km"] <= close], [r for r in found if r["km"] > close]


def apart(some, others):
    """Whether two different places say the same."""
    return any(
        math.hypot(a["x"] - b["x"], a["y"] - b["y"]) > SAME
        for a in some
        for b in others
    )


def at(r, city):
    return f"{r['place']} ({r['km']} km), {clock(r['time'], city)}"


def clock(moment, city):
    return f"{moment.astimezone(f.ZoneInfo(city['tz'])):%H:%M}"


def wind(city, reports, backed=False):
    """Gust at the reference, and the peak around. `backed`: the official warning or the alert expects it."""
    known = [r for r in reports if r["gust"] is not None]
    if not known:
        raise RuntimeError("no gust measured")
    limits = f.CONFIG["alerts"]["gust"]
    main = nearest(known, "gust")
    close, far = split(known, known)
    strong = [r for r in far if r["gust"] >= limits[0]]
    real = backed or apart(strong, [r for r in known if r["gust"] >= limits[0]])
    top = max(close + (strong if real else []), key=lambda r: (r["gust"], r["station"]))
    peak = top["gust"] > main["gust"]
    text = f"{main['gust']} km/h at {at(main, city)}"
    if peak:
        text += f" · peak {top['gust']} at {at(top, city)}"
    if strong and not real:
        alone = max(strong, key=lambda r: r["gust"])
        text += f" · one-off {alone['gust']} at {at(alone, city)}, not confirmed"
    change = main["gust"] - main["before"] if main["before"] is not None else 0
    trend = "increasing" if change >= TREND else "easing" if change <= -TREND else ""
    if peak and trend == "easing":  # not where it is strongest
        trend = ""
    say = f"{main['gust']} km/h at {main['place']} at {clock(main['time'], city)}"
    if trend:
        say = f"gusts are {trend}, {say} ({main['before']} an hour before)"
    else:
        say = f"gusts of {say}"
    if peak:
        say += f", peak {top['gust']} at {top['place']}"
    level = sum(top["gust"] >= limit for limit in limits)
    return {"level": level, "value": top["gust"], "text": text, "say": say}


def reported(reports, code, backed=False):
    """Level and places of a weather code, such as TS: 2 nearby, 1 further out and confirmed, 0 otherwise."""
    found = {
        r["place"]: r for r in reports if re.search(rf"(?<!\S){code}(?!\S)", r["now"])
    }
    close, far = split(reports, list(found.values()))
    level = 2 if close else 1 if far and (backed or apart(far, far)) else 0
    return level, ", ".join(f"{r['place']} ({r['km']} km)" for r in close or far)


def snow(reports, backed=False):
    air = nearest(reports, "temp")
    lone = ""
    for words, (code, most) in SNOW.items():
        level, where = reported(reports, code, backed)
        if level:
            say = f"{words} reported at {where}"
            if air:
                say += f", {air['temp']:.0f}°C at {air['place']}"
            level = min(level, most)
            text = f"{words} reported at {where}"
            return {"level": level, "value": level, "text": text, "say": say}
        lone = lone or (
            where and f"one-off, {words} reported at {where}, not confirmed"
        )
    if not any(r["now"] for r in reports) and not (air and air["temp"] > 5):
        raise RuntimeError("no airport report")
    return {"level": 0, "value": 0, "text": lone or "none", "quiet": not lone}


def temperature(city, reports):
    r = nearest(reports, "temp")
    if not r:
        raise RuntimeError("no temperature measured")
    hot = sum(r["temp"] >= limit for limit in f.CONFIG["alerts"]["tmax"])
    cold = sum(r["temp"] <= limit for limit in f.CONFIG["alerts"]["tmin"])
    return {
        "level": hot or cold,
        "value": abs(r["temp"] - 15),  # the worst is the furthest from mild
        "text": f"{r['temp']:.0f}°C at {at(r, city)}",
        "say": f"{'very hot' if hot else 'very cold'}, {r['temp']:.0f}°C at {r['place']} at {clock(r['time'], city)}",
        "quiet": not (hot or cold),
    }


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


def rain(city, cells, reports):
    """Radar echo, and what fell in an hour at the stations nearby."""
    wet = [r for r in split(reports, reports)[0] if r["mm"] is not None]
    wet = max(wet, key=lambda r: r["mm"], default=None)
    if cells is None and not wet:
        raise RuntimeError("no radar, no station")
    temps = [r["temp"] for r in reports if r["temp"] is not None]
    limit = COLD_HEAVY_DBZ if temps and max(temps) < COLD else HEAVY_DBZ
    heavy = sorted(c for c in cells or [] if c[2] >= limit)
    near, over = len(heavy), sum(km <= OVER for km, *_ in heavy)
    level = (near >= HEAVY_CELLS) + (over >= HEAVY_CELLS)
    say = []
    if cells is None:
        text = "no radar"
    elif over >= HEAVY_CELLS:
        text = f"over the city, {near} km² within {NEAR} km"
        say = ["heavy rain over the city"]
    elif level:
        text = f"{near} km², nearest {heavy[0][0]:.0f} km to the {heavy[0][1]}"
        say = [f"heavy rain about {heavy[0][0]:.0f} km to the {heavy[0][1]}"]
    elif sum(v >= RAIN_DBZ for *_, v in cells) >= HEAVY_CELLS:
        text = f"rain within {NEAR} km, not heavy"
    else:
        text = f"no rain within {NEAR} km"
    if wet and wet["mm"] >= 0.5:
        text += f" · {wet['mm']:.0f} mm in an hour at {at(wet, city)}"
        soaked = sum(wet["mm"] >= limit for limit in f.CONFIG["alerts"]["hour"])
        level = max(level, soaked)
        if soaked:
            say.append(f"{wet['mm']:.0f} mm of rain in an hour at {wet['place']}")
    return {
        "level": level,
        "value": near + 10000 * (level == 2),
        "text": text,
        "say": ", ".join(say),
        "raining": sum(v >= RAIN_DBZ and km <= OVER / 2 for km, _, v in cells or [])
        >= HEAVY_CELLS,
    }


def hail(cells, reports, backed=False):
    backed = backed or sum(v >= HEAVY_DBZ for *_, v in cells or []) >= HAIL_CELLS
    level, where = reported(reports, HAIL, backed)
    if level:
        text = f"reported at {where}"
        return {"level": level, "value": 9999, "text": text, "say": f"hail {text}"}
    if cells is None:
        raise RuntimeError("no radar")
    strong = sorted(c for c in cells if c[2] >= HAIL_DBZ)
    if len(strong) >= HAIL_CELLS:
        text = f"possible {strong[0][0]:.0f} km to the {strong[0][1]}"
        return {
            "level": 1,
            "value": len(strong),
            "text": f"{text} (very strong radar echo)",
            "say": f"hail {text}",
        }
    lone = f", one-off reported at {where}, not confirmed" if where else ""
    return {"level": 0, "value": 0, "text": f"no sign{lone}"}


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


def lightning(found, reports, backed=False):
    level, where = reported(reports, THUNDER, backed)
    if level < 2 and found:  # the satellite says where
        km, side = found[0]
        text = f"about {km:.0f} km to the {side}" if km > 5 else "over the city"
        level = 2 if km <= FLASH_OVER else 1
        say = f"thunderstorm {text}"
        return {"level": level, "value": 1000 - km, "text": text, "say": say}
    if level:
        text = f"thunderstorm reported at {where}"
        return {"level": level, "value": 9999, "text": text, "say": text}
    if found is None:
        raise RuntimeError("no lightning data")
    lone = f", one-off thunder reported at {where}, not confirmed" if where else ""
    return {"level": 0, "value": 0, "text": f"none within {FLASH_NEAR} km{lone}"}


# Next hour and official warnings


def soon(city, now):
    reply = json.loads(
        read(
            "https://api.open-meteo.com/v1/forecast",
            {
                "latitude": city["lat"],
                "longitude": city["lon"],
                "minutely_15": "precipitation,wind_gusts_10m,snowfall",
                "forecast_minutely_15": 6,
                "models": "meteofrance_arome_france_hd_15min",
            },
        )
    )["minutely_15"]
    steps = []  # each covers the 15 minutes before its time
    for end, *values in zip(*reply.values(), strict=True):
        start = datetime.fromisoformat(end).replace(tzinfo=UTC) - timedelta(minutes=15)
        if start + timedelta(minutes=15) > now and None not in values:
            steps.append((start, *values))
    if len(steps) < 4:
        raise RuntimeError("AROME does not cover this place")
    steps = steps[:4]
    gust = round(max(s[2] for s in steps))
    mm, snow = sum(max(0, s[1]) for s in steps), sum(s[3] for s in steps)
    wet = next((s[0] for s in steps if s[1] >= 0.2), None)
    wait = wet and max(0, round((wet - now).total_seconds() / 300) * 5)
    text, kind = f"gusts up to {gust} km/h, ", "snow" if snow >= 0.1 else "rain"
    if wet:
        text += f"{mm:.0f} mm of {kind}" if mm >= 1 else f"a little {kind}"
        text += f" starting in about {wait} min" if wait else ""
    else:
        text += "no rain"
    text += f", about {snow:.0f} cm on the ground" if snow >= 0.5 else ""
    return {
        **{"level": 0, "value": gust, "text": text},
        **{"gust": gust, "wait": wait, "kind": kind},
    }


def warning(city, warnings, now):
    found, when = warnings
    today = now.astimezone(alert.PARIS).date().isoformat()
    if today not in found.get(city["department"], {}):
        raise RuntimeError("no warning published for today")
    _, what = found[city["department"]][today]
    snowy = "avalanches" in what  # in the mountains of the department, not in the city
    what = {k: v for k, v in what.items() if k != "avalanches"}
    color = max(what.values(), default=1)
    sign, name = alert.COLORS[color].split()
    what = ", ".join(k for k, v in what.items() if v == color)
    level = max(0, color - 2)
    text = name + (f" for {what}" if what else "")
    text += ", apart from avalanches in the mountains" if snowy else ""
    return {
        "level": level,
        "value": color,
        "text": f"{'' if level else sign + ' '}{text}, published {clock(when, city)}",
        "say": f"{sign} Météo-France: {name} warning{f' for {what}' if what else ''}.",
    }


# One check


def attempt(what, function, *args):
    """Result of a source, or None when it fails: shown as "no data", never as "nothing"."""
    try:
        return function(*args)
    except Exception as error:
        print(f"::warning::{what}: {error!r}", flush=True)
        return None


def check(cities, now, expected=None):
    """{city: {row: {"level", "value", "text"} or None}}. `expected`: dangers of the alert, {city: {day: {hazard: level}}}."""
    radar = attempt("radar", Radar, now)
    moment = attempt("lightning", flash_time)
    warnings = None
    if any("department" in c for c in cities):
        warnings = attempt("Vigilance", alert.vigilance)

    def one(city):
        name = city["name"]
        reports = attempt(f"{name}, airports", airports, city) or []
        reports += attempt(f"{name}, stations", stations, city, now) or []
        reports = recent(reports, now)
        cells = radar and attempt(f"{name}, radar", radar.around, city)
        seen = moment and attempt(f"{name}, lightning", flashes, city, moment)
        today = now.astimezone(f.ZoneInfo(city["tz"])).date().isoformat()
        alerts = (expected or {}).get(name, {}).get(today, {})
        colors = (warnings or ({},))[0].get(city.get("department"), {})
        colors = colors.get(today, (1, {}))[1]
        orange = {k for k, color in colors.items() if color >= 3}
        storm = "thunderstorms" in orange
        sources = {
            "wind": (wind, city, reports, "wind" in orange or "gust" in alerts),
            "rain": (rain, city, cells, reports),
            "lightning": (lightning, seen, reports, storm),
            "hail": (hail, cells, reports, storm or bool(seen)),
            "snow": (snow, reports, "snow and ice" in orange or "snow" in alerts),
            "temp": (temperature, city, reports),
            "soon": (soon, city, now),
        }
        if "department" in city:
            sources["official"] = (warning, city, warnings, now)
        return name, {k: attempt(f"{name}, {k}", *v) for k, v in sources.items()}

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


def active(rows):
    """Rows in danger, the worst first."""
    found = [k for k in ROWS if rows.get(k) and rows[k]["level"]]
    return sorted(found, key=lambda k: -rows[k]["level"])


def glance(rows):
    """One line that sums up a city."""
    worst = active(rows)
    said = [rows[k]["say"] for k in worst if k != "official"]
    if "official" in worst:
        said.append(rows["official"]["say"].split(" ", 1)[1].rstrip("."))
    missing = [ROWS[k].split(" ", 1)[1].lower() for k in rows if rows[k] is None]
    text = SIGNS[rows[worst[0]]["level"]] if worst else "❔ " if missing else "🟢 "
    text += (
        f"**{sentence('. '.join(map(sentence, said)) or 'nothing dangerous seen')}.**"
    )
    if rows.get("soon"):
        text += f" Next hour: {rows['soon']['text']}."
    return text + (f" No data: {', '.join(missing)}." if missing else "")


def sentence(text):
    return text[:1].upper() + text[1:]


def share(city, rows, first, now):
    """Message ready for WhatsApp, about everything in danger. `first`: the row that got worse."""
    others = [k for k in active(rows) if k not in {first, "official"}]
    said = [rows[k]["say"] for k in (first, *others) if k != "official"]
    lines = []
    if said:
        said = ". ".join([said[0], *map(sentence, said[1:])])
        lines.append(
            f"{ROWS[first].split()[0]} *{city['name']}, {clock(now, city)}*: {said}."
        )
    else:
        lines.append(f"📢 *{city['name']}, {clock(now, city)}*")
    next_hour, coming = [], rows.get("soon") or {}
    raining = (rows.get("rain") or {}).get("raining")
    windy = (rows.get("wind") or {}).get("level")
    if coming and (windy or coming["gust"] >= f.CONFIG["alerts"]["gust"][0]):
        next_hour.append(f"Up to {coming['gust']} km/h expected in the next hour.")
    if raining:  # the radar cannot tell rain from snow
        if not rows["rain"]["level"] and not (rows.get("snow") or {}).get("level"):
            next_hour.append("Rain over the city now.")
    elif coming.get("wait") is not None:
        wait = coming["wait"]
        when = f"expected in about {wait} minutes" if wait else "about to start"
        next_hour.append(f"{sentence(coming['kind'])} {when}.")
    lines += [" ".join(next_hour)] if next_hour else []
    if (rows.get("official") or {}).get("level"):
        lines.append(rows["official"]["say"])
    return "\n".join(lines)


def status(cities, found, memory, now, following):
    """Text of the comment that is rewritten after each check."""
    parts = [
        f"**Live watch**, last check {now.astimezone(alert.PARIS):%a %d %b at %H:%M}. {following}"
    ]
    for city in cities:
        name = city["name"]
        lines = [f"### {name}", "", f.links(city), "", glance(found[name]), ""]
        lines += ["| | Now | Worst so far |", "|---|---|---|"]
        for row, title in ROWS.items():
            if row not in found[name]:
                continue
            x, worst = found[name][row], memory.get(name, {}).get(row, {}).get("worst")
            danger = worst and worst["level"]
            if x and x.get("quiet") and not danger:
                continue
            cell = SIGNS[x["level"]] + x["text"] if x else "❔ no data"
            past = ""
            if danger:
                when = clock(datetime.fromisoformat(worst["at"]), city)
                past = f"{SIGNS[worst['level']]}{worst['text']} (seen {when})"
            elif worst and row == "wind":
                past = worst["text"]
            lines.append(f"| {title} | {cell} | {past} |")
        parts.append("\n".join(lines))
    parts.append(f"<sub>{CREDITS.format(year=now.year)}</sub>")
    return "\n\n".join(parts)


def announce(cities, found, news, now):
    """Comment with a mention: what got worse, where to look, and a message to share for each city."""
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER", "owner")
    news = sorted(news, key=lambda n: -n[2]["level"])
    parts = [f"@{owner} At {now.astimezone(alert.PARIS):%H:%M}:"]
    for city in cities:
        mine = [(row, x) for name, row, x in news if name == city["name"]]
        if not mine:
            continue
        lines = [
            f"- {SIGNS[x['level']]}**{city['name']}**, {ROWS[row].split(' ', 1)[1].lower()}: {x['text']}"
            for row, x in mine
        ]
        draft = share(city, found[city["name"]], mine[0][0], now)
        parts += ["\n".join(lines), f.links(city), f"```text\n{draft}\n```"]
    return "\n\n".join(parts)


# GitHub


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


def expected_in(body):
    """Cities of an issue and the dangers the alert expects there, {} if it is not an alert."""
    state = re.search(alert.STATE.format("(.*?)"), body)
    return json.loads(state[1]) if state else {}


def cities_of(names, body=""):
    """Cities asked for, or else those of the issue, or else the first of config.toml."""
    names = names.strip() or ", ".join(expected_in(body))
    return f.pick_cities(names) if names else f.CONFIG["cities"][:1]


def start(names, hours):
    """Open one issue per city, and start a watch for each."""
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER", "@me")
    today = datetime.now(alert.PARIS)
    for city in cities_of(names):
        name = city["name"]
        body = f"Weather checked every {EVERY} minutes, below."
        if "found" in city:
            body += f" Place found: **{city['found']}**."
        # read again if the label is removed and added back
        body += "\n\n" + alert.STATE.format(json.dumps({name: {}}))
        title = f"Live watch: {name}, {today:%a} {today.day}"
        options = ("--label", "watch", "--assignee", owner, "--body-file", "BODY")
        url = gh("issue", "create", "--title", title, *options, body=body)
        issue = url.strip().rsplit("/", 1)[1]
        fields = (f"issue={issue}", f"cities={name}", f"hours={hours}")
        fields = [x for field in fields for x in ("-f", field)]
        gh("workflow", "run", "watch.yml", *fields)
        print(f"{name}: issue {issue}")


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
    body = view()["body"]
    cities = cities_of(names, body)
    comment, memory = last_comment(issue, begin)
    while True:
        now = datetime.now(UTC)
        due = now + timedelta(seconds=EVERY * 60 - now.timestamp() % (EVERY * 60))
        found = check(cities, now, expected_in(body))
        news = update(memory, found, now)
        try:
            if news:  # first: this is the message that matters
                text = announce(cities, found, news, now)
                gh("issue", "comment", issue, "--body-file", "BODY", body=text)
                news = []
            seen = view()
            body = seen["body"]  # the alert can change during the watch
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
            "\n---\n" + announce(picked, results, told, moment)
            if told
            else "\n---\nNothing to announce."
        )
    elif len(sys.argv) == 4 and sys.argv[1] == "start":
        start(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 4:
        follow(sys.argv[1], datetime.fromisoformat(sys.argv[2]), sys.argv[3])
    else:
        raise SystemExit(__doc__)
