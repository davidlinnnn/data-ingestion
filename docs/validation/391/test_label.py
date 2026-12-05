"""label.py's relabel of #351's gold: only figure_type changes, and the old file is kept.

    .venv/bin/python -m pytest docs/validation/391/test_label.py
"""

import json

import label


def test_the_relabel_changes_only_figure_type_and_keeps_the_old_file(tmp_path):
    lines = [
        {"doc": "d", "path": "a.png", "sha256": "a", "transcript": "x", "figure_type": "chart"},
        {"doc": "d", "path": "b.png", "sha256": "b", "transcript": "y", "figure_type": "other"},
    ]
    gold = tmp_path / "gold.jsonl"
    gold.write_text("".join(json.dumps(line) + "\n" for line in lines))
    before = gold.read_bytes()
    run = tmp_path / "run"
    run.mkdir()
    labels = {
        "labeller-1": {"a": "map", "b": "other"},
        "labeller-2": {"a": "diagram", "b": "other"},
        "adjudicator": {"a": "map"},
    }
    (run / "labels.json").write_text(json.dumps(labels))

    label.relabel_351(run, gold)

    assert (tmp_path / "gold.jsonl.before-391").read_bytes() == before
    after = [json.loads(line) for line in gold.read_text().splitlines()]
    assert after == [{**lines[0], "figure_type": "map"}, lines[1]]
