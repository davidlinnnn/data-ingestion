"""scripts/publish (#540, #628): split trees onto their product repos, here three bare repos.

The source repo is a temporary clone with its own bare remote; the script runs from inside it.
"""

import os
import shutil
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
    if version == "1":
        (root / "kp-admission/gone.txt").write_text("only in the first\n")
    weights = root / "kp-canonicalization/weights/m"
    weights.mkdir(parents=True)
    (weights / "big.bin.part00").write_bytes(b"\1" * 4096)
    (weights / "big.bin.part01").write_bytes(b"\2" * 100)
    return root


def source_repo(remotes: Path) -> Path:
    return remotes.parent / "source"


def source_commit(remotes: Path, push: bool = True) -> str:
    """A new commit in the source repo, on its remote's main unless push is False."""
    source = source_repo(remotes)
    git(source, "commit", "-q", "--allow-empty", "-m", "work")
    if push:
        git(source, "push", "-q", "origin", "HEAD:main")
    return git(source, "rev-parse", "HEAD").strip()


def run(out: Path, remotes: Path, *args: str) -> subprocess.CompletedProcess:
    """Runs the script from inside the temporary source repo, never this one."""
    identity = {f"GIT_{who}_{what}": value for who in ("AUTHOR", "COMMITTER")
                for what, value in (("NAME", "t"), ("EMAIL", "t@example.com"))}  # fmt: skip
    return subprocess.run(
        [str(SCRIPT), str(out), f"{remotes}/", *args],
        capture_output=True, text=True, env=os.environ | identity, cwd=source_repo(remotes),
    )  # fmt: skip


@pytest.fixture
def remotes(tmp_path) -> Path:
    """Three empty bare repos, kp-admission's holding the company's CI file already; beside
    them the source repo's bare remote, and the source repo cloned from it."""
    root = tmp_path / "remotes"
    for tree in TREES:
        git(tmp_path, "init", "-q", "--bare", str(root / f"{tree}.git"))
    seed = tmp_path / "seed"
    git(tmp_path, "clone", "-q", str(root / "kp-admission.git"), str(seed))
    (seed / ".gitlab-ci.yml").write_text(CI)
    git(seed, "add", "-A")
    git(seed, "commit", "-qm", "the company's CI file")
    git(seed, "push", "-q", "origin", "HEAD:master")
    git(tmp_path, "init", "-q", "--bare", str(tmp_path / "data-ingestion.git"))
    git(tmp_path, "clone", "-q", str(tmp_path / "data-ingestion.git"), str(tmp_path / "source"))
    return root


def publish(out: Path, remotes: Path, version: str, *flags: str) -> None:
    """Prepares, then pushes what was prepared, as the runbook does."""
    done = run(out, remotes, *flags, version)
    assert done.returncode == 0, done.stderr
    done = run(out, remotes, "--push")
    assert done.returncode == 0, done.stderr


def log(remotes: Path, tree: str) -> list[str]:
    return git(remotes / f"{tree}.git", "log", "--format=%s", "master").splitlines()


def test_two_publishes_add_one_commit_each_keep_the_ci_file_and_no_new_weights(tmp_path, remotes):
    first, second = source_commit(remotes), source_commit(remotes)
    one = split_out(tmp_path / "one", first, "1")
    two = split_out(tmp_path / "two", second, "2")

    publish(one, remotes, "v0.1.0")
    counts = {tree: len(log(remotes, tree)) for tree in TREES}
    weights_before = git(remotes / "kp-canonicalization.git", "ls-tree", "-r", "master", "weights")
    publish(two, remotes, "v0.2.0")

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


def test_preparing_makes_a_commit_and_an_annotated_tag_on_it_and_pushes_nothing(tmp_path, remotes):
    source = source_commit(remotes)
    out = split_out(tmp_path / "one", source, "1")
    before = all_refs(remotes)

    done = run(out, remotes, "v0.8.0")

    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    for tree in TREES:
        clone = out / ".publish" / tree
        assert git(clone, "cat-file", "-t", "v0.8.0").strip() == "tag"
        assert git(clone, "rev-parse", "v0.8.0^{commit}") == git(clone, "rev-parse", "HEAD")
        assert source in git(clone, "tag", "-l", "--format=%(contents)", "v0.8.0")
        shown = lines[lines.index(f"== {tree} from data-ingestion {source}") + 1]
        assert "tag: v0.8.0" in shown, done.stdout  # beside its commit
    fourth = [line for line in lines if "data-ingestion.git" in line]
    assert len(fourth) == 1 and "v0.8.0" in fourth[0] and source in fourth[0], done.stdout
    assert "master, dev and the tag v0.8.0" in done.stdout, done.stdout
    assert all_refs(remotes) == before


