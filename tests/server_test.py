"""Test fuer backend/server.py (ASGI-Verteiler) ohne chromadb.

main.app wird durch eine Mini-ASGI-App ersetzt, die jeden Scope mitschreibt.
config ist das echte Modul, zeigt aber per Umgebung auf Temp-Ordner.

Aufruf:  venv-server/Scripts/python.exe server_test.py
"""
import asyncio
import json
import os
import sys
import tempfile
import types
from pathlib import Path

BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[1] / "backend")

tmp = Path(tempfile.mkdtemp(prefix="cinematekai_server_test_"))
static = tmp / "static"
(static / "_app" / "immutable").mkdir(parents=True)
(static / "index.html").write_text("<!doctype html><title>SPA</title>", encoding="utf-8")
(static / "_app" / "immutable" / "entry.abc123.js").write_text("console.log(1)", encoding="utf-8")
(static / "_app" / "version.json").write_text('{"version":"1"}', encoding="utf-8")
(static / "favicon.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
(tmp / "geheim.txt").write_text("GEHEIM-INHALT", encoding="utf-8")

os.environ["CINEMATEKAI_DATA"] = str(tmp / "data")
os.environ["CINEMATEKAI_STATIC"] = str(static)
os.environ["CINEMATEKAI_CONFIG"] = str(tmp / "gibtsnicht.yaml")

# --- Mini-Ersatz fuer main.app ---------------------------------------------
gesehen: list[dict] = []
lebenszyklus: list[str] = []


async def mini_app(scope, receive, send):
    if scope["type"] == "lifespan":
        while True:
            msg = await receive()
            if msg["type"] == "lifespan.startup":
                lebenszyklus.append("startup")
                await send({"type": "lifespan.startup.complete"})
            elif msg["type"] == "lifespan.shutdown":
                lebenszyklus.append("shutdown")
                await send({"type": "lifespan.shutdown.complete"})
                return
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1000, "reason": ""})
        return
    gesehen.append(scope)
    body = json.dumps({
        "path": scope["path"],
        "raw_path": scope.get("raw_path", b"").decode("latin-1"),
        "root_path": scope.get("root_path", ""),
        "method": scope["method"],
        "query": scope.get("query_string", b"").decode("latin-1"),
    }).encode()
    await send({"type": "http.response.start", "status": 200,
                "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": body})


fake_main = types.ModuleType("main")
fake_main.app = mini_app
sys.modules["main"] = fake_main
sys.path.insert(0, str(BACKEND))

import config  # noqa: E402  (echtes Modul, Temp-Pfade)
import server  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

assert Path(config.STATIC_DIR) == static, config.STATIC_DIR

fehler: list[str] = []
anzahl = 0


def pruefe(bedingung, text):
    global anzahl
    anzahl += 1
    if not bedingung:
        fehler.append(text)
        print("FEHLER:", text)


async def roh(pfad: str, raw_path: bytes | None = None, method: str = "GET",
              headers: list | None = None):
    """Direkter ASGI-Aufruf mit frei gewaehltem Pfad — httpx wuerde '..'
    vorher wegnormalisieren."""
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "method": method, "scheme": "http", "path": pfad,
             "raw_path": raw_path if raw_path is not None else pfad.encode("utf-8", "surrogateescape"),
             "root_path": "", "query_string": b"", "headers": headers or [],
             "client": ("127.0.0.1", 1), "server": ("testserver", 80)}
    nachrichten = []
    fertig = asyncio.Event()
    gelesen = False

    # Starlette 1.x (FileResponse bei ASGI-Spec < 2.4) lauscht nach dem
    # Anfragekoerper auf http.disconnect - also erst den Koerper liefern und
    # die Trennung erst melden, wenn die Antwort vollstaendig ist.
    async def receive():
        nonlocal gelesen
        if not gelesen:
            gelesen = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await fertig.wait()
        return {"type": "http.disconnect"}

    async def send(msg):
        nachrichten.append(msg)
        if msg["type"] == "http.response.body" and not msg.get("more_body"):
            fertig.set()

    await server.app(scope, receive, send)
    start = next(m for m in nachrichten if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in nachrichten if m["type"] == "http.response.body")
    kopf = {k.decode().lower(): v.decode() for k, v in start["headers"]}
    return start["status"], kopf, body


