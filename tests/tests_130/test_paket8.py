"""Test Paket 8 (03.12.2026): Startseiten-Redesign.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_paket8.py

Geprueft:
  * texte.begruendung_saeubern: Listennamen aus der Kurator-Anfrage
    ("(Herz-Liste)", "(heart list)", "(Herz)") fallen weg, Filmtitel in
    Klammern ("(Schindlers Liste)") und Jahreszahlen bleiben
  * Kurator-Prompt: Laengenvorgabe, Verbot der Listennamen, "steht schon in
    der Sammlung"; englische Fassung ohne "deutsche"
  * Kurator-Antwort (Modell nachgestellt): Begruendungen gesaeubert
  * mit_passung: Passung am Film des Tages und den Vorschlaegen, ohne
    Aehnlichkeit kein Feld, Eingabe (Zwischenspeicher) unveraendert,
    gespeicherte KI-Saetze gesaeubert
  * woche_mit_passung: echte Passung statt fester 50, ohne Aehnlichkeit None
  * Endpunkte /recommendations/daily und /recommendations/weekly-series
  * Oberflaeche: neue Texte in beiden Sprachen, Aufbau der Startseite,
    Kopfzeile ohne "Chat", Chat-Fenster im Layout
"""
import _aufbau  # noqa: E402
from _aufbau import (pruefe, ende, starten, client, BACKEND, JA, JB, JC, M2, M3, S1)

import json  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402

jf, ids = starten({
    (JA, M2): {"Played": True, "PlayCount": 1, "LastPlayedDate": "2025-06-01T20:00:00Z", "Rating": 9},
    (JB, M3): {"Played": False},
})
A, B, C = ids["A"], ids["B"], ids["C"]

import curator  # noqa: E402
import embeddings  # noqa: E402
import recommendations as R  # noqa: E402
import texte  # noqa: E402
from user_profile import build_profile  # noqa: E402

print("[Begruendungen saeubern]")
f = texte.begruendung_saeubern
pruefe(f("Du liebst den ersten Teil (Herz-Liste) und suchst genau diesen Mix.")
       == "Du liebst den ersten Teil und suchst genau diesen Mix.", "(Herz-Liste) weg")
pruefe(f("Passt zu Inception (auf deiner Lieblingsfilme-Liste) und Avatar.")
       == "Passt zu Inception und Avatar.", "(auf deiner Lieblingsfilme-Liste) weg")
pruefe(f("You loved the first one (heart list) and this delivers.")
       == "You loved the first one and this delivers.", "(heart list) weg")
pruefe(f("Du magst Matrix (Herz) , also das hier.") == "Du magst Matrix, also das hier.",
       "(Herz) weg, kein Leerzeichen vor dem Komma")
pruefe(f("Wie Spielbergs Drama (Schindlers Liste) – nur leiser.")
       == "Wie Spielbergs Drama (Schindlers Liste) – nur leiser.", "(Schindlers Liste) bleibt")
pruefe(f("Ein Film (2003) mit Herz und Verstand.") == "Ein Film (2003) mit Herz und Verstand.",
       "Jahreszahl und 'mit Herz' im Satz bleiben")
pruefe(f(None) == "" and f("") == "", "leer bleibt leer")

print("[Kurator-Prompt]")
de = curator.instructions("de")
en = curator.instructions("en")
pruefe("hoechstens 220 Zeichen" in de and "hoechstens 140 Zeichen" in de, "Laengenvorgabe im Prompt")
pruefe('"Herz-Liste"' in de and "Listennamen" in de, "Listennamen verboten")
pruefe("stehen schon in seiner Sammlung" in de and "fehle in der Sammlung" in de,
       "nie 'fehlt in der Sammlung'")
pruefe("deutsche" not in en and "ein bis zwei Saetze" in en, "englische Fassung ohne 'deutsche'")

print("[Kurator-Antwort, Modell nachgestellt]")
gesehen_prompt = {}


