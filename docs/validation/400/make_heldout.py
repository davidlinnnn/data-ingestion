"""Draw #400's self-made held-out images and write their gold before any model sees them.

    uv run --no-project --with matplotlib==3.10.3 --with pillow==12.0.0 --with numpy==2.3.4 \
        python docs/validation/400/make_heldout.py

Images go to ~/kp-data/400/heldout/ (outside git, sha256 in heldout/manifest.json); the gold of
each goes to heldout/<name>.json here. Every value is invented.

Charts (kind "axis"): the gold places every point as the rule of #400 says, written from the
rule's text before any answer was seen: a position axis whose tick labels are plain numbers
(years included) keys the point by x; any other axis (times, dates, months, weekdays, quarters,
zero-padded numbers, numbers with a unit) keys it by category exactly as printed, and a point
between two printed ticks by its position written in the same form (09:00 between 08:00 and
12:00). Description images (kind "description") carry the ground truth a judge needs: the
scale bar's text and length, the drawn feature sizes, the peaks' positions.
"""

import hashlib
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: E402

HERE = Path(__file__).parent / "heldout"
OUT = Path.home() / "kp-data/400/heldout"
CJK, MONO = "/System/Library/Fonts/STHeiti Light.ttc", "/System/Library/Fonts/Menlo.ttc"
font_manager.fontManager.addfont(CJK)
plt.rcParams.update({"font.family": "Heiti TC", "axes.unicode_minus": False, "figure.dpi": 100})
RNG = np.random.default_rng(400)


def save_chart(fig, name: str, axis: str, values: list[dict]) -> None:
    fig.tight_layout()
    fig.savefig(OUT / name)
    plt.close(fig)
    gold(name, {"kind": "axis", "axis": axis, "values": values})


def gold(name: str, body: dict) -> None:
    (HERE / f"{Path(name).stem}.json").write_text(
        json.dumps({"image": name, **body}, ensure_ascii=False, indent=1) + "\n"
    )


def walk(n: int, start: float, step: float, digits: int = 0) -> list[float]:
    ys = start + np.cumsum(RNG.normal(0, step, n))
    return [round(float(y), digits) if digits else int(round(float(y))) for y in ys]


def points(series: dict[str, list[float]], labels: list, by_x: bool) -> list[dict]:
    one = len(series) == 1
    return [{"series": None if one else s, "category": None if by_x else str(c),
             "x": float(c) if by_x else None, "value": v}
            for s, ys in series.items() for c, v in zip(labels, ys, strict=True)]  # fmt: skip


def line(name, axis, title, xlabel, ylabel, labels, series, ticks=None, by_x=False, rotate=0):
    """A line chart; ticks (positions into labels) prints only those labels when given."""
    fig, ax = plt.subplots(figsize=(8, 4.2))
    pos = labels if by_x else list(range(len(labels)))
    for s, ys in series.items():
        ax.plot(pos, ys, marker="o", label=s)
    if not by_x:
        shown = ticks if ticks is not None else range(len(labels))
        ax.set_xticks(list(shown), [labels[i] for i in shown], rotation=rotate)
    ax.set(title=title, xlabel=xlabel, ylabel=ylabel)
    ax.grid(alpha=0.3)
    if len(series) > 1:
        ax.legend()
    save_chart(fig, name, axis, points(series, labels, by_x))


def bars(name, axis, title, xlabel, ylabel, labels, series, annotate=False, by_x=False):
    fig, ax = plt.subplots(figsize=(8, 4.2))
    width = 0.8 / len(series)
    for k, (s, ys) in enumerate(series.items()):
        base = labels if by_x else range(len(labels))
        drawn = ax.bar([p + (k - (len(series) - 1) / 2) * width for p in base], ys, width, label=s)
        if annotate:
            ax.bar_label(drawn, fontsize=8)
    ax.set_xticks(labels if by_x else range(len(labels)), [str(c) for c in labels])
    ax.set(title=title, xlabel=xlabel, ylabel=ylabel)
    ax.grid(axis="y", alpha=0.3)
    if len(series) > 1:
        ax.legend()
    save_chart(fig, name, axis, points(series, labels, by_x))


