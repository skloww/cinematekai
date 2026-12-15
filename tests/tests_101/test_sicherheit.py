"""Test der Sicherheits-Schnellfixes fuer 1.0.1 - echtes Backend ueber server.py.

Aufruf (Python 3.12 mit backend/requirements.txt):
    python test_sicherheit.py               # alle Szenarien, je in eigenem Prozess
    python test_sicherheit.py standard      # nur eines

Je Szenario ein eigener Prozess mit eigenem Datenordner, weil main.py die
Umgebungsvariablen (CORS, API-Doku) beim Import liest. Jellyfin ist ueber
httpx.MockTransport nachgestellt; es gibt keinen echten Netzaufruf - auch
Proben an Ollama o. Ae. landen im Nachbau und bekommen 404.

Geprueft wird je Punkt des Auftrags:
  1  Bild-Proxy: Anmeldung, nur Jellyfin-IDs, nur Titel, die das Konto sehen
     darf (seit 1.2.0 fail-closed), kodierter Pfad, nur Rasterbilder;
     dasselbe fuer den Trailer
  2  /status und /ollama/status nur angemeldet; /health und /metrics offen
  3  Anmeldefehler ohne Jellyfin-Adresse, falsches Passwort vs. nicht erreichbar
  4  Telemetrie aus: FastAPI (OpenTelemetry, seit 0.162) auch mit
     FASTAPI_OTEL_AUTO_CONFIGURE=true; keine Telemetrie-Bibliothek geladen.
     (Bis 1.0.1 hiess der Punkt Chroma-Telemetrie - ChromaDB ist seit 1.1.0
     entfernt.)
  5  CORS nur mit CINEMATEKAI_CORS_REGEX
  6  Sicherheitskoepfe auf jeder Antwort
  7  API-Doku nur mit CINEMATEKAI_API_DOCS=1
  8  Trailer-Pfad ueber GET /Items/{id}?userId= statt /Users/{id}/Items/{id}
  9  Version an einer Stelle (config im Format x.y.z, FastAPI, Jellyfin-Kopf,
     /health, /auth/me, package.json samt package-lock.json, Abspann)
  10 Dockerfile node:22, README Node 22, keine Telemetrie-Variable im Image
  11 python-multipart nicht mehr noetig
"""
import asyncio
import importlib
import importlib.abc
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[2] / "backend")
REPO = BACKEND.parent

JF_HOST = "jf-intern.example"
JF_INTERN = f"http://{JF_HOST}:8096"
JF_SCHLUESSEL = "jfkey0123456789abcdef0123456789ab"
BIB_NUTZER = "0123456789abcdef0123456789abcdef"
FILM = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
FILM_STRICHE = "a1b2c3d4-e5f6-0718-293a-4b5c6d7e8f90"
# Gueltige Jellyfin-ID, die das angemeldete Konto NICHT sehen darf.
GESPERRT = "f0e1d2c3b4a5968778695a4b3c2d1e0f"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24

DE = {"X-Sprache": "de"}
EN = {"X-Sprache": "en"}
KOEPFE = {"x-content-type-options": "nosniff", "x-frame-options": "SAMEORIGIN",
          "referrer-policy": "same-origin"}

fehler: list[str] = []


def pruefe(bedingung, text):
    if bedingung:
        print("  ok   ", text)
    else:
        print("  FEHLER", text)
        fehler.append(text)


def umgebung(ordner: Path):
    static = ordner / "static"
    (static / "_app" / "immutable").mkdir(parents=True, exist_ok=True)
    (static / "index.html").write_text("<!doctype html><title>SPA-HUELLE</title>", encoding="utf-8")
    (static / "_app" / "immutable" / "x.js").write_text("console.log('x')", encoding="utf-8")
    os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")
    os.environ["CINEMATEKAI_STATIC"] = str(static)
    os.environ["CINEMATEKAI_CONFIG"] = str(ordner / "gibt-es-nicht.yaml")
    sys.path.insert(0, str(BACKEND))


def koepfe_ok(r, wo):
    fehlt = {k: r.headers.get(k) for k, v in KOEPFE.items() if r.headers.get(k) != v}
    pruefe(not fehlt, f"Sicherheitskoepfe bei {wo} ({r.status_code}){' fehlen: ' + str(fehlt) if fehlt else ''}")


# ---------------------------------------------------------------------------
# Nachgestelltes Jellyfin
# ---------------------------------------------------------------------------

