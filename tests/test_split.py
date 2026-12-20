"""scripts/split (#540): the three product repos' trees from one commit of this repo."""

import ast
import hashlib
import importlib.machinery
import importlib.metadata
import importlib.util
import posixpath
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import NamedTuple

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts/split"
UNITS = ("kp-admission", "kp-canonicalization")
CHART = "knowledge-platform-chart"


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


def split(commit: str, out: Path, cwd: Path = REPO, *flags: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(SCRIPT), "--no-lock", *flags, commit, str(out)],
        cwd=cwd, capture_output=True, text=True,
    )  # fmt: skip


@pytest.fixture(scope="module")
def trees(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("trees") / "out"
    done = split("HEAD", out)
    assert done.returncode == 0, done.stderr
    return out


def files(tree: Path) -> set[str]:
    return {str(p.relative_to(tree)) for p in tree.rglob("*") if p.is_file()}


def small_repo(root: Path, files: dict[str, str]) -> Path:
    """A repo of its own: an ownership list and files; nothing gets as far as a pyproject."""
    files = {
        "release-units/ownership.toml": (
            f'trees = ["kp-admission", "{CHART}"]\n[units.kp-admission]\n[paths]\n'
            '"release-units/" = "here"\n"src/" = "kp-admission"\n'
            f'"release-units/{CHART}/" = "{CHART}"\n'
        ),
        **files,
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x")
    return root


def test_an_unowned_tracked_file_fails_the_split_and_is_named(tmp_path):
    repo = small_repo(tmp_path / "repo", {"src/a.py": "", "stray.txt": ""})

    done = split("HEAD", tmp_path / "out", cwd=repo)

    assert done.returncode == 1
    assert "stray.txt" in done.stderr and "src/a.py" not in done.stderr
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("spelled", [None, "./.gitlab-ci.yml"])
def test_a_tree_with_a_file_at_the_company_ci_path_fails_the_split(tmp_path, spelled):
    """The company adds its CI file at that path; a tree holding one would collide with it."""
    ci_file = f"release-units/{CHART}/.gitlab-ci.yml"
    repo = small_repo(tmp_path / "repo", {"src/a.py": "", ci_file: ""})

    done = split("HEAD", tmp_path / "out", repo, *(["--ci-file", spelled] if spelled else []))

    assert done.returncode == 1
    assert f"{CHART}/.gitlab-ci.yml" in done.stderr
    assert not (tmp_path / "out").exists()


def test_weights_go_in_whole_or_as_chunks_no_larger_than_the_limit(tmp_path):
    split_module = load_split()
    limit = split_module.CHUNK
    big, small = bytes(range(256)) * (limit // 256) + b"tail", b"small"
    source = tmp_path / "models"
    for rel, data in (("a/big.bin", big), ("b/small.onnx", small)):
        (source / rel).parent.mkdir(parents=True, exist_ok=True)
        (source / rel).write_bytes(data)
    (source / "unlisted.bin").write_bytes(b"left out")
    manifest = {
        "one": {"files": {"a/big.bin": hashlib.sha256(big).hexdigest()}},
        "two": {"files": {"b/small.onnx": hashlib.sha256(small).hexdigest()}},
    }
    out = tmp_path / "weights"

    assert split_module.write_weights(manifest, source, out) == []

    written = sorted(str(p.relative_to(out)) for p in out.rglob("*") if p.is_file())
    assert written == ["a/big.bin.part00", "a/big.bin.part01", "b/small.onnx"]
    assert max(p.stat().st_size for p in out.rglob("*") if p.is_file()) <= limit
    joined = b"".join(p.read_bytes() for p in sorted(out.glob("a/big.bin.part*")))
    assert joined == big


def test_a_weight_file_that_differs_from_the_manifest_is_named(tmp_path):
    split_module = load_split()
    (tmp_path / "models").mkdir()
    (tmp_path / "models/x.onnx").write_bytes(b"changed")
    manifest = {"c": {"files": {"x.onnx": "0" * 64, "y.onnx": "0" * 64}}}

    found = split_module.write_weights(manifest, tmp_path / "models", tmp_path / "out")

    assert found == ["c: x.onnx sha256 mismatch", "c: y.onnx missing"]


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


def test_each_tree_gets_its_readme_at_the_root(trees):
    """The entry point of a person or an agent who has only the product repos (#559)."""
    for tree in (*UNITS, CHART):
        readme = trees / tree / "README.md"
        assert readme.read_text() == (REPO / f"release-units/{tree}/README.md").read_text()


def test_each_tree_gets_what_a_coding_agent_reads(trees):
    """An agent that has only one product repo (#655): its own AGENTS.md, a CLAUDE.md that imports
    it, and verbatim copies of the coding standards, the glossary and the ADRs."""
    adrs = git(REPO, "ls-files", "docs/adr").split()
    assert adrs
    for tree in (*UNITS, CHART):
        own = (REPO / f"release-units/{tree}/AGENTS.md").read_text()
        assert (trees / tree / "AGENTS.md").read_text() == own
        assert (trees / tree / "CLAUDE.md").read_text() == "@AGENTS.md\n"
        assert {p for p in files(trees / tree) if p.startswith("docs/adr/")} == set(adrs)
        for path in ["CODING_STANDARDS.md", "CONTEXT.md", *adrs]:
            assert (trees / tree / path).read_bytes() == (REPO / path).read_bytes(), path


def test_each_unit_tree_gets_its_env_example_at_the_root(trees):
    """For one process started by hand, without the chart (#568)."""
    for unit in UNITS:
        example = (REPO / f"release-units/{unit}/.env.example").read_text()
        assert (trees / unit / ".env.example").read_text() == example


def test_the_storage_probe_goes_with_the_object_store_it_imports(trees):
    """Deployment document § 2 step 1 and § 3 run it at the company (#559)."""
    probe = "docs/validation/184/storage_probe.py"
    assert probe in files(trees / "kp-canonicalization")
    assert probe not in files(trees / "kp-admission")


def test_the_temporal_checks_go_with_the_worker_package_and_their_tests(trees):
    """Run on site against the company's Temporal (#569); they import kp_canonicalization."""
    shipped = {
        "tools/temporal_checks/priority.py",
        "tools/temporal_checks/routing.py",
        "tests/test_temporal_checks.py",
    }
    assert shipped <= files(trees / "kp-canonicalization")
    assert not shipped & files(trees / "kp-admission")


def is_module(roots: list[Path], dotted: str) -> bool:
    path = dotted.replace(".", "/")
    return any((r / f"{path}.py").is_file() or (r / path).is_dir() for r in roots)


def module_imports(source: str) -> set[str]:
    """What a module imports when it is imported: the import statements of its body, not those
    inside a function or an `if`; `from a import b` is a.b when b is a module here."""
    roots = [REPO, REPO / "src"]
    found = set()
    for node in ast.parse(source).body:
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found |= {
                f"{node.module}.{a.name}" if is_module(roots, f"{node.module}.{a.name}")
                else node.module
                for a in node.names
            }  # fmt: skip
    return found


def distribution(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def installed(project: dict, lock: dict) -> set[str]:
    """The distributions a tree's environment holds: its dependencies and dev group, extras
    included, and what they need in turn, as this repo's uv.lock resolves them."""
    packages: dict[str, list[dict]] = {}
    for package in lock["package"]:
        packages.setdefault(distribution(package["name"]), []).append(package)
    wanted = [
        (distribution(m[1]), [e.strip() for e in (m[2] or "").split(",") if e.strip()])
        for r in project["project"]["dependencies"] + project["dependency-groups"]["dev"]
        if (m := re.match(r"\s*([\w.-]+)\s*(?:\[([^\]]*)\])?", r))
    ]
    seen: set[str] = set()
    while wanted:
        name, extras = wanted.pop()
        seen.add(name)
        for package in packages.get(name, []):
            needs = package.get("dependencies", []) + [
                d for e in extras for d in package.get("optional-dependencies", {}).get(e, [])
            ]
            wanted += [(distribution(d["name"]), d.get("extra", [])) for d in needs
                       if distribution(d["name"]) not in seen]  # fmt: skip
    return seen


def foreign_imports(tree: Path, lock: dict) -> list[str]:
    """Each module-level import of the tree's tools/, tests/ and examples/ that the tree lacks: a
    module of this repo not in the tree, or a package its environment does not hold (`installed`).
    Known limits: an import under a module-level `if` or `try`, or a relative one, is not read; a
    dependency behind a platform marker counts as held; a namespace package (`google.x`) is matched
    by its top-level name. Run with every unit's packages installed (uv sync's default groups):
    an import name is mapped to its distribution through the running environment."""
    held = installed(tomllib.loads((tree / "pyproject.toml").read_text()), lock)
    provides = importlib.metadata.packages_distributions()
    roots, here = [tree, tree / "src"], [REPO, REPO / "src"]
    found = []
    modules = (p for top in ("tools", "tests", "examples") for p in tree.glob(f"{top}/**/*.py"))
    for path in sorted(modules):
        for name in sorted(module_imports(path.read_text())):
            top = name.split(".")[0]
            if top in sys.stdlib_module_names:
                continue
            if is_module(here, top):
                if not is_module(roots, name):
                    found.append(f"{path.relative_to(tree)}: {name}, not in the tree")
            elif not {distribution(d) for d in provides.get(top, [top])} & held:
                found.append(f"{path.relative_to(tree)}: {name}, not in the environment")
    return found


def test_each_unit_trees_scripts_and_tests_import_only_what_the_tree_holds(trees):
    """#672: in the source repo everything is at hand, so a file split from what it imports
    (#638's driver and its test) passes CI here and fails in its tree."""
    lock = tomllib.loads((REPO / "uv.lock").read_text())
    admission = installed(tomllib.loads((trees / UNITS[0] / "pyproject.toml").read_text()), lock)
    assert "psycopg-pool" in admission and "pillow" not in admission  # an extra; the workers' only
    assert {u: foreign_imports(trees / u, lock) for u in UNITS} == {u: [] for u in UNITS}


def test_a_package_outside_a_trees_environment_is_named(tmp_path):
    """Pillow comes only with the workers' parsing libraries; psycopg-pool with an extra."""
    lock = tomllib.loads((REPO / "uv.lock").read_text())
    tree = tmp_path / "tree"
    (tree / "tests").mkdir(parents=True)
    (tree / "pyproject.toml").write_text(
        '[project]\ndependencies = ["psycopg[binary,pool]==3.3.6"]\n'
        '[dependency-groups]\ndev = ["pytest"]\n'
    )
    (tree / "tests/test_x.py").write_text(
        "import psycopg_pool\nfrom PIL import Image\nfrom tools.e2e import up\n"
        "def f():\n    import yaml\n"
    )

    assert foreign_imports(tree, lock) == [
        "tests/test_x.py: PIL, not in the environment",
        "tests/test_x.py: tools.e2e.up, not in the tree",
    ]


def test_each_tree_names_its_source_commit(trees):
    commit = git(REPO, "rev-parse", "HEAD").strip()
    for unit in (*UNITS, CHART):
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
    # admission's own packages stay out of the workers' image (CODING_STANDARDS § Deployment)
    assert not any(
        d.split("[")[0] in {"fastapi", "uvicorn", "psycopg"}
        for d in workers["project"]["dependencies"]
    )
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


def test_a_component_left_out_is_not_written_and_an_unknown_one_is_named(tmp_path):
    """Once the company may download a group, its files leave the product repo (#540)."""
    split_module = load_split()
    (tmp_path / "models").mkdir()
    (tmp_path / "models/ocr.onnx").write_bytes(b"ocr")
    manifest = {
        "layout": {"files": {"layout.bin": "0" * 64}},
        "ocr": {"files": {"ocr.onnx": hashlib.sha256(b"ocr").hexdigest()}},
    }
    out = tmp_path / "out"

    assert split_module.write_weights(manifest, tmp_path / "models", out, ["layout"]) == []
    assert [str(p.relative_to(out)) for p in out.rglob("*") if p.is_file()] == ["ocr.onnx"]
    found = split_module.write_weights(manifest, tmp_path / "models", tmp_path / "x", ["lay"])
    assert found == ["lay: no such component"]


TOP_LEVEL = {p.split("/")[0] for p in git(REPO, "ls-files").splitlines() if "/" in p}
NAMED = {"kp-admission": "kp-admission", "kp-canonicalization": "kp-canonicalization",
         CHART: CHART, "chart repo": CHART}  # fmt: skip
NOWHERE = "不在任何一個 repo"
LINK = re.compile(r"\]\(([^)\s]+)\)")
CODE = re.compile(r"`([^`]+)`")
MODULE = re.compile(r"\bpython[\d.]*\s+-m\s+([\w.]+)")


class Block(NamedTuple):
    line: int  # the first
    text: str
    code: bool
    context: str  # where it says the paths are: itself, and for a fenced block the one before


def blocks(text: str) -> list[Block]:
    """The paragraphs, list items, table rows and fenced blocks of a Markdown text."""
    found: list[Block] = []
    lines: list[str] = []
    start, fence = 0, False

    def close(code: bool) -> None:
        if lines:
            body = "\n".join(lines)
            before = found[-1].text if code and found else ""
            found.append(Block(start, body, code, before + "\n" + body))
            lines.clear()

    for number, line in enumerate(text.splitlines(), 1):
        if line.startswith("```"):
            close(fence)
            fence, start = not fence, number + 1
        elif fence:
            lines.append(line)
        elif not line.strip() or line.startswith("|") or re.match(r"\s*(- |\d+\. )", line):
            close(False)
            if line.strip():
                start = number
                lines.append(line)
        else:
            start = start if lines else number
            lines.append(line)
    close(fence)
    return found


def written_links(block: Block, base: str = "") -> set[str]:
    """Relative link targets, from `base`, the document's directory."""
    return {
        posixpath.normpath(posixpath.join(base, link.split("#")[0]))
        for link in LINK.findall(block.text)
        if "://" not in link and link[0] != "#"
    }


def written_paths(block: Block) -> set[str]:
    """Repo paths: a token with a "/" whose first segment is a top-level directory here, without a
    placeholder or a glob, or a `python -m` module whose first segment is (as its .py file); in
    code, every token."""
    text = block.text
    spans = [text] if block.code else CODE.findall(text)
    words = [w for s in spans for w in s.split()]
    modules = {
        m.replace(".", "/") + ".py"
        for s in spans
        for m in MODULE.findall(s)
        if m.split(".")[0] in TOP_LEVEL
    }
    paths = {
        w.strip("\"'(),.;:，。、；：").rstrip("/")
        for w in words
        if "/" in w and w.split("/")[0] in TOP_LEVEL and not set(w) & set("<>*{}$")
    }
    return paths | modules


def paths_not_found(text: str, tree: str, trees: Path, doc: str = "README.md") -> list[str]:
    """Each path a document of a tree writes that is not in its tree, unless its block names the
    tree that holds it or says it is in none. A link is followed where it is written, so nothing
    excuses one that is dead in its tree or leaves it. Known limit: a tree's name counts wherever
    the block has it, as an image or a command too."""
    missing = []
    for block in blocks(text):
        links = written_links(block, posixpath.dirname(doc))
        for path in sorted(written_paths(block) | links):
            inside = path != ".." and not path.startswith("../")
            if inside and (trees / tree / path).exists():
                continue
            if path not in links:
                if NOWHERE in block.context:
                    continue
                elsewhere = {NAMED[n] for n in NAMED if n in block.context} - {tree}
                if any((trees / other / path).exists() for other in elsewhere):
                    continue
            missing.append(f"{tree}/{doc}:{block.line}: {path}")
    return missing


def test_a_readme_path_in_no_tree_and_named_nowhere_is_found(tmp_path):
    for tree, rel in (("a", "src/x.py"), ("b", "docs/y.md")):
        (tmp_path / tree / rel).parent.mkdir(parents=True)
        (tmp_path / tree / rel).write_text("")
    readme = (
        "Run `src/x.py` here.\n\n"
        "| `docs/y.md` | in `kp-canonicalization` |\n"
        "| `docs/z.md` | in `kp-canonicalization` |\n\n"
        "- `src/gone.py` is 不在任何一個 repo\n"
        "- [link](docs/y.md) and `deploy/values.yaml`\n\n"
        "```sh\npython src/x.py && python tools/q.py\n```\n\n"
        "Then `.venv/bin/python -m src.x`, `python -m tools.gone` and `python -m pytest`.\n"
    )
    trees = tmp_path
    (trees / "kp-canonicalization").symlink_to(trees / "b")

    assert paths_not_found(readme, "a", trees) == [
        "a/README.md:4: docs/z.md",
        "a/README.md:7: deploy/values.yaml",
        "a/README.md:7: docs/y.md",
        "a/README.md:10: tools/q.py",
        "a/README.md:13: tools/gone.py",
    ]


def test_a_documents_links_resolve_from_its_own_directory(tmp_path):
    """A document below the root (the chart's deployment document, #573): its links are relative to
    its directory, a link out of the tree is not in it, and a written path is from the root."""
    for rel in ("a/deploy/v.yaml", "a/docs/ops/x.md", "b/y.md"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("")
    text = (
        "[values](../../deploy/v.yaml), [next](x.md) and `deploy/v.yaml`\n\n"
        "[gone](../../deploy/gone.yaml)\n\n"
        "[out of the tree](../../../b/y.md)\n\n"
        "`docs/ops/v.yaml` is from the root\n\n"
        "[dead here](../../y.md) in `kp-canonicalization`, 不在任何一個 repo; [up](../../..)\n"
    )
    (tmp_path / "kp-canonicalization").symlink_to(tmp_path / "b")

    assert paths_not_found(text, "a", tmp_path, "docs/ops/d.md") == [
        "a/docs/ops/d.md:3: deploy/gone.yaml",
        "a/docs/ops/d.md:5: ../b/y.md",
        "a/docs/ops/d.md:7: docs/ops/v.yaml",
        "a/docs/ops/d.md:9: ..",
        "a/docs/ops/d.md:9: y.md",
    ]


DEPLOYMENT = "docs/operations/knowledge-platform-deployment.md"


@pytest.mark.parametrize(
    "tree, doc, least",
    [
        *((tree, "README.md", 10) for tree in (*UNITS, CHART)),  # the chart README writes 10
        (CHART, DEPLOYMENT, 10),
        *((tree, "AGENTS.md", 5) for tree in (*UNITS, CHART)),  # kp-canonicalization's writes 6
    ],
)
def test_every_path_a_trees_entry_document_writes_is_in_its_tree_or_named_elsewhere(
    trees, tree, doc, least
):
    """A person at the company has only the product repos (#569): each tree's README, and the
    deployment document the chart's README sends the deployer to (#573); an agent there, each
    tree's AGENTS.md (#655). Not checked: a path in
    prose outside backticks, a root-level file written without a "/" (`pyproject.toml`), a
    reference-style link, an anchor (`#...`), an absolute URL, and a module of an installed
    package (`python -m pytest`, `python -m kp_canonicalization`)."""
    text = (trees / tree / doc).read_text()
    base = posixpath.dirname(doc)
    written = sum(len(written_paths(b) | written_links(b, base)) for b in blocks(text))
    assert written >= least
    assert paths_not_found(text, tree, trees, doc) == []
