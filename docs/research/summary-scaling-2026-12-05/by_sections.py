"""Planned summary requests and input size for 880k characters at different section sizes."""
from kp_canonicalization.methods import document_summary as ds

C = 880_000
print("section_chars sections sentences map verify planned in_tokens_M outline_share largest_request_tokens")
for size in (800, 1240, 1400, 3000, 8000, 20000, 100000, C):
    n = max(1, C // size)
    doc = {"title": "Manual", "sections": [
        {"section_id": f"#/{i}", "heading": f"Section {i}", "text": "x" * size, "target": ds.section_target(size)}
        for i in range(n)], "skipped": []}
    doc["chunks"] = ds.pack([size] * n)
    maps = [len(ds.map_request(doc, c)["messages"][0]["content"]) for c in doc["chunks"]]
    outline = sum(len(f"{ds.label(i)} Section {i}") + 1 for i in range(n)) * len(doc["chunks"])
    target = ds.section_target(size)
    ver = [len(ds.verify_request(doc, [i], ["y" * 200] * target)["messages"][0]["content"]) for i in range(n)] if target else []
    ov = ds.overview_target(C)
    chars = sum(maps) + sum(ver)
    print(size, n, n * target, len(maps), len(ver), len(maps) + len(ver) + 1 + ov,
          round(chars / 2.6 / 1e6, 2), f"{outline / chars:.0%}", round(max(maps + ver) / 2.6 / 1000), "k")
