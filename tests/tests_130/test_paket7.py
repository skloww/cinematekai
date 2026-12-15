"""Test Paket 7 (26.11.2026): Anfragen aus Seerr.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_paket7.py

Geprueft (Seerr nachgebaut ueber seerr._abrufen):
  * aus ohne Adresse/Schluessel; Schluessel geheim (maskiert, nie in Antworten),
    verworfen beim Umzug der Server-Adresse, behalten bei reinem Link-Wechsel
  * Abgleich: Seiten, Zuordnung ueber die Jellyfin-ID (auch mit Bindestrichen),
    zu alte Anfragen weg, Seerr nicht erreichbar -> letzter Stand bleibt,
    Seerr aus -> Tabelle leer
  * "Von dir angefragt": nur eigene, nur da + ungesehen + sichtbar + nicht
    ausgeblendet, 60 Tage, Serien mit "Staffel N ist da", de/en
  * Schub: abnehmend ueber 90 Tage, nur ungesehen, Tagesempfehlung +0,05*f,
    Kurator-Zeile, Begruendung "Den hast du ... angefragt", Gemeinsam ohne
    Namen und mit unveraenderten Prozenten
  * Chat-Katalog: eigene Anfragen, nicht die anderer
  * "Fehlt in deiner Sammlung": offene Anfragen markiert, abgelehnte nicht
  * Konto entfernt: seine Anfragen weg; Verbindungstest ohne Speichern
  * Oberflaeche: Texte in beiden Sprachen
"""
import _aufbau  # noqa: E402
from _aufbau import (pruefe, ende, starten, client, BACKEND, JA, JB, JC, M2, M3, M6, M9, M10, S1, X)

import json  # noqa: E402
import subprocess  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

jetzt_alt = "2025-06-01T20:00:00Z"
jf, ids = starten({
    (JA, M2): {"Played": True, "PlayCount": 1, "LastPlayedDate": jetzt_alt, "Rating": 9},
    (JB, M3): {"Played": False},
})
A, B, C = ids["A"], ids["B"], ids["C"]

import chat_engine  # noqa: E402
import cron  # noqa: E402
import curator  # noqa: E402
import gemeinsam  # noqa: E402
import konten  # noqa: E402
import missing  # noqa: E402
import recommendations as R  # noqa: E402
import seerr  # noqa: E402
import settings  # noqa: E402
from database import Movie, RecommendationCache, SeerrAnfrage, Series, get_session  # noqa: E402
from sqlmodel import select  # noqa: E402
from user_profile import build_profile  # noqa: E402

TMDB = {M2: "202", M3: "303", M6: "606", M9: "909", M10: "1010", X: "999"}
with get_session() as s:
    for mid, t in TMDB.items():
        m = s.get(Movie, mid)
        m.tmdb_id = t
        s.add(m)
    x = s.get(Series, S1)
    x.tmdb_id = "5001"
    s.add(x)
    s.commit()

jetzt = datetime.utcnow()


