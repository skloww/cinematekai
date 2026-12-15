"""Nachgestelltes Ollama fuer die Demo: Einbettungen und Antworten des Sprachmodells.

Kein echtes Modell. Die Einbettung ist ein fester Vektor aus Themenachsen
(Genres, Stimmungen) plus Hash-Rauschen. Die Kosinuswerte liegen damit dort,
wo bge-m3 sie in einer echten Bibliothek hat: unpassend um 0,40, passend
0,55-0,70. Deshalb heisst das Modell in der Demo "bge-m3" - so gelten die
festen Skalen der App, und eine kleine Bibliothek verzerrt keine Messung.

Die Antworten erkennt der Nachbau am Prompt (die Aufgabe steht nicht im
Body) und baut sie aus den Daten, die der Prompt selbst mitbringt. Regeln der
App (Ehrlichkeit im Chat, keine Prozentzahlen, keine fremden Namen in
Gruppenbegruendungen) haelt er ein, damit die Pruefungen der App nicht
anschlagen.
"""
from __future__ import annotations

import hashlib
import json
import re

import numpy as np

import katalog
import ki_kurator

DIM = 1024
_RAUSCHEN_AB = 48          # Achsen davor: gemeinsamer Anteil + Themen

# --- Themenachsen ---------------------------------------------------------------
THEMEN = ["Science Fiction", "Thriller", "Crime", "Comedy", "Drama", "Romance", "Family",
          "Animation", "Adventure", "Fantasy", "Horror", "Mystery", "History", "Documentary",
          "War", "Western", "Music", "Action", "acclaimed", "sonstiges"]
ACHSE = {t: i + 1 for i, t in enumerate(THEMEN)}          # 0 = gemeinsamer Anteil

# Genre-Namen (deutsch, englisch, wie Jellyfin/TMDB sie liefern) -> Achse
_GENRE = {}
for en, de in katalog.GENRE_DE.items():
    _GENRE[en.lower()] = en
    _GENRE[de.lower()] = en
_GENRE.update({"kids": "Family", "kinder": "Family", "sci-fi": "Science Fiction",
               "sci-fi & fantasy": "Science Fiction", "dokumentation": "Documentary",
               "historie": "History", "geschichte": "History", "kriminalfilm": "Crime"})

# Stichwoerter in Anfragen (Stimmungssuche, Chat, Quiz) -> Achse; Wortanfaenge
_STICH = {
    "Science Fiction": "weltraum space zukunft future science sci raumschiff spaceship stern star planet alien roboter robot zeitreise",
    "Thriller": "spann thrill nervenkitzel tense suspense düster duester dark beklemm",
    "Crime": "krimi crime mord murder detektiv detective ermitt verbrech heist kommissar inspector",
    "Comedy": "lustig witzig komödie komoedie comedy funny lachen laugh humor heiter leicht light locker",
    "Drama": "drama berühr beruehr moving emotional nachdenklich thoughtful ruhig quiet calm tiefgr",
    "Romance": "romant liebe love romance liebesfilm date herz",
    "Family": "familie family kinder kids children kind",
    "Animation": "animat zeichentrick cartoon trickfilm",
    "Adventure": "abenteuer adventure reise journey expedition",
    "Fantasy": "fantasy magie magic drache dragon märchen maerchen zauber",
    "Horror": "horror grusel scary angst fear unheim",
    "Mystery": "mystery rätsel raetsel geheimnis mysteri puzzle",
    "History": "histor geschichte history period",
    "Documentary": "doku documentary natur nature",
    "War": "krieg war front",
    "Western": "western cowboy",
    "Music": "musik music",
    "Action": "action explosion kampf fight",
    "acclaimed": "preisgekr acclaimed klassiker classic meisterwerk masterpiece popular highly",
}
_STICH = {t: tuple(w.split()) for t, w in _STICH.items()}

