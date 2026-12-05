"""score.py's rules, from hand-worked cases. The OCR cases need #84's score_ocr_v2 (outside git)
and are skipped without it.

    .venv/bin/python -m pytest docs/validation/352/test_score.py
"""

import pytest
import score

needs_84 = pytest.mark.skipif(not (score.LIVE / "round4-local-ocr/score_ocr_v2.py").exists(),
                              reason="#84's scorer is outside git")  # fmt: skip


def test_units_are_transcript_lines_split_at_tabs():
    assert score.units("A\tB\n\n C \nD\t\tE\n") == ["A", "B", "C", "D", "E"]


@needs_84
@pytest.mark.parametrize("gold,ocr,same_84,same_folded", [
    ("...", "…", True, True),          # NFKC already
    ("：", ":", True, True),            # full-width forms: NFKC already
    ("° C", "°C", True, True),          # whitespace removal already
    ("−5", "-5", False, True),          # minus sign
    ("a–b", "a-b", False, True),        # en dash
    ("“a”", '"a"', False, True),        # curly quotes
    ("⋯", "...", False, True),          # midline ellipsis
    ("✓ OK", "OK", False, True),        # an icon symbol
    ("→ next", "next", False, True),    # an arrow
    ("。", ".", False, False),          # not folded: a different character
])  # fmt: skip
def test_the_stated_normalisation_folds_only_the_named_notations(gold, ocr, same_84, same_folded):
    s = score.scorer()
    assert (s.normalized(gold) == s.normalized(ocr)) is same_84
    assert (s.normalized(score.fold(gold)) == s.normalized(score.fold(ocr))) is same_folded


def box(x: float, y: float, w: float = 40, h: float = 10) -> list[list[float]]:
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


@needs_84
def test_the_gold_read_back_as_ocr_passes_every_unit_and_a_lost_line_loses_exactly_its_units():
    transcript = "Status\tOK\nPressure 15.2 mTorr\n−5 °C\n✓"
    expected = score.units(transcript)
    lines = [{"text": u, "bbox": box(0, 20 * i)} for i, u in enumerate(expected)]
    for view in ("84", "folded", "rows"):
        got = score.score_units(expected, lines, view)
        assert all(g is not False for g in got), view
    assert score.score_units(expected, lines, "folded")[4] is None  # "✓" folds to nothing
    assert score.score_units(expected, lines[:1] + lines[2:], "84") == [True, False, True, True, True]


@needs_84
def test_the_row_view_joins_boxes_on_one_row_and_keeps_rows_apart():
    lines = [{"text": "Last", "bbox": box(0, 0)}, {"text": "completed", "bbox": box(50, 1)},
             {"text": "None", "bbox": box(0, 30)}]  # fmt: skip
    assert [r["text"] for r in score.rows_of(lines)] == ["Last completed", "None"]
    assert score.score_units(["Last completed"], lines, "84") == [False]
    assert score.score_units(["Last completed"], lines, "rows") == [True]


def sidecar(values, lines=None):
    return {"image": "x.png", "values": values, "reference_lines": lines or []}


def test_a_printed_chart_needs_the_exact_value_and_a_read_off_one_two_percent_of_the_span():
    gold = sidecar([{"series": None, "category": "A", "x": None, "value": 10},
                    {"series": None, "category": "B", "x": None, "value": 110}])  # fmt: skip
    answer = [{"series": None, "category": "a", "x": None, "value": 12, "value_status": "estimated"},
              {"series": "", "category": "B", "x": None, "value": "110", "value_status": "printed"}]  # fmt: skip
    printed = score.score_chart(gold, answer, printed=True)
    assert [(r["bound"], r["pass"]) for r in printed] == [(True, False), (True, True)]
    read_off = score.score_chart(gold, answer, printed=False)  # span 100: 2 allowed
    assert [r["pass"] for r in read_off] == [True, True]


def test_a_chart_point_with_two_answers_is_not_bound_and_x_points_take_the_nearest():
    gold = sidecar([{"series": "s", "category": "A", "x": None, "value": 1}])
    two = [{"series": "s", "category": "A", "x": None, "value": 1}] * 2
    assert score.score_chart(gold, two, printed=True)[0]["bound"] is False
    gold = sidecar([{"series": None, "category": None, "x": 0.0, "value": 5},
                    {"series": None, "category": None, "x": 10.0, "value": 7}])  # fmt: skip
    answer = [{"series": None, "category": None, "x": 0.1, "value": 5.02},
              {"series": None, "category": None, "x": 9.0, "value": 7}]  # fmt: skip
    rows = score.score_chart(gold, answer, printed=False)  # x tolerance 0.2, value tolerance 0.04
    assert [(r["bound"], r["pass"]) for r in rows] == [(True, True), (False, False)]


def test_sentence_fates_count_kept_rewritten_and_dropped():
    record = {"sections": [{"fates": [{"text": "a"}, {"text": "b", "original": "c"}, {"text": None}]}],
              "overview": {"fates": [{"text": "o"}]}}  # fmt: skip
    assert score.fates(record) == {"section": {"kept": 1, "rewritten": 1, "dropped": 1},
                                   "overview": {"kept": 1, "rewritten": 0, "dropped": 0}}  # fmt: skip
