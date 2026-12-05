# ruff: noqa: B905, F841  (kept as the collector ran it: its output hashes are in heldout.json)
"""Draw the self-made held-out images (fictional values only) into staging/<batch>/ and staging/selfmade.json.

Run: uv run --with matplotlib --with pillow --with numpy python draw.py
Every image has its own fixed seed (crc32 of its function name), so reruns give identical pixels.
"""
import json
import math
import zlib
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib import font_manager
from matplotlib.patches import Circle, Ellipse, FancyArrowPatch, FancyBboxPatch, Polygon, Rectangle
from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parent / "staging"
FONT = font_manager.findfont("DejaVu Sans")
MONO = font_manager.findfont("DejaVu Sans Mono")
REG = []


def item(batch, expected, boundary, what):
    def deco(fn):
        REG.append((batch, fn.__name__, expected, boundary, what, fn))
        return fn

    return deco


# ---------------------------------------------------------------- helpers

def sem_array(rng, kind, w=1024, h=704):
    """Synthetic SEM-like grey image in [0,1]: line/space resist or contact holes, with edge glow and shot noise."""
    yy, xx = np.mgrid[0:h, 0:w].astype(float)
    if kind == "lines":
        pitch = 72.0
        e = np.convolve(rng.normal(0, 3.0, h + 40), np.ones(15) / 15, "same")[20:20 + h]
        mask = ((xx + e[:, None] * 2.5) % pitch) < pitch * 0.46
    else:
        pitch = 90.0
        cx = np.round(xx / pitch) * pitch
        cy = np.round(yy / pitch) * pitch
        rad = 26 + rng.normal(0, 1.8, (int(h / pitch) + 2, int(w / pitch) + 2))
        r_here = rad[(cy / pitch).astype(int), (cx / pitch).astype(int)]
        mask = np.hypot(xx - cx, yy - cy) > r_here
    img = Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(2.5))
    m = np.asarray(img, float) / 255
    gy, gx = np.gradient(m)
    edge = np.hypot(gx, gy)
    edge = edge / edge.max()
    a = 0.18 + 0.30 * m + 0.75 * edge
    a += rng.normal(0, 0.09, a.shape)
    a = np.asarray(Image.fromarray(np.clip(a * 255, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.8)), float) / 255
    return np.clip(a, 0, 1)


def sem_with_bar(rng, kind, fields, scale_label, scale_px, mark=((300, 330), (334, 330), "33.1 nm")):
    a = sem_array(rng, kind)
    h, w = a.shape
    im = Image.fromarray((a * 255).astype(np.uint8)).convert("RGB")
    canvas = Image.new("RGB", (w, h + 64), "black")
    canvas.paste(im, (0, 0))
    d = ImageDraw.Draw(canvas)
    f = ImageFont.truetype(FONT, 17)
    x = 12
    for k, v in fields:
        d.text((x, h + 8), k, font=f, fill=(200, 200, 200))
        d.text((x, h + 34), v, font=f, fill="white")
        x += max(d.textlength(k, font=f), d.textlength(v, font=f)) + 26
    d.rectangle([w - scale_px - 30, h + 12, w - 16, h + 52], outline="white")
    d.line([w - scale_px - 22, h + 42, w - 24, h + 42], fill="white", width=4)
    d.text((w - scale_px - 22, h + 14), scale_label, font=f, fill="white")
    # overlaid measurement marks
    (mx0, my), (mx1, _), label = mark
    d.line([mx0, my, mx1, my], fill=(255, 220, 0), width=2)
    d.text((mx0 - 8, my - 30), label, font=f, fill=(255, 220, 0))
    return canvas


def new_ax(figsize=(10, 6.5)):
    fig, ax = plt.subplots(figsize=figsize)
    return fig, ax


def dies(r, w, h, excl=3.0):
    out = []
    n = int(r / min(w, h)) + 2
    for i in range(-n, n + 1):
        for j in range(-n, n + 1):
            x0, y0 = i * w - w / 2, j * h - h / 2
            if all(math.hypot(x, y) <= r - excl for x in (x0, x0 + w) for y in (y0, y0 + h)):
                out.append((x0, y0))
    return out


def wafer_outline(ax, r, color="black", lw=1.5):
    t = np.linspace(-math.pi / 2 + 0.03, 3 * math.pi / 2 - 0.03, 400)
    xs, ys = r * np.cos(t), r * np.sin(t)
    ax.plot(np.r_[xs, 0, xs[0]], np.r_[ys, -r + 4, ys[0]], color=color, lw=lw)
    ax.set_aspect("equal")
    ax.set_xlim(-r * 1.08, r * 1.08)
    ax.set_ylim(-r * 1.08, r * 1.08)
    ax.axis("off")


def screen(title, menus, size=(12, 7.5), theme="light", taskbar=True, toolbar=True, style="win"):
    """Draw a captured-desktop frame. style "win": bottom taskbar, buttons right; "mac": top bar, traffic lights left."""
    W, H = size[0] * 100, size[1] * 100
    fig = plt.figure(figsize=size)
    bg = fig.add_axes([0, 0, 1, 1])
    bg.set_xlim(0, W)
    bg.set_ylim(H, 0)
    bg.axis("off")
    win, bar, txt = ("#f3f3f3", "#dde2e8", "black") if theme == "light" else ("#1e2329", "#2c333b", "#e6e6e6")
    mac = style == "mac"
    if mac:
        taskbar = False
        bar = "#e8e6e3" if theme == "light" else "#3a3a3c"
        bg.add_patch(Rectangle((0, 0), W, H, color="#7a6a58"))
        bg.add_patch(Rectangle((0, 0), W, 24, color="#efefef"))
        bg.text(14, 12, "●  Finder   File   Edit   View   Window", va="center", fontsize=8.5)
        bg.text(W - 14, 12, "Tue 09:47", ha="right", va="center", fontsize=8.5)
        x0, y0, x1, y1 = 40, 40, W - 40, H - 22
    else:
        bg.add_patch(Rectangle((0, 0), W, H, color="#3a6f96"))
        x0, y0, x1, y1 = 18, 14, W - 18, H - (44 if taskbar else 14)
    bg.add_patch(FancyBboxPatch((x0, y0), x1 - x0, y1 - y0, boxstyle="round,pad=0,rounding_size=%d" % (10 if mac else 0),
                                fc=win, ec="#444", lw=1))
    bg.add_patch(Rectangle((x0 + (1 if mac else 0), y0 + (1 if mac else 0)), x1 - x0 - (2 if mac else 0), 30, color=bar))
    if mac:
        bg.text((x0 + x1) / 2, y0 + 15, title, ha="center", va="center", fontsize=10, color=txt)
        for k, c in enumerate(("#ff5f57", "#febc2e", "#28c840")):
            bg.add_patch(Circle((x0 + 20 + 22 * k, y0 + 15), 6.5, color=c))
    else:
        bg.text(x0 + 12, y0 + 15, title, va="center", fontsize=10, color=txt)
        for k, g in enumerate(["✕", "☐", "—"]):
            bx = x1 - 30 - 42 * k
            if k == 0:
                bg.add_patch(Rectangle((bx - 15, y0), 42, 30, color="#c94040"))
            bg.text(bx + 6, y0 + 15, g, ha="center", va="center", fontsize=11, color="white" if k == 0 else txt)
    y = y0 + 30
    if menus:
        bg.add_patch(Rectangle((x0, y), x1 - x0, 24, color=win))
        mx = x0 + 10
        for m in menus:
            bg.text(mx, y + 12, m, va="center", fontsize=9, color=txt)
            mx += 8 * len(m) + 20
        y += 24
    if toolbar:
        for i in range(14 if not mac else 9):
            if mac:
                bg.add_patch(Circle((x0 + 24 + i * 34, y + 16), 10, fc="#d0d0d0", ec="#999", lw=0.6))
            else:
                bg.add_patch(FancyBboxPatch((x0 + 10 + i * 32, y + 5), 22, 22, boxstyle="round,pad=1",
                                            fc=["#7aa6d6", "#9ccf8f", "#e6c36a", "#c9c9c9"][i % 4], ec="#666", lw=0.6))
        y += 34
    bg.add_patch(Rectangle((x0, y1 - 24), x1 - x0, 24, color=bar))
    if taskbar:
        bg.add_patch(Rectangle((0, H - 38), W, 38, color="#202020"))
        bg.add_patch(Rectangle((10, H - 32), 26, 26, color="#4a90d9"))
        for i in range(4):
            bg.add_patch(Rectangle((60 + 44 * i, H - 31), 30, 24, color="#555"))
        bg.text(W - 20, H - 19, "14:32\n2026-03-11", ha="right", va="center", fontsize=8, color="white")
    content = (x0 + 6, y + 4, x1 - 6, y1 - 28)
    return fig, bg, content, (x0, y0, x1, y1), txt


def box_to_rect(fig, box):
    W, H = fig.get_size_inches() * 100
    x0, y0, x1, y1 = box
    return [x0 / W, 1 - y1 / H, (x1 - x0) / W, (y1 - y0) / H]


def grid_table(ax, header, rows, widths, x0=0.03, y0=0.12, rowh=0.065, fs=9, zebra=None,
               header_bg="#d9e1ea", lines="#888", bold_cells=()):
    ax.set_xlim(0, 1)
    ax.set_ylim(1, 0)
    ax.axis("off")
    xs = np.concatenate([[x0], x0 + np.cumsum(widths)])
    allrows = [header] + rows
    for r, row in enumerate(allrows):
        y = y0 + r * rowh
        c = header_bg if r == 0 else (zebra if zebra and r % 2 == 0 else None)
        if c:
            ax.add_patch(Rectangle((x0, y), xs[-1] - x0, rowh, color=c, lw=0))
        for k, v in enumerate(row):
            ax.text(xs[k] + 0.007, y + rowh / 2, str(v), va="center", fontsize=fs,
                    weight="bold" if r == 0 or (r, k) in bold_cells else "normal")
    if lines:
        for r in range(len(allrows) + 1):
            ax.plot([x0, xs[-1]], [y0 + r * rowh] * 2, color=lines, lw=0.8)
        for x in xs:
            ax.plot([x, x], [y0, y0 + len(allrows) * rowh], color=lines, lw=0.8)
    return xs


