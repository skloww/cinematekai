"""Runs the whole CinematekAI test suite.

    python tests/alle_tests.py [--logs <folder>] [name ...]

Every test is a plain script that prints one line per check and exits with
0 when all of them passed. This runner starts each one in its own folder (so
the tests stay independent of each other), with a time limit, and writes its
output to <logs>/<test>.log. Names given on the command line restrict the run
to tests whose file name contains one of them.

The tests need no Jellyfin, no AI service and no internet: outside services
are replaced by stand-ins inside each test, and every test works in its own
temporary folder. Requirements: Python 3.12 with backend/requirements.txt;
tests_110/test_oberflaeche_abhaengigkeiten.py additionally reads
frontend/package-lock.json.

Exit code: 0 if every test passed, 1 otherwise.
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
ZEITLIMIT = 900  # seconds per test; a hanging test must not stop the run

# Order: quick end-to-end checks first, then the tests per release.
ORDNER = [".", "durchlauf", "b1", "tests_101", "tests_110", "tests_120", "tests_130"]


def finden(filter_):
    for name in ORDNER:
        ordner = TESTS / name
        for datei in sorted(ordner.glob("*.py")):
            if datei.name.startswith("_") or datei.name == Path(__file__).name:
                continue
            if not (datei.name.startswith("test_") or datei.name.endswith("_test.py")):
                continue
            if filter_ and not any(f in datei.name for f in filter_):
                continue
            yield datei


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--logs", default=str(TESTS / "_logs"))
    ap.add_argument("namen", nargs="*")
    args = ap.parse_args()
    logs = Path(args.logs).resolve()
    logs.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ,
               PYTHONIOENCODING="utf-8",
               PYTHONDONTWRITEBYTECODE="1",
               CINEMATEKAI_TEST_REPO=str(REPO),
               CINEMATEKAI_TEST_BACKEND=str(REPO / "backend"),
               CINEMATEKAI_TEST_FRONTEND=str(REPO / "frontend"))
    ergebnisse = []
    for datei in finden(args.namen):
        name = f"{datei.parent.name}/{datei.name}" if datei.parent != TESTS else datei.name
        log = logs / (name.replace("/", "__") + ".log")
        start = time.monotonic()
        with open(log, "w", encoding="utf-8") as aus:
            try:
                rc = subprocess.run([sys.executable, datei.name], cwd=datei.parent, env=env,
                                    stdout=aus, stderr=subprocess.STDOUT, timeout=ZEITLIMIT).returncode
            except subprocess.TimeoutExpired:
                rc = "Zeitlimit"
        dauer = time.monotonic() - start
        ok = rc == 0
        ergebnisse.append((name, ok))
        print(f"{'ok    ' if ok else 'FEHLER'} {name} ({dauer:.0f} s{'' if ok else f', exit {rc}'})", flush=True)
        if not ok:
            # The failing checks, so the CI log shows them without the artifact.
            zeilen = log.read_text(encoding="utf-8", errors="replace").splitlines()
            treffer = [z for z in zeilen if "FEHLER" in z or "FEHLT" in z or "Error" in z or "Traceback" in z]
            for z in (treffer or zeilen)[-15:]:
                print(f"         {z[:300]}")

    fehler = [n for n, ok in ergebnisse if not ok]
    print(f"\n{len(ergebnisse)} Tests, {len(ergebnisse) - len(fehler)} bestanden, {len(fehler)} fehlgeschlagen")
    if not ergebnisse:
        print("Keine Tests gefunden.")
        return 1
    return 1 if fehler else 0


if __name__ == "__main__":
    sys.exit(main())
