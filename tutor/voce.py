"""La voce del commissario: legge ad alta voce le domande della simulazione d'esame. Tutto resta su questo computer.

Due voci possibili:
- naturale: Kokoro (modello Apache 2.0, https://huggingface.co/hexgrad/Kokoro-82M), da scaricare una volta. Sta in un
  ambiente Python suo, nella cartella voce/, e gira in un processo a parte (voce_kokoro.py): non tocca i componenti
  dell'app e finita la domanda libera la memoria, che serve a Whisper;
- del computer: il comando «say» del Mac, che non richiede niente.
Le domande già lette restano in data/voce, così riascoltarle è immediato.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Callable

from . import config

DIR = config.HOME / "voce"
AMBIENTE, DONE = DIR / "ambiente", DIR / "pronta.ok"
CLIPS = config.DATA_DIR / "voce"
LOCK = config.ROOT / "requirements-voce.lock"
NATURAL = {"nicola": "im_nicola", "sara": "if_sara"}
LABELS = {"nicola": "Nicola (voce naturale)", "sara": "Sara (voce naturale)", "computer": "Voce del computer", "no": "Nessuna: solo testo"}
RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODEL, VOICES = "kokoro-v1.0.onnx", "voices-v1.0.bin"
FILES = {MODEL: (325532387, "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5"),
         VOICES: (28214398, "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d")}
KEEP = 300              # domande conservate in data/voce
VERSION = "2"           # da cambiare quando cambia la pronuncia, per non riusare gli audio vecchi
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_one = threading.Lock()                     # una sintesi alla volta


# ------------------------------------------------------------------ dal testo scritto a quello parlato
LETTERS = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", (
    "a bi ci di e effe gi acca i i-lunga cappa elle emme enne o pi cu erre esse ti u vu doppia-vu ics ipsilon zeta").split()))
# Sigle che si leggono come parole; le altre lettera per lettera.
WORDS = {"AIDS", "SLA", "TIA", "TAC", "PET", "SPECT", "FANS", "DOC", "TEC", "GABA", "MAO", "SNARE", "CADASIL", "MELAS", "ADEM",
         "NAC", "COVID", "FLAIR", "REM", "DOPA", "LES", "CAM", "RAS", "STAR", "BOLD", "TOAST", "NASCET", "ASPECTS", "POEMS"}
# Nomi e parole che il lettore automatico italiano pronuncia male, scritti come si dicono.
NAMES = {"guillain": "ghién", "wernicke": "vèrniche", "alzheimer": "àlzaimer", "charcot": "sciarcò", "duchenne": "disscèn",
         "schwann": "sciuan", "tourette": "turètt", "rorschach": "rórsciac", "lewy": "léui", "creutzfeldt": "créuzfeld",
         "jakob": "jàcob", "hoffmann": "òffman", "lasègue": "lasèg", "horner": "òrner", "huntington": "hàntington",
         "friedreich": "frìdraic", "asperger": "àsperger", "bleuler": "blòiler", "schneider": "snàider", "kraepelin": "crèpelin",
         "wechsler": "vècsler", "edinger": "èdingher", "westphal": "vèstfal", "weber": "vèber", "parinaud": "parinò",
         "cushing": "cùscing", "luschka": "lùsca", "magendie": "magiandì", "glasgow": "glàsgou", "lennox": "lènnox", "gastaut": "gastò",
         "fisher": "fìscer", "binswanger": "bìnsvangher", "wallenberg": "vàllenbergh", "foville": "fovìl", "gasser": "gàsser",
         "lyme": "làim", "janz": "iànz", "becker": "bècker", "sydenham": "sìdenam", "prechtl": "prèctel",
         "liquor": "lìquor", "hz": "hertz"}
ORDINALS = dict(zip("II III IV VI VII VIII IX XI XII".split(), "secondo terzo quarto sesto settimo ottavo nono undicesimo dodicesimo".split()))
CARDINALS = dict(zip("I II III IV V VI".split(), "uno due tre quattro cinque sei".split()))
SHORT = set("DI DEL DEI IL LA LE LO I GLI E ED A AL AI DA DAL IN NEL SU CON PER TRA FRA NON UN UNA CHE".split())
_IA = re.compile(r"\b(\w*(?:artr|calcul|ton|don|miel|less|ress|prass|tass|bul|lal|din|acor|icor))i([ae])\b", re.I)
_GL = re.compile(r"(?<![a-z])(gl)(?=i(?:o[bmst]|cer|cin|cos|al))|(?<=[a-z])(gl)(?=iom)", re.I)
_SIGLA = re.compile(r"\b[A-Z]{2,}(?=\d*\b)")
_TIPO = re.compile(r"\b((?:tipo|stadio|grado|classe|fase)\s+)(I{1,3}|IV|VI?)\b", re.I)


def _sigla(m: re.Match) -> str:
    """Sigla lettera per lettera; restano parole quelle di WORDS e quelle comuni scritte in maiuscolo («ATASSIA», «DEL»)."""
    s = m[0]
    if s in ORDINALS:
        return ORDINALS[s]
    common = s in SHORT or (len(s) >= 5 and sum(c in "AEIOU" for c in s) * 3 >= len(s))
    return s.lower() if s in WORDS or common else " ".join(LETTERS[c] for c in s).replace("-", " ")


def spoken(text: str, natural: bool = True) -> str:
    """Il testo della domanda come va detto: senza simboli, con le sigle sciolte. natural: anche con gli accenti e i nomi
    stranieri riscritti per Kokoro (la voce del Mac li conosce già)."""
    t = re.sub(r"^Mi parli di: (?:[^·]* · )?", "Mi parli di: ", text.strip())      # senza la materia davanti all'argomento
    t = re.sub(r"[*_`#«»\"“”]", "", t).replace("’", "'")
    t = t.replace("e/o", "e o").replace(" · ", ", ").replace("→", ", ")
    t = re.sub(r"\s*[(\[]([^)\]]*)[)\]]", r", \1,", t)
    t = re.sub(r"(?<=[A-Za-zÀ-ú])\s*/\s*(?=[A-Za-zÀ-ú]{3})", " o ", t)
    t = re.sub(r"\bvs\.?(?=\s)", "contro", t)
    t = _TIPO.sub(lambda m: m[1] + CARDINALS[m[2].upper()], t)
    t = re.sub(r"\bV(?= (?:nervo|paio)\b)", "quinto", t)
    t = _SIGLA.sub(_sigla, t)
    if natural:
        t = re.sub(r"\w+", lambda m: NAMES.get(m[0].lower(), m[0]), t)
        t = _IA.sub(r"\1ì\2", t)
        t = _GL.sub("ghl", t)
    t = re.sub(r"\s*,(?:\s*,)+", ",", t)
    t = re.sub(r"\s*,\s*(?=[.?!:;])", "", t)
    t = re.sub(r"\s+", " ", t).strip(" ,")
    return t if t[-1:] in (".", "?", "!") else t + "."


# ------------------------------------------------------------------ voci disponibili
def _python() -> Path:
    return AMBIENTE / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def _signature() -> str:
    return hashlib.sha256(LOCK.read_bytes() + json.dumps(FILES).encode()).hexdigest()


def natural_ready() -> bool:
    try:
        return DONE.read_text() == _signature() and _python().exists()
    except OSError:
        return False


def mac_voice(listing: str) -> str | None:
    """La migliore voce italiana nell'elenco di «say -v ?»: prima le Premium e le Enhanced scaricate dall'utente, poi Alice."""
    names = [m[1].strip() for m in re.finditer(r"^(.+?)\s+it[_-]IT\s+#", listing, re.M)]

    def rank(n: str) -> int:
        return 0 if "premium" in n.lower() else 1 if re.search(r"enhanced|ottimizzata", n, re.I) else 2 if n == "Alice" else 3
    return min(names, key=rank, default=None)


_mac: list = []


def computer_voice() -> str | None:
    if sys.platform != "darwin":
        return None
    if not _mac:
        try:
            _mac.append(mac_voice(subprocess.run(["/usr/bin/say", "-v", "?"], capture_output=True, text=True, timeout=10).stdout))
        except (OSError, subprocess.SubprocessError):
            return None
    return _mac[0]


def available() -> list[str]:
    return (list(NATURAL) if natural_ready() else []) + (["computer"] if computer_voice() else []) + ["no"]


def chosen(options: dict) -> str:
    """La voce scelta per l'esame; se non c'è (più), la migliore disponibile."""
    voices, v = available(), options.get("voce_commissario")
    return v if v in voices else voices[0]


# ------------------------------------------------------------------ download della voce naturale
def _fetch(name: str, progress: Callable[[int], None]):
    size, sha = FILES[name]
    dest, tmp, h, got = DIR / name, DIR / (name + ".parte"), hashlib.sha256(), 0
    if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == sha:
        progress(size)
        return
    with urllib.request.urlopen(urllib.request.Request(RELEASE + name, headers={"User-Agent": "tutor-ai"}), timeout=60) as r, open(tmp, "wb") as f:
        while block := r.read(1 << 20):
            f.write(block)
            h.update(block)
            got += len(block)
            progress(got)
    if h.hexdigest() != sha:
        tmp.unlink()
        raise RuntimeError("Il file della voce è arrivato incompleto o diverso da quello previsto: riprova.")
    tmp.replace(dest)


def install(progress: Callable[[float, str], None] = lambda f, t: None):
    """Scarica la voce naturale: componenti con versioni e impronte fissate in requirements-voce.lock, poi il modello."""
    DIR.mkdir(parents=True, exist_ok=True)
    DONE.unlink(missing_ok=True)
    progress(0.0, "Preparo i componenti…")
    shutil.rmtree(AMBIENTE, ignore_errors=True)
    for cmd in ([sys.executable, "-m", "venv", str(AMBIENTE)],
                [str(_python()), "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "-q", "--no-cache-dir",
                 "--only-binary", ":all:", "--require-hashes", "-r", str(LOCK)]):
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, creationflags=HIDDEN)
        if r.returncode:
            raise RuntimeError("Non riesco a scaricare i componenti della voce. " + (r.stderr or r.stdout).strip()[-300:])
    total, before = sum(s for s, _ in FILES.values()), 0
    for name, (size, _) in FILES.items():
        _fetch(name, lambda got, b=before: progress(0.2 + 0.8 * (b + got) / total, "Scarico la voce…"))
        before += size
    DONE.write_text(_signature())


# ------------------------------------------------------------------ sintesi
def clip(text: str, voice: str) -> Path:
    """Dove sta, o starà, l'audio di questa domanda."""
    said = spoken(text, voice in NATURAL)
    who = NATURAL.get(voice) or computer_voice()
    return CLIPS / (hashlib.sha256(f"{VERSION}|{who}|{said}".encode()).hexdigest()[:24] + ".wav")


