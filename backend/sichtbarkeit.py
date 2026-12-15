"""CinematekAI — was jedes Jellyfin-Konto sehen darf.

Der Katalog (Movie, Series, Episode) stammt aus EINEM Konto, dem
Bibliothekskonto aus den Einstellungen (meist ein Admin). Ohne weitere
Pruefung bekaeme deshalb jede Person alles gezeigt, empfohlen und in den
Chat gelegt - auch Titel, die Jellyfin ihrem eigenen Konto sperrt:
Bibliotheken ohne Freigabe, Titel ueber der Altersgrenze (MaxParentalRating),
gesperrte Tags.

Jellyfin wendet genau diese Rechte selbst an, wenn man /Items mit
?userId=<konto> abfragt. Der Sync tut das ohnehin fuer jede Person:
sync_watch_state fragt alle Filme des Kontos ab (gesehene wie ungesehene),
sync_series_progress alle Serien. Die IDs aus diesen Antworten sind die
verlaesslichste Quelle und landen hier als "sichtbare Menge" je Person und
Typ (Tabellen SichtbarerTitel / SichtbarkeitStand).

Regeln:
  * Ohne gespeicherte Menge ist fuer diese Person alles dieses Typs
    verborgen. Bis 1.2.0 galt dann gar kein Filter: scheiterte bei der ersten
    Anmeldung der Abgleich mit Jellyfin, sah ein neues Konto bis zum naechsten
    gelungenen Sync auch gesperrte Titel (Daten, Poster, Empfehlungen;
    abspielen liess Jellyfin sie nie). Jetzt steht die Seite bis dahin leer
    mit einem Hinweis, und der Abgleich wird nachgeholt (main.py,
    ``abgleich_ausstehend``). Lieber kurz nichts als kurz zu viel.
  * Filme und Serien getrennt: ist nur eine der beiden Mengen gespeichert
    (etwa weil der Serien-Sync scheiterte), sind nur die Titel des anderen
    Typs verborgen.
  * Folgen gelten als sichtbar, wenn ihre Serie sichtbar ist. Eigene
    Freigaben einzelner Folgen kennt CinematekAI nicht.
  * Was bei gespeicherter Menge NICHT darin steht, ist verborgen - auch ein
    Titel, der erst nach dem letzten Abgleich in den Katalog kam. Lieber ein
    neuer Titel kurz unsichtbar als ein gesperrter kurz sichtbar. Damit neue
    Titel nicht fuer alle bis zum naechsten Login verborgen bleiben, frischt
    der Bibliotheks-Sync die Mengen aller Personen gleich mit auf
    (auffrischen).

Laden: ``laden()`` kostet zwei kleine Abfragen. Damit eine Anfrage, die durch
mehrere Module laeuft (Profil, Kandidaten, Kurator, Chat-Prompt), die Menge
trotzdem nur einmal holt, halten ``fuer_aufruf`` bzw. ``mit_sicht`` die Sicht
fuer die Dauer eines Aufrufs fest; ``laden()`` gibt innerhalb davon dieselbe
zurueck. Ausserhalb eines solchen Rahmens laedt jeder Aufruf frisch - das ist
nur langsamer, nie falsch.
"""
from __future__ import annotations

import functools
import logging
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from typing import Iterable, Optional

from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError
from sqlmodel import select, delete, or_

from database import (get_session, Movie, Series, Episode, User, ChatMessage, ChatPreload,
                      RecommendationCache, SichtbarerTitel, SichtbarkeitStand)

log = logging.getLogger("cinematekai.sichtbarkeit")

FILM = "movie"
SERIE = "series"
_TYPEN = (FILM, SERIE)
# Jellyfin-Typnamen fuer die Abfrage beim Auffrischen.
_JELLYFIN_TYP = {FILM: "Movie", SERIE: "Series"}

# SQLite begrenzt die Zahl der Platzhalter je Anweisung (aeltere Versionen auf
# 999). Geloescht wird deshalb in Stuecken, sonst scheitert der Abgleich genau
# dann, wenn einem Konto auf einen Schlag viele Titel entzogen werden.
_STUECK = 500