@pytest.mark.parametrize("version", [None, "0.8.0", "v0.8", "v0.8.0-rc1", "release-8", "v0.8.0\n"])
def test_a_missing_or_malformed_version_is_refused_and_nothing_is_prepared(
    tmp_path, remotes, version
):
    out = split_out(tmp_path / "one", source_commit(remotes), "1")

    done = run(out, remotes, *([version] if version else []))

    assert done.returncode == 2
    assert not (out / ".publish").exists()


def test_naming_some_of_the_trees_is_refused_and_nothing_is_prepared(tmp_path, remotes):
    out = split_out(tmp_path / "one", source_commit(remotes), "1")

    for some in (["v0.8.0", "kp-admission"], ["kp-admission", "kp-canonicalization"]):
        done = run(out, remotes, *some)
        assert done.returncode == 2, done.stdout
        assert not (out / ".publish").exists()


def test_a_tag_the_product_repo_already_has_is_refused_when_preparing(tmp_path, remotes):
    git(remotes / "kp-admission.git", "tag", "-a", "v0.1.0", "-m", "earlier", "master")

    done = run(split_out(tmp_path / "one", source_commit(remotes), "1"), remotes, "v0.1.0")

    assert done.returncode == 1 and "v0.1.0" in done.stderr and "kp-admission" in done.stderr


def test_push_sends_the_prepared_commits_and_nothing_once_a_remote_moved(tmp_path, remotes):
    """What the user saw is what is pushed; a product repo that moved since sends nothing."""
    out = split_out(tmp_path / "one", source_commit(remotes), "1")
    assert run(out, remotes, "v0.1.0").returncode == 0
    prepared = git(out / ".publish/kp-admission", "rev-parse", "HEAD").strip()
    moved = tmp_path / "moved"
    git(tmp_path, "clone", "-q", str(remotes / "knowledge-platform-chart.git"), str(moved))
    git(moved, "commit", "-q", "--allow-empty", "-m", "someone else")
    git(moved, "push", "-q", "origin", "HEAD:master")

    refused = run(out, remotes, "--push")

    assert refused.returncode == 1 and "knowledge-platform-chart" in refused.stderr
    assert log(remotes, "kp-admission") == ["the company's CI file"]
    git(remotes / "knowledge-platform-chart.git", "update-ref", "-d", "refs/heads/master")
    assert run(out, remotes, "--push").returncode == 0
    assert git(remotes / "kp-admission.git", "rev-parse", "master").strip() == prepared


def test_the_ci_file_is_kept_however_its_path_is_spelled(tmp_path, remotes):
    out = split_out(tmp_path / "one", source_commit(remotes), "1")
    publish(out, remotes, "v0.1.0", "--ci-file=./.gitlab-ci.yml")

    assert git(remotes / "kp-admission.git", "show", "master:.gitlab-ci.yml") == CI
    assert run(out, remotes, "--ci-file=../x.yml", "v0.2.0").returncode == 2


def test_a_product_repo_with_branches_but_no_master_is_refused(tmp_path, remotes):
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(remotes / "kp-canonicalization.git"), str(other))
    git(other, "commit", "-q", "--allow-empty", "-m", "on main")
    git(other, "push", "-q", "origin", "HEAD:main")

    done = run(split_out(tmp_path / "one", source_commit(remotes), "1"), remotes, "v0.1.0")

    assert done.returncode == 1 and "no master" in done.stderr


def refs(repo: Path) -> str:
    return git(repo, "for-each-ref", "--format=%(refname) %(objectname)")


def all_refs(remotes: Path) -> dict[str, str]:
    repos = [remotes / f"{tree}.git" for tree in TREES] + [remotes.parent / "data-ingestion.git"]
    return {repo.name: refs(repo) for repo in repos}


