# Issue tracker: GitHub

Issues and specs for this repo live as GitHub issues. Use the `gh` CLI for all operations.

## Conventions

- **Create an issue**: `gh issue create --title "..." --body-file <file>`. An implementation ticket follows § Implementation tickets.
- **Read an issue**: `gh issue view <number> --comments`, filtering comments by `jq` and also fetching labels.
- **List issues**: `gh issue list --state open --json number,title,body,labels,comments --jq '[.[] | {number, title, body, labels: [.labels[].name], comments: [.comments[].body]}]'` with appropriate `--label` and `--state` filters.
- **Comment on an issue**: `gh issue comment <number> --body-file <file>`
- **Before any write with a body** (create, comment, edit, close comment): write the body to a file, mark draft placeholders as `{UPPER_CASE}` or `{#N}` (N a number or an UPPER_CASE name, such as `{#COPY_TICKET}`), and run `scripts/check-publish <file>`. Post with `--body-file` once it passes; it refuses unfilled placeholders, local paths, host names, emails and secrets. `scripts/check-publish-hook` enforces this as a Claude Code PreToolUse hook on Bash; since `.claude/settings.json` is per-checkout, register it once in user settings with the command `f="$(git rev-parse --show-toplevel 2>/dev/null)/scripts/check-publish-hook"; [ ! -x "$f" ] || "$f"`.
- **Apply / remove labels**: `gh issue edit <number> --add-label "..."` / `--remove-label "..."`
- **Close**: post the closing comment with `--body-file`, then `gh issue close <number>`.

Infer the repo from `git remote -v`; `gh` does this automatically when run inside a clone.

## Implementation tickets

An implementation ticket hands work to an agent session, so it is opened ready to start. Before `gh issue create`, read one sibling ticket of the same track and match it:

- **Sections**: 背景, 範圍 (closing with 不在本票), 驗收, 相依.
- **驗收**: a checklist of observable behaviour. Each box names what a run, a test or a reader can check.
- **References**: another ticket by its title and number; code by module or behaviour, since a path goes stale.
- **相依**: decide the edges yourself and state both directions: what blocks this ticket, and which tickets wait for it. "沒有未結案的 blocker" is an answer.
- **Labels**: `enhancement` or `bug`, plus `ready-for-agent` (`ready-for-human` when only a person can do the work). Check any other label against `gh label list`.

After creating it, in separate commands:

- **Edges**: add each one as a native dependency (§ Wayfinding operations, Blocking).
- **Parent**: link the ticket as a native sub-issue of the design ticket it was carved from or implements: `gh api --method POST repos/<owner>/<repo>/issues/<parent>/sub_issues -F sub_issue_id=<child-db-id>`, with the database id as for Blocking. The map's own children are design decisions only. A chore that no design ticket owns stays without a parent.
- **Milestone**: when the user has scheduled the ticket before a release, set that release's milestone (§ Milestones).

Opening is done when `gh issue view <n> --json labels,parent,blockedBy,blocking,milestone` shows the labels, the parent, every edge 相依 names and the milestone its schedule calls for. Open tickets still without a parent: `gh issue list --state open --limit 200 --json number,title,parent --jq '.[] | select(.parent == null) | "#\(.number) \(.title)"'`.

## Ticket bodies

A ticket's body states its current scope. A session that starts the ticket reads the body and the comments its index lists, and nothing else.

- **First correction**: one dated block at the top of the body, `<!-- scope-adjust-YYYY-MM-DD -->` then `## 範圍調整 — YYYY-MM-DD（<reason>）`, each point linking the comment that overrides the original. The original text stays in place.
- **Second correction, or implementation about to start**: rewrite the body as the current scope instead of adding a second block. Mark it `<!-- current-scope-YYYY-MM-DD -->`, merge the original, the earlier block and the handoffs into the ticket's usual sections (背景, 範圍, 驗收, 相依), and fold the previous body into a `<details>` at the bottom.
- **Comment index**: a rewritten body ends with 留言索引, listing the comments that still hold and the comments that are superseded, with what replaced each.
- **Superseded comments**: once the index lists a comment as superseded as a whole, hide it as outdated: `gh api graphql -f query='mutation($id:ID!){minimizeComment(input:{subjectId:$id,classifier:OUTDATED}){minimizedComment{isMinimized}}}' -f id=<the comment's node_id>`.
- **Handoff to a rewritten ticket**: post the comment, then add it to the body's index, and to the scope when it changes the scope. Fetch the body right before editing it: another session may have edited it. `scripts/post-handoff` does both steps, one command each.
- **Dependency line**: keep 相依 in step with the native edges by editing the line in place, giving the date and reason of a removed edge. This does not count as a correction.
- **Inbox tickets**: a ticket that collects handoffs from many others, such as the deployment ticket, carries a digest at the top of its body, `<!-- digest-YYYY-MM-DD -->`: per topic the current inputs, what the ticket must decide and what is superseded, then an index of the comments. Whoever posts a handoff there updates the digest in the same turn.

