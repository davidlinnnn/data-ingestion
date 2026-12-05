"""#370's offline checks of document-summary@3 against stored runs of document-summary@2. No
model is called.

    uv run --frozen python check_v3.py SECTIONS_JSON...

Each argument is a stored sections.json of the summary item, in the S3 stand-in's on-disk
layout (a directory holding xl.meta, or part.1 under a subdirectory), with its record.json
beside it.

1. plan: the chunks and section targets @3 computes from the stored section texts, against the
   ones @2 stored; and whether every map request's outline is still the whole outline (then the
   map prompt is @2's, word for word).
   The overview target @3 asks for, against the one @2 recorded.
2. tokens: every request of the run rebuilt from sections.json and record.json, its size()
   divided by 2.6 (English characters a token) plus a fixed overhead per request of each step,
   fitted on the English documents, against the run's usage.prompt_tokens per step. Repeated for
   CJK weights 13/7 (2.6/1.4), 2.6, 3, 3.5 and 4. A run whose usage is not a model's (the DEV fake) is
   left out.
"""

import glob
import json
import re
import sys

import numpy as np

from kp_canonicalization.methods import document_summary as ds

CHARS_PER_TOKEN = 2.6
STEPS = ("map", "verify", "repair", "reduce")
WEIGHTS = (2.6 / 1.4, 2.6, 3, 3.5, 4)


def load(path: str) -> dict:
    parts = glob.glob(glob.escape(path) + "/*/part.1")
    raw = open(parts[0], "rb").read() if parts else open(path + "/xl.meta", "rb").read()
    text = raw.decode("utf-8", "ignore")
    return json.JSONDecoder().raw_decode(text[text.find('{"') :])[0]


def content(request: dict) -> str:
    return request["messages"][0]["content"]


def checked(doc: dict, indices: list[int], fates: list[dict], out: dict) -> None:
    """The requests checked() sent for these fates."""
    originals = [f.get("original") or f["text"] for f in fates]
    if not originals:
        return
    out["verify"].append(content(ds.verify_request(doc, indices, originals)))
    for f in fates:
        if "original" not in f:
            continue
        out["repair"].append(content(ds.repair_request(doc, indices, f["original"], f["reason"])))
        if f["text"]:
            out["verify"].append(content(ds.verify_request(doc, indices, [f["text"]])))
        elif f.get("second_reason") is not None:
            out["verify"].append(content(ds.verify_request(doc, indices, [f["rewrite"]])))


def requests(doc: dict, record: dict) -> dict[str, list[str]]:
    sections = doc["sections"]
    out: dict[str, list[str]] = {step: [] for step in STEPS}
    out["map"] = [content(ds.map_request(doc, c)) for c in doc["chunks"]
                  if any(sections[i]["target"] for i in c)]  # fmt: skip
    for i, section in enumerate(record["sections"]):
        checked(doc, [i], section["fates"], out)
    statements = [(i, f["text"]) for i, s in enumerate(record["sections"])
                  for f in s["fates"] if f["text"]]  # fmt: skip
    if statements:
        target = record["overview"]["target"]
        out["reduce"].append(content(ds.reduce_request(doc, statements, target)))
    position = {s["section_id"]: i for i, s in enumerate(sections)}
    for f in record["overview"]["fates"]:
        if f.get("reason") != "NO_SOURCES":
            cited = sorted(position[e["section_id"]] for e in f["evidence"])
            checked(doc, cited, [f], out)
    return out


def outline_lines(request: dict) -> int:
    return content(request).split("<outline>\n")[1].split("\n</outline>")[0].count("\n") + 1


