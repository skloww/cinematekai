"""Test Datenschutz-Paket, Teil 1: Mein Konto, "Zeig mal deinen
Lieblingsfilm" und "Als gemeinsam gesehen markieren".

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_datenschutz.py

Eigener Datenordner, Jellyfin ueber httpx.MockTransport nachgestellt (mit
Sehstand je Konto und den Schreibrouten /UserPlayedItems und
/UserItems/{id}/UserData), Einbettung durch Stichwort-Vektoren ersetzt, kein
Sprachmodell. Geprueft:

  * neue Tabellen: angelegt, in konten/migrations eingetragen, Konto entfernen
    und naechtliches Aufraeumen erfassen beide Personen-Spalten
  * /konto: Vorgaben, Aendern nur fuer sich, ungueltige Werte, ohne Anmeldung
  * Lieblingsreihe: aus per Vorgabe, nur mit eigenem Schalter, nur fuer alle
    sichtbar, nichts, was die anderen kennen oder jemand ausgeblendet hat,
    hoechstens 3, eigene mit, Stimmung (Altersgrenze), nie in vorschlaege()
  * Gemeinsam gesehen: fragen / immer / nie, schon Gesehenes uebersprungen,
    Datum des Markierens, neutrale Antwort, Rueckgaengig (Fenster, vorheriger
    Stand samt Position, nicht bei inzwischen geaendertem Stand), Antworten
    ja / nein / ok / zurueck, fremde IDs, Frist, Aussteigen, Fehler aus
    Jellyfin (eigene 502, fremde still), nur Filme, verborgene Titel
"""
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[2] / "backend")
ordner = Path(tempfile.mkdtemp(prefix="cinematekai-datenschutz-"))
os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")
os.environ["CINEMATEKAI_CONFIG"] = str(ordner / "gibt-es-nicht.yaml")
sys.path.insert(0, str(BACKEND))

fehler: list[str] = []


def pruefe(ok, text):
    print(("  ok    " if ok else "  FEHLER ") + text)
    if not ok:
        fehler.append(text)


# ---------------------------------------------------------------------------
# Katalog und nachgestelltes Jellyfin (mit Sehstand je Konto)
# ---------------------------------------------------------------------------
JF_HOST = "jf-intern.example"
JF_URL = f"http://{JF_HOST}:8096"
BIB = "0b" * 16
JA, JB, JC, JD = "a0" * 16, "b0" * 16, "c0" * 16, "d0" * 16
X = "1d" * 16                       # fuer B gesperrt
M1, M2, M3, M4, M5, M6, M7, M8, M9, M10 = (f"{n:02d}" * 16 for n in (11, 12, 13, 14, 15, 16, 18, 19, 20, 21))
S1 = "51" * 16
E1 = "e1" * 16


def film(fid, name, jahr, genres, inhalt, tag, freigabe="FSK-12"):
    return {"Id": fid, "Name": name, "ProductionYear": jahr, "RunTimeTicks": 100 * 600_000_000,
            "Genres": genres, "Overview": inhalt, "OfficialRating": freigabe, "CommunityRating": 7.0,
            "DateCreated": f"2026-01-{tag:02d}T00:00:00Z", "People": [], "Type": "Movie"}


FILME = {f["Id"]: f for f in (
    film(X, "Drachenfeuer", 2001, ["Fantasy"], "Ein Drache bedroht das Dorf.", 9, "FSK-16"),
    film(M1, "Drachenzaehmen", 2010, ["Animation"], "Ein Junge zaehmt einen Drachen.", 1),
    film(M2, "Sternenstaub", 1990, ["Science Fiction"], "Reise durch den Weltraum.", 2),
    film(M3, "Herzklopfen", 1985, ["Liebesfilm"], "Eine Liebe in Paris.", 3),
    film(M4, "Tatort Hafen", 2015, ["Krimi"], "Ein Krimi am Hafen.", 4, "FSK-18"),
    film(M5, "Tierpark", 1975, ["Familie"], "Lustige Tiere im Zoo.", 5),
    film(M6, "Weltraumfahrer", 2020, ["Science Fiction"], "Astronauten im Weltraum.", 6),
    film(M7, "Drachenreiter", 2005, ["Animation"], "Kinder reiten auf einem Drachen.", 7),
    film(M8, "Sternenkrieger", 2012, ["Science Fiction"], "Krieg im Weltraum.", 8),
    film(M9, "Mondbasis", 1999, ["Science Fiction"], "Eine Basis im Weltraum.", 10),
    film(M10, "Krimi im All", 2018, ["Krimi", "Science Fiction"], "Ein Krimi im Weltraum.", 11),
)}
SERIEN = {
    S1: {"Id": S1, "Name": "Weltraum-Station", "ProductionYear": 2018, "Genres": ["Science Fiction"],
         "Overview": "Abenteuer im Weltraum.", "Status": "Continuing", "Type": "Series"},
}
FOLGEN = {S1: [{"Id": E1, "Name": "Ankunft", "ParentIndexNumber": 1, "IndexNumber": 1,
                "Overview": "Die Crew erreicht den Weltraum-Hafen.", "RunTimeTicks": 45 * 600_000_000,
                "UserData": {}}]}
GESPERRT = {JB: {X}}


def jf_zeit(t: datetime) -> str:
    """So schreibt Jellyfin Zeiten: sieben Nachkommastellen und Z."""
    return t.strftime("%Y-%m-%dT%H:%M:%S") + ".0000000Z"