def assert_published(out: Path, remotes: Path, version: str, source: str) -> None:
    """Each product repo's master, dev and tag are the prepared ones; the source repo has the
    same tag on the source commit."""
    for tree in TREES:
        clone, remote = out / ".publish" / tree, remotes / f"{tree}.git"
        prepared = git(clone, "rev-parse", "HEAD").strip()
        assert (
            git(remote, "rev-parse", "master", "dev", f"{version}^{{commit}}").split()
            == [prepared] * 3
        ), tree
        assert git(remote, "rev-parse", version) == git(clone, "rev-parse", version), tree
    origin = remotes.parent / "data-ingestion.git"
    assert git(origin, "cat-file", "-t", version).strip() == "tag"
    assert git(origin, "rev-parse", f"{version}^{{commit}}").strip() == source
    message = git(origin, "tag", "-l", "--format=%(contents)", version)
    for tree in TREES:
        assert git(out / ".publish" / tree, "rev-parse", "HEAD").strip() in message, tree


def test_push_puts_master_dev_and_the_tag_on_the_prepared_commit_and_tags_the_source(
    tmp_path, remotes
):
    first, second = source_commit(remotes), source_commit(remotes)
    one = split_out(tmp_path / "one", first, "1")
    two = split_out(tmp_path / "two", second, "2")

    publish(one, remotes, "v0.7.0")
    assert_published(one, remotes, "v0.7.0", first)
    publish(two, remotes, "v0.8.0")

    assert_published(two, remotes, "v0.8.0", second)
    for tree in TREES:  # dev went forward; the earlier tag stays where it was
        clone, remote = one / ".publish" / tree, remotes / f"{tree}.git"
        assert git(remote, "rev-parse", "v0.7.0") == git(clone, "rev-parse", "v0.7.0")


def _master_moved(tmp_path, remotes, version, source):
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", "-b", "master", str(remotes / "kp-admission.git"), str(other))
    git(other, "commit", "-q", "--allow-empty", "-m", "someone else")
    git(other, "push", "-q", "origin", "HEAD:master")


def _product_tag_elsewhere(tmp_path, remotes, version, source):
    git(remotes / "kp-admission.git", "tag", "-a", version, "-m", "someone else", "master")


def _dev_not_fast_forward(tmp_path, remotes, version, source):
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", "-b", "master", str(remotes / "kp-admission.git"), str(other))
    git(other, "commit", "-q", "--allow-empty", "-m", "only on dev")
    git(other, "push", "-q", "origin", "HEAD:dev")


def _source_tag_elsewhere(tmp_path, remotes, version, source):
    git(source_repo(remotes), "tag", "-a", version, "-m", "someone else", f"{source}~1")
    git(source_repo(remotes), "push", "-q", "origin", f"refs/tags/{version}")
    git(source_repo(remotes), "tag", "-d", version)


def _local_tag_elsewhere(tmp_path, remotes, version, source):
    git(source_repo(remotes), "tag", "-a", version, "-m", "someone else", f"{source}~1")


def _source_tag_lightweight(tmp_path, remotes, version, source):
    git(source_repo(remotes), "tag", version, source)
    git(source_repo(remotes), "push", "-q", "origin", f"refs/tags/{version}")
    git(source_repo(remotes), "tag", "-d", version)


def _local_tag_lightweight(tmp_path, remotes, version, source):
    git(source_repo(remotes), "tag", version, source)


def _source_tag_lightweight_off_branch(tmp_path, remotes, version, source):
    """On a commit the checkout lacks, so that its fetch does not bring the tag along."""
    other = tmp_path / "elsewhere"
    git(tmp_path, "clone", "-q", str(tmp_path / "data-ingestion.git"), str(other))
    git(other, "commit", "-q", "--allow-empty", "-m", "on no branch")
    git(other, "tag", version)
    git(other, "push", "-q", "origin", f"refs/tags/{version}")