def antwort(messages, max_tokens, **kw):
    text = messages[-1]["content"]
    gesehen_prompt["text"] = text
    zeilen = re.findall(r"(?m)^(\d+) \| ([^|(]+?)(?: \(\d{4}\))? \|", text)
    k = [(nr, name.strip()) for nr, name in zeilen][:6]
    assert len(k) >= 6, f"zu wenig Kandidaten im Prompt: {len(k)}"
    e = lambda i, grund: {"nr": int(k[i][0]), "titel": k[i][1], "grund": grund}  # noqa: E731
    return json.dumps({
        "film_des_tages": e(0, "Du liebst den ersten Teil (Herz-Liste) und suchst genau diesen Mix."),
        "thematisch": [e(1, "Leiser Abend (heart list)."), e(2, "Spannend."), e(3, "Warm (Herz) .")],
        "ausreisser": e(4, "Mal was anderes (auf deiner Lieblingsfilme-Liste)."),
        "rangliste": [e(5, "Auch gut (Herz-Liste).")],
    })


alt_complete = curator.complete_with_retry
curator.complete_with_retry = antwort
try:
    erg = curator.curate(C, build_profile(C), set(), set(), "de")
finally:
    curator.complete_with_retry = alt_complete
pruefe(erg is not None, "Kurator liefert eine Auswahl")
if erg:
    texte_alle = [erg["film_of_day"].get("curator_reason")] \
        + [x.get("curator_reason") for x in erg["thematic"]] \
        + [x.get("exploration_reason") for x in erg["exploration"]] \
        + [x.get("grund") for x in erg["ranking"]]
    pruefe(all(t and "Herz" not in t and "heart" not in t and "Liste" not in t for t in texte_alle),
           f"alle Begruendungen gesaeubert ({texte_alle})")
    pruefe(erg["film_of_day"]["curator_reason"] == "Du liebst den ersten Teil und suchst genau diesen Mix.",
           "Film des Tages: Satz sonst unveraendert")
pruefe("hoechstens 140 Zeichen" in gesehen_prompt.get("text", ""), "Regel steht in der echten Anfrage")

print("[mit_passung]")
sims = embeddings.profile_all_similarities(A)
mit_aehnl = [mid for mid in (M2, M3) if mid in sims]
pruefe(bool(sims), "Profil-Aehnlichkeiten fuer A vorhanden")
roh = {
    "film_of_day": {"movie_id": M3, "name": "Herzklopfen", "match_score": 50},
    "thematic": [{"movie_id": M2, "name": "Sternenstaub", "curator_reason": "Ruhig (Herz-Liste)."}],
    "exploration": [{"movie_id": "ff" * 16, "name": "Unbekannt", "exploration_reason": "Selten."}],
    "llm_reason": "Du liebst den ersten Teil (Herz-Liste) und mehr.",
    "reason": "mechanisch",
}
vorher = json.dumps(roh, sort_keys=True)
out = R.mit_passung(A, roh)
pruefe(json.dumps(roh, sort_keys=True) == vorher, "Eingabe (Zwischenspeicher) unveraendert")
erwartet_fod = embeddings.passung_prozent(sims[M3]) if M3 in sims else None
pruefe(out["film_of_day"].get("match_score") == erwartet_fod,
       f"Film des Tages: echte Passung ({out['film_of_day'].get('match_score')} = {erwartet_fod})")
pruefe(out["thematic"][0].get("match_score") == (embeddings.passung_prozent(sims[M2]) if M2 in sims else None),
       "Vorschlag: echte Passung")
pruefe("match_score" not in out["exploration"][0], "ohne Aehnlichkeit kein Feld (statt erfundener Zahl)")
pruefe(out["llm_reason"] == "Du liebst den ersten Teil und mehr.", "gespeicherter KI-Satz gesaeubert")
pruefe(out["thematic"][0]["curator_reason"] == "Ruhig.", "Vorschlags-Begruendung gesaeubert")
pruefe(out["exploration"][0]["exploration_reason"] == "Selten.", "mechanische Begruendung unveraendert")
pruefe(R.mit_passung(A, None) is None and R.mit_passung(A, {}) == {"film_of_day": None, "thematic": [], "exploration": []},
       "leere Tagesauswahl ueberstanden")

print("[woche_mit_passung]")
w = R.woche_mit_passung(A, {"week": "2026-W49", "series": {"movie_id": S1, "name": "Weltraum-Station"},
                            "match_score": 50, "reason": "x"})
erwartet = embeddings.passung_prozent(sims[S1]) if S1 in sims else None
pruefe(w["match_score"] == erwartet, f"Serie der Woche: echte Passung ({w['match_score']} = {erwartet})")
w2 = R.woche_mit_passung(A, {"week": "2026-W49", "series": {"movie_id": "ee" * 16}, "match_score": 50})
pruefe(w2["match_score"] is None, "ohne Aehnlichkeit None statt 50")
pruefe(R.woche_mit_passung(A, {"week": "x", "series": None, "reason": "r"})["match_score"] is None,
       "ohne Serie None")

