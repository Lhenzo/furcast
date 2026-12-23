"""Phone-sized weather card, drawn from the text you edited. Needs matplotlib."""

import math
import re
from textwrap import wrap

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.patches import Circle, FancyBboxPatch, Polygon, Rectangle
from PIL import Image  # comes with matplotlib

import forecast as f

W, ROW, TOP, LEGEND = 1080, 214, 240, 162  # pixels
BACK, PANEL, OFF, DIM, INK = "#eef2f6", "#ffffff", "#d3dbe5", "#6b7787", "#1d2733"
SUN, CLOUD, STRONG = "#f5b82e", "#b9c5d3", "#c2500a"
SNOW = "#5b7fb8"
RAIN = {"light": "#84b9f3", "moderate": "#257de0", "heavy": "#0e3d7e"}
COLD, HOT = -10, 40  # °C, ends of the color scale
HEAT = LinearSegmentedColormap.from_list(
    "heat", ["#4f7fd9", "#59b3cf", "#86c08a", "#f0b94a", "#dd5f3a"]
)
LEFT, COLUMN = 330, 172  # pixels, the shared 0 to 24h axis: one column per 6 hours
WINDY = 60  # km/h, gusts from here stand out
DAY = re.compile(r"^(\w{3}) (\d{1,2}): (.*?)(-?\d+)/(-?\d+)°C(.*)$")


def read(text):
    """Split a message into (title, days, notes). Notes are the lines you or the draft added around the days."""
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
    """Without emoji, which the font cannot draw."""
    return re.sub(r"[^\x20-\u024f\u2010-\u2027°€]", "", text).strip()


def bar(ax, start, end, y, color, width=8):
    """A rounded line."""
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
    """Background for a temperature: its color, softened so the number stays readable."""
    return [1 - 0.55 * (1 - c) for c in HEAT((t - COLD) / (HOT - COLD))[:3]]


def day_curve(day, parts):
    """Temperatures of the four parts of the day, stretched to the min and max of your text."""
    if day["tmin"] == day["tmax"]:
        return [day["tmin"]] * 4
    if not parts or max(parts) == min(parts):
        return None
    return [
        round(
            day["tmin"]
            + (p - min(parts)) * (day["tmax"] - day["tmin"]) / (max(parts) - min(parts))
        )
        for p in parts
    ]


def day_gusts(day, parts):
    """Gusts of the four parts of the day, scaled so that the strongest is the one in your text."""
    return (
        [round(p * day["gust"] / max(parts)) for p in parts]
        if parts and max(parts)
        else None
    )


def cloud(ax, x, y):
    for center, radius in (
        ((x - 20, y + 6), 17),
        ((x + 2, y - 6), 25),
        ((x + 24, y + 7), 16),
    ):
        ax.add_patch(Circle(center, radius, color=CLOUD, lw=0))
    ax.add_patch(Rectangle((x - 20, y + 3), 44, 20, color=CLOUD, lw=0))


