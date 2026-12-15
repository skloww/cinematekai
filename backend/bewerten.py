"""Bewerten-Seite: Stapel, Antworten im Netflix-Stil, Rueckgaengig, Meine Bewertungen.

Vorher hiess die Seite "Favoriten" und kannte fuenf Stapel, ein Herz und
1-5 Sterne. Im Test (14.10.2026) war das zu viel auf einmal: zwei
Zaehlweisen, Knoepfe, die am Handy aus dem Bild rutschten, und keine
sichtbare Moeglichkeit, eine Wertung wieder zu entfernen. Jetzt:

* Drei Antworten: "Nicht meins" (2), "Mag ich" (8), "Liebe ich" (10 und
  Favorit) - dazu "Kenne ich nicht" bzw. "Ueberspringen" ohne Wirkung.
* Drei Stapel: "Kennst du die?" (ungesehene Filme), "Gesehene bewerten"
  (gesehen, ohne Wertung), "Serien". Dazu der Quick Start: 25 Filme fuer
  neue Konten, die sich an den Antworten ausrichten.
* Wer einen ungesehenen Film kennt, hat ihn gesehen: die Antwort markiert
  ihn in Jellyfin als gesehen - mit einem aelteren Datum, damit er nicht als
  "gerade geschaut" gilt. Rueckgaengig nimmt auch das in Jellyfin zurueck
  (gemeinsam_gesehen._zuruecknehmen: nur, wenn dort noch genau der
  geschriebene Stand steht).

Alles nur fuer Titel, die das Konto sehen darf (sichtbarkeit.py); sonst 404
wie auf der Detailseite.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
import threading
import time
from collections import Counter
from datetime import datetime, timedelta
from typing import Iterable, Optional

from sqlmodel import select

import jellyfin
import sichtbarkeit
from database import Movie, Series, SeriesProgress, User, WatchState, get_session

log = logging.getLogger("cinematekai.bewerten")

# Werte wie Jellyfin (0-10). "Liebe ich" setzt zusaetzlich den Favoriten,
# "Nicht meins" nimmt ihn weg (ein Herz und ein Daumen nach unten zugleich
# waeren ein Widerspruch im Profil); "Mag ich" laesst ihn, wie er ist.
ANTWORTEN = {"nicht_meins": 2.0, "mag_ich": 8.0, "liebe_ich": 10.0}
MODI = ("start", "kennst", "gesehen", "serien")
# So viele Filme fragt der Quick Start. Weniger als 20 gaben im Versuch kein
# brauchbares Profil, mehr als 30 bricht kaum jemand nicht vorher ab.
SCHNELLSTART_ANZAHL = 25
# Bis zu so vielen Signalen (gesehen, bewertet, Favorit) bietet die
# Startseite den Quick Start an.
SCHNELLSTART_BIS = 10
# "Kenne ich" heisst: irgendwann gesehen. Als Datum zwei Jahre zurueck (bei
# juengeren Filmen der 1. Januar des Erscheinungsjahres) - sonst stuende ein
# lange bekannter Film in Jellyfin und im Chat als "zuletzt gesehen".
GESEHEN_VOR_TAGEN = 730
# Rueckgaengig gilt eine Stunde; danach ist es eine neue Entscheidung.
_RUECKGAENGIG_S = 3600
_RUECKGAENGIG_JE_KONTO = 200


class BewertenFehler(Exception):
    """``code``: "fehlt" (404), "antwort"/"modus" (400), "abgelaufen" (410)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ---------------------------------------------------------------------------
# Karten
# ---------------------------------------------------------------------------

def _liste(csv: str, n: int) -> list[str]:
    return [x.strip() for x in (csv or "").split(",") if x.strip()][:n]


def _karte_film(m: Movie, ws: Optional[WatchState]) -> dict:
    return {
        "id": m.id, "typ": "movie", "name": m.name, "year": m.year,
        "runtime_min": m.runtime_min, "rating": m.community_rating,
        "genres": _liste(m.genres, 4), "directors": _liste(m.directors, 2),
        "actors": _liste(m.actors, 4), "overview": (m.overview or "")[:600],
        "poster_url": f"/image/{m.id}",
        "played": bool(ws and ws.played), "favorite": bool(ws and ws.is_favorite),
        "user_rating": ws.user_rating if ws else None,
    }