SOURCE_SIDE = [
    (_source_tag_lightweight_off_branch, "data-ingestion", "on origin is not annotated"),
    (_source_tag_elsewhere, "data-ingestion", "tag v0.8.0"),
    (_local_tag_elsewhere, "data-ingestion", "local tag v0.8.0"),
    (_source_tag_lightweight, "data-ingestion", "not annotated"),
    (_local_tag_lightweight, "data-ingestion", "local tag v0.8.0 is not annotated"),
]


@pytest.mark.parametrize(
    ("change", "repo", "item"),
    [
        (_master_moved, "kp-admission", "master"),
        (_product_tag_elsewhere, "kp-admission", "tag v0.8.0"),
        (_dev_not_fast_forward, "kp-admission", "dev"),
        *SOURCE_SIDE,
    ],
)
def test_one_failed_check_pushes_nothing_anywhere_and_names_the_repo_and_the_item(
    tmp_path, remotes, change, repo, item
):
    source_commit(remotes)
    source = source_commit(remotes)
    out = split_out(tmp_path / "one", source, "1")
    assert run(out, remotes, "v0.8.0").returncode == 0
    change(tmp_path, remotes, "v0.8.0", source)
    before = all_refs(remotes)

    refused = run(out, remotes, "--push")

    assert refused.returncode == 1
    line = next(line for line in refused.stderr.splitlines() if repo in line)
    assert item in line, refused.stderr
    assert all_refs(remotes) == before


@pytest.mark.parametrize(("change", "repo", "item"), SOURCE_SIDE)
def test_the_source_repo_checks_refuse_preparing_too(tmp_path, remotes, change, repo, item):
    """Found before the rehearsal, not after it."""
    source_commit(remotes)
    source = source_commit(remotes)
    out = split_out(tmp_path / "one", source, "1")
    change(tmp_path, remotes, "v0.8.0", source)

    refused = run(out, remotes, "v0.8.0")

    assert refused.returncode == 1
    line = next(line for line in refused.stderr.splitlines() if repo in line)
    assert item in line, refused.stderr
    assert not (out / ".publish").exists()


def test_a_source_commit_on_no_branch_of_the_source_remote_is_refused(tmp_path, remotes):
    """Pushing the tag would publish a commit nobody pushed yet: refused when preparing, and
    again at --push if the branch went away since."""
    source_commit(remotes)
    source = source_commit(remotes, push=False)
    out = split_out(tmp_path / "one", source, "1")
    before = all_refs(remotes)

    refused = run(out, remotes, "v0.8.0")

    assert refused.returncode == 1 and source in refused.stderr, refused.stderr
    assert "no branch" in refused.stderr and "data-ingestion" in refused.stderr
    assert "or this checkout lacks" in refused.stderr
    assert "nothing prepared" in refused.stderr and "left as it was" not in refused.stderr
    assert not (out / ".publish").exists()
    git(source_repo(remotes), "push", "-q", "origin", "HEAD:feature")
    assert run(out, remotes, "v0.8.0").returncode == 0
    git(source_repo(remotes), "push", "-q", "origin", "--delete", "feature")
    refused = run(out, remotes, "--push")
    assert refused.returncode == 1 and "no branch" in refused.stderr, refused.stderr
    assert all_refs(remotes) == before
    git(source_repo(remotes), "push", "-q", "origin", "HEAD:feature")
    assert run(out, remotes, "--push").returncode == 0
    assert_published(out, remotes, "v0.8.0", source)


REFUSE_TAGS = '#!/bin/sh\ncase "$1" in refs/tags/*) echo "no tags here" >&2; exit 1;; esac\n'


