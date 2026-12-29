"""Multi-model weather draft. Standard library only, except for the charts.

python forecast.py draft          fetch models, save data/raw/<date>.json, write draft.md
python forecast.py draft charts   same, plus charts in data/charts (needs matplotlib)
CITIES="Lyon, Nice" python forecast.py draft   only these cities, from config.toml or anywhere else
python forecast.py final BODY.md DATE   save the edited issue text to data/final/<date>.json, draw one image per city
"""

import json
import math
import os
import re
import sys
import time
import tomllib
import unicodedata
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).parent
CONFIG = tomllib.loads((ROOT / "config.toml").read_text(encoding="utf-8"))
MODELS = CONFIG["models"]
SHOWN_DAYS = 7
SHOWN_CHECKS = 3
WET_MM = 1.0
BLOCK_WET_MM = 0.3  # rain in 3 hours that counts as "raining" in the timing table
PART_WET_MM = 0.5  # rain in 6 hours that counts as "raining" in the message
MODERATE, HEAVY = (
    1,
    4,
)  # mm in the wettest hour. Agencies disagree on the limits: tune them
SAME_WAY = 0.7  # 1 is all models agreeing on wind direction, 0 is every direction
PARTS = (
    "early hours",
    "morning",
    "afternoon",
    "evening",
)  # 6 hours each, from midnight
VARS = {  # name: (Open-Meteo variable, table title)
    "rain": ("precipitation_sum", "Rain (mm)"),
    "gust": ("wind_gusts_10m_max", "Max gust (km/h)"),
    "tmax": ("temperature_2m_max", "Max temperature (°C)"),
    "tmin": ("temperature_2m_min", "Min temperature (°C)"),
    "cloud": ("cloud_cover_mean", "Cloud cover (%)"),
}
EDITING = """<details><summary>How to correct this draft</summary>

1. Edit the text blocks: `...`, then Edit. Keep the shape of each line, with commas between the parts: `Mon 28: 🌦️ 4/9°C, light rain in the morning (2 mm), gusts 40 km/h`
2. Words with a meaning: dry, maybe, light, moderate, heavy, early hours, morning, afternoon, evening, all day. Other sentences, on a day or on their own line, are shown as written.
3. Close the issue: a comment shows one image per city. To change an image, reopen, edit and close again.

[Full guide](../blob/main/docs/usage.md)

</details>"""
LINE = re.compile(r"^\w{3} (\d{1,2}): .*?(-?\d+)/(-?\d+)°C(.*)$", re.M)


def get_json(url, query):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(
                f"{url}?{urllib.parse.urlencode(query)}", timeout=60
            ) as r:
                return json.load(r)
        except OSError:  # includes HTTP errors and timeouts
            if attempt == 2:
                raise
            time.sleep(20)


def search(name):
    """Look up a city that is not in config.toml. Open-Meteo puts the best known match first."""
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
    return {
        "name": place["name"],
        "lat": place["latitude"],
        "lon": place["longitude"],
        "tz": place["timezone"],
        "meteoblue": f"https://www.meteoblue.com/en/weather/forecast/multimodel/{link}",
        "found": ", ".join(
            place[k] for k in ("name", "admin1", "country") if place.get(k)
        ),
    }


