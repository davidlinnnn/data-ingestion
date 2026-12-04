import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/check-method-versions"
PROFILE = "src/kp_canonicalization/profiles/demo@1.yaml"
FORMULA = "src/kp_canonicalization/methods/formula/"
METHODS = "src/kp_canonicalization/methods/"


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def write(repo: Path, rel: str, text: str) -> None:
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text(text)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q", "-b", "dev")
    git(tmp_path, "config", "user.email", "test@example.com")
    git(tmp_path, "config", "user.name", "test")
    write(tmp_path, PROFILE, "profile: demo@1\nreleased: true\nmethods:\n  formula@1: {}\n")
    write(
        tmp_path,
        "src/kp_canonicalization/profiles/draft@1.yaml",
        "released: false\nmethods:\n  code@1: {}\n",
    )
    write(tmp_path, FORMULA + "__init__.py", 'ID = "formula"\nVERSION = 1\n')
    write(tmp_path, FORMULA + "prompt.txt", "Transcribe.\n")
    write(
        tmp_path, "src/kp_canonicalization/methods/code/__init__.py", 'ID = "code"\nVERSION = 1\n'
    )
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "base")
    git(tmp_path, "checkout", "-q", "-b", "work")
    return tmp_path


def check(repo: Path, base: str = "dev") -> subprocess.CompletedProcess[str]:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", "change")
    return subprocess.run(
        [sys.executable, str(SCRIPT), base], cwd=repo, capture_output=True, text=True
    )


def test_changing_a_released_method_without_a_version_bump_fails(repo):
    write(repo, FORMULA + "prompt.txt", "Transcribe as LaTeX.\n")

    result = check(repo)
    assert result.returncode == 1
    assert "formula" in result.stdout


def test_changing_a_released_method_with_a_version_bump_passes(repo):
    write(repo, FORMULA + "prompt.txt", "Transcribe as LaTeX.\n")
    write(repo, FORMULA + "__init__.py", 'ID = "formula"\nVERSION = 2\n')

    assert check(repo).returncode == 0


def test_modifying_a_released_profile_fails(repo):
    write(repo, PROFILE, "profile: demo@1\nreleased: true\nmethods:\n  formula@2: {}\n")

    result = check(repo)
    assert result.returncode == 1
    assert "demo@1.yaml" in result.stdout


def test_deleting_a_released_profile_fails(repo):
    (repo / PROFILE).unlink()

    assert check(repo).returncode == 1


def test_adding_a_new_profile_passes(repo):
    write(
        repo,
        "src/kp_canonicalization/profiles/demo@2.yaml",
        "profile: demo@2\nreleased: true\nmethods:\n  formula@1: {}\n",
    )

    assert check(repo).returncode == 0


def test_methods_and_profiles_still_in_draft_may_change(repo):
    write(repo, "src/kp_canonicalization/methods/code/extra.py", "X = 1\n")
    write(
        repo,
        "src/kp_canonicalization/profiles/draft@1.yaml",
        "released: true\nmethods:\n  code@1: {}\n",
    )

    assert check(repo).returncode == 0


def test_a_patch_to_a_release_branch_may_not_touch_a_method_even_with_a_version_bump(repo):
    git(repo, "branch", "release/demo-1", "dev")
    write(repo, FORMULA + "prompt.txt", "Transcribe as LaTeX.\n")
    write(repo, FORMULA + "__init__.py", 'ID = "formula"\nVERSION = 2\n')

    assert check(repo).returncode == 0  # control: the same diff passes against dev
    result = check(repo, "release/demo-1")
    assert result.returncode == 1
    assert FORMULA + "prompt.txt: a release branch takes no method change" in result.stdout


def test_a_patch_to_a_release_branch_may_change_shared_code(repo):
    git(repo, "branch", "release/demo-1", "dev")
    write(repo, "src/kp_canonicalization/worker.py", "LOG = True\n")

    assert check(repo, "release/demo-1").returncode == 0


