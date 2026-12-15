"""Test Loeschempfehlung (Admin), Datenschutz-Paket.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_loeschempfehlung.py

Die Passungswerte werden fuer die Regelpruefung fest vorgegeben
(loeschempfehlung._passung), alles andere laeuft echt. Geprueft:
  * Kandidaten: Schonfrist, 12 Monate ungesehen (auch "gesehen ohne Datum"
    = behalten), Favorit / Merkliste / gute Bewertung / angefangen / Serie
    am Schauen still ausgeschlossen, Passung (Schwelle, fehlender Wert)
  * Kategorien getrennt erst ab 3 Konten, sonst zusammengefasst
  * nur Titel, die der Admin sehen darf; Publikum nur, wer sehen darf
  * ausstehender Abgleich: keine Empfehlung
  * keine Zahlen je Person in der Antwort, Link mit oeffentlicher Adresse,
    nichts in /metrics, kein Schreib- oder Loeschaufruf an Jellyfin
  * Behalten / wieder aufnehmen, unbekannte IDs, nur Admins
"""
from _aufbau import *  # noqa: F401,F403
from _aufbau import (pruefe, ende, starten, client, jf_zeit, JA, JB, JC, M1, M2, M3, M4, M5, M6, M7, M8,
                     M9, M10, X, S1, S2)

import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

jetzt = datetime.utcnow()
jf, ids = starten({
    (JA, M2): {"Played": True, "PlayCount": 1, "LastPlayedDate": jf_zeit(jetzt - timedelta(days=700))},
    (JB, M3): {"Played": True, "PlayCount": 1, "LastPlayedDate": jf_zeit(jetzt - timedelta(days=30))},
    (JC, M4): {"IsFavorite": True},
    (JA, M6): {"Played": True, "PlayCount": 1, "Rating": 9.0,
               "LastPlayedDate": jf_zeit(jetzt - timedelta(days=400))},
    (JB, M7): {"PlaybackPositionTicks": 50_000},
    (JB, M10): {"Played": True, "PlayCount": 1},
})
A, B, C = ids["A"], ids["B"], ids["C"]

import loeschempfehlung as L  # noqa: E402
import settings  # noqa: E402
from database import (LoeschBehalten, SeriesProgress, SichtbarkeitStand, Watchlist, get_session)  # noqa: E402
from sqlmodel import delete  # noqa: E402

with get_session() as s:
    s.add(Watchlist(user_id=C, item_id=M9, media_type="movie"))
    sp = s.get(SeriesProgress, (C, S1))
    sp.state = "watching"
    s.add(sp)
    s.commit()

echte_passung = L._passung([A, B, C])
pruefe(set(echte_passung) == {A, B, C} and all(isinstance(v, dict) for v in echte_passung.values()),
       "echte Passungswerte je Konto lesbar")
NIEDRIG = {m: 10 for m in (M1, M2, M3, M4, M6, M7, M8, M9, M10, S1, S2)}
PASSUNG = {A: dict(NIEDRIG, **{M5: 50, X: 5}), B: dict(NIEDRIG), C: {}}
L._passung = lambda konten: {uid: PASSUNG.get(uid, {}) for uid in konten}

settings.speichern("jellyfin", {"public_url": "https://jellyfin.example.org"})
ca, cb = client(A), client(B)
jf.anfragen.clear()

print("[Kandidaten]")
r = ca.get("/admin/loeschempfehlung")
d = r.json()
pruefe(r.status_code == 200 and d["konten"] == 3 and d["getrennt"] and d["ausstehend"] == 0,
       f"3 Konten, Kategorien getrennt ({ {k: d[k] for k in ('konten', 'getrennt', 'ausstehend')} })")
kat = {k["art"]: [x["id"] for x in k["titel"]] for k in d["kategorien"]}
pruefe(set(kat["nie_gesehen"]) == {M1, S2}, f"nie gesehen: M1, S2 ({kat['nie_gesehen']})")
pruefe(kat["lange_her"] == [M2], f"lange her: nur M2 ({kat['lange_her']})")
pruefe(kat.get("nicht_gesehen") == [X],
       f"X duerfen nur 2 Konten sehen: zusammengefasste Kategorie, kein 'nie'/'lange her' ({kat.get('nicht_gesehen')})")
alle = set(kat["nie_gesehen"]) | set(kat["lange_her"]) | set(kat.get("nicht_gesehen", []))
for mid, grund in ((M3, "vor 30 Tagen gesehen"), (M4, "Favorit"), (M5, "passt Anna (50 %)"),
                   (M6, "gut bewertet"), (M7, "angefangen"), (M8, "neu in der Bibliothek"),
                   (M9, "auf der Merkliste"), (M10, "gesehen ohne Datum"), (S1, "Serie wird geschaut")):
    pruefe(mid not in alle, f"nicht dabei: {grund}")
