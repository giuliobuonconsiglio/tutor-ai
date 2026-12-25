"""Stima del costo DeepSeek per preparare un intero esame, modello per modello.

Conta le chiamate che l'app farà fino alla data d'esame:
- divisione in argomenti (una volta, già fatta se l'esame esiste) e piano di studio;
- una valutazione per ogni ripetizione: prima ripetizione + ripassi FSRS simulati con "Bene"
  fino all'esame, più un 20% di margine per ripetizioni non riuscite e studio extra.
Prezzi: listino ufficiale DeepSeek (usage.prices), fascia fuori punta e di punta.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import srs, usage

TOKENS_PER_WORD = 1.6        # italiano, stima prudente
SYSTEM_RUBRIC_TOKENS = 3500  # istruzioni + griglia: uguali a ogni chiamata → spesso in cache
METRICS_TOKENS = 500
OUTPUT_TOKENS = 3000         # giudizio JSON + ragionamento del modello
SPOKEN_RATIO = 0.8           # la ripetizione orale è di solito un po' più corta del testo
MARGIN = 1.2


def reps_until_exam(start: date, exam: date, opts: dict) -> int:
    """Quante ripetizioni farà un argomento introdotto il giorno start, rispondendo sempre "Bene"."""
    if start >= exam:
        return 1
    o = dict(opts, fuzz=False)
    card, day, n = None, start, 0
    while day < exam and n < 50:
        card, due = srs.review(card, 3, day, o, exam)
        n += 1
        if due <= day:
            break
        day = due
    return n


def measured_output(min_samples: int = 3) -> float | None:
    ev = [r for r in usage.rows() if r["purpose"] == "valutazione"]
    if len(ev) < min_samples:
        return None
    return sum(r["completion_tokens"] for r in ev) / len(ev)


def exam_tokens(chapters: list[dict], exam_date: date | None, opts: dict, today: date | None = None,
                include_setup: bool = False) -> dict:
    today = today or date.today()
    exam = exam_date or today + timedelta(days=60)
    out_per_eval = measured_output() or OUTPUT_TOKENS
    hit = miss = out = 0.0
    n_evals = 0
    for c in chapters:
        if c.get("suspended"):
            continue
        words = len(c["text"].split())
        o = srs.for_priority(opts, c.get("priority"))
        text_tok = words * TOKENS_PER_WORD
        start = date.fromisoformat(c["planned_date"]) if c.get("planned_date") else today
        if c.get("due"):  # già in ripasso: contano solo i ripassi rimanenti
            n = max(0, reps_until_exam(max(date.fromisoformat(c["due"]), today), exam, o))
        else:
            n = reps_until_exam(max(start, today), exam, o)
        n = n * MARGIN
        n_evals += n
        hit += n * SYSTEM_RUBRIC_TOKENS
        miss += n * (text_tok + text_tok * SPOKEN_RATIO + METRICS_TOKENS)
        out += n * out_per_eval
    if include_setup:
        total_text = sum(len(c["text"].split()) for c in chapters) * TOKENS_PER_WORD
        miss += total_text + 300 * len(chapters) + 2000        # divisione + piano
        out += 120 * len(chapters) + 60 * len(chapters) + 2000
    return {"cache_hit": hit, "cache_miss": miss, "output": out, "valutazioni": round(n_evals),
            "output_misurato": out_per_eval != OUTPUT_TOKENS}


def exam_cost(tokens: dict, model: str, prices: dict | None = None) -> tuple[float, float] | None:
    """(fuori punta, di punta) in $."""
    peak = usage.cost(model, tokens["cache_hit"], tokens["cache_miss"], tokens["output"], True, prices)
    if peak is None:
        return None
    return peak / 2, peak