def test_released_lists_the_ids_of_the_profiles_released_at_a_revision(repo):
    listed = subprocess.run(
        [sys.executable, str(SCRIPT), "--released", "dev"], cwd=repo, capture_output=True, text=True
    )

    assert (listed.returncode, listed.stdout.split()) == (0, ["demo@1"])


def test_changing_the_canonical_mapping_of_a_released_profile_without_a_bump_fails(repo):
    """#81, spec §8: the mapper, its validation and the completeness rule are a method package."""
    mapping = "src/kp_canonicalization/methods/canonical_mapping/__init__.py"
    write(repo, PROFILE, "profile: demo@1\nreleased: true\nmethods:\n  canonical-mapping@1: {}\n")
    write(repo, mapping, 'ID = "canonical-mapping"\nVERSION = 1\nRULE = 1\n')
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "release with the mapper")
    git(repo, "branch", "-f", "dev")
    write(repo, mapping, 'ID = "canonical-mapping"\nVERSION = 1\nRULE = 2\n')

    result = check(repo)

    assert result.returncode == 1
    assert "canonical_mapping" in result.stdout


@pytest.mark.parametrize(
    "fed",
    ["src/kp_canonicalization/stages/finalize.py", "src/kp_canonicalization/status_rules/v1.py"],
)
def test_the_code_that_feeds_the_mapper_counts_as_the_mappers_package(repo, fed):
    """#57 M2: finalize assembles the mapper's input and gathers what the completeness rule
    judges; the status rule sets each item's status. A change to either is a mapper change."""
    mapping = "src/kp_canonicalization/methods/canonical_mapping/__init__.py"
    write(repo, PROFILE, "profile: demo@1\nreleased: true\nmethods:\n  canonical-mapping@1: {}\n")
    write(repo, mapping, 'ID = "canonical-mapping"\nVERSION = 1\n')
    write(repo, fed, "RULE = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "release with the mapper")
    git(repo, "branch", "-f", "dev")
    git(repo, "branch", "release/demo-1", "dev")
    write(repo, fed, "RULE = 2\n")

    unbumped = check(repo)
    write(repo, mapping, 'ID = "canonical-mapping"\nVERSION = 2\n')
    bumped = check(repo)
    on_release = check(repo, "release/demo-1")

    assert unbumped.returncode == 1
    assert "canonical_mapping" in unbumped.stdout
    assert bumped.returncode == 0
    assert on_release.returncode == 1
    assert f"{fed}: a release branch takes no method change" in on_release.stdout


def test_every_shipped_profile_lists_the_canonical_mapping_that_holds_the_rules():
    from kp_canonicalization.profile import PROFILES_DIR, load_profile
    from kp_canonicalization.stages import finalize

    for path in [
        *PROFILES_DIR.glob("*.yaml"),
        Path(__file__).parent / "profiles/paper-pdf-dev.yaml",
    ]:
        package = load_profile(path).methods["canonical-mapping"].package
        assert all(hasattr(package, name) for name in ("incomplete", "build", "validate"))
    assert not hasattr(finalize, "incomplete")  # no copy of the rule outside the package


def test_newest_lists_the_highest_released_version_of_each_family(repo):
    write(repo, "src/kp_canonicalization/profiles/demo@2.yaml", "released: true\nmethods: {}\n")
    write(repo, "src/kp_canonicalization/profiles/demo@10.yaml", "released: true\nmethods: {}\n")
    write(repo, "src/kp_canonicalization/profiles/other@1.yaml", "released: true\nmethods: {}\n")
    write(repo, "src/kp_canonicalization/profiles/other@2.yaml", "released: false\nmethods: {}\n")
    check(repo)

    listed = subprocess.run(
        [sys.executable, str(SCRIPT), "--newest", "HEAD"], cwd=repo, capture_output=True, text=True
    )

    assert (listed.returncode, sorted(listed.stdout.split())) == (0, ["demo@10", "other@1"])


def test_a_second_familys_finalize_counts_as_its_mappers_package(repo):
    """#344, #57 M2: a profile names the files that feed its mapper (feeds_mapper); a change to
    one of them is a change of that mapper."""
    mapper = "src/kp_canonicalization/methods/demo_mapping/__init__.py"
    fed = "src/kp_canonicalization/stages/demo_finalize.py"
    write(
        repo,
        "src/kp_canonicalization/profiles/demo-md@1.yaml",
        "profile: demo-md@1\nreleased: true\nmethods:\n  demo-mapping@1: {}\n"
        f"feeds_mapper:\n  demo-mapping: [{fed}]\n",
    )
    write(repo, mapper, 'ID = "demo-mapping"\nVERSION = 1\n')
    write(repo, fed, "RULE = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "release the second family")
    git(repo, "branch", "-f", "dev")
    git(repo, "branch", "release/demo-md-1", "dev")
    write(repo, fed, "RULE = 2\n")

    unbumped = check(repo)
    on_release = check(repo, "release/demo-md-1")
    write(repo, mapper, 'ID = "demo-mapping"\nVERSION = 2\n')
    bumped = check(repo)

    assert unbumped.returncode == 1
    assert "methods/demo_mapping/: changed without raising VERSION" in unbumped.stdout
    assert on_release.returncode == 1
    assert f"{fed}: a release branch takes no method change" in on_release.stdout
    assert bumped.returncode == 0


def test_the_markdown_mapper_package_is_held_to_its_version(repo):
    """#346: the real markdown-mapping package, listed by a released profile, needs a higher
    VERSION for any change."""
    rel = "src/kp_canonicalization/methods/markdown_mapping/__init__.py"
    real = (Path(__file__).parents[1] / rel).read_text()
    write(
        repo,
        "src/kp_canonicalization/profiles/md@1.yaml",
        "profile: md@1\nreleased: true\nmethods:\n  markdown-mapping@1: {}\n"
        "feeds_mapper:\n  markdown-mapping: []\n",
    )
    write(repo, rel, real)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "release md@1")
    git(repo, "branch", "-f", "dev")
    write(repo, rel, real + "\n# changed\n")

    unbumped = check(repo)
    write(repo, rel, real.replace("\nVERSION = 1\n", "\nVERSION = 2\n") + "\n# changed\n")
    bumped = check(repo)

    assert unbumped.returncode == 1
    assert "methods/markdown_mapping/: changed without raising VERSION" in unbumped.stdout
    assert bumped.returncode == 0


@pytest.mark.parametrize(
    "fed",
    [
        "src/kp_canonicalization/stages/markdown_finalize.py",
        "src/kp_canonicalization/status_rules/v1.py",
        "src/kp_canonicalization/methods/canonical_mapping/__init__.py",
    ],
)
def test_the_markdown_drafts_released_copy_guards_its_finalize_and_both_mappers(repo, fed):
    """#350, #57 M2: markdown@1's draft, released as is, makes a change to the Markdown finalize,
    the status rules or canonical-mapping (whose check_content and incomplete() decide the
    Markdown content) fail without a VERSION bump of the guarding package."""
    import yaml

    real = Path(__file__).parents[1]
    draft = yaml.safe_load((Path(__file__).parent / "profiles/markdown-dev.yaml").read_text())
    for paths in draft["feeds_mapper"].values():
        assert all((real / p).exists() for p in paths)  # a typo would guard nothing
    released = {"released": True, **draft}
    write(repo, "src/kp_canonicalization/profiles/markdown@1.yaml", yaml.safe_dump(released))
    for ref in draft["methods"]:
        package = ref.split("@")[0].replace("-", "_")
        write(repo, f"{METHODS}{package}/__init__.py", (real / METHODS / package / "__init__.py")
              .read_text())  # fmt: skip
    for paths in draft["feeds_mapper"].values():
        for p in paths:
            if not p.endswith("/"):
                write(repo, p, (real / p).read_text())
    write(repo, "src/kp_canonicalization/status_rules/v1.py", "RULE = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "release markdown@1")
    git(repo, "branch", "-f", "dev")
    write(repo, fed, (repo / fed).read_text() + "\n# changed\n")

    result = check(repo)

    guard = "canonical_mapping" if "canonical_mapping" in fed else "markdown_mapping"
    assert result.returncode == 1
    assert f"methods/{guard}/: changed without raising VERSION" in result.stdout