_DOKU_ANFAENGE = ("Title: ", "TV Series: ", "TV Episode: ", "Genre: ", "Director: ", "Cast: ",
                  "Collection: ", "Liked", "Recently watched", "Likes genres:", "Favourites:",
                  "popular highly rated acclaimed movies")

# Serienname (beide Sprachen) -> Genres, fuer Episoden-Texte
_SERIE_GENRES = {}
for _s in katalog.SERIEN:
    _SERIE_GENRES[_s["de"].lower()] = _s["genres"]
    _SERIE_GENRES[_s["en"].lower()] = _s["genres"]
# Jeder Titel (beide Sprachen) -> Achsen seiner Genres, fuer Profiltexte
_TITEL_GENRES = {}
for _t in katalog.FILME + katalog.SERIEN:
    for _sp in ("de", "en"):
        _TITEL_GENRES[_t[_sp].lower()] = [_GENRE[g.lower()] for g in _t["genres"] if g.lower() in _GENRE]


def _feld(text: str, name: str) -> str:
    m = re.search(rf"(?:^|\| ){re.escape(name)}: ([^|]*)", text)
    return m.group(1).strip() if m else ""


def _themen_doku(text: str) -> dict[str, float]:
    t: dict[str, float] = {}
    genres = [g.strip() for g in _feld(text, "Genre").split(",") if g.strip()]
    if text.startswith("TV Episode: "):
        genres = _SERIE_GENRES.get(_feld(text, "Series").lower(), [])
    for i, g in enumerate(genres):
        achse = _GENRE.get(g.lower())
        if achse:
            # im Profiltext stehen die Genres nach Haeufigkeit: vorn wiegt mehr
            t[achse] = t.get(achse, 0) + 1.0 / (1 + 0.35 * i)
    for g in _feld(text, "Likes genres").split(","):
        achse = _GENRE.get(g.strip().lower())
        if achse:
            t[achse] = t.get(achse, 0) + 0.8
    # Titel im Profil (gemocht, zuletzt gesehen, Lieblinge) bringen ihre Genres mit,
    # so wie ein echtes Modell die Titel inhaltlich einordnet.
    for feld, gewicht in (("Liked", 0.5), ("Liked TV", 0.4), ("Favourites", 0.5),
                          ("Recently watched", 0.25), ("Recently watched TV", 0.2)):
        for titel in _feld(text, feld).split(","):
            for g in _TITEL_GENRES.get(titel.strip().lower(), []):
                t[g] = t.get(g, 0) + gewicht
    try:
        if float(_feld(text, "Rating").replace(",", ".") or 0) >= 7.5:
            t["acclaimed"] = t.get("acclaimed", 0) + 0.5
    except ValueError:
        pass
    if "acclaimed" in text and text.startswith("popular"):
        t["acclaimed"] = t.get("acclaimed", 0) + 1.0
    elif not text.startswith(("Title: ", "TV Series: ", "TV Episode: ")):
        t["acclaimed"] = t.get("acclaimed", 0) + 0.3      # Profile moegen gute Filme
    return t


def _themen_anfrage(text: str) -> dict[str, float]:
    t: dict[str, float] = {}
    worte = re.findall(r"[\wäöüß-]+", text.lower())
    for w in worte:
        if w in _GENRE:
            t[_GENRE[w]] = t.get(_GENRE[w], 0) + 1.0
            continue
        for thema, anfaenge in _STICH.items():
            if any(w.startswith(a) for a in anfaenge):
                t[thema] = t.get(thema, 0) + 1.0
    return t or {"sonstiges": 1.0}


