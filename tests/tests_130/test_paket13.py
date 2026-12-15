"""Test Paket 13 (12/2026): Start anhalten, wenn eine Migration scheitert.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_paket13.py

Geprueft:
  * Alle offenen Migrationen laufen in einer Transaktion: scheitert eine,
    sind auch neue Spalten/Tabellen der Migrationen davor zurueckgenommen
    und keine Version ist eingetragen. Ohne Fehler wird normal angewandt,
    ein zweiter Lauf tut nichts.
  * main._startup haelt nach einem Migrationsfehler an: START_ANGEHALTEN
    gesetzt, kein Vektorspeicher-Schritt, kein Zeitplan, kein Vorwaermen.
    Ohne Fehler laeuft der Start wie bisher.
  * server.app beantwortet dann alles mit 503: API und /health als JSON
    (der HEALTHCHECK schlaegt fehl), Seiten als kleine HTML-Seite de/en ohne
    Skript und ohne Fehlerdetails; Sicherheitskoepfe bleiben.
"""
import _aufbau  # noqa: F401  (setzt Datenordner, Pfade)
from _aufbau import pruefe, ende

from sqlalchemy import text  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

import database  # noqa: E402
from database import _engine, init_db  # noqa: E402
import migrations  # noqa: E402
import main  # noqa: E402
import server  # noqa: E402

init_db()
migrations.run_migrations()
ORIGINAL = list(migrations.MIGRATIONS)


def spalten(tabelle):
    with _engine.connect() as c:
        return {r[1] for r in c.execute(text(f'PRAGMA table_info("{tabelle}")'))}


def tabellen():
    with _engine.connect() as c:
        return {r[0] for r in c.execute(text("select name from sqlite_master where type='table'"))}


def versionen():
    with _engine.connect() as c:
        return {r[0] for r in c.execute(text("select version from schema_migration"))}


def m97(conn):
    conn.execute(text('CREATE TABLE p13_probe (id INTEGER PRIMARY KEY)'))
    return "angelegt"


def m98(conn):
    conn.execute(text('ALTER TABLE "movie" ADD COLUMN p13_probe VARCHAR'))
    return "ergaenzt"


def m99(conn):
    raise RuntimeError("absichtlich gescheitert (Tabelle geheim_xyz)")


print("== Migrationen: eine Transaktion")
vorher = versionen()
pruefe(max(vorher) == max(v for v, _, _ in ORIGINAL), f"Ausgangsstand: alle {len(ORIGINAL)} Migrationen angewandt")
migrations.MIGRATIONS[:] = ORIGINAL + [(97, "Probe Tabelle", m97), (98, "Probe Spalte", m98),
                                       (99, "Scheitert", m99)]
try:
    migrations.run_migrations()
    geworfen = False
except RuntimeError:
    geworfen = True
pruefe(geworfen, "Fehler einer Migration wird weitergereicht")
pruefe("p13_probe" not in spalten("movie"), "neue Spalte der Migration davor zurueckgenommen")
pruefe("p13_probe" not in tabellen(), "neue Tabelle der Migration davor zurueckgenommen")
pruefe(versionen() == vorher, "keine der drei Versionen eingetragen")

migrations.MIGRATIONS[:] = ORIGINAL + [(97, "Probe Tabelle", m97), (98, "Probe Spalte", m98)]
erg = migrations.run_migrations()
pruefe(erg["count"] == 2, f"ohne Fehler: beide angewandt ({erg['count']})")
pruefe("p13_probe" in spalten("movie") and "p13_probe" in tabellen(), "Spalte und Tabelle sind da")
pruefe({97, 98} <= versionen(), "Versionen 97 und 98 eingetragen")
erg = migrations.run_migrations()
pruefe(erg["count"] == 0, "zweiter Lauf tut nichts")
migrations.MIGRATIONS[:] = ORIGINAL

print("== Start: anhalten nach Migrationsfehler")
import cron as cron_mod  # noqa: E402
import embeddings  # noqa: E402
import llm_client  # noqa: E402

aufrufe = []
orig_cron, orig_beim_start, orig_vorw, orig_run = (cron_mod.start, embeddings.beim_start,
                                                   llm_client.vorwaermen, migrations.run_migrations)
cron_mod.start = lambda: aufrufe.append("cron")
embeddings.beim_start = lambda: aufrufe.append("vektoren")
llm_client.vorwaermen = lambda: aufrufe.append("vorwaermen")


def scheitert():
    raise RuntimeError("absichtlich gescheitert (Tabelle geheim_xyz)")


migrations.run_migrations = scheitert
main.START_ANGEHALTEN = None
main._startup()
pruefe(main.START_ANGEHALTEN == "migration", f"START_ANGEHALTEN gesetzt ({main.START_ANGEHALTEN!r})")
pruefe(aufrufe == [], f"nichts weiter gestartet ({aufrufe})")

migrations.run_migrations = orig_run
main.START_ANGEHALTEN = None
main._startup()
import time  # noqa: E402
time.sleep(0.3)   # Vorwaermen laeuft im eigenen Faden
pruefe(main.START_ANGEHALTEN is None, "ohne Fehler: nicht angehalten")
pruefe("cron" in aufrufe and "vektoren" in aufrufe, f"ohne Fehler: Vektorspeicher und Zeitplan gestartet ({aufrufe})")
cron_mod.start, embeddings.beim_start, llm_client.vorwaermen = orig_cron, orig_beim_start, orig_vorw

print("== Antworten im angehaltenen Zustand")
c = TestClient(server.app)
main.START_ANGEHALTEN = "migration"
for pfad in ("/api/health", "/health", "/metrics", "/api/movies", "/api/auth/me"):
    r = c.get(pfad)
    j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    pruefe(r.status_code == 503 and j.get("ok") is False and j.get("angehalten") == "migration"
           and "angehalten" in j.get("detail", ""), f"GET {pfad}: 503 JSON ({r.status_code})")
r = c.post("/api/auth/login", json={"username": "a", "password": "b"})
pruefe(r.status_code == 503, f"POST Anmeldung: 503 ({r.status_code})")
for pfad in ("/", "/movies/123", "/admin/einstellungen", "/_app/version.json"):
    r = c.get(pfad)
    pruefe(r.status_code == 503 and r.headers["content-type"].startswith("text/html")
           and "CinematekAI ist angehalten" in r.text and "CinematekAI is stopped" in r.text,
           f"GET {pfad}: 503 Seite de/en ({r.status_code})")
r = c.get("/")
pruefe("<script" not in r.text.lower(), "Seite ohne Skript")
pruefe("geheim_xyz" not in r.text and "absichtlich" not in r.text, "Seite nennt keine Fehlerdetails")
pruefe("unverändert" in r.text and "docker logs cinematekai" in r.text, "Seite: Daten unveraendert, Hinweis aufs Log")
pruefe(r.headers.get("cache-control") == "no-store", "nicht zwischenspeichern")
pruefe(r.headers.get("x-frame-options") == "SAMEORIGIN" and r.headers.get("x-content-type-options") == "nosniff",
       "Sicherheitskoepfe bleiben")
main.START_ANGEHALTEN = None
r = c.get("/api/health")
pruefe(r.status_code == 200 and r.json().get("ok") is True, f"danach wieder normal ({r.status_code})")

ende()