def charts() -> None:
    line("t-3h.png", "time", "Chamber pressure, 24 h", "Time", "Pressure (mTorr)",
         [f"{h:02d}:00" for h in range(0, 24, 3)], {"Pressure": walk(8, 42, 3)})
    hours = [f"{h:02d}:00" for h in range(8, 21)]
    line("t-between.png", "time, points between ticks", "機台稼動率 (每小時)", "時刻", "稼動率 (%)",
         hours, {"Tool A": walk(13, 70, 4), "Tool B": walk(13, 60, 4)}, ticks=range(0, 13, 4))
    bars("t-minutes.png", "time", "Wafers in and out per 15 min", "Time", "Wafers",
         ["14:00", "14:15", "14:30", "14:45", "15:00"],
         {"In": walk(5, 30, 4), "Out": walk(5, 28, 4)})
    line("d-iso.png", "date", "Daily particle adders", "Date", "Adders",
         [f"2025-03-{d:02d}" for d in range(1, 8)], {"Adders": walk(7, 12, 3)}, rotate=30)
    days = [f"03/{d:02d}" for d in range(2, 13)]
    line("d-between.png", "date, points between ticks", "每日良率", "日期", "良率 (%)",
         days, {"良率": walk(11, 94, 0.8, 1)}, ticks=range(0, 11, 2))
    bars("m-en.png", "month", "Monthly PM hours", "Month", "Hours",
         ["Jan", "Feb", "Mar", "Apr", "May", "Jun"], {"2024": walk(6, 40, 5), "2025": walk(6, 36, 5)})
    line("m-zh.png", "month", "月出貨量", "月份", "片數 (千)",
         [f"{m}月" for m in range(1, 13)], {"出貨量": walk(12, 52, 4)})
    bars("w-days.png", "weekday", "Alarms by weekday", "Day", "Alarms",
         ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], {"Alarms": walk(7, 25, 5)}, annotate=True)
    bars("q-quarters.png", "quarter", "Quarterly scrap rate", "Quarter", "Scrap (ppm)",
         ["Q1 2024", "Q2 2024", "Q3 2024", "Q4 2024", "Q1 2025", "Q2 2025"], {"Scrap": walk(6, 310, 25)})
    line("y-line.png", "year (numeric)", "Installed tools per year", "Year", "Tools",
         list(range(2016, 2026)), {"Tools": walk(10, 120, 9)}, by_x=True)
    bars("y-bars.png", "year (numeric)", "年度能耗", "年份", "能耗 (GWh)",
         list(range(2019, 2025)), {"能耗": walk(6, 80, 6)}, by_x=True)
    secs = list(range(0, 35, 5))
    line("u-seconds.png", "unit suffix", "Chuck temperature after load", "Elapsed", "Temperature (°C)",
         [f"{s} s" for s in secs], {"Temperature": walk(7, 60, 2, 1)})
    line("u-nm.png", "unit suffix", "Etch bias by target CD", "Target CD", "Bias (nm)",
         [f"{c} nm" for c in range(10, 70, 10)], {"Recipe A": walk(6, 2.0, 0.4, 2), "Recipe B": walk(6, 1.2, 0.4, 2)})
    bars("z-hours.png", "zero-padded number", "Lots started per hour", "Hour", "Lots",
         ["07", "08", "09", "10", "11", "12"], {"Lots": walk(6, 18, 3)})
    line("n-plain.png", "numeric", "Deposition rate vs RF power", "RF power (W)", "Rate (nm/min)",
         list(range(100, 700, 100)), {"Rate": walk(6, 30, 3, 1)}, by_x=True)


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(MONO, size)