def _kanonisch(item_id) -> str:
    """Jellyfin schreibt IDs als 32 Hexzeichen klein ohne Bindestriche; der
    Bild-Proxy nimmt auch die GUID-Form mit Bindestrichen an. Fuer den
    Vergleich mit der gespeicherten Menge muessen beide gleich aussehen,
    sonst liesse sich ein gesperrtes Poster ueber die andere Schreibweise
    abrufen (bzw. ein erlaubtes nicht)."""
    return str(item_id or "").replace("-", "").lower()


class Sicht:
    """Die sichtbaren Titel EINER Person, einmal je Anfrage geladen.

    ``filme`` / ``serien``: Menge der erlaubten IDs, oder ``None`` = kein
    Filter. ``None`` gibt es nur ohne Person (``ohne_filter``); fuer ein
    Konto ohne gespeicherte Menge ist sie leer, es sieht also nichts
    (``fehlt`` nennt dann die Typen, deren Abgleich aussteht). ``aktiv`` ist
    falsch, wenn gar kein Filter greift - dann geben alle Methoden alles frei
    und ``verborgen()`` ist leer.
    """

    __slots__ = ("user_id", "filme", "serien", "fehlt", "geladen_um", "_verborgen")

    def __init__(self, user_id: Optional[int],
                 filme: Optional[frozenset] = None,
                 serien: Optional[frozenset] = None,
                 fehlt: frozenset = frozenset(),
                 geladen_um: Optional[datetime] = None):
        self.user_id = user_id
        self.filme = filme
        self.serien = serien
        self.fehlt = fehlt
        # Wann die Mengen gelesen wurden: so alt ist, was eine Berechnung mit
        # dieser Sicht weiss (berechnungsbeginn).
        self.geladen_um = geladen_um or datetime.utcnow()
        # (Filme, Serien, Folgen), die verborgen sind - erst bei Bedarf berechnet.
        self._verborgen: Optional[tuple[frozenset, frozenset, frozenset]] = None

    @property
    def aktiv(self) -> bool:
        return self.filme is not None or self.serien is not None

    @property
    def ausstehend(self) -> bool:
        """Fehlt fuer mindestens einen Typ der Abgleich mit Jellyfin? Dann
        ist dieser Typ ganz verborgen, und was jetzt berechnet wird, gehoert
        nicht in einen Zwischenspeicher."""
        return bool(self.fehlt)

    def film(self, movie_id) -> bool:
        return self.filme is None or movie_id in self.filme

    def serie(self, series_id) -> bool:
        return self.serien is None or series_id in self.serien

    def eintrag(self, it: dict) -> bool:
        """Fuer die angereicherten Treffer aus recommendations._hydrate und
        alles, was daraus im Zwischenspeicher gelandet ist. Ohne
        ``media_type`` (Rangliste des Kurators) ist es ein Film."""
        if not isinstance(it, dict):
            return False
        mid = it.get("movie_id") or it.get("id")
        art = it.get("media_type")
        if art == "episode":
            return self.serie(it.get("series_id"))
        if art == SERIE:
            return self.serie(mid)
        return self.film(mid)

    def filtern(self, items: Iterable[dict]) -> list[dict]:
        items = list(items or [])
        if not self.aktiv:
            return items
        return [it for it in items if self.eintrag(it)]

    def sql(self, spalte, media_type: str):
        """SQL-Bedingung "ID ist fuer diese Person sichtbar" fuer eine
        Abfrage auf Movie bzw. Series - oder ``None``, wenn nichts zu filtern
        ist. Als Unterabfrage statt einer ID-Liste, damit die seitenweise
        Abfrage (limit/offset) und die Trefferzahl stimmen.

        ``None`` auch dann, wenn zwar eine Menge gespeichert, aber kein Titel
        dieses Typs verborgen ist (ein Konto, das alles sieht). Die Abfrage
        bleibt dann Zeichen fuer Zeichen die bisherige - mit der Unterabfrage
        koennte SQLite einen anderen Weg waehlen und gleichrangige Zeilen
        (gleiches Jahr, gleiche Zahl) in anderer Reihenfolge liefern.
        """
        menge = self.filme if media_type == FILM else self.serien
        if menge is None:
            return None
        filme, serien, _ = self._berechnet()
        if not (filme if media_type == FILM else serien):
            return None
        return spalte.in_(self._unterabfrage(media_type))

    def verborgen(self, folgen: bool = False) -> frozenset:
        """IDs aus dem Katalog, die diese Person NICHT sehen darf.

        Fuer die Vektorsuche (embeddings.search_by_text, ``exclude_ids``): sie
        vergroessert ihr Fenster um genau so viele Treffer, wie sie
        ueberspringt. Eine Suche liefert dadurch fuer ein eingeschraenktes
        Konto genauso viele Treffer wie vorher - als gaebe es die gesperrten
        Titel gar nicht. ``folgen=True`` nimmt die Folgen verborgener Serien
        dazu (nur fuer Suchen, die Folgen liefern koennen).

        Einmal je Objekt berechnet; ohne Filter sofort leer, ohne Abfrage.
        """
        if not self.aktiv:
            return frozenset()
        filme, serien, folgen_weg = self._berechnet()
        return filme | serien | folgen_weg if folgen else filme | serien

    def _berechnet(self) -> tuple[frozenset, frozenset, frozenset]:
        if self._verborgen is None:
            filme: set[str] = set()
            serien: set[str] = set()
            eps: set[str] = set()
            with get_session() as s:
                if self.filme is not None:
                    filme = set(s.exec(select(Movie.id).where(
                        Movie.id.not_in(self._unterabfrage(FILM)))).all())
                if self.serien is not None:
                    serien = set(s.exec(select(Series.id).where(
                        Series.id.not_in(self._unterabfrage(SERIE)))).all())
                    eps = set(s.exec(select(Episode.id).where(
                        Episode.series_id.not_in(self._unterabfrage(SERIE)))).all())
            self._verborgen = (frozenset(filme), frozenset(serien), frozenset(eps))
        return self._verborgen

    def _unterabfrage(self, media_type: str):
        return select(SichtbarerTitel.item_id).where(
            SichtbarerTitel.user_id == self.user_id,
            SichtbarerTitel.media_type == media_type)


