import json
from pathlib import Path
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from tutor import db, evaluate, fluency, planner, srs, text_extract
from tutor.transcribe import Transcript, Word


def make_transcript(spec):
    """spec: lista di (parola, durata_parola, pausa_dopo)."""
    t, words = 0.0, []
    for w, d, gap in spec:
        words.append(Word(w, t, t + d, 0.9))
        t += d + gap
    return Transcript(" ".join(s[0] for s in spec), words, t)


FLUENT = make_transcript([(w, 0.3, 0.1) for w in (
    "il nefrone è l'unità funzionale del rene ed è formato dal glomerulo e dal tubulo "
    "il glomerulo filtra il plasma e produce la preurina").split()] * 4)

HESITANT = make_transcript(
    [("il", .3, .1), ("nefrone", .4, 2.5), ("ehm", .5, .3), ("è", .2, .1), ("è", .2, 3.5),
     ("cioè", .3, .2), ("l'unità", .4, .1), ("funzionale", .5, 1.2), ("uhm", .4, .2),
     ("del", .2, .1), ("rene", .3, 4.0), ("che", .2, .1), ("la", .2, .1), ("che", .2, .1),
     ("la", .2, .1), ("glomerulo", .5, .1)])


def test_fluent_scores_higher_than_hesitant():
    mf, mh = fluency.compute(FLUENT), fluency.compute(HESITANT)
    assert mf.fluency_score > 85
    assert mh.fluency_score < 50
    assert mh.hard_fillers == 2 and mh.soft_fillers == 1
    assert mh.n_pauses_long == 2 and mh.n_pauses_medium == 1
    assert mh.repetitions == 2          # "è è" + "che la che la"
    assert mh.longest_pause_s == 4.0


def test_annotate_marks_long_pauses():
    a = fluency.annotate(HESITANT)
    assert "nefrone [pausa 2.5s] ehm" in a
    assert "[pausa 0.1s]" not in a


RUBRIC = evaluate.load_rubric()
CLIN = RUBRIC["profili"]["clinico"]["criteri"]


@pytest.fixture(autouse=True)
def _tmp_data_dir(tmp_path, monkeypatch):
    """Ogni test ha la sua cartella dati (cache dell'indice inclusa)."""
    from tutor import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)


def fake_client(payloads):
    calls = []

    def create(**kw):
        calls.append(kw)
        content = payloads[min(len(calls) - 1, len(payloads) - 1)]
        if callable(content):
            content = content(kw)
        finish = "stop"
        if isinstance(content, tuple):
            content, finish = content
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=finish)])
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))), calls


def eval_json(score=8, errors=()):
    return json.dumps({"punteggi": [{"criterio_id": c["id"], "punteggio": score, "motivazione": "ok"} for c in CLIN],
                       "errori": list(errors), "giudizio_del_commissario": "Bene.",
                       "domande_del_professore": ["Perché?"]})


# ------------------------------------------------------------------ valutazione e voto
def test_evaluate_clinical_profile_and_grade():
    client, calls = fake_client([eval_json(8)])
    m = fluency.compute(HESITANT).to_dict()
    ev = evaluate.evaluate("Scompenso cardiaco", "Lo scompenso…", fluency.annotate(HESITANT), m,
                           "clinico", "Medicina interna", RUBRIC, client=client, model="x")
    assert ev["totale"] == 80.0
    assert ev["esito"]["voto"] == 24 and ev["esito"]["superato"] and ev["esito"]["giudizio"] == "Discreto"
    sysmsg, user = calls[0]["messages"][0]["content"], calls[0]["messages"][1]["content"]
    assert "commissario" in sysmsg and "diagnosi differenziale" in sysmsg and "Medicina interna" in sysmsg
    assert "[pausa 2.5s]" in user and "json" in user and '"pauses"' not in user


def test_grade_rules():
    rules = RUBRIC["voto"]
    perfect = [{"criterio_id": c["id"], "punteggio": 10} for c in CLIN]
    assert evaluate.grade_30(100, [], perfect, rules)["lode"]
    assert not evaluate.grade_30(100, [{"gravita": "moderata"}], perfect, rules)["lode"]
    g = evaluate.grade_30(95, [{"gravita": "grave"}], perfect, rules)
    assert g["voto"] <= 24 and not g["lode"]
    assert not evaluate.grade_30(55, [], perfect, rules)["superato"]
    assert evaluate.grade_30(60, [], perfect, rules)["voto"] == 18
    assert evaluate.voto_str(evaluate.grade_30(100, [], perfect, rules)) == "30 e lode"


def test_preclinical_profile_needs_its_criteria():
    client, _ = fake_client([eval_json(7)] * 2)  # criteri clinici: mancano 'meccanismi' e 'collegamenti'
    with pytest.raises(RuntimeError):
        evaluate.evaluate("t", "x", "y", fluency.compute(FLUENT).to_dict(), "preclinico", "", RUBRIC, client=client, model="x")


def test_evaluate_retries_on_bad_json():
    client, calls = fake_client(["non json", eval_json(8)])
    ev = evaluate.evaluate("t", "x", "y", fluency.compute(FLUENT).to_dict(), "clinico", "", RUBRIC, client=client, model="x")
    assert len(calls) == 2 and ev["totale"] == 80.0


# ------------------------------------------------------------------ FSRS
def test_srs_like_anki():
    d0 = date(2026, 1, 10)
    opts = dict(db.DEFAULT_OPTIONS, fuzz=False, livelli_settimana={str(i): "normale" for i in range(7)})
    p = srs.preview(None, d0, opts)
    assert p[1] == 1 and p[1] <= p[2] <= p[3] < p[4]
    card, due = srs.review(None, 3, d0, opts)
    card2, due2 = srs.review(card, 3, due, opts)
    assert (due2 - due).days > (due - d0).days        # intervalli crescenti
    _, due_again = srs.review(card2, 1, due2, opts)
    assert due_again == due2 + timedelta(days=1)      # "Di nuovo" → domani
    assert srs.suggested_rating(55) == 1 and srs.suggested_rating(70) == 2
    assert srs.suggested_rating(80) == 3 and srs.suggested_rating(95) == 4


def test_srs_never_after_exam():
    d0, exam = date(2026, 1, 10), date(2026, 1, 20)
    opts = dict(db.DEFAULT_OPTIONS, fuzz=False)
    card = None
    card, due = srs.review(card, 4, d0, opts, exam)
    assert due < exam
    # bilanciamento: sceglie il giorno meno carico nella finestra finale
    load = {date(2026, 1, 19): 5, date(2026, 1, 18): 5, date(2026, 1, 17): 0, date(2026, 1, 16): 5}
    _, due = srs.review(card, 4, d0, opts, exam, load)
    assert due == date(2026, 1, 17)


def test_one_final_review_and_no_spike_before_exam():
    from tutor import simulate
    exam = date(2026, 2, 14)
    opts = dict(db.DEFAULT_OPTIONS, fuzz=False, livelli_settimana={str(i): "normale" for i in range(7)})
    card, due = srs.review(None, 4, exam - timedelta(days=10), opts, exam)
    assert exam - timedelta(days=7) <= due < exam                 # ripasso finale nell'ultima settimana…
    card, after = srs.review(card, 3, due, opts, exam)
    assert after >= exam                                          # …e poi basta
    assert srs.review(card, 1, due, opts, exam)[1] == due + timedelta(days=1)     # «Di nuovo» torna domani
    cards = [simulate.SimCard(i, None, None, 20, 8) for i in range(58)]
    rows = simulate.run(cards, date(2026, 1, 5), 40, opts, 4, 200, 0.85, 180, exam=exam)
    study = max(r["ripassi"] + r["nuovi"] for r in rows[:-7])
    assert max(r["ripassi"] for r in rows[-7:]) <= study * 1.5
    assert sum(r["ripassi"] for r in rows[-7:]) <= 58 * 1.5


# ------------------------------------------------------------------ piano
TOPICS = [{"id": i, "titolo": f"T{i}", "parole": 1500, "minuti": 40, "anteprima": ""} for i in range(1, 11)]


def test_fallback_plan_respects_deadline_and_rest():
    today, exam = date(2026, 1, 5), date(2026, 2, 14)   # 40 giorni
    plan = planner.fallback_plan(TOPICS, today, exam, db.DEFAULT_OPTIONS)
    days = [date.fromisoformat(a["data_studio"]) for a in plan["argomenti"]]
    assert len(days) == 10 and days == sorted(days)
    assert max(days) <= planner.intro_deadline(today, exam)
    assert all(d.weekday() != 6 for d in days)


def test_ai_plan_validated_and_completed():
    today, exam = date(2026, 1, 5), date(2026, 2, 14)
    resp = {"strategia": "s", "fasi": [], "argomenti": [
        {"id": i, "data_studio": "2025-12-01" if i == 1 else "2026-01-10", "priorita": "alta" if i < 3 else "xx"}
        for i in range(1, 10)]}  # manca l'id 10, data passata per l'id 1, priorità non valida
    client, calls = fake_client([json.dumps(resp)])
    plan = planner.make_plan("Esame", "clinico", TOPICS, today, exam, db.DEFAULT_OPTIONS, cli=client)
    by = {a["id"]: a for a in plan["argomenti"]}
    assert set(by) == set(range(1, 11))
    assert by[1]["data_studio"] == "2026-01-05" and by[1]["priorita"] == "alta" and by[5]["priorita"] == "media"


def test_plan_prompt_includes_personal_hints():
    today, exam = date(2026, 1, 5), date(2026, 2, 14)
    resp = {"strategia": "s", "fasi": [], "argomenti": [{"id": i, "data_studio": "2026-01-10", "priorita": "media"}
                                                         for i in range(1, 11)]}
    client, calls = fake_client([json.dumps(resp)])
    opts = dict(db.DEFAULT_OPTIONS, indicazioni_piano="Lascia la NPI per ultima")
    planner.make_plan("Esame", "clinico", TOPICS, today, exam, opts, cli=client)
    assert "Lascia la NPI per ultima" in calls[0]["messages"][-1]["content"]
    client, calls = fake_client([json.dumps(resp)])
    planner.make_plan("Esame", "clinico", TOPICS, today, exam, db.DEFAULT_OPTIONS, cli=client)
    assert "Indicazioni personali" not in calls[0]["messages"][-1]["content"]


def test_ai_split_locates_boundaries():
    text = ("Lo scompenso cardiaco è una sindrome clinica in cui il cuore non riesce a garantire la gittata. " * 30 +
            "La cardiopatia ischemica comprende angina stabile, instabile e infarto miocardico acuto. " * 30)
    resp = {"argomenti": [{"titolo": "Scompenso", "inizio": "Lo scompenso cardiaco è una sindrome clinica"},
                          {"titolo": "Ischemia", "inizio": "La  cardiopatia ischemica comprende angina"}]}
    client, _ = fake_client([json.dumps(resp)])
    parts = planner.ai_split(text, cli=client)
    assert [p[0] for p in parts] == ["Scompenso", "Ischemia"]
    assert parts[1][1].startswith("La cardiopatia ischemica")
    assert planner.words(parts[0][1]) + planner.words(parts[1][1]) == planner.words(text)


# ------------------------------------------------------------------ archivio e coda
def test_db_queue_like_anki(tmp_path):
    con = db.connect(tmp_path / "t.db")
    t = date.today()
    eid = db.add_exam(con, "Medicina interna", t + timedelta(days=30), "clinico", {"nuovi_al_giorno": 2})
    ids = [db.add_chapter(con, eid, f"C{i}", "testo " * 100, i) for i in range(4)]
    db.update_chapter(con, ids[3], planned_date=(t + timedelta(days=5)).isoformat())   # futuro: non oggi
    ex = db.exam(con, eid)
    q = db.queue(con, eid, ex["options"])
    assert [c["id"] for c in q["nuovi"]] == ids[:2] and q["ripassi"] == []
    # studio il primo: la quota di nuovi scende
    sid = db.add_session(con, ids[0], "", FLUENT.to_dict(), "x", {"fluency_score": 90}, {"totale": 85, "esito": {"voto": 26}})
    card, due = srs.review(None, 3, t, ex["options"], ex["exam_date_d"])
    db.apply_rating(con, sid, ids[0], 3, card, due, 85)
    q = db.queue(con, eid, ex["options"])
    assert [c["id"] for c in q["nuovi"]] == [ids[1]]
    # rimanda e sospendi
    db.update_chapter(con, ids[1], buried_until=(t + timedelta(days=1)).isoformat())
    db.update_chapter(con, ids[2], suspended=1)
    assert db.queue(con, eid, ex["options"])["nuovi"] == []
    # il ripasso compare quando scade
    q = db.queue(con, eid, ex["options"], today=due)
    assert ids[0] in [c["id"] for c in q["ripassi"]]
    db.reset_chapter(con, ids[0])
    assert db.chapter(con, ids[0])["due"] is None
    assert db.sessions(con, exam_id=eid)[0]["voto"] == 26


def test_v1_database_is_backed_up(tmp_path):
    import sqlite3
    p = tmp_path / "tutor.db"
    old = sqlite3.connect(p)
    old.execute("CREATE TABLE chapters (id INTEGER PRIMARY KEY, title TEXT)")
    old.commit(); old.close()
    con = db.connect(p)
    assert (tmp_path / "tutor_v1_backup.db").exists()
    assert db.exams(con) == []


def test_split_chapters():
    txt = "# Il rene\nanatomia...\n# Il nefrone\nfunzione...\nCapitolo 3 Filtrazione\nGFR..."
    parts = text_extract.split_chapters(txt)
    assert [p[0] for p in parts] == ["Il rene", "Il nefrone", "Capitolo 3 Filtrazione"]


def test_model_reported():
    from tutor import deepseek
    client, _ = fake_client([eval_json(8)])
    ev = evaluate.evaluate("t", "x", "y", fluency.compute(FLUENT).to_dict(), "clinico", "", RUBRIC, client=client, model="deepseek-flash")
    assert ev["modello_usato"] == "deepseek-flash"
    assert deepseek.is_v41_flash("deepseek-v4.1-flash-1214") and deepseek.is_v41_flash("deepseek-flash")
    assert not deepseek.is_v41_flash("deepseek-v4-pro")


def test_model_selection(tmp_path, monkeypatch):
    from tutor import deepseek
    monkeypatch.setattr(deepseek, "SETTINGS", tmp_path / "s.json")
    assert deepseek.current_model() == "deepseek-flash"
    deepseek.set_model("deepseek-v4-pro")
    assert deepseek.current_model() == "deepseek-v4-pro"
    client, calls = fake_client([eval_json(8)])
    ev = evaluate.evaluate("t", "x", "y", fluency.compute(FLUENT).to_dict(), "clinico", "", RUBRIC, client=client)
    assert calls[0]["model"] == "deepseek-v4-pro" and ev["modello_usato"] == "deepseek-v4-pro"


