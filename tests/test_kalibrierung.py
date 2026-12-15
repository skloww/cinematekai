"""Test der Kalibrierungsrechnung aus embeddings.py — ohne Chroma, ohne Datenbank.

Zieht nur die reine Rechnung (skala_berechnen und ihre Rundungshelfer) per
ast aus der Quelldatei und fuehrt sie in einem eigenen Namensraum aus. So
braucht der Test weder chromadb noch settings/database.

Erwartung laut Spezifikation (bge-m3):
  Passung  Mediane 0.412/0.395/0.387, Bestwerte 0.717/0.760/0.749 -> 0.377/0.697
  Stimmung Probezahlen aus skalen.json                             -> 0.449/0.439/0.540
"""
import sys
import os
import ast
import json
import math
from pathlib import Path

import numpy as np

QUELLE = (Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[1] / "backend") / "embeddings.py")
SKALEN = Path(__file__).with_name("skalen.json")

NAMEN = {"_abrunden", "_aufrunden", "skala_berechnen", "_PLAUSIBEL_ABSTAND"}


def rechnung_laden() -> dict:
    """Seit der Sprachumstellung haengt skala_berechnen an Meldungsklassen und
    texte.py. Statt Teile per ast auszuschneiden, wird das echte Modul geladen
    (venv311 hat chromadb; CINEMATEKAI_DATA zeigt auf einen Wegwerf-Ordner)."""
    import os, sys, tempfile
    os.environ.setdefault("CINEMATEKAI_DATA", tempfile.mkdtemp(prefix="kalib-"))
    os.environ.setdefault("CINEMATEKAI_CONFIG", os.path.join(os.environ["CINEMATEKAI_DATA"], "x.yaml"))
    sys.path.insert(0, str(QUELLE.parent))
    import embeddings
    fehlt = {n for n in NAMEN if not hasattr(embeddings, n)}
    assert not fehlt, f"fehlt in embeddings.py: {fehlt}"
    return vars(embeddings)


def skalen_lesen() -> dict:
    text = SKALEN.read_text(encoding="utf-8")
    return json.loads(text[text.index("{"):])


def main() -> None:
    ns = rechnung_laden()
    skala_berechnen = ns["skala_berechnen"]
    proben = skalen_lesen()["bge-m3"]["sinnvoll"]
    assert len(proben) == 12, len(proben)
    p99 = [w["p99"] for w in proben.values()]
    top1 = [w["top1"] for w in proben.values()]

    s = skala_berechnen([0.412, 0.395, 0.387], [0.717, 0.760, 0.749], p99, top1)
    print("bge-m3:", s)
    erwartet = {"match_floor": 0.377, "match_ceil": 0.697,
                "mood_min": 0.449, "mood_floor": 0.439, "mood_ceil": 0.540}
    for k, v in erwartet.items():
        assert s[k] == v, f"{k}: {s[k]!r} statt {v!r}"
        # Drei Stellen heisst auch: keine Gleitkomma-Reste wie 0.37700000000000006.
        assert repr(s[k]) == repr(round(v, 3)), f"{k}: {s[k]!r} nicht sauber gerundet"

    # Zur Einordnung: kaufmaennisch gerundet waeren es 0.45 und 0.539.
    print("  Rohwerte: Mittel p99 = %.6f, 90. Perzentil top1 = %.6f"
          % (float(np.mean(p99)), float(np.percentile(top1, 90))))

    # Plausibilitaet: Obergrenze muss mehr als 0.03 ueber der Untergrenze liegen.
    try:
        skala_berechnen([0.50], [0.53], p99, top1)
    except ValueError as e:
        assert "unplausibel" in str(e), e
        print("  unplausible Passung abgelehnt:", e)
    else:
        raise AssertionError("unplausible Passung nicht abgelehnt")
    try:
        skala_berechnen([0.40], [0.80], [0.50] * 12, [0.52] * 12)
    except ValueError as e:
        assert "Stimmung" in str(e), e
        print("  unplausible Stimmung abgelehnt:", e)
    else:
        raise AssertionError("unplausible Stimmung nicht abgelehnt")

    # Ohne Profil -> die Meldung aus der Spezifikation.
    try:
        skala_berechnen([], [], p99, top1)
    except ValueError as e:
        assert str(e).startswith("Noch kein Nutzerprofil eingebettet"), e
    else:
        raise AssertionError("fehlendes Profil nicht gemeldet")

    # Nur zur Information: dieselbe Regel auf die nomic-Zahlen (dort sind die
    # Profilwerte nur ueber Filme+Serien gemessen, also nicht vergleichbar).
    nomic = skalen_lesen()["nomic-embed-text"]
    n_prof = nomic["profile"].values()
    print("nomic (nur Info):", skala_berechnen(
        [p["median"] for p in n_prof], [p["max"] for p in n_prof],
        [w["p99"] for w in nomic["sinnvoll"].values()],
        [w["top1"] for w in nomic["sinnvoll"].values()]))
    print("OK")


if __name__ == "__main__":
    main()
