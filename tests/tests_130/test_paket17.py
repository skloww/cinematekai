"""Test Paket 17 (12/2026): Trailer-Clips in CinematekAI (trailerclips.py, medienpfad.py).

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_paket17.py

Ohne Netz: GitHub (Releases), TMDB, YouTube-oEmbed und Jellyfin sind nachgestellt,
yt-dlp und ffmpeg sind kleine Python-Attrappen. yt-dlp wird dabei ueber den
nachgestellten GitHub-Download "installiert" (mit Pruefsumme).
Geprueft:
  * Einstellung trailer.modus: off | play (Vorgabe) | create, nur Admins, nur diese Werte
  * off/play: kein Download, keine Netzabfrage, nichts geschrieben, kein Hinweis,
    yt-dlp/Versionsabfrage abgelehnt (409); off: Trailer-Endpunkt 404 ohne Jellyfin
    und Medienordner, /auth/me meldet trailer=false
  * medienpfad: gleicher Pfad, anderer Praefix (gelernt), nichts ausserhalb der Wurzel
  * yt-dlp installieren / Pruefsumme falsch / aktualisieren / zurueck, Hinweis fuer den Admin
  * Lauf: Auswahl (Studio vor Sammelkanal), Startsekunde, Ersatz vorhandener Clips,
    Uebernahme des frueheren Trailer-Skripts, Fehlschlag-Fristen, gemeinsamer Ordner,
    YouTube-Sperre (kein Fehlschlag), Probelauf, Aufraeumen, Jellyfin-Scan nur bei neuen Clips
  * API-Endpunkte (Admin/kein Admin), cron-Job + Texte de/en, Image/Compose
"""
import _aufbau  # noqa: E402
from _aufbau import pruefe, ende, starten, client, BACKEND, JF_HOST, ordner, M1  # noqa: E402

import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402
import urllib.parse  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

jf, ids = starten()
A, B = ids["A"], ids["B"]

import httpx  # noqa: E402
import cron  # noqa: E402
import jellyfin  # noqa: E402
import main  # noqa: E402
import medienpfad  # noqa: E402
import settings  # noqa: E402
import trailerclips as T  # noqa: E402
from database import TrailerClip, get_session  # noqa: E402
from sqlmodel import select  # noqa: E402

REPO = BACKEND.parent
ca, cb = client(A), client(B)
T.PAUSE = 0

# ------------------------------------------------------------------ Attrappen

ATT = ordner / "attrappen"
ATT.mkdir()
AUFRUF_LOG = ordner / "aufrufe.jsonl"
os.environ["AUFRUF_LOG"] = str(AUFRUF_LOG)
os.environ["FAKE_SPERRE"] = ""
os.environ["FAKE_FEHLT"] = ""

YTDLP_QUELLE = r'''
import json, os, re, sys
VERSION = "@VERSION@"
a = sys.argv[1:]
if "--version" in a:
    print(VERSION)
    sys.exit(0)
open(os.environ["AUFRUF_LOG"], "a").write(json.dumps({"tool": "yt-dlp", "args": a}) + "\n")
url = a[-1]
ziel = a[a.index("-o") + 1]
key = re.search(r"v=([\w-]{11})", url).group(1)
if key in os.environ.get("FAKE_SPERRE", "").split(","):
    sys.stderr.write("ERROR: unable to download video data: HTTP Error 403: Forbidden\n")
    sys.exit(1)
if key in os.environ.get("FAKE_FEHLT", "").split(","):
    sys.stderr.write("ERROR: [youtube] %s: Video unavailable\n" % key)
    sys.exit(1)
open(ziel.replace("%(ext)s", "webm"), "w").write("VIDEO:" + key)
'''
(ATT / "ffmpeg.py").write_text(r'''
import json, os, sys
a = sys.argv[1:]
if "-y" not in a:
    inhalt = open(a[a.index("-i") + 1], "rb").read(16)
    if inhalt.startswith(b"VIDEO:"):
        dauer, ton = "00:02:30.00", False          # frisch geladener Trailer
    elif inhalt.startswith(b"FREMD"):
        dauer, ton = "00:02:10.00", True           # ganzer Trailer mit Ton aus einem anderen Werkzeug
    else:
        dauer, ton = "00:00:25.00", False          # Clip wie von CinematekAI
    sys.stderr.write("  Duration: " + dauer + ", start: 0.000000, bitrate: 900 kb/s\n")
    sys.stderr.write("    Stream #0:0: Video: h264\n")
    if ton:
        sys.stderr.write("    Stream #0:1(eng): Audio: aac (LC)\n")
    sys.exit(1)
open(os.environ["AUFRUF_LOG"], "a").write(json.dumps({"tool": "ffmpeg", "args": a}) + "\n")
quelle = open(a[a.index("-i") + 1]).read()
kopf = ("CLIP:" + quelle + "|ss=" + a[a.index("-ss") + 1] + "|").encode()
open(a[-1], "wb").write(kopf + b"0" * (200_000 - len(kopf)))
''')
T._ffmpeg_befehl = lambda: [sys.executable, str(ATT / "ffmpeg.py")]
T.ffmpeg_pfad = lambda: str(ATT / "ffmpeg.py")
T.js_laufzeit = lambda: "/usr/bin/qjs"


def ytdlp_datei(version: str) -> bytes:
    return YTDLP_QUELLE.replace("@VERSION@", version).encode()


def aufrufe(tool):
    if not AUFRUF_LOG.exists():
        return []
    return [json.loads(z)["args"] for z in AUFRUF_LOG.read_text().splitlines() if json.loads(z)["tool"] == tool]


# ------------------------------------------------------------------ Medienordner

MEDIEN = ordner / "medien"
medienpfad.wurzel = lambda: str(MEDIEN)


def film_ordner(name, clip=None, unterordner="Filme"):
    d = MEDIEN / unterordner / name
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.mkv").write_text("x")
    if clip:
        (d / "backdrops").mkdir(exist_ok=True)
        (d / "backdrops" / "trailer.mp4").write_bytes(clip.encode() + b"0" * 200_000)
    return d


def clip(d: Path):
    p = d / "backdrops" / "trailer.mp4"
    return p.read_bytes()[:60].decode(errors="replace") if p.exists() else None


