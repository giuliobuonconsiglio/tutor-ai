"""Checkpoint mentre si studia in «Leggi»: leggi una sezione, il testo si copre, ripeti ciò che ricordi, controlla che cosa manca.

Metodo «leggi, ripeti, rivedi» (McDaniel, Howard ed Einstein, 2009). Le sezioni non sono fissate prima: ognuna parte dove finisce l'ultima
fatta, così si può cambiare la lunghezza a metà argomento. Le parti segnate «non chiesto» non arrivano a DeepSeek e non contano; una sezione che è
quasi tutta così si salta da sola. A fine argomento tornano solo i punti mancati. Niente di questo è un ripasso: voti, FSRS ed errori non cambiano.
"""
from __future__ import annotations

import hashlib
import json
import re

from . import db, deepseek, planner, reader

DEFAULTS = {"attivi": True, "pagine": 2.0, "deepseek": True}
SIZES = (0.5, 1.0, 2.0, 3.0, 4.0)
MAX_POINTS = 5
SKIPPED = 0.9               # sezione segnata «non chiesto» oltre questa quota: si salta


def options() -> dict:
    return {**DEFAULTS, **(deepseek.setting("checkpoint") or {})}


def save_options(**kw):
    deepseek.set_setting("checkpoint", {**options(), **kw})


# ------------------------------------------------------------------ sezioni
_BULLET = re.compile(r"[-–*•▪●○]|\d+[.)]\s|[a-z][.)]\s")


def section_words(ch: dict, pages: float) -> int:
    return max(60, round(pages * planner.words(ch["text"]) / max(planner.page_count(ch), 0.1)))


def cut(text: str, start: int, size: int) -> int:
    """Fine della sezione che comincia a start: il confine di paragrafo più vicino a size parole, meglio se prima di un titolo."""
    rest = [(m.start(), m.end()) for m in re.finditer(r"\S+", text[start:])]
    if len(rest) <= 1.5 * size:
        return len(text)
    lines, n = [], 0
    for m in re.finditer(r"[^\n]*\n|[^\n]+", text[start:]):
        lines.append((m.start(), n, m.group().strip()))
        n += len(m.group().split())
    best, cost, last = None, 9.0, ""
    for i, (at, before, line) in enumerate(lines):
        far = abs(before - size) / size
        if line and last and far <= 0.45:
            title = len(line) < 70 and line[0].isupper() and line[-1] not in ".;,:" and last[-1] in ".:;!?)" and not _BULLET.match(line)
            closed = last[-1] in ".!?" and not line[0].islower()
            table = line[0] == "|" == last[0]
            c = far + (0 if title else 0.35 if closed and not _BULLET.match(line) else 0.6 if closed or _BULLET.match(line) else 1) + (2 if table else 0)
            if c < cost:
                best, cost = at, c
        last = line or last
    if best is None or cost >= 1:                # nessun paragrafo lì vicino: fine di una frase, o almeno di una parola
        dots = [k for k in range(int(size * 0.7), min(int(size * 1.3), len(rest) - 1)) if text[start + rest[k][1] - 1] in ".!?"]
        k = min(dots, key=lambda k: abs(k - size)) if dots else size - 1
        if best is None or dots:
            best = rest[k + 1][0]
    return start + best


def _sig(text: str) -> str:
    return hashlib.sha256(reader.norm(text)[0].encode()).hexdigest()[:16]


def rows(con, ch: dict) -> list[dict]:
    """Sezioni già fatte, in ordine. Dopo una modifica al testo valgono solo quelle rimaste uguali."""
    out = []
    for r in db.rows(con.execute("SELECT * FROM checkpoints WHERE chapter_id=? ORDER BY start, id", (ch["id"],))):
        if r["stop"] > len(ch["text"]) or _sig(ch["text"][r["start"]:r["stop"]]) != r["sig"]:
            break
        out.append(dict(r, points=json.loads(r["points_json"])))
    return out


