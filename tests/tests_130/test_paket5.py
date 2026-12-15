"""Test Paket 5 (Rest-Liste 24.11.2026): Gemeinsam auswaehlen.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_paket5.py

Geprueft:
  * Wisch-Runde: gleiche Titel fuer alle, erster gemeinsamer Treffer gewinnt
    sofort, sonst "am naechsten dran" bzw. "keins"; weitere Stimmen 409
  * Veto-Runde: genug Titel fuer die Gruppe, jede Person streicht einen
    (aenderbar), der beste uebrige gewinnt
  * Anonym: keine Antwort enthaelt Stimmen anderer; fremde Runden 404
  * Einladungen: /auth/me runden_offen, /together/runden ohne Titel
  * Verlassen / Beenden, Freigabe aus, Konto entfernt, Reste entfernter Konten
  * Ablauf nach LAUFZEIT_STUNDEN, Tageslimit, Aufraeumen in der Nacht
  * Fairness: gemerkte Abende (Runde + "gemeinsam gesehen", ohne Doppelte),
    wer_ist_dran, ``fuer`` sortiert nach der Person, ``dran`` bei "knapp"
"""
import _aufbau  # noqa: E402
from _aufbau import pruefe, ende, starten, client, nutzer, JA, JB, JC, JD, M2, M3, M5

import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

jetzt_alt = "2025-06-01T20:00:00Z"
jf, ids = starten({
    (JA, M2): {"Played": True, "PlayCount": 1, "LastPlayedDate": jetzt_alt, "Rating": 9},
    (JB, M3): {"Played": True, "PlayCount": 1, "LastPlayedDate": jetzt_alt, "Rating": 9},
    (JC, M5): {"Played": True, "PlayCount": 1, "LastPlayedDate": jetzt_alt, "Rating": 9},
})
A, B, C = ids["A"], ids["B"], ids["C"]

import gemeinsam  # noqa: E402
import konten  # noqa: E402
import runden  # noqa: E402
from database import GemeinsamAbend, GemeinsamRunde, User, get_session  # noqa: E402
from sqlmodel import select  # noqa: E402

ca, cb, cc = client(A), client(B), client(C)
anon = client(A)
anon.cookies.clear()


def runde_db(rid):
    with get_session() as s:
        r = s.get(GemeinsamRunde, rid)
        if r is not None:
            s.expunge(r)
        return r


def abende():
    with get_session() as s:
        return [(a.mitglieder, a.movie_id) for a in s.exec(select(GemeinsamAbend)).all()]


def abende_leeren():
    with get_session() as s:
        for a in s.exec(select(GemeinsamAbend)).all():
            s.delete(a)
        s.commit()


def stimme(c, rid, mid, ja=None):
    body = {"movie_id": mid}
    if ja is not None:
        body["ja"] = ja
    return c.post(f"/together/runde/{rid}/stimme", json=body)


# ---------------------------------------------------------------------------
print("[Wisch-Runde]")
r = ca.post("/together/runde", json={"mit": [B, C], "art": "wischen"})
pruefe(r.status_code == 200, f"Runde gestartet ({r.status_code} {r.text[:200]})")
w = r.json()
T = [t["movie_id"] for t in w["titel"]]
pruefe(len(T) >= 2 and len(T) <= runden.WISCH_TITEL, f"Titel fuer die Runde ({len(T)})")
pruefe(M2 not in T and M3 not in T and M5 not in T, "nichts, was schon jemand gesehen hat")
pruefe(w["status"] == "offen" and w["ich_starte"] and w["von"]["ich"], "offen, von mir gestartet")
pruefe([p["id"] for p in w["personen"]] == [A, B, C], "Personen in Reihenfolge, Starter zuerst")
pruefe(not any(p["fertig"] for p in w["personen"]), "noch niemand fertig")
rid = w["id"]

wb = cb.get(f"/together/runde/{rid}").json()
pruefe([t["movie_id"] for t in wb["titel"]] == T, "B sieht dieselben Titel in derselben Reihenfolge")
pruefe(wb["von"]["name"] == "A" and not wb["ich_starte"], "B sieht, wer gestartet hat")
pruefe(cb.get("/auth/me").json().get("runden_offen") == 1, "/auth/me: eine offene Runde fuer B")
lst = cb.get("/together/runden").json()["runden"]
pruefe(len(lst) == 1 and lst[0]["id"] == rid and "titel" not in lst[0], "Liste ohne Titel")