print("[Endpunkte]")
ca = client(A)
d = ca.get("/recommendations/daily")
pruefe(d.status_code == 200, f"/recommendations/daily 200 ({d.status_code})")
dj = d.json()
fod = dj.get("film_of_day") or {}
if fod:
    soll = embeddings.passung_prozent(sims[fod["movie_id"]]) if fod["movie_id"] in sims else None
    pruefe(fod.get("match_score") == soll, f"Tagesauswahl mit Passung ({fod.get('match_score')} = {soll})")
else:
    pruefe(False, "Tagesauswahl ohne Film des Tages")
w = ca.get("/recommendations/weekly-series")
pruefe(w.status_code == 200, "/recommendations/weekly-series 200")
wj = w.json()
if wj.get("series"):
    sid = wj["series"]["movie_id"]
    soll = embeddings.passung_prozent(sims[sid]) if sid in sims else None
    pruefe(wj.get("match_score") == soll, f"Woche mit echter Passung ({wj.get('match_score')} = {soll})")
else:
    pruefe(wj.get("match_score") is None, "keine Serie, keine Passung")

print("[Oberflaeche]")
src = Path(BACKEND).parent / "frontend" / "src"
skript = """
const sets = {
  start: ['weiterschauenSubReihen','teilVon','nochMinuten','weiterMitTeil','serieDerWoche','nichtInJellyfin',
          'anfragen','schonAngefragt','laeuft','rausAusDerBlaseSub'],
  karten: ['andererVorschlag','nichtInteressiert','ausblenden60','handlungAuf','handlungZu','prozent','passungProzent'],
  layout: ['assistent','assistentOeffnen','kontoMenue'],
  chatdock: ['grosserChat'],
  film: ['aehnlich1','aehnlich2','aehnlich3'],
  filme: ['treffer1','treffer2','treffer3'],
  serien: ['treffer1','treffer2','treffer3'],
  suche: ['platzhalter','platzhalterLang'],
};
const fehlt = [];
for (const [d, ks] of Object.entries(sets)) {
  const m = await import('./' + d + '.js');
  for (const sp of ['de','en']) for (const k of ks) if (!m.default[sp][k]) fehlt.push(d + '.' + sp + '.' + k);
}
const s = await import('./start.js');
if (/\\{woche\\}/.test(s.default.de.serieDerWoche + s.default.en.serieDerWoche)) fehlt.push('woche-im-etikett');
const b = await import('./bewerten.js');
if (/Quick Start/.test(b.default.de.bannerLos + b.default.en.bannerLos)) fehlt.push('quick-start');
console.log(JSON.stringify(fehlt));
"""
try:
    out = subprocess.run(["node", "--input-type=module", "-e", skript], cwd=src / "lib" / "i18n",
                         capture_output=True, text=True, timeout=60)
    pruefe(out.stdout.strip() == "[]", f"Texte in beiden Sprachen ({out.stdout.strip()} {out.stderr.strip()[:200]})")
except FileNotFoundError:
    print("  (node fehlt - Textpruefung uebersprungen)")

start = (src / "routes" / "+page.svelte").read_text(encoding="utf-8")
layout = (src / "routes" / "+layout.svelte").read_text(encoding="utf-8")
pruefe("reihenFortsetzen" not in start and "seite.weiter" in start, "Reihen in Weiterschauen aufgegangen")
pruefe("ChatDock" not in start and "<ChatDock />" in layout, "Chat-Fenster im Layout statt auf der Startseite")
pruefe('href="/chat" class="nav-link"' not in layout and "konto-menue" in layout, "Kopfzeile ohne Chat, mit Namensmenue")
pos = [start.find(k) for k in ("class=\"zeit\"", "t('start.weiterschauen')", "t('start.vonDirAngefragt')",
                               "t('start.dieseWoche')", "t('start.auchInteressant')", "t('start.zuletztHinzugefuegt')",
                               "t('start.fehltInSammlung')")]
pruefe(all(p >= 0 for p in pos) and pos == sorted(pos), f"Reihenfolge der Startseite ({pos})")
pruefe("progress_pct}%" not in start, "kein Prozent mehr fuer den Fortschritt")

ende()
