"""Test Paket 3 (Rest-Liste 24.11.2026): Bewerten neu + Quick Start.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_paket3.py

Geprueft:
  * Migration 012 (user_rating fuer Serien) auf altem Schema und doppelt
  * Stapel: gesehen/kennst/start/serien, Sichtbarkeit, ohne, n, falscher
    Modus, ohne Anmeldung; Signal "Kenne ich nicht" senkt das Jahrzehnt
  * Antworten: "kenne ich" markiert in Jellyfin als gesehen (altes Datum),
    Wertung 2/8/10, Liebe ich -> Favorit, Nicht meins -> kein Favorit;
    schon gesehen -> nicht noch einmal markiert; Serien ohne Markieren
  * Rueckgaengig: alles zurueck, auch in Jellyfin; Token nur einmal, nur
    fuers eigene Konto; Jellyfin inzwischen geaendert -> gesehen bleibt
  * Verborgener Titel: 404 ohne Schreibzugriff; Jellyfin-Fehler -> lokal
    gespeichert mit Warnung
  * Wertung entfernen, Favorit, Meine Bewertungen (nur Sichtbares)
  * Quick Start: neues Konto ja, ab 10 Signalen nein
  * Serien-Wertung: Gewicht im Profil, Sync liest Rating aus Jellyfin
"""
from _aufbau import *  # noqa: F401,F403
from _aufbau import pruefe, ende, starten, client, JA, JB, JC, M1, M2, M3, M4, M5, M6, M7, M8, M9, M10, X, S1, S2, E1, JF_HOST

import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import httpx  # noqa: E402

jetzt_alt = "2026-10-01T20:00:00.0000000Z"
jf, ids = starten({
    (JA, M1): {"Played": True, "PlayCount": 1, "LastPlayedDate": jetzt_alt},
    (JA, M2): {"Played": True, "PlayCount": 1, "LastPlayedDate": jetzt_alt, "Rating": 8},
    (JA, M4): {"IsFavorite": True},
    (JA, E1): {"Played": True, "PlayCount": 1, "LastPlayedDate": jetzt_alt},
    (JB, M2): {"Played": True, "PlayCount": 1, "LastPlayedDate": jetzt_alt},
})
A, B, C = ids["A"], ids["B"], ids["C"]

import bewerten  # noqa: E402
import migrations  # noqa: E402
import sync  # noqa: E402
import user_profile as UP  # noqa: E402
from database import Movie, SeriesProgress, WatchState, get_session  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

# --- Jellyfin nimmt jetzt auch Schreibzugriffe an ----------------------------
fehler_pfade: set[str] = set()
_lesen = type(jf).__call__


def _jf(self, request):
    if request.method not in ("POST", "DELETE") or request.url.host != JF_HOST:
        return _lesen(self, request)
    self.anfragen.append(request)
    pfad, p = request.url.path, request.url.params
    uid = p.get("userId")
    if any(pfad.startswith(f) for f in fehler_pfade):
        return httpx.Response(500, request=request)
    teile = pfad.strip("/").split("/")
    if teile[0] == "UserPlayedItems":
        ud = self.ud(uid, teile[1])
        if request.method == "POST":
            ud.update(Played=True, PlayCount=ud.get("PlayCount", 0) + 1, PlaybackPositionTicks=0,
                      LastPlayedDate=p.get("datePlayed"))
        else:
            ud.update(Played=False, PlayCount=0, PlaybackPositionTicks=0)
            ud.pop("LastPlayedDate", None)
        return httpx.Response(200, request=request, json=dict(ud))
    if teile[0] == "UserItems" and teile[2] == "UserData":
        self.ud(uid, teile[1]).update(json.loads(request.content or b"{}"))
        return httpx.Response(200, request=request, json=dict(self.ud(uid, teile[1])))
    if teile[0] == "UserItems" and teile[2] == "Rating":
        ud = self.ud(uid, teile[1])
        ud.pop("Rating", None)
        ud.pop("Likes", None)
        return httpx.Response(200, request=request, json=dict(ud))
    if teile[0] == "UserFavoriteItems":
        self.ud(uid, teile[1])["IsFavorite"] = request.method == "POST"
        return httpx.Response(200, request=request, json=dict(self.ud(uid, teile[1])))
    return httpx.Response(404, request=request)


type(jf).__call__ = _jf

ca, cb, cc = client(A), client(B), client(C)


def ws(uid, mid):
    with get_session() as s:
        return s.get(WatchState, (uid, mid))


