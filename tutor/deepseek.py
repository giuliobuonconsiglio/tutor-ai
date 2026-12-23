"""Client DeepSeek condiviso (API compatibile OpenAI) con risposta JSON validata."""
from __future__ import annotations

import json
from typing import Callable

from . import config, usage


SETTINGS = config.DATA_DIR / "settings.json"

# Modelli noti (api-docs.deepseek.com). deepseek-flash punta sempre all'ultima V4.1 Flash.
KNOWN_MODELS = {
    "deepseek-flash": "DeepSeek V4.1 Flash · ultimo aggiornamento (attualmente 1214) · consigliato",
    "deepseek-v4-pro": "DeepSeek V4 Pro · più accurato, più costoso",
    "deepseek-v4-flash": "Nome legacy, oggi reindirizzato a V4.1 Flash",
}
DEFAULT_MODEL = "deepseek-flash"


def _settings() -> dict:
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except Exception:
        return {}


def current_model() -> str:
    """Modello scelto nell'app; altrimenti quello del file .env; altrimenti V4.1 Flash."""
    return _settings().get("deepseek_model") or config.DEEPSEEK_MODEL or DEFAULT_MODEL


def set_model(name: str):
    set_setting("deepseek_model", name)


def setting(key: str, default=None):
    return _settings().get(key, default)


def set_setting(key: str, value):
    s = _settings()
    s[key] = value
    SETTINGS.write_text(json.dumps(s), encoding="utf-8")


def list_api_models(cli=None) -> list[str]:
    """Modelli disponibili per la tua chiave (GET /models)."""
    cli = cli or client()
    return sorted(m.id for m in cli.models.list().data)


def check_key(key: str) -> str | None:
    """Prova una chiave prima di salvarla (non consuma token). Ritorna il credito, es. «4.32 USD», se DeepSeek lo dice."""
    from openai import OpenAI

    cli = OpenAI(api_key=key, base_url=config.DEEPSEEK_BASE_URL, timeout=20, max_retries=1)
    cli.models.list()
    try:
        infos = cli.get("/user/balance", cast_to=object)["balance_infos"]
        return ", ".join(f"{b['total_balance']} {b['currency']}" for b in infos) or None
    except Exception:
        return None


def explain_error(e: Exception) -> str:
    """Messaggio chiaro in italiano per gli errori più comuni dell'API."""
    code = getattr(e, "status_code", None) or getattr(getattr(e, "response", None), "status_code", None)
    msg = str(e)
    if code == 402 or "Insufficient Balance" in msg:
        return ("Credito DeepSeek esaurito (errore 402). Ricarica su https://platform.deepseek.com/top_up "
                "e riprova: bastano pochi dollari per un intero esame.")
    if code == 401 or "Authentication" in msg or "api key" in msg.lower():
        return "Chiave DeepSeek non valida (errore 401). Controllala in «Guida iniziale»."
    if code == 429:
        return "DeepSeek è sovraccarico o hai raggiunto il limite di richieste (errore 429). Riprova tra poco."
    if code and code >= 500:
        return f"DeepSeek non risponde in questo momento (errore {code}). Riprova tra qualche minuto."
    if "Manca DEEPSEEK_API_KEY" in msg:
        return "Manca la chiave DeepSeek: aggiungila in «Guida iniziale»."
    if "Connection" in type(e).__name__ or "connect" in msg.lower() or "timed out" in msg.lower():
        return "Impossibile collegarsi a DeepSeek: controlla la connessione a internet."
    if "senza un json utilizzabile" in msg or "risposta valida" in msg:
        return ("DeepSeek ha risposto più volte in modo vuoto o incompleto (capita ogni tanto, soprattutto nelle ore "
                "di punta). Riprova tra qualche minuto: le parti già lette sono salvate e non si ripagano.")
    return f"DeepSeek non è riuscito a completare la richiesta: {msg[:300]}"


def client():
    from openai import OpenAI

    if not config.DEEPSEEK_API_KEY:
        raise RuntimeError("Manca DEEPSEEK_API_KEY nel file .env")
    return OpenAI(api_key=config.DEEPSEEK_API_KEY, base_url=config.DEEPSEEK_BASE_URL)


