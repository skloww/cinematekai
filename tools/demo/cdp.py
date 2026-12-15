"""Kleiner Helfer fuer Microsoft Edge (oder Chrome) im Headless-Modus ueber das
DevTools-Protokoll. Nur fuer die Demo: Poster rendern und Screenshots machen.

Braucht das Paket ``websocket-client``. Der Browser laeuft mit einem
Wegwerf-Profil und ohne Erweiterungen; Seiten kommen nur von 127.0.0.1 oder
aus lokalen Dateien.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

KANDIDATEN = [
    os.environ.get("CINEMATEKAI_DEMO_BROWSER", ""),
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]


def browser_pfad() -> str:
    for p in KANDIDATEN:
        if p and Path(p).exists():
            return p
    for name in ("msedge", "chromium", "chromium-browser", "google-chrome", "chrome"):
        if shutil.which(name):
            return shutil.which(name)
    raise SystemExit("Kein Edge/Chrome gefunden - Pfad in CINEMATEKAI_DEMO_BROWSER setzen.")


class Browser:
    def __init__(self, port: int = 9341):
        import websocket  # websocket-client
        self.profil = tempfile.mkdtemp(prefix="cinematekai-demo-browser-")
        self.prozess = subprocess.Popen(
            [browser_pfad(), "--headless=new", f"--remote-debugging-port={port}",
             f"--user-data-dir={self.profil}", "--no-first-run", "--disable-extensions",
             "--hide-scrollbars", "--force-color-profile=srgb", "--disable-background-networking",
             "--disable-component-update", "--disable-sync", "--no-default-browser-check",
             "--allow-file-access-from-files", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        seite = None
        for _ in range(100):
            try:
                ziele = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2))
                seite = next(z for z in ziele if z.get("type") == "page")
                break
            except Exception:
                time.sleep(0.2)
        if not seite:
            self.schliessen()
            raise SystemExit("Browser antwortet nicht auf dem DevTools-Port.")
        self.ws = websocket.create_connection(seite["webSocketDebuggerUrl"], timeout=60,
                                              suppress_origin=True)
        self._nr = 0
        self.cdp("Page.enable")
        self.cdp("Runtime.enable")

    def cdp(self, methode: str, **params):
        self._nr += 1
        nr = self._nr
        self.ws.send(json.dumps({"id": nr, "method": methode, "params": params}))
        while True:
            antwort = json.loads(self.ws.recv())
            if antwort.get("id") == nr:
                if "error" in antwort:
                    raise RuntimeError(f"{methode}: {antwort['error']}")
                return antwort.get("result", {})

    def js(self, ausdruck: str):
        r = self.cdp("Runtime.evaluate", expression=ausdruck, awaitPromise=True, returnByValue=True)
        if r.get("exceptionDetails"):
            raise RuntimeError(f"JS-Fehler: {r['exceptionDetails'].get('text')} in {ausdruck[:80]}")
        return r.get("result", {}).get("value")

    def warte_auf(self, bedingung: str, sekunden: float = 15) -> bool:
        ende = time.time() + sekunden
        while time.time() < ende:
            try:
                if self.js(bedingung):
                    return True
            except RuntimeError:
                pass
            time.sleep(0.2)
        return False

    def groesse(self, breite: int, hoehe: int, mobil: bool = False, faktor: float = 1):
        self.cdp("Emulation.setDeviceMetricsOverride", width=breite, height=hoehe,
                 deviceScaleFactor=faktor, mobile=mobil)

    def gehe(self, url: str, warten: float = 0.8):
        self.cdp("Page.navigate", url=url)
        self.warte_auf("document.readyState === 'complete'")
        time.sleep(warten)

    def bild(self, ziel: Path, clip: dict | None = None, ganz: bool = False) -> None:
        # Format nach der Endung: .webp (Qualitaet 88, fuer die READMEs) oder .png
        params = {"format": "webp", "quality": 88} if ziel.suffix == ".webp" else {"format": "png"}
        if clip:
            params["clip"] = dict(clip, scale=1)
        if ganz:
            params["captureBeyondViewport"] = True
        r = self.cdp("Page.captureScreenshot", **params)
        ziel.parent.mkdir(parents=True, exist_ok=True)
        ziel.write_bytes(base64.b64decode(r["data"]))

    def schliessen(self):
        try:
            self.ws.close()
        except Exception:
            pass
        self.prozess.terminate()
        try:
            self.prozess.wait(10)
        except Exception:
            self.prozess.kill()
        shutil.rmtree(self.profil, ignore_errors=True)
