"""Draw every image of #351's self-made documents (corpus/s01-… to s07-…), write each chart's
plotted values (chart-values/, the chart gold) and each image's label (selfmade-labels.json).

    uv run --no-project --with matplotlib==3.10.3 --with pillow==12.0.0 --with numpy==2.3.4 \
        python docs/validation/351/make_images.py

Everything is drawn here: the screenshots are mock-ups, the wafer maps and micrographs are
synthetic, and every value is invented (semiconductor-process style, no real process data).
macOS fonts (Heiti TC, Menlo); another machine draws other pixels, so the committed files are the
corpus and `manifest.json` holds their hashes.
"""

import json
import math
import random
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: E402

HERE = Path(__file__).parent
CJK, CJK_BOLD, MONO = (
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Menlo.ttc",
)
font_manager.fontManager.addfont(CJK)
plt.rcParams.update({"font.family": "Heiti TC", "axes.unicode_minus": False, "figure.dpi": 100})
LABELS: dict[str, dict[str, dict]] = {}


def font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(MONO if mono else CJK_BOLD if bold else CJK, size)


def out(doc: str, name: str) -> Path:
    path = HERE / "corpus" / doc / "assets" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def label(doc: str, name: str, figure_type: str, has_text: bool = True, values: list | None = None,
          lines: list | None = None) -> None:  # fmt: skip
    entry = {"figure_type": figure_type, "has_text": has_text}
    if values is not None:
        sidecar = HERE / "chart-values" / doc / (Path(name).stem + ".json")
        sidecar.parent.mkdir(parents=True, exist_ok=True)
        sidecar.write_text(json.dumps({"image": f"assets/{name}", "values": values,
                                         "reference_lines": lines or []}, ensure_ascii=False, indent=1) + "\n")
        entry["chart_values"] = sidecar.relative_to(HERE).as_posix()
    LABELS.setdefault(doc, {})[f"assets/{name}"] = entry


# --- screenshots -------------------------------------------------------------------------------


class Screen:
    """A mock-up of an internal web console: top bar, left menu, page title."""

    def __init__(self, w: int, h: int, app: str, page: str, menu: list[str], active: int = 0, user: str = "op-021"):
        self.im = Image.new("RGB", (w, h), "#f4f6f9")
        self.d = ImageDraw.Draw(self.im)
        d = self.d
        d.rectangle([0, 0, w, 44], fill="#1f3a5f")
        d.text((16, 11), app, font=font(18, True), fill="white")
        stamp = f"{user}  |  2026-11-20 08:42"
        d.text((w - 16 - d.textlength(stamp, font=font(14)), 13), stamp, font=font(14), fill="#d0dbe8")
        d.rectangle([0, 44, 180, h], fill="#26303d")
        for i, item in enumerate(menu):
            y = 60 + i * 36
            if i == active:
                d.rectangle([0, y - 6, 180, y + 26], fill="#3b82c4")
            d.text((18, y), item, font=font(15), fill="white")
        d.text((200, 58), page, font=font(22, True), fill="#1d2733")
        self.x0, self.y0 = 200, 100

    def table(self, x: int, y: int, headers: list[str], rows: list[list[str]], widths: list[int],
              colors: dict[int, str] | None = None, row_h: int = 30) -> int:  # fmt: skip
        d = self.d
        total = sum(widths)
        d.rectangle([x, y, x + total, y + row_h], fill="#dde5ef")
        cx = x
        for head, wd in zip(headers, widths, strict=True):
            d.text((cx + 8, y + 7), head, font=font(14, True), fill="#1d2733")
            cx += wd
        for r, row in enumerate(rows):
            ry = y + row_h * (r + 1)
            d.rectangle([x, ry, x + total, ry + row_h], fill="white" if r % 2 == 0 else "#f8fafc", outline="#e3e8ef")
            cx = x
            for c, (cell, wd) in enumerate(zip(row, widths, strict=True)):
                color = (colors or {}).get(c) if cell in ("ALARM", "FAIL", "NG", "HOLD", "異常", "超規", "Critical") else None
                d.text((cx + 8, ry + 7), cell, font=font(14), fill=color or "#2a3440")
                cx += wd
        return y + row_h * (len(rows) + 1)

    def form(self, x: int, y: int, fields: list[tuple[str, str]], label_w: int = 150, box_w: int = 360) -> int:
        d = self.d
        for i, (name, value) in enumerate(fields):
            fy = y + i * 46
            d.text((x, fy + 8), name, font=font(15), fill="#3a4654")
            d.rectangle([x + label_w, fy, x + label_w + box_w, fy + 34], fill="white", outline="#b8c4d2")
            d.text((x + label_w + 10, fy + 8), value, font=font(15), fill="#1d2733")
        return y + len(fields) * 46

    def button(self, x: int, y: int, text: str, primary: bool = True) -> None:
        w = int(self.d.textlength(text, font=font(15))) + 32
        self.d.rounded_rectangle([x, y, x + w, y + 34], 4, fill="#2f6fb2" if primary else "white", outline="#2f6fb2")
        self.d.text((x + 16, y + 8), text, font=font(15), fill="white" if primary else "#2f6fb2")

    def tile(self, x: int, y: int, w: int, h: int, title: str, value: str, color: str) -> None:
        self.d.rounded_rectangle([x, y, x + w, y + h], 6, fill="white", outline="#d6dde6")
        self.d.rectangle([x, y, x + 6, y + h], fill=color)
        self.d.text((x + 18, y + 12), title, font=font(14), fill="#5a6776")
        self.d.text((x + 18, y + 36), value, font=font(26, True), fill=color)

    def dialog(self, title: str, lines: list[str], buttons: list[str], w: int = 520) -> None:
        overlay = Image.new("RGBA", self.im.size, (20, 26, 34, 120))
        self.im.paste(Image.alpha_composite(self.im.convert("RGBA"), overlay).convert("RGB"))
        self.d = ImageDraw.Draw(self.im)
        W, H = self.im.size
        h = 120 + 30 * len(lines)
        x, y = (W - w) // 2, (H - h) // 2
        self.d.rounded_rectangle([x, y, x + w, y + h], 8, fill="white")
        self.d.text((x + 20, y + 18), title, font=font(19, True), fill="#1d2733")
        for i, line in enumerate(lines):
            self.d.text((x + 20, y + 60 + 30 * i), line, font=font(15), fill="#2a3440")
        bx = x + w - 20
        for b in reversed(buttons):
            bx -= int(self.d.textlength(b, font=font(15))) + 44
            self.button(bx, y + h - 50, b, primary=b == buttons[-1])

    def save(self, doc: str, name: str) -> None:
        self.im.save(out(doc, name), optimize=True)
        label(doc, name, "screenshot")


