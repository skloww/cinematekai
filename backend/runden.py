"""Gemeinsam auswaehlen: Wisch-Runde, Veto-Runde und "Heute ist X dran".

Eine Person startet fuer ihre Gruppe von "Gemeinsam schauen" eine Runde;
jede Person stimmt auf dem eigenen Geraet ab, die Seite fragt alle paar
Sekunden nach dem Stand.

- Wischen: alle sehen dieselben Titel in derselben Reihenfolge und sagen Ja
  oder Nein. Der erste Titel, zu dem alle Ja gesagt haben, gewinnt - sofort,
  auch wenn noch nicht alle durch sind. Sind alle durch und gibt es keinen
  gemeinsamen Treffer, nennt die Runde den Titel mit den meisten Ja (ohne
  Zahl) - oder sagt ehrlich, dass nichts dabei war.
- Veto: fuenf Vorschlaege (bei grossen Gruppen einer mehr als Personen,
  damit etwas uebrig bleibt), jede Person streicht genau einen. Sobald alle
  gestrichen haben, gewinnt der beste uebrige.

Anonym: Keine Antwort verraet, wer wofuer gestimmt hat - nur, wer schon
fertig ist. Wer aussteigt (Freigabe aus, Konto entfernt), verschwindet aus
offenen Runden samt Stimmen (``person_entfernen``).

Fairness: Liegen die Geschmaecker weit auseinander (gemeinsam: "knapp"),
schaut ``wer_ist_dran`` auf die letzten gemeinsamen Abende derselben Gruppe:
wessen Geschmack kam dabei am seltensten zum Zug? Gespeichert wird je Abend
nur Gruppe, Titel und Datum (GemeinsamAbend); wer "gewonnen" hat, rechnet
die Abfrage aus den aktuellen Profilen.
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta
from typing import Iterable, Optional

from sqlalchemy import func
from sqlmodel import delete, select

import texte
from database import GemeinsamAbend, GemeinsamRunde, User, get_session

log = logging.getLogger("cinematekai.runden")

ARTEN = ("wischen", "veto")
WISCH_TITEL = 12
VETO_TITEL = 5
LAUFZEIT_STUNDEN = 3
# Fertige Runden bleiben so lange in der Liste, damit alle das Ergebnis sehen.
ERGEBNIS_SICHTBAR_MIN = 30
RUNDEN_JE_TAG = 30
# Fairness: so viele letzte Abende derselben Gruppe zaehlen, so lange bleiben sie.
FAIR_ABENDE = 10
ABEND_TAGE = 180
# Derselbe Titel derselben Gruppe innerhalb dieser Frist zaehlt als ein Abend
# (erst per Runde ausgewaehlt, dann als gemeinsam gesehen markiert).
ABEND_DOPPELT_TAGE = 3

_sperre = threading.Lock()

_T = {
    "de": {
        "art": "Unbekannte Art der Runde.",
        "zu_wenig": "Für eine Runde gibt es gerade zu wenige gemeinsame Vorschläge.",
        "zu_viele_runden": "Heute wurden schon sehr viele Runden gestartet – bitte später "
                           "noch einmal.",
        "nicht_gefunden": "Diese Runde gibt es nicht (mehr).",
        "vorbei": "Diese Runde ist schon beendet.",
        "titel_fehlt": "Dieser Titel gehört nicht zu der Runde.",
        "ohne_ja": "Beim Wischen gehört zu jeder Stimme Ja oder Nein.",
    },
    "en": {
        "art": "Unknown kind of round.",
        "zu_wenig": "There are too few shared picks for a round right now.",
        "zu_viele_runden": "A lot of rounds were started today already – please try again "
                           "later.",
        "nicht_gefunden": "This round does not exist (any more).",
        "vorbei": "This round has already ended.",
        "titel_fehlt": "This title is not part of the round.",
        "ohne_ja": "When swiping, every vote needs a yes or a no.",
    },
}


class RundenFehler(ValueError):
    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status

    def text(self, sprache: Optional[str] = None) -> str:
        return texte.waehle(_T, self.code, sprache)


# ---------------------------------------------------------------------------
# Hilfen
# ---------------------------------------------------------------------------

def _schluessel(ids: Iterable[int], sortiert: bool = False) -> str:
    ids = [int(i) for i in ids]
    if sortiert:
        ids = sorted(set(ids))
    return "-" + "-".join(str(i) for i in ids) + "-" if ids else ""


def _ids(schluessel: str) -> list[int]:
    return [int(x) for x in (schluessel or "").strip("-").split("-") if x.strip()]


def _laden(feld: str, leer):
    try:
        wert = json.loads(feld or "")
    except (TypeError, ValueError):
        return leer
    return wert if isinstance(wert, type(leer)) else leer


def _namen(ids: list[int]) -> dict[int, str]:
    from gemeinsam import _name
    if not ids:
        return {}
    with get_session() as s:
        return {u.id: _name(u) for u in s.exec(select(User).where(User.id.in_(ids))).all()}


def _mitglied(r: GemeinsamRunde, user_id: int) -> bool:
    return user_id in _ids(r.mitglieder)


def _fertig_fuer(r: GemeinsamRunde, titel: list[dict], stimmen: dict, uid: int) -> bool:
    eigene = stimmen.get(str(uid))
    if r.art == "veto":
        return isinstance(eigene, str) and bool(eigene)
    if not isinstance(eigene, dict):
        return False
    return all(t["movie_id"] in eigene for t in titel)


# ---------------------------------------------------------------------------
# Auswerten
# ---------------------------------------------------------------------------

def _auswerten(r: GemeinsamRunde) -> None:
    """Steht das Ergebnis fest? Dann ``status``/``ergebnis`` setzen. Wird nach
    jeder Stimme aufgerufen - beim Wischen gewinnt so der Titel, bei dem als
    Erstes alle Ja gesagt haben."""
    if r.status != "offen":
        return
    titel = _laden(r.titel_json, [])
    stimmen = _laden(r.stimmen_json, {})
    mitglieder = _ids(r.mitglieder)
    if len(mitglieder) < 2:
        r.status = "abgebrochen"
        return
    if r.art == "wischen":
        for t in titel:
            mid = t["movie_id"]
            if all(isinstance(stimmen.get(str(u)), dict) and stimmen[str(u)].get(mid) is True
                   for u in mitglieder):
                r.status, r.ergebnis, r.ergebnis_art = "fertig", mid, "einig"
                return
        if all(_fertig_fuer(r, titel, stimmen, u) for u in mitglieder):
            ja = [(sum(1 for u in mitglieder if stimmen[str(u)].get(t["movie_id"]) is True), i, t)
                  for i, t in enumerate(titel)]
            beste = max(ja, key=lambda x: (x[0], -x[1]), default=None)
            r.status = "fertig"
            if beste and beste[0] > 0:
                r.ergebnis, r.ergebnis_art = beste[2]["movie_id"], "naechste"
            else:
                r.ergebnis, r.ergebnis_art = None, "keins"
        return
    # Veto
    if all(_fertig_fuer(r, titel, stimmen, u) for u in mitglieder):
        weg = {stimmen[str(u)] for u in mitglieder}
        uebrig = [t for t in titel if t["movie_id"] not in weg]
        r.status = "fertig"
        if uebrig:
            r.ergebnis, r.ergebnis_art = uebrig[0]["movie_id"], "veto"
        else:
            r.ergebnis, r.ergebnis_art = None, "keins"


def _abgelaufen(r: GemeinsamRunde) -> bool:
    return r.status == "offen" and r.laeuft_bis < datetime.utcnow()


def _nach_auswertung(s, r: GemeinsamRunde, vorher: str) -> None:
    """Ist die Runde gerade fertig geworden, den Abend fuer die Fairness merken."""
    if vorher == "offen" and r.status == "fertig" and r.ergebnis:
        abend_merken(_ids(r.mitglieder), r.ergebnis, s=s)


# ---------------------------------------------------------------------------
# Starten, abstimmen, beenden
# ---------------------------------------------------------------------------

def starten(user_id: int, mit: Iterable, art: str, stimmung: Optional[str] = None,
            media_type: str = "movie", sprache: Optional[str] = None) -> dict:
    """Neue Runde fuer die fragende Person und ``mit``. Eine noch offene
    eigene Runde endet dabei (abgebrochen). Wirft gemeinsam.GruppeFehler und
    RundenFehler."""
    import gemeinsam
    if art not in ARTEN:
        raise RundenFehler("art")
    with get_session() as s:
        heute = s.exec(select(func.count()).select_from(GemeinsamRunde).where(
            GemeinsamRunde.von_user_id == user_id,
            GemeinsamRunde.erstellt_am >= datetime.utcnow() - timedelta(days=1))).one()
    if int(heute) >= RUNDEN_JE_TAG:
        raise RundenFehler("zu_viele_runden", 429)
    g = gemeinsam.gruppe_laden(user_id, mit)
    personen = len(g.personen)
    n = WISCH_TITEL if art == "wischen" else max(VETO_TITEL, personen + 1)
    typ = None if media_type == "any" else media_type
    antwort = gemeinsam.vorschlaege(user_id, stimmung=stimmung, media_type=typ, k=n,
                                    sprache=sprache, gruppe=g)
    ergebnisse = antwort.get("results") or []
    mindestens = 2 if art == "wischen" else personen + 1
    if len(ergebnisse) < mindestens:
        hinweise = antwort.get("hinweise") or []
        raise RundenFehler("zu_wenig") if not hinweise else _MitHinweis(hinweise[0])
    titel = [{
        "movie_id": it["movie_id"],
        "media_type": it.get("media_type", "movie"),
        "name": it.get("name") or "",
        "year": it.get("year"),
        "runtime_min": it.get("runtime_min"),
        "genres": list(it.get("genres") or [])[:3],
        "gemeinsam": it.get("gemeinsam"),
    } for it in ergebnisse[:n]]
    jetzt = datetime.utcnow()
    with _sperre, get_session() as s:
        for alt in s.exec(select(GemeinsamRunde).where(
                GemeinsamRunde.von_user_id == user_id, GemeinsamRunde.status == "offen")).all():
            alt.status, alt.geaendert_am = "abgebrochen", jetzt
            s.add(alt)
        r = GemeinsamRunde(art=art, von_user_id=user_id, mitglieder=_schluessel(g.ids),
                           media_type=media_type, titel_json=json.dumps(titel, ensure_ascii=False),
                           stimmen_json="{}", erstellt_am=jetzt, geaendert_am=jetzt,
                           laeuft_bis=jetzt + timedelta(hours=LAUFZEIT_STUNDEN))
        s.add(r)
        s.commit()
        s.refresh(r)
        rid = r.id
    log.info("Runde %s gestartet: %s, %d Personen, %d Titel", rid, art, personen, len(titel))
    return ansicht(user_id, rid, sprache)


class _MitHinweis(RundenFehler):
    """Zu wenige Vorschlaege, mit dem Grund aus gemeinsam.vorschlaege."""

    def __init__(self, hinweis: str):
        super().__init__("zu_wenig")
        self.hinweis = hinweis

    def text(self, sprache: Optional[str] = None) -> str:
        return self.hinweis


def _runde_fuer(s, user_id: int, rid: int) -> GemeinsamRunde:
    r = s.get(GemeinsamRunde, rid)
    # Fremde Runden sehen aus wie nicht vorhandene.
    if r is None or not _mitglied(r, user_id):
        raise RundenFehler("nicht_gefunden", 404)
    if _abgelaufen(r):
        r.status, r.geaendert_am = "abgelaufen", datetime.utcnow()
        s.add(r)
        s.commit()
        s.refresh(r)
    return r


def abstimmen(user_id: int, rid: int, movie_id: str, ja: Optional[bool] = None,
              sprache: Optional[str] = None) -> dict:
    """Wischen: ``ja`` True/False zu ``movie_id``. Veto: ``movie_id`` streichen
    (eine neue Wahl ersetzt die alte, solange die Runde laeuft)."""
    import gemeinsam
    if not gemeinsam.macht_mit(user_id):
        raise gemeinsam.GruppeFehler("nicht_freigegeben", 403)
    with _sperre, get_session() as s:
        r = _runde_fuer(s, user_id, rid)
        if r.status != "offen":
            raise RundenFehler("vorbei", 409)
        titel = _laden(r.titel_json, [])
        if movie_id not in {t["movie_id"] for t in titel}:
            raise RundenFehler("titel_fehlt")
        stimmen = _laden(r.stimmen_json, {})
        if r.art == "wischen":
            if ja is None:
                raise RundenFehler("ohne_ja")
            eigene = stimmen.get(str(user_id))
            eigene = eigene if isinstance(eigene, dict) else {}
            eigene[movie_id] = bool(ja)
            stimmen[str(user_id)] = eigene
        else:
            stimmen[str(user_id)] = movie_id
        r.stimmen_json = json.dumps(stimmen)
        r.geaendert_am = datetime.utcnow()
        vorher = r.status
        _auswerten(r)
        _nach_auswertung(s, r, vorher)
        s.add(r)
        s.commit()
    return ansicht(user_id, rid, sprache)


def beenden(user_id: int, rid: int) -> dict:
    """Die startende Person beendet die Runde fuer alle; alle anderen
    verlassen sie nur fuer sich (ihre Stimmen verschwinden mit)."""
    with _sperre, get_session() as s:
        r = _runde_fuer(s, user_id, rid)
        if r.status != "offen":
            return {"ok": True}
        if r.von_user_id == user_id:
            r.status = "abgebrochen"
        else:
            _person_aus_runde(r, user_id)
            vorher = "offen"
            _auswerten(r)
            _nach_auswertung(s, r, vorher)
        r.geaendert_am = datetime.utcnow()
        s.add(r)
        s.commit()
    return {"ok": True}


def _person_aus_runde(r: GemeinsamRunde, user_id: int) -> None:
    r.mitglieder = _schluessel(u for u in _ids(r.mitglieder) if u != user_id)
    stimmen = _laden(r.stimmen_json, {})
    stimmen.pop(str(user_id), None)
    r.stimmen_json = json.dumps(stimmen)
    if r.von_user_id == user_id:
        r.von_user_id = None


# ---------------------------------------------------------------------------
# Ansichten
# ---------------------------------------------------------------------------

def _person(uid: int, user_id: int, namen: dict, sprache: Optional[str]) -> dict:
    import gemeinsam
    return {"id": uid, "ich": uid == user_id,
            "name": gemeinsam._t("ich", sprache) if uid == user_id else namen.get(uid, f"#{uid}")}


def _ansicht(r: GemeinsamRunde, user_id: int, namen: dict, sprache: Optional[str],
             voll: bool) -> dict:
    titel = _laden(r.titel_json, [])
    stimmen = _laden(r.stimmen_json, {})
    mitglieder = _ids(r.mitglieder)
    personen = [dict(_person(u, user_id, namen, sprache),
                     fertig=r.status != "offen" or _fertig_fuer(r, titel, stimmen, u))
                for u in mitglieder]
    ergebnis = None
    if r.ergebnis:
        ergebnis = next((dict(t) for t in titel if t["movie_id"] == r.ergebnis), None)
    out = {
        "id": r.id, "art": r.art, "status": r.status, "media_type": r.media_type,
        "von": _person(r.von_user_id, user_id, namen, sprache) if r.von_user_id else None,
        "ich_starte": r.von_user_id == user_id,
        "personen": personen,
        "ich_fertig": _fertig_fuer(r, titel, stimmen, user_id),
        "ergebnis": ergebnis, "ergebnis_art": r.ergebnis_art,
        "laeuft_bis": r.laeuft_bis.isoformat() + "Z",
        "anzahl_titel": len(titel),
    }
    if voll:
        eigene = stimmen.get(str(user_id))
        for t in titel:
            if r.art == "wischen":
                t["meine_stimme"] = eigene.get(t["movie_id"]) if isinstance(eigene, dict) else None
            else:
                t["gestrichen"] = eigene == t["movie_id"]
        out["titel"] = titel
    return out


def ansicht(user_id: int, rid: int, sprache: Optional[str] = None) -> dict:
    """Die Runde aus Sicht von ``user_id``: alle Titel, die eigenen Stimmen,
    wer fertig ist - nie die Stimmen der anderen."""
    sprache = texte.normalisieren(sprache) or texte.aktuell()
    with get_session() as s:
        r = _runde_fuer(s, user_id, rid)
        s.expunge(r)
    namen = _namen(_ids(r.mitglieder) + ([r.von_user_id] if r.von_user_id else []))
    return _ansicht(r, user_id, namen, sprache, voll=True)


def meine(user_id: int, sprache: Optional[str] = None) -> list[dict]:
    """Offene Runden der Person und solche, die vor kurzem fertig wurden
    (damit alle das Ergebnis sehen), neueste zuerst - ohne Titel."""
    sprache = texte.normalisieren(sprache) or texte.aktuell()
    jetzt = datetime.utcnow()
    with get_session() as s:
        rows = s.exec(select(GemeinsamRunde).where(
            GemeinsamRunde.mitglieder.like(f"%-{int(user_id)}-%"),
            GemeinsamRunde.geaendert_am >= jetzt - timedelta(hours=LAUFZEIT_STUNDEN + 1))
            .order_by(GemeinsamRunde.erstellt_am.desc())).all()
        out_rows = []
        for r in rows:
            if _abgelaufen(r):
                r.status, r.geaendert_am = "abgelaufen", jetzt
                s.add(r)
                s.commit()
                s.refresh(r)
            if r.status == "offen" or (
                    r.status == "fertig"
                    and r.geaendert_am >= jetzt - timedelta(minutes=ERGEBNIS_SICHTBAR_MIN)):
                s.expunge(r)
                out_rows.append(r)
    ids: list[int] = []
    for r in out_rows:
        ids += _ids(r.mitglieder) + ([r.von_user_id] if r.von_user_id else [])
    namen = _namen(sorted(set(ids)))
    return [_ansicht(r, user_id, namen, sprache, voll=False) for r in out_rows]


def offene_einladungen(user_id: int) -> int:
    """Fuer /auth/me: offene Runden, in denen die Person noch nicht fertig ist."""
    jetzt = datetime.utcnow()
    with get_session() as s:
        rows = s.exec(select(GemeinsamRunde).where(
            GemeinsamRunde.status == "offen", GemeinsamRunde.laeuft_bis >= jetzt,
            GemeinsamRunde.mitglieder.like(f"%-{int(user_id)}-%"))).all()
    return sum(1 for r in rows
               if not _fertig_fuer(r, _laden(r.titel_json, []), _laden(r.stimmen_json, {}), user_id))


# ---------------------------------------------------------------------------
# Fairness: "Heute ist Ben dran"
# ---------------------------------------------------------------------------

def abend_merken(mitglieder: Iterable[int], movie_id: str, s=None) -> None:
    """Gemeinsam ausgewaehlt (Runde) oder gesehen (gemeinsam_gesehen). Derselbe
    Titel derselben Gruppe innerhalb ABEND_DOPPELT_TAGE zaehlt einmal."""
    schluessel = _schluessel(mitglieder, sortiert=True)
    if len(_ids(schluessel)) < 2 or not movie_id:
        return

    def _in(sess):
        schon = sess.exec(select(GemeinsamAbend.id).where(
            GemeinsamAbend.mitglieder == schluessel, GemeinsamAbend.movie_id == movie_id,
            GemeinsamAbend.datum >= datetime.utcnow() - timedelta(days=ABEND_DOPPELT_TAGE))).first()
        if schon is None:
            sess.add(GemeinsamAbend(mitglieder=schluessel, movie_id=movie_id))

    if s is not None:
        _in(s)
        return
    with get_session() as sess:
        _in(sess)
        sess.commit()


def wer_ist_dran(g) -> Optional[dict]:
    """Wessen Geschmack kam bei den letzten Abenden DIESER Gruppe am seltensten
    zum Zug? Je Abend "gewinnt", zu wem der Titel am besten passte (bei
    Gleichstand niemand). Am wenigsten Gewinne ist dran; bei Gleichstand, wer
    am laengsten nicht dran war. None ohne Abende oder mit weniger als zwei
    Profilen. Antwort: {"id", "abende"} - den Namen setzt der Aufrufer."""
    from embeddings import passung_prozent
    bewertbar = g.bewertbar
    if len(bewertbar) < 2:
        return None
    with get_session() as s:
        abende = s.exec(select(GemeinsamAbend.movie_id).where(
            GemeinsamAbend.mitglieder == _schluessel(g.ids, sortiert=True))
            .order_by(GemeinsamAbend.datum.desc()).limit(FAIR_ABENDE)).all()
    gewinne = {p.id: 0 for p in bewertbar}
    zuletzt: dict[int, int] = {}          # Index des juengsten Gewinns (0 = neuester Abend)
    gezaehlt = 0
    for i, mid in enumerate(abende):
        werte = [(p.id, passung_prozent(p.sims[mid])) for p in bewertbar if mid in p.sims]
        if len(werte) < 2:
            continue
        gezaehlt += 1
        hoechster = max(w for _, w in werte)
        oben = [pid for pid, w in werte if w == hoechster]
        if len(oben) != 1:
            continue
        gewinne[oben[0]] += 1
        zuletzt.setdefault(oben[0], i)
    if not gezaehlt:
        return None
    wenigste = min(gewinne.values())
    kandidaten = [p for p in bewertbar if gewinne[p.id] == wenigste]
    # Nie gewonnen = am laengsten her; sonst der aelteste juengste Gewinn.
    kandidaten.sort(key=lambda p: zuletzt.get(p.id, len(abende) + 1), reverse=True)
    if len(kandidaten) > 1 and zuletzt.get(kandidaten[0].id) == zuletzt.get(kandidaten[1].id):
        return None
    return {"id": kandidaten[0].id, "abende": gezaehlt}


# ---------------------------------------------------------------------------
# Aussteigen, Konto entfernen, Aufraeumen
# ---------------------------------------------------------------------------

def person_entfernen(s, user_id: int) -> None:
    """Die Person verlaesst "Gemeinsam schauen" oder ihr Konto verschwindet
    (in der Sitzung ``s`` des Aufrufers, der committet): aus offenen Runden
    heraus samt Stimmen; beendete Runden und gemerkte Abende mit ihr weg."""
    muster = f"%-{int(user_id)}-%"
    s.exec(delete(GemeinsamAbend).where(GemeinsamAbend.mitglieder.like(muster)))
    # Ohne _sperre: die Sitzung des Aufrufers haelt hier womoeglich schon die
    # Schreibsperre von SQLite, und eine gleichzeitige Stimme (mit _sperre)
    # wartete sonst auf sie - und sie auf die Stimme.
    for r in s.exec(select(GemeinsamRunde).where(GemeinsamRunde.mitglieder.like(muster))).all():
        if not _mitglied(r, user_id):
            continue
        if r.status != "offen":
            s.delete(r)
            continue
        _person_aus_runde(r, user_id)
        _auswerten(r)
        r.geaendert_am = datetime.utcnow()
        s.add(r)
    # Die startende Person einer Runde, in der sie selbst nicht (mehr) steht.
    for r in s.exec(select(GemeinsamRunde).where(GemeinsamRunde.von_user_id == user_id)).all():
        r.von_user_id = None
        s.add(r)


def konten_ids(s) -> set[int]:
    """Alle Konto-IDs, die in Runden und Abenden vorkommen (konten.reste_entfernen)."""
    out: set[int] = set()
    for m in s.exec(select(GemeinsamRunde.mitglieder)).all():
        out.update(_ids(m))
    for v in s.exec(select(GemeinsamRunde.von_user_id).distinct()).all():
        if v is not None:
            out.add(int(v))
    for m in s.exec(select(GemeinsamAbend.mitglieder).distinct()).all():
        out.update(_ids(m))
    return out


def aufraeumen() -> int:
    """Fuer die Nacht (cron.job_prune_stale): Runden einen Tag nach ihrem
    Ende, Abende nach ABEND_TAGE."""
    jetzt = datetime.utcnow()
    with get_session() as s:
        runden = s.exec(delete(GemeinsamRunde).where(
            GemeinsamRunde.laeuft_bis < jetzt - timedelta(days=1))).rowcount or 0
        abende = s.exec(delete(GemeinsamAbend).where(
            GemeinsamAbend.datum < jetzt - timedelta(days=ABEND_TAGE))).rowcount or 0
        s.commit()
    return int(runden) + int(abende)
