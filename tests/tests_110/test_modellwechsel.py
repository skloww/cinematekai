"""(d) Modellwechsel und Zurueckwechseln mit dem eigenen Vektorspeicher (1.1.0).

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_modellwechsel.py

Echtes Backend (embeddings.py, vektorspeicher.py, SQLite), chromadb gesperrt,
Einbettung nachgestellt: bge-m3 1024 Dimensionen, nomic-embed-text 768.

  * bge-m3 einbetten, Suche merken
  * Wechsel auf nomic ueber settings.speichern (wie der Admin-Bereich): der
    Beobachter stellt um, der Lauf startet im Hintergrund; danach je Modell ein
    eigener Bestand mit eigener Dimension, Suche mit 768 Dimensionen
  * ein Vektor falscher Dimension wird abgewiesen
  * zurueck auf bge-m3: kein Lauf, nichts fehlt, bge-m3-Bestand bitgleich,
    Suche identisch zur ersten
  * Wechsel MITTEN im Lauf: Abbruch, Neustart mit dem neuen Modell, kein
    Vektor im falschen Bestand (jeder Vektor = Einbettung seines Dokuments
    mit dem Modell der Sammlung)
  * "Neustart": ein neuer Speicher auf derselben Datei liest dieselben
    Bestaende (IDs, Matrizen bitgleich)
  * ohne Modell: Suche leer, kein Fehler
"""
import hashlib
import importlib.abc
import logging
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[2] / "backend")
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
ordner = Path(tempfile.mkdtemp(prefix="cinematekai-wechsel-"))
os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")
os.environ["CINEMATEKAI_CONFIG"] = str(ordner / "gibt-es-nicht.yaml")
sys.path.insert(0, str(BACKEND))
logging.basicConfig(level=logging.WARNING, format="%(name)s %(levelname)s %(message)s")

VERZOEGERUNG = {"s": 0.0}
GRUPPEN = ("drache", "weltraum", "liebe", "krimi", "tier")


def vektor(text, abschnitt=None):
    modell = ((abschnitt or {}).get("model") or "").strip()
    dim = 768 if modell.startswith("nomic") else 1024
    if VERZOEGERUNG["s"]:
        time.sleep(VERZOEGERUNG["s"])
    seed = int(hashlib.sha256(f"{modell}|{text}".encode()).hexdigest()[:16], 16)
    v = np.random.default_rng(seed).normal(scale=0.3, size=dim)
    for k, w in enumerate(GRUPPEN):
        if w in (text or "").lower():
            v[k * 7] += 3.0
    return [float(x) for x in v.astype(np.float32)]


import database  # noqa: E402
from database import get_session, Movie, Series, Episode, User  # noqa: E402
database.init_db()
import migrations  # noqa: E402
migrations.run_migrations()
import settings  # noqa: E402
settings.speichern("embedding", {"provider": "ollama", "url": "http://ollama.invalid:11434", "model": "bge-m3"})
import anbieter  # noqa: E402
anbieter.einbetten = vektor
anbieter.einbettung_verfuegbar = lambda: True

with get_session() as s:
    for i in range(120):
        g = GRUPPEN[i % 5]
        s.add(Movie(id=f"a{i:031x}", name=f"{g.title()} {i}", year=1990 + i % 30, overview=f"{g} {i}"))
    for i in range(10):
        s.add(Series(id=f"b{i:031x}", name=f"Serie {GRUPPEN[i % 5]} {i}", overview=GRUPPEN[i % 5]))
    for i in range(30):
        s.add(Episode(id=f"c{i:031x}", series_id=f"b{i % 10:031x}", season=1, episode=i, name=f"Folge {i}",
                      overview=GRUPPEN[i % 5]))
    s.add(User(jellyfin_user_id="a0" * 16, jellyfin_username="anna"))
    s.commit()
GESAMT = 160

import embeddings as E  # noqa: E402
import vektorspeicher  # noqa: E402


def warten(max_s=120.0):
    t0 = time.time()
    while True:
        time.sleep(0.1)
        if not E.einbettung_laeuft():
            time.sleep(0.2)
            if not E.einbettung_laeuft():
                return
        if time.time() - t0 > max_s:
            raise AssertionError("Lauf endet nicht")


def suche():
    return [E.search_by_text(q, k=10, media_type=m) for q in ("Drache", "Weltraum Reise", "Liebe")
            for m in (None, "movie", "episode", "any")]


def stimmt_mit_modell(name, modell):
    """Jeder Vektor der Sammlung ist die Einbettung seines Dokuments mit ``modell``."""
    falsch = 0
    for item_id, roh, meta, dok in E._speicher.sammlung(name).rohdaten():
        if not np.array_equal(roh, np.asarray(vektor(dok, {"model": modell}), dtype=np.float32)):
            falsch += 1
    return falsch


print("[bge-m3]")
erg = E.embed_all()
pruefe(erg["ok"] == GESAMT, f"bge-m3: {erg['ok']} eingebettet")
pruefe(E.embed_user_profile(1, "Drache Abenteuer"), "Profil bge-m3")
r1 = suche()
roh1 = E._speicher.sammlung("movies__bge_m3").rohdaten()
p1 = E.profile_all_similarities(1)
pruefe(sum(len(x) for x in r1) > 50 and len(p1) == GESAMT, "Suche und Passung liefern")

