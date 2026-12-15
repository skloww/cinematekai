"""Test Paket 18 (12/2026): Aufraeumen - einzelne Staffeln.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_paket18.py

Eine Serie "Lange Reise" mit fuenf Staffeln (je zwei Folgen, Staffel 4 mit
einem Platzhalter ohne Datei, Staffel 5 erst vor 20 Tagen dazugekommen, dazu
ein Special in Staffel 0). Passungswerte fest vorgegeben wie in
test_loeschempfehlung.py. Geprueft:
  * Sync: Staffeln mit Dateien (Platzhalter und Specials zaehlen nicht),
    Jellyfin-ID, Laufzeit, juengste Folge; Sehstand je Person und Staffel
  * Grundfall: A hat Staffel 1 vor 700 Tagen gesehen, B steckt in Staffel 3
    (vor 30 Tagen) -> Staffeln 1 und 2 frei, 3-5 bleiben
  * Passung bei Personen, die nicht angefangen haben (gut / ohne Wert / ohne
    Profil), Pause ueber 6 Monate, "Weiter oder weg?" (weg, danach
    weitergeschaut, weiter), alle Staffeln frei = ganze Serie
  * Schutz der ganzen Serie: Favorit, gute Bewertung (auch fuer die
    Serien-Regel), Merkliste, Seerr-Anfrage (juenger / aelter)
  * gesehen ohne Datum, weniger als drei Konten, fehlender Sehstand
  * Behalten / wieder aufnehmen fuer eine Staffel und fuer die ganze Serie
  * Datenschutz: Eintrag ohne Zahlen je Person, Tabelle in
    PERSONEN_TABELLEN, Konto entfernen, Serie weg -> Zeilen weg, kein
    Schreibaufruf an Jellyfin; Texte de/en
"""
import _aufbau  # noqa: E402
from _aufbau import (pruefe, ende, starten, client, jf_zeit, ALT, NEU, BACKEND, JA, JB, JC, M1, M2, M3, M4, M5,
                     M6, M7, M8, M9, M10, X, S1, S2)

from datetime import datetime, timedelta  # noqa: E402

jetzt = datetime.utcnow()
S3 = "53" * 16
SZ = {n: f"6{n}" * 16 for n in range(0, 6)}      # Jellyfin-IDs der Staffeln (0 = Specials)


def folge_id(st, nr):
    return f"f{st}{nr}" + "0" * 29


def folge(st, nr, dazu=ALT, virtuell=False):
    return {"Id": folge_id(st, nr), "Name": f"Etappe {st}.{nr}", "ParentIndexNumber": st, "IndexNumber": nr,
            "Overview": "Die Reise geht weiter durch den Weltraum.", "RunTimeTicks": 50 * 600_000_000,
            "SeasonId": SZ[st], "DateCreated": dazu, "LocationType": "Virtual" if virtuell else "FileSystem",
            "UserData": {}}


_aufbau.SERIEN[S3] = {"Id": S3, "Name": "Lange Reise", "ProductionYear": 2012, "Genres": ["Science Fiction"],
                      "Overview": "Eine Crew reist durch den Weltraum.", "Status": "Ended", "Type": "Series",
                      "DateCreated": ALT}
_aufbau.FOLGEN[S3] = ([folge(0, 1)] + [folge(st, nr) for st in (1, 2, 3, 4) for nr in (1, 2)]
                      + [folge(4, 3, virtuell=True)] + [folge(5, nr, dazu=NEU) for nr in (1, 2)])


def gesehen(tage):
    return {"Played": True, "PlayCount": 1, "LastPlayedDate": jf_zeit(jetzt - timedelta(days=tage))}


def zuletzt(tage):
    return {"LastPlayedDate": jf_zeit(jetzt - timedelta(days=tage))}


STAND = {(JA, folge_id(1, 1)): gesehen(700), (JA, folge_id(1, 2)): gesehen(700), (JA, S3): zuletzt(700)}
for st in (1, 2):
    for nr in (1, 2):
        STAND[(JB, folge_id(st, nr))] = gesehen(400)
STAND[(JB, folge_id(3, 1))] = gesehen(30)
STAND[(JB, S3)] = zuletzt(30)
jf, ids = starten(STAND)
A, B, C = ids["A"], ids["B"], ids["C"]

import cron  # noqa: E402
import konten  # noqa: E402
import loeschempfehlung as L  # noqa: E402
import migrations  # noqa: E402
import settings  # noqa: E402
import sync  # noqa: E402
from database import (SeerrAnfrage, SeriesProgress, Series, Staffel, StaffelStand, Watchlist,  # noqa: E402
                      get_session)
