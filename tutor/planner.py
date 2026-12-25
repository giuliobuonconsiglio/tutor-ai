"""Divisione delle sbobine in argomenti e piano di studio verso la data d'esame.

1. split: prima prova con i titoli presenti nel testo; se mancano o i blocchi sono troppo lunghi
   per una ripetizione orale, chiede a DeepSeek dove iniziano gli argomenti (solo i confini:
   il testo originale non viene riscritto).
2. plan: DeepSeek decide ordine, priorità e giorno in cui studiare per la prima volta ogni argomento,
   lasciando il tempo per i ripassi spaziati e un ripasso finale. Senza API c'è un piano di riserva.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import date, timedelta

from . import agenda, config, deepseek, text_extract

WORDS_PER_MIN_READ = 60   # lettura di studio di una sbobina: lenta, con comprensione
WORDS_PER_MIN_SPEAK = 120
MAX_TOPIC_WORDS = 3500    # oltre ~25-30 minuti di esposizione conviene dividere
CHUNK_CHARS = 60000


def words(text: str) -> int:
    return len(text.split())


def est_minutes(text: str) -> int:
    """Minuti per studiare la prima volta: lettura + ripetizione orale + valutazione."""
    w = words(text)
    return max(10, round(w / WORDS_PER_MIN_READ + w / WORDS_PER_MIN_SPEAK + 3))


def review_minutes(text: str) -> int:
    return max(5, round(words(text) / WORDS_PER_MIN_SPEAK * 1.3 + 2))


WORDS_PER_PAGE = 480


def page_count(c: dict) -> float:
    """Pagine di un argomento salvato; se non sono note (capitoli aggiunti a mano) le stima dalle parole."""
    return float(c.get("pages") or words(c["text"]) / WORDS_PER_PAGE)


def fmt_num(x: float) -> str:
    """Un decimale solo sotto 10 e solo se serve: 0,5 · 7 · 23."""
    x = round(x, 1) if x < 10 else round(x)
    return f"{x:g}".replace(".", ",")


def fmt_page_load(new: float, rev: float) -> str:
    """«23 pagine (15 nuove, 8 di ripasso)»."""
    tot = fmt_num(new + rev)
    return f"{tot} {'pagina' if tot == '1' else 'pagine'} ({fmt_num(new)} nuove, {fmt_num(rev)} di ripasso)"


# ------------------------------------------------------------------ divisione in argomenti
SPLIT_SYSTEM = """Dividi una sbobina universitaria di medicina in argomenti adatti a una ripetizione orale
(ognuno tra circa 600 e 3000 parole, cioè 5-25 minuti di esposizione), rispettando i confini naturali
(un argomento d'esame, una malattia, una struttura anatomica, un processo).
Non riscrivere il testo. Per ogni argomento restituisci un titolo breve e le PRIME 8-12 PAROLE ESATTE
con cui inizia nel testo, copiate carattere per carattere.
Rispondi in json: {"argomenti": [{"titolo": "...", "inizio": "prime parole esatte"}]}"""


def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def _locate(text: str, starts: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Trova nel testo le frasi d'inizio restituite dal modello e taglia lì."""
    flat = re.sub(r"\s+", " ", text)
    low = flat.lower()
    cuts, pos = [], 0
    for title, start in starts:
        probe = _norm_ws(start)
        idx = -1
        for n in (len(probe), 60, 40, 25):  # se l'inizio esatto non c'è, prova prefissi più corti
            idx = low.find(probe[:n], pos)
            if idx >= 0:
                break
        if idx >= 0:
            cuts.append((idx, title))
            pos = idx + 1
    if not cuts:
        return [("", text)]
    if cuts[0][0] > 200:
        cuts.insert(0, (0, "Introduzione"))
    else:
        cuts[0] = (0, cuts[0][1])
    out = []
    for i, (idx, title) in enumerate(cuts):
        end = cuts[i + 1][0] if i + 1 < len(cuts) else len(flat)
        body = flat[idx:end].strip()
        if body:
            out.append((title, body))
    return out


def _check_split(d: dict) -> dict:
    if not isinstance(d.get("argomenti"), list):
        raise ValueError("manca la lista 'argomenti'")
    return d


def ai_split(text: str, cli=None) -> list[tuple[str, str]]:
    chunks = [text[i:i + CHUNK_CHARS] for i in range(0, len(text), CHUNK_CHARS)]
    starts = []
    for ch in chunks:
        res = deepseek.json_call(SPLIT_SYSTEM, f"Testo:\n<<<\n{ch}\n>>>\nRispondi in json.",
                                 validate=_check_split,
                                 cli=cli, max_tokens=12000, purpose="divisione in argomenti")
        starts += [(a.get("titolo", ""), a.get("inizio", "")) for a in res["argomenti"] if a.get("inizio")]
    return _locate(text, starts)


def split(text: str, use_ai: bool = True, cli=None) -> list[tuple[str, str]]:
    parts = text_extract.split_chapters(text)
    if not use_ai:
        return parts
    out = []
    if len(parts) == 1:
        return ai_split(text, cli) if words(text) > MAX_TOPIC_WORDS else parts
    for title, body in parts:
        if words(body) > MAX_TOPIC_WORDS:
            sub = ai_split(body, cli)
            out += [(f"{title} – {t}" if t and t != title else title, b) for t, b in sub]
        else:
            out.append((title, body))
    return out


# ------------------------------------------------------------------ indice dei capitoli (DeepSeek)
INDEX_SYSTEM = """Sei un docente di Medicina e Chirurgia. Ricevi un blocco di una sbobina (il testo completo è
diviso in blocchi consecutivi). Individua i SEGMENTI del blocco, cioè le sue sezioni naturali, seguendo i titoli
e i cambi di argomento del testo (es. "Disturbi depressivi", "Disturbo depressivo maggiore", "Trattamento").
- indica per ogni segmento la sezione o disciplina (es. Psichiatria, Neuropsichiatria infantile, Psicologia),
  riconoscendola dal contenuto anche se il file ne contiene più di una;
- ATTENZIONE: nelle sbobine i titoli dei capitoli e dei paragrafi hanno spesso la stessa formattazione, quindi
  un titolo non dice se inizia una nuova malattia o solo un paragrafo della stessa;
- dai a ogni segmento un titolo nella forma "Malattia o gruppo – aspetto" che dica DI QUALE ARGOMENTO D'ESAME fa
  parte (es. "Depressione – terapia", "Disturbi d'ansia – disturbo di panico", "Disabilità intellettiva –
  sindrome di Down"): scrivi prima, SEMPRE con le stesse parole, il nome del capitolo d'esame a cui appartiene,
  così poi i segmenti dello stesso argomento si riuniscono;
- segui l'ordine del testo e copri tutto il blocco, senza saltare parti;
- NON riscrivere il testo: per ogni segmento copia le PRIME 8-12 PAROLE ESATTE con cui inizia,
  carattere per carattere, così l'app può tagliare il testo originale lì.
Se il blocco comincia continuando il segmento indicato come "segmento in corso", non creare un nuovo
segmento per quella parte iniziale: il primo che indichi deve iniziare dopo.
Rispondi in json: {"capitoli": [{"sezione": "...", "titolo": "...", "inizio": "prime parole esatte"}]}"""

GROUP_SYSTEM = """Sei un docente universitario di Medicina e Chirurgia e prepari lo studente all'esame ORALE.
Devi scrivere il SOMMARIO di una sbobina, come quello di un buon libro di riassunti: l'elenco dei CAPITOLI D'ESAME.

COSA È UN CAPITOLO D'ESAME
Un capitolo è UNA domanda d'esame ("Mi parli della depressione", "Mi parli dell'autismo", "Mi parli delle
epilessie"): una malattia o un gruppo di disturbi trattato per intero, con TUTTI i suoi aspetti (definizione,
epidemiologia, eziopatogenesi, neurobiologia, clinica, sottotipi, criteri diagnostici, diagnosi differenziale,
decorso, prognosi, complicanze, terapia).

L'ERRORE DA NON FARE
Nelle sbobine i titoli dei capitoli e i titoli dei paragrafi hanno la STESSA formattazione, quindi quasi tutti i
blocchi che ricevi sono PARAGRAFI di un capitolo, non capitoli. Se fai un capitolo per blocco sbagli.
Esempio di indice SBAGLIATO (un paragrafo = un capitolo):
  Depressione: epidemiologia ed eziopatogenesi | Depressione: clinica e diagnosi | Disturbo depressivo maggiore
  | Disturbo depressivo persistente | Terapia farmacologica della depressione | Disturbo bipolare – clinica |
  Disturbo bipolare – terapia | Disturbi d'ansia – aspetti generali | Disturbo di panico | Fobia sociale |
  Schizofrenia – clinica | Schizofrenia – terapia | ADHD – clinica | ADHD – trattamento | Sindrome di Down |
  Sindrome dell'X fragile | Sindrome di Tourette | Stato di male epilettico | Convulsioni febbrili
Lo stesso materiale scritto GIUSTO:
  Depressione (tutti i primi 5 blocchi) | Disturbi bipolari | Disturbi d'ansia (con panico e fobia sociale) |
  Psicosi (con la schizofrenia) | ADHD | Disabilità intellettiva (con Down e X fragile) |
  Disturbi da tic (con la Tourette) | Epilessie (con stato di male e convulsioni febbrili)

REGOLE
1. Un aspetto (epidemiologia, clinica, diagnosi, terapia, farmaci, prognosi, decorso, criteri DSM, sottotipi,
   neurobiologia, comorbidità...) NON è mai un capitolo: sta nel capitolo della malattia di cui parla.
2. Le forme, i sottotipi, le sindromi specifiche e i disturbi "correlati" stanno nel capitolo del loro gruppo
   (es. distimia → Depressione; panico, agorafobia, fobie → Disturbi d'ansia; anoressia, bulimia, BED →
   Disturbi dell'alimentazione; schizofrenia e spettro → Psicosi; Alzheimer, Lewy, frontotemporale, vascolare →
   Malattie neurocognitive; Rett, Asperger → Disturbi dello spettro autistico; Tourette → Disturbi da tic;
   stato di male, convulsioni febbrili → Epilessie; terapia dei disturbi alimentari → Disturbi dell'alimentazione).
3. Fanno capitolo a sé solo gli argomenti che un professore chiede come domanda separata (es. Depressione e
   Disturbi bipolari, Personalità e Disturbi di personalità, Malformazioni cerebrali e Paralisi cerebrale
   infantile, Disturbi del neurosviluppo e Disabilità intellettiva).
4. I capitoli sono LUNGHI: di solito 2.000-10.000 parole. Un capitolo di poche centinaia di parole è quasi sempre
   un paragrafo da unire al capitolo vicino.
5. Ogni capitolo è un intervallo di blocchi CONSECUTIVI dello stesso file: indica solo il numero del blocco con
   cui INIZIA; finisce dove inizia il capitolo successivo. Il primo capitolo di ogni file inizia con il primo
   blocco di quel file.
6. Titolo breve, come nel sommario di un libro ("Depressione", "Disturbi d'ansia"), senza aspetti.
7. Segna "escludi": true per ciò che non è materia da ripetere (copertine, indici, elenchi di domande d'esame).
Ti dico quanti capitoli circa aspettarti: rispettalo, salvo motivi evidenti.
Per ogni blocco ricevi anche le sue prime parole («inizia: …»): spesso lì si vede il vero titolo del testo
(es. «DISTURBI CORRELATI A SOSTANZE …» apre un capitolo nuovo anche se il blocco precedente parlava di suicidio).
Prima di rispondere controlla ogni confine: il primo blocco di un capitolo deve parlare di quel capitolo e
l'ultimo blocco del capitolo precedente non deve già parlarne.
Rispondi in json: {"capitoli": [{"inizio": numero_del_primo_blocco, "primo_blocco": "titolo ESATTO di quel
blocco, copiato dall'elenco", "titolo": "...", "sezione": "...", "escludi": false}]}"""

GROUP_REF_RULES = """
INDICE DI RIFERIMENTO (corretto, scritto dallo studente o preso da un libro di riassunti):
{ref}
Usa queste voci come capitoli e i loro titoli: ogni capitolo che crei per questo materiale deve essere una di
queste voci (l'ordine nella sbobina può essere diverso). Le parti che non c'entrano con nessuna voce (es. un'altra
materia, un altro file) formano capitoli propri secondo le regole."""


INDEX_CHUNK_CHARS = 45000
MIN_CHAPTER_WORDS = 250
WORDS_PER_EXAM_CHAPTER = 4000     # un capitolo d'esame tipico (sommari di riassunti: ~3.500-4.000 parole)
MIN_EXAM_CHAPTER_WORDS = 500      # sotto questa soglia quasi sempre è un paragrafo, non un capitolo

_STOP = set("di del della dello dei degli delle e ed il lo la i gli le da dal dalla dai a al alla ai in nel nella "
            "nei con per tra fra un una uno d l dell dall nell all sul sulla sui o".split())
_ASPECTS = ("introd defini epidem eziolo eziopa patoge fisiop neurob clinic quadro sintom diagno differ terapi "
            "tratta progno decors compli classi criter sottot gestio farmac esordi insorg valuta comorb fattor "
            "rischi cenni genera aspett inquad neuroi sintes riepil manife forme parte modell")
_ASPECT_STEMS = set(_ASPECTS.split())
_GENERIC_HEADS = {"distur", "sindro", "malatt", "patolo"}



class IndexError_(RuntimeError):
    """DeepSeek non ha potuto costruire l'indice (il messaggio è già spiegato per l'utente)."""


def _chunks(text: str, size: int | None = None) -> list[str]:
    """Blocchi consecutivi tagliati a fine paragrafo o frase."""
    size = size or INDEX_CHUNK_CHARS
    out, i = [], 0
    while i < len(text):
        j = min(len(text), i + size)
        if j < len(text):
            cut = max(text.rfind("\n\n", i + size // 2, j), text.rfind(". ", i + size // 2, j))
            j = cut + 1 if cut > 0 else j
        out.append(text[i:j])
        i = j
    return out


def _check_index(d: dict) -> dict:
    caps = d.get("capitoli")
    if not isinstance(caps, list) or not caps:
        raise ValueError("manca la lista 'capitoli'")
    return d


TINY_SEGMENT_WORDS = 60   # un frammento così corto (titolo isolato, didascalia) va sempre con il precedente


def _merge_small(chs: list[dict], by_topic: bool = False) -> list[dict]:
    """Attacca i pezzi corti al precedente. Con by_topic (indice di DeepSeek) un pezzo corto si unisce solo se
    parla della stessa malattia o è un aspetto («Trattamento – IMAO»): un pezzo corto di una malattia NUOVA resta
    separato, così il titolo non si perde e il secondo passaggio lo mette nel capitolo giusto."""
    out, carry, carry_title = [], "", ""
    for k, c in enumerate(chs):
        if carry:
            c = dict(c, testo=carry + "\n" + c["testo"], titolo=carry_title)
            carry = ""
        n = words(c["testo"])
        nxt = chs[k + 1] if k + 1 < len(chs) else None
        if by_topic and n < MIN_CHAPTER_WORDS and nxt and same_family(c["titolo"], nxt["titolo"]) \
                and not (out and same_family(out[-1]["titolo"], c["titolo"])):
            carry, carry_title = c["testo"], c["titolo"]   # titolo/introduzione di una malattia nuova: va col pezzo dopo
            continue
        if out and n < MIN_CHAPTER_WORDS and (
                not by_topic or n < TINY_SEGMENT_WORDS or same_family(out[-1]["titolo"], c["titolo"])
                or is_aspect_title(c["titolo"])):
            out[-1]["testo"] += "\n" + c["testo"]
        else:
            out.append(c)
    if carry:
        if out:
            out[-1]["testo"] += "\n" + carry
        else:
            out.append(dict(chs[-1], testo=carry))
    if len(out) > 1 and words(out[0]["testo"]) < MIN_CHAPTER_WORDS and (
            not by_topic or same_family(out[0]["titolo"], out[1]["titolo"]) or is_aspect_title(out[0]["titolo"])
            or words(out[0]["testo"]) < TINY_SEGMENT_WORDS):      # introduzione minuscola
        out[1]["testo"] = out[0]["testo"] + "\n" + out[1]["testo"]
        out.pop(0)
    for c in out:
        c["parole"] = words(c["testo"])
    return out


def build_index(fname: str, text: str, cli=None, progress=None) -> list[dict]:
    """DeepSeek legge tutto il file a blocchi e restituisce i capitoli:
    [{file, sezione, titolo, testo, parole}]. Solleva IndexError_ con un messaggio chiaro se fallisce."""
    chunks = _chunks(text)
    starts, prev = [], ""

    def read(ch: str, label: str, prev: str, depth: int = 0, before: str = "") -> list[dict]:
        ctx = " ".join(before.split()[-120:])
        user = (f"File: {fname} · {label}.\n"
                + (f"Segmento in corso alla fine del blocco precedente: {prev}\n" if prev else "")
                + (f"Ultime righe del blocco precedente (SOLO CONTESTO, non dividerle e non copiarle come inizio): "
                   f"«…{ctx}»\n" if ctx else "")
                + f"Testo del blocco:\n<<<\n{ch}\n>>>\nRispondi in json.")
        try:
            key = hashlib.sha1((INDEX_SYSTEM + user + deepseek.current_model()).encode()).hexdigest()
            cache = config.DATA_DIR / "cache" / "indice" / f"{key}.json"
            if cache.exists():       # blocco già letto in un tentativo precedente: non si ripaga
                try:
                    return json.loads(cache.read_text(encoding="utf-8"))
                except ValueError:
                    pass
            caps = deepseek.json_call(INDEX_SYSTEM, user, validate=_check_index, cli=cli, max_tokens=16000,
                                      thinking=False, purpose="indice dei capitoli", detail=fname)["capitoli"]
            try:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(caps, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
            return caps
        except RuntimeError as e:
            # risposta vuota o non valida anche dopo i tentativi: blocco a metà, due richieste più piccole
            if "Manca DEEPSEEK_API_KEY" in str(e) or depth >= 2 or len(ch) < 8000:
                raise
            halves = _chunks(ch, len(ch) // 2 + 1)
            out = []
            for k, h in enumerate(halves, 1):
                p = f"{out[-1].get('sezione', '')} – {out[-1].get('titolo', '')}".strip(" –") if out else prev
                out += read(h, f"{label}, parte {k} di {len(halves)}", p, depth + 1,
                            before if k == 1 else halves[k - 2])
            return out

    for i, ch in enumerate(chunks, 1):
        if progress:
            progress(i, len(chunks))
        try:
            caps = read(ch, f"blocco {i} di {len(chunks)}", prev, before=chunks[i - 2] if i > 1 else "")
        except Exception as e:
            raise IndexError_(deepseek.explain_error(e) + f" (file «{fname}», blocco {i} di {len(chunks)})") from e
        for c in caps:
            if c.get("inizio"):
                starts.append(((c.get("sezione") or "").strip(), (c.get("titolo") or "").strip(), c["inizio"]))
        if starts:
            prev = f"{starts[-1][0]} – {starts[-1][1]}".strip(" –")
    if not starts:
        raise IndexError_("DeepSeek non ha individuato capitoli in questo file.")
    located = _locate(text, [(f"{s}\x00{t}", st) for s, t, st in starts])
    chs = []
    for title, body in located:
        sez, _, tit = title.partition("\x00") if "\x00" in title else ("", "", title)
        sez = sez or (chs[-1]["sezione"] if chs else "")
        chs.append({"file": fname, "sezione": sez, "titolo": clean_title(tit, sez) or "Introduzione", "testo": body})
    return _merge_small(_split_at_caps_headings(chs), by_topic=True)


SUBJECTS = ("neuropsichiatria infantile", "neuropsichiatria", "npi", "psichiatria", "psicologia clinica", "psicologia",
            "neurologia", "medicina interna", "sessuologia", "psicodiagnostica", "neuropsicologia")


def clean_title(title: str, sezione: str = "") -> str:
    """Toglie il nome della materia messo davanti al titolo («Neuropsichiatria infantile – paralisi cerebrale» →
    «paralisi cerebrale»): altrimenti tutti i pezzi della materia sembrano la stessa malattia e si fondono."""
    t = (title or "").strip()
    for _ in range(2):
        head, sep, rest = (re.split(r"(\s[–—-]\s|:\s)", t, maxsplit=1) + ["", ""])[:3]
        h = head.strip().lower()
        if sep and rest.strip() and (h in SUBJECTS or (sezione and h == sezione.strip().lower())
                                     or h.split(" – ")[0] in SUBJECTS):
            t = rest.strip()
            t = t[:1].upper() + t[1:]
        else:
            break
    return t


_CAPS_HEADING = re.compile(r"(?<![A-Za-zÀ-ÿ])([A-ZÀ-Ý][A-ZÀ-Ý'’ ]{5,}[A-ZÀ-Ý])(?![a-zà-ÿ])")


def _split_at_caps_headings(chs: list[dict]) -> list[dict]:
    """Se un titolo in MAIUSCOLO del testo («DISTURBI D’ANSIA») sta in fondo a un pezzo ma è l'argomento del pezzo
    dopo, il taglio va spostato lì: titolo e introduzione passano al pezzo giusto."""
    for k in range(len(chs) - 1):
        cur, nxt = chs[k], chs[k + 1]
        for m in _CAPS_HEADING.finditer(cur["testo"], 40):
            head = m.group(1)
            if len(re.findall(r"[A-ZÀ-Ý]{3,}", head)) < 1 or len(head.replace(" ", "")) < 6:
                continue
            if same_family(head.title(), nxt["titolo"]) and not same_family(head.title(), cur["titolo"]):
                nxt["testo"] = cur["testo"][m.start():].strip() + "\n" + nxt["testo"]
                cur["testo"] = cur["testo"][:m.start()].strip()
                break
    return [c for c in chs if c["testo"].strip()]


def _stems(s: str) -> list[str]:
    return [w[:6] for w in re.findall(r"[a-zà-ÿ]+", s.lower()) if w not in _STOP and len(w) > 2]


def family_key(title: str) -> tuple[str, ...]:
    """Malattia/gruppo di cui parla un titolo: la parte prima di «–», «:» o «(», senza gli aspetti.
    «Disturbo bipolare – terapia» → ('distur', 'bipola'); «Depressione: clinica» → ('depres',)."""
    head = re.split(r"\s[–—-]\s|:|\(|,", clean_title(title or ""), maxsplit=1)[0]
    return tuple(w for w in _stems(head) if w not in _ASPECT_STEMS)[:3]


def same_family(a: str, b: str) -> bool:
    ka, kb = family_key(a), family_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    short, long_ = sorted((ka, kb), key=len)
    return long_[:len(short)] == short and short[0] not in _GENERIC_HEADS


def is_aspect_title(title: str) -> bool:
    """«Terapia», «Diagnosi differenziale», «Clinica e decorso»: un aspetto, mai un capitolo d'esame."""
    def only_aspects(t: str) -> bool:
        st = _stems(t)
        return bool(st) and all(w in _ASPECT_STEMS for w in st)
    head = re.split(r"\s[–—-]\s|:", title or "", maxsplit=1)[0]
    return only_aspects(title) or only_aspects(head)


def parse_reference(text: str) -> list[str]:
    """Voci di un indice incollato (es. il «Sommario» di un PDF di riassunti): toglie puntini e numeri di pagina."""
    out = []
    for line in (text or "").splitlines():
        t = re.sub(r"[.\u2026·_ ]{3,}\s*\d*\s*$", "", line.strip())     # puntini di guida + pagina
        t = re.sub(r"\s+\d{1,4}\s*$", "", t)
        t = re.sub(r"^\s*(\d+(\.\d+)*[.)]?\s+|[•*–-]\s*)", "", t).strip(" :–-\t")
        if len(re.findall(r"[A-Za-zÀ-ÿ]", t)) < 3 or t.lower() in {"sommario", "indice", "contents"}:
            continue
        if t not in out:
            out.append(t)
    return out[:80]


def reference_from_text(text: str) -> str:
    """Dal testo delle prime pagine di un PDF di riassunti prende solo il sommario (righe con i puntini di guida);
    se non ci sono, tiene tutte le righe utili."""
    lines = [l for l in (text or "").splitlines() if re.search(r"[.\u2026_]{4,}\s*\d+\s*$", l)]
    return "\n".join(parse_reference("\n".join(lines) if len(lines) >= 3 else text))


def _plain(s: str) -> str:
    """minuscolo, senza accenti né apostrofi: «DISABILITA’ INTELLETTIVA» → «disabilita intellettiva»."""
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.findall(r"[a-z0-9]+", s))


def split_at_named_headings(segs: list[dict], names: list[str], hints: str = "") -> list[dict]:
    """Taglia dove nel testo c'è un titolo in MAIUSCOLO che è un capitolo noto: una voce dell'indice di riferimento
    o un argomento citato nelle indicazioni dello studente («DISTURBI DEL NEUROSVILUPPO» in fondo al pezzo sulle
    scale di sviluppo). Il pezzo che inizia così è marcato _head e non viene riunito al precedente.
    Il titolo deve coincidere con la voce (non basta «DISTURBI DEL» né «DEPRESSIONE E SUICIDIO»); ogni voce taglia
    al massimo una volta per file."""
    plain_names = [(n, _plain(n)) for n in names if len(_plain(n)) >= 6]
    plain_hints = f" {_plain(hints)} "
    titles: dict[str, list[str]] = {}
    for sg in segs:
        titles.setdefault(sg["file"], []).append(sg["titolo"])

    def present(n: str, f: str) -> bool:
        return any(same_family(n, t) or _plain(n) == _plain(t) for t in titles.get(f, []))

    def match(head: str, cur: dict, mid: bool) -> str | None:
        # «DISTURBI D'ANSIA L'ansia…»: la regex prende anche la lettera iniziale della frase dopo: si tolgono solo
        # le parole finali di una o due lettere, mai parole vere
        ws = head.split()
        while True:
            name = match1(" ".join(ws), cur, mid)
            if name or len(ws) < 2 or len(re.sub(r"[^A-Za-zÀ-ÿ]", "", ws[-1])) > 2:
                return name
            ws = ws[:-1]

    def match1(head: str, cur: dict, mid: bool) -> str | None:
        h = _plain(head)
        if len(h) < 6:
            return None
        for n, pn in plain_names:
            pn0 = re.split(r" (?:dt|dsa|doc|ocd|pci|di|adhd)$", pn)[0]
            if h != pn and h != pn0:
                continue
            # a metà sezione una voce taglia se manca come titolo nel file, oppure se è il titolo della sezione
            # stessa (le sezioni «Disturbi di personalità – …» che iniziano con la teoria della personalità);
            # non se esiste altrove («DISTURBI DELL’AFFETTIVITÀ» citato dentro la schizofrenia)
            if mid and present(n, cur["file"]) and not same_family(n, cur["titolo"]):
                continue
            return n
        if len(_stems(head.lower())) >= 2 and f" {h} " in plain_hints:
            return head.strip().capitalize()
        return None

    out, seen = [], {}
    for sg in segs:
        cur = dict(sg)
        done = seen.setdefault(sg["file"], set())
        while True:
            cut = None
            for m in _CAPS_HEADING.finditer(cur["testo"]):
                mid = m.start() >= 40
                name = match(m.group(1), cur, mid)
                if not name or _plain(name) in done:
                    continue
                done.add(_plain(name))
                if not mid:                 # il pezzo inizia proprio con quel titolo
                    cur["_head"] = True
                    continue
                cut = (m.start(), name)
                break
            if not cut:
                break
            pos, name = cut
            out.append(dict(cur, testo=cur["testo"][:pos].strip()))
            cur = dict(cur, testo=cur["testo"][pos:].strip(), titolo=name, _head=True)
        out.append(cur)
    for c in out:
        c["parole"] = words(c["testo"])
    return [c for c in out if c["testo"].strip()]


def merge_family_runs(segs: list[dict]) -> list[dict]:
    """Unisce i segmenti consecutivi dello stesso file che parlano della stessa malattia
    («Schizofrenia – clinica» + «Schizofrenia – terapia») e quelli che sono solo un aspetto («Terapia»)."""
    out = []
    for s in segs:
        p = out[-1] if out else None
        if p and p["file"] == s["file"] and not s.get("_head") and (
                same_family(p["_fam"], s["titolo"]) or is_aspect_title(s["titolo"])):
            p["testo"] += "\n\n" + s["testo"]
            p["segmenti"] += s.get("segmenti", 1)
            p["_parts"].append(s["titolo"])
        else:
            out.append(dict(s, segmenti=s.get("segmenti", 1), _fam=s["titolo"], _parts=[s["titolo"]]))
    for c in out:
        c["parole"] = words(c["testo"])
    return out


def chapter_budget(segs: list[dict]) -> dict[str, tuple[int, int]]:
    """Per file: (numero di capitoli atteso, massimo accettabile)."""
    tot = {}
    for s in segs:
        tot[s["file"]] = tot.get(s["file"], 0) + (s.get("parole") or words(s["testo"]))
    return {f: (max(1, round(w / WORDS_PER_EXAM_CHAPTER)), math.ceil(w / 3000) + 3) for f, w in tot.items()}


def ref_coverage(blocks: list[dict], ref: list[str]) -> set[str]:
    """File di cui l'indice di riferimento parla davvero (almeno ~30% delle parole su sue voci)."""
    tot, hit = {}, {}
    for b in blocks:
        tot[b["file"]] = tot.get(b["file"], 0) + b["parole"]
        if any(same_family(r, t) for r in ref for t in b.get("_parts", [b["titolo"]])):
            hit[b["file"]] = hit.get(b["file"], 0) + b["parole"]
    return {f for f, w in tot.items() if w and hit.get(f, 0) >= 0.3 * w}


def _index_problems(caps: list[dict], blocks: list[dict], budget: dict, ref: list[str],
                    covered: set[str] | None = None, strict: bool = True) -> list[str]:
    """Controlli sul sommario proposto: troppi capitoli, stessa malattia spezzata, aspetti come capitoli."""
    probs, per_file = [], {}
    for c in caps:
        per_file[c["file"]] = per_file.get(c["file"], 0) + 1
    for f, k in per_file.items():
        exp, mx = budget.get(f, (k, k))
        if k > mx:
            probs.append(f"per «{f}» hai creato {k} capitoli: sono troppi, il sommario corretto ne ha circa {exp} "
                         f"(massimo {mx}). Stai trattando i paragrafi come capitoli: riunisci.")
    for a, b in zip(caps, caps[1:]):
        if a["file"] == b["file"] and (same_family(a["titolo"], b["titolo"]) or a["titolo"].lower() == b["titolo"].lower()):
            probs.append(f"«{a['titolo']}» (blocco {a['inizio']}) e «{b['titolo']}» (blocco {b['inizio']}) parlano "
                         "della stessa malattia: devono essere un solo capitolo.")
    for c in caps:
        if not c.get("escludi") and c["parole"] > (3 if strict else 5) * WORDS_PER_EXAM_CHAPTER:
            probs.append(f"«{c['titolo']}» (blocchi {c['inizio']}-{c['fine'] - 1}, {c['parole']} parole) è troppo lungo "
                         "per una sola domanda d'esame: quasi certamente contiene più argomenti (guarda i titoli e le "
                         "parole iniziali dei blocchi) e va diviso.")
        if is_aspect_title(c["titolo"]):
            probs.append(f"«{c['titolo']}» (blocco {c['inizio']}) è un aspetto, non un capitolo: uniscilo alla "
                         "malattia di cui parla.")
    if ref:
        keys = {family_key(r) for r in ref} | {r.lower() for r in ref}
        on_ref = lambda c: family_key(c["titolo"]) in keys or c["titolo"].lower() in keys  # noqa: E731
        covered = covered if covered is not None else set(per_file)
        for f in per_file:
            fc = [c for c in caps if c["file"] == f and not c.get("escludi")]
            if f in covered:
                fam_c = [family_key(c["titolo"]) for c in fc]
                parts = [t for b in blocks if b["file"] == f for t in b.get("_parts", [b["titolo"]])]
                missing = [r for r in ref if not any(family_key(r) == k or same_family(r, c["titolo"])
                                                     for k, c in zip(fam_c, fc))
                           and any(same_family(r, t) for t in parts)]
                if missing:
                    probs.append("mancano queste voci dell'indice di riferimento, ma i blocchi ne parlano (guarda i "
                                 "titoli dei blocchi): ognuna deve essere un capitolo a sé, che inizia dal blocco in cui "
                                 "comincia l'argomento: " + ", ".join(f"«{r}»" for r in missing[:10]) + ".")
                extra = [c for c in fc if not on_ref(c)]
                if extra:
                    probs.append("questi capitoli non sono voci dell'indice di riferimento: mettili nella voce a cui "
                                 "appartengono e usa il titolo esatto della voce: "
                                 + ", ".join(f"«{c['titolo']}» (blocco {c['inizio']})" for c in extra[:12]) + ".")
            else:
                wrong = [c for c in fc if on_ref(c) and not any(
                    same_family(c["titolo"], t) for b in blocks[c["inizio"]:c["fine"]] for t in b.get("_parts", [b["titolo"]]))]
                if wrong:
                    probs.append(f"«{f}» non è coperto dall'indice di riferimento: non usare le sue voci come titoli. "
                                 + ", ".join(f"«{c['titolo']}» (blocco {c['inizio']})" for c in wrong)
                                 + " non parla di quell'argomento: dai un titolo che descriva i suoi blocchi.")
    small = [c for c in caps if not c.get("escludi") and c["parole"] < MIN_EXAM_CHAPTER_WORDS]
    if strict and len(small) > max(2, len(caps) // 5):
        probs.append("questi capitoli sono troppo corti per essere domande d'esame (sono paragrafi): "
                     + ", ".join(f"«{c['titolo']}» ({c['parole']} parole)" for c in small[:8]) + ".")
    return probs


def _norm_title(t: str) -> str:
    return " ".join(_stems(t or ""))


def _anchor(i: int, first: str, blocks: list[dict], reach: int = 4) -> int | None:
    """Il numero del blocco indicato da DeepSeek può essere sbagliato di uno o due: si corregge con il titolo del
    primo blocco, che DeepSeek deve copiare. Ritorna l'indice giusto, o None se il titolo non si trova vicino."""
    want = _norm_title(first)
    if not want:
        return i
    near = sorted(range(max(0, i - reach), min(len(blocks), i + reach + 1)), key=lambda j: abs(j - i))
    for j in near:
        if _norm_title(blocks[j]["titolo"]) == want:
            return j
    for j in near:                         # titolo copiato a metà
        bt = _norm_title(blocks[j]["titolo"])
        if bt and (bt.startswith(want) or want.startswith(bt)):
            return j
    return None


def _caps_from_starts(d: dict, blocks: list[dict], probs: list[str] | None = None) -> list[dict]:
    n = len(blocks)
    starts = {}
    for c in d.get("capitoli") or []:
        try:
            i = int(c.get("inizio"))
        except (TypeError, ValueError):
            continue
        if not 0 <= i < n:
            continue
        j = _anchor(i, c.get("primo_blocco") or "", blocks)
        if j is None:
            if probs is not None:
                probs.append(f"per «{c.get('titolo')}» hai indicato il blocco {i} con titolo «{c.get('primo_blocco')}», "
                             f"ma il blocco {i} è «{blocks[i]['titolo']}»: controlla il numero e copia esattamente il "
                             "titolo del primo blocco del capitolo.")
            j = i
        if j not in starts:
            starts[j] = c
    for i in range(n):                    # ogni file inizia con un capitolo
        if i == 0 or blocks[i]["file"] != blocks[i - 1]["file"]:
            starts.setdefault(i, {"titolo": blocks[i]["titolo"], "sezione": blocks[i].get("sezione", "")})
    orig = sorted(starts)
    chs = [starts[i] for i in orig]
    idx = _refine_starts(orig, chs, blocks)
    caps = []
    for k, i in enumerate(idx):
        j = idx[k + 1] if k + 1 < len(idx) else n
        part = blocks[i:j]
        # un capitolo non attraversa due file: si spezza al cambio di file
        cut = next((m for m in range(1, len(part)) if part[m]["file"] != part[0]["file"]), len(part))
        c = chs[k]
        caps.append({"inizio": i, "fine": i + cut, "file": part[0]["file"],
                     "titolo": (c.get("titolo") or part[0]["titolo"]).strip(),
                     "sezione": (c.get("sezione") or part[0].get("sezione") or "").strip(),
                     "escludi": bool(c.get("escludi")),
                     "parole": sum(b["parole"] for b in part[:cut])})
    return caps


def _refine_starts(idx: list[int], chs: list[dict], blocks: list[dict]) -> list[int]:
    """Sposta di qualche blocco i confini sbagliati di poco: se l'ultimo blocco del capitolo precedente parla della
    malattia del capitolo nuovo (es. «Disturbi d'ansia – definizione» finito in «Disturbi bipolari») il confine
    torna indietro; se il primo blocco del capitolo nuovo parla ancora di quello precedente, va avanti."""
    out = list(idx)
    for k in range(1, len(out)):
        a, b = out[k - 1], out[k]
        if blocks[b]["file"] != blocks[a]["file"]:
            continue                        # inizio di un file: confine fisso
        ta, tb = chs[k - 1].get("titolo", ""), chs[k].get("titolo", "")
        end = idx[k + 1] if k + 1 < len(idx) else len(blocks)
        moved = 0
        while b - 1 > a and moved < 3 and same_family(blocks[b - 1]["titolo"], tb) \
                and not same_family(blocks[b - 1]["titolo"], ta):
            b, moved = b - 1, moved + 1
        while not moved and b + 1 < end and moved > -3 and same_family(blocks[b]["titolo"], ta) \
                and not same_family(blocks[b]["titolo"], tb):
            b, moved = b + 1, moved - 1
        out[k] = b
    return out


def group_index(segs: list[dict], cli=None, reference: str = "", hints: str = "",
                previous: list[dict] | None = None) -> list[dict]:
    """Secondo passaggio, su tutto l'indice insieme: dai segmenti (spesso paragrafi, perché nelle sbobine titoli di
    capitolo e di paragrafo si somigliano) al sommario dei capitoli d'esame.
    1) unisce da sé i pezzi consecutivi della stessa malattia; 2) DeepSeek scrive il sommario con regole ed
    esempi; 3) controlli automatici: se il sommario ha troppi capitoli o spezza una malattia, DeepSeek riceve gli
    errori e corregge; 4) se non ci riesce, l'app riunisce da sola i pezzi e lo segnala."""
    if len(segs) < 2:
        return segs
    ref = parse_reference(reference)
    hints = (hints or "").strip()
    if ref or hints:
        segs = split_at_named_headings(segs, ref, hints)
    blocks = merge_family_runs(segs)
    budget = chapter_budget(blocks)
    covered = ref_coverage(blocks, ref) if ref else set()
    if ref:
        budget = {f: (min(e, len(ref)), min(m, len(ref) + 3)) if f in covered else (e, m) for f, (e, m) in budget.items()}
    lines = []
    for i, b in enumerate(blocks):
        parts = b["_parts"]
        inside = f" (contiene: {'; '.join(parts[:6])}{'…' if len(parts) > 6 else ''})" if len(parts) > 1 else ""
        first = " ".join(b["testo"].split()[:12])
        lines.append(f"{i}. [{b['file']}] {b.get('sezione') or '-'} | {b['titolo']}{inside} | {b['parole']} parole"
                     f" | inizia: «{first}…»")
    exp = "; ".join(f"«{f}»: circa {e} capitoli (massimo {m})" for f, (e, m) in budget.items())
    system = GROUP_SYSTEM + (GROUP_REF_RULES.format(ref="\n".join(f"- {r}" for r in ref)) if ref else "")
    if ref:
        system += ("\nL'indice di riferimento vale SOLO per questi file: "
                   + (", ".join(f"«{f}»" for f in sorted(covered)) or "nessuno")
                   + ". Per gli altri file non usare le sue voci: scegli titoli che descrivono i loro blocchi.")
    if hints:
        system += ("\n\nINDICAZIONI DELLO STUDENTE (hanno la precedenza sulle regole generali, sul numero di capitoli "
                   "atteso e sull'indice di riferimento; seguile alla lettera). Applica ogni indicazione SOLO al file e "
                   "ai blocchi che trattano davvero quell'argomento (guarda titoli e parole iniziali): non creare né "
                   "rinominare capitoli in altri file o materie. Se l'indicazione chiede di separare due argomenti, il "
                   "secondo inizia dal blocco che comincia con il suo titolo:\n" + hints[:4000])
        budget = {f: (e, math.ceil(m * 1.5) + 3) for f, (e, m) in budget.items()}
    user = f"Capitoli attesi: {exp}.\nBlocchi:\n" + "\n".join(lines)
    if previous:
        user += ("\n\nIndice proposto la volta precedente (le indicazioni dello studente si riferiscono a questo):\n"
                 + "\n".join(f"- {c.get('titolo')} ({c.get('parole') or words(c.get('testo', ''))} parole, inizia: "
                              f"«{' '.join(c.get('testo', '').split()[:10])}…»)" for c in previous[:80]))
    user += "\n\nRispondi in json."
    result = {}

    def check(d: dict) -> dict:
        if not isinstance(d.get("capitoli"), list) or not d["capitoli"]:
            raise ValueError("manca la lista 'capitoli'")
        probs = []
        caps = _caps_from_starts(d, blocks, probs)
        probs += _index_problems(caps, blocks, budget, ref, covered, strict=not hints)
        if "caps" not in result or len(probs) <= len(result["probs"]):   # tiene il tentativo migliore
            result["caps"], result["probs"] = caps, probs
        if probs:
            raise ValueError("il sommario non va ancora bene:\n- " + "\n- ".join(probs)
                             + "\nCorreggi e rimanda il sommario completo")
        return d
    try:
        deepseek.json_call(system, user, validate=check, cli=cli, max_tokens=24000, tries=3,
                           purpose="indice: capitoli d'esame")
    except Exception as e:
        if "caps" not in result:          # nessuna risposta utile (credito, rete, chiave…)
            raise IndexError_(deepseek.explain_error(e)) from e
    caps = result["caps"]
    out = []
    for c in caps:
        part = blocks[c["inizio"]:c["fine"]]
        out.append({"file": c["file"], "sezione": c["sezione"], "titolo": c["titolo"],
                    "testo": "\n\n".join(b["testo"] for b in part), "incl": not c["escludi"],
                    "segmenti": sum(b["segmenti"] for b in part)})
    # rete di sicurezza: anche se DeepSeek ha lasciato errori, la stessa malattia non resta spezzata
    merged = []
    for c in out:
        p = merged[-1] if merged else None
        if p and p["file"] == c["file"] and p["incl"] == c["incl"] and (
                same_family(p["titolo"], c["titolo"]) or p["titolo"].lower() == c["titolo"].lower()
                or is_aspect_title(c["titolo"])):
            p["testo"] += "\n\n" + c["testo"]
            p["segmenti"] += c["segmenti"]
        else:
            merged.append(c)
    for c in merged:
        c["parole"] = words(c["testo"])
    # la coda di un riepilogo escluso («Argomenti test» + 400 parole alla fine del file) è esclusa anch'essa
    for i, c in enumerate(merged):
        p = merged[i - 1] if i else None
        last = i == len(merged) - 1 or merged[i + 1]["file"] != c["file"]
        if p and p["file"] == c["file"] and not p["incl"] and c["incl"] and last and c["parole"] < MIN_EXAM_CHAPTER_WORDS:
            c["incl"] = False
    return merged



def assign_pages(chapters: list[dict], pages: dict[str, list[int]]) -> list[dict]:
    """Aggiunge a ogni capitolo le pagine del file originale: 'pagine' (quante, a mezze pagine), 'pag_da', 'pag_a'.
    I capitoli di uno stesso file sono consecutivi: la posizione si ricava dalle parole progressive."""
    import bisect
    by_file = {}
    for c in chapters:
        by_file.setdefault(c["file"], []).append(c)
    for fname, chs in by_file.items():
        pw = pages.get(fname) or []
        if not pw or not sum(pw):
            continue
        cum = [0]
        for w in pw:
            cum.append(cum[-1] + w)
        ratio = cum[-1] / max(sum(words(c["testo"]) for c in chs), 1)

        def pos(w: float) -> float:   # posizione in pagine (0 = inizio della pagina 1)
            w = min(max(w, 0), cum[-1])
            i = min(max(bisect.bisect_right(cum, w) - 1, 0), len(pw) - 1)
            return i + ((w - cum[i]) / pw[i] if pw[i] else 0)
        start = 0.0
        for c in chs:
            end = start + words(c["testo"]) * ratio
            a, b = pos(start), pos(end)
            c["pagine"] = max(0.5, round((b - a) * 2) / 2)
            c["pag_da"], c["pag_a"] = int(a) + 1, max(int(a) + 1, int(b - 1e-6) + 1)
            start = end
    return chapters


def fmt_pages(c: dict) -> str:
    if not c.get("pagine"):
        return "—"
    n = f"{c['pagine']:g}".replace(".", ",")
    rng = f" (p. {c['pag_da']}–{c['pag_a']})" if c.get("pag_da") and c.get("pag_a") != c.get("pag_da") else (
        f" (p. {c['pag_da']})" if c.get("pag_da") else "")
    return f"{n} pag.{rng}"


def local_index(fname: str, text: str, target: int = 2000) -> list[dict]:
    """Senza DeepSeek: titoli del testo se ci sono, poi blocchi di ~2000 parole tagliati a fine paragrafo."""
    base = fname.rsplit(".", 1)[0]
    chs = []
    for title, body in text_extract.split_chapters(text):
        paras = []
        for para in [x for x in re.split(r"\n\s*\n", body) if x.strip()] or [body]:
            # paragrafi enormi (tipici dei PDF): taglia sulle frasi
            paras += re.split(r"(?<=[.!?])\s+", para) if words(para) > target * 1.5 else [para]
        def join(ps):                       # le tabelle devono restare staccate dal resto
            return "".join(("\n\n" if i and (ps[i - 1].startswith("|") or p.startswith("|")) else " " if i else "") + p for i, p in enumerate(ps))
        parts, buf = [], []
        for para in paras:
            buf.append(para)
            if words(" ".join(buf)) >= target:
                parts.append(join(buf))
                buf = []
        if buf:
            parts.append(join(buf))
        name = title or base
        for k, t in enumerate(parts, 1):
            chs.append({"file": fname, "sezione": "", "titolo": f"{name} – parte {k}" if len(parts) > 1 else name,
                        "testo": t})
    return _merge_small(chs)


# ------------------------------------------------------------------ piano di studio
PLAN_SYSTEM = """Sei un tutor esperto nella preparazione degli esami orali di Medicina e Chirurgia.
Costruisci un piano di studio basato sulla ripetizione spaziata (FSRS, come Anki).
Ogni argomento viene studiato per la prima volta in un giorno preciso; poi l'app programma
automaticamente i ripassi orali (in media 1-2 giorni dopo, poi ~1 settimana, poi intervalli crescenti).

Vincoli:
- Tutti gli argomenti vanno introdotti entro circa il 65% del tempo disponibile, così ogni argomento
  ha almeno 3-4 ripassi prima dell'esame. Gli ultimi giorni (circa il 15% finale, minimo 3) sono
  solo ripasso: nessun argomento nuovo.
- Rispetta il ritmo scelto dallo studente, in ore o in argomenti nuovi al giorno (meno nei giorni ridotti).
  Non programmare argomenti nuovi nei giorni di riposo.
- Segui l'ordine logico della materia (prima i prerequisiti); anticipa gli argomenti ad alta
  priorità d'esame (quelli fondamentali e più chiesti all'orale) e quelli lunghi o difficili.
- Priorità: "alta" (argomento cardine, chiesto spesso), "media", "bassa" (di contorno).

Rispondi in json:
{"strategia": "3-5 frasi sul piano",
 "fasi": [{"nome": "...", "dal": "YYYY-MM-DD", "al": "YYYY-MM-DD", "descrizione": "..."}],
 "argomenti": [{"id": <id>, "data_studio": "YYYY-MM-DD", "priorita": "alta|media|bassa", "nota": "breve consiglio"}]}"""


def intro_deadline(today: date, exam: date) -> date:
    total = (exam - today).days
    buffer = max(3, round(total * 0.15))
    return max(today, min(today + timedelta(days=round(total * 0.65)), exam - timedelta(days=buffer + 1)))


def date_before(exam: date) -> date:
    return exam - timedelta(days=1)


def last_new_day(today: date, exam: date) -> date:
    """Ultimo giorno accettabile per un argomento nuovo: dopo restano solo ripassi (15% del tempo, almeno 3 giorni)."""
    return max(today, exam - timedelta(days=max(3, round((exam - today).days * 0.15)) + 1))


NEW_SHARE = 0.5  # se si limita anche per tempo: quota dei minuti del giorno dedicata agli argomenti nuovi


def new_caps(days: list[date], opts: dict, per_day: float | None = None) -> list[int]:
    """Argomenti nuovi consentiti in ciascun giorno: nuovi_al_giorno × livello del calendario.
    Le frazioni si accumulano (es. 1 al giorno con giorni ridotti al 50% = uno ogni due giorni ridotti)."""
    n = float(per_day if per_day is not None else opts.get("nuovi_al_giorno", 2))
    caps, cum, given = [], 0.0, 0
    for d in days:
        cum += n * agenda.factor(d, opts)
        c = int(math.floor(cum + 1e-9)) - given
        given += c
        caps.append(c)
    return caps


def suggest_new_per_day(n_topics: int, today: date, exam: date, opts: dict) -> int:
    """Minimo di argomenti nuovi al giorno per finire le prime ripetizioni entro la scadenza consigliata."""
    days = agenda.study_days(today, intro_deadline(today, exam), opts)
    weight = sum(agenda.factor(d, opts) for d in days) or 1
    return max(1, math.ceil(n_topics / weight - 1e-9))


def finish_date(n_topics: int, today: date, exam: date, opts: dict) -> date | None:
    """Giorno in cui viene introdotto l'ultimo argomento con il ritmo scelto (None = non ci sta prima dell'esame)."""
    days = agenda.study_days(today, exam - timedelta(days=1), opts)
    tot = 0
    for d, c in zip(days, new_caps(days, opts)):
        tot += c
        if tot >= n_topics:
            return d
    return None


def distribute(topics: list[dict], today: date, exam: date, opts: dict) -> tuple[dict[int, str], float]:
    """Assegna, nell'ordine dato, un giorno di studio a ogni argomento rispettando il numero di argomenti nuovi
    al giorno scelto (scalato dal calendario: ridotto / riposo) e, se attivo, anche il limite di minuti.
    Se non ci stanno prima dell'esame, aumenta il ritmo in proporzione.
    Ritorna (id → data, rapporto tra argomenti e posti disponibili entro la scadenza consigliata)."""
    days = agenda.study_days(today, exam - timedelta(days=1), opts) or [today]
    n = max(float(opts.get("nuovi_al_giorno", 2)), 0.25)
    caps = new_caps(days, opts, n)
    deadline = intro_deadline(today, exam)
    overload = len(topics) / max(sum(c for d, c in zip(days, caps) if d <= deadline), 1)
    if len(topics) > sum(caps):
        caps = new_caps(days, opts, n * len(topics) / max(sum(caps), 1) + 0.01)
    by_time = bool(opts.get("limita_per_tempo"))
    if by_time and not opts.get("tetto_argomenti", True):       # decidono solo le ore
        caps, overload = [len(topics)] * len(days), 0.0
    mcap = [agenda.capacity(d, opts) * NEW_SHARE for d in days]
    out, i, used, used_m = {}, 0, 0, 0.0
    for t in topics:
        m = t.get("minuti", 0)
        while i < len(days) - 1 and (used >= caps[i] or (by_time and used > 0 and used_m + m / 2 > mcap[i])):
            i, used, used_m = i + 1, 0, 0.0
        out[t["id"]] = days[i].isoformat()
        used += 1
        used_m += m
    return out, overload


def pace_text(opts: dict) -> str:
    """Il ritmo scelto, a parole."""
    n = opts.get("nuovi_al_giorno", 2)
    if not opts.get("limita_per_tempo"):
        return f"{n} argomenti nuovi in un giorno normale"
    cap = f", al massimo {n} argomenti nuovi" if opts.get("tetto_argomenti", True) else ""
    return f"{fmt_num(opts.get('minuti_al_giorno', 180) / 60)} ore in un giorno normale, ripassi compresi{cap}"


def fallback_plan(topics: list[dict], today: date, exam: date, opts: dict) -> dict:
    """Piano locale: argomenti in ordine, al ritmo scelto, compatibilmente con il calendario."""
    if opts.get("priorita_nel_piano"):
        topics = by_priority(topics, "titolo", "priorita")
    dates, overload = distribute(topics, today, exam, opts)
    used = len(set(dates.values()))
    last = max(dates.values()) if dates else today.isoformat()
    strategia = (f"Piano automatico: {len(topics)} argomenti, {pace_text(opts)}, "
                 f"introdotti in {used} giorni di studio secondo il tuo calendario (ultimo il "
                 f"{date.fromisoformat(last).strftime('%d/%m')}). Poi solo ripassi spaziati fino all'esame.")
    if opts.get("limita_per_tempo"):
        if date.fromisoformat(last) > last_new_day(today, exam):
            strategia += " Attenzione: con queste ore finiresti gli argomenti nuovi troppo a ridosso dell'esame."
    elif overload > 1.05:
        strategia += (f" Attenzione: con questo ritmo finiresti le prime ripetizioni troppo a ridosso dell'esame. "
                      f"Servirebbero almeno {suggest_new_per_day(len(topics), today, exam, opts)} argomenti nuovi al giorno.")
    return {"strategia": strategia, "fasi": [],
            "argomenti": [{"id": t["id"], "data_studio": dates[t["id"]], "priorita": t.get("priorita", "media"),
                           "nota": t.get("nota", "")} for t in topics]}


def calendar_summary(today: date, exam: date, opts: dict) -> str:
    wl = agenda.weekday_levels(opts)
    week = ", ".join(f"{agenda.WEEKDAYS[i][:3].lower()} {wl[i]}" for i in range(7))
    special = {d: lv for d, lv in (opts.get("giorni_speciali") or {}).items()
               if today.isoformat() <= d <= exam.isoformat()}
    return (f"Settimana tipo: {week}. Giorno ridotto = {int(float(opts.get('fattore_ridotto', 0.5)) * 100)}% del carico. "
            f"Date speciali: {json.dumps(special) if special else 'nessuna'}.")


def _validate_plan(d: dict, ids: set[int], today: date, exam: date, opts: dict | None = None) -> dict:
    seen = {}
    for a in d.get("argomenti", []):
        try:
            aid = int(a["id"])
            day = date.fromisoformat(str(a["data_studio"])[:10])
        except (KeyError, ValueError, TypeError):
            continue
        if aid in ids:
            day = min(max(day, today), exam - timedelta(days=1))
            if opts and agenda.is_rest(day, opts):
                nxt = agenda.study_days(day, exam - timedelta(days=1), opts)
                day = nxt[0] if nxt else day
            pr = a.get("priorita") if a.get("priorita") in ("alta", "media", "bassa") else "media"
            seen[aid] = {"id": aid, "data_studio": day.isoformat(), "priorita": pr, "nota": str(a.get("nota", ""))}
    if len(seen) < len(ids) * 0.9:
        raise ValueError(f"il piano copre solo {len(seen)} argomenti su {len(ids)}")
    d["argomenti"] = list(seen.values())
    d.setdefault("strategia", "")
    d["fasi"] = d.get("fasi") if isinstance(d.get("fasi"), list) else []
    return d


def make_plan(exam_name: str, profile: str, topics: list[dict], today: date, exam: date, opts: dict,
              use_ai: bool = True, cli=None) -> dict:
    """topics: [{id, titolo, parole, minuti, anteprima, priorita, fissa}] nell'ordine della sbobina.
    fissa: priorità scelta dallo studente, che DeepSeek non cambia."""
    weigh = bool(opts.get("priorita_nel_piano"))
    fixed = {t["id"]: t["priorita"] for t in topics if t.get("fissa")}
    fb = fallback_plan(topics, today, exam, opts)
    if not use_ai:
        return fb
    listed = [{k: v for k, v in t.items() if k != "fissa" and (k != "priorita" or (weigh and t["id"] in fixed))}
              for t in topics]
    user = (f"Esame: {exam_name} (profilo {profile}). Oggi: {today.isoformat()} ({agenda.WEEKDAYS[today.weekday()]}). "
            f"Data esame: {exam.isoformat()}. Giorni disponibili: {(exam - today).days}. "
            f"Ritmo scelto dallo studente: {pace_text(opts)} (meno nei giorni ridotti, niente nei giorni di riposo).\n"
            f"Calendario: {calendar_summary(today, exam, opts)} Nei giorni di riposo non si studia; nei giorni "
            "ridotti programma meno argomenti nuovi.\n"
            f"Ultimo giorno consigliato per argomenti nuovi: {intro_deadline(today, exam).isoformat()}.\n\n"
            f"Argomenti (nell'ordine della sbobina; minuti = prima lettura + prima ripetizione):\n"
            f"{json.dumps(listed, ensure_ascii=False)}\n\n"
            + ("Le priorità già scritte nell'elenco le ha scelte lo studente: non cambiarle.\n\n" if weigh and fixed else "")
            + (f"Indicazioni personali dello studente (seguile quando non violano i vincoli su calendario, "
               f"data d'esame e formato):\n{extra}\n\n" if (extra := (opts.get("indicazioni_piano") or "").strip()) else "")
            + ("ORDINE: lo studente vuole studiare gli argomenti esattamente nella sequenza delle sbobine (l'ordine "
               "dell'elenco qui sopra): non cambiarlo, decidi solo priorità, note e fasi.\n\n"
               if opts.get("ordine_sbobine", True) else "")
            + "Rispondi in json.")
    ids = {t["id"] for t in topics}
    plan = deepseek.json_call(PLAN_SYSTEM, user, validate=lambda d: _validate_plan(d, ids, today, exam, opts),
                              cli=cli, max_tokens=16000, purpose="piano di studio", detail=exam_name)
    have = {a["id"] for a in plan["argomenti"]}
    proposed = {a["id"]: a["priorita"] for a in plan["argomenti"]}
    plan["argomenti"] += [a for a in fb["argomenti"] if a["id"] not in have]
    # DeepSeek decide ordine e priorità; le date seguono il ritmo scelto dallo studente e il calendario
    pos = {t["id"]: i for i, t in enumerate(topics)}
    mins = {t["id"]: t.get("minuti", 0) for t in topics}
    if opts.get("ordine_sbobine", True):      # sequenza delle sbobine, come chiesto dallo studente
        plan["argomenti"].sort(key=lambda a: pos.get(a["id"], 0))
    else:
        plan["argomenti"].sort(key=lambda a: (a["data_studio"], PRIORITY_RANK.get(a["priorita"], 1), pos.get(a["id"], 0)))
    if weigh:                                 # dentro ogni materia prima le priorità più alte
        names = {t["id"]: t["titolo"] for t in topics}
        plan["argomenti"] = by_priority([dict(a, titolo=names[a["id"]], priorita=fixed.get(a["id"], a["priorita"]))
                                         for a in plan["argomenti"]], "titolo", "priorita")
    dates, _ = distribute([{"id": a["id"], "minuti": mins.get(a["id"], 0)} for a in plan["argomenti"]], today, exam, opts)
    for a in plan["argomenti"]:
        a["data_studio"] = dates[a["id"]]
        if a["id"] in fixed:
            if not weigh:                     # la proposta di DeepSeek resta da parte, per il confronto
                a["predefinita"] = proposed.get(a["id"])
            a["priorita"] = fixed[a["id"]]
    return plan


PRIORITY_RANK = {"alta": 0, "media": 1, "bassa": 2}


def by_priority(items: list[dict], title: str = "title", prio: str = "priority") -> list[dict]:
    """Alta, media, bassa dentro ogni materia («Materia · Argomento»): materie e pari priorità restano nell'ordine dato."""
    subj = {}
    for x in items:
        subj.setdefault(x[title].partition(" · ")[0] if " · " in x[title] else "", len(subj))
    return sorted(items, key=lambda x: (subj[x[title].partition(" · ")[0] if " · " in x[title] else ""],
                                        PRIORITY_RANK.get(x.get(prio), 1)))


def adapt_order(chapters: list[dict], seq: bool = False, prio: bool = False) -> list[dict]:
    """Ordine da mantenere quando il piano si riadatta: data prevista, poi priorità, poi ordine della sbobina
    (con seq=True solo l'ordine della sbobina). Con prio=True, dentro ogni materia, prima le priorità più alte."""
    if prio:
        return by_priority(adapt_order(chapters, seq))
    if seq:
        return sorted(chapters, key=lambda c: (c.get("order_idx", 0), c.get("id", 0)))
    return sorted(chapters, key=lambda c: (c.get("planned_date") or "9999", PRIORITY_RANK.get(c.get("priority"), 1),
                                           c.get("order_idx", 0)))


def forecast(chapters: list[dict], today: date, exam: date | None, days: int = 60, opts: dict | None = None) -> list[dict]:
    """Carico giornaliero già in programma: numero di argomenti, pagine e minuti stimati, nuovi e di ripasso."""
    end = min(exam, today + timedelta(days=days)) if exam else today + timedelta(days=days)
    load = {today + timedelta(days=i): {"nuovi": 0, "ripassi": 0, "n_nuovi": 0, "n_ripassi": 0, "p_nuove": 0.0,
                                          "p_ripasso": 0.0}
            for i in range((end - today).days + 1)}
    for c in chapters:
        if c.get("suspended"):
            continue
        if c.get("due"):
            d = max(date.fromisoformat(c["due"]), today)
            if d in load:
                load[d]["ripassi"] += review_minutes(c["text"])
                load[d]["n_ripassi"] += 1
                load[d]["p_ripasso"] += page_count(c)
        elif c.get("planned_date"):
            d = max(date.fromisoformat(c["planned_date"]), today)
            if d in load:
                load[d]["nuovi"] += est_minutes(c["text"])
                load[d]["n_nuovi"] += 1
                load[d]["p_nuove"] += page_count(c)
    return [{"giorno": d, **v, "minuti": v["nuovi"] + v["ripassi"], "pagine": v["p_nuove"] + v["p_ripasso"],
             "capacità": agenda.capacity(d, opts) if opts else None,
             "livello": agenda.level(d, opts) if opts else "normale"} for d, v in load.items()]
