"""Request counts, input tokens, largest request and wall-clock of the document summary for
synthetic document shapes, today and under each lever. Prompt lengths are arithmetic built on
the method's own request builders (asserted equal to them in self_check()); nothing is sent.

    uv run --frozen python model.py            # prints the Markdown tables
"""
import functools
import math
import random
import sys

from kp_canonicalization.methods import document_summary as ds

LAT = 2.4          # s per request (instructed assumption; measured on 1-2k token prompts)
CONC = 4           # summary_concurrency_per_document
REPAIR = 0.08      # share of section sentences sent to repair (measured 6.5-10.5 %, #199)
OV_REPAIR = 0.06   # the same for overview sentences (measured 5-7 %)
CITED = 3          # sections an overview sentence cites (assumption; the code sets no limit)
GROUP, GROUP_OUT = 200, 10   # hierarchical reduce: statements per request, sentences back
TITLE = 40
LANGS = {  # chars per token (measured on the DEV model), bytes per char, heading and sentence chars
    "en": {"cpt": 2.6, "bpc": 1, "h": 24, "s": 200},
    "zh": {"cpt": 1.4, "bpc": 3, "h": 10, "s": 80},
}
TEXT_SHARE = 0.89  # summarized chars / file bytes for English (measured on the 1 MB synthetic file)
SHAPES = ["tiny 300", "mixed 150/3650", "small 1.2k", "moderate 5k", "large 20k", "large 100k", "no headings"]
MB = [1, 5, 20]


def plen(request):
    return len(request["messages"][0]["content"])


def lab(i):
    return len(ds.label(i))


# Fixed characters of each prompt, taken from the method's builders on an empty document.
_E = {"title": "", "sections": [{"heading": "", "text": "", "target": 1}]}
SEC = len(ds._section_xml(0, _E["sections"][0])) - lab(0)          # one <section> wrapper
WRAP = len(ds._sections_xml(_E, [])) - 0                            # <sections>\n\n</sections>
MAPF = plen(ds.map_request(_E, [0])) - (lab(0) + 1) - (WRAP + SEC + lab(0)) - len("- S1: 1 sentence(s)")
VERF = plen(ds.verify_request(_E, [0], [])) - (WRAP + SEC + lab(0))
SENT = len('<sentence n="1"></sentence>') - 1
REPF = plen(ds.repair_request(_E, [0], "", "")) - (WRAP + SEC + lab(0))
REDF = plen(ds.reduce_request(_E, [], 15))


@functools.lru_cache(maxsize=None)
def outline_len(n, h, lo=0, hi=None):
    hi = n if hi is None else hi
    return sum(lab(i) + 1 + h for i in range(lo, hi)) + max(0, hi - lo - 1)


def xml_len(items, h):
    """<sections> of items [(index, text chars)]."""
    return WRAP + sum(SEC + lab(i) + h + t for i, t in items) + max(0, len(items) - 1)


def map_len(n, h, items, targets, outline):
    lines = [len(f"- S{i + 1}: {t} sentence(s)") for (i, _), t in zip(items, targets) if t]
    return MAPF + TITLE + outline + xml_len(items, h) + sum(lines) + max(0, len(lines) - 1)


def listing(count, s):
    return sum(SENT + len(str(n)) + s for n in range(1, count + 1)) + max(0, count - 1)


def verify_len(h, items, count, s):
    return VERF + TITLE + xml_len(items, h) + listing(count, s)


def repair_len(h, items, s):
    return REPF + TITLE + xml_len(items, h) + s + 150  # 150: the judge's reason


def reduce_len(count, h, s):
    return REDF + TITLE + sum(len(f"[{n}] () ") + h + s for n in range(1, count + 1)) + max(0, count - 1)


def self_check():
    rnd = random.Random(1)
    secs = [{"heading": "h" * 24, "text": "x" * rnd.randint(0, 9000)} for _ in range(137)]
    for sec in secs:
        sec["target"] = ds.section_target(len(sec["text"]))
    doc = {"title": "t" * TITLE, "sections": secs, "chunks": ds.pack([len(x["text"]) for x in secs])}
    for chunk in doc["chunks"]:
        items = [(i, len(secs[i]["text"])) for i in chunk]
        want = plen(ds.map_request(doc, chunk))
        assert want == map_len(137, 24, items, [secs[i]["target"] for i in chunk], outline_len(137, 24)), "map"
        want = plen(ds.verify_request(doc, chunk, ["y" * 200] * 3))
        assert want == verify_len(24, items, 3, 200), "verify"
        assert plen(ds.repair_request(doc, chunk, "y" * 200, "r" * 150)) == repair_len(24, items, 200), "repair"
    statements = [(i % 137, "y" * 200) for i in range(1234)]
    assert plen(ds.reduce_request(doc, statements, 15)) == reduce_len(1234, 24, 200), "reduce"


