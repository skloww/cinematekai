"""Test "Gemeinsam schauen" (1.2.0) - echtes Backend, eigener Vektorspeicher.

Aufruf (Python 3.12 mit backend/requirements.txt):
    python test_gemeinsam.py

Eigener Datenordner per CINEMATEKAI_DATA, Jellyfin ueber httpx.MockTransport
nachgestellt, Einbettung durch Stichwort-Vektoren ersetzt, Sprachmodell
gefaelscht (kein Netzaufruf). Geprueft:

  * Migration 008: frische und alte Datenbank, idempotent, Vorgabe "aus"
  * Freischaltung: nur fuer sich selbst, Liste nur fuer Mitmachende,
    /auth/me meldet den Stand
  * Pruefung der Auswahl: leer, zu viele, selbst nicht freigegeben (403),
    unbekannt / nicht freigegeben (gleiche Meldung), eigene ID und Doppelte
  * Vorschlaege: Schnittmenge der Sichtbarkeit, nichts Gesehenes, nichts
    Ausgeblendetes, Werte je Person, Durchschnitt, Schwellenstufen samt
    Hinweis, Personen ohne Profil, Stimmung, einfache Begruendung
  * Chat: Einzelprompt ist die Vorlage aus tests/referenz/systemprompt_de.txt
    (siehe b3_test.py), nur mit den Daten der Person gefuellt, ohne Gruppenblock
    und ohne Titel, die die Person nicht sehen darf; Gruppenprompt ohne
    Privates der anderen, ohne Titel, die nicht alle sehen duerfen;
    /chat mit Gruppe (Pruefung vorab, Faden, KI-Protokoll-Aufgabe)
  * KI-Begruendung: Zuordnung, Pruefung, Zwischenspeicher, fremde IDs,
    Aufraeumen beim Abschalten
  * Endpunkte ohne Anmeldung 401, Fehlertexte auf Englisch
"""
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[2] / "backend")
# Deutscher Systemprompt mit neutralen Platzhaltern; geschrieben und geprueft
# von b3_test.py (dort steht auch, wie man sie nach einer gewollten Aenderung
# neu schreibt).
REFERENZ = Path(__file__).resolve().parents[1] / "referenz" / "systemprompt_de.txt"
ordner = Path(tempfile.mkdtemp(prefix="cinematekai-gemeinsam-"))
os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")
os.environ["CINEMATEKAI_CONFIG"] = str(ordner / "gibt-es-nicht.yaml")
sys.path.insert(0, str(BACKEND))

fehler: list[str] = []


def pruefe(ok, text):
    print(("  ok    " if ok else "  FEHLER ") + text)
    if not ok:
        fehler.append(text)


# ---------------------------------------------------------------------------
# Katalog und nachgestelltes Jellyfin
# ---------------------------------------------------------------------------
JF_HOST = "jf-intern.example"
JF_URL = f"http://{JF_HOST}:8096"
BIB = "0b" * 16
JA, JB, JC, JD = "a0" * 16, "b0" * 16, "c0" * 16, "d0" * 16
X = "1d" * 16                       # fuer B gesperrt
M1, M2, M3, M4, M5, M6, M7, M8, M9, M10 = (f"{n:02d}" * 16 for n in (11, 12, 13, 14, 15, 16, 18, 19, 20, 21))
S1, S2 = "51" * 16, "52" * 16       # S2 fuer B gesperrt
E1, E2 = "e1" * 16, "e2" * 16
UNBEKANNT = "99" * 16


def film(fid, name, jahr, genres, inhalt, tag, freigabe="FSK-12"):
    return {"Id": fid, "Name": name, "ProductionYear": jahr, "RunTimeTicks": 100 * 600_000_000,
            "Genres": genres, "Overview": inhalt, "OfficialRating": freigabe, "CommunityRating": 7.0,
            "DateCreated": f"2026-01-{tag:02d}T00:00:00Z", "People": [], "Type": "Movie", "UserData": {}}