from sqlmodel import delete, select  # noqa: E402

NIEDRIG = {m: 10 for m in (M1, M2, M3, M4, M5, M6, M7, M8, M9, M10, S1, S2, X, S3)}
PASSUNG = {A: dict(NIEDRIG), B: dict(NIEDRIG), C: dict(NIEDRIG)}
L._passung = lambda konten_: {uid: PASSUNG.get(uid, {}) for uid in konten_}
settings.speichern("jellyfin", {"public_url": "https://jellyfin.example.org"})
settings.speichern("sonarr", {"url": "http://sonarr.example:8989"})
jf.anfragen.clear()


def staffeln_von(d, serie="Lange Reise"):
    k = next((k for k in d["kategorien"] if k["art"] == "staffeln"), None)
    return [x for x in k["titel"] if x["name"] == serie] if k else []


def liste(admin=None):
    return [x["staffel"] for x in staffeln_von(L.berechnen(admin or A))]


def alle_ids(d):
    return {x["id"] for k in d["kategorien"] for x in k["titel"]}


def sp_setzen(uid, **werte):
    with get_session() as s:
        sp = s.get(SeriesProgress, (uid, S3))
        for k, v in werte.items():
            setattr(sp, k, v)
        s.add(sp)
        s.commit()


def ud_zuruecksetzen(jf_user, item):
    jf.ud(jf_user, item).update({"Played": False, "PlayCount": 0, "LastPlayedDate": None})


print("[Sync]")
with get_session() as s:
    st = {x.season: x for x in s.exec(select(Staffel).where(Staffel.series_id == S3)).all()}
    ss = {(z.user_id, z.season): z for z in s.exec(select(StaffelStand).where(StaffelStand.series_id == S3)).all()}
    einzel = s.exec(select(Staffel).where(Staffel.series_id.in_([S1, S2]))).all()
pruefe(sorted(st) == [1, 2, 3, 4, 5], f"Staffeln 1-5, keine Specials ({sorted(st)})")
pruefe(all(x.folgen == 2 for x in st.values()), "je 2 Folgen mit Datei - der Platzhalter in Staffel 4 zaehlt nicht")
pruefe(st[1].season_id == SZ[1] and st[1].laufzeit_min == 100, "Jellyfin-ID und Laufzeit der Staffel")
pruefe(st[5].hinzugefuegt > jetzt - timedelta(days=30) and st[1].hinzugefuegt < jetzt - timedelta(days=300),
       "juengste Folge je Staffel (fuer die Schonfrist)")
pruefe(len(einzel) == 2, "auch Serien mit einer Staffel haben ihre Zeile")
pruefe(ss[(B, 3)].gesehen == 1 and ss[(B, 3)].folgen == 2 and ss[(B, 3)].zuletzt > jetzt - timedelta(days=31)
       and ss[(B, 1)].gesehen == 2, "Sehstand je Staffel aus denselben Folgen-Abrufen")
pruefe((C, 1) in ss and ss[(C, 1)].gesehen == 0 and all(z.season >= 1 for z in ss.values())
       and ss[(B, 4)].folgen == 2, "Zeilen auch ohne Gesehenes, ohne Specials und Platzhalter")

print("[Grundfall]")
d = L.berechnen(A)
eintraege = staffeln_von(d)
pruefe([x["staffel"] for x in eintraege] == [1, 2],
       f"A vor 700 Tagen in Staffel 1, B steckt in Staffel 3: Staffeln 1 und 2 frei ({[x['staffel'] for x in eintraege]})")
x = eintraege[0]
pruefe(set(x) == {"id", "name", "year", "media_type", "staffel", "laufzeit_min", "folgen", "link",
                  "verwaltung_link", "bild_id"},
       "Eintrag nur mit Serie, Staffel, Laufzeit, Folgen, Links und Bild - keine Zahlen je Person, kein Datum")
pruefe(x["id"] == SZ[1] and x["media_type"] == "season" and x["bild_id"] == S3 and x["folgen"] == 2
       and x["laufzeit_min"] == 100, "Staffel-ID, Typ, Bild der Serie, Folgen, Laufzeit")
pruefe(x["link"] == f"https://jellyfin.example.org/web/#/details?id={SZ[1]}",
       "Link auf die Staffel in Jellyfin (oeffentliche Adresse)")