def _quota(runs: list, text: str, a: int, b: int) -> float:
    """Parte di text[a:b] segnata «non chiesto»."""
    skipped = sum(len(text[max(a, x):min(b, y)].split()) for x, y, k in runs if k == "non_chiesto" and x < b and y > a)
    return skipped / max(len(text[a:b].split()), 1)


def sections(con, ch: dict) -> dict:
    """{"fatte": righe, "ora": (inizio, fine) o None se l'argomento è finito, "n": numero della sezione, "di": quante in tutto}"""
    done, text, (runs, _) = rows(con, ch), ch["text"], reader.runs(con, ch)
    size, at, todo = section_words(ch, options()["pagine"]), max((r["stop"] for r in done), default=0), []
    while text[at:].strip():
        end = cut(text, at, size)
        if _quota(runs, text, at, end) < SKIPPED:
            todo.append((at, end))
        at = end
    return {"fatte": done, "ora": todo[0] if todo else None, "n": len(done) + bool(todo), "di": len(done) + len(todo)}


# ------------------------------------------------------------------ DeepSeek
SYSTEM = """Sei il tutor di uno studente di Medicina che prepara un esame orale in italiano. Ha appena letto una sezione della sbobina, l'ha coperta e
ha ripetuto a memoria ciò che ricordava. Confronta la ripetizione SOLO con quella sezione e digli in breve che cosa gli è sfuggito.

- "mancano": al massimo {n} punti, dal più importante. Solo concetti che all'orale contano (definizioni, meccanismi, criteri, valori, diagnosi,
  terapia): non i dettagli marginali, né gli esempi, né ciò che ha detto con parole sue o in altro ordine. Se ha detto tutto l'essenziale, lista vuota.
- "errori": ciò che contraddice la sezione. Quello che aggiunge e nella sezione non c'è non è un errore.
- La ripetizione può essere trascritta a macchina: un termine storpiato ma riconoscibile è giusto.
- "citazione": 6-25 parole consecutive copiate ESATTAMENTE dalla sezione, nel punto in cui si trova quel concetto.
- "domanda": breve, fa tornare in mente il punto senza contenerne la risposta.
- Niente voti, niente giudizi generici.{notes}

Rispondi SOLO con un oggetto json:
{{"mancano": [{{"punto": "...", "citazione": "...", "domanda": "..."}}],
 "errori": [{{"detto": "...", "corretto": "...", "citazione": "...", "domanda": "..."}}],
 "commento": "una frase concreta"}}"""
CUT_NOTE = "\n- Al posto di […] c'erano parti che all'esame non chiedono e che lo studente salta apposta: non nominarle e non dire che mancano."
KEY_NOTE = ("\n- Tra [[IMPORTANTE]] e [[/IMPORTANTE]] ci sono parti che lo studente ha segnato come importanti: se ne manca una, va per prima. "
            "Non copiare questi segni.")

FINAL = """Sei il tutor di uno studente di Medicina. Mentre studiava ha dimenticato o sbagliato alcuni punti; adesso, a testo coperto, ha risposto a tutti
insieme, in un discorso unico e in qualsiasi ordine. Per ogni punto numerato di' se ora lo sa: true se ne dice l'essenziale, anche con parole sue;
false se manca, è vago o è sbagliato. La risposta può essere trascritta a macchina: un termine storpiato ma riconoscibile è giusto.
"nota": solo se false, al massimo 15 parole su che cosa manca.
Rispondi SOLO con un oggetto json: {"punti": [{"n": 1, "sa": true, "nota": ""}]}"""


def _section_text(ch: dict, runs: list, a: int, b: int) -> tuple[str, str]:
    """Testo della sezione senza le parti non chieste, e le regole che servono."""
    text, inside = ch["text"][a:b], [(max(x, a) - a, min(y, b) - a, k) for x, y, k in runs if x < b and y > a]
    kinds = {k for _, _, k in inside}
    note = (CUT_NOTE if "non_chiesto" in kinds else "") + (KEY_NOTE if "importante" in kinds else "")
    return reader._wrap(text, inside, lambda k, t: "[…]" if k == "non_chiesto" else f"[[IMPORTANTE]]{t}[[/IMPORTANTE]]"), note


