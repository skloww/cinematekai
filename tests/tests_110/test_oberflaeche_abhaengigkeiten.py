"""Test der Build-Werkzeuge der Oberflaeche (1.1.0) - nur Dateien, kein Netz, kein npm.

Aufruf (beliebiges Python ab 3.11):
    python test_oberflaeche_abhaengigkeiten.py

Prueft frontend/package.json und frontend/package-lock.json gegen die
Dependabot-/OSV-Warnungen vom 13.10.2026 und den gebauten Stand in
frontend/build (falls vorhanden):

  * Version in package.json und in beiden Versionsfeldern des Lockfiles gleich
    config.VERSION (aus backend/config.py gelesen, ohne das Backend zu laden),
    Lockfile passt zu package.json
  * keine Paketversion aus den bekannten Warnungen mehr im Lockfile - auch nicht
    verschachtelt (vite, esbuild, source-map-js, cookie)
  * cookie-Override vorhanden, solange SvelteKit 2 die alte cookie-Version will
  * Node 22 (Docker-Stufe node:22-alpine) erfuellt alle engines-Felder der
    Pflichtpakete
  * Plattform-Programme fuer Linux/musl x64 (esbuild, rollup) stehen im
    Lockfile, sonst scheitert "npm ci" im Docker-Bau
  * Build-Ordner: index.html, _app/version.json, _app/immutable/{entry,nodes,
    chunks,assets} und alle Dateien aus static/ byte-gleich
Ein eigener Datenordner (CINEMATEKAI_DATA) wird nur der Einheitlichkeit halber
gesetzt; das Backend wird nicht geladen.
"""
import ast
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

FRONTEND = Path(os.environ.get("CINEMATEKAI_TEST_FRONTEND") or Path(__file__).resolve().parents[2] / "frontend")
BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or FRONTEND.parent / "backend")
ordner = Path(tempfile.mkdtemp(prefix="cinematekai-oberflaeche-"))
os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")

fehler: list[str] = []


def pruefe(ok, text):
    print(("  ok    " if ok else "  FEHLER ") + text)
    if not ok:
        fehler.append(text)


def ver(text):
    """'6.4.4' -> (6, 4, 4); Vorabversionen ('1.0.0-next.29') zaehlen wie ihr
    Kern, das reicht fuer die Mindestversions-Vergleiche hier."""
    teile = re.match(r"^\s*v?(\d+)(?:\.(\d+))?(?:\.(\d+))?", text)
    return tuple(int(x or 0) for x in teile.groups())


def erfuellt(version, bereich):
    """Kleiner semver-Bereichspruefer fuer die Formen, die in engines-Feldern
    vorkommen (||, ^, ~, >=, >, <=, <, =, *, mehrere Bedingungen mit
    Leerzeichen). Bewusst ohne npm/Node, damit der Test auch ohne
    node_modules laeuft."""
    v = ver(version)
    for teil in bereich.split("||"):
        # ">= 0.6" -> ">=0.6": npm erlaubt das Leerzeichen nach dem Operator.
        bed = re.sub(r"(>=|<=|>|<|=|\^|~)\s+", r"\1", teil.strip()).split()
        ok = True
        for b in bed or ["*"]:
            if b in ("*", "x"):
                continue
            op, rest = re.match(r"^(>=|<=|>|<|=|\^|~)?(.*)$", b).groups()
            ziel = ver(rest)
            stellen = len(rest.split("."))
            if op == ">=":
                ok &= v >= ziel
            elif op == ">":
                ok &= v > ziel
            elif op == "<=":
                ok &= v <= ziel
            elif op == "<":
                ok &= v < ziel
            elif op == "~":
                ok &= v >= ziel and v[:min(stellen, 2)] == ziel[:min(stellen, 2)]
            elif op == "^":
                # ^0.x haelt die Minor-Stelle fest, sonst die Major-Stelle.
                ok &= v >= ziel and (v[:2] == ziel[:2] if ziel[0] == 0 else v[0] == ziel[0])
            else:
                ok &= v[:stellen] == ziel[:stellen]
        if ok:
            return True
    return False


pkg = json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))
lock = json.loads((FRONTEND / "package-lock.json").read_text(encoding="utf-8"))
pakete = lock["packages"]


def eintraege(name):
    """Alle Lockfile-Eintraege eines Pakets, auch verschachtelte Kopien
    (node_modules/a/node_modules/name)."""
    return {k: v for k, v in pakete.items() if k.endswith("node_modules/" + name)}


def app_version():
    """VERSION aus backend/config.py, per ast gelesen: das Backend (und damit
    seine Abhaengigkeiten) wird fuer diesen Test nicht geladen."""
    baum = ast.parse((BACKEND / "config.py").read_text(encoding="utf-8"))
    for knoten in baum.body:
        if (isinstance(knoten, ast.Assign) and len(knoten.targets) == 1
                and isinstance(knoten.targets[0], ast.Name) and knoten.targets[0].id == "VERSION"
                and isinstance(knoten.value, ast.Constant) and isinstance(knoten.value.value, str)):
            return knoten.value.value
    return None


print("[Version und Lockfile]")
# Die Nummer steht nur in config.VERSION; package.json und das Lockfile fuehren
# sie fuer npm noch einmal. Geprueft wird die Gleichheit, nicht eine feste Zahl.
version = app_version()
pruefe(version is not None and re.fullmatch(r"\d+\.\d+\.\d+", version) is not None,
       f"config.VERSION in backend/config.py = {version}")
