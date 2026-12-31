"""Alert issue for dangerous days. Limits are in config.toml.

python alert.py OLD.json    write alert.md, and news.md if something changed; print what to do with them

OLD.json: the last alert issue, from `gh issue list --label alert --state all --limit 1 --json number,state,body`.
"""

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import forecast as f

PARIS = ZoneInfo("Europe/Paris")
STATE = "<!-- state: {} -->"  # in the issue: what was already announced
COLORS = {1: "🟢 green", 2: "🟡 yellow", 3: "🟠 orange", 4: "🔴 red"}
PHENOMENA = {
    "1": "wind",
    "2": "rain and floods",
    "3": "thunderstorms",
    "4": "floods",
    "5": "snow and ice",
    "6": "heat",
    "7": "cold",
    "8": "avalanches",
    "9": "waves",
}


def read(url, query=None):
    """Content of a page, tried four times: these services fail now and then."""
    url += "?" + urllib.parse.urlencode(query) if query else ""
    request = urllib.request.Request(url, headers={"User-Agent": "furcast"})
    for pause in (3, 8, 15, None):
        try:
            with urllib.request.urlopen(request, timeout=30) as r:
                return r.read()
        except OSError as error:
            if not pause or getattr(error, "code", 0) == 404:
                raise
            time.sleep(pause)


def vigilance():
    """Météo-France warnings: {department: {day: (color, [phenomena])}} and their time. Today and tomorrow only."""
    store = "https://meteofrance.s3.sbg.io.cloud.ovh.net/"
    now = datetime.now(PARIS)
    for day in (now, now - timedelta(days=1)):  # nothing yet early in the morning
        listing = read(f"{store}?prefix=data/vigilance/metropole/{day:%Y/%m/%d}/")
        if files := re.findall(
            r"<Key>([^<]+/CDP_CARTE_EXTERNE\.json)</Key>", listing.decode()
        ):
            break
    else:
        raise RuntimeError("no Vigilance file since yesterday")
    product = json.loads(read(store + max(files)))["product"]
    local = lambda text: datetime.fromisoformat(text).astimezone(PARIS)
    found = {}
    for period in product["periods"]:
        day = local(period["begin_validity_time"]).date().isoformat()
        for place in period["timelaps"]["domain_ids"]:
            what = [
                PHENOMENA.get(p["phenomenon_id"], "other")
                for p in place["phenomenon_items"]
                if p["phenomenon_max_color_id"] >= 2
            ]
            found.setdefault(place["domain_id"], {})[day] = (
                place["max_color_id"],
                what,
            )
    return found, local(product["update_time"])


def official(city, day, warnings):
    """Sentence about the official warning of a city for a day."""
    link = f"[official warnings]({city['warnings']})"
    if "department" not in city:
        return f"See the {link}."
    if not warnings:
        return f"Météo-France Vigilance could not be read: see the {link}."
    found, when = warnings
    if day not in found.get(city["department"], {}):
        return f"Météo-France publishes its warnings for the same day and the next: not out yet for this one. See the {link}."
    color, what = found[city["department"]][day]
    return (
        f"Météo-France Vigilance: **{COLORS.get(color, color)}**"
        f"{' for ' + ', '.join(what) if what else ''} (published {when:%a %d %b at %H:%M}). See the {link}."
    )


def danger_hours(data, hourly, hazard, day):
    """Such as "from 9:00 to 13:00": hours when 30% of votes reach the limit, or "" if they never do together."""
    limit, hours = f.CONFIG["alerts"][hazard][0], []
    for h in range(24):
        found = []
        for _, weight, m in f.votes(data, "gust" if hazard == "gust" else "rain", day):
            values = data.get(hourly, {}).get(m["id"], [])[
                day * 24 + h : day * 24 + h + 1
            ]
            if values and values[0] is not None:
                found.append((values[0], weight))
        reached = sum(w for v, w in found if v >= limit)
        if reached and reached >= 0.3 * sum(w for _, w in found):
            hours.append(h)
    return f"from {hours[0]}:00 to {hours[-1] + 1}:00" if hours else ""


def last_final(name, day):
    """(date, numbers) of the last corrected forecast for a city and day."""
    for path in sorted((f.ROOT / "data" / "final").glob("*.json"), reverse=True):
        city = json.loads(path.read_text(encoding="utf-8"))["cities"].get(name, {})
        if day in city.get("days", {}):
            return path.stem, city["days"][day]
    return None, {}


def full(day):
    return f"{date.fromisoformat(day):%a} {date.fromisoformat(day).day} {date.fromisoformat(day):%B}"