ORD = {k: film_ordner(f"Film {k}", f"ALT-{k}" if k in "BCGH" else None) for k in "ABCDEFGHI"}
(ORD["I"] / "Film J.mkv").write_text("x")                     # zwei Filme in einem Ordner
SERIE = MEDIEN / "Serien" / "Serie S"
SERIE.mkdir(parents=True)
(ordner / "geheim").mkdir()
(ordner / "geheim" / "x.mkv").write_text("x")
# Rest des frueheren Trailer-Skripts in einem backdrops-Ordner
(ORD["B"] / "backdrops" / "trailer.mp4.tmp.mp4").write_text("halb")


def item(i, name, tmdb, trailers=(), typ="Movie", pfad=None):
    return {"Id": i, "Name": name, "OriginalTitle": name, "Type": typ,
            "Path": pfad or f"/media/Filme/{name}/{name}.mkv",
            "ProviderIds": {"Tmdb": tmdb} if tmdb else {},
            "RemoteTrailers": [{"Url": u} for u in trailers]}


ID = {k: f"{ord(k):02x}" * 16 for k in "ABCDEFGHIJS"}
ITEMS = [
    item(ID["A"], "Film A", "1", ["https://www.youtube.com/watch?v=kinoA000001"]),
    item(ID["B"], "Film B", "2"),
    item(ID["C"], "Film C", "3", ["https://www.youtube.com/watch?v=jfC00000001"]),
    item(ID["D"], "Film D", "4", ["https://www.youtube.com/watch?v=gone0000001"]),
    item(ID["E"], "Film E", "5"),
    item(ID["F"], "Film F", "6"),
    item(ID["G"], "Film G", "7"),
    item(ID["H"], "Film H", "8"),
    item(ID["I"], "Film I", "10"),
    item(ID["J"], "Film J", "11", pfad="/media/Filme/Film I/Film J.mkv"),
    item(ID["S"], "Serie S", "9", typ="Series", pfad="/media/Serien/Serie S"),
    item("ee" * 16, "Ausserhalb", "12", pfad="/media/../geheim/x.mkv"),
]

TMDB = {
    ("movie", "1"): {"original_language": "en", "videos": {"results": [
        {"key": "kinoA000001", "site": "YouTube", "type": "Trailer", "official": True, "iso_639_1": "de",
         "size": 1080, "name": "Film A Trailer Deutsch"},
        {"key": "studioA0001", "site": "YouTube", "type": "Trailer", "official": True, "iso_639_1": "en",
         "size": 1080, "name": "Film A - Official Trailer"},
        {"key": "featA000001", "site": "YouTube", "type": "Featurette", "official": True, "iso_639_1": "en",
         "size": 1080, "name": "Behind the scenes"},
        {"key": "vimeoA00001", "site": "Vimeo", "type": "Trailer", "official": True, "iso_639_1": "en",
         "size": 1080, "name": "Trailer"}]}},
    ("movie", "2"): {"original_language": "en", "videos": {"results": [
        {"key": "studioB0001", "site": "YouTube", "type": "Trailer", "official": True, "iso_639_1": "en",
         "size": 1080, "name": "Film B - Official Trailer"}]}},
    ("movie", "3"): {"original_language": "en", "videos": {"results": [
        {"key": "studioC0001", "site": "YouTube", "type": "Trailer", "official": True, "iso_639_1": "de",
         "size": 1080, "name": "Film C - Offizieller Trailer"}]}},
    ("movie", "4"): {"original_language": "en", "videos": {"results": []}},
    ("movie", "5"): {"original_language": "ko", "videos": {"results": []}},
    ("movie", "5/videos"): {"results": [
        {"key": "studioE0001", "site": "YouTube", "type": "Trailer", "official": True, "iso_639_1": "ko",
         "size": 1080, "name": "Film E Official Trailer"}]},
    ("movie", "6"): {"original_language": "en", "videos": {"results": [
        {"key": "studioF0001", "site": "YouTube", "type": "Trailer", "official": True, "iso_639_1": "en",
         "size": 1080, "name": "Film F Official Trailer"}]}},
    ("movie", "7"): {"original_language": "en", "videos": {"results": [
        {"key": "studioG0001", "site": "YouTube", "type": "Trailer", "official": True, "iso_639_1": "en",
         "size": 1080, "name": "Film G Official Trailer"}]}},
    ("movie", "8"): {"original_language": "en", "videos": {"results": [
        {"key": "fanH0000001", "site": "YouTube", "type": "Trailer", "official": False, "iso_639_1": "en",
         "size": 720, "name": "Film H Trailer"}]}},
    ("movie", "10"): {"original_language": "en", "videos": {"results": [
        {"key": "studioI0001", "site": "YouTube", "type": "Trailer", "official": True, "iso_639_1": "en",
         "size": 1080, "name": "Film I Official Trailer"}]}},
    ("movie", "11"): {"original_language": "en", "videos": {"results": [
        {"key": "studioJ0001", "site": "YouTube", "type": "Trailer", "official": True, "iso_639_1": "en",
         "size": 1080, "name": "Film J Official Trailer"}]}},
    ("tv", "9"): {"original_language": "en", "videos": {"results": [
        {"key": "studioS0001", "site": "YouTube", "type": "Trailer", "official": True, "iso_639_1": "de",
         "size": 1080, "name": "Serie S Offizieller Trailer"}]}},
}
OEMBED = {
    "kinoA000001": ("FILM A Trailer German Deutsch (2026)", "KinoCheck"),
    "studioA0001": ("Film A | Official Trailer", "Universal Pictures"),
    "studioB0001": ("Film B | Official Trailer", "Paramount Pictures"),
    "studioC0001": ("FILM C | Offizieller Trailer", "Sony Pictures DE"),
    "jfC00000001": ("Film C Trailer (2019)", "Movieclips Trailers"),
    "studioE0001": ("Film E Official Trailer", "CJ ENM Movie"),
    "studioF0001": ("Film F Official Trailer", "Lionsgate"),
    "studioG0001": ("Film G Official Trailer", "A24"),
    "fanH0000001": ("Film H Trailer", "Random Uploads"),
    "studioI0001": ("Film I Official Trailer", "Focus Features"),
    "studioJ0001": ("Film J Official Trailer", "Focus Features"),
    "studioS0001": ("Serie S | Offizieller Trailer", "Netflix"),
}
GH = {"tag": "2026.12.06", "datei": ytdlp_datei("2026.12.06"), "summe": None, "erreichbar": True}
NETZ = {"tmdb": 0, "oembed": 0, "github": 0, "refresh": 0, "tmdb_token": "tmdbtest"}


