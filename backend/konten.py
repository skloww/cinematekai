"""Was zu einem Konto gehoert - und wie es ganz verschwindet.

Ein entferntes Konto soll keine Spuren hinterlassen: Sehverlauf,
Serienstand, Merkliste, ausgeblendete Titel, Chat, vorberechnete Antworten,
Rechte, Zwischenspeicher, Begruendungen von "Gemeinsam schauen", eigene
Einstellungen, das Kennenlern-Ergebnis, Gemeinsam-gesehen-Anfragen (von und
an die Person), Wisch-/Veto-Runden und gemerkte gemeinsame Abende
(runden.person_entfernen) und der Profilvektor. Die Liste steht hier an EINER Stelle, damit "Konto entfernen"
(main.remove_user) und das naechtliche Aufraeumen (cron.job_prune_stale)
dasselbe loeschen.

Seit 1.2.0 vergibt SQLite die ID eines entfernten Kontos nie wieder
(user.id mit AUTOINCREMENT, Migration 10). Was ein Auftrag, der beim
Entfernen noch lief (Sync, naechtliche Kette, eine lange Modellantwort),
danach noch unter der alten ID schreibt, erbt deshalb niemand mehr;
``reste_entfernen`` raeumt es jede Nacht weg.
"""
from __future__ import annotations

import logging

from sqlalchemy import text
from sqlmodel import delete, or_, select

import sichtbarkeit
from database import (ChatMessage, ChatPreload, GemeinsamGesehen, JellyfinListe, Kennenlernen, NotInterested,
                      PersonEinstellung, RecommendationCache, SeerrAnfrage, SeriesProgress, SichtbarerTitel,
                      SichtbarkeitStand, StaffelStand, User, UserSession, Watchlist, WatchState, get_session)

log = logging.getLogger("cinematekai.konten")

# Jede Tabelle mit einer Spalte user_id. Kommt eine dazu, gehoert sie hierher.
PERSONEN_TABELLEN = (UserSession, WatchState, SeriesProgress, StaffelStand, Watchlist, NotInterested,
                     ChatMessage, ChatPreload, SichtbarerTitel, SichtbarkeitStand,
                     PersonEinstellung, Kennenlernen, SeerrAnfrage, JellyfinListe)

# Tabellen mit ZWEI Personen-Spalten (wer etwas angestossen hat, wen es
# betrifft). Eine Zeile verschwindet, sobald eine der beiden Personen geht.
ZWEI_PERSONEN = ((GemeinsamGesehen, (GemeinsamGesehen.von_user_id, GemeinsamGesehen.an_user_id)),)


def _cache_bedingung(user_id: int):
    return or_(
        # Derselbe Schluessel-Anfang wie recommendations.invalidate_user_cache.
        RecommendationCache.key.like(f"u:{user_id}:%"),
        # Begruendungen von "Gemeinsam schauen" (gemeinsam._cache_schluessel).
        RecommendationCache.key.like(f"gemeinsam:%-{user_id}-%"))


def daten_loeschen(s, user_id: int) -> None:
    """Alle Zeilen einer Person loeschen, in der Sitzung ``s`` des Aufrufers
    (der committet). Den Profilvektor loescht ``profil_loeschen``."""
    # Ein Auftrag, der gerade fuer die Person rechnet, schreibt danach nicht
    # mehr in den Zwischenspeicher (sichtbarkeit.zwischenspeicher_veraltet).
    sichtbarkeit.zwischenspeicher_verwerfen_merken(user_id)
    for tabelle in PERSONEN_TABELLEN:
        s.exec(delete(tabelle).where(tabelle.user_id == user_id))
    for tabelle, spalten in ZWEI_PERSONEN:
        s.exec(delete(tabelle).where(or_(*(sp == user_id for sp in spalten))))
    # Runden und gemerkte Abende von "Gemeinsam schauen" (Mitglieder als Text).
    import runden
    runden.person_entfernen(s, user_id)
    s.exec(delete(RecommendationCache).where(_cache_bedingung(user_id)))


def profil_loeschen(user_id: int) -> None:
    """Profilvektor der Person loeschen. Er liegt im Vektorspeicher, nicht in
    der Sitzung; scheitert das, bleibt der Rest trotzdem geloescht (und das
    naechtliche Aufraeumen versucht es erneut)."""
    try:
        import embeddings
        embeddings.profil_entfernen(user_id)
    except Exception as e:
        log.warning("Profilvektor von user=%s nicht geloescht: %s", user_id, e)


def reste_entfernen() -> dict:
    """Daten von Konten loeschen, die es nicht mehr gibt.

    Entstehen koennen sie nur noch, wenn ein Auftrag nach dem Entfernen
    schreibt (siehe oben), oder sie stammen von Konten, die vor 1.2.0
    entfernt wurden. Beruecksichtigt werden nur IDs bis zur hoechsten bisher
    vergebenen: ein Konto, das waehrend des Laufs neu angelegt wird, bekommt
    eine hoehere ID, und seine ersten Zeilen bleiben unangetastet.
    """
    with get_session() as s:
        # Erst die Zaehlung, dann die Konten: jede Abfrage sieht ihren eigenen
        # Stand. Ein Konto, das nach der Zaehlung angelegt wird, liegt ueber
        # ``hoechste``; eines, das davor angelegt wurde, steht in ``ids``.
        # Andersherum fiele ein Konto, das genau dazwischen entsteht, unter
        # "entfernt" - und verloere seine ersten Zeilen.
        try:
            seq = s.connection().execute(
                text("select seq from sqlite_sequence where name = 'user'")).scalar()
        except Exception:
            seq = None
        ids = set(s.exec(select(User.id)).all())
        hoechste = max([int(seq or 0)] + list(ids) + [0])

        def fremd(uid) -> bool:
            return uid is not None and uid not in ids and uid <= hoechste

        weg: set[int] = set()
        for tabelle in PERSONEN_TABELLEN:
            weg |= {u for u in s.exec(select(tabelle.user_id).distinct()).all() if fremd(u)}
        for _tabelle, spalten in ZWEI_PERSONEN:
            for sp in spalten:
                weg |= {u for u in s.exec(select(sp).distinct()).all() if fremd(u)}
        import runden
        weg |= {u for u in runden.konten_ids(s) if fremd(u)}
        schluessel = s.exec(select(RecommendationCache.key).where(or_(
            RecommendationCache.key.like("u:%"), RecommendationCache.key.like("gemeinsam:%")))).all()
        for k in schluessel:
            weg |= {u for u in sichtbarkeit.konten_im_schluessel(k) if fremd(u)}
        for uid in sorted(weg):
            daten_loeschen(s, uid)
        s.commit()

    profile = 0
    try:
        import embeddings
        profile = embeddings.profile_ohne_konto(ids, hoechste)
    except Exception as e:
        log.warning("Profilvektoren entfernter Konten nicht geprueft: %s", e)
    if weg or profile:
        log.info("Reste entfernter Konten geloescht: IDs %s, Profilvektoren %d", sorted(weg), profile)
    return {"konten": len(weg), "profilvektoren": profile}
