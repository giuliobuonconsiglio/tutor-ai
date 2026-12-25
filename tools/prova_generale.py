"""Prova generale: una ripetizione e una simulazione d'orale complete nell'interfaccia vera, con Whisper, DeepSeek e voce veri.
Il microfono è finto: riceve frasi della sbobina lette dalle voci dell'app. Il browser è nascosto e muto.
Uso: python tools/prova_generale.py PROGRAMMA DATI ESITO PYTHON_DEL_TUTOR [chrome]     (serve playwright; costa pochi centesimi)
DATI deve essere una COPIA della cartella data: la prova registra ripassi e simulazioni. PARTI=pagine,ripeti,orale sceglie che cosa provare."""
import base64
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import traceback
from pathlib import Path
from playwright.sync_api import sync_playwright

PROG, DATA, OUT, PY = (Path(a) for a in sys.argv[1:5])
CHANNEL = sys.argv[5] if len(sys.argv) > 5 else None
OUT.mkdir(parents=True, exist_ok=True)
if DATA.resolve() == (PROG / "data").resolve():
    raise SystemExit("Serve una copia dei dati, non quelli veri.")
env = dict(os.environ, TUTOR_DATA_DIR=str(DATA), TUTOR_LOG=str(OUT / "server.log"))
env.pop("TUTOR_HOME", None)
T0 = time.time()


def log(*a):
    print(f"[{time.time() - T0:6.1f}s]", *a, flush=True)


def db(q, *a):
    c = sqlite3.connect(f"file:{DATA / 'tutor.db'}?mode=ro", uri=True)
    try:
        return c.execute(q, a).fetchall()
    finally:
        c.close()


def speech(text: str) -> str:
    """wav della risposta dello studente, in base64"""
    code = ("import sys;sys.path.insert(0,sys.argv[1]);from tutor import voce;v=[x for x in voce.available() if x!='no'];"
            "p=voce.read([sys.stdin.read()],'sara' if 'sara' in v else v[0],170);print('FILE',p)")
    r = subprocess.run([str(PY), "-c", code, str(PROG)], input=text, env=env, capture_output=True, text=True)
    m = re.search(r"FILE (.+\.wav)", r.stdout)
    if not m:
        raise RuntimeError("sintesi: " + r.stdout + r.stderr[-800:])
    return base64.b64encode(Path(m[1]).read_bytes()).decode()


def sentences(text: str, a: int, words: int) -> str:
    t = re.sub(r"[#*_|`>]", " ", text)
    s = re.split(r"(?<=[.;:])\s+", re.sub(r"\s+", " ", t).strip())
    out, n = [], 0
    for x in s[a:]:
        out.append(x)
        n += len(x.split())
        if n >= words:
            break
    return " ".join(" ".join(out).split()[:words + 40])


MIC = """
window.__wav = null; window.__played = [];
navigator.mediaDevices.getUserMedia = async () => {
  const ctx = new AudioContext(), dest = ctx.createMediaStreamDestination();
  const raw = Uint8Array.from(atob(window.__wav), c => c.charCodeAt(0));
  const buf = await ctx.decodeAudioData(raw.buffer);
  const src = ctx.createBufferSource(); src.buffer = buf; src.connect(dest);
  src.start(ctx.currentTime + 0.3); window.__dur = buf.duration; src.onended = () => { window.__done = true; };
  return dest.stream;
};
document.addEventListener('playing', e => window.__played.push([e.target.currentSrc.slice(-40), e.target.duration, Date.now()]), true);
"""


