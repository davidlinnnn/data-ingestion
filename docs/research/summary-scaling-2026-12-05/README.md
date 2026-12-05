# Document summary at large sizes: analysis, 2026-12-05

**Analysis, not a result.** No model was called. The figures come from the summary method's own
request builders run on synthetic document shapes and on stored runs. Every quality statement
is a risk or comes from earlier evidence. A real equipment manual has not been measured.

| File | What it is | Runs against |
|---|---|---|
| [`optimisation-analysis.md`](optimisation-analysis.md) | Why `document-summary@2` fails at 20 MB, the levers that bound it, and what each lever costs | — |
| `model.py` | The report's tables: request counts, input tokens, the largest request and wall-clock per shape, size and lever. Prompt lengths are asserted equal to the method's builders | `document-summary@2`, commit `c9ebd270` |
| `shape.py` | Request counts and prompt characters of one stored `sections.json` | `document-summary@2`, commit `c9ebd270` |
| `by_sections.py` | Planned requests for 880k characters at different section sizes | `document-summary@2`, commit `c9ebd270` |
| `check_v3.py` | #370's offline checks of `document-summary@3` against stored runs of `@2`: the plan (chunks, targets, outline) and the size estimate against `usage.prompt_tokens` | `document-summary@3` |

The first three scripts read `@2`'s constants and prompts. Run them from a checkout of commit
`c9ebd270` (`uv run --frozen python model.py`). On later commits they fail or measure a different
method. The stored runs they read (`sections.json`, receipts) stay outside the repository.

## How the user ruled on 2026-12-05

The report recommends a new method package for Markdown only, so that `paper-pdf@1` keeps
`document-summary@2`. The user ruled otherwise, and these rulings replace the report's
recommendation:

- The pilot accepts plain-text Markdown `main` files of up to 20 MB, such as a whole equipment
  manual.
- PDF and Markdown use the same new version of `document-summary` before either profile is
  released. The user accepts rerunning the PDF validation for it.
- Every heading that reaches the minimum size keeps its own summary sentences. A file without
  headings is still one section. One failed chunk still fails the whole summary.
- Each document keeps 4 chunks at once. A large document's summary budget grows with its size,
  and its summary need not finish within the 25-minute target.
- The overview is the document's key summary, like a paper's abstract. Its length grows with
  the document's size instead of staying at 5 to 15 sentences.
- Sentence allowances are counted in tokens, not characters.

The tickets that build this are #370 to #375.
