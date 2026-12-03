"""PROTOTYPE (#331): writes the three fixture decks once. Their bytes are committed and their
hashes are in manifest.json; run.py checks the hashes and never calls this. Rerunning it gives
other bytes (python-pptx stamps the time), so do not, unless the fixtures are to be replaced.

    uv run --frozen --with python-pptx==1.0.2 python docs/prototypes/pptx-canonical-content/make_decks.py
"""

from pathlib import Path

from lxml import etree
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.oxml.ns import qn
from pptx.shapes.shapetree import SlideShapes
from pptx.util import Emu, Pt

HERE = Path(__file__).parent
DECKS = HERE / "decks"
ZH_FONT = "Microsoft JhengHei"  # a Windows font: the container has none, so it is substituted


def font(run_or_frame, name):
    runs = [r for p in run_or_frame.paragraphs for r in p.runs] if hasattr(run_or_frame, "paragraphs") else [run_or_frame]
    for run in runs:
        run.font.name = name
        rpr = run._r.get_or_add_rPr()
        ea = rpr.find(qn("a:ea"))
        if ea is None:
            ea = etree.SubElement(rpr, qn("a:ea"))
        ea.set("typeface", name)


def new_deck():
    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(12192000), Emu(6858000)  # 16:9, 960 x 540 pt
    return prs


def master_furniture(prs, footer, zh=False):
    """Footer text and a slide-number field drawn on the slide master, not on any slide."""
    master = prs.slide_master
    shapes = SlideShapes(master.shapes._spTree, master)  # MasterShapes has no add_textbox
    box = shapes.add_textbox(Emu(457200), Emu(6355080), Emu(5000000), Emu(320040))
    box.text_frame.text = footer
    box.text_frame.paragraphs[0].runs[0].font.size = Pt(11)
    if zh:
        font(box.text_frame, ZH_FONT)
    num = shapes.add_textbox(Emu(10900000), Emu(6355080), Emu(830000), Emu(320040))
    p = num.text_frame.paragraphs[0]._p
    fld = etree.SubElement(p, qn("a:fld"), id="{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}", type="slidenum")
    etree.SubElement(fld, qn("a:rPr"), lang="en-US", sz="1100")
    etree.SubElement(fld, qn("a:t")).text = "‹#›"


def hide(slide):
    slide._element.set("show", "0")


def bullets(slide, items, zh=False):
    """items: [(level, text)] into the body placeholder."""
    body = slide.placeholders[1].text_frame
    body.text = items[0][1]
    for level, text in items[1:]:
        p = body.add_paragraph()
        p.text, p.level = text, level
    body.paragraphs[0].level = items[0][0]
    if zh:
        font(body, ZH_FONT)


def title(slide, text, zh=False):
    slide.shapes.title.text = text
    if zh:
        font(slide.shapes.title.text_frame, ZH_FONT)


def node(shapes, text, x, y, w=1600000, h=640000, zh=False):
    s = shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Emu(x), Emu(y), Emu(w), Emu(h))
    s.text_frame.text = text
    if zh:
        font(s.text_frame, ZH_FONT)
    return s


def arrow(shapes, a, b, a_site=3, b_site=1, elbow=False):
    """A connector glued from a to b with an arrowhead at b. Sites: 0 top, 1 left, 2 bottom, 3 right."""
    kind = MSO_CONNECTOR.ELBOW if elbow else MSO_CONNECTOR.STRAIGHT
    c = shapes.add_connector(kind, 0, 0, 0, 0)
    c.begin_connect(a, a_site)
    c.end_connect(b, b_site)
    ln = c.line._get_or_add_ln()
    etree.SubElement(ln, qn("a:tailEnd"), type="triangle")
    return c


def label(shapes, text, x, y, zh=False):
    box = shapes.add_textbox(Emu(x), Emu(y), Emu(1100000), Emu(360000))
    box.text_frame.text = text
    if zh:
        font(box.text_frame, ZH_FONT)
    return box


def notes(slide, text, zh=False):
    tf = slide.notes_slide.notes_text_frame
    tf.text = text
    if zh:
        font(tf, ZH_FONT)


