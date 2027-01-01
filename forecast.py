"""Weekly forecast drafted from many weather models. See docs/method.md.

python forecast.py draft                    fetch the models, write data/raw/<UTC time>.json and draft.md
python forecast.py draft charts             same, with charts in data/charts (needs matplotlib)
CITIES="Lyon, Nice" python forecast.py draft   only these cities, from config.toml or looked up by name
SAVED=true python forecast.py draft         reuse the last saved data
python forecast.py final BODY.md DATE       read the corrected issue, write data/final/<date>.json and one image per city
"""

import copy
import json
import math
import os
import re
import sys
import time
import tomllib
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).parent
CONFIG = tomllib.loads((ROOT / "config.toml").read_text(encoding="utf-8"))
MODELS = CONFIG["models"]
SHOWN_DAYS = 7
SHOWN_CHECKS = 3
EVENING = 18  # a run by hand before this hour shows the rest of today, then 6 days
WET_MM = 1.0  # in a day: a wet day
BLOCK_WET_MM = 0.3  # in 3 hours: wet in the rain chart
PART_WET_MM = 0.5  # in 6 hours: this part of the day is named in the text
MODERATE, HEAVY = 1, 4  # mm in the wettest hour
RAIN_COLORS = {"light": "#84b9f3", "moderate": "#257de0", "heavy": "#0e3d7e"}
SAME_WAY = 0.7  # agreement on wind direction, from 0 to 1, needed to draw an arrow
PARTS = ("early hours", "morning", "afternoon", "evening")  # 6 hours each, from 0h
VARS = {  # name: (Open-Meteo variable, table title)
    "rain": ("precipitation_sum", "Rain (mm)"),
    "gust": ("wind_gusts_10m_max", "Max gust (km/h)"),
    "tmax": ("temperature_2m_max", "Max temperature (°C)"),
    "tmin": ("temperature_2m_min", "Min temperature (°C)"),
    "cloud": ("cloud_cover_mean", "Cloud cover (%)"),
}
KEPT = {  # saved for alerts and the scorecard, not shown in the issue
    "snow": "snowfall_sum",  # cm
    "code": "weather_code",
    "cape": "cape_max",
}
HAZARDS = {  # limits in config.toml. name: (level 1, level 2, wording, unit)
    "gust": ("strong wind", "very strong wind", "Gusts", " km/h"),
    "rain": ("heavy rain", "very heavy rain", "Rain in the day", " mm"),
    "hour": ("downpour", "violent downpour", "Rain in the wettest hour", " mm"),
    "tmax": ("heat", "extreme heat", "Warmest", "°C"),
    "tmin": ("cold", "severe cold", "Coldest", "°C"),
    "snow": ("snow", "heavy snow", "Snow", " cm"),
}
EDITING = """<details><summary>How to correct this draft</summary>

1. Edit the text blocks: `...`, then Edit. Keep the shape of each line, with commas between the parts: `Mon 28: 🌦️ 4/9°C, light rain in the morning (2 mm), gusts 40 km/h`
2. Words with a meaning: dry, maybe, light, moderate, heavy, early hours, morning, afternoon, evening, all day. Other sentences, on a day or on their own line, are shown as written.
3. Close the issue: a comment shows one image per city. To change an image, reopen, edit and close again.

[Full guide](../blob/main/docs/usage.md)

</details>"""
RUN = "<!-- run: {} -->"  # in the issue: which file of data/raw it was made from
START = "<!-- start: {} -->"  # and the first hour shown in each city, when the day is not whole
LINE = re.compile(r"^\w{3} (\d{1,2}): .*?(-?\d+)/(-?\d+)°C(.*)$", re.M)


def get_json(url, query):
    for attempt in range(3):
        wait = 20
        try:
            with urllib.request.urlopen(
                f"{url}?{urllib.parse.urlencode(query)}", timeout=60
            ) as r:
                return json.load(r)
        except urllib.error.HTTPError as error:
            reason = error.read().decode(errors="replace")[:200]
            after = error.headers.get("Retry-After", "")
            wait = int(after) + 1 if after.isdigit() else wait
            # an hour or a day: only another machine, with another address, can help
            if attempt == 2 or wait > 90:
                raise RuntimeError(f"HTTP {error.code}, {reason}") from error
        except OSError:
            if attempt == 2:
                raise
        time.sleep(wait)


