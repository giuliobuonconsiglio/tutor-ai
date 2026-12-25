"""Tutor AI per le ripetizioni orali delle sbobine.  Avvio:  streamlit run app.py"""
from __future__ import annotations

import hashlib
import json
import random
import re
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st


@st.cache_resource
def loaded_code() -> dict:
    return {}


def refresh_code():
    """Dopo un aggiornamento Streamlit rilegge app.py ma può tenere in memoria i vecchi moduli di tutor/: se i file sono
    cambiati li scarica, così vengono riletti senza riavviare l'app. Va chiamata prima di importarli."""
    now = {f.name: (f.stat().st_mtime_ns, f.stat().st_size) for f in (Path(__file__).parent / "tutor").glob("*.py")}
    if loaded_code().get("files") != now:
        for name in [m for m in sys.modules if m == "tutor" or m.startswith("tutor.")]:
            del sys.modules[name]
        st.cache_resource.clear()            # anche la connessione: riaprendola si aggiorna il database
        loaded_code()["files"] = now


refresh_code()
from tutor import config, db, deepseek, evaluate, fluency, planner, srs, text_extract, updates, usage, estimate, agenda, adapt, simulate, cardinfo, multi, oral, mistakes, asked, confronto, ritmo, sheets, release, concentrazione, voce, memoria, lettore, reader, pomodoro, checkpoint, sezioni, tema
from tutor.transcribe import transcribe, model_ready, download_model, model_name

st.set_page_config(page_title="Tutor AI", page_icon=":material/stethoscope:", layout="wide")
if tema.apply():
    st.rerun()
st.html(Path(__file__).parent / "tutor/style.css")
st.html(f"<style>:root {{ color-scheme: {tema.SCHEMES[tema.current()]}; }}</style>")      # finestre e menu a comparsa stanno fuori dalla pagina
WEEKDAYS = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]


@st.cache_resource
def get_con():
    return db.connect()


con = get_con()
RUBRIC = evaluate.load_rubric()
PROFILES = {k: v["nome"] for k, v in RUBRIC["profili"].items()}


def today() -> date:
    return date.today()


def fmt_date(d: str | None, empty="—") -> str:
    if not d:
        return empty
    dd = date.fromisoformat(d)
    delta = (dd - today()).days
    rel = {0: "oggi", 1: "domani", -1: "ieri"}.get(delta, f"tra {delta} g" if delta > 0 else f"{-delta} g fa")
    return f"{dd.strftime('%d/%m')} ({rel})"


def head(title: str, sub: str = ""):
    """Testata della pagina: copertina, icona della voce di menu, titolo."""
    icons = {n: i for group in MENU.values() for n, i in group.items()}
    with st.container(key="testata"):
        st.markdown(f":material/{icons[st.session_state['page']]}:")
        st.header(title)
        if sub:
            st.caption(sub)


def goto(page: str, **state):
    st.session_state.update(state)
    st.session_state["goto"] = page
    st.rerun()


def has_key() -> bool:
    return bool(config.DEEPSEEK_API_KEY)


# ======================================================================== risultati
def show_result(ev: dict, metrics: dict, annotated: str):
    es = ev.get("esito", {})
    crit = evaluate.profile(RUBRIC, ev.get("profilo", "clinico"))["criteri"]
    c1, c2, c3 = st.columns(3)
    c1.metric("Voto d'esame", evaluate.voto_str(es) if es else "—", es.get("giudizio", ""), delta_color="off", delta_arrow="off")
    c2.metric("Punteggio griglia", f"{ev['totale']:.0f}/100")
    c3.metric("Fluenza (Whisper)", f"{metrics['fluency_score']:.0f}/100")
    if ev.get("modello_usato"):
        st.caption(f"Valutato da: `{ev['modello_usato']}`")
    if es.get("errori_gravi"):
        st.error(f"{es['errori_gravi']} errore/i grave/i: all'orale reale il voto non potrebbe superare "
                 f"{RUBRIC['voto'].get('tetto_con_errore_grave', 24)}/30.")
    if ev.get("giudizio_del_commissario"):
        st.info(f"**Il commissario:** {ev['giudizio_del_commissario']}")

    names = {c["id"]: (c["nome"], c["peso"]) for c in crit}
    table = ["| Criterio | Peso | Voto | Motivazione |", "|:--|--:|--:|:--|"]        # non st.dataframe: taglierebbe le motivazioni
    for s in ev["punteggi"]:
        name, weight = names.get(s["criterio_id"], (s["criterio_id"], 0))
        why = " ".join(str(s["motivazione"]).split()).replace("|", "/")
        table.append(f"| {name} | {weight} | **{s['punteggio']}**/10 | {why} |")
    st.markdown("\n".join(table))

    a, b = st.columns(2, border=True)
    with a:
        if ev.get("domande_del_professore"):
            st.markdown("**Il professore ora ti chiederebbe**")
            st.markdown("\n".join(f"{i}. {q}" for i, q in enumerate(ev["domande_del_professore"], 1)))
        if ev.get("concetti_mancanti"):
            st.markdown("**Concetti mancanti**")
            st.markdown("\n".join(f"- {x}" for x in ev["concetti_mancanti"]))
        if ev.get("errori"):
            st.markdown("**Errori rispetto alla sbobina**")
            for e in ev["errori"]:
                icon = {"grave": ":red[●]", "moderata": ":orange[●]"}.get(e.get("gravita"), ":yellow[●]")
                st.markdown(f"{icon} Hai detto: _{e.get('detto', '')}_  \n→ Sbobina: {e.get('corretto_secondo_sbobina', '')}")
    with b:
        if ev.get("scaletta_seguita"):
            st.markdown(f"**Scaletta:** {ev['scaletta_seguita']}")
        if ev.get("punti_di_esitazione"):
            st.markdown("**Dove ti sei bloccato**")
            st.markdown("\n".join(f"- _{p.get('contesto', '')}_: {p.get('commento', '')}" for p in ev["punti_di_esitazione"]))
        if ev.get("consigli"):
            st.markdown("**Consigli**")
            st.markdown("\n".join(f"- {x}" for x in ev["consigli"]))
        if ev.get("da_ripassare"):
            st.markdown("**Da rileggere**")
            st.markdown("\n".join(f"- {x}" for x in ev["da_ripassare"]))

    with st.expander("Metriche di fluenza"):
        m = metrics
        cols = st.columns(4)
        cols[0].metric("Velocità", f"{m['speech_rate_wpm']:.0f} parole/min")
        cols[1].metric("Tempo in pausa", f"{m['pause_ratio'] * 100:.0f}%")
        cols[2].metric("Pause > 3 s", m["n_pauses_long"])
        cols[3].metric("Pausa più lunga", f"{m['longest_pause_s']:.1f} s")
        cols = st.columns(4)
        cols[0].metric("Riempitivi (ehm…)", m["hard_fillers"])
        cols[1].metric("Intercalari (cioè…)", m["soft_fillers"])
        cols[2].metric("Ripetizioni", m["repetitions"])
        cols[3].metric("Durata", f"{m['duration_s'] / 60:.1f} min")
        if m["pauses"]:
            dfp = pd.DataFrame(m["pauses"])
            dfp["minuto"] = (dfp["start"] / 60).round(2)
            st.caption("Pause nel tempo (secondi)")
            st.bar_chart(dfp, x="minuto", y="duration", height=200)
            st.dataframe(dfp.sort_values("duration", ascending=False).head(8)[["minuto", "duration", "before", "after"]]
                         .rename(columns={"duration": "secondi", "before": "dopo", "after": "prima di"}), hide_index=True)
    with st.expander("Trascrizione con pause"):
        st.write(annotated)


def audio_answer(key: str, label: str):
    """Microfono o file: ritorna l'audio scelto (o None)."""
    t1, t2 = st.tabs([":material/mic: Registra", ":material/upload_file: Carica audio"])
    with t1:
        rec = st.audio_input(label, key=f"rec{key}")
    with t2:
        up = st.file_uploader("File audio", type=["wav", "mp3", "m4a", "ogg", "webm", "flac"], key=f"up{key}")
    return rec or up


def save_audio(audio, prefix: str) -> str:
    ext = audio.name.rsplit(".", 1)[-1] if "." in getattr(audio, "name", "") else "wav"
    path = config.AUDIO_DIR / f"{prefix}_{datetime.now():%Y%m%d_%H%M%S}.{ext}"
    path.write_bytes(audio.getvalue())
    return str(path)


def show_answer(question: str, heard: str, a: dict):
    """Una domanda con la risposta data e la sua valutazione."""
    icon = ":green[●]" if a["punteggio"] >= 8 else ":yellow[●]" if a["punteggio"] >= 6 else ":red[●]"
    st.markdown(f"**{question}**  \n{icon} **{a['punteggio']}/10** · {a['commento']}")
    if heard:
        st.caption(f"Hai detto: {heard}")
    if a["mancava"]:
        st.markdown("Mancava: " + "; ".join(a["mancava"]))
    for e in a["errori"]:
        st.markdown(f"{ {'grave': ':red[●]', 'moderata': ':orange[●]'}.get(e['gravita'], ':yellow[●]')} Hai detto: _{e.get('detto', '')}_  \n"
                    f"→ Corretto: {e.get('corretto_secondo_sbobina', '')}")
    if a["risposta_modello"]:
        st.markdown(f":material/lightbulb: **Come rispondere:** {a['risposta_modello']}")


def professor_questions(ex: dict, ch: dict, ev: dict, sid: int):
    """Le domande del professore dopo una ripetizione: rispondi a voce, la valutazione resta nella sessione."""
    qs = ev.get("domande_del_professore") or []
    if not qs:
        return
    done = ev.setdefault("risposte_domande", {})
    st.subheader("Rispondi alle domande del professore")
    st.caption(f"Facoltativo ({len(done)} su {len(qs)} fatte): rispondi a voce come all'orale e ricevi subito la correzione. "
               "Non cambia il voto né il prossimo ripasso.")
    for i, q in enumerate(qs):
        a = done.get(str(i))
        with st.expander(f"{':material/check_circle:' if a else ':material/mic:'} {i + 1}. {q}", expanded=st.session_state.get("q_open") == (sid, i)):
            if a:
                show_answer(q, a["ann"], a)
            key = f"q{sid}_{i}_{a['volta'] if a else 0}"
            if res := voice_check(key, q, ch, ex["name"]):
                done[str(i)] = dict(res, volta=(a["volta"] if a else 0) + 1)
                db.update_session_evaluation(con, sid, ev)
                st.session_state["q_open"] = (sid, i)          # dopo la valutazione la correzione resta aperta
                st.rerun()


def rating_buttons(ex: dict, ch: dict, suggested: int | None, session_id: int | None, score: float | None,
                   key: str):
    """I quattro tasti di Anki con l'intervallo che ne risulterebbe."""
    opts, exam_d = srs.for_priority(ex["options"], ch["priority"]), ex["exam_date_d"]
    load = db.due_load(con, ex["id"])
    prev = srs.preview(ch["card_json"], today(), opts, exam_d, load)
    if suggested:
        st.caption(f"Tasto suggerito in base al voto: **{srs.RATINGS[suggested]}**. Puoi sceglierne un altro.")
    cols = st.container(key=f"voti_{key}").columns(4)
    for col, (r, label) in zip(cols, srs.RATINGS.items()):
        if col.button(f"{label}\n\n{srs.fmt_interval(prev[r])}", key=f"{key}_{r}", width="stretch",
                      type="primary" if r == suggested else "secondary"):
            do_rate(ex, ch, r, session_id, score)


def do_rate(ex, ch, r, session_id, score):
    card, due = srs.review(ch["card_json"], r, today(), srs.for_priority(ex["options"], ch["priority"]), ex["exam_date_d"],
                           db.due_load(con, ex["id"]))
    db.apply_rating(con, session_id, ch["id"], r, card, due, score)
    st.session_state.pop("pending", None)
    st.session_state["last_done"] = f"«{ch['title']}» → {srs.RATINGS[r]}: prossimo ripasso {due.strftime('%d/%m/%Y')}"
    nxt = next_in_queue(ex)
    goto("Ripeti", chapter_id=nxt["id"]) if nxt else goto("Oggi")


def next_in_queue(ex):
    q = db.queue(con, ex["id"], ex["options"])
    items = q["ripassi"] + q["nuovi"]
    return items[0] if items else None


# ================================================================ calendario (UI)
LEVEL_LABEL = {"riposo": "Riposo", "ridotto": "Ridotto", "normale": "Normale"}
LEVEL_ICON = {"riposo": ":material/bed:", "ridotto": "◐", "normale": ""}
CYCLE = {"normale": "ridotto", "ridotto": "riposo", "riposo": "normale"}
MONTHS = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre",
          "ottobre", "novembre", "dicembre"]


def weekday_sliders(levels: dict[int, str], nuovi: float, max_rip: int, fattore: float, key: str,
                    persist: bool = False, minutes: float | None = None) -> dict[str, str]:
    """Un cursore per ogni giorno della settimana (Riposo · Ridotto · Normale), come gli Easy Days di Anki:
    regola il carico di ripetizioni (argomenti nuovi e ripassi) di quel giorno."""
    out = {}
    for i in range(7):
        c1, c2, c3 = st.columns([1.2, 4, 1.3], vertical_alignment="center")
        c1.markdown(f"**{WEEKDAYS[i]}**")
        if persist:   # il valore vive in session_state e sopravvive al cambio di pagina
            st.session_state.setdefault(f"{key}{i}", levels.get(i, "normale"))
            kw = {}
        else:
            kw = {"value": levels.get(i, "normale")}
        lv = c2.select_slider(WEEKDAYS[i], list(agenda.LEVELS[::-1]), format_func=LEVEL_LABEL.get, key=f"{key}{i}",
                              label_visibility="collapsed", **kw)
        f = 0 if lv == "riposo" else fattore if lv == "ridotto" else 1
        c3.caption(f"≈ {fmt_hours(minutes * f)} · fino a {max(1, round(max_rip * f))} ripassi" if f and minutes else
                   f"≈ {nuovi * f:g} nuovi · fino a {max(1, round(max_rip * f))} ripassi" if f else "nessuna ripetizione")
        out[str(i)] = lv
    return out


def calendar_picker(start: date, end: date | None, base, overrides: dict[str, str], key: str,
                    holidays: dict[str, str] | None = None) -> str | None:
    """Calendario mensile cliccabile. Ogni clic su un giorno lo fa passare Normale → Ridotto → Riposo → Normale.
    `base(d)` = livello senza eccezioni; `overrides` = eccezioni per data. Ritorna la data ISO cliccata (o None)."""
    import calendar as _cal
    end = end or start + timedelta(days=60)
    holidays = holidays or {}
    months, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        months.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    sel = st.segmented_control("Mese", months, format_func=lambda ym: f"{MONTHS[int(ym[5:]) - 1]} {ym[:4]}",
                               default=months[0], key=f"{key}_m", label_visibility="collapsed") or months[0]
    if sel not in months:
        sel = months[0]
    sel = (int(sel[:4]), int(sel[5:]))
    st.caption("Clicca un giorno per cambiarlo: normale → ◐ ridotto → :material/bed: riposo → normale. "
               ":material/celebration: festività · :material/school: esame · i giorni contornati sono eccezioni rispetto al giorno della settimana.")
    head = st.columns(7)
    for i, n in enumerate(WEEKDAYS):
        head[i].markdown(f"<div style='text-align:center'><b>{n[:3]}</b></div>", unsafe_allow_html=True)
    clicked = None
    for week in _cal.Calendar().monthdatescalendar(*sel):
        cols = st.columns(7)
        for i, d in enumerate(week):
            if d.month != sel[1] or d < start or d > end:
                cols[i].markdown("&nbsp;", unsafe_allow_html=True)
                continue
            iso = d.isoformat()
            if end and d == end:
                cols[i].button(f":material/school: {d.day}", key=f"{key}_{iso}", disabled=True, width="stretch",
                               help="Giorno dell'esame")
                continue
            lv = overrides.get(iso) or base(d)
            label = f"{LEVEL_ICON[lv]} {d.day}{' :material/celebration:' if iso in holidays else ''}".strip()
            if cols[i].button(label, key=f"{key}_{iso}", width="stretch",
                              type="primary" if lv == "riposo" else "secondary",
                              help=f"{LEVEL_LABEL[lv]}{' · ' + holidays[iso] if iso in holidays else ''}"
                                   f"{' · eccezione' if iso in overrides else ''}"):
                clicked = iso
    return clicked


def cycle_override(overrides: dict[str, str], iso: str, base_level: str) -> dict[str, str]:
    cur = overrides.get(iso, base_level)
    nxt = CYCLE[cur]
    out = dict(overrides)
    if nxt == base_level:
        out.pop(iso, None)
    else:
        out[iso] = nxt
    return out


PLAN_HINT_EXAMPLE = ("es. Inizia dalla psicopatologia generale. Metti schizofrenia e disturbi dell'umore ad alta priorità: "
                     "il prof li chiede sempre. Lascia la NPI per ultima. Il mercoledì ho tirocinio, solo argomenti brevi.")
PLAN_HINT_HELP = ("Vengono aggiunte al prompt ogni volta che DeepSeek crea o rigenera il piano. Calendario, data d'esame "
                  "e giorni di riposo restano comunque rispettati.")


def plan_hints_editor(ex):
    with st.expander(":material/edit_note: Indicazioni personali per DeepSeek", expanded=not ex["options"].get("indicazioni_piano")):
        txt = st.text_area("Cosa deve tenere presente DeepSeek quando crea il piano", ex["options"].get("indicazioni_piano", ""),
                           height=120, placeholder=PLAN_HINT_EXAMPLE, help=PLAN_HINT_HELP, key="plan_hints")
        seq = st.checkbox(":material/menu_book: Studia i capitoli nella stessa sequenza delle sbobine", ex["options"].get("ordine_sbobine", True),
                          key="plan_seq", help="Vale da quando salvi e rigeneri il piano.")
        c1, c2 = st.columns(2)
        save = c1.button("Salva indicazioni")
        regen = c2.button("Salva e rigenera il piano da oggi", type="primary", disabled=not has_key(),
                          help="Ripianifica con DeepSeek gli argomenti non ancora studiati")
        if save or regen:
            db.update_exam(con, ex["id"], options=dict(ex["options"], indicazioni_piano=txt.strip(), ordine_sbobine=seq))
            if regen:
                with st.spinner("DeepSeek ripianifica con le tue indicazioni…"):
                    build_plan(ex["id"], True)
            st.session_state["last_done"] = "Indicazioni salvate" + (" e piano rigenerato." if regen else ".")
            st.rerun()
        if not has_key():
            st.caption("Serve la chiave DeepSeek: senza, il piano automatico non usa le indicazioni.")


@st.cache_data(show_spinner=False)
def quick_count(name: str, data: bytes) -> int:
    """Numero di argomenti stimato dai titoli (senza DeepSeek), per l'anteprima del ritmo."""
    try:
        return len(planner.split(text_extract.extract(name, data), use_ai=False))
    except Exception:
        return 0


def pace_feedback(n: int, exam_date: date, opts: dict, estimated: bool = False, pages: float | None = None,
                  topics: list[dict] | None = None):
    """Dice se il ritmo scelto basta per arrivare preparati all'esame."""
    nuovi = opts.get("nuovi_al_giorno", 2)
    fin = planner.finish_date(n, today(), exam_date, opts)
    dl = planner.intro_deadline(today(), exam_date)
    sug = planner.suggest_new_per_day(n, today(), exam_date, opts)
    if opts.get("limita_per_tempo") and topics:
        return time_feedback(topics, exam_date, opts, pages)
    head = f"{'Argomenti stimati dai titoli' if estimated else 'Capitoli'}: **{n}**"
    if pages:
        head += f" · **{pages:.0f} pagine**, in media {pages / n * nuovi:.0f} pagine nuove al giorno"
    head += ". "
    if fin and fin <= dl:
        rest = len(agenda.study_days(fin + timedelta(days=1), exam_date - timedelta(days=1), opts))
        st.success(head + f"Con {nuovi} al giorno finisci le prime ripetizioni il **{fin.strftime('%d/%m')}** e "
                   f"restano {rest} giorni di studio solo per i ripassi.")
    elif fin:
        st.warning(head + f"Con {nuovi} al giorno finiresti le prime ripetizioni il {fin.strftime('%d/%m')}, troppo "
                   f"a ridosso dell'esame (consigliato entro il {dl.strftime('%d/%m')}). Servono almeno **{sug} al giorno**.")
    else:
        st.error(head + f"Con {nuovi} al giorno non finisci prima dell'esame: servono almeno **{sug} al giorno** "
                 "(o meno giorni di riposo).")


def fmt_hours(minutes: float) -> str:
    return f"{planner.fmt_num(minutes / 60)} {'ora' if round(minutes / 60, 1) == 1 else 'ore'}"


def pages_a_day(pages: float | None, end: date, opts: dict) -> str:
    n = len(agenda.study_days(today(), end, opts))
    return f" · **{pages:.0f} pagine**, in media {planner.fmt_num(pages / n)} nuove al giorno" if pages and n else ""


def time_feedback(topics: list[dict], exam_date: date, opts: dict, pages: float | None = None):
    """Come pace_feedback, con il carico equilibrato: conta il tempo, non solo il numero di capitoli."""
    if long := sorted(ritmo.too_long(topics, opts), key=lambda t: -t["minuti"]):
        names = ", ".join(f"«{t['titolo'].split(' · ', 1)[-1]}» ({fmt_hours(t['minuti'])})" for t in long[:3])
        st.warning(f"**{len(long)} {'capitolo richiede' if len(long) == 1 else 'capitoli richiedono'} più di una giornata:** {names}"
                   + (" e altri" if len(long) > 3 else "") + ". Ogni capitolo ha un solo giorno di inizio, quindi lì le ore non si possono "
                   "pareggiare: servono più ore al giorno, oppure capitoli più corti.")
    r = ritmo.spread(topics, today(), exam_date, opts)
    hours = fmt_hours(opts["minuti_al_giorno"])
    size = pages_a_day(pages, r["fine"], opts) if not r["fuori"] else f" · **{pages:.0f} pagine**" if pages else ""
    text = f"Capitoli: **{len(topics)}**{size}. "
    if r["in_tempo"]:
        rest = len(agenda.study_days(r["fine"] + timedelta(days=1), exam_date - timedelta(days=1), opts))
        st.success(text + f"Con {hours} in un giorno normale finisci gli argomenti nuovi il **{r['fine'].strftime('%d/%m')}** e "
                   f"restano {rest} giorni di studio solo per i ripassi.")
        return
    need = ritmo.minutes_needed(topics, today(), exam_date, opts)
    capped = opts.get("tetto_argomenti", True)
    if capped and ritmo.spread(topics, today(), exam_date, dict(opts, tetto_argomenti=False))["in_tempo"]:
        tip = "Le ore bastano: **togli il massimo di argomenti nuovi al giorno**, o alzalo."
    elif need:
        enough = not capped or ritmo.spread(topics, today(), exam_date, dict(opts, minuti_al_giorno=need))["in_tempo"]
        tip = f"Servono circa **{fmt_hours(need)}**" + ("." if enough else ", senza un massimo di argomenti nuovi al giorno.")
    else:
        tip = "Non bastano neanche 14 ore: togli dei giorni di riposo o riduci il programma."
    if not r["ci_sta"] and not r["fuori"]:
        st.error(text + f"Con {hours} in un giorno normale non ci sta tutto: gli argomenti nuovi richiedono circa {fmt_hours(r['servono'])} e "
                 f"fino all'esame ne restano {fmt_hours(r['posto'])}, tolti i ripassi. " + tip)
    elif r["fuori"]:
        st.error(text + f"Con {hours} in un giorno normale non ci sta tutto: {r['fuori']} capitoli si ammassano nell'ultimo giorno. " + tip)
    else:
        st.warning(text + f"Con {hours} in un giorno normale finiresti gli argomenti nuovi il {r['fine'].strftime('%d/%m')}, troppo a "
                   f"ridosso dell'esame (consigliato entro il {planner.last_new_day(today(), exam_date).strftime('%d/%m')}). " + tip)


HOURS_HELP = "Studio e ripassi insieme. I giorni ridotti ne hanno una parte, quelli di riposo nessuna."
EVEN = "Carico equilibrato"
EVEN_HELP = ("Il piano guarda quanto sono lunghi i capitoli e non solo quanti sono, così le ore si somigliano da un giorno all'altro. "
             "Circa metà del tempo va agli argomenti nuovi, il resto ai ripassi. Spento, il piano conta solo quanti argomenti fai al giorno.")


def new_topics_input(col, even: bool, now: dict, key: str) -> dict:
    """Argomenti nuovi al giorno: con il carico equilibrato sono un massimo facoltativo, altrimenti è il ritmo del piano."""
    if even:
        cap = col.number_input("Massimo di argomenti nuovi al giorno (facoltativo)", 1, 50, int(now["nuovi_al_giorno"]) if now["tetto_argomenti"] and
                               now["limita_per_tempo"] else None, key=f"{key}_max", placeholder="nessun limite",
                               help="Lascia vuoto per far decidere alle ore: i capitoli sono troppo diversi per lunghezza per contarli.")
        return {"nuovi_al_giorno": int(cap or now["nuovi_al_giorno"]), "tetto_argomenti": bool(cap)}
    n = col.number_input("Argomenti nuovi al giorno", 1, 50, int(now["nuovi_al_giorno"]), key=f"{key}_n",
                         help="Conta i capitoli e non la loro lunghezza: le ore possono cambiare molto da un giorno all'altro.")
    return {"nuovi_al_giorno": int(n), "tetto_argomenti": bool(now["tetto_argomenti"])}


# ======================================================================== pagine
NW_KEYS = ["nw_name", "nw_date", "nw_profile", "nw_nuovi", "nw_maxrev", "nw_ore", "nw_eq", "nw_tetto", "nw_f", "nw_hol", "nw_pasted", "nw_use_ai",
           "nw_guide", "nw_ref", "nw_ix_hints", "nw_seq"] + [f"nw{i}" for i in range(7)]
NW_STATE = ["nw_overrides", "nw_files", "nw_up", "nw_index", "nw_index_sig", "nw_index_mode", "nw_index_err", "nw_ix_v", "nw_pages", "nw_ref_sig", "nw_segs", "nw_notes"]


def page_label(c: dict) -> str:
    """'6,5 pagine (p. 12–18) · ' per un argomento salvato, '' se le pagine non sono note."""
    if not c.get("pages"):
        return ""
    return planner.fmt_pages({"pagine": c["pages"], "pag_da": c.get("page_from"), "pag_a": c.get("page_to")}) + " · "


def chapter_title(c: dict) -> str:
    t, s = c.get("titolo") or "Capitolo", (c.get("sezione") or "").strip()
    return f"{s} · {t}" if s and not t.lower().startswith(s.lower()) else t


INDEX_COLS = {"Includi": "incl", "Sezione": "sezione", "Capitolo": "titolo", "Unisci al precedente": "merge"}


def _apply_index_edits():
    ss = st.session_state
    ed = ss.get(f"nw_ix_{ss.get('nw_ix_v', 0)}") or {}
    rows = [dict(r) for r in ss.get("nw_index", [])]
    for i, ch in (ed.get("edited_rows") or {}).items():
        for col, val in ch.items():
            if col in INDEX_COLS:
                rows[int(i)][INDEX_COLS[col]] = val
    out = []
    for r in rows:
        if r.pop("merge", False) and out:
            out[-1]["testo"] += "\n\n" + r["testo"]
            out[-1]["parole"] = planner.words(out[-1]["testo"])
        else:
            out.append(r)
    ss["nw_index"] = out
    ss["nw_ix_v"] = ss.get("nw_ix_v", 0) + 1


def index_editor():
    ss = st.session_state
    index = planner.assign_pages(ss["nw_index"], ss.get("nw_pages", {}))
    by_sec = {}
    for c in index:
        if c.get("incl", True):
            k = c.get("sezione") or c["file"]
            by_sec[k] = by_sec.get(k, 0) + 1
    n = sum(by_sec.values())
    tot_p = sum(c.get("pagine") or 0 for c in index if c.get("incl", True))
    st.success(f"Indice creato {ss.get('nw_index_mode', '')}: **{n} capitoli**"
               + (f", **{tot_p:.0f} pagine**" if tot_p else "") + " · "
               + " · ".join(f"{k}: {v}" for k, v in by_sec.items()))
    df = pd.DataFrame([{"Includi": c.get("incl", True), "Sezione": c.get("sezione", ""), "Capitolo": c["titolo"],
                        "Pagine": c.get("pagine"),
                        "Da pag.": c.get("pag_da"), "A pag.": c.get("pag_a"),
                        "Parole": c["parole"], "Minuti": planner.est_minutes(c["testo"]),
                        "Sezioni unite": c.get("segmenti", 1),
                        "Inizia con": " ".join(c["testo"].split()[:14]) + "…", "File": c["file"],
                        "Unisci al precedente": False} for c in index])
    st.data_editor(df, hide_index=True, width="stretch", num_rows="fixed", key=f"nw_ix_{ss.get('nw_ix_v', 0)}",
                   on_change=_apply_index_edits, disabled=["Pagine", "Da pag.", "A pag.", "Parole", "Minuti", "Sezioni unite", "Inizia con", "File"],
                   column_config={"Includi": st.column_config.CheckboxColumn(width="small"),
                                  "Unisci al precedente": st.column_config.CheckboxColumn(
                                      help="Unisce questo capitolo a quello sopra"),
                                  "Pagine": st.column_config.NumberColumn(format="%.1f",
                                                                          help="Pagine del file originale (PDF); per .docx/.txt sono stimate"),
                                  "Minuti": st.column_config.NumberColumn(help="Prima lettura + prima ripetizione")})
    st.caption("Ogni capitolo è un argomento d'esame completo (definizione, clinica, diagnosi, terapia). Puoi rinominare "
               "capitoli e sezioni, escludere quelli che non porti all'esame e unire un capitolo al precedente. "
               "Le modifiche restano anche se cambi sezione.")
    hints = (ss.get("nw_ix_hints") or "").strip()
    if st.button(":material/replay: Rifai l'indice con le mie indicazioni", disabled=not has_key(), type="primary" if hints else "secondary",
                 help="DeepSeek rifà la divisione in capitoli seguendo le tue correzioni (riquadro «:material/edit_note: Correzioni e "
                      "preferenze per l'indice» qui sopra). Non rilegge le sbobine: pochi secondi, pochi centesimi."):
        if not hints:
            st.warning("Scrivi prima le tue correzioni nel riquadro «:material/edit_note: Correzioni e preferenze per l'indice» qui sopra.")
        else:
            with st.spinner("DeepSeek rifà l'indice seguendo le tue indicazioni…"):
                try:
                    ss["nw_index"] = [dict(c, incl=c.get("incl", True)) for c in planner.group_index(
                        ss.get("nw_segs") or ss["nw_index"], reference=ss.get("nw_ref", ""), hints=hints,
                        previous=ss["nw_index"])]
                    ss.pop("nw_index_err", None)
                except planner.IndexError_ as err:
                    ss["nw_index_err"] = f"non sono riuscito a rifare l'indice ({err})."
            ss["nw_ix_v"] = ss.get("nw_ix_v", 0) + 1
            st.rerun()
    with st.expander(":material/visibility: Leggi un capitolo"):
        i = st.selectbox("Capitolo", range(len(index)), format_func=lambda k: chapter_title(index[k]), key="nw_ix_view")
        st.write(index[i]["testo"][:6000] + ("…" if len(index[i]["testo"]) > 6000 else ""))


