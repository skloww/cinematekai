"""Test Paket 2 (Rest-Liste 24.11.2026): Titel-Links im Chat, Warnung bei
Ausfall des Hauptmodells, Stimmungssuche ohne Verneintes und mit Rueckfall.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_paket2.py

Geprueft:
  * titel_links: nur Titel in Anfuehrungszeichen/fett, nur sichtbare (X ist
    fuer B gesperrt), Jahr im Schluessel, Fett mit Anfuehrungszeichen,
    Verlauf (/chat/history), Ende des Stroms (_chat_fertig), Vorlauf (/use)
  * ki_protokoll.warnung: ab 3 Fehlern in Folge, Abbruch zaehlt nicht,
    Erfolg beendet die Serie, anderes Modell zaehlt nicht; /auth/me nur fuer
    Admins; /admin/ki-warnung nur fuer Admins
  * Stimmungssuche: Verneintes vor der Suche heraus, nur Ausschluss ->
    nach Geschmack (ohne Zahl), Rueckfall "ungefaehr" ohne Zahl
"""
from _aufbau import *  # noqa: F401,F403
from _aufbau import pruefe, ende, starten, client, JA, JB, M2, M4, M9, X, S1

import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

jf, ids = starten()
A, B = ids["A"], ids["B"]          # A ist Admin und sieht X, B nicht

import chat_engine  # noqa: E402
import ki_protokoll  # noqa: E402
import main  # noqa: E402
import recommendations as R  # noqa: E402
import settings  # noqa: E402
from database import ChatMessage, ChatPreload, LlmAufruf, get_session  # noqa: E402
from sqlmodel import delete  # noqa: E402

TEXT = ('Probier „Drachenfeuer“ (2001) oder **Sternenstaub** (1990).\n'
        '- **„Weltraum-Station“** – eine Serie\n'
        '- **Mondbasis (1999)** und "Tatort Hafen"\n'
        'Den Film „Gibt es nicht“ kenne ich nicht, und Sternenstaub ohne Zeichen bleibt Text.')

print("[Titel-Links]")
la, lb = chat_engine.titel_links(A, [TEXT]), chat_engine.titel_links(B, [TEXT])
la, lb = la[0], lb[0]
pruefe(la.get("Drachenfeuer|2001") == f"/movie/{X}", f"A: gesperrter Titel fuer A sichtbar und verlinkt ({la.get('Drachenfeuer|2001')})")
pruefe("Drachenfeuer|2001" not in lb, "B: fuer B gesperrter Titel NICHT verlinkt")
pruefe(la.get("Sternenstaub|1990") == f"/movie/{M2}" and lb.get("Sternenstaub|1990") == f"/movie/{M2}",
       "fett mit Jahr dahinter")
pruefe(la.get("Weltraum-Station") == f"/series/{S1}", "Serie, fett mit Anfuehrungszeichen darin")
pruefe(la.get("Mondbasis|1999") == f"/movie/{M9}", "Jahr innerhalb der fetten Stelle")
pruefe(la.get("Tatort Hafen") == f"/movie/{M4}", "gerade Anfuehrungszeichen")
pruefe(not any(k.startswith("Gibt es nicht") for k in la), "unbekannter Titel bleibt Text")
pruefe(len(la) == 5 and len(lb) == 4, f"Anzahl Links A {len(la)} / B {len(lb)}")
pruefe(chat_engine.titel_links(A, ["ohne Titel", ""]) == [{}, {}], "Text ohne Fundstelle: leere Links")
falsches_jahr = chat_engine.titel_links(A, ["„Sternenstaub“ (1991)"])[0]
pruefe(falsches_jahr.get("Sternenstaub|1991") == f"/movie/{M2}", "Jahr um eins daneben, Titel eindeutig: trotzdem verlinkt")

jetzt = datetime.utcnow()
with get_session() as s:
    for uid in (A, B):
        s.add(ChatMessage(user_id=uid, role="user", content="Tipp?", status="complete", created_at=jetzt))
        s.add(ChatMessage(user_id=uid, role="assistant", content=TEXT, status="complete",
                          created_at=jetzt + timedelta(microseconds=1)))
    halb = ChatMessage(user_id=A, role="assistant", content="„Sternenstaub“", status="streaming",
                       created_at=jetzt + timedelta(microseconds=2))
    s.add(halb)
    s.commit()
    s.refresh(halb)
    halb_id = halb.id
    zeile_a = s.exec(__import__("sqlmodel").select(ChatMessage).where(
        ChatMessage.user_id == A, ChatMessage.status == "complete",
        ChatMessage.role == "assistant")).first().id
ca, cb = client(A), client(B)
ha = ca.get("/chat/history").json()["items"]
hb = cb.get("/chat/history").json()["items"]
pruefe([it["links"].get("Drachenfeuer|2001") for it in ha if it["role"] == "assistant" and it["status"] == "complete"]
       == [f"/movie/{X}"], "Verlauf A: Links an der fertigen Antwort")
