"""Estrazione del testo della sbobina da file .txt/.md, .pdf, .docx."""
from __future__ import annotations

import io
import re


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


def extract(name: str, data: bytes, max_pages: int | None = None) -> str:
    low = name.lower()
    if low.endswith(".pdf"):
        from pypdf import PdfReader
        pages = PdfReader(io.BytesIO(data)).pages
        text = "\n\n".join(fix_pdf_spacing(p.extract_text() or "") for p in list(pages)[:max_pages])
    elif low.endswith(".docx"):
        from docx import Document
        text = "\n".join(p.text for p in Document(io.BytesIO(data)).paragraphs)
    else:
        text = data.decode("utf-8", errors="replace")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


WORDS_PER_PAGE_EST = 400   # per .docx/.txt, che non hanno pagine: stima


def extract_with_pages(name: str, data: bytes) -> tuple[str, list[int], bool]:
    """Testo + parole di ogni pagina. Per i PDF le pagine sono quelle vere; per gli altri formati sono stimate
    (~400 parole a pagina). Ritorna (testo, parole_per_pagina, stimate)."""
    if name.lower().endswith(".pdf"):
        from pypdf import PdfReader
        pages = [fix_pdf_spacing(p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages]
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
