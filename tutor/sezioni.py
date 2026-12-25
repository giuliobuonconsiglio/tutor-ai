"""Divide un argomento in sezioni dove cambia il discorso, per i checkpoint. Tre passi:

1. I titoli della sbobina, che l'estrazione dal PDF lascia spesso in mezzo alla riga («… autoimmune. EPIDEMIOLOGIA La malattia …»): titles().
2. Dove un tratto lungo non ha titoli, i cambi di argomento: li trova DeepSeek, che sceglie tra le frasi numerate (find, una volta per argomento, si
   conserva), oppure un confronto locale tra le parole prima e dopo ogni frase, sul modello di TextTiling (Hearst, 1997), che evita le frasi
   legate a quella prima («Inoltre», «Questo», voci di elenco).
3. Tra questi confini plan() sceglie l'insieme migliore: unisce i pezzi brevi, divide i lunghi, e taglia più volentieri prima di un titolo principale.
Non si taglia mai a metà di una frase, se il testo ha la punteggiatura.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from functools import lru_cache

from . import db, deepseek

SIZES = {"brevi": (90, 400), "medie": (180, 800), "lunghe": (350, 1500)}      # parole: minimo e massimo desiderati
_L = r"[^\W\d_]"

# ------------------------------------------------------------------ titoli
_AFTER = re.compile(r"(?:^|\n|[.:;!?)»”\]]\s+(?:\d{1,3}\s+)?|\n\d{1,3}\s+|(?:CAPITOLO|Capitolo) \d+\s+)(?=\S)")       # dove può cominciare; il numero è quello di pagina
_OPENING = (r"(?:Il|Lo|La|I|Gli|Le|L['’]\S+|Un|Una|Un['’]\S+|Quest[oaei]|Quest['’]\S+|Si|In|Nel|Nella|Nei|Nelle|È|Sono|Tra|Tale|Tali|Per|Con|Dal|Dalla|Al|Alla|"
            r"Comprende|Consiste|Rappresenta|Esistono|Viene|Vengono|Può|Possono|Come|Secondo|[-●•▪])(?=\s)")
_PHRASE = re.compile(r"((?:[A-Z]\) |\d+[.)] )?[A-ZÈÀ][^\s.;:!?→]*(?: [^\s.;:!?→]+){0,11}?) " + _OPENING)
_HANGING = set("di a da in con su per tra fra e o il lo la i gli le un una del dello della dei degli delle al alla ai alle dal dalla nel nella che come non se".split())
# titoli che si ripetono in ogni malattia: da soli non cambiano argomento
_COMMON = tuple("""epidemiolog eziolog etiolog eziopatogen etiopatogen patogen fisiopatolog patofisiolog clinic quadr sintom manifestazion segni diagnos esam indagin iter criter
terap trattament prognos decors esordi classificazion definizion introduzion complican anatomi prevenzion aspett caratteristic fattor caus generalit focus""".split())


def words(text: str) -> int:
    return len(text.split())


def _caps(token: str) -> bool:
    letters = [c for c in token if c.isalpha()]
    return bool(letters) and all(c.isupper() for c in letters)


def _letters(token: str) -> int:
    return sum(c.isalpha() for c in token)


def _caps_title(tokens: list) -> int:
    """Quante parole fanno un titolo in maiuscolo; 0 se non lo è."""
    n = 0
    for i, m in enumerate(tokens[:18]):
        s, nxt = m.group(), tokens[i + 1].group() if i + 1 < len(tokens) else ""
        link = i and s.lower() in ("e", "o", "di", "da", "del") and _caps(nxt) and _letters(nxt) > 3
        if not (_caps(s) or link or (i and not _letters(s) and s[0] in "-–/(&+0123456789")):
            break
        n = i + 1
        if s[-1] in ".;:":
            break
    while n and (_letters(tokens[n - 1].group()) <= 1 or tokens[n - 1].group()[-1] in "'’"):          # «MENINGIOMI I meningiomi»
        n -= 1
    if not n or max(_letters(m.group()) for m in tokens[:n]) < 5 or tokens[n - 1].group()[-1] in ",;" or tokens[0].group() == "CAPITOLO" and n < 3:
        return 0
    nxt = tokens[n].group() if n < len(tokens) else ""
    return n if not nxt or not nxt[0].isalpha() or nxt[0].isupper() else 0      # se la frase continua in minuscolo era solo enfasi


@lru_cache(maxsize=256)
def titles(text: str) -> tuple[tuple[int, int, str, int], ...]:
    """(inizio, fine, titolo, livello): 1 argomento nuovo, 2 sua parte, 3 parte che si ripete ovunque (diagnosi, terapia…)."""
    names = Counter(re.findall(r"((?:[A-ZÀ-Ú][\w’'.]+ ){2,6})\d{1,3}\b", text))
    starts, skip = {m.end() for m in _AFTER.finditer(text)}, set()
    for foot in [k for k, n in names.items() if n >= 3]:                        # piè di pagina: nome e numero
        for m in re.finditer(re.escape(foot) + r"\d{1,3}\s+", text):
            starts.add(m.end())
            skip.add(m.start())
    shape = lambda x: re.sub(r"\d+", "#", x.strip())
    lines = Counter(shape(x) for x in text.split("\n") if re.search(r"\d", x) and len(x) < 90)       # righe uguali a parte il numero: intestazioni di pagina
    out, last = [], -1
    for s in sorted(starts - skip):
        if s < last:
            continue
        seg = text[s:s + 260].split("\n\n")[0]
        tokens = list(re.finditer(r"\S+", seg))
        if not tokens or seg[0] == "|" or _LINKED.match(seg) and not re.match(r"\d", seg):
            continue
        line, _, after = text[s:].partition("\n") if "\n" in seg or len(seg) < 260 else (seg, "", "")
        line = line.strip()
        if lines[shape(line)] >= 3:
            continue
        if m := re.match(r"(#{1,4})\s+(\S.{1,110})", line):
            found, end, level = m[2], s + len(line), min(3, len(m[1]))
        elif n := _caps_title(tokens):
            end = s + tokens[n - 1].end()
            found, level = text[s:end], 1
        elif (3 < len(line) < 90 and words(line) <= 12 and line[0].isupper() and line[-1] not in ".;,:!?" and not re.search(r"[.;!?] ", line[4:])
              and re.match(r"\s*[^\sa-zà-ù]", after) and line.split()[-1].lower() not in _HANGING):
            found, end, level = line, s + len(line), 2
        elif ((m := _PHRASE.match(seg)) and _letters(m[1]) >= 4 and not re.match(_OPENING, m[1] + " ") and m[1].split()[-1].lower() not in _HANGING):
            found, end, level = m[1], s + m.end(1), 2
        else:
            continue
        name = re.sub(r"^(?:(?:CAPITOLO|Capitolo) \d+|\d+[.)]|[A-Za-z]\))\s+(?=\S)", "", " ".join(found.split())).strip(" :-–.")
        half = name.split()
        if len(half) % 2 == 0 and half[:len(half) // 2] == half[len(half) // 2:]:       # grassetto letto due volte dal PDF
            name = " ".join(half[:len(half) // 2])
        if m := re.search(r"(?:FOCUS:|(?:^|(?<=\n)|(?<=[.;:] ))\d{1,2}[.)]) +$", text[max(last, s - 12, 0):s]):        # il numero o l'etichetta stanno con il titolo
            s -= len(m[0])
        out.append((s, end, name, min(3, level + 1) if name.lower().startswith(_COMMON) else level))
        last = end
    return tuple(out)


# ------------------------------------------------------------------ frasi e cambi di argomento
_SENT = re.compile(r"(?<=[.!?;:])\s+(?=[A-ZÈÀ•●▪\-–0-9«“])|\n+")
_LINKED = re.compile(r"(?:[-–●•▪|]|\d+[.)]|[a-zà-ù]|(?:Inoltre|Infatti|Infine|Quindi|Pertanto|Tuttavia|Però|Ma|Anche|Invece|Quest[oaei]|Tale|Tali|Ciò|Ess[oaei]|Poi|Così|Perciò|Dunque|"
                     r"Successivamente|Altri|Altre|Al contrario|In quest[oaei]|In tal|Per questo|Di conseguenza|Ad esempio|Spesso|Talvolta)\b)")
_STOP = set("""il lo la i gli le un una di a da in con su per tra fra e o ma se che non si è sono del della dei delle degli dello al alla ai alle dal dalla dalle nel nella nei
nelle sul sulla come anche più può possono essere cui ed ad viene vengono molto dove quando""".split())


def sentences(text: str, a: int, b: int) -> list[tuple[int, int]]:
    """Frasi di text[a:b]; quelle di poche parole restano attaccate alla precedente."""
    raw, at = [], a
    for m in _SENT.finditer(text, a, b):
        raw.append((at, m.start()))
        at = m.end()
    raw.append((at, b))
    for k in range(len(raw) - 1, -1, -1):                   # testo senza punteggiatura (dettature, scansioni): pezzi da 100 parole
        x, y = raw[k]
        starts = [m.start() + x for m in re.finditer(r"\S+", text[x:y])]
        if len(starts) > 300:
            cuts = [x, *starts[100:-50:100], y]
            raw[k:k + 1] = list(zip(cuts, cuts[1:]))
    out: list[tuple[int, int]] = []
    for x, y in raw:
        if not text[x:y].strip():
            continue
        if out and words(text[slice(*out[-1])]) < 6:
            out[-1] = (out[-1][0], y)
        else:
            out.append((x, y))
    return out


def shifts(text: str, sents: list[tuple[int, int]], window: int = 80) -> list[float]:
    """Per ogni frase dopo la prima, quanto cambia il discorso (valori alti: confine migliore)."""
    bags = [Counter(w[:6] for w in re.findall(_L + "{3,}", text[a:b].lower()) if w not in _STOP) for a, b in sents]
    size = [words(text[a:b]) for a, b in sents]

    def side(i: int, step: int) -> Counter:
        c, n = Counter(), 0
        while 0 <= i < len(sents) and n < window:
            c.update(bags[i])
            n += size[i]
            i += step
        return c

    def near(p: Counter, q: Counter) -> float:
        d = math.sqrt(sum(v * v for v in p.values()) * sum(v * v for v in q.values()))
        return sum(v * q[k] for k, v in p.items() if k in q) / d if d else 0.0
    sim = [near(side(i - 1, -1), side(i, 1)) for i in range(1, len(sents))]
    depth = []
    for i, s in enumerate(sim):
        x = y = i
        while x and sim[x - 1] >= sim[x]:
            x -= 1
        while y < len(sim) - 1 and sim[y + 1] >= sim[y]:
            y += 1
        depth.append(sim[x] + sim[y] - 2 * s)
    mean = sum(depth) / max(len(depth), 1)
    dev = math.sqrt(sum((d - mean) ** 2 for d in depth) / max(len(depth), 1)) or 1
    out = []
    for d, (p, q), (a, b) in zip(depth, sents, sents[1:]):
        out.append((d - mean) / dev - (3 if _LINKED.match(text[a:b]) else 0) - (2 if text[p:q].rstrip()[-1:] in tuple(":;,") else 0))
    return out


# ------------------------------------------------------------------ DeepSeek, solo per i tratti lunghi senza titoli
SYSTEM = """Dividi in argomenti alcuni tratti di una sbobina di Medicina, per uno studente che dopo ogni argomento si ferma e ripete.
Ogni tratto è una sequenza di frasi numerate. Indica le frasi in cui COMINCIA un argomento nuovo rispetto a quella prima (per esempio si passa dalla clinica alla
diagnosi, da una malattia a un'altra, da un farmaco a un altro, da una via anatomica alla successiva).
- Decidi solo dal contenuto, mai a intervalli regolari. Di solito un argomento occupa da {low} a {high} parole, ma può essere più breve o più lungo.
- Non cominciare da una frase che continua quella prima («Inoltre», «Questo», una voce dello stesso elenco).
- Di ogni tratto indica sempre anche la prima frase, con il titolo di ciò che c'è all'inizio. Se il tratto parla di una cosa sola, indica soltanto quella.
- "titolo": 2-6 parole, solo il nome dell'argomento, senza anticiparne il contenuto.
Rispondi SOLO con un oggetto json: {{"argomenti": [{{"frase": 12, "titolo": "..."}}]}}"""


def _sig(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def long_parts(text: str) -> list[tuple[int, int]]:
    """Tratti senza titoli più lunghi di una sezione media."""
    marks = sorted({0, len(text), *(t[0] for t in titles(text))})
    return [(a, b) for a, b in zip(marks, marks[1:]) if words(text[a:b]) > SIZES["medie"][1]]


def stored(con, ch: dict) -> tuple[tuple[int, str], ...] | None:
    """Confini già chiesti a DeepSeek per questo testo; None se mancano."""
    r = con.execute("SELECT * FROM splits WHERE chapter_id=?", (ch["id"],)).fetchone()
    return tuple((p, t) for p, t in json.loads(r["cuts_json"])) if r and r["sig"] == _sig(ch["text"]) else None


def ask(ch: dict, cli=None) -> list[tuple[int, str]]:
    """Argomenti trovati da DeepSeek: [(posizione, titolo)], compreso quello con cui comincia ogni tratto. Riceve solo i tratti lunghi senza titoli e risponde con i numeri delle frasi."""
    text, all_, first, blocks = ch["text"], [], set(), []
    for a, b in long_parts(text):
        ss = sentences(text, a, b)
        first.add(len(all_) + 1)
        blocks.append("\n".join(f"[{len(all_) + i}] {' '.join(text[x:y].split())}" for i, (x, y) in enumerate(ss, 1)))
        all_ += ss
    if not blocks:
        return []

    def valid(d: dict) -> dict:
        got: dict[int, str] = {}
        for x in d["argomenti"]:
            n = int(x["frase"])
            if not 1 <= n <= len(all_):
                raise ValueError(f"la frase {n} non esiste")
            got[n] = " ".join(str(x.get("titolo") or "").split())[:80]
        inner = sorted(set(got) - first)
        steps = Counter(y - x for x, y in zip(inner, inner[1:]))
        if len(inner) >= 7 and steps.most_common(1)[0][1] >= 0.8 * (len(inner) - 1):
            raise ValueError("i numeri sono a intervalli regolari: scegli in base al contenuto")
        return {"argomenti": sorted(got.items())}
    low, high = SIZES["brevi"][0], SIZES["medie"][1] // 2
    out = deepseek.json_call(SYSTEM.format(low=low, high=high), f"Capitolo: {ch['title']}\n\n" + "\n\n--- altro tratto ---\n\n".join(blocks) + "\n\nRispondi in json.",
                             valid, cli=cli, max_tokens=4000, thinking=False, purpose="divisione in sezioni", detail=ch["title"])
    return [(all_[n - 1][0], t) for n, t in out["argomenti"]]


def find(con, ch: dict, cli=None):
    """Chiede i confini una volta sola e li conserva."""
    cuts = ask(ch, cli)
    con.execute("INSERT OR REPLACE INTO splits(chapter_id, sig, cuts_json) VALUES (?,?,?)", (ch["id"], _sig(ch["text"]), json.dumps(cuts, ensure_ascii=False)))
    con.commit()


# ------------------------------------------------------------------ scelta delle sezioni
CUT = {1: 0.0, 2: 0.35, 3: 0.6, 4: 0.45, 5: 0.9}          # quanto costa tagliare: titolo principale, secondario, ricorrente, DeepSeek, confronto locale
CROSS = {1: 0.8, 2: 0.12, 3: 0.03, 4: 0.12, 5: 0.0}       # quanto costa tenere insieme


def _size_cost(n: int, low: int, high: int) -> float:
    if n < low:
        return 2.2 * (1 - n / low)
    return 4 * (n / high - 1) if n > high else 0.0


@lru_cache(maxsize=512)
def plan(text: str, start: int, size: str, extra: tuple[tuple[int, str], ...] = ()) -> tuple[tuple[int, int], ...]:
    """Sezioni (inizio, fine) da start alla fine del testo."""
    low, high = SIZES[size]
    marks = {t[0]: t[3] for t in titles(text) if t[0] > 0}
    marks.update({p: 4 for p, _ in extra if p > 0 and p not in marks})
    price: dict[int, float] = {}
    edges = [0, *sorted(marks), len(text)]                  # sempre da capo: finita una sezione, le altre restano dov'erano
    for a, b in zip(edges, edges[1:]):                      # tratti ancora troppo lunghi: i cambi di discorso migliori
        n = words(text[a:b])
        if n <= high:
            continue
        ss = sentences(text, a, b)
        size_to = [0]
        for x, y in ss:
            size_to.append(size_to[-1] + words(text[x:y]))
        ranked = sorted(zip(shifts(text, ss), range(1, len(ss))), key=lambda c: (-c[0], abs(size_to[c[1]] - n / 2)))
        cuts = {0, len(ss)}

        def add(x: int, y: int) -> bool:                    # il cambio migliore tra le frasi x e y, non troppo vicino a un altro taglio
            i = next((i for _, i in ranked if x < i < y and all(abs(size_to[i] - size_to[c]) >= low / 2 for c in cuts)), None)
            if i:
                cuts.add(i)
            return bool(i)
        for _ in range(round(2 * n / high)):
            add(0, len(ss))
        while any(size_to[y] - size_to[x] > high * 0.75 and add(x, y) for x, y in zip(sorted(cuts), sorted(cuts)[1:])):
            pass
        marks.update({ss[i][0]: 5 for i in cuts - {0, len(ss)}})
        price.update({ss[i][0]: CUT[5] - 0.15 * min(max(d, 0), 4) for d, i in ranked if i in cuts})       # un cambio netto costa meno
    at = [start, *sorted(p for p in marks if p > start), len(text)]
    count = [0]
    for a, b in zip(at, at[1:]):
        count.append(count[-1] + words(text[a:b]))
    best, back = [0.0] + [math.inf] * (len(at) - 1), [0] * len(at)
    for j in range(1, len(at)):
        crossed = 0.0
        for i in range(j - 1, -1, -1):
            n = count[j] - count[i]
            c = best[i] + _size_cost(n, low, high) + crossed + (price.get(at[j], CUT[marks[at[j]]]) if j < len(at) - 1 else 0)
            if c < best[j]:
                best[j], back[j] = c, i
            if i:
                crossed += CROSS[marks[at[i]]]
            if n > 3 * high:
                break
    out, j = [], len(at) - 1
    while j:
        out.append((at[back[j]], at[j]))
        j = back[j]
    return tuple((a, b) for a, b in reversed(out) if text[a:b].strip())


# ------------------------------------------------------------------ nome della sezione
def _plain(name: str, common: set[str]) -> str:
    """Un titolo in maiuscolo diventa leggibile; restano le sigle, che nel testo non compaiono mai in minuscolo, e i nomi propri."""
    if not _caps(re.sub(r"\b(?:e|o|di|da|del)\b", "", name)):
        return name
    def small(m) -> str:
        w = m[0]
        if w.lower() in common or w.lower() in _HANGING:
            return w.lower()
        return w.capitalize() if w.capitalize() in common else w if len(w) < 6 else w.lower()
    low = re.sub(r"\b" + _L + r"+\b", small, name)
    return low[:1].upper() + low[1:]


def name(text: str, a: int, b: int, extra: tuple[tuple[int, str], ...] = ()) -> str:
    """Di che cosa parla la sezione: i suoi titoli, preceduti dall'argomento a cui appartengono."""
    ts = titles(text)
    marks = sorted([(p, n, lv) for p, _, n, lv in ts] + [(p, n, 2) for p, n in extra if n and p not in {t[0] for t in ts}])
    common = set(re.findall(_L + "+", text))
    before = [m for m in marks if m[0] <= a]
    inside = [m for m in marks if a < m[0] < b and words(text[m[0]:b]) > 15]
    main = next((n for _, n, lv in reversed(before) if lv == 1), "")
    here = before[-1] if before else None
    top = min((lv for _, _, lv in inside), default=3)
    parts = list(dict.fromkeys(_plain(n, common) for n in ([here[1]] if here else []) + [n for _, n, lv in inside if lv == top]))
    if here and text[here[0]:a].strip():
        parts[0] += " (seguito)"
    parts = [p if len(p) < 70 else p[:60].rsplit(" ", 1)[0] + "…" for p in parts]
    label = ", ".join(parts[:3]) + (" e altro" if len(parts) > 3 else "")
    main = _plain(main, common)
    return f"{main} · {label}" if main and here[2] > 1 and main != parts[0] else label
