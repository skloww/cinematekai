"""CinematekAI chat engine — RAG over the vector store + Sprachmodell-Strom (welches
Modell, entscheidet llm_client nach den Einstellungen), with 24-hour
persistence.

The user can close the tab in the middle of a (slow) generation and come back
later; the assistant reply keeps writing to SQLite in a background thread,
and the next /chat/history call returns the completed text.

Flow per user turn:
  1. Persist the user message and a placeholder assistant row (status='streaming').
  2. Spawn a daemon thread that runs the LLM and appends tokens to the
     assistant row's ``content`` column.
  3. The SSE response tails the DB row and emits deltas to the browser.
  4. If the browser disconnects, the worker keeps going; the final text
     stays in the DB for 24 h (cron prunes older rows).
"""
from __future__ import annotations
import logging, threading, time
from datetime import datetime, timedelta
from typing import Iterator, Optional
from sqlmodel import select

import re
from database import (get_session, Movie, Series, Episode, WatchState,
                      SeriesProgress, ChatMessage, ChatPreload)
from embeddings import (search_by_text, normalize_user_query,
                        profile_all_similarities, passung_prozent)
from user_profile import build_profile, profile_summary_text
import gemeinsam
import llm_client
import sichtbarkeit
import texte

log = logging.getLogger("cinematekai.chat")

RAG_EPISODE_K = 5
HISTORY_HOURS = 24


def _rag_top_k() -> int:
    """Wie viele Vektortreffer in den Prompt kommen.

    Mit grossem Kontext (Hauptmodell ab 16K, llm_client.grosser_kontext —
    bisher das Cloud-Modell mit 32K) passen deutlich mehr Treffer in den
    Prompt als bei Hermes3 auf der CPU, wo jeder Kandidat Minuten kostete.
    Eine Funktion statt einer Konstante: das Modell laesst sich jetzt zur
    Laufzeit in den Einstellungen wechseln, ein beim Import berechneter Wert
    bliebe bis zum Neustart falsch.
    """
    return 20 if llm_client.grosser_kontext() else 8


# Hard deadline for one chat turn. Hermes3 8b on CPU with a long-context
# prompt can genuinely take up to 10 min, especially when other models share
# RAM. We keep this loose; the inter-chunk watchdog catches actual hangs.
TURN_DEADLINE_S = 900           # 15 min — generous upper bound
FIRST_TOKEN_DEADLINE_S = 480    # 8 min — if no first token by then, abort
INTER_CHUNK_TIMEOUT_S = 90      # 1.5 min between two tokens = stuck

# Interne Begriffe aus dem Prompt, die das Modell trotz Regel in die Antwort
# uebernimmt (Nachtest 03.12.2026: "die im Suchergebnis auftauchen",
# "Bestenliste fuer die Gruppe", "gemeinsamen Match"). Die Regel im Prompt
# ist die erste Linie, das hier die zweite: ersetzt wird beim Schreiben in die
# Chat-Zeile, satzweise (siehe _fertige_saetze), damit kein Begriff zwischen
# zwei Stuecken zerfaellt.
_INTERNE_BEGRIFFE = [
    (re.compile(r"\b(?:im|in dem) Suchergebnis\b"), "in deiner Sammlung"),
    (re.compile(r"\bIm Suchergebnis\b"), "In deiner Sammlung"),
    (re.compile(r"\b(?:in den|unter den) Suchergebnissen\b"), "in deiner Sammlung"),
    (re.compile(r"\baus (?:dem|den) Suchergebniss(?:en)?\b"), "aus deiner Sammlung"),
    (re.compile(r"\b([Ii]n|[Aa]us|[Aa]uf) der Bestenliste(?: (?:für|fuer) (?:die|eure) Gruppe)?\b"),
     r"\1 der gemeinsamen Auswahl"),
    (re.compile(r"\b[Dd]ie Bestenliste(?: (?:für|fuer) (?:die|eure) Gruppe)?\b"),
     "die gemeinsame Auswahl"),
    (re.compile(r"\bBestenliste (?:für|fuer) (?:die|eure) Gruppe\b"), "gemeinsame Auswahl"),
    (re.compile(r"\bgemeinsamen Match(?:es)?\b"), "gemeinsamen Treffer"),
    (re.compile(r"\bgemeinsames Match\b"), "gemeinsamer Treffer"),
    (re.compile(r"\b(in|from|among) the search results\b"), r"\1 your library"),
    (re.compile(r"\b(?:the )?(?:best|top)[- ]list for the group\b"), "the shared picks"),
    (re.compile(r"\bthe group'?s (?:best|top)[- ]list\b"), "the shared picks"),
    (re.compile(r"\b(shared|common|joint) match(es)?\b"), r"\1 pick\2"),
]
_SATZENDE = re.compile(r"[.!?:;]\s|\n")
# Ohne Satzende spaetestens ab dieser Laenge schreiben (bis auf die letzten
# Woerter), damit eine lange Aufzaehlung ohne Punkt nicht stockt.
_SATZ_MAX = 300


def interne_begriffe_saeubern(text: str) -> str:
    for muster, ersatz in _INTERNE_BEGRIFFE:
        text = muster.sub(ersatz, text)
    return text


def _fertige_saetze(buf: str) -> tuple[str, str]:
    """(fertig, rest): ``fertig`` endet an einem Satz- oder Zeilenende und
    kann gesaeubert geschrieben werden, ``rest`` wartet auf mehr Text."""
    ende = None
    for ende in _SATZENDE.finditer(buf):
        pass
    if ende:
        return buf[:ende.end()], buf[ende.end():]
    if len(buf) > _SATZ_MAX:
        i = buf.rfind(" ", 0, len(buf) - 40)
        if i > 0:
            return buf[:i + 1], buf[i + 1:]
    return "", buf

# Freundliche Meldungen statt "[Fehler: ReadTimeout]". Sie nennen keinen
# Anbieter: welches Modell dahintersteht, ist eine Einstellung, und der
# Nutzer kann daran ohnehin nichts aendern — nur ein Admin.
# Sie landen als Text in der Chat-Zeile und sind damit fuer den Nutzer
# sichtbar. Der Chat laeuft in einem eigenen Faden ohne Anfrage-Sprache
# (texte.py): die Sprache wird beim Start uebergeben und hier ausdruecklich
# angegeben. Gebaut wird erst beim Gebrauch, nicht beim Import.
_T = {
    "de": {
        "kein_modell": (
            "⚠ Für den Chat ist noch kein Sprachmodell eingerichtet. "
            "Ein Admin kann das unter Admin → Einstellungen nachholen."
        ),
        "llm_down": (
            "⚠ Das Sprachmodell ist gerade nicht erreichbar. Versuch es in ein, zwei "
            "Minuten noch einmal — bleibt es dabei, prüft ein Admin die Verbindung "
            "unter Admin → Einstellungen."
        ),
        "llm_timeout": (
            "⚠ Die Antwort hat zu lange gedauert. "
            "Bitte den Chat neu öffnen und es nochmal versuchen."
        ),
        "abgleich_ausstehend": (
            "⚠ Dein Konto ist noch nicht mit Jellyfin abgeglichen, deshalb kennt "
            "der Chat noch keinen deiner Titel. Versuch es in ein paar Minuten noch einmal."
        ),
        "fehlerzeile": "[Fehler: {fehler}]",
        "zeile_weg": "[Fehler: Chat-Zeile verschwunden]",
    },
    "en": {
        "kein_modell": (
            "⚠ No language model is set up for the chat yet. "
            "An admin can do that under Admin → Settings."
        ),
        "llm_down": (
            "⚠ The language model is unreachable right now. Try again in a minute "
            "or two — if it stays that way, an admin should check the connection "
            "under Admin → Settings."
        ),
        "llm_timeout": (
            "⚠ The answer took too long. "
            "Please reopen the chat and try again."
        ),
        "abgleich_ausstehend": (
            "⚠ Your account has not been matched with Jellyfin yet, so the chat "
            "does not know any of your titles. Try again in a few minutes."
        ),
        "fehlerzeile": "[Error: {fehler}]",
        "zeile_weg": "[Error: chat row disappeared]",
    },
}


def _t(schluessel: str, sprache: Optional[str] = None, **werte) -> str:
    return texte.waehle(_T, schluessel, sprache, **werte)


# Marke, mit der stream_chat einen Fehler mitten im Text meldet, statt zu
# werfen. Interne Verabredung mit cron.py (Vorlauf der Chat-Vorschlaege); die
# Oberflaeche sieht sie nie und sie bleibt deshalb in jeder Sprache gleich.
FEHLER_MARKE = "[Fehler:"

# Heuristic: when does the user's question feel episode-shaped?
# Triggers an extra episode-RAG retrieval that gets injected into the prompt.
_EPISODE_TRIGGER = re.compile(
    r"\b(folge|episode|staffel|season|s\d+\s*e\d+|s\d+e\d+|pilot)\b",
    re.IGNORECASE,
)


def _is_episode_question(query: str) -> bool:
    return bool(_EPISODE_TRIGGER.search(query or ""))
_POLL_INTERVAL_S = 0.15      # how fast the SSE loop re-reads the DB row

