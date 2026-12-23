"""Metriche di fluenza calcolate dai timestamp di Whisper (in locale, senza IA)."""
from __future__ import annotations

import re
from dataclasses import dataclass, asdict

from .transcribe import Transcript

# Riempitivi "puri": esitazioni vocali
HARD_FILLERS = {"ehm", "eh", "ehh", "ehmm", "uhm", "uh", "um", "umm", "mh", "mmh", "mm", "hmm", "ah", "eeh", "ehhm"}
# Intercalari: possono essere legittimi, quindi pesano meno
SOFT_FILLERS = {"cioè", "praticamente", "diciamo", "tipo", "insomma", "comunque", "ecco", "allora", "niente"}

SHORT_PAUSE = 0.5   # s
MEDIUM_PAUSE = 1.5
LONG_PAUSE = 3.0
ANNOTATE_FROM = 1.0  # pause da segnare nella trascrizione inviata a DeepSeek


def norm(tok: str) -> str:
    return re.sub(r"[^\wàèéìíòóùú']", "", tok.lower())


@dataclass
class Pause:
    start: float
    duration: float
    before: str
    after: str


@dataclass
class FluencyMetrics:
    duration_s: float
    n_words: int
    speech_rate_wpm: float        # parole di contenuto / durata totale
    articulation_rate_wpm: float  # parole di contenuto / tempo effettivo di parola
    pause_ratio: float            # quota di tempo in pausa (≥0.5 s)
    n_pauses_short: int           # 0.5–1.5 s
    n_pauses_medium: int          # 1.5–3 s
    n_pauses_long: int            # >3 s
    longest_pause_s: float
    pauses_per_min: float
    hard_fillers: int
    soft_fillers: int
    fillers_per_min: float
    repetitions: int
    mean_confidence: float
    low_confidence_words: int
    fluency_score: float          # 0–100, punteggio locale trasparente
    pauses: list

    def to_dict(self) -> dict:
        return asdict(self)


def find_pauses(t: Transcript, min_gap: float = SHORT_PAUSE) -> list[Pause]:
    out = []
    w = t.words
    for a, b in zip(w, w[1:]):
        gap = b.start - a.end
        if gap >= min_gap:
            out.append(Pause(round(a.end, 2), round(gap, 2), a.text, b.text))
    return out


def count_repetitions(tokens: list[str]) -> int:
    """Ripetizioni immediate di parola ("il il") o di coppia ("che la che la")."""
    toks = [x for x in tokens if x and x not in HARD_FILLERS]
    reps, i = 0, 0
    while i < len(toks) - 1:
        if toks[i] == toks[i + 1] and len(toks[i]) > 0:
            reps += 1
            i += 1
            continue
        if i < len(toks) - 3 and toks[i:i + 2] == toks[i + 2:i + 4]:
            reps += 1
            i += 2
            continue
        i += 1
    return reps


def _score(m: dict) -> float:
    minutes = max(m["duration_s"] / 60, 1e-6)
    wpm = m["speech_rate_wpm"]
    pen = 0.0
    # velocità: esposizione orale ideale ~110–170 parole/min
    if wpm < 110:
        pen += min(25, (110 - wpm) * 0.4)
    elif wpm > 170:
        pen += min(15, (wpm - 170) * 0.3)
    pen += min(25, max(0.0, m["pause_ratio"] - 0.15) * 100)
    pen += min(20, (m["n_pauses_long"] / minutes) * 8 + (m["n_pauses_medium"] / minutes) * 2)
    pen += min(20, (m["hard_fillers"] + 0.5 * m["soft_fillers"]) / minutes * 2.5)
    pen += min(10, m["repetitions"] / minutes * 3)
    return round(max(0.0, 100 - pen), 1)


def compute(t: Transcript) -> FluencyMetrics:
    tokens = [norm(w.text) for w in t.words]
    hard = sum(1 for x in tokens if x in HARD_FILLERS)
    soft = sum(1 for x in tokens if x in SOFT_FILLERS)
    content_words = sum(1 for x in tokens if x and x not in HARD_FILLERS)

    if t.words:
        speech_start, speech_end = t.words[0].start, t.words[-1].end
        duration = max(speech_end - speech_start, 1e-6)
    else:
        duration = max(t.duration, 1e-6)
    minutes = duration / 60

    pauses = find_pauses(t)
    pause_time = sum(p.duration for p in pauses)
    speaking = max(duration - pause_time, 1e-6)
    probs = [w.prob for w in t.words] or [0.0]

    m = dict(
        duration_s=round(duration, 1),
        n_words=content_words,
        speech_rate_wpm=round(content_words / minutes, 1),
        articulation_rate_wpm=round(content_words / (speaking / 60), 1),
        pause_ratio=round(pause_time / duration, 3),
        n_pauses_short=sum(1 for p in pauses if p.duration < MEDIUM_PAUSE),
        n_pauses_medium=sum(1 for p in pauses if MEDIUM_PAUSE <= p.duration < LONG_PAUSE),
        n_pauses_long=sum(1 for p in pauses if p.duration >= LONG_PAUSE),
        longest_pause_s=round(max((p.duration for p in pauses), default=0.0), 2),
        pauses_per_min=round(len(pauses) / minutes, 2),
        hard_fillers=hard,
        soft_fillers=soft,
        fillers_per_min=round((hard + soft) / minutes, 2),
        repetitions=count_repetitions(tokens),
        mean_confidence=round(sum(probs) / len(probs), 3),
        low_confidence_words=sum(1 for p in probs if p < 0.5),
        pauses=[asdict(p) for p in pauses],
    )
    m["fluency_score"] = _score(m)
    return FluencyMetrics(**m)


def annotate(t: Transcript, min_pause: float = ANNOTATE_FROM) -> str:
    """Trascrizione con le pause lunghe marcate, es. "il nefrone [pausa 2.3s] è formato"."""
    parts = []
    prev = None
    for w in t.words:
        if prev is not None:
            gap = w.start - prev.end
            if gap >= min_pause:
                parts.append(f"[pausa {gap:.1f}s]")
        parts.append(w.text)
        prev = w
    return " ".join(parts) if parts else t.text
