"""Registro del consumo di token DeepSeek e stima dei costi."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,              -- ora locale
    model TEXT,
    purpose TEXT,
    detail TEXT,
    prompt_tokens INTEGER DEFAULT 0,
    cache_hit_tokens INTEGER DEFAULT 0,
    cache_miss_tokens INTEGER DEFAULT 0,
    completion_tokens INTEGER DEFAULT 0,
    reasoning_tokens INTEGER DEFAULT 0,
    peak INTEGER DEFAULT 0,
    cost_usd REAL
);
"""

# Listino DeepSeek in $ per 1M token, tariffa di punta (api-docs.deepseek.com/quick_start/pricing,
# dicembre 2026). Fuori punta costa la metà. Modificabile dalla pagina 📊 Consumo token.
DEFAULT_PRICES = {
    "deepseek-flash": {"cache_hit": 0.006, "cache_miss": 0.30, "output": 1.20},
    "deepseek-v4-flash": {"cache_hit": 0.006, "cache_miss": 0.30, "output": 1.20},
    "deepseek-v4-pro": {"cache_hit": 0.044, "cache_miss": 1.32, "output": 3.96},
}
PRICES_FILE = config.DATA_DIR / "prices.json"


def _con(path=None):
    con = sqlite3.connect(path or config.DB_PATH)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def prices() -> dict:
    try:
        return {**DEFAULT_PRICES, **json.loads(PRICES_FILE.read_text(encoding="utf-8"))}
    except Exception:
        return dict(DEFAULT_PRICES)


def save_prices(p: dict):
    PRICES_FILE.write_text(json.dumps(p, indent=1), encoding="utf-8")


def is_peak(when_utc: datetime) -> bool:
    """Fascia di punta DeepSeek: lun-ven 01-04 e 06-10 UTC (festività cinesi escluse, qui ignorate)."""
    return when_utc.weekday() < 5 and (1 <= when_utc.hour < 4 or 6 <= when_utc.hour < 10)


def _price_for(model: str, p: dict) -> dict | None:
    if model in p:
        return p[model]
    m = (model or "").lower()
    for key in ("pro", "flash"):
        if key in m:
            return next((v for k, v in p.items() if key in k), None)
    return None


def cost(model, hit, miss, out, peak, p=None) -> float | None:
    pr = _price_for(model, p or prices())
    if not pr:
        return None
    c = (hit * pr["cache_hit"] + miss * pr["cache_miss"] + out * pr["output"]) / 1_000_000
    return c if peak else c / 2


def record(resp, model: str, purpose: str = "", detail: str = "", path=None):
    """Salva i token di una risposta dell'API (oggetto openai ChatCompletion)."""
    u = getattr(resp, "usage", None)
    if u is None:
        return
    g = lambda o, k: (getattr(o, k, None) if o is not None else None) or 0  # noqa: E731
    prompt, out = g(u, "prompt_tokens"), g(u, "completion_tokens")
    hit = g(u, "prompt_cache_hit_tokens") or g(getattr(u, "prompt_tokens_details", None), "cached_tokens")
    miss = g(u, "prompt_cache_miss_tokens") or max(prompt - hit, 0)
    reasoning = g(getattr(u, "completion_tokens_details", None), "reasoning_tokens")
    now_utc = datetime.now(timezone.utc)
    peak = is_peak(now_utc)
    name = getattr(resp, "model", None) or model
    try:
        con = _con(path)
        con.execute("INSERT INTO usage(ts, model, purpose, detail, prompt_tokens, cache_hit_tokens, cache_miss_tokens, "
                    "completion_tokens, reasoning_tokens, peak, cost_usd) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (datetime.now().isoformat(timespec="seconds"), name, purpose, detail[:200], prompt, hit, miss,
                     out, reasoning, int(peak), cost(model, hit, miss, out, peak)))
        con.commit()
        con.close()
    except Exception:
        pass  # il registro non deve mai bloccare una valutazione


def rows(path=None) -> list[dict]:
    con = _con(path)
    out = [dict(r) for r in con.execute("SELECT * FROM usage ORDER BY ts")]
    con.close()
    return out


def clear(path=None):
    con = _con(path)
    con.execute("DELETE FROM usage")
    con.commit()
    con.close()
