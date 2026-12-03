"""PROTOTYPE (#331): the colleague's model step, stood in by Claude Sonnet 5.5 (DEV). Each
rendered page image goes to the model alone; the parsed answer is cached under out/vlm/, so
run.py needs no key. Only the self-made fixture decks are sent.

    set -a; . ~/.config/kp-dev/anthropic.env; set +a
    uv run --frozen --with anthropic==2.16.0 python docs/prototypes/pptx-canonical-content/vlm.py
"""

import base64
import json
import sys
from pathlib import Path
from typing import Literal

import anthropic
from pydantic import BaseModel

HERE = Path(__file__).parent
MODEL = "claude-sonnet-5-5"
PROMPT = """This is one rendered presentation slide (1920 x 1080 pixels). List every region in
reading order. For each: its label; its text exactly as shown (empty for a picture or chart);
for a list item its indent level from 0; its box [left, top, right, bottom] in pixels; for a
table its rows of cell texts (a merged cell once, then empty strings); for a picture, chart or
diagram a description that keeps every node, arrow direction, branch label and value shown.
Read only what the image shows."""


class Region(BaseModel):
    label: Literal["title", "section_header", "text", "list_item", "table", "picture", "chart",
                   "diagram", "caption", "page_header", "page_footer", "page_number"]
    text: str
    level: int
    bbox: list[float]
    table: list[list[str]]
    description: str


class Page(BaseModel):
    regions: list[Region]


def read(png: Path) -> dict:
    client = anthropic.Anthropic()
    data = base64.standard_b64encode(png.read_bytes()).decode()
    msg = client.messages.parse(
        model=MODEL,
        max_tokens=16000,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}},
            {"type": "text", "text": PROMPT},
        ]}],
        output_format=Page,
    )
    if msg.stop_reason != "end_turn":
        sys.exit(f"{png}: stop_reason {msg.stop_reason}")
    return {"model": MODEL, "request_id": msg._request_id, **msg.parsed_output.model_dump()}


if __name__ == "__main__":
    out = HERE / "out" / "vlm"
    out.mkdir(parents=True, exist_ok=True)
    # Every CJK-font page, plus T1's page 2 without CJK fonts (the box glyphs case).
    pngs = sorted((HERE / "out" / "render" / "cjk").glob("*.png"))
    pngs.append(HERE / "out" / "render" / "plain" / "t1-flow-zh.p2.png")
    for png in pngs:
        target = out / f"{png.parent.name}-{png.stem}.json"
        if target.exists():
            continue
        target.write_text(json.dumps(read(png), ensure_ascii=False, indent=1) + "\n")
        print(target.name)
