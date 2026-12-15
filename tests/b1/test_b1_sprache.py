"""Sprachtest fuer Gruppe B1 (API): Meldungen in der Sprache der Anfrage.

Aufruf (Python 3.11-venv):
    ANONYMIZED_TELEMETRY=False python test_b1_sprache.py
"""
import os
import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "durchlauf"))
import test_durchlauf as td  # noqa: E402

pruefe = td.pruefe
EN = {"X-Sprache": "en"}
DE = {"X-Sprache": "de"}


def lauf(ordner: Path):
    static = ordner / "static"
    td.statische_dateien(static)
    td.umgebung(ordner, static, ordner / "gibt-es-nicht.yaml")
    from starlette.testclient import TestClient
    import server
    import anbieter
    orig_einbetten, orig_modelle = anbieter.einbetten, anbieter.modelle
    td.nachstellen()
    import jellyfin, llm_client, texte, settings, tmdb_client

    with TestClient(server.app) as c:
        print("[Ohne Anmeldung]")
        r = c.get("/api/admin/settings", headers=EN)
        pruefe(r.status_code == 401 and r.json()["detail"] == "Not signed in", f"en 401: {r.json()}")
        r = c.get("/api/admin/settings", headers=DE)
        pruefe(r.status_code == 401 and r.json()["detail"] == "Nicht eingeloggt", f"de 401: {r.json()}")
        r = c.get("/api/admin/settings")
        pruefe(r.json()["detail"] == "Nicht eingeloggt", "ohne Kopf: Vorgabe Deutsch")
        r = c.get("/api/admin/settings", headers={"X-Sprache": "fr"})
        pruefe(r.json()["detail"] == "Nicht eingeloggt", "unbekannte Sprache: Vorgabe Deutsch")

        print("[Einrichtung]")
        r = c.post("/api/setup/jellyfin", headers=EN,
                   json={"url": "http://jf:8096", "username": "", "password": ""})
        pruefe(r.status_code == 400 and "enter the username" in r.json()["detail"], f"en: {r.json()}")
        r = c.post("/api/setup/jellyfin", headers=DE,
                   json={"url": "http://jf:8096", "username": "", "password": ""})
        pruefe(r.status_code == 400 and "Bitte Benutzername" in r.json()["detail"], f"de: {r.json()}")
        r = c.post("/api/setup/jellyfin", headers=EN,
                   json={"url": "http://jf:8096", "username": "admin", "password": "falsch"})
        pruefe(r.status_code == 401 and r.json()["detail"] == "Username or password is wrong.", f"en 401: {r.json()}")
        r = c.post("/api/setup/jellyfin", headers=EN,
                   json={"url": "http://jf:8096", "username": "gast", "password": "richtig"})
        pruefe(r.status_code == 403 and "administrator rights" in r.json()["detail"], f"en 403: {r.json()}")
        r = c.post("/api/setup/jellyfin", headers=DE,
                   json={"url": "http://jf:8096", "username": "gast", "password": "richtig"})
        pruefe(r.status_code == 403 and "Administratorrechten" in r.json()["detail"], f"de 403: {r.json()}")
        r = c.post("/api/setup/jellyfin", json={"url": "http://jf:8096/", "username": "admin",
                                                "password": "richtig"})
        pruefe(r.status_code == 200, f"Einrichtung ok ({r.status_code})")
        r = c.post("/api/setup/jellyfin", headers=EN,
                   json={"url": "http://jf:8096", "username": "admin", "password": "richtig"})
        pruefe(r.status_code == 403 and r.json()["detail"] == "CinematekAI is already set up.", f"en: {r.json()}")

        print("[Einstellungen]")
        r = c.get("/api/admin/settings", headers=EN)
        pruefe(r.status_code == 200, "GET settings en")
        liste = {p["id"]: p for p in r.json()["anbieter"]}
        pruefe(liste["openai"]["hinweis"] == "Embedding e.g. text-embedding-3-small", f"hinweis en: {liste['openai']['hinweis']}")
        pruefe(liste["custom"]["name"] == "Other (OpenAI-compatible)", f"name en: {liste['custom']['name']}")
        pruefe(liste["deepseek"]["hinweis"] == "", "leerer Hinweis bleibt leer")
        pruefe(not any(k.endswith("_en") for p in liste.values() for k in p), "keine *_en-Schluessel in der Antwort")
        r = c.get("/api/admin/settings", headers=DE)
        liste = {p["id"]: p for p in r.json()["anbieter"]}
        pruefe(liste["openai"]["hinweis"] == "Einbettung z. B. text-embedding-3-small", "hinweis de")
        pruefe(liste["custom"]["name"] == "Andere (OpenAI-kompatibel)", "name de")
        pruefe(len(liste) >= 15 and all({"id", "name", "url", "api", "chat", "einbettung"} <= set(p) for p in liste.values()),
               "Anbieterfelder vollstaendig")

        r = c.put("/api/admin/settings/llm", headers=EN, json={"wurst": 1})
        pruefe(r.status_code == 400 and r.json()["detail"] == "Unknown fields in llm: wurst", f"en: {r.json()}")
        r = c.put("/api/admin/settings/llm", headers=DE, json={"wurst": 1})
        pruefe(r.status_code == 400 and r.json()["detail"] == "Unbekannte Felder in llm: wurst", f"de: {r.json()}")
        r = c.put("/api/admin/settings/schedule", headers=EN, json={"timezone": "Mars/Olympus"})
        pruefe(r.status_code == 400 and r.json()["detail"].startswith("Unknown time zone"), f"en: {r.json()}")
        r = c.put("/api/admin/settings/general", headers=EN, json={"language": "fr"})
        pruefe(r.status_code == 400 and "Language" in r.json()["detail"], f"en: {r.json()}")
        r = c.put("/api/admin/settings/general", headers=EN, json={"language": "en"})
        pruefe(r.status_code == 200, "language=en speichern")
        r = c.put("/api/admin/settings/nix", headers=EN, json={})
        pruefe(r.status_code == 400 and r.json()["detail"] == "Unknown section 'nix'", f"en: {r.json()}")
        r = c.put("/api/admin/settings/nix", headers=DE, json={})
        pruefe(r.json()["detail"] == "Unbekannter Abschnitt 'nix'", f"de: {r.json()}")
        # Vorgabe-Sprache aus den Einstellungen gilt jetzt ohne Kopf
        r = c.put("/api/admin/settings/nix", json={})
        pruefe(r.json()["detail"] == "Unknown section 'nix'", "ohne Kopf: Vorgabe aus Einstellungen (en)")
        r = c.put("/api/admin/settings/nix", headers=DE, json={})
        pruefe(r.json()["detail"] == "Unbekannter Abschnitt 'nix'", "Kopf de schlaegt Vorgabe en")
        r = c.put("/api/admin/settings/general", headers=DE, json={"language": "de"})
        pruefe(r.status_code == 200, "language zurueck auf de")

        r = c.post("/api/admin/settings/modelle", headers=EN, json={"abschnitt": "tmdb", "provider": "openai"})
        pruefe(r.status_code == 400 and "no model list" in r.json()["detail"], f"en: {r.json()}")
        r = c.post("/api/admin/settings/modelle", headers=EN, json={"abschnitt": "llm", "provider": "openai"})
        pruefe(r.status_code == 400 and r.json()["detail"] == "OpenAI needs an API key.", f"en: {r.json()}")
        r = c.post("/api/admin/settings/modelle", headers=DE, json={"abschnitt": "llm", "provider": "openai"})
        pruefe(r.json()["detail"] == "OpenAI braucht einen API-Schlüssel.", f"de: {r.json()}")
        r = c.post("/api/admin/settings/modelle", headers=EN, json={"abschnitt": "llm", "provider": "custom"})
        pruefe(r.json()["detail"] == "You need an address for Other (OpenAI-compatible).", f"en: {r.json()}")
        r = c.post("/api/admin/settings/modelle", headers=DE, json={"abschnitt": "llm", "provider": "custom"})
        pruefe(r.json()["detail"] == "Für Andere (OpenAI-kompatibel) brauchst du eine Adresse.", f"de: {r.json()}")
        r = c.post("/api/admin/settings/modelle", headers=EN, json={"abschnitt": "llm", "provider": "gibtsnicht"})
        pruefe(r.json()["detail"] == "Unknown provider 'gibtsnicht'.", f"en: {r.json()}")

        r = c.post("/api/admin/settings/testen", headers=EN, json={"abschnitt": "nix"})
        pruefe(r.json().get("fehler") == "There is no test for 'nix'.", f"en: {r.json()}")
        r = c.post("/api/admin/settings/testen", headers=EN, json={"abschnitt": "tmdb", "bearer": ""})
        pruefe(r.json().get("fehler") == "No token given.", f"en: {r.json()}")
        r = c.post("/api/admin/settings/testen", headers=DE, json={"abschnitt": "tmdb", "bearer": ""})
        pruefe(r.json().get("fehler") == "Kein Token angegeben.", f"de: {r.json()}")
        r = c.post("/api/admin/settings/testen", headers=EN, json={"abschnitt": "tmdb", "bearer": "0123456789abcdef0123456789abcdef"})
        pruefe(r.json().get("fehler", "").startswith("This is the short API key"), f"en: {r.json()}")
        print("[Filme, Serien, Verwaltung]")
        print("[Anmeldung]")
        # 1.0.1: neutrale Meldung ohne den Text der httpx-Ausnahme (der nannte
        # die interne Jellyfin-Adresse); die deutsche ist jetzt auch deutsch.
        r = c.post("/api/auth/login", headers=EN, json={"username": "admin", "password": "falsch"})
        pruefe(r.status_code == 401 and r.json()["detail"] == "Sign-in failed: the username or password is wrong."
               and "http://jf" not in r.text, f"en login: {r.json()}")
        r = c.post("/api/auth/login", headers=DE, json={"username": "admin", "password": "falsch"})
        pruefe(r.status_code == 401
               and r.json()["detail"] == "Anmeldung fehlgeschlagen: Benutzername oder Passwort stimmt nicht."
               and "http://jf" not in r.text, f"de login: {r.json()}")
        # Wir sind durch die Einrichtung noch angemeldet (Cookie im Client).
        me = c.get("/api/auth/me").json()
        pruefe(me.get("logged_in") and me.get("is_admin"), "angemeldet als Admin")

        r = c.get("/api/movies/xyz", headers=EN)
        pruefe(r.status_code == 404 and r.json()["detail"] == "Movie not found", f"en 404: {r.json()}")
        r = c.get("/api/movies/xyz", headers=DE)
        pruefe(r.status_code == 404 and r.json()["detail"] == "movie not found", f"de 404: {r.json()}")
        r = c.get("/api/series/xyz", headers=EN)
        pruefe(r.json()["detail"] == "Series not found", f"en: {r.json()}")
        r = c.get("/api/series/xyz/episodes", headers=EN)
        pruefe(r.json()["detail"] == "Series not found", f"en: {r.json()}")
        r = c.post("/api/movies/xyz/rating", headers=EN, json={"rating": 11})
        pruefe(r.status_code == 400 and r.json()["detail"] == "Rating must be between 0 and 10", f"en: {r.json()}")
        r = c.post("/api/movies/xyz/rating", headers=DE, json={"rating": 11})
        pruefe(r.json()["detail"] == "rating muss zwischen 0 und 10 liegen", f"de: {r.json()}")
        r = c.post("/api/watchlist/abc", headers=EN, json={"on": True, "media_type": "x"})
        pruefe(r.json()["detail"] == "media_type must be 'movie' or 'series'", f"en: {r.json()}")
        r = c.post("/api/series/xyz/coq-decision", headers=EN, json={"decision": "x"})
        pruefe(r.json()["detail"] == "Decision must be 'keep' or 'drop'", f"en: {r.json()}")
        r = c.post("/api/series/xyz/coq-decision", headers=EN, json={"decision": "keep"})
        pruefe(r.json()["detail"] == "Series progress not found", f"en: {r.json()}")
        r = c.get("/api/items/xyz/trailer", headers=EN)
        pruefe(r.status_code in (404, 502) and r.json()["detail"] in ("No trailer", "Trailer lookup failed"),
               f"en trailer: {r.status_code} {r.json()}")

        import main as _m
        _m.lookup_jellyfin_user = lambda n: None
        r = c.post("/api/admin/users", headers=EN, json={"jellyfin_username": "niemand"})
        pruefe(r.status_code == 404 and r.json()["detail"] == "Jellyfin user 'niemand' not found", f"en: {r.json()}")
        r = c.post("/api/admin/users", headers=DE, json={"jellyfin_username": "niemand"})
        pruefe(r.json()["detail"] == "Jellyfin-Benutzer 'niemand' nicht gefunden", f"de: {r.json()}")
        _m.lookup_jellyfin_user = lambda n: {"id": "jf-admin-id", "name": "Admin"}
        r = c.post("/api/admin/users", headers=EN, json={"jellyfin_username": "admin"})
        pruefe(r.status_code == 409 and r.json()["detail"] == "User is already on the allowlist", f"en: {r.json()}")
        r = c.delete("/api/admin/users/1", headers=EN)
        pruefe(r.status_code == 400 and r.json()["detail"] == "You can't remove yourself", f"en: {r.json()}")
        r = c.delete("/api/admin/users/1", headers=DE)
        pruefe(r.json()["detail"] == "Du kannst dich nicht selbst entfernen", f"de: {r.json()}")
        r = c.put("/api/admin/users/1/admin", headers=EN, json={"is_admin": False})
        pruefe(r.status_code == 400 and "last admin" in r.json()["detail"], f"en: {r.json()}")
        r = c.put("/api/admin/users/1/admin", headers=DE, json={"is_admin": False})
        pruefe("letzte Admin" in r.json()["detail"], f"de: {r.json()}")
        r = c.get("/api/image/xyz?type=Primary", headers=EN)
        pruefe(r.status_code in (404, 502) and r.json()["detail"] in ("Image not available", "Image fetch failed"),
               f"en image: {r.status_code} {r.json()}")
        # Poster-Picker ist seit der Veroeffentlichung (12.10.2026) entfernt.
        for pfad in ("/api/admin/poster-picker/status", "/api/admin/poster-picker/report/x.html"):
            r = c.get(pfad, headers=EN)
            pruefe(r.status_code == 404, f"{pfad} entfernt: {r.status_code}")
        r = c.post("/api/admin/poster-picker/trigger", headers=EN)
        pruefe(r.status_code in (404, 405), f"trigger entfernt: {r.status_code}")
        r = c.put("/api/auth/sprache", json={"sprache": "en"})
        pruefe(r.status_code == 200, "PUT /auth/sprache")
        me = c.get("/api/auth/me").json()
        pruefe(me.get("sprache") == "en" and me.get("sprache_gewaehlt") is True, f"me sprache: {me}")

        print("[Ausnahme-Handler]")
        import main
        for sprache, kein_modell_text in (("en", "No language model set up (Admin → Settings)."),
                                          ("de", "Kein Sprachmodell eingerichtet (Admin → Einstellungen).")):
            tok = texte.setzen(sprache)
            try:
                a = asyncio.run(main._nicht_eingerichtet(None, jellyfin.NichtEingerichtet("x")))
                b = asyncio.run(main._kein_modell(None, llm_client.KeinModell("x")))
            finally:
                texte.zuruecksetzen(tok)
            import json as _j
            ta, tb = _j.loads(a.body)["detail"], _j.loads(b.body)["detail"]
            pruefe(a.status_code == 503 and tb == kein_modell_text, f"{sprache}: {ta} | {tb}")
            pruefe(("/setup" in ta) and (("is not set up" in ta) == (sprache == "en")), f"{sprache} nicht eingerichtet: {ta}")

        print("[Module direkt]")
        for sprache, erwartet in (("en", "The address must start with http:// or https://"),
                                  ("de", "Die Adresse muss mit http:// oder https:// beginnen")):
            tok = texte.setzen(sprache)
            try:
                try:
                    jellyfin._basis("ftp://x")
                    meldung = ""
                except ValueError as e:
                    meldung = str(e)
                try:
                    orig_einbetten("x", {"provider": "openai", "model": ""})
                    em = ""
                except anbieter.AnbieterFehler as e:
                    em = str(e)
                try:
                    settings.speichern("llm", {"parallel": "abc"})
                    sm = ""
                except settings.EinstellungFehler as e:
                    sm = str(e)
                try:
                    tmdb_client.token_pruefen("0123456789abcdef0123456789abcdef")
                    tm = ""
                except ValueError as e:
                    tm = str(e)
                try:
                    orig_modelle(anbieter.Verbindung("openai", "openai", "http://127.0.0.1:1", "", "bearer"), timeout=2)
                    nm = ""
                except anbieter.AnbieterFehler as e:
                    nm = str(e)
                ts = tmdb_client.refresh_seeds()
            finally:
                texte.zuruecksetzen(tok)
            pruefe(meldung.startswith(erwartet), f"{sprache} jellyfin: {meldung}")
            pruefe(em == ("No embedding model set up" if sprache == "en" else "Kein Einbettungsmodell eingerichtet"),
                   f"{sprache} anbieter: {em}")
            pruefe(nm.startswith("OpenAI not reachable (http://127.0.0.1:1)" if sprache == "en"
                                 else "OpenAI nicht erreichbar (http://127.0.0.1:1)"), f"{sprache} modelle: {nm[:90]}")
            pruefe(sm.startswith("llm.parallel: ") and (("expected a number" in sm) == (sprache == "en")), f"{sprache} settings: {sm}")
            pruefe(tm.startswith("This is the short" if sprache == "en" else "Das ist der kurze"), f"{sprache} tmdb: {tm}")
            pruefe(ts.get("skipped", "").startswith("no TMDB token" if sprache == "en" else "kein TMDB-Token"), f"{sprache} refresh: {ts}")


if __name__ == "__main__":
    wurzel = Path(tempfile.mkdtemp(prefix="cinematekai-b1-"))
    try:
        lauf(wurzel)
    except Exception:
        import traceback
        traceback.print_exc()
        td.fehler.append("Ausnahme")
    print(f"--- {len(td.fehler)} Fehler")
    import shutil
    shutil.rmtree(wurzel, ignore_errors=True)
    sys.exit(1 if td.fehler else 0)
