"""Test des KI-Protokolls: Erfassen in complete/stream/verbindung_testen,
Auswertung, Aufraeumen, Endpunkt geschuetzt."""
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta

ordner = tempfile.mkdtemp(prefix="kiprot-")
os.environ["CINEMATEKAI_DATA"] = ordner
os.environ["CINEMATEKAI_CONFIG"] = os.path.join(ordner, "keine.yaml")
os.environ["ANONYMIZED_TELEMETRY"] = "False"
sys.path.insert(0, os.environ.get("CINEMATEKAI_TEST_BACKEND") or os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "backend"))

import httpx  # noqa: E402

from database import init_db, get_session, LlmAufruf  # noqa: E402
init_db()
import ki_protokoll  # noqa: E402
import llm_client  # noqa: E402
import settings  # noqa: E402
from sqlmodel import select  # noqa: E402

fehler = []


def pruefe(ok, text):
    print(("  ok    " if ok else "  FEHLER ") + text)
    if not ok:
        fehler.append(text)


def zeilen():
    with get_session() as s:
        return s.exec(select(LlmAufruf).order_by(LlmAufruf.id)).all()


SCHLUESSEL = "nvapi-geheim-0123456789abcdefWXYZ"
settings.speichern("llm", {"provider": "nvidia", "url": "https://integrate.api.nvidia.com/v1",
                           "api_key": SCHLUESSEL, "model": "nvidia/nemotron", "context_tokens": 65536})
settings.speichern("llm_fallback", {"provider": "arliai", "url": "https://api.arliai.com/v1",
                                    "api_key": "arli-0123456789abcdef", "model": "DeepSeek",
                                    "context_tokens": 32768})

req = httpx.Request("POST", "https://integrate.api.nvidia.com/v1/chat/completions")


def complete_nachgestellt(v, a, model, messages, **kw):
    if v.anbieter == "nvidia":
        time.sleep(0.05)
        raise httpx.ReadTimeout(f"timed out (Schluessel {SCHLUESSEL})", request=req)
    llm_client._nutzung.wert = {"ein": 13800, "aus": 2100}
    return '{"ok": true}'


llm_client._complete_mit = complete_nachgestellt

print("[complete: Kurator mit Ausfall und Rueckfall]")
llm_client.complete([{"role": "user", "content": "x"}], max_tokens=51000, aufgabe="kurator")
z = zeilen()
pruefe(len(z) == 2, f"zwei Zeilen ({len(z)})")
pruefe((z[0].aufgabe, z[0].rolle, z[0].ok, z[0].fehlerart) == ("kurator", "haupt", False, "zeitueberschreitung"),
       f"Haupt: Zeitueberschreitung ({z[0].aufgabe}, {z[0].rolle}, {z[0].ok}, {z[0].fehlerart})")
pruefe(SCHLUESSEL not in z[0].fehlertext and "•••" in z[0].fehlertext, "Schluessel im Fehlertext unkenntlich")
pruefe(z[0].dauer_ms >= 40, f"Dauer erfasst ({z[0].dauer_ms} ms)")
pruefe((z[1].rolle, z[1].ok, z[1].tokens_ein, z[1].tokens_aus) == ("rueckfall", True, 13800, 2100),
       f"Rueckfall ok mit Token-Zahlen ({z[1].rolle}, {z[1].ok}, {z[1].tokens_ein}, {z[1].tokens_aus})")

print("[complete: Hauptmodell ok]")
def complete_ok(v, a, model, messages, **kw):
    llm_client._nutzung.wert = {"ein": 500, "aus": 80}
    return "Text"
llm_client._complete_mit = complete_ok
llm_client.complete([{"role": "user", "content": "x"}], aufgabe="begruendung")
z = zeilen()[-1]
pruefe((z.aufgabe, z.rolle, z.ok, z.modell, z.tokens_aus) == ("begruendung", "haupt", True, "nvidia/nemotron", 80),
       "Begruendung ok protokolliert")

print("[stream: Chat ok mit erstem Wort]")
def strom_ok(v, a, model, messages, **kw):
    time.sleep(0.05)   # Windows misst in 15,6-ms-Schritten: mit 30 ms kam unter Last 16 heraus
    yield "Hallo"
    yield " Welt"
llm_client._stream_mit = strom_ok
text = "".join(llm_client.stream([{"role": "user", "content": "x"}], aufgabe="chat"))
z = zeilen()[-1]
pruefe(text == "Hallo Welt" and (z.aufgabe, z.rolle, z.ok) == ("chat", "haupt", True), "Chat ok")
pruefe(z.erstes_wort_ms is not None and z.erstes_wort_ms >= 20, f"erstes Wort erfasst ({z.erstes_wort_ms} ms)")

print("[stream: Hauptmodell schweigt, Rueckfall antwortet]")
def strom_ausfall(v, a, model, messages, **kw):
    if v.anbieter == "nvidia":
        raise httpx.ReadTimeout("still", request=req)
    yield "Antwort von ArliAI"
