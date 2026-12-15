"""Test des verbesserten Chat-Vorlaufs (1.2.0) - echtes Backend, kein Netz.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_vorlauf.py

Geprueft:
  * Einstellung general.chat_preload: Vorgabe auto, nur auto/always/never
  * ki_protokoll.erstes_wort: nur gelungene Aufrufe dieses Modells, 7 Tage,
    Chat und Vorlauf
  * cron.vorlauf_noetig: never / always / auto (zu wenig Messungen, langsam,
    schnell, Modellwechsel)
  * Job: rechnet nicht -> verwirft alte Antworten; rechnet -> Grund im Ergebnis
  * Uebernahme in den Verlauf (/chat/preload/use): Zeilen im Verlauf, nur
    frisch (24 h), nur zur gleichen Frage, nur eigene; /chat/preload "fresh"
  * Verwerfen bei Aenderungen: Sync mit neu gesehenem/bewertetem Film und
    neuem Serienstand, Bewertung, Favorit (Film/Serie), Ausblenden; ein
    unveraenderter Sync verwirft nichts
"""
import hashlib
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[2] / "backend")
ordner = Path(tempfile.mkdtemp(prefix="cinematekai-vorlauf-"))
os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")
os.environ["CINEMATEKAI_CONFIG"] = str(ordner / "gibt-es-nicht.yaml")
sys.path.insert(0, str(BACKEND))

fehler: list[str] = []


def pruefe(ok, text):
    print(("  ok    " if ok else "  FEHLER ") + text)
    if not ok:
        fehler.append(text)


JF_HOST = "jf-intern.example"
BIB = "0b" * 16
JA, JB = "a0" * 16, "b0" * 16
M1, M2, M3 = "11" * 16, "12" * 16, "13" * 16
S1 = "51" * 16
FILME = {m: {"Id": m, "Name": n, "ProductionYear": 2000 + i, "RunTimeTicks": 90 * 600_000_000,
             "Genres": ["Drama"], "Overview": n, "OfficialRating": "FSK-12", "CommunityRating": 7.0,
             "DateCreated": "2026-01-01T00:00:00Z", "People": [], "Type": "Movie"}
         for i, (m, n) in enumerate(((M1, "Erster Film"), (M2, "Zweiter Film"), (M3, "Dritter Film")))}
SERIE = {"Id": S1, "Name": "Eine Serie", "ProductionYear": 2018, "Genres": ["Drama"], "Overview": "x",
         "Status": "Ended", "Type": "Series"}
# Nutzerdaten je Konto und Titel, wie Jellyfin sie liefert
DATEN: dict[str, dict[str, dict]] = {JA: {}, JB: {}}


def jellyfin(request):
    import httpx
    if request.url.host != JF_HOST:
        return httpx.Response(404, request=request)
    pfad, p = request.url.path, request.url.params
    if request.method == "GET" and pfad == "/Items":
        nutzer = p.get("userId") or ""
        if p.get("IncludeItemTypes") == "Movie":
            items = [dict(f, UserData=dict(DATEN.get(nutzer, {}).get(i, {}))) for i, f in FILME.items()]
        elif p.get("IncludeItemTypes") == "Series":
            items = [dict(SERIE, UserData=dict(DATEN.get(nutzer, {}).get(S1, {})))]
        else:
            items = []
        return httpx.Response(200, request=request, json={"Items": items})
    if request.method == "GET" and pfad == "/Shows/NextUp":
        return httpx.Response(200, request=request, json={"Items": []})
    if request.method == "GET" and pfad.startswith("/Shows/") and pfad.endswith("/Episodes"):
        # Der echte Code fragt Folgen mit "UserId" ab (gross), /Items mit "userId".
        gesehen = DATEN.get(p.get("UserId") or p.get("userId") or "", {}).get(S1, {}).get("Played", False)
        return httpx.Response(200, request=request, json={"Items": [
            {"Id": "e1" * 16, "Name": "Folge", "ParentIndexNumber": 1, "IndexNumber": 1,
             "UserData": {"Played": gesehen}}]})
    return httpx.Response(200, request=request, json={})


import httpx  # noqa: E402
import starlette.testclient  # noqa: E402,F401
_Original = httpx.Client


class _Client(_Original):
    def __init__(self, *a, **kw):
        kw["transport"] = httpx.MockTransport(jellyfin)
        super().__init__(*a, **kw)


