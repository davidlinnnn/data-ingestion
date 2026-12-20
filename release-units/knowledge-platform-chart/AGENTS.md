# knowledge-platform-chart: instructions for coding agents

For an agent working in the `knowledge-platform-chart` product repo, whose root holds `SOURCE.md`. A root without `SOURCE.md` is the source repo, which keeps this file only to ship it: follow that repo's own root `AGENTS.md` instead.

## What this repo is

- A published product of the source repo, `data-ingestion`. Each release makes this tree from one source commit, named in `SOURCE.md`, and replaces every file here except the company's CI file.
- Development happens in the source repo, which the company network cannot reach. A change made here goes back to it the same day: tell the person you work for, who opens the pull request to its `dev` branch. The next release overwrites whatever stayed only here.
- Three product repos are released together from the same source commit:
  - `kp-admission`: the platform API, the dispatcher, the jobs, the reference projection and `kp-sdk`, image `kp-admission`.
  - `kp-canonicalization`: the processing worker and promoter of each Processing Profile version, image `kp-canonicalization`.
  - `knowledge-platform-chart`, this one: the Helm chart `deploy/knowledge-platform/`, the pilot's example values `deploy/pilot-values.example.yaml`, `deploy/check-config`, the SIT-only dependencies `deploy/sit-dependencies.yaml`, and the deployment document `docs/operations/knowledge-platform-deployment.md`.
- `README.md` is the entry point for the people who deploy the platform, with their reading order.

## Check

At the repo root, with `helm` on the PATH:

```sh
helm lint deploy/knowledge-platform -f deploy/pilot-values.example.yaml
helm template kp deploy/knowledge-platform -f deploy/pilot-values.example.yaml > /dev/null
```

With deployment values and the `kp-admission` image they deploy (also needs `docker` and `python3`), `deploy/check-config <admission image> -f <values>` checks the five JSON settings the API reads, as deployment document § 2 step 2 runs it. The chart's tests are in the source repo. Report a check you could not run as not run.

## Read before you change anything

- `CODING_STANDARDS.md`, before writing or reviewing anything; its Deployment section governs the chart.
- `CONTEXT.md`, the glossary of the domain's terms.
- `docs/adr/`: the ADRs on the area you touch. A change that contradicts one says so in its commit message and pull request.
- `deploy/knowledge-platform/values.yaml`: each value with one line on what it means.
- `docs/operations/knowledge-platform-deployment.md`, a contract companion: it explains the contract for the people who deploy and promises nothing of its own. The contract is the admission specification, `docs/design/knowledge-platform-admission-spec.md` in `kp-admission`.
- Which one wins: where the deployment document and the specification differ, the specification. Any other difference, between the chart and a document or between two documents (an ADR included), is a finding to settle in the source repo: quote both, tell the person you work for, and change neither until it is settled.

## How to work

- Test first. The chart's tests are in the source repo, so a chart change is made there: write the test, see it fail for the reason you expect, then change the chart.
- Design a new value or template before writing it: who sets it, what it renders, how a test reaches it.
- Before a change merges, review it on two axes: against `CODING_STANDARDS.md`, and against the specification, the deployment document or the request it implements.
- This repo holds no Contract document, only a companion. Before changing what the deployment document tells the people who deploy to do, have a reviewer with fresh context (a person, or a new agent session) check it against its sources (the specification, the ADRs, the chart and the code), and answer every finding: fixed, declined with the reason, or taken to the person who decides.
- Company-internal names, hosts, email addresses, local paths and secrets stay out of every file and commit: the product repos and the source repo are public. A deployment's own values live in the company's deployment repo.

## What is not here

- Ticket numbers such as `#541` name issues of the source repo on GitHub, which the company network cannot open: read them as labels.
- `CODING_STANDARDS.md`, `CONTEXT.md` and `docs/adr/` are verbatim copies of the source repo's files. In them, "this repo" is the source repo, and the tools they name that are not here, such as its documentation checks, run there. Their links, and the deployment document's links, to design records, research and validation evidence that is not here point into the source repo.
- A path a document names that is not here: the deployment document's opening says which repo holds each file it names; otherwise look in the other two product repos, else it is only in the source repo.
- Splitting the trees and publishing a release happen only in the source repo.