def gh_summe():
    return GH["summe"] or hashlib.sha256(GH["datei"]).hexdigest()


def netz(request):
    host, pfad, p = request.url.host, request.url.path, request.url.params
    if host == JF_HOST:
        if request.method == "GET" and pfad == "/Items" and p.get("IncludeItemTypes") == "Movie,Series":
            NETZ["items_params"] = dict(p)
            return httpx.Response(200, request=request, json={"Items": ITEMS})
        if request.method == "GET" and pfad.startswith("/Items/") and pfad.count("/") == 2:
            iid = pfad.split("/")[2]
            treffer = [i for i in ITEMS if i["Id"] == iid]
            if treffer:
                return httpx.Response(200, request=request, json={"Path": treffer[0]["Path"]})
        if request.method == "POST" and pfad == "/Library/Refresh":
            NETZ["refresh"] += 1
            return httpx.Response(204, request=request)
        return jf(request)
    if host == "api.github.com":
        NETZ["github"] += 1
        if not GH["erreichbar"]:
            return httpx.Response(503, request=request)
        return httpx.Response(200, request=request, json={"tag_name": GH["tag"]})
    if host == "github.com":
        teile = pfad.split("/")      # /yt-dlp/yt-dlp/releases/download/<tag>/<datei>
        if len(teile) == 7 and teile[5] == GH["tag"]:
            if teile[6] == "yt-dlp":
                return httpx.Response(200, request=request, content=GH["datei"])
            if teile[6] == "SHA2-256SUMS":
                return httpx.Response(200, request=request,
                                      content=f"{'0' * 64}  yt-dlp_linux\n{gh_summe()}  yt-dlp\n".encode())
        return httpx.Response(404, request=request)
    if host == "api.themoviedb.org":
        NETZ["tmdb"] += 1
        if request.headers.get("Authorization") != "Bearer " + NETZ["tmdb_token"]:
            return httpx.Response(401, request=request)
        teile = pfad.split("/")      # /3/movie/1 oder /3/movie/5/videos
        schluessel = (teile[2], "/".join(teile[3:]))
        if schluessel not in TMDB:
            return httpx.Response(404, request=request)
        return httpx.Response(200, request=request, json=TMDB[schluessel])
    if host == "www.youtube.com" and pfad == "/oembed":
        NETZ["oembed"] += 1
        key = T.youtube_key(p.get("url"))
        if key in OEMBED:
            titel, kanal = OEMBED[key]
            return httpx.Response(200, request=request, json={"title": titel, "author_name": kanal})
        return httpx.Response(404 if key == "gone0000001" else 401, request=request)
    return httpx.Response(404, request=request)


_original = httpx.Client.__mro__[1]


class NetzClient(_original):
    def __init__(self, *a, **kw):
        kw["transport"] = httpx.MockTransport(netz)
        super().__init__(*a, **kw)


httpx.Client = NetzClient
settings.speichern("tmdb", {"bearer": "tmdbtest"})

# ------------------------------------------------------------------ 1) medienpfad

print("medienpfad")
medienpfad.vergessen()
film = str(ORD["A"] / "Film A.mkv")
pruefe(medienpfad.lokal("/media/Filme/Film A/Film A.mkv") == os.path.realpath(film),
       "anderer Praefix: Datei gefunden")
z = medienpfad.zuordnung()
pruefe(z and z["jellyfin"] == "/media" and not z["gleich"], f"Zuordnung gelernt ({z})")
pruefe(medienpfad.lokal("/data/filme/Filme/Film A/Film A.mkv") == os.path.realpath(film),
       "noch ein anderer Praefix: ebenfalls gefunden")
pruefe(medienpfad.lokal("/media/../geheim/x.mkv") is None, "nichts ausserhalb der Medienwurzel")
pruefe(medienpfad.lokal("/irgendwo/Film A.mkv") is None, "nur der Dateiname reicht nicht")
pruefe(medienpfad.lokal("relativ/x.mkv") is None and medienpfad.lokal(None) is None, "ungueltige Pfade")
pruefe(medienpfad.lokal(film, str(MEDIEN)) == os.path.realpath(film), "Pfad wie er ist")
z = medienpfad.zuordnung()
pruefe(z["jellyfin"] == "/media" and z["anzahl"] == 2, f"zwei Zuordnungen gemerkt, erste wird angezeigt ({z})")
pruefe(medienpfad.lokal("/media/Filme/Film B/Film B.mkv") == os.path.realpath(ORD["B"] / "Film B.mkv")
       and medienpfad.lokal("/data/filme/Filme/Film B/Film B.mkv") == os.path.realpath(ORD["B"] / "Film B.mkv"),
       "beide Zuordnungen wirken")
pruefe(medienpfad.lokal(r"D:\Medien\Filme\Film A\Film A.mkv") == os.path.realpath(film),
       "Jellyfin unter Windows: Laufwerkspfad")
pruefe(medienpfad.lokal(r"\\nas\medien\Filme\Film A\Film A.mkv") == os.path.realpath(film),
       "Jellyfin unter Windows: Netzwerkpfad")
medienpfad.vergessen()
pruefe(medienpfad.lokal(film) and medienpfad.zuordnung()["gleich"], "gleicher Pfad wird als gleich gemeldet")
medienpfad.vergessen()

# ------------------------------------------------------------------ 2) Einstellung + API ohne yt-dlp

print("Modi und API")


def zaehler():
    return (NETZ["github"], NETZ["tmdb"], NETZ["oembed"], NETZ["refresh"])


def modus(m):
    r = ca.put("/admin/settings/trailer", json={"modus": m})
    pruefe(r.status_code == 200, f"Admin stellt Modus {m} ein ({r.status_code})")


ENDPUNKT_CLIP = ATT / "endpunkt.mp4"
ENDPUNKT_CLIP.write_bytes(b"MP4" * 1000)
TP_AUFRUFE = []
_trailer_pfad_echt = main.trailer_pfad


def trailer_pfad_attrappe(item_id, medien_wurzel="/media"):
    TP_AUFRUFE.append(item_id)
    return str(ENDPUNKT_CLIP)


