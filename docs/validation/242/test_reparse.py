"""reparse.py's hard stop and fixed order, without a network.

    PYTHONPATH=docs/validation/242 .venv/bin/python -m pytest docs/validation/242/test_reparse.py
"""

import reparse as r

COUNTS = {"a": 2000, "b": 3000, "c": 1000}
WORST = {k: r.cost(v, r.MAX_TOKENS) for k, v in COUNTS.items()}


def result(tid: str, outcome: str, attempt: int = 1, usage: tuple[int, int] | None = None, **extra) -> list[dict]:
    lines = [{"event": "intent", "id": tid, "attempt": attempt}]
    done = {"event": "result", "id": tid, "attempt": attempt, "outcome": outcome, **extra}
    if usage:
        done["input_tokens"], done["output_tokens"] = usage
    return lines + [done]


def test_cost_is_whole_micro_dollars_at_the_official_prices():
    assert r.cost(1_000_000, 0) == 2_000_000  # USD 2 per million input tokens
    assert r.cost(0, 1_000_000) == 10_000_000  # USD 10 per million output tokens


def test_the_next_request_goes_only_while_its_worst_case_fits_under_the_cap():
    cap = WORST["a"]
    assert r.plan(["a", "b"], COUNTS, [], cap).next == ("a", 1)  # exactly at the cap: sent
    stopped = r.plan(["a", "b"], COUNTS, [], cap - 1)  # one micro-dollar short: nothing
    assert stopped.next is None and stopped.unsent == ["a", "b"]


def test_no_cap_argument_lifts_the_owners_usd_10():
    assert r.HARD_CAP == 10_000_000
    fits = result("a", "answer", usage=(0, (r.HARD_CAP - WORST["b"]) // 10))  # b's worst case lands on USD 10
    assert r.plan(["a", "b"], COUNTS, fits, 10**12).next == ("b", 1)
    over = result("a", "answer", usage=(1, (r.HARD_CAP - WORST["b"]) // 10))  # 2 micro-dollars more
    stopped = r.plan(["a", "b"], COUNTS, over, 10**12)
    assert stopped.next is None and stopped.unsent == ["b"]


def test_returned_usage_counts_at_its_real_cost_and_the_order_never_skips_ahead():
    ledger = result("a", "answer", usage=(2000, 5000))
    spent = r.cost(2000, 5000)
    assert r.plan(["a", "b", "c"], COUNTS, ledger, spent + WORST["b"]).next == ("b", 1)
    # b does not fit; c would, but a prefix of the fixed order stays a fair sample
    stopped = r.plan(["a", "b", "c"], COUNTS, ledger, spent + WORST["b"] - 1)
    assert stopped.next is None and stopped.unsent == ["b", "c"] and stopped.spent == spent


def test_an_attempt_without_usage_is_charged_its_worst_case_and_never_resent():
    crashed = [{"event": "intent", "id": "a", "attempt": 1}]  # the process died mid-request
    deadline = result("a", "deadline", http_status=200)  # the stream started; no final usage
    for ledger in (crashed, deadline):
        p = r.plan(["a", "b"], COUNTS, ledger, 10**9)
        assert p.spent == WORST["a"] and p.next == ("b", 1)


def test_a_transport_error_is_retried_once_through_the_same_rule():
    first = result("a", "transport")
    assert r.plan(["a", "b"], COUNTS, first, 10**9).next == ("a", 2)
    assert r.plan(["a", "b"], COUNTS, first, 2 * WORST["a"] - 1).next is None
    second = first + result("a", "transport", attempt=2)
    assert r.plan(["a", "b"], COUNTS, second, 10**9).next == ("b", 1)
    # a refused or truncated answer is the table's result: no retry
    assert r.plan(["a", "b"], COUNTS, result("a", "max_tokens", usage=(2000, r.MAX_TOKENS)), 10**9).next == ("b", 1)


def test_an_http_error_answer_before_any_output_costs_nothing():
    p = r.plan(["a", "b"], COUNTS, result("a", "http_error", http_status=400), 10**9)
    assert p.spent == 0 and p.next == ("b", 1)
    overloaded = result("a", "transport", http_status=529)
    p = r.plan(["a", "b"], COUNTS, overloaded, WORST["a"])
    assert p.spent == 0 and p.next == ("a", 2)


def test_the_limit_counts_tables_across_runs():
    ledger = result("a", "answer", usage=(2000, 100))
    assert r.plan(["a", "b", "c"], COUNTS, ledger, 10**9, limit=1).next is None
    assert r.plan(["a", "b", "c"], COUNTS, ledger, 10**9, limit=2).next == ("b", 1)


def test_the_order_is_fixed_and_every_prefix_keeps_the_groups_proportions():
    groups = {"fail": [f"f{i}" for i in range(38)], "pass": [f"p{i}" for i in range(17)],
              "B": [f"b{i}" for i in range(7)]}  # fmt: skip
    order = r.stratified(groups, "seed")
    assert order == r.stratified(groups, "seed") and sorted(order) == sorted(sum(groups.values(), []))
    for k in range(1, len(order) + 1):
        for name, members in groups.items():
            taken = sum(t in members for t in order[:k])
            assert abs(taken - k * len(members) / len(order)) < 1, (k, name)
