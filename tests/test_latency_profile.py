"""#586: the latency profile's self-test runs in CI (docs/validation/586/profile.py)."""

import subprocess
import sys
from pathlib import Path

PROFILE = Path(__file__).resolve().parents[1] / "docs/validation/586/profile.py"


def test_the_profile_selftest_passes() -> None:
    done = subprocess.run(
        [sys.executable, "-I", str(PROFILE), "--selftest"], capture_output=True, text=True
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.strip() == "selftest ok"
