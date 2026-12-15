"""Test Paket 15 (12/2026): Listen in Jellyfin (backend/wiedergabelisten.py).

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_paket15.py

Das nachgestellte Jellyfin verhaelt sich bei Wiedergabelisten wie Jellyfin
12.4 mit dem API-Schluessel (gemessen 09.12.2026 an einem Test-Server):
Anlegen fuer ein anderes Konto geht, POST /Playlists/{id} (aendern) gibt
400, Eintraege lesen nur mit userId des Besitzers, Entfernen per entryIds,
Hinzufuegen per ids+userId, DELETE /Items/{id} loescht JEDES Element.
Geprueft:
  * Vorgabe aus: kein einziger Aufruf an /Playlists
  * Einschalten legt "Für dich" und "Merkliste" privat im Konto der Person
    an; Inhalt: nur Filme, nur sichtbare, keine ausgeblendeten, Reihenfolge
  * Merkliste aendern -> Liste nachgezogen (entfernen + hinzufuegen, nie die
    Aendern-Route); nichts geaendert -> kein Schreibaufruf
  * in Jellyfin geloeschte Liste -> neu angelegt; Sprachwechsel -> neu
  * Knopf "Gemeinsam": nur Filme, nur sichtbare, ohne Einstellung 409
  * Loeschen nur eigener Listen mit Typ Playlist - nie ein Film
  * Ausschalten entfernt die Listen; bei Stoerung bleibt es gemerkt und der
    Nachtlauf holt es nach; Konto entfernen raeumt die Listen mit ab
  * Fehler beim Anlegen -> "fehler", nichts gemerkt; ausstehende Rechte ->
    nichts geschrieben
  * Migration 14, Nachtlauf-Job, Konto-Tabellen, Texte de/en
"""
import _aufbau  # noqa: E402
from _aufbau import (pruefe, ende, starten, client, BACKEND, JA, JB, JC, M1, M2, M3, M4, M5, M6, M7,
                     M8, M9, M10, X, S1, S2, FILME)

import json  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402


class Listen:
    """Wiedergabelisten wie Jellyfin 12.4 (siehe oben)."""

    def __init__(self):
        self.listen: dict[str, dict] = {}
        self.anfragen = []
        self.stoerung = None          # z. B. ("POST", 500) oder ("DELETE", 503)
        self.film_geloescht = []

    def antwort(self, request):
        import httpx
        pfad, p, m = request.url.path, request.url.params, request.method
        ist_liste = pfad.startswith("/Playlists")
        loeschen = pfad.startswith("/Items/") and m == "DELETE"
        typfrage = pfad == "/Items" and p.get("Ids") and not p.get("IncludeItemTypes")
        if not (ist_liste or loeschen or typfrage):
            return None
        self.anfragen.append(request)
        if self.stoerung and self.stoerung[0] == m:
            return httpx.Response(self.stoerung[1], request=request)
        if typfrage:
            uid = (p.get("userId") or "").lower()
            items = []
            for i in p.get("Ids").split(","):
                i = i.lower()
                if i in self.listen and self.listen[i]["owner"] == uid:
                    items.append({"Id": i, "Type": "Playlist", "Name": self.listen[i]["name"]})
                elif i in FILME:
                    items.append({"Id": i, "Type": "Movie", "Name": FILME[i]["Name"]})
            return httpx.Response(200, request=request, json={"Items": items})
        if loeschen:
            i = pfad.split("/")[2].lower()
            if i in self.listen:
                del self.listen[i]
                return httpx.Response(204, request=request)
            if i in FILME:
                self.film_geloescht.append(i)      # wuerde Jellyfin wirklich tun!
                return httpx.Response(204, request=request)
            return httpx.Response(404, request=request)
        teile = [t for t in pfad.split("/") if t]
        if teile == ["Playlists"] and m == "POST":
            body = json.loads(request.content or b"{}")
            pid = uuid.uuid4().hex
            self.listen[pid] = {"name": body.get("Name"), "owner": str(body.get("UserId")).lower(),
                                "public": body.get("IsPublic"), "typ": body.get("MediaType"), "eintraege": []}
            for i in body.get("Ids") or []:
                self.listen[pid]["eintraege"].append((str(i).lower(), uuid.uuid4().hex))
            return httpx.Response(200, request=request, json={"Id": pid})
        pid = teile[1].lower() if len(teile) > 1 else ""
        liste = self.listen.get(pid)
        if len(teile) == 2:
            return httpx.Response(400, request=request, text="Error processing request.")
        if teile[2:] == ["Items"]:
            if m == "GET":
                if not p.get("userId"):
                    return httpx.Response(400, request=request)
                if liste is None or liste["owner"] != p.get("userId").lower():
                    return httpx.Response(404, request=request)
                return httpx.Response(200, request=request, json={"Items": [
                    {"Id": i, "PlaylistItemId": e, "Type": "Movie"} for i, e in liste["eintraege"]]})
            if liste is None:
                return httpx.Response(404, request=request)
            if m == "DELETE":
                weg = set((p.get("entryIds") or "").split(","))
                liste["eintraege"] = [(i, e) for i, e in liste["eintraege"] if e not in weg]
                return httpx.Response(204, request=request)
            if m == "POST":
                for i in (p.get("ids") or "").split(","):
                    if i:
                        liste["eintraege"].append((i.lower(), uuid.uuid4().hex))
                return httpx.Response(204, request=request)
        return httpx.Response(404, request=request)

    def von(self, jf_uid):
        return {pid: l for pid, l in self.listen.items() if l["owner"] == jf_uid.lower()}

    def inhalt(self, jf_uid, name_teil):
        for l in self.von(jf_uid).values():
            if name_teil in l["name"]:
                return [i for i, _ in l["eintraege"]]
        return None

    def schreibende(self):
        return [r for r in self.anfragen if r.method in ("POST", "DELETE")]


