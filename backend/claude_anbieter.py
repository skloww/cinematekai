"""Claude (Anthropic) ueber das offizielle Python-SDK (Paket ``anthropic``).

Warum eine eigene Datei: llm_client.py spricht das OpenAI-Format und Ollama
ueber httpx. Claude laeuft ueber Anthropics SDK. Es kennt das aktuelle
Anfrageformat (API-Version 2026-10-21), wiederholt bei Ratenbegrenzung und
Ueberlastung selbst und liefert Fehler mit Art und Status. llm_client.py
bleibt fuer Anfrageplaetze, Rueckfall und KI-Protokoll zustaendig und ruft
nur ``antwort``, ``strom`` und ``modelle`` von hier.

Was bei Claude anders ist als bei den anderen Anbietern:
  * Keine Temperatur. Mit API-Version 2026-10-21 lehnt die API
    ``temperature`` bei jedem Modell ab; die aktuellen Modelle nahmen auch
    vorher nur den Standardwert an.
  * Denken: Die aktuellen Modelle waehlen die Denktiefe selbst (adaptiv).
    Gesteuert wird nur der Aufwand (``effort``): im Chat ``low``, damit die
    ersten Worte schnell kommen, sonst ``medium`` - ausser der Aufrufer
    verlangt eine Stufe (``reasoning_effort`` in ``extra``, wie der Kurator
    beim zweiten Versuch). Aeltere Modelle ohne Aufwand-Stufen lehnen das
    Feld mit 400 ab; dann geht es ohne weiter, gemerkt je Modell.
  * Ablehnungen: Lehnt das Modell eine Anfrage ab (``stop_reason`` "refusal"),
    ist das ein Fehler, und llm_client nimmt den Rueckfall. Bei den Modellen,
    die es koennen, springt vorher Anthropics eigener Ersatz ein
    (``fallbacks: "default"``, Beta): ein anderes Claude-Modell beantwortet
    dieselbe Anfrage im selben Aufruf, abgerechnet zu dessen Preisen.
  * Immer gestreamt, auch wenn nur die fertige Antwort gebraucht wird: ohne
    Strom laufen lange Denkphasen in Zeitgrenzen.
  * Fehler gehen als httpx-Fehler weiter (HTTPStatusError, ReadTimeout,
    ConnectError). Daran erkennen Kurator, Einstellungen und KI-Protokoll
    die Art des Fehlers, wie bei allen anderen Anbietern. Der Schluessel
    wird vorher aus jedem Text entfernt.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Iterator

import anthropic
import httpx

import texte
from anbieter import AnbieterFehler, Verbindung, fehlertext

log = logging.getLogger("cinematekai.claude")

# Obergrenze fuer eine Antwort. Die aktuellen Modelle schaffen 128K, aeltere
# weniger; meldet ein Modell eine kleinere Grenze, wird sie gemerkt.
HOECHSTENS_AUSGABE = 64000

# Modelle, bei denen Anthropics Ersatz bei Ablehnung verfuegbar ist.
_MIT_ERSATZ = ("claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5",
               "claude-sonnet-5-5")
_ERSATZ_BETA = "server-side-fallback-2026-07-01"
_AUFWAND = ("low", "medium", "high", "xhigh", "max")

# Fehler mitten im Strom kommen mit Status 200; die Art sagt, was es war.
_STATUS_NACH_ART = {
    "invalid_request_error": 400, "authentication_error": 401, "billing_error": 402,
    "permission_error": 403, "not_found_error": 404, "request_too_large": 413,
    "rate_limit_error": 429, "api_error": 500, "overloaded_error": 529,
}

_T = {
    "de": {
        "abgelehnt": "{name}: Das Modell hat die Anfrage abgelehnt{art}.",
        "zeit": "{name}: keine Antwort innerhalb der Zeitgrenze",
        "verbindung": "{name} nicht erreichbar: {fehler}",
        "json": "Antworte ausschliesslich mit einem gueltigen JSON-Objekt, ohne Text "
                "davor oder danach.",
        "beginn": "(Beginn des Gespraechs)",
    },
    "en": {
        "abgelehnt": "{name}: the model declined the request{art}.",
        "zeit": "{name}: no response within the time limit",
        "verbindung": "{name} not reachable: {fehler}",
        "json": "Reply only with a valid JSON object, with no text before or after it.",
        "beginn": "(Start of the conversation)",
    },
}


def _t(schluessel: str, **werte) -> str:
    return texte.waehle(_T, schluessel, **werte)


class Abgelehnt(AnbieterFehler):
    """Das Modell hat die Anfrage abgelehnt (``stop_reason`` "refusal")."""


# ---------------------------------------------------------------------------
# Verbindung und Anfrage
# ---------------------------------------------------------------------------

def _basis(url: str) -> str:
    """Die Vorlage nennt ``https://api.anthropic.com/v1``; das SDK haengt
    ``/v1/...`` selbst an und braucht die Adresse ohne."""
    url = (url or "").strip().rstrip("/")
    return url[:-3] if url.endswith("/v1") else url


def _client(v: Verbindung, lesen: float) -> anthropic.Anthropic:
    # ``lesen`` gilt fuer Stille zwischen zwei Stuecken, nicht fuer die
    # Gesamtdauer - wie bei den httpx-Aufrufen in llm_client.py.
    return anthropic.Anthropic(
        api_key=v.schluessel, base_url=_basis(v.url), max_retries=2,
        timeout=anthropic.Timeout(lesen, connect=15.0, write=30.0, pool=15.0))


def _nachrichten(messages: list[dict], json_mode: bool) -> tuple[str, list[dict]]:
    """Systemtext getrennt, Verlauf mit abwechselnden Rollen, Beginn beim Nutzer."""
    system = [str(m.get("content") or "") for m in messages if m.get("role") == "system"]
    verlauf: list[dict] = []
    for m in messages:
        if m.get("role") == "system":
            continue
        inhalt = str(m.get("content") or "")
        if not inhalt.strip():
            continue        # leere Textbloecke lehnt die API ab
        rolle = "assistant" if m.get("role") == "assistant" else "user"
        if verlauf and verlauf[-1]["role"] == rolle:
            verlauf[-1]["content"] += "\n\n" + inhalt
        else:
            verlauf.append({"role": rolle, "content": inhalt})
    if not verlauf or verlauf[0]["role"] != "user":
        verlauf.insert(0, {"role": "user", "content": _t("beginn")})
    text = "\n\n".join(s for s in system if s.strip())
    if json_mode:
        text += ("\n\n" if text else "") + _t("json")
    return text, verlauf


def _aufwand(extra: dict | None, standard: str) -> str:
    wert = str((extra or {}).get("reasoning_effort") or "").lower()
    return wert if wert in _AUFWAND else standard


def _anfrage(model: str, messages: list[dict], *, max_tokens: int, json_mode: bool,
             aufwand: str, eigen: dict, cache: bool = False) -> dict:
    system, verlauf = _nachrichten(messages, json_mode)
    grenze = int(eigen.get("max_tokens_cap") or HOECHSTENS_AUSGABE)
    p: dict = {"model": model, "messages": verlauf,
               "max_tokens": max(1, min(int(max_tokens), HOECHSTENS_AUSGABE, grenze))}
    if system:
        p["system"] = system
    if aufwand and not eigen.get("ohne_aufwand"):
        p["output_config"] = {"effort": aufwand}
    if cache and not eigen.get("ohne_cache"):
        # Im Chat wiederholt sich der Anfang (Systemtext, bisheriger Verlauf)
        # von Frage zu Frage; gelesen aus dem Cache kostet er ein Zehntel.
        p["cache_control"] = {"type": "ephemeral"}
    if model.startswith(_MIT_ERSATZ) and not eigen.get("ohne_ersatz"):
        p["betas"] = [_ERSATZ_BETA]
        p["fallbacks"] = "default"
    return p


def _oeffnen(c: anthropic.Anthropic, p: dict):
    if "betas" in p:
        return c.beta.messages.stream(**p)
    return c.messages.stream(**p)


def _lernen(e: anthropic.BadRequestError, p: dict, eigen: dict) -> bool:
    """400-Meldung lesen und die naechste Anfrage anpassen. True, wenn sich
    etwas geaendert hat und ein neuer Versuch lohnt."""
    t = f"{getattr(e, 'message', '')} {getattr(e, 'body', '')}".lower()
    neu = False
    if "output_config" in p and ("effort" in t or "output_config" in t):
        eigen["ohne_aufwand"] = neu = True
    if "fallbacks" in p and ("fallback" in t or "beta" in t):
        eigen["ohne_ersatz"] = neu = True
    if "cache_control" in p and "cache_control" in t:
        eigen["ohne_cache"] = neu = True
    if "max_tokens" in t:
        m = re.search(r"(?:at most|maximum(?: value)?(?: is)?|up to|<=|>)\s*(\d{3,7})", t)
        if m and int(m.group(1)) < p["max_tokens"]:
            eigen["max_tokens_cap"] = int(m.group(1))
            neu = True
    return neu


def _ohne_schluessel(v: Verbindung, text: str) -> str:
    text = (text or "").strip().replace("\n", " ")
    return text.replace(v.schluessel, "•••") if v.schluessel else text


def _als_httpx(v: Verbindung, e: Exception) -> Exception:
    """SDK-Fehler in die Fehlerarten uebersetzen, die der Rest der App kennt."""
    anfrage = httpx.Request("POST", f"{_basis(v.url)}/v1/messages")
    if isinstance(e, anthropic.APITimeoutError):
        return httpx.ReadTimeout(_t("zeit", name=v.name), request=anfrage)
    if isinstance(e, anthropic.APIConnectionError):
        return httpx.ConnectError(_t("verbindung", name=v.name,
                                     fehler=_ohne_schluessel(v, str(e))), request=anfrage)
    if isinstance(e, anthropic.APIStatusError):
        status = int(getattr(e, "status_code", 0) or 0)
        if status < 400:
            status = _STATUS_NACH_ART.get(str(getattr(e, "type", "") or ""), 502)
        roh = _ohne_schluessel(v, str(getattr(e, "message", "") or e))
        antwort = httpx.Response(status, text=roh[:2000], request=anfrage)
        return httpx.HTTPStatusError(fehlertext(v, status, roh), request=anfrage,
                                     response=antwort)
    return e


def _nutzung(msg) -> dict:
    u = getattr(msg, "usage", None)
    if u is None:
        return {}
    ein = sum(int(getattr(u, f, 0) or 0) for f in
              ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    return {"ein": ein, "aus": getattr(u, "output_tokens", None),
            "cache_gelesen": getattr(u, "cache_read_input_tokens", None)}


def _pruefe_ablehnung(v: Verbindung, msg) -> None:
    if getattr(msg, "stop_reason", None) != "refusal":
        return
    details = getattr(msg, "stop_details", None)
    art = getattr(details, "category", None) if details is not None else None
    raise Abgelehnt(_t("abgelehnt", name=v.name, art=f" ({art})" if art else ""))


# ---------------------------------------------------------------------------
# Aufrufe fuer llm_client.py
# ---------------------------------------------------------------------------

def antwort(v: Verbindung, model: str, messages: list[dict], *, max_tokens: int,
            timeout: float, json_mode: bool, extra: dict | None,
            eigen: dict) -> tuple[str, dict, str]:
    """Fertige Antwort: (Text, Nutzung, stop_reason). Der Text kann leer
    sein; das bewertet der Aufrufer."""
    t0 = time.monotonic()
    aufwand = _aufwand(extra, "medium")
    msg = None
    with _client(v, timeout) as c:
        for _ in range(5):
            p = _anfrage(model, messages, max_tokens=max_tokens, json_mode=json_mode,
                         aufwand=aufwand, eigen=eigen)
            try:
                with _oeffnen(c, p) as s:
                    msg = s.get_final_message()
                break
            except anthropic.BadRequestError as e:
                if _lernen(e, p, eigen):
                    continue
                raise _als_httpx(v, e) from e
            except anthropic.APIError as e:
                raise _als_httpx(v, e) from e
    if msg is None:
        raise AnbieterFehler(fehlertext(v, 400, "Anfrage nach mehreren Anpassungen abgelehnt"))
    nutzung = _nutzung(msg)
    log.info("%s %s: %s Prompt-, %s Antwort-Tokens, Ende=%s, %.0fs", v.name, model,
             nutzung.get("ein"), nutzung.get("aus"), msg.stop_reason, time.monotonic() - t0)
    _pruefe_ablehnung(v, msg)
    text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    return text, nutzung, str(msg.stop_reason or "")


def strom(v: Verbindung, model: str, messages: list[dict], *, max_tokens: int,
          read_timeout: float, eigen: dict, nutzung: dict) -> Iterator[str]:
    """Sichtbarer Antworttext Stueck fuer Stueck. ``nutzung`` wird am Ende
    gefuellt (fuer das KI-Protokoll)."""
    geliefert = False
    with _client(v, read_timeout) as c:
        for _ in range(5):
            p = _anfrage(model, messages, max_tokens=max_tokens, json_mode=False,
                         aufwand="low", eigen=eigen, cache=True)
            try:
                with _oeffnen(c, p) as s:
                    for text in s.text_stream:
                        if text:
                            geliefert = True
                            yield text
                    msg = s.get_final_message()
            except anthropic.BadRequestError as e:
                if not geliefert and _lernen(e, p, eigen):
                    continue
                raise _als_httpx(v, e) from e
            except anthropic.APIError as e:
                raise _als_httpx(v, e) from e
            nutzung.update(_nutzung(msg))
            _pruefe_ablehnung(v, msg)
            return
    raise AnbieterFehler(fehlertext(v, 400, "Anfrage nach mehreren Anpassungen abgelehnt"))


def modelle(v: Verbindung, timeout: float = 20.0) -> list[str]:
    """Namen der Modelle fuer die Vorschlagsliste im Formular."""
    try:
        with _client(v, timeout) as c:
            namen = [m.id for m in c.models.list(limit=1000)]
    except anthropic.APIError as e:
        fehler = _als_httpx(v, e)
        raise AnbieterFehler(str(fehler)) from e
    return sorted(set(n for n in namen if n), key=str.lower)
