"""#440: the parse record and the summary's input of every measured Markdown document, before and
after the ticket's change, through the real prepare and parse stages of the draft markdown@1.

    .venv/bin/python docs/validation/440/compare.py run OUT     # write OUT/<doc>/ and OUT/results.json
    .venv/bin/python docs/validation/440/compare.py diff BEFORE AFTER [TABLE]

`run` keeps each document's parse.json and summary-input.json in OUT, outside git: they hold the
documents' text. In parse.json the 64-hex reuse key after `items/` is replaced by `KEY` (the
method's module digest is in it, so the move changes it by design); every sha256 of content stays.
`diff` compares the two runs byte for byte and writes TABLE (digests and pass/fail only).

The documents: #351's 20 (manifest.json, roots in sources.json), the Markdown sources of #401's 40
(its 8 papers are PDFs, which markdown-parse never reads) and #421's file. A document the stage
fails (u11 names images #401 did not fetch: ATTACHMENT_MISSING) keeps its reason, and its parsed
document and summary input come from the method directly.
"""

import asyncio
import hashlib
import json
import re
import sys
import time
from pathlib import Path

from kp_canonicalization.identity import canonical_json
from kp_canonicalization.methods import markdown_parse
from kp_canonicalization.ports.object_store import DictObjectStore
from kp_canonicalization.ports.status_reporter import RecordingStatusReporter
from kp_canonicalization.profile import load_profile
from kp_canonicalization.stages import Ports, PrepareInput, ProcessingFailure, Runtime, markdown

ROOT = Path(__file__).parents[3]
V351 = ROOT / "docs" / "validation" / "351"
DATA = Path.home() / "kp-data"
READ = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
        ".webp": "image/webp"}  # fmt: skip
KEY = re.compile(r"(items/)[0-9a-f]{64}(/)")
UNSEEN_401 = ["u06-auto-alumni", "u07-rfc-c-str-literal", "u08-rfc-demote-darwin",
              "u09-registry-deploying", "u10-rocketmq-deployment-zh",
              "u11-rocketmq-controller-design-zh", "l01-rfc-try-trait-v2", "l02-kep-node-swap",
              "l03-rocketmq-operation-zh"]  # fmt: skip
SELF_MADE_401 = ["m01-build-cache-incident", "m02-order-db-incident-zh",
                 "m03-platform-sync-minutes", "m04-release-review-minutes",
                 "m05-account-review-policy"]  # fmt: skip


def documents() -> list[tuple[str, str, Path, str, list[str]]]:
    """(id, set, package root, main path, attachment paths) of each document."""
    roots = {d["id"]: d["root"] for d in json.loads((V351 / "sources.json").read_text())["documents"]}
    docs = []
    for d in json.loads((V351 / "manifest.json").read_text())["documents"]:
        paths = [f["path"] for f in d["files"] if f["path"] != d["main"]]
        root = V351 / Path(roots[d["id"]]).expanduser()
        docs.append((d["id"], "351 (401 seen)" if d["id"][0] in "ps" else "351", root, d["main"], paths))
    docs.append(("manual", "401 seen", DATA / "375" / "item4", "MANUAL.txt", []))
    for doc in SELF_MADE_401:
        docs.append((doc, "401 unseen", ROOT / "docs" / "validation" / "401" / "self-made", f"{doc}.md", []))
    for doc in UNSEEN_401:
        docs.append((doc, "401 unseen", DATA / "401" / "r2" / "unseen-text", f"{doc}.md", []))
    docs.append(("oh-telephony-kit", "421", DATA / "421" / "doc", "oh-telephony-kit.md", []))
    return docs