LISTEN = Listen()
_orig = _aufbau.Jellyfin.__call__


def _mit_listen(self, request):
    r = LISTEN.antwort(request)
    return r if r is not None else _orig(self, request)


_aufbau.Jellyfin.__call__ = _mit_listen

jf, ids = starten()
A, B, C = ids["A"], ids["B"], ids["C"]

import wiedergabelisten as W  # noqa: E402
import recommendations as R  # noqa: E402
import cron  # noqa: E402
import konten  # noqa: E402
import migrations  # noqa: E402
from database import JellyfinListe, PersonEinstellung, SichtbarkeitStand, User, get_session, _engine  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlmodel import delete, select  # noqa: E402

ca, cb, cc = client(A), client(B), client(C)


def warten():
    for _ in range(100):
        with W._wartend_lock:
            leer = not W._wartend
        if leer:
            time.sleep(0.05)
            with W._wartend_lock:
                if not W._wartend:
                    return
        time.sleep(0.05)


def zeilen(uid):
    with get_session() as s:
        return {z.art: z for z in s.exec(select(JellyfinListe).where(JellyfinListe.user_id == uid)).all()}


def erwartet_fuer_dich(uid, jf_uid):
    p = R._latest_stale_daily(uid, "de") or {}
    roh = [(p.get("film_of_day") or {}).get("movie_id")]
    for f in ("thematic", "exploration"):
        roh += [x.get("movie_id") for x in p.get(f) or []]
    weg = R.dismissed_ids(uid)
    gesperrt = _aufbau.GESPERRT.get(jf_uid, set())
    out = []
    for i in roh:
        if i and i in FILME and i not in weg and i not in gesperrt and i not in out:
            out.append(i)
    return out[:12]


print("== Vorgabe: aus")
r = ca.get("/konto")
pruefe(r.status_code == 200 and r.json()["einstellungen"]["jellyfin_listen"] is False and r.json()["listen"] == [],
       "GET /konto: jellyfin_listen aus, keine Listen")
for c in (ca, cb, cc):
    c.get("/recommendations/daily")
ca.post(f"/watchlist/{M1}", json={"on": True, "media_type": "movie"})
time.sleep(0.05)
ca.post(f"/watchlist/{M3}", json={"on": True, "media_type": "movie"})
ca.post(f"/watchlist/{S1}", json={"on": True, "media_type": "series"})
warten()
pruefe(not LISTEN.anfragen, f"ohne Einstellung kein Aufruf an Jellyfin-Listen ({len(LISTEN.anfragen)})")

print("== Einschalten")
r = ca.put("/konto/jellyfin-listen", json={"an": True})
j = r.json()
pruefe(r.status_code == 200 and j["einstellungen"]["jellyfin_listen"] is True, "eingeschaltet")
pruefe(j["ergebnis"] == {"fuer_dich": "neu", "merkliste": "neu"}, f"zwei Listen neu ({j['ergebnis']})")
von_a = LISTEN.von(JA)
pruefe(len(von_a) == 2 and all(l["public"] is False and l["typ"] == "Video" for l in von_a.values()),
       "privat (IsPublic false), MediaType Video, im Konto der Person")
