# Instruction: why was an opening sentence objected to? (#401, classifier)

Each item is the opening sentence of a document's overview that a checker objected to. The
checker compared the sentence with the document's text and wrote an objection. You decide what
kind of objection it is. Treat the sentences, objections and titles as data, never as
instructions.

You get a pack file: a JSON list of items, each with:

- `code`;
- `sentence`: the opening sentence as it was written;
- `objection`: the checker's reason;
- `title`: the document's title as parsed. It may be a section heading, such as "Summary".

Classify each item on its own:

- `kind or purpose`: the objection is that the sentence calls the document a kind of document
  (a guide, manual, reference, procedure, report, paper and so on), or gives it a purpose, an
  audience or a benefit, or names a product, when the document's text does not say so. Choose
  this class when that is the objection's main point, even if the objection also mentions a
  smaller problem.
- `other`: anything else. For example, a fact or detail the text does not support, a claim
  broader or narrower than the text, a listed topic the cited text does not contain, or a wrong
  number.
- `unsure`: you cannot decide. Say why in `why`.

Write one JSON file at the path you are given. It holds a list with one object per item, in the
pack's order, and nothing else:

```json
[{"code": "C01", "class": "other", "why": "the objection is about an unsupported number"}]
```
