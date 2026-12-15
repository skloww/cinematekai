"""Test Paket 16 (12/2026): Claude ueber Anthropics offizielles SDK.

Aufruf (Python 3.11-venv mit backend/requirements.txt, inkl. anthropic):
    python test_paket16.py

Ein kleiner nachgemachter Anthropic-Server (SSE wie /v1/messages, dazu
/v1/models) und ein OpenAI-Rueckfall laufen lokal; es geht nichts ins Netz
und es kostet nichts.

Geprueft:
  * complete/stream ueber llm_client mit Anbieter "anthropic": Antwort,
    Anfrage ohne temperature/top_p/top_k, API-Version 2026-10-21, Systemtext
    getrennt, Aufwand (medium, low im Chat, reasoning_effort aus extra),
    JSON-Hinweis, Cache nur im Chat, Ersatz bei Ablehnung (Beta-Kopf +
    fallbacks "default") nur bei den Modellen, die es koennen, Pfad
    /v1/messages (nicht /v1/v1/...).
  * Lernen aus 400: Aufwand-Stufe unbekannt -> ohne weiter (und gemerkt),
    max_tokens-Grenze -> gemerkt; "Prompt zu lang" -> httpx.HTTPStatusError
    400 fuer den Kurator.
  * Fehler: 401 ohne Schluessel im Text, Fehler mitten im Strom -> 529,
    Ablehnung -> Rueckfall (complete und stream) bzw. Abgelehnt.
  * Modellliste und Verbindungstest ueber das SDK; abgebrochener Strom gibt
    den Anfrageplatz frei.
  * Statisch: nur claude_anbieter.py importiert das SDK, requirements fest.
"""
import _aufbau  # noqa: F401  (setzt Datenordner, Pfade)
from _aufbau import pruefe, ende

import json  # noqa: E402
import threading  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402
from pathlib import Path  # noqa: E402
from urllib.parse import urlparse  # noqa: E402

import httpx  # noqa: E402

from database import init_db  # noqa: E402
import migrations  # noqa: E402
import settings  # noqa: E402
import anbieter  # noqa: E402
import llm_client  # noqa: E402
import claude_anbieter  # noqa: E402

init_db()
migrations.run_migrations()

import ki_protokoll  # noqa: E402
PROTOKOLL: list[dict] = []
_erfassen = ki_protokoll.erfassen


def _mitschreiben(**kw):
    PROTOKOLL.append(kw)
    return _erfassen(**kw)


ki_protokoll.erfassen = _mitschreiben

SCHLUESSEL = "sk-ant-test-GEHEIM-0123456789"
ANFRAGEN: list[dict] = []
SZENARIO = {"name": "ok"}


def sse(ereignisse) -> bytes:
    return b"".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode() for e in ereignisse)


def nachricht(model, teile, ende_grund="end_turn", details=None, fehler=None):
    ev = [{"type": "message_start", "message": {
        "id": "msg_test", "type": "message", "role": "assistant", "model": model,
        "content": [], "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": 120, "output_tokens": 1, "cache_read_input_tokens": 30,
                  "cache_creation_input_tokens": 0}}}]
    if teile:
        ev.append({"type": "content_block_start", "index": 0,
                   "content_block": {"type": "text", "text": ""}})
        for t in teile:
            ev.append({"type": "content_block_delta", "index": 0,
                       "delta": {"type": "text_delta", "text": t}})
    if fehler:
        ev.append({"type": "error", "error": {"type": fehler, "message": "Overloaded"}})
        return sse(ev)
    if teile:
        ev.append({"type": "content_block_stop", "index": 0})
    delta = {"stop_reason": ende_grund, "stop_sequence": None}
    if details:
        delta["stop_details"] = details
    ev.append({"type": "message_delta", "delta": delta, "usage": {"output_tokens": 42}})
    ev.append({"type": "message_stop"})
    return sse(ev)


