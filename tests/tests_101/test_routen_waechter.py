"""Routen-Waechter fuer 1.0.1: keine Route von main.app liefert ohne Anmeldung
Daten, ausser den ausdruecklich oeffentlichen (OEFFENTLICH, mit Begruendung).

Aufruf (Python 3.12 mit backend/requirements.txt):
    python test_routen_waechter.py

Eigener temp-Datenordner per CINEMATEKAI_DATA, echtes Backend ueber server.py
(also mit /api-Praefix wie im Betrieb), Jellyfin per httpx.MockTransport
nachgestellt - kein echter Netzaufruf. Gezaehlt werden ALLE Routen, auch die
eingebundener Router (app.include_router; seit FastAPI 0.162 als
_IncludedRouter in app.routes, nicht mehr als kopierte APIRoutes).
Geprueft wird in zwei Zustaenden:

  frisch        noch nicht eingerichtet (kein Nutzer, kein Jellyfin)
  eingerichtet  Jellyfin eingetragen, ein Admin und eine normale Person
                (mit abgeglichener Sichtbarkeit: sie darf den Testfilm sehen)

je Zustand:
  * Die Menge der Routen ohne require_user ist genau OEFFENTLICH. Eine neue
    Route ohne Anmeldung oder ein veralteter Eintrag in der Liste faellt auf.
  * JEDE andere Route (alle Methoden) antwortet ohne Cookie, mit unbekanntem
    und mit abgelaufenem Sitzungs-Cookie mit 401 - und loest dabei keine
    einzige Anfrage an Jellyfin aus.
  * Die oeffentlichen Routen liefern nur, was sie sollen (keine Adressen,
    keine Titel, keine Namen).
  * Admin-Routen (/admin/..., Sync der Bibliothek, Cron, Einbettung) lehnen
    eine normale Person mit 403 ab.
  * Die Dateien, die Anmelde- und Einrichtungsseite vor der Anmeldung laden
    (Huelle, Skripte, Favicon, Manifest samt Icons, Schriften, Banner, Logos),
    kommen ohne Cookie mit passendem Inhaltstyp.
  * Gegenprobe mit Sitzung: ohne gespeicherte Sichtbarkeit sieht die Person
    nichts (Liste leer, Trailer 404 trotz Datei), mit Sichtbarkeit kommt sie
    durch; der Trailer (200 und 206) wird wie die Bilder nur "private"
    zwischengespeichert.
"""
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

FRONTEND = Path(os.environ.get("CINEMATEKAI_TEST_FRONTEND") or Path(__file__).resolve().parents[2] / "frontend")
# Nur fuer die Gegenprobe gegen einen anderen Stand des Backends (z. B. 1.0.0
# aus git); sonst immer das Backend im Repo.
BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND")
               or Path(__file__).resolve().parents[2] / "backend")

JF_HOST = "jf-intern.example"
JF_INTERN = f"http://{JF_HOST}:8096"
JF_SCHLUESSEL = "jfkey0123456789abcdef0123456789ab"
ADMIN_JF = "0123456789abcdef0123456789abcdef"
PERSON_JF = "fedcba9876543210fedcba9876543210"
FILM = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
GEHEIM_TITEL = "Geheimer Testfilm Zwielicht"
GEHEIM_NAME = "Testperson Wunderlich"

# Routen, die ohne Anmeldung antworten duerfen - je mit Begruendung. Alles
# andere muss 401 liefern. (Methode, Pfad innerhalb von main.app.)
OEFFENTLICH = {
    ("GET", "/health"):
        "Gesundheitspruefung fuer Container (HEALTHCHECK) und Monitoring; nur ok + Version",
    ("GET", "/metrics"):
        "Prometheus scrapt ohne Sitzung; nur Zaehler und Zustaende, keine Titel oder Namen",
    ("POST", "/auth/login"):
        "die Anmeldung selbst",
    ("POST", "/auth/logout"):
        "loescht nur die eigene Sitzung bzw. das Cookie; ohne Cookie wirkungslos",
    ("GET", "/auth/me"):
        "die Oberflaeche fragt vor jeder Seite, ob jemand angemeldet ist; ohne Sitzung nur logged_in=false",
    ("GET", "/setup/status"):
        "Oberflaeche entscheidet vor der Anmeldung, ob sie zum Assistenten leitet; nur Ja/Nein und Vorgabe-Sprache",
    ("POST", "/setup/jellyfin/pruefen"):
        "Einrichtungsassistent Schritt 1, bevor es einen Nutzer gibt; danach 403",
    ("POST", "/setup/jellyfin"):
        "Einrichtungsassistent legt den ersten Admin an, bevor es einen Nutzer gibt; danach 403",
}