def test_a_product_repo_gets_master_dev_and_the_tag_together_and_a_rerun_completes_the_rest(
    tmp_path, remotes
):
    source = source_commit(remotes)
    out = split_out(tmp_path / "one", source, "1")
    assert run(out, remotes, "v0.8.0").returncode == 0
    hook = remotes / "kp-canonicalization.git/hooks/update"  # the last of the three to be pushed
    hook.write_text(REFUSE_TAGS)
    hook.chmod(0o755)

    failed = run(out, remotes, "--push")

    assert failed.returncode == 1 and "kp-canonicalization" in failed.stderr, failed.stderr
    assert refs(remotes / "kp-canonicalization.git") == ""  # neither master nor dev arrived
    assert refs(remotes.parent / "data-ingestion.git").count("refs/tags/") == 0
    pushed = {t: refs(remotes / f"{t}.git") for t in ("knowledge-platform-chart", "kp-admission")}
    assert all("refs/tags/v0.8.0" in r for r in pushed.values())

    hook.unlink()
    for tree in pushed:  # a repo already in place must not be pushed to again
        done_hook = remotes / f"{tree}.git/hooks/update"
        done_hook.write_text("#!/bin/sh\necho refused >&2\nexit 1\n")
        done_hook.chmod(0o755)
    rerun = run(out, remotes, "--push")

    assert rerun.returncode == 0, rerun.stderr
    assert "already in place: knowledge-platform-chart, kp-admission" in rerun.stdout, rerun.stdout
    assert {t: refs(remotes / f"{t}.git") for t in pushed} == pushed
    assert_published(out, remotes, "v0.8.0", source)
    done = all_refs(remotes)
    assert run(out, remotes, "--push").returncode == 0 and all_refs(remotes) == done


@pytest.mark.parametrize("named", ["another commit", "no commit"])
def test_trees_that_name_different_source_commits_or_none_are_refused(tmp_path, remotes, named):
    out = split_out(tmp_path / "one", source_commit(remotes), "1")
    if named == "another commit":
        (out / "kp-admission/SOURCE.md").write_text(
            f"- Source: commit `{source_commit(remotes)}`.\n"
        )
    else:  # every tree, so that no tree names a commit the others lack
        for tree in TREES:
            (out / tree / "SOURCE.md").write_text("- Source: unknown.\n")

    done = run(out, remotes, "v0.8.0")

    assert done.returncode == 1 and "one source commit" in done.stderr
    assert not (out / ".publish").exists()


def test_a_rerun_after_the_source_tag_was_refused_pushes_the_tag_it_made(tmp_path, remotes):
    source = source_commit(remotes)
    out = split_out(tmp_path / "one", source, "1")
    assert run(out, remotes, "v0.8.0").returncode == 0
    hook = remotes.parent / "data-ingestion.git/hooks/update"
    hook.write_text(REFUSE_TAGS)
    hook.chmod(0o755)

    failed = run(out, remotes, "--push")

    assert failed.returncode == 1 and "data-ingestion" in failed.stderr, failed.stderr
    assert "refs/tags/" not in refs(remotes.parent / "data-ingestion.git")
    hook.unlink()
    rerun = run(out, remotes, "--push")
    assert rerun.returncode == 0, rerun.stderr
    assert_published(out, remotes, "v0.8.0", source)


@pytest.mark.parametrize(
    ("missing", "extra"), [("knowledge-platform-chart", None), (None, "kp-other")]
)
def test_an_out_that_does_not_hold_exactly_the_three_trees_is_refused(
    tmp_path, remotes, missing, extra
):
    out = split_out(tmp_path / "one", source_commit(remotes), "1")
    if missing:
        shutil.rmtree(out / missing)
    if extra:
        (out / extra).mkdir()

    done = run(out, remotes, "v0.8.0")

    assert done.returncode == 1 and "exactly the trees" in done.stderr, done.stderr
    assert (missing or extra) in done.stderr.splitlines()[0]
    assert not (out / ".publish").exists()


def test_push_writes_every_prepared_tree_and_refuses_when_one_is_not_prepared(tmp_path, remotes):
    source = source_commit(remotes)
    out = split_out(tmp_path / "one", source, "1")
    assert run(out, remotes, "v0.8.0").returncode == 0
    (out / ".publish/kp-admission.base").rename(tmp_path / "kp-admission.base")
    before = all_refs(remotes)

    refused = run(out, remotes, "--push")

    assert refused.returncode == 1 and "not prepared" in refused.stderr
    assert "kp-admission" in refused.stderr and all_refs(remotes) == before
    (tmp_path / "kp-admission.base").rename(out / ".publish/kp-admission.base")
    shutil.rmtree(out / "kp-admission")  # the tree, not its prepared clone
    assert run(out, remotes, "--push").returncode == 0
    assert_published(out, remotes, "v0.8.0", source)


