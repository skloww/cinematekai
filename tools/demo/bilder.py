"""Screenshots fuer die READMEs aus der laufenden Demo (demo.py).

    python tools/demo/demo.py --sprache de --port 8199        # in einem Fenster
    python tools/demo/bilder.py --sprache de --url http://127.0.0.1:8199

Legt docs/screenshots/<sprache>/*.webp an, je Seite fuer den Schreibtisch
(1440 x 900) und das Telefon (390 x 844, doppelte Pixeldichte). Die Demo
muss "bereit" gemeldet haben. Zum Schluss markiert Jonas einen Film als mit
Mira gesehen - danach fragt die Oberflaeche Mira bei jedem Aufruf nach;
die Demo also danach neu starten, bevor man weiter darin klickt.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER))

from cdp import Browser  # noqa: E402
from jellyfin_nachbau import film_id  # noqa: E402

GROESSEN = {"desktop": (1440, 900, False, 1), "mobil": (390, 844, True, 2)}
FRAGE = {"de": "Würdest du mir „Die Vermessung des Nebels“ empfehlen?",
         "en": "Would you recommend Measuring the Fog?"}


class Aufnahme:
    def __init__(self, url: str, ziel: Path):
        self.url = url.rstrip("/")
        self.ziel = ziel
        self.b = Browser(port=9343)

    def als(self, name: str) -> None:
        self.b.cdp("Network.clearBrowserCookies")
        self.b.gehe(self.url + "/login", warten=0.3)
        status = self.b.js(
            "fetch('/api/auth/login', {method: 'POST', headers: {'Content-Type': 'application/json'},"
            f" body: JSON.stringify({{username: {json.dumps(name)}, password: 'demo'}})}}).then(r => r.status)")
        if status != 200:
            raise SystemExit(f"Anmeldung als {name} fehlgeschlagen: {status}")
        self.b.js("sessionStorage.clear()")

    def api(self, pfad: str, body: dict):
        return self.b.js(
            f"fetch('/api{pfad}', {{method: 'POST', headers: {{'Content-Type': 'application/json'}},"
            f" body: {json.dumps(json.dumps(body))}}}).then(async r => [r.status, await r.text()])")

    def seite(self, name: str, pfad: str, vorher: str = "", danach=None, warten: float = 2.5) -> None:
        for art, (w, h, mobil, faktor) in GROESSEN.items():
            self.b.groesse(w, h, mobil, faktor)
            if vorher:
                self.b.js(vorher)
            self.b.gehe(self.url + pfad, warten=warten)
            if danach:
                danach(self.b)
            self.b.js("window.scrollTo(0, 0)")
            time.sleep(0.4)
            self.b.bild(self.ziel / f"{name}-{art}.webp")
            print("  ", name, art, flush=True)

    def schliessen(self):
        self.b.schliessen()


def _klick_text(text: str) -> str:
    return (f"(() => {{ const b = [...document.querySelectorAll('button')]"
            f".find(x => x.textContent.trim().startsWith({json.dumps(text)})); if (b) b.click(); return !!b; }})()")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sprache", choices=("de", "en"), default="de")
    ap.add_argument("--url", default="http://127.0.0.1:8199")
    ap.add_argument("--nur", help="nur diese Bilder, z. B. chat,konto (Vorgabe: alle)")
    args = ap.parse_args()
    nur = set(args.nur.split(",")) if args.nur else None

    def soll(name: str) -> bool:
        return nur is None or name in nur
    en = args.sprache == "en"
    ziel = HIER.parent.parent / "docs" / "screenshots" / args.sprache
    a = Aufnahme(args.url, ziel)
    try:
        a.als("Mira")
        if soll("start"):
            a.seite("start", "/", warten=4)
        if soll("film"):
            a.seite("film", f"/movie/{film_id(42)}", warten=3)

        def fragen(b):
            b.js("(() => { const t = document.querySelector('textarea');"
                 " const setze = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;"
                 f" setze.call(t, {json.dumps(FRAGE[args.sprache])});"
                 " t.dispatchEvent(new Event('input', {bubbles: true})); })()")
            time.sleep(0.3)
            b.js("document.querySelector('button.senden').click()")
            b.warte_auf("!!document.querySelector('p.msg.ki') && !document.querySelector('.cursor')"
                        " && !document.querySelector('textarea').disabled", 40)
            time.sleep(1.5)

        # Chat: je Groesse eine frische Frage; vorher den Verlauf leeren
        def chat_neu(b):
            b.js("fetch('/api/chat/clear', {method: 'POST'}).then(r => r.status)")
            time.sleep(0.5)
            b.gehe(a.url + "/chat", warten=1.5)
            fragen(b)
        if soll("chat"):
            a.seite("chat", "/chat", danach=chat_neu, warten=1)

        mit = "sessionStorage.setItem('cinematekai_gemeinsam_mit', JSON.stringify([2]))"
        if soll("gemeinsam"):
            a.seite("gemeinsam", "/together", vorher=mit,
                    danach=lambda b: (b.js(_klick_text("Get picks" if en else "Vorschläge holen")), time.sleep(3)))
        if soll("konto"):
            a.seite("konto", "/konto")
        if soll("aufraeumen"):
            a.seite("aufraeumen", "/admin/aufraeumen")
        if not soll("gesehen-frage"):
            return 0

        # Zum Schluss: Jonas hat mit Mira einen Film gesehen; Mira wird gefragt.
        a.als("Jonas")
        status, text = a.api("/together/gesehen", {"movie_id": film_id(42), "mit": [1]})
        if status != 200:
            raise SystemExit(f"Gemeinsam gesehen: {status} {text[:200]}")
        a.als("Mira")
        a.seite("gesehen-frage", "/", warten=4,
                danach=lambda b: b.warte_auf("!!document.querySelector('dialog[open]')", 10))
    finally:
        a.schliessen()
    print("fertig:", ziel)
    return 0


if __name__ == "__main__":
    sys.exit(main())