def search(name):
    """City found by name, for those missing from config.toml."""
    found = get_json(
        "https://geocoding-api.open-meteo.com/v1/search", {"name": name, "count": 1}
    ).get("results")
    if not found:
        raise SystemExit(f"City not found: {name}. Check the spelling.")
    place = found[0]
    link = f"{place['name']}_{place.get('country', '')}_{place['id']}".lower().replace(
        " ", "-"
    )
    link = unicodedata.normalize("NFKD", link).encode("ascii", "ignore").decode()
    french = {}
    if place.get("country_code") == "FR":
        french["warnings"] = "https://vigilance.meteofrance.fr/fr"
        if code := (place.get("postcodes") or [""])[0]:
            corsica = "2A" if code < "202" else "2B"
            french["department"] = corsica if code[:2] == "20" else code[:2]
    return {
        **french,
        "name": place["name"],
        "lat": place["latitude"],
        "lon": place["longitude"],
        "tz": place["timezone"],
        "meteoblue": f"https://www.meteoblue.com/en/weather/forecast/multimodel/{link}",
        "found": ", ".join(
            place[k] for k in ("name", "admin1", "country") if place.get(k)
        ),
    }


def links(city):
    """Line of links to check a city at a glance. Keraunos and Blitzortung are never read: their terms exclude it."""
    found = [f"[meteoblue]({city['meteoblue']})"] if "meteoblue" in city else []
    if "warnings" in city:
        found.append(f"[official warnings]({city['warnings']})")
    found.append("[Keraunos, storms](https://www.keraunos.org/)")
    spot = f"#8/{city['lat']:.2f}/{city['lon']:.2f}" if "lat" in city else ""
    found.append(f"[Blitzortung, lightning](https://map.blitzortung.org/{spot})")
    return "🔎 " + " · ".join(found)


def pick_cities(names):
    """Cities of a comma-separated list, or all of config.toml if it is empty."""
    known = {c["name"].casefold(): c for c in CONFIG["cities"]}
    names = [n.strip() for n in names.split(",") if n.strip()]
    picked = [known.get(n.casefold()) or search(n) for n in names]
    return list({c["name"]: c for c in picked}.values()) or CONFIG["cities"]


def fetch(city):
    """Return {"days": [...], "rain": {model id: [...]}, ...} for one city."""
    reply = get_json(
        "https://api.open-meteo.com/v1/forecast",
        {
            "latitude": city["lat"],
            "longitude": city["lon"],
            "timezone": city["tz"],
            "forecast_days": SHOWN_DAYS + 1,
            "daily": ",".join([v for v, _ in VARS.values()] + list(KEPT.values())),
            "hourly": "precipitation,temperature_2m,wind_gusts_10m,wind_direction_10m,cloud_cover,is_day",
            "models": ",".join(m["id"] for m in MODELS),
        },
    )
    daily, hourly = reply["daily"], reply["hourly"]
    out = {"days": daily["time"], "rain3h": {}, "rain1h": {}, "gust1h": {}}
    for m in MODELS:
        hours = hourly.get(f"precipitation_{m['id']}") or []
        blocks = three_hours(hours)
        if any(b is not None for b in blocks):
            out["rain3h"][m["id"]] = blocks
            # item 0 is the rain from 0h to 1h, see `three_hours`
            out["rain1h"][m["id"]] = [
                None if v is None else max(0, v) for v in hours[1:]
            ]
        gusts = hourly.get(f"wind_gusts_10m_{m['id']}") or []
        if any(v is not None for v in gusts):  # same hours as rain1h
            out["gust1h"][m["id"]] = [
                None if v is None else round(v) for v in gusts[1:]
            ]
    for key, var in {**{k: v for k, (v, _) in VARS.items()}, **KEPT}.items():
        out[key] = {}
        for m in MODELS:
            values = daily.get(f"{var}_{m['id']}")
            if values and any(v is not None for v in values):
                if key == "rain":  # can be -0.1
                    values = [None if v is None else max(0, v) for v in values]
                out[key][m["id"]] = values
    if len(out["rain"]) < 5:
        raise RuntimeError(
            f"{city['name']}: only {len(out['rain'])} models returned data"
        )
    days = range(len(out["days"]))
    for key, var in (("temp1h", "temperature_2m"), ("cloud1h", "cloud_cover")):
        out[key] = {}  # two days: the last data saved can be from yesterday
        for m in MODELS:
            hours = (hourly.get(f"{var}_{m['id']}") or [])[:48]
            if any(v is not None for v in hours):
                out[key][m["id"]] = hours
    out["temp6h"] = [day_averages(hourly, "temperature_2m", day) for day in days]
    out["cloud6h"] = [day_averages(hourly, "cloud_cover", day) for day in days]
    out["gust6h"] = [day_gusts(hourly, day) for day in days]
    out["wind6h"] = [day_directions(hourly, day) for day in days]
    out["night6h"] = [day_nights(hourly, day) for day in days]
    return out


