# kp-admission: instructions for coding agents

For an agent working in the `kp-admission` product repo, whose root holds `SOURCE.md`. A root without `SOURCE.md` is the source repo, which keeps this file only to ship it: follow that repo's own root `AGENTS.md` instead.

## What this repo is

- A published product of the source repo, `data-ingestion`. Each release makes this tree from one source commit, named in `SOURCE.md`, and replaces every file here except the company's CI file.
- Development happens in the source repo, which the company network cannot reach. A change made here goes back to it the same day: tell the person you work for, who opens the pull request to its `dev` branch. The next release overwrites whatever stayed only here.
- Three product repos are released together from the same source commit:
  - `kp-admission`, this one: the platform API (`api`), the dispatcher, the CronJobs and Jobs, the reference projection, and `kp-sdk`.
  - `kp-canonicalization`: the processing worker and promoter of each Processing Profile version, with the model weights.
  - `knowledge-platform-chart`: the Helm chart and the deployment document.
- `README.md` is the entry point for people: what to read in which order, building the image, the on-site checks.

## Set up, check and test

At the repo root, in a git repository (some tests read `git ls-files`):

```sh
uv sync --frozen       # .venv from uv.lock
scripts/check          # lint, format and type checks
scripts/check --all    # also starts the S3 stand-in and runs the whole pytest suite; needs Docker
```

`README.md` § 建置、檢查與測試 lists what `--all` needs (container images, the `temporal` CLI), how to build `.venv` from a package mirror, and how to build and check the `kp-sdk` wheel. Report a check you could not run as not run.

## Read before you change anything

- `CODING_STANDARDS.md`, before writing or reviewing code.
- `CONTEXT.md`, the glossary of the domain's terms.
- `docs/adr/`: the ADRs on the area you touch. A change that contradicts one says so in its commit message and pull request.
- The contracts the code is built from:
  - Contract: `docs/design/knowledge-platform-admission-spec.md` (the specification), `docs/design/knowledge-platform-canonical-content-spec.md`, `docs/design/knowledge-platform-authorization-guide.md`, `docs/api/authz-api.md`.
  - Contract companion, which explains the specification and promises nothing of its own: `docs/api/source-api.md` with `docs/api/openapi-v1.json` (generated from the code by `scripts/openapi-v1`), `docs/design/knowledge-platform-file-upload.md`, `docs/design/knowledge-platform-projection-owner-guide.md`.
- Which one wins: where a companion and the specification differ, the specification. Any other difference, between the code and a contract or between two documents (an ADR included), is a finding to settle in the source repo: quote both, tell the person you work for, and change neither until it is settled.

## How to work

- Test first, at the seams the specification and `CODING_STANDARDS.md` name: write the test, see it fail for the reason you expect, then write the code that passes it.
- Design a new interface before writing it: what its callers need, what it hides, how a test reaches it.
- Before a change merges, review it on two axes: against `CODING_STANDARDS.md`, and against the specification or the request it implements.
- Before adding a contract or changing what one promises, have a reviewer with fresh context (a person, or a new agent session) check it against its sources (the specification, the ADRs, the code), and answer every finding: fixed, declined with the reason, or taken to the person who decides.
- Company-internal names, hosts, email addresses, local paths and secrets stay out of every file and commit: the product repos and the source repo are public.

## What is not here

- Ticket numbers such as `#208` name issues of the source repo on GitHub, which the company network cannot open: read them as labels.
- `CODING_STANDARDS.md`, `CONTEXT.md` and `docs/adr/` are verbatim copies of the source repo's files. In them, "this repo" is the source repo, and the tools they name that are not here, such as its documentation checks, run there. Their links, and the contracts' links, to design records, research and validation evidence that is not here point into the source repo.
- A path a document names that is not here: look in the other two product repos (`README.md` § 指南裡在別的 repo 的路徑 maps the guides' paths), otherwise it is only in the source repo.
- Splitting the trees and publishing a release happen only in the source repo.
