"""Anfragen aus Seerr (frueher Jellyseerr) - nur lesend.

Seerr weiss zu jeder Anfrage, wer sie gestellt hat (Konto, mit Jellyfin
verknuepft) und wann. Mit dem API-Schluessel aus den Einstellungen (Abschnitt
``seerr``) liest CinematekAI diese Liste alle 30 Minuten und in der
naechtlichen Kette. In Seerr wird nichts geaendert.

Wofuer:
  * Startseite "Von dir angefragt" (``von_dir``): Titel, die die Person in den
    letzten ZEILE_TAGE angefragt hat, die inzwischen in der Sammlung liegen
    und die sie noch nicht gesehen hat.
  * Ein leichter Schub in der Reihenfolge (``bonus``): nur fuer die Person,
    die angefragt hat, abnehmend ueber BONUS_TAGE, weg, sobald gesehen. Die
    angezeigte Passung bleibt unveraendert. Bei "Gemeinsam schauen" wirkt er
    ohne Namen (``gruppen_bonus``). Ins Geschmacksprofil geht eine Anfrage
    nicht ein: "will ich sehen" heisst nicht "mag ich".
  * "Fehlt in deiner Sammlung": schon angefragte Filme sind markiert
    (``offen_angefragt``) - wie Seerr selbst, ohne zu sagen, von wem.

Ohne Adresse oder Schluessel ist alles aus, und gespeicherte Anfragen werden
beim naechsten Abgleich verworfen.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from sqlmodel import delete, select

import settings
import texte
from database import (Episode, Movie, SeerrAnfrage, Series, SeriesProgress, User,
                      WatchState, get_session)

log = logging.getLogger("cinematekai.seerr")

# Startseite: so lange nach der Anfrage steht ein Titel in "Von dir angefragt".
ZEILE_TAGE = 60
ZEILE_MAX = 20
# Leichter Schub: voll am Tag der Anfrage, linear auf 0 nach BONUS_TAGE.
BONUS_TAGE = 90
# Hoehe des Schubs: auf der 0..1-Skala der Tagesempfehlung
# (recommendations._blend_candidates) bzw. in Prozentpunkten beim Sortieren
# nach Passung (gemeinsam.py).
BONUS_SKALA = 0.05
BONUS_PUNKTE = 5
# Aeltere Anfragen werden nicht gelesen. Seiten zu je SEITE Anfragen.
AUFBEWAHREN_TAGE = 400
SEITE = 100
MAX_SEITEN = 30
ABGLEICH_MINUTEN = 30
TIMEOUT = 15.0

# Status einer Anfrage in Seerr (MediaRequestStatus)
OFFEN, GENEHMIGT, ABGELEHNT = 1, 2, 3

_sperre = threading.Lock()

_T = {
    "de": {
        "keine_adresse": "Keine Seerr-Adresse eingetragen.",
        "kein_schluessel": "Kein API-Schlüssel eingetragen.",
        "abgelehnt": "Seerr lehnt den API-Schlüssel ab. Er steht in Seerr unter "
                     "Einstellungen → Allgemein → API-Schlüssel.",
        "nicht_erreichbar": "Seerr ist unter {adresse} nicht erreichbar ({grund}).",
        "antwort": "Seerr antwortet unerwartet (HTTP {status}). Stimmt die Adresse?",
        "kein_seerr": "Unter {adresse} antwortet kein Seerr.",
        "aus": "Seerr-Anfragen sind aus (Adresse oder API-Schlüssel fehlt)",
        "heute": "heute",
        "gestern": "gestern",
        "tage": "vor {n} Tagen",
        "wochen": "vor {n} Wochen",
        "woche": "vor einer Woche",
        "monate": "vor {n} Monaten",
        "monat": "vor einem Monat",
        "grund_film": "Den hast du {wann} angefragt – jetzt ist er da.",
        "grund_serie": "Die hast du {wann} angefragt – jetzt ist sie da.",
        "staffel": "Staffel {n} ist da",
        "staffeln": "Staffeln {von}–{bis} sind da",
    },
    "en": {
        "keine_adresse": "No Seerr address entered.",
        "kein_schluessel": "No API key entered.",
        "abgelehnt": "Seerr rejects the API key. You find it in Seerr under "
                     "Settings → General → API Key.",
        "nicht_erreichbar": "Seerr cannot be reached at {adresse} ({grund}).",
        "antwort": "Unexpected answer from Seerr (HTTP {status}). Is the address right?",
        "kein_seerr": "No Seerr answers at {adresse}.",
        "aus": "Seerr requests are off (address or API key missing)",
        "heute": "today",
        "gestern": "yesterday",
        "tage": "{n} days ago",
        "wochen": "{n} weeks ago",
        "woche": "a week ago",
        "monate": "{n} months ago",
        "monat": "a month ago",
        "grund_film": "You requested this {wann} – now it's here.",
        "grund_serie": "You requested this {wann} – now it's here.",
        "staffel": "Season {n} is here",
        "staffeln": "Seasons {von}–{bis} are here",
    },
}


class SeerrFehler(Exception):
    """Abruf gescheitert; die Meldung geht so an die Oberflaeche."""


def _t(schluessel: str, sprache: Optional[str] = None, **werte) -> str:
    return texte.waehle(_T, schluessel, sprache, **werte)


# ---------------------------------------------------------------------------
# Verbindung
# ---------------------------------------------------------------------------

def _basis(a: Optional[dict] = None) -> str:
    """Adresse, an die der Server sendet: die eigene oder die des Browsers."""
    a = a if a is not None else settings.get("seerr")
    return ((a.get("api_url") or "").strip() or (a.get("url") or "").strip()).rstrip("/")


def aktiv() -> bool:
    a = settings.get("seerr")
    return bool(_basis(a) and (a.get("api_key") or "").strip())


def _abrufen(basis: str, schluessel: str, pfad: str, params: Optional[dict] = None) -> dict:
    """GET auf die Seerr-API. Fehler als SeerrFehler mit lesbarer Meldung;
    der Schluessel steht in keiner Meldung und keinem Protokoll."""
    try:
        with httpx.Client(timeout=TIMEOUT, headers={"X-Api-Key": schluessel,
                                                   "Accept": "application/json"}) as c:
            r = c.get(f"{basis}/api/v1{pfad}", params=params)
    except httpx.HTTPError as e:
        grund = type(e).__name__
        if "ssl" in str(e).lower() or "certificate" in str(e).lower():
            grund = "TLS/Zertifikat"
        raise SeerrFehler(_t("nicht_erreichbar", adresse=basis, grund=grund))
    if r.status_code in (401, 403):
        raise SeerrFehler(_t("abgelehnt"))
    if r.status_code != 200:
        raise SeerrFehler(_t("antwort", status=r.status_code))
    try:
        return r.json()
    except ValueError:
        raise SeerrFehler(_t("kein_seerr", adresse=basis))


def verbindung_testen(url: Optional[str] = None, api_url: Optional[str] = None,
                      api_key: Optional[str] = None) -> dict:
    """Fuer "Verbindung testen": Formularwerte, fehlende aus dem Gespeicherten.
    Der gespeicherte Schluessel geht nur an die gespeicherte Adresse."""
    gespeichert = settings.get("seerr")
    a = {"url": gespeichert["url"] if url is None else url.strip(),
         "api_url": gespeichert["api_url"] if api_url is None else api_url.strip()}
    basis = _basis(a)
    if not basis:
        return {"ok": False, "fehler": _t("keine_adresse")}
    schluessel = (api_key or "").strip()
    if not schluessel and basis == _basis(gespeichert):
        schluessel = gespeichert["api_key"]
    if not schluessel:
        return {"ok": False, "fehler": _t("kein_schluessel")}
    t0 = time.monotonic()
    try:
        d = _abrufen(basis, schluessel, "/request",
                     {"take": 50, "skip": 0, "sort": "added", "filter": "all"})
    except SeerrFehler as e:
        return {"ok": False, "fehler": str(e)}
    if not isinstance(d, dict) or not isinstance(d.get("results"), list):
        return {"ok": False, "fehler": _t("kein_seerr", adresse=basis)}
    ms = int((time.monotonic() - t0) * 1000)
    gesamt = (d.get("pageInfo") or {}).get("results")
    # Wie viele der Personen, die zuletzt angefragt haben, finden hier ein
    # Konto? So sieht der Admin gleich, ob die Zuordnung klappt.
    konten = _konten()
    personen, zugeordnet = set(), set()
    for r in d["results"]:
        von = (r.get("requestedBy") or {}) if isinstance(r, dict) else {}
        if not isinstance(von, dict):
            continue
        wer = von.get("id") or von.get("jellyfinUserId") or von.get("jellyfinUsername")
        if wer is None:
            continue
        personen.add(wer)
        if _konto(von, konten) is not None:
            zugeordnet.add(wer)
    return {"ok": True, "ms": ms, "anfragen": gesamt if isinstance(gesamt, int) else None,
            "personen": len(personen), "zugeordnet": len(zugeordnet)}


# ---------------------------------------------------------------------------
# Abgleich
# ---------------------------------------------------------------------------

def _jf(wert) -> str:
    """Jellyfin-IDs vergleichbar machen: Seerr und Jellyfin schreiben sie
    mal mit, mal ohne Bindestriche."""
    return re.sub(r"[^0-9a-f]", "", str(wert or "").lower())


def _datum(wert) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(str(wert).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if d.tzinfo is not None:
        d = d.astimezone(timezone.utc).replace(tzinfo=None)
    return d


def _konten() -> tuple[dict[str, int], dict[str, int]]:
    """Konten hier nach Jellyfin-ID und nach Jellyfin-Benutzername."""
    with get_session() as s:
        alle = s.exec(select(User)).all()
    return ({_jf(u.jellyfin_user_id): u.id for u in alle if _jf(u.jellyfin_user_id)},
            {(u.jellyfin_username or "").strip().lower(): u.id for u in alle
             if (u.jellyfin_username or "").strip()})


def _konto(von: dict, konten: tuple[dict[str, int], dict[str, int]]) -> Optional[int]:
    """Konto zur anfragenden Person in Seerr: ueber die Jellyfin-ID, sonst
    ueber den Jellyfin-Benutzernamen (den setzt Seerr nur bei Konten, die mit
    Jellyfin verknuepft sind - ein lokales Seerr-Konto gleichen Namens
    zaehlt also nicht)."""
    nach_id, nach_name = konten
    jf = _jf(von.get("jellyfinUserId"))
    if jf:
        return nach_id.get(jf)
    name = str(von.get("jellyfinUsername") or "").strip().lower()
    return nach_name.get(name) if name else None


def _zeile(r: dict, konten: tuple[dict[str, int], dict[str, int]]) -> Optional[dict]:
    if not isinstance(r, dict):
        return None
    media = r.get("media") or {}
    tmdb = media.get("tmdbId")
    am = _datum(r.get("createdAt"))
    try:
        rid = int(r.get("id"))
    except (TypeError, ValueError):
        return None
    if not tmdb or am is None:
        return None
    typ = r.get("type") or media.get("mediaType")
    von = r.get("requestedBy") or {}
    staffeln = set()
    for st in r.get("seasons") or []:
        try:
            staffeln.add(int(st.get("seasonNumber")))
        except (AttributeError, TypeError, ValueError):
            pass
    try:
        status = int(r.get("status") or 0)
    except (TypeError, ValueError):
        status = 0
    return {"id": rid, "user_id": _konto(von, konten) if isinstance(von, dict) else None,
            "tmdb_id": str(tmdb), "media_type": "series" if typ == "tv" else "movie",
            "staffeln": ",".join(str(n) for n in sorted(staffeln)),
            "status": status, "angefragt_am": am}


def abgleichen() -> dict:
    """Alle Anfragen der letzten AUFBEWAHREN_TAGE aus Seerr lesen und die
    Tabelle ersetzen. Ist Seerr aus, wird die Tabelle geleert; ist Seerr nur
    gerade nicht erreichbar, bleibt der letzte Stand."""
    if not _sperre.acquire(blocking=False):
        return {"skipped": "laeuft bereits", "skipped_key": "seerr_laeuft"}
    try:
        if not aktiv():
            with get_session() as s:
                weg = len(s.exec(select(SeerrAnfrage.id)).all())
                if weg:
                    s.exec(delete(SeerrAnfrage))
                    s.commit()
            return {"skipped": _t("aus"), "skipped_key": "seerr_aus"}
        a = settings.get("seerr")
        basis, schluessel = _basis(a), a["api_key"]
        konten = _konten()
        grenze = datetime.utcnow() - timedelta(days=AUFBEWAHREN_TAGE)
        zeilen: dict[int, dict] = {}
        for seite in range(MAX_SEITEN):
            d = _abrufen(basis, schluessel, "/request",
                         {"take": SEITE, "skip": seite * SEITE, "sort": "added", "filter": "all"})
            ergebnisse = d.get("results") if isinstance(d, dict) else None
            if not isinstance(ergebnisse, list):
                raise SeerrFehler(_t("kein_seerr", adresse=basis))
            zu_alt = False
            for r in ergebnisse:
                z = _zeile(r, konten)
                if z is None:
                    continue
                if z["angefragt_am"] < grenze:
                    zu_alt = True
                    continue
                zeilen[z["id"]] = z
            if zu_alt or len(ergebnisse) < SEITE:
                break
        with get_session() as s:
            s.exec(delete(SeerrAnfrage))
            for z in zeilen.values():
                s.add(SeerrAnfrage(**z))
            s.commit()
        zugeordnet = sum(1 for z in zeilen.values() if z["user_id"] is not None)
        return {"synced": len(zeilen), "zugeordnet": zugeordnet}
    finally:
        _sperre.release()


def abgleichen_still() -> None:
    """Fuer den 30-Minuten-Takt: ohne Seerr nichts tun, Fehler nur loggen."""
    if not aktiv():
        return
    try:
        abgleichen()
    except SeerrFehler as e:
        log.warning("Seerr-Abgleich: %s", e)
    except Exception as e:
        log.warning("Seerr-Abgleich gescheitert: %s", type(e).__name__)


# ---------------------------------------------------------------------------
# Lesen
# ---------------------------------------------------------------------------

def _bibliothek(tmdb_ids: set[str], typ: str) -> dict[str, list[str]]:
    """TMDB-ID -> IDs in der Sammlung (selten mehrere, z. B. zwei Fassungen)."""
    if not tmdb_ids:
        return {}
    modell = Movie if typ == "movie" else Series
    aus: dict[str, list[str]] = {}
    with get_session() as s:
        for i, t in s.exec(select(modell.id, modell.tmdb_id).where(
                modell.tmdb_id.in_(sorted(tmdb_ids)))).all():
            if t:
                aus.setdefault(str(t), []).append(i)
    return aus


def angefragt(user_id: Optional[int]) -> dict[str, dict]:
    """Eigene Anfragen, die in der Sammlung liegen: Titel-ID ->
    {"am": juengste Anfrage, "media_type", "staffeln": set}. Egal, ob
    gesehen - das pruefen die Aufrufer."""
    if user_id is None or not aktiv():
        return {}
    with get_session() as s:
        eigene = s.exec(select(SeerrAnfrage).where(SeerrAnfrage.user_id == user_id)).all()
    if not eigene:
        return {}
    filme = _bibliothek({a.tmdb_id for a in eigene if a.media_type == "movie"}, "movie")
    serien = _bibliothek({a.tmdb_id for a in eigene if a.media_type == "series"}, "series")
    aus: dict[str, dict] = {}
    for a in eigene:
        ids = (filme if a.media_type == "movie" else serien).get(a.tmdb_id, [])
        for i in ids:
            e = aus.setdefault(i, {"am": a.angefragt_am, "media_type": a.media_type,
                                   "staffeln": set()})
            e["am"] = max(e["am"], a.angefragt_am)
            e["staffeln"] |= {int(n) for n in a.staffeln.split(",") if n.strip().isdigit()}
    return aus


def _faktor(am: datetime, jetzt: datetime) -> float:
    tage = max(0.0, (jetzt - am).total_seconds() / 86400)
    return max(0.0, 1.0 - tage / BONUS_TAGE)


def bonus(user_id: Optional[int], jetzt: Optional[datetime] = None,
          media_type: Optional[str] = None) -> dict[str, float]:
    """Titel-ID -> 0..1 (1 = heute angefragt). Gesehenes filtern die Aufrufer.
    ``media_type`` ("movie"/"series"): nur diese Art."""
    jetzt = jetzt or datetime.utcnow()
    aus = {}
    for i, e in angefragt(user_id).items():
        if media_type and e["media_type"] != media_type:
            continue
        f = _faktor(e["am"], jetzt)
        if f > 0:
            aus[i] = round(f, 4)
    return aus


def gruppen_bonus(user_ids, jetzt: Optional[datetime] = None) -> dict[str, float]:
    """Wie ``bonus``, fuer eine Gruppe: der staerkste Wert eines Mitglieds.
    Wer angefragt hat, steht nirgends."""
    aus: dict[str, float] = {}
    for uid in user_ids or ():
        for i, f in bonus(uid, jetzt).items():
            aus[i] = max(aus.get(i, 0.0), f)
    return aus


def wann(am: datetime, sprache: Optional[str] = None,
         jetzt: Optional[datetime] = None) -> str:
    """"vor 3 Tagen", "vor zwei Wochen" ... (Kalendertage in UTC)."""
    jetzt = jetzt or datetime.utcnow()
    tage = max(0, (jetzt.date() - am.date()).days)
    if tage == 0:
        return _t("heute", sprache)
    if tage == 1:
        return _t("gestern", sprache)
    if tage < 14:
        return _t("tage", sprache, n=tage)
    if tage < 60:
        w = tage // 7
        return _t("woche", sprache) if w == 1 else _t("wochen", sprache, n=w)
    m = tage // 30
    return _t("monat", sprache) if m == 1 else _t("monate", sprache, n=m)


def grund_satz(user_id: Optional[int], item_id: Optional[str],
               sprache: Optional[str] = None) -> Optional[str]:
    """Satz fuer die Begruendung, wenn die Person den Titel innerhalb von
    BONUS_TAGE selbst angefragt hat - sonst None."""
    if not item_id:
        return None
    e = angefragt(user_id).get(item_id)
    if not e or (datetime.utcnow() - e["am"]).days > BONUS_TAGE:
        return None
    return _t("grund_serie" if e["media_type"] == "series" else "grund_film", sprache,
              wann=wann(e["am"], sprache))


def _staffel_aus_label(label: str) -> Optional[int]:
    m = re.match(r"\s*S(\d+)", label or "", re.IGNORECASE)
    return int(m.group(1)) if m else None


def von_dir(user_id: int, sprache: Optional[str] = None) -> list[dict]:
    """Startseite "Von dir angefragt": in den letzten ZEILE_TAGE angefragt,
    jetzt in der Sammlung, fuer die Person sichtbar, noch nicht gesehen und
    nicht ausgeblendet. Neueste Anfrage zuerst."""
    eintraege = angefragt(user_id)
    if not eintraege:
        return []
    import sichtbarkeit
    from recommendations import dismissed_ids
    sicht = sichtbarkeit.laden(user_id)
    weg = dismissed_ids(user_id)
    jetzt = datetime.utcnow()
    grenze = jetzt - timedelta(days=ZEILE_TAGE)
    aus = []
    with get_session() as s:
        for i, e in sorted(eintraege.items(), key=lambda x: x[1]["am"], reverse=True):
            if e["am"] < grenze or i in weg:
                continue
            if e["media_type"] == "movie":
                if not sicht.film(i):
                    continue
                m = s.get(Movie, i)
                ws = s.get(WatchState, (user_id, i))
                if m is None or (ws and ws.played):
                    continue
                aus.append({"id": i, "media_type": "movie", "name": m.name, "year": m.year,
                            "runtime_min": m.runtime_min, "staffel": None,
                            "angefragt_am": e["am"].isoformat() + "Z",
                            "wann": wann(e["am"], sprache, jetzt)})
            else:
                if not sicht.serie(i):
                    continue
                x = s.get(Series, i)
                if x is None:
                    continue
                da = {n for n in s.exec(select(Episode.season).where(
                    Episode.series_id == i).distinct()).all() if n}
                gewuenscht = (e["staffeln"] & da) if e["staffeln"] else da
                if not gewuenscht:
                    continue          # angefragte Staffel noch nicht da
                p = s.get(SeriesProgress, (user_id, i))
                if p and p.state == "completed":
                    continue
                weiter = _staffel_aus_label(p.next_up_label) if p else None
                if weiter is not None and weiter > max(gewuenscht):
                    continue          # schon ueber die angefragten Staffeln hinaus
                staffel = None
                if e["staffeln"]:
                    staffel = (_t("staffel", sprache, n=max(gewuenscht)) if len(gewuenscht) == 1
                               else _t("staffeln", sprache, von=min(gewuenscht), bis=max(gewuenscht)))
                aus.append({"id": i, "media_type": "series", "name": x.name, "year": x.year,
                            "runtime_min": x.runtime_min_avg, "staffel": staffel,
                            "angefragt_am": e["am"].isoformat() + "Z",
                            "wann": wann(e["am"], sprache, jetzt)})
            if len(aus) >= ZEILE_MAX:
                break
    return aus


def offen_angefragt(media_type: str = "movie") -> set[str]:
    """TMDB-IDs mit offener oder genehmigter Anfrage (von irgendwem) - fuer
    "Fehlt in deiner Sammlung". Wer angefragt hat, steht nicht dabei."""
    if not aktiv():
        return set()
    with get_session() as s:
        return set(s.exec(select(SeerrAnfrage.tmdb_id).where(
            SeerrAnfrage.media_type == media_type,
            SeerrAnfrage.status.in_([OFFEN, GENEHMIGT]))).all())

