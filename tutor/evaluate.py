"""Valutazione della ripetizione con DeepSeek, come un commissario all'orale di medicina.

DeepSeek non riceve audio: gli inviamo la trascrizione di Whisper con le pause marcate,
le metriche di fluenza e il testo del capitolo della sbobina. Totale pesato e voto in
trentesimi li calcoliamo noi in modo riproducibile.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import config, deepseek

SYSTEM_TEMPLATE = """Sei un commissario d'esame del Corso di Laurea in Medicina e Chirurgia in un'università italiana.
Profilo della materia: {profilo_nome} ({esempi}). Materia/esame: {materia}.
Stai ascoltando lo studente che espone a voce l'argomento "{titolo}", come all'orale ("Mi parli di…").

Come si comporta il commissario: {comportamento}
Scaletta attesa dal commissario: {scaletta}

Ricevi: (1) il capitolo della sbobina, che è il riferimento di ciò che il docente ha spiegato e si aspetta;
(2) la trascrizione automatica (Whisper) della ripetizione, con le pause ≥1 s indicate come [pausa Xs];
(3) metriche di fluenza calcolate dai timestamp; (4) la griglia con le ancore per ogni criterio.

Regole di valutazione:
- Il riferimento è la SBOBINA. Contenuti corretti ma assenti dalla sbobina non si penalizzano ma non
  contano per la completezza. Ciò che contraddice la sbobina è un errore.
- Whisper può storpiare i termini tecnici: se una parola è foneticamente vicina al termine giusto e il
  contesto è corretto, considerala corretta e non penalizzare il linguaggio.
- Classifica ogni errore: "lieve" (imprecisione marginale), "moderata" (errore su un dettaglio
  rilevante), "grave" (errore su un concetto fondamentale o clinicamente pericoloso: all'orale reale
  porterebbe a una forte penalizzazione o alla bocciatura). Non gonfiare la gravità.
- Le pause lunghe prima di un concetto chiave indicano che non è consolidato: segnalale.
- Assegna a ogni criterio un intero 0-10 seguendo le ancore. 6 corrisponde alla sufficienza (18/30).
  Sii severo come un vero commissario ma giusto: non regalare voti, non infierire.
- Formula 3 domande che il professore farebbe subito dopo, come all'orale reale: su ciò che è stato
  omesso, su un punto incerto o un collegamento ("E se…?", "Perché…?", "Come fa diagnosi di…?").
- Scrivi in italiano, diretto e concreto, citando frasi specifiche dello studente.

