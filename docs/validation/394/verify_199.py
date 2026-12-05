"""#394's comparison with the requests #199 sent: the chunk Activities of the tree on PYTHONPATH,
run on #199's 21 stored assemblies, answered with #199's own stored answers. No model is called.

    PYTHONPATH=. uv run --frozen python docs/validation/394/verify_199.py OUT

OUT is #199's pilot2 directory (requests.json and the S3 stand-in's files under s3/). Each
document goes through sections(), then chunk(excerpt()) per chunk, as the stage runs them. ask()
looks the request up by its params_digest (sha256 of its compact sorted-key JSON, as Sends.send
writes it in every receipt) among the receipts of #199's chunk Activities, and parses the answers
those receipts stored (responses/{result_digest}.json), in order, as a retried Activity does. A
request #199 never sent is answered from #199's record instead: a map with the sentences #199's
map gave each section, a verify with #199's verdict on each sentence, a repair with #199's
rewrite, so the requests after it are those #199 would have sent.

Per document and step, both ways, as multisets of digests: sent but not stored ("new") and
stored but not sent ("unsent"). Every receipt of #199's chunk Activities is counted, and their
answered ones, with the overview Activity's, must equal the calls #199's record counts (a send
that timed out has a receipt and no answer).
"""

import asyncio
import glob
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

from kp_canonicalization.identity import canonical_json
from kp_canonicalization.methods import document_summary as ds
from tests.summary import ITEM, step

sys.path.insert(0, str(Path(__file__).parents[1] / "383"))
from changes_199 import load  # noqa: E402


def inline(path: str, first: str) -> dict:
    """A small object inline in xl.meta, decoded from its first key (check_v3.load's first '{"'
    can fall inside xl.meta's header)."""
    if glob.glob(glob.escape(path) + "/*/part.1"):
        return load(path)
    raw = Path(path, "xl.meta").read_bytes().decode("utf-8", "ignore")
    return json.JSONDecoder().raw_decode(raw[raw.find('{"' + first + '"') :])[0]


def digest(request: dict) -> str:
    return hashlib.sha256(canonical_json(request)).hexdigest()