main.trailer_pfad = trailer_pfad_attrappe

pruefe(settings.get("trailer") == {"modus": "play"}, "Vorgabe: nur abspielen")
pruefe(cb.get("/admin/trailer").status_code == 403, "Status nur fuer Admins")
pruefe(cb.post("/admin/trailer/ytdlp").status_code == 403, "yt-dlp installieren nur fuer Admins")
pruefe(cb.post("/admin/trailer/pruefen").status_code == 403, "Versionsabfrage nur fuer Admins")
pruefe(cb.put("/admin/settings/trailer", json={"modus": "create"}).status_code == 403, "Modus nur fuer Admins")
pruefe(all(ca.put("/admin/settings/trailer", json={"modus": f}).status_code == 400
           for f in ("an", True, "", "CREATE", None)), "nur off, play und create")
pruefe(ca.put("/admin/settings/trailer", json={"aktiv": True}).status_code == 400, "kein Feld 'aktiv'")
pruefe(settings.get("trailer") == {"modus": "play"}, "nach Fehleingaben weiter: nur abspielen")

GRUND = {"play": ("trailer_nur_abspielen", "„Nur abspielen“", "“Play only”"),
         "off": ("trailer_aus", "Trailer sind aus", "Trailers are off")}
for m in ("play", "off"):
    if m != "play":
        modus(m)
    vorher = zaehler()
    gerufen = []
    _yv, _fp, _me = T.ytdlp_version, T.ffmpeg_pfad, T.medien
    T.ytdlp_version = lambda *a, **k: gerufen.append("yt-dlp") or _yv(*a, **k)
    T.ffmpeg_pfad = lambda: gerufen.append("ffmpeg") or _fp()
    T.medien = lambda: gerufen.append("medien") or _me()
    st = ca.get("/admin/trailer").json()
    ca.get("/admin/trailer/hinweis")
    ca.get("/auth/me")
    T.ytdlp_version, T.ffmpeg_pfad, T.medien = _yv, _fp, _me
    pruefe(st["modus"] == m, f"{m}: Status meldet den Modus")
    pruefe(st["werkzeuge"] is None and st["zaehlung"] is None and "yt-dlp" not in gerufen and "ffmpeg" not in gerufen,
           f"{m}: Status ruft weder yt-dlp noch ffmpeg auf ({gerufen})")
    pruefe((st["medien"] is None and "medien" not in gerufen) if m == "off" else bool(st["medien"]),
           f"{m}: Medienordner {'nicht angesehen' if m == 'off' else 'im Status'}")
    pruefe(ca.post("/admin/trailer/ytdlp/zurueck").status_code == 409, f"{m}: Zurueck abgelehnt")
    pruefe(ca.get("/admin/trailer/hinweis").json() == {"hinweis": None}, f"{m}: kein Hinweis")
    r = T.job()
    pruefe(r.get("skipped_key") == GRUND[m][0], f"{m}: Job uebersprungen ({r})")
    pruefe(GRUND[m][1] in cron._summarise(r, "de") and GRUND[m][2] in cron._summarise(r, "en"),
           f"{m}: Grund in beiden Sprachen")
    r = ca.post("/admin/trailer/ytdlp")
    pruefe(r.status_code == 409 and "Abspielen und anlegen" in r.json().get("detail", ""),
           f"{m}: yt-dlp installieren abgelehnt ({r.status_code})")
    pruefe(ca.post("/admin/trailer/pruefen").status_code == 409, f"{m}: Versionsabfrage abgelehnt")
    pruefe(not T.YTDLP.exists() and not T.WERKZEUGE.exists(), f"{m}: nichts heruntergeladen oder abgelegt")
    pruefe(zaehler() == vorher and aufrufe("yt-dlp") == [], f"{m}: keine Netzabfrage, kein Download")
    TP_AUFRUFE.clear()
    r = ca.get(f"/items/{M1}/trailer")
    if m == "play":
        pruefe(r.status_code == 200 and r.content == ENDPUNKT_CLIP.read_bytes() and TP_AUFRUFE == [M1],
               f"play: vorhandener Clip wird abgespielt ({r.status_code})")
        pruefe(ca.get("/auth/me").json().get("trailer") is True, "play: /auth/me trailer=true")
    else:
        pruefe(r.status_code == 404 and TP_AUFRUFE == [], f"off: Trailer 404 ohne Pfad-Suche ({r.status_code})")
        pruefe(cb.get(f"/items/{M1}/trailer").status_code == 404, "off: auch fuer andere Konten")
        pruefe(ca.get("/auth/me").json().get("trailer") is False and cb.get("/auth/me").json().get("trailer") is False,
               "off: /auth/me trailer=false")

modus("create")
pruefe(ca.get("/auth/me").json().get("trailer") is True, "create: /auth/me trailer=true")
pruefe(ca.get("/admin/trailer/hinweis").json()["hinweis"] == {"art": "fehlt"}, "create ohne yt-dlp: Hinweis 'fehlt'")
pruefe(T.job().get("skipped_key") == "trailer_kein_ytdlp", "create ohne yt-dlp: Job uebersprungen")
st = ca.get("/admin/trailer").json()
pruefe(st["modus"] == "create" and st["werkzeuge"]["ytdlp"]["version"] is None and st["medien"]["schreibbar"],
       "Status: create, kein yt-dlp, Medien beschreibbar")

# ------------------------------------------------------------------ 3) yt-dlp installieren / aktualisieren / zurueck

print("yt-dlp")
GH["summe"] = "f" * 64
r = ca.post("/admin/trailer/ytdlp")
pruefe(r.status_code == 502 and "Prüfsumme" in r.json().get("detail", ""), f"falsche Pruefsumme abgelehnt ({r.status_code})")
pruefe(not T.YTDLP.exists() and not (T.WERKZEUGE / "yt-dlp.neu").exists(), "falsche Pruefsumme: nichts abgelegt")
GH["summe"] = None
r = ca.post("/admin/trailer/ytdlp")
pruefe(r.status_code == 200 and r.json()["version"] == "2026.12.06" and r.json()["vorher"] is None,
       f"installiert ({r.status_code} {r.text[:120]})")