pruefe(x["verwaltung_link"] and x["verwaltung_link"].startswith("http://sonarr.example:8989/"),
       "Link auf die Serie in Sonarr")
pruefe(S3 not in alle_ids(d), "die Serie selbst steht nicht in der Liste (B schaut sie gerade)")
pruefe(not staffeln_von(d, "Weltraum-Station") and not staffeln_von(d, "Herzensdinge"),
       "Serien mit nur einer Staffel: nie als Staffel vorgeschlagen")
r = client(A).get("/admin/loeschempfehlung")
pruefe(r.status_code == 200 and [x["staffel"] for x in staffeln_von(r.json())] == [1, 2], "ueber die API dasselbe")
pruefe(d["kriterien"]["staffel_pause_monate"] == 6, "Pause-Grenze 6 Monate geht an die Seite")

print("[Passung]")
PASSUNG[C][S3] = 50
pruefe(liste() == [], "C hat nicht angefangen und die Serie passt C gut: alle Staffeln bleiben")
PASSUNG[C].pop(S3)
pruefe(liste() == [], "C mit Profil, aber ohne Wert fuer die Serie: keine Aussage, keine Vorschlaege")
PASSUNG[C] = {}
pruefe(liste() == [1, 2], "C ohne Profil zaehlt nicht mit (wie bei ganzen Titeln)")
PASSUNG[C] = dict(NIEDRIG)

print("[Pause]")
jf.ud(JB, folge_id(3, 1)).update(zuletzt(400))
jf.ud(JB, S3).update(zuletzt(400))
sync.sync_series_progress(B)
d = L.berechnen(A)
pruefe(staffeln_von(d) == [], "B schaut seit 400 Tagen nicht weiter: alle Staffeln frei = keine Staffeln")
lange = next(k for k in d["kategorien"] if k["art"] == "lange_her")
pruefe(S3 in {x["id"] for x in lange["titel"]}, "stattdessen die ganze Serie unter 'lange nicht gesehen'")
jf.ud(JA, folge_id(4, 1)).update(gesehen(10))
jf.ud(JA, S3).update(zuletzt(10))
sync.sync_series_progress(A)
pruefe(liste() == [1, 2, 3], f"B pausiert: Staffel 3 frei; A steckt in Staffel 4 und braucht 4 und 5 ({liste()})")
ud_zuruecksetzen(JA, folge_id(4, 1))
jf.ud(JA, S3).update(zuletzt(700))
sync.sync_series_progress(A)
for tage, erwartet, text in ((200, [1, 2, 4], "seit 200 Tagen (ueber 6 Monate) pausiert: Staffel 4 frei, "
                                                 "Staffel 3 im letzten Jahr gesehen bleibt, 5 in der Schonfrist"),
                             (150, [1, 2], "seit 150 Tagen (unter 6 Monaten): B steckt noch mittendrin")):
    jf.ud(JB, folge_id(3, 1)).update(zuletzt(tage))
    jf.ud(JB, S3).update(zuletzt(tage))
    sync.sync_series_progress(B)
    pruefe(liste() == erwartet, f"B {text} ({liste()})")
jf.ud(JB, folge_id(3, 1)).update(zuletzt(30))
jf.ud(JB, S3).update(zuletzt(30))
sync.sync_series_progress(B)
pruefe(liste() == [1, 2], "B schaut wieder: wie im Grundfall")

print("[Weiter oder weg]")
with get_session() as s:
    gesehen_b = s.get(SeriesProgress, (B, S3)).episodes_watched
sp_setzen(B, coq_entscheidung="drop", coq_folgen=gesehen_b)
pruefe(liste() == [1, 2, 4],
       f"B: 'weg' - Staffel 4 frei, 3 vor 30 Tagen gesehen bleibt, 5 noch in der Schonfrist ({liste()})")
jf.ud(JB, folge_id(3, 2)).update(gesehen(5))
sync.sync_series_progress(B)
pruefe(liste() == [1, 2], "B schaut nach 'weg' weiter: die Entscheidung gilt nicht mehr")
sp_setzen(B, coq_entscheidung="keep")
pruefe(liste() == [], "'weiter' schuetzt die ganze Serie")
sp_setzen(B, coq_entscheidung="", coq_folgen=0)
pruefe(liste() == [1, 2], "Entscheidung zurueckgesetzt: wie vorher")

