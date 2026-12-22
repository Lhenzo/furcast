"""Multi-model weather draft. Standard library only.

python forecast.py draft          fetch models, save data/raw/<date>.json, write draft.md
python forecast.py final BODY.md DATE   save the edited issue text to data/final/<date>.json
"""

import json
import re
import sys
import time
import tomllib
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).parent
CONFIG = tomllib.loads((ROOT / "config.toml").read_text(encoding="utf-8"))
MODELS = CONFIG["models"]
SHOWN_DAYS = 7
WET_MM = 1.0
BLOCK_WET_MM = 0.3  # rain in 3 hours that counts as "raining" in the timing table
VARS = {  # name: (Open-Meteo variable, table title)
    "rain": ("precipitation_sum", "Rain (mm)"),
    "gust": ("wind_gusts_10m_max", "Max gust (km/h)"),
    "tmax": ("temperature_2m_max", "Max temperature (°C)"),
    "tmin": ("temperature_2m_min", "Min temperature (°C)"),
    "cloud": ("cloud_cover_mean", "Cloud cover (%)"),
}
LINE = re.compile(
    r"^\w{3} (\d{1,2}): .*?(-?\d+)/(-?\d+)°C, rain (\d+(?:\.\d+)?) mm(?:, gusts (\d+) km/h)?", re.M
)