## Milestones

A milestone is one platform release: its title is the release's tag (`v1.0.0`), its due date the release's. It is the **schedule**; the **gate** is the release ticket's native blockers.

- **Schedule**: a ticket or pull request the user has placed before a release carries that milestone: `gh issue edit <n> --milestone <tag>` (`gh pr edit` for a pull request). A dated 時程 line in its 相依 gives the ruling and its reason. A ticket with no milestone is not scheduled for a release.
- **Gate**: a ticket the release cannot ship without also blocks the release ticket by a native edge (§ Wayfinding operations, Blocking). What carries the milestone and is not on that chain is what can be cut when time runs short: compare `gh issue list --milestone <tag> --state open` with the release ticket's `blockedBy`.
- **One side per ticket**: when only part of a ticket must land before the release, carve that part into its own ticket, so each ticket closes on its side.
- **New milestone**: on the user's word, once a release has a tag and a date. `gh` has no milestone command: `gh api --method POST repos/<owner>/<repo>/milestones -f title=<tag> -f due_on=<YYYY-MM-DD>T00:00:00Z`.

## Pull requests as a triage surface

**PRs as a request surface: no.** _(Set to `yes` if this repo treats external PRs as feature requests; `/triage` reads this flag.)_

When set to `yes`, PRs run through the same labels and states as issues, using the `gh pr` equivalents:

- **Read a PR**: `gh pr view <number> --comments` and `gh pr diff <number>` for the diff.
- **List external PRs for triage**: `gh pr list --state open --json number,title,body,labels,author,authorAssociation,comments` then keep only `authorAssociation` of `CONTRIBUTOR`, `FIRST_TIME_CONTRIBUTOR`, or `NONE` (drop `OWNER`/`MEMBER`/`COLLABORATOR`).
- **Comment / label / close**: `gh pr comment`, `gh pr edit --add-label`/`--remove-label`, `gh pr close`.

GitHub shares one number space across issues and PRs, so a bare `#42` may be either: resolve with `gh issue view 42` and fall back to `gh pr view 42`.

## When a skill says "publish to the issue tracker"

Create a GitHub issue.

## When a skill says "fetch the relevant ticket"

Run `gh issue view <number> --comments`.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a single issue with **child** issues as tickets.

- **Map**: a single issue labelled `wayfinder:map`, holding the Notes / Decisions-so-far / Fog body. `gh issue create --label wayfinder:map`.
- **Child ticket**: an issue linked to the map as a GitHub sub-issue (`gh api` on the sub-issues endpoint). Where sub-issues aren't enabled, add the child to a task list in the map body and put `Part of #<map>` at the top of the child body. Labels: `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`). Once claimed, the ticket is assigned to the driving dev.
- **Blocking**: GitHub's **native issue dependencies**, the canonical, UI-visible representation. Add an edge with `gh api --method POST repos/<owner>/<repo>/issues/<child>/dependencies/blocked_by -F issue_id=<blocker-db-id>`, where `<blocker-db-id>` is the blocker's numeric **database id** (`gh api repos/<owner>/<repo>/issues/<n> --jq .id`, _not_ the `#number` or `node_id`). GitHub reports `issue_dependencies_summary.blocked_by` (open blockers only, the live gate). Where dependencies aren't available, fall back to a `Blocked by: #<n>, #<n>` line at the top of the child body. A ticket is unblocked when every blocker is closed.
- **Frontier query**: list the map's open children (`gh issue list --state open`, scoped to the map's sub-issues / task list), drop any with an open blocker (`issue_dependencies_summary.blocked_by > 0`, or an open issue in the `Blocked by` line) or an assignee; first in map order wins.
- **Claim**: `gh issue edit <n> --add-assignee @me`, the session's first write.
- **Cross-ticket decision**: when the user confirms a decision that changes an assumption of another open ticket, post a handoff comment on that ticket at once. Parallel sessions resolve sibling tickets meanwhile, and a handoff held until close arrives after they have built on the old assumption. List the candidates with `gh issue list --state open --search "<term>"` for each term the decision changes, and give every hit a disposition: a handoff, or not affected and why.
- **Resolve**: first re-read the ticket's comments (`gh issue view <n> --comments`) and reconcile every handoff posted since the session began: parallel sessions post to open tickets mid-session. Then record a disposition on every row of the map's Not-yet-specified table that names the ticket. New tickets exist already: the design record cannot merge before them (see `docs/agents/branching.md` § Merging). Then `gh issue comment <n> --body-file <answer>`, `gh issue close <n>`, and append a context pointer (gist + link) to the map's Decisions-so-far.
