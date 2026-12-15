"""CinematekAI — schlanke, versionierte Datenbank-Migrationen.

Bis hierhin gab es nur `SQLModel.metadata.create_all()`. Das legt fehlende
Tabellen und Spalten *nicht nachtraeglich* an und aendert nie Daten — jede
Schema-Aenderung brauchte deshalb ein Wegwerf-Skript von Hand
(`_migrate_tvc.py` und Verwandte). Alembic waere fuer zwei Nutzer und eine
SQLite-Datei ueberdimensioniert; hier reicht eine nummerierte Liste.

Regeln:
  * Migrationen laufen genau einmal, in Reihenfolge, beim Start.
  * Jede bekommt eine fortlaufende Nummer und eine kurze Beschreibung.
  * Sie muessen idempotent sein — ein zweiter Lauf darf nichts kaputtmachen.
  * Angewandte Versionen stehen in `schema_migration`.
"""
from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import text
# database.py haelt die Engine privat; hier wird sie bewusst direkt genutzt,
# weil Migrationen unterhalb der ORM-Ebene arbeiten.
from database import _engine as engine

log = logging.getLogger("cinematekai.migrations")


def _column_exists(conn, table: str, column: str) -> bool:
    rows = conn.execute(text(f'PRAGMA table_info("{table}")')).fetchall()
    return any(r[1] == column for r in rows)


# --------------------------------------------------------------------------
# Die einzelnen Schritte
# --------------------------------------------------------------------------

def _m001_blank_jf_access_tokens(conn) -> str:
    """Jellyfin-Zugriffstoken aus bestehenden Sitzungen entfernen.

    Der Token wurde beim Login gespeichert, aber nirgends verwendet: alle
    Jellyfin-Aufrufe laufen ueber den geteilten Admin-Key. Im Klartext in der
    Datenbank war er damit reine Haftung ohne Gegenwert. Die Spalte bleibt
    bestehen (leerer String), damit kein Schema-Umbau noetig ist.
    """
    if not _column_exists(conn, "usersession", "jf_access_token"):
        return "Spalte nicht vorhanden — nichts zu tun"
    n = conn.execute(text(
        "select count(*) from usersession where jf_access_token != ''"
    )).scalar_one()
    conn.execute(text("update usersession set jf_access_token = ''"))
    return f"{n} Token geleert"


def _m002_tmdb_ids(conn) -> str:
    """Spalte ``tmdb_id`` fuer Filme und Serien.

    Gefuellt wird sie vom naechsten Bibliotheks-Sync aus Jellyfins ProviderIds.
    """
    added = []
    for table in ("movie", "series"):
        if not _column_exists(conn, table, "tmdb_id"):
            conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN tmdb_id VARCHAR'))
            added.append(table)
    return ("ergaenzt in " + ", ".join(added)) if added else "bereits vorhanden"


def _m003_special_count(conn) -> str:
    """Spalte ``special_count`` fuer Serien (Staffel 0).

    Gefuellt vom naechsten Episoden-Sync ueber ``recount_series_episodes``.
    """
    if _column_exists(conn, "series", "special_count"):
        return "bereits vorhanden"
    conn.execute(text('ALTER TABLE "series" ADD COLUMN special_count INTEGER NOT NULL DEFAULT 0'))
    return "ergaenzt"


def _m004_sprachspalten(conn) -> str:
    """Spalten ``audio_languages`` und ``subtitle_languages`` fuer Filme und Serien.

    Bis hierhin stand in der Datenbank nirgends, in welcher Sprache ein Titel
    zu hoeren ist. Auf „einen Film auf Deutsch" konnte der Chat deshalb nur
    raten — und lag dabei meistens falsch: gemessen am 29.09.2026 haben 385
    von 450 Filmen gar keine deutsche Tonspur.

    Gefuellt werden die Spalten vom naechsten Bibliotheks-Sync (Filme) bzw.
    Episoden-Sync (Serien). Leerer String heisst „keine Angabe", nicht „kein
    Ton" — es gibt Dateien mit Tonspur ohne Sprachkennung.
    """
    added = []
    for table in ("movie", "series"):
        for column in ("audio_languages", "subtitle_languages"):
            if _column_exists(conn, table, column):
                continue
            # NOT NULL braucht in SQLite einen Default; '' ist zugleich der
            # Wert, den das Modell fuer "noch nichts bekannt" vorsieht.
            conn.execute(text(
                'ALTER TABLE "%s" ADD COLUMN %s VARCHAR NOT NULL DEFAULT \'\''
                % (table, column)
            ))
            added.append(f"{table}.{column}")
    return ("ergaenzt: " + ", ".join(added)) if added else "bereits vorhanden"