def sp(uid, sid):
    with get_session() as s:
        return s.get(SeriesProgress, (uid, sid))


def schreib_anzahl():
    return len(jf.schreibende())


def antwort(c, item, antwort_, gesehen=False, typ="movie"):
    return c.post("/bewerten/antwort", json={"id": item, "typ": typ, "antwort": antwort_, "gesehen": gesehen})


def ids_von(r):
    return [k["id"] for k in r.json().get("karten", [])]


print("[Migration 012]")
alt = create_engine("sqlite://")
with alt.begin() as conn:
    conn.execute(text("CREATE TABLE seriesprogress (user_id INTEGER, series_id TEXT, state TEXT)"))
    conn.execute(text("INSERT INTO seriesprogress VALUES (1, 'x', 'watching')"))
    erst = migrations._m012_serien_bewertung(conn)
    zweit = migrations._m012_serien_bewertung(conn)
    spalten = [r[1] for r in conn.execute(text("PRAGMA table_info(seriesprogress)")).fetchall()]
    zeile = conn.execute(text("SELECT state, user_rating FROM seriesprogress")).fetchone()
pruefe(erst == "ergaenzt" and zweit == "bereits vorhanden", f"altes Schema: ergaenzt, danach nichts ({erst}/{zweit})")
pruefe("user_rating" in spalten and tuple(zeile) == ("watching", None), "Spalte da, bestehende Zeile unveraendert")
pruefe(any(v == 12 for v, _d, _f in migrations.MIGRATIONS), "Migration 12 registriert")
with get_session() as s:
    pruefe(s.exec(text("SELECT count(*) FROM schema_migration WHERE version = 12")).one()[0] == 1,
           "Migration 12 in der Test-Datenbank angewandt")

print("[Stapel]")
r = ca.get("/bewerten/stapel", params={"modus": "gesehen"})
pruefe(r.status_code == 200 and ids_von(r) == [M1] and r.json()["rest"] == 1,
       f"gesehen: nur gesehen und unbewertet ({ids_von(r)})")
r = ca.get("/bewerten/stapel", params={"modus": "kennst", "n": 30})
k = ids_von(r)
pruefe(M1 not in k and M2 not in k and X in k and M4 in k and r.json()["rest"] == len(k),
       f"kennst A: ungesehen, unbewertet, X sichtbar ({len(k)} Karten)")
kb = ids_von(cb.get("/bewerten/stapel", params={"modus": "kennst", "n": 30}))
pruefe(X not in kb and M2 not in kb and M1 in kb, "kennst B: X verborgen, eigener Sehstand")
ks = ids_von(ca.get("/bewerten/stapel", params={"modus": "start", "n": 30}))
pruefe(M1 in ks and M2 not in ks and len(ks) == len(k) + 1, "start: auch Gesehenes ohne Wertung")
k2 = ids_von(ca.get("/bewerten/stapel", params={"modus": "kennst", "n": 30, "ohne": f"{M3},{M5}"}))
pruefe(M3 not in k2 and M5 not in k2 and len(k2) == len(k) - 2, "ohne: schon Gezeigtes faellt heraus")
r = ca.get("/bewerten/stapel", params={"modus": "kennst", "n": 2})
pruefe(len(ids_von(r)) == 2 and r.json()["rest"] == len(k), "n begrenzt die Karten, rest zaehlt alle")
karte = r.json()["karten"][0]
pruefe({"id", "typ", "name", "year", "genres", "poster_url", "played", "favorite", "user_rating"} <= set(karte)
       and karte["poster_url"] == f"/image/{karte['id']}", "Karte hat die Felder der Seite")
pruefe(ca.get("/bewerten/stapel", params={"modus": "quatsch"}).status_code == 422, "falscher Modus: 422")
pruefe(ca.get("/bewerten/stapel", params={"modus": "kennst", "n": 31}).status_code == 422, "n > 30: 422")
from starlette.testclient import TestClient  # noqa: E402
import main  # noqa: E402
anonym = TestClient(main.app)
pruefe(anonym.get("/bewerten/stapel").status_code == 401 and anonym.get("/bewerten/meine").status_code == 401
       and anonym.post("/bewerten/antwort", json={"id": M3, "antwort": "mag_ich"}).status_code == 401,
       "ohne Anmeldung: 401")
# Der nachgestellte Folgenabruf kennt das Konto nicht (UserId statt userId),
# deshalb den Serienstand hier direkt setzen.
with get_session() as s:
    z = s.get(SeriesProgress, (A, S1)) or SeriesProgress(user_id=A, series_id=S1)
    z.state, z.last_played = "watching", datetime.utcnow()
    s.add(z)
    s.commit()