def pick_cities(names):
    """Cities for a comma-separated list. An empty list means all of config.toml."""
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
            "daily": ",".join(v for v, _ in VARS.values()),
            "hourly": "precipitation,temperature_2m,wind_gusts_10m,wind_direction_10m,cloud_cover,is_day",
            "models": ",".join(m["id"] for m in MODELS),
        },
    )
    daily, hourly = reply["daily"], reply["hourly"]
    out = {"days": daily["time"], "rain3h": {}, "rain1h": {}}
    for m in MODELS:
        hours = hourly.get(f"precipitation_{m['id']}") or []
        blocks = three_hours(hours)
        if any(b is not None for b in blocks):
            out["rain3h"][m["id"]] = blocks
            # same shift as `three_hours`: item 0 is the rain from 00:00 to 01:00
            out["rain1h"][m["id"]] = [
                None if v is None else max(0, v) for v in hours[1:]
            ]
    for key, (var, _) in VARS.items():
        out[key] = {}
        for m in MODELS:
            values = daily.get(f"{var}_{m['id']}")
            if values and any(v is not None for v in values):
                if key == "rain":  # some models return -0.1
                    values = [None if v is None else max(0, v) for v in values]
                out[key][m["id"]] = values
    if len(out["rain"]) < 5:
        raise RuntimeError(
            f"{city['name']}: only {len(out['rain'])} models returned data"
        )
    days = range(len(out["days"]))
    out["temp6h"] = [day_averages(hourly, "temperature_2m", day) for day in days]
    out["cloud6h"] = [day_averages(hourly, "cloud_cover", day) for day in days]
    out["gust6h"] = [day_gusts(hourly, day) for day in days]
    out["wind6h"] = [day_directions(hourly, day) for day in days]
    out["night6h"] = [day_nights(hourly, day) for day in days]
    return out


def day_averages(hourly, variable, day):
    """Average temperature or cloud cover in each of the PARTS of a day: weighted median of the models."""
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
    """Strongest gust in each of the PARTS of a day: weighted median of the models."""
    parts = []
    for p in range(
        day * 24 + 1, day * 24 + 25, 6
    ):  # an hour of gusts is stamped at its end, like rain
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
    """Where the strongest gust of each of the PARTS comes from, in degrees. None when the models disagree."""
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
                # adding arrows, since the plain average of 350° and 10° would be 180°
                x, y, total = (
                    x + vote * math.sin(angle),
                    y + vote * math.cos(angle),
                    total + vote,
                )
        agree = total and math.hypot(x, y) / total >= SAME_WAY
        parts.append(round(math.degrees(math.atan2(x, y))) % 360 if agree else None)
    return parts


def day_nights(hourly, day):
    """Which of the PARTS of a day are mostly dark. The sun is the same for every model: the first one that knows is enough."""
    for m in MODELS:
        light = (hourly.get(f"is_day_{m['id']}") or [])[day * 24 : day * 24 + 24]
        if len(light) == 24 and None not in light:
            return [sum(light[p : p + 6]) < 3 for p in range(0, 24, 6)]
    return None


def three_hours(hours):
    """Rain per 3 hours from midnight. Open-Meteo stamps an hour of rain at its end, hence the shift by one."""
    blocks = []
    for i in range(1, len(hours) + 1, 3):
        known = [max(0, v) for v in hours[i : i + 3] if v is not None]
        blocks.append(round(sum(known), 1) if len(known) >= 2 else None)
    return blocks


def band(day):
    """Which of the three weights of a model applies, for a day index (0 = today)."""
    return 0 if day <= 1 else 1 if day <= 4 else 2


def level(peak):
    return "heavy" if peak >= HEAVY else "moderate" if peak >= MODERATE else "light"


def votes(data, key, day):
    """List of (value, weight, model) for one variable and day index (0 = today)."""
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
    """Nights where rain looks unsure on each day only because midnight cuts it in two: [(day, share of votes)]."""
    out = []
    for d in days[:-1]:
        by_day = [wet_share(votes(data, "rain", n)) for n in (d, d + 1)]
        night = wet_share(night_votes(data, d))
        if (
            night >= 0.6
            and night >= max(by_day) + 0.1
            and any(0.3 <= s <= 0.7 for s in by_day)
        ):
            out.append((d, night))
    return out


def rain_detail(data, day):
    """What the models that see rain say about it: {"mm", "peak" (wettest hour), "when" (list of PARTS)}, or None."""
    amounts, peaks, wet_parts, total = [], [], [0] * len(PARTS), 0
    for mm, weight, m in votes(data, "rain", day):
        if mm < WET_MM:
            continue
        amounts.append((mm, weight))
        hours = data["rain1h"].get(m["id"], [])[day * 24 : day * 24 + 24]
        if (
            sum(h is not None for h in hours) < 23
        ):  # the very last hour of the forecast is never known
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
    """Rain in words: "dry", "light rain in the morning (2 mm)", "maybe heavy rain at some point (9 mm)"."""
    if s["wet"] < 0.3:
        return "dry"
    r = rain_detail(data, day)
    if (
        s["tmax"] <= 1
    ):  # same guess as `icon`; mm per hour of water says little about snow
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
    """`Wed 23 to Tue 29 December`, or `Mon 28 December to Sun 3 January`."""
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
    for d, _ in midnight_rain(data, days):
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


