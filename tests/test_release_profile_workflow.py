"""The release-profile workflow's step (#344), run in a scratch repo with a local origin: each
family's newest untagged version is tagged; an older untagged one of a family still stops it."""

import os
import stat
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
STEP = yaml.safe_load((ROOT / ".github/workflows/release-profile.yml").read_text())["jobs"][
    "release"
]["steps"][-1]["run"]
PROFILES = "src/kp_canonicalization/profiles"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout


def scratch(tmp_path: Path, *ids: str) -> Path:
    """A clone whose origin holds `ids` as released profiles, none tagged yet."""
    origin, repo = tmp_path / "origin.git", tmp_path / "repo"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(tmp_path, "init", "-q", "-b", "dev", str(repo))
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "user.name", "test")
    git(repo, "remote", "add", "origin", str(origin))
    (repo / PROFILES).mkdir(parents=True)
    for profile_id in ids:
        (repo / PROFILES / f"{profile_id}.yaml").write_text("released: true\nmethods: {}\n")
    script = repo / "scripts/check-method-versions"  # the real script, run without uv
    script.parent.mkdir()
    script.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "{ROOT / "scripts/check-method-versions"}" "$@"\n'
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "release")
    git(repo, "push", "-q", "origin", "dev")
    return repo


def release(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", STEP], cwd=repo, capture_output=True, text=True, env=os.environ
    )


def tags(repo: Path) -> list[str]:
    return sorted(line.split("\t")[1] for line in git(repo, "ls-remote", "origin").splitlines())


def test_two_families_with_untagged_new_versions_are_both_released(tmp_path):
    repo = scratch(tmp_path, "paper-pdf@1", "demo@1")

    run = release(repo)

    assert run.returncode == 0, run.stdout + run.stderr
    assert tags(repo) == [
        "refs/heads/dev",
        "refs/heads/release/demo-1",
        "refs/heads/release/paper-pdf-1",
        "refs/tags/profile/demo@1",
        "refs/tags/profile/paper-pdf@1",
    ]


def test_an_older_untagged_version_of_a_family_still_stops_the_job(tmp_path):
    repo = scratch(tmp_path, "paper-pdf@1", "paper-pdf@2", "demo@1")

    run = release(repo)

    assert run.returncode == 1
    assert "paper-pdf@1 lacks its tag or release branch" in run.stdout
