"""Test Paket 4 (Rest-Liste 24.11.2026): Startseite, Entdecken, Serien.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_paket4.py

Geprueft:
  * Weiterschauen: Angefangenes nach Datum vorn, Filmreihen dahinter und
    begrenzt
  * Ausgeblendet: Liste zum Zurueckholen (nur eigene, nur sichtbare, nur
    nicht abgelaufene), Detailseiten von Film und Serie mit dismissed_until
  * Serien: Sterne (lokal + Jellyfin, entfernen, 400/404/401), Merkliste,
    Filter Fortschritt/Jahrzehnt/Ton/Favoriten/Merkliste, KI-Suche nur Serien
  * Bis X Minuten: naechste Folge laufender Serien, Budget hart, "Weg" und
    liegengelassen ohne "Weitermachen" nicht
  * Inhaltsfilter: Doku ueber reale Verbrechen kein Vorschlag (Tagesauswahl,
    Raus aus der Blase, Bis X Minuten, Entdecken, Gemeinsam, Stimmungssuche),
    ausser auf ausdrueckliche Frage nach Dokus; Natur-Doku bleibt
  * Stimmungssuche: Woerter aus der Anfrage in der Handlung (voll und als
    Teil einer Zusammensetzung), Seltenheitsregel, Nachholen, text_scores
  * Aehnliche Filme: eigene Prozentskala, nur Filme, Sortierung danach
  * Entdecken: Stimmung absolut, Auswahl auch nach Profil
"""
import _aufbau  # noqa: E402
from _aufbau import pruefe, ende, starten, client, film, ALT, FILME, JA, JB, JC, M1, M2, M3, M4, M5, M6, X, S1, S2, E1, JF_HOST

D1, D2, H1 = "d1" * 16, "d2" * 16, "a1" * 16
# Zusaetzliche Filme: eine Doku ueber einen realen Missbrauchsfall, eine
# Natur-Doku und ein Heist-Film mit "Bankraub" in der Handlung.
FILME[D1] = film(D1, "Der Fall Hartmann", 2019, ["Dokumentarfilm"],
                 "Die Geschichte eines jahrelangen Missbrauchs und der Opfer, die schwiegen.", ALT)
FILME[D2] = film(D2, "Savanne", 2016, ["Dokumentarfilm"], "Tiere in der Savanne Afrikas.", ALT)
FILME[H1] = film(H1, "Der grosse Coup", 2011, ["Krimi"],
                 "Ein spektakulaerer Bankraub in Berlin. Nach dem Raub beginnt die Flucht.", ALT)

import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import httpx  # noqa: E402

jf, ids = starten({})
A, B, C = ids["A"], ids["B"], ids["C"]

import embeddings  # noqa: E402
import inhaltsfilter as IF  # noqa: E402
import main  # noqa: E402
import recommendations as R  # noqa: E402
from database import (Movie, NotInterested, Series, SeriesProgress, Watchlist, WatchState,  # noqa: E402
                      get_session)
from user_profile import build_profile  # noqa: E402

# --- Jellyfin nimmt Schreibzugriffe an (Sterne) ------------------------------
_lesen = type(jf).__call__


def _jf(self, request):
    if request.method not in ("POST", "DELETE") or request.url.host != JF_HOST:
        return _lesen(self, request)
    self.anfragen.append(request)
    pfad, p = request.url.path, request.url.params
    uid = p.get("userId")
    teile = pfad.strip("/").split("/")
    if teile[0] == "UserItems" and teile[2] == "UserData":
        self.ud(uid, teile[1]).update(json.loads(request.content or b"{}"))
        return httpx.Response(200, request=request, json=dict(self.ud(uid, teile[1])))
    if teile[0] == "UserItems" and teile[2] == "Rating":
        ud = self.ud(uid, teile[1])
        ud.pop("Rating", None)
        ud.pop("Likes", None)
        return httpx.Response(200, request=request, json=dict(ud))
    return httpx.Response(404, request=request)


type(jf).__call__ = _jf

