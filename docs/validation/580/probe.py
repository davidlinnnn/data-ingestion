"""In-container probe (#580): repeat the inference worker's parse_group and assemble calls on one
paper, read from stdin, and after each call record RssAnon, then RssAnon after gc.collect() with
the gc object count, and (phase B, or the trim step of phase A) after glibc malloc_trim(0).

    kubectl exec -i POD -- python -c "$(cat probe.py)" PASSES_A PASSES_B < paper.pdf

Phase A: PASSES_A passes over the paper without trimming, then one malloc_trim(0).
Phase B: PASSES_B passes, malloc_trim(0) after every call.
Calls run on a 22-thread pool, as asyncio.to_thread does in the worker. Prints JSON lines only:
counts and sizes, no document content.
"""

import ctypes
import gc
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from kp_canonicalization.methods.docling_parse import pipeline
from kp_canonicalization.methods.docling_parse.serialization import Group, PageImage, restore_page

libc = ctypes.CDLL("libc.so.6")
pool = ThreadPoolExecutor(max_workers=22)


def anon_kb() -> int:
    for line in open("/proc/self/status"):
        if line.startswith("RssAnon:"):
            return int(line.split()[1])
    raise RuntimeError


def threads() -> int:
    for line in open("/proc/self/status"):
        if line.startswith("Threads:"):
            return int(line.split()[1])
    raise RuntimeError


def call(fn, *args):
    return pool.submit(fn, *args).result()


def record(phase: str, n: int, what: str, t0: float, trim: bool) -> None:
    row = {"phase": phase, "n": n, "call": what, "s": round(time.monotonic() - t0, 2),
           "anon_kb": anon_kb(), "threads": threads()}
    gc.collect()
    row["anon_kb_after_gc"] = anon_kb()
    row["gc_objects"] = len(gc.get_objects())
    if trim:
        started = time.monotonic()
        libc.malloc_trim(0)
        row["trim_ms"] = round((time.monotonic() - started) * 1000, 1)
        row["anon_kb_after_trim"] = anon_kb()
    print(json.dumps(row), flush=True)


def one_pass(data: bytes, phase: str, n: int, trim: bool) -> int:
    count = None
    groups, pages = [], []
    first = 1
    while count is None or first <= count:
        last = first + 4 if count is None else min(first + 4, count)
        t0 = time.monotonic()
        count, captured = call(pipeline.parse_group, data, [first, last])
        last = min(last, count)
        captured = captured[: last - first + 1]
        n += 1
        record(phase, n, f"parse_group {first}-{last}", t0, trim)
        groups.append(Group.model_validate({
            "schema": "docling-parse-group/v1", "pages": (first, last),
            "source_sha256": "0" * 64, "page_count": count, "source_name": "paper.pdf",
            "page_results": [page for page, _ in captured],
            "page_images": [PageImage(page=p.page_no, ref="x", sha256="0" * 64) for p, _ in captured],
        }))
        pages += [call(restore_page, page, png) for page, png in captured]
        del captured
        first = last + 1
    t0 = time.monotonic()
    document, pictures = call(pipeline.assemble, groups, pages, data)
    del document, pictures, groups, pages
    n += 1
    record(phase, n, "assemble", t0, trim)
    return n


def main() -> None:
    passes_a, passes_b = int(sys.argv[1]), int(sys.argv[2])
    data = sys.stdin.buffer.read()
    print(json.dumps({"phase": "start", "anon_kb": anon_kb(), "threads": threads()}), flush=True)
    n = 0
    for _ in range(passes_a):
        n = one_pass(data, "A", n, trim=False)
    before = anon_kb()
    libc.malloc_trim(0)
    print(json.dumps({"phase": "A-end-trim", "anon_kb_before": before, "anon_kb_after": anon_kb()}),
          flush=True)
    for _ in range(passes_b):
        n = one_pass(data, "B", n, trim=True)


main()