pruefe(pkg.get("version") == version, f"package.json version = {pkg.get('version')} (config.VERSION {version})")
pruefe(lock.get("version") == version, f"Lockfile version = {lock.get('version')} (config.VERSION {version})")
wurzel = pakete.get("", {})
pruefe(wurzel.get("version") == version, f"Lockfile-Wurzel version = {wurzel.get('version')} (config.VERSION {version})")
pruefe(wurzel.get("devDependencies") == pkg.get("devDependencies"),
       "Lockfile-Wurzel hat dieselben devDependencies wie package.json (npm ci wuerde sonst abbrechen)")
pruefe(lock.get("lockfileVersion") == 3, f"lockfileVersion = {lock.get('lockfileVersion')}")
for name in pkg["devDependencies"]:
    e = pakete.get("node_modules/" + name)
    pruefe(e is not None and erfuellt(e["version"], pkg["devDependencies"][name]),
           f"{name} {e and e['version']} erfuellt {pkg['devDependencies'][name]}")

print("[Bekannte Warnungen geschlossen]")
# Stand OSV-Abgleich 13.10.2026: Paket -> (behoben ab, Hinweise). Gilt fuer
# jede Kopie im Baum, weil Dependabot auch verschachtelte Versionen meldet.
behoben_ab = {
    "vite": ("6.4.3", "GHSA-4w7w-66w2-5vf9, GHSA-fx2h-pf6j-xcff, GHSA-v6wh-96g9-6wx3"),
    "esbuild": ("0.25.0", "GHSA-67mh-4wv8-2f99"),
    "source-map-js": ("1.2.2", "GHSA-68fv-2mgg-jv7q"),
    "cookie": ("0.7.0", "GHSA-pxg6-pf52-xh8x"),
    "launch-editor": ("2.14.1", "GHSA-v6wh-96g9-6wx3"),
}
for name, (ab, ids) in behoben_ab.items():
    gefunden = eintraege(name)
    alt = {k: v["version"] for k, v in gefunden.items() if ver(v["version"]) < ver(ab)}
    pruefe(not alt, f"{name}: keine Version unter {ab} ({ids}) - gefunden: "
           + (", ".join(f"{k}={v['version']}" for k, v in gefunden.items())
              # launch-editor steckt seit vite 6 gebuendelt in vite selbst.
              or "nicht eigenstaendig im Baum"))

print("[cookie-Override]")
kit = pakete["node_modules/@sveltejs/kit"]
kit_will = kit.get("dependencies", {}).get("cookie", "")
if ver(kit["version"])[0] == 2:
    ueber = pkg.get("overrides", {}).get("@sveltejs/kit", {}).get("cookie")
    pruefe(ueber is not None and ver(ueber.lstrip("^~")) >= (0, 7, 0),
           f"SvelteKit {kit['version']} will cookie {kit_will}, Override = {ueber}")
    pruefe(ueber is not None and ver(ueber.lstrip("^~"))[0] == 0,
           "Override bleibt bei cookie 0.x (1.x/2.x haben eine andere API)")
    pruefe("//" in pkg and "cookie" in pkg["//"], "Begruendung des Overrides steht in package.json")
else:
    pruefe(not erfuellt("0.6.0", kit_will), f"SvelteKit {kit['version']} bringt selbst cookie {kit_will}")

print("[Node 22 fuer den Docker-Bau]")
for knoten in ("22.0.0", "22.12.0"):
    zu_neu = [f"{k} ({v['engines']['node']})" for k, v in pakete.items()
              if k and not v.get("optional") and v.get("engines", {}).get("node")
              and not erfuellt(knoten, v["engines"]["node"])]
    pruefe(not zu_neu, f"Node {knoten} erfuellt alle engines der Pflichtpakete" + (": " + ", ".join(zu_neu) if zu_neu else ""))
pruefe(erfuellt("22.0.0", "^18.0.0 || ^20.0.0 || >=22") and not erfuellt("21.7.0", "^18.0.0 || ^20.0.0 || >=22"),
       "Bereichspruefer selbst: Gegenprobe mit Node 21")

print("[Plattform-Programme fuer node:22-alpine]")
for prog, haupt in (("@esbuild/linux-x64", "esbuild"), ("@rollup/rollup-linux-x64-musl", "rollup")):
    e = pakete.get("node_modules/" + prog)
    h = pakete.get("node_modules/" + haupt)
    pruefe(e is not None and h is not None and e["version"] == h["version"],
           f"{prog} {e and e['version']} passt zu {haupt} {h and h['version']}")

print("[Build-Ordner]")
build = FRONTEND / "build"
if not (build / "index.html").exists():
    print("  (kein frontend/build - vorher 'npm run build' ausfuehren; Teil uebersprungen)")
else:
    html = (build / "index.html").read_text(encoding="utf-8")
    pruefe("/_app/immutable/entry/start." in html and "/_app/immutable/entry/app." in html,
           "index.html startet entry/start und entry/app")
    pruefe(json.loads((build / "_app" / "version.json").read_text(encoding="utf-8")).get("version", "").isdigit(),
           "_app/version.json vorhanden")
    for teil in ("entry", "nodes", "chunks", "assets"):
        pruefe(any((build / "_app" / "immutable" / teil).glob("*")), f"_app/immutable/{teil} nicht leer")
    statisch = FRONTEND / "static"
    abweichend = [str(d.relative_to(statisch)) for d in statisch.rglob("*") if d.is_file()
                  and (not (build / d.relative_to(statisch)).is_file()
                       or (build / d.relative_to(statisch)).read_bytes() != d.read_bytes())]
    pruefe(not abweichend, "alle Dateien aus static/ byte-gleich im Build" + (": " + ", ".join(abweichend) if abweichend else ""))

print(f"\n{len(fehler)} Fehler")
shutil.rmtree(ordner, ignore_errors=True)
sys.exit(1 if fehler else 0)