def locate(ch: dict, a: int, b: int, quote: str) -> tuple[int, int] | None:
    """Dove sta la citazione dentro text[a:b]: (inizio, fine) nel capitolo."""
    t, where = reader.norm(ch["text"][a:b])
    q = reader.norm(re.sub(r"\[\[/?IMPORTANTE\]\]|\[…\]", " ", quote or ""))[0]
    hits = reader._find(t, q, 0, len(t), 0) if len(q) >= 8 else []
    if not hits:
        return None
    x, y = max(hits, key=lambda h: h[1] - h[0])
    return a + where[x], a + where[y - 1] + 1


def _point(ch: dict, a: int, b: int, kind: str, p: dict) -> dict:
    s = lambda k: str(p.get(k) or "").strip()
    at = locate(ch, a, b, s("citazione"))
    return {"tipo": kind, "punto": s("corretto") if kind == "errore" else s("punto"), "detto": s("detto"), "domanda": s("domanda"),
            "start": at and at[0], "end": at and at[1], "sa": None}


def _same(p: dict, q: dict) -> bool:
    """I due punti citano (quasi) lo stesso passaggio."""
    if p["start"] is None or q["start"] is None:
        return False
    common = min(p["end"], q["end"]) - max(p["start"], q["start"])
    return common >= 0.8 * max(p["end"] - p["start"], q["end"] - q["start"])


def check(con, ch: dict, a: int, b: int, heard: str, cli=None) -> dict:
    """Confronta la ripetizione con la sezione: {"punti": [...], "commento"}"""
    runs, _ = reader.runs(con, ch)
    text, notes = _section_text(ch, runs, a, b)

    def valid(d: dict) -> dict:
        lost, wrong = d["mancano"], d.get("errori") or []
        if not (isinstance(lost, list) and isinstance(wrong, list)):
            raise ValueError("«mancano» ed «errori» devono essere elenchi")
        points = [_point(ch, a, b, "errore", p) for p in wrong if isinstance(p, dict)]
        for p in [_point(ch, a, b, "manca", p) for p in lost[:MAX_POINTS] if isinstance(p, dict)]:
            if not any(_same(p, e) for e in points if e["tipo"] == "errore"):        # un errore a volte torna anche tra i mancati
                points.append(p)
        return {"punti": [p for p in points if p["punto"]], "commento": str(d.get("commento") or "").strip()}
    return deepseek.json_call(SYSTEM.format(n=MAX_POINTS, notes=notes),
                              f"Argomento: {ch['title']}\n\n<<<SEZIONE\n{text}\nSEZIONE>>>\n\n<<<RIPETIZIONE\n{heard}\nRIPETIZIONE>>>\n\nRispondi in json.",
                              valid, cli=cli, max_tokens=3000, thinking=False, purpose="checkpoint", detail=ch["title"])


def recheck(ch: dict, points: list[dict], heard: str, cli=None) -> list[dict]:
    """Punti mancati ridetti tutti insieme: [{"sa": bool, "nota": str}] nello stesso ordine."""
    def valid(d: dict) -> dict:
        got = {int(p["n"]): p for p in d["punti"]}
        if missing := [n for n in range(1, len(points) + 1) if n not in got]:
            raise ValueError(f"mancano i punti {missing}")
        return {"punti": [{"sa": got[n]["sa"] is True, "nota": str(got[n].get("nota") or "").strip()} for n in range(1, len(points) + 1)]}
    listed = "\n".join(f"{n}. {cue(ch, p)} → {passage(ch, p) or p['punto']}" for n, p in enumerate(points, 1))
    return deepseek.json_call(FINAL, f"Argomento: {ch['title']}\n\nPunti e risposta giusta:\n{listed}\n\n<<<RISPOSTA\n{heard}\nRISPOSTA>>>\n\nRispondi in json.",
                              valid, cli=cli, max_tokens=3000, thinking=False, purpose="checkpoint", detail=ch["title"] + " · punti mancati")["punti"]