r = ca.get("/bewerten/stapel", params={"modus": "serien"})
pruefe(ids_von(r)[:1] == [S1] and set(ids_von(r)) == {S1, S2}
       and r.json()["karten"][0]["state"] not in (None, "not_started"),
       f"serien: angefangene zuerst ({[(k['name'], k['state']) for k in r.json()['karten']]})")
r = ca.get("/bewerten/stapel", params={"modus": "kennst", "unbekannt": f"{M8},{M10}", "ohne": f"{M8},{M10}"})
pruefe(r.status_code == 200 and not {M8, M10} & set(ids_von(r)), "unbekannt wird angenommen")
titel = {M8: (2012, ["Science Fiction"])}
ohne_sig = bewerten._Signale(titel, [], [], [], []).wert(2015, ["Krimi"], 7.0)
mit_sig = bewerten._Signale(titel, [], [], [], [M8]).wert(2015, ["Krimi"], 7.0)
anders = bewerten._Signale(titel, [], [], [], [M8]).wert(1985, ["Krimi"], 7.0)
pruefe(mit_sig < ohne_sig and anders == ohne_sig, "Kenne ich nicht: dasselbe Jahrzehnt rueckt nach hinten")
mag = bewerten._Signale({M2: (1990, ["Science Fiction"])}, [M2], [M2], [], []).wert(1990, ["Science Fiction"], 7.0)
pruefe(mag > ohne_sig, "Mag ich: Genre und Jahrzehnt ruecken nach vorn")

print("[altes Datum]")
j = datetime(2026, 11, 24, 18, 0, 0)
pruefe(bewerten.altes_datum(None, j) == j - timedelta(days=730), "ohne Jahr: zwei Jahre zurueck")
pruefe(bewerten.altes_datum(1985, j) == j - timedelta(days=730), "alter Film: zwei Jahre zurueck")
pruefe(bewerten.altes_datum(2026, j) == datetime(2026, 1, 1, 12), "neuer Film: nicht vor seinem Jahr")
pruefe(bewerten.altes_datum(2030, j) == j, "Jahr in der Zukunft: nie nach jetzt")

print("[Antworten]")
vorher = schreib_anzahl()
r = antwort(ca, M3, "mag_ich", gesehen=True)
d = r.json()
ud = jf.ud(JA, M3)
erwartet = (datetime.utcnow() - timedelta(days=730)).date().isoformat()
pruefe(r.status_code == 200 and d["user_rating"] == 8 and d["als_gesehen_markiert"] and d["jellyfin_ok"]
       and not d["favorite"], f"kennst + Mag ich: 8, als gesehen markiert ({d})")
pruefe(ud.get("Played") and ud.get("Rating") == 8 and str(ud.get("LastPlayedDate", "")).startswith(erwartet),
       f"Jellyfin: gesehen mit altem Datum und Wertung ({ud.get('LastPlayedDate')})")
w = ws(A, M3)
pruefe(w.played and w.user_rating == 8, "lokal: gesehen und 8")
markier = [q for q in jf.schreibende()[vorher:] if q.url.path.startswith("/UserPlayedItems/")]
pruefe(len(markier) == 1 and markier[0].url.params.get("datePlayed", "").startswith(erwartet),
       "genau ein Markieren mit datePlayed")
tok = d["token"]
pruefe(cb.post("/bewerten/rueckgaengig", json={"token": tok}).status_code == 410, "fremdes Konto: Token gilt nicht (410)")
r = ca.post("/bewerten/rueckgaengig", json={"token": tok})
ud, w = jf.ud(JA, M3), ws(A, M3)
pruefe(r.status_code == 200 and r.json()["gesehen_zurueck"] is True and r.json()["user_rating"] is None,
       f"Rueckgaengig: ok ({r.json()})")
pruefe(not ud.get("Played") and "Rating" not in ud and not ud.get("PlayCount"), "Jellyfin: wieder ungesehen, ohne Wertung")
pruefe(not w.played and w.user_rating is None, "lokal: wieder ungesehen, ohne Wertung")
pruefe(ca.post("/bewerten/rueckgaengig", json={"token": tok}).status_code == 410, "Token nur einmal (410)")
pruefe(ca.post("/bewerten/rueckgaengig", json={"token": "gibtsnicht"}).status_code == 410, "unbekanntes Token: 410")