def booktabs(ax, header, rows, widths, x0=0.05, y0=0.15, rowh=0.07, fs=10, bold_cells=()):
    xs = grid_table(ax, header, rows, widths, x0, y0, rowh, fs, header_bg=None, lines=None, bold_cells=bold_cells)
    n = len(rows) + 1
    for y, lw in ((y0, 1.6), (y0 + rowh, 0.8), (y0 + n * rowh, 1.6)):
        ax.plot([x0, xs[-1]], [y, y], color="black", lw=lw)


def node(ax, x, y, text, w=0.16, h=0.08, fc="#e8f0fa", ec="#2b4c7e", shape="box", fs=9):
    if shape == "diamond":
        ax.add_patch(Polygon([(x, y - h), (x + w / 2, y), (x, y + h), (x - w / 2, y)], fc=fc, ec=ec, lw=1.3))
    elif shape == "round":
        ax.add_patch(FancyBboxPatch((x - w / 2, y - h / 2), w, h, boxstyle="round,pad=0.01,rounding_size=0.04",
                                    fc=fc, ec=ec, lw=1.3))
    else:
        ax.add_patch(Rectangle((x - w / 2, y - h / 2), w, h, fc=fc, ec=ec, lw=1.3))
    ax.text(x, y, text, ha="center", va="center", fontsize=fs)


def arrow(ax, p, q, text=None, color="#333", rad=0.0):
    ax.add_patch(FancyArrowPatch(p, q, arrowstyle="-|>", mutation_scale=14, color=color, lw=1.3,
                                 connectionstyle=f"arc3,rad={rad}"))
    if text:
        ax.text((p[0] + q[0]) / 2 + 0.01, (p[1] + q[1]) / 2 + 0.01, text, fontsize=8, color="#444")


def canvas(figsize=(11, 7)):
    fig = plt.figure(figsize=figsize)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    return fig, ax


def terminal_lines(ax, lines, x0, y0, dy, color="#d0d0d0", fs=9):
    for i, ln in enumerate(lines):
        c = "#7fd27f" if ln.startswith("$") or ln.startswith("ops@") else ("#f08080" if "ERROR" in ln or "FAIL" in ln else color)
        ax.text(x0, y0 + i * dy, ln, family="monospace", fontsize=fs, color=c, va="top")


# ---------------------------------------------------------------- batch A

@item("a", "chart", None, "SPC X-bar control chart of gate CD over 50 lots with UCL/CL/LCL and out-of-control points")
def a_spc(rng):
    fig, ax = new_ax((11, 5.5))
    x = np.arange(1, 51)
    y = 45 + rng.normal(0, 0.35, 50)
    y[[17, 38]] += [1.4, -1.3]
    ax.plot(x, y, "-o", ms=4, color="#1f5a99")
    for v, s, c in ((46.05, "UCL 46.05", "#c0392b"), (45.0, "CL 45.00", "#2e7d32"), (43.95, "LCL 43.95", "#c0392b")):
        ax.axhline(v, ls="--" if s[0] != "C" else "-", color=c, lw=1)
        ax.text(50.8, v + 0.04, s, va="bottom", fontsize=8, color=c)
    bad = np.abs(y - 45) > 1.05
    ax.plot(x[bad], y[bad], "o", ms=9, mfc="none", mec="red", mew=2)
    ax.set_xlabel("Lot sequence")
    ax.set_ylabel("Gate CD mean (nm)")
    ax.set_title("ETCH-04  Poly gate CD  X-bar chart (n=5)", loc="left", fontsize=11)
    ax.set_xlim(0, 57)
    ax.grid(alpha=0.3)
    return fig


@item("a", "chart", None, "Pareto chart of defect types with cumulative percentage line")
def a_pareto(rng):
    fig, ax = new_ax((9, 6))
    cats = ["Particle", "Scratch", "Residue", "Bridging", "Void", "Pattern\ncollapse", "Other"]
    v = np.array([412, 236, 151, 88, 54, 31, 19])
    ax.bar(cats, v, color="#5b8db8")
    ax2 = ax.twinx()
    ax2.plot(cats, np.cumsum(v) / v.sum() * 100, "-o", color="#d9822b")
    ax2.set_ylim(0, 105)
    ax2.set_ylabel("Cumulative %")
    ax.set_ylabel("Defect count (week 09)")
    for i, n in enumerate(v):
        ax.text(i, n + 6, str(n), ha="center", fontsize=8)
    ax.set_title("Defect Pareto - CMP module", fontsize=12)
    return fig


@item("a", "chart", 6, "dashboard-style composite: one large tool-utilisation area chart dominates, small legend box and small KPI strip")
def a_dash(rng):
    fig = plt.figure(figsize=(12, 7))
    fig.patch.set_facecolor("#f4f6f9")
    fig.text(0.03, 0.95, "Litho bay utilisation - last 30 days", fontsize=14, weight="bold")
    for i, (k, v) in enumerate((("Avg util.", "81.4%"), ("Down events", "7"), ("MTTR", "2.6 h"))):
        fig.text(0.55 + i * 0.14, 0.95, k, fontsize=8, color="#666")
        fig.text(0.55 + i * 0.14, 0.915, v, fontsize=11, weight="bold")
    ax = fig.add_axes([0.06, 0.08, 0.72, 0.78])
    d = np.arange(30)
    series = [np.clip(0.27 + 0.04 * np.sin(d / 4 + k) + rng.normal(0, 0.02, 30), 0.05, 0.5) for k in range(3)]
    cols = ["#3b6ea8", "#7fb3d5", "#c7d9e8"]
    ax.stackplot(d, *series, colors=cols)
    ax.set_xlim(0, 29)
    ax.set_ylabel("Fraction of time")
    ax.set_xlabel("Day")
    ax.grid(alpha=0.3)
    lg = fig.add_axes([0.81, 0.62, 0.16, 0.2])
    lg.axis("off")
    lg.add_patch(Rectangle((0, 0), 1, 1, fc="white", ec="#bbb", transform=lg.transAxes))
    for i, (c, t) in enumerate(zip(cols, ("Productive", "Standby", "Engineering"))):
        lg.add_patch(Rectangle((0.08, 0.72 - i * 0.28), 0.15, 0.16, color=c, transform=lg.transAxes))
        lg.text(0.3, 0.8 - i * 0.28, t, fontsize=9, va="center", transform=lg.transAxes)
    return fig


@item("a", "chart", "1-chart", "heat map of defect counts, chamber (rows) by work week (columns), with the count printed in each cell")
def a_heat_cat(rng):
    fig, ax = new_ax((11, 5))
    rows = [f"CH-{c}" for c in "ABCDEF"]
    cols = [f"WW{w:02d}" for w in range(1, 13)]
    z = rng.poisson(6, (6, 12)) + np.outer([0, 3, 0, 8, 1, 0], np.linspace(0, 1, 12)).astype(int)
    im = ax.imshow(z, cmap="YlOrRd", aspect="auto")
    ax.set_xticks(range(12), cols)
    ax.set_yticks(range(6), rows)
    for i in range(6):
        for j in range(12):
            ax.text(j, i, z[i, j], ha="center", va="center", fontsize=8)
    fig.colorbar(im, ax=ax, label="Defects / wafer")
    ax.set_title("Post-etch defect density by chamber and week")
    return fig


@item("a", "chart", None, "box plot of critical dimension by chamber with spec limits")
def a_box(rng):
    fig, ax = new_ax((8, 6))
    data = [rng.normal(32 + d, s, 60) for d, s in ((0, .4), (.3, .5), (-.2, .35), (.8, .7))]
    ax.boxplot(data, tick_labels=["PM1", "PM2", "PM3", "PM4"], patch_artist=True,
               boxprops=dict(facecolor="#cfe0c3"))
    ax.axhline(34, color="r", ls=":")
    ax.axhline(30, color="r", ls=":")
    ax.set_ylabel("Trench CD (nm)")
    ax.set_title("CD distribution by process module")
    return fig


@item("a", "map", "1-map", "wafer heat map of film thickness interpolated over a 300 mm wafer outline with notch and 49 measurement sites")
def a_wafer_heat(rng):
    fig, ax = new_ax((8, 7.5))
    r = 150
    g = np.linspace(-r, r, 300)
    X, Y = np.meshgrid(g, g)
    Z = 1000 + 12 * (np.hypot(X, Y) / r) ** 2 - 4 * X / r + rng.normal(0, 0.5, X.shape)
    Z = np.ma.masked_where(np.hypot(X, Y) > r, Z)
    im = ax.imshow(Z, extent=[-r, r, -r, r], origin="lower", cmap="viridis")
    wafer_outline(ax, r)
    pts = [(0, 0)] + [(rr * math.cos(t), rr * math.sin(t)) for rr, n in ((50, 8), (100, 16), (140, 24))
                      for t in np.linspace(0, 2 * math.pi, n, endpoint=False)]
    ax.plot(*zip(*pts), "k+", ms=6)
    fig.colorbar(im, ax=ax, shrink=0.8, label="Thickness (Å)")
    ax.set_title("Oxide thickness map  lot LT2611-07  slot 13\nmean 1004.9  range 18.2  1σ 0.41%", fontsize=10)
    return fig


