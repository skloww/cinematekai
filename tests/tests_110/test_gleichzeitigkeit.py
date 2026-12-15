"""(f) Gleichzeitigkeit: Schreiben im Hintergrundfaden waehrend Abfragen (1.1.0).

Aufruf (Python 3.12 mit backend/requirements.txt):
    python test_gleichzeitigkeit.py

Teil 1, Vektorspeicher allein (2000 Vektoren x 256 Dimensionen):
  * ein Schreib-Faden ueberschreibt einen Eintrag "x" abwechselnd mit A und B,
    legt neue Eintraege an, loescht welche und aendert Metadaten;
  * vier Lese-Faeden suchen (mit und ohne Filter), rechnen aehnlichkeiten und
    lesen "x". Erwartet: keine Ausnahme, Treffer aufsteigend und ohne
    Doppelte, "x" ist immer GENAU A oder B (nie ein halb ueberschriebener
    Vektor), der Abstand von "x" zur Anfrage A ist immer einer der zwei
    moeglichen Werte;
  * danach liest ein neuer Speicher dieselbe Datei: identisch mit dem Stand
    im Speicher.
Teil 2, keine Verklemmung mit einer offenen Schreibtransaktion eines anderen
  Zugriffs (wie eine SQLAlchemy-Sitzung): Abfragen laufen weiter, der
  Schreiber wartet und kommt danach durch.
Teil 3, ganzes Backend: Einbett-Lauf im Hintergrund (einbettung_starten)
  waehrend search_by_text, profile_all_similarities und
  profile_movie_similarity aus mehreren Faeden laufen.

Zeiten: Die Grenzen sind so gewaehlt, dass auch ein langsamer, geteilter
Rechner (CI-Runner) sie schafft, ohne dass der Test seinen Sinn verliert:
Teil 1 laeuft mindestens 4 s und hoechstens 60 s, bis Schreiber und Leser je
mehr als 20 Runden geschafft haben; Teil 2 erlaubt 5 s fuer die Abfragen
(blockierte Leser wuerden bis zum busy-timeout von 30 s haengen); Teil 3
wartet bis zu 300 s auf das Ende des Einbett-Laufs.
"""
import hashlib
import importlib.abc
import logging
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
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
ordner = Path(tempfile.mkdtemp(prefix="cinematekai-gleichzeitig-"))
os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")
os.environ["CINEMATEKAI_CONFIG"] = str(ordner / "gibt-es-nicht.yaml")
sys.path.insert(0, str(BACKEND))
logging.basicConfig(level=logging.WARNING, format="%(name)s %(levelname)s %(message)s")
import vektorspeicher  # noqa: E402

# ---------------------------------------------------------------------------
print("[1 Speicher: Schreiben und Lesen gleichzeitig]")
D = 256
rng = np.random.default_rng(3)
sp = vektorspeicher.Vektorspeicher(ordner / "allein.db")
s = sp.sammlung("movies__bge_m3")
basis = rng.normal(size=(2000, D)).astype(np.float32)
s.uebernehmen([f"m{i}" for i in range(2000)], basis,
              [{"type": ("movie", "series", "episode")[i % 3], "name": f"T{i}"} for i in range(2000)])
A = rng.normal(size=D).astype(np.float32)
B = rng.normal(size=D).astype(np.float32)
s.schreiben("x", A, {"type": "movie", "name": "x"})
A_n = vektorspeicher._normiert(A)
B_n = vektorspeicher._normiert(B)
d_AA = float(np.float32(1.0) - A_n @ A_n)
d_AB = float(np.float32(1.0) - A_n @ B_n)

stopp = threading.Event()
probleme: list[str] = []
zaehler = {"schreiben": 0, "lesen": 0}
zaehler_lock = threading.Lock()


def schreiber():
    k = 0
    try:
        while not stopp.is_set():
            s.schreiben("x", A if k % 2 else B, {"type": "movie", "name": "x"})
            s.schreiben(f"neu{k}", rng.normal(size=D).astype(np.float32), {"type": "series", "name": f"neu{k}"})
            if k % 5 == 4:
                s.loeschen([f"neu{k - 3}", f"m{k}"])
            if k % 7 == 0:
                s.metadaten_setzen({f"m{1000 + k}": {"type": "episode", "name": f"geaendert{k}"}})
            k += 1
            with zaehler_lock:
                zaehler["schreiben"] += 1
    except Exception as e:  # pragma: no cover - waere ein Fehler
        probleme.append(f"Schreiber: {type(e).__name__}: {e}")


