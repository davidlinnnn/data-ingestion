"""#394's choice of CJK_WEIGHT from #375's real usage: per request, the estimate size() / 2.6 (the
English characters a token that GROUP_SIZE and #371's sizes.py use) at each candidate weight,
against the request's usage.prompt_tokens. No model is called.

    python3 docs/validation/394/cjk_weight.py DATA [WEIGHT ...]

DATA is #375's data directory (`DATA` in its run.py; outside git): item1/ to item6/results.json,
each call with its request, `size` (at weight 3) and `prompt_tokens`. The planting calls are left
out. Item 6's documents carry their language (#351's manifest); items 1 to 5 are English papers
and one English manual. Prints, per script and weight, the error pooled over the requests, per
request, and pooled per document; then the pooled error by the share of CJK characters in the
prompt; then the size() of item 6's published sentences.
"""

import json
import re
import statistics
import sys
from collections import defaultdict

CJK = re.compile(r"[　-〿぀-ヿ㐀-䶿一-鿿豈-﫿＀-￯]")
CHARS_PER_TOKEN = 2.6


def main(data: str, weights: list[float]) -> None:
    results = json.load(open(f"{data}/item6/results.json"))["results"]
    language = {r["doc"]: r["language"] for r in results}
    rows = []  # (language, document, characters, CJK characters, prompt_tokens)
    for item in range(1, 7):
        for call in json.load(open(f"{data}/item{item}/results.json"))["calls"]:
            if call["step"] == "plant":
                continue
            text = "".join(m["content"] for m in call["request"]["messages"])
            cjk = len(CJK.findall(text))
            assert len(text) + 2 * cjk == call["size"], call["digest"]  # the run's size() at 3
            lang = language[call["doc"]] if item == 6 else "en"
            rows.append((lang, f"item{item}/{call['doc']}", len(text), cjk, call["prompt_tokens"]))
    print(f"requests {len(rows)}")
    print("| Script | Weight | Requests | Pooled | Per request: median (p10, p90) | Documents | "
          "Per document: min to max | Documents within 15 % |")  # fmt: skip
    print("|---|---|---|---|---|---|---|---|")
    for lang in ("zh-TW", "zh-Hans", "en"):
        sub = [r for r in rows if r[0] == lang]
        for w in weights:
            def estimate(r: tuple, w: float = w) -> float:
                return (r[2] + (w - 1) * r[3]) / CHARS_PER_TOKEN

            each = sorted(estimate(r) / r[4] - 1 for r in sub)
            pooled = sum(map(estimate, sub)) / sum(r[4] for r in sub) - 1
            docs: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
            for r in sub:
                docs[r[1]][0] += estimate(r)
                docs[r[1]][1] += r[4]
            per_doc = sorted(a / b - 1 for a, b in docs.values())
            deciles = statistics.quantiles(each, n=10)
            within = sum(abs(x) <= 0.15 for x in per_doc)
            print(f"| {lang} | {w:g} | {len(sub)} | {pooled:+.1%} | {statistics.median(each):+.1%} "
                  f"({deciles[0]:+.1%}, {deciles[-1]:+.1%}) | {len(per_doc)} | "
                  f"{per_doc[0]:+.1%} to {per_doc[-1]:+.1%} | {within} of {len(per_doc)} |")  # fmt: skip
    print("\nPooled error by the CJK share of the prompt's characters:")
    print("| Script | CJK share | Requests | " + " | ".join(f"Weight {w:g}" for w in weights) + " |")
    print("|---|---|---|" + "---|" * len(weights))
    for lang in ("zh-TW", "zh-Hans"):
        for low, high in ((0, 0.2), (0.2, 0.3), (0.3, 0.4), (0.4, 1)):
            band = [r for r in rows if r[0] == lang and low <= r[3] / r[2] < high]
            if band:
                errors = [sum((r[2] + (w - 1) * r[3]) / CHARS_PER_TOKEN for r in band)
                          / sum(r[4] for r in band) - 1 for w in weights]  # fmt: skip
                print(f"| {lang} | {low:.0%} to {high:.0%} | {len(band)} | "
                      + " | ".join(f"{e:+.1%}" for e in errors) + " |")
    print("\nsize() of item 6's published sentences (mean, p90):")
    for lang in ("zh-TW", "zh-Hans", "en"):
        texts = [x["text"] for r in results if r["language"] == lang and r["outcome"] == "success"
                 for s in r["content"]["sections"] for x in s["sentences"]]  # fmt: skip
        for w in weights:
            sizes = sorted(len(t) + (w - 1) * len(CJK.findall(t)) for t in texts)
            print(f"  {lang} weight {w:g}: {len(sizes)} sentences, mean "
                  f"{statistics.mean(sizes):.0f}, p90 {sizes[int(0.9 * len(sizes)) - 1]}")


if __name__ == "__main__":
    main(sys.argv[1], [float(a) for a in sys.argv[2:]] or [3, 3.5, 4, 4.5, 5])