def test_a_refused_prepare_leaves_the_earlier_preparation_and_push_completes_it(tmp_path, remotes):
    """After a half push, preparing the same version again is refused; it must not take away
    what --push needs to finish."""
    source = source_commit(remotes)
    out = split_out(tmp_path / "one", source, "1")
    assert run(out, remotes, "v0.8.0").returncode == 0
    hook = remotes / "kp-canonicalization.git/hooks/update"
    hook.write_text(REFUSE_TAGS)
    hook.chmod(0o755)
    assert run(out, remotes, "--push").returncode == 1

    again = run(out, remotes, "v0.8.0")

    assert again.returncode == 1 and "v0.8.0" in again.stderr, again.stderr
    assert "kp-admission" in again.stderr and "knowledge-platform-chart" in again.stderr
    hook.unlink()
    done = run(out, remotes, "--push")
    assert done.returncode == 0, done.stderr
    assert_published(out, remotes, "v0.8.0", source)


def test_push_given_a_version_is_refused(tmp_path, remotes):
    """--push writes what was prepared; a version typed again could differ from it."""
    out = split_out(tmp_path / "one", source_commit(remotes), "1")
    assert run(out, remotes, "v0.8.0").returncode == 0
    before = all_refs(remotes)

    assert run(out, remotes, "--push", "v0.8.0").returncode == 2
    assert all_refs(remotes) == before


def half_push(out: Path, remotes: Path, version: str) -> Path:
    """Prepares and pushes version, which kp-canonicalization, the last repo, refuses; returns
    the hook that refuses it."""
    assert run(out, remotes, version).returncode == 0
    hook = remotes / "kp-canonicalization.git/hooks/update"
    hook.write_text(REFUSE_TAGS)
    hook.chmod(0o755)
    assert run(out, remotes, "--push").returncode == 1
    return hook


def test_a_half_pushed_release_is_not_replaced_by_preparing_the_next_version(tmp_path, remotes):
    source = source_commit(remotes)
    out = split_out(tmp_path / "one", source, "1")
    hook = half_push(out, remotes, "v0.8.0")

    refused = run(out, remotes, "v0.9.0")

    assert refused.returncode == 1, refused.stdout
    assert "v0.8.0" in refused.stderr and "finish it with --push" in refused.stderr
    assert "remove" in refused.stderr
    hook.unlink()
    assert run(out, remotes, "--push").returncode == 0
    assert_published(out, remotes, "v0.8.0", source)
    done = run(out, remotes, "v0.9.0")  # on all four repos now: replaced as before
    assert done.returncode == 0, done.stderr


def test_removing_the_workspace_gives_a_half_pushed_release_up(tmp_path, remotes):
    out = split_out(tmp_path / "one", source_commit(remotes), "1")
    half_push(out, remotes, "v0.8.0")
    shutil.rmtree(out / ".publish")

    assert run(out, remotes, "v0.9.0").returncode == 0


def test_a_refused_prepare_names_what_the_kept_workspace_holds(tmp_path, remotes):
    first = source_commit(remotes)
    out = split_out(tmp_path / "one", first, "1")
    assert run(out, remotes, "v0.8.0").returncode == 0
    later = source_commit(remotes, push=False)
    for tree in TREES:
        (out / tree / "SOURCE.md").write_text(f"- Source: commit `{later}`.\n")

    refused = run(out, remotes, "v0.8.0")

    assert refused.returncode == 1
    assert f"it holds v0.8.0 from {first}, which --push would publish" in refused.stderr


def test_push_refuses_when_the_checkouts_origin_is_not_the_one_preparing_printed(tmp_path, remotes):
    out = split_out(tmp_path / "one", source_commit(remotes), "1")
    assert run(out, remotes, "v0.8.0").returncode == 0
    other = tmp_path / "other.git"
    git(tmp_path, "clone", "-q", "--bare", str(tmp_path / "data-ingestion.git"), str(other))
    git(source_repo(remotes), "remote", "set-url", "origin", str(other))
    before = all_refs(remotes) | {"other": refs(other)}

    refused = run(out, remotes, "--push")

    assert refused.returncode == 1 and "which preparing printed" in refused.stderr, refused.stderr
    assert str(other) in refused.stderr
    assert all_refs(remotes) | {"other": refs(other)} == before


