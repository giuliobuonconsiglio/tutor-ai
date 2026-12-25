"""Sintesi con Kokoro, nel suo ambiente (vedi voce.py). Legge da stdin {"modello", "voci", "voce", "frasi": [[file, testo]]}
e scrive un .wav per frase, nell'ordine; ogni file compare solo quando è completo."""
import json
import os
import sys
import wave

import espeakng_loader
import numpy as np
from kokoro_onnx import Kokoro
from phonemizer.backend.espeak.api import EspeakAPI

job = json.load(sys.stdin)
if sys.platform == "win32":
    # Su Windows espeak non apre cartelle con lettere accentate (es. il nome utente): gli si dà un percorso relativo.
    # phonemizer lo renderebbe di nuovo assoluto, quindi si sostituisce il punto in cui lo passa a espeak.
    os.chdir(os.path.dirname(espeakng_loader.get_data_path()))
    EspeakAPI._data_path_argument = staticmethod(lambda *a: b"espeak-ng-data")
kokoro = Kokoro(job["modello"], job["voci"])
for path, text in job["frasi"]:
    audio, rate = kokoro.create(text, voice=job["voce"], lang="it")
    quiet = np.zeros(int(rate * 0.25), dtype=np.float32)            # un respiro prima e dopo: l'inizio non viene tagliato
    pcm = (np.clip(np.concatenate([quiet, audio, quiet]), -1, 1) * 32767).astype("<i2")
    with wave.open(path + ".parte", "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    os.replace(path + ".parte", path)