D = nutzer(JD, "D", mit=True)
cd = client(D)
pruefe(cd.get(f"/together/runde/{rid}").status_code == 404, "fremde Runde: 404")
pruefe(stimme(cd, rid, T[0], True).status_code == 404, "fremde Runde: abstimmen 404")
pruefe(cd.get("/together/runden").json()["runden"] == [], "fremde Runde nicht in der Liste")
pruefe(anon.get(f"/together/runde/{rid}").status_code == 401
       and anon.post("/together/runde", json={"mit": [B], "art": "veto"}).status_code == 401
       and anon.get("/together/runden").status_code == 401, "ohne Anmeldung 401")

pruefe(stimme(ca, rid, T[0]).status_code == 400, "Wischen ohne Ja/Nein: 400")
pruefe(stimme(ca, rid, "ff" * 16, True).status_code == 400, "Titel ausserhalb der Runde: 400")

stimme(ca, rid, T[0], True)
stimme(ca, rid, T[1], False)
x = stimme(cb, rid, T[0], True).json()
pruefe(x["status"] == "offen", "zwei von drei Ja: noch offen")
pruefe(x["titel"][0]["meine_stimme"] is True and x["titel"][1]["meine_stimme"] is None,
       "B sieht nur die eigenen Stimmen (A hat T1 abgelehnt, B nicht)")
roh = json.dumps(x)
pruefe("stimmen" not in roh and str(A) + '":' not in roh, "keine fremden Stimmen in der Antwort")
x = stimme(cc, rid, T[0], True).json()
pruefe(x["status"] == "fertig" and x["ergebnis"]["movie_id"] == T[0] and x["ergebnis_art"] == "einig",
       "alle Ja: erster gemeinsamer Treffer gewinnt sofort")
pruefe(all(p["fertig"] for p in x["personen"]), "fertige Runde: alle gelten als fertig")
pruefe(stimme(cb, rid, T[1], True).status_code == 409, "nach dem Ergebnis: 409")
pruefe(abende() == [(f"-{min(A, B, C)}-{sorted([A, B, C])[1]}-{max(A, B, C)}-", T[0])],
       f"Abend gemerkt, Gruppe sortiert ({abende()})")
pruefe(cb.get("/auth/me").json().get("runden_offen") == 0, "danach keine offene Runde fuer B")
lst = cc.get("/together/runden").json()["runden"]
pruefe(len(lst) == 1 and lst[0]["status"] == "fertig" and lst[0]["ergebnis"]["movie_id"] == T[0],
       "eben fertig: bleibt mit Ergebnis in der Liste")

print("[Wischen ohne gemeinsamen Treffer]")
w = ca.post("/together/runde", json={"mit": [B, C], "art": "wischen"}).json()
rid2 = w["id"]
T2 = [t["movie_id"] for t in w["titel"]]
for c, ja_bei in ((ca, {1, 2}), (cb, {1}), (cc, set())):
    for i, mid in enumerate(T2):
        x = stimme(c, rid2, mid, i in ja_bei)
pruefe(x.json()["status"] == "fertig" and x.json()["ergebnis"]["movie_id"] == T2[1]
       and x.json()["ergebnis_art"] == "naechste", "alle durch: der Titel mit den meisten Ja")
w = ca.post("/together/runde", json={"mit": [B], "art": "wischen"}).json()
for c in (ca, cb):
    for mid in [t["movie_id"] for t in w["titel"]]:
        x = stimme(c, w["id"], mid, False)
pruefe(x.json()["status"] == "fertig" and x.json()["ergebnis"] is None
       and x.json()["ergebnis_art"] == "keins", "nur Nein: ehrlich kein Ergebnis")

print("[Neue Runde beendet die alte]")
r1 = ca.post("/together/runde", json={"mit": [B], "art": "wischen"}).json()["id"]
r2 = ca.post("/together/runde", json={"mit": [B, C], "art": "veto"}).json()["id"]
pruefe(runde_db(r1).status == "abgebrochen" and runde_db(r2).status == "offen",
       "eigene offene Runde endet beim Start einer neuen")