pruefe(sorted(l["name"] for l in von_a.values()) == ["CinematekAI · Für dich", "CinematekAI · Merkliste"],
       "Namen deutsch")
pruefe(LISTEN.inhalt(JA, "Merkliste") == [M3, M1], f"Merkliste: nur Filme, zuletzt gemerkt zuerst ({LISTEN.inhalt(JA, 'Merkliste')})")
soll = erwartet_fuer_dich(A, JA)
pruefe(soll and LISTEN.inhalt(JA, "Für dich") == soll, f"Für dich = Tagesauswahl, nur Filme ({len(soll)})")
pruefe(LISTEN.inhalt(JA, "Für dich")[0] == (R._latest_stale_daily(A, 'de')["film_of_day"]["movie_id"]),
       "Film des Tages zuerst")
pruefe([x["art"] for x in j["listen"]] == ["fuer_dich", "merkliste"] and j["listen"][1]["anzahl"] == 2,
       "Uebersicht fuer Mein Konto")
pruefe(not any(r.method == "POST" and re.fullmatch(r"/Playlists/[0-9a-f]+", r.url.path) for r in LISTEN.anfragen),
       "nie die Aendern-Route (gibt mit Schluessel 400)")

print("== Aenderungen nachziehen")
vorher = len(LISTEN.schreibende())
ca.post(f"/watchlist/{M5}", json={"on": True, "media_type": "movie"})
warten()
pruefe(LISTEN.inhalt(JA, "Merkliste") == [M5, M3, M1], f"Merkliste nachgezogen ({LISTEN.inhalt(JA, 'Merkliste')})")
neu = LISTEN.schreibende()[vorher:]
pruefe([(r.method, r.url.path.split("/")[-1]) for r in neu] == [("DELETE", "Items"), ("POST", "Items")],
       f"ersetzt per Entfernen + Hinzufuegen ({[(r.method, r.url.path) for r in neu]})")
vorher = len(LISTEN.anfragen)
ca.get("/recommendations/daily")
ca.post(f"/watchlist/{M5}", json={"on": True, "media_type": "movie"})   # schon drauf
warten()
pruefe(len(LISTEN.anfragen) == vorher, "nichts geaendert: Jellyfin wird gar nicht gefragt")
weg_id = LISTEN.inhalt(JA, "Für dich")[1]
ca.post(f"/recommendations/dismiss/{weg_id}", json={"days": 30})
warten()
pruefe(weg_id not in LISTEN.inhalt(JA, "Für dich"), "Ausgeblendeter Titel faellt aus „Für dich“")
ca.delete(f"/recommendations/dismiss/{weg_id}")
warten()
pruefe(weg_id in LISTEN.inhalt(JA, "Für dich"), "Rueckgaengig: wieder drin")

print("== Nachtlauf")
vorher = len(LISTEN.schreibende())
erg = W.alle_abgleichen()
pruefe(erg == {"ok": 1, "total": 1, "failed": 0, "entfernt": 0}, f"Nachtlauf ohne Aenderung ({erg})")
pruefe(len(LISTEN.schreibende()) == vorher, "ohne Aenderung kein Schreibaufruf")
pid_md = next(pid for pid, l in LISTEN.von(JA).items() if "Merkliste" in l["name"])
del LISTEN.listen[pid_md]                               # Person loescht sie in Jellyfin
erg = W.abgleichen(A)
pruefe(erg.get("merkliste") == "neu" and LISTEN.inhalt(JA, "Merkliste") == [M5, M3, M1],
       f"in Jellyfin geloeschte Liste neu angelegt ({erg})")
pruefe(zeilen(A)["merkliste"].playlist_id != pid_md, "neue ID gemerkt")
with get_session() as s:
    u = s.get(User, A)
    u.language = "en"
    s.add(u)
    s.commit()
alte = set(LISTEN.von(JA))
erg = W.abgleichen(A)
namen = sorted(l["name"] for l in LISTEN.von(JA).values())
pruefe(namen == ["CinematekAI · For you", "CinematekAI · Watchlist"] and not (alte & set(LISTEN.von(JA))),
       f"Sprachwechsel: alte geloescht, englisch neu angelegt ({namen})")
with get_session() as s:
    u = s.get(User, A)
    u.language = "de"
    s.add(u)
    s.commit()
