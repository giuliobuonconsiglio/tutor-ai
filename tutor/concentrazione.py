"""Sessioni di concentrazione: la webcam (solo nell'app Mac) segue gli occhi, capisce se guardi lo schermo, misura il tempo e ti richiama.

La webcam la usa l'app, vedi tools/mac/concentrazione.swift e sguardo.swift; qui c'è quello che serve alla pagina. I due si parlano con dei
file nella cartella data/concentrazione: comando.json (scritto qui), stato.json e sessioni/*.json (scritti dall'app).
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import sqlite3
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from . import config, db, deepseek, planner

ALERTS = {"meme": "Meme", "video": "Video", "suoneria": "Suoni"}        # se ne possono scegliere più di uno
TYPES = {"meme": ["jpg", "jpeg", "png", "gif", "heic", "webp"], "video": ["mp4", "mov", "m4v"],
         "suoneria": ["mp3", "m4a", "m4r", "wav", "aiff", "aif", "caf"]}
REASONS = {"assente": "Non eri davanti al Mac", "testa": "Testa girata", "giu": "Sguardo in basso", "occhi": "Occhi fuori dallo schermo",
           "chiusi": "Occhi chiusi"}
SYSTEM_SOUNDS = ["/System/Library/PrivateFrameworks/ToneLibrary.framework/Versions/A/Resources/Ringtones", "/System/Library/Sounds"]
DEFAULTS = {"avvisi": ["meme"], "scelte": {}, "attesa": 8, "volume": 0.7, "intero": False, "riprendi": False, "sensibilita": "media", "carta": False}
ALIVE = 5               # secondi: se lo stato è più vecchio l'app non sta misurando


def available() -> bool:
    """L'app aperta sa usare la webcam (le versioni vecchie dell'app e il browser no)."""
    return bool(os.getenv("TUTOR_CONCENTRAZIONE"))


def folder() -> Path:
    return Path(os.getenv("TUTOR_CONCENTRAZIONE") or config.DATA_DIR / "concentrazione")


# ------------------------------------------------------------------ scelte e file per l'avviso
def options() -> dict:
    saved = dict(deepseek.setting("concentrazione") or {})
    old = saved.pop("avviso", None)                             # prima l'avviso era uno solo, e così la suoneria
    if old and "avvisi" not in saved:
        saved["avvisi"] = [old] if old in ALERTS else []
    o = DEFAULTS | saved
    if isinstance(o["scelte"].get("suoneria"), str):
        o["scelte"] = o["scelte"] | {"suoneria": [o["scelte"]["suoneria"]]}
    return o


def save_options(**kw):
    deepseek.set_setting("concentrazione", options() | kw)


def library(kind: str) -> dict[str, str]:
    """Nome da mostrare → file: prima i tuoi, poi (per le suonerie) quelle del Mac."""
    out = {}
    if kind not in TYPES:
        return out
    for i, root in enumerate([folder() / "avvisi" / kind] + (SYSTEM_SOUNDS if kind == "suoneria" else [])):
        for f in sorted(Path(root).glob("*"), key=lambda f: f.name.lower()):
            if f.suffix.lower().lstrip(".") in TYPES[kind] and not f.name.startswith("."):
                name = f.name if i == 0 else f"{f.stem.split('-EncoreInfinitum')[0]} (Mac)"
                out.setdefault(name, str(f))
    return out


def add_file(kind: str, name: str, data: bytes) -> str:
    """Copia un file scelto dall'utente; ritorna il nome con cui compare."""
    stem, _, ext = Path(name).name.rpartition(".")
    if ext.lower() not in TYPES[kind]:
        raise ValueError("Tipo di file non adatto")
    stem = re.sub(r"[^\w .()'-]", "_", stem).strip(" .")[:80] or kind
    dest = folder() / "avvisi" / kind
    dest.mkdir(parents=True, exist_ok=True)
    f = dest / f"{stem}.{ext.lower()}"
    n = 2
    while f.exists() and f.read_bytes() != data:
        f = dest / f"{stem} ({n}).{ext.lower()}"
        n += 1
    f.write_bytes(data)
    return f.name


def is_mine(path: str) -> bool:
    return (folder() / "avvisi") in Path(path).parents


def remove_file(path: str):
    if is_mine(path):
        Path(path).unlink(missing_ok=True)


def for_app(o: dict) -> dict:
    """Le opzioni come le vuole l'app: i file fra cui pescare al posto dei nomi."""
    alerts = []
    for kind in [k for k in ALERTS if k in o["avvisi"]]:
        files, pick = library(kind), o["scelte"].get(kind)
        if kind == "suoneria" and pick == []:       # tolti tutti i suoni dalla pagina
            continue
        if kind == "suoneria":                      # suonano tutte insieme; senza una scelta la prima
            chosen = [files[n] for n in pick or [] if n in files] or list(files.values())[:1]
        else:                                       # una sola, a caso se non è scelta
            chosen = [files[pick]] if pick in files else list(files.values())
        alerts.append({"tipo": kind, "file": chosen})
    first = alerts[0] if alerts else {"tipo": "nessuno", "file": []}        # per un'app più vecchia, che conosce un avviso solo
    return {"avvisi": alerts, "avviso": first["tipo"], "file": first["file"], "attesa": float(o["attesa"]), "volume": float(o["volume"]), "intero": bool(o["intero"]),
            "riprendi": bool(o["riprendi"]), "sensibilita": o["sensibilita"], "carta": bool(o["carta"])}