pruefe(cb.get(f"/together/runde/{r1}").json()["status"] == "abgebrochen", "B sieht: beendet")

print("[Veto-Runde]")
v = ca.get(f"/together/runde/{r2}").json()
V = [t["movie_id"] for t in v["titel"]]
pruefe(len(V) == runden.VETO_TITEL, f"fuenf Titel ({len(V)})")
stimme(ca, r2, V[3])
x = stimme(ca, r2, V[0]).json()
pruefe(x["titel"][0]["gestrichen"] and not x["titel"][3]["gestrichen"], "Streichen ist aenderbar")
pruefe(x["ich_fertig"] and [p["fertig"] for p in x["personen"]] == [True, False, False], "A fertig")
stimme(cb, r2, V[0])
x = stimme(cc, r2, V[1]).json()
pruefe(x["status"] == "fertig" and x["ergebnis"]["movie_id"] == V[2] and x["ergebnis_art"] == "veto",
       "alle haben gestrichen: der beste uebrige gewinnt (V3 bleibt im Rennen)")
pruefe("gestrichen" in json.dumps(x) and sum(t["gestrichen"] for t in x["titel"]) == 1,
       "C sieht nur die eigene Streichung")

print("[Verlassen und Beenden]")
r3 = ca.post("/together/runde", json={"mit": [B, C], "art": "veto"}).json()["id"]
stimme(cb, r3, ca.get(f"/together/runde/{r3}").json()["titel"][0]["movie_id"])
pruefe(cb.post(f"/together/runde/{r3}/beenden").json() == {"ok": True}, "B verlaesst die Runde")
x = runde_db(r3)
pruefe(x.status == "offen" and runden._ids(x.mitglieder) == [A, C] and str(B) not in json.loads(x.stimmen_json),
       "Runde laeuft ohne B weiter, Bs Stimme ist weg")
pruefe(cb.get(f"/together/runde/{r3}").status_code == 404, "B sieht die Runde nicht mehr")
ca.post(f"/together/runde/{r3}/beenden")
pruefe(cc.get(f"/together/runde/{r3}").json()["status"] == "abgebrochen", "Starter beendet fuer alle")

print("[Freigabe aus, Konto entfernt]")
abende_leeren()
runden.abend_merken([A, C], "aa" * 16)
runden.abend_merken([A, B], "bb" * 16)
r4 = ca.post("/together/runde", json={"mit": [B, C], "art": "wischen"}).json()["id"]
r5 = cb.post("/together/runde", json={"mit": [C], "art": "veto"}).json()["id"]
cc.put("/together/freigabe", json={"an": False})
x4, x5 = runde_db(r4), runde_db(r5)
pruefe(x4.status == "offen" and runden._ids(x4.mitglieder) == [A, B], "C aus offener Runde heraus")
pruefe(x5.status == "abgebrochen" and runden._ids(x5.mitglieder) == [B], "zu zweit: Runde endet")
pruefe(abende() == [(f"-{min(A, B)}-{max(A, B)}-", "bb" * 16)], "Abende mit C geloescht")
with get_session() as s:
    alte = [r for r in s.exec(select(GemeinsamRunde)).all() if C in runden._ids(r.mitglieder)]
pruefe(not alte, "beendete Runden mit C geloescht")
pruefe(cc.get("/auth/me").json().get("runden_offen") == 0, "ohne Freigabe: keine Einladung")
cc.put("/together/freigabe", json={"an": True})

with get_session() as s:
    konten.daten_loeschen(s, B)
    s.commit()
x4 = runde_db(r4)
pruefe(x4 is not None and x4.status == "abgebrochen" and runden._ids(x4.mitglieder) == [A],
       "Konto B entfernt: Runde zu klein, endet")
with get_session() as s:
    uebrig = runden.konten_ids(s)
pruefe(B not in uebrig, f"keine Spur von B in Runden/Abenden ({uebrig})")

# Reste: Konto verschwindet ohne daten_loeschen (Auftrag lief noch)
E = nutzer("e0" * 16, "E", mit=True)
# (E hat noch keinen Abgleich, sieht also nichts - die Runde direkt anlegen.)
with get_session() as s:
    x = GemeinsamRunde(art="wischen", von_user_id=E, mitglieder=f"-{E}-{A}-",
                       titel_json=json.dumps([{"movie_id": M2}, {"movie_id": M3}]),
                       stimmen_json=json.dumps({str(E): {M2: True}}),
                       laeuft_bis=datetime.utcnow() + timedelta(hours=1))
    s.add(x)
    s.commit()
    s.refresh(x)
    r6 = x.id