r = antwort(ca, M5, "liebe_ich", gesehen=True)
d, ud = r.json(), jf.ud(JA, M5)
pruefe(d["user_rating"] == 10 and d["favorite"] and ud.get("IsFavorite") and ud.get("Rating") == 10 and ud.get("Played"),
       "Liebe ich: 10, Favorit, gesehen - auch in Jellyfin")
ca.post("/bewerten/rueckgaengig", json={"token": d["token"]})
ud, w = jf.ud(JA, M5), ws(A, M5)
pruefe(not ud.get("IsFavorite") and not ud.get("Played") and "Rating" not in ud and not w.is_favorite and not w.played,
       "Rueckgaengig: Favorit, gesehen und Wertung zurueck")

r = antwort(ca, M4, "nicht_meins")
d, ud = r.json(), jf.ud(JA, M4)
pruefe(d["user_rating"] == 2 and not d["favorite"] and not d["als_gesehen_markiert"] and not ud.get("IsFavorite")
       and not ud.get("Played") and ud.get("Rating") == 2, "Nicht meins auf Favorit: 2, Favorit weg, ohne gesehen=nicht markiert")
ca.post("/bewerten/rueckgaengig", json={"token": d["token"]})
pruefe(jf.ud(JA, M4).get("IsFavorite") and ws(A, M4).is_favorite and ws(A, M4).user_rating is None,
       "Rueckgaengig: Favorit wieder da, Wertung weg")

vorher = schreib_anzahl()
r = antwort(ca, M1, "mag_ich", gesehen=True)
neu = jf.schreibende()[vorher:]
pruefe(r.json()["user_rating"] == 8 and not r.json()["als_gesehen_markiert"]
       and not any(q.url.path.startswith("/UserPlayedItems/") for q in neu)
       and jf.ud(JA, M1).get("PlayCount") == 1, "schon gesehen: nicht noch einmal markiert")

vorher = schreib_anzahl()
r = antwort(ca, S2, "liebe_ich", gesehen=True, typ="series")
neu = jf.schreibende()[vorher:]
p = sp(A, S2)
pruefe(r.status_code == 200 and p.user_rating == 10 and p.is_favorite and jf.ud(JA, S2).get("Rating") == 10
       and jf.ud(JA, S2).get("IsFavorite") and not any(q.url.path.startswith("/UserPlayedItems/") for q in neu),
       "Serie: Wertung und Favorit, kein Markieren")
pruefe(S2 not in ids_von(ca.get("/bewerten/stapel", params={"modus": "serien"})), "bewertete Serie faellt aus dem Stapel")

vorher = schreib_anzahl()
pruefe(antwort(cb, X, "mag_ich", gesehen=True).status_code == 404, "verborgener Titel: 404")
pruefe(cb.post("/bewerten/entfernen", json={"id": X}).status_code == 404
       and cb.post("/bewerten/favorit", json={"id": X, "favorite": True}).status_code == 404,
       "verborgener Titel: entfernen/Favorit 404")
pruefe(schreib_anzahl() == vorher and ws(B, X) is None, "verborgener Titel: nichts geschrieben")
pruefe(antwort(ca, M6, "super").status_code == 400, "unbekannte Antwort: 400")
pruefe(antwort(ca, M6, "mag_ich", typ="episode").status_code == 404, "unbekannter Typ: 404")
pruefe(antwort(ca, "0f" * 16, "mag_ich").status_code == 404, "unbekannter Film: 404")

fehler_pfade.add("/UserItems/")
r = antwort(ca, M6, "mag_ich")
fehler_pfade.clear()
pruefe(r.status_code == 200 and r.json()["jellyfin_ok"] is False and ws(A, M6).user_rating == 8,
       "Jellyfin scheitert: lokal gespeichert, Warnung")
r = ca.post("/bewerten/entfernen", json={"id": M6, "typ": "movie"})
pruefe(r.status_code == 200 and r.json()["jellyfin_ok"] and ws(A, M6).user_rating is None, "Wertung entfernen")

r = antwort(ca, M7, "mag_ich", gesehen=True)
jf.ud(JA, M7)["PlayCount"] = 2          # inzwischen selbst noch einmal geschaut
u = ca.post("/bewerten/rueckgaengig", json={"token": r.json()["token"]}).json()
pruefe(u["gesehen_zurueck"] is False and jf.ud(JA, M7).get("Played") and ws(A, M7).played
       and "Rating" not in jf.ud(JA, M7) and ws(A, M7).user_rating is None,
       "Jellyfin inzwischen geaendert: gesehen bleibt, Wertung zurueck")

