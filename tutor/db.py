"""Archivio SQLite: esami (mazzi), argomenti (carte), sessioni di ripetizione."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime

from . import config

SCHEMA_VERSION = 4
SCHEMA = """
CREATE TABLE IF NOT EXISTS exams (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    exam_date TEXT,
    profile TEXT NOT NULL DEFAULT 'clinico',
    options_json TEXT NOT NULL DEFAULT '{}',
    plan_json TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chapters (
    id INTEGER PRIMARY KEY,
    exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
    order_idx INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'media',
    planned_date TEXT,          -- giorno previsto per lo studio iniziale
    note TEXT NOT NULL DEFAULT '',
    suspended INTEGER NOT NULL DEFAULT 0,
    buried_until TEXT,          -- "rimanda": nascosto fino a questa data (esclusa)
    card_json TEXT,             -- stato FSRS
    due TEXT,                   -- prossimo ripasso (NULL = mai studiato)
    reps INTEGER NOT NULL DEFAULT 0,
    lapses INTEGER NOT NULL DEFAULT 0,
    last_review TEXT,
    last_score REAL,
    created_at TEXT NOT NULL,
    pages REAL,                 -- pagine nel file originale
    page_from INTEGER,
    page_to INTEGER
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    chapter_id INTEGER NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    audio_path TEXT,
    transcript_json TEXT,
    annotated TEXT,
    metrics_json TEXT,
    evaluation_json TEXT,
    total REAL,
    voto INTEGER,
    fluency_local REAL,
    rating INTEGER
);
CREATE TABLE IF NOT EXISTS revlog (       -- registro delle review, come il revlog di Anki
    id INTEGER PRIMARY KEY,
    chapter_id INTEGER NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    session_id INTEGER,
    reviewed_at TEXT NOT NULL,
    day TEXT NOT NULL,
    rating INTEGER NOT NULL,
    kind TEXT NOT NULL,             -- Nuovo / Ripasso / Riapprendimento
    elapsed_days INTEGER,           -- giorni dalla review precedente
    scheduled_days INTEGER,         -- intervallo assegnato
    due TEXT,
    stability REAL,
    difficulty REAL,
    retrievability REAL,            -- probabilità di ricordo al momento della review
    score REAL,
    voto INTEGER,
    duration_s REAL
);
CREATE TABLE IF NOT EXISTS orals (        -- simulazioni d'esame orale (stato completo in JSON, vedi oral.py)
    id INTEGER PRIMARY KEY,
    exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'in corso',   -- in corso / finita / interrotta
    state_json TEXT NOT NULL,
    voto INTEGER,
    applied INTEGER NOT NULL DEFAULT 0          -- 1 = risultati già usati come ripassi
);
CREATE TABLE IF NOT EXISTS mistakes (     -- ripasso degli errori, vedi mistakes.py
    id INTEGER PRIMARY KEY,
    exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
    chapter_id INTEGER NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    src TEXT NOT NULL,              -- da dove viene: s12 (ripetizione), s12q0v1 (domanda), o3c7 (simulazione), a5v1
    pos INTEGER NOT NULL,
    kind TEXT NOT NULL,             -- errore / lacuna
    said TEXT NOT NULL DEFAULT '',
    correct TEXT NOT NULL,
    gravity TEXT NOT NULL DEFAULT 'lieve',
    question TEXT,
    answer TEXT,
    status TEXT NOT NULL DEFAULT 'nuovo',
    wrong INTEGER NOT NULL DEFAULT 1,
    streak INTEGER NOT NULL DEFAULT 0,
    due TEXT,
    last_seen TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (src, pos)
);
CREATE TABLE IF NOT EXISTS asked (        -- domande vere d'esame, vedi asked.py
    id INTEGER PRIMARY KEY,
    exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
    chapter_id INTEGER REFERENCES chapters(id) ON DELETE SET NULL,
    question TEXT NOT NULL,
    times INTEGER NOT NULL DEFAULT 1,
    batch TEXT,                     -- impronta del testo incollato, per non contarlo due volte
    last_json TEXT,                 -- ultima risposta a voce valutata
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sheets (       -- schede dell'ultimo giorno, vedi sheets.py
    chapter_id INTEGER PRIMARY KEY REFERENCES chapters(id) ON DELETE CASCADE,
    sheet_json TEXT NOT NULL,
    sig TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS focus (        -- sessioni di concentrazione, vedi concentrazione.py
    id INTEGER PRIMARY KEY,
    uid TEXT NOT NULL UNIQUE,
    exam_id INTEGER REFERENCES exams(id) ON DELETE SET NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    focused_s REAL NOT NULL,
    distracted_s REAL NOT NULL,
    paused_s REAL NOT NULL DEFAULT 0,
    distractions INTEGER NOT NULL DEFAULT 0,
    longest_s REAL NOT NULL DEFAULT 0,
    detail_json TEXT NOT NULL DEFAULT '{}'      -- tratti e motivi
);
CREATE TABLE IF NOT EXISTS sources (      -- PDF delle sbobine, vedi reader.py
    id INTEGER PRIMARY KEY,
    exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    sha TEXT NOT NULL,              -- nome del file in data/sbobine
    pages INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (exam_id, sha)
);
CREATE TABLE IF NOT EXISTS marks (        -- parti importanti e parti non chieste, vedi reader.py
    id TEXT PRIMARY KEY,
    source_id INTEGER REFERENCES sources(id) ON DELETE CASCADE,     -- segno sul PDF: file e pagina
    chapter_id INTEGER REFERENCES chapters(id) ON DELETE CASCADE,   -- segno sul testo del capitolo
    page INTEGER,
    kind TEXT NOT NULL,
    start INTEGER NOT NULL,
    stop INTEGER NOT NULL,
    text TEXT NOT NULL,
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS splits (  -- cambi di argomento trovati da DeepSeek nei tratti senza titoli, vedi sezioni.py
    chapter_id INTEGER PRIMARY KEY REFERENCES chapters(id) ON DELETE CASCADE,
    sig TEXT NOT NULL,              -- impronta del testo dell'argomento
    cuts_json TEXT NOT NULL         -- [[posizione, titolo], …]
);
CREATE TABLE IF NOT EXISTS checkpoints (  -- sezioni ripetute mentre si studia, vedi checkpoint.py
    id INTEGER PRIMARY KEY,
    chapter_id INTEGER NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    start INTEGER NOT NULL,
    stop INTEGER NOT NULL,
    sig TEXT NOT NULL,              -- impronta del testo della sezione
    mode TEXT NOT NULL,             -- deepseek / da solo / saltata
    heard TEXT NOT NULL DEFAULT '',
    comment TEXT NOT NULL DEFAULT '',
    points_json TEXT NOT NULL DEFAULT '[]',
    seen INTEGER NOT NULL DEFAULT 0,    -- 1 = riletta, si può andare avanti
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS revlog_archive (   -- review degli esami eliminati, per memoria.py
    id INTEGER PRIMARY KEY,
    chapter_id INTEGER NOT NULL,
    day TEXT NOT NULL,
    rating INTEGER NOT NULL,
    kind TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS revlog_ch ON revlog(chapter_id, reviewed_at);
"""

DEFAULT_OPTIONS = {
    "attivo": True,                # spento: l'esame resta salvato ma esce da menu, piani, carichi e statistiche (adapt.set_active)
    "nuovi_al_giorno": 2,          # argomenti nuovi in un giorno normale: conta se il piano non si regola sulle ore, o come tetto
    "ordine_sbobine": True,        # i capitoli nuovi si studiano nella stessa sequenza delle sbobine
    "max_ripassi_al_giorno": 15,
    "minuti_al_giorno": 180,
    "livelli_settimana": {"0": "normale", "1": "normale", "2": "normale", "3": "normale", "4": "normale",
                          "5": "normale", "6": "riposo"},   # 0 = lunedì … 6 = domenica
    "fattore_ridotto": 0.5,        # un giorno "ridotto" vale questa frazione del tempo normale
    "giorni_speciali": {},         # "AAAA-MM-GG" → normale/ridotto/riposo (festività, impegni…)
    "ritenzione_desiderata": 0.9,
    "intervallo_massimo": 180,
    "fuzz": True,
    "valutazione_automatica": False,  # applica subito il tasto suggerito
    "nascondi_sbobina_nei_ripassi": True,
    "indicazioni_piano": "",       # istruzioni personali aggiunte al prompt quando DeepSeek crea il piano
    "priorita_nel_piano": False,   # se vero le priorità decidono ordine dei nuovi e frequenza dei ripassi (adapt.weigh)
    "tetto_argomenti": True,       # con il carico equilibrato: falso = decidono solo le ore, senza un massimo di argomenti
    "limita_per_tempo": False,     # se vero il piano rispetta anche i minuti al giorno (altrimenti solo il numero di argomenti): «Carico equilibrato»
}


def connect(path=None) -> sqlite3.Connection:
    path = path or config.DB_PATH
    con = sqlite3.connect(path, check_same_thread=False)
    con.row_factory = sqlite3.Row
    ver = con.execute("PRAGMA user_version").fetchone()[0]
    if ver < 2 and con.execute(
            "SELECT 1 FROM sqlite_master WHERE name='chapters'").fetchone():
        # archivio della prima versione: lo mettiamo da parte e ripartiamo
        con.close()
        from pathlib import Path
        p = Path(path)
        p.rename(p.with_name(p.stem + "_v1_backup.db"))
        con = sqlite3.connect(path, check_same_thread=False)
        con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    if ver == 2:
        _backfill_revlog(con)
    cols = {r[1] for r in con.execute("PRAGMA table_info(chapters)")}
    for col, typ in (("pages", "REAL"), ("page_from", "INTEGER"), ("page_to", "INTEGER"), ("source_id", "INTEGER"), ("pdf_pages", "TEXT"),      # PDF e pagine del capitolo
                     ("priority_set", "INTEGER NOT NULL DEFAULT 0"), ("priority_auto", "TEXT")):     # 1 = priorità scelta a mano: nessuno la cambia da solo
        if col not in cols:
            con.execute(f"ALTER TABLE chapters ADD COLUMN {col} {typ}")
    con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    con.commit()
    return con


def _backfill_revlog(con):
    """Dalla versione 2: ricostruisce il registro dalle sessioni già valutate (senza stabilità e difficoltà)."""
    seen = set()
    for s in rows(con.execute("SELECT * FROM sessions WHERE rating IS NOT NULL ORDER BY created_at")):
        first = s["chapter_id"] not in seen
        seen.add(s["chapter_id"])
        dur = (json.loads(s["metrics_json"] or "{}") or {}).get("duration_s")
        con.execute("INSERT INTO revlog(chapter_id, session_id, reviewed_at, day, rating, kind, score, voto, duration_s) "
                    "VALUES (?,?,?,?,?,?,?,?,?)", (s["chapter_id"], s["id"], s["created_at"], s["created_at"][:10],
                                                   s["rating"], "Nuovo" if first else "Ripasso", s["total"], s["voto"], dur))


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def rows(cur) -> list[dict]:
    return [dict(r) for r in cur.fetchall()]


# ------------------------------------------------------------------ esami
def add_exam(con, name: str, exam_date: date | None, profile: str, options: dict | None = None) -> int:
    opts = {**DEFAULT_OPTIONS, **(options or {})}
    cur = con.execute("INSERT INTO exams(name, exam_date, profile, options_json, created_at) VALUES (?,?,?,?,?)",
                      (name.strip(), exam_date.isoformat() if exam_date else None, profile,
                       json.dumps(opts), now()))
    con.commit()
    return cur.lastrowid


def exams(con) -> list[dict]:
    return [_exam(r) for r in rows(con.execute("SELECT * FROM exams ORDER BY exam_date IS NULL, exam_date"))]


def enabled(con) -> list[dict]:
    """Gli esami accesi: quelli spenti restano salvati, ma non contano da nessuna parte."""
    return [e for e in exams(con) if e["options"]["attivo"]]


def exam(con, eid: int) -> dict | None:
    r = con.execute("SELECT * FROM exams WHERE id=?", (eid,)).fetchone()
    return _exam(dict(r)) if r else None


def _exam(r: dict) -> dict:
    stored = json.loads(r.pop("options_json") or "{}")
    if "livelli_settimana" not in stored and "giorni_riposo" in stored:   # opzioni della versione precedente
        rest = set(stored["giorni_riposo"])
        stored["livelli_settimana"] = {str(i): ("riposo" if i in rest else "normale") for i in range(7)}
    r["options"] = {**DEFAULT_OPTIONS, **stored}
    r["plan"] = json.loads(r.pop("plan_json")) if r.get("plan_json") else None
    r["exam_date_d"] = date.fromisoformat(r["exam_date"]) if r["exam_date"] else None
    return r


def update_exam(con, eid: int, **kw):
    if "options" in kw:
        kw["options_json"] = json.dumps(kw.pop("options"))
    if "plan" in kw:
        kw["plan_json"] = json.dumps(kw.pop("plan"), ensure_ascii=False)
    if isinstance(kw.get("exam_date"), date):
        kw["exam_date"] = kw["exam_date"].isoformat()
    sets = ", ".join(f"{k}=?" for k in kw)
    con.execute(f"UPDATE exams SET {sets} WHERE id=?", (*kw.values(), eid))
    con.commit()


def clear_plan(con, eid: int, reset_progress: bool = False):
    """Cancella il piano di studio (date, priorità, note). Con reset_progress azzera anche i ripassi
    e lo storico delle ripetizioni, lasciando solo gli argomenti."""
    con.execute("UPDATE exams SET plan_json=NULL WHERE id=?", (eid,))
    if (ex := exam(con, eid)) and (ex["options"].get("combinato") or ex["options"].get("ritmo_prima")):      # esce dal piano combinato
        update_exam(con, eid, options=dict(ex["options"], combinato=None, ritmo_prima=None))
    con.execute("UPDATE chapters SET planned_date=NULL, priority='media', priority_set=0, priority_auto=NULL, note='' WHERE exam_id=?", (eid,))
    if reset_progress:
        con.execute("UPDATE chapters SET card_json=NULL, due=NULL, reps=0, lapses=0, last_review=NULL, "
                    "last_score=NULL, buried_until=NULL, suspended=0 WHERE exam_id=?", (eid,))
        con.execute("DELETE FROM sessions WHERE chapter_id IN (SELECT id FROM chapters WHERE exam_id=?)", (eid,))
        con.execute("DELETE FROM checkpoints WHERE chapter_id IN (SELECT id FROM chapters WHERE exam_id=?)", (eid,))
        con.execute("DELETE FROM revlog WHERE chapter_id IN (SELECT id FROM chapters WHERE exam_id=?)", (eid,))
        con.execute("DELETE FROM orals WHERE exam_id=?", (eid,))
        con.execute("DELETE FROM mistakes WHERE exam_id=?", (eid,))
        con.execute("UPDATE asked SET last_json=NULL WHERE exam_id=?", (eid,))
    con.commit()


def delete_exam(con, eid: int):
    """Elimina l'esame. Delle review restano solo giorno e tasto, senza testi: servono a memoria.py per i tuoi parametri."""
    con.execute("INSERT INTO revlog_archive(chapter_id, day, rating, kind) SELECT r.chapter_id, r.day, r.rating, r.kind "
                "FROM revlog r JOIN chapters c ON c.id=r.chapter_id WHERE c.exam_id=? ORDER BY r.reviewed_at, r.id", (eid,))
    con.execute("DELETE FROM exams WHERE id=?", (eid,))
    con.commit()


# ------------------------------------------------------------------ argomenti
def add_chapter(con, exam_id: int, title: str, text: str, order_idx: int = 0, pages: float | None = None,
                page_from: int | None = None, page_to: int | None = None) -> int:
    cur = con.execute("INSERT INTO chapters(exam_id, order_idx, title, text, created_at, pages, page_from, page_to) "
                      "VALUES (?,?,?,?,?,?,?,?)", (exam_id, order_idx, title.strip() or "Senza titolo", text.strip(),
                                                   now(), pages, page_from, page_to))
    con.commit()
    return cur.lastrowid


def chapters(con, exam_id: int) -> list[dict]:
    return rows(con.execute("SELECT * FROM chapters WHERE exam_id=? ORDER BY order_idx, id", (exam_id,)))


def chapter(con, cid: int) -> dict | None:
    r = con.execute("SELECT * FROM chapters WHERE id=?", (cid,)).fetchone()
    return dict(r) if r else None


def update_chapter(con, cid: int, **kw):
    sets = ", ".join(f"{k}=?" for k in kw)
    con.execute(f"UPDATE chapters SET {sets} WHERE id=?", (*kw.values(), cid))
    con.commit()


def delete_chapter(con, cid: int):
    con.execute("DELETE FROM chapters WHERE id=?", (cid,))
    con.commit()


def reset_chapter(con, cid: int):
    """Come "Dimentica" in Anki: torna nuovo."""
    con.execute("DELETE FROM checkpoints WHERE chapter_id=?", (cid,))
    update_chapter(con, cid, card_json=None, due=None, reps=0, lapses=0, last_review=None, last_score=None)


def due_load(con, exam_id: int) -> dict[date, int]:
    out = {}
    for r in con.execute("SELECT due, COUNT(*) n FROM chapters WHERE exam_id=? AND due IS NOT NULL "
                         "AND suspended=0 GROUP BY due", (exam_id,)):
        out[date.fromisoformat(r["due"])] = r["n"]
    return out


def queue(con, exam_id: int, opts: dict, today: date | None = None) -> dict:
    """Coda di oggi come in Anki: ripassi scaduti + nuovi previsti dal piano, con i limiti giornalieri."""
    day = today or date.today()
    t = day.isoformat()
    from . import agenda
    f = agenda.factor(day, opts)
    if f == 0:
        return {"ripassi": [], "ripassi_oltre_limite": 0, "nuovi": [], "riposo": True}
    base = "FROM chapters WHERE exam_id=? AND suspended=0 AND (buried_until IS NULL OR buried_until<=?)"
    rank = "CASE priority WHEN 'alta' THEN 0 WHEN 'media' THEN 1 ELSE 2 END"
    prio = bool(opts.get("priorita_nel_piano"))      # se contano, oltre il limite slittano i meno importanti
    reviews = rows(con.execute(f"SELECT * {base} AND due IS NOT NULL AND due<=? ORDER BY "
                               + (f"{rank}, due" if prio else f"due, {rank}"), (exam_id, t, t)))
    new_today = _new_studied_on(con, exam_id, t)
    planned_today = con.execute("SELECT COUNT(*) FROM chapters WHERE exam_id=? AND suspended=0 "
                                "AND planned_date=?", (exam_id, t)).fetchone()[0]
    new_left = max(0, max(int(opts["nuovi_al_giorno"]), planned_today) - new_today)
    new = rows(con.execute(f"SELECT * {base} AND due IS NULL AND (planned_date IS NULL OR planned_date<=?) "
                           f"ORDER BY planned_date IS NULL, planned_date, {rank + ', ' if prio else ''}order_idx LIMIT ?",
                           (exam_id, t, t, new_left)))
    rev_cap = max(1, round(int(opts["max_ripassi_al_giorno"]) * f))
    return {"ripassi": reviews[:rev_cap], "ripassi_oltre_limite": max(0, len(reviews) - rev_cap), "nuovi": new,
            "riposo": False, "ridotto": f < 1}


def _new_studied_on(con, exam_id: int, day: str) -> int:
    """Argomenti la cui PRIMA sessione valutata è avvenuta in quel giorno."""
    return con.execute(
        "SELECT COUNT(*) FROM (SELECT s.chapter_id, MIN(s.created_at) first FROM sessions s "
        "JOIN chapters c ON c.id=s.chapter_id WHERE c.exam_id=? AND s.rating IS NOT NULL "
        "GROUP BY s.chapter_id) WHERE date(first)=?", (exam_id, day)).fetchone()[0]


# ------------------------------------------------------------------ sessioni
def add_session(con, cid: int, audio_path: str, transcript: dict, annotated: str,
                metrics: dict, evaluation: dict) -> int:
    cur = con.execute(
        "INSERT INTO sessions(chapter_id, created_at, audio_path, transcript_json, annotated, "
        "metrics_json, evaluation_json, total, voto, fluency_local) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (cid, now(), audio_path, json.dumps(transcript, ensure_ascii=False), annotated,
         json.dumps(metrics, ensure_ascii=False), json.dumps(evaluation, ensure_ascii=False),
         evaluation.get("totale"), evaluation.get("esito", {}).get("voto"), metrics.get("fluency_score")))
    con.commit()
    return cur.lastrowid


def apply_rating(con, session_id: int | None, cid: int, rating: int, card_json: str, due: date,
                 score: float | None, today: date | None = None):
    ch = chapter(con, cid)
    day = today or date.today()
    update_chapter(con, cid, card_json=card_json, due=due.isoformat(), reps=ch["reps"] + 1,
                   lapses=ch["lapses"] + (1 if rating == 1 and ch["reps"] > 0 else 0),
                   last_review=day.isoformat(), buried_until=None,
                   last_score=score if score is not None else ch["last_score"])
    if session_id:
        con.execute("UPDATE sessions SET rating=? WHERE id=?", (rating, session_id))
    log_review(con, ch, session_id, rating, card_json, due, score, day)
    con.commit()


def log_review(con, ch: dict, session_id, rating: int, card_json: str, due: date, score, day: date):
    from fsrs import Card
    from .memoria import r_at
    old = Card.from_json(ch["card_json"]) if ch["card_json"] else None
    new = Card.from_json(card_json)
    last = date.fromisoformat(ch["last_review"]) if ch["last_review"] else None
    elapsed = (day - last).days if last else None
    r = None
    if old is not None and old.stability:
        r = r_at(old.stability, elapsed or 0)
    prev = con.execute("SELECT rating FROM revlog WHERE chapter_id=? ORDER BY reviewed_at DESC, id DESC LIMIT 1",
                       (ch["id"],)).fetchone()
    kind = "Nuovo" if ch["reps"] == 0 or old is None else ("Riapprendimento" if prev and prev["rating"] == 1 else "Ripasso")
    voto = dur = None
    if session_id:
        s = con.execute("SELECT voto, metrics_json FROM sessions WHERE id=?", (session_id,)).fetchone()
        if s:
            voto = s["voto"]
            dur = (json.loads(s["metrics_json"] or "{}") or {}).get("duration_s")
    con.execute("INSERT INTO revlog(chapter_id, session_id, reviewed_at, day, rating, kind, elapsed_days, scheduled_days, "
                "due, stability, difficulty, retrievability, score, voto, duration_s) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ch["id"], session_id, now(), day.isoformat(), rating, kind, elapsed, (due - day).days, due.isoformat(),
                 new.stability, new.difficulty, r, score, voto, dur))


def revlog(con, cid: int | None = None, exam_id: int | None = None) -> list[dict]:
    if cid is not None:
        return rows(con.execute("SELECT * FROM revlog WHERE chapter_id=? ORDER BY reviewed_at, id", (cid,)))
    return rows(con.execute("SELECT r.* FROM revlog r JOIN chapters c ON c.id=r.chapter_id WHERE c.exam_id=? "
                            "ORDER BY r.reviewed_at, r.id", (exam_id,)))


def sessions(con, cid: int | None = None, exam_id: int | None = None) -> list[dict]:
    q = "SELECT s.*, c.title, c.exam_id FROM sessions s JOIN chapters c ON c.id=s.chapter_id"
    if cid is not None:
        return rows(con.execute(q + " WHERE s.chapter_id=? ORDER BY s.created_at", (cid,)))
    if exam_id is not None:
        return rows(con.execute(q + " WHERE c.exam_id=? ORDER BY s.created_at", (exam_id,)))
    return rows(con.execute(q + " ORDER BY s.created_at"))


def update_session_evaluation(con, sid: int, evaluation: dict):
    con.execute("UPDATE sessions SET evaluation_json=? WHERE id=?", (json.dumps(evaluation, ensure_ascii=False), sid))
    con.commit()


# ------------------------------------------------------------------ simulazioni d'esame orale
def add_oral(con, exam_id: int, state: dict) -> int:
    cur = con.execute("INSERT INTO orals(exam_id, created_at, state_json) VALUES (?,?,?)",
                      (exam_id, now(), json.dumps(state, ensure_ascii=False)))
    con.commit()
    return cur.lastrowid


def orals(con, exam_id: int) -> list[dict]:
    """Dalla più recente; lo stato è già decodificato in "state"."""
    return [dict(r, state=json.loads(r.pop("state_json")))
            for r in rows(con.execute("SELECT * FROM orals WHERE exam_id=? ORDER BY id DESC", (exam_id,)))]


def update_oral(con, oid: int, state: dict | None = None, **kw):
    if state is not None:
        kw["state_json"] = json.dumps(state, ensure_ascii=False)
    sets = ", ".join(f"{k}=?" for k in kw)
    con.execute(f"UPDATE orals SET {sets} WHERE id=?", (*kw.values(), oid))
    con.commit()
