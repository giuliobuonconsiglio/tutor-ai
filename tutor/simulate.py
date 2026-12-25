"""Simulatore FSRS, come il "FSRS simulator" nelle opzioni del mazzo di Anki.

Simula giorno per giorno le review future di tutti gli argomenti (carte già in ripasso + argomenti nuovi
nell'ordine del piano + eventuali argomenti in più) con lo stesso scheduler FSRS dell'app:
- ogni giorno: ripassi scaduti fino al limite giornaliero, poi argomenti nuovi fino al limite;
- l'esito di ogni ripasso è estratto a caso con probabilità = retrievability FSRS di quel giorno
  (ricordato → Difficile/Bene/Facile secondo le tue proporzioni storiche, dimenticato → Di nuovo);
- il calendario (giorni ridotti e di riposo) scala i limiti come nell'app.
Risultato per giorno: numero di review, tempo previsto (minuti) e "memorizzati" = somma delle
probabilità di ricordo di tutti gli argomenti già studiati (come la curva "Memorized" di Anki).
La media su più ripetizioni della simulazione rende le curve stabili.
"""
from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from fsrs import Card, Rating, Scheduler

from . import agenda, memoria, planner, srs

DEFAULT_FIRST = {1: 0.15, 2: 0.25, 3: 0.50, 4: 0.10}     # prima ripetizione di un argomento
DEFAULT_RECALL = {2: 0.20, 3: 0.70, 4: 0.10}               # tra i ripassi riusciti


@dataclass
class SimCard:
    cid: int
    card: Card | None
    due: date | None
    new_min: float
    rev_min: float
    pages: float = 0.0
    priority: str = "media"
    planned: date | None = None    # giorno fissato per lo studio iniziale (altrimenti vale new_per_day)


def _dt(d: date) -> datetime:
    return datetime.combine(d, time(12), tzinfo=timezone.utc)


def rating_probs(revlog: list[dict]) -> tuple[dict[int, float], dict[int, float]]:
    """Proporzioni dei tasti dalle tue review (con almeno 5 review, altrimenti valori tipici)."""
    first = [r["rating"] for r in revlog if r["kind"] == "Nuovo"]
    rec = [r["rating"] for r in revlog if r["kind"] != "Nuovo" and r["rating"] > 1]

    def dist(xs, keys, default):
        if len(xs) < 5:
            return default
        return {k: (xs.count(k) + 0.5) / (len(xs) + 0.5 * len(keys)) for k in keys}
    return dist(first, [1, 2, 3, 4], DEFAULT_FIRST), dist(rec, [2, 3, 4], DEFAULT_RECALL)


def _pick(probs: dict[int, float], rnd: random.Random) -> int:
    x, acc = rnd.random(), 0.0
    for k, p in probs.items():
        acc += p
        if x <= acc:
            return k
    return list(probs)[-1]


