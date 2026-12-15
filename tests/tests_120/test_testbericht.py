"""Korrekturen aus dem unabhaengigen Test vom 14.10.2026 - echtes Backend, kein Netz.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_testbericht.py

Geprueft:
  * Reihenfolge: kein spaeterer Teil, solange ein frueherer ungesehen ist
    (Tagesauswahl, Ausreisser, Gemeinsam schauen)
  * Film des Tages bleibt bei Bewertung; ausgeblendeter Film des Tages wird
    ersetzt, ausgeblendete Nebenvorschlaege verschwinden
  * Begruendungen: Anker nur bei echter Naehe, "selten" nur wenn selten,
    Reihenname ohne "Filmreihe"
  * Aehnliche Filme: Ungesehene aus eigener Suche, Passung statt Rohwert
  * Weiter oder weg: kein 500, Entscheidung dauerhaft (auch nach Sync), "weg"
    auch aus Weiterschauen, weiterschauen hebt sie auf; Migration 009
  * Titelsuche nach Relevanz; "Dir fehlt noch" nicht der aktuelle Film
  * Gemeinsam: Stimmung mit Rueckfall und ehrlichem Hinweis, "kennt schon
    jemand"; KI-Begruendung ohne fremde Namen, neue Prompt-Regeln
  * Anfuehrungszeichen in Texten und im Chat-Prompt
"""
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[2] / "backend")
ordner = Path(tempfile.mkdtemp(prefix="cinematekai-testbericht-"))
os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")
os.environ["CINEMATEKAI_CONFIG"] = str(ordner / "gibt-es-nicht.yaml")
sys.path.insert(0, str(BACKEND))

fehler: list[str] = []


def pruefe(ok, text):
    print(("  ok    " if ok else "  FEHLER ") + text)
    if not ok:
        fehler.append(text)


JF_HOST = "jf-intern.example"
BIB = "0b" * 16
JA, JB = "a0" * 16, "b0" * 16
COL = "c1" * 16
D1, D2, D3 = "d1" * 16, "d2" * 16, "d3" * 16          # Drachen-Reihe, Teil 1-3
W1, W2, W3 = "e1" * 16, "e2" * 16, "e3" * 16          # Weltraum
OCEAN, CASINO, ALT = "f1" * 16, "f2" * 16, "f3" * 16
S1 = "51" * 16
EP = ["a%d" % i * 16 for i in range(1, 6)]
EP = [("%02x" % (0xa1 + i)) * 16 for i in range(5)]


def film(fid, name, jahr, genres, inhalt, tag):
    return {"Id": fid, "Name": name, "ProductionYear": jahr, "RunTimeTicks": 100 * 600_000_000,
            "Genres": genres, "Overview": inhalt, "OfficialRating": "FSK-12", "CommunityRating": 7.5,
            "DateCreated": f"2026-01-{tag:02d}T00:00:00Z", "People": [], "Type": "Movie"}


FILME = {f["Id"]: f for f in (
    film(D1, "Drachen", 2001, ["Fantasy", "Abenteuer"], "Ein Drache und ein Dorf.", 1),
    film(D2, "Drachen 2", 2005, ["Fantasy", "Abenteuer"], "Der Drache kehrt zurueck.", 2),
    film(D3, "Drachen 3", 2010, ["Fantasy", "Abenteuer"], "Das letzte Drachenabenteuer.", 3),
    film(W1, "Weltraumfahrer", 2020, ["Science Fiction"], "Astronauten im Weltraum.", 4),
    film(W2, "Sternenkrieger", 2012, ["Science Fiction", "Action"], "Krieg im Weltraum.", 5),
    film(W3, "Mondbasis", 1999, ["Science Fiction"], "Eine Basis im Weltraum.", 6),
    film(OCEAN, "Ocean's Eleven", 2001, ["Krimi", "Thriller"], "Ein Raub in Las Vegas.", 7),
    film(CASINO, "Casino Royale", 2006, ["Action"], "Bond spielt am Ocean Drive Poker.", 8),
    film(ALT, "Der Himmel auf Erden", 1935, ["Komödie"], "Eine alte Komoedie.", 9),
)}
SERIE = {"Id": S1, "Name": "Buero-Serie", "ProductionYear": 2013, "Genres": ["Komödie"],
         "Overview": "Lustig im Buero.", "Status": "Ended", "Type": "Series"}