with TestClient(server.app) as c:
    pruefe(lebenszyklus == ["startup"], f"lifespan startup nicht an main.app: {lebenszyklus}")

    # --- /api -> main.app ohne Praefix --------------------------------------
    r = c.get("/api/health")
    d = r.json()
    pruefe(r.status_code == 200 and d["path"] == "/health", f"/api/health -> {d}")
    pruefe(d["raw_path"] == "/health", f"raw_path /api/health -> {d['raw_path']}")
    pruefe(d["root_path"] == "/api", f"root_path -> {d['root_path']}")

    d = c.get("/api").json()
    pruefe(d["path"] == "/" and d["raw_path"] == "/", f"/api -> {d}")

    d = c.get("/api/admin/settings?x=1&y=2").json()
    pruefe(d["path"] == "/admin/settings" and d["query"] == "x=1&y=2", f"Query -> {d}")

    d = c.post("/api/auth/login", json={"username": "a", "password": "b"}).json()
    pruefe(d["path"] == "/auth/login" and d["method"] == "POST", f"POST /api/auth/login -> {d}")

    d = c.put("/api/admin/settings/llm", json={}).json()
    pruefe(d["path"] == "/admin/settings/llm" and d["method"] == "PUT", f"PUT -> {d}")

    d = c.get("/api/items/a%20b/trailer").json()
    pruefe(d["path"] == "/items/a b/trailer" and d["raw_path"] == "/items/a%20b/trailer",
           f"kodierter Pfad -> {d}")

    # --- /health und /metrics unveraendert ---------------------------------
    for p in ("/health", "/metrics"):
        d = c.get(p).json()
        pruefe(d["path"] == p and d["root_path"] == "" and d["raw_path"] == p, f"{p} -> {d}")

    # --- nicht weiterreichen ------------------------------------------------
    n = len(gesehen)
    r = c.get("/apix")
    pruefe(len(gesehen) == n and "SPA" in r.text, "/apix darf nicht an main.app gehen")
    r = c.get("/health/x")
    pruefe(len(gesehen) == n and "SPA" in r.text, "/health/x darf nicht an main.app gehen")
    r = c.get("/status")
    pruefe(len(gesehen) == n and "SPA" in r.text, "/status (ohne /api) ist Oberflaeche")

    # --- statische Dateien --------------------------------------------------
    r = c.get("/")
    pruefe(r.status_code == 200 and "SPA" in r.text, f"/ -> {r.status_code} {r.text[:60]}")
    pruefe(r.headers.get("cache-control") == "no-cache", f"/ cache {r.headers.get('cache-control')}")
    pruefe(r.headers.get("content-type", "").startswith("text/html"), f"/ typ {r.headers.get('content-type')}")
    etag = r.headers.get("etag")
    pruefe(bool(etag), "index.html ohne ETag")

    r = c.get("/", headers={"If-None-Match": etag})
    pruefe(r.status_code == 304 and r.content == b"", f"If-None-Match -> {r.status_code}")
    pruefe(r.headers.get("cache-control") == "no-cache", "304 ohne Cache-Control")
    r = c.get("/", headers={"If-None-Match": '"anders"'})
    pruefe(r.status_code == 200, "falsches ETag muss 200 liefern")

    r = c.get("/movies/123")
    pruefe(r.status_code == 200 and "SPA" in r.text and r.headers["cache-control"] == "no-cache",
           "SPA-Fallback /movies/123")
    r = c.get("/admin/einstellungen")
    pruefe(r.status_code == 200 and "SPA" in r.text, "SPA-Fallback /admin/einstellungen")
    r = c.get("/setup")
    pruefe(r.status_code == 200 and "SPA" in r.text, "SPA-Fallback /setup")

    r = c.get("/_app/immutable/entry.abc123.js")
    pruefe(r.status_code == 200 and r.text == "console.log(1)", "immutable Datei")
    pruefe(r.headers.get("cache-control") == "public, max-age=31536000, immutable",
           f"immutable cache {r.headers.get('cache-control')}")
    pruefe(r.headers.get("content-type", "").startswith("text/javascript"),
           f"js typ {r.headers.get('content-type')}")

    r = c.get("/_app/version.json")
    pruefe(r.status_code == 200 and r.headers.get("cache-control") == "no-cache",
           "version.json no-cache")
    pruefe(r.headers.get("content-type", "").startswith("application/json"), "json typ")

    r = c.get("/favicon.png")
    pruefe(r.status_code == 200 and r.headers.get("content-type") == "image/png"
           and r.headers.get("cache-control") == "no-cache", "favicon")

    r = c.get("/_app/immutable/fehlt.js")
    pruefe(r.status_code == 404, f"fehlendes Asset -> {r.status_code}")

    r = c.head("/")
    pruefe(r.status_code == 200 and r.content == b"", f"HEAD / -> {r.status_code}")

    r = c.post("/irgendwas")
    pruefe(r.status_code == 405 and r.headers.get("allow") == "GET, HEAD", f"POST statisch -> {r.status_code}")

    # --- Websocket ausserhalb /api ------------------------------------------
    try:
        with c.websocket_connect("/ws"):
            pruefe(False, "Websocket haette geschlossen werden muessen")
    except WebSocketDisconnect:
        pruefe(True, "")

