"""Pomodori: studio e pause a tempo, anche senza webcam.

Il conto lo tiene un filo del server e non la pagina: così il cambio arriva puntuale anche se la finestra è nascosta e stai studiando in un'altra
app. Lo stato è in data/pomodoro.json; pomodoro.vivo segna l'ultimo istante in cui il conto girava, per accorgersi che il computer ha dormito.
Se è aperta una sessione di concentrazione, nelle pause si ferma anche quella (webcam spenta, nessun avviso) e riparte con lo studio.
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from datetime import date, datetime, timedelta

from . import concentrazione, config, deepseek

DEFAULTS = {"studio": 25, "pausa": 5, "lunga": 15, "ogni": 4, "suono": True, "da_solo": False, "vista": "cifre"}
VIEWS = {"cifre": "Cifre", "quadrante": "Quadrante", "tutti": "Tutti e due"}
NAMES = {"studio": "Studio", "pausa": "Pausa", "lunga": "Pausa lunga", "pronto": "Pausa finita"}
GAP = 30                # secondi senza conto: il computer dormiva o l'app era chiusa
STALE = 6 * 3600        # secondi: un giro lasciato a metà ieri non ricompare oggi
SCHEMA = """
CREATE TABLE IF NOT EXISTS pomodori (
    id INTEGER PRIMARY KEY,
    exam_id INTEGER,
    started_at TEXT NOT NULL,       -- ora locale
    seconds REAL NOT NULL,          -- studio effettivo, senza le interruzioni
    complete INTEGER NOT NULL       -- 0 = interrotto prima della fine
);
"""
_lock = threading.RLock()


# ------------------------------------------------------------------ scelte
def options() -> dict:
    return DEFAULTS | (deepseek.setting("pomodoro") or {})


def save_options(**kw):
    deepseek.set_setting("pomodoro", options() | kw)


# ------------------------------------------------------------------ stato
def _file(name: str = "pomodoro.json"):
    return config.DATA_DIR / name


def _read() -> dict | None:
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _runs(s: dict) -> bool:
    return s["fase"] != "pronto" and s["resto"] is None


def _put(s: dict):
    """Ogni cambio ha un id nuovo: il filo che contava per il vecchio se ne accorge e finisce."""
    s["id"], s["da"] = uuid.uuid4().hex, time.time()
    _file("pomodoro.vivo").touch()
    tmp = _file("pomodoro.tmp")
    tmp.write_text(json.dumps(s), encoding="utf-8")
    tmp.replace(_file())
    _watch(s)


def _watch(s: dict):
    name = f"pomodoro-{s['id']}"
    if _runs(s) and not any(t.name == name for t in threading.enumerate()):
        threading.Thread(target=_count, args=(s["id"],), name=name, daemon=True).start()


def current() -> dict | None:
    """Il pomodoro in corso con i secondi che restano («resta»), o None. Dopo un riavvio dell'app fa ripartire il conto."""
    with _lock:
        s = _read()
        if s and not _runs(s) and time.time() - s["da"] > STALE:
            stop()
            return None
        if not s:
            return None
        _watch(s)
    left = 0 if s["fase"] == "pronto" else s["resto"] if s["resto"] is not None else s["fine"] - time.time()
    return s | {"resta": max(0.0, left), "in_pausa": s["resto"] is not None}


def in_break() -> bool:
    s = _read()
    return bool(s) and s["fase"] != "studio"


# ------------------------------------------------------------------ comandi
def _enter(s: dict, phase: str):
    seconds = options()[phase] * 60
    _put(s | {"fase": phase, "durata": seconds, "inizio": time.time(), "fine": time.time() + seconds, "resto": None})


def _study(s: dict):
    if s["fase"] == "lunga" or s["fase"] == "pronto" and s["fatti"] >= options()["ogni"]:
        s = s | {"fatti": 0}
    _focus_on(s)
    _enter(s, "studio")


def start(exam_id: int | None = None):
    with _lock:
        if not _read():
            _study({"fase": "pronto", "fatti": 0, "esame": exam_id, "fermata": False})


def pause():
    with _lock:
        s = _read()
        if s and _runs(s):
            _focus_off(s)
            _put(s | {"resto": max(1.0, s["fine"] - time.time())})


