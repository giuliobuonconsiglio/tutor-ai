"""Ripetizione spaziata stile Anki con FSRS (lo stesso algoritmo di Anki moderno).

Ogni capitolo è una "carta". Dopo la ripetizione si sceglie Di nuovo / Difficile / Bene / Facile
(l'app suggerisce il tasto in base al voto). Adattamenti per le ripetizioni orali:
- nessun passo di apprendimento in minuti: un capitolo si ripete al massimo una volta al giorno;
- "Di nuovo" → si ripete domani;
- con una data d'esame, nessun ripasso viene fissato dopo l'esame: se l'intervallo la supera,
  il ripasso cade nell'ultima settimana prima dell'esame, nel giorno meno carico, una volta sola;
- i ripassi non cadono mai nei giorni di riposo del calendario e si spostano verso i giorni meno
  carichi rispetto alla capacità (i giorni "ridotti" ne ricevono meno), come gli Easy Days di Anki.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from fsrs import Card, Rating, Scheduler

from . import agenda, memoria

RATINGS = {1: "Di nuovo", 2: "Difficile", 3: "Bene", 4: "Facile"}


def suggested_rating(total: float) -> int:
    """Totale 0-100 → tasto suggerito. <60 = esame non superato = Di nuovo."""
    if total < 60:
        return 1
    if total < 75:
        return 2
    if total < 90:
        return 3
    return 4


def scheduler(opts: dict) -> Scheduler:
    return Scheduler(
        parameters=memoria.params(),        # standard, o i tuoi se li hai attivati
        desired_retention=float(opts.get("ritenzione_desiderata", 0.9)),
        learning_steps=(), relearning_steps=(),
        maximum_interval=int(opts.get("intervallo_massimo", 180)),
        enable_fuzzing=bool(opts.get("fuzz", True)),
    )


def _dt(d: date) -> datetime:
    return datetime.combine(d, time(12), tzinfo=timezone.utc)


def _load(card_json: str | None) -> Card:
    return Card.from_json(card_json) if card_json else Card()


def review(card_json: str | None, rating: int, today: date, opts: dict,
           exam_date: date | None = None, load: dict[date, int] | None = None) -> tuple[str, date]:
    """Applica una valutazione. Ritorna (carta serializzata, data del prossimo ripasso)."""
    card = _load(card_json)
    card, _ = scheduler(opts).review_card(card, Rating(rating), _dt(today))
    due = card.due.date()
    if rating == 1:
        due = today + timedelta(days=1)
    interval = (due - today).days
    due = agenda.place(due, today, exam_date, opts, load, interval)
    card.due = _dt(due)
    return card.to_json(), due


def preview(card_json: str | None, today: date, opts: dict, exam_date: date | None = None,
            load: dict[date, int] | None = None) -> dict[int, int]:
    """Giorni fino al prossimo ripasso per ogni tasto, come le etichette sopra i tasti di Anki."""
    o = dict(opts, fuzz=False)
    return {r: (review(card_json, r, today, o, exam_date, load)[1] - today).days for r in RATINGS}


def retrievability(card_json: str | None, today: date, opts: dict) -> float | None:
    if not card_json:
        return None
    c = _load(card_json)
    if c.last_review is None:
        return None
    return scheduler(opts).get_card_retrievability(c, _dt(today))


def fmt_interval(days: int) -> str:
    if days < 1:
        return "oggi"
    if days < 30:
        return f"{days} g"
    if days < 365:
        return f"{days / 30:.1f} mesi".replace(".0 ", " ")
    return f"{days / 365:.1f} anni"