ca, cb, cc = client(A), client(B), client(C)
anon = client(A)
anon.cookies.clear()


def sp_setzen(uid, sid, **felder):
    with get_session() as s:
        zeile = s.get(SeriesProgress, (uid, sid)) or SeriesProgress(user_id=uid, series_id=sid)
        for k, v in felder.items():
            setattr(zeile, k, v)
        s.add(zeile)
        s.commit()


def ws_setzen(uid, mid, **felder):
    with get_session() as s:
        zeile = s.get(WatchState, (uid, mid)) or WatchState(user_id=uid, movie_id=mid)
        for k, v in felder.items():
            setattr(zeile, k, v)
        s.add(zeile)
        s.commit()


def ids_aus(items, feld="movie_id"):
    return [it.get(feld) for it in items]


# ---------------------------------------------------------------------------
print("[Weiterschauen]")
jetzt = datetime.utcnow()
items = [
    {"type": "collection", "id": "r1", "last_played": (jetzt - timedelta(days=1)).isoformat(), "match_score": 90},
    {"type": "movie", "id": "f1", "last_played": (jetzt - timedelta(days=30)).isoformat(), "match_score": 10},
    {"type": "series", "id": "s1", "last_played": (jetzt - timedelta(days=2)).isoformat(), "match_score": 50},
    {"type": "movie", "id": "f2", "last_played": None, "match_score": 99},
] + [{"type": "collection", "id": f"r{i}", "last_played": (jetzt - timedelta(days=10 + i)).isoformat(),
      "match_score": 0} for i in range(2, 12)]
geordnet = main._weiterschauen_ordnen(items)
pruefe([it["id"] for it in geordnet[:3]] == ["s1", "f1", "f2"],
       f"Angefangenes zuerst, juengstes vorn, ohne Datum hinten ({[it['id'] for it in geordnet[:3]]})")
reihen = [it for it in geordnet if it["type"] == "collection"]
pruefe(len(reihen) == main.WEITERSCHAUEN_MAX_REIHEN and reihen[0]["id"] == "r1",
       f"Reihen dahinter, juengste zuerst, hoechstens {main.WEITERSCHAUEN_MAX_REIHEN} ({len(reihen)})")
pruefe(all(it["type"] != "collection" for it in geordnet[:3]) and geordnet[3]["type"] == "collection",
       "keine Reihe zwischen den angefangenen Titeln")
ws_setzen(A, M5, played=False, playback_position_ticks=30 * 600_000_000, runtime_ticks=100 * 600_000_000,
          last_played=jetzt - timedelta(hours=3))
sp_setzen(A, S1, state="watching", episodes_watched=1, total_episodes=5, next_up_id=E1,
          next_up_label="S1E1", last_played=jetzt - timedelta(days=4))
cw = ca.get("/home/continue-watching").json()["items"]
pruefe([it["id"] for it in cw[:2]] == [M5, S1], f"Endpunkt: Film von heute vor Serie von vor 4 Tagen ({[it['id'][:4] for it in cw]})")

# ---------------------------------------------------------------------------
print("[Ausgeblendet]")
pruefe(anon.get("/recommendations/dismissed").status_code == 401, "ohne Anmeldung 401")
pruefe(ca.get("/recommendations/dismissed").json() == {"count": 0, "items": []}, "anfangs leer")
r = ca.post(f"/recommendations/dismiss/{M3}", json={"days": 30})
pruefe(r.status_code == 200, "Film ausblenden")
ca.post(f"/recommendations/dismiss/{S2}", json={"days": 60})
cb.post(f"/recommendations/dismiss/{X}", json={"days": 30})       # X ist fuer B gesperrt
with get_session() as s:
    s.add(NotInterested(user_id=A, item_id=M4, until=jetzt - timedelta(days=1)))   # abgelaufen
    s.commit()
liste = ca.get("/recommendations/dismissed").json()
pruefe(sorted(ids_aus(liste["items"])) == sorted([M3, S2]) and liste["count"] == 2,
       f"A: Film und Serie, abgelaufenes nicht ({[i[:4] for i in ids_aus(liste['items'])]})")
