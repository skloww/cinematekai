"""Test Paket 11 (12/2026): Englisch und Assistent aus dem Nachtest vom 03.12.2026.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_paket11.py

Geprueft:
  * Tagesauswahl: die zweite Sprache uebernimmt die Titel der ersten; KI-Saetze
    erst nach der Uebersetzung (nie in der falschen Sprache); "Neuer Vorschlag"
    in beiden Sprachen; eine neue Auswahl verwirft die andere Sprache
  * "Fehlt in deiner Sammlung": dasselbe
  * Chat: Frage nach deutschem Ton filtert Treffer und Katalog, die alte feste
    Zahl ist aus dem Prompt; interne Begriffe werden ersetzt, satzweise
"""
import _aufbau  # noqa: E402
from _aufbau import (pruefe, ende, starten, BACKEND, M2, M3, M4, M5, M9, M10)

import json  # noqa: E402
from datetime import datetime  # noqa: E402

jf, ids = starten()
A, B = ids["A"], ids["B"]

from database import Movie, RecommendationCache, get_session  # noqa: E402
import recommendations as R  # noqa: E402
import missing  # noqa: E402
import uebersetzen  # noqa: E402
import chat_engine  # noqa: E402

heute = datetime.utcnow().strftime("%Y-%m-%d")
de_key, en_key = R._daily_key(A, heute, "de"), R._daily_key(A, heute, "en")


def zeile(key):
    with get_session() as s:
        r = s.get(RecommendationCache, key)
        return json.loads(r.payload_json) if r else None


def schreiben(key, payload):
    with get_session() as s:
        s.merge(RecommendationCache(key=key, payload_json=json.dumps(payload), created_at=datetime.utcnow()))
        s.commit()


def loeschen(*keys):
    with get_session() as s:
        for k in keys:
            r = s.get(RecommendationCache, k)
            if r:
                s.delete(r)
        s.commit()


# Uebersetzung ohne Modell nachgestellt, Hintergrund sofort.
aufrufe = []
uebersetzen.im_hintergrund = lambda schluessel, arbeit: (arbeit(), True)[1]
modell_da = {"ja": False}


def falsches_modell(liste, ziel):
    aufrufe.append((list(liste), ziel))
    return [f"[{ziel}] {t}" for t in liste] if modell_da["ja"] else None


uebersetzen.uebersetzen = falsches_modell

fod = dict(R._hydrate([{"movie_id": M3, "score": 1.0}])[0], curator_reason="KI: Herzklopfen passt.")
them = [dict(x, curator_reason=f"KI: {x['name']}.") for x in R._hydrate(
    [{"movie_id": M5, "score": 0.9}, {"movie_id": M9, "score": 0.8}])]
ausr = [dict(R._hydrate([{"movie_id": M10, "score": 0.7}])[0], curator_reason="KI: raus aus der Blase.",
             exploration_reason="KI: raus aus der Blase.", blase=True)]
quelle = {"generated_at": "2026-12-08T03:00:00", "film_of_day": fod, "thematic": them,
          "exploration": ausr, "reason": "Mechanisch deutsch.", "llm_reason": "KI: Herzklopfen passt.",
          "ranking": [{"movie_id": M3, "grund": "KI: Herzklopfen passt."},
                      {"movie_id": M5, "grund": "KI: Tierpark."},
                      {"movie_id": M9, "grund": "KI: Mondbasis."}],
          "shown_ids": [M3], "curated": True, "kuratiert": True}

print("[Tagesauswahl: Englisch uebernimmt]")
schreiben(de_key, quelle)
en = R.daily_for(A, sprache="en")
pruefe(en["film_of_day"]["movie_id"] == M3, "gleicher Film des Tages")
pruefe([t["movie_id"] for t in en["thematic"]] == [M5, M9], "gleiche weitere Vorschlaege")
pruefe(en.get("kuratiert") is True and en.get("uebernommen_aus") == "de", "kuratiert, aus Deutsch uebernommen")
pruefe(en.get("llm_reason") is None and all(t.get("curator_reason") is None for t in en["thematic"]),
       "ohne Uebersetzung keine deutschen KI-Saetze")
pruefe(all(e.get("grund") is None for e in en["ranking"]), "Rangliste ohne deutsche Saetze")
pruefe(en["reason"] != "Mechanisch deutsch." and en["reason"], f"mechanische Begruendung neu ({en['reason'][:50]})")
pruefe(en["exploration"][0]["exploration_reason"] and "KI:" not in en["exploration"][0]["exploration_reason"],
       "Ausreisser mit mechanischem Text")