print("[Schutz der ganzen Serie]")
jf.ud(JC, S3)["IsFavorite"] = True
sync.sync_series_progress(C)
pruefe(liste() == [], "Favorit bei C: keine Staffeln")
jf.ud(JC, S3)["IsFavorite"] = False
sync.sync_series_progress(C)
sp_setzen(A, user_rating=8.0)
pruefe(liste() == [], "von A gut bewertet: keine Staffeln")
sp_setzen(A, user_rating=None)
pruefe(S2 in alle_ids(L.berechnen(A)), "Herzensdinge steht als ganze Serie in der Liste")
with get_session() as s:
    sp2 = s.get(SeriesProgress, (A, S2))
    sp2.user_rating = 8.0
    s.add(sp2)
    s.commit()
pruefe(S2 not in alle_ids(L.berechnen(A)), "Serien-Regel: gut bewertete Serie bleibt (war bisher nur bei Filmen)")
with get_session() as s:
    sp2 = s.get(SeriesProgress, (A, S2))
    sp2.user_rating = None
    s.add(sp2)
    s.add(Watchlist(user_id=C, item_id=S3, media_type="series"))
    s.commit()
pruefe(liste() == [], "auf der Merkliste von C: keine Staffeln")
with get_session() as s:
    s.exec(delete(Watchlist).where(Watchlist.item_id == S3))
    ser = s.get(Series, S3)
    ser.tmdb_id = "4242"
    s.add(ser)
    s.add(SeerrAnfrage(id=91, user_id=B, tmdb_id="4242", media_type="series", status=2,
                       angefragt_am=jetzt - timedelta(days=30)))
    s.commit()
pruefe(liste() == [], "vor 30 Tagen in Seerr angefragt: keine Staffeln")
with get_session() as s:
    a = s.get(SeerrAnfrage, 91)
    a.angefragt_am = jetzt - timedelta(days=500)
    s.add(a)
    s.commit()
e = staffeln_von(L.berechnen(A))
pruefe([x["staffel"] for x in e] == [1, 2] and all(x.get("angefragt") for x in e),
       "vor ueber einem Jahr angefragt: Staffeln mit Markierung 'angefragt'")
with get_session() as s:
    s.exec(delete(SeerrAnfrage))
    s.commit()

print("[Gesehen ohne Datum]")
jf.ud(JA, folge_id(2, 1)).update({"Played": True, "PlayCount": 1, "LastPlayedDate": None})
sync.sync_series_progress(A)
pruefe(liste() == [1], "Folge aus Staffel 2 ohne Datum gesehen: Staffel 2 bleibt (im Zweifel behalten)")
ud_zuruecksetzen(JA, folge_id(2, 1))
sync.sync_series_progress(A)
pruefe(liste() == [1, 2], "zurueckgesetzt")

print("[Wenige Konten, fehlender Sehstand]")
_aufbau.GESPERRT[JC] = {S3}
sync.sync_series_progress(C)
with get_session() as s:
    rest_c = s.exec(select(StaffelStand).where(StaffelStand.user_id == C, StaffelStand.series_id == S3)).all()
pruefe(liste() == [], "nur zwei Konten duerfen die Serie sehen: keine Staffeln (verriete, wo B steht)")
pruefe(not rest_c, "C sieht die Serie nicht mehr: C's Sehstand je Staffel dazu ist geloescht")
_aufbau.GESPERRT.pop(JC)
sync.sync_series_progress(C)
pruefe(liste() == [1, 2], "wieder drei Konten")
with get_session() as s:
    s.exec(delete(StaffelStand).where(StaffelStand.user_id == C))
    s.commit()
pruefe(liste() == [], "Sehstand je Staffel fehlt bei einem Konto: keine Aussage")
sync.sync_series_progress(C)
pruefe(liste() == [1, 2], "nach dem Abgleich wieder da")

print("[Behalten]")
ca, cb = client(A), client(B)
r = ca.post("/admin/loeschempfehlung/behalten", json={"item_id": SZ[1]})
d = L.berechnen(A)
beh = [x for x in d["behalten"] if x["id"] == SZ[1]]
pruefe(r.status_code == 200 and [x["staffel"] for x in staffeln_von(d)] == [2]
       and len(beh) == 1 and beh[0]["media_type"] == "season" and beh[0]["staffel"] == 1,
       "Staffel 1 behalten: aus der Liste, unter 'Behalten' mit Staffelnummer")
pruefe(L.titel_bekannt(SZ[2]) == "season" and L.titel_bekannt(SZ[0]) is None,
       "Staffel-IDs bekannt, Specials nicht")
