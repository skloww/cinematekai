"""Test der Sichtbarkeit je Jellyfin-Konto (1.0.1) - echtes Backend, echtes chromadb.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_sichtbarkeit.py

Eigener Datenordner per CINEMATEKAI_DATA. Jellyfin ist ueber httpx.MockTransport
nachgestellt (kein echter Netzaufruf), die Einbettung durch Stichwort-Vektoren
ersetzt, ein Sprachmodell gibt es nicht. Ablauf:

  * Migration 006 idempotent, auch auf einer "alten" Datenbank ohne die Tabellen
  * Sync: Bibliothek + Auffrischen, Watch-State, Serien-Fortschritt fuellen die
    Mengen; Filme und Serien getrennt
  * Konto B darf Film X und Serie S2 (samt Folge) nicht sehen: X/S2 erscheinen
    fuer B nirgends (Tagesauswahl, Zwischenspeicher, Stimmungssuche, Quiz,
    Aehnliche, Serie der Woche, Listen, Suche, Facetten, Reihen, Merkliste,
    Weiterschauen, Detail 404, Bild 404, Trailer 404, Favorit/Bewertung 404,
    Chat-Prompt samt Katalog und Folgen, Kurator-Prompt) - fuer A schon
  * Konto C ohne gespeicherte Menge: sieht nichts (seit 1.2.0, "Lieber kurz nichts
    als kurz zu viel"), bis der Abgleich mit Jellyfin gelungen ist
  * Konto D sieht alles (volle gespeicherte Menge): bei D wird nichts verborgen
  * Menge einmal je Anfrage geladen
  * Entzug beim naechsten Sync, vorberechnete Chat-Antworten verworfen; neuer
    Titel per Auffrischen sofort sichtbar; Nutzer entfernen raeumt auf
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

# Nur fuer die Gegenprobe gegen einen anderen Stand des Backends umstellbar.
BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[2] / "backend")
ordner = Path(tempfile.mkdtemp(prefix="cinematekai-sicht-"))
os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")
os.environ["CINEMATEKAI_CONFIG"] = str(ordner / "gibt-es-nicht.yaml")
os.environ["ANONYMIZED_TELEMETRY"] = "False"
sys.path.insert(0, str(BACKEND))

fehler: list[str] = []


def pruefe(ok, text):
    print(("  ok    " if ok else "  FEHLER ") + text)
    if not ok:
        fehler.append(text)


# ---------------------------------------------------------------------------
# IDs und Katalog
# ---------------------------------------------------------------------------
JF_HOST = "jf-intern.example"
JF_URL = f"http://{JF_HOST}:8096"
BIB = "0b" * 16                       # Bibliothekskonto (Admin)
JA, JB, JC, JD = "a0" * 16, "b0" * 16, "c0" * 16, "d0" * 16
X = "1d" * 16                         # fuer B gesperrt (z. B. FSK 16 / gesperrte Bibliothek)
M1, M2, M3, M4, M5, M6 = ("11" * 16, "12" * 16, "13" * 16, "14" * 16, "15" * 16, "16" * 16)
N = "17" * 16                         # kommt spaeter neu dazu
S1, S2 = "51" * 16, "52" * 16         # S2 fuer B gesperrt
E1, E2 = "e1" * 16, "e2" * 16         # Folgen von S1 bzw. S2
COL = "c1" * 16
UNBEKANNT = "99" * 16
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
X_STRICHE = f"{X[:8]}-{X[8:12]}-{X[12:16]}-{X[16:20]}-{X[20:]}"


def film(fid, name, jahr, minuten, genres, inhalt, tag, freigabe="FSK-12"):
    return {"Id": fid, "Name": name, "ProductionYear": jahr, "RunTimeTicks": minuten * 600_000_000,
            "Genres": genres, "Overview": inhalt, "OfficialRating": freigabe, "CommunityRating": 7.2,
            "DateCreated": f"2026-01-{tag:02d}T00:00:00Z", "People": [], "Type": "Movie", "UserData": {}}


FILME = {f["Id"]: f for f in (
    film(X, "Drachenfeuer", 2001, 90, ["Fantasy", "Abenteuer"], "Ein Drache bedroht das Dorf.", 7, "FSK-16"),
    film(M1, "Drachenzaehmen", 2010, 95, ["Animation"], "Ein Junge freundet sich mit einem Drachen an.", 1),
    film(M2, "Sternenstaub", 1990, 120, ["Science Fiction"], "Reise durch den Weltraum.", 2),
    film(M3, "Herzklopfen", 1985, 100, ["Liebesfilm"], "Eine Liebe in Paris.", 3),
    film(M4, "Tatort Hafen", 2015, 85, ["Krimi"], "Ein Krimi am Hafen.", 4),
    film(M5, "Tierpark", 1975, 80, ["Familie"], "Lustige Tiere im Zoo.", 5),
    film(M6, "Weltraumfahrer", 2020, 110, ["Science Fiction"], "Astronauten im Weltraum.", 6),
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
NAMEN_VERBORGEN = ("Drachenfeuer", "Drachenland", "Der erste Drache")


class Jellyfin:
    """Antwortet auf die Routen, die Sync, Bild-Proxy, Trailer und Favorit
    benutzen; wendet je ?userId= die Sperren an wie das echte Jellyfin."""

    def __init__(self):
        self.anfragen = []
        self.sperren = {JB: set(GESPERRT_B)}
        self.kaputt_fuer: set[str] = set()

    def __call__(self, request):
        import httpx
        self.anfragen.append(request)
        if request.url.host != JF_HOST:
            return httpx.Response(404, request=request)
        pfad, p = request.url.path, request.url.params
        if request.method == "GET" and pfad == "/Items":
            nutzer = p.get("userId") or ""
            if nutzer in self.kaputt_fuer:
                return httpx.Response(500, request=request, content=b"kaputt")
            gesperrt = self.sperren.get(nutzer, set())
            if p.get("ParentId") == COL:
                items = [{"Id": i, "Type": "Movie"} for i in (X, M1)]
            elif p.get("IncludeItemTypes") == "BoxSet":
                items = [{"Id": COL, "Name": "Drachen-Saga", "Overview": ""}]
            elif p.get("IncludeItemTypes") == "Movie":
                items = [dict(f) for i, f in FILME.items() if i not in gesperrt]
            elif p.get("IncludeItemTypes") == "Series":
                items = [dict(x) for i, x in SERIEN.items() if i not in gesperrt]
            else:
                items = []
            return httpx.Response(200, request=request, json={"Items": items})
        if request.method == "GET" and pfad == "/Shows/NextUp":
            return httpx.Response(200, request=request, json={"Items": []})
        if request.method == "GET" and pfad.startswith("/Shows/") and pfad.endswith("/Episodes"):
            sid = pfad.split("/")[2]
            return httpx.Response(200, request=request, json={"Items": FOLGEN.get(sid, [])})
        if request.method == "GET" and pfad.startswith("/Items/") and "/Images/" in pfad:
            return httpx.Response(200, request=request, content=PNG, headers={"content-type": "image/png"})
        return httpx.Response(404, request=request)

    def zaehler(self):
        return len(self.anfragen)


def jellyfin_nachstellen() -> Jellyfin:
    import httpx
    import starlette.testclient  # noqa: F401  (TestClient behaelt seinen Transport)
    jf = Jellyfin()
    original = httpx.Client

    class Client(original):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(jf)
            super().__init__(*a, **kw)

    httpx.Client = Client
    return jf


WOERTER = ("drache", "weltraum", "liebe", "krimi", "tier")


def vektor(text, abschnitt=None):
    """Stichwort-Vektor: je Stichwort eine starke Achse, dazu wenig Rauschen.
    So trifft "Drachen" alle Drachen-Titel deutlich und den Rest kaum."""
    t = (text or "").lower()
    h = hashlib.sha256((text or "").encode()).digest()
    return [1.0 if w in t else 0.0 for w in WOERTER] + [b / 255.0 * 0.05 + 0.01 for b in h[:8]]


# ---------------------------------------------------------------------------
# Aufbau
# ---------------------------------------------------------------------------
import database  # noqa: E402
from database import (init_db, get_session, User, Movie, Series, Episode, WatchState,  # noqa: E402
                      SeriesProgress, Watchlist, ChatPreload, RecommendationCache,
                      SichtbarerTitel, SichtbarkeitStand)
from sqlalchemy import text  # noqa: E402
from sqlmodel import select  # noqa: E402

init_db()
import migrations  # noqa: E402

print("[Migration 006]")
erst = migrations.run_migrations()
pruefe(any(z.startswith("006") for z in erst["applied"]), f"erster Lauf wendet 006 an ({erst['count']} Migrationen)")
pruefe(migrations.run_migrations()["count"] == 0, "zweiter Lauf: nichts zu tun")
# Stand einer 1.0.0-Datenbank nachstellen: Version 6 fehlt, die Tabellen auch.
with database._engine.begin() as conn:
    conn.execute(text("DROP TABLE sichtbarertitel"))
    conn.execute(text("DROP TABLE sichtbarkeitstand"))
    conn.execute(text("DELETE FROM schema_migration WHERE version = 6"))
lauf = migrations.run_migrations()
pruefe(lauf["count"] == 1 and "angelegt" in lauf["applied"][0], f"alte Datenbank: Tabellen angelegt ({lauf['applied']})")
with database._engine.begin() as conn:
    tabellen = {r[0] for r in conn.execute(text("select name from sqlite_master where type='table'"))}
    pk = [r[1] for r in conn.execute(text('PRAGMA table_info("sichtbarertitel")')) if r[5]]
    pruefe(migrations._m006_sichtbarkeit(conn) == "bereits vorhanden", "006 direkt erneut: bereits vorhanden")
pruefe({"sichtbarertitel", "sichtbarkeitstand"} <= tabellen, "beide Tabellen vorhanden")
pruefe(pk == ["user_id", "item_id", "media_type"], f"Primaerschluessel {pk}")
pruefe(migrations.run_migrations()["count"] == 0, "danach wieder nichts zu tun")

import settings  # noqa: E402
settings.speichern("jellyfin", {"url": JF_URL, "api_key": "jfkey0123456789abcdef0123456789ab", "user_id": BIB})
settings.speichern("embedding", {"provider": "ollama", "url": "http://ollama.invalid:11434", "model": "bge-m3"})

jf = jellyfin_nachstellen()
from starlette.testclient import TestClient  # noqa: E402
import anbieter  # noqa: E402
import llm_client  # noqa: E402
anbieter.einbetten = vektor
anbieter.einbettung_verfuegbar = lambda: True
llm_client.grosser_kontext = lambda: True       # Chat mit Katalog-Block
llm_client.is_available = lambda: False         # kein Sprachmodell

import main  # noqa: E402
import auth  # noqa: E402
import chat_engine  # noqa: E402
import curator  # noqa: E402
import embeddings  # noqa: E402
import recommendations as R  # noqa: E402
import sichtbarkeit  # noqa: E402
import sync  # noqa: E402
from user_profile import build_profile  # noqa: E402

R._curate_in_background = lambda *a, **k: None  # kein Kurator-Faden


def nutzer(jf_id, name, admin=False):
    with get_session() as s:
        u = User(jellyfin_user_id=jf_id, jellyfin_username=name, display_name=name, is_admin=admin)
        s.add(u)
        s.commit()
        s.refresh(u)
        return u.id


def client(uid):
    c = TestClient(main.app)
    c.cookies.set(auth.COOKIE_NAME, auth.sitzung_anlegen(uid))
    return c


def stand(uid):
    with get_session() as s:
        return {st.media_type: st.anzahl for st in s.exec(
            select(SichtbarkeitStand).where(SichtbarkeitStand.user_id == uid)).all()}


def ids(items, feld="id"):
    return [it.get(feld) for it in items]


A = nutzer(JA, "anna", admin=True)
B = nutzer(JB, "ben")
D = nutzer(JD, "dora")

print("[Sync: Bibliothek + Auffrischen]")
erg = sync.sync_library()
pruefe(erg["total"] == 7 and erg.get("sichtbarkeit") == {"ok": 3, "fehler": 0},
       f"Bibliothek 7 Filme, Mengen fuer 3 Konten aufgefrischt ({erg.get('sichtbarkeit')})")
erg = sync.sync_series_library()
pruefe(erg["total"] == 2 and erg.get("sichtbarkeit") == {"ok": 3, "fehler": 0},
       f"Serien 2, aufgefrischt ({erg.get('sichtbarkeit')})")
sync.sync_all_episodes()
abfrage = [a for a in jf.anfragen if a.url.path == "/Items" and a.url.params.get("userId") == JB
           and a.url.params.get("IncludeItemTypes") == "Movie"]
pruefe(bool(abfrage) and abfrage[-1].url.params.get("Recursive") == "true",
       "fetch_sichtbare_ids fragt /Items?userId=<Konto>&IncludeItemTypes=Movie&Recursive=true")
pruefe(stand(A) == {"movie": 7, "series": 2} and stand(B) == {"movie": 6, "series": 1},
       f"Mengen A {stand(A)}, B {stand(B)}")

print("[Sync je Nutzer, Filme und Serien getrennt]")
with get_session() as s:
    sichtbarkeit.entfernen(s, B)
    s.commit()
sb0 = sichtbarkeit.laden(B)
pruefe(sb0.aktiv and sb0.ausstehend and not sb0.film(M1) and not sb0.serie(S1),
       "nach entfernen: nichts sichtbar, Abgleich steht aus (kein Filter-frei mehr)")
sync.sync_watch_state(B)
sb = sichtbarkeit.laden(B)
pruefe(stand(B) == {"movie": 6} and sb.filme is not None and sb.serien == frozenset(),
       f"sync_watch_state speichert nur die Filme ({stand(B)})")
pruefe(not sb.film(X) and sb.film(M1) and not sb.serie(S2) and not sb.serie(S1) and sb.ausstehend,
       "X verborgen; Serien bleiben ganz verborgen, bis der Serien-Abgleich gelingt")
sync.sync_series_progress(B)
sb = sichtbarkeit.laden(B)
pruefe(stand(B) == {"movie": 6, "series": 1} and not sb.serie(S2) and sb.serie(S1),
       f"sync_series_progress speichert die Serien ({stand(B)})")
with get_session() as s:
    zeilen = {r for r in s.exec(select(SichtbarerTitel.item_id).where(SichtbarerTitel.user_id == B)).all()}
pruefe(X not in zeilen and S2 not in zeilen and M1 in zeilen and S1 in zeilen, "Zeilen fuer B ohne X/S2")
pruefe(sichtbarkeit.speichern(B, "movie", [f for f in FILME if f != X])["neu"] == 0,
       "unveraenderter Abgleich schreibt nichts neu")
for uid in (A, D):
    sync.sync_watch_state(uid)
    sync.sync_series_progress(uid)

C = nutzer(JC, "carl")    # spaeter angelegt, nie abgeglichen = Stand direkt nach dem Update
sc = sichtbarkeit.laden(C)
pruefe(stand(C) == {} and sc.aktiv and sc.ausstehend and not sc.film(X) and not sc.film(M1) and not sc.serie(S1),
       "C ohne gespeicherte Menge: sieht nichts, Abgleich steht aus")

print("[Einbetten]")
with get_session() as s:
    filme_db = s.exec(select(Movie)).all()
    serien_db = s.exec(select(Series)).all()
    folgen_db = s.exec(select(Episode)).all()
    namen = {x.id: x.name for x in serien_db}
ok = (all(embeddings.embed_movie(m) for m in filme_db) and all(embeddings.embed_series(x) for x in serien_db)
      and all(embeddings.embed_episode(e, namen[e.series_id]) for e in folgen_db))
pruefe(ok and len(folgen_db) == 2, f"{len(filme_db)} Filme, {len(serien_db)} Serien, {len(folgen_db)} Folgen eingebettet")

# Nutzerdaten erst nach den Syncs anlegen (die schreiben WatchState/SeriesProgress neu).
# B hatte X frueher als Favorit und angefangen, S2 lief, beides vor dem Entzug.
jetzt = datetime.utcnow()


def ws(uid, mid, **felder):
    with get_session() as s:
        w = s.get(WatchState, (uid, mid)) or WatchState(user_id=uid, movie_id=mid)
        for k, v in felder.items():
            setattr(w, k, v)
        s.add(w)
        s.commit()


def sp(uid, sid, **felder):
    with get_session() as s:
        p = s.get(SeriesProgress, (uid, sid)) or SeriesProgress(user_id=uid, series_id=sid)
        for k, v in felder.items():
            setattr(p, k, v)
        s.add(p)
        s.commit()


ws(B, X, is_favorite=True, user_rating=2.0, playback_position_ticks=10 ** 10, runtime_ticks=5 * 10 ** 10,
   last_played=jetzt - timedelta(days=1))
ws(B, M3, playback_position_ticks=10 ** 10, runtime_ticks=6 * 10 ** 10, last_played=jetzt - timedelta(days=2))
ws(B, M1, played=True, last_played=jetzt - timedelta(days=40))
ws(A, M1, played=True, last_played=jetzt - timedelta(days=40))
sp(B, S2, state="watching", episodes_watched=1, total_episodes=1, last_played=jetzt)
sp(B, S1, state="watching", episodes_watched=1, total_episodes=3, last_played=jetzt)
sp(A, S2, state="abandoned", episodes_watched=1, total_episodes=5, last_played=jetzt - timedelta(days=200))
with get_session() as s:
    for uid in (A, B):
        for iid, art in ((X, "movie"), (M2, "movie"), (S2, "series")):
            s.add(Watchlist(user_id=uid, item_id=iid, media_type=art))
    s.commit()

ca, cb, cc, cd = client(A), client(B), client(C), client(D)

# ---------------------------------------------------------------------------
print("[Sicht und darf_sehen]")
pruefe(not sichtbarkeit.laden(None).aktiv, "ohne Person: kein Filter")
pruefe(sichtbarkeit.laden(C).aktiv and {X, S2, M1, S1} <= sichtbarkeit.laden(C).verborgen(),
       "ohne gespeicherte Menge: alles verborgen (fail-closed)")
sb = sichtbarkeit.laden(B)
pruefe(sb.verborgen() == {X, S2} and sb.verborgen(folgen=True) == {X, S2, E2},
       f"verborgen() fuer B: {sorted(sb.verborgen(folgen=True))}")
pruefe(not sb.eintrag({"movie_id": E2, "media_type": "episode", "series_id": S2})
       and sb.eintrag({"movie_id": E1, "media_type": "episode", "series_id": S1}), "Folgen erben die Serie")
pruefe(sichtbarkeit.laden(D).verborgen() == frozenset(), "D: nichts verborgen")
for iid, soll in ((X, False), (X_STRICHE, False), (X.upper(), False), (S2, False), (E2, False),
                  (M1, True), (S1, True), (E1, True), (UNBEKANNT, False)):
    pruefe(sichtbarkeit.darf_sehen(B, iid) is soll, f"darf_sehen(B, {iid[:12]}...) = {soll}")
pruefe(not any(sichtbarkeit.darf_sehen(C, i) for i in (X, S2, E2, M1, S1, E1, UNBEKANNT)),
       "darf_sehen(C, ...) immer falsch (ohne gespeicherte Menge sieht C nichts)")

print("[Listen, Suche, Facetten, Reihen]")
la, lb, lc = ca.get("/movies").json(), cb.get("/movies").json(), cc.get("/movies").json()
pruefe(X in ids(la["items"]) and la["total"] == 7, f"A: X in /movies, total {la['total']}")
pruefe(X not in ids(lb["items"]) and lb["total"] == 6 and len(lb["items"]) == 6, f"B: ohne X, total {lb['total']}")
pruefe(lc["items"] == [] and lc["total"] == 0, f"C (ohne Menge): Liste leer, total {lc['total']}")
neu_b = cb.get("/movies?sort=added&order=desc&limit=16").json()
pruefe(X not in ids(neu_b["items"]) and ids(neu_b["items"])[0] == M6, f"B: 'Zuletzt hinzugefuegt' ohne X ({ids(neu_b['items'])[:2]})")
pruefe(ids(ca.get("/movies?sort=added&order=desc&limit=16").json()["items"])[0] == X, "A: X zuletzt hinzugefuegt")
pruefe(cb.get("/movies?q=Drachenfeuer").json()["items"] == [] and len(ca.get("/movies?q=Drachenfeuer").json()["items"]) == 1,
       "Suche nach dem Titel: B nichts, A ein Treffer")
pruefe(len(cb.get("/movies?limit=3&offset=3").json()["items"]) == 3, "Seiten ueber die gefilterte Liste (limit/offset)")
sa, sb_ = ca.get("/series").json(), cb.get("/series").json()
pruefe(S2 in ids(sa["items"]) and S2 not in ids(sb_["items"]) and sb_["total"] == 1, f"/series: B ohne S2 (total {sb_['total']})")
fa = {g["name"] for g in ca.get("/facets").json()["genres"]}
fb = {g["name"] for g in cb.get("/facets").json()["genres"]}
pruefe("Fantasy" in fa and "Fantasy" not in fb, "Facetten: Genre nur von X faellt fuer B weg")
ka = {c["id"]: c["movie_count"] for c in ca.get("/collections").json()}
kb = {c["id"]: c["movie_count"] for c in cb.get("/collections").json()}
pruefe(ka.get(COL) == 2 and kb.get(COL) == 1, f"/collections zaehlt fuer B nur sichtbare Teile ({ka}, {kb})")
r = cb.get("/search/semantic?q=Drachen&k=3").json()["results"]
pruefe(len(r) == 3 and not {X, S2} & set(ids(r, "movie_id")), f"semantische Suche B: 3 Treffer ohne X/S2 ({ids(r, 'movie_id')})")
r = ca.get("/search/semantic?q=Drachen&k=3").json()["results"]
pruefe({X, S2} <= set(ids(r, "movie_id")), "semantische Suche A: X und S2 vorn")
ea = ids(ca.get("/search/episode?q=Drache").json()["results"])
eb = ids(cb.get("/search/episode?q=Drache").json()["results"])
pruefe(E2 in ea and E2 not in eb and E1 in eb, f"Folgensuche: B ohne Folge von S2 ({eb})")

print("[Detailseiten, Bild, Trailer, Favorit]")
for pfad in (f"/movies/{X}", f"/movies/{X}/detail", f"/series/{S2}", f"/series/{S2}/detail"):
    ra, rb, rc = ca.get(pfad), cb.get(pfad), cc.get(pfad)
    pruefe(ra.status_code == 200 and rb.status_code == 404 and rc.status_code == 404,
           f"{pfad.replace(X, 'X').replace(S2, 'S2')}: A {ra.status_code}, B {rb.status_code}, C {rc.status_code}")
pruefe(cb.get(f"/movies/{X}").json() == cb.get(f"/movies/{UNBEKANNT}").json(), "404 fuer B wie bei unbekannter ID")
n0 = jf.zaehler()
pruefe(cb.get(f"/series/{S2}/episodes").status_code == 404 and jf.zaehler() == n0,
       "Folgenliste von S2 fuer B: 404 ohne Jellyfin-Anfrage")
pruefe(ca.get(f"/series/{S2}/episodes").status_code == 200, "Folgenliste von S2 fuer A: 200")
teile_a = ids(ca.get(f"/movies/{M1}/detail").json()["collection"]["parts"])
detail_b = cb.get(f"/movies/{M1}/detail").json()
pruefe(X in teile_a and X not in ids(detail_b["collection"]["parts"])
       and detail_b["collection"]["movie_count"] == 1,
       f"Reihe auf der Detailseite: A {len(teile_a)} Teile, B ohne X")
for iid, name in ((X, "X"), (X_STRICHE, "X mit Bindestrichen"), (X.upper(), "X gross"), (S2, "S2"), (E2, "Folge von S2"),
                  (UNBEKANNT, "unbekannte ID")):
    n0 = jf.zaehler()
    r = cb.get(f"/image/{iid}?type=Backdrop")
    pruefe(r.status_code == 404 and jf.zaehler() == n0 and r.json().get("detail") == "image not available",
           f"Bild {name} fuer B: 404 ohne Jellyfin-Anfrage")
for iid, name in ((M1, "M1"), (S1, "S1"), (E1, "Folge von S1")):
    pruefe(cb.get(f"/image/{iid}").status_code == 200, f"Bild {name} fuer B: 200")
n0 = jf.zaehler()
pruefe(ca.get(f"/image/{X}").status_code == 200, "Bild X fuer A: 200")
n0 = jf.zaehler()
pruefe(cc.get(f"/image/{X}").status_code == 404 and cc.get(f"/image/{M1}").status_code == 404
       and cc.get(f"/image/{UNBEKANNT}").status_code == 404 and jf.zaehler() == n0,
       "Bild fuer C (ohne Menge): 404 ohne Jellyfin-Anfrage")
n0 = jf.zaehler()
r = cb.get(f"/items/{X}/trailer")
pruefe(r.status_code == 404 and jf.zaehler() == n0, "Trailer X fuer B: 404 ohne Jellyfin-Anfrage")
n0 = jf.zaehler()
ca.get(f"/items/{X}/trailer")
pruefe(jf.zaehler() > n0, "Trailer X fuer A: Jellyfin wird gefragt")
for pfad, body in ((f"/movies/{X}/favorite", {"favorite": True}), (f"/movies/{X}/rating", {"rating": 8}),
                   (f"/series/{S2}/favorite", {"favorite": True})):
    n0 = jf.zaehler()
    rb, ra = cb.post(pfad, json=body), ca.post(pfad, json=body)
    pruefe(rb.status_code == 404 and ra.status_code == 200,
           f"{pfad.replace(X, 'X').replace(S2, 'S2')}: B {rb.status_code} (A {ra.status_code})")
with get_session() as s:
    w = s.get(WatchState, (B, X))
pruefe(w.user_rating == 2.0, "B: Bewertung an X unveraendert")
# A's Herz und Sterne wieder weg, sonst zaehlen X und S2 unten fuer A als gesehen.
ca.post(f"/movies/{X}/favorite", json={"favorite": False})
ca.post(f"/movies/{X}/rating", json={"rating": None})
ca.post(f"/series/{S2}/favorite", json={"favorite": False})
pruefe(not {X, S2} & build_profile(A)["seen_ids"], "A: X und S2 wieder ungesehen")

print("[Merkliste, Weiterschauen, Weiter oder weg]")
wa = ids(ca.get("/watchlist").json()["items"], "movie_id")
wb = ids(cb.get("/watchlist").json()["items"], "movie_id")
pruefe(set(wa) == {X, M2, S2} and wb == [M2], f"Merkliste: A {len(wa)}, B nur M2 ({wb})")
with get_session() as s:
    pruefe(s.get(Watchlist, (B, X)) is not None, "Merkliste-Eintrag von B bleibt gespeichert")
cw_b = cb.get("/home/continue-watching").json()["items"]
cw_a = ca.get("/home/continue-watching").json()["items"]
pruefe(not {X, S2} & set(ids(cw_b)) and M3 in ids(cw_b) and S1 in ids(cw_b),
       f"Weiterschauen B: ohne X/S2, mit M3/S1 ({[(i['type'], i['id'][:4]) for i in cw_b]})")
pruefe(not any(i["type"] == "collection" for i in cw_b), "B: keine Reihe (nur ein sichtbarer Teil)")
pruefe(any(i["type"] == "collection" and i["id"] == X for i in cw_a), "A: Reihe schlaegt X als naechsten Teil vor")
pruefe(cb.get("/home/continue-or-quit").json()["items"] == [], "Weiter oder weg: B ohne S2")
sp(B, S2, state="abandoned", episodes_watched=1)
pruefe(cb.get("/home/continue-or-quit").json()["items"] == []
       and S2 in ids(ca.get("/home/continue-or-quit").json()["items"]), "auch als 'abandoned' nicht fuer B, A schon")

print("[Empfehlungen: Tagesauswahl, Stimmung, Quiz, Aehnliche, Zeit, Woche]")
ladungen = []
original_aus_db = sichtbarkeit._aus_db


def zaehlend(uid):
    ladungen.append(uid)
    return original_aus_db(uid)


sichtbarkeit._aus_db = zaehlend


def einmal(text, fn):
    ladungen.clear()
    erg = fn()
    pruefe(ladungen.count(B) == 1, f"{text}: Menge einmal geladen ({len(ladungen)}x)")
    return erg


def tages_ids(p):
    out = [(p.get("film_of_day") or {}).get("movie_id")]
    out += ids(p.get("thematic") or [], "movie_id") + ids(p.get("exploration") or [], "movie_id")
    out += ids(p.get("ranking") or [], "movie_id")
    return {i for i in out if i}


tag_b = einmal("daily_for(B)", lambda: R.daily_for(B, use_cache=False))
pruefe(tag_b.get("film_of_day") and not {X, S2} & tages_ids(tag_b), f"Tagesauswahl B ohne X/S2 ({len(tages_ids(tag_b))} Titel)")
pool_a = ids(R.daily_candidates(A, build_profile(A), set()), "movie_id")
pool_b = ids(R.daily_candidates(B, build_profile(B), set()), "movie_id")
# Seit Paket 1 (24.11.2026) nur Filme im Tagespool: eine Serie als "Film des
# Tages" fuehrte auf /movie/<id> ins Leere. Die Sichtbarkeit bleibt geprueft
# (X nur fuer A); Serien duerfen fuer niemanden im Pool stehen.
pruefe(X in pool_a and X not in pool_b, "Kandidaten: A mit X, B ohne")
pruefe(set(pool_a) == {X, M2, M3, M4, M5, M6} and set(pool_b) == {M2, M3, M4, M5, M6},
       f"Kandidaten = alle sichtbaren, ungesehenen Filme, keine Serien (A {len(pool_a)}, B {len(pool_b)})")
for _ in range(5):
    p = R.daily_for(B, use_cache=False)
    pruefe(not {X, S2} & tages_ids(p), "Neuer Vorschlag (B): ohne X/S2")

heute = datetime.utcnow().strftime("%Y-%m-%d")
schluessel = R._daily_key(B, heute, "de")
x_eintrag = {"movie_id": X, "media_type": "movie", "name": "Drachenfeuer", "genres": ["Fantasy"]}
m4_eintrag = {"movie_id": M4, "media_type": "movie", "name": "Tatort Hafen", "genres": ["Krimi"]}
R._cache_put(schluessel, {"film_of_day": x_eintrag, "thematic": [m4_eintrag], "exploration": [], "reason": "alt",
                          "kuratiert": True, "curated": True, "ranking": [{"movie_id": X}, {"movie_id": M4}]})
p = R.daily_for(B, use_cache=True, sprache="de")
pruefe((p.get("film_of_day") or {}).get("movie_id") not in (X, None) and not {X, S2} & tages_ids(p),
       "Zwischenspeicher mit X als Film des Tages: neu gerechnet")
R._cache_put(schluessel, {"film_of_day": m4_eintrag, "thematic": [x_eintrag, m4_eintrag],
                          "exploration": [{"movie_id": S2, "media_type": "series"}], "reason": "alt",
                          "kuratiert": True, "curated": True, "ranking": [{"movie_id": X}, {"movie_id": M5}]})
p = R.daily_for(B, use_cache=True, sprache="de")
pruefe(p["film_of_day"]["movie_id"] == M4 and ids(p["thematic"], "movie_id") == [M4] and p["exploration"] == []
       and p["ranking"] == [{"movie_id": M5}], "Zwischenspeicher: Nebenreihen und Rangliste gefiltert ausgeliefert")
pruefe(R.explain_daily(B, "de").get("error") != "no_daily_recommendation", "explain_daily mit sichtbarem Film laeuft")
R._cache_put(schluessel, {"film_of_day": x_eintrag, "thematic": [], "exploration": []})
pruefe(R.explain_daily(B, "de") == {"ok": False, "error": "no_daily_recommendation"},
       "explain_daily: verborgener Film des Tages wird nicht begruendet")
R._cache_put(schluessel, {"film_of_day": m4_eintrag, "thematic": [], "exploration": [], "kuratiert": True,
                          "curated": True, "ranking": [{"movie_id": X}, {"movie_id": M5}], "shown_ids": [M4]})
p = R.daily_for(B, use_cache=False, sprache="de")
pruefe(p["film_of_day"]["movie_id"] == M5, f"'Neuer Vorschlag' ueberspringt X in der Rangliste ({p['film_of_day']['movie_id'][:4]})")

mood_a = ids(R.by_mood(A, "Drachen", k=12)["results"], "movie_id")
mood_b_roh = einmal("by_mood(B)", lambda: R.by_mood(B, "Drachen", k=12))
mood_b = ids(mood_b_roh["results"], "movie_id")
# Seit 1.3.0 zeigt die Stimmungssuche nur Ungesehenes; was B schon gesehen hat
# (M1), steht unter "bekannt". X und S2 duerfen auch dort nicht auftauchen.
bekannt_b = ids(mood_b_roh.get("bekannt") or [], "movie_id")
pruefe({X, S2} <= set(mood_a) and not {X, S2} & set(mood_b) and not {X, S2} & set(bekannt_b)
       and (M1 in mood_b or M1 in bekannt_b),
       f"Stimmungssuche: A {len(mood_a)} Treffer mit X/S2, B nur ohne ({len(mood_b)}, bekannt {len(bekannt_b)})")
mood_b_ep = ids(R.by_mood(B, "Drachen", k=12, media_type="any")["results"], "movie_id")
pruefe(not {X, S2, E2} & set(mood_b_ep) and E2 in ids(R.by_mood(A, "Drachen", k=12, media_type="any")["results"], "movie_id"),
       "Stimmungssuche mit Folgen: B ohne Folge von S2, A mit")
api_b = cb.get("/recommendations/mood?q=Drachen").json()["results"]
pruefe(not {X, S2} & set(ids(api_b, "movie_id")) and api_b, "/recommendations/mood fuer B ohne X/S2")
for antworten in ({"mood": "exciting"}, {"mood": "exciting", "genre": "Fantasy"}, {"familiarity": "unseen"},
                  {"media_type": "series"}):
    q = R.quiz_recommend(B, antworten, n=3)
    pruefe(not {X, S2} & set(ids(q["results"], "movie_id")), f"Quiz {antworten}: B ohne X/S2")
# Sichtbarkeit pruefen, nicht die Untergrenze (Paket 10): in der kleinen
# Testbibliothek laegen die Nachbarn sonst darunter und die Liste waere leer.
aehnlich_min, R.AEHNLICH_MIN = R.AEHNLICH_MIN, 0
sim_a = ca.get(f"/recommendations/similar/{M1}").json()
sim_b = cb.get(f"/recommendations/similar/{M1}").json()
R.AEHNLICH_MIN = aehnlich_min
pruefe(X in ids(sim_a["similar"], "movie_id"), "Aehnliche zu M1: A mit X")
pruefe(not {X, S2} & set(ids(sim_b["similar"] + sim_b["unseen_only"], "movie_id")) and sim_b["similar"],
       "Aehnliche zu M1: B ohne X/S2")
pruefe(cb.get(f"/recommendations/similar/{X}").json()["similar"] == [] and ca.get(f"/recommendations/similar/{X}").json()["similar"],
       "Aehnliche zu X: B leer, A nicht")
pruefe(cb.get(f"/movies/{X}/similar").json()["similar"] == []
       and X not in ids(cb.get(f"/movies/{M1}/similar?k=5").json()["similar"], "movie_id")
       and X in ids(ca.get(f"/movies/{M1}/similar?k=5").json()["similar"], "movie_id"), "/movies/{id}/similar gefiltert")
zeit_a = ids(ca.get("/recommendations/by-time?minutes=100&k=12").json()["results"], "movie_id")
zeit_b = cb.get("/recommendations/by-time?minutes=100&k=12").json()
pruefe(X in zeit_a and X not in ids(zeit_b["results"], "movie_id"), "Ich habe 100 Minuten: B ohne X, A mit")
wo_schl = "u:%d:weekly:%d-%02d" % ((B,) + tuple(datetime.utcnow().isocalendar()[:2]))
with get_session() as s:
    s.merge(RecommendationCache(key=wo_schl, payload_json=json.dumps(
        {"week": "x", "series": {"movie_id": S2, "name": "Drachenland", "genres": []}, "reason": "alt", "sprache": "de"})))
    s.commit()
w = einmal("weekly_series_pick(B)", lambda: R.weekly_series_pick(B, "de"))
pruefe((w.get("series") or {}).get("movie_id") == S1, "Serie der Woche: verborgene S2 im Zwischenspeicher ersetzt durch S1")
pruefe((cb.get("/recommendations/weekly-series").json().get("series") or {}).get("movie_id") == S1, "Serie der Woche ueber die API")

print("[Profil und Kurator]")
prof_b = build_profile(B)
pruefe("Drachenfeuer" not in json.dumps({k: v for k, v in prof_b.items() if k != "seen_ids"}, default=str)
       and X not in prof_b["seen_ids"], "Profil von B ohne den frueheren Favoriten X")
pruefe(prof_b["favorite_count"] == 0, "Favoritenzahl ohne X")
geschmack = curator._user_taste(B)
pruefe("Drachenfeuer" not in json.dumps(geschmack) and "Drachenland" not in json.dumps(geschmack),
       "Kurator-Geschmack von B ohne X/S2 (auch nicht als Verriss)")
pool = curator._candidate_pool(B, prof_b, set())
nachrichten, _, _ = curator._build_messages("Nutzer", geschmack, pool, [], 2.7, 32768, "de")
pruefe(X not in ids(pool, "movie_id") and "Drachenfeuer" not in nachrichten[1]["content"]
       and "Drachenzaehmen" in nachrichten[1]["content"], "Kurator-Prompt von B ohne X, mit sichtbaren Filmen")
pruefe(X in ids(curator._candidate_pool(A, build_profile(A), set()), "movie_id"), "Kurator-Pool von A mit X")

print("[Chat]")
frage = "Ist Drachenfeuer gut? Und welche Folge mit einem Drache?"
prompt_b = einmal("Chat-Prompt (B)", lambda: chat_engine._build_system_prompt(B, frage, "de"))
prompt_a = chat_engine._build_system_prompt(A, frage, "de")
prompt_c = chat_engine._build_system_prompt(C, frage, "de")
SICHTBARE_NAMEN = ("Drachenzaehmen", "Tatort Hafen", "Weltraum-Station")
pruefe(all(n in prompt_a for n in NAMEN_VERBORGEN), "Prompt A: X, S2 und deren Folge vorhanden")
# Der Prompt wiederholt die Frage der Person (sie nennt X). Das ist ihr eigener
# Text und kein Treffer aus der Bibliothek, darum vor der Pruefung herausnehmen.
ohne_frage = lambda p: p.replace(frage, "")
pruefe(not any(n in ohne_frage(prompt_b) for n in NAMEN_VERBORGEN),
       "Prompt B: weder Treffer, Katalog, Folgen noch Profil nennen X/S2")
pruefe(not any(n in ohne_frage(prompt_c) for n in NAMEN_VERBORGEN + SICHTBARE_NAMEN),
       "Prompt C (ohne Menge): kein Titel aus der Bibliothek")
katalog_b = prompt_b.split("<katalog>")[-1] if "<katalog>" in prompt_b else ""
pruefe(all(n in katalog_b for n in SICHTBARE_NAMEN),
       "Katalog von B listet die sichtbaren Titel")
kontext = cb.post("/chat/context", json={"message": "Drachen"}).json()
pruefe(kontext["candidates"] and not {X, S2} & set(ids(kontext["candidates"])), "/chat/context fuer B ohne X/S2")
pruefe(not any(n in str(chat_engine._schlecht_bewertete_titel(B)) for n in NAMEN_VERBORGEN),
       "Eigener Verriss X nicht im Prompt")

print("[Konto mit voller Menge: D sieht alles]")
# Gegenprobe zu B und C: Ein Konto, dem Jellyfin alles freigibt, bekommt nichts
# vorenthalten. (Bis 1.2.0 war der Massstab ein Konto ohne gespeicherte Menge,
# das keinen Filter hatte; das gibt es nicht mehr, siehe C oben.)
ld, sd_ = cd.get("/movies").json(), cd.get("/series").json()
pruefe(ld["total"] == 7 and X in ids(ld["items"]) and sd_["total"] == 2 and S2 in ids(sd_["items"]),
       f"D: alle 7 Filme und 2 Serien in den Listen ({ld['total']}, {sd_['total']})")
pruefe(sichtbarkeit.laden(D).verborgen(folgen=True) == frozenset(), "D: nichts verborgen")
for pfad in (f"/movies/{X}", f"/movies/{X}/detail", f"/series/{S2}", f"/series/{S2}/detail", f"/image/{X}"):
    pruefe(cd.get(pfad).status_code == 200, f"{pfad.replace(X, 'X').replace(S2, 'S2')} fuer D: 200")
fd = {g["name"] for g in cd.get("/facets").json()["genres"]}
kd = {c["id"]: c["movie_count"] for c in cd.get("/collections").json()}
pruefe("Fantasy" in fd and kd.get(COL) == 2, f"D: Genre und Reihe von X vollstaendig ({kd})")
pruefe(X in ids(R.daily_candidates(D, build_profile(D), set()), "movie_id"), "D: X unter den Tageskandidaten")
mood_d = ids(R.by_mood(D, "Drachen", k=12)["results"], "movie_id")
pruefe({X, S2} <= set(mood_d), "D: Stimmungssuche mit X und S2")
pruefe({X, S2} <= set(ids(cd.get("/search/semantic?q=Drachen&k=3").json()["results"], "movie_id")),
       "D: semantische Suche mit X und S2")
pruefe(all(n in chat_engine._build_system_prompt(D, frage, "de") for n in NAMEN_VERBORGEN),
       "D: Chat-Prompt kennt X, S2 und die Folge")
sichtbarkeit._aus_db = original_aus_db

print("[Entzug beim naechsten Sync, vorberechnete Chat-Antworten]")
with get_session() as s:
    for uid in (A, B):
        s.add(ChatPreload(user_id=uid, prompt_key="recent", prompt="Was zuletzt?", answer="Sternenstaub ..."))
    s.commit()
jf.sperren[JB].add(M2)
erg = sync.sync_watch_state(B)
sb = sichtbarkeit.laden(B)
pruefe(not sb.film(M2) and stand(B)["movie"] == 5, "M2 nach dem Sync fuer B verborgen")
pruefe(M2 not in ids(cb.get("/movies").json()["items"]) and cb.get(f"/movies/{M2}").status_code == 404
       and cb.get("/watchlist").json()["items"] == [], "M2 verschwindet aus Liste, Detail und Merkliste")
with get_session() as s:
    pre = {p.user_id for p in s.exec(select(ChatPreload)).all()}
pruefe(B not in pre and A in pre, "vorberechnete Chat-Antworten nur von B verworfen")
# Seit 1.2.0 verwirft auch ein geaenderter Verlauf die Antworten
# (chat_engine.vorlauf_verwerfen). As Verlauf hat dieser Test lokal gesetzt,
# Jellyfin meldet ihn anders - der erste Sync gleicht also an. Erst der
# zweite, unveraenderte Sync prueft, was hier gemeint ist: keine neue Sperre,
# kein neuer Verlauf -> die Antworten bleiben.
sync.sync_watch_state(A)
with get_session() as s:
    if s.get(ChatPreload, (A, "recent")) is None:
        s.add(ChatPreload(user_id=A, prompt_key="recent", prompt="Was zuletzt?", answer="Sternenstaub ..."))
        s.commit()
sync.sync_watch_state(A)
with get_session() as s:
    pruefe(A in {p.user_id for p in s.exec(select(ChatPreload)).all()}, "Sync ohne neue Sperre laesst A's Antworten stehen")
jf.sperren[JB].discard(M2)
sync.sync_watch_state(B)
pruefe(sichtbarkeit.laden(B).film(M2) and cb.get(f"/movies/{M2}").status_code == 200, "Freigabe zurueck: M2 wieder sichtbar")

print("[Neuer Titel: Auffrischen beim Bibliotheks-Sync]")
FILME[N] = film(N, "Neuzugang", 2026, 70, ["Komödie"], "Ganz neu.", 20)
jf.kaputt_fuer.add(JD)
erg = sync.sync_library()
pruefe(erg["added"] == 1 and erg["sichtbarkeit"] == {"ok": 3, "fehler": 1},
       f"Bibliotheks-Sync gelingt, ein Konto nicht aufgefrischt ({erg['sichtbarkeit']})")
pruefe(N in ids(cb.get("/movies").json()["items"]) and cb.get(f"/movies/{N}").status_code == 200,
       "B sieht den neuen Film sofort (ohne eigenen Sync)")
pruefe(N in ids(cc.get("/movies").json()["items"]), "C (ohne Menge) sieht ihn ohnehin")
pruefe(cd.get(f"/movies/{N}").status_code == 404 and stand(D)["movie"] == 7,
       "D: Auffrischen fehlgeschlagen, bisherige Menge bleibt (neuer Titel bis zum naechsten Abgleich verborgen)")
jf.kaputt_fuer.clear()
sync.sync_watch_state(D)
pruefe(cd.get(f"/movies/{N}").status_code == 200, "D nach eigenem Sync: sichtbar")
pruefe(stand(C).get("movie") == 8, "C hat durch das Auffrischen jetzt auch eine Menge")

print("[Nutzer entfernen]")
r = ca.delete(f"/admin/users/{B}")
with get_session() as s:
    rest = (s.exec(select(SichtbarerTitel).where(SichtbarerTitel.user_id == B)).all()
            + s.exec(select(SichtbarkeitStand).where(SichtbarkeitStand.user_id == B)).all())
pruefe(r.status_code == 200 and rest == [], "Sichtbarkeits-Zeilen von B geloescht")
pruefe(stand(A) and stand(C), "andere Konten unberuehrt")

print(f"\n{len(fehler)} Fehler")
# Wegwerf-Daten weg; Chroma kann unter Windows noch Dateien offen halten.
shutil.rmtree(ordner, ignore_errors=True)
sys.exit(1 if fehler else 0)