# Routen, die nur Admins ausfuehren duerfen, an Pfad und Methode erkannt. Die
# Liste ist bewusst ein Muster: eine neue /admin/-Route ohne require_admin
# faellt so auf, ohne dass jemand daran denken muss, sie hier einzutragen.
ADMIN_MUSTER = (
    (None, re.compile(r"^/admin(/|$)")),
    ("POST", re.compile(r"^/sync$")),
    (None, re.compile(r"^/cron(/|$)")),
    (None, re.compile(r"^/embed-")),
    (None, re.compile(r"^/rebuild-embeddings$")),
)

fehler: list[str] = []


def pruefe(bedingung, text):
    if bedingung:
        print("  ok   ", text)
    else:
        print("  FEHLER", text)
        fehler.append(text)


# ---------------------------------------------------------------------------
# Umgebung
# ---------------------------------------------------------------------------

def statischer_ordner(ordner: Path) -> tuple[Path, bool]:
    """Die gebaute Oberflaeche, wenn es sie gibt (dann zaehlen auch ihre
    Skripte), sonst frontend/static mit einer Huelle als index.html. Nur
    gelesen; der Test schreibt nie in das Repo."""
    build = FRONTEND / "build"
    if (build / "index.html").is_file():
        return build, True
    static = ordner / "static"
    shutil.copytree(FRONTEND / "static", static)
    (static / "index.html").write_text("<!doctype html><title>SPA-HUELLE</title>", encoding="utf-8")
    return static, False


def umgebung(ordner: Path) -> tuple[Path, bool]:
    static, gebaut = statischer_ordner(ordner)
    os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")
    os.environ["CINEMATEKAI_STATIC"] = str(static)
    os.environ["CINEMATEKAI_CONFIG"] = str(ordner / "gibt-es-nicht.yaml")
    for name in ("CINEMATEKAI_CORS_REGEX", "CINEMATEKAI_API_DOCS"):
        os.environ.pop(name, None)
    sys.path.insert(0, str(BACKEND))
    return static, gebaut


class Jellyfin:
    """Nachgestelltes Jellyfin: merkt sich jede Anfrage. Die Anmeldung schlaegt
    immer fehl (401), alles andere ist 404 - fuer diesen Test muss nichts davon
    gelingen, er zaehlt nur, OB Jellyfin gefragt wurde."""

    def __init__(self):
        self.anfragen = []

    def __call__(self, request):
        import httpx
        self.anfragen.append(request)
        if request.method == "POST" and request.url.path == "/Users/AuthenticateByName":
            return httpx.Response(401, request=request)
        return httpx.Response(404, request=request)


def netz_abklemmen() -> Jellyfin:
    """httpx.Client fuer alle Module auf den Nachbau umbiegen, und die
    Modul-Funktionen (httpx.get/post/stream), die ihren eigenen Client bauen,
    ganz sperren - ein echter Netzaufruf soll in diesem Test unmoeglich sein."""
    import httpx
    import starlette.testclient  # noqa: F401  (bringt seinen eigenen Transport mit)
    jf = Jellyfin()
    original = httpx.Client

    class Client(original):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(jf)
            super().__init__(*a, **kw)

    httpx.Client = Client

    def gesperrt(*a, **kw):
        jf.anfragen.append(("gesperrt", a))
        raise httpx.ConnectError("Netz im Test gesperrt")

    for name in ("get", "post", "put", "delete", "request", "stream"):
        setattr(httpx, name, gesperrt)
    return jf


# ---------------------------------------------------------------------------
# Routen
# ---------------------------------------------------------------------------

