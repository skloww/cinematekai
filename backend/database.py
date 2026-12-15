"""CinematekAI database models — Phase 2 schema with multi-user support."""
from datetime import datetime
from typing import Optional
from sqlalchemy import event
from sqlmodel import SQLModel, Field, create_engine, Session
from config import DB_PATH


class User(SQLModel, table=True):
    # AUTOINCREMENT: die ID eines entfernten Kontos wird nie neu vergeben.
    # Ohne nahm SQLite fuer ein neues Konto hoechste ID + 1 - war das
    # entfernte Konto das zuletzt angelegte, erbte das neue alles, was unter
    # der ID noch stand oder ein laufender Auftrag spaeter schrieb.
    # Bestehende Datenbanken stellt Migration 10 um.
    __table_args__ = {"sqlite_autoincrement": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    jellyfin_user_id: str = Field(index=True, unique=True)
    jellyfin_username: str
    display_name: str = ""
    is_admin: bool = False
    created_at: datetime = Field(default_factory=datetime.utcnow)
    last_login_at: Optional[datetime] = None
    # "de", "en" oder leer (= Vorgabe aus den Einstellungen), siehe texte.py
    language: str = ""
    # Macht bei "Gemeinsam schauen" mit (gemeinsam.py): andere, die ebenfalls
    # mitmachen, duerfen dieses Konto fuer Gruppenvorschlaege auswaehlen.
    # Nur die Person selbst schaltet das ein, nie ein Admin.
    gemeinsam: bool = False
    # Hat sich die Person schon entschieden (ja oder nein)? Bis dahin fragt
    # die Oberflaeche einmal mit einem Hinweis nach (GemeinsamHinweis.svelte).
    gemeinsam_gefragt: bool = False


class UserSession(SQLModel, table=True):
    token: str = Field(primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    jf_access_token: str = ""
    expires_at: datetime = Field(default_factory=datetime.utcnow)
    created_at: datetime = Field(default_factory=datetime.utcnow)


class Movie(SQLModel, table=True):
    id: str = Field(primary_key=True)
    name: str
    year: Optional[int] = None
    runtime_min: Optional[int] = None
    community_rating: Optional[float] = None
    official_rating: Optional[str] = None
    genres: str = ""
    studios: str = ""
    directors: str = ""
    actors: str = ""
    characters: str = ""          # csv of character/role names
    overview: str = ""
    tagline: str = ""
    collection_ids: str = ""      # csv of Jellyfin BoxSet IDs
    collection_names: str = ""    # csv, denormalized for search
    # TMDB-ID aus Jellyfins ProviderIds — Schluessel fuer die "Wer das mochte,
    # mochte auch"-Listen und fuer den Abgleich mit Filmen ausserhalb der Sammlung.
    tmdb_id: Optional[str] = None
    # Ton- und Untertitelsprachen als kommagetrennte ISO-639-1-Kuerzel, in der
    # Reihenfolge der Spuren in der Datei ("de,en"). Leerer String heisst
    # "keine Angabe" — NICHT "kein Ton": 32 Filme haben Tonspuren ohne
    # Sprachkennung. Wer danach filtert, muss den Unterschied beachten.
    audio_languages: str = ""
    subtitle_languages: str = ""
    date_added: Optional[datetime] = None
    embedded: bool = False
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class Series(SQLModel, table=True):
    id: str = Field(primary_key=True)              # Jellyfin Series-ID
    name: str
    year: Optional[int] = None
    end_year: Optional[int] = None                 # None = laufend
    runtime_min_avg: Optional[int] = None
    community_rating: Optional[float] = None
    official_rating: Optional[str] = None
    genres: str = ""
    studios: str = ""
    creators: str = ""                             # csv (People.Type=='Creator')
    actors: str = ""
    characters: str = ""                           # csv (People.Role)
    overview: str = ""
    tagline: str = ""
    # Gezaehlt aus der Episode-Tabelle (sync.recount_series_episodes), nicht aus
    # Jellyfins RecursiveItemCount — das lieferte durchweg zu kleine Werte
    # (Bonanza 32 statt 431 Folgen) und verfaelschte auch den Fortschritt.
    season_count: int = 0                          # ohne Staffel 0
    episode_count: int = 0                         # regulaere Folgen, ohne Specials
    special_count: int = 0                         # Staffel 0: Making-of, Recaps
    status: str = "continuing"                     # 'continuing' | 'ended'
    tmdb_id: Optional[str] = None                  # siehe Movie.tmdb_id
    # TVDB-ID aus Jellyfins ProviderIds. Nur fuer den Link nach Sonarr: dessen
    # Suche kennt "tvdb:<id>", aber keine TMDB-ID (loeschempfehlung.py).
    tvdb_id: Optional[str] = None
    # Wie Movie.audio_languages — aber nicht aus dem Serien-Eintrag selbst:
    # eine Serie ist in Jellyfin ein Ordner ohne Mediendatei und liefert gar
    # keine MediaStreams. Die Werte entstehen im Episoden-Sync als Vereinigung
    # ueber alle vorhandenen Folgen (siehe sync.sync_episodes_for_series).
    audio_languages: str = ""
    subtitle_languages: str = ""
    date_added: Optional[datetime] = None
    embedded: bool = False
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class Collection(SQLModel, table=True):
    id: str = Field(primary_key=True)
    name: str
    overview: str = ""
    movie_count: int = 0


class Episode(SQLModel, table=True):
    id: str = Field(primary_key=True)              # Jellyfin Episode-ID
    series_id: str = Field(foreign_key="series.id", index=True)
    season: Optional[int] = None
    episode: Optional[int] = None
    name: str = ""
    overview: str = ""
    runtime_min: Optional[int] = None
    air_date: Optional[datetime] = None
    embedded: bool = False
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class SeriesProgress(SQLModel, table=True):
    user_id: int = Field(foreign_key="user.id", primary_key=True)
    series_id: str = Field(foreign_key="series.id", primary_key=True)
    episodes_watched: int = 0
    total_episodes: int = 0
    next_up_id: Optional[str] = None       # Jellyfin Episode-ID
    next_up_label: str = ""                # "S2E5"
    last_played: Optional[datetime] = None
    is_favorite: bool = False
    state: str = "not_started"             # not_started|watching|completed|abandoned
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    # "Weiter oder weg?": die Entscheidung der Person ('keep' | 'drop' | '').
    # Eigene Spalten, weil der Sync ``state`` jede Nacht aus Jellyfin neu
    # berechnet - dort gespeichert, war die Entscheidung am naechsten Tag weg.
    # ``coq_folgen``: gesehene Folgen beim Entscheiden. Schaut die Person
    # danach weiter, gilt die Entscheidung nicht mehr.
    coq_entscheidung: str = ""
    coq_am: Optional[datetime] = None
    coq_folgen: int = 0
    # Bewertung 0-10 wie bei Filmen (Migration 012), gespiegelt nach Jellyfin.
    user_rating: Optional[float] = None


class Staffel(SQLModel, table=True):
    """Eine regulaere Staffel (ab 1) mit mindestens einer Folge als Datei - fuer
    "Aufraeumen" (loeschempfehlung.py). Schreibt der naechtliche Folgen-Sync
    (sync.sync_episodes_for_series); Platzhalter-Folgen ohne Datei
    (LocationType "Virtual") zaehlen nicht."""
    series_id: str = Field(foreign_key="series.id", primary_key=True)
    season: int = Field(primary_key=True)
    season_id: Optional[str] = None                # Jellyfin-ID der Staffel
    folgen: int = 0                                # Folgen mit Datei
    laufzeit_min: Optional[int] = None
    hinzugefuegt: Optional[datetime] = None        # juengste Folge (DateCreated)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class StaffelStand(SQLModel, table=True):
    """Sehstand einer Person je Staffel - fuer "Aufraeumen": Wer in Staffel 4
    steckt, braucht Staffel 5 noch. Schreibt sync.sync_series_progress aus
    denselben Folgen-Abrufen wie SeriesProgress (kein Abruf mehr)."""
    user_id: int = Field(foreign_key="user.id", primary_key=True)
    series_id: str = Field(primary_key=True)
    season: int = Field(primary_key=True)
    folgen: int = 0                                # Folgen mit Datei
    gesehen: int = 0                               # davon gesehen
    gesehen_ohne_datum: bool = False               # gesehen, aber ohne LastPlayedDate
    zuletzt: Optional[datetime] = None             # zuletzt eine Folge davon gesehen
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class WatchState(SQLModel, table=True):
    user_id: int = Field(foreign_key="user.id", primary_key=True)
    movie_id: str = Field(foreign_key="movie.id", primary_key=True)
    played: bool = False
    play_count: int = 0
    last_played: Optional[datetime] = None
    user_rating: Optional[float] = None
    is_favorite: bool = False
    # Resume position — Jellyfin tracks PlaybackPositionTicks for partially
    # watched movies. > 0 AND played==False = "continue watching" candidate.
    playback_position_ticks: int = 0
    runtime_ticks: int = 0   # mirror of Movie.RunTimeTicks for % calc
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class SichtbarerTitel(SQLModel, table=True):
    """Ein Film oder eine Serie, den bzw. die ein Konto laut Jellyfin sehen
    darf (Bibliotheksfreigaben, Altersgrenze, gesperrte Tags; siehe
    sichtbarkeit.py).

    Eine Zeile je Person und Titel statt einer JSON-Liste: so lassen sich die
    seitenweise abgerufenen Listen (limit/offset) direkt im SQL filtern, und
    der Bild-Proxy prueft einen einzelnen Titel ueber den Primaerschluessel,
    statt fuer jedes Poster die ganze Menge zu laden. ``item_id`` steht vor
    ``media_type``, damit die Abfrage "Person + Titel" den Index nutzt.
    """
    user_id: int = Field(foreign_key="user.id", primary_key=True)
    item_id: str = Field(primary_key=True)
    media_type: str = Field(primary_key=True)        # "movie" | "series"


class SichtbarkeitStand(SQLModel, table=True):
    """Ob und wann die sichtbare Menge einer Person je Typ gespeichert wurde.

    Trennt "noch nie abgeglichen" von "abgeglichen, sieht nichts" (Zeile mit
    ``anzahl`` 0). Seit 1.2.0 ist beides nach aussen gleich: ohne Zeile ist
    fuer diesen Typ alles verborgen (fail-closed), bis ein Abgleich gelingt -
    vorher galt dann gar kein Filter. Die Zeile sagt aber, ob der Abgleich
    noch aussteht (Hinweis in der Oberflaeche, Nachholen im Hintergrund,
    siehe sichtbarkeit.ausstehend).
    """
    user_id: int = Field(foreign_key="user.id", primary_key=True)
    media_type: str = Field(primary_key=True)        # "movie" | "series"
    anzahl: int = 0
    synced_at: datetime = Field(default_factory=datetime.utcnow)


class SyncState(SQLModel, table=True):
    id: int = Field(default=1, primary_key=True)
    last_sync_at: Optional[datetime] = None
    last_movie_count: int = 0


class RecommendationCache(SQLModel, table=True):
    key: str = Field(primary_key=True)
    payload_json: str
    created_at: datetime = Field(default_factory=datetime.utcnow)


class ChatMessage(SQLModel, table=True):
    """Persisted chat history. Kept 24h so the user can close the tab
    during a slow LLM generation and come back later to read the reply."""
    # AUTOINCREMENT: eine geloeschte Zeile (Titel entzogen, Konto entfernt)
    # gibt ihre ID nie wieder her. Sonst schrieb eine noch laufende Antwort
    # in die naechste neue Chat-Zeile, womoeglich die einer anderen Person.
    # Bestehende Datenbanken stellt Migration 11 um.
    __table_args__ = {"sqlite_autoincrement": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    role: str                               # 'user' | 'assistant'
    content: str = ""
    status: str = "complete"                # 'streaming' | 'complete' | 'error'
    created_at: datetime = Field(default_factory=datetime.utcnow, index=True)


class ChatPreload(SQLModel, table=True):
    """Pre-computed answers for the default chat suggestion chips.
    Generated nightly so clicking a chip feels instant instead of waiting
    60-120 s for Hermes3."""
    user_id: int = Field(foreign_key="user.id", primary_key=True)
    prompt_key: str = Field(primary_key=True)       # stable slug for the chip
    prompt: str                                     # the actual question shown
    answer: str = ""
    created_at: datetime = Field(default_factory=datetime.utcnow)


class Watchlist(SQLModel, table=True):
    """Merkliste — rein lokal.

    Jellyfin kennt keine Watchlist, deshalb gibt es hier nichts nach draussen
    zu spiegeln (anders als bei Favoriten und Bewertungen). `item_id` zeigt je
    nach `media_type` auf einen Film oder eine Serie; bewusst ohne
    Fremdschluessel, damit ein geloeschter Titel den Eintrag nicht blockiert —
    der Cron-Job `prune_stale` raeumt Waisen weg.
    """
    user_id: int = Field(foreign_key="user.id", primary_key=True)
    item_id: str = Field(primary_key=True)
    media_type: str = "movie"            # "movie" | "series"
    added_at: datetime = Field(default_factory=datetime.utcnow)


class NotInterested(SQLModel, table=True):
    """„Nicht interessiert" — blendet einen Titel zeitlich begrenzt aus.

    Bewusst mit Ablaufdatum statt dauerhaft: Geschmack aendert sich, und eine
    unwiderrufliche Sperre waere fuer einen Haushaltskatalog zu grob.
    """
    user_id: int = Field(foreign_key="user.id", primary_key=True)
    item_id: str = Field(primary_key=True)
    until: datetime                      # bis wann ausgeblendet
    created_at: datetime = Field(default_factory=datetime.utcnow)


class TmdbRecommendation(SQLModel, table=True):
    """TMDB-Liste „Wer das mochte, mochte auch" je Quelltitel, zwischengespeichert.

    TMDB leitet diese Listen aus dem Verhalten seiner Nutzer ab. Das ist die
    Schwarm-Information, die eine reine Inhaltsaehnlichkeit ueber Embeddings
    nicht hat — "Blade Runner" und "Drive" liegen im Vektorraum weit
    auseinander, bei TMDB aber nah beieinander.

    ``payload_json`` enthaelt die Treffer als Liste von Dicts
    (tmdb_id, title, year, poster_path, overview, vote_average, vote_count).

    TMDB erlaubt hoechstens 6 Monate Zwischenspeicherung; Zeilen aelter als
    170 Tage loescht tmdb_client.aufraeumen() taeglich.
    """
    source_tmdb_id: str = Field(primary_key=True)
    media_type: str = Field(primary_key=True)      # "movie" | "tv"
    payload_json: str = "[]"
    fetched_at: datetime = Field(default_factory=datetime.utcnow)


class PersonEinstellung(SQLModel, table=True):
    """Einstellungen, die nur die Person selbst aendert (Seite "Mein Konto",
    persoenlich.py). Fehlt die Zeile, gelten die Vorgaben.

    Eigene Tabelle statt neuer Spalten in ``user``: Migration 10 baut
    ``user`` aus dem Modell neu, und eine neue Pflichtspalte ohne Vorgabe in
    der Datenbank liesse ein Update von vor 1.2 scheitern. Neue Tabellen legt
    ``init_db`` (create_all) beim Start von selbst an.
    """
    user_id: int = Field(foreign_key="user.id", primary_key=True)
    # Wenn jemand anderes einen Film als gemeinsam gesehen markiert:
    # "fragen" (jedes Mal nachfragen), "immer" (ohne Nachfrage uebernehmen,
    # mit Hinweis) oder "nie".
    gesehen_markieren: str = "fragen"
    # Eigene Jellyfin-Herzen bei "Gemeinsam schauen" zeigen ("Zeig mal deinen
    # Lieblingsfilm"). Vorgabe aus: Favoriten bleiben sonst privat.
    lieblinge_zeigen: bool = False
    # "Listen in Jellyfin" (wiedergabelisten.py): eigene Wiedergabelisten im
    # Jellyfin-Konto der Person. Vorgabe aus: CinematekAI schreibt nur in
    # ein Konto, wenn die Person es selbst einschaltet. Spalte seit
    # Migration 14.
    jellyfin_listen: bool = False
    geaendert_am: datetime = Field(default_factory=datetime.utcnow)


class JellyfinListe(SQLModel, table=True):
    """Von CinematekAI angelegte Wiedergabelisten in Jellyfin
    (wiedergabelisten.py). Nur eine ID, die hier steht, darf die App dort je
    loeschen. ``inhalt``: Film-IDs in Reihenfolge, wie zuletzt geschrieben."""
    user_id: int = Field(foreign_key="user.id", primary_key=True)
    art: str = Field(primary_key=True)          # fuer_dich | merkliste | gemeinsam
    playlist_id: str = ""
    name: str = ""
    inhalt: str = ""
    geaendert_am: datetime = Field(default_factory=datetime.utcnow)


class Kennenlernen(SQLModel, table=True):
    """Ergebnis des Kennenlern-Interviews (kennenlernen.py): Genres,
    Lieblingstitel, No-Go-Genres, mit Kindern. Die Antworten selbst werden
    nie gespeichert. Nur die Person sieht es, nur ihre eigenen Vorschlaege
    nutzen es."""
    user_id: int = Field(foreign_key="user.id", primary_key=True)
    ergebnis_json: str = "{}"
    erstellt_am: datetime = Field(default_factory=datetime.utcnow)


class GemeinsamGesehen(SQLModel, table=True):
    """"Als gemeinsam gesehen markieren" (gemeinsam_gesehen.py): je
    betroffener Person eine Zeile, auch fuer die markierende selbst.

    ``aktion`` fasst die Zeilen eines Klicks zusammen (fuer ihr Rueckgaengig).
    ``status``: "offen" (Nachfrage steht aus), "markiert" (in Jellyfin
    geschrieben) oder "eigen" (die markierende Person kannte den Film schon;
    die Zeile traegt nur das Rueckgaengig, damit dessen Antwort nichts ueber
    die anderen verraet). ``hinweis``: die Person hat "immer" eingestellt und soll
    noch erfahren, dass markiert wurde. ``stand_json``: Jellyfin-Stand vor und
    nach dem Schreiben - Rueckgaengig stellt "vorher" nur wieder her, solange
    Jellyfin noch genau "nachher" zeigt. Zeilen werden geloescht, sobald sie
    erledigt sind; spaetestens raeumt cron.job_prune_stale sie weg.

    Zwei Personen-Spalten: ``konten.daten_loeschen`` und ``reste_entfernen``
    behandeln die Tabelle eigens. AUTOINCREMENT, weil die ID nach aussen geht.
    """
    __table_args__ = {"sqlite_autoincrement": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    aktion: str = Field(index=True)
    von_user_id: int = Field(foreign_key="user.id", index=True)
    an_user_id: int = Field(foreign_key="user.id", index=True)
    movie_id: str
    gesehen_am: datetime                    # Zeitpunkt des Markierens (UTC)
    status: str = "offen"                   # offen | markiert | eigen
    hinweis: bool = False
    stand_json: str = ""
    erstellt_am: datetime = Field(default_factory=datetime.utcnow)


class GemeinsamRunde(SQLModel, table=True):
    """Eine Wisch- oder Veto-Runde von "Gemeinsam schauen" (runden.py).

    ``mitglieder``: Konto-IDs als "-3-5-7-" (die startende Person zuerst),
    damit ``konten`` die Runden einer Person mit LIKE findet. ``titel_json``:
    die Titel der Runde, beim Start fuer die ganze Gruppe berechnet.
    ``stimmen_json``: {"<user_id>": ...} - beim Wischen {movie_id: ja/nein},
    beim Veto die gestrichene movie_id. Nach aussen geht nie, wer wofuer
    gestimmt hat. Kurzlebig: das naechtliche Aufraeumen loescht Runden einen
    Tag nach ``laeuft_bis``. AUTOINCREMENT, weil die ID nach aussen geht.
    """
    __table_args__ = {"sqlite_autoincrement": True}

    id: Optional[int] = Field(default=None, primary_key=True)
    art: str = "wischen"                    # wischen | veto
    von_user_id: Optional[int] = Field(default=None, index=True)   # None: ausgestiegen
    mitglieder: str = ""
    media_type: str = "movie"               # movie | series | any
    titel_json: str = "[]"
    stimmen_json: str = "{}"
    status: str = Field(default="offen", index=True)   # offen | fertig | abgebrochen | abgelaufen
    ergebnis: Optional[str] = None          # movie_id
    ergebnis_art: Optional[str] = None      # einig | naechste | veto | keins
    erstellt_am: datetime = Field(default_factory=datetime.utcnow)
    geaendert_am: datetime = Field(default_factory=datetime.utcnow)
    laeuft_bis: datetime = Field(default_factory=datetime.utcnow)


class GemeinsamAbend(SQLModel, table=True):
    """Was eine Gruppe gemeinsam ausgewaehlt oder gesehen hat - nur fuer den
    Fairness-Hinweis ("Heute ist Ben dran", runden.wer_ist_dran).

    ``mitglieder`` sortiert als "-3-5-7-" (dieselbe Gruppe = derselbe Text).
    Wer bei einem Abend "gewonnen" hat, steht hier nicht; das rechnet die
    Abfrage aus den aktuellen Profilen. Aufbewahrt ABEND_TAGE (runden.py).
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    mitglieder: str = Field(default="", index=True)
    movie_id: str = ""
    datum: datetime = Field(default_factory=datetime.utcnow, index=True)


class LoeschBehalten(SQLModel, table=True):
    """Titel, die ein Admin in der Loeschempfehlung mit "Behalten" aus der
    Liste genommen hat (loeschempfehlung.py). Gilt fuer alle Admins."""
    item_id: str = Field(primary_key=True)
    media_type: str = "movie"               # "movie" | "series" | "season"
    erstellt_am: datetime = Field(default_factory=datetime.utcnow)


class SeerrAnfrage(SQLModel, table=True):
    """Eine Anfrage aus Seerr (seerr.py) - nur gelesen, nie dorthin geschrieben.

    ``id``: die ID der Anfrage in Seerr. ``user_id``: das Konto hier, dessen
    Jellyfin-Konto in Seerr angefragt hat (None: in Seerr ohne Jellyfin-
    Verknuepfung oder hier ohne Konto). ``staffeln``: bei Serien die
    angefragten Staffeln als "1,2". ``status``: Status der Anfrage in Seerr
    (1 offen, 2 genehmigt, 3 abgelehnt, 4 fehlgeschlagen, 5 erledigt).
    Jeder Abgleich ersetzt die Tabelle komplett.
    """
    id: int = Field(primary_key=True)
    user_id: Optional[int] = Field(default=None, index=True)
    tmdb_id: str = Field(default="", index=True)
    media_type: str = "movie"               # "movie" | "series"
    staffeln: str = ""
    status: int = 0
    angefragt_am: datetime = Field(default_factory=datetime.utcnow)


class TrailerClip(SQLModel, table=True):
    """Stand der Trailer-Clips (trailerclips.py) je Film/Serie, nach
    Jellyfin-ID. Woher der Clip stammt (YouTube-ID, Kanal, offiziell laut
    TMDB), wann er geladen und zuletzt geprueft wurde, und - wenn es keinen
    gab oder der Download scheiterte - seit wann, damit erst nach 30 Tagen
    neu versucht wird. Legt ``init_db`` (create_all) von selbst an."""
    item_id: str = Field(primary_key=True)
    name: str = ""
    key: str = ""                       # YouTube-ID des vorhandenen Clips, "" = unbekannt
    kanal: str = ""
    offiziell: Optional[bool] = None
    qualitaet: str = ""                 # offiziell | ohne_logo | sammelkanal | unbekannt | ""
    start: Optional[float] = None       # Sekunde im Trailer, an der der Clip beginnt
    geladen_am: Optional[datetime] = None
    geprueft_am: Optional[datetime] = None
    fehlschlag: str = ""                # "" | kein_trailer | download
    fehlschlag_am: Optional[datetime] = None
    fehler: str = ""


class LlmAufruf(SQLModel, table=True):
    """Ein Aufruf eines Sprachmodells — fuer das KI-Protokoll (ki_protokoll.py).

    Ob ein Hauptmodell samt Rueckfall auf Dauer traegt, soll sich an echten
    Zahlen zeigen statt am Eindruck:
    jede Anfrage, ob gelungen, gescheitert oder auf den Rueckfall ausgewichen,
    steht hier. Das Container-Log taugt dafuer nicht, es wird nach wenigen Tagen
    rotiert. Aufbewahrt wird 180 Tage (Aufraeumen im naechtlichen prune_stale).
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    zeit: datetime = Field(default_factory=datetime.utcnow, index=True)   # UTC
    aufgabe: str = Field(default="sonstiges", index=True)  # chat, kurator, begruendung, ...
    rolle: str = "haupt"             # haupt | rueckfall
    anbieter: str = ""
    modell: str = ""
    ok: bool = True
    fehlerart: str = ""              # zeitueberschreitung, http_504, leer, abgebrochen, ...
    fehlertext: str = ""             # gekuerzt, ohne Schluessel
    dauer_ms: int = 0
    erstes_wort_ms: Optional[int] = None   # nur bei gestreamten Antworten
    tokens_ein: Optional[int] = None
    tokens_aus: Optional[int] = None


_engine = create_engine(
    f"sqlite:///{DB_PATH}", echo=False,
    connect_args={"check_same_thread": False},
)


def _natuerlich_schluessel(text: str) -> tuple:
    """Sortierschluessel "wie ein Mensch": Zahlen als Zahlen, Gross/klein und
    Akzente egal. SQLite vergleicht sonst Byte fuer Byte - im Test stand
    "2 Fast 2 Furious" hinter "12 Years a Slave", Kleingeschriebenes hinter
    "Z" und "Über" hinter allem."""
    import re
    import unicodedata
    flach = "".join(c for c in unicodedata.normalize("NFKD", text or "")
                    if not unicodedata.combining(c)).casefold()
    return tuple((0, int(t), "") if t.isdigit() else (1, 0, t)
                 for t in re.findall(r"\d+|\D+", flach))


def _natuerlich(a: str, b: str) -> int:
    ka, kb = _natuerlich_schluessel(a), _natuerlich_schluessel(b)
    return (ka > kb) - (ka < kb)


@event.listens_for(_engine, "connect")
def _sortierung_anmelden(dbapi_conn, _record):
    # Fuer ORDER BY ... COLLATE natuerlich (Filme- und Serienliste, A-Z).
    dbapi_conn.create_collation("natuerlich", _natuerlich)


def init_db():
    SQLModel.metadata.create_all(_engine)


def get_session() -> Session:
    return Session(_engine)