print("[Entfernen, Favorit, Meine]")
pruefe(jf.ud(JA, M1).get("Rating") == 8, "Vorbereitung: M1 hat 8")
r = ca.post("/bewerten/entfernen", json={"id": M1, "typ": "movie"})
pruefe(r.status_code == 200 and "Rating" not in jf.ud(JA, M1) and ws(A, M1).user_rating is None
       and ws(A, M1).played, "entfernen: Wertung weg (auch in Jellyfin), gesehen bleibt")
antwort(ca, M2, "liebe_ich")
ca.post("/bewerten/entfernen", json={"id": M2, "typ": "movie"})
pruefe(ws(A, M2).is_favorite and jf.ud(JA, M2).get("IsFavorite") and ws(A, M2).user_rating is None,
       "entfernen laesst den Favoriten stehen")
r = ca.post("/bewerten/favorit", json={"id": M9, "typ": "movie", "favorite": True})
pruefe(r.status_code == 200 and ws(A, M9).is_favorite and jf.ud(JA, M9).get("IsFavorite"), "Favorit setzen")
meine = ca.get("/bewerten/meine").json()["items"]
mi = {m["id"]: m for m in meine}
pruefe(meine[0]["id"] == M9, "Meine: juengste Aenderung zuerst")
pruefe({M9, M2, M4, S2} <= set(mi) and M1 not in mi and M3 not in mi and M5 not in mi,
       f"Meine: Bewertetes und Favoriten ({len(meine)})")
pruefe(mi[S2]["typ"] == "series" and mi[S2]["user_rating"] == 10 and mi[M4]["favorite"]
       and mi[M4]["user_rating"] is None, "Meine: Typ, Wertung, Favorit")
with get_session() as s:
    z = s.get(WatchState, (B, X)) or WatchState(user_id=B, movie_id=X)
    z.user_rating, z.is_favorite = 9.0, True
    s.add(z)
    s.commit()
mb = {m["id"] for m in cb.get("/bewerten/meine").json()["items"]}
pruefe(X not in mb, "Meine B: verborgener Titel fehlt, auch mit Wertung")

print("[Quick Start]")
pruefe(cc.get("/auth/me").json().get("schnellstart") is True, "neues Konto: Quick Start angeboten")


def setze(uid, mid, **felder):
    with get_session() as s:
        z = s.get(WatchState, (uid, mid)) or WatchState(user_id=uid, movie_id=mid)
        for k_, v in felder.items():
            setattr(z, k_, v)
        s.add(z)
        s.commit()


for mid in (M1, M2, M3, M4, M5, M6, M7, M8, M9):
    setze(C, mid, user_rating=8.0)
pruefe(bewerten.schnellstart_vorschlagen(C) is True, "9 Signale: noch angeboten")
setze(C, M10, is_favorite=True)
pruefe(cc.get("/auth/me").json().get("schnellstart") is False, "10 Signale: nicht mehr angeboten")

print("[Serien-Wertung]")
pruefe(UP._series_weight(SeriesProgress(user_id=1, series_id="x", state="completed", user_rating=2.0)) == UP.W_RATED_LOW,
       "Serie mit 2: Abneigung")
pruefe(UP._series_weight(SeriesProgress(user_id=1, series_id="x", state="completed", user_rating=8.0))
       == UP.W_SERIES_COMPLETED + UP.W_RATED_HIGH_BONUS, "Serie mit 8: Bonus")
pruefe(UP._series_weight(SeriesProgress(user_id=1, series_id="x", state="not_started", user_rating=None)) == 0.0,
       "Serie ohne alles: 0")
jf.ud(JB, S2)["Rating"] = 3
sync.sync_series_progress(B)
pruefe(sp(B, S2) is not None and sp(B, S2).user_rating == 3.0, "Sync liest die Serien-Wertung aus Jellyfin")
pruefe(S2 not in ids_von(cb.get("/bewerten/stapel", params={"modus": "serien"})), "Stapel B: Serie mit Wertung fehlt")
jf.ud(JB, S2).pop("Rating")
sync.sync_series_progress(B)
pruefe(sp(B, S2).user_rating is None, "Sync: Wertung in Jellyfin entfernt -> lokal weg")

print("[Englisch]")
ce = client(A, "en")
pruefe(ce.post("/bewerten/rueckgaengig", json={"token": "x"}).json().get("detail") == "This can no longer be undone.",
       "410 auf Englisch")

ende()