# ------------------------------------------------------------------ punti mancati
def passage(ch: dict, p: dict) -> str:
    return " ".join(ch["text"][p["start"]:p["end"]].split()) if p.get("start") is not None else ""


def cue(ch: dict, p: dict) -> str:
    """La domanda del punto; per quelli segnati a mano le prime parole del passaggio."""
    if p["domanda"]:
        return p["domanda"]
    words = (passage(ch, p) or p["punto"]).split()
    return "Come continua: «" + " ".join(words[:max(2, min(6, len(words) // 3))]) + "…»"


def save(con, ch: dict, a: int, b: int, mode: str, heard: str = "", points: list[dict] = (), comment: str = "", seen: bool = False) -> int:
    """mode: «deepseek», «da solo» o «saltata»."""
    con.execute("DELETE FROM checkpoints WHERE chapter_id=? AND stop>?", (ch["id"], a))      # rifatta, o rimasta da un testo diverso
    cur = con.execute("INSERT INTO checkpoints(chapter_id, start, stop, sig, mode, heard, comment, points_json, seen, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (ch["id"], a, b, _sig(ch["text"][a:b]), mode, heard, comment, json.dumps(list(points), ensure_ascii=False), int(seen), db.now()))
    con.commit()
    return cur.lastrowid


def set_points(con, row_id: int, points: list[dict]):
    con.execute("UPDATE checkpoints SET points_json=? WHERE id=?", (json.dumps(points, ensure_ascii=False), row_id))
    con.commit()


def set_seen(con, row_id: int):
    con.execute("UPDATE checkpoints SET seen=1 WHERE id=?", (row_id,))
    con.commit()


def add_missed(con, ch: dict, row: dict, texts: list[str]):
    """Passaggi che chi studia ha segnato da sé come mancati."""
    points = row["points"]
    for t in texts:
        if (at := locate(ch, row["start"], row["stop"], t)) and not any(p["start"] is not None and p["start"] < at[1] and p["end"] > at[0] for p in points):
            points.append({"tipo": "manca", "punto": " ".join(ch["text"][at[0]:at[1]].split()), "detto": "", "domanda": "", "start": at[0], "end": at[1], "sa": None})
    set_points(con, row["id"], points)


def visible(con, ch: dict, row: dict) -> list[tuple[int, dict]]:
    """(posizione, punto) della sezione, senza quelli finiti in una parte segnata dopo come non chiesta."""
    runs, _ = reader.runs(con, ch)
    return [(i, p) for i, p in enumerate(row["points"]) if p["start"] is None or _quota(runs, ch["text"], p["start"], p["end"]) < 0.5]


def missed(con, ch: dict, done: list[dict]) -> list[dict]:
    """Punti ancora da recuperare, con riga e posizione da cui vengono."""
    return [dict(p, riga=r["id"], pos=i) for r in done for i, p in visible(con, ch, r) if not p["sa"]]


def answer(con, ch: dict, points: list[dict], results: list[dict]):
    """Segna l'esito dei punti rifatti a fine argomento."""
    by = {r["id"]: r["points"] for r in rows(con, ch)}
    for p, res in zip(points, results):
        if p["riga"] in by:
            by[p["riga"]][p["pos"]].update(sa=bool(res["sa"]), nota=res.get("nota", ""))
    for rid in {p["riga"] for p in points} & set(by):
        set_points(con, rid, by[rid])


def restart(con, cid: int):
    con.execute("DELETE FROM checkpoints WHERE chapter_id=?", (cid,))
    con.commit()