def test_usage_recorded_with_cost(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from tutor import usage
    db_path = tmp_path / "u.db"
    u = SimpleNamespace(prompt_tokens=10000, completion_tokens=2000, prompt_cache_hit_tokens=4000,
                        prompt_cache_miss_tokens=6000, completion_tokens_details=SimpleNamespace(reasoning_tokens=500))
    resp = SimpleNamespace(usage=u, model="deepseek-flash")
    usage.record(resp, "deepseek-flash", "valutazione", "Nefrone", path=db_path)
    r = usage.rows(db_path)[0]
    assert (r["prompt_tokens"], r["cache_hit_tokens"], r["completion_tokens"], r["reasoning_tokens"]) == (10000, 4000, 2000, 500)
    full = (4000 * 0.006 + 6000 * 0.30 + 2000 * 1.20) / 1e6
    assert abs(r["cost_usd"] - (full if r["peak"] else full / 2)) < 1e-12
    assert usage.is_peak(datetime(2026, 12, 18, 7, tzinfo=timezone.utc))          # venerdì 07 UTC
    assert not usage.is_peak(datetime(2026, 12, 19, 7, tzinfo=timezone.utc))      # sabato
    assert usage.cost("deepseek-v4-pro", 0, 1_000_000, 0, True) == 1.32
    usage.clear(db_path)
    assert usage.rows(db_path) == []


def test_clear_plan(tmp_path):
    con = db.connect(tmp_path / "t.db")
    t = date.today()
    eid = db.add_exam(con, "E", t + timedelta(days=20), "clinico")
    a, b = db.add_chapter(con, eid, "A", "x"), db.add_chapter(con, eid, "B", "y")
    db.update_chapter(con, a, planned_date=t.isoformat(), priority="alta")
    db.update_exam(con, eid, plan={"strategia": "s", "argomenti": []})
    sid = db.add_session(con, b, "", FLUENT.to_dict(), "x", {"fluency_score": 1}, {"totale": 70})
    card, due = srs.review(None, 3, t, db.DEFAULT_OPTIONS)
    db.apply_rating(con, sid, b, 3, card, due, 70)
    db.clear_plan(con, eid)
    assert db.exam(con, eid)["plan"] is None and db.chapter(con, a)["planned_date"] is None
    assert db.chapter(con, a)["priority"] == "media" and db.chapter(con, b)["due"] is not None
    db.clear_plan(con, eid, reset_progress=True)
    assert db.chapter(con, b)["due"] is None and db.sessions(con, exam_id=eid) == []
    assert len(db.chapters(con, eid)) == 2


def test_exam_cost_estimate():
    from tutor import estimate
    t = date(2026, 1, 1)
    opts = dict(db.DEFAULT_OPTIONS)
    n = estimate.reps_until_exam(t, t + timedelta(days=40), opts)
    assert 3 <= n <= 8
    assert estimate.reps_until_exam(t, t + timedelta(days=5), opts) < n
    chs = [{"text": "parola " * 2000, "planned_date": t.isoformat(), "due": None, "suspended": 0} for _ in range(10)]
    tok = estimate.exam_tokens(chs, t + timedelta(days=40), opts, today=t)
    flash = estimate.exam_cost(tok, "deepseek-flash")
    pro = estimate.exam_cost(tok, "deepseek-v4-pro")
    assert flash[0] * 2 == pytest.approx(flash[1]) and pro[1] > flash[1] * 2
    assert 0.01 < flash[1] < 5


# ------------------------------------------------------------------ calendario e adattamento
CAL = dict(db.DEFAULT_OPTIONS, fuzz=False, minuti_al_giorno=120,
           livelli_settimana={"0": "normale", "1": "normale", "2": "normale", "3": "normale", "4": "normale",
                              "5": "ridotto", "6": "riposo"},
           giorni_speciali={"2026-01-07": "riposo", "2026-01-08": "ridotto"})


def test_agenda_levels_and_holidays():
    from tutor import agenda
    assert agenda.level(date(2026, 1, 11), CAL) == "riposo"          # domenica
    assert agenda.level(date(2026, 1, 7), CAL) == "riposo"           # data speciale (mercoledì)
    assert agenda.capacity(date(2026, 1, 8), CAL) == 60              # ridotto = 50%
    assert agenda.capacity(date(2026, 1, 5), CAL) == 120
    h = agenda.italian_holidays(date(2026, 1, 1), date(2026, 12, 31))
    assert h["2026-04-05"] == "Pasqua" and h["2026-04-06"] == "Pasquetta" and "2026-12-25" in h
    # opzioni della versione precedente
    assert agenda.weekday_levels({"giorni_riposo": [5, 6]})[5] == "riposo"


def test_reviews_never_on_rest_days():
    from tutor import agenda
    d0, exam = date(2026, 1, 5), date(2026, 3, 1)
    card = None
    day = d0
    while day < exam - timedelta(days=1):
        card, due = srs.review(card, 3, day, CAL, exam)
        if (exam - day).days <= agenda.FINAL_WINDOW:      # ripasso finale fatto: il prossimo è dopo l'esame
            assert due >= exam
            break
        assert not agenda.is_rest(due, CAL) and due < exam
        day = due
    # "Di nuovo" il sabato → domani sarebbe domenica (riposo) → lunedì
    _, due = srs.review(card, 1, date(2026, 1, 10), CAL, exam)
    assert due == date(2026, 1, 12)


def test_plan_respects_calendar_capacity():
    from tutor import agenda
    today, exam = date(2026, 1, 5), date(2026, 2, 20)
    plan = planner.fallback_plan(TOPICS, today, exam, CAL)
    days = [date.fromisoformat(a["data_studio"]) for a in plan["argomenti"]]
    assert not any(agenda.is_rest(d, CAL) for d in days)
    per_day = {}
    for a in plan["argomenti"]:
        per_day[a["data_studio"]] = per_day.get(a["data_studio"], 0) + 40
    # ogni giorno: al massimo la quota per i nuovi (+ mezzo argomento di tolleranza)
    for d, m in per_day.items():
        assert m <= agenda.capacity(date.fromisoformat(d), CAL) * planner.NEW_SHARE + 20


def test_adapt_moves_plan_and_reviews(tmp_path):
    from tutor import adapt, agenda
    con = db.connect(tmp_path / "t.db")
    t = date(2026, 1, 5)
    eid = db.add_exam(con, "E", date(2026, 2, 20), "clinico", {"minuti_al_giorno": 120})
    ids = [db.add_chapter(con, eid, f"C{i}", "parola " * 1500, i) for i in range(6)]
    ex = db.exam(con, eid)
    plan = planner.fallback_plan([{"id": i, "minuti": 40} for i in ids], t, ex["exam_date_d"], ex["options"])
    for a in plan["argomenti"]:
        db.update_chapter(con, a["id"], planned_date=a["data_studio"])
    card, due = srs.review(None, 3, t, ex["options"], ex["exam_date_d"])
    db.apply_rating(con, None, ids[0], 3, card, due, 80, today=t)
    # l'utente dichiara riposo proprio il giorno del ripasso e i primi giorni di studio
    rest_days = {due.isoformat(): "riposo", "2026-01-06": "riposo"}
    db.update_exam(con, eid, options=dict(ex["options"], giorni_speciali=rest_days))
    r = adapt.adapt(con, eid, t)
    ex = db.exam(con, eid)
    assert r["ripassi_spostati"] == 1
    for c in db.chapters(con, eid):
        d = date.fromisoformat(c["due"] or c["planned_date"])
        assert not agenda.is_rest(d, ex["options"])
    # giorni saltati: due giorni dopo, gli argomenti rimasti indietro vengono ridistribuiti da oggi
    later = date(2026, 1, 9)
    assert adapt.needs_daily_adapt(con, eid, later)
    adapt.adapt(con, eid, later)
    assert all(c["planned_date"] >= later.isoformat() for c in db.chapters(con, eid) if c["due"] is None)
    assert not adapt.needs_daily_adapt(con, eid, later)


def test_queue_on_rest_and_reduced_days(tmp_path):
    con = db.connect(tmp_path / "t.db")
    eid = db.add_exam(con, "E", date(2026, 2, 20), "clinico", dict(CAL, max_ripassi_al_giorno=10))
    db.add_chapter(con, eid, "A", "x")
    ex = db.exam(con, eid)
    assert db.queue(con, eid, ex["options"], today=date(2026, 1, 11))["riposo"]      # domenica
    q = db.queue(con, eid, ex["options"], today=date(2026, 1, 10))                    # sabato ridotto
    assert q["ridotto"] and len(q["nuovi"]) == 1


# ------------------------------------------------------------------ ritmo in argomenti, revlog, simulatore
def test_new_caps_follow_topics_per_day_and_calendar():
    from tutor import agenda
    opts = dict(db.DEFAULT_OPTIONS, nuovi_al_giorno=2,
                livelli_settimana={"0": "normale", "1": "normale", "2": "normale", "3": "normale", "4": "normale",
                                   "5": "ridotto", "6": "riposo"}, fattore_ridotto=0.5)
    start = date(2026, 1, 5)  # lunedì
    days = agenda.study_days(start, start + timedelta(days=13), opts)
    caps = planner.new_caps(days, opts)
    assert caps[:6] == [2, 2, 2, 2, 2, 1] and len(days) == 12
    topics = [{"id": i, "minuti": 30} for i in range(11)]
    dates, overload = planner.distribute(topics, start, start + timedelta(days=40), opts)
    per = {}
    for d in dates.values():
        per[d] = per.get(d, 0) + 1
    assert max(per.values()) == 2 and per["2026-01-10"] == 1 and "2026-01-11" not in per
    assert planner.suggest_new_per_day(60, start, start + timedelta(days=20), opts) >= 4


def test_revlog_and_card_info():
    from tutor import cardinfo
    con = db.connect(":memory:")
    t = date(2026, 1, 5)
    eid = db.add_exam(con, "E", t + timedelta(days=30), "clinico", dict(db.DEFAULT_OPTIONS))
    cid = db.add_chapter(con, eid, "Scompenso", "testo " * 500)
    opts = db.exam(con, eid)["options"]
    for off, r in [(0, 3), (3, 1), (4, 3)]:
        ch = db.chapter(con, cid)
        cj, due = srs.review(ch["card_json"], r, t + timedelta(days=off), opts, t + timedelta(days=30))
        db.apply_rating(con, None, cid, r, cj, due, 70, t + timedelta(days=off))
    log = db.revlog(con, cid)
    assert [x["kind"] for x in log] == ["Nuovo", "Ripasso", "Riapprendimento"]
    assert log[0]["retrievability"] is None and 0 < log[1]["retrievability"] < 1 and log[2]["stability"] > 0
    curve = cardinfo.memory_curve(log, t + timedelta(days=5))
    assert curve and curve[0]["ricordo"] == 100
    s = cardinfo.summary(db.chapter(con, cid), log, t + timedelta(days=5))
    assert s["review"] == 3 and s["dimenticato"] == 1


def test_simulator_counts_reviews_and_memory():
    from tutor import simulate
    opts = dict(db.DEFAULT_OPTIONS)
    cards = [simulate.SimCard(i, None, None, 20, 8) for i in range(10)]
    rows = simulate.run(cards, date(2026, 1, 5), 30, opts, 2, 20, 0.9, 180, runs=3, exam=date(2026, 2, 4))
    assert len(rows) == 30
    assert abs(sum(r["nuovi"] for r in rows) - 10) < 1e-6
    assert sum(r["ripassi"] for r in rows) > 10
    s = simulate.summary(rows, 10)
    assert 0.5 < s["ritenzione_finale"] <= 1


def test_migration_v2_keeps_data(tmp_path):
    import sqlite3
    p = tmp_path / "t.db"
    con = db.connect(str(p))
    eid = db.add_exam(con, "E", date(2026, 2, 1), "clinico")
    cid = db.add_chapter(con, eid, "A", "x")
    con.execute("INSERT INTO sessions(chapter_id, created_at, rating, total, metrics_json) VALUES (?,?,?,?,?)",
                (cid, "2026-01-05T10:00:00", 3, 80, "{}"))
    con.execute("DROP TABLE revlog")
    con.execute("PRAGMA user_version = 2")
    con.commit()
    con.close()
    con = db.connect(str(p))
    assert db.exams(con) and len(db.revlog(con, cid)) == 1


# ------------------------------------------------------------------ indice dei capitoli
PSI = ("La schizofrenia è un disturbo psicotico cronico caratterizzato da deliri e allucinazioni. " * 60 +
       "Il disturbo bipolare alterna episodi maniacali ed episodi depressivi maggiori nel corso della vita. " * 60 +
       "L'autismo è un disturbo del neurosviluppo con deficit della comunicazione sociale e interessi ristretti. " * 60)


def test_build_index_reads_all_chunks_and_sections(monkeypatch):
    monkeypatch.setattr(planner, "INDEX_CHUNK_CHARS", 5000)
    seen = []

    def answer(kw):
        u = kw["messages"][-1]["content"]
        seen.append(u)
        caps = []
        if "La schizofrenia è un disturbo psicotico" in u and not caps:
            caps.append({"sezione": "Psichiatria", "titolo": "Schizofrenia", "inizio": "La schizofrenia è un disturbo psicotico cronico"})
        if "Il disturbo bipolare alterna" in u:
            caps.append({"sezione": "Psichiatria", "titolo": "Disturbo bipolare", "inizio": "Il disturbo bipolare alterna episodi maniacali"})
        if "L'autismo è un disturbo" in u:
            caps.append({"sezione": "Neuropsichiatria infantile", "titolo": "Autismo", "inizio": "L'autismo è un disturbo del neurosviluppo"})
        return json.dumps({"capitoli": caps or [{"sezione": "", "titolo": "x", "inizio": "zzzz non presente"}]})
    client, calls = fake_client([answer])
    chs = planner.build_index("psichiatria.pdf", PSI, cli=client)
    assert len(calls) == len(planner._chunks(PSI)) >= 3
    assert [c["titolo"] for c in chs] == ["Schizofrenia", "Disturbo bipolare", "Autismo"]
    assert chs[2]["sezione"] == "Neuropsichiatria infantile" and all(c["parole"] > 500 for c in chs)
    assert "Segmento in corso" in seen[1]


def test_build_index_error_is_explained():
    class Boom(Exception):
        status_code = 402
    def create(**kw):
        raise Boom("Insufficient Balance")
    cli = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    with pytest.raises(planner.IndexError_) as e:
        planner.build_index("a.pdf", PSI, cli=cli)
    assert "Credito DeepSeek esaurito" in str(e.value)


def test_local_index_splits_long_files_by_length():
    chs = planner.local_index("psicologia.pdf", "Parola di psicologia generale. " * 3000)
    assert len(chs) >= 4 and all(c["parole"] <= 3100 for c in chs)
    assert chs[0]["titolo"].startswith("psicologia – parte")


def _fixture_segs():
    d = json.loads((Path(__file__).parent / "fixtures" / "indice_psichiatria.json").read_text())
    segs = [{"file": f, "sezione": z, "titolo": t, "testo": "parola " * n, "parole": n} for f, z, t, n in d["segmenti"]]
    return segs, d["riferimento"]


def test_family_key_and_aspects():
    assert planner.same_family("Disturbo bipolare – clinica", "Disturbo bipolare – terapia")
    assert planner.same_family("Depressione: epidemiologia", "Depressione: clinica e diagnosi")
    assert planner.same_family("Disturbi d’ansia – aspetti generali", "Disturbi d’ansia: agorafobia")
    assert not planner.same_family("Disturbi della comunicazione", "Disturbi dello spettro autistico")
    assert not planner.same_family("Disturbi – clinica", "Disturbi dello spettro autistico")
    assert planner.is_aspect_title("Terapia farmacologica") and planner.is_aspect_title("Diagnosi differenziale")
    assert not planner.is_aspect_title("Sindrome di Down")


def test_parse_reference_from_riassunti_sommario():
    txt = "RIASSUNTI\nSommario\nDepressione: ........ 3\nPsicosi: ....... 33\nDisturbi da tic (DT): .... 45\n"
    assert planner.reference_from_text(txt).splitlines() == ["Depressione", "Psicosi", "Disturbi da tic (DT)"]
    assert planner.parse_reference("1. Depressione\n• ADHD\nSommario\n\n2025") == ["Depressione", "ADHD"]


def test_merge_family_runs_on_real_wrong_index():
    segs, _ = _fixture_segs()
    blocks = planner.merge_family_runs(segs)
    assert len(segs) == 128 and len(blocks) < 100
    bip = [b for b in blocks if b["titolo"].startswith("Disturbo bipolare")]
    assert len(bip) == 1 and bip[0]["segmenti"] == 4
    assert sum(b["parole"] for b in blocks) == sum(s["parole"] for s in segs)


def test_group_index_rejects_paragraphs_as_chapters_and_corrects():
    segs, ref = _fixture_segs()
    blocks = planner.merge_family_runs(segs)
    bad = json.dumps({"capitoli": [{"inizio": i, "titolo": b["titolo"]} for i, b in enumerate(blocks)]})

    def good(kw):   # 2° tentativo: un capitolo per voce, iniziando dove la sezione cambia malattia
        caps, last = [], None
        for i, b in enumerate(blocks):
            key = next((r for r in ref if planner.same_family(r, b["titolo"])), None)
            if i == 0 or b["file"] != blocks[i - 1]["file"] or (key and key != last) or (
                    b["file"] == "psicologia.pdf" and i % 5 == 0):
                caps.append({"inizio": i, "titolo": key or b["titolo"], "escludi": "Domande" in b["titolo"]})
                last = key
        return json.dumps({"capitoli": caps})
    client, calls = fake_client([bad, good])
    chs = planner.group_index(segs, cli=client)
    assert len(calls) == 2
    fb = calls[-1]["messages"][-1]["content"]
    assert "troppi" in fb and "paragrafi" in fb
    big = [c for c in chs if c["file"] == "psichiatria.pdf"]
    assert len(big) <= 34
    assert sum(c["parole"] for c in chs) == sum(s["parole"] for s in segs)


def test_group_index_falls_back_to_family_merge_when_deepseek_keeps_failing():
    segs = [{"file": "psi.pdf", "sezione": "Psichiatria", "titolo": t, "testo": f"{t} " * 400}
            for t in ["Psicosi – classificazione", "Schizofrenia – clinica", "Disturbi dello spettro della schizofrenia",
                      "ADHD – clinica"]]
    resp = json.dumps({"capitoli": [{"inizio": 0, "titolo": "Psicosi"}, {"inizio": 1, "titolo": "Psicosi – schizofrenia"},
                                    {"inizio": 2, "titolo": "Psicosi – spettro"}, {"inizio": 3, "titolo": "ADHD"}]})
    client, calls = fake_client([resp])
    chs = planner.group_index(segs, cli=client)
    assert len(calls) == 3            # DeepSeek riceve due volte gli errori, poi l'app ripara da sola
    assert "stessa malattia" in calls[-1]["messages"][-1]["content"]
    assert [c["titolo"] for c in chs] == ["Psicosi", "ADHD"]
    assert chs[0]["segmenti"] == 3 and "spettro" in chs[0]["testo"]


def test_group_index_with_reference_index():
    segs = [{"file": "psi.pdf", "sezione": "Psichiatria", "titolo": t, "testo": "parola " * 1500}
            for t in ["Disturbi d’ansia – generalità", "Disturbo di panico", "Fobia sociale", "Psicosi – classificazione",
                      "Schizofrenia – clinica"]]
    segs.append({"file": "psico.pdf", "sezione": "Psicologia", "titolo": "Memoria", "testo": "memoria " * 1500})
    first = json.dumps({"capitoli": [{"inizio": 0, "titolo": "Disturbi d'ansia"}, {"inizio": 1, "titolo": "Disturbo di panico"},
                                     {"inizio": 3, "titolo": "Psicosi"}, {"inizio": 5, "titolo": "Memoria"}]})
    second = json.dumps({"capitoli": [{"inizio": 0, "titolo": "Disturbi d'ansia"}, {"inizio": 3, "titolo": "Psicosi"},
                                      {"inizio": 5, "titolo": "Memoria", "sezione": "Psicologia"}]})
    client, calls = fake_client([first, second])
    chs = planner.group_index(segs, cli=client, reference="Disturbi d'ansia ....... 14\nPsicosi ....... 33")
    assert "INDICE DI RIFERIMENTO" in calls[0]["messages"][0]["content"] and "- Psicosi" in calls[0]["messages"][0]["content"]
    assert "Disturbo di panico" in calls[-1]["messages"][-1]["content"]
    assert [c["titolo"] for c in chs] == ["Disturbi d'ansia", "Psicosi", "Memoria"]
    assert chs[0]["segmenti"] == 3 and chs[2]["file"] == "psico.pdf"


def test_assign_pages_from_pdf_page_words():
    chs = [{"file": "a.pdf", "titolo": t, "testo": "parola " * n} for t, n in [("A", 1000), ("B", 500), ("C", 1500)]]
    planner.assign_pages(chs, {"a.pdf": [500] * 6})
    assert [c["pagine"] for c in chs] == [2, 1, 3]
    assert (chs[0]["pag_da"], chs[0]["pag_a"]) == (1, 2) and (chs[2]["pag_da"], chs[2]["pag_a"]) == (4, 6)
    assert planner.fmt_pages(chs[2]) == "3 pag. (p. 4–6)"


def test_extract_with_pages_estimates_for_txt():
    text, pw, est = text_extract.extract_with_pages("a.txt", ("parola " * 1000).encode())
    assert est and pw == [400, 400, 200]


def test_chapter_pages_saved_and_migrated(tmp_path):
    con = db.connect(str(tmp_path / "p.db"))
    eid = db.add_exam(con, "E", date(2026, 2, 1), "clinico")
    cid = db.add_chapter(con, eid, "A", "x", 0, 6.5, 12, 18)
    c = db.chapter(con, cid)
    assert (c["pages"], c["page_from"], c["page_to"]) == (6.5, 12, 18)


# ------------------------------------------------------------------ risposte vuote o tagliate di DeepSeek
def test_json_call_retries_empty_and_truncated_answers():
    from tutor import deepseek
    client, calls = fake_client(["", ('{"a": 1', "length"), '{"a": 2}'])
    out = deepseek.json_call("s", "u", cli=client, max_tokens=6000, effort="low")
    assert out["a"] == 2 and len(calls) == 3
    assert calls[0]["max_tokens"] == 6000 and calls[2]["max_tokens"] == 12000   # dopo «length» limite doppio
    assert calls[0]["reasoning_effort"] == "low"
    assert len(calls[2]["messages"]) == 2           # nessun finto «Risposta non valida» per le risposte vuote
    client2, calls2 = fake_client(['{"a": 1}'])
    deepseek.json_call("s", "u", cli=client2, thinking=False)
    assert calls2[0]["extra_body"] == {"thinking": {"type": "disabled"}}


def test_json_call_gives_clear_error_after_repeated_empty_answers():
    from tutor import deepseek
    client, calls = fake_client([("", "length")])
    with pytest.raises(RuntimeError) as e:
        deepseek.json_call("s", "u", cli=client, max_tokens=6000)
    assert len(calls) == 4 and "senza un json utilizzabile" in str(e.value)
    assert "Riprova tra qualche minuto" in deepseek.explain_error(e.value)


def test_json_call_reads_json_inside_code_fence():
    from tutor import deepseek
    client, _ = fake_client(['Ecco:\n```json\n{"ok": true}\n```'])
    assert deepseek.json_call("s", "u", cli=client)["ok"] is True


def test_build_index_halves_block_when_answers_stay_empty_and_caches(monkeypatch):
    monkeypatch.setattr(planner, "INDEX_CHUNK_CHARS", 20000)
    text = "Depressione. " + "La depressione è frequente. " * 700      # ~20k caratteri: un blocco
    def answer(kw):
        u = kw["messages"][-1]["content"]
        if "parte" not in u:
            return ""                                                   # blocco intero: sempre vuoto
        return json.dumps({"capitoli": [{"sezione": "Psichiatria", "titolo": "Depressione",
                                         "inizio": "Depressione. La depressione è frequente."}]}) if "parte 1" in u \
            else json.dumps({"capitoli": [{"titolo": "Depressione", "inizio": ""}]})
    client, calls = fake_client([answer])
    chs = planner.build_index("psi.pdf", text, cli=client)
    assert chs and chs[0]["titolo"] == "Depressione" and sum(c["parole"] for c in chs) == planner.words(text)
    n = len(calls)
    planner.build_index("psi.pdf", text, cli=client)                    # seconda volta: dalla cache
    assert len(calls) == n + 4                                          # solo il blocco intero (vuoto) viene richiesto


def test_build_index_keeps_short_segment_of_a_new_disease():
    body = lambda w, n: (w + " ") * n
    text = ("Depressione clinica. " + body("depressione", 600) + "\nTrattamento IMAO. " + body("imao", 120)
            + "\nDisturbo bipolare definizione. " + body("bipolare", 150) + "\nDisturbo bipolare clinica. "
            + body("mania", 500))
    resp = json.dumps({"capitoli": [
        {"sezione": "Psichiatria", "titolo": "Depressione – clinica", "inizio": "Depressione clinica."},
        {"sezione": "Psichiatria", "titolo": "Trattamento – IMAO", "inizio": "Trattamento IMAO."},
        {"sezione": "Psichiatria", "titolo": "Disturbo bipolare – definizione", "inizio": "Disturbo bipolare definizione."},
        {"sezione": "Psichiatria", "titolo": "Disturbo bipolare – clinica", "inizio": "Disturbo bipolare clinica."}]})
    client, _ = fake_client([resp])
    chs = planner.build_index("psi.pdf", text, cli=client)
    assert [c["titolo"] for c in chs] == ["Depressione – clinica", "Disturbo bipolare – definizione"]
    assert "imao" in chs[0]["testo"] and "bipolare" not in chs[0]["testo"]   # pezzo corto di malattia nuova: non va indietro
    assert "mania" in chs[1]["testo"] and chs[1]["testo"].startswith("Disturbo bipolare definizione")
    assert planner.is_aspect_title("Trattamento – IMAO") and not planner.is_aspect_title("Depressione – terapia")


def _five_blocks():
    return [{"file": "psi.pdf", "sezione": "Psichiatria", "titolo": t, "testo": f"{t} " + "parola " * 1500}
            for t in ["Depressione", "Disturbo bipolare", "Disturbi d’ansia", "Disturbo di panico", "PTSD"]]


def test_group_index_fixes_off_by_one_start_with_first_block_title():
    resp = json.dumps({"capitoli": [
        {"inizio": 0, "primo_blocco": "Depressione", "titolo": "Depressione"},
        {"inizio": 1, "primo_blocco": "Disturbo bipolare", "titolo": "Disturbi bipolari"},
        {"inizio": 3, "primo_blocco": "Disturbi d’ansia", "titolo": "Disturbi d'ansia"},   # numero sbagliato di 1
        {"inizio": 4, "primo_blocco": "PTSD", "titolo": "PTSD"}]})
    client, calls = fake_client([resp])
    chs = planner.group_index(_five_blocks(), cli=client)
    assert len(calls) == 1
    assert [c["titolo"] for c in chs] == ["Depressione", "Disturbi bipolari", "Disturbi d'ansia", "PTSD"]
    assert chs[1]["segmenti"] == 1 and chs[2]["segmenti"] == 2 and "panico" in chs[2]["testo"]
    assert "inizia: «Depressione parola" in calls[0]["messages"][1]["content"]


def test_group_index_moves_boundary_by_topic_when_number_is_wrong():
    resp = json.dumps({"capitoli": [{"inizio": 0, "titolo": "Depressione"}, {"inizio": 1, "titolo": "Disturbi bipolari"},
                                    {"inizio": 3, "titolo": "Disturbi d'ansia"}, {"inizio": 4, "titolo": "PTSD"}]})
    client, _ = fake_client([resp])
    chs = planner.group_index(_five_blocks(), cli=client)
    assert [c["segmenti"] for c in chs] == [1, 1, 2, 1]        # «Disturbi d’ansia» torna nel suo capitolo


def test_fix_pdf_spacing_one_word_per_line():
    raw = "La\n \nTEC\n \nè\n \nben\n \ntollerata.\n \n \nDISTURBI\n \nBIPOLARI\n \nA\n \ndifferenza\n \ndell’\nunipolare"
    assert text_extract.fix_pdf_spacing(raw) == "La TEC è ben tollerata.\n\nDISTURBI BIPOLARI A differenza dell’unipolare"
    normal = "Testo normale\nsu più righe.\n\nNuovo paragrafo."
    assert text_extract.fix_pdf_spacing(normal) == normal


def test_build_index_moves_caps_heading_and_strips_subject_prefix():
    text = ("Disturbo bipolare clinica. " + "mania " * 400 + "DISTURBI D’ANSIA L’ansia è un'emozione. " + "ansia " * 300
            + "\nModelli dell'ansia. " + "modello " * 400 + "\nMalformazioni cerebrali. " + "malformazione " * 170
            + "\nParalisi cerebrale. " + "paralisi " * 500)
    resp = json.dumps({"capitoli": [
        {"sezione": "Psichiatria", "titolo": "Psichiatria – Disturbo bipolare – clinica", "inizio": "Disturbo bipolare clinica."},
        {"sezione": "Psichiatria", "titolo": "Disturbi d’ansia – modelli eziopatogenetici", "inizio": "Modelli dell'ansia."},
        {"sezione": "Neuropsichiatria infantile", "titolo": "Neuropsichiatria infantile – malformazioni cerebrali",
         "inizio": "Malformazioni cerebrali."},
        {"sezione": "Neuropsichiatria infantile", "titolo": "Neuropsichiatria infantile – paralisi cerebrale infantile",
         "inizio": "Paralisi cerebrale."}]})
    client, _ = fake_client([resp])
    chs = planner.build_index("psi.pdf", text, cli=client)
    assert [c["titolo"] for c in chs] == ["Disturbo bipolare – clinica", "Disturbi d’ansia – modelli eziopatogenetici",
                                          "Malformazioni cerebrali", "Paralisi cerebrale infantile"]
    assert "DISTURBI D’ANSIA" not in chs[0]["testo"] and chs[1]["testo"].startswith("DISTURBI D’ANSIA")


def test_reference_index_applies_only_to_files_it_covers():
    segs = [{"file": "psi.pdf", "sezione": "Psichiatria", "titolo": t, "testo": "parola " * 1500}
            for t in ["Disturbi d’ansia – generalità", "Psicosi – classificazione"]]
    segs += [{"file": "psico.pdf", "sezione": "Psicologia", "titolo": t, "testo": "parola " * 1500}
             for t in ["Intelligenza – definizione", "Memoria – sistemi"]]
    bad = json.dumps({"capitoli": [{"inizio": 0, "titolo": "Disturbi d'ansia"}, {"inizio": 1, "titolo": "Psicosi"},
                                   {"inizio": 2, "titolo": "Disturbi d'ansia"}, {"inizio": 3, "titolo": "Memoria"}]})
    good = json.dumps({"capitoli": [{"inizio": 0, "titolo": "Disturbi d'ansia"}, {"inizio": 1, "titolo": "Psicosi"},
                                    {"inizio": 2, "titolo": "Intelligenza"}, {"inizio": 3, "titolo": "Memoria"}]})
    client, calls = fake_client([bad, good])
    chs = planner.group_index(segs, cli=client, reference="Disturbi d'ansia\nPsicosi")
    assert "vale SOLO per questi file: «psi.pdf»" in calls[0]["messages"][0]["content"]
    assert "non è coperto dall'indice di riferimento" in calls[-1]["messages"][-1]["content"]
    assert [c["titolo"] for c in chs] == ["Disturbi d'ansia", "Psicosi", "Intelligenza", "Memoria"]


def test_group_index_follows_student_hints_and_sees_previous_index():
    blocks = _five_blocks()
    resp = json.dumps({"capitoli": [{"inizio": i, "primo_blocco": b["titolo"], "titolo": b["titolo"]}
                                    for i, b in enumerate(blocks)]})
    client, calls = fake_client([resp])
    prev = [{"titolo": "Ansia e panico", "testo": "Disturbi d’ansia parola parola", "parole": 3000}]
    chs = planner.group_index(blocks, cli=client, hints="Disturbo di panico separato dai disturbi d'ansia.",
                              previous=prev)
    assert len(calls) == 1
    system, user = calls[0]["messages"][0]["content"], calls[0]["messages"][1]["content"]
    assert "INDICAZIONI DELLO STUDENTE" in system and "Disturbo di panico separato" in system
    assert "Indice proposto la volta precedente" in user and "Ansia e panico" in user
    assert [c["titolo"] for c in chs][3] == "Disturbo di panico"


def test_group_index_without_hints_has_no_student_section():
    blocks = _five_blocks()
    resp = json.dumps({"capitoli": [{"inizio": 0, "titolo": "Depressione"}, {"inizio": 1, "titolo": "Disturbi bipolari"},
                                    {"inizio": 2, "titolo": "Disturbi d'ansia"}, {"inizio": 4, "titolo": "PTSD"}]})
    client, calls = fake_client([resp])
    planner.group_index(blocks, cli=client)
    assert "INDICAZIONI DELLO STUDENTE" not in calls[0]["messages"][0]["content"]


def test_plan_keeps_sbobine_sequence_by_default():
    today, exam = date(2026, 1, 5), date(2026, 2, 14)
    resp = {"strategia": "s", "fasi": [], "argomenti": [   # DeepSeek mette prima gli ultimi argomenti
        {"id": i, "data_studio": "2026-01-05" if i > 7 else "2026-01-20", "priorita": "alta" if i > 7 else "media"}
        for i in range(1, 11)]}
    client, calls = fake_client([json.dumps(resp)])
    plan = planner.make_plan("Esame", "clinico", TOPICS, today, exam, db.DEFAULT_OPTIONS, cli=client)
    order = [a["id"] for a in sorted(plan["argomenti"], key=lambda a: (a["data_studio"], a["id"]))]
    assert order == list(range(1, 11)) and "sequenza delle sbobine" in calls[0]["messages"][-1]["content"]
    client, _ = fake_client([json.dumps(resp)])
    plan = planner.make_plan("Esame", "clinico", TOPICS, today, exam, dict(db.DEFAULT_OPTIONS, ordine_sbobine=False),
                             cli=client)
    first = min(plan["argomenti"], key=lambda a: (a["data_studio"], a["id"]))
    assert first["id"] == 8


def test_group_index_asks_for_missing_reference_chapter():
    blocks = [{"file": "npi.pdf", "sezione": "Neuropsichiatria infantile", "titolo": t, "testo": f"{t} " + "parola " * 1500}
              for t in ["Sviluppo psicomotorio", "Disturbi del neurosviluppo", "Disabilità intellettiva", "ADHD"]]
    ref = "Sviluppo psicomotorio ...... 1\nDisturbi del neurosviluppo ...... 5\nDisabilità intellettiva ...... 9\nADHD ...... 12"
    bad = json.dumps({"capitoli": [{"inizio": 0, "titolo": "Sviluppo psicomotorio"},
                                   {"inizio": 2, "titolo": "Disabilità intellettiva"}, {"inizio": 3, "titolo": "ADHD"}]})
    good = json.dumps({"capitoli": [{"inizio": i, "titolo": b["titolo"]} for i, b in enumerate(blocks)]})
    client, calls = fake_client([bad, good])
    chs = planner.group_index(blocks, cli=client, reference=ref)
    assert len(calls) == 2 and "«Disturbi del neurosviluppo»" in calls[1]["messages"][-1]["content"]
    assert [c["titolo"] for c in chs] == [b["titolo"] for b in blocks]


def test_split_at_named_headings_from_reference_and_hints():
    segs = [{"file": "npi.pdf", "sezione": "NPI", "titolo": "Sviluppo psicomotorio – Griffiths",
             "testo": "Le scale Griffiths valutano lo sviluppo. " * 30 + "\nDISTURBI DEL NEUROSVILUPPO\nSono un gruppo di "
                      "condizioni. " * 3},
            {"file": "npi.pdf", "sezione": "NPI", "titolo": "Disabilità intellettiva",
             "testo": "DISABILITA' INTELLETTIVA (DI) La disabilità intellettiva è. " * 20},
            {"file": "psi.pdf", "sezione": "Psichiatria", "titolo": "Disturbi di personalità – Big Five",
             "testo": "Il modello dei Big Five descrive cinque tratti. " * 30 + " DISTURBI DI PERSONALITÀ I disturbi. " * 3}]
    out = planner.split_at_named_headings(segs, ["Disturbi del neurosviluppo", "Disabilità intellettiva"])
    assert [c["titolo"] for c in out] == ["Sviluppo psicomotorio – Griffiths", "Disturbi del neurosviluppo",
                                          "Disabilità intellettiva", "Disturbi di personalità – Big Five"]
    assert out[1]["_head"] and out[2]["_head"] and out[1]["testo"].startswith("DISTURBI DEL NEUROSVILUPPO")
    out = planner.split_at_named_headings(segs, [], "Personalità e disturbi di personalità devono essere separati")
    assert [c["titolo"] for c in out][-2:] == ["Disturbi di personalità – Big Five", "Disturbi di personalità"]
    blocks = planner.merge_family_runs(out)
    assert len([b for b in blocks if b["file"] == "psi.pdf"]) == 2       # non riunisce il nuovo capitolo al precedente


def test_group_index_with_hints_splits_inside_merged_pieces():
    segs = [{"file": "psi.pdf", "sezione": "Psichiatria", "titolo": f"Disturbi di personalità – parte {i}",
             "testo": ("Teorie della personalità e Big Five. " * 300 if i == 0 else "Cluster A B C. " * 300)
                      + (" DISTURBI DI PERSONALITÀ Classificazione. " if i == 0 else "")} for i in range(3)]
    resp = json.dumps({"capitoli": [{"inizio": 0, "titolo": "Personalità"}, {"inizio": 1, "titolo": "Disturbi di personalità"}]})
    client, calls = fake_client([resp])
    chs = planner.group_index(segs, cli=client, hints="«Personalità» e «Disturbi di personalità» separati")
    assert [c["titolo"] for c in chs] == ["Personalità", "Disturbi di personalità"]
    assert chs[1]["testo"].startswith("DISTURBI DI PERSONALITÀ") and "Big Five" not in chs[1]["testo"]
    assert "SOLO al file" in calls[0]["messages"][0]["content"]


def test_reference_heading_cuts_only_when_entry_is_missing():
    segs = [{"file": "psi.pdf", "sezione": "Psichiatria", "titolo": "Disturbi dell’affettività – introduzione",
             "testo": "Introduzione ai disturbi dell'umore. " * 30},
            {"file": "psi.pdf", "sezione": "Psichiatria", "titolo": "Schizofrenia – diagnosi differenziale",
             "testo": "La schizofrenia va distinta. " * 30 + " DISTURBI DELL'AFFETTIVITÀ Nei disturbi dell'umore. " + "x " * 20}]
    out = planner.split_at_named_headings(segs, ["Disturbi dell’affettività", "Psicosi"])
    assert len(out) == 2                    # la voce c'è già come titolo di sezione: nessun taglio


def test_named_headings_need_exact_title_and_cut_inside_own_family():
    segs = [{"file": "psi.pdf", "sezione": "Psichiatria", "titolo": "Psicosi – sintomi",
             "testo": "La psicosi. " * 30 + " DISTURBI DEL FLUSSO DEL PENSIERO Il pensiero. " + "y " * 30
                      + " DEPRESSIONE E SUICIDIO Il rischio. " + "z " * 30},
            {"file": "psi.pdf", "sezione": "Psichiatria", "titolo": "Disturbi di personalità – Big Five",
             "testo": "PERSONALITÀ e DISTURBI ASSOCIATI. Big Five. " * 30 + " DISTURBI DI PERSONALITÀ I disturbi. " + "w " * 30},
            {"file": "psi.pdf", "sezione": "Psichiatria", "titolo": "Disturbi di personalità – cluster",
             "testo": "Cluster A. " * 30},
            {"file": "psi.pdf", "sezione": "Psichiatria", "titolo": "Depressione", "testo": "Depressione. " * 30}]
    ref = ["Disturbi del neurosviluppo", "Depressione", "Personalità", "Disturbi di personalità"]
    out = planner.split_at_named_headings(segs, ref)
    assert [c["titolo"] for c in out] == ["Psicosi – sintomi", "Disturbi di personalità – Big Five",
                                          "Disturbi di personalità", "Disturbi di personalità – cluster", "Depressione"]


def test_tail_of_excluded_summary_is_excluded():
    blocks = [{"file": "psy.pdf", "sezione": "Psicologia", "titolo": t, "testo": f"{t} " + "parola " * n}
              for t, n in [("Personalità", 3000), ("Argomenti test", 400), ("Disturbi somatici", 400)]]
    resp = json.dumps({"capitoli": [{"inizio": 0, "titolo": "Personalità"},
                                    {"inizio": 1, "titolo": "Argomenti test", "escludi": True},
                                    {"inizio": 2, "titolo": "Disturbi somatici"}]})
    client, _ = fake_client([resp] * 3)
    chs = planner.group_index(blocks, cli=client)
    assert [c["incl"] for c in chs] == [True, False, False]


# ------------------------------------------------------------------ più esami insieme
def _two_exams(tmp_path, n1=8, n2=8, d1=date(2026, 1, 25), d2=date(2026, 1, 30)):
    con = db.connect(tmp_path / "m.db")
    a = db.add_exam(con, "Psichiatria", d1, "clinico")
    b = db.add_exam(con, "Neurologia", d2, "clinico", {"pesantezza": 1.5})
    for e, n in ((a, n1), (b, n2)):
        for i in range(n):
            db.add_chapter(con, e, f"C{i}", "parola " * 3000, i)
    return con, a, b


def test_multi_run_respects_calendar_final_days_and_order(tmp_path):
    from tutor import multi
    con, a, b = _two_exams(tmp_path)
    today = date(2026, 1, 5)
    exams = [multi.load_exam(con, e) for e in db.exams(con)]
    assert exams[1].topics[0].new_min == pytest.approx(1.5 * exams[0].topics[0].new_min)
    r = multi.run(exams, today, 300, 0.45)
    assert r["coperti"] == {a: 8, b: 8} and 0.5 < r["ricordo"][a] <= 1
    for e in exams:
        ds = [r["date"][t.id] for t in e.topics]
        assert ds == sorted(ds) and max(ds) < e.day
        assert all(d.weekday() != 6 for d in ds)
    for row in r["giorni"]:
        if row["giorno"] in (date(2026, 1, 25), date(2026, 1, 30)):
            assert sum(row["minuti"].values()) == 0
        if row["giorno"] in (date(2026, 1, 23), date(2026, 1, 24)):
            assert row["minuti"][b] == 0
    # quota 0: il secondo esame non comincia finché il primo ha capitoli nuovi
    r0 = multi.run(exams, today, 300, 0.0)
    assert min(r0["date"][t.id] for t in exams[1].topics) >= max(r0["date"][t.id] for t in exams[0].topics)
    total = sum(sum(x["minuti"].values()) for x in r["giorni"])
    assert total <= sum(x["capacità"] for x in r["giorni"]) * 1.05


def test_multi_compare_starts_heavy_second_exam_before_first(tmp_path):
    from tutor import multi
    con, a, b = _two_exams(tmp_path, 10, 14)
    today = date(2026, 1, 5)
    exams = [multi.load_exam(con, e) for e in db.exams(con)]
    res = multi.compare(exams, today, 300)
    best = [r for r in res if r["consigliata"]]
    assert len(best) == 1
    assert min(best[0]["piano"]["date"][t.id] for t in exams[1].topics) < date(2026, 1, 25)
    # l'esame vicino non viene sacrificato, neanche quando il tempo non basta per tutti
    for mins, rs in ((300, res), (120, multi.compare(exams, today, 120))):
        b1 = next(r for r in rs if r["consigliata"])
        assert b1["ricordo"][a] >= max(r["ricordo"][a] for r in rs) - multi.PROTECT
    need = multi.minutes_needed(exams, today)
    assert need and any(all(multi.run(exams, today, need, s)["coperti"][e.id] == len(e.topics) for e in exams) for s in multi.SHARES)


def test_multi_save_survives_adapt_and_can_be_left(tmp_path):
    from tutor import adapt, multi
    con, a, b = _two_exams(tmp_path)
    today = date(2026, 1, 5)
    multi.save(con, db.exams(con), today, 300, 0.45)
    plan = lambda e: [c["planned_date"] for c in db.chapters(con, e)]  # noqa: E731
    before = plan(a), plan(b)
    assert all(before[0] + before[1])
    adapt.adapt(con, a, today)                                  # l'adattamento di un esame non rompe il piano comune
    assert (plan(a), plan(b)) == before
    adapt.adapt(con, a, date(2026, 1, 9))                       # giorni saltati: si spostano entrambi
    assert min(plan(a)) >= "2026-01-09" and min(plan(b)) >= "2026-01-09"
    adapt.adapt(con, b, date(2026, 1, 26))                      # passato il primo esame resta un piano normale
    assert min(plan(b)) >= "2026-01-26"
    db.clear_plan(con, b)
    assert not db.exam(con, b)["options"].get("combinato") and multi.combined(con, today) == []
    multi.leave(con)
    assert not db.exam(con, a)["options"].get("combinato")


def test_multi_long_topics_are_not_starved_with_little_time(tmp_path):
    from tutor import multi
    con, a, b = _two_exams(tmp_path, 3, 3)
    exams = [multi.load_exam(con, e) for e in db.exams(con)]   # 78 e 117 minuti a capitolo
    r = multi.run(exams, date(2026, 1, 5), 60, 0.45)
    assert r["coperti"][a] == 3 and r["coperti"][b] >= 2


def test_simulator_hover_rows_single_and_compare():
    from tutor import simulate
    t = date(2026, 1, 5)
    row = lambda d, n, r: {"giorno": d, "ripassi": r, "nuovi": n, "dimenticati": 0.5, "minuti": 45.0,  # noqa: E731
                           "p_nuove": 4.5, "p_ripasso": 3.0,
                           "memorizzati": 1.8, "studiati": 2.0}
    a = {"label": "#1: 2 nuovi/g", "rows": [row(t, 2, 0), row(date(2026, 1, 6), 1, 1.5)]}
    b = {"label": "#2: 3 nuovi/g", "rows": [row(t, 3, 0)]}
    titles, out = simulate.hover_rows([a], t)
    last = {titles.get(k, k): v for k, v in out["review"][1].items()}
    assert last["Giorno"] == "mar 06/01/2026 (domani)" and last["Review"] == "2,5" and last["Tempo"] == "45 min"
    assert last["Memorizzati"] == "1,8 su 2,0 studiati (90%)" and last["Tempo totale finora"] == "1 h 30 min"
    assert last["Pagine"] == "7,5 pagine (4,5 nuove, 3 di ripasso)" and last["Pagine totali finora"] == "15"
    titles, out = simulate.hover_rows([a, b], t)
    assert titles["v0"] == "#1" and titles["v1"] == "#2"
    assert out["minuti"][0]["v1"] == "45 min · totale 45 min" and out["minuti"][1]["v1"] == "—"   # simulazione più corta


# ------------------------------------------------------------------ simulazione d'esame orale
def _tr(text):
    from tutor.transcribe import Transcript, Word
    ws = text.split()
    return Transcript(text, [Word(w, 5 + i * 0.4, 5.3 + i * 0.4) for i, w in enumerate(ws)], 5 + len(ws) * 0.4)


def _answers(n, score=7):
    return [{"n": i, "punteggio": score, "commento": "ok", "mancava": [], "errori": [], "risposta_modello": "Così."}
            for i in range(1, n + 1)]


def test_oral_draw_prefers_weak_and_important():
    import random
    from tutor import oral
    chs = [{"id": 1, "priority": "alta", "last_score": 30}, {"id": 2, "priority": "bassa", "last_score": 100},
           {"id": 3, "priority": "media", "last_score": None}]
    rnd = random.Random(1)
    first = [oral.draw(chs, 1, rnd=rnd)[0]["id"] for _ in range(300)]
    assert first.count(1) > first.count(3) > first.count(2) > 0
    assert sorted(c["id"] for c in oral.draw(chs, 5, rnd=rnd)) == [1, 2, 3]            # mai ripetuti
    assert oral.draw_weight(chs[0], 0.5) > oral.draw_weight(chs[0], 0.9) > oral.draw_weight(chs[0], 0.9, recent=True)


def test_oral_flow_phases_and_single_grade():
    from tutor import oral
    chs = [{"id": 1, "title": "Ictus"}, {"id": 2, "title": "Epilessia"}]
    st = oral.new_state(chs, 2)
    assert oral.phase(st) == ("rispondi", 0, 0)
    st["argomenti"][0]["turni"][0]["risposta"] = oral.answer_of(_tr("l ictus è un deficit focale"), "a.wav")
    assert oral.phase(st) == ("domande", 0, 0)
    cli, calls = fake_client([json.dumps({"domande": ["Perché?"]}), json.dumps({"domande": ["Perché?", "E poi?", "Altro?"]})])
    qs = oral.follow_ups("Ictus", "testo sbobina", st["argomenti"][0]["turni"], 2, "clinico", "Neurologia", RUBRIC, cli=cli)
    assert qs == ["Perché?", "E poi?"] and len(calls) == 2 and "deficit focale" in calls[0]["messages"][1]["content"]
    a = st["argomenti"][0]
    a["turni"] += [{"domanda": qs[0], "risposta": oral.answer_of(_tr("perché il flusso si ferma"), "b.wav")},
                   {"domanda": qs[1], "risposta": {"saltata": True}}]
    a["chieste"] = True
    assert oral.phase(st) == ("rispondi", 1, 0)
    b = st["argomenti"][1]                                       # scena muta sul secondo argomento
    b["turni"][0]["risposta"] = {"saltata": True}
    b["chieste"] = True
    assert oral.phase(st)[0] == "valuta"
    assert max(p.duration for p in fluency.find_pauses(oral.merged(a["turni"]), 0.01)) < 1   # l'attesa tra domande non è pausa
    good = dict(json.loads(eval_json(8)), risposte=_answers(3))
    cli, calls = fake_client([json.dumps(dict(good, risposte=_answers(2))), json.dumps(good)])
    assert oral.evaluate_all(st, {1: "t1", 2: "t2"}, "clinico", "Neurologia", RUBRIC, cli=cli) == []
    assert len(calls) == 2 and oral.NO_ANSWER in calls[0]["messages"][1]["content"]          # muto: nessuna chiamata
    assert "SIMULAZIONE D'ESAME" in calls[0]["messages"][0]["content"]
    assert oral.phase(st)[0] == "fine" and a["ev"]["domande_del_professore"] == [] and b["ev"]["esito"]["voto"] == 0
    assert [r["punteggio"] for r in a["ev"]["risposte"]] == [7, 7, 0]                        # saltata = 0
    g = oral.final_grade(st, RUBRIC["voto"])
    assert g["voto"] == 12 and not g["superato"] and not g["lode"]
    a["ev"]["esito"].update(voto=30, errori_gravi=1)
    b["ev"]["esito"].update(voto=30)
    assert oral.final_grade(st, RUBRIC["voto"])["voto"] == 24


def test_oral_failed_evaluation_keeps_finished_topics():
    from tutor import oral
    st = oral.new_state([{"id": 1, "title": "A"}, {"id": 2, "title": "B"}], 0)
    st["argomenti"][0]["turni"][0]["risposta"] = {"saltata": True}
    st["argomenti"][1]["turni"][0]["risposta"] = oral.answer_of(_tr("una risposta"), "b.wav")

    def boom(**kw):
        raise RuntimeError("rete")
    cli = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=boom)))
    assert len(oral.evaluate_all(st, {1: "a", 2: "b"}, "clinico", "X", RUBRIC, cli=cli)) == 1
    assert st["argomenti"][0]["ev"] and st["argomenti"][1]["ev"] is None and oral.phase(st)[0] == "valuta"


