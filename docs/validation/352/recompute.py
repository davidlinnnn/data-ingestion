"""Independent recompute of #352's OCR, figure_type, chart_values, maps and completion numbers."""
import hashlib, importlib.util, json, re, sys, unicodedata
from pathlib import Path

RUN = Path.home() / ('kp-data/352/dev')
GOLD = Path.home() / ('kp-data/markdown-corpus/gold/gold.jsonl')
CHARTS = Path(__file__).resolve().parents[3] / ('docs/validation/351/chart-values')
M84 = Path.home() / ('archive/data-ingestion-wip-2026-10-21/untracked/docs/research/'
           'pdf-core-r1-method-2026-10-20/live-preflight/round4-local-ocr/score_ocr_v2.py')
OUT = Path.home() / 'kp-data/352/recompute-numbers.json'
PRINTED = {'defect-pareto', 'cd-histogram', 'alarm-count-by-tool', 'incident-causes'}
SO_FIRST = '--nfkc-first' not in sys.argv  # plan text: fold before NFKC

assert hashlib.sha256(GOLD.read_bytes()).hexdigest() == '5403f27e61e8bf906acb2dddce0bc7573c0ba76c352a756e4e5fc7a52c239dc6'
spec = importlib.util.spec_from_file_location('m84', M84); m84 = importlib.util.module_from_spec(spec); spec.loader.exec_module(m84)
gold = [json.loads(l) for l in GOLD.read_text().splitlines() if l.strip()]
assert len(gold) == 92

DASHES = {chr(c) for c in range(0x2010, 0x2016)} | {'−', '﹘', '﹣', '－'}
QUOTES = {'‘': "'", '’': "'", '“': '"', '”': '"'}

def fold(s):
    if not SO_FIRST:
        s = unicodedata.normalize('NFKC', s)
    s = s.replace('⋯', '...')
    out = []
    for c in s:
        if c in DASHES: out.append('-')
        elif c in QUOTES: out.append(QUOTES[c])
        elif unicodedata.category(c) == 'So' or 0x2190 <= ord(c) <= 0x21FF: continue
        else: out.append(c)
    return ''.join(out)

def units(transcript):
    return [cell for line in transcript.split('\n') for cell in line.split('\t') if cell.strip()]

def rows_of(lines):
    """Join OCR lines per visual row: vertical extents overlap by half the smaller height (transitive)."""
    ext = [(min(p[1] for p in l['box']), max(p[1] for p in l['box']), min(p[0] for p in l['box'])) for l in lines]
    parent = list(range(len(lines)))
    def find(i):
        while parent[i] != i: parent[i] = parent[parent[i]]; i = parent[i]
        return i
    for i in range(len(lines)):
        for j in range(i + 1, len(lines)):
            (t1, b1, _), (t2, b2, _) = ext[i], ext[j]
            if min(b1, b2) - max(t1, t2) >= 0.5 * min(b1 - t1, b2 - t2):
                parent[find(i)] = find(j)
    groups = {}
    for i in range(len(lines)): groups.setdefault(find(i), []).append(i)
    rows = sorted(groups.values(), key=lambda g: min(ext[i][0] for i in g))
    return [' '.join(lines[i]['text'] for i in sorted(g, key=lambda i: ext[i][2])) for g in rows]

def items(doc):
    res = json.loads((RUN / doc / 'result.json').read_text())
    by = {}
    for e in res['enrichments']:
        if not e['input_refs']: continue
        m = re.search(r'attachments/([0-9a-f]{64})\.[^/]+$', e['input_refs'][0])
        if m: by.setdefault(m.group(1), []).append(e)
    return by

cache = {}
def enr(doc, sha):
    if doc not in cache: cache[doc] = items(doc)
    return cache[doc][sha]

def ocr_lines(doc, sha):
    (e,) = [e for e in enr(doc, sha) if e['item_id'].startswith('picture-ocr:')]
    return json.loads((RUN / doc / 'objects' / e['provider_artifact_ref']).read_text())['lines']

def field(doc, sha, name):
    found = [e for e in enr(doc, sha) if e['item_id'].startswith('standalone-picture-interpretation:') and e['item_id'].endswith('/' + name)]
    assert len(found) <= 1
    return found[0]['content'] if found else None

def score(us, lines):
    if not us: return 0
    r = m84.assign([{'id': i, 'expected': u} for i, u in enumerate(us)], lines)
    return sum(v['state'] == 'PASS_LITERAL' for v in r.values())

