# PROTOTYPE: path D grounding for PPTX (#339)

Throwaway. Answers one question: does `canonical-content/v1` hold a deck processed by path D (VLM
layout, characters from the LibreOffice PDF text layer, notes/`show`/chart values from the
PPTX), and does the grounding hold on enterprise-style slides. The answer is
[FINDINGS.md](FINDINGS.md). Nothing here is imported by the packages.

Builds on the #331 prototype (tag `prototype/331-pptx-canonical-content`): `p331.py` is its
`run.py` unchanged (native read, candidate builder, checks), `vlm.py` its model step.

Run from the repository root:

```sh
P=docs/prototypes/pptx-grounding
# 1. Render (Docker, image from render/Dockerfile built with --build-arg CJK=1).
docker build -q --build-arg CJK=1 -t kp331-render:cjk $P/render
docker run --rm -v "$PWD/$P/decks:/in:ro" -v "$PWD/$P/out/render:/out" kp331-render:cjk \
  --convert-to pdf --outdir /out/cjk /in/t1-flow-zh.pptx /in/d2-review-en.pptx /in/d3-deploy-zh.pptx /in/e1-fab-zh.pptx
uv run --frozen python -c "
import glob, pypdfium2 as p
for f in glob.glob('$P/out/render/cjk/*.pdf'):
    d = p.PdfDocument(f)
    for i in range(len(d)): d[i].render(scale=2).to_pil().save(f'{f[:-4]}.p{i+1}.png')"
# 2. The model (cached in out/vlm/; skips pages already there). Needs the DEV key.
set -a; . ~/.config/kp-dev/anthropic.env; set +a
uv run --frozen --with anthropic==2.16.0 python $P/vlm.py
# 3. D candidates and checks.
cd $P && uv run --frozen --with python-pptx==1.0.2 python d.py
```

- `decks/`: four fixture decks, hashes in `manifest.json` (asserted). `make_enterprise.py` wrote
  `e1-fab-zh.pptx` once; rerunning gives other bytes.
- `out/<deck>.D.json`: the path D candidate (native consistency check). `out/summary.json`: every number in the findings.
- `out/render/`: not committed.