pruefe(ca.get("/admin/trailer/hinweis").json()["hinweis"] is None, "aktuell: kein Hinweis")
GH["tag"], GH["datei"] = "2027.01.15", ytdlp_datei("2027.01.15")
st = ca.post("/admin/trailer/pruefen").json()
pruefe(st["werkzeuge"]["ytdlp"]["update"] and st["werkzeuge"]["ytdlp"]["neueste"] == "2027.01.15", "neue Fassung erkannt")
h = ca.get("/admin/trailer/hinweis").json()["hinweis"]
pruefe(h == {"art": "update", "version": "2026.12.06", "neueste": "2027.01.15"}, f"Hinweis 'update' ({h})")
gh_vorher = NETZ["github"]
T.neueste_version()
pruefe(NETZ["github"] == gh_vorher, "GitHub hoechstens alle 12 Stunden gefragt")
r = ca.post("/admin/trailer/ytdlp").json()
pruefe(r["version"] == "2027.01.15" and r["vorher"] == "2026.12.06", "aktualisiert, vorige bleibt")
pruefe(ca.get("/admin/trailer/hinweis").json()["hinweis"] is None, "nach Update: kein Hinweis")
r = ca.post("/admin/trailer/ytdlp/zurueck").json()
pruefe(r["version"] == "2026.12.06" and r["vorher"] == "2027.01.15", "zurueck getauscht")
r = ca.post("/admin/trailer/ytdlp/zurueck").json()
pruefe(r["version"] == "2027.01.15", "und wieder vor")
GH["erreichbar"] = False
st = ca.post("/admin/trailer/pruefen").json()
pruefe(st["werkzeuge"]["ytdlp"]["pruef_fehler"] and st["werkzeuge"]["ytdlp"]["neueste"] == "2027.01.15",
       "GitHub weg: Fehler gemerkt, letzte bekannte Version bleibt")
GH["erreichbar"] = True
T.neueste_version(erzwingen=True)

# ------------------------------------------------------------------ 4) Stand des frueheren Skripts

D = Path(os.environ["CINEMATEKAI_DATA"])
jetzt_iso = datetime.utcnow().isoformat()
(D / "theme_quellen.json").write_text(json.dumps({
    ID["C"]: {"name": "Film C", "key": "jfC00000001", "kanal": "Movieclips Trailers", "offiziell": None,
              "qualitaet": "sammelkanal", "start": 5, "geladen": None, "geprueft": "2026-01-01T00:00:00"},
    ID["G"]: {"name": "Film G", "key": "studioG0001", "kanal": "A24", "offiziell": True,
              "qualitaet": "offiziell", "start": 15.0, "geladen": jetzt_iso, "geprueft": jetzt_iso},
    "99" * 16: {"name": "Weg", "key": "abcdefghijk", "qualitaet": "offiziell"},
}))
(D / "theme_skiplist.json").write_text(json.dumps({
    ID["E"]: {"name": "Film E", "ts": jetzt_iso, "reason": "no_trailer"},
    ID["F"]: {"name": "Film F", "ts": jetzt_iso, "reason": "download_fail: x", "v": 2},
}))
(D / "trailer_alt.log").write_text(
    "[2026-08-01T11:00:00] Filme: 3 items\n"
    "  -> Film B: https://www.youtube.com/watch?v=altB0000001\n"
    "  -> Film B: https://www.youtube.com/watch?v=studioB0001 [offiziell; Paramount: Pictures]\n", encoding="utf-8")
with get_session() as s:
    s.add(TrailerClip(item_id="77" * 16, name="Gibt es nicht mehr", key="abcdefghijk"))
    s.commit()

# ------------------------------------------------------------------ 5) Probelauf

print("Probelauf")
r = T.job(probelauf=True)
pruefe(aufrufe("yt-dlp") == [], "Probelauf: kein Download")
pruefe(clip(ORD["C"]).startswith("ALT-C") and clip(ORD["A"]) is None, "Probelauf: keine Datei geaendert")
pruefe((D / "theme_quellen.json").exists(), "Probelauf: Uebernahme erst im echten Lauf")
pruefe(r["trailer"]["neu"] >= 3, f"Probelauf zaehlt geplante Downloads ({r['trailer']})")
p = NETZ.get("items_params", {})
pruefe(p.get("CollapseBoxSetItems") == "false" and "Path" in p.get("Fields", "") and "RemoteTrailers" in p.get("Fields", ""),
       "Jellyfin-Abfrage: Einzelfilme, Pfad, Trailer-Links")

# ------------------------------------------------------------------ 6) echter Lauf

print("Lauf")
r = T.job()
tr = r["trailer"]
pruefe(not r["gesperrt"], f"keine Sperre ({tr})")
pruefe((clip(ORD["A"]) or "").startswith("CLIP:VIDEO:studioA0001"), f"A: Studio-Trailer statt KinoCheck ({clip(ORD['A'])})")
pruefe("|ss=15.0|" in (clip(ORD["A"]) or ""), "A: Clip beginnt nach dem Vorspann (15 s bei 150 s)")
pruefe(clip(ORD["B"]).startswith("ALT-B"), "B: offizieller Clip laut altem Log bleibt")
pruefe((clip(ORD["C"]) or "").startswith("CLIP:VIDEO:studioC0001"), "C: Sammelkanal-Clip ersetzt")
pruefe(clip(ORD["D"]) is None, "D: kein Trailer (geloeschtes Video fliegt raus)")
pruefe((clip(ORD["E"]) or "").startswith("CLIP:VIDEO:studioE0001"), "E: alte Skiplist neu versucht, Originalsprache")
pruefe(clip(ORD["F"]) is None, "F: frischer Fehlschlag wartet")
pruefe(clip(ORD["G"]).startswith("ALT-G"), "G: offiziell laut Uebernahme -> unangetastet")
pruefe(clip(ORD["H"]).startswith("ALT-H"), "H: nur inoffiziell -> alter Clip bleibt")
pruefe((clip(ORD["I"]) or "").startswith("CLIP:VIDEO:studioI0001") and tr["gemeinsamer_ordner"] == 1,
       "I/J im selben Ordner: nur ein Clip, J ausgelassen")