def resume():
    with _lock:
        s = _read()
        if s and s["resto"] is not None:
            if s["fase"] == "studio":
                _focus_on(s)
            _put(s | {"fine": time.time() + s["resto"], "resto": None})


def skip():
    """Subito alla fase dopo: dallo studio alla pausa (il pomodoro non conta come completo), dalla pausa allo studio."""
    with _lock:
        s = _read()
        if s and s["fase"] == "studio":
            _log(s, False)
            _rest(s)
        elif s:
            _study(s)


def stop():
    with _lock:
        s = _read()
        if s and s["fase"] == "studio":
            _log(s, False)
        _file().unlink(missing_ok=True)


def _rest(s: dict):
    _focus_off(s)
    _enter(s, "lunga" if s["fatti"] and s["fatti"] % options()["ogni"] == 0 else "pausa")


# ------------------------------------------------------------------ il conto
def _count(sid: str):
    awake = _keep_awake()
    try:
        away = False            # la sessione di concentrazione si è fermata davvero, in questa pausa
        asked = time.time()
        while True:
            with _lock:
                s = _read()
                if not s or s["id"] != sid:
                    return
                now, alive = time.time(), _file("pomodoro.vivo")
                last = alive.stat().st_mtime if alive.exists() else now
                if now - last > GAP and s["fase"] == "studio":      # mentre il computer dormiva non studiavi
                    s["fermata"] = concentrazione.available() and concentrazione.state()["fase"] in ("attivo", "lontano", "pausa")
                    _put(s | {"resto": max(1.0, s["fine"] - last)})
                    return
                if now >= s["fine"] and not _recording():
                    _finish(s, late=now - s["fine"] > GAP)
                    return
                alive.touch()
                if s["fase"] != "studio" and concentrazione.available():
                    f = concentrazione.state()["fase"]
                    if f in ("pausa", "fermo", "errore"):
                        away = True
                    elif f == "attivo" and away:                    # ha ripreso la sessione: la pausa è finita prima
                        s["fermata"] = False
                        _study(s)
                        return
                    elif f == "attivo" and now - asked > 3:         # il comando si era perso
                        _focus_off(s)
                        asked = now
            time.sleep(0.5)
    finally:
        if awake:
            awake.terminate()


def _finish(s: dict, late: bool):
    if s["fase"] == "studio":
        s["fatti"] += 1
        _log(s, True)
        _rest(s)
        long = _read()["fase"] == "lunga"
        _ring("Glass", "Pomodoro finito", f"Pausa di {options()['lunga' if long else 'pausa']} minuti.")
    elif options()["da_solo"] and not late:
        _study(s)
        _ring("Hero", "Pausa finita", "Si ricomincia a studiare.")
    else:
        _put(s | {"fase": "pronto", "fatti": 0 if s["fase"] == "lunga" else s["fatti"]})
        if not late:
            _ring("Hero", "Pausa finita", "Quando sei pronto fai partire il prossimo pomodoro.")


def _recording() -> bool:
    """Stai registrando una ripetizione (lo sa solo la sessione di concentrazione): la pausa aspetta che tu finisca."""
    return concentrazione.available() and concentrazione.state().get("registra", False)


def _focus_off(s: dict):
    if concentrazione.available() and concentrazione.state()["fase"] in ("attivo", "lontano"):
        concentrazione.send("pausa")
        s["fermata"] = True


def _focus_on(s: dict):
    """Riprende la sessione solo se l'aveva fermata il pomodoro."""
    if s["fermata"] and concentrazione.available() and concentrazione.state()["fase"] == "pausa":
        concentrazione.send("riprendi")
    s["fermata"] = False


# ------------------------------------------------------------------ quadrante
SCALES = [(5, 1, 4), (10, 1, 2), (15, 5, 5), (20, 5, 5), (30, 5, 5), (45, 5, 5), (60, 5, 5), (90, 15, 3), (120, 10, 2), (180, 15, 3)]


def scale(minutes: float) -> tuple[int, int, int]:
    """Il quadrante più piccolo che contiene la durata: minuti di un giro, minuti fra due numeri, tacche fra due numeri."""
    return next((x for x in SCALES if x[0] >= minutes), SCALES[-1])