httpx.Client = _Client

import database  # noqa: E402
from database import init_db, get_session, User, ChatPreload, ChatMessage, LlmAufruf  # noqa: E402
from sqlmodel import select  # noqa: E402
init_db()
import migrations  # noqa: E402
migrations.run_migrations()
import settings  # noqa: E402
settings.speichern("jellyfin", {"url": f"http://{JF_HOST}:8096", "api_key": "k" * 32, "user_id": BIB})
import anbieter  # noqa: E402
import llm_client  # noqa: E402
anbieter.einbetten = lambda text, abschnitt=None: [1.0] + [b / 255 for b in hashlib.sha256(text.encode()).digest()[:6]]
anbieter.einbettung_verfuegbar = lambda: True
import main  # noqa: E402
import auth  # noqa: E402
import chat_engine  # noqa: E402
import sichtbarkeit  # noqa: E402
import cron  # noqa: E402
import ki_protokoll  # noqa: E402
import sync  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402


def nutzer(jf_id, name):
    with get_session() as s:
        u = User(jellyfin_user_id=jf_id, jellyfin_username=name, display_name=name)
        s.add(u)
        s.commit()
        s.refresh(u)
        return u.id


def client(uid):
    c = TestClient(main.app)
    c.cookies.set(auth.COOKIE_NAME, auth.sitzung_anlegen(uid))
    return c


A, B = nutzer(JA, "anna"), nutzer(JB, "ben")
sync.sync_library()
sync.sync_series_library()
for uid in (A, B):
    sync.sync_watch_state(uid)
    sync.sync_series_progress(uid)
ca, cb = client(A), client(B)


def vorlauf_anlegen(uid, alter_h=1.0, frage="Was soll ich heute schauen?", key="recent"):
    # Wie eine Antwort, die nach dem letzten Verwerfen berechnet wurde.
    with chat_engine._verworfen_sperre:
        chat_engine._verworfen_um.pop(uid, None)
        chat_engine._verworfen_um.pop(None, None)
    # Seit 1.2.0 prueft das Uebernehmen zusaetzlich, ob sich die Sichtbarkeit
    # der Person nach dem Berechnen geaendert hat (sichtbarkeit.festschreiben);
    # der erste Abgleich im Test hat dort einen Zeitpunkt gesetzt, der spaeter
    # liegt als die vorgetaeuschte Berechnung.
    with sichtbarkeit._verworfen_sperre:
        sichtbarkeit._verworfen_um.pop(uid, None)
    with get_session() as s:
        row = s.get(ChatPreload, (uid, key)) or ChatPreload(user_id=uid, prompt_key=key, prompt=frage)
        row.prompt, row.answer = frage, f"Vorbereitete Antwort fuer {uid}"
        row.created_at = datetime.utcnow() - timedelta(hours=alter_h)
        s.add(row)
        s.commit()


def vorlauf_zahl(uid=None):
    with get_session() as s:
        rows = s.exec(select(ChatPreload)).all()
    return len([r for r in rows if uid is None or r.user_id == uid])


# ---------------------------------------------------------------------------
print("[Einstellung]")
pruefe(settings.get("general")["chat_preload"] == "auto", "Vorgabe: auto")
try:
    settings.speichern("general", {"chat_preload": "manchmal"})
    pruefe(False, "ungueltiger Wert abgelehnt")
except settings.EinstellungFehler as e:
    pruefe("auto, always" in str(e), f"ungueltiger Wert abgelehnt ({e})")
settings.speichern("general", {"chat_preload": "never"})
pruefe(settings.get("general")["chat_preload"] == "never", "never gespeichert")

print("[KI-Protokoll: erstes Wort]")
jetzt = datetime.utcnow()


def aufruf(modell, ms, ok=True, aufgabe="chat", alter_tage=0.0, rolle="haupt", dauer=None):
    with get_session() as s:
        s.add(LlmAufruf(zeit=jetzt - timedelta(days=alter_tage), aufgabe=aufgabe, rolle=rolle,
                        anbieter="test", modell=modell, ok=ok,
                        dauer_ms=dauer if dauer is not None else ms + 500,
                        erstes_wort_ms=ms if ok else None))
        s.commit()


