"""Tutor AI per Windows: lo lancia il collegamento sul Desktop.

Prepara i componenti se mancano o sono cambiati, avvia il tutor e lo mostra in una finestra propria di Microsoft Edge;
chiusa la finestra, si ferma tutto. Con --prepara (lo usa il programma d'installazione) scarica i componenti e basta.
Cartella: %LOCALAPPDATA%/Tutor AI, con programma/ (sostituito dagli aggiornamenti), ambiente/ (Python), data/ e .env.
Usa solo la libreria standard: gira anche mentre i componenti vengono sostituiti.
"""
import hashlib
import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

HOME = Path(os.getenv("TUTOR_HOME") or Path(__file__).resolve().parents[3])
PROGRAM, ENV, TOOLS = HOME / "programma", HOME / "ambiente", HOME / "strumenti"
LOG = HOME / "registro.txt"
ADDRESS = TOOLS / "indirizzo.txt"
ONLY_ONE = 8792         # porta tenuta occupata mentre il tutor è aperto: una seconda apertura mostra quello già acceso
RESTART = 75            # il tutor ha preparato un aggiornamento e va riaperto (tutor/release.py)
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Problem(Exception):
    pass


def apply_update():
    """Mette al suo posto il programma nuovo: Windows non lo permette mentre il tutor è acceso."""
    new, old = HOME / "programma.nuovo", HOME / "programma.vecchio"
    if not (new / "VERSIONE").exists():
        return
    shutil.rmtree(old, ignore_errors=True)
    for attempt in range(20):               # l'antivirus può tenere aperto un file per qualche istante
        try:
            if PROGRAM.exists():
                PROGRAM.rename(old)
            new.rename(PROGRAM)
            return
        except OSError:
            time.sleep(0.5)
    if not PROGRAM.exists():
        old.rename(PROGRAM)
    raise Problem("Non riesco a installare l'aggiornamento: riavvia il computer e riapri Tutor AI.")


def prepare(say, out=None):
    """Scarica i componenti elencati nel programma; se sono già quelli giusti non fa niente."""
    lock, done = PROGRAM / "requirements-win.lock", TOOLS / "ambiente.ok"
    sign = hashlib.sha256(lock.read_bytes()).hexdigest()
    if done.exists() and done.read_text() == sign:
        return
    say("Scarico i componenti: possono servire 5-10 minuti…")
    env = dict(os.environ, UV_CACHE_DIR=str(TOOLS / "cache"), UV_NO_CONFIG="1", UV_NO_PROGRESS="1")
    r = subprocess.run([str(TOOLS / "uv.exe"), "pip", "sync", "--compile-bytecode", "--python", str(ENV / "Scripts/python.exe"), str(lock)],
                       env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=out and subprocess.STDOUT, creationflags=HIDDEN)
    if r.returncode:
        raise Problem("Non sono riuscito a scaricare i componenti. Controlla la connessione a Internet e riapri Tutor AI: "
                      "riprende da dove era.")
    shutil.rmtree(TOOLS / "cache", ignore_errors=True)
    done.write_text(sign)


def browser() -> str | None:
    """Edge c'è su ogni Windows 10 e 11; se manca va bene Chrome."""
    import winreg
    for name in ("msedge.exe", "chrome.exe"):
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                path = winreg.QueryValue(root, rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{name}")
            except OSError:
                continue
            if Path(path.strip('"')).exists():
                return path.strip('"')
    return None


def window(url: str) -> subprocess.Popen | None:
    exe = browser()
    if not exe:
        webbrowser.open(url)
        return None
    return subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={HOME / 'finestra'}", "--no-first-run", "--no-default-browser-check",
                             "--disable-background-mode", "--window-size=1280,860"])


def window_open(p: subprocess.Popen) -> bool:
    """Edge tiene aperto il file «lockfile» finché ha una finestra, anche se il primo processo ha passato la mano a un altro."""
    if p.poll() is None:
        return True
    lock = HOME / "finestra/lockfile"
    try:
        lock.unlink(missing_ok=True)
        return False
    except OSError:
        return True