print("[Wechsel auf nomic-embed-text]")
settings.speichern("embedding", {"model": "nomic-embed-text"})
pruefe(E.MOVIE_COLLECTION == "movies" and E.PROFILE_COLLECTION == "user_profiles", "alte nomic-Namen")
warten()
st = E.einbettung_status()
pruefe(st["sammlung"] == "movies" and st["vektoren"] == GESAMT and st["fehlend"] == 0,
       f"nomic im Hintergrund eingebettet ({st['vektoren']}, fehlend {st['fehlend']})")
best = E._speicher.sammlungen()
pruefe(best.get("movies__bge_m3") == GESAMT and best.get("movies") == GESAMT and best.get("user_profiles__bge_m3") == 1,
       f"je Modell eigener Bestand: {best}")
pruefe(E._speicher.sammlung("movies").dimension() == 768 and E._speicher.sammlung("movies__bge_m3").dimension() == 1024,
       "Dimensionen 768 / 1024")
r_nomic = E.search_by_text("Drache", k=5)
pruefe(len(r_nomic) == 5 and all("drache" in x["name"].lower() for x in r_nomic[:3]), f"Suche mit nomic: {[x['name'] for x in r_nomic]}")
try:
    E._speicher.sammlung("movies").schreiben("x", np.ones(1024, dtype=np.float32), {"type": "movie"})
    pruefe(False, "falsche Dimension angenommen")
except ValueError as e:
    pruefe("Dimension 1024" in str(e), f"falsche Dimension abgewiesen ({e})")
pruefe(stimmt_mit_modell("movies", "nomic-embed-text") == 0 and stimmt_mit_modell("movies__bge_m3", "bge-m3") == 0,
       "keine vermischten Vektoren")
# Die Kette des Hintergrund-Laufs rechnet die Profile fuer das neue Modell
# gleich mit (job_embed_user_profiles); die Passung laeuft dann gegen nomic.
p_nomic = E.profile_all_similarities(1)
pruefe(len(p_nomic) == GESAMT and p_nomic != p1, "Passung mit dem nomic-Profil aus dem Lauf (eigene Werte)")

print("[zurueck auf bge-m3]")
settings.speichern("embedding", {"model": "bge-m3"})
time.sleep(0.3)
st = E.einbettung_status()
pruefe(not st["laeuft"] and st["fehlend"] == 0 and st["sammlung"] == "movies__bge_m3", f"kein Lauf, fehlend {st['fehlend']}")
roh2 = E._speicher.sammlung("movies__bge_m3").rohdaten()
pruefe(len(roh1) == len(roh2) and all(a[0] == b[0] and np.array_equal(a[1], b[1]) for a, b in zip(roh1, roh2)),
       "bge-m3-Bestand bitgleich")
pruefe(suche() == r1, "Suche identisch zur ersten")
pruefe(E.profile_all_similarities(1) == p1, "Passung identisch zur ersten")

print("[Wechsel mitten im Lauf]")
VERZOEGERUNG["s"] = 0.01
pruefe(E.einbettung_starten(force=True) == {"status": "gestartet"}, "Lauf (force) gestartet")
time.sleep(0.4)
pruefe(E.einbettung_laeuft(), "Lauf laeuft")
settings.speichern("embedding", {"model": "neu-embed"})
warten(180)
VERZOEGERUNG["s"] = 0.0
st = E.einbettung_status()
pruefe(st["sammlung"] == "movies__neu_embed" and st["fehlend"] == 0 and st["vektoren"] == GESAMT,
       f"neues Modell vollstaendig ({st['vektoren']}), letzter Lauf: {st['letzter_lauf']}")
pruefe(stimmt_mit_modell("movies__bge_m3", "bge-m3") == 0 and stimmt_mit_modell("movies__neu_embed", "neu-embed") == 0
       and stimmt_mit_modell("movies", "nomic-embed-text") == 0, "kein Vektor im falschen Bestand")

print("[Neustart: neuer Speicher auf derselben Datei]")
zweit = vektorspeicher.Vektorspeicher(E._speicher.pfad)
gleich = True
for name in E._speicher.sammlungen():
    a_ids, a_m, a_meta = E._speicher.sammlung(name).alle()
    b_ids, b_m, b_meta = zweit.sammlung(name).alle()
    gleich &= a_ids == b_ids and np.array_equal(a_m, b_m) and a_meta == b_meta
pruefe(gleich and zweit.sammlungen() == E._speicher.sammlungen(), f"alle Bestaende gleich ({zweit.sammlungen()})")

print("[ohne Modell]")
settings.speichern("embedding", {"model": ""})
warten()
# Ohne Modell zeigen die Sammlungen auf die alten Namen (wie bisher); die
# Passung rechnet dann mit dem, was dort liegt - es darf nur nichts werfen.
pruefe(E.search_by_text("Drache") == [] and isinstance(E.profile_all_similarities(1), dict),
       "Suche leer, Passung ohne Fehler")
pruefe(E.einbettung_status()["eingerichtet"] is False, "Status: nicht eingerichtet")
settings.speichern("embedding", {"model": "bge-m3"})
time.sleep(0.3)
pruefe(suche() == r1, "wieder bge-m3: Suche identisch")

print(f"\n{len(fehler)} Fehler")
shutil.rmtree(ordner, ignore_errors=True)
sys.exit(1 if fehler else 0)
