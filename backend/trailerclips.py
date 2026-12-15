"""Trailer-Clips fuer Jellyfin (Admin -> Einstellungen -> Trailer).

Drei Modi (Einstellung ``trailer.modus``):
  * ``off``    - gar keine Trailer: CinematekAI spielt keine ab (main.get_trailer
                 antwortet sofort 404) und legt keine an; der Medienordner wird
                 weder gelesen noch beschrieben.
  * ``play``   - Vorgabe: vorhandene Clips abspielen, nichts herunterladen und
                 nichts schreiben. Lesend eingebunden (":ro") reicht.
  * ``create`` - zusaetzlich Clips anlegen (dieses Modul). Nur hier laedt die
                 App etwas aus dem Netz (yt-dlp, Videos, Versionsabfrage).

Legt je Film und Serie einen stummen 25-Sekunden-Clip als
``<Ordner>/backdrops/trailer.mp4`` an - genau dort, wo Jellyfin Theme-Videos
sucht (im Hintergrund der Detailseite, wenn in der Jellyfin-App eingeschaltet)
und wo CinematekAI den Trailer beim Film des Tages abspielt. Der Ordner ergibt
sich aus dem Dateipfad, den Jellyfin liefert (medienpfad.py); dafuer muss der
Medienordner schreibend in den Container eingebunden sein.

Auswahl des Trailers:
  1. Kandidaten aus TMDB (Trailer und Teaser mit Flag „official“, Sprache,
     Aufloesung) plus die Trailer-Links, die Jellyfin kennt (RemoteTrailers).
  2. Kanal und Titel je Video ueber YouTube-oEmbed (ohne Schluessel).
  3. Reihenfolge: nicht von Sammelkanaelen mit Logo/Wasserzeichen (KinoCheck
     & Co.) > laut TMDB offiziell > „Official Trailer“ > Trailer > Teaser >
     Deutsch > Englisch > hoehere Aufloesung. Rueckblicke, Featurettes,
     Interviews usw. fliegen raus.
  4. Der Clip beginnt nach dem Vorspann (10 % der Laenge, 8-20 s) und endet vor
     dem Abspann - ohne Studio-Logos, Freigabe-Tafeln und Kinostart-Tafeln.

Vorhandene Clips werden nach und nach geprueft: Gibt es einen offiziellen
Trailer eines Studio-Kanals und stammt der vorhandene Clip nicht nachweislich
daher, wird er ersetzt (atomar: der alte bleibt, bis der neue fertig ist).
Je Lauf nur begrenzt viele Pruefungen und Downloads, mit Pausen; sperrt
YouTube dreimal in Folge (403, Bot-Pruefung), endet der Lauf, ohne Titel als
gescheitert zu markieren, und der Admin-Bereich zeigt einen Hinweis.

Werkzeuge:
  * yt-dlp liegt NICHT im Image, sondern in ``data/werkzeuge/yt-dlp`` (die
    plattformunabhaengige Fassung von GitHub, laeuft mit dem Python des
    Containers). YouTube aendert sich oft, und eine veraltete Fassung wird
    abgewiesen - deshalb installiert und aktualisiert der Admin sie mit einem
    Klick, ohne neues Image. Geladen wird nur von den offiziellen Releases,
    geprueft gegen deren SHA-256-Summen; die vorige Fassung bleibt fuer
    „Zurueck“ liegen. Ob es eine neue gibt, wird hoechstens alle 12 Stunden
    bei GitHub nachgesehen, und nur im Modus ``create``.
  * JavaScript fuer YouTube: QuickJS aus Debian (``qjs``, im Image).
  * ffmpeg: aus dem Paket imageio-ffmpeg (im Image).

Geschrieben wird nur ``backdrops/trailer.mp4`` und kurzzeitig
``backdrops/.trailer.mp4.neu`` - nie etwas anderes, nie wird etwas geloescht
ausser diesen eigenen Zwischendateien.
"""
from __future__ import annotations

import glob
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import httpx
from sqlmodel import select

import medienpfad
import settings
import texte
from config import DATA_DIR
from database import TrailerClip, get_session

log = logging.getLogger("cinematekai.trailer")

# ---------------------------------------------------------------- Einstellungen

CLIP_DAUER = 25
CLIP_START_MIN = 8            # Sekunden: Studio-Logos/Freigabe-Tafel ueberspringen
CLIP_START_MAX = 20
CLIP_START_ANTEIL = 0.10
CLIP_ENDE_PUFFER = 8          # Sekunden vor Schluss (Titel-/Kinostart-Tafel)
CLIP_START_RUECKFALL = 8

MAX_NEU = 40                  # Downloads je Lauf fuer Titel ohne Clip
MAX_ERSATZ = 15               # Downloads je Lauf, die einen vorhandenen Clip ersetzen
MAX_PRUEFUNGEN = 60           # vorhandene Clips, deren Quelle je Lauf geprueft wird
PAUSE = 6                     # Sekunden nach jedem Download
MAX_SPERREN = 3               # so viele YouTube-Sperren in Folge -> Lauf beenden
MAX_OEMBED = 6                # oEmbed-Abfragen je Titel
WIEDER_NACH = timedelta(days=30)    # kein Trailer / Download gescheitert: so lange warten
PRUEFEN_NACH = timedelta(days=60)   # vorhandener, nicht offizieller Clip: so oft neu pruefen
MIN_GROESSE = 100_000

UNTERORDNER = "backdrops"
DATEI = "trailer.mp4"
ZWISCHEN = ".trailer.mp4.neu"
_ALTE_ZWISCHEN = ("trailer.mp4.tmp.mp4",)   # Reste des frueheren NAS-Skripts

FORMAT = "bv*[height<=1080][ext=mp4]/bv*[height<=1080]/b[height<=1080]/b"
OEMBED_URL = "https://www.youtube.com/oembed"

