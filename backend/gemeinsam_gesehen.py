"""CinematekAI — "Als gemeinsam gesehen markieren" (Gemeinsam schauen).

Nach einem gemeinsamen Abend markiert eine Person auf /together einen Film
als gemeinsam gesehen. Regeln:

  * Bei ihr selbst wird sofort markiert (Datum: jetzt).
  * Fuer jede ausgewaehlte Person entscheidet deren eigene Einstellung
    (persoenlich.py): "fragen" legt eine Nachfrage an, die beim naechsten
    Oeffnen erscheint und FRIST_TAGE gilt; "immer" markiert sofort und
    hinterlaesst einen Hinweis mit eigenem Rueckgaengig; "nie" tut nichts.
  * Wer den Film schon gesehen hat, wird uebersprungen. So kann ein
    Rueckgaengig nie echten Verlauf loeschen.
  * Die markierende Person erfaehrt nicht, wer was eingestellt hat: die
    Rueckmeldung ist immer dieselbe. Sie kann den ganzen Klick
    RUECKGAENGIG_SEKUNDEN lang zuruecknehmen (die Oberflaeche zeigt 12 s).
  * Datum ist immer der Zeitpunkt des Markierens, auch wenn jemand erst Tage
    spaeter bestaetigt.
  * Jellyfin zuerst, lokal erst nach Erfolg - sonst setzte der naechste Sync
    die Aenderung still zurueck. Vor jedem Schreiben wird der Stand frisch aus
    Jellyfin gelesen (mit den Rechten des Kontos).
  * Rueckgaengig stellt den Stand von vorher nur her, solange Jellyfin noch
    genau den geschriebenen zeigt. Hat die Person den Film inzwischen selbst
    geschaut, bleibt ihr Verlauf, wie er ist.
  * Bei jeder Antwort wird erneut geprueft: beide machen noch mit, der Film
    ist fuer die Person sichtbar. Wer aussteigt, dessen offene Nachfragen
    (von und an) verschwinden (gemeinsam.freigabe_setzen).
  * Fehlertexte aus Jellyfin gehen nie an andere, nur ins Log.
  * Nur Filme: eine Serie als gesehen zu markieren, markierte in Jellyfin
    jede Folge.
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
from datetime import datetime, timedelta
from typing import Iterable, Optional

from sqlmodel import delete, or_, select

import jellyfin
import persoenlich
import sichtbarkeit
import texte
from database import GemeinsamGesehen, Movie, User, WatchState, get_session

log = logging.getLogger("cinematekai.gemeinsam_gesehen")

FRIST_TAGE = 14                 # so lange gilt eine Nachfrage / ein Hinweis
RUECKGAENGIG_SEKUNDEN = 120     # Rueckgaengig der markierenden Person
# Hoechstens so viele Markierungen je Person und Tag. Ein gemeinsamer Abend
# braucht eine; die Grenze verhindert nur, dass jemand massenhaft Filme in
# fremde Konten schreibt (bei "immer") oder Nachfragen anhaeuft.
MAX_JE_TAG = 20

# Markieren, Antworten und Rueckgaengig nacheinander: zwei Klicks auf "Ja"
# (zwei Tabs) zaehlten sonst in Jellyfin zweimal. Ein Haushalt markiert
# selten genug, dass die Wartezeit nicht auffaellt.
_sperre = threading.Lock()

_T = {
    "de": {
        "film_fehlt": "Film nicht gefunden.",
        "nur_filme": "Als gemeinsam gesehen lassen sich nur Filme markieren.",
        "jellyfin": "Jellyfin hat die Markierung gerade nicht angenommen. Versuch es gleich noch einmal.",
        "abgelaufen": "Das lässt sich nicht mehr rückgängig machen.",
        "unbekannt": "Diese Nachfrage gibt es nicht mehr.",
        "antwort": "Unbekannte Antwort.",
        "zu_viele": "Heute wurden schon sehr viele Filme als gemeinsam gesehen markiert. Morgen geht es weiter.",
    },
    "en": {
        "film_fehlt": "Movie not found.",
        "nur_filme": "Only movies can be marked as watched together.",
        "jellyfin": "Jellyfin didn’t accept the change just now. Try again in a moment.",
        "abgelaufen": "This can no longer be undone.",
        "unbekannt": "This request no longer exists.",
        "antwort": "Unknown answer.",
        "zu_viele": "A lot of movies have already been marked as watched together today. You can continue tomorrow.",
    },
}


class GesehenFehler(ValueError):
    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status

    def text(self, sprache: Optional[str] = None) -> str:
        return texte.waehle(_T, self.code, sprache)


def _jetzt() -> datetime:
    return datetime.utcnow().replace(microsecond=0)


def _zeit(roh) -> Optional[datetime]:
    """Zeit aus Jellyfin (ISO, oft mit 7 Nachkommastellen und Z) als naive
    UTC auf die Sekunde - so vergleicht auch sync._zeit_vergleichbar."""
    if not roh:
        return None
    s = str(roh).replace("Z", "+00:00")
    # fromisoformat kennt hoechstens 6 Nachkommastellen
    if "." in s:
        kopf, rest = s.split(".", 1)
        ziffern = "".join(c for c in rest if c.isdigit())
        zone = rest[len(ziffern):]
        s = f"{kopf}.{ziffern[:6]}{zone}"
    try:
        t = datetime.fromisoformat(s)
    except ValueError:
        return None
    if t.tzinfo is not None:
        t = (t - t.utcoffset()).replace(tzinfo=None)
    return t.replace(microsecond=0)


def _stand(ud: dict) -> dict:
    """Die Felder, die Markieren und Rueckgaengig beruehren."""
    lp = _zeit(ud.get("LastPlayedDate"))
    return {"played": bool(ud.get("Played")),
            "play_count": int(ud.get("PlayCount") or 0),
            "position": int(ud.get("PlaybackPositionTicks") or 0),
            "last_played": lp.isoformat() + "Z" if lp else None}


# ---------------------------------------------------------------------------
# Lokaler Stand und Zwischenspeicher
# ---------------------------------------------------------------------------

def _lokal(user_id: int, movie_id: str, stand: dict) -> None:
    """WatchState aus einem Jellyfin-Stand setzen (wie der Sync)."""
    with get_session() as s:
        if s.get(User, user_id) is None or s.get(Movie, movie_id) is None:
            return
        ws = s.get(WatchState, (user_id, movie_id)) or WatchState(user_id=user_id, movie_id=movie_id)
        ws.played = bool(stand["played"])
        ws.play_count = int(stand["play_count"])
        ws.last_played = _zeit(stand["last_played"])
        ws.playback_position_ticks = int(stand["position"])
        ws.updated_at = datetime.utcnow()
        s.add(ws)
        s.commit()
    # Neu gesehen aendert Profil, Empfehlungen und vorberechnete Chat-
    # Antworten. Der Film des Tages bleibt (wie beim Bewerten).
    try:
        from recommendations import invalidate_user_cache
        invalidate_user_cache(user_id, tagesauswahl=False)
    except Exception as e:
        log.warning("Empfehlungen von user=%s nicht verworfen: %s", user_id, e)
    try:
        from chat_engine import vorlauf_verwerfen
        vorlauf_verwerfen(user_id)
    except Exception as e:
        log.warning("Vorberechnete Chat-Antworten von user=%s nicht verworfen: %s", user_id, e)


def _schreiben(u: User, movie_id: str, zeitpunkt: datetime) -> Optional[dict]:
    """In Jellyfin markieren, danach lokal. None: nichts geschrieben, weil
    der Film dort schon als gesehen gilt. Wirft LookupError, wenn Jellyfin
    dem Konto den Film nicht zeigt, und Jellyfin-Fehler unveraendert."""
    roh = jellyfin.nutzerdaten(u.jellyfin_user_id, movie_id)
    if roh is None:
        raise LookupError(movie_id)
    vorher = _stand(roh)
    if vorher["played"]:
        _lokal(u.id, movie_id, vorher)      # lokal war offenbar veraltet
        return None
    nachher = _stand(jellyfin.als_gesehen_markieren(u.jellyfin_user_id, movie_id, zeitpunkt))
    _lokal(u.id, movie_id, nachher)
    return {"vorher": vorher, "nachher": nachher}


def _zuruecknehmen(u: User, movie_id: str, stand: dict) -> bool:
    """Den Stand vor dem Markieren wiederherstellen - nur, wenn Jellyfin noch
    genau den geschriebenen zeigt. False: inzwischen geaendert (selbst
    geschaut, von Hand zurueckgesetzt), dann bleibt alles, wie es ist."""
    roh = jellyfin.nutzerdaten(u.jellyfin_user_id, movie_id)
    if roh is None:
        return False
    jetzt, nachher = _stand(roh), stand.get("nachher") or {}
    if not (jetzt["played"] and jetzt["play_count"] == nachher.get("play_count")
            and jetzt["last_played"] == nachher.get("last_played")):
        _lokal(u.id, movie_id, jetzt)
        return False
    vorher = stand.get("vorher") or {}
    jellyfin.gesehen_zuruecknehmen(u.jellyfin_user_id, movie_id, vorher)
    _lokal(u.id, movie_id, {"played": False, "play_count": vorher.get("play_count", 0),
                            "position": vorher.get("position", 0),
                            "last_played": vorher.get("last_played")})
    return True


def _lokal_gesehen(user_id: int, movie_id: str) -> bool:
    with get_session() as s:
        ws = s.get(WatchState, (user_id, movie_id))
        return bool(ws and ws.played)


# ---------------------------------------------------------------------------
# Markieren (die Person auf /together)
# ---------------------------------------------------------------------------

def markieren(user_id: int, mit: Iterable, movie_id: str) -> dict:
    """``movie_id`` fuer die fragende Person als gesehen markieren und an
    ``mit`` (Konto-IDs, wie bei den Vorschlaegen) weitergeben.

    Wirft gemeinsam.GruppeFehler (Auswahl ungueltig) und GesehenFehler. Die
    Antwort ist fuer die markierende Person immer gleich aufgebaut, egal was
    die anderen eingestellt haben: {"aktion", "ich", "rueckgaengig_s"}.
    """
    import gemeinsam
    ich, andere = gemeinsam.pruefen(user_id, mit)
    if not jellyfin.ist_item_id(movie_id):
        raise GesehenFehler("film_fehlt", 404)
    with get_session() as s:
        if s.get(Movie, movie_id) is None:
            from database import Series
            if s.get(Series, movie_id) is not None:
                raise GesehenFehler("nur_filme")
            raise GesehenFehler("film_fehlt", 404)
    # Fuer ALLE sichtbar, sonst wie nicht vorhanden - welche Person ihn nicht
    # sehen darf, verraet die Meldung nicht.
    for u in [ich, *andere]:
        if not sichtbarkeit.laden(u.id).film(movie_id):
            raise GesehenFehler("film_fehlt", 404)
    from sqlalchemy import func
    with get_session() as s:
        heute = s.exec(select(func.count()).select_from(GemeinsamGesehen).where(
            GemeinsamGesehen.von_user_id == ich.id, GemeinsamGesehen.an_user_id == ich.id,
            GemeinsamGesehen.erstellt_am >= datetime.utcnow() - timedelta(days=1))).one()
    if int(heute) >= MAX_JE_TAG:
        raise GesehenFehler("zu_viele", 429)

    einstellungen = persoenlich.einstellungen_fuer(u.id for u in andere)
    zeitpunkt = _jetzt()
    aktion = secrets.token_hex(16)
    zeilen: list[GemeinsamGesehen] = []
    with _sperre:
        try:
            eigen = _schreiben(ich, movie_id, zeitpunkt)
        except LookupError:
            raise GesehenFehler("film_fehlt", 404)
        except Exception as e:
            log.warning("Gemeinsam gesehen: Jellyfin-Fehler bei user=%s: %s", ich.id, e)
            raise GesehenFehler("jellyfin", 502)
        # Die eigene Zeile gibt es immer, auch wenn der Film bei ihr schon
        # gesehen war ("eigen": nichts zurueckzunehmen). Ohne sie hinge die
        # Antwort auf Rueckgaengig (200 oder 404) davon ab, ob bei den anderen
        # eine Zeile entstand - also von deren Einstellung, ihrem Verlauf und
        # ob sie schon geantwortet haben.
        zeilen.append(GemeinsamGesehen(aktion=aktion, von_user_id=ich.id, an_user_id=ich.id,
                                       movie_id=movie_id, gesehen_am=zeitpunkt,
                                       status="markiert" if eigen else "eigen",
                                       stand_json=json.dumps(eigen) if eigen else "{}"))
        for u in andere:
            art = einstellungen[u.id]["gesehen_markieren"]
            if art == "nie" or _lokal_gesehen(u.id, movie_id):
                continue
            if art == "fragen":
                zeilen.append(GemeinsamGesehen(aktion=aktion, von_user_id=ich.id, an_user_id=u.id,
                                               movie_id=movie_id, gesehen_am=zeitpunkt, status="offen"))
                continue
            try:
                stand = _schreiben(u, movie_id, zeitpunkt)
            except Exception as e:
                # Still: die markierende Person erfaehrt nichts ueber andere.
                log.warning("Gemeinsam gesehen: fuer user=%s nicht uebernommen: %s", u.id, e)
                continue
            if stand:
                zeilen.append(GemeinsamGesehen(aktion=aktion, von_user_id=ich.id, an_user_id=u.id,
                                               movie_id=movie_id, gesehen_am=zeitpunkt, status="markiert",
                                               hinweis=True, stand_json=json.dumps(stand)))
        with get_session() as s:
            # Doppelte Nachfrage zum selben Film an dieselbe Person: die
            # aeltere gilt, die neue faellt weg.
            # Nur noch gueltige zaehlen; eine abgelaufene, noch nicht
            # aufgeraeumte Nachfrage darf die neue nicht verdraengen.
            offen = {(r.an_user_id, r.movie_id) for r in s.exec(select(GemeinsamGesehen).where(
                GemeinsamGesehen.movie_id == movie_id, GemeinsamGesehen.status == "offen",
                GemeinsamGesehen.gesehen_am >= zeitpunkt - timedelta(days=FRIST_TAGE))).all()}
            konten = set(s.exec(select(User.id)).all())
            for z in zeilen:
                if z.status == "offen" and (z.an_user_id, z.movie_id) in offen:
                    continue
                if z.an_user_id in konten and z.von_user_id in konten:
                    s.add(z)
            s.commit()
    # Fuer den Fairness-Hinweis ("Heute ist Ben dran", runden.wer_ist_dran).
    try:
        import runden
        runden.abend_merken([ich.id, *(u.id for u in andere)], movie_id)
    except Exception as e:
        log.warning("Gemeinsam gesehen: Abend nicht gemerkt: %s", e)
    log.info("Gemeinsam gesehen: user=%s markiert %s (weitergegeben an %d)", ich.id, movie_id, len(andere))
    return {"aktion": aktion, "ich": "markiert" if eigen else "schon_gesehen",
            "rueckgaengig_s": RUECKGAENGIG_SEKUNDEN}


def aktion_zuruecknehmen(user_id: int, aktion: str) -> dict:
    """Rueckgaengig der markierenden Person: eigene und ohne Nachfrage
    uebernommene Markierungen zuruecknehmen, offene Nachfragen zurueckziehen.
    Was jemand schon selbst bestaetigt hat, bleibt.

    Scheitert Jellyfin bei der eigenen Markierung, bleibt alles stehen (502,
    noch einmal versuchen). Scheitert es bei jemand anderem, erfaehrt die
    markierende Person davon nichts; die Zeile bleibt als Hinweis bei der
    anderen Person (mit deren eigenem Rueckgaengig) und gehoert nicht mehr zur
    Aktion - ein zweites Rueckgaengig antwortet also wie immer."""
    with _sperre:
        with get_session() as s:
            zeilen = s.exec(select(GemeinsamGesehen).where(
                GemeinsamGesehen.aktion == str(aktion or ""),
                GemeinsamGesehen.von_user_id == user_id)).all()
            if not zeilen:
                raise GesehenFehler("abgelaufen", 404)
            grenze = datetime.utcnow() - timedelta(seconds=RUECKGAENGIG_SEKUNDEN)
            if min(z.erstellt_am for z in zeilen) < grenze:
                raise GesehenFehler("abgelaufen", 409)
            for z in zeilen:
                s.expunge(z)
        # Die eigene Zeile zuerst: scheitert sie, ist noch nichts veraendert.
        zeilen.sort(key=lambda z: z.an_user_id != user_id)
        weg, abgeloest = [], []
        for z in zeilen:
            ergebnis = _markierung_zuruecknehmen(z) if z.status == "markiert" else "ok"
            if ergebnis == "fehler":
                if z.an_user_id == user_id:
                    raise GesehenFehler("jellyfin", 502)
                abgeloest.append(z.id)
            else:
                weg.append(z.id)
        with get_session() as s:
            if weg:
                s.exec(delete(GemeinsamGesehen).where(GemeinsamGesehen.id.in_(weg)))
            for zid in abgeloest:
                z = s.get(GemeinsamGesehen, zid)
                if z is not None:
                    z.aktion = secrets.token_hex(16)
                    s.add(z)
            s.commit()
    log.info("Gemeinsam gesehen: user=%s nimmt Markierung zurueck (%d Zeilen)", user_id, len(zeilen))
    return {"ok": True}


def _markierung_zuruecknehmen(z: GemeinsamGesehen) -> str:
    """"ok" (zurueckgenommen), "geaendert" (Stand inzwischen anders, nichts
    getan) oder "fehler" (Jellyfin nicht erreichbar o. ae., nichts sicher)."""
    with get_session() as s:
        u = s.get(User, z.an_user_id)
        if u is None:
            return "geaendert"
        s.expunge(u)
    try:
        return "ok" if _zuruecknehmen(u, z.movie_id, json.loads(z.stand_json or "{}")) else "geaendert"
    except Exception as e:
        log.warning("Gemeinsam gesehen: Ruecknahme bei user=%s gescheitert: %s", z.an_user_id, e)
        return "fehler"


# ---------------------------------------------------------------------------
# Nachfragen und Hinweise (die anderen)
# ---------------------------------------------------------------------------

def _gueltig_bedingung(user_id: int):
    grenze = datetime.utcnow() - timedelta(days=FRIST_TAGE)
    return (GemeinsamGesehen.an_user_id == user_id,
            GemeinsamGesehen.von_user_id != user_id,
            GemeinsamGesehen.gesehen_am >= grenze,
            or_(GemeinsamGesehen.status == "offen", GemeinsamGesehen.hinweis == True))  # noqa: E712


def anzahl(user_id: int) -> int:
    """Wie viele Nachfragen und Hinweise warten (fuer /auth/me, billig)."""
    from sqlalchemy import func
    with get_session() as s:
        return int(s.exec(select(func.count()).select_from(GemeinsamGesehen).where(
            *_gueltig_bedingung(user_id))).one())


def _noch_gueltig(s, z: GemeinsamGesehen, ich: User) -> bool:
    """Eine Nachfrage gilt nur, solange beide mitmachen und die Person den
    Film sehen darf. Ein Hinweis (schon markiert) betrifft dagegen das
    eigene Konto - er bleibt, damit Rueckgaengig moeglich bleibt."""
    if s.get(Movie, z.movie_id) is None:
        return False
    if z.status != "offen":
        # Ein Hinweis nennt den Titel: nur zeigen, solange die Person ihn
        # sehen darf (fail-closed). Geloescht wird er dabei nicht.
        return sichtbarkeit.laden(ich.id).film(z.movie_id)
    von = s.get(User, z.von_user_id)
    return bool(ich.gemeinsam and von and von.gemeinsam
                and sichtbarkeit.laden(ich.id).film(z.movie_id))


def offene(user_id: int) -> list[dict]:
    """Nachfragen ("frage") und Hinweise ("hinweis") an die Person, aelteste
    zuerst. Ungueltige Nachfragen verschwinden dabei."""
    out, weg = [], []
    with get_session() as s:
        ich = s.get(User, user_id)
        if ich is None:
            return []
        zeilen = s.exec(select(GemeinsamGesehen).where(*_gueltig_bedingung(user_id))
                        .order_by(GemeinsamGesehen.id)).all()
        for z in zeilen:
            if not _noch_gueltig(s, z, ich):
                weg.append(z.id)
                continue
            von, film = s.get(User, z.von_user_id), s.get(Movie, z.movie_id)
            out.append({"id": z.id, "art": "frage" if z.status == "offen" else "hinweis",
                        "von": (von.display_name or von.jellyfin_username) if von else "",
                        "movie_id": z.movie_id, "name": film.name, "year": film.year,
                        "gesehen_am": z.gesehen_am.isoformat() + "Z"})
        if weg:
            s.exec(delete(GemeinsamGesehen).where(GemeinsamGesehen.id.in_(weg),
                                                  GemeinsamGesehen.status == "offen"))
            s.commit()
    return out


ANTWORTEN = ("ja", "nein", "ok", "zurueck")


def antworten(user_id: int, zeile_id: int, antwort: str) -> dict:
    """Antwort auf eine Nachfrage ("ja"/"nein") oder einen Hinweis
    ("ok"/"zurueck"). Ergebnis: markiert, schon_gesehen, abgelehnt,
    erledigt, zurueckgenommen, geaendert (Rueckgaengig nicht mehr moeglich,
    weil sich der Stand inzwischen geaendert hat) oder nicht_mehr (die
    Nachfrage gilt nicht mehr)."""
    if antwort not in ANTWORTEN:
        raise GesehenFehler("antwort")
    with _sperre:
        with get_session() as s:
            z = s.get(GemeinsamGesehen, zeile_id)
            ich = s.get(User, user_id)
            grenze = datetime.utcnow() - timedelta(days=FRIST_TAGE)
            if (z is None or ich is None or z.an_user_id != user_id or z.von_user_id == user_id
                    or z.gesehen_am < grenze):
                raise GesehenFehler("unbekannt", 404)
            frage = z.status == "offen"
            if (antwort in ("ja", "nein")) != frage or (not frage and not z.hinweis):
                raise GesehenFehler("unbekannt", 404)
            gueltig = _noch_gueltig(s, z, ich)
            s.expunge(z)
            s.expunge(ich)

        ergebnis = None
        if antwort == "ja":
            if not gueltig:
                ergebnis = "nicht_mehr"
            else:
                try:
                    stand = _schreiben(ich, z.movie_id, z.gesehen_am)
                except LookupError:
                    stand, ergebnis = None, "nicht_mehr"
                except Exception as e:
                    log.warning("Gemeinsam gesehen: Jellyfin-Fehler bei user=%s: %s", user_id, e)
                    raise GesehenFehler("jellyfin", 502)
                ergebnis = ergebnis or ("markiert" if stand else "schon_gesehen")
        elif antwort == "nein":
            ergebnis = "abgelehnt"
        elif antwort == "ok":
            ergebnis = "erledigt"
        else:
            zurueck = _markierung_zuruecknehmen(z)
            if zurueck == "fehler":
                # Zeile bleibt, damit es sich spaeter noch einmal versuchen laesst.
                raise GesehenFehler("jellyfin", 502)
            ergebnis = "zurueckgenommen" if zurueck == "ok" else "geaendert"

        with get_session() as s:
            s.exec(delete(GemeinsamGesehen).where(GemeinsamGesehen.id == zeile_id))
            s.commit()
    log.info("Gemeinsam gesehen: user=%s antwortet %s -> %s", user_id, antwort, ergebnis)
    return {"ergebnis": ergebnis}


# ---------------------------------------------------------------------------
# Aussteigen und Aufraeumen
# ---------------------------------------------------------------------------

def aussteigen(s, user_id: int) -> None:
    """Offene Nachfragen von und an die Person loeschen (in der Sitzung des
    Aufrufers, gemeinsam.freigabe_setzen). Hinweise auf schon Markiertes
    bleiben: sie betreffen das eigene Konto und tragen das Rueckgaengig."""
    s.exec(delete(GemeinsamGesehen).where(
        GemeinsamGesehen.status == "offen",
        or_(GemeinsamGesehen.von_user_id == user_id, GemeinsamGesehen.an_user_id == user_id)))


def aufraeumen() -> int:
    """Fuer die Nacht (cron.job_prune_stale): abgelaufene Nachfragen und
    Hinweise, und eigene Markierungen, deren Rueckgaengig vorbei ist."""
    jetzt = datetime.utcnow()
    with get_session() as s:
        alt = s.exec(delete(GemeinsamGesehen).where(
            GemeinsamGesehen.gesehen_am < jetzt - timedelta(days=FRIST_TAGE))).rowcount or 0
        erledigt = s.exec(delete(GemeinsamGesehen).where(
            GemeinsamGesehen.status.in_(("markiert", "eigen")), GemeinsamGesehen.hinweis == False,  # noqa: E712
            GemeinsamGesehen.erstellt_am < jetzt - timedelta(seconds=RUECKGAENGIG_SEKUNDEN))).rowcount or 0
        s.commit()
    return int(alt) + int(erledigt)
