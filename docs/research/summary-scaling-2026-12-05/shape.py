"""Shape of the summary's requests for a sections.json: counts and prompt characters by part."""
import glob, json, statistics, sys
from kp_canonicalization.methods import document_summary as ds

def shape(path):
    parts = glob.glob(path + "/*/part.1")
    raw = open(parts[0], "rb").read() if parts else open(path + "/xl.meta", "rb").read()
    start = raw.index(b'{"chunks"')
    doc, _ = json.JSONDecoder().raw_decode(raw[start:].decode("utf-8", "ignore"))
    S = doc["sections"]
    sizes = [len(s["text"]) for s in S]
    targeted = [i for i, s in enumerate(S) if s["target"]]
    outline = "\n".join(f"{ds.label(i)} {s['heading']}" for i, s in enumerate(S))
    maps = [c for c in doc["chunks"] if any(S[i]["target"] for i in c)]
    map_chars = sum(len(ds.map_request(doc, c)["messages"][0]["content"]) for c in maps)
    map_text = sum(len(ds._sections_xml(doc, c)) for c in maps)
    ver = [ds.verify_request(doc, [i], ["x" * 200] * S[i]["target"])["messages"][0]["content"] for i in targeted]
    ver_chars = sum(len(v) for v in ver)
    ver_text = sum(len(ds._titled_sections_xml(doc, [i])) for i in targeted)
    ov = ds.overview_target(sum(sizes))
    return {
        "sections": len(S), "skipped": len(doc["skipped"]), "with_target": len(targeted),
        "chars": sum(sizes), "median_section": int(statistics.median(sizes)) if sizes else 0,
        "max_section": max(sizes, default=0), "sentences": sum(s["target"] for s in S),
        "chunks": len(doc["chunks"]), "map": len(maps), "verify_sections": len(targeted),
        "overview_target": ov, "planned": len(maps) + len(targeted) + (1 + ov if targeted else 0),
        "map_chars": map_chars, "map_outline_chars": len(outline) * len(maps), "map_text_chars": map_text,
        "verify_chars": ver_chars, "verify_text_chars": ver_text, "outline_chars_once": len(outline),
        "title": doc["title"][:50],
    }

for path in sys.argv[1:]:
    r = shape(path)
    print(json.dumps(r, ensure_ascii=False))
