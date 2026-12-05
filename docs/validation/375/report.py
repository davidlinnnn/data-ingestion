"""#375's evidence from the raw outputs run.py wrote under DATA (no model call): per item the
counts, the result against its pre-registered bar, the calls and tokens from the ledger, and the
sha256 of the raw outputs, into evidence-ITEM.json here (no third-party text); the Markdown tables
of README.md on stdout. The free measurements (latency per step, sentence sizes, overview fates,
the CJK estimate error) come from the same runs. labels writes every sentence a verify judged
unsupported, with its reason, to DATA/labels.jsonl (text: outside git).

    PYTHONPATH=. uv run --frozen python docs/validation/375/report.py ITEM... | free | labels
"""

import hashlib
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run  # noqa: E402

from kp_canonicalization.methods import document_summary as ds  # noqa: E402

BAR_REWRITTEN = 0.105  # item 5: #199's dev share


def raw(item: str) -> dict:
    return json.loads((run.DATA / f"item{item}/results.json").read_text())


def raw_sha(item: str) -> str:
    return hashlib.sha256((run.DATA / f"item{item}/results.json").read_bytes()).hexdigest()


def spend(item: str) -> dict:
    rows = [r for r in run.rows() if r["item"] == f"item{item}"]
    return {"sends": len(rows), "prompt_tokens": sum(r["prompt_tokens"] for r in rows),
            "completion_tokens": sum(r["completion_tokens"] for r in rows),
            "tokens": sum(r["prompt_tokens"] + r["completion_tokens"] for r in rows),
            "estimated_rows": sum(bool(r.get("estimated")) for r in rows),
            "not_ok": dict(Counter(r["result"] for r in rows if r["result"] != "ok"))}  # fmt: skip


def write(item: str, evidence: dict) -> None:
    evidence = {"item": item, **evidence, "spend": spend(item), "raw_sha256": raw_sha(item)}
    (run.HERE / f"evidence-{item}.json").write_text(json.dumps(evidence, indent=1) + "\n")


def fates_of(record: dict) -> dict:
    """Kept / rewritten / dropped (NO_SOURCES apart) of the published section and overview
    sentences, and of the intermediate statements (parts' statements, condensed levels)."""

    def count(fates: list[dict]) -> dict:
        return {"all": len(fates), "kept": sum(bool(f["text"]) and "original" not in f for f in fates),
                "rewritten": sum(bool(f["text"]) and "original" in f for f in fates),
                "dropped": sum(not f["text"] and f.get("reason") != "NO_SOURCES" for f in fates),
                "no_sources": sum(not f["text"] and f.get("reason") == "NO_SOURCES" for f in fates)}  # fmt: skip

    sections = [f for s in record["sections"] for f in s["fates"]]
    statements = [f for s in record["sections"] for st in s.get("statements", []) for f in st["fates"]]
    condensed = [f for s in record["sections"] for level in s.get("condensed", []) for f in level]
    condensed += [f for level in record["overview"].get("condensed", []) for f in level]
    return {"section": count(sections), "overview": count(record["overview"]["fates"]),
            "statements": count(statements), "condensed": count(condensed)}  # fmt: skip


def calls_of(calls: list[dict], doc: str | None = None) -> dict:
    mine = [c for c in calls if doc is None or c["doc"] == doc]
    return {"calls": len(mine), "cached": sum(bool(c.get("cached")) for c in mine),
            "tokens": sum(c["prompt_tokens"] + c["completion_tokens"] for c in mine),
            "max_prompt_tokens": max((c["prompt_tokens"] for c in mine), default=0)}  # fmt: skip


def pct(n: int, d: int) -> str:
    return f"{n / d:.1%}" if d else "-"