pruefe(all(it["links"] == {} for it in ha if it["role"] == "user" or it["status"] != "complete"),
       "Verlauf: Fragen und laufende Antworten ohne Links")
pruefe(all("Drachenfeuer|2001" not in it["links"] for it in hb), "Verlauf B: gesperrter Titel ohne Link")
ereignis = json.loads(main._chat_fertig(A, zeile_a)[len("data: "):])
pruefe(ereignis.get("done") is True and ereignis["links"].get("Drachenfeuer|2001") == f"/movie/{X}",
       "Ende des Stroms: done mit Links")
ereignis = json.loads(main._chat_fertig(A, halb_id)[len("data: "):])
pruefe(ereignis == {"done": True, "links": {}}, "laufende Antwort: done ohne Links")

with get_session() as s:
    s.add(ChatPreload(user_id=B, prompt_key="k1", prompt="Was heute?", answer=TEXT, created_at=datetime.utcnow()))
    s.commit()
r = cb.post("/chat/preload/use", json={"key": "k1", "prompt": "Was heute?"})
pruefe(r.status_code == 200 and r.json()["links"].get("Sternenstaub|1990") == f"/movie/{M2}"
       and "Drachenfeuer|2001" not in r.json()["links"], f"Vorlauf: Links nach Sicht von B ({r.status_code})")

print("[Warnung bei Ausfall des Hauptmodells]")
pruefe(ki_protokoll.warnung() is None, "ohne Hauptmodell keine Warnung")
settings.speichern("llm", {"provider": "nvidia", "url": "https://integrate.api.nvidia.com/v1",
                           "api_key": "nvapi-test-0123456789abcdef", "model": "haupt/modell",
                           "context_tokens": 65536})


def zeile(modell="haupt/modell", rolle="haupt", ok=False, art="http_404", vor_min=0):
    with get_session() as s:
        s.add(LlmAufruf(zeit=datetime.utcnow() - timedelta(minutes=vor_min), aufgabe="chat", rolle=rolle,
                        anbieter="nvidia", modell=modell, ok=ok, fehlerart="" if ok else art))
        s.commit()


zeile(ok=True, vor_min=60)
zeile(vor_min=50)
zeile(vor_min=40)
pruefe(ki_protokoll.warnung() is None, "2 Fehler in Folge: noch keine Warnung")
zeile(art="abgebrochen", vor_min=35)
pruefe(ki_protokoll.warnung() is None, "Abbruch durch den Nutzer zaehlt nicht als Fehler")
zeile(art="zeitueberschreitung", vor_min=30)
w = ki_protokoll.warnung()
pruefe(w is not None and w["in_folge"] == 3 and w["modell"] == "haupt/modell" and w["fehlerart"] == "http_404",
       f"3 Fehler in Folge: Warnung ({w and (w['in_folge'], w['fehlerart'])})")
pruefe(w is not None and not w["rueckfall_eingerichtet"] and w["rueckfall_ok"] == 0, "ohne Rueckfall eingerichtet")
settings.speichern("llm_fallback", {"provider": "arliai", "url": "https://api.arliai.com/v1",
                                    "api_key": "arli-test-0123456789abcdef", "model": "rueck",
                                    "context_tokens": 32768})
zeile(modell="rueck", rolle="rueckfall", ok=True, vor_min=29)
zeile(modell="rueck", rolle="rueckfall", ok=True, vor_min=200)    # vor der Serie: zaehlt nicht
w = ki_protokoll.warnung()
pruefe(w is not None and w["rueckfall_eingerichtet"] and w["rueckfall_ok"] == 1,
       f"Rueckfall seit Beginn der Serie: 1 ({w and w['rueckfall_ok']})")
pruefe(ki_protokoll.warnung(nur_ob=True) is not None, "Kurzform fuer /auth/me")
pruefe(ca.get("/auth/me").json().get("ki_warnung") is True, "/auth/me: Admin sieht die Warnung")
pruefe(cb.get("/auth/me").json().get("ki_warnung") is False, "/auth/me: andere sehen nichts")
r = ca.get("/admin/ki-warnung")
pruefe(r.status_code == 200 and r.json()["warnung"]["in_folge"] == 3, "/admin/ki-warnung fuer Admins")
pruefe(cb.get("/admin/ki-warnung").status_code == 403, "/admin/ki-warnung: 403 fuer andere")
settings.speichern("llm", dict(settings.get("llm"), model="neues/modell"))
pruefe(ki_protokoll.warnung() is None, "nach Modellwechsel zaehlen die alten Fehler nicht")
settings.speichern("llm", dict(settings.get("llm"), model="haupt/modell"))
zeile(ok=True, vor_min=1)
pruefe(ki_protokoll.warnung() is None, "ein Erfolg beendet die Serie")
with get_session() as s:
    s.exec(delete(LlmAufruf))
    s.commit()
