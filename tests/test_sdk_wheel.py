"""The kp-sdk wheel (#473), checked by scripts/check-sdk-wheel at the repo's own Python; CI's
sdk-wheel job runs the same script at the lowest and highest Python the SDK supports."""

import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_the_wheel_holds_kp_sdk_alone_and_takes_confirms_and_reports_in_a_clean_environment():
    assert shutil.which("uv"), "uv builds the wheel and its environment"
    # The installed httpx, whose wheel `uv sync` left in uv's cache; uv still reads the package
    # index once to resolve it, which a cache filled by `uv sync` alone lacks.
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    httpx = importlib.metadata.version("httpx")

    done = subprocess.run(
        [REPO / "scripts/check-sdk-wheel", sys.executable, httpx],
        cwd=REPO, env=env, capture_output=True, text=True,
    )  # fmt: skip

    assert done.returncode == 0, done.stdout + done.stderr
    assert f"kp-sdk smoke passed: Python {sys.version.split()[0]}, httpx {httpx}" in done.stdout


def test_every_name_the_typed_kp_sdk_exports_has_a_declared_type():
    # pyright resolves kp_sdk through the active environment: this test's own
    venv = Path(sys.prefix)
    path = f"{venv / 'bin'}{os.pathsep}{os.environ['PATH']}"
    env = os.environ | {"VIRTUAL_ENV": str(venv), "PATH": path}

    done = subprocess.run(
        [venv / "bin/pyright", "--verifytypes", "kp_sdk", "--ignoreexternal", "--outputjson"],
        cwd=REPO, env=env, capture_output=True, text=True,
    )  # fmt: skip

    report = json.loads(done.stdout)["typeCompleteness"]
    assert report.get("pyTypedPath"), "pyright found no py.typed for kp_sdk"
    assert report["exportedSymbolCounts"]["withKnownType"] > 0  # a run that missed kp_sdk sees none
    untyped = [s["name"] for s in report["symbols"] if not s["isTypeKnown"] or s["isTypeAmbiguous"]]
    assert untyped == []
