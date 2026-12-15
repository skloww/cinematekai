"""Test Paket 9 (03.12.2026): Fehler und Kosmetik aus dem Nachtest.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_paket9.py

Geprueft:
  * Weiterschauen: "Teil X von Y" ist die Stelle in der Reihe (part_position),
    nicht "gesehene + 1"
  * invalidate_user_cache: Serie der Woche bleibt, die Fehlt-Liste bleibt mit
    Marke "profil_geaendert" (is_stale -> True); Tagesauswahl wie gehabt
  * weekly_series_pick: eine ausgeblendete Serie der Woche wird ersetzt
  * Wertung auf der Detailseite markiert den Film als gesehen (Datum weit
    zurueck); Wertung entfernen nimmt "gesehen" nicht zurueck
  * A-Z natuerlich (Zahlen als Zahlen, Gross/klein und Umlaute egal),
    Titelsuche: Reihe zusammen, nach Jahr
  * Filme: Merkliste-Filter (watchlist_only)
  * Bewerten-Stapel: Dokus/Kurzfilme hinten, Community-Wertung gedeckelt
  * Anbietername fuer Personen ohne Admin-Rechte (Domain / Heimserver)
  * Entdecken: genre_gelockert bei "Kinder + Horror"
  * Oberflaeche: *kursiv* im Chat ohne Sternchen; neue Texte in beiden
    Sprachen; Suche im Kopf; Admin-Hinweis; offene Staffel
"""
import _aufbau  # noqa: E402
from _aufbau import (pruefe, ende, starten, client, BACKEND, JA, JB, M2, M3, M5, M6, M9, S1)

import json  # noqa: E402
import subprocess  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

jf, ids = starten({
    (JA, M6): {"Played": True, "PlayCount": 1, "LastPlayedDate": "2025-06-01T20:00:00Z"},
})
A, B, C = ids["A"], ids["B"], ids["C"]

from sqlmodel import select  # noqa: E402
from database import (Collection, Movie, NotInterested, RecommendationCache, Watchlist,  # noqa: E402
                      WatchState, get_session)
import recommendations as R  # noqa: E402
import missing  # noqa: E402

ca = client(A)

print("[Weiterschauen: Teil X von Y]")
# Reihe aus Sternenstaub (1990), Mondbasis (1999), Weltraumfahrer (2020).
# A hat nur den dritten Teil gesehen -> naechster ist Teil 1, nicht "Teil 2".
with get_session() as s:
    s.add(Collection(id="c9" * 16, name="Weltraum-Reihe", movie_count=3))
    for mid in (M2, M9, M6):
        m = s.get(Movie, mid)
        m.collection_ids = "c9" * 16
        m.collection_names = "Weltraum-Reihe"
        s.add(m)
    s.commit()
r = ca.get("/home/continue-watching")
reihe = [it for it in r.json().get("items", []) if it.get("type") == "collection"]
pruefe(r.status_code == 200 and len(reihe) == 1, "Reihe steht in Weiterschauen")
if reihe:
    it = reihe[0]
    pruefe(it["id"] == M2 and it["part_position"] == 1, f"naechster Teil ist Teil 1 (war {it.get('part_position')})")
    pruefe(it["watched_count"] == 1 and it["total_count"] == 3, "1 von 3 gesehen")
seite = (BACKEND.parent / "frontend/src/routes/+page.svelte").read_text(encoding="utf-8")
pruefe("it.part_position ?? it.watched_count + 1" in seite, "Startseite nimmt part_position")

print("[Zwischenspeicher bei Profilaenderung]")
woche_key = f"u:{A}:weekly:2026-49"
fehlt_key = f"u:{A}:missing:de"
tag_key = f"u:{A}:daily:2026-12-03:de"
with get_session() as s:
    for key, payload in ((woche_key, {"series": {"movie_id": S1}}),
                         (fehlt_key, {"curated": True, "items": []}),
                         (tag_key, {"film_of_day": {"movie_id": M3}})):
        s.merge(RecommendationCache(key=key, payload_json=json.dumps(payload), created_at=datetime.utcnow()))
    s.commit()
pruefe(not missing.is_stale(A, sprache="de"), "kuratierte Fehlt-Liste ist vorher aktuell")
R.invalidate_user_cache(A, tagesauswahl=False)
with get_session() as s:
    woche, fehlt, tag = (s.get(RecommendationCache, k) for k in (woche_key, fehlt_key, tag_key))
pruefe(woche is not None, "Profilaenderung: Serie der Woche bleibt")
pruefe(fehlt is not None and json.loads(fehlt.payload_json).get("profil_geaendert") is True,
       "Profilaenderung: Fehlt-Liste bleibt, mit Marke")