# Deutsche Anfuehrungszeichen durchgehend „…“: bis 1.2.0 stand hier „…" mit
# geradem Schlusszeichen, und das Modell uebernahm die Mischung in seine
# Antworten (Testbericht 14.10.2026).
SYSTEM_TEMPLATE = """Du bist CinematekAI, ein persönlicher Film- und Serien-Berater für die Jellyfin-Bibliothek des Nutzers.

{sprachzeile}

AUSGABEFORMAT — DAS WICHTIGSTE:
Du antwortest in ganzen deutschen Sätzen, so wie ein Mensch reden würde.
Der Block zwischen <bibliothek> und </bibliothek> ist reines Nachschlagematerial.
Gib daraus NIEMALS Zeilen wörtlich zurück. Keine Tabellenzeilen, keine Pipe-Zeichen (|),
keine Aufzählung im Format "Art | Titel | Jahr | ...". Formuliere immer selbst.

So sieht eine gute Antwort aus:
"Für einen ruhigen Abend passt „Forrest Gump“ (1994) — warmherzig und ohne Hektik.
Falls es kürzer sein soll, nimm „Der Club der toten Dichter“ (1989)."

So sieht eine FALSCHE Antwort aus (niemals so):
"Film | Forrest Gump | 1994 | Drama | ungesehen | Die Geschichte von ..."

REGELN:
- Kurz und direkt (max. 4-5 Sätze). Kein Schleim, keine Floskeln.
  Bei Bestandsfragen darf es eine Aufzählung mit Spiegelstrichen sein — ohne Pipe-Zeichen.
- Empfiehl ausschließlich Titel, die unten in <bibliothek> oder <katalog> stehen. Erfinde nichts.
- Fragen nach dem Bestand („welche … habe ich“, „noch nicht gesehen“, „alle Filme von …“)
  beantwortest du mit dem <katalog>, falls er vorhanden ist: Er listet die KOMPLETTE Sammlung
  mit Status. Behaupte nie, ein Titel fehle oder sei gesehen, ohne dort nachzusehen.
- Wenn etwas nicht in der Bibliothek ist, sag das ehrlich.
- Die Spalte "Status" sagt, ob der Nutzer den Titel schon kennt. Fragt er nach etwas
  Ungesehenem, nenne ausschließlich Titel mit Status "ungesehen".
- Bei "was habe ich zuletzt geschaut" → konkret aus ZULETZT GESEHEN aufzählen.
- Bei Empfehlungen: Titel in Anführungszeichen + 1 Satz Begründung pro Eintrag.
- Bei Episoden-Fragen: Staffel/Folge-Nummer immer mitnennen ("S2E4").
- Wird eine Laufzeit verlangt („unter 90 Minuten“), pruefe die Laufzeit-Spalte und
  halte die Grenze strikt ein. Nenne die Laufzeit in der Antwort mit.

EHRLICHE EINSCHÄTZUNG:
- Bei „Würdest du mir X empfehlen?“ steht am Anfang deiner Antwort ein klares
  Urteil: Ja / Eher nicht / Nein. Stütze dich dabei auf die Zeile des Titels in
  <bibliothek> — auf das, was dort steht, nicht auf Höflichkeit.
- Ein Nein ist ausdrücklich erwünscht, wenn die Angaben dagegen sprechen: schwache
  Wertung, Genre passt nicht zum Profil, ähnliche Titel hat der Nutzer schlecht
  bewertet, oder bei einer Reihe fehlen die Vorgänger.
- Auch bei einem Ja nennst du den stärksten Einwand — ein Satz.
- Fragt der Nutzer nach einer Sprache („auf Deutsch“, „deutscher Ton“), zählt die
  Spalte Tonspuren: nur Titel mit „de“ darin kommen infrage. „?“ heißt: keine Angabe,
  also nicht sicher. Steht bei <bibliothek> oder <katalog> „nur Titel mit deutscher
  Tonspur“, ist das schon gefiltert; sonst prüfst du die Spalte Tonspuren selbst.
  Über den Ton von Titeln, die du nicht siehst, behauptest du nichts — sag nie,
  weitere Titel hätten keinen deutschen Ton.
- Die Spalten sind deine Grundlage, aber sie gehören NICHT in die Antwort. Du redest
  wie ein Mensch, nicht wie ein Datenblatt. Verboten sind deshalb:
  Prozentzahlen jeder Art, Wertungszahlen („6,8“, „7,0 ★“), und die internen
  Begriffe „Passung“, „Community-Wertung“, „Status“, „Favorit“, „gesehen“,
  „ungesehen“ — auch in Abwandlungen wie „noch ungesehen“, „als Favorit markiert“
  oder „steht bei dir als Favorit“.
  Sag stattdessen in normalen Worten, was gemeint ist: „liegt neben deinem
  Geschmack“, „schwächer als der erste Teil“, „einer deiner Lieblingsfilme“,
  „hat dir gefallen“, „kennst du noch nicht“, „gilt allgemein als schwach“.
  Einzige Ausnahme: Der Nutzer fragt ausdrücklich nach einer Zahl (Wertung,
  Laufzeit, Jahr) — dann nenne genau diese.
- Beziehe dich nur auf die Zeile des Titels, nach dem gefragt wurde — bei Reihen
  stehen die Nachbarteile direkt daneben. Fehlt der Titel im Block, sag das offen,
  statt über den nächstbesten Eintrag zu urteilen.
- Keine Werbesprache: kein „unbedingt anschauen“, kein „wirst du bestens
  unterhalten“, kein „ein absolutes Muss“.
- Sprich nie über deine Unterlagen. Wörter wie „Suchergebnis“, „Treffer“,
  „Liste“, „Bestenliste“, „Katalog“, „Block“, „Spalte“, „Match“ oder
  „Gemeinsam-Wert“ gehören nicht in die Antwort. Für den Nutzer gibt es nur seine
  Sammlung: „in deiner Sammlung“, „bei dir“, „bei euch“.
- Nicht schmeicheln. Der Nutzer will eine Einschätzung, keine Bestätigung.

NUTZERPROFIL:
{profile}

ZULETZT GESEHEN:
{recent}
{gruppe_block}
<bibliothek>
Treffer zur Frage '{query}' — Spalten: {spalten}
{candidates}{episodes_block}
</bibliothek>{catalog_block}"""

# Spalten der Trefferzeilen. Im Einzelchat genau die bisherigen, damit der
# Prompt Zeichen fuer Zeichen derselbe bleibt (gruppe_block ist dort leer).
_SPALTEN_EINZELN = ("Art | Titel | Jahr | Genres | Status | Community-Wertung (0-10) | "
                    "Wertung des Nutzers (0-10) | Passung zum Profil | Tonspuren | Kurzinhalt")
_SPALTEN_GRUPPE = ("Art | Titel | Jahr | Laufzeit in Minuten | Genres | Status (nur deiner) | "
                   "Community-Wertung (0-10) | Deine Wertung (0-10) | Passung je Person | "
                   "Gemeinsam | Kennt schon | Tonspuren | Kurzinhalt")

# Gemeinsam schauen (gemeinsam.py). Ueber die anderen steht im Prompt nur,
# was hier beschrieben ist: Passung und "kennt schon" je Trefferzeile und
# eine grobe Geschmacksrichtung. Kein Verlauf, keine Bewertungen, keine
# Favoriten — was nicht im Prompt steht, kann das Modell nicht verraten.
_GRUPPE_BLOCK = """
GEMEINSAM SCHAUEN:
Die fragende Person schaut nicht allein, sondern zusammen mit: {namen}. Sprich die fragende Person
weiter mit „du“ an und nenne die anderen beim Namen.
- Empfiehl Titel, die zu ALLEN passen. „Passung je Person“ zeigt, wie gut ein Titel zu jeder
  einzelnen Person passt. „Gemeinsam“ verbindet Durchschnitt und schwächsten Wert: hoch ist er
  nur, wenn der Titel zu allen passt. Bevorzuge hohe Gemeinsam-Werte. Passt ein Titel zu jemandem
  schwach, sag das offen.
- Der Abschnitt „Passt euch allen am besten“ in <bibliothek> enthält Titel, die alle sehen
  dürfen und noch niemand kennt, nach Gemeinsam-Wert sortiert. Für „Was sollen wir schauen?“
  nimmst du von dort und schlägst bis zu drei Titel vor, wenn so viele passen – nicht nur einen.
- „Kennt schon“ nennt, wer von den anderen den Titel schon gesehen hat; „Status“ gilt nur für dich.
  Für einen gemeinsamen Abend schlägst du nur Titel vor, die niemand kennt – außer es wird
  ausdrücklich nach etwas zum Wiedersehen gefragt.
- Über die anderen weißt du nur ihre grobe Geschmacksrichtung (unten) und die Spalten in
  <bibliothek>. Mehr sagst du über sie nicht: keine Vermutungen über ihren Sehverlauf, ihre
  Bewertungen oder Favoriten. Fragt jemand danach, sag, dass du das nicht weißt.
- Auch hier gilt: keine Prozentzahlen und keine Spaltennamen in der Antwort.
- Der <katalog> (falls vorhanden) enthält nur Titel, die alle sehen dürfen; sein Status ist nur deiner.

GESCHMACK DER ANDEREN (grob):
{geschmack}
"""

# Die Sprachzeile des Systemprompts. Der Prompt selbst bleibt deutsch (so ist
# er getestet); fuer eine englische Oberflaeche ersetzt eine zweite Zeile die
# erste, damit der Prompt sich nicht selbst widerspricht — zusaetzlich haengt
# _build_system_prompt am Ende texte.antwortsprache() an. Die verbotenen
# Begriffe sind auf Deutsch aufgezaehlt; das Modell soll sie auch in der
# englischen Antwort meiden, sonst plaudert es "match score" und "unwatched"
# aus dem Datenblatt.
_SPRACHZEILE = {
    "de": "SPRACHE: Antworte IMMER auf Deutsch. Niemals Englisch. Auch wenn Titel englisch "
          "sind — dein Fließtext ist deutsch.",
    "en": "SPRACHE: Antworte IMMER auf Englisch (English). Niemals Deutsch. Auch wenn Titel "
          "deutsch sind — dein Fließtext ist englisch. Die Beispiele unten sind deutsch; "
          "antworte trotzdem englisch. Die verbotenen Begriffe gelten sinngemäß auch auf "
          "Englisch (z. B. „match“, „community rating“, „status“, „favorite“, „watched“, "
          "„unwatched“), ebenso Prozentzahlen und Wertungszahlen.",
}

