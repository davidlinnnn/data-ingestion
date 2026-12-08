"""The kp-sdk wheel (#473), checked by scripts/check-sdk-wheel at the repo's own Python; CI's
sdk-wheel job runs the same script at the lowest and highest Python the SDK supports."""

import importlib.metadata
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_the_wheel_holds_kp_sdk_alone_and_takes_confirms_and_reports_in_a_clean_environment():
    assert shutil.which("uv"), "uv builds the wheel and its environment"
    # Offline: the build backend and httpx come from uv's cache, which `uv sync` filled.
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"} | {"UV_OFFLINE": "1"}
    httpx = importlib.metadata.version("httpx")

    done = subprocess.run(
        [REPO / "scripts/check-sdk-wheel", sys.executable, httpx],
        cwd=REPO, env=env, capture_output=True, text=True,
    )  # fmt: skip

    assert done.returncode == 0, done.stdout + done.stderr
    assert f"kp-sdk smoke passed: Python {sys.version.split()[0]}, httpx {httpx}" in done.stdout