def run(cards: list[SimCard], start: date, days: int, opts: dict, new_per_day: float, max_reviews: int,
        retention: float, max_interval: int, use_calendar: bool = True, runs: int = 8, seed: int = 1,
        first_probs=None, recall_probs=None, exam: date | None = None,
        recall: dict[int, float] | None = None) -> list[dict]:
    """recall: se dato, ci scrive id → ricordo medio nell'ultimo giorno (0 = mai studiato) e gli esiti di ogni argomento
    non dipendono dagli altri, così due piani diversi si confrontano a parità di fortuna."""
    first_probs = first_probs or DEFAULT_FIRST
    recall_probs = recall_probs or DEFAULT_RECALL
    base = dict(opts, ritenzione_desiderata=retention)
    scheds = {p: Scheduler(parameters=memoria.params(), learning_steps=(), relearning_steps=(), maximum_interval=max_interval,
                           desired_retention=float(srs.for_priority(base, p)["ritenzione_desiderata"]),
                           enable_fuzzing=False) for p in planner.PRIORITY_RANK}
    sched = scheds["media"]
    first = planner.PRIORITY_RANK if opts.get("priorita_nel_piano") else {}     # se contano, prima i ripassi più importanti
    cal = opts if use_calendar else {"livelli_settimana": {str(i): "normale" for i in range(7)}}
    out = [{"giorno": start + timedelta(days=i), "ripassi": 0.0, "nuovi": 0.0, "dimenticati": 0.0,
            "minuti": 0.0, "p_nuove": 0.0, "p_ripasso": 0.0, "memorizzati": 0.0, "studiati": 0.0} for i in range(days)]
    for k in range(runs):
        rnd = random.Random(seed + k)
        own = {c.cid: random.Random(f"{seed + k}/{c.cid}") for c in cards} if recall is not None else {}
        deck = [SimCard(c.cid, Card.from_dict(c.card.to_dict()) if c.card else None, c.due, c.new_min, c.rev_min, c.pages, c.priority, c.planned)
                for c in cards]
        acc = 0.0
        load = Counter(c.due for c in deck if c.due)

        def review(c: SimCard, rating: int, d: date):
            """Ripete l'argomento e fissa il ripasso successivo come fa l'app (srs.review)."""
            if c.due:
                load[c.due] -= 1
            # card_id esplicito: senza, fsrs aspetta un millisecondo per ogni carta nuova
            c.card, _ = scheds.get(c.priority, sched).review_card(c.card or Card(card_id=abs(c.cid)), Rating(rating), _dt(d))
            due = d + timedelta(days=1) if rating == 1 else c.card.due.date()
            c.due = agenda.place(due, d, exam, cal, load, (due - d).days)
            load[c.due] += 1
        for i in range(days):
            d = start + timedelta(days=i)
            f = agenda.factor(d, cal)
            row = out[i]
            if exam and d >= exam:
                f = 0
            if f > 0:
                due = sorted((c for c in deck if c.card and c.due and c.due <= d), key=lambda c: (first.get(c.priority, 1), c.due))
                for c in due[:max(1, round(max_reviews * f))]:
                    r = sched.get_card_retrievability(c.card, _dt(d))
                    luck = own.get(c.cid, rnd)
                    rating = _pick(recall_probs, luck) if luck.random() < r else 1
                    review(c, rating, d)
                    row["ripassi"] += 1 / runs
                    row["dimenticati"] += (rating == 1) / runs
                    row["minuti"] += c.rev_min / runs
                    row["p_ripasso"] += c.pages / runs
                acc += new_per_day * f
                fixed = [c for c in deck if c.card is None and c.planned and c.planned <= d]
                acc += len(fixed)
                for c in fixed + [c for c in deck if c.card is None and not c.planned][:int(acc - len(fixed) + 1e-9)]:
                    rating = _pick(first_probs, own.get(c.cid, rnd))
                    review(c, rating, d)
                    acc -= 1
                    row["nuovi"] += 1 / runs
                    row["minuti"] += c.new_min / runs
                    row["p_nuove"] += c.pages / runs
                acc = min(acc, 1.0)
            if recall is not None and i < days - 1:       # nel confronto serve solo l'ultimo giorno
                continue
            studied = [c for c in deck if c.card]
            row["memorizzati"] += sum(sched.get_card_retrievability(c.card, _dt(d))
                                      for c in studied) / runs
            row["studiati"] += len(studied) / runs
        for c in deck if recall is not None else []:
            r = sched.get_card_retrievability(c.card, _dt(start + timedelta(days=days - 1))) if c.card else 0.0
            recall[c.cid] = recall.get(c.cid, 0.0) + r / runs
    return out


def summary(rows: list[dict], total_cards: int) -> dict:
    if not rows:
        return {}
    last = rows[-1]
    act = [r for r in rows if r["ripassi"] + r["nuovi"] > 0]
    return {"review_totali": sum(r["ripassi"] + r["nuovi"] for r in rows),
            "minuti_totali": sum(r["minuti"] for r in rows),
            "minuti_medi": sum(r["minuti"] for r in act) / max(len(act), 1),
            "pagine_totali": sum(r["p_nuove"] + r["p_ripasso"] for r in rows),
            "pagine_medie": sum(r["p_nuove"] + r["p_ripasso"] for r in act) / max(len(act), 1),
            "review_medie": sum(r["ripassi"] + r["nuovi"] for r in act) / max(len(act), 1),
            "memorizzati_finali": last["memorizzati"],
            "ritenzione_finale": last["memorizzati"] / max(total_cards, 1)}