@item("a", "map", 7, "200 mm wafer map whose dies each carry a printed threshold-voltage value, coloured by value")
def a_wafer_values(rng):
    fig, ax = new_ax((9, 9))
    r, w, h = 100, 18, 16
    cmap = plt.get_cmap("coolwarm")
    for x0, y0 in dies(r, w, h):
        v = 412 + 0.15 * math.hypot(x0, y0) + rng.normal(0, 3)
        ax.add_patch(Rectangle((x0, y0), w, h, fc=cmap((v - 405) / 35), ec="#333", lw=0.6))
        ax.text(x0 + w / 2, y0 + h / 2, f"{v:.0f}", ha="center", va="center", fontsize=8)
    wafer_outline(ax, r)
    ax.set_title("Vt (mV) per die - WAT site map, wafer 07", fontsize=11)
    return fig


@item("a", "map", "1-map", "fab floor plan with bays and tools, overlaid with an airborne particle-count heat map")
def a_floor_heat(rng):
    fig, ax = new_ax((12, 7))
    g = np.linspace(0, 60, 240), np.linspace(0, 32, 128)
    X, Y = np.meshgrid(*g)
    Z = 40 * np.exp(-((X - 42) ** 2 + (Y - 9) ** 2) / 40) + 15 * np.exp(-((X - 12) ** 2 + (Y - 24) ** 2) / 60) + 3
    im = ax.imshow(Z, extent=[0, 60, 0, 32], origin="lower", cmap="inferno_r", alpha=0.65)
    ax.add_patch(Rectangle((0, 0), 60, 32, fill=False, lw=3))
    ax.add_patch(Rectangle((0, 14), 60, 4, fc="#eeeeee", ec="k", lw=1.5, alpha=0.8))
    ax.text(30, 16, "Main corridor", ha="center", va="center", fontsize=9)
    names = ["Bay 01 Litho", "Bay 02 Etch", "Bay 03 Diffusion", "Bay 04 Thin film", "Bay 05 CMP", "Bay 06 Metrology"]
    for i, nm in enumerate(names):
        x, y = (i % 3) * 20, 0 if i < 3 else 18
        ax.add_patch(Rectangle((x, y), 20, 14, fill=False, lw=2))
        ax.text(x + 1, y + 12.6, nm, fontsize=8, weight="bold")
        for k in range(4):
            ax.add_patch(Rectangle((x + 2 + k * 4.4, y + 3), 3, 5, fc="#bbbbbb", ec="k", lw=0.6, alpha=0.9))
    fig.colorbar(im, ax=ax, label="Particles ≥0.1 µm per ft³", shrink=0.8)
    ax.set_xlim(-1, 61)
    ax.set_ylim(-1, 33)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_title("Cleanroom particle survey - Level 2")
    return fig


@item("a", "map", None, "wafer bin map with dies coloured by test bin and a bin legend")
def a_binmap(rng):
    fig, ax = new_ax((9, 8))
    r, w, h = 150, 9, 11
    cols = {1: "#4caf50", 2: "#ffeb3b", 5: "#ff9800", 7: "#e53935", 9: "#7e57c2"}
    for x0, y0 in dies(r, w, h):
        d = math.hypot(x0, y0) / r
        b = 1 if rng.random() > 0.08 + 0.4 * d ** 4 else int(rng.choice([2, 5, 7, 9]))
        if 40 < x0 < 80 and -30 < y0 < 10 and rng.random() < 0.7:
            b = 7
        ax.add_patch(Rectangle((x0, y0), w, h, fc=cols[b], ec="white", lw=0.3))
    wafer_outline(ax, r)
    for i, (b, c) in enumerate(cols.items()):
        ax.add_patch(Rectangle((-160, -150 + i * 12), 8, 8, color=c, clip_on=False))
        ax.text(-148, -146 + i * 12, f"Bin {b}", fontsize=8, va="center")
    ax.set_title("Sort bin map  LT2604-11 W03  yield 86.2%")
    return fig


@item("a", "diagram", None, "front-end process flow of nine steps from wafer clean to metrology, drawn as boxes and arrows in two rows")
def a_flow(rng):
    fig, ax = canvas((12, 5))
    steps = ["Wafer clean", "Thermal\noxidation", "Photoresist\ncoat", "Exposure", "Develop", "Dry etch",
             "Ion implant", "Anneal", "Metrology"]
    pos = [(0.1 + 0.2 * i, 0.7) for i in range(5)] + [(0.9 - 0.2 * i, 0.3) for i in range(4)]
    for (x, y), s in zip(pos, steps):
        node(ax, x, y, s, w=0.14, h=0.18, shape="round", fc="#eef5e9", ec="#3d7a2e")
    for p, q in zip(pos, pos[1:]):
        if p[1] == q[1]:
            arrow(ax, (p[0] + (0.07 if q[0] > p[0] else -0.07), p[1]), (q[0] - (0.07 if q[0] > p[0] else -0.07), q[1]))
        else:
            arrow(ax, (p[0], p[1] - 0.09), (q[0], q[1] + 0.09))
    ax.text(0.03, 0.95, "SOP-FE-012  Front-end module flow (rev C)", fontsize=11, weight="bold")
    return fig


@item("a", "diagram", 6, "out-of-control response flowchart with decision diamonds and a small SEM thumbnail of a reference defect")
def a_flow_thumb(rng):
    fig, ax = canvas((11, 8))
    node(ax, 0.35, 0.92, "SPC alarm\nreceived", shape="round", fc="#fde9d9")
    node(ax, 0.35, 0.75, "Rule 1\nviolation?", shape="diamond", w=0.2, h=0.08)
    node(ax, 0.35, 0.56, "Hold lot\nnotify process eng.", w=0.2)
    node(ax, 0.35, 0.38, "Defect matches\nreference?", shape="diamond", w=0.22, h=0.09)
    node(ax, 0.35, 0.18, "Open tool-down\nticket", w=0.2)
    node(ax, 0.72, 0.75, "Log and\ncontinue", w=0.16, shape="round")
    node(ax, 0.72, 0.38, "Send to\nreview board", w=0.18)
    arrow(ax, (0.35, 0.88), (0.35, 0.79))
    arrow(ax, (0.35, 0.71), (0.35, 0.60), "yes")
    arrow(ax, (0.45, 0.75), (0.64, 0.75), "no")
    arrow(ax, (0.35, 0.52), (0.35, 0.47))
    arrow(ax, (0.35, 0.29), (0.35, 0.22), "yes")
    arrow(ax, (0.46, 0.38), (0.63, 0.38), "no")
    ax.plot([0.47, 0.6], [0.36, 0.30], ":", color="#777")
    t = fig.add_axes([0.6, 0.12, 0.17, 0.17])
    t.imshow(sem_array(rng, "lines", 256, 200), cmap="gray")
    t.set_xticks([])
    t.set_yticks([])
    ax.text(0.6, 0.1, "Ref. image: line bridging", fontsize=8)
    ax.text(0.02, 0.97, "OCAP-ETCH-07", fontsize=10, weight="bold")
    return fig


@item("a", "diagram", None, "labelled schematic cross-section of a planar transistor: substrate, isolation, gate stack, spacers, contacts and metal")
def a_xsec(rng):
    fig, ax = canvas((11, 6.5))
    L = [(0.05, 0.1, 0.9, 0.3, "#c9b38a", "p-type Si substrate"),
         (0.05, 0.4, 0.12, 0.12, "#bcd4e6", "STI"), (0.83, 0.4, 0.12, 0.12, "#bcd4e6", "STI"),
         (0.2, 0.36, 0.18, 0.06, "#e8a0a0", "n+ source"), (0.62, 0.36, 0.18, 0.06, "#e8a0a0", "n+ drain"),
         (0.43, 0.42, 0.14, 0.02, "#666666", ""), (0.43, 0.44, 0.14, 0.12, "#7a9e7e", "poly gate"),
         (0.40, 0.42, 0.03, 0.14, "#d0d0d0", ""), (0.57, 0.42, 0.03, 0.14, "#d0d0d0", ""),
         (0.05, 0.52, 0.9, 0.16, "#e9e3f2", ""), (0.27, 0.42, 0.04, 0.26, "#9c9c9c", ""),
         (0.69, 0.42, 0.04, 0.26, "#9c9c9c", ""), (0.2, 0.68, 0.6, 0.06, "#d4a24c", "Metal 1")]
    for x, y, w, h, c, s in L:
        ax.add_patch(Rectangle((x, y), w, h, fc=c, ec="k", lw=0.8))
        if s:
            ax.text(x + w / 2, y + h / 2, s, ha="center", va="center", fontsize=9)
    for s, xy, txt in (("gate oxide", (0.5, 0.43), (0.5, 0.86)), ("spacer", (0.415, 0.5), (0.2, 0.86)),
                       ("W contact", (0.29, 0.6), (0.08, 0.8)), ("ILD", (0.85, 0.6), (0.88, 0.86))):
        ax.annotate(s, xy, txt, fontsize=9, arrowprops=dict(arrowstyle="-", lw=0.8))
    ax.text(0.05, 0.03, "Not to scale", fontsize=8, style="italic")
    return fig


@item("a", "diagram", None, "swimlane diagram of a tool-down escalation procedure across operator, shift lead, equipment engineer and vendor")
def a_swim(rng):
    fig, ax = canvas((12, 7))
    lanes = ["Operator", "Shift lead", "Equipment eng.", "Vendor support"]
    for i, ln in enumerate(lanes):
        y = 0.75 - i * 0.22
        ax.add_patch(Rectangle((0.02, y), 0.96, 0.22, fc="#f7f7f7" if i % 2 else "white", ec="#888"))
        ax.add_patch(Rectangle((0.02, y), 0.12, 0.22, fc="#dde6f0", ec="#888"))
        ax.text(0.08, y + 0.11, ln, ha="center", va="center", fontsize=10, weight="bold")
    steps = [(0.22, 0.86, "Alarm on\ntool"), (0.38, 0.86, "Stop load\nport"), (0.38, 0.64, "Assess\nimpact"),
             (0.56, 0.42, "Diagnose"), (0.74, 0.42, "Fixed?"), (0.74, 0.2, "Remote\nsession"), (0.9, 0.42, "Release\ntool")]
    for x, y, s in steps:
        node(ax, x, y, s, w=0.11, h=0.11, shape="diamond" if "?" in s else "round", fs=8)
    for (p, q) in ((0, 1), (1, 2), (2, 3), (3, 4), (4, 6)):
        a, b = steps[p], steps[q]
        arrow(ax, (a[0] + 0.05 if a[1] == b[1] else a[0], a[1] if a[1] == b[1] else a[1] - 0.06),
              (b[0] - 0.05 if a[1] == b[1] else b[0], b[1] if a[1] == b[1] else b[1] + 0.06))
    arrow(ax, (0.74, 0.37), (0.74, 0.26), "no")
    arrow(ax, (0.69, 0.2), (0.56, 0.37))
    return fig