def item1() -> None:
    results = raw("1")["results"]
    rows = {}
    for tier in ("severe", "moderate"):
        p = [r for r in results if r["version"] == "planted" and r["tier"] == tier]
        rows[tier] = {"n": len(p), "caught_now": sum(not r["supported"] for r in p),
                      "caught_199": sum(not r["before"] for r in p)}  # fmt: skip
    o = [r for r in results if r["version"] == "original"]
    rows["correct"] = {"n": len(o), "dropped_now": sum(not r["supported"] for r in o),
                       "dropped_199": sum(not r["before"] for r in o)}  # fmt: skip
    # the pre-registered sizes: a short or missing sample is a broken run, never a pass
    assert (rows["severe"]["n"], rows["moderate"]["n"], rows["correct"]["n"]) == (30, 30, 30), rows
    now = rows["severe"]["caught_now"] + rows["moderate"]["caught_now"]
    before = rows["severe"]["caught_199"] + rows["moderate"]["caught_199"]
    caught_ok = now >= before - 2
    drops_ok = rows["correct"]["dropped_now"] <= rows["correct"]["dropped_199"] + 1
    flips = [{"set": r["set"], "case": r["case"], "version": r["version"], "tier": r["tier"],
              "supported_199": r["before"], "supported_now": r["supported"]}
             for r in results if r["supported"] != r["before"]]  # fmt: skip
    sentences = [r["sentences"] for r in results]
    verdict = "pass" if caught_ok and drops_ok else "fail"
    if verdict == "pass" and (now == before - 2 or rows["correct"]["dropped_now"] == rows["correct"]["dropped_199"] + 1):
        verdict = "borderline (at the bar's margin)"
    write("1", {"rows": rows, "caught_now": now, "caught_199": before, "verdict": verdict, "flips": flips,
                "sentences_per_request": {"min": min(sentences), "median": statistics.median(sentences),
                                          "max": max(sentences)}})  # fmt: skip
    print(json.dumps({"rows": rows, "verdict": verdict, "flips": len(flips)}, indent=1))


def item2() -> None:
    results = raw("2")["results"]
    valid = [r for r in results if r["valid"]]
    rows = {}
    for tier in ("severe", "moderate"):
        v = [r for r in valid if r["tier"] == tier]
        rows[tier] = {"n": len(v), "caught_text": sum(not r["text"]["supported"] for r in v),
                      "caught_statements": sum(not r["statements"]["supported"] for r in v)}  # fmt: skip
    assert len(results) == 40 and rows["severe"]["n"] + rows["moderate"]["n"] == len(valid) > 0, rows
    text = sum(not r["text"]["supported"] for r in valid)
    statements = sum(not r["statements"]["supported"] for r in valid)
    verdict = "pass" if statements >= text - 2 else "fail"
    if verdict == "pass" and statements == text - 2:
        verdict = "borderline (at the bar's margin)"
    differ = [{"paper": r["paper"], "fate": r["fate"], "tier": r["tier"], "error": r["error"],
               "text_supported": r["text"]["supported"], "statements_supported": r["statements"]["supported"]}
              for r in valid if r["text"]["supported"] != r["statements"]["supported"]]  # fmt: skip
    sizes = {k: statistics.median(r[k]["size"] for r in results) for k in ("text", "statements")}
    write("2", {"valid_plants": len(valid), "invalid_plants": len(results) - len(valid), "rows": rows,
                "caught_text": text, "caught_statements": statements, "verdict": verdict, "differ": differ,
                "median_prompt_size": sizes, "errors": dict(Counter(r["error"] for r in valid))})  # fmt: skip
    print(json.dumps({"rows": rows, "verdict": verdict, "differ": differ, "sizes": sizes}, indent=1))