WERKZEUGE = DATA_DIR / "werkzeuge"
YTDLP = WERKZEUGE / "yt-dlp"
YTDLP_VORHER = WERKZEUGE / "yt-dlp.vorher"
STAND = WERKZEUGE / "stand.json"
RELEASE_API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
DOWNLOAD_URL = "https://github.com/yt-dlp/yt-dlp/releases/download/{tag}/{datei}"
PRUEFEN_ALLE = timedelta(hours=12)
_MAX_YTDLP = 60 * 1024 * 1024
_TAG = re.compile(r"^\d{4}\.\d{1,2}\.\d{1,2}(?:\.\d+)?$")
_KEY = re.compile(r"^[\w-]{11}$")

GUT, MITTEL, SCHWACH, UNBEKANNT = "offiziell", "ohne_logo", "sammelkanal", "unbekannt"
# Ein Clip, der nicht von CinematekAI (oder dem frueheren Skript) stammt: mit
# Ton oder laenger als FREMD_AB Sekunden - etwa ein ganzer Trailer aus einem
# anderen Werkzeug. Den ersetzt CinematekAI nie.
FREMD = "fremd"
FREMD_AB = 35

# Kanaele, die fremde Trailer mit eigenem Logo, Wasserzeichen oder Intro hochladen.
AGGREGATOREN = [re.compile(p, re.I) for p in (
    r"\bkino\s*check\b", r"\bmovieclips\b", r"\brotten tomatoes\b", r"\bjoblo\b",
    r"\bfilm\s*select\b", r"\brapid trailer\b", r"\bmoviepilot\b", r"\bfilmstarts\b",
    r"^ign$", r"\bign movie trailers\b", r"\bfilmisnow\b", r"\bmovie trailers source\b",
    r"\btrailer city\b", r"\bscreen rant\b", r"\bfandango\b", r"\bcoming soon\b",
    r"\bkinomania\b", r"\bnetzkino\b", r"\bfilmtrailer\b", r"\btrailer zone\b",
    r"\bfilmrise\b", r"\bmoviemaniacsde\b", r"\bmovie\s*maniacs\b", r"\bkino\.de\b",
    r"\bcinema\s*strikes\s*back\b", r"\bfresh movie trailers\b", r"\bzero media\b",
    r"\bmovieweb\b", r"\bhollywood trailers\b", r"\bkinotrailer\b", r"\bfilmtoast\b",
    r"\bbloody disgusting\b",
)]

# Ganze Woerter, damit „Eclipse“ nicht an „clip“ und „Preview“ nicht an „review“
# scheitert; Woerter aus dem eigenen Titel zaehlen nicht („Journey 2“).
TITEL_RAUS = ("journey", "recap", "rückblick", "rueckblick", "featurette",
              "behind the scenes", "making of", "interview", "reaction",
              "review", "breakdown", "vfx", "bloopers", "clip", "clips",
              "fan made", "fanmade", "fan trailer", "concept trailer", "parody",
              "parodie", "explained", "ending explained", "soundtrack", "theme song")

_SPERRE = re.compile(r"http error 403|403: forbidden|not a bot|sign in to confirm|"
                     r"http error 429|too many requests|rate.?limit", re.I)

_T = {
    "de": {
        "laeuft": "Es wird gerade schon etwas installiert.",
        "github": "GitHub ist nicht erreichbar oder meldet keine gültige Version.",
        "pruefsumme": "Die Prüfsumme der heruntergeladenen Datei stimmt nicht – nichts wurde geändert.",
        "zu_gross": "Die Datei ist unerwartet groß – abgebrochen, nichts wurde geändert.",
        "startet_nicht": "Die neue Fassung startet nicht – nichts wurde geändert.",
        "keine_vorige": "Es gibt keine vorige Fassung.",
        "nur_anlegen": "Nur im Modus „Abspielen und anlegen“ – in den anderen Modi lädt CinematekAI nichts herunter.",
    },
    "en": {
        "laeuft": "Something is already being installed.",
        "github": "GitHub is not reachable or reports no valid version.",
        "pruefsumme": "The checksum of the downloaded file does not match – nothing was changed.",
        "zu_gross": "The file is unexpectedly large – aborted, nothing was changed.",
        "startet_nicht": "The new version does not start – nothing was changed.",
        "keine_vorige": "There is no previous version.",
        "nur_anlegen": "Only in the mode “Play and create” – in the other modes CinematekAI downloads nothing.",
    },
}


def _t(schluessel: str, **werte) -> str:
    return texte.waehle(_T, schluessel, **werte)


class WerkzeugFehler(RuntimeError):
    """Installieren/Aktualisieren ging nicht; der Text ist fuer die Oberflaeche."""


class FalscherModus(WerkzeugFehler):
    """Etwas, das nur im Modus "create" erlaubt ist (Download, Versionsabfrage)."""


class Gesperrt(RuntimeError):
    """YouTube verweigert den Abruf (403/Bot-Pruefung) - liegt nicht am Video."""


class Umgestellt(RuntimeError):
    """Der Modus ist waehrend des Laufs nicht mehr "create": nichts mehr schreiben."""


_werkzeug_lock = threading.Lock()
_lauf_lock = threading.Lock()
_versionen: dict[str, tuple[tuple, Optional[str]]] = {}


def _jetzt() -> datetime:
    """UTC ohne Zeitzone - so wie die uebrigen Zeitstempel der Datenbank."""
    return datetime.utcnow()


