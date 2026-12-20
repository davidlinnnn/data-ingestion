"""#510: the flow's run with real DEV models, one paper and one Markdown manual (public files).

    set -a; . ~/.config/kp-dev/anthropic.env; set +a
    scripts/heavy-lock e2e-real -- .venv/bin/python docs/validation/510/real.py \\
        OUT EVIDENCE.json D3_PACKAGE D3_PYTHON PAPER.pdf MANUAL_DIR [--rehearse]

It starts the model package's d3_server.py (port base + 10), then tools.e2e.up's Stack with
`--models real`, and runs the driver with `--scenarios none --files PAPER.pdf MANUAL_DIR`: no
generated file reaches a paid endpoint. The VLM and the summary are Sonnet 5.5 on Anthropic's
OpenAI-compatible endpoint, as in #199. The PDF workers load tests/profiles/paper-pdf-dev.yaml
with its VLM component replaced by Sonnet 5.5 (the released paper-pdf@1 names company models)
and the d3 settings of a server on this machine; Markdown loads
tests/profiles/markdown-dev.yaml, which names Sonnet 5.5 (the bundled markdown@1 names the
company VLM).
EVIDENCE.json gets a `real` section: the files, every provider request counted from the
bucket's receipts, and their price. `--rehearse` is the same run on the launcher's stand-ins.
"""

import asyncio
import hashlib
import importlib.util
import json
import os
import secrets
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

from kp_canonicalization.ports.object_store import S3ObjectStore  # noqa: E402
from tools.e2e import up  # noqa: E402

ANTHROPIC = "https://api.anthropic.com/v1"
MODEL = "anthropic/claude-sonnet-5-5"
PRICE_PER_MTOK = (2.0, 10.0)  # Sonnet 5.5, USD per million input and output tokens (#199)
PORT_BASE = 18700
# d3_server.py on this machine serves one forward at a time, slowly (#516's handoff)
PDF_SETTINGS = {"d3_request_deadline_s": {"total": 120}, "d3_concurrency_per_document": 1}


def load(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def sends() -> dict:
    """Per method, the requests the workers sent and their tokens, from the bucket's receipts."""
    counts = load(REPO / "docs/validation/199/tokens.py").counts
    store = S3ObjectStore.from_env()
    table: dict[str, dict] = {}
    for key in sorted(k for k in await store.list_prefix("requests/") if "/receipts/" in k):
        receipt = json.loads(await store.get(key))
        row = table.setdefault(
            receipt["method"],
            {"requests": 0, "input_tokens": 0, "output_tokens": 0, "unmeasured": 0, "models": []},
        )
        row["requests"] += 1
        measured = counts(receipt.get("usage"))
        if measured is None:
            row["unmeasured"] += 1
        else:
            row["input_tokens"] += measured[0]
            row["output_tokens"] += measured[1]
        if receipt.get("model") and receipt["model"] not in row["models"]:
            row["models"].append(receipt["model"])
    return table


def main(argv: list[str]) -> int:
    rehearse = "--rehearse" in argv
    out, evidence, package, python, paper, manual = (
        Path(a).expanduser() for a in argv if a != "--rehearse"
    )
    out.mkdir(parents=True, exist_ok=True)
    dev = (REPO / "tests/profiles/paper-pdf-dev.yaml").read_text()
    assert dev.count("openai/gpt-6-luna") == 3, "the DEV profile's VLM methods changed"
    profile = out / "paper-pdf-real.yaml"
    profile.write_text(dev.replace("openai/gpt-6-luna", MODEL))
    d3 = None
    if not rehearse:
        key = os.environ["ANTHROPIC_API_KEY"]
        request = urllib.request.Request(
            f"{ANTHROPIC}/models/{MODEL.partition('/')[2]}",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
        )
        try:  # free: refuse to start when the provider refuses the key
            urllib.request.urlopen(request, timeout=10).close()
        except urllib.error.HTTPError as exc:
            raise SystemExit(f"the provider refuses the API key: HTTP {exc.code}") from exc
        port = PORT_BASE + 10
        if up.taken(port):
            raise SystemExit(f"port already in use: {port}")
        d3_key = secrets.token_hex(16)
        os.environ.update(
            KP_VLM_BASE_URL=ANTHROPIC,
            KP_VLM_HEADERS=json.dumps({"Authorization": f"Bearer {key}"}),
            KP_SUMMARY_BASE_URL=ANTHROPIC,
            KP_SUMMARY_HEADERS=json.dumps({"Authorization": f"Bearer {key}"}),
            KP_D3_BASE_URL=f"http://127.0.0.1:{port}",
            KP_D3_HEADERS=json.dumps({"Authorization": f"Bearer {d3_key}"}),
        )
        d3 = subprocess.Popen(
            [str(python), str(package / "d3_server.py"), "--device", "mps", "--batch-size", "1",
             "--port", str(port)],
            env={**os.environ, "DECISION_API_KEY": d3_key, "HF_HUB_OFFLINE": "1",
                 "TRANSFORMERS_OFFLINE": "1", "PYTORCH_ENABLE_MPS_FALLBACK": "0"},
            stdout=(out / "d3-server.log").open("w"),
            stderr=subprocess.STDOUT,
        )  # fmt: skip

        def healthy() -> bool:
            if d3.poll() is not None:
                raise SystemExit(f"d3 server exited; see {out / 'd3-server.log'}")
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2).close()
            except OSError:
                return False
            return True

    try:
        if d3:
            up.wait_for("the d3 server", healthy, 900)
        stack = up.Stack(
            out,
            PORT_BASE,
            ["pdf", "markdown"],
            "fake" if rehearse else "real",
            profiles={"pdf": profile, "markdown": REPO / "tests/profiles/markdown-dev.yaml"},
            settings={"pdf": PDF_SETTINGS},
        )
        with stack as config:
            path = out / "config.json"
            path.write_text(json.dumps(config, indent=1) + "\n")
            driver = [sys.executable, "-m", "tools.e2e.run", str(path), "--scenarios", "none",
                      "--evidence", str(evidence), "--files", str(paper), str(manual)]  # fmt: skip
            code = subprocess.run(driver, cwd=REPO).returncode
            table = asyncio.run(sends())
    finally:
        if d3:
            d3.terminate()
            d3.wait(timeout=30)
    usd = sum(
        (row["input_tokens"] * PRICE_PER_MTOK[0] + row["output_tokens"] * PRICE_PER_MTOK[1]) / 1e6
        for method, row in table.items()
        if not method.startswith("d3-check")  # d3 runs on this machine
    )
    report = json.loads(evidence.read_text())
    report["real"] = {
        "rehearsal": rehearse,
        "files": {
            paper.name: sha(paper),
            **{f.relative_to(manual).as_posix(): sha(f) for f in sorted(manual.rglob("*")) if f.is_file()},
        },
        "pdf_profile": f"tests/profiles/paper-pdf-dev.yaml with openai/gpt-6-luna -> {MODEL}",
        "sends": table,
        "usd": round(usd, 4),
        "price_per_mtok": PRICE_PER_MTOK,
    }  # fmt: skip
    evidence.write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps(report["real"]["sends"], indent=1), f"\nUS${usd:.4f}")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
