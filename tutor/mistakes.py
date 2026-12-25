"""Ripasso degli errori: concetti mancanti ed errori di ripetizioni, domande del professore e simulazioni diventano
domande brevi da rifare finché non si sanno.

collect() copia nell'elenco ciò che non c'è ancora (src + pos dicono da dove viene, quindi non si duplica);
prepare() fa scrivere a DeepSeek domanda e risposta e riconosce gli errori ripetuti; answer() registra com'è andata.
Stati: nuovo (senza domanda) → attivo → imparata; doppione (unito a un altro, che conta un errore in più); tolta.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta

from . import db, deepseek, reader

SECOND_AFTER = 3        # giorni tra la prima risposta giusta e la conferma
GRAVITY = {"grave": 0, "moderata": 1, "lieve": 2}


# ------------------------------------------------------------------ raccolta
def _items(errors, missing) -> list[dict]:
    out = [{"kind": "errore", "said": str(e.get("detto") or ""), "correct": str(e.get("corretto_secondo_sbobina") or ""),
            "gravity": e.get("gravita") if e.get("gravita") in GRAVITY else "lieve"} for e in errors or [] if isinstance(e, dict)]
    out += [{"kind": "lacuna", "said": "", "correct": str(x), "gravity": "lieve"} for x in missing or []]
    return [i for i in out if i["correct"].strip()]


def collect(con, exam_id: int) -> int:
    """Aggiunge all'elenco gli errori e i concetti mancanti non ancora copiati. Ritorna quanti sono nuovi."""
    found = []
    for s in db.sessions(con, exam_id=exam_id):
        ev = json.loads(s["evaluation_json"] or "{}")
        found.append((f"s{s['id']}", s["chapter_id"], _items(ev.get("errori"), ev.get("concetti_mancanti"))))
        for q, a in (ev.get("risposte_domande") or {}).items():
            found.append((f"s{s['id']}q{q}v{a.get('volta', 1)}", s["chapter_id"], _items(a.get("errori"), a.get("mancava"))))
    alive = {c["id"] for c in db.chapters(con, exam_id)}
    for o in db.orals(con, exam_id):
        if o["status"] == "finita":
            for t in o["state"]["argomenti"]:
                if t["cid"] in alive and t.get("ev"):
                    found.append((f"o{o['id']}c{t['cid']}", t["cid"],
                                  _items(t["ev"].get("errori"), t["ev"].get("concetti_mancanti"))))
    for r in db.rows(con.execute("SELECT * FROM asked WHERE exam_id=? AND last_json IS NOT NULL AND chapter_id IS NOT NULL",
                                 (exam_id,))):
        a = json.loads(r["last_json"])
        found.append((f"a{r['id']}v{a.get('volta', 1)}", r["chapter_id"], _items(a.get("errori"), a.get("mancava"))))
    n = 0
    for src, cid, items in found:
        for pos, i in enumerate(items):
            n += con.execute("INSERT OR IGNORE INTO mistakes(exam_id, chapter_id, src, pos, kind, said, correct, gravity, created_at) "
                             "VALUES (?,?,?,?,?,?,?,?,?)", (exam_id, cid, src, pos, i["kind"], i["said"], i["correct"],
                                                            i["gravity"], db.now())).rowcount
    con.commit()
    return n


def listing(con, exam_id: int, *status: str) -> list[dict]:
    marks = ",".join("?" * len(status))
    return db.rows(con.execute(
        "SELECT m.*, c.title FROM mistakes m JOIN chapters c ON c.id = m.chapter_id WHERE m.exam_id=? "
        f"AND m.status IN ({marks}) ORDER BY c.order_idx, m.id", (exam_id, *status)))


# ------------------------------------------------------------------ domande brevi
SYSTEM = """Prepari il ripasso degli errori di uno studente di medicina. Ricevi un capitolo della sbobina, le voci NUOVE
(N1, N2…: cose dette male o concetti mancanti in una ripetizione orale) e le domande già in elenco (E12…).
Per ogni voce nuova scrivi una domanda breve (massimo 25 parole) che chieda proprio quel concetto, senza svelare la
risposta e senza dire che era un errore, e la risposta corretta secondo la sbobina (1-3 frasi, o un elenco breve).
La domanda si deve capire da sola: nomina la malattia o la struttura. Se una voce riguarda lo stesso concetto di una domanda
già in elenco o di una voce nuova precedente, scrivi il suo codice in "stessa_di" e lascia vuote domanda e risposta.
Rispondi solo in json, una voce per OGNI N, nell'ordine:
{"voci": [{"n": 1, "stessa_di": null, "domanda": "...", "risposta": "..."}, {"n": 2, "stessa_di": "N1"}]}"""