pruefe(cb.post("/admin/loeschempfehlung/behalten", json={"item_id": SZ[2]}).status_code == 403,
       "Nicht-Admin kann keine Staffel behalten")
r = ca.delete(f"/admin/loeschempfehlung/behalten/{SZ[1]}")
pruefe(r.status_code == 200 and liste() == [1, 2] and not [x for x in L.berechnen(A)["behalten"] if x["id"] == SZ[1]],
       "wieder aufgenommen")
ca.post("/admin/loeschempfehlung/behalten", json={"item_id": S3})
pruefe(liste() == [], "ganze Serie behalten: auch keine Staffeln")
ca.delete(f"/admin/loeschempfehlung/behalten/{S3}")
pruefe(liste() == [1, 2], "Serie wieder aufgenommen")

print("[Datenschutz]")
pruefe(StaffelStand in konten.PERSONEN_TABELLEN and "staffelstand" in migrations._PERSONEN_TABELLEN,
       "Sehstand je Staffel gilt als Personendaten (Konto entfernen, hoechste ID)")
pruefe(not jf.schreibende(), "kein Schreib- oder Loeschaufruf an Jellyfin")
m = ca.get("/metrics").text.lower()
pruefe("staffel" not in m and "season" not in m, "nichts in /metrics")
js = (BACKEND.parent / "frontend" / "src" / "lib" / "i18n" / "aufraeumen.js").read_text(encoding="utf-8")
seite = (BACKEND.parent / "frontend" / "src" / "routes" / "admin" / "aufraeumen" / "+page.svelte").read_text(
    encoding="utf-8")
pruefe(js.count("kat_staffeln:") == 2 and js.count("kat_staffelnText:") == 2
       and "staffel: 'Staffel {n}'" in js and "staffel: 'Season {n}'" in js
       and "seit über {pause} Monaten" in js and "for over {pause} months" in js
       and "staffel_pause_monate" in seite, "Texte de/en, Pause-Grenze aus dem Backend")
pruefe("x.bild_id ?? x.id" in seite and "anzeige(x)" in seite and "x.media_type === 'movie' ? 'Radarr' : 'Sonarr'" in seite,
       "Seite: Bild der Serie, Staffelnummer in Meldungen, Staffel -> Sonarr")
r = ca.delete(f"/admin/users/{C}")
with get_session() as s:
    rest = s.exec(select(StaffelStand).where(StaffelStand.user_id == C)).all()
pruefe(r.status_code == 200 and not rest, "Konto entfernt: sein Sehstand je Staffel ist weg")
pruefe(liste() == [], "jetzt nur zwei Konten: keine Staffeln")
del _aufbau.SERIEN[S3]
sync.sync_series_library()
with get_session() as s:
    weg = (not s.exec(select(Staffel).where(Staffel.series_id == S3)).all()
           and not s.exec(select(StaffelStand).where(StaffelStand.series_id == S3)).all())
    s.add(Staffel(series_id="ff" * 16, season=1, folgen=1))
    s.add(StaffelStand(user_id=A, series_id="ff" * 16, season=1, folgen=1))
    s.commit()
pruefe(weg, "Serie aus Jellyfin verschwunden: Staffeln und Sehstand mit entfernt")
erg = cron.job_prune_stale()
with get_session() as s:
    waisen = s.exec(select(Staffel).where(Staffel.series_id == "ff" * 16)).all() + \
        s.exec(select(StaffelStand).where(StaffelStand.series_id == "ff" * 16)).all()
pruefe(erg.get("staffeln") == 2 and not waisen, f"naechtliches Aufraeumen entfernt Waisen ({erg.get('staffeln')})")

print("[Regel direkt: Wiederholen, halbe Folge, Warten auf die neue Staffel]")
# Gefunden im Review: direkt an _staffel_vorschlag mit erfundenen Zeilen.
P1, P2, P3 = 101, 102, 103


def tag(n):
    return jetzt - timedelta(days=n)


def staffeln_x(dazu=None):
    dazu = dazu or {}
    return {nr: Staffel(series_id="x", season=nr, season_id=f"s{nr}", folgen=2, laufzeit_min=100,
                        hinzugefuegt=tag(dazu.get(nr, 900))) for nr in range(1, 6)}


def stand_x(uid, werte):
    return {nr: StaffelStand(user_id=uid, series_id="x", season=nr, folgen=2, gesehen=g,
                             zuletzt=tag(d) if d is not None else None) for nr, (g, d) in werte.items()}