def _m005_sprache_je_nutzer(conn) -> str:
    """Spalte ``language`` fuer Nutzer: gewaehlte Sprache der Oberflaeche.

    Leer heisst "keine eigene Wahl" — dann gilt die Vorgabe aus den
    Einstellungen (Allgemein -> Sprache). Bestehende Nutzer behalten damit
    genau das bisherige Deutsch.
    """
    if _column_exists(conn, "user", "language"):
        return "bereits vorhanden"
    conn.execute(text('ALTER TABLE "user" ADD COLUMN language VARCHAR NOT NULL DEFAULT \'\''))
    return "ergaenzt"


def _table_exists(conn, table: str) -> bool:
    return conn.execute(text(
        "select 1 from sqlite_master where type = 'table' and name = :n"
    ), {"n": table}).first() is not None


def _m006_sichtbarkeit(conn) -> str:
    """Tabellen fuer die sichtbaren Titel je Konto (siehe sichtbarkeit.py).

    Bisher bekam jede Person den ganzen Katalog des Bibliothekskontos zu sehen,
    auch Titel, die Jellyfin ihrem eigenen Konto sperrt. Die Tabellen starten
    leer; leer hiess damals "kein Filter" (Verhalten wie bisher), bis der
    naechste Sync die Mengen fuellt. Seit 1.2.0 heisst leer "alles verborgen",
    bis ein Abgleich gelingt (siehe sichtbarkeit.py).

    ``create_all`` beim Start legt die Tabellen in der Regel schon vorher an.
    Die Migration sorgt trotzdem selbst dafuer, damit das Schema nicht davon
    abhaengt, in welcher Reihenfolge jemand init_db und die Migrationen
    aufruft. Angelegt wird aus der Modellbeschreibung (SQLAlchemy-Core), damit
    Spalten und Schluessel exakt zu database.py passen.
    """
    from database import SichtbarerTitel, SichtbarkeitStand
    angelegt = []
    for modell in (SichtbarkeitStand, SichtbarerTitel):
        tabelle = modell.__table__
        if not _table_exists(conn, tabelle.name):
            tabelle.create(conn)
            angelegt.append(tabelle.name)
    return ("angelegt: " + ", ".join(angelegt)) if angelegt else "bereits vorhanden"


def _m007_vektorspeicher(conn) -> str:
    """Tabelle ``vektor`` fuer den eigenen Vektorspeicher (vektorspeicher.py).

    Seit 1.1.0 liegen die Einbettungen hier statt in ChromaDB (data/chroma).
    Die Tabelle startet leer. Die alten Vektoren uebernimmt erst der
    Startschritt embeddings.beim_start aus einem Export
    (tools/chroma_export.py), nicht diese Migration: sie laeuft nur einmal,
    ein Export kann aber auch spaeter noch kommen. Ohne Export baut der
    naechste Einbett-Lauf den Bestand neu auf.

    Dieselbe Anweisung wie im Speicher selbst (CREATE TABLE IF NOT EXISTS),
    damit Schema und Speicher nicht auseinanderlaufen koennen.
    """
    from vektorspeicher import TABELLE_SQL
    if _table_exists(conn, "vektor"):
        return "bereits vorhanden"
    conn.execute(text(TABELLE_SQL))
    return "angelegt"