def parse_json_text(content: str) -> dict:
    """JSON della risposta, anche se arriva dentro ```json … ``` o con testo attorno."""
    content = (content or "").strip()
    if not content:
        raise EmptyResponse("risposta vuota")
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        i, j = content.find("{"), content.rfind("}")
        if 0 <= i < j:
            return json.loads(content[i:j + 1])
        raise


class EmptyResponse(ValueError):
    """DeepSeek ha risposto senza testo (capita in modalità JSON) o con la risposta tagliata."""


MAX_OUTPUT_TOKENS = 64000


def json_call(system: str, user: str, validate: Callable[[dict], dict] = lambda d: d,
              cli=None, model: str | None = None, max_tokens: int = 16000, tries: int = 2,
              purpose: str = "", detail: str = "", effort: str | None = None,
              thinking: bool | None = None) -> dict:
    """Chiede a DeepSeek un oggetto JSON e lo valida. `effort` («low»/«high») regola quanto DeepSeek ragiona prima
    di rispondere, `thinking=False` spegne il ragionamento (lavori meccanici come trovare i titoli): il ragionamento conta nel limite `max_tokens`, quindi il limite deve lasciare spazio a entrambi.
    - risposta vuota (succede ogni tanto con la modalità JSON di DeepSeek): riprova la stessa domanda;
    - risposta tagliata dal limite di lunghezza (finish_reason «length»): riprova con un limite doppio;
    - JSON che non passa i controlli: rimanda a DeepSeek l'errore perché corregga (fino a `tries` volte).
    Gli errori dell'API (credito, chiave, rete) passano subito al chiamante."""
    cli = cli or client()
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    last_err, fixes, blanks = None, 0, 0
    while True:
        extra = {"reasoning_effort": effort} if effort else {}
        if thinking is not None:   # api-docs.deepseek.com/guides/thinking_mode: {"thinking": {"type": "disabled"}}
            extra["extra_body"] = {"thinking": {"type": "enabled" if thinking else "disabled"}}
        resp = cli.chat.completions.create(
            model=model or current_model(),
            messages=messages,
            response_format={"type": "json_object"},
            max_tokens=max_tokens,
            **extra,
        )
        usage.record(resp, model or current_model(), purpose, detail)
        choice = resp.choices[0]
        content = choice.message.content or ""
        finish = getattr(choice, "finish_reason", None)
        try:
            if finish == "length":
                raise EmptyResponse(f"risposta tagliata dal limite di {max_tokens} token")
            out = validate(parse_json_text(content))
            out["modello_usato"] = getattr(resp, "model", None) or (model or current_model())
            return out
        except EmptyResponse as e:      # vuota o tagliata: stessa domanda, più spazio
            last_err, blanks = e, blanks + 1
            if finish == "length":
                max_tokens = min(max_tokens * 2, MAX_OUTPUT_TOKENS)
            if blanks >= 4:
                break
        except (json.JSONDecodeError, ValueError, KeyError, TypeError) as e:
            last_err, fixes = e, fixes + 1
            if fixes >= tries:
                break
            messages = messages + [{"role": "assistant", "content": content},
                                   {"role": "user", "content": f"Risposta non valida ({e}). Rispondi solo con il json completo e corretto."}]
    if isinstance(last_err, EmptyResponse):
        raise RuntimeError(f"DeepSeek ha risposto {blanks} volte senza un json utilizzabile ({last_err})")
    raise RuntimeError(f"DeepSeek non ha restituito una risposta valida: {last_err}")


def check_model(cli=None, model: str | None = None) -> str:
    """Chiamata minima per sapere quale modello risponde davvero (campo "model" della risposta)."""
    cli = cli or client()
    resp = cli.chat.completions.create(model=model or current_model(),
                                       messages=[{"role": "user", "content": "Rispondi solo: ok"}],
                                       max_tokens=5)
    usage.record(resp, model or current_model(), "verifica modello")
    return getattr(resp, "model", "") or ""


def is_v41_flash(name: str) -> bool:
    n = (name or "").lower().replace("_", "-")
    return "flash" in n and ("4.1" in n or "v4-1" in n or n in ("deepseek-flash",))