async def parse_one(runtime: Runtime, root: Path, main: str, attachments: list[str]):
    ports = Ports(store=DictObjectStore(), reporter=RecordingStatusReporter())
    files = []
    for path, role in [(main, "main"), *((a, "attachment") for a in attachments)]:
        data = (root / path).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        await ports.store.put_if_absent(f"custody/{sha}", data)
        media = "text/markdown" if role == "main" else READ.get(Path(path).suffix.lower(), "image/svg+xml")
        files.append({"path": path, "role": role, "custody_ref": f"s3://kp-dev/custody/{sha}",
                      "sha256": sha, "size": len(data), "media_type": media})  # fmt: skip
    start = {"request_id": "req_1", "document_uid": "doc_1", "source_revision_id": "srv_1",
             "files": files, "adopted_version": "markdown@1", "adoption_sequence": 1,
             "initiator": "source", "priority": "normal", "trace_id": "0"}  # fmt: skip
    began = time.perf_counter()
    plan = await markdown.run_prepare(PrepareInput(start, "run_1"), ports, runtime)
    result = await markdown.run_parse(markdown.ParseInput("doc_1", plan), ports, runtime)
    seconds = time.perf_counter() - began
    record = await ports.store.get(result.ref)
    summary = await ports.store.get(json.loads(record)["summary_input"]["ref"])
    return KEY.sub(r"\1KEY\2", record.decode()).encode(), summary, seconds


def run(out: Path) -> None:
    profile = load_profile(ROOT / "tests" / "profiles" / "markdown-dev.yaml")
    runtime = Runtime(profile=profile, custody_bucket="kp-dev", build_id="compare")
    results = {}
    for doc, group, root, main, attachments in documents():
        if not (root / main).exists():
            results[doc] = {"set": group, "outcome": "SOURCE ABSENT"}
            continue
        outcome = "parsed"
        try:
            record, summary, seconds = asyncio.run(parse_one(runtime, root, main, attachments))
        except ProcessingFailure as e:  # the stage fails: compare the method's own outputs
            outcome, document = e.reason, markdown_parse.parse((root / main).read_bytes())
            # before #440 the summary's input was built in the stage, after it in the package
            summary_document = vars(markdown_parse).get("summary_document") or vars(markdown)[
                "summary_document"
            ]
            record = canonical_json(document)
            summary = canonical_json({"document": summary_document(document)})
            seconds = 0.0
        (out / doc).mkdir(parents=True, exist_ok=True)
        (out / doc / "parse.json").write_bytes(record)
        (out / doc / "summary-input.json").write_bytes(summary)
        results[doc] = {
            "set": group,
            "outcome": outcome,
            "parse": hashlib.sha256(record).hexdigest(),
            "summary_input": hashlib.sha256(summary).hexdigest(),
            "main_sha256": hashlib.sha256((root / main).read_bytes()).hexdigest(),
            "seconds": round(seconds, 3),
        }
        print(doc, results[doc]["outcome"], results[doc]["seconds"], flush=True)
    (out / "results.json").write_text(json.dumps(results, indent=1) + "\n")


def diff(before: Path, after: Path, table: Path | None) -> int:
    old = json.loads((before / "results.json").read_text())
    new = json.loads((after / "results.json").read_text())
    rows, failed = [], 0
    for doc in old.keys() | new.keys():
        a, b = old.get(doc, {}), new.get(doc, {})
        same = "parse" in a and all(
            a.get(k) == b.get(k) for k in ("outcome", "parse", "summary_input", "main_sha256")
        )
        failed += not same
        rows.append((a.get("set", b.get("set")), doc, a.get("main_sha256", "")[:12],
                     a.get("parse", a.get("outcome"))[:12], b.get("parse", b.get("outcome", ""))[:12],
                     a.get("summary_input", "")[:12], b.get("summary_input", "")[:12],
                     "pass" if same else "FAIL"))  # fmt: skip
    rows.sort()
    lines = ["| Set | Document | main sha256 | parse.json before | after | summary input before | after | Result |",
             "|---|---|---|---|---|---|---|---|"]  # fmt: skip
    lines += ["| " + " | ".join(f"`{c}`" if i in (2, 3, 4, 5, 6) and c else c for i, c in enumerate(r)) + " |"
              for r in rows]  # fmt: skip
    text = "\n".join(lines) + f"\n\n{len(rows) - failed} of {len(rows)} identical.\n"
    print(text)
    if table:
        table.write_text(text)
    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1] == "run":
        run(Path(sys.argv[2]))
    else:
        sys.exit(diff(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]) if len(sys.argv) > 4 else None))