class Jellyfin:
    def __init__(self):
        self.anfragen = []
        self.stand: dict[tuple, dict] = {}       # (jf_user, item) -> UserData
        self.kaputt: set = set()                 # jf_user, fuer die Schreiben scheitert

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
        uid = p.get("userId")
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
            return httpx.Response(200, request=request, json={"Items": FOLGEN.get(pfad.split("/")[2], [])})
        if pfad.startswith("/UserPlayedItems/"):
            if uid in self.kaputt:
                return httpx.Response(500, request=request, text="kaputt intern http://geheim:8096")
            item = pfad.split("/")[2]
            d = self.ud(uid, item)
            if request.method == "POST":
                d["Played"] = True
                d["PlayCount"] += 1
                d["PlaybackPositionTicks"] = 0
                d["LastPlayedDate"] = jf_zeit(datetime.fromisoformat(p.get("datePlayed").replace("Z", "")))
                return httpx.Response(200, request=request, json=dict(d, Key=item))
            if request.method == "DELETE":
                d.update(Played=False, PlayCount=0, PlaybackPositionTicks=0)
                d.pop("LastPlayedDate", None)
                return httpx.Response(200, request=request, json=dict(d))
        if request.method == "POST" and pfad.startswith("/UserItems/") and pfad.endswith("/UserData"):
            item = pfad.split("/")[2]
            d = self.ud(uid, item)
            for k, v in json.loads(request.content or b"{}").items():
                if v is not None:
                    d[k] = v
            return httpx.Response(200, request=request, json=dict(d))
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


# ---------------------------------------------------------------------------
# Aufbau
# ---------------------------------------------------------------------------
import database  # noqa: E402
from database import (init_db, get_session, User, Movie, Series, Episode, WatchState,  # noqa: E402
                      NotInterested, PersonEinstellung, Kennenlernen, GemeinsamGesehen)
from sqlalchemy import text  # noqa: E402
from sqlmodel import select  # noqa: E402

init_db()
import migrations  # noqa: E402
migrations.run_migrations()

print("[Tabellen]")
with database._engine.connect() as conn:
    namen = {r[0] for r in conn.execute(text("select name from sqlite_master where type = 'table'"))}
    ddl = conn.execute(text("select sql from sqlite_master where name = 'gemeinsamgesehen'")).scalar() or ""
pruefe({"personeinstellung", "kennenlernen", "gemeinsamgesehen", "loeschbehalten"} <= namen,
       "neue Tabellen von init_db angelegt")
pruefe("AUTOINCREMENT" in ddl.upper(), "gemeinsamgesehen mit AUTOINCREMENT (IDs gehen nach aussen)")
import konten  # noqa: E402
pruefe(PersonEinstellung in konten.PERSONEN_TABELLEN and Kennenlernen in konten.PERSONEN_TABELLEN,
       "konten.PERSONEN_TABELLEN kennt Einstellung und Kennenlernen")
pruefe({"personeinstellung", "kennenlernen"} <= set(migrations._PERSONEN_TABELLEN)
       and migrations._ZWEI_PERSONEN[0][0] == "gemeinsamgesehen",
       "migrations kennt die neuen Tabellen (auch die mit zwei Personen-Spalten)")
# Jede Tabelle mit user_id steht in der Liste (sonst bliebe beim Entfernen etwas liegen)
mit_user_id = {t.name for t in database.SQLModel.metadata.sorted_tables
               if "user_id" in t.c and t.name != "user"}
pruefe(mit_user_id == {t.__tablename__ for t in konten.PERSONEN_TABELLEN},
       f"alle Tabellen mit user_id in PERSONEN_TABELLEN ({sorted(mit_user_id ^ {t.__tablename__ for t in konten.PERSONEN_TABELLEN})})")

import settings  # noqa: E402
settings.speichern("jellyfin", {"url": JF_URL, "api_key": "jfkey0123456789abcdef0123456789ab", "user_id": BIB})
settings.speichern("embedding", {"provider": "ollama", "url": "http://ollama.invalid:11434", "model": "bge-m3"})

jf = jellyfin_nachstellen()
from starlette.testclient import TestClient  # noqa: E402
import anbieter  # noqa: E402
import llm_client  # noqa: E402
anbieter.einbetten = vektor
anbieter.einbettung_verfuegbar = lambda: True
llm_client.grosser_kontext = lambda: True
llm_client.is_available = lambda: False

import main  # noqa: E402
import auth  # noqa: E402
import embeddings  # noqa: E402
import gemeinsam  # noqa: E402
import gemeinsam_gesehen as GG  # noqa: E402
import persoenlich  # noqa: E402
import recommendations as R  # noqa: E402
import sync  # noqa: E402
from user_profile import build_profile, profile_to_query_text  # noqa: E402

R._curate_in_background = lambda *a, **k: None


def nutzer(jf_id, name, admin=False, mit=False):
    with get_session() as s:
        u = User(jellyfin_user_id=jf_id, jellyfin_username=name.lower(), display_name=name,
                 is_admin=admin, gemeinsam=mit, gemeinsam_gefragt=True)
        s.add(u)
        s.commit()
        s.refresh(u)
        return u.id


def client(uid, sprache="de"):
    c = TestClient(main.app)
    c.cookies.set(auth.COOKIE_NAME, auth.sitzung_anlegen(uid))
    c.headers["X-Sprache"] = sprache
    return c