def ohne_filter() -> Sicht:
    """Sicht ohne Einschraenkung - fuer Aufrufer ohne Person (Entwickler-
    skripte) oder dort, wo bewusst nicht gefiltert wird."""
    return Sicht(None)


# Die im laufenden Aufruf festgehaltene Sicht (siehe fuer_aufruf). Eine
# ContextVar statt eines Parameters, der durch jede Funktion gereicht wird:
# die Sicht wird in user_profile, curator und chat_engine gebraucht, deren
# Signaturen sonst alle mitwachsen muessten. Ein neuer Faden (Kurator im
# Hintergrund, Chat) erbt sie nicht und laedt selbst - so kann eine alte Sicht
# nie in eine spaetere Arbeit hineinwirken.
_im_aufruf: ContextVar[Optional[Sicht]] = ContextVar("cinematekai_sicht", default=None)


def laden(user_id: Optional[int]) -> Sicht:
    """Die Sicht einer Person: zwei kleine Abfragen, danach nur noch Mengen
    im Speicher. Innerhalb von ``fuer_aufruf`` fuer dieselbe Person ohne
    Abfrage die dort geladene."""
    if user_id is None:
        return ohne_filter()
    vorhanden = _im_aufruf.get()
    if vorhanden is not None and vorhanden.user_id == user_id:
        return vorhanden
    return _aus_db(user_id)


@contextmanager
def fuer_aufruf(user_id: Optional[int]):
    """Sicht einer Person fuer die Dauer eines Aufrufs festhalten.

    Nur um lesende Arbeit legen (Empfehlungen, Chat-Prompt, Detailseite):
    ein Sync innerhalb des Rahmens schriebe eine neue Menge, die der Rahmen
    nicht mehr saehe. Verschachtelt fuer dieselbe Person wird die aeussere
    weiterverwendet.
    """
    vorhanden = _im_aufruf.get()
    if user_id is None or (vorhanden is not None and vorhanden.user_id == user_id):
        yield laden(user_id)
        return
    sicht = _aus_db(user_id)
    token = _im_aufruf.set(sicht)
    try:
        yield sicht
    finally:
        _im_aufruf.reset(token)


