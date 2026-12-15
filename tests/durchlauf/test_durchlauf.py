"""Durchlauf-Test fuer den Einstellungs-Umbau — echtes Backend, echtes chromadb.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_durchlauf.py            # alle Szenarien, je in eigenem Prozess
    python test_durchlauf.py frisch     # nur eines

Nachgestellt werden nur die Aussenwelt: Jellyfin, Modelllisten, Einbettungen,
Sprachmodell. Keine echten Netzaufrufe.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HIER = Path(__file__).resolve().parent
BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[2] / "backend")

JF_SCHLUESSEL = "jf-geheim-0123456789abcdefWXYZ"
LLM_SCHLUESSEL = "sk-test-abcdefghijklmnopQRST"
TMDB_TOKEN = "tmdb-bearer-0123456789abcdefTMDB"

fehler: list[str] = []


def pruefe(bedingung, text):
    if bedingung:
        print("  ok   ", text)
    else:
        print("  FEHLER", text)
        fehler.append(text)


def umgebung(ordner: Path, static: Path, config: Path):
    os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")
    os.environ["CINEMATEKAI_STATIC"] = str(static)
    os.environ["CINEMATEKAI_CONFIG"] = str(config)
    sys.path.insert(0, str(BACKEND))


def statische_dateien(ziel: Path):
    (ziel / "_app" / "immutable").mkdir(parents=True, exist_ok=True)
    (ziel / "index.html").write_text("<!doctype html><title>SPA-HUELLE</title>", encoding="utf-8")
    (ziel / "_app" / "immutable" / "x.js").write_text("console.log('x')", encoding="utf-8")
    (ziel / "logo.png").write_bytes(b"\x89PNG")


def vektor(text: str) -> list[float]:
    h = hashlib.sha256(text.encode()).digest()
    return [b / 255.0 + 0.01 for b in h[:16]]


def nachstellen():
    """Aussenwelt ersetzen — in den Modulen UND dort, wo per Name importiert wurde."""
    import anbieter
    import jellyfin
    import llm_client

    aufrufe = {"modelle": []}

    def info(url):
        if "kaputt" in url:
            raise ValueError("Unter dieser Adresse antwortet kein Jellyfin.")
        return {"server_name": "TESTSERVER", "version": "12.1.0", "id": "abc"}

    def auth(username, password, url=None):
        if password != "richtig":
            import httpx
            req = httpx.Request("POST", "http://jf/Users/AuthenticateByName")
            raise httpx.HTTPStatusError("401", request=req, response=httpx.Response(401, request=req))
        return {"jellyfin_user_id": "jf-admin-id", "access_token": "tok",
                "is_jf_admin": username == "admin", "display_name": username.title()}

    def schluessel(url, access_token, app="CinematekAI"):
        return JF_SCHLUESSEL

    def nutzer(url=None, api_key=None):
        return [{"id": "jf-admin-id", "name": "Admin", "is_admin": True}]

    def modelle(v, timeout=20.0):
        aufrufe["modelle"].append({"url": v.url, "schluessel": v.schluessel})
        return ["modell-a", "modell-b"]

    def einbetten(text, abschnitt=None):
        return vektor(text)

    def test_llm(abschnitt, modell=None):
        raise anbieter.AnbieterFehler("HTTP 401: falscher Schluessel")

    ersatz = {
        jellyfin: {"oeffentliche_info": info, "authenticate": auth,
                   "api_schluessel_anlegen": schluessel, "nutzer_liste": nutzer},
        anbieter: {"modelle": modelle, "einbetten": einbetten},
        llm_client: {"verbindung_testen": test_llm},
    }
    import importlib
    for modul, funktionen in ersatz.items():
        for name, fn in funktionen.items():
            setattr(modul, name, fn)
    for name in ("einstellungen_api", "embeddings", "main", "auth"):
        try:
            m = importlib.import_module(name)
        except Exception:
            continue
        for funktionen in ersatz.values():
            for fname, fn in funktionen.items():
                if hasattr(m, fname) and callable(getattr(m, fname)):
                    setattr(m, fname, fn)
    return aufrufe


# ---------------------------------------------------------------------------

def szenario_frisch(ordner: Path):
    static = ordner / "static"
    statische_dateien(static)
    umgebung(ordner, static, ordner / "gibt-es-nicht.yaml")
    from starlette.testclient import TestClient
    import server
    aufrufe = nachstellen()

    with TestClient(server.app) as c:
        print("[Start ohne config.yaml]")
        pruefe(c.get("/api/health").status_code == 200, "/api/health 200")
        pruefe(c.get("/health").status_code == 200, "/health 200 (Port-8094-Kompatibilitaet)")
        m = c.get("/metrics")
        pruefe(m.status_code == 200 and "cinematekai" in m.text, "/metrics liefert Prometheus-Text")
        st = c.get("/api/setup/status").json()
        pruefe(st.get("eingerichtet") is False, f"setup/status eingerichtet=false ({st})")

        print("[Statische Oberflaeche]")
        r = c.get("/")
        pruefe(r.status_code == 200 and "SPA-HUELLE" in r.text, "/ liefert index.html")
        r = c.get("/movie/123")
        pruefe(r.status_code == 200 and "SPA-HUELLE" in r.text, "/movie/123 liefert index.html (SPA)")
        r = c.get("/_app/immutable/x.js")
        pruefe(r.status_code == 200 and "immutable" in r.headers.get("cache-control", ""),
               "/_app/immutable/x.js mit immutable-Cache")
        pruefe("no-cache" in c.get("/").headers.get("cache-control", ""), "index.html no-cache")
        for boese in ("/%2e%2e/%2e%2e/%2e%2e/windows/win.ini", "/..%2f..%2f..%2fwindows/win.ini",
                      "/static/../../config.py"):
            r = c.get(boese)
            pruefe("[fonts]" not in r.text.lower() and "STATIC_DIR" not in r.text,
                   f"kein Ausbruch: {boese} -> {r.status_code}")
        pruefe(c.get("/api/movies").status_code in (401, 503), "/api/movies ohne Anmeldung gesperrt")

        print("[Einrichtung Jellyfin]")
        r = c.post("/api/setup/jellyfin/pruefen", json={"url": "http://jf:8096"})
        pruefe(r.status_code == 200 and r.json().get("server_name") == "TESTSERVER", f"pruefen ok ({r.status_code})")
        r = c.post("/api/setup/jellyfin/pruefen", json={"url": "http://kaputt:8096"})
        pruefe(r.status_code == 400, f"pruefen mit kaputter Adresse -> 400 ({r.status_code})")
        r = c.post("/api/setup/jellyfin", json={"url": "http://jf:8096", "username": "admin", "password": "falsch"})
        pruefe(r.status_code == 401, f"falsches Passwort -> 401 ({r.status_code} {r.text[:120]})")
        r = c.post("/api/setup/jellyfin", json={"url": "http://jf:8096", "username": "gast", "password": "richtig"})
        pruefe(r.status_code == 403, f"kein Jellyfin-Admin -> 403 ({r.status_code})")
        st = c.get("/api/setup/status").json()
        pruefe(st.get("jellyfin") is False, "nach Fehlversuchen nichts gespeichert")
        r = c.post("/api/setup/jellyfin", json={"url": "http://jf:8096/", "username": "admin", "password": "richtig",
                                               "public_url": "https://jf.example"})
        pruefe(r.status_code == 200, f"Einrichtung ok ({r.status_code} {r.text[:200]})")
        pruefe("richtig" not in r.text and JF_SCHLUESSEL not in r.text, "Antwort ohne Passwort/Schluessel")
        me = c.get("/api/auth/me").json()
        pruefe(me.get("logged_in") and me.get("is_admin"), f"danach als Admin angemeldet ({me})")
        r = c.post("/api/setup/jellyfin", json={"url": "http://jf:8096", "username": "admin", "password": "richtig"})
        pruefe(r.status_code == 403, f"zweite Einrichtung gesperrt ({r.status_code})")
        r = c.post("/api/setup/jellyfin/pruefen", json={"url": "http://jf:8096"})
        pruefe(r.status_code == 403, f"pruefen nach Einrichtung gesperrt ({r.status_code})")
        st = c.get("/api/setup/status").json()
        pruefe(st.get("eingerichtet") is True, f"setup/status eingerichtet=true ({st})")

        print("[Einstellungen und Geheimnisse]")
        r = c.get("/api/admin/settings")
        pruefe(r.status_code == 200, "GET /api/admin/settings")
        daten = r.json()
        pruefe(JF_SCHLUESSEL not in r.text, "Jellyfin-Schluessel nicht in der Antwort")
        jf = daten["einstellungen"]["jellyfin"]
        pruefe(jf.get("api_key_gesetzt") is True and jf.get("api_key") == "", "api_key maskiert, gesetzt=true")
        pruefe(jf.get("url") == "http://jf:8096", f"URL ohne Schraegstrich gespeichert ({jf.get('url')})")
        pruefe(isinstance(daten.get("anbieter"), list) and len(daten["anbieter"]) >= 15, "Anbieterliste dabei")

        r = c.put("/api/admin/settings/llm", json={"provider": "openai", "api_key": LLM_SCHLUESSEL,
                                                   "model": "gpt-x", "context_tokens": 128000})
        pruefe(r.status_code == 200 and LLM_SCHLUESSEL not in r.text, f"PUT llm ({r.status_code})")
        llm = c.get("/api/admin/settings").json()["einstellungen"]["llm"]
        pruefe(llm.get("api_key_gesetzt") is True and llm.get("api_key_ende") == "QRST", f"llm Schluessel gesetzt, Ende QRST ({llm.get('api_key_ende')})")

        print("[Schluessel-Regel]")
        c.post("/api/admin/settings/modelle", json={"abschnitt": "llm", "provider": "openai"})
        pruefe(aufrufe["modelle"] and aufrufe["modelle"][-1]["schluessel"] == LLM_SCHLUESSEL,
               "gespeicherter Schluessel geht an die gespeicherte Adresse")
        def schluessel_nicht_weitergegeben(body, text):
            vorher = len(aufrufe["modelle"])
            r = c.post("/api/admin/settings/modelle", json=body)
            neue = aufrufe["modelle"][vorher:]
            pruefe(all(a["schluessel"] != LLM_SCHLUESSEL for a in neue),
                   f"{text} ({r.status_code}, {len(neue)} Aufruf(e) beim Anbieter)")
        schluessel_nicht_weitergegeben({"abschnitt": "llm", "provider": "openai",
                                        "url": "https://boese.example/v1"},
                                       "gespeicherter Schluessel geht NICHT an fremde Adresse")
        schluessel_nicht_weitergegeben({"abschnitt": "llm", "provider": "mistral"},
                                       "gespeicherter Schluessel geht NICHT an anderen Anbieter")
        schluessel_nicht_weitergegeben({"abschnitt": "llm", "provider": "custom",
                                        "url": "http://lokal:1234/v1"},
                                       "gespeicherter Schluessel geht NICHT an eigenen Server (Schluessel optional)")

        r = c.post("/api/admin/settings/testen", json={"abschnitt": "llm", "provider": "openai", "model": "gpt-x"})
        pruefe(r.status_code == 200 and r.json().get("ok") is False and r.json().get("fehler"),
               f"testen meldet Fehler als ok=false ({r.status_code} {r.text[:150]})")

        r = c.put("/api/admin/settings/llm", json={"provider": "mistral"})
        llm = c.get("/api/admin/settings").json()["einstellungen"]["llm"]
        pruefe(r.status_code == 200 and llm.get("api_key_gesetzt") is False,
               "Anbieterwechsel ohne neuen Schluessel verwirft den alten")
        r = c.put("/api/admin/settings/llm", json={"provider": "gibtsnicht"})
        pruefe(r.status_code == 400, f"unbekannter Anbieter -> 400 ({r.status_code})")
        r = c.put("/api/admin/settings/llm", json={"wurst": 1})
        pruefe(r.status_code == 400, f"unbekanntes Feld -> 400 ({r.status_code})")

        r = c.put("/api/admin/settings/tmdb", json={"bearer": TMDB_TOKEN})
        pruefe(r.status_code == 200 and TMDB_TOKEN not in c.get("/api/admin/settings").text, "TMDB-Token maskiert")

        print("[Zeitplan]")
        r = c.put("/api/admin/settings/schedule", json={"timezone": "Mars/Olympus"})
        pruefe(r.status_code == 400, f"unbekannte Zeitzone -> 400 ({r.status_code})")
        r = c.put("/api/admin/cron/schedule", json={"hour": 3, "minute": 5, "enabled": True,
                                                    "timezone": "Europe/Zurich"})
        pruefe(r.status_code == 200, f"PUT /admin/cron/schedule mit Zeitzone ({r.status_code} {r.text[:150]})")
        s = c.get("/api/admin/cron/schedule").json()
        pruefe(s.get("timezone") == "Europe/Zurich" and s.get("hour") == 3 and s.get("next_run_at"),
               f"Zeitplan uebernommen und eingeplant ({s})")
        pruefe("+01:00" in (s.get("next_run_at") or "") or "+02:00" in (s.get("next_run_at") or ""),
               "naechster Lauf in Zuercher Zeit")

        print("[Embeddings]")
        import embeddings
        r = c.put("/api/admin/settings/embedding", json={"provider": "ollama", "url": "http://ollama:11434",
                                                         "model": "bge-m3"})
        pruefe(r.status_code == 200, f"PUT embedding bge-m3 ({r.status_code} {r.text[:200]})")
        status = c.get("/api/admin/einbettung").json()
        erwartet = {"modell", "anbieter", "eingerichtet", "sammlung", "vektoren", "eintraege_gesamt",
                    "eingebettet", "fehlend", "laeuft", "fortschritt", "letzter_lauf", "kalibrierung"}
        pruefe(erwartet <= set(status), f"einbettung_status hat alle Schluessel (fehlt: {erwartet - set(status)})")
        sk = status.get("kalibrierung") or {}
        pruefe((sk.get("match_floor"), sk.get("match_ceil"), sk.get("mood_min"), sk.get("mood_floor"),
                sk.get("mood_ceil"), sk.get("quelle")) == (0.38, 0.70, 0.45, 0.44, 0.54, "voreingestellt"),
               f"bge-m3-Skala voreingestellt ({sk})")
        pruefe(status.get("sammlung") == "movies__bge_m3", f"Sammlung movies__bge_m3 ({status.get('sammlung')})")
        pruefe(embeddings.passung_prozent(0.70) == 100 and embeddings.passung_prozent(0.38) == 0,
               "passung_prozent nutzt die Skala")
        r = c.put("/api/admin/settings/embedding", json={"model": "text-embedding-3-small",
                                                         "provider": "openai", "api_key": "sk-emb-0123456789abcdef"})
        pruefe(r.status_code in (200, 409), f"Modellwechsel ({r.status_code})")
        status = c.get("/api/admin/einbettung").json()
        pruefe(status.get("sammlung") == "movies__text_embedding_3_small",
               f"Sammlung gewechselt ({status.get('sammlung')})")
        pruefe(status.get("kalibrierung", {}).get("quelle") == "vorlaeufig", "neues Modell: Skala vorlaeufig")

        print("[App-Info und Abmelden]")
        r = c.get("/api/app-info")
        info = r.json() if r.status_code == 200 else {}
        pruefe({"seerr_url", "jellyfin_url", "ki", "einbettung"} <= set(info), f"app-info Schluessel ({info})")
        pruefe(info.get("jellyfin_url") == "https://jf.example", "app-info nimmt die oeffentliche Adresse")
        c.post("/api/auth/logout")
        pruefe(c.get("/api/admin/settings").status_code == 401, "nach Abmelden gesperrt")


def schreibe_alte_config(ordner: Path, modell="DeepSeek-V4-Flash-0731"):
    (ordner / "data").mkdir(parents=True, exist_ok=True)
    (ordner / "config.yaml").write_text(f"""