FILME = {f["Id"]: f for f in (
    film(X, "Drachenfeuer", 2001, ["Fantasy"], "Ein Drache bedroht das Dorf.", 9, "FSK-16"),
    film(M1, "Drachenzaehmen", 2010, ["Animation"], "Ein Junge zaehmt einen Drachen.", 1),
    film(M2, "Sternenstaub", 1990, ["Science Fiction"], "Reise durch den Weltraum.", 2),
    film(M3, "Herzklopfen", 1985, ["Liebesfilm"], "Eine Liebe in Paris.", 3),
    film(M4, "Tatort Hafen", 2015, ["Krimi"], "Ein Krimi am Hafen.", 4),
    film(M5, "Tierpark", 1975, ["Familie"], "Lustige Tiere im Zoo.", 5),
    film(M6, "Weltraumfahrer", 2020, ["Science Fiction"], "Astronauten im Weltraum.", 6),
    film(M7, "Drachenreiter", 2005, ["Animation"], "Kinder reiten auf einem Drachen.", 7),
    film(M8, "Sternenkrieger", 2012, ["Science Fiction"], "Krieg im Weltraum.", 8),
    film(M9, "Mondbasis", 1999, ["Science Fiction"], "Eine Basis im Weltraum.", 10),
    film(M10, "Krimi im All", 2018, ["Krimi", "Science Fiction"], "Ein Krimi im Weltraum.", 11),
)}
SERIEN = {
    S1: {"Id": S1, "Name": "Weltraum-Station", "ProductionYear": 2018, "Genres": ["Science Fiction"],
         "Overview": "Abenteuer im Weltraum.", "Status": "Continuing", "Type": "Series", "UserData": {}},
    S2: {"Id": S2, "Name": "Drachenland", "ProductionYear": 2019, "Genres": ["Fantasy"],
         "Overview": "Drachen herrschen ueber das Land.", "Status": "Ended", "Type": "Series", "UserData": {}},
}
FOLGEN = {
    S1: [{"Id": E1, "Name": "Ankunft", "ParentIndexNumber": 1, "IndexNumber": 1,
          "Overview": "Die Crew erreicht den Weltraum-Hafen.", "RunTimeTicks": 45 * 600_000_000, "UserData": {}}],
    S2: [{"Id": E2, "Name": "Der erste Drache", "ParentIndexNumber": 1, "IndexNumber": 1,
          "Overview": "Ein Drache erscheint.", "RunTimeTicks": 50 * 600_000_000, "UserData": {}}],
}
GESPERRT_B = {X, S2}


class Jellyfin:
    def __init__(self):
        self.anfragen = []

    def __call__(self, request):
        import httpx
        self.anfragen.append(request)
        if request.url.host != JF_HOST:
            return httpx.Response(404, request=request)
        pfad, p = request.url.path, request.url.params
        if request.method == "GET" and pfad == "/Items":
            gesperrt = GESPERRT_B if p.get("userId") == JB else set()
            if p.get("IncludeItemTypes") == "Movie":
                items = [dict(f) for i, f in FILME.items() if i not in gesperrt]
            elif p.get("IncludeItemTypes") == "Series":
                items = [dict(x) for i, x in SERIEN.items() if i not in gesperrt]
            else:
                items = []
            return httpx.Response(200, request=request, json={"Items": items})
        if request.method == "GET" and pfad == "/Shows/NextUp":
            return httpx.Response(200, request=request, json={"Items": []})
        if request.method == "GET" and pfad.startswith("/Shows/") and pfad.endswith("/Episodes"):
            return httpx.Response(200, request=request, json={"Items": FOLGEN.get(pfad.split("/")[2], [])})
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
                      SeriesProgress, NotInterested, RecommendationCache, LlmAufruf)
from sqlalchemy import text  # noqa: E402
from sqlmodel import select  # noqa: E402

init_db()
import migrations  # noqa: E402

print("[Migration 008]")
erst = migrations.run_migrations()
pruefe(any(z.startswith("008") and "bereits vorhanden" in z for z in erst["applied"]),
       "frische Datenbank: 008 angewandt, Spalte kam schon mit create_all")
pruefe(migrations.run_migrations()["count"] == 0, "zweiter Lauf: nichts zu tun")
with database._engine.begin() as conn:
    conn.execute(text("INSERT INTO user (jellyfin_user_id, jellyfin_username, display_name, is_admin, "
                      "created_at, language, gemeinsam, gemeinsam_gefragt) "
                      "VALUES ('alt', 'alt', 'Alt', 0, '2026-01-01', '', 0, 0)"))
    conn.execute(text('ALTER TABLE "user" DROP COLUMN gemeinsam'))
    conn.execute(text('ALTER TABLE "user" DROP COLUMN gemeinsam_gefragt'))
    conn.execute(text("DELETE FROM schema_migration WHERE version = 8"))
lauf = migrations.run_migrations()
pruefe(lauf["count"] == 1 and "ergaenzt: gemeinsam, gemeinsam_gefragt" in lauf["applied"][0],
       f"alte Datenbank: beide Spalten ergaenzt ({lauf['applied']})")