def _m008_gemeinsam(conn) -> str:
    """Spalten ``gemeinsam`` und ``gemeinsam_gefragt`` fuer Nutzer.

    ``gemeinsam``: macht bei "Gemeinsam schauen" mit. Startet fuer alle aus
    (0). Einschalten kann es nur die Person selbst; bis dahin taucht niemand
    in einer Gruppenauswahl auf.
    ``gemeinsam_gefragt``: hat sich schon entschieden. Startet ebenfalls mit
    0, damit die Oberflaeche jede Person einmal nach der neuen Funktion fragt.
    """
    added = []
    for column in ("gemeinsam", "gemeinsam_gefragt"):
        if not _column_exists(conn, "user", column):
            conn.execute(text(f'ALTER TABLE "user" ADD COLUMN {column} BOOLEAN NOT NULL DEFAULT 0'))
            added.append(column)
    return ("ergaenzt: " + ", ".join(added)) if added else "bereits vorhanden"


def _m009_weiter_oder_weg(conn) -> str:
    """Spalten fuer die Entscheidung bei "Weiter oder weg?" (SeriesProgress).

    Bis 1.2.0 wurde sie in ``state`` geschrieben, das der Sync jede Nacht
    neu setzt - und "Weitermachen" scheiterte ohnehin mit HTTP 500.
    """
    added = []
    for spalte, typ in (("coq_entscheidung", "VARCHAR NOT NULL DEFAULT ''"),
                        ("coq_am", "DATETIME"),
                        ("coq_folgen", "INTEGER NOT NULL DEFAULT 0")):
        if not _column_exists(conn, "seriesprogress", spalte):
            conn.execute(text(f'ALTER TABLE "seriesprogress" ADD COLUMN {spalte} {typ}'))
            added.append(spalte)
    return ("ergaenzt: " + ", ".join(added)) if added else "bereits vorhanden"


# Tabellen und Schluessel, unter denen Daten einer Person liegen (wie in
# konten.py; hier nur gelesen, um die hoechste je benutzte ID zu finden).
_PERSONEN_TABELLEN = ("usersession", "watchstate", "seriesprogress", "staffelstand", "watchlist",
                      "notinterested", "chatmessage", "chatpreload", "sichtbarertitel", "sichtbarkeitstand",
                      "personeinstellung", "kennenlernen", "jellyfinliste")
# Tabellen mit zwei Personen-Spalten (konten.ZWEI_PERSONEN)
_ZWEI_PERSONEN = (("gemeinsamgesehen", ("von_user_id", "an_user_id")),)


def _tabelle_sql(conn, name: str):
    return conn.execute(text("select sql from sqlite_master where type = 'table' and name = :n"),
                        {"n": name}).scalar()


def _hoechste_benutzte_id(conn) -> int:
    """Die hoechste Konto-ID, die irgendwo noch vorkommt - auch in Resten
    frueher entfernter Konten (bis 1.2.0 blieben die stehen)."""
    hoechste = conn.execute(text('select coalesce(max(id), 0) from "user"')).scalar() or 0
    for tab in _PERSONEN_TABELLEN:
        if _tabelle_sql(conn, tab) is not None:
            n = conn.execute(text(f'select coalesce(max(user_id), 0) from "{tab}"')).scalar() or 0
            hoechste = max(hoechste, int(n))
    for tab, spalten in _ZWEI_PERSONEN:
        if _tabelle_sql(conn, tab) is not None:
            for sp in spalten:
                n = conn.execute(text(f'select coalesce(max("{sp}"), 0) from "{tab}"')).scalar() or 0
                hoechste = max(hoechste, int(n))
    if _tabelle_sql(conn, "recommendationcache") is not None:
        for (schluessel,) in conn.execute(text(
                "select key from recommendationcache where key like 'u:%' or key like 'gemeinsam:%'")):
            teile = schluessel.split(":")
            if teile[0] == "u" and len(teile) > 1:
                kandidaten = [teile[1]]
            elif len(teile) > 2:
                kandidaten = teile[2].split("-")
            else:
                kandidaten = []
            hoechste = max([hoechste] + [int(k) for k in kandidaten if k.isdigit()])
    # Profilvektoren (Vektorspeicher, dieselbe Datei): "Konto entfernen"
    # loeschte sie bis 1.2.0 nicht. Bliebe einer ueber der Zaehlung, bekaeme
    # das naechste neue Konto mit dieser ID den Geschmack der entfernten Person.
    if _tabelle_sql(conn, "vektor") is not None:
        for sammlung, item_id in conn.execute(text(
                "select sammlung, item_id from vektor where sammlung like 'user%profiles%'")):
            if ((sammlung == "user_profiles" or sammlung.startswith("user_profiles__"))
                    and str(item_id).isdigit()):
                hoechste = max(hoechste, int(item_id))
    return hoechste


