"""Pack #351's gold items into labelling tasks, and merge the answers into gold.jsonl.

    gold.py pack GOLD_DIR                   write GOLD_DIR/packs/pack-NN.json
    gold.py merge GOLD_DIR [MODEL EFFORT]   read GOLD_DIR/out/pack-NN.json, write GOLD_DIR/gold.jsonl

Each task labels one pack by gold-instruction.md and writes out/pack-NN.json. Both commands
refuse unless every item of gold-items.json is there exactly once and every image has the
item's sha256. At merge, an item whose answer is missing or fails the schema goes to
packs/pack-retry.json and the merge exits 1; gold.jsonl is written only when all are valid.
"""

import hashlib
import json
import pathlib
import sys
from typing import Literal

from pydantic import BaseModel, ConfigDict, StrictBool, StrictStr, model_validator

HERE = pathlib.Path(__file__).resolve().parent


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sha256: StrictStr
    has_text: StrictBool
    transcript: StrictStr
    figure_type: Literal["chart", "diagram", "photo", "screenshot", "table", "other"]
    illegible: list[StrictStr]

    @model_validator(mode="after")
    def transcript_agrees_with_has_text(self):
        if self.has_text != bool(self.transcript.strip()):
            raise ValueError("has_text and transcript disagree")
        return self


def image(item: dict) -> pathlib.Path:
    """The item's file, after checking it still has the bytes that gold-items.json names."""
    root = pathlib.Path(item["root"]).expanduser()
    path = (root if root.is_absolute() else HERE / root) / item["path"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == item["sha256"], f"changed: {path}"
    return path


def pack(gold: pathlib.Path, items: list[dict], size: int = 8) -> int:
    packs = [items[i : i + size] for i in range(0, len(items), size)]
    seen = [item["sha256"] for group in packs for item in group]
    assert sorted(seen) == sorted({item["sha256"] for item in items}), "an item is missing or repeated"
    (gold / "packs").mkdir(parents=True, exist_ok=True)
    for number, group in enumerate(packs, 1):
        tasks = [{"sha256": item["sha256"], "image": str(image(item))} for item in group]
        (gold / "packs" / f"pack-{number:02d}.json").write_text(json.dumps(tasks, indent=1))
    print(len(packs), "packs,", len(items), "items")
    return 0


def merge(gold: pathlib.Path, items: list[dict], model: str, effort: str) -> int:
    provisional = {
        entry["sha256"]: entry["figure_type"]
        for doc in json.loads((HERE / "manifest.json").read_text())["documents"]
        for entry in doc["images"]
    }
    answers: dict[str, dict] = {}
    retry: dict[str, dict] = {}  # by sha256: a failed retry pack names the item again
    problems = []
    for pack in sorted((gold / "packs").glob("pack-*.json")):
        given = {task["sha256"]: task for task in json.loads(pack.read_text())}
        out = gold / "out" / pack.name
        raw = json.loads(out.read_text()) if out.exists() else []
        for entry in raw if isinstance(raw, list) else []:
            try:
                answer = Answer.model_validate(entry)
            except ValueError as error:
                problems.append(f"{pack.name}: {str(error).splitlines()[0]}")
                continue
            if answer.sha256 in given and answer.sha256 not in answers:
                answers[answer.sha256] = {**answer.model_dump(), "task": pack.stem}
        for sha, task in given.items():
            if sha not in answers:
                retry[sha] = task
    wanted = [item["sha256"] for item in items]
    assert len(set(wanted)) == len(wanted), "gold-items.json repeats an item"
    for item in items:  # the images are what was labelled: they must still be those bytes
        image(item)
    missing = [sha for sha in wanted if sha not in answers]
    if missing:
        # a retry pack is named after the others, so its answers are read on the next merge
        (gold / "packs" / "pack-retry.json").write_text(json.dumps(list(retry.values()), indent=1))
        print(f"{len(missing)} of {len(wanted)} items lack a valid answer", *problems, sep="\n")
        return 1
    lines = [
        json.dumps(
            {"doc": item["doc"], "path": item["path"], **answers[item["sha256"]],
             "model": model, "effort": effort},
            ensure_ascii=False,
        )
        for item in items
    ]
    target = gold / "gold.jsonl"
    target.write_text("\n".join(lines) + "\n")
    differ = [
        f"| `{item['doc']}/{item['path']}` | {provisional.get(item['sha256'])} | "
        f"{answers[item['sha256']]['figure_type']} |"
        for item in items
        if provisional.get(item["sha256"]) != answers[item["sha256"]]["figure_type"]
    ]
    print(f"{len(lines)} items -> {target}")
    print("sha256", hashlib.sha256(target.read_bytes()).hexdigest())
    print("with text", sum(a["has_text"] for a in answers.values()))
    print("with an illegible region", sum(bool(a["illegible"]) for a in answers.values()))
    print(f"figure_type differs from the provisional label: {len(differ)}")
    print("| Image | Provisional | Gold label |", "|---|---|---|", *differ, sep="\n")
    return 0


if __name__ == "__main__":
    command, directory, *rest = sys.argv[1:]
    listed = json.loads((HERE / "gold-items.json").read_text())
    if command == "pack":
        sys.exit(pack(pathlib.Path(directory).expanduser(), listed))
    sys.exit(merge(pathlib.Path(directory).expanduser(), listed, *(rest or ["claude-fable-5-2", "low"])))
