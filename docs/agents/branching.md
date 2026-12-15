# Branches and worktrees

This repo is **public**: every push publishes.

## Where work starts

- `dev` is the integration branch. Start every task from `origin/dev`, and merge it back into `dev` by pull request. The one exception is a patch of a released Processing Profile version (Release branches below).
- `dev` is the GitHub default branch. `main` is a frozen older snapshot, kept because published links point at `blob/main/…`; nothing merges into it.
- The main checkout (`~/work/data-ingestion`) stays clean on `dev` as the home base. Do task work in a task worktree.

## One task, one branch, one worktree

```sh
git fetch origin
git worktree add --no-track -b <branch> ~/work/data-ingestion-<task> origin/dev
cd ~/work/data-ingestion-<task> && uv sync --frozen
```

A new worktree has no `.venv`. `uv sync --frozen` creates it from the lockfile, as CI does; the pre-commit hook, `scripts/check` and the tests run from it, so without it the first commit fails.

Branch names carry the ticket number:

| Prefix | For |
|---|---|
| `design/<issue>-<slug>` | design decisions (wayfinder grilling tickets) and their docs |
| `research/<issue>-<slug>` | research findings and evidence |
| `prototype/<issue>-<slug>` | throwaway prototype code that answers one design question |
| `impl/<issue>-<slug>` | implementation |
| `patch/<family>-<N>-<issue>-<slug>` | a patch of a released Processing Profile version, such as `patch/markdown-1-…`; a family name is lower-case words joined by `-`, no digits (Release branches below) |

Leave out `<issue>-` only when the work has no ticket.

## Release branches

`release/<family>-<N>` holds the tree that loads the released Processing Profile `<family>@<N>` (a family is `paper-pdf` or `markdown`). CI opens it, with the tag `profile/<family>@<N>`, when the profile file reaches `dev` (`.github/workflows/release-profile.yml`). Its patch flow is in [`src/kp_canonicalization/profiles/README.md`](../../src/kp_canonicalization/profiles/README.md).

- Nobody pushes to a release branch or deletes one. It changes only by pull request.
- A patch branch starts from the release branch, not from `origin/dev`, and its pull request goes back into it. Its name carries the version, because `scripts/check-docs` reads its base from the name:

  ```sh
  git worktree add --no-track -b patch/<family>-<N>-<issue>-<slug> ~/work/data-ingestion-<task> origin/release/<family>-<N>
  cd ~/work/data-ingestion-<task> && uv sync --frozen
  ```

- A patch changes nothing under `src/kp_canonicalization/methods/`, in a file a released profile names in `feeds_mapper` (paper-pdf: `stages/finalize.py`; markdown: `stages/markdown_finalize.py`) or in `status_rules/` (they decide the Canonical content, #81), and no released profile file: `scripts/check-method-versions` refuses both. A new Processing Profile version is released on `dev`, never on a release branch.
- Open a second pull request that carries the same fix into `dev`. Without it the next Processing Profile version ships without the fix.

## Release tags

A `vX.Y.Z` tag on this repo names a platform release: it sits on the source commit that the three product repos' commits were split from, and each product repo carries a tag of the same name ([`release-units/README.md`](../../release-units/README.md)). `scripts/publish` makes them: preparing creates the three product repos' tags in its clones, and `--push`, after the user agrees to the release, pushes those and creates and pushes this repo's. Nobody creates one by hand.

- A `v` tag is never moved or deleted. A wrong release takes the next version. The rule binds from the first tag, `v0.8.0`; no `v` tag existed before it.
- They are not the `profile/<family>@<N>` tags above, and not the archive tags below, which carry a branch's name.

## Parallel agent sessions

Several agent sessions often run at once on this repo. Sessions that share one working tree overwrite each other's uncommitted files and share one git index.

- Start each session that edits files inside its own task worktree (`cd ~/work/data-ingestion-<task>`), so its working directory, loaded instructions and `git status` all describe that task.
- One editing session per worktree. A session never edits files in another session's worktree.
- Use the main checkout only for reading, coordination and tracker work.
- Commit to the task branch locally as soon as a change is coherent; uncommitted files are the easiest work to lose. Push only when ready to publish.
- Update the task branch from `origin/dev` before committing a change to shared files such as `CONTEXT.md`, and keep those changes small.

## Committing and pushing

- Commit a curated set. Large outputs, model weights and third-party documents (papers, page images) stay out of git; record their hashes in a manifest file instead.
- The pre-push hook runs `scripts/check-docs` (run it by hand before pushing without the hook): whether the branch contains the latest `origin/dev`, secrets in the branch's commits, local paths and emails in added lines, and links and anchors in changed Markdown. The `docs-checks` workflow runs the same script on every pull request.
- Bring a pushed branch up to date by merging its base into it: `git merge origin/dev`, or `origin/release/<family>-<N>` for a patch branch. Rebase only a branch that was never pushed: a rebased pushed branch reaches the remote only by a force push.
- After a rebase that stopped on a conflict, read `git log -1 --format=%B`. `git rebase --continue` cleans the message and strips every line that starts with `#`, so a `#<ticket> …` subject is gone and the first body line has taken its place. Continue with `git -c core.commentChar=';' rebase --continue` to keep the subject (the option on the first `git rebase` alone does not); restore a lost one with `git commit --amend --cleanup=whitespace -F <file>`.

## Merging

- Before merging a design record, create every ticket it hands work to, implementation and map tickets alike, and cite each by number. Until a ticket exists, write it as a placeholder such as `{#COPY_TICKET}`: `scripts/check-docs` refuses unfilled placeholders in `docs/design/` and `docs/adr/`.
- A pull request that leaves its ticket open says `Refs #N`. GitHub closes the ticket on `close`, `fix` or `resolve` (and their `-s`, `-d` forms) before `#N` anywhere in the body, inside a negation too.
- Squash-merge into `dev` by default. The pull request's title becomes the commit subject on `dev`: read it with `gh pr view <N> --json title` and correct it before merging.
- Merge with `gh pr merge <N> --squash` and leave the branch to "Keeping and deleting branches" below. `--delete-branch` deletes the local branch too and has removed the task worktree with it, before anything in it was archived.
- Use a merge commit when another open branch is built on top of this one. Squashing would make that branch conflict with `dev`.

## Keeping and deleting branches

- Archive a branch once its PR merges or its work ends as a primary source (research, prototype): push an annotated tag with the branch's exact name on its tip, then delete the branch. GitHub `blob/<name>/…` and `tree/<name>/…` links resolve to the tag, so links and commits stay valid.

  ```sh
  git tag -a <branch> origin/<branch> -m "Archived branch <branch>"
  git push origin refs/tags/<branch>
  git push origin --delete refs/heads/<branch>
  ```

- Delete a merged branch that nothing links to without a tag.
- Archive a branch that was never pushed with `git bundle`, and verify the bundle before deleting it.
- Retire a task worktree after its PR merges. First archive its uncommitted and untracked files, check that the archive restores, then remove the worktree.
