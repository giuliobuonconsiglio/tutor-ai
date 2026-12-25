"""Componente facoltativo per leggere scansioni, tabelle e PowerPoint (Docling).

Sta in un Python a parte, nella cartella «lettore» accanto ai dati: così non tocca le librerie del tutor e si toglie
cancellando la cartella. Si collega a Internet solo per installarsi: la lettura avviene tutta sul computer.
"""
from __future__ import annotations

import hashlib
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

from . import config

HOME = config.HOME / "lettore"
LOCK = config.ROOT / ("requirements-lettore-win.lock" if sys.platform == "win32" else "requirements-lettore.lock")
SCRIPT = Path(__file__).with_name("lettura_docling.py")
CACHE = config.DATA_DIR / "cache" / "lettura"
PYTHON = HOME / "ambiente" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
MODELS, READY, LOG = HOME / "modelli", HOME / "pronto.txt", HOME / "registro.txt"
NO_WINDOW = {"creationflags": 0x08000000} if sys.platform == "win32" else {}


class ReaderError(RuntimeError):
    pass


def supported() -> bool:
    """Gli elenchi dei componenti valgono per Python 3.12, su Mac con chip Apple e su Windows a 64 bit."""
    return LOCK.exists() and sys.version_info[:2] == (3, 12) and (
        (sys.platform == "darwin" and platform.machine() == "arm64") or (sys.platform == "win32" and platform.machine() == "AMD64"))


def _stamp() -> str:
    return hashlib.sha256(LOCK.read_bytes() + SCRIPT.read_bytes()).hexdigest()


def ready() -> bool:
    try:
        return READY.read_text() == _stamp() and PYTHON.exists()
    except OSError:
        return False


def _run(cmd: list, line: Callable[[str], None] = lambda s: None, mode: str = "w"):
    """Lancia un comando; se la pagina viene chiusa a metà lo ferma."""
    HOME.mkdir(parents=True, exist_ok=True)
    with open(LOG, mode, encoding="utf-8") as log:
        p = subprocess.Popen([str(c) for c in cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log, text=True,
                             encoding="utf-8", errors="replace", **NO_WINDOW)
        try:
            for out in p.stdout:
                line(out)
            code = p.wait()
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            p.stdout.close()
    if code:
        raise ReaderError(f"comando non riuscito (codice {code}), dettagli in {LOG}")


def install(progress: Callable[[float, str], None] = lambda f, t: None):
    """Scarica Docling e i suoi modelli. Se si interrompe, si può rilanciare."""
    if shutil.disk_usage(config.HOME).free < 4e9:
        raise ReaderError("servono almeno 4 GB liberi sul disco")
    READY.unlink(missing_ok=True)
    progress(0.02, "Preparo la cartella…")
    _run([sys.executable, "-m", "venv", "--clear", HOME / "ambiente"])
    total, done = sum("==" in x for x in LOCK.read_text().splitlines()), 0

    def pip(out: str):
        nonlocal done
        if out.startswith("Collecting"):
            done += 1
            progress(0.05 + 0.5 * min(done / total, 1), f"Scarico i componenti: {min(done, total)} di {total}…")
        elif out.startswith("Installing"):
            progress(0.6, "Installo i componenti…")
    _run([PYTHON, "-m", "pip", "install", "--require-hashes", "--only-binary", ":all:", "--no-cache-dir",
          "--disable-pip-version-check", "-r", LOCK], pip, "a")
    progress(0.8, "Scarico i modelli che riconoscono la pagina…")
    _run([PYTHON, "-I", SCRIPT, "--prepara", MODELS], mode="a")
    progress(0.9, "Provo a leggere una pagina…")
    _run([PYTHON, "-I", SCRIPT, "--controlla", MODELS], mode="a")
    READY.write_text(_stamp())


def remove():
    shutil.rmtree(HOME, ignore_errors=True)


def read(name: str, data: bytes, scanned: list[int], progress: Callable[[int, int], None] = lambda i, n: None) -> list[dict]:
    """[{testo, tabelle}] per ogni pagina o diapositiva. `scanned`: pagine (da 1) che sono solo immagini.
    Il risultato resta in data/cache: rifare l'indice non rilegge il file."""
    key = hashlib.sha256(_stamp().encode() + repr(scanned).encode() + hashlib.sha256(data).digest()).hexdigest()
    saved = CACHE / f"{key}.json"
    if not saved.exists():
        CACHE.mkdir(parents=True, exist_ok=True)

        def line(out: str):
            if out.startswith("PAGINE "):
                progress(*map(int, out.split()[1:3]))
        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / ("file" + Path(name).suffix.lower())
            src.write_bytes(data)
            _run([PYTHON, "-I", SCRIPT, MODELS, src, saved, ",".join(map(str, scanned)) or ","], line)
    return json.loads(saved.read_text(encoding="utf-8"))["pagine"]