pruefe(tag is not None, "Profilaenderung: Tagesauswahl bleibt")
pruefe(missing.is_stale(A, sprache="de"), "Fehlt-Liste mit Marke wird nachts neu gerechnet")
R.invalidate_user_cache(A)               # naechtlicher Lauf
with get_session() as s:
    woche, fehlt, tag = (s.get(RecommendationCache, k) for k in (woche_key, fehlt_key, tag_key))
pruefe(woche is not None and fehlt is not None, "Nachtlauf: Woche und Fehlt-Liste bleiben")
pruefe(tag is None, "Nachtlauf: Tagesauswahl weg")

print("[Serie der Woche ausgeblendet]")
with get_session() as s:
    for r_ in s.exec(select(RecommendationCache).where(RecommendationCache.key.like(f"u:{A}:weekly:%"))).all():
        s.delete(r_)
    s.commit()
erst = R.weekly_series_pick(A, "de")
sid = (erst.get("series") or {}).get("movie_id")
pruefe(sid is not None, "es gibt eine Serie der Woche")
if sid:
    pruefe((R.weekly_series_pick(A, "de").get("series") or {}).get("movie_id") == sid,
           "ohne Ausblenden bleibt sie stehen")
    with get_session() as s:
        s.add(NotInterested(user_id=A, item_id=sid, until=datetime.utcnow() + timedelta(days=60)))
        s.commit()
    danach = (R.weekly_series_pick(A, "de").get("series") or {}).get("movie_id")
    pruefe(danach != sid, "ausgeblendete Serie der Woche wird ersetzt")

print("[Wertung heisst gesehen]")
import jellyfin  # noqa: E402
geschrieben = []
jellyfin.nutzerdaten = lambda jf_user, item: {"Played": False, "PlayCount": 0}
def _markieren(jf_user, item, zeit):  # noqa: E302
    geschrieben.append((item, zeit))
    return {"Played": True, "PlayCount": 1, "LastPlayedDate": zeit.strftime("%Y-%m-%dT%H:%M:%SZ")}
jellyfin.als_gesehen_markieren = _markieren
r = ca.post(f"/movies/{M3}/rating", json={"rating": 8})
pruefe(r.status_code == 200 and r.json().get("als_gesehen_markiert") is True, "Antwort: als gesehen markiert")
with get_session() as s:
    ws = s.get(WatchState, (A, M3))
pruefe(ws is not None and ws.played and ws.user_rating == 8, "lokal gesehen und bewertet")
pruefe(geschrieben and geschrieben[0][1] < datetime.utcnow() - timedelta(days=300),
       "Datum weit zurueck (nicht 'zuletzt gesehen')")
n = len(geschrieben)
r = ca.post(f"/movies/{M3}/rating", json={"rating": None})
with get_session() as s:
    ws = s.get(WatchState, (A, M3))
pruefe(r.status_code == 200 and ws.played and ws.user_rating is None and len(geschrieben) == n,
       "Wertung entfernen laesst 'gesehen' stehen")
r = ca.post(f"/movies/{M6}/rating", json={"rating": 6})
pruefe(r.json().get("als_gesehen_markiert") is False and len(geschrieben) == n,
       "schon gesehen: nichts markiert")

print("[A-Z natuerlich, Titelsuche]")
from database import _natuerlich_schluessel as nk  # noqa: E402
liste = ["12 Years a Slave", "2 Fast 2 Furious", "Zorro", "der Pate", "Über den Wolken", "Alien"]
pruefe(sorted(liste, key=nk) == ["2 Fast 2 Furious", "12 Years a Slave", "Alien", "der Pate",
                                 "Über den Wolken", "Zorro"], "Schluessel: Zahlen, Gross/klein, Umlaut")
with get_session() as s:
    for mid, name in ((M5, "2 Tiere"), (M9, "12 Monde")):
        m = s.get(Movie, mid)
        m.name = name
        s.add(m)
    s.commit()
namen = [m["name"] for m in ca.get("/movies?sort=name&order=asc&limit=50").json()["items"]]
pruefe(namen.index("2 Tiere") < namen.index("12 Monde"), "Liste: '2 Tiere' vor '12 Monde'")
with get_session() as s:
    for mid, name, jahr in ((M2, "Ocean's Eleven", 2001), (M9, "Ocean's 13", 2007), (M6, "Ocean's 8", 2018)):
        m = s.get(Movie, mid)
        m.name, m.year, m.collection_names = name, jahr, "Ocean's Reihe"
        s.add(m)
    s.commit()
namen = [m["name"] for m in ca.get("/movies?q=Ocean&limit=12").json()["items"]]
pruefe(namen[:3] == ["Ocean's Eleven", "Ocean's 13", "Ocean's 8"], f"Suche 'Ocean' nach Jahr: {namen[:3]}")

print("[Merkliste-Filter Filme]")
with get_session() as s:
    s.add(Watchlist(user_id=A, item_id=M3, media_type="movie"))
    s.commit()
