"""One alert issue per city with dangerous days ahead, from the models (limits in config.toml) or Météo-France.

python alert.py                        open, update or comment the issues, from the last saved data
CITIES="Lyon, Nice" python alert.py    for these cities, and those with an open alert
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import forecast as f

PARIS = ZoneInfo("Europe/Paris")
STATE = "<!-- state: {} -->"  # in the issue: {city: {day: {hazard or phenomenon: level}}}, already announced
SIGNS = {1: "🟠", 2: "🔴"}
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
            if not pause or getattr(error, "code", 0) in {400, 404}:
                raise
            time.sleep(pause)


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


def vigilance():
    """Météo-France warnings: {department: {day: (color, {phenomenon: color})}} and their time. Today and tomorrow only."""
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
            what = {
                PHENOMENA.get(p["phenomenon_id"], "other"): p["phenomenon_max_color_id"]
                for p in place["phenomenon_items"]
                if p["phenomenon_max_color_id"] >= 2
            }
            found.setdefault(place["domain_id"], {})[day] = (
                place["max_color_id"],
                what,
            )
    return found, local(product["update_time"])


def official(city, day, warnings):
    """Sentence about the official warning of a city for a day."""
    if "warnings" not in city:
        return "Check the official warnings of the country."
    link = f"[official warnings]({city['warnings']})"
    if "department" not in city:
        return f"See the {link}."
    if not warnings:
        return f"Météo-France Vigilance could not be read: see the {link}."
    found, when = warnings
    if day not in found.get(city["department"], {}):
        return f"Météo-France publishes its warnings for the same day and the next: not out yet for this one. See the {link}."
    color, what = found[city["department"]][day]
    groups = []  # such as "red for floods, yellow for wind"
    for c in sorted({color, *what.values()}, reverse=True):
        names = ", ".join(k for k, v in what.items() if v == c)
        groups.append(f"**{COLORS[c]}**" + (f" for {names}" if names else ""))
    return f"Météo-France Vigilance: {', '.join(groups)} (published {when:%a %d %b at %H:%M}). See the {link}."


def warned(city, day, warnings):
    """Orange and red warnings of a day, {phenomenon: 1 or 2}, or None when unknown."""
    days = (warnings or ({},))[0].get(city.get("department"), {})
    if day not in days:
        return None
    return {
        k: color - 2
        for k, color in days[day][1].items()
        if color >= 3 and k != "avalanches"  # in the mountains, not in the city
    }


def named(key, level):
    """Such as "strong wind", or "red warning for floods"."""
    if key in f.HAZARDS:
        return f.HAZARDS[key][level - 1]
    return f"{'red' if level == 2 else 'orange'} warning for {key}"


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


def describe(city, data, day, found, orange, warnings):
    """One dangerous day of one city, from the models (`found`) or Météo-France (`orange`): (text for the issue, text to share)."""
    d = data["days"].index(day) if data and day in data["days"] else None
    names = [f.HAZARDS[k][x["level"] - 1] for k, x in found.items()]
    names = " and ".join(names or [named(k, level) for k, level in orange.items()])
    lines, share = [], []
    if not found and d is not None:  # to compare with the warning
        said = []
        for key in ("gust", "rain"):
            if votes := f.votes(data, key, d):
                _, _, words, unit = f.HAZARDS[key]
                said.append(f"{words.lower()} {f.weighted_median(votes):.0f}{unit}")
        lines += [f"- The models say: {', '.join(said)}."] if said else []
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
    if found:
        share += [
            f"{SIGNS[level]} Météo-France: {named(k, level)}."
            for k, level in orange.items()
        ]
    else:
        share = ["Warning by Météo-France."]
    return (
        f"### {title}\n\n" + "\n".join(lines),
        f"⚠️ *{title}*\n"
        + "\n".join(share)
        + (f"\nOfficial warnings: {city['warnings']}" if "warnings" in city else ""),
    )


def changes(old, new):
    """Sentences for what is new, worse or better, and whether anything is worse."""
    lines, worse = [], False
    keys = {
        (city, day, key)
        for state in (old, new)
        for city, days in state.items()
        for day, hazards in days.items()
        for key in hazards
    }
    order = [*f.HAZARDS, *PHENOMENA.values(), "other"]
    for city, day, key in sorted(keys, key=lambda k: (k[1], k[0], order.index(k[2]))):
        was = old.get(city, {}).get(day, {}).get(key, 0)
        now = new.get(city, {}).get(day, {}).get(key, 0)
        if now == was:
            continue
        worse |= now > was
        change = "new" if not was else "worse" if now > was else "less severe"
        change = change if now else "no longer expected"
        name = named(key, now or was)
        lines.append(f"- **{city}, {full(day)}**: {name}, {change}")
    return lines, worse


def place(name):
    """City of config.toml, or found by name. The alert matters more than its links."""
    try:
        return {**f.pick_cities(name)[0], "name": name}
    except (Exception, SystemExit) as error:
        print(f"::warning::{name}: {error!r}", file=sys.stderr)
        return {"name": name}


def big(hazards):
    """Dangers worth an alert in a city that is not the focus: never rain, and only when the median says so."""
    cold = f.CONFIG["alerts"]["tmin"][0]
    return {
        k: x
        for k, x in hazards.items()
        if k not in {"rain", "hour"}
        and (x["level"] == 2 or (k == "tmin" and x["value"] <= cold))
    }


def last_issues():
    """{city: its last alert issue, with "days", what it announced}."""
    fields = ("--json", "number,state,body")
    every = ("--label", "alert", "--state", "all", "--limit", "200")
    found = {}
    for issue in json.loads(gh("issue", "list", *every, *fields) or "[]"):
        state = re.search(STATE.format("(.*?)"), issue["body"])
        state = json.loads(state[1]) if state else {}
        # until January 2027, one issue for all cities, without a name once over
        city = next(iter(state), f.CONFIG["cities"][0]["name"])
        found.setdefault(city, {**issue, "days": state.get(city, {})})
    return found


def write_issue(city, data, issue, wanted, warnings, now):
    """Open, rewrite or comment the alert of one city. `wanted`: typed by hand."""
    owner, name = os.environ.get("GITHUB_REPOSITORY_OWNER", "owner"), city["name"]
    is_open = issue["state"] == "OPEN"
    start = str(now.date() + timedelta(now.hour >= f.EVENING))
    today, tomorrow = str(now.date()), str(now.date() + timedelta(1))
    old = {d: dict(x) for d, x in issue["days"].items() if d >= today}
    if not is_open and today < start:  # the models no longer cover today
        old[today] = {k: v for k, v in old.get(today, {}).items() if k not in f.HAZARDS}
    models = {}
    if data and today == start and now.hour and today in data["days"]:
        data = f.left_of(data, today, now.hour)  # what is over is no danger
    if data:
        days = f.shown_days(data, date.fromisoformat(start))
        for d, hazards in f.dangers(data, days).items():
            if not (city.get("focus") or wanted or is_open):
                hazards = big(hazards)
            if hazards and data["days"][d] >= start:
                models[data["days"][d]] = hazards
    new, parts, seen = {}, [], []
    for day in sorted({*old, *models, today, tomorrow}):
        before, found = old.get(day, {}), models.get(day, {})
        orange = warned(city, day, warnings)
        if orange is None:  # unknown is not safe: keep what was announced
            orange = {k: v for k, v in before.items() if k not in f.HAZARDS}
        kept = {}
        if not data or day < start:
            kept = {k: v for k, v in before.items() if k in f.HAZARDS}
        levels = {**kept, **{k: x["level"] for k, x in found.items()}, **orange}
        if not levels:
            continue
        new[day] = levels
        words = [
            f"{f.HAZARDS[k][2].lower()} {x['value']:.0f}{f.HAZARDS[k][3]}"
            for k, x in found.items()
        ]
        if kept:
            names = " and ".join(named(k, level) for k, level in kept.items())
            words.append(f"{names}, as announced")
        words += [named(k, level) for k, level in orange.items()]
        when = f"**{full(day)}**{', today' if day == today else ''}"
        seen.append(f"{SIGNS[max(levels.values())]} {when}: {', '.join(words)}")
        if found or orange:
            parts.append(describe(city, data, day, found, orange, warnings))
    if not data and new:
        seen.append("❔ No new data since yesterday: what the models said stands.")
    lines, worse = changes({name: old}, {name: new})
    # closed: only something worse opens a new one, or its name typed by hand
    if not (worse or is_open or (wanted and new)):
        return
    body = [
        f"@{owner} Dangerous weather ahead."
        if new
        else "Nothing dangerous ahead any more: this issue can be closed.",
        f.links(city),
        *["  \n".join(seen)] * bool(seen),
        *(text for text, _ in parts),
    ]
    if parts:
        share = "\n\n".join(f"```text\n{text}\n```" for _, text in parts)
        body.append(f"## Ready to share\n\n{share}")
    made = ""
    if data:
        when = datetime.fromisoformat(data["fetched"])
        made = f" From the data of {when:%a %d %b at %H:%M}, updated after each run."
    body.append(
        "Drafted from weather models, not an official warning: official services decide on safety. "
        "Weather data by [Open-Meteo.com](https://open-meteo.com/), warnings by Météo-France. "
        f"A comment is added when a day appears, gets worse or gets better.{made}"
    )
    if new:
        body.append(
            "**To follow it live**, add the label `watch` to this issue a few hours before: gusts, rain, lightning, hail, snow and temperature "
            "are then checked every 15 minutes for 11 hours, with a comment only when it gets worse. Closing the issue stops it."
        )
    body = "\n\n".join([*body, STATE.format(json.dumps({name: new}))])
    days = [f.label(day) for day in (min(new), max(new))] if new else ["over"]
    title = f"Alert: {name}, {' to '.join(dict.fromkeys(days))}"
    if not is_open:
        options = ("--label", "alert", "--assignee", owner, "--body-file", "BODY")
        gh("issue", "create", "--title", title, *options, body=body)
    else:
        number = str(issue["number"])
        gh("issue", "edit", number, "--title", title, "--body-file", "BODY", body=body)
        if lines:
            news = f"@{owner} The alert changed:\n\n" + "\n".join(lines)
            gh("issue", "comment", number, "--body-file", "BODY", body=news)
    print(f"{title}: {'updated' if is_open else 'opened'}")


def main():
    now = datetime.now(PARIS)
    asked = os.environ.get("CITIES", "").strip()
    cities = {c["name"]: c for c in f.pick_cities(asked)}
    typed, issues = set(cities) if asked else set(), last_issues()
    for name, issue in issues.items():
        if issue["state"] == "OPEN" and name not in cities:
            cities[name] = place(name)
    try:
        warnings = vigilance()
    except Exception as error:  # the alert matters more
        print(f"::warning::No Vigilance: {error!r}")
        warnings = None
    failed = []
    for name, city in cities.items():
        # each city from its own last run, which can cover other cities
        data = f.saved([name], now.date())[1].get(name)
        issue = issues.get(name, {"state": "CLOSED", "days": {}})
        try:
            write_issue(city, data, issue, name in typed, warnings, now)
        except Exception as error:  # the other cities still get their alert
            print(f"::error::{name}: {error!r}")
            failed.append(name)
    if failed:
        raise SystemExit(f"No alert could be written for {', '.join(failed)}")


if __name__ == "__main__":
    main()