def first_day(now):
    """First day to show, and its first hour. The daily run always shows whole days."""
    if os.environ.get("DAILY") == "true":
        return now.date() + timedelta(now.hour >= 12), 0
    if now.hour >= EVENING:
        return now.date() + timedelta(1), 0
    return now.date(), now.hour


def left_of(data, day, hour):
    """Copy of the data where a day only holds what comes from `hour` on."""
    data = {**copy.deepcopy(data), "from": f"{day}T{hour:02}:00"}
    d = data["days"].index(day)
    first, end = d * 24 + hour, d * 24 + 24

    def hours(key, m, a=first, b=end):
        found = data.get(key, {}).get(m["id"], [])[a:b]
        return [v for v in found if v is not None]

    whole = {i: values[d] for i, values in data["rain"].items()}
    for key, hourly, total in (
        ("rain", "rain1h", sum),
        ("gust", "gust1h", max),
        ("tmin", "temp1h", min),
        ("tmax", "temp1h", max),
        ("cloud", "cloud1h", lambda v: sum(v) / len(v)),
    ):
        for m in MODELS:
            if data.get(hourly) and m["id"] in data[key]:  # else an older file
                found = hours(hourly, m)
                enough = len(found) >= end - first - 1
                data[key][m["id"]][d] = total(found) if enough else None
    for i, values in data.get("snow", {}).items():  # no hourly snow: as much as rain
        rain = data["rain"].get(i, [None] * len(data["days"]))[d]
        if values[d] and whole.get(i) and rain is not None:
            values[d] *= min(1, rain / whole[i])

    for p in range(4):
        a, b = max(first, d * 24 + 6 * p), d * 24 + 6 * p + 6
        for key, hourly, total in (
            ("temp6h", "temp1h", lambda v: sum(v) / len(v)),
            ("cloud6h", "cloud1h", lambda v: sum(v) / len(v)),
            ("gust6h", "gust1h", max),
        ):
            if not (data.get(key) and data[key][d]):
                continue
            found = [
                (total(v), m["weight"][band(d)])
                for m in MODELS
                if m["weight"][band(d)] and a < b and (v := hours(hourly, m, a, b))
            ]
            if a >= b or found:  # None: this part of the day is over
                data[key][d][p] = round(weighted_median(found)) if found else None
    for m in MODELS:
        if rain := data["rain1h"].get(m["id"]):
            rain[d * 24 : first] = [0] * hour
        if gusts := data.get("gust1h", {}).get(m["id"]):
            gusts[d * 24 : first] = [None] * hour
        if blocks := data["rain3h"].get(m["id"]):
            for n in range(8):
                if 3 * n + 3 <= hour:
                    blocks[d * 8 + n] = None
                elif 3 * n < hour:
                    found = hours("rain1h", m, first, d * 24 + 3 * n + 3)
                    blocks[d * 8 + n] = round(sum(found), 1) if found else None
    return data


def day_averages(hourly, variable, day):
    """Average of a variable in each of the PARTS of a day."""
    found = []
    for m in MODELS:
        hours = (hourly.get(f"{variable}_{m['id']}") or [])[day * 24 : day * 24 + 24]
        if len(hours) == 24 and None not in hours and m["weight"][band(day)]:
            found.append((hours, m["weight"][band(day)]))
    parts = range(0, 24, 6)
    return (
        [
            round(weighted_median([(sum(h[p : p + 6]) / 6, w) for h, w in found]), 1)
            for p in parts
        ]
        if found
        else None
    )


def day_gusts(hourly, day):
    """Strongest gust in each of the PARTS of a day. Gusts are stamped at the end of the hour, like rain."""
    parts = []
    for p in range(day * 24 + 1, day * 24 + 25, 6):
        found = []
        for m in MODELS:
            hours = [
                v
                for v in (hourly.get(f"wind_gusts_10m_{m['id']}") or [])[p : p + 6]
                if v is not None
            ]
            if len(hours) >= 5 and m["weight"][band(day)]:
                found.append((max(hours), m["weight"][band(day)]))
        parts.append(round(weighted_median(found)) if found else None)
    return None if None in parts else parts