def doubts(data, days):
    """What to decide on each unsure day: {day: [(importance, sentence)]}."""
    found = {d: [] for d in days}
    nights = {d for d, _ in midnight_rain(data, days)}
    for d in days:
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
            # the middle 70% of votes, so that one model far from the others does not count
            low, high = (weighted_median(votes(data, key, d), p) for p in (0.15, 0.85))
            if low is None or high - low < wide or (key == "gust" and high < 50):
                continue
            found[d].append((
                points,
                f"{question} Most votes say {low:.0f} to {high:.0f}{unit}, the draft {s[key]:.0f}.",
            ))
    return {d: items for d, items in found.items() if items}


def checks(data, days):
    """The SHOWN_CHECKS most important unsure days, one line each. The nearest wins a tie."""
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


def timing_table(data, days):
    """When each model has rain, one row per model."""
    rows = [
        "**Rain timing** (local time, 3-hour steps)",
        "",
        "| Model | Rain periods |",
        "|---|---|",
    ]

    def moment(block):
        day, hour = divmod(block * 3, 24)
        if day == len(data["days"]):
            return "end"
        return f"{label(data['days'][day])} {hour:02}:00"

    for m in MODELS:
        blocks = data["rain3h"].get(m["id"])
        if not blocks or all(b is None for b in blocks[days[0] * 8 :]):
            continue
        periods, start = [], None
        for i in range(days[0] * 8, len(blocks) + 1):
            wet = (
                i < len(blocks) and blocks[i] is not None and blocks[i] >= BLOCK_WET_MM
            )
            if wet and start is None:
                start = i
            elif not wet and start is not None:
                peak = max(h or 0 for h in data["rain1h"][m["id"]][start * 3 : i * 3])
                periods.append(
                    f"{moment(start)} to {moment(i)} ({sum(blocks[start:i]):.1f} mm, max {peak:.1f} mm/h)"
                )
                start = None
        reach = max(i for i, b in enumerate(blocks) if b is not None) + 1
        if reach <= days[-1] * 8:  # say so, or a short model looks like a dry forecast
            periods.append(
                f"{'then ' if periods else 'dry, '}no data after {moment(reach)}"
            )
        rows.append(f"| {m['name']} | {'<br>'.join(periods) or 'dry'} |")
    return "\n".join(rows)


def chart_name(stamp, city, kind):
    return f"{stamp}-{city['name'].replace(' ', '-')}-{kind}.png"


def image(alt, stamp, city, kind):
    return f"![{city['name']}: {alt}](../blob/main/data/charts/{urllib.parse.quote(chart_name(stamp, city, kind))}?raw=true)"


