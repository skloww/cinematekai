"""(b) Export aus 1.0.1 (Chroma) und Uebernahme in 1.1.0 - echte Staende beider Versionen.

Aufruf (Python 3.11 oder 3.12 mit backend/requirements.txt und chromadb==0.5.23; ohne chromadb
oder ohne den Commit von 1.0.1 im Repository meldet der Test "uebersprungen" und endet mit 0):
    python test_export_import.py

Ablauf, jede Phase in einem eigenen Prozess mit gemeinsamem Datenordner:

  1. alt:  das Backend von 1.0.1 (git archive cbeee03) legt eine Bibliothek an
           (700 Filme, 100 Serien, 400 Folgen, 3 Nutzer) und bettet sie mit
           nachgestellten Vektoren ein - erst mit nomic-embed-text (768 Dim.,
           alte Sammlungsnamen "movies"/"user_profiles"), dann Modellwechsel auf
           bge-m3 (1024 Dim.) ueber den Beobachter wie im Admin-Bereich. Mehr
           als 1000 Eintraege je Sammlung, damit Chroma einen Teil schon in
           die HNSW-Dateien geschrieben hat und den Rest beim Oeffnen aus
           seinem Protokoll nachholt - wie in einem echten Bestand. Danach
           werden Suche, Aehnliche, Passung und Status mit 1.0.1 gerechnet
           und gespeichert.
  2. export: tools/chroma_export.py genau wie dokumentiert ueber stdin
           ("python - <daten> < tools/chroma_export.py"), waehrend ein
           zweiter Prozess einen Chroma-Client auf data/chroma offen haelt
           (wie das laufende Backend im alten Container). data/chroma muss
           danach bitgleich sein; keine Reste im Datenordner. Ein zweiter
           Export legt den ersten beiseite.
  3. neu:  das Backend von 1.1.0 startet (TestClient mit Startup) in einem
           Prozess, in dem chromadb gesperrt ist. Erwartet: Migration 007,
           alle Sammlungen 1:1 uebernommen (IDs, Vektoren bitgleich,
           Metadaten, Dokumente), Export umbenannt, Marken unveraendert,
           Hinweis auf den alten Ordner im Log; Suche/Aehnliche/Passung
           gleich wie in 1.0.1 (Abweichungen nur, wo Chromas HNSW-Suche einen
           naeheren Nachbarn uebersah - der neue Speicher sucht exakt).
           Zweiter Start: nichts wird erneut uebernommen. Kaputte und
           unvollstaendige Exporte werden abgewiesen, ein Export in eine
           schon gefuellte Sammlung ergaenzt nur Fehlendes.
"""
import hashlib
import importlib.abc
import io
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

REPO = Path(os.environ.get("CINEMATEKAI_TEST_REPO") or Path(__file__).resolve().parents[2])
BACKEND_NEU = REPO / "backend"
EXPORT_SKRIPT = REPO / "tools" / "chroma_export.py"
ALT_COMMIT = "cbeee03"

fehler: list[str] = []


def pruefe(ok, text):
    print(("  ok    " if ok else "  FEHLER ") + text, flush=True)
    if not ok:
        fehler.append(text)


# ---------------------------------------------------------------------------
# Gemeinsam: Bibliothek und nachgestellte Einbettung
# ---------------------------------------------------------------------------
GRUPPEN = ("Drache", "Weltraum", "Liebe", "Krimi", "Tier", "Krieg")
N_FILME, N_SERIEN, FOLGEN_JE_SERIE = 700, 100, 4
NUTZER = (("a0" * 16, "anna", "Drache Fantasy Abenteuer Animation"),
          ("b0" * 16, "ben", "Weltraum Science Fiction Krieg"),
          ("c0" * 16, "carl", "Liebe Krimi Paris Hafen"))


def film_id(i):
    return "a" + f"{i:031x}"


def serien_id(i):
    return "b" + f"{i:031x}"


def folgen_id(i):
    return "c" + f"{i:031x}"


_ZENTREN: dict = {}


def _zentrum(modell, k, dim):
    schl = (modell, k, dim)
    if schl not in _ZENTREN:
        seed = int(hashlib.sha256(f"zentrum|{modell}|{k}".encode()).hexdigest()[:16], 16)
        _ZENTREN[schl] = np.random.default_rng(seed).normal(size=dim)
    return _ZENTREN[schl]


