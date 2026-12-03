# PROTOTYPE: canonical-content/v1 over PPTX (#331)

Throwaway. Answers one question: does `canonical-content/v1` hold a PPTX deck processed the
colleague's way (slides → PDF → page images → a vision model), and what must change if not. The
answer is [FINDINGS.md](FINDINGS.md). Nothing here is imported by the packages, and nothing here
changes the spec.

Run from the repository root, in three steps. Only the last is needed to rebuild `out/` from the
committed model answers, but it reads the page images of step 1.

```sh
# 1. Render (Docker): PPTX -> PDF with LibreOffice, then page images at scale 2.
P=docs/prototypes/pptx-canonical-content
docker build -q --build-arg CJK=1 -t kp331-render:cjk $P/render
docker build -q -t kp331-render:plain $P/render
for tag in plain cjk; do
  docker run --rm -v "$PWD/$P/decks:/in:ro" -v "$PWD/$P/out/render:/out" kp331-render:$tag \
    --convert-to pdf --outdir /out/$tag /in/t1-flow-zh.pptx /in/d2-review-en.pptx /in/d3-deploy-zh.pptx
done
uv run --frozen python -c "
import glob, pypdfium2 as p
for f in glob.glob('$P/out/render/*/*.pdf'):
    d = p.PdfDocument(f)
    for i in range(len(d)): d[i].render(scale=2).to_pil().save(f'{f[:-4]}.p{i+1}.png')"

# 2. The model (cached in out/vlm/; skips pages already there). Needs the DEV key.
set -a; . ~/.config/kp-dev/anthropic.env; set +a
uv run --frozen --with anthropic==2.16.0 python $P/vlm.py

# 3. Native read, candidates and checks.
uv run --frozen --with python-pptx==1.0.2 python $P/run.py
```

- `decks/`: the three fixture decks. Edit none of them: their hashes are in
  [manifest.json](manifest.json) and `run.py` asserts them. `make_decks.py` wrote them once;
  rerunning it gives other bytes.
- `out/render/`: PDFs and page images, not committed (rebuilt by step 1).
- `out/vlm/`: the model's answer per page; `cjk-*` with CJK fonts, `plain-t1-flow-zh.p2` without.
- `out/<deck>.native.json`: what python-pptx reads. `out/<deck>.C.json`: the ruled path (C). `out/<deck>.R.json`: the rendering-only
  candidate. `out/<deck>.N.json`: the native + rendering candidate. `out/t1-flow-zh.R-{a,b,c}.json`:
  question 2's three shapes. `out/summary.json`: every number in the findings.
