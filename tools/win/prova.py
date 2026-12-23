"""Prova della copia installata, su Windows (la lancia .github/workflows/versione.yml). Usa prova/tutor-ai-aggiornamento.zip."""
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HOME = Path(os.environ["LOCALAPPDATA"]) / "Tutor AI"
HERE = Path(__file__).resolve().parents[2]
PYTHON = HOME / "ambiente/Scripts/python.exe"
OUT = HERE / "esito"
SPEECH = ("Ischemic stroke is caused by the sudden occlusion of a cerebral artery. The symptoms depend on the territory involved. "
          "When the middle cerebral artery is occluded, the patient presents with weakness of the opposite face and arm. "
          "If the dominant hemisphere is affected, there is also aphasia. The first examination is a computed tomography scan, "
          "which rules out a hemorrhage. Within four and a half hours we can start intravenous thrombolysis. In selected patients "
          "with large vessel occlusion, mechanical thrombectomy is performed. Secondary prevention includes antiplatelet drugs, "
          "statins, control of blood pressure, and anticoagulants when there is atrial fibrillation.")


def wait(what: str, test, seconds: int):
    start = time.time()
    while time.time() - start < seconds:
        try:
            if value := test():
                print(f"ok  {what} ({time.time() - start:.0f} s)", flush=True)
                return value
        except OSError:
            pass
        time.sleep(1)
    raise SystemExit(f"NO  {what}: niente dopo {seconds} s")


def powershell(code: str) -> str:
    return subprocess.run(["powershell", "-NoProfile", "-Command", code], capture_output=True, text=True).stdout.strip()


def edge() -> int:
    return int(powershell("@(Get-CimInstance Win32_Process -Filter \"name='msedge.exe'\" | ? { $_.CommandLine -like '*Tutor AI*' }).Count") or 0)


def photo(name: str):
    powershell("Add-Type -AssemblyName System.Windows.Forms,System.Drawing; $b=[Windows.Forms.SystemInformation]::VirtualScreen; "
               "$i=New-Object Drawing.Bitmap $b.Width,$b.Height; ([Drawing.Graphics]::FromImage($i)).CopyFromScreen($b.X,$b.Y,0,0,$i.Size); "
               f"$i.Save('{OUT / name}')")


def run(code: str) -> str:
    env = dict(os.environ, TUTOR_HOME=str(HOME), HF_HOME=str(HOME / "modelli"), PYTHONUTF8="1", PYTHONPATH=str(HOME / "programma"))
    r = subprocess.run([str(PYTHON), "-c", code], env=env, cwd=HOME, capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise SystemExit("NO  " + r.stderr[-3000:])
    return r.stdout.strip()


def server_up() -> str | None:
    address = HOME / "strumenti/indirizzo.txt"
    if not address.exists():
        return None
    url = address.read_text()
    with urllib.request.urlopen(url + "/_stcore/health", timeout=3) as r:
        return url if r.status == 200 else None


def main():
    OUT.mkdir(exist_ok=True)
    version = (HOME / "programma/VERSIONE").read_text().strip()
    link = Path(powershell("[Environment]::GetFolderPath('Desktop')")) / "Tutor AI.lnk"
    assert link.exists(), "manca il collegamento sul Desktop"
    os.startfile(link)
    wait(f"tutor acceso, versione {version}", server_up, 120)
    wait("finestra di Edge", edge, 30)
    time.sleep(15)
    photo("aperto.png")

    speech = OUT / "voce.wav"
    powershell("Add-Type -AssemblyName System.Speech; $s=New-Object Speech.Synthesis.SpeechSynthesizer; "
               f"$s.SetOutputToWaveFile('{speech}'); $s.Speak('" + SPEECH + "'); $s.Dispose()")
    for model in ("small", "large-v3-turbo"):
        print(run(f"""
import time
from tutor import config, deepseek, transcribe as t
config.WHISPER_LANGUAGE = 'en'
deepseek.set_setting('whisper_model', {model!r})
a = time.time(); t.download_model(); b = time.time()
r = t.transcribe({str(speech)!r}); c = time.time()
print('ok  voce', t.model_name(), f'download {{b-a:.0f}} s, audio {{r.duration:.0f}} s, trascritto in {{c-b:.0f}} s:', r.text[:120])
assert 'stroke' in r.text and r.words"""), flush=True)

    print("ok  aggiornamento preparato:", run(f"from tutor import release; print(release.install(open({str(HERE / 'prova/tutor-ai-aggiornamento.zip')!r}, 'rb').read()))"))
    # il tutor si ferma con il codice 75, come quando si preme «Aggiorna»: qui lo si imita chiudendo la finestra e riaprendo
    powershell("Get-CimInstance Win32_Process -Filter \"name='msedge.exe'\" | ? { $_.CommandLine -like '*Tutor AI*' } | % { Stop-Process -Id $_.ProcessId -Force -EA 0 }")
    wait("chiusa la finestra, si spegne tutto", lambda: not (HOME / "strumenti/indirizzo.txt").exists(), 40)
    os.startfile(link)
    wait("riaperto", server_up, 120)
    now = (HOME / "programma/VERSIONE").read_text().strip()
    assert int(now) > int(version), f"ancora versione {now}"
    print(f"ok  aggiornato dalla {version} alla {now}")
    time.sleep(12)
    photo("aggiornato.png")


if __name__ == "__main__":
    sys.exit(main())