class App:
    def __init__(self, pg):
        self.pg, self.shots = pg, 0

    def idle(self, timeout=300):
        """aspetta che Streamlit abbia finito di eseguire la pagina"""
        end, calm = time.time() + timeout, 0
        while time.time() < end:
            busy = self.pg.locator('[data-testid="stStatusWidget"], [data-testid="stSpinner"]').count()
            state = self.pg.locator('[data-testid="stApp"]').get_attribute("data-test-script-state")
            calm = 0 if busy or state in ("running", "rerunRequested") else calm + 1
            if calm >= 5:
                self.check()
                return
            time.sleep(0.25)
        raise TimeoutError("pagina ancora occupata")

    def check(self):
        for e in self.pg.locator('[data-testid="stException"]').all():
            self.photo("eccezione")
            log("!! ECCEZIONE:", e.inner_text()[:1500])
            raise RuntimeError("eccezione nella pagina")
        for e in self.pg.locator('[data-testid="stAlertContentError"]').all():
            if e.is_visible():
                log("!! riquadro rosso:", e.inner_text()[:300])

    def photo(self, name):
        self.shots += 1
        self.pg.screenshot(path=str(OUT / f"{self.shots:02d}-{name}.png"), full_page=False)

    def go(self, page):
        self.pg.locator(f'[data-testid="stSidebar"] button:has-text("{page}")').first.click()
        time.sleep(0.5)
        self.idle()

    def button(self, name, wait=300):
        self.pg.get_by_role("button", name=re.compile(name)).filter(visible=True).first.click()
        time.sleep(0.6)
        self.idle(wait)

    def record(self, wav, scope=None):
        box = (scope or self.pg).locator('[data-testid="stAudioInput"]').filter(visible=True).first
        box.scroll_into_view_if_needed()
        self.pg.evaluate("w => { window.__wav = w; window.__done = false; }", wav)
        t = time.time()
        box.locator('[data-testid="stAudioInputActionButton"], button').first.click()
        self.pg.wait_for_function("window.__done === true", timeout=300000)
        time.sleep(0.6)
        box.get_by_role("button", name=re.compile("Stop", re.I)).click()
        log(f"registrati {self.pg.evaluate('window.__dur'):.0f} s di voce in {time.time() - t:.0f} s")
        time.sleep(1.5)
        self.idle()


