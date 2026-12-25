"""Prepara Tutor AI per altri Mac, e gli aggiornamenti per tutti (Windows compreso, vedi tools/win/pack.py).  Uso: .venv/bin/python tools/mac/pack.py CARTELLA [--solo-aggiornamento] [--componenti]

Nella cartella mette:
- «Tutor-AI-Mac.dmg», da mandare la prima volta: l'app, vuota, che al primo avvio scarica quello che le serve;
- «tutor-ai-aggiornamento.zip» e «versione.json», da pubblicare: le copie già installate li trovano da sole
  all'indirizzo scritto in AGGIORNAMENTI.txt (vuoto = aggiornamenti solo a mano, mandando lo .zip).
Di solito lo lancia GitHub (.github/workflows/versione.yml). Con --componenti riscrive prima gli elenchi dei componenti da
scaricare, requirements.lock e requirements-win.lock, con le versioni installate qui: serve quando cambia requirements.txt.
Ci finiscono solo i file elencati in FILES: mai .env, data/ o .streamlit/.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT)]
FILES = ["app.py", "rubric.json", "requirements.txt", "requirements.lock", "requirements-win.lock", "requirements-voce.lock", "requirements-lettore.lock", "requirements-lettore-win.lock", "VERSIONE", "NOVITA.txt", "AGGIORNAMENTI.txt", "tutor/*.py", "tutor/*.css", "tutor/*.toml", "tutor/reader_ui/*", "tutor/reader_ui/wasm/*",
         "tools/mac/serve.py", "tools/win/avvia.py"]
README = """TUTOR AI: PRIMA APERTURA

Serve un Mac con chip Apple (M1 o successivo), macOS 15 o successivo, 6 GB liberi e Internet.

1. Trascina «Tutor AI» sulla cartella Applicazioni, qui accanto.
2. Apri Tutor AI da Applicazioni. Il Mac la blocca, perché non arriva dall'App Store: premi Fine.
   Non scegliere «Sposta nel Cestino».
3. Apri Impostazioni di Sistema, poi Privacy e sicurezza. Scorri fino a Sicurezza: accanto a Tutor AI premi
   «Apri comunque» e conferma con la password del Mac. Il pulsante resta visibile per circa un'ora: se non c'è più,
   riprova ad aprire l'app. Succede solo la prima volta.
4. L'app scarica quello che le serve: 5-10 minuti, solo adesso.
5. Si apre la «Guida iniziale», che ti accompagna passo per passo.
"""


def locks():
    """Riscrive requirements.lock e requirements-win.lock con le versioni installate qui, cioè quelle provate: sono i componenti
    che le copie condivise scaricano. Controlla che esistano già pronti per il macOS più vecchio ammesso e per Windows."""
    from build import MACOS
    frozen = subprocess.run(["uv", "pip", "freeze", "--python", sys.executable], check=True, capture_output=True, text=True).stdout
    with tempfile.TemporaryDirectory() as t:
        pins = Path(t) / "vincoli.txt"
        pins.write_text("\n".join(x for x in frozen.splitlines() if "==" in x))
        for name, platform in {"requirements.lock": "aarch64-apple-darwin", "requirements-win.lock": "x86_64-pc-windows-msvc"}.items():
            subprocess.run(["uv", "pip", "compile", str(ROOT / "requirements.txt"), "-c", str(pins), "-o", str(ROOT / name), "-q",
                            "--python-version", "3.12", "--python-platform", platform, "--only-binary", ":all:", "--no-annotate",
                            "--no-header", "--upgrade"], check=True, env=dict(os.environ, MACOSX_DEPLOYMENT_TARGET=MACOS))


def program() -> dict[str, bytes]:
    files = {str(p.relative_to(ROOT)): p.read_bytes() for pattern in FILES for p in sorted(ROOT.glob(pattern)) if p.is_file()}
    key = re.search(r"^DEEPSEEK_API_KEY=(\S+)", (ROOT / ".env").read_text() if (ROOT / ".env").exists() else "", re.M)
    for name, body in files.items():
        if re.search(rb"sk-[A-Za-z0-9]{16}", body) or str(Path.home()).encode() in body or (key and key[1].encode() in body):
            raise SystemExit(f"{name} contiene una chiave o un percorso personale: non preparo niente.")
    return files


def update(files: dict[str, bytes], dest: Path):
    info = {"versione": int(files["VERSIONE"]), "novita": files["NOVITA.txt"].decode().splitlines()}
    tmp = dest / ".tutor-ai.tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("versione.json", json.dumps(info | {"file": {n: hashlib.sha256(b).hexdigest() for n, b in files.items()}}))
        for name, body in files.items():
            z.writestr(name, body)
    tmp.replace(dest / "tutor-ai-aggiornamento.zip")
    (dest / "versione.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")   # per ultimo


def dmg(files: dict[str, bytes], dest: Path, tmp: Path):
    from build import build
    res = tmp / "risorse"
    for name, body in files.items():
        (res / "programma" / name).parent.mkdir(parents=True, exist_ok=True)
        (res / "programma" / name).write_bytes(body)
    shutil.copy(HERE / "setup.sh", res)
    shutil.copy(os.path.realpath(shutil.which("uv") or Path.home() / ".local/bin/uv"), res / "uv")
    disk = tmp / "disco"
    build(disk, resources=res)
    (disk / "Applicazioni").symlink_to("/Applications")
    (disk / "Leggi prima.txt").write_text(README, encoding="utf-8")
    subprocess.run(["hdiutil", "create", "-volname", "Tutor AI", "-srcfolder", str(disk), "-ov", "-format", "UDZO", "-quiet",
                    str(dest / "Tutor-AI-Mac.dmg")], check=True)


if __name__ == "__main__":
    out = Path(sys.argv[1]).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    if "--componenti" in sys.argv:
        locks()
    with tempfile.TemporaryDirectory() as t:
        content = program()
        update(content, out)
        if "--solo-aggiornamento" not in sys.argv:
            dmg(content, out, Path(t))
    print(f"Versione {int(content['VERSIONE'])} pronta in {out}")
