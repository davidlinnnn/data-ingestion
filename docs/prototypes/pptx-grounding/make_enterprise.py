"""PROTOTYPE (#339): writes decks/e1-fab-zh.pptx once, a self-made deck in the ways enterprise
decks are often built: tables drawn from shapes or pasted as screenshots, process flows from
grouped shapes and connectors, callouts over pictures, rotated and overlapping text, text off
the slide or covered by a shape, numbers with units. The content is generic, invented process
wording; nothing comes from a company. Rerunning gives other bytes: the hash is in manifest.json.

    uv run --frozen --with python-pptx==1.0.2 python docs/prototypes/pptx-grounding/make_enterprise.py
"""

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.util import Emu, Pt

HERE = Path(__file__).parent
FONT = "/System/Library/Fonts/STHeiti Medium.ttc"
GREY, BLUE, WHITE = RGBColor(0x55, 0x55, 0x55), RGBColor(0x1F, 0x4E, 0x79), RGBColor(0xFF, 0xFF, 0xFF)


def pt(v: float) -> Emu:
    return Emu(int(v * 12700))


def text(slide, x, y, w, h, s, size=16, bold=False, color=None, rotation=0.0):
    tb = slide.shapes.add_textbox(pt(x), pt(y), pt(w), pt(h))
    tb.rotation = rotation
    tf = tb.text_frame
    tf.word_wrap = True
    for i, line in enumerate(s.split("\n")):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.text = line
        p.font.size, p.font.bold = Pt(size), bold
        if color:
            p.font.color.rgb = color
    return tb


def box(shapes, kind, x, y, w, h, s, fill=BLUE, size=14):
    shp = shapes.add_shape(kind, pt(x), pt(y), pt(w), pt(h))
    shp.fill.solid()
    shp.fill.fore_color.rgb = fill
    shp.line.color.rgb = GREY
    shp.text_frame.text = s
    for p in shp.text_frame.paragraphs:
        p.font.size, p.font.color.rgb = Pt(size), WHITE if fill == BLUE else GREY
    return shp


def png(draw_fn, size) -> io.BytesIO:
    img = Image.new("RGB", size, "white")
    draw_fn(ImageDraw.Draw(img), ImageFont.truetype(FONT, 26))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


def title(slide, s):
    slide.shapes.title.text = s