def fallback(m: dict) -> tuple[str, str]:
    """Domanda e risposta senza DeepSeek."""
    if m["kind"] == "errore" and m["said"]:
        return f"Hai detto: «{m['said']}». Qual è la versione corretta?", m["correct"]
    return f"Spiega questo punto che mancava nella tua esposizione: {m['correct']}", "Controlla nella sbobina."


SKIPPED = """
Se una voce nuova riguarda solo parti [[NON CHIESTO]], o i passaggi non chiesti elencati qui sopra, aggiungi "non_chiesta": true e lascia vuote domanda e risposta."""


def _ask(title: str, text: str, new: list[dict], old: list[dict], cli=None, notes: str = "") -> list[dict]:
    valid_old = {f"E{o['id']}" for o in old}

    def check(d: dict) -> dict:
        by = {}
        for v in d.get("voci") or []:
            if isinstance(v, dict) and str(v.get("n", "")).lstrip("N").isdigit():
                by[int(str(v["n"]).lstrip("N"))] = v
        out = []
        for k in range(1, len(new) + 1):
            v = by.get(k) or {}
            same = str(v.get("stessa_di") or "")
            if same not in valid_old and not (same[:1] == "N" and same[1:].isdigit() and 0 < int(same[1:]) < k):
                same = ""
            q, a = str(v.get("domanda") or "").strip(), str(v.get("risposta") or "").strip()
            skip = notes and (v.get("non_chiesta") is True or (same[:1] == "N" and out[int(same[1:]) - 1]["skip"]))
            if not same and not skip and not (q and a):
                raise ValueError(f"manca la domanda o la risposta per N{k}")
            out.append({"same": "" if skip else same, "q": q, "a": a, "skip": bool(skip)})
        d["voci"] = out
        return d
    lines = [f"N{k}. " + (f"Ha detto: «{m['said']}». Corretto: {m['correct']}" if m["said"] else f"Mancava: {m['correct']}")
             for k, m in enumerate(new, 1)]
    user = (f"## Capitolo: {title}\n<<<SBOBINA\n{text}\nSBOBINA>>>\n\n## Domande già in elenco\n"
            + ("\n".join(f"E{o['id']}. {o['question']}" for o in old) or "nessuna")
            + "\n\n## Voci nuove\n" + "\n".join(lines) + "\n\nRispondi in json.")
    return deepseek.json_call(SYSTEM + notes + (SKIPPED if notes else ""), user, check, cli=cli, max_tokens=8000, effort="low",
                              purpose="ripasso degli errori", detail=title)["voci"]


def prepare(con, exam_id: int, today: date, use_ai: bool = True, cli=None) -> list[Exception]:
    """Scrive domanda e risposta delle voci nuove (una chiamata per capitolo). Se DeepSeek non risponde le voci restano
    nuove e si riprova la volta dopo. Ritorna gli errori."""
    groups: dict[int, list[dict]] = {}
    for m in listing(con, exam_id, "nuovo"):
        groups.setdefault(m["chapter_id"], []).append(m)
    active: dict[int, list[dict]] = {}
    for m in listing(con, exam_id, "attivo", "imparata"):
        active.setdefault(m["chapter_id"], []).append(m)
    if not use_ai:
        for ms in groups.values():
            _save(con, ms, [dict(zip(("q", "a"), fallback(m)), same="") for m in ms], today)
        return []
    errors = []
    texts = {c["id"]: reader.exam_text(con, c) for c in db.chapters(con, exam_id) if c["id"] in groups}
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {pool.submit(_ask, ms[0]["title"], texts[cid][0], ms, active.get(cid, []), cli, texts[cid][1]): ms for cid, ms in groups.items()}
        for job in as_completed(jobs):
            try:
                _save(con, jobs[job], job.result(), today)
            except Exception as e:
                errors.append(e)
    return errors