def serve() -> tuple[subprocess.Popen, str]:
    env = dict(os.environ, TUTOR_HOME=str(HOME), TUTOR_LOG=str(LOG), HF_HOME=str(HOME / "modelli"), HF_HUB_DISABLE_SYMLINKS_WARNING="1",
               PYTHONUTF8="1")
    p = subprocess.Popen([str(ENV / "Scripts/python.exe"), str(PROGRAM / "tools/mac/serve.py")], cwd=HOME, env=env, creationflags=HIDDEN,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    for line in p.stdout:
        if line.startswith("READY "):
            return p, line[6:].strip()
    raise Problem("Il tutor non è partito. Mandami il file del registro:\n" + str(LOG))


def session(say, close, ask):
    """Dall'apertura alla chiusura. Ritorna True se bisogna riaprire il programma aggiornato."""
    say("Avvio del tutor…")
    apply_update()
    prepare(say)
    server, url = serve()
    ADDRESS.write_text(url)
    page = window(url)
    close()
    if page is None:
        threading.Thread(target=lambda: (ask("Tutor AI è aperto nel browser.\n\nPremi OK quando hai finito, per chiuderlo."),
                                         server.stdin.close()), daemon=True).start()
    while server.poll() is None:
        if page and not window_open(page):
            server.stdin.close()            # come nell'app per Mac: chiuso il nostro capo, il tutor si ferma
            server.wait(20)
            return False
        time.sleep(0.5)
    if page and page.poll() is None:
        page.terminate()
        page.wait(20)
    if server.returncode not in (0, RESTART):
        raise Problem("Il tutor si è fermato. Riaprilo; se succede ancora, mandami il file del registro:\n" + str(LOG))
    return server.returncode == RESTART


class Splash:
    """Finestrella «Avvio del tutor…»; il lavoro va in un altro thread."""
    def __init__(self):
        import tkinter as tk
        from tkinter import ttk
        self.todo: queue.Queue = queue.Queue()
        self.root = tk.Tk()
        self.root.title("Tutor AI")
        try:
            self.root.iconbitmap(str(TOOLS / "icona.ico"))
        except tk.TclError:
            pass
        w, h = 440, 130
        self.root.geometry(f"{w}x{h}+{(self.root.winfo_screenwidth() - w) // 2}+{(self.root.winfo_screenheight() - h) // 2}")
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", lambda: None)
        self.text = ttk.Label(self.root, text="Avvio del tutor…", font=("Segoe UI", 11), wraplength=400)
        self.text.pack(pady=(28, 14))
        bar = ttk.Progressbar(self.root, mode="indeterminate", length=380)
        bar.pack()
        bar.start(12)
        self.root.after(50, self.pump)

    def pump(self):
        while not self.todo.empty():
            self.todo.get()()
        self.root.after(50, self.pump)

    def say(self, text: str):
        self.todo.put(lambda: self.text.config(text=text))

    def close(self):
        self.todo.put(self.root.withdraw)

    def run(self, job):
        result = []

        def work():
            try:
                result.append(job(self.say, self.close, message))
            except Problem as e:
                message(str(e))
            except Exception as e:
                message(f"Qualcosa è andato storto: {type(e).__name__}: {e}")
            self.todo.put(self.root.quit)
        threading.Thread(target=work, daemon=True).start()
        self.root.mainloop()
        self.root.destroy()
        return result and result[0]


def message(text: str):
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, text, "Tutor AI", 0x10040)       # icona informazioni, in primo piano


def main():
    if "--prepara" in sys.argv:
        try:
            prepare(lambda text: print(text, flush=True))
        except Problem as e:
            sys.exit(str(e))
        return
    guard = socket.socket()
    try:
        guard.bind(("127.0.0.1", ONLY_ONE))
    except OSError:
        if ADDRESS.exists():
            window(ADDRESS.read_text())
        return
    again = Splash().run(session)
    ADDRESS.unlink(missing_ok=True)
    guard.close()
    if again:
        apply_update()                      # poi riparte con l'avvia.py nuovo
        subprocess.Popen([sys.executable, str(PROGRAM / "tools/win/avvia.py")], cwd=HOME)


if __name__ == "__main__":
    main()