with database._engine.begin() as conn:
    wert = conn.execute(text("select gemeinsam, gemeinsam_gefragt from user where jellyfin_user_id = 'alt'")).one()
    pruefe(tuple(wert) == (0, 0), f"bestehende Konten: machen nicht mit, noch nicht gefragt ({tuple(wert)})")
    pruefe(migrations._m008_gemeinsam(conn) == "bereits vorhanden", "008 direkt erneut: bereits vorhanden")
    conn.execute(text("DELETE FROM user WHERE jellyfin_user_id = 'alt'"))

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
import chat_engine  # noqa: E402
import texte  # noqa: E402
import embeddings  # noqa: E402
import gemeinsam  # noqa: E402
import recommendations as R  # noqa: E402
import sync  # noqa: E402
from user_profile import build_profile, profile_to_query_text, profile_summary_text  # noqa: E402

R._curate_in_background = lambda *a, **k: None


def nutzer(jf_id, name, admin=False, mit=False):
    with get_session() as s:
        u = User(jellyfin_user_id=jf_id, jellyfin_username=name.lower(), display_name=name,
                 is_admin=admin, gemeinsam=mit)
        s.add(u)
        s.commit()
        s.refresh(u)
        return u.id


def client(uid, sprache="de"):
    c = TestClient(main.app)
    c.cookies.set(auth.COOKIE_NAME, auth.sitzung_anlegen(uid))
    c.headers["X-Sprache"] = sprache
    return c


def ws(uid, mid, **felder):
    with get_session() as s:
        w = s.get(WatchState, (uid, mid)) or WatchState(user_id=uid, movie_id=mid)
        for k, v in felder.items():
            setattr(w, k, v)
        s.add(w)
        s.commit()


A = nutzer(JA, "Anna", admin=True)
B = nutzer(JB, "Ben")
C = nutzer(JC, "Carl")
D = nutzer(JD, "Dora")

sync.sync_library()
sync.sync_series_library()
sync.sync_all_episodes()
for uid in (A, B, C, D):
    sync.sync_watch_state(uid)
    sync.sync_series_progress(uid)

with get_session() as s:
    namen = {x.id: x.name for x in s.exec(select(Series)).all()}
    ok = (all(embeddings.embed_movie(m) for m in s.exec(select(Movie)).all())
          and all(embeddings.embed_series(x) for x in s.exec(select(Series)).all())
          and all(embeddings.embed_episode(e, namen[e.series_id]) for e in s.exec(select(Episode)).all()))
pruefe(ok, "Bibliothek eingebettet")

jetzt = datetime.utcnow()
# A: Science Fiction belegt (zwei Titel), ein Verriss
ws(A, M2, played=True, user_rating=8.0, last_played=jetzt - timedelta(days=3))
ws(A, M6, played=True, user_rating=9.0, last_played=jetzt - timedelta(days=2))
ws(A, M4, played=True, user_rating=2.0, last_played=jetzt - timedelta(days=1))
# B: ebenfalls Science Fiction, dazu ein Favorit und ein eigener Verriss
ws(B, M2, played=True, last_played=jetzt - timedelta(days=5))
ws(B, M6, played=True, last_played=jetzt - timedelta(days=4))
ws(B, M5, played=True, is_favorite=True, last_played=jetzt - timedelta(days=3))
ws(B, M3, played=True, user_rating=2.0, last_played=jetzt - timedelta(days=1))
with get_session() as s:
    s.add(NotInterested(user_id=B, item_id=M9, until=jetzt + timedelta(days=30)))
    s.commit()
for uid in (A, B, D):
    pruefe(embeddings.embed_user_profile(uid, profile_to_query_text(build_profile(uid))), f"Profilvektor user={uid}")

ca, cb, cc, cd = client(A), client(B), client(C), client(D)

# ---------------------------------------------------------------------------
print("[Freischaltung]")
me = ca.get("/auth/me").json()
pruefe(me.get("gemeinsam") is False and me.get("gemeinsam_gefragt") is False and me.get("gemeinsam_andere") is True,
       f"/auth/me: macht nicht mit, noch nicht gefragt, andere Konten da ({me})")
pruefe("personen" not in me and "Ben" not in str(me), "/auth/me nennt keine anderen Konten")
st = ca.get("/together/status").json()
pruefe(st == {"freigegeben": False, "personen": [], "max_mitschauende": 5}, f"aus: keine Liste ({st})")
cb.put("/together/freigabe", json={"an": True})
cc.put("/together/freigabe", json={"an": True})
st = ca.get("/together/status").json()
pruefe(st["personen"] == [], "A macht nicht mit: sieht auch nicht, wer mitmacht")
st = ca.put("/together/freigabe", json={"an": True}).json()
pruefe(st["freigegeben"] and [p["name"] for p in st["personen"]] == ["Ben", "Carl"],
       f"A an: Ben und Carl auswaehlbar, ohne sich selbst und Dora ({st['personen']})")
