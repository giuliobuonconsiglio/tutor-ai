"""Info di un argomento come la finestra "Info carta" di Anki: dati FSRS, storico delle review, curva di memoria."""
from __future__ import annotations

from datetime import date, timedelta

from fsrs import Card, Scheduler

_S = Scheduler()
STATE = {1: "Apprendimento", 2: "Ripasso", 3: "Riapprendimento"}


def r_at(stability: float, days: float) -> float:
    return (1 + _S._FACTOR * max(days, 0) / stability) ** _S._DECAY


def difficulty_pct(d: float | None) -> float | None:
    """Difficoltà FSRS (1-10) come la mostra Anki (0-100%)."""
    return None if d is None else (d - 1) / 9 * 100


def memory_curve(revlog: list[dict], today: date, until: date | None = None) -> list[dict]:
    """Probabilità di ricordo giorno per giorno: sale a ~100% a ogni review e poi decade con la stabilità FSRS."""
    pts = [r for r in revlog if r.get("stability")]
    if not pts:
        return []
    out = []
    end_all = until or max(today, date.fromisoformat(pts[-1]["due"] or pts[-1]["day"])) + timedelta(days=7)
    for i, r in enumerate(pts):
        d0 = date.fromisoformat(r["day"])
        d1 = date.fromisoformat(pts[i + 1]["day"]) if i + 1 < len(pts) else end_all
        span = max((d1 - d0).days, 0)
        step = 1 if span <= 120 else span // 120
        for k in range(0, span + 1, step):
            out.append({"giorno": d0 + timedelta(days=k), "ricordo": r_at(r["stability"], k) * 100, "tratto": i})
    return out


def summary(ch: dict, revlog: list[dict], today: date) -> dict:
    card = Card.from_json(ch["card_json"]) if ch.get("card_json") else None
    durations = [r["duration_s"] for r in revlog if r.get("duration_s")]
    voti = [r["voto"] for r in revlog if r.get("voto") is not None]
    last = date.fromisoformat(ch["last_review"]) if ch.get("last_review") else None
    stab = card.stability if card else None
    return {
        "aggiunto": ch.get("created_at", "")[:10],
        "prima_review": revlog[0]["day"] if revlog else None,
        "ultima_review": ch.get("last_review"),
        "prossimo": ch.get("due"),
        "intervallo": (date.fromisoformat(ch["due"]) - last).days if ch.get("due") and last else None,
        "stabilita": stab,
        "difficolta": difficulty_pct(card.difficulty if card else None),
        "ricordo": r_at(stab, (today - last).days) if stab and last else None,
        "review": len(revlog) or ch.get("reps", 0),
        "dimenticato": ch.get("lapses", 0),
        "tempo_medio_s": sum(durations) / len(durations) if durations else None,
        "tempo_totale_s": sum(durations) if durations else None,
        "voto_medio": sum(voti) / len(voti) if voti else None,
        "stato": "Sospeso" if ch.get("suspended") else ("Nuovo" if not card else STATE.get(int(card.state), "Ripasso")),
    }
