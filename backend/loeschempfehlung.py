"""CinematekAI — Loeschempfehlung (nur Admins): Filme, ganze Serien und
einzelne Staffeln, die vermutlich niemand mehr braucht.

Nur ein Hinweis. Geloescht wird nie automatisch, und es gibt keinen
Loeschaufruf an Jellyfin, Radarr oder Sonarr - die Seite verlinkt den Titel in
Jellyfin und, wenn deren Adressen eingetragen sind, in Radarr (Filme) bzw.
Sonarr (Serien). Dort loescht der Admin von Hand; in Radarr/Sonarr samt
Dateien, sonst laedt es einen ueberwachten Titel womoeglich wieder herunter.

Grundlage sind nur die CinematekAI-Konten (Jellyfin-Konten ohne Zustimmung
bleiben aussen vor; die Seite nennt die Zahl). Ein Titel ist Kandidat, wenn
  * er seit mehr als SCHONFRIST_TAGE in der Bibliothek ist,
  * ihn niemand, der ihn sehen darf, in den letzten UNGESEHEN_TAGE gesehen hat,
  * niemand ihn als Favorit, auf der Merkliste, gut bewertet oder gerade
    angefangen hat (diese Ausschluesse wirken still),
  * und er niemandem gut passt (beste Passung unter PASSUNG_SCHWELLE; ohne
    Passungswert keine Aussage, also kein Kandidat).
  * Wer ihn in den letzten ANFRAGE_SCHUTZ_TAGE ueber Seerr angefragt hat,
    wartet vielleicht noch darauf - solche Titel fallen still heraus. Aeltere
    Anfragen markieren den Eintrag nur ("angefragt", ohne wer und wann).

Einzelne Staffeln (eigene Kategorie "staffeln") nur bei Serien, die als
Ganzes bleiben, die seit mehr als SCHONFRIST_TAGE in der Bibliothek sind und
die mindestens UNTERSCHEIDUNG_AB Konten sehen duerfen - bei weniger verriete
die Liste, in welcher Staffel genau eine bestimmte Person steckt. Favorit,
Merkliste, gute Bewertung, "Weiter oder weg?" = weiter und eine juengere
Seerr-Anfrage schuetzen die ganze Serie. Eine Staffel braucht noch, wer
  * eine Folge daraus in den letzten UNGESEHEN_TAGE gesehen hat (oder ohne
    Datum - im Zweifel behalten),
  * in dieser oder einer frueheren Staffel steckt, also sie noch vor sich hat
    (wer in Staffel 4 ist, braucht 4 und 5; angefangen zaehlt schon eine halb
    geschaute Folge). Wer gerade eine fruehere Staffel (noch einmal) schaut,
    braucht alles ab dort. Das gilt nicht mehr, wenn die Person seit mehr als
    STAFFEL_PAUSE_TAGE nicht weiterschaut - gezaehlt fruehestens ab dem Tag,
    an dem ihre naechste Staffel da war - oder "Weiter oder weg?" mit "weg"
    beantwortet hat,
  * oder die Serie noch nicht angefangen hat und sie ihr gut passt (ohne
    Passungswert bei vorhandenem Profil: keine Aussage, keine Vorschlaege).
Vorgeschlagen werden Staffeln, die niemand mehr braucht und deren juengste
Folge laenger als SCHONFRIST_TAGE da ist. Braucht niemand irgendeine Staffel,
waere das die ganze Serie - das entscheidet die Regel fuer ganze Serien (sie
behaelt etwa eine Serie, die jemandem gut passt), also keine Staffeln.

Was die Seite zeigt, ist zusammengefasst: Kategorien statt Zahlen je Person,
kein Datum, kein "wer". Bei weniger als UNTERSCHEIDUNG_AB Konten fallen auch
"nie gesehen" und "lange her" zu einer Kategorie zusammen - bei zwei Konten
wuesste der Admin sonst, was die andere Person vor Jahren geschaut hat. Das
gilt auch je Titel: Duerfen ihn weniger als UNTERSCHEIDUNG_AB Konten sehen,
steht er in der zusammengefassten Kategorie.
Gezeigt werden nur Titel, die der Admin selbst sehen darf. Gerechnet wird bei
jedem Abruf; nichts davon landet in einem Zwischenspeicher oder in /metrics.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

from sqlmodel import delete, select

import sichtbarkeit
from urllib.parse import quote

import settings
from database import (LoeschBehalten, Movie, SeerrAnfrage, Series, SeriesProgress, Staffel, StaffelStand,
                      User, Watchlist, WatchState, get_session)

log = logging.getLogger("cinematekai.loeschempfehlung")

SCHONFRIST_TAGE = 183           # etwa 6 Monate in der Bibliothek
UNGESEHEN_TAGE = 365            # 12 Monate von niemandem gesehen
PASSUNG_SCHWELLE = 35           # beste Passung (Prozent) darunter = passt niemandem gut
GUT_BEWERTET_AB = 7.0           # Bewertung ab hier = behalten
UNTERSCHEIDUNG_AB = 3           # erst ab so vielen Konten "nie" und "lange her" getrennt
ANFRAGE_SCHUTZ_TAGE = 365       # in Seerr juenger angefragt = nicht vorschlagen
SEERR_ABGELEHNT = 3             # Status einer abgelehnten Anfrage (wie seerr.ABGELEHNT)
MAX_JE_KATEGORIE = 100
STAFFEL_PAUSE_TAGE = 183            # etwa 6 Monate nicht weitergeschaut = steckt nicht mehr "mittendrin"


def _passung(konten: list[int]) -> dict[int, dict]:
    """Passungswerte je Konto (Prozent); leeres dict = kein Profil."""
    from embeddings import profile_all_similarities, passung_prozent
    out = {}
    for uid in konten:
        try:
            sims = profile_all_similarities(uid)
        except Exception as e:
            log.warning("Loeschempfehlung: Passung fuer ein Konto nicht verfuegbar: %s", e)
            sims = {}
        out[uid] = {i: passung_prozent(v) for i, v in (sims or {}).items()}
    return out


def berechnen(admin_id: int) -> dict:
    jetzt = datetime.utcnow()
    schonfrist = jetzt - timedelta(days=SCHONFRIST_TAGE)
    grenze = jetzt - timedelta(days=UNGESEHEN_TAGE)
    pause_grenze = jetzt - timedelta(days=STAFFEL_PAUSE_TAGE)
    anfrage_grenze = jetzt - timedelta(days=ANFRAGE_SCHUTZ_TAGE)
    with get_session() as s:
        konten = list(s.exec(select(User.id)).all())
        behalten = {b.item_id for b in s.exec(select(LoeschBehalten)).all()}
        filme = s.exec(select(Movie)).all()
        serien = s.exec(select(Series)).all()
        ws = s.exec(select(WatchState)).all()
        sp = s.exec(select(SeriesProgress)).all()
        merk = {(w.user_id, w.item_id) for w in s.exec(select(Watchlist)).all()}
        staffeln = s.exec(select(Staffel)).all()
        staffel_staende = s.exec(select(StaffelStand)).all()
        # Seerr-Anfragen (die Tabelle ist leer, solange kein Seerr-Schluessel
        # eingetragen ist): juengste je Titel, abgelehnte zaehlen nicht.
        anfragen: dict[tuple[str, str], datetime] = {}
        for a in s.exec(select(SeerrAnfrage).where(SeerrAnfrage.status != SEERR_ABGELEHNT)).all():
            if a.tmdb_id and a.angefragt_am:
                k = (a.media_type, str(a.tmdb_id))
                am = a.angefragt_am.replace(tzinfo=None)
                anfragen[k] = max(anfragen.get(k, am), am)
        for x in (*filme, *serien):
            s.expunge(x)

    adressen = verwaltung_adressen()
    ausstehend = [uid for uid in konten if sichtbarkeit.ausstehend(uid)]
    antwort = {"konten": len(konten), "ausstehend": len(ausstehend),
               "kriterien": {"schonfrist_monate": round(SCHONFRIST_TAGE / 30.5),
                             "ungesehen_monate": round(UNGESEHEN_TAGE / 30.5),
                             "passung_unter": PASSUNG_SCHWELLE,
                             "staffel_pause_monate": round(STAFFEL_PAUSE_TAGE / 30.5),
                             # None: keine Seerr-Anfragen bekannt, Kriterium entfaellt
                             "anfrage_monate": round(ANFRAGE_SCHUTZ_TAGE / 30.5) if anfragen else None},
               "getrennt": len(konten) >= UNTERSCHEIDUNG_AB,
               "verwaltung": {"radarr": bool(adressen["radarr"]), "sonarr": bool(adressen["sonarr"])},
               "kategorien": [], "behalten": []}
    sichten = {uid: sichtbarkeit.laden(uid) for uid in konten}
    admin_sicht = sichten.get(admin_id) or sichtbarkeit.laden(admin_id)

    # "Behalten" zeigt nur, was der Admin sehen darf - wie die Liste selbst.
    for x in filme:
        if x.id in behalten and admin_sicht.film(x.id):
            antwort["behalten"].append(_eintrag(x, "movie", adressen))
    for x in serien:
        if x.id in behalten and admin_sicht.serie(x.id):
            antwort["behalten"].append(_eintrag(x, "series", adressen))
    serie_von = {x.id: x for x in serien}
    staffeln_je: dict[str, dict[int, Staffel]] = {}
    for st in staffeln:
        staffeln_je.setdefault(st.series_id, {})[st.season] = st
        x = serie_von.get(st.series_id)
        if (st.season_id and st.season_id in behalten and x is not None and admin_sicht.serie(x.id)
                and st.season_id not in {e["id"] for e in antwort["behalten"]}):
            antwort["behalten"].append(_staffel_eintrag(x, st, adressen))
    antwort["behalten"].sort(key=lambda e: (e["name"].lower(), e.get("staffel") or 0))
    if ausstehend:
        # Ohne Abgleich fehlt der Sehstand dieser Konten - lieber gar keine
        # Empfehlung als eine, die ihren Lieblingsfilm vorschlaegt.
        return antwort

    ws_je = {}
    for w in ws:
        ws_je.setdefault(w.movie_id, []).append(w)
    sp_je = {}
    for p in sp:
        sp_je.setdefault(p.series_id, []).append(p)
    passung = _passung(konten)

    nie, lange, klein = [], [], []
    serien_kandidaten: set[str] = set()
    for typ, titel in (("movie", filme), ("series", serien)):
        for x in titel:
            if x.id in behalten or not x.date_added or x.date_added.replace(tzinfo=None) > schonfrist:
                continue
            if not _sichtbar(admin_sicht, typ, x.id):
                continue
            # Publikum: wer den Titel sehen darf. Wer nicht, zaehlt weder als
            # "nicht gesehen" noch als "passt nicht".
            publikum = [uid for uid in konten if _sichtbar(sichten[uid], typ, x.id)]
            if not publikum:
                continue
            if any((uid, x.id) in merk for uid in publikum):
                continue
            zeilen = [z for z in (ws_je if typ == "movie" else sp_je).get(x.id, []) if z.user_id in publikum]
            if typ == "movie":
                halten = any(z.is_favorite or (z.user_rating is not None and z.user_rating >= GUT_BEWERTET_AB)
                             or (z.playback_position_ticks > 0 and not z.played) for z in zeilen)
                gesehen = [z for z in zeilen if z.played or z.play_count > 0]
            else:
                halten = any(z.is_favorite or z.state == "watching" or z.coq_entscheidung == "keep"
                             or (z.user_rating is not None and z.user_rating >= GUT_BEWERTET_AB)
                             for z in zeilen)
                gesehen = [z for z in zeilen if z.episodes_watched > 0
                           or z.state in ("completed", "watching", "abandoned")]
            if halten:
                continue
            if any(z.last_played is None or z.last_played.replace(tzinfo=None) >= grenze for z in gesehen):
                # Gesehen ohne Datum zaehlt als "vielleicht kuerzlich" - im Zweifel behalten.
                continue
            werte = [passung[uid][x.id] for uid in publikum if passung[uid] and x.id in passung[uid]]
            mit_profil = [uid for uid in publikum if passung[uid]]
            if not werte or len(werte) < len(mit_profil) or max(werte) >= PASSUNG_SCHWELLE:
                continue
            angefragt_am = anfragen.get((typ, str(x.tmdb_id))) if x.tmdb_id else None
            if angefragt_am is not None and angefragt_am >= anfrage_grenze:
                continue
            eintrag = _eintrag(x, typ, adressen)
            if typ == "series":
                serien_kandidaten.add(x.id)
            if angefragt_am is not None:
                eintrag["angefragt"] = True
            if len(publikum) < UNTERSCHEIDUNG_AB:
                # Kleines Publikum (z. B. ein Titel, den nur Admin und eine
                # weitere Person sehen duerfen): "lange her" verriete, dass
                # genau diese Person ihn einmal geschaut hat.
                klein.append(eintrag)
            else:
                (lange if gesehen else nie).append(eintrag)

    def ordnen(liste):
        return sorted(liste, key=lambda e: (-(e["laufzeit_min"] or 0), e["name"].lower()))[:MAX_JE_KATEGORIE]

    if antwort["getrennt"]:
        antwort["kategorien"] = [{"art": "nie_gesehen", "titel": ordnen(nie)},
                                 {"art": "lange_her", "titel": ordnen(lange)}]
        if klein:
            antwort["kategorien"].append({"art": "nicht_gesehen", "titel": ordnen(klein)})
    else:
        antwort["kategorien"] = [{"art": "nicht_gesehen", "titel": ordnen(nie + lange + klein)}]

    staende_je: dict[str, dict[int, dict[int, StaffelStand]]] = {}
    for z in staffel_staende:
        staende_je.setdefault(z.series_id, {}).setdefault(z.user_id, {})[z.season] = z
    vorschlaege: list[list[dict]] = []
    schon_da: set[str] = set()
    for x in serien:
        if x.id in behalten or x.id in serien_kandidaten:
            continue
        if not x.date_added or x.date_added.replace(tzinfo=None) > schonfrist or not admin_sicht.serie(x.id):
            continue
        publikum = [uid for uid in konten if sichten[uid].serie(x.id)]
        angefragt_am = anfragen.get(("series", str(x.tmdb_id))) if x.tmdb_id else None
        if angefragt_am is not None and angefragt_am >= anfrage_grenze:
            continue
        nummern = _staffel_vorschlag(x.id, publikum, staffeln_je.get(x.id, {}), staende_je.get(x.id, {}),
                                     [z for z in sp_je.get(x.id, []) if z.user_id in publikum],
                                     merk, passung, behalten,
                                     schonfrist=schonfrist, grenze=grenze, pause_grenze=pause_grenze)
        gruppe = []
        for nr in nummern:
            eintrag = _staffel_eintrag(x, staffeln_je[x.id][nr], adressen)
            if eintrag["id"] in schon_da:
                continue        # dieselbe Staffel-ID zweimal: nur einmal zeigen
            schon_da.add(eintrag["id"])
            if angefragt_am is not None:
                eintrag["angefragt"] = True
            gruppe.append(eintrag)
        if gruppe:
            vorschlaege.append(gruppe)
    if vorschlaege:
        # Wie die anderen Kategorien: das Groesste zuerst - hier je Serie (alle
        # ihre freien Staffeln zusammen), die Staffeln einer Serie beieinander.
        vorschlaege.sort(key=lambda g: (-sum(e["laufzeit_min"] or 0 for e in g), g[0]["name"].lower()))
        titel = [e for g in vorschlaege for e in g]
        antwort["kategorien"].append({"art": "staffeln", "titel": titel[:MAX_JE_KATEGORIE]})
    return antwort


def _zeit(t: Optional[datetime]) -> Optional[datetime]:
    return t.replace(tzinfo=None) if t is not None else None


def _staffel_vorschlag(series_id: str, publikum: list[int], staffeln: dict[int, Staffel],
                       stand: dict[int, dict[int, StaffelStand]], sp_zeilen: list[SeriesProgress],
                       merk: set, passung: dict[int, dict], behalten: set, *,
                       schonfrist: datetime, grenze: datetime, pause_grenze: datetime) -> list[int]:
    """Staffelnummern, die niemand aus ``publikum`` mehr braucht (Regeln im
    Kopf der Datei). Leer heisst: keine Vorschlaege fuer diese Serie."""
    staffeln = {nr: st for nr, st in staffeln.items() if st.folgen > 0}
    if len(publikum) < UNTERSCHEIDUNG_AB or len(staffeln) < 2:
        # Wenige Konten: verriete, wo genau eine Person steht. Eine einzige
        # Staffel waere die ganze Serie - das entscheidet die Serien-Regel.
        return []
    if any((uid, series_id) in merk for uid in publikum):
        return []
    if any(z.is_favorite or z.coq_entscheidung == "keep"
           or (z.user_rating is not None and z.user_rating >= GUT_BEWERTET_AB) for z in sp_zeilen):
        return []
    if any(uid not in stand for uid in publikum):
        # Sehstand je Staffel fehlt (etwa vor dem ersten naechtlichen Abgleich):
        # keine Aussage, also keine Vorschlaege.
        return []
    sp_von = {z.user_id: z for z in sp_zeilen}
    gebraucht: set[int] = set()
    for uid in publikum:
        st = {nr: z for nr, z in stand[uid].items() if nr in staffeln}
        # Kuerzlich (oder ohne Datum) gesehene Staffeln bleiben - wie bei Filmen.
        for nr, z in st.items():
            if z.gesehen_ohne_datum or (z.zuletzt is not None and _zeit(z.zuletzt) >= grenze):
                gebraucht.add(nr)
        # Angefangen ist schon eine halb geschaute Folge (Datum, aber nicht "gesehen").
        angefangen = [nr for nr, z in st.items() if z.gesehen > 0 or z.zuletzt is not None]
        if not angefangen:
            # Noch nicht angefangen: braucht alles, wenn die Serie gut passt.
            # Ohne Profil keine Aussage ueber diese Person (wie bei ganzen
            # Titeln); mit Profil, aber ohne Wert: keine Aussage zur Serie.
            if not passung[uid]:
                continue
            wert = passung[uid].get(series_id)
            if wert is None:
                return []
            if wert >= PASSUNG_SCHWELLE:
                gebraucht |= set(staffeln)
            continue
        # Angefangen: Wo steht die Person? In der weitesten angefangenen
        # Staffel - oder in der naechsten, wenn die fertig ist.
        weiteste = max(angefangen)
        if st[weiteste].gesehen >= st[weiteste].folgen:
            spaeter = [nr for nr in staffeln if nr > weiteste]
            aktuell = min(spaeter) if spaeter else None
        else:
            aktuell = weiteste
        sp = sp_von.get(uid)
        zeiten = [_zeit(z.zuletzt) for z in stand[uid].values() if z.zuletzt is not None]
        if sp is not None and sp.last_played is not None:
            zeiten.append(_zeit(sp.last_played))
        if aktuell is not None and staffeln[aktuell].hinzugefuegt is not None:
            # Weiterschauen ging erst, als die naechste Staffel da war.
            zeiten.append(_zeit(staffeln[aktuell].hinzugefuegt))
        # Ohne jedes Datum: unklar, wie lange her - im Zweifel "schaut noch".
        pausiert = bool(zeiten) and max(zeiten) < pause_grenze
        weg = (sp is not None and sp.coq_entscheidung == "drop"
               and (sp.episodes_watched or 0) <= (sp.coq_folgen or 0))
        if pausiert or weg:
            continue
        # Wer gerade eine fruehere Staffel (noch einmal) schaut oder
        # zurueckgesprungen ist, braucht alles ab dort - auch wenn er alles
        # schon einmal gesehen hat.
        kuerzlich = [nr for nr, z in st.items() if z.zuletzt is not None and _zeit(z.zuletzt) >= pause_grenze]
        ab = min([nr for nr in (aktuell, min(kuerzlich, default=None)) if nr is not None], default=None)
        if ab is None:
            continue        # alles gesehen, was da ist, und nichts davon kuerzlich
        gebraucht |= {nr for nr in staffeln if nr >= ab}
    frei = [nr for nr in sorted(staffeln) if nr not in gebraucht]
    if len(frei) == len(staffeln):
        # Braucht niemand irgendeine Staffel, ist das die ganze Serie - und die
        # hat die Serien-Regel behalten (etwa weil sie jemandem gut passt).
        return []
    return [nr for nr in frei
            if staffeln[nr].season_id and staffeln[nr].season_id not in behalten
            and staffeln[nr].hinzugefuegt is not None and _zeit(staffeln[nr].hinzugefuegt) <= schonfrist]


def _sichtbar(sicht, typ: str, item_id: str) -> bool:
    return sicht.film(item_id) if typ == "movie" else sicht.serie(item_id)


def verwaltung_adressen() -> dict[str, str]:
    """Browser-Adressen von Radarr und Sonarr aus den Einstellungen ("" = keine)."""
    return {d: (settings.get(d).get("url") or "").strip().rstrip("/") for d in ("radarr", "sonarr")}


def verwaltung_link(x, typ: str, adressen: dict[str, str]) -> Optional[str]:
    """Link zum Titel in Radarr (Filme) bzw. Sonarr (Serien), None ohne Adresse.

    Radarr: Die Filmseite heisst /movie/<TMDB-ID> (der "titleSlug" ist dort
    die TMDB-ID; geprueft an Radarr 7). Verwaltet Radarr den Film nicht,
    meldet die Seite "nicht gefunden" - dann genuegt Loeschen in Jellyfin.
    Sonarr (geprueft an Sonarr 4): Der Slug einer Serie kommt aus Sonarrs eigenen
    Metadaten und laesst sich ohne API-Schluessel nicht ermitteln - die Suche
    /add/new?term=tvdb:<id> zeigt genau diese Serie, und ein Treffer, der
    schon in Sonarr ist, fuehrt mit einem Klick auf ihre Seite. Ohne ID
    suchen beide nach dem Namen.
    """
    if typ == "movie":
        basis = adressen.get("radarr")
        if not basis:
            return None
        if x.tmdb_id and str(x.tmdb_id).isdigit():
            return f"{basis}/movie/{x.tmdb_id}"
        return f"{basis}/add/new?term={quote(x.name or '', safe='')}"
    basis = adressen.get("sonarr")
    if not basis:
        return None
    tvdb = getattr(x, "tvdb_id", None)
    if tvdb and str(tvdb).isdigit():
        return f"{basis}/add/new?term={quote('tvdb:' + str(tvdb), safe=':')}"
    return f"{basis}/add/new?term={quote(x.name or '', safe='')}"


def _eintrag(x, typ: str, adressen: Optional[dict[str, str]] = None) -> dict:
    from main import oeffentlicher_link
    if typ == "movie":
        laufzeit, folgen = x.runtime_min, None
    else:
        folgen = x.episode_count or None
        laufzeit = (x.runtime_min_avg or 0) * (x.episode_count or 0) or None
    return {"id": x.id, "name": x.name, "year": x.year, "media_type": typ,
            "laufzeit_min": laufzeit, "folgen": folgen, "link": oeffentlicher_link(x.id),
            "verwaltung_link": verwaltung_link(x, typ, adressen or {})}


def _staffel_eintrag(x: Series, st: Staffel, adressen: Optional[dict[str, str]] = None) -> dict:
    """Eine Staffel in der Liste: Name und Jahr der Serie, Bild der Serie,
    Link auf die Staffel in Jellyfin und auf die Serie in Sonarr (dort wird
    die Staffel nicht mehr ueberwacht und ihre Dateien geloescht)."""
    from main import oeffentlicher_link
    return {"id": st.season_id, "name": x.name, "year": x.year, "media_type": "season", "staffel": st.season,
            "laufzeit_min": st.laufzeit_min, "folgen": st.folgen, "link": oeffentlicher_link(st.season_id),
            "verwaltung_link": verwaltung_link(x, "series", adressen or {}), "bild_id": x.id}


def behalten(item_id: str, media_type: str) -> None:
    with get_session() as s:
        if s.get(LoeschBehalten, item_id) is None:
            s.add(LoeschBehalten(item_id=item_id, media_type=media_type))
            s.commit()


def nicht_mehr_behalten(item_id: str) -> None:
    with get_session() as s:
        s.exec(delete(LoeschBehalten).where(LoeschBehalten.item_id == item_id))
        s.commit()


def titel_bekannt(item_id: str) -> Optional[str]:
    """"movie" / "series" / "season", wenn es den Titel gibt, sonst None."""
    with get_session() as s:
        if s.get(Movie, item_id):
            return "movie"
        if s.get(Series, item_id):
            return "series"
        if s.exec(select(Staffel.season).where(Staffel.season_id == item_id)).first() is not None:
            return "season"
    return None
