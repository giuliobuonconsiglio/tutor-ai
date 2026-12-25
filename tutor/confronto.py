"""Confronto prima di decidere: lo stesso esame senza far contare le priorità, con quelle predefinite e con le tue.

Ogni piano si simula da oggi all'esame con le stesse regole dell'app (date, ritmo, calendario, ripassi FSRS) e a parità di
fortuna. Il risultato è la quota di domande a cui sapresti rispondere, che dipende da che cosa chiedono davvero: giudicare le
tue priorità solo con le tue priorità darebbe sempre ragione a te. Perciò ogni piano è valutato in più ipotesi:
- hai ragione tu, ha ragione la priorità predefinita, oppure gli argomenti escono tutti con la stessa frequenza;
- se ci sono abbastanza domande vere («Domande d'esame»), valgono quelle, che non dipendono da nessuna delle due.
In più si prova un imprevisto: restano fuori gli ultimi argomenti del piano. Non usa DeepSeek e non cambia nulla.
"""
from __future__ import annotations

from datetime import date

from fsrs import Card

from . import asked, db, multi, oral, planner, simulate, srs

PLANS = {"senza": "Senza farle contare", "predefinite": "Con le predefinite", "tue": "Con le tue"}
BEHIND = 0.25           # quota di argomenti nuovi che resta fuori nell'imprevisto
SMALL = 0.01            # sotto un punto percentuale la differenza non conta: è più piccola dell'errore della stima
MIN_ASKED = 20          # domande vere collegate ai capitoli da cui si giudica con quelle


def defaults(ex: dict, chs: list[dict]) -> dict[int, str]:
    """Priorità predefinita di ogni argomento: quella di DeepSeek (o delle domande d'esame) prima delle tue modifiche."""
    plan = {}
    for a in (ex["plan"] or {}).get("argomenti", []):
        plan[a.get("id")] = a.get("predefinita") or a.get("priorita")
    out = {}
    for c in chs:
        p = (c.get("priority_auto") or plan.get(c["id"])) if c["priority_set"] else c["priority"]
        out[c["id"]] = p if p in planner.PRIORITY_RANK else "media"
    return out


def _dates(con, ex: dict, chs: list[dict], today: date) -> dict[int, date]:
    """Giorni di studio iniziale che avrebbe il piano con queste opzioni e priorità (come adapt.adapt)."""
    o = ex["options"]
    if o.get("combinato") and (exs := multi.combined(con, today)):
        c = exs[0]["options"]["combinato"]
        exams = [multi.load_exam(con, dict(e, options=o), chs=chs) if e["id"] == ex["id"] else multi.load_exam(con, e) for e in exs]
        return multi.run(exams, today, c["minuti"], c["quota"], c.get("finali", multi.FINAL_DAYS))["date"]
    new = [c for c in planner.adapt_order(chs, o.get("ordine_sbobine", True), bool(o.get("priorita_nel_piano"))) if c["due"] is None]
    got, _ = planner.distribute([{"id": c["id"], "minuti": planner.est_minutes(c["text"])} for c in new], today, ex["exam_date_d"], o)
    return {k: date.fromisoformat(v) for k, v in got.items()}


def _simulate(ex: dict, chs: list[dict], dates: dict[int, date], today: date, log: list[dict], runs: int, seed: int) -> dict:
    o, exam = ex["options"], ex["exam_date_d"]
    cards = []
    for c in chs:
        card, due = c["card_json"], date.fromisoformat(c["due"]) if c["due"] else None
        if card and due:
            card, due = srs.reschedule(card, due, today, srs.for_priority(o, c["priority"]), exam)
        cards.append(simulate.SimCard(c["id"], Card.from_json(card) if card else None, due, planner.est_minutes(c["text"]),
                                      planner.review_minutes(c["text"]), planner.page_count(c), c["priority"], dates.get(c["id"])))
    fp, rp = simulate.rating_probs(log)
    recall: dict[int, float] = {}
    rows = simulate.run(cards, today, (exam - today).days + 1, o, 0, int(o["max_ripassi_al_giorno"]), float(o["ritenzione_desiderata"]),
                        int(o["intervallo_massimo"]), runs=runs, seed=seed, first_probs=fp, recall_probs=rp, exam=exam, recall=recall)
    worst = max(rows, key=lambda r: r["minuti"])
    return {"ricordo": recall, "giorni": rows, "ripassi": sum(r["ripassi"] for r in rows), "minuti": sum(r["minuti"] for r in rows),
            "picco": worst["minuti"], "picco_giorno": worst["giorno"], "picco_pagine": worst["p_nuove"] + worst["p_ripasso"]}


def score(recall: dict[int, float], weights: dict[int, float]) -> float:
    """Quota di domande a cui sapresti rispondere, se ogni argomento esce in proporzione al suo peso."""
    return sum(recall.get(i, 0) * w for i, w in weights.items()) / (sum(weights.values()) or 1)


