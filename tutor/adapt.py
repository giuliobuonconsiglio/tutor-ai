"""Riadattamento automatico del piano quando cambiano opzioni, calendario o data d'esame, o quando
si saltano dei giorni. Non usa DeepSeek: mantiene l'ordine e le priorità del piano esistente e
ridistribuisce date e ripassi secondo le nuove capacità giornaliere."""
from __future__ import annotations

from datetime import date, timedelta

from . import agenda, db, multi, planner, ritmo, srs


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
    new = [c for c in planner.adapt_order(chs, opts.get("ordine_sbobine", True), bool(opts.get("priorita_nel_piano"))) if c["due"] is None and not c["suspended"]]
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


def respace(con, eid: int, today: date | None = None, only: set[int] | None = None) -> int:
    """Rifissa i ripassi futuri (di `only`, o di tutti) secondo la priorità; ritorna quanti si spostano."""
    today = today or date.today()
    ex, n = db.exam(con, eid), 0
    load = db.due_load(con, eid)
    for c in db.chapters(con, eid):
        if not c["card_json"] or not c["due"] or c["suspended"] or (only is not None and c["id"] not in only):
            continue
        old = date.fromisoformat(c["due"])
        load[old] = max(0, load.get(old, 1) - 1)
        card, new = srs.reschedule(c["card_json"], old, today, srs.for_priority(ex["options"], c["priority"]),
                                   ex["exam_date_d"], load)
        load[new] = load.get(new, 0) + 1
        if new != old:
            db.update_chapter(con, c["id"], card_json=card, due=new.isoformat())
            n += 1
    return n


def priorities_changed(con, eid: int, ids: set[int], today: date | None = None) -> dict | None:
    """Dopo un cambio di priorità: se contano nel piano sposta date e ripassi, altrimenti non tocca nulla (None)."""
    if not ids or not db.exam(con, eid)["options"].get("priorita_nel_piano"):
        return None
    n = respace(con, eid, today, ids)
    r = adapt(con, eid, today, "priorità modificate")
    return dict(r, ripassi_spostati=r["ripassi_spostati"] + n)


def set_priority(con, eid: int, cid: int, priority: str, today: date | None = None) -> dict | None:
    """Priorità scelta dallo studente: da qui in poi né DeepSeek né le domande d'esame la cambiano."""
    c = db.chapter(con, cid)
    if not c["priority_set"]:              # quella predefinita resta da parte, per il confronto (confronto.py)
        db.update_chapter(con, cid, priority_auto=c["priority"])
    db.update_chapter(con, cid, priority=priority, priority_set=1)
    return priorities_changed(con, eid, {cid}, today)


def weigh(con, eid: int, on: bool, today: date | None = None) -> dict:
    """Accende o spegne il peso delle priorità sul piano. Spegnendolo torna l'ordine che c'era prima."""
    opts = dict(db.exam(con, eid)["options"], priorita_nel_piano=on)
    chs = db.chapters(con, eid)
    if on:
        opts["date_prima"] = {str(c["id"]): c["planned_date"] for c in chs if c["due"] is None and c["planned_date"]}
    else:
        old = opts.pop("date_prima", None) or {}
        for c in chs:
            if c["due"] is None and str(c["id"]) in old:
                db.update_chapter(con, c["id"], planned_date=old[str(c["id"])])
    db.update_exam(con, eid, options=opts)
    n = respace(con, eid, today, {c["id"] for c in chs if c["priority"] in srs.PRIORITY_RETENTION})
    r = adapt(con, eid, today, "peso delle priorità")
    was = {c["id"]: c["planned_date"] for c in chs}
    moved = sum(c["due"] is None and c["planned_date"] != was[c["id"]] for c in db.chapters(con, eid))
    return dict(r, ripassi_spostati=r["ripassi_spostati"] + n, nuovi_spostati=moved)


def _frame(ex: dict) -> list:
    """Ciò che decide le date oltre al ritmo: se cambia, quelle di prima non valgono più."""
    o = ex["options"]
    return [ex["exam_date"], *(o.get(k) for k in ("livelli_settimana", "fattore_ridotto", "giorni_speciali", "ordine_sbobine", "priorita_nel_piano"))]


def set_pace(con, eid: int, pace: dict, today: date | None = None) -> dict:
    """Cambia ore al giorno, argomenti al giorno o carico equilibrato, e tiene da parte il piano di prima (undo_pace)."""
    ex = db.exam(con, eid)
    before = {"opzioni": ritmo.pace(ex["options"]) | {k: ex["options"].get(k) for k in pace if k not in ritmo.KEYS}, "contesto": _frame(ex),
              "date": {str(c["id"]): c["planned_date"] for c in db.chapters(con, eid) if c["due"] is None}}
    db.update_exam(con, eid, options=dict(ex["options"], **pace, ritmo_prima=before))
    return adapt(con, eid, today, "ritmo di studio")


def undo_pace(con, eid: int, today: date | None = None) -> bool:
    """Rimette il ritmo e le date di prima dell'ultimo set_pace. Falso se non c'è niente da rimettere."""
    ex = db.exam(con, eid)
    opts = dict(ex["options"])
    old = opts.pop("ritmo_prima", None)
    if not old:
        return False
    db.update_exam(con, eid, options=opts | old["opzioni"])
    if old["contesto"] != _frame(ex):
        adapt(con, eid, today, "ritmo di prima")
        return True
    for c in db.chapters(con, eid):
        if c["due"] is None and str(c["id"]) in old["date"]:
            db.update_chapter(con, c["id"], planned_date=old["date"][str(c["id"])])
    return True


def set_active(con, eid: int, on: bool, today: date | None = None) -> int | None:
    """Accende o spegne un esame. Argomenti, date, ripassi e storico restano come sono. Se faceva parte di un piano
    combinato, gli altri esami si ridistribuiscono: ritorna quante date sono cambiate (None = nessun piano da rifare)."""
    today = today or date.today()
    ex = db.exam(con, eid)
    if ex["options"]["attivo"] == on:
        return None
    others = [e for e in multi.active(db.exams(con), today) if e["id"] != eid and e["options"].get("combinato")]
    opts = dict(ex["options"], attivo=on)
    if on and opts.get("combinato") and others:           # mentre era spento la divisione può essere cambiata
        opts["combinato"] = others[0]["options"]["combinato"]
    db.update_exam(con, eid, options=opts)
    if not ex["options"].get("combinato") or not others or not ex["exam_date_d"] or ex["exam_date_d"] <= today:
        return None
    return adapt(con, others[0]["id"], today, "esame acceso" if on else "esame spento")["nuovi_spostati"]


def needs_daily_adapt(con, eid: int, today: date | None = None) -> bool:
    """Vero se ci sono argomenti nuovi rimasti indietro (giorni saltati) e oggi non si è ancora adattato."""
    today = today or date.today()
    ex = db.exam(con, eid)
    if ex["options"].get("ultimo_adattamento") == today.isoformat():
        return False
    return any(c["due"] is None and not c["suspended"] and c["planned_date"] and c["planned_date"] < today.isoformat()
               for c in db.chapters(con, eid))