def _it(x: float, dec: int = 1) -> str:
    return f"{x:.{dec}f}".replace(".", ",")


def _time(m: float) -> str:
    m = round(m)
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


def hover_rows(sims: list[dict], today: date) -> tuple[dict[str, str], dict[str, list[dict]]]:
    """Testi del riquadro che compare passando il cursore sul grafico, per ogni giorno.
    Con una simulazione: tutte le statistiche del giorno. Con più simulazioni: una riga ciascuna, per confrontarle.
    Ritorna (campo → titolo, grafico → righe); i campi sono neutri (v0, v1…) perché Vega non accetta punti nei nomi."""
    by = []
    for s in sims:
        rev = mins = pages = 0.0
        days = {}
        for r in s["rows"]:
            rev += r["ripassi"] + r["nuovi"]
            mins += r["minuti"]
            pages += r["p_nuove"] + r["p_ripasso"]
            days[r["giorno"]] = dict(r, review=r["ripassi"] + r["nuovi"], tot_rev=rev, tot_min=mins, tot_pag=pages)
        by.append(days)
    out = {"review": [], "pagine": [], "minuti": [], "memorizzati": []}
    one = len(sims) == 1
    if one:
        titles = {"v0": "Review", "v1": "di cui nuovi", "v2": "di cui ripassi", "v3": "Dimenticati", "v4": "Pagine",
                  "v5": "Tempo", "v6": "Memorizzati", "v7": "Review totali finora", "v8": "Pagine totali finora",
                  "v9": "Tempo totale finora"}
    else:
        titles = {f"v{i}": s["label"].split(":")[0] for i, s in enumerate(sims)}
    titles["quando"] = "Giorno"
    for d in sorted({d for days in by for d in days}):
        n = (d - today).days
        rel = {0: "oggi", 1: "domani", -1: "ieri"}.get(n, f"tra {n} giorni" if n > 0 else f"{-n} giorni fa")
        when = {"giorno": d, "quando": f"{agenda.WEEKDAYS[d.weekday()][:3].lower()} {d.strftime('%d/%m/%Y')} ({rel})"}
        if one:
            r = by[0][d]
            mem = f"{_it(r['memorizzati'])} su {_it(r['studiati'])} studiati"
            if r["studiati"]:
                mem += f" ({r['memorizzati'] / r['studiati'] * 100:.0f}%)"
            vals = [_it(r["review"]), _it(r["nuovi"]), _it(r["ripassi"]), _it(r["dimenticati"]),
                    planner.fmt_page_load(r["p_nuove"], r["p_ripasso"]), _time(r["minuti"]), mem,
                    _it(r["tot_rev"], 0), _it(r["tot_pag"], 0), _time(r["tot_min"])]
            for k in out:
                out[k].append(when | {f"v{i}": v for i, v in enumerate(vals)})
            continue
        rows = {k: dict(when) for k in out}
        for i, days in enumerate(by):
            r = days.get(d)
            rows["review"][f"v{i}"] = (f"{_it(r['review'])} review ({_it(r['nuovi'])} nuovi, {_it(r['ripassi'])} ripassi) · "
                                       f"totale {_it(r['tot_rev'], 0)}") if r else "—"
            rows["pagine"][f"v{i}"] = (f"{planner.fmt_page_load(r['p_nuove'], r['p_ripasso'])} · totale {_it(r['tot_pag'], 0)}"
                                       if r else "—")
            rows["minuti"][f"v{i}"] = f"{_time(r['minuti'])} · totale {_time(r['tot_min'])}" if r else "—"
            rows["memorizzati"][f"v{i}"] = f"{_it(r['memorizzati'])} su {_it(r['studiati'])} studiati" if r else "—"
        for k in out:
            out[k].append(rows[k])
    return titles, out