def dial(left: float, total: float, kind: str, still: bool = False) -> str:
    """Timer analogico in SVG: lo spicchio è il tempo che resta e i numeri dicono quanti minuti. La lancetta gira in senso orario e a zero è in alto."""
    whole, step, ticks = scale(total / 60)

    def at(minutes: float, r: float) -> tuple[float, float]:
        a = -2 * math.pi * minutes / whole
        return round(100 + r * math.sin(a), 2), round(100 - r * math.cos(a), 2)
    m = min(whole, max(0.0, left / 60))
    out = ['<circle class="fondo" cx="100" cy="100" r="97"/>']
    if m >= whole - 1e-6:
        out.append('<circle class="resto" cx="100" cy="100" r="66"/>')
    elif m > 0:
        x, y = at(m, 66)
        out.append(f'<path class="resto" d="M100 100L{x} {y}A66 66 0 {int(m > whole / 2)} 1 100 34Z"/>')
    for i in range(whole // step * ticks):
        big, v = i % ticks == 0, i * step / ticks
        (a, b), (c, d) = at(v, 73), at(v, 78 if big else 76)
        out.append(f'<line class="{"tacca grande" if big else "tacca"}" x1="{a}" y1="{b}" x2="{c}" y2="{d}"/>')
        if big:
            x, y = at(v, 87)
            out.append(f'<text x="{x}" y="{y + 3.6:.2f}">{i * step // ticks}</text>')
    x, y = at(m, 66)
    out.append(f'<line class="lancetta" x1="100" y1="100" x2="{x}" y2="{y}"/><circle class="perno" cx="100" cy="100" r="5"/>')
    minutes = math.ceil(m - 1e-6)
    label = "Resta 1 minuto" if minutes == 1 else f"Restano {minutes} minuti"
    return f'<svg class="quadrante {kind}{" fermo" if still else ""}" viewBox="0 0 200 200" role="img" aria-label="{label}">{"".join(out)}</svg>'


# ------------------------------------------------------------------ suono e computer sveglio
def _run(*cmd: str):
    try:
        return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return None


def _ring(sound: str, title: str, text: str):
    if sys.platform == "darwin":
        _run("osascript", "-e", f'display notification "{text}" with title "{title}"')
        if options()["suono"]:
            _run("afplay", f"/System/Library/Sounds/{sound}.aiff")
    elif sys.platform == "win32" and options()["suono"]:
        import winsound
        try:
            winsound.PlaySound("SystemExclamation" if sound == "Glass" else "SystemAsterisk", winsound.SND_ALIAS | winsound.SND_ASYNC)
        except RuntimeError:
            pass


def _keep_awake():
    """Chi legge a lungo non tocca il computer, che andrebbe in stop. Lo schermo può spegnersi lo stesso."""
    if sys.platform == "darwin":
        return _run("caffeinate", "-i", "-w", str(os.getpid()))        # -w: si spegne anche se il programma viene chiuso durante il conto
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)      # vale per questo filo e finisce con lui
    return None


# ------------------------------------------------------------------ archivio
def _con(path=None):
    con = sqlite3.connect(path or config.DB_PATH)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def _log(s: dict, complete: bool):
    done = s["durata"] - (0 if complete else max(0.0, s["resto"] if s["resto"] is not None else s["fine"] - time.time()))
    if not complete and done < 60:
        return
    con = _con()
    try:
        con.execute("INSERT INTO pomodori(exam_id, started_at, seconds, complete) VALUES (?,?,?,?)",
                    (s["esame"], datetime.fromtimestamp(s["inizio"]).isoformat(timespec="seconds"), done, int(complete)))
        con.commit()
    except sqlite3.Error:
        pass                    # il registro non deve fermare il conto
    finally:
        con.close()


def by_day(today: date, days: int = 7) -> list[dict]:
    """Un giorno per riga, dal più vecchio: pomodori completi e secondi di studio."""
    first = today - timedelta(days=days - 1)
    con = _con()
    got = {r["d"]: r for r in con.execute("SELECT substr(started_at,1,10) d, sum(complete) n, sum(seconds) s FROM pomodori WHERE started_at>=? GROUP BY d",
                                          (first.isoformat(),))}
    con.close()
    out = []
    for i in range(days):
        d = first + timedelta(days=i)
        r = got.get(d.isoformat())
        out.append({"giorno": d, "pomodori": r["n"] if r else 0, "secondi": r["s"] if r else 0.0})
    return out