pruefe(ki_protokoll.erstes_wort("schnell") == (0, None), "ohne Messung: (0, None)")
for ms in (4000, 6000, 8000):
    aufruf("schnell", ms, aufgabe="chat_vorschlaege")
aufruf("schnell", 9000, aufgabe="chat")
aufruf("schnell", 99000, alter_tage=8)             # zu alt: zaehlt nicht
aufruf("schnell", 99000, aufgabe="kurator")        # andere Aufgabe: zaehlt nicht
aufruf("schnell", 99000, rolle="auswertung")       # Auswertung, kein Aufruf: zaehlt nicht
aufruf("anderes", 99000)                           # anderes Modell: zaehlt nicht
n, median = ki_protokoll.erstes_wort("schnell")
pruefe(n == 4 and median == 7.0, f"4 Messungen, Median 7,0 s ({n}, {median})")
# Gescheiterte Versuche zaehlen mit Dauer + ueblicher Rueckfall-Wartezeit
aufruf("wackelig", 8000)
aufruf("wackelig", 9000)
aufruf("wackelig", 0, ok=False, dauer=150000)      # Hauptmodell schweigt 150 s ...
aufruf("rueck", 33000, rolle="rueckfall")          # ... dann antwortet der Rueckfall nach 33 s
n, median = ki_protokoll.erstes_wort("wackelig")
pruefe(n == 3 and median == 9.0, f"ein Ausfall unter drei: Median bleibt 9 s ({n}, {median})")
aufruf("wackelig", 0, ok=False, dauer=150000)
n, median = ki_protokoll.erstes_wort("wackelig")
pruefe(n == 4 and median == (9000 + 183000) / 2 / 1000,
       f"zwei Ausfaelle unter vier: Median mit 150 s + 33 s Rueckfall ({n}, {median})")

print("[vorlauf_noetig]")
modell = ["schnell"]
llm_client.active_model = lambda: modell[0]
nein, grund, ueber = cron.vorlauf_noetig()
pruefe(nein is False and "nie" in grund and ueber.get("skipped_key") == "vorlauf_nie",
       "never: nein, als uebersprungen")
settings.speichern("general", {"chat_preload": "always"})
pruefe(cron.vorlauf_noetig()[0] is True and cron.vorlauf_noetig()[2] == {}, "always: ja")
settings.speichern("general", {"chat_preload": "auto"})
noetig, grund, _ = cron.vorlauf_noetig()
pruefe(noetig is True and "zu wenig" in grund, f"auto, 4 Messungen: ja ({grund})")
aufruf("schnell", 7000)
noetig, grund, ueber = cron.vorlauf_noetig()
pruefe(noetig is False and "schnell genug" in grund and ueber.get("skipped_key") == "vorlauf_schnell"
       and ueber.get("skipped_werte") == {"sekunden": 7, "n": 5},
       f"auto, 5 schnelle Messungen: nein ({grund}, {ueber})")
for _ in range(3):
    aufruf("wackelig", 0, ok=False, dauer=150000)
modell[0] = "wackelig"
noetig, grund, _ = cron.vorlauf_noetig()
pruefe(noetig is True and "langsam" in grund, f"auto, Hauptmodell faellt oft aus: ja ({grund})")
for _ in range(5):
    aufruf("langsam", 95000)
modell[0] = "langsam"
noetig, grund, _ = cron.vorlauf_noetig()
pruefe(noetig is True and "langsam" in grund, f"auto, langsames Modell: ja ({grund})")
modell[0] = "neu-gewechselt"
pruefe(cron.vorlauf_noetig()[0] is True, "nach Modellwechsel ohne Messung: ja")

print("[Job]")
modell[0] = "schnell"
vorlauf_anlegen(A)
vorlauf_anlegen(B)
erg = cron.job_preload_chat_suggestions()
pruefe(erg.get("skipped_key") == "vorlauf_schnell" and erg["verworfen"] == 2 and vorlauf_zahl() == 0,
       f"schnell: nicht gerechnet, alte Antworten verworfen ({erg})")
pruefe("Chat fast enough: first word after 7 s" in cron._summarise(erg, "en")
       and "Chat schnell genug: erstes Wort im Median nach 7 s" in cron._summarise(erg, "de"),
       f"Admin-Zusammenfassung je Sprache ({cron._summarise(erg, 'en')} | {cron._summarise(erg, 'de')})")
