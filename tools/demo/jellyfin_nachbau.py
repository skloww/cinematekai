"""Nachgestelltes Jellyfin fuer die Demo.

Beantwortet genau die Aufrufe, die CinematekAI macht (siehe jellyfin.py):
Katalog, Sehstand je Konto, NextUp, Folgen, Bilder, Anmeldung, Schreiben von
Favorit/Bewertung/gesehen. Der Zustand liegt im Speicher und wird beim Start
einmal festgelegt - Zeitstempel relativ zum Startzeitpunkt, danach fest, sonst
meldete jeder Abgleich "Verlauf geaendert".

Konten und Bibliothek kommen aus katalog.py; der Verlauf je Konto steht hier.
Jedes Passwort wird angenommen (es ist eine Demo, die nur auf 127.0.0.1 laeuft).
"""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl

import httpx

import katalog

TICKS_MIN = 600_000_000


def film_id(nr: int) -> str:
    return f"a{nr:031x}"


def serie_id(nr: int) -> str:
    return f"b{nr:031x}"


def folge_id(snr: int, staffel: int, folge: int) -> str:
    return f"e{snr:011x}{staffel:010x}{folge:010x}"


# Verlauf je Konto. Filme: nr -> (tage_her, bewertung 0-10 oder None, favorit, fortschritt%)
#   fortschritt None = ganz gesehen; Zahl = angefangen (Weiterschauen).
# Serien: nr -> (gesehene Folgen, tage_her, favorit)
VERLAUF = {
    "Mira": {
        # Krimis/Mystery mit Thriller-Einschlag bleiben fuer Mira und Jonas
        # ungesehen: dort ueberschneiden sich ihre Geschmaecker ("Gemeinsam").
        "filme": {1: (40, 9.0, True, None), 4: (12, 9.0, True, None), 44: (60, 8.0, False, None),
                  19: (25, 8.0, False, None), 6: (200, 7.0, False, None), 30: (18, 7.0, False, None),
                  22: (90, 7.0, False, None), 23: (33, 7.0, False, None), 20: (150, 6.0, False, None),
                  39: (70, 8.0, False, None), 5: (300, 3.0, False, None),
                  9: (2, None, False, 40)},
        "serien": {101: (7, 2, False), 105: (2, 45, False), 106: (6, 400, False)},
    },
    "Jonas": {
        "filme": {2: (30, 9.0, True, None), 8: (60, 8.0, False, None), 11: (100, 7.0, False, None),
                  32: (140, 7.0, False, None), 5: (200, 6.0, False, None), 45: (80, 7.0, False, None),
                  10: (20, 8.0, False, None), 35: (520, 5.0, False, None),
                  31: (240, 8.0, True, None)},
        "serien": {102: (40, 300, False), 107: (8, 10, False)},
    },
    "Lea": {
        "filme": {13: (90, 7.0, False, None), 14: (40, 8.0, True, None), 21: (15, 8.0, False, None),
                  20: (120, 9.0, True, None), 46: (8, 8.0, False, None), 15: (200, 7.0, False, None),
                  18: (300, 7.0, False, None), 41: (25, 8.0, False, None), 24: (400, 6.0, False, None),
                  10: (60, 7.0, False, None)},
        "serien": {103: (14, 3, True)},
    },
    "Pip": {
        "filme": {25: (5, 10.0, True, None), 26: (20, 9.0, False, None), 27: (45, 8.0, False, None),
                  18: (70, 8.0, False, None), 15: (100, 9.0, False, None), 3: (12, 9.0, True, None),
                  13: (150, 7.0, False, None)},
        "serien": {104: (12, 1, False)},
    },
}


def _iso(t: datetime | None) -> str | None:
    return t.strftime("%Y-%m-%dT%H:%M:%S.0000000Z") if t else None


