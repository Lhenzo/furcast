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
            "models": ",".join(m["id"] for m in MODELS),
        }
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(f"https://api.open-meteo.com/v1/forecast?{query}", timeout=60) as r:
                daily = json.load(r)["daily"]
            break
        except OSError:  # includes HTTP errors and timeouts
            if attempt == 2:
                raise
            time.sleep(20)
    out = {"days": daily["time"]}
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
    lines += ["", "❓ = models disagree on rain", "Personal forecast, not an official warning. Data: Open-Meteo.com"]
    return "\n".join(lines)


def checks(data, days):
    """Days that deserve a human look, from the known limits of the models."""
    out = []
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


def build_issue(forecasts, days):
    parts = [
        "Edit the text blocks (pencil or `...` then Edit), copy each one to WhatsApp, then **close this issue**: "
        "closing saves your version for the scorecard. Keep the `Mon 28: ... 4/9°C, rain 2 mm, gusts 40 km/h` shape; "
        "anything you add after it or on other lines is fine."
    ]
    for city, data in forecasts:
        parts.append(f"## {city['name']}\n\n```text\n{message(city, data, days)}\n```")
        parts.append("**Look at these first**\n\n" + "\n".join(f"- {c}" for c in checks(data, days)))
        tables = "\n\n".join(table(data, key, days) for key in VARS)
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