class Jellyfin:
    """Antwortet wie Jellyfin auf die wenigen Routen, die hier vorkommen, und
    merkt sich jede Anfrage. ``anmeldung`` und ``bild`` steuern die Antworten."""

    def __init__(self):
        self.anfragen = []
        self.anmeldung = "falsch"
        self.bild = ("image/png", PNG, 200)

    def __call__(self, request):
        import httpx
        self.anfragen.append(request)
        if request.url.host != JF_HOST:
            return httpx.Response(404)
        pfad = request.url.path
        if request.method == "POST" and pfad == "/Users/AuthenticateByName":
            m = self.anmeldung
            if m == "falsch":
                return httpx.Response(401, request=request)
            if m == "verboten":
                return httpx.Response(403, request=request)
            if m == "kaputt":
                return httpx.Response(500, request=request, content=b"boom")
            if m == "weg":
                raise httpx.ConnectError(f"All connection attempts failed ({request.url})", request=request)
            if m == "zeit":
                raise httpx.ReadTimeout(f"timed out talking to {request.url}", request=request)
            if m == "muell":
                return httpx.Response(200, request=request, content=b"<html>kein json</html>",
                                      headers={"content-type": "text/html"})
            return httpx.Response(200, request=request, json={
                "User": {"Id": BIB_NUTZER, "Name": "Admin", "Policy": {"IsAdministrator": True}},
                "AccessToken": "tok"})
        if request.method == "GET" and re.fullmatch(r"/Items/[^/]+/Images/[^/]+", pfad):
            ctype, inhalt, status = self.bild
            kopf = {"content-type": ctype} if ctype else {}
            return httpx.Response(status, request=request, content=inhalt, headers=kopf)
        if request.method == "GET" and re.fullmatch(r"/Items/[^/]+", pfad):
            return httpx.Response(200, request=request,
                                  json={"Id": pfad.rsplit("/", 1)[1], "Path": "/media/filme/X/X.mkv"})
        return httpx.Response(404, request=request)


def jellyfin_nachstellen() -> Jellyfin:
    """httpx.Client fuer alle Module durch einen mit MockTransport ersetzen.

    Erst nach dem Import von starlette.testclient: der TestClient leitet von
    httpx.Client ab und bringt seinen eigenen Transport mit - ersetzt wird nur
    der Name im Modul, den jellyfin.py, auth.py usw. bei jedem Aufruf lesen."""
    import httpx
    import starlette.testclient  # noqa: F401
    jf = Jellyfin()
    original = httpx.Client

    class Client(original):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(jf)
            super().__init__(*a, **kw)

    httpx.Client = Client
    return jf