def test_professor_answer_and_storage(tmp_path):
    from tutor import oral
    cli, calls = fake_client([json.dumps({"risposte": [dict(_answers(1)[0], punteggio="12", errori=[{"detto": "x", "gravita": "boh"}])]})])
    a = oral.evaluate_answer("Perché?", "risposta", "Ictus", "sbobina", "Neurologia", cli=cli)
    assert a["punteggio"] == 10 and a["errori"][0]["gravita"] == "lieve"
    con = db.connect(tmp_path / "o.db")
    e = db.add_exam(con, "N", date(2026, 2, 1), "clinico")
    oid = db.add_oral(con, e, oral.new_state([{"id": 1, "title": "Ictus"}], 1))
    db.update_oral(con, oid, status="finita", voto=27)
    o = db.orals(con, e)[0]
    assert o["voto"] == 27 and o["state"]["argomenti"][0]["titolo"] == "Ictus"
    c = db.add_chapter(con, e, "Ictus", "t")
    sid = db.add_session(con, c, "a", {}, "", {}, {"domande_del_professore": ["Perché?"]})
    db.update_session_evaluation(con, sid, {"risposte_domande": {"0": a}})
    assert json.loads(db.sessions(con, c)[0]["evaluation_json"])["risposte_domande"]["0"]["punteggio"] == 10
    db.clear_plan(con, e, reset_progress=True)
    assert db.orals(con, e) == []