pruefe(all(it.get("hidden_until") and it.get("media_type") in ("movie", "series") for it in liste["items"]),
       "mit Datum und Typ")
pruefe(cb.get("/recommendations/dismissed").json()["count"] == 0, "B: gesperrter Titel nicht in der Liste")
pruefe(cc.get("/recommendations/dismissed").json()["count"] == 0, "C: fremde Ausblendungen nicht")
det = ca.get(f"/movies/{M3}/detail").json()
pruefe(bool(det["watch_state"]["dismissed_until"]), "Filmseite: dismissed_until gesetzt")
sdet = ca.get(f"/series/{S2}/detail").json()
pruefe(bool(sdet["watch_state"]["dismissed_until"]), "Serienseite: dismissed_until gesetzt")
pruefe(ca.delete(f"/recommendations/dismiss/{M3}").status_code == 200, "wieder einblenden")
pruefe(ids_aus(ca.get("/recommendations/dismissed").json()["items"]) == [S2], "danach nur noch die Serie")
pruefe(ca.get(f"/movies/{M3}/detail").json()["watch_state"]["dismissed_until"] is None,
       "Filmseite: nicht mehr ausgeblendet")
ca.delete(f"/recommendations/dismiss/{S2}")
cb.delete(f"/recommendations/dismiss/{X}")
with get_session() as s:
    s.delete(s.get(NotInterested, (A, M4)))
    s.commit()

# ---------------------------------------------------------------------------
print("[Serien: Sterne und Merkliste]")
pruefe(anon.post(f"/series/{S1}/rating", json={"rating": 8}).status_code == 401, "ohne Anmeldung 401")
pruefe(ca.post(f"/series/{S1}/rating", json={"rating": 11}).status_code == 400, "11 -> 400")
pruefe(ca.post("/series/ff00ff00ff00ff00ff00ff00ff00ff00/rating", json={"rating": 8}).status_code == 404,
       "unbekannte Serie -> 404")
vorher = len(jf.schreibende())
r = ca.post(f"/series/{S1}/rating", json={"rating": 8})
pruefe(r.status_code == 200 and r.json()["rating"] == 8 and r.json()["jellyfin_synced"], f"8 gesetzt ({r.json()})")
with get_session() as s:
    pruefe(s.get(SeriesProgress, (A, S1)).user_rating == 8, "lokal in SeriesProgress.user_rating")
pruefe(jf.ud(JA, S1).get("Rating") == 8 and len(jf.schreibende()) == vorher + 1, "nach Jellyfin gespiegelt")
pruefe(ca.get(f"/series/{S1}/detail").json()["watch_state"]["user_rating"] == 8, "Serienseite zeigt 8")
r = ca.post(f"/series/{S1}/rating", json={"rating": None})
pruefe(r.status_code == 200 and "Rating" not in jf.ud(JA, S1), "entfernen: lokal und in Jellyfin")
with get_session() as s:
    pruefe(s.get(SeriesProgress, (A, S1)).user_rating is None, "lokal entfernt")
    pruefe(s.get(SeriesProgress, (A, S1)).state == "watching", "Fortschritt bleibt unberuehrt")
ca.post(f"/watchlist/{S2}", json={"on": True, "media_type": "series"})
pruefe(ca.get(f"/series/{S2}/detail").json()["watch_state"]["watchlist"] is True, "Serie gemerkt")
pruefe(cb.get(f"/series/{S2}/detail").json()["watch_state"]["watchlist"] is False, "B: nicht gemerkt")

# ---------------------------------------------------------------------------
print("[Serien: Filter]")


def serien(c, **p):
    r = c.get("/series", params=p)
    return r.status_code, sorted(it["id"] for it in r.json().get("items", [])) if r.status_code == 200 else []


