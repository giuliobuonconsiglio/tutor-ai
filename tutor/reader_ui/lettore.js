// Lettore delle sbobine: pagine del PDF (pdf.js) o testo del capitolo, con due segni, «importante» e «non chiesto».
// Un segno è un tratto di caratteri di una pagina (o del testo). A ogni modifica l'app riceve l'elenco completo: se due
// modifiche arrivano insieme non se ne perde nessuna.
import * as pdfjs from "./pdf.js";
pdfjs.GlobalWorkerOptions.workerSrc = new URL("pdfworker.js", import.meta.url).href;

const $ = (id) => document.getElementById(id), main = $("fogli");
const me = Math.random().toString(36).slice(2, 9);
let args = null, sheets = [], marks = [], history = [], tool = "leggi", scale = 1, fit = true, seq = 0, sent = "", loading = 0, shown = "";
let docs = { url: "", doc: null };

// ---------------------------------------------------------------- dialogo con l'app (protocollo dei componenti di Streamlit)
const post = (type, data) => parent.postMessage({ isStreamlitMessage: true, type, ...data }, "*");
const resize = () => {
    let h = 820;
    try { h = Math.max(480, parent.innerHeight - 150); } catch { /* altra origine: misura fissa */ }
    post("streamlit:setFrameHeight", { height: h });
};
addEventListener("message", (e) => {
    if (e.source !== parent || e.data?.type !== "streamlit:render") return;
    document.documentElement.classList.toggle("scuro", e.data.theme?.base === "dark");
    render(e.data.args);
});

function send(more = {}) {
    sent = `${me}-${++seq}`;
    post("streamlit:setComponentValue", { value: { cid: args.cid, seq: sent, marks, ...more }, dataType: "json" });
}

function render(a) {
    const view = `${a.cid}|${a.file || "testo"}|${a.pagine.join()}`;
    const other = !args || view !== shown;
    args = a;
    if (!other && sent && a.ack !== sent) return;          // l'app non ha ancora visto l'ultima modifica: valgono i segni di qui
    marks = a.segni.map(({ id, kind, page, start, stop, text, at }) => ({ id, kind, page, start, stop, text, at }));
    if (other) {
        shown = view;
        history = [];
        sent = "";
        open();
    } else paintAll();
    night();
    buttons();
    step();
}

// ---------------------------------------------------------------- fogli
const norm = (t) => {                                       // solo lettere e numeri, come reader.norm
    const out = [], where = [];
    let i = 0;
    for (const ch of t) {
        for (const c of ch.normalize("NFKD").toLowerCase()) if (/[\p{L}\p{N}]/u.test(c)) { out.push(c); where.push(i); }
        i += ch.length;
    }
    return { s: out, where, t: out.join("") };
};