settings.speichern("general", {"chat_preload": "always"})
gefragt = []


def falscher_chat(user_id, prompt, history=None, sprache=None):
    gefragt.append((user_id, prompt))
    yield "Eine frische Antwort."


chat_engine.stream_chat = falscher_chat
erg = cron.job_preload_chat_suggestions()
pruefe("grund" not in erg and "skipped" not in erg and vorlauf_zahl() == 8 and len(gefragt) == 8,
       f"always: 2 Konten x 4 Fragen gerechnet ({vorlauf_zahl()})")
pruefe(cron._summarise(erg, "en") == "anna: ok, ben: ok",
       f"Zusammenfassung ohne deutschen Grund ({cron._summarise(erg, 'en')})")


def chat_mit_bewertung(user_id, prompt, history=None, sprache=None):
    # Waehrend die Antwort fuer Anna entsteht, bewertet Anna etwas.
    if user_id == A:
        chat_engine.vorlauf_verwerfen(A)
    yield "Antwort vom alten Stand."


chat_engine.stream_chat = chat_mit_bewertung
erg = cron.job_preload_chat_suggestions()
pruefe(vorlauf_zahl(A) == 0 and vorlauf_zahl(B) == 4 and all("verworfen" in v for v in erg["anna"].values()),
       f"Verwerfen mitten in der Berechnung: Annas Antworten nicht gespeichert ({erg['anna']})")
settings.speichern("general", {"chat_preload": "auto"})

print("[Verwerfen ohne Loeschen]")
vorlauf_anlegen(A, alter_h=1)
echt = chat_engine.get_session


def kaputt():
    raise RuntimeError("database is locked")


chat_engine.get_session = kaputt
try:
    n = chat_engine.vorlauf_verwerfen(A)
    pruefe(n == 0, "Loeschen scheitert: kein Fehler nach aussen, 0 zurueck")
finally:
    chat_engine.get_session = echt
items = {i["key"]: i for i in ca.get("/chat/preload").json()["items"]}
pruefe(vorlauf_zahl(A) >= 1 and items["recent"]["fresh"] is False
       and ca.post("/chat/preload/use",
                   json={"key": "recent", "prompt": "Was soll ich heute schauen?"}).status_code == 404,
       "die stehengebliebene Zeile gilt trotzdem nicht mehr")

print("[Uebernahme in den Verlauf]")
ca.post("/chat/clear")
vorlauf_anlegen(A, alter_h=1)
items = {i["key"]: i for i in ca.get("/chat/preload").json()["items"]}
pruefe(items["recent"]["fresh"] is True, "/chat/preload: 1 h alt ist frisch")
r = ca.post("/chat/preload/use", json={"key": "recent", "prompt": "Was soll ich heute schauen?"})
d = r.json() if r.status_code == 200 else {}
pruefe(r.status_code == 200 and d.get("answer") == f"Vorbereitete Antwort fuer {A}", f"benutzt ({r.status_code})")
verlauf = ca.get("/chat/history").json()["items"]
pruefe([(v["role"], v["status"]) for v in verlauf] == [("user", "complete"), ("assistant", "complete")]
       and verlauf[0]["content"] == "Was soll ich heute schauen?" and verlauf[1]["id"] == d.get("antwort_id"),
       "Frage und Antwort stehen im Verlauf (mit den gemeldeten IDs)")
historie = chat_engine._recent_history_for_prompt(A, exclude_row_id=-1)
pruefe(historie and historie[-1]["content"] == f"Vorbereitete Antwort fuer {A}",
       "eine Rueckfrage bekommt die Antwort als Zusammenhang")