runden.abend_merken([A, E], "cc" * 16)
with get_session() as s:
    s.delete(s.get(User, E))
    s.commit()
konten.reste_entfernen()
with get_session() as s:
    uebrig = runden.konten_ids(s)
pruefe(E not in uebrig, "reste_entfernen findet Konten in Runden und Abenden")
pruefe(runde_db(r6).status == "abgebrochen", "Runde des entfernten Kontos endet")

print("[Ablauf, Tageslimit, Aufraeumen]")
r7 = ca.post("/together/runde", json={"mit": [C], "art": "wischen"}).json()["id"]
with get_session() as s:
    x = s.get(GemeinsamRunde, r7)
    x.laeuft_bis = datetime.utcnow() - timedelta(minutes=1)
    s.add(x)
    s.commit()
pruefe(cc.get(f"/together/runde/{r7}").json()["status"] == "abgelaufen", "nach Ablauf: abgelaufen")
t7 = runde_db(r7)
pruefe(stimme(cc, r7, json.loads(t7.titel_json)[0]["movie_id"], True).status_code == 409,
       "abgelaufen: keine Stimmen mehr")
alt = runden.RUNDEN_JE_TAG
runden.RUNDEN_JE_TAG = 1
pruefe(ca.post("/together/runde", json={"mit": [C], "art": "wischen"}).status_code == 429, "Tageslimit: 429")
runden.RUNDEN_JE_TAG = alt
with get_session() as s:
    x = s.get(GemeinsamRunde, r7)
    x.laeuft_bis = datetime.utcnow() - timedelta(days=2)
    s.add(x)
    s.add(GemeinsamAbend(mitglieder=f"-{A}-{C}-", movie_id="dd" * 16,
                         datum=datetime.utcnow() - timedelta(days=runden.ABEND_TAGE + 1)))
    s.commit()
weg = runden.aufraeumen()
pruefe(weg >= 2 and runde_db(r7) is None and ("dd" * 16) not in [m for _, m in abende()],
       f"Aufraeumen: alte Runde und alter Abend weg ({weg})")
pruefe(ca.post("/together/runde", json={"mit": [D], "art": "unsinn"}).status_code == 422, "unbekannte Art: 422")
dx = nutzer("f0" * 16, "F", mit=False)
pruefe(ca.post("/together/runde", json={"mit": [dx], "art": "veto"}).status_code == 400,
       "Person ohne Freigabe: 400 wie bei den Vorschlaegen")

print("[Fairness]")
abende_leeren()
g = gemeinsam.gruppe_laden(A, [C])
pruefe(runden.wer_ist_dran(g) is None, "ohne Abende: niemand dran")
from embeddings import passung_prozent  # noqa: E402
pa, pc = g.personen
from database import Movie  # noqa: E402
with get_session() as s:
    filme = set(s.exec(select(Movie.id)).all())
vorteil_a = [m for m in pa.sims if m in pc.sims and m in filme
             and passung_prozent(pa.sims[m]) > passung_prozent(pc.sims[m])]
vorteil_c = [m for m in pa.sims if m in pc.sims and m in filme
             and passung_prozent(pc.sims[m]) > passung_prozent(pa.sims[m])]
pruefe(len(vorteil_a) >= 2 and vorteil_c, f"Testdaten: Titel mit klarem Vorteil ({len(vorteil_a)}/{len(vorteil_c)})")
runden.abend_merken([C, A], vorteil_a[0])
runden.abend_merken([A, C], vorteil_a[0])
pruefe(len(abende()) == 1, "derselbe Titel derselben Gruppe zaehlt einmal")
runden.abend_merken([A, C], vorteil_a[1])
d = runden.wer_ist_dran(g)
pruefe(d == {"id": C, "abende": 2}, f"A kam zweimal zum Zug: C ist dran ({d})")
runden.abend_merken([A, C], vorteil_c[0])
runden.abend_merken([A, C, D], vorteil_c[0])
d = runden.wer_ist_dran(g)
pruefe(d == {"id": C, "abende": 3}, f"andere Gruppe zaehlt nicht mit, C weiter dran ({d})")

