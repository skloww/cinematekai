"""Test fuer backend/einstellungen_api.py mit Stubs (kein Netz, kein chromadb).

Aufruf:  venv-server/Scripts/python.exe einstellungen_test.py
"""
import io
import logging
import os
import sys
import tempfile
import threading
import types
from pathlib import Path

import httpx

BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[1] / "backend")
tmp = Path(tempfile.mkdtemp(prefix="cinematekai_einst_test_"))
os.environ["CINEMATEKAI_DATA"] = str(tmp / "data")
os.environ["CINEMATEKAI_STATIC"] = str(tmp / "static")
os.environ["CINEMATEKAI_CONFIG"] = str(tmp / "gibtsnicht.yaml")
sys.path.insert(0, str(BACKEND))

PASSWORT = "Pw-sehr-geheim-4711"
SCHLUESSEL = "ARLI-SCHLUESSEL-0123456789abcdef"

# Alle Log-Ausgaben mitschneiden, um zu pruefen, dass Geheimnisse nie darin stehen.
logpuffer = io.StringIO()
logging.basicConfig(level=logging.DEBUG, stream=logpuffer,
                    format="%(name)s %(levelname)s %(message)s")

# --- embeddings-Stub ---------------------------------------------------------
emb = types.ModuleType("embeddings")
emb.laeuft = False
emb.kalib_fehler = None
emb.gestartet = []
emb.einbettung_laeuft = lambda: emb.laeuft
emb.einbettung_status = lambda: {"modell": "x", "vektoren": 3, "laeuft": emb.laeuft}
def _starten(force=False):
    emb.gestartet.append(force)
    return {"status": "gestartet"}
emb.einbettung_starten = _starten
def _kalibrieren():
    if emb.kalib_fehler:
        raise ValueError(emb.kalib_fehler)
    return {"match_floor": 0.38, "quelle": "gemessen"}
emb.kalibrieren = _kalibrieren
sys.modules["embeddings"] = emb

import database  # noqa: E402
database.init_db()
import anbieter  # noqa: E402
import einstellungen_api  # noqa: E402
import jellyfin  # noqa: E402
import llm_client  # noqa: E402
import settings  # noqa: E402
import tmdb_client  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

app = FastAPI()


@app.exception_handler(jellyfin.NichtEingerichtet)
async def _ne(request: Request, exc):
    return JSONResponse(status_code=503, content={"detail": "nicht eingerichtet"})


app.include_router(einstellungen_api.router)

fehler: list[str] = []
anzahl = 0


def pruefe(bedingung, text):
    global anzahl
    anzahl += 1
    if not bedingung:
        fehler.append(text)
        print("FEHLER:", text)


# --- Jellyfin-Stubs ----------------------------------------------------------
jf_aufrufe = []
jf_admin = {"wert": True}


def f_info(url):
    jf_aufrufe.append(("info", url))
    if "kaputt" in url:
        raise ValueError("Unter http://kaputt antwortet kein Jellyfin (HTTP 404).")
    return {"server_name": "Heimkino", "version": "10.11.0", "id": "abc"}


def f_auth(username, password, url=None):
    jf_aufrufe.append(("auth", username, url))
    if password != PASSWORT:
        req = httpx.Request("POST", f"{url}/Users/AuthenticateByName")
        raise httpx.HTTPStatusError("401", request=req, response=httpx.Response(401, request=req))
    return {"jellyfin_user_id": "jf-admin-1", "access_token": "TOKEN-xyz",
            "is_jf_admin": jf_admin["wert"], "display_name": "Alex"}


def f_key(url, access_token, app="CinematekAI"):
    jf_aufrufe.append(("key", url, access_token))
    return "JF-API-KEY-NEU-0000111122223333"


def f_nutzer(url=None, api_key=None):
    jf_aufrufe.append(("nutzer", url, api_key))
    if api_key == "falsch":
        raise ValueError("Jellyfin lehnt den API-Schlüssel ab.")
    return [{"id": "jf-admin-1", "name": "Alex", "is_admin": True},
            {"id": "jf-2", "name": "Kind", "is_admin": False}]