def abhaengigkeiten(dependant, acc=None) -> set:
    acc = set() if acc is None else acc
    for sub in dependant.dependencies:
        acc.add(getattr(sub.call, "__name__", repr(sub.call)))
        abhaengigkeiten(sub, acc)
    return acc


def eingebunden(r) -> bool:
    """Ein per include_router eingebundener Router. FastAPI kopiert dessen
    Routen seit 0.162 nicht mehr in app.routes, sondern legt einen Verweis ab
    (fastapi.routing._IncludedRouter). Ohne Abstieg saehe der Waechter die
    Routen darin gar nicht - bei main.app die Einrichtung (/setup/...) und die
    Admin-Einstellungen aus einstellungen_api."""
    return hasattr(r, "original_router") and hasattr(r, "include_context")


def routen(main) -> list[tuple[str, str, object]]:
    """Alle Methode/Pfad-Paare von main.app, eingebundene Router rekursiv.
    Fuer eingebundene Routen steht statt der APIRoute ihr wirksamer Zustand
    (Pfad samt Praefix, Abhaengigkeiten samt denen des Einbindens) - also
    das, was FastAPI bei einer Anfrage wirklich ausfuehrt."""
    from fastapi.routing import APIRoute
    out = []

    def absteigen(liste):
        for r in liste:
            if isinstance(r, APIRoute):
                for m in sorted(r.methods):
                    out.append((m, r.path, r))
            elif eingebunden(r):
                for k in r.effective_candidates():
                    if eingebunden(k):
                        absteigen([k])
                    elif isinstance(getattr(k, "original_route", None), APIRoute):
                        for m in sorted(k.methods):
                            out.append((m, k.path, k))

    absteigen(main.app.routes)
    return out


def api_routen_gezaehlt(liste) -> int:
    """Methode/Pfad-Paare aller APIRoutes, direkt ueber original_router.routes
    gezaehlt - Gegenprobe, dass routen() keine eingebundene Route verliert."""
    from fastapi.routing import APIRoute
    n = 0
    for r in liste:
        if isinstance(r, APIRoute):
            n += len(r.methods)
        elif eingebunden(r):
            n += api_routen_gezaehlt(r.original_router.routes)
    return n


def andere_routen(router) -> list[str]:
    """Alles ausser APIRoutes: Mounts, Starlette-Routen, WebSockets ... Ein
    eingebundener Router zaehlt nicht selbst, wohl aber alles in ihm, was
    keine APIRoute ist (rekursiv)."""
    from fastapi.routing import APIRoute
    out = [type(r).__name__ for r in getattr(router, "_low_priority_routes", None) or []]
    if getattr(router, "_frontend_routes", None) is not None:
        out.append(type(router._frontend_routes).__name__)
    for r in router.routes:
        if isinstance(r, APIRoute):
            continue
        if eingebunden(r):
            out += [f"{type(r).__name__}>{x}" for x in andere_routen(r.original_router)]
            continue
        out.append(type(r).__name__)
    return out


def beispielpfad(route) -> str:
    """Pfad mit gueltigen Platzhaltern: Zahlen fuer int-Parameter, sonst eine
    echte Jellyfin-ID, damit keine ID-Pruefung vor der Anmeldung greift und
    das Ergebnis verfaelscht."""
    pfad = route.path
    for feld in route.dependant.path_params:
        typ = getattr(feld.field_info, "annotation", None) or getattr(feld, "type_", None)
        wert = "1" if typ is int else ("general" if feld.name == "abschnitt" else FILM)
        pfad = pfad.replace("{" + feld.name + "}", wert)
    return pfad


def ist_admin_route(methode: str, pfad: str) -> bool:
    return any((m is None or m == methode) and muster.search(pfad) for m, muster in ADMIN_MUSTER)