def _zaehlung_setzen(conn, hoechste: int, tabelle: str = "user") -> None:
    """Naechste ID von ``tabelle`` fruehestens ``hoechste + 1`` (sqlite_sequence).
    Senkt nie."""
    if conn.execute(text("select count(*) from sqlite_sequence where name = :t"),
                    {"t": tabelle}).scalar():
        conn.execute(text("update sqlite_sequence set seq = :h where name = :t and seq < :h"),
                     {"h": hoechste, "t": tabelle})
    else:
        conn.execute(text("insert into sqlite_sequence (name, seq) values (:t, :h)"),
                     {"t": tabelle, "h": hoechste})


def _transaktion_oeffnen(conn) -> None:
    """Die Transaktion sofort oeffnen. Pythons sqlite3 beginnt sie erst mit
    dem ersten INSERT/UPDATE/DELETE; DDL davor (CREATE, DROP, RENAME) wird
    einzeln festgeschrieben. Ein Absturz mitten im Neuanlegen einer Tabelle
    hinterliesse dann einen halben Stand. Diese Anweisung aendert nichts,
    zaehlt aber als DELETE - danach steht alles bis zum Ende der Migrationen
    in einer Transaktion."""
    _ensure_table(conn)
    conn.execute(text("delete from schema_migration where 0"))


