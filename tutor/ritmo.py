"""Quanto studiare al giorno: il piano di adesso a confronto con il «Carico equilibrato» a diverse ore al giorno.

«Carico equilibrato» è l'opzione limita_per_tempo: gli argomenti nuovi si distribuiscono guardando quanto sono lunghi e non solo
quanti sono, così le ore si somigliano da un giorno all'altro. Ogni piano si simula da oggi all'esame come in confronto.py, con
le stesse regole dell'app e a parità di fortuna. Conviene quello con il giorno più pesante più leggero, tra i piani che finiscono
gli argomenti nuovi in tempo e non fanno perdere ricordo. Non usa DeepSeek e non cambia nulla: il piano si applica con adapt.set_pace.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import agenda, confronto, db, planner

NOW = "attuale"
KEYS = ("nuovi_al_giorno", "minuti_al_giorno", "limita_per_tempo", "tetto_argomenti")
STEP, TOP = 60, 840     # ore da provare: a passi di una, fino a 14
SHOWN = 4               # quante, a partire dalla più bassa con cui ci sta tutto
CLOSE = 30              # minuti: sotto questa differenza due giorni più pesanti si equivalgono e vince chi finisce prima
LOSS = 0.02             # ricordo che si può cedere al massimo rispetto al piano migliore


def pace(o: dict) -> dict:
    return {k: o.get(k, db.DEFAULT_OPTIONS[k]) for k in KEYS}


def balanced(minutes: int, opts: dict, cap: int | None = None) -> dict:
    """Le opzioni del carico equilibrato: decidono le ore; cap è il massimo facoltativo di argomenti nuovi al giorno."""
    return {"nuovi_al_giorno": int(cap or opts.get("nuovi_al_giorno", 2)), "minuti_al_giorno": int(minutes),
            "limita_per_tempo": True, "tetto_argomenti": bool(cap)}


def sim_dates(chs: list[dict], extra: list[dict], today: date, exam: date | None, opts: dict, pace: dict | None = None,
              calendar: bool = True) -> dict[int, date]:
    """Giorno di studio iniziale di ogni argomento, per il simulatore. pace=None: le date del piano in uso (anche quelle cambiate
    a mano); altrimenti quelle che avrebbe con quel ritmo. extra: argomenti in più [{id, minuti}], in coda agli altri."""
    o = dict(opts, **(pace or {}))
    if not calendar:
        o.update(livelli_settimana={str(i): "normale" for i in range(7)}, giorni_speciali={})
    end = exam if exam and exam > today else today + timedelta(days=3650)
    got, _ = planner.distribute(topics_of(chs, o) + extra, today, end, o)
    out = {k: date.fromisoformat(v) for k, v in got.items()}
    if pace is None:
        out |= {c["id"]: max(date.fromisoformat(c["planned_date"]), today) for c in chs if c["id"] in out and c["planned_date"]}
    return out


def too_long(topics: list[dict], opts: dict) -> list[dict]:
    """Argomenti che da soli superano una giornata normale: nessun ritmo può pareggiarli, vanno divisi."""
    return [t for t in topics if t["minuti"] > opts["minuti_al_giorno"]]


def topics_of(chs: list[dict], opts: dict) -> list[dict]:
    """Argomenti da studiare per la prima volta, nell'ordine del piano."""
    return [{"id": c["id"], "minuti": planner.est_minutes(c["text"])} for c in planner.adapt_order(
        chs, opts.get("ordine_sbobine", True), bool(opts.get("priorita_nel_piano"))) if c["due"] is None and not c["suspended"]]


def outcome(topics: list[dict], dates: dict[int, date], today: date, exam: date, opts: dict) -> dict:
    """fine: ultimo giorno con argomenti nuovi; fuori: quanti si ammassano nell'ultimo giorno utile oltre il tempo che c'è;
    servono e posto: minuti degli argomenti nuovi e quelli che il piano può dedicargli (un capitolo più lungo di un giorno ha una
    data sola, quindi le date da sole non dicono se ci sta);
    in_tempo: tutti studiati lasciando gli ultimi giorni ai soli ripassi."""
    days = agenda.study_days(today, planner.date_before(exam), opts) or [today]
    last, need = days[-1], sum(t["minuti"] for t in topics)
    space = sum(agenda.capacity(d, opts) for d in days) * planner.NEW_SHARE
    room, used, out = agenda.capacity(last, opts) * planner.NEW_SHARE, 0.0, 0
    for t in topics if opts.get("limita_per_tempo") else []:
        if dates[t["id"]] == last:
            out += bool(used) and used + t["minuti"] / 2 > room
            used += t["minuti"]
    end = max((dates[t["id"]] for t in topics), default=None)
    fits = need <= space or not opts.get("limita_per_tempo")
    return {"fine": end, "fuori": out, "servono": need, "posto": space, "ci_sta": fits, "in_tempo": fits and not out and (end is None or end <= planner.last_new_day(today, exam))}