pruefe((clip(SERIE) or "").startswith("CLIP:VIDEO:studioS0001"), "Serie: Clip im Serienordner")
pruefe(tr["kein_pfad"] == 1, "Pfad ausserhalb der Medienwurzel: ausgelassen")
pruefe(not (ORD["B"] / "backdrops" / "trailer.mp4.tmp.mp4").exists(), "Rest des frueheren Skripts entfernt")
pruefe(not list(MEDIEN.rglob(".trailer.mp4.neu")), "keine Zwischendateien uebrig")
yt = aufrufe("yt-dlp")
pruefe(len(yt) == 5, f"genau 5 Downloads (A, C, E, I, S): {[a[-1][-11:] for a in yt]}")
pruefe(all(a[:5] == ["--ignore-config", "--no-playlist", "--quiet", "--no-warnings", "--no-progress"] for a in yt),
       "yt-dlp ohne fremde Konfiguration")
pruefe(all(a[a.index("--js-runtimes") + 1] == "quickjs:/usr/bin/qjs" and a.index("--no-js-runtimes") < a.index("--js-runtimes")
           for a in yt), "yt-dlp mit QuickJS als JS-Laufzeit")
pruefe(all(a[-2] == "--" and a[a.index("-f") + 1].startswith("bv*[height<=1080]") for a in yt),
       "nur Bild bis 1080p, URL hinter --")
ff = aufrufe("ffmpeg")
pruefe(all("-an" in a and "yuv420p" in a and a[a.index("-threads") + 1] == "2" for a in ff), "ffmpeg: stumm, yuv420p, 2 Threads")

with get_session() as s:
    zeilen = {z.item_id: z for z in s.exec(select(TrailerClip)).all()}
pruefe(zeilen[ID["A"]].qualitaet == "offiziell" and zeilen[ID["A"]].key == "studioA0001" and zeilen[ID["A"]].start == 15.0,
       "Zeile A: offiziell, Quelle, Start")
pruefe(zeilen[ID["B"]].qualitaet == "offiziell" and zeilen[ID["B"]].geladen_am is None, "Zeile B: offiziell ohne Download")
pruefe(zeilen[ID["C"]].key == "studioC0001" and zeilen[ID["C"]].geladen_am, "Zeile C: ersetzt")
pruefe(zeilen[ID["D"]].fehlschlag == "kein_trailer", "Zeile D: kein Trailer")
pruefe(zeilen[ID["F"]].fehlschlag == "download", "Zeile F: Fehlschlag aus der Uebernahme")
pruefe(zeilen[ID["H"]].qualitaet == "unbekannt" and zeilen[ID["H"]].geprueft_am, "Zeile H: geprueft, Quelle unbekannt")
pruefe("77" * 16 not in zeilen and "99" * 16 not in zeilen, "Zeilen verschwundener Titel aufgeraeumt")
pruefe(not (D / "theme_quellen.json").exists() and list(D.glob("theme_quellen.json.uebernommen-*"))
       and list(D.glob("trailer_alt.log.uebernommen-*")), "Dateien des frueheren Skripts uebernommen und umbenannt")
pruefe(NETZ["refresh"] == 1, "Jellyfin-Scan einmal (neue Clips)")
st = ca.get("/admin/trailer").json()
z = st["zaehlung"]
pruefe(z == {"titel": 10, "mit_clip": 8, "offiziell": 7, "ohne_trailer": 1, "fehlgeschlagen": 1, "fremd": 0},
       f"Zaehlung: F wartet noch ({z})")
pruefe(st["letzter_lauf"]["neu"] == 4 and st["letzter_lauf"]["ersetzt"] == 1, f"letzter Lauf ({st['letzter_lauf']})")
pruefe(st["medien"]["zuordnung"]["jellyfin"] == "/media", "Zuordnung im Status")
text = cron._summarise(r, "de")
pruefe(text.startswith("+4 neu, 1 ersetzt, 0 gescheitert – 8 von 10 mit Clip"), f"Zusammenfassung de ({text})")
pruefe(cron._summarise(r, "en").startswith("+4 new, 1 replaced"), "Zusammenfassung en")

# Wiedergabe findet denselben Clip ueber die Zuordnung
pruefe(jellyfin.trailer_pfad(ID["A"], str(MEDIEN)) == os.path.realpath(ORD["A"] / "backdrops" / "trailer.mp4"),
       "Wiedergabe: Clip ueber Jellyfins Pfad gefunden")
pruefe(jellyfin.trailer_pfad(ID["S"], str(MEDIEN)) == os.path.realpath(SERIE / "backdrops" / "trailer.mp4"),
       "Wiedergabe: Serien-Clip im Serienordner")

# ------------------------------------------------------------------ 7) zweiter Lauf

print("zweiter Lauf")
n_yt, oembed_vorher = len(aufrufe("yt-dlp")), NETZ["oembed"]
r = T.job()
pruefe(len(aufrufe("yt-dlp")) == n_yt and NETZ["refresh"] == 1, "2. Lauf: kein Download, kein Scan")
pruefe(r["trailer"]["geprueft"] == 0 and NETZ["oembed"] - oembed_vorher <= 2, "2. Lauf: nichts erneut geprueft")

# ------------------------------------------------------------------ 7b) fremde Clips

print("fremde Clips")
ID["K"], ID["L"] = "4b" * 16, "4c" * 16
ORD["K"] = film_ordner("Film K")
(ORD["K"] / "backdrops").mkdir()
(ORD["K"] / "backdrops" / "trailer.mp4").write_bytes(b"FREMD" + b"0" * 300_000)
ORD["L"] = film_ordner("Film L", "ALT-L")
ITEMS += [item(ID["K"], "Film K", "13"), item(ID["L"], "Film L", "14")]
for tid, key, kanal in (("13", "studioK0001", "Warner Bros. Pictures"), ("14", "studioL0001", "Universal Pictures")):
    TMDB[("movie", tid)] = {"original_language": "en", "videos": {"results": [
        {"key": key, "site": "YouTube", "type": "Trailer", "official": True, "iso_639_1": "en",
         "size": 1080, "name": "Official Trailer"}]}}
    OEMBED[key] = ("Official Trailer", kanal)
k_vorher = (ORD["K"] / "backdrops" / "trailer.mp4").read_bytes()
r = T.job()
pruefe((ORD["K"] / "backdrops" / "trailer.mp4").read_bytes() == k_vorher and r["trailer"]["fremd"] == 1,
       f"fremder Clip (mit Ton, 2:10) bleibt unangetastet ({r['trailer'].get('fremd')})")
