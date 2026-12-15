"""CinematekAI — Gemeinsam schauen: Vorschlaege fuer mehrere Konten.

Zwei bis sechs Personen wollen zusammen etwas schauen. CinematekAI kennt fuer
jede Person schon den Passungswert jedes Titels (embeddings.
profile_all_similarities, dieselbe Zahl wie auf den Karten). Fuer die Gruppe
werden diese Werte zusammengefuehrt, nicht die Geschmacksprofile gemittelt:
der Mittelpunkt zwischen "Horror" und "Liebeskomoedie" ist kein Film, den
eine der beiden Personen sehen will.

Regeln:
  * Mitmachen ist freiwillig (User.gemeinsam). Wer Gruppenvorschlaege
    abruft, muss selbst mitmachen, und auswaehlbar ist nur, wer ebenfalls
    mitmacht. Schaltet jemand ab, ist er sofort aus jeder Gruppe heraus.
  * Infrage kommen nur Titel, die ALLE sehen duerfen (Schnittmenge der
    Sichtbarkeit), die NIEMAND schon gesehen und niemand ausgeblendet hat.
  * Gemeinsamer Wert = halb Durchschnitt, halb schwaechster Wert. Der reine
    Durchschnitt setzte in der Vorschau einen Titel mit 72 % und 0 % (Wert 36)
    vor einen mit 24 % und 44 % (Wert 34) — einseitig vor fair. So zaehlt
    mit, wie es der Person geht, zu der ein Titel am wenigsten passt.
  * Eine Schwelle gilt fuer den SCHWAECHSTEN Wert, damit niemand einen Film
    sieht, den er nicht mag. Sie sinkt in Stufen (SCHWELLEN), bis genug Titel
    uebrig sind; ab KNAPP_AB sagt ein Hinweis ehrlich, dass sich der Geschmack
    wenig ueberschneidet.
  * Personen ohne Geschmacksprofil zaehlen beim Wert nicht mit (ihre
    Sichtbarkeit und ihr Gesehenes schon). Ein Hinweis nennt sie.

Was ueber die anderen nach aussen geht (Oberflaeche, Sprachmodell), ist mit
Absicht wenig: Prozentwerte je gezeigtem Titel, im Chat ob jemand einen der
gezeigten Titel schon kennt, und eine grobe Geschmacksrichtung (belegte
Lieblings-Genres, Regie, Besetzung) ohne Titel und ohne Zahlen. Verlauf und
Bewertungen der anderen verlassen dieses Modul nicht. Favoriten nur, wenn
die Person "Zeig mal deinen Lieblingsfilm" fuer sich eingeschaltet hat
(persoenlich.py) - und dann nur als eigene Reihe auf /together
(``lieblinge``), nie im Chat und nie beim Sprachmodell.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta
from typing import Iterable, Optional

from sqlmodel import select, delete

import sichtbarkeit
import texte
from database import get_session, User, Movie, Series, RecommendationCache
from embeddings import (profile_all_similarities, passung_prozent, search_by_text,
                        normalize_user_query)
from user_profile import build_profile, _belegte_namen

log = logging.getLogger("cinematekai.gemeinsam")

# Neben der fragenden Person hoechstens so viele. Sechs Leute vor einem
# Fernseher sind schon viel; mehr macht jede Schwelle bedeutungslos.
MAX_MITSCHAUENDE = 5

# Mindestwert fuer die Person, zu der ein Titel am wenigsten passt — von
# streng nach locker. Genommen wird die hoechste Stufe, bei der genug Titel
# uebrig bleiben (siehe _auswahl).
SCHWELLEN = (50, 35, 20, 0)
KNAPP_AB = 20
# "Heute ist X dran": so wenig darf ein Titel fuer die anderen hoechstens passen.
FUER_UNTERGRENZE = 20

STANDARD_ANZAHL = 8

# Stimmung: so viele Treffer der Vektorsuche (praktisch die ganze Bibliothek -
# die Suche ist exakt und schnell). Mit 150 blieben im Test fuer zwei Personen
# nach "kennt noch niemand" kaum passende Titel, und "Science-Fiction" fand
# keinen einzigen Sci-Fi-Film mehr.
STIMMUNG_FENSTER = 2000
# Erreicht nichts die Schwelle der Stimmungssuche, so viele der naechsten
# Treffer als ungefaehre Vorschlaege (mit ehrlichem Hinweis).
STIMMUNG_RUECKFALL = 30

# Prozentwerte in Worten fuer das Sprachmodell: die Zahl selbst soll nicht
# in der Begruendung landen.
_STUFE_HOCH = 70
_STUFE_MITTEL = 40

# Ab diesem Wert gilt ein Titel in der einfachen Begruendung als "nah" an
# einer Person (gleich der strengsten Schwelle).
_NAH_AB = SCHWELLEN[0]

# Zwischengespeicherte KI-Begruendungen: Schluesselpraefix und Lebensdauer.
_CACHE_PRAEFIX = "gemeinsam:"
_CACHE_STUNDEN = 24

_T = {
    "de": {
        "ich": "du",
        "leer": "Wähle mindestens eine Person aus, mit der du schauen willst.",
        "zu_viele": "Höchstens {n} Personen zusätzlich zu dir.",
        "nicht_freigegeben": "Schalte „Gemeinsam schauen“ zuerst für dich selbst ein.",
        "unbekannt": "Mindestens eine ausgewählte Person macht bei „Gemeinsam schauen“ "
                     "nicht (mehr) mit.",
        "ohne_profil": "Für {namen} gibt es noch kein Geschmacksprofil – die Vorschläge "
                       "richten sich nach {nach}.",
        "ich_akk": "dich", "nach_ich": "dir", "nach_name": "{name}", "nach_andere": "den anderen",
        "niemand_profil": "Noch hat niemand von euch genug geschaut, um gemeinsame "
                          "Vorschläge zu berechnen.",
        "knapp": "Euer Geschmack überschneidet sich hier wenig – das sind die besten Kompromisse.",
        "leer_stimmung": "Zu dieser Stimmung gibt es nichts, das zu allen passt und noch "
                         "niemand gesehen hat.",
        "leer_alter": "Zu dieser Altersgrenze gibt es nichts, das zu allen passt.",
        "leer_alle": "Es gibt gerade keinen Titel, den alle sehen dürfen und noch niemand "
                     "kennt.",
        "alle_kennen": "Was zu „{stimmung}“ passt, kennt schon jemand von euch.",
        "ungefaehr": "Nichts trifft „{stimmung}“ genau – das kommt der Stimmung am nächsten.",
        "bekannt_ungefaehr": "Was genau zu „{stimmung}“ passt, kennt schon jemand von euch – das "
                             "kommt dem am nächsten.",
        # Mit Genre-Wort sind die Vorschlaege aus dem Genre, nur nicht die
        # staerksten Treffer - "kommt dem am naechsten" klang wie Notloesung.
        "genre_ungefaehr": "Nichts trifft „{stimmung}“ genau – das sind die nächsten Titel aus "
                           "dem Genre.",
        "genre_bekannt": "Die besten Treffer zu „{stimmung}“ kennt schon jemand von euch – hier "
                         "weitere Titel aus dem Genre.",
        # Begruendungen; {wir} ist "ihr beide" oder "ihr alle"
        "wir_zwei": "ihr beide", "wir_alle": "ihr alle",
        "euch_zwei": "euch beiden", "euch_alle": "euch allen",
        "genre": "{genre} mögt {wir}.",
        "regie": "Regie: {name} – mögt {wir}.",
        "showrunner": "Von {name} – mögt {wir}.",
        "besetzung": "Mit {name} – mögt {wir}.",
        "je_person": "{teile}.",
        "teil_ich": "für dich {genre}",
        "teil": "für {name} {genre}",
        "allgemein": "Liegt bei {euch} nah an dem, was ihr sonst schaut.",
        "allgemein_ich": "Liegt nah an dem, was du sonst schaust.",
        "abseits_ich": "Liegt etwas abseits von dem, was du sonst schaust.",
        "vor_allem": "Passt vor allem zu {namen}.",
        "dativ_ich": "dir", "und": " und ",
        "kompromiss": "Ein Kompromiss – richtig nah ist er keinem von {euch}.",
        "fuer_name": "Heute ist {name} dran: zuerst die Titel, die zu {name} am besten "
                     "passen – und für die anderen trotzdem infrage kommen.",
        "fuer_ich": "Heute bist du dran: zuerst die Titel, die zu dir am besten passen – "
                    "und für die anderen trotzdem infrage kommen.",
    },
    "en": {
        "ich": "you",
        "leer": "Pick at least one person to watch with.",
        "zu_viele": "At most {n} people in addition to you.",
        "nicht_freigegeben": "Turn on “Watch together” for yourself first.",
        "unbekannt": "At least one selected person is not (or no longer) taking part in "
                     "“Watch together”.",
        "ohne_profil": "There is no taste profile for {namen} yet – the picks follow {nach}.",
        "ich_akk": "you", "nach_ich": "your taste", "nach_name": "{name}’s taste",
        "nach_andere": "the others",
        "niemand_profil": "None of you has watched enough yet to work out picks together.",
        "knapp": "Your tastes overlap only a little here – these are the best compromises.",
        "leer_stimmung": "Nothing for this mood suits everyone and is new to all of you.",
        "leer_alter": "Nothing within this age limit suits everyone.",
        "leer_alle": "Right now there is no title that everyone may see and nobody knows yet.",
        "alle_kennen": "Everything that fits “{stimmung}” is already known to one of you.",
        "ungefaehr": "Nothing matches “{stimmung}” exactly – these come closest.",
        "bekannt_ungefaehr": "What fits “{stimmung}” exactly is already known to one of you – "
                             "these come closest.",
        "genre_ungefaehr": "Nothing matches “{stimmung}” exactly – these are the closest titles "
                           "from the genre.",
        "genre_bekannt": "One of you already knows the best matches for “{stimmung}” – here are "
                         "more titles from the genre.",
        "wir_zwei": "you both", "wir_alle": "you all",
        "euch_zwei": "both of you", "euch_alle": "all of you",
        "genre": "{genre}: {wir} like it.",
        "regie": "Directed by {name} – {wir} like that.",
        "showrunner": "By {name} – {wir} like that.",
        "besetzung": "With {name} – {wir} like that.",
        "je_person": "{teile}.",
        "teil_ich": "{genre} for you",
        "teil": "{genre} for {name}",
        "allgemein": "Close to what {euch} usually watch.",
        "allgemein_ich": "Close to what you usually watch.",
        "abseits_ich": "A bit away from what you usually watch.",
        "vor_allem": "Mostly one for {namen}.",
        "dativ_ich": "you", "und": " and ",
        "kompromiss": "A compromise – not a close match for anyone.",
        "fuer_name": "Tonight it is {name}’s turn: first the titles that suit {name} best – "
                     "and still work for the others.",
        "fuer_ich": "Tonight it is your turn: first the titles that suit you best – and "
                    "still work for the others.",
    },
}


def _t(schluessel: str, sprache: Optional[str] = None, **werte) -> str:
    return texte.waehle(_T, schluessel, sprache, **werte)


class GruppeFehler(ValueError):
    """Ungueltige Auswahl. ``code`` ist der Textschluessel, ``status`` der
    HTTP-Status fuer main.py. Ob eine Person gar nicht existiert oder nur
    nicht mitmacht, unterscheidet die Meldung absichtlich nicht."""

    def __init__(self, code: str, status: int = 400, **werte):
        super().__init__(code)
        self.code = code
        self.status = status
        self.werte = werte

    def text(self, sprache: Optional[str] = None) -> str:
        return _t(self.code, sprache, **self.werte)


# ---------------------------------------------------------------------------
# Freischaltung
# ---------------------------------------------------------------------------

def _name(u: User) -> str:
    return (u.display_name or u.jellyfin_username or "").strip() or f"#{u.id}"


def macht_mit(user_id: int) -> bool:
    with get_session() as s:
        u = s.get(User, user_id)
        return bool(u and u.gemeinsam)


def auswaehlbar(user_id: int) -> list[dict]:
    """Andere Konten, die mitmachen, nach Namen sortiert."""
    with get_session() as s:
        rows = s.exec(select(User).where(User.gemeinsam == True,  # noqa: E712
                                         User.id != user_id)).all()
    return sorted(({"id": u.id, "name": _name(u)} for u in rows),
                  key=lambda p: p["name"].lower())


def status(user_id: int) -> dict:
    """Eigene Freischaltung und — nur wenn sie an ist — wer auswaehlbar ist.
    Wer selbst nicht mitmacht, erfaehrt auch nicht, wer mitmacht."""
    an = macht_mit(user_id)
    return {"freigegeben": an, "personen": auswaehlbar(user_id) if an else [],
            "max_mitschauende": MAX_MITSCHAUENDE}


def freigabe_setzen(user_id: int, an: bool) -> dict:
    with get_session() as s:
        u = s.get(User, user_id)
        if not u:
            raise GruppeFehler("unbekannt", 404)
        u.gemeinsam = bool(an)
        # Ja wie Nein ist eine Entscheidung: danach fragt der Hinweis nicht mehr.
        u.gemeinsam_gefragt = True
        s.add(u)
        if not an:
            # Zwischengespeicherte KI-Begruendungen beschreiben auch diese
            # Person. Abrufbar waeren sie ohnehin nicht mehr (die Gruppe
            # besteht die Pruefung nicht), weg sollen sie trotzdem.
            s.exec(delete(RecommendationCache).where(
                RecommendationCache.key.like(f"{_CACHE_PRAEFIX}%-{user_id}-%")))
            # Offene "Gemeinsam gesehen"-Nachfragen von und an die Person.
            import gemeinsam_gesehen
            gemeinsam_gesehen.aussteigen(s, user_id)
            # Offene Runden ohne die Person weiter, gemerkte Abende mit ihr weg.
            import runden
            runden.person_entfernen(s, user_id)
        s.commit()
    log.info("Gemeinsam schauen: user=%s %s", user_id, "macht mit" if an else "macht nicht mehr mit")
    return status(user_id)


# ---------------------------------------------------------------------------
# Gruppe
# ---------------------------------------------------------------------------

class Person:
    """Eine Person der Gruppe mit allem, was die Berechnung braucht —
    einmal je Anfrage geladen."""

    __slots__ = ("id", "name", "ich", "profil", "sims", "sicht", "weg")

    def __init__(self, u: User, ich: bool):
        from recommendations import dismissed_ids
        self.id = u.id
        self.name = _name(u)
        self.ich = ich
        self.sicht = sichtbarkeit.laden(u.id)
        self.profil = build_profile(u.id)
        try:
            self.sims = profile_all_similarities(u.id)
        except Exception as e:
            log.warning("Passungswerte fuer user=%s nicht verfuegbar: %s", u.id, e)
            self.sims = {}
        self.weg = dismissed_ids(u.id)

    @property
    def hat_profil(self) -> bool:
        return bool(self.sims)

    def anrede(self, sprache: Optional[str] = None) -> str:
        return _t("ich", sprache) if self.ich else self.name


class Gruppe:
    """Die fragende Person (zuerst) und ihre Mitschauenden."""

    def __init__(self, personen: list[Person]):
        self.personen = personen

    @property
    def ich(self) -> Person:
        return self.personen[0]

    @property
    def andere(self) -> list[Person]:
        return self.personen[1:]

    @property
    def bewertbar(self) -> list[Person]:
        return [p for p in self.personen if p.hat_profil]

    @property
    def ids(self) -> list[int]:
        return [p.id for p in self.personen]

    # --- was alle sehen duerfen -------------------------------------------
    def film_sichtbar(self, mid: str) -> bool:
        return all(p.sicht.film(mid) for p in self.personen)

    def serie_sichtbar(self, sid: str) -> bool:
        return all(p.sicht.serie(sid) for p in self.personen)

    def eintrag_sichtbar(self, it: dict) -> bool:
        return all(p.sicht.eintrag(it) for p in self.personen)

    def filtern(self, items: Iterable[dict]) -> list[dict]:
        return [it for it in (items or []) if self.eintrag_sichtbar(it)]

    def verborgen(self, folgen: bool = False) -> frozenset:
        """Vereinigung dessen, was irgendwer nicht sehen darf (fuer die
        Vektorsuche: dort uebersprungen, damit das Fenster gleich gross bleibt)."""
        out: frozenset = frozenset()
        for p in self.personen:
            out |= p.sicht.verborgen(folgen=folgen)
        return out

    # --- Gesehenes und Ausgeblendetes ------------------------------------
    def kennen(self, mid: str) -> list[Person]:
        return [p for p in self.personen if mid in p.profil["seen_ids"]]

    def neu_fuer_alle(self, mid: str) -> bool:
        return not any(mid in p.profil["seen_ids"] for p in self.personen)

    def ausgeblendet(self, mid: str) -> bool:
        return any(mid in p.weg for p in self.personen)

    def zu_frueh(self, it: dict, index: dict) -> bool:
        """Ein spaeterer Teil einer Reihe, dessen fruehere Teile nicht alle
        kennen? Kennt Ben Teil 1 nicht, ist Teil 2 fuer den Abend falsch -
        Teil 1 selbst kommt nur infrage, wenn ihn noch niemand kennt (dann
        steht er ohnehin bei den Kandidaten)."""
        from recommendations import fruehere_teile
        if it.get("media_type", "movie") != "movie" or not it.get("collection_ids"):
            return False
        for i in fruehere_teile(it["movie_id"], it["collection_ids"], index):
            if self.film_sichtbar(i) and not all(i in p.profil["seen_ids"] for p in self.personen):
                return True
        return False

    # --- Werte -----------------------------------------------------------
    def prozente(self, mid: str) -> list[tuple[Person, Optional[int]]]:
        out = []
        for p in self.personen:
            sim = p.sims.get(mid) if p.hat_profil else None
            out.append((p, passung_prozent(sim) if sim is not None else None))
        return out

    def wert(self, mid: str) -> Optional[tuple[int, int]]:
        """(gemeinsam, schwaechster) ueber alle Personen mit Profil — oder
        None, wenn fuer eine von ihnen kein Wert vorliegt (Titel noch nicht
        eingebettet) oder niemand ein Profil hat."""
        werte = []
        for p, w in self.prozente(mid):
            if not p.hat_profil:
                continue
            if w is None:
                return None
            werte.append(w)
        if not werte:
            return None
        schwaechster = min(werte)
        return int(round((sum(werte) / len(werte) + schwaechster) / 2)), schwaechster


def pruefen(user_id: int, mit: Iterable) -> tuple[User, list[User]]:
    """Auswahl pruefen, ohne Profile zu laden: (fragende Person, Mitschauende
    in der Reihenfolge von ``mit``).

    Wirft GruppeFehler: niemand ausgewaehlt, zu viele, die fragende Person
    macht selbst nicht mit, oder eine Auswahl ist nicht (mehr) auswaehlbar.
    Die eigene ID in ``mit`` wird still uebergangen, Doppelte ebenso.
    """
    ids: list[int] = []
    for roh in mit or []:
        try:
            i = int(roh)
        except (TypeError, ValueError):
            raise GruppeFehler("unbekannt")
        if i != user_id and i not in ids:
            ids.append(i)
    if not ids:
        raise GruppeFehler("leer")
    if len(ids) > MAX_MITSCHAUENDE:
        raise GruppeFehler("zu_viele", n=MAX_MITSCHAUENDE)
    with get_session() as s:
        ich = s.get(User, user_id)
        if not ich or not ich.gemeinsam:
            raise GruppeFehler("nicht_freigegeben", 403)
        andere = {u.id: u for u in s.exec(select(User).where(User.id.in_(ids))).all()
                  if u.gemeinsam}
        if len(andere) != len(ids):
            raise GruppeFehler("unbekannt")
        for u in [ich, *andere.values()]:
            s.expunge(u)
    return ich, [andere[i] for i in ids]


def gruppe_laden(user_id: int, mit: Iterable) -> Gruppe:
    """Gruppe aus der fragenden Person und ``mit`` (Konto-IDs), geprueft
    (siehe pruefen), mit Profilen, Passungswerten und Sichtbarkeit."""
    ich, andere = pruefen(user_id, mit)
    return Gruppe([Person(ich, True)] + [Person(u, False) for u in andere])


# ---------------------------------------------------------------------------
# Grobe Geschmacksrichtung (das Einzige, was ueber andere ins Modell geht)
# ---------------------------------------------------------------------------

def geschmack(person: Person) -> dict:
    """Belegte Vorlieben ohne Titel und ohne Zahlen."""
    p = person.profil
    return {
        "genres": _belegte_namen(p, "genre", p["top_genres"], 5),
        "regie": _belegte_namen(p, "regie", p["top_directors"], 3),
        "besetzung": _belegte_namen(p, "besetzung", p["top_actors"], 5),
    }


def geschmack_text(person: Person) -> str:
    """Eine Zeile fuer die (deutschen) Prompts."""
    g = geschmack(person)
    teile = []
    if g["genres"]:
        teile.append("Lieblings-Genres: " + ", ".join(g["genres"]))
    if g["regie"]:
        teile.append("Regie: " + ", ".join(g["regie"]))
    if g["besetzung"]:
        teile.append("Besetzung: " + ", ".join(g["besetzung"]))
    return "; ".join(teile) if teile else "noch zu wenig Verlauf für eine Geschmacksrichtung"


# ---------------------------------------------------------------------------
# Vorschlaege
# ---------------------------------------------------------------------------

def _auswahl(eintraege: list[dict], k: int) -> tuple[int, list[dict]]:
    """Hoechste Schwelle, bei der mindestens ``k`` Titel uebrig bleiben (die
    letzte Stufe nimmt, was da ist)."""
    for schwelle in SCHWELLEN:
        drin = [e for e in eintraege if e["schwaechster"] >= schwelle]
        if len(drin) >= k or schwelle == SCHWELLEN[-1]:
            return schwelle, drin
    return SCHWELLEN[-1], eintraege


def _fuer_auswahl(eintraege: list[dict], k: int) -> tuple[int, list[dict]]:
    """"Heute ist X dran": alles, was fuer niemanden unter FUER_UNTERGRENZE
    liegt; reicht das nicht fuer ``k`` Titel, alles."""
    drin = [e for e in eintraege if e["schwaechster"] >= FUER_UNTERGRENZE]
    if len(drin) >= k:
        return FUER_UNTERGRENZE, drin
    return SCHWELLEN[-1], list(eintraege)


def _werte_setzen(g: Gruppe, it: dict, sprache: Optional[str]) -> bool:
    """Gruppenwerte an einen Treffer haengen; False, wenn es keinen gibt."""
    w = g.wert(it["movie_id"])
    if w is None:
        return False
    it["gemeinsam"], it["schwaechster"] = w
    it["match_score"] = it["gemeinsam"]
    it["personen"] = [{"id": p.id, "name": p.anrede(sprache), "ich": p.ich, "prozent": proz}
                      for p, proz in g.prozente(it["movie_id"])]
    return True


def _katalog_ids(g: Gruppe, media_type: Optional[str]) -> list[dict]:
    out = []
    with get_session() as s:
        if media_type in (None, "movie"):
            out += [{"movie_id": i} for i in s.exec(select(Movie.id)).all() if g.film_sichtbar(i)]
        if media_type in (None, "series"):
            out += [{"movie_id": i} for i in s.exec(select(Series.id)).all() if g.serie_sichtbar(i)]
    return out


def vorschlaege(user_id: int, mit: Iterable = (), stimmung: Optional[str] = None,
                media_type: Optional[str] = "movie", k: int = STANDARD_ANZAHL,
                sprache: Optional[str] = None, gruppe: Optional[Gruppe] = None,
                fuer: Optional[int] = None) -> dict:
    """Gemeinsame Vorschlaege. ``media_type``: "movie", "series" oder None
    (beides). ``stimmung``: optionaler Freitext wie bei der Stimmungssuche.
    ``gruppe``: schon geladene Gruppe (Chat), sonst aus ``mit`` geladen.
    ``fuer``: "Heute ist X dran" - zuerst, was zu dieser Person der Gruppe
    passt, solange es fuer die anderen nicht unter FUER_UNTERGRENZE faellt."""
    from recommendations import (_hydrate, _pick_diverse, _genre_gewichten,
                                 _scale_mood_scores, _mood_reihenfolge, _reihen_index,
                                 altersgrenze_aus_text, genres_aus_text, _erlaubt_bis_alter,
                                 genres_verneint, ohne_genres, ohne_verneintes, hat_inhalt)
    reihen = _reihen_index()
    sprache = texte.normalisieren(sprache) or texte.aktuell()
    g = gruppe or gruppe_laden(user_id, mit)
    stimmung = (stimmung or "").strip() or None
    personen = [{"id": p.id, "name": p.anrede(sprache), "ich": p.ich, "profil": p.hat_profil}
                for p in g.personen]
    antwort = {"personen": personen, "results": [], "schwelle": None,
               "knapp": False, "hinweise": [], "stimmung": stimmung,
               "genres": [], "max_age": None}
    dran = next((p for p in g.bewertbar if fuer is not None and p.id == fuer), None)
    if dran is not None and len(g.bewertbar) < 2:
        dran = None
    if dran is not None:
        antwort["fuer"] = {"id": dran.id, "name": dran.anrede(sprache), "ich": dran.ich}

    def fuer_prozent(it: dict) -> int:
        return next((p["prozent"] or 0 for p in it.get("personen", []) if p["id"] == dran.id), 0)

    ohne = [p for p in g.personen if not p.hat_profil]
    if len(ohne) == len(g.personen):
        antwort["hinweise"].append(_t("niemand_profil", sprache))
        return antwort
    if ohne:
        bewertbar = g.bewertbar
        if len(bewertbar) > 1:
            nach = _t("nach_andere", sprache)
        elif bewertbar[0].ich:
            nach = _t("nach_ich", sprache)
        else:
            nach = _t("nach_name", sprache, name=bewertbar[0].name)
        namen = ", ".join(_t("ich_akk", sprache) if p.ich else p.name for p in ohne)
        antwort["hinweise"].append(_t("ohne_profil", sprache, namen=namen, nach=nach))

    # Selbst in Seerr angefragte Titel (seerr.py): ein leichter Schub in der
    # Reihenfolge, ohne zu sagen, wer angefragt hat. Die Prozente bleiben.
    try:
        import seerr
        schub, punkte = seerr.gruppen_bonus(g.ids), seerr.BONUS_PUNKTE
    except Exception as e:
        log.warning("Seerr-Anfragen nicht verfuegbar: %s", e)
        schub, punkte = {}, 0

    def extra(it: dict) -> float:
        return punkte * schub.get(it["movie_id"], 0.0)

    if stimmung:
        max_age = altersgrenze_aus_text(stimmung)
        gefragt = genres_aus_text(stimmung)
        antwort["max_age"], antwort["genres"] = max_age, sorted(gefragt)
        # Ausgeschlossenes vor der Suche heraus (recommendations.ohne_verneintes);
        # bleibt nichts Suchbares uebrig, sucht der ganze Satz wie bisher.
        suchtext = ohne_verneintes(stimmung)
        if not hat_inhalt(suchtext):
            suchtext = stimmung
        raw = search_by_text(normalize_user_query(suchtext), k=STIMMUNG_FENSTER,
                             media_type=media_type, exclude_ids=g.verborgen())
        treffer = g.filtern(_hydrate(raw))
        if max_age is not None:
            treffer = [it for it in treffer if _erlaubt_bis_alter(it, max_age)]
        # "bitte nichts Lustiges": sonst fuellte der Rueckfall unten die Liste
        # mit Komoedien (das Einbettungsmodell versteht kein "nicht").
        treffer = ohne_genres(treffer, genres_verneint(stimmung))
        # Dokus ueber reale Verbrechen nur auf ausdrueckliche Frage (inhaltsfilter).
        from inhaltsfilter import ohne_heikles, doku_gefragt
        treffer = ohne_heikles(treffer, erlaubt=bool(
            gefragt & {"dokumentarfilm", "dokumentation", "documentary"}) or doku_gefragt(stimmung))
        neu = [it for it in treffer
               if g.neu_fuer_alle(it["movie_id"]) and not g.ausgeblendet(it["movie_id"])
               and not g.zu_frueh(it, reihen)]
        _genre_gewichten(neu, gefragt)
        stark = [it for it in _scale_mood_scores(neu) if _werte_setzen(g, it, sprache)]
        # Gibt es starke Treffer, die schon jemand GESEHEN hat? Dann sagt der
        # Hinweis das ("kennt schon jemand"). Vorschlaege gibt es trotzdem: mit
        # echten Daten traf das "etwas Lustiges" und "Science-Fiction" (die
        # wenigen starken Treffer hatte einer gesehen), und eine leere Liste
        # war genau der Fehler aus dem Testbericht. Nur Ausgeblendetes oder
        # ein spaeterer Reihenteil zaehlt nicht als "kennt schon".
        alle = [dict(it) for it in treffer]
        _genre_gewichten(alle, gefragt)
        schon_bekannt = not stark and any(not g.neu_fuer_alle(it["movie_id"])
                                          for it in _scale_mood_scores(alle))
        ungefaehr = False
        if not stark and neu:
            # Rueckfall: Die Schwelle der Stimmungssuche ist fuer eine Person
            # gemacht. Bei zweien bleibt nach "kennt noch niemand" oft nichts
            # darueber - im Test bei "etwas Lustiges" (bester Wert 0,439 bei
            # Schwelle 0,45). Dann die naechsten Treffer, ehrlich als
            # ungefaehr gekennzeichnet; mit Genre-Wort alle Titel des Genres.
            if gefragt:
                pool = [it for it in neu if it.get("genre_treffer")]
            else:
                pool = sorted(neu, key=lambda it: it.get("wert", it.get("score") or 0),
                              reverse=True)[:STIMMUNG_RUECKFALL]
            pool = [it for it in pool if _werte_setzen(g, it, sprache)]
            if pool:
                werte = [it.get("wert", it.get("score") or 0) for it in pool]
                lo, hi = min(werte), max(werte)
                for it, w in zip(pool, werte):
                    it["relevanz"] = int(round(100 * (w - lo) / (hi - lo))) if hi > lo else 50
                stark, ungefaehr = pool, True
        if dran is not None:
            schwelle, drin = _fuer_auswahl(stark, k)
        else:
            schwelle, drin = _auswahl(stark, k)
        for it in drin:
            # Halb Stimmung, halb Gruppe; Genre-Treffer bleiben vorn wie in der
            # Stimmungssuche. "Heute ist X dran": halb Stimmung, halb X.
            gruppe_wert = fuer_prozent(it) if dran is not None else it["gemeinsam"]
            it["rang"] = ((it["relevanz"] + gruppe_wert) / 2 + (100 if it.get("genre_treffer") else 0)
                          + extra(it))
        ergebnisse = _mood_reihenfolge(drin, k)
        if ergebnisse and ungefaehr:
            if gefragt:
                schluessel = "genre_bekannt" if schon_bekannt else "genre_ungefaehr"
            else:
                schluessel = "bekannt_ungefaehr" if schon_bekannt else "ungefaehr"
            antwort["hinweise"].append(_t(schluessel, sprache, stimmung=stimmung))
        if not ergebnisse:
            if max_age is not None and not treffer:
                antwort["hinweise"].append(_t("leer_alter", sprache))
            elif schon_bekannt:
                antwort["hinweise"].append(_t("alle_kennen", sprache, stimmung=stimmung))
            else:
                antwort["hinweise"].append(_t("leer_stimmung", sprache))
    else:
        kandidaten = [it for it in _katalog_ids(g, media_type)
                      if g.neu_fuer_alle(it["movie_id"]) and not g.ausgeblendet(it["movie_id"])]
        from inhaltsfilter import ohne_heikles
        kandidaten = [it for it in ohne_heikles(kandidaten) if _werte_setzen(g, it, sprache)]
        if dran is not None:
            schwelle, drin = _fuer_auswahl(kandidaten, k)
            ordnung = lambda it: (fuer_prozent(it) + extra(it), it["gemeinsam"])  # noqa: E731
        else:
            schwelle, drin = _auswahl(kandidaten, k)
            ordnung = lambda it: (it["gemeinsam"] + extra(it), it["schwaechster"])  # noqa: E731
        drin.sort(key=ordnung, reverse=True)
        # Nur die Spitze anreichern; daraus waehlt die Vielfaltsregel.
        vorn = [it for it in _hydrate(drin[:max(k * 5, 40)]) if not g.zu_frueh(it, reihen)]
        ergebnisse = _pick_diverse(vorn, k)
        ergebnisse.sort(key=ordnung, reverse=True)
        if not ergebnisse:
            antwort["hinweise"].append(_t("leer_alle", sprache))

    for it in ergebnisse:
        it["match_reason"] = grund(g, it, sprache)
    antwort["results"] = ergebnisse
    antwort["schwelle"] = schwelle if ergebnisse else None
    if dran is not None:
        if ergebnisse:
            antwort["hinweise"].append(_t("fuer_ich" if dran.ich else "fuer_name", sprache,
                                          name=dran.name))
    elif ergebnisse and schwelle <= KNAPP_AB and len(g.bewertbar) > 1:
        antwort["knapp"] = True
        antwort["hinweise"].append(_t("knapp", sprache))
    return antwort


# ---------------------------------------------------------------------------
# "Zeig mal deinen Lieblingsfilm"
# ---------------------------------------------------------------------------

# Hoechstens so viele Lieblingstitel je Person - eine Reihe, keine Liste.
LIEBLINGE_JE_PERSON = 3


def _favoriten(user_id: int, media_type: Optional[str]) -> list[str]:
    """Jellyfin-Herzen der Person (Filme, bei Serien-Auswahl auch Serien),
    zuletzt gesehene zuerst."""
    from database import WatchState, SeriesProgress
    ids: list[tuple] = []
    with get_session() as s:
        if media_type in (None, "movie"):
            ids += [(w.last_played or datetime.min, w.movie_id) for w in s.exec(
                select(WatchState).where(WatchState.user_id == user_id,
                                         WatchState.is_favorite == True)).all()]  # noqa: E712
        if media_type in (None, "series"):
            ids += [(p.last_played or datetime.min, p.series_id) for p in s.exec(
                select(SeriesProgress).where(SeriesProgress.user_id == user_id,
                                             SeriesProgress.is_favorite == True)).all()]  # noqa: E712
    return [i for _, i in sorted(ids, key=lambda x: x[0], reverse=True)]


def lieblinge(g: Gruppe, media_type: Optional[str] = "movie", stimmung: Optional[str] = None,
              sprache: Optional[str] = None) -> list[dict]:
    """Lieblingstitel der Personen der Gruppe, die das fuer sich eingeschaltet
    haben (persoenlich.lieblinge_zeigen) - die eigenen eingeschlossen, der
    Bildschirm ist ja geteilt.

    Nur Titel, die alle sehen duerfen, die die ANDEREN noch nicht kennen und
    die niemand ausgeblendet hat; kein spaeterer Teil einer Reihe, deren
    fruehere Teile nicht alle kennen. Eine Altersgrenze oder ein verneintes
    Genre aus der Stimmung gilt auch hier. Hoechstens LIEBLINGE_JE_PERSON je
    Person, die am besten zur Gruppe passenden zuerst.

    Nur fuer den Endpunkt /together/recommendations. Nie im Chat und nie
    beim Sprachmodell: vorschlaege() und begruenden() rufen das nicht auf.
    """
    import persoenlich
    from recommendations import (_hydrate, _reihen_index, altersgrenze_aus_text,
                                 _erlaubt_bis_alter, genres_verneint, ohne_genres)
    sprache = texte.normalisieren(sprache) or texte.aktuell()
    an = {i for i, e in persoenlich.einstellungen_fuer(g.ids).items() if e["lieblinge_zeigen"]}
    if not an:
        return []
    stimmung = (stimmung or "").strip() or None
    max_age = altersgrenze_aus_text(stimmung) if stimmung else None
    verneint = genres_verneint(stimmung) if stimmung else set()
    reihen = _reihen_index()
    gesammelt: dict[str, dict] = {}
    for p in g.personen:
        if p.id not in an:
            continue
        # Ein Titel, den zwei Personen lieben, kennen beide - er faellt hier
        # schon heraus und kann nicht doppelt auftauchen.
        kandidaten = [{"movie_id": mid} for mid in _favoriten(p.id, media_type)
                      if (g.film_sichtbar(mid) or g.serie_sichtbar(mid))
                      and not g.ausgeblendet(mid)
                      and not any(mid in q.profil["seen_ids"] for q in g.personen if q is not p)]
        auswahl = []
        for it in _hydrate(kandidaten):
            if it.get("media_type") not in ("movie", "series"):
                continue
            if max_age is not None and not _erlaubt_bis_alter(it, max_age):
                continue
            if verneint and not ohne_genres([it], verneint):
                continue
            if g.zu_frueh(it, reihen):
                continue
            if not _werte_setzen(g, it, sprache):
                it["gemeinsam"] = None
                it["personen"] = [{"id": q.id, "name": q.anrede(sprache), "ich": q.ich,
                                   "prozent": proz} for q, proz in g.prozente(it["movie_id"])]
            auswahl.append(it)
        auswahl.sort(key=lambda it: it.get("gemeinsam") if it.get("gemeinsam") is not None else -1,
                     reverse=True)
        for it in auswahl[:LIEBLINGE_JE_PERSON]:
            it["von"] = {"id": p.id, "name": p.anrede(sprache), "ich": p.ich}
            gesammelt.setdefault(it["movie_id"], it)
    return list(gesammelt.values())


# ---------------------------------------------------------------------------
# Einfache Begruendung (sofort, ohne Sprachmodell)
# ---------------------------------------------------------------------------

def grund(g: Gruppe, it: dict, sprache: Optional[str] = None) -> str:
    """Was den Titel fuer die Gruppe verbindet — nur aus belegten Vorlieben.

    Reihenfolge: ein Genre, das alle moegen; Regie; Besetzung; je Person ein
    passendes Genre; sonst der allgemeine Satz. Behauptet wird nur, was im
    Profil belegt ist (PROFILE_MIN_BELEGE), wie bei den Einzelbegruendungen.
    """
    bewertbar = g.bewertbar
    if not bewertbar:
        return ""
    zwei = len(bewertbar) == 2
    wir = _t("wir_zwei" if zwei else "wir_alle", sprache)
    vorlieben = {p.id: geschmack(p) for p in bewertbar}

    def gemeinsam_in(feld: str, werte: list[str]) -> Optional[str]:
        for w in werte:
            if all(w in vorlieben[p.id][feld] for p in bewertbar):
                return w
        return None

    film_genres = [x for x in (it.get("genres") or []) if x]
    if len(bewertbar) > 1:
        gen = gemeinsam_in("genres", film_genres)
        if gen:
            return _t("genre", sprache, genre=texte.genre(gen, sprache), wir=wir)
        regie = gemeinsam_in("regie", it.get("directors") or [])
        if regie:
            return _t("showrunner" if it.get("media_type") == "series" else "regie",
                      sprache, name=regie, wir=wir)
        darsteller = gemeinsam_in("besetzung", it.get("actors") or [])
        if darsteller:
            return _t("besetzung", sprache, name=darsteller, wir=wir)
        if len(bewertbar) <= 3:
            teile = []
            for p in bewertbar:
                passend = [x for x in film_genres if x in vorlieben[p.id]["genres"]]
                if not passend:
                    teile = []
                    break
                gname = texte.genre(passend[0], sprache)
                teile.append(_t("teil_ich", sprache, genre=gname) if p.ich
                             else _t("teil", sprache, name=p.name, genre=gname))
            if teile:
                satz = _t("je_person", sprache, teile=", ".join(teile))
                return satz[0].upper() + satz[1:]

    # Kein belegtes gemeinsames Signal. "Nah an dem, was ihr schaut" nur, wenn
    # es fuer alle stimmt — die Vorschau zeigte den Satz sonst neben "Ben 0 %".
    werte = [(p, w) for p, w in g.prozente(it["movie_id"]) if p.hat_profil and w is not None]
    euch = _t("euch_zwei" if zwei else "euch_alle", sprache)
    if len(bewertbar) == 1:
        nah = bool(werte) and werte[0][1] >= _NAH_AB
        return _t("allgemein_ich" if nah else "abseits_ich", sprache)
    if werte and min(w for _, w in werte) >= _NAH_AB:
        return _t("allgemein", sprache, euch=euch)
    vorn = [p for p, w in werte if w >= _NAH_AB]
    if vorn:
        namen = [_t("dativ_ich", sprache) if p.ich else p.name for p in vorn]
        aufzaehlung = namen[0] if len(namen) == 1 else (
            ", ".join(namen[:-1]) + _t("und", sprache) + namen[-1])
        return _t("vor_allem", sprache, namen=aufzaehlung)
    return _t("kompromiss", sprache, euch=euch)


# ---------------------------------------------------------------------------
# KI-Begruendung (auf Wunsch, zwischengespeichert)
# ---------------------------------------------------------------------------

def _stufe(prozent: Optional[int]) -> str:
    if prozent is None:
        return "unbekannt"
    if prozent >= _STUFE_HOCH:
        return "hoch"
    if prozent >= _STUFE_MITTEL:
        return "mittel"
    return "niedrig"


def _cache_schluessel(g: Gruppe, ids: list[str], sprache: str) -> str:
    # Die Mitglieder mit Strich davor und dahinter, damit freigabe_setzen
    # die Eintraege einer Person per LIKE '%-<id>-%' findet.
    mitglieder = "-" + "-".join(str(i) for i in sorted(g.ids)) + "-"
    titel = hashlib.sha256(",".join(ids).encode()).hexdigest()[:16]
    return f"{_CACHE_PRAEFIX}{sprache}:{mitglieder}:{titel}"


def begruenden(user_id: int, mit: Iterable, ids: Iterable[str],
               sprache: Optional[str] = None) -> dict:
    """Ein Satz je Titel vom Sprachmodell: warum er zu dieser Gruppe passt.

    Nur fuer Titel, die alle sehen duerfen (``ids`` kommt vom Browser und
    wird nicht geglaubt). Rueckgabe ``{"begruendungen": {id: satz}, "ki": bool}``;
    ``ki`` falsch, wenn kein Sprachmodell da ist oder nichts Brauchbares kam —
    dann bleiben die einfachen Begruendungen stehen.
    """
    import llm_client
    import ki_protokoll
    from curator import _parse_json, _same_title
    from recommendations import _hydrate, _cache_get, _cache_put, pruefe_llm_begruendung
    # Das Modell braucht eine Weile. Beginn = Laden der Sicht, falls der
    # Aufruf schon eine festhaelt (main._mit_sicht); siehe _cache_put.
    beginn = sichtbarkeit.berechnungsbeginn()
    sprache = texte.normalisieren(sprache) or texte.aktuell()
    g = gruppe_laden(user_id, mit)
    gewuenscht = []
    for i in ids or []:
        i = str(i)
        if i not in gewuenscht:
            gewuenscht.append(i)
    items = [it for it in g.filtern(_hydrate([{"movie_id": i} for i in gewuenscht[:STANDARD_ANZAHL]]))
             if it.get("media_type") in ("movie", "series")]
    if not items:
        return {"begruendungen": {}, "ki": False}
    schluessel = _cache_schluessel(g, [it["movie_id"] for it in items], sprache)
    vorhanden = _cache_get(schluessel)
    if vorhanden and vorhanden.get("begruendungen"):
        return {"begruendungen": vorhanden["begruendungen"], "ki": True}
    if not llm_client.is_available():
        return {"begruendungen": {}, "ki": False}

    gruppe_zeilen = "\n".join(f"- {'du (die fragende Person)' if p.ich else p.name}: {geschmack_text(p)}"
                              for p in g.personen)
    titel_zeilen = []
    for nr, it in enumerate(items, 1):
        passung = ", ".join(f"{'du' if p.ich else p.name} {_stufe(w)}"
                            for p, w in g.prozente(it["movie_id"]) if p.hat_profil)
        wer = "Showrunner" if it["media_type"] == "series" else "Regie"
        titel_zeilen.append(
            f"{nr}. {it['name']} ({it.get('year') or '?'}) — Genres: {', '.join(it.get('genres') or []) or '?'}"
            f" — {wer}: {', '.join((it.get('directors') or [])[:2]) or '?'}"
            f" — Passung: {passung or '?'}"
            f" — Inhalt: {(it.get('overview') or '')[:300].replace(chr(10), ' ')}")
    system = (
        "Du bist ein Film-Kurator. Mehrere Personen wollen heute zusammen etwas schauen. "
        "Du bekommst ihre grobe Geschmacksrichtung und eine nummerierte Liste von Titeln "
        "aus ihrer Bibliothek. Schreib zu JEDEM Titel genau einen kurzen Satz (höchstens "
        "25 Wörter), warum er zu dieser Gruppe passt: was er den einzelnen Personen bietet "
        "oder was sie verbindet. Die fragende Person sprichst du mit „du“ an, die anderen "
        "nennst du beim Namen. Sag zuerst, was der Titel bietet. Passt er zu einer Person "
        "nur schwach, darf das höchstens ein kurzer Nachsatz sein, nie die Hauptaussage. "
        "Nenne Regie, Showrunner, Besetzung oder andere Filme nur, wenn sie in der Zeile genau "
        "dieses Titels stehen – keine Vergleiche wie „à la …“. Dokumentationen über reale "
        "Verbrechen, Missbrauch, Krieg oder Tod beschreibst du sachlich; bewirb sie nicht als "
        "Spannung oder Unterhaltung und beziehe sie nicht auf Genre-Vorlieben. Schreib "
        "korrekt und ohne Tippfehler. Keine Prozentzahlen, keine Wertungszahlen, keine "
        "Werbesprache. Behaupte über die Personen nichts, was nicht in ihrer "
        "Geschmacksrichtung steht. "
        'Antworte nur mit JSON in der Form {"begruendungen": [{"nr": 1, "titel": "…", '
        '"satz": "…"}]}.'
    ) + texte.antwortsprache(sprache)
    user_msg = f"Gruppe:\n{gruppe_zeilen}\n\nTitel:\n" + "\n".join(titel_zeilen)
    try:
        roh = llm_client.complete([{"role": "system", "content": system},
                                   {"role": "user", "content": user_msg}],
                                  temperature=0.3, json_mode=True, aufgabe="gemeinsam")
    except Exception as e:
        log.warning("Gemeinsame Begruendung fehlgeschlagen: %s", e)
        return {"begruendungen": {}, "ki": False}

    daten = _parse_json(roh if isinstance(roh, str) else "") or {}
    eintraege = daten.get("begruendungen") if isinstance(daten.get("begruendungen"), list) else []
    nach_nr = {str(nr): it for nr, it in enumerate(items, 1)}
    saetze: dict[str, str] = {}
    for e in eintraege:
        if not isinstance(e, dict):
            continue
        it = nach_nr.get(str(e.get("nr")).strip())
        titel = str(e.get("titel") or "").strip()
        if it is None or (titel and not _same_title(titel, it["name"])):
            # Nummer und Titel passen nicht zusammen: lieber ueber den Titel
            # zuordnen als den Satz beim falschen Film zu zeigen.
            passend = [x for x in items if titel and _same_title(titel, x["name"])]
            it = passend[0] if len(passend) == 1 else None
        satz = pruefe_llm_begruendung(_ohne_rahmen(str(e.get("satz") or "")))
        if it is not None and satz and _fremder_name(satz, it, g):
            log.info("Gemeinsame Begruendung verworfen (fremder Name): %.120s", satz)
            satz = ""
        if it is not None and satz and it["movie_id"] not in saetze:
            saetze[it["movie_id"]] = satz
    ki_protokoll.auswertung("gemeinsam", bool(saetze), "unbrauchbar")
    if not saetze:
        log.warning("Gemeinsame Begruendung unbrauchbar: %.120s",
                    str(roh or "").strip().replace("\n", " "))
        return {"begruendungen": {}, "ki": False}
    _aufraeumen()
    _cache_put(schluessel, {"begruendungen": saetze}, beginn)
    return {"begruendungen": saetze, "ki": True}


def _fremder_name(satz: str, it: dict, g: "Gruppe") -> bool:
    """Nennt der Satz Regie oder Besetzung aus einer Geschmackszeile, die
    nicht zu diesem Titel gehoert? Im Test stand bei "The Gentlemen" (Guy
    Ritchie) "à la Nolan" - der Name kam aus der Geschmacksrichtung einer
    Person. Verglichen wird der volle Name und der Nachname (ab 4 Zeichen)."""
    import re
    erlaubt = set(it.get("directors") or []) | set(it.get("actors") or [])
    namen: set[str] = set()
    for p in g.personen:
        vorlieben = geschmack(p)
        namen |= set(vorlieben["regie"]) | set(vorlieben["besetzung"])
    # Woerter, die im Satz aus gutem Grund stehen: Namen der Personen dieses
    # Titels ("Jonathan Nolan" bei Westworld), der Titel selbst und die
    # Mitschauenden ("Paul"). Ein Nachname, der darunter vorkommt, beweist
    # nichts - dann zaehlt nur der volle Name.
    unschuldig = {w for n in erlaubt | {it.get("name") or ""} | {p.name for p in g.personen}
                  for w in re.findall(r"\w+", n)}

    def steht(t: str) -> bool:
        return bool(re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", satz))

    for name in namen - erlaubt:
        if len(name) >= 4 and steht(name):
            return True
        teile = name.split()
        nachname = teile[-1] if len(teile) > 1 else ""
        if len(nachname) >= 4 and nachname not in unschuldig and steht(nachname):
            return True
    return False


_ANFUEHRUNG = '"„“”'


def _ohne_rahmen(satz: str) -> str:
    """Anfuehrungszeichen um den GANZEN Satz entfernen. Ein Satz, der mit
    einem Titel in Anfuehrungszeichen beginnt („Mondbasis“ verbindet …),
    bleibt, wie er ist — ein schlichtes strip() nahm ihm das erste Zeichen."""
    s = (satz or "").strip()
    if (len(s) >= 2 and s[0] in _ANFUEHRUNG and s[-1] in _ANFUEHRUNG
            and not any(c in s[1:-1] for c in _ANFUEHRUNG)):
        s = s[1:-1].strip()
    return s


def _aufraeumen() -> None:
    """Abgelaufene Begruendungen entfernen — sie werden ohnehin nicht mehr
    ausgeliefert (CACHE_TTL), sollen aber nicht liegen bleiben."""
    grenze = datetime.utcnow() - timedelta(hours=_CACHE_STUNDEN)
    with get_session() as s:
        s.exec(delete(RecommendationCache).where(
            RecommendationCache.key.like(f"{_CACHE_PRAEFIX}%"),
            RecommendationCache.created_at < grenze))
        s.commit()