def day_directions(hourly, day):
    """Where the strongest gust of each of the PARTS comes from, in degrees, or None when models disagree."""
    parts = []
    for p in range(day * 24 + 1, day * 24 + 25, 6):
        x = y = total = 0
        for m in MODELS:
            gusts = hourly.get(f"wind_gusts_10m_{m['id']}") or []
            angles = hourly.get(f"wind_direction_10m_{m['id']}") or []
            hours = [
                h for h in zip(gusts[p : p + 6], angles[p : p + 6]) if None not in h
            ]
            if len(hours) >= 5:
                angle, vote = math.radians(max(hours)[1]), m["weight"][band(day)]
                # sum of arrows: the plain average of 350° and 10° would be 180°
                x, y, total = (
                    x + vote * math.sin(angle),
                    y + vote * math.cos(angle),
                    total + vote,
                )
        agree = total and math.hypot(x, y) / total >= SAME_WAY
        parts.append(round(math.degrees(math.atan2(x, y))) % 360 if agree else None)
    return parts


def day_nights(hourly, day):
    """Which of the PARTS of a day are mostly dark, from the first model that says it."""
    for m in MODELS:
        light = (hourly.get(f"is_day_{m['id']}") or [])[day * 24 : day * 24 + 24]
        if len(light) == 24 and None not in light:
            return [sum(light[p : p + 6]) < 3 for p in range(0, 24, 6)]
    return None


def three_hours(hours):
    """Rain per 3 hours from midnight. An hour of rain is stamped at its end, hence the shift by one."""
    blocks = []
    for i in range(1, len(hours) + 1, 3):
        known = [max(0, v) for v in hours[i : i + 3] if v is not None]
        blocks.append(round(sum(known), 1) if len(known) >= 2 else None)
    return blocks


def band(day):
    """Index of the model weight that applies to a day (0 = today)."""
    return 0 if day <= 1 else 1 if day <= 4 else 2


def level(peak):
    return "heavy" if peak >= HEAVY else "moderate" if peak >= MODERATE else "light"


def votes(data, key, day):
    """[(value, weight, model)] for one variable and day (0 = today)."""
    found = []
    for m in MODELS:
        values = data[key].get(m["id"])
        if values and values[day] is not None and m["weight"][band(day)] > 0:
            found.append((values[day], m["weight"][band(day)], m))
    return found


def weighted_median(pairs, share=0.5):
    """Value that `share` of the votes do not exceed: the median by default."""
    pairs = sorted((v, w) for v, w, *_ in pairs)
    needed, total = sum(w for _, w in pairs) * share, 0
    for value, weight in pairs:
        total += weight
        if total >= needed:
            return value
    return None


def wet_share(found):
    total = sum(w for _, w, _ in found)
    return sum(w for v, w, _ in found if v >= WET_MM) / total if total else 0


def night_votes(data, day):
    """Like `votes`, for rain from 18:00 on `day` to 06:00 the next morning."""
    found = []
    for _, weight, m in votes(data, "rain", day + 1):
        blocks = data["rain3h"].get(m["id"], [])[day * 8 + 6 : day * 8 + 10]
        if len(blocks) == 4 and None not in blocks:
            found.append((sum(blocks), weight, m))
    return found


def midnight_rain(data, days):
    """Nights where rain is likely, but looks unsure on each day because midnight cuts it in two."""
    out = []
    for d in days[:-1]:
        by_day = [wet_share(votes(data, "rain", n)) for n in (d, d + 1)]
        night = wet_share(night_votes(data, d))
        if (
            night >= 0.6
            and night >= max(by_day) + 0.1
            and any(0.3 <= s <= 0.7 for s in by_day)
        ):
            out.append(d)
    return out


def rain_detail(data, day):
    """Amount, wettest hour and PARTS of the rain, from the models that see some."""
    amounts, peaks, wet_parts, total = [], [], [0] * len(PARTS), 0
    for mm, weight, m in votes(data, "rain", day):
        if mm < WET_MM:
            continue
        amounts.append((mm, weight))
        hours = data["rain1h"].get(m["id"], [])[day * 24 : day * 24 + 24]
        if sum(h is not None for h in hours) < 23:  # the last hour is never known
            continue
        hours = [h or 0 for h in hours]
        peaks.append((max(hours), weight))
        total += weight
        for p in range(len(PARTS)):
            if sum(hours[p * 6 : p * 6 + 6]) >= PART_WET_MM:
                wet_parts[p] += weight
    if not amounts:
        return None
    when = [
        name for name, weight in zip(PARTS, wet_parts) if total and weight >= total / 2
    ]
    return {
        "mm": weighted_median(amounts),
        "peak": weighted_median(peaks),
        "when": when,
    }


