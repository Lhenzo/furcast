"""Phone-sized weather card, drawn from the corrected text. Needs matplotlib."""

import math
import re
from textwrap import wrap

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.patches import Circle, FancyBboxPatch, Polygon, Rectangle
from PIL import Image

import forecast as f

W, ROW, TOP, LEGEND = 1080, 222, 240, 162  # pixels
BACK, PANEL, OFF, DIM, INK = "#eef2f6", "#ffffff", "#d3dbe5", "#6b7787", "#1d2733"
SUN, CLOUD, STRONG = "#f5b82e", "#b9c5d3", "#c2500a"
SNOW, MOON = "#5b7fb8", "#8793b8"
RAIN = f.RAIN_COLORS
COLD, HOT = -10, 40  # °C, ends of the colors
HEAT = LinearSegmentedColormap.from_list(
    "heat", ["#4f7fd9", "#59b3cf", "#86c08a", "#f0b94a", "#dd5f3a"]
)
LEFT, COLUMN = 346, 168  # pixels, one column per 6 hours
WINDY = 60  # km/h, gusts that stand out
# size, characters per line, lines: long texts get smaller
FONTS = ((18, 16, 3), (15, 20, 5), (12.5, 24, 6), (10.5, 27, 7))
DAY = re.compile(r"^(\w{3}) (\d{1,2}): (.*?)(-?\d+)/(-?\d+)°C(.*)$")


def read(text):
    """Split a message into title, days and notes, the other lines."""
    title, days, notes = "", [], []
    for line in filter(None, map(str.strip, text.splitlines())):
        if m := DAY.match(line):
            name, number, sky, tmin, tmax, rest = m.groups()
            gust = re.search(r"gusts (\d+)", rest)
            words = [
                re.sub(r"\(.*?\)", "", p).strip()
                for p in rest.split(",")
                if "gusts" not in p
            ]
            after = (
                re.sub(r"^.*?gusts \d+ km/h", "", rest)
                if gust and "," not in rest[gust.end() :]
                else ""
            )
            words = ", ".join(plain(w) for w in [*words, after] if plain(w))
            days.append({
                "name": name,
                "number": number,
                "sky": sky,
                "tmin": int(tmin),
                "tmax": int(tmax),
                "gust": int(gust[1]) if gust else None,
                "words": words,
                **f.parse_rain(rest),
            })
        elif not title and line.startswith("*"):
            title = line.strip("*")
        elif not line.startswith(("❓ =", "Personal forecast")):
            notes.append(plain(line))
    return title, days, notes


def plain(text):
    """Without emoji: the font has none."""
    return re.sub(r"[^\x20-\u024f\u2010-\u2027°€]", "", text).strip()


def bar(ax, start, end, y, color, width=8):
    """Rounded line."""
    ax.plot([start, end], [y, y], color=color, lw=width * 0.72, solid_capstyle="round")


def dots(ax, start, end, y, color):
    n = round((end - start) / 13)
    ax.plot(
        [start + (end - start) * i / n for i in range(n + 1)],
        [y] * (n + 1),
        ls="",
        marker="o",
        ms=5.5,
        color=color,
    )


def tint(t):
    """Soft background color of a temperature."""
    return [1 - 0.55 * (1 - c) for c in HEAT((t - COLD) / (HOT - COLD))[:3]]


def day_curve(day, parts):
    """Temperature of each part of the day, stretched to the lowest and highest of the text."""
    if day["tmin"] == day["tmax"]:
        return [day["tmin"]] * 4
    known = [p for p in parts or [] if p is not None]
    if not known or max(known) == min(known):
        return None
    low, step = min(known), (day["tmax"] - day["tmin"]) / (max(known) - min(known))
    return [None if p is None else round(day["tmin"] + (p - low) * step) for p in parts]


def day_gusts(day, parts):
    """Gust of each part of the day, scaled to the strongest of the text."""
    most = max((p for p in parts or [] if p is not None), default=0)
    if not most:
        return None
    return [None if p is None else round(p * day["gust"] / most) for p in parts]


