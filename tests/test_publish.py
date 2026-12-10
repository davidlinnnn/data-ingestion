"""scripts/publish (#540): split trees onto their product repos' master, here three bare repos."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/publish"
TREES = ("kp-admission", "kp-canonicalization", "knowledge-platform-chart")
CI = "stages: [build]\n"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo, check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip


def split_out(root: Path, source: str, version: str) -> Path:
    """What scripts/split leaves: one directory per tree, each naming its source commit."""
    for tree in TREES:
        (root / tree).mkdir(parents=True)
        (root / tree / "SOURCE.md").write_text(f"# {tree}\n\n- Source: commit `{source}`.\n")
        (root / tree / "app.py").write_text(f"VERSION = {version!r}\n")
    (root / "kp-admission/gone.txt").write_text("only in the first\n") if version == "1" else None
    weights = root / "kp-canonicalization/weights/m"
    weights.mkdir(parents=True)
    (weights / "big.bin.part00").write_bytes(b"\1" * 4096)
    (weights / "big.bin.part01").write_bytes(b"\2" * 100)
    return root


def publish(out: Path, remotes: Path, *flags: str) -> subprocess.CompletedProcess:
    identity = {f"GIT_{who}_{what}": value for who in ("AUTHOR", "COMMITTER")
                for what, value in (("NAME", "t"), ("EMAIL", "t@example.com"))}  # fmt: skip
    return subprocess.run(
        [str(SCRIPT), *flags, str(out), f"{remotes}/"],
        capture_output=True, text=True, env=os.environ | identity,
    )  # fmt: skip


@pytest.fixture
def remotes(tmp_path) -> Path:
    """Three empty bare repos, kp-admission's holding the company's CI file already."""
    root = tmp_path / "remotes"
    for tree in TREES:
        git(tmp_path, "init", "-q", "--bare", str(root / f"{tree}.git"))
    seed = tmp_path / "seed"
    git(tmp_path, "clone", "-q", str(root / "kp-admission.git"), str(seed))
    (seed / ".gitlab-ci.yml").write_text(CI)
    git(seed, "add", "-A")
    git(seed, "commit", "-qm", "the company's CI file")
    git(seed, "push", "-q", "origin", "HEAD:master")
    return root


def log(remotes: Path, tree: str) -> list[str]:
    return git(remotes / f"{tree}.git", "log", "--format=%s", "master").splitlines()


def test_two_publishes_add_one_commit_each_keep_the_ci_file_and_no_new_weights(tmp_path, remotes):
    first, second = "a" * 40, "b" * 40
    one = split_out(tmp_path / "one", first, "1")
    two = split_out(tmp_path / "two", second, "2")

    assert publish(one, remotes, "--push").returncode == 0
    counts = {tree: len(log(remotes, tree)) for tree in TREES}
    weights_before = git(remotes / "kp-canonicalization.git", "ls-tree", "-r", "master", "weights")
    done = publish(two, remotes, "--push")

    assert done.returncode == 0, done.stderr
    for tree in TREES:
        assert len(log(remotes, tree)) == counts[tree] + 1
        assert second in log(remotes, tree)[0] and first in log(remotes, tree)[1]
        shown = git(remotes / f"{tree}.git", "show", "master:app.py")
        assert shown == "VERSION = '2'\n"
    admission = remotes / "kp-admission.git"
    assert git(admission, "show", "master:.gitlab-ci.yml") == CI
    assert "gone.txt" not in git(admission, "ls-tree", "-r", "--name-only", "master")
    workers = remotes / "kp-canonicalization.git"
    assert git(workers, "ls-tree", "-r", "master", "weights") == weights_before
    added = git(workers, "rev-list", "--objects", "master~1..master").splitlines()
    assert [line for line in added if " weights" in line] == []


def test_without_push_nothing_reaches_the_remotes(tmp_path, remotes):
    out = split_out(tmp_path / "one", "c" * 40, "1")

    done = publish(out, remotes)

    assert done.returncode == 0, done.stderr
    assert log(remotes, "kp-admission") == ["the company's CI file"]
    assert "c" * 40 in done.stdout