def icon(ax, x, y, day):
    """The emoji of the day gives the icon. Thunder, hail and snow in your words count too."""
    falls = (
        f.falling(day["words"]) if "dry" not in day["words"] or day["when"] else set()
    )
    has = lambda signs, *names: (
        any(s in day["sky"] for s in signs) or any(n in falls for n in names)
    )
    thunder, hail, snow, fog = (
        has("⛈🌩", "thunder"),
        "hail" in falls,
        has("❄🌨", "snow"),
        has("🌫"),
    )
    rain = bool(day["level"]) or has("🌦🌧⛈", "rain", "shower", "drizzl", "sleet")
    if has("☀") and not (thunder or hail or snow or rain):
        return ax.add_patch(Circle((x, y + 10), 26, color=SUN, lw=0))
    if not (thunder or hail or snow or rain or fog):
        y += 12  # nothing falls from it: center the cloud in the row
    if has("☀⛅🌤🌥🌦"):
        ax.add_patch(Circle((x + 21, y - 17), 18, color=SUN, lw=0))
    cloud(ax, x, y)
    places = [(x - 19, y + 37), (x + 2, y + 43), (x + 23, y + 37)]
    if thunder:
        ax.add_patch(
            Polygon(
                [
                    (x + 5, y + 20),
                    (x - 11, y + 42),
                    (x, y + 42),
                    (x - 5, y + 60),
                    (x + 15, y + 35),
                    (x + 3, y + 35),
                ],
                color=SUN,
                lw=0,
            )
        )
        places = [(x - 23, y + 37), (x + 28, y + 37)]
    if hail:
        ax.scatter(
            *zip(*places), s=70, color=RAIN["light"], edgecolor=RAIN["heavy"], lw=1.2
        )
    elif snow:
        flakes(ax, *zip(*places))
    elif rain:
        heavy = day["level"] == "heavy"
        drops = [
            [(a + 3, b - 8 - 2 * heavy), (a - 3, b + 8 + 2 * heavy)] for a, b in places
        ]
        ax.add_collection(
            LineCollection(
                drops,
                colors=RAIN["heavy" if heavy else "moderate"],
                linewidths=5 if heavy else 3,
                capstyle="round",
            )
        )
    elif fog:
        for n in range(2):
            bar(ax, x - 30 + 8 * n, x + 24 + 8 * n, y + 34 + 14 * n, CLOUD, 6)


def flakes(ax, xs, ys, size=90):
    ax.scatter(xs, ys, s=size, color=SNOW, marker=(6, 2, 0), lw=1.6)


def strip(ax, start, end, y, day, part):
    """What falls in one part of the day: a line, dots when unsure, flakes for snow, grey for nothing."""
    falls = f.falling(day["words"])
    wet = day["level"] or day["rain"] or (falls and "dry" not in day["words"].lower())
    anytime = (
        wet and not day["when"]
    )  # "at some point": unsure for each part, but never shown as dry
    if part not in day["when"] and not anytime:
        return bar(ax, start, end, y, OFF)
    unsure = day["maybe"] or anytime
    if "snow" in falls and "rain" not in falls:
        gap = 40 if unsure else 20
        xs = [start + 5 + gap * n for n in range(int((end - start - 10) / gap) + 1)]
        return flakes(ax, xs, [y] * len(xs), 60)
    color = RAIN[
        day["level"] or ("moderate" if falls & {"thunder", "hail"} else "light")
    ]
    dots(ax, start, end, y, color) if unsure else bar(ax, start, end, y, color)


def arc(x, y, r, start, end):
    """Points on a circle, in degrees. 0 is right, 90 is down."""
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
    """Points where the wind goes. `angle` is where it comes from: 0 is north, 90 is east."""
    a = math.radians(angle)
    dx, dy = -math.sin(a), math.cos(a)
    tip, tail = (x + 11 * dx, y + 11 * dy), (x - 11 * dx, y - 11 * dy)
    sides = [(x + 2 * dx + s * 7 * dy, y + 2 * dy - s * 7 * dx) for s in (1, -1)]
    lines = [[tail, tip], [sides[0], tip, sides[1]]]
    ax.add_collection(LineCollection(lines, colors=color, lw=1.9, capstyle="round"))