items = ca.get("/movies?watchlist_only=true&limit=50").json()["items"]
pruefe([m["id"] for m in items] == [M3], "nur der gemerkte Film")
pruefe(len(client(B).get("/movies?watchlist_only=true&limit=50").json()["items"]) == 0,
       "fremde Merkliste zaehlt nicht")

print("[Bewerten-Stapel: bekannte Filme zuerst]")
import bewerten  # noqa: E402
doku = Movie(id="ab" * 16, name="Doku", genres="Dokumentarfilm", runtime_min=50, community_rating=9.2)
reihe_film = Movie(id="ac" * 16, name="Teil", genres="Action", runtime_min=110, collection_ids="x")
pruefe(bewerten._bekanntheit(doku, 0) < -0.5 and bewerten._bekanntheit(reihe_film, 2) > 0.3,
       "Doku/Kurzfilm hinten, Reihe + im Haushalt gesehen vorn")

print("[Anbietername fuer Personen]")
import anbieter  # noqa: E402
pruefe(anbieter.dienstname("custom", "https://integrate.api.nvidia.com/v1") == "nvidia.com",
       "eigener Anbieter: Domain")
pruefe(anbieter.dienstname("custom", "http://192.168.1.10:11434", "de") == "Heimserver"
       and anbieter.im_heimnetz("http://nas.home:8080"), "Heimnetz ohne Adresse")
pruefe(anbieter.dienstname("arliai", "https://api.arliai.com") == "ArliAI", "Vorlage behaelt Namen")

print("[Entdecken: Genre gelockert]")
r = ca.post("/recommendations/quiz", json={"media_type": "movie", "mood": "exciting", "time_bucket": "any",
                                            "familiarity": "surprise", "company": "kids", "genre": "Horror"})
d = r.json()
pruefe(r.status_code == 200 and "genre_gelockert" in d, "Feld genre_gelockert da")
if d.get("results"):
    pruefe(d["genre_gelockert"] is True, "Kinder + Horror: gelockert gemeldet")

print("[Oberflaeche]")
FE = BACKEND.parent / "frontend/src"
js = """
import('%s').then(m => {
  const t = (z) => m.teile(z).map(x => x.art + ':' + x.text).join('|');
  console.log(JSON.stringify([t('Schau *Guardians of the Galaxy* an.'), t('Thunderbolts* läuft'),
                              t('**fett** und *kursiv*')]));
});""" % (FE / "lib/kitext.js").as_uri()
try:
    aus = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8").stdout)
except FileNotFoundError:
    aus = None
    print("  (node fehlt - Auszeichnung mit Sternchen uebersprungen)")
if aus is not None:
    pruefe(aus[0] == "text:Schau Guardians of the Galaxy an.", "*kursiv* ohne Sternchen")
    pruefe(aus[1] == "text:Thunderbolts* läuft", "Sternchen im Titel bleibt")
    pruefe(aus[2] == "fett:fett|text: und kursiv", "fett bleibt fett")

i18n = FE / "lib/i18n"
schluessel = {"start.js": ["coqBehalten", "coqWeggelegt"], "discover.js": ["genreGelockert", "genreGelockertAlter"],
              "layout.js": ["nurAdminsTitel", "nurAdminsText", "meinKonto"], "gemeinsam.js": ["sortiertStimmung"],
              "filme.js": ["merkliste"]}
for datei, keys in schluessel.items():
    text = (i18n / datei).read_text(encoding="utf-8")
    for k in keys:
        pruefe(text.count(f"    {k}:") == 2, f"{datei}: {k} in beiden Sprachen")
start = (i18n / "start.js").read_text(encoding="utf-8")
pruefe("laeuft: 'Wird fortgesetzt'" in start and "'Läuft'" not in start, "'Läuft' heisst jetzt 'Wird fortgesetzt'")
layout = (FE / "routes/+layout.svelte").read_text(encoding="utf-8")
pruefe("['/movies', '/series'].includes" in layout and "{#if mitSuche}" in layout, "Suche im Kopf ausser Listen")
pruefe("nurFuerAdmins" in layout and "layout.nurAdminsTitel" in layout, "Hinweis statt stiller Umleitung")
suche = (FE / "lib/components/SearchBar.svelte").read_text(encoding="utf-8")
pruefe("goto(`/movies?q=${encodeURIComponent(text)}`)" in suche, "Enter ohne Auswahl: Trefferliste")
serie = (FE / "routes/series/[id]/+page.svelte").read_text(encoding="utf-8")
pruefe("open={seasonNum === offeneStaffel}" in serie, "nur die aktuelle Staffel offen")
hero = (FE / "lib/components/Hero.svelte").read_text(encoding="utf-8")
pruefe("onclick={handlungUmschalten}" in hero and "window.scrollBy" in hero, "Handlung klappt nach unten auf")

ende()