def rain_text(data, day, s):
    """Rain in words, such as "maybe light rain in the morning (2 mm)"."""
    if s["wet"] < 0.3:
        return "dry"
    r = rain_detail(data, day)
    if s["tmax"] <= 1:  # same guess as `icon`
        kind = "snow"
    elif r["peak"] is None:
        kind = "rain"
    else:
        kind = f"{level(r['peak'])} rain"
    if not r["when"]:
        when = " at some point"
    elif len(r["when"]) == len(PARTS):
        when = " all day"
    else:
        when = (
            " in the "
            + ", ".join(r["when"][:-1])
            + (" and " if r["when"][1:] else "")
            + r["when"][-1]
        )
        when = when.replace(
            ", ", " and "
        )  # a comma would end the rain part when the issue is read back
    return f"{'maybe ' if s['unsure'] else ''}{kind}{when} ({r['mm']:.0f} mm)"


def summary(data, day):
    s = {key: weighted_median(votes(data, key, day)) for key in VARS}
    s["wet"] = wet_share(votes(data, "rain", day))
    s["unsure"] = 0.3 <= s["wet"] <= 0.7
    return s


def icon(s):
    if s["rain"] >= WET_MM:
        # ponytail: snow guessed from max temperature, use `snowfall_sum` if it misleads
        return "❄️" if s["tmax"] <= 1 else "🌧️" if s["rain"] >= 5 else "🌦️"
    cloud = s["cloud"] if s["cloud"] is not None else 50
    return "☀️" if cloud < 35 else "⛅" if cloud < 75 else "☁️"


def label(day):
    return f"{date.fromisoformat(day):%a} {date.fromisoformat(day).day}"


def title(first, last):
    """Such as `Mon 28 December to Sun 3 January`."""
    a, b = date.fromisoformat(first), date.fromisoformat(last)
    return f"{label(first)}{'' if a.month == b.month else f' {a:%B}'} to {label(last)} {b:%B}"


def message(data, days):
    lines = [f"*{title(data['days'][days[0]], data['days'][days[-1]])}*", ""]
    for d in days:
        s = summary(data, d)
        gust = "" if s["gust"] is None else f", gusts {s['gust']:.0f} km/h"
        lines.append(
            f"{label(data['days'][d])}: {icon(s)} {round(s['tmin'])}/{round(s['tmax'])}°C, "
            f"{rain_text(data, d, s)}{gust}{' ❓' if s['unsure'] else ''}"
        )
    if "from" in data:
        day, hour = data["from"].split("T")
        lines += ["", f"{label(day)}: from {hour}."]
    for d in midnight_rain(data, days):
        lines += [
            "",
            f"🌙 Night of {label(data['days'][d])} to {label(data['days'][d + 1])}: rain likely, exact hours still unsure",
        ]
    lines += [
        "",
        "❓ = models disagree on rain",
        "Personal forecast, not an official warning. Data: Open-Meteo.com",
    ]
    return "\n".join(lines)


def dangers(data, days):
    """Hazards that reach a limit of config.toml: {day: {hazard: {"level", "value", "low", "high", "most", "model"}}}."""
    hours = {
        m: [
            max((h for h in hours[d * 24 : d * 24 + 24] if h is not None), default=None)
            for d in range(len(data["days"]))
        ]
        for m, hours in data["rain1h"].items()
    }
    data = {"snow": {}, **data, "hour": hours}
    out = {}
    for d in days:
        for key, limits in CONFIG["alerts"].items():
            side = -1 if key == "tmin" else 1  # cold is dangerous downwards
            found = votes(data, key, d)
            if len(found) < 3:
                continue
            value = weighted_median(found)
            extreme = sum(w for v, w, _ in found if v * side >= limits[1] * side)
            share = extreme / sum(w for _, w, _ in found)
            if value * side >= limits[1] * side:
                level = 2
            elif value * side >= limits[0] * side or share >= 0.3:
                level = 1
            else:
                continue
            most, _, model = max(found, key=lambda v: v[0] * side)
            out.setdefault(d, {})[key] = {
                "level": level,
                "value": value,
                "low": weighted_median(found, 0.15),
                "high": weighted_median(found, 0.85),
                "most": most,
                "model": model["name"],
            }
    return out


