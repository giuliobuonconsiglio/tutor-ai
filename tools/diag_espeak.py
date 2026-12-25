import ctypes, os, shutil, subprocess, sys, tempfile, urllib.request
from pathlib import Path
if len(sys.argv) > 1:
    how, folder = sys.argv[1:]
    import espeakng_loader  # noqa
    d = Path(folder)
    os.chdir(d)
    arg = {"assoluto": str(d / "espeak-ng-data"), "genitore": str(d), "relativo": "espeak-ng-data", "punto": ".", "punto2": "./espeak-ng-data", "nullo": None}.get(how)
    if how == "corto":
        b = ctypes.create_unicode_buffer(1024); ctypes.windll.kernel32.GetShortPathNameW(str(d / "espeak-ng-data"), b, 1024); arg = b.value
    if how == "ambiente":
        os.environ["ESPEAK_DATA_PATH"] = str(d)
    if how == "ansi":
        raw = str(d / "espeak-ng-data").encode("mbcs")
    else:
        raw = arg.encode() if arg else None
    lib = ctypes.CDLL(str(Path(espeakng_loader.__file__).parent / "espeak-ng.dll"))
    print(how, raw, "->", lib.espeak_Initialize(2, 0, raw, 0), flush=True)
    p = ctypes.c_char_p(); lib.espeak_Info.restype = ctypes.c_char_p
    print("   versione", lib.espeak_Info(ctypes.byref(p)), p.value, flush=True)
    sys.exit()
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "espeakng-loader==0.2.4"], check=True)
import espeakng_loader
src = Path(espeakng_loader.__file__).parent
print("ACP", ctypes.windll.kernel32.GetACP())
for name in ("prova-voce-", "prova-voce-è-"):
    d = Path(tempfile.mkdtemp(prefix=name)); shutil.copytree(src / "espeak-ng-data", d / "espeak-ng-data")
    print("==", d)
    for how in ("assoluto", "genitore", "relativo", "punto", "punto2", "corto", "ansi", "ambiente", "nullo"):
        r = subprocess.run([sys.executable, __file__, how, str(d)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        print(how, "codice", r.returncode, (r.stdout + r.stderr)[-400:].strip(), flush=True)