jellyfin.oeffentliche_info = f_info
jellyfin.authenticate = f_auth
jellyfin.api_schluessel_anlegen = f_key
jellyfin.nutzer_liste = f_nutzer

c = TestClient(app)

# --- Einrichtung -------------------------------------------------------------
r = c.get("/setup/status")
d = r.json()
pruefe(r.status_code == 200 and d == {"eingerichtet": False, "jellyfin": False, "nutzer": False,
                                      "llm": False, "einbettung": False, "sprache": "de"}, f"status leer: {d}")

r = c.post("/setup/jellyfin/pruefen", json={"url": "http://jf:8096"})
pruefe(r.status_code == 200 and r.json() == {"ok": True, "server_name": "Heimkino",
                                             "version": "10.11.0"}, f"pruefen: {r.text}")
r = c.post("/setup/jellyfin/pruefen", json={"url": "http://kaputt"})
pruefe(r.status_code == 400 and "kein Jellyfin" in r.json()["detail"], f"pruefen kaputt: {r.text}")

basis = {"url": "http://jf:8096/", "username": "alex", "password": "falsch"}
r = c.post("/setup/jellyfin", json=basis)
pruefe(r.status_code == 401, f"falsches Passwort -> {r.status_code} {r.text}")
pruefe(not settings.ist_eingerichtet(), "nach falschem Passwort darf nichts gespeichert sein")
pruefe(settings.get("jellyfin")["url"] == "", "url gespeichert trotz Fehler")

jf_admin["wert"] = False
r = c.post("/setup/jellyfin", json={**basis, "password": PASSWORT})
pruefe(r.status_code == 403, f"kein JF-Admin -> {r.status_code}")
jf_admin["wert"] = True

r = c.post("/setup/jellyfin", json={**basis, "password": PASSWORT, "api_key": "falsch"})
pruefe(r.status_code == 400 and "API-Schlüssel" in r.json()["detail"], f"falscher eigener Key: {r.text}")
pruefe(not settings.ist_eingerichtet(), "nach falschem Key gespeichert")

# Sperre belegt -> 409
einstellungen_api._einrichtung_sperre.acquire()
r = c.post("/setup/jellyfin", json={**basis, "password": PASSWORT})
einstellungen_api._einrichtung_sperre.release()
pruefe(r.status_code == 409, f"parallel -> {r.status_code}")

r = c.post("/setup/jellyfin", json={**basis, "password": PASSWORT, "public_url": "https://jf.example"})
d = r.json()
pruefe(r.status_code == 200 and d == {"ok": True, "server_name": "Heimkino", "display_name": "Alex",
                                      "is_admin": True}, f"Einrichtung: {r.status_code} {d}")
cookie = r.headers.get("set-cookie", "")
pruefe("cinematekai_session=" in cookie and "Max-Age=2592000" in cookie and "HttpOnly" in cookie
       and "Path=/" in cookie and "SameSite=lax" in cookie, f"Cookie: {cookie}")
jf = settings.get("jellyfin")
pruefe(jf == {"url": "http://jf:8096", "public_url": "https://jf.example",
              "api_key": "JF-API-KEY-NEU-0000111122223333", "user_id": "jf-admin-1"}, f"gespeichert: {jf}")
pruefe(("key", "http://jf:8096", "TOKEN-xyz") in jf_aufrufe, "api_schluessel_anlegen nicht mit Token aufgerufen")
with database.get_session() as s:
    from sqlmodel import select
    nutzer = s.exec(select(database.User)).all()
pruefe(len(nutzer) == 1 and nutzer[0].is_admin and nutzer[0].jellyfin_user_id == "jf-admin-1",
       f"Nutzer: {nutzer}")

d = c.get("/setup/status").json()
pruefe(d["eingerichtet"] and d["jellyfin"] and d["nutzer"], f"status danach: {d}")

r = c.post("/setup/jellyfin", json={**basis, "password": PASSWORT})
pruefe(r.status_code == 403 and r.json()["detail"] == "CinematekAI ist bereits eingerichtet.",
       f"zweite Einrichtung: {r.status_code} {r.text}")
r = c.post("/setup/jellyfin/pruefen", json={"url": "http://jf:8096"})
pruefe(r.status_code == 403, f"pruefen nach Einrichtung -> {r.status_code}")

