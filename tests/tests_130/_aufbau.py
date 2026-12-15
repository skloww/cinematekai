"""Gemeinsamer Aufbau fuer tests_130 (ausser test_datenschutz, der hat seinen
eigenen): eigener Datenordner, kleiner Katalog, nachgestelltes Jellyfin mit
Sehstand je Konto, Stichwort-Vektoren statt Einbettungsmodell, kein
Sprachmodell. Beim Import werden die Umgebungsvariablen gesetzt - deshalb
VOR jedem Backend-Modul importieren.

    from _aufbau import *          # Konstanten, pruefe, fehler
    jf = starten()                 # init_db, Migrationen, Sync, Einbettung
"""
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[2] / "backend")
ordner = Path(tempfile.mkdtemp(prefix="cinematekai-t130-"))
os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")
os.environ["CINEMATEKAI_CONFIG"] = str(ordner / "gibt-es-nicht.yaml")
sys.path.insert(0, str(BACKEND))

fehler: list[str] = []


def pruefe(ok, text):
    print(("  ok    " if ok else "  FEHLER ") + text)
    if not ok:
        fehler.append(text)


def ende():
    print()
    if fehler:
        print(f"{len(fehler)} FEHLER")
        sys.exit(1)
    print("alles ok")


JF_HOST = "jf-intern.example"
JF_URL = f"http://{JF_HOST}:8096"
BIB = "0b" * 16
JA, JB, JC, JD = "a0" * 16, "b0" * 16, "c0" * 16, "d0" * 16
X = "1d" * 16                       # fuer B gesperrt
M1, M2, M3, M4, M5, M6, M7, M8, M9, M10 = (f"{n:02d}" * 16 for n in (11, 12, 13, 14, 15, 16, 18, 19, 20, 21))
S1, S2 = "51" * 16, "52" * 16
E1, E2 = "e1" * 16, "e2" * 16


def film(fid, name, jahr, genres, inhalt, hinzu, freigabe="FSK-12", minuten=100):
    return {"Id": fid, "Name": name, "ProductionYear": jahr, "RunTimeTicks": minuten * 600_000_000,
            "Genres": genres, "Overview": inhalt, "OfficialRating": freigabe, "CommunityRating": 7.0,
            "DateCreated": hinzu, "People": [], "Type": "Movie"}


ALT = "2025-01-15T00:00:00Z"        # laenger als 6 Monate in der Bibliothek
NEU = (datetime.utcnow() - timedelta(days=20)).strftime("%Y-%m-%dT%H:%M:%SZ")

FILME = {f["Id"]: f for f in (
    film(X, "Drachenfeuer", 2001, ["Fantasy"], "Ein Drache bedroht das Dorf.", ALT, "FSK-16"),
    film(M1, "Drachenzaehmen", 2010, ["Animation"], "Ein Junge zaehmt einen Drachen.", ALT),
    film(M2, "Sternenstaub", 1990, ["Science Fiction"], "Reise durch den Weltraum.", ALT),
    film(M3, "Herzklopfen", 1985, ["Liebesfilm"], "Eine Liebe in Paris.", ALT),
    film(M4, "Tatort Hafen", 2015, ["Krimi"], "Ein Krimi am Hafen.", ALT, "FSK-18", 130),
    film(M5, "Tierpark", 1975, ["Familie"], "Lustige Tiere im Zoo.", ALT),
    film(M6, "Weltraumfahrer", 2020, ["Science Fiction"], "Astronauten im Weltraum.", ALT),
    film(M7, "Drachenreiter", 2005, ["Animation"], "Kinder reiten auf einem Drachen.", ALT),
    film(M8, "Sternenkrieger", 2012, ["Science Fiction"], "Krieg im Weltraum.", NEU),
    film(M9, "Mondbasis", 1999, ["Science Fiction"], "Eine Basis im Weltraum.", ALT),
    film(M10, "Liebe im All", 2018, ["Liebesfilm", "Science Fiction"], "Eine Liebe im Weltraum.", ALT),
)}
SERIEN = {
    S1: {"Id": S1, "Name": "Weltraum-Station", "ProductionYear": 2018, "Genres": ["Science Fiction"],
         "Overview": "Abenteuer im Weltraum.", "Status": "Continuing", "Type": "Series", "DateCreated": ALT},
    S2: {"Id": S2, "Name": "Herzensdinge", "ProductionYear": 2015, "Genres": ["Liebesfilm"],
         "Overview": "Liebe in der Grossstadt.", "Status": "Ended", "Type": "Series", "DateCreated": ALT},
}
FOLGEN = {
    S1: [{"Id": E1, "Name": "Ankunft", "ParentIndexNumber": 1, "IndexNumber": 1,
          "Overview": "Die Crew erreicht den Weltraum-Hafen.", "RunTimeTicks": 45 * 600_000_000, "UserData": {}}],
    S2: [{"Id": E2, "Name": "Das erste Date", "ParentIndexNumber": 1, "IndexNumber": 1,
          "Overview": "Zwei verlieben sich.", "RunTimeTicks": 40 * 600_000_000, "UserData": {}}],
}
GESPERRT = {JB: {X}}