def ohne_anmeldung_alle(client, jf, routenliste, zustand: str):
    """Jede nicht oeffentliche Route ohne / mit unbrauchbarem Cookie aufrufen."""
    import database
    from sqlmodel import select
    # Abgelaufene Sitzung eines echten Nutzers (falls es schon einen gibt).
    with database.get_session() as s:
        nutzer = s.exec(select(database.User)).first()
        abgelaufen = None
        if nutzer is not None:
            abgelaufen = "abgelaufen-" + zustand
            s.add(database.UserSession(token=abgelaufen, user_id=nutzer.id,
                                       expires_at=datetime.utcnow() - timedelta(minutes=1)))
            s.commit()

    varianten = [("ohne Cookie", None), ("unbekanntes Cookie", "gibt-es-nicht-123")]
    if abgelaufen:
        varianten.append(("abgelaufenes Cookie", abgelaufen))

    for beschreibung, cookie in varianten:
        vorher = len(jf.anfragen)
        falsch = []
        geprueft = 0
        for methode, pfad, route in routenliste:
            if (methode, pfad) in OEFFENTLICH:
                continue
            client.cookies.clear()
            if cookie:
                client.cookies.set("cinematekai_session", cookie)
            r = client.request(methode, "/api" + beispielpfad(route))
            geprueft += 1
            if r.status_code != 401:
                falsch.append(f"{methode} {pfad} -> {r.status_code} {r.text[:80]!r}")
        client.cookies.clear()
        pruefe(not falsch, f"[{zustand}] {beschreibung}: {geprueft} Routen -> 401"
               + ("" if not falsch else " - abweichend: " + "; ".join(falsch)))
        pruefe(len(jf.anfragen) == vorher,
               f"[{zustand}] {beschreibung}: keine Anfrage an Jellyfin ({len(jf.anfragen) - vorher})")


def oeffentliche_pruefen(client, jf, zustand: str, eingerichtet: bool):
    client.cookies.clear()
    for pfad in ("/health", "/api/health"):
        r = client.get(pfad)
        d = r.json() if r.status_code == 200 else {}
        pruefe(r.status_code == 200 and set(d) == {"ok", "version"} and d["ok"] is True,
               f"[{zustand}] {pfad}: nur ok + version ({r.status_code} {r.text[:60]})")

    r = client.get("/metrics")
    zeilen = [z for z in r.text.splitlines() if z.strip()]
    nur_zahlen = all(z.startswith("# ") or re.fullmatch(r'cinematekai_[a-z_]+(\{[a-z]+="[^"]*"\})? -?[0-9.]+', z)
                     for z in zeilen)
    pruefe(r.status_code == 200 and r.headers["content-type"].startswith("text/plain") and nur_zahlen,
           f"[{zustand}] /metrics: nur Kennzahlen ({len(zeilen)} Zeilen)")
    verraten = [w for w in (GEHEIM_TITEL, GEHEIM_NAME, "admin", JF_HOST, "http") if w in r.text]
    pruefe(not verraten, f"[{zustand}] /metrics ohne Titel, Namen, Adressen {verraten or ''}")

    r = client.get("/api/auth/me")
    pruefe(r.status_code == 200 and r.json() == {"logged_in": False},
           f"[{zustand}] /auth/me ohne Sitzung: {r.text}")

    r = client.post("/api/auth/logout")
    pruefe(r.status_code == 200 and r.json() == {"ok": True}, f"[{zustand}] /auth/logout ohne Sitzung: {r.text}")

    r = client.get("/api/setup/status")
    d = r.json() if r.status_code == 200 else {}
    erwartet = {"eingerichtet", "jellyfin", "nutzer", "llm", "einbettung", "sprache"}
    pruefe(r.status_code == 200 and set(d) == erwartet
           and all(isinstance(d[k], bool) for k in erwartet - {"sprache"})
           and d.get("sprache") in ("de", "en"),
           f"[{zustand}] /setup/status: nur Ja/Nein + Sprache {d}")
    pruefe(d.get("eingerichtet") is eingerichtet, f"[{zustand}] /setup/status eingerichtet={d.get('eingerichtet')}")
    pruefe(JF_HOST not in r.text and "http" not in r.text, f"[{zustand}] /setup/status ohne Adressen")

    # Anmeldung mit falschem Passwort: nie eine Sitzung, nie Interna.
    r = client.post("/api/auth/login", json={"username": "gast", "password": "falsch"})
    pruefe(r.status_code == (401 if eingerichtet else 503)
           and "cinematekai_session" not in r.headers.get("set-cookie", "")
           and JF_HOST not in r.text,
           f"[{zustand}] /auth/login falsch -> {r.status_code}, keine Sitzung, keine Adresse")

    koerper = {"url": JF_INTERN, "username": "gast", "password": "x"}
    if eingerichtet:
        vorher = len(jf.anfragen)
        for pfad, body in (("/api/setup/jellyfin/pruefen", {"url": JF_INTERN}),
                           ("/api/setup/jellyfin", koerper)):
            r = client.post(pfad, json=body)
            pruefe(r.status_code == 403, f"[{zustand}] {pfad} nach der Einrichtung -> {r.status_code}")
        pruefe(len(jf.anfragen) == vorher, f"[{zustand}] Einrichtung gesperrt, ohne Jellyfin zu fragen")
    else:
        # Vor der Einrichtung offen: die Antwort kommt vom Assistenten selbst
        # (Jellyfin nachgestellt und nicht erreichbar), nicht von der Anmeldung.
        r = client.post("/api/setup/jellyfin/pruefen", json={"url": JF_INTERN})
        pruefe(r.status_code not in (401, 403), f"[{zustand}] /setup/jellyfin/pruefen offen -> {r.status_code}")
        r = client.post("/api/setup/jellyfin", json=koerper)
        pruefe(r.status_code not in (401, 403) and "cinematekai_session" not in r.headers.get("set-cookie", ""),
               f"[{zustand}] /setup/jellyfin offen, ohne Erfolg keine Sitzung -> {r.status_code}")