# ------------------------------------------------------------------ comandi e stato
def send(action: str, exam_id: int | None = None) -> str:
    """avvia, calibra, calibra_lunga, mirino, pausa, riprendi, fine, prova, ferma_prova, opzioni (solo per aggiornarle a sessione aperta)"""
    cid = f"{time.time_ns()}-{random.randrange(10**6)}"
    folder().mkdir(parents=True, exist_ok=True)
    tmp = folder() / "comando.tmp"
    tmp.write_text(json.dumps({"id": cid, "azione": action, "esame": exam_id, "opzioni": for_app(options())}), encoding="utf-8")
    tmp.replace(folder() / "comando.json")
    return cid


def state() -> dict:
    """Quello che l'app sta facendo; fase «fermo» se non misura."""
    try:
        s = json.loads((folder() / "stato.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"fase": "fermo"}
    if s.get("fase") not in ("fermo", "errore") and time.time() - s.get("aggiornato", 0) > ALIVE:
        return {"fase": "fermo", "comando": s.get("comando")}
    return s


def wait(cid: str, seconds: float = 2.5) -> bool:
    """Aspetta che l'app abbia ricevuto il comando."""
    end = time.time() + seconds
    while time.time() < end:
        if state().get("comando") == cid:
            return True
        time.sleep(0.1)
    return False


# ------------------------------------------------------------------ che argomento si sta studiando
MARK_LIFE = 6 * 3600    # secondi: un argomento scelto ieri non vale per la sessione di oggi


def _marks() -> list[list]:
    """[ora in secondi, id dell'argomento o None], dal più vecchio."""
    try:
        return json.loads((folder() / "argomenti.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def topic() -> int | None:
    """L'argomento a cui va il tempo misurato adesso."""
    m = _marks()
    return m[-1][1] if m and time.time() - m[-1][0] < MARK_LIFE else None


def mark(chapter_id: int | None):
    """Da adesso si studia questo argomento. Si può chiamare a ogni giro di pagina: scrive solo se cambia (o se la scelta sta per scadere)."""
    m = _marks()
    if m and m[-1][1] == chapter_id and time.time() - m[-1][0] < MARK_LIFE / 2:
        return
    folder().mkdir(parents=True, exist_ok=True)
    tmp = folder() / "argomenti.tmp"
    tmp.write_text(json.dumps((m + [[time.time(), chapter_id]])[-1000:]), encoding="utf-8")
    tmp.replace(folder() / "argomenti.json")


def _topics_of(start: float, seconds: float) -> list[list]:
    """Gli argomenti di una sessione: [secondi dall'inizio, id]."""
    out = []
    for t, cid in _marks():
        if t <= start:
            out = [[0, cid]] if start - t < MARK_LIFE else []
        elif t < start + seconds and (not out or out[-1][1] != cid):
            out.append([round(t - start, 1), cid])
    return out


# ------------------------------------------------------------------ archivio e statistiche
def collect(con) -> int:
    """Porta nell'archivio le sessioni finite, anche quelle interrotte da una chiusura improvvisa."""
    n = 0
    for f in sorted((folder() / "sessioni").glob("*.json")):
        try:
            s = json.loads(f.read_text(encoding="utf-8"))
            if not s["finita"] and time.time() - f.stat().st_mtime < 30:
                continue                            # è quella in corso
            if s["concentrato"] + s["distratto"] >= 10:
                exam = s["esame"] if s["esame"] and db.exam(con, s["esame"]) else None
                con.execute("INSERT OR REPLACE INTO focus(uid, exam_id, started_at, ended_at, focused_s, distracted_s, paused_s, distractions, "
                            "longest_s, detail_json) VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (s["id"], exam, s["inizio"][:19], s["fine"][:19], s["concentrato"], s["distratto"], s["pausa"], s["distrazioni"],
                             s["piu_lungo"], json.dumps({"tratti": s["tratti"], "durata": s["durata"], "motivi": s["motivi"],
                                                    "argomenti": _topics_of(datetime.fromisoformat(s["inizio"][:19]).timestamp(), s["durata"])})))
                con.commit()
                n += 1
        except (ValueError, KeyError, TypeError, OSError):
            f.replace(f.with_suffix(".rovinato"))   # non blocca le altre
            continue
        f.unlink()
    return n


def sessions(con, exam_id: int | None = None) -> list[dict]:
    q = "SELECT * FROM focus" + (" WHERE exam_id=?" if exam_id else "") + " ORDER BY started_at DESC"
    return [dict(r, detail=json.loads(r.pop("detail_json"))) for r in db.rows(con.execute(q, (exam_id,) if exam_id else ()))]


def delete(con, sid: int):
    con.execute("DELETE FROM focus WHERE id=?", (sid,))
    con.commit()


def totals(ss: list[dict]) -> dict:
    f, d = sum(s["focused_s"] for s in ss), sum(s["distracted_s"] for s in ss)
    return {"concentrato": f, "distratto": d, "quota": f / (f + d) if f + d else None, "distrazioni": sum(s["distractions"] for s in ss),
            "piu_lungo": max((s["longest_s"] for s in ss), default=0)}


def by_day(ss: list[dict], today: date, days: int) -> list[dict]:
    """Un giorno per riga, anche quelli senza sessioni."""
    out = {today - timedelta(days=i): {"concentrato": 0.0, "distratto": 0.0} for i in range(days - 1, -1, -1)}
    for s in ss:
        d = date.fromisoformat(s["started_at"][:10])
        if d in out:
            out[d]["concentrato"] += s["focused_s"]
            out[d]["distratto"] += s["distracted_s"]
    return [{"giorno": d, **v} for d, v in out.items()]


def reasons(ss: list[dict]) -> dict[str, float]:
    out = {}
    for s in ss:
        for k, v in s["detail"].get("motivi", {}).items():
            out[REASONS.get(k, k)] = out.get(REASONS.get(k, k), 0) + v
    return dict(sorted(out.items(), key=lambda x: -x[1]))


LONG = 10               # secondi: le distrazioni che interrompono davvero lo studio, non le occhiate


def by_topic(con, ss: list[dict], exam_id: int | None = None) -> list[dict]:
    """Tempo per argomento, da quello in cui ci si distrae di più. Conta solo il tempo in cui l'argomento era noto."""
    out = {}
    for s in ss:
        tops, cuts, end = s["detail"].get("argomenti", []), s["detail"]["tratti"], s["detail"]["durata"]
        for (a, cid), b in zip(tops, [t[0] for t in tops[1:]] + [end]):
            if cid is None:
                continue
            r = out.setdefault((cid, s["started_at"]), {"concentrato": 0.0, "distratto": 0.0, "lunghe": 0})
            for (x, k), y in zip(cuts, [c[0] for c in cuts[1:]] + [end]):
                if k != "p" and min(b, y) > max(a, x):
                    r["concentrato" if k == "c" else "distratto"] += min(b, y) - max(a, x)
                    r["lunghe"] += k == "d" and y - x >= LONG and a <= x < b
    rows = {}
    for (cid, started), r in out.items():
        ch = db.chapter(con, cid)
        # Un id può tornare in uso dopo aver eliminato un esame: l'argomento deve esistere già allora.
        if not ch or ch["created_at"][:19] > started or exam_id and ch["exam_id"] != exam_id:
            continue
        t = rows.setdefault(cid, {"id": cid, "argomento": ch["title"], "esame": ch["exam_id"], "concentrato": 0.0, "distratto": 0.0, "lunghe": 0,
                                  "pagine": ch.get("pages"), "minuti": (planner.est_minutes if ch["due"] is None else planner.review_minutes)(ch["text"])})
        for k in r:
            t[k] += r[k]
    for t in rows.values():
        t["tempo"] = t["concentrato"] + t["distratto"]
        t["quota"] = t["distratto"] / t["tempo"] if t["tempo"] else 0.0
        t["blocco"] = block(t)
    return sorted((t for t in rows.values() if t["tempo"] >= 60), key=lambda t: -t["quota"])


def block(t: dict) -> int | None:
    """Quanti minuti studiare di fila: quanto si resta concentrati, in media, fra due distrazioni lunghe. None se i dati sono pochi."""
    if t["concentrato"] + t["distratto"] < 20 * 60 or t["lunghe"] < 2:
        return None
    return min(50, max(15, 5 * round(t["concentrato"] / t["lunghe"] / 300)))


def to_split(rows: list[dict]) -> list[dict]:
    """Gli argomenti in cui ci si distrae più del solito e che conviene dividere: in quante sessioni e di quanti minuti."""
    tot = sum(t["tempo"] for t in rows)
    usual = sum(t["distratto"] for t in rows) / tot if tot else 0
    out = []
    for t in rows:
        if t["blocco"] and t["quota"] > 1.2 * usual and t["minuti"] > 1.2 * t["blocco"]:
            n = math.ceil(t["minuti"] / t["blocco"])
            out.append(t | {"sessioni": n, "durata": math.ceil(t["minuti"] / n), "solito": usual})
    return out


def timeline(s: dict) -> list[dict]:
    """I tratti di una sessione: inizio, fine, stato."""
    t0 = datetime.fromisoformat(s["started_at"])
    cuts, names = s["detail"]["tratti"], {"c": "Concentrato", "d": "Non concentrato", "p": "Pausa"}
    ends = [c[0] for c in cuts[1:]] + [s["detail"]["durata"]]
    return [{"inizio": t0 + timedelta(seconds=a), "fine": t0 + timedelta(seconds=b), "stato": names[k]} for (a, k), b in zip(cuts, ends) if b > a]