def vektor(text, abschnitt=None):
    """Nachgestellte Einbettung: je Stichwort eine Richtung (Gruppe), dazu
    Rauschen aus dem Text - gleich in jedem Prozess. nomic: 768, sonst 1024."""
    modell = ((abschnitt or {}).get("model") or "bge-m3").strip()
    dim = 768 if modell.startswith("nomic") else 1024
    seed = int(hashlib.sha256(f"{modell}|{text}".encode()).hexdigest()[:16], 16)
    v = np.random.default_rng(seed).normal(scale=0.45, size=dim)
    t = (text or "").lower()
    for k, w in enumerate(GRUPPEN):
        if w.lower() in t:
            v = v + _zentrum(modell, k, dim)
    return [float(x) for x in v.astype(np.float32)]


ANFRAGEN = ("Drache Abenteuer", "Reise durch den Weltraum", "Liebe in Paris",
            "Krimi am Hafen", "lustige Tiere im Zoo", "Krieg und Geschichte",
            "etwas ganz anderes zum Abschalten")
AUSSCHLUSS = [film_id(i) for i in range(0, 60, 6)]
AEHNLICH = [film_id(i) for i in (1, 7, 13, 222, 431)]
PAARE = [(1, film_id(3)), (2, film_id(10)), (3, serien_id(5)), (1, folgen_id(7)), (2, "gibt-es-nicht")]