me = ca.get("/auth/me").json()
pruefe(me.get("gemeinsam") is True and me.get("gemeinsam_gefragt") is True, "/auth/me: macht mit, entschieden")
cd.put("/together/freigabe", json={"an": False})
me = cd.get("/auth/me").json()
pruefe(me.get("gemeinsam") is False and me.get("gemeinsam_gefragt") is True,
       "Dora sagt Nein: macht nicht mit, wird nicht mehr gefragt")
with get_session() as s:
    pruefe(not s.get(User, D).gemeinsam, "Dora bleibt aus (niemand schaltet fuer andere)")
pruefe(TestClient(main.app).get("/together/status").status_code == 401, "ohne Anmeldung: 401")
pruefe(TestClient(main.app).get("/together/recommendations", params={"mit": B}).status_code == 401,
       "Vorschlaege ohne Anmeldung: 401")
pruefe(TestClient(main.app).post("/together/explain", json={"mit": [B], "ids": [M8]}).status_code == 401,
       "Begruendung ohne Anmeldung: 401")

print("[Pruefung der Auswahl]")


def fehlercode(mit, uid=A):
    try:
        gemeinsam.pruefen(uid, mit)
        return None
    except gemeinsam.GruppeFehler as e:
        return e.code, e.status


pruefe(fehlercode([]) == ("leer", 400) and fehlercode([A]) == ("leer", 400), "leer / nur sich selbst")
pruefe(fehlercode([D]) == ("unbekannt", 400) and fehlercode([999]) == ("unbekannt", 400),
       "nicht freigegeben und nicht vorhanden: dieselbe Meldung")
pruefe(fehlercode(["x"]) == ("unbekannt", 400), "keine Zahl")
pruefe(fehlercode([B], uid=D) == ("nicht_freigegeben", 403), "selbst nicht freigegeben: 403")
weitere = [nutzer(f"f{i}" * 16, f"Fred{i}", mit=True) for i in range(6)]
pruefe(fehlercode(weitere) == ("zu_viele", 400) and fehlercode(weitere[:5]) is None, "hoechstens 5 dazu")
ich, andere = gemeinsam.pruefen(A, [B, A, B, C])
pruefe(ich.id == A and [u.id for u in andere] == [B, C], "eigene ID und Doppelte uebergangen, Reihenfolge bleibt")
r = cd.get("/together/recommendations", params={"mit": B})
pruefe(r.status_code == 403 and "zuerst" in r.json()["detail"], f"Endpunkt: 403 mit Text ({r.json()})")
r = client(A, "en").get("/together/recommendations", params={"mit": D})
pruefe(r.status_code == 400 and r.json()["detail"].startswith("At least one"), f"englische Meldung ({r.json()})")

# ---------------------------------------------------------------------------
print("[Vorschlaege A + Ben]")
NIE = {X, S2, M9, M2, M6, M4, M3, M5}
r = ca.get("/together/recommendations", params={"mit": B, "media_type": "any"}).json()
ids_ = [x["movie_id"] for x in r["results"]]
pruefe(ids_ and not set(ids_) & NIE,
       f"nur fuer beide sichtbar, ungesehen, nicht ausgeblendet ({[x['name'] for x in r['results']]})")
pruefe([p["name"] for p in r["personen"]] == ["du", "Ben"] and all(p["profil"] for p in r["personen"]),
       f"Personen: du zuerst ({r['personen']})")
ok = True
for x in r["results"]:
    werte = [p["prozent"] for p in x["personen"]]
    ok &= (len(werte) == 2 and None not in werte and x["gemeinsam"] == round((sum(werte) / 2 + min(werte)) / 2)
           and x["schwaechster"] == min(werte) and x["schwaechster"] >= r["schwelle"]
           and x["match_score"] == x["gemeinsam"])
pruefe(ok, "je Titel: zwei Werte, halb Durchschnitt halb schwaechster, ueber der Schwelle")
pruefe([x["gemeinsam"] for x in r["results"]] == sorted((x["gemeinsam"] for x in r["results"]), reverse=True),
       "absteigend nach gemeinsamem Wert")