def _iso_jetzt() -> str:
    """Fuer stand.json: mit Zeitzone, damit der Browser richtig umrechnet."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _seit(iso: Optional[str]) -> Optional[timedelta]:
    try:
        d = datetime.fromisoformat(str(iso))
    except (TypeError, ValueError):
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - d


# ---------------------------------------------------------------- Stand-Datei

def _stand() -> dict:
    try:
        d = json.loads(STAND.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _stand_setzen(**werte) -> dict:
    d = _stand()
    d.update(werte)
    WERKZEUGE.mkdir(parents=True, exist_ok=True)
    tmp = STAND.with_name(STAND.name + ".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    os.replace(tmp, STAND)
    return d


# ---------------------------------------------------------------- Werkzeuge

def _version_tupel(v: Optional[str]) -> tuple:
    if not v or not _TAG.match(v):
        return ()
    return tuple(int(x) for x in v.split("."))


def ytdlp_version(pfad: Path = YTDLP) -> Optional[str]:
    """Version der yt-dlp-Datei (``yt-dlp --version``), gemerkt bis sie sich aendert."""
    try:
        st = pfad.stat()
    except OSError:
        return None
    sig = (st.st_mtime_ns, st.st_size)
    alt = _versionen.get(str(pfad))
    if alt and alt[0] == sig:
        return alt[1]
    try:
        r = subprocess.run([sys.executable, str(pfad), "--version"],
                           capture_output=True, text=True, timeout=60)
        zeilen = (r.stdout or "").strip().splitlines()
        v = zeilen[0].strip() if r.returncode == 0 and zeilen else None
    except Exception:
        v = None
    if v and not _TAG.match(v):
        v = None
    _versionen[str(pfad)] = (sig, v)
    return v


def neueste_version(erzwingen: bool = False) -> Optional[str]:
    """Neueste yt-dlp-Version laut GitHub, hoechstens alle 12 Stunden gefragt."""
    s = _stand()
    if not erzwingen and s.get("neueste"):
        alter = _seit(s.get("geprueft_am"))
        if alter is not None and alter < PRUEFEN_ALLE:
            return s["neueste"]
    try:
        with httpx.Client(timeout=20.0, follow_redirects=True,
                          headers={"Accept": "application/vnd.github+json", "User-Agent": "CinematekAI"}) as c:
            r = c.get(RELEASE_API)
        r.raise_for_status()
        tag = str(r.json().get("tag_name") or "")
        if not _TAG.match(tag):
            raise ValueError("unerwartete Version")
    except Exception as e:
        log.warning("Trailer: neueste yt-dlp-Version nicht ermittelbar: %s", type(e).__name__)
        _stand_setzen(pruef_fehler=type(e).__name__, geprueft_am=_iso_jetzt())
        return s.get("neueste")
    _stand_setzen(neueste=tag, geprueft_am=_iso_jetzt(), pruef_fehler=None)
    return tag


def _laden(url: str, grenze: int) -> bytes:
    with httpx.Client(timeout=httpx.Timeout(120.0, connect=20.0), follow_redirects=True,
                      headers={"User-Agent": "CinematekAI"}) as c:
        with c.stream("GET", url) as r:
            r.raise_for_status()
            teile, n = [], 0
            for stueck in r.iter_bytes():
                n += len(stueck)
                if n > grenze:
                    raise WerkzeugFehler(_t("zu_gross"))
                teile.append(stueck)
    return b"".join(teile)


def ytdlp_installieren() -> dict:
    """Neueste yt-dlp-Fassung von GitHub holen, pruefen und einsetzen."""
    if not anlegen():
        raise FalscherModus(_t("nur_anlegen"))
    if not _werkzeug_lock.acquire(blocking=False):
        raise WerkzeugFehler(_t("laeuft"))
    try:
        tag = neueste_version(erzwingen=True)
        if not tag or not _TAG.match(tag):
            raise WerkzeugFehler(_t("github"))
        try:
            roh = _laden(DOWNLOAD_URL.format(tag=tag, datei="yt-dlp"), _MAX_YTDLP)
            summen = _laden(DOWNLOAD_URL.format(tag=tag, datei="SHA2-256SUMS"), 1024 * 1024)
        except WerkzeugFehler:
            raise
        except Exception as e:
            log.warning("Trailer: yt-dlp %s nicht ladbar: %s", tag, type(e).__name__)
            raise WerkzeugFehler(_t("github"))
        soll = None
        for zeile in summen.decode("utf-8", "replace").splitlines():
            teile = zeile.split()
            if len(teile) == 2 and teile[1].lstrip("*") == "yt-dlp":
                soll = teile[0].lower()
        if not soll or hashlib.sha256(roh).hexdigest() != soll:
            raise WerkzeugFehler(_t("pruefsumme"))
        WERKZEUGE.mkdir(parents=True, exist_ok=True)
        neu = WERKZEUGE / "yt-dlp.neu"
        neu.write_bytes(roh)
        os.chmod(neu, 0o755)
        if not ytdlp_version(neu):
            neu.unlink(missing_ok=True)
            raise WerkzeugFehler(_t("startet_nicht"))
        if not anlegen():
            neu.unlink(missing_ok=True)
            raise FalscherModus(_t("nur_anlegen"))
        alt = ytdlp_version()
        if YTDLP.is_file():
            os.replace(YTDLP, YTDLP_VORHER)
        os.replace(neu, YTDLP)
        _stand_setzen(gesperrt=None)
        log.info("Trailer: yt-dlp %s eingesetzt (vorher %s)", tag, alt or "keins")
        return {"version": ytdlp_version(), "vorher": alt}
    finally:
        _werkzeug_lock.release()


def ytdlp_zurueck() -> dict:
    """Aktuelle und vorige Fassung tauschen. Nur im Modus "create"."""
    if not anlegen():
        raise FalscherModus(_t("nur_anlegen"))
    if not _werkzeug_lock.acquire(blocking=False):
        raise WerkzeugFehler(_t("laeuft"))
    try:
        if not YTDLP_VORHER.is_file():
            raise WerkzeugFehler(_t("keine_vorige"))
        tausch = WERKZEUGE / "yt-dlp.tausch"
        if YTDLP.is_file():
            os.replace(YTDLP, tausch)
        os.replace(YTDLP_VORHER, YTDLP)
        if tausch.is_file():
            os.replace(tausch, YTDLP_VORHER)
        return {"version": ytdlp_version(), "vorher": ytdlp_version(YTDLP_VORHER)}
    finally:
        _werkzeug_lock.release()


def js_laufzeit() -> Optional[str]:
    """QuickJS fuer yt-dlp (Debian-Paket ``quickjs``: Programm ``qjs``)."""
    for name in ("qjs", "quickjs"):
        p = shutil.which(name)
        if p:
            return p
    return None


def ffmpeg_pfad() -> Optional[str]:
    try:
        import imageio_ffmpeg
        p = imageio_ffmpeg.get_ffmpeg_exe()
        if p and os.path.isfile(p):
            return p
    except Exception:
        pass
    return shutil.which("ffmpeg")


def _ffmpeg_befehl() -> list[str]:
    p = ffmpeg_pfad()
    return [p] if p else []


def werkzeuge() -> dict:
    s = _stand()
    v = ytdlp_version()
    neueste = s.get("neueste")
    return {
        "ytdlp": {"version": v, "neueste": neueste,
                  "update": bool(v and neueste and _version_tupel(neueste) > _version_tupel(v)),
                  "vorher": ytdlp_version(YTDLP_VORHER),
                  "geprueft_am": s.get("geprueft_am"), "pruef_fehler": s.get("pruef_fehler")},
        "js": {"da": bool(js_laufzeit()), "name": "QuickJS"},
        "ffmpeg": {"da": bool(ffmpeg_pfad())},
    }


# ---------------------------------------------------------------- Medienordner

def _innen(pfad: str, wurzel: str) -> bool:
    try:
        return os.path.commonpath([wurzel, pfad]) == wurzel
    except ValueError:
        return False


def medien() -> dict:
    w = medienpfad.wurzel()
    echt = os.path.realpath(w)
    da = os.path.isdir(echt)
    return {"wurzel": w, "da": da, "schreibbar": bool(da and os.access(echt, os.W_OK)),
            "zuordnung": medienpfad.zuordnung()}


def modus() -> str:
    """``off``, ``play`` oder ``create``; Unbekanntes gilt als ``play``."""
    m = settings.get("trailer").get("modus")
    return m if m in settings.TRAILER_MODI else "play"


def abspielen() -> bool:
    """Darf CinematekAI Trailer abspielen (und dafuer den Medienordner lesen)?"""
    return modus() != "off"


def anlegen() -> bool:
    """Darf CinematekAI Clips anlegen (und dafuer etwas herunterladen)?"""
    return modus() == "create"


def pruefen() -> dict:
    """Admin-Knopf "Jetzt nach Updates sehen" - nur im Modus "create"."""
    if not anlegen():
        raise FalscherModus(_t("nur_anlegen"))
    neueste_version(erzwingen=True)
    return status()


def status() -> dict:
    """Alles fuer die Karte im Admin-Bereich. Fragt nichts im Netz ab und
    haelt sich an den Modus: bei "off" kein Blick in den Medienordner, und
    yt-dlp/ffmpeg werden nur bei "create" ueberhaupt aufgerufen."""
    m = modus()
    erg = {"modus": m, "werkzeuge": None, "medien": None, "zaehlung": None, "gesperrt": None,
           "letzter_lauf": None}
    if m != "off":
        erg["medien"] = medien()
    if m == "create":
        s = _stand()
        erg.update(werkzeuge=werkzeuge(), zaehlung=s.get("zaehlung"), gesperrt=s.get("gesperrt"),
                   letzter_lauf=s.get("letzter_lauf"))
    return erg


def hinweis() -> Optional[dict]:
    """Hinweis oben auf den Admin-Seiten, oder ``None``. Fragt GitHub nicht."""
    if not anlegen():
        return None
    w = werkzeuge()["ytdlp"]
    s = _stand()
    if not w["version"]:
        return {"art": "fehlt"}
    if s.get("gesperrt"):
        return {"art": "gesperrt", "seit": s["gesperrt"].get("seit"), "version": w["version"],
                "neueste": w["neueste"], "update": w["update"]}
    if w["update"]:
        return {"art": "update", "version": w["version"], "neueste": w["neueste"]}
    return None


# ---------------------------------------------------------------- Auswahl

def youtube_key(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    m = re.search(r"(?:v=|youtu\.be/|/embed/|/shorts/)([\w-]{11})", url)
    return m.group(1) if m else None


def ist_aggregator(kanal: Optional[str]) -> bool:
    return bool(kanal) and any(p.search(kanal.strip()) for p in AGGREGATOREN)


def _ausgeschlossen(titel: str, eigene_titel) -> bool:
    t = titel.lower()
    eigen = " ".join(x.lower() for x in eigene_titel if x)
    for wort in TITEL_RAUS:
        muster = r"(?<!\w)" + re.escape(wort) + r"(?!\w)"
        if re.search(muster, t) and not re.search(muster, eigen):
            return True
    return False


def trailer_rang(titel: Optional[str], eigene_titel=()) -> Optional[int]:
    """0 = offizieller Trailer, 1 = Trailer, 2 = Teaser, 3 = Rest, None = ausschliessen."""
    if not titel:
        return 3
    if _ausgeschlossen(titel, eigene_titel):
        return None
    t = titel.lower()
    if "trailer" in t and ("offiziell" in t or "official" in t):
        return 0
    if "trailer" in t:
        return 1
    if "teaser" in t:
        return 2
    return 3


def qualitaet(k: Optional[dict]) -> str:
    if not k:
        return UNBEKANNT
    if ist_aggregator(k.get("kanal")):
        return SCHWACH
    if k.get("offiziell") is True and k.get("kanal"):
        return GUT
    if k.get("kanal"):
        return MITTEL
    return UNBEKANNT


def bewertung(k: dict, eigene_titel=()) -> Optional[tuple]:
    """Sortierschluessel (kleiner = besser) oder None, wenn das Video nicht taugt."""
    if k.get("weg"):
        return None
    titel = k.get("titel") or k.get("name") or ""
    rang = trailer_rang(titel, eigene_titel)
    if rang is None:
        return None
    if k.get("name") and k.get("titel") and _ausgeschlossen(k["name"], eigene_titel):
        return None
    if k.get("typ") == "Teaser":
        rang = max(rang, 2)
    return (1 if ist_aggregator(k.get("kanal")) else 0,
            0 if k.get("offiziell") is True else 1,
            rang,
            {"de": 0, "en": 1}.get(k.get("sprache"), 2),
            -(k.get("groesse") or 0),
            0 if k.get("quelle") == "tmdb" else 1,
            k.get("reihenfolge", 99))


def yt_info(url: str) -> Optional[dict]:
    """Titel und Kanal ueber YouTube-oEmbed (ohne Schluessel).

    ``{"titel", "kanal"}`` | ``{"weg": True}`` bei geloeschtem/privatem Video |
    ``None`` bei Netzfehler oder verbotenem Einbetten (Download geht trotzdem)."""
    try:
        with httpx.Client(timeout=15.0) as c:
            r = c.get(OEMBED_URL, params={"format": "json", "url": url})
    except Exception:
        return None
    if r.status_code in (400, 404):
        return {"weg": True}
    if r.status_code != 200:
        return None
    try:
        d = r.json()
    except ValueError:
        return None
    return {"titel": d.get("title"), "kanal": d.get("author_name")}


def kandidaten(item: dict, tmdb: dict, info=None) -> list[dict]:
    """Alle brauchbaren Trailer eines Elements, bester zuerst.

    ``tmdb``: ``{"an": bool}`` - nach einer Abweisung (401) fuer den Rest des
    Laufs aus."""
    import tmdb_client
    info = info or yt_info
    art = "tv" if item.get("Type") == "Series" else "movie"
    tmdb_id = (item.get("ProviderIds") or {}).get("Tmdb")
    eigene = (item.get("Name"), item.get("OriginalTitle"))
    liste: list[dict] = []
    gesehen: set[str] = set()
    if tmdb.get("an") and tmdb_id and str(tmdb_id).isdigit():
        try:
            for i, v in enumerate(tmdb_client.trailer_videos(art, str(tmdb_id))):
                key = v.get("key")
                if key and _KEY.match(key) and key not in gesehen:
                    gesehen.add(key)
                    liste.append({"key": key, "url": f"https://www.youtube.com/watch?v={key}",
                                  "name": v.get("name") or "", "typ": v.get("type"),
                                  "offiziell": bool(v.get("official")), "sprache": v.get("iso_639_1"),
                                  "groesse": int(v.get("size") or 0), "quelle": "tmdb", "reihenfolge": i})
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 401:
                tmdb["an"] = False
                log.warning("Trailer: TMDB lehnt den Token ab - in diesem Lauf nur Jellyfin-Links")
            elif e.response.status_code != 404:
                log.info("Trailer: TMDB %s fuer %s", e.response.status_code, item.get("Name"))
        except Exception as e:
            log.info("Trailer: TMDB nicht erreichbar (%s)", type(e).__name__)
    for i, t in enumerate(item.get("RemoteTrailers") or []):
        url = t.get("Url") or ""
        key = youtube_key(url) if ("youtube.com" in url or "youtu.be" in url) else None
        if key and key not in gesehen:
            gesehen.add(key)
            liste.append({"key": key, "url": f"https://www.youtube.com/watch?v={key}",
                          "name": t.get("Name") or "", "typ": None, "offiziell": None,
                          "sprache": None, "groesse": 0, "quelle": "jellyfin", "reihenfolge": i})
    # Vorsortieren ohne Kanal; oEmbed nur fuer die vordersten Kandidaten
    liste = sorted((k for k in liste if bewertung(k, eigene) is not None),
                   key=lambda k: bewertung(k, eigene))
    for k in liste[:MAX_OEMBED]:
        i = info(k["url"])
        if i:
            k.update(i)
    return sorted((k for k in liste if bewertung(k, eigene) is not None),
                  key=lambda k: bewertung(k, eigene))


# ---------------------------------------------------------------- Clip

def clip_start(dauer: Optional[float]) -> float:
    """Startsekunde: nach Logos/Freigabe-Tafel, und der Clip endet vor dem Abspann."""
    if not dauer or dauer <= 0:
        return CLIP_START_RUECKFALL
    start = min(max(dauer * CLIP_START_ANTEIL, CLIP_START_MIN), CLIP_START_MAX)
    spaetestens = dauer - CLIP_ENDE_PUFFER - CLIP_DAUER
    if start > spaetestens:
        start = spaetestens if spaetestens > 0 else (dauer - CLIP_DAUER) / 2
    return round(max(0.0, start), 1)


def _ist_sperre(text: str) -> bool:
    return bool(_SPERRE.search(text or ""))


def _ausfuehren(args: list[str], timeout: int) -> subprocess.CompletedProcess:
    """Mit niedriger Prioritaet, damit die App waehrenddessen fluessig bleibt."""
    nice = shutil.which("nice") if os.name == "posix" else None
    if nice:
        args = [nice, "-n", "10", *args]
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def _fremder_clip(pfad: str) -> bool:
    """Stammt der vorhandene Clip sichtlich nicht von CinematekAI (mit Ton oder
    laenger als FREMD_AB Sekunden)? Im Zweifel ja - dann bleibt er."""
    ffmpeg = _ffmpeg_befehl()
    if not ffmpeg:
        return True
    try:
        r = subprocess.run([*ffmpeg, "-hide_banner", "-i", pfad], capture_output=True, text=True, timeout=60)
    except Exception:
        return True
    text = r.stderr or ""
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not m:
        return True
    dauer = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    return dauer > FREMD_AB or bool(re.search(r"Stream #\S+.*: Audio:", text))


def _dauer(ffmpeg: list[str], pfad: str) -> Optional[float]:
    try:
        r = subprocess.run([*ffmpeg, "-hide_banner", "-i", pfad], capture_output=True, text=True, timeout=60)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr or "")
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return None


def _reste_entfernen(ordner: str) -> None:
    for name in (ZWISCHEN, *_ALTE_ZWISCHEN):
        p = os.path.join(ordner, name)
        try:
            if os.path.isfile(p) and not os.path.islink(p):
                os.remove(p)
        except OSError:
            pass


def clip_anlegen(key: str, ziel: str) -> float:
    """Laedt den Trailer, schneidet den Clip und ersetzt ``ziel`` atomar.
    Gibt die Startsekunde zurueck."""
    if not _KEY.match(key or ""):
        raise ValueError("keine YouTube-ID")
    if not anlegen():
        raise Umgestellt()
    wurzel = os.path.realpath(medienpfad.wurzel())
    ordner = os.path.dirname(ziel)
    if not _innen(os.path.realpath(ordner), wurzel):
        raise RuntimeError("Ziel ausserhalb der Medienwurzel")
    ffmpeg = _ffmpeg_befehl()
    if not ffmpeg:
        raise RuntimeError("ffmpeg fehlt")
    with tempfile.TemporaryDirectory(prefix="trailer-") as td:
        args = [sys.executable, str(YTDLP), "--ignore-config", "--no-playlist", "--quiet",
                "--no-warnings", "--no-progress"]
        js = js_laufzeit()
        if js:
            args += ["--no-js-runtimes", "--js-runtimes", f"quickjs:{js}"]
        # Nur Bild: der Clip ist stumm, Ton muss nicht geladen werden
        args += ["-f", FORMAT, "-o", os.path.join(td, "roh.%(ext)s"), "--",
                 f"https://www.youtube.com/watch?v={key}"]
        r = _ausfuehren(args, timeout=600)
        roh = [p for p in glob.glob(os.path.join(td, "roh.*")) if not p.endswith((".part", ".ytdl"))]
        if r.returncode != 0 or not roh:
            fehler = ((r.stderr or "") + (r.stdout or "")).strip()[:300]
            if _ist_sperre(fehler):
                raise Gesperrt(fehler)
            raise RuntimeError(f"yt-dlp: {fehler[:200]}")
        start = clip_start(_dauer(ffmpeg, roh[0]))
        aus = os.path.join(td, "clip.mp4")
        r = _ausfuehren([*ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                         "-ss", str(start), "-i", roh[0], "-t", str(CLIP_DAUER), "-an",
                         "-vf", "scale=1920:-2", "-c:v", "libx264", "-crf", "26", "-preset", "fast",
                         "-pix_fmt", "yuv420p", "-threads", "2", "-movflags", "+faststart", aus],
                        timeout=600)
        if r.returncode != 0 or not os.path.isfile(aus) or os.path.getsize(aus) < MIN_GROESSE:
            raise RuntimeError(f"ffmpeg: {(r.stderr or '').strip()[-200:]}")
        # Inzwischen auf "Nur abspielen" oder "Keine Trailer" gestellt? Dann
        # bleibt der Medienordner, wie er ist (der Clip liegt nur im Temp-Ordner).
        if not anlegen():
            raise Umgestellt()
        os.makedirs(ordner, exist_ok=True)
        echt = os.path.realpath(ordner)
        if not _innen(echt, wurzel):
            raise RuntimeError("Ziel ausserhalb der Medienwurzel")
        zwischen = os.path.join(echt, ZWISCHEN)
        shutil.copyfile(aus, zwischen)
        os.replace(zwischen, os.path.join(echt, DATEI))
    return start


# ---------------------------------------------------------------- Lauf

def _hindernis() -> Optional[str]:
    m = modus()
    if m == "off":
        return "trailer_aus"
    if m != "create":
        return "trailer_nur_abspielen"
    if not ytdlp_version():
        return "trailer_kein_ytdlp"
    if not ffmpeg_pfad():
        return "trailer_kein_ffmpeg"
    m = medien()
    if not m["da"]:
        return "trailer_keine_medien"
    if not m["schreibbar"]:
        return "trailer_nur_lesend"
    return None


def job(limit: Optional[int] = None, nur: Optional[str] = None, probelauf: bool = False,
        alle_erneut: bool = False) -> dict:
    """Taeglicher Lauf (cron.job_trailer_clips). ``limit`` begrenzt die
    Downloads, ``nur`` eine Jellyfin-ID (zum Testen), ``probelauf`` laedt und
    schreibt nichts."""
    grund = _hindernis()
    if grund:
        return {"skipped": grund, "skipped_key": grund}
    if not _lauf_lock.acquire(blocking=False):
        return {"skipped": "trailer_laeuft", "skipped_key": "trailer_laeuft"}
    try:
        return _lauf(limit, nur, probelauf, alle_erneut)
    finally:
        _lauf_lock.release()


def _datum(wert) -> Optional[datetime]:
    if not wert:
        return None
    try:
        d = datetime.fromisoformat(str(wert))
        return d.replace(tzinfo=None)
    except ValueError:
        return None


def _alt_uebernehmen(items: list[dict], zeilen: dict, s) -> int:
    """Einmalig: Stand des frueheren NAS-Skripts (theme_video_downloader.py)
    uebernehmen, falls dessen Dateien in data/ liegen. Danach werden sie
    umbenannt und nie wieder gelesen."""
    quellen = DATA_DIR / "theme_quellen.json"
    skip = DATA_DIR / "theme_skiplist.json"
    altlog = DATA_DIR / "trailer_alt.log"
    if not (quellen.exists() or skip.exists() or altlog.exists()):
        return 0
    ids = {m["Id"] for m in items}
    namen: dict[str, Optional[str]] = {}
    for m in items:
        n = m.get("Name")
        namen[n] = None if n in namen else m["Id"]        # doppelte Namen: kein Hinweis
    n = 0

    def zeile(item_id: str) -> TrailerClip:
        z = zeilen.get(item_id)
        if z is None:
            z = zeilen[item_id] = TrailerClip(item_id=item_id)
        return z

    def json_laden(p: Path) -> dict:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    for item_id, v in json_laden(quellen).items():
        if item_id in ids and isinstance(v, dict) and item_id not in zeilen:
            z = zeile(item_id)
            z.name = str(v.get("name") or "")[:300]
            z.key = v.get("key") if _KEY.match(str(v.get("key") or "")) else ""
            z.kanal = str(v.get("kanal") or "")[:200]
            z.offiziell = v.get("offiziell") if isinstance(v.get("offiziell"), bool) else None
            z.qualitaet = v.get("qualitaet") if v.get("qualitaet") in (GUT, MITTEL, SCHWACH, UNBEKANNT) else ""
            z.start = v.get("start") if isinstance(v.get("start"), (int, float)) else None
            z.geladen_am = _datum(v.get("geladen"))
            z.geprueft_am = _datum(v.get("geprueft"))
            s.add(z)
            n += 1
    for item_id, v in json_laden(skip).items():
        # Nur Eintraege der zweiten Fassung (mit TMDB und neuem yt-dlp);
        # die der ersten werden ohnehin neu versucht.
        if item_id in ids and isinstance(v, dict) and v.get("v") == 2:
            z = zeile(item_id)
            if not z.fehlschlag:
                z.name = z.name or str(v.get("name") or "")[:300]
                z.fehlschlag = "kein_trailer" if v.get("reason") == "no_trailer" else "download"
                z.fehlschlag_am = _datum(v.get("ts"))
                z.fehler = str(v.get("reason") or "")[:300]
                s.add(z)
                n += 1
    try:
        hinweise: dict[str, str] = {}
        muster = re.compile(r"^  -> (.+): (https?://\S+)")
        with open(altlog, encoding="utf-8", errors="replace") as f:
            for z in f:
                treffer = muster.match(z)
                key = youtube_key(treffer.group(2)) if treffer else None
                if key:
                    hinweise[treffer.group(1)] = key
        for name, key in hinweise.items():
            item_id = namen.get(name)
            if item_id and item_id not in zeilen:
                z = zeile(item_id)
                z.name, z.key = name[:300], key
                s.add(z)
                n += 1
    except OSError:
        pass
    s.commit()
    stempel = _jetzt().strftime("%Y%m%d")
    for p in (quellen, skip, altlog):
        if p.exists():
            try:
                p.rename(p.with_name(f"{p.name}.uebernommen-{stempel}"))
            except OSError as e:
                log.warning("Trailer: %s nicht umbenannt: %s", p.name, e)
    log.info("Trailer: %d Eintraege aus dem frueheren Skript uebernommen", n)
    return n


def _lauf(limit, nur, probelauf, alle_erneut) -> dict:
    import jellyfin
    import tmdb_client

    max_neu, max_ersatz, max_pruef = MAX_NEU, MAX_ERSATZ, MAX_PRUEFUNGEN
    if limit is not None:
        max_neu = max_ersatz = max(0, int(limit))
    neueste_version()                         # Hinweis im Admin-Bereich aktuell halten
    items = jellyfin.fetch_trailer_items()
    tmdb = {"an": tmdb_client.enabled()}
    st = {"neu": 0, "ersetzt": 0, "geprueft": 0, "ohne_trailer": 0, "fehlgeschlagen": 0,
          "fehlschlag_frisch": 0, "aufgeschoben": 0, "kein_pfad": 0, "sammelkanal": 0,
          "gemeinsamer_ordner": 0, "uebernommen": 0, "fremd": 0}
    zaehlung = {"titel": 0, "mit_clip": 0, "offiziell": 0, "ohne_trailer": 0, "fehlgeschlagen": 0,
                "fremd": 0}
    # abbruch: nichts mehr laden (YouTube sperrt ODER Modus umgestellt);
    # umgestellt: der Modus ist nicht mehr "create" - dann auch nichts mehr lesen.
    lage = {"neu": 0, "ersatz": 0, "pruef": 0, "sperren": 0, "abbruch": False, "meldung": "",
            "umgestellt": False}
    jetzt = _jetzt()

    def laden(liste: list[dict], ziel: str):
        letzter = ""
        for k in liste[:3]:
            try:
                start = clip_anlegen(k["key"], ziel)
                lage["sperren"] = 0
                time.sleep(PAUSE)
                return k, start
            except Umgestellt:
                lage["abbruch"] = lage["umgestellt"] = True
                return None, ""
            except Gesperrt as e:
                lage["sperren"] += 1
                letzter = lage["meldung"] = str(e)[:200]
                log.warning("Trailer: YouTube sperrt (%d/%d)", lage["sperren"], MAX_SPERREN)
                if lage["sperren"] >= MAX_SPERREN:
                    lage["abbruch"] = True
                    return None, letzter
                time.sleep(PAUSE * 3)
            except Exception as e:
                letzter = str(e)[:200]
                log.info("Trailer: %s fuer %s gescheitert: %s", k["key"], ziel, letzter)
                time.sleep(min(PAUSE, 1))
        return None, letzter

    def merken(z: TrailerClip, name: str, k: Optional[dict], start, geladen: bool) -> None:
        z.name = name[:300]
        if k:
            z.key, z.kanal = k["key"], (k.get("kanal") or "")[:200]
            z.offiziell, z.qualitaet = k.get("offiziell"), qualitaet(k)
        else:
            z.qualitaet = z.qualitaet or UNBEKANNT
        z.geprueft_am = jetzt
        if geladen:
            z.geladen_am, z.start = _jetzt(), start
        z.fehlschlag, z.fehlschlag_am, z.fehler = "", None, ""

    with get_session() as s:
        zeilen = {z.item_id: z for z in s.exec(select(TrailerClip)).all()}
        if not probelauf:
            st["uebernommen"] = _alt_uebernehmen(items, zeilen, s)

        def bearbeiten(m: dict, z: TrailerClip, ziel: str, vorhanden: bool) -> bool:
            """Ein Titel. Rueckgabe: ob sich an der Zeile etwas geaendert hat."""
            name = m.get("Name") or "?"
            if vorhanden:
                if z.qualitaet == FREMD:
                    return False                    # nie ersetzen, auch nicht mit alle_erneut
                if z.qualitaet == GUT and not alle_erneut:
                    return False
                faellig = alle_erneut or not z.geprueft_am or jetzt - z.geprueft_am > PRUEFEN_NACH
                if not (faellig or nur):
                    return False
                if lage["pruef"] >= max_pruef:
                    st["aufgeschoben"] += 1
                    return False
                lage["pruef"] += 1
                st["geprueft"] += 1
                liste = kandidaten(m, tmdb)
                bester = liste[0] if liste else None
                alt = next((k for k in liste if k["key"] == z.key), None) if z.key else None
                if probelauf:
                    if not (alt and qualitaet(alt) == GUT) and bester and qualitaet(bester) == GUT \
                            and lage["ersatz"] < max_ersatz:
                        lage["ersatz"] += 1
                        st["ersetzt"] += 1
                    return False
                if alt and qualitaet(alt) == GUT:
                    merken(z, name, alt, z.start, False)        # schon offiziell: nicht neu laden
                    return True
                if not bester or qualitaet(bester) != GUT:
                    merken(z, name, alt, z.start, False)        # nichts Besseres in Sicht
                    return True
                # Herkunft unbekannt (weder von uns geladen noch vom frueheren
                # Skript uebernommen): nur ersetzen, wenn er aussieht wie einer
                # von uns - stumm und kurz. Sonst gehoert er jemand anderem.
                if not z.geladen_am and not z.key and _fremder_clip(ziel):
                    z.name, z.qualitaet, z.geprueft_am = name[:300], FREMD, jetzt
                    st["fremd"] += 1
                    return True
                if lage["ersatz"] >= max_ersatz:
                    st["aufgeschoben"] += 1
                    return False
                lage["ersatz"] += 1
                k, erg = laden([k for k in liste if qualitaet(k) == GUT], ziel)
                if k:
                    merken(z, name, k, erg, True)
                    st["ersetzt"] += 1
                elif not lage["abbruch"]:
                    z.name, z.geprueft_am, z.fehler = name[:300], jetzt, str(erg)[:300]
                    z.qualitaet = z.qualitaet or UNBEKANNT
                return True

            # ---- kein Clip: neu laden
            if z.fehlschlag and z.fehlschlag_am and not nur and not alle_erneut \
                    and jetzt - z.fehlschlag_am < WIEDER_NACH:
                st["fehlschlag_frisch"] += 1
                return False
            if lage["neu"] >= max_neu:
                st["aufgeschoben"] += 1
                return False
            liste = kandidaten(m, tmdb)
            if not liste:
                st["ohne_trailer"] += 1
                if probelauf:
                    return False
                z.name, z.fehlschlag, z.fehlschlag_am, z.fehler = name[:300], "kein_trailer", jetzt, ""
                return True
            if ist_aggregator(liste[0].get("kanal")):
                st["sammelkanal"] += 1
            lage["neu"] += 1
            if probelauf:
                st["neu"] += 1
                return False
            k, erg = laden(liste, ziel)
            if k:
                merken(z, name, k, erg, True)
                st["neu"] += 1
                return True
            if lage["abbruch"]:
                return False                    # Sperre: liegt nicht am Titel
            st["fehlgeschlagen"] += 1
            z.name, z.fehlschlag, z.fehlschlag_am, z.fehler = name[:300], "download", jetzt, str(erg)[:300]
            return True

        ordner_gesehen: set[str] = set()
        wurzel_echt = os.path.realpath(medienpfad.wurzel())
        for m in items:
            # Vor jedem Titel: Hat ein Admin inzwischen auf "Nur abspielen" oder
            # "Keine Trailer" gestellt, endet der Lauf sofort.
            if not probelauf and (lage["umgestellt"] or not anlegen()):
                lage["abbruch"] = lage["umgestellt"] = True
                break
            item_id = m.get("Id")
            if not item_id or (nur and item_id != nur):
                continue
            hier = medienpfad.lokal(m.get("Path"))
            if not hier:
                st["kein_pfad"] += 1
                continue
            ordner = hier if os.path.isdir(hier) else os.path.dirname(hier)
            # Liegen mehrere Filme in einem Ordner, gehoert ein Clip dort keinem
            # allein - Jellyfin zeigte ihn bei allen. Dann lieber keinen.
            if ordner in ordner_gesehen or ordner == wurzel_echt:
                st["gemeinsamer_ordner"] += 1
                continue
            ordner_gesehen.add(ordner)
            ziel = os.path.join(ordner, UNTERORDNER, DATEI)
            if not probelauf:
                _reste_entfernen(os.path.join(ordner, UNTERORDNER))
            z = zeilen.get(item_id) or TrailerClip(item_id=item_id, name=(m.get("Name") or "")[:300])
            zeilen[item_id] = z
            if not lage["abbruch"]:
                vorhanden = os.path.isfile(ziel) and os.path.getsize(ziel) >= MIN_GROESSE
                if bearbeiten(m, z, ziel, vorhanden) and not probelauf:
                    s.add(z)
                    s.commit()
            if lage["umgestellt"]:
                break
            # Zaehlen (auch nach einem Abbruch, fuer die Anzeige)
            zaehlung["titel"] += 1
            if os.path.isfile(ziel) and os.path.getsize(ziel) >= MIN_GROESSE:
                zaehlung["mit_clip"] += 1
                zaehlung["offiziell"] += z.qualitaet == GUT
                zaehlung["fremd"] += z.qualitaet == FREMD
            elif z.fehlschlag == "kein_trailer":
                zaehlung["ohne_trailer"] += 1
            elif z.fehlschlag == "download":
                zaehlung["fehlgeschlagen"] += 1

        if not probelauf and items and not nur:
            # Zeilen fuer Titel, die es in Jellyfin nicht mehr gibt
            ids = {m.get("Id") for m in items}
            for item_id, z in list(zeilen.items()):
                if item_id not in ids and z.item_id:
                    try:
                        s.delete(z)
                    except Exception:
                        pass
            s.commit()

    sperre = lage["abbruch"] and not lage["umgestellt"]
    if not probelauf:
        vorher = _stand()
        alt = vorher.get("gesperrt") or {}
        gesperrt = ({"seit": alt.get("seit") or _iso_jetzt(), "meldung": lage["meldung"][:200]}
                    if sperre else (alt if not (st["neu"] or st["ersetzt"]) and alt else None))
        # Nach dem Umstellen ist die Zaehlung unvollstaendig: die alte bleibt.
        _stand_setzen(zaehlung=vorher.get("zaehlung") if lage["umgestellt"] else zaehlung, gesperrt=gesperrt,
                      letzter_lauf={"am": _iso_jetzt(), **st, "abgebrochen": lage["abbruch"],
                                    "umgestellt": lage["umgestellt"]})
        if st["neu"] and anlegen():
            try:
                jellyfin.bibliothek_aktualisieren()
            except Exception as e:
                log.info("Trailer: Jellyfin-Scan nicht angestossen: %s", type(e).__name__)
    log.info("Trailer: %s | %s%s", st, zaehlung, " | Modus umgestellt, angehalten" if lage["umgestellt"] else "")
    return {"trailer": st, "zaehlung": zaehlung, "gesperrt": sperre, "umgestellt": lage["umgestellt"]}