def einbettung(text: str) -> list[float]:
    text = (text or "").strip()
    doku = text.startswith(_DOKU_ANFAENGE)
    themen = _themen_doku(text) if doku else _themen_anfrage(text)
    a, b, c = (0.632, 0.548, 0.548) if doku else (0.632, 0.274, 0.725)
    v = np.zeros(DIM)
    v[0] = a
    tv = np.zeros(DIM)
    for thema, w in themen.items():
        tv[ACHSE[thema]] = w
    n = np.linalg.norm(tv)
    if n:
        v += b * tv / n
    rng = np.random.default_rng(int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big"))
    r = np.zeros(DIM)
    r[_RAUSCHEN_AB:] = rng.standard_normal(DIM - _RAUSCHEN_AB)
    v += c * r / np.linalg.norm(r)
    return (v / np.linalg.norm(v)).astype(float).round(6).tolist()


# --- Antworten -------------------------------------------------------------------

def _teil(messages, rolle):
    return "\n\n".join(m.get("content") or "" for m in messages or [] if m.get("role") == rolle)


def _englisch(sys_: str) -> bool:
    return "Antworte ausschliesslich auf ENGLISCH" in sys_ or "Antworte IMMER auf Englisch" in sys_


def _q(titel: str, en: bool) -> str:
    return f"“{titel}”" if en else f"„{titel}“"


_EN_GENRE = {v: k for k, v in katalog.GENRE_DE.items()}


def _genre_wort(g: str, en: bool) -> str:
    g = g.strip()
    if en:
        return _EN_GENRE.get(g, g).lower() if g not in ("Science Fiction",) else "science fiction"
    return katalog.GENRE_DE.get(g, g)


# Chat (gestreamt) ----------------------------------------------------------------
RE_CHAT = re.compile(r"\ADu bist CinematekAI, ein persönlicher Film- und Serien-Berater")
RE_GRUPPE = re.compile(r"^GEMEINSAM SCHAUEN:$", re.M)
RE_BIB = re.compile(r"<bibliothek>\n(.*?)\n</bibliothek>", re.S)
RE_KAND_EINZEL = re.compile(
    r"^(?P<art>Film|Serie) \| (?P<titel>.+?) \| (?P<jahr>\d{4}|\?) \| (?P<genres>[^|\n]*) \| "
    r"(?P<status>gesehen, Favorit|Favorit|gesehen|angefangen|ungesehen) \| "
    r"(?P<community>[\d,]+|\?) \| (?P<eigene>[\d,]+|\?) \| (?P<passung>\d+ %|\?) \| "
    r"(?P<ton>[^|\n]*) \| (?P<inhalt>[^\n]*)$", re.M)
RE_KAND_GRUPPE = re.compile(
    r"^(?P<art>Film|Serie) \| (?P<titel>.+?) \| (?P<jahr>\d{4}|\?) \| (?P<laufzeit>\d+|\?) \| "
    r"(?P<genres>[^|\n]*) \| (?P<status>gesehen, Favorit|Favorit|gesehen|angefangen|ungesehen) \| "
    r"(?P<community>[\d,]+|\?) \| (?P<eigene>[\d,]+|\?) \| (?P<passung>[^|\n]*) \| "
    r"(?P<gemeinsam>\d+ %|\?) \| (?P<kennt>[^|\n]*) \| (?P<ton>[^|\n]*) \| (?P<inhalt>[^\n]*)$", re.M)
RE_NAMEN = re.compile(r"zusammen mit: (?P<namen>.+?)\. Sprich die fragende Person")
RE_ZULETZT = re.compile(r"^ZULETZT GESEHEN:\n(?P<titel>[^\n]*)$", re.M)
RE_EMPFEHLEN = re.compile(r"(?:würdest du mir|would you recommend)\s+[„“\"']?(.+?)[“”\"']?\s*(?:empfehlen)?\s*\??$",
                          re.I)


def _jahr(k) -> str:
    return f" ({k['jahr']})" if k["jahr"] != "?" else ""


def _kurz(inhalt: str, en: bool) -> str:
    s = re.split(r"(?<=[.!?])\s", inhalt.strip())[0].rstrip(".!?")
    return s[:1].lower() + s[1:] if s and not en else s[:1].lower() + s[1:]


def _passung(k) -> int:
    m = re.match(r"(\d+)", k.get("passung") or "")
    return int(m.group(1)) if m else -1


def _chat_text(messages) -> str:
    sys_ = messages[0].get("content") or ""
    en = _englisch(sys_)
    frage = next((m.get("content") or "" for m in reversed(messages) if m.get("role") == "user"), "")
    f = frage.lower()
    gruppe = bool(RE_GRUPPE.search(sys_))
    m = RE_BIB.search(sys_)
    bib = m.group(1) if m else ""
    kand = [x.groupdict() for x in (RE_KAND_GRUPPE if gruppe else RE_KAND_EINZEL).finditer(bib)]
    neu = [k for k in kand if k["status"] == "ungesehen"]

    if "zuletzt geschaut" in f or "watch last" in f:
        m = RE_ZULETZT.search(sys_)
        titel = [t.strip() for t in (m.group("titel") if m else "").split(",") if t.strip()]
        if not titel or titel[0].startswith("("):
            return ("I can't find anything from your history yet." if en
                    else "Ich finde bei dir noch nichts aus dem Verlauf.")
        if len(titel) == 1:
            return (f"The last thing on your screen was {_q(titel[0], True)}." if en
                    else f"Zuletzt lief bei dir {_q(titel[0], False)}.")
        return (f"The last things on your screen were {_q(titel[0], True)} and, before that, {_q(titel[1], True)}."
                if en else f"Zuletzt liefen bei dir {_q(titel[0], False)} und davor {_q(titel[1], False)}.")

    if "mcu" in f or "marvel" in f:
        sf = next((k for k in neu if "Science Fiction" in k["genres"]), neu[0] if neu else None)
        alt = (f" If you're in the mood for science fiction with some tension, try {_q(sf['titel'], True)}{_jahr(sf)}."
               if en else f" Wenn du Lust auf Science-Fiction mit Spannung hast, schau dir {_q(sf['titel'], False)}{_jahr(sf)} an.") if sf else ""
        return ("There are no films from the Marvel universe in your library, so I can't name any there." + alt
                if en else "In deiner Bibliothek gibt es keine Filme aus dem Marvel-Universum, deshalb kann ich dir dort nichts nennen." + alt)

    m = RE_EMPFEHLEN.search(frage.strip())
    if m and not gruppe:
        name = m.group(1).strip().lower()
        k = next((k for k in kand if k["titel"].lower() in name or name in k["titel"].lower()), None)
        if k:
            p = _passung(k)
            gw = [_genre_wort(x, en) for x in k["genres"].split(",")[:2] if x.strip()]
            g = (" and " if en else " und ").join(gw)
            t = _q(k["titel"], en)
            idee = _kurz(k["inhalt"], en)
            if p >= 55:
                return (f"Yes. {t}{_jahr(k)} sits close to your taste: {g} with a lovely premise – {idee}. "
                        f"The strongest objection: it takes its time, so if you want pace, you'll need some patience."
                        if en else
                        f"Ja. {t}{_jahr(k)} liegt nah an deinem Geschmack: {g} mit einer schönen Idee – {idee}. "
                        f"Der stärkste Einwand: Der Film lässt sich Zeit; wer es temporeich mag, braucht Geduld.")
            if p >= 30:
                return (f"Probably not. {t}{_jahr(k)} is {g} and only partly what you usually enjoy. "
                        f"In its favour: {idee}."
                        if en else
                        f"Eher nicht. {t}{_jahr(k)} ist {g} und trifft nur zum Teil, was du sonst magst. "
                        f"Dafür spricht die Idee: {idee}.")
            return (f"No. {t}{_jahr(k)} is far from what you usually like. At most the premise speaks for it: {idee}."
                    if en else f"Nein. {t}{_jahr(k)} liegt weit weg von dem, was du sonst magst. "
                    f"Für den Film spricht höchstens die Idee: {idee}.")

    if gruppe:
        m = RE_NAMEN.search(sys_)
        namen = m.group("namen").split(", ") if m else []
        beste = sorted((k for k in kand if (k.get("kennt") or "").strip() in ("niemand", "nobody")),
                       key=lambda k: -(_passung({"passung": k["gemeinsam"]})))
        if not beste:
            beste = neu
        if not beste:
            return "I can't find a good fit for all of you." if en else "Ich finde nichts, das für alle passt."
        a = beste[0]
        wer = (" and ".join(["you"] + namen) if en else " und ".join(["du"] + namen))
        g = " und ".join(_genre_wort(x, en) for x in a["genres"].split(",")[:2] if x.strip())
        if en:
            g = g.replace(" und ", " and ")
            text = (f"For {wer}, {_q(a['titel'], True)}{_jahr(a)} is the safest bet: {g} that works for all of you. "
                    f"None of you knows it yet.")
        else:
            text = (f"Für {wer} passt {_q(a['titel'], False)}{_jahr(a)} am besten: {g}, das alle mitnimmt. "
                    f"Keiner von euch kennt ihn schon.")
        if len(beste) > 1:
            b = beste[1]
            text += (f" As an alternative, there is {_q(b['titel'], True)}." if en
                     else f" Als Alternative bietet sich {_q(b['titel'], False)} an.")
        return text

    if not neu:
        return ("I can't find a suitable title in your library for that." if en
                else "Dazu finde ich in deiner Bibliothek leider nichts Passendes.")
    # Fragt jemand nach mehreren Titeln, antworten echte Modelle gern mit
    # einer Aufzaehlung — die zeigt der Chat seit 1.3 als Liste.
    if len(neu) >= 3 and re.search(r"\b(drei|mehrere|liste|three|several|list)\b", f):
        zeilen = [f"- **{k['titel']}**{_jahr(k)} – {_kurz(k['inhalt'], en)}" for k in neu[:3]]
        kopf = ("Three titles from your library that fit:" if en
                else "Drei Titel aus deiner Bibliothek, die passen:")
        fuss = ("If you only pick one, start with the first." if en
                else "Wenn du nur einen nimmst, fang mit dem ersten an.")
        return kopf + "\n" + "\n".join(zeilen) + "\n\n" + fuss
    a = neu[0]
    text = (f"{_q(a['titel'], True)}{_jahr(a)} fits your question best – {_kurz(a['inhalt'], True)}."
            if en else f"Zu deiner Frage passt {_q(a['titel'], False)}{_jahr(a)} am besten – {_kurz(a['inhalt'], False)}.")
    if len(neu) > 1:
        b = neu[1]
        text += (f" If you want something different, {_q(b['titel'], True)}{_jahr(b)} is a good second choice."
                 if en else f" Wenn es etwas anderes sein darf, ist {_q(b['titel'], False)}{_jahr(b)} eine gute zweite Wahl.")
    return text


def chat_stueckweise(messages):
    """Antwort als Wortstuecke (fuer den Tippeffekt im Stream)."""
    text = _chat_text(messages)
    return re.findall(r"\S+\s*", text) or [text]


# Gemeinsam: kurze Saetze je Titel ---------------------------------------------------
RE_G_TITEL = re.compile(r"^(\d+)\. (.+?) \((\d{4}|\?)\) — Genres: (.*?) — (?:Regie|Showrunner): .*? — Passung: (.*?) — Inhalt: .*$",
                        re.M)


def _gemeinsam(sys_: str, usr: str) -> str:
    en = _englisch(sys_)
    namen = [n for n in re.findall(r"^- ([^:\n]+): ", usr, re.M) if not n.startswith("du (")]
    andere = " und ".join(namen) if not en else " and ".join(namen)
    aus = []
    vorlagen_de = ["{g1} für dich, und mit {g2} ist auch für {a} etwas dabei.",
                   "Ein Abend mit {g1}, der dich und {a} gleichermaßen packt.",
                   "Für euch beide reizvoll: {g1} mit einem Schuss {g2}.",
                   "{a} bekommt {g2}, du {g1} – ein guter Kompromiss für heute."]
    vorlagen_en = ["{g1} for you, and with {g2} {a} gets something too.",
                   "An evening of {g1} that grips you and {a} alike.",
                   "Appealing for both of you: {g1} with a touch of {g2}.",
                   "{a} gets {g2}, you get {g1} – a good compromise for tonight."]
    for m in RE_G_TITEL.finditer(usr):
        nr = int(m.group(1))
        genres = [g.strip() for g in m.group(4).split(",") if g.strip() and g.strip() != "?"] or ["Film"]
        g1 = _genre_wort(genres[0], en)
        g2 = _genre_wort(genres[1] if len(genres) > 1 else genres[0], en)
        v = (vorlagen_en if en else vorlagen_de)[(nr - 1) % 4]
        satz = v.format(g1=g1, g2=g2, a=andere or ("the others" if en else "die anderen"))
        aus.append({"nr": nr, "titel": m.group(2), "satz": satz[:1].upper() + satz[1:]})
    return json.dumps({"begruendungen": aus}, ensure_ascii=False)


# Kennenlernen: drei Antworten -> Genres, Titel, No-Gos -----------------------------------

def _vergleichbar(s: str) -> str:
    s = re.sub(r"[„“”\"'`\-–—:]", " ", (s or "").lower())
    return " ".join(s.split())


def _kennenlernen(sys_: str, usr: str) -> str:
    m = re.search(r"genau so geschrieben: (.+)\. Höchstens \d+\.$", sys_, re.M)
    katalog_genres = [g.strip() for g in (m.group(1) if m else "").split(",") if g.strip()]
    bloecke = usr.split("\n\n")
    antw = [(b.split("\n", 1)[1] if "\n" in b else "").strip() for b in bloecke] + ["", "", ""]
    a1, a2, a3 = antw[0], antw[1], antw[2]

    def genres_in(text):
        t = text.lower()
        gef = []
        for g in katalog_genres:
            achse = _GENRE.get(g.lower(), g)
            if g.lower() in t or any(w.startswith(s) for w in re.findall(r"[\wäöüß-]+", t)
                                     for s in _STICH.get(achse, ())):
                gef.append(g)
        return gef

    titel = []
    v1 = _vergleichbar(a1)
    for f in katalog.FILME + katalog.SERIEN:
        for sprache in ("de", "en"):
            if _vergleichbar(f[sprache]) in v1 and f[sprache] not in titel:
                titel.append(f[sprache])
    kinder = bool(re.search(r"\b(ja|oft|yes|often)\b", a3.lower()))
    alter = re.search(r"\b(\d{1,2})\b", a3)
    nogos = genres_in(a2)
    return json.dumps({"genres": [g for g in genres_in(a1) if g not in nogos][:6], "titel": titel[:8],
                       "nogos": nogos[:6], "kinder": kinder,
                       "kinder_alter": int(alter.group(1)) if kinder and alter else None}, ensure_ascii=False)


def antwort(messages) -> str:
    """Antwort auf einen nicht gestreamten /api/chat-Aufruf."""
    sys_, usr = _teil(messages, "system"), _teil(messages, "user")
    text = ki_kurator.antwort(messages)
    if text is not None:
        return text
    if sys_.startswith("Du bist ein Film-Kurator. Mehrere Personen wollen heute zusammen etwas schauen."):
        return _gemeinsam(sys_, usr)
    if sys_.startswith("Du wertest drei kurze Antworten einer Person aus"):
        return _kennenlernen(sys_, usr)
    if RE_CHAT.search(sys_):
        return _chat_text(messages)
    if '"vorschlaege"' in usr:
        return "{}"
    return "OK"