def leser(nr):
    lrng = np.random.default_rng(100 + nr)
    try:
        while not stopp.is_set():
            q = lrng.normal(size=D).astype(np.float32)
            for filt in (None, {"type": {"$in": ["movie", "series"]}}, {"type": "episode"}):
                t = s.suchen(q, 20, filt)
                d = [x[1] for x in t]
                if d != sorted(d) or len({x[0] for x in t}) != len(t) or len(t) != 20:
                    probleme.append(f"Leser {nr}: Treffer ungeordnet/doppelt/zu wenige")
                if filt and any((x[2] or {}).get("type") not in (["movie", "series"] if "$in" in str(filt) else ["episode"])
                                for x in t):
                    probleme.append(f"Leser {nr}: Filter verletzt")
            ids, sims = s.aehnlichkeiten(q)
            if len(ids) != len(sims) or len(set(ids)) != len(ids):
                probleme.append(f"Leser {nr}: aehnlichkeiten inkonsistent")
            vx = s.vektor("x")
            if not (np.array_equal(vx, A_n) or np.array_equal(vx, B_n)):
                probleme.append(f"Leser {nr}: x ist weder A noch B")
            tx = [x for x in s.suchen(A, 3000, {"type": "movie"}) if x[0] == "x"]
            # Toleranz 1e-6: Matrix mal Vektor summiert in anderer Reihenfolge
            # als ein einzelnes Skalarprodukt. Ein halb ueberschriebener
            # Vektor laege weit dazwischen (d_AA ~ 0, d_AB ~ 1).
            if len(tx) != 1 or min(abs(tx[0][1] - d_AA), abs(tx[0][1] - d_AB)) > 1e-6:
                probleme.append(f"Leser {nr}: Abstand von x {tx[0][1] if tx else None} nicht in {(d_AA, d_AB)}")
            with zaehler_lock:
                zaehler["lesen"] += 1
    except Exception as e:  # pragma: no cover
        probleme.append(f"Leser {nr}: {type(e).__name__}: {e}")


faeden = [threading.Thread(target=schreiber)] + [threading.Thread(target=leser, args=(i,)) for i in range(4)]
t_start = time.monotonic()
for f in faeden:
    f.start()
time.sleep(4.0)
# Auf einem langsamen Rechner (jedes Schreiben ist eine Transaktion mit fsync)
# laeuft der Teil laenger, bis beide Seiten genug Runden hatten - statt die
# Mindestzahl zu senken. Hoechstens 60 s; wer dann noch zu wenig Runden hat,
# wurde ausgehungert, und das meldet die Pruefung unten.
while time.monotonic() - t_start < 60.0:
    with zaehler_lock:
        if zaehler["schreiben"] > 20 and zaehler["lesen"] > 20:
            break
    time.sleep(0.1)
t_teil1 = time.monotonic() - t_start
stopp.set()
for f in faeden:
    f.join(timeout=30)
pruefe(not any(f.is_alive() for f in faeden), "alle Faeden beendet")
pruefe(not probleme, f"keine Probleme ({len(probleme)}: {probleme[:3]})")
pruefe(zaehler["schreiben"] > 20 and zaehler["lesen"] > 20,
       f"{zaehler['schreiben']} Schreib- und {zaehler['lesen']} Leserunden gelaufen (in {t_teil1:.1f} s)")
zweit = vektorspeicher.Vektorspeicher(ordner / "allein.db")
a_ids, a_m, a_meta = s.alle()
b_ids, b_m, b_meta = zweit.sammlung("movies__bge_m3").alle()
pruefe(a_ids == b_ids and np.array_equal(a_m, b_m) and a_meta == b_meta,
       f"Speicher und Datenbank danach gleich ({len(a_ids)} Eintraege)")

# ---------------------------------------------------------------------------
print("[2 Offene Schreibtransaktion eines anderen Zugriffs]")
fremd = sqlite3.connect(ordner / "allein.db", isolation_level=None, check_same_thread=False)
fremd.execute("BEGIN IMMEDIATE")
fremd.execute("CREATE TABLE IF NOT EXISTS anderes (x)")
fertig = {}


def spaeter_schreiben():
    t0 = time.perf_counter()
    s.schreiben("wartet", A, {"type": "movie"})
    fertig["s"] = time.perf_counter() - t0


w = threading.Thread(target=spaeter_schreiben)
w.start()
# 0,5 s (frueher 0,3 s), damit der Schreiber auch auf einem langsamen Rechner
# sicher schon an der Sperre der fremden Transaktion wartet.
time.sleep(0.5)
t0 = time.perf_counter()
for _ in range(50):
    s.suchen(B, 10, {"type": "movie"})
    s.aehnlichkeiten(B)