llm_client._stream_mit = strom_ausfall
text = "".join(llm_client.stream([{"role": "user", "content": "x"}], aufgabe="chat"))
z = zeilen()[-2:]
pruefe(text == "Antwort von ArliAI", "Rueckfall liefert den Text")
pruefe([(x.rolle, x.ok, x.fehlerart) for x in z] == [("haupt", False, "zeitueberschreitung"), ("rueckfall", True, "")],
       f"Haupt-Ausfall + Rueckfall erfasst ({[(x.rolle, x.ok, x.fehlerart) for x in z]})")

print("[stream: Aufrufer bricht ab]")
llm_client._stream_mit = strom_ok
gen = llm_client.stream([{"role": "user", "content": "x"}], aufgabe="chat")
next(gen)
gen.close()
z = zeilen()[-1]
pruefe((z.ok, z.fehlerart) == (False, "abgebrochen"), f"Abbruch erfasst ({z.ok}, {z.fehlerart})")

print("[Verbindungstest]")
llm_client._complete_mit = complete_ok
llm_client.verbindung_testen(settings.get("llm"))
z = zeilen()[-1]
pruefe((z.aufgabe, z.rolle, z.ok) == ("test", "test", True), "Test erfasst")

print("[Auswertung]")
zf = ki_protokoll.zusammenfassung(30)
pruefe(zf["aufrufe"] == len(zeilen()), f"Anzahl ({zf['aufrufe']})")
pruefe(zf["fehler"] == 3 and zf["rueckfall"] == 2, f"Fehler 3, Rueckfall 2 ({zf['fehler']}, {zf['rueckfall']})")
kur = [g for g in zf["je_aufgabe"] if g["aufgabe"] == "kurator" and g["rolle"] == "haupt"][0]
pruefe(kur["quote"] == 0 and kur["anzahl"] == 1, f"Kurator-Haupt Quote 0 % ({kur})")
chat = [g for g in zf["je_aufgabe"] if g["aufgabe"] == "chat" and g["rolle"] == "haupt"][0]
pruefe(chat["anzahl"] == 3 and chat["ok"] == 1 and chat["erstes_wort_median_s"] is not None,
       f"Chat-Haupt 3 Versuche, 1 ok ({chat})")
arten = {(f["modell"], f["fehlerart"]): f["anzahl"] for f in zf["fehlerarten"]}
pruefe(arten.get(("nvidia/nemotron", "zeitueberschreitung")) == 2, f"Fehlerarten ({arten})")
pruefe(len(zf["letzte_fehler"]) == 3 and zf["letzte_fehler"][0]["fehlerart"] == "abgebrochen",
       "letzte Fehler, neuester zuerst")
pruefe(len(zf["je_tag"]) == 1 and zf["je_tag"][0]["anzahl"] == zf["aufrufe"], "je Tag")

print("[Auswertung der Antwort]")
llm_client._complete_mit = complete_nachgestellt          # NVIDIA faellt aus, ArliAI antwortet
llm_client.complete([{"role": "user", "content": "x"}], aufgabe="kurator")
ki_protokoll.auswertung("kurator", False, "kein_json")
z = zeilen()[-1]
pruefe((z.rolle, z.ok, z.fehlerart, z.modell, z.anbieter) == ("auswertung", False, "kein_json", "DeepSeek", "arliai"),
       f"unbrauchbar, beim Rueckfall-Modell gebucht ({z.rolle}, {z.ok}, {z.fehlerart}, {z.modell}, {z.anbieter})")
llm_client._complete_mit = complete_ok
llm_client.complete([{"role": "user", "content": "x"}], aufgabe="kurator")
ki_protokoll.auswertung("kurator", True)
z = zeilen()[-1]
pruefe((z.rolle, z.ok, z.modell) == ("auswertung", True, "nvidia/nemotron"), "brauchbar, beim Hauptmodell gebucht")
zf2 = ki_protokoll.zusammenfassung(30)
alle = zeilen()
pruefe(zf2["aufrufe"] == sum(1 for x in alle if x.rolle != "auswertung"), "Bewertungen zaehlen nicht als Aufrufe")
pruefe(zf2["unbrauchbar"] == 1, f"1 unbrauchbare Antwort ({zf2['unbrauchbar']})")
bew = [g for g in zf2["je_aufgabe"] if g["rolle"] == "auswertung"]
pruefe(len(bew) == 2 and {g["modell"] for g in bew} == {"DeepSeek", "nvidia/nemotron"}, "Bewertung je Modell gruppiert")

print("[Aufraeumen]")
with get_session() as s:
    s.add(LlmAufruf(zeit=datetime.utcnow() - timedelta(days=200), aufgabe="alt"))
    s.commit()
vorher = len(zeilen())
weg = ki_protokoll.aufraeumen()
pruefe(weg == 1 and len(zeilen()) == vorher - 1, f"alte Zeile entfernt ({weg})")

print("[Erfassen stoert nie]")
original = ki_protokoll.erfassen
def kaputt(**kw):
    raise RuntimeError("DB weg")
ki_protokoll.erfassen = kaputt
try:
    r = llm_client.complete([{"role": "user", "content": "x"}], aufgabe="begruendung")
    pruefe(r == "Text", "Antwort kommt trotz kaputtem Protokoll")
finally:
    ki_protokoll.erfassen = original

print(f"\n{len(fehler)} Fehler")
sys.exit(1 if fehler else 0)
