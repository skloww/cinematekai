"""Jellyfins Dateipfade im eigenen Container wiederfinden.

Jellyfin liefert zu jedem Film den Pfad, unter dem ES die Datei sieht, z. B.
``/media/Filme/Heat (1995)/Heat.mkv``. CinematekAI sieht denselben Ordner
unter der Medienwurzel aus den Einstellungen (``general.media_root``, Vorgabe
``/media``) - aber nicht unbedingt unter demselben Pfad: Wer den Medienordner
bei Jellyfin als ``/data/movies`` und hier als ``/media`` einhaengt, haette mit
dem Pfad unveraendert nie einen Trailer gefunden.

``lokal`` probiert deshalb: den Pfad, wie er ist; dann den Pfad ohne die
ersten Ordner, angehaengt an die Medienwurzel (``Filme/Heat (1995)/Heat.mkv``,
``Heat (1995)/Heat.mkv``). Die erste Variante, die es gibt, gewinnt, und die
Zuordnung (Jellyfin-Praefix -> Praefix hier) wird gemerkt. Mindestens zwei
Pfadteile muessen uebrig bleiben (Ordner + Datei), damit nicht ein zufaellig
gleich benannter Dateiname irgendwo in der Wurzel passt.

Was ausserhalb der Medienwurzel liegt, gibt es fuer CinematekAI nicht: Der
Pfad kommt von Jellyfin, und ohne diese Schranke koennte ein manipulierter
Eintrag die App dazu bringen, beliebige Dateien zu lesen oder zu schreiben.
"""
from __future__ import annotations

import os
import re
import threading
from typing import Optional

import settings

_lock = threading.Lock()
# Gelernte Zuordnungen je Medienwurzel: {wurzel: [(praefix_jellyfin, praefix_hier), ...]}.
# Mehrere, weil Jellyfin Filme und Serien unter verschiedenen Pfaden einhaengen kann.
_zuordnung: dict[str, list[tuple[str, str]]] = {}
_MAX_ZUORDNUNGEN = 8
# Medienwurzeln, unter denen Jellyfins Pfade unveraendert passen
_gleich: set[str] = set()


def wurzel() -> str:
    return (settings.get("general").get("media_root") or "/media").strip() or "/media"


def _innen(pfad: str, w: str) -> bool:
    try:
        return os.path.commonpath([w, pfad]) == w
    except ValueError:
        return False


_LAUFWERK = re.compile(r"^[A-Za-z]:[\\/]")


def _normal(pfad: str) -> Optional[str]:
    r"""Jellyfins Pfad mit / als Trenner; ``None``, wenn er nicht absolut ist.
    Laeuft Jellyfin unter Windows, kommen Pfade wie ``D:\Filme\X\X.mkv``
    oder ``\\nas\filme\...`` - die werden wie ``/D:/Filme/X/X.mkv`` behandelt."""
    if not pfad:
        return None
    if pfad.startswith("/"):
        return pfad
    if _LAUFWERK.match(pfad) or pfad.startswith("\\\\"):
        return "/" + pfad.replace("\\", "/").lstrip("/")
    return None


def lokal(jf_pfad: Optional[str], medien_wurzel: Optional[str] = None) -> Optional[str]:
    """Pfad hier im Container zu ``jf_pfad`` (Datei oder Ordner), oder ``None``.

    Liefert nur Pfade, die es gibt und die innerhalb der Medienwurzel liegen
    (nach Aufloesen von Links)."""
    norm = _normal(jf_pfad or "")
    if not norm:
        return None
    w = os.path.realpath(medien_wurzel or wurzel())
    if not os.path.isdir(w):
        return None

    def gut(kandidat: str) -> Optional[str]:
        echt = os.path.realpath(kandidat)
        return echt if _innen(echt, w) and os.path.exists(echt) else None

    teile = [t for t in norm.split("/") if t]
    with _lock:
        bekannt = list(_zuordnung.get(w, ()))
    for jf, hier in bekannt:
        if norm.startswith(jf.rstrip("/") + "/"):
            rest = [t for t in norm[len(jf):].split("/") if t]
            treffer = gut(os.path.join(hier, *rest)) if rest else None
            if treffer:
                return treffer

    if os.path.isabs(jf_pfad):
        treffer = gut(jf_pfad)
        if treffer:
            with _lock:
                _gleich.add(w)
            return treffer

    for i in range(1, len(teile) - 1):
        treffer = gut(os.path.join(w, *teile[i:]))
        if treffer:
            with _lock:
                liste = _zuordnung.setdefault(w, [])
                paar = ("/" + "/".join(teile[:i]), w)
                if paar not in liste and len(liste) < _MAX_ZUORDNUNGEN:
                    liste.append(paar)
            return treffer
    return None


def zuordnung(medien_wurzel: Optional[str] = None) -> Optional[dict]:
    """Die zuerst erkannte Zuordnung (und wie viele es gibt), fuer die Anzeige
    im Admin-Bereich."""
    w = os.path.realpath(medien_wurzel or wurzel())
    with _lock:
        liste = _zuordnung.get(w) or []
        z = liste[0] if liste else None
        gleich = w in _gleich
    if z:
        return {"jellyfin": z[0], "hier": z[1], "gleich": False, "anzahl": len(liste)}
    return {"jellyfin": w, "hier": w, "gleich": True} if gleich else None


def vergessen() -> None:
    """Fuer Tests und nach einer geaenderten Medienwurzel."""
    with _lock:
        _zuordnung.clear()
        _gleich.clear()
