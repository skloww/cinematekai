"""Wiedergabelisten in Jellyfin ("Listen in Jellyfin", Seite "Mein Konto").

Wer es einschaltet, bekommt im eigenen Jellyfin-Konto private Listen, die
CinematekAI aktuell haelt - so stehen die Vorschlaege auf dem Fernseher in
jeder Jellyfin-App bereit:

  fuer_dich   "CinematekAI · Für dich"    Film des Tages und die uebrigen
                                          Vorschlaege des Tages
  merkliste   "CinematekAI · Merkliste"   die Filme der Merkliste, zuletzt
                                          gemerkte zuerst
  gemeinsam   "CinematekAI · Gemeinsam"   nur per Knopf bei "Gemeinsam
                                          schauen": die gerade gezeigten Filme

Nur Filme: eine Serie in einer Jellyfin-Liste wird dort zu allen ihren
Folgen. Nur Titel, die die Person sehen darf (sichtbarkeit.py), jeder einmal.
Die Listen gehoeren CinematekAI: was jemand in Jellyfin daran aendert,
ueberschreibt der naechste Abgleich.

Wie geschrieben wird - gemessen an Jellyfin 12.4 (09.12.2026, an einem
abgeschotteten Test-Server mit demselben Image wie die NAS), alles mit dem
API-Schluessel des Backends:
  * Anlegen: ``POST /Playlists`` mit Name, Ids, UserId, MediaType "Video",
    IsPublic false. Fuer ein anderes Konto erlaubt; andere Konten sehen die
    Liste nicht.
  * Inhalt ersetzen: ``POST /Playlists/{id}`` (Liste aendern) lehnt Jellyfin
    mit dem Schluessel ab (400) - die Route sucht die Liste im Namen des
    anfragenden Kontos, und ein Schluessel hat keins. Deshalb: Eintraege lesen
    (``GET /Playlists/{id}/Items?userId=``), alle auf einmal entfernen
    (``DELETE /Playlists/{id}/Items?entryIds=a,b``) und neu hinzufuegen
    (``POST /Playlists/{id}/Items?ids=&userId=``). Die Reihenfolge bleibt.
  * Umbenennen geht aus demselben Grund nicht. Bei einem neuen Namen (die
    Person hat die Sprache gewechselt) wird die Liste geloescht und neu
    angelegt.
  * Loeschen: ``DELETE /Items/{id}``. Diese Route loescht in Jellyfin JEDES
    Element samt Dateien. Sie wird deshalb nur fuer eine ID aufgerufen, die
    CinematekAI selbst angelegt hat (Tabelle ``jellyfinliste``) UND die
    Jellyfin im Konto der Person als Typ "Playlist" meldet (``_loeschen``).
  * Hat die Person eine Liste in Jellyfin geloescht, antwortet das Lesen mit
    404; solange die Einstellung an ist, wird sie neu angelegt.

Geschrieben wird nur, wenn sich der Inhalt geaendert hat. Nach einer
Aenderung in CinematekAI (Merkliste, neuer Film des Tages) vergleicht
``spaeter`` zuerst nur lokal; der Nachtlauf (``alle_abgleichen``) liest
zusaetzlich nach, was in Jellyfin wirklich steht.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Iterable, Optional

import httpx
from sqlmodel import delete, select

import jellyfin
import sichtbarkeit
import texte
from database import JellyfinListe, Movie, PersonEinstellung, User, Watchlist, get_session

log = logging.getLogger("cinematekai.wiedergabelisten")

ARTEN = ("fuer_dich", "merkliste", "gemeinsam")
# Haelt der Abgleich selbst aktuell. "gemeinsam" entsteht nur per Knopf und
# wird danach nur noch gepflegt (Name, nicht mehr sichtbare Titel).
AUTOMATISCH = ("fuer_dich", "merkliste")
HOECHSTENS = {"fuer_dich": 12, "merkliste": 100, "gemeinsam": 20}
# IDs je Anfrage beim Hinzufuegen: 50 IDs sind gut 1,6 kB in der Adresse.
PAKET = 50

NAMEN = {
    "de": {"fuer_dich": "CinematekAI · Für dich", "merkliste": "CinematekAI · Merkliste",
           "gemeinsam": "CinematekAI · Gemeinsam"},
    "en": {"fuer_dich": "CinematekAI · For you", "merkliste": "CinematekAI · Watchlist",
           "gemeinsam": "CinematekAI · Together"},
}


class ListenFehler(RuntimeError):
    """Jellyfin hat unerwartet geantwortet (keine ID beim Anlegen)."""


class NichtEingeschaltet(RuntimeError):
    """Die Person hat "Listen in Jellyfin" nicht eingeschaltet."""


# Fehler, bei denen ein Abgleich still scheitert (Log) und spaeter erneut
# versucht wird - Jellyfin nicht erreichbar, nicht eingerichtet, Unerwartetes.
_JF_FEHLER = (httpx.HTTPError, ListenFehler, jellyfin.NichtEingerichtet)


def _norm(item_id) -> str:
    return str(item_id or "").replace("-", "").lower()


# ---------------------------------------------------------------------------
# Jellyfin
# ---------------------------------------------------------------------------

def _client() -> httpx.Client:
    return httpx.Client(timeout=20.0, headers=jellyfin._headers())


def _listen_url(pid: str, rest: str = "") -> str:
    return f"{jellyfin._url()}/Playlists/{jellyfin._id_pfad(pid)}{rest}"


def _eintraege(c: httpx.Client, pid: str, jf_uid: str) -> Optional[list[tuple[str, str]]]:
    """[(Film-ID, Eintrags-ID)] in Reihenfolge - oder None, wenn es die
    Liste nicht (mehr) gibt."""
    r = c.get(_listen_url(pid, "/Items"),
              params={"userId": jf_uid, "enableImages": "false", "enableUserData": "false"})
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return [(_norm(x.get("Id")), str(x.get("PlaylistItemId") or ""))
            for x in (r.json() or {}).get("Items") or []]


def _anlegen(c: httpx.Client, name: str, ids: list[str], jf_uid: str) -> str:
    r = c.post(f"{jellyfin._url()}/Playlists",
               json={"Name": name, "Ids": ids, "UserId": jf_uid, "MediaType": "Video",
                     "IsPublic": False})
    r.raise_for_status()
    pid = (r.json() or {}).get("Id") if r.content else None
    if not jellyfin.ist_item_id(pid):
        raise ListenFehler("Jellyfin hat beim Anlegen keine Listen-ID genannt")
    return _norm(pid)


def _ersetzen(c: httpx.Client, pid: str, jf_uid: str, alt: list[tuple[str, str]],
              ids: list[str]) -> None:
    eintraege = [e for _, e in alt if e]
    if eintraege:
        r = c.delete(_listen_url(pid, "/Items"), params={"entryIds": ",".join(eintraege)})
        r.raise_for_status()
    for i in range(0, len(ids), PAKET):
        r = c.post(_listen_url(pid, "/Items"),
                   params={"ids": ",".join(ids[i:i + PAKET]), "userId": jf_uid})
        r.raise_for_status()


def _ist_eigene_liste(c: httpx.Client, pid: str, jf_uid: str) -> bool:
    """Meldet Jellyfin unter dieser ID im Konto der Person eine
    Wiedergabeliste? Die Sicherung vor jedem Loeschen."""
    r = c.get(jellyfin._items_url(), params={"userId": jf_uid, "Ids": pid, "EnableImages": "false"})
    if r.status_code in (400, 404):
        return False
    r.raise_for_status()
    return any(_norm(x.get("Id")) == _norm(pid) and x.get("Type") == "Playlist"
               for x in (r.json() or {}).get("Items") or [])


def _loeschen(c: httpx.Client, pid: str, jf_uid: str) -> None:
    """Eine von CinematekAI angelegte Liste loeschen - nur, wenn Jellyfin sie
    als Wiedergabeliste der Person meldet. Ist sie schon weg (oder waere es
    etwas anderes), passiert nichts."""
    if not jellyfin.ist_item_id(pid) or not _ist_eigene_liste(c, pid, jf_uid):
        return
    r = c.delete(f"{jellyfin._url()}/Items/{jellyfin._id_pfad(pid)}")
    if r.status_code != 404:
        r.raise_for_status()


# ---------------------------------------------------------------------------
# Was in eine Liste gehoert
# ---------------------------------------------------------------------------

def _kandidaten(user_id: int, art: str, zeile: Optional[JellyfinListe], sprache: str) -> list[str]:
    if art == "fuer_dich":
        import recommendations as R
        # Die juengste Tagesauswahl, auch eine von gestern: lieber die als
        # eine leere Liste, falls der Nachtlauf noch nicht durch ist.
        p = R._latest_stale_daily(user_id, sprache) or {}
        ids = [(p.get("film_of_day") or {}).get("movie_id")]
        for feld in ("thematic", "exploration"):
            ids += [x.get("movie_id") for x in p.get(feld) or [] if isinstance(x, dict)]
        weg = R.dismissed_ids(user_id)
        return [i for i in ids if i and i not in weg]
    if art == "merkliste":
        with get_session() as s:
            zeilen = s.exec(select(Watchlist).where(Watchlist.user_id == user_id,
                                                    Watchlist.media_type == "movie")).all()
        zeilen = sorted(zeilen, key=lambda z: z.added_at or datetime.min, reverse=True)
        return [z.item_id for z in zeilen]
    return [i for i in (zeile.inhalt.split(",") if zeile and zeile.inhalt else []) if i]


def _bereinigen(ids: Iterable[str], sicht, art: str) -> list[str]:
    """Nur Filme der Bibliothek, die die Person sehen darf, jeder einmal, in
    der gegebenen Reihenfolge, hoechstens HOECHSTENS[art]."""
    ids = [_norm(i) for i in ids if jellyfin.ist_item_id(i)]
    if not ids:
        return []
    with get_session() as s:
        filme = {_norm(m) for m in s.exec(select(Movie.id).where(Movie.id.in_(ids))).all()}
    out: list[str] = []
    for i in ids:
        if i in filme and sicht.film(i) and i not in out:
            out.append(i)
    return out[:HOECHSTENS[art]]


# ---------------------------------------------------------------------------
# Abgleich
# ---------------------------------------------------------------------------

_sperren: dict[int, threading.Lock] = {}
_sperren_lock = threading.Lock()


def _sperre(user_id: int) -> threading.Lock:
    """Eine Sperre je Person: Einschalten, Ausschalten, Knopf und
    Hintergrund-Abgleich laufen nie gleichzeitig (sonst entstuende eine
    Liste, nachdem das Ausschalten sie schon entfernt hat)."""
    with _sperren_lock:
        return _sperren.setdefault(user_id, threading.Lock())


def ist_an(user_id: int) -> bool:
    with get_session() as s:
        e = s.get(PersonEinstellung, user_id)
        return bool(e and e.jellyfin_listen)


def _laden(user_id: int) -> tuple[Optional[User], bool, dict[str, JellyfinListe]]:
    with get_session() as s:
        user = s.get(User, user_id)
        e = s.get(PersonEinstellung, user_id)
        zeilen = {z.art: z for z in s.exec(select(JellyfinListe)
                                           .where(JellyfinListe.user_id == user_id)).all()}
        if user is not None:
            s.expunge(user)
        for z in zeilen.values():
            s.expunge(z)
    return user, bool(e and e.jellyfin_listen), zeilen


def _merken(user_id: int, art: str, pid: str, name: str, ids: list[str]) -> None:
    with get_session() as s:
        z = s.get(JellyfinListe, (user_id, art)) or JellyfinListe(user_id=user_id, art=art)
        z.playlist_id, z.name, z.inhalt = pid, name, ",".join(ids)
        z.geaendert_am = datetime.utcnow()
        s.add(z)
        s.commit()


def _schon_so(zeile: Optional[JellyfinListe], name: str, soll: list[str]) -> bool:
    """Steht laut dem gemerkten Stand schon genau das in Jellyfin?"""
    return bool(zeile and zeile.playlist_id and zeile.name == name
                and zeile.inhalt == ",".join(soll))


def _eine(c: httpx.Client, user: User, art: str, zeile: Optional[JellyfinListe],
          name: str, soll: list[str]) -> str:
    """Eine Liste auf ``soll`` bringen; liest dazu nach, was in Jellyfin steht."""
    pid = zeile.playlist_id if zeile else ""
    jf = user.jellyfin_user_id
    if pid and zeile.name != name:
        _loeschen(c, pid, jf)
        pid = ""
    alt = _eintraege(c, pid, jf) if pid else None
    if alt is None:
        pid = _anlegen(c, name, soll, jf)
        status = "neu"
    elif [i for i, _ in alt] != soll:
        _ersetzen(c, pid, jf, alt, soll)
        status = "geaendert"
    else:
        status = "aktuell"
    _merken(user.id, art, pid, name, soll)
    return status


def abgleichen(user_id: int, arten: Optional[Iterable[str]] = None,
               nachlesen: bool = True) -> dict:
    """Die Listen der Person in Jellyfin auf den Stand bringen.

    Gibt {art: "neu" | "geaendert" | "aktuell" | "fehler"} zurueck; leer,
    wenn die Einstellung aus ist oder es das Konto nicht gibt, und
    {"ausstehend": True}, solange die Rechte der Person noch nicht abgeglichen
    sind (dann ist unklar, was sie sehen darf - lieber nichts schreiben)."""
    with _sperre(user_id):
        user, an, zeilen = _laden(user_id)
        if user is None or not an:
            return {}
        sicht = sichtbarkeit.laden(user_id)
        if sicht.ausstehend:
            return {"ausstehend": True}
        sprache = texte.fuer_nutzer(user)
        gewuenscht = list(arten) if arten is not None else list(ARTEN)
        auswahl = [a for a in gewuenscht if a in AUTOMATISCH or a in zeilen]
        ziele = {a: (NAMEN[sprache][a],
                     _bereinigen(_kandidaten(user_id, a, zeilen.get(a), sprache), sicht, a))
                 for a in auswahl}
        erg: dict = {}
        # Die Verbindung erst, wenn wirklich etwas zu tun ist: stimmt beim
        # Abgleich ohne Nachlesen der gemerkte Stand, wird Jellyfin gar nicht
        # gefragt.
        c: Optional[httpx.Client] = None
        try:
            for a in auswahl:
                name, soll = ziele[a]
                if not nachlesen and _schon_so(zeilen.get(a), name, soll):
                    erg[a] = "aktuell"
                    continue
                try:
                    if c is None:
                        c = _client()
                    erg[a] = _eine(c, user, a, zeilen.get(a), name, soll)
                except _JF_FEHLER as ex:
                    log.warning("Listen in Jellyfin: %s fuer user=%s nicht abgeglichen: %s",
                                a, user_id, ex)
                    erg[a] = "fehler"
        finally:
            if c is not None:
                c.close()
        return erg


def gemeinsam_uebernehmen(user_id: int, ids: Iterable[str]) -> dict:
    """Knopf bei "Gemeinsam schauen": die gezeigten Filme als Liste
    "CinematekAI · Gemeinsam" in das Jellyfin-Konto der Person, die klickt.
    Nur, was sie selbst sehen darf. Wirft NichtEingeschaltet, wenn
    "Listen in Jellyfin" aus ist, und die Fehler aus _JF_FEHLER, wenn
    Jellyfin nicht mitspielt."""
    with _sperre(user_id):
        user, an, zeilen = _laden(user_id)
        if user is None or not an:
            raise NichtEingeschaltet()
        sicht = sichtbarkeit.laden(user_id)
        soll = [] if sicht.ausstehend else _bereinigen(ids, sicht, "gemeinsam")
        name = NAMEN[texte.fuer_nutzer(user)]["gemeinsam"]
        with _client() as c:
            status = _eine(c, user, "gemeinsam", zeilen.get("gemeinsam"), name, soll)
        return {"status": status, "name": name, "anzahl": len(soll)}


def entfernen(user_id: int) -> dict:
    """Alle Listen der Person in Jellyfin loeschen (nur eigene, siehe
    _loeschen) und vergessen. Was Jellyfin gerade nicht loeschen kann, bleibt
    gemerkt; der Nachtlauf versucht es erneut, solange die Einstellung aus
    ist. Gibt {"entfernt": n, "offen": m} zurueck."""
    with _sperre(user_id):
        user, _an, zeilen = _laden(user_id)
        weg = offen = 0
        if not zeilen:
            return {"entfernt": 0, "offen": 0}
        if user is None:
            # Ohne Konto keine Jellyfin-ID fuer die Pruefung - nichts loeschen.
            offen = len(zeilen)
            return {"entfernt": 0, "offen": offen}
        try:
            c = _client()
        except jellyfin.NichtEingerichtet:
            return {"entfernt": 0, "offen": len(zeilen)}
        with c:
            for art, z in zeilen.items():
                try:
                    _loeschen(c, z.playlist_id, user.jellyfin_user_id)
                except _JF_FEHLER as ex:
                    log.warning("Listen in Jellyfin: %s von user=%s nicht entfernt: %s", art, user_id, ex)
                    offen += 1
                    continue
                with get_session() as s:
                    s.exec(delete(JellyfinListe).where(JellyfinListe.user_id == user_id,
                                                       JellyfinListe.art == art))
                    s.commit()
                weg += 1
        return {"entfernt": weg, "offen": offen}


def uebersicht(user_id: int) -> list[dict]:
    """Fuer "Mein Konto": welche Listen es gibt und wie viele Filme darin
    stehen (Stand des letzten Abgleichs)."""
    with get_session() as s:
        zeilen = s.exec(select(JellyfinListe).where(JellyfinListe.user_id == user_id)).all()
    reihenfolge = {a: i for i, a in enumerate(ARTEN)}
    return [{"art": z.art, "name": z.name, "anzahl": len([i for i in z.inhalt.split(",") if i]),
             "geaendert_am": z.geaendert_am.isoformat() + "Z" if z.geaendert_am else None}
            for z in sorted(zeilen, key=lambda z: reihenfolge.get(z.art, 9))]


# ---------------------------------------------------------------------------
# Ausloeser
# ---------------------------------------------------------------------------

_wartend: set[tuple[int, tuple[str, ...]]] = set()
_wartend_lock = threading.Lock()


def spaeter(user_id: int, *arten: str) -> None:
    """Nach einer Aenderung in CinematekAI im Hintergrund abgleichen - nur,
    wenn die Person es eingeschaltet hat. Vergleicht zuerst mit dem
    gemerkten Stand; Jellyfin wird nur gefragt, wenn sich etwas geaendert
    hat. Mehrfache Ausloeser fuer dieselben Listen laufen nur einmal."""
    try:
        if not ist_an(user_id):
            return
    except Exception:
        return
    schluessel = (user_id, tuple(arten))
    with _wartend_lock:
        if schluessel in _wartend:
            return
        _wartend.add(schluessel)

    def lauf():
        try:
            abgleichen(user_id, arten or None, nachlesen=False)
        except Exception as e:
            log.warning("Listen in Jellyfin: Abgleich fuer user=%s fehlgeschlagen: %s", user_id, e)
        finally:
            with _wartend_lock:
                _wartend.discard(schluessel)

    threading.Thread(target=lauf, daemon=True, name=f"jellyfin-listen-{user_id}").start()


def alle_abgleichen() -> dict:
    """Nachtlauf: alle Personen mit eingeschalteter Einstellung abgleichen
    (mit Nachlesen in Jellyfin) und Listen von Personen, die ausgeschaltet
    haben, erneut zu entfernen versuchen. Ergebnis fuer die Job-Uebersicht:
    {"ok", "total", "failed", "entfernt"}."""
    with get_session() as s:
        an = list(s.exec(select(PersonEinstellung.user_id)
                         .where(PersonEinstellung.jellyfin_listen == True)).all())  # noqa: E712
        mit_listen = set(s.exec(select(JellyfinListe.user_id).distinct()).all())
    ok = failed = 0
    for uid in an:
        erg = abgleichen(uid)
        if any(v == "fehler" for v in erg.values()):
            failed += 1
        else:
            ok += 1
    entfernt = 0
    for uid in sorted(mit_listen - set(an)):
        entfernt += entfernen(uid)["entfernt"]
    return {"ok": ok, "total": len(an), "failed": failed, "entfernt": entfernt}