pruefe(aufrufe and aufrufe[-1][1] == "en" and len(aufrufe[-1][0]) == 4,
       f"Uebersetzung angestossen ({len(aufrufe[-1][0]) if aufrufe else 0} Saetze)")
pruefe(zeile(de_key)["llm_reason"] == "KI: Herzklopfen passt.", "deutsche Auswahl unveraendert")

loeschen(en_key)
modell_da["ja"] = True
en = R.daily_for(A, sprache="en")
pruefe(en.get("llm_reason") == "[en] KI: Herzklopfen passt.", "Film des Tages: uebersetzter KI-Satz")
pruefe([t.get("curator_reason") for t in en["thematic"]] == ["[en] KI: Tierpark.", "[en] KI: Mondbasis."],
       "weitere Vorschlaege uebersetzt")
pruefe(en["exploration"][0]["exploration_reason"] == "[en] KI: raus aus der Blase.", "Ausreisser uebersetzt")
pruefe(en.get("ki_uebersetzt") is True, "Marke ki_uebersetzt")
n = len(aufrufe)
R.daily_for(A, sprache="en")
pruefe(len(aufrufe) == n, "zweiter Aufruf: kein neuer Modellaufruf")

print("[Tagesauswahl: Neuer Vorschlag in beiden Sprachen]")
neu = R._rotate_curated(A, de_key, "de")
pruefe(neu and neu["film_of_day"]["movie_id"] == M5, "Deutsch: naechster aus der Rangliste")
en = zeile(en_key)
pruefe(en["film_of_day"]["movie_id"] == M5, "Englisch zeigt denselben neuen Film")
pruefe(en.get("llm_reason") == "[en] KI: Tierpark.", "mit dem englischen Satz aus der Rangliste")
pruefe(M5 not in [t["movie_id"] for t in en["thematic"]], "neuer Film nicht doppelt in der Reihe")

print("[Tagesauswahl: neue Auswahl verwirft die andere Sprache]")
# Ohne Rangliste rechnet "Neuer Vorschlag" neu (mit Rangliste: naechster Titel, oben).
de = zeile(de_key)
de["ranking"] = []
schreiben(de_key, de)
R.daily_for(A, use_cache=False, sprache="de")
pruefe(zeile(en_key) is None, "Englisch verworfen, uebernimmt beim naechsten Aufruf")
en = R.daily_for(A, sprache="en")
de = zeile(de_key)
pruefe(en["film_of_day"]["movie_id"] == de["film_of_day"]["movie_id"], "danach wieder gleich")
loeschen(de_key, en_key)
en = R.daily_for(A, sprache="en")
de = R.daily_for(A, sprache="de")
pruefe(de.get("uebernommen_aus") == "en" and de["film_of_day"]["movie_id"] == en["film_of_day"]["movie_id"],
       "auch andersherum: Deutsch uebernimmt Englisch")

print("[Fehlt in deiner Sammlung]")
fk_de, fk_en = missing._cache_key(A, "de"), missing._cache_key(A, "en")
items = [{"tmdb_id": 901, "title": "Ferner Film", "year": 2001, "because": ["Sternenstaub"],
          "reason": "KI: passt zu Sternenstaub."},
         {"tmdb_id": 902, "title": "Noch einer", "year": 2002, "because": [], "reason": "KI: noch einer."}]
schreiben(fk_de, {"generated_at": "2026-12-07T03:00:00", "curated": True, "items": items,
                  "texte_sprache": "de", "sicht_geprueft": True})
modell_da["ja"] = False
f_en = missing.missing_for(A, "en")
pruefe([it["tmdb_id"] for it in f_en["items"]] == [901, 902], "gleiche Titel")
pruefe(f_en["items"][0]["reason"] == "Fans of “Sternenstaub” often like it too."
       and "KI:" not in f_en["items"][1]["reason"], "ohne Uebersetzung neutrale englische Saetze")
loeschen(fk_en)
modell_da["ja"] = True
missing.missing_for(A, "en")          # uebernimmt, Uebersetzung im Hintergrund
f_en = missing.missing_for(A, "en")
pruefe([it["reason"] for it in f_en["items"]] == ["[en] KI: passt zu Sternenstaub.", "[en] KI: noch einer."],
       "uebersetzte KI-Saetze beim naechsten Aufruf")
pruefe(zeile(fk_en).get("uebernommen_aus") == "de", "Zeile als uebernommen markiert")
missing.compute(A, "de")
pruefe(zeile(fk_en) is None, "neue deutsche Liste verwirft die englische")