class Protokoll(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.zeilen: list[str] = []

    def emit(self, record):
        try:
            self.zeilen.append(record.getMessage())
        except Exception:
            pass


def angemeldet(c):
    """Admin anlegen, seine Sichtbarkeit wie nach einem Abgleich speichern
    (er darf FILM sehen, GESPERRT nicht) und seine Sitzung in den Client
    setzen.

    Seit 1.2.0 sieht ein Konto ohne gespeicherte Sichtbarkeit nichts - auch
    ein Admin: Bild-Proxy und Trailer antworteten dann 404, bevor Jellyfin
    gefragt wird. Ausserdem stiesse /auth/me ohne Abgleich einen im
    Hintergrund an, dessen Anfragen an das nachgestellte Jellyfin sich mit
    den Pruefungen hier mischten."""
    import auth
    import database
    import sichtbarkeit
    with database.get_session() as s:
        u = database.User(jellyfin_user_id=BIB_NUTZER, jellyfin_username="admin",
                          display_name="Admin", is_admin=True)
        s.add(u)
        s.commit()
        s.refresh(u)
        uid = u.id
    sichtbarkeit.speichern(uid, "movie", [FILM])
    sichtbarkeit.speichern(uid, "series", [])
    c.cookies.set("cinematekai_session", auth.sitzung_anlegen(uid))
    return uid


# ---------------------------------------------------------------------------
# Szenarien
# ---------------------------------------------------------------------------

def szenario_standard(ordner: Path):
    pruefe(os.environ.get("FASTAPI_OTEL_AUTO_CONFIGURE") == "true",
           "FASTAPI_OTEL_AUTO_CONFIGURE=true fuer diesen Prozess gesetzt (der Code muss die Telemetrie selbst abschalten)")
    pruefe(not os.environ.get("CINEMATEKAI_CORS_REGEX") and not os.environ.get("CINEMATEKAI_API_DOCS"),
           "weder CORS- noch Doku-Variable gesetzt")
    umgebung(ordner)
    from starlette.testclient import TestClient
    jf = jellyfin_nachstellen()
    import server
    import main
    import config
    import jellyfin
    import settings
    import llm_client
    import anbieter
    from fastapi.middleware.cors import CORSMiddleware

    protokoll = Protokoll()
    logging.getLogger("cinematekai").addHandler(protokoll)
    # Keine Proben nach draussen fuer /ollama/status und /app-info.
    llm_client.is_available = lambda: True
    anbieter.einbettung_verfuegbar = lambda: True

    # getattr: so laeuft der Test auch gegen einen alten Stand durch und
    # zeigt alle Abweichungen statt beim ersten Attribut abzubrechen.
    VERSION = getattr(config, "VERSION", None)

    with TestClient(server.app) as c:
        anon = TestClient(server.app)

        print("[9 Version]")
        paket = json.loads((REPO / "frontend" / "package.json").read_text(encoding="utf-8"))
        pruefe(isinstance(VERSION, str) and re.fullmatch(r"\d+\.\d+\.\d+", VERSION)
               and VERSION == paket.get("version"),
               f"config.VERSION = {VERSION!r} (x.y.z, wie frontend/package.json {paket.get('version')!r})")
        pruefe(main.app.version == VERSION, f"FastAPI-Version {main.app.version!r}")
        for pfad in ("/health", "/api/health"):
            r = anon.get(pfad)
            pruefe(r.status_code == 200 and r.json() == {"ok": True, "version": VERSION},
                   f"{pfad} ohne Anmeldung mit Version: {r.status_code} {r.text}")
        pruefe(anon.get("/api/auth/me").json() == {"logged_in": False}, "/auth/me abgemeldet unveraendert")

        print("[7 API-Doku aus]")
        pruefe(main.app.openapi_url is None and main.app.docs_url is None and main.app.redoc_url is None,
               "FastAPI ohne docs/redoc/openapi")
        for pfad in ("/api/docs", "/api/redoc", "/api/openapi.json", "/api/docs/oauth2-redirect"):
            r = anon.get(pfad)
            pruefe(r.status_code == 404, f"{pfad} -> {r.status_code}")

        print("[5 CORS aus]")
        pruefe(not any(m.cls is CORSMiddleware for m in main.app.user_middleware),
               "keine CORS-Middleware eingehaengt")
        for herkunft in ("http://192.168.1.10:8095", "http://localhost:5173", "http://nas.example"):
            r = anon.get("/api/health", headers={"Origin": herkunft})
            pruefe("access-control-allow-origin" not in r.headers
                   and "access-control-allow-credentials" not in r.headers,
                   f"GET mit Origin {herkunft}: kein CORS-Kopf")
            r = anon.options("/api/movies", headers={"Origin": herkunft,
                                                     "Access-Control-Request-Method": "GET"})
            pruefe("access-control-allow-origin" not in r.headers and r.status_code != 200,
                   f"Preflight von {herkunft}: abgelehnt ({r.status_code})")

        print("[2 Status-Endpunkte]")
        for pfad in ("/api/status", "/api/ollama/status", "/api/app-info"):
            r = anon.get(pfad)
            pruefe(r.status_code == 401, f"{pfad} ohne Anmeldung -> {r.status_code}")
        r = anon.get("/metrics")
        pruefe(r.status_code == 200 and "cinematekai_up" in r.text, "/metrics bleibt offen")

        print("[1 Bild-Proxy ohne Anmeldung]")
        n = len(jf.anfragen)
        for pfad in (f"/api/image/{FILM}", f"/api/image/{FILM}?type=Backdrop&w=600", "/api/image/xyz",
                     f"/api/items/{FILM}/trailer"):
            r = anon.get(pfad)
            pruefe(r.status_code == 401, f"{pfad} ohne Anmeldung -> {r.status_code}")
        pruefe(len(jf.anfragen) == n, "ohne Anmeldung keine einzige Anfrage an Jellyfin")

        print("[3 Anmeldefehler]")
        settings.speichern("jellyfin", {"url": JF_INTERN, "api_key": JF_SCHLUESSEL, "user_id": BIB_NUTZER})
        faelle = (
            ("falsch", 401, "Anmeldung fehlgeschlagen: Benutzername oder Passwort stimmt nicht.",
             "Sign-in failed: the username or password is wrong."),
            ("verboten", 401, "Anmeldung fehlgeschlagen: Benutzername oder Passwort stimmt nicht.",
             "Sign-in failed: the username or password is wrong."),
            ("weg", 502, "Anmeldung fehlgeschlagen: Jellyfin ist gerade nicht erreichbar.",
             "Sign-in failed: Jellyfin can't be reached right now."),
            ("zeit", 502, "Anmeldung fehlgeschlagen: Jellyfin ist gerade nicht erreichbar.",
             "Sign-in failed: Jellyfin can't be reached right now."),
            ("kaputt", 502, "Anmeldung fehlgeschlagen: Jellyfin hat mit HTTP 500 geantwortet.",
             "Sign-in failed: Jellyfin answered with HTTP 500."),
            ("muell", 502, "Anmeldung fehlgeschlagen.", "Sign-in failed."),
        )
        for modus, status, de_text, en_text in faelle:
            jf.anmeldung = modus
            vorher = len(protokoll.zeilen)
            for kopf, erwartet in ((DE, de_text), (EN, en_text)):
                r = anon.post("/api/auth/login", headers=kopf, json={"username": "gast", "password": "x"})
                d = r.json().get("detail", "")
                pruefe(r.status_code == status and d.startswith(erwartet),
                       f"{modus} [{kopf['X-Sprache']}] -> {r.status_code} {d!r}")
                verraten = [w for w in (JF_HOST, "http://", ":8096", "AuthenticateByName", "Errno")
                            if w in r.text]
                pruefe(not verraten, f"{modus} [{kopf['X-Sprache']}] ohne Interna{' - enthaelt ' + str(verraten) if verraten else ''}")
            neu = " | ".join(protokoll.zeilen[vorher:])
            pruefe("gast" in neu, f"{modus}: Fehlversuch steht im Log")
            if modus in ("weg", "zeit", "kaputt"):
                pruefe(JF_HOST in neu, f"{modus}: Einzelheiten (Adresse) nur im Log")
        anfrage = next(a for a in reversed(jf.anfragen) if a.url.path == "/Users/AuthenticateByName")
        pruefe(f'Version="{VERSION}"' in anfrage.headers.get("authorization", ""),
               f"Jellyfin-Client-Kopf traegt die Version: {anfrage.headers.get('authorization')}")

        print("[angemeldet]")
        angemeldet(c)
        me = c.get("/api/auth/me").json()
        pruefe(me.get("logged_in") and me.get("version") == VERSION, f"/auth/me mit Version: {me}")
        r = c.get("/api/status")
        pruefe(r.status_code == 200 and "last_sync_at" in r.json(), f"/status angemeldet: {r.status_code}")
        r = c.get("/api/ollama/status")
        pruefe(r.status_code == 200 and r.json() == {"available": True, "einbettung": True},
               f"/ollama/status angemeldet: {r.text}")

        print("[1 Bild-Proxy angemeldet]")
        jf.bild = ("image/png", PNG, 200)
        r = c.get(f"/api/image/{FILM}?w=300")
        a = jf.anfragen[-1]
        pruefe(r.status_code == 200 and r.content == PNG and r.headers["content-type"] == "image/png",
               f"Poster durchgereicht ({r.status_code} {r.headers.get('content-type')})")
        pruefe(a.url.raw_path == f"/Items/{FILM}/Images/Primary?maxWidth=300&quality=90".encode(),
               f"Jellyfin-Pfad {a.url.raw_path!r}")
        pruefe(r.headers.get("cache-control") == "private, max-age=86400",
               f"Cache-Control privat: {r.headers.get('cache-control')}")
        koepfe_ok(r, "Bild 200")
        r = c.get(f"/api/image/{FILM_STRICHE}?type=Logo")
        pruefe(r.status_code == 200 and jf.anfragen[-1].url.path == f"/Items/{FILM_STRICHE}/Images/Logo",
               f"ID mit Bindestrichen und Logo: {r.status_code} {jf.anfragen[-1].url.path}")
        # Eine gueltige ID, die das Konto nicht sehen darf: dieselbe 404 wie
        # fuer ein fehlendes Bild, und Jellyfin wird gar nicht erst gefragt.
        n = len(jf.anfragen)
        for kopf, text in ((EN, "Image not available"), (DE, "image not available")):
            r = c.get(f"/api/image/{GESPERRT}", headers=kopf)
            pruefe(r.status_code == 404 and r.json().get("detail") == text and "cache-control" not in r.headers,
                   f"/image/<nicht sichtbare ID> [{kopf['X-Sprache']}] -> {r.status_code} {r.text[:50]!r}")
        pruefe(len(jf.anfragen) == n, "nicht sichtbare ID erreicht Jellyfin nie")
        for ctype in ("image/jpeg", "image/webp", "image/jpeg; charset=binary", "IMAGE/PNG"):
            jf.bild = (ctype, PNG, 200)
            r = c.get(f"/api/image/{FILM}")
            pruefe(r.status_code == 200, f"Inhaltstyp {ctype!r} durchgereicht ({r.status_code})")

        for ctype, inhalt, status, erwartet in (
                ("text/html", b"<html><script>alert(1)</script></html>", 200, 502),
                ("image/svg+xml", b"<svg onload='alert(1)'/>", 200, 502),
                ("application/json", b"{}", 200, 502),
                (None, PNG, 200, 502),
                ("text/plain", b"Not Found", 404, 404),
                ("text/plain", b"kaputt", 500, 502)):
            jf.bild = (ctype, inhalt, status)
            for kopf in (DE, EN):
                r = c.get(f"/api/image/{FILM}", headers=kopf)
                pruefe(r.status_code == erwartet and r.headers.get("content-type", "").startswith("application/json")
                       and JF_HOST not in r.text and b"<" not in r.content,
                       f"Jellyfin {status} {ctype!r} -> {r.status_code} {r.text[:60]!r}")
            koepfe_ok(r, f"Bild {r.status_code}")
        r = c.get(f"/api/image/{FILM}", headers=EN)
        pruefe(r.json().get("detail") == "Image fetch failed", f"502-Text ohne Einzelheiten: {r.json()}")
        jf.bild = ("text/html", b"<html/>", 200)
        c.get(f"/api/image/{FILM}")
        pruefe(any("returned no image" in z and "text/html" in z for z in protokoll.zeilen),
               "fremder Inhaltstyp steht im Log")

        jf.bild = ("image/png", PNG, 200)
        n = len(jf.anfragen)
        for boese in ("xyz", FILM[:-1], FILM + "0", FILM.replace("a", "g", 1), f"{FILM}%3Fapi_key%3D1",
                      f"{FILM}%0A", f"{FILM}%20", "%2E%2E", f"{FILM}%23x", "%00" + FILM[1:],
                      f"{FILM_STRICHE[:-1]}-"):
            for kopf, text in ((EN, "Image not available"), (DE, "image not available")):
                r = c.get(f"/api/image/{boese}", headers=kopf)
                pruefe(r.status_code == 404 and r.json().get("detail") == text,
                       f"/image/{boese} [{kopf['X-Sprache']}] -> {r.status_code} {r.text[:50]!r}")
        r = c.get("/api/image/..%2F..%2FSystem%2FInfo")
        pruefe(r.status_code == 404, f"/image/..%2F..%2FSystem%2FInfo -> {r.status_code}")
        r = c.get(f"/api/image/{FILM}?type=Primary%2F..%2F..%2FSystem")
        pruefe(r.status_code == 422, f"fremder Bildtyp abgewiesen ({r.status_code})")
        pruefe(len(jf.anfragen) == n, f"ungueltige IDs erreichen Jellyfin nie ({len(jf.anfragen) - n} Anfragen)")

        print("[1/8 Trailer]")
        n = len(jf.anfragen)
        for boese in ("xyz", f"{FILM}%3Fx%3D1", "%2E%2E", f"{FILM}%0A"):
            r = c.get(f"/api/items/{boese}/trailer", headers=EN)
            pruefe(r.status_code == 404 and r.json().get("detail") == "No trailer",
                   f"/items/{boese}/trailer -> {r.status_code} {r.text[:50]!r}")
        pruefe(len(jf.anfragen) == n, "ungueltige Trailer-IDs erreichen Jellyfin nie")
        r = c.get(f"/api/items/{GESPERRT}/trailer", headers=EN)
        pruefe(r.status_code == 404 and r.json().get("detail") == "No trailer" and len(jf.anfragen) == n,
               f"Trailer einer nicht sichtbaren ID: {r.status_code}, ohne Jellyfin-Anfrage")
        r = c.get(f"/api/items/{FILM}/trailer", headers=EN)
        a = jf.anfragen[-1]
        pruefe(r.status_code == 404 and r.json().get("detail") == "No trailer",
               f"gueltige ID, keine Datei -> {r.status_code} {r.text[:60]!r}")
        pruefe(a.method == "GET" and a.url.path == f"/Items/{FILM}"
               and dict(a.url.params) == {"userId": BIB_NUTZER},
               f"Trailer-Pfad ueber GET /Items/{{id}}?userId=: {a.method} {a.url}")
        pruefe(not any(x.url.path.startswith("/Users/") and x.url.path != "/Users/AuthenticateByName"
                       for x in jf.anfragen),
               "keine Anfrage an die veralteten /Users/{id}/...-Routen")

        print("[1 Kodierung beim URL-Bau]")
        pruefe(jellyfin.image_url("a?b/c#d") == f"{JF_INTERN}/Items/a%3Fb%2Fc%23d/Images/Primary",
               f"image_url kodiert: {jellyfin.image_url('a?b/c#d')}")
        pruefe(jellyfin.image_url(FILM, "Backdrop") == f"{JF_INTERN}/Items/{FILM}/Images/Backdrop",
               "echte ID unveraendert")
        for gut in (FILM, FILM.upper(), FILM_STRICHE):
            pruefe(jellyfin.ist_item_id(gut), f"ist_item_id({gut!r})")
        for schlecht in ("", "xyz", FILM + "\n", " " + FILM, FILM[:31], None, 123, f"{FILM_STRICHE}x"):
            pruefe(not jellyfin.ist_item_id(schlecht), f"nicht ist_item_id({schlecht!r})")

        print("[6 Sicherheitskoepfe]")
        for pfad, client in (("/api/health", anon), ("/health", anon), ("/metrics", anon), ("/", anon),
                             ("/movie/123", anon), ("/_app/immutable/x.js", anon),
                             ("/_app/immutable/fehlt.js", anon), ("/api/movies", anon),
                             ("/api/gibtsnicht", anon), ("/api/status", c)):
            koepfe_ok(client.get(pfad), pfad)
        koepfe_ok(anon.post("/"), "POST / (405)")
        koepfe_ok(anon.post("/api/auth/login", json={"username": "a", "password": "b"}), "Login-Fehler")
        r = anon.get("/_app/immutable/x.js")
        etag = r.headers.get("etag")
        if etag:
            koepfe_ok(anon.get("/_app/immutable/x.js", headers={"If-None-Match": etag}), "304")

        # Eine Antwort, die einen der Koepfe selbst setzt, behaelt ihren Wert.
        async def eigene_app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"x-frame-options", b"DENY"), (b"content-type", b"text/plain")]})
            await send({"type": "http.response.body", "body": b"x"})

        gesendet = []

        async def senden(n):
            gesendet.append(n)

        asyncio.run(eigene_app({"type": "http"}, None, server._mit_sicherheitskoepfen(senden)))
        k = gesendet[0]["headers"]
        pruefe([w for n_, w in k if n_ == b"x-frame-options"] == [b"DENY"]
               and (b"x-content-type-options", b"nosniff") in k and (b"referrer-policy", b"same-origin") in k,
               f"eigener Kopf bleibt, fehlende kommen dazu: {k}")
        pruefe(gesendet[1] == {"type": "http.response.body", "body": b"x"}, "Rumpf unveraendert")

    print("[4 Telemetrie]")
    # ChromaDB (mit posthog) ist seit 1.1.0 entfernt, die Pruefung seines
    # Clients entfaellt. Geblieben ist die OpenTelemetry-Anbindung von FastAPI
    # (seit 0.162): main.py schaltet sie ausdruecklich ab - auch gegen
    # FASTAPI_OTEL_AUTO_CONFIGURE=true, das dieses Szenario setzt. Geprueft
    # nach allen Anfragen oben, damit auch keine davon etwas nachgeladen hat.
    t = getattr(main.app, "_telemetry", None) or {}
    native = getattr(main.app, "_native_telemetry", None)
    pruefe(t.get("auto_configure") is False
           and all(t.get(k) is False for k in ("tracing", "metrics", "logs", "operation_spans"))
           and native is not None and not native.enabled(),
           f"FastAPI-Telemetrie aus, auch mit FASTAPI_OTEL_AUTO_CONFIGURE=true "
           f"({ {k: t.get(k) for k in ('tracing', 'metrics', 'logs', 'operation_spans', 'auto_configure')} })")
    geladen = sorted(m for m in sys.modules
                     if m.split(".")[0] in ("chromadb", "posthog") or m.startswith("opentelemetry.sdk"))
    pruefe(not geladen, f"weder chromadb/posthog noch ein OpenTelemetry-SDK geladen {geladen or ''}")


