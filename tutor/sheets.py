"""Scheda dell'ultimo giorno: una pagina per capitolo con i punti chiave (scritti da DeepSeek dalla sbobina), i propri
errori ricorrenti e le domande più chieste (presi dal database al momento, quindi sempre aggiornati)."""
from __future__ import annotations

import hashlib
import io
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from . import asked, db, deepseek, mistakes, reader, usage

MAX_ERRORS, MAX_ASKED = 6, 5
OUT_TOKENS = 2500       # stima dei token di risposta di una scheda

SYSTEM = """Scrivi la scheda dell'ultimo giorno prima di un esame orale di medicina: una sola pagina per rivedere un capitolo
già studiato in 2 minuti. Usa solo la sbobina, senza aggiungere fatti che non contiene. Frasi telegrafiche, termini precisi.
Massimo 280 parole in tutto. Metti in **grassetto** le parole da dire assolutamente.
- "in_una_frase": che cos'è, come la prima frase da dire al commissario.
- "scaletta": 3-7 parole chiave nell'ordine in cui esporre l'argomento.
- "punti_chiave": 5-9 punti con ciò che non può mancare.
- "da_memorizzare": 0-5 criteri, numeri, soglie o farmaci di prima scelta esatti.
- "non_confondere": 0-3 coppie o tranelli tipici, con la differenza.
Se ricevi errori dello studente, assicurati che i punti chiave contengano la versione corretta.
Rispondi solo in json: {"in_una_frase": "...", "scaletta": ["..."], "punti_chiave": ["..."], "da_memorizzare": ["..."],
"non_confondere": ["..."]}"""


def signature(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def generate(ch: dict, errors: list[dict], questions: list[dict], cli=None, notes: str = "") -> dict:
    def check(d: dict) -> dict:
        for k in ("scaletta", "punti_chiave", "da_memorizzare", "non_confondere"):
            d[k] = [str(x).strip() for x in d.get(k) or [] if str(x).strip()] if isinstance(d.get(k), list) else []
        d["in_una_frase"] = str(d.get("in_una_frase") or "").strip()
        if len(d["punti_chiave"]) < 3 or not d["in_una_frase"]:
            raise ValueError("servono in_una_frase e almeno 3 punti_chiave")
        return d
    user = f"## Capitolo: {ch['title']}\n<<<SBOBINA\n{ch['text']}\nSBOBINA>>>\n\n"
    if errors:
        user += "## Errori dello studente\n" + "\n".join(f"- {e['question']} → {e['answer']}" for e in errors[:MAX_ERRORS]) + "\n\n"
    if questions:
        user += "## Domande davvero fatte all'esame\n" + "\n".join(f"- {q['question']}" for q in questions[:MAX_ASKED]) + "\n\n"
    return deepseek.json_call(SYSTEM + notes, user + "Rispondi in json.", check, cli=cli, max_tokens=8000, effort="low",
                              purpose="scheda finale", detail=ch["title"])


def stored(con, exam_id: int) -> dict[int, dict]:
    """Capitolo → scheda salvata; "vecchia" se il testo del capitolo o le parti segnate sono cambiati dopo."""
    out, by = {}, {c["id"]: c for c in db.chapters(con, exam_id)}
    for r in db.rows(con.execute("SELECT s.* FROM sheets s JOIN chapters c ON c.id = s.chapter_id WHERE c.exam_id=?", (exam_id,))):
        out[r["chapter_id"]] = dict(json.loads(r["sheet_json"]), creata=r["created_at"],
                                    vecchia=r["sig"] != signature("".join(reader.study_text(con, by[r["chapter_id"]]))))
    return out


def build(con, chapters: list[dict], cli=None, progress=lambda done, tot: None) -> list[Exception]:
    """Scrive le schede dei capitoli dati, 4 alla volta; ognuna è salvata appena pronta. Ritorna gli errori."""
    errors, done = [], 0
    texts = {c["id"]: reader.study_text(con, c) for c in chapters}
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {pool.submit(generate, dict(c, text=texts[c["id"]][0]), mistakes.of_chapter(con, c["id"]), asked.listing(con, c["exam_id"], c["id"]), cli,
                            texts[c["id"]][1]): c
                for c in chapters}
        for job in as_completed(jobs):
            c = jobs[job]
            try:
                con.execute("INSERT OR REPLACE INTO sheets(chapter_id, sheet_json, sig, created_at) VALUES (?,?,?,?)",
                            (c["id"], json.dumps(job.result(), ensure_ascii=False), signature("".join(texts[c["id"]])), db.now()))
                con.commit()
            except Exception as e:
                errors.append(e)
            done += 1
            progress(done, len(chapters))
    return errors


def estimate(chapters: list[dict]) -> float | None:
    """Costo stimato in dollari, al prezzo di quest'ora."""
    tokens = sum(len(c["text"]) / 3.3 + 600 for c in chapters)
    return usage.cost(deepseek.current_model(), 0, tokens, OUT_TOKENS * len(chapters), usage.is_peak(datetime.now(timezone.utc)))


# ------------------------------------------------------------------ impaginazione
def to_docx(exam_name: str, pages: list[tuple[dict, dict, list[dict], list[dict]]]) -> bytes:
    """File Word da stampare: un foglio A4 per capitolo. pages: (capitolo, scheda, errori, domande)."""
    from docx import Document
    from docx.shared import Mm, Pt, RGBColor
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin = sec.right_margin = Mm(16)
    sec.top_margin = sec.bottom_margin = Mm(13)
    sec.header.paragraphs[0].text = f"{exam_name} · scheda dell'ultimo giorno"
    dark, red = RGBColor(0x1C, 0x1C, 0x1C), RGBColor(0x8F, 0x1D, 0x2C)
    for name, size, before, after, color in (("Normal", 10.5, 0, 3, dark), ("List Bullet", 10.5, 0, 1, dark),
                                             ("Heading 1", 17, 0, 4, dark), ("Heading 2", 11.5, 7, 2, red)):
        st = doc.styles[name]
        st.font.size, st.font.color.rgb = Pt(size), color
        st.paragraph_format.space_before, st.paragraph_format.space_after = Pt(before), Pt(after)

    def rich(par, text: str):
        """Le parti tra ** diventano grassetto."""
        parts = text.split("**")
        for i, part in enumerate(parts):
            if part:
                par.add_run(part).bold = bool(i % 2 and i < len(parts) - 1)

    def block(title: str, items: list[str]):
        if items:
            doc.add_heading(title, 2)
            for x in items:
                rich(doc.add_paragraph(style="List Bullet"), x)
    for k, (ch, s, errs, qs) in enumerate(pages):
        doc.add_heading(ch["title"], 1).paragraph_format.page_break_before = k > 0
        rich(doc.add_paragraph(), s["in_una_frase"])
        if s["scaletta"]:
            doc.add_paragraph().add_run(" → ".join(s["scaletta"])).italic = True
        block("Punti chiave", s["punti_chiave"])
        block("Da sapere a memoria", s["da_memorizzare"])
        block("Non confondere", s["non_confondere"])
        block("I tuoi errori", [f"{e['question']} **{e['answer']}**" + (f" (sbagliato {e['wrong']} volte)" if e["wrong"] > 1 else "")
                                for e in errs[:MAX_ERRORS]])
        block("Chiesto all'esame", [q["question"] + (f" (×{q['times']})" if q["times"] > 1 else "") for q in qs[:MAX_ASKED]])
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()
