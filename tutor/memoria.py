"""Ripassi adattati alla memoria di chi studia: i 21 parametri di FSRS calcolati dallo storico delle review.

Usa l'ottimizzatore incluso in py-fsrs (licenza MIT), lo stesso pacchetto che già fissa i ripassi. Gli serve torch: sui Mac
c'è già, perché lo porta mlx-whisper; su Windows no, e lì restano i parametri standard.

Prudenza prima di tutto:
- sotto MIN_REVIEWS ripassi utili (fatti almeno un giorno dopo il precedente) non si calcola nulla;
- i parametri nuovi si accettano solo se prevedono meglio di quelli standard su argomenti che il calcolo non ha visto;
- niente cambi con un esame nei prossimi EXAM_GUARD giorni;
- le date dei ripassi già fissate non si spostano: i parametri contano dalla ripetizione successiva.
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime, time, timedelta, timezone
from importlib.util import find_spec

from fsrs import Card, Rating, ReviewLog, Scheduler
from fsrs.scheduler import DEFAULT_PARAMETERS

from . import config, db

TRAIN_MIN = 512      # sotto questa soglia l'ottimizzatore di py-fsrs restituisce i parametri standard
MIN_REVIEWS = 640    # TRAIN_MIN per imparare + un quinto degli argomenti tenuto da parte per la verifica
EXAM_GUARD = 30
MAX_SEQ = 64         # l'ottimizzatore usa solo le prime 64 review di ogni argomento

_cache: tuple | None = None


# ------------------------------------------------------------------ parametri in uso
def _file():
    return config.DATA_DIR / "memoria.json"


def saved() -> dict | None:
    """Parametri personali attivi, con data e numero di ripassi del calcolo. None = parametri standard."""
    global _cache
    f = _file()
    try:
        st = f.stat()
    except OSError:
        return None
    sig = (str(f), st.st_mtime_ns, st.st_size)
    if _cache is None or _cache[0] != sig:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            Scheduler(parameters=d["parametri"])        # controlla numero e limiti
        except (OSError, ValueError, KeyError, TypeError):
            d = None
        _cache = (sig, d)
    return _cache[1]


def params() -> tuple[float, ...]:
    s = saved()
    return tuple(s["parametri"]) if s else DEFAULT_PARAMETERS


def r_at(stability: float, days: float) -> float:
    """Probabilità di ricordo dopo days giorni."""
    s = Scheduler(parameters=params())
    return (1 + s._FACTOR * max(days, 0) / stability) ** s._DECAY


# ------------------------------------------------------------------ storico
def _split(log: list[dict]) -> list[list[tuple[date, int]]]:
    """Storie di un argomento: ne comincia una nuova ogni volta che torna nuovo («Dimentica»)."""
    out = []
    for r in log:
        if not out or r["kind"] == "Nuovo":
            out.append([])
        out[-1].append((date.fromisoformat(r["day"]), r["rating"]))
    return out


def histories(con) -> list[list[tuple[date, int]]]:
    """Le storie di tutti gli argomenti di tutti gli esami, anche di quelli eliminati (vedi db.delete_exam)."""
    by: dict = {}
    for r in db.rows(con.execute("SELECT 'c' || chapter_id AS k, day, rating, kind FROM revlog ORDER BY reviewed_at, id")):
        by.setdefault(r["k"], []).append(r)
    for r in db.rows(con.execute("SELECT 'a' || chapter_id AS k, day, rating, kind FROM revlog_archive ORDER BY id")):
        by.setdefault(r["k"], []).append(r)
    return [h for log in by.values() for h in _split(log)]


def useful(hist: list[list[tuple[date, int]]]) -> int:
    """Ripassi da cui si impara: quelli fatti almeno un giorno dopo il precedente."""
    return sum((b[0] - a[0]).days > 0 for h in hist for a, b in zip(h[:MAX_SEQ], h[1:MAX_SEQ]))


def free_from(exam_days: list[date | None], today: date) -> date:
    """Primo giorno senza esami nei EXAM_GUARD giorni successivi (oggi stesso, se non ce ne sono)."""
    d = today
    while near := [e for e in exam_days if e and d <= e <= d + timedelta(days=EXAM_GUARD)]:
        d = max(near) + timedelta(days=1)
    return d


def available() -> bool:
    """Su questo computer c'è quello che serve all'ottimizzatore?"""
    return all(find_spec(m) for m in ("torch", "pandas", "tqdm"))


# ------------------------------------------------------------------ calcolo
def _dt(d: date) -> datetime:
    return datetime.combine(d, time(12), tzinfo=timezone.utc)


def _optimize(hist) -> list[float]:
    from fsrs import Optimizer
    logs = [ReviewLog(card_id=i, rating=Rating(r), review_datetime=_dt(d), review_duration=None)
            for i, h in enumerate(hist, 1) for d, r in h]
    return Optimizer(logs).compute_optimal_parameters()


def error(parameters, hist) -> float:
    """Errore medio delle previsioni di ricordo (log loss): più basso è meglio."""
    s = Scheduler(parameters=parameters, learning_steps=(), relearning_steps=(), enable_fuzzing=False)
    tot = n = 0
    for h in hist:
        card = Card(card_id=1)
        for d, r in h[:MAX_SEQ]:
            if card.last_review and (_dt(d) - card.last_review).days > 0:
                p = min(max(s.get_card_retrievability(card, _dt(d)), 1e-6), 1 - 1e-6)
                tot -= math.log(p if r > 1 else 1 - p)
                n += 1
            card, _ = s.review_card(card, Rating(r), _dt(d))
    return tot / n if n else 0.0


def _holdout(hist) -> tuple[list, list]:
    """(per imparare, per verificare): circa un quinto dei ripassi da parte, sparsi, lasciandone almeno TRAIN_MIN."""
    total = useful(hist)
    room = min(total - TRAIN_MIN, total // 5)
    train, test, used = [], [], 0
    for i, h in enumerate(hist):
        n = useful([h])
        if i % 4 == 0 and n and used + n <= room:
            test.append(h)
            used += n
        else:
            train.append(h)
    return train, test


def compute(con, today: date) -> dict:
    """Calcola i parametri personali senza attivarli. "migliori" dice se conviene usarli."""
    hist = histories(con)
    n = useful(hist)
    if n < MIN_REVIEWS:
        raise ValueError(f"Servono almeno {MIN_REVIEWS} ripassi utili: ora sono {n}.")
    train, test = _holdout(hist)
    old, new = error(DEFAULT_PARAMETERS, test), error(_optimize(train), test)
    better = new < old
    return {"parametri": _optimize(hist) if better else list(DEFAULT_PARAMETERS), "migliori": better, "ripassi": n,
            "giorno": today.isoformat(), "errore_standard": old, "errore_tuo": new}


# ------------------------------------------------------------------ attivazione
def _restate(con, parameters):
    """Ricalcola stabilità e difficoltà degli argomenti già studiati. Le date dei ripassi non cambiano."""
    s = Scheduler(parameters=parameters, learning_steps=(), relearning_steps=(), enable_fuzzing=False)
    for ch in db.rows(con.execute("SELECT id, card_json, reps, last_review FROM chapters WHERE card_json IS NOT NULL")):
        h = (_split(db.revlog(con, ch["id"])) or [[]])[-1]
        if len(h) != ch["reps"] or not h or h[-1][0].isoformat() != ch["last_review"]:
            continue                    # storico incompleto: la carta resta com'è
        new = Card(card_id=1)
        for d, r in h:
            new, _ = s.review_card(new, Rating(r), _dt(d))
        card = Card.from_json(ch["card_json"])
        card.stability, card.difficulty = new.stability, new.difficulty
        con.execute("UPDATE chapters SET card_json=? WHERE id=?", (card.to_json(), ch["id"]))


def activate(con, result: dict):
    Scheduler(parameters=result["parametri"])
    f = _file()
    tmp = f.with_name("memoria.nuovo.json")
    tmp.write_text(json.dumps(result), encoding="utf-8")
    with con:
        _restate(con, result["parametri"])
    tmp.replace(f)


def deactivate(con):
    """Torna ai parametri standard."""
    with con:
        _restate(con, DEFAULT_PARAMETERS)
    _file().unlink(missing_ok=True)