def main():
    prs = Presentation()
    prs.slide_width, prs.slide_height = pt(960), pt(540)
    only_title = prs.slide_layouts[5]

    # 1. cover
    s = prs.slides.add_slide(prs.slide_layouts[0])
    s.shapes.title.text = "薄膜站點月報"
    s.placeholders[1].text = "製程整合課 · 第 12 週"

    # 2. a table drawn from rectangles, one text per cell
    s = prs.slides.add_slide(only_title)
    title(s, "關鍵參數（以方框拼成的表）")
    rows = [["參數", "目標", "管制界限", "本週"], ["膜厚", "50 nm", "± 2 nm", "49.6 nm"],
            ["沉積溫度", "350 °C", "± 5 °C", "352 °C"], ["均勻度", "≤ 3%", "5%", "2.4%"]]  # fmt: skip
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            box(s.shapes, MSO_SHAPE.RECTANGLE, 80 + c * 200, 140 + r * 60, 200, 60, v,
                fill=BLUE if r == 0 else WHITE, size=16)  # fmt: skip
    s.notes_slide.notes_text_frame.text = "均勻度超過 3% 時先查腔體清潔紀錄。"

    # 3. a table pasted as a screenshot, with a caption
    s = prs.slides.add_slide(only_title)
    title(s, "機台稼動率（截圖）")
    shot = [["機台", "稼動率", "停機原因"], ["CVD-01", "91.2%", "定期保養"], ["CVD-02", "84.7%", "真空異常"]]

    def draw_table(d, f):
        for r, row in enumerate(shot):
            for c, v in enumerate(row):
                d.rectangle([20 + c * 260, 20 + r * 60, 20 + (c + 1) * 260, 20 + (r + 1) * 60], outline="black", width=2)
                d.text((32 + c * 260, 34 + r * 60), v, font=f, fill="black")

    s.shapes.add_picture(png(draw_table, (820, 220)), pt(80), pt(150), pt(615), pt(165))
    text(s, 80, 330, 600, 30, "資料來源：設備監控系統匯出", size=12)

    # 4. a process flow: grouped shapes, connectors, a decision and branch labels
    s = prs.slides.add_slide(only_title)
    title(s, "沉積後處理流程")
    g = s.shapes.add_group_shape()
    nodes = {}
    for i, name in enumerate(["清洗", "沉積", "量測"]):
        nodes[name] = box(g.shapes, MSO_SHAPE.ROUNDED_RECTANGLE, 60 + i * 190, 200, 130, 60, name)
    nodes["判定"] = box(g.shapes, MSO_SHAPE.DIAMOND, 630, 190, 120, 80, "膜厚合格？", size=12)
    nodes["下一站"] = box(g.shapes, MSO_SHAPE.ROUNDED_RECTANGLE, 800, 200, 120, 60, "送微影")
    nodes["重工"] = box(g.shapes, MSO_SHAPE.ROUNDED_RECTANGLE, 630, 360, 120, 60, "剝膜重工")
    for a, z in [("清洗", "沉積"), ("沉積", "量測"), ("量測", "判定"), ("判定", "下一站"), ("判定", "重工"), ("重工", "清洗")]:
        kind = MSO_CONNECTOR.ELBOW if (a, z) == ("重工", "清洗") else MSO_CONNECTOR.STRAIGHT
        cx = g.shapes.add_connector(kind, 0, 0, 0, 0)
        cx.begin_connect(nodes[a], 3 if (a, z) != ("判定", "重工") else 2)
        cx.end_connect(nodes[z], 1 if (a, z) != ("判定", "重工") else 0)
        if (a, z) == ("重工", "清洗"):
            cx.begin_connect(nodes[a], 1)
            cx.end_connect(nodes[z], 2)
    text(s, 755, 195, 40, 24, "是", size=12)
    text(s, 695, 300, 40, 24, "否", size=12)
    s.notes_slide.notes_text_frame.text = "重工最多一次；第二次不合格即報廢。"

    # 5. callouts over a picture
    s = prs.slides.add_slide(only_title)
    title(s, "晶圓缺陷分布")

    def draw_wafer(d, f):
        d.ellipse([40, 40, 440, 440], outline="black", width=3)
        for x, y in [(60, 220), (70, 180), (80, 300), (420, 240), (410, 200), (250, 240)]:
            d.ellipse([x - 8, y - 8, x + 8, y + 8], fill="red")

    s.shapes.add_picture(png(draw_wafer, (480, 480)), pt(120), pt(120), pt(360), pt(360))
    box(s.shapes, MSO_SHAPE.RECTANGULAR_CALLOUT, 420, 160, 200, 60, "缺陷集中於邊緣 5 mm", fill=WHITE, size=14)
    text(s, 520, 380, 300, 40, "良率 92.3%（目標 ≥ 90%）", size=18, bold=True)

    # 6. rotated and overlapping text
    s = prs.slides.add_slide(only_title)
    title(s, "趨勢摘要")
    text(s, 20, 260, 200, 30, "膜厚 (nm)", size=14, rotation=270)
    text(s, 300, 180, 300, 40, "上週偏厚 0.8 nm", size=18)
    text(s, 420, 200, 320, 40, "本週回到中心值", size=18)  # overlaps the box above
    text(s, 600, 380, 260, 40, "已調整沉積時間", size=16, rotation=-15)

    # 7. hidden backup
    s = prs.slides.add_slide(only_title)
    title(s, "備份：原始量測資料")
    text(s, 80, 150, 600, 40, "僅供內部查核")
    s._element.set("show", "0")

    # 8. text off the slide and text covered by a shape
    s = prs.slides.add_slide(only_title)
    title(s, "下週計畫")
    text(s, 80, 150, 600, 40, "• 更換 CVD-02 真空幫浦\n• 驗證新配方 Overlay < 3 nm (3σ)", size=18)
    text(s, -400, 200, 300, 40, "草稿：預算待核", size=16)  # off the slide
    text(s, 80, 320, 400, 40, "舊版計畫（作廢）", size=16)
    box(s.shapes, MSO_SHAPE.RECTANGLE, 70, 310, 440, 60, "", fill=WHITE)  # covers the line above

    out = HERE / "decks" / "e1-fab-zh.pptx"
    prs.save(out)
    print(out)


if __name__ == "__main__":
    main()