# --- Admin-Endpunkte ---------------------------------------------------------
ohne = TestClient(app)
pruefe(ohne.get("/admin/settings").status_code == 401, "admin/settings ohne Anmeldung")
pruefe(ohne.post("/admin/settings/testen", json={"abschnitt": "llm"}).status_code == 401,
       "testen ohne Anmeldung")

r = c.get("/admin/settings")
d = r.json()
pruefe(r.status_code == 200 and d["einstellungen"]["jellyfin"]["api_key"] == ""
       and d["einstellungen"]["jellyfin"]["api_key_gesetzt"] is True
       and isinstance(d["anbieter"], list) and len(d["anbieter"]) == len(anbieter.PRESETS),
       f"admin/settings: {r.status_code}")
pruefe("JF-API-KEY-NEU" not in r.text, "Schluessel in /admin/settings sichtbar")

r = c.put("/admin/settings/llm", json={"provider": "arliai", "api_key": SCHLUESSEL,
                                       "model": "GLM-4.5", "context_tokens": 32768})
d = r.json()
pruefe(r.status_code == 200 and d["abschnitt"]["api_key"] == "" and d["abschnitt"]["api_key_gesetzt"]
       and d["einbettung"] is None, f"PUT llm: {r.status_code} {d}")
pruefe(SCHLUESSEL not in r.text, "Schluessel in PUT-Antwort")

r = c.put("/admin/settings/llm", json={"parallel": 99})
pruefe(r.status_code == 400 and "1 bis 32" in r.json()["detail"], f"ungueltig: {r.text}")
r = c.put("/admin/settings/gibtsnicht", json={})
pruefe(r.status_code == 400, f"unbekannter Abschnitt: {r.status_code}")
r = c.put("/admin/settings/kalibrierung", json={})
pruefe(r.status_code == 400, f"kalibrierung per PUT: {r.status_code}")
r = c.put("/admin/settings/schedule", json={"hour": 4, "timezone": "Europe/Zurich"})
pruefe(r.status_code == 200 and r.json()["abschnitt"]["hour"] == 4, f"schedule: {r.text}")
r = c.put("/admin/settings/schedule", json={"timezone": "Mars/Olympus"})
pruefe(r.status_code == 400, f"schedule falsche Zone: {r.status_code}")

# Embedding: Modellwechsel waehrend Lauf -> 409
r = c.put("/admin/settings/embedding", json={"provider": "ollama", "url": "http://ollama:11434",
                                             "model": "bge-m3"})
pruefe(r.status_code == 200 and r.json()["einbettung"] == {"modell": "x", "vektoren": 3, "laeuft": False},
       f"PUT embedding: {r.text}")
emb.laeuft = True
r = c.put("/admin/settings/embedding", json={"model": "nomic-embed-text"})
pruefe(r.status_code == 409 and "läuft eine Einbettung" in r.json()["detail"], f"409: {r.text}")
pruefe(settings.get("embedding")["model"] == "bge-m3", "Modell trotz 409 gewechselt")
r = c.put("/admin/settings/embedding", json={"model": "bge-m3"})
pruefe(r.status_code == 200, f"gleiches Modell waehrend Lauf: {r.status_code}")
r = c.put("/admin/settings/embedding", json={"url": "http://ollama2:11434"})
pruefe(r.status_code == 200, f"nur URL waehrend Lauf: {r.status_code}")
r = c.post("/admin/einbettung/kalibrieren")
pruefe(r.status_code == 409, f"kalibrieren waehrend Lauf: {r.status_code}")
emb.laeuft = False
r = c.post("/admin/einbettung/kalibrieren")
pruefe(r.status_code == 200 and r.json()["kalibrierung"]["quelle"] == "gemessen", f"kalibrieren: {r.text}")
emb.kalib_fehler = "Noch kein Nutzerprofil eingebettet"
r = c.post("/admin/einbettung/kalibrieren")
pruefe(r.status_code == 400 and "Nutzerprofil" in r.json()["detail"], f"kalibrieren Fehler: {r.text}")
r = c.post("/admin/einbettung/starten?force=true")
pruefe(r.status_code == 200 and emb.gestartet[-1] is True, f"starten force: {r.text}")
r = c.post("/admin/einbettung/starten")
pruefe(emb.gestartet[-1] is False, "starten ohne force")
r = c.get("/admin/einbettung")
pruefe(r.status_code == 200 and r.json()["vektoren"] == 3, "einbettung status")
d = c.get("/setup/status").json()
pruefe(d["llm"] is True and d["einbettung"] is True, f"status llm/einbettung: {d}")