@item("a", "photo", 4, "synthetic SEM image of a resist line/space pattern with an instrument information bar, scale bar and a yellow measurement mark")
def a_sem(rng):
    return sem_with_bar(rng, "lines", [("HV", "5.00 kV"), ("WD", "4.1 mm"), ("mag", "120 000 x"), ("det", "TLD"),
                                       ("HFW", "1.06 µm")], "200 nm", 190)


@item("a", "screenshot", 3, "captured equipment HMI screen (dark theme) with chamber status panel and a live pressure trend chart")
def a_hmi(rng):
    fig, bg, c, win, txt = screen("ETCH-04  Chamber B  - Process Monitor", ["File", "View", "Recipe", "Alarms", "Help"],
                                  theme="dark")
    x0, y0, x1, y1 = c
    bg.add_patch(Rectangle((x0, y0), 260, y1 - y0, color="#252b31"))
    for i, (k, v, col) in enumerate((("State", "PROCESSING", "#4caf50"), ("Recipe", "POLY_ME_v12", txt), ("Step", "3 / 7  Main etch", txt),
                                     ("RF fwd", "612 W", txt), ("RF refl", "4 W", txt), ("He backside", "8.0 Torr", txt),
                                     ("ESC temp", "45.2 °C", txt), ("Wafer", "LT2611-07 / 13", txt))):
        bg.text(x0 + 12, y0 + 24 + i * 46, k, fontsize=8, color="#9aa")
        bg.text(x0 + 12, y0 + 42 + i * 46, v, fontsize=11, color=col, weight="bold")
    ax = fig.add_axes(box_to_rect(fig, (x0 + 320, y0 + 30, x1 - 30, y1 - 60)))
    ax.set_facecolor("#14181c")
    t = np.linspace(0, 120, 600)
    ax.plot(t, 30 + 2 * np.tanh((t - 20) / 4) + rng.normal(0, 0.15, 600), color="#4fc3f7", lw=1)
    ax.plot(t, 28 + 0 * t, "--", color="#ffb74d", lw=1)
    ax.tick_params(colors="#ccc", labelsize=8)
    for s in ax.spines.values():
        s.set_color("#555")
    ax.set_xlabel("Step time (s)", color="#ccc")
    ax.set_ylabel("Chamber pressure (mTorr)", color="#ccc")
    bg.text(win[0] + 10, win[3] - 12, "Connected  |  Data rate 5 Hz  |  Operator mode", fontsize=8, color="#aaa", va="center")
    return fig


@item("a", "screenshot", None, "captured terminal window with a runbook shell session checking a data-collection service")
def a_term(rng):
    fig, bg, c, win, txt = screen("ops@edc-gw-02: ~", None, theme="dark", toolbar=False)
    x0, y0, x1, y1 = c
    bg.add_patch(Rectangle((x0 - 6, y0 - 4), x1 - x0 + 12, y1 - y0 + 30, color="#101214"))
    lines = ["ops@edc-gw-02:~$ systemctl status edc-collector",
             "● edc-collector.service - Equipment data collector",
             "     Loaded: loaded (/etc/systemd/system/edc-collector.service; enabled)",
             "     Active: active (running) since Wed 2026-03-11 06:02:41 UTC; 8h ago",
             "   Main PID: 1843 (edc-collector)",
             "ops@edc-gw-02:~$ tail -n 6 /var/log/edc/collector.log",
             "14:31:52 INFO  ETCH-04 trace batch 88213 written (612 points)",
             "14:31:55 INFO  CVD-02 trace batch 88214 written (480 points)",
             "14:31:58 WARN  CMP-01 heartbeat late by 3.2 s",
             "14:32:01 ERROR IMP-03 connection reset, retry 1/5",
             "14:32:04 INFO  IMP-03 reconnected",
             "14:32:06 INFO  ETCH-04 trace batch 88215 written (612 points)",
             "ops@edc-gw-02:~$ df -h /data",
             "Filesystem      Size  Used Avail Use% Mounted on",
             "/dev/nvme1n1    1.8T  1.1T  700G  62% /data",
             "ops@edc-gw-02:~$ █"]
    terminal_lines(bg, lines, x0 + 6, y0 + 4, 30, fs=10)
    return fig


@item("a", "screenshot", 3, "captured MES desktop window showing a lot-tracking table with filter fields and status colours")
def a_mes(rng):
    fig, bg, c, win, txt = screen("Lot Tracker - Production Execution", ["File", "Edit", "Lots", "Equipment", "Reports", "Window", "Help"])
    x0, y0, x1, y1 = c
    for i, lab in enumerate(("Area: Etch", "Status: All", "Priority: All")):
        bg.add_patch(Rectangle((x0 + 10 + i * 190, y0 + 6), 170, 24, fc="white", ec="#999"))
        bg.text(x0 + 18 + i * 190, y0 + 18, lab + "  ▾", fontsize=8, va="center")
    ax = fig.add_axes(box_to_rect(fig, (x0, y0 + 40, x1, y1)))
    hdr = ["Lot ID", "Product", "Step", "Equipment", "Qty", "Status", "Queue time", "Priority"]
    st = ["Running", "Waiting", "Hold", "Running", "Waiting", "Waiting", "Hold", "Running", "Waiting", "Running", "Waiting"]
    rows = [[f"LT26{11 + i // 4:02d}-{i + 3:02d}", f"PRD-{['A7', 'B2', 'C9'][i % 3]}", f"{['ET', 'CV', 'CM'][i % 3]}-{120 + i * 7}",
             f"{['ETCH', 'CVD', 'CMP'][i % 3]}-0{i % 4 + 1}", 25 - (i % 3), s, f"{rng.integers(5, 300)} min", "P" + str(i % 3 + 1)]
            for i, s in enumerate(st)]
    xs = grid_table(ax, hdr, rows, [0.12, 0.11, 0.11, 0.12, 0.06, 0.1, 0.12, 0.08], x0=0.01, y0=0.02, rowh=0.075,
                    fs=8.5, zebra="#f4f7fb", header_bg="#e2e6ea", lines="#ccc")
    for i, s in enumerate(st):
        if s == "Hold":
            ax.add_patch(Rectangle((xs[5], 0.02 + (i + 1) * 0.075), xs[6] - xs[5], 0.075, color="#f8c9c4", zorder=0))
    bg.text(x0 + 6, y1 + 14, "11 lots  |  2 on hold  |  Last refresh 14:32:05", fontsize=8)
    return fig


@item("a", "table", None, "SOP table of process parameters with target, lower and upper limits and units")
def a_tbl_params(rng):
    fig, ax = canvas((10, 5.5))
    hdr = ["Parameter", "Unit", "Target", "LSL", "USL", "Check freq."]
    rows = [["Chamber pressure", "mTorr", "30.0", "28.5", "31.5", "Every wafer"], ["Source power", "W", "600", "580", "620", "Every wafer"],
            ["Bias power", "W", "120", "114", "126", "Every wafer"], ["Cl2 flow", "sccm", "80", "78", "82", "Every lot"],
            ["HBr flow", "sccm", "160", "156", "164", "Every lot"], ["ESC temperature", "°C", "45", "43", "47", "Daily"],
            ["He backside", "Torr", "8.0", "7.5", "8.5", "Daily"]]
    ax.set_ylim(1, 0)
    ax.text(0.03, 0.06, "Table 3. Main-etch step parameters (SOP-ET-031 rev F)", fontsize=11, weight="bold")
    grid_table(ax, hdr, rows, [0.28, 0.1, 0.12, 0.12, 0.12, 0.2], y0=0.14, rowh=0.095, fs=10)
    return fig


@item("a", "table", None, "lot history table with zebra striping: timestamps, steps, tools, operators by badge number and results")
def a_tbl_hist(rng):
    fig, ax = canvas((11, 6))
    hdr = ["Time", "Step", "Tool", "Badge", "Result", "Comment"]
    rows = [[f"03-1{d} {h:02d}:{m:02d}", s, t, f"#{rng.integers(1000, 9999)}", r, cm] for d, h, m, s, t, r, cm in (
        (0, 7, 12, "Oxidation", "FUR-02", "PASS", ""), (0, 11, 40, "Coat", "TRK-05", "PASS", ""),
        (0, 12, 3, "Expose", "SCN-01", "PASS", "dose +1%"), (0, 12, 51, "Develop", "TRK-05", "PASS", ""),
        (0, 14, 22, "CD-SEM", "MET-03", "FAIL", "CD high, rework"), (1, 2, 5, "Strip", "ASH-01", "PASS", "rework"),
        (1, 3, 47, "Coat", "TRK-02", "PASS", ""), (1, 4, 30, "Expose", "SCN-01", "PASS", ""),
        (1, 6, 18, "CD-SEM", "MET-03", "PASS", ""), (1, 9, 0, "Etch", "ETCH-04", "PASS", ""))]
    ax.set_ylim(1, 0)
    grid_table(ax, hdr, rows, [0.15, 0.13, 0.12, 0.1, 0.1, 0.34], y0=0.06, rowh=0.08, fs=9.5, zebra="#eef3f8",
               header_bg="#34495e", lines=None)
    for tx in ax.texts[:6]:
        tx.set_color("white")
    return fig


