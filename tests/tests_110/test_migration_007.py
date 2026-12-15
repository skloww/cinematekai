"""Migration 007 (Tabelle ``vektor``) und Abhaengigkeiten ohne chromadb (1.1.0).

Aufruf (Python 3.12 mit backend/requirements.txt):
    python test_migration_007.py

  * 007 legt die Tabelle an, idempotent; auf einer "alten" Datenbank (Stand
    1.0.1, ohne Version 7) wird sie nachgeholt
  * Spalten und Schluessel wie in vektorspeicher.TABELLE_SQL
  * legt der Speicher die Tabelle vorher selbst an (Werkzeug, Test), meldet
    007 "bereits vorhanden" und die Daten bleiben
  * kein Modul in backend/*.py importiert chromadb; embeddings laesst sich
    mit gesperrtem chromadb laden; requirements.txt ohne chromadb, numpy
    mit fester Version; Dockerfile ohne ANONYMIZED_TELEMETRY
  * eine Versionsnummer an allen Stellen: config.VERSION (backend/config.py)
    gleich der Version in frontend/package.json und den beiden Versionsfeldern
    in frontend/package-lock.json
"""
import ast
import importlib.abc
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[2] / "backend")
REPO = BACKEND.parent
fehler: list[str] = []


def pruefe(ok, text):
    print(("  ok    " if ok else "  FEHLER ") + text, flush=True)
    if not ok:
        fehler.append(text)


class _KeinChroma(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name == "chromadb" or name.startswith("chromadb."):
            raise ImportError("chromadb ist in diesem Test gesperrt")
        return None


sys.meta_path.insert(0, _KeinChroma())
ordner = Path(tempfile.mkdtemp(prefix="cinematekai-m007-"))
os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")
os.environ["CINEMATEKAI_CONFIG"] = str(ordner / "gibt-es-nicht.yaml")
sys.path.insert(0, str(BACKEND))

import database  # noqa: E402
from sqlalchemy import text  # noqa: E402
database.init_db()
import migrations  # noqa: E402
import vektorspeicher  # noqa: E402

print("[Migration 007]")
erst = migrations.run_migrations()
pruefe(any(z.startswith("007") and z.endswith("angelegt") for z in erst["applied"]), f"erster Lauf: {erst['applied'][-1]}")
pruefe(migrations.run_migrations()["count"] == 0, "zweiter Lauf: nichts zu tun")
with database._engine.begin() as conn:
    spalten = [(r[1], r[2], r[3], r[5]) for r in conn.execute(text('PRAGMA table_info("vektor")'))]
    pruefe(migrations._m007_vektorspeicher(conn) == "bereits vorhanden", "007 direkt erneut: bereits vorhanden")
pruefe(spalten == [("sammlung", "TEXT", 1, 1), ("item_id", "TEXT", 1, 2), ("dim", "INTEGER", 1, 0),
                   ("vektor", "BLOB", 1, 0), ("meta", "TEXT", 0, 0), ("dokument", "TEXT", 0, 0),
                   ("geaendert_am", "TEXT", 1, 0)], f"Spalten/Schluessel {spalten}")

# Stand einer 1.0.1-Datenbank: Version 7 fehlt, die Tabelle auch.
with database._engine.begin() as conn:
    conn.execute(text("DROP TABLE vektor"))
    conn.execute(text("DELETE FROM schema_migration WHERE version = 7"))
lauf = migrations.run_migrations()
pruefe(lauf["count"] == 1 and lauf["applied"][0].endswith("angelegt"), f"alte Datenbank: nachgeholt ({lauf['applied']})")

# Speicher zuerst (z. B. ein Werkzeug vor dem ersten Start), Migration danach.
with database._engine.begin() as conn:
    conn.execute(text("DROP TABLE vektor"))
    conn.execute(text("DELETE FROM schema_migration WHERE version = 7"))
sp = vektorspeicher.Vektorspeicher(database._engine.url.database)
sp.sammlung("movies__bge_m3").schreiben("a", np.ones(8, dtype=np.float32), {"type": "movie"})
lauf = migrations.run_migrations()
pruefe(lauf["count"] == 1 and lauf["applied"][0].endswith("bereits vorhanden")
       and sp.sammlung("movies__bge_m3").anzahl() == 1, "Speicher legte die Tabelle an: 007 laesst sie samt Daten stehen")

print("[ohne chromadb]")
import embeddings  # noqa: E402
pruefe("chromadb" not in sys.modules and embeddings._speicher.pfad == Path(database._engine.url.database),
       f"embeddings laedt ohne chromadb, Speicher in der App-Datenbank ({embeddings._speicher.pfad})")
importe = []
for datei in sorted(BACKEND.glob("*.py")):
    baum = ast.parse(datei.read_text(encoding="utf-8"))
    for knoten in ast.walk(baum):
        namen = []
        if isinstance(knoten, ast.Import):
            namen = [a.name for a in knoten.names]
        elif isinstance(knoten, ast.ImportFrom) and knoten.module:
            namen = [knoten.module]
        importe += [f"{datei.name}: {n}" for n in namen if n.split(".")[0] == "chromadb"]
pruefe(not importe, f"kein Modul in backend/*.py importiert chromadb {importe}")
anf = [z.split("#")[0].strip() for z in (BACKEND / "requirements.txt").read_text(encoding="utf-8").splitlines()]
anf = [z for z in anf if z]
pruefe(not any(z.lower().startswith("chromadb") for z in anf), "requirements.txt ohne chromadb")
pruefe(any(re.fullmatch(r"numpy==\d+\.\d+\.\d+", z) for z in anf), f"numpy mit fester Version ({[z for z in anf if z.startswith('numpy')]})")
pruefe((BACKEND / "requirements.txt").read_bytes().isascii(), "requirements.txt nur ASCII")
docker = (REPO / "Dockerfile").read_text(encoding="utf-8")
pruefe("ANONYMIZED_TELEMETRY" not in docker and "chromadb" not in docker.lower().replace("chromadb stand", ""),
       "Dockerfile ohne ANONYMIZED_TELEMETRY und ohne chromadb-Hinweise")

print("[Version]")
import config  # noqa: E402
# Die Nummer steht nur in config.VERSION; frontend/package.json und das
# Lockfile fuehren sie fuer npm noch einmal und muessen bei jedem Release
# mitgezogen werden. Geprueft wird deshalb die Gleichheit, nicht eine feste Zahl.
pruefe(re.fullmatch(r"\d+\.\d+\.\d+", config.VERSION or "") is not None, f"config.VERSION {config.VERSION}")
paket = json.loads((REPO / "frontend" / "package.json").read_text(encoding="utf-8"))
pruefe(paket.get("version") == config.VERSION, f"frontend/package.json {paket.get('version')} = config.VERSION")
sperre = json.loads((REPO / "frontend" / "package-lock.json").read_text(encoding="utf-8"))
pruefe(sperre.get("version") == config.VERSION,
       f"frontend/package-lock.json version {sperre.get('version')} = config.VERSION")
wurzel = sperre.get("packages", {}).get("", {})
pruefe(wurzel.get("version") == config.VERSION,
       f"frontend/package-lock.json packages[''].version {wurzel.get('version')} = config.VERSION")

shutil.rmtree(ordner, ignore_errors=True)
print(f"\n{len(fehler)} Fehler")
sys.exit(1 if fehler else 0)