def _prune():
    try:
        for f in sorted(CLIPS.glob("*.wav"), key=lambda f: f.stat().st_mtime, reverse=True)[KEEP:]:
            f.unlink(missing_ok=True)
    except OSError:
        pass


def _synthesize(texts: list[str], voice: str):
    CLIPS.mkdir(parents=True, exist_ok=True)
    todo = {str(clip(t, voice)): spoken(t, voice in NATURAL) for t in texts if not clip(t, voice).exists()}
    if not todo:
        return
    _prune()
    if voice in NATURAL:
        job = {"modello": str(DIR / MODEL), "voci": str(DIR / VOICES), "voce": NATURAL[voice], "frasi": list(todo.items())}
        r = subprocess.run([str(_python()), "-I", str(Path(__file__).with_name("voce_kokoro.py"))], input=json.dumps(job),
                           capture_output=True, text=True, timeout=180, creationflags=HIDDEN)
        if r.returncode:
            raise RuntimeError(r.stderr.strip()[-300:] or "la voce naturale non è partita")
        return
    for path, said in todo.items():
        tmp = path + ".parte.wav"
        subprocess.run(["/usr/bin/say", "-v", computer_voice() or "Alice", "-o", tmp, "--data-format=LEI16@22050", "-f", "-"],
                       input=said, text=True, check=True, capture_output=True, timeout=60)
        os.replace(tmp, path)


def read(texts: list[str], voice: str, wait: float = 60) -> Path | None:
    """Audio della prima domanda; le altre vengono preparate intanto in sottofondo. None se la voce non funziona:
    la domanda resta scritta e la simulazione va avanti."""
    if voice == "no" or not texts:
        return None
    first = clip(texts[0], voice)

    def work():
        try:
            with _one:
                _synthesize(texts, voice)
        except Exception as e:                      # nel registro dell'app
            print(f"voce del commissario: {e}", file=sys.stderr, flush=True)
    if all(clip(t, voice).exists() for t in texts):
        return first
    job = threading.Thread(target=work, daemon=True)
    job.start()
    end = time.monotonic() + wait
    while not first.exists() and job.is_alive() and time.monotonic() < end:
        time.sleep(0.05)
    return first if first.exists() else None