A = nutzer(JA, "Anna", admin=True, mit=True)
B = nutzer(JB, "Ben", mit=True)
C = nutzer(JC, "Carl", mit=True)
D = nutzer(JD, "Dora")
JF_VON = {A: JA, B: JB, C: JC, D: JD}

jetzt = datetime.utcnow()
# Sehstand in Jellyfin (der Sync uebernimmt ihn)
for (u, m, felder) in (
        (JA, M2, {"Played": True, "PlayCount": 1, "LastPlayedDate": jf_zeit(jetzt - timedelta(days=3))}),
        (JA, M6, {"Played": True, "PlayCount": 1, "Rating": 9.0}),
        (JB, M2, {"Played": True, "PlayCount": 1}),
        (JB, M6, {"Played": True, "PlayCount": 2}),
        # Bens Favoriten: M5, M8, M9, M10, M4, M1 (M1 kennt Anna, M9 blendet Carl aus,
        # M4 ist FSK-18). X ist fuer Ben gesperrt - als Favorit unmoeglich, aber
        # Annas Favorit; fuer die Gruppe mit Ben nicht sichtbar.
        (JB, M5, {"Played": True, "PlayCount": 1, "IsFavorite": True,
                  "LastPlayedDate": jf_zeit(jetzt - timedelta(days=1))}),
        (JB, M8, {"Played": True, "PlayCount": 1, "IsFavorite": True,
                  "LastPlayedDate": jf_zeit(jetzt - timedelta(days=2))}),
        (JB, M9, {"Played": True, "PlayCount": 1, "IsFavorite": True}),
        (JB, M10, {"Played": True, "PlayCount": 1, "IsFavorite": True,
                   "LastPlayedDate": jf_zeit(jetzt - timedelta(days=4))}),
        (JB, M4, {"Played": True, "PlayCount": 1, "IsFavorite": True,
                  "LastPlayedDate": jf_zeit(jetzt - timedelta(days=5))}),
        (JB, M1, {"Played": True, "PlayCount": 1, "IsFavorite": True}),
        (JA, M1, {"Played": True, "PlayCount": 1}),
        (JA, X, {"Played": True, "PlayCount": 1, "IsFavorite": True}),
        (JA, M3, {"Played": True, "PlayCount": 1, "IsFavorite": True}),
        (JC, M2, {"Played": True, "PlayCount": 1}),
        # Carl hat M7 angefangen (Position) und frueher schon einmal gesehen (Zaehler)
        (JC, M7, {"Played": False, "PlayCount": 1, "PlaybackPositionTicks": 12345,
                  "LastPlayedDate": jf_zeit(jetzt - timedelta(days=40))}),
):
    jf.ud(u, m).update(felder)

sync.sync_library()
sync.sync_series_library()
sync.sync_all_episodes()
for uid in (A, B, C, D):
    sync.sync_watch_state(uid)
    sync.sync_series_progress(uid)
with get_session() as s:
    s.add(NotInterested(user_id=C, item_id=M9, until=jetzt + timedelta(days=30)))
    s.commit()
    seriennamen = {x.id: x.name for x in s.exec(select(Series)).all()}
    ok = (all(embeddings.embed_movie(m) for m in s.exec(select(Movie)).all())
          and all(embeddings.embed_series(x) for x in s.exec(select(Series)).all())
          and all(embeddings.embed_episode(e, seriennamen[e.series_id]) for e in s.exec(select(Episode)).all()))
pruefe(ok, "Bibliothek eingebettet")
for uid in (A, B, C):
    embeddings.embed_user_profile(uid, profile_to_query_text(build_profile(uid)))

ca, cb, cc, cd = client(A), client(B), client(C), client(D)
ohne = TestClient(main.app)

# ---------------------------------------------------------------------------
print("[Mein Konto]")
k = cb.get("/konto").json()
# Seit P15: jellyfin_listen und die Uebersicht "listen".
pruefe(k == {"einstellungen": {"gesehen_markieren": "fragen", "lieblinge_zeigen": False,
                               "jellyfin_listen": False}, "gemeinsam": True, "listen": []},
       f"Vorgaben: fragen, Lieblinge aus ({k})")
r = cb.put("/konto/einstellungen", json={"gesehen_markieren": "manchmal"})
pruefe(r.status_code == 422, f"unbekannter Wert abgelehnt ({r.status_code})")
r = cb.put("/konto/einstellungen", json={"lieblinge_zeigen": True})
pruefe(r.status_code == 200 and r.json()["einstellungen"] == {"gesehen_markieren": "fragen", "lieblinge_zeigen": True,
                                                            "jellyfin_listen": False},
       "Lieblinge an, der Rest bleibt")
r = cb.put("/konto/einstellungen", json={"lieblinge_zeigen": True, "user_id": A})
pruefe(persoenlich.einstellungen(A)["lieblinge_zeigen"] is False,
       "eine mitgeschickte user_id aendert nichts bei anderen")
pruefe(ohne.get("/konto").status_code == 401 and ohne.put("/konto/einstellungen", json={}).status_code == 401,
       "ohne Anmeldung: 401")
for pfad, art in (("/together/gesehen", "post"), ("/together/gesehen/zurueck", "post"),
                  ("/together/gesehen", "get"), ("/together/gesehen/antwort", "post")):
    rr = getattr(ohne, art)(pfad, json={}) if art == "post" else ohne.get(pfad)
    pruefe(rr.status_code == 401, f"{art.upper()} {pfad} ohne Anmeldung: 401")
me = cb.get("/auth/me").json()
pruefe(me.get("gesehen_offen") == 0, "/auth/me: nichts wartet")