@item("a", "table", None, "recipe step table with a two-level merged header (gas flows grouped) and step rows")
def a_tbl_recipe(rng):
    fig, ax = canvas((11, 5.5))
    ax.set_ylim(1, 0)
    xs = [0.03, 0.12, 0.27, 0.37, 0.47, 0.59, 0.69, 0.79, 0.95]
    ax.add_patch(Rectangle((0.03, 0.1), 0.92, 0.16, color="#e6ecd8"))
    top = [("Step", 0, 1), ("Name", 1, 2), ("Time (s)", 2, 3), ("Pressure", 3, 4), ("Gas flow (sccm)", 4, 7), ("RF (W)", 7, 8)]
    for s, a, b in top:
        ax.text((xs[a] + xs[b]) / 2, 0.14 if s.startswith("Gas") else 0.18, s, ha="center", va="center", fontsize=10, weight="bold")
    for k, s in zip(range(4, 7), ("CF4", "O2", "Ar")):
        ax.text((xs[k] + xs[k + 1]) / 2, 0.225, s, ha="center", va="center", fontsize=9, weight="bold")
    ax.plot([xs[4], xs[7]], [0.18, 0.18], color="#666", lw=0.8)
    rows = [["1", "Stabilise", "15", "50", "0", "20", "100", "0"], ["2", "Breakthrough", "8", "10", "40", "0", "50", "300"],
            ["3", "Main etch", "62", "30", "80", "10", "0", "600"], ["4", "Over etch", "20", "40", "60", "5", "0", "400"],
            ["5", "Purge", "10", "100", "0", "0", "200", "0"]]
    for i, row in enumerate(rows):
        for k, v in enumerate(row):
            ax.text((xs[k] + xs[k + 1]) / 2, 0.31 + i * 0.1, v, ha="center", va="center", fontsize=10)
    for y in [0.1, 0.26] + [0.26 + 0.1 * (i + 1) for i in range(5)]:
        ax.plot([0.03, 0.95], [y, y], color="#666", lw=0.8)
    for k, x in enumerate(xs):
        ax.plot([x, x], [0.18 if 4 < k < 7 else 0.1, 0.76], color="#666", lw=0.8)
    ax.text(0.03, 0.05, "Recipe OXE_STD_04", fontsize=11, weight="bold")
    return fig


@item("a", "table", None, "spec compliance table with check and cross marks per tool and test")
def a_tbl_check(rng):
    fig, ax = canvas((9, 5.5))
    ax.set_ylim(1, 0)
    tests = ["Leak rate", "Base pressure", "Particle adder", "Etch rate", "Uniformity"]
    tools = ["ETCH-01", "ETCH-02", "ETCH-03", "ETCH-04", "ETCH-05"]
    rows = [[t] + ["✓" if rng.random() > 0.18 else "✗" for _ in tests] for t in tools]
    xs = grid_table(ax, ["Tool"] + tests, rows, [0.16] + [0.155] * 5, y0=0.12, rowh=0.12, fs=10, lines="#555")
    for tx in ax.texts:
        if tx.get_text() == "✗":
            tx.set_color("red")
        elif tx.get_text() == "✓":
            tx.set_color("green")
    ax.text(0.03, 0.06, "Post-PM qualification - week 10", fontsize=11, weight="bold")
    return fig


@item("a", "table", None, "research-paper style booktabs table comparing etch chemistries by rate, selectivity and roughness")
def a_tbl_paper(rng):
    plt.rcParams["font.family"] = "serif"
    fig, ax = canvas((9, 4.5))
    ax.set_ylim(1, 0)
    ax.text(0.05, 0.08, "TABLE II\nEtch performance of the four chemistries (mean of 5 wafers)", fontsize=10)
    booktabs(ax, ["Chemistry", "Rate (nm/min)", "Selectivity", "LER (nm)", "Uniformity (%)"],
             [["Cl2/HBr", "212.4", "18.2", "2.11", "1.8"], ["Cl2/O2", "248.9", "11.6", "2.47", "2.4"],
              ["HBr/O2/He", "176.3", "24.9", "1.86", "1.5"], ["CF4/O2", "301.7", "6.3", "2.95", "3.1"]],
             [0.22, 0.18, 0.15, 0.15, 0.2], y0=0.3, rowh=0.11, bold_cells={(3, 2), (3, 3), (3, 4), (4, 1)})
    plt.rcParams["font.family"] = "sans-serif"
    return fig


@item("a", "other", 5, "stand-alone legend box: coloured swatches for six defect classes, no chart")
def a_legend(rng):
    fig, ax = canvas((4, 4))
    ax.add_patch(Rectangle((0.05, 0.05), 0.9, 0.9, fc="white", ec="#888"))
    ax.text(0.1, 0.87, "Defect class", fontsize=11, weight="bold")
    for i, (c, s) in enumerate(zip(["#e53935", "#fb8c00", "#fdd835", "#43a047", "#1e88e5", "#8e24aa"],
                                   ["Particle", "Scratch", "Residue", "Bridging", "Void", "Unknown"])):
        ax.add_patch(Rectangle((0.12, 0.72 - i * 0.12), 0.1, 0.08, color=c))
        ax.text(0.27, 0.76 - i * 0.12, s, va="center", fontsize=11)
    return fig


@item("a", "other", 5, "wide decorative banner for an etch-area safety briefing, hazard stripes and title text")
def a_banner(rng):
    fig, ax = canvas((12, 2.2))
    ax.add_patch(Rectangle((0, 0), 1, 1, color="#1d2b3a"))
    for i in range(40):
        ax.add_patch(Polygon([(i * 0.03, 0), (i * 0.03 + 0.015, 0), (i * 0.03 + 0.035, 0.2), (i * 0.03 + 0.02, 0.2)],
                             color="#f2c230"))
    ax.text(0.04, 0.6, "ETCH AREA  •  SAFETY BRIEFING", fontsize=26, color="white", weight="bold", va="center")
    ax.text(0.04, 0.33, "Module 3 of 6", fontsize=12, color="#cfd8dc", va="center")
    return fig


@item("a", "other", 5, "single flat icon of a gear with a wrench (maintenance icon)")
def a_icon(rng):
    fig, ax = canvas((3, 3))
    ax.set_aspect("equal")
    t = np.linspace(0, 2 * np.pi, 400)
    r = 0.3 + 0.05 * (np.sin(8 * t) > 0)
    ax.fill(0.5 + r * np.cos(t), 0.5 + r * np.sin(t), color="#455a64")
    ax.add_patch(Circle((0.5, 0.5), 0.12, color="white"))
    ax.add_patch(Polygon([(0.2, 0.15), (0.26, 0.1), (0.8, 0.72), (0.74, 0.77)], color="#ff8f00"))
    ax.add_patch(Circle((0.8, 0.8), 0.08, color="#ff8f00"))
    ax.add_patch(Circle((0.83, 0.83), 0.04, color="white"))
    return fig


# ---------------------------------------------------------------- batch B

@item("b", "chart", None, "histogram of film thickness with LSL/USL lines and a fitted normal curve")
def b_hist(rng):
    fig, ax = new_ax((9, 5.5))
    v = rng.normal(512, 3.2, 400)
    ax.hist(v, bins=30, color="#8fbc8f", ec="white", density=True)
    g = np.linspace(498, 526, 200)
    ax.plot(g, np.exp(-(g - v.mean()) ** 2 / (2 * v.std() ** 2)) / (v.std() * np.sqrt(2 * np.pi)), "k")
    for x, s in ((500, "LSL"), (524, "USL")):
        ax.axvline(x, color="crimson", lw=1.5)
        ax.text(x, ax.get_ylim()[1] * 0.95, s, color="crimson", ha="center", backgroundcolor="white")
    ax.set_xlabel("SiN thickness (Å)")
    ax.set_ylabel("Density")
    ax.set_title(f"CVD-02 thickness, n=400, Cpk={min(524 - v.mean(), v.mean() - 500) / (3 * v.std()):.2f}")
    return fig


@item("b", "chart", None, "multi-line chart of weekly sort yield for three products with an annotated excursion")
def b_yield(rng):
    fig, ax = new_ax((11, 5.5))
    w = np.arange(1, 27)
    for p, base, c in (("Product A", 92, "#1b9e77"), ("Product B", 88, "#d95f02"), ("Product C", 84, "#7570b3")):
        y = base + 2 * (1 - np.exp(-w / 8)) + rng.normal(0, 0.6, 26)
        if p == "Product B":
            y[14:17] -= [5, 7, 3]
        ax.plot(w, y, marker="s", ms=3, label=p, color=c)
    ax.annotate("Chuck contamination\n(WW16)", (16, 82.7), (18.5, 80.2), arrowprops=dict(arrowstyle="->"), fontsize=9)
    ax.set_ylim(78, 96)
    ax.set_xlabel("Work week")
    ax.set_ylabel("Sort yield (%)")
    ax.legend(loc="lower left", ncol=3)
    ax.grid(alpha=0.3)
    return fig


@item("b", "chart", None, "horizontal stacked bar chart of unscheduled downtime hours by tool and cause")
def b_stack(rng):
    fig, ax = new_ax((10, 6))
    tools = ["IMP-01", "IMP-02", "CVD-01", "CVD-02", "CMP-01", "CMP-02", "ETCH-03"]
    causes = ["Hardware", "Software", "Facilities", "Waiting parts"]
    left = np.zeros(len(tools))
    for c, col in zip(causes, ["#4e79a7", "#f28e2b", "#76b7b2", "#e15759"]):
        v = rng.gamma(2, 3, len(tools))
        ax.barh(tools, v, left=left, label=c, color=col)
        left += v
    ax.set_xlabel("Unscheduled downtime (h), March")
    ax.legend(ncol=4, loc="upper center", bbox_to_anchor=(0.5, 1.1), frameon=False)
    ax.invert_yaxis()
    return fig