def main():
    log("integrità dati:", db("PRAGMA integrity_check"))
    log("prima:", {t: db(f"SELECT COUNT(*) FROM {t}")[0][0] for t in ("exams", "chapters", "sessions", "revlog", "orals")})
    srv = subprocess.Popen([str(PY), str(PROG / "tools/mac/serve.py")], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    url = srv.stdout.readline().split()[1]
    log("server pronto", url)
    with sync_playwright() as p:
        br = p.chromium.launch(channel=CHANNEL, headless=True, args=["--mute-audio", "--autoplay-policy=no-user-gesture-required"])
        ctx = br.new_context(viewport={"width": 1280, "height": 900}, locale="it-IT")
        pg = ctx.new_page()
        pg.add_init_script(MIC)
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
        app = App(pg)
        try:
            pg.goto(url)
            pg.wait_for_selector('[data-testid="stSidebar"]', timeout=60000)
            app.idle()
            app.photo("aperta")
            which = os.getenv("PARTI", "pagine,ripeti,orale")
            if "pagine" in which:
                names = [b.inner_text().split("\n")[-1].strip() for b in pg.locator('[class*="st-key-nav_"] button').all()]
                log("pagine:", names)
                for i in range(len(names)):
                    t = time.time()
                    pg.locator('[class*="st-key-nav_"] button').nth(i).click()
                    time.sleep(0.5)
                    app.idle()
                    app.photo("pagina-" + re.sub(r"\W+", "_", names[i]))
                    log(f"  {names[i]}: {time.time() - t:.1f} s")
            if "ripeti" in which:
                repeat(app)
            if "orale" in which:
                oral(app)
            log("PROVA RIUSCITA")
        except Exception:
            app.photo("errore")
            traceback.print_exc()
            log("PROVA NON RIUSCITA")
        finally:
            log("errori della pagina:", errs)
            log("audio partiti:", pg.evaluate("window.__played"))
            br.close()
            srv.stdin.close()
            srv.wait(20)
    log("dopo:", {t: db(f"SELECT COUNT(*) FROM {t}")[0][0] for t in ("exams", "chapters", "sessions", "revlog", "orals")})
    log("registro del server:\n" + (OUT / "server.log").read_text(errors="replace")[-3000:])


def repeat(app):
    pg = app.pg
    app.go("Ripeti")
    title = pg.locator('.st-key-registra h3').inner_text().removeprefix("Mi parli di: ")
    text = db("SELECT text FROM chapters WHERE title=?", title)[0][0]
    log("ripetizione di:", title, f"({len(text.split())} parole nella sbobina)")
    app.record(speech("Allora, ehm. " + sentences(text, 0, 150)))
    app.photo("ripeti-registrata")
    t = time.time()
    app.button("Analizza la ripetizione", 600)
    log(f"analisi in {time.time() - t:.0f} s")
    app.photo("ripeti-esito")
    sid, ann, tot, voto, ev = db("SELECT id, annotated, total, voto, evaluation_json FROM sessions ORDER BY id DESC LIMIT 1")[0]
    ev = json.loads(ev)
    log(f"voto {voto}/30, {tot:.0f}/100; trascrizione: {ann[:300]}")
    log("domande del professore:", ev.get("domande_del_professore"))
    ex = pg.locator('[data-testid="stExpander"]').filter(has=pg.locator("summary").filter(has_text=re.compile(r"1\. "))).first
    ex.locator("summary").click()
    time.sleep(1)
    app.record(speech(sentences(text, 4, 30)), scope=ex)
    app.photo("domanda-registrata")
    t = time.time()
    ex.locator("button").filter(has_text=re.compile("Valuta|Consegna|Correggi")).filter(visible=True).first.click()
    time.sleep(0.6)
    app.idle(300)
    log(f"domanda del professore valutata in {time.time() - t:.0f} s")
    app.photo("domanda-esito")
    ev = json.loads(db("SELECT evaluation_json FROM sessions WHERE id=?", sid)[0][0])
    assert ev.get("risposte_domande"), "risposta alla domanda non salvata"
    before = db("SELECT COUNT(*) FROM revlog")[0][0]
    pg.locator('[class*="st-key-voti_r"] button[kind="primary"], [class*="st-key-voti_r"] [data-testid="stBaseButton-primary"]').first.click()
    time.sleep(1)
    app.idle()
    assert db("SELECT COUNT(*) FROM revlog")[0][0] == before + 1, "ripasso non registrato"
    log("ripasso registrato:", db("SELECT rating, kind, due, scheduled_days, voto FROM revlog ORDER BY id DESC LIMIT 1"))
    app.photo("dopo-il-voto")
    for page in ("Statistiche", "Consumo token", "Tutti gli esami"):
        app.go(page)
        app.photo("poi-" + page.replace(" ", "_"))


def oral(app):
    pg = app.pg
    app.go("Simulazione d'esame")
    app.photo("orale-inizio")
    app.button(r"Prova$")
    log("prova voce, audio partiti:", pg.evaluate("window.__played.length"))
    n = 0
    app.button("Inizia l'esame")
    while True:
        rows = db("SELECT id, status, state_json, voto FROM orals ORDER BY id DESC LIMIT 1")[0]
        if rows[1] == "finita":
            break
        st = json.loads(rows[2])
        i, j, q, cid = next((i, j, u["domanda"], t["cid"]) for i, t in enumerate(st["argomenti"])
                            for j, u in enumerate(t["turni"]) if u["risposta"] is None)
        n += 1
        heard = pg.locator('[data-testid="stAudio"]').filter(visible=True).count()
        info = pg.evaluate("""async () => { const a = document.querySelector('audio[data-testid="stAudio"], [data-testid="stAudio"] audio');
            if (!a) return null; for (let k = 0; k < 40 && !(a.currentTime > 0.2); k++) await new Promise(r => setTimeout(r, 100));
            return {durata: a.duration, avanza: a.currentTime, pausa: a.paused}; }""")
        log(f"domanda {n} (arg. {i + 1}, turno {j}): {q} | audio {heard} {info}")
        app.photo(f"orale-{i + 1}-{j}")
        t = time.time()
        if n == 3:                      # una domanda saltata, come può succedere
            app.button("Non so rispondere")
        else:
            text = db("SELECT text FROM chapters WHERE id=?", cid)[0][0]
            app.record(speech(sentences(text, 0 if j == 0 else 3 * j, 70 if j == 0 else 25)))
            t = time.time()
            app.button("Consegna la risposta", 600)
        log(f"  passata alla successiva in {time.time() - t:.0f} s")
        assert n < 40
    log("simulazione finita, voto", rows[3])
    for t in json.loads(rows[2])["argomenti"]:
        log(" -", t["titolo"], t["ev"]["esito"]["voto"], [a["punteggio"] for a in t["ev"]["risposte"]], "|", t["ev"].get("giudizio_del_commissario", "")[:250])
    app.photo("orale-esito")
    before = db("SELECT COUNT(*) FROM revlog")[0][0]
    app.button("Usa i risultati come ripassi")
    log("ripassi aggiunti dalla simulazione:", db("SELECT COUNT(*) FROM revlog")[0][0] - before)
    app.photo("orale-ripassi")
    app.go("Errori")
    app.photo("errori")
    app.go("Statistiche")
    app.photo("statistiche")


main()