def fallen(day, part):
    """What falls in one part of the day, and whether it is unsure."""
    falls = f.falling(day["words"])
    shown = falls or any(s in day["sky"] for s in "🌦🌧⛈🌩❄🌨")
    wet = day["level"] or day["rain"] or (shown and "dry" not in day["words"].lower())
    # "at some point" is unsure everywhere, not dry
    anytime = bool(wet and not day["when"])
    if part not in day["when"] and not anytime:
        return set(), False
    for signs, name in (("⛈🌩", "thunder"), ("❄🌨", "snow")):
        if any(s in day["sky"] for s in signs):
            falls = (falls or {"rain"}) | {name}
    return falls or {"rain"}, day["maybe"] or anytime


def skies(day, clouds):
    """0 clear, 1 some clouds, 2 grey, for each part of the day. The emoji wins when it is out of the range of the models."""
    has = lambda signs: any(s in day["sky"] for s in signs)
    emoji = next((n for n, signs in enumerate(("☀", "⛅🌤🌥", "☁")) if has(signs)), None)
    if clouds:
        found = [0 if (c or 0) < 35 else 1 if c < 75 else 2 for c in clouds]
        known = [n for n, c in zip(found, clouds) if c is not None]
        if known and (emoji is None or min(known) <= emoji <= max(known)):
            return found
    if emoji is None:
        emoji = 2 if has("🌧❄🌨⛈🌫") else 1
    return [emoji] * 4


def foggy(day, part):
    text = ", ".join(p for p in day["words"].lower().split(",") if "fog" in p)
    if not text and "🌫" not in day["sky"]:
        return False
    return part in text or not any(p in text for p in f.PARTS)


def star(ax, x, y, r, night):
    """The sun, or a moon at night."""
    if not night:
        return ax.add_patch(Circle((x, y), r, color=SUN, lw=0))
    outer = arc(x, y, r, 22, 276)
    inner = arc(x + 0.5 * r, y - 0.3 * r, 0.8 * r, 240, 58)
    moon = [(2 * x - a, b) for a, b in [*outer, *inner]]
    ax.add_patch(Polygon(moon, color=MOON, lw=0))


def cloud(ax, x, y):
    for center, radius in (
        ((x - 16, y + 5), 13),
        ((x + 1, y - 5), 19),
        ((x + 18, y + 5), 13),
    ):
        ax.add_patch(Circle(center, radius, color=CLOUD, lw=0))
    ax.add_patch(Rectangle((x - 16, y + 3), 34, 15, color=CLOUD, lw=0))


def icon(ax, x, y, day, part, sky, night):
    """Weather of one part of the day."""
    falls, unsure = fallen(day, part)
    heavy, fog = falls and day["level"] == "heavy", not falls and foggy(day, part)
    if not falls and not fog:
        if sky == 0:
            return star(ax, x, y, 21, night)
        y += 15  # center the cloud
    y -= 9
    if sky < 2 and not heavy:
        star(ax, x + (20 if night else 17), y - 13, 15, night)
    cloud(ax, x, y)
    if fog:
        for n in range(2):
            bar(ax, x - 24 + 6 * n, x + 18 + 6 * n, y + 27 + 11 * n, CLOUD, 5)
    if not falls:
        return
    places = [(x - 15, y + 29), (x + 1, y + 33), (x + 17, y + 29)]
    if "thunder" in falls:
        bolt = [(4, 14), (-9, 31), (0, 31), (-4, 46), (12, 26), (3, 26)]
        ax.add_patch(Polygon([(x + a, y + b) for a, b in bolt], color=SUN, lw=0))
        places = [(x - 18, y + 29), (x + 21, y + 29)]
    elif unsure:
        places = places[1:2]
    if "hail" in falls:
        return ax.scatter(
            *zip(*places), s=42, color=RAIN["light"], edgecolor=RAIN["heavy"], lw=1
        )
    if "snow" in falls:
        mixed = "rain" in falls and len(places) == 3
        flakes(ax, *zip(*(places[::2] if mixed else places)))
        places = places[1:2] if mixed else []
    tall = 8 if heavy else 6
    ax.add_collection(
        LineCollection(
            [[(a + 2.5, b - tall), (a - 2.5, b + tall)] for a, b in places],
            colors=RAIN["heavy" if heavy else "moderate"],
            linewidths=4 if heavy else 2.6,
            capstyle="round",
        )
    )


