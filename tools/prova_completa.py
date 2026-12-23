"""Analisi completa reale, come il pulsante «📑 Analizza», senza salvare esami. Costa pochi centesimi.
Uso: .venv/bin/python tools/prova_completa.py SBOBINA1.pdf [SBOBINA2.pdf ...] [--ref RIASSUNTI1.pdf ...] [--hints "indicazioni"]
Stampa per ogni capitolo: pagine, parole, pezzi uniti e le prime parole, così si vede se i confini sono giusti."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tutor import planner, text_extract  # noqa: E402

args = sys.argv[1:]
hints = ""
if "--hints" in args:
    k = args.index("--hints")
    hints, args = args[k + 1], args[:k] + args[k + 2:]
refs = args[args.index("--ref") + 1:] if "--ref" in args else []
files = args[:args.index("--ref")] if "--ref" in args else args
reference = "\n".join(planner.reference_from_text(text_extract.extract(Path(r).name, Path(r).read_bytes(), max_pages=4))
                      for r in refs)
t0, segs, pages = time.time(), [], {}
for f in files:
    name = Path(f).name
    text, pages[name], _ = text_extract.extract_with_pages(name, Path(f).read_bytes())
    segs += planner.build_index(name, text, progress=lambda i, n, name=name: print(f"  {name}: blocco {i}/{n}", flush=True))
print(f"\n{len(segs)} segmenti letti in {time.time() - t0:.0f} s; riunisco…", flush=True)
chs = planner.assign_pages(planner.group_index(segs, reference=reference, hints=hints), pages)
print(f"Fatto in {time.time() - t0:.0f} s. Indice di riferimento: {len(planner.parse_reference(reference))} voci\n")
for f in dict.fromkeys(c["file"] for c in chs):
    fc = [c for c in chs if c["file"] == f]
    print(f"== {f}: {len(fc)} capitoli")
    for c in fc:
        start = " ".join(c["testo"].split()[:9])
        print(f"  {'   ' if c.get('incl', True) else '(x)'} {c['titolo']} — {planner.fmt_pages(c)}, {c['parole']} parole, "
              f"{c.get('segmenti', 1)} pezzi | «{start}…»")
