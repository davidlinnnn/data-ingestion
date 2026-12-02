# PROTOTYPE: canonical-content/v1 over Markdown (#311)

Throwaway. Answers one question: does `canonical-content/v1` hold a Markdown document, and
what must change if not. The answer is [FINDINGS.md](FINDINGS.md). Nothing here is imported
by the packages, and nothing here changes the spec.

Run from the repository root. The docling Markdown extras and the front matter plugin are
added for this run only; the lockfile is not touched:

```sh
uv run --frozen --with "docling-slim[format-markdown,format-html]==2.132.0" \
    --with marko==2.2.5 --with beautifulsoup4==4.15.0 --with mdit-py-plugins==0.7.0 \
    python docs/prototypes/markdown-canonical-content/run.py
```

It checks the fixtures against [manifest.json](manifest.json), rewrites [out/](out/) and
prints a summary. It asserts that M1's six components land on the contract's lines.

- `docs/`: the three fixture documents and their attachments. Edit none of them: their
  hashes and line numbers are the evidence. The PNGs are committed bytes (they were drawn
  once with a macOS font).
- `out/<doc>.docling.json`: docling's output. `out/<doc>.v1-docling.json`: v1's own mapper and
  validation over it. `out/<doc>.candidate.json` and `.checks.json`: the markdown-it candidate
  and §6's checks over it. `out/<doc>.parsers.md`: per block, what each parser locates.