for i in range(60):
    zeile(vor_min=100 - i)
w = ki_protokoll.warnung()
pruefe(w is not None and w["in_folge"] == 50 and w["mehr"], "lange Serie: gedeckelt bei 50 mit 'mehr'")

print("[Stimmungssuche: Verneintes vor der Suche heraus]")
for frage, soll in (("Raub, aber kein Krimi", "Raub"), ("Komödie ohne Krieg", "Komödie"),
                    ("I don't want horror", "I do"), ("etwas Lustiges", "etwas Lustiges"),
                    ("a cozy movie, no horror please", "a cozy movie")):
    pruefe(R.ohne_verneintes(frage) == soll, f"{frage!r} -> {R.ohne_verneintes(frage)!r}")
pruefe(not R.hat_inhalt("bitte") and not R.hat_inhalt("ein Film, aber") and R.hat_inhalt("Raub"),
       "hat_inhalt: Fuellwoerter zaehlen nicht")

gesucht = []
echt_suche = R.search_by_text


def mitschreiben(text, *a, **kw):
    gesucht.append(text)
    return echt_suche(text, *a, **kw)


R.search_by_text = mitschreiben
d = ca.get("/recommendations/mood", params={"q": "etwas im Weltraum, aber kein Krimi"}).json()
pruefe(gesucht and "krimi" not in gesucht[-1].lower() and "weltraum" in gesucht[-1].lower(),
       f"gesucht wird ohne den Krimi ({gesucht[-1] if gesucht else None!r})")
pruefe(d["results"] and all("Krimi" not in (it.get("genres") or []) for it in d["results"]),
       "kein Krimi in den Treffern")
pruefe(d["nach_profil"] is False, "mit Suchwort: nicht nach Geschmack")

gesucht.clear()
d = ca.get("/recommendations/mood", params={"q": "bitte keinen Krimi"}).json()
pruefe(not gesucht, "nur Ausschluss: keine Vektorsuche")
pruefe(d["nach_profil"] is True and d["results"], f"nach Geschmack: {len(d['results'])} Titel")
pruefe(all("Krimi" not in (it.get("genres") or []) for it in d["results"]), "nach Geschmack: ohne Krimi")
pruefe(all(it.get("relevanz") is None for it in d["results"]), "nach Geschmack: keine Prozentzahl")
pruefe(d["hinweis"].startswith("Ohne das Ausgeschlossene"), f"Hinweis: {d['hinweis']!r}")

# Rueckfall: nichts ueber der Schwelle -> naechste Treffer, ohne Zahl.
echt_skala = R.skala
R.skala = lambda *a, **k: dict(echt_skala(), mood_min=9.0)
d = ca.get("/recommendations/mood", params={"q": "etwas mit Tieren im Zoo"}).json()
pruefe(d["ungefaehr"] is True and d["results"], f"ungefaehr: {len(d['results'])} Titel statt 0")
pruefe(all(it.get("relevanz") is None for it in d["results"]), "ungefaehr: keine Prozentzahl")
pruefe(d["hinweis"].startswith("Nichts trifft das genau"), f"Hinweis: {d['hinweis']!r}")
d = client(A, "en").get("/recommendations/mood", params={"q": "something with animals at the zoo"}).json()
pruefe(d["hinweis"].startswith("Nothing matches this exactly"), f"englischer Hinweis: {d['hinweis']!r}")
R.skala = echt_skala
d = ca.get("/recommendations/mood", params={"q": "etwas mit Tieren im Zoo"}).json()
pruefe(d["ungefaehr"] is False and d["hinweis"] == "", "mit Treffern ueber der Schwelle: kein Hinweis")
d = ca.get("/recommendations/mood", params={"q": "Weltraum"}).json()
pruefe(d["ungefaehr"] is False and d["results"], "Weltraum: Treffer ueber der Schwelle")
# Alles Passende gesehen: Vorschlaege bleiben ungesehen, der Hinweis sagt es.
from database import SeriesProgress, WatchState  # noqa: E402
WELTRAUM = [it["movie_id"] for it in d["results"]]
with get_session() as s:
    for mid in WELTRAUM:
        if mid == S1:
            sp = s.get(SeriesProgress, (A, S1))
            sp.state = "completed"
            s.add(sp)
        else:
            ws = s.get(WatchState, (A, mid)) or WatchState(user_id=A, movie_id=mid)
            ws.played = True
            s.add(ws)
    s.commit()
d = ca.get("/recommendations/mood", params={"q": "Weltraum"}).json()
pruefe(d["ungefaehr"] is True and d["results"] and not set(WELTRAUM) & {it["movie_id"] for it in d["results"]},
       f"alles Passende gesehen: ungesehene Ersatztitel ({len(d['results'])})")
pruefe(d["hinweis"].startswith("Was genau dazu passt, hast du schon gesehen"), f"Hinweis: {d['hinweis']!r}")
R.search_by_text = echt_suche

ende()
