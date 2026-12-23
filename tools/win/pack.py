"""Prepara l'installazione per Windows.  Uso: python tools/win/pack.py AGGIORNAMENTO.zip CARTELLA   (serve makensis: nsis.sourceforge.io)

Crea «Tutor-AI-Windows.exe», vuota: senza chiave, esami e registrazioni. Va rifatta solo se cambia installa.nsi: le copie
installate si aggiornano con lo stesso .zip dei Mac. Quello .zip, preparato da tools/mac/pack.py, è anche il punto di partenza.
"""
import io
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "mac"), str(HERE.parents[1])]
from build import icon  # noqa: E402
from tutor import release  # noqa: E402

UV = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"


def main(update: Path, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        _, files = release.check(update.read_bytes())
        for name, body in files.items():
            (tmp / "programma" / name).parent.mkdir(parents=True, exist_ok=True)
            (tmp / "programma" / name).write_bytes(body)
        with urllib.request.urlopen(UV, timeout=120) as r, zipfile.ZipFile(io.BytesIO(r.read())) as z:
            (tmp / "uv.exe").write_bytes(z.read("uv.exe"))
        icon().save(tmp / "icona.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
        exe = out / "Tutor-AI-Windows.exe"
        subprocess.run(["makensis", "-V2", "-INPUTCHARSET", "UTF8", f"-DVERSIONE={int(files['VERSIONE'])}", f"-DRISORSE={tmp}",
                        f"-DICONA={tmp / 'icona.ico'}", f"-DUSCITA={exe}", str(HERE / "installa.nsi")], check=True)
    print(f"Pronto: {exe}")


if __name__ == "__main__":
    main(*(Path(a).expanduser().resolve() for a in sys.argv[1:3]))