def compare(con, eid: int, today: date, runs: int = 40, seed: int = 1) -> dict | None:
    """Simula i tre piani. None se non c'è una data d'esame futura o non ci sono argomenti."""
    ex = db.exam(con, eid)
    chs = [c for c in db.chapters(con, eid) if not c["suspended"]]
    if not chs or not ex["exam_date_d"] or ex["exam_date_d"] <= today:
        return None
    auto, mine = defaults(ex, chs), {c["id"]: c["priority"] for c in chs}
    before = ex["options"].get("date_prima") or {}       # se ora contano: l'ordine che c'era prima
    base = [dict(c, planned_date=before.get(str(c["id"]), c["planned_date"])) for c in chs]
    log = db.revlog(con, exam_id=eid)
    plans = {}
    for name in PLANS:
        if name == "tue" and mine == auto:                # nessuna modifica tua: è lo stesso piano
            plans[name] = plans["predefinite"]
            continue
        e = dict(ex, options=dict(ex["options"], priorita_nel_piano=name != "senza"))
        cs = [dict(c, priority=(auto if name == "predefinite" else mine)[c["id"]]) for c in base]
        dates = _dates(con, e, cs, today)
        plans[name] = _simulate(e, cs, dates, today, log, runs, seed)
        order = sorted((c["id"] for c in planner.adapt_order(cs, e["options"].get("ordine_sbobine", True), name != "senza") if c["id"] in dates),
                       key=lambda i: dates[i])
        kept = {i: dates[i] for i in order[:len(order) - round(len(order) * BEHIND)]}
        plans[name]["indietro"] = _simulate(e, cs, kept, today, log, runs, seed)["ricordo"]
    cnt = {k: v for k, v in asked.counts(con, eid).items() if k in mine}
    views = {"tue": {i: oral.PRIORITY[p] for i, p in mine.items()}, "predefinite": {i: oral.PRIORITY[p] for i, p in auto.items()},
             "uguali": {i: 1.0 for i in mine}}
    if sum(cnt.values()) >= MIN_ASKED:
        views["domande"] = {i: 0.5 + cnt.get(i, 0) for i in mine}       # 0,5: anche chi non è mai uscito può uscire
    return {"piani": plans, "ipotesi": views, "tue": mine, "predefinite": auto, "domande": sum(cnt.values()),
            "diverse": [c["id"] for c in chs if mine[c["id"]] != auto[c["id"]]],
            "voti": {n: {v: (score(p["ricordo"], w), score(p["indietro"], w)) for v, w in views.items()} for n, p in plans.items()}}


def by_level(recall: dict[int, float], levels: dict[int, str]) -> dict[str, float | None]:
    """Ricordo medio degli argomenti ad alta, media e bassa priorità."""
    out = {}
    for p in planner.PRIORITY_RANK:
        xs = [recall[i] for i, q in levels.items() if q == p]
        out[p] = sum(xs) / len(xs) if xs else None
    return out


def _pt(x: float) -> str:
    n = f"{abs(x) * 100:.1f}".replace(".", ",").removesuffix(",0")
    return f"{n} {'domanda' if n == '1' else 'domande'} su 100"


def _pair(res: dict, a: str, b: str) -> tuple[str, str]:
    """a rispetto a b → (meglio|peggio|uguale|dipende, spiegazione). Con abbastanza domande vere decidono quelle;
    altrimenti si guarda che cosa succede se hai ragione tu e se non ce l'hai."""
    names = {"tue": "se hai ragione tu" if res["diverse"] else "se le priorità sono giuste", "predefinite": "se hanno ragione le predefinite",
             "uguali": "se gli argomenti escono tutti allo stesso modo", "domande": f"sulle {res['domande']} domande vere raccolte"}
    views = ["domande"] if "domande" in res["ipotesi"] else [a, "predefinite" if b == "predefinite" else "uguali"]
    diffs = [[res["voti"][a][v][k] - res["voti"][b][v][k] for v in views] for k in (0, 1)]
    k = next((k for k in (0, 1) if max(map(abs, diffs[k])) >= SMALL), None)
    if k is None:
        return "uguale", "La differenza è meno di una domanda su 100, anche se resti indietro: troppo piccola per contare."
    d = diffs[k]

    def side(x: float) -> str:
        return "non cambia quasi nulla" if abs(x) < SMALL else f"{'guadagni' if x > 0 else 'perdi'} {_pt(x)}"
    text = "; ".join(f"{names[v]} {side(x)}" for v, x in zip(views, d))
    start = "Finendo il programma:" if k == 0 else "Se finisci il programma non cambia quasi nulla. Se invece resti indietro:"
    kind = "dipende" if max(d) >= SMALL and min(d) <= -SMALL else "meglio" if max(d) >= SMALL else "peggio"
    return kind, f"{start} {text}."


def verdict(res: dict) -> list[dict]:
    """Le risposte alle due domande: usare le tue o le predefinite (solo se differiscono), e farle contare o no."""
    out, use = [], "tue"
    if res["diverse"]:
        kind, text = _pair(res, "tue", "predefinite")
        use = "predefinite" if kind == "peggio" else "tue"
        out.append({"domanda": "Le tue o le predefinite?", "tipo": kind, "testo": text, "risposta": {
            "meglio": "Meglio le tue", "peggio": "Meglio le predefinite", "uguale": "Si equivalgono",
            "dipende": "Dipende da chi ha ragione su cosa chiedono"}[kind]})
    kind, text = _pair(res, use, "senza")
    extra = (res["piani"][use]["minuti"] - res["piani"]["senza"]["minuti"]) / 60
    if abs(extra) >= 1:
        text += f" In tutto {'richiede' if extra > 0 else 'fa risparmiare'} circa {abs(extra):.0f} ore" + (" in più." if extra > 0 else ".")
    out.append({"domanda": "Farle contare nel piano?", "tipo": kind, "testo": text, "risposta": {
        "meglio": "Conviene, soprattutto se rischi di restare indietro" if "resti indietro:" in text else "Conviene", "peggio": "Non conviene", "uguale": "Cambia troppo poco per contare",
        "dipende": "Dipende da quanto le priorità sono giuste"}[kind]})
    return out
