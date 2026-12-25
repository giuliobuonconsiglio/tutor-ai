"""Prova la divisione in sezioni con DeepSeek vero sugli argomenti dell'archivio, che non viene modificato: lavora su una copia temporanea.

1. Nasconde i titoli degli argomenti che ne hanno molti e guarda quanti ne ritrova DeepSeek, e quanti il confronto locale con lo stesso numero di tagli.
2. Divide i tratti lunghi che titoli non ne hanno, come fa l'app.
Uso: python tools/prova_sezioni.py [quanti argomenti per la prima prova, 12] [archivio]   (pochi centesimi)"""
import random
import shutil
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tutor import config, db, sezioni as z, usage  # noqa: E402

src, tmp = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(config.DATA_DIR) / "tutor.db", tempfile.mkdtemp()
for f in src.parent.glob(src.name + "*"):
    shutil.copy(f, tmp)
con = db.connect(Path(tmp) / src.name)
chapters = [dict(r) for r in con.execute("SELECT * FROM chapters")]


def hide(ch: dict) -> tuple[dict, list[int]]:
    """Argomento senza titoli, e dove stavano."""
    text, out, cuts, at = ch["text"], "", [], 0
    for a, b, _, _ in z.titles(text):
        out += text[at:a].rstrip() + "\n"
        if z.words(out) > 30 and (not cuts or z.words(out[cuts[-1]:]) > 30):
            cuts.append(len(out))
        at = b
    return dict(ch, text=out + text[at:]), cuts


def score(sents: list, gold: list, got: list, near: int) -> float:
    idx = lambda p: min(range(len(sents)), key=lambda i: abs(sents[i][0] - p))
    g, h = {idx(p) for p in gold}, {idx(p) for p in got}
    p, r = sum(any(abs(x - y) <= near for y in g) for x in h) / max(len(h), 1), sum(any(abs(x - y) <= near for y in h) for x in g) / max(len(g), 1)
    return 2 * p * r / (p + r) if p + r else 0.0


def attempt(ch: dict):
    t = time.time()
    try:
        return z.ask(ch), time.time() - t
    except Exception as e:
        return f"{type(e).__name__}: {e}", time.time() - t


many = [c for c in chapters if len(z.titles(c["text"])) >= 8 and 1200 < z.words(c["text"]) < 7000]
sample = [hide(c) for c in random.Random(1).sample(many, min(int(sys.argv[1]) if len(sys.argv) > 1 else 12, len(many)))]
real, z.titles = z.titles, lambda text: ()
with ThreadPoolExecutor(6) as ex:
    answers = list(ex.map(attempt, [c for c, _ in sample]))
rows = []
for (c, gold), (got, sec) in zip(sample, answers):
    if isinstance(got, str):
        print("FALLITO", c["title"], got)
        continue
    cuts = [p for p, _ in got if p]
    ss = z.sentences(c["text"], 0, len(c["text"]))
    depth = z.shifts(c["text"], ss)
    local = [ss[i + 1][0] for i in sorted(range(len(depth)), key=lambda i: -depth[i])[:len(cuts)]]
    rows.append([score(ss, gold, x, n) for x in (cuts, local) for n in (0, 1)])
    print(f"{c['title'][:50]:50} titoli {len(gold):3} DeepSeek {len(cuts):3} in {sec:4.1f} s · " + " ".join(f"{v:.2f}" for v in rows[-1]))
print("media F1 · DeepSeek esatto, a una frase · locale esatto, a una frase:", " ".join(f"{sum(c) / len(rows):.3f}" for c in zip(*rows)))
z.titles = real

long = [c for c in chapters if z.long_parts(c["text"])]
with ThreadPoolExecutor(6) as ex:
    answers = list(ex.map(attempt, long))
bad = [a for a, _ in answers if isinstance(a, str)]
print(f"\ntratti lunghi: {len(long)} argomenti, falliti {len(bad)} {bad[:3]}, tagli {sum(len(a) for a, _ in answers if not isinstance(a, str))}, tempo massimo {max(s for _, s in answers):.0f} s")
for c, (got, _) in list(zip(long, answers))[:12]:
    if not isinstance(got, str):
        print(f"\n{c['title'][:60]}: " + " | ".join(f"{t} «{' '.join(c['text'][p:p + 40].split())}»" for p, t in got[:6]))
spent = [r for r in usage.rows() if r["purpose"] == "divisione in sezioni"]
print(f"\nDeepSeek, comprese le prove di prima: {len(spent)} chiamate, {sum(r['cost_usd'] or 0 for r in spent):.4f} $")
shutil.rmtree(tmp)
