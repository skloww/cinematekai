"""(e) Leistung des eigenen Vektorspeichers: 10.000 Vektoren x 1024 Dimensionen (1.1.0).

Aufruf (Python 3.12 mit backend/requirements.txt):
    python test_leistung.py

Gemessen (je 100 Abfragen nach dem ersten Laden, Zeiten in ms):
  * Suche ohne Filter, mit {"type": {"$in": [movie, series]}} und mit
    {"type": "episode"}, Fenster 15 und 60      -> jede einzelne < Grenze
  * aehnlichkeiten (Passung gegen alle 10.000) -> < Grenze
  * Einzelvektor lesen, Schreiben eines Vektors (eine Transaktion, mit
    fsync von SQLite) -> < Grenze
  * erstes Laden der Sammlung aus SQLite und die Uebernahme von 10.000
    Vektoren in einem Schritt (wie beim Import eines Exports)
Zum Vergleich: eine typische Heimbibliothek hat einige tausend Eintraege.

Die Grenze je einzelner Abfrage ist 50 ms. Auf geteilten Rechnern (etwa
CI-Runnern) schwanken einzelne Laufzeiten stark, vor allem beim Schreiben
mit fsync; dort setzt CINEMATEKAI_TEST_GRENZE_MS eine hoehere Grenze. Welche
Grenze galt, steht in der Ausgabe.
"""
import os
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[2] / "backend")
sys.path.insert(0, str(BACKEND))
import vektorspeicher  # noqa: E402

fehler: list[str] = []


def pruefe(ok, text):
    print(("  ok    " if ok else "  FEHLER ") + text, flush=True)
    if not ok:
        fehler.append(text)


ordner = Path(tempfile.mkdtemp(prefix="cinematekai-leistung-"))
N, D = 10_000, 1024
GRENZE_MS = float(os.environ.get("CINEMATEKAI_TEST_GRENZE_MS", "50"))
if not GRENZE_MS > 0:
    raise SystemExit(f"CINEMATEKAI_TEST_GRENZE_MS muss eine positive Zahl sein, nicht {GRENZE_MS}")
print(f"  info  Grenze je Abfrage: {GRENZE_MS:g} ms"
      + (" (gesetzt ueber CINEMATEKAI_TEST_GRENZE_MS, Vorgabe 50)"
         if "CINEMATEKAI_TEST_GRENZE_MS" in os.environ else " (Vorgabe)"), flush=True)
rng = np.random.default_rng(7)
M = rng.normal(size=(N, D)).astype(np.float32)
ids = [f"{i:032x}" for i in range(N)]
TYPEN = ("movie", "series", "episode")
metas = [{"type": TYPEN[i % 3] if i % 10 else "episode", "name": f"Titel {i}", "year": 1950 + i % 75,
          "genres": "Drama, Abenteuer", "collection_names": ""} for i in range(N)]
doks = [f"Title: Titel {i} | Plot: " + "x" * 400 for i in range(N)]

sp = vektorspeicher.Vektorspeicher(ordner / "cinematekai.db")
s = sp.sammlung("movies__bge_m3")
t0 = time.perf_counter()
neu = s.uebernehmen(ids, M, metas, doks)
t_import = time.perf_counter() - t0
pruefe(len(neu) == N, f"Uebernahme von {N} Vektoren in einem Schritt: {t_import:.2f} s")
groesse = (ordner / "cinematekai.db").stat().st_size
print(f"  info  Datenbank danach {groesse / 1e6:.1f} MB")

sp.vergessen()
t0 = time.perf_counter()
pruefe(s.anzahl() == N, "Anzahl ohne Laden (COUNT)")
t_count = time.perf_counter() - t0
t0 = time.perf_counter()
s.suchen(M[0], 1)
t_laden = time.perf_counter() - t0
print(f"  info  COUNT ohne Laden {t_count * 1000:.1f} ms, erstes Laden + Abfrage {t_laden * 1000:.0f} ms")
pruefe(t_laden < 5.0, "erstes Laden unter 5 s")


def messen(name, fn, wiederholungen=100):
    zeiten = []
    for k in range(wiederholungen):
        t0 = time.perf_counter()
        fn(k)
        zeiten.append((time.perf_counter() - t0) * 1000)
    zeiten.sort()
    med, p95, mx = statistics.median(zeiten), zeiten[int(len(zeiten) * 0.95) - 1], zeiten[-1]
    pruefe(mx < GRENZE_MS, f"{name:44s} Median {med:6.2f}  p95 {p95:6.2f}  max {mx:6.2f} ms (< {GRENZE_MS:g})")
    return med


anfragen = rng.normal(size=(100, D)).astype(np.float32)
for fenster in (15, 60):
    messen(f"Suche ohne Filter, n={fenster}", lambda k: s.suchen(anfragen[k], fenster))
    messen(f"Suche Filme+Serien ($in), n={fenster}",
           lambda k: s.suchen(anfragen[k], fenster, {"type": {"$in": ["movie", "series"]}}))
    messen(f"Suche nur Folgen, n={fenster}", lambda k: s.suchen(anfragen[k], fenster, {"type": "episode"}))
messen("aehnlichkeiten (Passung gegen alle)", lambda k: s.aehnlichkeiten(anfragen[k]))
messen("Passung als dict wie embeddings.py",
       lambda k: (lambda r: {r[0][i]: float(x) for i, x in enumerate(np.clip(r[1], 0, 1))})(s.aehnlichkeiten(anfragen[k])))
messen("Einzelvektor lesen", lambda k: s.vektor(ids[k * 37]))
messen("Schreiben eines Vektors (Transaktion)", lambda k: s.schreiben(ids[k * 53], anfragen[k], metas[k * 53], "neu"),
       wiederholungen=30)

# Ergebnis bleibt richtig (Stichprobe gegen float64)
q = anfragen[0].astype(np.float64)
q /= np.linalg.norm(q)
roh = {r[0]: r[1] for r in s.rohdaten()}
MM = np.vstack([roh[i] for i in ids]).astype(np.float64)
d = 1 - (MM / np.linalg.norm(MM, axis=1, keepdims=True)) @ q
soll = [ids[k] for k in np.argsort(d, kind="stable")[:15]]
pruefe([t[0] for t in s.suchen(anfragen[0], 15)] == soll, "Stichprobe: Treffer exakt")

shutil.rmtree(ordner, ignore_errors=True)
print(f"\n{len(fehler)} Fehler")
sys.exit(1 if fehler else 0)