# ---------------------------------------------------------------------------
print("[Zeig mal deinen Lieblingsfilm]")
persoenlich.setzen(B, lieblinge_zeigen=False)
r = ca.get("/together/recommendations", params={"mit": [B, C]}).json()
pruefe(r.get("lieblinge") == [], "Vorgabe aus: keine Lieblingsreihe")
persoenlich.setzen(B, lieblinge_zeigen=True)
r = ca.get("/together/recommendations", params={"mit": [B, C]}).json()
lieb = r["lieblinge"]
ids_ = [x["movie_id"] for x in lieb]
pruefe(set(ids_) <= {M4, M5, M8, M10} and len(ids_) == 3,
       f"Bens Favoriten: hoechstens 3, ohne M1 (kennt Anna), M9 (Carl blendet aus) ({[x['name'] for x in lieb]})")
werte = [x["gemeinsam"] for x in lieb]
pruefe(werte == sorted(werte, reverse=True), f"die am besten zur Gruppe passenden zuerst ({werte})")
pruefe(all(x["von"] == {"id": B, "name": "Ben", "ich": False} for x in lieb), "jeder Eintrag sagt: von Ben")
pruefe(all(x.get("personen") and x.get("media_type") == "movie" for x in lieb), "mit Werten je Person")
pruefe(X not in ids_ and M3 not in ids_, "Annas Favoriten fehlen, solange Anna nicht einschaltet")
persoenlich.setzen(A, lieblinge_zeigen=True)
lieb = ca.get("/together/recommendations", params={"mit": [B]}).json()["lieblinge"]
von_a = [x for x in lieb if x["von"]["ich"]]
pruefe([x["movie_id"] for x in von_a] == [M3],
       f"eigene Favoriten mit (M3), X nicht - fuer Ben gesperrt ({[x['name'] for x in von_a]})")
pruefe(von_a and von_a[0]["von"]["name"] == "du", "eigener Eintrag als 'du'")
lieb = ca.get("/together/recommendations", params={"mit": [B], "q": "etwas fuer Kinder ab 12"}).json()["lieblinge"]
pruefe(M4 not in [x["movie_id"] for x in lieb], "Altersgrenze aus der Stimmung gilt auch hier (kein FSK-18)")
g = gemeinsam.gruppe_laden(A, [B, C])
pruefe("lieblinge" not in gemeinsam.vorschlaege(A, gruppe=g),
       "vorschlaege() (auch fuer den Chat) liefert keine Lieblingsreihe")
import inspect  # noqa: E402
import chat_engine  # noqa: E402
pruefe("lieblinge" not in inspect.getsource(chat_engine), "chat_engine ruft lieblinge nie auf")
persoenlich.setzen(A, lieblinge_zeigen=False)

# ---------------------------------------------------------------------------
print("[Gemeinsam gesehen: markieren]")
persoenlich.setzen(C, gesehen_markieren="immer")
jf.anfragen.clear()
vor = datetime.utcnow().replace(microsecond=0)
r = ca.post("/together/gesehen", json={"mit": [B, C], "movie_id": M8})
antwort = r.json()
pruefe(r.status_code == 200 and set(antwort) == {"aktion", "ich", "rueckgaengig_s"} and antwort["ich"] == "markiert",
       f"Antwort neutral: aktion, ich, rueckgaengig_s ({antwort})")
schreib = jf.schreibende()
pruefe([(q.method, q.url.params.get("userId")) for q in schreib] == [("POST", JA), ("POST", JC)],
       f"geschrieben fuer Anna und Carl (immer), nicht fuer Ben (fragen) ({[(q.method, q.url.params.get('userId')) for q in schreib]})")
datum = schreib[0].url.params.get("datePlayed")
pruefe(datum and datetime.fromisoformat(datum.replace("Z", "")) >= vor, f"Datum = Zeitpunkt des Markierens ({datum})")
with get_session() as s:
    wa = s.get(WatchState, (A, M8))
    wc = s.get(WatchState, (C, M8))
    wb = s.get(WatchState, (B, M8))
    zeilen = s.exec(select(GemeinsamGesehen).order_by(GemeinsamGesehen.id)).all()
pruefe(wa.played and wa.play_count == 1 and wa.last_played and wc.played, "lokal fuer Anna und Carl nachgezogen")
pruefe(wb.played and wb.play_count == 1, "Ben unveraendert (kannte M8 schon - Favorit, gesehen)")
pruefe([(z.an_user_id, z.status, z.hinweis) for z in zeilen] == [(A, "markiert", False), (C, "markiert", True)],
       f"Ben hatte M8 schon gesehen: keine Nachfrage; Carl mit Hinweis ({[(z.an_user_id, z.status, z.hinweis) for z in zeilen]})")

jf.anfragen.clear()
r = ca.post("/together/gesehen", json={"mit": [B, C], "movie_id": M7}).json()
aktion_m7 = r["aktion"]
with get_session() as s:
    zeilen = {z.an_user_id: z for z in s.exec(select(GemeinsamGesehen).where(GemeinsamGesehen.aktion == aktion_m7)).all()}
pruefe(set(zeilen) == {A, B, C} and zeilen[B].status == "offen" and zeilen[C].hinweis,
       "M7: Anna markiert, Ben gefragt, Carl uebernommen")
pruefe(jf.ud(JC, M7)["PlayCount"] == 2 and jf.ud(JC, M7)["PlaybackPositionTicks"] == 0,
       "Carl: Zaehler hoch, Position auf 0")