def terminal(doc: str, name: str, title: str, lines: list[str], w: int = 980) -> None:
    h = 60 + 22 * len(lines)
    im = Image.new("RGB", (w, h), "#1e1f22")
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, w, 30], fill="#3a3b3f")
    for i, c in enumerate(("#ff5f56", "#ffbd2e", "#27c93f")):
        d.ellipse([12 + 20 * i, 9, 24 + 20 * i, 21], fill=c)
    d.text((w // 2 - 120, 7), title, font=font(14, mono=True), fill="#c8c8c8")
    for i, line in enumerate(lines):
        color = "#ff6b6b" if ("ERROR" in line or "Error" in line) else "#ffd166" if "WARN" in line else "#98c379" if line.startswith("$") else "#dcdcdc"
        d.text((14, 42 + 22 * i), line, font=font(15, mono=True), fill=color)
    im.save(out(doc, name), optimize=True)
    label(doc, name, "screenshot")


# --- diagrams and process images ---------------------------------------------------------------


def boxes_and_arrows(doc: str, name: str, nodes: dict[str, tuple[int, int, str, str]],
                     edges: list[tuple[str, str, str]], size: tuple[int, int], title: str) -> None:  # fmt: skip
    """nodes: id -> (centre x, centre y, text, shape 'box'|'diamond'|'round')."""
    im = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(im)
    d.text((20, 14), title, font=font(20, True), fill="#1d2733")
    half = {}
    for key, (x, y, text, shape) in nodes.items():
        tw = d.textlength(text, font=font(15))
        hw, hh = max(60, tw / 2 + 16), 24 if shape != "diamond" else 40
        if shape == "diamond":
            hw = max(80, tw / 2 + 34)
            d.polygon([(x, y - hh), (x + hw, y), (x, y + hh), (x - hw, y)], fill="#fff4d6", outline="#c08a00", width=2)
        elif shape == "round":
            d.rounded_rectangle([x - hw, y - hh, x + hw, y + hh], 22, fill="#e3f1e6", outline="#3c8d50", width=2)
        else:
            d.rectangle([x - hw, y - hh, x + hw, y + hh], fill="#e6eef8", outline="#2f6fb2", width=2)
        d.text((x - tw / 2, y - 10), text, font=font(15), fill="#1d2733")
        half[key] = (hw, hh)
    for a, b, text in edges:
        (x1, y1, *_), (x2, y2, *_) = nodes[a], nodes[b]
        (aw, ah), (bw, bh) = half[a], half[b]
        if abs(x2 - x1) > abs(y2 - y1):
            sx, sy, ex, ey = x1 + math.copysign(aw, x2 - x1), y1, x2 - math.copysign(bw, x2 - x1), y2
        else:
            sx, sy, ex, ey = x1, y1 + math.copysign(ah, y2 - y1), x2, y2 - math.copysign(bh, y2 - y1)
        d.line([(sx, sy), (ex, ey)], fill="#4a5563", width=2)
        ang = math.atan2(ey - sy, ex - sx)
        d.polygon([(ex, ey), (ex - 12 * math.cos(ang - 0.4), ey - 12 * math.sin(ang - 0.4)),
                   (ex - 12 * math.cos(ang + 0.4), ey - 12 * math.sin(ang + 0.4))], fill="#4a5563")  # fmt: skip
        if text:
            d.text(((sx + ex) / 2 + 6, (sy + ey) / 2 - 20), text, font=font(13), fill="#8a3b12")
    im.save(out(doc, name), optimize=True)
    label(doc, name, "diagram")


def wafer_map(doc: str, name: str, pattern: str, wafer: str, seed: int) -> None:
    rng = random.Random(seed)
    n, cell = 31, 16
    size = n * cell
    im = Image.new("RGB", (size + 260, size + 80), "white")
    d = ImageDraw.Draw(im)
    ox, oy, r = 20, 60, size / 2
    d.text((20, 16), f"Wafer Map  {wafer}", font=font(20, True), fill="#1d2733")
    d.ellipse([ox, oy, ox + size, oy + size], outline="#555", width=2, fill="#f2f2f2")
    d.pieslice([ox + r - 14, oy + size - 14, ox + r + 14, oy + size + 14], 180, 360, fill="white", outline="#555")
    good = bad = 0
    for i in range(n):
        for j in range(n):
            cx, cy = (i + 0.5) * cell - r, (j + 0.5) * cell - r
            dist = math.hypot(cx, cy)
            if dist > r - cell * 0.8:
                continue
            fail = rng.random() < 0.03
            if pattern == "center":
                fail |= dist < r * 0.28 and rng.random() < 0.8
            elif pattern == "edge":
                fail |= dist > r * 0.78 and rng.random() < 0.7
            elif pattern == "scratch":
                fail |= abs(cy - (0.55 * cx - 20)) < cell * 0.7 and -r * 0.7 < cx < r * 0.5
            good, bad = good + (not fail), bad + fail
            x, y = ox + i * cell, oy + j * cell
            d.rectangle([x + 1, y + 1, x + cell - 1, y + cell - 1], fill="#d64545" if fail else "#5cb85c")
    lx = size + 50
    for k, (text, color) in enumerate((("Bin 1  Pass", "#5cb85c"), ("Bin 7  Fail", "#d64545"))):
        d.rectangle([lx, 80 + 34 * k, lx + 20, 100 + 34 * k], fill=color)
        d.text((lx + 30, 80 + 34 * k), text, font=font(15), fill="#1d2733")
    for k, line in enumerate((f"Pass  {good}", f"Fail  {bad}", f"Yield {100 * good / (good + bad):.1f} %", "Notch: 6 o'clock")):
        d.text((lx, 170 + 28 * k), line, font=font(15), fill="#1d2733")
    im.save(out(doc, name), optimize=True)
    label(doc, name, "map")  # #391: the gold label, values on a wafer


def micrograph(doc: str, name: str, kind: str, seed: int, mag: str, scale: str) -> None:
    rng = np.random.default_rng(seed)
    w, h = 900, 640
    img = np.full((h, w), 70.0)
    if kind == "lines":
        for x in range(0, w, 60):
            img[:, x + 8 : x + 34] = 175
    elif kind == "bridge":
        for x in range(0, w, 90):
            img[:, x + 10 : x + 50] = 170
        img[300:340, 230:280] = 170
    yy, xx = np.mgrid[0:h, 0:w]
    if kind == "particle":
        img += 120 * np.exp(-(((xx - 470) ** 2 + (yy - 300) ** 2) / (2 * 55**2)))
        img += 40 * np.exp(-(((xx - 520) ** 2 + (yy - 270) ** 2) / (2 * 20**2)))
    pic = Image.fromarray(np.clip(img + rng.normal(0, 22, img.shape), 0, 255).astype("uint8"))
    pic = pic.filter(ImageFilter.GaussianBlur(2.2)).convert("RGB")
    canvas = Image.new("RGB", (w, h + 50), "black")
    canvas.paste(pic, (0, 0))
    d = ImageDraw.Draw(canvas)
    d.text((16, h + 14), f"SE   5.0 kV   {mag}   WD 6.2 mm   {name.split('.')[0].upper()}", font=font(17, mono=True), fill="white")
    d.rectangle([w - 230, h + 30, w - 80, h + 36], fill="white")
    d.text((w - 190, h + 8), scale, font=font(16, mono=True), fill="white")
    canvas.save(out(doc, name), quality=88)
    label(doc, name, "photo")


def icon(doc: str, name: str, text: str, color: str, glyph: str) -> None:
    im = Image.new("RGB", (64, 64), "white")
    d = ImageDraw.Draw(im)
    d.ellipse([4, 4, 60, 60], fill=color)
    if glyph == "check":
        d.line([(18, 33), (28, 44), (47, 21)], fill="white", width=6)
    elif glyph == "cross":
        d.line([(20, 20), (44, 44)], fill="white", width=6)
        d.line([(44, 20), (20, 44)], fill="white", width=6)
    else:
        d.text((32 - d.textlength(text, font=font(22, True)) / 2, 18), text, font=font(22, True), fill="white")
    im.save(out(doc, name), optimize=True)
    label(doc, name, "other", has_text=glyph == "text")


def table_image(doc: str, name: str, title: str, headers: list[str], rows: list[list[str]], widths: list[int]) -> None:
    w, rh = sum(widths) + 40, 34
    im = Image.new("RGB", (w, 80 + rh * (len(rows) + 1)), "white")
    d = ImageDraw.Draw(im)
    d.text((20, 18), title, font=font(18, True), fill="black")
    y = 56
    for r, row in enumerate([headers, *rows]):
        x = 20
        for cell, wd in zip(row, widths, strict=True):
            d.rectangle([x, y, x + wd, y + rh], outline="black", fill="#e8e8e8" if r == 0 else "white")
            d.text((x + 8, y + 8), cell, font=font(15, bold=r == 0), fill="black")
            x += wd
        y += rh
    im.save(out(doc, name), optimize=True)
    label(doc, name, "table")


# --- charts --------------------------------------------------------------------------------------


def chart_save(fig, doc: str, name: str, values: list[dict], lines: list | None = None) -> None:
    fig.tight_layout()
    fig.savefig(out(doc, name))
    plt.close(fig)
    label(doc, name, "chart", values=values, lines=lines)


def line_chart(doc, name, title, xlabel, ylabel, x, series: dict[str, list[float]], limits=None, numeric_x=False):
    fig, ax = plt.subplots(figsize=(8, 4.2))
    for s, ys in series.items():
        ax.plot(x, ys, marker="o", label=s)
    for text, v, style in limits or []:
        ax.axhline(v, color="#c0392b", linestyle=style, linewidth=1)
        ax.text(x[-1] if numeric_x else len(x) - 1, v, f" {text}={v}", va="bottom", ha="right", fontsize=9, color="#c0392b")
    ax.set(title=title, xlabel=xlabel, ylabel=ylabel)
    ax.grid(alpha=0.3)
    if len(series) > 1:
        ax.legend()
    plt.setp(ax.get_xticklabels(), rotation=0 if numeric_x else 45, ha="center" if numeric_x else "right")
    one = len(series) == 1
    vals = [{"series": None if one else s, "category": None if numeric_x else str(c), "x": float(c) if numeric_x else None,
             "value": v} for s, ys in series.items() for c, v in zip(x, ys, strict=True)]  # fmt: skip
    chart_save(fig, doc, name, vals, [{"label": t, "value": v} for t, v, _ in limits or []])


def bar_chart(doc, name, title, xlabel, ylabel, cats, series: dict[str, list[float]], annotate=True, ylim=None):
    fig, ax = plt.subplots(figsize=(8, 4.2))
    width = 0.8 / len(series)
    for k, (s, ys) in enumerate(series.items()):
        pos = [i + (k - (len(series) - 1) / 2) * width for i in range(len(cats))]
        bars = ax.bar(pos, ys, width, label=s)
        if annotate:
            ax.bar_label(bars, fontsize=8)
    ax.set_xticks(range(len(cats)), cats)
    ax.set(title=title, xlabel=xlabel, ylabel=ylabel)
    if ylim:
        ax.set_ylim(*ylim)
    ax.grid(axis="y", alpha=0.3)
    if len(series) > 1:
        ax.legend()
    one = len(series) == 1
    vals = [{"series": None if one else s, "category": c.replace("\n", " "), "x": None, "value": v}
            for s, ys in series.items() for c, v in zip(cats, ys, strict=True)]  # fmt: skip
    chart_save(fig, doc, name, vals)


# --- the documents' images -----------------------------------------------------------------------


def s01() -> None:
    doc = "s01-etch-daily-check"
    s = Screen(1100, 640, "設備自動化系統", "ET-03 乾式蝕刻機台 — 主畫面", ["機台總覽", "Chamber 狀態", "Recipe 管理", "點檢紀錄", "警報"], 0)
    for k, (t, v, c) in enumerate((("Chamber A", "Processing", "#2e8b57"), ("Chamber B", "Idle", "#2f6fb2"),
                                   ("Chamber C", "PM", "#c0392b"), ("Load Lock", "Vacuum OK", "#2e8b57"))):  # fmt: skip
        s.tile(200 + k * 220, 100, 200, 84, t, v, c)
    s.table(200, 210, ["項目", "Chamber A", "Chamber B", "Chamber C"],
            [["目前 Recipe", "ETX-OX-210", "—", "—"], ["Wafer 數 (今日)", "214", "188", "0"],
             ["RF 累計時數 (h)", "1,284.5", "1,102.0", "0.0"], ["上次濕式清潔", "11-14", "11-09", "11-20"],
             ["狀態", "正常", "正常", "異常"]], [200, 220, 220, 220], {3: "#c0392b"})  # fmt: skip
    s.button(200, 560, "開始點檢")
    s.button(330, 560, "列印報表", primary=False)
    s.save(doc, "etch-main-screen.png")

    s = Screen(1100, 560, "Equipment Automation", "Chamber A — Live Parameters", ["Overview", "Chamber A", "Chamber B", "Chamber C", "Alarms"], 1, "eng-114")
    s.table(200, 100, ["Parameter", "Set", "Actual", "Unit", "Limit", "Status"],
            [["Chamber pressure", "15.0", "15.2", "mTorr", "±1.0", "OK"], ["RF source power", "800", "798", "W", "±2 %", "OK"],
             ["RF bias power", "150", "151", "W", "±2 %", "OK"], ["He backside", "8.0", "9.6", "Torr", "±1.0", "ALARM"],
             ["ESC temperature", "40.0", "40.3", "°C", "±1.5", "OK"], ["Wall temperature", "60.0", "59.8", "°C", "±2.0", "OK"],
             ["Reflected power", "—", "6", "W", "< 20", "OK"]], [210, 90, 90, 90, 110, 110], {5: "#c0392b"})  # fmt: skip
    s.save(doc, "chamber-status-en.png")

    s = Screen(1100, 600, "設備自動化系統", "點檢紀錄", ["機台總覽", "Chamber 狀態", "Recipe 管理", "點檢紀錄", "警報"], 3)
    s.dialog("洩漏率測試 (Leak Rate Check) — Chamber A",
             ["抽氣至基準壓力：0.4 mTorr", "隔離後靜置：120 秒", "壓力上升：1.6 mTorr", "洩漏率：0.8 mTorr/min  (上限 2.0)", "判定：PASS"],
             ["重新測試", "確認並記錄"])  # fmt: skip
    s.save(doc, "leak-check-dialog.png")

    s = Screen(1100, 520, "Metrology", "Particle Check — Monitor Wafer PM-0412", ["Overview", "Particle", "Thickness", "History"], 1, "eng-114")
    s.table(200, 100, ["Size bin (µm)", "Pre count", "Post count", "Adders", "Limit", "Result"],
            [["0.06 – 0.09", "12", "19", "7", "≤ 15", "PASS"], ["0.09 – 0.16", "5", "9", "4", "≤ 10", "PASS"],
             ["0.16 – 0.50", "2", "3", "1", "≤ 5", "PASS"], ["> 0.50", "0", "0", "0", "≤ 1", "PASS"],
             ["Total", "19", "31", "12", "≤ 25", "PASS"]], [150, 110, 110, 100, 100, 100])  # fmt: skip
    s.save(doc, "particle-result-en.png")

    icon(doc, "ok.png", "", "#2e8b57", "check")
    icon(doc, "ng.png", "", "#c0392b", "cross")
    days = [f"11-{d:02d}" for d in range(7, 21)]
    leak = [0.6, 0.7, 0.6, 0.8, 0.7, 0.9, 0.8, 1.0, 1.1, 0.9, 1.2, 1.3, 1.1, 0.8]
    line_chart(doc, "leak-rate-trend.png", "Chamber A 洩漏率趨勢", "日期", "洩漏率 (mTorr/min)", days, {"Chamber A": leak},
               limits=[("上限", 2.0, "--"), ("警戒", 1.5, ":")])  # fmt: skip


def s02() -> None:
    doc = "s02-cvd-recipe-change"
    s = Screen(1180, 620, "Recipe 管理系統", "Recipe 編輯：CVD-OX-450 (版本 7 → 8 草稿)", ["Recipe 清單", "編輯", "比對", "變更申請", "簽核"], 1, "pe-033")
    s.table(200, 100, ["Step", "名稱", "時間 (s)", "壓力 (Torr)", "RF (W)", "SiH4 (sccm)", "N2O (sccm)", "溫度 (°C)"],
            [["1", "Stabilize", "20", "2.4", "0", "0", "1500", "400"], ["2", "Pre-coat", "15", "2.4", "320", "180", "1500", "400"],
             ["3", "Main dep", "62", "2.6", "350 → 380", "210", "1800", "400"], ["4", "Purge", "10", "2.4", "0", "0", "0", "400"],
             ["5", "Pump", "8", "base", "0", "0", "0", "400"]], [60, 120, 90, 110, 110, 120, 120, 100])  # fmt: skip
    s.d.rectangle([200, 300, 1150, 340], fill="#fff4d6", outline="#c08a00")
    s.d.text((214, 310), "變更：Step 3 RF 350 → 380 W，主沉積時間 62 s 不變；需附 DOE 結果與厚度均勻度資料。", font=font(15), fill="#7a5600")
    s.button(200, 360, "儲存草稿")
    s.button(320, 360, "送出變更申請", primary=False)
    s.save(doc, "recipe-editor.png")

    s = Screen(1100, 640, "Recipe 管理系統", "變更申請單 RCR-2611-0042", ["Recipe 清單", "編輯", "比對", "變更申請", "簽核"], 3, "pe-033")
    s.form(200, 100, [("申請人", "製程工程 pe-033"), ("機台群組", "CVD-02, CVD-05"), ("Recipe", "CVD-OX-450 v7 → v8"),
                      ("變更類別", "參數調整 (Class B)"), ("影響產品", "所有使用 OX-450 的流程"), ("試產批號", "TL2611-07, TL2611-09"),
                      ("預計生效", "2026-12-01")])  # fmt: skip
    s.button(200, 440, "送出")
    s.button(290, 440, "取消", primary=False)
    s.save(doc, "change-request-form.png")

    s = Screen(1100, 520, "Recipe Management", "Approvals — RCR-2611-0042", ["Recipes", "Editor", "Compare", "Requests", "Approvals"], 4, "qa-007")
    s.table(200, 100, ["Step", "Role", "Approver", "Decision", "Time"],
            [["1", "Process owner", "pe-lead-02", "Approved", "11-21 09:12"], ["2", "Module manager", "mm-cvd", "Approved", "11-21 13:40"],
             ["3", "Quality", "qa-007", "Pending", "—"], ["4", "Integration", "pi-004", "Not started", "—"]], [70, 180, 160, 140, 150])  # fmt: skip
    s.button(200, 280, "Approve")
    s.button(310, 280, "Reject", primary=False)
    s.save(doc, "approval-list-en.png")

    s = Screen(900, 360, "Recipe 管理系統", "簽核流程", ["簽核"], 0, "qa-007")
    for k, t in enumerate(("申請人", "製程負責人", "模組主管", "品保", "整合")):
        s.d.rounded_rectangle([200 + k * 135, 150, 310 + k * 135, 200], 6, fill="#e6eef8" if k < 3 else "#f0f0f0", outline="#2f6fb2")
        s.d.text((215 + k * 135, 165), t, font=font(15), fill="#1d2733")
        if k:
            s.d.line([(312 + (k - 1) * 135, 175), (198 + k * 135, 175)], fill="#4a5563", width=2)
    s.d.text((200, 240), "目前關卡：品保 (qa-007)  已等待 1 天 4 小時", font=font(15), fill="#7a5600")
    s.im.save(out(doc, "sign-flow.png"), optimize=True)  # used only by an HTML <img>: no label, no gold

    im = Image.new("RGB", (760, 440), "white")
    d = ImageDraw.Draw(im)
    d.text((20, 16), "膜層結構示意 (Film Stack, 未依比例)", font=font(20, True), fill="#1d2733")
    layers = [("SiN 保護層  120 nm", "#9ec5e8", 40), ("USG 氧化層  450 nm  ← 本 Recipe", "#f6d58e", 90),
              ("金屬層  300 nm", "#b0b0b0", 60), ("ILD 氧化層  600 nm", "#f2e6c4", 100), ("Si 基板", "#7d8a99", 80)]  # fmt: skip
    y = 60
    for text, color, h in layers:
        d.rectangle([60, y, 460, y + h], fill=color, outline="#333")
        d.text((480, y + h / 2 - 10), text, font=font(16), fill="#1d2733")
        y += h
    im.save(out(doc, "film-stack.png"), optimize=True)
    label(doc, "film-stack.png", "diagram")

    sites = [f"P{i}" for i in range(1, 10)]
    before = [452.1, 449.8, 447.5, 450.6, 455.0, 446.9, 451.2, 448.3, 453.7]
    after = [450.4, 450.9, 449.7, 450.2, 451.6, 449.3, 450.8, 449.9, 451.1]
    bar_chart(doc, "thickness-uniformity.png", "九點厚度：v7 與 v8 草稿", "量測點", "厚度 (nm)", sites,
              {"v7": before, "v8 草稿": after}, annotate=False, ylim=(440, 460))  # fmt: skip

    svg = """<svg xmlns="http://www.w3.org/2000/svg" width="760" height="140" font-family="sans-serif" font-size="15">
  <rect width="760" height="140" fill="white"/>
  <text x="20" y="26" font-size="18" font-weight="bold">CVD 氧化層流程</text>
"""
    for k, t in enumerate(("前清洗", "預熱", "沉積", "冷卻", "厚度量測")):
        x = 20 + k * 150
        svg += f'  <rect x="{x}" y="60" width="110" height="44" rx="6" fill="#e6eef8" stroke="#2f6fb2"/>\n'
        svg += f'  <text x="{x + 55}" y="88" text-anchor="middle">{t}</text>\n'
        if k:
            svg += f'  <line x1="{x - 40}" y1="82" x2="{x - 4}" y2="82" stroke="#4a5563" stroke-width="2"/>\n'
    out(doc, "process-flow.svg").write_text(svg + "</svg>\n")
    label(doc, "process-flow.svg", "diagram")


def s03() -> None:
    doc = "s03-wafer-defect-review"
    wafer_map(doc, "wafermap-center.png", "center", "LT2611-A  W07", 7)
    wafer_map(doc, "wafermap-edge.png", "edge", "LT2611-A  W12", 12)
    wafer_map(doc, "wafermap-scratch.png", "scratch", "LT2611-C  W03", 3)
    micrograph(doc, "sem-particle.jpg", "particle", 1, "x30.0k", "500 nm")
    micrograph(doc, "sem-bridge.jpg", "bridge", 2, "x50.0k", "200 nm")
    icon(doc, "icon-defect.png", "D", "#8e44ad", "text")
    im = Image.new("RGB", (420, 200), "white")
    d = ImageDraw.Draw(im)
    d.text((16, 12), "Wafer Map 圖例", font=font(18, True), fill="#1d2733")
    for k, (t, c) in enumerate((("Pass (Bin 1)", "#5cb85c"), ("Fail (Bin 7)", "#d64545"), ("未測 / 邊緣", "#f2f2f2"))):
        d.rectangle([20, 54 + 42 * k, 48, 82 + 42 * k], fill=c, outline="#555")
        d.text((62, 56 + 42 * k), t, font=font(16), fill="#1d2733")
    im.save(out(doc, "wafermap-legend.png"), optimize=True)
    label(doc, "wafermap-legend.png", "other")  # #391: only a legend

    cats = ["Particle", "Bridge", "Scratch", "Residue", "Pattern\nmissing", "Other"]
    bar_chart(doc, "defect-pareto.png", "缺陷分類 Pareto (第 47 週)", "缺陷類別", "顆數", cats, {"count": [148, 62, 37, 21, 9, 6]})
    weeks = [f"W{w}" for w in range(38, 48)]
    line_chart(doc, "defect-density-trend.png", "缺陷密度趨勢", "週", "D0 (defects/cm²)", weeks,
               {"Line 1": [0.12, 0.11, 0.13, 0.10, 0.09, 0.11, 0.14, 0.16, 0.12, 0.10],
                "Line 2": [0.08, 0.09, 0.08, 0.10, 0.09, 0.08, 0.07, 0.09, 0.08, 0.07]})  # fmt: skip

    s = Screen(1100, 620, "Defect Review", "Review Station — LT2611-A W07", ["Lots", "Review", "Classify", "Reports"], 1, "yd-018")
    s.d.rectangle([200, 100, 600, 500], fill="#202020")
    s.d.text((214, 112), "Defect #0031  (x=12.4 mm, y=-3.8 mm)", font=font(14, mono=True), fill="white")
    s.d.ellipse([360, 260, 450, 340], fill="#bdbdbd")
    s.table(620, 100, ["Field", "Value"], [["Defect ID", "0031"], ["Size", "0.21 µm"], ["Layer", "M1 CMP"], ["Auto class", "Particle (0.87)"],
                                          ["Manual class", "—"], ["Die", "(14, 9)"]], [160, 260])  # fmt: skip
    s.button(620, 330, "Confirm class")
    s.button(770, 330, "Next defect", primary=False)
    s.save(doc, "review-station-en.png")

    s = Screen(1100, 560, "缺陷檢測系統", "人工分類", ["批次", "檢視", "分類", "報表"], 2, "yd-018")
    s.dialog("缺陷分類 — Defect #0031", ["自動分類：Particle (信心 0.87)", "請選擇人工分類：", "  ( ) Particle   ( ) Bridge   ( ) Scratch",
                                         "  ( ) Residue    ( ) 其他：________", "備註：位於晶粒邊緣，疑似 CMP 後殘留"],
             ["略過", "儲存分類"], w=560)  # fmt: skip
    s.save(doc, "classify-dialog.png")


def s04() -> None:
    doc = "s04-litho-cd-spc"
    lots = [f"L{n:02d}" for n in range(1, 21)]
    cd = [45.1, 44.8, 45.3, 45.0, 44.6, 45.2, 45.4, 44.9, 45.0, 45.5, 45.7, 45.9, 46.1, 45.8, 46.3, 45.2, 45.0, 44.7, 45.1, 44.9]
    line_chart(doc, "xbar-chart.png", "CD X-bar 管制圖 (Layer M1, 目標 45.0 nm)", "批次", "CD 平均 (nm)", lots, {"X-bar": cd},
               limits=[("UCL", 46.2, "--"), ("CL", 45.0, "-"), ("LCL", 43.8, "--")])  # fmt: skip
    centres = [43.75, 44.25, 44.75, 45.25, 45.75, 46.25]
    counts = [3, 11, 27, 31, 18, 6]
    fig, ax = plt.subplots(figsize=(8, 4.2))
    bars = ax.bar(centres, counts, width=0.48, color="#5b8ec9", edgecolor="#2a4d75")
    ax.bar_label(bars)
    ax.set(title="CD 分佈 (96 點)", xlabel="CD (nm)", ylabel="點數")
    chart_save(fig, doc, "cd-histogram.png", [{"series": None, "category": None, "x": c, "value": n} for c, n in zip(centres, counts, strict=True)])
    xs = [-2.1, 1.4, 0.3, 3.0, -1.2, 2.2, -0.4, 1.0, -2.8, 0.6]
    ys = [1.2, -0.8, 2.5, 0.4, -1.9, 1.6, -0.2, -2.4, 0.9, 1.1]
    fig, ax = plt.subplots(figsize=(5.6, 5.2))
    ax.scatter(xs, ys, color="#c0392b")
    ax.add_patch(plt.Circle((0, 0), 3.5, fill=False, linestyle="--"))
    ax.text(2.5, 3.0, "規格 3.5 nm", fontsize=9)
    ax.axhline(0, color="#999", lw=0.6)
    ax.axvline(0, color="#999", lw=0.6)
    ax.set(title="疊對誤差 (10 個量測點)", xlabel="X 誤差 (nm)", ylabel="Y 誤差 (nm)", xlim=(-4.5, 4.5), ylim=(-4.5, 4.5))
    ax.set_aspect("equal")
    chart_save(fig, doc, "overlay-scatter.png", [{"series": None, "category": None, "x": x, "value": y} for x, y in zip(xs, ys, strict=True)])
    table_image(doc, "cd-spec-table.png", "CD 規格表 (節錄)", ["Layer", "目標 (nm)", "下限", "上限", "量測點數", "抽樣"],
                [["Poly", "38.0", "36.5", "39.5", "13", "每批 2 片"], ["M1", "45.0", "43.8", "46.2", "13", "每批 2 片"],
                 ["Via1", "52.0", "50.0", "54.0", "9", "每批 1 片"], ["M2", "56.0", "54.3", "57.7", "9", "每批 1 片"]],
                [90, 110, 80, 80, 110, 120])  # fmt: skip
    micrograph(doc, "line-space-topdown.jpg", "lines", 4, "x100k", "100 nm")

    s = Screen(1100, 600, "CD-SEM Recipe Viewer", "Measurement — LT2611-B W04 Site 07", ["Jobs", "Measure", "Results", "Recipes"], 1, "li-052")
    tile = Image.open(out(doc, "line-space-topdown.jpg")).resize((420, 330))
    s.im.paste(tile, (200, 100))
    s.d = ImageDraw.Draw(s.im)
    s.d.line([(290, 260), (370, 260)], fill="#00ff66", width=2)
    s.table(640, 100, ["Item", "Value"], [["Target CD", "45.0 nm"], ["Measured", "45.7 nm"], ["LWR (3σ)", "3.1 nm"], ["Algorithm", "Threshold 50 %"],
                                          ["Focus offset", "+0.02 µm"], ["Status", "OK"]], [170, 230])  # fmt: skip
    s.save(doc, "cdsem-screen-en.png")

    s = Screen(1100, 520, "SPC 監控系統", "SPC 警報", ["管制圖", "警報", "OCAP", "報表"], 1, "li-052")
    s.table(200, 100, ["時間", "管制圖", "規則", "數值", "狀態"],
            [["11-19 14:02", "M1 CD X-bar", "連續 7 點高於中心線", "45.9", "異常"], ["11-19 15:30", "M1 CD X-bar", "單點超出 UCL", "46.3", "超規"],
             ["11-18 09:10", "Poly CD Range", "—", "1.1", "正常"]], [130, 160, 260, 90, 100], {4: "#c0392b"})  # fmt: skip
    s.button(200, 250, "開立 OCAP")
    s.save(doc, "spc-alarm.png")


def s05() -> None:
    doc = "s05-tool-alarm-runbook"
    s = Screen(1140, 560, "設備監控", "警報清單", ["機台總覽", "警報", "維修單", "知識庫"], 1, "eq-207")
    s.table(200, 100, ["時間", "機台", "警報碼", "說明", "等級", "狀態"],
            [["08:12:44", "ET-03", "A2107", "He backside 壓力超出範圍", "Critical", "未處理"], ["08:05:10", "CVD-05", "W0331", "RF 反射功率偏高", "Warning", "已確認"],
             ["07:58:02", "IMP-01", "A1120", "真空閥位置不符", "Critical", "處理中"], ["07:40:19", "CMP-02", "W0710", "研磨墊壽命剩 5 %", "Warning", "已確認"]],
            [100, 90, 90, 330, 100, 100], {4: "#c0392b"})  # fmt: skip
    s.save(doc, "alarm-list.png")
    terminal(doc, "terminal-log-en.png", "eap-gw-01: tail -f eap.log", [
        "$ tail -n 12 /var/log/eap/et03.log",
        "2026-11-20 08:12:41 INFO  ET-03 CH-A step=3 recipe=ETX-OX-210",
        "2026-11-20 08:12:43 WARN  ET-03 CH-A He backside 9.1 Torr (set 8.0)",
        "2026-11-20 08:12:44 ERROR ET-03 CH-A alarm A2107 raised: He backside out of range",
        "2026-11-20 08:12:44 INFO  ET-03 CH-A wafer W07 aborted at step 3, 31.5 s",
        "2026-11-20 08:12:45 INFO  ET-03 state RUN -> DOWN (reason=ALARM)",
        "2026-11-20 08:12:45 INFO  host notified: lot LT2611-A hold requested",
        "$ eapctl status ET-03",
        "ET-03  state=DOWN  alarm=A2107  since=08:12:45  lot=LT2611-A",
    ])
    s = Screen(1100, 520, "Equipment Monitor", "Equipment State — Etch Bay", ["Bays", "Etch", "CVD", "Implant", "CMP"], 1, "eq-207")
    for k, (t, v, c) in enumerate((("ET-01", "RUN", "#2e8b57"), ("ET-02", "IDLE", "#2f6fb2"), ("ET-03", "DOWN", "#c0392b"),
                                   ("ET-04", "PM", "#c08a00"), ("ET-05", "RUN", "#2e8b57"), ("ET-06", "ENG", "#7f8c8d"))):  # fmt: skip
        s.tile(200 + (k % 3) * 290, 110 + (k // 3) * 110, 270, 90, t, v, c)
    s.d.text((200, 350), "Availability today: 71.4 %    MTTR (7 d): 2.6 h    Open alarms: 3", font=font(16), fill="#1d2733")
    s.save(doc, "equipment-state-en.png")
    s = Screen(1100, 600, "設備監控", "新增維修單", ["機台總覽", "警報", "維修單", "知識庫"], 2, "eq-207")
    s.form(200, 100, [("機台", "ET-03 Chamber A"), ("警報碼", "A2107"), ("現象", "He backside 壓力 9.1 Torr，高於設定 8.0"),
                      ("初判原因", "ESC 表面污染或 O-ring 老化"), ("處置", "停機，執行 ESC 清潔與洩漏測試"), ("影響批次", "LT2611-A (1 片中斷)")], box_w=440)  # fmt: skip
    s.button(200, 400, "送出維修單")
    s.save(doc, "maintenance-ticket.png")
    boxes_and_arrows(doc, "alarm-flowchart.png", {
        "a": (380, 80, "收到 Critical 警報", "round"), "b": (380, 180, "機台已自動停機？", "diamond"),
        "c": (700, 180, "手動將機台設為 DOWN", "box"), "d": (380, 290, "批次 Hold 並通知值班工程師", "box"),
        "e": (380, 400, "15 分鐘內可排除？", "diamond"), "f": (700, 400, "開維修單，升級主管", "box"),
        "g": (380, 510, "復機檢查後放行", "round"),
    }, [("a", "b", ""), ("b", "c", "否"), ("b", "d", "是"), ("c", "d", ""), ("d", "e", ""), ("e", "f", "否"), ("e", "g", "是")],
        (900, 570), "機台 Critical 警報處理流程")  # fmt: skip
    bar_chart(doc, "alarm-count-by-tool.png", "上週警報數 (依機台)", "機台", "次數", ["ET-01", "ET-02", "ET-03", "CVD-02", "CVD-05", "IMP-01"],
              {"Critical": [2, 1, 6, 0, 1, 3], "Warning": [7, 4, 9, 5, 8, 2]})  # fmt: skip


def s06() -> None:
    doc = "s06-lot-hold-release"
    s = Screen(1140, 560, "製造執行系統", "批次查詢", ["批次查詢", "Hold / Release", "批次歷程", "報表"], 0, "mfg-311")
    s.form(200, 100, [("批號", "LT2611-A"), ("產品", "PRD-77X")], box_w=260)
    s.table(200, 210, ["批號", "片數", "目前站點", "狀態", "優先級", "Hold 代碼"],
            [["LT2611-A", "24", "ETCH-M1", "HOLD", "一般", "EQ-ALM"], ["LT2611-B", "25", "LITHO-M2", "RUN", "急件", "—"],
             ["LT2611-C", "25", "CMP-M1", "HOLD", "一般", "QA-DEF"]], [130, 70, 140, 90, 90, 120], {3: "#c0392b"})  # fmt: skip
    s.save(doc, "lot-query.png")
    s = Screen(1100, 560, "製造執行系統", "Hold / Release", ["批次查詢", "Hold / Release", "批次歷程", "報表"], 1, "mfg-311")
    s.dialog("Hold 批次 LT2611-A", ["Hold 代碼：EQ-ALM  (機台警報)", "原因：ET-03 A2107，1 片在 Step 3 中斷", "負責單位：設備工程",
                                    "預計排除：2026-11-20 12:00", "通知：值班工程師、生產管制"], ["取消", "確認 Hold"])  # fmt: skip
    s.save(doc, "hold-dialog.png")
    s = Screen(1100, 520, "Manufacturing Execution", "Release Approval — LT2611-A", ["Lot query", "Hold / Release", "History"], 1, "qa-007")
    s.table(200, 100, ["Check", "Owner", "Result"], [["Tool recovered (ET-03)", "Equipment", "Done"], ["Aborted wafer W07 dispositioned", "Process", "Scrap"],
                                                     ["Inline inspection of W06, W08", "Yield", "Pass"], ["Hold code cleared", "Quality", "Pending"]], [330, 160, 140])  # fmt: skip
    s.button(200, 280, "Release lot")
    s.button(330, 280, "Keep on hold", primary=False)
    s.save(doc, "release-approval-en.png")
    s = Screen(1140, 520, "製造執行系統", "批次歷程 LT2611-A", ["批次查詢", "Hold / Release", "批次歷程", "報表"], 2, "mfg-311")
    s.table(200, 100, ["時間", "事件 Event", "站點", "操作者", "備註"],
            [["11-20 06:30", "Track in", "ETCH-M1", "mfg-102", "ET-03 CH-A"], ["11-20 08:12", "Hold", "ETCH-M1", "system", "EQ-ALM A2107"],
             ["11-20 11:05", "Split", "ETCH-M1", "pe-033", "W07 → LT2611-A.1"], ["11-20 11:40", "Release", "ETCH-M1", "qa-007", "W07 scrap"],
             ["11-20 11:52", "Track in", "ETCH-M1", "mfg-102", "ET-05 CH-B"]], [130, 140, 120, 110, 250])  # fmt: skip
    s.save(doc, "lot-history.png")
    boxes_and_arrows(doc, "lot-route.png", {
        "a": (90, 110, "清洗", "box"), "b": (240, 110, "黃光 M1", "box"), "c": (400, 110, "蝕刻 M1", "box"),
        "d": (560, 110, "去光阻", "box"), "e": (720, 110, "金屬沉積", "box"), "f": (720, 240, "CMP", "box"),
        "g": (560, 240, "缺陷檢測", "diamond"), "h": (340, 240, "Hold / 工程判定", "round"), "i": (560, 360, "下一層", "box"),
    }, [("a", "b", ""), ("b", "c", ""), ("c", "d", ""), ("d", "e", ""), ("e", "f", ""), ("f", "g", ""),
        ("g", "h", "超規"), ("g", "i", "通過")], (840, 420), "批次流程 (M1 模組)")  # fmt: skip


def s07() -> None:
    doc = "s07-fab-it-oncall"
    s = Screen(1200, 640, "Platform Monitoring", "Service Overview — last 6 h", ["Overview", "Services", "Alerts", "On-call"], 0, "sre-09")
    for k, (t, v, c) in enumerate((("MES API p95", "182 ms", "#2e8b57"), ("EAP gateway errors", "0.4 %", "#c08a00"),
                                   ("Queue backlog", "1,240", "#c0392b"), ("DB connections", "312 / 500", "#2f6fb2"))):  # fmt: skip
        s.tile(200 + k * 245, 100, 230, 84, t, v, c)
    rng = random.Random(9)
    for k, title in enumerate(("Requests / s", "Backlog")):
        x0 = 200 + k * 490
        s.d.rectangle([x0, 210, x0 + 470, 450], fill="white", outline="#d6dde6")
        s.d.text((x0 + 12, 218), title, font=font(14), fill="#5a6776")
        pts = [(x0 + 20 + i * 15, 420 - rng.randint(20, 150 if k else 120)) for i in range(29)]
        s.d.line(pts, fill="#3b82c4" if k == 0 else "#c0392b", width=2)
    s.table(200, 470, ["Alert", "Severity", "Since"], [["EAP queue backlog > 1000", "Critical", "07:55"], ["MES API p95 > 150 ms", "Warning", "08:20"]], [430, 150, 150], {1: "#c0392b"})  # fmt: skip
    s.save(doc, "monitoring-dashboard-en.png")
    s = Screen(1140, 560, "值班系統", "On-call 交接 (11-20 夜班 → 日班)", ["總覽", "交接", "事件", "排班"], 1, "sre-09")
    s.table(200, 100, ["事件", "狀態", "負責人", "下一步"],
            [["EAP 佇列積壓", "處理中", "sre-09", "擴充 consumer 至 6 個"], ["MES 報表延遲", "已緩解", "app-14", "觀察到 12:00"],
             ["備份失敗 (DB-03)", "已解決", "dba-02", "補跑完成，寫事後報告"]], [200, 110, 120, 330])  # fmt: skip
    s.d.text((200, 260), "交接重點：08:00 後 EAP 佇列仍高於 1,000，請日班先確認 consumer 擴充結果。", font=font(15), fill="#7a5600")
    s.save(doc, "oncall-handoff.png")
    terminal(doc, "kubectl-terminal-en.png", "ops-bastion: kubectl", [
        "$ kubectl -n eap get deploy eap-consumer",
        "NAME           READY   UP-TO-DATE   AVAILABLE   AGE",
        "eap-consumer   3/3     3            3           41d",
        "$ kubectl -n eap scale deploy eap-consumer --replicas=6",
        "deployment.apps/eap-consumer scaled",
        "$ kubectl -n eap get pods -l app=eap-consumer",
        "NAME                            READY   STATUS              RESTARTS   AGE",
        "eap-consumer-6d9f7c8b5-2kq7x    1/1     Running             0          41d",
        "eap-consumer-6d9f7c8b5-8vbnm    1/1     Running             0          41d",
        "eap-consumer-6d9f7c8b5-hx2lp    1/1     Running             0          41d",
        "eap-consumer-6d9f7c8b5-m4tqz    0/1     ContainerCreating   0          4s",
        "eap-consumer-6d9f7c8b5-r7wcd    0/1     ContainerCreating   0          4s",
        "eap-consumer-6d9f7c8b5-zt5fj    0/1     ContainerCreating   0          4s",
    ])
    boxes_and_arrows(doc, "architecture.png", {
        "t": (110, 120, "機台 (SECS/GEM)", "box"), "e": (330, 120, "EAP 閘道", "box"), "q": (540, 120, "訊息佇列", "box"),
        "m": (760, 120, "MES", "box"), "d": (760, 260, "資料庫", "box"), "w": (540, 260, "資料平台", "box"),
        "o": (330, 260, "監控與告警", "round"),
    }, [("t", "e", "事件"), ("e", "q", ""), ("q", "m", ""), ("m", "d", ""), ("q", "w", "複寫"), ("e", "o", "指標"), ("m", "o", "")],
        (900, 330), "廠務 IT 系統架構 (簡化)")  # fmt: skip
    hours = [f"{h:02d}:00" for h in range(0, 24, 2)]
    line_chart(doc, "latency-p95.png", "MES API 延遲 (p95)", "時間", "毫秒", hours,
               {"昨日": [120, 118, 115, 117, 130, 162, 175, 168, 150, 142, 135, 128],
                "今日": [125, 121, 119, 124, 141, 178, 196, 182, 160, 151, 140, 131]})  # fmt: skip
    bar_chart(doc, "queue-backlog.png", "EAP 佇列積壓 (每小時峰值)", "時間", "訊息數", ["05", "06", "07", "08", "09", "10"],
              {"backlog": [210, 380, 940, 1240, 860, 410]})  # fmt: skip
    causes = {"網路": 3, "資料庫": 5, "應用程式": 9, "設定變更": 6, "硬體": 2}
    fig, ax = plt.subplots(figsize=(6, 4.6))
    ax.pie(list(causes.values()), labels=list(causes), autopct=lambda p: f"{p * sum(causes.values()) / 100:.0f} 件", startangle=90)
    ax.set_title(f"近 30 天事件原因 (共 {sum(causes.values())} 件)")
    chart_save(fig, doc, "incident-causes.png", [{"series": None, "category": k, "x": None, "value": v} for k, v in causes.items()])


if __name__ == "__main__":
    for make in (s01, s02, s03, s04, s05, s06, s07):
        make()
    (HERE / "selfmade-labels.json").write_text(json.dumps(LABELS, ensure_ascii=False, indent=1) + "\n")
    print(sum(len(v) for v in LABELS.values()), "labelled images")