solo = R.by_mood(A, "Weltraum", k=12)
pruefe(M9 in [x["movie_id"] for x in solo["results"]], "Gegenprobe: M9 fuer A allein dabei (nur Ben blendet aus)")
r_film = ca.get("/together/recommendations", params={"mit": B}).json()
pruefe(all(x["media_type"] == "movie" for x in r_film["results"]), "Vorgabe: nur Filme")
r_serie = ca.get("/together/recommendations", params={"mit": B, "media_type": "series"}).json()
pruefe([x["movie_id"] for x in r_serie["results"]] == [S1], f"Serien: nur S1 ({[x['name'] for x in r_serie['results']]})")
sf = next((x for x in r["results"] if x["movie_id"] == M8), None)
pruefe(sf is not None and sf["match_reason"] == "Science Fiction mögt ihr beide.",
       f"Begruendung aus gemeinsamem Genre ({sf and sf['match_reason']})")
r_en = client(A, "en").get("/together/recommendations", params={"mit": B}).json()
sf_en = next((x for x in r_en["results"] if x["movie_id"] == M8), None)
pruefe(sf_en is not None and sf_en["match_reason"] == "Science Fiction: you both like it."
       and r_en["personen"][0]["name"] == "you", f"englisch ({sf_en and sf_en['match_reason']})")

print("[Einfache Begruendung ohne gemeinsames Signal]")
alt_prozent = gemeinsam.passung_prozent
gemeinsam.passung_prozent = lambda sim: int(round(sim * 100))
g = gemeinsam.gruppe_laden(A, [B])
for p_ in g.personen:
    p_.profil["top_genres"] = []          # kein belegtes Genre: nur die Werte zaehlen
it = {"movie_id": M1, "genres": ["Animation"], "media_type": "movie"}
g.personen[0].sims, g.personen[1].sims = {M1: 0.72}, {M1: 0.0}
pruefe(gemeinsam.grund(g, it, "de") == "Passt vor allem zu dir.", f"72/0: vor allem zu dir ({gemeinsam.grund(g, it, 'de')})")
g.personen[0].sims, g.personen[1].sims = {M1: 0.1}, {M1: 0.8}
pruefe(gemeinsam.grund(g, it, "de") == "Passt vor allem zu Ben.", "10/80: vor allem zu Ben")
g.personen[0].sims, g.personen[1].sims = {M1: 0.6}, {M1: 0.7}
pruefe(gemeinsam.grund(g, it, "de") == "Liegt bei euch beiden nah an dem, was ihr sonst schaut.", "60/70: nah bei beiden")
g.personen[0].sims, g.personen[1].sims = {M1: 0.3}, {M1: 0.2}
# Texte wie in gemeinsam.py ("kompromiss"), so seit 1.2.0 ausgeliefert. Die
# bisher hier erwartete Fassung "... any of both of you" stand nie im Backend.
pruefe(gemeinsam.grund(g, it, "en") == "A compromise – not a close match for anyone.",
       f"30/20: Kompromiss ({gemeinsam.grund(g, it, 'en')})")
pruefe(gemeinsam.grund(g, it, "de") == "Ein Kompromiss – richtig nah ist er keinem von euch beiden.",
       f"30/20: Kompromiss deutsch ({gemeinsam.grund(g, it, 'de')})")
pruefe(g.wert(M1) == (22, 20), f"Wert 30/20: (25 + 20) / 2 = 22 ({g.wert(M1)})")
gemeinsam.passung_prozent = alt_prozent

print("[Stimmung]")
r = ca.get("/together/recommendations", params={"mit": B, "q": "Weltraum", "media_type": "any"}).json()
ids_ = [x["movie_id"] for x in r["results"]]
pruefe(set(ids_) <= {M8, M10, S1} and ids_, f"Weltraum: nur M8/M10/S1 ({[x['name'] for x in r['results']]})")
r = ca.get("/together/recommendations", params={"mit": B, "q": "Drachen"}).json()
pruefe(X not in [x["movie_id"] for x in r["results"]], "Drachen: Drachenfeuer (fuer Ben gesperrt) fehlt")
r = ca.get("/together/recommendations", params={"mit": B, "q": "ungarischer Stummfilm ueber Traktoren"}).json()
# Seit dem Rueckfall (Testbericht 14.10.): statt einer leeren Liste die
# naechsten Titel, ehrlich als ungefaehr gekennzeichnet. Unsinn laesst sich
# ueber die Schwelle ohnehin nicht trennen (er erreicht 0,459, "Lustiges" 0,439).
pruefe(any("Nichts trifft" in h for h in r["hinweise"]),
       f"Unsinn: ungefaehre Vorschlaege mit ehrlichem Hinweis ({r['hinweise']})")