def plan(name: str, doc: dict) -> bool:
    """Print the plan's comparison; True when @3's chunks and targets are the stored ones."""
    sizes = [ds.size(s["text"]) for s in doc["sections"]]
    same_chunks = ds.pack(sizes) == doc["chunks"]
    same_targets = [ds.section_target(n) for n in sizes] == [s["target"] for s in doc["sections"]]
    whole = sum(outline_lines(ds.map_request(doc, c)) == len(sizes) for c in doc["chunks"])
    print(f"plan {name}: sections {len(sizes)}, chunks {len(doc['chunks'])}, "
          f"same chunks {same_chunks}, same targets {same_targets}, "
          f"chunks with the whole outline {whole}")  # fmt: skip
    return same_chunks and same_targets


def main(paths: list[str]) -> None:
    runs = []
    unchanged = {}
    for path in paths:
        name = path.split("/documents/")[-1].split("/")[0]
        doc, record = load(path), load(path.rsplit("/", 1)[0] + "/record.json")
        same = plan(name, doc)
        kept = sum(bool(f["text"]) for s in record["sections"] for f in s["fates"])
        total = sum(ds.size(s["text"]) for s in doc["sections"])
        new = min(kept, ds.overview_target(total)) if kept else 0
        print(f"overview {name}: size {total}, kept {kept}, "
              f"target @2 {record['overview']['target']} -> @3 {new}")  # fmt: skip
        out, steps = requests(doc, record), record["steps"]
        rebuilt = all(len(out[s]) == steps.get(s, {}).get("calls", 0) for s in STEPS)
        cjk = sum(len(ds.CJK.findall(t)) for v in out.values() for t in v)
        if cjk < 100:
            unchanged[name] = same
        fake = steps["map"]["prompt_tokens"] < sum(map(len, out["map"])) / 10
        runs.append({"name": name, "out": out, "steps": steps, "rebuilt": rebuilt, "cjk": cjk,
                     "fake": fake})  # fmt: skip
    print(f"plan: {sum(unchanged.values())} of {len(unchanged)} documents under 100 CJK "
          "characters keep their chunks and targets")  # fmt: skip
    for r in runs:
        if r["fake"]:
            print(f"tokens {r['name']}: left out, its usage is not a model's")
        elif not r["rebuilt"]:
            print(f"tokens {r['name']}: a request was resent; left out of the overhead fit")
    used = [r for r in runs if not r["fake"]]
    english = [r for r in used if r["cjk"] < 100]
    overhead = {}
    for step in STEPS:
        rows = [(r["steps"][step]["calls"], sum(map(len, r["out"][step])) / CHARS_PER_TOKEN,
                 r["steps"][step]["prompt_tokens"]) for r in english
                if r["rebuilt"] and r["steps"].get(step, {}).get("calls")]  # fmt: skip
        calls, est, tokens = (np.array(x, float) for x in zip(*rows, strict=True))
        overhead[step] = float(np.dot(calls, tokens - est) / np.dot(calls, calls))
    print("tokens: overhead per request, fitted on English:",
          {k: round(v) for k, v in overhead.items()})  # fmt: skip
    for weight in WEIGHTS:
        ds.CJK_WEIGHT = weight  # type: ignore[assignment]
        print(f"tokens: CJK weight {weight:.2f}")
        for r in used:
            est = sum(overhead[s] * len(r["out"][s]) + sum(map(ds.size, r["out"][s]))
                      / CHARS_PER_TOKEN for s in STEPS)  # fmt: skip
            tokens = sum(r["steps"].get(s, {}).get("prompt_tokens", 0) for s in STEPS)
            maps = sum(map(ds.size, r["out"]["map"])) / CHARS_PER_TOKEN
            map_tokens = r["steps"]["map"]["prompt_tokens"]
            print(f"  {r['name']}: cjk {r['cjk']}, tokens {tokens}, estimate {est:.0f} "
                  f"({est / tokens - 1:+.1%}); map alone, no overhead: {map_tokens}, "
                  f"{maps:.0f} ({maps / map_tokens - 1:+.1%})")  # fmt: skip


if __name__ == "__main__":
    main(sys.argv[1:])