def szenario_cors_an(ordner: Path):
    pruefe(os.environ.get("CINEMATEKAI_CORS_REGEX") == r"^https://kino\.example\.org$",
           "CINEMATEKAI_CORS_REGEX gesetzt")
    umgebung(ordner)
    from starlette.testclient import TestClient
    jellyfin_nachstellen()
    import server
    import main
    from fastapi.middleware.cors import CORSMiddleware
    pruefe(sum(m.cls is CORSMiddleware for m in main.app.user_middleware) == 1, "CORS-Middleware eingehaengt")
    with TestClient(server.app) as c:
        r = c.get("/api/health", headers={"Origin": "https://kino.example.org"})
        pruefe(r.headers.get("access-control-allow-origin") == "https://kino.example.org"
               and r.headers.get("access-control-allow-credentials") == "true",
               f"erlaubter Ursprung bekommt CORS-Koepfe: {dict(r.headers)}")
        koepfe_ok(r, "GET mit CORS")
        r = c.options("/api/movies", headers={"Origin": "https://kino.example.org",
                                              "Access-Control-Request-Method": "GET"})
        pruefe(r.status_code == 200 and r.headers.get("access-control-allow-origin") == "https://kino.example.org",
               f"Preflight erlaubt ({r.status_code})")
        koepfe_ok(r, "Preflight")
        for herkunft in ("http://192.168.1.10:8095", "https://kino.example.org.boese.example"):
            r = c.get("/api/health", headers={"Origin": herkunft})
            pruefe("access-control-allow-origin" not in r.headers, f"anderer Ursprung {herkunft}: kein CORS-Kopf")


