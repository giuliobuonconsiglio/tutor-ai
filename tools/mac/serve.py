"""Avvia il tutor per l'app Mac (Tutor AI.app) e per Windows (tools/win/avvia.py): sceglie la porta, avvisa quando è pronto, si chiude con l'app.

L'app tiene aperto lo stdin di questo processo: quando finisce (app chiusa, anche di forza) il tutor si ferma.
Sullo stdout esce solo la riga «READY indirizzo»; tutto il resto va nel file di registro.
"""
import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOG = Path(os.getenv("TUTOR_LOG", Path.home() / "Library/Logs/Tutor AI.log"))
PORT = 8791             # non 8501 («Avvia tutor.command») né 8765 (AnkiConnect), così possono convivere


def free_port(wanted: int = PORT) -> int:
    for port in (wanted, 0):
        try:
            with socket.socket() as s:
                if os.name != "nt":         # su Windows permetterebbe di prendere una porta già occupata
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
        except OSError:
            continue
    raise RuntimeError("Nessuna porta libera")


def stop_with_app():
    while os.read(0, 1024):
        pass
    os._exit(0)


def announce(url: str, out: int):
    while True:
        try:
            with urllib.request.urlopen(url + "/_stcore/health", timeout=2) as r:
                if r.status == 200:
                    break
        except OSError:
            time.sleep(0.2)
    os.write(out, f"READY {url}\n".encode())


def windows_libraries():
    """Whisper ha bisogno delle librerie Visual C++: su un Windows appena installato mancano, le porta il pacchetto msvc-runtime."""
    import ctypes
    for name in ("msvcp140.dll", "msvcp140_1.dll", "vcomp140.dll"):
        path = Path(sys.prefix) / "Scripts" / name
        if path.exists():
            ctypes.WinDLL(str(path))


def main():
    if os.name == "nt":
        windows_libraries()
    LOG.parent.mkdir(parents=True, exist_ok=True)
    out = os.dup(1)
    log = os.open(LOG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.dup2(log, 1)
    os.dup2(log, 2)
    os.chdir(ROOT)      # qui Streamlit trova .streamlit/config.toml
    port = free_port()
    threading.Thread(target=stop_with_app, daemon=True).start()
    threading.Thread(target=announce, args=(f"http://localhost:{port}", out), daemon=True).start()
    from streamlit.web import cli
    sys.argv = ["streamlit", "run", str(ROOT / "app.py"), f"--server.port={port}", "--server.address=localhost",
                "--server.headless=true", "--browser.gatherUsageStats=false", "--client.toolbarMode=minimal",
                f"--theme.base={ROOT / 'tutor/theme.toml'}"]
    sys.exit(cli.main())


if __name__ == "__main__":
    main()
