"""gold.py's pack and merge, on two made-up images.

    .venv/bin/python -m pytest docs/validation/351/test_gold.py
"""

import hashlib
import json

import gold


def test_an_invalid_answer_is_repacked_and_gold_is_written_only_when_all_are_valid(tmp_path):
    items = []
    for name in ("a.png", "b.png"):
        (tmp_path / name).write_bytes(name.encode())
        digest = hashlib.sha256(name.encode()).hexdigest()
        items.append({"doc": "d", "root": str(tmp_path), "path": name, "sha256": digest})
    assert gold.pack(tmp_path, items) == 0
    good = {"has_text": True, "transcript": "x", "figure_type": "chart", "illegible": []}
    answers = [
        {"sha256": items[0]["sha256"], **good},
        {"sha256": items[1]["sha256"], **good, "has_text": False},  # says no text, gives one
    ]
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "pack-01.json").write_text(json.dumps(answers))

    assert gold.merge(tmp_path, items, "m", "low") == 1
    assert not (tmp_path / "gold.jsonl").exists()
    retry = json.loads((tmp_path / "packs" / "pack-retry.json").read_text())
    assert [task["sha256"] for task in retry] == [items[1]["sha256"]]

    (tmp_path / "out" / "pack-retry.json").write_text(
        json.dumps([{"sha256": items[1]["sha256"], **good, "extra": 1}])  # unknown key: refused
    )
    assert gold.merge(tmp_path, items, "m", "low") == 1
    assert len(json.loads((tmp_path / "packs" / "pack-retry.json").read_text())) == 1  # not named twice
    (tmp_path / "packs" / "pack-02.json").write_text(json.dumps([{"sha256": "0" * 64, "image": "x"}]))
    try:  # a pack naming something that is not an item: refused, not merged around
        gold.merge(tmp_path, items, "m", "low")
        raise RuntimeError("merged with a foreign pack")
    except AssertionError:
        (tmp_path / "packs" / "pack-02.json").unlink()
    (tmp_path / "out" / "pack-retry.json").write_text(json.dumps([{"sha256": items[1]["sha256"], **good}]))
    assert gold.merge(tmp_path, items, "m", "low") == 0
    lines = [json.loads(line) for line in (tmp_path / "gold.jsonl").read_text().splitlines()]
    assert [(line["path"], line["task"]) for line in lines] == [("a.png", "pack-01"), ("b.png", "pack-retry")]