def mit_sicht(fn):
    """Decorator fuer Einstiegsfunktionen, deren erstes Argument die
    Nutzer-ID ist (daily_for, by_mood, Chat-Prompt ...): alles darunter
    bekommt per ``laden()`` dieselbe Sicht, ohne erneute Abfrage."""
    @functools.wraps(fn)
    def huelle(user_id, *args, **kwargs):
        with fuer_aufruf(user_id):
            return fn(user_id, *args, **kwargs)
    return huelle


def _aus_db(user_id: int) -> Sicht:
    geladen_um = datetime.utcnow()      # vor dem Lesen, siehe berechnungsbeginn
    with get_session() as s:
        typen = {st.media_type for st in s.exec(
            select(SichtbarkeitStand).where(SichtbarkeitStand.user_id == user_id)).all()}
        zeilen = s.exec(
            select(SichtbarerTitel.item_id, SichtbarerTitel.media_type)
            .where(SichtbarerTitel.user_id == user_id)).all() if typen else []
    # Ohne Stand eine leere Menge statt None: verborgen, nicht ungefiltert.
    filme = frozenset(i for i, t in zeilen if t == FILM) if FILM in typen else frozenset()
    serien = frozenset(i for i, t in zeilen if t == SERIE) if SERIE in typen else frozenset()
    return Sicht(user_id, filme, serien, frozenset(t for t in _TYPEN if t not in typen), geladen_um)


def ausstehend(user_id: int) -> frozenset:
    """Typen ("movie", "series"), fuer die bei dieser Person noch kein
    Abgleich gespeichert ist - eine kleine Abfrage, fuer /auth/me, den
    Vorlauf und den Chat."""
    with get_session() as s:
        typen = set(s.exec(select(SichtbarkeitStand.media_type)
                           .where(SichtbarkeitStand.user_id == user_id)).all())
    return frozenset(t for t in _TYPEN if t not in typen)


def verborgene_namen(user_id: int) -> set[str]:
    """Namen der Filme und Serien des Katalogs, die die Person nicht sehen
    darf. Fuer Texte, die Titel aus ihrer Historie nur beim Namen fuehren
    ("Fans von ..." aus den TMDB-Empfehlungen): ein Titel, dessen Freigabe
    entzogen wurde, soll dort nicht mehr auftauchen. Ein gleichnamiger
    sichtbarer Titel faellt dabei mit heraus - lieber einmal zu vorsichtig."""
    verborgen = laden(user_id).verborgen()
    if not verborgen:
        return set()
    with get_session() as s:
        return ({n for i, n in s.exec(select(Movie.id, Movie.name)).all() if i in verborgen}
                | {n for i, n in s.exec(select(Series.id, Series.name)).all() if i in verborgen})


def nichts_abgeglichen(user_id: int) -> bool:
    """Fehlt der Abgleich fuer Filme UND Serien? Dann kennt die Person keinen
    einzigen Titel (Chat). Fehlt nur einer, ist nur dieser Typ verborgen."""
    return ausstehend(user_id) == frozenset(_TYPEN)


def abgleichen(user_id: int, media_type: str) -> dict:
    """Nur die sichtbare Menge EINES Typs einer Person neu von Jellyfin holen -
    die leichte Abfrage des Auffrischens (nur IDs), ohne Sehstand und
    Serienfortschritt. Rueckfall, wenn der volle Sync beim Nachholen scheitert
    (der Serien-Sync fragt Folgenzahlen mit ab und laeuft bei grossen
    Bibliotheken eher in eine Zeitueberschreitung). Wirft bei Fehlern."""
    from jellyfin import fetch_sichtbare_ids
    with get_session() as s:
        u = s.get(User, user_id)
        jf_id = u.jellyfin_user_id if u else None
    if not jf_id:
        return {"sichtbar": 0, "neu": 0, "weg": 0, "neu_verborgen": 0}
    return speichern(user_id, media_type, fetch_sichtbare_ids(jf_id, _JELLYFIN_TYP[media_type]))