@item("b", "chart", "2-chart", "research-style scatter plot of measured CD versus exposure dose with linear fit and error bars")
def b_scatter(rng):
    plt.rcParams["font.family"] = "serif"
    fig, ax = new_ax((6.5, 5))
    d = rng.uniform(18, 30, 45)
    cd = 62 - 1.15 * d + rng.normal(0, 0.7, 45)
    ax.errorbar(d, cd, yerr=0.6, fmt="o", ms=4, color="k", mfc="white", elinewidth=0.6, capsize=2)
    g = np.linspace(17, 31, 10)
    ax.plot(g, np.polyval(np.polyfit(d, cd, 1), g), "r--", lw=1)
    ax.set_xlabel("Exposure dose (mJ/cm$^2$)")
    ax.set_ylabel("Line CD (nm)")
    ax.text(0.6, 0.88, "$R^2$ = 0.96", transform=ax.transAxes)
    ax.set_title("Fig. 4  Dose-to-size calibration", fontsize=10)
    plt.rcParams["font.family"] = "sans-serif"
    return fig


@item("b", "chart", "1-chart", "focus-exposure matrix heat map: CD as colour over numeric focus (x) and dose (y) axes, with process-window contour")
def b_fem(rng):
    fig, ax = new_ax((8, 6.5))
    f = np.linspace(-0.15, 0.15, 13)
    d = np.linspace(20, 30, 11)
    F, D = np.meshgrid(f, d)
    cd = 45 - 1.1 * (D - 25) + 260 * F ** 2 + rng.normal(0, 0.3, F.shape)
    m = ax.pcolormesh(f, d, cd, cmap="RdYlBu_r", shading="nearest")
    ax.contour(f, d, cd, levels=[40.5, 49.5], colors="k", linewidths=1.2)
    fig.colorbar(m, ax=ax, label="CD (nm)")
    ax.set_xlabel("Focus offset (µm)")
    ax.set_ylabel("Dose (mJ/cm²)")
    ax.set_title("FEM wafer FW-0312: CD vs focus and dose")
    return fig


@item("b", "chart", 6, "report composite: one large grouped bar chart of wafer moves per shift with a target line dominates; a small summary table sits in the top-right corner")
def b_composite(rng):
    fig = plt.figure(figsize=(11, 7.5))
    fig.text(0.04, 0.955, "MOVES REPORT  -  Diffusion area  -  week 11", fontsize=9, color="#555")
    ax = fig.add_axes([0.08, 0.09, 0.88, 0.8])
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    x = np.arange(7)
    for k, (sh, col) in enumerate(zip(("Day", "Swing", "Night"), ("#3d5a80", "#98c1d9", "#ee6c4d"))):
        ax.bar(x + (k - 1) * 0.27, rng.integers(1700, 2400, 7), 0.27, color=col, label=sh)
    ax.axhline(2200, color="k", ls="--", lw=1)
    ax.text(-0.45, 2215, "target 2200", fontsize=8)
    ax.set_xticks(x, days)
    ax.set_ylim(0, 3300)
    ax.set_ylabel("Wafer moves")
    ax.legend(loc="upper left", ncol=3, frameon=False)
    tb = fig.add_axes([0.72, 0.7, 0.22, 0.16])
    grid_table(tb, ["", "Week", "Prev"], [["Moves", "44.1k", "42.8k"], ["Turns", "1.82", "1.77"]],
               [0.3, 0.33, 0.33], x0=0.02, y0=0.02, rowh=0.31, fs=8, header_bg="#eeeeee", lines="#999")
    return fig


@item("b", "map", "1-map", "contour heat map of etch rate over a 300 mm wafer outline with notch, colour bar and site markers")
def b_wafer_contour(rng):
    fig, ax = new_ax((8, 7))
    r = 150
    g = np.linspace(-r, r, 301)
    X, Y = np.meshgrid(g, g)
    z = 250 - 0.0015 * (X ** 2 + Y ** 2) + 0.1 * Y + 6 * np.sin(np.arctan2(Y, X) * 3) * np.hypot(X, Y) / r
    z = np.ma.masked_where(np.hypot(X, Y) > r, z)
    cs = ax.contourf(X, Y, z, levels=14, cmap="plasma")
    ax.contour(X, Y, z, levels=7, colors="white", linewidths=0.4)
    sites = rng.uniform(-r * 0.7, r * 0.7, (17, 2))
    ax.plot(sites[:, 0], sites[:, 1], "wo", ms=4, mec="k")
    wafer_outline(ax, r, lw=2)
    fig.colorbar(cs, ax=ax, label="Etch rate (nm/min)", shrink=0.85)
    ax.set_title("Etch rate uniformity, ETCH-03 PM2 seasoning wafer", fontsize=10)
    return fig


@item("b", "map", 7, "300 mm wafer map of many small dies, each with its printed bin code number")
def b_wafer_bins(rng):
    fig, ax = new_ax((10, 10))
    r, w, h = 150, 13, 11
    pal = {1: "#d8f0d2", 2: "#fff3b0", 3: "#ffd6a5", 4: "#ffadad", 8: "#cdb4db"}
    for x0, y0 in dies(r, w, h):
        dist = math.hypot(x0, y0) / r
        b = 1 if rng.random() > 0.06 + 0.5 * dist ** 6 else int(rng.choice([2, 3, 4, 8]))
        ax.add_patch(Rectangle((x0, y0), w, h, fc=pal[b], ec="#777", lw=0.4))
        ax.text(x0 + w / 2, y0 + h / 2, str(b), ha="center", va="center", fontsize=6.5)
    wafer_outline(ax, r)
    ax.set_title("Hard-bin map  W17   (1 = pass)", fontsize=11)
    return fig


@item("b", "map", None, "defect location map: inspection defects as dots on a wafer outline, with a scratch-like cluster, coloured by size class")
def b_defect_map(rng):
    fig, ax = new_ax((8, 8))
    r = 150
    p = rng.uniform(-r, r, (600, 2))
    p = p[np.hypot(*p.T) < r - 2][:260]
    t = np.linspace(0, 1, 70)
    scratch = np.c_[-60 + 110 * t, 40 - 70 * t ** 1.3] + rng.normal(0, 1.5, (70, 2))
    allp = np.r_[p, scratch]
    size = rng.choice(["small", "medium", "large"], len(allp), p=[0.7, 0.22, 0.08])
    for s, c in (("small", "#1f77b4"), ("medium", "#ff7f0e"), ("large", "#d62728")):
        q = allp[size == s]
        ax.plot(q[:, 0], q[:, 1], ".", ms=4 if s == "small" else 7, color=c, label=s)
    wafer_outline(ax, r)
    ax.legend(loc="upper right", title="Size", fontsize=8)
    ax.set_title("Brightfield inspection  330 defects", fontsize=10)
    return fig


@item("b", "diagram", None, "equipment state diagram with five states as circles and labelled transitions")
def b_states(rng):
    fig, ax = canvas((10, 7))
    ax.set_aspect("equal")
    st = {"Productive": (0.5, 0.78), "Standby": (0.2, 0.5), "Engineering": (0.8, 0.5),
          "Scheduled\ndown": (0.3, 0.16), "Unscheduled\ndown": (0.7, 0.16)}
    for s, (x, y) in st.items():
        ax.add_patch(Circle((x, y), 0.1, fc="#fff4e0", ec="#b26b00", lw=1.5))
        ax.text(x, y, s, ha="center", va="center", fontsize=9)
    for a, b, t, rad, lp in (("Standby", "Productive", "lot start", -0.25, (0.22, 0.7)),
                             ("Productive", "Standby", "lot end", -0.25, (0.38, 0.6)),
                             ("Productive", "Unscheduled\ndown", "alarm", 0.1, (0.65, 0.4)),
                             ("Unscheduled\ndown", "Standby", "repair done", 0.25, (0.38, 0.3)),
                             ("Standby", "Scheduled\ndown", "PM due", -0.2, (0.08, 0.3)), ("Scheduled\ndown", "Standby", "", -0.3, None),
                             ("Standby", "Engineering", "eng. request", 0.0, (0.42, 0.52)),
                             ("Engineering", "Productive", "qual pass", -0.2, (0.72, 0.7))):
        (x0, y0), (x1, y1) = st[a], st[b]
        v = np.array([x1 - x0, y1 - y0])
        u = v / np.linalg.norm(v) * 0.105
        arrow(ax, (x0 + u[0], y0 + u[1]), (x1 - u[0], y1 - u[1]), rad=rad)
        if lp:
            ax.text(*lp, t, fontsize=9, color="#444", backgroundcolor="white")
    return fig


@item("b", "diagram", None, "system architecture diagram of fab data flow: tools, gateway, message bus, historian, SPC and dashboards")
def b_arch(rng):
    fig, ax = canvas((12, 6.5))
    for i in range(4):
        node(ax, 0.08, 0.2 + i * 0.2, f"Tool {['ETCH', 'CVD', 'CMP', 'IMP'][i]}", w=0.11, h=0.1, fc="#f0f0f0", ec="#555")
        arrow(ax, (0.14, 0.2 + i * 0.2), (0.25, 0.5))
    node(ax, 0.31, 0.5, "Equipment\ngateway", w=0.12, h=0.16)
    node(ax, 0.52, 0.5, "Message bus", w=0.14, h=0.5, fc="#fff6d5", ec="#a07d00")
    arrow(ax, (0.37, 0.5), (0.45, 0.5))
    ax.text(0.33, 0.62, "SECS/GEM → JSON", fontsize=8, color="#444")
    for i, s in enumerate(("Historian", "SPC engine", "Alarm router")):
        y = 0.75 - i * 0.25
        node(ax, 0.75, y, s, w=0.13, h=0.11, fc="#e3f2fd")
        arrow(ax, (0.59, y), (0.685, y))
    node(ax, 0.93, 0.62, "Dashboards", w=0.1, h=0.11, shape="round", fc="#e8f5e9", ec="#2e7d32")
    node(ax, 0.93, 0.25, "On-call\npager", w=0.1, h=0.11, shape="round", fc="#e8f5e9", ec="#2e7d32")
    arrow(ax, (0.815, 0.75), (0.88, 0.65))
    arrow(ax, (0.815, 0.5), (0.88, 0.6))
    arrow(ax, (0.815, 0.25), (0.88, 0.25))
    return fig