pruefe((clip(ORD["L"]) or "").startswith("CLIP:VIDEO:studioL0001"),
       "stummer 25-s-Clip ohne bekannte Quelle (wie vom frueheren Skript) wird durch den offiziellen ersetzt")
with get_session() as s:
    pruefe(s.get(TrailerClip, ID["K"]).qualitaet == "fremd", "Zeile K: fremd")
r = T.job(nur=ID["K"], alle_erneut=True)
pruefe((ORD["K"] / "backdrops" / "trailer.mp4").read_bytes() == k_vorher, "fremder Clip auch bei 'alle erneut' unangetastet")
pruefe(ca.get("/admin/trailer").json()["zaehlung"]["fremd"] == 1, "Zaehlung nennt fremde Clips")

# ------------------------------------------------------------------ 8) YouTube sperrt

print("Sperre")
shutil.rmtree(ORD["A"] / "backdrops")
os.environ["FAKE_SPERRE"] = "studioA0001,kinoA000001"
T.MAX_SPERREN = 2
r = T.job(nur=ID["A"])
pruefe(r["gesperrt"], "Sperre erkannt")
with get_session() as s:
    za = s.get(TrailerClip, ID["A"])
pruefe(za.fehlschlag == "", "Sperre: kein Fehlschlag am Titel")
h = ca.get("/admin/trailer/hinweis").json()["hinweis"]
pruefe(h and h["art"] == "gesperrt" and h["seit"], f"Hinweis 'gesperrt' ({h})")
pruefe("YouTube sperrt" in cron._summarise(r, "de"), "Zusammenfassung nennt die Sperre")
os.environ["FAKE_SPERRE"] = ""
os.environ["FAKE_FEHLT"] = "studioA0001"
r = T.job(nur=ID["A"])
pruefe((clip(ORD["A"]) or "").startswith("CLIP:VIDEO:kinoA000001"), "Video weg: naechster Kandidat als Notloesung")
pruefe(not r["gesperrt"] and ca.get("/admin/trailer/hinweis").json()["hinweis"] is None,
       "nach erfolgreichem Download: Sperre vergessen")
with get_session() as s:
    pruefe(s.get(TrailerClip, ID["A"]).qualitaet == "sammelkanal", "Zeile A: jetzt Sammelkanal")
os.environ["FAKE_FEHLT"] = ""

# ------------------------------------------------------------------ 9) Grenzen, TMDB 401, Hindernisse

print("Grenzen")
shutil.rmtree(ORD["A"] / "backdrops")
n_yt = len(aufrufe("yt-dlp"))
r = T.job(limit=0, nur=ID["A"])
pruefe(len(aufrufe("yt-dlp")) == n_yt and r["trailer"]["aufgeschoben"] == 1, "limit 0: aufgeschoben")
NETZ["tmdb_token"] = "anderer"
tmdb_vorher = NETZ["tmdb"]
with get_session() as s:
    for z in s.exec(select(TrailerClip)).all():
        z.fehlschlag_am = datetime.utcnow() - timedelta(days=40)
        s.add(z)
    s.commit()
r = T.job()
pruefe(NETZ["tmdb"] - tmdb_vorher == 1, f"TMDB 401: nur einmal gefragt ({NETZ['tmdb'] - tmdb_vorher})")
pruefe((clip(ORD["A"]) or "").startswith("CLIP:VIDEO:kinoA000001"), "ohne TMDB: Jellyfin-Link genommen")
NETZ["tmdb_token"] = "tmdbtest"
medienpfad.wurzel = lambda: str(ordner / "gibt-es-nicht")
pruefe(T.job().get("skipped_key") == "trailer_keine_medien", "ohne Medienordner: uebersprungen")
medienpfad.wurzel = lambda: str(MEDIEN)
alt_medien = T.medien
T.medien = lambda: dict(alt_medien(), schreibbar=False)
pruefe(T.job().get("skipped_key") == "trailer_nur_lesend", "nur lesend: uebersprungen")
T.medien = alt_medien

# ------------------------------------------------------------------ 10) cron, Texte, Image

print("zurueck auf nur abspielen / keine Trailer")


def bestand():
    return {str(p): (p.stat().st_size, p.stat().st_mtime_ns) for p in MEDIEN.rglob("*") if p.is_file()}


GH["tag"], GH["datei"] = "2027.02.01", ytdlp_datei("2027.02.01")
T.neueste_version(erzwingen=True)
pruefe(ca.get("/admin/trailer/hinweis").json()["hinweis"]["art"] == "update", "create: Update-Hinweis da")
with get_session() as s:
    for z in s.exec(select(TrailerClip)).all():
        z.fehlschlag_am = datetime.utcnow() - timedelta(days=400)
        z.geprueft_am = datetime.utcnow() - timedelta(days=400)
        s.add(z)
    s.commit()
shutil.rmtree(ORD["A"] / "backdrops")
shutil.rmtree(ORD["E"] / "backdrops")

# Waehrend eines laufenden Anlege-Laufs auf "Nur abspielen" gestellt: der erste
# Download war schon unterwegs, sein Clip wird aber nicht mehr eingesetzt, und
# danach kommt nichts mehr.
_ausfuehren_echt = T._ausfuehren


def umstellen_nach_download(args, timeout):
    r = _ausfuehren_echt(args, timeout)
    if "--ignore-config" in args:
        settings.speichern("trailer", {"modus": "play"})
    return r


T._ausfuehren = umstellen_nach_download
stand_vorher = json.loads(T.STAND.read_text(encoding="utf-8"))
vorher_dateien, vorher_netz, vorher_yt = bestand(), zaehler(), len(aufrufe("yt-dlp"))
with get_session() as s:
    zeilen_vorher = {z.item_id: (z.fehlschlag, z.key, z.geladen_am) for z in s.exec(select(TrailerClip)).all()}
r = T.job()
T._ausfuehren = _ausfuehren_echt
pruefe(r.get("umgestellt") is True and not r.get("gesperrt"), f"Umstellen im Lauf erkannt, keine Sperre ({r.get('umgestellt')}, {r.get('gesperrt')})")
pruefe(len(aufrufe("yt-dlp")) == vorher_yt + 1, f"nach dem Umstellen kein weiterer Download ({len(aufrufe('yt-dlp')) - vorher_yt})")
pruefe(bestand() == vorher_dateien and not (ORD["A"] / "backdrops").exists() and not (ORD["E"] / "backdrops").exists(),
       "Umstellen im Lauf: kein Clip eingesetzt, kein Ordner angelegt")
