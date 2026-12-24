"""Costruisce «Tutor AI.app» su questo Mac.  Uso: .venv/bin/python tools/mac/build.py [cartella di destinazione]

Servono gli strumenti da riga di comando di Apple (xcode-select --install). L'app apre la cartella in cui si trova
questo file: se la sposti, rilancia il comando.
"""
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NAME = "Tutor AI"
MACOS = "15.0"           # la versione più vecchia su cui funziona mlx (Whisper)


def icon(size: int = 1024) -> Image.Image:
    """Un fumetto (la ripetizione a voce) con il tracciato di un battito."""
    k = 2                                   # disegnata al doppio e ridotta, per bordi puliti
    n = size * k
    u = n / 1024
    grad = Image.new("RGB", (1, 256))
    for y in range(256):
        t = y / 255
        grad.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip((38, 166, 154), (17, 82, 122))))
    grad = grad.resize((n, n))
    mask = Image.new("L", (n, n))
    ImageDraw.Draw(mask).rounded_rectangle([100 * u, 100 * u, 924 * u, 924 * u], 185 * u, fill=255)
    img = Image.new("RGBA", (n, n))
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([232 * u, 270 * u, 792 * u, 662 * u], 110 * u, fill="white")
    d.polygon([(340 * u, 640 * u), (340 * u, 790 * u), (490 * u, 640 * u)], fill="white")
    pts = [(300, 470), (410, 470), (455, 385), (520, 565), (575, 430), (605, 470), (724, 470)]
    pts = [(x * u, y * u) for x, y in pts]
    w = 34 * u
    d.line(pts, fill=(17, 98, 130), width=round(w), joint="curve")
    for x, y in (pts[0], pts[-1]):
        d.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=(17, 98, 130))
    return img.resize((size, size), Image.LANCZOS)


def info(shared: bool = False) -> dict:
    """shared: copia per altri Mac, che porta con sé il programma invece di usare questa cartella."""
    d = {"CFBundleName": NAME, "CFBundleDisplayName": NAME, "CFBundleIdentifier": "local.tutor-ai", "CFBundleExecutable": NAME,
            "CFBundleIconFile": "icon", "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "1.0", "CFBundleVersion": "1",
            "CFBundleDevelopmentRegion": "it", "LSMinimumSystemVersion": MACOS, "NSHighResolutionCapable": True,
            "LSApplicationCategoryType": "public.app-category.education",
            "NSMicrophoneUsageDescription": "Serve per registrare le tue ripetizioni. L'audio resta su questo Mac.",
            "NSCameraUsageDescription": "Serve per le sessioni di concentrazione: capire se guardi lo schermo. Le immagini non vengono salvate né inviate.",
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True}}
    if not shared:
        d["TutorFolder"] = str(ROOT)
        d["NSDesktopFolderUsageDescription"] = "La cartella del tutor, con i tuoi esami, è sulla Scrivania."
    return d


def build(dest: Path, resources: Path | None = None) -> Path:
    """resources: cartella da mettere dentro l'app (solo per le copie condivise, vedi pack.py)."""
    target = dest / f"{NAME}.app"
    with tempfile.TemporaryDirectory() as tmp:
        app = Path(tmp) / target.name
        (app / "Contents/MacOS").mkdir(parents=True)
        (app / "Contents/Resources").mkdir()
        (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info(shared=bool(resources))))
        icon().save(app / "Contents/Resources/icon.icns")
        shutil.copytree(HERE / "Iridi.mlpackage", app / "Contents/Resources/Iridi.mlpackage")     # riconosce gli occhi, vedi sguardo.swift
        if resources:
            shutil.copytree(resources, app / "Contents/Resources", dirs_exist_ok=True)
        subprocess.run(["swiftc", "-O", "-target", f"arm64-apple-macos{MACOS}", "-swift-version", "5", "-o", str(app / "Contents/MacOS" / NAME), str(HERE / "main.swift"), str(HERE / "concentrazione.swift"), str(HERE / "sguardo.swift")], check=True)
        subprocess.run(["codesign", "--force", "--sign", "-", str(app)], check=True)
        dest.mkdir(parents=True, exist_ok=True)
        if target.exists():                 # solo una versione precedente di questa stessa app
            old = plistlib.loads((target / "Contents/Info.plist").read_bytes())
            if old.get("CFBundleIdentifier") != info()["CFBundleIdentifier"]:
                raise SystemExit(f"{target} è un'altra app: non la tocco.")
            shutil.rmtree(target)
        shutil.copytree(app, target, symlinks=True)
    return target


if __name__ == "__main__":
    print(build(Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else Path("/Applications")))