def statische_pruefen(client, static: Path, gebaut: bool):
    """Alles, was vor der Anmeldung geladen wird, ohne Cookie."""
    client.cookies.clear()
    typen = {".png": "image/png", ".ico": "image/x-icon", ".svg": "image/svg+xml",
             ".css": "text/css", ".woff2": "font/woff2", ".js": "text/javascript",
             ".webmanifest": "application/manifest+json", ".json": "application/json"}

    pfade = set()
    app_html = (FRONTEND / "src" / "app.html").read_text(encoding="utf-8")
    pfade |= {"/" + p for p in re.findall(r"%sveltekit\.assets%/([^\"']+)", app_html)}
    for seite in ("login", "setup"):
        quelle = (FRONTEND / "src" / "routes" / seite / "+page.svelte").read_text(encoding="utf-8")
        pfade |= set(re.findall(r'src="(/[^"{}]+)"', quelle))
    manifest = json.loads((static / "manifest.webmanifest").read_text(encoding="utf-8"))
    pfade |= {i["src"] for i in manifest.get("icons", [])}
    fonts_css = (static / "fonts.css").read_text(encoding="utf-8")
    pfade |= set(re.findall(r"url\('?(/[^')]+)'?\)", fonts_css))
    pfade.add("/tmdb/tmdb-logo.svg")       # Abspann (nach der Anmeldung, aber statisch)
    if gebaut:
        index = (static / "index.html").read_text(encoding="utf-8")
        pfade |= {p for p in re.findall(r'(?:href|src|import\()\s*=?\s*["\'](/_app/[^"\']+)["\']', index)}

    falsch = []
    for pfad in sorted(pfade):
        r = client.get(pfad)
        erwartet = typen.get(Path(pfad).suffix.lower())
        ok = (r.status_code == 200 and (erwartet is None or r.headers.get("content-type", "").startswith(erwartet))
              and r.headers.get("x-content-type-options") == "nosniff")
        if not ok:
            falsch.append(f"{pfad} -> {r.status_code} {r.headers.get('content-type')}")
    pruefe(len(pfade) >= 8 and not falsch,
           f"{len(pfade)} statische Dateien vor der Anmeldung ohne Cookie mit passendem Typ"
           + ("" if not falsch else ": " + "; ".join(falsch)))
    for seite in ("/", "/login", "/setup", "/movies"):
        r = client.get(seite)
        pruefe(r.status_code == 200 and r.headers["content-type"].startswith("text/html"),
               f"Seite {seite} ohne Cookie: Huelle der Oberflaeche ({r.status_code})")


# ---------------------------------------------------------------------------
# Ablauf
# ---------------------------------------------------------------------------