jellyfin:
  url: http://192.168.1.10:8096/
  api_key: {JF_SCHLUESSEL}
  user_id: 00112233445566778899aabbccddeeff
  public_url: https://cinematek.example
ollama:
  url: http://192.168.1.10:11434
  llm_model: hermes3:latest
  embedding_model: bge-m3
llm:
  provider: openai
  url: https://api.arliai.com/v1
  api_key: {LLM_SCHLUESSEL}
  model: {modell}
  fast_model: Gemma-4-31B-it
  parallel: 1
  context_tokens: 32768
tmdb:
  bearer: {TMDB_TOKEN}
media:
  root: /media
ports:
  backend: 8094
  frontend: 8095
session:
  cookie_secret: x
  lifetime_days: 30
""", encoding="utf-8")
    (ordner / "data" / "cron_config.json").write_text(json.dumps({"hour": 10, "minute": 30, "enabled": True}))


def szenario_migration(ordner: Path):
    static = ordner / "static"
    statische_dateien(static)
    if not (ordner / "config.yaml").exists():
        schreibe_alte_config(ordner)
    umgebung(ordner, static, ordner / "config.yaml")
    from starlette.testclient import TestClient
    import server
    nachstellen()
    import settings
    with TestClient(server.app) as c:
        pruefe(c.get("/api/health").status_code == 200, "Start mit alter config.yaml")
        jf = settings.get("jellyfin")
        pruefe(jf["url"] == "http://192.168.1.10:8096" and jf["api_key"] == JF_SCHLUESSEL
               and jf["user_id"] == "00112233445566778899aabbccddeeff" and jf["public_url"] == "https://cinematek.example",
               "jellyfin uebernommen")
        llm = settings.get("llm")
        pruefe((llm["provider"], llm["url"], llm["model"], llm["fast_model"], llm["parallel"], llm["context_tokens"])
               == ("arliai", "https://api.arliai.com/v1", "DeepSeek-V4-Flash-0731", "Gemma-4-31B-it", 1, 32768),
               f"llm uebernommen ({llm['provider']}, {llm['model']})")
        fb = settings.get("llm_fallback")
        pruefe((fb["provider"], fb["url"], fb["model"]) == ("ollama", "http://192.168.1.10:11434", "hermes3:latest"),
               "Rueckfall Ollama/hermes3")
        em = settings.get("embedding")
        pruefe((em["provider"], em["url"], em["model"]) == ("ollama", "http://192.168.1.10:11434", "bge-m3"),
               "embedding Ollama/bge-m3")
        pruefe(settings.get("tmdb")["bearer"] == TMDB_TOKEN, "tmdb uebernommen")
        pruefe(settings.get("seerr")["url"] == "", "seerr leer (keine feste Adresse mehr)")
        sch = settings.get("schedule")
        pruefe((sch["hour"], sch["minute"], sch["enabled"]) == (10, 30, True), f"Zeitplan uebernommen ({sch})")
        import llm_client
        pruefe(llm_client.grosser_kontext() and llm_client.fast_model() == "Gemma-4-31B-it",
               "grosser Kontext und schnelles Modell wie bisher")
        import embeddings
        pruefe(embeddings.skala().get("quelle") == "voreingestellt", "bge-m3-Skala unveraendert")
        st = c.get("/api/setup/status").json()
        pruefe(st.get("jellyfin") is True and st.get("eingerichtet") is False,
               f"ohne User: Jellyfin da, Assistent noch offen ({st})")


def szenario_migration_zweiter_start(ordner: Path):
    # Datei nachtraeglich geaendert -> darf NICHT erneut uebernommen werden
    schreibe_alte_config(ordner, modell="ANDERES-MODELL")
    static = ordner / "static"
    umgebung(ordner, static, ordner / "config.yaml")
    from starlette.testclient import TestClient
    import server
    import settings
    with TestClient(server.app) as c:
        c.get("/api/health")
        pruefe(settings.get("llm")["model"] == "DeepSeek-V4-Flash-0731",
               "zweiter Start uebernimmt die Datei nicht noch einmal")


SZENARIEN = {
    "frisch": (szenario_frisch, "frisch"),
    "migration": (szenario_migration, "migration"),
    "migration2": (szenario_migration_zweiter_start, "migration"),
}

if __name__ == "__main__":
    if len(sys.argv) > 2:
        name, ordner = sys.argv[1], Path(sys.argv[2])
        print(f"=== {name} ===")
        try:
            SZENARIEN[name][0](ordner)
        except Exception:
            import traceback
            traceback.print_exc()
            fehler.append(f"{name}: Ausnahme")
        print(f"--- {name}: {len(fehler)} Fehler")
        sys.exit(1 if fehler else 0)

    wurzel = Path(tempfile.mkdtemp(prefix="cinematekai-durchlauf-"))
    namen = sys.argv[1:] or list(SZENARIEN)
    gesamt = 0
    for name in namen:
        ordner = wurzel / SZENARIEN[name][1]
        ordner.mkdir(parents=True, exist_ok=True)
        rc = subprocess.run([sys.executable, __file__, name, str(ordner)]).returncode
        gesamt += rc != 0
    shutil.rmtree(wurzel, ignore_errors=True)
    print("\nERGEBNIS:", "alles gruen" if not gesamt else f"{gesamt} Szenario(s) mit Fehlern")
    sys.exit(1 if gesamt else 0)