def fetch(city):
    """Return {"days": [...], "rain": {model id: [...]}, ...} for one city."""
    query = urllib.parse.urlencode(
        {
            "latitude": city["lat"],
            "longitude": city["lon"],
            "timezone": city["tz"],
            "forecast_days": SHOWN_DAYS + 1,
            "daily": ",".join(v for v, _ in VARS.values()),
            "hourly": "precipitation",
            "models": ",".join(m["id"] for m in MODELS),
        }
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(f"https://api.open-meteo.com/v1/forecast?{query}", timeout=60) as r:
                reply = json.load(r)
            break
        except OSError:  # includes HTTP errors and timeouts
            if attempt == 2:
                raise
            time.sleep(20)
    daily, hourly = reply["daily"], reply["hourly"]
    out = {"days": daily["time"], "rain3h": {}}
    for m in MODELS:
        blocks = three_hours(hourly.get(f"precipitation_{m['id']}") or [])
        if any(b is not None for b in blocks):
            out["rain3h"][m["id"]] = blocks
    for key, (var, _) in VARS.items():
        out[key] = {}
        for m in MODELS:
            values = daily.get(f"{var}_{m['id']}")
            if values and any(v is not None for v in values):
                if key == "rain":  # some models return -0.1
                    values = [None if v is None else max(0, v) for v in values]
                out[key][m["id"]] = values
    if len(out["rain"]) < 5:
        raise RuntimeError(f"{city['name']}: only {len(out['rain'])} models returned data")
    return out


def three_hours(hours):
    """Rain per 3 hours from midnight. Open-Meteo stamps an hour of rain at its end, hence the shift by one."""
    blocks = []
    for i in range(1, len(hours) + 1, 3):
        known = [max(0, v) for v in hours[i : i + 3] if v is not None]
        blocks.append(round(sum(known), 1) if len(known) >= 2 else None)
    return blocks


def votes(data, key, day):
    """List of (value, weight, model) for one variable and day index (0 = today)."""
    band = 0 if day <= 1 else 1 if day <= 4 else 2
    found = []
    for m in MODELS:
        values = data[key].get(m["id"])
        if values and values[day] is not None and m["weight"][band] > 0:
            found.append((values[day], m["weight"][band], m))
    return found


def weighted_median(pairs):
    pairs = sorted((v, w) for v, w, *_ in pairs)
    half, total = sum(w for _, w in pairs) / 2, 0
    for value, weight in pairs:
        total += weight
        if total >= half:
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
        if night >= 0.6 and night >= max(by_day) + 0.1 and any(0.3 <= s <= 0.7 for s in by_day):
            out.append((d, night))
    return out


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


def message(city, data, days):
    lines = [f"*{city['name']}: 7-day forecast*", ""]
    for d in days:
        s = summary(data, d)
        gust = "" if s["gust"] is None else f", gusts {s['gust']:.0f} km/h"
        lines.append(
            f"{label(data['days'][d])}: {icon(s)} {round(s['tmin'])}/{round(s['tmax'])}°C, "
            f"rain {s['rain']:.0f} mm{gust}{' ❓' if s['unsure'] else ''}"
        )
    for d, _ in midnight_rain(data, days):
        lines += ["", f"🌙 Night of {label(data['days'][d])} to {label(data['days'][d + 1])}: rain likely, exact hours still unsure"]
    lines += ["", "❓ = models disagree on rain", "Personal forecast, not an official warning. Data: Open-Meteo.com"]
    return "\n".join(lines)


def checks(data, days):
    """Days that deserve a human look, from the known limits of the models."""
    out = []
    for d, share in midnight_rain(data, days):
        out.append(
            f"**Night of {label(data['days'][d])} to {label(data['days'][d + 1])}**: {share:.0%} of weighted votes see rain "
            "between 18:00 and 06:00. Midnight splits it over two days, so the doubt is more about when than if. See Rain timing."
        )
    for d in days:
        day, rain = label(data["days"][d]), votes(data, "rain", d)
        fine = [v for v in rain if v[2]["fine"]]
        coarse = [v for v in rain if not v[2]["fine"]]
        if d <= 1 and fine and coarse and abs(wet_share(fine) - wet_share(coarse)) >= 0.5:
            wetter = "fine-mesh" if wet_share(fine) > wet_share(coarse) else "coarse"
            out.append(f"**{day}**: only the {wetter} models see rain. At this range, lean towards the fine-mesh ones (AROME, ICON-D2, UKV).")
        elif summary(data, d)["unsure"]:
            out.append(f"**{day}**: {wet_share(rain):.0%} of weighted votes see rain. Models split, your call.")
        for key, limit, unit in (("tmax", 5, "°C"), ("gust", 30, "km/h")):
            found = [v for v, _, _ in votes(data, key, d)]
            if found and max(found) - min(found) >= limit:
                name = {"tmax": "max temperature", "gust": "gusts"}[key]
                out.append(f"**{day}**: wide range for {name}, {min(found):.0f} to {max(found):.0f} {unit}.")
    return out or ["Nothing unusual: models broadly agree."]


def table(data, key, days):
    rows = [f"**{VARS[key][1]}**", "", "| Model | " + " | ".join(label(data["days"][d]) for d in days) + " |"]
    rows.append("|---|" + "---:|" * len(days))

    def cell(v, bold=False):
        if v is None:
            return ""
        text = f"{v:.1f}" if key == "rain" else str(round(v))
        return f"**{text}**" if bold or (key == "rain" and v >= WET_MM) else text

    rows.append("| **Draft** | " + " | ".join(cell(summary(data, d)[key], True) for d in days) + " |")
    for m in MODELS:
        values = data[key].get(m["id"])
        if values and any(values[d] is not None for d in days):
            rows.append(f"| {m['name']} | " + " | ".join(cell(values[d]) for d in days) + " |")
    return "\n".join(rows)


def timing_table(data, days):
    """When each model has rain, one row per model."""
    rows = ["**Rain timing** (local time, 3-hour steps)", "", "| Model | Rain periods |", "|---|---|"]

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
            wet = i < len(blocks) and blocks[i] is not None and blocks[i] >= BLOCK_WET_MM
            if wet and start is None:
                start = i
            elif not wet and start is not None:
                periods.append(f"{moment(start)} to {moment(i)} ({sum(blocks[start:i]):.1f} mm)")
                start = None
        reach = max(i for i, b in enumerate(blocks) if b is not None) + 1
        if reach <= days[-1] * 8:  # say so, or a short model looks like a dry forecast
            periods.append(f"{'then ' if periods else 'dry, '}no data after {moment(reach)}")
        rows.append(f"| {m['name']} | {'<br>'.join(periods) or 'dry'} |")
    return "\n".join(rows)


def build_issue(forecasts, days):
    parts = [
        "Edit the text blocks (pencil or `...` then Edit), copy each one to WhatsApp, then **close this issue**: "
        "closing saves your version for the scorecard. Keep the `Mon 28: ... 4/9°C, rain 2 mm, gusts 40 km/h` shape; "
        "anything you add after it or on other lines is fine."
    ]
    for city, data in forecasts:
        parts.append(f"## {city['name']}\n\n```text\n{message(city, data, days)}\n```")
        parts.append("**Look at these first**\n\n" + "\n".join(f"- {c}" for c in checks(data, days)))
        tables = "\n\n".join([timing_table(data, days), *(table(data, key, days) for key in VARS)])
        parts.append(
            f"<details><summary>All models for {city['name']}</summary>\n\n"
            f"[Compare on meteoblue]({city['meteoblue']})\n\n{tables}\n\n</details>"
        )
    guide = ["| Model | Votes: days 0-1 / 2-4 / 5+ | Strengths and limits | Basis |", "|---|---|---|---|"]
    guide += [f"| {m['name']} | {' / '.join(f'{w:g}' for w in m['weight'])} | {m['note']} | {m['basis']} |" for m in MODELS]
    parts.append("<details><summary>Model guide</summary>\n\n" + "\n".join(guide) + "\n\n</details>")
    return "\n\n".join(parts)


def draft():
    now = datetime.now(ZoneInfo("Europe/Paris"))
    first = 0 if now.hour < 12 else 1  # after noon, today is mostly over
    forecasts = [(city, fetch(city)) for city in CONFIG["cities"]]
    save("raw", now.date().isoformat(), {"fetched": now.isoformat(timespec="minutes"), "cities": {c["name"]: d for c, d in forecasts}})
    # ponytail: one issue body holds 65,536 characters, about 7 cities; split per city after that
    (ROOT / "draft.md").write_text(build_issue(forecasts, range(first, first + SHOWN_DAYS)), encoding="utf-8")


def parse_final(body, start):
    """Read the edited text blocks. `start` is the issue date, used to turn `Mon 28` into a full date."""
    dates = {(start + timedelta(n)).day: (start + timedelta(n)).isoformat() for n in range(SHOWN_DAYS + 1)}
    cities = {}
    for name, text in re.findall(r"^## (.+?)\s*\n+```text\n(.*?)\n```", body.replace("\r\n", "\n"), re.M | re.S):
        days = {}
        for number, tmin, tmax, rain, gust in LINE.findall(text):
            if int(number) in dates:
                days[dates[int(number)]] = {
                    "tmin": int(tmin), "tmax": int(tmax), "rain": float(rain), "gust": int(gust) if gust else None,
                }
        cities[name] = {"text": text, "days": days}
    return cities


def final(body_file, day):
    cities = parse_final(Path(body_file).read_text(encoding="utf-8"), date.fromisoformat(day))
    if not cities:
        raise SystemExit("No forecast text block found: nothing saved.")
    save("final", day, {"cities": cities})
    for name, c in cities.items():
        print(f"- {name}: {len(c['days'])}/{SHOWN_DAYS} days readable for the scorecard")


def save(kind, day, content):
    path = ROOT / "data" / kind / f"{day}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    if sys.argv[1:] == ["draft"]:
        draft()
    elif len(sys.argv) == 4 and sys.argv[1] == "final":
        final(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(__doc__)
