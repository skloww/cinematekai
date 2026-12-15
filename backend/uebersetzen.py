"""KI-Texte in die andere Sprache der Oberflaeche uebersetzen.

Seit 12/2026 gibt es je Tag EINE Auswahl fuer beide Sprachen (Nachtest
03.12.2026: auf Englisch war der Film des Tages ein anderer, ohne
KI-Kuratierung, und "Auch interessant" zeigte andere Filme mit Standardtexten).
Wer die Sprache umschaltet, bekommt dieselben Titel; neu geschrieben werden
nur die Texte. Mechanische Begruendungen entstehen direkt in der neuen
Sprache, die Saetze des Modells uebersetzt dieses Modul im Hintergrund in
EINEM Aufruf. Bis die Uebersetzung da ist, stehen die mechanischen Texte da -
nie Saetze in der falschen Sprache.

Benutzt von recommendations (Tagesauswahl) und missing ("Fehlt in deiner
Sammlung").
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

import llm_client
import texte

log = logging.getLogger("cinematekai.uebersetzen")

# Hoechstens so viele Texte je Aufruf (Tagesauswahl: Film des Tages, drei
# thematische, ein Ausreisser, bis zu zehn aus der Rangliste).
MAX_TEXTE = 24
_ZIEL = {"de": "ins Deutsche", "en": "ins Englische"}

_sperre = threading.Lock()
_laufend: set[str] = set()


def uebersetzen(liste: list[str], ziel: str) -> Optional[list[str]]:
    """Die Texte in ``liste`` in die Sprache ``ziel``, gleiche Reihenfolge und
    Anzahl. ``None``, wenn das Modell fehlt oder keine brauchbare Antwort kam
    (dann bleibt es beim mechanischen Text)."""
    ziel = texte.normalisieren(ziel) or texte.STANDARD
    if not liste:
        return []
    liste = liste[:MAX_TEXTE]
    if not llm_client.is_available():
        return None
    import json
    import curator
    import ki_protokoll
    system = (
        "Du uebersetzt kurze Begruendungen einer Filmempfehlungs-App "
        f"{_ZIEL[ziel]}. Behalte Ton und Anrede bei (du / you), lass Filmtitel, "
        "Namen und Zahlen so stehen, wie sie im Text vorkommen, und fuege nichts "
        "hinzu. Antworte nur mit JSON: {\"texte\": [...]} - dieselbe Anzahl "
        "Eintraege in derselben Reihenfolge."
    ) + texte.antwortsprache(ziel)
    nutzer = json.dumps({"texte": liste}, ensure_ascii=False)
    try:
        antwort = llm_client.complete(
            [{"role": "system", "content": system}, {"role": "user", "content": nutzer}],
            temperature=0.2, max_tokens=4000, timeout=180.0,
            model=llm_client.fast_model() or None, aufgabe="uebersetzung")
    except Exception as e:
        log.warning("Uebersetzung %s fehlgeschlagen: %s", ziel, e)
        return None
    daten = curator._parse_json(antwort if isinstance(antwort, str) else "") or {}
    neu = daten.get("texte")
    ok = (isinstance(neu, list) and len(neu) == len(liste)
          and all(isinstance(t, str) and t.strip() for t in neu))
    ki_protokoll.auswertung("uebersetzung", ok,
                            "" if ok else ("kein_json" if not daten else "verworfen"))
    if not ok:
        return None
    return [texte.begruendung_saeubern(t) or alt for t, alt in zip(neu, liste)]


def im_hintergrund(schluessel: str, arbeit: Callable[[], None]) -> bool:
    """``arbeit`` in einem eigenen Thread, je ``schluessel`` hoechstens einmal
    gleichzeitig. ``False``, wenn schon eine laeuft."""
    with _sperre:
        if schluessel in _laufend:
            return False
        _laufend.add(schluessel)

    def _lauf():
        try:
            arbeit()
        except Exception as e:
            log.warning("Uebersetzung %s im Hintergrund fehlgeschlagen: %s", schluessel, e)
        finally:
            with _sperre:
                _laufend.discard(schluessel)

    threading.Thread(target=_lauf, daemon=True, name=f"uebersetzen-{schluessel}").start()
    return True


def andere_sprachen(sprache: str) -> list[str]:
    return [s for s in texte.SPRACHEN if s != sprache]