def doubts(data, days):
    """Questions left open by the models: {day: [(importance, sentence)]}."""
    found = {d: [] for d in days}
    nights = midnight_rain(data, days)
    dangerous = dangers(data, days)
    for d in days:
        for key, x in dangerous.get(d, {}).items():
            _, _, words, unit = HAZARDS[key]
            found[d].append((
                10 * x["level"],  # before any doubt
                f"⚠️ {HAZARDS[key][x['level'] - 1]}. {words} {x['value']:.0f}{unit}, "
                f"most votes say {x['low']:.0f} to {x['high']:.0f}.",
            ))
        rain, s = votes(data, "rain", d), summary(data, d)
        fine = wet_share([v for v in rain if v[2]["fine"]])
        coarse = wet_share([v for v in rain if not v[2]["fine"]])
        if d <= 1 and any(v[2]["fine"] for v in rain) and abs(fine - coarse) >= 0.5:
            wet, dry = ("fine", "coarse") if fine > coarse else ("coarse", "fine")
            found[d].append((
                3,
                f"rain or dry? The {wet} models see rain, the {dry} ones do not. "
                "This close, lean towards the fine ones (AROME, ICON-D2, UKV).",
            ))
        elif d in nights:
            after = label(data["days"][d + 1])
            found[d].append((
                2,
                f"rain is likely overnight into {after}, at an unsure hour.",
            ))
        elif s["unsure"] and d - 1 not in nights:
            mm = rain_detail(data, d)["mm"]
            found[d].append((
                2 if mm >= 5 else 1,
                f"rain or dry? {s['wet']:.0%} of votes see rain, about {mm:.0f} mm.",
            ))
        for key, points, wide, question, unit in (
            ("gust", 2, 20, "how windy?", " km/h"),
            ("tmax", 1, 4, "how warm?", "°C"),
        ):
            # middle 70% of votes: one model far from the others does not count
            low, high = (weighted_median(votes(data, key, d), p) for p in (0.15, 0.85))
            if low is None or high - low < wide or (key == "gust" and high < 50):
                continue
            if key in dangerous.get(d, {}):  # already said
                continue
            found[d].append((
                points,
                f"{question} Most votes say {low:.0f} to {high:.0f}{unit}, the draft {s[key]:.0f}.",
            ))
    return {d: items for d, items in found.items() if items}


def checks(data, days):
    """The most important unsure days, one line each."""
    found = doubts(data, days)
    ranked = sorted(found, key=lambda d: (-sum(n for n, _ in found[d]), d))
    lines = []
    for n, d in enumerate(ranked[:SHOWN_CHECKS], 1):
        text = " ".join(t[0].upper() + t[1:] for _, t in found[d])
        lines.append(f"{n}. **{label(data['days'][d])}**: {text}")
    if rest := sorted(ranked[SHOWN_CHECKS:]):
        names = ", ".join(label(data["days"][d]) for d in rest)
        lines.append(f"\nLess important, also unsure: {names}.")
    return "\n".join(lines) or "Nothing unusual: the models broadly agree."


def table(data, key, days):
    rows = [
        f"**{VARS[key][1]}**",
        "",
        "| Model | " + " | ".join(label(data["days"][d]) for d in days) + " |",
    ]
    rows.append("|---|" + "---:|" * len(days))

    def cell(v, bold=False):
        if v is None:
            return ""
        text = f"{v:.1f}" if key == "rain" else str(round(v))
        return f"**{text}**" if bold or (key == "rain" and v >= WET_MM) else text

    rows.append(
        "| **Draft** | "
        + " | ".join(cell(summary(data, d)[key], True) for d in days)
        + " |"
    )
    for m in MODELS:
        values = data[key].get(m["id"])
        if values and any(values[d] is not None for d in days):
            rows.append(
                f"| {m['name']} | " + " | ".join(cell(values[d]) for d in days) + " |"
            )
    return "\n".join(rows)


def chart_name(stamp, city, kind):
    return f"{stamp}-{city['name'].replace(' ', '-')}-{kind}.png"


def image(alt, stamp, city, kind):
    return f"![{city['name']}: {alt}](../blob/main/data/charts/{urllib.parse.quote(chart_name(stamp, city, kind))}?raw=true)"


def shown_days(data, start):
    """Indexes of the days to show from `start`. Around midnight, a city in another time zone can be a day behind."""
    first = (start - date.fromisoformat(data["days"][0])).days
    # saved data ends a day earlier: start sooner to keep 7 days
    first = min(max(first, 0), len(data["days"]) - SHOWN_DAYS)
    return range(first, first + SHOWN_DAYS)