with get_session() as s:
    zeilen_nachher = {z.item_id: (z.fehlschlag, z.key, z.geladen_am) for z in s.exec(select(TrailerClip)).all()}
pruefe(zeilen_nachher == zeilen_vorher, "Umstellen im Lauf: kein Titel als gescheitert oder geladen vermerkt")
stand = json.loads(T.STAND.read_text(encoding="utf-8"))
pruefe(stand.get("zaehlung") == stand_vorher.get("zaehlung") and stand["letzter_lauf"].get("umgestellt") is True
       and not stand.get("gesperrt"), "Umstellen im Lauf: alte Zaehlung bleibt, letzter Lauf vermerkt es")
pruefe(NETZ["refresh"] == vorher_netz[3], "Umstellen im Lauf: kein Jellyfin-Scan")
pruefe("Trailer-Modus umgestellt" in cron._summarise(r, "de") and "trailer mode was changed" in cron._summarise(r, "en"),
       "Umstellen im Lauf: Zusammenfassung de/en")
modus("create")

for m in ("play", "off"):
    modus(m)
    vorher_dateien, vorher_netz, vorher_yt = bestand(), zaehler(), len(aufrufe("yt-dlp"))
    r1, r2 = T.job(), cron.job_trailer_clips()
    pruefe(r1.get("skipped_key") == GRUND[m][0] and r2.get("skipped_key") == GRUND[m][0], f"{m}: Lauf und Job ruhen")
    pruefe(bestand() == vorher_dateien, f"{m}: keine Datei im Medienordner geaendert oder angelegt")
    pruefe(zaehler() == vorher_netz and len(aufrufe("yt-dlp")) == vorher_yt, f"{m}: kein Netz, kein Download")
    pruefe(ca.get("/admin/trailer/hinweis").json()["hinweis"] is None, f"{m}: Update-Hinweis weg")
    vorher_version, vorher_vorige = T.ytdlp_version(), T.ytdlp_version(T.YTDLP_VORHER)
    pruefe(ca.post("/admin/trailer/ytdlp").status_code == 409 and ca.post("/admin/trailer/ytdlp/zurueck").status_code == 409
           and (T.ytdlp_version(), T.ytdlp_version(T.YTDLP_VORHER)) == (vorher_version, vorher_vorige) and vorher_vorige,
           f"{m}: yt-dlp und vorige Fassung bleiben, wie sie sind")
modus("play")
main.trailer_pfad = _trailer_pfad_echt

print("cron, Texte, Image")
import inspect  # noqa: E402
pruefe(cron.JOBS.get("trailer_clips") is cron.job_trailer_clips, "Job trailer_clips registriert")
quelle = inspect.getsource(cron.run_nightly)
pruefe(quelle.index('"trailer_clips"') > quelle.index('"warm_similarities"'), "Trailer am Ende der Kette")
fehlend = [k for k in cron._T["de"] if (k.startswith("grund_trailer") or k.startswith("trailer_") or k == "job_trailer_clips")
           and k not in cron._T["en"]]
pruefe(not fehlend, f"cron-Texte de/en vollstaendig {fehlend}")
info = {j["name"]: j for j in cron.job_info()}
pruefe(info["trailer_clips"]["description"].startswith("Trailer-Clips"), "Job-Beschreibung")
i18n = (REPO / "frontend" / "src" / "lib" / "i18n" / "einstellungen.js").read_text(encoding="utf-8")
de_teil, en_teil = i18n.split("\n  en: {", 1)
import re  # noqa: E402
de_keys = set(re.findall(r"^\s+(tr\w+|kTrailer):", de_teil, re.M))
en_keys = set(re.findall(r"^\s+(tr\w+|kTrailer):", en_teil, re.M))
pruefe(de_keys == en_keys and len(de_keys) > 40, f"Oberflaechen-Texte de/en gleich ({len(de_keys)}; {de_keys ^ en_keys})")
seite = (REPO / "frontend" / "src" / "routes" / "admin" / "einstellungen" / "+page.svelte").read_text(encoding="utf-8")
benutzt = set(re.findall(r"einstellungen\.(tr\w+|kTrailer)", seite))
benutzt |= set(re.findall(r"einstellungen\.(tr\w+)", (REPO / "frontend" / "src" / "lib" / "components" / "TrailerHinweis.svelte").read_text(encoding="utf-8")))
zusammengesetzt = {k for k in benutzt if k.endswith("_")}
benutzt -= zusammengesetzt
pruefe(benutzt <= de_keys, f"alle benutzten Texte vorhanden {benutzt - de_keys}")
pruefe(zusammengesetzt == {"trHinweisKopf_", "trModus_", "trModusText_", "trGespeichert_"},
       f"zusammengesetzte Schluessel bekannt ({zusammengesetzt})")
pruefe({"trHinweisKopf_update", "trHinweisKopf_gesperrt", "trHinweisKopf_fehlt"} <= de_keys, "Hinweis-Ueberschriften je Art")
pruefe({f"{k}{m}" for k in ("trModus_", "trModusText_", "trGespeichert_") for m in ("off", "play", "create")} <= de_keys
       and {"trStand_off", "trStand_play"} <= de_keys, "Texte fuer jeden Modus")
pruefe(not {"trSchalter", "trAn", "trAus", "trEingeschaltet"} & (de_keys | en_keys), "alte Schalter-Texte entfernt")
docker = (REPO / "Dockerfile").read_text(encoding="utf-8")
pruefe("FROM python:3.12-slim-trixie" in docker and " quickjs " in docker.replace("\\", " "), "Image: trixie + QuickJS")
req = (REPO / "backend" / "requirements.txt").read_text(encoding="utf-8")
pruefe("imageio-ffmpeg==0.8.2" in req and req.isascii(), "requirements: imageio-ffmpeg fest, nur ASCII")
compose = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
pruefe("- /path/to/media:/media:ro" in compose and 'drop ":ro"' in compose, "oeffentliche Compose: lesend, Hinweis zum Schreiben")

ende()
