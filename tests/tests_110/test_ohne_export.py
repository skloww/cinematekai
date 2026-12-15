"""(c) Update von 1.0.1 OHNE Export, und eine frische Installation (1.1.0).

Aufruf (Python 3.12 mit backend/requirements.txt):
    python test_ohne_export.py            # beide Szenarien, je eigener Prozess
    python test_ohne_export.py update     # nur eines

chromadb ist in beiden Prozessen gesperrt. Jellyfin ist ueber
httpx.MockTransport nachgestellt (keine Netzaufrufe), die Einbettung durch
Stichwort-Vektoren ersetzt.

  update: Datenbank im Stand von 1.0.1 (Migrationen bis 006, alle Titel als
          eingebettet markiert), dazu ein alter Ordner data/chroma, aber kein
          Export. Erwartet: Start ohne Fehler, Migration 007, Marken auf
          "fehlend" zurueckgesetzt, klare Warnung mit dem Export-Befehl im
          Log. Seit 1.2.0 sieht ein Konto ohne gespeicherten Abgleich mit
          Jellyfin nichts (fail-closed): Film- und Serienseite sind dann
          verborgen. Danach bekommt das Konto Filme und Serie freigegeben
          (sichtbarkeit.speichern, wie es der Sync taete), und alle Seiten,
          die Suche oder Passung nutzen, antworten 200 (mit weniger Inhalt);
          embed_missing erkennt alle Titel als fehlend und baut den Bestand
          auf, danach liefern Suche und Passung wieder. data/chroma bleibt
          unberuehrt.
  frisch: neue Installation ohne data/chroma: kein Hinweis auf 1.0.x, der
          Ordner data/chroma wird nicht angelegt.
"""
import hashlib
import importlib.abc
import io
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[2] / "backend")
JF_HOST = "jf-intern.example"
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


WOERTER = ("drache", "weltraum", "liebe", "krimi", "tier")


def vektor(text, abschnitt=None):
    t = (text or "").lower()
    h = hashlib.sha256((text or "").encode()).digest()
    return [1.0 if w in t else 0.0 for w in WOERTER] + [b / 255.0 * 0.05 + 0.01 for b in h[:8]]


def jellyfin_nachstellen():
    """Jede Anfrage an Jellyfin bekommt eine leere Antwort - kein Netz."""
    import httpx
    import starlette.testclient  # noqa: F401

    def antwort(request):
        if request.url.host != JF_HOST:
            return httpx.Response(404, request=request)
        return httpx.Response(200, request=request, json={"Items": [], "TotalRecordCount": 0})

    original = httpx.Client

    class Client(original):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(antwort)
            super().__init__(*a, **kw)

    httpx.Client = Client


def vorbereiten(ordner: Path, alter_stand: bool):
    sys.meta_path.insert(0, _KeinChroma())
    static = ordner / "static"
    static.mkdir(parents=True, exist_ok=True)
    (static / "index.html").write_text("<!doctype html><title>x</title>", encoding="utf-8")
    os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")
    os.environ["CINEMATEKAI_STATIC"] = str(static)
    os.environ["CINEMATEKAI_CONFIG"] = str(ordner / "gibt-es-nicht.yaml")
    sys.path.insert(0, str(BACKEND))
    puffer = io.StringIO()
    logging.basicConfig(level=logging.INFO, stream=puffer, format="%(name)s %(levelname)s %(message)s")

    import database
    from database import get_session, Movie, Series, Episode, User
    database.init_db()
    import migrations
    alle = list(migrations.MIGRATIONS)
    if alter_stand:
        # Stand einer 1.0.1-Datenbank: Migrationen bis 006.
        migrations.MIGRATIONS[:] = [m for m in alle if m[0] <= 6]
        migrations.run_migrations()
        migrations.MIGRATIONS[:] = alle
    import settings
    settings.speichern("jellyfin", {"url": f"http://{JF_HOST}:8096", "api_key": "jfkey0123456789abcdef0123456789ab",
                                    "user_id": "0b" * 16})
    settings.speichern("embedding", {"provider": "ollama", "url": "http://ollama.invalid:11434", "model": "bge-m3"})
    with get_session() as s:
        for i, (name, inhalt) in enumerate((("Drachenzaehmen", "Ein Drache"), ("Sternenstaub", "Weltraum"),
                                            ("Herzklopfen", "Liebe in Paris"), ("Tatort Hafen", "Krimi"),
                                            ("Tierpark", "Tier im Zoo"), ("Drachenreiter", "Drache und Kinder"))):
            s.add(Movie(id=f"{i + 1:032x}", name=name, year=2000 + i, genres="Abenteuer", overview=inhalt,
                        embedded=alter_stand))
        s.add(Series(id="5" * 32, name="Weltraum-Station", year=2018, overview="Weltraum", embedded=alter_stand))
        s.add(Episode(id="e" * 32, series_id="5" * 32, season=1, episode=1, name="Ankunft",
                      overview="Weltraum-Hafen", embedded=alter_stand))
        s.add(User(jellyfin_user_id="a0" * 16, jellyfin_username="anna", display_name="anna", is_admin=True))
        s.commit()
    if alter_stand:
        # Alter Chroma-Ordner wie nach 1.0.x (Inhalt egal, gelesen wird er nicht).
        (ordner / "data" / "chroma").mkdir(parents=True)
        sqlite3.connect(ordner / "data" / "chroma" / "chroma.sqlite3").execute("create table x (y)").connection.commit()
        (ordner / "data" / "chroma" / "seg").mkdir()
        (ordner / "data" / "chroma" / "seg" / "data_level0.bin").write_bytes(b"\x01" * 64)

    jellyfin_nachstellen()
    import anbieter
    anbieter.einbetten = vektor
    anbieter.einbettung_verfuegbar = lambda: True
    import llm_client
    llm_client.is_available = lambda: False
    return puffer