r = ca.post("/chat/preload/use", json={"key": "recent", "prompt": "What should I watch today?"})
pruefe(r.status_code == 404, "andere Frage (andere Sprache): 404")
vorlauf_anlegen(B, alter_h=1)
r = cb.post("/chat/preload/use", json={"key": "recent", "prompt": "Was soll ich heute schauen?"})
pruefe(r.status_code == 200 and str(A) not in r.json()["answer"], "Ben bekommt nur seine eigene Antwort")
vorlauf_anlegen(A, alter_h=29)
items = {i["key"]: i for i in ca.get("/chat/preload").json()["items"]}
pruefe(items["recent"]["fresh"] is True, "/chat/preload: 29 h alt ist noch frisch (taeglicher Lauf + Spielraum)")
vorlauf_anlegen(A, alter_h=31)
items = {i["key"]: i for i in ca.get("/chat/preload").json()["items"]}
pruefe(items["recent"]["fresh"] is False, "/chat/preload: 31 h alt ist nicht frisch")
r = ca.post("/chat/preload/use", json={"key": "recent", "prompt": "Was soll ich heute schauen?"})
pruefe(r.status_code == 404, "31 h alt: 404, die Seite fragt live")
pruefe(ca.post("/chat/preload/use", json={"key": "gibtsnicht", "prompt": "x"}).status_code == 404, "unbekannt: 404")
pruefe(TestClient(main.app).post("/chat/preload/use", json={"key": "recent", "prompt": "x"}).status_code == 401,
       "ohne Anmeldung: 401")

print("[Verwerfen bei Aenderungen]")


def frisch_fuer_beide():
    for uid in (A, B):
        vorlauf_anlegen(uid)


frisch_fuer_beide()
vorher_a, vorher_b = vorlauf_zahl(A), vorlauf_zahl(B)
sync.sync_watch_state(A)
sync.sync_series_progress(A)
pruefe(vorher_a >= 1 and vorher_b >= 1 and vorlauf_zahl(A) == vorher_a and vorlauf_zahl(B) == vorher_b,
       f"unveraenderter Sync: nichts verworfen (A {vorher_a} -> {vorlauf_zahl(A)}, B {vorher_b} -> {vorlauf_zahl(B)})")
DATEN[JA][M1] = {"Played": True, "PlayCount": 1, "LastPlayedDate": "2026-10-13T20:00:00Z"}
sync.sync_watch_state(A)
pruefe(vorlauf_zahl(A) == 0 and vorlauf_zahl(B) == 4, "A hat einen Film gesehen: nur As Antworten weg")
frisch_fuer_beide()
sync.sync_watch_state(A)
pruefe(vorlauf_zahl(A) == 1, "danach wieder unveraendert: bleibt")
DATEN[JA][M2] = {"Rating": 8.0}
sync.sync_watch_state(A)
pruefe(vorlauf_zahl(A) == 0, "Bewertung in Jellyfin: verworfen")
frisch_fuer_beide()
DATEN[JA][M1] = {"Played": True, "PlayCount": 2, "LastPlayedDate": "2026-10-14T21:30:00.1234567Z"}
sync.sync_watch_state(A)
pruefe(vorlauf_zahl(A) == 0, "Wiedersehen (nur LastPlayedDate neu): verworfen")
frisch_fuer_beide()
sync.sync_watch_state(A)
pruefe(vorlauf_zahl(A) == 1, "Zeit mit Zeitzone und 7 Nachkommastellen: unveraendert erkannt")
frisch_fuer_beide()
DATEN[JA][S1] = {"Played": True, "LastPlayedDate": "2026-10-13T21:00:00Z"}
erg = sync.sync_series_progress(A)
pruefe(erg.get("states", {}).get("completed") == 1 and vorlauf_zahl(A) == 0 and vorlauf_zahl(B) == 4,
       f"Serie durchgeschaut: verworfen ({erg.get('states')})")
frisch_fuer_beide()
sync.sync_series_progress(A)
pruefe(vorlauf_zahl(A) == 1, "Serien-Sync danach unveraendert: bleibt")
for name, aktion in (
        ("Bewertung in CinematekAI", lambda: ca.post(f"/movies/{M3}/rating", json={"rating": 7})),
        ("Film-Favorit", lambda: ca.post(f"/movies/{M3}/favorite", json={"favorite": True})),
        ("Serien-Favorit", lambda: ca.post(f"/series/{S1}/favorite", json={"favorite": True})),
        ("Ausblenden", lambda: ca.post(f"/recommendations/dismiss/{M3}", json={"days": 30})),
        ("Einblenden", lambda: ca.delete(f"/recommendations/dismiss/{M3}"))):
    frisch_fuer_beide()
    r = aktion()
    pruefe(r.status_code == 200 and vorlauf_zahl(A) == 0 and vorlauf_zahl(B) == 4,
           f"{name}: nur As Antworten verworfen ({r.status_code})")

print()
if fehler:
    print(f"{len(fehler)} FEHLER")
    for f in fehler:
        print("  -", f)
    sys.exit(1)
print("alles ok")