def _m010_konto_ids_nie_neu(conn) -> str:
    """``user.id`` mit AUTOINCREMENT: die ID eines entfernten Kontos wird nie
    neu vergeben.

    Ohne AUTOINCREMENT nimmt SQLite fuer ein neues Konto die hoechste
    vorhandene ID plus eins. War das entfernte Konto das zuletzt angelegte,
    bekam das naechste neue seine ID - und damit alles, was noch unter ihr
    stand oder ein beim Entfernen noch laufender Auftrag (Sync, naechtliche
    Kette, eine lange Modellantwort) danach schrieb: Sehverlauf, Rechte,
    Zwischenspeicher, Profil.

    SQLite kann AUTOINCREMENT nicht nachtraeglich setzen. Die Tabelle wird
    deshalb nach dem von SQLite beschriebenen Verfahren neu angelegt: neue
    Tabelle, Zeilen samt IDs kopieren, alte loeschen, neue umbenennen (in
    dieser Reihenfolge bleiben die Verweise der anderen Tabellen auf "user"
    gueltig). Die Zaehlung beginnt hinter der hoechsten ID, die irgendwo noch
    vorkommt. Spalten, die das Modell nicht mehr kennt, fallen weg - gelesen
    hat sie ohnehin nichts mehr.
    """
    from sqlalchemy import MetaData
    from sqlalchemy.schema import CreateIndex, CreateTable

    from database import User

    _transaktion_oeffnen(conn)
    alt, rest = _tabelle_sql(conn, "user"), _tabelle_sql(conn, "user_neu")
    if rest is not None:
        # Rest eines frueheren Versuchs. Seit _transaktion_oeffnen laeuft
        # alles in einer Transaktion, ein Absturz hinterlaesst nichts; vorher
        # hoechstens ein LEERES user_neu (das CREATE wurde sofort
        # festgeschrieben, erst das INSERT oeffnete sie). Trotzdem nie ein gefuelltes user_neu
        # wegwerfen: init_db legt eine fehlende Tabelle "user" vor den
        # Migrationen leer neu an - die Konten stuenden dann nur in user_neu.
        n_rest = conn.execute(text('select count(*) from "user_neu"')).scalar()
        n_alt = conn.execute(text('select count(*) from "user"')).scalar() if alt is not None else 0
        if n_rest and n_alt:
            raise RuntimeError("Tabellen user und user_neu enthalten beide Konten - "
                               "bitte von Hand pruefen, nichts geaendert")
        if n_rest:
            if alt is not None:
                conn.execute(text('DROP TABLE "user"'))
            conn.execute(text('ALTER TABLE "user_neu" RENAME TO "user"'))
            for index in User.__table__.indexes:
                conn.execute(CreateIndex(index, if_not_exists=True))
            hoechste = _hoechste_benutzte_id(conn)
            _zaehlung_setzen(conn, hoechste)
            return (f"Rest eines frueheren Versuchs abgeschlossen: {n_rest} Konten, "
                    f"naechste ID ab {hoechste + 1}")
        conn.execute(text('DROP TABLE "user_neu"'))
    if alt is None:
        return "keine Tabelle user"
    if "AUTOINCREMENT" in alt.upper():
        # Neue Datenbank (init_db legt die Tabelle schon so an) - oder ein
        # frueherer Versuch, der nach dem Umbenennen abbrach. Indizes und
        # Zaehlung deshalb nachziehen; beides aendert nichts, wenn es stimmt.
        for index in User.__table__.indexes:
            conn.execute(CreateIndex(index, if_not_exists=True))
        hoechste = _hoechste_benutzte_id(conn)
        _zaehlung_setzen(conn, hoechste)
        return f"bereits vorhanden, naechste ID ab {hoechste + 1}"

    vorhanden = [r[1] for r in conn.execute(text('PRAGMA table_info("user")')).fetchall()]
    neu = User.__table__.to_metadata(MetaData(), name="user_neu")
    conn.execute(CreateTable(neu))
    spalten = [c.name for c in neu.columns if c.name in vorhanden]
    liste = ", ".join(f'"{c}"' for c in spalten)
    conn.execute(text(f'INSERT INTO "user_neu" ({liste}) SELECT {liste} FROM "user"'))
    n_alt = conn.execute(text('select count(*) from "user"')).scalar()
    n_neu = conn.execute(text('select count(*) from "user_neu"')).scalar()
    if n_alt != n_neu:
        raise RuntimeError(f"Konten beim Kopieren verloren ({n_alt} -> {n_neu})")
    hoechste = _hoechste_benutzte_id(conn)
    conn.execute(text('DROP TABLE "user"'))
    conn.execute(text('ALTER TABLE "user_neu" RENAME TO "user"'))
    for index in User.__table__.indexes:
        conn.execute(CreateIndex(index))
    # Das Einfuegen mit festen IDs hat die Zaehlung schon auf die hoechste
    # vorhandene gesetzt; Reste frueher entfernter Konten koennen hoeher liegen.
    _zaehlung_setzen(conn, hoechste)
    weg = [c for c in vorhanden if c not in spalten]
    return (f"neu angelegt: {n_neu} Konten, naechste ID ab {hoechste + 1}"
            + (f", nicht uebernommen: {', '.join(weg)}" if weg else ""))