W.abgleichen(A)
cron_job = cron.JOBS.get("jellyfin_listen")
pruefe(cron_job is not None, "Job jellyfin_listen registriert")
r = cron.run_job("jellyfin_listen")
pruefe(r["result"].get("total") == 1 and r["result"].get("failed") == 0, f"Job laeuft ({r['result']})")
pruefe(cron._summarise(r["result"], "de") == "1 / 1 ok, 0 failed", f"Job-Zusammenfassung ({cron._summarise(r['result'], 'de')})")

print("== Knopf Gemeinsam")
r = cc.post("/konto/jellyfin-listen/gemeinsam", json={"ids": [M2]})
pruefe(r.status_code == 409 and "Mein Konto" in r.json().get("detail", ""), f"ohne Einstellung 409 ({r.status_code})")
pruefe(not LISTEN.von(JC), "ohne Einstellung nichts in Jellyfin")
cb.put("/konto/jellyfin-listen", json={"an": True})
r = cb.post("/konto/jellyfin-listen/gemeinsam", json={"ids": [M2, S1, X, "zz" * 16, "kaputt", M2, M4]})
j = r.json()
pruefe(r.status_code == 200 and j["status"] == "neu" and j["anzahl"] == 2, f"Gemeinsam angelegt ({j})")
pruefe(LISTEN.inhalt(JB, "Gemeinsam") == [M2, M4], f"nur sichtbare Filme, jeder einmal ({LISTEN.inhalt(JB, 'Gemeinsam')})")
pruefe(X not in (LISTEN.inhalt(JB, "Merkliste") or []) + (LISTEN.inhalt(JB, "Für dich") or []),
       "fuer B gesperrter Titel in keiner Liste von B")
r = cb.post("/konto/jellyfin-listen/gemeinsam", json={"ids": [M6]})
pruefe(r.json()["status"] == "geaendert" and LISTEN.inhalt(JB, "Gemeinsam") == [M6], "Gemeinsam ersetzt")
r = cb.post("/konto/jellyfin-listen/gemeinsam", json={"ids": ["a"] * 41})
pruefe(r.status_code == 422, f"hoechstens 40 IDs je Anfrage ({r.status_code})")
pruefe(len(LISTEN.von(JB)) == 3, "B hat drei Listen")

print("== Loeschen: nur eigene Listen, nie ein Film")
with get_session() as s:
    s.add(JellyfinListe(user_id=A, art="gemeinsam", playlist_id=M1, name="CinematekAI · Gemeinsam", inhalt=""))
    s.commit()
fremd = next(iter(LISTEN.von(JB)))
with get_session() as s:
    z = s.get(JellyfinListe, (A, "merkliste"))
    eigene_md = z.playlist_id
    z.playlist_id = fremd                              # ID einer Liste von B
    s.add(z)
    s.commit()
erg = W.entfernen(A)
pruefe(not LISTEN.film_geloescht, f"kein Film geloescht ({LISTEN.film_geloescht})")
pruefe(fremd in LISTEN.listen, "Liste einer anderen Person nicht geloescht")
pruefe(eigene_md in LISTEN.listen, "(nicht gemerkte eigene Liste bleibt - die App kennt sie nicht mehr)")
pruefe(not zeilen(A), f"Zeilen von A weg ({erg})")
del LISTEN.listen[eigene_md]

print("== Ausschalten")
r = ca.put("/konto/jellyfin-listen", json={"an": True})
pruefe(r.json()["ergebnis"] == {"fuer_dich": "neu", "merkliste": "neu"}, "wieder eingeschaltet")
LISTEN.stoerung = ("DELETE", 503)
r = ca.put("/konto/jellyfin-listen", json={"an": False})
j = r.json()
pruefe(j["einstellungen"]["jellyfin_listen"] is False and j["ergebnis"] == {"entfernt": 0, "offen": 2},
       f"Stoerung: nichts entfernt, gemerkt ({j['ergebnis']})")
pruefe(len(zeilen(A)) == 2 and len(LISTEN.von(JA)) == 2, "Listen und Zeilen bleiben bis zum naechsten Versuch")
vorher = len(LISTEN.schreibende())
ca.post(f"/watchlist/{M7}", json={"on": True, "media_type": "movie"})
warten()
pruefe(len(LISTEN.schreibende()) == vorher, "ausgeschaltet: keine Aenderung mehr")
LISTEN.stoerung = None
erg = W.alle_abgleichen()
pruefe(erg["entfernt"] == 2 and not LISTEN.von(JA) and not zeilen(A), f"Nachtlauf holt das Entfernen nach ({erg})")