REF_HELP = ("Se hai un indice giusto del corso (il sommario di un libro di riassunti, il programma d'esame…), "
            "DeepSeek usa quelle voci come capitoli: è il modo più sicuro per non spezzare una malattia in tanti "
            "capitoli. L'ordine può essere diverso da quello delle sbobine.")


INDEX_HINT_EXAMPLE = ("Es.: «Personalità» e «Disturbi di personalità» devono essere due capitoli separati.\n"
                      "Hai unito la paralisi cerebrale all'esame neurologico: sono argomenti diversi.\n"
                      "Psicologia: fai capitoli più piccoli, uno per lezione.\n"
                      "Escludi il riepilogo «Argomenti test».\n"
                      "Usa titoli brevi come nel programma.")


def hints_input():
    """Correzioni e preferenze dello studente per DeepSeek, usate quando crea o rifà l'indice."""
    ss = st.session_state
    with st.expander(":material/edit_note: Correzioni e preferenze per l'indice", expanded=bool(ss.get("nw_ix_hints"))):
        st.caption("Scrivi a DeepSeek cosa ha sbagliato o come vuoi i capitoli (unire, dividere, escludere, titoli…). "
                   "Le indicazioni valgono quando analizzi le sbobine e quando premi «:material/replay: Rifai l'indice con le mie "
                   "indicazioni», che rifà solo la divisione in capitoli in pochi secondi, senza rileggere le sbobine.")
        st.text_area("Indicazioni per DeepSeek", key="nw_ix_hints", height=130, placeholder=INDEX_HINT_EXAMPLE)


def reference_input():
    """Indice di riferimento facoltativo: incollato o preso dal sommario di un PDF di riassunti."""
    ss = st.session_state
    with st.expander(":material/menu_book: Indice di riferimento (facoltativo, consigliato)", expanded=bool(ss.get("nw_ref"))):
        st.caption(REF_HELP)
        ups = st.file_uploader("Carica il PDF (o il testo) con l'indice, es. i riassunti: prendo il sommario dalle prime pagine",
                               type=text_extract.file_types(), accept_multiple_files=True, key="nw_ref_up")
        if ups:
            sig = hashlib.sha1(b"".join(u.name.encode() + hashlib.sha1(u.getvalue()).digest() for u in ups)).hexdigest()
            if ss.get("nw_ref_sig") != sig:
                parts = []
                for u in ups:
                    try:
                        text = text_extract.extract(u.name, u.getvalue(), max_pages=4) if u.name.lower().endswith(".pdf") \
                            else text_extract.extract(u.name, u.getvalue())
                    except Exception as e:  # file illeggibile: lo dico e vado avanti
                        st.warning(f"Non riesco a leggere «{u.name}»: {e}")
                        continue
                    parts.append(planner.reference_from_text(text[:20000]))
                ss["nw_ref"] = "\n".join(p for p in parts if p)
                ss["nw_ref_sig"] = sig
        st.text_area("Voci dell'indice, una per riga (puoi correggerle)", key="nw_ref", height=180,
                     placeholder="Depressione\nDisturbi bipolari\nDisturbi d'ansia\n…")
        voci = planner.parse_reference(ss.get("nw_ref", ""))
        if voci:
            st.caption(f"DeepSeek userà {len(voci)} voci come capitoli. Le parti delle sbobine che non c'entrano "
                       "(es. un'altra materia) diventano capitoli a parte.")


def keep_new_exam_form():
    """Streamlit cancella lo stato dei widget di una pagina quando ne visiti un'altra: lo ri-assegniamo a ogni
    esecuzione così il modulo «Nuovo esame» resta compilato finché non crei l'esame o lo svuoti."""
    for k in NW_KEYS:
        if k in st.session_state:
            st.session_state[k] = st.session_state[k]


def reset_new_exam_form():
    for k in NW_KEYS + NW_STATE:
        st.session_state.pop(k, None)


@st.cache_data(show_spinner=False)
def scans_in(name: str, data: bytes) -> bool:
    try:
        return text_extract.has_scans(name, data)
    except Exception:                       # file illeggibile: lo dirà l'analisi
        return False


def reader_box(files: list[tuple[str, bytes]]):
    """Componente facoltativo per scansioni, tabelle e PowerPoint: installazione e stato."""
    ss = st.session_state
    if msg := ss.pop("reader_msg", None):
        st.success(msg)
    if lettore.ready():
        with st.expander(":material/document_scanner: Scansioni, tabelle e PowerPoint: attivo"):
            st.caption("Le pagine scansionate e le tabelle dei PDF vengono lette sul tuo computer, senza mandare i file a nessuno. "
                       "La prima lettura di un file richiede qualche minuto in più.")
            if st.button("Rimuovi il componente", icon=":material/delete:", key="reader_rm",
                         help="Libera spazio. Esami e capitoli già creati non cambiano."):
                lettore.remove()
                st.rerun()
        return
    scans = [n for n, b in files if scans_in(n, b)]
    if scans:
        st.warning("Contiene pagine scansionate, che senza il componente qui sotto non vengono lette: " + ", ".join(scans)
                   if lettore.supported() else "Contiene pagine scansionate, che l'app non può leggere: " + ", ".join(scans))
    if not lettore.supported():
        return
    with st.expander(":material/document_scanner: Leggi anche scansioni, tabelle e PowerPoint (facoltativo)", expanded=bool(scans)):
        st.caption("Un componente in più, Docling, riconosce il testo delle pagine scansionate, ricostruisce le tabelle dei PDF e apre i "
                   "PowerPoint. Lavora sul tuo computer. Scarica circa 0,7 GB una volta sola e ne occupa meno di 2. Vale per le "
                   "sbobine che carichi da adesso: gli esami già creati non cambiano.")
        if st.button("Installa", type="primary", icon=":material/download:", key="reader_go"):
            bar = st.progress(0.0, "Comincio… Resta su questa pagina finché non ha finito.")
            try:
                lettore.install(bar.progress)
            except (lettore.ReaderError, OSError) as e:
                st.error(f"Installazione non riuscita: {e}. Controlla la connessione e riprova.")
            else:
                ss["reader_msg"] = "Componente installato: adesso leggo anche scansioni, tabelle e PowerPoint."
                st.rerun()


def page_new_exam():
    head("Nuovo esame")
    st.caption("Carica le sbobine una volta: l'app le divide in argomenti e DeepSeek costruisce il piano "
               "fino alla data dell'esame. Poi ogni giorno trovi in «Oggi» cosa ripetere. "
               "Quello che inserisci resta qui anche se passi a un'altra sezione.")
    ss = st.session_state
    for k, v in {"nw_name": "", "nw_date": today() + timedelta(days=45), "nw_profile": list(PROFILES)[-1],
                 "nw_nuovi": int(db.DEFAULT_OPTIONS["nuovi_al_giorno"]),
                 "nw_maxrev": int(db.DEFAULT_OPTIONS["max_ripassi_al_giorno"]),
                 "nw_ore": db.DEFAULT_OPTIONS["minuti_al_giorno"] / 60, "nw_eq": True, "nw_tetto": None,
                 "nw_f": float(db.DEFAULT_OPTIONS.get("fattore_ridotto", 0.5)), "nw_hol": True, "nw_pasted": "",
                 "nw_use_ai": has_key(), "nw_guide": "", "nw_ref": "", "nw_ix_hints": "", "nw_seq": True}.items():
        ss.setdefault(k, v)
    if ss["nw_date"] < today() + timedelta(days=2):
        ss["nw_date"] = today() + timedelta(days=2)
    name = st.text_input("Esame", placeholder="es. Patologia sistematica II", key="nw_name")
    c1, c2 = st.columns(2)
    exam_date = c1.date_input("Data dell'esame", min_value=today() + timedelta(days=2), format="DD/MM/YYYY", key="nw_date")
    profile = c2.radio("Tipo di materia (griglia di valutazione)", list(PROFILES), format_func=PROFILES.get, key="nw_profile",
                       help="\n\n".join(f"**{v['nome']}**: {v['esempi']}" for v in RUBRIC["profili"].values()))
    st.subheader("Ritmo di studio")
    c1, c2 = st.columns(2, vertical_alignment="bottom")
    ore = c1.number_input("Ore di studio in un giorno normale", 0.5, 15.0, step=0.5, format="%g", key="nw_ore", help=HOURS_HELP)
    even = c2.toggle(EVEN, key="nw_eq", help=EVEN_HELP)
    st.caption("Il piano rispetta le ore che hai scelto: sotto, dopo l'indice, vedi se bastano." if even else
               f"Spento: le ore servono solo per le stime e il piano conta i capitoli. Con «{EVEN}» il piano le rispetta.")
    c1, c2 = st.columns(2)
    if even:
        cap = c1.number_input("Massimo di argomenti nuovi al giorno (facoltativo)", 1, 50, key="nw_tetto", placeholder="nessun limite",
                              help="Lascia vuoto per far decidere alle ore: i capitoli sono troppo diversi per lunghezza per contarli.")
        nuovi = cap or int(ss["nw_nuovi"])
    else:
        nuovi = c1.number_input("Argomenti nuovi al giorno", 1, 30, key="nw_nuovi",
                                help="Conta i capitoli e non la loro lunghezza: le ore possono cambiare molto da un giorno all'altro.")
    tetto = bool(even and cap)
    maxrev = c2.number_input("Ripassi massimi al giorno", 1, 200, key="nw_maxrev")
    st.subheader("Carico di ripetizioni per giorno della settimana")
    st.caption("Come gli *Easy Days* di Anki: sposta il cursore per decidere quanto carico di ripetizioni "
               "(nuovi e ripassi) vuoi in ogni giorno.")
    levels = weekday_sliders({i: ("riposo" if i == 6 else "normale") for i in range(7)}, nuovi, maxrev, float(ss["nw_f"]),
                             key="nw", persist=True, minutes=ore * 60 if even else None)
    fattore = st.slider("Un giorno ridotto vale (frazione del carico normale)", 0.1, 0.9, step=0.05,
                        format="%.2f", key="nw_f")
    st.subheader("Giorni in cui sai già che non studierai")
    holidays_on = st.checkbox("Festività italiane come riposo", key="nw_hol")
    hol = agenda.italian_holidays(today(), exam_date) if holidays_on else {}
    ov = st.session_state.setdefault("nw_overrides", {})
    wl = {int(k): v for k, v in levels.items()}
    base = lambda d: "riposo" if d.isoformat() in hol else wl[d.weekday()]
    if iso := calendar_picker(today(), exam_date, base, ov, key="nwcal", holidays=hol):
        st.session_state["nw_overrides"] = cycle_override(ov, iso, base(date.fromisoformat(iso)))
        st.rerun()
    days = agenda.study_days(today(), exam_date - timedelta(days=1),
                             {"livelli_settimana": levels, "giorni_speciali": {**{d: "riposo" for d in hol}, **ov}})
    st.caption(f"Giorni di studio fino all'esame: **{len(days)}** su {(exam_date - today()).days}. "
               "Potrai cambiare tutto anche dopo in «Opzioni»: il piano si riadatta da solo.")
    cal_opts = {"livelli_settimana": levels, "fattore_ridotto": fattore, "nuovi_al_giorno": nuovi, "tetto_argomenti": tetto,
                "minuti_al_giorno": round(ore * 60), "limita_per_tempo": even, "giorni_speciali": {**{d: "riposo" for d in hol}, **ov}}
    kept = ss.setdefault("nw_files", {})   # i file caricati restano qui anche cambiando pagina
    up = st.file_uploader(f"Sbobine ({', '.join('.' + t for t in text_extract.file_types())}) — anche più file", type=text_extract.file_types(),
                          accept_multiple_files=True, key=f"nw_up_{ss.setdefault('nw_up', 0)}")
    for f in up or []:
        kept[f.name] = f.getvalue()
    if kept:
        c1, c2 = st.columns([4, 1], vertical_alignment="center")
        c1.caption("File pronti: " + ", ".join(kept))
        if c2.button("Rimuovi i file"):
            ss["nw_files"] = {}
            ss["nw_up"] += 1
            st.rerun()
    files = [SimpleNamespace(name=n, getvalue=(lambda b=b: b)) for n, b in kept.items()]
    reader_box([(f.name, f.getvalue()) for f in files])
    pasted = st.text_area("…oppure incolla il testo", height=120, key="nw_pasted")
    use_ai = st.checkbox("Usa DeepSeek per creare il piano di studio", key="nw_use_ai", disabled=not has_key(),
                         help="Senza chiave API: piano automatico in ordine.")
    use_ai = use_ai and has_key()
    st.checkbox(":material/menu_book: Studia i capitoli nella stessa sequenza delle sbobine", key="nw_seq",
                help="Consigliato. Se lo togli, DeepSeek può anticipare gli argomenti più importanti o i prerequisiti.")
    guide = st.text_area(":material/edit_note: Indicazioni personali per DeepSeek sul piano (facoltativo)", height=100, disabled=not use_ai,
                         placeholder=PLAN_HINT_EXAMPLE, help=PLAN_HINT_HELP, key="nw_guide")

    # ---- indice dei capitoli
    st.subheader("Indice dei capitoli")
    sources = [(f.name, f.getvalue()) for f in files] + ([("testo incollato.txt", pasted.encode())] if pasted.strip() else [])
    sig = hashlib.sha1(b"".join(n.encode() + hashlib.sha1(b).digest() for n, b in sources)).hexdigest() if sources else ""
    index = ss.get("nw_index")
    stale = bool(index) and ss.get("nw_index_sig") != sig
    st.caption("DeepSeek legge tutte le sbobine (anche molto lunghe, a blocchi) e le divide in capitoli d'esame, "
               "riconoscendo le sezioni (es. Psichiatria, NPI, Psicologia). Ogni capitolo diventa una carta da ripetere. "
               "Controlli e correggi l'indice prima di creare il piano.")
    reference_input()
    hints_input()
    c1, c2 = st.columns([2, 1])
    if c1.button(":material/toc: Analizza le sbobine con DeepSeek" if not index or stale else ":material/refresh: Rifai l'indice con DeepSeek",
                 type="primary" if (not index or stale) else "secondary", disabled=not (sources and has_key())):
        ss.pop("nw_index_err", None)
        chapters, notes = [], []
        bar = st.progress(0.0, "Leggo le sbobine…")
        try:
            for k, (fname, data) in enumerate(sources):
                text, pw, _ = text_extract.extract_with_pages(fname, data, notes=notes, progress=lambda i, n, k=k, fname=fname: bar.progress(
                    k / len(sources) * 0.9, f"Leggo scansioni e tabelle di «{fname}»: pagina {i} di {n}"))
                ss.setdefault("nw_pages", {})[fname] = pw
                chapters += planner.build_index(
                    fname, text, progress=lambda i, n, k=k, fname=fname: bar.progress(
                        min((k + i / n) / len(sources), 1.0) * 0.9, f"DeepSeek legge «{fname}»: blocco {i} di {n}"))
        except planner.IndexError_ as err:
            ss["nw_index_err"] = str(err)
        else:
            ss["nw_notes"] = notes
            bar.progress(0.95, f"DeepSeek riunisce {len(chapters)} sezioni nei capitoli d'esame…")
            ss["nw_segs"] = [dict(c) for c in chapters]
            try:
                chapters = planner.group_index(chapters, reference=ss.get("nw_ref", ""), hints=ss.get("nw_ix_hints", ""))
            except planner.IndexError_ as err:
                ss["nw_index_err"] = (f"ho letto le sbobine ma non sono riuscito a riunirle in capitoli d'esame ({err}). "
                                      "Ti mostro le sezioni trovate: puoi riprovare con «:material/replay: Rifai l'indice con le mie indicazioni».")
            ss.update(nw_index=[dict(c, incl=c.get("incl", True)) for c in chapters], nw_index_sig=sig,
                      nw_index_mode="DeepSeek")
        st.rerun()
    if c2.button("Dividi senza DeepSeek", disabled=not sources,
                 help="Per titoli e blocchi di ~2000 parole: meno preciso, da usare solo se DeepSeek non è disponibile."):
        chapters, notes = [], []
        bar = st.progress(0.0, "Leggo le sbobine…")
        for fname, data in sources:
            text, pw, _ = text_extract.extract_with_pages(fname, data, notes=notes, progress=lambda i, n, fname=fname: bar.progress(
                i / n, f"Leggo scansioni e tabelle di «{fname}»: pagina {i} di {n}"))
            ss.setdefault("nw_pages", {})[fname] = pw
            chapters += planner.local_index(fname, text)
        ss["nw_notes"] = notes
        ss.update(nw_index=[dict(c, incl=True) for c in chapters], nw_index_sig=sig, nw_index_mode="senza DeepSeek",
                  nw_segs=[dict(c) for c in chapters])
        ss.pop("nw_index_err", None)
        st.rerun()
    if not has_key():
        st.warning("Manca la chiave DeepSeek: l'indice automatico dei capitoli non è disponibile. "
                   "Aggiungi la chiave DeepSeek in «Guida iniziale», oppure usa «Dividi senza DeepSeek».")
    if err := ss.get("nw_index_err"):
        if ss.get("nw_index"):
            st.warning(f"Attenzione: {err}")
        else:
            st.error(f"Non ho creato l'indice: {err}  \nNessun esame è stato creato. Puoi riprovare oppure usare "
                     "«Dividi senza DeepSeek».")
    if stale:
        st.warning("Hai cambiato le sbobine dopo l'analisi: rifai l'indice prima di creare l'esame.")
    index = ss.get("nw_index") or []
    if index and not stale:
        for n in ss.get("nw_notes") or []:
            st.info(n)
        index_editor()
        index = planner.assign_pages(ss["nw_index"], ss.get("nw_pages", {}))
        chosen = [c for c in index if c.get("incl", True)]
        if chosen:
            pace_feedback(len(chosen), exam_date, cal_opts, pages=sum(c.get("pagine") or 0 for c in chosen) or None,
                          topics=[{"id": i, "minuti": planner.est_minutes(c["testo"]), "titolo": chapter_title(c)} for i, c in enumerate(chosen)])
    else:
        chosen = []

    c1, c2 = st.columns([3, 1])
    if c2.button(":material/ink_eraser: Svuota il modulo"):
        reset_new_exam_form()
        st.rerun()
    if not c1.button("Crea esame e piano di studio", type="primary", disabled=not (name and chosen and not stale),
                     help=None if chosen else "Prima crea l'indice dei capitoli"):
        return

    with st.status("Preparo l'esame…", expanded=True) as status:
        topics = [(chapter_title(c), c["testo"]) for c in chosen]
        special = {**{d: "riposo" for d in hol}, **{d: v for d, v in ov.items() if today().isoformat() <= d < exam_date.isoformat()}}
        opts = {**db.DEFAULT_OPTIONS, "nuovi_al_giorno": int(nuovi), "tetto_argomenti": tetto, "max_ripassi_al_giorno": int(maxrev), "livelli_settimana": levels,
                "minuti_al_giorno": round(ore * 60), "limita_per_tempo": bool(even),
                "fattore_ridotto": fattore, "giorni_speciali": dict(sorted(special.items())),
                "indicazioni_piano": guide.strip(), "indice_riferimento": ss.get("nw_ref", "").strip(),
                "indicazioni_indice": ss.get("nw_ix_hints", "").strip(), "ordine_sbobine": bool(ss.get("nw_seq", True))}
        eid = db.add_exam(con, name, exam_date, profile, opts)
        for i, c in enumerate(chosen):
            c["id"] = db.add_chapter(con, eid, chapter_title(c), c["testo"], i, c.get("pagine"), c.get("pag_da"), c.get("pag_a"))
        keep_pdfs(eid, files, chosen)
        st.write(f"{len(topics)} argomenti salvati. Creo il piano di studio…")
        build_plan(eid, use_ai)
        status.update(label="Esame pronto", state="complete")
    st.session_state["exam_id"] = eid
    reset_new_exam_form()
    goto("Piano")


def keep_pdfs(eid: int, files: list, chapters: list[dict] = ()) -> int:
    """Conserva i PDF per «Leggi» e li collega ai capitoli; un PDF che non si salva non ferma il resto. Ritorna i capitoli collegati."""
    ids = {}
    for f in files:
        if f.name.lower().endswith(".pdf"):
            try:
                ids[f.name] = reader.add_file(con, eid, f.name, f.getvalue())
            except Exception as e:                  # PDF protetto o rovinato, disco pieno
                st.warning(f"Non riesco a conservare «{f.name}» per la lettura: {e}")
    return reader.link(con, eid, {c["id"]: ids[c["file"]] for c in chapters if c.get("file") in ids})


def build_plan(eid: int, use_ai: bool):
    """(Ri)pianifica solo gli argomenti mai studiati, a partire da oggi."""
    ex = db.exam(con, eid)
    chs = [c for c in db.chapters(con, eid) if c["due"] is None and not c["suspended"]]
    if not chs or not ex["exam_date_d"]:
        return
    topics = [{"id": c["id"], "titolo": c["title"], "parole": planner.words(c["text"]), "pagine": c.get("pages"),
               "minuti": planner.est_minutes(c["text"]), "anteprima": c["text"][:250],
               "priorita": c["priority"], "fissa": bool(c["priority_set"])} for c in chs]
    try:
        plan = planner.make_plan(ex["name"], ex["profile"], topics, today(), ex["exam_date_d"], ex["options"],
                                 use_ai=use_ai)
    except Exception as e:
        st.warning(f"Piano con DeepSeek non riuscito: {deepseek.explain_error(e)} Ho usato il piano automatico "
                   "(stesso ritmo e calendario, capitoli in ordine): puoi rigenerarlo con DeepSeek da «Piano».")
        plan = planner.make_plan(ex["name"], ex["profile"], topics, today(), ex["exam_date_d"], ex["options"],
                                 use_ai=False)
    for a in plan["argomenti"]:
        db.update_chapter(con, a["id"], planned_date=a["data_studio"], priority=a["priorita"], note=a.get("nota", ""))
        if a.get("predefinita"):       # hai scelto tu la priorità: quella proposta serve solo per il confronto
            db.update_chapter(con, a["id"], priority_auto=a["predefinita"])
    opts = dict(ex["options"], ultimo_adattamento=today().isoformat())
    opts.pop("ritmo_prima", None)
    opts.pop("date_prima", None)       # le date di prima del peso delle priorità non valgono più
    db.update_exam(con, eid, plan=plan, options=opts)
    if opts.get("combinato"):          # le date restano quelle del piano combinato, in accordo con gli altri esami
        multi.replan(con, today())


def countdown(ex) -> str:
    if not ex["exam_date_d"]:
        return ""
    d = (ex["exam_date_d"] - today()).days
    return "Esame oggi!" if d == 0 else (f"Esame tra {d} giorni" if d > 0 else "Esame passato")


def page_today(ex):
    head("Oggi", f"{WEEKDAYS[today().weekday()]} {today().day} {MONTHS[today().month - 1]} · {ex['name']}")
    if msg := st.session_state.pop("last_done", None):
        st.success(msg)
    q = db.queue(con, ex["id"], ex["options"])
    if q.get("riposo"):
        st.info(":material/bedtime: Oggi è un giorno di riposo nel tuo calendario: niente ripassi né argomenti nuovi. "
                "Se vuoi comunque studiare, usa lo studio personalizzato qui sotto.")
    elif q.get("ridotto"):
        f = agenda.factor(today(), ex["options"])
        st.info(f":material/partly_cloudy_day: Giorno ridotto: carico di ripetizioni al {f * 100:.0f}% "
                f"(fino a {max(1, round(int(ex['options']['max_ripassi_al_giorno']) * f))} ripassi).")
    items = q["ripassi"] + q["nuovi"]
    if not items and not q.get("riposo"):
        st.success("Hai finito per oggi. Se vuoi, studia in anticipo qui sotto.")
    if items:
        mins = sum(planner.review_minutes(c["text"]) for c in q["ripassi"]) + sum(planner.est_minutes(c["text"]) for c in q["nuovi"])
        load = planner.fmt_page_load(sum(planner.page_count(c) for c in q["nuovi"]), sum(planner.page_count(c) for c in q["ripassi"]))
        with st.container(key="hero"):
            a, b = st.columns([3, 1.2], vertical_alignment="center")
            a.markdown(f"### Si comincia da {items[0]['title']}\n{load}, circa {fmt_min(mins)}.")
            if b.button("Inizia la sessione", type="primary", icon=":material/play_arrow:", width="stretch"):
                goto("Ripeti", chapter_id=items[0]["id"])
    left = (ex["exam_date_d"] - today()).days if ex["exam_date_d"] else None
    c1, c2, c3 = st.columns(3)
    c1.metric("Ripassi", len(q["ripassi"]))
    c2.metric("Argomenti nuovi", len(q["nuovi"]))
    c3.metric("All'esame", "—" if left is None else "oggi" if left == 0 else "passato" if left < 0 else
              f"{left} {'giorno' if left == 1 else 'giorni'}")
    today_extras(ex)
    if q["ripassi_oltre_limite"]:
        st.warning(f"Altri {q['ripassi_oltre_limite']} ripassi scaduti oltre il limite giornaliero (modificabile in «Opzioni»).")
    if items:
        st.subheader("In programma")
    for c in items:
        new = c["due"] is None
        with st.container(border=True, key=f"riga{c['id']}"):
            a, b = st.columns([6, 1], vertical_alignment="center")
            tags = [":blue-badge[nuovo]" if new else ":violet-badge[ripasso]"]
            tags += [{"alta": ":red-badge[priorità alta]", "bassa": ":gray-badge[priorità bassa]"}.get(c["priority"], "")]
            info = [f"{c['pages']:.1f}".removesuffix(".0").replace(".", ",") + " pag."] if c.get("pages") else []
            info += [f"ultimo punteggio {c['last_score']:.0f}/100"] if not new and c["last_score"] is not None else []
            info += [c["note"]] if new and c["note"] else []
            a.markdown(f"**{c['title']}**  \n{' '.join(t for t in tags if t)} :small[{' · '.join(info)}]")
            if b.button("Apri", key=f"open{c['id']}", width="stretch"):
                goto("Ripeti", chapter_id=c["id"])
    with st.expander("Studio personalizzato (come in Anki): ripeti un argomento qualsiasi in anticipo"):
        chs = db.chapters(con, ex["id"])
        if chs:
            by = {c["id"]: c for c in chs}
            cid = st.selectbox("Argomento", list(by), format_func=lambda i: by[i]["title"])
            if st.button("Ripeti questo"):
                goto("Ripeti", chapter_id=cid)


def page_repeat(ex):
    head("Ripeti")
    if msg := st.session_state.pop("last_done", None):
        st.success(msg)
    chs = db.chapters(con, ex["id"])
    if not chs:
        st.info("Nessun argomento.")
        return
    by = {c["id"]: c for c in chs}
    ids = list(by)
    cur = st.session_state.get("chapter_id")
    cid = st.selectbox("Argomento", ids, index=ids.index(cur) if cur in ids else 0,
                       format_func=lambda i: by[i]["title"])
    st.session_state["chapter_id"] = cid
    if concentrazione.available():
        concentrazione.mark(cid)
    ch = by[cid]
    new = ch["due"] is None
    info = ":material/radio_button_unchecked: Nuovo argomento: studialo, poi chiudi la sbobina e ripeti come all'orale." if new else \
        f":material/replay: Ripasso · ripetuto {ch['reps']} volte · ultimo punteggio {ch['last_score'] or 0:.0f}/100 · in programma {fmt_date(ch['due'])}"
    if n := asked.counts(con, ex["id"]).get(cid):
        info += f" · :material/help: chiesto all'esame {n} {'volta' if n == 1 else 'volte'}"
    a1, a2 = st.columns([6, 1])
    a1.caption(info)
    if a2.button(":material/info: Info", key="info_rep"):
        card_info_dialog(cid)
    priority_control(ex, ch, f"pr_rip{cid}", label="visible")
    hide = ex["options"]["nascondi_sbobina_nei_ripassi"] and not new
    with st.expander(":material/description: Sbobina" + (" (chiudila prima di registrare!)" if new else ""), expanded=new and not st.session_state.get("pending")):
        skipped = reader.summary(con, ch)["non_chiesto"]
        if st.button("Leggi e segna le parti importanti", icon=":material/menu_book:", key=f"rd{cid}"):
            goto("Leggi", chapter_id=cid)
        if skipped:
            st.caption(f"Parti che non chiedono: {len(skipped)}. Saltale pure: DeepSeek lo sa e non le conta come dimenticate.")
        if not hide or st.checkbox("Mostra comunque", key=f"show{cid}"):
            with st.container(height=440, key="sbobina"):
                st.write(ch["text"])
        else:
            st.caption("Nascosta nei ripassi: prova prima a ripetere.")

    pend = st.session_state.get("pending")
    if pend and pend["cid"] == cid:
        show_result(pend["ev"], pend["m"], pend["ann"])
        professor_questions(ex, ch, pend["ev"], pend["session_id"])
        st.subheader("Come è andata?")
        rating_buttons(ex, ch, pend["suggested"], pend["session_id"], pend["ev"]["totale"], key=f"r{cid}")
        return

    with st.container(key="registra"):
        st.markdown(f"### Mi parli di: {ch['title']}")
        audio = audio_answer(cid, "Premi il microfono, esponi l'argomento, poi premi stop")
        go = st.button("Analizza la ripetizione", type="primary", disabled=not audio)
    c2, c3, _ = st.columns([1.2, 1, 2])
    if c2.button(":material/skip_next: Rimanda a domani", help="Come 'Nascondi' in Anki"):
        db.update_chapter(con, cid, buried_until=(today() + timedelta(days=1)).isoformat())
        nxt = next_in_queue(ex)
        goto("Ripeti", chapter_id=nxt["id"]) if nxt else goto("Oggi")
    if c3.button(":material/pause: Sospendi"):
        db.update_chapter(con, cid, suspended=1)
        goto("Oggi")
    with st.expander("Valuta senza registrare"):
        st.caption("Se hai ripetuto senza registrare, valuta tu come in Anki.")
        rating_buttons(ex, ch, None, None, None, key=f"m{cid}")
    if not go:
        return

    path = save_audio(audio, f"ch{cid}")
    with st.status("Analisi in corso…", expanded=True) as status:
        st.write("Trascrizione con Whisper (la prima volta scarica il modello)…")
        try:
            tr = transcribe(path)
        except Exception as e:
            status.update(label="Trascrizione non riuscita", state="error", expanded=True)
            st.error(f"Non riesco a trascrivere la registrazione: {e}")
            return
        if not tr.words:
            status.update(label="Nessun parlato riconosciuto: controlla il microfono e riprova", state="error")
            return
        m = fluency.compute(tr).to_dict()
        ann = fluency.annotate(tr)
        st.write(f"Il commissario (DeepSeek · {deepseek.current_model()}) sta valutando…")
        try:
            text, rules = reader.exam_text(con, ch)
            ev = evaluate.evaluate(ch["title"], text, ann, m, ex["profile"], ex["name"], RUBRIC,
                                   notes=rules + asked.notes(asked.listing(con, ex["id"], cid)))
        except Exception as e:
            status.update(label="Valutazione non riuscita: puoi premere di nuovo «Analizza la ripetizione»", state="error", expanded=True)
            st.error(deepseek.explain_error(e))
            st.text_area("Trascrizione", ann, height=200)
            return
        sid = db.add_session(con, cid, path, tr.to_dict(), ann, m, ev)
        status.update(label="Valutazione completata", state="complete", expanded=False)
    suggested = srs.suggested_rating(ev["totale"])
    if ex["options"]["valutazione_automatica"]:
        do_rate(ex, ch, suggested, sid, ev["totale"])
    st.session_state["pending"] = {"cid": cid, "session_id": sid, "ev": ev, "m": m, "ann": ann, "suggested": suggested}
    st.rerun()