print("[Ohne Profil, Schwellen]")
r = ca.get("/together/recommendations", params={"mit": C}).json()
pruefe(r["results"] and any("Carl" in h for h in r["hinweise"]) and any("nach dir" in h for h in r["hinweise"]),
       f"Carl ohne Profil: Hinweis, Vorschlaege nach A ({r['hinweise']})")
pruefe(all(next(p for p in x["personen"] if p["name"] == "Carl")["prozent"] is None for x in r["results"]),
       "Carl: kein Prozentwert")
r = cc.get("/together/recommendations", params={"mit": B}).json()
pruefe(any("dich" in h and "nach Ben" in h for h in r["hinweise"]), f"aus Carls Sicht: 'dich', 'nach Ben' ({r['hinweise']})")
cc.put("/together/freigabe", json={"an": True})
with get_session() as s:
    for uid in weitere[:2]:
        s.get(User, uid).gemeinsam = True
    s.commit()
r = gemeinsam.vorschlaege(weitere[0], [weitere[1]])
pruefe(not r["results"] and "genug geschaut" in r["hinweise"][0], "niemand mit Profil: leer mit Hinweis")

alt_prozent = gemeinsam.passung_prozent
gemeinsam.passung_prozent = lambda sim: int(round(sim * 100))
g = gemeinsam.gruppe_laden(A, [B])
alle_filme = [M1, M7, M8, M10]
g.personen[0].sims = {m: 0.9 for m in alle_filme} | {S1: 0.9}
g.personen[1].sims = {M1: 0.55, M7: 0.6, M8: 0.8, M10: 0.45, S1: 0.7}
r = gemeinsam.vorschlaege(A, gruppe=g, media_type=None, k=3)
pruefe(r["schwelle"] == 50 and {x["movie_id"] for x in r["results"]} == {M8, S1, M7} and not r["knapp"],
       f"k=3: Schwelle 50, die drei mit Ben >= 50 ({r['schwelle']}, {[x['name'] for x in r['results']]})")
r = gemeinsam.vorschlaege(A, gruppe=g, media_type=None, k=5)
pruefe(r["schwelle"] == 35 and len(r["results"]) == 5 and not r["knapp"], f"k=5: Schwelle 35 ({r['schwelle']})")
g.personen[1].sims = {m: 0.1 for m in alle_filme} | {S1: 0.15}
r = gemeinsam.vorschlaege(A, gruppe=g, media_type=None, k=3)
pruefe(r["schwelle"] == 0 and r["knapp"] and any("wenig" in h for h in r["hinweise"]),
       f"kaum Ueberschneidung: Schwelle 0 und ehrlicher Hinweis ({r['hinweise']})")
pruefe(gemeinsam._auswahl([{"schwaechster": 60}, {"schwaechster": 10}], 1) == (50, [{"schwaechster": 60}]),
       "_auswahl: hoechste Stufe mit genug Titeln")
gemeinsam.passung_prozent = alt_prozent

# ---------------------------------------------------------------------------
print("[Chat: Einzelprompt unveraendert]")
# Bis 1.2.0 wurde der Einzelprompt gegen den Quelltext von 1.1.0 verglichen
# (ein zweiter Backend-Ordner, den es in einer frischen Kopie des Repositorys
# nicht gibt). Seither wurde er zweimal gewollt geaendert. Jetzt gilt: Die
# Vorlage ist durch b3_test.py an tests/referenz/systemprompt_de.txt
# festgenagelt, und der Prompt einer Person ist genau diese Vorlage, gefuellt
# mit ihren Daten - ohne Gruppenblock, mit den Spalten des Einzelchats.
pruefe(REFERENZ.is_file(), "Referenz des Systemprompts vorhanden (b3_test.py)")
platzhalter = ("profile", "recent", "query", "candidates", "episodes_block", "catalog_block")
marken = {k: f"@@{k.upper()}@@" for k in platzhalter}


def einzelprompt_muster(sprache):
    vorlage = chat_engine.SYSTEM_TEMPLATE.format(
        sprachzeile=chat_engine._SPRACHZEILE[sprache], gruppe_block="",
        spalten=chat_engine._SPALTEN_EINZELN, **marken)
    muster = re.escape(vorlage)
    for marke in marken.values():
        muster = muster.replace(re.escape(marke), "(.*?)")
    return re.compile(muster + re.escape(texte.antwortsprache(sprache)), re.S)