def szenario_doku_an(ordner: Path):
    pruefe(os.environ.get("CINEMATEKAI_API_DOCS") == "1", "CINEMATEKAI_API_DOCS=1 gesetzt")
    umgebung(ordner)
    from starlette.testclient import TestClient
    jellyfin_nachstellen()
    import server
    import config
    with TestClient(server.app) as c:
        r = c.get("/api/docs")
        pruefe(r.status_code == 200 and "swagger" in r.text.lower() and "/api/openapi.json" in r.text,
               f"/api/docs da und zeigt auf /api/openapi.json ({r.status_code})")
        koepfe_ok(r, "/api/docs")
        r = c.get("/api/openapi.json")
        pruefe(r.status_code == 200 and r.json()["info"]["version"] == config.VERSION,
               f"/api/openapi.json mit Version {r.json().get('info', {}).get('version') if r.status_code == 200 else r.status_code}")
        pruefe(c.get("/api/redoc").status_code == 200, "/api/redoc da")


class _MultipartSperre(importlib.abc.MetaPathFinder):
    """Tut so, als sei python-multipart nicht installiert. ModuleNotFoundError
    und nicht nur ImportError: Starlette faengt beim Import genau diesen ab,
    so wie es bei einem wirklich fehlenden Paket passiert."""

    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in ("multipart", "python_multipart"):
            raise ModuleNotFoundError(f"No module named {name!r} (fuer den Test gesperrt)", name=name)
        return None


