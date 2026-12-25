"""Lettore delle sbobine: conserva i PDF, li collega ai capitoli già creati e ricorda le parti segnate da chi studia.

Due segni: «importante» e «non_chiesto» (all'esame non lo chiedono: si salta apposta). Un segno fatto sul PDF sta su una pagina di un
file, così vale anche per il capitolo accanto se la pagina è in comune; uno fatto sul testo sta sul capitolo. spans() li ritrova nel testo
del capitolo, che può avere spazi e a capo diversi dal PDF: si confrontano solo lettere e numeri. exam_text() e study_text() danno il
testo da mandare a DeepSeek; senza segni è identico a quello del capitolo.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

import streamlit.components.v1 as components

from . import config, db

KINDS = ("importante", "non_chiesto")
GRAM, STEP = 24, 12             # impronte per riconoscere le pagine di un capitolo: 24 lettere, una ogni 12
MIN_COVER = 0.3                 # parte del capitolo che deve ritrovarsi nel PDF per collegarlo
UI = Path(__file__).parent / "reader_ui"


def folder() -> Path:
    d = config.DATA_DIR / "sbobine"
    d.mkdir(parents=True, exist_ok=True)
    return d


_view = components.declare_component("lettore", path=str(UI))
components.declare_component("sbobine", path=str(folder()))        # solo per servire i PDF al lettore, che sta nella stessa app


# ------------------------------------------------------------------ testo senza spazi
@lru_cache(maxsize=64)
def norm(text: str) -> tuple[str, list[int]]:
    """Solo lettere e numeri, minuscoli e senza accenti; e per ognuno la posizione nel testo."""
    out, where = [], []
    for i, ch in enumerate(text):
        for c in (ch.lower() if ch.isascii() else unicodedata.normalize("NFKD", ch).lower()):
            if c.isalnum():
                out.append(c)
                where.append(i)
    return "".join(out), where


# ------------------------------------------------------------------ file
def add_file(con, exam_id: int, name: str, data: bytes) -> int:
    """Conserva il PDF e il testo delle sue pagine. Lo stesso file si salva una volta sola."""
    from pypdf import PdfReader
    sha = hashlib.sha256(data).hexdigest()[:24]
    if row := con.execute("SELECT id FROM sources WHERE exam_id=? AND sha=?", (exam_id, sha)).fetchone():
        return row["id"]
    pages = [norm(p.extract_text() or "")[0] for p in PdfReader(io.BytesIO(data)).pages]
    for suffix, body in ((".json", json.dumps(pages).encode()), (".pdf", data)):
        tmp = folder() / f"{sha}{suffix}.tmp"
        tmp.write_bytes(body)
        tmp.replace(folder() / (sha + suffix))
    cur = con.execute("INSERT INTO sources(exam_id, name, sha, pages, created_at) VALUES (?,?,?,?,?)", (exam_id, name, sha, len(pages), db.now()))
    con.commit()
    return cur.lastrowid


def files(con, exam_id: int) -> list[dict]:
    return db.rows(con.execute("SELECT * FROM sources WHERE exam_id=? ORDER BY id", (exam_id,)))


def source(con, ch: dict) -> dict | None:
    r = con.execute("SELECT * FROM sources WHERE id=?", (ch.get("source_id"),)).fetchone()
    return dict(r) if r and (folder() / f"{r['sha']}.pdf").exists() else None


@lru_cache(maxsize=8)
def _pages(path: str) -> list[str]:
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return []


def page_texts(sha: str) -> list[str]:
    return _pages(str(folder() / f"{sha}.json"))


def cleanup(con):
    """Toglie i PDF degli esami eliminati."""
    used = {r["sha"] for r in con.execute("SELECT DISTINCT sha FROM sources")}
    for f in folder().iterdir():
        if f.suffix in (".pdf", ".json") and f.stem not in used:
            f.unlink(missing_ok=True)


# ------------------------------------------------------------------ collegamento con i capitoli
def match(chapters: list[dict], pages: list[str]) -> dict[int, tuple[float, list[int]]]:
    """Capitolo → (parte del testo ritrovata nel file, pagine in cui si trova, da 1)."""
    where, seen = {}, Counter()
    for n, p in enumerate(pages, 1):
        for j in range(0, len(p) - GRAM + 1, STEP):
            g = p[j:j + GRAM]
            seen[g] += 1
            where[g] = n, j
    out = {}
    for c in chapters:
        t, hits, runs = norm(c["text"])[0], defaultdict(set), {}
        for i in range(len(t) - GRAM + 1):
            g = t[i:i + GRAM]
            if seen.get(g) != 1:                # le intestazioni ripetute non dicono niente
                continue
            page, j = where[g]
            runs[page, j] = k = runs.get((page, j - STEP), 0) + 1
            if k >= 3:                          # almeno 48 lettere di fila: una frase, non due parole che si ripetono
                hits[page] |= {j, j - STEP, j - 2 * STEP}
        n = {p: len(g) for p, g in hits.items()}
        cover = min(1.0, sum(n.values()) * STEP / max(len(t), 1))
        if not n:
            continue
        near = lambda p: any(n.get(q, 0) >= 8 for q in (p - 1, p + 1))
        out[c["id"]] = cover, sorted(p for p, k in n.items() if k >= 8 or (k >= 3 and near(p)) or len(t) < 300)
    return out


def link(con, exam_id: int, known: dict[int, int] | None = None) -> int:
    """Collega ai PDF i capitoli che non ne hanno uno. known: capitolo → file da cui viene, per le scansioni, dove il testo non basta."""
    todo = [c for c in db.chapters(con, exam_id) if not source(con, c)]
    best: dict[int, tuple[float, int, list[int]]] = {}
    for s in files(con, exam_id) if todo else []:
        for cid, (cover, pages) in match(todo, page_texts(s["sha"])).items():
            if pages and cover >= MIN_COVER and cover > best.get(cid, (0,))[0]:
                best[cid] = cover, s["id"], pages
    for c in todo:
        if c["id"] in best:
            _, sid, pages = best[c["id"]]
        elif (known or {}).get(c["id"]) and c["page_from"]:
            sid, pages = known[c["id"]], list(range(c["page_from"], (c["page_to"] or c["page_from"]) + 1))
        else:
            continue
        db.update_chapter(con, c["id"], source_id=sid, pdf_pages=json.dumps(pages))
        best.setdefault(c["id"], (0, sid, pages))
    return len(best)


def attach(con, ch: dict, source_id: int, first: int, last: int):
    """Collegamento scelto a mano."""
    db.update_chapter(con, ch["id"], source_id=source_id, pdf_pages=json.dumps(list(range(first, last + 1))))


def pages_of(ch: dict) -> list[int]:
    return json.loads(ch.get("pdf_pages") or "[]")


# ------------------------------------------------------------------ segni
def marks(con, ch: dict) -> list[dict]:
    """Segni sulle pagine del capitolo e sul suo testo, dal primo all'ultimo fatto."""
    rows = db.rows(con.execute("SELECT * FROM marks WHERE chapter_id=? OR source_id=? ORDER BY at, id", (ch["id"], ch.get("source_id"))))
    pages = set(pages_of(ch))
    return [m for m in rows if m["chapter_id"] == ch["id"] or m["page"] in pages]