def _karte_serie(x: Series, sp: Optional[SeriesProgress]) -> dict:
    return {
        "id": x.id, "typ": "series", "name": x.name, "year": x.year,
        "runtime_min": x.runtime_min_avg, "rating": x.community_rating,
        "genres": _liste(x.genres, 4), "creators": _liste(x.creators, 2),
        "actors": _liste(getattr(x, "actors", ""), 4), "overview": (x.overview or "")[:600],
        "poster_url": f"/image/{x.id}",
        "state": sp.state if sp else "not_started",
        "played": bool(sp and sp.state == "completed"), "favorite": bool(sp and sp.is_favorite),
        "user_rating": getattr(sp, "user_rating", None) if sp else None,
    }


# ---------------------------------------------------------------------------
# Stapel
# ---------------------------------------------------------------------------

def _dekade(jahr: Optional[int]) -> Optional[int]:
    return (int(jahr) // 10) * 10 if jahr else None


def _streuung(user_id: int, item_id: str) -> float:
    """Fester kleiner Zufall je Konto und Titel (0..1): der Stapel sieht bei
    jedem Konto anders aus, bleibt beim Neuladen aber gleich."""
    h = hashlib.sha256(f"{user_id}:{item_id}".encode()).digest()
    return h[0] / 255.0


class _Signale:
    """Was die Person kennt und mag - fuer die Reihenfolge im Stapel.

    Bekannt: gesehen oder bewertet. Unbekannt: in dieser Runde mit "Kenne
    ich nicht" beantwortet (kommt von der Oberflaeche, gespeichert wird es
    nicht). Daraus: welche Jahrzehnte und Genres die Person eher kennt, und
    welche Genres sie mag oder nicht."""

    def __init__(self, titel: dict, bekannt: Iterable[str], mag: Iterable[str],
                 mag_nicht: Iterable[str], unbekannt: Iterable[str]):
        self.dek_bekannt, self.dek_unbekannt = Counter(), Counter()
        self.gen_bekannt, self.gen_mag, self.gen_nicht = Counter(), Counter(), Counter()
        for i in bekannt:
            if i in titel:
                self.dek_bekannt[_dekade(titel[i][0])] += 1
                self.gen_bekannt.update(titel[i][1])
        for i in unbekannt:
            if i in titel:
                self.dek_unbekannt[_dekade(titel[i][0])] += 1
        for i in mag:
            if i in titel:
                self.gen_mag.update(titel[i][1])
        for i in mag_nicht:
            if i in titel:
                self.gen_nicht.update(titel[i][1])

    @staticmethod
    def _anteil(zaehler: Counter, schluessel) -> float:
        gesamt = sum(zaehler.values())
        return zaehler[schluessel] / gesamt if gesamt else 0.0

    def wert(self, jahr: Optional[int], genres: list[str], community: Optional[float]) -> float:
        d = _dekade(jahr)
        w = ((community or 6.0) - 5.0) / 5.0
        w += 0.6 * self._anteil(self.dek_bekannt, d) - 0.6 * self._anteil(self.dek_unbekannt, d)
        if genres:
            w += 0.3 * sum(self._anteil(self.gen_mag, g) - self._anteil(self.gen_nicht, g)
                           for g in genres) / len(genres)
            w += 0.15 * sum(self._anteil(self.gen_bekannt, g) for g in genres) / len(genres)
        return w


def _auswaehlen(kandidaten: list[tuple[float, list[str], dict]], n: int,
                schon: Counter) -> list[dict]:
    """Die besten ``n``, mit Abschlag fuer ein Genre, das im Stapel schon oft
    vorkam - sonst stuenden zehn Komoedien hintereinander."""
    rest = list(kandidaten)
    gezeigt = Counter(schon)
    out = []
    while rest and len(out) < n:
        bester = max(range(len(rest)),
                     key=lambda i: rest[i][0] - 0.15 * (gezeigt[rest[i][1][0]] if rest[i][1] else 0))
        _w, genres, karte = rest.pop(bester)
        if genres:
            gezeigt[genres[0]] += 1
        out.append(karte)
    return out


_DOKU = frozenset({"dokumentarfilm", "dokumentation", "documentary", "doku"})


def _von_anderen_gesehen(user_id: int) -> dict[str, int]:
    """Wie viele andere Konten einen Film gesehen haben (nur die Zahl)."""
    with get_session() as s:
        zeilen = s.exec(select(WatchState.movie_id).where(
            WatchState.user_id != user_id, WatchState.played == True)).all()  # noqa: E712
    return Counter(zeilen)


def _bekanntheit(m: Movie, andere: int) -> float:
    """Wie wahrscheinlich jemand den Film kennt - fuer "Kennst du die?".
    Eine Zahl der Stimmen liefert Jellyfin nicht; Hinweise sind: Teil einer
    Reihe, im Haushalt schon gesehen, kein Dokumentar- oder Kurzfilm."""
    w = 0.15 if (m.collection_ids or "").strip() else 0.0
    w += 0.1 * min(andere, 2)
    if any(g.strip().casefold() in _DOKU for g in (m.genres or "").split(",")):
        w -= 0.4
    if m.runtime_min and m.runtime_min < 70:
        w -= 0.2
    return w


def stapel(user_id: int, modus: str, n: int = 10, ohne: Iterable[str] = (),
           unbekannt: Iterable[str] = ()) -> dict:
    """Die naechsten ``n`` Karten eines Stapels. ``ohne``: in dieser Runde
    schon gezeigt; ``unbekannt``: davon mit "Kenne ich nicht" beantwortet."""
    if modus not in MODI:
        raise BewertenFehler("modus")
    from recommendations import dismissed_ids
    ohne, unbekannt = set(ohne), set(unbekannt)
    sicht = sichtbarkeit.laden(user_id)
    ausgeblendet = dismissed_ids(user_id)
    with get_session() as s:
        filme = [m for m in s.exec(select(Movie)).all() if sicht.film(m.id)]
        ws = {w.movie_id: w for w in s.exec(select(WatchState).where(WatchState.user_id == user_id)).all()}
        if modus == "serien":
            serien = [x for x in s.exec(select(Series)).all() if sicht.serie(x.id)]
            sp = {p.series_id: p for p in s.exec(
                select(SeriesProgress).where(SeriesProgress.user_id == user_id)).all()}

    titel = {m.id: (m.year, _liste(m.genres, 4)) for m in filme}
    bekannt = [i for i, w in ws.items() if w.played or w.user_rating is not None]
    mag = [i for i, w in ws.items() if w.user_rating is not None and w.user_rating >= 7 or w.is_favorite]
    mag_nicht = [i for i, w in ws.items() if w.user_rating is not None and w.user_rating < 4]

    if modus == "serien":
        stitel = {x.id: (x.year, _liste(x.genres, 4)) for x in serien}
        titel.update(stitel)
        bekannt += [i for i, p in sp.items() if p.state in ("completed", "watching")
                    or getattr(p, "user_rating", None) is not None]
        mag += [i for i, p in sp.items() if p.is_favorite or (getattr(p, "user_rating", None) or 0) >= 7]
        sig = _Signale(titel, bekannt, mag, mag_nicht, unbekannt)
        offen = [x for x in serien if x.id not in ohne and x.id not in ausgeblendet
                 and getattr(sp.get(x.id), "user_rating", None) is None]
        rest = len(offen)

        def schluessel(x):
            p = sp.get(x.id)
            angefangen = bool(p and p.state in ("completed", "watching", "abandoned"))
            zuletzt = p.last_played.timestamp() if p and p.last_played else 0.0
            return (angefangen, zuletzt, sig.wert(x.year, stitel[x.id][1], x.community_rating)
                    + 0.15 * _streuung(user_id, x.id))
        offen.sort(key=schluessel, reverse=True)
        karten = [_karte_serie(x, sp.get(x.id)) for x in offen[:n]]
        return {"modus": modus, "karten": karten, "rest": rest}

    sig = _Signale(titel, bekannt, mag, mag_nicht, unbekannt)
    if modus == "gesehen":
        offen = [m for m in filme if m.id not in ohne and ws.get(m.id) and ws[m.id].played
                 and ws[m.id].user_rating is None]
        offen.sort(key=lambda m: ws[m.id].last_played or datetime.min, reverse=True)
        return {"modus": modus, "karten": [_karte_film(m, ws.get(m.id)) for m in offen[:n]],
                "rest": len(offen)}

    # "kennst": ungesehen und unbewertet. "start": alles Unbewertete - ein
    # schon gesehener Film ist die sicherste Frage, er bekommt einen Vorsprung.
    andere = _von_anderen_gesehen(user_id)
    offen = []
    for m in filme:
        w = ws.get(m.id)
        if m.id in ohne or m.id in ausgeblendet or (w and w.user_rating is not None):
            continue
        gesehen = bool(w and w.played)
        if modus == "kennst" and gesehen:
            continue
        # Die Community-Wertung zaehlt nur bis 8: darueber liegen vor allem
        # Titel mit wenigen Stimmen. Im Test war die erste Karte eine Doku
        # zu Ghost Rider (★9.2), die kaum jemand kennt.
        wert = (sig.wert(m.year, titel[m.id][1], min(m.community_rating or 6.0, 8.0))
                + _bekanntheit(m, andere.get(m.id, 0))
                + 0.15 * _streuung(user_id, m.id) + (0.5 if gesehen else 0.0))
        offen.append((wert, titel[m.id][1], _karte_film(m, w)))
    schon = Counter(titel[i][1][0] for i in ohne if i in titel and titel[i][1])
    karten = _auswaehlen(offen, n, schon)
    return {"modus": modus, "karten": karten, "rest": len(offen)}


# ---------------------------------------------------------------------------
# Antworten, Rueckgaengig, Entfernen
# ---------------------------------------------------------------------------

_merker: dict[str, tuple[int, float, dict]] = {}
_merker_sperre = threading.Lock()


def _merken(user_id: int, eintrag: dict) -> str:
    token = secrets.token_urlsafe(12)
    jetzt = time.monotonic()
    with _merker_sperre:
        for k in [k for k, (_u, t, _e) in _merker.items() if jetzt - t > _RUECKGAENGIG_S]:
            del _merker[k]
        eigene = sorted((t, k) for k, (u, t, _e) in _merker.items() if u == user_id)
        for _t, k in eigene[:max(0, len(eigene) - _RUECKGAENGIG_JE_KONTO + 1)]:
            del _merker[k]
        _merker[token] = (user_id, jetzt, eintrag)
    return token


def _nehmen(user_id: int, token: str) -> Optional[dict]:
    with _merker_sperre:
        treffer = _merker.get(token or "")
        if not treffer or treffer[0] != user_id or time.monotonic() - treffer[1] > _RUECKGAENGIG_S:
            return None
        del _merker[token]
        return treffer[2]


def _konto(user_id: int) -> User:
    with get_session() as s:
        u = s.get(User, user_id)
        if u is None:
            raise BewertenFehler("fehlt")
        s.expunge(u)
        return u


def _pruefen(user_id: int, typ: str, item_id: str):
    """Titel laden und Sichtbarkeit pruefen; (Titel, lokaler Stand)."""
    sicht = sichtbarkeit.laden(user_id)
    with get_session() as s:
        if typ == "movie":
            t = s.get(Movie, item_id)
            if not t or not sicht.film(item_id):
                raise BewertenFehler("fehlt")
            stand = s.get(WatchState, (user_id, item_id))
        elif typ == "series":
            t = s.get(Series, item_id)
            if not t or not sicht.serie(item_id):
                raise BewertenFehler("fehlt")
            stand = s.get(SeriesProgress, (user_id, item_id))
        else:
            raise BewertenFehler("fehlt")
        if stand is not None:
            s.expunge(stand)
        s.expunge(t)
    return t, stand


def _lokal_setzen(user_id: int, typ: str, item_id: str, **felder) -> None:
    with get_session() as s:
        if typ == "movie":
            zeile = s.get(WatchState, (user_id, item_id)) or WatchState(user_id=user_id, movie_id=item_id)
        else:
            zeile = s.get(SeriesProgress, (user_id, item_id)) or SeriesProgress(
                user_id=user_id, series_id=item_id, state="not_started")
        for k, v in felder.items():
            setattr(zeile, k, v)
        zeile.updated_at = datetime.utcnow()
        s.add(zeile)
        s.commit()


def _bewertung(u: User, typ: str, item_id: str, wert: Optional[float]) -> Optional[str]:
    """Lokal setzen und nach Jellyfin spiegeln. Rueckgabe: Warnung oder None.
    Wie beim Stern auf der Detailseite: scheitert Jellyfin, gilt der lokale
    Wert trotzdem, der naechtliche Abgleich zieht nach."""
    _lokal_setzen(u.id, typ, item_id, user_rating=wert)
    try:
        jellyfin.set_rating(u.jellyfin_user_id, item_id, wert)
        return None
    except Exception as e:
        log.warning("Bewertung nicht nach Jellyfin gespiegelt (%s): %s", item_id, e)
        return str(e)


def _favorit(u: User, typ: str, item_id: str, an: bool) -> Optional[str]:
    _lokal_setzen(u.id, typ, item_id, is_favorite=an)
    try:
        jellyfin.set_favorite(u.jellyfin_user_id, item_id, an)
        return None
    except Exception as e:
        log.warning("Favorit nicht nach Jellyfin gespiegelt (%s): %s", item_id, e)
        return str(e)


def _verwerfen(user_id: int) -> None:
    """Profil geaendert: Empfehlungen und vorberechnete Chat-Antworten weg.
    Der Film des Tages bleibt (wie beim Stern auf der Detailseite)."""
    try:
        from recommendations import invalidate_user_cache
        invalidate_user_cache(user_id, tagesauswahl=False)
    except Exception as e:
        log.warning("Empfehlungen von user=%s nicht verworfen: %s", user_id, e)
    try:
        from chat_engine import vorlauf_verwerfen
        vorlauf_verwerfen(user_id)
    except Exception as e:
        log.warning("Vorlauf von user=%s nicht verworfen: %s", user_id, e)


def altes_datum(jahr: Optional[int], jetzt: Optional[datetime] = None) -> datetime:
    """Datum fuer "irgendwann gesehen" (siehe GESEHEN_VOR_TAGEN)."""
    jetzt = (jetzt or datetime.utcnow()).replace(microsecond=0)
    t = jetzt - timedelta(days=GESEHEN_VOR_TAGEN)
    if jahr:
        try:
            t = max(t, datetime(int(jahr), 1, 1, 12))
        except (TypeError, ValueError):
            pass
    return min(t, jetzt)


def antworten(user_id: int, typ: str, item_id: str, antwort: str, gesehen: bool = False) -> dict:
    """Eine Antwort speichern. ``gesehen``: die Antwort heisst "kenne ich"
    (Stapel "Kennst du die?" und Quick Start) - ein ungesehener Film wird
    dann in Jellyfin als gesehen markiert. Bei Serien nie: das hiesse, jede
    Folge zu markieren."""
    if antwort not in ANTWORTEN:
        raise BewertenFehler("antwort")
    titel, stand = _pruefen(user_id, typ, item_id)
    u = _konto(user_id)
    wert = ANTWORTEN[antwort]
    vorher_wert = stand.user_rating if stand is not None else None
    vorher_fav = bool(stand and stand.is_favorite)
    warnungen = []
    markiert = None
    if typ == "movie" and gesehen and not (stand and stand.played):
        import gemeinsam_gesehen
        try:
            markiert = gemeinsam_gesehen._schreiben(u, item_id, altes_datum(titel.year))
        except LookupError:
            raise BewertenFehler("fehlt")
        except Exception as e:
            log.warning("Als gesehen markieren fehlgeschlagen (%s): %s", item_id, e)
            warnungen.append(str(e))
    w = _bewertung(u, typ, item_id, wert)
    if w:
        warnungen.append(w)
    fav = vorher_fav
    if antwort == "liebe_ich" and not vorher_fav:
        fav = True
    elif antwort == "nicht_meins" and vorher_fav:
        fav = False
    if fav != vorher_fav:
        w = _favorit(u, typ, item_id, fav)
        if w:
            warnungen.append(w)
    _verwerfen(user_id)
    token = _merken(user_id, {"typ": typ, "id": item_id, "wert": vorher_wert,
                              "fav": vorher_fav, "fav_geaendert": fav != vorher_fav,
                              "markiert": markiert})
    return {"token": token, "id": item_id, "typ": typ, "user_rating": wert, "favorite": fav,
            "als_gesehen_markiert": markiert is not None, "jellyfin_ok": not warnungen}


def rueckgaengig(user_id: int, token: str) -> dict:
    """Die Antwort hinter ``token`` zuruecknehmen: Wertung, Favorit und - wenn
    die Antwort den Film als gesehen markiert hat - auch das, sofern Jellyfin
    noch genau den geschriebenen Stand zeigt."""
    e = _nehmen(user_id, token)
    if e is None:
        raise BewertenFehler("abgelaufen")
    u = _konto(user_id)
    # Inzwischen verborgen: nichts mehr an diesem Titel schreiben (404).
    _pruefen(user_id, e["typ"], e["id"])
    gesehen_zurueck = None
    if e.get("markiert"):
        import gemeinsam_gesehen
        try:
            gesehen_zurueck = gemeinsam_gesehen._zuruecknehmen(u, e["id"], e["markiert"])
        except Exception as ex:
            log.warning("Gesehen nicht zurueckgenommen (%s): %s", e["id"], ex)
            gesehen_zurueck = False
    warnungen = [w for w in (_bewertung(u, e["typ"], e["id"], e["wert"]),
                             _favorit(u, e["typ"], e["id"], e["fav"]) if e.get("fav_geaendert") else None)
                 if w]
    _verwerfen(user_id)
    return {"ok": True, "id": e["id"], "typ": e["typ"], "user_rating": e["wert"], "favorite": e["fav"],
            "gesehen_zurueck": gesehen_zurueck, "jellyfin_ok": not warnungen}


def entfernen(user_id: int, typ: str, item_id: str) -> dict:
    """Die Wertung entfernen (der Favorit bleibt - er hat ein eigenes Herz)."""
    _pruefen(user_id, typ, item_id)
    u = _konto(user_id)
    w = _bewertung(u, typ, item_id, None)
    _verwerfen(user_id)
    return {"ok": True, "id": item_id, "typ": typ, "user_rating": None, "jellyfin_ok": w is None}


def wertung_setzen(user_id: int, typ: str, item_id: str, wert: Optional[float]) -> dict:
    """Sterne von der Detailseite (0-10, None = entfernen). Antwort in der
    Form des Film-Endpunkts /movies/{id}/rating."""
    _pruefen(user_id, typ, item_id)
    u = _konto(user_id)
    w = _bewertung(u, typ, item_id, wert)
    _verwerfen(user_id)
    return {"id": item_id, "typ": typ, "rating": wert,
            "jellyfin_synced": w is None, "jellyfin_warning": w}


def favorit(user_id: int, typ: str, item_id: str, an: bool) -> dict:
    _pruefen(user_id, typ, item_id)
    u = _konto(user_id)
    w = _favorit(u, typ, item_id, an)
    _verwerfen(user_id)
    return {"ok": True, "id": item_id, "typ": typ, "favorite": an, "jellyfin_ok": w is None}


# ---------------------------------------------------------------------------
# Meine Bewertungen, Quick Start
# ---------------------------------------------------------------------------

def meine(user_id: int) -> dict:
    """Alles Bewertete und alle Favoriten, die das Konto sehen darf - die
    juengste Aenderung zuerst."""
    sicht = sichtbarkeit.laden(user_id)
    out = []
    with get_session() as s:
        for w in s.exec(select(WatchState).where(WatchState.user_id == user_id)).all():
            if (w.user_rating is None and not w.is_favorite) or not sicht.film(w.movie_id):
                continue
            m = s.get(Movie, w.movie_id)
            if m:
                out.append((w.updated_at or datetime.min, _karte_film(m, w)))
        for p in s.exec(select(SeriesProgress).where(SeriesProgress.user_id == user_id)).all():
            if (getattr(p, "user_rating", None) is None and not p.is_favorite) or not sicht.serie(p.series_id):
                continue
            x = s.get(Series, p.series_id)
            if x:
                out.append((p.updated_at or datetime.min, _karte_serie(x, p)))
    out.sort(key=lambda t: t[0], reverse=True)
    return {"items": [k for _t, k in out]}


def schnellstart_vorschlagen(user_id: int) -> bool:
    """Neues Konto: weniger als SCHNELLSTART_BIS Signale (gesehen, bewertet,
    Favorit). Dann bietet die Startseite den Quick Start an."""
    # Kommt mit /auth/me bei jedem Laden: nur zaehlen, hoechstens bis zur Grenze.
    from sqlmodel import or_
    try:
        with get_session() as s:
            n = len(s.exec(select(WatchState.movie_id).where(
                WatchState.user_id == user_id,
                or_(WatchState.played == True, WatchState.is_favorite == True,  # noqa: E712
                    WatchState.user_rating != None))  # noqa: E711
                .limit(SCHNELLSTART_BIS)).all())
            if n >= SCHNELLSTART_BIS:
                return False
            n += len(s.exec(select(SeriesProgress.series_id).where(
                SeriesProgress.user_id == user_id,
                or_(SeriesProgress.state.in_(("completed", "watching")), SeriesProgress.is_favorite == True,  # noqa: E712
                    SeriesProgress.user_rating != None))  # noqa: E711
                .limit(SCHNELLSTART_BIS)).all())
        return n < SCHNELLSTART_BIS
    except Exception as e:
        log.warning("Quick Start nicht geprueft: %s", e)
        return False