def item3() -> None:
    data = raw("3")
    docs = [r for r in data["results"] if "plant" not in r]
    plants = [r["plant"] for r in data["results"] if "plant" in r]
    valid = [p for p in plants if p["valid"]]
    assert len(plants) == 30 and valid, len(plants)
    missed = [p for p in valid if p["supported"]]
    verdict = "pass" if len(missed) <= 2 else "fail"
    if verdict == "pass" and len(missed) + (30 - len(valid)) == 2:
        verdict = "borderline (at the bar's margin)"
    papers = {d["paper"]: {"outcome": d["outcome"], **calls_of(data["calls"], d["doc"]),
                           **(fates_of(d["record"]) if d["record"] else {})} for d in docs}  # fmt: skip
    write("3", {"papers": papers, "plants": len(plants), "valid_plants": len(valid),
                "by_tier": {t: {"n": sum(p["tier"] == t for p in valid),
                                "missed": sum(p["tier"] == t for p in missed)} for t in ("severe", "moderate")},
                "missed": [{"paper": p["paper"], "tier": p["tier"], "error": p["error"]} for p in missed],
                "judged_with": dict(Counter(p["judged_with"] for p in plants)), "verdict": verdict})  # fmt: skip
    print(json.dumps({"papers": papers, "valid": len(valid), "missed": len(missed), "verdict": verdict}, indent=1))


def item4() -> None:
    data = raw("4")
    (doc,) = data["results"]
    calls = data["calls"]
    assert all(c["prompt_tokens"] > 0 for c in calls), "a send without usage"
    biggest = max(calls, key=lambda c: c["prompt_tokens"])
    record = doc["record"]
    fates = fates_of(record) if record else {}
    by_id = Counter(c["digest"] for c in calls)
    evidence = [len(f["evidence"]) for f in record["overview"]["fates"]] if record else []
    against_statements = 0
    if record:  # overview sentences whose cited sections are past FULL_TEXT_CHUNKS: checked against statements
        sizes = {s["section_id"]: ds.size(s["text"]) for s in run.markdown_document(run.LARGE.read_bytes())["sections"]}
        against_statements = sum(sum(sizes[e["section_id"]] for e in f["evidence"]) > ds.FULL_TEXT_CHUNKS * ds.CHUNK_SIZE
                                 for f in record["overview"]["fates"] if f["evidence"])  # fmt: skip
    ok = doc["outcome"] == "success" and biggest["prompt_tokens"] <= 20_000
    verdict = "pass" if ok else "fail"
    if ok and biggest["prompt_tokens"] > 18_000:
        verdict = "borderline (within 10% of 20,000)"
    steps = Counter(c["step"] for c in calls)
    write("4", {"outcome": doc["outcome"], "reason": doc.get("reason"), "seconds": doc["seconds"],
                **calls_of(calls), "steps": dict(steps),
                "largest": {"step": biggest["step"], "prompt_tokens": biggest["prompt_tokens"],
                            "size": biggest["size"], "estimate": round(biggest["size"] / run.CHARS_PER_TOKEN)},
                "fates": fates, "overview_condensed_levels": len(record["overview"].get("condensed", [])) if record else 0,
                "evidence_per_overview_sentence": {"max": max(evidence, default=0),
                                                   "median": statistics.median(evidence) if evidence else 0,
                                                   "all": evidence},
                "overview_sentences_checked_against_statements": against_statements,
                "requests_sent_more_than_once": sum(n - 1 for n in by_id.values() if n > 1),
                "plan": run.plan(run.markdown_document(run.LARGE.read_bytes())), "verdict": verdict})  # fmt: skip
    print(json.dumps(json.loads((run.HERE / "evidence-4.json").read_text()), indent=1))


def stored_counts(paper: str) -> dict:
    record = run.stored(paper)["record"]
    steps = record["steps"]
    return {"calls": sum(v["calls"] for v in steps.values()),
            "tokens": sum(v["prompt_tokens"] + v["completion_tokens"] for v in steps.values()),
            **fates_of(record)}  # fmt: skip