def vor(tage, stunden=0):
    return (jetzt - timedelta(days=tage, hours=stunden)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


PERSON: dict = {}


def pid(schluessel):
    return PERSON.setdefault(schluessel, len(PERSON) + 1)


def anfrage(rid, tmdb, tage, jf_id, typ="movie", status=2, staffeln=None, name=None, person=None):
    return {"id": rid, "status": status, "createdAt": vor(tage, 1), "type": typ,
            "media": {"tmdbId": int(tmdb), "mediaType": typ, "status": 5},
            "seasons": [{"seasonNumber": n} for n in (staffeln or [])],
            "requestedBy": {"id": person or pid(seerr._jf(jf_id) or "lokal"), "jellyfinUserId": jf_id,
                            "jellyfinUsername": name, "displayName": "egal"}}


A_MIT_STRICHEN = "-".join([JA.upper()[:8], JA.upper()[8:12], JA.upper()[12:16],
                           JA.upper()[16:20], JA.upper()[20:]])
ANFRAGEN = sorted([
    anfrage(1, "606", 3, JA),                      # A: Weltraumfahrer, 3 Tage
    anfrage(2, "909", 70, JA),                     # A: Mondbasis, ausserhalb der Reihe, noch Schub
    anfrage(3, "303", 1, JB),                      # B: Herzklopfen
    anfrage(4, "5001", 5, JA, "tv", staffeln=[1]),  # A: Serie, Staffel 1
    anfrage(5, "777", 2, JA, status=1),            # A: nicht in der Sammlung, offen
    anfrage(6, "778", 2, None, status=2),          # lokales Seerr-Konto ohne Jellyfin
    anfrage(7, "1010", 10, A_MIT_STRICHEN),        # A, ID mit Bindestrichen
    anfrage(8, "202", 4, JA),                      # A: schon gesehen
    anfrage(9, "888", 6, JB, status=3),            # abgelehnt
    anfrage(10, "999", 2, JB),                     # B: fuer B gesperrter Titel
    anfrage(11, "5001", 95, JA, "tv", staffeln=[2]),  # alt, Staffel 2 gibt es nicht
    anfrage(12, "606", 500, JC),                   # zu alt
    anfrage(13, "303", 2, None, name="C", person=pid(seerr._jf(JC))),  # C nur ueber den Benutzernamen
], key=lambda r: r["createdAt"], reverse=True)

abrufe = []
kaputt = {"an": False}


def nachbau(basis, schluessel, pfad, params=None):
    abrufe.append((basis, pfad, dict(params or {})))
    if kaputt["an"]:
        raise seerr.SeerrFehler("weg")
    if len(abrufe) == 1:
        pruefe(schluessel == "seerr-schluessel-1234567890", "Schluessel geht mit")
    take, skip = int(params["take"]), int(params["skip"])
    return {"pageInfo": {"results": len(ANFRAGEN)}, "results": ANFRAGEN[skip:skip + take]}


seerr._abrufen = nachbau
seerr.SEITE = 4

ca, cb, ce = client(A), client(B), client(A, "en")

print("[Aus ohne Seerr]")
pruefe(not seerr.aktiv(), "ohne Adresse/Schluessel aus")
r = seerr.abgleichen()
pruefe(r.get("skipped_key") == "seerr_aus" and not abrufe, f"Abgleich uebersprungen ({r})")
d = ca.get("/recommendations/angefragt").json()
pruefe(d == {"aktiv": False, "items": []}, f"Startseite leer ({d})")
settings.speichern("seerr", {"url": "https://seerr.example.org"})
pruefe(not seerr.aktiv(), "nur Adresse: weiter aus (Links ja, Anfragen nein)")

print("[Einstellungen]")
settings.speichern("seerr", {"api_key": "seerr-schluessel-1234567890"})
pruefe(seerr.aktiv(), "mit Schluessel an")
roh = ca.get("/admin/settings")
pruefe(roh.status_code == 200 and "seerr-schluessel" not in roh.text, "Schluessel nie in der Antwort")
sa = roh.json()["einstellungen"].get("seerr", {})
pruefe(sa.get("api_key") == "" and sa.get("api_key_gesetzt") is True and sa.get("api_key_ende") == "7890",
       f"maskiert ({sa})")
pruefe(cb.get("/admin/settings").status_code == 403, "nur fuer Admins")
pruefe(ca.put("/admin/settings/seerr", json={"api_url": "ftp://x"}).status_code == 400, "Server-Adresse geprueft")
settings.speichern("seerr", {"url": "https://seerr.example"})
pruefe(not seerr.aktiv() and settings.get("seerr")["api_key"] == "",
       "Adresse umgezogen ohne neuen Schluessel: Schluessel verworfen")
settings.speichern("seerr", {"url": "https://seerr.example.org", "api_url": "http://192.168.1.10:5055",
                             "api_key": "seerr-schluessel-1234567890"})
settings.speichern("seerr", {"url": "https://seerr.anders"})
pruefe(seerr.aktiv() and seerr._basis() == "http://192.168.1.10:5055",
       "nur Link-Adresse geaendert, Server liest woanders: Schluessel bleibt")

print("[Abgleich]")
r = seerr.abgleichen()
pruefe(r.get("synced") == 12 and r.get("zugeordnet") == 11, f"12 Anfragen, 11 zugeordnet ({r})")
pruefe(len(abrufe) == 4 and [a[2]["skip"] for a in abrufe] == [0, 4, 8, 12]
       and all(a[0] == "http://192.168.1.10:5055" and a[1] == "/request" for a in abrufe),
       f"Seiten zu 4, an die Server-Adresse ({[a[2] for a in abrufe]})")
with get_session() as s:
    z = {a.id: a for a in s.exec(select(SeerrAnfrage)).all()}
pruefe(12 not in z and z[7].user_id == A and z[6].user_id is None and z[3].user_id == B,
       "Zuordnung ueber Jellyfin-ID, zu Alte nicht gelesen")
pruefe(z[13].user_id == C, "ohne Jellyfin-ID: ueber den Jellyfin-Benutzernamen")
pruefe(z[4].media_type == "series" and z[4].staffeln == "1", "Serie mit Staffeln")
kaputt["an"] = True
try:
    seerr.abgleichen()
    pruefe(False, "Fehler haette gemeldet werden muessen")
except seerr.SeerrFehler:
    pass
seerr.abgleichen_still()
with get_session() as s:
    pruefe(len(s.exec(select(SeerrAnfrage)).all()) == 12, "Seerr weg: letzter Stand bleibt")
kaputt["an"] = False
pruefe("seerr_requests" in cron.JOBS, "Job in der Liste")

print("[Von dir angefragt]")
d = ca.get("/recommendations/angefragt").json()
reihe = [(i["id"], i["media_type"]) for i in d["items"]]
pruefe(d["aktiv"] and reihe == [(M6, "movie"), (S1, "series"), (M10, "movie")],
       f"A: neueste zuerst, ohne Gesehenes, ohne 70 Tage alte, ohne Fremdes ({reihe})")
e = {i["id"]: i for i in d["items"]}
pruefe(e[M6]["wann"] == "vor 3 Tagen" and e[S1]["staffel"] == "Staffel 1 ist da" and e[M6]["staffel"] is None,
       f"Texte ({e[M6]['wann']}, {e[S1]['staffel']})")
en = {i["id"]: i for i in ce.get("/recommendations/angefragt").json()["items"]}
pruefe(en[M6]["wann"] == "3 days ago" and en[S1]["staffel"] == "Season 1 is here", "englisch")
db = cb.get("/recommendations/angefragt").json()
pruefe([i["id"] for i in db["items"]] == [M3], f"B: nur eigene, gesperrter Titel nicht ({db['items']})")
pruefe([i["id"] for i in client(C).get("/recommendations/angefragt").json()["items"]] == [M3], "C: seine eine")

print("[Schub]")
b = seerr.bonus(A)
pruefe(abs(b[M6] - (1 - (3 + 1 / 24) / 90)) < 0.01 and abs(b[M9] - (1 - (70 + 1 / 24) / 90)) < 0.01,
       f"nimmt ueber 90 Tage ab ({b.get(M6)}, {b.get(M9)})")
pruefe(S1 not in seerr.bonus(A, media_type="movie") and M3 not in b, "nur eigene, Art waehlbar")
pruefe(seerr.bonus(A, jetzt + timedelta(days=88)) == {}, "nach 90 Tagen kein Schub mehr")
profil = build_profile(A)
hidden = R.dismissed_ids(A)
import tmdb_client  # noqa: E402
echt_collab = tmdb_client.collaborative_scores
echt = seerr.bonus
tmdb_client.collaborative_scores = lambda uid: {"library": {}, "external": {}}
treffer = [{"movie_id": M3, "score": 0.6}, {"movie_id": M6, "score": 0.5}, {"movie_id": M10, "score": 0.4}]
roh = {h["movie_id"]: h["score"] for h in R._blend_candidates(A, profil, [dict(t) for t in treffer], hidden)}
erwartet6 = 0.5 + seerr.BONUS_SKALA * 0.2 * b[M6]
pruefe(abs(roh[M6] - erwartet6) < 0.0002 and roh[M3] == 0.6, f"ohne TMDB: Schub auf der Vektor-Spanne ({roh})")
pruefe(M9 in roh and abs(roh[M9] - (0.4 + seerr.BONUS_SKALA * 0.2 * b[M9])) < 0.0002,
       "angefragt, aber kein Treffer: steigt unten ein")
seerr.bonus = lambda *a, **k: {}
roh0 = R._blend_candidates(A, profil, [dict(t) for t in treffer], hidden)
pruefe([h["movie_id"] for h in roh0] == [M3, M6, M10] and [h["score"] for h in roh0] == [0.6, 0.5, 0.4],
       "ohne Anfragen: genau wie vorher")
seerr.bonus = echt
tmdb_client.collaborative_scores = lambda uid: {"library": {M3: {"score": 1.0, "because": []}}, "external": {}}
mitc = {h["movie_id"]: h["score"] for h in R._blend_candidates(A, profil, [dict(t) for t in treffer], hidden)}
seerr.bonus = lambda *a, **k: {}
ohnec = {h["movie_id"]: h["score"] for h in R._blend_candidates(A, profil, [dict(t) for t in treffer], hidden)}
seerr.bonus = echt
pruefe(abs((mitc[M6] - ohnec[M6]) - seerr.BONUS_SKALA * b[M6]) < 0.0015 and mitc[M3] == ohnec[M3]
       and M9 in mitc and M9 not in ohnec,
       f"mit TMDB: +0,05 x Faktor ({ohnec[M6]} -> {mitc[M6]})")
tmdb_client.collaborative_scores = echt_collab
mit = R.daily_candidates(A, profil, hidden)
kand = {c["movie_id"]: c for c in mit}
pruefe(M2 not in kand, "Gesehenes bekommt keinen Schub zurueck")
pruefe(kand.get(M6, {}).get("angefragt") and not any(c.get("angefragt") for c in mit if c["movie_id"] not in b),
       "Kandidat markiert, andere nicht")
pruefe("hat ihn selbst angefragt" in curator._cand_line(1, kand[M6]), "Kurator-Zeile")
andere = next(c for c in mit if c["movie_id"] not in b)
pruefe("angefragt" not in curator._cand_line(2, andere), "Kurator-Zeile ohne Anfrage unveraendert")

print("[Begruendung]")
film6 = next(c for c in mit if c["movie_id"] == M6)
g = R._mechanical_reason(profil, film6, A, "de")
pruefe(g.startswith("Den hast du vor 3 Tagen angefragt – jetzt ist er da. "), f"deutsch ({g[:70]})")
g = R._mechanical_reason(profil, film6, A, "en")
pruefe(g.startswith("You requested this 3 days ago – now it's here. "), f"englisch ({g[:60]})")
pruefe("angefragt" not in R._mechanical_reason(build_profile(B), film6, B, "de"), "nicht fuer andere")
dd = ca.get(f"/movies/{M6}/detail").json()
pruefe(dd.get("match_reason", "").startswith("Den hast du vor 3 Tagen angefragt"), f"Filmseite ({dd.get('match_reason')})")
ds = ca.get(f"/series/{S1}/detail").json()
pruefe(ds.get("match_reason", "").startswith("Die hast du vor 5 Tagen angefragt – jetzt ist sie da."),
       f"Serienseite ({ds.get('match_reason')})")
pruefe("angefragt" not in cb.get(f"/movies/{M6}/detail").json().get("match_reason", ""), "Filmseite anderer ohne")
film2 = R._hydrate([{"movie_id": M2, "score": 0.5}])[0]
pruefe("angefragt" not in R._mechanical_reason(profil, film2, A, "de"), "nicht fuer Gesehenes")

print("[Gemeinsam]")
gb = seerr.gruppen_bonus([A, B])
pruefe(M6 in gb and M3 in gb and S1 in gb, "Gruppe: Anfragen aller")
mit_g = ca.get("/together/recommendations", params={"mit": B}).json()
echt_gruppe = seerr.gruppen_bonus
seerr.gruppen_bonus = lambda *a, **k: {}
ohne_g = ca.get("/together/recommendations", params={"mit": B}).json()
seerr.gruppen_bonus = echt_gruppe
pruefe(mit_g.get("results"), f"Gruppe bekommt Vorschlaege ({mit_g.get('hinweise')})")
pm = {i["movie_id"]: (i.get("gemeinsam"), [p.get("prozent") for p in i.get("personen", [])])
      for i in mit_g.get("results", [])}
po = {i["movie_id"]: (i.get("gemeinsam"), [p.get("prozent") for p in i.get("personen", [])])
      for i in ohne_g.get("results", [])}
pruefe(all(pm[k] == po[k] for k in pm if k in po), "Prozente unveraendert")
pruefe("angefragt" not in json.dumps(mit_g) and "egal" not in json.dumps(mit_g), "kein Hinweis, wer angefragt hat")

print("[Chat-Katalog]")
ka = chat_engine._catalog_block(A)
kb = chat_engine._catalog_block(B)
zeile6 = next(z for z in ka.splitlines() if "| Weltraumfahrer |" in z)
pruefe(zeile6.endswith("ungesehen, angefragt vor 3 Tagen"), f"eigene Anfrage ({zeile6})")
pruefe(not any("Sternenstaub" in z and "angefragt" in z for z in ka.splitlines()), "Gesehenes ohne Anfrage")
pruefe("Weltraumfahrer" in kb and not any("Weltraumfahrer" in z and "angefragt" in z for z in kb.splitlines()),
       "nicht im Katalog anderer")
pruefe(any("Herzklopfen" in z and "angefragt gestern" in z for z in kb.splitlines()), "B sieht seine eigene")

print("[Fehlt in deiner Sammlung]")
with get_session() as s:
    s.merge(RecommendationCache(key=missing._cache_key(A, "de"), created_at=datetime.utcnow(),
                                payload_json=json.dumps({
                                    "texte_sprache": "de", "sicht_geprueft": True, "curated": False,
                                    "items": [{"tmdb_id": t, "title": f"T{t}", "reason": "x", "because": []}
                                              for t in ("777", "778", "888", "999123")]})))
    s.commit()
fm = {i["tmdb_id"]: i for i in ca.get("/recommendations/missing").json()["items"]}
pruefe(fm["777"]["angefragt"] and fm["778"]["angefragt"] and not fm["888"]["angefragt"]
       and not fm["999123"]["angefragt"], "offene/genehmigte markiert, abgelehnte nicht")
pruefe(fm["777"]["seerr_url"] == "https://seerr.anders/movie/777", "Link bleibt")

print("[Ausgeblendet]")
pruefe(ca.post(f"/recommendations/dismiss/{M6}", json={"days": 60}).status_code == 200, "ausblenden")
reihe = [i["id"] for i in ca.get("/recommendations/angefragt").json()["items"]]
pruefe(M6 not in reihe and S1 in reihe, f"ausgeblendet: nicht mehr in der Reihe ({reihe})")

print("[Verbindungstest]")
t = ca.post("/admin/settings/testen", json={"abschnitt": "seerr"}).json()
pruefe(t.get("ok") and t.get("anfragen") == 13 and t.get("personen") == 4 and t.get("zugeordnet") == 3,
       f"mit gespeicherten Werten: Anzahl laut Seerr, Personen zugeordnet ({t})")
abrufe.clear()
t = ca.post("/admin/settings/testen", json={"abschnitt": "seerr", "url": "https://fremd.example",
                                             "api_url": ""}).json()
pruefe(not t.get("ok") and not abrufe, f"gespeicherter Schluessel geht nicht an eine fremde Adresse ({t})")
kaputt["an"] = True
t = ca.post("/admin/settings/testen", json={"abschnitt": "seerr"}).json()
kaputt["an"] = False
pruefe(t == {"ok": False, "fehler": "weg"}, f"Fehler als Ergebnis ({t})")
pruefe(cb.post("/admin/settings/testen", json={"abschnitt": "seerr"}).status_code == 403, "Test nur fuer Admins")

print("[Konto entfernt, Seerr aus]")
with get_session() as s:
    konten.daten_loeschen(s, B)
    s.commit()
with get_session() as s:
    rest = s.exec(select(SeerrAnfrage)).all()
pruefe(not any(a.user_id == B for a in rest) and any(a.user_id == A for a in rest),
       "Anfragen von B weg, die von A bleiben")
settings.speichern("seerr", {"api_key": None})
r = seerr.abgleichen()
with get_session() as s:
    pruefe(r.get("skipped_key") == "seerr_aus" and not s.exec(select(SeerrAnfrage)).all(),
           "Schluessel entfernt: Anfragen verworfen")
pruefe(ca.get("/recommendations/angefragt").json() == {"aktiv": False, "items": []}, "Reihe leer")
pruefe(seerr.bonus(A) == {} and seerr.offen_angefragt() == set(), "kein Schub, keine Markierung")

print("[Oberflaeche]")
src = Path(BACKEND).parent / "frontend" / "src"
skript = """
const sets = {start: ['vonDirAngefragt','vonDirAngefragtSub','angefragtWann','schonAngefragt'],
              einstellungen: ['seerrAnfragenText','seerrServer','seerrServerHilfe','seerrSchluessel',
                'seerrSchluesselHilfe','seerrKeinSchluessel','seerrSchluesselEntfernen','seerrSchluesselEntfernenTitel',
                'seerrSchluesselEntfernenFrage','seerrSchluesselEntfernt','seerrVerbunden','seerrVerbundenAnzahl',
                'seerrZuordnung']};
const fehlt = [];
for (const [d, ks] of Object.entries(sets)) {
  const m = await import('./' + d + '.js');
  for (const sp of ['de','en']) for (const k of ks) if (!m.default[sp][k]) fehlt.push(d + '.' + sp + '.' + k);
}
console.log(JSON.stringify(fehlt));
"""
try:
    out = subprocess.run(["node", "--input-type=module", "-e", skript], cwd=src / "lib" / "i18n",
                         capture_output=True, text=True, timeout=60).stdout.strip()
    pruefe(out == "[]", f"Texte in beiden Sprachen ({out})")
except FileNotFoundError:
    print("  (node fehlt - Textpruefung uebersprungen)")
start = (src / "routes" / "+page.svelte").read_text(encoding="utf-8")
pruefe("/api/recommendations/angefragt" in start and "m.angefragt" in start, "Startseite eingebunden")

ende()
