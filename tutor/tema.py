"""Tema dell'app: chiaro, scuro o automatico (come il computer).
I colori stanno in theme.toml. Con «chiaro» o «scuro» Streamlit riceve un tema solo, quindi cambiano insieme pagina, tabelle, grafici e lettore."""
from __future__ import annotations

import tomllib
from pathlib import Path

from streamlit import config as st_config

from . import deepseek

NAMES = {"auto": "Auto", "chiaro": "Chiaro", "scuro": "Scuro"}
SCHEMES = {"auto": "light dark", "chiaro": "light", "scuro": "dark"}


def current() -> str:
    t = deepseek.setting("tema")
    return t if t in NAMES else "auto"


def choose(name: str):
    deepseek.set_setting("tema", name)


def options(name: str) -> dict:
    """Le opzioni «theme.…» di Streamlit per il tema scelto."""
    theme = tomllib.loads((Path(__file__).parent / "theme.toml").read_text(encoding="utf-8"))["theme"]
    both = {b: theme.pop(b) for b in ("light", "dark")}
    if name != "auto":
        base = {"chiaro": "light", "scuro": "dark"}[name]
        theme |= {"base": base, **both[base]}
        both = {}
    out = {}

    def flat(d: dict, prefix: str):
        for k, v in d.items():
            flat(v, f"{prefix}.{k}") if isinstance(v, dict) else out.update({f"{prefix}.{k}": v})
    flat(theme | both, "theme")
    return out


def apply() -> bool:
    """Dà a Streamlit i colori del tema scelto. Vero se sono cambiati: la pagina li riceve all'esecuzione successiva."""
    want, changed = options(current()), False
    for key in st_config.get_config_options():
        if key.startswith("theme.") and st_config.get_option(key) != want.get(key):
            st_config.set_option(key, want.get(key))
            changed = True
    return changed