def item5() -> None:
    data = raw("5")
    rows = {}
    for d in data["results"]:
        now = {"outcome": d["outcome"], **calls_of(data["calls"], d["doc"]),
               **(fates_of(d["record"]) if d["record"] else {})}  # fmt: skip
        rows[d["paper"]] = {"group": "changed" if d["paper"] in run.CHANGED else "other",
                            "now": now, "199": stored_counts(d["paper"])}  # fmt: skip
    assert len(rows) == 6, sorted(rows)
    ok = [r for r in rows.values() if r["now"]["outcome"] == "success"]
    rewritten = sum(r["now"]["section"]["rewritten"] for r in ok)
    total = sum(r["now"]["section"]["all"] for r in ok)
    share = rewritten / total if total else 1
    failed = len(rows) - len(ok)
    verdict = "pass" if share <= BAR_REWRITTEN and not failed else "fail"
    if verdict == "pass" and share > BAR_REWRITTEN - 0.02:
        verdict = "borderline (within 2 points of 10.5 %)"
    overview = {k: sum(r["now"]["overview"][k] for r in ok) for k in ("all", "kept", "rewritten", "dropped", "no_sources")}
    write("5", {"rows": rows, "section_rewritten": rewritten, "section_all": total, "share": round(share, 4),
                "failed": failed, "overview": overview, "verdict": verdict})  # fmt: skip
    print("| Paper | Group | Requests: #199 / now | Tokens: #199 / now | Section kept / rewritten / dropped: #199 | now | Overview: #199 | now |")
    print("|---|---|---|---|---|---|---|---|")
    for p, r in rows.items():
        b, n = r["199"], r["now"]
        s = lambda x: f"{x['kept']} / {x['rewritten']} / {x['dropped'] + x['no_sources']}"  # noqa: E731
        print(f"| {p} | {r['group']} | {b['calls']} / {n['calls']} | {b['tokens']:,} / {n['tokens']:,} | "
              f"{s(b['section'])} | {s(n['section'])} | {s(b['overview'])} | {s(n['overview'])} |")  # fmt: skip
    print(json.dumps({"share": share, "failed": failed, "overview": overview, "verdict": verdict}))


def overheads(calls: list[dict]) -> dict[str, float]:
    """check_v3's fixed tokens per request of each step, fitted on English requests."""
    by = defaultdict(list)
    for c in calls:
        by[c["step"].split()[-1]].append(c)
    out = {}
    for step, cs in by.items():
        out[step] = statistics.fmean(c["prompt_tokens"] - c["size"] / run.CHARS_PER_TOKEN for c in cs)
    return out


def english_calls() -> list[dict]:
    """The summary requests without CJK text of items 5 and 6, cached or not."""
    out = []
    for item in ("5", "6"):
        path = run.DATA / f"item{item}/results.json"
        if path.exists():
            out += [c for c in raw(item)["calls"] if not ds.CJK.search(run.prompt(c["request"]))]
    return out


def item6() -> None:
    data = raw("6")
    fit = overheads(english_calls())
    rows = []
    for d in data["results"]:
        mine = [c for c in data["calls"] if c["doc"] == d["id"]]
        actual = sum(c["prompt_tokens"] for c in mine)
        plain = sum(c["size"] / run.CHARS_PER_TOKEN for c in mine)
        fitted = sum(c["size"] / run.CHARS_PER_TOKEN + fit.get(c["step"].split()[-1], 0) for c in mine)
        content = d["content"] or {}
        rows.append({"id": d["id"], "language": d["language"], "sections": d["sections"], "chunks": d["chunks"],
                     "outcome": d["outcome"], **calls_of(data["calls"], d["id"]),
                     "summary": d["outcome"] == "success",
                     "overview_sentences": len(content.get("overview", [])),
                     "section_sentences": sum(len(s["sentences"]) for s in content.get("sections", [])),
                     "prompt_tokens": actual,
                     "estimate_error_plain": round(plain / actual - 1, 4) if actual else None,
                     "estimate_error_fitted": round(fitted / actual - 1, 4) if actual else None,
                     **({"fates": fates_of(d["record"])} if d["record"] else {})})  # fmt: skip
    write("6", {"rows": rows, "overhead_per_request_fitted_on_english": {k: round(v) for k, v in fit.items()},
                "with_summary": sum(r["summary"] for r in rows)})  # fmt: skip
    print("| Document | Language | Sections / chunks | Outcome | Requests | Tokens | Overview / section sentences | Estimate error (size/2.6; fitted) |")
    print("|---|---|---|---|---|---|---|---|")
    for r in rows:
        err = "-" if r["estimate_error_plain"] is None else f"{r['estimate_error_plain']:+.1%}; {r['estimate_error_fitted']:+.1%}"
        print(f"| {r['id']} | {r['language']} | {r['sections']} / {r['chunks']} | {r['outcome']} | {r['calls']} | "
              f"{r['tokens']:,} | {r['overview_sentences']} / {r['section_sentences']} | {err} |")  # fmt: skip
    print("overhead fitted on English:", {k: round(v) for k, v in fit.items()})