Rispondi SOLO con un oggetto JSON con questa struttura:
{{
  "punteggi": [{{"criterio_id": "<id>", "punteggio": <0-10>, "motivazione": "<1-3 frasi>"}}],
  "concetti_presenti": ["..."],
  "concetti_mancanti": ["... in ordine di importanza per l'esame"],
  "errori": [{{"detto": "...", "corretto_secondo_sbobina": "...", "gravita": "lieve|moderata|grave"}}],
  "punti_di_esitazione": [{{"contesto": "frase in cui lo studente si è bloccato", "commento": "..."}}],
  "scaletta_seguita": "breve commento su quanto l'ordine rispetta la scaletta attesa",
  "domande_del_professore": ["...", "...", "..."],
  "giudizio_del_commissario": "2-4 frasi come le direbbe il professore a fine esame",
  "consigli": ["azioni concrete per la prossima ripetizione"],
  "da_ripassare": ["argomenti specifici da rileggere"]
}}"""


def load_rubric(path: Path | None = None) -> dict:
    return json.loads(Path(path or config.RUBRIC_PATH).read_text(encoding="utf-8"))


def profile(rubric: dict, key: str) -> dict:
    return rubric["profili"].get(key) or next(iter(rubric["profili"].values()))


def build_system(rubric: dict, profile_key: str, materia: str, titolo: str) -> str:
    p = profile(rubric, profile_key)
    return SYSTEM_TEMPLATE.format(profilo_nome=p["nome"], esempi=p.get("esempi", ""), materia=materia or "n.d.",
                                  titolo=titolo, comportamento=p.get("comportamento_commissario", ""),
                                  scaletta=p.get("scaletta_attesa", ""))


def build_user_prompt(chapter_title: str, chapter_text: str, annotated_transcript: str,
                      metrics: dict, criteria: list[dict]) -> str:
    m = {k: v for k, v in metrics.items() if k != "pauses"}
    return (
        f"## Griglia di valutazione\n{json.dumps(criteria, ensure_ascii=False, indent=1)}\n\n"
        f"## Capitolo della sbobina: {chapter_title}\n<<<SBOBINA\n{chapter_text}\nSBOBINA>>>\n\n"
        f"## Metriche di fluenza (Whisper)\n{json.dumps(m, ensure_ascii=False, indent=1)}\n"
        "Legenda: speech_rate_wpm = parole/min sul tempo totale; articulation_rate_wpm = parole/min "
        "escluse le pause; pause_ratio = quota di tempo in pausa; fluency_score = punteggio locale "
        "0-100 indicativo. Un orale scorrevole in italiano sta di solito tra 110 e 160 parole/min.\n\n"
        f"## Trascrizione della ripetizione\n<<<RIPETIZIONE\n{annotated_transcript}\nRIPETIZIONE>>>\n\n"
        "Restituisci la valutazione in formato json."
    )


def weighted_total(scores: list[dict], criteria: list[dict]) -> float:
    by_id = {s["criterio_id"]: s["punteggio"] for s in scores}
    tot_w = sum(c["peso"] for c in criteria) or 1
    return round(sum(by_id.get(c["id"], 0) * c["peso"] for c in criteria) / tot_w * 10, 1)


def grade_30(total: float, errors: list[dict], scores: list[dict], rules: dict) -> dict:
    """Converte il totale 0-100 in voto /30 come all'esame: penalità per errori, tetto se c'è un
    errore grave, lode solo con prestazione quasi perfetta."""
    gravi = sum(1 for e in errors if e.get("gravita") == "grave")
    moderati = sum(1 for e in errors if e.get("gravita") == "moderata")
    raw = total / 100 * 30
    raw -= gravi * rules.get("penalita_errore_grave", 2) + moderati * rules.get("penalita_errore_moderato", 0.5)
    if gravi:
        raw = min(raw, rules.get("tetto_con_errore_grave", 24))
    voto = max(0, min(30, int(round(raw))))
    flu = next((s["punteggio"] for s in scores if s["criterio_id"] == "fluenza"), 10)
    lode = (voto == 30 and total >= rules.get("lode_totale_minimo", 95) and gravi == 0 and moderati == 0
            and flu >= rules.get("lode_fluenza_minima", 9))
    fascia = next((f for f in rules.get("fasce", []) if f["da"] <= voto <= f["a"]), {})
    return {"voto": voto, "lode": lode, "superato": voto >= rules.get("soglia_superamento", 18),
            "giudizio": fascia.get("giudizio", ""), "descrizione_fascia": fascia.get("descrizione", ""),
            "errori_gravi": gravi, "errori_moderati": moderati}


def voto_str(g: dict) -> str:
    if not g["superato"]:
        return f"{g['voto']}/30 · non superato"
    return "30 e lode" if g["lode"] else f"{g['voto']}/30"


def validate(result: dict, rubric: dict, profile_key: str) -> dict:
    criteria = profile(rubric, profile_key)["criteri"]
    ids = [c["id"] for c in criteria]
    scores = {}
    for s in result.get("punteggi", []):
        cid = s.get("criterio_id")
        if cid in ids:
            try:
                val = int(round(float(s.get("punteggio", 0))))
            except (TypeError, ValueError):
                val = 0
            scores[cid] = {"criterio_id": cid, "punteggio": max(0, min(10, val)),
                           "motivazione": str(s.get("motivazione", ""))}
    missing = [i for i in ids if i not in scores]
    if missing:
        raise ValueError(f"criteri non valutati: {missing}")
    result["punteggi"] = [scores[i] for i in ids]
    for key in ("concetti_presenti", "concetti_mancanti", "errori", "punti_di_esitazione",
                "consigli", "da_ripassare", "domande_del_professore"):
        if not isinstance(result.get(key), list):
            result[key] = []
    result["errori"] = [e for e in result["errori"] if isinstance(e, dict)]
    for e in result["errori"]:
        if e.get("gravita") not in ("lieve", "moderata", "grave"):
            e["gravita"] = "lieve"
    for key in ("giudizio_del_commissario", "scaletta_seguita"):
        result.setdefault(key, "")
    result["totale"] = weighted_total(result["punteggi"], criteria)
    result["esito"] = grade_30(result["totale"], result["errori"], result["punteggi"], rubric.get("voto", {}))
    result["profilo"] = profile_key
    return result


def evaluate(chapter_title: str, chapter_text: str, annotated_transcript: str, metrics: dict,
             profile_key: str = "clinico", materia: str = "", rubric: dict | None = None,
             client=None, model: str | None = None, notes: str = "", check=None, purpose: str = "valutazione") -> dict:
    """notes: istruzioni aggiunte al prompt; check: controllo della risposta al posto di validate (simulazione d'esame)."""
    rubric = rubric or load_rubric()
    criteria = profile(rubric, profile_key)["criteri"]
    return deepseek.json_call(
        build_system(rubric, profile_key, materia, chapter_title) + notes,
        build_user_prompt(chapter_title, chapter_text, annotated_transcript, metrics, criteria),
        validate=check or (lambda d: validate(d, rubric, profile_key)),
        cli=client, model=model, max_tokens=16000,
        purpose=purpose, detail=chapter_title)
