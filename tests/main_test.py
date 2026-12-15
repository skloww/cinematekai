"""Test der umgestellten Teile von backend/main.py — mit Stubs fuer embeddings
und cron (kein chromadb, kein APScheduler) und ueber server.py als Ganzes.

Aufruf:  venv-server/Scripts/python.exe main_test.py
"""
import io
import logging
import os
import sys
import tempfile
import types
from pathlib import Path

BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[1] / "backend")
tmp = Path(tempfile.mkdtemp(prefix="cinematekai_main_test_"))
static = tmp / "static"
static.mkdir()
(static / "index.html").write_text("<!doctype html><title>SPA</title>", encoding="utf-8")
os.environ["CINEMATEKAI_DATA"] = str(tmp / "data")
os.environ["CINEMATEKAI_STATIC"] = str(static)
os.environ["CINEMATEKAI_CONFIG"] = str(tmp / "gibtsnicht.yaml")
sys.path.insert(0, str(BACKEND))

logpuffer = io.StringIO()
logging.basicConfig(level=logging.INFO, stream=logpuffer,
                    format="%(name)s %(levelname)s %(message)s")

# --- Stubs -------------------------------------------------------------------
emb = types.ModuleType("embeddings")
emb.gestartet = []
emb.normalize_user_query = lambda q: q
emb.passung_prozent = lambda sim: int(sim * 100)
emb.einbettung_status = lambda: {"modell": "bge-m3", "vektoren": 42, "laeuft": False,
                                 "eingebettet": 40, "fehlend": 2}
def _starten(force=False):
    emb.gestartet.append(force)
    return {"status": "gestartet"}
emb.einbettung_starten = _starten
emb.einbettung_laeuft = lambda: False
emb.aehnlichkeiten_vorwaermen = lambda ids: {}
# Seit 1.1.0 ruft der Startup embeddings.beim_start() auf (Uebernahme eines
# Chroma-Exports, Marken); ohne den Stub stuende ein Fehler im Log.
emb.beim_start = lambda: {}
sys.modules["embeddings"] = emb

cron = types.ModuleType("cron")
cron.aufrufe = []
cron.start = lambda: cron.aufrufe.append("start")
cron.stop = lambda: cron.aufrufe.append("stop")
cron.all_run_states = lambda: {"sync_library": {"status": "ok", "elapsed_s": 3}}
def _set_schedule(hour, minute, enabled, timezone=None):
    cron.aufrufe.append(("set", hour, minute, enabled, timezone))
    if timezone == "Mars/Olympus":
        raise ValueError("Unbekannte Zeitzone 'Mars/Olympus' (Beispiel: Europe/Berlin)")
    return {"hour": hour, "minute": minute, "enabled": enabled, "timezone": timezone or "Europe/Berlin",
            "next_run_at": None}
cron.set_schedule = _set_schedule
cron.get_schedule = lambda: {}
sys.modules["cron"] = cron

import main  # noqa: E402
import anbieter  # noqa: E402
import auth  # noqa: E402
import database  # noqa: E402
import jellyfin  # noqa: E402
import llm_client  # noqa: E402
import settings  # noqa: E402
import server  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

fehler: list[str] = []
anzahl = 0


def pruefe(bedingung, text):
    global anzahl
    anzahl += 1
    if not bedingung:
        fehler.append(text)
        print("FEHLER:", text)


# Test-Routen, um die Exception-Handler direkt anzustossen.
@main.app.get("/_t/keinmodell")
def _t_kein_modell():
    raise llm_client.KeinModell("x")


@main.app.get("/_t/einstellung")
def _t_einstellung():
    raise settings.EinstellungFehler("llm.parallel: erlaubt sind 1 bis 32")


@main.app.get("/_t/jellyfin")
def _t_jellyfin():
    jellyfin._url()


