"""CinematekAI recommendation engine — RAG with diversity guarantee.

Three public entry points:

* daily_for(user_id)        — "Film des Tages" + 3 thematische Vorschläge
* similar_to(user_id, mid)  — Ähnliche Filme (mit sanftem Collection-Bias)
* by_mood(user_id, mood)    — Mood-basierte Vorschläge

Alle Vorschlagslisten mit N>=3 erfüllen die Diversitätsgarantie:
  - mindestens 2 verschiedene Genres
  - mindestens 2 verschiedene Jahrzehnte
  - maximal 1 Film pro Collection
Wenn das nicht erreichbar ist, werden die Bedingungen in dieser Reihenfolge
gelockert: Collection-Limit -> Jahrzehnte -> Genres.
"""
from __future__ import annotations
import json, logging, re, threading
from datetime import datetime, timedelta
from typing import Optional
from sqlmodel import select

import anbieter
import sichtbarkeit
import texte
from database import get_session, Movie, WatchState, RecommendationCache
from embeddings import search_by_text, search_similar, normalize_user_query, skala
from user_profile import build_profile, profile_to_query_text, profile_summary_text

log = logging.getLogger("cinematekai.recs")

COLLECTION_BOOST = 0.15        # 15% bonus for unseen movies in the same collection
CACHE_TTL_HOURS = 24

# Unter dieser Zahl ungesehener Kandidaten wird mit Rewatch-Vorschlaegen
# aufgefuellt. 12 reicht, damit Film des Tages + 3 thematische + Reserve
# tatsaechlich Auswahl haben.
MIN_POOL = 12

# Aus so vielen Spitzenkandidaten wird der Film des Tages gezogen.
MAIN_PICK_WINDOW = 5

# ---------------------------------------------------------------------------
# Stimmungssuche: Schwelle und Prozent-Abbildung
# ---------------------------------------------------------------------------
# Schwelle und Skala haengen am Einbettungsmodell. Gemessen am 29.09. mit
# denselben sechs Filmen und der Frage "lustiger Tierfilm fuer Kinder":
#   nomic-embed-text: 0,471 bis 0,632 — und in der falschen Reihenfolge
#   bge-m3:           0,391 bis 0,536 — richtig sortiert, mit klarem Abstand
# Feste Zahlen hier passten also immer nur zu einem Modell. Seit im
# Admin-Bereich jedes Modell waehlbar ist, kommen die drei Werte zur Laufzeit
# aus embeddings.skala(): je Modell gemessen (embeddings.kalibrieren), fuer
# bge-m3 die bisherigen Handwerte 0,45 / 0,44 / 0,54.
#
# mood_min ist eine harte Untergrenze: darunter ist ein Treffer kein
# Treffer mehr, sondern Rauschen. Bleibt danach nichts uebrig, liefert die
# Suche eine LEERE Liste — lieber "nichts gefunden" als ein Thriller mit
# "100 %" daneben.
#
# Prozentanzeige: absolut, nicht relativ zum besten Treffer der Anfrage. Die
# alte relative Dehnung (Spanne der Anfrage auf 60-100) machte aus drei
# Prozent Rohspanne eine "100 %"-Behauptung und ist deshalb entfallen.
# mood_floor wird als 0 % angezeigt, mood_ceil als 100 %.

# Vielfalt ist in der Stimmungssuche nur noch Nebenbedingung: so viele Titel
# derselben Reihe duerfen hoechstens direkt hintereinander stehen. Die
# Rangfolge nach Passung bleibt sonst unangetastet.
MOOD_MAX_REIHE_AM_STUECK = 2
# Liegt kein Treffer ueber der Schwelle, zeigt die Stimmungssuche die
# naechsten aus so vielen (ungefaehr, ohne Prozentzahl) - wie
# gemeinsam.STIMMUNG_RUECKFALL.
MOOD_RUECKFALL = 30
# "Kennst du schon" unter der Stimmungssuche: gesehene Titel ab dieser
# Relevanz (Mitte der Stufe "Trifft gut"), hoechstens so viele. Gemessen am
# 08.12.2026 fuer `test`: Bankraub -> Ocean's Eleven/Twelve/13 (86-100),
# Buero-Serie -> Brooklyn Nine-Nine (57).
MOOD_BEKANNT_AB = 50
MOOD_BEKANNT_MAX = 3

# ---------------------------------------------------------------------------
# Genre in der Anfrage
# ---------------------------------------------------------------------------
# Gemessen am 11.10.2026 mit bge-m3 an 20 Anfragen: Nennt jemand ein Genre,
# stehen die passenden Titel zwar oben, aber oft UNTER der Schwelle mood_min.
# "Science-Fiction im Weltraum" lieferte "keine guten Treffer", obwohl Matrix,
# Transformers und Interstellar ganz vorn lagen (bester Wert 0,375 bei
# Schwelle 0,45); ebenso "Dokumentation ueber Natur" (0,381) und "Krieg und
# Geschichte" (0,398). Dazwischen drangen Fremde ein: Wickie bei Horror,
# Jumper und Fight Club bei "Animationsfilm mit Tieren", Paddington bei
# Western. Die Schwelle einfach senken ging nicht — Unsinn wie "ungarischer
# Stummfilm ueber Traktoren" erreicht 0,459.
#
# Das Genre-Wort ist dagegen ein Signal, das Unsinn nicht hat. Deshalb:
#   * Reihenfolge: Titel mit dem genannten Genre stehen vor den anderen
#     (starker Bonus nur fuer die Sortierung).
#   * Aufnahme und Prozentanzeige: ein angepasster Bonus, gerade so gross,
#     dass der beste Genre-Treffer bei 60 % der Skala landet, hoechstens eine
#     Skalenbreite. Anfragen, die ohnehin gut trafen, behalten so ihre
#     Prozente (romantische Komoedie weiter 87/76/72 %) — ein fester Bonus
#     haette dort alles auf 100 % gehoben.
# Beides in Vielfachen der Skalenbreite (mood_ceil - mood_floor), damit es
# fuer jedes Einbettungsmodell passt. Ergebnis der Messung: Science-Fiction
# 0 -> 6 Treffer, Dokumentarfilm 0 -> 4, Krieg 0 -> 4, Krimi 0 -> 19; die
# vier Unsinnsanfragen und alle Anfragen ohne Genre-Wort unveraendert.
#
# Jellyfin liefert die Genre-Namen in der Sprache seiner Metadaten; daher je
# Eintrag die deutschen UND englischen Namen.
#
# "lustig", "witzig", "Humor", "funny" zaehlen seit 23.10.2026 als Komoedie
# (Testbericht: "etwas Lustiges" lieferte bei Gemeinsam schauen nichts).
# Nachgemessen an zwei Konten mit echten Daten: "etwas Lustiges" 0-1 -> 12
# Treffer, alle Komoedien; "etwas mit Humor" 0 -> 12; "schwarzer Humor" 1-2 ->
# 5-12; "lustig" 10 -> 12 von 12 Komoedien (Jumper, Fight Club fallen heraus).
# Unveraendert: "nicht lustig, eher ernst", Thriller, romantische Komoedie,
# Unsinnsanfragen. Nicht als Komoedie: "nichts Lustiges", "nothing funny",
# "alles andere als lustig", "humorlos", "Funny Games", "Witzigmann".
_GENRE_WOERTER: list[tuple[str, frozenset[str]]] = [
    (r"science[- ]?fiction|sci[- ]?fi", frozenset({"science fiction", "science-fiction", "sci-fi"})),
    (r"doku|dokumentar|dokumentation|documentar", frozenset({"dokumentarfilm", "dokumentation", "documentary"})),
    # "Krieger" ist kein Kriegsfilm, "eine Geschichte ueber ..." keine Historie.
    (r"krieg(?:e|s\w*)?\b|weltkrieg\w*|war\b|kriegsfilm\w*", frozenset({"kriegsfilm", "krieg", "war", "war & politics"})),
    (r"histori\w*|geschichtsfilm\w*|history\b|historical", frozenset({"historie", "history"})),
    (r"horror\w*|grusel\w*|grusl\w*", frozenset({"horror"})),
    (r"kom(?:ö|oe)die\w*|comedy|comedies|lustig(?:er|st)?(?:e[mnrs]?)?\b|witzig(?:er|st)?(?:e[mnrs]?)?\b"
     r"|humor(?!los|less|frei|befreit)\w*|humour(?!less)\w*|zum lachen|(?:funny|funnier|funniest)\b(?!\s+games)|hilarious(?:ly)?\b",
     frozenset({"komödie", "comedy"})),
    (r"liebesfilm\w*|romanti\w*|romanze\w*|romance|romcom", frozenset({"liebesfilm", "romance", "romantik"})),
    (r"thriller\w*", frozenset({"thriller"})),
    (r"krimi\w*|kriminalfilm\w*|crime\b", frozenset({"krimi", "crime"})),
    (r"animation\w*|animated\b|animiert\w*|zeichentrick\w*|trickfilm\w*|anime\b|cartoon\w*", frozenset({"animation", "zeichentrick"})),
    (r"familienfilm\w*|kinderfilm\w*|familie\b|family\b", frozenset({"familie", "family"})),
    (r"fantasy", frozenset({"fantasy"})),
    (r"action\w*", frozenset({"action"})),
    (r"abenteuer\w*|adventure\w*", frozenset({"abenteuer", "adventure"})),
    (r"drama\b|dramas\b|dramen\b", frozenset({"drama"})),
    (r"western\w*", frozenset({"western"})),
    (r"musikfilm\w*|musical\w*|musik\b|music\b", frozenset({"musik", "music", "musical"})),
    (r"mystery", frozenset({"mystery"})),
]
_GENRE_MUSTER = [(re.compile(r"(?<![\wäöüß])(?:" + m + ")"), namen) for m, namen in _GENRE_WOERTER]
_DOKU_GENRES = frozenset({"dokumentarfilm", "dokumentation", "documentary"})
# Ein Genre-Wort, das ein zweites enthaelt: "Horrorkomoedie", "Actionthriller".
_GENRE_INNEN = [re.compile(m) for m, _namen in _GENRE_WOERTER]

# --- Verneinte Genres -------------------------------------------------------
# Der Ausschluss ist ein harter Filter (das Einbettungsmodell versteht kein
# "nicht"). Deshalb hat jedes Genre-Wort einer Anfrage eine von drei Stufen:
#   * "nein" - klares Nein, das Genre faellt heraus: "kein Horror", "nichts
#              Lustiges", "keine Lust auf Horror", "Komoedie ohne Krieg",
#              "Horror mag ich nicht", "alles ausser Horror", "Komoedie statt
#              Horror", "lieber Komoedie als Horror", "weder Horror noch Krieg".
#   * "halb" - unklar; weder hervorheben noch ausschliessen (so wie vor dem
#              Ausschluss): "nicht so gern Horror", "Habt ihr keine Komoedie?",
#              "keine romantische Komoedie" (nur die Mischung ist gemeint),
#              "kein Horror und Komoedie", "Kein Horror, Krieg oder Thriller",
#              "weniger Horror".
#   * "ja"   - gewuenscht: "nichts als Horror", "nicht nur lustig", "warum
#              nicht eine Komoedie", "kein Film ohne Humor", "keine Ahnung, was
#              Lustiges" und alles hinter Komma, Punkt, "aber", "sondern",
#              "nur", "bitte" ("Kein Horror, Komoedie").
# Pruefung 26.-28.10.2026 mit gut 1100 Formulierungen (DE/EN): vorher wirkte
# ein "kein" ueber das Komma hinweg - "Kein Horror, Komoedie" warf alle
# Komoedien hinaus - und "nichts als Horror" schloss Horror aus.
# "nie"/"never" fehlen absichtlich: "never-ending fantasy" ist kein Nein.
_VERNEINUNG = frozenset({
    "kein", "keine", "keinen", "keiner", "keinem", "keins", "keines", "ka", "koa", "kien", "ohne", "nicht",
    "nichts", "nix", "null", "keinesfalls", "niemals", "weder", "statt", "anstatt", "anstelle",
    "außer", "ausser", "hasse", "hasst", "hassen",
    "no", "not", "without", "nothing", "neither", "non", "except", "excluding", "minus",
    "hate", "hates", "skip", "avoid",
})
_SCHWACH = frozenset({"weniger", "less", "fewer"})                         # nur "halb"
_KEIN = frozenset({"kein", "keine", "keinen", "keiner", "keinem", "keins", "keines", "ka", "koa", "no"})
_NICHTS = frozenset({"nichts", "nix", "nothing"})
_OHNE = frozenset({"ohne", "without"})
_AUSSER = frozenset({"außer", "ausser", "except", "excluding"})
# Diese Verneinungen schliessen auch ein mit "und" angehaengtes Genre aus
# ("ohne Horror und Krieg"); bei "kein Horror und Komoedie" bleibt es unklar.
_UND_HART = _OHNE | _AUSSER | frozenset({"weder", "neither", "statt", "anstatt", "anstelle"})
# Mehrwortige Verneinung davor (hoechstens zwei Woerter dazwischen).
_VERNEINUNG_PHRASE = re.compile(
    r"(?:alles andere als|anything but|everything but|anything except|everything except|rather than"
    r"|instead of|other than|anstelle von)\s+(?:[\wäöüß]+\s+){0,2}$")
_WORT = re.compile(r"[\wäöüß]+")
# "don't", "isn't", "dont" -> "do not", "is not"
_NT = re.compile(r"n['’´`]t(?![\wäöüß])")
_NT_OHNE = re.compile(r"(?<![\wäöüß])(do|does|did|is|are|was|were|could|would|should|have|has|had|ca|wo)nt"
                      r"(?![\wäöüß])")
# Grenzen, ueber die eine Verneinung nicht wirkt.
_KONTRAST = frozenset({"aber", "sondern", "sonder", "eher", "lieber", "stattdessen", "dafür", "dafuer",
                       "jedoch", "but", "rather", "instead"})
_GRENZE = re.compile(
    r"[,.;:!?()\[\]–—…\n]|\s-\s|(?<![\wäöüß])(?:" + "|".join(sorted(_KONTRAST, key=len, reverse=True))
    + r"|also|deshalb|daher|darum|nur|bloß|bloss|lediglich|only|just|bitte|please)(?![\wäöüß])")
_SATZZEICHEN = re.compile(r"[,.;:!?()\[\]–—…\n]|\s-\s")
_SATZENDE = re.compile(r"[.!?;\n]")
# Woerter, die zwischen Verneinung und Genre stehen duerfen, ohne das klare
# Nein aufzuweichen ("keine Lust auf Horror", "I don't want to watch horror").
_FUELL = frozenset({
    "ein", "eine", "einen", "einem", "einer", "eines", "nen", "ne", "etwas", "was", "irgendwas",
    "irgendein", "irgendeine", "irgendeinen", "irgendeinem", "der", "die", "das", "den", "dem", "des",
    "dieser", "diese", "diesen", "dieses", "solche", "solchen", "so", "son", "sone", "mehr", "weitere",
    "weiteren", "schon", "wieder", "nochmal", "nochmals", "noch", "mal", "heute", "abend", "film",
    "filme", "filmen", "serie", "serien", "folge", "folgen", "mit", "über", "ueber", "auf", "für",
    "fuer", "in", "um", "von", "vor", "nach", "lust", "bock", "stimmung", "laune", "sehen", "schauen",
    "gucken", "anschauen", "ansehen", "zeigen", "zeig", "empfehlen", "will", "wollen", "möchte",
    "möchten", "moechte", "mag", "mögen", "moegen", "brauche", "brauchen", "dürfen", "darf", "fall",
    "es", "dass", "wenn", "wo", "worin", "worum", "wovon", "womit", "mir", "uns", "mich", "fan",
    "großer", "grosser", "sein", "kinder", "haben",
    "a", "an", "any", "the", "some", "something", "anything", "another", "more", "again", "today",
    "tonight", "movie", "movies", "films", "flick", "flicks", "show", "shows", "series", "episode",
    "episodes", "with", "about", "for", "in", "into", "of", "to", "be", "mood", "want", "wanna", "like",
    "need", "see", "watch", "watching", "seeing", "feel", "suggest", "recommend", "me", "us",
    "allowed", "fan", "big", "huge", "kids", "that", "it", "is", "are", "do", "does", "did", "those",
    "these", "have", "has", "stand",
})
# Fuellwoerter, nach denen ein Komma die Verneinung NICHT beendet: "keine
# Lust, Horror zu schauen", "nichts, was gruselig ist", "keinen Film, in dem ..."
_OBJEKT_FUELL = frozenset({
    "lust", "bock", "fan", "film", "filme", "serie", "serien", "movie", "movies", "show", "shows",
    "etwas", "was", "irgendwas", "something", "anything", "ein", "eine", "einen", "a", "an", "any",
    "the", "so", "son", "sone", "mehr", "more", "nochmal", "wieder", "again", "auf", "mit", "with",
    "von", "of",
})
# Woerter mit Genre-Bezug, die "mit" ein zweites Genre verbinden ("keine
# Komoedie mit Romantik" meint nur die Mischung).
_MIT = frozenset({"mit", "with", "über", "ueber", "about", "von", "of"})
_KONJ = frozenset({"oder", "or", "und", "and", "sowie", "bzw", "beziehungsweise", "noch", "nor"})
_UND_KONJ = frozenset({"und", "and", "sowie"})
_NUR = frozenset({"nur", "bloß", "bloss", "only", "just", "merely"})       # "nicht nur", "not just"
_ALS = frozenset({"als", "außer", "ausser", "except", "than"})            # "nichts (anderes) als Horror"
_WARUM = frozenset({"warum", "wieso", "weshalb", "why"})                  # "warum nicht ...", "why not"
_GEGEN = frozenset({"gegen", "against"})                                  # "nichts gegen Horror"
_WISSEN = frozenset({"weiß", "weiss", "know"})                            # "ich weiß nicht ..."
# Verneinung, die gar nicht dem Genre gilt: "keine Ahnung, was Lustiges",
# "no problem with horror", "can't decide: comedy or drama", "wouldn't mind".
_KEIN_NEIN = frozenset({"ahnung", "idea", "clue", "problem", "problems", "sorge", "sorgen", "worries",
                        "matter", "angst", "fear", "mind", "decide", "sure", "entscheiden", "sicher"})
_MUSS = frozenset({"muss", "müssen", "muessen", "muß", "brauchst", "braucht", "must"})
_HABEN = frozenset({"have", "has", "need", "needs"})                       # "doesn't have to be"
_ZU = frozenset({"zu", "too", "allzu", "overly"})                          # "nicht zu lange Komoedie"
_VIEL = frozenset({"viel", "much", "many"})
_VORZUG = frozenset({"lieber", "eher", "rather", "prefer", "prefers", "preferably", "preferred"})
_MEHR = frozenset({"mehr", "more"})
_SUBJEKT = frozenset({"ihr", "du", "es", "das", "wir", "sie", "man", "there", "you", "we", "they", "it", "i"})
_FRAGE_VERB = frozenset({"habt", "hast", "haben", "gibt", "gibts", "ist", "sind", "kannst", "könnt",
                         "koennt", "kann", "hättet", "hättest", "habts", "is", "are", "do", "does",
                         "have", "has", "can", "could", "would"})
# Verneinung hinter dem Genre: "Horror bitte nicht", "Horror mag ich nicht",
# "Komoedie ja, Horror nein", "horror isn't our thing".
_NACH_VOR = frozenset({"aber", "bitte", "please", "ich", "wir", "mag", "mögen", "moegen", "will", "wollen",
                       "heute", "mal", "auch", "is", "are", "ist", "sind", "really", "wirklich", "eher",
                       "für", "mich", "uns", "me", "us", "for", "filme", "film", "movies", "movie",
                       "sowas", "finde", "find", "gucke", "schaue", "schauen", "watch", "lieber"})
_NACH_NEG = frozenset({"nein", "nö", "noe", "nee", "nope", "no", "nicht", "not", "keinesfalls"})
_NACH_DANACH = frozenset({"so", "gern", "gerne", "mehr", "more", "again", "wieder", "schon", "bitte",
                          "please", "danke", "thanks", "heute", "today", "tonight", "our", "my", "thing",
                          "cup", "of", "tea", "mein", "meins", "unser", "ding", "sache", "wirklich",
                          "really", "sehr", "mal", "bloß", "lieber", "eher", "für", "mich", "me", "us",
                          "uns", "for", "leiden", "ausstehen", "abhaben"})
_NEIN_ANTWORT = re.compile(r"(?:aber\s+)?(?:heute\s+)?(?:bitte\s+|please\s+)?(?:nein|nö|noe|nee|nope|no|nicht|bloß nicht|lieber nicht"
                           r"|eher nicht|auf keinen fall)(?:\s+(?:danke|thanks|bitte|please))?")
_USW = re.compile(r"\s*(?:,\s*)?(?:usw|etc|u\.\s*s\.\s*w|oder so|oder sowas|und so weiter|und so|or so"
                  r"|and so on|or something)(?![\wäöüß])")
_F = "|".join(sorted(_FUELL, key=len, reverse=True))
_VOR_LISTE = r"-?\s*(?:(?:" + _F + r")(?![\wäöüß])\s*)*,?\s*"
_NACH_LISTE = r"(?:\s+(?:" + _F + r")(?![\wäöüß]))*\s*"
# Aufzaehlung zwischen zwei Genre-Woertern: "Horror oder Thriller", "horror
# films or war films", "Horror-, Kriegs- oder Actionfilme", "Horror/Thriller".
_LISTE_ODER = re.compile(_VOR_LISTE + r"(?:/|(?:oder|or|bzw\.?|beziehungsweise)(?![\wäöüß]))" + _NACH_LISTE)
_LISTE_UND = re.compile(_VOR_LISTE + r"(?:&|(?:und|and|sowie)(?![\wäöüß]))\s*")
_LISTE_KOMMA = re.compile(r"\s*(?:(?:" + _F + r")(?![\wäöüß])\s*)*," + _NACH_LISTE)
_LISTE_STRICH = re.compile(r"-\s*,?\s*")
# Zwei Genre-Woerter als eine Sache: "romantische Komoedie", "Horror-Komoedie",
# "Komoedie mit Romantik".
_ZUSAMMEN = re.compile(r"\s+|-|\s+(?:mit|with)\s+(?:(?:" + _F + r")(?![\wäöüß])\s+)*")
# Englisches "war" nur in englischem Text ("Es war ein langer Tag" ist kein Krieg).
_DE_WOERTER = frozenset({"der", "die", "das", "und", "ist", "ein", "eine", "einen", "kein", "keine",
                         "keinen", "nicht", "nichts", "mit", "ohne", "für", "bitte", "es", "ich", "wir",
                         "heute", "was", "auch", "aber", "oder", "mal", "noch", "schon", "zu", "nach",
                         "über", "sind", "haben", "habt", "gibt", "lieber", "eher", "gerne", "gern",
                         "letzte", "letzten", "tag", "abend", "mag", "will", "sehr", "er", "sie"})
_EN_WOERTER = frozenset({"the", "a", "an", "and", "or", "no", "not", "nothing", "without", "with",
                         "something", "anything", "please", "movie", "movies", "films", "i", "we", "want",
                         "like", "for", "tonight", "today", "some", "any", "but", "nor", "neither", "is",
                         "are", "of", "about", "me"})
_WAR_DANACH = frozenset({"movie", "movies", "film", "films", "drama", "dramas", "story", "stories", "epic",
                         "epics", "thriller", "thrillers", "documentary", "documentaries", "flick", "flicks"})
# Anteile der Skalenbreite (Begruendung oben).
MOOD_GENRE_ZIEL = 0.6
MOOD_GENRE_DECKEL = 1.0
MOOD_GENRE_RANG = 1.0


def _satzteil(t: str, a: int) -> tuple[int, str, bool, bool]:
    """(Anfang, Grenzwort, nach_verneinung, erster_im_satz) des Satzteils vor Position a.

    Ein Komma beendet eine Verneinung nur, wenn sie davor schon ihr Ziel hat:
    "Kein Horror, Komoedie" ja, "nichts, was gruselig ist" nein.
    """
    anfang, grenze, nach_nein, erster = 0, "", False, True
    for g in _GRENZE.finditer(t, 0, a):
        tok = g.group().strip()
        if tok == ",":
            stueck = _WORT.findall(t[anfang:g.start()])
            idx = max((x for x, w in enumerate(stueck) if w in _VERNEINUNG), default=None)
            if idx is not None and all(w in _OBJEKT_FUELL for w in stueck[idx + 1:]):
                continue
            nach_nein = idx is not None
            erster = False
        elif _SATZENDE.fullmatch(tok):
            nach_nein, erster = False, True
        else:
            nach_nein, erster = False, False
        anfang, grenze = g.end(), tok
    return anfang, grenze, nach_nein, erster


def _ist_deutsch(t: str) -> bool:
    w = _WORT.findall(t)
    de = sum(x in _DE_WOERTER for x in w)
    return de > 0 and de >= sum(x in _EN_WOERTER for x in w)


def _nein_dahinter(t: str, e: int) -> Optional[int]:
    """Verneinung hinter dem Genre-Wort: "Horror bitte nicht", "Horror, nein danke".

    Gibt das Ende der Verneinung in ``t`` zurueck (fuer ohne_verneintes),
    sonst ``None``."""
    rest = t[e:]
    m = _SATZZEICHEN.search(rest)
    seg = rest[:m.start()] if m else rest
    ws = _WORT.findall(seg)
    k = 0
    while k < len(ws) and ws[k] in _NACH_VOR:
        k += 1
    if k < len(ws) and ws[k] in _NACH_NEG and all(w in _NACH_DANACH for w in ws[k + 1:]):
        return e + len(seg)
    if not ws and m and m.group().strip() in (",", "?", ":", "–", "—", "-"):
        weiter = rest[m.end():]
        m2 = _SATZZEICHEN.search(weiter)
        teil = weiter[:m2.start()] if m2 else weiter
        if _NEIN_ANTWORT.fullmatch(teil.strip()):
            return e + m.end() + len(teil)
    return None


def _letztes_wort(t: str, wort: str, bis: int) -> int:
    """Anfang des letzten ganzen Worts ``wort`` vor Position ``bis``."""
    treffer = list(re.finditer(r"(?<![\wäöüß])" + re.escape(wort) + r"(?![\wäöüß])", t[:bis]))
    return treffer[-1].start() if treffer else bis


