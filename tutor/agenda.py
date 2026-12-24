"""Calendario di studio: carico per giorno (normale / ridotto / riposo), come gli "Easy Days" di Anki.

- livello per giorno della settimana (es. sabato ridotto, domenica riposo);
- eccezioni per date precise (festività, viaggi, tirocinio…), che prevalgono sul giorno della settimana;
- capacità del giorno = minuti di studio × fattore del livello (riposo = 0).
I ripassi FSRS e il piano usano queste capacità: niente nei giorni di riposo, meno nei giorni ridotti.
"""
from __future__ import annotations

from datetime import date, timedelta

LEVELS = ("normale", "ridotto", "riposo")
FINAL_WINDOW = 7   # giorni prima dell'esame in cui cade il ripasso finale
WEEKDAYS = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]


def weekday_levels(opts: dict) -> dict[int, str]:
    lv = opts.get("livelli_settimana")
    if lv:
        return {int(k): v for k, v in lv.items()}
    rest = set(opts.get("giorni_riposo", [6]))           # opzioni della versione precedente
    return {i: ("riposo" if i in rest else "normale") for i in range(7)}


def level(day: date, opts: dict) -> str:
    special = opts.get("giorni_speciali") or {}
    return special.get(day.isoformat()) or weekday_levels(opts).get(day.weekday(), "normale")


def factor(day: date, opts: dict) -> float:
    lv = level(day, opts)
    return 0.0 if lv == "riposo" else (float(opts.get("fattore_ridotto", 0.5)) if lv == "ridotto" else 1.0)


def is_rest(day: date, opts: dict) -> bool:
    return factor(day, opts) == 0


def capacity(day: date, opts: dict) -> float:
    return float(opts.get("minuti_al_giorno", 180)) * factor(day, opts)


def study_days(start: date, end: date, opts: dict) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)
            if not is_rest(start + timedelta(days=i), opts)]


def final_done(last: date, due: date, exam: date | None, final_window: int = FINAL_WINDOW) -> bool:
    """Vero se prima dell'esame non serve un altro ripasso: l'ultimo è recente e il prossimo cadrebbe dopo l'esame."""
    return bool(exam and due >= exam and (exam - last).days <= final_window)


def place(due: date, today: date, exam: date | None, opts: dict, load: dict[date, int] | None = None,
          interval: int = 1, final_window: int = FINAL_WINDOW) -> date:
    """Sceglie il giorno del ripasso vicino a `due`: mai prima di domani, mai nei giorni di riposo,
    mai dopo l'esame; tra i giorni possibili preferisce quello con meno carico rispetto alla capacità.
    interval: giorni tra l'ultima ripetizione e `due`. Se `due` supera l'esame c'è un solo ripasso finale, negli ultimi
    `final_window` giorni: chi è già stato ripetuto in quei giorni è a posto e tiene la sua data, dopo l'esame."""
    if final_done(due - timedelta(days=interval), due, exam, final_window):
        return due
    load = load or {}
    lo = today + timedelta(days=1)
    hi = exam - timedelta(days=1) if exam and exam > lo else None
    due = max(due, lo)
    if hi and due > hi:
        window = [max(lo, exam - timedelta(days=final_window)), hi]
    else:
        fuzz = max(1, round(interval * 0.05)) if interval >= 4 else 0
        window = [max(lo, due - timedelta(days=fuzz)), due + timedelta(days=fuzz)]
        if hi:
            window[1] = min(window[1], hi)
    cands = [window[0] + timedelta(days=i) for i in range((window[1] - window[0]).days + 1)]
    cands = [d for d in cands if not is_rest(d, opts)]
    if not cands:
        # cerca il giorno utile più vicino: prima indietro (fino a domani), poi avanti
        for k in range(1, 60):
            for d in (due - timedelta(days=k), due + timedelta(days=k)):
                if d >= lo and (not hi or d <= hi) and not is_rest(d, opts):
                    return d
        return due
    return min(cands, key=lambda d: ((load.get(d, 0) + 1) / factor(d, opts), abs((d - due).days)))


def easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    day = ((h + l_ - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def italian_holidays(start: date, end: date) -> dict[str, str]:
    """Festività nazionali italiane tra start ed end (data ISO → nome)."""
    out = {}
    for y in range(start.year, end.year + 1):
        e = easter(y)
        fixed = {date(y, 1, 1): "Capodanno", date(y, 1, 6): "Epifania", e: "Pasqua",
                 e + timedelta(days=1): "Pasquetta", date(y, 4, 25): "Liberazione", date(y, 5, 1): "Festa dei lavoratori",
                 date(y, 6, 2): "Festa della Repubblica", date(y, 8, 15): "Ferragosto", date(y, 11, 1): "Ognissanti",
                 date(y, 12, 8): "Immacolata", date(y, 12, 24): "Vigilia di Natale", date(y, 12, 25): "Natale",
                 date(y, 12, 26): "Santo Stefano", date(y, 12, 31): "San Silvestro"}
        out.update({d.isoformat(): n for d, n in fixed.items() if start <= d <= end})
    return dict(sorted(out.items()))