def bibliothek_anlegen():
    from database import get_session, Movie, Series, Episode, User
    with get_session() as s:
        for i in range(N_FILME):
            g = GRUPPEN[i % len(GRUPPEN)]
            s.add(Movie(id=film_id(i), name=f"{g} Film {i}", year=1950 + i % 75,
                        genres="Abenteuer" if i % 2 else "Drama",
                        overview=f"Eine Geschichte ueber {g} Nummer {i}.",
                        runtime_min=80 + i % 60, community_rating=5 + (i % 50) / 10))
        for i in range(N_SERIEN):
            g = GRUPPEN[(i * 5) % len(GRUPPEN)]
            s.add(Series(id=serien_id(i), name=f"{g} Serie {i}", year=1990 + i % 30,
                         genres="Serie", overview=f"Serie ueber {g}.", status="ended"))
        for i in range(N_SERIEN * FOLGEN_JE_SERIE):
            sid = serien_id(i // FOLGEN_JE_SERIE)
            g = GRUPPEN[(i * 7) % len(GRUPPEN)]
            s.add(Episode(id=folgen_id(i), series_id=sid, season=1, episode=i % FOLGEN_JE_SERIE + 1,
                          name=f"Folge {i}", overview=f"{g} in Folge {i}.", runtime_min=45))
        for jf, name, _ in NUTZER:
            s.add(User(jellyfin_user_id=jf, jellyfin_username=name, display_name=name))
        s.commit()


def referenz_berechnen(E):
    """Dieselben oeffentlichen Aufrufe in 1.0.1 und 1.1.0."""
    out = {"suche": [], "aehnlich": [], "passung": {}, "prozent": {}, "einzel": []}
    for text in ANFRAGEN:
        for media_type in (None, "movie", "series", "episode", "any"):
            for k in (5, 15, 60):
                for ohne in (None, AUSSCHLUSS):
                    r = E.search_by_text(text, k=k, exclude_ids=ohne, media_type=media_type)
                    out["suche"].append({"args": [text, k, ohne is not None, media_type], "r": r})
    for mid in AEHNLICH:
        out["aehnlich"].append({"id": mid, "r": E.search_similar(mid, k=10, exclude_ids=AUSSCHLUSS[:3])})
    for uid in (1, 2, 3):
        sims = E.profile_all_similarities(uid)
        out["passung"][str(uid)] = sims
        out["prozent"][str(uid)] = {i: E.passung_prozent(s) for i, s in sims.items()}
    for uid, mid in PAARE:
        out["einzel"].append([uid, mid, E.profile_movie_similarity(uid, mid)])
    st = E.einbettung_status()
    out["status"] = {k: st[k] for k in ("modell", "sammlung", "vektoren", "eintraege_gesamt",
                                         "eingebettet", "fehlend")}
    out["skala"] = {k: v for k, v in E.skala().items() if k != "gemessen_am"}
    return out


def umgebung(ordner: Path, backend: Path):
    os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")
    os.environ["CINEMATEKAI_CONFIG"] = str(ordner / "gibt-es-nicht.yaml")
    os.environ["CINEMATEKAI_STATIC"] = str(ordner / "static")
    os.environ["ANONYMIZED_TELEMETRY"] = "False"
    sys.path.insert(0, str(backend))


def ordner_hash(pfad: Path) -> dict:
    out = {}
    for p in sorted(pfad.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(pfad))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


# ---------------------------------------------------------------------------
# Phase 1: 1.0.1
# ---------------------------------------------------------------------------
def phase_alt(ordner: Path) -> int:
    umgebung(ordner, ordner / "alt" / "backend")
    logging.basicConfig(level=logging.WARNING, format="%(name)s %(levelname)s %(message)s")
    import database
    database.init_db()
    import migrations
    migrations.run_migrations()
    import settings
    settings.speichern("embedding", {"provider": "ollama", "url": "http://ollama.invalid:11434",
                                     "model": "nomic-embed-text"})
    import anbieter
    anbieter.einbetten = vektor
    anbieter.einbettung_verfuegbar = lambda: True
    bibliothek_anlegen()
    import embeddings as E
    pruefe("chromadb" in sys.modules and str(ordner / "alt") in E.__file__, f"1.0.1 mit chromadb ({E.__file__})")
    t0 = time.time()
    erg = E.embed_all()
    pruefe(erg.get("ok") == 1200 and erg.get("failed") == 0, f"nomic: {erg.get('ok')} eingebettet ({time.time() - t0:.0f} s)")
    for uid, (_, _, text) in enumerate(NUTZER, start=1):
        E.embed_user_profile(uid, text)
    # Modellwechsel wie im Admin-Bereich: der Beobachter stellt um und startet
    # den Lauf im Hintergrund.
    settings.speichern("embedding", {"model": "bge-m3"})
    t0 = time.time()
    time.sleep(0.2)
    while E.einbettung_laeuft() and time.time() - t0 < 600:
        time.sleep(0.2)
    st = E.einbettung_status()
    pruefe(st["sammlung"] == "movies__bge_m3" and st["fehlend"] == 0 and st["vektoren"] == 1200,
           f"bge-m3 nach Modellwechsel: {st['vektoren']} Vektoren, fehlend {st['fehlend']} ({time.time() - t0:.0f} s)")
    for uid, (_, _, text) in enumerate(NUTZER, start=1):
        E.embed_user_profile(uid, text)
    # Ein verwaister Vektor (Titel inzwischen aus Jellyfin verschwunden) und
    # ein Eintrag ohne Metadaten-Typ: beides kommt in echten Bestaenden vor.
    E._collection.upsert(ids=["d" + "0" * 31], embeddings=[vektor("Waise Drache", {"model": "bge-m3"})],
                         documents=["Waise"], metadatas=[{"type": "movie", "name": "Waise", "year": 0}])
    ref = referenz_berechnen(E)
    ref["sammlungen"] = {c.name: c.count() for c in E._client.list_collections()}
    ref["chroma_metadata"] = {c.name: dict(c.metadata or {}) for c in E._client.list_collections()}
    pruefe(ref["sammlungen"] == {"movies": 1200, "user_profiles": 3, "movies__bge_m3": 1201,
                                 "user_profiles__bge_m3": 3}, f"Chroma-Sammlungen {ref['sammlungen']}")
    pruefe(sum(len(x["r"]) for x in ref["suche"]) > 1000, "1.0.1 liefert Suchtreffer")
    (ordner / "referenz_alt.json").write_text(json.dumps(ref), encoding="utf-8")
    E._client._system.stop()
    print(f"{len(fehler)} Fehler (alt)")
    return 1 if fehler else 0


def phase_halten(ordner: Path) -> int:
    """Haelt einen Chroma-Client offen, bis die Datei 'stopp' erscheint."""
    os.environ["ANONYMIZED_TELEMETRY"] = "False"
    import chromadb
    from chromadb.config import Settings
    c = chromadb.PersistentClient(path=str(ordner / "data" / "chroma"), settings=Settings(anonymized_telemetry=False))
    n = c.get_collection("movies__bge_m3").count()
    (ordner / "haelt").write_text(str(n), encoding="utf-8")
    while not (ordner / "stopp").exists():
        time.sleep(0.1)
    c._system.stop()
    return 0


# ---------------------------------------------------------------------------
# Phase 3: 1.1.0
# ---------------------------------------------------------------------------
class _KeinChroma(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name == "chromadb" or name.startswith("chromadb."):
            raise ImportError("chromadb ist in diesem Test gesperrt")
        return None


def _vergleich(neu_r, alt_r, abstaende):
    """'gleich', 'hnsw' (neu exakt, Chroma hat einen naeheren Nachbarn
    uebersehen) oder eine Fehlerbeschreibung."""
    n_ids = [x["movie_id"] for x in neu_r]
    a_ids = [x["movie_id"] for x in alt_r]
    n_d = [x["distance"] for x in neu_r]
    a_d = [x["distance"] for x in alt_r]
    if n_ids == a_ids and all(abs(a - b) < 2e-6 for a, b in zip(n_d, a_d)):
        return "gleich", None
    # Gleichstand oder HNSW: jeder Abstand von Chroma muss unserer sein, und
    # wir duerfen an jeder Stelle nur naeher (oder gleich) liegen.
    for i, d in zip(a_ids, a_d):
        if i not in abstaende or abs(abstaende[i] - d) >= 2e-6:
            return f"Abstand von {i} weicht ab ({d} vs {abstaende.get(i)})", None
    if len(n_ids) < len(a_ids):
        return f"weniger Treffer ({len(n_ids)} statt {len(a_ids)})", None
    if any(nd > ad + 2e-6 for nd, ad in zip(n_d, a_d)):
        return "neuer Speicher liegt an einer Stelle weiter weg", None
    return "hnsw", len(set(n_ids) - set(a_ids))


def phase_neu(ordner: Path) -> int:
    sys.meta_path.insert(0, _KeinChroma())
    umgebung(ordner, BACKEND_NEU)
    (ordner / "static").mkdir(exist_ok=True)
    (ordner / "static" / "index.html").write_text("<!doctype html><title>x</title>", encoding="utf-8")
    puffer = io.StringIO()
    logging.basicConfig(level=logging.INFO, stream=puffer, format="%(name)s %(levelname)s %(message)s")
    daten = ordner / "data"
    chroma_vorher = ordner_hash(daten / "chroma")
    ref = json.loads((ordner / "referenz_alt.json").read_text(encoding="utf-8"))

    import anbieter
    anbieter.einbetten = vektor
    anbieter.einbettung_verfuegbar = lambda: True
    import llm_client
    llm_client.is_available = lambda: False
    from starlette.testclient import TestClient
    import main
    import auth
    import embeddings as E
    import vektorspeicher
    import recommendations as R
    R._curate_in_background = lambda *a, **k: None
    from database import get_session, Movie, Series, Episode
    from sqlmodel import select, func

    def marken():
        with get_session() as s:
            return sum(int(s.exec(select(func.count(t.id)).where(t.embedded == True)).one())  # noqa: E712
                       for t in (Movie, Series, Episode))

    print("[Start von 1.1.0]")
    pruefe(str(BACKEND_NEU) in E.__file__ and "chromadb" not in sys.modules, f"1.1.0 ohne chromadb ({E.__file__})")
    marken_vorher = marken()
    with TestClient(main.app) as c:
        log = puffer.getvalue()
        export_weg = not (daten / "vektor_export").exists()
        umbenannt = sorted(p.name for p in daten.glob("vektor_export.uebernommen-*"))
        pruefe(export_weg and len(umbenannt) == 1, f"Export umbenannt: {umbenannt}")
        pruefe("Migration 007 angewandt (angelegt)" in log, "Migration 007 legt die Tabelle an")
        pruefe("Vektor-Export: 'movies__bge_m3' mit 1201 Vektoren (1024 Dimensionen, Abstand cosine) uebernommen" in log,
               "Log: movies__bge_m3 uebernommen")
        pruefe("2407 Vektoren aus dem Chroma-Export uebernommen" in log, "Log: Summe aller Sammlungen")
        pruefe("(Chroma-Index von 1.0.x) wird nicht mehr benutzt" in log and "kann geloescht werden" in log,
               "Log: Hinweis, dass data/chroma geloescht werden kann")
        pruefe("ERROR" not in log and "Traceback" not in log, "keine Fehler im Log")
        pruefe(marken() == marken_vorher == 1200, f"Marken unveraendert ({marken_vorher} -> {marken()})")
        pruefe(E._speicher.sammlungen() == ref["sammlungen"], f"Sammlungen {E._speicher.sammlungen()}")

        print("[Bitgleich uebernommen]")
        exp = daten / umbenannt[0]
        alles_gleich = True
        for name in ref["sammlungen"]:
            with np.load(exp / f"{name}.npz", allow_pickle=False) as z:
                e_ids, e_vek = list(z["ids"]), z["vektoren"]
            inhalt = json.loads((exp / f"{name}.json").read_text(encoding="utf-8"))
            roh = E._speicher.sammlung(name).rohdaten()
            gleich = ([r[0] for r in roh] == e_ids
                      and all(np.array_equal(r[1], e_vek[k]) for k, r in enumerate(roh))
                      and [r[2] for r in roh] == inhalt["metadaten"]
                      and [r[3] for r in roh] == inhalt["dokumente"])
            alles_gleich &= gleich
            pruefe(gleich, f"{name}: IDs, Vektoren, Metadaten, Dokumente wie im Export ({len(roh)})")
        pruefe(alles_gleich, "alle Sammlungen bitgleich")

        print("[Gleiche Ergebnisse wie 1.0.1]")
        neu = referenz_berechnen(E)
        pruefe(neu["status"] == ref["status"], f"einbettung_status {neu['status']}")
        pruefe(neu["skala"] == ref["skala"], f"Skala unveraendert ({neu['skala']['quelle']})")
        filme = E._stand()[1]
        zahl = {"gleich": 0, "hnsw": 0}
        neue_titel = 0
        je_k: dict = {}
        for a, n in zip(ref["suche"], neu["suche"]):
            text, k, _, media_type = a["args"]
            q = vektor(anbieter.praefix_anfrage(text, "bge-m3"), {"model": "bge-m3"})
            abst = {i: d for i, d, _ in filme.suchen(q, 10000)}
            art, mehr = _vergleich(n["r"], a["r"], abst)
            if art in zahl:
                zahl[art] += 1
                neue_titel += mehr or 0
                je = je_k.setdefault(k, [0, 0])
                je[0] += 1
                je[1] += art == "hnsw"
            else:
                pruefe(False, f"Suche {a['args']}: {art}")
        for a, n in zip(ref["aehnlich"], neu["aehnlich"]):
            with get_session() as s:
                m = s.get(Movie, a["id"])
            q = vektor(anbieter.praefix_anfrage(E.movie_to_text(m), "bge-m3"), {"model": "bge-m3"})
            abst = {i: d for i, d, _ in filme.suchen(q, 10000)}
            art, mehr = _vergleich(n["r"], a["r"], abst)
            if art in zahl:
                zahl[art] += 1
                neue_titel += mehr or 0
            else:
                pruefe(False, f"Aehnliche zu {a['id']}: {art}")
        gesamt = len(ref["suche"]) + len(ref["aehnlich"])
        pruefe(zahl["gleich"] + zahl["hnsw"] == gesamt,
               f"Suche/Aehnliche: {zahl['gleich']} von {gesamt} Listen identisch, {zahl['hnsw']} mit "
               f"HNSW-Abweichung (dort {neue_titel} naehere Titel, die Chroma uebersah)")
        for k, (n_l, n_h) in sorted(je_k.items()):
            print(f"  info  Suche k={k:2d}: {n_h}/{n_l} Listen mit HNSW-Abweichung")
        # Jede Abweichung ist von der Art "Chroma hat einen naeheren Titel
        # uebersehen" (geprueft in _vergleich); dass Chroma mit
        # erschoepfender Suche dieselben Listen liefert, zeigt test_gleichwertigkeit.
        abw = max(abs(neu["passung"][u][i] - ref["passung"][u][i]) for u in ref["passung"] for i in ref["passung"][u])
        pruefe(all(set(neu["passung"][u]) == set(ref["passung"][u]) for u in ref["passung"]) and abw < 2e-6,
               f"Passung je Titel gleich (3 Nutzer x {len(ref['passung']['1'])} Titel, groesste Abweichung {abw:.1e})")
        pruefe(neu["prozent"] == ref["prozent"], "Passung in Prozent identisch")
        pruefe(all((a[2] is None and b[2] is None) or (a[2] is not None and b[2] is not None and abs(a[2] - b[2]) < 2e-6)
                   for a, b in zip(ref["einzel"], neu["einzel"])), f"profile_movie_similarity {neu['einzel']}")

        print("[API]")
        cc = TestClient(main.app)
        cc.cookies.set(auth.COOKIE_NAME, auth.sitzung_anlegen(1))
        # Seit 1.2.0 sieht ein Konto ohne gespeicherte Sichtbarkeit nichts: Suche
        # und Aehnliche waeren leer. Hier darf Anna alles sehen (wie nach einem
        # Abgleich mit Jellyfin, der ihr alles freigibt).
        import sichtbarkeit
        sichtbarkeit.speichern(1, "movie", [film_id(i) for i in range(N_FILME)])
        sichtbarkeit.speichern(1, "series", [serien_id(i) for i in range(N_SERIEN)])
        r = cc.get("/search/semantic", params={"q": "Drache Abenteuer", "k": 5})
        pruefe(r.status_code == 200 and len(r.json()["results"]) == 5, f"/search/semantic {r.status_code}")
        r = cc.get(f"/movies/{film_id(1)}/similar")
        pruefe(r.status_code == 200 and len(r.json()["similar"]) == 15, f"/movies/<id>/similar {r.status_code}")

    print("[Zweiter Start]")
    vorher = E._speicher.sammlungen()
    erg = E.beim_start()
    pruefe(erg["uebernahme"] is None and E._speicher.sammlungen() == vorher, "nichts erneut uebernommen")
    pruefe(ordner_hash(daten / "chroma") == chroma_vorher, "data/chroma auch nach dem Start unveraendert")
    pruefe(not (daten / "vektor_export").exists(), "kein neuer Export-Ordner")

    print("[Kaputte Exporte]")
    exp = daten / umbenannt[0]
    probe = ordner / "probe"
    sp = vektorspeicher.Vektorspeicher(ordner / "probe.db")
    shutil.copytree(exp, probe / "vektor_export")
    with open(probe / "vektor_export" / "movies__bge_m3.npz", "r+b") as f:
        f.seek(-40, 2)
        f.write(b"\x00" * 8)
    erg = vektorspeicher.export_uebernehmen(sp, probe / "vektor_export")
    pruefe(any("movies__bge_m3: Pruefsumme" in x for x in erg["fehler"]) and erg["umbenannt_in"] is None
           and (probe / "vektor_export").is_dir() and sp.sammlung("movies__bge_m3").anzahl() == 0,
           f"falsche Pruefsumme: Sammlung abgewiesen, Ordner bleibt ({erg['fehler']})")
    pruefe(sp.sammlung("movies").anzahl() == 1200, "die heilen Sammlungen desselben Exports sind trotzdem da")
    erg = vektorspeicher.export_uebernehmen(sp, probe / "vektor_export")
    pruefe(sp.sammlung("movies").anzahl() == 1200 and erg["sammlungen"]["movies"]["uebernommen"] == 0,
           "erneuter Versuch legt nichts doppelt an")
    (probe / "vektor_export" / "export.json").unlink()
    erg = vektorspeicher.export_uebernehmen(sp, probe / "vektor_export")
    pruefe(erg["fehler"] and "export.json fehlt" in erg["fehler"][0] and (probe / "vektor_export").is_dir(),
           "ohne export.json (abgebrochener Export): nicht uebernommen")
    pruefe(vektorspeicher.export_uebernehmen(sp, probe / "gibt-es-nicht") is None, "ohne Ordner: None")
    # Gefuellte Sammlung: nur Fehlendes ergaenzen, Vorhandenes bleibt.
    sp2 = vektorspeicher.Vektorspeicher(ordner / "probe2.db")
    ziel = sp2.sammlung("movies__bge_m3")
    eigen = np.ones(1024, dtype=np.float32)
    ziel.schreiben(film_id(0), eigen, {"type": "movie", "name": "neuer"})
    shutil.copytree(exp, probe / "zwei" / "vektor_export")
    erg = vektorspeicher.export_uebernehmen(sp2, probe / "zwei" / "vektor_export", stempel="2026-10-13_120000")
    pruefe(erg["sammlungen"]["movies__bge_m3"]["uebernommen"] == 1200 and ziel.anzahl() == 1201
           and np.array_equal(ziel.rohdaten()[0][1], eigen) and ziel.metadaten()[film_id(0)]["name"] == "neuer",
           "gefuellte Sammlung: 1200 fehlende ergaenzt, der vorhandene (neuere) Vektor bleibt")
    pruefe((probe / "zwei" / "vektor_export.uebernommen-2026-10-13_120000").is_dir(), "umbenannt mit Datum")
    # Falsche Dimension in eine gefuellte Sammlung
    sp3 = vektorspeicher.Vektorspeicher(ordner / "probe3.db")
    sp3.sammlung("movies").schreiben("x", np.ones(1024, dtype=np.float32))
    shutil.copytree(exp, probe / "drei" / "vektor_export")
    erg = vektorspeicher.export_uebernehmen(sp3, probe / "drei" / "vektor_export")
    pruefe(any(x.startswith("movies: ") and "Dimension" in x for x in erg["fehler"]) and sp3.sammlung("movies").anzahl() == 1,
           "Dimension passt nicht zum Bestand: abgewiesen")

    print(f"{len(fehler)} Fehler (neu)")
    return 1 if fehler else 0


# ---------------------------------------------------------------------------
# Ablauf
# ---------------------------------------------------------------------------
def voraussetzungen() -> str:
    """Was der Test braucht, damit die Phasen 1 und 2 laufen: chromadb (der alte
    Vektorspeicher von 1.0.x steckt nicht in backend/requirements.txt, nur in
    einer eigenen Umgebung) und den Quelltext von 1.0.1 aus der Git-Historie des
    Entwicklungs-Repositorys (in einer frischen Kopie des Repositorys, etwa in
    der CI, gibt es den Commit nicht). Leer = alles da, sonst der Grund."""
    import importlib.util
    if importlib.util.find_spec("chromadb") is None:
        return "chromadb ist nicht installiert"
    try:
        subprocess.run(["git", "-C", str(REPO), "cat-file", "-e", f"{ALT_COMMIT}^{{commit}}"],
                       capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return f"Commit {ALT_COMMIT} (Stand 1.0.1) ist in diesem Repository nicht vorhanden"
    return ""


def main_ablauf() -> int:
    grund = voraussetzungen()
    if grund:
        # Umgebung, kein Fehler: Der Test baut mit 1.0.1 einen echten Chroma-
        # Bestand auf und prueft, dass 1.1.0 ihn bitgleich uebernimmt. Ohne die
        # alte Version laesst sich dieser Weg nicht nachstellen.
        print(f"  info  uebersprungen: {grund}")
        return 0
    ordner = Path(tempfile.mkdtemp(prefix="cinematekai-export-"))
    py = sys.executable
    umg = {**os.environ, "PYTHONIOENCODING": "utf-8", "ANONYMIZED_TELEMETRY": "False"}
    try:
        (ordner / "alt").mkdir()
        tar = subprocess.run(["git", "-C", str(REPO), "archive", ALT_COMMIT, "backend"], capture_output=True, check=True)
        subprocess.run(["tar", "-x", "-C", str(ordner / "alt")], input=tar.stdout, check=True)

        print("=== Phase 1: 1.0.1 bettet ein ===", flush=True)
        p = subprocess.run([py, __file__, "alt", str(ordner)], env=umg, capture_output=True, text=True, encoding="utf-8")
        print("\n".join(z for z in p.stdout.splitlines() if "telemetry" not in z))
        if p.returncode:
            print(p.stderr[-3000:])
        pruefe(p.returncode == 0, "Phase 1 ohne Fehler")
        if p.returncode:
            return 1

        print("=== Phase 2: Export ===", flush=True)
        daten = ordner / "data"
        halter = subprocess.Popen([py, __file__, "halten", str(ordner)], env=umg,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t0 = time.time()
        while not (ordner / "haelt").exists() and time.time() - t0 < 60:
            time.sleep(0.1)
        pruefe((ordner / "haelt").exists(), "zweiter Prozess haelt Chroma offen (wie das laufende Backend)")
        vorher = ordner_hash(daten / "chroma")
        with open(EXPORT_SKRIPT, "rb") as stdin:
            p = subprocess.run([py, "-", str(daten)], stdin=stdin, env=umg, capture_output=True,
                               text=True, encoding="utf-8", cwd=str(ordner))
        nachher = ordner_hash(daten / "chroma")
        ausgabe = "\n".join(z for z in p.stdout.splitlines() if "telemetry" not in z)
        print(ausgabe)
        if p.returncode:
            print(p.stderr[-3000:])
        pruefe(p.returncode == 0, f"Export: Exit-Code {p.returncode}")
        pruefe(vorher == nachher, f"data/chroma bitgleich ({len(vorher)} Dateien)")
        pruefe("zusammen 2407 Vektoren in 4 Sammlungen" in ausgabe, "Zusammenfassung nennt alle Vektoren")
        exp = daten / "vektor_export"
        inhalt = json.loads((exp / "export.json").read_text(encoding="utf-8"))
        namen = {s["name"]: (s["anzahl"], s["dimension"], s["modell"], s["space"]) for s in inhalt["sammlungen"]}
        pruefe(namen == {"movies": (1200, 768, "nomic-embed-text", "cosine"),
                         "user_profiles": (3, 768, "nomic-embed-text", "cosine"),
                         "movies__bge_m3": (1201, 1024, "bge_m3", "cosine"),
                         "user_profiles__bge_m3": (3, 1024, "bge_m3", "cosine")}, f"export.json: {namen}")
        pruefe(all(hashlib.sha256((exp / s["vektoren"]).read_bytes()).hexdigest() == s["sha256_vektoren"]
                   for s in inhalt["sammlungen"]), "Pruefsummen stimmen")
        reste = [p.name for p in daten.iterdir() if p.name.startswith(".")]
        pruefe(not reste, f"keine Reste (Kopie, Zwischenstand) im Datenordner {reste}")
        # Zweiter Export: der erste wird beiseitegelegt, nicht geloescht.
        with open(EXPORT_SKRIPT, "rb") as stdin:
            p2 = subprocess.run([py, "-", str(daten)], stdin=stdin, env=umg, capture_output=True,
                                text=True, encoding="utf-8")
        vorher_ordner = sorted(daten.glob("vektor_export.vorher-*"))
        pruefe(p2.returncode == 0 and len(vorher_ordner) == 1 and (vorher_ordner[0] / "export.json").is_file(),
               f"zweiter Export legt den ersten beiseite ({[x.name for x in vorher_ordner]})")
        shutil.rmtree(vorher_ordner[0])
        (ordner / "stopp").write_text("1", encoding="utf-8")
        halter.wait(timeout=60)
        # Ohne Chroma-Index: Exit 2
        leer = ordner / "leer"
        leer.mkdir()
        with open(EXPORT_SKRIPT, "rb") as stdin:
            p3 = subprocess.run([py, "-", str(leer)], stdin=stdin, env=umg, capture_output=True, text=True, encoding="utf-8")
        pruefe(p3.returncode == 2 and "Kein Chroma-Index" in p3.stdout and not any(leer.iterdir()),
               "ohne Chroma-Index: Exit 2, nichts angelegt")

        print("=== Phase 3: 1.1.0 startet ===", flush=True)
        p = subprocess.run([py, __file__, "neu", str(ordner)], env=umg, capture_output=True, text=True, encoding="utf-8")
        print(p.stdout)
        if p.returncode:
            print(p.stderr[-5000:])
        pruefe(p.returncode == 0, "Phase 3 ohne Fehler")
    finally:
        shutil.rmtree(ordner, ignore_errors=True)
    print(f"\n{len(fehler)} Fehler")
    return 1 if fehler else 0


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "alt":
        sys.exit(phase_alt(Path(sys.argv[2])))
    if len(sys.argv) >= 3 and sys.argv[1] == "halten":
        sys.exit(phase_halten(Path(sys.argv[2])))
    if len(sys.argv) >= 3 and sys.argv[1] == "neu":
        sys.exit(phase_neu(Path(sys.argv[2])))
    sys.exit(main_ablauf())