def _verneinung(t: str, a: int, e: int, genre_starts: set[int]) -> dict:
    """Stufe ("ja"|"halb"|"nein") des Genre-Worts t[a:e] und was dazu fuehrte.

    ``von``/``bis``: bei "nein" die ganze Verneinung in ``t`` ("keine Lust auf
    Horror", "Horror bitte nicht") - die nimmt ohne_verneintes vor der Suche
    heraus. Sonst nur das Genre-Wort."""
    anfang, grenze, nach_nein, erster = _satzteil(t, a)
    info = {"art": "ja", "undhart": False, "kontrast": grenze in _KONTRAST, "nach_nein": nach_nein,
            "von": a, "bis": e}

    def stufe(art: str, undhart: bool = False, von: Optional[int] = None,
              bis: Optional[int] = None) -> dict:
        info["art"], info["undhart"] = art, undhart
        if von is not None:
            info["von"] = von
        if bis is not None:
            info["bis"] = bis
        return info

    def oder_dahinter(sonst: str) -> dict:
        ende = _nein_dahinter(t, e)
        return stufe("nein", bis=ende) if ende else stufe(sonst)

    vorn = t[:a]
    phrase = _VERNEINUNG_PHRASE.search(vorn)
    if phrase:
        davor = _WORT.findall(vorn[:phrase.start()])
        return stufe("ja" if davor and davor[-1] in _NICHTS | {"none"} else "nein", True,
                     von=phrase.start())
    if a and t[a - 1] == "-" and (a == 1 or t[a - 2].isspace()):
        return stufe("nein", von=a - 1)                          # "comedy -horror"
    satz = _WORT.findall(t[max((m.end() for m in _SATZENDE.finditer(t, 0, a)), default=0):a])
    kern = [w for w in satz if w not in _FUELL or w == "noch"]
    if kern and (kern[-1] == "nor" or (kern[-1] == "noch" and {"weder", "neither"} & set(kern[:-1]))):
        return stufe("nein", True, von=_letztes_wort(t, kern[-1], a))   # "weder Horror noch Krieg"
    if kern and kern[-1] in ("als", "than", "over") and _VORZUG & set(kern[:-1]):
        return stufe("nein", von=_letztes_wort(t, kern[-1], a))  # "lieber Komoedie als Horror"
    if kern and kern[-1] in ("als", "than") and _MEHR & set(kern[:-1]):
        return stufe("halb")                                     # "mehr Komoedie als Horror"

    ws = [(m.group(), anfang + m.start()) for m in _WORT.finditer(t[anfang:a])]
    woerter = [w for w, _p in ws]

    def frei(x: int) -> bool:
        w, p = ws[x]
        return w not in _FUELL and w not in _VERNEINUNG and w not in _SCHWACH and w not in _KONJ \
            and p not in genre_starts

    # Klares Nein: zwischen Verneinung und Genre nur Fuellwoerter, hoechstens
    # ein Eigenschaftswort direkt davor (in langen Wendungen wie "not in the
    # mood for a sad drama") und eine Aufzaehlung ("nichts mit Zombies oder Horror").
    j, klar, konj, mit, fuell = None, False, None, False, 0
    x = len(ws) - 1
    adj = x >= 0 and frei(x)
    if adj:
        x -= 1
    while x >= 0:
        w = woerter[x]
        if w in _VERNEINUNG or w in _SCHWACH:
            j, klar = x, True
            break
        if w in _FUELL:
            fuell += 1
            mit = mit or w in _MIT
            x -= 1
            continue
        if konj is None and w in _KONJ:
            y = x - 1
            while y >= 0 and woerter[y] in _FUELL:
                y -= 1
            if y >= 0 and frei(y):
                konj, x = w, y - 1
                continue
        break
    if klar and adj and fuell < 2:
        j, klar = None, False
    if j is None:                                    # sonst: eines der drei Woerter davor
        for x in range(len(ws) - 1, max(len(ws) - 4, -1), -1):
            if woerter[x] in _VERNEINUNG or woerter[x] in _SCHWACH:
                j = x
                break
    if j is None:
        return oder_dahinter("ja")

    neg = woerter[j]
    nach = woerter[j + 1] if j + 1 < len(ws) else ""
    nach2 = woerter[j + 2] if j + 2 < len(ws) else ""
    vor = woerter[j - 1] if j else ""
    davor = woerter[:j]
    ende = _SATZZEICHEN.search(t[e:])
    frage = bool(woerter) and (
        (woerter[0] in _FRAGE_VERB and (woerter[0] == "gibts" or (woerter[1:2] and woerter[1] in _SUBJEKT)
                                       or (woerter[1:3] and woerter[1] in ("nicht", "not")
                                           and len(woerter) > 2 and woerter[2] in _SUBJEKT)))
        or (erster and bool(ende) and ende.group().strip() == "?"))
    vor_grenze = [w for w in _WORT.findall(t[:anfang]) if w != grenze][-1:] if anfang else []
    if nach in _NUR or nach in _KEIN_NEIN:
        return stufe("ja")
    if neg in _NICHTS and (nach in _ALS or nach2 in _ALS or nach == "like"):
        return stufe("ja")                           # "nichts als", "nichts Besseres als", "nothing like"
    if neg in _AUSSER and any(w in _KEIN | _NICHTS | {"none"} for w in davor):
        return stufe("ja")                           # "keine Filme ausser Komoedien"
    if neg in {"nicht", "not"} | _KEIN and any(w in _WARUM for w in davor):
        return stufe("ja")                           # "Warum nicht eine Komoedie?"
    if neg in _OHNE and not frage and (vor in ("nicht", "not") or (
            len(davor) >= 2 and davor[-2] in _KEIN and vor not in _VERNEINUNG and vor not in _KONJ)):
        return stufe("ja")                           # "nicht ohne Humor", "kein Film ohne Humor"
    if nach in _ZU and j + 2 < len(ws):
        return stufe("halb" if nach2 in _VIEL else "ja")   # "nicht zu lange Komoedie"
    if neg in _SCHWACH or nach in _GEGEN or vor in _WISSEN:
        return oder_dahinter("halb")                 # "nix gegen Horror, aber heute nicht"
    if neg in ("nicht", "not") and (vor in _MUSS or vor_grenze and vor_grenze[0] in _MUSS
                                    or (nach in _HABEN and nach2 == "to")):
        return stufe("halb")                         # "muss nicht lustig sein", "doesn't have to be"
    if frage and neg not in _OHNE:
        return stufe("halb")                         # "Habt ihr keine Komoedie?"
    if not klar:
        return oder_dahinter("halb")                 # "kein Horror und Thriller auch nicht"
    undhart = neg in _UND_HART or mit
    if konj in _UND_KONJ and not undhart:
        return stufe("halb")
    if re.match(r"\s+(?:ohne|without)\s", t[e:]):
        return stufe("halb")                         # "keine Action ohne Humor"
    return stufe("nein", undhart, von=ws[j][1])


# Ein Wunsch ist kurz; die Begrenzung haelt eingefuegte Romane billig.
_LESEN_MAX = 1000
_CANNOT = re.compile("cannot")


def _normalisiert(text: Optional[str]) -> tuple[str, Optional[list[int]]]:
    """Der Text, wie die Genre-Erkennung ihn liest (klein, "don't" -> "do
    not"), und je Zeichen seine Stelle im Original - damit sich eine
    Fundstelle im Original wiederfinden laesst. ``None`` statt der Karte, wenn
    das Kleinschreiben die Laenge aendert (sehr seltene Sonderzeichen)."""
    roh = (text or "")[:_LESEN_MAX]
    t = roh.lower()
    karte: Optional[list[int]] = list(range(len(t))) if len(t) == len(roh) else None
    for rx, ersatz in ((_CANNOT, "can not"), (_NT, " not"), (_NT_OHNE, r"\1 not")):
        teile, neu_karte, pos = [], [], 0
        for m in rx.finditer(t):
            r = m.expand(ersatz)
            teile += [t[pos:m.start()], r]
            if karte is not None:
                neu_karte += karte[pos:m.start()]
                # Gleicher Anfang und gleiches Ende behalten ihre Stelle, der
                # Rest zeigt auf das erste abweichende Zeichen: "dont" -> "do
                # not" legt "not" auf das "n", damit "do" stehen bleibt.
                o = m.group()
                vorn = 0
                while vorn < min(len(o), len(r)) and o[vorn] == r[vorn]:
                    vorn += 1
                hinten = 0
                while (hinten < min(len(o), len(r)) - vorn
                       and o[-1 - hinten] == r[-1 - hinten]):
                    hinten += 1
                for i in range(len(r)):
                    if i < vorn:
                        q = m.start() + i
                    elif i >= len(r) - hinten:
                        q = m.end() - (len(r) - i)
                    else:
                        q = m.start() + vorn
                    neu_karte.append(karte[min(q, m.end() - 1)])
            pos = m.end()
        teile.append(t[pos:])
        if karte is not None:
            neu_karte += karte[pos:]
            karte = neu_karte
        t = "".join(teile)
    return t, karte


def _genres_lesen(text: Optional[str]) -> tuple[set[str], set[str]]:
    """(genannte, ausgeschlossene) Genre-Namen einer Anfrage, klein geschrieben."""
    ja, nein, _stellen = _genres_lesen_voll(text)
    return ja, nein


def _genres_lesen_voll(text: Optional[str]) -> tuple[set[str], set[str], list[tuple[int, int]]]:
    """Wie _genres_lesen, dazu die Stellen im ORIGINALTEXT (Anfang, Ende), die
    vor einer Vektorsuche heraus muessen: jede Verneinung eines Genres ("kein
    Krimi", "Horror bitte nicht") und jede Nennung eines Genres, das am Ende
    ausgeschlossen ist ("Der letzte Film war Horror, heute nichts Gruseliges")."""
    t, karte = _normalisiert(text)
    deutsch = _ist_deutsch(t)
    roh = []
    for i, (muster, _namen) in enumerate(_GENRE_MUSTER):
        for m in muster.finditer(t):
            if m.group() == "war" and deutsch:
                naechstes = _WORT.search(t, m.end())
                if not (naechstes and not t[m.end():naechstes.start()].strip()
                        and naechstes.group() in _WAR_DANACH):
                    continue
            innen = {k for k, inn in enumerate(_GENRE_INNEN) if k != i and inn.search(m.group(), 1)}
            roh.append((m.start(), m.end(), {i} | innen))
    roh.sort(key=lambda r: (r[0], -r[1]))
    treffer = []
    for r in roh:
        if not treffer or r[0] >= treffer[-1][1]:
            treffer.append(r)
    starts = {a for a, _e, _i in treffer}
    st = [_verneinung(t, a, e, starts) for a, e, _i in treffer]
    for k, (a, e, idx) in enumerate(treffer):
        if len(idx) > 1:                              # "Horrorkomoedie": nur die Mischung
            st[k]["art"] = "halb" if st[k]["art"] == "nein" else st[k]["art"]
    for k in range(len(treffer)):
        a, e, _i = treffer[k]
        cur = st[k]
        cur.setdefault("liste", False)
        if k and cur["art"] != "nein" and st[k - 1]["art"] != "ja":
            prev = st[k - 1]
            zw = t[treffer[k - 1][1]:a]
            # In einer verneinten Aufzaehlung gehoert das Bindewort mit zur
            # Verneinung ("kein Horror[ oder Thriller]").
            if _LISTE_STRICH.fullmatch(zw) or _LISTE_ODER.fullmatch(zw) or (
                    _LISTE_KOMMA.fullmatch(zw) and prev.get("liste")):
                cur.update(art=prev["art"], undhart=prev["undhart"], liste=True,
                           von=treffer[k - 1][1])
                continue
            if _LISTE_UND.fullmatch(zw):
                cur.update(art="nein" if prev["art"] == "nein" and prev["undhart"] else "halb",
                           undhart=prev["undhart"], liste=True, von=treffer[k - 1][1])
                continue
        if cur["art"] == "ja" and cur["nach_nein"] and not cur["kontrast"]:
            # Aufzaehlung hinter einer Verneinung: "Kein Horror, Krieg oder
            # Thriller" ist unklar, "ohne Horror, Krieg und Thriller" nicht.
            nxt = treffer[k + 1][0] if k + 1 < len(treffer) else None
            zw_n = t[e:nxt] if nxt is not None else ""
            if (nxt is not None and (_LISTE_ODER.fullmatch(zw_n) or _LISTE_UND.fullmatch(zw_n)
                                     or _LISTE_KOMMA.fullmatch(zw_n))) or _USW.match(t[e:]):
                prev = st[k - 1] if k else None
                hart = bool(prev and prev["art"] == "nein" and prev["undhart"]
                            and _LISTE_KOMMA.fullmatch(t[treffer[k - 1][1]:a]))
                cur.update(art="nein" if hart else "halb", undhart=hart, liste=True,
                           von=treffer[k - 1][1] if hart else cur["von"])
    for k in range(len(treffer) - 1):                 # "keine romantische Komoedie"
        if st[k]["art"] == "nein" and not st[k].get("liste") and _ZUSAMMEN.fullmatch(
                t[treffer[k][1]:treffer[k + 1][0]]):
            st[k]["art"] = "halb"
            if st[k + 1]["art"] == "nein":
                st[k + 1]["art"] = "halb"
    ja: set[str] = set()
    nein: set[str] = set()
    nein_idx: set[int] = set()
    for i, (_muster, namen) in enumerate(_GENRE_MUSTER):
        mein = [(st[k], k) for k, tr in enumerate(treffer) if i in tr[2]]
        hat_ja = [s for s, _k in mein if s["art"] == "ja"]
        hat_nein = [s for s, _k in mein if s["art"] == "nein"]
        if hat_ja and hat_nein:
            # "nichts Lustiges, aber etwas Witziges": ja. "Der letzte Film war
            # Horror, heute nichts Gruseliges": nein. "animated but not anime": unklar.
            if any(s["kontrast"] for s in hat_ja):
                ja |= namen
            elif any(s["kontrast"] for s in hat_nein):
                pass
            else:
                nein |= namen
                nein_idx.add(i)
        elif hat_ja:
            ja |= namen
        elif hat_nein:
            nein |= namen
            nein_idx.add(i)
    stellen: list[tuple[int, int]] = []
    if karte is not None:
        for (a, e, idx), s_ in zip(treffer, st):
            if s_["art"] == "nein":
                von, bis = s_["von"], s_["bis"]
            elif s_["art"] == "ja" and idx <= nein_idx:
                von, bis = a, e
            else:
                continue
            if 0 <= von < bis <= len(karte):
                stellen.append((karte[von], karte[bis - 1] + 1))
    return ja, nein, stellen


def genres_aus_text(text: Optional[str]) -> set[str]:
    """Genre-Namen (klein geschrieben), die eine Anfrage ausdruecklich nennt.

    Ein verneintes Genre ("kein Horror", "ohne Krieg") zaehlt nicht.
    """
    return _genres_lesen(text)[0]


def genres_verneint(text: Optional[str]) -> set[str]:
    """Genre-Namen, die eine Anfrage ausdruecklich ausschliesst.

    "nichts Lustiges", "kein Horror", "Komoedie ohne Krieg". Das
    Einbettungsmodell versteht kein "nicht" - fuer "bitte nichts Lustiges"
    lieferte es Komoedien. Wird dasselbe Genre auch bejaht ("nichts Lustiges,
    aber etwas Witziges"), ist es nicht ausgeschlossen.
    """
    return _genres_lesen(text)[1]


# Was nach dem Herausnehmen vorn oder hinten haengen bleibt ("Raub, aber").
_RAND_VORN = re.compile(r"^(?:[\s,.;:–—-]|(?:aber|but|und|and|oder|or|sondern|jedoch|bitte|please)"
                        r"(?![\wäöüß]))+", re.IGNORECASE)
_RAND_HINTEN = re.compile(r"(?:[\s,;:–—-]|(?<![\wäöüß])(?:aber|but|und|and|oder|or|sondern|jedoch"
                          r"|bitte|please))+$", re.IGNORECASE)


def ohne_verneintes(text: Optional[str]) -> str:
    """Die Anfrage ohne ihre ausgeschlossenen Teile - fuer die Vektorsuche.

    Das Einbettungsmodell versteht kein "nicht": "Raub, aber kein Krimi"
    landete mitten zwischen den Krimis, die der Genre-Filter danach alle
    hinauswarf - es blieben 0 Treffer (Testbericht). Gesucht wird jetzt nur
    nach "Raub"; den Krimi haelt weiter ohne_genres fern. Ohne Verneinung
    kommt der Text unveraendert zurueck."""
    text = text or ""
    stellen = sorted(_genres_lesen_voll(text)[2])
    if not stellen:
        return text
    teile, pos = [], 0
    for von, bis in stellen:
        if von > pos:
            teile.append(text[pos:von])
        pos = max(pos, bis)
    teile.append(text[pos:])
    rest = " ".join(" ".join(teile).split())
    rest = re.sub(r"\s+([,.;:!?])", r"\1", rest)
    rest = re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", rest)
    rest = _RAND_HINTEN.sub("", _RAND_VORN.sub("", rest))
    return rest.strip()


# Woerter ohne eigenen Inhalt fuer die Suche. Bleibt nach dem Herausnehmen
# nur so etwas uebrig ("bitte", "ein Film, aber"), gibt es nichts zu suchen.
_OHNE_INHALT = (_FUELL | _DE_WOERTER | _EN_WOERTER | _NACH_VOR | _NACH_DANACH | _KONTRAST | _VERNEINUNG
                | _KONJ | _NACH_NEG | frozenset({
                    "ja", "yes", "irgendetwas", "egal", "hauptsache", "einfach", "gut", "good",
                    "schauen", "gucken", "abend", "nacht", "night", "evening", "something", "zusammen",
                    "together", "gemeinsam", "vielleicht", "maybe", "eher", "lieber", "gerne"}))


def hat_inhalt(text: Optional[str]) -> bool:
    """Steht in der Anfrage noch etwas, wonach sich suchen laesst?"""
    return any(len(w) > 1 and w not in _OHNE_INHALT and not w.isdigit()
               for w in _WORT.findall((text or "").lower()))


def ohne_genres(items: list[dict], verneint: set[str]) -> list[dict]:
    """Titel ohne die ausgeschlossenen Genres."""
    if not verneint:
        return items
    return [it for it in items
            if not ({str(g).strip().lower() for g in (it.get("genres") or [])} & verneint)]


def _genre_gewichten(items: list[dict], gefragt: set[str]) -> None:
    """Setzt je Treffer ``wert`` (Aufnahme, Prozent) und ``rang`` (Reihenfolge).

    Ohne Genre-Wort sind beide gleich ``score`` — das Verhalten bleibt dann
    genau das bisherige.
    """
    for it in items:
        it["genre_treffer"] = bool(gefragt) and bool(
            {str(g).strip().lower() for g in (it.get("genres") or [])} & gefragt)
    passend = [it.get("score") or 0 for it in items if it["genre_treffer"]]
    s = skala()
    breite = max(0.0, s["mood_ceil"] - s["mood_floor"])
    bonus = 0.0
    if passend:
        ziel = s["mood_floor"] + MOOD_GENRE_ZIEL * breite
        bonus = min(MOOD_GENRE_DECKEL * breite, max(0.0, ziel - max(passend)))
    for it in items:
        roh = it.get("score") or 0
        it["wert"] = roh + (bonus if it["genre_treffer"] else 0.0)
        it["rang"] = it["wert"] + (MOOD_GENRE_RANG * breite if it["genre_treffer"] else 0.0)

# Mindestzahl VERSCHIEDENER Titel, bevor eine Begruendung ein Signal
# behaupten darf ("diese Handschrift kennst du schon"). Eine einzige
# Sternebewertung machte vorher Spielberg zum Lieblingsregisseur.
REASON_MIN_BELEGE = 2
# Genres, die eine Begruendung nennen darf: die ersten, wie auf den Karten.
REASON_HAUPTGENRES = 2


# ---------------------------------------------------------------------------
# Texte fuer die Oberflaeche (Deutsch / Englisch)
# ---------------------------------------------------------------------------
# Alles, was als Begruendung, Hinweis oder Etikett in den Antworten steht. Die
# Auswahl der Formulierung je Film ist an movie_id gebunden (siehe
# _mechanical_reason): Tupel stehen fuer gleichwertige Varianten, und
# Deutsch und Englisch haben je Schluessel gleich viele — so bleibt die
# Wahl eines Films in beiden Sprachen dieselbe. Die deutschen Texte stehen
# woertlich so da, wie sie schon vorher ausgeliefert wurden.
_T = {
    "de": {
        # Substantive je Medientyp
        "n_pl_film": "Filme", "n_pl_serie": "Serien",
        "n_sg_film": "dieser Film", "n_sg_serie": "diese Serie",
        "n_acc_film": "diesen Film", "n_acc_serie": "diese Serie",

        # Einsteiger ohne Historie
        "start_stark": "Von der Community stark empfohlen ({rating:.1f} ★) — guter Einstieg in deine Bibliothek.",
        "start": "Beliebter Titel aus deiner Bibliothek — perfekt zum Reinkommen.",

        # Reihe
        "reihe_gesehen_mehrere": (
            'Gehört zu „{col}“, aus der du bereits mehrere Filme gesehen hast.',
            'Setzt die „{col}“-Reihe fort, von der du schon mehrere Teile kennst.',
        ),
        "reihe_gesehen_eine": (
            'Teil der Reihe „{col}“ — einen Film daraus hast du schon gesehen.',
        ),
        "reihe_bewertet_mehrere": (
            'Gehört zu „{col}“ — aus der Reihe hast du mehrere gut bewertet.',
        ),
        "reihe_bewertet_eine": (
            'Teil der Reihe „{col}“ — einen Film daraus hast du gut bewertet.',
        ),
        "reihe_merkliste_mehrere": (
            'Gehört zu „{col}“ — die Reihe steht mehrfach auf deiner Merkliste.',
        ),
        "reihe_merkliste_eine": (
            'Teil der Reihe „{col}“ — ein Film daraus steht auf deiner Merkliste.',
        ),

        # TMDB-Schwarm
        "tmdb_zwei": (
            'Wer „{a}“ und „{b}“ mochte, mochte oft auch {noun_acc}.',
            'Taucht bei TMDB immer wieder neben „{a}“ und „{b}“ auf.',
        ),
        "tmdb_eins": (
            'Wer „{a}“ mochte, mochte oft auch {noun_acc}.',
            'Taucht bei TMDB immer wieder neben „{a}“ auf.',
        ),

        # Regie
        "wer_regie": "Regie von {d}",
        "wer_serie": "Showrunner {d}",
        "regie_gesehen": (
            "{wer} — diese Handschrift war in deiner Sehhistorie schon öfter dabei.",
            "{wer} — von {d} hast du dir schon mehrere {noun_pl} angeschaut.",
        ),
        "regie_bewertet": (
            "{wer} — mehrere Titel dieser Handschrift hast du gut bewertet.",
            "{wer} — davon steht schon mehreres mit guter Note in deinem Profil.",
        ),
        "regie_merkliste": "{wer} — diese Handschrift steht mehrfach auf deiner Merkliste.",

        # Besetzung
        "und_name": " und {name}",
        "besetzung_gesehen": (
            "{a}{others_str} spielt mit — ein Gesicht, das in deiner Sehhistorie oft auftaucht.",
            "Mit {a}{others_str} — in mehreren Titeln zu sehen, die du geschaut hast.",
        ),
        "besetzung_bewertet": "Mit {a}{others_str} — in mehreren Titeln zu sehen, die du gut bewertet hast.",
        "besetzung_merkliste": "Mit {a}{others_str} — taucht mehrfach auf deiner Merkliste auf.",

        # Genre
        "genre2_gesehen": (
            "{g} trifft {secondary} — genau die Mischung, die du oft anschaust.",
            "Eine {g}/{secondary}-Kombi, wie sie in deiner Historie häufig vorkommt.",
        ),
        "genre2_bewertet": "{g} trifft {secondary} — beide Genres hast du mehrfach gut bewertet.",
        "genre2_merkliste": "{g} trifft {secondary} — beide Genres stehen mehrfach auf deiner Merkliste.",
        "genre1_gesehen": (
            "{g} — dein meistgesehenes Genre, und {noun_sg} passt ins Schema.",
            "{g} in klassischer Form — bedient dein Profil, ohne sich zu wiederholen.",
        ),
        "genre1_bewertet": "{g} — dieses Genre hast du mehrfach gut bewertet.",
        "genre1_merkliste": "{g} — dieses Genre steht mehrfach auf deiner Merkliste.",

        # Anker aus der Historie
        "anker_gesehen": (
            'Wenn dir „{anchor}“ gefallen hat, dürfte dieser Ton dich abholen.',
            'Schlägt in dieselbe Kerbe wie „{anchor}“ aus deiner Sehhistorie.',
            'Ähnliche Richtung wie „{anchor}“, das du schon gesehen hast.',
        ),
        "anker_bewertet": (
            'Schlägt in dieselbe Kerbe wie „{anchor}“, das du gut bewertet hast.',
            'Ähnliche Richtung wie „{anchor}“ aus deinen Favoriten.',
        ),
        "anker_schwach": 'Liegt auf der Linie deiner Favoriten — erinnert an „{anchor}“.',

        # Zeit
        "zeit_gesehen": (
            "Aus den {decade}ern — du schaust oft {noun_pl} aus dieser Zeit.",
            "{film_year} passt genau in dein bevorzugtes Zeitfenster.",
        ),
        "zeit": "{film_year} passt genau in dein bevorzugtes Zeitfenster.",

        # Wertung und Laufzeit
        "wertung_hoch": (
            "Community-Wertung {rating:.1f} ★ — ein echter Hochkaräter.",
            "Mit {rating:.1f} ★ unter den am besten bewerteten Titeln der Bibliothek.",
        ),
        "wertung_solide": "Solide {rating:.1f} ★ in der Community.",
        "laufzeit_kurz": (
            "Dazu kompakt mit {runtime} Min — passt auch an einen kurzen Abend.",
            "Kurz und knackig ({runtime} Min).",
        ),
        "laufzeit_lang": "Plane am besten den Abend komplett ein — {runtime} Min Laufzeit.",

        # Notnagel
        "notnagel_genre": "{genre} — dieses Genre steht in deinem Profil weit vorn.",
        "notnagel_wertung": "Community-Wertung {rating:.1f} ★ — {noun_sg} gehört zu den besser bewerteten Titeln deiner Bibliothek.",
        "notnagel_reihe": "Gehört zur Reihe „{reihe}“ in deiner Bibliothek.",
        "notnagel_jahr": "Aus dem Jahr {film_year} — noch nicht in deiner Historie.",
        "notnagel_gesehen": "Ausgewählt nach deinem bisherigen Sehverhalten.",
        "notnagel_markiert": "Ausgewählt nach dem, was du bisher markiert und bewertet hast.",

        # Raus aus der Blase
        "explore_genre": "{genre} — steht sonst selten in deiner Liste.",
        "explore_dekade": "Aus den {decade}ern — andere Epoche als sonst.",
        "explore_sonst": "Mal etwas ganz anderes als üblich.",

        # Hinweise
        "keine_kandidaten": "Keine ungesehenen Kandidaten gefunden.",
        "keine_serie": "Keine Serien-Empfehlung gefunden.",
        "hinweis_alter": "Dazu gibt es in deiner Bibliothek nichts mit passender Altersfreigabe.",
        "hinweis_treffer": "Dazu findet die KI in deiner Bibliothek keine guten Treffer.",
        "hinweis_ungefaehr": "Nichts trifft das genau – das kommt am nächsten.",
        "hinweis_gesehen_ungefaehr": "Was genau dazu passt, hast du schon gesehen – das kommt am nächsten.",
        "hinweis_profil": "Ohne das Ausgeschlossene – das passt sonst am besten zu dir.",
    },
    "en": {
        "n_pl_film": "movies", "n_pl_serie": "series",
        "n_sg_film": "this movie", "n_sg_serie": "this series",
        "n_acc_film": "this movie", "n_acc_serie": "this series",

        "start_stark": "Highly recommended by the community ({rating:.1f} ★) — a good way into your library.",
        "start": "A popular pick from your library — a great place to start.",

        "reihe_gesehen_mehrere": (
            "Part of “{col}”, and you've already watched several of its movies.",
            "Continues the “{col}” collection — you already know several parts of it.",
        ),
        "reihe_gesehen_eine": (
            "Part of the “{col}” collection — you've already watched one movie from it.",
        ),
        "reihe_bewertet_mehrere": (
            "Part of “{col}” — you've rated several from this collection highly.",
        ),
        "reihe_bewertet_eine": (
            "Part of the “{col}” collection — you rated one movie from it highly.",
        ),
        "reihe_merkliste_mehrere": (
            "Part of “{col}” — several of its movies are on your watchlist.",
        ),
        "reihe_merkliste_eine": (
            "Part of the “{col}” collection — one movie from it is on your watchlist.",
        ),

        "tmdb_zwei": (
            "People who liked “{a}” and “{b}” often liked {noun_acc} too.",
            "Keeps showing up on TMDB next to “{a}” and “{b}”.",
        ),
        "tmdb_eins": (
            "People who liked “{a}” often liked {noun_acc} too.",
            "Keeps showing up on TMDB next to “{a}”.",
        ),

        "wer_regie": "Directed by {d}",
        "wer_serie": "Showrunner {d}",
        "regie_gesehen": (
            "{wer} — this style has shown up in your watch history more than once.",
            "{wer} — you've already watched several of their {noun_pl}.",
        ),
        "regie_bewertet": (
            "{wer} — you've rated several titles in this style highly.",
            "{wer} — your profile already has several of their titles with good ratings.",
        ),
        "regie_merkliste": "{wer} — several titles in this style are on your watchlist.",

        "und_name": " and {name}",
        "besetzung_gesehen": (
            "{a}{others_str} in the cast — a familiar presence in your watch history.",
            "With {a}{others_str} — seen in several titles you've watched.",
        ),
        "besetzung_bewertet": "With {a}{others_str} — seen in several titles you rated highly.",
        "besetzung_merkliste": "With {a}{others_str} — a recurring name on your watchlist.",

        "genre2_gesehen": (
            "{g} meets {secondary} — exactly the mix you often watch.",
            "{g}/{secondary} combo — the kind that shows up often in your history.",
        ),
        "genre2_bewertet": "{g} meets {secondary} — you've rated several titles in both genres highly.",
        "genre2_merkliste": "{g} meets {secondary} — your watchlist has several titles in both genres.",
        "genre1_gesehen": (
            "{g} — your most-watched genre, and {noun_sg} fits the pattern.",
            "{g} in its classic form — suits your profile without repeating itself.",
        ),
        "genre1_bewertet": "{g} — you've rated several titles in this genre highly.",
        "genre1_merkliste": "{g} — your watchlist has several titles in this genre.",

        "anker_gesehen": (
            "If you enjoyed “{anchor}”, this tone should speak to you.",
            "In the same vein as “{anchor}” from your watch history.",
            "Similar in spirit to “{anchor}”, which you've already watched.",
        ),
        "anker_bewertet": (
            "In the same vein as “{anchor}”, which you rated highly.",
            "Similar in spirit to “{anchor}” from your favorites.",
        ),
        "anker_schwach": "In line with your favorites — reminiscent of “{anchor}”.",

        "zeit_gesehen": (
            "From the {decade}s — you often watch {noun_pl} from this era.",
            "{film_year} fits right into your preferred time window.",
        ),
        "zeit": "{film_year} fits right into your preferred time window.",

        "wertung_hoch": (
            "Community rating {rating:.1f} ★ — a real standout.",
            "At {rating:.1f} ★, among the best-rated titles in your library.",
        ),
        "wertung_solide": "A solid {rating:.1f} ★ from the community.",
        "laufzeit_kurz": (
            "Compact at {runtime} min — fits a short evening too.",
            "Short and punchy ({runtime} min).",
        ),
        "laufzeit_lang": "Best to clear your whole evening — {runtime} min runtime.",

        "notnagel_genre": "{genre} — this genre ranks near the top of your profile.",
        "notnagel_wertung": "Community rating {rating:.1f} ★ — {noun_sg} is among the better-rated titles in your library.",
        "notnagel_reihe": "Part of the “{reihe}” collection in your library.",
        "notnagel_jahr": "From {film_year} — not in your history yet.",
        "notnagel_gesehen": "Picked based on what you've watched so far.",
        "notnagel_markiert": "Picked based on what you've marked and rated so far.",

        "explore_genre": "{genre} — rarely on your list otherwise.",
        "explore_dekade": "From the {decade}s — a different era than usual.",
        "explore_sonst": "Something completely different for a change.",

        "keine_kandidaten": "No unwatched candidates found.",
        "keine_serie": "No series recommendation found.",
        "hinweis_alter": "Nothing in your library has a matching age rating.",
        "hinweis_treffer": "The AI finds no good matches for this in your library.",
        "hinweis_ungefaehr": "Nothing matches this exactly – these come closest.",
        "hinweis_gesehen_ungefaehr": "You have already seen what matches this exactly – these come closest.",
        "hinweis_profil": "Leaving out what you excluded – these suit you best otherwise.",
    },
}


