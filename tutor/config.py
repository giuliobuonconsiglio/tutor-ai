"""Configurazione letta da variabili d'ambiente / file .env."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
# Nelle copie condivise programma e dati stanno separati: gli aggiornamenti sostituiscono solo il programma.
SHARED = "TUTOR_HOME" in os.environ
HOME = Path(os.getenv("TUTOR_HOME", ROOT))
load_dotenv(HOME / ".env")

DATA_DIR = Path(os.getenv("TUTOR_DATA_DIR", HOME / "data"))
AUDIO_DIR = DATA_DIR / "audio"
DB_PATH = DATA_DIR / "tutor.db"
RUBRIC_PATH = Path(os.getenv("TUTOR_RUBRIC", ROOT / "rubric.json"))

# DeepSeek (API compatibile OpenAI)
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
# "deepseek-flash" = DeepSeek V4.1 Flash (ID ufficiale); in alternativa "deepseek-v4-pro".
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")

# Whisper
# "mlx" = mlx-whisper (veloce su Mac Apple Silicon), "faster" = faster-whisper (CPU/CUDA, ovunque)
WHISPER_BACKEND = os.getenv("WHISPER_BACKEND", "mlx" if sys.platform == "darwin" else "faster")
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "large-v3-turbo")
# Su Windows sempre il processore: con una scheda NVIDIA servirebbero librerie che quasi nessuno ha.
WHISPER_DEVICE = os.getenv("WHISPER_DEVICE", "cpu" if sys.platform == "win32" else "auto")
WHISPER_LANGUAGE = os.getenv("WHISPER_LANGUAGE", "it")


def save_key(key: str):
    """Scrive la chiave DeepSeek in .env (leggibile solo da chi usa questo computer) e la usa da subito."""
    global DEEPSEEK_API_KEY
    env = HOME / ".env"
    lines = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
    lines = [x for x in lines if not x.strip().startswith("DEEPSEEK_API_KEY=")] + [f"DEEPSEEK_API_KEY={key}"]
    tmp = env.with_name(".env.nuovo")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    tmp.replace(env)
    os.environ["DEEPSEEK_API_KEY"] = DEEPSEEK_API_KEY = key


for d in (DATA_DIR, AUDIO_DIR):
    d.mkdir(parents=True, exist_ok=True)