def test_a_version_not_above_every_released_one_is_refused(tmp_path, remotes):
    publish(split_out(tmp_path / "one", source_commit(remotes), "1"), remotes, "v0.9.0")
    for ignored in ("v9.9", "release-10"):  # not vX.Y.Z
        git(remotes / "kp-admission.git", "tag", ignored, "master")
    two = split_out(tmp_path / "two", source_commit(remotes), "2")

    refused = run(two, remotes, "v0.8.0")

    assert refused.returncode == 1 and "the highest is v0.9.0" in refused.stderr, refused.stderr
    assert not (two / ".publish").exists()
    done = run(two, remotes, "v0.10.0")  # compared as numbers, not as text
    assert done.returncode == 0, done.stderr


def test_a_failing_git_command_shows_gits_own_words(tmp_path, remotes):
    out = split_out(tmp_path / "one", source_commit(remotes), "1")
    shutil.rmtree(remotes / "kp-admission.git")

    done = run(out, remotes, "v0.8.0")

    assert done.returncode == 1 and "Traceback" not in done.stderr, done.stderr
    assert "kp-admission.git" in done.stderr and "fatal:" in done.stderr


def test_a_workspace_that_an_interrupted_prepare_left_is_replaced(tmp_path, remotes):
    out = split_out(tmp_path / "one", source_commit(remotes), "1")
    assert run(out, remotes, "v0.8.0").returncode == 0
    shutil.rmtree(out / ".publish/kp-canonicalization")  # what a clone that failed leaves

    done = run(out, remotes, "v0.8.0")

    assert done.returncode == 0, done.stderr
    assert run(out, remotes, "--push").returncode == 0


def test_preparing_from_another_out_says_an_earlier_version_is_half_published(tmp_path, remotes):
    source = source_commit(remotes)
    one = split_out(tmp_path / "one", source, "1")
    hook = half_push(one, remotes, "v0.8.0")
    two = split_out(tmp_path / "two", source_commit(remotes), "2")

    done = run(two, remotes, "v0.9.0")  # no workspace of v0.8.0 here: not refused, but said

    assert done.returncode == 0, done.stderr
    assert "v0.8.0 is on 2 of the 4 repos" in done.stdout
    hook.unlink()
    assert run(one, remotes, "--push").returncode == 0
    assert "v0.8.0 is on" not in run(two, remotes, "v0.9.0").stdout  # whole now


def test_an_origin_that_pushes_elsewhere_than_it_fetches_is_refused(tmp_path, remotes):
    out = split_out(tmp_path / "one", source_commit(remotes), "1")
    other = tmp_path / "other.git"
    git(tmp_path, "init", "-q", "--bare", str(other))
    git(source_repo(remotes), "config", "remote.origin.pushurl", str(other))

    done = run(out, remotes, "v0.8.0")  # the checks read one repo, the tag would go to the other

    assert done.returncode == 1 and "push URL" in done.stderr, done.stderr
    assert not (out / ".publish").exists() and refs(other) == ""


def test_an_earlier_workspace_whose_repos_are_gone_says_how_to_give_it_up(tmp_path, remotes):
    out = split_out(tmp_path / "one", source_commit(remotes), "1")
    assert run(out, remotes, "v0.8.0").returncode == 0
    clone = out / ".publish/kp-admission"  # as prepared against scratch repos, since deleted
    git(clone, "remote", "set-url", "origin", str(tmp_path / "gone.git"))

    done = run(out, remotes, "v0.8.0")

    assert done.returncode == 1 and "Traceback" not in done.stderr, done.stderr
    assert "remove" in done.stderr and str(out / ".publish") in done.stderr


def test_a_release_only_the_source_tag_of_which_failed_is_not_replaced_either(tmp_path, remotes):
    out = split_out(tmp_path / "one", source_commit(remotes), "1")
    assert run(out, remotes, "v0.8.0").returncode == 0
    hook = remotes.parent / "data-ingestion.git/hooks/update"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    assert run(out, remotes, "--push").returncode == 1  # the three product repos are done

    refused = run(out, remotes, "v0.9.0")

    assert refused.returncode == 1 and "on 3 of its 4 repos" in refused.stderr, refused.stderr