sp_setzen(A, S2, state="completed", episodes_watched=1, total_episodes=1, is_favorite=True)
pruefe(serien(ca, fortschritt="angefangen")[1] == [S1], "angefangen: S1")
pruefe(serien(ca, fortschritt="durch")[1] == [S2], "durchgeschaut: S2")
pruefe(serien(ca, fortschritt="neu")[1] == [], "nie angefangen: keine")
pruefe(serien(cb, fortschritt="neu")[1] == sorted([S1, S2]), "B: beide nie angefangen")
pruefe(serien(ca, fortschritt="kaputt")[0] == 422, "unbekannter Fortschritt -> 422")
pruefe(serien(ca, decade=2010)[1] == sorted([S1, S2]) and serien(ca, decade=2000)[1] == [],
       "Jahrzehnt 2010er beide, 2000er keine")
with get_session() as s:
    x = s.get(Series, S1)
    x.audio_languages = "en,de"
    s.add(x)
    y = s.get(Series, S2)
    y.audio_languages = "den"
    s.add(y)
    s.commit()
pruefe(serien(ca, audio_lang="de")[1] == [S1], "deutscher Ton: nur S1 (nicht 'den')")
pruefe(serien(ca, favorites_only="true")[1] == [S2], "Favoriten: S2")
pruefe(serien(ca, watchlist_only="true")[1] == [S2] and serien(cb, watchlist_only="true")[1] == [],
       "Merkliste: S2 bei A, nichts bei B")
pruefe(serien(ca, fortschritt="durch", favorites_only="true", decade=2010)[1] == [S2], "Filter kombiniert")
r = ca.get("/series", params={"limit": 50}).json()
pruefe(all("user_rating" in it["progress"] for it in r["items"]), "Liste traegt user_rating im Fortschritt")
r = ca.get("/recommendations/mood", params={"q": "Abenteuer im Weltraum mit Crew", "media_type": "series"})
pruefe(r.status_code == 200 and all(it["media_type"] == "series" for it in r.json()["results"]),
       "KI-Suche mit media_type=series liefert nur Serien")

# ---------------------------------------------------------------------------
print("[Bis X Minuten mit Folgen]")
d = ca.get("/recommendations/by-time", params={"minutes": 60}).json()
pruefe([f["series_id"] for f in d["folgen"]] == [S1], f"60 min: naechste Folge von S1 ({d['folgen']})")
f = d["folgen"][0] if d["folgen"] else {}
pruefe(f.get("runtime_min") == 45 and f.get("geschaetzt") is False and f.get("label") == "S1E1"
       and f.get("episode_id") == E1, "Laenge der Folge selbst, Etikett, Folgen-ID")
pruefe(ca.get("/recommendations/by-time", params={"minutes": 40}).json()["folgen"] == [],
       "40 min: 45-Minuten-Folge passt nicht")
pruefe(cb.get("/recommendations/by-time", params={"minutes": 60}).json()["folgen"] == [], "B: keine laufende Serie")
sp_setzen(A, S1, coq_entscheidung="drop", coq_folgen=1)
pruefe(ca.get("/recommendations/by-time", params={"minutes": 60}).json()["folgen"] == [], "'Weg' -> keine Folge")
sp_setzen(A, S1, coq_entscheidung="", coq_folgen=0, state="abandoned")
pruefe(ca.get("/recommendations/by-time", params={"minutes": 60}).json()["folgen"] == [],
       "liegengelassen ohne 'Weitermachen' -> keine Folge")
sp_setzen(A, S1, coq_entscheidung="keep", coq_folgen=1)
pruefe(len(ca.get("/recommendations/by-time", params={"minutes": 60}).json()["folgen"]) == 1,
       "liegengelassen mit 'Weitermachen' -> Folge")
sp_setzen(A, S1, coq_entscheidung="", coq_folgen=0, state="watching")