def describe(city, data, d, found, warnings):
    """One dangerous day of one city: (text for the issue, text to share)."""
    day = data["days"][d]
    names = " and ".join(f.HAZARDS[k][x["level"] - 1] for k, x in found.items())
    lines, share = [], []
    for key, x in found.items():
        _, _, words, unit = f.HAZARDS[key]
        when = {"gust": "gust1h", "hour": "rain1h"}.get(key)
        when = danger_hours(data, when, key, d) if when else ""
        text = f"{words} **{x['value']:.0f}{unit}**, most votes say {x['low']:.0f} to {x['high']:.0f}, the most extreme model {x['most']:.0f} ({x['model']})."
        lines.append(f"- {text}{f' Most dangerous {when}.' if when else ''}")
        edge = x["low"] if key == "tmin" else x["high"]
        more = f", possibly {edge:.0f}" if round(edge) != round(x["value"]) else ""
        share.append(
            f"{words} around {x['value']:.0f}{unit}{more}{f', most dangerous {when}' if when else ''}."
        )
    made, said = last_final(city["name"], day)
    said = [
        f"{f.HAZARDS[k][2].lower()} {said[k]:.0f}{f.HAZARDS[k][3]}"
        for k in found
        if said.get(k) is not None
    ]
    if said:
        lines.append(f"- The last final ({full(made)}) said: {', '.join(said)}.")
    lines.append(f"- {official(city, day, warnings)}")
    title = f"{city['name']}, {full(day)}: {names}"
    return (
        f"### {title}\n\n" + "\n".join(lines),
        f"⚠️ *{title}*\n"
        + "\n".join(share)
        + f"\nOfficial warnings: {city['warnings']}",
    )


def changes(old, new, start):
    """Sentences for what is new, worse or better, and whether anything is worse."""
    lines, worse = [], False
    keys = {
        (city, day, key)
        for state in (old, new)
        for city, days in state.items()
        for day, hazards in days.items()
        for key in hazards
        if day >= start
    }
    order = list(f.HAZARDS)
    for city, day, key in sorted(keys, key=lambda k: (k[1], k[0], order.index(k[2]))):
        was = old.get(city, {}).get(day, {}).get(key, 0)
        now = new.get(city, {}).get(day, {}).get(key, 0)
        if now == was:
            continue
        worse |= now > was
        change = "new" if not was else "worse" if now > was else "less severe"
        change = change if now else "no longer expected"
        name = f.HAZARDS[key][max(now or was, 1) - 1]
        lines.append(f"- **{city}, {full(day)}**: {name}, {change}")
    return lines, worse


def main(old_file):
    listed = json.loads(Path(old_file).read_text(encoding="utf-8"))
    issue = listed[0] if listed else {"state": "CLOSED", "body": ""}
    is_open = issue["state"] == "OPEN"
    found = re.search(STATE.format("(.*?)"), issue["body"])
    old = json.loads(found[1]) if found else {}

    now = datetime.now(PARIS)
    start = now.date() + timedelta(now.hour >= 12)  # as in the draft
    run, cities = f.saved([], now.date())
    if not run:
        raise SystemExit("No data since yesterday.")
    new, parts = {}, []
    try:
        warnings = vigilance()
    except Exception as error:  # the alert matters more
        print(f"::warning::No Vigilance: {error!r}", file=sys.stderr)
        warnings = None
    for city in f.CONFIG["cities"]:
        data = cities.get(city["name"])
        if not data:  # unknown is not safe: keep what was announced
            kept = old.get(city["name"], {})
            if kept := {d: x for d, x in kept.items() if d >= start.isoformat()}:
                new[city["name"]] = kept
                parts.append((
                    f"### {city['name']}\n\nNo new data today: the last alert stands.",
                    "",
                ))
            continue
        for d, hazards in f.dangers(data, f.shown_days(data, start)).items():
            new.setdefault(city["name"], {})[data["days"][d]] = {
                k: x["level"] for k, x in hazards.items()
            }
            parts.append(describe(city, data, d, hazards, warnings))
    lines, worse = changes(old, new, start.isoformat())
    if not (worse or is_open):  # closed: only something worse opens a new one
        return
    owner = "@" + os.environ.get("GITHUB_REPOSITORY_OWNER", "owner")
    fetched = max(datetime.fromisoformat(c["fetched"]) for c in cities.values())
    body = [
        f"{owner} The models see dangerous weather. From the data of **{fetched:%a %d %b at %H:%M}**, updated after each daily run."
        if new
        else "Nothing dangerous ahead any more: this issue can be closed.",
        *(text for text, _ in parts),
    ]
    if share := [text for _, text in parts if text]:
        body.append(
            "## Ready to share\n\n" + "\n\n".join(f"```text\n{t}\n```" for t in share)
        )
    body.append(
        "Drafted from weather models, not an official warning: official services decide on safety. "
        "Weather data by [Open-Meteo.com](https://open-meteo.com/), warnings by Météo-France. "
        "A comment is added when a day appears, gets worse or gets better."
    )
    if new:
        body.append(
            "**To follow it live**, add the label `watch` to this issue a few hours before: gusts, rain, hail and lightning "
            "are then checked every 10 minutes for 11 hours, with a comment only when it gets worse. Closing the issue stops it."
        )
    body.append(STATE.format(json.dumps(new)))
    Path("alert.md").write_text("\n\n".join(body), encoding="utf-8")
    if is_open and lines:
        Path("news.md").write_text(
            f"{owner} The alert changed:\n\n" + "\n".join(lines), encoding="utf-8"
        )
    days = sorted({day for days in new.values() for day in days})
    where = ", ".join(new)
    when = (
        f.label(days[0]) + (f" to {f.label(days[-1])}" if days[1:] else "")
        if days
        else ""
    )
    print(f"action={'update' if is_open else 'open'}")
    print(f"number={issue.get('number', '')}")
    print(f"title={f'Alert: {where}, {when}' if new else 'Alert: over'}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
