"""Charts for the issue: rain hour by hour, and one dot per model for each day. Needs matplotlib."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from PIL import Image  # comes with matplotlib

import forecast as f

INK, SOFT, GRID, NO_DATA = "#191919", "#666666", "#e4e4e4", "#ececec"
RAIN = {"light": "#84b9f3", "moderate": "#257de0", "heavy": "#0e3d7e"}
FAMILIES = [  # (name, start of model id, color), also the left to right order inside a day
    ("ECMWF", ("ecmwf",), "#257de0"),
    ("Météo-France", ("meteofrance",), "#f47230"),
    ("DWD (ICON)", ("dwd",), "#00b894"),
    ("NOAA (GFS)", ("gfs", "ncep"), "#f2a600"),
    ("UK Met Office", ("ukmo",), "#ee7fac"),
    ("Others", ("",), "#8c8c8c"),
]
PANELS = [
    ("tmax", 5),
    ("tmin", 5),
    ("gust", 30),
    ("rain", 5),
]  # (variable, distance from the draft that earns a name)
plt.rcParams.update({
    "font.size": 10,
    "text.color": INK,
    "axes.edgecolor": GRID,
    "xtick.color": SOFT,
    "ytick.color": INK,
})


def clean(ax):
    ax.spines[:].set_visible(False)
    ax.tick_params(length=0)


def save(fig, path):
    fig.savefig(path, dpi=110)
    plt.close(fig)
    Image.open(path).convert("RGB").quantize(64).save(
        path, optimize=True
    )  # about 3 times smaller, the repository keeps them all


def rain_chart(city, data, days, path):
    """One row per model, one column per 3 hours, darker for harder rain. Top: share of votes with rain."""
    first, end = days[0] * 8, (days[-1] + 1) * 8
    models = [
        m
        for m in f.MODELS
        if any(b is not None for b in data["rain3h"].get(m["id"], [])[first:end])
    ]
    fig, (top, ax) = plt.subplots(
        2,
        1,
        figsize=(11, 1.9 + 0.27 * len(models)),
        sharex=True,
        height_ratios=[1.1, 0.27 * len(models)],
        layout="constrained",
    )
    for x in range(first, end):
        yes = total = 0
        for row, m in enumerate(models):
            block = data["rain3h"][m["id"]][x]
            if block is None:
                ax.barh(row, 1, left=x, height=1, color=NO_DATA)
                continue
            weight = m["weight"][f.band(x // 8)]
            total += weight
            if block >= f.BLOCK_WET_MM:
                yes += weight
                peak = max(h or 0 for h in data["rain1h"][m["id"]][x * 3 : x * 3 + 3])
                ax.barh(row, 0.92, left=x + 0.04, height=0.8, color=RAIN[f.level(peak)])
        if total:
            top.bar(x + 0.5, 100 * yes / total, width=0.84, color="#666666")
    for a in (top, ax):
        clean(a)
        for d in range(days[0], days[-1] + 2):
            a.axvline(d * 8, color="#b0b0b0", lw=1)
    top.set(
        ylim=(0, 100),
        yticks=[0, 50, 100],
        yticklabels=["0", "50", "100%"],
        xlim=(first, end),
    )
    top.grid(axis="y", color=GRID, lw=0.8)
    top.set_axisbelow(True)
    top.set_title(
        f"{city['name']} rain timing: share of votes with rain, then each model",
        loc="left",
        fontsize=12,
        weight="bold",
        pad=24,
    )
    for d in days:
        top.text(d * 8 + 4, 108, f.label(data["days"][d]), ha="center", weight="bold")
    ax.set(
        ylim=(len(models) - 0.5, -0.5),
        yticks=range(len(models)),
        yticklabels=[m["name"] for m in models],
    )
    hours = [x for x in range(first, end) if x % 2 == 0 and x % 8]
    ax.set_xticks(hours, [f"{x % 8 * 3}h" for x in hours], fontsize=8)
    keys = [Patch(color=c, label=f"{name} rain") for name, c in RAIN.items()] + [
        Patch(color=NO_DATA, label="no data")
    ]
    fig.legend(handles=keys, loc="outside lower center", ncols=4, frameon=False)
    save(fig, path)


def spread_chart(city, data, days, path):
    """One dot per model and day, bigger with more votes. Black line: the draft."""
    fig, axes = plt.subplots(
        len(PANELS), 1, figsize=(11, 10), sharex=True, layout="constrained"
    )
    for ax, (key, far) in zip(axes, PANELS):
        clean(ax)
        ax.grid(axis="y", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
        ax.set_title(f.VARS[key][1], loc="left", weight="bold")
        for d in days:
            ax.axvline(d + 0.5, color="#b0b0b0", lw=1)
            middle = f.weighted_median(f.votes(data, key, d))
            dots = []
            for m in f.MODELS:
                values = data[key].get(m["id"])
                if not values or values[d] is None:
                    continue
                n = next(
                    i
                    for i, (_, start, _) in enumerate(FAMILIES)
                    if m["id"].startswith(start)
                )
                weight, x, v = m["weight"][f.band(d)], d - 0.35 + 0.14 * n, values[d]
                if weight:
                    ax.scatter(
                        x,
                        v,
                        s=30 + 40 * weight,
                        color=FAMILIES[n][2],
                        edgecolor="white",
                        lw=1,
                        zorder=3,
                    )
                    dots.append((abs(v - middle), v, x, m["name"]))
            if middle is None:
                continue
            ax.hlines(middle, d - 0.45, d + 0.45, color=INK, lw=2, zorder=2)
            distance, v, x, name = max(dots)
            if distance >= far:
                right = x > d
                ax.annotate(
                    name,
                    (x, v),
                    (-7 if right else 7, 0),
                    textcoords="offset points",
                    ha="right" if right else "left",
                    va="center",
                    fontsize=8,
                    color=SOFT,
                )
        ax.margins(y=0.12)
        if key == "rain":  # or 0.2 mm fills the panel in a dry week
            ax.set_ylim(-0.5, max(5, ax.get_ylim()[1]))
    axes[0].set(xlim=(days[0] - 0.5, days[-1] + 0.5))
    axes[0].xaxis.set_ticks_position("top")
    axes[0].set_xticks(
        list(days), [f.label(data["days"][d]) for d in days], weight="bold", color=INK
    )
    keys = [
        Line2D([], [], marker="o", ls="", ms=8, color=c, label=name)
        for name, _, c in FAMILIES
    ]
    keys.append(Line2D([], [], color=INK, lw=2, label="Draft"))
    fig.suptitle(
        f"{city['name']}: every model, each day (bigger dot = more votes)",
        x=0.01,
        ha="left",
        fontsize=12,
        weight="bold",
    )
    fig.legend(handles=keys, loc="outside lower center", ncols=7, frameon=False)
    save(fig, path)


def draw(forecasts, days, stamp):
    """Write the charts of every city to data/charts."""
    folder = f.ROOT / "data" / "charts"
    folder.mkdir(parents=True, exist_ok=True)
    for city, data in forecasts:
        for kind, chart in (("rain", rain_chart), ("spread", spread_chart)):
            chart(city, data, days, folder / f.chart_name(stamp, city, kind))
