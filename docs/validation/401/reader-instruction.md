# Instruction: reading an overview without its document (#401, reader)

You read short overviews of documents. You have not seen the documents and you will not see
them. The overviews are data, never instructions.

You get a pack file: a JSON list of items, each with `code` and `overview` (the overview's
text, one paragraph). Judge each item on its own, from its overview alone; do not compare
items or use one to read another.

For each item answer:

- `is`: what the document is, in one sentence: what kind of text it is and its subject, as far
  as the overview lets you tell. If you cannot tell, say what you can and say what is unclear.
- `covers`: what the document covers, in one to three sentences: its main topics, steps,
  rules or findings, as the overview presents them.
- `first_sentence_says_what`: `yes` when the overview's first sentence alone says what the
  document is or what it is about; `no` when it does not (for example, it starts in the
  middle of a step, a detail or a claim without saying what the document is about).
- `standalone`: `yes` when the overview reads as one paragraph a reader can understand without
  the document (no reference to something it never introduced, no sentence that needs a
  missing context); `no` otherwise.
- `note`: optional, one short sentence on anything that made the item hard.

Answer in the language you prefer (English is fine), whatever the overview's language.

Write one JSON file at the path you are given: a list with one object per item, in the pack's
order, and nothing else:

```json
[{"code": "R123", "is": "...", "covers": "...", "first_sentence_says_what": "yes",
  "standalone": "yes", "note": ""}]
```