pruefe(cb.get("/auth/me").json().get("gesehen_offen") == 1 and cc.get("/auth/me").json().get("gesehen_offen") == 2,
       "/auth/me: Ben 1 Nachfrage, Carl 2 Hinweise")
offen_b = cb.get("/together/gesehen").json()["eintraege"]
pruefe(len(offen_b) == 1 and offen_b[0]["art"] == "frage" and offen_b[0]["von"] == "Anna"
       and offen_b[0]["name"] == "Drachenreiter", f"Ben: Nachfrage von Anna zu Drachenreiter ({offen_b})")
pruefe(ca.get("/together/gesehen").json()["eintraege"] == [], "Anna selbst bekommt nichts")
pruefe(cd.get("/together/gesehen").json()["eintraege"] == [], "Dora (nicht dabei) bekommt nichts")

print("[Rueckgaengig der markierenden Person]")
jf.anfragen.clear()
r = cb.post("/together/gesehen/zurueck", json={"aktion": aktion_m7})
pruefe(r.status_code == 404, "fremde Aktion: 404 (nur wer markiert hat)")
r = ca.post("/together/gesehen/zurueck", json={"aktion": aktion_m7})
pruefe(r.status_code == 200, f"Rueckgaengig: 200 ({r.status_code})")
c7 = jf.ud(JC, M7)
pruefe(not c7["Played"] and c7["PlayCount"] == 1 and c7["PlaybackPositionTicks"] == 12345
       and c7.get("LastPlayedDate", "").startswith((jetzt - timedelta(days=40)).strftime("%Y-%m-%dT%H:%M:%S")),
       f"Carl: Zaehler, Position und Datum wie vorher ({c7})")
pruefe(not jf.ud(JA, M7)["Played"] and jf.ud(JA, M7)["PlayCount"] == 0, "Anna: wieder ungesehen")
with get_session() as s:
    pruefe(not s.exec(select(GemeinsamGesehen).where(GemeinsamGesehen.aktion == aktion_m7)).all(),
           "alle Zeilen der Aktion weg (auch Bens Nachfrage)")
    w = s.get(WatchState, (C, M7))
    pruefe(not w.played and w.playback_position_ticks == 12345, "Carl lokal: angefangen wie vorher")
r = ca.post("/together/gesehen/zurueck", json={"aktion": aktion_m7})
pruefe(r.status_code == 404, "zweites Rueckgaengig: 404")

r = ca.post("/together/gesehen", json={"mit": [B, C], "movie_id": M7}).json()
with get_session() as s:
    for z in s.exec(select(GemeinsamGesehen).where(GemeinsamGesehen.aktion == r["aktion"])).all():
        z.erstellt_am -= timedelta(seconds=GG.RUECKGAENGIG_SEKUNDEN + 5)
        s.add(z)
    s.commit()
rr = ca.post("/together/gesehen/zurueck", json={"aktion": r["aktion"]})
pruefe(rr.status_code == 409, f"nach Ablauf des Fensters: 409 ({rr.status_code})")

print("[Antworten]")
offen_b = cb.get("/together/gesehen").json()["eintraege"]
pruefe(len(offen_b) == 1, "Ben: wieder eine Nachfrage zu M7")
nid = offen_b[0]["id"]
pruefe(cc.post("/together/gesehen/antwort", json={"id": nid, "antwort": "ja"}).status_code == 404,
       "fremde Nachfrage: 404")
pruefe(cb.post("/together/gesehen/antwort", json={"id": nid, "antwort": "ok"}).status_code == 404,
       "ok auf eine Nachfrage: 404")
pruefe(cb.post("/together/gesehen/antwort", json={"id": nid, "antwort": "vielleicht"}).status_code == 400,
       "unbekannte Antwort: 400")
with get_session() as s:
    markiert_am = s.get(GemeinsamGesehen, nid).gesehen_am
jf.anfragen.clear()
r = cb.post("/together/gesehen/antwort", json={"id": nid, "antwort": "ja"}).json()
pruefe(r == {"ergebnis": "markiert"}, f"Ben sagt ja ({r})")
q = jf.schreibende()
pruefe(len(q) == 1 and q[0].url.params.get("userId") == JB
       and datetime.fromisoformat(q[0].url.params["datePlayed"].replace("Z", "")) == markiert_am,
       "Ben in Jellyfin markiert, mit dem Datum des Markierens")
pruefe(cb.post("/together/gesehen/antwort", json={"id": nid, "antwort": "ja"}).status_code == 404,
       "zweites Ja: 404 (nicht doppelt gezaehlt)")
pruefe(jf.ud(JB, M7)["PlayCount"] == 1, "Bens Zaehler genau 1")

hinweise_c = cc.get("/together/gesehen").json()["eintraege"]
pruefe([h["art"] for h in hinweise_c] == ["hinweis", "hinweis"], f"Carl: zwei Hinweise ({hinweise_c})")
h_m8 = next(h for h in hinweise_c if h["movie_id"] == M8)
h_m7 = next(h for h in hinweise_c if h["movie_id"] == M7)
pruefe(cc.post("/together/gesehen/antwort", json={"id": h_m8["id"], "antwort": "ja"}).status_code == 404,
       "ja auf einen Hinweis: 404")