class JellyfinNachbau:
    def __init__(self, sprache: str, bilder: Path, jetzt: datetime):
        self.sprache = sprache
        self.bilder = bilder
        self.jetzt = jetzt.replace(second=0, microsecond=0, tzinfo=None)
        self.lock = threading.Lock()
        self.konten = {k["jf"]: k for k in katalog.KONTEN}
        self.lib = katalog.KONTEN[0]["jf"]           # Mira, Admin = Bibliothekskonto
        self.filme = {film_id(f["nr"]): f for f in katalog.FILME}
        self.serien = {serie_id(s["nr"]): s for s in katalog.SERIEN}
        self.folgen = {}                             # id -> (serie, staffel, folge, laufende nr)
        for s in katalog.SERIEN:
            n = 0
            for st, anzahl in enumerate(s["staffeln"], start=1):
                for fo in range(1, anzahl + 1):
                    n += 1
                    self.folgen[folge_id(s["nr"], st, fo)] = (s, st, fo, n)
        self.daten: dict[tuple[str, str], dict] = {}   # (jf-user, item) -> UserData
        # Wiedergabelisten wie Jellyfin 12.4 mit dem API-Schluessel (siehe
        # backend/wiedergabelisten.py): id -> {name, owner, eintraege [(item, eintrag)]}
        self.listen: dict[str, dict] = {}
        self._verlauf_anlegen()

    # --- Zustand ---------------------------------------------------------------
    def _zeit(self, tage: float, stunde: int = 20) -> datetime:
        return (self.jetzt - timedelta(days=tage)).replace(hour=stunde, minute=15)

    def _verlauf_anlegen(self):
        for k in katalog.KONTEN:
            v = VERLAUF.get(k["name"], {})
            for nr, (tage, wertung, fav, prozent) in v.get("filme", {}).items():
                f = self.filme[film_id(nr)]
                ud = self._leer()
                ud.update({"IsFavorite": fav, "Rating": wertung,
                           "LastPlayedDate": _iso(self._zeit(tage)), "Played": prozent is None,
                           "PlayCount": 1 if prozent is None else 0})
                if prozent is not None:
                    ud["PlaybackPositionTicks"] = int(f["minuten"] * TICKS_MIN * prozent / 100)
                self.daten[(k["jf"], film_id(nr))] = ud
            for snr, (gesehen, tage, fav) in v.get("serien", {}).items():
                sid = serie_id(snr)
                self.daten[(k["jf"], sid)] = dict(self._leer(), IsFavorite=fav,
                                                  LastPlayedDate=_iso(self._zeit(tage, 21)))
                for fid, (s, st, fo, n) in self.folgen.items():
                    if s["nr"] == snr and n <= gesehen:
                        # aeltere Folgen frueher gesehen, die letzte am Tag tage_her
                        self.daten[(k["jf"], fid)] = dict(
                            self._leer(), Played=True, PlayCount=1,
                            LastPlayedDate=_iso(self._zeit(tage + (gesehen - n) * 2, 21)))

    @staticmethod
    def _leer() -> dict:
        return {"Played": False, "PlayCount": 0, "IsFavorite": False, "Rating": None,
                "PlaybackPositionTicks": 0}

    def _ud(self, nutzer: str, item: str) -> dict:
        return dict(self.daten.get((nutzer, item)) or self._leer())

    def sieht(self, nutzer: str, eintrag: dict) -> bool:
        grenze = (self.konten.get(nutzer) or {}).get("max_fsk")
        return grenze is None or eintrag["fsk"] <= grenze

    # --- Objekte -----------------------------------------------------------------
    def _freigabe(self, fsk: int) -> str:
        return f"FSK-{fsk}" if self.sprache == "de" else katalog.FSK_EN[fsk]

    def _film(self, fid: str, nutzer: str) -> dict:
        f = self.filme[fid]
        genres = [katalog.GENRE_DE.get(g, g) if self.sprache == "de" else g for g in f["genres"]]
        people = [{"Name": f["regie"], "Type": "Director"}] + [
            {"Name": n, "Type": "Actor"} for n in f["besetzung"]]
        streams = [{"Type": "Video"}] + [
            {"Type": "Audio", "Language": "ger" if t == "deu" else t} for t in f["ton"]]
        ud = self._ud(nutzer, fid)
        return {"Id": fid, "Name": f[self.sprache], "Type": "Movie", "ProductionYear": f["jahr"],
                "RunTimeTicks": f["minuten"] * TICKS_MIN, "CommunityRating": f["wertung"],
                "OfficialRating": self._freigabe(f["fsk"]), "Genres": genres,
                "Overview": f[f"inhalt_{self.sprache}"], "Taglines": [], "Studios": [],
                "People": people, "MediaStreams": streams, "ProviderIds": {},
                "DateCreated": _iso(self._zeit(f["hinzu_tage"], 9)), "UserData": ud}

    def _serie(self, sid: str, nutzer: str) -> dict:
        s = self.serien[sid]
        gesamt = sum(s["staffeln"])
        gesehen = sum(1 for fid, (x, *_r) in self.folgen.items()
                      if x is s and self._ud(nutzer, fid)["Played"])
        laeuft = s["jahr"] >= 2020
        ende = None if laeuft else f"{s['jahr'] + len(s['staffeln']) - 1}-11-01T00:00:00.0000000Z"
        ud = self._ud(nutzer, sid)
        ud["UnplayedItemCount"] = gesamt - gesehen
        return {"Id": sid, "Name": s[self.sprache], "Type": "Series", "ProductionYear": s["jahr"],
                "EndDate": ende, "Status": "Continuing" if laeuft else "Ended",
                "RunTimeTicks": s["folge_min"] * TICKS_MIN, "CommunityRating": s["wertung"],
                "OfficialRating": self._freigabe(s["fsk"]), "Genres": s["genres"],
                "Overview": s[f"inhalt_{self.sprache}"], "Taglines": [], "Studios": [], "People": [],
                "ChildCount": len(s["staffeln"]), "RecursiveItemCount": gesamt, "ProviderIds": {},
                "DateCreated": _iso(self._zeit(s["hinzu_tage"], 9)), "UserData": ud}

    def _folge(self, fid: str, nutzer: str) -> dict:
        s, st, fo, n = self.folgen[fid]
        name = f"Folge {fo}" if self.sprache == "de" else f"Episode {fo}"
        inhalt = (f"Staffel {st}, Folge {fo} von „{s['de']}“." if self.sprache == "de"
                  else f"Season {st}, episode {fo} of “{s['en']}”.")
        return {"Id": fid, "SeriesId": serie_id(s["nr"]), "Type": "Episode", "Name": name,
                "ParentIndexNumber": st, "IndexNumber": fo, "Overview": inhalt,
                "RunTimeTicks": s["folge_min"] * TICKS_MIN,
                "PremiereDate": f"{s['jahr'] + st - 1}-{1 + (fo % 12):02d}-10T00:00:00.0000000Z",
                "UserData": self._ud(nutzer, fid),
                "MediaStreams": [{"Type": "Audio", "Language": "ger"}, {"Type": "Audio", "Language": "eng"}]}

    # --- HTTP ----------------------------------------------------------------------
    def antwort(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            try:
                return self._route(request)
            except KeyError:
                return httpx.Response(404, json={"error": "not found"})

    def _route(self, req: httpx.Request) -> httpx.Response:
        teile = [t for t in req.url.path.split("/") if t]
        q = {k.lower(): v for k, v in parse_qsl(req.url.query.decode() if isinstance(req.url.query, bytes)
                                                 else str(req.url.query))}
        nutzer = (q.get("userid") or self.lib).lower()
        m = req.method

        if teile == ["System", "Info", "Public"]:
            return httpx.Response(200, json={"ServerName": "Demo", "Version": "10.11.0",
                                             "ProductName": "Jellyfin Server",
                                             "Id": "e0" * 16, "StartupWizardCompleted": True})
        if teile == ["Users", "AuthenticateByName"] and m == "POST":
            name = (json.loads(req.content or b"{}").get("Username") or "").strip().lower()
            k = next((k for k in katalog.KONTEN if k["name"].lower() == name), None)
            if not k:
                return httpx.Response(401, text="")
            return httpx.Response(200, json={"User": self._user(k), "AccessToken": f"demo-{k['jf'][:8]}",
                                             "ServerId": "e0" * 16})
        if teile == ["Users"]:
            return httpx.Response(200, json=[self._user(k) for k in katalog.KONTEN])

        if teile == ["Items"]:
            items = self._items(nutzer, q)
            if q.get("ids"):
                ids = {i.strip().lower() for i in q["ids"].split(",")}
                items += [{"Id": pid, "Type": "Playlist", "Name": l["name"]}
                          for pid, l in self.listen.items() if pid in ids and l["owner"] == nutzer]
            return httpx.Response(200, json={"Items": items})
        if len(teile) == 2 and teile[0] == "Items" and m == "DELETE":
            if teile[1].lower() in self.listen:
                del self.listen[teile[1].lower()]
                return httpx.Response(204)
            return httpx.Response(403, json={})          # in der Demo wird sonst nichts geloescht
        if len(teile) == 2 and teile[0] == "Items":
            return httpx.Response(404, json={})          # Trailer-Pfad: keiner
        if teile and teile[0] == "Playlists":
            return self._liste(teile, q, m, req)
        if len(teile) >= 4 and teile[0] == "Items" and teile[2] == "Images":
            return self._bild(teile[1], teile[3])

        if len(teile) == 3 and teile[0] == "Shows" and teile[2] == "Episodes":
            sid = teile[1]
            nutzer = (q.get("userid") or self.lib).lower()
            return httpx.Response(200, json={"Items": [self._folge(fid, nutzer) for fid, (s, *_r)
                                                       in self.folgen.items() if serie_id(s["nr"]) == sid]})
        if teile == ["Shows", "NextUp"]:
            return httpx.Response(200, json={"Items": self._next_up(nutzer)})

        if len(teile) == 2 and teile[0] == "UserFavoriteItems":
            ud = self.daten.setdefault((nutzer, teile[1]), self._leer())
            ud["IsFavorite"] = m == "POST"
            return httpx.Response(200, json=ud)
        if len(teile) == 3 and teile[0] == "UserItems" and teile[2] == "UserData" and m == "POST":
            ud = self.daten.setdefault((nutzer, teile[1]), self._leer())
            body = json.loads(req.content or b"{}")
            for feld in ("Rating", "PlayCount", "PlaybackPositionTicks", "LastPlayedDate", "Played",
                         "IsFavorite"):
                if feld in body:
                    ud[feld] = body[feld]
            return httpx.Response(200, json=ud)
        if len(teile) == 3 and teile[0] == "UserItems" and teile[2] == "Rating" and m == "DELETE":
            ud = self.daten.setdefault((nutzer, teile[1]), self._leer())
            ud["Rating"] = None
            return httpx.Response(200, json=ud)
        if len(teile) == 2 and teile[0] == "UserPlayedItems":
            ud = self.daten.setdefault((nutzer, teile[1]), self._leer())
            if m == "POST":
                ud.update(Played=True, PlayCount=int(ud.get("PlayCount") or 0) + 1,
                          PlaybackPositionTicks=0,
                          LastPlayedDate=q.get("dateplayed") or _iso(datetime.utcnow()))
            else:
                ud.update(Played=False, PlayCount=0, LastPlayedDate=None)
            return httpx.Response(200, json=ud)
        return httpx.Response(404, json={"error": "unbekannt"})

    def _liste(self, teile: list, q: dict, m: str, req: httpx.Request) -> httpx.Response:
        if teile == ["Playlists"] and m == "POST":
            body = json.loads(req.content or b"{}")
            pid = uuid.uuid4().hex
            owner = str(body.get("UserId") or "").lower()
            self.listen[pid] = {"name": body.get("Name") or "", "owner": owner, "eintraege": []}
            self._hinzu(pid, body.get("Ids") or [])
            return httpx.Response(200, json={"Id": pid})
        pid = teile[1].lower() if len(teile) > 1 else ""
        liste = self.listen.get(pid)
        if len(teile) == 2:
            return httpx.Response(400, text="Error processing request.")   # wie 12.4 mit Schluessel
        if len(teile) == 3 and teile[2] == "Items":
            if m == "GET":
                if not q.get("userid"):
                    return httpx.Response(400, text="Error processing request.")
                if liste is None or liste["owner"] != q["userid"].lower():
                    return httpx.Response(404, json={})
                return httpx.Response(200, json={"Items": [
                    {"Id": i, "PlaylistItemId": e, "Type": "Movie", "Name": self.filme[i]["titel"]
                     if i in self.filme and "titel" in self.filme[i] else i} for i, e in liste["eintraege"]]})
            if liste is None:
                return httpx.Response(404, json={})
            if m == "DELETE":
                weg = {e for e in (q.get("entryids") or "").split(",") if e}
                liste["eintraege"] = [(i, e) for i, e in liste["eintraege"] if e not in weg]
                return httpx.Response(204)
            if m == "POST":
                self._hinzu(pid, [i for i in (q.get("ids") or "").split(",") if i])
                return httpx.Response(204)
        return httpx.Response(404, json={})

    def _hinzu(self, pid: str, ids: list) -> None:
        for i in ids:
            self.listen[pid]["eintraege"].append((str(i).lower(), uuid.uuid4().hex))

    def _user(self, k: dict) -> dict:
        return {"Name": k["name"], "Id": k["jf"], "Policy": {"IsAdministrator": k["admin"]}}

    def _items(self, nutzer: str, q: dict) -> list[dict]:
        if q.get("parentid"):
            return []                                    # keine Sammlungen in der Demo
        typen = {t.strip() for t in (q.get("includeitemtypes") or "Movie,Series").split(",")}
        ids = {i.strip().lower() for i in q["ids"].split(",")} if q.get("ids") else None
        aus = []
        if "Movie" in typen:
            aus += [self._film(fid, nutzer) for fid, f in self.filme.items()
                    if self.sieht(nutzer, f) and (ids is None or fid in ids)]
        if "Series" in typen:
            aus += [self._serie(sid, nutzer) for sid, s in self.serien.items()
                    if self.sieht(nutzer, s) and (ids is None or sid in ids)]
        return aus

    def _next_up(self, nutzer: str) -> list[dict]:
        aus = []
        for sid, s in self.serien.items():
            if not self.sieht(nutzer, s):
                continue
            reihe = sorted(((n, fid) for fid, (x, _st, _fo, n) in self.folgen.items() if x is s))
            gesehen = [fid for _n, fid in reihe if self._ud(nutzer, fid)["Played"]]
            if gesehen and len(gesehen) < len(reihe):
                naechste = reihe[len(gesehen)][1]
                aus.append(self._folge(naechste, nutzer))
        return aus

    def _bild(self, item: str, typ: str) -> httpx.Response:
        if item in self.filme:
            nr = self.filme[item]["nr"]
        elif item in self.serien:
            nr = self.serien[item]["nr"]
        elif item in self.folgen:
            nr, typ = self.folgen[item][0]["nr"], "Backdrop"
        else:
            return httpx.Response(404)
        datei = {"Primary": "poster", "Backdrop": "hintergrund"}.get(typ)
        pfad = self.bilder / f"{datei}-{nr}.png" if datei else None
        if not pfad or not pfad.exists():
            return httpx.Response(404)
        return httpx.Response(200, headers={"Content-Type": "image/png"}, content=pfad.read_bytes())