# ---------------------------------------------------------------------------
print("[Inhaltsfilter]")
pruefe(IF.ist_heikel(["Dokumentarfilm"], "Die Geschichte eines Missbrauchs."), "Doku + Missbrauch")
pruefe(IF.ist_heikel(["Dokumentarfilm", "Krimi"], "Ein Finanzbetrug."), "Doku + Krimi")
pruefe(IF.ist_heikel("Documentary,Crime", ""), "englische Genres, als Text")
pruefe(IF.ist_heikel(["Documentary"], "", "The Making of a Murderer"), "Stichwort im Titel")
pruefe(IF.ist_heikel(["Dokumentarfilm"], "Ein Serienmörder wird gejagt."), "Serienmörder (Wortanfang)")
pruefe(not IF.ist_heikel(["Dokumentarfilm"], "Tiere in der Savanne."), "Natur-Doku nicht")
pruefe(not IF.ist_heikel(["Krimi"], "Ein Mord am Hafen."), "Spielfilm-Krimi nicht")
pruefe(not IF.ist_heikel(["Dokumentarfilm"], "Ein Gourmet-Abenteuer in Mordwinien."), "'Mordwinien' ist kein Mord")
pruefe(not IF.ist_heikel(["Dokumentarfilm"], "Ein Leben voller Bergmord-Legenden? Nein: Bergwandern."),
       "kein Treffer mitten im Wort")
pruefe(IF.ist_heikel(["Dokumentarfilm"], "Der Mordfall, der ein Land bewegte.")
       and IF.ist_heikel(["Dokumentarfilm"], "Die Morde von 1998."), "Mordfall, Morde")
pruefe(IF.doku_gefragt("eine Doku über Verbrechen") and IF.doku_gefragt("True Crime bitte")
       and not IF.doku_gefragt("spannender Krimi"), "doku_gefragt")
pruefe(IF.heikle_ids([D1, D2, H1, S1]) == {D1}, "heikle_ids aus dem Katalog")
pruefe(ids_aus(IF.ohne_heikles([{"movie_id": D1}, {"movie_id": D2}])) == [D2], "ohne_heikles schlaegt nach")
pruefe(len(IF.ohne_heikles([{"movie_id": D1}], erlaubt=True)) == 1, "erlaubt: alles bleibt")
profil = build_profile(A)
kand = ids_aus(R.daily_candidates(A, profil, set()))
pruefe(D1 not in kand and D2 in kand, f"Tagesauswahl: ohne D1, Natur-Doku bleibt ({len(kand)})")
raus = ids_aus(R._exploration_picks(A, profil, set(), n=20))
pruefe(D1 not in raus, "Raus aus der Blase ohne D1")
zeit = ca.get("/recommendations/by-time", params={"minutes": 200, "k": 20}).json()["results"]
pruefe(D1 not in ids_aus(zeit) and len(zeit) > 3, "Bis X Minuten ohne D1")
q = ca.post("/recommendations/quiz", json={"mood": "thoughtful", "familiarity": "unseen"}).json()
pruefe(D1 not in ids_aus(q["results"]), "Entdecken ohne Genre: ohne D1")
quiz_pool = R.quiz_recommend(A, {"mood": "thoughtful", "genre": "Dokumentarfilm"}, n=5)
pruefe(D1 in ids_aus(quiz_pool["results"]), f"Entdecken mit Genre Dokumentarfilm: D1 erlaubt ({ids_aus(quiz_pool['results'])})")
m = ca.get("/recommendations/mood", params={"q": "Missbrauch und Opfer", "k": 20}).json()
pruefe(D1 not in ids_aus(m["results"]), "Stimmungssuche ohne Doku-Wunsch: ohne D1")
m = ca.get("/recommendations/mood", params={"q": "eine Doku über Missbrauch und Opfer", "k": 20}).json()
pruefe(D1 in ids_aus(m["results"]), "Stimmungssuche mit 'Doku': D1 erlaubt")
import gemeinsam  # noqa: E402
g = gemeinsam.vorschlaege(A, [B], k=20)
pruefe(D1 not in ids_aus(g["results"]), "Gemeinsam ohne Stimmung: ohne D1")
g = gemeinsam.vorschlaege(A, [B], stimmung="Missbrauch und Opfer", k=20)
pruefe(D1 not in ids_aus(g["results"]), "Gemeinsam mit Stimmung ohne Doku-Wunsch: ohne D1")