async def document(out: str, paper: dict) -> dict:
    bucket = glob.glob(f"{out}/s3/*/")[0]
    uid = "doc_" + paper["sha256"][:16]
    (item,) = [p.rsplit("/", 1)[0] for p in glob.glob(f"{bucket}documents/{uid}/items/*/sections.json")]
    (assembly,) = glob.glob(f"{bucket}documents/{uid}/items/*/assembly.json")
    record = load(f"{item}/record.json")
    (attempt,) = glob.glob(f"{bucket}requests/{paper['request_id']}/attempts/*/")
    chunk_receipts = [inline(p.rsplit("/", 1)[0], "attempt") for p in
                      glob.glob(f"{attempt}receipts/document-summary:#/c*/*/xl.meta")]  # fmt: skip
    overview = [inline(p.rsplit("/", 1)[0], "attempt") for p in
                glob.glob(f"{attempt}receipts/document-summary:#/overview/*/xl.meta")]  # fmt: skip
    answered = sum(r.get("result") in ("ok", "invalid", "refused") for r in chunk_receipts + overview)
    calls = sum(s["calls"] for s in record["steps"].values())  # one per answer #199 got
    assert answered == calls, (uid, answered, calls)
    stored: dict[str, list[str]] = {}
    for r in chunk_receipts:
        if r.get("result") in ("ok", "invalid") and r.get("result_digest"):
            stored.setdefault(r["params_digest"], []).append(r["result_digest"])
    unsent = Counter(r["params_digest"] for r in chunk_receipts)
    # #199's fates by sentence: map sentences per section, verdicts and rewrites per sentence
    fates = {f.get("original") or f["text"]: f for s in record["sections"] for f in s["fates"]}
    rewrites = {f["text"] if f["text"] else f.get("rewrite"): f for f in fates.values()
                if "original" in f}  # fmt: skip
    sent: list[tuple[str, str, bool]] = []
    replayed = Counter()

    def fallback(request: dict) -> dict:
        text = request["messages"][0]["content"]
        name = step(request)
        if name == "map":
            out = []
            for i, s in enumerate(record["sections"]):
                if f'- {ds.label(i)}:' in text:
                    out.append({"id": ds.label(i),
                                "sentences": [f.get("original") or f["text"] for f in s["fates"]]})
            return {"sections": out}
        if name == "repair":
            original = text.split("<sentence>", 1)[1].split("</sentence>", 1)[0]
            return {"quotes": [], "sentence": fates[original].get("rewrite") or fates[original]["text"]}
        listed = re.findall(r'<sentence n="\d+"[^>]*>(.*?)</sentence>', text, re.S)
        verdicts = []
        for n, s in enumerate(listed, 1):
            if s in fates:
                ok = "original" not in fates[s]
                reason = fates[s].get("reason", "")
            else:  # a rewrite: kept or dropped after its second verify
                f = rewrites[s]
                ok, reason = bool(f["text"]), f.get("second_reason") or ""
            verdicts.append({"n": n, "supported": ok, "reason": reason})
        return {"verdicts": verdicts}

    async def ask(name, request, parse):
        d = digest(request)
        hit = d in unsent and unsent[d] > 0
        if hit:
            unsent[d] -= 1
        sent.append((step(request), d, hit, part))
        for result in stored.get(d, []):
            body = inline(f"{item}/responses/{result}.json", "id")
            try:
                value = parse(body["choices"][0]["message"]["content"] or "")
            except Exception:  # an invalid answer #199 sent again
                continue
            replayed[name] += 1
            return value
        return parse(json.dumps(fallback(request)))

    plan = json.loads(json.dumps(ds.sections(ITEM, [json.dumps(load(assembly)).encode()])))
    part = False
    for i in range(len(plan["chunks"])):
        part = isinstance(plan["chunks"][i], dict)
        await ds.chunk(json.loads(json.dumps(ds.excerpt(plan, i))), ask)
    # what each request #199 sent and this run did not was: its verify and repair requests rebuilt
    # from #199's own sections document and record (equal to its receipts' digests); the rest maps
    old = load(f"{item}/sections.json")
    known = {}
    for i, s in enumerate(record["sections"]):
        originals = [f.get("original") or f["text"] for f in s["fates"]]
        if originals:
            known[digest(ds.verify_request(old, [i], originals))] = ("verify", s["section_id"])
        for f in s["fates"]:
            if "original" in f:
                known[digest(ds.repair_request(old, [i], f["original"], f["reason"]))] = (
                    "repair", s["section_id"])
                if f["text"] or f.get("second_reason") is not None:
                    again = f["text"] or f["rewrite"]
                    known[digest(ds.verify_request(old, [i], [again]))] = ("verify", s["section_id"])
    left = Counter({d: n for d, n in unsent.items() if n > 0})
    receipts = Counter(r["params_digest"] for r in chunk_receipts)
    split_ids = {s["section_id"] for s in plan["sections"] if "parts" in s}
    for d, n in left.items():  # a verify or repair not sent again: a resend, or a split section's
        if d in known:
            assert n <= receipts[d] - 1 or known[d][1] in split_ids, (uid, known[d])
    kind = {d: v[0] for d, v in known.items()}
    outside = Counter(s for s, _, hit, p in sent if not hit and not p and s != "map")
    assert not outside, (uid, outside)  # every verify and repair outside a part chunk is #199's
    return {
        "sent": dict(Counter(s for s, *_ in sent)),
        "new": dict(Counter(s for s, _, hit, _ in sent if not hit)),
        "new in part chunks": dict(Counter(s for s, _, hit, p in sent if not hit and p)),
        # a digest #199 sent that is not one of its rebuilt verifies or repairs is one of its maps
        "unsent": {k: sum(n for d, n in left.items() if kind.get(d, "map") == k)
                   for k in ("map", "verify", "repair")},
        "resent": sum(n - 1 for n in Counter(r["params_digest"] for r in chunk_receipts).values()),
        "chunk_receipts": len(chunk_receipts),
        "split": [i for i, s in enumerate(plan["sections"]) if "parts" in s],
    }


def main(out: str) -> None:
    papers = json.loads(Path(out, "requests.json").read_text())["papers"]
    print("| Paper | Chunk receipts (#199; sent again) | Sent: map / verify / repair | New: map / verify / repair (of them in part chunks) | Stored, not sent: map / verify / repair | Split sections |")
    print("|---|---|---|---|---|---|")
    totals = Counter()
    for name, paper in papers.items():
        r = asyncio.run(document(out, paper))
        s, n = r["sent"], r["new"]
        p, u = r["new in part chunks"], r["unsent"]
        trio = lambda c: " / ".join(str(c.get(k, 0)) for k in ("map", "verify", "repair"))  # noqa: E731
        print(f"| {name} | {r['chunk_receipts']} ({r['resent']}) | {trio(s)} | {trio(n)} ({trio(p)}) | "
              f"{trio(u)} | {r['split'] or '-'} |", flush=True)  # fmt: skip
        for k in ("map", "verify", "repair"):
            totals[f"sent {k}"] += s.get(k, 0)
            totals[f"new {k}"] += n.get(k, 0)
            totals[f"new {k} in part chunks"] += p.get(k, 0)
            totals[f"unsent {k}"] += u.get(k, 0)
        totals["receipts"] += r["chunk_receipts"]
        totals["sent again"] += r["resent"]
    print(dict(totals))


if __name__ == "__main__":
    main(sys.argv[1])