def _m011_chat_ids_nie_neu(conn) -> str:
    """``chatmessage.id`` mit AUTOINCREMENT; Chatverlauf von vor dem Update
    verwerfen.

    Seit 1.2.0 loescht ein Entzug den Chatverlauf der Person
    (sichtbarkeit.speichern), auch die Zeile einer Antwort, die das Modell
    gerade noch schreibt. Ohne AUTOINCREMENT vergab SQLite deren ID gleich
    wieder - an die naechste neue Chat-Zeile, womoeglich die einer anderen
    Person -, und die laufende Antwort schrieb dort hinein: Text von vor dem
    Entzug. Mit AUTOINCREMENT geht so ein Schreiben ins Leere.

    Der alte Verlauf wird nicht uebernommen. Bis 1.2.0 galt fuer einen Typ
    ohne gespeicherten Abgleich kein Filter, und ein Entzug liess den Verlauf
    stehen. Eine Antwort von davor kann also einen Titel nennen, den die
    Person nicht (mehr) sehen darf, und ging als Verlauf in jede neue Anfrage
    ein - auch bei Konten, die inzwischen beide Abgleiche haben: wann der
    erste gelang, steht nirgends mehr. Der Verlauf haelt ohnehin nur 24
    Stunden. Die Zaehlung beginnt hinter der hoechsten alten ID.
    """
    from sqlalchemy.schema import CreateIndex, CreateTable

    from database import ChatMessage

    _transaktion_oeffnen(conn)
    alt = _tabelle_sql(conn, "chatmessage")
    if alt is None:
        return "keine Tabelle chatmessage"
    hoechste = conn.execute(text('select coalesce(max(id), 0) from "chatmessage"')).scalar() or 0
    if "AUTOINCREMENT" in alt.upper():
        # Neue Datenbank (init_db legt die Tabelle schon so an). Indizes und
        # Zaehlung nachziehen; beides aendert nichts, wenn es stimmt.
        for index in ChatMessage.__table__.indexes:
            conn.execute(CreateIndex(index, if_not_exists=True))
        _zaehlung_setzen(conn, hoechste, "chatmessage")
        return f"bereits vorhanden, naechste ID ab {hoechste + 1}"

    n_alt = conn.execute(text('select count(*) from "chatmessage"')).scalar()
    # Loeschen und neu anlegen statt kopieren: es wird nichts uebernommen.
    # Die Indizes gehen mit der alten Tabelle; dieselben Namen danach neu.
    conn.execute(text('DROP TABLE "chatmessage"'))
    conn.execute(CreateTable(ChatMessage.__table__))
    for index in ChatMessage.__table__.indexes:
        conn.execute(CreateIndex(index))
    _zaehlung_setzen(conn, hoechste, "chatmessage")
    return (f"neu angelegt, Chatverlauf von vor dem Update verworfen ({n_alt} Zeilen), "
            f"naechste ID ab {hoechste + 1}")


def _m012_serien_bewertung(conn) -> str:
    """Spalte ``user_rating`` fuer Serien (SeriesProgress).

    Bis 1.2 liessen sich nur Filme bewerten; die neue Bewerten-Seite fragt
    auch nach Serien ("Nicht meins" / "Mag ich" / "Liebe ich"). Der Wert wird
    wie bei Filmen nach Jellyfin gespiegelt und vom Sync von dort gelesen.
    Leer = keine Bewertung; bestehende Zeilen bleiben unveraendert.
    """
    if _column_exists(conn, "seriesprogress", "user_rating"):
        return "bereits vorhanden"
    conn.execute(text('ALTER TABLE "seriesprogress" ADD COLUMN user_rating FLOAT'))
    return "ergaenzt"


def _m013_tvdb_ids(conn) -> str:
    """Spalte ``tvdb_id`` fuer Serien.

    Fuer den Link von "Aufraeumen" nach Sonarr, dessen Suche Serien nur ueber
    die TVDB-ID eindeutig findet. Gefuellt wird sie vom naechsten
    Bibliotheks-Sync aus Jellyfins ProviderIds; bis dahin sucht der Link
    nach dem Namen.
    """
    if _column_exists(conn, "series", "tvdb_id"):
        return "bereits vorhanden"
    conn.execute(text('ALTER TABLE "series" ADD COLUMN tvdb_id VARCHAR'))
    return "ergaenzt"