t_lesen = time.perf_counter() - t0
# Grenze 5 s (frueher 2 s): Lokal dauern die 100 Abfragen um 50 ms. Wuerden
# sie hinter dem wartenden Schreiber haengen, kaemen sie erst nach dessen
# busy-timeout (30 s) frei - der Unterschied bleibt also deutlich.
pruefe(w.is_alive() and t_lesen < 5.0, f"Schreiber wartet, 100 Abfragen laufen trotzdem ({t_lesen * 1000:.0f} ms)")
time.sleep(1.0)
fremd.execute("COMMIT")
w.join(timeout=30)
pruefe(not w.is_alive() and fertig.get("s", 0) > 1.0 and s.vektor("wartet") is not None,
       f"nach dem Commit kommt der Schreiber durch ({fertig.get('s', 0):.1f} s gewartet)")
fremd.close()

# ---------------------------------------------------------------------------
print("[3 Backend: Einbett-Lauf im Hintergrund waehrend Anfragen]")
GRUPPEN = ("drache", "weltraum", "liebe", "krimi", "tier")


def vektor(text, abschnitt=None):
    time.sleep(0.003)
    seed = int(hashlib.sha256((text or "").encode()).hexdigest()[:16], 16)
    v = np.random.default_rng(seed).normal(scale=0.3, size=1024)
    for k, g in enumerate(GRUPPEN):
        if g in (text or "").lower():
            v[k * 9] += 3.0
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
with get_session() as ses:
    for i in range(400):
        ses.add(Movie(id=f"a{i:031x}", name=f"{GRUPPEN[i % 5]} {i}", overview=GRUPPEN[i % 5]))
    for i in range(40):
        ses.add(Series(id=f"b{i:031x}", name=f"Serie {i}", overview=GRUPPEN[i % 5]))
    for i in range(160):
        ses.add(Episode(id=f"c{i:031x}", series_id=f"b{i % 40:031x}", season=1, episode=i, name=f"F{i}",
                        overview=GRUPPEN[i % 5]))
    ses.add(User(jellyfin_user_id="a0" * 16, jellyfin_username="anna"))
    ses.commit()
import embeddings as E  # noqa: E402
# Ein Teil vorab, damit Suche und Passung schon waehrend des Laufs etwas finden.
from sqlmodel import select  # noqa: E402
with get_session() as ses:
    erste = ses.exec(select(Movie).limit(50)).all()
for m in erste:
    E.embed_movie(m)
E.embed_user_profile(1, "drache abenteuer")
probleme3: list[str] = []
runden = {"n": 0}
stopp3 = threading.Event()


def anfragen(nr):
    try:
        while not stopp3.is_set():
            r = E.search_by_text(("drache", "weltraum", "liebe")[nr % 3], k=10)
            if [x["distance"] for x in r] != sorted(x["distance"] for x in r):
                probleme3.append("Suche ungeordnet")
            sims = E.profile_all_similarities(1)
            if not sims or any(not (0.0 <= v <= 1.0) for v in sims.values()):
                probleme3.append(f"Passung leer/ausserhalb [0,1] ({len(sims)})")
            E.profile_movie_similarity(1, f"a{nr:031x}")
            runden["n"] += 1
    except Exception as e:  # pragma: no cover
        probleme3.append(f"{type(e).__name__}: {e}")


pruefe(E.einbettung_starten() == {"status": "gestartet"}, "Lauf im Hintergrund gestartet")
af = [threading.Thread(target=anfragen, args=(i,)) for i in range(3)]
for f in af:
    f.start()
t0 = time.time()
time.sleep(0.5)
# Bis zu 300 s (frueher 120 s) fuer einen langsamen Rechner; ob der Lauf
# vollstaendig war, pruefen die Zeilen unten unveraendert.
while E.einbettung_laeuft() and time.time() - t0 < 300:
    time.sleep(0.1)
stopp3.set()
for f in af:
    f.join(timeout=30)
st = E.einbettung_status()
pruefe(not probleme3, f"keine Fehler in den Anfrage-Faeden ({probleme3[:3]})")
pruefe(runden["n"] > 10, f"{runden['n']} Anfragerunden waehrend des Laufs")
pruefe(st["vektoren"] == 600 and st["fehlend"] == 0 and st["letzter_lauf"]["fehler"] is None,
       f"Lauf vollstaendig: {st['vektoren']} Vektoren, fehlend {st['fehlend']}")
pruefe(len(E.profile_all_similarities(1)) == 600, "Passung danach ueber alle 600")

shutil.rmtree(ordner, ignore_errors=True)
print(f"\n{len(fehler)} Fehler")
sys.exit(1 if fehler else 0)
