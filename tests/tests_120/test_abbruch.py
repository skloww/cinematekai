"""Bricht ein Browser eine gestreamte Antwort ab, hoert das Backend auf zu senden.

Hintergrund (Pruefung nach dem Update auf Starlette 1.x, 11/2026): Starlette
hoert bei ASGI-Spec 2.4 nicht mehr selbst auf http.disconnect, sondern
verlaesst sich darauf, dass ``send`` nach einem Abbruch einen OSError wirft.
uvicorn 0.32 meldete Spec 2.4, warf aber nicht - abgebrochene Chat-Stroeme
liefen bis zu 600 s weiter, ein abgebrochener Trailer wurde bis zum Ende von
der Platte gelesen. uvicorn 0.54 meldet wieder Spec 2.3; dann lauscht
Starlette selbst auf den Abbruch.

Geprueft mit dem ECHTEN uvicorn aus der Umgebung und dem echten Verteiler
(server.py) vor einer kleinen App - ohne das ganze Backend:
  * StreamingResponse (wie der Chat per SSE): Generator stoppt kurz nach dem Abbruch
  * FileResponse ueber den Verteiler (wie statische Dateien): Server bleibt gesund
"""
import os
import socket
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[2] / "backend")
ordner = Path(tempfile.mkdtemp(prefix="cinematekai-abbruch-"))
static = ordner / "static"
static.mkdir()
(static / "index.html").write_text("<html>ok</html>", encoding="utf-8")
(static / "gross.bin").write_bytes(b"\x01" * (8 * 1024 * 1024))
os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")
os.environ["CINEMATEKAI_STATIC"] = str(static)
os.environ["CINEMATEKAI_CONFIG"] = str(ordner / "gibt-es-nicht.yaml")

from starlette.applications import Starlette  # noqa: E402
from starlette.responses import StreamingResponse, PlainTextResponse  # noqa: E402
from starlette.routing import Route  # noqa: E402

fehler = []
schritte = {"n": 0, "ende": False}


def pruefe(ok, text):
    print(("  ok    " if ok else "  FEHLER ") + text, flush=True)
    if not ok:
        fehler.append(text)


def strom(request):
    def gen():
        try:
            for i in range(200):
                schritte["n"] = i + 1
                yield (f"data: {i}\n\n" + "x" * 2048).encode()
                time.sleep(0.05)
        finally:
            schritte["ende"] = True
    return StreamingResponse(gen(), media_type="text/event-stream")


def gesund(request):
    return PlainTextResponse("ok")


mini = Starlette(routes=[Route("/strom", strom), Route("/health", gesund)])

# Der echte Verteiler (server.py) vor der kleinen App statt vor main.app.
fake_main = types.ModuleType("main")
fake_main.app = mini
sys.modules["main"] = fake_main
sys.path.insert(0, str(BACKEND))
import server  # noqa: E402
import uvicorn  # noqa: E402

print(f"uvicorn {uvicorn.__version__}")
with socket.socket() as frei:
    frei.bind(("127.0.0.1", 0))
    PORT = frei.getsockname()[1]
cfg = uvicorn.Config(server.app, host="127.0.0.1", port=PORT, log_level="warning", lifespan="off")
srv = uvicorn.Server(cfg)
faden = threading.Thread(target=srv.run, daemon=True)
faden.start()
for _ in range(100):
    if srv.started:
        break
    time.sleep(0.05)
pruefe(srv.started, "uvicorn laeuft")


def anfragen(pfad):
    s = socket.create_connection(("127.0.0.1", PORT), timeout=5)
    s.sendall(f"GET {pfad} HTTP/1.1\r\nHost: 127.0.0.1\r\nRange: bytes=0-\r\n\r\n".encode())
    return s


print("[gestreamte Antwort, Abbruch nach dem ersten Stueck]")
s = anfragen("/api/strom")
erstes = s.recv(4096)
pruefe(b"200" in erstes.split(b"\r\n", 1)[0], "Strom beginnt (200)")
s.close()
time.sleep(1.5)
n_nach = schritte["n"]
time.sleep(1.0)
# Dass der Strom aufhoert (n bleibt stehen), prueft die Zeile unten hart. Das
# finally des Generators laeuft dagegen erst, wenn CPythons zyklische
# Speicherbereinigung den von Starlette umhuellten Generator einsammelt - also
# nicht zu einer bestimmten Zeit. Deshalb vor der Pruefung einmal aufraeumen.
import gc  # noqa: E402
gc.collect()
time.sleep(0.3)
pruefe(schritte["ende"] and n_nach < 60 and schritte["n"] == n_nach,
       f"Generator stoppt nach dem Abbruch ({n_nach} von 200 Schritten, beendet: {schritte['ende']})")

print("[Datei ueber den Verteiler, Abbruch nach dem ersten Stueck]")
s = anfragen("/gross.bin")
erstes = s.recv(4096)
pruefe(erstes.split(b"\r\n", 1)[0].split(b" ")[1] in (b"200", b"206"), f"Datei beginnt ({erstes.split(b' ')[1]!r})")
s.close()
time.sleep(0.5)
s = anfragen("/api/health")
# Kopf und Inhalt koennen in zwei Paketen kommen (24.11.2026: Kopf allein im
# ersten recv) - bis zum Inhalt lesen statt einmal.
antwort = b""
ende = time.time() + 5
while time.time() < ende and not antwort.endswith(b"ok"):
    try:
        stueck = s.recv(4096)
    except socket.timeout:
        break
    if not stueck:
        break
    antwort += stueck
s.close()
pruefe(b"200" in antwort.split(b"\r\n", 1)[0] and antwort.endswith(b"ok"), "Server antwortet danach normal")

print("[Dateien der Oberflaeche mit Range-Kopf: immer die ganze Datei]")
inhalt = (static / "index.html").read_bytes()


def ganz_holen(pfad, kopf):
    s = socket.create_connection(("127.0.0.1", PORT), timeout=5)
    s.sendall(f"GET {pfad} HTTP/1.1\r\nHost: 127.0.0.1\r\nRange: {kopf}\r\nConnection: close\r\n\r\n".encode())
    daten = b""
    while True:
        stueck = s.recv(65536)
        if not stueck:
            break
        daten += stueck
    s.close()
    kopf_teil, _, rumpf = daten.partition(b"\r\n\r\n")
    letzte_koepfe[0] = kopf_teil.lower()
    return kopf_teil.split(b"\r\n", 1)[0].split(b" ")[1], rumpf


letzte_koepfe = [b""]


# Wie bis Starlette 0.38.6: 400 bzw. 206/multipart gab es fuer diese Dateien nie.
for pfad in ("/index.html", "/film/123"):          # Datei und SPA-Rueckfall
    for kopf in ("items=0-3", "bytes=abc", "bytes=5", "bytes=500-100", "bytes=0-3", "bytes=0-1,5-6"):
        status, rumpf = ganz_holen(pfad, kopf)
        pruefe(status == b"200" and rumpf == inhalt, f"{pfad} mit Range {kopf!r}: {status.decode()}, {len(rumpf)} Bytes")
pruefe(b"accept-ranges: none" in letzte_koepfe[0], "und sagt das auch (Accept-Ranges: none)")

srv.should_exit = True
faden.join(timeout=10)
print(f"\n{len(fehler)} Fehler")
sys.exit(1 if fehler else 0)