def darf_sehen(user_id: int, item_id: str) -> bool:
    """Darf die Person diesen einen Titel sehen? Fuer Detailseiten, Bild-Proxy
    und Trailer.

    Gezielte Abfragen ueber den Primaerschluessel statt laden(): der
    Bild-Proxy laeuft fuer jedes Poster einer Liste einmal, die ganze Menge
    je Bild zu laden waere reine Verschwendung.

    Sichtbar ist nur, was in der gespeicherten Menge steht, und eine Folge,
    deren Serie darin steht. Alles andere wird abgelehnt - ein gesperrter
    Titel, eine ID ausserhalb des Katalogs (worueber nichts bekannt ist, gibt
    es auch keinen Grund, es herauszugeben) und jeder Titel eines Typs, fuer
    den der Abgleich noch aussteht (dafuer gibt es keine Zeilen).
    """
    iid = _kanonisch(item_id)
    with get_session() as s:
        def sichtbar(i: str) -> bool:
            return s.exec(select(SichtbarerTitel.item_id).where(
                SichtbarerTitel.user_id == user_id,
                SichtbarerTitel.item_id == i)).first() is not None

        if sichtbar(iid):
            return True
        ep = s.get(Episode, iid)
        return ep is not None and sichtbar(ep.series_id)


# --- Zwischenspeicher verworfen: fuer Auftraege, die gerade rechnen ---------
# Wird einer Person ein Titel entzogen, verwirft speichern ihre
# zwischengespeicherten Empfehlungen. Ein Auftrag, der VORHER angefangen hat
# (Kurator, Begruendung des Modells, "Fehlt in deiner Sammlung", Gemeinsam -
# oft Minuten), wuerde danach sonst den alten Stand wieder hineinschreiben,
# samt freiem Text, der den Titel nennt. Er merkt sich deshalb, wann er
# angefangen hat (berechnungsbeginn), und schreibt nicht, wenn seither
# verworfen wurde - dasselbe Muster wie chat_engine.vorlauf_verworfen_seit.
# Nur im Speicher: ein Neustart beendet auch alle laufenden Auftraege.
#
# Damit nichts durch die Ritzen faellt, gilt auf beiden Seiten eine feste
# Reihenfolge. Wer verwirft, committet und setzt die Markierung unter
# derselben Sperre, unter der geprueft wird (commit_und_verwerfen). Wer
# schreibt, schreibt zuerst, prueft dann und committet erst danach
# (festschreiben): das Schreiben holt die Schreibsperre der Datenbank, ein
# Verwerfen ist in dem Moment also entweder ganz durch - dann steht die
# Markierung schon - oder hat noch gar nicht geschrieben und loescht den
# neuen Stand gleich mit. Pruefte man vor dem Schreiben, koennte das
# Schreiben hinter dem Loeschen landen.
_verworfen_um: dict[int, datetime] = {}
_verworfen_sperre = threading.Lock()


def zwischenspeicher_verwerfen_merken(user_id: int) -> None:
    with _verworfen_sperre:
        _verworfen_um[user_id] = datetime.utcnow()


def commit_und_verwerfen(s, user_id: int) -> None:
    """Session committen, die den Zwischenspeicher einer Person loescht
    (Entzug, Konto entfernt), und unter derselben Sperre als verworfen
    markieren. Wer danach prueft (zwischenspeicher_veraltet), sieht die
    Markierung sicher - auch ein Schreiber, der in genau diesem Moment auf
    die Datenbank gewartet hat."""
    with _verworfen_sperre:
        s.commit()
        _verworfen_um[user_id] = datetime.utcnow()


def berechnungsbeginn() -> datetime:
    """Beginn einer Berechnung fuer zwischenspeicher_veraltet: jetzt - oder,
    haelt der Aufruf schon eine Sicht fest (mit_sicht, fuer_aufruf), der
    Zeitpunkt, an dem sie geladen wurde. So alt ist, was die Berechnung ueber
    die Sichtbarkeit weiss; ein spaeterer Beginn liesse einen Entzug
    zwischen Laden und Beginn unbemerkt."""
    jetzt = datetime.utcnow()
    vorhanden = _im_aufruf.get()
    return min(jetzt, vorhanden.geladen_um) if vorhanden is not None else jetzt