# ---------------------------------------------------------------------------
print("[Stimmungssuche: Woerter im Inhalt]")
R._katalog_verwerfen()
w = R.inhaltswoerter("Ich suche einen spannenden Film über einen Bankraub mit Krimi")
pruefe("bankraub" in w and "film" not in w and "krimi" not in w and "suche" not in w,
       f"Inhaltswoerter ohne Fuell-, Allgemein- und Genre-Woerter ({w})")
kat = R._katalog_texte()
b = R._begriffe("bankraub", kat)
pruefe(any(g == 1.0 for _m, g in b), "Bankraub: Volltreffer-Begriff")
b2 = R._begriffe("juwelenraub", kat)
pruefe(b2 and all(g < 1.0 for _m, g in b2) and any(m.pattern.endswith("raub") for m, _g in b2),
       f"Juwelenraub: nur der Teil 'raub' ({[m.pattern for m, _ in b2]})")
pruefe(R._begriffe("weltraum", kat) == [], "haeufiges Wort (Weltraum, 6 Titel) zaehlt nicht")
alt_h, alt_m = R.INHALT_HAEUFIG, R.INHALT_HAEUFIG_MIN
R.INHALT_HAEUFIG, R.INHALT_HAEUFIG_MIN = 0.0, 0
pruefe(R._begriffe("bankraub", kat) == [], "Seltenheitsregel greift (Schwelle 0 -> nichts)")
R.INHALT_HAEUFIG, R.INHALT_HAEUFIG_MIN = alt_h, alt_m
m = ca.get("/recommendations/mood", params={"q": "ein Film über einen Bankraub", "k": 12}).json()
pruefe(ids_aus(m["results"])[:1] == [H1], f"'Bankraub' -> Heist-Film vorn ({[i[:4] for i in ids_aus(m['results'])]})")
treffer = next((it for it in m["results"] if it["movie_id"] == H1), {})
pruefe(treffer.get("inhalt_treffer") == 1.0, "inhalt_treffer = 1 beim Volltreffer")
m2 = ca.get("/recommendations/mood", params={"q": "ein Film über einen Juwelenraub", "k": 12}).json()
t2 = next((it for it in m2["results"] if it["movie_id"] == H1), {})
pruefe(0 < (t2.get("inhalt_treffer") or 0) < 1, f"Zusammensetzung: Teiltreffer ({t2.get('inhalt_treffer')})")
dazu = R._inhalt_nachholen(R._inhalt_vorbereiten("Bankraub"), set(), None, set())
pruefe(dazu == [H1], "Nachholen: Titel mit Volltreffer ausserhalb des Fensters")
pruefe(R._inhalt_nachholen(R._inhalt_vorbereiten("Bankraub"), set(), "series", set()) == [],
       "Nachholen beachtet den Typ")
pruefe(R._inhalt_nachholen(R._inhalt_vorbereiten("Bankraub"), set(), None, {H1}) == [],
       "Nachholen laesst Verborgenes weg")
roh = {r_["movie_id"]: r_["score"] for r_ in embeddings.search_by_text("Bankraub Berlin", k=30)}
ts = embeddings.text_scores("Bankraub Berlin", [H1, M2])
pruefe(ts.get(H1) == roh.get(H1) and ts.get(M2) == roh.get(M2), f"text_scores = score der Suche ({ts})")