class Sheet {
    constructor(page) {
        this.page = page;
        this.items = [];                                    // {el, node, start, len}
        this.raw = "";
        this.breaks = new Set();                            // dove finisce una riga senza spazio
        this.el = document.createElement("section");
        this.el.className = "foglio";
        this.over = document.createElement("div");
        this.over.className = "segni";
        this.try = document.createElement("div");
        this.try.className = "prova";
        this.miss = document.createElement("div");          // punti mancati al checkpoint
        this.miss.className = "segni";
        this.el.append(this.over, this.miss, this.try);
        this.el.sheet = this;
    }
    rects(a, b) {
        const box = this.el.getBoundingClientRect(), out = [];
        for (const it of this.items) {
            const s = Math.max(a, it.start), e = Math.min(b, it.start + it.len);
            if (s >= e || !it.node) continue;
            const r = document.createRange();
            r.setStart(it.node, s - it.start);
            r.setEnd(it.node, e - it.start);
            for (const q of r.getClientRects()) if (q.width > 0.5) {
                const n = { l: q.left - box.left, t: q.top - box.top, r: q.right - box.left, b: q.bottom - box.top }, p = out.at(-1);
                if (p && Math.abs(p.t - n.t) < (n.b - n.t) * 0.4 && Math.abs(p.b - n.b) < (n.b - n.t) * 0.4 && n.l - p.r < (n.b - n.t) && n.l >= p.l) {
                    p.r = Math.max(p.r, n.r); p.t = Math.min(p.t, n.t); p.b = Math.max(p.b, n.b);        // stessa riga: un tratto solo
                } else out.push(n);
            }
        }
        return out;
    }
    draw(into, list) {
        into.replaceChildren(...list.flatMap(({ start, stop, kind }) => this.rects(start, stop).map((q) => {
            const d = document.createElement("div");
            d.className = kind;
            d.style.cssText = `left:${q.l}px;top:${q.t}px;width:${q.r - q.l}px;height:${q.b - q.t}px`;
            return d;
        })));
    }
    paint() {
        if (this.items.length) {
            this.draw(this.over, here(this));
            this.draw(this.miss, lost(this));
        }
        cover(this);
        if (goal?.s === this) reach();
    }
    at(x, y) {                                              // carattere più vicino al punto
        let best = null, dist = Infinity;
        for (const it of this.items) {
            if (!it.node || !it.len) continue;
            const q = it.el.getBoundingClientRect();
            const dy = y < q.top ? q.top - y : y > q.bottom ? y - q.bottom : 0, dx = x < q.left ? q.left - x : x > q.right ? x - q.right : 0;
            const d = dy * 4 + dx;
            if (d < dist) { dist = d; best = it; }
        }
        if (!best) return null;
        let lo = 0, hi = best.len;
        const r = document.createRange();
        while (lo < hi) {
            const mid = (lo + hi) >> 1;
            r.setStart(best.node, mid);
            r.setEnd(best.node, mid + 1);
            const q = r.getClientRects()[0] || r.getBoundingClientRect();
            if (q.bottom <= y || (q.top <= y && (q.left + q.right) / 2 < x)) lo = mid + 1; else hi = mid;
        }
        return { pos: best.start + lo, dist };
    }
    words(a, b) {                                           // allarga alle parole intere, senza spazi ai bordi
        const w = /[\p{L}\p{N}]/u;
        const joined = (i) => i > 0 && i < this.raw.length && !this.breaks.has(i) && w.test(this.raw[i - 1]) && w.test(this.raw[i]);
        while (joined(a)) a--;
        while (joined(b)) b++;
        while (a < b && /\s/.test(this.raw[a])) a++;
        while (b > a && /\s/.test(this.raw[b - 1])) b--;
        return [a, b];
    }
}

function fill(sheet, texts) {                               // testi di una pagina, nell'ordine del PDF
    let pos = 0;
    sheet.parts = texts.map(({ str, eol }) => { const p = { start: pos, len: str.length, eol }; pos += str.length; return p; });
    sheet.raw = texts.map((t) => t.str).join("");
    sheet.breaks = new Set(sheet.parts.filter((p) => p.eol).map((p) => p.start + p.len));
}
const quote = (sheet, a, b) => {                            // testo di un tratto, con uno spazio a ogni a capo
    let out = "";
    for (let i = a; i < b; i++) out += (i > a && sheet.breaks.has(i) ? " " : "") + sheet.raw[i];
    return out;
};

async function open() {
    const turn = ++loading;
    placed = false;
    for (const s of sheets) s.close?.();
    sheets = [];
    if (!args.file) return openText();
    main.innerHTML = '<p class="vuota">Apro il PDF…</p>';
    try {
        if (docs.url !== args.file) {
            docs.doc?.destroy?.();
            docs = { url: args.file, doc: null };
            docs.doc = await pdfjs.getDocument({ url: args.file, wasmUrl: new URL("wasm/", import.meta.url).href, isEvalSupported: false }).promise;
        }
        const list = [];
        for (const n of args.pagine.filter((n) => n <= docs.doc.numPages)) {
            const p = await docs.doc.getPage(n);
            if (turn !== loading) return;
            const s = new Sheet(n);
            s.pdf = p;
            const tag = document.createElement("div");
            tag.className = "numero";
            const b = document.createElement("button");
            b.textContent = "Tutta la pagina";
            b.onclick = () => apply([[s, 0, s.raw.length]]);
            tag.append(b, `p. ${n}`);
            s.el.append(tag);
            list.push(s);
        }
        sheets = list;
        main.replaceChildren(...sheets.map((s) => s.el), foot);
        layout();
        restore();
        for (const s of sheets) {                           // il testo di tutte le pagine serve per ritrovare i segni fatti nella vista «Testo»
            await textOf(s);
            if (turn !== loading) return;
        }
        paintAll();
        step();
        if (sheets.length && !sheets.some((s) => s.raw.trim())) say("Queste pagine sono scansioni: per segnarle passa alla vista «Testo».", 7000);
    } catch (e) {
        if (turn !== loading) return;
        docs = { url: "", doc: null };
        const p = document.createElement("p");
        p.className = "vuota";
        p.textContent = `Non riesco ad aprire il PDF (${e.message}). Intanto puoi usare la vista «Testo».`;
        main.replaceChildren(p);
    }
}