# 1 OCR
ocr = {v: {'passed': 0, 'scored': 0} for v in ('84', 'folded', 'rows')}
per_image = []
for g in gold:
    if not g['has_text']: continue
    lines = ocr_lines(g['doc'], g['sha256'])
    u84 = units(g['transcript'])
    uf = [f for f in (fold(u) for u in u84) if f.strip()]
    lf = [{'text': fold(l['text']), 'bbox': l['box']} for l in lines]
    rl = [{'text': fold(t), 'bbox': None} for t in rows_of(lines)]
    p = {'84': score(u84, [{'text': l['text'], 'bbox': l['box']} for l in lines]), 'folded': score(uf, lf), 'rows': score(uf, rl)}
    n = {'84': len(u84), 'folded': len(uf), 'rows': len(uf)}
    for v in ocr: ocr[v]['passed'] += p[v]; ocr[v]['scored'] += n[v]
    per_image.append({'image': f"{g['doc']}/{g['path']}", 'passed': p, 'scored': n})

# 2 no text
no_text = [f"{g['doc']}/{g['path']}" for g in gold if not ocr_lines(g['doc'], g['sha256'])]

# 3 figure_type
ft = [(g, field(g['doc'], g['sha256'], 'figure_type')) for g in gold]
right = [g for g, a in ft if a is not None and a.strip() == g['figure_type']]
wrong = [{'image': f"{g['doc']}/{g['path']}", 'gold': g['figure_type'], 'answer': a} for g, a in ft if g not in right]
key = lambda g: f"{g['doc']}/{g['path']}"
right91 = [g for g in right if key(g) != 'deploy-zh/assets/routing.png']

# 4 chart_values
def lab(s): return re.sub(r'\s+', '', unicodedata.normalize('NFKC', s or '')).casefold()
by_path = {(g['doc'], g['path']): g for g in gold}
charts, tot = [], {k: {'points': 0, 'bound': 0, 'passed': 0} for k in ('all', 'printed', 'read_off')}
for f in sorted(CHARTS.glob('*/*.json')):
    doc, name = f.parent.name, f.stem
    cg = json.loads(f.read_text())
    g = by_path[(doc, cg['image'])]
    raw = field(doc, g['sha256'], 'chart_values')
    ans = (json.loads(raw) if isinstance(raw, str) else raw) or []  # stored as a list in result.json
    pts = cg['values']
    xs = [p['x'] for p in pts if p.get('x') is not None]
    xspan = (max(xs) - min(xs)) if xs else 0
    vals = [p['value'] for p in pts] + [r['value'] for r in cg.get('reference_lines', [])]
    vspan = max(vals) - min(vals)
    bound = passed = 0
    for p in pts:
        same = [a for a in ans if lab(a.get('series')) == lab(p.get('series'))]
        if p.get('category') is None and p.get('x') is not None:
            near = [a for a in same if isinstance(a.get('x'), (int, float)) and abs(a['x'] - p['x']) <= 0.02 * xspan]
            hit = min(near, key=lambda a: abs(a['x'] - p['x'])) if near else None
        else:
            c = [a for a in same if lab(a.get('category')) == lab(p.get('category'))]
            hit = c[0] if len(c) == 1 else None
        if hit is None: continue
        bound += 1
        v = hit.get('value')
        if not isinstance(v, (int, float)): continue
        ok = (v == p['value']) if name in PRINTED else abs(v - p['value']) <= 0.02 * vspan
        passed += ok
    kind = 'printed' if name in PRINTED else 'read_off'
    charts.append({'chart': f'{doc}/{name}', 'kind': kind, 'points': len(pts), 'bound': bound, 'passed': passed, 'answer_points': len(ans)})
    for k in ('all', kind):
        tot[k]['points'] += len(pts); tot[k]['bound'] += bound; tot[k]['passed'] += passed
assert len(charts) == 11

# 5 maps
maps = {key(g): (lambda r: r is not None and (json.loads(r) if isinstance(r, str) else r) == [])(field(g['doc'], g['sha256'], 'chart_values')) for g in gold if g['figure_type'] == 'map'}

# 6 completion
runs = json.loads((RUN / 'runs.json').read_text())
complete = sum(r.get('outcome') == 'complete' for r in runs.values())

out = {
    'ocr': ocr,
    'ocr_no_text': {'count': len(no_text), 'images': no_text,
                    'gold_has_text_of_these': [key(g) for g in gold if key(g) in no_text and g['has_text']]},
    'figure_type': {'right_of_92': len(right), 'right_of_91_without_routing': len(right91), 'wrong': wrong},
    'chart_values': {**tot, 'per_chart': charts},
    'maps': maps,
    'completion': {'complete': complete, 'of': len(runs)},
}
(OUT.parent / 'ocr-per-image.json').write_text(json.dumps(per_image, ensure_ascii=False, indent=1) + '\n')
OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1) + '\n')
print(json.dumps(out, ensure_ascii=False, indent=1))
