"""report.py's two readings of cited errors, on made-up errors."""

import report


def err(value, delivered, type_="altered"):
    return {"type": type_, "value": value, "delivered": delivered}


def test_kind_of():
    assert report.kind_of(err("37.6", "37.8")) == "digit"
    assert report.kind_of(err("-1.9", "1.9 (no minus)")) == "sign"
    assert report.kind_of(err("-1.9", "-2.9")) == "digit"
    assert report.kind_of(err("some words", "other words")) == "text"
    assert report.kind_of(err("3.17", "under another key", "association")) == "association"


def test_control_counts_a_swap_only_when_both_values_are_cited():
    planted = [{"kind": "digit", "was": "10.58"}, {"kind": "swap", "was": ["3.17", "1.90"]}]
    found = {"errors": [err("10.58", "10.88"), err("3.17", "x", "association")], "verdict": "pass",
             "q13": "complex", "data_points": 300}
    assert report.control(planted, found)["found"] == 1
    found["errors"].append(err("1.90", "y", "association"))
    assert report.control(planted, found) == {"planted": 2, "found": 2, "errors_listed": 3, "verdict": "pass",
                                              "q13": "complex", "data_points": 300}