def save_marks(con, ch: dict, new: list[dict]):
    """Sostituisce i segni del capitolo con quelli arrivati dal lettore, che li manda sempre tutti."""
    pages, good = set(pages_of(ch)), []
    for m in new:
        try:
            page = None if m["page"] is None else int(m["page"])
            row = (str(m["id"])[:40], m["kind"], page, int(m["start"]), int(m["stop"]), str(m["text"]), float(m["at"]))
        except (KeyError, TypeError, ValueError):
            continue
        if row[1] in KINDS and 0 <= row[3] < row[4] and (page is None or page in pages):
            good.append(row)
    with con:
        con.executemany("DELETE FROM marks WHERE id=?", [(m["id"],) for m in marks(con, ch)])
        con.executemany("INSERT OR REPLACE INTO marks(id, kind, page, start, stop, text, at, chapter_id, source_id) VALUES (?,?,?,?,?,?,?,?,?)",
                        [(*r, ch["id"] if r[2] is None else None, None if r[2] is None else ch["source_id"]) for r in good])


def _nearest(t: str, q: str, lo: int, hi: int, want: float) -> int:
    best, i = -1, t.find(q, lo, hi)
    while i >= 0:
        if best < 0 or abs(i - want) < abs(best - want):
            best = i
        i = t.find(q, i + 1, hi)
    return best


