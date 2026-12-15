"""CinematekAI mit erfundener Bibliothek starten - fuer Screenshots und zum Ausprobieren.

    python tools/demo/demo.py [--sprache de|en] [--port 8199]

Startet das echte Backend samt gebauter Oberflaeche (frontend/build) auf
http://127.0.0.1:<port>, mit frischem Datenordner im Temp-Verzeichnis.
Jellyfin und Ollama sind nachgestellt (jellyfin_nachbau.py, ki_nachbau.py):
Anfragen an deren Fantasie-Adressen beantwortet der Prozess selbst. Jede
andere Verbindung ausser zu 127.0.0.1 ist gesperrt - die Demo geht nie ins Netz.

Anmelden: Mira (Admin), Jonas, Lea oder Pip, Passwort beliebig.

Ablauf: Einstellungen und Konten anlegen, dann die taegliche Kette einmal
laufen lassen (Abgleich, Einbetten, Tagesauswahl mit Kurator, Chat-Vorlauf ...),
danach ein paar Eintraege fuer das KI-Protokoll. Erst dann meldet das Skript
"bereit". Braucht Python mit den Paketen aus backend/requirements.txt und fuer
die Poster einen Chromium-Browser (Edge oder Chrome, siehe cdp.py).
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import random
import socket
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HIER = Path(__file__).resolve().parent
REPO = HIER.parent.parent
sys.path.insert(0, str(HIER))

JF_HOST = "jellyfin.demo.invalid"
KI_HOST = "ollama.demo.invalid"
SEERR_HOST = "seerr.demo.invalid"
# Anfragen, die das nachgebaute Seerr meldet (seerr_einrichten fuellt sie).
SEERR_ANFRAGEN: list[dict] = []


# --- Netzsperre -------------------------------------------------------------------
def _lokal(host) -> bool:
    if host in (None, "", "localhost"):
        return True
    try:
        return ipaddress.ip_address(str(host).split("%")[0]).is_loopback
    except ValueError:
        return False


def netz_sperren() -> None:
    """Nur Loopback: Namensaufloesung und Verbindungen nach draussen schlagen fehl."""
    echt_gai, echt_connect, echt_connect_ex = socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex

    def getaddrinfo(host, *a, **k):
        if not _lokal(host):
            raise socket.gaierror(f"Demo: kein Netz ({host})")
        return echt_gai(host, *a, **k)

    def pruefen(adresse):
        if isinstance(adresse, tuple) and not _lokal(adresse[0]):
            raise OSError(f"Demo: kein Netz ({adresse[0]})")

    def connect(self, adresse):
        pruefen(adresse)
        return echt_connect(self, adresse)

    def connect_ex(self, adresse):
        pruefen(adresse)
        return echt_connect_ex(self, adresse)

    socket.getaddrinfo = getaddrinfo
    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex


def http_umleiten(jf, ki) -> None:
    """httpx-Aufrufe an die Fantasie-Adressen im Prozess beantworten."""
    import httpx
    import ki_nachbau

    echt = httpx.HTTPTransport.handle_request

    def ollama(request: httpx.Request) -> httpx.Response:
        pfad = request.url.path
        body = json.loads(request.content or b"{}") if request.method == "POST" else {}
        if pfad == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "demo-llm:latest"}, {"name": "bge-m3:latest"}]})
        if pfad == "/api/embeddings":
            return httpx.Response(200, json={"embedding": ki_nachbau.einbettung(body.get("prompt", ""))})
        if pfad == "/api/embed":
            texte = body.get("input") or []
            texte = [texte] if isinstance(texte, str) else texte
            return httpx.Response(200, json={"embeddings": [ki_nachbau.einbettung(t) for t in texte]})
        if pfad == "/api/generate":
            return httpx.Response(200, json={"response": "", "done": True})
        if pfad == "/api/chat":
            messages = body.get("messages") or []
            if body.get("stream"):
                def stuecke():
                    for s in ki_nachbau.chat_stueckweise(messages):
                        time.sleep(0.03)
                        yield (json.dumps({"model": "demo-llm", "message": {"role": "assistant", "content": s},
                                           "done": False}, ensure_ascii=False) + "\n").encode()
                    yield b'{"model":"demo-llm","message":{"role":"assistant","content":""},"done":true}\n'
                return httpx.Response(200, headers={"Content-Type": "application/x-ndjson"}, content=stuecke())
            return httpx.Response(200, json={"model": "demo-llm", "done": True,
                                             "message": {"role": "assistant",
                                                         "content": ki_nachbau.antwort(messages)}})
        return httpx.Response(404, json={"error": "unbekannt"})

    def seerr(request: httpx.Request) -> httpx.Response:
        if request.headers.get("X-Api-Key") != "demo-seerr-schluessel":
            return httpx.Response(401, json={"message": "Unauthorized"})
        if request.url.path == "/api/v1/request":
            take = int(request.url.params.get("take", 20))
            skip = int(request.url.params.get("skip", 0))
            return httpx.Response(200, json={"pageInfo": {"results": len(SEERR_ANFRAGEN)},
                                             "results": SEERR_ANFRAGEN[skip:skip + take]})
        return httpx.Response(404, json={"message": "unbekannt"})

    def handle_request(self, request):
        host = request.url.host
        if host == JF_HOST:
            return jf.antwort(request)
        if host == KI_HOST:
            return ollama(request)
        if host == SEERR_HOST:
            return seerr(request)
        return echt(self, request)

    httpx.HTTPTransport.handle_request = handle_request


# --- Aufbau -------------------------------------------------------------------------
def einrichten(sprache: str, jetzt: datetime) -> None:
    import katalog
    from jellyfin_nachbau import film_id
    from sqlmodel import select

    import cron
    import settings
    from database import Kennenlernen, LlmAufruf, PersonEinstellung, User, Watchlist, get_session

    mira = katalog.KONTEN[0]["jf"]
    settings.speichern("jellyfin", {"url": f"http://{JF_HOST}", "public_url": f"http://{JF_HOST}",
                                    "api_key": "demo-schluessel", "user_id": mira})
    settings.speichern("general", {"language": sprache, "chat_preload": "always"})
    settings.speichern("schedule", {"enabled": False})
    settings.speichern("llm", {"provider": "ollama", "url": f"http://{KI_HOST}", "model": "demo-llm",
                               "context_tokens": 32768})

    with get_session() as s:
        ids = {}
        for k in katalog.KONTEN:
            u = User(jellyfin_user_id=k["jf"], jellyfin_username=k["name"].lower(), display_name=k["name"],
                     is_admin=k["admin"], language=sprache, gemeinsam=k["gemeinsam"], gemeinsam_gefragt=True,
                     last_login_at=datetime.utcnow() - timedelta(hours=random.Random(k["name"]).randint(2, 60)))
            s.add(u)
            s.flush()
            ids[k["name"]] = u.id
        s.add(PersonEinstellung(user_id=ids["Mira"], gesehen_markieren="fragen", lieblinge_zeigen=True))
        s.add(PersonEinstellung(user_id=ids["Jonas"], gesehen_markieren="immer", lieblinge_zeigen=True))
        s.add(PersonEinstellung(user_id=ids["Lea"], gesehen_markieren="fragen"))
        s.add(Kennenlernen(user_id=ids["Mira"], ergebnis_json=json.dumps({
            "genres": ["Science Fiction", "Mystery"], "titel": [{"id": film_id(4), "media_type": "movie"}],
            "nogos": ["Horror"], "kinder": False, "kinder_alter": None}),
            erstellt_am=datetime.utcnow() - timedelta(days=8)))
        for nr in (42, 3):
            s.add(Watchlist(user_id=ids["Mira"], item_id=film_id(nr), media_type="movie"))
        s.commit()

    # Einbettung zuletzt: der Beobachter startet sonst einen Lauf, bevor es Titel gibt.
    settings.speichern("embedding", {"provider": "ollama", "url": f"http://{KI_HOST}", "model": "bge-m3"})
    cron.run_nightly()
    seerr_einrichten()

    # KI-Protokoll: die Aufrufe an den Nachbau dauern Millisekunden. Statt ihrer
    # ein Monat mit Zeiten, wie ein lokales Modell sie hat.
    rnd = random.Random(7)
    with get_session() as s:
        for z in s.exec(select(LlmAufruf)).all():
            s.delete(z)
        for tag in range(30):
            t0 = datetime.utcnow() - timedelta(days=tag)
            for aufgabe, n, dauer, wort in (("kurator", 1, 95_000, None), ("begruendung", 1, 9_000, None),
                                            ("chat_vorschlaege", 4, 38_000, 7_000), ("chat", rnd.randint(0, 5), 22_000, 3_500),
                                            ("gemeinsam", rnd.randint(0, 2), 14_000, None),
                                            ("chat_gruppe", rnd.randint(0, 1), 30_000, 5_000)):
                for i in range(n):
                    zeit = t0.replace(hour=7 if aufgabe in ("kurator", "begruendung", "chat_vorschlaege")
                                      else rnd.randint(17, 22), minute=rnd.randint(0, 59))
                    ok = rnd.random() > 0.04
                    s.add(LlmAufruf(zeit=zeit, aufgabe=aufgabe, rolle="haupt", anbieter="Ollama", modell="demo-llm",
                                    ok=ok, fehlerart="" if ok else "zeitueberschreitung",
                                    dauer_ms=int(dauer * rnd.uniform(0.6, 1.5)) if ok else 900_000,
                                    erstes_wort_ms=int(wort * rnd.uniform(0.6, 1.4)) if wort and ok else None,
                                    tokens_ein=rnd.randint(1500, 9000), tokens_aus=rnd.randint(80, 600)))
        s.commit()


def seerr_einrichten() -> None:
    """Nachgebautes Seerr: Mira hat zwei ungesehene Filme und eine Serie
    angefragt, Jonas einen Film, dazu eine offene Anfrage fuer einen Film,
    der (noch) nicht in der Sammlung liegt. Die Demo-Bibliothek hat keine
    TMDB-IDs - hier bekommen die angefragten Titel ausgedachte."""
    import katalog
    import seerr
    import settings
    from database import Movie, Series, WatchState, get_session
    from sqlmodel import select

    mira, jonas = katalog.KONTEN[0]["jf"], katalog.KONTEN[1]["jf"]
    with get_session() as s:
        from database import User
        mid = s.exec(select(User.id).where(User.jellyfin_user_id == mira)).one()
        gesehen = {w.movie_id for w in s.exec(select(WatchState).where(
            WatchState.user_id == mid, WatchState.played == True)).all()}  # noqa: E712
        filme = [m for m in s.exec(select(Movie).order_by(Movie.id)).all() if m.id not in gesehen]
        serien = s.exec(select(Series).order_by(Series.id)).all()
        wahl = filme[5:8]
        for nr, m in enumerate(wahl):
            m.tmdb_id = str(910_001 + nr)
            s.add(m)
        serie = serien[1] if len(serien) > 1 else None
        if serie is not None:
            serie.tmdb_id = "920001"
            s.add(serie)
        s.commit()

    jetzt = datetime.now(timezone.utc)

    def anfrage(rid, tmdb, tage, jf_id, typ="movie", staffeln=(), status=2):
        return {"id": rid, "status": status, "type": typ,
                "createdAt": (jetzt - timedelta(days=tage, hours=3)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                "media": {"tmdbId": int(tmdb), "mediaType": typ, "status": 5},
                "seasons": [{"seasonNumber": n} for n in staffeln],
                "requestedBy": {"id": 1 if jf_id == mira else 2, "jellyfinUserId": jf_id}}

    SEERR_ANFRAGEN.clear()
    SEERR_ANFRAGEN.extend([
        anfrage(5, "930001", 0, mira, status=1),
        anfrage(4, "910003", 1, jonas),
        anfrage(3, "910001", 2, mira),
        anfrage(2, "920001", 4, mira, "tv", (1,)),
        anfrage(1, "910002", 12, mira),
    ])
    settings.speichern("seerr", {"url": f"http://{SEERR_HOST}", "api_key": "demo-seerr-schluessel"})
    seerr.abgleichen()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sprache", choices=("de", "en"), default="de")
    ap.add_argument("--port", type=int, default=8199)
    ap.add_argument("--daten", help="Datenordner (Vorgabe: neuer Temp-Ordner)")
    args = ap.parse_args()

    import poster
    bilder = poster.rendern(args.sprache)            # vor der Netzsperre: startet den Browser

    daten = Path(args.daten or tempfile.mkdtemp(prefix=f"cinematekai-demo-{args.sprache}-"))
    os.environ.update({
        "CINEMATEKAI_DATA": str(daten / "data"),
        "CINEMATEKAI_CONFIG": str(daten / "gibt-es-nicht.yaml"),
        "CINEMATEKAI_STATIC": str(REPO / "frontend" / "build"),
        "ANONYMIZED_TELEMETRY": "False",
    })
    sys.path.insert(0, str(REPO / "backend"))
    os.chdir(REPO / "backend")

    from jellyfin_nachbau import JellyfinNachbau
    jetzt = datetime.now(timezone.utc)
    jf = JellyfinNachbau(args.sprache, bilder, jetzt)
    netz_sperren()
    http_umleiten(jf, None)

    import uvicorn
    server = uvicorn.Server(uvicorn.Config("server:app", host="127.0.0.1", port=args.port,
                                           log_level="warning", lifespan="on"))

    def aufbau():
        while not server.started:
            time.sleep(0.1)
        t0 = time.time()
        try:
            einrichten(args.sprache, jetzt)
        except Exception:
            import traceback
            traceback.print_exc()
            print("DEMO: Aufbau fehlgeschlagen", flush=True)
            return
        print(f"DEMO bereit nach {time.time() - t0:.0f} s: http://127.0.0.1:{args.port}  "
              f"(Mira/Jonas/Lea/Pip, Passwort beliebig; Daten: {daten})", flush=True)

    threading.Thread(target=aufbau, daemon=True).start()
    server.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
