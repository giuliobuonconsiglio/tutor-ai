"""Prova reale del secondo passaggio dell'indice con DeepSeek, sull'indice sbagliato del 18/12/2026
(128 paragrafi trattati come capitoli). Non legge di nuovo le sbobine e non salva esami: costa pochi centesimi.
Uso:  .venv/bin/python tools/prova_indice.py           (senza indice di riferimento)
      .venv/bin/python tools/prova_indice.py --ref     (con il sommario dei riassunti)"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
from tutor import planner  # noqa: E402

d = json.loads((Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "indice_psichiatria.json").read_text())
segs = [{"file": f, "sezione": z, "titolo": t, "testo": "parola " * n, "parole": n} for f, z, t, n in d["segmenti"]]
ref = "\n".join(d["riferimento"]) if "--ref" in sys.argv else ""
chs = planner.group_index(segs, reference=ref)
for f in dict.fromkeys(c["file"] for c in chs):
    fc = [c for c in chs if c["file"] == f]
    print(f"\n== {f}: {len(fc)} capitoli")
    for c in fc:
        print(f"  {'   ' if c['incl'] else '(x)'} {c['titolo']}  — {c['parole']} parole, {c['segmenti']} pezzi")
keys = [planner.family_key(r) for r in d["riferimento"]]
found = sum(1 for k in keys if any(planner.family_key(c["titolo"]) == k for c in chs))
print(f"\nVoci del sommario dei riassunti ritrovate come capitolo: {found} su {len(keys)}")