# Carl schaut M8 inzwischen wirklich - dann darf Rueckgaengig nichts loeschen
jf.ud(JC, M8).update(PlayCount=2, LastPlayedDate=jf_zeit(datetime.utcnow()))
r = cc.post("/together/gesehen/antwort", json={"id": h_m8["id"], "antwort": "zurueck"}).json()
pruefe(r == {"ergebnis": "geaendert"} and jf.ud(JC, M8)["Played"] and jf.ud(JC, M8)["PlayCount"] == 2,
       f"inzwischen selbst geschaut: Rueckgaengig laesst den Verlauf stehen ({r})")
r = cc.post("/together/gesehen/antwort", json={"id": h_m7["id"], "antwort": "zurueck"}).json()
c7 = jf.ud(JC, M7)
pruefe(r == {"ergebnis": "zurueckgenommen"} and not c7["Played"] and c7["PlaybackPositionTicks"] == 12345,
       f"Carl nimmt M7 zurueck: Stand wie vorher ({r})")
pruefe(cc.get("/together/gesehen").json()["eintraege"] == [], "Carl: nichts mehr offen")

print("[nie, schon gesehen, nur Filme, verborgen]")
persoenlich.setzen(C, gesehen_markieren="nie")
persoenlich.setzen(B, gesehen_markieren="nie")
jf.anfragen.clear()
r2 = ca.post("/together/gesehen", json={"mit": [B, C], "movie_id": M10})
pruefe(r2.status_code == 200 and set(r2.json()) == {"aktion", "ich", "rueckgaengig_s"} and r2.json()["ich"] == "markiert",
       "alle anderen 'nie': dieselbe Antwort wie sonst")
pruefe([q.url.params.get("userId") for q in jf.schreibende()] == [JA], "nur Anna geschrieben")
r3 = ca.post("/together/gesehen", json={"mit": [B], "movie_id": M2}).json()
pruefe(r3["ich"] == "schon_gesehen", "Anna kannte M2 schon: nichts ueberschrieben")
# Rueckgaengig darf nichts ueber die anderen verraten (Befund der Pruefung
# 22.11.): Anna kannte den Film, Ben steht auf "nie" / "fragen" / hat schon
# geantwortet - die Antwort ist jedes Mal dieselbe.
rr_nie = ca.post("/together/gesehen/zurueck", json={"aktion": r3["aktion"]})
persoenlich.setzen(B, gesehen_markieren="fragen")
r4 = ca.post("/together/gesehen", json={"mit": [B], "movie_id": M2}).json()
rr_fragen = ca.post("/together/gesehen/zurueck", json={"aktion": r4["aktion"]})
r5 = ca.post("/together/gesehen", json={"mit": [B], "movie_id": M2}).json()
frage_b = [e for e in cb.get("/together/gesehen").json()["eintraege"] if e["movie_id"] == M2]
if frage_b:
    cb.post("/together/gesehen/antwort", json={"id": frage_b[0]["id"], "antwort": "nein"})
rr_beantwortet = ca.post("/together/gesehen/zurueck", json={"aktion": r5["aktion"]})
codes = [(x.status_code, x.json()) for x in (rr_nie, rr_fragen, rr_beantwortet)]
pruefe(len({str(c) for c in codes}) == 1 and codes[0][0] == 200,
       f"Rueckgaengig gleich bei Ben 'nie', 'fragen' und nach Bens Antwort ({codes})")
pruefe(not jf.ud(JA, M2).get("PlayCount") is None and jf.ud(JA, M2)["Played"],
       "Annas eigener Verlauf zu M2 bleibt (nichts zurueckzunehmen)")
persoenlich.setzen(B, gesehen_markieren="nie")
r6 = ca.post("/together/gesehen", json={"mit": [B], "movie_id": M2}).json()
with get_session() as s:
    eigen = s.exec(select(GemeinsamGesehen).where(GemeinsamGesehen.aktion == r6["aktion"])).all()
    pruefe([(z.an_user_id, z.status) for z in eigen] == [(A, "eigen")], f"eigene Zeile 'eigen' ({eigen})")
    for z in eigen:
        z.erstellt_am -= timedelta(seconds=GG.RUECKGAENGIG_SEKUNDEN + 5)
        s.add(z)
    s.commit()
GG.aufraeumen()
with get_session() as s:
    pruefe(not s.exec(select(GemeinsamGesehen).where(GemeinsamGesehen.aktion == r6["aktion"])).all(),
           "Aufraeumen loescht 'eigen' nach dem Rueckgaengig-Fenster")
pruefe(ca.get("/together/gesehen").json()["eintraege"] == [], "'eigen' erscheint nirgends als Nachfrage/Hinweis")
r = ca.post("/together/gesehen", json={"mit": [B], "movie_id": S1})
pruefe(r.status_code == 400 and "Filme" in r.json()["detail"], f"Serie: 400 nur Filme ({r.json()})")
r = ca.post("/together/gesehen", json={"mit": [B], "movie_id": X})
pruefe(r.status_code == 404, "fuer Ben gesperrter Film: 404 wie nicht vorhanden")
r = ca.post("/together/gesehen", json={"mit": [B], "movie_id": "../Items"})
pruefe(r.status_code == 404, "keine Jellyfin-ID: 404")
r = cd.post("/together/gesehen", json={"mit": [B], "movie_id": M3})
pruefe(r.status_code == 403, "wer nicht mitmacht, kann nicht markieren")
r = ca.post("/together/gesehen", json={"mit": [D], "movie_id": M3})
pruefe(r.status_code == 400, "Dora (macht nicht mit) nicht auswaehlbar")

