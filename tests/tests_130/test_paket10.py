"""Test Paket 10 (12/2026): Treffsicherheit aus dem Nachtest vom 03.12.2026.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_paket10.py

Geprueft:
  * Entdecken: schwach bewertete Titel fallen heraus, solange genug uebrig
    bleiben; Wertung und Stimmungs-Genre gehen in den Rang ein; mit
    Altersgrenze ein groesseres Suchfenster
  * Begruendung nennt nur Hauptgenres (die ersten zwei, wie auf den Karten)
  * Stimmungssuche: starke, schon gesehene Treffer als "Kennst du schon"
  * Aehnliche Filme: nichts unter der Untergrenze (AEHNLICH_MIN)
"""
import _aufbau  # noqa: E402
from _aufbau import (pruefe, ende, starten, client, BACKEND, JA, M1, M2, M3, M4, M5, M6, M7, M8, M9, M10)

jf, ids = starten({(JA, M6): {"Played": True, "PlayCount": 1, "LastPlayedDate": "2025-06-01T20:00:00Z"}})
A = ids["A"]

from database import Movie, get_session  # noqa: E402
import recommendations as R  # noqa: E402

print("[Entdecken: Qualitaet]")
pruefe(R._quiz_qualitaet({"rating": 8.0}) == 1.0 and R._quiz_qualitaet({"rating": 5.0}) == -1.0,
       "Wertung 8 -> +1, 5 -> -1")
pruefe(R._quiz_qualitaet({"rating": None}) == 0.0, "ohne Wertung neutral")
schwach = (M1, M2, M3, M4, M7, M8, M9)
with get_session() as s:
    for mid in schwach:
        m = s.get(Movie, mid)
        m.community_rating = 5.2
        s.add(m)
    s.commit()
r = R.quiz_recommend(A, {"mood": "funny", "company": "alone"}, n=3, sprache="de")
pruefe(len(r["results"]) == 3, f"drei Vorschlaege (waren {len(r['results'])})")
pruefe(all((x.get("rating") is None or x["rating"] >= R.QUIZ_MIN_WERTUNG) for x in r["results"]),
       "kein Vorschlag unter der Mindestwertung")
# Alle schwach: dann bleibt es bei den schwachen (lieber etwas als nichts).
with get_session() as s:
    for mid in (M5, M6, M10):
        m = s.get(Movie, mid)
        m.community_rating = 5.0
        s.add(m)
    s.commit()
r = R.quiz_recommend(A, {"mood": "funny", "company": "alone", "media_type": "movie"}, n=3, sprache="de")
pruefe(len(r["results"]) == 3, "nur schwache Filme: trotzdem drei Vorschlaege")
with get_session() as s:
    for mid in schwach + (M5, M6, M10):
        m = s.get(Movie, mid)
        m.community_rating = 7.0
        s.add(m)
    s.commit()

print("[Entdecken: Stimmungs-Genre und Fenster]")
gleich = [{"movie_id": "x1", "score": 0.5, "genres": ["Komödie"], "rating": 7.0},
          {"movie_id": "x2", "score": 0.5, "genres": ["Drama"], "rating": 7.0}]
b = R._quiz_bewerten(A, gleich, "funny")
pruefe(b["x1"][0] > b["x2"][0], "lustig: Komoedie vor Drama bei gleicher Naehe")
b = R._quiz_bewerten(A, [dict(gleich[0], rating=7.5), dict(gleich[1], genres=["Komödie"], rating=5.5)], "funny")
pruefe(b["x1"][0] > b["x2"][0], "bessere Wertung vorne bei gleicher Naehe")
pruefe(b["x1"][1] == b["x2"][1], "angezeigte Stimmung bleibt unberuehrt")
gesehen_k = []
original = R.search_by_text
R.search_by_text = lambda q, k=15, **kw: (gesehen_k.append(k), original(q, k=k, **kw))[1]
R.quiz_recommend(A, {"mood": "funny", "company": "kids"}, n=3, sprache="de")
R.quiz_recommend(A, {"mood": "funny", "company": "alone"}, n=3, sprache="de")
R.search_by_text = original
pruefe(gesehen_k[:2] == [R.QUIZ_FENSTER_ALTER, R.QUIZ_FENSTER],
       f"mit Altersgrenze groesseres Fenster ({gesehen_k[:2]})")