# Ueber server.py: lifespan muss main.app erreichen.
with TestClient(server.app) as c:
    log = logpuffer.getvalue()
    pruefe("noch nicht eingerichtet" in log, "Startup: Hinweis auf /setup fehlt im Log")
    pruefe("kein Sprachmodell eingerichtet" in log, "Startup: Sprachmodell-Zeile fehlt")
    pruefe(cron.aufrufe == ["start"], f"cron.start nicht aufgerufen: {cron.aufrufe}")

    r = c.get("/api/setup/status")
    pruefe(r.status_code == 200 and r.json()["eingerichtet"] is False, f"/api/setup/status: {r.text}")
    # 1.0.1: /health traegt die Version, /status verlangt eine Anmeldung
    # (Inhalt wird weiter unten mit Sitzung geprueft).
    r = c.get("/health")
    pruefe(r.json() == {"ok": True, "version": main.config.VERSION}, f"/health: {r.text}")
    r = c.get("/api/health")
    pruefe(r.json() == {"ok": True, "version": main.config.VERSION}, f"/api/health: {r.text}")
    r = c.get("/api/status")
    pruefe(r.status_code == 401, f"/status ohne Anmeldung: {r.status_code} {r.text}")
    r = c.get("/")
    pruefe("SPA" in r.text, "Oberflaeche ueber server.py")

    r = c.get("/api/_t/keinmodell")
    pruefe(r.status_code == 503 and r.json() == {"detail": "Kein Sprachmodell eingerichtet (Admin → Einstellungen)."},
           f"KeinModell: {r.status_code} {r.text}")
    r = c.get("/api/_t/einstellung")
    pruefe(r.status_code == 400 and "1 bis 32" in r.json()["detail"], f"EinstellungFehler: {r.text}")
    r = c.get("/api/_t/jellyfin")
    pruefe(r.status_code == 503 and r.json()["detail"].startswith("CinematekAI ist noch nicht eingerichtet"),
           f"NichtEingerichtet: {r.status_code} {r.text}")
    # Echter Weg: Anmeldung ohne Jellyfin -> 503 statt 401/500
    r = c.post("/api/auth/login", json={"username": "a", "password": "b"})
    pruefe(r.status_code == 503 and "/setup" in r.json()["detail"], f"login ohne Einrichtung: {r.status_code} {r.text}")

    # /ollama/status (1.0.1: nur angemeldet, Inhalt weiter unten mit Sitzung)
    anbieter.einbettung_verfuegbar = lambda: True
    llm_client.is_available = lambda: False
    r = c.get("/api/ollama/status")
    pruefe(r.status_code == 401, f"/ollama/status ohne Anmeldung: {r.status_code} {r.text}")

    # /metrics: ohne Ollama-Abschnitt keine ollama-Reihe
    ollama_proben = []
    anbieter.ollama_erreichbar = lambda u: (ollama_proben.append(u), True)[1]
    r = c.get("/metrics")
    t = r.text
    pruefe('cinematekai_dependency_up{name="embedding"} 1' in t, "metrics embedding")
    pruefe('cinematekai_dependency_up{name="llm"} 0' in t, "metrics llm")
    pruefe('name="ollama"' not in t, "metrics: ollama-Reihe ohne Ollama-Abschnitt")
    pruefe("cinematekai_up 1" in t, f"metrics vollstaendig: {t[-200:]}")
    pruefe(t.count("# HELP cinematekai_dependency_up ") == 1, "HELP doppelt")
    settings.speichern("llm", {"provider": "openai", "api_key": "sk-test-0000000000000000", "model": "gpt"})
    settings.speichern("llm_fallback", {"provider": "ollama", "url": "http://ollama.example:11434", "model": "hermes3"})
    settings.speichern("embedding", {"provider": "ollama", "url": "", "model": "bge-m3"})
    r = c.get("/metrics")
    pruefe('cinematekai_dependency_up{name="ollama"} 1' in r.text, "metrics ollama-Reihe fehlt")
    pruefe(sorted(ollama_proben) == ["http://localhost:11434", "http://ollama.example:11434"],
           f"ollama-Proben: {ollama_proben}")
    anbieter.ollama_erreichbar = lambda u: u != "http://ollama.example:11434"
    r = c.get("/metrics")
    pruefe('cinematekai_dependency_up{name="ollama"} 0' in r.text, "metrics ollama 0 wenn einer fehlt")
    def kaputt():
        raise RuntimeError("boom")
    llm_client.is_available = kaputt
    r = c.get("/metrics")
    pruefe(r.status_code == 200 and 'cinematekai_dependency_up{name="llm"} 0' in r.text,
           "metrics: Fehler in Pruefung -> 0")
    llm_client.is_available = lambda: True
    pruefe("sk-test" not in r.text, "Schluessel in metrics")

    # Nutzer + Sitzung fuer geschuetzte Endpunkte
    with database.get_session() as s:
        u = database.User(jellyfin_user_id="jf1", jellyfin_username="admin", is_admin=True)
        s.add(u)
        s.commit()
        s.refresh(u)
        uid = u.id
    c.cookies.set("cinematekai_session", auth.sitzung_anlegen(uid))

    # /status und /ollama/status mit Sitzung (bis 1.0.0 ohne Anmeldung geprueft)
    r = c.get("/api/status")
    pruefe(r.status_code == 200 and r.json()["jellyfin_url"] == "", f"/status: {r.text}")
    verfuegbar_vorher = llm_client.is_available
    llm_client.is_available = lambda: False
    r = c.get("/api/ollama/status")
    pruefe(r.json() == {"available": False, "einbettung": True}, f"/ollama/status: {r.text}")
    llm_client.is_available = verfuegbar_vorher

    # /app-info
    llm_client.grosser_kontext = lambda: True
    settings.speichern("jellyfin", {"url": "http://192.168.1.5:8096"})
    r = c.get("/api/app-info")
    pruefe(r.status_code == 200 and r.json() == {"seerr_url": "", "jellyfin_url": "http://192.168.1.5:8096",
                                                 "ki": {"chat": True, "kurator": True}, "einbettung": True},
           f"/app-info: {r.text}")
    settings.speichern("jellyfin", {"public_url": "https://jellyfin.example.org/"})
    settings.speichern("seerr", {"url": "https://seerr.example.org"})
    d = c.get("/api/app-info").json()
    pruefe(d["jellyfin_url"] == "https://jellyfin.example.org" and d["seerr_url"] == "https://seerr.example.org",
           f"/app-info public: {d}")
    pruefe(main.oeffentlicher_link("abc") == "https://jellyfin.example.org/web/#/details?id=abc", "oeffentlicher_link")
    pruefe(TestClient(server.app).get("/api/app-info").status_code == 401, "/app-info ohne Anmeldung")

    # /embed-status, /embed-all, /rebuild-embeddings
    d = c.get("/api/embed-status").json()
    pruefe(d["modell"] == "bge-m3" and d["chroma_count"] == 42 and d["total_movies"] == 0
           and d["embedded_in_db"] == 0 and d["not_embedded"] == 0, f"/embed-status: {d}")
    r = c.post("/api/embed-all")
    pruefe(r.json() == {"status": "gestartet"} and emb.gestartet[-1] is False, f"/embed-all: {r.text}")
    r = c.post("/api/embed-all?force=true")
    pruefe(emb.gestartet[-1] is True, "/embed-all force")
    r = c.post("/api/rebuild-embeddings")
    pruefe(r.json() == {"status": "gestartet"} and emb.gestartet[-1] is True, f"/rebuild-embeddings: {r.text}")

    # Zeitplan mit Zeitzone
    r = c.put("/api/admin/cron/schedule", json={"hour": 5, "minute": 15, "enabled": True,
                                                "timezone": "Europe/Zurich"})
    pruefe(r.status_code == 200 and cron.aufrufe[-1] == ("set", 5, 15, True, "Europe/Zurich"),
           f"schedule tz: {r.text} {cron.aufrufe[-1]}")
    r = c.put("/api/admin/cron/schedule", json={"hour": 5, "minute": 15})
    pruefe(r.status_code == 200 and cron.aufrufe[-1] == ("set", 5, 15, True, None), "schedule ohne tz")
    r = c.put("/api/admin/cron/schedule", json={"hour": 5, "minute": 15, "timezone": "Mars/Olympus"})
    pruefe(r.status_code == 400 and "Zeitzone" in r.json()["detail"], f"schedule falsche tz: {r.text}")

    # Trailer: Medienwurzel aus den Einstellungen
    wurzeln = []
    def f_trailer(item_id, medien_wurzel="/media"):
        wurzeln.append(medien_wurzel)
        return None
    main.trailer_pfad = f_trailer
    settings.speichern("general", {"media_root": "/medien"})
    # 1.0.1: nur echte Jellyfin-IDs erreichen trailer_pfad, "x" endet vorher in 404.
    jf_id = "0123456789abcdef0123456789abcdef"
    # Seit 1.2.0 sieht ein Konto ohne gespeicherte Sichtbarkeit nichts (der
    # Trailer eines Titels, den es nicht sehen darf, ist ein 404). Der Film
    # muss dem Konto also freigegeben sein, damit die Trailer-Pruefungen
    # unten das pruefen, was sie sollen.
    import sichtbarkeit
    sichtbarkeit.speichern(uid, "movie", [jf_id])
    r = c.get("/api/items/x/trailer")
    pruefe(r.status_code == 404 and wurzeln == [], f"trailer mit ungueltiger ID: {r.status_code} {wurzeln}")
    r = c.get(f"/api/items/{jf_id}/trailer")
    pruefe(r.status_code == 404 and wurzeln == ["/medien"], f"trailer: {r.status_code} {wurzeln}")
    def f_trailer_ne(item_id, medien_wurzel="/media"):
        raise jellyfin.NichtEingerichtet("x")
    main.trailer_pfad = f_trailer_ne
    r = c.get(f"/api/items/{jf_id}/trailer")
    pruefe(r.status_code == 503, f"trailer ohne Einrichtung: {r.status_code}")

    # Login-Cookie mit Sitzungsdauer aus den Einstellungen
    settings.speichern("general", {"session_lifetime_days": 7})
    main.auth_login = lambda u, p: {"token": "tok", "user_id": uid, "display_name": "S", "is_admin": True}
    main.sync_watch_state = lambda uid: None
    main.sync_series_progress = lambda uid: None
    r = TestClient(server.app).post("/api/auth/login", json={"username": "a", "password": "b"})
    ck = r.headers.get("set-cookie", "")
    pruefe(r.status_code == 200 and "Max-Age=604800" in ck and "HttpOnly" in ck and "Path=/" in ck,
           f"Login-Cookie: {r.status_code} {ck}")

pruefe(cron.aufrufe[-1] == "stop", f"shutdown -> cron.stop: {cron.aufrufe[-1]}")

print(f"{anzahl} Pruefungen, {len(fehler)} Fehler")
sys.exit(1 if fehler else 0)