def _m014_jellyfin_listen(conn) -> str:
    """Spalte ``jellyfin_listen`` in ``personeinstellung`` (wiedergabelisten.py).
    Startet fuer alle aus. Die Tabelle legt init_db an, falls sie fehlt - mit
    der Spalte; dann ist hier nichts zu tun."""
    if not _table_exists(conn, "personeinstellung"):
        return "Tabelle fehlt (legt init_db an)"
    if _column_exists(conn, "personeinstellung", "jellyfin_listen"):
        return "bereits vorhanden"
    conn.execute(text('ALTER TABLE "personeinstellung" ADD COLUMN jellyfin_listen BOOLEAN NOT NULL DEFAULT 0'))
    return "ergaenzt"


MIGRATIONS: list[tuple[int, str, callable]] = [
    (1, "Ungenutzte Jellyfin-Token aus usersession entfernen",
     _m001_blank_jf_access_tokens),
    (2, "TMDB-ID fuer Filme und Serien", _m002_tmdb_ids),
    (3, "Specials-Zaehler fuer Serien", _m003_special_count),
    (4, "Ton- und Untertitelsprachen fuer Filme und Serien", _m004_sprachspalten),
    (5, "Sprache der Oberflaeche je Nutzer", _m005_sprache_je_nutzer),
    (6, "Sichtbare Titel je Jellyfin-Konto", _m006_sichtbarkeit),
    (7, "Eigener Vektorspeicher statt ChromaDB", _m007_vektorspeicher),
    (8, "Gemeinsam schauen: Freischaltung und Nachfrage je Nutzer", _m008_gemeinsam),
    (9, "Weiter oder weg: Entscheidung dauerhaft speichern", _m009_weiter_oder_weg),
    (10, "Konto-IDs nie neu vergeben (AUTOINCREMENT)", _m010_konto_ids_nie_neu),
    (11, "Chat-IDs nie neu vergeben, Chatverlauf von vor dem Update verwerfen",
     _m011_chat_ids_nie_neu),
    (12, "Bewertung fuer Serien", _m012_serien_bewertung),
    (13, "TVDB-ID fuer Serien (Links nach Sonarr)", _m013_tvdb_ids),
    (14, "Listen in Jellyfin: Einstellung je Person", _m014_jellyfin_listen),
]


# --------------------------------------------------------------------------
# Ausfuehrung
# --------------------------------------------------------------------------

def _ensure_table(conn) -> None:
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS schema_migration (
            version     INTEGER PRIMARY KEY,
            description TEXT,
            applied_at  TEXT
        )
    """))


def run_migrations() -> dict:
    """Wendet alle noch offenen Migrationen an. Gibt eine Zusammenfassung
    zurueck; Fehler werden weitergereicht, damit ein kaputtes Schema nicht
    stillschweigend weiterlaeuft (main.py haelt den Start dann an).

    Alle offenen Migrationen laufen in EINER Transaktion: scheitert eine,
    nimmt SQLite auch die davor zurueck, samt neuer Spalten und Tabellen.
    Die Datenbank steht danach genau wie vor dem Start, und die naechste
    Version (oder ein Rueckweg auf die alte) findet keinen halben Stand vor."""
    applied: list[str] = []
    with engine.begin() as conn:
        _ensure_table(conn)
        done = {r[0] for r in conn.execute(
            text("select version from schema_migration")).fetchall()}
        offen = [m for m in MIGRATIONS if m[0] not in done]
        if offen:
            # Ohne das schriebe sqlite3 jedes ALTER/CREATE vor dem ersten
            # INSERT sofort fest (siehe _transaktion_oeffnen).
            _transaktion_oeffnen(conn)

        for version, description, fn in offen:
            log.info("Migration %03d: %s ...", version, description)
            detail = fn(conn)
            conn.execute(
                text("insert into schema_migration (version, description, applied_at) "
                     "values (:v, :d, :t)"),
                {"v": version, "d": description, "t": datetime.utcnow().isoformat()},
            )
            log.info("Migration %03d angewandt (%s)", version, detail)
            applied.append(f"{version:03d} {description} — {detail}")

    if not applied:
        log.info("Migrationen: nichts zu tun (Stand %d)",
                 max((v for v, _, _ in MIGRATIONS), default=0))
    return {"applied": applied, "count": len(applied)}