def test_oral_subjects_and_per_subject_follow_ups():
    from tutor import oral
    chs = [{"id": 1, "title": "Neurologia · Ictus"}, {"id": 2, "title": "Neurochirurgia · Idrocefalo"},
           {"id": 3, "title": "Neurologia · Cefalee"}, {"id": 4, "title": "Senza materia"}]
    assert {k: [c["id"] for c in v] for k, v in oral.by_subject(chs).items()} == {"Neurologia": [1, 3], "Neurochirurgia": [2], "": [4]}
    assert [oral.default_counts(["x"] * n) for n in (1, 2, 3, 4)] == [[3], [2, 1], [1, 1, 1], [1, 1, 1, 1]]
    st = oral.new_state(chs[:2], {"Neurologia": 3, "Neurochirurgia": 0})
    a, b = st["argomenti"]
    assert (oral.follow_count(st, a), a["chieste"], oral.follow_count(st, b), b["chieste"]) == (3, False, 0, True)
    assert oral.follow_count({"approfondimenti": 2}, {}) == 2                      # simulazione iniziata con la v26
    a["ev"], b["ev"] = {"esito": {"voto": 28}}, {"esito": {"voto": 20}}
    assert oral.subject_grades(st) == [("Neurologia", 28), ("Neurochirurgia", 20)]
    assert oral.subject_grades({"argomenti": [a]}) == []


def test_page_load_in_forecast_and_simulations():
    from tutor import multi, simulate
    t0 = date(2026, 1, 5)
    ch = lambda i, **kw: {"id": i, "text": "x " * 960, "suspended": 0, "due": None, "planned_date": None, "pages": None, **kw}  # noqa: E731
    chs = [ch(1, planned_date="2026-01-05", pages=12.0), ch(2, due="2026-01-02", pages=3.5), ch(3, planned_date="2026-01-06")]
    fc = planner.forecast(chs, t0, date(2026, 1, 20))
    assert (fc[0]["p_nuove"], fc[0]["p_ripasso"], fc[0]["pagine"]) == (12, 3.5, 15.5)
    assert fc[1]["pagine"] == 2                                                   # pagine ignote: stimate dalle parole
    assert planner.fmt_page_load(12, 3.5) == "16 pagine (12 nuove, 3,5 di ripasso)" and planner.fmt_page_load(1, 0).startswith("1 pagina (")
    opts = {"livelli_settimana": {str(i): "normale" for i in range(7)}}
    rows = simulate.run([simulate.SimCard(i, None, None, 20, 8, 5) for i in range(4)], t0, 10, opts, 2, 20, 0.9, 180, runs=2)
    assert abs(sum(r["p_nuove"] for r in rows) - 20) < 1e-6 and sum(r["p_ripasso"] for r in rows) > 0
    assert simulate.summary(rows, 4)["pagine_totali"] > 20
    e = multi.estimated_exam("N", date(2026, 1, 25), 5, 50, 1.5, opts)
    days = multi.run([e], t0, 240, 0.0)["giorni"]
    assert abs(sum(d["p_nuove"][-1] for d in days) - 50) < 1e-6 and sum(d["p_ripasso"][-1] for d in days) > 0


# ------------------------------------------------------------------ errori, domande vere, scheda finale
def _exam_with(con, *titles):
    e = db.add_exam(con, "Neuro", date(2026, 1, 20), "clinico")
    return e, [db.add_chapter(con, e, t, f"testo di {t}", i) for i, t in enumerate(titles)]


def test_mistakes_collected_once_merged_and_learned(tmp_path):
    from tutor import mistakes, oral
    con, t0 = db.connect(tmp_path / "m.db"), date(2026, 1, 5)
    e, (c1, c2) = _exam_with(con, "Neurologia · Ictus", "Neurologia · Cefalee")
    ev = {"errori": [{"detto": "trombolisi entro 12 ore", "corretto_secondo_sbobina": "entro 4,5 ore", "gravita": "grave"}],
          "concetti_mancanti": ["finestra terapeutica", "NIHSS"]}
    sid = db.add_session(con, c1, "a", {}, "", {}, ev)
    assert mistakes.collect(con, e) == 3 and mistakes.collect(con, e) == 0
    out = {"voci": [{"n": 1, "stessa_di": None, "domanda": "Entro quando la trombolisi?", "risposta": "4,5 ore"},
                    {"n": 2, "stessa_di": "N1"}, {"n": 3, "stessa_di": "E999", "domanda": "Che cos'è la NIHSS?", "risposta": "Scala"}]}
    cli, calls = fake_client([json.dumps({"voci": out["voci"][:1]}), json.dumps(out)])
    assert mistakes.prepare(con, e, t0, cli=cli) == [] and len(calls) == 2
    q = mistakes.queue(con, e, t0)
    assert [m["question"] for m in q] == ["Entro quando la trombolisi?", "Che cos'è la NIHSS?"]      # grave per primo
    assert q[0]["wrong"] == 1                                      # doppione nella stessa ripetizione: non è ricorrente
    mistakes.answer(con, q[0], False, t0)
    q2 = mistakes.queue(con, e, t0)
    assert q2[-1]["id"] == q[0]["id"] and q2[-1]["wrong"] == 2     # non saputa: subito in fondo
    mistakes.answer(con, q2[-1], True, t0, date(2026, 1, 20))
    assert [m["id"] for m in mistakes.queue(con, e, t0)] == [q[1]["id"]]
    again = next(m for m in mistakes.queue(con, e, date(2026, 1, 8)) if m["id"] == q[0]["id"])
    mistakes.answer(con, again, True, date(2026, 1, 8))
    assert [m["id"] for m in mistakes.listing(con, e, "imparata")] == [q[0]["id"]]
    # rifatto in una simulazione: torna attivo e ricorrente
    st = oral.new_state([db.chapter(con, c1)], 0)
    st["argomenti"][0]["ev"] = {"errori": ev["errori"], "concetti_mancanti": []}
    db.update_oral(con, db.add_oral(con, e, st), status="finita")
    assert mistakes.collect(con, e) == 1
    cli, _ = fake_client([json.dumps({"voci": [{"n": 1, "stessa_di": f"E{q[0]['id']}"}]})])
    mistakes.prepare(con, e, t0, cli=cli)
    top = mistakes.of_chapter(con, c1)[0]
    assert top["id"] == q[0]["id"] and top["status"] == "attivo" and top["wrong"] == 3
    # la vigilia dell'esame la conferma non va oltre l'esame
    mistakes.answer(con, top, True, date(2026, 1, 18), date(2026, 1, 20))
    assert mistakes.of_chapter(con, c1)[0]["due"] == "2026-01-19" or mistakes.of_chapter(con, c1)[1]["due"] == "2026-01-19"
    db.update_session_evaluation(con, sid, dict(ev, risposte_domande={"0": {"errori": [], "mancava": ["ASPECTS"], "volta": 1}}))
    assert mistakes.collect(con, e) == 1
    assert mistakes.prepare(con, e, t0, use_ai=False) == [] and mistakes.listing(con, e, "nuovo") == []
    db.clear_plan(con, e, reset_progress=True)
    assert mistakes.collect(con, e) == 0 and mistakes.listing(con, e, "attivo", "imparata") == []