def png(path, lines, size=(800, 450)):
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 28)
    d.rectangle([20, 20, size[0] - 20, size[1] - 20], outline="black", width=3)
    for i, h in enumerate([120, 220, 180, 300]):
        d.rectangle([80 + i * 160, 380 - h, 180 + i * 160, 380], fill=(70, 110, 180))
    for i, line in enumerate(lines):
        d.text((60, 30 + i * 34), line, fill="black", font=f)
    img.save(path)


def picture(slide, path, x, y, w, alt):
    pic = slide.shapes.add_picture(str(path), Emu(x), Emu(y), width=Emu(w))
    pic._element.nvPicPr.cNvPr.set("descr", alt)
    return pic


TITLE, BODY, TITLE_ONLY = 0, 1, 5


def t1():
    """The #32 contract's PPTX case T1: slide 2 is the success/failure flow with its note."""
    prs = new_deck()
    master_furniture(prs, "內部文件 · 平台組", zh=True)
    s = prs.slides.add_slide(prs.slide_layouts[BODY])
    title(s, "文件處理與復原", zh=True)
    bullets(s, [(0, "處理流程分三段"), (1, "解析與擷取"), (1, "品質檢查"), (0, "失敗時通知負責人")], zh=True)

    s = prs.slides.add_slide(prs.slide_layouts[TITLE_ONLY])
    title(s, "發布判定流程", zh=True)
    sh = s.shapes
    proc = node(sh, "處理", 600000, 2700000, zh=True)
    qc = node(sh, "品質檢查", 3300000, 2700000, zh=True)
    arrow(sh, proc, qc)
    grp = sh.add_group_shape()
    pub = node(grp.shapes, "發布", 6600000, 1500000, zh=True)
    stop = node(grp.shapes, "停止並通知", 6600000, 3900000, w=2000000, zh=True)
    arrow(sh, qc, pub, a_site=0, b_site=1, elbow=True)
    arrow(sh, qc, stop, a_site=2, b_site=1, elbow=True)
    label(grp.shapes, "通過", 5000000, 1650000, zh=True)
    label(grp.shapes, "未通過", 5000000, 4300000, zh=True)
    notes(s, "此圖表示發布判定，不表示處理階段的重試政策。", zh=True)

    s = prs.slides.add_slide(prs.slide_layouts[BODY])  # hidden, in the middle
    title(s, "內部草稿：重試政策", zh=True)
    bullets(s, [(0, "重試次數待定，勿外流")], zh=True)
    hide(s)

    s = prs.slides.add_slide(prs.slide_layouts[BODY])
    title(s, "聯絡窗口", zh=True)
    bullets(s, [(0, "平台組：處理與發布"), (0, "資料組：來源與權限")], zh=True)
    notes(s, "窗口名單每季更新。", zh=True)
    prs.save(DECKS / "t1-flow-zh.pptx")


def d2():
    prs = new_deck()
    master_furniture(prs, "Ingestion review · internal")
    s = prs.slides.add_slide(prs.slide_layouts[TITLE])
    s.shapes.title.text = "Quarterly ingestion review"
    s.placeholders[1].text = "Platform team, Q4"

    s = prs.slides.add_slide(prs.slide_layouts[BODY])
    s.shapes.title.text = "What changed"
    bullets(s, [(0, "Parsing"), (1, "Table cell matching turned off"), (2, "Fewer merged cells split wrongly"),
                (1, "Code listings kept as code"), (0, "Admission"), (1, "Deletion scan runs hourly")])
    notes(s, "Mention that the cell matching change is measured, not assumed.")

    s = prs.slides.add_slide(prs.slide_layouts[TITLE_ONLY])
    s.shapes.title.text = "Throughput by stage"
    tbl = s.shapes.add_table(4, 3, Emu(600000), Emu(1600000), Emu(9000000), Emu(2400000)).table
    cells = [["Stage", "Median (s)", ""], ["parse", "41", "p95 88"], ["enrich", "120", "p95 300"], ["finalize", "3", "p95 5"]]
    for r, row in enumerate(cells):
        for c, text in enumerate(row):
            tbl.cell(r, c).text = text
    tbl.cell(0, 1).merge(tbl.cell(0, 2))

    s = prs.slides.add_slide(prs.slide_layouts[TITLE_ONLY])
    s.shapes.title.text = "Weekly volume"
    img = HERE / "decks" / "_d2-volume.png"
    png(img, ["Weekly documents (sketch)"])
    picture(s, img, 1500000, 1400000, 6000000, "Bar sketch of weekly document volume, four bars rising then falling")
    label(s.shapes, "Source: ops dashboard", 1500000, 5000000)
    img.unlink()

    s = prs.slides.add_slide(prs.slide_layouts[TITLE_ONLY])  # hidden, in the middle
    s.shapes.title.text = "Backup: raw numbers"
    label(s.shapes, "Kept for questions only", 600000, 1600000)
    hide(s)

    s = prs.slides.add_slide(prs.slide_layouts[TITLE_ONLY])
    s.shapes.title.text = "Failures by reason"
    data = CategoryChartData()
    data.categories = ["CANONICAL_INVALID", "TIMEOUT", "ARTIFACT_MISMATCH"]
    data.add_series("Q3", (4, 11, 1))
    data.add_series("Q4", (1, 6, 0))
    s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Emu(900000), Emu(1400000), Emu(8000000), Emu(4200000), data)
    notes(s, "Timeouts fell after the inference pool resize.")
    prs.save(DECKS / "d2-review-en.pptx")


