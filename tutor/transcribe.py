"""Trascrizione con Whisper e timestamp parola per parola.

Whisper tende a "ripulire" il parlato eliminando ehm/uhm: per misurare la fluenza
gli passiamo un prompt iniziale pieno di riempitivi, che lo spinge a trascriverli.
"""
from __future__ import annotations

import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Callable

from . import config, deepseek

FILLER_PROMPT = (
    "Ehm, allora... uhm, la, la cellula, cioè, ehm, praticamente il... mmh, "
    "il nucleo contiene, eh, il DNA. Diciamo che, ehm..."
)


@dataclass
class Word:
    text: str
    start: float
    end: float
    prob: float = 1.0


@dataclass
class Transcript:
    text: str
    words: list[Word] = field(default_factory=list)
    duration: float = 0.0
    language: str = "it"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Transcript":
        return cls(text=d["text"], words=[Word(**w) for w in d["words"]],
                   duration=d["duration"], language=d.get("language", "it"))


# Senza chip Apple Whisper gira sul processore: per i computer lenti c'è un modello più leggero.
FASTER = {"large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo", "small": "Systran/faster-whisper-small"}
_faster_model = (None, None)    # (nome, modello già caricato)


def model_name() -> str:
    return (deepseek.setting("whisper_model") if config.WHISPER_BACKEND != "mlx" else None) or config.WHISPER_MODEL


def _plain_path(path: str) -> str:
    """Su Windows la libreria di Whisper non apre cartelle con lettere accentate (es. il nome utente): usa il nome breve."""
    if sys.platform != "win32" or path.isascii():
        return path
    import ctypes
    out = ctypes.create_unicode_buffer(1024)
    return out.value if ctypes.windll.kernel32.GetShortPathNameW(path, out, len(out)) else path


def _transcribe_faster(path: str) -> Transcript:
    global _faster_model
    from faster_whisper import WhisperModel

    name = model_name()
    if _faster_model[0] != name:
        _faster_model = (None, None)    # libera la memoria del modello precedente
        if not model_ready():
            download_model()
        _faster_model = (name, WhisperModel(_plain_path(_local_model()), device=config.WHISPER_DEVICE, compute_type="int8",
                                            cpu_threads=min(8, max(4, (os.cpu_count() or 4) // 2))))
    segments, info = _faster_model[1].transcribe(
        path,
        language=config.WHISPER_LANGUAGE,
        beam_size=1,                    # come mlx-whisper, e sul processore è molto più veloce
        word_timestamps=True,
        initial_prompt=FILLER_PROMPT,
        vad_filter=False,               # le pause ci servono: non tagliarle
        condition_on_previous_text=False,  # riduce allucinazioni/ripetizioni
    )
    words, texts = [], []
    for seg in segments:
        texts.append(seg.text)
        for w in seg.words or []:
            words.append(Word(w.word.strip(), float(w.start), float(w.end), float(w.probability)))
    return Transcript(" ".join(t.strip() for t in texts), words, float(info.duration), info.language)


def _transcribe_mlx(path: str) -> Transcript:
    import mlx_whisper

    res = mlx_whisper.transcribe(
        path,
        path_or_hf_repo=_repo(),
        language=config.WHISPER_LANGUAGE,
        word_timestamps=True,
        initial_prompt=FILLER_PROMPT,
        condition_on_previous_text=False,
    )
    words = []
    for seg in res.get("segments", []):
        for w in seg.get("words", []):
            words.append(Word(w["word"].strip(), float(w["start"]), float(w["end"]),
                              float(w.get("probability", 1.0))))
    duration = words[-1].end if words else 0.0
    if res.get("segments"):
        duration = max(duration, float(res["segments"][-1]["end"]))
    return Transcript(res.get("text", "").strip(), words, duration, res.get("language", "it"))


def _ensure_ffmpeg():
    """Whisper chiama il programma «ffmpeg»: se il Mac non ce l'ha usa quello incluso in imageio-ffmpeg."""
    if shutil.which("ffmpeg"):
        return
    try:
        import imageio_ffmpeg
    except ImportError:
        return
    link = config.DATA_DIR / "bin" / "ffmpeg"
    link.parent.mkdir(exist_ok=True)
    link.unlink(missing_ok=True)
    link.symlink_to(imageio_ffmpeg.get_ffmpeg_exe())
    os.environ["PATH"] = f"{link.parent}{os.pathsep}{os.environ.get('PATH', '')}"


def _repo() -> str:
    name = model_name()
    if config.WHISPER_BACKEND != "mlx":
        return FASTER.get(name, name if "/" in name else f"Systran/faster-whisper-{name}")
    return name if "/" in name else f"mlx-community/whisper-{name}"


def _local_model() -> str:
    from huggingface_hub import snapshot_download
    return snapshot_download(_repo(), local_files_only=True)


def model_ready() -> bool:
    """Il modello di Whisper è già su questo computer?"""
    try:
        folder = Path(_local_model())
        return any(folder.glob("*.bin")) or any(folder.glob("*.safetensors")) or any(folder.glob("*.npz"))
    except Exception:
        return False


def _size(folder: Path) -> int:
    total = 0
    for f in folder.glob("*"):
        try:
            total += f.stat().st_size
        except OSError:             # file temporaneo sparito mentre lo si guardava
            pass
    return total


def download_model(progress: Callable[[float], None] = lambda f: None):
    """Scarica il modello (una volta sola); `progress` riceve la parte già scaricata, da 0 a 1."""
    from huggingface_hub import HfApi, constants, snapshot_download
    total = sum(f.size or 0 for f in HfApi().model_info(_repo(), files_metadata=True).siblings) or 1
    folder = Path(constants.HF_HUB_CACHE) / ("models--" + _repo().replace("/", "--")) / "blobs"
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(snapshot_download, _repo())
        while not job.done():
            progress(min(0.99, _size(folder) / total))
            time.sleep(0.5)
        job.result()


def transcribe(path: str) -> Transcript:
    if config.WHISPER_BACKEND == "mlx":
        _ensure_ffmpeg()
        return _transcribe_mlx(path)
    return _transcribe_faster(path)