def build_issue(forecasts, days, stamp=None):
    """`stamp`: start of the chart file names, or None for no charts."""
    names = [city["name"] for city, _ in forecasts]
    names = " and ".join(filter(None, [", ".join(names[:-1]), names[-1]]))
    parts = [
        f"7-day forecast for **{names}**, drafted from {len(MODELS)} weather models. "
        "This draft is corrected by hand. Once the issue is closed, the final forecast is in the last comment, as one image per city."
    ]
    for city, data in forecasts:
        parts.append(f"## {city['name']}\n\n```text\n{message(data, days)}\n```")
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
        tables = "\n\n".join([
            *([] if stamp else [timing_table(data, days)]),
            *(table(data, key, days) for key in VARS),
        ])
        parts.append(
            f"<details><summary>Exact numbers for {city['name']}</summary>\n\n"
            f"[Compare on meteoblue]({city['meteoblue']})\n\n{tables}\n\n</details>"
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
    first = 0 if now.hour < 12 else 1  # after noon, today is mostly over
    cities = pick_cities(os.environ.get("CITIES", ""))
    old = {}
    if os.environ.get("SAVED") == "true":
        old = saved([c["name"] for c in cities], now.date())
    if old:
        forecasts = [(city, old[city["name"]]) for city in cities]
        start = date.fromisoformat(forecasts[0][1]["days"][0])
        # yesterday's data ends a day earlier: start today, even after noon, to keep 7 days
        first = min(first + (now.date() - start).days, 1)
    else:
        forecasts = [(city, fetch(city)) for city in cities]
        save(
            "raw",
            now.date().isoformat(),
            {
                c["name"]: {"fetched": now.isoformat(timespec="minutes"), **d}
                for c, d in forecasts
            },
        )
    days, stamp = range(first, first + SHOWN_DAYS), None
    if charts:
        try:
            from charts import draw

            draw(forecasts, days, f"{now:%Y-%m-%d-%H%M}")
            stamp = f"{now:%Y-%m-%d-%H%M}"  # time in the name, or a second run the same day shows the old image
        except Exception as error:  # a draft without charts is still useful
            print(f"::warning::No charts: {error!r}")
    # ponytail: one issue body holds 65,536 characters, about 7 cities; split per city after that
    body = build_issue(forecasts, days, stamp)
    if old:
        fetched = datetime.fromisoformat(forecasts[0][1]["fetched"])
        body = f"Made from the data saved on **{fetched:%a %d %b at %H:%M}**.\n\n{body}"
    (ROOT / "draft.md").write_text(body, encoding="utf-8")


def falling(text):
    """What falls from the sky according to a text, as a set of words. "No rain" does not count."""
    text = re.sub(r"\b(no|without)( more)? \w+", "", text.lower())
    return set(re.findall(r"\b(rain|shower|snow|hail|thunder|sleet|drizzl)", text))


def parse_rain(rest):
    """Rain from the end of an edited line. Only parts between commas that mention something `falling` count."""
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
    """Read the edited text blocks. `start` is the issue date, used to turn `Mon 28` into a full date."""
    dates = {
        (start + timedelta(n)).day: (start + timedelta(n)).isoformat()
        for n in range(SHOWN_DAYS + 1)
    }
    cities = {}
    for name, text in re.findall(
        r"^## (.+?)\s*\n+```text\n(.*?)\n```", body.replace("\r\n", "\n"), re.M | re.S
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
    cities = parse_final(
        Path(body_file).read_text(encoding="utf-8"), date.fromisoformat(day)
    )
    if not cities:
        raise SystemExit("No forecast text block found: nothing saved.")
    save("final", day, cities)
    stamp = f"{datetime.now(ZoneInfo('Europe/Paris')):%Y-%m-%d-%H%M}"
    (ROOT / "data" / "charts").mkdir(parents=True, exist_ok=True)
    for name, c in cities.items():
        print(f"## {name}\n")
        if len(c["days"]) < SHOWN_DAYS:
            print(f"⚠️ Only {len(c['days'])} of {SHOWN_DAYS} days could be read.\n")
        try:
            from cards import draw

            data = saved([name], date.fromisoformat(day)).get(name, {})
            numbers = [str(date.fromisoformat(d).day) for d in data.get("days", [])]
            models = {n: {} for n in numbers}
            for key in ("temp6h", "cloud6h", "gust6h", "wind6h", "night6h"):
                for n, parts in zip(numbers, data.get(key, [])):
                    models[n][key] = parts
            draw(
                name,
                c["text"],
                models,
                ROOT / "data" / "charts" / chart_name(stamp, {"name": name}, "card"),
            )
            print(image("forecast", stamp, {"name": name}, "card") + "\n")
        except Exception as error:  # the text is saved and can still be pasted
            print(f"No image: {error!r}\n")


def saved(names, day):
    """Model data saved that day, or else the day before. Empty if one of the cities is missing."""
    for d in (day, day - timedelta(days=1)):
        path = ROOT / "data" / "raw" / f"{d}.json"
        if path.exists():
            cities = json.loads(path.read_text(encoding="utf-8"))["cities"]
            if all(name in cities for name in names):
                return cities
    return {}


def save(kind, day, cities):
    """Cities saved earlier that day and not in this run are kept."""
    path = ROOT / "data" / kind / f"{day}.json"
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
