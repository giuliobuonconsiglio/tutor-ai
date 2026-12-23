"""Versione dell'app e aggiornamenti per le copie condivise.

Un aggiornamento è un file .zip con il solo programma (mai chiave, esami o registrazioni) e un elenco di impronte
SHA-256. Lo prepara tools/mac/pack.py; l'app lo cerca all'indirizzo scritto in AGGIORNAMENTI.txt (se è vuoto non cerca
niente) oppure lo si sceglie a mano. Alla pagina degli aggiornamenti non viene mandato nessun dato.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import urllib.request
import zipfile

from . import config

ZIP, INFO = "tutor-ai-aggiornamento.zip", "versione.json"
RESTART = 75            # codice d'uscita con cui l'app riavvia il tutor
SAFE = re.compile(r"(?:[\w-]+/){0,3}[\w-]+(?:\.\w+)?")


class UpdateError(RuntimeError):
    pass


def current() -> int:
    try:
        return int((config.ROOT / "VERSIONE").read_text())
    except (OSError, ValueError):
        return 0


def news() -> list[str]:
    try:
        return (config.ROOT / "NOVITA.txt").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []


def url() -> str:
    """Dove stanno versione.json e lo .zip, es. https://github.com/NOME/tutor-ai/releases/latest/download"""
    try:
        text = (config.ROOT / "AGGIORNAMENTI.txt").read_text(encoding="utf-8").strip().rstrip("/")
    except OSError:
        return ""
    return text if text.startswith("https://") else ""


def _get(name: str, timeout: int) -> bytes:
    req = urllib.request.Request(f"{url()}/{name}", headers={"User-Agent": "tutor-ai", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def available() -> dict | None:
    """L'aggiornamento pubblicato, se è più nuovo di questo programma. OSError o ValueError se non si riesce a leggerlo."""
    info = json.loads(_get(INFO, 5))
    if not isinstance(info, dict) or not isinstance(info.get("versione"), int):
        raise ValueError("versione.json non valido")
    return info if info["versione"] > current() else None


def download() -> bytes:
    return _get(ZIP, 60)


def check(data: bytes) -> tuple[dict, dict[str, bytes]]:
    """Controlla il pacchetto: ritorna (informazioni, file)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = json.loads(z.read(INFO))
            files = {n: z.read(n) for n in info["file"]}
        version = int(info["versione"])
    except (zipfile.BadZipFile, KeyError, ValueError, TypeError) as e:
        raise UpdateError("Questo file non è un aggiornamento di Tutor AI, oppure è arrivato incompleto.") from e
    for name, body in files.items():
        if not SAFE.fullmatch(name) or hashlib.sha256(body).hexdigest() != info["file"][name]:
            raise UpdateError("Il file dell'aggiornamento è rovinato: scaricalo di nuovo.")
    if not {"app.py", "VERSIONE", "requirements.lock", "requirements-win.lock", "tools/mac/serve.py"} <= set(files) or int(files["VERSIONE"]) != version:
        raise UpdateError("L'aggiornamento è incompleto.")
    for name, body in files.items():
        if name.endswith(".py"):
            compile(body, name, "exec")
    return info, files


def install(data: bytes) -> int:
    """Sostituisce il programma, dopo una copia dell'archivio. Vale dal prossimo avvio."""
    if not config.SHARED:
        raise UpdateError("Questa copia si aggiorna dalla sua cartella.")
    info, files = check(data)
    if info["versione"] <= current():
        raise UpdateError(f"Hai già la versione {current()}: questo file contiene la {info['versione']}.")
    if config.DB_PATH.exists():
        save = config.DATA_DIR / "backup"
        save.mkdir(exist_ok=True)
        src, dst = sqlite3.connect(config.DB_PATH), sqlite3.connect(save / f"tutor-versione-{current()}.db")
        src.backup(dst)
        src.close()
        dst.close()
    new, old, now = (config.HOME / n for n in ("programma.nuovo", "programma.vecchio", "programma"))
    part = config.HOME / "programma.parte"
    for folder in (part, new):
        shutil.rmtree(folder, ignore_errors=True)
    for name, body in files.items():
        (part / name).parent.mkdir(parents=True, exist_ok=True)
        (part / name).write_bytes(body)
    part.rename(new)
    if sys.platform == "win32":             # Windows non sposta i file in uso: fa lo scambio tools/win/avvia.py, a tutor spento
        return info["versione"]
    shutil.rmtree(old, ignore_errors=True)
    now.rename(old)
    new.rename(now)
    return info["versione"]


def restart():
    os._exit(RESTART)