@item("b", "diagram", 6, "defect disposition decision tree with decision diamonds and a small inset SEM thumbnail of a contact-hole defect")
def b_tree(rng):
    fig, ax = canvas((12, 7.5))
    node(ax, 0.5, 0.9, "Defect flagged at\nAEI inspection", w=0.2, h=0.09, shape="round", fc="#e0f7fa")
    node(ax, 0.5, 0.7, "Killer\ndefect?", shape="diamond", w=0.16, h=0.08)
    node(ax, 0.25, 0.48, "Density >\n0.2 /cm²?", shape="diamond", w=0.18, h=0.09)
    node(ax, 0.75, 0.48, "Disposition:\ncontinue", w=0.16, h=0.1, fc="#e8f5e9")
    node(ax, 0.12, 0.22, "Scrap wafer", w=0.14, h=0.09, fc="#ffebee")
    node(ax, 0.38, 0.22, "Rework at\nlitho", w=0.14, h=0.09, fc="#fff8e1")
    arrow(ax, (0.5, 0.855), (0.5, 0.78))
    arrow(ax, (0.44, 0.68), (0.31, 0.55), "yes")
    arrow(ax, (0.56, 0.68), (0.7, 0.53), "no")
    arrow(ax, (0.2, 0.42), (0.14, 0.265), "yes")
    arrow(ax, (0.3, 0.42), (0.36, 0.265), "no")
    t = fig.add_axes([0.66, 0.08, 0.15, 0.2])
    t.imshow(sem_array(rng, "holes", 220, 220), cmap="gray")
    t.set_xticks([])
    t.set_yticks([])
    ax.text(0.66, 0.05, "Example: contact holes after etch", fontsize=8)
    return fig


@item("b", "diagram", None, "gas delivery schematic: cylinder, regulator, filter, valves and mass-flow controllers feeding a process chamber")
def b_gas(rng):
    fig, ax = canvas((12, 5.5))
    ax.add_patch(FancyBboxPatch((0.04, 0.25), 0.06, 0.5, boxstyle="round,pad=0.01,rounding_size=0.03", fc="#cfd8dc", ec="k"))
    ax.text(0.07, 0.5, "N2\ncyl.", ha="center", va="center", fontsize=9)
    ax.plot([0.1, 0.84], [0.5, 0.5], color="k", lw=1.5, zorder=1)
    for x, lab in ((0.18, "REG"), (0.3, "F"), (0.62, "MFC1")):
        ax.add_patch(Ellipse((x, 0.5), 0.05, 0.05 * 12 / 5.5, fc="white", ec="k", lw=1.5, zorder=3) if lab != "MFC1" else
                     Rectangle((x - 0.04, 0.45), 0.08, 0.1, fc="white", ec="k", lw=1.5, zorder=3))
        ax.text(x, 0.5, lab, ha="center", va="center", fontsize=8, zorder=4)
    for x in (0.42, 0.52, 0.74):
        ax.add_patch(Polygon([(x - 0.025, 0.46), (x - 0.025, 0.54), (x + 0.025, 0.46), (x + 0.025, 0.54)], fc="white", ec="k", lw=1.5))
        ax.plot([x, x], [0.5, 0.6], color="k")
        ax.add_patch(Rectangle((x - 0.015, 0.6), 0.03, 0.03, fc="white", ec="k"))
    ax.plot([0.52, 0.52, 0.62], [0.5, 0.25, 0.25], "k", lw=1.2)
    ax.text(0.57, 0.21, "bypass", fontsize=8)
    ax.add_patch(Rectangle((0.84, 0.3), 0.12, 0.4, fc="#e3f2fd", ec="k", lw=2))
    ax.text(0.9, 0.5, "Process\nchamber", ha="center", va="center", fontsize=9)
    ax.text(0.04, 0.9, "Purge gas line - schematic", fontsize=11, weight="bold")
    return fig


@item("b", "photo", 4, "synthetic SEM image of a contact-hole array with an instrument information bar, scale bar and a yellow measurement mark")
def b_sem(rng):
    return sem_with_bar(rng, "holes", [("Acc. V", "1.0 kV"), ("Probe", "8 pA"), ("Mag", "x80.0k"), ("Signal", "SE"),
                                       ("Date", "2026/02/17")], "100 nm", 150,
                        mark=((244, 270), (296, 270), "34.6 nm"))


@item("b", "screenshot", 3, "captured alarm-console window listing active equipment alarms in a table with severity colours")
def b_alarms(rng):
    fig, bg, c, win, txt = screen("Alarm Console  [FAB-2 / Diffusion]", ["Console", "Acknowledge", "Filter", "Tools", "Help"], style="mac")
    x0, y0, x1, y1 = c
    ax = fig.add_axes(box_to_rect(fig, c))
    hdr = ["Sev", "Time", "Tool", "Code", "Message", "Ack"]
    msgs = [("CRIT", "FUR-03", "E2214", "Tube temp deviation > 5 C"), ("MAJ", "FUR-01", "E1102", "Boat elevator timeout"),
            ("MIN", "WET-02", "W0310", "Bath conc. near limit"), ("MAJ", "FUR-03", "E2290", "N2 flow low"),
            ("MIN", "FUR-05", "W0007", "Door interlock cycled"), ("CRIT", "WET-04", "E5001", "Exhaust pressure loss"),
            ("MIN", "FUR-02", "W0122", "Recipe download retry"), ("MAJ", "WET-01", "E4410", "Heater current high"),
            ("MIN", "FUR-04", "W0090", "PM counter 95%")]
    rows = [[s, f"14:{31 - i:02d}:{rng.integers(0, 60):02d}", t, cde, m, "☐" if i % 3 else "☑"]
            for i, (s, t, cde, m) in enumerate(msgs)]
    xs = grid_table(ax, hdr, rows, [0.07, 0.1, 0.1, 0.09, 0.47, 0.06], x0=0.01, y0=0.02, rowh=0.09, fs=9,
                    header_bg="#d6dbe0", lines="#c8c8c8")
    for i, (s, *_r) in enumerate(msgs):
        col = {"CRIT": "#ef5350", "MAJ": "#ffb74d", "MIN": "#fff59d"}[s]
        ax.add_patch(Rectangle((xs[0], 0.02 + (i + 1) * 0.09), xs[1] - xs[0], 0.09, color=col, zorder=0))
    bg.text(win[0] + 10, win[3] - 12, "9 active  |  2 critical  |  Connected to alarm server", fontsize=8, va="center")
    return fig


@item("b", "screenshot", None, "captured code editor window showing a YAML runbook file with line numbers and a file tree sidebar")
def b_editor(rng):
    fig, bg, c, win, txt = screen("runbook-chiller-restart.yaml - Editor", ["File", "Edit", "Selection", "View", "Go", "Run", "Help"],
                                  theme="dark", toolbar=False, style="mac")
    x0, y0, x1, y1 = c
    bg.add_patch(Rectangle((x0 - 6, y0 - 4), 230, y1 - y0 + 8, color="#252526"))
    for i, f in enumerate(["▾ runbooks", "   chiller-restart.yaml", "   edc-recover.yaml", "   pm-etch.yaml",
                           "▸ scripts", "▸ templates", "   README.txt"]):
        bg.text(x0 + 6, y0 + 16 + i * 24, f, fontsize=9, color="#cccccc" if i != 1 else "white")
    code = ["name: chiller-restart", "owner: facilities-oncall", "severity: P2", "steps:",
            "  - id: check-alarm", "    run: show-alarms --tool CHL-02", "    expect: \"E7710 flow low\"",
            "  - id: stop-load", "    run: tool-mode CHL-02 --set maintenance", "  - id: restart",
            "    run: chiller-ctl CHL-02 restart --wait 120", "  - id: verify",
            "    run: trend CHL-02 supply_temp --last 10m", "    expect: \"18.0 +/- 0.5 C\"", "rollback:",
            "  - run: page-oncall facilities"]
    for i, ln in enumerate(code):
        bg.text(x0 + 240, y0 + 16 + i * 28, f"{i + 1:>3}", family="monospace", fontsize=9, color="#858585")
        col = "#9cdcfe" if ":" in ln and not ln.strip().startswith("-") else "#ce9178" if "\"" in ln else "#d4d4d4"
        bg.text(x0 + 290, y0 + 16 + i * 28, ln, family="monospace", fontsize=9.5, color=col)
    bg.text(win[0] + 10, win[3] - 12, "Ln 11, Col 34   Spaces: 2   UTF-8   YAML", fontsize=8, color="#ddd", va="center")
    return fig


