"""Estrazione del testo della sbobina da file .txt/.md, .pdf, .docx e, con il componente facoltativo, .pptx."""
from __future__ import annotations

import io
import re

from . import lettore


def fix_pdf_spacing(t: str) -> str:
    """Alcuni PDF (es. esportati da Google Docs/Word con certe impostazioni) escono con ogni parola su una riga:
    «parola\\n \\nparola», e il paragrafo come «\\n \\n \\n». Così i titoli e i paragrafi spariscono e il testo
    costa il doppio a DeepSeek. Lo riportiamo a testo normale: parole separate da spazi, paragrafi da una riga vuota."""
    words = len(t.split())
    if not words or t.count("\n \n") < 0.3 * words:
        return t                                     # PDF normale: non toccare
    def sub(m):
        n = m.group(0).count("\n")
        return "\n\n" if n >= 3 else (" " if n == 2 else "")
    t = re.sub(r"\n(?:[ \t\u00a0\u2028]*\n)*", sub, t)
    t = re.sub(r"[ \t\u00a0]{2,}", " ", t)
    return re.sub(r" +([.,;:)])", r"\1", t)


TYPES = ["pdf", "docx", "txt", "md"]


def file_types() -> list[str]:
    return TYPES + (["pptx"] if lettore.ready() else [])


def _is_scan(page, text: str) -> bool:
    """Pagina senza (quasi) testo ma con un'immagine: è una scansione o una foto."""
    if len(text.split()) >= 15:
        return False
    try:
        return "/XObject" in page["/Resources"]
    except (KeyError, TypeError):
        return False