# Nach dem with: shutdown
pruefe(lebenszyklus == ["startup", "shutdown"], f"lifespan shutdown: {lebenszyklus}")


# --- Pfad-Traversal (direkte ASGI-Aufrufe) ----------------------------------
async def traversal():
    faelle = [
        "/../geheim.txt",
        "/_app/../../geheim.txt",
        "/./../geheim.txt",
        "/..%2fgeheim.txt".replace("%2f", "/"),     # dekodiert
        "/" + str(tmp / "geheim.txt").replace("\\", "/"),  # absoluter Pfad (Windows: C:/...)
        "/C:/Windows/win.ini",
        "/..\\geheim.txt",
        "/index.html\x00.js",
        "//geheim.txt",
    ]
    for p in faelle:
        status, kopf, body = await roh(p)
        pruefe(b"GEHEIM" not in body and b"[fonts]" not in body,
               f"Traversal {p!r} lieferte fremden Inhalt")
        pruefe(status in (200, 404), f"Traversal {p!r} -> Status {status}")

    # Symlink nach draussen (unter Windows nur mit Rechten moeglich)
    link = static / "nach_draussen.txt"
    try:
        os.symlink(tmp / "geheim.txt", link)
    except (OSError, NotImplementedError) as e:
        print("Hinweis: Symlink-Test uebersprungen:", e)
    else:
        status, kopf, body = await roh("/nach_draussen.txt")
        pruefe(b"GEHEIM" not in body, "Symlink nach draussen wurde ausgeliefert")
        link.unlink()

    # Verzeichnis-Verknuepfung nach draussen. Unter Windows geht das als
    # Junction auch ohne Adminrechte — gleiche Wirkung wie ein Symlink.
    draussen = tmp / "draussen"
    draussen.mkdir()
    (draussen / "geheim2.txt").write_text("GEHEIM-ZWEI", encoding="utf-8")
    verkn = static / "verkn"
    try:
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(draussen), str(verkn))
        else:
            os.symlink(draussen, verkn, target_is_directory=True)
    except (OSError, NotImplementedError, AttributeError) as e:
        print("Hinweis: Junction-Test uebersprungen:", e)
    else:
        status, kopf, body = await roh("/verkn/geheim2.txt")
        pruefe(b"GEHEIM" not in body, "Datei hinter Junction/Symlink nach draussen ausgeliefert")
        pruefe(status == 200 and b"SPA" in body, f"Junction -> SPA-Fallback erwartet, {status}")
        print("Junction/Symlink-Test ausgefuehrt:", status)
        os.rmdir(verkn) if os.name == "nt" else verkn.unlink()

    # Praefix kodiert im Rohpfad
    status, kopf, body = await roh("/api/health", raw_path=b"/%61pi/health")
    d = json.loads(body)
    pruefe(d["path"] == "/health" and d["raw_path"] == "/health", f"kodiertes /api -> {d}")
    status, kopf, body = await roh("/api/health", raw_path=b"/api%2Fhealth")
    d = json.loads(body)
    pruefe(d["path"] == "/health" and d["raw_path"] == "/health", f"/api%2F -> {d}")

    # STATIC_DIR fehlt / index.html fehlt
    alt = config.STATIC_DIR
    config.STATIC_DIR = tmp / "gibtsnicht"
    status, kopf, body = await roh("/")
    pruefe(status == 404 and "Oberfläche nicht gebaut" in body.decode(), f"ohne STATIC_DIR -> {status} {body!r}")
    status, kopf, body = await roh("/api/health")
    pruefe(status == 200 and json.loads(body)["path"] == "/health", "API auch ohne Oberflaeche")
    leer = tmp / "leer"
    leer.mkdir()
    config.STATIC_DIR = leer
    status, kopf, body = await roh("/movies")
    pruefe(status == 404 and "Oberfläche nicht gebaut" in body.decode(), f"ohne index.html -> {status}")
    config.STATIC_DIR = alt


asyncio.run(traversal())

print(f"{anzahl} Pruefungen, {len(fehler)} Fehler")
sys.exit(1 if fehler else 0)
