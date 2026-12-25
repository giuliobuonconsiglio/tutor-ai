"""Prova da zero la voce naturale del commissario: la installa in una cartella temporanea e legge una domanda.
Uso: python tools/prova_voce.py   (scarica circa 0,5 GB). La lancia anche GitHub, su Mac e su Windows."""
import os
import sys
import tempfile
import time
import wave
from pathlib import Path

os.environ["TUTOR_HOME"] = tempfile.mkdtemp(prefix="prova-voce-è-")       # una lettera accentata, come in certi nomi utente
os.environ.pop("TUTOR_DATA_DIR", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")
from tutor import voce  # noqa: E402

t = time.time()
voce.install(lambda f, msg: None)
print(f"installata in {time.time() - t:.0f} s:", voce.available())
for name in voce.NATURAL:
    t = time.time()
    path = voce.read(["Mi parli di: Neurologia · Ictus ischemico. Quali sono i criteri per la trombolisi?"], name, 170)
    assert path, f"{name}: nessun audio"
    with wave.open(str(path)) as w:
        seconds = w.getnframes() / w.getframerate()
    print(f"{name}: {seconds:.1f} s di voce in {time.time() - t:.0f} s")
    assert 3 < seconds < 15, "durata strana"
print("Tutto bene")
