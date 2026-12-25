"""Prova i checkpoint con DeepSeek vero su una sezione di esempio. Uso: python tools/prova_checkpoint.py   (circa mezzo centesimo; archivio temporaneo)"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["TUTOR_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tutor import checkpoint, db, reader, usage  # noqa: E402

EPI = "Epidemiologia: la prevalenza è di circa 150-200 casi per milione di abitanti, con un picco femminile tra 20 e 30 anni e uno maschile tra 60 e 70."
TEXT = f"""Miastenia gravis
La miastenia gravis è una malattia autoimmune della giunzione neuromuscolare, dovuta nella maggior parte dei casi ad anticorpi contro il
recettore nicotinico dell'acetilcolina; una minoranza dei pazienti ha anticorpi anti-MuSK.
{EPI}
Clinica: ipostenia fluttuante che peggiora con lo sforzo e migliora con il riposo; esordio spesso oculare con ptosi e diplopia. La pupilla è risparmiata.
Diagnosi: dosaggio degli anticorpi, stimolazione nervosa ripetitiva con decremento maggiore del 10%, elettromiografia di singola fibra. Serve sempre
una TC del torace per cercare il timoma.
Terapia: piridostigmina come sintomatico, corticosteroidi e azatioprina, timectomia. Nella crisi miastenica plasmaferesi o immunoglobuline endovena."""
PARTIAL = ("allora la miastenia gravis è autoimmune colpisce la giunzione neuromuscolare con anticorpi contro il recettore nicotinico dell acetilcolina, "
           "la debolezza peggiora col riposo e migliora con lo sforzo, comincia dagli occhi con ptosi e diplopia. Si cura con la piridostimmina e il cortisone, "
           "e nella crisi si fa la plasmaferesi")
FULL = " ".join(TEXT.replace(EPI, "").split())

con = db.connect()
ch = db.chapter(con, db.add_chapter(con, db.add_exam(con, "Prova", None, "clinico"), "Neurologia · Miastenia gravis", TEXT))
at = ch["text"].index(EPI)
reader.save_marks(con, ch, [{"id": "a", "kind": "non_chiesto", "page": None, "start": at, "stop": at + len(EPI), "text": EPI, "at": 1}])


def ask(name: str, heard: str) -> dict:
    t = time.time()
    r = checkpoint.check(con, ch, 0, len(ch["text"]), heard)
    print(f"\n== {name} ({time.time() - t:.0f} s) · {r['commento']}")
    for p in r["punti"]:
        print(f"- {p['tipo']}: {p['punto']}" + (f" (detto: {p['detto']})" if p["detto"] else ""), f"  domanda: {p['domanda']}", f"  passaggio: {checkpoint.passage(ch, p) or 'NON TROVATO'}", sep="\n")
    return r


part, full, none = ask("parziale con un errore", PARTIAL), ask("completa", FULL), ask("non ricorda", "non mi ricordo niente")
points = part["punti"]
t = time.time()
print(f"\n== punti mancati: ne dice solo uno")
for p, r in zip(points, checkpoint.recheck(ch, points, "la debolezza peggiora con lo sforzo e migliora con il riposo")):
    print("-", r["sa"], p["punto"], "·", r["nota"])
print(f"({time.time() - t:.0f} s)")
for r in usage.rows():
    print(r["model"], "input", r["prompt_tokens"], "cache", r["cache_hit_tokens"], "output", r["completion_tokens"], "di cui ragionamento", r["reasoning_tokens"], f"${r['cost_usd'] or 0:.5f}")
said = " ".join(p["punto"].lower() for r in (part, full, none) for p in r["punti"])
assert "prevalenza" not in said and "epidemiolog" not in said, "nomina una parte che non chiedono"
assert any(p["tipo"] == "errore" for p in points) and any("timoma" in (p["punto"] + checkpoint.passage(ch, p)).lower() for p in points), "errore o timoma non segnalati"
assert len(full["punti"]) <= 1 and len(none["punti"]) >= 3, "troppo severo o troppo buono"
assert all(checkpoint.passage(ch, p) for r in (part, none) for p in r["punti"]), "citazione non ritrovata nel testo"
print("Tutto bene")