def build_issue(forecasts, stamp=None):
    """`forecasts`: [(city, data, days)]. `stamp`: start of the chart file names, or None for no charts."""
    names = [city["name"] for city, *_ in forecasts]
    names = " and ".join(filter(None, [", ".join(names[:-1]), names[-1]]))
    parts = [
        f"7-day forecast for **{names}**, drafted from {len(MODELS)} weather models. "
        "This draft is corrected by hand. Once the issue is closed, the final forecast is in the last comment, as one image per city."
    ]
    for city, data, days in forecasts:
        parts.append(
            f"## {city['name']}\n\n{links(city)}\n\n```text\n{message(data, days)}\n```"
        )
        if "found" in city:
            parts.append(
                f"Place found: **{city['found']}**. If it is the wrong one, add the right one to `config.toml` with its coordinates."
            )
        parts.append(f"**Look at these first**\n\n{checks(data, days)}")
        if stamp:
            for kind, alt in (
                ("rain", "rain timing in each model"),
                ("spread", "every model, each day"),
            ):
                parts.append(image(alt, stamp, city, kind))
        tables = "\n\n".join(table(data, key, days) for key in VARS)
        parts.append(
            f"<details><summary>Exact numbers for {city['name']}</summary>\n\n"
            f"{tables}\n\n</details>"
        )
    guide = [
        "| Model | Votes: days 0-1 / 2-4 / 5+ | Strengths and limits | Basis |",
        "|---|---|---|---|",
    ]
    guide += [
        f"| {m['name']} | {' / '.join(f'{w:g}' for w in m['weight'])} | {m['note']} | {m['basis']} |"
        for m in MODELS
    ]
    parts.append(EDITING)
    parts.append(
        "<details><summary>Model guide</summary>\n\n"
        + "\n".join(guide)
        + "\n\n</details>"
    )
    return "\n\n".join(parts)


def draft(charts=False):
    now = datetime.now(ZoneInfo("Europe/Paris"))
    cities = pick_cities(os.environ.get("CITIES", ""))
    run, old, failed = None, {}, []
    if os.environ.get("SAVED") == "true":
        run, old = saved([c["name"] for c in cities], now.date())
    run = run or f"{now.astimezone(UTC):%Y-%m-%dT%H%MZ}"
    forecasts, starts = [], {}
    for city in cities:
        try:
            data = old.get(city["name"]) or {
                "fetched": now.isoformat(timespec="minutes"),
                **fetch(city),
            }
        except Exception as error:  # the other cities are still useful
            print(f"::error::{city['name']}: {error!r}")
            failed.append(city["name"])
            continue
        start, hour = first_day(now.astimezone(ZoneInfo(city["tz"])))
        days = shown_days(data, start)
        data.pop("from", None)
        shown = data
        if hour and str(start) in data["days"]:
            shown = left_of(data, str(start), hour)
            starts[city["name"]] = shown["from"]  # the file keeps the whole day
        data["draft"] = message(shown, days)  # to compare with the corrected text
        forecasts.append((city, shown, days))
        save("raw", run, {city["name"]: data})
    if not forecasts:
        raise SystemExit("No city could be fetched.")
    stamp = None
    if charts:
        try:
            from charts import draw

            name = f"{now:%Y-%m-%d-%H%M}"
            draw(forecasts, name)
            stamp = name
        except Exception as error:  # the draft is still useful
            print(f"::warning::No charts: {error!r}")
    # ponytail: an issue holds 65,536 characters, about 7 cities. Beyond, open one per city
    body = build_issue(forecasts, stamp) + "\n\n" + RUN.format(run)
    if starts:
        body += "\n" + START.format(json.dumps(starts, ensure_ascii=False))
    if old:
        fetched = datetime.fromisoformat(forecasts[0][1]["fetched"])
        body = f"Made from the data saved on **{fetched:%a %d %b at %H:%M}**.\n\n{body}"
    if failed:
        body = f"⚠️ No data for **{', '.join(failed)}** this time.\n\n{body}"
    (ROOT / "draft.md").write_text(body, encoding="utf-8")
    if failed:
        raise SystemExit(f"No data for {', '.join(failed)}")  # GitHub reports the run


def falling(text):
    """Set of words for what falls from the sky in a text, except after "no" or "without"."""
    text = re.sub(r"\b(no|without)( more)? \w+", "", text.lower())
    return set(re.findall(r"\b(rain|shower|snow|hail|thunder|sleet|drizzl)", text))


def parse_rain(rest):
    """Rain in the end of a line, read from the parts between commas that mention something `falling`."""
    text = " ".join(p for p in rest.lower().split(",") if falling(p))
    mm = re.search(r"(\d+(?:\.\d+)?) mm", text)
    level = re.search(r"light|moderate|heavy", text)
    return {
        "rain": float(mm[1])
        if mm
        else 0.0
        if not text and "dry" in rest.lower()
        else None,
        "level": level[0] if level else None,
        "when": [p for p in PARTS if p in text or "all day" in text],
        "maybe": "maybe" in text,
    }