def d3():
    prs = new_deck()
    master_furniture(prs, "部署檢查 · 第 3 版", zh=True)
    s = prs.slides.add_slide(prs.slide_layouts[TITLE])
    title(s, "部署檢查清單", zh=True)
    s.placeholders[1].text = "上線前逐項確認"
    font(s.placeholders[1].text_frame, ZH_FONT)

    s = prs.slides.add_slide(prs.slide_layouts[TITLE_ONLY])
    title(s, "環境與負責人", zh=True)
    tbl = s.shapes.add_table(3, 3, Emu(600000), Emu(1600000), Emu(9000000), Emu(1800000)).table
    for r, row in enumerate([["環境", "負責人", "核准"], ["測試", "平台組", "自動"], ["正式", "平台組＋資安", "人工"]]):
        for c, text in enumerate(row):
            tbl.cell(r, c).text = text
            font(tbl.cell(r, c).text_frame, ZH_FONT)

    s = prs.slides.add_slide(prs.slide_layouts[TITLE_ONLY])
    title(s, "上線步驟", zh=True)
    grp = s.shapes.add_group_shape()
    a = node(grp.shapes, "建置映像", 600000, 2600000, zh=True)
    b = node(grp.shapes, "掃描", 3000000, 2600000, zh=True)
    c = node(grp.shapes, "金絲雀 10%", 5400000, 2600000, zh=True)
    d = node(grp.shapes, "全量", 7800000, 2600000, zh=True)
    for x, y in [(a, b), (b, c), (c, d)]:
        arrow(s.shapes, x, y)
    r = node(s.shapes, "回滾", 5400000, 4400000, zh=True)
    arrow(s.shapes, c, r, a_site=2, b_site=0)
    label(s.shapes, "錯誤率 > 1%", 6100000, 3600000, zh=True)
    notes(s, "金絲雀階段至少觀察 30 分鐘；回滾不需要再次核准。", zh=True)

    s = prs.slides.add_slide(prs.slide_layouts[BODY])  # hidden, in the middle
    title(s, "舊版步驟（已廢止）", zh=True)
    bullets(s, [(0, "直接全量部署")], zh=True)
    hide(s)

    s = prs.slides.add_slide(prs.slide_layouts[TITLE_ONLY])
    title(s, "近一季失敗原因", zh=True)
    data = CategoryChartData()
    data.categories = ["映像掃描", "設定錯誤", "逾時"]
    data.add_series("次數", (3, 5, 2))
    s.shapes.add_chart(XL_CHART_TYPE.PIE, Emu(2500000), Emu(1400000), Emu(6000000), Emu(4400000), data)
    img = HERE / "decks" / "_d3-logo.png"
    png(img, ["OPS"], size=(300, 200))
    picture(s, img, 9800000, 1400000, 1500000, "維運組標誌")
    img.unlink()
    prs.save(DECKS / "d3-deploy-zh.pptx")


if __name__ == "__main__":
    DECKS.mkdir(exist_ok=True)
    t1(), d2(), d3()
    print(*sorted(p.name for p in DECKS.glob("*.pptx")))