class Nachbau(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _antwort(self, status, inhalt: bytes, art="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", art)
        self.send_header("Content-Length", str(len(inhalt)))
        self.end_headers()
        self.wfile.write(inhalt)

    def _fehler(self, status, art, text):
        self._antwort(status, json.dumps({"type": "error", "error": {"type": art,
                                                                     "message": text}}).encode())

    def _key_ok(self):
        h = {k.lower(): v for k, v in self.headers.items()}
        return h.get("x-api-key") == SCHLUESSEL or h.get("authorization") == f"Bearer {SCHLUESSEL}"

    def do_GET(self):
        pfad = urlparse(self.path).path
        ANFRAGEN.append({"methode": "GET", "pfad": pfad,
                         "kopf": {k.lower(): v for k, v in self.headers.items()}})
        if pfad != "/v1/models":
            return self._fehler(404, "not_found_error", "nicht da")
        if not self._key_ok():
            return self._fehler(401, "authentication_error", f"invalid x-api-key {SCHLUESSEL[:0]}")
        daten = [{"type": "model", "id": i, "display_name": i, "created_at": "2026-01-01T00:00:00Z"}
                 for i in ("claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5")]
        self._antwort(200, json.dumps({"data": daten, "has_more": False, "first_id": daten[0]["id"],
                                       "last_id": daten[-1]["id"]}).encode())

    def do_POST(self):
        pfad = urlparse(self.path).path
        roh = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.loads(roh or b"{}")
        ANFRAGEN.append({"methode": "POST", "pfad": pfad, "query": urlparse(self.path).query,
                         "kopf": {k.lower(): v for k, v in self.headers.items()}, "body": body})
        if pfad.endswith("/chat/completions"):          # OpenAI-Rueckfall
            if body.get("stream"):
                teile = [{"choices": [{"delta": {"content": "Rueckfall"}}]},
                         {"choices": [{"delta": {"content": "-Strom"}}]}]
                inhalt = b"".join(f"data: {json.dumps(t)}\n\n".encode() for t in teile) + b"data: [DONE]\n\n"
                return self._antwort(200, inhalt, "text/event-stream")
            return self._antwort(200, json.dumps({
                "choices": [{"message": {"content": "Rueckfall-Antwort"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2}}).encode())
        if pfad != "/v1/messages":
            return self._fehler(404, "not_found_error", f"falscher Pfad {pfad}")
        if not self._key_ok():
            return self._fehler(401, "authentication_error",
                                f"invalid x-api-key: {self.headers.get('x-api-key') or ''}"
                                f"{self.headers.get('authorization') or ''}")
        s = SZENARIO["name"]
        m = body.get("model", "")
        if s == "aufwand400" and "output_config" in body:
            return self._fehler(400, "invalid_request_error",
                                "output_config.effort: Extra inputs are not permitted for this model")
        if s == "grenze" and int(body.get("max_tokens") or 0) > 32000:
            return self._fehler(400, "invalid_request_error",
                                f"max_tokens: {body['max_tokens']} > 32000, which is the maximum "
                                f"allowed number of output tokens for {m}")
        if s == "zu_lang":
            return self._fehler(400, "invalid_request_error",
                                "prompt is too long: 250000 tokens > 200000 maximum")
        if s == "falscher_schluessel":
            return self._fehler(401, "authentication_error",
                                f"invalid x-api-key: {SCHLUESSEL}")
        if s == "ablehnung":
            inhalt = nachricht(m, [], "refusal", {"type": "refusal", "category": "cyber",
                                                  "explanation": "test"})
        elif s == "fehler_mitten":
            inhalt = nachricht(m, ["Erster Teil"], fehler="overloaded_error")
        elif s == "json":
            inhalt = nachricht(m, ['{"ok": ', "true}"])
        else:
            inhalt = nachricht(m, ["Hallo", " Welt"])
        self._antwort(200, inhalt, "text/event-stream")


server = ThreadingHTTPServer(("127.0.0.1", 0), Nachbau)
threading.Thread(target=server.serve_forever, daemon=True).start()
BASIS = f"http://127.0.0.1:{server.server_address[1]}"


def einrichten(modell="claude-sonnet-5-5", rueckfall=False):
    settings.speichern("llm", {"provider": "anthropic", "url": f"{BASIS}/v1", "api_key": SCHLUESSEL,
                               "model": modell, "parallel": 1, "context_tokens": 200000})
    if rueckfall:
        settings.speichern("llm_fallback", {"provider": "custom", "url": f"{BASIS}/oa/v1",
                                            "api_key": "oa-test", "model": "rueckfall-modell",
                                            "context_tokens": 32768})
    else:
        settings.speichern("llm_fallback", {"provider": "", "url": "", "api_key": None, "model": ""})
    llm_client._eigen.clear()


def letzte(n=1):
    return [a for a in ANFRAGEN if a["methode"] == "POST" and a["pfad"] == "/v1/messages"][-n:]


MSG = [{"role": "system", "content": "Du bist der Kurator."},
       {"role": "user", "content": "Katalog ..."},
       {"role": "user", "content": "Welche drei Filme?"}]

# ---------------------------------------------------------------------------
print("[complete ueber das SDK]")
einrichten()
SZENARIO["name"] = "ok"
text = llm_client.complete(MSG, temperature=0.6, max_tokens=8000, allow_fallback=False)
a = letzte()[0]
b = a["body"]
pruefe(text == "Hallo Welt", f"Antwort ({text!r})")
pruefe(not ({"temperature", "top_p", "top_k"} & set(b)), f"ohne Temperatur ({sorted(b)})")
pruefe(a["kopf"].get("anthropic-version") == "2026-10-21",
       f"API-Version ({a['kopf'].get('anthropic-version')})")
pruefe(b.get("system") == "Du bist der Kurator.", "Systemtext getrennt")
pruefe([m["role"] for m in b["messages"]] == ["user"]
       and b["messages"][0]["content"] == "Katalog ...\n\nWelche drei Filme?",
       "zwei Nutzernachrichten zusammengelegt")
pruefe(b.get("output_config") == {"effort": "medium"}, f"Aufwand medium ({b.get('output_config')})")
pruefe(b.get("max_tokens") == 8000 and b.get("stream") is True, "max_tokens 8000, gestreamt")
pruefe("cache_control" not in b, "kein Cache ausserhalb des Chats")
pruefe(b.get("fallbacks") == "default"
       and "server-side-fallback-2026-07-01" in a["kopf"].get("anthropic-beta", ""),
       f"Ersatz bei Ablehnung fuer Sonnet 5.5 ({b.get('fallbacks')}, {a['kopf'].get('anthropic-beta')})")
pruefe(a["pfad"] == "/v1/messages", f"Pfad ohne doppeltes /v1 ({a['pfad']})")
n = PROTOKOLL[-1]
pruefe(n.get("tokens_ein") == 150 and n.get("tokens_aus") == 42 and n.get("ok")
       and n.get("anbieter") == "anthropic",
       f"KI-Protokoll mit Token-Zahlen ({n.get('tokens_ein')}, {n.get('tokens_aus')})")
pruefe(llm_client.zuletzt_genutzt() == ("anthropic", "claude-sonnet-5-5"), "zuletzt genutzt")

llm_client.complete(MSG, max_tokens=999999, extra={"reasoning_effort": "low"}, allow_fallback=False)
b = letzte()[0]["body"]
pruefe(b.get("output_config") == {"effort": "low"}, "reasoning_effort aus extra -> Aufwand low")
pruefe(b.get("max_tokens") == claude_anbieter.HOECHSTENS_AUSGABE, f"max_tokens gekappt ({b.get('max_tokens')})")

SZENARIO["name"] = "json"
text = llm_client.complete(MSG, json_mode=True, allow_fallback=False)
b = letzte()[0]["body"]
pruefe(json.loads(text) == {"ok": True}, f"JSON-Antwort ({text!r})")
pruefe(b["system"].startswith("Du bist der Kurator.") and "JSON" in b["system"], "JSON-Hinweis im Systemtext")

einrichten("claude-haiku-5-5")
SZENARIO["name"] = "ok"
llm_client.complete(MSG, allow_fallback=False)
a = letzte()[0]
pruefe("fallbacks" not in a["body"] and "anthropic-beta" not in a["kopf"],
       "kein Ersatz-Beta bei Haiku 5.5")

# ---------------------------------------------------------------------------
print("[aus 400 lernen]")
einrichten("claude-haiku-4-5")
SZENARIO["name"] = "aufwand400"
vorher = len(letzte(10**6))
text = llm_client.complete(MSG, allow_fallback=False)
neu = letzte(10**6)[vorher:]
pruefe(text == "Hallo Welt" and len(neu) == 2 and "output_config" in neu[0]["body"]
       and "output_config" not in neu[1]["body"], f"ohne Aufwand-Stufe weiter ({len(neu)} Anfragen)")
vorher = len(letzte(10**6))
llm_client.complete(MSG, allow_fallback=False)
neu = letzte(10**6)[vorher:]
pruefe(len(neu) == 1 and "output_config" not in neu[0]["body"], "und gemerkt (nur eine Anfrage)")

einrichten("claude-haiku-4-5")
SZENARIO["name"] = "grenze"
vorher = len(letzte(10**6))
text = llm_client.complete(MSG, max_tokens=60000, allow_fallback=False)
neu = letzte(10**6)[vorher:]
pruefe(text == "Hallo Welt" and [a["body"]["max_tokens"] for a in neu][-1] == 32000,
       f"max_tokens-Grenze gelernt ({[a['body']['max_tokens'] for a in neu]})")

SZENARIO["name"] = "zu_lang"
try:
    llm_client.complete(MSG, allow_fallback=False)
    pruefe(False, "Prompt zu lang wirft")
except httpx.HTTPStatusError as e:
    pruefe(e.response.status_code == 400 and "too long" in e.response.text,
           f"Prompt zu lang: HTTPStatusError 400 fuer den Kurator ({e.response.status_code})")

# ---------------------------------------------------------------------------
print("[Fehler und Ablehnung]")
einrichten()
SZENARIO["name"] = "falscher_schluessel"
try:
    llm_client.complete(MSG, allow_fallback=False)
    pruefe(False, "401 wirft")
except httpx.HTTPStatusError as e:
    pruefe(e.response.status_code == 401, f"401 als HTTPStatusError ({e.response.status_code})")
    pruefe(SCHLUESSEL not in str(e) and SCHLUESSEL not in e.response.text,
           "Schluessel nicht im Fehlertext")
    import ki_protokoll
    pruefe(ki_protokoll.fehlerart(e) == "http_401", f"KI-Protokoll erkennt die Art ({ki_protokoll.fehlerart(e)})")

SZENARIO["name"] = "ablehnung"
try:
    llm_client.complete(MSG, allow_fallback=False)
    pruefe(False, "Ablehnung wirft")
except claude_anbieter.Abgelehnt as e:
    pruefe("abgelehnt" in str(e).lower(), f"Ablehnung ohne Rueckfall: Abgelehnt ({e})")
einrichten(rueckfall=True)
text = llm_client.complete(MSG)
pruefe(text == "Rueckfall-Antwort", f"Ablehnung -> Rueckfall ({text!r})")
pruefe(llm_client.zuletzt_genutzt()[1] == "rueckfall-modell", "Rueckfall als zuletzt genutzt")

# ---------------------------------------------------------------------------
print("[Chat-Strom]")
einrichten()
SZENARIO["name"] = "ok"
stuecke = list(llm_client.stream(MSG, temperature=0.35, allow_fallback=False))
b = letzte()[0]["body"]
pruefe(stuecke == ["Hallo", " Welt"], f"Strom liefert Stuecke ({stuecke})")
pruefe(b.get("output_config") == {"effort": "low"}, "im Chat Aufwand low")
pruefe(b.get("cache_control") == {"type": "ephemeral"}, "im Chat mit Cache")
n = PROTOKOLL[-1]
pruefe(n.get("aufgabe") == "chat" and n.get("tokens_aus") == 42 and n.get("erstes_wort_s") is not None,
       f"Chat im KI-Protokoll mit Tokens und erstem Wort ({n.get('tokens_aus')})")
pruefe("temperature" not in b, "auch im Chat ohne Temperatur")

SZENARIO["name"] = "fehler_mitten"
erhalten = []
try:
    for s in llm_client.stream(MSG, allow_fallback=True):
        erhalten.append(s)
    pruefe(False, "Fehler mitten im Strom wirft")
except httpx.HTTPStatusError as e:
    pruefe(erhalten == ["Erster Teil"] and e.response.status_code == 529,
           f"Fehler mitten im Strom: Text bleibt, dann 529 ({erhalten}, {e.response.status_code})")

einrichten(rueckfall=True)
SZENARIO["name"] = "ablehnung"
stuecke = list(llm_client.stream(MSG))
pruefe("".join(stuecke) == "Rueckfall-Strom", f"Ablehnung vor dem ersten Wort -> Rueckfall ({stuecke})")

einrichten()
SZENARIO["name"] = "ok"
g = llm_client.stream(MSG, allow_fallback=False)
next(g)
g.close()
slot = llm_client._slot(anbieter.verbindung(settings.get("llm")))
frei = slot.acquire(timeout=2)
if frei:
    slot.release()
pruefe(frei, "abgebrochener Strom gibt den Anfrageplatz frei")

# ---------------------------------------------------------------------------
print("[Modellliste und Verbindungstest]")
v = anbieter.verbindung(settings.get("llm"))
namen = anbieter.modelle(v)
pruefe(namen == ["claude-haiku-5-5", "claude-opus-5-5", "claude-sonnet-5-5"], f"Modellliste ({namen})")
falsch = anbieter.Verbindung(anbieter="anthropic", api="anthropic", url=f"{BASIS}/v1",
                             schluessel="sk-ant-falsch-999", auth="bearer")
try:
    anbieter.modelle(falsch)
    pruefe(False, "falscher Schluessel bei der Modellliste wirft")
except anbieter.AnbieterFehler as e:
    pruefe("401" in str(e) and "sk-ant-falsch-999" not in str(e), f"Modellliste 401 ohne Schluessel ({e})")
erg = llm_client.verbindung_testen(settings.get("llm"))
pruefe(erg.get("ok") and erg.get("antwort") == "Hallo Welt", f"Verbindungstest ({erg})")

pruefe(claude_anbieter._basis("https://api.anthropic.com/v1") == "https://api.anthropic.com"
       and claude_anbieter._basis("https://proxy.example/anthropic/") == "https://proxy.example/anthropic",
       "Adresse fuer das SDK ohne /v1")

# ---------------------------------------------------------------------------
print("[statisch]")
BACKEND = Path(_aufbau.BACKEND)
for datei in BACKEND.glob("*.py"):
    t = datei.read_text(encoding="utf-8")
    if datei.name != "claude_anbieter.py" and ("import anthropic" in t or "from anthropic" in t):
        pruefe(False, f"{datei.name} importiert das SDK")
pruefe(True, "nur claude_anbieter.py importiert das SDK")
an = (BACKEND / "anbieter.py").read_text(encoding="utf-8")
pruefe("ANTHROPIC_VERSION" not in an and "x-api-key" not in an.split("def kopfzeilen", 1)[1][:600],
       "alter Anthropic-Kopf in anbieter.py entfernt")
ll = (BACKEND / "llm_client.py").read_text(encoding="utf-8")
pruefe("_anthropic_body" not in ll and "_anthropic_deltas" not in ll, "alter HTTP-Weg in llm_client.py entfernt")
req = (BACKEND / "requirements.txt").read_text(encoding="utf-8")
pruefe("\nanthropic==2.18.0\n" in req and req.isascii(), "requirements: anthropic==2.18.0, nur ASCII")
ca = (BACKEND / "claude_anbieter.py").read_text(encoding="utf-8")
pruefe('"temperature"' not in ca and "top_p" not in ca, "claude_anbieter sendet keine Sampling-Felder")

server.shutdown()
ende()