def festschreiben(s, schluessel: str, beginn: Optional[datetime]) -> bool:
    """Was die Session fuer ``schluessel`` geschrieben hat, committen - ausser,
    der Zwischenspeicher der Person wurde seit ``beginn`` verworfen: dann
    Rollback und ``False``. Erst schreiben (flush), dann pruefen, dann
    committen; warum in dieser Reihenfolge, steht oben."""
    try:
        s.flush()
    except StaleDataError:
        # Die Zeile, die der Schreiber aendern wollte, hat inzwischen jemand
        # geloescht - ein Entzug oder ein anderes Verwerfen, waehrend der
        # Schreiber auf die Datenbank wartete. Nicht wieder anlegen.
        s.rollback()
        log.info("Zwischenspeicher %s nicht geschrieben: inzwischen verworfen", schluessel)
        return False
    except IntegrityError:
        # Ein anderer Schreiber hat den Schluessel inzwischen angelegt. Ist
        # dieser Stand ohnehin veraltet, still verwerfen; sonst wie bisher.
        s.rollback()
        if zwischenspeicher_veraltet(schluessel, beginn):
            log.info("Zwischenspeicher %s nicht geschrieben: seit Beginn der Berechnung verworfen",
                     schluessel)
            return False
        raise
    if zwischenspeicher_veraltet(schluessel, beginn):
        s.rollback()
        log.info("Zwischenspeicher %s nicht geschrieben: seit Beginn der Berechnung verworfen",
                 schluessel)
        return False
    s.commit()
    return True


def konten_im_schluessel(schluessel: str) -> list[int]:
    """Konto-IDs in einem Schluessel des Zwischenspeichers: ``u:<id>:...``
    (recommendations, missing) und ``gemeinsam:<sprache>:-<a>-<b>-:...``
    (gemeinsam._cache_schluessel). Andere Schluessel gehoeren niemandem."""
    teile = (schluessel or "").split(":")
    if teile[0] == "u" and len(teile) > 1:
        roh = [teile[1]]
    elif teile[0] == "gemeinsam" and len(teile) > 2:
        roh = [x for x in teile[2].split("-") if x]
    else:
        roh = []
    return [int(x) for x in roh if x.isdigit()]


def zwischenspeicher_veraltet(schluessel: str, beginn: Optional[datetime]) -> bool:
    """Wurde der Zwischenspeicher einer Person aus ``schluessel`` verworfen,
    seit ``beginn`` (Start der Berechnung)? Gleich zaehlt mit - die Uhr
    springt unter Windows nur alle rund 15 ms; im Zweifel lieber neu rechnen."""
    if beginn is None:
        return False
    with _verworfen_sperre:
        stand = [_verworfen_um.get(uid) for uid in konten_im_schluessel(schluessel)]
    return any(t is not None and t >= beginn for t in stand)