# --- Schluessel-Regel ----------------------------------------------------------
gesendet = []


def f_modelle(v, timeout=20.0):
    gesendet.append(v)
    return ["a", "b"]


anbieter.modelle = f_modelle


def modelle(**body):
    return c.post("/admin/settings/modelle", json={"abschnitt": "llm", **body})


r = modelle(provider="arliai", url="")
pruefe(r.status_code == 200 and r.json() == {"modelle": ["a", "b"]}, f"modelle: {r.text}")
pruefe(gesendet[-1].schluessel == SCHLUESSEL and gesendet[-1].url == "https://api.arliai.com/v1",
       "gleicher Anbieter + Preset-URL: gespeicherter Schluessel erwartet")
r = modelle(provider="arliai", url="https://api.arliai.com/v1/")
pruefe(gesendet[-1].schluessel == SCHLUESSEL, "explizite Preset-URL mit / am Ende")
r = modelle(provider="arliai", url="https://boese.example/v1")
pruefe(r.status_code == 400 and "API-Schlüssel" in r.json()["detail"], f"andere URL, pflicht: {r.text}")
anz = len(gesendet)
r = modelle(provider="custom", url="https://boese.example/v1")
pruefe(r.status_code == 200 and gesendet[-1].schluessel == "" and len(gesendet) == anz + 1,
       "custom an fremde URL: ohne Schluessel")
r = modelle(provider="openai", url="https://api.arliai.com/v1")
pruefe(r.status_code == 400, f"anderer Anbieter, gleiche URL: {r.status_code}")
r = modelle(provider="openai", url="", api_key="sk-eingegeben")
pruefe(gesendet[-1].schluessel == "sk-eingegeben", "eingegebener Schluessel gewinnt")
r = modelle(provider="gibtsnicht")
pruefe(r.status_code == 400, f"unbekannter Anbieter: {r.status_code}")
r = c.post("/admin/settings/modelle", json={"abschnitt": "tmdb", "provider": "openai"})
pruefe(r.status_code == 400, f"modelle fuer tmdb: {r.status_code}")


def f_modelle_fehler(v, timeout=20.0):
    raise anbieter.AnbieterFehler("HTTP 401: falscher Schluessel")


anbieter.modelle = f_modelle_fehler
r = modelle(provider="arliai")
pruefe(r.status_code == 400 and "HTTP 401" in r.json()["detail"], f"modelle Fehler: {r.text}")

# --- Testen ------------------------------------------------------------------
getestet = []


def f_testen(abschnitt, modell=None):
    getestet.append((dict(abschnitt), modell))
    if (modell or abschnitt.get("model")) == "kaputt":
        raise httpx.ReadTimeout("")
    return {"ok": True, "ms": 12, "antwort": "OK"}


llm_client.verbindung_testen = f_testen


def testen(**body):
    r = c.post("/admin/settings/testen", json=body)
    pruefe(r.status_code == 200, f"testen muss immer 200 liefern: {r.status_code} {body}")
    return r.json()


d = testen(abschnitt="llm", provider="arliai", url="", model="GLM-4.5", fast_model="GLM-fast")
pruefe(d["ok"] and d["schnell"]["ok"], f"testen llm + schnell: {d}")
pruefe(getestet[-2][0]["api_key"] == SCHLUESSEL and getestet[-1][1] == "GLM-fast",
       "testen llm: Schluessel/Modell")