for frage in ("Was soll ich heute schauen?", "Welche Filme mit Drachen habe ich?",
              "Welche Folge spielt im Weltraum?", "Würdest du mir Drachenfeuer empfehlen?"):
    for uid in (A, B):
        for sprache in ("de", "en"):
            neu = chat_engine._build_system_prompt(uid, frage, sprache)
            pruefe(einzelprompt_muster(sprache).fullmatch(neu) is not None
                   and "GEMEINSAM SCHAUEN:" not in neu,
                   f"Einzelprompt = Vorlage mit Daten der Person, ohne Gruppenblock: user={uid} {sprache} {frage!r}")

print("[Chat: Gruppenprompt]")
frage = "Was sollen Ben und ich heute schauen? Und was ist mit Drachenfeuer?"
p = chat_engine._build_system_prompt(A, frage, "de", mit=[B])
pruefe("GEMEINSAM SCHAUEN:" in p and "zusammen mit: Ben." in p and "Passung je Person" in p,
       "Gruppenblock und Spalten")
pruefe("Passt euch allen am besten:" in p and "| Sternenkrieger |" in p, "Gruppen-Auswahl mit Sternenkrieger")
gesperrt_zeilen = [z for z in p.splitlines()
                   if z.startswith(("Film | Drachenfeuer", "Serie | Drachenland")) or "Der erste Drache" in z]
pruefe(not gesperrt_zeilen, f"nichts, was Ben nicht sehen darf (auch nicht im Katalog) ({gesperrt_zeilen[:2]})")
solo_a = chat_engine._build_system_prompt(A, frage, "de")
pruefe("Film | Drachenfeuer" in solo_a, "Gegenprobe: A allein hat Drachenfeuer im Katalog")
pruefe(profile_summary_text(build_profile(B)) not in p and "Herzklopfen (2,0)" not in p,
       "weder Bens Profiltext noch Bens Verriss im Prompt")
pruefe("Schlecht bewertet: Tatort Hafen (2,0)" in p, "eigener Verriss bleibt")
block = p.split("GESCHMACK DER ANDEREN (grob):", 1)[1].split("<bibliothek>", 1)[0]
pruefe("- Ben: Lieblings-Genres: Science Fiction" in block and "Tierpark" not in block
       and "Herzklopfen" not in block, f"Bens Geschmack nur grob ({block.strip()!r})")
zeile = next((z for z in p.splitlines() if z.startswith("Film | Tierpark")), "")
pruefe(not zeile or "| Ben |" in zeile, f"falls Tierpark gezeigt: 'Kennt schon: Ben' ({zeile[:120]})")
katalog = p.rsplit("<katalog>\nKOMPLETTE Sammlung", 1)[1].split("</katalog>", 1)[0] if "<katalog>\nKOMPLETTE" in p else ""
pruefe(katalog and "Ben" not in katalog, "Katalog ohne Angaben ueber Ben")
zeile = next((z for z in p.splitlines() if z.startswith("Film | Sternenkrieger")), "")
pruefe("du " in zeile and "Ben " in zeile and "| niemand |" in zeile, f"Zeile mit Passung je Person ({zeile[:160]})")
p_en = chat_engine._build_system_prompt(A, frage, "en", mit=[B])
pruefe("ENGLISCH" in p_en and "GEMEINSAM SCHAUEN:" in p_en, "englische Antwortsprache im Gruppenprompt")
p_ep = chat_engine._build_system_prompt(A, "Welche Folge mit einem Drachen?", "de", mit=[B])
pruefe("Der erste Drache" not in p_ep, "Folgen: nur von Serien, die alle sehen duerfen")

print("[Chat: /chat mit Gruppe]")
mitgeschnitten = {}


def falscher_strom(messages, **kw):
    mitgeschnitten["system"] = messages[0]["content"]
    mitgeschnitten["aufgabe"] = kw.get("aufgabe")
    yield "Nehmt Sternenkrieger."


llm_client.is_available = lambda: True
llm_client.active_model = lambda: "testmodell"
llm_client.stream = falscher_strom
r = ca.post("/chat", json={"message": "Was schauen wir?", "mit": [D]})
pruefe(r.status_code == 400 and "nicht (mehr) mit" in r.json()["detail"], "Dora nicht freigegeben: 400 vor dem Start")
r = ca.post("/chat", json={"message": "Was schauen wir?", "mit": [B]})
pruefe(r.status_code == 200 and "Sternenkrieger" in r.text, "Gruppenchat antwortet")
pruefe("GEMEINSAM SCHAUEN:" in mitgeschnitten.get("system", "") and mitgeschnitten.get("aufgabe") == "chat_gruppe",
       f"Faden baut den Gruppenprompt, Aufgabe chat_gruppe ({mitgeschnitten.get('aufgabe')})")