def has_scans(name: str, data: bytes, sample: int = 12) -> bool:
    """Controllo veloce su poche pagine sparse nel file."""
    if not name.lower().endswith(".pdf"):
        return False
    from pypdf import PdfReader
    pages = PdfReader(io.BytesIO(data)).pages
    return any(_is_scan(p, p.extract_text() or "") for p in (pages[i] for i in range(0, len(pages), max(1, len(pages) // sample))))


def _choose(base: str, read: dict, scan: bool) -> str:
    """Il testo del PDF resta com'è, tranne nelle scansioni e nelle pagine con tabelle, e solo se la lettura non perde niente."""
    size = lambda t: sum(ch.isalnum() for ch in t)
    if scan:
        return read["testo"] if size(read["testo"]) > size(base) else base
    return read["testo"] if read["tabelle"] and size(read["testo"]) >= 0.85 * size(base) else base


def _pdf_pages(name: str, data: bytes, max_pages: int | None = None, progress=None, notes: list[str] | None = None) -> list[str]:
    from pypdf import PdfReader, PdfWriter
    notes = [] if notes is None else notes
    raw = list(PdfReader(io.BytesIO(data)).pages)[:max_pages]
    pages = [fix_pdf_spacing(p.extract_text() or "") for p in raw]
    scans = [i for i, (p, t) in enumerate(zip(raw, pages), 1) if _is_scan(p, t)]
    if not lettore.ready():
        if scans:
            notes.append(f"«{name}»: pagine scansionate non lette: {len(scans)} su {len(pages)}.")
        return pages
    if max_pages:                           # sommario: contano solo le scansioni, le tabelle lo rovinerebbero
        if not scans:
            return pages
        w, buf = PdfWriter(), io.BytesIO()
        for p in raw:
            w.add_page(p)
        w.write(buf)
        data = buf.getvalue()
    try:
        read = lettore.read(name, data, scans, progress or (lambda i, n: None))
        if len(read) != len(pages):
            raise lettore.ReaderError("numero di pagine diverso")
    except (lettore.ReaderError, OSError, ValueError, KeyError) as e:
        notes.append(f"«{name}»: scansioni e tabelle non lette ({e}). Ho usato solo il testo del PDF.")
        return pages
    out = [t if max_pages and i not in scans else _choose(t, r, i in scans) for i, (t, r) in enumerate(zip(pages, read), 1)]
    got = sum(out[i - 1] != pages[i - 1] for i in scans)
    tables = sum(r["tabelle"] for i, r in enumerate(read) if out[i] != pages[i])
    if got or tables:
        notes.append(f"«{name}»: pagine scansionate lette: {got}, tabelle ricostruite: {tables}.")
    if len(scans) > got:
        notes.append(f"«{name}»: pagine di sole immagini in cui non ho trovato testo: {len(scans) - got}.")
    return out


def _docx_text(data: bytes) -> str:
    """Paragrafi e tabelle nell'ordine del documento."""
    from docx import Document
    from docx.table import Table
    out = []
    for block in Document(io.BytesIO(data)).iter_inner_content():
        if not isinstance(block, Table):
            out.append(block.text)
            continue
        rows = []
        for row in block.rows:
            cells = {id(c._tc): " ".join(c.text.split()).replace("|", "/") for c in row.cells}    # le celle unite compaiono una volta
            rows.append(list(cells.values()))
        width = max(map(len, rows), default=0)
        if width < 2:                       # riquadro: è testo normale
            out += [c for r in rows for c in r]
        else:
            lines = ["|" + "|".join(r + [""] * (width - len(r))) + "|" for r in rows]
            out += ["", lines[0], "|" + "-|" * width, *lines[1:], ""]
    return "\n".join(out)


def extract(name: str, data: bytes, max_pages: int | None = None) -> str:
    low = name.lower()
    if low.endswith(".pdf"):
        text = "\n\n".join(_pdf_pages(name, data, max_pages))
    elif low.endswith(".pptx"):
        text = "\n\n".join(_pptx_pages(name, data))
    elif low.endswith(".docx"):
        text = _docx_text(data)
    else:
        text = data.decode("utf-8", errors="replace")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _pptx_pages(name: str, data: bytes) -> list[str]:
    if not lettore.ready():
        raise ValueError("per i PowerPoint serve il componente per scansioni e tabelle")
    return [p["testo"] for p in lettore.read(name, data, [])]


WORDS_PER_PAGE_EST = 400   # per .docx/.txt, che non hanno pagine: stima


def extract_with_pages(name: str, data: bytes, progress=None, notes: list[str] | None = None) -> tuple[str, list[int], bool]:
    """Testo + parole di ogni pagina. Per i PDF le pagine sono quelle vere, per i PowerPoint le diapositive; per gli altri
    formati sono stimate (~400 parole a pagina). Ritorna (testo, parole_per_pagina, stimate).
    progress(pagina, totale) segue la lettura di scansioni e tabelle; in `notes` finiscono gli avvisi per chi studia."""
    low = name.lower()
    if low.endswith((".pdf", ".pptx")):
        pages = _pdf_pages(name, data, None, progress, notes) if low.endswith(".pdf") else _pptx_pages(name, data)
        text = re.sub(r"\n{3,}", "\n\n", "\n\n".join(pages)).strip()
        return text, [len(p.split()) for p in pages], False
    text = extract(name, data)
    n = len(text.split())
    full, rest = divmod(n, WORDS_PER_PAGE_EST)
    return text, [WORDS_PER_PAGE_EST] * full + ([rest] if rest else []), True


def split_chapters(text: str) -> list[tuple[str, str]]:
    """Divide una sbobina in capitoli usando i titoli markdown (#, ##) o righe 'Capitolo N'.
    Se non trova titoli restituisce un unico blocco."""
    pattern = re.compile(r"^(#{1,2}\s+.+|(?:capitolo|cap\.|lezione)\s+\d+.*)$", re.I | re.M)
    marks = list(pattern.finditer(text))
    if not marks:
        return [("", text)]
    out = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        body = text[m.end():end].strip()
        if body:
            out.append((m.group(0).lstrip("#").strip(), body))
    return out