d = testen(abschnitt="llm", provider="openai", url="https://api.arliai.com/v1", model="gpt")
pruefe(getestet[-1][0]["api_key"] == "", "testen anderer Anbieter: ohne Schluessel")
d = testen(abschnitt="llm", provider="arliai", model="kaputt")
pruefe(d["ok"] is False and "Zeitüberschreitung" in d["fehler"], f"testen Timeout: {d}")
d = testen(abschnitt="llm")
pruefe(d["ok"] and getestet[-1][0]["model"] == "GLM-4.5", f"testen ohne Felder nimmt Gespeichertes: {d}")
d = testen(abschnitt="llm_fallback", provider="ollama", url="http://ollama:11434", model="hermes3")
pruefe(d["ok"] and "schnell" not in d, f"testen fallback: {d}")


def f_einbettung_testen(a):
    getestet.append((dict(a), "einbettung"))
    return {"ok": True, "ms": 5, "dimension": 1024}


anbieter.einbettung_testen = f_einbettung_testen
d = testen(abschnitt="embedding", model="bge-m3")
pruefe(d == {"ok": True, "ms": 5, "dimension": 1024}, f"testen embedding: {d}")
pruefe(getestet[-1][0]["provider"] == "ollama" and getestet[-1][0]["url"] == "http://ollama2:11434",
       "embedding: Gespeichertes ergaenzt")

d = testen(abschnitt="jellyfin")
pruefe(d["ok"] and d["server_name"] == "Heimkino" and d["nutzer_anzahl"] == 2 and "ms" in d,
       f"testen jellyfin: {d}")
pruefe(jf_aufrufe[-1] == ("nutzer", "http://jf:8096", None), f"jellyfin test Aufruf: {jf_aufrufe[-1]}")
d = testen(abschnitt="jellyfin", url="http://anders:8096", api_key="falsch")
pruefe(d["ok"] is False and "lehnt" in d["fehler"], f"jellyfin falscher Key: {d}")

tmdb_tokens = []


def f_token(b):
    tmdb_tokens.append(b)
    if b == "kurz":
        raise ValueError("Das ist der kurze API-Schlüssel.")
    return b == "gut"


tmdb_client.token_pruefen = f_token
d = testen(abschnitt="tmdb")
pruefe(d == {"ok": False, "fehler": "Kein Token angegeben."}, f"tmdb leer: {d}")
d = testen(abschnitt="tmdb", bearer="gut")
pruefe(d["ok"] is True, f"tmdb gut: {d}")
d = testen(abschnitt="tmdb", bearer="schlecht")
pruefe(d["ok"] is False and "lehnt" in d["fehler"], f"tmdb schlecht: {d}")
d = testen(abschnitt="tmdb", bearer="kurz")
pruefe(d["ok"] is False and "kurze" in d["fehler"], f"tmdb kurz: {d}")
settings.speichern("tmdb", {"bearer": "gut"})
d = testen(abschnitt="tmdb")
pruefe(d["ok"] is True and tmdb_tokens[-1] == "gut", "tmdb gespeicherter Token")
d = testen(abschnitt="seerr")
pruefe(d["ok"] is False, f"seerr: {d}")

r = c.get("/admin/jellyfin/nutzer")
pruefe(r.status_code == 200 and len(r.json()) == 2, f"jellyfin nutzer: {r.text}")

# Nicht-Admin
with database.get_session() as s:
    u = database.User(jellyfin_user_id="jf-2", jellyfin_username="kind", is_admin=False)
    s.add(u)
    s.commit()
    s.refresh(u)
    kind_id = u.id
import auth  # noqa: E402
kind = TestClient(app, cookies={"cinematekai_session": auth.sitzung_anlegen(kind_id)})
pruefe(kind.get("/admin/settings").status_code == 403, "Nicht-Admin darf nicht an Einstellungen")
pruefe(kind.post("/admin/einbettung/starten").status_code == 403, "Nicht-Admin darf nicht einbetten")

# --- Geheimnisse nie im Log ----------------------------------------------------
log = logpuffer.getvalue()
for geheim in (PASSWORT, SCHLUESSEL, "JF-API-KEY-NEU-0000111122223333", "TOKEN-xyz"):
    pruefe(geheim not in log, f"Geheimnis {geheim[:6]}… steht im Log")
pruefe("Einrichtung: Jellyfin 'Heimkino'" in log, "Einrichtungs-Logzeile fehlt")

print(f"{anzahl} Pruefungen, {len(fehler)} Fehler")
sys.exit(1 if fehler else 0)