print("[Chat: deutscher Ton]")
pruefe(chat_engine._ton_gefragt("Eine lustige Komödie auf Deutsch?") == "de", "„auf Deutsch“ erkannt")
pruefe(chat_engine._ton_gefragt("mit deutschem Ton bitte") == "de", "„deutschem Ton“ erkannt")
pruefe(chat_engine._ton_gefragt("something with German audio") == "de", "„German audio“ erkannt")
pruefe(chat_engine._ton_gefragt("ein deutscher Film") is None, "„deutscher Film“ ist keine Tonfrage")
with get_session() as s:
    for mid in (M2, M9, M10):
        m = s.get(Movie, mid)
        m.audio_languages = "de,en"
        s.add(m)
    for mid in (M3, M4, M5):
        m = s.get(Movie, mid)
        m.audio_languages = "en"
        s.add(m)
    s.commit()
kat = chat_engine._catalog_block(A, ton="de")
pruefe("nur Titel mit deutscher Tonspur" in kat and "| Sternenstaub |" in kat and "| Herzklopfen |" not in kat,
       "Katalog nur mit deutschem Ton")
pruefe("| Herzklopfen |" in chat_engine._catalog_block(A), "ohne Tonfrage voller Katalog")
treffer = chat_engine._retrieve_context("Liebe im Weltraum", A, "de", ton="de")
pruefe(treffer and all(chat_engine._hat_ton(t["sprachen"], "de") for t in treffer),
       f"Treffer nur mit deutschem Ton ({len(treffer)})")
p = chat_engine._build_system_prompt(A, "Ein Liebesfilm auf Deutsch?", "de")
pruefe("Von 450 Filmen" not in p and "nur 65 deutschen Ton" not in p, "alte feste Zahl ist weg")
pruefe("sag nie," in p and "keinen deutschen Ton" in p, "Regel: nichts ueber unsichtbare Tonspuren behaupten")
pruefe("Kurzinhalt (nur Titel mit deutscher Tonspur)" in p, "Trefferliste sagt, dass sie gefiltert ist")
pruefe("(nur Titel mit deutscher Tonspur)" not in chat_engine._build_system_prompt(A, "Ein Liebesfilm?", "de")
       .rsplit("<bibliothek>", 1)[-1], "ohne Tonfrage kein Hinweis")
g = chat_engine._build_system_prompt(A, "Was sollen wir heute schauen, auf Deutsch?", "de", mit=[B])
zeilen = [z for z in g.rsplit("<bibliothek>", 1)[-1].split("</bibliothek>", 1)[0].splitlines()
          if z.startswith(("Film | ", "Serie | "))]
pruefe(zeilen and all("| de" in z or ",de" in z for z in zeilen), "Gruppe: nur Titel mit deutschem Ton")
pruefe("Passt euch allen am besten" in g and "bis zu drei Titel" in g, "Gruppe: neuer Abschnitt, mehrere Vorschlaege")

print("[Chat: interne Begriffe]")
s_ = chat_engine.interne_begriffe_saeubern
pruefe(s_("Weitere Komödien, die im Suchergebnis auftauchen, sind lang.")
       == "Weitere Komödien, die in deiner Sammlung auftauchen, sind lang.", "„im Suchergebnis“")
pruefe(s_("Aus der Bestenliste für die Gruppe passt X.") == "Aus der gemeinsamen Auswahl passt X.",
       "„Aus der Bestenliste für die Gruppe“")
pruefe("Bestenliste" not in s_("Die Bestenliste für die Gruppe ist kurz."), "„Die Bestenliste“ am Satzanfang")
pruefe(s_("Das ist ein gemeinsamen Match.") == "Das ist ein gemeinsamen Treffer.", "„gemeinsamen Match“")
pruefe(s_("Pick one from the search results.") == "Pick one from your library.", "englisch „search results“")
pruefe(s_("Nichts Internes hier.") == "Nichts Internes hier.", "normaler Text bleibt")
fertig, rest = chat_engine._fertige_saetze("Erster Satz. Zweiter im Such")
pruefe(fertig == "Erster Satz. " and rest == "Zweiter im Such", "satzweise: angefangener Satz wartet")
fertig, rest = chat_engine._fertige_saetze("x " * 200)
pruefe(fertig and len(rest) <= 60, "lange Zeile ohne Punkt wird trotzdem geschrieben")
cron = (BACKEND / "cron.py").read_text(encoding="utf-8")
pruefe("interne_begriffe_saeubern" in cron, "vorberechnete Antworten werden auch gesaeubert")

print("[Oberflaeche]")
ki = (BACKEND.parent / "frontend/src/lib/i18n/kiprotokoll.js").read_text(encoding="utf-8")
pruefe(ki.count("aufgabe_uebersetzung") == 2, "KI-Protokoll kennt die Aufgabe Uebersetzung (de/en)")

ende()