@item("b", "screenshot", 3, "captured web browser window with tabs and an address bar, showing a monitoring dashboard page dominated by a line chart")
def b_browser(rng):
    fig, bg, c, win, txt = screen("Chamber matching - Browser", None, toolbar=False, style="mac")
    x0, y0, x1, y1 = c
    for i, t in enumerate(("Chamber matching", "SPC overview", "Wiki - PM etch")):
        bg.add_patch(Rectangle((x0 + i * 190, y0 - 4), 180, 28, fc="white" if i == 0 else "#d5d9de", ec="#aaa"))
        bg.text(x0 + 12 + i * 190, y0 + 10, t, fontsize=8, va="center")
    bg.add_patch(FancyBboxPatch((x0 + 90, y0 + 32), x1 - x0 - 200, 26, boxstyle="round,pad=2", fc="white", ec="#aaa"))
    bg.text(x0 + 12, y0 + 45, "←  →  ↻", fontsize=11, va="center")
    bg.text(x0 + 104, y0 + 45, "https://dashboards.example.internal/d/chamber-matching?tool=ETCH-03&range=7d", fontsize=8.5, va="center")
    bg.add_patch(Rectangle((x0, y0 + 66), x1 - x0, y1 - y0 - 66, color="white"))
    bg.text(x0 + 20, y0 + 92, "Chamber matching - endpoint time", fontsize=13, weight="bold")
    ax = fig.add_axes(box_to_rect(fig, (x0 + 60, y0 + 120, x1 - 40, y1 - 50)))
    t = np.arange(7 * 24)
    for k, c_ in enumerate(("#4285f4", "#db4437", "#f4b400", "#0f9d58")):
        ax.plot(t, 41 + k * 0.6 + np.cumsum(rng.normal(0, 0.08, len(t))), color=c_, lw=1, label=f"PM{k + 1}")
    ax.legend(ncol=4, fontsize=8, loc="upper left")
    ax.set_ylabel("Endpoint time (s)")
    ax.set_xlabel("Hours")
    ax.grid(alpha=0.25)
    return fig


@item("b", "table", None, "preventive-maintenance schedule table with tool, task, interval, last done, next due and owner team")
def b_tbl_pm(rng):
    fig, ax = canvas((11, 5.5))
    ax.set_ylim(1, 0)
    hdr = ["Tool", "PM task", "Interval", "Last done", "Next due", "Team"]
    rows = [["CVD-01", "Showerhead clean", "1500 RF-h", "2026-02-21", "2026-03-19", "Thin film"],
            ["CVD-02", "Chamber wet clean", "3000 RF-h", "2026-01-30", "2026-04-02", "Thin film"],
            ["IMP-01", "Source replacement", "400 h", "2026-03-02", "2026-03-18", "Implant"],
            ["IMP-02", "Beamline vent & clean", "Quarterly", "2025-12-15", "2026-03-15", "Implant"],
            ["CMP-01", "Pad change", "800 wafers", "2026-03-09", "2026-03-13", "CMP"],
            ["CMP-01", "Conditioner disk", "4000 wafers", "2026-02-10", "2026-03-24", "CMP"],
            ["WET-03", "Bath change", "Weekly", "2026-03-08", "2026-03-15", "Wet"]]
    grid_table(ax, hdr, rows, [0.11, 0.25, 0.14, 0.15, 0.15, 0.13], y0=0.08, rowh=0.1, fs=10, header_bg="#c8e6c9", lines="#999")
    return fig


@item("b", "table", None, "gas cylinder inventory table with location, gas, size, pressure and change-out status")
def b_tbl_gas(rng):
    fig, ax = canvas((10, 6))
    ax.set_ylim(1, 0)
    hdr = ["Cabinet", "Gas", "Cyl. size", "Pressure (psig)", "Remaining", "Change-out"]
    gases = ["NH3", "SiH4", "WF6", "Cl2", "BCl3", "NF3", "N2O", "HBr"]
    rows = [[f"GC-{11 + i}", g, ["44 L", "49 L", "7 L"][i % 3], f"{rng.integers(150, 1900)}", f"{rng.integers(5, 98)}%",
             "Scheduled" if i in (2, 5) else "-"] for i, g in enumerate(gases)]
    ax.text(0.03, 0.06, "Gas yard inventory - Building 2 (shift check 06:00)", fontsize=11, weight="bold")
    grid_table(ax, hdr, rows, [0.13, 0.1, 0.13, 0.2, 0.15, 0.17], y0=0.12, rowh=0.09, fs=10, zebra="#f3f3f3", lines="#bbb")
    return fig


@item("b", "table", None, "research-paper style booktabs table comparing four defect-classification methods by precision, recall and F1, best values in bold")
def b_tbl_paper(rng):
    plt.rcParams["font.family"] = "serif"
    fig, ax = canvas((9, 4.2))
    ax.set_ylim(1, 0)
    ax.text(0.05, 0.08, "Table 3: Classification results on the held-out inspection set.", fontsize=10)
    booktabs(ax, ["Method", "Precision", "Recall", "F1", "Params"],
             [["k-NN baseline", "0.712", "0.684", "0.698", "-"], ["Random forest", "0.801", "0.776", "0.788", "-"],
              ["CNN-small", "0.862", "0.851", "0.856", "1.2M"], ["CNN + attention", "0.874", "0.869", "0.871", "3.9M"]],
             [0.28, 0.16, 0.14, 0.12, 0.14], y0=0.22, rowh=0.12, bold_cells={(4, 1), (4, 2), (4, 3)})
    plt.rcParams["font.family"] = "sans-serif"
    return fig


@item("b", "table", None, "text-heavy troubleshooting table: symptom, probable cause and corrective action")
def b_tbl_trouble(rng):
    fig, ax = canvas((12, 6))
    ax.set_ylim(1, 0)
    hdr = ["Symptom", "Probable cause", "Corrective action"]
    rows = [["Endpoint not detected", "OES window clouded", "Replace window; run seasoning recipe"],
            ["Pressure oscillation", "Throttle valve sticking", "Cycle valve; check controller tuning"],
            ["High particle adders", "Chamber wall flaking", "Wet clean; extend seasoning to 25 wafers"],
            ["Wafer slide on ESC", "He leak / ESC wear", "Leak check; replace ESC if >2 sccm"],
            ["RF reflected > 20 W", "Matching network drift", "Auto-tune; inspect capacitors"],
            ["Etch rate low", "MFC drift on Cl2", "Verify MFC with rate-of-rise test"]]
    grid_table(ax, hdr, rows, [0.27, 0.3, 0.38], y0=0.06, rowh=0.12, fs=10.5, header_bg="#ffe0b2", lines="#777")
    return fig


@item("b", "table", None, "shift-handover checklist table with checkbox column, item, initials and remarks")
def b_tbl_check(rng):
    fig, ax = canvas((10, 6))
    ax.set_ylim(1, 0)
    hdr = ["Done", "Item", "Initials", "Remarks"]
    items = ["Review open alarms", "Check tool states in MES", "Verify gas cabinet levels", "Lots on hold > 4 h",
             "PM in progress status", "Chemical delivery log", "Safety walk completed"]
    rows = [["☑" if i < 5 else "☐", s, ["K.T.", "R.M.", "K.T.", "J.S.", "R.M.", "", ""][i],
             ["", "2 tools down", "", "3 lots", "IMP-01 50%", "", ""][i]] for i, s in enumerate(items)]
    ax.text(0.03, 0.05, "SHIFT HANDOVER  Night → Day", fontsize=12, weight="bold")
    grid_table(ax, hdr, rows, [0.09, 0.42, 0.13, 0.3], y0=0.1, rowh=0.1, fs=10.5, lines="#444")
    return fig


@item("b", "other", 5, "stand-alone vertical colour bar legend for thickness in nm, no plot attached")
def b_colorbar(rng):
    fig = plt.figure(figsize=(1.8, 6))
    cax = fig.add_axes([0.25, 0.05, 0.25, 0.85])
    fig.colorbar(plt.cm.ScalarMappable(norm=plt.Normalize(95, 105), cmap="turbo"), cax=cax)
    cax.set_title("nm", fontsize=10)
    return fig


@item("b", "other", 5, "chapter header banner reading 'Chapter 4 Preventive Maintenance' with a geometric pattern")
def b_banner(rng):
    fig, ax = canvas((11, 2))
    ax.add_patch(Rectangle((0, 0), 1, 1, color="#e8f1f8"))
    for i in range(18):
        ax.add_patch(Circle((0.62 + i * 0.025, 0.5 + 0.35 * math.sin(i)), 0.03 + 0.01 * (i % 3), color="#2a6f97", alpha=0.25))
    ax.add_patch(Rectangle((0, 0), 0.012, 1, color="#2a6f97"))
    ax.text(0.04, 0.62, "CHAPTER 4", fontsize=13, color="#2a6f97", weight="bold", va="center")
    ax.text(0.04, 0.32, "Preventive Maintenance", fontsize=24, color="#14213d", va="center")
    return fig


@item("b", "other", 5, "round blue mandatory-action pictogram showing safety goggles")
def b_ppe_icon(rng):
    fig, ax = canvas((3, 3))
    ax.set_aspect("equal")
    ax.add_patch(Circle((0.5, 0.5), 0.44, color="#1f5fa8"))
    for cx in (0.36, 0.64):
        ax.add_patch(Ellipse((cx, 0.5), 0.22, 0.16, fc="#1f5fa8", ec="white", lw=6))
    ax.plot([0.47, 0.53], [0.52, 0.52], color="white", lw=6)
    ax.plot([0.13, 0.25], [0.53, 0.52], color="white", lw=6)
    ax.plot([0.75, 0.87], [0.52, 0.53], color="white", lw=6)
    return fig


def main():
    rows = []
    for batch, name, expected, boundary, what, fn in REG:
        rng = np.random.default_rng(zlib.crc32(name.encode()))
        out = fn(rng)
        dest = OUT / batch / f"self-{name}.png"
        dest.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(out, Image.Image):
            out.thumbnail((2000, 2000))
            out.save(dest)
        else:
            out.savefig(dest, dpi=150, metadata={"Software": None})
            plt.close(out)
        rows.append(dict(batch=batch, name=name, expected=expected, boundary=boundary, what=what, origin="self-made",
                         page_url=None, file_url=None, licence=None, author=None, stored=str(dest)))
    json.dump(rows, open(OUT / "selfmade.json", "w"), indent=1)
    print(len(rows), "images")


if __name__ == "__main__":
    main()
