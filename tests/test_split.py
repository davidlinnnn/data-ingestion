"""scripts/split (#540): the two release units' trees from one commit of this repo."""

import importlib.machinery
import importlib.util
import subprocess
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts/split"
UNITS = ("kp-admission", "kp-canonicalization")


def load_split():
    loader = importlib.machinery.SourceFileLoader("split", str(SCRIPT))
    spec = importlib.util.spec_from_loader("split", loader)
    assert spec
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout


def split(commit: str, out: Path, cwd: Path = REPO) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(SCRIPT), "--no-lock", commit, str(out)], cwd=cwd, capture_output=True, text=True
    )


@pytest.fixture(scope="module")
def trees(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("trees") / "out"
    done = split("HEAD", out)
    assert done.returncode == 0, done.stderr
    return out


def files(tree: Path) -> set[str]:
    return {str(p.relative_to(tree)) for p in tree.rglob("*") if p.is_file()}


def test_an_unowned_tracked_file_fails_the_split_and_is_named(tmp_path):
    repo = tmp_path / "repo"
    (repo / "release-units").mkdir(parents=True)
    (repo / "release-units/ownership.toml").write_text(
        '[units.kp-admission]\n[paths]\n"release-units/" = "here"\n"src/" = "kp-admission"\n'
    )
    (repo / "src").mkdir()
    (repo / "src/a.py").write_text("")
    (repo / "stray.txt").write_text("")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x")

    done = split("HEAD", tmp_path / "out", cwd=repo)

    assert done.returncode == 1
    assert "stray.txt" in done.stderr and "src/a.py" not in done.stderr
    assert not (tmp_path / "out").exists()


def test_every_file_tracked_here_has_an_owner():
    split_module = load_split()
    rules = tomllib.loads((REPO / "release-units/ownership.toml").read_text())["paths"]
    tracked = git(REPO, "ls-files").splitlines()
    assert [p for p in tracked if split_module.owner(p, rules) is None] == []


def test_neither_tree_holds_the_other_units_package(trees):
    admission, workers = (files(trees / unit) for unit in UNITS)
    assert admission and workers
    assert [p for p in admission if p.startswith("src/kp_canonicalization/")] == []
    assert [p for p in workers if p.startswith("src/kp_admission/")] == []
    assert {"Dockerfile", "pyproject.toml", "SOURCE.md"} <= admission & workers
    assert "tools/e2e/up.py" not in admission | workers


def test_each_tree_names_its_source_commit(trees):
    commit = git(REPO, "rev-parse", "HEAD").strip()
    for unit in UNITS:
        assert commit in (trees / unit / "SOURCE.md").read_text()


def test_each_pyproject_is_its_units(trees):
    admission, workers = (
        tomllib.loads((trees / unit / "pyproject.toml").read_text()) for unit in UNITS
    )
    assert (admission["project"]["name"], workers["project"]["name"]) == UNITS
    assert set(admission["project"]["scripts"]) == {
        "kp-admission",
        "kp-reference-projection",
        "kp-reference-projection-query",
    }
    assert set(workers["project"]["scripts"]) == {"kp-canonicalization"}
    assert "canonicalization" not in admission["dependency-groups"]
    assert "canonicalization" not in workers["dependency-groups"]
    assert any(d.startswith("docling-slim") for d in workers["project"]["dependencies"])
    assert not any("docling" in d or "torch" in d for d in admission["project"]["dependencies"])
    assert "sources" not in admission["tool"]["uv"]
    assert workers["tool"]["uv"]["sources"]["torch"] == {"index": "pytorch-cpu"}


def test_a_shared_package_at_another_version_is_a_difference():
    split_module = load_split()
    source = (
        '[[package]]\nname = "kp-canonicalization"\nversion = "0.1.0"\n'
        'source = { editable = "." }\n'
        '[[package]]\nname = "httpx"\nversion = "0.28.1"\n'
        '[[package]]\nname = "torch"\nversion = "2.9.0"\n'
    )
    same = '[[package]]\nname = "httpx"\nversion = "0.28.1"\n'
    moved = '[[package]]\nname = "httpx"\nversion = "0.28.0"\n'

    assert split_module.lock_differences(source, same) == []
    assert split_module.lock_differences(source, moved) == [
        "httpx: 0.28.1 here, 0.28.0 in the tree"
    ]