def _sp(sprache: Optional[str]) -> str:
    """Sprachcode: der uebergebene, sonst der der laufenden Anfrage (texte.aktuell).
    Hintergrundarbeit muss die Sprache des Nutzers selbst uebergeben, eine
    ContextVar erbt kein Thread."""
    return texte.normalisieren(sprache) or texte.aktuell()


def _t(schluessel: str, sprache: Optional[str] = None, **werte) -> str:
    return texte.waehle(_T, schluessel, sprache, **werte)


def _wahl(rng, schluessel: str, sprache: str, **werte) -> str:
    """Eine von mehreren gleichwertigen Formulierungen, per ``rng`` gewaehlt.

    Ruft ``rng.choice`` auch bei nur EINER Variante auf — so verbraucht jeder
    Film in beiden Sprachen dieselbe Zufallsfolge."""
    varianten = ((_T.get(sprache) or {}).get(schluessel)
                 or _T[texte.STANDARD][schluessel])
    return rng.choice(varianten).format(**werte)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _decade(year: Optional[int]) -> Optional[int]:
    return (year // 10) * 10 if year else None


def _load_movie(mid: str) -> Optional[Movie]:
    with get_session() as s:
        return s.get(Movie, mid)


def _hydrate(items: list[dict]) -> list[dict]:
    """Attach full Movie / Series / Episode data to score items. Each result
    gains a ``media_type`` key so downstream UIs can route detail-page
    links."""
    if not items:
        return []
    ids = [it["movie_id"] for it in items]
    from database import Series, Episode
    with get_session() as s:
        movies = s.exec(select(Movie).where(Movie.id.in_(ids))).all()
        series = s.exec(select(Series).where(Series.id.in_(ids))).all()
        episodes = s.exec(select(Episode).where(Episode.id.in_(ids))).all()
        # Look up series names for episode hits
        ep_series_ids = {e.series_id for e in episodes}
        ep_series_rows = s.exec(
            select(Series).where(Series.id.in_(ep_series_ids))
        ).all() if ep_series_ids else []
    movie_by_id = {m.id: m for m in movies}
    series_by_id = {ser.id: ser for ser in series}
    episode_by_id = {e.id: e for e in episodes}
    ep_series_by_id = {ser.id: ser for ser in ep_series_rows}
    out = []
    for it in items:
        mid = it["movie_id"]
        if mid in movie_by_id:
            m = movie_by_id[mid]
            out.append({
                **it,
                "media_type": "movie",
                "name": m.name,
                "year": m.year,
                "genres": [g for g in m.genres.split(",") if g],
                "collections": [c for c in m.collection_names.split(",") if c],
                "collection_ids": [c for c in m.collection_ids.split(",") if c],
                "directors": [d for d in m.directors.split(",") if d],
                "actors": [a for a in m.actors.split(",") if a],
                "overview": m.overview,
                "rating": m.community_rating,
                # Altersfreigabe (FSK-0/6/12/16/18, G, PG, PG-13, R, NC-17,
                # NR). Stand hier frueher nicht drin — deshalb konnte auf
                # "fuer Kinder" ein FSK-16-Thriller ganz vorne landen.
                "official_rating": m.official_rating,
                "runtime_min": m.runtime_min,
                "poster_url": f"/image/{m.id}",
            })
        elif mid in series_by_id:
            ser = series_by_id[mid]
            out.append({
                **it,
                "media_type": "series",
                "name": ser.name,
                "year": ser.year,
                "genres": [g for g in ser.genres.split(",") if g],
                "collections": [],
                "collection_ids": [],
                "directors": [c for c in ser.creators.split(",") if c],
                "actors": [a for a in ser.actors.split(",") if a],
                "overview": ser.overview,
                "rating": ser.community_rating,
                # Serien tragen andere Etiketten als Filme (TV-14, TV-MA,
                # "12+"), siehe `mindestalter`.
                "official_rating": ser.official_rating,
                # Use average episode length so runtime filters do something
                # sensible against series too.
                "runtime_min": ser.runtime_min_avg,
                "season_count": ser.season_count,
                "episode_count": ser.episode_count,
                "status": ser.status,
                "poster_url": f"/image/{ser.id}",
            })
        elif mid in episode_by_id:
            ep = episode_by_id[mid]
            sname = ep_series_by_id.get(ep.series_id)
            label = ""
            if ep.season is not None and ep.episode is not None:
                label = f"S{ep.season}E{ep.episode}"
            out.append({
                **it,
                "media_type": "episode",
                "name": f"{sname.name if sname else 'Episode'} · {label}: {ep.name}".strip(),
                "year": ep.air_date.year if ep.air_date else None,
                "genres": [g for g in (sname.genres.split(",") if sname else []) if g],
                "collections": [],
                "collection_ids": [],
                "directors": [],
                "actors": [],
                "overview": ep.overview,
                "rating": None,
                # Folgen haben in Jellyfin selten eine eigene Freigabe. Ohne
                # das Erben von der Serie waere jede Folge "unbekannt" und
                # fiele bei gesetztem Altersfilter durch das Raster.
                "official_rating": sname.official_rating if sname else None,
                "runtime_min": ep.runtime_min,
                "series_id": ep.series_id,
                "season": ep.season,
                "episode": ep.episode,
                "label": label,
                "poster_url": f"/image/{ep.id}",
            })
    return out


# ---------------------------------------------------------------------------
# Altersfreigabe
# ---------------------------------------------------------------------------
# Die Freigabe steht in Movie.official_rating / Series.official_rating und war
# bis jetzt tote Last: `_hydrate` warf sie weg. Gezaehlt am 29.09.2026 stehen
# 441 von 451 Filmen mit einer Angabe in der Datenbank, Serien tragen daneben
# TV-Etiketten (TV-G/TV-PG/TV-14/TV-MA) und Zahlformen wie "12+".

# Feste Zuordnung Etikett -> Mindestalter. Wird VOR der Zahlenerkennung
# geprueft, sonst wuerde "PG-13" als 13 und "NC-17" als 17 gelesen.
_FREIGABE_MINDESTALTER: dict[str, Optional[int]] = {
    # deutsche Freigaben
    "FSK-0": 0, "FSK 0": 0, "FSK-6": 6, "FSK 6": 6,
    "FSK-12": 12, "FSK 12": 12, "FSK-16": 16, "FSK 16": 16,
    "FSK-18": 18, "FSK 18": 18,
    # US-Kinofreigaben
    "G": 0, "PG": 6, "PG-13": 12, "R": 16, "NC-17": 18,
    # US-Fernsehfreigaben (kommen bei Serien vor)
    "TV-Y": 0, "TV-G": 0, "TV-Y7": 7, "TV-PG": 6, "TV-14": 14, "TV-MA": 16,
    # ausdruecklich OHNE Angabe — nicht mit "0" verwechseln
    "NR": None, "UNRATED": None, "NOT RATED": None, "UR": None,
}

_ZAHL_IN_FREIGABE = re.compile(r"(\d{1,2})")


def mindestalter(freigabe: Optional[str]) -> Optional[int]:
    """Altersfreigabe -> Mindestalter in Jahren.

    ``None`` heisst ausdruecklich "unbekannt" (leer, NR, unbekanntes Etikett)
    und NICHT "ab 0" — der Aufrufer muss selbst entscheiden, was er damit
    macht. Reihenfolge: feste Zuordnung zuerst, danach die Zahl im Etikett
    ("12+", "DE-16"), damit "PG-13" nicht als 13 durchrutscht.
    """
    if not freigabe:
        return None
    schluessel = freigabe.strip().upper()
    if schluessel in _FREIGABE_MINDESTALTER:
        return _FREIGABE_MINDESTALTER[schluessel]
    treffer = _ZAHL_IN_FREIGABE.search(schluessel)
    if treffer:
        wert = int(treffer.group(1))
        return wert if 0 <= wert <= 21 else None
    return None


def _erlaubt_bis_alter(item: dict, max_age: Optional[int]) -> bool:
    """Harter Altersfilter fuer einen hydrierten Treffer.

    Ohne gesetztes ``max_age`` bleibt alles drin. Ist es gesetzt, fliegen auch
    Titel OHNE Angabe raus: sonst rutschen genau die zehn ungeprueften Filme
    (und jede Serie mit exotischem Etikett) durch einen Filter, den jemand
    gerade fuer seine Kinder gesetzt hat. Keine stillschweigende Lockerung —
    lieber eine kurze Liste als ein falscher Treffer.
    """
    if max_age is None:
        return True
    alter = mindestalter(item.get("official_rating"))
    if alter is None:
        return False
    return alter <= max_age


# Woerter, die eine Anfrage als Kinder-Anfrage ausweisen. Bewusst eine feste
# Liste und kein Modellaufruf: die Erkennung muss nachvollziehbar und einzeln
# testbar bleiben. Verglichen wird auf ganze Woerter — sonst schluege
# "Kindheit" an, und "Film ueber eine Kindheit in den 70ern" waere ploetzlich
# ein Kinderfilm.
KINDER_WOERTER: frozenset[str] = frozenset({
    "kind", "kinds", "kindes", "kinder", "kindern",
    "kids", "kiddies", "nachwuchs",
})

# Zusammensetzungen und gebeugte Formen ueber den Wortstamm. "Kindgerechtes",
# "kindgerechten", "Familienfilme" sind dieselbe Aussage; sie alle einzeln
# aufzuzaehlen waere eine Liste, die beim naechsten Kasus wieder loechrig ist.
# Bewusst OHNE den Stamm "kinder": sonst faengt "Kinderei" mit, und vor allem
# waere "Kindheit" nur eine Buchstabenfolge entfernt.
KINDER_STAEMME: tuple[str, ...] = (
    "kindgerecht", "kindertauglich", "kinderfreundlich",
    "kinderfilm", "kinderserie", "kinderprogramm", "kinderkino",
    "familienfilm", "familienserie", "familientauglich",
    "familienabend", "familienkino",
    "kleinkind", "grundschulkind", "vorschulkind",
)

# Wendungen, die nur als ganze Phrase eindeutig sind. "kleinen" allein waere
# zu gierig ("die kleinen Dinge des Lebens").
KINDER_PHRASEN: tuple[str, ...] = (
    "fuer die kleinen", "für die kleinen",
    "fuer die kleinsten", "für die kleinsten",
    "mit den kindern", "mit den kleinen",
)

# Ausdrueckliche Altersangaben: "8 Jahre", "8-jaehrige", "ab 8".
_ALTERSANGABE = re.compile(
    # "ab 16 Jahren" ist keine Kinder-Angabe, sondern eine Untergrenze — der
    # Rueckblick schliesst sie hier aus; sie faellt unten unter _AB_ALTER.
    r"(?<!ab )\b(\d{1,2})\s*(?:-\s*)?(?:jahre|jahren|jahr|jährig\w*|jaehrig\w*)\b",
    re.IGNORECASE,
)
# "ab 16" ist im Deutschen eine MINDEST-Angabe: "Filme ab 16" meint FSK-16,
# nicht "hoechstens 16". Als Hoechstalter gelesen drehte es die Anfrage um und
# warf genau die Titel raus, die gemeint waren. Deshalb zaehlt "ab N" nur,
# wenn ohnehin von Kindern die Rede ist ("fuer Kinder ab 8").
_AB_ALTER = re.compile(r"\bab\s+(\d{1,2})\b", re.IGNORECASE)
# Zwei Alter nebeneinander ("Kinder, 8 und 11"). Eine einzelne blosse Zahl
# zaehlt NICHT mehr: "Film ueber 2 Kinder im Krieg" ergab sonst Hoechstalter 2,
# und davon ueberleben nur FSK-0-Titel.
_ALTERSPAAR = re.compile(r"\b(\d{1,2})\s*(?:und|,|&|\+)\s*(\d{1,2})\b")
_WORT = re.compile(r"[\wäöüß]+", re.UNICODE)

# Ohne genannte Zahl steht "Kinder" fuer diese Altersgrenze.
KINDER_STANDARD_ALTER = 6
# Auch eine genannte 16 fuehrt nicht ueber diese Grenze hinaus — wer nach
# einem Film "fuer die Kinder" fragt, meint keinen FSK-18-Titel.
KINDER_MAX_ALTER = 12


def altersgrenze_aus_text(text: Optional[str]) -> Optional[int]:
    """Erkennt Kinder-Anfragen im Freitext und liefert das Hoechstalter.

    Rueckgabe ``None`` = keine Kinder-Anfrage, also kein Filter.

    Regeln:
      * ein Wort aus ``KINDER_WOERTER``, ein Wort mit einem Stamm aus
        ``KINDER_STAEMME`` oder eine Wendung aus ``KINDER_PHRASEN`` loest aus,
      * eine ausdrueckliche Altersangabe ("ab 8", "8 Jahre", "8-jaehrige")
        loest ebenfalls aus,
      * "ab N" und Alterspaare ("8 und 11") zaehlen NUR, wenn ohnehin schon
        ein Kinderwort in der Anfrage steht. Sonst waere "Ocean's 11" eine
        Anfrage fuer Elfjaehrige und "Filme ab 16" ein Kinderfilter.
      * eine einzelne blosse Zahl zaehlt nie ("Film ueber 2 Kinder im Krieg").
      * genannt wird die kleinste Zahl, gedeckelt auf KINDER_MAX_ALTER.
    """
    if not text or not text.strip():
        return None
    klein = text.lower()
    woerter = {w for w in _WORT.findall(klein)}

    hat_kinderwort = (
        bool(woerter & KINDER_WOERTER)
        or any(w.startswith(st) for w in woerter for st in KINDER_STAEMME)
        or any(ph in klein for ph in KINDER_PHRASEN)
    )

    zahlen: list[int] = []
    for m in _ALTERSANGABE.finditer(klein):
        zahlen.append(int(m.group(1)))
    if hat_kinderwort:
        for m in _AB_ALTER.finditer(klein):
            zahlen.append(int(m.group(1)))
        for m in _ALTERSPAAR.finditer(klein):
            zahlen += [int(m.group(1)), int(m.group(2))]

    # Nur plausible Kinderalter. 0 ist erlaubt, ab 18 ist es keine
    # Kinder-Angabe mehr, sondern eher eine Jahreszahl oder Laufzeit.
    zahlen = [z for z in zahlen if 0 <= z <= 17]

    if not hat_kinderwort and not zahlen:
        return None
    if zahlen:
        return min(min(zahlen), KINDER_MAX_ALTER)
    return KINDER_STANDARD_ALTER


# ---------------------------------------------------------------------------
# Diversity filter
# ---------------------------------------------------------------------------

def _pick_diverse(candidates: list[dict], n: int,
                  require_collections: bool = True,
                  require_decades: bool = True,
                  require_genres: bool = True) -> list[dict]:
    """Greedy select N items und halte dabei die Diversitaetsgarantie ein.

    Die alte Fassung filterte in der Auswahlschleife *nur* nach Collection und
    pruefte Genres/Dekaden erst hinterher. Fiel diese Pruefung durch, wurde als
    "Relaxation" ausgerechnet die Collection-Bedingung fallengelassen — im
    Stresstest landeten so zwei Filme derselben Reihe in einer 4er-Auswahl.
    Die Genre- und Dekaden-Garantie war damit faktisch nie wirksam.

    Jetzt wird waehrend der Auswahl gesteuert:

    * Durchgang 1 achtet auf die Collection-Regel und nimmt einen Kandidaten
      nur dann, wenn dadurch die Genre-/Dekaden-Quote noch erreichbar bleibt.
      Sobald nur noch so viele Plaetze frei sind, wie zum Erfuellen der Quote
      gebraucht werden, kommen ausschliesslich Kandidaten zum Zug, die
      tatsaechlich etwas Neues beitragen.
    * Durchgang 2 fuellt Restplaetze auf, die Collection-Regel gilt weiter.
    * Durchgang 3 gibt die Collection-Regel nur auf, wenn die Liste sonst
      kuerzer als N bliebe — eine zu kurze Reihe ist schlechter als eine
      wiederholte Reihe.
    """
    if n <= 0 or not candidates:
        return []

    min_genres = 2 if require_genres else 0
    min_decades = 2 if require_decades else 0

    def _genres(c) -> set:
        return set(c.get("genres") or [])

    def _cols(c) -> set:
        return set(c.get("collection_ids") or [])

    picked: list[dict] = []
    taken: set[int] = set()          # Indizes, nicht IDs — Duplikate moeglich
    used_genres: set[str] = set()
    used_decades: set[int] = set()
    used_collections: set[str] = set()

    def _take(i: int, c: dict) -> None:
        picked.append(c)
        taken.add(i)
        used_genres.update(_genres(c))
        d = _decade(c.get("year"))
        if d is not None:
            used_decades.add(d)
        used_collections.update(_cols(c))

    # --- Durchgang 1: Collection-Regel + aktive Genre-/Dekaden-Steuerung ---
    for i, c in enumerate(candidates):
        if len(picked) >= n:
            break
        if require_collections and _cols(c) & used_collections:
            continue

        slots_left = n - len(picked)
        need_genres = max(0, min_genres - len(used_genres))
        need_decades = max(0, min_decades - len(used_decades))

        # Wird es knapp, nur noch Kandidaten nehmen, die eine offene Quote bedienen.
        if slots_left <= max(need_genres, need_decades):
            d = _decade(c.get("year"))
            helps_genre = bool(_genres(c) - used_genres)
            helps_decade = d is not None and d not in used_decades
            wanted = ((need_genres and helps_genre) or
                      (need_decades and helps_decade))
            if not wanted:
                continue

        _take(i, c)

    # --- Durchgang 2: auffuellen, Collection-Regel gilt weiter ---
    if len(picked) < n:
        for i, c in enumerate(candidates):
            if len(picked) >= n:
                break
            if i in taken:
                continue
            if require_collections and _cols(c) & used_collections:
                continue
            _take(i, c)

    # --- Durchgang 3: letzte Instanz, Collection-Regel faellt ---
    if len(picked) < n and require_collections:
        for i, c in enumerate(candidates):
            if len(picked) >= n:
                break
            if i in taken:
                continue
            _take(i, c)

    return picked


def dismissed_ids(user_id: int) -> set[str]:
    """IDs, die der Nutzer als "nicht interessiert" markiert hat und deren
    Sperre noch laeuft. Abgelaufene Eintraege werden ignoriert (und vom
    Cron-Job `prune_stale` spaeter entfernt)."""
    from database import NotInterested
    now = datetime.utcnow()
    with get_session() as s:
        rows = s.exec(
            select(NotInterested).where(NotInterested.user_id == user_id)
        ).all()
    return {r.item_id for r in rows if r.until > now}


def _rewatch_candidates(user_id: int, exclude_ids: set[str], n: int) -> list[dict]:
    """Laengst nicht mehr gesehene Filme als Auffuellung fuer den Kandidatenpool.

    Sortiert nach `last_played` aufsteigend (am laengsten her zuerst), Filme
    ohne Datum zuletzt. Jeder Treffer bekommt ``rewatch=True``, damit die
    Oberflaeche ihn als "Nochmal schauen" kennzeichnen kann statt ihn
    faelschlich als Neuentdeckung zu verkaufen.
    """
    if n <= 0:
        return []
    with get_session() as s:
        rows = s.exec(
            select(WatchState).where(WatchState.user_id == user_id,
                                     WatchState.played == True)  # noqa: E712
        ).all()
    # Gesehen heisst nicht sichtbar: wurde die Freigabe spaeter entzogen,
    # steht die WatchState-Zeile noch da.
    sicht = sichtbarkeit.laden(user_id)
    rows = [w for w in rows if w.movie_id not in exclude_ids and sicht.film(w.movie_id)]
    if not rows:
        return []
    rows.sort(key=lambda w: (w.last_played is not None,
                             w.last_played or datetime.min))
    from inhaltsfilter import ohne_heikles
    picked = ohne_heikles(_hydrate([{"movie_id": w.movie_id, "score": 0.0} for w in rows[:n * 3]]))
    last_by_id = {w.movie_id: w.last_played for w in rows}
    out = []
    for c in picked:
        c["rewatch"] = True
        c["last_played"] = last_by_id.get(c["movie_id"])
        out.append(c)
        if len(out) >= n:
            break
    return out


def _pick_main(candidates: list[dict], day_key: str, forced: bool = False) -> dict:
    """Waehlt den Film des Tages aus dem vorderen Feld.

    Ohne Zufall lieferte "Neuer Vorschlag" immer denselben Titel bzw. pendelte
    zwischen zweien. Der Tag dient als Seed, damit ein normaler Seitenaufruf
    stabil bleibt; bei erzwungener Neuberechnung (`forced`) wird frei gewuerfelt.
    """
    import random
    if not candidates:
        return {}
    window = candidates[:MAIN_PICK_WINDOW]
    rng = random.Random() if forced else random.Random(day_key)
    # Diversitaetsfilter zuerst, damit das Fenster nicht aus einer Reihe stammt
    diverse = _pick_diverse(window, n=len(window)) or window
    return rng.choice(diverse)


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

def _cache_get(key: str, allow_stale: bool = False) -> Optional[dict]:
    """Return the cached payload, or None if missing.

    If ``allow_stale`` is True, an expired entry is still returned but with
    ``stale=True`` added. This lets the API fall back to yesterday's daily
    recommendation when the embedding service / vector store are down.
    """
    with get_session() as s:
        row = s.get(RecommendationCache, key)
        if not row:
            return None
        expired = datetime.utcnow() - row.created_at > timedelta(hours=CACHE_TTL_HOURS)
        if expired and not allow_stale:
            return None
        try:
            payload = json.loads(row.payload_json)
        except Exception:
            return None
        if expired:
            payload["stale"] = True
        return payload


def _cache_put(key: str, payload: dict, beginn: Optional[datetime] = None):
    """``beginn``: wann die Berechnung dieses Stands anfing. Wurde der
    Zwischenspeicher der Person seither verworfen (Titel entzogen, Konto
    entfernt - sichtbarkeit.zwischenspeicher_veraltet), wird NICHT
    geschrieben: der Stand kennt die alte Sichtbarkeit, sein freier Text
    koennte einen jetzt verborgenen Titel nennen. Geprueft wird nach dem
    Schreiben, vor dem Commit (sichtbarkeit.festschreiben)."""
    with get_session() as s:
        row = s.get(RecommendationCache, key)
        pj = json.dumps(payload, default=str)
        if row:
            row.payload_json = pj
            row.created_at = datetime.utcnow()
        else:
            s.add(RecommendationCache(
                key=key, payload_json=pj, created_at=datetime.utcnow()))
        sichtbarkeit.festschreiben(s, key, beginn)


def _daily_key(user_id: int, tag: str, sprache: str) -> str:
    """Schluessel der Tagesempfehlung im Zwischenspeicher. Die Sprache steht
    drin: Begruendungen (mechanische wie die des Kurators) sind in EINER
    Sprache gespeichert, sonst kaeme nach dem Umschalten der alte Text."""
    return f"u:{user_id}:daily:{tag}:{sprache}"


def _daily_key_teile(key: str) -> tuple[str, str]:
    """``u:7:daily:2026-10-11:en`` -> ``("2026-10-11", "en")``. Alte Schluessel
    ohne Sprache stammen aus der Zeit vor der Umschaltung: deutsch."""
    teile = key.split(":")
    return (teile[3] if len(teile) > 3 else "",
            teile[4] if len(teile) > 4 else texte.STANDARD)


def _latest_stale_daily(user_id: int, sprache: Optional[str] = None) -> Optional[dict]:
    """Find the most recent daily-cache row for this user regardless of age.

    Ein Stand in der gewuenschten Sprache hat Vorrang; gibt es nur einen in der
    anderen, kommt der (besser ein Text in der falschen Sprache als keiner —
    es ist ohnehin der Notfall bei ausgefallenem Einbettungsdienst)."""
    sprache = _sp(sprache)
    with get_session() as s:
        rows = s.exec(
            select(RecommendationCache).where(
                RecommendationCache.key.like(f"u:{user_id}:daily:%")
            )
        ).all()
    if not rows:
        return None
    rows.sort(key=lambda r: r.created_at, reverse=True)
    rows = [r for r in rows if _daily_key_teile(r.key)[1] == sprache] or rows
    try:
        payload = json.loads(rows[0].payload_json)
    except Exception:
        return None
    payload["stale"] = True
    return payload


def _recent_film_of_day_ids(user_id: int, days: int = 3,
                            sprache: Optional[str] = None) -> set[str]:
    """Return the set of movie IDs that were 'film of the day' for this user
    in any of the last ``days`` days. Used to avoid repeating a main pick.

    Je Tag gibt es jetzt eine Zeile pro Sprache. Gezaehlt werden die letzten
    ``days`` TAGE; die heutige Auswahl in der ANDEREN Sprache bleibt aussen
    vor, sonst waere nach dem Umschalten genau der gerade gezeigte Film
    gesperrt und der Film des Tages wechselte mit der Sprache."""
    sprache = _sp(sprache)
    heute = datetime.utcnow().strftime("%Y-%m-%d")
    with get_session() as s:
        rows = s.exec(
            select(RecommendationCache).where(
                RecommendationCache.key.like(f"u:{user_id}:daily:%"))
        ).all()
    rows.sort(key=lambda r: r.created_at, reverse=True)
    tage: dict[str, set[str]] = {}
    for r in rows:
        tag, lang = _daily_key_teile(r.key)
        if tag == heute and lang != sprache:
            continue
        ids = tage.setdefault(tag, set())
        try:
            p = json.loads(r.payload_json)
        except Exception:
            continue
        fod = (p.get("film_of_day") or {}).get("movie_id")
        if fod:
            ids.add(fod)
    out: set[str] = set()
    for tag in sorted(tage, reverse=True)[:days]:
        out |= tage[tag]
    return out


def _auswahl_sichtbar(payload: dict, sicht) -> bool:
    """Eine gespeicherte Tagesauswahl auf das zuschneiden, was die Person
    JETZT sehen darf. Die Auswahl kann aelter sein als der letzte Abgleich
    ihrer Rechte (Zwischenspeicher, Stand von gestern bei ausgefallener
    Einbettung). Weitere Vorschlaege, Ausreisser und die Rangliste fuer
    "Neuer Vorschlag" werden gefiltert.

    Rueckgabe: ob der Film des Tages selbst sichtbar ist. Ist er es nicht,
    verwirft der Aufrufer die Auswahl und rechnet neu - ein anderer Titel an
    seiner Stelle passte nicht zu Begruendung und Kurator-Text daneben.
    """
    if not sicht.aktiv or not isinstance(payload, dict):
        return True
    for feld in ("thematic", "exploration"):
        if isinstance(payload.get(feld), list):
            payload[feld] = sicht.filtern(payload[feld])
    if isinstance(payload.get("ranking"), list):
        # Die Rangliste des Kurators enthaelt nur Filme (siehe curator).
        payload["ranking"] = [e for e in payload["ranking"]
                              if isinstance(e, dict) and sicht.film(e.get("movie_id"))]
    fod = payload.get("film_of_day")
    return not fod or sicht.eintrag(fod)


def invalidate_user_cache(user_id: int, tagesauswahl: bool = True):
    """Zwischengespeicherte Empfehlungen einer Person verwerfen.

    ``tagesauswahl=False`` (Bewerten, Ausblenden): der Film des Tages samt
    Kurator-Text bleibt. Vorher wurde er mitgeloescht, und der naechste
    Seitenaufruf rechnete mechanisch neu - im Test wurde aus "The Batman ·
    KI-kuratiert" mitten am Tag "Overdrive" ohne KI-Text. Ein ausgeblendeter
    Titel verschwindet trotzdem (daily_for filtert beim Ausliefern); das neue
    Profil greift im naechsten Lauf.

    Serie der Woche und "Fehlt in deiner Sammlung" bleiben seit 12/2026 in
    jedem Fall stehen. Vorher fielen sie bei jedem Stern und jedem Favoriten
    weg: die Fehlt-Liste kam dann bis zur Nacht nur mit Standardtexten
    ("Fans von ... moegen ihn oft auch"), auch nach "Rueckgaengig", und die
    Serie der Woche wurde mitten in der Woche neu gewaehlt (einmal fehlte sie
    im Test ganz). Auch der naechtliche Lauf (tagesauswahl=True) loeschte
    beide - die Fehlt-Liste entstand so jede Nacht neu statt alle 6 Tage.
    Jetzt bekommt die Fehlt-Liste nur eine Marke: missing.is_stale rechnet sie
    in der naechsten Nacht neu. Die Serie der Woche gilt die Woche lang;
    eine ausgeblendete ersetzt weekly_series_pick beim Ausliefern."""
    with get_session() as s:
        rows = s.exec(
            select(RecommendationCache).where(
                RecommendationCache.key.like(f"u:{user_id}:%"))
        ).all()
        for r in rows:
            if ":weekly:" in r.key:
                continue
            if ":missing:" in r.key:
                try:
                    payload = json.loads(r.payload_json)
                except Exception:
                    s.delete(r)
                    continue
                if not payload.get("profil_geaendert"):
                    payload["profil_geaendert"] = True
                    r.payload_json = json.dumps(payload, ensure_ascii=False)
                    s.add(r)
                continue
            if not tagesauswahl and (":daily:" in r.key or ":tagesvor:" in r.key):
                continue
            s.delete(r)
        s.commit()


def tagesauswahl_sichern(user_id: int, item_id: str) -> None:
    """Vor dem Ausblenden: ist ``item_id`` heute Film des Tages, die Auswahl
    beiseitelegen. "Rueckgaengig" holt sie zurueck (tagesauswahl_zurueck) -
    sonst stuende nach dem Neuladen der Ersatzfilm da, den "Ausblenden"
    gerade berechnet hat, obwohl die Person die Ausblendung zuruecknahm.
    Eigener Schluessel (":tagesvor:"), damit die Suche nach Tagesauswahlen
    (Stand von gestern, letzte Filme des Tages) ihn nicht findet."""
    beginn = datetime.utcnow()      # vor dem Lesen (siehe _cache_put)
    tag = datetime.utcnow().strftime("%Y-%m-%d")
    with get_session() as s:
        rows = s.exec(select(RecommendationCache).where(
            RecommendationCache.key.like(f"u:{user_id}:daily:{tag}:%"))).all()
        for r in rows:
            try:
                fod = (json.loads(r.payload_json).get("film_of_day") or {}).get("movie_id")
            except Exception:
                continue
            if fod == item_id:
                s.merge(RecommendationCache(key=r.key.replace(":daily:", ":tagesvor:", 1),
                                            payload_json=r.payload_json, created_at=r.created_at))
        sichtbarkeit.festschreiben(s, f"u:{user_id}:", beginn)


def tagesauswahl_zurueck(user_id: int, item_id: str) -> int:
    """Nach "Rueckgaengig": die beiseitegelegte Auswahl wieder einsetzen.
    Gibt zurueck, wie viele (je Sprache) zurueckkamen."""
    beginn = datetime.utcnow()      # vor dem Lesen (siehe _cache_put)
    tag = datetime.utcnow().strftime("%Y-%m-%d")
    n = 0
    with get_session() as s:
        rows = s.exec(select(RecommendationCache).where(
            RecommendationCache.key.like(f"u:{user_id}:tagesvor:{tag}:%"))).all()
        for r in rows:
            try:
                fod = (json.loads(r.payload_json).get("film_of_day") or {}).get("movie_id")
            except Exception:
                fod = None
            if fod == item_id:
                s.merge(RecommendationCache(key=r.key.replace(":tagesvor:", ":daily:", 1),
                                            payload_json=r.payload_json, created_at=r.created_at))
                n += 1
            s.delete(r)
        # Seither entzogen: die beiseitegelegte Auswahl ist ohnehin geloescht
        # und kommt nicht zurueck.
        if not sichtbarkeit.festschreiben(s, f"u:{user_id}:", beginn):
            return 0
    return n


# ---------------------------------------------------------------------------
# Daily recommendations (RAG)
# ---------------------------------------------------------------------------

# Anteil des TMDB-Schwarm-Signals am Kandidaten-Score (Rest: Profil-Aehnlichkeit).
COLLAB_WEIGHT = 0.5
# So viele TMDB-Treffer aus der Bibliothek kommen zusaetzlich in den Pool.
COLLAB_POOL = 40


def _reihen_index() -> dict[str, list[str]]:
    """Reihe -> ihre Filme in Erscheinungsreihenfolge (Jahr, dann Name)."""
    reihen: dict[str, list[tuple]] = {}
    with get_session() as s:
        for m in s.exec(select(Movie)).all():
            for cid in (x.strip() for x in (m.collection_ids or "").split(",")):
                if cid:
                    reihen.setdefault(cid, []).append((m.year or 9999, m.name or "", m.id))
    return {cid: [i for _, _, i in sorted(teile)] for cid, teile in reihen.items()}


def fruehere_teile(movie_id: str, collection_ids, index: Optional[dict] = None) -> list[str]:
    """Filme derselben Reihe(n), die VOR ``movie_id`` erschienen sind, frueheste zuerst."""
    index = _reihen_index() if index is None else index
    out: list[str] = []
    for cid in collection_ids or []:
        teile = index.get(cid) or []
        if movie_id in teile:
            for i in teile[:teile.index(movie_id)]:
                if i not in out:
                    out.append(i)
    return out


def reihenfolge_beachten(kandidaten: list[dict], gesehen: set[str],
                         ausgeblendet: set[str], verborgen: set[str]) -> list[dict]:
    """Keinen spaeteren Teil einer Reihe vorschlagen, solange ein frueherer
    ungesehen ist.

    Im Test kam "Ant-Man and the Wasp: Quantumania" als Film des Tages,
    obwohl Teil 2 ungesehen war, und "Fast & Furious 9" vor Teil 8. Nur
    "Weiterschauen" und die Detailseite kannten die Reihenfolge. Jetzt rueckt
    an die Stelle eines solchen Titels der frueheste ungesehene Teil - mit
    dessen Wertung, denn gewollt ist ja die Reihe. Steht der schon in der
    Liste, faellt der spaetere Teil weg.

    ``verborgen``: Titel, die das Konto nicht sehen darf - ein solcher
    frueherer Teil haelt nichts auf, schauen kann man ihn ja nicht.
    ``ausgeblendet`` ("nicht interessiert"): wer Teil 2 nicht will, will Teil 3
    kaum - der spaetere Teil faellt dann weg, ohne Ersatz.
    """
    if not kandidaten:
        return kandidaten
    index = _reihen_index()
    vorhanden = {c.get("movie_id") for c in kandidaten}
    out: list[dict] = []
    for c in kandidaten:
        if c.get("media_type", "movie") != "movie" or not c.get("collection_ids"):
            out.append(c)
            continue
        offen = [i for i in fruehere_teile(c["movie_id"], c["collection_ids"], index)
                 if i not in gesehen and i not in verborgen]
        if not offen:
            out.append(c)
            continue
        ersatz = offen[0]
        if ersatz in vorhanden or ersatz in ausgeblendet:
            continue
        neu = next(iter(_hydrate([{"movie_id": ersatz, "score": c.get("score", 0.0)}])), None)
        if neu:
            vorhanden.add(ersatz)
            out.append(neu)
    return out


def daily_candidates(user_id: int, profile: dict, hidden: set[str]) -> list[dict]:
    """Ungesehene Kandidaten fuer die Tagesempfehlung, bester zuerst.

    Frueher: die 60 naechsten Vektortreffer, danach "ungesehen" gefiltert. Bei
    254 gesehenen Filmen blieben davon im Test weniger als zwoelf uebrig; der
    Film des Tages rotierte ueber zehn Tage zwischen drei Titeln. Jetzt waechst
    die Abfrage mit der Zahl gesehener Titel, und TMDB-Treffer kommen hinzu.
    """
    seen = profile["seen_ids"]
    # Fuer das Konto verborgene Titel gar nicht erst holen: als exclude_ids
    # vergroessert die Suche ihr Fenster um genau diese Treffer, der Pool
    # bleibt also so gross wie bei einem Konto ohne Einschraenkung. Als Teil
    # von ``hidden`` fallen sie auch aus dem TMDB-Anteil (_blend_candidates).
    verborgen = sichtbarkeit.laden(user_id).verborgen()
    hidden = set(hidden) | verborgen
    import kennenlernen
    # Nur Filme: ohne Typfilter liefert die Suche Filme UND Serien, und eine
    # Serie als "Film des Tages" fuehrte auf /movie/<id> ins Leere (404).
    raw = search_by_text(kennenlernen.profiltext(user_id, profile), k=60 + len(seen),
                         exclude_ids=verborgen, media_type="movie")
    unseen = [r for r in raw if r["movie_id"] not in seen and r["movie_id"] not in hidden]
    # Reihenfolge erst nach dem Mischen: auch TMDB-Treffer koennen spaetere
    # Teile sein. Der Kurator waehlt aus genau dieser Liste (curator).
    # No-Go-Genres aus dem Kennenlernen fallen heraus (kennenlernen.ohne_nogos),
    # Dokus ueber reale Verbrechen ebenso (inhaltsfilter).
    from inhaltsfilter import ohne_heikles
    return ohne_heikles(kennenlernen.ohne_nogos(user_id, reihenfolge_beachten(
        _blend_candidates(user_id, profile, unseen, hidden),
        seen, set(hidden) - set(verborgen), verborgen)))


def _blend_candidates(user_id: int, profile: dict, vector_hits: list[dict],
                      hidden: set[str]) -> list[dict]:
    """Mischt Profil-Aehnlichkeit mit dem TMDB-Schwarm-Signal.

    Beide Anteile werden auf 0..1 normiert und je zur Haelfte gewichtet.
    Treffer mit TMDB-Signal bekommen ``tmdb_because`` (Namen der Titel, ueber
    die sie gefunden wurden) fuer die Begruendung. Ohne TMDB-Daten bleibt es
    beim reinen Vektor-Ranking von vorher.
    """
    try:
        from tmdb_client import collaborative_scores
        collab = collaborative_scores(user_id)["library"]
    except Exception as e:
        log.warning("TMDB-Signal nicht verfuegbar: %s", e)
        collab = {}
    seen = profile["seen_ids"]
    collab = {k: v for k, v in collab.items()
              if v["score"] > 0 and k not in seen and k not in hidden}
    # Selbst in Seerr angefragte Filme (seerr.py): ein leichter Schub, der
    # ueber BONUS_TAGE abnimmt. Ohne Seerr leer - dann bleibt alles wie vorher.
    skala = 0.0
    try:
        import seerr
        skala = seerr.BONUS_SKALA
        schub = {k: f for k, f in seerr.bonus(user_id, media_type="movie").items()
                 if k not in seen and k not in hidden}
    except Exception as e:
        log.warning("Seerr-Anfragen nicht verfuegbar: %s", e)
        schub = {}
    if not collab and not schub:
        return _hydrate(vector_hits)
    if not collab:
        # Ohne TMDB-Signal bleibt es beim Vektor-Ranking von vorher, mit seinen
        # Werten; der Schub wird auf dessen Spannweite umgerechnet. Ein
        # angefragter Film ausserhalb der Treffer steigt am unteren Ende ein.
        roh = {h["movie_id"]: h["score"] for h in vector_hits}
        lo = min(roh.values(), default=0.0)
        breite = (max(roh.values(), default=0.0) - lo) or 1.0
        for k in schub:
            roh.setdefault(k, lo)
        scored = [{"movie_id": i, "score": (round(w + skala * breite * schub[i], 4) if i in schub else w)}
                  for i, w in roh.items()]
        scored.sort(key=lambda x: x["score"], reverse=True)
        hydrated = _hydrate(scored)
        for h in hydrated:
            if h["movie_id"] in schub:
                h["angefragt"] = True
        return hydrated

    ids = [h["movie_id"] for h in vector_hits]
    for k in sorted(collab, key=lambda k: collab[k]["score"], reverse=True)[:COLLAB_POOL]:
        if k not in ids:
            ids.append(k)
    # Die Spannweite fuer die Normierung kommt nur aus Treffern und TMDB-
    # Signal: ein zusaetzlich aufgenommener angefragter Film soll die Werte
    # der anderen nicht verschieben (er wird auf 0..1 begrenzt).
    n_basis = len(ids)
    for k in schub:
        if k not in ids:
            ids.append(k)

    # Einheitliche Aehnlichkeit fuer alle Kandidaten — auch fuer TMDB-Treffer,
    # die nicht aus der Vektorsuche kamen.
    try:
        from embeddings import profile_all_similarities
        sims = profile_all_similarities(user_id)
    except Exception:
        sims = {}
    vec_by_id = {h["movie_id"]: h["score"] for h in vector_hits}

    def _vec(i: str) -> float:
        return sims.get(i, vec_by_id.get(i, 0.0))

    vals = [_vec(i) for i in ids[:n_basis]]
    lo, hi = min(vals), max(vals)
    cmax = max(v["score"] for v in collab.values())
    scored = []
    for i in ids:
        v = min(1.0, max(0.0, (_vec(i) - lo) / (hi - lo))) if hi > lo else 0.5
        c = collab[i]["score"] / cmax if i in collab else 0.0
        scored.append({"movie_id": i,
                       "score": round((1 - COLLAB_WEIGHT) * v + COLLAB_WEIGHT * c
                                      + skala * schub.get(i, 0.0), 3)})
    scored.sort(key=lambda x: x["score"], reverse=True)

    # "Fans von ..." nennt Titel aus der eigenen Historie. Ist einer davon fuer
    # das Konto inzwischen verborgen, faellt sein Name hier weg: er stuende
    # sonst in der Begruendung und im Kurator-Prompt. Sein Beitrag zur
    # Wertung bleibt - der nennt nichts.
    verborgen = sichtbarkeit.laden(user_id).verborgen()
    verborgene_namen: set[str] = set()
    if verborgen:
        with get_session() as s:
            from database import Series
            verborgene_namen = (
                {n for i, n in s.exec(select(Movie.id, Movie.name)).all() if i in verborgen}
                | {n for i, n in s.exec(select(Series.id, Series.name)).all() if i in verborgen})

    hydrated = _hydrate(scored)
    for h in hydrated:
        if h["movie_id"] in collab:
            h["tmdb_because"] = [b for b in collab[h["movie_id"]]["because"]
                                 if b not in verborgene_namen][:3]
        if h["movie_id"] in schub:
            h["angefragt"] = True          # fuer den Kurator (curator._cand_line)
    return hydrated


# ---------------------------------------------------------------------------
# Eine Tagesauswahl fuer beide Sprachen (Nachtest 03.12.2026)
# ---------------------------------------------------------------------------
# Der Zwischenspeicher gilt weiter je Sprache (die Texte stehen darin), aber
# eine zweite Sprache rechnet nicht mehr selbst: gibt es heute schon eine
# Auswahl in der anderen, uebernimmt sie deren Titel. Mechanische Texte
# entstehen neu, die Saetze des Modells uebersetzt uebersetzen.py im
# Hintergrund. Vorher rechnete Englisch mechanisch und kuratierte getrennt -
# im Test stand dort ein anderer Film des Tages ohne KI-Texte.

def _ki_saetze(payload: dict) -> dict[str, str]:
    """movie_id -> Satz des Modells (Kurator, Rangliste, Begruendung) einer
    Tagesauswahl. Der Film des Tages zuletzt: sein Satz gilt."""
    out: dict[str, str] = {}
    for e in payload.get("ranking") or []:
        if isinstance(e, dict) and e.get("movie_id") and e.get("grund"):
            out[e["movie_id"]] = e["grund"]
    for feld in ("thematic", "exploration"):
        for x in payload.get(feld) or []:
            if isinstance(x, dict) and x.get("movie_id") and x.get("curator_reason"):
                out[x["movie_id"]] = x["curator_reason"]
    fod = payload.get("film_of_day")
    if isinstance(fod, dict) and fod.get("movie_id"):
        satz = fod.get("curator_reason") or payload.get("llm_reason")
        if satz:
            out[fod["movie_id"]] = satz
    return out


def _ki_saetze_einsetzen(payload: dict, saetze: dict[str, str], profile: dict,
                         user_id: int, sprache: str) -> None:
    """Saetze des Modells (movie_id -> Satz in ``sprache``) einsetzen; wo keiner
    da ist, bleibt das Feld leer und die Oberflaeche nimmt den mechanischen
    Text. Mechanische Texte entstehen hier in ``sprache`` neu."""
    for e in payload.get("ranking") or []:
        if isinstance(e, dict):
            e["grund"] = saetze.get(e.get("movie_id"))
    for x in payload.get("thematic") or []:
        if isinstance(x, dict) and "curator_reason" in x:
            x["curator_reason"] = saetze.get(x.get("movie_id"))
    for x in payload.get("exploration") or []:
        if not isinstance(x, dict):
            continue
        if "curator_reason" in x:
            x["curator_reason"] = saetze.get(x.get("movie_id"))
        x["exploration_reason"] = (x.get("curator_reason")
                                   or _exploration_reason(profile, x, sprache))
    fod = payload.get("film_of_day")
    if isinstance(fod, dict) and fod.get("movie_id"):
        if "curator_reason" in fod:
            fod["curator_reason"] = saetze.get(fod["movie_id"])
        payload["llm_reason"] = saetze.get(fod["movie_id"])
        payload["reason"] = _mechanical_reason(profile, fod, user_id, sprache)
    elif not fod:
        payload["reason"] = _t("keine_kandidaten", sprache)
        payload["llm_reason"] = None


def _tagesauswahl_uebernehmen(user_id: int, tag: str, sprache: str,
                              beginn: Optional[datetime]) -> bool:
    """Heute gibt es eine Auswahl in einer anderen Sprache: dieselben Titel
    unter dem Schluessel fuer ``sprache`` ablegen, Texte in ``sprache``.
    Gibt zurueck, ob etwas uebernommen wurde."""
    import copy
    import uebersetzen
    for quelle in uebersetzen.andere_sprachen(sprache):
        q = _cache_get(_daily_key(user_id, tag, quelle))
        if not q:
            continue
        neu = copy.deepcopy(q)
        neu.pop("stale", None)
        saetze = _ki_saetze(q)
        profile = build_profile(user_id)
        _ki_saetze_einsetzen(neu, {}, profile, user_id, sprache)
        neu["uebernommen_aus"] = quelle
        neu["quelle_erzeugt"] = q.get("generated_at")
        _cache_put(_daily_key(user_id, tag, sprache), neu, beginn)
        if saetze:
            uebersetzen.im_hintergrund(
                f"daily:{user_id}:{tag}:{sprache}",
                lambda: _tagesauswahl_uebersetzen(user_id, tag, quelle, sprache))
        return True
    return False


@sichtbarkeit.mit_sicht
def _tagesauswahl_uebersetzen(user_id: int, tag: str, quelle: str, ziel: str) -> None:
    """Hintergrund: die Saetze des Modells aus der Auswahl in ``quelle``
    uebersetzen und in die uebernommene Auswahl ``ziel`` einsetzen - nur,
    wenn die noch auf demselben Stand beruht."""
    import uebersetzen
    beginn = datetime.utcnow()      # vor dem Lesen (siehe _cache_put)
    q = _cache_get(_daily_key(user_id, tag, quelle))
    if not q:
        return
    saetze = _ki_saetze(q)
    ids = list(saetze)[:uebersetzen.MAX_TEXTE]
    neu = uebersetzen.uebersetzen([saetze[i] for i in ids], ziel)
    if not neu:
        return
    key = _daily_key(user_id, tag, ziel)
    z = _cache_get(key)
    if (not z or z.get("uebernommen_aus") != quelle
            or z.get("quelle_erzeugt") != q.get("generated_at")):
        return          # inzwischen neu gerechnet oder neu uebernommen
    _ki_saetze_einsetzen(z, dict(zip(ids, neu)), build_profile(user_id), user_id, ziel)
    z["ki_uebersetzt"] = True
    _cache_put(key, z, beginn)


def _andere_tagesauswahl_verwerfen(user_id: int, tag: str, sprache: str) -> None:
    """Nach einer neuen Auswahl in ``sprache``: die heutigen Staende der
    anderen Sprachen verwerfen, damit sie die neue uebernehmen."""
    import uebersetzen
    keys = [_daily_key(user_id, tag, s) for s in uebersetzen.andere_sprachen(sprache)]
    with get_session() as s:
        for k in keys:
            row = s.get(RecommendationCache, k)
            if row:
                s.delete(row)
        s.commit()


def _rotation_spiegeln(user_id: int, tag: str, sprache: str, payload: dict) -> None:
    """"Neuer Vorschlag" in einer Sprache: die anderen Sprachen zeigen
    denselben neuen Film des Tages - mit dem Satz aus IHRER Rangliste (der
    ist in ihrer Sprache) und der mechanischen Begruendung in ihrer Sprache."""
    import uebersetzen
    fod = payload.get("film_of_day") or {}
    mid = fod.get("movie_id")
    if not mid:
        return
    beginn = datetime.utcnow()
    for andere in uebersetzen.andere_sprachen(sprache):
        key = _daily_key(user_id, tag, andere)
        z = _cache_get(key)
        if not z or (z.get("film_of_day") or {}).get("movie_id") == mid:
            continue
        grund = next((e.get("grund") for e in z.get("ranking") or []
                      if isinstance(e, dict) and e.get("movie_id") == mid), None)
        z["film_of_day"] = dict(fod)
        z["reason"] = _mechanical_reason(build_profile(user_id), fod, user_id, andere)
        z["llm_reason"] = grund
        z["shown_ids"] = list(payload.get("shown_ids") or [])
        for feld in ("thematic", "exploration"):
            z[feld] = [t for t in z.get(feld) or [] if t.get("movie_id") != mid]
        _cache_put(key, z, beginn)


@sichtbarkeit.mit_sicht
def daily_for(user_id: int, use_cache: bool = True, curate: bool = False,
              sprache: Optional[str] = None) -> dict:
    """Film des Tages + 3 thematische Vorschlaege + Ausreisser.

    ``sprache`` ("de"/"en"): Sprache aller Texte der Antwort. Der Zwischen-
    speicher gilt je Sprache. Hintergrundarbeit (Cron, Kurator-Thread) muss
    sie angeben, ohne Angabe gilt die der laufenden Anfrage (texte.aktuell).

    ``curate=True`` (naechtlicher Cron, Hintergrund-Thread) laesst zusaetzlich
    den KI-Kurator auswaehlen — das dauert Minuten. Ohne ``curate`` bleibt der
    Aufruf schnell: Cache, bei "Neuer Vorschlag" die Rangliste des Kurators,
    sonst mechanisch — und der Kurator wird im Hintergrund angestossen.
    """
    # Zeitpunkt, an dem mit_sicht die Sicht geladen hat (siehe _cache_put).
    beginn = sichtbarkeit.berechnungsbeginn()
    sprache = _sp(sprache)
    today = datetime.utcnow().strftime("%Y-%m-%d")
    key = _daily_key(user_id, today, sprache)
    sicht = sichtbarkeit.laden(user_id)
    if use_cache:
        cached = _cache_get(key)
        # Noch nichts in dieser Sprache, aber heute schon eine Auswahl in der
        # anderen: dieselben Titel (siehe _tagesauswahl_uebernehmen).
        if cached is None and _tagesauswahl_uebernehmen(user_id, today, sprache, beginn):
            cached = _cache_get(key)
        # Ist der Film des Tages fuer die Person inzwischen verborgen, gilt
        # der Zwischenspeicher als leer und es wird neu gerechnet.
        if cached and _auswahl_sichtbar(cached, sicht):
            weg = dismissed_ids(user_id)
            fod = (cached.get("film_of_day") or {}).get("movie_id")
            if fod not in weg:
                for feld in ("thematic", "exploration"):
                    if isinstance(cached.get(feld), list):
                        cached[feld] = [t for t in cached[feld] if t.get("movie_id") not in weg]
                _curate_in_background(user_id, cached, sprache)
                return cached
            # Den Film des Tages ausgeblendet: wie "Neuer Vorschlag" der
            # naechste aus der Rangliste des Kurators, sonst neu rechnen.
            rotated = _rotate_curated(user_id, key, sprache)
            if rotated:
                return rotated
    elif not curate:
        rotated = _rotate_curated(user_id, key, sprache)
        if rotated:
            return rotated

    # If upstream services are down, fall back to the most recent cached
    # payload (any day) rather than crashing — UI shows a "stale" banner.
    # Massgeblich ist der Einbettungsdienst: ohne ihn liefert die Vektorsuche
    # keine Kandidaten. Das Sprachmodell braucht die mechanische Auswahl hier
    # nicht; ob es da ist, prueft _curate_in_background bzw. der Kurator.
    if not anbieter.einbettung_verfuegbar():
        stale = _latest_stale_daily(user_id, sprache)
        weg = dismissed_ids(user_id)
        if (stale and _auswahl_sichtbar(stale, sicht)
                and (stale.get("film_of_day") or {}).get("movie_id") not in weg):
            for feld in ("thematic", "exploration"):
                if isinstance(stale.get(feld), list):
                    stale[feld] = [t for t in stale[feld] if t.get("movie_id") not in weg]
            return stale

    profile = build_profile(user_id)
    recent_fod = _recent_film_of_day_ids(user_id, days=3, sprache=sprache)
    # Verborgene Titel zaehlen fuer alles Weitere wie ausgeblendete: so
    # erreichen sie weder die mechanische Auswahl noch den Kurator
    # (curator._candidate_pool filtert ebenfalls nach ``hidden``).
    _hidden = dismissed_ids(user_id) | sicht.verborgen()
    candidates = daily_candidates(user_id, profile, _hidden)

    # Wer den Katalog weitgehend durchgeschaut hat, laeuft sonst leer: bei
    # 226 von 405 gesehenen Filmen bleiben nach dem Filter kaum Kandidaten.
    # Dann mit lange nicht gesehenen Titeln auffuellen, klar als "Nochmal
    # schauen" gekennzeichnet, damit die Reihe nicht auf zwei Titel schrumpft.
    if len(candidates) < MIN_POOL:
        candidates += _rewatch_candidates(
            user_id,
            exclude_ids={c["movie_id"] for c in candidates},
            n=MIN_POOL - len(candidates),
        )
    # Letzte Sicherung vor der Auswahl; beide Quellen filtern schon selbst.
    candidates = sicht.filtern(candidates)

    # Avoid repeating a main pick from the last 3 days for the film-of-day slot
    main_candidates = [c for c in candidates if c["movie_id"] not in recent_fod]
    if not main_candidates:
        main_candidates = candidates  # degrade gracefully

    if not candidates:
        payload = {
            "generated_at": datetime.utcnow().isoformat(),
            "profile_summary": profile_summary_text(profile),
            "film_of_day": None,
            "thematic": [],
            "exploration": [],
            "reason": _t("keine_kandidaten", sprache),
            "kuratiert": False,
        }
        # Steht der Abgleich mit Jellyfin noch aus, ist alles verborgen und
        # die leere Auswahl kein Ergebnis: nicht speichern, sonst stuende sie
        # nach dem Abgleich noch den ganzen Tag da (sichtbarkeit.speichern
        # verwirft zwar beim ersten Abgleich, ein paralleler Aufruf koennte
        # aber danach noch schreiben).
        if not sicht.ausstehend:
            _cache_put(key, payload, beginn)
        return payload

    # Pick 4 diverse films (1 of day + 3 thematic). Film-of-day comes from
    # main_candidates (no-repeat); thematic may draw from the full pool.
    #
    # Frueher wurde hier immer der bestbewertete Kandidat genommen. Da
    # `_recent_film_of_day_ids` nur den zuletzt gecachten Titel ausschliesst,
    # pendelte "Neuer Vorschlag" dadurch zwischen genau zwei Filmen hin und
    # her. Jetzt wird aus dem vorderen Feld gewuerfelt — mit dem Tag als Seed,
    # damit derselbe Tag ohne Force denselben Film zeigt.
    film_of_day = _pick_main(main_candidates, today, forced=not use_cache)
    remaining = [c for c in candidates if c["movie_id"] != film_of_day["movie_id"]]
    thematic = _pick_diverse(remaining, n=3) or remaining[:3]

    # Exploration picks — 1-2 films *outside* the user's usual bubble.
    exploration = sicht.filtern(_exploration_picks(
        user_id, profile,
        exclude_ids={film_of_day["movie_id"]} | {t["movie_id"] for t in thematic},
        n=2, sprache=sprache))
    # Hier ersetzt nicht der fruehere Teil (ein Ausreisser haette sonst eine
    # andere Begruendung): ein spaeterer Teil faellt einfach weg.
    exploration = [e for e in exploration
                   if not [i for i in fruehere_teile(e["movie_id"], e.get("collection_ids"))
                           if i not in profile["seen_ids"] and sicht.film(i)]]

    # Build mechanical reason immediately (fast, always present)
    reason = _mechanical_reason(profile, film_of_day, user_id, sprache)

    payload = {
        "generated_at": datetime.utcnow().isoformat(),
        "profile_summary": profile_summary_text(profile),
        "film_of_day": film_of_day,
        "thematic": thematic,
        "exploration": exploration,
        "reason": reason,
        "llm_reason": None,  # optionally filled by /recommendations/daily/explain
        # Faellt der Kurator aus, stand das bisher nur als `curate_error` im
        # JSON — die Oberflaeche sah davon nichts und zeigte stillschweigend
        # die mechanische Auswahl als waere sie kuratiert. `kuratiert` ist
        # deshalb immer gesetzt (true/false), nicht nur im Erfolgsfall.
        "kuratiert": False,
    }
    if curate:
        payload = _apply_curator(user_id, profile, _hidden, recent_fod, payload,
                                 sprache)
    _cache_put(key, payload, beginn)
    # Neue Auswahl: die anderen Sprachen uebernehmen sie beim naechsten Aufruf.
    _andere_tagesauswahl_verwerfen(user_id, today, sprache)
    if not curate:
        _curate_in_background(user_id, payload, sprache)
    return payload


# ---------------------------------------------------------------------------
# KI-Kurator (siehe curator.py)
# ---------------------------------------------------------------------------

# Hoechstens so oft pro Nutzer im Hintergrund kuratieren. Bewertungen und
# "nicht interessiert" leeren den Cache; ohne diese Sperre loeste jede
# Swipe-Bewertung einen neuen Modelllauf aus.
BG_CURATE_MIN_INTERVAL = timedelta(hours=2)
_bg_lock = threading.Lock()
# Schluessel (Nutzer, Sprache): wer die Sprache umschaltet, soll nicht bis zum
# Ablauf der Sperre auf die mechanische Auswahl in der neuen Sprache warten.
_bg_running: set[tuple[int, str]] = set()
_bg_last: dict[tuple[int, str], datetime] = {}


def _apply_curator(user_id: int, profile: dict, hidden: set[str],
                   recent_fod: set[str], payload: dict,
                   sprache: Optional[str] = None) -> dict:
    """Ersetzt die mechanische Auswahl durch die des Kurators, wenn der eine
    gueltige liefert. Sonst bleibt das mechanische Ergebnis unveraendert."""
    import curator
    sprache = _sp(sprache)
    with _bg_lock:
        _bg_last[(user_id, sprache)] = datetime.utcnow()
    payload["curate_attempted_at"] = datetime.utcnow().isoformat()
    try:
        cur = curator.curate(user_id, profile, hidden, recent_fod, sprache)
    except Exception as e:
        log.warning("Kurator fuer User %s fehlgeschlagen: %s", user_id, e)
        payload["curate_error"] = str(e)[:200]
        payload["kuratiert"] = False
        return payload
    if not cur:
        payload["curate_error"] = "keine gueltige Auswahl"
        payload["kuratiert"] = False
        return payload

    fod = cur["film_of_day"]
    fid = fod["movie_id"]
    payload.update({
        "film_of_day": fod,
        "reason": _mechanical_reason(profile, fod, user_id, sprache),
        "llm_reason": fod.get("curator_reason"),
        "thematic": cur["thematic"] or [t for t in payload.get("thematic", [])
                                        if t["movie_id"] != fid],
        "exploration": cur["exploration"] or [e for e in payload.get("exploration", [])
                                              if e["movie_id"] != fid],
        "ranking": cur["ranking"],
        "shown_ids": [fid],
        "curated": True,
        "kuratiert": True,
        "curator_model": cur["model"],
        "curator_stats": cur["stats"],
    })
    payload.pop("curate_error", None)
    return payload


def _rotate_curated(user_id: int, key: str,
                    sprache: Optional[str] = None) -> Optional[dict]:
    """"Neuer Vorschlag" bei kuratiertem Tag: naechster Titel der Rangliste,
    ohne neuen Modelllauf. ``None``, wenn nichts (mehr) da ist."""
    beginn = sichtbarkeit.berechnungsbeginn()
    sprache = _sp(sprache)
    cached = _cache_get(key)
    # Verborgene Titel fallen hier aus Rangliste und Nebenreihen; der Film des
    # Tages wird ohnehin ersetzt.
    _auswahl_sichtbar(cached, sichtbarkeit.laden(user_id))
    if not cached or not cached.get("ranking"):
        return None
    shown = set(cached.get("shown_ids") or [])
    profile = build_profile(user_id)
    hidden = dismissed_ids(user_id)
    for entry in cached["ranking"]:
        mid = entry.get("movie_id")
        if not mid or mid in shown or mid in profile["seen_ids"] or mid in hidden:
            continue
        film = next(iter(_hydrate([{"movie_id": mid, "score": 0.0}])), None)
        if not film:
            continue
        # Auch eine aeltere Rangliste nicht an der Reihenfolge vorbei.
        sicht = sichtbarkeit.laden(user_id)
        if any(i not in profile["seen_ids"] and sicht.film(i)
               for i in fruehere_teile(mid, film.get("collection_ids"))):
            continue
        cached["film_of_day"] = film
        cached["reason"] = _mechanical_reason(profile, film, user_id, sprache)
        cached["llm_reason"] = entry.get("grund")
        cached["shown_ids"] = sorted(shown | {mid})
        cached["thematic"] = [t for t in cached.get("thematic", []) if t["movie_id"] != mid]
        cached["exploration"] = [e for e in cached.get("exploration", []) if e["movie_id"] != mid]
        cached.pop("stale", None)
        _cache_put(key, cached, beginn)
        # Die anderen Sprachen zeigen denselben neuen Film des Tages.
        _rotation_spiegeln(user_id, _daily_key_teile(key)[0], sprache, cached)
        return cached
    return None


def _curate_in_background(user_id: int, payload: dict,
                          sprache: Optional[str] = None) -> None:
    """Kurator fuer diesen Nutzer anstossen, wenn der heutige Stand noch nicht
    kuratiert ist — z. B. fuer neue Nutzer oder nach einer neuen Bewertung.
    Das naechste Laden der Startseite zeigt dann die KI-Auswahl.

    Der Thread erbt die Sprache der Anfrage NICHT (ContextVar), deshalb wird
    sie hier ausdruecklich weitergegeben."""
    sprache = _sp(sprache)
    try:
        import llm_client
        if payload.get("curated") or not llm_client.grosser_kontext():
            return
    except Exception:
        return
    # Uebernommene Auswahl: kuratiert wird in der Sprache, aus der sie stammt.
    # Deren neue Auswahl verwirft dann diese hier, und der naechste Aufruf
    # uebernimmt die kuratierte (siehe _tagesauswahl_uebernehmen).
    sprache = _sp(payload.get("uebernommen_aus") or sprache)
    now = datetime.utcnow()
    bg_key = (user_id, sprache)
    with _bg_lock:
        last = _bg_last.get(bg_key)
        if bg_key in _bg_running or (last and now - last < BG_CURATE_MIN_INTERVAL):
            return
        _bg_running.add(bg_key)
        _bg_last[bg_key] = now

    def _run():
        try:
            daily_for(user_id, use_cache=False, curate=True, sprache=sprache)
        except Exception as e:
            log.warning("Hintergrund-Kurator fuer User %s fehlgeschlagen: %s", user_id, e)
        finally:
            with _bg_lock:
                _bg_running.discard(bg_key)

    threading.Thread(target=_run, daemon=True, name=f"curate-{user_id}").start()


def _exploration_picks(user_id: int, profile: dict, exclude_ids: set[str],
                       n: int = 2, sprache: Optional[str] = None) -> list[dict]:
    """Pick 1-2 films explicitly *outside* the user's current bubble.

    Strategy: find genres / decades the user has under-explored (not in their
    top-5), then query the embedding store with those terms. Require:
      - ungesehen
      - nicht in ``exclude_ids``
      - kein Überlapp mit top-3 Genres
      - andere Dekade als die dominanteste
      - community_rating >= 6.5 (damit es kein Schrott ist)
    """
    top_genres = {g for g, _ in (profile.get("top_genres") or [])[:3]}
    top_decades = {d for d, _ in (profile.get("top_decades") or [])[:1]}
    seen = profile.get("seen_ids") or set()

    # Build an "anti-profile" query: genres the user rarely watches.
    # We ask the embedding store for a few broad, varied terms.
    ALL_GENRES = ["documentary", "animation", "musical", "western", "war",
                  "historical drama", "foreign language", "arthouse",
                  "film noir", "biographical", "sports", "family adventure"]
    anti = [g for g in ALL_GENRES if g.lower() not in {tg.lower() for tg in top_genres}]
    query = "underrated gem " + " ".join(anti[:6])

    raw = search_by_text(query, k=40,
                         exclude_ids=sichtbarkeit.laden(user_id).verborgen())
    import kennenlernen
    from inhaltsfilter import ohne_heikles
    # Die Anfrage nennt "documentary" - genau hier kam im Test eine Doku ueber
    # einen realen Missbrauchsfall als "Raus aus der Blase" heraus.
    hydrated = ohne_heikles(kennenlernen.ohne_nogos(user_id, _hydrate(raw)))

    picked: list[dict] = []
    used_genres: set[str] = set()
    for c in hydrated:
        if len(picked) >= n:
            break
        mid = c["movie_id"]
        if mid in seen or mid in exclude_ids:
            continue
        c_genres = set(c.get("genres") or [])
        # Must have at least one genre that isn't in the user's top-3
        if c_genres and not (c_genres - top_genres):
            continue
        # Prefer a different decade than the user's dominant one
        c_dec = _decade(c.get("year"))
        if top_decades and c_dec in top_decades:
            continue
        # Quality floor
        if (c.get("rating") or 0) < 6.5:
            continue
        # Don't double up on the same fresh genre inside the exploration row
        if c_genres & used_genres:
            continue
        used_genres |= c_genres
        c = {**c, "exploration_reason": _exploration_reason(profile, c, sprache)}
        picked.append(c)

    # If strict filter returned nothing useful, relax the quality + decade bar
    if not picked:
        for c in hydrated:
            if len(picked) >= n:
                break
            mid = c["movie_id"]
            if mid in seen or mid in exclude_ids:
                continue
            c_genres = set(c.get("genres") or [])
            if c_genres and not (c_genres - top_genres):
                continue
            c = {**c, "exploration_reason": _exploration_reason(profile, c, sprache)}
            picked.append(c)
    return picked


# Unter diesem Anteil der eigenen Titel gilt ein Genre als "selten".
EXPLORE_SELTEN_ANTEIL = 0.10


def _exploration_reason(profile: dict, film: dict,
                        sprache: Optional[str] = None) -> str:
    """Short hint why this film is 'out of bubble' for the user."""
    sprache = _sp(sprache)
    # Ohne den Praefix "Raus aus der Blase": der steht schon als Reihentitel
    # darueber, und in der schmalen Karte frass die Wiederholung genau den
    # Platz, der dann fuer die eigentliche Begruendung fehlte.
    # "steht sonst selten" nur, wenn das Genre wirklich selten ist: Anteil an
    # den Titeln mit positivem Gewicht (user_profile, signal_belege). Bisher
    # galt jedes Genre ausserhalb der drei staerksten als selten - im Test
    # auch Komoedie bei 29 von 130 gesehenen Filmen.
    belege = (profile.get("signal_belege") or {}).get("genre") or {}
    gesamt = max(1, int(profile.get("beleg_titel_gesamt") or 0))
    film_genres = [g for g in (film.get("genres") or []) if g]
    if film_genres:
        anteil = {g: belege.get(g, 0) / gesamt for g in film_genres}
        seltenstes = min(film_genres, key=lambda g: anteil[g])
        if anteil[seltenstes] < EXPLORE_SELTEN_ANTEIL:
            return _t("explore_genre", sprache, genre=texte.genre(seltenstes, sprache))
    decade = _decade(film.get("year"))
    avg_year = profile.get("avg_year")
    if decade and (not avg_year or abs((film.get("year") or avg_year) - avg_year) >= 15):
        return _t("explore_dekade", sprache, decade=decade)
    return _t("explore_sonst", sprache)


@sichtbarkeit.mit_sicht
def explain_daily(user_id: int, sprache: Optional[str] = None) -> dict:
    """Enhance today's daily recommendation with an LLM-written justification.

    Blocks for 60-150s on CPU — intended to be called asynchronously from the UI
    (or skipped entirely). Updates the cached payload so subsequent calls return
    the LLM reason too. ``sprache``: Sprache der Begruendung (siehe daily_for).
    """
    # Die Begruendung dauert Minuten; Beginn = Laden der Sicht (siehe _cache_put).
    beginn = sichtbarkeit.berechnungsbeginn()
    sprache = _sp(sprache)
    today = datetime.utcnow().strftime("%Y-%m-%d")
    key = _daily_key(user_id, today, sprache)
    cached = _cache_get(key)
    # Die Nebenreihe geht in den Prompt ("Ausserdem im Angebot"): nur, was die
    # Person sehen darf. Ist der Film des Tages selbst verborgen, gibt es
    # nichts zu begruenden - daily_for rechnet beim naechsten Laden neu.
    if (not cached or not cached.get("film_of_day")
            or not _auswahl_sichtbar(cached, sichtbarkeit.laden(user_id))):
        return {"ok": False, "error": "no_daily_recommendation"}
    if cached.get("llm_reason"):
        return {"ok": True, "llm_reason": cached["llm_reason"], "cached": True}
    # Ist die Kuratierung ausgefallen, ist auch das Cloud-Modell weg — dann
    # antwortet hier Hermes3 auf der CPU, und dessen Antwort war am 30.09. die
    # wiederholte Prompt-Gliederung. In diesem Fall gar nicht erst fragen: die
    # mechanische Begruendung in `reason` ist richtig und bleibt stehen.
    if cached.get("curate_error"):
        return {"ok": False, "error": "nicht_kuratiert",
                "curate_error": cached["curate_error"], "kuratiert": False}

    profile = build_profile(user_id)
    llm_text = _llm_justify(profile, cached["film_of_day"], cached.get("thematic", []),
                            sprache)
    if llm_text:
        cached["llm_reason"] = llm_text
        _cache_put(key, cached, beginn)
    return {"ok": bool(llm_text), "llm_reason": llm_text}


# ---------------------------------------------------------------------------
# Belege fuer Begruendungen
# ---------------------------------------------------------------------------
# Das Profil (user_profile.build_profile) liefert nur GEWICHTE, keine Zahl der
# Titel: ein einziger Favorit mit guter Bewertung kommt auf 2,5, zwei bloss
# gesehene Filme zusammen nur auf 0,6. Ueber das Gewicht laesst sich also nicht
# entscheiden, ob hinter einem Signal ein Titel steht oder zwei — gemessen am
# 29.09.: ein Testkonto mit NULL gesehenen Filmen und einer einzigen
# Sternebewertung auf "Schindlers Liste" bekam "Regie von Steven Spielberg,
# diese Handschrift war in deiner Sehhistorie schon oefter dabei".
# Deshalb werden die Belege hier eigens gezaehlt, nach Titeln getrennt und
# nach Quelle (gesehen / bewertet / Merkliste) sortiert.


def _belege(user_id: int) -> dict:
    """Zaehlt je Signal, auf welchen VERSCHIEDENEN Titeln es beruht.

    Rueckgabe::

        {"regie":     {name: {"gesehen": {ids}, "bewertet": {ids}, "merkliste": {ids}}},
         "besetzung": {...}, "genre": {...}, "reihe": {...},
         "titel":     {titelname: "gesehen"|"bewertet"|"merkliste"},
         "gesehen_gesamt": int}

    Quellen:
      * ``gesehen``   — Film abgespielt, Serie laufend oder durchgeschaut.
      * ``bewertet``  — Herz gesetzt oder Sterne >= 7, aber NICHT abgespielt.
      * ``merkliste`` — steht nur auf der Merkliste.

    Titel mit Sternen < 4 zaehlen gar nicht: der Nutzer hat sie zwar gesehen,
    aber ausdruecklich nicht gemocht — als Beleg fuer "das magst du" waeren
    sie falsch herum.
    """
    from database import Watchlist
    leer = {"regie": {}, "besetzung": {}, "genre": {}, "reihe": {},
            "titel": {}, "gesehen_gesamt": 0}
    if user_id is None:
        return leer

    with get_session() as s:
        ws_rows = s.exec(
            select(WatchState).where(WatchState.user_id == user_id)).all()
        from database import Series, SeriesProgress
        sp_rows = s.exec(
            select(SeriesProgress).where(SeriesProgress.user_id == user_id)).all()
        wl_rows = s.exec(
            select(Watchlist).where(Watchlist.user_id == user_id)).all()

        ids = ({w.movie_id for w in ws_rows} | {x.series_id for x in sp_rows}
               | {r.item_id for r in wl_rows})
        if not ids:
            return leer
        movies = {m.id: m for m in
                  s.exec(select(Movie).where(Movie.id.in_(ids))).all()}
        series = {x.id: x for x in
                  s.exec(select(Series).where(Series.id.in_(ids))).all()}

    def _csv(text: str) -> list[str]:
        return [t.strip() for t in (text or "").split(",") if t.strip()]

    ergebnis = {"regie": {}, "besetzung": {}, "genre": {}, "reihe": {},
                "titel": {}, "gesehen_gesamt": 0}

    def _eintragen(art: str, name: str, quelle: str, titel_id: str) -> None:
        if not name:
            return
        eintrag = ergebnis[art].setdefault(
            name, {"gesehen": set(), "bewertet": set(), "merkliste": set()})
        eintrag[quelle].add(titel_id)

    def _titel_verbuchen(item_id: str, quelle: str) -> None:
        m = movies.get(item_id)
        ser = series.get(item_id)
        if m is None and ser is None:
            return
        name = m.name if m else ser.name
        # Staerkere Quelle gewinnt, falls ein Titel mehrfach auftaucht.
        rang = {"gesehen": 3, "bewertet": 2, "merkliste": 1}
        vorher = ergebnis["titel"].get(name)
        if vorher is None or rang[quelle] > rang[vorher]:
            ergebnis["titel"][name] = quelle
        if quelle == "gesehen":
            ergebnis["gesehen_gesamt"] += 1
        regie = _csv(m.directors if m else ser.creators)
        # Nur die ersten fuenf Namen der Besetzung — wie im Profil, sonst
        # zaehlt jeder Statist als Signal.
        besetzung = _csv(m.actors if m else ser.actors)[:5]
        genres = _csv(m.genres if m else ser.genres)
        reihen = _csv(m.collection_names) if m else []
        for name_ in regie:
            _eintragen("regie", name_, quelle, item_id)
        for name_ in besetzung:
            _eintragen("besetzung", name_, quelle, item_id)
        for name_ in genres:
            _eintragen("genre", name_, quelle, item_id)
        for name_ in reihen:
            _eintragen("reihe", name_, quelle, item_id)

    for ws in ws_rows:
        if ws.user_rating is not None and ws.user_rating < 4:
            continue
        if ws.played:
            quelle = "gesehen"
        elif ws.is_favorite or (ws.user_rating is not None and ws.user_rating >= 7):
            quelle = "bewertet"
        else:
            continue
        _titel_verbuchen(ws.movie_id, quelle)

    for sp in sp_rows:
        if sp.state in ("completed", "watching"):
            quelle = "gesehen"
        elif sp.is_favorite:
            quelle = "bewertet"
        else:
            continue
        _titel_verbuchen(sp.series_id, quelle)

    for r in wl_rows:
        _titel_verbuchen(r.item_id, "merkliste")

    return ergebnis


def _beleg_quelle(belege: dict, art: str, name: str,
                  mindestens: int = REASON_MIN_BELEGE) -> tuple[Optional[str], int]:
    """``(Quelle, Zahl der Titel DIESER Quelle)`` fuer ein Signal, sonst
    ``(None, 0)``.

    Die Quelle bestimmt spaeter die Formulierung: "hast du gesehen" nur bei
    tatsaechlich gesehenen Titeln, sonst "gut bewertet" bzw. "Merkliste".

    Verlangt wird, dass EINE Quelle allein auf ``mindestens`` verschiedene
    Titel kommt. Ein gesehener plus ein gemerkter Titel ergeben zusammen
    keinen Satz: er muesste entweder beide Quellen nennen (unlesbar) oder
    eine davon unterschlagen (unehrlich). Staerkste Quelle zuerst — wer
    zwei Titel gesehen UND zwei gemerkt hat, bekommt den Satz ueber das
    Gesehene.
    """
    eintrag = (belege.get(art) or {}).get(name)
    if not eintrag:
        return None, 0
    for quelle in ("gesehen", "bewertet", "merkliste"):
        if len(eintrag[quelle]) >= mindestens:
            return quelle, len(eintrag[quelle])
    return None, 0


# Ein Anker braucht echte inhaltliche Naehe: mindestens zwei gemeinsame
# Genres, oder eines, das die Haelfte aller Genres beider Titel ausmacht -
# und hoechstens so viele Jahre Abstand. Im Test begruendete "Pulp Fiction"
# eine Komoedie von 1935, nur weil beide ein Genre teilten.
ANKER_MIN_GENRES = 2
ANKER_MIN_ANTEIL = 0.5
ANKER_MAX_JAHRE = 30


def _best_anchor(profile: dict, film_genres: set[str],
                 belege: Optional[dict] = None,
                 film_year: Optional[int] = None) -> tuple[Optional[str], bool, str]:
    """Waehlt aus Favoriten und zuletzt Gesehenem den Titel, der dem
    empfohlenen Film inhaltlich am naechsten liegt.

    Rueckgabe: ``(Titelname, hat_gemeinsames_genre, quelle)`` mit ``quelle``
    aus ``"gesehen"`` / ``"bewertet"``. Gibt es weder Genre-Ueberlapp noch
    Favoriten, ``(None, False, "")`` — dann laesst der Aufrufer den Satz weg,
    statt einen unpassenden Bezug zu erzwingen.

    Favoriten sind NICHT automatisch gesehen (das Herz laesst sich auch ohne
    Abspielen setzen). Ob ein Titel wirklich abgespielt wurde, steht in
    ``belege["titel"]``; ohne Belege dient ``recent_movies_meta`` als
    Rueckfall — das sind die letzten acht ABGESPIELTEN Titel, also eher zu
    wenige als zu viele. Untertreiben ist hier der richtige Fehler.
    """
    favs_meta = profile.get("favorite_movies_meta") or []
    recent_meta = profile.get("recent_movies_meta") or []
    aus_belegen = {n for n, q in ((belege or {}).get("titel") or {}).items()
                   if q == "gesehen"}
    gesehene_namen = aus_belegen or {m.get("name") for m in recent_meta}

    def _quelle(name: Optional[str]) -> str:
        return "gesehen" if name in gesehene_namen else "bewertet"

    def _nah(m: dict) -> int:
        """Gemeinsame Genres, wenn der Titel als Anker taugt, sonst 0."""
        genres = set(m.get("genres") or [])
        geteilt = len(film_genres & genres)
        alle = len(film_genres | genres)
        if not geteilt or not alle:
            return 0
        if geteilt < ANKER_MIN_GENRES and geteilt / alle < ANKER_MIN_ANTEIL:
            return 0
        jahr = m.get("year")
        if film_year and jahr and abs(film_year - jahr) > ANKER_MAX_JAHRE:
            return 0
        return geteilt

    best_name, best_overlap = None, 0
    # Favoriten zaehlen staerker als blosses "zuletzt gesehen".
    for weight, pool in ((2, favs_meta), (1, recent_meta)):
        for m in pool:
            overlap = _nah(m) * weight
            if overlap > best_overlap:
                best_overlap, best_name = overlap, m.get("name")

    if best_name:
        return best_name, True, _quelle(best_name)
    # Kein naher Titel: kein Anker. Bis 1.2.0 stand hier ein Favorit als
    # "schwacher Anker" ("erinnert an Pulp Fiction") - ohne jeden Bezug.
    return None, False, ""


def _mechanical_reason(profile: dict, film: dict,
                       user_id: Optional[int] = None,
                       sprache: Optional[str] = None,
                       item_id: Optional[str] = None) -> str:
    """Begruendung (siehe _mechanical_reason_basis). Hat die Person den Titel
    selbst in Seerr angefragt und noch nicht gesehen, steht das vorn:
    "Den hast du vor 3 Tagen angefragt - jetzt ist er da." (seerr.py)

    ``item_id``: fuer Aufrufer, deren ``film`` keine ID traegt (Detailseiten;
    eine ID im Dict wuerde dort die Wahl der Formulierung aendern)."""
    text = _mechanical_reason_basis(profile, film, user_id, sprache)
    fid = item_id or film.get("movie_id") or film.get("id")
    if user_id is None or not fid or fid in (profile.get("seen_ids") or ()):
        return text
    try:
        import seerr
        satz = seerr.grund_satz(user_id, fid, _sp(sprache))
    except Exception as e:
        log.warning("Seerr-Anfragen nicht verfuegbar: %s", e)
        satz = None
    return f"{satz} {text}" if satz else text


def _mechanical_reason_basis(profile: dict, film: dict,
                             user_id: Optional[int] = None,
                             sprache: Optional[str] = None) -> str:
    """Varied, individual reason derived from overlap between profile and film.

    Strategy:
      1. Collect all matching signals (genre, director, actor, character,
         collection, decade, quality, runtime).
      2. Pick the strongest distinguishing signal as the headline.
      3. Deterministically vary the phrasing per film (seeded by movie_id) so
         the same film always shows the same text, but adjacent films don't
         all start with the same words.

    ``user_id`` wird fuer die Belege gebraucht (siehe `_belege`): Regie,
    Besetzung, Genre und Reihe duerfen erst behauptet werden, wenn das Signal
    auf mindestens REASON_MIN_BELEGE verschiedenen Titeln beruht, und die
    Formulierung richtet sich nach der Quelle. Ohne ``user_id`` (nur noch das
    Entwickler-Skript dev/_smoke_detail.py) entfallen diese Saetze ganz —
    lieber eine allgemeine Begruendung als eine erfundene.

    ``sprache``: Sprache des Textes ("de"/"en"); ohne Angabe die der
    laufenden Anfrage (texte.aktuell). Die Wahl der Formulierung bleibt je
    Film in beiden Sprachen dieselbe (siehe _wahl).
    """
    import random

    sprache = _sp(sprache)
    belege = _belege(user_id)
    # has_history (user_profile.py) ist schon wahr, sobald IRGENDEIN Signal
    # existiert — eine einzige Sternebewertung reicht. Fuer Saetze ueber die
    # Sehhistorie braucht es tatsaechlich abgespielte Titel.
    gesehen_gesamt = belege.get("gesehen_gesamt", 0)

    if not profile.get("has_history"):
        rating = film.get("rating")
        if rating and rating >= 7.5:
            return _t("start_stark", sprache, rating=rating)
        return _t("start", sprache)

    # Deterministic per film: movie_id seeds the phrasing picks.
    rng = random.Random(film.get("movie_id", film.get("name", "")))

    # Die Begruendung wird auch fuer die "Serie der Woche" gebaut. Vorher stand
    # dort "einer der am besten bewerteten Filme der Bibliothek" ueber einer
    # Serie. Substantive richten sich jetzt nach dem Medientyp.
    is_series = (film.get("media_type") == "series")
    art = "serie" if is_series else "film"
    noun_pl = _t("n_pl_" + art, sprache)
    noun_sg = _t("n_sg_" + art, sprache)
    noun_acc = _t("n_acc_" + art, sprache)

    user_genres = {g for g, _ in profile.get("top_genres") or []}
    # Nur die Hauptgenres, die auch auf der Karte stehen (die ersten
    # REASON_HAUPTGENRES). Im Nachtest hiess es bei Herbie "Abenteuer — dein
    # meistgesehenes Genre", auf der Karte stand Komoedie, Familie: Abenteuer
    # war das dritte von fuenf Genres.
    film_genres = [g for g in (film.get("genres") or [])][:REASON_HAUPTGENRES]
    genre_overlap = [g for g in film_genres if g in user_genres]

    user_dirs = {d for d, _ in profile.get("top_directors") or []}
    film_dirs = [d for d in (film.get("directors") or []) if d in user_dirs]

    # Actors live in the hydrated film dict as well (via recommendations._hydrate
    # normally drops them, so fall back to what we have)
    film_actors = film.get("actors") or []
    user_actors = {a for a, _ in profile.get("top_actors") or []}
    actor_overlap = [a for a in film_actors if a in user_actors]

    user_cols = {c for c, _ in profile.get("top_collections") or []}
    film_cols = [c for c in (film.get("collections") or []) if c in user_cols]

    # Ab hier zaehlt nicht mehr, ob der Name im Profil OBEN steht, sondern auf
    # wie vielen verschiedenen Titeln er beruht. Die Quelle bestimmt den
    # Wortlaut.
    regie_quelle = besetzung_quelle = genre_quelle = None
    if film_dirs:
        regie_quelle, _ = _beleg_quelle(belege, "regie", film_dirs[0])
        if regie_quelle is None:
            film_dirs = []
    if actor_overlap:
        # Ersten Namen suchen, der wirklich belegt ist — sonst faellt der
        # ganze Satz weg, obwohl ein anderer Name getragen haette.
        belegt = [(a, _beleg_quelle(belege, "besetzung", a)[0])
                  for a in actor_overlap]
        belegt = [(a, q) for a, q in belegt if q is not None]
        actor_overlap = [a for a, _ in belegt]
        besetzung_quelle = belegt[0][1] if belegt else None
    if genre_overlap:
        belegt_g = [(g, _beleg_quelle(belege, "genre", g)[0])
                    for g in genre_overlap]
        belegt_g = [(g, q) for g, q in belegt_g if q is not None]
        genre_overlap = [g for g, _ in belegt_g]
        genre_quelle = belegt_g[0][1] if belegt_g else None
        # Je Genre die eigene Quelle: der Satz ueber ZWEI Genres darf nur dann
        # von Gesehenem sprechen, wenn beide auch gesehen sind.
        genre_quellen = dict(belegt_g)
    # Eine Reihe darf schon ab EINEM Titel genannt werden — "einen Teil
    # kennst du" ist ein konkretes, nachpruefbares Signal. Der Satz wird dann
    # aber im Singular formuliert.
    reihe_quelle, reihe_anzahl = (None, 0)
    if film_cols:
        reihe_quelle, reihe_anzahl = _beleg_quelle(belege, "reihe", film_cols[0],
                                                   mindestens=1)
        if reihe_quelle is None:
            film_cols = []

    avg_year = profile.get("avg_year")
    film_year = film.get("year")
    rating = film.get("rating") or 0
    runtime = film.get("runtime_min")

    # Gather candidate sentences (a mix of specific + phrasing-varied templates)
    candidates: list[str] = []

    # 1) Collection / Reihe — strongest signal, very specific
    if film_cols:
        col = film_cols[0]
        mehrere = reihe_anzahl >= REASON_MIN_BELEGE
        quelle_reihe = (reihe_quelle if reihe_quelle in ("gesehen", "bewertet")
                        else "merkliste")
        candidates.append(_wahl(
            rng, f"reihe_{quelle_reihe}_{'mehrere' if mehrere else 'eine'}",
            sprache, col=texte.reihe(col)))

    # 1b) TMDB-Schwarm — nennt echte Titel aus der eigenen Historie, ueber die
    #     der Film gefunden wurde. Staerkstes Signal zuerst (Favoriten vor
    #     "nur gesehen"), siehe tmdb_client.user_seeds.
    because = film.get("tmdb_because") or []
    if len(because) >= 2:
        candidates.append(_wahl(rng, "tmdb_zwei", sprache, a=because[0],
                                b=because[1], noun_acc=noun_acc))
    elif because:
        candidates.append(_wahl(rng, "tmdb_eins", sprache, a=because[0],
                                noun_acc=noun_acc))

    # 2) Director overlap — sehr spezifisch (für Serien: Showrunner-Tonfall)
    #    Nur noch mit Belegen auf mindestens zwei Titeln, und der Satz nennt
    #    die richtige Quelle: eine Sternebewertung ist keine Sehhistorie.
    if film_dirs:
        d = film_dirs[0]
        wer = _t("wer_serie" if is_series else "wer_regie", sprache, d=d)
        if regie_quelle == "gesehen":
            candidates.append(_wahl(rng, "regie_gesehen", sprache, wer=wer, d=d,
                                    noun_pl=noun_pl))
        elif regie_quelle == "bewertet":
            # Kein "… gesehen hast du noch nichts davon": ob daneben doch ein
            # Titel abgespielt wurde, sagt diese Quelle nicht aus.
            candidates.append(_wahl(rng, "regie_bewertet", sprache, wer=wer))
        else:
            candidates.append(_t("regie_merkliste", sprache, wer=wer))

    # 3) Actor overlap — konkrete Namen
    if actor_overlap:
        a = actor_overlap[0]
        others = actor_overlap[1:2]
        others_str = _t("und_name", sprache, name=others[0]) if others else ""
        if besetzung_quelle == "gesehen":
            candidates.append(_wahl(rng, "besetzung_gesehen", sprache, a=a,
                                    others_str=others_str))
        elif besetzung_quelle == "bewertet":
            candidates.append(_t("besetzung_bewertet", sprache, a=a,
                                 others_str=others_str))
        else:
            candidates.append(_t("besetzung_merkliste", sprache, a=a,
                                 others_str=others_str))

    # 4) Genre match — spezifisch genug, wenn wir den genauen Genre nennen
    if genre_overlap:
        # Genre-Namen kommen aus Jellyfin (deutsch); fuer englische Texte
        # werden die gaengigen uebersetzt. Die Quellen laufen ueber die
        # Rohnamen (genre_quellen).
        g_roh = genre_overlap[0]
        sec_roh = genre_overlap[1] if len(genre_overlap) > 1 else None
        g = texte.genre(g_roh, sprache)
        secondary = texte.genre(sec_roh, sprache) if sec_roh else None
        if secondary and genre_quellen.get(sec_roh) == genre_quelle:
            # Nur wenn beide Genres aus DERSELBEN Quelle belegt sind, darf der
            # Satz ueber beide reden. Vorher behauptete dieser Zweig immer
            # Sehhistorie — auch bei einem Konto ohne einen einzigen
            # abgespielten Film.
            if genre_quelle == "gesehen":
                candidates.append(_wahl(rng, "genre2_gesehen", sprache, g=g,
                                        secondary=secondary))
            elif genre_quelle == "bewertet":
                candidates.append(_t("genre2_bewertet", sprache, g=g,
                                     secondary=secondary))
            else:
                candidates.append(_t("genre2_merkliste", sprache, g=g,
                                     secondary=secondary))
        else:
            # Die Genrenamen haben jedes Geschlecht — Abenteuer saechlich,
            # Komoedie weiblich, Krimi maennlich. Vorlagen mit Artikel oder
            # gebeugtem Adjektiv davor ergaben deshalb Saetze wie
            # "Klassischer Abenteuer": der Name steht jetzt immer ohne
            # Begleiter, dann stimmt jede Kombination.
            if genre_quelle == "gesehen":
                candidates.append(_wahl(rng, "genre1_gesehen", sprache, g=g,
                                        noun_sg=noun_sg))
            elif genre_quelle == "bewertet":
                candidates.append(_t("genre1_bewertet", sprache, g=g))
            else:
                candidates.append(_t("genre1_merkliste", sprache, g=g))

    # 5) Anker aus der Historie: "Passt nach deinem X"
    #
    # Frueher stand hier stumpf `recent[0]` — der zuletzt gesehene Film. Der
    # Zweig greift, sobald weder Regisseur noch Reihe ueberlappen, also bei den
    # meisten Titeln. Ergebnis: ein und derselbe Film begruendete jede
    # Empfehlung, quer durch alle Genres. Jetzt wird der Anker gewaehlt, der
    # inhaltlich am naechsten liegt; findet sich keiner, entfaellt der Satz.
    if not film_dirs and not film_cols and not because:
        # Der Anker vergleicht alle Genres (keine Aussage ueber ein Genre).
        anchor, shared, anchor_quelle = _best_anchor(profile, set(film.get("genres") or []),
                                                    belege, film.get("year"))
        if anchor:
            # "das du schon kennst" nur, wenn der Anker wirklich abgespielt
            # wurde — ein Herz ohne Abspielen ist kein Gesehen.
            if shared and anchor_quelle == "gesehen":
                candidates.append(_wahl(rng, "anker_gesehen", sprache, anchor=anchor))
            elif shared:
                candidates.append(_wahl(rng, "anker_bewertet", sprache, anchor=anchor))
            else:
                candidates.append(_t("anker_schwach", sprache, anchor=anchor))

    # 7) Decade / era
    #    "du schaust oft" setzt gesehene Titel voraus; avg_year steht im
    #    Profil auch dann, wenn nur bewertet wurde.
    if film_year and avg_year and abs(film_year - avg_year) <= 5:
        decade = (film_year // 10) * 10
        if gesehen_gesamt >= REASON_MIN_BELEGE:
            candidates.append(_wahl(rng, "zeit_gesehen", sprache, decade=decade,
                                    noun_pl=noun_pl, film_year=film_year))
        else:
            candidates.append(_t("zeit", sprache, film_year=film_year))

    # 8) Quality flag as a flavour add-on (not as the only reason)
    flavour: list[str] = []
    if rating >= 8:
        flavour.append(_wahl(rng, "wertung_hoch", sprache, rating=rating))
    elif rating >= 7 and len(candidates) < 2:
        flavour.append(_t("wertung_solide", sprache, rating=rating))

    if runtime:
        if runtime < 95:
            flavour.append(_wahl(rng, "laufzeit_kurz", sprache, runtime=runtime))
        elif runtime >= 150:
            flavour.append(_t("laufzeit_lang", sprache, runtime=runtime))

    # Assemble: pick 1 (or sometimes 2) headline reasons + at most 1 flavour.
    if not candidates:
        # Notnagel. Hier stand bis zum 01.10.:
        #     f"Trifft das Genre {top_genre}, das dein Profil dominiert."
        # `top_genre` ist das Lieblingsgenre des NUTZERS, ohne jeden Abgleich
        # mit den Genres des Titels. Live gesehen: "Jeffrey Epstein:
        # Stinkreich" (Dokumentarfilm, Krimi) bekam "Trifft das Genre Drama" —
        # eine Behauptung ueber den Titel, die nur ueber den Nutzer bekannt
        # war. Jetzt wird nur ein Genre genannt, das der Titel wirklich hat.
        gemeinsam = next((g for g in film_genres if g in user_genres), None)
        if gemeinsam:
            # Ohne Belege (sonst waere der Satz oben schon entstanden) nur die
            # schwache, aber nachpruefbare Aussage: das Genre steht im Profil
            # vorn, und der Titel hat es tatsaechlich.
            return _t("notnagel_genre", sprache,
                      genre=texte.genre(gemeinsam, sprache))
        # Keine Ueberschneidung: auf etwas ausweichen, das sich am Titel selbst
        # belegen laesst, statt ueber das Profil zu spekulieren.
        if rating >= 7:
            return _t("notnagel_wertung", sprache, rating=rating, noun_sg=noun_sg)
        # `film_cols` ist hier zwangslaeufig leer (sonst gaebe es oben einen
        # Kandidaten), deshalb die rohen Reihen des Titels — eine Reihe ist
        # eine Tatsache ueber den Titel, keine ueber den Nutzer.
        reihen_roh = film.get("collections") or []
        if reihen_roh:
            return _t("notnagel_reihe", sprache, reihe=reihen_roh[0])
        if film_year:
            return _t("notnagel_jahr", sprache, film_year=film_year)
        if gesehen_gesamt:
            return _t("notnagel_gesehen", sprache)
        return _t("notnagel_markiert", sprache)

    # Prefer the first (most specific) candidate, but variably append a second
    headline = candidates[0]
    extras: list[str] = []
    if len(candidates) >= 2 and rng.random() < 0.4:
        extras.append(candidates[1])
    if flavour and rng.random() < 0.7:
        extras.append(flavour[0])

    return " ".join([headline, *extras]).strip()


# ---------------------------------------------------------------------------
# Pruefung der Modellantwort fuer llm_reason
# ---------------------------------------------------------------------------
# Am 30.09. stand die ungefilterte Modellantwort im Hero der Startseite: 1880
# Zeichen statt der ueblichen 200, beginnend mit "FILM DES TAGES: Nuernberg
# (2025) … WEITERE VORSCHLÄGE: - Schindlers Liste (1993): …". Ursache: faellt
# ArliAI mit 503 aus, antwortet Hermes3 auf der CPU — und das kleine Modell
# wiederholt die Gliederung der Anfrage, statt zwei Saetze zu schreiben.
# Deshalb wird die Antwort BEIM BEFUELLEN geprueft, nicht erst beim Anzeigen:
# was durch `pruefe_llm_begruendung` faellt, wird gar nicht gespeichert, und
# die mechanische Begruendung bleibt stehen — die ist richtig.

# Ueberschriften, mit denen die Anfrage gegliedert ist. Alt (bis 30.09.) und
# neu, damit die Pruefung beide Echos erkennt — im Cache koennen noch alte
# Antworten liegen, und Modelle erinnern sich an keines von beiden Formaten.
_PROMPT_UEBERSCHRIFTEN = (
    "film des tages", "nutzerprofil", "profil des nutzers",
    "der titel:", "weitere vorschläge", "weitere vorschlaege",
    "außerdem im angebot", "ausserdem im angebot",
)

# Ab hier zaehlt das Modell die anderen Vorschlaege auf: alles davor ist
# womoeglich noch brauchbar, alles danach gehoert nicht in den Hero.
_WEITERE_MARKER = (
    "weitere vorschläge", "weitere vorschlaege", "weitere empfehlungen",
    "außerdem im angebot", "ausserdem im angebot",
)

# Zwei bis drei Saetze sind rund 200 Zeichen (die echte gute Antwort vom
# 30.09. hatte 203). 400 laesst Luft fuer einen langen dritten Satz und
# schneidet alles ab, was in Wahrheit eine Liste ist.
LLM_BEGRUENDUNG_MAX_ZEICHEN = 400


def pruefe_llm_begruendung(text: Optional[str]) -> str:
    """Macht aus einer rohen Modellantwort eine anzeigbare Begruendung — oder "".

    Reine Funktion, absichtlich ohne Seiteneffekte, damit sie einzeln testbar
    ist (siehe Tests unten im Bericht). Reihenfolge der Schritte:

    1. Alles ab der Ueberschrift fuer die weiteren Vorschlaege abschneiden.
    2. Verwerfen, wenn der Rest als Listeneintrag anfaengt.
    3. Verwerfen, wenn der Rest mit der Prompt-Gliederung anfaengt (oder sie
       nach einer Vorrede nachschiebt).
    4. Verwerfen, wenn der Rest laenger als LLM_BEGRUENDUNG_MAX_ZEICHEN ist.
    5. Verwerfen, wenn der Rest wie eine Aufzaehlung mehrerer Titel aussieht
       (mehrere Listenzeilen oder mehrere Jahreszahlen in Klammern).

    Verworfen heisst: leerer String. Der Aufrufer speichert dann nichts.
    """
    if not isinstance(text, str) or not text.strip():
        return ""
    rest = text.strip()

    # 1) Abschneiden am Marker fuer die weiteren Vorschlaege.
    klein = rest.lower()
    treffer = [p for p in (klein.find(m) for m in _WEITERE_MARKER) if p >= 0]
    if treffer:
        rest = rest[:min(treffer)].strip()
    if not rest:
        return ""

    # 2) Faengt die Antwort als Listeneintrag an, ist sie eine Aufzaehlung und
    #    keine Begruendung — auch dann, wenn nur noch ein Eintrag uebrig ist.
    if re.match(r'^\s*(?:[-*•–—]|\d+[.)])\s', rest):
        return ""

    # 3) Wiederholte Prompt-Gliederung. Fuehrende Deko (Sternchen, Raute,
    #    Anfuehrungszeichen) zaehlt nicht mit, "- " bleibt absichtlich stehen,
    #    das hat Schritt 2 schon erledigt.
    ohne_deko = re.sub(r'^[\s*_#`>"„»\[(]+', "", rest).lower()
    if ohne_deko.startswith(_PROMPT_UEBERSCHRIFTEN):
        return ""
    # Die Gliederung kann auch nach einer Vorrede kommen ("Gerne! FILM DES
    # TAGES: …"). Nur mit Doppelpunkt suchen: "der Film des Tages passt zu
    # dir" ist ein voellig normaler Satz und darf nicht daran scheitern.
    if any(f"{u}:" in ohne_deko for u in ("film des tages", "nutzerprofil",
                                          "profil des nutzers")):
        return ""

    # 4) Laenge.
    if len(rest) > LLM_BEGRUENDUNG_MAX_ZEICHEN:
        return ""

    # 5) Aufzaehlung mehrerer Titel.
    if len(re.findall(r'(?m)^\s*(?:[-*•–—]|\d+[.)])\s+', rest)) >= 2:
        return ""
    if len(re.findall(r'\(\s*(?:18|19|20)\d{2}\s*\)', rest)) >= 2:
        return ""
    return rest


def _llm_justify(profile: dict, film_of_day: dict, thematic: list[dict],
                 sprache: Optional[str] = None) -> str:
    """Kurze LLM-Begruendung (Cloud-Modell, sonst Hermes3). Still leer bei Ausfall.

    Leer auch dann, wenn die Antwort die Pruefung nicht besteht — lieber keine
    Begruendung als die wiederholte Prompt-Gliederung im Hero.

    Der Prompt bleibt deutsch; die Antwortsprache haengt texte.antwortsprache an.
    """
    import llm_client
    if not llm_client.is_available():
        return ""
    sprache = _sp(sprache)
    # Fuer Englisch faellt "auf Deutsch" weg, damit der Prompt der angehaengten
    # Antwortsprache nicht widerspricht.
    auf_deutsch = ", auf Deutsch" if sprache == "de" else ""
    system = (
        "Du bist ein freundlicher Film-Kurator. Du bekommst ein Nutzerprofil und "
        "eine Liste von Filmempfehlungen und schreibst eine kurze, persönliche "
        f"Begründung (2-3 Sätze{auf_deutsch}), warum genau der erste Titel zum "
        "Nutzer passt. Erwähne konkret wenigstens eine Eigenschaft (Genre, Regie, "
        "Schauspieler, Sammlung oder Thema), die du in der Sehhistorie findest. "
        "Sei ehrlich und nicht schleimig. Antworte in reinem Fließtext: keine "
        "Überschriften, keine Aufzählung, keine Liste von Titeln."
    ) + texte.antwortsprache(sprache)
    # Neutrale Ueberschriften: die alten ("FILM DES TAGES:", "WEITERE
    # VORSCHLÄGE:") lasen sich wie eine Antwortvorlage, und genau die hat das
    # kleine Modell zurueckgespiegelt. So sieht ein Echo nicht mehr wie eine
    # gueltige Antwort aus — und `pruefe_llm_begruendung` erkennt beides.
    user_msg = (
        f"Profil des Nutzers:\n{profile_summary_text(profile)}\n\n"
        f"Der Titel:\n- {film_of_day['name']} ({film_of_day.get('year','?')}) "
        f"— Genre: {', '.join(film_of_day.get('genres') or [])}\n"
        f"  Plot: {(film_of_day.get('overview') or '')[:400]}\n\n"
        f"Außerdem im Angebot:\n" +
        "\n".join(f"- {t['name']} ({t.get('year','?')})" for t in thematic)
    )
    try:
        resp = llm_client.complete(
            [{"role": "system", "content": system},
             {"role": "user", "content": user_msg}],
            aufgabe="begruendung",
        )
    except Exception as e:
        log.warning("LLM justify failed: %s", e)
        return ""
    geprueft = pruefe_llm_begruendung(resp if isinstance(resp, str) else "")
    import ki_protokoll
    ki_protokoll.auswertung("begruendung", bool(geprueft), "verworfen")
    if not geprueft and isinstance(resp, str) and resp.strip():
        log.warning("LLM-Begruendung verworfen (%s Zeichen): %.80s",
                    len(resp.strip()), resp.strip().replace("\n", " "))
    return geprueft


# ---------------------------------------------------------------------------
# Similar-to (with collection bias)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Aehnliche Filme: eigene Prozentskala Film-zu-Film (Testbericht)
# ---------------------------------------------------------------------------
# Die rohe Kosinus-Aehnlichkeit zwischen zwei Filmen lag bei allen Nachbarn
# dicht beieinander (67-68 %) und taugte nicht als Zahl; sortiert wurde nur
# nach ihr. Jetzt zaehlen drei Dinge, die man nachvollziehen kann:
#   * Inhalt (Vektor): Abstand zum Median DIESES Films ueber alle Filme, in
#     AEHNLICH_BREITE Skalenbreiten der Stimmungssuche bis 100 %. Gemessen am
#     24.11.2026 mit bge-m3 an 15 Filmen: Median 0,53-0,61, die acht naechsten
#     Nachbarn 0,07-0,13 darueber, Fortsetzungen 0,2-0,3 darueber. Der Median
#     je Film gleicht aus, dass manche Filme zu allem etwas aehnlicher sind.
#   * Genres: Anteil gemeinsamer Genres (Jaccard).
#   * Menschen und Reihe: dieselbe Reihe 1, dieselbe Regie 0,7, mindestens
#     zwei gemeinsame Hauptrollen 0,4.
# Prozent = 60 % Inhalt + 25 % Genres + 15 % Menschen/Reihe, sortiert wird
# danach. Ein typischer Nachbar landet um 40 %, ein Teil derselben Reihe nahe 100.
AEHNLICH_BREITE = 2.0
AEHNLICH_GEWICHTE = (0.60, 0.25, 0.15)
AEHNLICH_HAUPTROLLEN = 5
# Untergrenze (Nachtest 03.12.2026): bei Top Gun standen nur "Entfernt
# aehnlich"-Titel da (Titanic, Up in the Air, Fight Club). Unter der Grenze
# der mittleren Stufe (frontend lib/stufen.js: ab 34 "Aehnlich") zeigt die
# Liste lieber weniger oder nichts.
AEHNLICH_MIN = 34


def _aehnlich_prozent(basis: dict, it: dict, cos: float, median: float) -> int:
    s = skala()
    breite = max(1e-6, AEHNLICH_BREITE * (s["mood_ceil"] - s["mood_floor"]))
    inhalt = max(0.0, min(1.0, (cos - median) / breite))
    g1 = {str(g).lower() for g in basis.get("genres") or []}
    g2 = {str(g).lower() for g in it.get("genres") or []}
    genres = len(g1 & g2) / len(g1 | g2) if (g1 | g2) else 0.0
    if set(basis.get("collection_ids") or []) & set(it.get("collection_ids") or []):
        menschen = 1.0
    elif set(basis.get("directors") or []) & set(it.get("directors") or []):
        menschen = 0.7
    elif len(set((basis.get("actors") or [])[:AEHNLICH_HAUPTROLLEN])
             & set((it.get("actors") or [])[:AEHNLICH_HAUPTROLLEN])) >= 2:
        menschen = 0.4
    else:
        menschen = 0.0
    a, b, c = AEHNLICH_GEWICHTE
    return int(round(100 * (a * inhalt + b * genres + c * menschen)))


@sichtbarkeit.mit_sicht
def similar_to(user_id: int, movie_id: str, k: int = 12) -> dict:
    """Aehnliche Filme mit eigener Prozentskala (siehe AEHNLICH_*), bevorzugt
    ungesehene. Nur Filme: die Liste steht unter "Aehnliche Filme" und
    verlinkt auf Filmseiten."""
    profile = build_profile(user_id)
    seen = profile["seen_ids"]
    sicht = sichtbarkeit.laden(user_id)

    base = _load_movie(movie_id)
    if not base or not sicht.film(movie_id):
        return {"movie_id": movie_id, "similar": [], "unseen_only": []}

    from embeddings import titel_aehnlichkeiten
    sims = titel_aehnlichkeiten(movie_id)
    if not sims:
        # Ohne gespeicherten Vektor (noch nicht eingebettet): die alte Suche.
        return _similar_to_alt(user_id, movie_id, k, profile, sicht, base)

    with get_session() as s:
        film_ids = set(s.exec(select(Movie.id)).all())
    verborgen = sicht.verborgen()
    filmwerte = {i: c for i, c in sims.items() if i in film_ids}
    werte = sorted(filmwerte.values())
    median = werte[len(werte) // 2] if werte else 0.0
    _hidden = dismissed_ids(user_id)
    fenster = max(k * 4, 40)

    def kandidaten(ohne: set[str]) -> list[dict]:
        beste = sorted(((c, i) for i, c in filmwerte.items() if i not in ohne),
                       reverse=True)[:fenster]
        return sicht.filtern(_hydrate([{"movie_id": i, "score": round(c, 3)} for c, i in beste]))

    basis = _hydrate([{"movie_id": movie_id, "score": 1.0}])[0]

    def bewerten(items: list[dict]) -> list[dict]:
        for it in items:
            it["aehnlich"] = _aehnlich_prozent(basis, it, it["score"], median)
            if set(basis.get("collection_ids") or []) & set(it.get("collection_ids") or []):
                it["collection_boost"] = True
        items = [it for it in items if it["aehnlich"] >= AEHNLICH_MIN]
        items.sort(key=lambda it: (it["aehnlich"], it["score"]), reverse=True)
        return items

    alle = bewerten(kandidaten(set(verborgen)))
    unseen = bewerten(kandidaten(set(verborgen) | seen | _hidden))
    diverse = _pick_diverse(unseen, n=k) if len(unseen) >= k else unseen
    diverse.sort(key=lambda it: (it["aehnlich"], it["score"]), reverse=True)
    _passung_setzen(user_id, (*alle[:k], *diverse))
    return {
        "movie_id": movie_id,
        "base_name": base.name,
        "similar": alle[:k],
        "unseen_only": diverse,
    }


def mit_passung(user_id: int, daily: dict) -> dict:
    """Tagesauswahl mit Passung (0-100) am Film des Tages und an den
    Vorschlaegen, fuer die Pille auf der Startseite.

    Beim Ausliefern statt beim Bauen: so gilt auch fuer einen Stand aus dem
    Zwischenspeicher das aktuelle Profil, und gespeichert wird nichts davon.
    Flache Kopien, damit der Zwischenspeicher unveraendert bleibt. Wo die
    Aehnlichkeit fehlt (Profil oder Vektor noch nicht da), bleibt das Feld
    weg — lieber keine Zahl als eine erfundene."""
    if not isinstance(daily, dict):
        return daily
    out = dict(daily)
    fod = daily.get("film_of_day")
    out["film_of_day"] = dict(fod) if isinstance(fod, dict) else fod
    out["thematic"] = [dict(x) for x in (daily.get("thematic") or []) if isinstance(x, dict)]
    out["exploration"] = [dict(x) for x in (daily.get("exploration") or []) if isinstance(x, dict)]
    items = [x for x in (out["film_of_day"], *out["thematic"], *out["exploration"])
             if isinstance(x, dict) and x.get("movie_id")]
    # Auch schon gespeicherte KI-Saetze ohne Listennamen ("(Herz-Liste)"),
    # siehe texte.begruendung_saeubern — sonst stuenden sie bis zum naechsten
    # Tageslauf weiter da.
    if out.get("llm_reason"):
        out["llm_reason"] = texte.begruendung_saeubern(out["llm_reason"]) or None
    for x in items:
        x.pop("match_score", None)
        for feld in ("curator_reason", "exploration_reason"):
            if x.get(feld):
                x[feld] = texte.begruendung_saeubern(x[feld]) or None
    if items:
        _passung_setzen(user_id, items)
    return out


def woche_mit_passung(user_id: int, woche: dict) -> dict:
    """Serie der Woche mit echter Passung (siehe mit_passung); ohne
    Aehnlichkeit None statt der frueheren festen 50."""
    if not isinstance(woche, dict):
        return woche
    out = dict(woche)
    serie = woche.get("series")
    out["match_score"] = None
    if isinstance(serie, dict) and serie.get("movie_id"):
        probe = {"movie_id": serie["movie_id"]}
        _passung_setzen(user_id, [probe])
        out["match_score"] = probe.get("match_score")
    return out


def _passung_setzen(user_id: int, items) -> None:
    try:
        from embeddings import profile_all_similarities, passung_prozent
        sims = profile_all_similarities(user_id)
    except Exception:
        sims = {}
    for it in items:
        sim = sims.get(it["movie_id"])
        if sim is not None:
            it["match_score"] = passung_prozent(sim)


def _similar_to_alt(user_id: int, movie_id: str, k: int, profile: dict, sicht, base) -> dict:
    """Rueckfall ohne gespeicherten Vektor des Ausgangsfilms: Vektorsuche mit
    seinem Text, Reihen-Bonus, keine eigene Prozentzahl. Der verborgene
    Ausgangsfilm ist schon in similar_to abgefangen."""
    seen = profile["seen_ids"]

    base_collections = set(
        c for c in (base.collection_ids or "").split(",") if c)

    # Pull generous candidate set, then re-rank with collection bonus
    raw = search_similar(movie_id, k=max(k * 3, 30), exclude_ids=sicht.verborgen())
    hydrated = [it for it in sicht.filtern(_hydrate(raw)) if it.get("media_type") == "movie"]

    # Apply collection boost for unseen movies
    for it in hydrated:
        cols = set(it.get("collection_ids") or [])
        if cols & base_collections and it["movie_id"] not in seen:
            it["score"] = round(min(1.0, it["score"] * (1 + COLLECTION_BOOST)), 3)
            it["collection_boost"] = True

    hydrated.sort(key=lambda x: x["score"], reverse=True)

    _hidden = dismissed_ids(user_id)
    # Ungesehene aus einer eigenen Suche, die Gesehenes und Ausgeblendetes
    # gar nicht erst holt. Vorher kamen sie aus denselben 30 Treffern - bei
    # 130 gesehenen Filmen waren die echten Nachbarn fast alle schon gesehen,
    # und uebrig blieben Reste ("Verschwoerung" -> Doctor Strange, Spy).
    raw_neu = search_similar(movie_id, k=max(k * 3, 30),
                             exclude_ids=sicht.verborgen() | seen | _hidden)
    unseen = [it for it in sicht.filtern(_hydrate(raw_neu)) if it.get("media_type") == "movie"]
    for it in unseen:
        cols = set(it.get("collection_ids") or [])
        if cols & base_collections:
            it["score"] = round(min(1.0, it["score"] * (1 + COLLECTION_BOOST)), 3)
            it["collection_boost"] = True
    unseen.sort(key=lambda x: x["score"], reverse=True)
    diverse = _pick_diverse(unseen, n=k) if len(unseen) >= k else unseen
    # Die Rohaehnlichkeit Film-zu-Film liegt bei allen Titeln dicht beieinander
    # (im Test 67-68 %) und taugt nicht als Prozentzahl. Angezeigt wird die
    # Passung zum eigenen Profil, wie auf allen anderen Karten.
    try:
        from embeddings import profile_all_similarities, passung_prozent
        sims = profile_all_similarities(user_id)
    except Exception:
        sims = {}
    for it in (*hydrated, *diverse):
        sim = sims.get(it["movie_id"])
        if sim is not None:
            it["match_score"] = passung_prozent(sim)

    return {
        "movie_id": movie_id,
        "base_name": base.name,
        "similar": hydrated[:k],
        "unseen_only": diverse,
    }


# ---------------------------------------------------------------------------
# Mood search
# ---------------------------------------------------------------------------
# Schwelle und Prozent-Abbildung kommen je Einbettungsmodell aus
# embeddings.skala() (mood_min, mood_floor, mood_ceil; Begruendung oben in
# dieser Datei), die Reihen-Regel aus MOOD_MAX_REIHE_AM_STUECK.


def _mood_reihenfolge(items: list[dict], n: int) -> list[dict]:
    """Strikt nach Aehnlichkeit absteigend — Vielfalt nur als Nebenbedingung.

    Vorher lieferte `_pick_diverse` die Reihenfolge, und die richtet sich nach
    Genre-/Dekaden-Quoten statt nach der Frage. Im Test kam dabei "… 61, 60,
    84 …" heraus: der beste Treffer stand an dritter Stelle. Die Passung zur
    SUCHE entscheidet jetzt die Rangfolge.

    Einzige Nebenbedingung: hoechstens ``MOOD_MAX_REIHE_AM_STUECK`` Titel
    derselben Reihe direkt hintereinander. Gibt es keinen Titel aus einer
    anderen Reihe, bleibt es bei der Rangfolge — Passung schlaegt Vielfalt,
    und kein Treffer wird deswegen ganz nach hinten geschoben.
    """
    if n <= 0 or not items:
        return []
    # ``rang`` setzt _genre_gewichten; ohne ihn gilt der Rohwert.
    pool = sorted(items, key=lambda it: it.get("rang", it.get("score") or 0),
                  reverse=True)
    out: list[dict] = []
    letzte_reihe: set[str] = set()   # Collection-IDs des zuletzt genommenen Titels
    am_stueck = 0

    while pool and len(out) < n:
        wahl = 0
        if am_stueck >= MOOD_MAX_REIHE_AM_STUECK and letzte_reihe:
            # Naechstbesten Titel suchen, der NICHT aus derselben Reihe kommt.
            for i, c in enumerate(pool):
                if not (set(c.get("collection_ids") or []) & letzte_reihe):
                    wahl = i
                    break
        c = pool.pop(wahl)
        reihen = set(c.get("collection_ids") or [])
        am_stueck = am_stueck + 1 if (reihen and reihen & letzte_reihe) else 1
        letzte_reihe = reihen
        out.append(c)
    return out


# ---------------------------------------------------------------------------
# Woerter aus der Anfrage in Titel und Handlung (Testbericht: "Bankraub")
# ---------------------------------------------------------------------------
# Das Einbettungsmodell sieht die Anfrage als Ganzes. Ein seltenes Sachwort
# ("Bankraub", "U-Boot", "Zeitreise") geht darin oft unter, obwohl es in der
# Handlung woertlich steht. Deshalb zusaetzlich zur Vektorsuche:
#   * Inhaltswoerter: Woerter der Anfrage ab vier Buchstaben, die kein
#     Fuellwort, kein Genre-Wort und kein allgemeines Wort sind.
#   * Selten muss es sein: steht ein Wort in mehr als INHALT_HAEUFIG der
#     Titel ("spannend", "Geschichte"), sagt es nichts und zaehlt nicht
#     (mindestens INHALT_HAEUFIG_MIN Titel sind immer erlaubt).
#   * Zusammengesetzte Woerter auch in Teilen ("Bankraub" -> "Raub", "Bank"),
#     schwaecher gewichtet - deutsche Handlungstexte sagen selten genau das
#     Wort aus der Anfrage.
#   * Bonus auf den Rohwert in Skalenbreiten wie beim Genre-Wort: ein
#     Volltreffer hebt um INHALT_BONUS Skalenbreiten, ein Teiltreffer um
#     INHALT_TEIL davon.
#   * Titel mit Volltreffer ausserhalb des Suchfensters werden dazugeholt
#     (mit ihrer echten Aehnlichkeit, embeddings.text_scores).
INHALT_MIN_LAENGE = 4
INHALT_HAEUFIG = 0.04
# Kleine Bibliotheken: so viele Titel darf ein Begriff immer treffen (bei
# 60 Titeln waeren 4 % nur zwei).
INHALT_HAEUFIG_MIN = 3
INHALT_BONUS = 0.5
INHALT_TEIL = 0.6
INHALT_NACHHOLEN = 30
_INHALT_ALLGEMEIN = frozenset({
    "film", "filme", "filmen", "films", "movie", "movies", "serie", "serien", "series", "show",
    "shows", "folge", "folgen", "episode", "episoden", "staffel", "titel", "geschichte", "story",
    "stories", "etwas", "irgendwas", "jemand", "leute", "menschen", "people", "welt", "world",
    "zeit", "time", "leben", "life", "heute", "today", "abend", "evening",
})
_INHALT_ENDUNGEN = ("ern", "en", "er", "es", "e", "n", "s")
_katalog_speicher: tuple[float, list[tuple[str, str, str]]] | None = None
_KATALOG_FRIST_S = 300.0


def _katalog_texte() -> list[tuple[str, str, str]]:
    """(id, "movie"/"series", "titel\\nhandlung\\ntagline" klein) aller Titel,
    fuenf Minuten zwischengespeichert - die Liste waechst nur beim Abgleich."""
    global _katalog_speicher
    import time
    jetzt = time.monotonic()
    sp = _katalog_speicher
    if sp is not None and jetzt - sp[0] < _KATALOG_FRIST_S:
        return sp[1]
    from database import Series
    with get_session() as s:
        liste = [(m.id, "movie", f"{m.name}\n{m.overview or ''}\n{m.tagline or ''}".lower())
                 for m in s.exec(select(Movie)).all()]
        liste += [(x.id, "series", f"{x.name}\n{x.overview or ''}\n{x.tagline or ''}".lower())
                  for x in s.exec(select(Series)).all()]
    _katalog_speicher = (jetzt, liste)
    return liste


def _katalog_verwerfen() -> None:
    global _katalog_speicher
    _katalog_speicher = None


def _wortanfang(begriff: str) -> re.Pattern:
    return re.compile(r"(?<![\wäöüß])" + re.escape(begriff))


def _stamm(wort: str) -> str:
    for e in _INHALT_ENDUNGEN:
        if wort.endswith(e) and len(wort) - len(e) >= INHALT_MIN_LAENGE:
            return wort[:-len(e)]
    return wort


def inhaltswoerter(text: Optional[str]) -> list[str]:
    """Die Inhaltswoerter einer Anfrage (klein, ohne Doppelte)."""
    from embeddings import _DE_STOPWORDS, _EN_STOPWORDS
    out: list[str] = []
    for w in _WORT.findall((text or "").lower()):
        if (len(w) < INHALT_MIN_LAENGE or w.isdigit() or w in _OHNE_INHALT
                or w in _DE_STOPWORDS or w in _EN_STOPWORDS or w in _INHALT_ALLGEMEIN
                or genres_aus_text(w) or w in out):
            continue
        out.append(w)
    return out


def _begriffe(wort: str, katalog: list[tuple[str, str, str]]) -> list[tuple[re.Pattern, float]]:
    """Suchbegriffe zu einem Inhaltswort: das Wort (Stamm) voll gewichtet,
    bei Zusammensetzungen die Teile schwaecher. Nur seltene Begriffe."""
    n = max(1, len(katalog))

    def selten(begriff: str) -> Optional[re.Pattern]:
        muster = _wortanfang(begriff)
        df = sum(1 for _i, _t, text in katalog if muster.search(text))
        return muster if 0 < df <= max(INHALT_HAEUFIG_MIN, INHALT_HAEUFIG * n) else None

    out: list[tuple[re.Pattern, float]] = []
    voll = selten(_stamm(wort))
    if voll:
        out.append((voll, 1.0))
    # Teile: jede Trennstelle, an der beide Seiten mindestens vier Buchstaben
    # haben; genommen wird ein Teil nur, wenn er selbst selten vorkommt.
    if len(wort) >= 2 * INHALT_MIN_LAENGE:
        gesehen = set()
        for i in range(INHALT_MIN_LAENGE, len(wort) - INHALT_MIN_LAENGE + 1):
            for teil in (wort[:i], _stamm(wort[i:])):
                if teil in gesehen or teil in _INHALT_ALLGEMEIN or genres_aus_text(teil):
                    continue
                gesehen.add(teil)
                m = selten(teil)
                if m:
                    out.append((m, INHALT_TEIL))
    return out


def _inhalt_vorbereiten(suchtext: str) -> list[list[tuple[re.Pattern, float]]]:
    katalog = _katalog_texte()
    return [b for b in (_begriffe(w, katalog) for w in inhaltswoerter(suchtext)) if b]


def _inhalt_anteil(text: str, begriffe: list[list[tuple[re.Pattern, float]]]) -> float:
    """0..1: wie viel der Anfrage woertlich im Text steht (je Wort der beste
    Begriff, ueber die Woerter summiert, hoechstens 1)."""
    summe = 0.0
    for je_wort in begriffe:
        summe += max((g for m, g in je_wort if m.search(text)), default=0.0)
    return min(1.0, summe)


def _inhalt_nachholen(begriffe, vorhanden: set[str], media_type: Optional[str],
                      verborgen) -> list[str]:
    """IDs mit Volltreffer, die nicht im Suchfenster lagen."""
    if not begriffe:
        return []
    voll = [[(m, g) for m, g in je if g >= 1.0] for je in begriffe]
    voll = [je for je in voll if je]
    if not voll:
        return []
    weg = set(verborgen or ()) | vorhanden
    out = []
    for i, typ, text in _katalog_texte():
        if i in weg or (media_type in ("movie", "series") and typ != media_type):
            continue
        if _inhalt_anteil(text, voll) > 0:
            out.append(i)
            if len(out) >= INHALT_NACHHOLEN:
                break
    return out


def _inhalt_gewichten(items: list[dict], begriffe) -> None:
    """Erhoeht ``wert`` und ``rang`` (siehe _genre_gewichten) um den
    Inhaltsbonus; ``inhalt_treffer`` = Anteil 0..1."""
    if not begriffe:
        return
    texte_nach_id = {i: text for i, _t, text in _katalog_texte()}
    s = skala()
    breite = max(0.0, s["mood_ceil"] - s["mood_floor"])
    for it in items:
        text = texte_nach_id.get(it["movie_id"])
        if text is None:   # Folge o. Ae.: Titel und Handlung aus dem Eintrag
            text = f"{it.get('name') or ''}\n{it.get('overview') or ''}".lower()
        anteil = _inhalt_anteil(text, begriffe)
        it["inhalt_treffer"] = round(anteil, 2)
        if anteil:
            bonus = INHALT_BONUS * breite * anteil
            it["wert"] = it.get("wert", it.get("score") or 0) + bonus
            it["rang"] = it.get("rang", it.get("score") or 0) + bonus


@sichtbarkeit.mit_sicht
def by_mood(user_id: int, mood: str, k: int = 12,
            media_type: str | None = None,
            max_age: Optional[int] = None,
            sprache: Optional[str] = None) -> dict:
    """Freitext-Suche nach Stimmung.

    ``max_age`` ist ein HARTER Altersfilter (Hoechstalter in Jahren). Wird er
    nicht uebergeben, erkennt `altersgrenze_aus_text` Kinder-Anfragen selbst —
    ohne Modellaufruf und ohne zusaetzliche Frage in der Oberflaeche.

    ``results`` kann leer sein: taucht kein Treffer ueber ``mood_min`` der
    Skala (embeddings.skala) auf, wird lieber nichts gezeigt als Rauschen mit
    Prozentzahl. ``hinweis`` traegt dann den Grund fuer die Oberflaeche
    (in der Sprache ``sprache``, ohne Angabe die der Anfrage).
    """
    if max_age is None:
        max_age = altersgrenze_aus_text(mood)

    profile = build_profile(user_id)
    seen = profile["seen_ids"]
    # Mit Altersfilter muss das Fenster groesser sein, sonst siebt er die
    # Trefferliste leer: bei Hoechstalter 6 sind nur rund ein Viertel der
    # Bibliothek zulaessig, und davon geht das Gesehene noch ab — aus 36
    # geholten Kandidaten blieben gemessen drei Vorschlaege.
    gefragt = genres_aus_text(mood)
    verneint = genres_verneint(mood)
    # No-Go-Genres aus dem Kennenlernen wirken wie "kein ..." in der Anfrage -
    # ausser die Person fragt gerade ausdruecklich nach dem Genre.
    import kennenlernen
    verneint = verneint | (kennenlernen.nogos(user_id) - gefragt)
    # Auch bei einem Genre-Wort braucht es das grosse Fenster: die passenden
    # Titel liegen dann oft weiter hinten (Interstellar erst auf Platz 7).
    # Ebenso bei einem ausgeschlossenen Genre, das die Liste ausduennt.
    fenster = (max(k * 3, 30) if max_age is None and not gefragt and not verneint
               else max(k * 12, 120))
    # Verborgene Titel (und bei Suchen mit Folgen deren Folgen) schon in der
    # Suche ueberspringen, damit das Fenster gleich gross bleibt.
    sicht = sichtbarkeit.laden(user_id)
    # Das Fenster waechst um die Zahl gesehener Titel (wie bei der
    # Tagesauswahl): im Fenster von 36 Treffern standen sonst vor allem
    # gesehene, und "spannender Film ueber einen Bankraub" fand Ocean's 8
    # nicht. Gesehenes bleibt im Fenster - fuer den Rueckfall weiter unten
    # ("kandidaten = unseen or hydrated").
    fenster += len(seen)
    # Ausgeschlossenes ("aber kein Krimi") vor der Suche heraus: das
    # Einbettungsmodell versteht kein "nicht" (ohne_verneintes). Bleibt danach
    # nichts Suchbares ("bitte nichts Lustiges"), entscheidet der Geschmack.
    suchtext = ohne_verneintes(mood)
    nach_profil = suchtext != mood and not hat_inhalt(suchtext)
    verborgen = sicht.verborgen(folgen=media_type in ("any", "episode"))
    begriffe: list = []
    if nach_profil:
        raw = _nach_geschmack(user_id, fenster, media_type, verborgen)
    else:
        anfrage = normalize_user_query(suchtext)
        raw = search_by_text(anfrage, k=fenster,
                             media_type=media_type, exclude_ids=verborgen)
        # Woerter der Anfrage, die woertlich in Titel/Handlung stehen
        # (Testbericht: "Bankraub" fand Ocean's 8 nicht). Titel mit so einem
        # Treffer kommen auch von ausserhalb des Fensters dazu.
        try:
            begriffe = _inhalt_vorbereiten(suchtext)
            if media_type != "episode":
                dazu = _inhalt_nachholen(begriffe, {r["movie_id"] for r in raw},
                                         media_type, verborgen)
                if dazu:
                    from embeddings import text_scores
                    werte = text_scores(anfrage, dazu)
                    raw = raw + [{"movie_id": i, "score": w} for i, w in werte.items()]
        except Exception as e:
            log.warning("Inhaltswoerter der Stimmungssuche: %s", e)
            begriffe = []
    hydrated = sicht.filtern(_hydrate(raw))

    # Altersfilter zuerst, damit auch der Rueckfall auf gesehene Titel weiter
    # unten nichts wieder hereinlaesst, was gerade aussortiert wurde.
    if max_age is not None:
        hydrated = [it for it in hydrated if _erlaubt_bis_alter(it, max_age)]
    hydrated = ohne_genres(hydrated, verneint)
    # Dokus ueber reale Verbrechen nur, wenn jemand nach Dokus fragt.
    from inhaltsfilter import ohne_heikles, doku_gefragt
    hydrated = ohne_heikles(hydrated, erlaubt=bool(gefragt & _DOKU_GENRES) or doku_gefragt(mood))

    _hidden = dismissed_ids(user_id)
    unseen = [it for it in hydrated
              if it["movie_id"] not in seen and it["movie_id"] not in _hidden]
    # Hat der Nutzer alles Passende schon gesehen, sind gesehene Titel immer
    # noch eine bessere Antwort als eine leere Liste.
    kandidaten = unseen or hydrated
    _genre_gewichten(kandidaten, gefragt)
    _inhalt_gewichten(kandidaten, begriffe)
    ungefaehr = False
    if nach_profil:
        # Die Prozentzahl der Stimmungssuche misst die Naehe zur Anfrage -
        # die gibt es hier nicht. Also keine Zahl, nur die Reihenfolge.
        ergebnisse = _mood_reihenfolge(kandidaten, k)
        for it in ergebnisse:
            it["relevanz"] = None
    else:
        # Erst die Schwelle, dann Reihenfolge und Anzahl: sonst belegten
        # Genre-Treffer unter der Schwelle Plaetze und fielen danach heraus.
        ergebnisse = _mood_reihenfolge(_scale_mood_scores(kandidaten), k)
        if not ergebnisse and kandidaten:
            # Nichts ueber der Schwelle: statt einer leeren Liste die
            # naechsten Treffer, ehrlich als ungefaehr gekennzeichnet und ohne
            # Prozentzahl (wie bei "Gemeinsam schauen"). Mit Genre-Wort die
            # Titel dieses Genres, sofern es welche gibt.
            pool = [it for it in kandidaten if it.get("genre_treffer")] if gefragt else []
            if not pool:
                pool = sorted(kandidaten, key=lambda it: it.get("wert", it.get("score") or 0),
                              reverse=True)[:MOOD_RUECKFALL]
            ergebnisse = _mood_reihenfolge(pool, k)
            for it in ergebnisse:
                it["relevanz"] = None
            ungefaehr = bool(ergebnisse)
    # Lag Passendes ueber der Schwelle, das die Person schon gesehen hat? Dann
    # sagt der Hinweis das, statt nur "nichts trifft genau" (wie "kennt schon
    # jemand" bei Gemeinsam schauen). Vorschlaege bleiben die ungesehenen.
    schon_gesehen = False
    if ungefaehr and kandidaten is unseen:
        gesehen = [dict(it) for it in hydrated
                   if it["movie_id"] in seen and it["movie_id"] not in _hidden]
        _genre_gewichten(gesehen, gefragt)
        _inhalt_gewichten(gesehen, begriffe)
        schon_gesehen = bool(_scale_mood_scores(gesehen))

    # Starke Treffer, die die Person schon kennt (Nachtest 03.12.2026: "Keiner
    # der vier Ocean's-Filme ist dabei" - drei davon hatte sie gesehen, und
    # die Suche zeigt nur Ungesehenes). Die Oberflaeche nennt sie unter den
    # Vorschlaegen als "Kennst du schon". Nur mit dem gefragten Genre und ab
    # MOOD_BEKANNT_AB: sonst stand auf "gruseliger Horrorfilm" The Dark Knight.
    bekannt: list[dict] = []
    if ergebnisse and not nach_profil and kandidaten is unseen:
        ges = [dict(it) for it in hydrated
               if it["movie_id"] in seen and it["movie_id"] not in _hidden
               and it.get("media_type") in ("movie", "series")]
        _genre_gewichten(ges, gefragt)
        _inhalt_gewichten(ges, begriffe)
        # Sagt der Hinweis schon "Was genau dazu passt, hast du schon
        # gesehen", reicht jeder Treffer ueber der Schwelle der Suche.
        ab = 0 if ungefaehr else MOOD_BEKANNT_AB
        stark = [it for it in _scale_mood_scores(ges)
                 if it["relevanz"] >= ab and (not gefragt or it.get("genre_treffer"))]
        stark.sort(key=lambda it: it.get("rang", it.get("score") or 0), reverse=True)
        bekannt = [{"movie_id": it["movie_id"], "name": it["name"], "year": it.get("year"),
                    "media_type": it.get("media_type")} for it in stark[:MOOD_BEKANNT_MAX]]

    hinweis = ""
    if not ergebnisse:
        if max_age is not None and not hydrated:
            hinweis = _t("hinweis_alter", sprache)
        else:
            hinweis = _t("hinweis_treffer", sprache)
    elif nach_profil:
        hinweis = _t("hinweis_profil", sprache)
    elif ungefaehr:
        hinweis = _t("hinweis_gesehen_ungefaehr" if schon_gesehen else "hinweis_ungefaehr", sprache)

    return {
        "mood": mood,
        "max_age": max_age,
        "genres": sorted(gefragt),
        "results": ergebnisse,
        "hinweis": hinweis,
        # Woran die Liste gemessen ist: "ungefaehr" = naechste Treffer unter
        # der Schwelle, "nach_profil" = nur Geschmack (nichts Suchbares uebrig).
        "ungefaehr": ungefaehr,
        "nach_profil": nach_profil,
        "bekannt": bekannt,
    }


def _nach_geschmack(user_id: int, n: int, media_type: Optional[str],
                    verborgen: set) -> list[dict]:
    """Die ``n`` Titel, die am besten zum Geschmack passen - als Ersatz fuer
    eine Vektorsuche, wenn die Anfrage nur ausschliesst ("bitte nichts
    Lustiges"). Gleiche Form wie search_by_text (movie_id, score). Folgen
    nie: ohne Suchwort gibt es keinen Grund fuer eine einzelne Folge."""
    from embeddings import profile_all_similarities
    try:
        sims = profile_all_similarities(user_id)
    except Exception as e:
        log.warning("Passungswerte fuer die Stimmungssuche nicht verfuegbar: %s", e)
        return []
    from database import Series
    with get_session() as s:
        filme = set() if media_type == "series" else set(s.exec(select(Movie.id)).all())
        serien = set() if media_type == "movie" else set(s.exec(select(Series.id)).all())
    erlaubt = (filme | serien) - set(verborgen or ())
    beste = sorted(((sim, i) for i, sim in sims.items() if i in erlaubt), reverse=True)[:n]
    return [{"movie_id": i, "score": sim} for sim, i in beste]


def _scale_mood_scores(items: list[dict]) -> list[dict]:
    """Schwache Treffer wegwerfen und den Rest ABSOLUT in Prozent umrechnen.

    Vorher wurde die Spanne der jeweiligen Anfrage auf 60-100 gedehnt. Lagen
    alle Treffer innerhalb von drei Prozent Rohabstand — der Normalfall bei
    deutschen Anfragen an nomic-embed-text —, wurde daraus "100 %" fuer den
    besten Zufallstreffer. Die Prozentzahl behauptete einen Unterschied, den
    es nicht gab.

    Jetzt: alles unter ``mood_min`` fliegt raus, der Rest wird gegen die feste
    Skala ``mood_floor``..``mood_ceil`` gerechnet. Bleibt nichts uebrig, ist
    das Ergebnis eine LEERE Liste — der Aufrufer meldet "keine guten Treffer".
    ``score`` bleibt in jedem Fall der Rohwert.

    Die drei Werte kommen bei jedem Aufruf aus embeddings.skala(), weil sie
    am Einbettungsmodell haengen und das im Admin-Bereich wechseln kann.
    """
    if not items:
        return []
    s = skala()
    # ``wert`` = Rohwert plus Genre-Bonus (siehe _genre_gewichten).
    stark = [it for it in items if it.get("wert", it.get("score") or 0) >= s["mood_min"]]
    if not stark:
        return []
    spanne = s["mood_ceil"] - s["mood_floor"]
    for it in stark:
        roh = it.get("wert", it.get("score") or 0)
        anteil = 1.0 if spanne <= 0 else (roh - s["mood_floor"]) / spanne
        it["relevanz"] = int(round(max(0.0, min(1.0, anteil)) * 100))
    return stark


# ---------------------------------------------------------------------------
# Quiz / Discover (Phase 9) — questionnaire → recommendation without typing
# ---------------------------------------------------------------------------

# Map discrete answers → vector-query fragments (English, for nomic). Profile
# preferences still mix in via the final query string.
_MOOD_MAP = {
    "relaxed":   "calm gentle heartwarming feel-good ruhig gemuetlich warmherzig leise wohlfuehlen",
    "exciting":  "thrilling action-packed adrenaline suspenseful spannend rasant packend nervenaufreibend",
    "thoughtful":"thought-provoking profound contemplative drama nachdenklich tiefgruendig ruhig erzaehlt",
    "funny":     "hilarious lighthearted comedy witty amusing lustig komisch albern humorvoll",
}
_FAMILIARITY_MAP = {
    "classic":    "classic timeless acclaimed",
    "unseen":     "",  # no query bias; enforced via filter below
    "surprise":   "unexpected unusual hidden gem",
    "recent":     "new release",
}
_COMPANY_MAP = {
    "alone":   "introspective immersive",
    "partner": "romantic relationship warm",
    "friends": "crowd-pleaser group-friendly entertaining",
    "kids":    "family friendly animated adventure for children",
    "teens":   "family friendly adventure coming-of-age",
}
# "Mit Kindern" / "Mit Jugendlichen" setzen eine harte Altersgrenze — die
# Antwort ist mehr als eine Stimmung (Testbericht).
_COMPANY_MAX_AGE = {"kids": 6, "teens": 12}


# Anteil der Stimmung an Auswahl und Zahl (Rest: Profil).
QUIZ_STIMMUNG = 0.6
# Die Abfrage des Assistenten ist eine Wortreihe ("calm gentle heartwarming
# ..."), kein Satz - ihre Werte liegen anders als bei der Stimmungssuche.
# Gemessen am 24.11.2026 mit bge-m3 ueber alle Stimmungen und Begleitungen:
# bester Treffer 0,43-0,56, 60. Treffer 0,37-0,48. Die Skala liegt deshalb
# etwas tiefer und breiter als die der Stimmungssuche, in deren Skalenbreiten
# angegeben, damit sie mit dem Einbettungsmodell mitgeht:
# 0 % = mood_floor - 0,4 Breiten, 100 % = mood_ceil + 0,1 Breiten
# (bge-m3: 0,40 bis 0,55).
QUIZ_UNTEN = 0.4
QUIZ_OBEN = 0.1

# Qualitaet (Nachtest 03.12.2026): auf "lustig + mit Kindern" kamen Herbie
# (5,9), 7 Zwerge (5,5) und Cars 2 (6,2), Paddington (7,1-7,5) gar nicht.
# Der Rang kannte nur Stimmung und Profil. Jetzt:
#   * Titel unter QUIZ_MIN_WERTUNG fallen heraus, solange danach noch genug
#     uebrig sind (ohne Wertung: bleiben);
#   * die Wertung geht mit QUIZ_QUALITAET in den Rang ein, linear von
#     QUIZ_WERTUNG_MITTE - QUIZ_WERTUNG_BREITE (-1) bis + QUIZ_WERTUNG_BREITE (+1);
#   * passt ein Genre zur Stimmung (lustig -> Komoedie), gibt es
#     QUIZ_GENRE_BONUS dazu - auf "lustig" stand sonst "Epic" (Abenteuer,
#     Animation) oben, ganz ohne Komoedie.
# Die angezeigte Zahl bleibt Stimmung + Profil: die Wertung steht als Stern
# ohnehin auf der Karte.
QUIZ_MIN_WERTUNG = 6.0
QUIZ_QUALITAET = 0.15
QUIZ_WERTUNG_MITTE = 6.5
QUIZ_WERTUNG_BREITE = 1.5
QUIZ_GENRE_BONUS = 0.06
_QUIZ_STIMMUNG_GENRES = {
    "funny": {"komödie"},
    "exciting": {"action", "thriller", "abenteuer", "krimi"},
    "thoughtful": {"drama", "dokumentarfilm", "historie"},
}
# Mit Altersgrenze bleibt nur ein Teil der Bibliothek uebrig (bei 6 Jahren
# rund ein Viertel); aus 60 Kandidaten wurden so 42, und Paddington lag nicht
# im Fenster. Wie bei der Stimmungssuche (by_mood) groesser.
QUIZ_FENSTER = 60
QUIZ_FENSTER_ALTER = 160


def _quiz_qualitaet(m: dict) -> float:
    """-1..1 aus der Community-Wertung, 0 ohne Wertung."""
    w = m.get("rating")
    if not w:
        return 0.0
    return max(-1.0, min(1.0, (float(w) - QUIZ_WERTUNG_MITTE) / QUIZ_WERTUNG_BREITE))


def _quiz_bewerten(user_id: int, items: list[dict],
                   mood: Optional[str] = None) -> dict[str, tuple[float, int, int]]:
    """Je Titel (Rang, Stimmung %, Profil %). Der Rang nutzt die Stimmung
    unbeschnitten, damit sie auch unterhalb von 0 % noch sortiert; dazu
    Wertung und Stimmungs-Genre (siehe QUIZ_QUALITAET)."""
    from embeddings import profile_all_similarities, passung_prozent
    from jellyfin import translate_genre
    s = skala()
    breite = max(1e-6, s["mood_ceil"] - s["mood_floor"])
    unten = s["mood_floor"] - QUIZ_UNTEN * breite
    oben = s["mood_ceil"] + QUIZ_OBEN * breite
    try:
        sims = profile_all_similarities(user_id)
    except Exception as e:
        log.warning("Entdecken: Profilwerte nicht verfuegbar: %s", e)
        sims = {}
    passende = _QUIZ_STIMMUNG_GENRES.get(mood or "", set())
    out = {}
    for m in items:
        lin = ((m.get("score") or 0) - unten) / (oben - unten)
        stimmung = int(round(max(0.0, min(1.0, lin)) * 100))
        sim = sims.get(m["movie_id"])
        profil = 50 if sim is None else passung_prozent(sim)
        rang = QUIZ_STIMMUNG * lin + (1 - QUIZ_STIMMUNG) * profil / 100
        rang += QUIZ_QUALITAET * _quiz_qualitaet(m)
        if passende and {translate_genre(g).lower() for g in m.get("genres") or []} & passende:
            rang += QUIZ_GENRE_BONUS
        out[m["movie_id"]] = (rang, stimmung, profil)
    return out


@sichtbarkeit.mit_sicht
def quiz_recommend(user_id: int, answers: dict, n: int = 3,
                   max_age: Optional[int] = None,
                   sprache: Optional[str] = None) -> dict:
    """Answer dict keys: mood, time_bucket, familiarity, company, genre.

    - ``time_bucket``: "short" (<90), "medium" (~120), "any"
    - ``familiarity``: "classic" (seen before OK), "unseen" (only new), "surprise"
    - ``genre``: optional; "any" or omitted for no filter
    - ``max_age``: HARTER Altersfilter (Hoechstalter in Jahren), optional.

    Der Assistent selbst stellt bewusst KEINE Alters-Frage — ``max_age`` kommt
    von aussen (z. B. aus dem Chat) oder bleibt leer.
    """
    mood = answers.get("mood") or "exciting"
    time_bucket = answers.get("time_bucket") or "any"
    familiarity = answers.get("familiarity") or "surprise"
    company = answers.get("company") or "alone"
    if company in _COMPANY_MAX_AGE:
        grenze = _COMPANY_MAX_AGE[company]
        max_age = grenze if max_age is None else min(max_age, grenze)
    genre = (answers.get("genre") or "").strip()
    media_type = answers.get("media_type") or "any"

    # Die Stimmung wiegt schwerer als Begleitung und Bekanntheitsgrad: im Test
    # kamen auf "entspannt, wohlfuehlig" Jumper (Action) und Euphoria (Sucht,
    # Trauma) heraus, weil der Stimmungsbegriff im Abfragetext unterging.
    query_parts = [
        _MOOD_MAP.get(mood, ""),
        _MOOD_MAP.get(mood, ""),
        _FAMILIARITY_MAP.get(familiarity, ""),
        _COMPANY_MAP.get(company, ""),
    ]
    if genre and genre.lower() != "any":
        query_parts.append(genre.lower())
    query = " ".join(p for p in query_parts if p).strip() or "great movie"

    profile = build_profile(user_id)
    seen = profile["seen_ids"]

    # Pull a wide candidate pool — the vector search filters on type
    typ_filter = media_type if media_type in ("movie", "series") else None
    sicht = sichtbarkeit.laden(user_id)
    fenster = QUIZ_FENSTER if max_age is None else QUIZ_FENSTER_ALTER
    # Nur Ungesehenes gefragt: Gesehenes belegte sonst Plaetze im Fenster
    # (wie bei by_mood).
    if familiarity in ("unseen", "recent"):
        fenster += len(seen)
    raw = search_by_text(query, k=fenster, media_type=typ_filter,
                         exclude_ids=sicht.verborgen())
    hydrated = sicht.filtern(_hydrate(raw))

    # Der Altersfilter greift VOR allen anderen Filtern und wird unten auch
    # nicht gelockert: die Lockerungsstufen arbeiten alle auf `hydrated`, das
    # hier schon bereinigt ist. Titel ohne Freigabe fliegen dabei mit raus
    # (siehe `_erlaubt_bis_alter`) — sonst rutschten die zehn ungeprueften
    # Filme durch einen Filter, der gerade fuer Kinder gesetzt wurde.
    if max_age is not None:
        hydrated = [m for m in hydrated if _erlaubt_bis_alter(m, max_age)]
    # No-Go-Genres aus dem Kennenlernen - ausser genau das Genre ist gewaehlt.
    import kennenlernen
    from jellyfin import translate_genre
    hydrated = kennenlernen.ohne_nogos(
        user_id, hydrated,
        gefragt={translate_genre(genre).lower()} if genre and genre.lower() != "any" else ())
    # Dokus ueber reale Verbrechen nur, wenn das Genre Dokumentarfilm gewaehlt ist.
    from inhaltsfilter import ohne_heikles
    hydrated = ohne_heikles(hydrated, erlaubt=bool(
        genre and translate_genre(genre).lower() in _DOKU_GENRES))

    def matches_runtime(m: dict) -> bool:
        rt = m.get("runtime_min")
        if time_bucket == "short":
            return rt is not None and rt < 90
        if time_bucket == "medium":
            return rt is not None and rt <= 130
        return True

    def matches_familiarity(m: dict) -> bool:
        is_seen = m["movie_id"] in seen
        if familiarity == "unseen":
            return not is_seen
        if familiarity == "classic":
            return is_seen
        if familiarity == "recent":
            # Echte Neuerscheinungen: dieses und die zwei Jahre davor.
            return not is_seen and (m.get("year") or 0) >= datetime.now().year - 2
        return True  # surprise: either is fine

    def matches_genre(m: dict) -> bool:
        if not genre or genre.lower() == "any":
            return True
        # Gespeichert sind deutsche Genrenamen, das Quiz schickt sie seit der
        # Umstellung ebenfalls deutsch. Beide Seiten laufen trotzdem durch die
        # Uebersetzung: so trifft auch ein englischer Wert (alter Client,
        # Direktaufruf der API, englisch gebliebene Rohdaten) noch.
        from jellyfin import translate_genre
        gesucht = translate_genre(genre).lower()
        g_lower = [translate_genre(g).lower() for g in (m.get("genres") or [])]
        return gesucht in g_lower

    # Apply hard filters, then diversity
    filtered = [m for m in hydrated
                if matches_runtime(m) and matches_familiarity(m)
                and matches_genre(m)]

    # Bei zu wenigen Treffern werden Genre und Bekanntheitsgrad gelockert —
    # die Laufzeit NICHT. Vorher fiel sie als Erstes weg, und auf "unter
    # 90 min" kam "Armageddon" mit 151 Minuten.
    if len(filtered) < n and genre and genre.lower() != "any":
        filtered = [m for m in hydrated
                    if matches_runtime(m) and matches_familiarity(m)]
    # "Frisch erschienen" mit zu wenig Neuem: erst auf die neuesten
    # ungesehenen Titel ausweichen, bevor das Alter ganz egal wird.
    if len(filtered) < n and familiarity == "recent":
        ungesehen = [m for m in hydrated
                     if matches_runtime(m) and m["movie_id"] not in seen]
        ungesehen.sort(key=lambda m: m.get("year") or 0, reverse=True)
        filtered = ungesehen[:max(n * 3, 9)]
    if len(filtered) < n:
        filtered = [m for m in hydrated if matches_runtime(m)]
    # Schwach bewertete Titel heraus, solange genug uebrig bleiben (siehe
    # QUIZ_MIN_WERTUNG). Ohne Wertung bleibt ein Titel drin.
    gut = [m for m in filtered if not m.get("rating") or m["rating"] >= QUIZ_MIN_WERTUNG]
    if len(gut) >= n:
        filtered = gut

    # Bewertung aus zwei Teilen: wie gut der Treffer zur *Stimmung* passt
    # (Aehnlichkeit zur Abfrage) und wie gut zum Profil. Nur nach Profil zu
    # sortieren hat die Stimmungsauswahl wirkungslos gemacht — auf "entspannt"
    # stand "Armageddon" oben, weil es zum Actionprofil passt.
    #
    # Seit Paket 4 (Testbericht) waehlt dieselbe Mischung auch AUS: vorher
    # bestimmte allein die Naehe zur Anfrage, welche drei Titel es wurden, das
    # Profil kam erst danach in die Zahl. Und die Stimmung ist absolut: vorher
    # bekam der beste der drei immer 100 % Stimmung, auch wenn alle schwach
    # passten.
    bewertet = _quiz_bewerten(user_id, filtered, mood)
    filtered.sort(key=lambda m: bewertet[m["movie_id"]][0], reverse=True)
    picked = _pick_diverse(filtered, n=n) if len(filtered) >= n else filtered[:n]

    results = []
    for p in picked:
        _rang, stimmung, profil = bewertet[p["movie_id"]]
        results.append({
            **p,
            "match_score": int(round(QUIZ_STIMMUNG * stimmung + (1 - QUIZ_STIMMUNG) * profil)),
            "stimmung_score": stimmung,
            "profil_score": profil,
            "match_reason": _mechanical_reason(profile, p, user_id, sprache),
        })

    # Bester Treffer zuerst — bei drei Ergebnissen faellt eine Reihenfolge wie
    # 77, 67, 69 sofort auf.
    results.sort(key=lambda r: r["match_score"], reverse=True)

    # Das gewaehlte Genre musste weichen (oben gelockert): die Oberflaeche
    # sagt das dazu. Im Test kamen auf "Mit Kindern + Horror" kommentarlos
    # Abenteuer-Trickfilme.
    genre_gewaehlt = bool(genre and genre.lower() != "any")
    genre_gelockert = (genre_gewaehlt and bool(picked)
                       and not any(matches_genre(p) for p in picked))

    return {
        "query": query,
        "answers": answers,
        "max_age": max_age,
        "filtered_count": len(filtered),
        "genre_gelockert": genre_gelockert,
        "results": results,
    }


# ---------------------------------------------------------------------------
# Weekly series pick (TV-C)
# ---------------------------------------------------------------------------

def _weekly_in_sprache(user_id: int, cache_key: str, payload: dict,
                       sprache: str, beginn: Optional[datetime] = None) -> dict:
    """Die Begruendung der Serie der Woche steht in der Sprache, in der sie
    gebaut wurde (``payload["sprache"]``, alte Eintraege: deutsch). Hat der
    Nutzer inzwischen umgeschaltet, wird NUR der Text neu gebaut — die Serie
    bleibt dieselbe, sonst wechselte mit der Sprache auch die Empfehlung.
    ``beginn``: wann der Aufrufer ``payload`` gelesen hat (siehe _cache_put)."""
    if payload.get("sprache", texte.STANDARD) == sprache or not payload.get("series"):
        return payload
    try:
        profile = build_profile(user_id)
        payload["reason"] = _mechanical_reason(
            profile, {**payload["series"], "media_type": "series"}, user_id, sprache)
        payload["sprache"] = sprache
        with get_session() as s:
            row = s.get(RecommendationCache, cache_key)
            if row:
                row.payload_json = json.dumps(payload, ensure_ascii=False)
                s.add(row)
                sichtbarkeit.festschreiben(s, cache_key, beginn)
    except Exception as e:
        log.warning("Serie der Woche: Begruendung in %s nicht gebaut: %s", sprache, e)
    return payload


@sichtbarkeit.mit_sicht
def weekly_series_pick(user_id: int, sprache: Optional[str] = None) -> dict:
    """One curated series suggestion for the current ISO calendar week.

    Strategy:
      1. Build user profile, embed query.
      2. Pull top-K series from the vector store filtered to type='series'.
      3. Drop those the user is already engaged with (watching/completed/
         favorite) — this is the "discover something new" slot.
      4. Diversity: prefer a different genre than last week's pick.
      5. Cache under key `u:{id}:weekly:{YYYY-WW}` for 7 days.
    """
    from datetime import datetime
    beginn = sichtbarkeit.berechnungsbeginn()       # siehe _cache_put
    sprache = _sp(sprache)
    iso_year, iso_week, _ = datetime.utcnow().isocalendar()
    cache_key = f"u:{user_id}:weekly:{iso_year}-{iso_week:02d}"

    sicht = sichtbarkeit.laden(user_id)
    with get_session() as s:
        cached = s.get(RecommendationCache, cache_key)
    if cached:
        try:
            fertig = json.loads(cached.payload_json)
        except Exception:
            fertig = None
        if fertig is not None:
            serie = fertig.get("series") or {}
            # Eine inzwischen verborgene oder ausgeblendete Serie der Woche
            # wird nicht ausgeliefert, sondern ersetzt (der Eintrag unten
            # ueberschreibt den alten). Ausgeblendet: bis 12/2026 verwarf das
            # Ausblenden den ganzen Wochenstand, siehe invalidate_user_cache.
            if not serie or (sicht.serie(serie.get("movie_id"))
                             and serie.get("movie_id") not in dismissed_ids(user_id)):
                return _weekly_in_sprache(user_id, cache_key, fertig, sprache, beginn)

    profile = build_profile(user_id)
    seen = profile["seen_ids"]
    import kennenlernen
    query = kennenlernen.profiltext(user_id, profile) or "great acclaimed tv series"

    raw = search_by_text(query, k=40, media_type="series",
                         exclude_ids=sicht.verborgen())
    from inhaltsfilter import ohne_heikles
    hydrated = ohne_heikles(kennenlernen.ohne_nogos(user_id, sicht.filtern(_hydrate(raw))))
    candidates = [it for it in hydrated
                  if it["movie_id"] not in seen
                  and it["movie_id"] not in dismissed_ids(user_id)]
    if not candidates and hydrated:
        candidates = hydrated  # fall back if user has watched everything

    pick = None
    last_week_genres: set[str] = set()
    # Look at last week's pick for genre-diversity
    with get_session() as s:
        rows = s.exec(
            select(RecommendationCache)
            .where(RecommendationCache.key.like(f"u:{user_id}:weekly:%"))
            .order_by(RecommendationCache.created_at.desc())
        ).all()
    for row in rows[:1]:
        try:
            prev = json.loads(row.payload_json)
            for g in (prev.get("series") or {}).get("genres", []):
                last_week_genres.add(g)
        except Exception:
            pass

    # First pass: pick something with no genre overlap with last week
    for c in candidates:
        if not (set(c.get("genres") or []) & last_week_genres):
            pick = c
            break
    if pick is None and candidates:
        pick = candidates[0]

    if not pick:
        return {"week": f"{iso_year}-W{iso_week:02d}", "series": None,
                "reason": _t("keine_serie", sprache)}

    payload = {
        "week": f"{iso_year}-W{iso_week:02d}",
        "series": pick,
        # Bis 12/2026 stand hier fest 50 ("if False else 0.5") — auf der
        # Startseite erschien das als "50 % Passung". Die echte Passung setzt
        # woche_mit_passung() beim Ausliefern, auch fuer alte Wochenstaende.
        "match_score": None,
        "reason": _mechanical_reason(profile, {**pick, "media_type": "series"},
                                     user_id, sprache),
        "sprache": sprache,
    }

    # Seit Beginn verworfen: ausliefern ja, speichern nein.
    with get_session() as s:
        s.merge(RecommendationCache(
            key=cache_key,
            payload_json=json.dumps(payload, ensure_ascii=False),
            created_at=datetime.utcnow(),
        ))
        sichtbarkeit.festschreiben(s, cache_key, beginn)
    return payload