r = ca.get("/together/recommendations", params={"mit": [C], "fuer": C}).json()
pruefe(r.get("fuer", {}).get("id") == C and any("Heute ist C dran" in h for h in r["hinweise"]),
       f"fuer=C: Hinweis ({r.get('fuer')}, {r['hinweise']})")
proz = [next(p["prozent"] for p in it["personen"] if p["id"] == C) for it in r["results"]]
pruefe(proz == sorted(proz, reverse=True) and proz, f"nach Cs Passung sortiert ({proz})")
pruefe(not r["knapp"], "mit fuer kein Knapp-Hinweis obendrauf")
r = ca.get("/together/recommendations", params={"mit": [C], "fuer": 99999}).json()
pruefe("fuer" not in r, "fuer ausserhalb der Gruppe: ignoriert")
r = ca.get("/together/recommendations", params={"mit": [C], "fuer": A}).json()
pruefe(r["fuer"]["ich"] and any("Heute bist du dran" in h for h in r["hinweise"]), "fuer mich: 'du'")
proz = [next(p["prozent"] for p in it["personen"] if p["id"] == A) for it in r["results"]]
pruefe(proz == sorted(proz, reverse=True) and len(set(proz)) > 1, f"nach As Passung sortiert ({proz})")
normal = [it["movie_id"] for it in ca.get("/together/recommendations", params={"mit": [C]}).json()["results"]]
pruefe(normal and normal != [it["movie_id"] for it in r["results"]] or len(set(proz)) > 1,
       "andere Reihenfolge als ohne fuer (oder zumindest nach A sortiert)")
alt = gemeinsam.KNAPP_AB
gemeinsam.KNAPP_AB = 100
r = ca.get("/together/recommendations", params={"mit": [C]}).json()
pruefe(r["knapp"] and r.get("dran") and r["dran"]["id"] == C and r["dran"]["abende"] == 3,
       f"knapp: dran = C ({r.get('dran')})")
r = cc.get("/together/recommendations", params={"mit": [A]}, headers={"X-Sprache": "en"}).json()
pruefe(r["dran"]["ich"] and r["dran"]["name"] == "you", f"aus Cs Sicht: du bist dran ({r.get('dran')})")
gemeinsam.KNAPP_AB = alt
r = ca.get("/together/recommendations", params={"mit": [C]}).json()
pruefe(r["dran"] is None or r["knapp"], "nicht knapp: kein dran")

print("[Gemeinsam gesehen merkt den Abend]")
abende_leeren()
_lesen = type(jf).__call__
import httpx  # noqa: E402


def _jf(self, request):
    if request.method not in ("POST", "DELETE"):
        return _lesen(self, request)
    uid = request.url.params.get("userId")
    teile = request.url.path.strip("/").split("/")
    if teile[0] == "UserPlayedItems":
        ud = self.ud(uid, teile[1])
        ud.update(Played=True, PlayCount=1, LastPlayedDate=request.url.params.get("datePlayed"))
        return httpx.Response(200, request=request, json=dict(ud))
    return httpx.Response(404, request=request)


type(jf).__call__ = _jf
mid = vorteil_c[0]
x = ca.post("/together/gesehen", json={"mit": [C], "movie_id": mid})
pruefe(x.status_code == 200 and abende() == [(f"-{min(A, C)}-{max(A, C)}-", mid)],
       f"gemeinsam gesehen: Abend gemerkt ({x.status_code}, {abende()})")

print("[Englisch]")
r = ca.post("/together/runde", json={"mit": [C], "art": "veto"}, headers={"X-Sprache": "en"}).json()
x = cc.get(f"/together/runde/{r['id']}", headers={"X-Sprache": "en"}).json()
pruefe(x["personen"][1]["name"] == "you", "Namen in der Sprache der Person")
x = cc.post(f"/together/runde/{r['id']}/stimme", json={"movie_id": "nope"}, headers={"X-Sprache": "en"})
pruefe(x.status_code == 400 and "not part of the round" in x.json().get("detail", ""),
       f"Fehler auf Englisch ({x.text[:120]})")

ende()