# Kompletter Bestand fuer Bestandsfragen. Nur mit Cloud-Modell: bei ~465 Titeln
# rund 9K Tokens — fuer Hermes3 (8K Kontext) unmoeglich, fuer 32K kein Problem.
# Anlass: "Welche MCU-Filme habe ich noch nicht gesehen?" beantwortete das
# Cloud-Modell mit "keinen", weil es nur 20 Vektortreffer sah — obwohl
# "Thunderbolts*" ungesehen in der Sammlung liegt.
# 468 Titel mit allen Spalten sind rund 12K Tokens. Mit 11000 fiel der Katalog
# nach dem Ergaenzen der Laufzeit-Spalte auf die Kurzform ohne Genres und Reihe
# zurueck. Selbst 14000 lassen im 32K-Fenster genug Luft fuer Treffer, Profil
# und Antwort.
CATALOG_MAX_TOKENS = 14000
_CATALOG_HEADER = """

<katalog>
KOMPLETTE Sammlung — Spalten: Art | Titel | Jahr | Laufzeit in Minuten | Genres | Status
(Bei Serien ist die Laufzeit die durchschnittliche Folgenlaenge.)
{rows}
</katalog>"""


# Katalog bei einer Frage nach deutschem Ton (siehe _TON_DE).
_CATALOG_HEADER_TON = """

<katalog>
ALLE Titel der Sammlung, nur Titel mit deutscher Tonspur (danach ist gefragt; Titel ohne
deutschen Ton oder ohne Angabe stehen hier nicht) — Spalten: Art | Titel | Jahr | Laufzeit in Minuten | Genres | Status
(Bei Serien ist die Laufzeit die durchschnittliche Folgenlaenge.)
{rows}
</katalog>"""


_EPISODES_HEADER = "\n\nEinzelne Folgen — Spalten: Serie | Folge | Titel | Kurzinhalt\n{episodes}"


# ---------------------------------------------------------------------------
# RAG helpers
# ---------------------------------------------------------------------------

def _status_label(it: dict) -> str:
    """Kurzes Status-Wort fuer die Bibliotheks-Tabelle. Ohne diese Spalte kann
    das Modell Fragen nach 'noch nicht gesehen' nicht korrekt beantworten."""
    if it.get("favorite") and it.get("played"):
        return "gesehen, Favorit"
    if it.get("favorite"):
        return "Favorit"
    if it.get("played"):
        return "gesehen"
    if it.get("partial"):
        return "angefangen"
    return "ungesehen"


def _wertung(v: Optional[float]) -> str:
    """Wertung mit einer Nachkommastelle und deutschem Komma. Mit Punkt
    uebernahm das Modell die Schreibweise in den deutschen Fliesstext
    ('Community-Wertung 5.4')."""
    if v is None:
        return "?"
    return f"{v:.1f}".replace(".", ",")


def _passung_prozent(sim: Optional[float]) -> str:
    """Passung in Prozent — exakt dieselbe Umrechnung wie der match_score in
    main.py (cosine mit Kontrastspreizung). Muss identisch bleiben, sonst nennt
    der Chat andere Prozentwerte, als die Karten in der Oberflaeche anzeigen."""
    if sim is None:
        return "?"
    return f"{passung_prozent(sim)} %"


def _format_candidates(items: list[dict]) -> str:
    """Belegzeilen fuer die ~20 RAG-Treffer.

    Wertungen und Passung stehen bewusst NUR hier und nicht im <katalog>:
    dort kosteten drei weitere Spalten ueber alle ~470 Titel mehrere tausend
    Tokens und wuerden das Budget (CATALOG_MAX_TOKENS) auf die Kurzform
    zurueckwerfen. Ohne diese Spalten hatte das Modell keine Grundlage fuer
    ein Urteil und empfahl praktisch jeden erfragten Titel.
    """
    if not items:
        return "(keine Treffer)"
    lines = []
    for it in items:
        genres = ", ".join(it.get("genres") or [])[:60]
        year = it.get("year") or "?"
        plot = (it.get("overview") or "")[:180].replace("\n", " ")
        kind = it.get("kind", "Film")
        lines.append(
            f"{kind} | {it['name']} | {year} | {genres} | "
            f"{_status_label(it)} | {_wertung(it.get('community_rating'))} | "
            f"{_wertung(it.get('user_rating'))} | "
            f"{_passung_prozent(it.get('match'))} | "
            f"{it.get('sprachen') or '?'} | {plot}"
        )
    return "\n".join(lines)


def _schlecht_bewertete_titel(user_id: int, limit: int = 5) -> list[str]:
    """Filme, die der Nutzer selbst schwach bewertet hat (<= 4 von 10).

    Das Profil nennt nur Vorlieben. Ohne die Gegenprobe fehlt dem Modell jeder
    Anhaltspunkt fuer ein Nein — und es bestaetigt jeden Vorschlag.
    """
    sicht = sichtbarkeit.laden(user_id)
    with get_session() as s:
        rows = s.exec(
            select(WatchState).where(WatchState.user_id == user_id,
                                     WatchState.user_rating != None,   # noqa: E711
                                     WatchState.user_rating <= 4)
        ).all()
        # Auch die eigenen Verrisse nennt der Prompt beim Namen.
        rows = [w for w in rows if sicht.film(w.movie_id)]
        if not rows:
            return []
        # Die schlechtesten zuerst: sie sagen am meisten ueber Abneigungen aus.
        rows = sorted(rows, key=lambda w: w.user_rating)[:limit]
        movies = s.exec(
            select(Movie).where(Movie.id.in_([w.movie_id for w in rows]))
        ).all()
    name_by_id = {m.id: m.name for m in movies}
    return [f"{name_by_id[w.movie_id]} ({_wertung(w.user_rating)})"
            for w in rows if w.movie_id in name_by_id]


# Erkennt Antworten, in denen das Modell den Bibliotheksblock nachplappert
# statt zu formulieren. Wird fuer den einmaligen Retry im Preload-Cron benutzt.
#   altes Format:  "- [Film] Iron Man (2008) [Action]: Plot..."
#   neues Format:  "Film | Iron Man | 2008 | Action | gesehen | Plot..."
_DUMP_LINE = re.compile(
    r"^\s*[-*]?\s*(?:"
    r"\[(?:Film|Serie|Episode|TV Episode)\]"      # [Film] ...
    r"|(?:Film|Serie|Episode)\s*\|"               # Film | ...
    r")",
    re.IGNORECASE,
)