# ---------------------------------------------------------------------------
print("[Aehnliche Filme]")
r = ca.get(f"/recommendations/similar/{M2}", params={"k": 6}).json()
alle = r["similar"] + r["unseen_only"]
pruefe(alle and all(isinstance(it.get("aehnlich"), int) for it in alle), "jeder Treffer hat eine Prozentzahl")
pruefe(all(it["media_type"] == "movie" for it in alle), "nur Filme (keine Serie, keine Folge)")
werte = [it["aehnlich"] for it in r["unseen_only"]]
pruefe(werte == sorted(werte, reverse=True), f"absteigend nach Aehnlichkeit ({werte})")
pos = {it["movie_id"]: i for i, it in enumerate(r["similar"])}
pruefe(M6 in pos and (M3 not in pos or pos[M6] < pos[M3]), "Science-Fiction vor Liebesfilm bei Sternenstaub")
pruefe(cb.get(f"/recommendations/similar/{X}").json()["similar"] == [], "gesperrter Ausgangsfilm: nichts")
pruefe(X not in ids_aus(cb.get(f"/recommendations/similar/{M1}").json()["similar"]), "gesperrter Nachbar fehlt")
basis = {"genres": ["Krimi"], "collection_ids": ["c1"], "directors": ["R"], "actors": ["a", "b"]}
s_ = embeddings.skala()
breite = R.AEHNLICH_BREITE * (s_["mood_ceil"] - s_["mood_floor"])
pruefe(R._aehnlich_prozent(basis, dict(basis), 0.5 + breite, 0.5) == 100, "gleiche Reihe, Genres, Inhalt -> 100")
pruefe(R._aehnlich_prozent(basis, {"genres": ["Western"]}, 0.5, 0.5) == 0, "nichts gemeinsam -> 0")
nur_genre = R._aehnlich_prozent(basis, {"genres": ["Krimi"]}, 0.5, 0.5)
mit_regie = R._aehnlich_prozent(basis, {"genres": ["Krimi"], "directors": ["R"]}, 0.5, 0.5)
pruefe(nur_genre == 25 and 35 <= mit_regie <= 36, f"Genres gleich 25, mit Regie 35-36 ({nur_genre}/{mit_regie})")
pruefe(R._aehnlich_prozent(basis, {"actors": ["b", "a", "c"]}, 0.5, 0.5) == 6, "zwei Hauptrollen -> 6")

# ---------------------------------------------------------------------------
print("[Entdecken: Stimmung absolut, Profil waehlt mit]")
alt_profil = embeddings.profile_all_similarities
oben = s_["mood_ceil"] + R.QUIZ_OBEN * (s_["mood_ceil"] - s_["mood_floor"])
unten = s_["mood_floor"] - R.QUIZ_UNTEN * (s_["mood_ceil"] - s_["mood_floor"])
embeddings.profile_all_similarities = lambda uid: {"p1": 0.70, "p2": 0.38}
try:
    w_ = R._quiz_bewerten(A, [{"movie_id": "p1", "score": 0.45}, {"movie_id": "p2", "score": 0.47},
                              {"movie_id": "p3", "score": oben + 0.1}, {"movie_id": "p4", "score": unten - 0.1}])
finally:
    embeddings.profile_all_similarities = alt_profil
pruefe(w_["p3"][1] == 100 and w_["p4"][1] == 0, "Stimmung absolut: ueber der Skala 100, darunter 0")
pruefe(w_["p1"][1] == round((0.45 - unten) / (oben - unten) * 100), "Stimmung = Lage auf der festen Skala")
pruefe(w_["p1"][2] == 100 and w_["p2"][2] == 0 and w_["p3"][2] == 50, "Profil: Passung, ohne Wert 50")
pruefe(w_["p1"][0] > w_["p2"][0], "besseres Profil schlaegt knapp bessere Stimmung")
pruefe(w_["p4"][0] < 0, "Rang auch unter der Skala noch geordnet (unbeschnitten)")
q = ca.post("/recommendations/quiz", json={"mood": "exciting"}).json()
pruefe(q["results"] and all(0 <= it["stimmung_score"] <= 100 and 0 <= it["profil_score"] <= 100
                            for it in q["results"]), "Endpunkt: Werte im Bereich")
pruefe(all(it["match_score"] == round(R.QUIZ_STIMMUNG * it["stimmung_score"]
                                      + (1 - R.QUIZ_STIMMUNG) * it["profil_score"]) for it in q["results"]),
       "Zahl = 60 % Stimmung + 40 % Profil")
pruefe(not (len(q["results"]) > 1 and len({it["stimmung_score"] for it in q["results"]}) == 1
            and q["results"][0]["stimmung_score"] == 100), "nicht mehr automatisch 100 % fuer den besten")

ende()