def page_plan(ex):
    head("Piano di studio")
    st.caption(countdown(ex))
    if msg := st.session_state.pop("last_done", None):
        st.success(msg)
    if not ex["plan"]:
        st.info("Nessun piano attivo: gli argomenti nuovi compaiono in «Oggi» in ordine, secondo il limite giornaliero. "
                "Premi «Rigenera il piano da oggi» per crearne uno.")
    plan = ex["plan"] or {}
    if plan.get("strategia"):
        st.info(plan["strategia"])
    if plan.get("fasi"):
        st.dataframe(pd.DataFrame(plan["fasi"]).rename(columns=str.capitalize), hide_index=True, width="stretch")
    chs = db.chapters(con, ex["id"])
    fc = pd.DataFrame(planner.forecast(chs, today(), ex["exam_date_d"], opts=ex["options"]))
    if not fc.empty:
        st.subheader("Carico previsto per giorno")
        load_chart(fc)
        day_table(fc.to_dict("records"))
        st.caption("Barre: studio nuovo e ripassi già in programma per ogni giorno (passa sopra per pagine, tempo e argomenti). "
                   "I ripassi futuri si aggiungono man mano che studi: per una previsione completa usa «Simulatore».")
        n_new = sum(1 for c in chs if c["due"] is None and not c["suspended"])
        if ex["options"].get("combinato") and multi.combined(con, today()):
            st.info("Le date seguono il **piano combinato** con gli altri esami: il ritmo si regola in «Tutti gli esami».")
        elif n_new and ex["exam_date_d"] and ex["exam_date_d"] > today():
            pace_editor(ex, chs)
    cnt = asked.counts(con, ex["id"])
    priority_editor(ex, chs, cnt)
    plan_compare(ex, chs)
    st.subheader("Argomenti")
    df = pd.DataFrame([{"id": c["id"], "Argomento": c["title"], "Pagine": c.get("pages"),
                        **({"Chiesto": cnt.get(c["id"], 0)} if cnt else {}),
                        "Studio iniziale": date.fromisoformat(c["planned_date"]) if c["planned_date"] else None,
                        "Prossimo ripasso": fmt_date(c["due"], "non ancora studiato"),
                        "Nota": c["note"]} for c in chs])
    if df.empty:
        return
    ed = st.data_editor(df, hide_index=True, width="stretch", disabled=["id", "Argomento", "Pagine", "Chiesto", "Prossimo ripasso"],
                        column_config={"id": None, "Chiesto": st.column_config.NumberColumn(help="Volte chiesto all'esame, da «Domande d'esame»"),
                                       "Studio iniziale": st.column_config.DateColumn(format="DD/MM/YYYY")})
    c1, c2 = st.columns(2)
    if c1.button("Salva modifiche al piano"):
        for _, r in ed.iterrows():
            d = r["Studio iniziale"]
            db.update_chapter(con, int(r["id"]), note=r["Nota"] or "",
                              planned_date=pd.Timestamp(d).date().isoformat() if pd.notna(d) else None)
        st.success("Piano aggiornato.")
        st.rerun()
    if c2.button(":material/refresh: Rigenera il piano da oggi", help="Ripianifica solo gli argomenti non ancora studiati"):
        with st.spinner("Ripianifico…"):
            build_plan(ex["id"], has_key())
        st.rerun()
    plan_hints_editor(ex)
    plan_management(ex)


def pace_editor(ex: dict, chs: list[dict]):
    """Ore al giorno, argomenti al giorno e carico equilibrato, con l'effetto sul piano prima di applicarli."""
    ss, eid, now = st.session_state, ex["id"], ritmo.pace(ex["options"])
    st.subheader("Tempo di studio al giorno")
    with st.container(border=True, key="vetro_ritmo"):
        k = f"{eid}_{'_'.join(str(v) for v in now.values())}"        # se le opzioni cambiano altrove i campi ripartono da quelle
        c1, c3, c2 = st.columns([1, 0.9, 1.4], vertical_alignment="bottom")
        h = c1.number_input("Ore in un giorno normale", 0.25, 15.0, now["minuti_al_giorno"] / 60, 0.5, format="%.4g", key=f"rt_h{k}", help=HOURS_HELP)
        even = c3.toggle(EVEN, bool(now["limita_per_tempo"]), key=f"rt_e{k}", help=EVEN_HELP)
        new = {"minuti_al_giorno": round(h * 60), "limita_per_tempo": even} | new_topics_input(c2, even, now, f"rt_{k}")
        opts = dict(ex["options"], **new)
        names = {c["id"]: c["title"] for c in chs}
        topics = [dict(t, titolo=names[t["id"]]) for t in ritmo.topics_of(chs, opts)]
        pace_feedback(len(topics), ex["exam_date_d"], opts, topics=topics,
                      pages=sum(planner.page_count(c) for c in chs if c["due"] is None and not c["suspended"]))
        if not even:
            st.caption(f"Ora il piano conta i capitoli e non guarda le ore. Accendi «{EVEN}» per fargliele rispettare.")
        a, b = st.columns(2)
        if a.button("Aggiorna il piano", type="primary", disabled=new == now, key="rt_go", width="stretch"):
            ss["last_done"] = "Tempo di studio aggiornato." + moved_text(adapt.set_pace(con, eid, new, today()))
            st.rerun()
        if ex["options"].get("ritmo_prima") and b.button("Torna al piano di prima", icon=":material/undo:", key="rt_undo", width="stretch"):
            adapt.undo_pace(con, eid, today())
            ss["last_done"] = "Rimessi il ritmo e le date di prima."
            st.rerun()


def plan_compare(ex: dict, chs: list[dict]):
    """I confronti tra piani, tutti qui: quante ore al giorno, e se far contare le priorità."""
    if not chs or not ex["exam_date_d"] or ex["exam_date_d"] <= today():
        return
    st.subheader("Confronta i piani")
    kinds = ["Tempo al giorno", "Priorità"]
    if ex["options"].get("combinato") and multi.combined(con, today()) or not any(c["due"] is None and not c["suspended"] for c in chs):
        kinds = kinds[1:]                  # il tempo si regola in «Tutti gli esami», oppure non c'è più niente da distribuire
    kind = st.segmented_control("Confronto", kinds, default=kinds[0], key=f"cfr{ex['id']}_{len(kinds)}", required=True,
                                label_visibility="collapsed") if len(kinds) > 1 else kinds[0]
    if kind == "Priorità":
        priority_compare(ex, chs)
    else:
        pace_compare(ex, chs)


def pace_compare(ex: dict, chs: list[dict]):
    """Il piano di adesso e il carico equilibrato a diverse ore al giorno: quale conviene, i numeri e il pulsante per usarlo."""
    ss, eid = st.session_state, ex["id"]
    sig = json.dumps([today().isoformat(), ex["exam_date"], ex["options"],
                      [[c["id"], c["priority"], c["planned_date"], c["due"], c["suspended"]] for c in chs]], default=str, sort_keys=True)
    with st.container(border=True, key="vetro_confronto_ritmo"):
        a, b, c = st.columns([2.4, 1.1, 1], vertical_alignment="bottom")
        a.markdown(f"**Quante ore al giorno?**  \n:small[Simula fino all'esame il piano di adesso e «{EVEN}» a diverse ore al giorno. Non cambia nulla.]")
        mine = b.number_input("Prova anche con (ore)", 0.5, 15.0, None, 0.5, format="%g", key=f"rc_h{eid}", placeholder="facoltativo")
        if c.button("Confronta", icon=":material/balance:", width="stretch", key=f"rc_go{eid}"):
            with st.spinner("Simulo i piani fino all'esame…"):
                ss[f"rc{eid}"] = (sig, ritmo.compare(con, eid, today(), round(mine * 60) if mine else None))
        old, res = ss.get(f"rc{eid}", (None, None))
        if not res:
            return
        if old != sig:
            st.caption("Hai cambiato qualcosa dopo l'ultimo confronto: premi «Confronta» per aggiornarlo.")
            return
        plans, top = res["piani"], res["conviene"]
        now = plans[ritmo.NOW]
        day = lambda d: d.strftime("%d/%m") if d else "—"  # noqa: E731
        label = {k: "Piano di adesso" if k == ritmo.NOW else f"{EVEN}, {fmt_hours(p['opzioni']['minuti_al_giorno'])}" for k, p in plans.items()}
        if top is None:
            st.markdown(":material/cancel: **Nessuno di questi piani finisce in tempo**  \nNeanche con 14 ore al giorno restano giorni per i soli "
                        "ripassi: togli dei giorni di riposo o riduci il programma.")
        elif top == ritmo.NOW:
            st.markdown(":material/check_circle: **Conviene tenere il piano di adesso**  \nGli altri non alleggeriscono in modo utile il giorno più "
                        f"pesante ({fmt_min(now['picco'])}).")
        else:
            p = plans[top]
            late = (f" Finisci gli argomenti nuovi il {day(p['fine'])}" + (f" invece del {day(now['fine'])}." if p["fine"] != now["fine"] else ", come adesso."))
            st.markdown(f":material/check_circle: **Conviene {label[top]}**  \nIl giorno più pesante passa da {fmt_min(now['picco'])} a "
                        f"{fmt_min(p['picco'])}.{late} Ricordo stimato all'esame: {p['sa'] * 100:.0f}% ({now['sa'] * 100:.0f}% con il piano di adesso).")
        table = {label[k] + (" ⭐" if k == top else ""): {
            "In media al giorno": f"{fmt_min(p['media'])}, {planner.fmt_num(p['pagine_medie'])} pag.",
            "Giorno più pesante": f"{day(p['picco_giorno'])}: {fmt_min(p['picco'])}, {planner.fmt_num(p['picco_pagine'])} pag.",
            "Ultimo argomento nuovo": day(p["fine"]) + (f" ({p['fuori']} non ci stanno)" if p["fuori"] else " (ore insufficienti)" if not p["ci_sta"] else "" if p["in_tempo"] else " (tardi)"),
            "Tempo totale": f"{p['minuti'] / 60:.0f} ore",
            "Ricordo all'esame": f"{p['sa'] * 100:.0f}%"} for k, p in plans.items()}
        st.table(pd.DataFrame(table))
        others = [k for k in plans if k != ritmo.NOW]
        if others:
            pick = st.selectbox("Guarda giorno per giorno", others, index=others.index(top) if top in others else 0, format_func=label.get,
                                key=f"rc_pick{eid}_{hashlib.sha1((sig + str(others)).encode()).hexdigest()[:8]}")
            pace_chart([{"label": label[k], "rows": plans[k]["giorni"]} for k in (ritmo.NOW, pick)], f"rc_how{eid}")
            p = plans[pick]["opzioni"]
            if st.button("Usa questo piano", type="primary", icon=":material/check_circle:", key=f"rc_use{eid}",
                         help="Sposta le date degli argomenti mai studiati. Ripassi e progressi non cambiano, e puoi tornare al piano di prima."):
                ss["last_done"] = (f"Ora segui «{label[pick]}»."
                                   + moved_text(adapt.set_pace(con, eid, p, today())))
                st.rerun()
        busy = [e["name"] for e in multi.active(db.enabled(con), today()) if e["id"] != eid
                and any(c["due"] is None and not c["suspended"] for c in db.chapters(con, e["id"]))]
        st.caption("Le ore sono quelle di un giorno normale; «in media» comprende anche i giorni ridotti. Sono stime, circa 5 pagine nuove "
                   "all'ora: servono a confrontare i piani. Il consiglio sceglie il giorno più pesante più leggero, tra i piani che finiscono "
                   f"in tempo e cedono al massimo {ritmo.LOSS * 100:.0f} punti di ricordo."
                   + (f" Conta solo questo esame: le ore di {' e '.join(busy)} si aggiungono." if busy else ""))


def pace_chart(sims: list[dict], key: str):
    how = st.radio("Mostra", ["Tempo", "Pagine"], horizontal=True, key=key, label_visibility="collapsed")
    col, title = {"Tempo": ("ore", "ore al giorno"), "Pagine": ("pagine", "pagine al giorno")}[how]
    df = pd.concat([pd.DataFrame(s["rows"]).assign(simulazione=s["label"]) for s in sims])
    df = df.assign(giorno=pd.to_datetime(df["giorno"]), pagine=df["p_nuove"] + df["p_ripasso"], ore=df["minuti"] / 60)
    titles, hover = simulate.hover_rows([dict(s, label=s["label"].replace(":", "")) for s in sims], today())
    tip = pd.DataFrame(hover["pagine" if how == "Pagine" else "minuti"])
    tip.attrs["titoli"] = titles
    st.altair_chart(sim_chart(df, tip, col, title), width="stretch")


PRIORITY_LABEL = {"alta": "Alta", "media": "Media", "bassa": "Bassa"}


def moved_text(r: dict | None) -> str:
    return "" if not r else f" Piano aggiornato: {r['nuovi_spostati']} argomenti nuovi e {r['ripassi_spostati']} ripassi spostati."


def priority_control(ex: dict, ch: dict, key: str, label: str = "collapsed"):
    """Alta / Media / Bassa, salvata al clic."""
    ss = st.session_state

    def save():
        if ss[key] and ss[key] != ch["priority"]:
            r = adapt.set_priority(con, ex["id"], ch["id"], ss[key], today())
            st.toast(f"«{ch['title']}»: priorità {ss[key]}." + moved_text(r))
    ss[key] = ch["priority"]
    st.segmented_control("Priorità", list(PRIORITY_LABEL), format_func=PRIORITY_LABEL.get, key=key, label_visibility=label,
                         required=True, on_change=save)


def priority_editor(ex: dict, chs: list[dict], cnt: dict[int, int]):
    ss, eid = st.session_state, ex["id"]
    if not chs:
        return
    st.subheader("Priorità")
    with st.container(border=True, key="vetro_priorita"):
        st.caption("Metti ad alta gli argomenti molto chiesti all'esame e a bassa quelli chiesti poco. Quelle che scegli tu restano: "
                   "non le cambiano né il piano rigenerato né le domande d'esame.")
        on = bool(ex["options"].get("priorita_nel_piano"))

        def switch():
            r = adapt.weigh(con, eid, ss[f"pr_on{eid}"], today())
            ss["last_done"] = ("Ora le priorità contano nel piano." if ss[f"pr_on{eid}"] else "Le priorità non contano più nel piano.") \
                + moved_text(r)
        ss[f"pr_on{eid}"] = on
        st.toggle("Fai contare le priorità nel piano", key=f"pr_on{eid}", on_change=switch)
        st.caption("Dentro ogni materia studi prima gli argomenti ad alta priorità; poi li ripassi più spesso, e quelli a bassa più di rado."
                   if on else "Spento: date e ripassi non dipendono dalle priorità. Nella simulazione d'esame gli argomenti "
                              "ad alta priorità escono comunque più spesso.")
        groups = oral.by_subject(chs)
        subj = next(iter(groups))
        if len(groups) > 1:
            subj = st.segmented_control("Materia", list(groups), default=subj, format_func=lambda s: s or "Altri argomenti",
                                        key=f"pr_subj{eid}", required=True, label_visibility="collapsed")
        with st.container(height=420, border=False):
            for c in groups[subj]:
                a, b = st.columns([3, 2], vertical_alignment="center")
                n = cnt.get(c["id"], 0)
                info = ([f"chiesto {n} {'volta' if n == 1 else 'volte'}"] if n else []) + (["scelta da te"] if c["priority_set"] else [])
                a.markdown(c["title"].split(" · ", 1)[-1] + (f"  \n:small[:gray[{' · '.join(info)}]]" if info else ""))
                with b:
                    priority_control(ex, c, f"pr{c['id']}")


def priority_compare(ex: dict, chs: list[dict]):
    """Prima di decidere: i tre piani simulati a confronto, con il giudizio."""
    ss, eid = st.session_state, ex["id"]
    if not ex["exam_date_d"] or ex["exam_date_d"] <= today():
        return
    sig = json.dumps([today().isoformat(), ex["exam_date"], ex["options"], sum(asked.counts(con, eid).values()),
                      [[c["id"], c["priority"], c["planned_date"], c["due"], c["suspended"]] for c in chs]], default=str, sort_keys=True)
    with st.container(border=True, key="vetro_confronto"):
        a, b = st.columns([3, 1.2], vertical_alignment="center")
        a.markdown("**Conviene?**  \n:small[Simula l'esame senza far contare le priorità, con le predefinite e con le tue. Non cambia nulla.]")
        if b.button("Confronta", icon=":material/balance:", width="stretch", key=f"cf_go{eid}"):
            with st.spinner("Simulo i tre piani fino all'esame…"):
                ss[f"cf{eid}"] = (sig, confronto.compare(con, eid, today()))
        old, res = ss.get(f"cf{eid}", (None, None))
        if not res:
            return
        if old != sig:
            st.caption("Hai cambiato qualcosa dopo l'ultimo confronto: premi «Confronta» per aggiornarlo.")
            return
        icons = {"meglio": ":material/check_circle:", "uguale": ":material/drag_handle:", "dipende": ":material/help:", "peggio": ":material/cancel:"}
        for v in confronto.verdict(res):
            st.markdown(f"{v['domanda']}  \n{icons[v['tipo']]} **{v['risposta']}**  \n{v['testo']}")
        if "domande" not in res["ipotesi"]:
            st.caption(f"Nessuno sa in anticipo cosa chiederanno. Con almeno {confronto.MIN_ASKED} domande vere in «Domande d'esame» "
                       f"il giudizio si basa su quelle (ora sono {res['domande']}).")
        names = [n for n in confronto.PLANS if n != "tue" or res["diverse"]]
        pct = lambda x: "—" if x is None else f"{x * 100:.0f}%"  # noqa: E731
        num = lambda x: f"{x * 100:.1f}%".replace(".", ",")  # noqa: E731
        views = {"domande": "sulle domande vere", "tue": "se hai ragione tu" if res["diverse"] else "se le priorità sono giuste", "predefinite": "se hanno ragione le predefinite",
                 "uguali": "se escono tutti uguali"}
        cols = {}
        for n in names:
            p = res["piani"][n]
            lv = confronto.by_level(p["ricordo"], res["tue"])
            col = {"Tempo totale": fmt_min(p["minuti"]), "Ripassi": f"{p['ripassi']:.0f}",
                   "Giorno più pesante": f"{p['picco_giorno'].strftime('%d/%m')}: {planner.fmt_num(p['picco_pagine'])} pag., {fmt_min(p['picco'])}"}
            col |= {f"Ricordo all'esame, priorità {k}": pct(x) for k, x in lv.items()}
            for v, label in views.items():
                if v in res["ipotesi"] and (v != "predefinite" or res["diverse"]):
                    full, late = res["voti"][n][v]
                    col[f"Domande che sai {label}"] = num(full)
                    col[f"… restando indietro, {label}"] = num(late)
            cols[confronto.PLANS[n] if res["diverse"] else confronto.PLANS[n].replace("Con le predefinite", "Facendole contare")] = col
        with st.expander("I numeri"):
            st.table(pd.DataFrame(cols))
            st.caption(f"Stime FSRS con esiti tipici, utili per confrontare i piani e non per prevedere il voto. «Restando indietro»: "
                       f"non riesci a studiare l'ultimo {confronto.BEHIND * 100:.0f}% degli argomenti nuovi del piano. "
                       "Differenze sotto un punto percentuale non contano.")
        if res["diverse"]:
            by = {c["id"]: c for c in chs}
            with st.expander(f"Dove le tue differiscono ({len(res['diverse'])})"):
                st.dataframe(pd.DataFrame([{"Argomento": by[i]["title"], "Predefinita": res["predefinite"][i], "Tua": res["tue"][i]}
                                           for i in res["diverse"]]), hide_index=True, width="stretch")


def plan_management(ex):
    with st.expander(":material/delete: Cancella il piano"):
        choice = st.radio("Cosa vuoi cancellare?", [
            "Solo il piano (date, priorità, note): argomenti e ripassi restano",
            "Piano e progressi: azzera ripassi e storico delle ripetizioni, restano gli argomenti",
            "Tutto l'esame: argomenti, piano, ripassi e storico (resta solo il conto anonimo dei ripassi, per adattarli a te)",
        ], key="del_choice")
        sure = st.checkbox("Confermo, l'operazione non si può annullare", key="del_sure")
        if st.button("Cancella", type="primary", disabled=not sure, key="del_go"):
            if choice.startswith("Solo"):
                db.clear_plan(con, ex["id"])
                st.session_state["last_done"] = "Piano cancellato. Puoi crearne uno nuovo con «Rigenera il piano»."
                goto("Piano")
            elif choice.startswith("Piano"):
                db.clear_plan(con, ex["id"], reset_progress=True)
                st.session_state.pop("pending", None)
                st.session_state["last_done"] = "Piano e progressi azzerati."
                goto("Piano")
            else:
                db.delete_exam(con, ex["id"])
                reader.cleanup(con)
                st.session_state.pop("exam_id", None)
                st.session_state.pop("pending", None)
                goto("Nuovo esame")


def load_chart(fc: pd.DataFrame):
    """Barre nuovi/ripassi per giorno, in pagine, tempo o argomenti."""
    import altair as alt
    how = st.radio("Mostra", ["Pagine", "Tempo", "Argomenti"], horizontal=True, key="pl_load", label_visibility="collapsed")
    new, rev, title = {"Pagine": ("p_nuove", "p_ripasso", "pagine"), "Tempo": ("nuovi", "ripassi", "minuti"),
                       "Argomenti": ("n_nuovi", "n_ripassi", "argomenti")}[how]
    fc = fc.assign(giorno=pd.to_datetime(fc["giorno"]), y0=fc[new], y1=fc[rev],
                   carico_pagine=[planner.fmt_page_load(a, b) for a, b in zip(fc["p_nuove"], fc["p_ripasso"])],
                   carico_tempo=[fmt_min(m) for m in fc["minuti"]],
                   carico_argomenti=[f"{a} nuovi, {b} ripassi" for a, b in zip(fc["n_nuovi"], fc["n_ripassi"])])
    tips = ["carico_pagine", "carico_tempo", "carico_argomenti"]
    long = fc.melt(id_vars=["giorno", "livello", *tips], value_vars=["y0", "y1"], var_name="tipo", value_name="valore")
    long["tipo"] = long["tipo"].map({"y0": "nuovi", "y1": "ripassi"})
    bars = alt.Chart(long).mark_bar().encode(
        x=alt.X("yearmonthdate(giorno):T", title=None, axis=alt.Axis(format="%d/%m")), y=alt.Y("sum(valore):Q", title=f"{title} al giorno"),
        color=alt.Color("tipo:N", title=None),
        tooltip=[alt.Tooltip("giorno:T", format="%d/%m"), alt.Tooltip("carico_pagine:N", title="pagine"),
                 alt.Tooltip("carico_tempo:N", title="tempo"), alt.Tooltip("carico_argomenti:N", title="argomenti"), "livello:N"])
    st.altair_chart(bars.properties(height=260), width="stretch")


def day_table(rows: list[dict]):
    """Il carico previsto giorno per giorno, in cifre (solo i giorni con qualcosa da fare)."""
    rows = [r for r in rows if r["minuti"]]
    if not rows:
        return
    with st.expander("Vedi giorno per giorno"):
        st.dataframe(pd.DataFrame([{
            "Giorno": f"{agenda.WEEKDAYS[r['giorno'].weekday()][:3]} {r['giorno'].strftime('%d/%m')}",
            "Pagine": round(r["pagine"], 1), "di cui nuove": round(r["p_nuove"], 1), "di ripasso": round(r["p_ripasso"], 1),
            "Tempo": fmt_min(r["minuti"]), "Argomenti nuovi": r["n_nuovi"], "Ripassi": r["n_ripassi"]} for r in rows]),
            hide_index=True, width="stretch")


def page_topics(ex):
    head("Argomenti")
    if msg := st.session_state.pop("last_done", None):
        st.success(msg)
    chs = db.chapters(con, ex["id"])
    with st.expander(":material/add: Aggiungi sbobine a questo esame"):
        files = st.file_uploader("File", type=text_extract.file_types(), accept_multiple_files=True, key="addf")
        reader_box([(f.name, f.getvalue()) for f in files or []])
        c1, c2 = st.columns(2)
        ai_go = c1.button("Aggiungi (indice con DeepSeek)", type="primary", disabled=not (files and has_key()))
        local_go = c2.button("Aggiungi senza DeepSeek", disabled=not files)
        if ai_go or local_go:
            new, notes = [], []
            try:
                with st.spinner("DeepSeek legge le sbobine e crea l'indice dei capitoli…" if ai_go else "Divido…"):
                    pmap = {}
                    for f in files:
                        text, pmap[f.name], _ = text_extract.extract_with_pages(f.name, f.getvalue(), notes=notes)
                        new += planner.build_index(f.name, text) if ai_go else planner.local_index(f.name, text)
                    if ai_go:
                        new = planner.group_index(new, reference=ex["options"].get("indice_riferimento", ""),
                                                  hints=ex["options"].get("indicazioni_indice", ""))
                    new = planner.assign_pages(new, pmap)
            except planner.IndexError_ as err:
                st.error(f"Non ho aggiunto nulla: {err}")
            else:
                n = len(chs)
                new = [c for c in new if c.get("incl", True)]
                for c in new:
                    c["id"] = db.add_chapter(con, ex["id"], chapter_title(c), c["testo"], n, c.get("pagine"), c.get("pag_da"),
                                             c.get("pag_a"))
                    n += 1
                keep_pdfs(ex["id"], files, new)
                build_plan(ex["id"], has_key())
                st.session_state["last_done"] = " ".join([f"Aggiunti {len(new)} capitoli.", *notes])
                st.rerun()
    c1, c2 = st.columns([2, 1.6], vertical_alignment="bottom")
    find = c1.text_input("Cerca", placeholder="Cerca un argomento", icon=":material/search:", label_visibility="collapsed", key="tp_find")
    kinds = {"Nuovi": lambda c: c["due"] is None and not c["suspended"], "In ripasso": lambda c: c["due"] and not c["suspended"],
             "Sospesi": lambda c: c["suspended"]}
    kind = c2.segmented_control("Stato", list(kinds), label_visibility="collapsed", key="tp_kind")
    subjects = list(oral.by_subject(chs))
    subj = st.pills("Materia", subjects, format_func=lambda m: m or "Altri argomenti", label_visibility="collapsed",
                    key=f"tp_subj{ex['id']}") if len(subjects) > 1 else None
    shown = [c for c in chs if find.strip().lower() in c["title"].lower() and (not kind or kinds[kind](c))
             and (subj is None or oral.subject_of(c["title"]) == subj)]
    st.caption(f"{len(shown)} argomenti su {len(chs)}" if len(shown) != len(chs) else f"{len(chs)} argomenti")
    for c in shown:
        state = ":material/pause:" if c["suspended"] else (":material/radio_button_unchecked:" if c["due"] is None else ":material/replay:")
        r = srs.retrievability(c["card_json"], today(), ex["options"])
        extra = f" · ricordo stimato {r * 100:.0f}%" if r is not None else ""
        pg = " · " + f"{c['pages']:.1f}".removesuffix(".0").replace(".", ",") + " pag." if c.get("pages") else ""
        with st.expander(f"{state} {c['title']}{pg} — {fmt_date(c['due'], 'nuovo')}{extra}"):
            t = st.text_input("Titolo", c["title"], key=f"t{c['id']}")
            body = st.text_area("Testo", c["text"], height=180, key=f"b{c['id']}")
            st.caption(f"{page_label(c)}{planner.words(c['text'])} parole · ripetuto {c['reps']} volte · "
                       f"dimenticato {c['lapses']} volte")
            cols = st.columns(6)
            if cols[5].button(":material/info: Info", key=f"i{c['id']}"):
                card_info_dialog(c["id"])
            if cols[0].button("Salva", key=f"s{c['id']}"):
                db.update_chapter(con, c["id"], title=t, text=body)
                st.rerun()
            if cols[1].button("Riattiva" if c["suspended"] else "Sospendi", key=f"p{c['id']}"):
                db.update_chapter(con, c["id"], suspended=0 if c["suspended"] else 1)
                st.rerun()
            if cols[2].button("Dimentica", key=f"f{c['id']}", help="Torna argomento nuovo"):
                db.reset_chapter(con, c["id"])
                st.rerun()
            if cols[3].button("Ripeti ora", key=f"g{c['id']}"):
                goto("Ripeti", chapter_id=c["id"])
            if cols[4].button("Elimina", key=f"d{c['id']}"):
                db.delete_chapter(con, c["id"])
                st.rerun()
            if c["card_json"]:
                nd = st.date_input("Sposta il prossimo ripasso a", value=None, key=f"dd{c['id']}", format="DD/MM/YYYY")
                if nd and st.button("Imposta data", key=f"sd{c['id']}"):
                    db.update_chapter(con, c["id"], due=nd.isoformat())
                    st.rerun()