def szenario_ohne_multipart(ordner: Path):
    for name in list(sys.modules):
        if name.split(".")[0] in ("multipart", "python_multipart"):
            del sys.modules[name]
    sys.meta_path.insert(0, _MultipartSperre())
    try:
        importlib.import_module("python_multipart")
        pruefe(False, "Sperre greift nicht")
    except ImportError:
        pruefe(True, "python-multipart in diesem Prozess nicht importierbar")
    umgebung(ordner)
    from starlette.testclient import TestClient
    jellyfin_nachstellen()
    try:
        import server
    except Exception as e:  # FastAPI wirft beim Anlegen einer Form-Route ohne multipart
        pruefe(False, f"Backend laesst sich ohne python-multipart nicht laden: {e!r}")
        return
    pruefe(True, "Backend laedt ohne python-multipart")
    with TestClient(server.app) as c:
        pruefe(c.get("/api/health").status_code == 200, "/api/health")
        pruefe(c.get("/api/setup/status").status_code == 200, "/api/setup/status")
        r = c.post("/api/auth/login", json={"username": "a", "password": "b"})
        pruefe(r.status_code == 503, f"JSON-Anmeldung ohne Einrichtung -> {r.status_code}")
        angemeldet(c)
        r = c.put("/api/admin/settings/general", json={"language": "de"})
        pruefe(r.status_code == 200, f"PUT mit JSON-Rumpf (Body dict) -> {r.status_code}")
        r = c.post("/api/movies/x/rating", json={"rating": 5})
        pruefe(r.status_code == 404, f"POST mit Pydantic-Rumpf -> {r.status_code}")


