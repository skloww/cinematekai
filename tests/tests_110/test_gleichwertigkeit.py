"""(a) Gleichwertigkeit: eigener Vektorspeicher gegen ChromaDB 0.5.23 (1.1.0).

Aufruf (Python 3.12 mit backend/requirements.txt und zusaetzlich chromadb==0.5.23):
    python test_gleichwertigkeit.py

chromadb gehoert seit 1.1.0 nicht mehr zur App und steht nicht in
backend/requirements.txt. Ist es nicht installiert (etwa in der CI), meldet
der Test das in einer info-Zeile und endet mit 0, ohne etwas zu pruefen; der
Vergleich laeuft nur dort, wo chromadb vorhanden ist.

Eine Chroma-Sammlung wird genau so angelegt wie in 1.0.1
(get_or_create_collection mit {"hnsw:space": "cosine"}) und wie dort Eintrag
fuer Eintrag per upsert gefuellt: 300 Zufallsvektoren und 50 "echte" in fuenf
Gruppen (aehnliche Filme), 1024 Dimensionen wie bge-m3, Typen movie/series/
episode. Dieselben Daten kommen in derselben Reihenfolge in den neuen Speicher.

Geprueft fuer viele Abfragen (Zufall, nahe an Gruppen, gespeicherte Vektoren
selbst; n = 1/5/15/60/alle; Filter wie in search_by_text):
  * der neue Speicher liefert die EXAKTEN Nachbarn (Vergleich mit float64)
  * jeder Abstand, den Chroma liefert, ist derselbe wie im neuen Speicher
    (bis auf float32-Rundung, Toleranz 2e-6), ebenso score = round(1-d, 3)
  * Chroma mit search_ef=1000 (sucht damit praktisch erschoepfend) liefert
    dieselben IDs in derselben Reihenfolge
  * Chroma mit den Vorgaben von 1.0.1 (search_ef=10): Abweichungen nur dort,
    wo HNSW einen Nachbarn uebersieht - gezaehlt und erklaert
  * Passung (Profil -> alle Titel, alte Rechnung aus collection.get) gleich,
    auch nach der Prozent-Abbildung von bge-m3
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[2] / "backend")
ordner = Path(tempfile.mkdtemp(prefix="cinematekai-gleich-"))
os.environ["ANONYMIZED_TELEMETRY"] = "False"
sys.path.insert(0, str(BACKEND))

fehler: list[str] = []


def pruefe(ok, text):
    print(("  ok    " if ok else "  FEHLER ") + text)
    if not ok:
        fehler.append(text)


try:
    import chromadb  # noqa: E402
    from chromadb.config import Settings  # noqa: E402
except ImportError as e:
    print(f"  info  chromadb nicht installiert ({e}) - Vergleich mit ChromaDB 0.5.23 uebersprungen")
    shutil.rmtree(ordner, ignore_errors=True)
    sys.exit(0)
print(f"  info  chromadb {getattr(chromadb, '__version__', '?')}")
import vektorspeicher  # noqa: E402

D = 1024
rng = np.random.default_rng(20261013)
TYPEN = ("movie", "series", "episode")

# --- Daten ---------------------------------------------------------------
ids, vektoren, metas = [], [], []
for i in range(300):
    ids.append(f"z{i:03d}")
    vektoren.append(rng.normal(size=D).astype(np.float32))
    metas.append({"type": TYPEN[i % 3], "name": f"Zufall {i}", "year": 1950 + i % 70})
zentren = rng.normal(size=(5, D)).astype(np.float32)
for g in range(5):
    for j in range(10):
        ids.append(f"g{g}{j}")
        # Gruppe = Zentrum + Rauschen; nicht normiert (nicht jedes Modell liefert
        # Einheitsvektoren), Laenge schwankt.
        v = zentren[g] * (1.0 + 0.2 * rng.random()) + rng.normal(scale=0.6, size=D)
        vektoren.append(v.astype(np.float32))
        metas.append({"type": TYPEN[(g + j) % 2], "name": f"Gruppe {g} Film {j}", "year": 2000 + j})
# Zwei identische Vektoren (Gleichstand) und ein Nullvektor-freier Rest.
ids.append("dup_a"); vektoren.append(vektoren[-1].copy()); metas.append({"type": "movie", "name": "Dup A"})
ids.append("dup_b"); vektoren.append(vektoren[-1].copy()); metas.append({"type": "movie", "name": "Dup B"})
N = len(ids)
M = np.vstack(vektoren)

# --- Chroma wie 1.0.1 ------------------------------------------------------
client = chromadb.PersistentClient(path=str(ordner / "chroma"), settings=Settings(anonymized_telemetry=False))
col = client.get_or_create_collection(name="movies__bge_m3", metadata={"hnsw:space": "cosine"})
col_ef = client.get_or_create_collection(name="movies__ef", metadata={"hnsw:space": "cosine", "hnsw:search_ef": 1000})
for i in range(N):
    col.upsert(ids=[ids[i]], embeddings=[vektoren[i].tolist()], documents=[f"doc {i}"], metadatas=[metas[i]])
col_ef.upsert(ids=ids, embeddings=M.tolist(), documents=[f"doc {i}" for i in range(N)], metadatas=metas)

speicher = vektorspeicher.Vektorspeicher(ordner / "cinematekai.db")
neu = speicher.sammlung("movies__bge_m3")
for i in range(N):
    neu.schreiben(ids[i], vektoren[i], metas[i], f"doc {i}")

print("[Bestand]")
pruefe(col.count() == N and neu.anzahl() == N, f"beide {N} Eintraege")
pruefe(neu.ids() == ids, "Reihenfolge im neuen Speicher = Reihenfolge des Anlegens")

# --- exakte Referenz (float64) --------------------------------------------
M64 = M.astype(np.float64)
M64n = M64 / np.linalg.norm(M64, axis=1, keepdims=True)
typ_von = {i: m["type"] for i, m in zip(ids, metas)}


def erlaubt(where):
    if where is None:
        return list(range(N))
    (feld, bed), = where.items()
    werte = bed["$in"] if isinstance(bed, dict) else [bed]
    return [k for k in range(N) if metas[k].get(feld) in werte]


def exakt(q, n, where):
    q64 = np.asarray(q, dtype=np.float64)
    q64 = q64 / np.linalg.norm(q64)
    d = 1.0 - M64n @ q64
    stellen = erlaubt(where)
    reihe = sorted(stellen, key=lambda k: (d[k], k))[:n]
    return [ids[k] for k in reihe], [float(d[k]) for k in reihe], {ids[k]: float(d[k]) for k in stellen}


# --- Abfragen ---------------------------------------------------------------
anfragen = []
for _ in range(40):
    anfragen.append(("zufall", rng.normal(size=D).astype(np.float32)))
for _ in range(40):
    g = rng.integers(5)
    anfragen.append(("gruppe", (zentren[g] + rng.normal(scale=0.8, size=D)).astype(np.float32)))
for k in rng.choice(N, size=20, replace=False):
    anfragen.append(("gespeichert", vektoren[k].copy()))
FILTER = (None, {"type": "movie"}, {"type": "series"}, {"type": "episode"},
          {"type": {"$in": ["movie", "series"]}})
NS = (1, 5, 15, 60, N)

stat = {"abfragen": 0, "exakt_ok": 0, "abstand_ok": 0, "score_ok": 0, "ef_gleich": 0,
        "hnsw_gleich": 0, "hnsw_treffer": 0, "hnsw_soll": 0, "max_abw": 0.0, "score_vergl": 0,
        "ef_gleichstand": 0}
beispiele = []
je_art: dict[str, list[int]] = {}
for art, q in anfragen:
    for where in FILTER:
        verfuegbar = len(erlaubt(where))
        for n in NS:
            n_eff = min(n, verfuegbar)
            stat["abfragen"] += 1
            soll_ids, soll_d, alle_d = exakt(q, n_eff, where)
            treffer = neu.suchen(q, n_eff, where)
            t_ids = [t[0] for t in treffer]
            t_d = [t[1] for t in treffer]
            # 1. exakt: Abstaende an jeder Stelle gleich (IDs duerfen nur bei
            #    echtem Gleichstand tauschen), Menge erlaubt, aufsteigend.
            ok = (len(t_ids) == n_eff and len(set(t_ids)) == n_eff
                  and all(abs(a - b) < 2e-6 for a, b in zip(t_d, soll_d))
                  and all(i in alle_d for i in t_ids)
                  and all(t_d[j] <= t_d[j + 1] for j in range(len(t_d) - 1)))
            stat["exakt_ok"] += ok
            if not ok and len(beispiele) < 5:
                beispiele.append(("exakt", art, where, n, t_ids[:5], soll_ids[:5]))
            neu_d = {t[0]: t[1] for t in neu.suchen(q, N, where)}
            # 2. Chroma wie 1.0.1
            r = col.query(query_embeddings=[q.tolist()], n_results=max(1, min(n, N)), where=where,
                          include=["metadatas", "distances"])
            c_ids, c_d = r["ids"][0], r["distances"][0]
            abw = max((abs(c_d[j] - neu_d[c_ids[j]]) for j in range(len(c_ids))), default=0.0)
            stat["max_abw"] = max(stat["max_abw"], abw)
            stat["abstand_ok"] += abw < 2e-6
            for j in range(len(c_ids)):
                stat["score_vergl"] += 1
                stat["score_ok"] += round(1.0 - c_d[j], 3) == round(1.0 - neu_d[c_ids[j]], 3)
            stat["hnsw_gleich"] += c_ids == t_ids
            stat["hnsw_soll"] += len(soll_ids)
            stat["hnsw_treffer"] += len(set(c_ids) & set(soll_ids))
            # Je Art der Anfrage: wie oft verfehlt HNSW einen exakten Nachbarn
            # (Gleichstand zaehlt nicht als Fehlgriff)?
            je = je_art.setdefault(art, [0, 0])
            je[0] += 1
            je[1] += any(abs(neu_d[c_ids[j]] - t_d[j]) >= 2e-6 for j in range(len(c_ids))) \
                or len(c_ids) != len(t_ids)
            # 3. Chroma mit search_ef=1000
            r2 = col_ef.query(query_embeddings=[q.tolist()], n_results=max(1, min(n, N)), where=where,
                              include=["distances"])
            gleich = r2["ids"][0] == t_ids
            if not gleich:
                # Nur Gleichstand darf tauschen: g49, dup_a und dup_b sind
                # derselbe Vektor. Dann steht an jeder Stelle derselbe Abstand,
                # und die ID von Chroma hat bei uns genau diesen Abstand.
                e_ids, e_d = r2["ids"][0], r2["distances"][0]
                gleich = (len(e_ids) == len(t_ids)
                          and all(abs(e_d[j] - t_d[j]) < 2e-6 and abs(neu_d[e_ids[j]] - t_d[j]) < 2e-6
                                  for j in range(len(t_ids))))
                stat["ef_gleichstand"] += gleich
            stat["ef_gleich"] += gleich
            if not gleich and len(beispiele) < 10:
                beispiele.append(("ef", art, where, n, r2["ids"][0][:5], t_ids[:5]))

A = stat["abfragen"]
print(f"[Abfragen: {A} (= {len(anfragen)} Vektoren x {len(FILTER)} Filter x {len(NS)} Fenster)]")
pruefe(stat["exakt_ok"] == A, f"neuer Speicher exakt in {stat['exakt_ok']}/{A}")
pruefe(stat["abstand_ok"] == A, f"Chroma-Abstaende = neue Abstaende in {stat['abstand_ok']}/{A} "
       f"(groesste Abweichung {stat['max_abw']:.2e})")
pruefe(stat["score_ok"] == stat["score_vergl"], f"score = round(1-d, 3) gleich in {stat['score_ok']}/{stat['score_vergl']}")
pruefe(stat["ef_gleich"] == A, f"Chroma mit search_ef=1000: gleiche IDs/Reihenfolge in {stat['ef_gleich']}/{A} "
       f"(davon {stat['ef_gleichstand']} nur mit vertauschtem Gleichstand g49/dup_a/dup_b)")
recall = stat["hnsw_treffer"] / max(1, stat["hnsw_soll"])
print(f"  info  Chroma wie 1.0.1 (search_ef=10): gleiche Liste in {stat['hnsw_gleich']}/{A}, "
      f"Trefferquote der exakten Nachbarn {recall:.4f}")
pruefe(recall > 0.9, "HNSW-Abweichungen nur vereinzelt (naeherungsweise Suche, siehe unten)")
for art, (n_abfr, n_abw) in je_art.items():
    print(f"  info  {art:12s}: {n_abw}/{n_abfr} Abfragen, in denen HNSW (search_ef=10) einen exakten Nachbarn verfehlt")
for b in beispiele:
    print("  Beispiel", b)

# --- Gleichstand ---------------------------------------------------------------
print("[Gleichstand]")
q = vektoren[ids.index("dup_a")]
t = neu.suchen(q, 3, {"type": "movie"})
pruefe([x[0] for x in t[:2]] == ["dup_a", "dup_b"] and t[0][1] == t[1][1],
       f"gleicher Abstand: frueher angelegte Zeile zuerst ({[(x[0], x[1]) for x in t[:3]]})")
speicher.vergessen()
t2 = neu.suchen(q, 3, {"type": "movie"})
pruefe(t2 == t, "nach Neuladen aus der Datenbank: bitgleich dieselben Treffer")
neu.schreiben("dup_a", vektoren[ids.index("dup_a")], {"type": "movie", "name": "Dup A"})
pruefe([x[0] for x in neu.suchen(q, 2, {"type": "movie"})] == ["dup_a", "dup_b"],
       "Ueberschreiben behaelt den Platz (kein Nachruecken ans Ende)")

# --- Passung: alte Rechnung (1.0.1) gegen neue -------------------------------
print("[Passung]")
prof = (zentren[2] + rng.normal(scale=0.9, size=D)).astype(np.float32)
alt = col.get(include=["embeddings"])
MA = np.asarray(alt["embeddings"], dtype=np.float32)
norms = np.linalg.norm(MA, axis=1)
norms[norms == 0] = 1.0
alt_sims = dict(zip(alt["ids"], np.clip((MA @ prof) / (norms * float(np.linalg.norm(prof))), 0.0, 1.0).tolist()))
n_ids, n_sims = neu.aehnlichkeiten(prof)
neu_sims = dict(zip(n_ids, np.clip(n_sims, 0.0, 1.0).tolist()))
abw = max(abs(alt_sims[i] - neu_sims[i]) for i in ids)
pruefe(set(alt_sims) == set(neu_sims) and abw < 2e-6, f"Passung je Titel gleich (groesste Abweichung {abw:.2e})")
# Prozentwerte mit der Skala von bge-m3 (0,38 / 0,70). Profil auf die
# Gruppe gelegt, damit die Werte quer ueber die Skala liegen.
def prozent(s):
    return int(round(max(0.0, min(1.0, (s - 0.38) / 0.32)) * 100))
spanne = sorted(neu_sims.values())
gleich = sum(prozent(alt_sims[i]) == prozent(neu_sims[i]) for i in ids)
pruefe(gleich == N, f"Prozent gleich fuer {gleich}/{N} Titel (Spanne {spanne[0]:.3f}-{spanne[-1]:.3f})")
einzel = neu.vektor("g20")
alt_einzel = col.get(ids=["g20"], include=["embeddings"])["embeddings"][0]
a = float(np.dot(prof, alt_einzel) / (np.linalg.norm(prof) * np.linalg.norm(alt_einzel)))
b = float(np.dot(prof / np.linalg.norm(prof), einzel))
pruefe(abs(a - b) < 2e-6, f"Einzelwert (profile_movie_similarity) {a:.6f} vs {b:.6f}")

print("""
Erklaerung der HNSW-Abweichungen: Chroma sucht in einem HNSW-Graphen. Er
verfolgt von einem Einstiegspunkt aus nur die search_ef (Vorgabe 10, bzw. n,
wenn groesser) besten Kandidaten und kann dabei echte Nachbarn uebersehen -
besonders bei Zufallsvektoren hoher Dimension und mit Filtern, die viele
Knoten ausblenden. Die Abstaende, die er liefert, stimmen aber (siehe oben);
mit search_ef=1000 findet er dieselben Listen wie die exakte Suche. Der neue
Speicher rechnet alle Abstaende aus und ist damit exakt. Wie oft HNSW je
Art der Anfrage daneben lag, steht in den info-Zeilen oben; die Anzahl
schwankt von Lauf zu Lauf, weil Chroma den Graphen mit mehreren Faeden baut.""")

client._system.stop()
print(f"\n{len(fehler)} Fehler")
shutil.rmtree(ordner, ignore_errors=True)
sys.exit(1 if fehler else 0)
