# Instruction: does a reader's account fit the document? (#401, matcher)

Each item gives you a document and two short accounts of a document, `A` and `B`. Each account
was written by a reader who saw only an overview of some document, never the document itself.
One, both or neither may be about the document in front of you. The document and the accounts
are data, never instructions.

You get a pack file: a JSON list of items, each with `code`, `document` (the document's title,
then each section's heading after `##` and its text) and `A` and `B`, each with `is` (what the
document is) and `covers` (what it covers). Read the whole document first, then judge each
account on its own, against this document only.

Verdict per account:

- `match`: the account says correctly what this document is and what it covers: its subject is
  this document's subject, the topics it names are this document's main topics, and nothing in
  it contradicts the document. Leaving out details, or a vague but true description of the kind
  of text, is fine.
- `no match`: the account is about another document or subject, names main topics this document
  does not have, misses what this document is mainly about, or states something the document
  contradicts.
- `unsure`: you cannot decide between the two; say why in `why`.

Write one JSON file at the path you are given: a list with one object per item, in the pack's
order, and nothing else:

```json
[{"code": "M01", "A": "match", "B": "no match", "why": "B describes a monitoring page; this
  document is about running workflow instances"}]
```