eintraege = [x for k in d["kategorien"] for x in k["titel"]]
pruefe(all(set(x) == {"id", "name", "year", "media_type", "laufzeit_min", "folgen", "link", "verwaltung_link"}
           for x in eintraege),
       "je Titel nur Name, Jahr, Typ, Laufzeit, Folgen, Links - keine Zahlen je Person, kein Datum")
pruefe(all(x["link"].startswith("https://jellyfin.example.org/web/") for x in eintraege),
       "Link mit oeffentlicher Jellyfin-Adresse")
serie = next(x for x in eintraege if x["id"] == S2)
pruefe(serie["media_type"] == "series" and serie["folgen"] == 1, "ganze Serie mit Folgenzahl")
pruefe(not jf.schreibende(), "kein Schreib- oder Loeschaufruf an Jellyfin")
pruefe(cb.get("/admin/loeschempfehlung").status_code == 403, "Nicht-Admin: 403")
m = client(A).get("/metrics").text
pruefe("loesch" not in m.lower() and "aufraeum" not in m.lower(), "nichts in /metrics")

print("[Sichtbarkeit und Passung]")
pruefe(X not in {x["id"] for k in L.berechnen(B)["kategorien"] for x in k["titel"]},
       "Admin ohne Sichtrecht auf X: X nicht in seiner Liste")
PASSUNG[B].pop(M1)
pruefe(M1 not in {x["id"] for k in L.berechnen(A)["kategorien"] for x in k["titel"]},
       "fehlender Passungswert bei einer Person mit Profil: keine Aussage, kein Kandidat")
PASSUNG[B][M1] = 40
pruefe(M1 not in {x["id"] for k in L.berechnen(A)["kategorien"] for x in k["titel"]},
       "passt einer Person (40 %): kein Kandidat")
PASSUNG[B][M1] = 10
PASSUNG_ALT = dict(PASSUNG)
PASSUNG[A], PASSUNG[B] = {}, {}
pruefe(all(not k["titel"] for k in L.berechnen(A)["kategorien"]), "niemand mit Profil: keine Empfehlung")
PASSUNG.update(PASSUNG_ALT)

print("[Behalten]")
r = ca.post("/admin/loeschempfehlung/behalten", json={"item_id": M1})
d = ca.get("/admin/loeschempfehlung").json()
pruefe(r.status_code == 200 and M1 not in {x["id"] for k in d["kategorien"] for x in k["titel"]}
       and [x["id"] for x in d["behalten"]] == [M1], "Behalten: aus der Liste, unter 'Behalten'")
pruefe(ca.post("/admin/loeschempfehlung/behalten", json={"item_id": "ab" * 16}).status_code == 404
       and ca.post("/admin/loeschempfehlung/behalten", json={"item_id": "../x"}).status_code == 404,
       "unbekannte oder ungueltige ID: 404")
pruefe(cb.post("/admin/loeschempfehlung/behalten", json={"item_id": M2}).status_code == 403,
       "Nicht-Admin kann nichts behalten")
r = ca.delete(f"/admin/loeschempfehlung/behalten/{M1}")
d = ca.get("/admin/loeschempfehlung").json()
pruefe(r.status_code == 200 and M1 in {x["id"] for k in d["kategorien"] for x in k["titel"]} and not d["behalten"],
       "wieder aufgenommen")
with get_session() as s:
    s.add(LoeschBehalten(item_id=X, media_type="movie"))
    s.commit()
pruefe(L.berechnen(B)["behalten"] == [], "'Behalten' zeigt nur, was der Admin sehen darf")

print("[Abgleich ausstehend]")
with get_session() as s:
    s.exec(delete(SichtbarkeitStand).where(SichtbarkeitStand.user_id == C))
    s.commit()
d = L.berechnen(A)
pruefe(d["ausstehend"] == 1 and not d["kategorien"], "ein Konto ohne Abgleich: keine Empfehlung")
import sync  # noqa: E402
sync.sync_watch_state(C)
sync.sync_series_progress(C)

print("[Zwei Konten]")
r = ca.delete(f"/admin/users/{C}")
d = L.berechnen(A)
pruefe(r.status_code == 200 and d["konten"] == 2 and not d["getrennt"]
       and [k["art"] for k in d["kategorien"]] == ["nicht_gesehen"],
       f"zwei Konten: eine zusammengefasste Kategorie ({[k['art'] for k in d['kategorien']]})")
pruefe({M2, S2} <= {x["id"] for x in d["kategorien"][0]["titel"]}, "darin auch 'lange her' (M2)")
pruefe("lange_her" not in json.dumps(d), "keine Unterscheidung nach aussen")

ende()