print("[Jellyfin-Fehler]")
persoenlich.setzen(C, gesehen_markieren="immer")
jf.kaputt = {JA}
with get_session() as s:
    vorher_zeilen = len(s.exec(select(GemeinsamGesehen)).all())
r = ca.post("/together/gesehen", json={"mit": [C], "movie_id": M5})
pruefe(r.status_code == 502 and "geheim" not in r.text, f"eigener Fehler: 502 ohne interne Adresse ({r.json()})")
with get_session() as s:
    pruefe(len(s.exec(select(GemeinsamGesehen)).all()) == vorher_zeilen and not jf.ud(JC, M5)["Played"],
           "dann nichts gespeichert, nichts weitergegeben")
jf.kaputt = {JC}
r = ca.post("/together/gesehen", json={"mit": [C], "movie_id": M5})
pruefe(r.status_code == 200 and r.json()["ich"] == "markiert" and "geheim" not in r.text,
       "Fehler bei Carl: still, Anna merkt nichts")
jf.kaputt = set()

print("[Rueckgaengig bei Jellyfin-Fehler, Tagesgrenze, Hinweise fail-closed]")
# Befunde der Pruefung 22.11.
frei = [m for m in (M1, M3, M6, M9) if not jf.ud(JA, m)["Played"] and not jf.ud(JC, m)["Played"]]
pruefe(len(frei) >= 1, f"ein Film, den Anna und Carl noch nicht kennen ({frei})")
f1 = f2 = frei[0]       # jeder Ablauf unten endet mit Rueckgaengig, der Film ist danach wieder frei
r = ca.post("/together/gesehen", json={"mit": [C], "movie_id": f1}).json()
with get_session() as s:
    n_vor = len(s.exec(select(GemeinsamGesehen).where(GemeinsamGesehen.aktion == r["aktion"])).all())
jf.kaputt = {JA}
rr = ca.post("/together/gesehen/zurueck", json={"aktion": r["aktion"]})
with get_session() as s:
    n_nach = len(s.exec(select(GemeinsamGesehen).where(GemeinsamGesehen.aktion == r["aktion"])).all())
pruefe(rr.status_code == 502 and n_vor == n_nach == 2 and jf.ud(JC, f1)["Played"] and "geheim" not in rr.text,
       f"eigenes Rueckgaengig scheitert: 502, nichts geloescht, nichts halb zurueckgenommen ({rr.status_code}, {n_vor}/{n_nach})")
jf.kaputt = set()
rr = ca.post("/together/gesehen/zurueck", json={"aktion": r["aktion"]})
pruefe(rr.status_code == 200 and not jf.ud(JA, f1)["Played"] and not jf.ud(JC, f1)["Played"],
       "zweiter Versuch klappt: beide zurueckgenommen")

r = ca.post("/together/gesehen", json={"mit": [C], "movie_id": f1}).json()
jf.kaputt = {JC}
rr = ca.post("/together/gesehen/zurueck", json={"aktion": r["aktion"]})
pruefe(rr.status_code == 200 and not jf.ud(JA, f1)["Played"] and jf.ud(JC, f1)["Played"],
       "Fehler nur bei Carl: Anna bekommt 200 wie immer, ihr eigenes ist zurueckgenommen")
pruefe(ca.post("/together/gesehen/zurueck", json={"aktion": r["aktion"]}).status_code == 404,
       "zweites Rueckgaengig: 404 wie sonst auch (Carls Zeile gehoert nicht mehr zur Aktion)")
h = [e for e in cc.get("/together/gesehen").json()["eintraege"] if e["movie_id"] == f1]
pruefe(len(h) == 1 and h[0]["art"] == "hinweis", "Carl behaelt den Hinweis mit eigenem Rueckgaengig")
rr = cc.post("/together/gesehen/antwort", json={"id": h[0]["id"], "antwort": "zurueck"})
pruefe(rr.status_code == 502 and [e for e in cc.get("/together/gesehen").json()["eintraege"] if e["movie_id"] == f1],
       "Carls Rueckgaengig scheitert: 502, Hinweis bleibt")
jf.kaputt = set()
rr = cc.post("/together/gesehen/antwort", json={"id": h[0]["id"], "antwort": "zurueck"}).json()
pruefe(rr == {"ergebnis": "zurueckgenommen"} and not jf.ud(JC, f1)["Played"], "zweiter Versuch: zurueckgenommen")

# Hinweis zu einem Film, den Carl inzwischen nicht mehr sehen darf
r = ca.post("/together/gesehen", json={"mit": [C], "movie_id": f2}).json()
pruefe(any(e["movie_id"] == f2 for e in cc.get("/together/gesehen").json()["eintraege"]), "Carl: Hinweis zu f2")
GESPERRT[JC] = GESPERRT.get(JC, set()) | {f2}
sync.sync_watch_state(C)
pruefe(not any(e["movie_id"] == f2 for e in cc.get("/together/gesehen").json()["eintraege"]),
       "f2 fuer Carl gesperrt: Hinweis wird nicht mehr gezeigt (fail-closed)")
GESPERRT[JC] = GESPERRT[JC] - {f2}
sync.sync_watch_state(C)
pruefe(any(e["movie_id"] == f2 for e in cc.get("/together/gesehen").json()["eintraege"]),
       "wieder freigegeben: Hinweis wieder da (nicht geloescht)")
ca.post("/together/gesehen/zurueck", json={"aktion": r["aktion"]})