def test_mistakes_failure_keeps_items_and_anki_export(tmp_path):
    from tutor import mistakes
    con = db.connect(tmp_path / "m.db")
    e, (c1,) = _exam_with(con, "Neurologia · Ictus")
    db.add_session(con, c1, "a", {}, "", {}, {"concetti_mancanti": ["A < B"]})
    mistakes.collect(con, e)
    cli, _ = fake_client(["{}"])
    assert len(mistakes.prepare(con, e, date(2026, 1, 5), cli=cli)) == 1 and len(mistakes.listing(con, e, "nuovo")) == 1
    txt = mistakes.anki_text([{"question": "A < B?\tsì", "answer": "uno\ndue", "title": "Neurologia · Ictus cerebrale"}], "neuro")
    lines = txt.splitlines()
    assert lines[2] == "#deck:Tutor AI::neuro" and lines[4].split("\t") == [
        "A < B? sì [Neurologia · Ictus cerebrale]", "uno due", "tutor-ai Neurologia::Ictus_cerebrale"]


def test_asked_questions_link_count_and_raise_priority(tmp_path):
    from tutor import asked, oral
    con = db.connect(tmp_path / "a.db")
    e, (c1, c2, c3) = _exam_with(con, "Ictus", "Cefalee", "Prioni")
    db.update_chapter(con, c3, priority="bassa")
    db.update_chapter(con, c2, priority="alta")
    text = "ictus x3\nprioni\nmeteo"
    cli, _ = fake_client([json.dumps({"domande": [{"domanda": "Terapia dell'ictus?", "capitolo": 1, "volte": 3},
                                                  {"domanda": "terapia dell’ictus", "capitolo": 1}, {"domanda": "Prioni", "capitolo": "3"},
                                                  {"domanda": "Che tempo fa?", "capitolo": 99, "volte": "boh"}]})])
    qs = asked.parse(text, db.chapters(con, e), cli=cli)
    assert [(q["chapter_id"], q["volte"]) for q in qs] == [(c1, 4), (c3, 1), (None, 1)]
    assert not asked.already(con, e, text) and asked.save(con, e, text, qs) == 3 and asked.already(con, e, "Ictus x3 prioni meteo")
    assert {c["id"]: c["priority"] for c in asked.raise_priorities(con, e)} == {c1: "alta", c3: "media"}
    assert db.chapter(con, c2)["priority"] == "alta" and asked.raise_priorities(con, e) == []       # mai abbassare
    assert asked.save(con, e, "altro", [qs[0]]) == 0 and asked.counts(con, e) == {c1: 8, c3: 1}
    assert "Terapia dell'ictus?" in asked.notes(asked.listing(con, e, c1)) and asked.notes([]) == ""
    ch = {"id": 1, "priority": "media"}
    assert oral.draw_weight(dict(ch, chiesto=4)) > oral.draw_weight(ch)
    assert "".join(asked.chunks("riga\n" * 3000)) == "riga\n" * 3000 and max(map(len, asked.chunks("x" * 20000))) <= asked.CHUNK + 1
    db.delete_chapter(con, c1)
    assert [q["chapter_id"] for q in asked.listing(con, e) if q["times"] == 8] == [None]


def test_final_sheets_saved_and_printable(tmp_path):
    import io
    from docx import Document
    from tutor import sheets
    con = db.connect(tmp_path / "s.db")
    e, (c1, c2) = _exam_with(con, "Ictus", "Cefalee")
    good = {"in_una_frase": "Deficit **focale** acuto.", "scaletta": ["def"], "punti_chiave": ["a", "b", "c"], "non_confondere": "x"}

    def reply(kw):
        return json.dumps(good if "Capitolo: Ictus" in kw["messages"][1]["content"] else {"punti_chiave": []})
    cli, _ = fake_client([reply] * 9)
    seen = []
    assert len(sheets.build(con, db.chapters(con, e), cli=cli, progress=lambda d, t: seen.append((d, t)))) == 1
    have = sheets.stored(con, e)
    assert list(have) == [c1] and not have[c1]["vecchia"] and have[c1]["non_confondere"] == [] and seen[-1] == (2, 2)
    err = [{"question": "Entro quando?", "answer": "4,5 ore", "wrong": 2}]
    one = (db.chapter(con, c1), have[c1], err, [{"question": "Terapia", "times": 3}])
    doc = Document(io.BytesIO(sheets.to_docx("Neuro & co", [one, one])))
    text = [p.text for p in doc.paragraphs]
    assert "Deficit focale acuto." in text and "Entro quando? 4,5 ore (sbagliato 2 volte)" in text and "Terapia (×3)" in text
    assert [r.text for r in doc.paragraphs[1].runs if r.bold] == ["focale"]
    assert [p.paragraph_format.page_break_before for p in doc.paragraphs if p.style.name == "Heading 1"] == [False, True]
    db.update_chapter(con, c1, text="nuovo testo")
    assert sheets.stored(con, e)[c1]["vecchia"]
    assert sheets.estimate(db.chapters(con, e)) is None or sheets.estimate(db.chapters(con, e)) > 0