def flakes(ax, xs, ys):
    ax.scatter(xs, ys, s=60, color=SNOW, marker=(6, 2, 0), lw=1.6)


def strip(ax, start, end, y, day, part):
    """Rain line of one part of the day."""
    falls, unsure = fallen(day, part)
    if not falls:
        return bar(ax, start, end, y, OFF)
    if "snow" in falls and "rain" not in falls:
        gap = 40 if unsure else 20
        xs = [start + 5 + gap * n for n in range(int((end - start - 10) / gap) + 1)]
        return flakes(ax, xs, [y] * len(xs))
    color = RAIN[
        day["level"] or ("moderate" if falls & {"thunder", "hail"} else "light")
    ]
    dots(ax, start, end, y, color) if unsure else bar(ax, start, end, y, color)


def arc(x, y, r, start, end):
    """Points on a circle. 0° is right, 90° is down."""
    turn = [math.radians(start + (end - start) * n / 24) for n in range(25)]
    return [(x + r * math.cos(a), y + r * math.sin(a)) for a in turn]


def thermometer(x, y):
    tube = [*arc(x, y - 12, 4, 180, 360), *arc(x, y + 9, 7, -55, 235)]
    return [[*tube, tube[0]], [(x, y - 7), (x, y + 9)]]


def drops(x, y):
    shapes = []
    for dx, dy, r in ((-7, -2, 5), (7, 3, 5)):
        round_part = arc(x + dx, y + dy + 3, r, -30, 210)
        shapes.append([(x + dx, y + dy - 8), *round_part, (x + dx, y + dy - 8)])
    return shapes


def wind(x, y):
    return [
        [(x - 13, y - 5), *arc(x + 4, y - 10, 5, 90, -150)],
        [(x - 13, y + 1), (x + 12, y + 1)],
        [(x - 13, y + 7), *arc(x + 2, y + 12, 5, -90, 150)],
    ]


def arrow(ax, x, y, angle, color):
    """Points where the wind goes. `angle` is where it comes from, 0° is north."""
    a = math.radians(angle)
    dx, dy = -math.sin(a), math.cos(a)
    tip, tail = (x + 11 * dx, y + 11 * dy), (x - 11 * dx, y - 11 * dy)
    sides = [(x + 2 * dx + s * 7 * dy, y + 2 * dy - s * 7 * dx) for s in (1, -1)]
    lines = [[tail, tip], [sides[0], tip, sides[1]]]
    ax.add_collection(LineCollection(lines, colors=color, lw=1.9, capstyle="round"))