function textOf(s) {
    return s.content ??= s.pdf.getTextContent().then((c) => {
        fill(s, c.items.filter((i) => i.str !== undefined).map((i) => ({ str: i.str, eol: i.hasEOL })));
        return c;
    });
}

// Riunisce le righe spezzate a metà frase dal PDF. Ogni a capo resta un carattere, che sullo schermo diventa uno spazio: le posizioni non cambiano.
function paragraphs(text) {
    const out = [];
    let long = false;
    for (const l of text.split("\n")) {
        const p = out.at(-1), t = l.trim();
        if (p?.trim() && t && !/^[|#•▪●○\-–*]|^\d+[.)]\s/.test(t) && !p.startsWith("|") && (/^\p{Ll}/u.test(t) || (long && !/[.:;!?]\s*$/.test(p)))) out[out.length - 1] += "\n" + l;
        else out.push(l);
        long = t.length > 60;
    }
    return out;
}

function openText() {
    const s = new Sheet(null);
    s.el.classList.add("testo");
    s.raw = args.testo;
    let pos = 0;
    for (const text of paragraphs(args.testo)) {
        const d = document.createElement("div");
        d.className = text.startsWith("|") ? "riga tabella" : "riga";
        d.textContent = text;
        s.el.append(d);
        s.items.push({ el: d, node: d.firstChild, start: pos, len: text.length });
        pos += text.length + 1;
    }
    sheets = [s];
    main.replaceChildren(s.el, foot);
    layout();
    restore();
    step();
}

// ---------------------------------------------------------------- disegno: solo le pagine vicine a quella che si guarda
const seen = new IntersectionObserver((es) => es.forEach((e) => { e.target.sheet.near = e.isIntersecting; e.isIntersecting ? show(e.target.sheet) : hide(e.target.sheet); }), { root: main, rootMargin: "900px 0px" });

function layout() {
    seen.disconnect();
    const room = main.clientWidth - (innerWidth <= 700 ? 16 : 28);
    for (const s of sheets) {
        if (!s.pdf) {
            s.el.style.fontSize = `${(17 * (fit ? 1 : scale)).toFixed(1)}px`;
            s.paint();
            continue;
        }
        const base = s.pdf.getViewport({ scale: 1 });
        s.scale = fit ? Math.min(room, 1100) / base.width : scale * 1.3333;
        const v = s.pdf.getViewport({ scale: s.scale });
        s.el.style.width = `${v.width}px`;
        s.el.style.height = `${v.height}px`;
        s.el.style.setProperty("--total-scale-factor", s.scale);
        s.el.style.setProperty("--scale-factor", s.scale);
        hide(s);
        seen.observe(s.el);
    }
    if (fit) scale = sheets[0]?.pdf ? sheets[0].scale / 1.3333 : 1;
    $("zoom").textContent = `${Math.round(scale * 100)}%`;
}

async function show(s) {
    if (s.canvas) return;
    const mine = s.canvas = document.createElement("canvas"), v = s.pdf.getViewport({ scale: s.scale });
    const dpr = Math.min(devicePixelRatio || 1, 2, Math.sqrt(16e6 / (v.width * v.height)));
    mine.width = Math.floor(v.width * dpr);
    mine.height = Math.floor(v.height * dpr);
    s.task = s.pdf.render({ canvas: mine, viewport: v, recordImages: true, transform: [mine.width / v.width, 0, 0, mine.height / v.height, 0, 0] });
    s.el.prepend(mine);
    try {
        const content = await textOf(s);
        if (s.canvas !== mine) return;
        const layer = document.createElement("div");
        layer.className = "strato";
        s.layer = layer;
        s.el.append(layer);
        const tl = new pdfjs.TextLayer({ textContentSource: content, container: layer, viewport: v });
        await tl.render();
        if (s.canvas !== mine) return;
        s.items = tl.textDivs.map((el, i) => ({ el, node: el.firstChild, start: s.parts[i].start, len: s.parts[i].len }));
        s.paint();
        await s.task.promise;
        if (s.canvas === mine) pictures(s);
    } catch (e) {
        if (e?.name !== "RenderingCancelledException") console.error(e);
    }
}

// Pagine scure: lettore.css inverte i colori della pagina; sopra le figure va un ritaglio con i colori veri.
let dark = true;                                            // la scelta fatta con la luna: conta solo con il tema scuro
try { dark = localStorage.getItem("lettore:pagine") !== "bianche"; } catch { /* memoria non disponibile */ }
const isNight = () => dark && !!args?.file && document.documentElement.classList.contains("scuro");
function night() {
    document.documentElement.classList.toggle("notte", isNight());
    $("luna").hidden = !args?.file || !document.documentElement.classList.contains("scuro");
    $("luna").setAttribute("aria-pressed", dark);
    if (isNight()) for (const s of sheets) if (s.canvas) s.task.promise.then(() => pictures(s), () => {});
}
function pictures(s) {
    const c = s.canvas, at = s.pdf.imageCoordinates;
    if (!isNight() || s.pics || !c || !at) return;
    const boxes = [];
    for (let i = 0; i + 5 < at.length; i += 6) {            // tre vertici per figura, da 0 a 1; il quarto si ricava
        const [ax, ay, bx, by, cx, cy] = at.slice(i, i + 6), xs = [ax, bx, cx, bx + cx - ax], ys = [ay, by, cy, by + cy - ay], lim = (n) => Math.min(1, Math.max(0, n));
        const l = lim(Math.min(...xs)), t = lim(Math.min(...ys)), w = lim(Math.max(...xs)) - l, h = lim(Math.max(...ys)) - t;
        if (w * c.width >= 2 && h * c.height >= 2) boxes.push({ l, t, w, h });
    }
    s.pics = [];
    if (boxes.reduce((n, b) => n + b.w * b.h, 0) > 0.75) return;         // una scansione: la figura è la pagina intera
    for (const { l, t, w, h } of boxes) {
        const d = document.createElement("canvas"), x = Math.round(l * c.width), y = Math.round(t * c.height);
        d.className = "figura";
        d.width = Math.max(1, Math.round(w * c.width));
        d.height = Math.max(1, Math.round(h * c.height));
        d.getContext("2d").drawImage(c, x, y, d.width, d.height, 0, 0, d.width, d.height);
        d.style.cssText = `left:${x / c.width * 100}%;top:${y / c.height * 100}%;width:${d.width / c.width * 100}%;height:${d.height / c.height * 100}%`;
        s.pics.push(d);
    }
    c.after(...s.pics);
}

function hide(s) {
    if (!s.canvas) return;
    s.task?.cancel();
    s.canvas.width = 0;                                     // libera subito la memoria (Safari)
    s.canvas.remove();
    s.layer?.remove();
    for (const c of s.pics ?? []) { c.width = 0; c.remove(); }
    s.canvas = s.layer = s.pics = null;
    s.items = [];
    s.over.replaceChildren();
    s.miss.replaceChildren();
}

// ---------------------------------------------------------------- segni
// Tratti da colorare su un foglio: i suoi e quelli fatti nell'altra vista (sul testo se siamo sul PDF e viceversa).
function here(s) {
    if (s.page !== null) return [...marks.filter((m) => m.page === s.page), ...ghosts(s)].sort((a, b) => a.at - b.at);
    const own = marks.filter((m) => m.page === null && s.raw.slice(m.start, m.stop) === m.text), have = new Set(own);
    const far = args.nel_testo.flatMap((x) => {             // dal PDF, o fatti prima di una modifica al testo: li ha ritrovati l'app
        const m = marks.find((m) => m.id === x.id);
        return m && !have.has(m) ? [{ ...m, start: codeUnit(x.start), stop: codeUnit(x.end), far: true }] : [];
    });
    return [...own, ...far].sort((a, b) => a.at - b.at);
}

// Python conta i caratteri, JavaScript le unità UTF-16: cambiano solo se il testo ha emoji o simboli rari.
let units = null;
function codeUnit(i) {
    if (units?.t !== args.testo) {
        units = { t: args.testo, map: null };
        if (/[\ud800-\udbff]/.test(args.testo)) { units.map = [0]; for (const c of args.testo) units.map.push(units.map.at(-1) + c.length); }
    }
    return units.map ? units.map[i] ?? args.testo.length : i;
}

let whole = null;
function gather() {                                         // testo di tutte le pagine di seguito, quando c'è
    if (sheets.some((x) => !x.parts)) return false;
    if (whole?.sheets !== sheets) {
        whole = { sheets, t: "", from: [] };
        for (const x of sheets) { x.n = norm(x.raw); whole.from.push(whole.t.length); whole.t += x.n.t; }
    }
    return true;
}
function nearest(q, start) {                                // dove sta q nelle pagine: start è la posizione nel testo del capitolo
    let i = whole.t.indexOf(q), best = -1;
    const want = start / Math.max(1, args.lunghezza) * whole.t.length;
    while (i >= 0) { if (best < 0 || Math.abs(i - want) < Math.abs(best - want)) best = i; i = whole.t.indexOf(q, i + 1); }
    return best;
}
function onSheet(s, text, start) {                          // tratti del foglio che corrispondono a un passaggio del capitolo
    const q = norm(text).t, from = whole.from[sheets.indexOf(s)], best = q ? nearest(q, start) : -1;
    return (best >= 0 ? [[best, best + q.length]] : pieces(q)).flatMap(([x, y]) => {
        const a = Math.max(x - from, 0), b = Math.min(y - from, s.n.t.length);
        return a < b ? [{ start: s.n.where[a], stop: s.n.where[b - 1] + 1 }] : [];
    });
}
function ghosts(s) {
    const texts = marks.filter((m) => m.page === null);
    if (!texts.length || !gather()) return [];
    return texts.flatMap((m) => onSheet(s, m.text, m.start).map((x) => ({ id: m.id, kind: m.kind, ...x, far: true, at: m.at })));
}
function pieces(q) {
    const out = [];
    for (let k = 0; k + 24 <= q.length; k += 12) {
        const i = whole.t.indexOf(q.slice(k, k + 24));
        if (i < 0) continue;
        const p = out.at(-1);
        if (p && i >= p[0] && i - p[1] < 40) p[1] = Math.max(p[1], i + 24); else out.push([i, i + 24]);
    }
    return out;
}

// ---------------------------------------------------------------- checkpoint: la sezione da leggere, il resto coperto
const foot = document.createElement("div");                 // dopo l'ultimo foglio, quando la sezione arriva in fondo
let goal = null, gone = "";
const ck = () => args?.checkpoint;

function lost(s) {                                          // punti mancati da evidenziare su questo foglio
    const c = ck();
    if (!c?.punti.length || (s.pdf && !gather())) return [];
    return c.punti.flatMap((p) => (s.pdf ? onSheet(s, p.text, p.start) : [{ start: codeUnit(p.start), stop: codeUnit(p.end) }])
        .map((x) => ({ ...x, kind: c.vai?.id === p.id ? "mancato qui" : "mancato", id: p.id })));
}

const closed = (t, i) => { while (i < t.length && /[.,;:!?)\]»”"']/.test(t[i])) i++; return i; };       // la punteggiatura resta con la frase
function edge() {                                           // dove finisce la sezione: {k: foglio, pos: carattere}
    const c = ck();
    if (!c || c.ultima || !sheets.length) return null;
    if (!sheets[0].pdf) return { k: 0, pos: codeUnit(c.fine) };
    if (!gather()) return null;
    if (c.at?.whole !== whole) {
        let i = -1;
        for (const n of [60, 40, 24]) {
            if (i < 0 && c.prima.length >= n) { i = nearest(c.prima.slice(-n), c.fine); if (i >= 0) i += n; }
            if (i < 0 && c.dopo.length >= n) i = nearest(c.dopo.slice(0, n), c.fine);
        }
        const from = whole.from.findLastIndex((x) => x < i), s = sheets[from];
        c.at = i > 0 ? { whole, k: from, pos: closed(s.raw, s.n.where[i - whole.from[from] - 1] + 1) }
            : { whole, k: Math.min(sheets.length - 1, Math.floor(c.fine / args.lunghezza * sheets.length)), pos: null };       // scansione: si va a pagine intere
    }
    return c.at;
}

function sill() {                                           // la soglia, con il pulsante per ripetere
    const c = ck(), d = document.createElement("div"), b = document.createElement("button");
    d.className = "soglia";
    b.className = "pieno";
    b.textContent = c.fase === "rivedi" ? next() : "Copri il testo e ripeti";
    b.onclick = go;
    d.append(c.di ? `Fine della sezione ${c.n} di ${c.di}${c.titolo ? `: ${c.titolo}` : ""}` : "", b);
    return d;
}
const next = () => (ck().ultima ? "Continua" : "Sezione successiva");
const go = () => { const c = ck(); if (c && c.fase !== "finito") send({ fai: c.fase === "rivedi" ? "avanti" : "ripeti" }); };

function cover(s) {
    for (const d of s.el.querySelectorAll(":scope > .coperta, :scope > .soglia")) d.remove();
    const e = edge(), k = sheets.indexOf(s);
    if (!e || k < e.k) return;
    const put = (top, left, width, height, kind = "") => {
        const d = document.createElement("div");
        d.className = `coperta ${kind}`;
        d.style.cssText = `top:${top}px;left:${left};width:${width};height:${height}`;
        s.el.append(d);
    };
    const place = (top) => { const d = sill(); d.style.top = `${top}px`; s.el.append(d); };
    if (k > e.k) {
        put(0, 0, "100%", "100%");
        if (k === e.k + 1 && sheets[e.k].low) place(0);
        return;
    }
    if (e.pos === null) { s.low = true; return; }
    if (!s.items.length) return;
    const line = s.rects(Math.max(0, e.pos - 1), e.pos)[0], rest = s.rects(e.pos, s.raw.length), h = s.el.clientHeight;
    const mid = line ? (line.t + line.b) / 2 : 0, under = rest.filter((q) => q.t >= mid - 1), wide = (l) => l.reduce((n, q) => n + q.r - q.l, 0);
    const was = s.low, read = s.rects(0, e.pos).some((q) => line && q.t > line.b && q.t < h * 0.93);        // sezione anche più in basso: un'altra colonna
    if (!read && wide(under) >= wide(rest) * 0.9) {     // il resto sta tutto sotto: una coperta sola
        const top = under.length ? Math.max(Math.min(...under.map((q) => q.t)) - 2, line ? line.b : 0) : h;
        s.low = h - top < 70;
        if (top < h) put(top, 0, "100%", `${h - top}px`);
        if (!s.low) place(top);
    } else {                                                // due colonne, o testo in ordine sparso: riga per riga
        for (const q of rest) put(q.t - 1, `${q.l - 2}px`, `${q.r - q.l + 4}px`, `${q.b - q.t + 2}px`, "riga-sola");
        s.low = true;
    }
    if (s.low !== was && sheets[k + 1]) cover(sheets[k + 1]);
}

function step() {                                           // pulsante in alto, soglia in fondo, salto al punto da rileggere
    const c = ck(), b = $("passo"), review = c?.fase === "rivedi";
    b.hidden = c?.fase !== "leggi";
    if (!b.hidden) b.textContent = `Ripeti · ${c.n} di ${c.di}`;
    b.title = c?.titolo ?? "";
    document.querySelector('[data-tool="mancato"]').hidden = !review;
    if (!review && tool === "mancato") pick("leggi");
    const e = edge(), last = c && c.fase !== "finito" && (c.ultima || (e && e.k === sheets.length - 1 && sheets[e.k].low));
    foot.replaceChildren(...(last ? [sill()] : []));
    const id = c?.vai && `${args.cid}:${c.vai.volta}`;
    if (!id || id === gone || !sheets.length || (sheets[0].pdf && !gather())) return;
    gone = id;
    for (const s of sheets) {
        const x = lost(s).find((x) => x.id === c.vai.id);
        if (x) { goal = { s, pos: x.start }; reach(); break; }
    }
    if (c.vai.scorri) try { frameElement.scrollIntoView({ block: "start", behavior: "smooth" }); } catch { /* altra origine */ }
}
function reach() {                                          // se la pagina non è ancora disegnata ci si arriva in due tempi
    const { s, pos } = goal, box = main.getBoundingClientRect();
    if (s.items.length) {
        goal = null;
        const q = s.rects(pos, pos + 1)[0];
        if (q) main.scrollTop += s.el.getBoundingClientRect().top + q.t - box.top - 140;
    } else main.scrollTop += s.el.getBoundingClientRect().top - box.top - 20;
}

const paintAll = () => sheets.forEach((s) => s.paint());

function apply(parts) {                                     // [[foglio, inizio, fine], …]
    parts = parts.map(([s, a, b]) => [s, ...s.words(a, b)]).filter(([, a, b]) => a < b);
    if (!parts.length) return;
    if (tool === "mancato") return send({ fai: "mancato", testi: parts.map(([s, a, b]) => quote(s, a, b)) });
    let next = marks, at = Date.now();
    for (const [s, a, b] of parts) {
        const far = new Set(here(s).filter((m) => m.far && m.start < b && m.stop > a).map((m) => m.id));
        next = next.flatMap((m) => {
            if (tool === "togli" && far.has(m.id)) return [];
            if (m.page !== s.page || m.stop <= a || m.start >= b) return [m];
            return [[m.start, a], [b, m.stop]].flatMap(([x, y], i) => {              // resta ciò che sporge
                if (x >= y) return [];
                [x, y] = trim(s, x, y);
                return x < y ? [{ ...m, id: i ? newId() : m.id, start: x, stop: y, text: quote(s, x, y) }] : [];
            });
        });
        if (tool !== "togli") next = [...next, { id: newId(), kind: tool, page: s.page, start: a, stop: b, text: quote(s, a, b), at: at++ }];
    }
    change(next);
}
const trim = (s, a, b) => { while (a < b && !/[\p{L}\p{N}]/u.test(s.raw[a])) a++; while (b > a && /\s/.test(s.raw[b - 1])) b--; return [a, b]; };
const newId = () => crypto.randomUUID?.() || `${me}${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;

function change(next) {
    if (next.length === marks.length && next.every((m, i) => m === marks[i])) return;
    history.push(marks);
    marks = next;
    paintAll();
    buttons();
    send();
}
function undo() {
    if (!history.length) return;
    marks = history.pop();
    paintAll();
    buttons();
    send();
}

// ---------------------------------------------------------------- trascinamento
let drag = null;
const near = (x, y) => {                                    // foglio e carattere sotto il puntatore, o il più vicino
    let best = null, dist = Infinity;
    for (const s of sheets) {
        if (!s.items.length) continue;
        const q = s.el.getBoundingClientRect(), d = y < q.top ? q.top - y : y > q.bottom ? y - q.bottom : 0;
        if (d < dist) { dist = d; best = s; }
    }
    const p = best?.at(x, y);
    return p ? { s: best, ...p } : null;
};
const span = () => {
    let a = drag.from, b = drag.to;
    const i = sheets.indexOf(a.s), j = sheets.indexOf(b.s);
    if (i > j || (i === j && a.pos > b.pos)) [a, b] = [b, a];
    const x = sheets.indexOf(a.s), y = sheets.indexOf(b.s);
    return sheets.slice(x, y + 1).map((s, k) => [s, k ? 0 : a.pos, s === b.s ? b.pos : s.raw.length]);
};
function preview() {
    const parts = new Map(span().map(([s, a, b]) => [s, [a, b]]));
    for (const s of sheets) {
        const p = parts.get(s);
        s.draw(s.try, p && p[0] < p[1] ? [{ start: p[0], stop: p[1], kind: tool }] : []);
    }
}
main.addEventListener("pointerdown", (e) => {
    if (tool === "leggi" || e.button || e.target.closest("button, .coperta, .soglia")) return;
    const q = main.getBoundingClientRect();
    if (e.clientX > q.left + main.clientWidth || e.clientY > q.top + main.clientHeight) return;        // barra di scorrimento
    const p = near(e.clientX, e.clientY);
    if (!p) return;
    e.preventDefault();
    getSelection().removeAllRanges();
    main.setPointerCapture(e.pointerId);
    drag = { from: p, to: p, x: e.clientX, y: e.clientY, moved: false, id: e.pointerId };
    tick();
});
main.addEventListener("pointermove", (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    drag.moved ||= Math.hypot(e.clientX - drag.x, e.clientY - drag.y) > 4;
    [drag.cx, drag.cy, drag.dirty] = [e.clientX, e.clientY, true];
});
function tick() {                                           // un disegno per fotogramma; vicino ai bordi la pagina scorre
    if (!drag) return;
    const q = main.getBoundingClientRect();
    if (drag.moved) {
        let low = q.bottom;                                 // il lettore può continuare sotto il bordo della finestra
        try { low = Math.min(low, parent.innerHeight - frameElement.getBoundingClientRect().top); } catch { /* altra origine */ }
        const v = drag.cy < q.top + 30 ? drag.cy - q.top - 30 : drag.cy > low - 30 ? drag.cy - low + 30 : 0;
        if (v) { main.scrollTop += v / 3; drag.dirty = true; }
        if (drag.dirty) {
            drag.to = near(drag.cx, drag.cy) || drag.to;
            preview();
            drag.dirty = false;
        }
    }
    requestAnimationFrame(tick);
}
function stop(e, ok) {
    if (!drag || e.pointerId !== drag.id) return;
    const d = drag;
    if (d.moved) d.to = near(e.clientX, e.clientY) || d.to;
    const parts = span();
    drag = null;
    sheets.forEach((s) => s.try.replaceChildren());
    if (!ok) return;
    if (d.moved) return apply(parts);
    if (d.from.dist > 6) return;
    if (tool === "mancato") return say("Trascina sulla frase che avevi dimenticato.");
    const hit = here(d.from.s).findLast((m) => m.start <= d.from.pos && d.from.pos <= m.stop);          // clic su un segno
    if (!hit) say(tool === "togli" ? "Qui non c'è nessun segno." : "Trascina sulla frase da segnare.");
    else if (tool === "togli") change(marks.filter((m) => m.id !== hit.id));
    else if (hit.kind !== tool) change(marks.map((m) => (m.id === hit.id ? { ...m, kind: tool } : m)));
}
main.addEventListener("pointerup", (e) => stop(e, true));
main.addEventListener("pointercancel", (e) => stop(e, false));

// ---------------------------------------------------------------- barra
function pick(name) {
    tool = document.body.dataset.tool = name;
    for (const b of document.querySelectorAll("[data-tool]:not(body)")) b.setAttribute("aria-pressed", b.dataset.tool === name);
}
function buttons() { $("annulla").disabled = !history.length; }
let timer = 0;
function say(text, ms = 2600) {
    $("avviso").textContent = text;
    $("avviso").classList.add("on");
    clearTimeout(timer);
    timer = setTimeout(() => $("avviso").classList.remove("on"), ms);
}
function zoom(f) {
    const k = main.scrollTop / Math.max(1, main.scrollHeight);
    if (f) { fit = false; scale = Math.min(4, Math.max(0.4, scale * f)); } else fit = true;
    layout();
    main.scrollTop = k * main.scrollHeight;
}
$("strumenti").onclick = (e) => { const b = e.target.closest("button"); if (b) pick(b.dataset.tool); };
$("annulla").onclick = undo;
$("passo").onclick = go;
$("piu").onclick = () => zoom(1.2);
$("meno").onclick = () => zoom(1 / 1.2);
$("zoom").onclick = () => zoom(0);
$("luna").onclick = () => {
    dark = !dark;
    try { localStorage.setItem("lettore:pagine", dark ? "scure" : "bianche"); } catch { /* idem */ }
    night();
};
addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z") { e.preventDefault(); return undo(); }
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const t = { 1: "importante", 2: "non_chiesto", 3: "togli", Escape: "leggi" }[e.key];
    if (t) pick(t);
    else if (e.key === "4" && ck()?.fase === "rivedi") pick("mancato");
});

// posizione di lettura: si riprende da dove si era, capitolo per capitolo
let placed = false;                                         // finché il capitolo non è al suo posto, gli scorrimenti non sono di chi legge
const place = () => `lettore:${args.cid}:${args.file ? "pdf" : "testo"}`;
function restore() {
    let k = 0;
    try { k = +localStorage.getItem(place()) || 0; } catch { /* memoria non disponibile */ }
    main.scrollTop = k * main.scrollHeight;
    placed = true;
    where();
}
function where() {
    const top = main.getBoundingClientRect().top + 120, i = sheets.findLastIndex((s) => s.el.getBoundingClientRect().top <= top);
    $("dove").textContent = sheets[0]?.pdf ? `${Math.max(i, 0) + 1} di ${sheets.length}` : "";
}
let wait = 0;
main.addEventListener("scroll", () => {
    if (!placed) return;
    where();
    const key = place(), k = (main.scrollTop / Math.max(1, main.scrollHeight)).toFixed(5);        // adesso: tra un attimo il capitolo può essere un altro
    clearTimeout(wait);
    wait = setTimeout(() => { try { localStorage.setItem(key, k); } catch { /* idem */ } }, 250);
}, { passive: true });

let width = 0;
new ResizeObserver(() => {
    if (Math.abs(main.clientWidth - width) < 2) return;
    width = main.clientWidth;
    if (sheets.length) fit ? zoom(0) : paintAll();
}).observe(main);
addEventListener("resize", () => paintAll());
try { parent.addEventListener("resize", resize); } catch { /* altra origine */ }

pick("leggi");
post("streamlit:componentReady", { apiVersion: 1 });
resize();