def jf_zeit(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%S") + ".0000000Z"


class Jellyfin:
    def __init__(self):
        self.anfragen = []
        self.stand: dict[tuple, dict] = {}

    def ud(self, jf_user, item) -> dict:
        return self.stand.setdefault((jf_user, item), {"Played": False, "PlayCount": 0,
                                                       "PlaybackPositionTicks": 0, "IsFavorite": False})

    def schreibende(self):
        return [r for r in self.anfragen if r.method in ("POST", "DELETE")]

    def __call__(self, request):
        import httpx
        self.anfragen.append(request)
        if request.url.host != JF_HOST:
            return httpx.Response(404, request=request)
        pfad, p = request.url.path, request.url.params
        # Jellyfin nimmt beides; /Shows/.../Episodes ruft das Backend mit "UserId".
        uid = p.get("userId") or p.get("UserId")
        if request.method == "GET" and pfad == "/Items":
            gesperrt = GESPERRT.get(uid, set())
            if p.get("IncludeItemTypes") == "Movie":
                items = [dict(f) for i, f in FILME.items() if i not in gesperrt]
            elif p.get("IncludeItemTypes") == "Series":
                items = [dict(x) for i, x in SERIEN.items() if i not in gesperrt]
            else:
                items = []
            if p.get("Ids"):
                items = [it for it in items if it["Id"] in p.get("Ids").split(",")]
            for it in items:
                it["UserData"] = dict(self.ud(uid, it["Id"])) if uid else {}
            return httpx.Response(200, request=request, json={"Items": items})
        if request.method == "GET" and pfad == "/Shows/NextUp":
            return httpx.Response(200, request=request, json={"Items": []})
        if request.method == "GET" and pfad.startswith("/Shows/") and pfad.endswith("/Episodes"):
            sid = pfad.split("/")[2]
            folgen = [dict(f, UserData=dict(self.ud(uid, f["Id"]))) for f in FOLGEN.get(sid, [])]
            return httpx.Response(200, request=request, json={"Items": folgen})
        return httpx.Response(404, request=request)


def jellyfin_nachstellen() -> Jellyfin:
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


WOERTER = ("drache", "weltraum", "liebe", "krimi", "tier", "stern")


def vektor(text, abschnitt=None):
    t = (text or "").lower()
    h = hashlib.sha256((text or "").encode()).digest()
    return [1.0 if w in t else 0.0 for w in WOERTER] + [b / 255.0 * 0.05 + 0.01 for b in h[:8]]


def nutzer(jf_id, name, admin=False, mit=True):
    from database import User, get_session
    with get_session() as s:
        u = User(jellyfin_user_id=jf_id, jellyfin_username=name.lower(), display_name=name,
                 is_admin=admin, gemeinsam=mit, gemeinsam_gefragt=True)
        s.add(u)
        s.commit()
        s.refresh(u)
        return u.id


def client(uid, sprache="de"):
    import auth
    import main
    from starlette.testclient import TestClient
    c = TestClient(main.app)
    c.cookies.set(auth.COOKIE_NAME, auth.sitzung_anlegen(uid))
    c.headers["X-Sprache"] = sprache
    return c


def starten(stand: dict | None = None, konten=(("A", JA, True), ("B", JB, False), ("C", JC, False))):
    """Datenbank, Konten, Sync und Einbettung. ``stand``: {(jf_user, item):
    UserData-Felder}. Gibt (jf, {Name: Konto-ID}) zurueck."""
    import database
    from database import init_db, get_session, Movie, Series, Episode
    from sqlmodel import select
    init_db()
    import migrations
    migrations.run_migrations()
    import settings
    settings.speichern("jellyfin", {"url": JF_URL, "api_key": "jfkey0123456789abcdef0123456789ab", "user_id": BIB})
    settings.speichern("embedding", {"provider": "ollama", "url": "http://ollama.invalid:11434", "model": "bge-m3"})
    jf = jellyfin_nachstellen()
    import anbieter
    import llm_client
    anbieter.einbetten = vektor
    anbieter.einbettung_verfuegbar = lambda: True
    llm_client.grosser_kontext = lambda: True
    llm_client.is_available = lambda: False
    import main  # noqa: F401
    import recommendations as R
    R._curate_in_background = lambda *a, **k: None
    for (u, m), felder in (stand or {}).items():
        jf.ud(u, m).update(felder)
    ids = {name: nutzer(jf_id, name, admin=admin) for name, jf_id, admin in konten}
    import sync
    import embeddings
    from user_profile import build_profile, profile_to_query_text
    sync.sync_library()
    sync.sync_series_library()
    sync.sync_all_episodes()
    for uid in ids.values():
        sync.sync_watch_state(uid)
        sync.sync_series_progress(uid)
    with get_session() as s:
        namen = {x.id: x.name for x in s.exec(select(Series)).all()}
        ok = (all(embeddings.embed_movie(m) for m in s.exec(select(Movie)).all())
              and all(embeddings.embed_series(x) for x in s.exec(select(Series)).all())
              and all(embeddings.embed_episode(e, namen[e.series_id]) for e in s.exec(select(Episode)).all()))
    pruefe(ok, "Bibliothek eingebettet")
    for uid in ids.values():
        embeddings.embed_user_profile(uid, profile_to_query_text(build_profile(uid)))
    return jf, ids