def draw(city, text, temps, gusts, winds, path):
    """`temps`, `gusts`, `winds`: {day number: [temperature, strongest gust, its direction] of each part of the day}, from the models."""
    title, days, notes = read(text)
    if not days:
        raise ValueError("no readable day")
    notes = [part for n in notes for part in wrap(n, 66)][:4]
    height = TOP + ROW * len(days) + 44 * len(notes) + LEGEND
    fig = plt.figure(figsize=(W / 100, height / 100), dpi=100, facecolor=BACK)
    ax = fig.add_axes([0, 0, 1, 1], xlim=(0, W), ylim=(height, 0))
    ax.axis("off")

    def write(x, y, words, size, color=INK, ha="left", weight="normal"):
        ax.text(
            x,
            y,
            words,
            fontsize=size,
            color=color,
            ha=ha,
            va="center_baseline",
            weight=weight,
        )

    write(60, 76, city, 36, weight="bold")
    write(60, 142, title, 25, DIM)
    for n, name in enumerate(("0h", "6h", "12h", "18h", "24h")):
        write(LEFT + COLUMN * n, 214, name, 15, DIM, "center")

    for i, d in enumerate(days):
        y = TOP + ROW * i
        ax.add_patch(
            FancyBboxPatch(
                (40, y),
                W - 80,
                ROW - 14,
                boxstyle="round,pad=0,rounding_size=18",
                color=PANEL,
                lw=0,
            )
        )
        write(70, y + 70, d["name"].upper(), 17, DIM)
        write(70, y + 118, d["number"], 31)
        icon(ax, 208, y + 82, d)
        curve = day_curve(d, temps.get(d["number"]))
        for n, part in enumerate(f.PARTS):
            x, end = LEFT + 5 + COLUMN * n, LEFT - 5 + COLUMN * (n + 1)
            if curve:
                ax.add_patch(
                    FancyBboxPatch(
                        (x, y + 18),
                        end - x,
                        44,
                        boxstyle="round,pad=0,rounding_size=10",
                        color=tint(curve[n]),
                        lw=0,
                    )
                )
                write((x + end) / 2, y + 41, f"{curve[n]}°", 21, INK, "center")
            strip(ax, x + 5, end - 5, y + 84, d, part)
        if not curve:  # no hourly data for this day: only what the text says
            ax.add_patch(
                FancyBboxPatch(
                    (LEFT + 5, y + 18),
                    4 * COLUMN - 10,
                    44,
                    boxstyle="round,pad=0,rounding_size=10",
                    color=tint((d["tmin"] + d["tmax"]) / 2),
                    lw=0,
                )
            )
            write(
                LEFT + 2 * COLUMN,
                y + 41,
                f"{d['tmin']}° to {d['tmax']}°",
                21,
                INK,
                "center",
            )
        signs = [*thermometer(LEFT - 28, y + 41), *drops(LEFT - 28, y + 84)]
        if d["gust"] is not None:
            signs += wind(LEFT - 28, y + 122)
            blow = day_gusts(d, gusts.get(d["number"])) or [d["gust"]]
            angles = winds.get(d["number"]) if len(blow) == 4 else None
            for n, g in enumerate(blow):  # one value alone sits in the middle
                x = LEFT + 4 * COLUMN * (n + 0.5) / len(blow)
                color = STRONG if g >= WINDY else DIM
                if angles:
                    if angles[n] is not None:
                        arrow(ax, x - 62, y + 122, angles[n], color)
                    x += 14  # also without an arrow, to keep the numbers aligned
                weight = "bold" if g >= WINDY else "normal"
                write(x, y + 122, f"{g} km/h", 16, color, "center", weight)
        ax.add_collection(LineCollection(signs, colors=DIM, lw=1.7, capstyle="round"))
        for size, width in (
            (19, 48),
            (16, 59),
            (13, 70),
        ):  # smaller only when you wrote more
            lines = wrap(d["words"], width)
            if len(lines) <= {19: 1, 16: 2, 13: 3}[size]:
                break
        for n, words in enumerate(lines[:3]):
            write(
                LEFT + 5,
                y + 165 + 1.5 * size * (n - (len(lines[:3]) - 1) / 2),
                words,
                size,
                DIM if d["words"] == "dry" else INK,
            )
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
        flakes(ax, [870, 890, 910], [y] * 3, 60)
        write(924, y, "snow", 14, DIM)
    write(60, height - 44, "Furcast", 14, weight="bold")
    write(
        230,
        height - 44,
        "Forecast by Lorenzo Furlan, not an official warning. Data: Open-Meteo.com",
        14,
        DIM,
    )
    fig.savefig(path, facecolor=BACK)
    plt.close(fig)
    small = (
        Image
        .open(path)
        .convert("RGB")
        .quantize(256, Image.Quantize.MAXCOVERAGE, kmeans=3)
    )  # 3 times smaller, same colors
    small.save(path, optimize=True)