def spread(topics: list[dict], today: date, exam: date, opts: dict) -> dict:
    """Come finirebbe il piano con queste opzioni (senza simulare i ripassi)."""
    got, _ = planner.distribute(topics, today, exam, opts)
    return outcome(topics, {k: date.fromisoformat(v) for k, v in got.items()}, today, exam, opts)


def minutes_needed(topics: list[dict], today: date, exam: date, opts: dict, step: int = 30) -> int | None:
    """Minuti al giorno minimi per finire in tempo con il carico equilibrato (None: non bastano 14 ore)."""
    return next((m for m in range(step, TOP + 1, step)
                 if spread(topics, today, exam, dict(opts, **balanced(m, opts)))["in_tempo"]), None)


def compare(con, eid: int, today: date, extra: int | None = None, runs: int = 40, seed: int = 1) -> dict | None:
    """extra: minuti al giorno da provare oltre a quelli scelti dall'app. None se non c'è nulla da distribuire."""
    ex = db.exam(con, eid)
    exam, opts = ex["exam_date_d"], ex["options"]
    chs = [c for c in db.chapters(con, eid) if not c["suspended"]]
    topics = topics_of(chs, opts)
    if not topics or not exam or exam <= today:
        return None
    fit = [m for m in range(STEP, TOP + 1, STEP)
           if spread(topics, today, exam, dict(opts, **balanced(m, opts)))["in_tempo"]][:SHOWN]
    tries = {NOW: pace(opts)} | {f"m{m}": balanced(m, opts) for m in sorted({*fit, *([extra] if extra else [])})}
    log, plans = db.revlog(con, exam_id=eid), {}
    for name, p in tries.items():
        if name != NOW and p == tries[NOW]:                 # è già il piano di adesso
            continue
        e = dict(ex, options=dict(opts, **p))
        dates = confronto._dates(con, e, chs, today)
        if name == NOW:                                     # le date vere, anche quelle cambiate a mano
            saved = {c["id"]: c["planned_date"] for c in chs if c["planned_date"]}
            dates = {i: max(date.fromisoformat(saved[i]), today) if i in saved else d for i, d in dates.items()}
        r = confronto._simulate(e, chs, dates, today, log, runs, seed)
        work = [d for d in r["giorni"] if d["minuti"] > 0.5]
        plans[name] = r | outcome(topics, dates, today, exam, e["options"]) | {
            "opzioni": p, "media": r["minuti"] / max(len(work), 1),
            "pagine_medie": sum(d["p_nuove"] + d["p_ripasso"] for d in work) / max(len(work), 1),
            "sa": sum(r["ricordo"].values()) / len(chs)}
        same = plans[NOW]
        if name != NOW and tries[NOW]["limita_per_tempo"] and p["minuti_al_giorno"] == tries[NOW]["minuti_al_giorno"] \
                and plans[name]["fine"] == same["fine"] and abs(plans[name]["picco"] - same["picco"]) <= CLOSE:
            del plans[name]                                 # stesse ore e stesso risultato: sarebbe un doppione
    return {"piani": plans, "conviene": best(plans)}


def best(plans: dict[str, dict]) -> str | None:
    ok = {k: p for k, p in plans.items() if p["in_tempo"]}
    if not ok:
        return None
    top = max(p["sa"] for p in ok.values())
    ok = {k: p for k, p in ok.items() if p["sa"] >= top - LOSS}
    low = min(p["picco"] for p in ok.values())
    if NOW in ok and ok[NOW]["picco"] <= low + CLOSE:       # cambiare non farebbe guadagnare niente
        return NOW
    return min((k for k in ok if ok[k]["picco"] <= low + CLOSE), key=lambda k: (ok[k]["fine"], ok[k]["picco"]))