def sizes_of(shape, chars):
    if shape == "no headings":
        return [chars]
    if shape.startswith("mixed"):
        unit = [150] * 7 + [3650] * 3
        return (unit * (chars // sum(unit) + 1))[: max(1, chars * 10 // sum(unit))]
    size = {"tiny 300": 300, "small 1.2k": 1200, "moderate 5k": 5000, "large 20k": 20000,
            "large 100k": 100000}[shape]
    return [size] * max(1, chars // size)


def tree(count):
    """Hierarchical reduce over count statements: (requests, statements read, levels)."""
    requests = read = levels = 0
    while count > GROUP:
        groups = math.ceil(count / GROUP)
        requests, read, levels, count = requests + groups, read + count, levels + 1, groups * GROUP_OUT
    return requests, read, levels, count


@functools.lru_cache(maxsize=None)
def plan(lang, mb, shape, levers="", conc=CONC):
    """One document's summary. levers: any of A B C F G I Q K (see the report)."""
    p = LANGS[lang]
    cpt, h, s = p["cpt"], p["h"], p["s"]
    chars = int(mb * 1e6 * TEXT_SHARE / p["bpc"])
    sizes = sizes_of(shape, chars)
    n = len(sizes)
    scale = cpt / 2.6 if "G" in levers else 1.0          # G: the constants become token sizes
    cap = int(ds.CHUNK_CHARS * scale * (3 if "K" in levers else 1))

    def target(c):
        if c < ds.MIN_SECTION_CHARS * scale:
            return 0
        return min(ds.MAX_SECTION_SENTENCES, math.ceil(c / (ds.CHARS_PER_SECTION_SENTENCE * scale)))

    targets = [target(c) for c in sizes]
    # chunks: lists of (section index, chars, sentences asked, is a part of a split section)
    chunks, size, extra_req, extra_chars, big = [], 0, 0, 0, 0
    statements = 0
    for i, c in enumerate(sizes):
        if "F" in levers and c > cap:
            parts = math.ceil(c / cap)
            per = math.ceil(c / parts)
            kind = "part"
            if parts <= targets[i]:
                asked = [targets[i] // parts + (k < targets[i] % parts) for k in range(parts)]
            else:  # 2 unpublished, unverified part statements each, reduced to the section's sentences
                asked = [2] * parts
                kind = "internal"
                requests, read, _, left = tree(2 * parts)
                extra_req += requests + 1 + targets[i]
                extra_chars += (requests + 1) * (REDF + TITLE) + (read + left) * (s + h + 8)
                check = verify_len(h, [(i, per), (i, per)], 1, s)  # against the 2 parts it cites
                extra_chars += targets[i] * check
                big = max(big, check, REDF + TITLE + min(2 * parts, GROUP) * (s + h + 8))
            chunks += [[(i, per, a, kind)] for a in asked]
            size = cap  # the next section opens a new chunk
            statements += targets[i]
            continue
        if not chunks or size + c > cap or chunks[-1][0][3]:
            chunks.append([])
            size = 0
        chunks[-1].append((i, c, targets[i], False))
        size += c
        statements += targets[i]

    maps = verifies = repairs = 0
    map_chars = verify_chars = repair_chars = 0
    slow = 0.0  # sum over chunks of its seconds
    in_flight = 0
    for chunk in chunks:
        asked = sum(a for _, _, a, _ in chunk)
        if not asked:
            continue
        items = [(i, c) for i, c, _, _ in chunk]
        lo, hi = chunk[0][0], chunk[-1][0] + 1
        if "A" in levers:
            outline = outline_len(n, h, max(0, lo - 20), min(n, hi + 20))
        else:
            outline = outline_len(n, h)
        length = map_len(n, h, items, [a for _, _, a, _ in chunk], outline)
        maps, map_chars, big = maps + 1, map_chars + length, max(big, length)
        if chunk[0][3] == "internal" and "W" not in levers:  # W: verify the part statements too
            slow += LAT
            continue
        if "Q" in levers:  # verify reads each sentence with its 2 quotes of 150 chars, no section text
            length = VERF + TITLE + listing(asked, s + 300)
            verifies, verify_chars, big = verifies + 1, verify_chars + length, max(big, length)
            in_flight = max(in_flight, 1)
        elif "B" in levers:
            length = verify_len(h, items, asked, s)
            verifies, verify_chars, big = verifies + 1, verify_chars + length, max(big, length)
            in_flight = max(in_flight, 1)
        else:
            for i, c, a, _ in chunk:
                if a:
                    length = verify_len(h, [(i, c)], a, s)
                    verifies, verify_chars, big = verifies + 1, verify_chars + length, max(big, length)
            in_flight = max(in_flight, sum(1 for x in chunk if x[2]))
        for i, c, a, _ in chunk:  # a repair and its verify read the sentence's own section (or part)
            repairs += a * REPAIR
            repair_chars += a * REPAIR * (repair_len(h, [(i, c)], s) + verify_len(h, [(i, c)], 1, s))
        slow += LAT * (2 + 2 * (1 - (1 - REPAIR) ** asked)) * (1.6 if "Q" in levers else 1)

    reduces = reduce_chars = ov = ov_chars = levels = 0
    if statements:
        ov = ds.overview_target(sum(sizes))
        left = statements
        if "C" in levers:
            requests, read, levels, left = tree(statements)
            reduces += requests
            reduce_chars += requests * (REDF + TITLE) + read * (s + h + 8)
            big = max(big, reduce_len(min(statements, GROUP), h, s))
        reduces += 1
        length = reduce_len(left, h, s)
        reduce_chars, big = reduce_chars + length, max(big, length)
        cited = min(CITED, n)
        if "I" in levers:  # against the statements it cites (5 assumed), not their sections' text
            length = VERF + TITLE + 5 * (s + h + 8) + s
        else:
            biggest = sorted(sizes, reverse=True)[:cited]
            length = verify_len(h, list(enumerate(biggest)), 1, s)
        ov_chars = ov * length * (1 + 2 * OV_REPAIR)
        big = max(big, length)

    planned = maps + verifies + reduces + ov + extra_req
    expected = planned + 2 * repairs + 2 * ov * OV_REPAIR
    chars_in = map_chars + verify_chars + repair_chars + reduce_chars + ov_chars + extra_chars
    overview_s = LAT * (levels + 1 + 1 + 2 * (1 - (1 - OV_REPAIR) ** ov)) if statements else 0
    active = sum(1 for chunk in chunks if any(a for _, _, a, _ in chunk))
    wall = slow / min(conc, max(1, active)) + overview_s if active else 0
    need = math.ceil(slow / max(1, 900 - overview_s)) if active else 0
    return {
        "chars": chars, "sections": n, "sentences": statements, "chunks": active, "maps": maps,
        "verifies": verifies, "planned": round(planned), "expected": round(expected),
        "tokens": chars_in / cpt, "map_tokens": map_chars / cpt, "verify_tokens": verify_chars / cpt,
        "largest": big / cpt, "wall": wall, "conc_for_900": need, "in_flight": in_flight * conc,
        "floor": 2 * chars / cpt,
    }


def num(x):
    if x >= 1e6:
        return f"{x / 1e6:.1f}M"
    if x >= 1e4:
        return f"{x / 1e3:.0f}k"
    return f"{x:,.0f}"


def dur(x):
    return f"{x / 60:.0f} min" if x >= 600 else f"{x:.0f} s"


def table(levers, langs=("en", "zh"), mbs=MB, base=None, only_changed=False):
    head = "| Language | Size | Shape | Sections | Chunks | Requests planned (with repairs) | Input tokens | Largest request (tokens) | Wall-clock at 4 | Concurrency to fit 900 s |"
    if base is not None:
        head = "| Language | Size | Shape | Requests planned | Input tokens | Largest request (tokens) | Wall-clock at 4 |"
    rows = [head, "|" + "---|" * (head.count("|") - 1)]
    for lang in langs:
        for mb in mbs:
            for shape in SHAPES:
                r = plan(lang, mb, shape, levers)
                if base is None:
                    rows.append(
                        f"| {lang} | {mb} MB | {shape} | {r['sections']:,} | {r['chunks']:,} | "
                        f"{r['planned']:,} ({r['expected']:,}) | {num(r['tokens'])} | {num(r['largest'])} | "
                        f"{dur(r['wall'])} | {r['conc_for_900']} |")
                    continue
                b = plan(lang, mb, shape, base)
                same = all(abs(r[k] - b[k]) <= 0.02 * max(1, b[k]) for k in ("planned", "tokens", "largest", "wall"))
                if only_changed and same:
                    continue
                rows.append(
                    f"| {lang} | {mb} MB | {shape} | {b['planned']:,} → {r['planned']:,} | "
                    f"{num(b['tokens'])} → {num(r['tokens'])} | {num(b['largest'])} → {num(r['largest'])} | "
                    f"{dur(b['wall'])} → {dur(r['wall'])} |")
    return "\n".join(rows)


if __name__ == "__main__":
    self_check()
    which = sys.argv[1] if len(sys.argv) > 1 else "tables"
    if which == "calibrate":
        # the 1 MB and 20 MB synthetic files of #353: 710 and 14,361 sections of about 1,240 chars
        for count in (710, 14361):
            sizes = [1240] * count
            chunks = ds.pack(sizes)
            hd = len("Section 000")
            m = sum(map_len(count, hd, [(i, 1240) for i in c], [1] * len(c), outline_len(count, hd)) for c in chunks)
            v = sum(verify_len(hd, [(i, 1240)], 1, 200) for i in range(count))
            print(count, "chunks", len(chunks), "planned", len(chunks) + count + 1 + 15, "map chars", m,
                  "outline", outline_len(count, hd) * len(chunks), "verify chars", v)
        sys.exit()
    print("## Today\n\n" + table(""))
    for name, lv in (("A", "A"), ("B", "B"), ("C", "C"), ("F", "F"), ("G", "G"), ("I", "I"), ("Q", "Q"), ("K", "K")):
        print(f"\n## Lever {name} alone (rows within 2 % of today are left out)\n\n" + table(lv, base="", only_changed=True))
    for name, lv in (("P1", "ACFI"), ("P2", "ABCFGI"), ("P3", "ACFGIQ")):
        print(f"\n## Package {name} ({lv})\n\n" + table(lv))


def overview_only(lang, mb, big_chunks=False, conc=CONC):
    """Lever O: every chunk mapped to 2 unpublished statements, a hierarchical reduce, and each
    overview sentence verified against the text of the 2 chunks it cites. No section sentences.
    Chunks are filled to the cap whatever the headings are, so the shape does not matter."""
    p = LANGS[lang]
    cpt, h, s = p["cpt"], p["h"], p["s"]
    chars = int(mb * 1e6 * TEXT_SHARE / p["bpc"])
    cap = int(ds.CHUNK_CHARS * cpt / 2.6 * (3 if big_chunks else 1))
    chunks = math.ceil(chars / cap)
    one = map_len(chunks, h, [(chunks, cap)], [2], outline_len(41, h))
    requests, read, levels, left = tree(2 * chunks)
    ov = ds.overview_target(chars)
    check = verify_len(h, [(chunks, cap), (chunks, cap)], 1, s)
    total = chunks * one + (requests + 1) * (REDF + TITLE) + (read + left) * (s + h + 8) + ov * check * (1 + 2 * OV_REPAIR)
    wall = chunks * LAT / conc + LAT * (levels + 2 + 2 * (1 - (1 - OV_REPAIR) ** ov))
    return {"planned": chunks + requests + 1 + ov, "tokens": total / cpt, "largest": max(one, check) / cpt,
            "wall": wall, "conc_for_900": math.ceil(chunks * LAT / 880)}


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "all":
    print("\n## Lever O (overview only; any shape)\n\n| Language | Size | Chunks of | Requests planned | Input tokens | Largest request (tokens) | Wall-clock at 4 | Concurrency to fit 900 s |\n|---|---|---|---|---|---|---|---|")
    for lang in LANGS:
        for mb in MB:
            for bigc in (False, True):
                r = overview_only(lang, mb, bigc)
                print(f"| {lang} | {mb} MB | {'3x' if bigc else '1x'} | {r['planned']:,} | {num(r['tokens'])} | {num(r['largest'])} | {dur(r['wall'])} | {r['conc_for_900']} |")