def speichern(user_id: int, media_type: str, ids: Iterable[str]) -> dict:
    """Sichtbare Menge einer Person fuer einen Typ ersetzen.

    ``ids`` sind ALLE IDs, die Jellyfin fuer das Konto geliefert hat - auch
    solche, die (noch) nicht im Katalog stehen: kommt ein Titel spaeter
    hinzu, ist er dann schon richtig eingeordnet. Geschrieben wird nur der
    Unterschied, damit ein unveraenderter Abgleich (der Normalfall jede
    Nacht) die Tabelle nicht umschichtet. Was nicht mehr geliefert wird,
    faellt heraus - so verschwindet ein entzogener Titel beim naechsten Sync.

    Wird dabei ein Titel des Katalogs neu verborgen (Freigabe entzogen),
    fallen die vorberechneten Chat-Antworten und die zwischengespeicherten
    Empfehlungen dieser Person weg, samt den Begruendungen von "Gemeinsam
    schauen", in denen sie steckt. Das Ausliefern filtert zwar die Titel
    selbst, aber nicht den freien Text daneben - Tagesauswahl ("Fans von
    ..."), Begruendungen des Modells, "Fehlt in deiner Sammlung" - und der
    koennte genau diesen Titel nennen. Neu berechnet ist schnell; ein
    entzogener Titel ist selten. Aus demselben Grund faellt der Chatverlauf
    weg (er geht in jede neue Anfrage ein), und Auftraege, die gerade
    rechnen, schreiben ihren alten Stand nicht mehr zurueck
    (zwischenspeicher_veraltet, chat_engine.vorlauf_verworfen_seit).

    Der erste Abgleich eines Typs verwirft dasselbe ausser dem Chatverlauf:
    bis dahin war dieser Typ ganz verborgen, alles Gespeicherte ("Keine
    passenden Titel") ist also ein leerer Stand, den das Ausliefern nicht
    wieder auffuellen kann.

    Gibt es das Konto nicht (mehr), wird nichts geschrieben, und die
    Rueckgabe sagt es (``konto_fehlt``): der Sync, der gerade dafuer lief,
    hoert dann auf, statt Sehverlauf fuer ein entferntes Konto anzulegen.
    """
    if media_type not in _TYPEN:
        raise ValueError(f"unbekannter Typ {media_type!r}")
    neu = {_kanonisch(i) for i in ids if i}
    neu.discard("")
    katalog_tabelle = Movie if media_type == FILM else Series
    with get_session() as s:
        # Ein Abgleich, der laenger lief, als das Konto existierte (Konto
        # waehrenddessen entfernt), schreibt nichts. Die ID wird seit 1.2.0
        # nie neu vergeben (Migration 10); was liegen bliebe, raeumte
        # konten.reste_entfernen nachts weg - es entsteht aber gar nicht erst.
        if s.get(User, user_id) is None:
            log.info("Sichtbarkeit user=%s: Konto gibt es nicht (mehr), nichts gespeichert", user_id)
            return {"sichtbar": 0, "neu": 0, "weg": 0, "neu_verborgen": 0, "konto_fehlt": True}
        alt = set(s.exec(select(SichtbarerTitel.item_id).where(
            SichtbarerTitel.user_id == user_id,
            SichtbarerTitel.media_type == media_type)).all())
        stand = s.get(SichtbarkeitStand, (user_id, media_type))
        erster = stand is None
        katalog = set(s.exec(select(katalog_tabelle.id)).all())
        # Ohne Stand war dieser Typ ganz verborgen (siehe _aus_db).
        vorher_verborgen = katalog if erster else (katalog - alt)
        neu_verborgen = (katalog - neu) - vorher_verborgen
        verwerfen = bool(neu_verborgen or erster)
        if verwerfen:
            # Schon jetzt merken, vor dem ersten Schreiben - und nach dem
            # Commit noch einmal (commit_und_verwerfen). Wer dazwischen
            # anfaengt zu rechnen, liest noch den alten Stand.
            zwischenspeicher_verwerfen_merken(user_id)
        weg = sorted(alt - neu)
        dazu = sorted(neu - alt)
        for start in range(0, len(weg), _STUECK):
            s.exec(delete(SichtbarerTitel).where(
                SichtbarerTitel.user_id == user_id,
                SichtbarerTitel.media_type == media_type,
                SichtbarerTitel.item_id.in_(weg[start:start + _STUECK])))
        # "ON CONFLICT DO NOTHING" statt s.add: laufen zwei Abgleiche derselben
        # Person gleichzeitig (Anmeldung waehrend der naechtlichen Kette),
        # schreiben beide dieselben neuen Zeilen. Mit s.add scheiterte der
        # zweite am Primaerschluessel, obwohl das Ergebnis dasselbe ist.
        for start in range(0, len(dazu), _STUECK):
            s.exec(sqlite_insert(SichtbarerTitel).on_conflict_do_nothing(),
                   params=[{"user_id": user_id, "item_id": i, "media_type": media_type}
                           for i in dazu[start:start + _STUECK]])
        jetzt = datetime.utcnow()
        s.exec(sqlite_insert(SichtbarkeitStand)
               .values(user_id=user_id, media_type=media_type, anzahl=len(neu), synced_at=jetzt)
               .on_conflict_do_update(index_elements=["user_id", "media_type"],
                                      set_={"anzahl": len(neu), "synced_at": jetzt}))
        if verwerfen:
            s.exec(delete(ChatPreload).where(ChatPreload.user_id == user_id))
            s.exec(delete(RecommendationCache).where(or_(
                # Derselbe Schluessel-Anfang wie recommendations.invalidate_user_cache.
                RecommendationCache.key.like(f"u:{user_id}:%"),
                # Begruendungen von "Gemeinsam schauen" (gemeinsam._cache_schluessel).
                RecommendationCache.key.like(f"gemeinsam:%-{user_id}-%"))))
        if neu_verborgen:
            # Auch der Chatverlauf (24 h): er steht in /chat/history und geht
            # in jede neue Anfrage als Gespraechsverlauf ein - eine fruehere
            # Antwort koennte den Titel nennen. Beim ersten Abgleich nicht:
            # bis dahin war der Typ ganz verborgen, der Chat kannte ihn nicht
            # (Verlauf von vor 1.2.0, als das noch nicht galt, verwirft
            # Migration 11).
            # Eine Antwort, die das Modell gerade schreibt, schreibt danach
            # ins Leere: die ID ihrer Zeile wird nie neu vergeben (Migration
            # 11), _append_chunk findet sie nicht mehr.
            s.exec(delete(ChatMessage).where(ChatMessage.user_id == user_id))
        if verwerfen:
            commit_und_verwerfen(s, user_id)
        else:
            s.commit()
    if verwerfen:
        # Markiert die Antworten als verworfen: ein Vorlauf, der gerade fuer
        # die Person rechnet, speichert sein Ergebnis dann nicht mehr.
        try:
            from chat_engine import vorlauf_verwerfen
            vorlauf_verwerfen(user_id)
        except Exception as e:
            log.warning("Vorberechnete Chat-Antworten user=%s nicht als verworfen markiert: %s", user_id, e)
    if erster:
        log.info("Sichtbarkeit user=%s %s: erster Abgleich, Zwischenspeicher verworfen",
                 user_id, media_type)
    if weg or dazu:
        log.info("Sichtbarkeit user=%s %s: %d sichtbar (+%d -%d)",
                 user_id, media_type, len(neu), len(dazu), len(weg))
    if neu_verborgen:
        log.info("Sichtbarkeit user=%s %s: %d Titel des Katalogs neu verborgen - Chatverlauf, "
                 "vorberechnete Antworten und Zwischenspeicher verworfen",
                 user_id, media_type, len(neu_verborgen))
    return {"sichtbar": len(neu), "neu": len(dazu), "weg": len(weg),
            "neu_verborgen": len(neu_verborgen)}


