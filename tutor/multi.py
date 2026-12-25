"""Più esami vicini: carico complessivo e piano combinato.

Confronta diversi modi di dividere il tempo tra gli esami simulando, giorno per giorno, studio e ripassi con FSRS:
- il tempo al giorno è uno solo per tutti gli esami (scalato dal calendario: ridotto / riposo);
- prima i ripassi in scadenza (al massimo il 60% del giorno finché restano argomenti nuovi), poi gli argomenti nuovi;
- il tempo per gli argomenti nuovi si divide tra l'esame più vicino (1 - quota) e quelli successivi (quota);
- negli ultimi giorni prima di un esame si lavora solo su quello; il giorno dell'esame non si studia;
- la pesantezza della materia moltiplica i minuti di studio e di ripasso.
Per ogni quota si stima quanti argomenti saranno ricordati il giorno di ciascun esame: si consiglia la migliore.
Non usa DeepSeek.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta

from fsrs import Card, Rating, Scheduler

from . import agenda, db, memoria, planner, srs
from .simulate import DEFAULT_FIRST, DEFAULT_RECALL, _dt, _pick

HEAVINESS = {"Molto leggera": 0.6, "Leggera": 0.8, "Normale": 1.0, "Pesante": 1.5, "Molto pesante": 2.0}
SHARES = (0.0, 0.15, 0.3, 0.45, 0.6, 0.75)
REVIEW_SHARE = 0.6
FINAL_DAYS = 2
PROTECT = 0.10          # punti di ricordo che si può cedere al massimo sull'esame più vicino
DEFAULT_MINUTES = 240


@dataclass
class Topic:
    id: int
    new_min: float
    rev_min: float
    card: Card | None = None
    due: date | None = None
    pages: float = 0.0
    priority: str = "media"


@dataclass
class Exam:
    id: int
    name: str
    day: date
    topics: list[Topic]
    opts: dict = field(default_factory=dict)


def active(exams: list[dict], today: date) -> list[dict]:
    """Esami accesi con una data non ancora passata, dal più vicino."""
    return sorted((e for e in exams if e["options"]["attivo"] and e["exam_date_d"] and e["exam_date_d"] > today), key=lambda e: e["exam_date_d"])


def load_exam(con, ex: dict, weight: float | None = None, chs: list[dict] | None = None) -> Exam:
    w = float(weight if weight is not None else ex["options"].get("pesantezza", 1.0))
    chs = [c for c in (db.chapters(con, ex["id"]) if chs is None else chs) if not c["suspended"]]
    chs = planner.adapt_order(chs, ex["options"].get("ordine_sbobine", True), bool(ex["options"].get("priorita_nel_piano")))
    return Exam(ex["id"], ex["name"], ex["exam_date_d"], [
        Topic(c["id"], planner.est_minutes(c["text"]) * w, planner.review_minutes(c["text"]) * w,
              Card.from_json(c["card_json"]) if c["card_json"] else None,
              date.fromisoformat(c["due"]) if c["due"] else None, planner.page_count(c), c["priority"]) for c in chs], ex["options"])


def estimated_exam(name: str, day: date, n_topics: int, pages: float, weight: float, opts: dict) -> Exam:
    """Esame non ancora caricato: argomenti tutti uguali, ricavati dalle pagine (planner.WORDS_PER_PAGE parole l'una)."""
    text = "x " * round(pages * planner.WORDS_PER_PAGE / max(n_topics, 1))
    return Exam(-1, name, day, [Topic(-i - 1, planner.est_minutes(text) * weight, planner.review_minutes(text) * weight,
                                      pages=pages / max(n_topics, 1))
                                for i in range(n_topics)], opts)


def day_factor(d: date, exams: list[Exam]) -> float:
    """Il calendario è della persona: vale il livello più basso tra gli esami ancora da dare; il giorno d'esame è 0."""
    if any(e.day == d for e in exams):
        return 0.0
    return min((agenda.factor(d, e.opts) for e in exams if e.day > d), default=0.0)


def run(exams: list[Exam], today: date, minutes: float, share: float, final_days: int = FINAL_DAYS,
        seed: int | None = None) -> dict:
    """Una simulazione. seed=None: esiti tipici (sempre «Bene»), quindi date riproducibili: è quella usata per il piano.
    Ritorna date (id → giorno), giorni (minuti per esame), ricordo e copertura per esame."""
    rnd = random.Random(seed) if seed is not None else None
    exams = sorted(exams, key=lambda e: e.day)
    scheds = {(e.id, p): Scheduler(parameters=memoria.params(), learning_steps=(), relearning_steps=(),
                                   desired_retention=float(srs.for_priority(e.opts, p).get("ritenzione_desiderata", 0.9)),
                                   maximum_interval=int(e.opts.get("intervallo_massimo", 180)), enable_fuzzing=False)
              for e in exams for p in planner.PRIORITY_RANK}
    sched = {e.id: scheds[e.id, "media"] for e in exams}
    rank = {e.id: planner.PRIORITY_RANK if e.opts.get("priorita_nel_piano") else {} for e in exams}
    decks = {e.id: [Topic(t.id, t.new_min, t.rev_min, Card.from_dict(t.card.to_dict()) if t.card else None, t.due, t.pages, t.priority)
                    for t in e.topics] for e in exams}
    dates, days, recall, covered = {}, [], {}, {}
    credit, bank = {e.id: 0.0 for e in exams}, 0.0

    def review(e: Exam, t: Topic, d: date, rating: int):
        t.card, _ = scheds.get((e.id, t.priority), sched[e.id]).review_card(t.card or Card(card_id=abs(t.id)), Rating(rating), _dt(d))
        due = d + timedelta(days=1) if rating == 1 else max(t.card.due.date(), d + timedelta(days=1))
        if due >= e.day and not agenda.final_done(d, due, e.day):   # come nell'app: un ripasso finale nell'ultima settimana
            due = max(d + timedelta(days=1), e.day - timedelta(days=1 + abs(t.id) % agenda.FINAL_WINDOW))
        t.due = due

    d = today
    while d <= exams[-1].day:
        for e in exams:
            if e.day == d:
                deck = decks[e.id]
                n = max(len(deck), 1)
                recall[e.id] = sum(sched[e.id].get_card_retrievability(t.card, _dt(d)) for t in deck if t.card) / n
                covered[e.id] = sum(1 for t in deck if t.card)
        live = [e for e in exams if e.day > d]
        cap = minutes * day_factor(d, exams)
        row = {"giorno": d, "capacità": cap, "minuti": {e.id: 0.0 for e in exams}, "nuovi": {e.id: 0 for e in exams},
               "ripassi": {e.id: 0 for e in exams}, "p_nuove": {e.id: 0.0 for e in exams},
               "p_ripasso": {e.id: 0.0 for e in exams}}
        days.append(row)
        if cap > 0:
            near = live[0]
            work = [near] if (near.day - d).days <= final_days else live
            new = {e.id: [t for t in decks[e.id] if t.card is None] for e in work}
            # 1. ripassi in scadenza, prima quelli dell'esame più vicino
            limit, used = cap * (REVIEW_SHARE if any(new.values()) else 1), 0.0
            for e in work:
                for t in sorted((t for t in decks[e.id] if t.card and t.due and t.due <= d),
                                key=lambda t: (rank[e.id].get(t.priority, 1), t.due)):
                    if used and used + t.rev_min / 2 > limit:
                        break
                    ok = rnd is None or rnd.random() < sched[e.id].get_card_retrievability(t.card, _dt(d))
                    review(e, t, d, (3 if rnd is None else _pick(DEFAULT_RECALL, rnd)) if ok else 1)
                    used += t.rev_min
                    row["minuti"][e.id] += t.rev_min
                    row["ripassi"][e.id] += 1
                    row["p_ripasso"][e.id] += t.pages
            # 2. argomenti nuovi: quota agli esami successivi, in proporzione al lavoro che resta per giorno
            todo = [e for e in work if new[e.id]]
            if todo:
                later = [e for e in todo if e is not near]
                s = 1.0 if near not in todo else (share if later else 0.0)
                need = {e.id: sum(t.new_min for t in new[e.id]) / (e.day - d).days for e in later}
                w = {e.id: s * need[e.id] / sum(need.values()) for e in later}
                w[near.id] = 1 - s
                todo = [e for e in todo if w[e.id] > 0]
                free = max(cap - used, 0) + bank       # un argomento lungo può sforare: si recupera il giorno dopo
                for e in todo:
                    credit[e.id] += max(cap - used, 0) * w[e.id]
                while todo:
                    e = max(todo, key=lambda e: credit[e.id])
                    t = new[e.id][0]
                    if t.new_min / 2 > free:
                        break
                    new[e.id].pop(0)
                    review(e, t, d, 3 if rnd is None else _pick(DEFAULT_FIRST, rnd))
                    dates[t.id] = d
                    free -= t.new_min
                    credit[e.id] -= t.new_min
                    row["minuti"][e.id] += t.new_min
                    row["nuovi"][e.id] += 1
                    row["p_nuove"][e.id] += t.pages
                    todo = [x for x in todo if new[x.id]]
                bank = max(-cap, min(free, cap)) if todo else 0.0
        d += timedelta(days=1)
    return {"date": dates, "giorni": days, "ricordo": recall, "coperti": covered}


def compare(exams: list[Exam], today: date, minutes: float, final_days: int = FINAL_DAYS, runs: int = 5) -> list[dict]:
    """Una riga per ogni quota, con «consigliata» sulla migliore. Prima si protegge l'esame più vicino, che non si può
    più recuperare: valgono solo le quote con cui il suo ricordo resta entro PROTECT dal massimo possibile (altrimenti,
    con poche ore, il risultato sarebbe arrivare impreparati a tutti). Tra queste vince media + minimo dei ricordi;
    entro un punto percentuale, chi copre più capitoli e finisce prima le prime ripetizioni."""
    out = []
    for s in SHARES if len(exams) > 1 else (0.0,):
        plan = run(exams, today, minutes, s, final_days)
        sims = [run(exams, today, minutes, s, final_days, seed=k) for k in range(runs)]
        rec = {e.id: sum(x["ricordo"][e.id] for x in sims) / runs for e in exams}
        end = {e.id: max((plan["date"][t.id] for t in e.topics if t.id in plan["date"]), default=None) for e in exams}
        out.append({"quota": s, "ricordo": rec, "coperti": plan["coperti"], "fine": end, "piano": plan,
                    "punteggio": (sum(rec.values()) / len(rec) + min(rec.values())) / 2, "consigliata": False})
    near = min(exams, key=lambda e: e.day).id
    floor = max(r["ricordo"][near] for r in out) - PROTECT
    safe = [r for r in out if r["ricordo"][near] >= floor]
    top = max(r["punteggio"] for r in safe)
    good = [r for r in safe if r["punteggio"] >= top - 0.01]
    min(good, key=lambda r: (-sum(r["coperti"].values()),
                             sum((d - today).days for d in r["fine"].values() if d)))["consigliata"] = True
    return out


def minutes_needed(exams: list[Exam], today: date, final_days: int = FINAL_DAYS, top: int = 720) -> int | None:
    """Minuti al giorno minimi (a passi di 30) per studiare tutti gli argomenti prima dei rispettivi esami."""
    for m in range(60, top + 1, 30):
        for s in SHARES if len(exams) > 1 else (0.0,):
            c = run(exams, today, m, s, final_days)["coperti"]
            if all(c[e.id] == len(e.topics) for e in exams):
                return m
    return None


def combined(con, today: date) -> list[dict]:
    """Esami attivi che seguono il piano combinato (vuoto se ne resta meno di due)."""
    exs = [e for e in active(db.exams(con), today) if e["options"].get("combinato")]
    return exs if len(exs) > 1 else []


def save(con, exs: list[dict], today: date, minutes: float, share: float, final_days: int = FINAL_DAYS) -> int:
    """Scrive le date del piano combinato in tutti gli esami. Tocca solo gli argomenti mai studiati.
    Quelli che non ci stanno vanno nell'ultimo giorno utile, così restano visibili."""
    exams = [load_exam(con, e) for e in exs]
    dates = run(exams, today, minutes, share, final_days)["date"]
    n = 0
    for ex, e in zip(exs, exams):
        study = agenda.study_days(today, e.day - timedelta(days=1), e.opts) or [today]
        planned = {c["id"]: c["planned_date"] for c in db.chapters(con, e.id)}
        for t in e.topics:
            if t.card is None and t.due is None:
                day = dates.get(t.id, study[-1]).isoformat()
                if planned[t.id] != day:
                    db.update_chapter(con, t.id, planned_date=day)
                    n += 1
        db.update_exam(con, e.id, options=dict(ex["options"], combinato={
            "quota": share, "minuti": minutes, "finali": final_days}, ultimo_adattamento=today.isoformat()))
    return n


def replan(con, today: date) -> int | None:
    """Ricalcola il piano combinato con le scelte salvate. None = nessun piano combinato attivo."""
    exs = combined(con, today)
    if not exs:
        return None
    c = exs[0]["options"]["combinato"]
    return save(con, exs, today, c["minuti"], c["quota"], c.get("finali", FINAL_DAYS))


def leave(con):
    """Torna ai piani separati (le date si ricalcolano al prossimo adattamento di ciascun esame)."""
    for e in db.exams(con):
        if e["options"].get("combinato"):
            db.update_exam(con, e["id"], options=dict(e["options"], combinato=None))