def main_ablauf(ordner: Path):
    static, gebaut = umgebung(ordner)
    print(f"Oberflaeche: {'gebaute Fassung' if gebaut else 'frontend/static + Huelle'} ({static})")
    jf = netz_abklemmen()
    from starlette.testclient import TestClient
    import server
    import main
    import auth
    import database
    import settings
    import llm_client
    import anbieter
    import sichtbarkeit
    from fastapi.routing import APIRoute
    from sqlmodel import select

    # Keine Proben nach draussen (/metrics fragt die KI-Dienste ab).
    llm_client.is_available = lambda: False
    anbieter.einbettung_verfuegbar = lambda: False

    liste = routen(main)
    print(f"[Routen] {len(liste)} Methode/Pfad-Paare in main.app")
    gezaehlt = api_routen_gezaehlt(main.app.routes)
    aus_routern = [(m, p) for m, p, r in liste if not isinstance(r, APIRoute)]
    pruefe(len(liste) == gezaehlt and len({(m, p) for m, p, r in liste}) == len(liste),
           f"alle {gezaehlt} Routen erfasst, auch {len(aus_routern)} aus eingebundenen Routern, keine doppelt")
    pruefe(("GET", "/setup/status") in aus_routern and ("GET", "/admin/settings") in aus_routern,
           "Routen aus einstellungen_api (Einrichtung, Admin-Einstellungen) sind dabei")
    ohne_anmeldung = {(m, p) for m, p, r in liste
                      if "require_user" not in abhaengigkeiten(r.dependant)}
    pruefe(ohne_anmeldung == set(OEFFENTLICH),
           "Routen ohne require_user sind genau die oeffentlichen"
           + ("" if ohne_anmeldung == set(OEFFENTLICH) else
              f" - zusaetzlich offen: {sorted(ohne_anmeldung - set(OEFFENTLICH))},"
              f" in der Liste, aber nicht (mehr) offen/vorhanden: {sorted(set(OEFFENTLICH) - ohne_anmeldung)}"))
    for (m, p), grund in sorted(OEFFENTLICH.items()):
        print(f"         offen: {m:6} {p:28} {grund}")
    admin_routen = [(m, p, r) for m, p, r in liste if ist_admin_route(m, p)]
    ohne_admin = [f"{m} {p}" for m, p, r in admin_routen if "require_admin" not in abhaengigkeiten(r.dependant)]
    pruefe(len(admin_routen) >= 20 and not ohne_admin,
           f"{len(admin_routen)} Admin-Routen haengen an require_admin {ohne_admin or ''}")
    pruefe(main.app.openapi_url is None and main.app.docs_url is None, "API-Doku aus (keine weitere offene Route)")
    andere = andere_routen(main.app.router)
    pruefe(not andere, "keine weiteren Routen/Mounts ausser APIRoute (eingebundene Router nur mit APIRoutes) "
           + str(andere or ""))

    with TestClient(server.app) as c:
        print("[frisch: nicht eingerichtet]")
        ohne_anmeldung_alle(c, jf, liste, "frisch")
        oeffentliche_pruefen(c, jf, "frisch", eingerichtet=False)
        statische_pruefen(c, static, gebaut)

        print("[eingerichtet]")
        settings.speichern("jellyfin", {"url": JF_INTERN, "api_key": JF_SCHLUESSEL, "user_id": ADMIN_JF})
        with database.get_session() as s:
            admin = database.User(jellyfin_user_id=ADMIN_JF, jellyfin_username="admin",
                                  display_name="Admin", is_admin=True)
            person = database.User(jellyfin_user_id=PERSON_JF, jellyfin_username="person",
                                   display_name=GEHEIM_NAME, is_admin=False)
            s.add(admin)
            s.add(person)
            s.add(database.Movie(id=FILM, name=GEHEIM_TITEL, year=2001))
            s.commit()
            person_id = s.exec(select(database.User).where(database.User.jellyfin_user_id == PERSON_JF)).first().id
        ohne_anmeldung_alle(c, jf, liste, "eingerichtet")
        oeffentliche_pruefen(c, jf, "eingerichtet", eingerichtet=True)

        print("[normale Person an Admin-Routen]")
        token = auth.sitzung_anlegen(person_id)
        vorher = len(jf.anfragen)
        falsch = []
        for m, p, r in admin_routen:
            c.cookies.clear()
            c.cookies.set("cinematekai_session", token)
            antwort = c.request(m, "/api" + beispielpfad(r))
            if antwort.status_code != 403:
                falsch.append(f"{m} {p} -> {antwort.status_code}")
        c.cookies.clear()
        pruefe(not falsch, f"{len(admin_routen)} Admin-Routen -> 403 fuer eine normale Person {falsch or ''}")
        pruefe(len(jf.anfragen) == vorher, "dabei keine Anfrage an Jellyfin")

        print("[Gegenprobe: mit Sitzung kommt man durch]")
        c.cookies.set("cinematekai_session", token)
        trailer = ordner / "trailer.mp4"
        trailer.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 100)
        main.trailer_pfad = lambda item_id, medien_wurzel=None: str(trailer)
        # Seit 1.2.0 fail-closed: ohne gespeicherte Sichtbarkeit (noch kein
        # Abgleich mit Jellyfin) sieht auch eine gueltige Sitzung nichts.
        vorher = len(jf.anfragen)
        r = c.get("/api/movies")
        d = r.json() if r.status_code == 200 else {}
        pruefe(r.status_code == 200 and d.get("total") == 0 and d.get("items") == [] and GEHEIM_TITEL not in r.text,
               f"/movies mit Sitzung, aber ohne Abgleich: leer ({r.status_code}, total {d.get('total')})")
        r = c.get(f"/api/items/{FILM}/trailer")
        pruefe(r.status_code == 404 and "cache-control" not in r.headers,
               f"Trailer ohne Abgleich trotz vorhandener Datei -> {r.status_code}")
        pruefe(len(jf.anfragen) == vorher, "dabei keine Anfrage an Jellyfin")
        # Abgleich wie nach einer Anmeldung: die Person darf den Testfilm sehen.
        sichtbarkeit.speichern(person_id, "movie", [FILM])
        sichtbarkeit.speichern(person_id, "series", [])
        r = c.get("/api/auth/me")
        pruefe(r.status_code == 200 and r.json().get("logged_in") is True
               and r.json().get("abgleich_ausstehend") is False, f"/auth/me mit Sitzung ({r.status_code})")
        r = c.get("/api/movies")
        pruefe(r.status_code == 200 and GEHEIM_TITEL in r.text, f"/movies mit Sitzung liefert die Liste ({r.status_code})")

        print("[Trailer: nur privat zwischenspeichern]")
        # Die Antwort setzt eine Anmeldung voraus und haengt von der Sichtbarkeit
        # des Kontos ab - wie beim Bild-Proxy darf sie kein geteilter Cache halten.
        r = c.get(f"/api/items/{FILM}/trailer")
        pruefe(r.status_code == 200 and r.headers.get("cache-control") == "private, max-age=86400",
               f"Trailer 200: Cache-Control {r.headers.get('cache-control')!r}")
        r = c.get(f"/api/items/{FILM}/trailer", headers={"Range": "bytes=0-9"})
        pruefe(r.status_code == 206 and r.headers.get("cache-control") == "private, max-age=86400"
               and len(r.content) == 10,
               f"Trailer 206: Cache-Control {r.headers.get('cache-control')!r}")
        c.cookies.clear()
        r = c.get(f"/api/items/{FILM}/trailer")
        pruefe(r.status_code == 401, f"Trailer ohne Sitzung trotz vorhandener Datei -> {r.status_code}")


if __name__ == "__main__":
    wurzel = Path(tempfile.mkdtemp(prefix="cinematekai-routen-"))
    try:
        main_ablauf(wurzel)
    except Exception:
        import traceback
        traceback.print_exc()
        fehler.append("Ausnahme")
    finally:
        shutil.rmtree(wurzel, ignore_errors=True)
    print(f"\nERGEBNIS: {'alles gruen' if not fehler else str(len(fehler)) + ' Fehler'}")
    for f in fehler:
        print("  -", f)
    sys.exit(1 if fehler else 0)
