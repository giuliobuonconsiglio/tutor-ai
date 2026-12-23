"""Riadattamento automatico del piano quando cambiano opzioni, calendario o data d'esame, o quando
si saltano dei giorni. Non usa DeepSeek: mantiene l'ordine e le priorità del piano esistente e
ridistribuisce date e ripassi secondo le nuove capacità giornaliere."""
from __future__ import annotations

from datetime import date, timedelta

from . import agenda, db, multi, planner


def adapt(con, eid: int, today: date | None = None, reason: str = "") -> dict:
    today = today or date.today()
    ex = db.exam(con, eid)
    opts, exam = ex["options"], ex["exam_date_d"]
    chs = db.chapters(con, eid)
    moved_reviews = 0
    # 1. ripassi futuri che cadono in un giorno di riposo o dopo l'esame
    load = db.due_load(con, eid)
    for c in chs:
        if c["suspended"] or not c["due"]:
            continue
        d = date.fromisoformat(c["due"])
        if d <= today:
            continue
        if agenda.is_rest(d, opts) or (exam and d >= exam):
            last = date.fromisoformat(c["last_review"]) if c["last_review"] else today
            load[d] = max(0, load.get(d, 1) - 1)
            nd = agenda.place(d, today, exam, opts, load, (d - last).days)
            if nd != d:
                db.update_chapter(con, c["id"], due=nd.isoformat())
                load[nd] = load.get(nd, 0) + 1
                moved_reviews += 1
    # con il piano combinato gli argomenti nuovi di tutti gli esami si ridistribuiscono insieme
    if opts.get("combinato") and exam and (n_all := multi.replan(con, today)) is not None:
        return {"ripassi_spostati": moved_reviews, "nuovi_spostati": n_all, "motivo": reason}
    # 2. argomenti nuovi: ridistribuiti da oggi nell'ordine del piano attuale
    new = [c for c in planner.adapt_order(chs, opts.get("ordine_sbobine", True)) if c["due"] is None and not c["suspended"]]
    n_new = 0
    if new and exam and exam > today:
        topics = [{"id": c["id"], "minuti": planner.est_minutes(c["text"])} for c in new]
        dates, overload = planner.distribute(topics, today, exam, opts)
        for c in new:
            if c["planned_date"] != dates[c["id"]]:
                db.update_chapter(con, c["id"], planned_date=dates[c["id"]])
                n_new += 1
    opts = dict(opts)
    opts["ultimo_adattamento"] = today.isoformat()
    db.update_exam(con, eid, options=opts)
    return {"ripassi_spostati": moved_reviews, "nuovi_spostati": n_new, "motivo": reason}


def needs_daily_adapt(con, eid: int, today: date | None = None) -> bool:
    """Vero se ci sono argomenti nuovi rimasti indietro (giorni saltati) e oggi non si è ancora adattato."""
    today = today or date.today()
    ex = db.exam(con, eid)
    if ex["options"].get("ultimo_adattamento") == today.isoformat():
        return False
    return any(c["due"] is None and not c["suspended"] and c["planned_date"] and c["planned_date"] < today.isoformat()
               for c in db.chapters(con, eid))