NICHTS = {nr: (0, None) for nr in range(1, 6)}
PASS_X = {P1: {"x": 10}, P2: {"x": 10}, P3: {"x": 10}}
KW = dict(schonfrist=tag(183), grenze=tag(365), pause_grenze=tag(183))


def regel(staende, sp=(), staffeln=None, **kw):
    return L._staffel_vorschlag("x", [P1, P2, P3], staffeln or staffeln_x(), staende, list(sp), set(), PASS_X,
                                set(), **dict(KW, **kw))


aktiv_s3 = stand_x(P2, {1: (2, 900), 2: (2, 900), 3: (1, 10), 4: (0, None), 5: (0, None)})
pruefe(regel({P1: stand_x(P1, NICHTS), P2: aktiv_s3, P3: stand_x(P3, NICHTS)}) == [1, 2],
       "Grundfall direkt: P2 in Staffel 3 -> 1 und 2 frei")
alles_alt = {nr: (2, 1000) for nr in range(1, 6)}
wiederholt = {**alles_alt, 1: (2, 3)}
pruefe(regel({P1: stand_x(P1, wiederholt), P2: aktiv_s3, P3: stand_x(P3, NICHTS)}) == [],
       "P1 hat alles gesehen und schaut Staffel 1 gerade noch einmal: braucht alles ab Staffel 1")
gesprungen = {**NICHTS, 3: (1, 700), 1: (2, 2)}
pruefe(regel({P1: stand_x(P1, gesprungen), P2: aktiv_s3, P3: stand_x(P3, NICHTS)}) == [],
       "P1 war vor zwei Jahren in Staffel 3 und schaut jetzt Staffel 1: braucht alles ab Staffel 1")
halb = {**NICHTS, 1: (0, 1)}
pruefe(regel({P1: stand_x(P1, halb), P2: aktiv_s3, P3: stand_x(P3, NICHTS)}) == [],
       "P1 hat gestern eine Folge halb geschaut (nicht 'gesehen'): angefangen, braucht alles")
fertig_1_4 = {**NICHTS, **{nr: (2, 400) for nr in (1, 2, 3, 4)}}
weg_p2 = stand_x(P2, {**NICHTS, 1: (1, 10)})
sp_weg = [SeriesProgress(user_id=P2, series_id="x", episodes_watched=1, coq_entscheidung="drop", coq_folgen=1)]
neu_s5 = staffeln_x({5: 100})
pruefe(regel({P1: stand_x(P1, fertig_1_4), P2: weg_p2, P3: stand_x(P3, NICHTS)}, sp_weg, neu_s5,
             schonfrist=tag(30)) == [2, 3, 4],
       "P1 wartet auf Staffel 5 (vor 100 Tagen da): Pause zaehlt erst ab dann, Staffel 5 bleibt")
pruefe(regel({P1: stand_x(P1, fertig_1_4), P2: weg_p2, P3: stand_x(P3, NICHTS)}, sp_weg, staffeln_x({5: 300}),
             schonfrist=tag(30)) == [2, 3, 4, 5],
       "Staffel 5 seit 300 Tagen da und nicht angefangen: P1 pausiert, Staffel 5 frei")

print("[Sync: Folge im falschen Staffelordner]")
fremd = {"ParentIndexNumber": 3, "IndexNumber": 1, "SeasonId": "ord2", "LocationType": "FileSystem"}
richtig = [{"ParentIndexNumber": 2, "IndexNumber": n, "SeasonId": "ord2", "LocationType": "FileSystem"}
           for n in (1, 2)]
s3_rest = [{"ParentIndexNumber": 3, "IndexNumber": n, "SeasonId": "ord3", "LocationType": "FileSystem"}
           for n in (2, 3)]
erg = sync._staffeln_aus_folgen(richtig + [fremd] + s3_rest)
pruefe(erg[2]["season_id"] == "ord2" and erg[3]["season_id"] == "ord3" and erg[3]["folgen"] == 3,
       "Staffel-ID = die haeufigste unter ihren Folgen")
erg = sync._staffeln_aus_folgen(richtig + [fremd])
pruefe(erg[2]["season_id"] == "ord2" and erg[3]["season_id"] is None,
       "nur die falsch abgelegte Folge: Staffel 3 bekommt keine fremde ID (keine doppelte ID)")
pruefe("schluessel(x)" in seite and "${x.media_type}:${x.id}:${x.staffel ?? ''}" in seite,
       "Seite: eindeutiger Schluessel je Eintrag")

ende()
