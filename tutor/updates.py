"""Release dei modelli DeepSeek: elenco incluso nell'app + aggiornamento dal changelog ufficiale."""
from __future__ import annotations

import json
import re
import urllib.request
from datetime import datetime

from . import config

CHANGELOG_URL = "https://api-docs.deepseek.com/updates"
CACHE = config.DATA_DIR / "deepseek_updates.json"

# Dal changelog ufficiale (api-docs.deepseek.com/updates), aggiornato al 18/12/2026.
RELEASES = [
    {"data": "2026-12-14", "titolo": "DeepSeek-V4.1-Flash-1214", "modello": "deepseek-flash",
     "nota": "Aggiornamento di V4.1 Flash: migliori capacità agentiche, computer use e costruzione di progetti. Stesso nome e stesso prezzo."},
    {"data": "2026-11-13", "titolo": "API applicative", "modello": "deepseek-flash",
     "nota": "Ricerca web, ricerca con ragionamento, input di file, lettura di URL e controllo di sicurezza disponibili via API."},
    {"data": "2026-10-17", "titolo": "DeepSeek-V4.1-Flash-1017 e API di ricerca", "modello": "deepseek-flash",
     "nota": "V4.1 Flash più economico e più veloce; apertura dell'API di ricerca."},
    {"data": "2026-09-10", "titolo": "DeepSeek-V4.1-Flash", "modello": "deepseek-flash",
     "nota": "Nuovo nome deepseek-flash, sempre all'ultima V4.1 Flash; multimodale nativo; deepseek-v4-flash viene reindirizzato qui; prezzi ridotti."},
    {"data": "2026-08-21", "titolo": "DeepSeek-V4-Flash-Vision-Exp", "modello": "deepseek-v4-flash-vision-exp",
     "nota": "Modello sperimentale con visione."},
    {"data": "2026-08-13", "titolo": "DeepSeek-V4-Pro (GA)", "modello": "deepseek-v4-pro",
     "nota": "Disponibilità generale; livelli di ragionamento low/high/max; prezzi diversi in fascia di punta e fuori punta."},
    {"data": "2026-07-31", "titolo": "DeepSeek-V4-Flash-0731", "modello": "deepseek-v4-flash",
     "nota": "V4-Flash in beta pubblica con risultati agentici migliori."},
    {"data": "2026-07-24", "titolo": "Ritiro deepseek-chat e deepseek-reasoner", "modello": "—",
     "nota": "I vecchi nomi non sono più disponibili."},
    {"data": "2026-04-24", "titolo": "DeepSeek-V4", "modello": "deepseek-v4-pro, deepseek-v4-flash",
     "nota": "Prima uscita di V4-Pro e V4-Flash."},
]


def fetch_changelog(timeout: int = 15) -> dict:
    """Scarica il changelog ufficiale (versione markdown se disponibile) e lo salva in cache."""
    text, src = None, None
    for url in (CHANGELOG_URL + ".md", CHANGELOG_URL):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "tutor-ai"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read().decode("utf-8", errors="replace")
        except Exception:
            continue
        if url.endswith(".md") and not raw.lstrip().startswith("<"):
            text, src = raw, url
            break
        body = re.sub(r"(?is)<(script|style|nav|header|footer).*?</\1>", " ", raw)
        body = re.sub(r"(?i)<h[1-3][^>]*>", "\n\n### ", body)
        body = re.sub(r"(?i)<(br|/p|/li|/h[1-6])[^>]*>", "\n", body)
        body = re.sub(r"(?i)<li[^>]*>", "\n- ", body)
        body = re.sub(r"<[^>]+>", "", body)
        body = re.sub(r"\n\s*\n+", "\n\n", body)
        text, src = body.strip(), url
        break
    if text is None:
        raise RuntimeError("Impossibile raggiungere il changelog di DeepSeek")
    data = {"testo": text, "fonte": src, "scaricato": datetime.now().isoformat(timespec="minutes")}
    CACHE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def cached_changelog() -> dict | None:
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception:
        return None