def page_stats(ex):
    head("Statistiche")
    chs = db.chapters(con, ex["id"])
    ss = db.sessions(con, exam_id=ex["id"])
    c1, c2, c3, c4 = st.columns(4)
    studied = [c for c in chs if c["due"]]
    c1.metric("Argomenti studiati", f"{len(studied)}/{len(chs)}")
    c2.metric("Ripetizioni registrate", len(ss))
    voti = [s["voto"] for s in ss if s["voto"] is not None]
    c3.metric("Voto medio", f"{sum(voti) / len(voti):.1f}/30".replace(".", ",") if voti else "—")
    rs = [srs.retrievability(c["card_json"], today(), ex["options"]) for c in studied]
    rs = [r for r in rs if r is not None]
    c4.metric("Ricordo medio stimato oggi", f"{sum(rs) / len(rs) * 100:.0f}%" if rs else "—")
    if not ss:
        st.info("I grafici compaiono dopo la prima ripetizione registrata.")
        return
    df = pd.DataFrame([{"data": pd.to_datetime(s["created_at"]), "Voto /30": s["voto"], "Fluenza /100": s["fluency_local"],
                        "Argomento": s["title"]} for s in ss])
    st.subheader("Andamento dei voti")
    import altair as alt
    first = df["data"].min().normalize()
    n = (df["data"].max() - first).days
    days = [first + pd.Timedelta(days=k) for k in range(0, n + 1, n // 8 + 1)]
    st.altair_chart(alt.Chart(df).mark_line(point=alt.OverlayMarkDef(size=70)).encode(
        x=alt.X("data:T", title=None, axis=alt.Axis(format="%d/%m", values=[d.isoformat() for d in days]),
                scale=alt.Scale(domain=[days[0].isoformat(), (days[0] + pd.Timedelta(days=n + 1)).isoformat()])),
        y=alt.Y("Voto /30:Q", scale=alt.Scale(domain=[0, 30])),
        tooltip=[alt.Tooltip("data:T", format="%d/%m/%Y"), "Argomento:N", "Voto /30:Q"]).properties(height=220), width="stretch")
    st.subheader("Argomenti più deboli")
    last = df.sort_values("data").groupby("Argomento").tail(1).sort_values("Voto /30").head(10)
    st.dataframe(last[["Argomento", "Voto /30", "Fluenza /100"]], hide_index=True, width="stretch")
    st.subheader("Storico delle ripetizioni")
    by = {c["id"]: c for c in chs}
    with_sessions = [c["id"] for c in chs if any(s["chapter_id"] == c["id"] for s in ss)]
    cid = st.selectbox("Argomento", with_sessions, format_func=lambda i: by[i]["title"])
    for s in reversed(db.sessions(con, cid)):
        ev = json.loads(s["evaluation_json"])
        lbl = evaluate.voto_str(ev["esito"]) if ev.get("esito") else f"{s['total']:.0f}/100"
        rt = f" · {srs.RATINGS.get(s['rating'], '')}" if s["rating"] else ""
        with st.expander(f"{s['created_at'][:16].replace('T', ' ')} — {lbl}{rt}"):
            if s["audio_path"]:
                try:
                    st.audio(s["audio_path"])
                except Exception:
                    pass
            show_result(ev, json.loads(s["metrics_json"]), s["annotated"])
            professor_questions(ex, by[cid], ev, s["id"])


def memory_box():
    """Ripassi adattati alla propria memoria: stato, calcolo e attivazione. Vale per tutti gli esami."""
    with st.container(border=True, key="vetro_memoria"):
        st.subheader("Ripassi adattati a te")
        mine = memoria.saved()
        if mine:
            day = date.fromisoformat(mine["giorno"]).strftime("%d/%m/%Y")
            st.markdown(f"**Attivi i tuoi parametri**, calcolati il {day} su {mine['ripassi']} ripassi.")
        else:
            st.markdown("**Attivi i parametri standard**, uguali per tutti.")
        n = memoria.useful(memoria.histories(con))
        if n < memoria.MIN_REVIEWS:
            st.progress(n / memoria.MIN_REVIEWS, f"{n} ripassi utili su {memoria.MIN_REVIEWS}")
            st.caption("Quando i ripassi saranno abbastanza, l'app potrà imparare da quelli quanto in fretta dimentichi. Con meno "
                       "dati il calcolo non sarebbe affidabile. Contano i ripassi di tutti gli esami, anche di quelli eliminati, "
                       "fatti almeno un giorno dopo il precedente.")
        elif not memoria.available():
            st.caption("Il calcolo dei parametri personali non è disponibile su questo computer: restano quelli in uso.")
        elif (free := memoria.free_from([e["exam_date_d"] for e in db.enabled(con)], today())) > today():
            st.caption(f"I ripassi sono abbastanza ({n}), ma hai un esame vicino: per non cambiarti il ritmo adesso, "
                       f"il calcolo si sblocca il {free.strftime('%d/%m/%Y')}.")
        else:
            st.caption(f"{n} ripassi utili. I parametri nuovi si attivano solo se prevedono meglio di quelli standard su argomenti "
                       "tenuti da parte. Le date già fissate non si spostano. Basta rifarlo una volta al mese.")
            if st.button("Ricalcola i miei parametri" if mine else "Calcola i miei parametri", type="primary"):
                with st.spinner("Studio il tuo storico…"):
                    res = memoria.compute(con, today())
                if res["migliori"]:
                    memoria.activate(con, res)
                    st.session_state["last_done"] = "Parametri personali attivati: contano dalla prossima ripetizione."
                else:
                    st.session_state["last_done"] = ("Con i tuoi dati i parametri personali non prevedono meglio di quelli standard: "
                                                     "non ho cambiato nulla.")
                st.rerun()
        if mine and st.button("Torna ai parametri standard"):
            memoria.deactivate(con)
            st.session_state["last_done"] = "Attivi di nuovo i parametri standard."
            st.rerun()


def page_options(ex):
    head("Opzioni dell'esame")
    if msg := st.session_state.pop("last_done", None):
        st.success(msg)
    o = dict(ex["options"])
    with st.form("opts"):
        t1, t2, t3 = st.tabs(["Esame e limiti", "Settimana e tempo", "Algoritmo e sessione"])
        with t1:
            st.subheader("Esame")
            name = st.text_input("Nome", ex["name"])
            c1, c2 = st.columns(2)
            ed = c1.date_input("Data dell'esame", ex["exam_date_d"], format="DD/MM/YYYY")
            prof = c2.selectbox("Griglia", list(PROFILES), index=list(PROFILES).index(ex["profile"]), format_func=PROFILES.get)
            st.subheader("Limiti giornalieri (come le opzioni del mazzo in Anki)")
            c1, c2 = st.columns(2)
            was = ritmo.pace(o)
            o |= new_topics_input(c1, was["limita_per_tempo"], was, "op")
            o["max_ripassi_al_giorno"] = c2.number_input("Ripassi massimi al giorno", 1, 200, int(o["max_ripassi_al_giorno"]))
        with t2:
            st.subheader("Tempo di studio")
            c1, c2 = st.columns(2, vertical_alignment="bottom")
            o["minuti_al_giorno"] = round(60 * c1.number_input("Ore di studio in un giorno normale", 0.25, 15.0, int(o["minuti_al_giorno"]) / 60,
                                                               0.5, format="%.4g", help=HOURS_HELP))
            o["limita_per_tempo"] = c2.toggle(EVEN, bool(o.get("limita_per_tempo", False)), help=EVEN_HELP)
            if o["limita_per_tempo"] and not was["limita_per_tempo"]:
                o["tetto_argomenti"] = False         # appena acceso: decidono le ore
            st.caption("In «Piano» vedi subito se le ore bastano e confronti i piani tra loro.")
            st.subheader("Carico di ripetizioni per giorno della settimana")
            st.caption("Come gli *Easy Days* di Anki: un cursore per ogni giorno. Dopo il salvataggio il piano si riadatta.")
            o["livelli_settimana"] = weekday_sliders(agenda.weekday_levels(o), int(o["nuovi_al_giorno"]),
                                                     int(o["max_ripassi_al_giorno"]), float(o.get("fattore_ridotto", 0.5)), key="wl",
                                                     minutes=was["minuti_al_giorno"] if was["limita_per_tempo"] else None)
            o["fattore_ridotto"] = st.slider("Un giorno ridotto vale (frazione del carico normale)", 0.1, 0.9,
                                             float(o.get("fattore_ridotto", 0.5)), 0.05, format="%.2f")
        with t3:
            st.subheader("Algoritmo FSRS")
            c1, c2 = st.columns(2)
            o["ritenzione_desiderata"] = c1.slider("Ritenzione desiderata", 0.70, 0.97, float(o["ritenzione_desiderata"]), 0.01,
                                                   help="Probabilità di ricordare l'argomento al ripasso. Più alta = ripassi più frequenti.")
            o["intervallo_massimo"] = c2.number_input("Intervallo massimo (giorni)", 7, 3650, int(o["intervallo_massimo"]))
            o["fuzz"] = st.checkbox("Variazione casuale degli intervalli (fuzz)", o["fuzz"])
            st.subheader("Sessione")
            o["valutazione_automatica"] = st.checkbox("Applica automaticamente il tasto suggerito dal voto", o["valutazione_automatica"])
            o["nascondi_sbobina_nei_ripassi"] = st.checkbox("Nascondi la sbobina nei ripassi", o["nascondi_sbobina_nei_ripassi"])
        if st.form_submit_button("Salva", type="primary"):
            db.update_exam(con, ex["id"], name=name, exam_date=ed, profile=prof, options=o)
            save_and_adapt(ex["id"], "opzioni modificate")
    memory_box()
    calendar_editor(ex)
    with st.expander("Griglia di valutazione in uso"):
        p = evaluate.profile(RUBRIC, ex["profile"])
        st.markdown(f"**{p['nome']}** — scaletta attesa: {p['scaletta_attesa']}")
        st.dataframe(pd.DataFrame([{"Criterio": c["nome"], "Peso": c["peso"], "Descrizione": c["descrizione"]}
                                   for c in p["criteri"]]), hide_index=True, width="stretch")
        st.dataframe(pd.DataFrame(RUBRIC["voto"]["fasce"]).rename(columns={"da": "Da", "a": "A", "giudizio": "Giudizio",
                                                                          "descrizione": "Descrizione"}), hide_index=True, width="stretch")
        st.caption("Per modificare criteri, pesi, ancore e regole del voto apri rubric.json.")
    plan_management(ex)


def exam_estimates(ex) -> dict:
    """Costo stimato per preparare l'esame selezionato con ciascun modello."""
    if not ex:
        return {}
    chs = db.chapters(con, ex["id"])
    if not chs:
        return {}
    tok = estimate.exam_tokens(chs, ex["exam_date_d"], ex["options"])
    pr = usage.prices()
    return {"tokens": tok, "costi": {m: estimate.exam_cost(tok, m, pr) for m in pr}}


def fmt_cost(c) -> str:
    return f"≈ ${c[0]:.2f}–{c[1]:.2f}" if c else "prezzo n.d."


def save_and_adapt(eid: int, reason: str):
    r = adapt.adapt(con, eid, today(), reason)
    st.session_state["last_done"] = (f"Salvato. Piano riadattato: {r['nuovi_spostati']} argomenti nuovi e "
                                     f"{r['ripassi_spostati']} ripassi spostati secondo il calendario.")
    st.rerun()


def calendar_editor(ex):
    o = dict(ex["options"])
    special = dict(o.get("giorni_speciali") or {})
    st.subheader("Giorni speciali")
    st.caption("Date precise in cui sai già che studierai meno o per niente (festività, viaggi, tirocinio, altri esami). "
               "Prevalgono sul giorno della settimana. Ogni modifica riadatta subito piano e ripassi.")
    wl = agenda.weekday_levels(o)
    base = lambda d: wl.get(d.weekday(), "normale")
    hol_all = agenda.italian_holidays(today(), ex["exam_date_d"] or today() + timedelta(days=60))
    if iso := calendar_picker(today(), ex["exam_date_d"], base, special, key="opcal", holidays=hol_all):
        new = cycle_override(special, iso, base(date.fromisoformat(iso)))
        db.update_exam(con, ex["id"], options=dict(o, giorni_speciali=dict(sorted(new.items()))))
        save_and_adapt(ex["id"], "calendario")
    st.markdown("**Oppure aggiungi un intervallo**")
    c1, c2, c3 = st.columns([2, 1, 1])
    rng = c1.date_input("Giorno o intervallo", value=(), format="DD/MM/YYYY", key="sp_range")
    lv = c2.selectbox("Livello", ["riposo", "ridotto", "normale"], key="sp_lv")
    if c3.button("Aggiungi", disabled=not rng):
        d0 = rng[0]
        d1 = rng[1] if len(rng) > 1 else rng[0]
        for i in range((d1 - d0).days + 1):
            special[(d0 + timedelta(days=i)).isoformat()] = lv
        db.update_exam(con, ex["id"], options=dict(o, giorni_speciali=dict(sorted(special.items()))))
        save_and_adapt(ex["id"], "giorni speciali")
    if ex["exam_date_d"] and st.button(":material/add: Aggiungi le festività italiane fino all'esame (riposo)"):
        for d in agenda.italian_holidays(today(), ex["exam_date_d"]):
            special.setdefault(d, "riposo")
        db.update_exam(con, ex["id"], options=dict(o, giorni_speciali=dict(sorted(special.items()))))
        save_and_adapt(ex["id"], "festività")
    if special:
        hol = agenda.italian_holidays(min(date.fromisoformat(d) for d in special),
                                      max(date.fromisoformat(d) for d in special))
        df = pd.DataFrame([{"Data": date.fromisoformat(d), "Giorno": WEEKDAYS[date.fromisoformat(d).weekday()],
                            "Livello": v, "Festività": hol.get(d, ""), "Elimina": False} for d, v in special.items()])
        ed = st.data_editor(df, hide_index=True, width="stretch", key="sp_ed", disabled=["Data", "Giorno", "Festività"],
                            column_config={"Data": st.column_config.DateColumn(format="DD/MM/YYYY"),
                                           "Livello": st.column_config.SelectboxColumn(options=list(agenda.LEVELS))})
        if st.button("Salva giorni speciali"):
            new = {r["Data"].isoformat() if hasattr(r["Data"], "isoformat") else str(r["Data"])[:10]: r["Livello"]
                   for _, r in ed.iterrows() if not r["Elimina"]}
            db.update_exam(con, ex["id"], options=dict(o, giorni_speciali=dict(sorted(new.items()))))
            save_and_adapt(ex["id"], "giorni speciali")


def page_deepseek(ex=None):
    head("Modello e aggiornamenti DeepSeek")
    cm = deepseek.current_model()
    est = exam_estimates(ex)
    costs = est.get("costi", {})
    st.subheader("Modello in uso")
    options = list(deepseek.KNOWN_MODELS)
    for m in st.session_state.get("api_models", []):
        if m not in options:
            options.append(m)
    if cm not in options:
        options.append(cm)
    sel = st.selectbox("Modello per valutazioni, divisione in argomenti e piano di studio", options,
                       index=options.index(cm), key="model_sel",
                       format_func=lambda m: f"{m} — {deepseek.KNOWN_MODELS.get(m, 'disponibile per la tua chiave')}"
                       + (f" · esame intero {fmt_cost(costs.get(m) or estimate.exam_cost(est['tokens'], m))}" if est else ""))
    c1, c2, c3 = st.columns(3)
    if c1.button("Usa questo modello", type="primary", disabled=sel == cm):
        deepseek.set_model(sel)
        st.session_state.pop("model_check", None)
        st.rerun()
    if c2.button("Verifica quale modello risponde", disabled=not has_key()):
        try:
            st.session_state["model_check"] = deepseek.check_model()
        except Exception as e:
            st.session_state["model_check"] = f"errore: {e}"
    if c3.button("Elenca i modelli della mia chiave", disabled=not has_key()):
        try:
            st.session_state["api_models"] = deepseek.list_api_models()
        except Exception as e:
            st.error(f"Impossibile leggere l'elenco: {e}")
        st.rerun()
    if mc := st.session_state.get("model_check"):
        if deepseek.is_v41_flash(mc):
            st.success(f"L'API risponde con `{mc}`: è DeepSeek V4.1 Flash.")
        else:
            st.warning(f"L'API risponde con `{mc}`.")
    if st.session_state.get("api_models"):
        st.caption("Modelli disponibili per la tua chiave: " + ", ".join(f"`{m}`" for m in st.session_state["api_models"]))
    st.caption("`deepseek-flash` punta sempre all'ultimo aggiornamento di V4.1 Flash (oggi 1214): DeepSeek "
               "non offre nomi per bloccare una versione datata, quindi ricevi gli aggiornamenti automaticamente. "
               "Ogni valutazione salva il modello che ha risposto.")

    st.subheader(f"Costo stimato per preparare l'esame" + (f" «{ex['name']}»" if ex else ""))
    if not est:
        st.caption("Crea un esame con le sbobine per vedere la stima.")
    else:
        t = est["tokens"]
        rows_ = []
        for m in dict.fromkeys(list(deepseek.KNOWN_MODELS) + list(costs)):
            c = costs.get(m) or estimate.exam_cost(t, m)
            rows_.append({"Modello": m, "Descrizione": deepseek.KNOWN_MODELS.get(m, ""),
                          "Fuori punta $": round(c[0], 2) if c else None, "Di punta $": round(c[1], 2) if c else None,
                          "In uso": m == cm})
        st.dataframe(pd.DataFrame(rows_), hide_index=True, width="stretch",
                     column_config={"In uso": st.column_config.CheckboxColumn()})
        st.caption(
            f"Circa {t['valutazioni']} valutazioni fino all'esame (prima ripetizione + ripassi FSRS + 20% di margine)"
            + (f" e {t['checkpoint']['chiamate']} checkpoint in «Leggi» (compresi nel totale: ${ck[0]:.2f}–{ck[1]:.2f} con il modello in uso)"
               if t["checkpoint"]["chiamate"] and (ck := estimate.exam_cost(t["checkpoint"], cm)) else "") + ", "
            f"{(t['cache_hit'] + t['cache_miss']) / 1e6:.2f} M token di input e {t['output'] / 1e6:.2f} M di output"
            + (" (output calibrato sulle tue valutazioni reali)" if t["output_misurato"] else "") + ". "
            "Prezzi dal listino ufficiale https://api-docs.deepseek.com/quick_start/pricing (modificabili in «Consumo token»). "
            "Fuori punta costa la metà: in Italia d'inverno la punta è lun-ven 02-05 e 07-11.")

    st.subheader("Release dei modelli")
    st.dataframe(pd.DataFrame(updates.RELEASES).rename(columns={"data": "Data", "titolo": "Release", "modello": "Nome API",
                                                                "nota": "Novità"}), hide_index=True, width="stretch")
    st.subheader("Changelog ufficiale")
    if st.button(":material/refresh: Controlla aggiornamenti sul sito DeepSeek"):
        try:
            updates.fetch_changelog()
        except Exception as e:
            st.error(str(e))
    cl = updates.cached_changelog()
    if cl:
        st.caption(f"Scaricato il {cl['scaricato'].replace('T', ' alle ')} da {cl['fonte']}")
        with st.container(height=450):
            st.markdown(cl["testo"])
    else:
        st.caption(f"Premi il pulsante per scaricare l'ultima versione di {updates.CHANGELOG_URL}")


def page_tokens():
    head("Consumo token DeepSeek")
    data = usage.rows()
    if not data:
        st.info("Nessuna chiamata a DeepSeek registrata finora.")
    else:
        df = pd.DataFrame(data)
        df["ts"] = pd.to_datetime(df["ts"])
        df["giorno"] = df["ts"].dt.date
        df["totale"] = df["prompt_tokens"] + df["completion_tokens"]
        now = pd.Timestamp.now()
        periods = {"Oggi": df[df["giorno"] == now.date()], "Ultimi 7 giorni": df[df["ts"] >= now - pd.Timedelta(days=7)],
                   "Ultimi 30 giorni": df[df["ts"] >= now - pd.Timedelta(days=30)], "Totale": df}
        cols = st.columns(4)
        for col, (lbl, d) in zip(cols, periods.items()):
            c = d["cost_usd"].dropna().sum()
            n = int(d["totale"].sum())
            col.metric(f"{lbl} (token)", f"{n / 1e6:.2f} mln".replace(".", ",") if n >= 1e6 else f"{n:,}".replace(",", "."),
                       f"≈ ${c:.4f} · {len(d)} chiamate", delta_color="off", delta_arrow="off")
        st.subheader("Token al giorno")
        daily = df.groupby("giorno")[["cache_hit_tokens", "cache_miss_tokens", "completion_tokens"]].sum().reset_index()
        daily = daily.rename(columns={"cache_hit_tokens": "input (cache)", "cache_miss_tokens": "input", "completion_tokens": "output"})
        daily["giorno"] = pd.to_datetime(daily["giorno"])
        import altair as alt
        st.altair_chart(alt.Chart(daily.melt("giorno", var_name="tipo", value_name="token")).mark_bar().encode(
            x=alt.X("yearmonthdate(giorno):O", title=None, axis=alt.Axis(format="%d/%m", labelAngle=0)), y=alt.Y("token:Q", title=None),
            color=alt.Color("tipo:N", title=None, legend=alt.Legend(orient="top")),
            tooltip=[alt.Tooltip("giorno:T", format="%d/%m/%Y"), "tipo:N", alt.Tooltip("token:Q", format=",")]).properties(height=240), width="stretch")
        a, b = st.columns(2)
        agg = {"chiamate": ("id", "count"), "token": ("totale", "sum"), "costo $": ("cost_usd", "sum")}
        with a:
            st.subheader("Per attività")
            st.dataframe(df.groupby("purpose").agg(**agg).reset_index().rename(columns={"purpose": "Attività"}),
                         hide_index=True, width="stretch")
        with b:
            st.subheader("Per modello")
            st.dataframe(df.groupby("model").agg(**agg).reset_index().rename(columns={"model": "Modello"}),
                         hide_index=True, width="stretch")
        ev = df[df["purpose"] == "valutazione"]
        if len(ev):
            st.caption(f"Una valutazione costa in media {ev['totale'].mean():,.0f} token ≈ ${ev['cost_usd'].mean():.4f}.".replace(",", "."))
        st.subheader("Ultime chiamate")
        last = df.sort_values("ts", ascending=False).head(50)
        st.dataframe(last[["ts", "purpose", "detail", "model", "prompt_tokens", "cache_hit_tokens", "completion_tokens",
                           "reasoning_tokens", "peak", "cost_usd"]].rename(columns={
            "ts": "Ora", "purpose": "Attività", "detail": "Dettaglio", "model": "Modello", "prompt_tokens": "Input",
            "cache_hit_tokens": "di cui cache", "completion_tokens": "Output", "reasoning_tokens": "di cui ragionamento",
            "peak": "Punta", "cost_usd": "Costo $"}), hide_index=True, width="stretch",
            column_config={"Punta": st.column_config.CheckboxColumn(), "Costo $": st.column_config.NumberColumn(format="%.5f")})
        with st.expander(":material/delete: Azzera il registro dei consumi"):
            if st.checkbox("Confermo", key="clr_usage") and st.button("Azzera"):
                usage.clear()
                st.rerun()
    with st.expander("Prezzi usati per la stima ($ per 1M token, tariffa di punta)"):
        st.caption("Dal listino ufficiale DeepSeek di dicembre 2026. Fuori dalla fascia di punta (lun-ven 01-04 e 06-10 UTC, "
                   "cioè 02-05 e 07-11 in Italia d'inverno) il costo è la metà. Il costo reale lo trovi su platform.deepseek.com.")
        pr = usage.prices()
        dfp = pd.DataFrame([{"Modello": k, **v} for k, v in pr.items()]).rename(
            columns={"cache_hit": "Input (cache)", "cache_miss": "Input", "output": "Output"})
        ed = st.data_editor(dfp, hide_index=True, num_rows="dynamic", width="stretch", key="prices_ed")
        if st.button("Salva prezzi"):
            usage.save_prices({r["Modello"]: {"cache_hit": float(r["Input (cache)"] or 0), "cache_miss": float(r["Input"] or 0),
                                              "output": float(r["Output"] or 0)} for _, r in ed.iterrows() if r["Modello"]})
            st.success("Prezzi salvati (valgono per le prossime chiamate).")


# ================================================================ info argomento (come "Info carta" di Anki)
def fmt_secs(s) -> str:
    if not s:
        return "—"
    m = s / 60
    return f"{m:.0f} min" if m >= 1 else f"{s:.0f} s"


@st.dialog("Info argomento", width="large")
def card_info_dialog(cid: int):
    card_info(cid)


def card_info(cid: int):
    import altair as alt
    ch = db.chapter(con, cid)
    ex = db.exam(con, ch["exam_id"])
    log = db.revlog(con, cid)
    s = cardinfo.summary(ch, log, today())
    st.markdown(f"### {ch['title']}")
    c = st.columns(4)
    c[0].metric("Stato", s["stato"])
    c[1].metric("Prossimo ripasso", fmt_date(s["prossimo"]))
    c[2].metric("Intervallo", srs.fmt_interval(s["intervallo"]) if s["intervallo"] is not None else "—")
    c[3].metric("Ricordo stimato oggi", f"{s['ricordo'] * 100:.0f}%" if s["ricordo"] is not None else "—")
    c = st.columns(4)
    c[0].metric("Stabilità", f"{s['stabilita']:.1f} g" if s["stabilita"] else "—",
                help="Giorni dopo cui la probabilità di ricordo scende al 90% (FSRS)")
    c[1].metric("Difficoltà", f"{s['difficolta']:.0f}%" if s["difficolta"] is not None else "—")
    c[2].metric("Review", s["review"])
    c[3].metric("Dimenticato", s["dimenticato"])
    c = st.columns(4)
    c[0].metric("Voto medio", f"{s['voto_medio']:.1f}/30" if s["voto_medio"] else "—")
    c[1].metric("Tempo medio", fmt_secs(s["tempo_medio_s"]))
    c[2].metric("Tempo totale", fmt_secs(s["tempo_totale_s"]))
    c[3].metric("Studio iniziale previsto", fmt_date(ch["planned_date"]))
    st.caption(f"Aggiunto il {fmt_date(s['aggiunto'])} · prima review {fmt_date(s['prima_review'])} · "
               f"ultima review {fmt_date(s['ultima_review'])} · {page_label(ch)}{planner.words(ch['text'])} parole")
    if not log:
        st.info("Nessuna review ancora: la curva di memoria compare dopo la prima ripetizione valutata.")
        return
    until = None
    if ex["exam_date_d"]:
        until = max(ex["exam_date_d"], today())
    curve = pd.DataFrame(cardinfo.memory_curve(log, today(), until))
    if not curve.empty:
        st.markdown("**Curva di memoria** (probabilità di ricordare l'argomento nel tempo)")
        curve["giorno"] = pd.to_datetime(curve["giorno"])
        line = alt.Chart(curve).mark_line().encode(
            x=alt.X("giorno:T", title=None), y=alt.Y("ricordo:Q", title="ricordo %", scale=alt.Scale(domain=[0, 100])),
            detail="tratto:N", tooltip=[alt.Tooltip("giorno:T"), alt.Tooltip("ricordo:Q", format=".0f")])
        pts = pd.DataFrame([{"giorno": pd.Timestamp(r["day"]), "tasto": srs.RATINGS[r["rating"]],
                             "ricordo": (r["retrievability"] or 1) * 100, "voto": r["voto"]} for r in log])
        dots = alt.Chart(pts).mark_point(filled=True, size=90).encode(
            x="giorno:T", y="ricordo:Q", color=alt.Color("tasto:N", title="Tasto",
                                                       scale=alt.Scale(domain=list(srs.RATINGS.values()),
                                                                       range=["#d62728", "#ff7f0e", "#2ca02c", "#1f77b4"])),
            tooltip=["giorno:T", "tasto:N", alt.Tooltip("ricordo:Q", title="ricordo prima della review", format=".0f"), "voto:Q"])
        rules = [{"giorno": pd.Timestamp(today()), "cosa": "oggi"}]
        if ex["exam_date_d"]:
            rules.append({"giorno": pd.Timestamp(ex["exam_date_d"]), "cosa": "esame"})
        rl = alt.Chart(pd.DataFrame(rules)).mark_rule(strokeDash=[4, 3], color="gray").encode(x="giorno:T", tooltip=["cosa:N"])
        ret = alt.Chart(pd.DataFrame([{"r": float(ex["options"]["ritenzione_desiderata"]) * 100}])).mark_rule(
            color="lightgray").encode(y="r:Q")
        st.altair_chart((line + dots + rl + ret).properties(height=260), width="stretch")
        st.caption("Ogni review riporta il ricordo vicino al 100%; poi scende tanto più lentamente quanto più è alta la "
                   "stabilità. Linea grigia orizzontale: ritenzione desiderata.")
    voti = [r for r in log if r["voto"] is not None]
    if voti:
        st.markdown("**Voti delle ripetizioni**")
        vd = pd.DataFrame([{"giorno": pd.Timestamp(r["day"]), "voto": r["voto"]} for r in voti])
        st.altair_chart(alt.Chart(vd).mark_line(point=True).encode(
            x=alt.X("giorno:T", title=None), y=alt.Y("voto:Q", scale=alt.Scale(domain=[0, 31]), title="/30")
        ).properties(height=160), width="stretch")
    st.markdown("**Tutte le review**")
    st.dataframe(pd.DataFrame([{
        "Data": fmt_date(r["day"]), "Tipo": r["kind"], "Tasto": srs.RATINGS[r["rating"]],
        "Intervallo": srs.fmt_interval(r["scheduled_days"]) if r["scheduled_days"] is not None else "—",
        "Stabilità": f"{r['stability']:.1f} g" if r["stability"] else "—",
        "Difficoltà": f"{cardinfo.difficulty_pct(r['difficulty']):.0f}%" if r["difficulty"] else "—",
        "Ricordo prima": f"{r['retrievability'] * 100:.0f}%" if r["retrievability"] is not None else "—",
        "Voto": f"{r['voto']}/30" if r["voto"] is not None else "—",
        "Punteggio": f"{r['score']:.0f}" if r["score"] is not None else "—",
        "Durata": fmt_secs(r["duration_s"])} for r in reversed(log)]), hide_index=True, width="stretch")


# ================================================================ simulatore FSRS (come in Anki)
def sim_chart(df: pd.DataFrame, tip: pd.DataFrame, col: str, title: str):
    """Curve delle simulazioni; ovunque si passi il cursore, linea verticale e riquadro del giorno più vicino (come Anki)."""
    import altair as alt
    tip = tip.assign(giorno=pd.to_datetime(tip["giorno"]))
    # bande invisibili larghe un giorno: portano selezione e riquadro (con nearest=True Vega mostrerebbe «undefined»)
    tip = tip.assign(da=tip["giorno"] - pd.Timedelta(hours=12), a=tip["giorno"] + pd.Timedelta(hours=12))
    near = alt.selection_point(name=f"vicino_{col}", on="pointerover", clear="pointerout", fields=["giorno"], empty=False)
    x = alt.X("giorno:T", title=None, axis=alt.Axis(format="%d/%m"))
    base = alt.Chart(df).encode(x=x, y=alt.Y(f"{col}:Q", title=title),
                                color=alt.Color("simulazione:N", sort=None, legend=alt.Legend(orient="bottom", columns=1, title=None,
                                                                                             labelLimit=600)))
    names = tip.attrs.get("titoli") or {}
    band = alt.Chart(tip).mark_rect(opacity=0).encode(
        x="da:T", x2="a:T",
        tooltip=[alt.Tooltip(f"{c}:N", title=names.get(c, c)) for c in tip.columns if c not in ("giorno", "da", "a")]).add_params(near)
    rule = alt.Chart(tip).mark_rule(color="gray").encode(x=x, opacity=alt.condition(near, alt.value(0.7), alt.value(0)))
    dots = base.mark_point(filled=True, size=70).encode(opacity=alt.condition(near, alt.value(1), alt.value(0)))
    return (base.mark_line(interpolate="monotone") + rule + dots + band).properties(height=300)


def page_simulator(ex):
    head("Simulatore FSRS")
    if msg := st.session_state.pop("last_done", None):
        st.success(msg)
    st.caption("Come il simulatore FSRS di Anki: prevede giorno per giorno le review future, il tempo e quanti "
               "argomenti ricorderai, con lo stesso algoritmo dell'app. Parte dal piano che stai seguendo: puoi provare "
               "altre ore al giorno e confrontare le simulazioni. Non cambia nulla finché non lo scegli tu.")
    o = ex["options"]
    chs = [c for c in db.chapters(con, ex["id"]) if not c["suspended"]]
    exam = ex["exam_date_d"]
    to_exam = max((exam - today()).days, 1) if exam else 60
    now = ritmo.pace(o)
    joint = bool(o.get("combinato") and multi.combined(con, today()))
    using = "piano combinato" if joint else fmt_hours(now["minuti_al_giorno"]) + " al giorno" if now["limita_per_tempo"] else f"{now['nuovi_al_giorno']} argomenti nuovi al giorno"
    how = st.segmented_control("Che cosa simulare", ["Il piano in uso", "Altre ore al giorno"], default="Il piano in uso", required=True, key=f"sim_how{ex['id']}")
    other = how == "Altre ore al giorno"
    st.caption(f"Distribuisce di nuovo gli argomenti con «{EVEN}», guardando quanto sono lunghi." if other else
               f"Le date sono quelle di «Piano» ({using}), comprese quelle spostate a mano.")
    with st.form("sim"):
        if other:
            c1, c2 = st.columns(2)
            hours = c1.number_input("Ore di studio in un giorno normale", 0.5, 15.0, now["minuti_al_giorno"] / 60, 0.5, format="%.4g", help=HOURS_HELP)
            cap = c2.number_input("Massimo di argomenti nuovi al giorno (facoltativo)", 1, 50, None, placeholder="nessun limite")
        c1, c2, c3 = st.columns(3)
        days = c1.number_input("Giorni da simulare", 1, 3650, to_exam, help="Di default fino al giorno dell'esame")
        extra = c2.number_input("Argomenti nuovi in più da simulare", 0, 500, 0,
                                help="Oltre a quelli già presenti nell'esame (es. sbobine che devi ancora caricare)")
        maxrev = c3.number_input("Ripassi massimi al giorno", 1, 500, int(o["max_ripassi_al_giorno"]))
        c1, c2 = st.columns(2)
        ret = c1.slider("Ritenzione desiderata", 0.70, 0.99, float(o["ritenzione_desiderata"]), 0.01)
        maxiv = c2.number_input("Intervallo massimo (giorni)", 1, 36500, int(o["intervallo_massimo"]))
        c1, c2 = st.columns(2)
        use_cal = c1.checkbox("Rispetta il calendario (giorni ridotti e di riposo)", True)
        stop_exam = c2.checkbox("Nessun ripasso dopo l'esame (come l'app)", bool(exam), disabled=not exam)
        go = st.form_submit_button("Simula", type="primary")
    log = db.revlog(con, exam_id=ex["id"])
    fp, rp = simulate.rating_probs(log)
    avg_new = sum(planner.est_minutes(c["text"]) for c in chs) / len(chs) if chs else 20
    avg_rev = sum(planner.review_minutes(c["text"]) for c in chs) / len(chs) if chs else 8
    avg_pag = sum(planner.page_count(c) for c in chs) / len(chs) if chs else 5
    if go:
        from fsrs import Card
        pace = ritmo.balanced(round(hours * 60), o, cap) if other else None
        more = [{"id": -i, "minuti": avg_new} for i in range(1, int(extra) + 1)]
        dates = ritmo.sim_dates(chs, more, today(), exam, o, pace, use_cal)
        cards = [simulate.SimCard(c["id"], Card.from_json(c["card_json"]),
                                  date.fromisoformat(c["due"]) if c["due"] else today(),
                                  planner.est_minutes(c["text"]), planner.review_minutes(c["text"]), planner.page_count(c), c["priority"])
                 for c in chs if c["card_json"]]
        cards += [simulate.SimCard(c["id"], None, None, planner.est_minutes(c["text"]), planner.review_minutes(c["text"]),
                                   planner.page_count(c), c["priority"], dates.get(c["id"]))
                  for c in chs if not c["card_json"]]
        cards += [simulate.SimCard(m["id"], None, None, avg_new, avg_rev, avg_pag, planned=dates[m["id"]]) for m in more]
        with st.spinner("Simulo…"):
            rows = simulate.run(cards, today(), int(days), o, 0, int(maxrev), ret, int(maxiv), use_cal, runs=24,
                                first_probs=fp, recall_probs=rp, exam=exam if stop_exam else None)
        sims = st.session_state.setdefault("sims", [])
        what = f"{planner.fmt_num(hours)} h al giorno" + (f", max {cap} nuovi" if cap else "") if other else f"piano in uso ({using})"
        k = sum(s.get("eid") == ex["id"] for s in sims) + 1
        label = f"#{k}: {what} · max {maxrev} ripassi · ritenzione {ret:.2f}" + (f" · {extra} argomenti in più" if extra else "")
        sims.append({"label": label, "eid": ex["id"], "ritmo": pace, "rows": rows, "summary": simulate.summary(rows, len(cards)),
                     "params": {"max_ripassi_al_giorno": int(maxrev),
                                "ritenzione_desiderata": float(ret), "intervallo_massimo": int(maxiv)}})
    sims = [s for s in st.session_state.get("sims", []) if s.get("eid") == ex["id"]]   # solo quelle di questo esame
    if not sims:
        st.info("Imposta i parametri e premi «Simula».")
        return
    last = sims[-1]["summary"]
    peaks = [max(s["rows"], key=lambda r: r["minuti"]) for s in sims]
    c = st.columns(5)
    c[0].metric("Picco al giorno", fmt_min(peaks[-1]["minuti"]), f"il {peaks[-1]['giorno'].strftime('%d/%m')}", delta_color="off", delta_arrow="off",
                help=f"Il giorno più pesante: {planner.fmt_num(peaks[-1]['p_nuove'] + peaks[-1]['p_ripasso'])} pagine, nuove e di ripasso")
    c[1].metric("Tempo totale", f"{last['minuti_totali'] / 60:.0f} h")
    c[2].metric("Tempo al giorno", fmt_min(last["minuti_medi"]), help="Media nei giorni di studio")
    c[3].metric("Pagine al giorno", planner.fmt_num(last["pagine_medie"]),
                help=f"Media nei giorni di studio, nuove e di ripasso. In tutto {last['pagine_totali']:.0f} pagine")
    c[4].metric("Ricordati alla fine", f"{last['ritenzione_finale'] * 100:.0f}%",
                help="Probabilità media di ricordare ogni argomento nell'ultimo giorno simulato")
    df = pd.concat([pd.DataFrame(s["rows"]).assign(simulazione=s["label"]) for s in sims])
    df["giorno"] = pd.to_datetime(df["giorno"])
    df["review"] = df["ripassi"] + df["nuovi"]
    df["pagine"] = df["p_nuove"] + df["p_ripasso"]
    df["ore"] = df["minuti"] / 60
    t2, t4, t1, t3 = st.tabs(["Tempo", "Pagine", "Review", "Memorizzati"])
    titles, hover = simulate.hover_rows(sims, today())
    tips = {}
    for k, v in hover.items():
        tips[k] = pd.DataFrame(v)
        tips[k].attrs["titoli"] = titles
    for tab, col, title in ((t1, "review", "review al giorno"), (t4, "pagine", "pagine al giorno"), (t2, "ore", "ore al giorno"),
                            (t3, "memorizzati", "argomenti memorizzati")):
        with tab:
            st.altair_chart(sim_chart(df, tips["minuti" if col == "ore" else col], col, title), width="stretch")
    st.caption("Passa il cursore sul grafico per vedere le statistiche di quel giorno.")
    st.caption("Memorizzati = somma delle probabilità di ricordo degli argomenti già studiati (come la curva «Memorized» "
               "di Anki). Esiti dei ripassi estratti a caso secondo la memoria prevista da FSRS"
               + (" e le proporzioni dei tuoi tasti." if len(log) >= 5 else " (proporzioni tipiche dei tasti finché non hai almeno 5 review).")
               + " Media di 24 simulazioni.")
    st.dataframe(pd.DataFrame([{"Simulazione": s["label"], "Review": round(s["summary"]["review_totali"]),
                                "Ore totali": round(s["summary"]["minuti_totali"] / 60, 1),
                                "Tempo al giorno, media": fmt_min(s["summary"]["minuti_medi"]),
                                "Giorno più pesante": f"{w['giorno'].strftime('%d/%m')}: {fmt_min(w['minuti'])}",
                                "Pagine/giorno di studio": round(s["summary"]["pagine_medie"], 1),
                                "Ricordati alla fine": f"{s['summary']['ritenzione_finale'] * 100:.0f}%"} for s, w in zip(sims, peaks)]),
                 hide_index=True, width="stretch")
    c1, c2 = st.columns(2)
    if c1.button("Svuota il confronto"):
        st.session_state["sims"] = [s for s in st.session_state["sims"] if s.get("eid") != ex["id"]]
        st.rerun()
    if c2.button("Usa i parametri dell'ultima simulazione come opzioni dell'esame",
                 help="Imposta ripassi massimi, ritenzione e intervallo massimo. Se hai simulato altre ore al giorno, sposta anche le date "
                      "degli argomenti mai studiati; altrimenti le date del piano restano come sono."):
        pace = None if joint else sims[-1]["ritmo"]         # nel piano combinato le ore si regolano in «Tutti gli esami»
        if pace:
            r = adapt.set_pace(con, ex["id"], pace | sims[-1]["params"], today())
            st.session_state["last_done"] = "Opzioni aggiornate." + moved_text(r) + " In «Piano» puoi tornare a quello di prima."
        else:
            db.update_exam(con, ex["id"], options=dict(o, **sims[-1]["params"]))
            st.session_state["last_done"] = ("Opzioni aggiornate. Le ore si regolano in «Tutti gli esami», perché segui un piano combinato."
                                             if sims[-1]["ritmo"] else "Opzioni aggiornate. Le date del piano non cambiano.")
        st.rerun()


# ======================================================================== simulazione d'esame orale
def page_oral(ex):
    head("Simulazione d'esame")
    if msg := st.session_state.pop("last_done", None):
        st.success(msg)
    by = {c["id"]: c for c in db.chapters(con, ex["id"])}
    past = db.orals(con, ex["id"])
    cur = next((o for o in past if o["status"] == "in corso"), None)
    if cur:
        oral_run(ex, cur, by)
        return
    done = [o for o in past if o["status"] == "finita"]
    show = st.session_state.get("oral_id")
    if last := next((o for o in done if o["id"] == show), None):
        oral_result(ex, last, by)
        if st.button(":material/school: Nuova simulazione", type="primary"):
            st.session_state.pop("oral_id", None)
            st.rerun()
    else:
        oral_start(ex, by, past)
    oral_history(done)


def oral_start(ex, by: dict, past: list[dict]):
    st.markdown("Come all'orale: il commissario **estrae gli argomenti a sorpresa**, tu rispondi a voce, lui fa **domande di "
                "approfondimento** su quello che hai detto. I giudizi arrivano solo alla fine, con un **voto unico**.")
    chs = [c for c in by.values() if not c["suspended"] and not reader.nothing_left(con, c)]
    studied = [c for c in chs if c["due"]]
    if not chs:
        st.info("Nessun argomento in questo esame.")
        return
    every = st.checkbox("Estrai anche capitoli che non ho ancora studiato", len(studied) < 3, key=f"or_all{ex['id']}",
                        help=f"Studiati finora: {len(studied)} su {len(chs)}.")
    groups, saved = oral.by_subject(chs), ex["options"].get("simulazione") or {}
    many = len(groups) > 1
    if many:
        st.markdown("**Quante domande per ciascuna materia?** Con 0 argomenti la materia non esce.")
    want, follow, short = {}, {}, []
    for k, ((subj, cs), dflt) in enumerate(zip(groups.items(), oral.default_counts(list(groups)))):
        old = saved.get(subj) or {}
        cols = st.columns([2, 1, 1], vertical_alignment="center") if many else [None, *st.columns(2)]
        avail = len(cs) if every else sum(1 for c in cs if c["due"])
        if many:
            cols[0].markdown(f"**{subj or 'Altri argomenti'}**  \n{avail} capitoli da cui estrarre")
        want[subj] = int(cols[1].number_input("Argomenti da estrarre", 0 if many else 1, 6,
                                              min(old.get("argomenti", dflt), 6), key=f"or_n{ex['id']}_{k}"))
        follow[subj] = int(cols[2].number_input("Approfondimenti", 0, 4, old.get("approfondimenti", 2),
                                                key=f"or_f{ex['id']}_{k}", help="Domande che il commissario fa su ogni argomento, dopo la tua esposizione"))
        if want[subj] > avail:
            short.append(f"{subj or 'capitoli'}: {avail}")
    tot, quests = sum(want.values()), sum(n * (1 + follow[m]) for m, n in want.items())
    if tot:
        st.markdown(f"In tutto: **{tot} {'argomento' if tot == 1 else 'argomenti'}, {quests} domande**.")
    else:
        st.warning("Scegli almeno un argomento.")
    if short:
        st.warning(f"Capitoli disponibili insufficienti ({', '.join(short)}): riduci gli argomenti"
                   + ("." if every else " o spunta la casella qui sopra."))
    st.caption("Escono più spesso i capitoli ad alta priorità, con voti bassi, che stai dimenticando o più chiesti all'esame. Puoi fermarti e "
               "riprendere quando vuoi: ogni risposta viene salvata.")
    with st.container(key="vetro_voce", border=True):
        voice_picker(ex, "inizio")
    if not has_key():
        st.warning("Serve la chiave DeepSeek.")
    if st.button(":material/casino: Inizia l'esame", type="primary", disabled=not tot or bool(short) or not has_key()):
        recent = {t["cid"] for o in past[:1] for t in o["state"]["argomenti"]}
        drawn, cnt = [], asked.counts(con, ex["id"])
        for subj, cs in groups.items():
            pool = [dict(c, chiesto=cnt.get(c["id"], 0)) for c in cs if every or c["due"]]
            recalls = {c["id"]: srs.retrievability(c["card_json"], today(), ex["options"]) for c in pool}
            drawn += oral.draw(pool, want[subj], recalls, recent)
        choice = {m: {"argomenti": want[m], "approfondimenti": follow[m]} for m in groups}
        db.update_exam(con, ex["id"], options=dict(ex["options"], simulazione={**saved, **choice}))
        db.add_oral(con, ex["id"], oral.new_state(drawn, follow))
        st.rerun()


def voice_picker(ex: dict, where: str):
    """Chi legge le domande: la scelta vale per tutte le simulazioni di questo esame."""
    voices, now_ = voce.available(), voce.chosen(ex["options"])
    c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
    pick = c1.selectbox("Voce del commissario", voices, voices.index(now_), format_func=voce.LABELS.get, key=f"vc_{where}{ex['id']}_{len(voices)}")
    if pick != now_:
        db.update_exam(con, ex["id"], options=dict(ex["options"], voce_commissario=pick))
        st.rerun()
    if c2.button(":material/volume_up: Prova", key=f"vp_{where}", disabled=pick == "no", width="stretch"):
        with st.spinner("Preparo la voce…"):
            path = voce.read(["Buongiorno, si accomodi. Mi parli dell'ictus ischemico: quali sono i criteri per la trombolisi?"], pick)
        if path:
            st.audio(str(path), autoplay=True)
        else:
            st.warning("Questa voce non funziona su questo computer: scegline un'altra.")
    if not voce.natural_ready():
        st.caption("La voce naturale (Kokoro) si scarica una volta sola, circa 500 MB, e poi funziona senza Internet.")
        if st.button(":material/download: Scarica la voce naturale", key=f"vd_{where}"):
            bar = st.progress(0.0, "Preparo i componenti…")
            try:
                voce.install(lambda f, t: bar.progress(min(f, 1.0), t))
            except Exception as e:
                st.error(f"Download non riuscito: {e}")
            else:
                db.update_exam(con, ex["id"], options=dict(ex["options"], voce_commissario="nicola"))
                st.rerun()


def ask_aloud(ex: dict, state: dict, i: int, j: int):
    """Legge la domanda j dell'argomento i e intanto prepara le prossime già note."""
    voice = voce.chosen(ex["options"])
    if voice == "no":
        return
    todo = [t["turni"][n]["domanda"] for k, t in enumerate(state["argomenti"]) for n in range(len(t["turni"]))
            if (k, n) >= (i, j) and t["turni"][n]["risposta"] is None]
    with st.spinner("Il commissario prende la parola…"):
        path = voce.read(todo, voice) or (voce.read(todo, "computer") if voice != "computer" and voce.computer_voice() else None)
    if path:
        st.audio(str(path), autoplay=True)
    else:
        st.caption("La voce non è disponibile: leggi la domanda qui sopra.")


def oral_run(ex, o: dict, by: dict):
    ss, state, oid = st.session_state, o["state"], o["id"]
    gone = [t for t in state["argomenti"] if t["cid"] not in by]
    if gone:                                     # capitolo eliminato nel frattempo
        state["argomenti"] = [t for t in state["argomenti"] if t["cid"] in by]
        db.update_oral(con, oid, state, **({} if state["argomenti"] else {"status": "interrotta"}))
        st.rerun()
    step, i, j = oral.phase(state)
    tot = len(state["argomenti"])
    err = ss.get("oral_err")
    if step == "rispondi":
        t = state["argomenti"][i]
        st.progress((i + j / len(t["turni"])) / tot, f"Argomento {i + 1} di {tot}"
                    + (f" · approfondimento {j} di {len(t['turni']) - 1}" if j else ""))
        with st.container(border=True):
            st.markdown(f"### {t['turni'][j]['domanda']}")
            ask_aloud(ex, state, i, j)
        key = f"o{oid}_{i}_{j}"
        audio = audio_answer(key, "Premi il microfono, rispondi, poi premi stop")
        c1, c2 = st.columns([1, 1])
        if c1.button("Consegna la risposta", type="primary", disabled=not audio, key=f"go{key}"):
            with st.spinner("Trascrivo la risposta…"):
                try:
                    path = save_audio(audio, key)
                    tr = transcribe(path)
                except Exception as e:
                    st.error(f"Trascrizione non riuscita: {e}")
                    tr = None
            if tr and tr.words:
                t["turni"][j]["risposta"] = oral.answer_of(tr, path)
                db.update_oral(con, oid, state)
                st.rerun()
            elif tr:
                st.warning("Nessun parlato riconosciuto: riprova.")
        if c2.button("Non so rispondere", key=f"skip{key}"):
            t["turni"][j]["risposta"] = {"saltata": True}
            db.update_oral(con, oid, state)
            st.rerun()
    elif step == "domande":
        t = state["argomenti"][i]
        st.progress(i / tot, f"Argomento {i + 1} di {tot}")
        if not err:
            with st.spinner("Il commissario prepara la prossima domanda…"):
                try:
                    text, rules = reader.study_text(con, by[t["cid"]])
                    qs = oral.follow_ups(t["titolo"], text, t["turni"], oral.follow_count(state, t),
                                         ex["profile"], t.get("materia") or ex["name"], RUBRIC,
                                         notes=asked.notes(asked.listing(con, ex["id"], t["cid"])) + rules)
                    t["turni"] += [{"domanda": q, "risposta": None} for q in qs]
                    t["chieste"] = True
                    db.update_oral(con, oid, state)
                except Exception as e:
                    ss["oral_err"] = deepseek.explain_error(e)
            st.rerun()
        st.error(f"Non riesco a preparare le domande: {err} La tua risposta è salvata.")
        c1, c2 = st.columns(2)
        if c1.button("Riprova", type="primary"):
            ss.pop("oral_err")
            st.rerun()
        if c2.button("Continua senza approfondimenti"):
            ss.pop("oral_err")
            t["chieste"] = True
            db.update_oral(con, oid, state)
            st.rerun()
    elif step == "valuta":
        st.progress(1.0, "Esame concluso")
        if not err:
            with st.spinner("La commissione sta decidendo il voto… (di solito meno di un minuto)"):
                texts = {t["cid"]: reader.exam_text(con, by[t["cid"]]) for t in state["argomenti"]}
                errors = oral.evaluate_all(state, {k: v[0] for k, v in texts.items()}, ex["profile"], ex["name"], RUBRIC,
                                           notes={k: v[1] for k, v in texts.items()})
                db.update_oral(con, oid, state)
            if errors:
                ss["oral_err"] = deepseek.explain_error(errors[0])
            st.rerun()
        st.error(f"Valutazione non completata: {err} Le risposte sono salvate.")
        if st.button("Riprova", type="primary"):
            ss.pop("oral_err")
            st.rerun()
    else:
        db.update_oral(con, oid, state, status="finita", voto=oral.final_grade(state, RUBRIC["voto"])["voto"])
        ss["oral_id"] = oid
        st.rerun()
    st.divider()
    if step == "rispondi":
        with st.expander(":material/volume_up: Voce del commissario"):
            voice_picker(ex, "corso")
    if st.button("Interrompi la simulazione", help="La simulazione finisce qui, senza voto."):
        db.update_oral(con, oid, status="interrotta")
        ss.pop("oral_err", None)
        st.rerun()


def oral_result(ex, o: dict, by: dict):
    topics = o["state"]["argomenti"]
    g = oral.final_grade(o["state"], RUBRIC["voto"])
    c1, c2 = st.columns([1, 2])
    c1.metric("Voto finale", evaluate.voto_str(g), g["giudizio"], delta_color="off", delta_arrow="off")
    c2.markdown(g["descrizione_fascia"])
    if g["errori_gravi"]:
        st.error(f"Errori gravi: {g['errori_gravi']}. Con un errore grave il voto non supera "
                 f"{RUBRIC['voto'].get('tetto_con_errore_grave', 24)}/30.")
    if parts := oral.subject_grades(o["state"]):
        st.markdown("**Media per materia:** " + " · ".join(f"{m} {v:.0f}/30" for m, v in parts))
    st.caption("Media dei voti degli argomenti, che comprendono già le penalità per gli errori.")
    for k, t in enumerate(topics):
        ev = t["ev"]
        with st.expander(f"{k + 1}. {t['titolo']} — {evaluate.voto_str(ev['esito'])}", expanded=len(topics) == 1):
            for turn, a in zip(t["turni"], ev["risposte"]):
                show_answer(turn["domanda"], (turn["risposta"] or {}).get("ann", ""), a)
                st.divider()
            show_result(ev, t["m"], t["ann"])
    if o["applied"]:
        st.caption(":material/check_circle: Risultati già usati come ripassi.")
    elif (today() - date.fromisoformat(o["created_at"][:10])).days <= 1:
        rs = {t["cid"]: srs.suggested_rating(t["ev"]["totale"]) for t in topics if t["cid"] in by}
        st.markdown("**Vuoi contare la simulazione come ripasso di questi capitoli?** "
                    + " · ".join(f"{by[c]['title']}: {srs.RATINGS[r]}" for c, r in rs.items()))
        if st.button(":material/replay: Usa i risultati come ripassi", help="Applica a ogni capitolo il tasto suggerito dal suo voto e ne programma il prossimo ripasso"):
            for t in topics:
                ch = db.chapter(con, t["cid"])
                if ch:
                    r = rs[t["cid"]]
                    card, due = srs.review(ch["card_json"], r, today(), srs.for_priority(ex["options"], ch["priority"]),
                                           ex["exam_date_d"], db.due_load(con, ex["id"]))
                    db.apply_rating(con, None, ch["id"], r, card, due, t["ev"]["totale"])
            db.update_oral(con, o["id"], applied=1)
            st.session_state["last_done"] = "Ripassi aggiornati con i risultati della simulazione."
            st.rerun()


def oral_history(done: list[dict]):
    if not done:
        return
    st.subheader("Simulazioni fatte")
    if len(done) > 1:
        st.line_chart(pd.DataFrame([{"data": pd.to_datetime(o["created_at"]), "Voto /30": o["voto"]} for o in done]),
                      x="data", y="Voto /30", height=200)
    for o in done:
        c1, c2 = st.columns([6, 1])
        d = datetime.fromisoformat(o["created_at"])
        c1.markdown(f"**{d:%d/%m/%Y %H:%M}** · **{o['voto']}/30** · " + ", ".join(t["titolo"] for t in o["state"]["argomenti"]))
        if c2.button("Apri", key=f"oral{o['id']}"):
            st.session_state["oral_id"] = o["id"]
            st.rerun()


# ======================================================================== ripasso degli errori
SHEET_DAYS = 3          # da quanti giorni prima dell'esame «Oggi» propone le schede


def today_extras(ex: dict):
    """In «Oggi»: errori da rifare e, negli ultimi giorni, le schede finali."""
    mistakes.collect(con, ex["id"])
    n = len(mistakes.queue(con, ex["id"], today())) + len(mistakes.listing(con, ex["id"], "nuovo"))
    if n and st.button(f":material/healing: Rifai i tuoi errori ({n})"):
        goto("Errori")
    left = (ex["exam_date_d"] - today()).days if ex["exam_date_d"] else None
    if left is not None and 0 <= left <= SHEET_DAYS and st.button(":material/description: Apri le schede dell'ultimo giorno", type="primary"):
        goto("Scheda finale")


def page_mistakes(ex):
    ss, eid = st.session_state, ex["id"]
    head("Ripasso degli errori")
    st.caption("Errori e concetti mancanti di ripetizioni, domande e simulazioni diventano domande brevi. Una domanda è imparata "
               "quando la sai due volte in giorni diversi; se non la sai torna subito in fondo all'elenco.")
    mistakes.collect(con, eid)
    fresh = mistakes.listing(con, eid, "nuovo")
    if fresh and not ss.get("mk_err") and has_key():
        with st.spinner(f"Preparo le domande dai tuoi errori ({len(fresh)} nuovi)…"):
            errors = mistakes.prepare(con, eid, today())
        if errors:
            ss["mk_err"] = deepseek.explain_error(errors[0])
        st.rerun()
    if fresh:
        st.warning(f"{len(fresh)} errori non hanno ancora una domanda. " + (ss.get("mk_err") or "Serve la chiave DeepSeek."))
        c1, c2 = st.columns(2)
        if has_key() and c1.button("Riprova"):
            ss.pop("mk_err", None)
            st.rerun()
        if c2.button("Usa gli errori così come sono", help="Senza DeepSeek: la domanda riporta quello che avevi detto"):
            mistakes.prepare(con, eid, today(), use_ai=False)
            ss.pop("mk_err", None)
            st.rerun()
    todo, active, done = (mistakes.queue(con, eid, today()), mistakes.listing(con, eid, "attivo"),
                          mistakes.listing(con, eid, "imparata"))
    if not (active or done):
        if not fresh:
            st.info("Ancora nessun errore: l'elenco si riempie da solo quando fai una ripetizione o una simulazione.")
        return
    c1, c2, c3 = st.columns(3)
    c1.metric("Da rifare oggi", len(todo))
    c2.metric("Ancora da imparare", len(active))
    c3.metric("Imparati", len(done))
    if todo:
        mistake_card(ex, todo[0])
    else:
        nxt = min((m["due"] for m in active), default=None)
        st.success("Per oggi hai finito gli errori." + (f" I prossimi: {fmt_date(nxt)}." if nxt else ""))
    with st.expander(f"Tutto l'elenco ({len(active) + len(done)})"):
        for m in active + done:
            a, b = st.columns([6, 1])
            again = f" · sbagliato {m['wrong']} volte" if m["wrong"] > 1 else ""
            a.markdown(f"{':material/check_circle:' if m['status'] == 'imparata' else ':material/healing:'} **{m['question']}**  \n{m['answer']}")
            a.caption(m["title"] + again)
            if m["status"] == "imparata":
                if b.button("Rifai", key=f"mkr{m['id']}"):
                    mistakes.set_status(con, m["id"], "attivo", today())
                    st.rerun()
            elif b.button("Togli", key=f"mkd{m['id']}", help="Non chiederla più"):
                mistakes.set_status(con, m["id"], "tolta", today())
                st.rerun()
    with st.expander("Esporta in Anki"):
        which = st.radio("Quali", ["Solo quelli da imparare", "Tutti"], horizontal=True, key="mk_which")
        ms = active if which.startswith("Solo") else active + done
        st.caption(f"Carte: {len(ms)}. In Anki: File → Importa, scegli il file e controlla che il tipo di nota sia «Base». Le carte "
                   f"vanno nel mazzo «Tutor AI::{ex['name']}»; se reimporti il file, quelle già presenti non si duplicano.")
        st.download_button("Scarica il file per Anki", mistakes.anki_text(ms, ex["name"]), file_name=f"errori-{ex['name']}.txt",
                           mime="text/plain", disabled=not ms)


def voice_check(key: str, question: str, ch: dict, materia: str) -> dict | None:
    """Risposta a voce a una domanda breve: ritorna la valutazione (con "ann" e "audio") appena è pronta."""
    audio = audio_answer(key, "Premi il microfono, rispondi, poi premi stop")
    if not st.button("Valuta la risposta", key=f"go{key}", disabled=not (audio and has_key())):
        return None
    try:
        with st.spinner("Ascolto e valuto la risposta…"):
            path = save_audio(audio, key)
            tr = transcribe(path)
            if not tr.words:
                st.warning("Nessun parlato riconosciuto: riprova.")
                return None
            ann = fluency.annotate(tr)
            text, rules = reader.exam_text(con, ch)
            return dict(oral.evaluate_answer(question, ann, ch["title"], text, materia, notes=rules), ann=ann, audio=path)
    except Exception as e:
        st.error(deepseek.explain_error(e))
        return None


def mistake_card(ex: dict, m: dict):
    ss = st.session_state
    turn = f"{m['id']}_{m['wrong']}_{m['streak']}"          # cambia a ogni risposta: la carta riparte coperta
    ch = db.chapter(con, m["chapter_id"])
    with st.container(border=True, key="vetro_errore"):
        st.caption(m["title"] + (f" · sbagliato {m['wrong']} volte" if m["wrong"] > 1 else ""))
        st.markdown(f"### {m['question']}")
        res = ss.get("mk_voice") if (ss.get("mk_voice") or {}).get("turn") == turn else None
        if not res and ss.get("mk_open") != turn:
            if st.button("Mostra la risposta", type="primary", key=f"mko{turn}"):
                ss["mk_open"] = turn
                st.rerun()
            with st.expander(":material/mic: Rispondi a voce e fatti valutare"):
                if a := voice_check(f"mk{turn}", m["question"], ch, oral.subject_of(m["title"]) or ex["name"]):
                    ss["mk_voice"] = dict(a, turn=turn)
                    st.rerun()
            return
        if res:
            show_answer("La tua risposta", res["ann"], res)
        st.success(m["answer"])
        if m["kind"] == "errore" and m["said"]:
            st.caption(f"La volta in cui hai sbagliato avevi detto: «{m['said']}»")
        knew = res is None or res["punteggio"] >= 6
        c1, c2 = st.columns(2)
        no = c1.button(":material/close: Non la sapevo", key=f"mkn{turn}", width="stretch", type="secondary" if knew else "primary")
        yes = c2.button(":material/check_circle: La sapevo", key=f"mky{turn}", width="stretch", type="primary" if knew else "secondary")
        if no or yes:
            mistakes.answer(con, m, yes, today(), ex["exam_date_d"])
            ss.pop("mk_voice", None)
            ss.pop("mk_open", None)
            st.rerun()


# ======================================================================== domande vere d'esame
def page_asked(ex):
    ss, eid = st.session_state, ex["id"]
    head("Domande d'esame")
    st.caption("Incolla le domande raccolte dai colleghi, anche in disordine: l'app le separa, le collega ai capitoli e alza la "
               "priorità di quelli più chiesti, tranne quelle che hai scelto tu. Il commissario le usa nelle ripetizioni e nella simulazione d'esame.")
    if msg := ss.pop("last_done", None):
        st.success(msg)
    chs = db.chapters(con, eid)
    by, qs = {c["id"]: c for c in chs}, asked.listing(con, eid)
    with st.expander(":material/add: Aggiungi domande", expanded=not qs):
        v = ss.get("as_v", 0)
        text = st.text_area("Domande", height=220, key=f"as_t{v}",
                            placeholder="Es.\nIctus ischemico, terapia in acuto x3\nIdrocefalo normoteso e poi i tumori extra-assiali")
        ups = st.file_uploader("Oppure carica un file", type=text_extract.file_types(), accept_multiple_files=True, key=f"as_f{v}")
        if st.button("Collega ai capitoli", type="primary", disabled=not (chs and has_key())):
            try:
                full = "\n".join([text] + [text_extract.extract(u.name, u.getvalue()) for u in ups]).strip()
                if asked.already(con, eid, full):
                    st.warning("Queste domande le hai già aggiunte: non le conto due volte.")
                elif not full:
                    st.warning("Non ho trovato testo.")
                else:
                    with st.spinner("DeepSeek legge le domande e cerca i capitoli…"):
                        found = asked.parse(full, chs)
                    if not found:
                        st.warning("Non ho trovato domande in questo testo.")
                    else:
                        n = asked.save(con, eid, full, found)
                        up = asked.raise_priorities(con, eid)
                        adapt.priorities_changed(con, eid, {c["id"] for c in up}, today())
                        lost = sum(1 for q in found if not q["chapter_id"])
                        ss["last_done"] = (
                            f"{len(found)} domande lette, {n} nuove." + (f" {lost} senza capitolo: assegnale nella tabella." if lost else "")
                            + (" Priorità alzata: " + "; ".join(f"{c['title']} ({c['priority']})" for c in up) + "." if up else
                               " Nessuna priorità da alzare."))
                        ss["as_v"] = v + 1
                        st.rerun()
            except Exception as e:
                st.error(deepseek.explain_error(e))
    if not qs:
        return
    cnt = asked.counts(con, eid)
    if cnt:
        st.subheader("I capitoli più chiesti")
        top = sorted(cnt, key=lambda c: -cnt[c])
        st.dataframe(pd.DataFrame([{"Capitolo": by[c]["title"], "Volte": cnt[c], "Priorità": by[c]["priority"],
                                    "Ultimo punteggio": by[c]["last_score"]} for c in top]), hide_index=True, width="stretch",
                     column_config={"Volte": st.column_config.ProgressColumn(min_value=0, max_value=max(cnt.values()), format="%d")})
    st.subheader("Allenati")
    ids = [q["id"] for q in qs if q["chapter_id"]]
    byq = {q["id"]: q for q in qs}
    if ids:
        if ss.get("as_pick") not in ids:                 # domanda eliminata o di un altro esame
            ss.pop("as_pick", None)
        if st.button(":material/casino: Un'altra a caso"):
            pool = [i for i in ids if i != ss.get("as_pick")] or ids
            ss["as_pick"] = random.choices(pool, [byq[i]["times"] * (1 if byq[i]["last_json"] else 3) for i in pool])[0]
        pick = st.selectbox("Domanda", ids, format_func=lambda i: ("✓ " if byq[i]["last_json"] else "") + byq[i]["question"], key="as_pick")
        q, ch = byq[pick], by[byq[pick]["chapter_id"]]
        st.markdown(f"### {q['question']}")
        st.caption(ch["title"] + (f" · chiesta {q['times']} volte" if q["times"] > 1 else ""))
        old = asked.last(q)
        n = old.get("volta", 1) if old else 0
        if a := voice_check(f"as{q['id']}_{n}", q["question"], ch, oral.subject_of(ch["title"]) or ex["name"]):
            asked.update(con, q["id"], last_json=json.dumps(dict(a, volta=n + 1), ensure_ascii=False))
            st.rerun()
        if old:
            show_answer("La tua ultima risposta", old["ann"], old)
    st.subheader("Tutte le domande")
    names = ["—"] + [c["title"] for c in chs]
    rows = pd.DataFrame([{"id": q["id"], "Domanda": q["question"], "Volte": q["times"],
                          "Capitolo": by[q["chapter_id"]]["title"] if q["chapter_id"] else "—", "Elimina": False} for q in qs])
    ed = st.data_editor(rows, hide_index=True, width="stretch", key=f"as_ed{ss.get('as_ed', 0)}", column_config={
        "id": None, "Domanda": st.column_config.TextColumn(width="large"),
        "Volte": st.column_config.NumberColumn(min_value=1, max_value=999, step=1),
        "Capitolo": st.column_config.SelectboxColumn(options=names, required=True)})
    if st.button("Salva le modifiche"):
        ids_by_title = {c["title"]: c["id"] for c in chs}
        for _, r in ed.iterrows():
            if r["Elimina"]:
                asked.delete(con, int(r["id"]))
            else:
                old = byq[int(r["id"])]
                cid = old["chapter_id"] if old["chapter_id"] and by[old["chapter_id"]]["title"] == r["Capitolo"] else \
                    ids_by_title.get(r["Capitolo"])
                asked.update(con, int(r["id"]), question=(r["Domanda"] or "").strip() or old["question"],
                             times=int(r["Volte"]) if pd.notna(r["Volte"]) else 1, chapter_id=cid)
        up = asked.raise_priorities(con, eid)
        adapt.priorities_changed(con, eid, {c["id"] for c in up}, today())
        ss["last_done"] = "Modifiche salvate." + (" Priorità alzata: " + "; ".join(c["title"] for c in up) + "." if up else "")
        ss["as_ed"] = ss.get("as_ed", 0) + 1
        st.rerun()


# ======================================================================== scheda dell'ultimo giorno
def page_sheets(ex):
    ss, eid = st.session_state, ex["id"]
    head("Scheda dell'ultimo giorno")
    eve = f" il {(ex['exam_date_d'] - timedelta(days=1)).strftime('%d/%m')}, il giorno prima dell'esame" if ex["exam_date_d"] else \
        " il giorno prima dell'esame"
    st.caption(f"Una pagina per capitolo da rileggere{eve}: punti chiave dalla sbobina, i tuoi errori e le domande più chieste. "
               "Errori e domande si aggiornano da soli; la scheda si riscrive solo se lo chiedi.")
    if msg := ss.pop("last_done", None):
        st.success(msg)
    if err := ss.pop("sh_err", None):
        st.error(err)
    chs = [c for c in db.chapters(con, eid) if not c["suspended"]]
    if not chs:
        st.info("Nessun argomento.")
        return
    mistakes.collect(con, eid)
    groups = oral.by_subject(chs)
    if len(groups) > 1:
        pick = st.multiselect("Materie", list(groups), default=list(groups), format_func=lambda s: s or "Altri argomenti", key=f"sh_m{eid}")
        chs = [c for c in chs if oral.subject_of(c["title"]) in pick]
    have = sheets.stored(con, eid)
    ready = [c for c in chs if c["id"] in have]
    miss = [c for c in chs if c["id"] not in have or have[c["id"]]["vecchia"]]
    st.markdown(f"**Schede pronte: {len(ready)} su {len(chs)}.**")
    if miss:
        cost = sheets.estimate(miss)
        n = len(miss)
        lab = "Scrivi la scheda che manca" if n == 1 else f"Scrivi le {n} schede che mancano"
        if st.button(lab, type="primary", disabled=not has_key(), help="Ogni scheda è salvata appena pronta: puoi interrompere e riprendere."):
            sheet_build(miss)
        st.caption((f"Costo stimato: circa {cost:.2f} $. " if cost is not None else "") + "Servono alcuni minuti per molti capitoli: "
                   "tieni aperta questa pagina.")
    if not ready:
        return
    pages = [(c, have[c["id"]], mistakes.of_chapter(con, c["id"]), asked.listing(con, eid, c["id"])) for c in ready]
    st.download_button(f":material/download: Scarica {'la scheda' if len(pages) == 1 else f'tutte le {len(pages)} schede'} da stampare", sheets.to_docx(ex["name"], pages),
                       file_name=f"schede-{ex['name']}.docx",
                       help="File Word, si apre anche con Pages: un foglio per capitolo, da stampare o salvare in PDF")
    by = {p[0]["id"]: p for p in pages}
    if ss.get(f"sh_c{eid}") not in by:                   # capitolo tolto dalla scelta delle materie
        ss.pop(f"sh_c{eid}", None)
    cid = st.selectbox("Capitolo", list(by), format_func=lambda i: by[i][0]["title"], key=f"sh_c{eid}")
    c, s, errs, qs = by[cid]
    with st.container(border=True, key="vetro_scheda"):
        st.markdown(f"### {c['title']}")
        st.markdown(s["in_una_frase"])
        if s["scaletta"]:
            st.caption(" → ".join(s["scaletta"]))
        for title, items in (("Punti chiave", s["punti_chiave"]), ("Da sapere a memoria", s["da_memorizzare"]),
                             ("Non confondere", s["non_confondere"])):
            if items:
                st.markdown(f"**{title}**\n" + "\n".join(f"- {x}" for x in items))
        if errs:
            st.error("**I tuoi errori**\n" + "\n".join(
                f"- {e['question']} **{e['answer']}**" + (f" _(sbagliato {e['wrong']} volte)_" if e["wrong"] > 1 else "")
                for e in errs[:sheets.MAX_ERRORS]))
        if qs:
            st.markdown("**Chiesto all'esame**\n" + "\n".join(
                f"- {q['question']}" + (f" (×{q['times']})" if q["times"] > 1 else "") for q in qs[:sheets.MAX_ASKED]))
    if st.button("Riscrivi questa scheda", disabled=not has_key()):
        sheet_build([c])


def sheet_build(chapters: list[dict]):
    bar = st.progress(0.0, f"Scrivo le schede… 0 di {len(chapters)}")
    errors = sheets.build(con, chapters, progress=lambda d, t: bar.progress(d / t, f"Scrivo le schede… {d} di {t}"))
    ok = len(chapters) - len(errors)
    if ok:
        st.session_state["last_done"] = "Scheda scritta." if ok == 1 else f"{ok} schede scritte."
    if errors:
        st.session_state["sh_err"] = f"Schede non riuscite: {len(errors)}. {deepseek.explain_error(errors[0])}"
    st.rerun()


# ======================================================================== più esami insieme
def fmt_min(m: float) -> str:
    m = round(m)
    return f"{m // 60} h {m % 60:02d}" if m >= 60 else f"{m} min"


def exam_load_chart(rows: list[dict], key: str, cap: list[dict] | None = None):
    """Carico per esame, in pagine o in tempo; la linea del tempo disponibile vale solo per il tempo."""
    how = st.radio("Mostra", ["Pagine", "Tempo"], horizontal=True, key=key, label_visibility="collapsed")
    if how == "Tempo":
        exam_chart(rows, "minuti", "minuti al giorno", cap)
    else:
        exam_chart(rows, "pagine", "pagine al giorno")


def exam_row(day, name: str, minutes: float, n_new: int, n_rev: int, p_new: float, p_rev: float) -> dict:
    return {"giorno": day, "esame": name, "pagine": p_new + p_rev, "pagine nuove": p_new, "pagine di ripasso": p_rev,
            "minuti": minutes, "nuovi": n_new, "ripassi": n_rev}


def exam_chart(rows: list[dict], y: str, title: str, cap: list[dict] | None = None):
    """Barre impilate per esame; la linea è il tempo disponibile."""
    import altair as alt
    df = pd.DataFrame(rows)
    df["giorno"] = pd.to_datetime(df["giorno"])
    ch = alt.Chart(df).mark_bar().encode(
        x=alt.X("yearmonthdate(giorno):T", title=None, axis=alt.Axis(format="%d/%m")), y=alt.Y(f"sum({y}):Q", title=title),
        color=alt.Color("esame:N", title=None, legend=alt.Legend(orient="top")),
        tooltip=[alt.Tooltip("giorno:T", format="%d/%m"), "esame:N"] + [alt.Tooltip(f"{k}:Q", format=".1~f" if "pagine" in k else ".0f") for k in df.columns
                                                                       if k not in ("giorno", "esame")])
    if cap:
        cd = pd.DataFrame(cap)
        cd["giorno"] = pd.to_datetime(cd["giorno"])
        ch = ch + alt.Chart(cd).mark_line(interpolate="step-after", strokeDash=[4, 3], color="gray").encode(
            x="yearmonthdate(giorno):T", y="capacità:Q")
    st.altair_chart(ch.properties(height=260), width="stretch")


def exam_labels(exs: list[dict]) -> dict[int, str]:
    """Nomi distinti anche se due esami si chiamano allo stesso modo."""
    names = [e["name"] for e in exs]
    return {e["id"]: e["name"] if names.count(e["name"]) == 1 else f"{e['name']} (n. {e['id']})" for e in exs}


def exam_switches(exs: list[dict], lab: dict[int, str]):
    """Un interruttore per esame. Spento resta salvato, ma esce da menu, piani, carichi e statistiche."""
    def switch(eid):
        on = st.session_state[f"ex_on{eid}"]
        n = adapt.set_active(con, eid, on, today())
        st.session_state["last_done"] = (f"{lab[eid]}: " + ("esame attivato, con tutto quello che avevi già fatto." if on else
                                         "esame disattivato. Argomenti e progressi restano salvati.")
                                         + (f" Piano degli altri esami ricalcolato: {n} date cambiate." if n else ""))
    with st.container(border=True, key="vetro_esami"):
        for e in exs:
            st.session_state[f"ex_on{e['id']}"] = e["options"]["attivo"]
            with st.container(horizontal=True, vertical_alignment="center", key=f"esame_{'on' if e['options']['attivo'] else 'off'}_{e['id']}"):
                when = f"{e['exam_date_d'].strftime('%d/%m/%Y')} · {countdown(e)}" if e["exam_date"] else "Senza data"
                st.markdown(f"**{lab[e['id']]}**  \n:gray[{when if e['options']['attivo'] else 'Disattivato'}]", width="stretch")
                st.toggle(f"Attiva {lab[e['id']]}", key=f"ex_on{e['id']}", label_visibility="collapsed", on_change=switch, args=(e["id"],))
    st.caption("Un esame disattivato sparisce dal menu e non conta più in piani, carichi, ripassi e statistiche. Quando lo riattivi ritrovi tutto.")


def page_all():
    head("Tutti gli esami")
    if msg := st.session_state.pop("last_done", None):
        st.success(msg)
    saved = db.exams(con)
    lab = exam_labels(saved)
    exam_switches(saved, lab)
    everyone = [e for e in saved if e["options"]["attivo"]]
    if not everyone:
        st.info("Nessun esame attivo: accendine uno per ricominciare a studiare.")
        return
    act = [e["id"] for e in multi.active(everyone, today())]
    pick = st.multiselect("Esami da considerare", [e["id"] for e in everyone], default=act or [e["id"] for e in everyone],
                          format_func=lab.get)
    exs = [e for e in everyone if e["id"] in pick]
    if not exs:
        st.info("Scegli almeno un esame.")
        return
    t1, t2 = st.tabs(["Statistiche insieme", "Come dividere lo studio"])
    with t1:
        all_stats(exs, lab)
    with t2:
        all_advice(exs, lab)


def all_stats(exs: list[dict], lab: dict[int, str]):
    table, load, done, tot_rs = [], [], [], []
    today_rev = today_new = today_min = today_pn = today_pr = 0
    voti_all = []
    for e in exs:
        chs, ss = db.chapters(con, e["id"]), db.sessions(con, exam_id=e["id"])
        w = float(e["options"].get("pesantezza", 1.0))
        studied = [c for c in chs if c["due"]]
        rs = [r for c in studied if (r := srs.retrievability(c["card_json"], today(), e["options"])) is not None]
        voti = [s["voto"] for s in ss if s["voto"] is not None]
        log = db.revlog(con, exam_id=e["id"])
        tot_rs += rs
        voti_all += voti
        mins, pn, pr = 0, 0, 0
        if not e["exam_date_d"] or e["exam_date_d"] > today():
            q = db.queue(con, e["id"], e["options"])
            mins = w * (sum(planner.review_minutes(c["text"]) for c in q["ripassi"])
                        + sum(planner.est_minutes(c["text"]) for c in q["nuovi"]))
            today_rev += len(q["ripassi"])
            today_new += len(q["nuovi"])
            today_min += mins
            pn, pr = (sum(planner.page_count(c) for c in q[k]) for k in ("nuovi", "ripassi"))
            today_pn += pn
            today_pr += pr
            for r in planner.forecast(chs, today(), e["exam_date_d"], opts=e["options"]):
                load.append(exam_row(r["giorno"], lab[e["id"]], r["minuti"] * w, r["n_nuovi"], r["n_ripassi"],
                                     r["p_nuove"], r["p_ripasso"]))
        byday = {}
        for r in log:
            byday[r["day"]] = byday.get(r["day"], 0) + 1
        done += [{"giorno": d, "esame": lab[e["id"]], "ripetizioni": n} for d, n in byday.items()]
        table.append({"Esame": lab[e["id"]], "Data": e["exam_date_d"], "Studiati": len(studied), "Capitoli": len(chs),
                      "Pagine": round(sum(c["pages"] or 0 for c in chs)) or None, "Ripetizioni": len(log),
                      "Voto medio": f"{sum(voti) / len(voti):.1f}".replace(".", ",") if voti else "—",
                      "Ricordo oggi": f"{sum(rs) / len(rs) * 100:.0f}%" if rs else "—", "Oggi": f"{planner.fmt_num(pn + pr)} pag. · {fmt_min(mins)}" if mins else "—"})
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Argomenti studiati", f"{sum(r['Studiati'] for r in table)}/{sum(r['Capitoli'] for r in table)}")
    c2.metric("Ripetizioni registrate", sum(r["Ripetizioni"] for r in table))
    c3.metric("Voto medio", f"{sum(voti_all) / len(voti_all):.1f}/30".replace(".", ",") if voti_all else "—")
    c4.metric("Ricordo medio oggi", f"{sum(tot_rs) / len(tot_rs) * 100:.0f}%" if tot_rs else "—")
    st.markdown(f"**Oggi in tutto:** {today_rev} ripassi e {today_new} argomenti nuovi, "
                f"{planner.fmt_page_load(today_pn, today_pr)}, circa {fmt_min(today_min)}.")
    st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch",
                 column_config={"Data": st.column_config.DateColumn(format="DD/MM/YYYY")})
    if load:
        st.subheader("Carico in programma, esami sommati")
        exam_load_chart(load, "al_load")
        st.caption("Argomenti nuovi e ripassi già in programma. I ripassi futuri si aggiungono man mano che studi.")
    if done:
        st.subheader("Ripetizioni fatte")
        exam_chart(done, "ripetizioni", "ripetizioni al giorno")


def all_advice(exs: list[dict], lab: dict[int, str]):
    st.caption("L'app simula giorno per giorno diversi modi di dividere il tuo tempo tra gli esami, ripassi compresi, e "
               "stima quanto ricorderai il giorno di ciascuno. Non usa DeepSeek e non cambia nulla finché non lo applichi.")
    exs = multi.active(exs, today())
    if not exs:
        st.info("Nessuno degli esami scelti ha una data futura.")
        return
    saved = next((e["options"]["combinato"] for e in exs if e["options"].get("combinato")), None) or {}
    c1, c2 = st.columns(2)
    hours = c1.number_input("Ore di studio in un giorno normale, per tutti gli esami insieme", 1.0, 14.0,
                            float(saved.get("minuti", multi.DEFAULT_MINUTES)) / 60, 0.5, key="ma_hours")
    final = c2.number_input("Ultimi giorni dedicati solo all'esame vicino", 0, 7, int(saved.get("finali", multi.FINAL_DAYS)),
                            key="ma_final")
    names = {v: k for k, v in multi.HEAVINESS.items()}
    st.markdown("**Quanto è pesante ogni materia?** A parità di pagine, una materia più pesante richiede più tempo.")
    weights = {}
    for col, e in zip(st.columns(min(len(exs), 4)) * len(exs), exs):
        cur = names.get(float(e["options"].get("pesantezza", 1.0)), "Normale")
        weights[e["id"]] = multi.HEAVINESS[col.selectbox(lab[e["id"]], list(multi.HEAVINESS), key=f"ma_w{e['id']}",
                                                         index=list(multi.HEAVINESS).index(cur))]
    data = [multi.load_exam(con, e, weights[e["id"]]) for e in exs]
    data = [d for d in data if d.topics]
    lab = dict(lab)
    guess = st.checkbox("Aggiungi un esame che non ho ancora caricato (stima)", key="ma_guess", value=False)
    if guess:
        c1, c2, c3, c4, c5 = st.columns(5)
        gname = c1.text_input("Nome", "Neurologia", key="ma_gn")
        gday = c2.date_input("Data", max(e["exam_date_d"] for e in exs) + timedelta(days=5),
                             min_value=today() + timedelta(days=2), format="DD/MM/YYYY", key="ma_gd")
        gpages = c3.number_input("Pagine", 10, 3000, 250, 10, key="ma_gp")
        gtop = c4.number_input("Capitoli", 1, 200, 30, key="ma_gt")
        gw = c5.selectbox("Pesantezza", list(multi.HEAVINESS), index=list(multi.HEAVINESS).index("Pesante"), key="ma_gw")
        data.append(multi.estimated_exam(gname, gday, int(gtop), float(gpages), multi.HEAVINESS[gw], exs[0]["options"]))
        lab[-1] = gname + " (stima)"
    if len(data) < 2:
        st.info("Serve un secondo esame con dei capitoli: crealo in «Nuovo esame», oppure spunta la casella qui sopra per "
                "provare subito con una stima delle pagine.")
        return
    data.sort(key=lambda e: e.day)
    minutes = hours * 60
    sig = json.dumps(["pagine", minutes, final, today().isoformat(), [
        [e.id, e.day.isoformat(), [[t.id, t.new_min, t.rev_min, t.card.to_json() if t.card else None, str(t.due)] for t in e.topics],
         e.opts] for e in data]], default=str, sort_keys=True)
    if st.session_state.get("ma_sig") != sig:
        with st.spinner("Confronto le strategie…"):
            st.session_state["ma_res"] = (multi.compare(data, today(), minutes, int(final)),
                                          multi.minutes_needed(data, today(), int(final)))
            st.session_state["ma_sig"] = sig
    res, need = st.session_state["ma_res"]
    best = next(i for i, r in enumerate(res) if r["consigliata"])
    near = data[0]
    others = " e ".join(lab[e.id] for e in data[1:])

    def label(i):
        s = res[i]["quota"]
        txt = f"Prima {lab[near.id]}, poi il resto" if s == 0 else f"{100 - s * 100:.0f}% {lab[near.id]} · {s * 100:.0f}% {others}"
        return txt + (" ⭐" if i == best else "")
    st.subheader("Consiglio")
    i = st.selectbox("Come dividere il tempo per gli argomenti nuovi (⭐ = consigliata)", range(len(res)), index=best,
                     format_func=label, key=f"ma_s{hashlib.sha1(sig.encode()).hexdigest()[:8]}")
    r = res[i]
    missing = {e.id: len(e.topics) - r["coperti"][e.id] for e in data}
    for e in data:
        txt = f"**{lab[e.id]}** ({e.day.strftime('%d/%m')}): "
        if missing[e.id]:
            txt += f"studi {r['coperti'][e.id]} capitoli su {len(e.topics)}, **{missing[e.id]} restano fuori**"
        else:
            txt += "studi tutti i capitoli" + (f", prime ripetizioni finite il {r['fine'][e.id].strftime('%d/%m')}"
                                               if r["fine"][e.id] else "")
        st.markdown(f"- {txt}; ricordo stimato il giorno dell'esame {r['ricordo'][e.id] * 100:.0f}% del programma.")
    if any(missing.values()):
        st.error(f"Con {hours:g} ore al giorno non riesci a studiare tutto. "
                 + (f"Servono circa **{need / 60:g} ore** in un giorno normale." if need else
                    "Non bastano neanche 12 ore al giorno: conviene ridurre il programma, togliere giorni di riposo o spostare un esame."))
        st.caption("I tempi sono stime: studio e prima ripetizione a voce di circa 5 pagine all'ora, poi i ripassi. Se sei più veloce, scegli "
                   "una pesantezza minore.")
    gap = (data[1].day - near.day).days
    if r["quota"] and gap > 0:
        st.markdown(f"Tra i primi due esami ci sono {gap} giorni: per questo {others} parte già prima del "
                    f"{near.day.strftime('%d/%m')}." + (f" Negli ultimi {final} giorni prima di ogni esame ti dedichi solo a quello."
                                                       if final else ""))
    days = r["piano"]["giorni"]
    exam_load_chart([exam_row(d["giorno"], lab[e.id], d["minuti"][e.id], d["nuovi"][e.id], d["ripassi"][e.id],
                              d["p_nuove"][e.id], d["p_ripasso"][e.id]) for d in days for e in data], "ma_load",
                    cap=[{"giorno": d["giorno"], "capacità": d["capacità"]} for d in days])
    st.caption("Barre: studio e ripassi simulati. Linea (in «Tempo»): ore disponibili secondo il tuo calendario. Un capitolo lungo può "
               "superarla: il tempo si recupera il giorno dopo.")
    with st.expander("Confronto tra le strategie"):
        st.dataframe(pd.DataFrame([{"Strategia": label(k)} | {f"Capitoli {lab[e.id]}": f"{x['coperti'][e.id]}/{len(e.topics)}" for e in data}
                                   | {f"Ricordo {lab[e.id]}": f"{x['ricordo'][e.id] * 100:.0f}%" for e in data}
                                   for k, x in enumerate(res)]), hide_index=True, width="stretch")
        st.caption("Il ricordo è una stima FSRS con esiti tipici, contando zero i capitoli non studiati: serve a confrontare "
                   "le strategie, non a prevedere il voto. Il consiglio non sacrifica mai l'esame più vicino: sceglie la divisione "
                   "migliore tra quelle che gli costano al massimo 10 punti di ricordo.")
    c1, c2 = st.columns(2)
    if c1.button(":material/check_circle: Applica ai piani", type="primary", disabled=guess, key="ma_apply",
                 help="Sposta le date degli argomenti mai studiati in tutti questi esami. Ripassi e progressi non cambiano. "
                      "I capitoli che non ci stanno finiscono nell'ultimo giorno utile."):
        for e in multi.combined(con, today()):             # un esame tolto dalla scelta esce dal piano combinato
            if e["id"] not in weights:
                db.update_exam(con, e["id"], options=dict(e["options"], combinato=None))
        ids = {e.id for e in data}
        for e in exs:
            db.update_exam(con, e["id"], options=dict(e["options"], pesantezza=weights[e["id"]]))
        n = multi.save(con, [db.exam(con, e["id"]) for e in exs if e["id"] in ids], today(), minutes, r["quota"], int(final))
        st.session_state["last_done"] = (f"Piano combinato attivo: {n} date aggiornate. Se salti dei giorni o cambi il "
                                         "calendario, i piani si riadattano insieme.")
        st.rerun()
    if guess:
        st.caption("Con un esame stimato puoi solo confrontare: per applicare il piano carica prima le sue sbobine.")
    if saved and c2.button("Torna ai piani separati", key="ma_leave"):
        ids = [e["id"] for e in db.exams(con) if e["options"].get("combinato")]
        multi.leave(con)
        for k in ids:
            adapt.adapt(con, k, today(), "piani separati")
        st.session_state["last_done"] = "Ogni esame segue di nuovo il suo piano."
        st.rerun()


# ======================================================================== guida iniziale e aggiornamenti
def page_guide(ex):
    """Configurazione passo per passo: si apre da sola la prima volta e resta nel menu."""
    ss = st.session_state
    head("Guida iniziale", "Pochi minuti e sei pronto a ripetere. Puoi fermarti e riprendere quando vuoi.")
    steps = {"Benvenuto": guide_welcome, "Chiave DeepSeek": guide_key, "Voce": guide_voice, "Primo esame": guide_exam,
             "Ogni giorno": guide_daily} | ({"Aggiornamenti": guide_updates} if config.SHARED else {})
    done = {"Chiave DeepSeek": has_key(), "Voce": bool(deepseek.setting("guida_voce")), "Primo esame": bool(ex)}
    names = list(steps)
    if "guide_go" in ss:                                 # i pulsanti Avanti e Indietro spostano il selettore
        ss["guide_step"] = ss.pop("guide_go")
    if ss.get("guide_step") not in names:
        ss["guide_step"] = names[0]
    cur = st.segmented_control("Passo", names, key="guide_step", label_visibility="collapsed", required=True, width="stretch",
                               format_func=lambda n: (":material/check_circle: " if done.get(n) else "") + n)
    with st.container(border=True, key="vetro_guida"):
        steps[cur](ex)
    i = names.index(cur)
    a, _, b = st.columns([1, 2, 1])
    if i and a.button("Indietro", icon=":material/arrow_back:", width="stretch"):
        ss["guide_go"] = names[i - 1]
        st.rerun()
    if i + 1 < len(names):
        if b.button("Avanti", type="primary", icon=":material/arrow_forward:", width="stretch"):
            ss["guide_go"] = names[i + 1]
            st.rerun()
    elif b.button("Ho finito", type="primary", icon=":material/check:", width="stretch"):
        deepseek.set_setting("guida_fatta", True)
        goto("Oggi" if ex else "Nuovo esame")


def guide_welcome(ex):
    st.subheader("Come funziona")
    st.markdown("Tu ripeti un capitolo a voce, come all'orale. L'app ti ascolta, confronta quello che dici con la sbobina, ti dà un "
                "voto in trentesimi e decide quando fartelo ripassare.\n\n"
                "- **La tua voce resta su questo computer.** Whisper la trascrive qui, senza mandarla a nessuno.\n"
                "- **DeepSeek riceve solo testo**: la sbobina e la trascrizione. Per usarlo serve una chiave, che è il prossimo passo.\n"
                "- **I tuoi esami e i tuoi progressi sono salvati qui**, non in un account online.")


def guide_key(ex):
    ss = st.session_state
    st.subheader("La tua chiave DeepSeek")
    st.markdown("DeepSeek è l'intelligenza artificiale che divide le sbobine in capitoli e valuta le ripetizioni. Si paga a consumo, "
                "in genere pochi dollari per un intero esame, e il credito è solo tuo.\n\n"
                "1. Crea un account su [platform.deepseek.com](https://platform.deepseek.com).\n"
                "2. Ricarica un piccolo importo alla pagina [Top up](https://platform.deepseek.com/top_up).\n"
                "3. Apri [API keys](https://platform.deepseek.com/api_keys), crea una chiave nuova e copiala subito: dopo non si vede più.\n"
                "4. Incollala qui sotto.")
    if msg := ss.pop("guide_msg", None):
        st.success(msg)
    if has_key():
        st.markdown(":green-badge[:material/check_circle: Chiave salvata su questo computer]")
    with st.expander("Cambia la chiave") if has_key() else st.container():
        with st.form("guide_key", border=False):
            key = st.text_input("Chiave", type="password", placeholder="sk-…", key=f"guide_key{ss.get('guide_kv', 0)}").strip()
            go = st.form_submit_button("Verifica e salva", type="primary")
        if go and not key:
            st.warning("Incolla prima la chiave.")
        elif go:
            try:
                with st.spinner("Controllo la chiave…"):
                    credit = deepseek.check_key(key)
            except Exception as e:
                st.error(deepseek.explain_error(e))
            else:
                config.save_key(key)
                ss["guide_kv"] = ss.get("guide_kv", 0) + 1
                ss["guide_msg"] = "La chiave funziona ed è salvata." + (f" Credito: {credit}." if credit else "")
                st.rerun()
    st.caption("Non mandare la chiave a nessuno: chi ce l'ha può spendere il tuo credito.")


def guide_model():
    """Su Windows la voce si trascrive col processore: chi ha un computer lento può scegliere il modello leggero."""
    if config.WHISPER_BACKEND == "mlx":
        return
    names = {"large-v3-turbo": "Preciso", "small": "Veloce, per computer lenti"}
    cur = model_name()
    new = st.segmented_control("Modello per la voce", list(names), default=cur if cur in names else None, format_func=names.get,
                               help="Il preciso capisce meglio i termini medici. Passa al veloce se la trascrizione dura troppo.")
    if new and new != cur:
        deepseek.set_setting("whisper_model", new)
        st.rerun()


def guide_voice(ex):
    st.subheader("Prova la voce")
    if not model_ready():
        guide_model()
        st.markdown(f"Serve il modello che trascrive la voce: circa {'0,5' if model_name() == 'small' else '1,6'} GB, da scaricare una volta sola.")
        if st.button("Scarica il modello", type="primary", icon=":material/download:"):
            bar = st.progress(0.0, "Scarico il modello…")
            try:
                download_model(lambda f: bar.progress(f, f"Scarico il modello… {f * 100:.0f}%"))
            except Exception:
                st.error("Il download si è interrotto. Controlla la connessione e riprova: riprende da dove era.")
            else:
                st.rerun()
        return
    guide_model()
    st.markdown("Premi il microfono, di' una frase e premi stop. La prima volta il computer chiede il permesso: scegli **Consenti**.")
    audio = st.audio_input("Prova", label_visibility="collapsed", key="guide_rec")
    if audio and st.button("Trascrivi la prova", type="primary"):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prova.wav"
            path.write_bytes(audio.getvalue())
            try:
                with st.spinner("Trascrivo… la prima volta ci mette un po' di più."):
                    heard = transcribe(str(path)).text
            except Exception as e:
                st.error(f"La trascrizione non è riuscita: {e}")
                return
        if heard:
            deepseek.set_setting("guida_voce", True)
            st.success(f"Funziona. Ho sentito: «{heard}»")
        else:
            st.warning("Non ho sentito parole: avvicinati al microfono e riprova.")
    with st.expander("Il microfono non parte?"):
        if sys.platform == "win32":
            st.markdown("Apri **Impostazioni di Windows → Privacy e sicurezza → Microfono** (su Windows 10: **Privacy → Microfono**) e attiva "
                        "l'accesso al microfono, anche per le **app desktop**. Se avevi scelto Blocca, premi il lucchetto o i tre puntini in alto "
                        "nella finestra e consenti il microfono. Poi chiudi e riapri l'app.")
        else:
            st.markdown("Apri **Impostazioni di Sistema → Privacy e sicurezza → Microfono**, attiva **Tutor AI**, poi chiudi e riapri l'app.")


def guide_exam(ex):
    st.subheader("Crea il primo esame")
    st.markdown("Tieni pronti la **data dell'esame** e i **file delle sbobine** (PDF, Word o testo).\n\n"
                "1. Scrivi il nome dell'esame e la data, e scegli quanti argomenti nuovi fare al giorno.\n"
                "2. Segna i giorni in cui non studi: il piano ne tiene conto.\n"
                "3. Carica le sbobine e premi **Analizza le sbobine con DeepSeek**: ti propone i capitoli.\n"
                "4. Controlla l'elenco. Se qualcosa non va, scrivi la correzione a parole tue e fallo rifare.\n"
                "5. Crea l'esame: il piano arriva fino alla data, con gli ultimi giorni solo per ripassare.")
    if ex:
        st.markdown(f":green-badge[:material/check_circle: Hai già l'esame «{ex['name']}»]")
    if st.button("Vai a «Nuovo esame»", icon=":material/add_circle:"):
        goto("Nuovo esame")


def guide_daily(ex):
    st.subheader("Una giornata tipo")
    st.markdown("1. Apri **Oggi** e premi **Inizia la sessione**.\n"
                "2. Argomento nuovo: leggi la sbobina, chiudila e ripeti a voce. Ripasso: ripeti subito, senza guardare.\n"
                "3. Leggi voto, errori e concetti mancanti, poi scegli quanto è stato facile: l'app programma il prossimo ripasso.\n"
                "4. In **Errori** ritrovi quello che hai sbagliato, come domande brevi.")
    st.markdown("**Quando l'esame si avvicina**\n"
                "- **Simulazione d'esame**: argomenti a sorpresa e domande di approfondimento.\n"
                "- **Domande d'esame**: incolli quelle raccolte dai colleghi e i capitoli più chiesti salgono di priorità.\n"
                "- **Scheda finale**: una pagina per capitolo da rileggere il giorno prima.")


def guide_updates(ex):
    ss = st.session_state
    st.subheader("Ricevere gli aggiornamenti")
    if release.url():
        st.markdown("Non devi fare niente: una volta al giorno l'app controlla se c'è una versione nuova. Quando c'è, nel menu a sinistra "
                    "compare **Aggiorna**. I tuoi esami e i tuoi ripassi restano al loro posto.")
        if st.button("Controlla adesso"):
            try:
                up = release.available()
            except (OSError, ValueError):
                st.error("Non riesco a controllare: verifica la connessione a Internet e riprova.")
            else:
                ss["update"] = (today(), up)
                ss["guide_upd"] = f"C'è la versione {up['versione']}: premi Aggiorna nel menu." if up else \
                    f"Hai già l'ultima versione ({release.current()})."
                st.rerun()
        if msg := ss.pop("guide_upd", None):
            st.success(msg)
    else:
        st.markdown("Quando esce una versione nuova riceverai un file: caricalo qui sotto. I tuoi esami e i tuoi ripassi restano al loro posto.")
    with st.expander("Ho ricevuto il file dell'aggiornamento", expanded=not release.url()):
        f = st.file_uploader(f"File «{release.ZIP}»", type=["zip"], key="guide_zip")
        if f and st.button("Installa questo file"):
            install_update(f.getvalue())


def update_ready() -> dict | None:
    """Versione nuova pubblicata online; controlla una volta al giorno per finestra."""
    ss = st.session_state
    if not release.url():
        return None
    if ss.get("update", (None,))[0] != today():
        try:
            ss["update"] = (today(), release.available())
        except (OSError, ValueError):                    # senza rete: riprova domani, o dalla guida
            ss["update"] = (today(), None)
    return ss["update"][1]


@st.dialog("Aggiornamento")
def update_dialog(up: dict):
    st.markdown(f"**Versione {up['versione']}**\n" + "\n".join(f"- {x}" for x in up.get("novita", [])))
    st.caption("Esami, ripassi e chiave non cambiano. Se hai una registrazione aperta, finiscila prima.")
    if st.button("Aggiorna e riapri", type="primary"):
        try:
            with st.spinner("Scarico l'aggiornamento…"):
                data = release.download()
        except OSError:
            st.error("Il download non è riuscito: controlla la connessione e riprova.")
        else:
            install_update(data)


def install_update(data: bytes):
    try:
        v = release.install(data)
    except (release.UpdateError, OSError, SyntaxError) as e:
        st.error(str(e))
        return
    st.success(f"Versione {v} installata: riapro il tutor.")
    time.sleep(1.5)
    release.restart()


# ================================================================ concentrazione
FOCUS_COLORS = {"Concentrato": "#008bab", "Non concentrato": "#d07a22", "Pausa": "#8f8c87"}


def page_focus(ex):
    head("Concentrazione", "La webcam segue i tuoi occhi: misura quanto tempo guardi lo schermo e ti richiama quando ti distrai.")
    if (n := concentrazione.collect(con)) and st.session_state.pop("focus_end", None):
        st.success("Sessione salvata: la trovi in «Statistiche».")
    t1, t2 = st.tabs([":material/visibility: Sessione", ":material/bar_chart: Statistiche"])
    with t1:
        if concentrazione.available():
            focus_topic(ex)
            focus_live(ex["id"])
            focus_options()
        else:
            st.info("Per usare la webcam apri il tutor dall'app **Tutor AI** aggiornata: dal browser e dalle versioni precedenti dell'app non si può. "
                    "Se hai già aggiornato, chiudi e riapri l'app."
                    + (" La webcam richiede anche l'app nuova: scaricala da GitHub e sostituisci quella in Applicazioni." if config.SHARED else ""))
    with t2:
        focus_stats(ex)


def focus_topic(ex):
    """A quale argomento va il tempo misurato; «Ripeti» lo cambia da sé."""
    names = {c["id"]: c["title"] for c in db.chapters(con, ex["id"])}
    cur = concentrazione.topic()
    if cur not in names:
        cur = None
    key = f"fo_topic_{ex['id']}_{cur}"
    st.selectbox("Che cosa studi", [None, *names], index=[None, *names].index(cur), format_func=lambda i: names.get(i, "Nessun argomento in particolare"), key=key,
                 on_change=lambda: concentrazione.mark(st.session_state[key]),
                 help="Serve a sapere su quali argomenti ti distrai di più. Puoi cambiarlo anche a sessione aperta; quando apri un argomento in «Ripeti» cambia da solo.")


def fmt_clock(s: float) -> str:
    s = int(s)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def fmt_span(s: float) -> str:
    return fmt_min(s / 60) if s >= 60 else f"{round(s)} s"


def focus_send(action: str, exam_id: int | None = None):
    if not concentrazione.wait(concentrazione.send(action, exam_id)):
        st.session_state["focus_msg"] = "L'app non risponde: chiudila e riaprila."


@st.fragment(run_every=1)
def focus_live(eid: int):
    s = concentrazione.state()
    phase, ss = s["fase"], st.session_state
    was, ss["focus_phase"] = ss.get("focus_phase"), phase
    if was in ("attivo", "pausa", "lontano") and phase in ("fermo", "errore"):       # finita, anche dalla barra dei menu
        ss["focus_end"] = True
        st.rerun(scope="app")
    if msg := ss.pop("focus_msg", None):
        st.error(msg)
    with st.container(key="vetro_sguardo", border=True):
        if phase in ("fermo", "errore"):
            if phase == "errore":
                st.error(s.get("messaggio") or "La webcam non è partita.")
            a, b = st.columns([3, 1.2], vertical_alignment="center")
            ready = s.get("calibrato")
            a.markdown("### Pronto a studiare?\n" + ("Si comincia con un puntino da guardare per un paio di secondi." if ready else
                       "La prima volta segui con gli occhi dei puntini per circa 35 secondi. Per una mira migliore fai prima la calibrazione precisa.")
                       + " Poi puoi anche passare a un'altra app, la misura continua.")
            b.button("Inizia", type="primary", icon=":material/play_arrow:", width="stretch", on_click=focus_send, args=("avvia", eid))
            a, b, c = st.columns(3)
            a.button("Vedi dove guardo", icon=":material/my_location:", width="stretch", on_click=focus_send, args=("mirino",),
                     help="Un puntino segue i tuoi occhi sullo schermo per 30 secondi: serve a controllare che funzioni.")
            b.button("Calibrazione precisa", icon=":material/center_focus_strong:", width="stretch", on_click=focus_send, args=("calibra_lunga",),
                     help="Circa 2 minuti: gli stessi puntini da più distanze e posizioni. È quella che segue meglio i tuoi occhi quando ti sposti. "
                          "Si fa una volta sola, da rifare se cambi occhiali o luce.")
            c.button("Calibrazione breve", icon=":material/timer:", width="stretch", on_click=focus_send, args=("calibra",), help="Circa 35 secondi.")
        elif phase == "permesso":
            st.markdown("### Il Mac ti chiede il permesso\nPremi **Consenti** nella finestra che è comparsa, così l'app può usare la webcam.")
            st.button("Annulla", on_click=focus_send, args=("fine",))
        elif phase == "calibra":
            st.markdown("### Segui il puntino\nSiediti come quando studi e seguilo solo con gli occhi.")
            st.button("Annulla", on_click=focus_send, args=("fine",))
        elif phase == "mirino":
            st.markdown("### Il puntino segue i tuoi occhi\nGuarda in vari punti dello schermo, anche girando un po' la testa. Diventa arancione quando guardi fuori.")
            st.button("Chiudi", on_click=focus_send, args=("fine",))
        else:
            title = {"pausa": "Pausa del pomodoro" if pomodoro.in_break() else "In pausa", "lontano": "In pausa: non ti vedo da un po'"}.get(phase) or \
                ("Stai ripetendo a voce" if s.get("registra") else "Concentrato" if s["concentrato"] else "Ti sei distratto")
            icon = "pause_circle" if phase != "attivo" else "mic" if s.get("registra") else "visibility" if s["concentrato"] else "visibility_off"
            why = concentrazione.REASONS.get(s.get("motivo"), "") if phase == "attivo" and not s["concentrato"] else ""
            st.markdown(f"### :material/{icon}: {title}" + (f"\n{why}." if why else ""))
            c = st.columns(3)
            c[0].metric("Concentrato", fmt_clock(s["tempo_concentrato"]))
            c[1].metric("Non concentrato", fmt_clock(s["tempo_distratto"]))
            c[2].metric("Distrazioni", s["distrazioni"])
            a, b, _ = st.columns([1, 1, 1])
            if phase == "pausa":
                a.button("Riprendi", type="primary", icon=":material/play_arrow:", width="stretch", on_click=focus_send, args=("riprendi",))
            else:
                a.button("Pausa", icon=":material/pause:", width="stretch", on_click=focus_send, args=("pausa",))
            b.button("Termina", icon=":material/stop:", width="stretch", on_click=focus_send, args=("fine",))
        if phase != "errore" and s.get("messaggio"):
            st.warning(s["messaggio"])


def focus_changed(name: str, key: str):
    """Un'opzione è cambiata: vale subito, anche a sessione aperta."""
    concentrazione.save_options(**{name: st.session_state[key]})
    concentrazione.send("opzioni")


def focus_pick(kind: str, key: str):
    o = concentrazione.options()
    concentrazione.save_options(scelte=o["scelte"] | {kind: st.session_state[key]})
    concentrazione.send("opzioni")


def focus_files(kind: str, o: dict):
    """I file di un tipo di avviso: quali usare, aggiungerne, toglierne."""
    ss = st.session_state
    n = ss.get("fo_n", 0)
    files, cur, key = concentrazione.library(kind), o["scelte"].get(kind), f"fo_file_{kind}_{n}"
    many = kind == "suoneria"
    a, b, c = st.columns([4, 1.1, 0.6], vertical_alignment="bottom")
    if many:
        a.multiselect("Suoni, tutti insieme", list(files), default=list(files)[:1] if cur is None else [x for x in cur if x in files], placeholder="Scegli uno o più suoni",
                      key=key, on_change=focus_pick, args=(kind, key))
    elif files:
        names = [None, *files]
        a.selectbox(concentrazione.ALERTS[kind], names, index=names.index(cur) if cur in names else 0, format_func=lambda x: x or "Uno a caso ogni volta",
                    key=key, on_change=focus_pick, args=(kind, key))
    else:
        a.caption({"meme": "**Meme** · finché non aggiungi le tue immagini compare un cartello: «Torna sulla sbobina!».", "video": "**Video** · aggiungi quello che vuoi far partire."}[kind])
    with b.popover("Aggiungi", icon=":material/add:", width="stretch", key=f"fo_add_{kind}_{n}"):
        with st.form(f"fo_form_{kind}_{n}", border=False):
            ups = st.file_uploader({"meme": "Immagini dal tuo Mac", "video": "Video dal tuo Mac", "suoneria": "Suoni dal tuo Mac"}[kind], type=concentrazione.TYPES[kind],
                                   accept_multiple_files=True, key=f"fo_up_{kind}_{n}")
            done = st.form_submit_button("Aggiungi", type="primary", width="stretch")
        if done and ups:
            new = [concentrazione.add_file(kind, u.name, u.getvalue()) for u in ups]
            pick = [*(cur or []), *(x for x in new if x not in (cur or []))] if many else new[0] if len(new) == 1 else None
            concentrazione.save_options(scelte=o["scelte"] | {kind: pick})
            concentrazione.send("opzioni")
            ss["fo_n"] = n + 1
            st.rerun()
    mine = [x for x in files if concentrazione.is_mine(files[x])]
    if mine:
        with c.popover("", icon=":material/delete:", help="Togli un file", width="stretch", key=f"fo_del_{kind}_{n}"):
            for x in mine:
                if st.button(f"Togli «{x}»", key=f"fo_del_{kind}_{x}", width="stretch"):
                    concentrazione.remove_file(files[x])
                    ss["fo_n"] = n + 1
                    concentrazione.send("opzioni")
                    st.rerun()


def focus_options():
    o, ss = concentrazione.options(), st.session_state
    st.subheader("Quando ti distrai")
    with st.container(key="vetro_avviso", border=True):
        a, b = st.columns([4, 1.1], vertical_alignment="center")
        kinds = a.segmented_control("Che cosa succede", list(concentrazione.ALERTS), default=[k for k in o["avvisi"] if k in concentrazione.ALERTS], selection_mode="multi",
                                    format_func=concentrazione.ALERTS.get, key="fo_avvisi", label_visibility="collapsed", on_change=focus_changed, args=("avvisi", "fo_avvisi"))
        b.button("Prova", icon=":material/play_arrow:", width="stretch", disabled=not kinds, on_click=focus_send, args=("prova",))
        st.caption("Puoi sceglierne più di uno: partono insieme." if kinds else "Nessun avviso: l'app conta il tempo e basta.")
        for kind in [k for k in concentrazione.ALERTS if k in kinds]:
            focus_files(kind, o)
        if kinds:
            a, b = st.columns(2)
            waits = sorted({0.1, 0.2, 0.3, 0.5, 1, 1.5, 2, 3, 4, 5, 6, 8, 10, 15, 20, 30, 45, 60, float(o["attesa"])})
            a.select_slider("Avvisami dopo", waits, float(o["attesa"]), format_func=lambda x: f"{x:g} s".replace(".", ","), key="fo_attesa", on_change=focus_changed, args=("attesa", "fo_attesa"))
            if kinds != ["meme"]:
                b.slider("Volume", 0.05, 1.0, float(o["volume"]), 0.05, format="percent", key="fo_volume", on_change=focus_changed, args=("volume", "fo_volume"))
                st.segmented_control("Alla distrazione successiva audio e video", [False, True], default=bool(o["riprendi"]), required=True, key="fo_riprendi",
                                     format_func={False: "Ripartono da capo", True: "Riprendono da dove erano"}.get, on_change=focus_changed, args=("riprendi", "fo_riprendi"))
            if "video" in kinds:
                st.toggle("Fammi vedere il video per intero", o["intero"], key="fo_intero", on_change=focus_changed, args=("intero", "fo_intero"),
                          help="Se è spento il video si chiude appena torni a guardare lo schermo.")
    st.subheader("Come studi")
    with st.container(key="vetro_modo", border=True):
        st.toggle("Studio su carta o prendo appunti a mano", o["carta"], key="fo_carta", on_change=focus_changed, args=("carta", "fo_carta"),
                  help="Guardare in basso, verso il foglio, vale come concentrazione. L'app però non può distinguere il foglio dal telefono.")
        st.segmented_control("Sensibilità", ["bassa", "media", "alta"], default=o["sensibilita"], format_func=str.capitalize, key="fo_sens", required=True,
                             on_change=focus_changed, args=("sensibilita", "fo_sens"),
                             help="Se ti richiama mentre studi abbassala; se non si accorge che ti distrai alzala.")
    st.caption("Le immagini della webcam vengono analizzate sul Mac e buttate subito: non sono salvate né inviate. Conta dove guardano gli occhi, non dove è girata la testa. "
               "I tuoi clic, di cui l'app legge solo la posizione, tengono precisa la mira. Un'occhiata sotto i 2 secondi non conta, a meno che tu non abbia scelto un avviso più rapido. "
               "Mentre registri una ripetizione guardare altrove non è una distrazione. Se ti allontani per più di 5 minuti la sessione va in pausa da sola.")


def focus_stats(ex):
    a, b = st.columns([1.2, 1])
    mine = a.segmented_control("Esame", ["Questo esame", "Tutti"], default="Tutti", required=True, key="fs_exam", label_visibility="collapsed") == "Questo esame"
    days = b.segmented_control("Periodo", [7, 30, 90], default=7, required=True, key="fs_days", format_func=lambda d: f"{d} giorni", label_visibility="collapsed")
    everything = concentrazione.sessions(con, ex["id"] if mine else None)
    if not everything:
        st.info("Qui vedrai quanto tempo sei stato concentrato e quanto no, dopo la prima sessione.")
        return
    since = (today() - timedelta(days=days - 1)).isoformat()
    ss = [s for s in everything if s["started_at"] >= since]
    for label, group in (("Oggi", [s for s in ss if s["started_at"][:10] == today().isoformat()]), (f"Ultimi {days} giorni", ss)):
        t = concentrazione.totals(group)
        st.subheader(label)
        c = st.columns(4)
        c[0].metric("Concentrato", fmt_span(t["concentrato"]))
        c[1].metric("Non concentrato", fmt_span(t["distratto"]))
        c[2].metric("Quota di concentrazione", "—" if t["quota"] is None else f"{t['quota'] * 100:.0f}%")
        c[3].metric("Tratto più lungo", fmt_span(t["piu_lungo"]), help="Il tempo più lungo senza distrazioni.")
    if ss:
        focus_day_chart(concentrazione.by_day(ss, today(), days))
    why = concentrazione.reasons(ss)
    if why:
        st.subheader("Che cosa ti ha distratto")
        tot = sum(why.values())
        st.dataframe(pd.DataFrame([{"Motivo": k, "Tempo": fmt_span(v), "Quota": v / tot * 100} for k, v in why.items()]), hide_index=True, width="stretch",
                     column_config={"Quota": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f%%")})
    names = exam_labels(db.exams(con))
    focus_by_topic([s for s in concentrazione.sessions(con) if s["started_at"] >= since], ex["id"] if mine else None, names)
    st.subheader("Sessioni")
    by = {s["id"]: s for s in everything}

    def label(i: int) -> str:
        s = by[i]
        return f"{fmt_date(s['started_at'][:10])}, ore {s['started_at'][11:16]} · {fmt_span(s['focused_s'])} concentrato, {fmt_span(s['distracted_s'])} no"
    sid = st.selectbox("Sessione", list(by), format_func=label, label_visibility="collapsed")
    s = by[sid]
    focus_timeline(concentrazione.timeline(s))
    a, b = st.columns([5, 1], vertical_alignment="center")
    a.caption(" · ".join(x for x in (names.get(s["exam_id"]), f"{s['distractions']} distrazioni" if s["distractions"] != 1 else "1 distrazione",
                                     f"tratto più lungo {fmt_span(s['longest_s'])}", f"pausa {fmt_span(s['paused_s'])}" if s["paused_s"] >= 1 else "") if x))
    with b.popover("Elimina", width="stretch"):
        if st.button("Elimina questa sessione", type="primary"):
            concentrazione.delete(con, sid)
            st.rerun()


def focus_by_topic(ss: list[dict], exam_id: int | None, names: dict[int, str]):
    st.subheader("Per argomento")
    rows = concentrazione.by_topic(con, ss, exam_id)
    if not rows:
        st.caption("Scegli l'argomento in «Sessione», sotto «Che cosa studi», oppure aprilo in «Ripeti»: qui vedrai su quali ti distrai di più.")
        return
    split = concentrazione.to_split(rows)
    if split:
        with st.container(key="vetro_dividi", border=True):
            st.markdown("**Da dividere in sessioni più brevi**")
            for t in split[:3]:
                one = t["pagine"] / t["sessioni"] if t["pagine"] else 0
                pages = f", circa {f'{one:.1f}'.replace('.', ',')} pagine l'una" if one else ""
                how = f"{t['sessioni']} sessioni" if t["sessioni"] <= 6 else "sessioni"          # «16 sessioni» scoraggia e basta
                st.markdown(f"- **{t['argomento']}**: non sei concentrato per il {t['quota'] * 100:.0f}% del tempo, di solito il {t['solito'] * 100:.0f}%. "
                            f"Prova con {how} da {t['durata']} minuti{pages}.")
    many = exam_id is None and len({t["esame"] for t in rows}) > 1
    st.dataframe(pd.DataFrame([{"Argomento": t["argomento"]} | ({"Esame": names.get(t["esame"], "")} if many else {}) |
                               {"Tempo misurato": fmt_span(t["tempo"]), "Non concentrato": t["quota"] * 100, "Distrazioni lunghe": t["lunghe"],
                                "Ti distrai a lungo ogni": fmt_span(t["tempo"] / t["lunghe"]) if t["lunghe"] else "—"} for t in rows]),
                 hide_index=True, width="stretch", column_config={"Non concentrato": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f%%")})
    st.caption(f"Le distrazioni lunghe durano almeno {concentrazione.LONG} secondi. Per consigliarti come dividere un argomento servono almeno 20 minuti misurati.")


def focus_scale(names: list[str]):
    import altair as alt
    return alt.Scale(domain=names, range=[FOCUS_COLORS[n] for n in names])


def focus_day_chart(rows: list[dict]):
    import altair as alt
    names = ["Concentrato", "Non concentrato"]
    df = pd.DataFrame([{"giorno": r["giorno"].strftime("%d/%m"), "stato": n, "minuti": r[k] / 60, "tempo": fmt_span(r[k]), "ordine": i}
                       for r in rows for i, (n, k) in enumerate(zip(names, ("concentrato", "distratto")))])
    st.altair_chart(alt.Chart(df).mark_bar(size=min(26, 520 // len(rows))).encode(
        x=alt.X("giorno:N", title=None, sort=None, axis=alt.Axis(labelAngle=0, labelOverlap=True)),
        y=alt.Y("minuti:Q", title="minuti al giorno"), order="ordine:Q",
        color=alt.Color("stato:N", title=None, scale=focus_scale(names), legend=alt.Legend(orient="top")),
        tooltip=["giorno:N", "stato:N", "tempo:N"]).properties(height=240), width="stretch")


def focus_timeline(rows: list[dict]):
    import altair as alt
    df = pd.DataFrame(rows)
    if df.empty:
        return
    df["durata"] = [fmt_span((r["fine"] - r["inizio"]).total_seconds()) for r in rows]
    names = [n for n in FOCUS_COLORS if n in set(df["stato"])]
    st.altair_chart(alt.Chart(df).mark_bar(height=34).encode(
        x=alt.X("inizio:T", title=None, axis=alt.Axis(format="%H:%M", grid=False, tickCount=8), scale=alt.Scale(nice=False)), x2="fine:T",
        color=alt.Color("stato:N", title=None, scale=focus_scale(names), legend=alt.Legend(orient="top")),
        tooltip=["stato:N", "durata:N", alt.Tooltip("inizio:T", format="%H:%M:%S", title="dalle"), alt.Tooltip("fine:T", format="%H:%M:%S", title="alle")])
        .properties(height=130), width="stretch")


# ================================================================ pomodori
def page_pomodoro(ex):
    head("Pomodoro", "Studio e pause a tempo. Il conto va avanti anche se cambi pagina o passi a un'altra app, e un suono ti avvisa quando si cambia.")
    pomo_live(ex["id"])
    pomo_options()
    pomo_stats()


@st.fragment(run_every=1)
def pomo_live(eid: int):
    s, o, ss = pomodoro.current(), pomodoro.options(), st.session_state
    now = (s["fase"], s["in_pausa"]) if s else None
    if ss.get("pomo_seen", now) != now:                     # si aggiornano anche le statistiche sotto
        ss["pomo_seen"] = now
        st.rerun(scope="app")
    ss["pomo_seen"] = now
    with st.container(key="vetro_pomodoro", border=True):
        if not s:
            a, b = st.columns([3, 1.2], vertical_alignment="center")
            a.markdown(f"### Pronto a studiare?\n{o['studio']} minuti di studio, {o['pausa']} di pausa. "
                       f"Ogni {o['ogni']} pomodori la pausa è di {o['lunga']} minuti.")
            b.button("Inizia", type="primary", icon=":material/play_arrow:", width="stretch", on_click=pomodoro.start, args=(eid,))
            return
        study, ready = s["fase"] == "studio", s["fase"] == "pronto"
        icon = "pause_circle" if s["in_pausa"] else "menu_book" if study else "notifications_active" if ready else "coffee"
        st.markdown(f"### :material/{icon}: {pomodoro.NAMES[s['fase']]}" + (" · fermo" if s["in_pausa"] else ""))
        if ready:
            st.markdown("Quando sei pronto fai partire il prossimo pomodoro.")
        else:
            if o["vista"] != "cifre":
                st.markdown(pomodoro.dial(s["resta"], s["durata"], s["fase"], s["in_pausa"]), unsafe_allow_html=True)      # st.html toglie gli SVG
            if o["vista"] != "quadrante":
                st.markdown(f"<div class='orologio{' al-centro' if o['vista'] == 'tutti' else ''}'>{fmt_clock(s['resta'] + 0.99)}</div>", unsafe_allow_html=True)
            if o["vista"] == "cifre":
                st.progress(min(1.0, max(0.0, 1 - s["resta"] / s["durata"])))
        st.caption(f"Pomodoro {min(s['fatti'] + 1, o['ogni'])} di {o['ogni']}" if study or ready else f"{s['fatti']} di {o['ogni']} pomodori fatti, poi la pausa lunga"
                   if s["fase"] == "pausa" else "Giro completato: alzati, bevi, guarda lontano.")
        a, b, c = st.columns(3)
        if ready:
            a.button("Comincia", type="primary", icon=":material/play_arrow:", width="stretch", on_click=pomodoro.skip)
        elif s["in_pausa"]:
            a.button("Riprendi", type="primary", icon=":material/play_arrow:", width="stretch", on_click=pomodoro.resume)
        else:
            a.button("Ferma", icon=":material/pause:", width="stretch", on_click=pomodoro.pause)
        if not ready:
            b.button("Vai alla pausa" if study else "Torna a studiare", icon=":material/skip_next:", width="stretch", on_click=pomodoro.skip,
                     help="Il pomodoro interrotto non conta come completo, i minuti studiati sì." if study else None)
        c.button("Termina", icon=":material/stop:", width="stretch", on_click=pomodoro.stop)


@st.fragment(run_every=1)
def pomo_side():
    """Il conto nel menu, in tutte le altre pagine."""
    s = pomodoro.current()
    if not s:
        return
    with st.container(key="vetro_pomo_menu", border=True):
        a, b = st.columns([3, 1], vertical_alignment="center")
        name = pomodoro.NAMES[s["fase"]]
        a.markdown(f"**{name}**" if s["fase"] == "pronto" else f"**{fmt_clock(s['resta'] + 0.99)}** · {name}{' (fermo)' if s['in_pausa'] else ''}")
        act, icon, tip = (pomodoro.skip, "play_arrow", "Comincia il prossimo pomodoro") if s["fase"] == "pronto" else \
            (pomodoro.resume, "play_arrow", "Riprendi") if s["in_pausa"] else (pomodoro.pause, "pause", "Ferma il conto")
        b.button("", icon=f":material/{icon}:", key="pomo_side_btn", help=tip, width="stretch", on_click=act)


def pomo_options():
    o = pomodoro.options()

    def number(col, label: str, name: str, low: int, high: int, **kw):
        key = f"po_{name}"
        col.number_input(label, low, high, int(o[name]), key=key, on_change=lambda: pomodoro.save_options(**{name: st.session_state[key]}), **kw)
    st.subheader("Opzioni")
    with st.container(key="vetro_durate", border=True):
        st.segmented_control("Come vedere il tempo", list(pomodoro.VIEWS), default=o["vista"], required=True, format_func=pomodoro.VIEWS.get, key="po_vista",
                             on_change=lambda: pomodoro.save_options(vista=st.session_state["po_vista"]),
                             help="Il quadrante è come un timer da cucina: lo spicchio colorato è il tempo che resta.")
        c = st.columns(4)
        number(c[0], "Studio (minuti)", "studio", 1, 180, step=5)
        number(c[1], "Pausa (minuti)", "pausa", 1, 60)
        number(c[2], "Pausa lunga (minuti)", "lunga", 1, 120, step=5)
        number(c[3], "Pausa lunga ogni", "ogni", 2, 12, help="Dopo quanti pomodori arriva la pausa lunga.")
        for name, label, tip in (("da_solo", "Dopo la pausa ricomincia da solo", "Se è spento, a fine pausa il conto aspetta che tu prema «Comincia»."),
                                 ("suono", "Suono a ogni cambio", None)):
            st.toggle(label, o[name], key=f"po_{name}", help=tip, on_change=lambda n=name: pomodoro.save_options(**{n: st.session_state[f"po_{n}"]}))
    st.caption("Le nuove durate valgono dalla fase successiva." + (" Se hai una sessione di «Concentrazione» aperta, nelle pause si ferma anche quella: "
               "webcam spenta, nessun avviso, e il tempo non conta come distrazione. Riparte con lo studio." if concentrazione.available() else ""))


def pomo_stats():
    rows = pomodoro.by_day(today())
    st.subheader("Quanto hai studiato")
    c = st.columns(3)
    c[0].metric("Pomodori oggi", rows[-1]["pomodori"])
    c[1].metric("Studio oggi", fmt_span(rows[-1]["secondi"]))
    c[2].metric("Ultimi 7 giorni", fmt_span(sum(r["secondi"] for r in rows)))
    if any(r["secondi"] for r in rows):
        import altair as alt
        df = pd.DataFrame([{"giorno": r["giorno"].strftime("%d/%m"), "minuti": r["secondi"] / 60, "tempo": fmt_span(r["secondi"]), "pomodori": r["pomodori"]} for r in rows])
        st.altair_chart(alt.Chart(df).mark_bar(size=26, color=FOCUS_COLORS["Concentrato"]).encode(
            x=alt.X("giorno:N", title=None, sort=None, axis=alt.Axis(labelAngle=0)), y=alt.Y("minuti:Q", title="minuti al giorno"),
            tooltip=["giorno:N", "tempo:N", "pomodori:Q"]).properties(height=220), width="stretch")


# ======================================================================== lettura
def page_read(ex):
    ss, eid = st.session_state, ex["id"]
    head("Leggi")
    if msg := ss.pop("last_done", None):
        st.success(msg)
    chs = db.chapters(con, eid)
    if not chs:
        st.info("Nessun argomento.")
        return
    by = {c["id"]: c for c in chs}
    ids = list(by)
    if ss.get("chapter_id") not in by:
        todo = next_in_queue(ex)
        ss["chapter_id"] = todo["id"] if todo else ids[0]
    k = ids.index(ss["chapter_id"])
    c1, c2, c3, c4 = st.columns([7, 0.8, 0.8, 1.6], vertical_alignment="bottom")
    cid = c1.selectbox("Argomento", ids, index=k, format_func=lambda i: by[i]["title"])
    if c2.button("", icon=":material/chevron_left:", key="rd_prev", help="Argomento precedente", disabled=k == 0, width="stretch"):
        goto("Leggi", chapter_id=ids[k - 1])
    if c3.button("", icon=":material/chevron_right:", key="rd_next", help="Argomento successivo", disabled=k == len(ids) - 1, width="stretch"):
        goto("Leggi", chapter_id=ids[k + 1])
    if c4.button("Ripeti", icon=":material/mic:", key="rd_rep", type="primary", width="stretch"):
        goto("Ripeti", chapter_id=cid)
    ss["chapter_id"] = cid
    if concentrazione.available():
        concentrazione.mark(cid)
    without = [c for c in chs if not reader.source(con, c)]
    if without:
        read_attach(ex, by[cid], without)
    read_view(cid)


def read_attach(ex, ch: dict, without: list[dict]):
    """Collega i PDF agli argomenti creati prima che l'app li conservasse. Non cambia testi, piano e ripassi."""
    ss, eid, some = st.session_state, ex["id"], ch["id"] in {c["id"] for c in without}
    n = len(without)
    with st.expander(f":material/picture_as_pdf: Collega i PDF delle sbobine ({'manca 1 argomento' if n == 1 else f'mancano {n} argomenti'})", expanded=some):
        st.caption("L'app aveva tenuto solo il testo. Carica gli stessi PDF usati per creare l'esame: riconosce da sola le pagine di ogni argomento. "
                   "Argomenti, piano, ripassi e parti già segnate restano come sono. Intanto puoi leggere e segnare il testo qui sotto.")
        ups = st.file_uploader("PDF delle sbobine", type=["pdf"], accept_multiple_files=True, key=f"rd_up{eid}_{ss.get('rd_v', 0)}")
        if st.button("Collega", type="primary", disabled=not ups, key="rd_link"):
            with st.spinner("Cerco le pagine di ogni argomento…"):
                done = keep_pdfs(eid, ups)
            ss["rd_v"] = ss.get("rd_v", 0) + 1
            ss["last_done"] = f"Argomenti collegati: {done} su {n}." + (
                "" if done == n else " Per gli altri carica il PDF che manca, oppure scegli le pagine a mano qui sotto.")
            st.rerun()
        fs = reader.files(con, eid)
        if some and fs:
            st.markdown(f"**Oppure scegli a mano le pagine di «{ch['title']}»**")
            c1, c2, c3, c4 = st.columns([4, 1.3, 1.3, 1.4], vertical_alignment="bottom")
            f = c1.selectbox("PDF", fs, format_func=lambda f: f["name"], key="rd_f")
            a = c2.number_input("Da pagina", 1, f["pages"], min(ch["page_from"] or 1, f["pages"]), key=f"rd_a{ch['id']}_{f['id']}")
            b = c3.number_input("A pagina", 1, f["pages"], min(ch["page_to"] or 1, f["pages"]), key=f"rd_b{ch['id']}_{f['id']}")
            if c4.button("Usa queste", disabled=b < a, width="stretch"):
                reader.attach(con, ch, f["id"], int(a), int(b))
                st.rerun()


def read_save():
    """Salva i segni arrivati dal lettore, anche se nel frattempo si è passati a un altro argomento o a un'altra pagina."""
    ss = st.session_state
    got = ss.get("rd_lettore")
    if got and got["seq"] != ss.get("rd_ack") and (ch := db.chapter(con, got["cid"])):
        reader.save_marks(con, ch, got["marks"])
        ss["rd_ack"] = got["seq"]
        done = checkpoint.rows(con, ch) if got.get("fai") else []
        if got.get("fai") == "ripeti":
            ss["ck_open"] = ch["id"]
        elif got.get("fai") == "avanti" and done:
            checkpoint.set_seen(con, done[-1]["id"])
        elif got.get("fai") == "mancato" and done:
            checkpoint.add_missed(con, ch, done[-1], [str(t) for t in got.get("testi") or []])


@st.fragment
def read_view(cid: int):
    """Il lettore, in un riquadro che si aggiorna da solo: segnare una frase non ricarica la pagina."""
    ss, ch = st.session_state, db.chapter(con, cid)
    pdf = bool(reader.source(con, ch))
    read_save()                 # prima di ridisegnare: i segni nuovi si vedono subito anche qui
    with st.container(horizontal=True, vertical_alignment="center"):
        text_mode = pdf and st.segmented_control("Vista", ["PDF", "Testo"], default="PDF", key=f"rd_mode{cid}", label_visibility="collapsed",
                                                 help="«Testo» serve per le pagine scansionate, dove sul PDF non si può sottolineare") == "Testo"
        on = check_controls(ch)
    here = None
    if on:
        covered, here = check_card(ch)
        if covered:             # niente testo, neanche nei riepiloghi qui sotto
            return
    with st.container(key="lettore"):
        reader.view(con, ch, ss.get("rd_ack") or "", bool(text_mode), "rd_lettore", here)
    s = reader.summary(con, ch)
    n, k = len(s["non_chiesto"]), len(s["importante"])
    st.caption(f"Importanti: {k} · Non le chiedono: {n}" + (f", il {s['quota'] * 100:.0f}% dell'argomento. DeepSeek sa che le salti apposta." if n else ""))
    if s["quota"] >= 0.95:
        st.info("Hai segnato quasi tutto l'argomento come non chiesto: non uscirà nella simulazione. Se non vuoi più ripassarlo, sospendilo in «Ripeti».")
    if s["persi"]:
        st.warning(f"Parti segnate che non ritrovo nel testo dell'argomento: {len(s['persi'])}. Quelle non chieste le mando lo stesso a DeepSeek come citazione.")
    if n and (m := sum(x["chapter_id"] == cid for x in mistakes.listing(con, ch["exam_id"], "attivo"))):
        st.caption(f"In «Errori» ci sono {m} domande su questo argomento, scritte prima: se riguardano parti che non chiedono, toglile da lì.")
    if k or n:
        with st.expander("Rivedi le parti segnate"):
            for title, items in (("Importanti", s["importante"]), ("Non le chiedono", s["non_chiesto"])):
                if items:
                    st.markdown(f"**{title}**")
                    for x in items:
                        st.text(x if len(x) < 400 else x[:400] + "…")


# ------------------------------------------------------------------ checkpoint
def check_controls(ch: dict) -> bool:
    """Interruttore e impostazioni. Negli argomenti già studiati i checkpoint partono spenti: servono al primo studio, non ai ripassi."""
    ss, o, new, key = st.session_state, checkpoint.options(), ch["due"] is None, f"ck_on{ch['id']}"

    def switch():
        ss.pop("ck_open", None)
        if new:
            checkpoint.save_options(attivi=ss[key])
    on = st.toggle("Checkpoint", o["attivi"] and new, key=key, on_change=switch,
                   help="A fine sezione il testo si copre, ripeti ciò che ricordi e controlli che cosa manca. Non conta come ripasso.")
    if on:
        with st.popover("Regola", icon=":material/tune:"):
            st.segmented_control("Lunghezza delle sezioni", list(sezioni.SIZES), default=o["sezioni"], format_func=str.capitalize, key="ck_size", required=True,
                                 on_change=lambda: checkpoint.save_options(sezioni=ss["ck_size"]),
                                 help="Le sezioni seguono i titoli della sbobina e i cambi di argomento: qui scegli quanto unire o dividere. "
                                      "Vale dalla sezione che stai leggendo; quelle già fatte restano.")
            st.toggle("Controlla con DeepSeek", o["deepseek"] and has_key(), key="ck_ai", disabled=not has_key(),
                      on_change=lambda: checkpoint.save_options(deepseek=ss["ck_ai"]),
                      help="Trova anche i cambi di argomento dove la sbobina non ha titoli, una volta sola. Se è spento confronti tu con il testo e segni "
                           "le frasi che ti mancavano: non consuma niente.")
            if checkpoint.rows(con, ch):
                st.button("Ricomincia i checkpoint di questo argomento", icon=":material/restart_alt:", on_click=check_restart, args=(ch["id"],))
    return on


def check_name(name: str) -> str:
    """Il titolo viene dalla sbobina: i suoi simboli non devono diventare formattazione."""
    return re.sub(r"([\\`*_\[\]$~:#])", r"\\\1", name)


def check_restart(cid: int):
    checkpoint.restart(con, cid)
    for k in ("ck_open", "ck_fail", "ck_msg", "ck_go"):
        st.session_state.pop(k, None)


def check_card(ch: dict) -> tuple[bool, dict | None]:
    """Il riquadro sopra il lettore, secondo il momento. Ritorna (testo coperto?, che cosa deve mostrare il lettore)."""
    ss, cid = st.session_state, ch["id"]
    if has_key() and cid not in ss.setdefault("ck_split", set()) and checkpoint.to_split(con, ch):
        ss["ck_split"].add(cid)             # se non riesce non si riprova a ogni clic: valgono i confini trovati dall'app
        try:
            with st.spinner("Divido l'argomento in sezioni…"):
                sezioni.find(con, ch)
        except Exception as e:
            st.caption(f"DeepSeek non ha diviso l'argomento, l'ho diviso senza: {deepseek.explain_error(e)}")
    s = checkpoint.sections(con, ch)
    done, now = s["fatte"], s["ora"]
    if ss.get("ck_open") not in (cid, None):
        ss.pop("ck_open")
    if not s["di"]:
        return False, None
    if done and not done[-1]["seen"]:
        ss.pop("ck_open", None)
        return False, check_review(ch, done[-1], len(done), s["di"], bool(now))
    if now:
        if ss.get("ck_open"):
            check_recite(ch, now, s)
            return True, None
        if not done:
            st.caption(f"Leggi fino al segno di fine sezione (sono {s['di']}), poi copri il testo e ripeti ciò che ricordi."
                       if s["di"] > 1 else "Leggi l'argomento, poi copri il testo e ripeti ciò che ricordi.")
        return False, {"n": s["n"], "di": s["di"], "fine": now[1], "titolo": checkpoint.title(con, ch, *now), "fase": "leggi", "punti": []}
    left = checkpoint.missed(con, ch, done)
    if ss.get("ck_open") and left:
        check_final(ch, left)
        return True, None
    ss.pop("ck_open", None)
    return False, check_end(ch, done, left)


def check_input(key: str) -> tuple[object, str]:
    """(registrazione, testo scritto): si ripete a voce o per iscritto, come l'ultima volta."""
    how = st.segmented_control("Come ripeti", ["A voce", "Per iscritto"], default=checkpoint.options().get("come", "A voce"), key=f"ck_how{key}", required=True,
                               label_visibility="collapsed", on_change=lambda: checkpoint.save_options(come=st.session_state[f"ck_how{key}"]))
    if how == "A voce":
        return st.audio_input("Premi il microfono, ripeti, poi premi stop", key=f"ck_rec{key}"), ""
    return None, st.text_area("Scrivi ciò che ricordi", height=180, key=f"ck_txt{key}", placeholder="Anche solo per punti, con parole tue").strip()


def check_heard(audio, text: str) -> str | None:
    """Il testo di ciò che è stato ripetuto. La registrazione serve solo a questo e non si conserva. None: non è riuscito, il motivo è già a schermo."""
    if not audio:
        return text
    path = save_audio(audio, "checkpoint")
    try:
        with st.spinner("Trascrivo…"):
            tr = transcribe(path)
    except Exception as e:
        st.error(f"Non riesco a trascrivere la registrazione: {e}")
        return None
    finally:
        Path(path).unlink(missing_ok=True)
    if not tr.words:
        st.warning("Nessun parlato riconosciuto: controlla il microfono e riprova.")
        return None
    return tr.text


def check_compare(key: str, ask, skip=None) -> tuple[bool, str, object] | None:
    """Voce o testo, poi il confronto. Ritorna (con DeepSeek?, ciò che è stato detto, risposta di ask) quando è pronto.
    skip: che cosa fare con «Salta questa sezione»."""
    ss, ai = st.session_state, checkpoint.options()["deepseek"] and has_key()
    audio, text = check_input(key)
    fail = ss.get("ck_fail") if (ss.get("ck_fail") or {}).get("key") == key else None
    with st.container(horizontal=True):
        go = st.button("Controlla che cosa manca" if ai else "Confronta con il testo", type="primary", disabled=ai and not (audio or text), key=f"ck_do{key}")
        st.button("Torna a leggere", key=f"ck_back{key}", on_click=lambda: ss.pop("ck_open", None))
        if skip:
            st.button("Salta questa sezione", key=f"ck_skip{key}", on_click=skip)
    again = alone = False
    if fail and not go:
        st.error(fail["msg"])
        with st.container(horizontal=True):
            again = st.button("Riprova", key=f"ck_again{key}", type="primary", help="Non serve ripetere di nuovo")
            alone = st.button("Confronta da solo", key=f"ck_alone{key}")
    if not (go or again or alone):
        return None
    heard = check_heard(audio, text) if go else fail["heard"]
    if heard is None:
        return None
    if alone or not ai:
        ss.pop("ck_fail", None)
        return False, heard, None
    try:
        with st.spinner("Confronto con la sbobina…"):
            res = ask(heard)
    except Exception as e:
        ss["ck_fail"] = {"key": key, "heard": heard, "msg": deepseek.explain_error(e)}
        st.rerun()
    ss.pop("ck_fail", None)
    return True, heard, res


def check_recite(ch: dict, now: tuple[int, int], s: dict):
    """Testo coperto: si ripete la sezione appena letta."""
    ss, (a, b) = st.session_state, now
    with st.container(border=True, key="vetro_checkpoint"):
        st.caption(f"Sezione {s['n']} di {s['di']} · testo coperto")
        if name := checkpoint.title(con, ch, a, b):
            st.markdown(f"**{check_name(name)}**")
        st.markdown("### Che cosa ricordi?\nRipeti i punti principali con parole tue. Basta un minuto.")
        got = check_compare(f"{ch['id']}_{a}", lambda heard: checkpoint.check(con, ch, a, b, heard), skip=lambda: check_skip(ch, a, b))
    if got:
        ai, heard, res = got
        checkpoint.save(con, ch, a, b, "deepseek" if ai else "da solo", heard, res["punti"] if ai else [], res["commento"] if ai else "")
        ss.pop("ck_open", None)
        ss.pop("ck_go", None)
        st.rerun()


def check_skip(ch: dict, a: int, b: int):
    checkpoint.save(con, ch, a, b, "saltata", seen=True)
    st.session_state.pop("ck_open", None)


def check_redo(row_id: int, cid: int):
    con.execute("DELETE FROM checkpoints WHERE id=?", (row_id,))
    con.commit()
    st.session_state["ck_open"] = cid


def check_drop(row: dict, i: int):
    checkpoint.set_points(con, row["id"], [p for k, p in enumerate(row["points"]) if k != i])


def check_look(pid: str):
    ss = st.session_state
    ss["ck_go"] = {"id": pid, "volta": (ss.get("ck_go") or {}).get("volta", 0) + 1, "scorri": True}


def check_points(items: list[tuple[str, dict, dict, int]], first: bool) -> dict:
    """Elenco dei punti mancati, ognuno con il rimando alla sbobina. items: (id, punto, riga, posizione).
    first: all'inizio il lettore va da solo al primo punto."""
    for pid, p, row, i in items:
        with st.container(horizontal=True, vertical_alignment="center"):
            with st.container(width="stretch"):
                if p["tipo"] == "errore":
                    st.markdown(":orange[:material/error:] " + (f"Hai detto: _{p['detto']}_ → " if p["detto"] else "") + f"**{p['punto']}**")
                else:
                    st.markdown(f":material/radio_button_unchecked: {p['punto']}")
                if p.get("nota"):
                    st.caption(p["nota"])
            if p["start"] is not None:
                st.button("Vedi", key=f"ck_see{pid}", icon=":material/find_in_page:", help="Mostra il punto nella sbobina", on_click=check_look, args=(pid,))
            st.button("", key=f"ck_del{pid}", icon=":material/close:", help="Togli: lo sapevo, o non mi serve", on_click=check_drop, args=(row, i))
    shown = [{"id": pid, "start": p["start"], "end": p["end"]} for pid, p, _, _ in items if p["start"] is not None]
    look = st.session_state.get("ck_go")
    if not (look and any(x["id"] == look["id"] for x in shown)):
        look = {"id": shown[0]["id"], "volta": shown[0]["id"]} if shown and first else None
    return {"punti": shown, "vai": look}


def check_review(ch: dict, row: dict, n: int, total: int, more: bool) -> dict:
    """Testo di nuovo visibile: che cosa mancava nella sezione."""
    items = [(f"{row['id']}_{i}", p, row, i) for i, p in checkpoint.visible(con, ch, row)]
    ai = row["mode"] == "deepseek"
    with st.container(border=True, key="vetro_checkpoint"):
        name = checkpoint.title(con, ch, row["start"], row["stop"])
        st.caption(f"Sezione {n} di {total}" + (f" · {check_name(name)}" if name else ""))
        k = len(items)
        if ai:
            st.markdown("### " + ("C'è tutto l'essenziale" if not k else "Da rivedere: 1 punto" if k == 1 else f"Da rivedere: {k} punti"))
            if row["comment"]:
                st.markdown(row["comment"])
        else:
            st.markdown("### Confronta con il testo\nRileggi la sezione. Con «Mi mancava», nella barra del lettore, trascina sulle frasi che avevi dimenticato: "
                        "tornano a fine argomento.")
        look = check_points(items, first=True)
        if row["heard"]:
            with st.expander("Che cosa hai detto", expanded=not ai):
                st.text(row["heard"])
        with st.container(horizontal=True):
            st.button("Sezione successiva" if more else "Continua", type="primary", key=f"ck_next{row['id']}", on_click=checkpoint.set_seen, args=(con, row["id"]))
            st.button("Ripeti di nuovo questa sezione", key=f"ck_redo{row['id']}", on_click=check_redo, args=(row["id"], ch["id"]))
    return {"n": n, "di": total, "fine": row["stop"], "titolo": name, "fase": "rivedi", **look}


def check_final(ch: dict, left: list[dict]):
    """Fine argomento, testo coperto: tornano solo i punti mancati."""
    ss, cid = st.session_state, ch["id"]
    key = f"{cid}_f{left[0]['riga']}_{len(left)}_{ss.get('ck_round', 0)}"
    with st.container(border=True, key="vetro_checkpoint"):
        st.caption("Punti mancati · testo coperto")
        if ss.get("ck_self") == key:                    # confronto da solo: la risposta accanto a ogni domanda
            st.markdown("### Quali sapevi?")
            knew = [st.checkbox(f"**{checkpoint.cue(ch, p)}**  \n{checkpoint.passage(ch, p) or p['punto']}", key=f"ck_ok{key}_{i}") for i, p in enumerate(left)]
            if st.button("Salva", type="primary", key=f"ck_save{key}"):
                check_close(ch, left, [{"sa": k} for k in knew])
            return
        st.markdown("### " + ("Rispondi a questa domanda" if len(left) == 1 else f"Rispondi a queste {len(left)} domande") +
                    ("" if len(left) == 1 else "\nTutte insieme, nell'ordine che preferisci."))
        st.markdown("\n".join(f"{i}. {checkpoint.cue(ch, p)}" for i, p in enumerate(left, 1)))
        got = check_compare(key, lambda heard: checkpoint.recheck(ch, left, heard))
    if got and got[0]:
        check_close(ch, left, got[2])
    elif got:
        ss["ck_self"] = key
        st.rerun()


def check_close(ch: dict, left: list[dict], results: list[dict]):
    ss = st.session_state
    checkpoint.answer(con, ch, left, results)
    ss["ck_msg"] = ch["id"], sum(bool(r["sa"]) for r in results), len(left)
    ss["ck_round"] = ss.get("ck_round", 0) + 1
    for k in ("ck_open", "ck_self", "ck_go"):
        ss.pop(k, None)
    st.rerun()


def check_end(ch: dict, done: list[dict], left: list[dict]) -> dict:
    """Sezioni finite: i punti ancora da recuperare, poi la ripetizione orale completa."""
    ss, cid, by = st.session_state, ch["id"], {r["id"]: r for r in done}
    with st.container(border=True, key="vetro_checkpoint"):
        st.markdown("### " + ("Sezioni finite" if not left else "Resta 1 punto da recuperare" if len(left) == 1 else f"Restano {len(left)} punti da recuperare"))
        if (ss.get("ck_msg") or [None])[0] == cid:
            _, ok, n = ss["ck_msg"]
            st.markdown(f"Recuperati adesso: {ok} su {n}.")
        if not left:
            st.markdown("Ora ripeti l'argomento intero a voce, come all'orale: è quella la ripetizione che dà il voto e programma i ripassi.")
        look = check_points([(f"{p['riga']}_{p['pos']}", p, by[p["riga"]], p["pos"]) for p in left], first=False)
        with st.container(horizontal=True):
            if left:
                st.button("Copri il testo e ripassali", type="primary", key=f"ck_fin{cid}", on_click=lambda: ss.update(ck_open=cid))
            if st.button("Ripeti l'argomento intero", icon=":material/mic:", type="secondary" if left else "primary", key=f"ck_rep{cid}"):
                goto("Ripeti", chapter_id=cid)
    return {"n": 0, "di": 0, "fine": len(ch["text"]), "fase": "finito", **look}


# ======================================================================== navigazione
EXAM_PAGES = {"Oggi": page_today, "Leggi": page_read, "Ripeti": page_repeat, "Pomodoro": page_pomodoro, "Errori": page_mistakes, "Simulazione d'esame": page_oral,
              "Piano": page_plan, "Argomenti": page_topics, "Domande d'esame": page_asked, "Scheda finale": page_sheets,
              "Statistiche": page_stats, "Simulatore": page_simulator, "Tutti gli esami": lambda ex: page_all(), "Opzioni": page_options}
if sys.platform == "darwin" or concentrazione.available():      # la webcam la usa solo l'app per Mac
    EXAM_PAGES["Concentrazione"] = lambda ex: page_focus(ex)
OTHER_PAGES = {"Nuovo esame": lambda ex: page_new_exam(), "Consumo token": lambda ex: page_tokens(), "DeepSeek": page_deepseek,
               "Guida iniziale": lambda ex: page_guide(ex)}
MENU = {"Studio": {"Oggi": "today", "Leggi": "menu_book", "Ripeti": "mic", "Errori": "healing", "Simulazione d'esame": "school", "Pomodoro": "timer", "Concentrazione": "visibility"},
        "Preparazione": {"Piano": "calendar_month", "Argomenti": "library_books", "Domande d'esame": "quiz", "Scheda finale": "description"},
        "Andamento": {"Statistiche": "trending_up", "Simulatore": "science", "Tutti gli esami": "explore"},
        "Impostazioni": {"Opzioni": "tune", "Nuovo esame": "add_circle", "Consumo token": "toll", "DeepSeek": "smart_toy", "Guida iniziale": "rocket_launch"}}


def open_page(name: str):
    st.session_state["page"] = name


def menu(pages: list[str], current: str, badges: dict[str, int]):
    """Il menu laterale, a gruppi; accanto al nome il numero di cose da fare."""
    with st.container(key="nav"):
        for group, entries in MENU.items():
            entries = {n: i for n, i in entries.items() if n in pages}
            if entries:
                st.caption(group)
            for name, icon in entries.items():
                st.button(name + (f" :red-badge[{badges[name]}]" if badges.get(name) else ""), icon=f":material/{icon}:", key=f"nav_{name}",
                          type="primary" if name == current else "secondary", width="stretch", on_click=open_page, args=(name,))


def theme_choice():
    """Chiaro, scuro o come il computer: vale per tutta l'app e resta scelto."""
    st.session_state["tema"] = tema.current()
    st.segmented_control("Tema", list(tema.NAMES), format_func=tema.NAMES.get, key="tema", required=True, width="stretch", label_visibility="collapsed",
                         on_change=lambda: tema.choose(st.session_state["tema"]))


keep_new_exam_form()
read_save()
if "goto" in st.session_state:
    st.session_state["page"] = st.session_state.pop("goto")

saved_exams = db.exams(con)
exs = [e for e in saved_exams if e["options"]["attivo"]]
with st.sidebar:
    ex = None
    if exs:
        ids = [e["id"] for e in exs]
        cur = st.session_state.get("exam_id")
        eid = st.selectbox("Esame", ids, label_visibility="collapsed", index=ids.index(cur) if cur in ids else 0,
                           format_func=lambda i: next(e["name"] for e in exs if e["id"] == i))
        if eid != cur:
            st.session_state.pop("pending", None)
        st.session_state["exam_id"] = eid
        ex = db.exam(con, eid)
        if adapt.needs_daily_adapt(con, eid, today()):
            r = adapt.adapt(con, eid, today(), "giorni saltati")
            ex = db.exam(con, eid)
            st.toast(f"Piano riadattato: {r['nuovi_spostati']} argomenti rimasti indietro ridistribuiti da oggi.")
        st.caption(countdown(ex))
        if len(multi.active(exs, today())) > 1 and not multi.combined(con, today()):
            st.caption("Più esami in arrivo: vedi «Tutti gli esami».")
    if off := len(saved_exams) - len(exs):
        st.caption("1 esame disattivato: lo riattivi in «Tutti gli esami»." if off == 1 else f"{off} esami disattivati: li riattivi in «Tutti gli esami».")
    pages = (list(EXAM_PAGES) if ex else ["Tutti gli esami"] if saved_exams else []) + list(OTHER_PAGES)      # tutti spenti: da lì si riaccendono
    if st.session_state.get("page") not in pages:
        st.session_state["page"] = pages[0] if saved_exams or deepseek.setting("guida_fatta") else "Guida iniziale"
    page = st.session_state["page"]
    if ex:
        mistakes.collect(con, ex["id"])         # prima di contarli, altrimenti il numero arriva in ritardo
    menu(pages, page, {"Errori": len(mistakes.queue(con, ex["id"], today())) + len(mistakes.listing(con, ex["id"], "nuovo"))} if ex else {})
    if page != "Pomodoro" and pomodoro.current():
        pomo_side()
    st.divider()
    theme_choice()
    cm = deepseek.current_model()
    st.caption(("DeepSeek V4.1 Flash" if cm == "deepseek-flash" else cm) + f"  \nWhisper: {model_name()}"
               + (f"  \nVersione {release.current()}" if config.SHARED else ""))
    if config.SHARED and (up := update_ready()):
        if st.button(f"Aggiorna alla versione {up['versione']}", type="primary", icon=":material/system_update_alt:", width="stretch"):
            update_dialog(up)
    if mc := st.session_state.get("model_check"):
        (st.success if deepseek.is_v41_flash(mc) else st.warning)(f"Risponde: `{mc}`")
    if not has_key():
        st.warning("Manca la chiave DeepSeek: aggiungila in «Guida iniziale».")

(EXAM_PAGES | OTHER_PAGES)[page](ex)
