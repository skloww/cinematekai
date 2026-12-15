"""Inhaltsfilter: Dokus ueber reale Verbrechen und Missbrauch sind kein
Unterhaltungstipp.

Im unabhaengigen Test stand eine Doku ueber einen realen Missbrauchsfall als
"Raus aus der Blase" auf der Startseite - neben Komoedien, mit einer
Begruendung wie fuer einen Abendfilm. Solche Titel bleiben in der Bibliothek,
in der Suche und auf ihrer Detailseite. Sie erscheinen nur nicht mehr als
Vorschlag, den niemand angefragt hat: Film des Tages, Auch interessant, Raus
aus der Blase, Serie der Woche, Entdecken, Gemeinsam schauen, Bis X Minuten.

Wer ausdruecklich nach Dokumentationen fragt ("Doku ueber Verbrechen", im
Entdecken-Assistenten das Genre Dokumentarfilm), bekommt sie weiter.

Erkannt wird ohne Sprachmodell, nur am Katalog: Genre Dokumentarfilm UND
(Genre Krimi ODER ein Stichwort fuer Verbrechen/Missbrauch in Titel oder
Handlung). Eine Doku ueber Natur, Musik oder Geschichte bleibt also ein
normaler Vorschlag.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional

from sqlmodel import select

from database import Movie, Series, get_session

# Genre-Namen klein, deutsch (gespeichert) und englisch (Rohdaten, alte Stände).
_DOKU = frozenset({"dokumentarfilm", "dokumentation", "documentary", "doku"})
_KRIMI = frozenset({"krimi", "crime", "true crime"})

# Wortanfaenge (deutsch und englisch). Bewusst eng: nur Verbrechen an
# Menschen und Missbrauch - keine Kriege, Katastrophen oder Politik, sonst
# fiele jede Geschichtsdoku heraus.
_STICHWOERTER = (
    "missbrauch", "missbraucht", "kindesmissbrauch", "vergewaltig", "sexualstraf",
    "sexuelle gewalt", "mörder", "moerder", "ermord", "serienmörder",
    "serienmoerder", "serienkiller", "verbrechen", "menschenhandel", "entführ", "entfuehr",
    "true crime", "true-crime",
    "abuse", "abused", "abuser", "rape", "raped", "murder", "killer", "killing", "killings",
    "sex trafficking", "trafficking", "kidnap", "predator", "sexual assault", "crime",
)
# "Mord" nur als eigenes Wort oder mit typischer Endung - als blosser
# Wortanfang traefe es auch "Mordwinien" oder "Mordor".
_MORD = r"mord(?:e|es|en|s|fall|fälle|faelle|serie|serien|prozess|anklage)?(?![\wäöüß])"
_MUSTER = re.compile(r"(?<![\wäöüß])(?:" + "|".join(re.escape(w) for w in _STICHWOERTER)
                     + "|" + _MORD + r")")

# Anfragen, die ausdruecklich nach Dokumentationen fragen.
_DOKU_FRAGE = re.compile(
    r"(?<![\wäöüß])(?:doku|dokus|dokumentation|dokumentationen|dokumentarfilm|dokumentarfilme"
    r"|documentary|documentaries|docu|docuseries|true[\s-]?crime)(?![\wäöüß])")


def _genres(roh) -> set[str]:
    if isinstance(roh, str):
        roh = roh.split(",")
    return {str(g).strip().lower() for g in (roh or []) if str(g).strip()}


def ist_heikel(genres, overview: Optional[str] = "", name: Optional[str] = "") -> bool:
    """Doku ueber reale Verbrechen oder Missbrauch?"""
    g = _genres(genres)
    if not (g & _DOKU):
        return False
    if g & _KRIMI:
        return True
    text = f"{name or ''}\n{overview or ''}".lower()
    return bool(_MUSTER.search(text))


def doku_gefragt(text: Optional[str]) -> bool:
    """Fragt die Anfrage ausdruecklich nach Dokumentationen?"""
    return bool(text) and bool(_DOKU_FRAGE.search(text.lower()))


def heikle_ids(ids: Iterable[str]) -> set[str]:
    """Die heiklen unter den IDs (Filme und Serien, aus dem Katalog)."""
    ids = [i for i in ids if i]
    if not ids:
        return set()
    out: set[str] = set()
    with get_session() as s:
        for m in s.exec(select(Movie).where(Movie.id.in_(ids))).all():
            if ist_heikel(m.genres, m.overview, m.name):
                out.add(m.id)
        for x in s.exec(select(Series).where(Series.id.in_(ids))).all():
            if ist_heikel(x.genres, x.overview, x.name):
                out.add(x.id)
    return out


def ohne_heikles(items: list[dict], erlaubt: bool = False) -> list[dict]:
    """Vorschlaege ohne Dokus ueber reale Verbrechen/Missbrauch.

    ``erlaubt``: die Person hat ausdruecklich nach Dokumentationen gefragt -
    dann bleibt alles. Eintraege ohne ``genres``/``overview`` (z. B. nackte
    Vektortreffer) werden im Katalog nachgeschlagen."""
    if erlaubt or not items:
        return items
    nachschlagen = [it.get("movie_id") for it in items
                    if "genres" not in it or "overview" not in it]
    weg = heikle_ids(nachschlagen)
    out = []
    for it in items:
        if it.get("movie_id") in weg:
            continue
        if "genres" in it and "overview" in it and ist_heikel(
                it.get("genres"), it.get("overview"), it.get("name")):
            continue
        out.append(it)
    return out
