"""Simulazione d'esame orale e risposte alle domande del professore.

Simulazione: l'app estrae a sorpresa alcuni argomenti (più spesso quelli deboli, ad alta priorità o che stai
dimenticando). Per ognuno rispondi a voce alla domanda d'apertura, poi il commissario (DeepSeek) fa domande di
approfondimento su ciò che hai detto. Alla fine ogni argomento è valutato con la griglia e il voto è uno solo.
Lo stato è un dizionario salvato nel database dopo ogni risposta: si può interrompere e riprendere.

Stato: {"approfondimenti": n, "argomenti": [{"cid", "titolo", "turni": [{"domanda", "risposta"}], "chieste": bool,
"ev", "m", "ann"}]}; risposta = None (da dare), {"saltata": True} oppure {"tr", "ann", "audio"}.
"""
from __future__ import annotations

import random
from concurrent.futures import ThreadPoolExecutor

from . import deepseek, evaluate, fluency
from .transcribe import Transcript, Word

PRIORITY = {"alta": 3.0, "media": 2.0, "bassa": 1.0}
NO_ANSWER = "(lo studente non ha saputo rispondere)"


# ------------------------------------------------------------------ estrazione
def draw_weight(ch: dict, recall: float | None = None, recent: bool = False) -> float:
    """Probabilità relativa di uscire: priorità × debolezza (voto basso o ricordo basso) × quante volte
    è stato chiesto davvero all'esame (ch["chiesto"]); meno se è uscito da poco."""
    w = PRIORITY.get(ch.get("priority"), 2.0)
    if ch.get("last_score") is not None:
        w *= 1 + 2 * (1 - ch["last_score"] / 100)
    if recall is not None:
        w *= 1 + (1 - recall)
    w *= 1 + 0.4 * min(ch.get("chiesto", 0), 5)
    return w * (0.3 if recent else 1.0)


def draw(chapters: list[dict], n: int, recalls: dict[int, float | None] | None = None, recent: set[int] | None = None,
         rnd: random.Random | None = None) -> list[dict]:
    rnd, pool, out = rnd or random.Random(), list(chapters), []
    recalls, recent = recalls or {}, recent or set()
    while pool and len(out) < n:
        c = rnd.choices(pool, [draw_weight(c, recalls.get(c["id"]), c["id"] in recent) for c in pool])[0]
        pool.remove(c)
        out.append(c)
    return out


def subject_of(title: str) -> str:
    """Materia del capitolo: l'indice intitola i capitoli «Materia · Argomento»; "" se non c'è."""
    head, sep, _ = title.partition(" · ")
    return head.strip() if sep else ""


def by_subject(chapters: list[dict]) -> dict[str, list[dict]]:
    """Capitoli per materia, nell'ordine delle sbobine."""
    out: dict[str, list[dict]] = {}
    for c in chapters:
        out.setdefault(subject_of(c["title"]), []).append(c)
    return out