def draw(city, text, models, path):
    """`models`: {day number: {"temp6h": one value per part of the day, "cloud6h": ..., "over": parts already over}}."""
    title, days, notes = read(text)
    if not days:
        raise ValueError("no readable day")
    notes = [part for n in notes for part in wrap(n, 66)][:4]
    height = TOP + ROW * len(days) + 44 * len(notes) + LEGEND
    fig = plt.figure(figsize=(W / 100, height / 100), dpi=100, facecolor=BACK)
    ax = fig.add_axes([0, 0, 1, 1], xlim=(0, W), ylim=(height, 0))
    ax.axis("off")

    def write(x, y, words, size, color=INK, ha="left", weight="normal"):
        style = {"fontsize": size, "color": color, "weight": weight}
        ax.text(x, y, words, ha=ha, va="center_baseline", **style)

    def box(x, y, width, height, radius, color):
        style = f"round,pad=0,rounding_size={radius}"
        ax.add_patch(
            FancyBboxPatch((x, y), width, height, boxstyle=style, color=color, lw=0)
        )

    write(60, 76, city, 36, weight="bold")
    write(60, 142, title, 25, DIM)
    for n, name in enumerate(("0h", "6h", "12h", "18h", "24h")):
        write(LEFT + COLUMN * n, 214, name, 15, DIM, "center")

    for i, d in enumerate(days):
        y = TOP + ROW * i
        box(40, y, W - 80, ROW - 14, 18, PANEL)
        write(66, y + 40, d["name"].upper(), 17, DIM)
        write(140, y + 38, d["number"], 26)
        for size, width, most in FONTS:
            if len(wrap(d["words"], width)) <= most:
                break
        color = DIM if d["words"] == "dry" else INK
        lines = wrap(d["words"], width, max_lines=most, placeholder=" …")
        for n, words in enumerate(lines):
            write(66, y + 82 + 1.6 * size * n, words, size, color)
        found = models.get(d["number"], {})
        curve = day_curve(d, found.get("temp6h"))
        sky = skies(d, found.get("cloud6h"))
        nights = found.get("night6h") or [True, False, False, True]
        over = found.get("over", 0)
        for n, part in enumerate(f.PARTS):
            if n < over:
                continue
            x = LEFT + COLUMN * n
            icon(ax, x + COLUMN / 2, y + 44, d, part, sky[n], nights[n])
            if curve:
                box(x + 5, y + 82, COLUMN - 10, 44, 10, tint(curve[n]))
                write(x + COLUMN / 2, y + 105, f"{curve[n]}°", 21, INK, "center")
            strip(ax, x + 10, x + COLUMN - 10, y + 148, d, part)
        if not curve:  # no data from the models
            middle, span = (d["tmin"] + d["tmax"]) / 2, f"{d['tmin']}° to {d['tmax']}°"
            x, width = LEFT + COLUMN * over, COLUMN * (4 - over)
            box(x + 5, y + 82, width - 10, 44, 10, tint(middle))
            write(x + width / 2, y + 105, span, 21, INK, "center")
        signs = [*thermometer(LEFT - 28, y + 105), *drops(LEFT - 28, y + 148)]
        if d["gust"] is not None:
            signs += wind(LEFT - 28, y + 184)
            blow = day_gusts(d, found.get("gust6h")) or [d["gust"]]
            angles = found.get("wind6h") if len(blow) == 4 else None
            for n, g in enumerate(blow):
                x = LEFT + COLUMN * (n + 0.5)
                if len(blow) == 1:
                    x = LEFT + COLUMN * (4 + over) / 2
                elif n < over or g is None:
                    continue
                color = STRONG if g >= WINDY else DIM
                if angles:
                    if angles[n] is not None:
                        arrow(ax, x - 62, y + 184, angles[n], color)
                    x += 14
                weight = "bold" if g >= WINDY else "normal"
                write(x, y + 184, f"{g} km/h", 16, color, "center", weight)
        ax.add_collection(LineCollection(signs, colors=DIM, lw=1.7, capstyle="round"))
    for n, note in enumerate(notes):
        write(60, TOP + ROW * len(days) + 28 + 44 * n, note, 18)

    y = height - 102
    ax.plot([60, 1020], [y - 36, y - 36], color=OFF, lw=1)
    write(60, y, "Rain", 14, weight="bold")
    for x, name in ((230, "light"), (365, "moderate"), (550, "heavy")):
        bar(ax, x, x + 40, y, RAIN[name])
        write(x + 54, y, name, 14, DIM)
    dots(ax, 690, 729, y, RAIN["moderate"])
    write(744, y, "unsure", 14, DIM)
    if any("snow" in f.falling(d["words"]) for d in days):
        flakes(ax, [870, 890, 910], [y] * 3)
        write(924, y, "snow", 14, DIM)
    write(60, height - 44, "Furcast", 14, weight="bold")
    signature = (
        "Forecast by Lorenzo Furlan, not an official warning. Data: Open-Meteo.com"
    )
    write(230, height - 44, signature, 14, DIM)
    fig.savefig(path, facecolor=BACK)
    plt.close(fig)
    small = Image.open(path).convert("RGB")
    small = small.quantize(256, Image.Quantize.MAXCOVERAGE, kmeans=3)
    small.save(path, optimize=True)