def auffrischen(media_type: str) -> dict:
    """Mengen aller Personen fuer einen Typ neu von Jellyfin holen.

    Laeuft am Ende des Bibliotheks-Syncs. Ohne diesen Schritt waere ein Titel,
    den der Bibliotheks-Sync gerade aufgenommen hat, fuer alle unsichtbar, bis
    ihr eigener Abgleich laeuft (Anmeldung oder naechste Nacht) - nach dem
    Knopf "Bibliothek abgleichen" saehe also niemand den neuen Film. Fehler
    einzelner Konten werden nur protokolliert: die Person behaelt ihre
    bisherige Menge, und der Bibliotheks-Sync selbst ist gelungen.
    """
    from jellyfin import fetch_sichtbare_ids
    with get_session() as s:
        nutzer = [(u.id, u.jellyfin_user_id) for u in s.exec(select(User)).all()]
    ok = fehler = 0
    for uid, jf_id in nutzer:
        if not jf_id:
            continue
        try:
            speichern(uid, media_type, fetch_sichtbare_ids(jf_id, _JELLYFIN_TYP[media_type]))
            ok += 1
        except Exception as e:
            log.warning("Sichtbarkeit fuer user=%s (%s) nicht aufgefrischt: %s",
                        uid, media_type, e)
            fehler += 1
    return {"ok": ok, "fehler": fehler}


def entfernen(s, user_id: int) -> None:
    """Alle Sichtbarkeits-Zeilen einer Person loeschen, in der Sitzung ``s``
    des Aufrufers (Nutzer entfernen). Sonst erbte ein spaeter neu angelegtes
    Konto mit derselben internen ID eine fremde Menge."""
    s.exec(delete(SichtbarerTitel).where(SichtbarerTitel.user_id == user_id))
    s.exec(delete(SichtbarkeitStand).where(SichtbarkeitStand.user_id == user_id))
