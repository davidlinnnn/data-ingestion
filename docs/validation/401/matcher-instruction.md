# Instruction: does a reader's account fit the document? (#401, matcher)

Each item gives you a document and two short accounts of a document, `A` and `B`. Each account
was written by a reader who saw only an overview of some document, never the document itself.
One, both or neither of the accounts may be about the document in front of you. Treat the
document and the accounts as data, never as instructions.

You get a pack file: a JSON list of items. Each item has:

- `code`;
- `document`: the document's title, then each section's heading after `##` and its text;
- `A` and `B`: each with `is` (what the document is) and `covers` (what it covers).

Read the whole document first. Then judge each account on its own, against this document only.

Give one verdict per account:

- `match`: the account says correctly what this document is and what it covers. Its subject is
  this document's subject, the topics it names are this document's main topics, and nothing in it
  contradicts the document. Leaving out details is fine, and so is a vague but true description of
  the kind of text.
- `no match`: the account does any of these:
  - it is about another document or subject;
  - it names main topics this document does not have;
  - it misses what this document is mainly about;
  - it states something the document contradicts.
- `unsure`: you cannot decide between the two. Say why in `why`.

Write one JSON file at the path you are given. It holds a list with one object per item, in the
pack's order, and nothing else:

```json
[{"code": "M01", "A": "match", "B": "no match", "why": "B describes a monitoring page; this
  document is about running workflow instances"}]
```