@lru_cache(maxsize=512)
def _window(t: str, page: str) -> tuple[int, int, int] | None:
    """Dove sta la pagina dentro il capitolo: (inizio, fine, spostamento). Di una pagina in comune prende solo la parte del capitolo."""
    pos = []
    for i in range(0, max(1, len(page) - GRAM + 1), 20):
        q = page[i:i + GRAM]
        k = t.find(q)
        if k >= 0 and t.find(q, k + 1) < 0:
            pos.append((k, k - i))
    if not pos:
        return None
    shift = sorted(d for _, d in pos)[len(pos) // 2]
    near = [k for k, d in pos if abs(d - shift) < 0.35 * len(page) + 50]
    return max(0, min(near) - 60), min(len(t), max(near) + GRAM + 60), shift


def _find(t: str, q: str, lo: int, hi: int, want: float) -> list[tuple[int, int]]:
    """Tratti di t che corrispondono a q; se q non c'è tutto intero (tabelle, a capo diversi) lo cerca a pezzi."""
    i = _nearest(t, q, lo, hi, want)
    if i >= 0:
        return [(i, i + len(q))]
    out = []
    for k in range(0, len(q) - GRAM + 1, STEP // 2):
        i = _nearest(t, q[k:k + GRAM], lo, hi, want + k)
        if i >= 0:
            if out and 0 <= i - out[-1][1] < 40:
                out[-1] = (out[-1][0], i + GRAM)
            elif not out or i > out[-1][1] or i + GRAM < out[-1][0]:
                out.append((i, i + GRAM))
            else:
                out[-1] = (min(out[-1][0], i), max(out[-1][1], i + GRAM))
    return [r for r in out if r[1] - r[0] > GRAM or len(q) < 2 * GRAM]       # un pezzetto isolato è una frase che si ripete altrove


def resolve(con, ch: dict) -> tuple[list[dict], list[dict]]:
    """Segni ritrovati nel testo del capitolo ([{"start", "end", "kind", "id"}], in ordine di creazione) e segni non ritrovati."""
    ms = marks(con, ch)
    if not ms:
        return [], []
    t, where = norm(ch["text"])
    src = source(con, ch)
    texts = page_texts(src["sha"]) if src else []
    own = pages_of(ch)
    shared = {p for c in db.rows(con.execute("SELECT pdf_pages FROM chapters WHERE source_id=? AND id<>?", (ch.get("source_id"), ch["id"])))
              for p in pages_of(c)}
    found, lost = [], []
    for m in ms:
        q = norm(m["text"])[0]
        if not q:
            continue
        if m["page"] is None:
            hits = _find(t, q, 0, len(t), len(norm(ch["text"][:m["start"]])[0]))
        else:
            page = texts[m["page"] - 1] if m["page"] <= len(texts) else ""
            if win := _window(t, page):
                k = _nearest(page, q[:GRAM], 0, len(page), page.find(q))
                hits = _find(t, q, win[0], win[1], win[2] + max(k, 0))
            else:                              # pagina letta in altro modo (scansione): si cerca ovunque
                hits = _find(t, q, 0, len(t), len(t) * own.index(m["page"]) / len(own))
        found += [{"start": where[a], "end": where[b - 1] + 1, "kind": m["kind"], "id": m["id"]} for a, b in hits]
        if not hits and (m["page"] is None or m["page"] not in shared):
            lost.append(m)                     # in una pagina in comune il segno può essere dell'altro capitolo
    return found, lost


def runs(con, ch: dict) -> tuple[list[tuple[int, int, str]], list[dict]]:
    """Tratti (inizio, fine, tipo) senza sovrapposizioni, dove vale l'ultimo segno fatto; e i segni non ritrovati."""
    found, lost = resolve(con, ch)
    paint = bytearray(len(ch["text"]))
    for s in found:
        paint[s["start"]:s["end"]] = bytes([1 + KINDS.index(s["kind"])]) * (s["end"] - s["start"])
    out: list[tuple[int, int, str]] = []
    for g in re.finditer(rb"\x01+|\x02+", paint):
        kind = KINDS[g.group()[0] - 1]
        if out and out[-1][2] == kind and not any(c.isalnum() for c in ch["text"][out[-1][1]:g.start()]):
            out[-1] = (out[-1][0], g.end(), kind)      # tra i due solo spazi o punteggiatura
        else:
            out.append((g.start(), g.end(), kind))
    return out, lost


def summary(con, ch: dict) -> dict:
    """{"importante": [testi], "non_chiesto": [testi], "quota": parte del capitolo segnata come non chiesta, "persi": [...]}"""
    rs, lost = runs(con, ch)
    clean = lambda a, b: " ".join(ch["text"][a:b].split())
    skipped = sum(_words(ch["text"][a:b]) for a, b, k in rs if k == "non_chiesto")
    return {"importante": [clean(a, b) for a, b, k in rs if k == "importante"], "non_chiesto": [clean(a, b) for a, b, k in rs if k == "non_chiesto"],
            "quota": skipped / max(_words(ch["text"]), 1), "persi": lost}


def _words(text: str) -> int:
    return len(text.split())


# ------------------------------------------------------------------ per DeepSeek
SKIP_RULES = """

PARTI CHE ALL'ESAME NON CHIEDONO. Lo studente sa che alcune parti della sbobina non vengono chieste e le salta APPOSTA: non le ha
dimenticate. Nel testo sono racchiuse tra [[NON CHIESTO]] e [[/NON CHIESTO]].
- Valuta come se quelle parti non fossero nella sbobina: completezza, scaletta e tutti i punteggi si misurano solo sul resto.
- Se una sezione della scaletta attesa (es. l'epidemiologia) sta tutta in quelle parti, toglila dalla scaletta: non notare che manca, neanche
  nelle motivazioni dei punteggi, e non scrivere che era "non richiesta".
- Non citarle mai tra concetti mancanti, "mancava", errori, consigli o cose da ripassare, e non dire che lo studente le ha saltate.
- Non fare domande su quelle parti.
- Se lo studente ne parla lo stesso, non premiarlo e non penalizzarlo, nemmeno se sbaglia un dettaglio.
- Un concetto che si trova anche fuori da quelle parti resta richiesto."""
LOST_RULES = "\nNon chiede neanche questi passaggi, che nel testo non sono racchiusi tra i segni:\n"
KEY_RULES = """

PARTI IMPORTANTI. Lo studente ha segnato come importanti le parti tra [[IMPORTANTE]] e [[/IMPORTANTE]]. Se ne ha omessa una, mettila tra le prime
cose mancanti. Per il resto valuta come al solito: i segni non cambiano i punteggi."""
STUDY_SKIP = """

La sbobina è ridotta: al posto di […] c'erano parti che all'esame non chiedono e che lo studente salta apposta. Non chiederle, non nominarle
e non segnalare che mancano, neanche se compaiono altrove in questo messaggio."""
STUDY_KEY = "\nLe parti tra [[IMPORTANTE]] e [[/IMPORTANTE]] sono segnate come importanti dallo studente: dai loro la precedenza. Non scrivere questi segni nella risposta."


def _wrap(text: str, rs: list[tuple[int, int, str]], show) -> str:
    out, at = [], 0
    for a, b, kind in rs:
        out += [text[at:a], show(kind, text[a:b])]
        at = b
    return "".join(out + [text[at:]])


def _lost_text(lost: list[dict]) -> str:
    skipped = [" ".join(m["text"].split()) for m in lost if m["kind"] == "non_chiesto"]
    return LOST_RULES + "\n".join(f"- «{t[:1500]}»" for t in skipped) if skipped else ""


def exam_text(con, ch: dict) -> tuple[str, str]:
    """(testo con i segni, regole da aggiungere al prompt) per valutare una ripetizione o una risposta."""
    rs, lost = runs(con, ch)
    kinds, names = {k for _, _, k in rs}, {"importante": "IMPORTANTE", "non_chiesto": "NON CHIESTO"}
    more = _lost_text(lost)
    note = (SKIP_RULES + more if "non_chiesto" in kinds or more else "") + (KEY_RULES if "importante" in kinds else "")
    return _wrap(ch["text"], rs, lambda k, t: f"[[{names[k]}]]{t}[[/{names[k]}]]"), note


def study_text(con, ch: dict) -> tuple[str, str]:
    """(testo senza le parti non chieste, regole) per scrivere domande e schede: ciò che DeepSeek non riceve non può chiederlo."""
    rs, lost = runs(con, ch)
    kinds, more = {k for _, _, k in rs}, _lost_text(lost)
    note = (STUDY_SKIP + more if "non_chiesto" in kinds or more else "") + (STUDY_KEY if "importante" in kinds else "")
    return _wrap(ch["text"], rs, lambda k, t: "[…]" if k == "non_chiesto" else f"[[IMPORTANTE]]{t}[[/IMPORTANTE]]"), note


def nothing_left(con, ch: dict) -> bool:
    """Il capitolo è segnato (quasi) tutto come non chiesto: nella simulazione non deve uscire."""
    return summary(con, ch)["quota"] >= 0.95


# ------------------------------------------------------------------ finestra di lettura
def view(con, ch: dict, ack: str, text_mode: bool, key: str, check: dict | None = None):
    """Il lettore. Ritorna {"cid", "seq", "marks"} quando i segni cambiano. ack: l'ultimo seq già salvato.
    check: la sezione del checkpoint, {"n", "di", "fine", "titolo", "fase": «leggi», «rivedi» o «finito», "punti": [{"id", "start", "end"}], "vai": {"id", "volta"}};
    dopo «fine» il testo è coperto, e la risposta può avere anche "fai" («ripeti», «avanti», o «mancato» con "testi")."""
    if check:
        text, end = ch["text"], check["fine"]
        check = dict(check, ultima=not text[end:].strip(), prima=norm(text[max(0, end - 400):end])[0][-60:], dopo=norm(text[end:end + 400])[0][:60],
                     punti=[dict(p, text=text[p["start"]:p["end"]]) for p in check["punti"]])
    src = None if text_mode else source(con, ch)
    found, _ = resolve(con, ch)
    return _view(cid=ch["id"], titolo=ch["title"], file=f"../{__name__}.sbobine/{src['sha']}.pdf" if src else None, pagine=pages_of(ch) if src else [],
                 testo=None if src else ch["text"], lunghezza=len(ch["text"]), segni=marks(con, ch), nel_testo=found, ack=ack, checkpoint=check, key=key, default=None)