SZENARIEN = {
    "standard": (szenario_standard, {"FASTAPI_OTEL_AUTO_CONFIGURE": "true"}),
    "cors_an": (szenario_cors_an, {"CINEMATEKAI_CORS_REGEX": r"^https://kino\.example\.org$"}),
    "doku_an": (szenario_doku_an, {"CINEMATEKAI_API_DOCS": "1"}),
    "ohne_multipart": (szenario_ohne_multipart, {}),
}


# ---------------------------------------------------------------------------
# Dateien (ohne Backend-Import: config.py legte sonst /app/data an)
# ---------------------------------------------------------------------------

def dateien_pruefen():
    print("=== dateien ===")
    lies = lambda rel: (REPO / rel).read_text(encoding="utf-8")  # noqa: E731
    version = re.search(r'^VERSION = "([^"]+)"', lies("backend/config.py"), re.M)
    v = version.group(1) if version else "?"
    pruefe(version and re.fullmatch(r"\d+\.\d+\.\d+", v), f"config.py: VERSION = {v} (Format x.y.z)")
    paket = json.loads(lies("frontend/package.json"))
    pruefe(paket.get("version") == v, f"frontend/package.json version {paket.get('version')}")
    lock = json.loads(lies("frontend/package-lock.json"))
    pruefe(lock.get("version") == v and lock.get("packages", {}).get("", {}).get("version") == v,
           f"package-lock.json passt dazu ({lock.get('version')}, {lock.get('packages', {}).get('', {}).get('version')})")
    for rel in ("backend/main.py", "backend/jellyfin.py"):
        t = lies(rel)
        pruefe(not re.search(r'Version="0\.2"|version="0\.2\.0"|Version="1\.0"', t),
               f"{rel}: keine fest verdrahtete alte Versionsnummer")
    layout = lies("frontend/src/routes/+layout.svelte")
    pruefe("CinematekAI {backend.version}" in layout, "Abspann zeigt die Version")
    pruefe("backend.version = d.version" in lies("frontend/src/lib/auth.svelte.js"),
           "auth.svelte.js uebernimmt die Version aus /auth/me")

    docker = lies("Dockerfile")
    # Seit P14 (arm64): "FROM --platform=$BUILDPLATFORM node:22-alpine AS oberflaeche".
    pruefe("node:22-alpine AS oberflaeche" in docker and "node:20" not in docker, "Dockerfile: node:22-alpine")
    # Bis 1.0.1 stand hier ENV ANONYMIZED_TELEMETRY=False fuer Chroma; Chroma
    # ist seit 1.1.0 entfernt. Jetzt: keine Zeile im Image, die Telemetrie
    # (OpenTelemetry, auch FASTAPI_OTEL_AUTO_CONFIGURE) einschalten koennte.
    otel = [z.strip() for z in docker.splitlines() if "OTEL" in z.upper() and not z.lstrip().startswith("#")]
    pruefe(not otel, f"Dockerfile: keine Telemetrie-Variable (OTEL...) {otel or ''}")
    for rel, node, cors_aus in (("README.md", "Node 22 or newer", "| off (not needed"),
                                ("README.de.md", "Node 22 oder neuer", "| aus (nicht nötig")):
        t = lies(rel)
        pruefe(node in t and "Node 20" not in t, f"{rel}: {node}")
        cors = next((z for z in t.splitlines() if z.startswith("| `CINEMATEKAI_CORS_REGEX`")), "")
        pruefe(cors_aus in cors, f"{rel}: CORS standardmaessig aus")
        pruefe(any(z.startswith("| `CINEMATEKAI_API_DOCS`") for z in t.splitlines()), f"{rel}: CINEMATEKAI_API_DOCS")

    anf = [z.strip() for z in lies("backend/requirements.txt").splitlines()]
    pruefe(not any(z.lower().startswith("python-multipart") for z in anf if not z.startswith("#")),
           "requirements.txt ohne python-multipart")
    treffer = []
    for datei in BACKEND.glob("*.py"):
        for nr, zeile in enumerate(datei.read_text(encoding="utf-8").splitlines(), 1):
            code = zeile.split("#", 1)[0]
            if re.search(r"\b(Form|File|UploadFile)\s*\(|\bUploadFile\b|\.form\s*\(|import\s+multipart|"
                         r"python_multipart", code):
                treffer.append(f"{datei.name}:{nr}")
    pruefe(not treffer, f"kein Endpunkt nutzt Form/File/UploadFile/request.form {treffer}")
    jf = lies("backend/jellyfin.py")
    pruefe('f"{_url()}/Users/{_bib_nutzer()}/Items/{item_id}"' not in jf, "fetch_item_path ohne /Users/{uid}/Items")