def test_mac_serve_starts_and_stops_with_the_app(tmp_path):
    """tools/mac/serve.py: dice l'indirizzo quando è pronto e si ferma quando l'app chiude lo stdin."""
    import os
    import subprocess
    import sys
    import urllib.request
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    env = dict(os.environ, TUTOR_DATA_DIR=str(tmp_path / "data"), TUTOR_LOG=str(tmp_path / "log.txt"))
    p = subprocess.Popen([sys.executable, str(root / "tools/mac/serve.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         env=env, cwd=tmp_path)
    try:
        line = p.stdout.readline().decode()
        assert line.startswith("READY http://localhost:"), (tmp_path / "log.txt").read_text()
        with urllib.request.urlopen(line.split()[1], timeout=10) as r:
            assert r.status == 200
        p.stdin.close()
        assert p.wait(timeout=10) == 0
    finally:
        p.kill()


def _update_zip(tmp_path, version, **extra):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools/mac"))
    import pack
    files = pack.program() | {"VERSIONE": str(version).encode(), "NOVITA.txt": "Prova".encode()} | extra
    pack.update(files, tmp_path)
    return files, (tmp_path / "tutor-ai-aggiornamento.zip").read_bytes()


def test_update_replaces_program_and_keeps_data(tmp_path, monkeypatch):
    import sqlite3
    from tutor import config, release
    files, data = _update_zip(tmp_path, 901)
    assert not [n for n in files if n.startswith((".", "data", "tests")) or ".env" in n]
    home = tmp_path / "casa"
    (home / "programma").mkdir(parents=True)
    (home / "programma/VERSIONE").write_text("900")
    (home / "data").mkdir()
    con = sqlite3.connect(home / "data/tutor.db")
    con.execute("CREATE TABLE prova(x)")
    con.commit()
    with pytest.raises(release.UpdateError):
        release.install(data)                       # la copia di sviluppo non si tocca
    for k, v in {"SHARED": True, "HOME": home, "ROOT": home / "programma", "DATA_DIR": home / "data", "DB_PATH": home / "data/tutor.db"}.items():
        monkeypatch.setattr(config, k, v)
    assert release.url() == ""                      # senza indirizzo non cerca niente
    monkeypatch.setattr(release, "_get", lambda name, timeout: (tmp_path / name).read_bytes())
    assert release.available()["versione"] == 901
    assert release.install(data) == 901
    assert release.current() == 901 and (home / "programma/app.py").exists() and (home / "programma.vecchio/VERSIONE").read_text() == "900"
    assert (home / "data/tutor.db").exists() and (home / "data/backup/tutor-versione-900.db").exists()
    assert release.available() is None
    with pytest.raises(release.UpdateError):
        release.install(data)                       # stessa versione


def test_update_rejects_damaged_or_unsafe_files(tmp_path):
    from tutor import release
    _, data = _update_zip(tmp_path, 901)
    for bad in (b"ciao", data[:len(data) // 2]):
        with pytest.raises(release.UpdateError):
            release.check(bad)
    _, data = _update_zip(tmp_path, 901, **{"../fuori.py": b"x = 1"})
    with pytest.raises(release.UpdateError):
        release.check(data)


def test_save_key_keeps_other_settings(tmp_path, monkeypatch):
    from tutor import config
    monkeypatch.setattr(config, "HOME", tmp_path)
    monkeypatch.setattr(config, "DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    (tmp_path / ".env").write_text("DEEPSEEK_API_KEY=vecchia\nWHISPER_MODEL=x\n")
    config.save_key("nuova")
    assert (tmp_path / ".env").read_text() == "WHISPER_MODEL=x\nDEEPSEEK_API_KEY=nuova\n"
    assert (tmp_path / ".env").stat().st_mode & 0o77 == 0 and config.DEEPSEEK_API_KEY == "nuova"


def test_windows_update_is_applied_by_the_launcher(tmp_path, monkeypatch):
    import importlib.util
    from pathlib import Path
    from tutor import config, release
    _, data = _update_zip(tmp_path, 901)
    home = tmp_path / "casa"
    (home / "programma").mkdir(parents=True)
    (home / "programma/VERSIONE").write_text("900")
    for k, v in {"SHARED": True, "HOME": home, "ROOT": home / "programma", "DB_PATH": home / "data/tutor.db"}.items():
        monkeypatch.setattr(config, k, v)
    monkeypatch.setattr(release.sys, "platform", "win32")
    assert release.install(data) == 901 and release.current() == 900        # a tutor acceso non si tocca niente
    monkeypatch.setenv("TUTOR_HOME", str(home))
    spec = importlib.util.spec_from_file_location("avvia", Path(__file__).resolve().parent.parent / "tools/win/avvia.py")
    avvia = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(avvia)
    avvia.apply_update()
    assert release.current() == 901 and (home / "programma/tools/win/avvia.py").exists()
    assert (home / "programma.vecchio/VERSIONE").read_text() == "900" and not (home / "programma.nuovo").exists()
    avvia.apply_update()                            # niente da fare
    assert release.current() == 901


def test_focus_commands_sessions_and_statistics(tmp_path, monkeypatch):
    import time
    from tutor import concentrazione as f, deepseek
    monkeypatch.setenv("TUTOR_CONCENTRAZIONE", str(tmp_path / "conc"))
    monkeypatch.setattr(deepseek, "SETTINGS", tmp_path / "settings.json")
    con = db.connect(tmp_path / "t.db")
    eid = db.add_exam(con, "Neuro", date(2027, 1, 27), "clinico")
    # file e scelte
    assert f.add_file("video", "../../mio: video.MP4", b"a") == "mio_ video.mp4" and f.add_file("video", "mio: video.mp4", b"b") == "mio_ video (2).mp4"
    with pytest.raises(ValueError):
        f.add_file("video", "x.exe", b"")
    deepseek.set_setting("concentrazione", {"avviso": "suoneria", "scelte": {"suoneria": "x.mp3"}})      # opzioni della versione precedente
    assert f.options()["avvisi"] == ["suoneria"] and f.options()["scelte"]["suoneria"] == ["x.mp3"]
    deepseek.set_setting("concentrazione", {"avviso": "nessuno"})
    assert f.options()["avvisi"] == [] and f.for_app(f.options())["avviso"] == "nessuno"
    for n in ("uno.mp3", "due.mp3", "tre.mp3"):
        f.add_file("suoneria", n, n.encode())
    f.save_options(avvisi=["suoneria", "meme"], scelte={"suoneria": ["uno.mp3", "tre.mp3", "tolta.mp3"]})
    both = f.for_app(f.options())["avvisi"]
    assert [a["tipo"] for a in both] == ["meme", "suoneria"] and [Path(x).name for x in both[1]["file"]] == ["uno.mp3", "tre.mp3"]
    assert f.for_app(f.options())["riprendi"] is False and f.for_app(f.options() | {"riprendi": True, "attesa": 1})["riprendi"] is True
    f.save_options(avvisi=["video"])
    assert len(f.for_app(f.options())["file"]) == 2
    f.save_options(scelte={"video": "mio_ video.mp4"})
    cid = f.send("avvia", eid)
    cmd = json.loads((tmp_path / "conc/comando.json").read_text())
    assert cmd["id"] == cid and cmd["esame"] == eid and [Path(x).name for x in cmd["opzioni"]["file"]] == ["mio_ video.mp4"]
    # stato vecchio = app chiusa
    (tmp_path / "conc/stato.json").write_text(json.dumps({"fase": "attivo", "aggiornato": time.time() - 60}))
    assert f.state()["fase"] == "fermo"
    # sessioni: finita, in corso, di un esame cancellato, rovinata
    d = tmp_path / "conc/sessioni"
    d.mkdir()
    base = {"esame": eid, "inizio": "2026-12-24T10:00:00", "fine": "2026-12-24T10:10:00", "concentrato": 400.0, "distratto": 100.0, "pausa": 100.0,
            "distrazioni": 2, "piu_lungo": 250.0, "motivi": {"giu": 80.0, "assente": 20.0}, "tratti": [[0, "c"], [250, "d"], [350, "p"], [450, "c"]],
            "durata": 600.0, "finita": True}
    for name, extra in {"a": {}, "b": {"finita": False}, "c": {"esame": 99, "inizio": "2026-12-23T10:00:00"}}.items():
        (d / f"{name}.json").write_text(json.dumps(base | {"id": name} | extra))
    (d / "z.json").write_text("{")
    assert f.collect(con) == 2 and (d / "b.json").exists() and not (d / "a.json").exists()
    ss = f.sessions(con)
    assert len(ss) == 2 and len(f.sessions(con, eid)) == 1 and ss[1]["exam_id"] is None
    t = f.totals(ss)
    assert (t["concentrato"], t["distratto"], t["quota"], t["piu_lungo"]) == (800, 200, 0.8, 250)
    days = f.by_day(ss, date(2026, 12, 24), 7)
    assert len(days) == 7 and days[-1]["concentrato"] == 400 and days[0]["concentrato"] == 0
    assert list(f.reasons(ss).items())[0] == ("Sguardo in basso", 160)
    assert [(x["stato"], (x["fine"] - x["inizio"]).seconds) for x in f.timeline(ss[0])] == [
        ("Concentrato", 250), ("Non concentrato", 100), ("Pausa", 100), ("Concentrato", 150)]
    # per argomento: chi si distrae di più viene prima, gli argomenti scaduti o cancellati non contano
    a, b = (db.add_chapter(con, eid, t, "parola " * 6000, pages=20) for t in ("Ictus", "Cefalee"))
    con.execute("UPDATE chapters SET created_at='2026-01-01T00:00:00'")
    start = time.mktime((2026, 12, 25, 10, 0, 0, 0, 0, -1))
    (tmp_path / "conc/argomenti.json").write_text(json.dumps([[start - 7 * 3600, b], [start - 60, a], [start + 1800, None], [start + 2400, b], [start + 2500, 999]]))
    cuts = [[0, "c"], [600, "d"], [900, "c"], [1200, "d"], [1500, "c"], [2410, "d"], [2415, "c"]]
    (d / "e.json").write_text(json.dumps(base | {"id": "e", "inizio": "2026-12-25T10:00:00", "tratti": cuts, "durata": 3600.0}))
    f.collect(con)
    rows = f.by_topic(con, f.sessions(con))
    assert [(r["id"], r["concentrato"], r["distratto"], r["lunghe"]) for r in rows] == [(a, 1200, 600, 2), (b, 95, 5, 0)]
    assert rows[0]["blocco"] == 15 and rows[1]["blocco"] is None and f.by_topic(con, f.sessions(con), eid + 1) == []
    rows[1] |= {"tempo": 1800, "distratto": 5}
    assert [(t["id"], t["sessioni"] * t["durata"] >= t["minuti"], t["durata"] <= 15) for t in f.to_split(rows)] == [(a, True, True)]
    assert f.topic() is None or f.topic() == 999
    f.mark(a), f.mark(a)
    assert f.topic() == a and len(f._marks()) == 6
    db.delete_exam(con, eid)
    assert len(f.sessions(con)) == 3 and f.by_topic(con, f.sessions(con)) == []


# ------------------------------------------------------------------ voce del commissario
def test_spoken_text():
    from tutor import voce
    s = voce.spoken
    assert s("Mi parli di: Neurologia · Sclerosi laterale amiotrofica (SLA).") == "Mi parli di: Sclerosi laterale amiotrofica, sla."
    assert s("Neurologia · ATASSIA DEL cervelletto, nervi VI e XII, tipo II, IDH1, CIDP") == (
        "Neurologia, atassìa del cervelletto, nervi sesto e dodicesimo, tipo due, i di acca1, ci i di pi.")
    assert s("Differenza tra SSRI e TAC?") == "Differenza tra esse esse erre i e tac?"
    assert s("**Afasia di Wernicke** e/o disartria") == "Afasia di vèrniche e o disartrìa."
    assert s("Il glioblastoma, la glicemia e l'ipotonia") == "Il ghlioblastoma, la glicemia e l'ipotonìa."
    assert s("Afasia di Wernicke e ipotonia?", natural=False) == "Afasia di Wernicke e ipotonia?"


def test_voice_choice(tmp_path, monkeypatch):
    from tutor import voce
    listing = "Alice               it_IT    # Ciao!\nEddy (Italian (Italy)) it_IT    # Ciao!\nDaniel  en_GB # Hello\n"
    assert voce.mac_voice(listing) == "Alice" and voce.mac_voice("Daniel  en_GB # Hello") is None
    assert voce.mac_voice(listing + "Emma (Premium)      it_IT    # Ciao!") == "Emma (Premium)"
    monkeypatch.setattr(voce, "natural_ready", lambda: False)
    monkeypatch.setattr(voce, "computer_voice", lambda: "Alice")
    assert voce.available() == ["computer", "no"]
    assert voce.chosen({"voce_commissario": "nicola"}) == "computer" and voce.chosen({"voce_commissario": "no"}) == "no"
    monkeypatch.setattr(voce, "natural_ready", lambda: True)
    assert voce.chosen({}) == "nicola"


def test_voice_read(tmp_path, monkeypatch):
    from tutor import voce
    monkeypatch.setattr(voce, "CLIPS", tmp_path)
    monkeypatch.setattr(voce, "computer_voice", lambda: "Alice")
    made = []

    def fake(texts, voice):
        for t in texts:
            made.append(t)
            voce.clip(t, voice).write_bytes(b"RIFF")
    monkeypatch.setattr(voce, "_synthesize", fake)
    assert voce.read(["Uno?", "Due?"], "computer") == voce.clip("Uno?", "computer")
    assert voce.read(["Uno?"], "computer") and made.count("Uno?") == 1         # già pronta: non si rifà
    assert voce.read(["Uno?"], "no") is None

    def broken(texts, voice):
        raise RuntimeError("guasta")
    monkeypatch.setattr(voce, "_synthesize", broken)
    assert voce.read(["Tre?"], "computer") is None                             # la simulazione continua, solo scritta


# ------------------------------------------------------------------ parametri FSRS personali
STRONG = (1.5, 4.0, 9.0, 25.0, 6.4133, 0.8334, 3.0194, 0.001, 2.6, 0.1666, 0.796, 1.4835, 0.0614, 0.2629, 1.6483, 0.6014,
          1.8729, 0.5425, 0.0912, 0.0658, 0.1542)


def _study(con, n_topics, reviews, start=date(2026, 1, 1), truth=STRONG, seed=1):
    """Storico finto di chi ricorda secondo i parametri truth; le date le decide l'app."""
    import random
    from fsrs import Card, Rating, Scheduler
    from tutor.memoria import _dt
    rnd, real = random.Random(seed), Scheduler(parameters=truth, learning_steps=(), relearning_steps=())
    eid = db.add_exam(con, "E", None, "clinico")
    for i in range(n_topics):
        cid, day, mind = db.add_chapter(con, eid, f"T{i}", "x"), start + timedelta(days=i % 30), Card(card_id=1)
        for k in range(reviews):
            r = rnd.choice([1, 2, 3, 3]) if k == 0 else (3 if rnd.random() < real.get_card_retrievability(mind, _dt(day)) else 1)
            mind, _ = real.review_card(mind, Rating(r), _dt(day))
            ch = db.chapter(con, cid)
            cj, due = srs.review(ch["card_json"], r, day, db.DEFAULT_OPTIONS)
            db.apply_rating(con, None, cid, r, cj, due, None, day)
            day = due
    return eid


def test_memory_params_need_enough_reviews_and_no_exam_nearby():
    from tutor import memoria
    con = db.connect(":memory:")
    _study(con, 5, 4)
    assert memoria.useful(memoria.histories(con)) == 15
    with pytest.raises(ValueError):
        memoria.compute(con, date(2026, 6, 1))
    assert memoria.saved() is None and memoria.params() == memoria.DEFAULT_PARAMETERS
    t = date(2026, 12, 24)
    assert memoria.free_from([date(2027, 1, 22), date(2027, 1, 27), None], t) == date(2027, 1, 28)
    assert memoria.free_from([date(2027, 6, 1), date(2026, 12, 1)], t) == t


def test_memory_params_activation_keeps_dates_and_is_reversible():
    from tutor import cardinfo, config, memoria
    con = db.connect(":memory:")
    eid = _study(con, 6, 4)
    before = {c["id"]: c for c in db.chapters(con, eid)}
    memoria.activate(con, {"parametri": list(STRONG), "ripassi": 700, "giorno": "2026-06-01"})
    assert memoria.params() == STRONG and srs.scheduler(db.DEFAULT_OPTIONS).parameters == STRONG
    after = {c["id"]: c for c in db.chapters(con, eid)}
    assert all(after[i]["due"] == before[i]["due"] for i in before)
    stab = lambda c: json.loads(c["card_json"])["stability"]
    assert all(json.loads(after[i]["card_json"])["due"] == json.loads(before[i]["card_json"])["due"] for i in before)
    assert all(stab(after[i]) > stab(before[i]) for i in before)
    assert cardinfo.r_at(10, 10) == pytest.approx(0.9)
    memoria.deactivate(con)
    assert memoria.params() == memoria.DEFAULT_PARAMETERS
    assert all(stab(c) == pytest.approx(stab(before[c["id"]])) for c in db.chapters(con, eid))
    (config.DATA_DIR / "memoria.json").write_text('{"parametri": [1, 2]}')      # file rovinato: si resta sui parametri standard
    assert memoria.saved() is None


def test_memory_history_survives_exam_deletion_and_restarts_after_forget():
    from tutor import memoria
    con = db.connect(":memory:")
    eid = _study(con, 3, 4)
    db.reset_chapter(con, db.chapters(con, eid)[0]["id"])
    cid = db.chapters(con, eid)[0]["id"]
    for off in (0, 5):
        cj, due = srs.review(db.chapter(con, cid)["card_json"], 3, date(2026, 9, 1 + off), db.DEFAULT_OPTIONS)
        db.apply_rating(con, None, cid, 3, cj, due, None, date(2026, 9, 1 + off))
    assert sorted(map(len, memoria.histories(con))) == [2, 4, 4, 4]
    db.delete_exam(con, eid)
    assert sorted(map(len, memoria.histories(con))) == [2, 4, 4, 4]
    assert not db.rows(con.execute("SELECT * FROM revlog"))


def test_memory_optimizer_learns_and_beats_standard():
    pytest.importorskip("torch")
    from tutor import memoria
    con = db.connect(":memory:")
    _study(con, 170, 5, seed=2)
    hist = memoria.histories(con)
    train, test = memoria._holdout(hist)
    assert memoria.useful(train) >= memoria.TRAIN_MIN and memoria.useful(test) >= 100
    res = memoria.compute(con, date(2026, 12, 1))
    assert res["migliori"] and res["errore_tuo"] < res["errore_standard"]
    assert res["parametri"] != list(memoria.DEFAULT_PARAMETERS)


def test_memory_params_rejected_when_they_predict_worse(monkeypatch):
    from tutor import memoria
    con = db.connect(":memory:")
    _study(con, 170, 5)
    weak = [0.01, 0.01, 0.01, 0.01, *memoria.DEFAULT_PARAMETERS[4:]]
    monkeypatch.setattr(memoria, "_optimize", lambda hist: weak)
    res = memoria.compute(con, date(2026, 12, 1))
    assert not res["migliori"] and res["parametri"] == list(memoria.DEFAULT_PARAMETERS) and res["ripassi"] == 680


# ---------------------------------------------------------------- scansioni, tabelle e PowerPoint
def _pdf(*texts):
    """PDF minimo: una pagina per testo; None = pagina con la sola immagine (scansione)."""
    import io
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    w = PdfWriter()
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    for t in texts:
        p, s = w.add_blank_page(400, 400), DecodedStreamObject()
        s.set_data(f"BT /F1 9 Tf 20 200 Td ({t or ''}) Tj ET".encode())
        res = {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        if t is None:
            res[NameObject("/XObject")] = DictionaryObject()
        p[NameObject("/Resources")], p[NameObject("/Contents")] = DictionaryObject(res), w._add_object(s)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


LONG = "La terapia in acuto prevede la trombolisi entro quattro ore e mezza dal momento in cui iniziano i sintomi"


def test_scans_are_reported_without_the_reader(monkeypatch):
    monkeypatch.setattr(text_extract.lettore, "ready", lambda: False)
    data, notes = _pdf(LONG, None, LONG), []
    text, pages, _ = text_extract.extract_with_pages("a.pdf", data, notes=notes)
    assert pages == [19, 0, 19] and text == f"{LONG}\n\n{LONG}"
    assert "non lette: 1 su 3" in notes[0] and text_extract.has_scans("a.pdf", data)
    assert not text_extract.has_scans("a.pdf", _pdf(LONG)) and "pptx" not in text_extract.file_types()


def test_reader_changes_only_scans_and_tables(monkeypatch):
    table = "|Sede|Deficit|\n|-|-|\n|Media|Emiparesi|"
    read = [{"testo": "altro", "tabelle": 0}, {"testo": "Testo della scansione", "tabelle": 0},
            {"testo": f"{LONG}\n\n{table}", "tabelle": 1}, {"testo": table, "tabelle": 1}]
    monkeypatch.setattr(text_extract.lettore, "ready", lambda: True)
    monkeypatch.setattr(text_extract.lettore, "read", lambda name, data, scans, progress: read if scans == [2] else 1 / 0)
    notes = []
    out = text_extract._pdf_pages("a.pdf", _pdf(LONG, None, LONG, LONG), notes=notes)
    assert out == [LONG, "Testo della scansione", f"{LONG}\n\n{table}", LONG]      # l'ultima perderebbe testo: resta com'era
    assert "lette: 1, tabelle ricostruite: 1" in notes[0]

    def broken(*a):
        raise text_extract.lettore.ReaderError("guasto")
    monkeypatch.setattr(text_extract.lettore, "read", broken)
    assert text_extract._pdf_pages("a.pdf", _pdf(LONG, None), notes=notes) == [LONG, ""] and "guasto" in notes[-1]


def test_docx_tables_and_local_index_keep_tables():
    import io
    from docx import Document
    d = Document()
    d.add_paragraph("Prima")
    t = d.add_table(2, 2)
    for i, x in enumerate(("Sede", "Deficit", "Media", "Emiparesi")):
        t.cell(i // 2, i % 2).text = x
    d.add_paragraph("Dopo")
    buf = io.BytesIO()
    d.save(buf)
    text = text_extract.extract("a.docx", buf.getvalue())
    assert text == "Prima\n\n|Sede|Deficit|\n|-|-|\n|Media|Emiparesi|\n\nDopo"
    assert planner.local_index("a.docx", text)[0]["testo"] == text


def test_priorities_count_only_if_chosen(tmp_path):
    from tutor import adapt, asked, multi
    con = db.connect(tmp_path / "t.db")
    t = date(2026, 1, 5)
    eid = db.add_exam(con, "E", t + timedelta(days=40), "clinico", {"nuovi_al_giorno": 1, "fuzz": False})
    ids = [db.add_chapter(con, eid, n, "x " * 500, i) for i, n in enumerate(["M · A", "M · B", "M · C", "N · D", "N · E"])]
    adapt.adapt(con, eid, t)
    dates = lambda: [db.chapter(con, i)["planned_date"] for i in ids]  # noqa: E731
    before = dates()
    assert before == sorted(before)
    # spenta: cambiare priorità non sposta nulla, neanche riadattando
    assert adapt.set_priority(con, eid, ids[2], "alta", t) is None and adapt.set_priority(con, eid, ids[4], "alta", t) is None
    adapt.set_priority(con, eid, ids[0], "bassa", t)
    adapt.adapt(con, eid, t)
    assert dates() == before
    # accesa: prima le alte, ma dentro la stessa materia; spenta di nuovo torna com'era
    adapt.weigh(con, eid, True, t)
    order = lambda: sorted(range(5), key=lambda k: dates()[k])  # noqa: E731
    assert order() == [2, 1, 0, 4, 3]
    adapt.set_priority(con, eid, ids[1], "alta", t)
    assert order() == [1, 2, 0, 4, 3]
    assert [x.id for x in multi.load_exam(con, db.exam(con, eid)).topics] == [ids[k] for k in order()]
    adapt.weigh(con, eid, False, t)
    assert dates() == before
    # anche con l'ordine scelto da DeepSeek invece di quello delle sbobine
    db.update_exam(con, eid, options=dict(db.exam(con, eid)["options"], ordine_sbobine=False))
    for i, d in zip(ids, reversed(before)):
        db.update_chapter(con, i, planned_date=d)
    adapt.set_priority(con, eid, ids[4], "bassa", t)
    mine = dates()
    adapt.weigh(con, eid, True, t)
    assert dates() != mine
    adapt.weigh(con, eid, False, t)
    assert dates() == mine
    # le priorità scelte a mano non si alzano da sole
    assert ids[0] not in asked.new_priorities(db.chapters(con, eid), {ids[0]: 9, ids[3]: 9})


def test_priorities_move_reviews_and_queue(tmp_path):
    from tutor import adapt
    con = db.connect(tmp_path / "t.db")
    t = date(2026, 1, 5)
    opts = {**db.DEFAULT_OPTIONS, "fuzz": False, "max_ripassi_al_giorno": 1, "ritenzione_desiderata": 0.85,
            "livelli_settimana": {str(i): "normale" for i in range(7)}}
    eid = db.add_exam(con, "E", t + timedelta(days=200), "clinico", opts)
    card = None
    day = t - timedelta(days=30)
    for _ in range(3):
        card, day = srs.review(card, 3, day, opts)
    last = date.fromisoformat(json.loads(card)["last_review"][:10])
    assert srs.reschedule(card, day, last, opts)[1] == day              # stessa ritenzione: stessa data di FSRS
    ids = [db.add_chapter(con, eid, n, "x", i) for i, n in enumerate("AB")]
    for i, p in zip(ids, ("bassa", "alta")):
        db.update_chapter(con, i, card_json=card, due=day.isoformat(), last_review=last.isoformat(), priority=p)
    due = lambda: [date.fromisoformat(db.chapter(con, i)["due"]) for i in ids]  # noqa: E731
    adapt.weigh(con, eid, True, last)
    low, high = due()
    assert high < day < low
    adapt.weigh(con, eid, False, last)
    assert all(abs((d - day).days) <= 1 for d in due())
    # oltre il limite giornaliero: di norma prima il più in ritardo, se contano prima il più importante
    db.update_chapter(con, ids[0], due="2026-01-01")
    db.update_chapter(con, ids[1], due="2026-01-03")
    assert [c["id"] for c in db.queue(con, eid, opts, t)["ripassi"]] == [ids[0]]
    assert [c["id"] for c in db.queue(con, eid, dict(opts, priorita_nel_piano=True), t)["ripassi"]] == [ids[1]]
    assert srs.for_priority(opts, "alta") is opts


def test_plan_keeps_priorities_chosen_by_hand(monkeypatch):
    seen = {}

    def fake(system, user, validate=None, **kw):
        seen["user"] = user
        return validate({"strategia": "s", "argomenti": [{"id": i, "data_studio": "2026-01-10", "priorita": "media"} for i in (1, 2, 3)]})
    monkeypatch.setattr(planner.deepseek, "json_call", fake)
    topics = [{"id": i, "titolo": f"M · {i}", "minuti": 10, "priorita": "alta" if i == 3 else "media", "fissa": i == 3} for i in (1, 2, 3)]
    for on in (False, True):
        o = {**db.DEFAULT_OPTIONS, "nuovi_al_giorno": 1, "priorita_nel_piano": on}
        by = {a["id"]: a for a in planner.make_plan("E", "clinico", topics, date(2026, 1, 5), date(2026, 2, 5), o)["argomenti"]}
        assert by[3]["priorita"] == "alta" and by[1]["priorita"] == "media" and "fissa" not in seen["user"]
        assert (by[3]["data_studio"] < by[1]["data_studio"]) == on == ('"priorita": "alta"' in seen["user"])
        fb = planner.make_plan("E", "clinico", topics, date(2026, 1, 5), date(2026, 2, 5), o, use_ai=False)
        assert (fb["argomenti"][0]["id"] == 3) == on


@pytest.fixture
def pomo(tmp_path, monkeypatch):
    from tutor import concentrazione, config, deepseek, pomodoro as p
    monkeypatch.delenv("TUTOR_CONCENTRAZIONE", raising=False)
    monkeypatch.setattr(deepseek, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(p, "_watch", lambda s: None)            # il conto lo si fa girare a mano
    rung, clock = [], SimpleNamespace(t=1_800_000_000.0)
    monkeypatch.setattr(p, "_ring", lambda sound, title, text: rung.append(title))
    monkeypatch.setattr(p, "_keep_awake", lambda: None)
    focus, sent = {"fase": "fermo"}, []
    monkeypatch.setattr(concentrazione, "state", lambda: dict(focus))
    monkeypatch.setattr(concentrazione, "send", lambda a, e=None: (sent.append(a), focus.update(fase={"pausa": "pausa", "riprendi": "attivo"}[a])))

    def pass_time(seconds, step=10.0, busy=None):
        """Fa scorrere il tempo; il conto si riattacca a ogni fase, come farebbe _watch."""
        end = clock.t + seconds

        def sleep(_):
            if clock.t >= end:
                raise TimeoutError
            clock.t = min(end, clock.t + step)
            if busy:
                busy()
        monkeypatch.setattr(p.time, "sleep", sleep)
        while (s := p._read()) and p._runs(s):
            try:
                p._count(s["id"])
            except TimeoutError:
                return
        clock.t = end
    monkeypatch.setattr(p.time, "time", lambda: clock.t)
    # la data di pomodoro.vivo segue l'orologio finto
    import os
    real = Path.touch

    def touch(self, *a, **k):
        real(self, *a, **k)
        os.utime(self, (clock.t, clock.t))
    monkeypatch.setattr(Path, "touch", touch)
    return SimpleNamespace(p=p, clock=clock, rung=rung, focus=focus, sent=sent, go=pass_time, on=lambda: monkeypatch.setenv("TUTOR_CONCENTRAZIONE", str(tmp_path / "c")))


def test_pomodoro_cycle_long_break_and_log(pomo):
    p = pomo.p
    p.save_options(studio=50, pausa=10, lunga=30, ogni=2, da_solo=True)
    p.start(3)
    pomo.go(49 * 60)
    s = p.current()
    assert s["fase"] == "studio" and 50 <= s["resta"] <= 70
    pomo.go(2 * 60)
    assert p.current()["fase"] == "pausa" and pomo.rung == ["Pomodoro finito"]
    pomo.go(10 * 60)
    assert p.current()["fase"] == "studio"
    pomo.go(50 * 60)
    assert p.current()["fase"] == "lunga" and p.current()["fatti"] == 2
    pomo.go(31 * 60)
    assert p.current()["fase"] == "studio" and p.current()["fatti"] == 0
    day = date.fromtimestamp(pomo.clock.t)
    rows = p.by_day(day, 7)
    assert sum(r["pomodori"] for r in rows) == 2 and sum(r["secondi"] for r in rows) == 6000
    p.save_options(da_solo=False)
    p.skip()                                    # interrotto dopo circa un minuto: non è un pomodoro completo
    pomo.go(20 * 60)
    assert p.current()["fase"] == "pronto" and pomo.rung[-1] == "Pausa finita"
    p.skip()
    assert p.current()["fase"] == "studio"
    p.stop()
    assert p.current() is None and sum(r["pomodori"] for r in p.by_day(day, 7)) == 2


def test_pomodoro_pause_and_computer_asleep(pomo):
    p = pomo.p
    p.start()
    pomo.go(600)
    p.pause()
    left = p.current()["resta"]
    pomo.clock.t += 3600
    assert p.current()["resta"] == left and p.current()["in_pausa"]
    p.resume()
    pomo.go(300)
    pomo.clock.t += 7200                        # stop del computer durante lo studio
    pomo.go(1)
    s = p.current()
    assert s["fase"] == "studio" and s["in_pausa"] and abs(s["resta"] - 600) < 15 and pomo.rung == []
    p.resume()
    pomo.go(605)
    assert p.current()["fase"] == "pausa"
    pomo.clock.t += 7200                        # stop durante la pausa: la pausa è finita, senza suonare al risveglio
    pomo.go(1)
    assert p.current()["fase"] == "pronto" and pomo.rung == ["Pomodoro finito"]


def test_pomodoro_breaks_stop_the_focus_session(pomo):
    p = pomo.p
    pomo.on()
    pomo.focus["fase"] = "attivo"
    p.start()
    pomo.go(26 * 60)
    assert p.current()["fase"] == "pausa" and pomo.sent == ["pausa"]
    pomo.go(5 * 60)
    assert p.current()["fase"] == "pronto" and pomo.sent == ["pausa"]       # finché non ricomincia resta ferma
    p.skip()
    assert pomo.sent == ["pausa", "riprendi"] and pomo.focus["fase"] == "attivo"
    pomo.go(26 * 60)
    pomo.go(60, busy=lambda: pomo.focus.update(fase="attivo"))              # riprende la sessione a mano: la pausa finisce
    assert p.current()["fase"] == "studio"
    pomo.focus["fase"] = "pausa"                # l'ha fermata lui: il pomodoro non la riaccende
    n = len(pomo.sent)
    pomo.go(24 * 60)
    pomo.go(2 * 60)
    assert p.current()["fase"] == "pausa"
    p.skip()
    assert len(pomo.sent) == n
    pomo.focus.update(fase="attivo", registra=True)                         # sta ripetendo a voce: la pausa aspetta
    pomo.go(30 * 60)
    assert p.current()["fase"] == "studio"
    pomo.focus["registra"] = False
    pomo.go(20)
    assert p.in_break() and pomo.focus["fase"] == "pausa"


def test_pomodoro_counts_by_itself(tmp_path, monkeypatch):
    import time
    from tutor import config, deepseek, pomodoro as p
    monkeypatch.delenv("TUTOR_CONCENTRAZIONE", raising=False)
    monkeypatch.setattr(deepseek, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(p, "_ring", lambda *a: None)
    p.save_options(studio=0.01, pausa=60)
    p.start()
    for _ in range(40):
        if p.current()["fase"] == "pausa":
            break
        time.sleep(0.1)
    assert p.current()["fase"] == "pausa"
    p.stop()


# ------------------------------------------------------------------ lettore delle sbobine
def _pdf_exam(tmp_path, monkeypatch):
    """Esame creato prima che l'app conservasse i PDF, più il «PDF» (qui solo il testo delle pagine): la pagina 2 è di tutti e due i capitoli."""
    from tutor import reader
    con = db.connect(tmp_path / "t.db")
    e = db.add_exam(con, "Neuro", date(2027, 1, 27), "clinico")
    line = lambda who, k: f"Nella {who} il punto {k} di {who} riguarda il segno {k * 37} e per {who} la terapia {k * 91}."
    head = "Sbobine di neurologia 2026 2027\n"
    a, b = [line("miastenia", k) for k in range(30)], [line("epilessia", k) for k in range(30)]
    ca, cb = db.add_chapter(con, e, "Miastenia", "\n".join(a), 0), db.add_chapter(con, e, "Epilessia", "\n".join(b), 1)
    pages = [head + " \n".join(a[:20]), head + " \n".join(a[20:] + b[:10]), head + " \n".join(b[10:])]
    sid = con.execute("INSERT INTO sources(exam_id, name, sha, pages, created_at) VALUES (?,?,?,?,?)", (e, "s.pdf", "abc", 3, db.now())).lastrowid
    (reader.folder() / "abc.pdf").write_bytes(b"%PDF")
    (reader.folder() / "abc.json").write_text(json.dumps([reader.norm(p)[0] for p in pages]))
    return con, e, ca, cb, sid, a, b


def _mark(i, kind, page, text, start=0):
    return {"id": f"m{i}", "kind": kind, "page": page, "start": start, "stop": start + len(text), "text": text, "at": i}


def test_reader_links_old_chapters_and_keeps_progress(tmp_path, monkeypatch):
    from tutor import reader
    con, e, ca, cb, sid, a, b = _pdf_exam(tmp_path, monkeypatch)
    db.update_chapter(con, ca, reps=4, due="2027-01-02")
    assert reader.link(con, e) == 2 and reader.link(con, e) == 0
    x, y = db.chapter(con, ca), db.chapter(con, cb)
    assert (reader.pages_of(x), reader.pages_of(y)) == ([1, 2], [2, 3])
    assert (x["reps"], x["due"], x["text"]) == (4, "2027-01-02", "\n".join(a))
    db.delete_exam(con, e)
    reader.cleanup(con)
    assert not list(reader.folder().iterdir())


def test_reader_marks_reach_deepseek_only_where_they_belong(tmp_path, monkeypatch):
    from tutor import reader
    con, e, ca, cb, sid, a, b = _pdf_exam(tmp_path, monkeypatch)
    x, y = db.chapter(con, ca), db.chapter(con, cb)
    assert reader.exam_text(con, x) == (x["text"], "") == reader.study_text(con, x)          # senza segni non cambia niente
    reader.link(con, e)
    x, y = db.chapter(con, ca), db.chapter(con, cb)
    reader.save_marks(con, x, [_mark(1, "importante", 1, a[3]), _mark(2, "non_chiesto", 2, " \n".join(b[:3])),
                               _mark(3, "non_chiesto", None, a[5] + "\n" + a[6], x["text"].index(a[5])), _mark(4, "boh", 1, a[1]),
                               _mark(5, "importante", 3, b[20])])
    assert [m["id"] for m in reader.marks(con, x)] == ["m1", "m2", "m3"]                    # tipo sconosciuto e pagina non sua: scartati
    text, rules = reader.exam_text(con, x)
    assert f"[[IMPORTANTE]]{a[3][:-1]}[[/IMPORTANTE]]" in text and f"[[NON CHIESTO]]{a[5]}\n{a[6][:-1]}[[/NON CHIESTO]]" in text
    assert "APPOSTA" in rules and "IMPORTANTI" in rules and text.count("[[NON CHIESTO]]") == 1
    short, _ = reader.study_text(con, x)
    assert a[5] not in short and a[7] in short and "[…]" in short
    text, _ = reader.exam_text(con, y)                                                       # il segno sulla pagina in comune vale per l'altro capitolo
    assert text.startswith("[[NON CHIESTO]]" + b[0]) and reader.summary(con, x)["persi"] == []
    reader.save_marks(con, x, [_mark(1, "non_chiesto", 1, a[3]), _mark(6, "importante", 1, a[3])])
    assert reader.summary(con, x)["importante"] and not reader.summary(con, x)["non_chiesto"]     # vale l'ultimo
    reader.save_marks(con, x, [_mark(7, "non_chiesto", 1, "una figura con parole che nel testo del capitolo non esistono")])
    text, rules = reader.exam_text(con, x)
    assert text == x["text"] and "una figura con parole" in rules
    assert not reader.nothing_left(con, x)
    reader.save_marks(con, x, [_mark(8, "non_chiesto", None, x["text"])])
    assert reader.nothing_left(con, x)


def test_reader_finds_text_with_different_spacing(tmp_path, monkeypatch):
    from tutor import reader
    t = "L’eﬃcacia della trombolisi è più alta entro quattro ore e mezza dall'esordio dei sintomi, poi cala rapidamente."
    n, where = reader.norm(t)
    assert "lefficaciadellatrombolisiepiualta" in n and len(n) == len(where)
    q = reader.norm("l'efficacia  della trombo\nlisi è più alta")[0]
    (a, b), = reader._find(n, q, 0, len(n), 0)
    assert t[where[a]:where[b - 1] + 1] == "L’eﬃcacia della trombolisi è più alta"
    holes = reader.norm("trombolisi è più alta entro quattro ore XXXX e mezza dall'esordio dei sintomi, poi cala")[0]
    assert sum(b - a for a, b in reader._find(n, holes, 0, len(n), 20)) > 40


def test_skipped_parts_in_mistakes_and_sheets(tmp_path, monkeypatch):
    from tutor import deepseek, mistakes, reader, sheets
    con, e, ca, cb, sid, a, b = _pdf_exam(tmp_path, monkeypatch)
    x = db.chapter(con, ca)
    reader.save_marks(con, x, [_mark(1, "non_chiesto", None, a[5], x["text"].index(a[5]))])
    s = db.add_session(con, ca, "", {}, "", {}, {"errori": [], "concetti_mancanti": [a[5], a[5] + " bis", a[9]]})
    mistakes.collect(con, e)
    seen = {}

    def fake(system, user, check, **kw):
        seen.update(system=system, user=user)
        return check({"voci": [{"n": 1, "non_chiesta": True}, {"n": 2, "stessa_di": "N1"}, {"n": 3, "domanda": "q", "risposta": "r"}]})
    monkeypatch.setattr(deepseek, "json_call", fake)
    assert mistakes.prepare(con, e, date(2026, 12, 25)) == []
    assert "[[NON CHIESTO]]" in seen["user"] and "non_chiesta" in seen["system"]
    assert [m["correct"] for m in mistakes.queue(con, e, date(2026, 12, 25))] == [a[9]]
    assert len(mistakes.listing(con, e, "tolta")) == 2
    monkeypatch.setattr(deepseek, "json_call", lambda system, user, check, **kw: seen.update(user=user) or check(
        {"in_una_frase": "f", "punti_chiave": ["1", "2", "3"]}))
    assert sheets.build(con, [x]) == [] and a[5] not in seen["user"]
    assert not sheets.stored(con, e)[ca]["vecchia"]
    reader.save_marks(con, x, [])
    assert sheets.stored(con, e)[ca]["vecchia"]


def test_pomodoro_never_leaves_the_mac_awake(monkeypatch):
    import os
    from tutor import pomodoro as p
    ran = []
    monkeypatch.setattr(p, "_run", lambda *cmd: ran.append(cmd))
    monkeypatch.setattr(p.sys, "platform", "darwin")
    p._keep_awake()
    assert ran == [("caffeinate", "-i", "-w", str(os.getpid()))]


# ------------------------------------------------------------------ checkpoint
def _check_exam(tmp_path, monkeypatch, size="brevi"):
    from tutor import checkpoint, deepseek
    monkeypatch.setattr(deepseek, "SETTINGS", tmp_path / "settings.json")
    con, e, ca, *_ = _pdf_exam(tmp_path, monkeypatch)
    part = lambda name, n: f"{name.upper()}\n" + "\n".join(f"Il {name.lower()} numero {k} si riconosce dal segno {k * 13} e si tratta con il farmaco {k * 7}." for k in range(n))
    db.update_chapter(con, ca, text="\n".join([part("Colera", 12), part("Tetano", 11), part("Morbillo", 12)]), pages=3)
    checkpoint.save_options(sezioni=size)
    return con, e, db.chapter(con, ca), checkpoint


def test_checkpoint_sections_follow_titles_and_skip_what_is_not_asked(tmp_path, monkeypatch):
    from tutor import reader
    con, e, ch, ck = _check_exam(tmp_path, monkeypatch)
    text = ch["text"]
    s = ck.sections(con, ch)
    assert s["di"] == 3 and s["n"] == 1 and text[s["ora"][1]:].startswith("TETANO\n")
    a, b = s["ora"]
    ck.save(con, ch, a, b, "da solo", seen=True)
    mid = text[b:text.index("MORBILLO\n")]
    reader.save_marks(con, ch, [_mark(1, "non_chiesto", None, mid, b)])
    s = ck.sections(con, ch)
    assert s["di"] == 2 and text[s["ora"][0]:].startswith("MORBILLO\n")            # la sezione che non chiedono si salta da sola
    from tutor import deepseek
    deepseek.set_setting("checkpoint", {"pagine": 4.0, "deepseek": True})           # scelta fatta quando le sezioni andavano a pagine
    assert ck.options()["sezioni"] == "lunghe" and ck.sections(con, ch)["di"] == 2 and len(ck.sections(con, ch)["fatte"]) == 1    # la nuova lunghezza non tocca quelle fatte
    db.update_chapter(con, ch["id"], text="Titolo nuovo\n" + text)
    assert ck.sections(con, db.chapter(con, ch["id"]))["fatte"] == []


def test_checkpoint_sends_one_section_and_brings_back_only_missed_points(tmp_path, monkeypatch):
    from tutor import deepseek, reader
    con, e, ch, ck = _check_exam(tmp_path, monkeypatch)
    text, (a, b) = ch["text"], ck.sections(con, ch)["ora"]
    line = lambda k: f"Il colera numero {k} si riconosce dal segno {k * 13}"
    reader.save_marks(con, ch, [_mark(1, "non_chiesto", None, line(4), text.index(line(4))), _mark(2, "importante", None, line(6), text.index(line(6)))])
    seen = {}

    def fake(system, user, check, **kw):
        seen.update(system=system, user=user, kw=kw)
        return check({"mancano": [{"punto": "segno 26", "citazione": line(2).upper(), "domanda": "Come si riconosce il secondo?"}, {"punto": "altro", "citazione": "non c'è"},
                                  {"punto": "il farmaco è il 7", "citazione": "si tratta con il farmaco 7"}],
                      "errori": [{"detto": "farmaco 9", "corretto": "farmaco 7", "citazione": "si tratta con il farmaco 7", "domanda": "Quale farmaco?"}], "commento": "Bene."})
    monkeypatch.setattr(deepseek, "json_call", fake)
    res = ck.check(con, ch, a, b, "ho detto questo")
    assert line(4) not in seen["user"] and "Tetano" not in seen["user"] and "[[IMPORTANTE]]" in seen["user"] and "[…]" in seen["system"]
    assert seen["kw"]["purpose"] == "checkpoint"
    assert [p["tipo"] for p in res["punti"]] == ["errore", "manca", "manca"]
    assert ck.passage(ch, res["punti"][1]) == line(2) and res["punti"][2]["start"] is None
    ck.save(con, ch, a, b, "deepseek", "ho detto questo", res["punti"], res["commento"])
    row = ck.rows(con, ch)[0]
    assert not row["seen"]
    ck.add_missed(con, ch, row, [line(8), line(8), "Tetano"])                      # doppione e passaggio di un'altra sezione: non entrano
    row = ck.rows(con, ch)[0]
    assert len(row["points"]) == 4 and ck.cue(ch, row["points"][3]).startswith("Come continua: «Il colera")
    reader.save_marks(con, ch, [_mark(3, "non_chiesto", None, line(8), text.index(line(8)))])
    left = ck.missed(con, ch, [row])
    assert len(left) == 3                                                         # segnato dopo come non chiesto: non torna
    monkeypatch.setattr(deepseek, "json_call", lambda s, u, check, **kw: check({"punti": [{"n": 2, "sa": True}, {"n": 1, "sa": False, "nota": "quale?"}, {"n": 3, "sa": "no"}]}))
    ck.answer(con, ch, left, ck.recheck(ch, left, "…"))
    left = ck.missed(con, ch, ck.rows(con, ch))
    assert [p["punto"] for p in left] == ["farmaco 7", "altro"] and left[0]["nota"] == "quale?"
    assert db.chapter(con, ch["id"])["due"] is None and not con.execute("SELECT 1 FROM revlog").fetchone()
    db.reset_chapter(con, ch["id"])
    assert ck.rows(con, ch) == []


def test_checkpoint_cost_only_for_new_chapters(tmp_path, monkeypatch):
    from tutor import estimate
    con, e, ch, ck = _check_exam(tmp_path, monkeypatch, "medie")
    new = {"text": "Una frase di sei parole qui. " * 800, "pages": 10, "due": None, "planned_date": "2026-01-01"}
    monkeypatch.setattr(estimate, "measured_output", lambda *a, **k: None)
    tok = lambda chs: estimate.exam_tokens(chs, date(2026, 2, 10), dict(db.DEFAULT_OPTIONS), today=date(2026, 1, 1))
    t = tok([new, dict(new, due="2026-01-05")])
    assert t["checkpoint"]["chiamate"] == 8                                       # 6 sezioni, la divisione e i punti mancati
    ck.save_options(deepseek=False)
    off = tok([new])
    assert off["checkpoint"]["chiamate"] == 0
    ck.save_options(deepseek=True)
    more = estimate.exam_cost(tok([new]), "deepseek-flash")[1] / estimate.exam_cost(off, "deepseek-flash")[1]
    assert 1.05 < more < 1.35


def test_sections_find_titles_inside_lines():
    from tutor import sezioni as z
    text = ("CAPITOLO 9 MIASTENIA GRAVIS La malattia colpisce la giunzione. Epidemiologia\nSi tratta di una malattia rara. Mario Rossi 12\n\n"
            "SINDROME DI LAMBERT-EATON È dovuta ad anticorpi; la TC del torace serve SEMPRE per il tumore. Mario Rossi 13\n\nNel siero si cercano gli anticorpi. "
            "Inoltre, i pazienti con Il dubbio ripetono. Mario Rossi 14\n\nTERAPIA Si usa la piridostigmina, come nella miastenia di Lambert e di Eaton, e si cerca sempre un tumore del polmone.")
    assert [(n, lv) for _, _, n, lv in z.titles(text)] == [("MIASTENIA GRAVIS", 1), ("Epidemiologia", 3), ("SINDROME DI LAMBERT-EATON", 1), ("TERAPIA", 2)]
    b = text.index("SINDROME")
    assert z.name(text, b, len(text)) == "Sindrome di Lambert-Eaton, Terapia"
    assert z.name(text, text.index("TERAPIA"), len(text)) == "Sindrome di Lambert-Eaton · Terapia"


def test_sections_cut_long_text_between_sentences():
    from tutor import sezioni as z
    topic = lambda w: " ".join(f"La {w} {k} dipende dalla {w} centrale e dal nucleo {w} laterale." for k in range(45))
    text = f"{topic('retina')} {topic('coclea')} {topic('milza')}"
    plan = z.plan(text, 0, "medie")
    assert [text[a:a + 9] for a, _ in plan] == ["La retina", "La coclea", "La milza "] and plan[-1][1] == len(text)
    assert z.plan(text, plan[0][1], "medie") == plan[1:]                            # finita una sezione, le altre non si spostano
    sizes = [z.words(text[a:b]) for a, b in z.plan(text, 0, "brevi")]
    assert max(sizes) <= 500 and len(sizes) > 3
    flat = "parola " * 3000
    assert all(100 <= z.words(flat[a:b]) <= 900 for a, b in z.plan(flat, 0, "medie")) and z.plan("breve", 0, "medie") == ((0, 5),)


def test_sections_ask_deepseek_once_and_check_the_numbers(tmp_path, monkeypatch):
    from tutor import deepseek, sezioni as z
    con, e, ch, ck = _check_exam(tmp_path, monkeypatch, "medie")
    assert not ck.to_split(con, ch)                                                 # ha i titoli: DeepSeek non serve
    text = " ".join(f"La frase numero {k} parla di un organo e della sua funzione." for k in range(150))
    db.update_chapter(con, ch["id"], text=text)
    ch = db.chapter(con, ch["id"])
    calls = []

    def fake(system, user, check, **kw):
        calls.append(kw)
        assert "[150] La frase numero 149" in user
        for wrong in ([{"frase": 151, "titolo": "x"}], [{"frase": n, "titolo": "x"} for n in range(10, 140, 10)]):
            with pytest.raises(ValueError):
                check({"argomenti": wrong})
        return check({"argomenti": [{"frase": 1, "titolo": "Inizio"}, {"frase": 41, "titolo": "Cuore"}, {"frase": 95, "titolo": "Rene"}]})
    monkeypatch.setattr(deepseek, "json_call", fake)
    assert ck.to_split(con, ch)
    z.find(con, ch)
    assert not ck.to_split(con, ch) and len(calls) == 1 and calls[0]["thinking"] is False
    a, b = ck.sections(con, ch)["ora"]
    assert ck.title(con, ch, a, b) == "Inizio" and text[b:].startswith("La frase numero 40 ") and ck.title(con, ch, b, len(text)) == "Cuore, Rene"
    ck.save_options(deepseek=False)
    assert not ck.to_split(con, ch) and ck.title(con, ch, b, len(text)) == ""
    db.update_chapter(con, ch["id"], text=text + " Una frase nuova in fondo.")
    ck.save_options(deepseek=True)
    assert ck.to_split(con, db.chapter(con, ch["id"]))                              # il testo è cambiato: si richiede


def test_compare_priorities_is_fair(tmp_path):
    from tutor import adapt, asked, confronto
    con = db.connect(tmp_path / "t.db")
    t = date(2026, 1, 5)
    eid = db.add_exam(con, "E", t + timedelta(days=25), "clinico", {"nuovi_al_giorno": 1})
    ids = [db.add_chapter(con, eid, f"M · {i}", "x " * 900, i) for i in range(12)]
    for i in ids[:4]:
        db.update_chapter(con, i, priority="alta")
    adapt.adapt(con, eid, t)
    snap = [dict(c) for c in db.chapters(con, eid)]
    same = confronto.compare(con, eid, t, runs=3)
    assert not same["diverse"] and len(confronto.verdict(same)) == 1
    assert [dict(c) for c in db.chapters(con, eid)] == snap                       # il confronto non scrive nulla
    # le predefinite restano da parte anche dopo due modifiche a mano
    for i in ids[-4:]:
        adapt.set_priority(con, eid, i, "bassa", t)
        adapt.set_priority(con, eid, i, "alta", t)
    for i in ids[:4]:
        adapt.set_priority(con, eid, i, "bassa", t)
    res = confronto.compare(con, eid, t, runs=6)
    assert [res["predefinite"][i] for i in ids] == ["alta"] * 4 + ["media"] * 8 and len(res["diverse"]) == 8
    v = res["voti"]                                                               # ognuno vince nella propria ipotesi, non sempre tu
    assert v["tue"]["tue"][1] > v["predefinite"]["tue"][1] and v["tue"]["predefinite"][1] < v["predefinite"]["predefinite"][1]
    assert confronto.verdict(res)[0]["tipo"] == "dipende"
    # con le domande vere decidono quelle, anche contro le tue
    asked.save(con, eid, "testo", [{"domanda": f"D{i}", "volte": 8, "chapter_id": i} for i in ids[:4]])
    res = confronto.compare(con, eid, t, runs=6)
    assert res["domande"] == 32 and confronto.verdict(res)[0]["tipo"] == "peggio"
    # acceso o spento, il confronto dà gli stessi numeri
    adapt.weigh(con, eid, True, t)
    assert confronto.compare(con, eid, t, runs=6)["voti"] == res["voti"]


def test_defaults_from_plan_saved_before():
    from tutor import confronto
    ex = {"plan": {"argomenti": [{"id": 1, "priorita": "alta"}, {"id": 2, "priorita": "media", "predefinita": "bassa"}]}}
    chs = [{"id": i, "priority": "media", "priority_set": s, "priority_auto": None} for i, s in ((1, 1), (2, 1), (3, 0), (4, 1))]
    assert confronto.defaults(ex, chs) == {1: "alta", 2: "bassa", 3: "media", 4: "media"}


def _psi_and_neuro(con, today):
    ids = []
    for name, days in (("Psichiatria", 28), ("Neurologia", 33)):
        eid = db.add_exam(con, name, today + timedelta(days=days), "clinico", dict(CAL))
        for i in range(12):
            db.add_chapter(con, eid, f"{name} {i}", "parola " * 1500, i)
        ids.append(eid)
    return ids


def test_exam_switched_off_counts_nowhere_and_comes_back_whole(tmp_path):
    from tutor import adapt, multi
    con, today = db.connect(tmp_path / "t.db"), date(2026, 12, 25)
    a, b = _psi_and_neuro(con, today)
    for e in (a, b):
        adapt.adapt(con, e, today)
    before, other = db.chapters(con, a), db.chapters(con, b)
    assert adapt.set_active(con, a, False, today) is None               # piani separati: l'altro non si sposta
    assert [e["id"] for e in db.enabled(con)] == [b] == [e["id"] for e in multi.active(db.exams(con), today)]
    assert db.chapters(con, a) == before and db.chapters(con, b) == other
    adapt.set_active(con, a, True, today)
    assert len(db.enabled(con)) == 2 and db.chapters(con, a) == before


def test_exam_switched_off_leaves_the_combined_plan(tmp_path):
    from tutor import adapt, multi
    con, today = db.connect(tmp_path / "t.db"), date(2026, 12, 25)
    a, b = _psi_and_neuro(con, today)
    multi.save(con, [db.exam(con, a), db.exam(con, b)], today, 240, 0.3)
    before, other = db.chapters(con, a), db.chapters(con, b)
    assert adapt.set_active(con, a, False, today) > 0
    assert multi.combined(con, today) == [] and db.chapters(con, a) == before
    adapt.set_active(con, a, True, today)
    assert len(multi.combined(con, today)) == 2
    assert db.chapters(con, a) == before and db.chapters(con, b) == other


def _long_and_short(con, today, opts=None):
    """Un esame con capitoli di lunghezza molto diversa: quelli lunghi vicini tra loro."""
    eid = db.add_exam(con, "Neuro", today + timedelta(days=33), "clinico", dict({"nuovi_al_giorno": 2, "max_ripassi_al_giorno": 200}, **(opts or {})))
    for i in range(30):
        db.add_chapter(con, eid, f"Neuro {i}", "parola " * (9000 if 8 <= i < 12 else 1500), i)
    return eid


def test_pace_compare_prefers_the_even_plan_and_changes_nothing(tmp_path):
    from tutor import adapt, ritmo
    con, t = db.connect(tmp_path / "t.db"), date(2026, 12, 25)
    eid = _long_and_short(con, t)
    adapt.adapt(con, eid, t)
    before, opts = db.chapters(con, eid), db.exam(con, eid)["options"]
    res = ritmo.compare(con, eid, t, extra=60, runs=3)
    assert db.chapters(con, eid) == before and db.exam(con, eid)["options"] == opts
    plans, top = res["piani"], res["conviene"]
    assert top not in (None, ritmo.NOW) and plans[top]["in_tempo"] and plans[top]["picco"] < plans[ritmo.NOW]["picco"]
    assert not plans["m60"]["in_tempo"] and plans["m60"]["fuori"] > 0           # un'ora al giorno non basta, e si vede
    assert plans[ritmo.NOW]["fine"].isoformat() == max(c["planned_date"] for c in before)


def test_pace_compare_uses_the_dates_you_moved(tmp_path):
    from tutor import adapt, ritmo
    con, t = db.connect(tmp_path / "t.db"), date(2026, 12, 25)
    eid = _long_and_short(con, t)
    adapt.adapt(con, eid, t)
    db.update_chapter(con, db.chapters(con, eid)[-1]["id"], planned_date="2027-01-25")
    assert ritmo.compare(con, eid, t, runs=2)["piani"][ritmo.NOW]["fine"] == date(2027, 1, 25)


def test_pace_applied_matches_the_comparison_and_can_be_undone(tmp_path):
    from tutor import adapt, ritmo
    con, t = db.connect(tmp_path / "t.db"), date(2026, 12, 25)
    eid = _long_and_short(con, t)
    adapt.adapt(con, eid, t)
    db.update_chapter(con, db.chapters(con, eid)[-1]["id"], planned_date="2027-01-25")
    before, pace = db.chapters(con, eid), ritmo.pace(db.exam(con, eid)["options"])
    p = ritmo.compare(con, eid, t, runs=2)
    p = p["piani"][p["conviene"]]
    adapt.set_pace(con, eid, p["opzioni"], t)
    assert max(c["planned_date"] for c in db.chapters(con, eid)) == p["fine"].isoformat()
    assert ritmo.compare(con, eid, t, runs=2)["conviene"] == ritmo.NOW          # già in uso: non ne propone un altro
    assert adapt.undo_pace(con, eid, t) and db.chapters(con, eid) == before
    assert ritmo.pace(db.exam(con, eid)["options"]) == pace and not adapt.undo_pace(con, eid, t)


def test_undo_pace_respects_a_calendar_changed_meanwhile(tmp_path):
    from tutor import adapt
    con, t = db.connect(tmp_path / "t.db"), date(2026, 12, 25)
    eid = _long_and_short(con, t)
    adapt.adapt(con, eid, t)
    adapt.set_pace(con, eid, {"nuovi_al_giorno": 5, "minuti_al_giorno": 600, "limita_per_tempo": True}, t)
    db.update_exam(con, eid, options=dict(db.exam(con, eid)["options"], giorni_speciali={"2026-12-28": "riposo"}))
    adapt.undo_pace(con, eid, t)
    assert "2026-12-28" not in {c["planned_date"] for c in db.chapters(con, eid)}


def test_minutes_needed_is_enough_and_not_more(tmp_path):
    from tutor import ritmo
    con, t = db.connect(tmp_path / "t.db"), date(2026, 12, 25)
    ex = db.exam(con, _long_and_short(con, t))
    o, exam = ex["options"], ex["exam_date_d"]
    ts = ritmo.topics_of(db.chapters(con, ex["id"]), o)
    m = ritmo.minutes_needed(ts, t, exam, o)
    ok = lambda x: ritmo.spread(ts, t, exam, dict(o, **ritmo.balanced(x, o)))["in_tempo"]  # noqa: E731
    assert ok(m) and not ok(m - 30)


def test_pomodoro_dial():
    import re
    import xml.etree.ElementTree as ET
    from tutor import pomodoro as p
    assert [p.scale(m)[0] for m in (0.5, 5, 25, 30, 50, 61, 180)] == [5, 5, 30, 30, 60, 90, 180]
    for minutes in (1, 5, 7, 15, 25, 45, 50, 90, 100, 180):
        for left in (0, 1, minutes * 30, minutes * 60):
            ET.fromstring(p.dial(left, minutes * 60, "studio"))         # SVG valido
        assert all(t % s == 0 for t, s, _ in [p.scale(minutes)])

    def hand(left):
        return tuple(map(float, re.search(r'lancetta" x1="100" y1="100" x2="([\d.]+)" y2="([\d.]+)"', p.dial(left, 1800, "studio")).groups()))
    assert hand(0) == (100, 34) and hand(900) == (100, 166)             # a zero in alto, a metà in basso
    assert hand(450)[0] == 34 and hand(1350)[0] == 166                  # senso orario: a tre quarti dal termine è a destra
    assert "Resta 1 minuto" in p.dial(40, 300, "pausa", True) and "fermo" in p.dial(40, 300, "pausa", True)


def test_simulator_dates_follow_the_plan_or_the_hours(tmp_path):
    from tutor import adapt, ritmo
    con, t = db.connect(tmp_path / "t.db"), date(2026, 12, 25)
    eid = _long_and_short(con, t)
    adapt.set_pace(con, eid, ritmo.balanced(480, db.exam(con, eid)["options"]), t)
    db.update_chapter(con, db.chapters(con, eid)[-1]["id"], planned_date="2027-01-24")
    ex, chs = db.exam(con, eid), db.chapters(con, eid)
    o, exam = ex["options"], ex["exam_date_d"]
    use = ritmo.sim_dates(chs, [{"id": -1, "minuti": 60}], t, exam, o)
    assert {c["id"]: c["planned_date"] for c in chs} == {k: v.isoformat() for k, v in use.items() if k > 0} and use[-1] >= t
    mins = {c["id"]: planner.est_minutes(c["text"]) for c in chs}

    def heaviest(dates):
        day = {}
        for k, d in dates.items():
            day[d] = day.get(d, 0) + mins[k]
        return max(day.values())
    by_count = ritmo.sim_dates(chs, [], t, exam, o, {"nuovi_al_giorno": 4, "limita_per_tempo": False})
    by_hours = ritmo.sim_dates(chs, [], t, exam, o, ritmo.balanced(480, o))
    assert heaviest(by_hours) < heaviest(by_count)
    assert ritmo.sim_dates(chs, [], t, None, o, ritmo.balanced(480, o))            # anche senza data d'esame


def test_topic_cap_is_optional_when_hours_decide():
    t, exam = date(2026, 12, 28), date(2027, 1, 27)
    ts = [{"id": i, "minuti": 20} for i in range(20)]
    o = dict(db.DEFAULT_OPTIONS, limita_per_tempo=True, minuti_al_giorno=240, nuovi_al_giorno=2)
    capped = planner.distribute(ts, t, exam, o)[0]
    free = planner.distribute(ts, t, exam, dict(o, tetto_argomenti=False))[0]
    first = t.isoformat()
    assert list(capped.values()).count(first) == 2 and list(free.values()).count(first) == 6      # 120 minuti per i nuovi
    assert "4 ore" in planner.pace_text(o) and "massimo" not in planner.pace_text(dict(o, tetto_argomenti=False))


def test_simulator_settings_applied_with_new_hours_can_be_undone(tmp_path):
    from tutor import adapt, ritmo
    con, t = db.connect(tmp_path / "t.db"), date(2026, 12, 25)
    eid = _long_and_short(con, t)
    adapt.adapt(con, eid, t)
    before, o = db.chapters(con, eid), db.exam(con, eid)["options"]
    adapt.set_pace(con, eid, ritmo.balanced(480, o) | {"ritenzione_desiderata": 0.8}, t)
    assert db.exam(con, eid)["options"]["ritenzione_desiderata"] == 0.8
    adapt.undo_pace(con, eid, t)
    assert db.chapters(con, eid) == before and db.exam(con, eid)["options"]["ritenzione_desiderata"] == o["ritenzione_desiderata"]


def test_theme_choice(tmp_path, monkeypatch):
    from streamlit import config as st_config
    from tutor import deepseek, tema
    monkeypatch.setattr(deepseek, "SETTINGS", tmp_path / "settings.json")
    before = {k: st_config.get_option(k) for k in st_config.get_config_options() if k.startswith("theme.")}
    try:
        assert tema.current() == "auto"
        tema.apply()
        assert not tema.apply()                                             # niente di nuovo: la pagina non riparte
        light, dark = st_config.get_option("theme.light.backgroundColor"), st_config.get_option("theme.dark.backgroundColor")
        assert light and dark and st_config.get_option("theme.base") is None
        for name, base, color in (("scuro", "dark", dark), ("chiaro", "light", light)):
            tema.choose(name)
            assert tema.current() == name and tema.apply() and not tema.apply()
            assert (st_config.get_option("theme.base"), st_config.get_option("theme.backgroundColor")) == (base, color)
            assert st_config.get_option("theme.light.backgroundColor") is None and st_config.get_option("theme.dark.backgroundColor") is None
        tema.choose("auto")
        assert tema.apply() and st_config.get_option("theme.dark.backgroundColor") == dark
        deepseek.set_setting("tema", "viola")
        assert tema.current() == "auto"
    finally:
        for k, v in before.items():
            st_config.set_option(k, v)