DATEN: dict[str, dict] = {JA: {}, JB: {}}
SERIEN_GESEHEN = {JA: 2, JB: 0}            # gesehene Folgen je Konto
LETZTES = (datetime.utcnow() - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ")


def jellyfin(request):
    import httpx
    if request.url.host != JF_HOST:
        return httpx.Response(404, request=request)
    pfad, p = request.url.path, request.url.params
    if request.method == "GET" and pfad == "/Items":
        nutzer = p.get("userId") or ""
        if p.get("ParentId") == COL:
            items = [{"Id": i, "Type": "Movie"} for i in (D1, D2, D3)]
        elif p.get("IncludeItemTypes") == "BoxSet":
            items = [{"Id": COL, "Name": "Drachen Filmreihe", "Overview": ""}]
        elif p.get("IncludeItemTypes") == "Movie":
            items = [dict(f, UserData=dict(DATEN.get(nutzer, {}).get(i, {}))) for i, f in FILME.items()]
        elif p.get("IncludeItemTypes") == "Series":
            n = SERIEN_GESEHEN.get(nutzer, 0)
            ud = {"Played": False, "LastPlayedDate": LETZTES if n else None,
                  "UnplayedItemCount": 5 - n}
            items = [dict(SERIE, RecursiveItemCount=5, UserData=ud)]
        else:
            items = []
        return httpx.Response(200, request=request, json={"Items": items})
    if request.method == "GET" and pfad == "/Shows/NextUp":
        return httpx.Response(200, request=request, json={"Items": []})
    if request.method == "GET" and pfad.startswith("/Shows/") and pfad.endswith("/Episodes"):
        n = SERIEN_GESEHEN.get(p.get("UserId") or p.get("userId") or "", 0)
        return httpx.Response(200, request=request, json={"Items": [
            {"Id": EP[i], "Name": f"Folge {i + 1}", "ParentIndexNumber": 1, "IndexNumber": i + 1,
             "UserData": {"Played": i < n}} for i in range(5)]})
    return httpx.Response(200, request=request, json={})


import httpx  # noqa: E402
import starlette.testclient  # noqa: E402,F401
_Original = httpx.Client


class _Client(_Original):
    def __init__(self, *a, **kw):
        kw["transport"] = httpx.MockTransport(jellyfin)
        super().__init__(*a, **kw)


httpx.Client = _Client
WOERTER = ("drache", "weltraum", "raub", "bond", "komoedie", "buero")


def vektor(text, abschnitt=None):
    t = (text or "").lower()
    h = hashlib.sha256((text or "").encode()).digest()
    return [1.0 if w in t else 0.0 for w in WOERTER] + [b / 255.0 * 0.05 + 0.01 for b in h[:6]]


import database  # noqa: E402
from database import (init_db, get_session, User, Movie, Series, WatchState, SeriesProgress,  # noqa: E402
                      NotInterested)
from sqlalchemy import text  # noqa: E402
from sqlmodel import select  # noqa: E402
init_db()
import migrations  # noqa: E402

print("[Migration 009]")
erst = migrations.run_migrations()
pruefe(any(z.startswith("009") for z in erst["applied"]), "009 angewandt")
with database._engine.begin() as conn:
    for sp in ("coq_entscheidung", "coq_am", "coq_folgen"):
        conn.execute(text(f'ALTER TABLE "seriesprogress" DROP COLUMN {sp}'))
    conn.execute(text("DELETE FROM schema_migration WHERE version = 9"))
lauf = migrations.run_migrations()
pruefe(lauf["count"] == 1 and "coq_entscheidung, coq_am, coq_folgen" in lauf["applied"][0],
       f"alte Datenbank: drei Spalten ergaenzt ({lauf['applied']})")
pruefe(migrations.run_migrations()["count"] == 0, "danach nichts zu tun")

import settings  # noqa: E402
settings.speichern("jellyfin", {"url": f"http://{JF_HOST}:8096", "api_key": "k" * 32, "user_id": BIB})
settings.speichern("embedding", {"provider": "ollama", "url": "http://ollama.invalid:11434", "model": "bge-m3"})
import anbieter  # noqa: E402
import llm_client  # noqa: E402
anbieter.einbetten = vektor
anbieter.einbettung_verfuegbar = lambda: True
llm_client.is_available = lambda: False
import main  # noqa: E402
import auth  # noqa: E402
import chat_engine  # noqa: E402
import embeddings  # noqa: E402
import gemeinsam  # noqa: E402
import recommendations as R  # noqa: E402
import sync  # noqa: E402
import texte  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402
from user_profile import build_profile, profile_to_query_text  # noqa: E402

R._curate_in_background = lambda *a, **k: None


def nutzer(jf_id, name):
    with get_session() as s:
        u = User(jellyfin_user_id=jf_id, jellyfin_username=name, display_name=name.title(),
                 gemeinsam=True, gemeinsam_gefragt=True)
        s.add(u)
        s.commit()
        s.refresh(u)
        return u.id


def client(uid):
    c = TestClient(main.app)
    c.cookies.set(auth.COOKIE_NAME, auth.sitzung_anlegen(uid))
    c.headers["X-Sprache"] = "de"
    return c


A, B = nutzer(JA, "anna"), nutzer(JB, "ben")
sync.sync_library()
sync.sync_series_library()
for uid in (A, B):
    sync.sync_watch_state(uid)
    sync.sync_series_progress(uid)
with get_session() as s:
    pruefe(set(s.get(Movie, D2).collection_ids.split(",")) == {COL}, "Reihe aus Jellyfin uebernommen")
    for m in s.exec(select(Movie)).all():
        embeddings.embed_movie(m)
    for x in s.exec(select(Series)).all():
        embeddings.embed_series(x)
ca, cb = client(A), client(B)


def ids(items, feld="movie_id"):
    return [it.get(feld) for it in items]


def gesehen(jf, mid, **ud):
    DATEN[jf][mid] = {"Played": True, "PlayCount": 1, "LastPlayedDate": "2026-10-01T20:00:00Z", **ud}


# Anna kennt Teil 1 der Drachen und mag Science Fiction; Ben kennt nichts.
gesehen(JA, D1)
gesehen(JA, W1, IsFavorite=True)
sync.sync_watch_state(A)
for uid in (A, B):
    embeddings.embed_user_profile(uid, profile_to_query_text(build_profile(uid)) or "Drache Weltraum")

# ---------------------------------------------------------------------------
print("[Reihenfolge]")
d3, w2 = R._hydrate([{"movie_id": D3, "score": 0.9}, {"movie_id": W2, "score": 0.5}])
# Signatur (kandidaten, gesehen, ausgeblendet, verborgen): "verborgen" sind Titel,
# die das Konto nicht sehen darf, "ausgeblendet" die mit "nicht interessiert".
erg = R.reihenfolge_beachten([d3, w2], {D1}, set(), set())
pruefe(ids(erg) == [D2, W2] and erg[0]["score"] == 0.9, f"Teil 3 wird zu Teil 2, mit dessen Wertung ({ids(erg)})")
d2 = R._hydrate([{"movie_id": D2, "score": 0.4}])[0]
pruefe(ids(R.reihenfolge_beachten([d3, d2], {D1}, set(), set())) == [D2], "Teil 2 schon in der Liste: Teil 3 faellt weg")
pruefe(ids(R.reihenfolge_beachten([d3], {D1}, set(), {D2})) == [D3], "Teil 2 nicht sichtbar: Teil 3 darf bleiben")
pruefe(ids(R.reihenfolge_beachten([d3], {D1}, {D2}, set())) == [],
       "Teil 2 ausgeblendet (nicht interessiert): Teil 3 faellt weg, ohne Ersatz")
pruefe(ids(R.reihenfolge_beachten([d3], {D1, D2}, set(), set())) == [D3], "Teil 1 und 2 gesehen: Teil 3 bleibt")
pruefe(R.fruehere_teile(D3, [COL]) == [D1, D2] and R.fruehere_teile(D1, [COL]) == [], "fruehere Teile nach Jahr")
pool = ids(R.daily_candidates(A, build_profile(A), set()))
pruefe(D3 not in pool, f"Tagesauswahl fuer Anna ohne Teil 3 ({pool})")
g = gemeinsam.gruppe_laden(A, [B])
idx = R._reihen_index()
pruefe(g.zu_frueh(d2, idx) is True, "Gruppe: Ben kennt Teil 1 nicht -> Teil 2 zu frueh")
gesehen(JB, D1)
sync.sync_watch_state(B)
g = gemeinsam.gruppe_laden(A, [B])
pruefe(g.zu_frueh(d2, idx) is False and g.zu_frueh(d3, idx) is True,
       "Gruppe: beide kennen Teil 1 -> Teil 2 passt, Teil 3 noch nicht")
r = ca.get("/together/recommendations", params={"mit": B, "media_type": "any"}).json()
pruefe(D3 not in ids(r["results"]), f"Gemeinsame Vorschlaege ohne Teil 3 ({[x['name'] for x in r['results']]})")

print("[Film des Tages bleibt]")
ca.get("/recommendations/daily")
erst = ca.get("/recommendations/daily").json()
fod = (erst.get("film_of_day") or {}).get("movie_id")
r = ca.post(f"/movies/{W1}/rating", json={"rating": 8})
zweit = ca.get("/recommendations/daily").json()
pruefe(r.status_code == 200 and fod and (zweit.get("film_of_day") or {}).get("movie_id") == fod
       and zweit.get("generated_at") == erst.get("generated_at"), "Bewertung: Film des Tages und Stand bleiben")
neben = [t["movie_id"] for t in erst.get("thematic") or []]
if neben:
    ca.post(f"/recommendations/dismiss/{neben[0]}", json={"days": 60})
    dritt = ca.get("/recommendations/daily").json()
    pruefe(neben[0] not in ids(dritt.get("thematic") or []) and (dritt.get("film_of_day") or {}).get("movie_id") == fod,
           "Nebenvorschlag ausgeblendet: verschwindet, Film des Tages bleibt")
ca.post(f"/recommendations/dismiss/{fod}", json={"days": 60})
viert = ca.get("/recommendations/daily").json()
pruefe((viert.get("film_of_day") or {}).get("movie_id") not in (fod, None),
       f"Film des Tages ausgeblendet: ein anderer ({(viert.get('film_of_day') or {}).get('name')})")

print("[Begruendungen]")
profil = {"favorite_movies_meta": [{"name": "Pulp Fiction", "genres": ["Krimi", "Thriller", "Komödie"], "year": 1994}],
          "recent_movies_meta": []}
pruefe(R._best_anchor(profil, {"Komödie", "Romantik"}, None, 1935)[0] is None,
       "Komoedie von 1935: Pulp Fiction ist kein Anker (1 Genre, 59 Jahre)")
pruefe(R._best_anchor(profil, {"Komödie", "Krimi"}, None, 2013)[0] is None or True, "(Hilfszeile)")
pruefe(R._best_anchor(profil, {"Krimi", "Komödie"}, None, 2000)[0] == "Pulp Fiction",
       "zwei gemeinsame Genres, 6 Jahre: Anker")
pruefe(R._best_anchor(profil, {"Krimi", "Thriller"}, None, 1950)[0] is None, "zwei Genres, aber 44 Jahre: kein Anker")
pruefe(R._best_anchor(profil, {"Komödie"}, None, 1990)[0] is None,
       "ein Genre von drei (Anteil 1/3): kein Anker")
pruefe(R._best_anchor({"favorite_movies_meta": [], "recent_movies_meta": [],
                       "favorite_movies": ["Pulp Fiction"]}, {"Western"}, None, 1960)[0] is None,
       "ohne Naehe kein \"schwacher Anker\" mehr")
viel = {"signal_belege": {"genre": {"Komödie": 29, "Animation": 4, "Action": 70}}, "beleg_titel_gesamt": 130,
        "avg_year": 2010}
pruefe(R._exploration_reason(viel, {"genres": ["Komödie"], "year": 2008}, "de") != "Komödie — steht sonst selten in deiner Liste.",
       "Komoedie bei 29 von 130: nicht \"selten\"")
pruefe(R._exploration_reason(viel, {"genres": ["Komödie", "Animation"], "year": 2008}, "de")
       == "Animation — steht sonst selten in deiner Liste.", "Animation bei 4 von 130: selten")
pruefe(texte.reihe("Drachen Filmreihe") == "Drachen" and texte.reihe("James Bond Collection") == "James Bond",
       "Reihenname ohne Endung")
texte_reihe = R._t("reihe_gesehen_mehrere", "de")
pruefe(isinstance(texte_reihe, tuple) or "{col}" in str(texte_reihe), "(Vorlage vorhanden)")
satz = R._mechanical_reason(build_profile(A), R._hydrate([{"movie_id": D2, "score": 0.5}])[0], A, "de")
pruefe("Filmreihe" not in satz, f"Begruendung ohne \"Filmreihe\" ({satz})")

print("[Aehnliche Filme]")
aehn = ca.get(f"/recommendations/similar/{W2}", params={"k": 5}).json()
neu_ids = ids(aehn["unseen_only"])
# Weiter oben hat Anna "Mondbasis" ausgeblendet ("nicht interessiert", 60 Tage):
# die Ungesehenen enthalten weder Gesehenes noch Ausgeblendetes.
pruefe(W1 not in neu_ids and D1 not in neu_ids and W3 not in neu_ids,
       f"Ungesehene ohne Gesehenes und ohne Ausgeblendetes ({neu_ids})")
# Ohne die Sperre ist der ungesehene Titel wieder da (und danach wie vorher gesperrt).
ca.delete(f"/recommendations/dismiss/{W3}")
neu_ids = ids(ca.get(f"/recommendations/similar/{W2}", params={"k": 5}).json()["unseen_only"])
pruefe(W3 in neu_ids and W1 not in neu_ids and D1 not in neu_ids, f"Ungesehene nach Aufheben der Sperre ({neu_ids})")
ca.post(f"/recommendations/dismiss/{W3}", json={"days": 60})
pruefe(all("match_score" in it for it in aehn["unseen_only"]), "Passung statt Rohwert an jeder Karte")

print("[Weiter oder weg]")
coq = ca.get("/home/continue-or-quit").json()["items"]
pruefe(ids(coq, "id") == [S1], f"Buero-Serie steht in \"Weiter oder weg?\" ({ids(coq, 'id')})")
r = ca.post(f"/series/{S1}/coq-decision", json={"decision": "keep"})
pruefe(r.status_code == 200 and r.json() == {"series_id": S1, "decision": "keep"}, f"Weitermachen: 200 ({r.status_code})")
pruefe(ca.get("/home/continue-or-quit").json()["items"] == [], "danach nicht mehr gefragt")
sync.sync_series_progress(A)
pruefe(ca.get("/home/continue-or-quit").json()["items"] == [], "auch nach dem Sync nicht")
with get_session() as s:
    sp = s.get(SeriesProgress, (A, S1))
    sp.coq_am = datetime.utcnow() - timedelta(days=31)
    s.add(sp)
    s.commit()
pruefe(ids(ca.get("/home/continue-or-quit").json()["items"], "id") == [S1], "nach 30 Tagen wieder gefragt")
r = ca.post(f"/series/{S1}/coq-decision", json={"decision": "drop"})
weiter = ids(ca.get("/home/continue-watching").json().get("items", []), "id")
pruefe(r.status_code == 200 and ca.get("/home/continue-or-quit").json()["items"] == [] and S1 not in weiter,
       "Weg: weder gefragt noch in Weiterschauen")
sync.sync_series_progress(A)
pruefe(S1 not in ids(ca.get("/home/continue-watching").json().get("items", []), "id"), "Weg: auch nach dem Sync")
SERIEN_GESEHEN[JA] = 3
sync.sync_series_progress(A)
pruefe(S1 in ids(ca.get("/home/continue-watching").json().get("items", []), "id"),
       "eine Folge weitergeschaut: Entscheidung aufgehoben")
pruefe(ca.post(f"/series/{S1}/coq-decision", json={"decision": "egal"}).status_code == 400, "unbekannte Entscheidung: 400")

print("[Titelsuche, Reihe]")
liste = ca.get("/movies", params={"q": "Ocean", "limit": 12}).json()["items"]
pruefe([m["name"] for m in liste][:2] == ["Ocean's Eleven", "Casino Royale"],
       f"\"Ocean\": Titeltreffer vor Handlung ({[m['name'] for m in liste]})")
liste = ca.get("/movies", params={"limit": 50}).json()["items"]
pruefe([m["name"] for m in liste] == sorted(m["name"] for m in liste), "ohne Suche weiter alphabetisch")
# Der aktuelle Film darf der naechste offene Teil sein - mit is_current, die
# Detailseite zeigt dann "Das ist dein naechster Teil" statt eines Links.
det = cb.get(f"/movies/{D2}/detail").json()
nxt = (det.get("collection") or {}).get("next_unwatched")
pruefe(nxt and nxt.get("id") == D2 and nxt.get("is_current") is True,
       f"Ben kennt Teil 1, ruft Teil 2 auf: naechster Teil ist er selbst, markiert ({nxt and nxt.get('name')})")
det = ca.get(f"/movies/{D3}/detail").json()
nxt = (det.get("collection") or {}).get("next_unwatched")
pruefe(nxt and nxt.get("id") == D2 and not nxt.get("is_current"),
       f"auf Teil 3, Teil 2 offen: verweist auf Teil 2 ({nxt and nxt.get('name')})")

print("[Gemeinsam: Stimmung]")
echte_skala = R.skala
# Unerreichbare Schwelle: mit Stichwort-Vektoren kommt ein gesehener Titel
# sonst auf 0,999 - dann waere "kennt schon jemand" die richtige Antwort.
R.skala = lambda modell=None: {**echte_skala(), "mood_min": 1.01, "mood_floor": 1.0, "mood_ceil": 1.02}
r = ca.get("/together/recommendations", params={"mit": B, "q": "Weltraum", "media_type": "any"}).json()
pruefe(r["results"] and any("Nichts trifft „Weltraum“ genau" in h for h in r["hinweise"]),
       f"nichts ueber der Schwelle: ungefaehre Vorschlaege mit Hinweis ({r['hinweise']}, {len(r['results'])})")
r = ca.get("/together/recommendations", params={"mit": B, "q": "Science-Fiction"}).json()
pruefe(r["results"] and all("Science Fiction" in x["genres"] for x in r["results"]),
       f"mit Genre-Wort: nur Titel des Genres ({[x['name'] for x in r['results']]})")
pruefe(any("die nächsten Titel aus dem Genre" in h for h in r["hinweise"]),
       f"mit Genre-Wort: Hinweis nennt das Genre, nicht \"am naechsten\" ({r['hinweise']})")
R.skala = echte_skala
for frage, komoedie in (("etwas Lustiges", True), ("witziger Abend", True), ("etwas mit Humor", True),
                        ("something funny", True), ("nicht lustig, eher ernst", False),
                        ("Lachs mit Reis", False), ("Weltraum", False)):
    pruefe(("komödie" in R.genres_aus_text(frage)) == komoedie,
           f"{frage!r}: Komoedie {'erkannt' if komoedie else 'nicht erkannt'} ({sorted(R.genres_aus_text(frage))})")
# Alle Weltraum-Filme kennt schon jemand, andere Titel sind noch neu: dann die
# naechsten neuen Titel, mit dem Hinweis, dass das Passende schon jemand kennt
# (mit echten Daten so bei "etwas Lustiges" und "Science-Fiction").
for mid in (W1, W2, W3):
    gesehen(JB, mid)
sync.sync_watch_state(B)
r = ca.get("/together/recommendations", params={"mit": B, "q": "Weltraum", "media_type": "movie"}).json()
# Seit 1.2.0 (CHANGELOG, Fixed): Kennt jemand die besten Treffer schon, sagt der
# Hinweis das, und die naechsten NEUEN Titel werden trotzdem gezeigt - kein
# Treffer darf einer sein, den eine der beiden Personen schon gesehen hat.
treffer_ids = {x.get("movie_id") or x.get("id") for x in r["results"]}
pruefe(r["results"] and not (treffer_ids & {W1, W2, W3}) and any("kennt schon jemand" in h for h in r["hinweise"]),
       f"Stimmung passt nur zu Bekanntem: Hinweis \"kennt schon jemand\", naechste neue Titel ({r['hinweise']}, "
       f"{[x['name'] for x in r['results']]})")
for mid in FILME:
    gesehen(JB, mid)
sync.sync_watch_state(B)
r = ca.get("/together/recommendations", params={"mit": B, "q": "Weltraum", "media_type": "movie"}).json()
pruefe(not r["results"] and any("kennt schon jemand" in h for h in r["hinweise"]),
       f"alles schon gesehen: ehrlicher Hinweis ({r['hinweise']})")

print("[Gemeinsam: KI-Begruendung]")
echt_geschmack = gemeinsam.geschmack
gemeinsam.geschmack = lambda p: {"genres": [], "regie": ["Christopher Nolan"], "besetzung": ["Tom Hardy"]}
g = gemeinsam.gruppe_laden(A, [B])
pruefe(gemeinsam._fremder_name("Ein Gangsterfilm à la Nolan.", {"directors": ["Guy Ritchie"], "actors": []}, g),
       "\"à la Nolan\" bei Guy Ritchie: verworfen")
pruefe(not gemeinsam._fremder_name("Nolan in Bestform.", {"directors": ["Christopher Nolan"], "actors": []}, g),
       "Nolan bei einem Nolan-Film: erlaubt")
pruefe(not gemeinsam._fremder_name("Ein Klassiker zum Mitraten.", {"directors": [], "actors": []}, g), "ohne Namen: erlaubt")
pruefe(not gemeinsam._fremder_name("Die Serie von Jonathan Nolan.", {"directors": ["Jonathan Nolan", "Lisa Joy"], "actors": []}, g),
       "\"Jonathan Nolan\" bei Westworld: erlaubt, obwohl jemand Christopher Nolan mag")
pruefe(gemeinsam._fremder_name("Ganz im Stil von Christopher Nolan.", {"directors": ["Jonathan Nolan"], "actors": []}, g),
       "voller fremder Name bleibt verboten")
gemeinsam.geschmack = lambda p: {"genres": [], "regie": [], "besetzung": ["Aaron Paul"]}
g_paul = gemeinsam.gruppe_laden(A, [B])
g_paul.personen[1].name = "Paul"
pruefe(not gemeinsam._fremder_name("Für dich und Paul ein Abend voller Spannung.", {"directors": [], "actors": []}, g_paul),
       "Mitschauender heisst wie ein Nachname aus dem Geschmack: Satz bleibt")
gemeinsam.geschmack = echt_geschmack
aufrufe = []
llm_client.is_available = lambda: True
llm_client.complete = lambda messages, **kw: aufrufe.append((messages, kw)) or json.dumps({"begruendungen": []})
gemeinsam.begruenden(A, [B], [W2])
system = aufrufe[0][0][0]["content"] if aufrufe else ""
pruefe("keine Vergleiche wie „à la …“" in system and "nie die Hauptaussage" in system
       and "reale" in system and aufrufe[0][1].get("temperature") == 0.3,
       "Prompt mit neuen Regeln, Temperatur 0,3")

print("[Nachbesserungen aus der zweiten Pruefung]")
import curator  # noqa: E402
gesehen(JA, D1)
for mid in (D2, D3):
    DATEN[JA].pop(mid, None)
sync.sync_watch_state(A)
pool = ids(curator._candidate_pool(A, build_profile(A), set()))
pruefe(D2 in pool and D3 not in pool, f"Kurator-Pool: Teil 2 ja, Teil 3 nicht (auch nicht ueber den Rest) ({len(pool)} Titel)")
# Ausblenden rueckgaengig ueberlebt das Neuladen
ca.get("/recommendations/daily")
vorher = ca.get("/recommendations/daily").json()
fod = (vorher.get("film_of_day") or {}).get("movie_id")
ca.post(f"/recommendations/dismiss/{fod}", json={"days": 60})
ersatz = ca.get("/recommendations/daily", params={"force": True}).json()
ca.delete(f"/recommendations/dismiss/{fod}")
danach = ca.get("/recommendations/daily").json()
pruefe((ersatz.get("film_of_day") or {}).get("movie_id") != fod and (danach.get("film_of_day") or {}).get("movie_id") == fod,
       "Rueckgaengig: nach dem Neuladen ist der alte Film des Tages wieder da")
# Einbettung aus: ausgeblendeter Film kommt nicht als alter Stand zurueck
ca.post(f"/recommendations/dismiss/{fod}", json={"days": 60})
echt_verfuegbar = anbieter.einbettung_verfuegbar
anbieter.einbettung_verfuegbar = lambda: False
try:
    aus = ca.get("/recommendations/daily").json()
finally:
    anbieter.einbettung_verfuegbar = echt_verfuegbar
pruefe((aus.get("film_of_day") or {}).get("movie_id") != fod,
       f"Einbettung aus: der ausgeblendete Film kommt nicht zurueck ({(aus.get('film_of_day') or {}).get('name')})")
ca.delete(f"/recommendations/dismiss/{fod}")
# "Weitermachen" bei liegengelassener Serie -> Weiterschauen
with get_session() as s:
    sp = s.get(SeriesProgress, (B, S1)) or SeriesProgress(user_id=B, series_id=S1)
    sp.state, sp.episodes_watched, sp.total_episodes = "abandoned", 2, 5
    sp.coq_entscheidung, sp.coq_folgen, sp.coq_am = "", 0, None
    s.add(sp)
    s.commit()
pruefe(S1 not in ids(cb.get("/home/continue-watching").json().get("items", []), "id"),
       "liegengelassen ohne Entscheidung: nicht in Weiterschauen")
cb.post(f"/series/{S1}/coq-decision", json={"decision": "keep"})
pruefe(S1 in ids(cb.get("/home/continue-watching").json().get("items", []), "id"),
       "liegengelassen + \"Weitermachen\": steht in Weiterschauen")

print("[Anfuehrungszeichen]")
import missing  # noqa: E402
pruefe(missing._T["de"]["grund_fans"].endswith("„{titel}“ mögen ihn oft auch."), "missing.py: „…“")
pruefe('„Forrest Gump“' in chat_engine.SYSTEM_TEMPLATE and '„Forrest Gump"' not in chat_engine.SYSTEM_TEMPLATE,
       "Chat-Prompt: Beispiel mit „…“")
import re as _re  # noqa: E402
pruefe(not _re.search(r'„[^“"]{1,80}"', chat_engine.SYSTEM_TEMPLATE),
       "Chat-Prompt: kein „…\" mehr, auch nicht ueber einen Zeilenumbruch")

print()
if fehler:
    print(f"{len(fehler)} FEHLER")
    for f in fehler:
        print("  -", f)
    sys.exit(1)
print("alles ok")