def default_counts(subjects: list[str]) -> list[int]:
    """Argomenti proposti per materia: tre in tutto, almeno uno ciascuna, il resto alle prime."""
    n = len(subjects)
    return [max(1, 3 // n + (i < 3 % n)) for i in range(n)]


def new_state(chapters: list[dict], follow: int | dict[str, int]) -> dict:
    """follow: domande di approfondimento per argomento, uguali per tutti o diverse per materia."""
    topics = []
    for c in chapters:
        subj = subject_of(c["title"])
        n = follow.get(subj, 0) if isinstance(follow, dict) else follow
        topics.append({"cid": c["id"], "titolo": c["title"], "materia": subj, "approfondimenti": n, "chieste": n == 0,
                       "ev": None, "m": None, "ann": "",
                       "turni": [{"domanda": f"Mi parli di: {c['title']}.", "risposta": None}]})
    return {"argomenti": topics}


def follow_count(state: dict, topic: dict) -> int:
    return topic.get("approfondimenti", state.get("approfondimenti", 0))   # il secondo: simulazioni della v26


def phase(state: dict) -> tuple[str, int, int]:
    """Passo successivo: ("rispondi", argomento, turno), ("domande", argomento, 0), ("valuta", 0, 0) o ("fine", 0, 0)."""
    for i, t in enumerate(state["argomenti"]):
        for j, turn in enumerate(t["turni"]):
            if turn["risposta"] is None:
                return "rispondi", i, j
        if not t["chieste"]:
            return "domande", i, 0
    if any(t["ev"] is None for t in state["argomenti"]):
        return "valuta", 0, 0
    return "fine", 0, 0


def answer_of(tr: Transcript, audio: str) -> dict:
    return {"tr": tr.to_dict(), "ann": fluency.annotate(tr), "audio": audio}


def dialogue(turns: list[dict]) -> str:
    return "\n\n".join(f"COMMISSARIO (domanda {j}): {t['domanda']}\nSTUDENTE: "
                       f"{(t['risposta'] or {}).get('ann') or NO_ANSWER}" for j, t in enumerate(turns, 1))


def merged(turns: list[dict]) -> Transcript:
    """Le risposte di un argomento una dopo l'altra, senza contare come pausa il tempo tra una domanda e l'altra."""
    words, texts, off = [], [], 0.0
    for t in turns:
        a = t["risposta"] or {}
        if not a.get("tr"):
            continue
        tr = Transcript.from_dict(a["tr"])
        texts.append(tr.text)
        if tr.words:
            start = tr.words[0].start
            words += [Word(w.text, w.start - start + off, w.end - start + off, w.prob) for w in tr.words]
            off = words[-1].end + 0.1
    return Transcript(" ".join(texts), words, off)


# ------------------------------------------------------------------ domande di approfondimento
FOLLOW_SYSTEM = """Sei un commissario d'esame orale del Corso di Laurea in Medicina e Chirurgia. Materia: {materia}.
Come ti comporti: {comportamento}
Lo studente ha appena risposto alla domanda d'apertura. Fai {n} domande di approfondimento, come all'orale reale:
- partono da ciò che lo studente ha detto: un punto importante che ha omesso, un passaggio incerto o sbagliato, un
  perché, un collegamento o un breve caso clinico. Se non ha risposto, fai domande più semplici sui punti fondamentali;
- ogni domanda chiede una cosa sola, è breve (massimo 30 parole) e si può rispondere con la sbobina;
- non dare giudizi e non svelare la risposta, neanche dicendo che cosa ha dimenticato o sbagliato.
La trascrizione è automatica (Whisper): ignora le parole storpiate.
Rispondi solo in json: {{"domande": ["...", "..."]}}"""


def follow_ups(title: str, text: str, turns: list[dict], n: int, profile_key: str, materia: str, rubric: dict,
               cli=None, notes: str = "") -> list[str]:
    """notes: aggiunta al prompt, es. le domande vere raccolte per questo capitolo."""
    p = evaluate.profile(rubric, profile_key)

    def check(d: dict) -> dict:
        qs = [str(q).strip() for q in d.get("domande") or [] if str(q).strip()]
        if len(qs) < n:
            raise ValueError(f"servono {n} domande")
        d["domande"] = qs[:n]
        return d
    system = FOLLOW_SYSTEM.format(materia=materia or "n.d.", comportamento=p.get("comportamento_commissario", ""), n=n) + notes
    user = (f"## Capitolo della sbobina: {title}\n<<<SBOBINA\n{text}\nSBOBINA>>>\n\n## Colloquio finora\n{dialogue(turns)}\n\n"
            "Rispondi in json.")
    return deepseek.json_call(system, user, check, cli=cli, max_tokens=2000, thinking=False,
                              purpose="simulazione: domande", detail=title)["domande"]


# ------------------------------------------------------------------ valutazione
ANSWER_KEYS = ('{"n": <numero della domanda>, "punteggio": <0-10>, "commento": "1-2 frasi dirette allo studente", '
               '"mancava": ["..."], "errori": [{"detto": "...", "corretto_secondo_sbobina": "...", '
               '"gravita": "lieve|moderata|grave"}], "risposta_modello": "come rispondere bene in 2-5 frasi, dalla sbobina"}')


def clean_answers(items, n: int) -> list[dict]:
    """Una valutazione per ciascuna delle n domande, nell'ordine; ValueError se ne manca una."""
    by = {}
    for a in items if isinstance(items, list) else []:
        if not isinstance(a, dict):
            continue
        try:
            k, score = int(a.get("n")), int(round(float(a.get("punteggio"))))
        except (TypeError, ValueError):
            continue
        errs = [dict(e, gravita=e.get("gravita") if e.get("gravita") in ("lieve", "moderata", "grave") else "lieve")
                for e in a.get("errori") or [] if isinstance(e, dict)]
        by[k] = {"punteggio": max(0, min(10, score)), "commento": str(a.get("commento") or ""), "errori": errs,
                 "mancava": [str(x) for x in a.get("mancava") or []] if isinstance(a.get("mancava"), list) else [],
                 "risposta_modello": str(a.get("risposta_modello") or "")}
    missing = [k for k in range(1, n + 1) if k not in by]
    if missing:
        raise ValueError(f"manca la valutazione delle risposte {missing}")
    return [by[k] for k in range(1, n + 1)]


EXAM_NOTES = """

QUESTA È UNA SIMULAZIONE D'ESAME. La trascrizione contiene il colloquio intero: domanda d'apertura e approfondimenti.
- Lo studente ha pochi minuti: per la completezza conta se ha detto i punti fondamentali del capitolo, contando anche
  ciò che ha recuperato negli approfondimenti; non pretendere tutti i dettagli della sbobina.
- Una domanda senza risposta pesa su conoscenza e ragionamento. Le frasi del COMMISSARIO non sono dello studente.
- "domande_del_professore" deve essere una lista vuota: le domande sono già state fatte.
- Aggiungi la chiave "risposte": una voce per OGNI domanda del colloquio, nell'ordine, con questa struttura:
""" + ANSWER_KEYS


def evaluate_topic(topic: dict, text: str, profile_key: str, materia: str, rubric: dict, cli=None, notes: str = "") -> tuple[dict, dict, str]:
    """Valuta un argomento. Ritorna (valutazione, metriche di fluenza, trascrizione)."""
    turns = topic["turni"]
    tr = merged(turns)
    m, ann = fluency.compute(tr).to_dict(), dialogue(turns)
    if not any((t["risposta"] or {}).get("tr") for t in turns):          # scena muta: non serve DeepSeek
        why = "Nessuna risposta."
        ev = evaluate.validate({
            "punteggi": [{"criterio_id": c["id"], "punteggio": 0, "motivazione": why}
                         for c in evaluate.profile(rubric, profile_key)["criteri"]],
            "giudizio_del_commissario": "Su questo argomento non ha risposto: va ristudiato.",
            "da_ripassare": [topic["titolo"]]}, rubric, profile_key)
        ev["risposte"] = [{"punteggio": 0, "commento": why, "errori": [], "mancava": [], "risposta_modello": ""} for _ in turns]
        return ev, dict(m, fluency_score=0.0), ann

    def check(d: dict) -> dict:
        d["risposte"] = clean_answers(d.get("risposte"), len(turns))
        for t, a in zip(turns, d["risposte"]):
            if not (t["risposta"] or {}).get("tr"):                      # domanda saltata: zero in ogni caso
                a.update(punteggio=0, errori=[])
        d = evaluate.validate(d, rubric, profile_key)
        d["domande_del_professore"] = []
        return d
    ev = evaluate.evaluate(topic["titolo"], text, ann, m, profile_key, materia, rubric, client=cli, notes=notes + EXAM_NOTES,
                           check=check, purpose="simulazione: voto")
    return ev, m, ann


def evaluate_all(state: dict, texts: dict[int, str], profile_key: str, materia: str, rubric: dict, cli=None,
                 notes: dict[int, str] | None = None) -> list[Exception]:
    """Valuta in parallelo gli argomenti che mancano e li scrive nello stato. Ritorna gli errori: gli argomenti già
    valutati restano, quindi si può riprovare senza ripagarli."""
    todo = [t for t in state["argomenti"] if t["ev"] is None]
    errors = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [(t, pool.submit(evaluate_topic, t, texts[t["cid"]], profile_key,
                                t.get("materia") or materia, rubric, cli, (notes or {}).get(t["cid"], ""))) for t in todo]
        for t, job in jobs:
            try:
                t["ev"], t["m"], t["ann"] = job.result()
            except Exception as e:
                errors.append(e)
    return errors


def subject_grades(state: dict) -> list[tuple[str, float]]:
    """Media dei voti per materia, se la simulazione ne ha più di una."""
    out: dict[str, list[int]] = {}
    for t in state["argomenti"]:
        out.setdefault(subject_of(t["titolo"]), []).append(t["ev"]["esito"]["voto"])
    return [(k or "Altri argomenti", sum(v) / len(v)) for k, v in out.items()] if len(out) > 1 else []


def final_grade(state: dict, rules: dict) -> dict:
    """Voto unico = media dei voti degli argomenti (già con le penalità per gli errori). Con un errore grave vale il
    tetto della griglia; lode solo se tutti gli argomenti meritano la lode."""
    es = [t["ev"]["esito"] for t in state["argomenti"]]
    raw = sum(e["voto"] for e in es) / len(es)
    gravi = sum(e["errori_gravi"] for e in es)
    if gravi:
        raw = min(raw, rules.get("tetto_con_errore_grave", 24))
    voto = int(raw + 0.5)
    fascia = next((f for f in rules.get("fasce", []) if f["da"] <= voto <= f["a"]), {})
    return {"voto": voto, "lode": all(e["lode"] for e in es), "superato": voto >= rules.get("soglia_superamento", 18),
            "giudizio": fascia.get("giudizio", ""), "descrizione_fascia": fascia.get("descrizione", ""), "errori_gravi": gravi}


# ------------------------------------------------------------------ domande dopo una ripetizione
ANSWER_SYSTEM = """Sei un commissario d'esame orale del Corso di Laurea in Medicina e Chirurgia. Materia: {materia}.
Dopo l'esposizione dell'argomento "{titolo}" hai fatto una domanda e lo studente ha risposto a voce. Valuta solo la
risposta a quella domanda. Il riferimento è la sbobina: ciò che la contraddice è un errore; se la sbobina non basta,
usa le conoscenze mediche consolidate e dillo nel commento. La trascrizione è automatica (Whisper): non penalizzare i termini
storpiati. Punteggio 0-10: 6 = sufficiente, 9-10 = completa e precisa. Severo ma giusto.
Una frase giusta ma incompleta non è un errore: scrivi in "mancava" ciò che non ha detto.
Errori "grave" solo se su un concetto fondamentale o clinicamente pericoloso.
Rispondi solo in json: {{"risposte": [{chiavi}]}} con una sola voce e n = 1."""


ASKED_SKIPPED = "\nSe però è proprio la domanda a riguardare una di quelle parti, valuta la risposta normalmente."


def evaluate_answer(question: str, annotated: str, title: str, text: str, materia: str, cli=None, notes: str = "") -> dict:
    user = (f"## Capitolo della sbobina: {title}\n<<<SBOBINA\n{text}\nSBOBINA>>>\n\n## Domanda\n{question}\n\n"
            f"## Risposta dello studente\n<<<RISPOSTA\n{annotated}\nRISPOSTA>>>\n\nRispondi in json.")
    d = deepseek.json_call(ANSWER_SYSTEM.format(materia=materia or "n.d.", titolo=title, chiavi=ANSWER_KEYS) + (notes + ASKED_SKIPPED if notes else ""), user,
                           lambda d: dict(d, risposte=clean_answers(d.get("risposte"), 1)), cli=cli, max_tokens=8000,
                           effort="low", purpose="domande del professore", detail=title)
    return d["risposte"][0]