def ordner_hash(pfad: Path) -> dict:
    return {str(p.relative_to(pfad)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(pfad.rglob("*")) if p.is_file()}


def szenario_update(ordner: Path) -> None:
    puffer = vorbereiten(ordner, alter_stand=True)
    chroma_vorher = ordner_hash(ordner / "data" / "chroma")
    from starlette.testclient import TestClient
    import main
    import auth
    import cron
    import embeddings as E
    import recommendations as R
    R._curate_in_background = lambda *a, **k: None
    pruefe("chromadb" not in sys.modules, "chromadb nicht geladen")

    with TestClient(main.app) as c:
        log = puffer.getvalue()
        pruefe("Migration 007 angewandt (angelegt)" in log, "Migration 007")
        pruefe("Einbettungen: 8 Eintraege ohne Vektor als fehlend markiert" in log, "Log: 8 Eintraege als fehlend markiert")
        warnung = [z for z in log.splitlines() if "ist LEER" in z]
        pruefe(len(warnung) == 1 and "WARNING" in warnung[0] and "Chroma-Index einer Version 1.0.x" in warnung[0]
               and "docker exec -i cinematekai python - < tools/chroma_export.py" in warnung[0]
               and "Fehlende einbetten" in warnung[0], "Log: Warnung mit Export-Befehl und Hinweis auf den Neuaufbau")
        pruefe("ERROR" not in log and "Traceback" not in log, "keine Fehler im Log")
        st = E.einbettung_status()
        pruefe(st["vektoren"] == 0 and st["eintraege_gesamt"] == 8 and st["fehlend"] == 8 and st["eingebettet"] == 0,
               f"Status: {st['vektoren']} Vektoren, fehlend {st['fehlend']} von {st['eintraege_gesamt']}")

        print("[Seiten mit leerem Vektorspeicher]")
        c.cookies.set(auth.COOKIE_NAME, auth.sitzung_anlegen(1))
        film = f"{1:032x}"
        serie = "5" * 32
        # Fail-closed seit 1.2.0: ohne gespeicherten Abgleich ist alles verborgen.
        r_film, r_serie = c.get(f"/movies/{film}/detail"), c.get(f"/series/{serie}")
        pruefe(r_film.status_code == 404 and r_serie.status_code == 404,
               f"ohne Abgleich mit Jellyfin: Film {r_film.status_code}, Serie {r_serie.status_code} (verborgen)")
        # Sichtbare Mengen, wie sie der Sync aus Jellyfin speichern wuerde.
        import sichtbarkeit
        sichtbarkeit.speichern(1, "movie", [f"{i + 1:032x}" for i in range(6)])
        sichtbarkeit.speichern(1, "series", [serie])
        for pfad, leer in (("/search/semantic?q=Drache", "results"), (f"/movies/{film}/similar", "similar"),
                           ("/recommendations/mood?q=Drache", None), (f"/recommendations/similar/{film}", None),
                           ("/movies", None), (f"/movies/{film}/detail", None), ("/series", None),
                           (f"/series/{serie}", None), ("/recommendations/daily", None),
                           ("/recommendations/by-time?minutes=120", None), ("/recommendations/weekly-series", None),
                           ("/home/continue-watching", None), ("/embed-status", None), ("/admin/einbettung", None)):
            r = c.get(pfad)
            ok = r.status_code == 200 and (leer is None or r.json()[leer] == [])
            pruefe(ok, f"{pfad} -> {r.status_code}{' (leer)' if leer and ok else ''}")
        r = c.get("/admin/einbettung").json()
        pruefe(r["fehlend"] == 8 and r["vektoren"] == 0, "Admin-Bereich zeigt 8 fehlende Einbettungen")
        pruefe(E.profile_all_similarities(1) == {} and E.profile_movie_similarity(1, film) is None,
               "Passung leer statt Fehler")
        pruefe(E.search_by_text("Drache") == [] and E.search_similar(film) == [], "Suche leer statt Fehler")

        print("[embed_missing baut neu auf]")
        erg = cron.job_embed_missing()
        pruefe(erg.get("total") == 8 and erg.get("ok") == 8 and erg.get("failed") == 0, f"embed_missing: {erg}")
        pruefe(E.embed_user_profile(1, "Drache Abenteuer"), "Profil eingebettet")
        st = E.einbettung_status()
        pruefe(st["vektoren"] == 8 and st["fehlend"] == 0, f"danach {st['vektoren']} Vektoren, fehlend {st['fehlend']}")
        r = c.get("/search/semantic?q=Drache").json()["results"]
        pruefe([x["name"] for x in r[:2]] == ["Drachenzaehmen", "Drachenreiter"] or
               [x["name"] for x in r[:2]] == ["Drachenreiter", "Drachenzaehmen"], f"Suche wieder da: {[x['name'] for x in r[:3]]}")
        sims = E.profile_all_similarities(1)
        pruefe(len(sims) == 8 and sims[film] > 0.5, f"Passung wieder da ({len(sims)} Titel)")
        r = c.get(f"/movies/{film}/similar").json()["similar"]
        pruefe(len(r) >= 1, f"Aehnliche wieder da ({len(r)})")

    print("[Zweiter Start]")
    puffer.truncate(0)
    puffer.seek(0)
    erg = E.beim_start()
    log = puffer.getvalue()
    pruefe(erg["marken_zurueck"] == 0 and "ist LEER" not in log, "zweiter Start: nichts zurueckgesetzt, keine Warnung")
    pruefe("(Chroma-Index von 1.0.x) wird nicht mehr benutzt" in log, "Hinweis: data/chroma kann weg")
    pruefe(ordner_hash(ordner / "data" / "chroma") == chroma_vorher, "data/chroma unberuehrt")


def szenario_frisch(ordner: Path) -> None:
    puffer = vorbereiten(ordner, alter_stand=False)
    from starlette.testclient import TestClient
    import main
    import embeddings as E
    with TestClient(main.app) as c:
        log = puffer.getvalue()
        pruefe("Chroma" not in log.replace("Eigener Vektorspeicher statt ChromaDB", ""),
               "kein Hinweis auf Chroma/1.0.x im Log")
        pruefe("Sammlung 'movies__bge_m3' ist LEER" in log and "als fehlend markiert" not in log,
               "frisch: nur die bekannte Warnung 'Sammlung ist LEER'")
        pruefe(not (ordner / "data" / "chroma").exists(), "data/chroma wird nicht angelegt")
        pruefe(c.get("/health").status_code == 200, "/health")
        st = E.einbettung_status()
        pruefe(st["fehlend"] == 8 and st["vektoren"] == 0, f"fehlend {st['fehlend']}")


SZENARIEN = {"update": szenario_update, "frisch": szenario_frisch}


if __name__ == "__main__":
    if len(sys.argv) > 1:
        name = sys.argv[1]
        ordner = Path(tempfile.mkdtemp(prefix=f"cinematekai-ohne-{name}-"))
        print(f"=== {name} ===", flush=True)
        try:
            SZENARIEN[name](ordner)
        finally:
            shutil.rmtree(ordner, ignore_errors=True)
        print(f"--- {name}: {len(fehler)} Fehler")
        sys.exit(1 if fehler else 0)
    gesamt = 0
    for name in SZENARIEN:
        p = subprocess.run([sys.executable, __file__, name], capture_output=True, text=True, encoding="utf-8",
                           env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        print(p.stdout)
        if p.returncode:
            print(p.stderr[-4000:])
            gesamt += 1
    print(f"\nERGEBNIS: {gesamt} Teil(e) mit Fehlern")
    sys.exit(1 if gesamt else 0)