alt_max = GG.MAX_JE_TAG
GG.MAX_JE_TAG = 0
rr = ca.post("/together/gesehen", json={"mit": [C], "movie_id": f2})
pruefe(rr.status_code == 429 and not jf.ud(JA, f2)["Played"], f"Tagesgrenze: 429, nichts geschrieben ({rr.status_code})")
GG.MAX_JE_TAG = alt_max
pruefe(ca.post("/together/gesehen", json={"mit": list(range(100)), "movie_id": f2}).status_code == 422,
       "zu lange Liste 'mit': 422")

print("[Frist, Aussteigen, Aufraeumen]")
persoenlich.setzen(B, gesehen_markieren="fragen")
r = ca.post("/together/gesehen", json={"mit": [B], "movie_id": M3}).json()
offen_b = cb.get("/together/gesehen").json()["eintraege"]
pruefe(len(offen_b) == 1 and offen_b[0]["movie_id"] == M3, "Ben: Nachfrage zu M3")
with get_session() as s:
    z = s.get(GemeinsamGesehen, offen_b[0]["id"])
    z.gesehen_am -= timedelta(days=GG.FRIST_TAGE + 1)
    s.add(z)
    s.commit()
pruefe(cb.get("/together/gesehen").json()["eintraege"] == [] and cb.get("/auth/me").json()["gesehen_offen"] == 0,
       "nach Ablauf der Frist: nicht mehr gezeigt, nicht gezaehlt")
pruefe(cb.post("/together/gesehen/antwort", json={"id": offen_b[0]["id"], "antwort": "ja"}).status_code == 404,
       "abgelaufene Nachfrage: 404")
r_neu = ca.post("/together/gesehen", json={"mit": [B], "movie_id": M3}).json()
neu_b = cb.get("/together/gesehen").json()["eintraege"]
pruefe(len(neu_b) == 1 and neu_b[0]["movie_id"] == M3 and neu_b[0]["id"] != offen_b[0]["id"],
       f"abgelaufene, noch nicht aufgeraeumte Nachfrage verdraengt keine neue ({neu_b})")
ca.post("/together/gesehen/zurueck", json={"aktion": r_neu["aktion"]})
GG.aufraeumen()
with get_session() as s:
    pruefe(s.get(GemeinsamGesehen, offen_b[0]["id"]) is None, "Aufraeumen loescht Abgelaufenes")
    grenze = datetime.utcnow() - timedelta(seconds=GG.RUECKGAENGIG_SEKUNDEN)
    alle = s.exec(select(GemeinsamGesehen)).all()
    pruefe(not [z for z in alle if z.status == "markiert" and not z.hinweis and z.erstellt_am < grenze]
           and [z for z in alle if z.status == "markiert" and not z.hinweis],
           "Aufraeumen loescht eigene Markierungen nach dem Rueckgaengig-Fenster, juengere bleiben")
ca.post("/together/gesehen", json={"mit": [B], "movie_id": M9})
cb.post("/together/gesehen", json={"mit": [A], "movie_id": M9})
ab = cb.put("/together/freigabe", json={"an": False})
with get_session() as s:
    rest = [z for z in s.exec(select(GemeinsamGesehen)).all() if z.status == "offen"
            and B in (z.von_user_id, z.an_user_id)]
pruefe(ab.status_code == 200 and rest == [], "Ben steigt aus: offene Nachfragen von und an ihn weg")
cb.put("/together/freigabe", json={"an": True})
ca.post("/together/gesehen", json={"mit": [B], "movie_id": M3})
ca.put("/together/freigabe", json={"an": False})
pruefe(cb.get("/together/gesehen").json()["eintraege"] == [], "Anna steigt aus: ihre Nachfrage an Ben verschwindet")
ca.put("/together/freigabe", json={"an": True})

print("[Konto entfernen]")
persoenlich.setzen(C, gesehen_markieren="immer")
ca.post("/together/gesehen", json={"mit": [B, C], "movie_id": M3})
with get_session() as s:
    vor = len([z for z in s.exec(select(GemeinsamGesehen)).all() if C in (z.von_user_id, z.an_user_id)])
pruefe(vor >= 1, "Carl hat Zeilen")
r = ca.delete(f"/admin/users/{C}")
with get_session() as s:
    rest = [z for z in s.exec(select(GemeinsamGesehen)).all() if C in (z.von_user_id, z.an_user_id)]
    pruefe(r.status_code == 200 and rest == [] and s.get(PersonEinstellung, C) is None,
           "Konto entfernen: Zeilen von/an Carl und seine Einstellungen weg")
# Reste (ein Auftrag schreibt nach dem Entfernen noch): naechtliches Aufraeumen
with get_session() as s:
    s.add(GemeinsamGesehen(aktion="x", von_user_id=A, an_user_id=C, movie_id=M3, gesehen_am=datetime.utcnow()))
    s.add(GemeinsamGesehen(aktion="y", von_user_id=C, an_user_id=B, movie_id=M3, gesehen_am=datetime.utcnow()))
    s.add(PersonEinstellung(user_id=C, lieblinge_zeigen=True))
    s.commit()
weg = konten.reste_entfernen()
with get_session() as s:
    rest = [z for z in s.exec(select(GemeinsamGesehen)).all() if C in (z.von_user_id, z.an_user_id)]
    pruefe(weg["konten"] == 1 and rest == [] and s.get(PersonEinstellung, C) is None,
           f"reste_entfernen erfasst von und an ({weg})")

print()
if fehler:
    print(f"{len(fehler)} FEHLER")
    sys.exit(1)
print("alles ok")