print("[Begruendung: nur Hauptgenres]")
belege = {"regie": {}, "besetzung": {}, "reihe": {}, "titel": {}, "gesehen_gesamt": 5,
          "genre": {g: {"gesehen": {"a", "b", "c"}, "bewertet": set(), "merkliste": set()}
                    for g in ("Abenteuer", "Komödie")}}
alt_belege = R._belege
R._belege = lambda uid: belege
profil = {"has_history": True, "top_genres": [("Abenteuer", 5)], "seen_ids": set()}
nebenbei = R._mechanical_reason_basis(profil, {"movie_id": "hb", "name": "Kaefer",
                                               "genres": ["Fantasy", "Familie", "Abenteuer"]}, A, "de")
vorn = R._mechanical_reason_basis(profil, {"movie_id": "pd", "name": "Baer",
                                           "genres": ["Abenteuer", "Familie"]}, A, "de")
R._belege = alt_belege
pruefe("Abenteuer" not in nebenbei, f"drittes Genre wird nicht genannt ({nebenbei[:60]})")
pruefe("Abenteuer" in vorn, f"Hauptgenre wird genannt ({vorn[:60]})")

print("[Stimmungssuche: Kennst du schon]")
r = R.by_mood(A, "eine Reise durch den Weltraum", k=12, sprache="de")
prof = R.build_profile(A)
ergebnis_ids = {x["movie_id"] for x in r["results"]}
pruefe("bekannt" in r, "Antwort hat das Feld bekannt")
pruefe(all(b["movie_id"] in prof["seen_ids"] and b["movie_id"] not in ergebnis_ids for b in r["bekannt"]),
       "bekannt: nur Gesehenes, nicht doppelt in den Vorschlaegen")
pruefe(M6 in [b["movie_id"] for b in r["bekannt"]], f"gesehener Weltraumfilm wird genannt ({r['bekannt']})")
pruefe(len(r["bekannt"]) <= R.MOOD_BEKANNT_MAX, "hoechstens MOOD_BEKANNT_MAX")
r = R.by_mood(A, "ein schoener Liebesfilm bitte", k=12, sprache="de")
pruefe(all(b["movie_id"] != M6 for b in r["bekannt"]), "mit Genre-Wort nur Titel dieses Genres")
alt_ab = R.MOOD_BEKANNT_AB
R.MOOD_BEKANNT_AB = 101
r = R.by_mood(A, "eine Reise durch den Weltraum", k=12, sprache="de")
pruefe(r["bekannt"] == [] or r.get("ungefaehr"), "unter der Schwelle nichts")
R.MOOD_BEKANNT_AB = alt_ab
for seite, ns in (("movies", "filme"), ("series", "serien")):
    txt = (BACKEND.parent / f"frontend/src/routes/{seite}/+page.svelte").read_text(encoding="utf-8")
    pruefe("kiBekannt = d?.bekannt" in txt and f"{ns}.kennstDuSchon" in txt, f"{seite}: Zeile Kennst du schon")
    i18n = (BACKEND.parent / f"frontend/src/lib/i18n/{ns}.js").read_text(encoding="utf-8")
    pruefe(i18n.count("kennstDuSchon") == 2, f"{ns}: Text de/en")

print("[Aehnliche Filme: Untergrenze]")
r = R.similar_to(A, M2, k=8)
alle = r["similar"] + r["unseen_only"]
pruefe(all(x["aehnlich"] >= R.AEHNLICH_MIN for x in alle),
       f"nichts unter {R.AEHNLICH_MIN} ({[x['aehnlich'] for x in alle]})")
alt_min = R.AEHNLICH_MIN
R.AEHNLICH_MIN = 101
r = R.similar_to(A, M2, k=8)
pruefe(r["similar"] == [] and r["unseen_only"] == [], "zu hohe Grenze: leere Liste statt Rauschen")
R.AEHNLICH_MIN = alt_min
seite = (BACKEND.parent / "frontend/src/routes/movie/[id]/+page.svelte").read_text(encoding="utf-8")
pruefe("{#if similar.length}" in seite, "Detailseite blendet leere Aehnlich-Liste aus")

ende()