def _save(con, ms: list[dict], out: list[dict], today: date):
    owner: dict[str, int] = {}                      # N1 → id della voce che porta la domanda
    for k, (m, o) in enumerate(zip(ms, out), 1):
        if o.get("skip"):                           # parte che all'esame non chiedono: non si ripassa
            owner[f"N{k}"] = m["id"]
            con.execute("UPDATE mistakes SET status='tolta' WHERE id=?", (m["id"],))
        elif o["same"]:
            target = int(o["same"][1:]) if o["same"][0] == "E" else owner[o["same"]]
            owner[f"N{k}"] = target
            con.execute("UPDATE mistakes SET status='doppione' WHERE id=?", (m["id"],))
            first = con.execute("SELECT src FROM mistakes WHERE id=?", (target,)).fetchone()
            if first and first["src"] != m["src"]:      # sbagliato in un'altra occasione: è ricorrente e torna da rifare
                con.execute("UPDATE mistakes SET wrong=wrong+1, streak=0, status='attivo', due=? WHERE id=?",
                            (today.isoformat(), target))
        else:
            owner[f"N{k}"] = m["id"]
            con.execute("UPDATE mistakes SET question=?, answer=?, status='attivo', due=? WHERE id=?",
                        (o["q"], o["a"], today.isoformat(), m["id"]))
    con.commit()


# ------------------------------------------------------------------ ripasso
def queue(con, exam_id: int, today: date) -> list[dict]:
    """Domande da rifare oggi: prima quelle non ancora viste (gravi in testa), poi quelle appena sbagliate."""
    ms = [m for m in listing(con, exam_id, "attivo") if (m["due"] or "") <= today.isoformat()]
    return sorted(ms, key=lambda m: (m["last_seen"] or "", GRAVITY.get(m["gravity"], 2), -m["wrong"], m["id"]))


def answer(con, m: dict, knew: bool, today: date, exam_day: date | None = None):
    """Saputa due volte in giorni diversi = imparata. Non saputa = si rifà oggi stesso, in fondo all'elenco."""
    seen = datetime.now().isoformat()
    if not knew:
        con.execute("UPDATE mistakes SET streak=0, wrong=wrong+1, due=?, last_seen=? WHERE id=?",
                    (today.isoformat(), seen, m["id"]))
    elif m["streak"] >= 1:
        con.execute("UPDATE mistakes SET streak=streak+1, status='imparata', last_seen=? WHERE id=?", (seen, m["id"]))
    else:
        due = today + timedelta(days=SECOND_AFTER)
        if exam_day and exam_day > today:
            due = max(today + timedelta(days=1), min(due, exam_day - timedelta(days=1)))
        con.execute("UPDATE mistakes SET streak=1, due=?, last_seen=? WHERE id=?", (due.isoformat(), seen, m["id"]))
    con.commit()


def set_status(con, mid: int, status: str, today: date):
    con.execute("UPDATE mistakes SET status=?, streak=0, due=? WHERE id=?", (status, today.isoformat(), mid))
    con.commit()


def of_chapter(con, chapter_id: int) -> list[dict]:
    """Errori di un capitolo per la scheda finale: prima i ricorrenti e i gravi, quelli imparati in fondo."""
    ms = db.rows(con.execute("SELECT * FROM mistakes WHERE chapter_id=? AND status IN ('attivo','imparata')", (chapter_id,)))
    return sorted(ms, key=lambda m: (m["status"] == "imparata", -m["wrong"], GRAVITY.get(m["gravity"], 2), m["id"]))


# ------------------------------------------------------------------ Anki
def anki_text(ms: list[dict], exam_name: str) -> str:
    """File di testo che Anki importa da solo (File → Importa): fronte, retro, etichette, nel mazzo «Tutor AI::esame»."""
    def cell(s: str) -> str:
        return " ".join((s or "").replace('"', "'").split())      # le virgolette doppie delimitano i campi

    def tag(s: str) -> str:
        return "_".join(s.replace("·", "::").split()).replace("_::_", "::")
    deck = cell(exam_name.replace("::", " ")) or "Esame"
    head = ["#separator:tab", "#html:false", f"#deck:Tutor AI::{deck}", "#tags column:3"]
    return "\n".join(head + ["\t".join([f"{cell(m['question'])} [{cell(m['title'])}]", cell(m["answer"]),
                                        f"tutor-ai {tag(m['title'])}"]) for m in ms]) + "\n"