r = ca.post("/chat", json={"message": "Was schauen ich?"})
pruefe(r.status_code == 200 and "GEMEINSAM" not in mitgeschnitten["system"] and mitgeschnitten["aufgabe"] == "chat",
       "ohne mit: Einzelchat")
# Abgeschaltet zwischen Pruefung und Faden
echt_pruefen = gemeinsam.pruefen
main_gemeinsam = sys.modules["gemeinsam"]
row = chat_engine.start_turn(A, "Was schauen wir?", "de", mit=[D])
import time  # noqa: E402
for _ in range(100):
    zeile = chat_engine._read_row(row)
    if zeile.status != "streaming":
        break
    time.sleep(0.05)
pruefe(zeile.status == "error" and "nicht (mehr) mit" in zeile.content, f"Faden meldet die Gruppe ({zeile.content!r})")

print("[KI-Begruendung]")
aufrufe = []


def falsch_complete(messages, **kw):
    aufrufe.append({"system": messages[0]["content"], "user": messages[1]["content"], **kw})
    return json.dumps({"begruendungen": [
        {"nr": 1, "titel": "Sternenkrieger", "satz": "Weltraumkrieg für euch beide, Ben mag Science Fiction."},
        {"nr": 2, "titel": "Falscher Titel", "satz": "Gehört zu nichts."},
        {"nr": 3, "titel": "Krimi im All", "satz": "- 1. Eine Liste statt eines Satzes"},
    ]})


llm_client.complete = falsch_complete
r = ca.post("/together/explain", json={"mit": [B], "ids": [M8, M1, M10, X]}).json()
pruefe(r["ki"] and r["begruendungen"] == {M8: "Weltraumkrieg für euch beide, Ben mag Science Fiction."},
       f"Zuordnung ueber Nummer und Titel, Liste verworfen ({r})")
pruefe(len(aufrufe) == 1 and "Drachenfeuer" not in aufrufe[0]["user"] and aufrufe[0]["aufgabe"] == "gemeinsam",
       "fremde ID (fuer Ben gesperrt) nicht im Prompt, Aufgabe gemeinsam")
pruefe("Ben: Lieblings-Genres: Science Fiction" in aufrufe[0]["user"] and "Tierpark" not in aufrufe[0]["user"]
       and "%" not in aufrufe[0]["user"], "Prompt: Bens Geschmack grob, keine Prozentzahlen")
r2 = ca.post("/together/explain", json={"mit": [B], "ids": [M8, M1, M10, X]}).json()
pruefe(r2 == r and len(aufrufe) == 1, "zweiter Aufruf aus dem Zwischenspeicher")
llm_client.complete = lambda messages, **kw: "kein JSON"
r3 = ca.post("/together/explain", json={"mit": [B], "ids": [M7]}).json()
pruefe(r3 == {"begruendungen": {}, "ki": False}, "unbrauchbare Antwort: ki falsch")
llm_client.is_available = lambda: False
r4 = ca.post("/together/explain", json={"mit": [B], "ids": [M1]}).json()
pruefe(r4 == {"begruendungen": {}, "ki": False}, "ohne Sprachmodell: ki falsch")
with get_session() as s:
    protokoll = s.exec(select(LlmAufruf).where(LlmAufruf.aufgabe == "gemeinsam")).all()
pruefe(any(z.rolle == "auswertung" for z in protokoll), "Auswertung im KI-Protokoll")
with get_session() as s:
    vorher = [c.key for c in s.exec(select(RecommendationCache)).all() if c.key.startswith("gemeinsam:")]
cb.put("/together/freigabe", json={"an": False})
with get_session() as s:
    nachher = [c.key for c in s.exec(select(RecommendationCache)).all() if c.key.startswith("gemeinsam:")]
pruefe(vorher and not nachher, f"Ben steigt aus: seine Begruendungen geloescht ({vorher} -> {nachher})")
r = ca.get("/together/recommendations", params={"mit": B})
pruefe(r.status_code == 400, "danach ist Ben nicht mehr auswaehlbar")
pruefe([p["name"] for p in ca.get("/together/status").json()["personen"]] == ["Carl"] + [f"Fred{i}" for i in range(6)],
       "Liste ohne Ben")

print()
if fehler:
    print(f"{len(fehler)} FEHLER")
    for f in fehler:
        print("  -", f)
    sys.exit(1)
print("alles ok")