print("== Fehler und ausstehende Rechte")
LISTEN.stoerung = ("POST", 500)
r = cc.put("/konto/jellyfin-listen", json={"an": True})
pruefe(r.status_code == 200 and set(r.json()["ergebnis"].values()) == {"fehler"} and not zeilen(C),
       f"Fehler beim Anlegen: 'fehler', nichts gemerkt ({r.json()['ergebnis']})")
LISTEN.stoerung = None
with get_session() as s:
    s.exec(delete(SichtbarkeitStand).where(SichtbarkeitStand.user_id == C))
    s.commit()
vorher = len(LISTEN.anfragen)
erg = W.abgleichen(C)
pruefe(erg == {"ausstehend": True} and len(LISTEN.anfragen) == vorher, f"Rechte ausstehend: nichts geschrieben ({erg})")
with get_session() as s:                               # Rechte wieder da (wie nach dem Sync)
    da = set(s.exec(select(SichtbarkeitStand.media_type).where(SichtbarkeitStand.user_id == C)).all())
    for typ in {"movie", "series"} - da:
        s.add(SichtbarkeitStand(user_id=C, media_type=typ))
    s.commit()
r = W.abgleichen(C)
pruefe(r.get("fuer_dich") == "neu" and r.get("merkliste") == "neu", f"danach angelegt ({r})")

print("== Konto entfernen raeumt mit ab")
pruefe(len(LISTEN.von(JC)) == 2, "C hat zwei Listen")
r = ca.delete(f"/admin/users/{C}")
pruefe(r.status_code == 200 and not LISTEN.von(JC) and not zeilen(C), f"Listen von C entfernt ({r.status_code})")
pruefe(not LISTEN.film_geloescht, "kein Film geloescht")

print("== Schema, Job, Texte")
with _engine.connect() as c:
    spalten = {r[1] for r in c.execute(text('PRAGMA table_info("personeinstellung")'))}
    v = {r[0] for r in c.execute(text("select version from schema_migration"))}
pruefe("jellyfin_listen" in spalten and 14 in v, "Migration 14: Spalte jellyfin_listen")
pruefe(JellyfinListe in konten.PERSONEN_TABELLEN and "jellyfinliste" in migrations._PERSONEN_TABELLEN,
       "Tabelle gehoert zum Konto (wird mit entfernt)")
pruefe("job_jellyfin_listen" in cron._T["de"] and "job_jellyfin_listen" in cron._T["en"], "Job-Beschreibung de/en")
quelle = (BACKEND / "cron.py").read_text(encoding="utf-8")
i_daily = quelle.index('        "daily_recommendations",\n        "jellyfin_listen",')
pruefe(i_daily > 0, "Nachtlauf: direkt nach der Tagesempfehlung")
FRONT = BACKEND.parent / "frontend" / "src"
for datei, schluessel in (("konto.js", ("listenTitel", "listenText", "listeFuerDich", "listeMerkliste",
                                         "listeGemeinsam", "listenKlein", "listenSchalter", "listenLaeuft",
                                         "listenAngelegt", "listenEntfernt", "listenFehler", "listenOffen",
                                         "listenAusstehend", "listenStand", "listenAnzahl")),
                          ("gemeinsam.js", ("inJellyfin", "inJellyfinLang", "inJellyfinLaeuft", "inJellyfinOk",
                                            "inJellyfinOhneSerien"))):
    t = (FRONT / "lib" / "i18n" / datei).read_text(encoding="utf-8")
    de, en = t.split("\n  en: {", 1)
    fehlt = [k for k in schluessel if f"    {k}:" not in de or f"    {k}:" not in en]
    pruefe(not fehlt, f"{datei}: alle Texte de/en ({fehlt})")
seite = (FRONT / "routes" / "konto" / "+page.svelte").read_text(encoding="utf-8")
pruefe("/api/konto/jellyfin-listen" in seite and 'role="switch"' in seite, "Mein Konto: Schalter")
seite = (FRONT / "routes" / "together" / "+page.svelte").read_text(encoding="utf-8")
pruefe("/api/konto/jellyfin-listen/gemeinsam" in seite and "listenAn &&" in seite, "Gemeinsam: Knopf nur wenn an")

ende()