def micrograph(name: str, kind: str, scale_nm: int, bar_px: int, seed: int) -> None:
    """A synthetic SEM image with an information bar and a scale bar of bar_px for scale_nm."""
    rng = np.random.default_rng(seed)
    w, h = 960, 660
    yy, xx = np.mgrid[0:h, 0:w]
    img = np.full((h, w), 60.0)
    truth: dict = {}
    if kind == "holes":
        pitch, radius = 96, 27  # px
        for cy in range(48, h, pitch):
            for cx in range(48 + (cy // pitch % 2) * pitch // 2, w, pitch):
                r = radius + rng.normal(0, 1.5)
                img[(xx - cx) ** 2 + (yy - cy) ** 2 < r**2] = 25
                ring = np.abs(np.hypot(xx - cx, yy - cy) - r) < 3
                img[ring] = 200
        nm = scale_nm / bar_px
        truth = {"hole_diameter_nm": round(2 * radius * nm), "pitch_nm": round(pitch * nm),
                 "pattern": "staggered array of round contact holes"}  # fmt: skip
    else:
        sizes = []
        for _ in range(70):
            cx, cy, r = rng.integers(0, w), rng.integers(0, h), rng.uniform(12, 48)
            img += 110 * np.exp(-(((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * (r / 1.6) ** 2)))
            sizes.append(r)
        nm = scale_nm / bar_px
        truth = {"particle_diameter_nm_range": [round(24 * nm), round(96 * nm)],
                 "pattern": "scattered round particles of mixed sizes"}  # fmt: skip
    pic = Image.fromarray(np.clip(img + rng.normal(0, 18, img.shape), 0, 255).astype("uint8"))
    pic = pic.filter(ImageFilter.GaussianBlur(1.6)).convert("RGB")
    canvas = Image.new("RGB", (w, h + 56), "black")
    canvas.paste(pic, (0, 0))
    d = ImageDraw.Draw(canvas)
    d.text((14, h + 18), "SE  3.0 kV  WD 5.1 mm  x60.0k", font=font(18), fill="white")
    text = f"{scale_nm} nm" if scale_nm < 1000 else f"{scale_nm // 1000} µm"
    d.rectangle([w - 40 - bar_px, h + 36, w - 40, h + 42], fill="white")
    d.text((w - 40 - bar_px, h + 8), text, font=font(18), fill="white")
    canvas.save(OUT / name, quality=90)
    gold(name, {"kind": "description", "scale_bar": {"text": text, "length_px": bar_px,
                                                     "image_width_px": w}, "truth": truth})  # fmt: skip


def peak_charts() -> None:
    t = np.linspace(0, 60, 241)
    temp = 25 + 387 * np.exp(-(((t - 23) / 6.5) ** 2))
    fig, ax = plt.subplots(figsize=(8, 4.2))
    ax.plot(t, temp)
    ax.set(title="Wafer temperature during anneal", xlabel="Time (min)", ylabel="Temperature (°C)")
    ax.set_xticks(range(0, 70, 10))
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(OUT / "p-single.png")
    plt.close(fig)
    gold("p-single.png", {"kind": "description", "truth": {
        "peak": {"x_min": 23, "y_c": 412}, "x_ticks": "0 to 60 every 10", "baseline_c": 25}})

    wl = np.linspace(400, 700, 601)
    spec = 0.9 * np.exp(-(((wl - 468) / 12) ** 2)) + 0.55 * np.exp(-(((wl - 612) / 18) ** 2)) + 0.05
    fig, ax = plt.subplots(figsize=(8, 4.2))
    ax.plot(wl, spec, color="#2f6fb2")
    ax.set(title="Plasma emission spectrum", xlabel="Wavelength (nm)", ylabel="Intensity (a.u.)")
    ax.set_xticks(range(400, 750, 50))
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(OUT / "p-spectrum.png")
    plt.close(fig)
    gold("p-spectrum.png", {"kind": "description", "truth": {
        "peaks": [{"x_nm": 468, "y": 0.95}, {"x_nm": 612, "y": 0.60}], "x_ticks": "400 to 700 every 50"}})

    minutes = np.arange(0, 361, 5)  # 10:00 to 16:00
    cpu = 35 + 50 * np.exp(-(((minutes - 200) / 30) ** 2)) + RNG.normal(0, 2, minutes.size)
    req = 400 + 900 * np.exp(-(((minutes - 100) / 25) ** 2)) + RNG.normal(0, 20, minutes.size)
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.6))
    for ax, ys, title in ((axes[0], cpu, "CPU %"), (axes[1], req, "Requests/s")):
        ax.plot(minutes, ys, color="#e07b39" if title == "CPU %" else "#2e8b57")
        ax.set_xticks(range(0, 361, 120), ["10:00", "12:00", "14:00", "16:00"])
        ax.set_title(title)
        ax.grid(alpha=0.3)
    fig.suptitle("mes-api — last 6 h")
    fig.tight_layout()
    fig.savefig(OUT / "p-dash.png")
    plt.close(fig)
    gold("p-dash.png", {"kind": "description", "truth": {
        "CPU %": {"peak_at": "13:20", "peak": 85}, "Requests/s": {"peak_at": "11:40", "peak": 1300},
        "x_ticks": "10:00 to 16:00 every 2 h"}})


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    HERE.mkdir(parents=True, exist_ok=True)
    charts()
    micrograph("s-holes.jpg", "holes", 200, 160, 401)
    micrograph("s-particles.jpg", "particles", 1000, 240, 402)
    peak_charts()
    manifest = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(OUT.iterdir())}
    (HERE / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(json.dumps({"images": len(manifest)}))


if __name__ == "__main__":
    main()