if __name__ == "__main__":
    if len(sys.argv) > 2:
        name, ordner = sys.argv[1], Path(sys.argv[2])
        print(f"=== {name} ===")
        try:
            SZENARIEN[name][0](ordner)
        except Exception:
            import traceback
            traceback.print_exc()
            fehler.append(f"{name}: Ausnahme")
        print(f"--- {name}: {len(fehler)} Fehler")
        sys.exit(1 if fehler else 0)

    namen = sys.argv[1:] or ["dateien", *SZENARIEN]
    gesamt = 0
    if "dateien" in namen:
        dateien_pruefen()
        print(f"--- dateien: {len(fehler)} Fehler")
        gesamt += bool(fehler)
    wurzel = Path(tempfile.mkdtemp(prefix="cinematekai-sicherheit-"))
    for name in namen:
        if name == "dateien":
            continue
        ordner = wurzel / name
        ordner.mkdir(parents=True, exist_ok=True)
        env = {k: v for k, v in os.environ.items()
               if k not in ("FASTAPI_OTEL_AUTO_CONFIGURE", "CINEMATEKAI_CORS_REGEX", "CINEMATEKAI_API_DOCS")}
        env.update(SZENARIEN[name][1])
        env.setdefault("PYTHONIOENCODING", "utf-8")
        rc = subprocess.run([sys.executable, __file__, name, str(ordner)], env=env).returncode
        gesamt += rc != 0
    shutil.rmtree(wurzel, ignore_errors=True)
    print("\nERGEBNIS:", "alles gruen" if not gesamt else f"{gesamt} Teil(e) mit Fehlern")
    sys.exit(1 if gesamt else 0)