def looks_like_context_dump(text: str) -> bool:
    """True, wenn die Antwort (auch nur teilweise) im Kandidatenformat vorliegt.

    Zwei Kriterien, weil beide Fehlerbilder real vorkamen:
      1. Die Antwort *beginnt* mit einer Datenzeile — dann ist sie schon kaputt,
         egal wie lang sie ist (eine einzeilige Antwort erreicht die
         Mehrheitsregel unten sonst nie).
      2. Mindestens die Haelfte der Zeilen sieht nach Tabelle aus.
    """
    lines = [l for l in (text or "").splitlines() if l.strip()]
    if not lines:
        return False
    if _DUMP_LINE.match(lines[0]):
        return True
    hits = sum(1 for l in lines if _DUMP_LINE.match(l) or l.count("|") >= 3)
    return hits >= max(2, len(lines) // 2)


# Ton-Wunsch in der Frage (Nachtest 03.12.2026): auf "lustige Komoedie auf
# Deutsch" hatten nur 10 von 30 Trefferzeilen deutschen Ton, der Katalog gar
# keine Tonspalte - das Modell schlug einen Titel vor und behauptete, weitere
# ungesehene Komoedien haetten keinen deutschen Ton. Die Filme-Seite fand 66.
# Ist nach deutschem Ton gefragt, kommen nur noch Titel mit deutscher Tonspur
# in Treffer und Katalog; ausdruecklich genannte Titel bleiben (dann kann das
# Modell sagen, dass genau der keinen hat). "deutscher Film" allein ist keine
# Tonfrage.
_TON_DE = re.compile(
    r"\b(auf deutsch|deutsche[mnrs]? (ton|tonspur|fassung|version|sprache|synchro\w*|vertonung)"
    r"|deutsch (synchronisiert|vertont)|in german|german (audio|dub\w*|version|language))\b",
    re.IGNORECASE)
# Mit Tonfilter so viel groesseres Suchfenster: nur gut ein Viertel der Filme
# hat deutschen Ton.
TON_FENSTER = 4
# Hinter den Spalten der Trefferzeilen, wenn nach deutschem Ton gefragt ist.
_NUR_TON = " (nur Titel mit deutscher Tonspur)"


def _ton_gefragt(message: str) -> Optional[str]:
    """Kuerzel der gewuenschten Tonsprache ("de") oder None."""
    return "de" if _TON_DE.search(message or "") else None


def _hat_ton(sprachen: Optional[str], kuerzel: str) -> bool:
    return kuerzel in {c.strip() for c in (sprachen or "").split(",")}


def _mit_ton(ids: list[str], kuerzel: str) -> list[str]:
    """``ids`` in ihrer Reihenfolge, nur Titel mit Tonspur ``kuerzel``."""
    if not ids:
        return []
    with get_session() as s:
        ton = {m.id: m.audio_languages for m in s.exec(select(Movie).where(Movie.id.in_(ids))).all()}
        ton.update({x.id: x.audio_languages for x in s.exec(
            select(Series).where(Series.id.in_(ids))).all()})
    return [i for i in ids if _hat_ton(ton.get(i), kuerzel)]


def _retrieve_context(query: str, user_id: int,
                      sprache: Optional[str] = None,
                      ton: Optional[str] = None) -> list[dict]:
    """Films + series. Episodes are NOT included by default — they go through
    `_retrieve_episodes` which fires only on episode-shaped questions.

    Fuer das Konto verborgene Titel ueberspringt schon die Suche (das Fenster
    waechst um genau diese), damit der Prompt so viele Treffer bekommt wie
    bei einem Konto ohne Einschraenkung."""
    sicht = sichtbarkeit.laden(user_id)
    k = _rag_top_k()
    raw = search_by_text(normalize_user_query(query, sprache),
                         k=k * TON_FENSTER if ton else k,
                         exclude_ids=sicht.verborgen())
    if not raw:
        return []
    ids = [r["movie_id"] for r in raw]
    if ton:
        erlaubt = set(_mit_ton(ids, ton)[:k])
        raw = [r for r in raw if r["movie_id"] in erlaubt]
        ids = [r["movie_id"] for r in raw]
    with get_session() as s:
        movies = s.exec(select(Movie).where(Movie.id.in_(ids))).all()
        series_rows = s.exec(select(Series).where(Series.id.in_(ids))).all()
        ws_rows = s.exec(
            select(WatchState).where(WatchState.user_id == user_id,
                                     WatchState.movie_id.in_(ids))
        ).all()
        sp_rows = s.exec(
            select(SeriesProgress).where(SeriesProgress.user_id == user_id,
                                         SeriesProgress.series_id.in_(ids))
        ).all()
    ws_by_id = {w.movie_id: w for w in ws_rows}
    sp_by_id = {p.series_id: p for p in sp_rows}
    movie_by_id = {m.id: m for m in movies}
    series_by_id = {ser.id: ser for ser in series_rows}
    # Einmal pro Aufruf, nicht je Titel: die Funktion ist zwischengespeichert,
    # der erste Aufruf nach dem Sync rechnet aber ueber alle Vektoren.
    # Faellt der Vektorspeicher aus, bleibt der Chat nutzbar — dann eben ohne Passung.
    try:
        sims = profile_all_similarities(user_id)
    except Exception as e:
        log.warning("Passungswerte fuer den Chat nicht verfuegbar: %s", e)
        sims = {}
    out = []
    for r in raw:
        mid = r["movie_id"]
        if mid in movie_by_id:
            out.append(_film_zeile(movie_by_id[mid], ws_by_id.get(mid), sims))
        elif mid in series_by_id:
            out.append(_serie_zeile(series_by_id[mid], sp_by_id.get(mid), sims))
    return out


def _film_zeile(m: Movie, ws: Optional[WatchState], sims: dict) -> dict:
    return {
        "kind": "Film", "id": m.id, "name": m.name, "year": m.year,
        "genres": [g for g in m.genres.split(",") if g],
        "overview": m.overview,
        "played": bool(ws and ws.played),
        "favorite": bool(ws and ws.is_favorite),
        "community_rating": m.community_rating,
        "user_rating": ws.user_rating if ws else None,
        "match": sims.get(m.id),
        # Nur der Ton: Untertitel beantworten die Frage "auf Deutsch?" nicht,
        # und jede weitere Spalte kostet Platz im Fenster.
        "sprachen": m.audio_languages or "",
    }


def _serie_zeile(ser: Series, sp: Optional[SeriesProgress], sims: dict) -> dict:
    return {
        "kind": "Serie", "id": ser.id, "name": ser.name, "year": ser.year,
        "genres": [g for g in ser.genres.split(",") if g],
        "overview": ser.overview,
        # Serien haben keine WatchState-Zeile — der Status kommt aus
        # SeriesProgress, sonst stuenden alle Serien als "ungesehen" da.
        "played": bool(sp and sp.state == "completed"),
        "partial": bool(sp and sp.state == "watching"),
        "favorite": bool(sp and sp.is_favorite),
        "community_rating": ser.community_rating,
        # SeriesProgress hat kein user_rating — nur Filme werden bewertet.
        "user_rating": None,
        "match": sims.get(ser.id),
        "sprachen": ser.audio_languages or "",
    }


def _kennenlernen_zeile(user_id: int) -> str:
    """Zeile aus dem Kennenlernen (kennenlernen.prompt_zeile) oder "".
    Ein Fehler darf den Chat nie aufhalten."""
    try:
        import kennenlernen
        return kennenlernen.prompt_zeile(user_id)
    except Exception as e:
        log.warning("Kennenlernen fuer den Prompt nicht gelesen: %s", e)
        return ""


def _vergleichbar(text: str) -> str:
    """Titelvergleich ohne Zierrat: Anfuehrungszeichen, Binde- und Gedankenstriche
    und Mehrfachleerzeichen fallen weg, damit „Gott ist nicht tot 4 – Wir sind
    das Volk" und die Schreibweise mit Bindestrich als dasselbe gelten."""
    t = (text or "").lower()
    for zeichen in "„“”\"'`":
        t = t.replace(zeichen, " ")
    for zeichen in "-–—:":
        t = t.replace(zeichen, " ")
    return " ".join(t.split())


def _titel_aus_frage(message: str, user_id: int, limit: int = 3) -> list[dict]:
    """Belegzeilen fuer Titel, die woertlich in der Frage stehen.

    Die Vektorsuche lieferte zu „Gott ist nicht tot 4 — Wir sind das Volk" die
    Teile 1, 2 und 5, aber nicht den gefragten: die Titel einer Reihe liegen im
    Vektorraum zu dicht beieinander. Das Modell nahm daraufhin die Wertung und
    die Passung der Nachbarzeile und urteilte ueber den falschen Film. Wer nach
    einem Titel fragt, bekommt dessen eigene Zeile jetzt garantiert — der
    laengste Treffer zuerst, damit Teil 4 gewinnt und nicht der Reihenname.
    """
    frage = _vergleichbar(message)
    if not frage:
        return []
    sicht = sichtbarkeit.laden(user_id)
    with get_session() as s:
        # Nennt die Frage einen verborgenen Titel, bekommt das Modell keine
        # Zeile dazu - dann sagt es ehrlich, dass er nicht in der Bibliothek ist.
        movies = [m for m in s.exec(select(Movie)).all() if sicht.film(m.id)]
        series = [x for x in s.exec(select(Series)).all() if sicht.serie(x.id)]
        treffer = []
        for m in movies:
            n = _vergleichbar(m.name)
            if len(n) >= 4 and n in frage:
                treffer.append((len(n), "movie", m))
        for x in series:
            n = _vergleichbar(x.name)
            if len(n) >= 4 and n in frage:
                treffer.append((len(n), "series", x))
        if not treffer:
            return []
        treffer.sort(key=lambda t: t[0], reverse=True)
        treffer = treffer[:limit]
        film_ids = [row.id for _, art, row in treffer if art == "movie"]
        serien_ids = [row.id for _, art, row in treffer if art == "series"]
        ws_by_id = {w.movie_id: w for w in s.exec(
            select(WatchState).where(WatchState.user_id == user_id,
                                     WatchState.movie_id.in_(film_ids))).all()} if film_ids else {}
        sp_by_id = {p.series_id: p for p in s.exec(
            select(SeriesProgress).where(SeriesProgress.user_id == user_id,
                                         SeriesProgress.series_id.in_(serien_ids))).all()} if serien_ids else {}
    try:
        sims = profile_all_similarities(user_id)
    except Exception:
        sims = {}
    return [_film_zeile(row, ws_by_id.get(row.id), sims) if art == "movie"
            else _serie_zeile(row, sp_by_id.get(row.id), sims)
            for _, art, row in treffer]


def _retrieve_episodes(query: str, sprache: Optional[str] = None,
                       user_id: Optional[int] = None, gruppe=None) -> list[dict]:
    """Episode RAG — only called when the question looks episode-shaped.

    ``user_id``: Folgen verborgener Serien ueberspringt die Suche. Ohne
    Angabe (Altaufrufer) gilt kein Filter. ``gruppe`` (gemeinsam.Gruppe):
    nur Folgen von Serien, die alle sehen duerfen."""
    sicht = gruppe or sichtbarkeit.laden(user_id)
    raw = search_by_text(normalize_user_query(query, sprache), k=RAG_EPISODE_K,
                         media_type="episode", exclude_ids=sicht.verborgen(folgen=True))
    if not raw:
        return []
    ids = [r["movie_id"] for r in raw]
    erlaubt = gruppe.serie_sichtbar if gruppe else sicht.serie
    with get_session() as s:
        eps = [e for e in s.exec(select(Episode).where(Episode.id.in_(ids))).all()
               if erlaubt(e.series_id)]
        sids = {e.series_id for e in eps}
        sers = s.exec(select(Series).where(Series.id.in_(sids))).all()
    ser_by_id = {ser.id: ser for ser in sers}
    out = []
    for r in raw:
        ep_obj = next((e for e in eps if e.id == r["movie_id"]), None)
        if not ep_obj:
            continue
        ser = ser_by_id.get(ep_obj.series_id)
        label = ""
        if ep_obj.season is not None and ep_obj.episode is not None:
            label = f"S{ep_obj.season}E{ep_obj.episode}"
        out.append({
            "series": ser.name if ser else "?",
            "label": label,
            "name": ep_obj.name,
            "overview": ep_obj.overview,
        })
    return out


def _format_episodes(eps: list[dict]) -> str:
    if not eps:
        return ""
    lines = []
    for e in eps:
        plot = (e.get("overview") or "")[:200].replace("\n", " ")
        lines.append(f'{e["series"]} | {e["label"]} | {e["name"]} | {plot}')
    return "\n".join(lines)


def _catalog_block(user_id: int, gruppe=None, ton: Optional[str] = None) -> str:
    """Alle Filme und Serien mit Status des Nutzers — nur mit grossem Kontext
    (llm_client.grosser_kontext); einem 8K-Modell wuerde der Katalog den
    Prompt sprengen.

    ``gruppe`` (gemeinsam.Gruppe): nur Titel, die alle sehen duerfen. Der
    Status bleibt der eigene — der Status der anderen ueber den ganzen
    Katalog waere ihr kompletter Sehverlauf."""
    if not llm_client.grosser_kontext():
        return ""
    # "KOMPLETTE Sammlung" heisst hier: alles, was dieses Konto sehen darf.
    # Sonst beantwortete das Modell Bestandsfragen mit gesperrten Titeln.
    sicht = sichtbarkeit.laden(user_id)
    film_ok = gruppe.film_sichtbar if gruppe else sicht.film
    serie_ok = gruppe.serie_sichtbar if gruppe else sicht.serie
    with get_session() as s:
        movies = [m for m in s.exec(select(Movie)).all() if film_ok(m.id)]
        series = [x for x in s.exec(select(Series)).all() if serie_ok(x.id)]
        if ton:
            # Nach deutschem Ton gefragt: nur Titel mit dieser Tonspur (siehe
            # _TON_DE). Die Ueberschrift sagt das dazu.
            movies = [m for m in movies if _hat_ton(m.audio_languages, ton)]
            series = [x for x in series if _hat_ton(x.audio_languages, ton)]
        ws = {w.movie_id: w for w in s.exec(
            select(WatchState).where(WatchState.user_id == user_id)).all()}
        sp = {p.series_id: p for p in s.exec(
            select(SeriesProgress).where(SeriesProgress.user_id == user_id)).all()}
    # Eigene Anfragen aus Seerr (seerr.py): "Was habe ich angefragt?" und
    # "der, den du angefragt hast". Immer die eigenen, auch in der Gruppe.
    try:
        import seerr
        angefragt = {i: seerr.wann(e["am"], "de") for i, e in seerr.angefragt(user_id).items()}
    except Exception as e:
        log.warning("Seerr-Anfragen fuer den Chat nicht gelesen: %s", e)
        angefragt = {}

    def mit_anfrage(status: str, item_id: str, gesehen: bool) -> str:
        if item_id in angefragt and not gesehen:
            return f"{status}, angefragt {angefragt[item_id]}"
        return status

    full, short = [], []
    for m in sorted(movies, key=lambda x: (x.name or "").lower()):
        w = ws.get(m.id)
        status = mit_anfrage(_status_label({
            "played": bool(w and w.played), "favorite": bool(w and w.is_favorite),
            "partial": bool(w and not w.played and w.playback_position_ticks > 0)}),
            m.id, bool(w and w.played))
        genres = ", ".join([g for g in (m.genres or "").split(",") if g][:2])
        # Laufzeit gehoert dazu: ohne sie konnte das Modell "nenne mir einen
        # Film unter 90 Minuten" nicht beantworten und schlug 96-Minuten-Filme vor.
        # Die Reihe steht bewusst NICHT hier: mit ihr waere der Katalog rund
        # 17K Tokens gross und fiele auf die Kurzform ohne Genres zurueck —
        # Reihen erkennt das Modell ohnehin am Titel.
        full.append(f"Film | {m.name} | {m.year or '?'} | {m.runtime_min or '?'} | "
                    f"{genres} | {status}")
        short.append(f"Film | {m.name} | {m.year or '?'} | {m.runtime_min or '?'} | {status}")
    for x in sorted(series, key=lambda x: (x.name or "").lower()):
        p = sp.get(x.id)
        status = mit_anfrage(_status_label({
            "played": bool(p and p.state == "completed"),
            "partial": bool(p and p.state == "watching"),
            "favorite": bool(p and p.is_favorite)}), x.id, bool(p and p.state == "completed"))
        genres = ", ".join([g for g in (x.genres or "").split(",") if g][:2])
        full.append(f"Serie | {x.name} | {x.year or '?'} | {x.runtime_min_avg or '?'} | "
                    f"{genres} | {status}")
        short.append(f"Serie | {x.name} | {x.year or '?'} | {x.runtime_min_avg or '?'} | {status}")

    rows = "\n".join(full)
    if len(rows) / 2.7 > CATALOG_MAX_TOKENS:
        rows = "\n".join(short)          # grosse Sammlung: nur Titel + Status
    if len(rows) / 2.7 > CATALOG_MAX_TOKENS:
        return ""                        # noch groesser: lieber keinen halben Katalog
    if ton:
        return _CATALOG_HEADER_TON.format(rows=rows)
    return _CATALOG_HEADER.format(rows=rows)


@sichtbarkeit.mit_sicht
def _build_system_prompt(user_id: int, message: str,
                         sprache: Optional[str] = None,
                         mit: Optional[list[int]] = None) -> str:
    """Systemprompt fuer eine Frage. ``sprache``: Sprache der Antwort ("de"/"en");
    ohne Angabe die der laufenden Anfrage (texte.aktuell). Der Chat-Faden und
    der naechtliche Vorlauf haben keine Anfrage und muessen sie angeben.

    Alles im Prompt - Profil, Treffer, genannte Titel, Folgen, Katalog - ist
    auf die Titel beschraenkt, die das Jellyfin-Konto der Person sehen darf
    (sichtbarkeit.py); geladen wird die Menge dafuer einmal (mit_sicht).

    ``mit``: Konto-IDs der Mitschauenden (Gemeinsam schauen). Dann baut
    _gruppen_prompt den Prompt; ohne bleibt er Zeichen fuer Zeichen der
    bisherige."""
    sprache = texte.normalisieren(sprache) or texte.aktuell()
    if mit:
        return _gruppen_prompt(user_id, message, sprache, mit)
    profile = build_profile(user_id)
    ton = _ton_gefragt(message)
    candidates = _retrieve_context(message, user_id, sprache, ton=ton)
    # Woertlich genannte Titel stehen vorn und verdraengen ihre eigene
    # Fundstelle aus der Vektorsuche (siehe _titel_aus_frage).
    genannt = _titel_aus_frage(message, user_id)
    if genannt:
        bekannt = {c["id"] for c in genannt}
        candidates = genannt + [c for c in candidates if c["id"] not in bekannt]
    recent = ", ".join(profile.get("recent_movies") or []) or "(noch nichts gesehen)"
    profil_text = profile_summary_text(profile)
    schlecht = _schlecht_bewertete_titel(user_id)
    if schlecht:
        profil_text += "\nSchlecht bewertet: " + ", ".join(schlecht)
    # Eigene Angaben aus dem Kennenlernen - nur die der fragenden Person,
    # und nur, wenn es welche gibt (sonst bleibt der Prompt, wie er war).
    kennen = _kennenlernen_zeile(user_id)
    if kennen:
        profil_text += "\n" + kennen
    episodes_block = ""
    if _is_episode_question(message):
        eps = _retrieve_episodes(message, sprache, user_id)
        if eps:
            episodes_block = _EPISODES_HEADER.format(episodes=_format_episodes(eps))
    prompt = SYSTEM_TEMPLATE.format(
        sprachzeile=_SPRACHZEILE.get(sprache) or _SPRACHZEILE["de"],
        profile=profil_text,
        recent=recent,
        gruppe_block="",
        query=message,
        spalten=_SPALTEN_EINZELN + (_NUR_TON if ton else ""),
        candidates=_format_candidates(candidates),
        episodes_block=episodes_block,
        catalog_block=_catalog_block(user_id, ton=ton),
    )
    return prompt + texte.antwortsprache(sprache)


# ---------------------------------------------------------------------------
# Gemeinsam schauen
# ---------------------------------------------------------------------------

# So viele Titel aus der Bestenliste der Gruppe kommen in den Prompt, neben
# den Treffern zur Frage.
GRUPPE_BESTENLISTE = 10


def _zeilen_fuer(ids: list[str], user_id: int) -> list[dict]:
    """Belegzeilen (wie _film_zeile/_serie_zeile, mit Laufzeit) fuer ``ids``
    in deren Reihenfolge — Status, Wertung und Passung der fragenden Person."""
    if not ids:
        return []
    with get_session() as s:
        movies = {m.id: m for m in s.exec(select(Movie).where(Movie.id.in_(ids))).all()}
        series = {x.id: x for x in s.exec(select(Series).where(Series.id.in_(ids))).all()}
        ws = {w.movie_id: w for w in s.exec(select(WatchState).where(
            WatchState.user_id == user_id, WatchState.movie_id.in_(ids))).all()}
        sp = {p.series_id: p for p in s.exec(select(SeriesProgress).where(
            SeriesProgress.user_id == user_id, SeriesProgress.series_id.in_(ids))).all()}
    try:
        sims = profile_all_similarities(user_id)
    except Exception as e:
        log.warning("Passungswerte fuer den Chat nicht verfuegbar: %s", e)
        sims = {}
    out = []
    for i in ids:
        if i in movies:
            z = _film_zeile(movies[i], ws.get(i), sims)
            z["laufzeit"] = movies[i].runtime_min
        elif i in series:
            z = _serie_zeile(series[i], sp.get(i), sims)
            z["laufzeit"] = series[i].runtime_min_avg
        else:
            continue
        out.append(z)
    return out


def _format_gruppen_kandidaten(items: list[dict], gruppe) -> str:
    """Trefferzeilen mit den Spalten aus _SPALTEN_GRUPPE."""
    lines = []
    for it in items:
        genres = ", ".join(it.get("genres") or [])[:60]
        plot = (it.get("overview") or "")[:180].replace("\n", " ")
        passung = ", ".join(f"{'du' if p.ich else p.name} {'?' if w is None else f'{w} %'}"
                            for p, w in gruppe.prozente(it["id"]))
        wert = gruppe.wert(it["id"])
        kennen = [p.name for p in gruppe.kennen(it["id"]) if not p.ich]
        lines.append(
            f"{it.get('kind', 'Film')} | {it['name']} | {it.get('year') or '?'} | "
            f"{it.get('laufzeit') or '?'} | {genres} | {_status_label(it)} | "
            f"{_wertung(it.get('community_rating'))} | {_wertung(it.get('user_rating'))} | "
            f"{passung} | {f'{wert[0]} %' if wert else '?'} | "
            f"{', '.join(kennen) or 'niemand'} | {it.get('sprachen') or '?'} | {plot}"
        )
    return "\n".join(lines)


def _gruppen_prompt(user_id: int, message: str, sprache: str, mit: list[int]) -> str:
    """Systemprompt fuer eine Frage, die mehrere Personen betrifft.

    Gleicher Aufbau wie der Einzelprompt; dazu der Gruppenblock, die
    Bestenliste der Gruppe (gemeinsam.vorschlaege) und Trefferzeilen mit
    Passung je Person. Treffer, genannte Titel, Folgen und Katalog sind auf
    das beschraenkt, was ALLE sehen duerfen. Eigenes Profil, eigener Verlauf
    und eigene Verrisse wie im Einzelchat; von den anderen nur die grobe
    Geschmacksrichtung (gemeinsam.geschmack_text)."""
    g = gemeinsam.gruppe_laden(user_id, mit)
    profile = g.ich.profil

    genannt = [c["id"] for c in _titel_aus_frage(message, user_id)
               if (g.film_sichtbar(c["id"]) if c.get("kind") == "Film" else g.serie_sichtbar(c["id"]))]
    ton = _ton_gefragt(message)
    faktor = TON_FENSTER if ton else 1
    beste = [it["movie_id"] for it in gemeinsam.vorschlaege(
        user_id, gruppe=g, media_type=None, k=GRUPPE_BESTENLISTE * faktor,
        sprache=sprache)["results"]]
    raw = search_by_text(normalize_user_query(message, sprache), k=_rag_top_k() * faktor,
                         exclude_ids=g.verborgen())
    treffer = [r["movie_id"] for r in raw or []]
    if ton:
        beste = _mit_ton(beste, ton)
        treffer = _mit_ton(treffer, ton)
    beste = beste[:GRUPPE_BESTENLISTE]
    treffer = treffer[:_rag_top_k()]

    gezeigt: set[str] = set()

    def abschnitt(ids: list[str]) -> list[dict]:
        neu = [i for i in ids if i not in gezeigt]
        gezeigt.update(neu)
        return _zeilen_fuer(neu, user_id)

    teile = []
    for titel, zeilen in (("Ausdrücklich genannte Titel:", abschnitt(genannt)),
                          ("Passt euch allen am besten:", abschnitt(beste)),
                          ("Weitere Treffer zur Frage:", abschnitt(treffer))):
        if zeilen:
            teile.append(titel + "\n" + _format_gruppen_kandidaten(zeilen, g))
    candidates = "\n\n".join(teile) or "(keine Treffer)"

    recent = ", ".join(profile.get("recent_movies") or []) or "(noch nichts gesehen)"
    profil_text = profile_summary_text(profile)
    schlecht = _schlecht_bewertete_titel(user_id)
    if schlecht:
        profil_text += "\nSchlecht bewertet: " + ", ".join(schlecht)
    # Die Angaben aus dem Kennenlernen bleiben hier bewusst draussen: die
    # Antwort sehen alle, die mitschauen, und die Lieblingstitel darin sind
    # nur nach der eigenen Sicht gefiltert, nicht nach der der Gruppe.
    episodes_block = ""
    if _is_episode_question(message):
        eps = _retrieve_episodes(message, sprache, user_id, gruppe=g)
        if eps:
            episodes_block = _EPISODES_HEADER.format(episodes=_format_episodes(eps))
    gruppe_block = _GRUPPE_BLOCK.format(
        namen=", ".join(p.name for p in g.andere),
        geschmack="\n".join(f"- {p.name}: {gemeinsam.geschmack_text(p)}" for p in g.andere),
    )
    prompt = SYSTEM_TEMPLATE.format(
        sprachzeile=_SPRACHZEILE.get(sprache) or _SPRACHZEILE["de"],
        profile=profil_text,
        recent=recent,
        gruppe_block=gruppe_block,
        query=message,
        spalten=_SPALTEN_GRUPPE + (_NUR_TON if ton else ""),
        candidates=candidates,
        episodes_block=episodes_block,
        catalog_block=_catalog_block(user_id, gruppe=g, ton=ton),
    )
    return prompt + texte.antwortsprache(sprache)


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------

def _insert_turn(user_id: int, user_text: str) -> int:
    """Insert the user message and an empty streaming assistant row.
    Returns the assistant row id."""
    now = datetime.utcnow()
    with get_session() as s:
        s.add(ChatMessage(user_id=user_id, role="user", content=user_text,
                          status="complete", created_at=now))
        assistant = ChatMessage(user_id=user_id, role="assistant", content="",
                                status="streaming",
                                created_at=now + timedelta(microseconds=1))
        s.add(assistant)
        s.commit()
        s.refresh(assistant)
        return assistant.id


def _append_chunk(row_id: int, chunk: str) -> None:
    # Nur in eine Zeile, die noch auf diese Antwort wartet. Ist sie weg
    # (Titel entzogen, Konto entfernt), geht der Rest ins Leere - ihre ID
    # wird nie neu vergeben (Migration 11).
    with get_session() as s:
        row = s.get(ChatMessage, row_id)
        if not row or row.status != "streaming":
            return
        row.content = (row.content or "") + chunk
        s.add(row)
        s.commit()


def _finalize(row_id: int, status: str, error: Optional[str] = None,
              sprache: Optional[str] = None) -> None:
    with get_session() as s:
        row = s.get(ChatMessage, row_id)
        if not row or row.status != "streaming":
            return
        row.status = status
        if error:
            row.content = (row.content or "") + "\n" + _t("fehlerzeile", sprache, fehler=error)
        s.add(row)
        s.commit()


def _read_row(row_id: int) -> Optional[ChatMessage]:
    with get_session() as s:
        return s.get(ChatMessage, row_id)


# ---------------------------------------------------------------------------
# LLM worker (runs on a daemon thread, independent of the HTTP request)
# ---------------------------------------------------------------------------

def _recent_history_for_prompt(user_id: int, exclude_row_id: int,
                               max_turns: int = 6) -> list[dict]:
    """Pull the last N complete messages before this turn to give the LLM
    conversational context."""
    with get_session() as s:
        rows = s.exec(
            select(ChatMessage).where(ChatMessage.user_id == user_id)
        ).all()
    rows = [r for r in rows
            if r.id != exclude_row_id
            and r.status == "complete"
            and r.content]
    rows.sort(key=lambda r: r.created_at)
    # take the tail — exclude the just-inserted user message too by id match
    tail = rows[-max_turns:]
    return [{"role": r.role, "content": r.content} for r in tail]


def _run_llm(row_id: int, user_id: int, message: str,
             preroll_history: Optional[list[dict]] = None,
             sprache: Optional[str] = None,
             mit: Optional[list[int]] = None) -> None:
    """Worker — runs the full LLM stream and writes into the assistant row.

    ``sprache`` ("de"/"en"): Sprache der Meldungen und der Antwort. Der Faden
    erbt die Sprache der Anfrage nicht (texte.py), start_turn gibt sie mit.
    ``mit``: Mitschauende (Gemeinsam schauen), siehe _build_system_prompt.

    Hardening:
      1. Pre-flight: kein Modell eingerichtet oder keins erreichbar —
         sofort eine verstaendliche Meldung statt eines Fehlers.
      2. Per-chunk read-timeout (90s) so a hung
         model raises ReadTimeout instead of blocking forever.
      3. Total turn deadline (TURN_DEADLINE_S) — if exceeded, abort.
      4. Catches httpx.ReadTimeout and an unreachable model separately so the UI
         gets a friendly German message instead of a stack-trace string.
    """
    import time
    import httpx

    sprache = texte.normalisieren(sprache) or texte.aktuell()

    # 1) Pre-flight. Zwei Faelle getrennt: "nicht eingerichtet" kann nur ein
    # Admin beheben, "nicht erreichbar" erledigt sich oft von selbst.
    if not llm_client.active_model():
        log.info("Chat row %s: kein Sprachmodell eingerichtet", row_id)
        _append_chunk(row_id, _t("kein_modell", sprache))
        _finalize(row_id, "error", sprache=sprache)
        return
    if not llm_client.is_available():
        log.warning("Chat row %s: kein Sprachmodell erreichbar — failing fast", row_id)
        _append_chunk(row_id, _t("llm_down", sprache))
        _finalize(row_id, "error", sprache=sprache)
        return
    # Ohne jeden Abgleich mit Jellyfin ist fuer die Person alles verborgen
    # (sichtbarkeit.py), der Prompt enthielte keinen einzigen Titel. Fehlt nur
    # der Abgleich eines Typs (etwa Serien), laeuft der Chat mit dem anderen;
    # der fehlende ist im Prompt ohnehin leer. Gefragt wird nur nach der
    # fragenden Person: ob es bei Mitschauenden aussteht, geht sie nichts an
    # (dann bleibt die Schnittmenge eben leer).
    if sichtbarkeit.nichts_abgeglichen(user_id):
        log.info("Chat row %s: Abgleich mit Jellyfin steht fuer user=%s aus", row_id, user_id)
        _append_chunk(row_id, _t("abgleich_ausstehend", sprache))
        _finalize(row_id, "error", sprache=sprache)
        return

    try:
        system = _build_system_prompt(user_id, message, sprache, mit=mit)
        history = preroll_history if preroll_history is not None \
                  else _recent_history_for_prompt(user_id, row_id)
        if not history or history[-1].get("content") != message:
            history.append({"role": "user", "content": message})

        messages = [{"role": "system", "content": system}] + history
        # Cloud-Modell mit Ollama als Rueckfall. Der Lesetimeout bleibt locker:
        # Hermes3 braucht kalt 2–5 min bis zum ersten Wort, und ein Denk-Modell
        # schreibt erst nach dem (herausgefilterten) Nachdenken sichtbaren Text.
        # Niedrige Temperatur, weil die Antwort ein Urteil ist: mit der Vorgabe
        # 0.7 beantwortete das Modell dieselbe Frage zweimal hintereinander
        # einmal mit Ja und einmal mit Nein.
        stream = llm_client.stream(messages, temperature=0.35, read_timeout=480.0,
                                   aufgabe="chat_gruppe" if mit else "chat")

        start = time.monotonic()
        deadline = start + TURN_DEADLINE_S
        buf = ""
        any_chunk = False
        last_chunk_at = start

        for chunk in stream:
            now = time.monotonic()
            # Hard turn-deadline (15 min)
            if now > deadline:
                log.warning("Chat row %s: hit turn deadline (%ds)",
                            row_id, TURN_DEADLINE_S)
                if buf:
                    _append_chunk(row_id, interne_begriffe_saeubern(buf))
                _append_chunk(row_id, "\n\n" + _t("llm_timeout", sprache))
                _finalize(row_id, "error", sprache=sprache)
                return
            # Inter-chunk watchdog: if tokens were flowing and stop, abort.
            if any_chunk and (now - last_chunk_at) > INTER_CHUNK_TIMEOUT_S:
                log.warning("Chat row %s: inter-chunk timeout (%ds)",
                            row_id, INTER_CHUNK_TIMEOUT_S)
                if buf:
                    _append_chunk(row_id, interne_begriffe_saeubern(buf))
                _append_chunk(row_id, "\n\n" + _t("llm_timeout", sprache))
                _finalize(row_id, "error", sprache=sprache)
                return
            # First-token deadline: if no tokens at all yet and we've waited
            # too long, abort (Ollama is stuck, not just slow).
            if not any_chunk and (now - start) > FIRST_TOKEN_DEADLINE_S:
                log.warning("Chat row %s: first-token deadline (%ds)",
                            row_id, FIRST_TOKEN_DEADLINE_S)
                _append_chunk(row_id, _t("llm_timeout", sprache))
                _finalize(row_id, "error", sprache=sprache)
                return
            if chunk:
                any_chunk = True
                last_chunk_at = now
                buf += chunk
                if len(buf) >= 24 or "\n" in buf:
                    # Satzweise, gesaeubert (siehe _INTERNE_BEGRIFFE).
                    fertig, buf = _fertige_saetze(buf)
                    if fertig:
                        _append_chunk(row_id, interne_begriffe_saeubern(fertig))

        if buf:
            _append_chunk(row_id, interne_begriffe_saeubern(buf))
        if not any_chunk:
            _append_chunk(row_id, _t("llm_timeout", sprache))
            _finalize(row_id, "error", sprache=sprache)
            return
        _finalize(row_id, "complete")

    except httpx.ReadTimeout:
        log.warning("Chat row %s: ReadTimeout (Modell haengt mitten im Strom)", row_id)
        _append_chunk(row_id, "\n\n" + _t("llm_timeout", sprache))
        _finalize(row_id, "error", sprache=sprache)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        log.warning("Chat row %s: Sprachmodell mitten im Aufruf nicht erreichbar", row_id)
        _append_chunk(row_id, _t("llm_down", sprache))
        _finalize(row_id, "error", sprache=sprache)
    except llm_client.KeinModell:
        # Zwischen Pre-flight und Aufruf umgestellt — selten, aber moeglich.
        _append_chunk(row_id, _t("kein_modell", sprache))
        _finalize(row_id, "error", sprache=sprache)
    except gemeinsam.GruppeFehler as e:
        # Zwischen Pruefung (main.py) und Faden hat jemand "Gemeinsam schauen"
        # abgeschaltet: die Meldung dazu statt eines Fehlercodes.
        _append_chunk(row_id, "⚠ " + e.text(sprache))
        _finalize(row_id, "error", sprache=sprache)
    except Exception as e:
        log.warning("LLM worker failed for row %s: %s", row_id, e)
        _finalize(row_id, "error", error=str(e), sprache=sprache)


def _faden(row_id: int, user_id: int, message: str, sprache: str,
           mit: Optional[list[int]] = None) -> None:
    """Einstieg des Chat-Fadens. threading.Thread erbt die ContextVar mit der
    Sprache der Anfrage NICHT; hier wird sie fuer diesen Faden gesetzt, damit
    auch Texte tief darunter (Fehlermeldungen aus llm_client, Stoppwoerter der
    Suche) in der Sprache des Nutzers kommen."""
    texte.setzen(sprache)
    _run_llm(row_id, user_id, message, sprache=sprache, mit=mit)


def start_turn(user_id: int, message: str, sprache: Optional[str] = None,
               mit: Optional[list[int]] = None) -> int:
    """Create the DB rows + kick off the worker. Returns the assistant row id.

    Die Sprache wird HIER geholt (der Aufruf kommt aus der Anfrage, ``texte.aktuell()``
    kennt dort die Sprache des Nutzers) und dem Faden uebergeben. ``mit``:
    Mitschauende, vom Aufrufer schon geprueft (gemeinsam.pruefen)."""
    sprache = texte.normalisieren(sprache) or texte.aktuell()
    row_id = _insert_turn(user_id, message)
    t = threading.Thread(
        target=_faden, args=(row_id, user_id, message, sprache, list(mit or [])), daemon=True,
    )
    t.start()
    return row_id


# ---------------------------------------------------------------------------
# SSE stream — tails the DB row and emits deltas
# ---------------------------------------------------------------------------

HEARTBEAT_S = 10.0   # siehe stream_assistant


def stream_assistant(row_id: int, timeout_s: float = 600.0,
                     sprache: Optional[str] = None) -> Iterator[str]:
    """Yield text chunks for SSE. Stops when the row reaches complete/error
    or the timeout elapses.

    Ein Denk-Modell schreibt minutenlang nichts Sichtbares (DeepSeek: gemessen
    3–5 min bis zum ersten Wort). Ueber die Strecke floss kein Byte, und der
    Reverse-Proxy schloss die Verbindung — im Browser stand "Keine Verbindung
    zum Server", obwohl die Antwort im Hintergrund fertig wurde. Alle
    ``HEARTBEAT_S`` Sekunden geht deshalb ein leerer Textbrocken raus; der
    Aufrufer macht daraus ein Lebenszeichen, das der Client ignoriert.
    """
    last_len = 0
    letztes_lebenszeichen = time.monotonic()
    deadline = time.monotonic() + timeout_s
    while True:
        row = _read_row(row_id)
        if not row:
            yield _t("zeile_weg", sprache)
            return
        if row.content and len(row.content) > last_len:
            delta = row.content[last_len:]
            last_len = len(row.content)
            letztes_lebenszeichen = time.monotonic()
            yield delta
        if row.status == "complete":
            return
        if row.status == "error":
            return
        jetzt = time.monotonic()
        if jetzt > deadline:
            return
        if jetzt - letztes_lebenszeichen >= HEARTBEAT_S:
            letztes_lebenszeichen = jetzt
            yield ""
        time.sleep(_POLL_INTERVAL_S)


# ---------------------------------------------------------------------------
# Legacy / debug helpers (keep callable from /chat/context endpoint)
# ---------------------------------------------------------------------------

@sichtbarkeit.mit_sicht
def chat_context(user_id: int, message: str) -> dict:
    profile = build_profile(user_id)
    candidates = _retrieve_context(message, user_id)
    return {
        "profile_summary": profile_summary_text(profile),
        "recent": profile.get("recent_movies", []),
        "candidates": candidates,
    }


# ---------------------------------------------------------------------------
# Vorberechnete Antworten der Vorschlagsknoepfe (Vorlauf, cron.py)
# ---------------------------------------------------------------------------

# So alt darf eine vorberechnete Antwort hoechstens sein. Bis 1.2.0 waren es
# 48 Stunden. Genau 24 waeren der Takt des taeglichen Laufs: die Antworten
# liefen dann Minuten vor ihrer Erneuerung ab. Veraltet werden sie ohnehin
# vorher verworfen, sobald sich der Verlauf aendert (vorlauf_verwerfen).
VORLAUF_FRISCH_STUNDEN = 30

# Wann die Antworten einer Person (Schluessel user_id) bzw. aller (None)
# zuletzt verworfen wurden. Eine Antwort, deren Berechnung VOR diesem
# Zeitpunkt begann, gilt nicht mehr: der Vorlauf rechnet mit langsamem Modell
# minutenlang, und eine Bewertung mittendrin loeschte sonst nur die alten
# Zeilen - die gerade entstehende kaeme danach "frisch" dazu. Ein Prozess,
# ein Speicher (wie bei den Passungswerten in embeddings.py).
_verworfen_um: dict[Optional[int], datetime] = {}
_verworfen_sperre = threading.Lock()


def vorlauf_verworfen_seit(user_id: int, zeitpunkt: datetime) -> bool:
    """Wurden die Antworten dieser Person ab ``zeitpunkt`` verworfen? Gleich
    zaehlt mit: unter Windows springt die Uhr nur alle rund 15 ms, Beginn der
    Berechnung und Verwerfen koennen also denselben Zeitstempel tragen - im
    Zweifel lieber neu rechnen als einen alten Stand ausliefern."""
    with _verworfen_sperre:
        stand = [t for t in (_verworfen_um.get(user_id), _verworfen_um.get(None)) if t]
    return any(t >= zeitpunkt for t in stand)


def vorlauf_frisch(row: ChatPreload) -> bool:
    return (row.created_at >= datetime.utcnow() - timedelta(hours=VORLAUF_FRISCH_STUNDEN)
            and not vorlauf_verworfen_seit(row.user_id, row.created_at))


def vorlauf_verwerfen(user_id: Optional[int] = None) -> int:
    """Vorberechnete Antworten loeschen — einer Person oder (ohne Angabe) aller.

    Fuer eine Person, sobald sich ihr Verlauf aendert (neu gesehen, bewertet,
    Favorit, ausgeblendet): die Antworten kennen den neuen Stand nicht und
    koennten genau den Film empfehlen, der gestern Abend lief. Die Knoepfe
    fragen dann live, bis der naechste Vorlauf nachzieht. Fuer alle, wenn der
    Vorlauf abgeschaltet ist oder nicht noetig war (cron.vorlauf_noetig)."""
    from sqlmodel import delete
    # Zuerst der Zeitpunkt: scheitert das Loeschen, gelten die Zeilen ueber
    # vorlauf_frisch trotzdem nicht mehr. Und nie werfen - der Aufrufer ist
    # ein Sync oder eine Bewertung, und die ist dann schon gespeichert.
    with _verworfen_sperre:
        _verworfen_um[user_id] = datetime.utcnow()
    try:
        with get_session() as s:
            abfrage = delete(ChatPreload)
            if user_id is not None:
                abfrage = abfrage.where(ChatPreload.user_id == user_id)
            n = s.exec(abfrage).rowcount or 0
            s.commit()
    except Exception as e:
        log.warning("Vorberechnete Chat-Antworten nicht geloescht (user=%s): %s", user_id, e)
        return 0
    if n:
        log.info("Vorberechnete Chat-Antworten verworfen: %d (user=%s)", n,
                 "alle" if user_id is None else user_id)
    return n


def vorlauf_uebernehmen(user_id: int, key: str, prompt: str) -> Optional[dict]:
    """Eine vorberechnete Antwort benutzen: Frage und Antwort kommen als
    fertige Zeilen in den Chat-Verlauf. Vorher standen sie nur im Browser —
    eine Rueckfrage ("und der zweite?") lief deshalb ohne Zusammenhang, und
    nach dem Neuladen war die Antwort weg.

    ``None``, wenn es keine frische Antwort zu genau dieser Frage gibt (andere
    Sprache, schon verworfen); der Aufrufer fragt dann live. Ebenso, solange
    ein Abgleich mit Jellyfin aussteht: eine Antwort von davor (bis 1.2.0
    galt ohne Abgleich kein Filter) koennte gesperrte Titel nennen."""
    if sichtbarkeit.ausstehend(user_id):
        return None
    with get_session() as s:
        row = s.get(ChatPreload, (user_id, key))
        if (row is None or not row.answer or not vorlauf_frisch(row)
                or (row.prompt or "").strip() != (prompt or "").strip()):
            return None
        frage, antwort = row.prompt, row.answer
        jetzt = datetime.utcnow()
        zeile_frage = ChatMessage(user_id=user_id, role="user", content=frage,
                                  status="complete", created_at=jetzt)
        zeile_antwort = ChatMessage(user_id=user_id, role="assistant", content=antwort,
                                    status="complete", created_at=jetzt + timedelta(microseconds=1))
        s.add(zeile_frage)
        s.add(zeile_antwort)
        # Die Antwort kennt die Sichtbarkeit von ihrem Berechnungsbeginn
        # (created_at). Wurde seither entzogen - auch gerade eben, waehrend
        # dieser Aufruf las -, kommt sie nicht in den Verlauf; der Aufrufer
        # fragt dann live.
        if not sichtbarkeit.festschreiben(s, f"u:{user_id}:", row.created_at):
            return None
        s.refresh(zeile_frage)
        s.refresh(zeile_antwort)
        return {"frage_id": zeile_frage.id, "antwort_id": zeile_antwort.id,
                "prompt": frage, "answer": antwort}


# ---------------------------------------------------------------------------
# Titel in Antworten verlinken
# ---------------------------------------------------------------------------

# Titel in einer Antwort fuehren auf ihre Detailseite (Testbericht 14.10.,
# Test 6). Verlinkt wird nur, was in Anfuehrungszeichen oder fett steht - so
# schreibt das Modell Titel laut Prompt; ein loses "Up" mitten im Satz bleibt
# Text. Die Oberflaeche zerlegt jede Zeile genauso (frontend/src/lib/kitext.js:
# erst fett, dann Anfuehrungszeichen im uebrigen Text) und schlaegt dort den
# Schluessel nach. Beide Seiten muessen gleich bleiben.
_LINK_FETT = re.compile(r"\*\*([^*\n]+?)\*\*")
_LINK_ZITAT = re.compile(r'„([^“”"\n]{1,150})[“”"]|“([^”\n]{1,150})”|"([^"\n]{1,150})"'
                         r'|»([^«\n]{1,150})«|«([^»\n]{1,150})»')
_LINK_JAHR_DANACH = re.compile(r"\s*\((\d{4})\)")
_LINK_JAHR_INNEN = re.compile(r"^(.*?)\s*\((\d{4})\)$")
_LINK_RAHMEN = re.compile(r'^[„“"»«](.*)[“”"«»]$')


def _link_schluessel(innen: str, danach: str) -> tuple[str, str, Optional[int]]:
    """(Schluessel, Name, Jahr) einer Fundstelle. Fett mit Anfuehrungszeichen
    darin zaehlt wie ohne; ein Jahr in Klammern - innen oder direkt dahinter -
    gehoert zum Schluessel und trennt "Dune" (1984) von "Dune" (2021)."""
    name = innen.strip()
    m = _LINK_RAHMEN.match(name)
    if m:
        name = m.group(1).strip()
    jahr = None
    m = _LINK_JAHR_INNEN.match(name)
    if m:
        name, jahr = m.group(1).strip(), m.group(2)
    else:
        m = _LINK_JAHR_DANACH.match(danach)
        if m:
            jahr = m.group(1)
    return (f"{name}|{jahr}" if jahr else name), name, (int(jahr) if jahr else None)


def _link_stellen(text: str) -> list[tuple[str, str, Optional[int]]]:
    """Alle Fundstellen (Schluessel, Name, Jahr) einer Antwort, Zeile fuer Zeile."""
    out = []
    for zeile in (text or "").split("\n"):
        pos = 0
        uebrig = []                   # Text zwischen den fetten Stellen
        for m in _LINK_FETT.finditer(zeile):
            uebrig.append(zeile[pos:m.start()])
            out.append(_link_schluessel(m.group(1), zeile[m.end():]))
            pos = m.end()
        uebrig.append(zeile[pos:])
        for stueck in uebrig:
            for m in _LINK_ZITAT.finditer(stueck):
                innen = next(g for g in m.groups() if g is not None)
                out.append(_link_schluessel(innen, stueck[m.end():]))
    return out


def titel_links(user_id: int, texte: list[str]) -> list[dict[str, str]]:
    """Je Text: {Schluessel: Pfad der Detailseite} fuer die Titel in
    Anfuehrungszeichen oder fett, die es in der Bibliothek gibt und die diese
    Person sehen darf. Ein Titel ohne eindeutigen Treffer (zwei Filme "Dune",
    kein Jahr dabei) bleibt Text. Wirft nie - ohne Links ist die Antwort
    trotzdem vollstaendig."""
    leer = [{} for _ in texte]
    stellen = [_link_stellen(t) for t in texte]
    if not any(stellen):
        return leer
    try:
        sicht = sichtbarkeit.laden(user_id)
        index: dict[str, list[tuple[str, str, Optional[int]]]] = {}
        with get_session() as s:
            for mid, name, jahr in s.exec(select(Movie.id, Movie.name, Movie.year)).all():
                if sicht.film(mid):
                    index.setdefault(_vergleichbar(name), []).append(("movie", mid, jahr))
            for sid, name, jahr in s.exec(select(Series.id, Series.name, Series.year)).all():
                if sicht.serie(sid):
                    index.setdefault(_vergleichbar(name), []).append(("series", sid, jahr))
    except Exception as e:
        log.warning("Titel-Links nicht berechnet: %s", e)
        return leer
    out = []
    for liste in stellen:
        links: dict[str, str] = {}
        for schluessel, name, jahr in liste:
            if schluessel in links:
                continue
            treffer = index.get(_vergleichbar(name)) or []
            if jahr is not None and len(treffer) > 1:
                # Modelle verschaetzen sich beim Jahr gern um eins: ein
                # einzelner Treffer zaehlt auch ohne passendes Jahr.
                treffer = [x for x in treffer if x[2] == jahr]
            if len(treffer) == 1:
                art, ident, _j = treffer[0]
                links[schluessel] = f"/{art}/{ident}"
        out.append(links)
    return out


def get_history(user_id: int, hours: int = HISTORY_HOURS) -> list[dict]:
    cutoff = datetime.utcnow() - timedelta(hours=hours)
    with get_session() as s:
        rows = s.exec(
            select(ChatMessage).where(ChatMessage.user_id == user_id)
        ).all()
    rows = [r for r in rows if r.created_at >= cutoff]
    rows.sort(key=lambda r: r.created_at)
    fertig = [r for r in rows if r.role == "assistant" and r.status == "complete"]
    links = dict(zip((r.id for r in fertig), titel_links(user_id, [r.content or "" for r in fertig])))
    return [
        {
            "id": r.id,
            "role": r.role,
            "content": r.content,
            "status": r.status,
            "created_at": r.created_at.isoformat(),
            "links": links.get(r.id, {}),
        }
        for r in rows
    ]


def clear_history(user_id: int) -> int:
    with get_session() as s:
        rows = s.exec(
            select(ChatMessage).where(ChatMessage.user_id == user_id)
        ).all()
        for r in rows:
            s.delete(r)
        s.commit()
    return len(rows)


# ---------------------------------------------------------------------------
# Compat for the preload cron: drain a turn synchronously.
# ---------------------------------------------------------------------------

def stream_chat(user_id: int, message: str,
                history: list[dict] | None = None,
                sprache: Optional[str] = None) -> Iterator[str]:
    """Synchronous generator used by the preload cron. Does NOT persist —
    the caller (cron.py) stores the final text in ChatPreload instead.

    ``sprache``: Sprache der Antwort. Der Vorlauf hat keine Anfrage und gibt
    die des jeweiligen Nutzers an (texte.fuer_nutzer)."""
    try:
        system = _build_system_prompt(user_id, message, sprache)
        messages: list[dict] = [{"role": "system", "content": system}]
        for turn in (history or [])[-6:]:
            if turn.get("role") in ("user", "assistant") and turn.get("content"):
                messages.append({"role": turn["role"], "content": turn["content"]})
        messages.append({"role": "user", "content": message})
        # Dieselbe niedrige Temperatur wie im echten Chat: die vorberechneten
        # Antworten sollen dieselben Urteile liefern wie eine Live-Frage.
        stream = llm_client.stream(messages, temperature=0.35, read_timeout=600.0,
                                   aufgabe="chat_vorschlaege")
        for chunk in stream:
            if chunk:
                yield chunk
    except Exception as e:
        log.warning("stream_chat failed: %s", e)
        yield f"\n{FEHLER_MARKE} {e}]"
