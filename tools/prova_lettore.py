"""Prova da zero il componente per scansioni, tabelle e PowerPoint: lo installa in una cartella temporanea e legge file di esempio.
Uso: python tools/prova_lettore.py   (scarica circa 0,7 GB). La lancia anche GitHub, su Mac e su Windows."""
import io
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = tempfile.mkdtemp(prefix="prova-lettore-")
os.environ["TUTOR_HOME"] = HOME
os.environ.pop("TUTOR_DATA_DIR", None)
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
from PIL import Image, ImageDraw, ImageFont  # noqa: E402
from tutor import lettore, text_extract  # noqa: E402

TEXT = ["Ictus ischemico", "", "La terapia in acuto prevede la trombolisi con alteplase entro quattro ore", "dall'esordio dei sintomi. Prima serve una TC per escludere l'emorragia."]
ROWS = [("Sede", "Deficit motorio", "Altri segni"), ("Arteria cerebrale media", "Emiparesi brachiale", "Afasia"),
        ("Arteria cerebrale anteriore", "Emiparesi crurale", "Abulia"), ("Arteria cerebrale posteriore", "Assente", "Emianopsia")]


def scan() -> bytes:
    page, buf = Image.new("L", (1240, 1754), 250), io.BytesIO()
    draw, font = ImageDraw.Draw(page), ImageFont.load_default(26)
    for i, line in enumerate(TEXT):
        draw.text((120, 140 + 44 * i), line, 20, font)
    for r, row in enumerate(ROWS):
        for c, cell in enumerate(row):
            x, y = 120 + 340 * c, 420 + 64 * r
            draw.rectangle((x, y, x + 340, y + 64), outline=20, width=2)
            draw.text((x + 10, y + 16), cell, 20, font)
    page.rotate(0.5, fillcolor=250).save(buf, "PDF", resolution=150)
    return buf.getvalue()


def slides() -> bytes:
    path = Path(HOME) / "lezione.pptx"
    code = ("import sys;from pptx import Presentation as P;p=P();s=p.slides.add_slide(p.slide_layouts[1]);s.shapes.title.text='Epilessia';"
            "s.placeholders[1].text='Crisi focali';p.save(sys.argv[1])")
    subprocess.run([str(lettore.PYTHON), "-c", code, str(path)], check=True)
    return path.read_bytes()


assert lettore.supported(), "computer non previsto"
t = time.time()
lettore.install(lambda f, msg: print(f"{f:4.0%} {msg}", flush=True))
print(f"installato in {time.time() - t:.0f} s, {sum(f.stat().st_size for f in lettore.HOME.rglob('*') if f.is_file()) / 1e9:.2f} GB")
t, notes = time.time(), []
text, pages, _ = text_extract.extract_with_pages("scansione.pdf", scan(), notes=notes)
print(text, pages, notes, f"{time.time() - t:.0f} s", sep="\n")
if sys.platform != "win32":
    print(lettore.LOG.read_text(encoding="utf-8")[-1500:])
assert "trombolisi con alteplase" in text and "|Arteria cerebrale media|Emiparesi brachiale|Afasia|" in text, "lettura sbagliata"
text = text_extract.extract("lezione.pptx", slides())
print(text)
assert "Epilessia" in text and "Crisi focali" in text
lettore.remove()
assert not lettore.ready()
print("Tutto bene")