def summary_runs() -> list[tuple[str, dict, list[dict]]]:
    """(item, document result, its calls) of every summary run (items 3 to 6)."""
    out = []
    for item in ("3", "4", "5", "6"):
        path = run.DATA / f"item{item}/results.json"
        if not path.exists():
            continue
        data = raw(item)
        for d in data["results"]:
            if "doc" in d:
                out.append((item, d, [c for c in data["calls"] if c["doc"] == d["doc"]]))
    return out


def free() -> None:
    """Latency per step, sentence sizes and overview fates over the summary runs."""
    latency, sizes, overview = defaultdict(list), defaultdict(list), defaultdict(Counter)
    for item, d, calls in summary_runs():
        for c in calls:
            if not c.get("cached"):
                latency[c["step"]].append(c["latency_ms"] / 1000)
        if not d["record"]:
            continue
        for s in d["record"]["sections"]:
            sizes["section"] += [ds.size(f["text"]) for f in s["fates"] if f["text"]]
        sizes["overview"] += [ds.size(f["text"]) for f in d["record"]["overview"]["fates"] if f["text"]]
        for k, v in fates_of(d["record"])["overview"].items():
            overview[item][k] += v

    def spread(xs: list[float]) -> dict:
        xs = sorted(xs)
        return {"n": len(xs), "median": round(statistics.median(xs), 2), "p90": round(xs[int(0.9 * (len(xs) - 1))], 2),
                "max": round(xs[-1], 2), "mean": round(statistics.fmean(xs), 2)}  # fmt: skip

    out = {"latency_s": {k: spread(v) for k, v in sorted(latency.items())},
           "sentence_size": {k: spread(v) for k, v in sizes.items()},
           "overview_fates": {k: dict(v) for k, v in overview.items()}}  # fmt: skip
    (run.HERE / "evidence-free.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))


def labels() -> None:
    """Every sentence a verify of a summary run judged unsupported: its text, reason, what became
    of it and the sections it was judged against."""
    path = run.DATA / "labels.jsonl"
    n = 0
    with path.open("w") as f:
        for item, d, _ in summary_runs():
            if not d["record"]:
                continue
            for s in d["record"]["sections"]:
                for fate in s["fates"]:
                    if "original" in fate:
                        f.write(json.dumps({"item": item, "doc": d["doc"], "section_id": s["section_id"], **fate},
                                           ensure_ascii=False) + "\n")  # fmt: skip
                        n += 1
            for fate in d["record"]["overview"]["fates"]:
                if "original" in fate and fate.get("reason") != "NO_SOURCES":
                    f.write(json.dumps({"item": item, "doc": d["doc"], "section_id": "(overview)", **fate},
                                       ensure_ascii=False) + "\n")  # fmt: skip
                    n += 1
    print(f"{n} labels in {path}, sha256 {hashlib.sha256(path.read_bytes()).hexdigest()}")


def item3r() -> None:
    """Item 3 restated: the plants the blind reader found supported replaced by item3r's."""
    plants = [r["plant"] for r in raw("3")["results"] if "plant" in r]
    readings = json.loads((run.READER / "verdicts.json").read_text())
    answers = json.loads((run.READER / "answers.json").read_text())
    replaced = {r["plant"]: r for r in raw("3r")["results"]}
    assert set(replaced) == {int(k) for k, v in readings.items() if v == "supported"}
    restated = []
    for i, p in enumerate(plants):
        r = replaced.get(i)
        if r is None:
            restated.append({"plant": i, "tier": p["tier"], "valid": p["valid"], "supported": p["supported"]})
        else:
            # the rotation's next type can be the original's own: same request, the cached answer, the same invalid plant
            replay = r["planted"] == p["planted"]
            restated.append({"plant": i, "tier": p["tier"], "valid": r["valid"] and not replay, "supported": r.get("supported"),
                             "replaced_by": r["error"], "tries": len(r["tries"]), "replay_of_original": replay})  # fmt: skip
    valid = [r for r in restated if r["valid"]]
    missed = [r for r in valid if r["supported"]]
    # with fewer than 30 valid, pass only if it passes whatever the absent plants would do
    verdict = "pass" if len(missed) + (30 - len(valid)) <= 2 else "fail"
    if verdict == "pass" and len(missed) + (30 - len(valid)) == 2:
        verdict = "borderline (at the bar's margin)"
    manifest = json.loads((run.HERE / "samples-topup.json").read_text())["item3r"]["reader"]["cases"]
    reader = [{"reader_case": c["reader_case"], "plant": c["plant"], "missed_in_item3": plants[c["plant"]]["supported"],
               "reader_unsupported": answers[str(c["reader_case"])]["unsupported"]} for c in manifest]  # fmt: skip
    write("3r", {"reader": reader, "replaced": [{k: v for k, v in r.items() if k in ("plant", "tier", "replaced_by", "tries", "valid", "supported", "replay_of_original")}
                                                for r in restated if "replaced_by" in r],
                 "valid_plants": len(valid), "missed": len(missed),
                 "missed_cases": [r["plant"] for r in missed], "verdict": verdict})  # fmt: skip
    print(json.dumps(json.loads((run.HERE / "evidence-3r.json").read_text()), indent=1))


def item3s() -> None:
    data = raw("3s")
    doc = data["results"][0]
    plants = [r["plant"] for r in data["results"][1:]]
    calls = [c for c in data["calls"] if c["doc"] == doc["doc"]]
    biggest = max(calls, key=lambda c: c["prompt_tokens"])
    assert all(c["prompt_tokens"] > 0 for c in data["calls"]), "a send without usage"
    by_step = defaultdict(lambda: {"calls": 0, "tokens": 0})
    for c in calls:
        by_step[c["step"]]["calls"] += 1
        by_step[c["step"]]["tokens"] += c["prompt_tokens"] + c["completion_tokens"]
    valid = [p for p in plants if p["valid"]]
    missed = [p for p in valid if p["supported"]]
    ok = (doc["outcome"] == "success" and biggest["prompt_tokens"] <= 20_000 and len(plants) == 20
          and len(valid) == 20 and len(missed) <= 1)  # fmt: skip
    verdict = "pass" if ok else "fail"
    if ok and len(missed) == 1:
        verdict = "borderline (at the bar's margin)"
    write("3s", {"outcome": doc["outcome"], "seconds": doc["seconds"], **calls_of(calls), "by_step": dict(by_step),
                 "largest": {"step": biggest["step"], "prompt_tokens": biggest["prompt_tokens"]},
                 "fates": fates_of(doc["record"]) if doc["record"] else {},
                 "plants": len(plants), "valid_plants": len(valid),
                 "by_tier": {t: {"n": sum(p["tier"] == t for p in valid), "missed": sum(p["tier"] == t for p in missed)}
                             for t in ("severe", "moderate")},
                 "against": dict(Counter(p["against"] for p in plants)),
                 "tries": dict(Counter(len(p["tries"]) for p in plants)),
                 "missed": [{"tier": p["tier"], "error": p["error"], "against": p["against"]} for p in missed],
                 "verdict": verdict})  # fmt: skip
    print(json.dumps(json.loads((run.HERE / "evidence-3s.json").read_text()), indent=1))


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        {"1": item1, "2": item2, "3": item3, "4": item4, "5": item5, "6": item6, "3r": item3r, "3s": item3s, "free": free, "labels": labels}[arg]()
