"""Persoenliche Einstellungen (Seite "Mein Konto").

Nur die Person selbst aendert sie, nie ein Admin und nie jemand anderes;
die Endpunkte nehmen deshalb keine Konto-ID entgegen (main.py, /konto).
Fehlt die Zeile in ``personeinstellung``, gelten die Vorgaben unten - so
braucht ein bestehendes Konto nach dem Update keine Migration.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Iterable, Optional

from sqlmodel import select

from database import PersonEinstellung, User, get_session

log = logging.getLogger("cinematekai.persoenlich")

# "Als gemeinsam gesehen markieren" durch jemand anderen (gemeinsam_gesehen.py)
GESEHEN_WERTE = ("fragen", "immer", "nie")
GESEHEN_VORGABE = "fragen"


def _als_dict(e: Optional[PersonEinstellung]) -> dict:
    gesehen = e.gesehen_markieren if e and e.gesehen_markieren in GESEHEN_WERTE else GESEHEN_VORGABE
    return {"gesehen_markieren": gesehen, "lieblinge_zeigen": bool(e and e.lieblinge_zeigen),
            "jellyfin_listen": bool(e and e.jellyfin_listen)}


def einstellungen(user_id: int) -> dict:
    with get_session() as s:
        return _als_dict(s.get(PersonEinstellung, user_id))


def einstellungen_fuer(user_ids: Iterable[int]) -> dict[int, dict]:
    """Einstellungen mehrerer Personen in einer Abfrage (Vorgaben fuer
    Personen ohne Zeile)."""
    ids = list(dict.fromkeys(user_ids))
    if not ids:
        return {}
    with get_session() as s:
        zeilen = {e.user_id: e for e in s.exec(
            select(PersonEinstellung).where(PersonEinstellung.user_id.in_(ids))).all()}
    return {i: _als_dict(zeilen.get(i)) for i in ids}


def setzen(user_id: int, gesehen_markieren: Optional[str] = None,
           lieblinge_zeigen: Optional[bool] = None) -> dict:
    """Aendert, was angegeben ist; der Rest bleibt. Wirft ValueError bei
    einem unbekannten Wert und LookupError, wenn es das Konto nicht (mehr)
    gibt."""
    if gesehen_markieren is not None and gesehen_markieren not in GESEHEN_WERTE:
        raise ValueError(gesehen_markieren)
    with get_session() as s:
        # Im selben Lauf wie das Schreiben: ein gerade entferntes Konto
        # bekommt keine neue Zeile (die bliebe sonst bis zur Nacht liegen).
        if s.get(User, user_id) is None:
            raise LookupError(user_id)
        e = s.get(PersonEinstellung, user_id) or PersonEinstellung(user_id=user_id)
        if gesehen_markieren is not None:
            e.gesehen_markieren = gesehen_markieren
        if lieblinge_zeigen is not None:
            e.lieblinge_zeigen = bool(lieblinge_zeigen)
        e.geaendert_am = datetime.utcnow()
        s.add(e)
        s.commit()
        neu = _als_dict(e)
    log.info("Einstellungen von user=%s: %s", user_id, neu)
    return neu


def jellyfin_listen_setzen(user_id: int, an: bool) -> dict:
    """"Listen in Jellyfin" ein- oder ausschalten (wiedergabelisten.py).

    Eingeschaltet werden die Listen sofort angelegt, ausgeschaltet sofort
    entfernt - beides im Konto der Person in Jellyfin. Gibt die Einstellungen
    und ``ergebnis`` zurueck (beim Einschalten je Liste "neu"/"fehler" usw.,
    beim Ausschalten {"entfernt", "offen"}). Wirft LookupError ohne Konto."""
    import wiedergabelisten
    with get_session() as s:
        if s.get(User, user_id) is None:
            raise LookupError(user_id)
        e = s.get(PersonEinstellung, user_id) or PersonEinstellung(user_id=user_id)
        e.jellyfin_listen = bool(an)
        e.geaendert_am = datetime.utcnow()
        s.add(e)
        s.commit()
        neu = _als_dict(e)
    log.info("Listen in Jellyfin fuer user=%s: %s", user_id, "an" if an else "aus")
    ergebnis = wiedergabelisten.abgleichen(user_id) if an else wiedergabelisten.entfernen(user_id)
    return {"einstellungen": neu, "ergebnis": ergebnis}