def parse_final(body, start):
    """Text and numbers of each city in an issue. `start`, its date, turns `Mon 28` into a full date."""
    dates = {
        (start + timedelta(n)).day: (start + timedelta(n)).isoformat()
        for n in range(SHOWN_DAYS + 1)
    }
    cities = {}
    for name, text in re.findall(
        r"^## (.+?)\s*\n+(?:🔎[^\n]*\n+)?```text\n(.*?)\n```",
        body.replace("\r\n", "\n"),
        re.M | re.S,
    ):
        days = {}
        for number, tmin, tmax, rest in LINE.findall(text):
            if int(number) in dates:
                gust = re.search(r"gusts (\d+)", rest)
                days[dates[int(number)]] = {
                    "tmin": int(tmin),
                    "tmax": int(tmax),
                    "gust": int(gust[1]) if gust else None,
                    **parse_rain(rest),
                }
        cities[name] = {"text": text, "days": days}
    return cities


def final(body_file, day):
    body = Path(body_file).read_text(encoding="utf-8")
    cities = parse_final(body, date.fromisoformat(day))
    if not cities:
        raise SystemExit("No forecast text block found: nothing saved.")
    run = re.search(RUN.format(r"([\w-]+)"), body)
    path = ROOT / "data" / "raw" / f"{run[1]}.json" if run else None
    if path and path.exists():
        run, used = run[1], json.loads(path.read_text(encoding="utf-8"))["cities"]
    else:  # issue opened before runs were named
        run, used = saved(list(cities), date.fromisoformat(day))
    starts = re.search(START.format("({.*})"), body)
    starts = json.loads(starts[1]) if starts else {}
    for name, c in cities.items():
        c.update(run=run, draft=used.get(name, {}).get("draft"))
        if name in starts:
            c["from"] = starts[name]  # the numbers of that day start at this hour
    save("final", day, cities)
    stamp = f"{datetime.now(ZoneInfo('Europe/Paris')):%Y-%m-%d-%H%M}"
    (ROOT / "data" / "charts").mkdir(parents=True, exist_ok=True)
    for name, c in cities.items():
        print(f"## {name}\n")
        if len(c["days"]) < SHOWN_DAYS:
            print(f"⚠️ Only {len(c['days'])} of {SHOWN_DAYS} days could be read.\n")
        try:
            from cards import draw

            data = used.get(name, {})
            if data and name in starts:
                day, hour = starts[name].split("T")
                data = left_of(data, day, int(hour[:2]))
            numbers = [str(date.fromisoformat(d).day) for d in data.get("days", [])]
            models = {n: {} for n in numbers}
            for key in ("temp6h", "cloud6h", "gust6h", "wind6h", "night6h"):
                for n, parts in zip(numbers, data.get(key, [])):
                    models[n][key] = parts
            if data and name in starts:
                models[str(date.fromisoformat(day).day)]["over"] = int(hour[:2]) // 6
            draw(
                name,
                c["text"],
                models,
                ROOT / "data" / "charts" / chart_name(stamp, {"name": name}, "card"),
            )
            print(image("forecast", stamp, {"name": name}, "card") + "\n")
        except Exception as error:  # the text is saved anyway
            print(f"No image: {error!r}\n")


def saved(names, day):
    """Name and cities of the last run of that day or the day before that has all these cities."""
    for path in sorted((ROOT / "data" / "raw").glob("*.json"), reverse=True):
        # until 29 December 2026, one file per day: `2026-12-29.json`
        if day - timedelta(days=1) <= date.fromisoformat(path.stem[:10]) <= day:
            cities = json.loads(path.read_text(encoding="utf-8"))["cities"]
            if all(name in cities for name in names):
                return path.stem, cities
    return None, {}


def save(kind, name, cities):
    """Add cities to a file."""
    path = ROOT / "data" / kind / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        json.loads(path.read_text(encoding="utf-8"))
        if path.exists()
        else {"cities": {}}
    )
    content["cities"].update(cities)
    path.write_text(
        json.dumps(content, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )


if __name__ == "__main__":
    if sys.argv[1:] in (["draft"], ["draft", "charts"]):
        draft(charts="charts" in sys.argv)
    elif len(sys.argv) == 4 and sys.argv[1] == "final":
        final(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(__doc__)
