"""Test Paket 6 (Rest-Liste 24.11.2026): TMDB-Texte in der Sprache der Oberflaeche,
Rueckfragen im App-Fenster statt confirm().

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_paket6.py

Geprueft:
  * fetch_recommendations holt die Liste in jeder Sprache (Reihenfolge aus der
    Standardsprache, aus den anderen nur Titel und Kurzinhalt); scheitert eine
    Sprache, bleibt die Liste ohne sie und gilt beim naechsten Lauf als veraltet
  * lokal(): Titel/Kurzinhalt in der Sprache, Kurzinhalt notfalls aus einer anderen
  * refresh_seeds holt Listen ohne Uebersetzung einmal neu, danach nicht mehr
  * "Fehlt in deiner Sammlung" auf Deutsch und Englisch; ein alter Zwischenstand
    (vor der Uebersetzung) wird beim Ausliefern nachuebersetzt
  * Oberflaeche: kein confirm() mehr im Quelltext, Texte fuer die Rueckfragen
    in beiden Sprachen
"""
import _aufbau  # noqa: E402
from _aufbau import pruefe, ende, starten, client, JA, M1, M2, BACKEND

import json  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

jetzt_alt = "2025-06-01T20:00:00Z"
jf, ids = starten({
    (JA, M1): {"Played": True, "PlayCount": 1, "LastPlayedDate": jetzt_alt, "IsFavorite": True},
})
A = ids["A"]

import missing  # noqa: E402
import settings  # noqa: E402
import tmdb_client as T  # noqa: E402
from database import Movie, RecommendationCache, TmdbRecommendation, get_session  # noqa: E402

# Film M1 bekommt eine TMDB-ID: er ist das Signal fuer A.
with get_session() as s:
    m = s.get(Movie, M1)
    m.tmdb_id = "100"
    s.add(m)
    m2 = s.get(Movie, M2)
    m2.tmdb_id = "205"          # liegt in der Sammlung, faellt aus "Fehlt"
    s.add(m2)
    s.commit()
settings.speichern("tmdb", {"bearer": "x" * 120})

# --- TMDB nachgebaut ---------------------------------------------------------
TITEL = {
    "201": ({"de": "Der Nebelturm", "en": "The Fog Tower"},
            {"de": "Ein Turm im Nebel.", "en": "A tower in the fog."}),
    "202": ({"de": "Sternenfahrt", "en": "Star Voyage"},
            {"de": "Eine Reise zu den Sternen.", "en": ""}),        # kein englischer Inhalt
    "203": ({"de": "Kein Englisch", "en": "Kein Englisch"},
            {"de": "Nur deutsch.", "en": "English only plot."}),
    "205": ({"de": "Schon da", "en": "Already here"}, {"de": "x", "en": "x"}),
}
abrufe = []
kaputt = set()          # Sprachen, deren Abruf scheitert


def nachbau(path, params=None, sprache="de"):
    abrufe.append((path, sprache))
    if sprache in kaputt:
        raise RuntimeError("TMDB weg")
    res = []
    for tid, (titel, inhalt) in TITEL.items():
        res.append({"id": int(tid), "title": titel[sprache], "original_title": titel["en"],
                    "overview": inhalt[sprache], "release_date": "2015-03-01",
                    "poster_path": f"/{tid}.jpg", "vote_average": 7.5, "vote_count": 900})
    return {"results": res}


T._get = nachbau


def liste():
    with get_session() as s:
        row = s.get(TmdbRecommendation, ("100", "movie"))
        return json.loads(row.payload_json) if row else None


print("[Abruf in allen Sprachen]")
items = T.fetch_recommendations("100", "movie")
pruefe([p for p, _ in abrufe] == ["/movie/100/recommendations"] * 2
       and [sp for _, sp in abrufe] == ["de", "en"], f"je Sprache ein Abruf ({abrufe})")
e = next(i for i in items if i["tmdb_id"] == "201")
pruefe(e["title"] == "Der Nebelturm" and e["texte"]["en"]["title"] == "The Fog Tower"
       and e["texte"]["de"]["overview"] == "Ein Turm im Nebel.", "Standard deutsch, Englisch daneben")
pruefe(T._alle_sprachen(liste()), "gespeicherte Liste hat beide Sprachen")

print("[lokal]")
pruefe(T.lokal(e, "en")["title"] == "The Fog Tower" and T.lokal(e, "en")["overview"] == "A tower in the fog.",
       "englisch: Titel und Inhalt")
pruefe(T.lokal(e, "de")["title"] == "Der Nebelturm", "deutsch: Titel")
e2 = next(i for i in items if i["tmdb_id"] == "202")
pruefe(T.lokal(e2, "en")["title"] == "Star Voyage" and T.lokal(e2, "en")["overview"] == "Eine Reise zu den Sternen.",
       "ohne englischen Inhalt: der deutsche statt keinem")
e3 = next(i for i in items if i["tmdb_id"] == "203")
pruefe(T.lokal({**e3, "texte": {"de": {"title": "Kein Englisch", "overview": ""},
                                "en": {"title": "No German", "overview": "English only plot."}}}, "de")["overview"]
       == "English only plot.", "ohne deutschen Inhalt: der englische")
alt = {k: v for k, v in e.items() if k != "texte"}
pruefe(T.lokal(alt, "en")["title"] == "Der Nebelturm", "alte Eintraege ohne Texte: unveraendert")

print("[Teilweise gescheitert, naechtlicher Lauf]")
kaputt.add("en")
abrufe.clear()
items = T.fetch_recommendations("100", "movie")
pruefe(items and all("en" not in i["texte"] for i in items) and not T._alle_sprachen(liste()),
       "Englisch gescheitert: Liste ohne Englisch, gilt als unvollstaendig")
kaputt.clear()
abrufe.clear()
r = T.refresh_seeds()
pruefe(r["fetched"] == 1 and len(abrufe) == 2, f"refresh holt die unvollstaendige Liste neu ({r}, {abrufe})")
abrufe.clear()
r = T.refresh_seeds()
pruefe(r["fresh"] == 1 and not abrufe, f"danach frisch, kein Abruf ({r})")
# Liste von vor der Uebersetzung (ohne "texte"), aber juenger als 30 Tage
with get_session() as s:
    row = s.get(TmdbRecommendation, ("100", "movie"))
    row.payload_json = json.dumps([{k: v for k, v in i.items() if k != "texte"} for i in json.loads(row.payload_json)])
    s.add(row)
    s.commit()
abrufe.clear()
r = T.refresh_seeds()
pruefe(r["fetched"] == 1, f"alte Liste ohne Uebersetzung: einmal neu geholt ({r})")
with get_session() as s:
    row = s.get(TmdbRecommendation, ("100", "movie"))
    row.payload_json = "[]"
    s.add(row)
    s.commit()
abrufe.clear()
r = T.refresh_seeds()
pruefe(r["fresh"] == 1 and not abrufe, "leere Liste gilt als vollstaendig (kein Abruf jede Nacht)")
T.fetch_recommendations("100", "movie")

print("[Fehlt in deiner Sammlung]")
missing.MIN_VOTES = 100
ca = client(A, "de")
ce = client(A, "en")
de = ca.get("/recommendations/missing").json()
en = ce.get("/recommendations/missing").json()
titel_de = {i["tmdb_id"]: i["title"] for i in de["items"]}
titel_en = {i["tmdb_id"]: i["title"] for i in en["items"]}
pruefe(titel_de.get("201") == "Der Nebelturm" and titel_en.get("201") == "The Fog Tower",
       f"Titel je Sprache ({titel_de}, {titel_en})")
inh_en = {i["tmdb_id"]: i["overview"] for i in en["items"]}
pruefe(inh_en.get("201") == "A tower in the fog." and inh_en.get("202") == "Eine Reise zu den Sternen.",
       "Kurzinhalt englisch, notfalls deutsch")
pruefe("205" not in titel_de and "205" not in titel_en, "was in der Sammlung liegt, fehlt nicht")
pruefe(de.get("texte_sprache") == "de" and en.get("texte_sprache") == "en", "Stand merkt sich die Sprache")
pruefe(all("texte" not in i for i in en["items"]), "keine Rohdaten aller Sprachen in der Antwort")

# Zwischenstand von vor der Uebersetzung: deutsche Titel unter dem englischen Schluessel
missing.compute(A, "en")
with get_session() as s:
    row = s.get(RecommendationCache, missing._cache_key(A, "en"))
    p = json.loads(row.payload_json)
    for i in p["items"]:
        if i["tmdb_id"] == "201":
            i["title"], i["overview"] = "Der Nebelturm", "Ein Turm im Nebel."
    p.pop("texte_sprache", None)
    row.payload_json = json.dumps(p, ensure_ascii=False)
    s.add(row)
    s.commit()
en = ce.get("/recommendations/missing").json()
e = next((i for i in en["items"] if i["tmdb_id"] == "201"), {})
pruefe(e.get("title") == "The Fog Tower" and e.get("overview") == "A tower in the fog.",
       f"alter Zwischenstand: beim Ausliefern uebersetzt ({e.get('title')})")
pruefe(e.get("reason"), "Begruendung bleibt")

print("[Oberflaeche]")
src = Path(BACKEND).parent / "frontend" / "src"
treffer = []
for f in list(src.rglob("*.svelte")) + list(src.rglob("*.js")):
    for n, zeile in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
        code = re.sub(r"//.*$", "", zeile)
        if re.search(r"(?<![\w.])confirm\(\s*[^)\s]", code) or "window.confirm" in code:
            treffer.append(f"{f.name}:{n}")
pruefe(not treffer, f"kein confirm() mehr im Quelltext ({treffer})")
skript = """
const sets = {admin: ['entfernenTitel','entfernenJa'], einstellungen: ['neuEinbettenTitel','neuEinbettenJa','tokenEntfernenTitel','entfernenJa'],
              formular: ['schluesselEntfernenTitel','entfernenJa','einbettTitel','einbettAusTitel']};
const fehlt = [];
for (const [d, ks] of Object.entries(sets)) {
  const m = await import('./' + d + '.js');
  for (const sp of ['de','en']) for (const k of ks) if (!m.default[sp][k]) fehlt.push(d + '.' + sp + '.' + k);
}
console.log(JSON.stringify(fehlt));
"""
try:
    out = subprocess.run(["node", "--input-type=module", "-e", skript], cwd=src / "lib" / "i18n",
                         capture_output=True, text=True, timeout=60).stdout.strip()
    pruefe(out == "[]", f"Texte der Rueckfragen in beiden Sprachen ({out})")
except FileNotFoundError:
    print("  (node fehlt - Textpruefung uebersprungen)")
rf = (src / "lib" / "rueckfrage.svelte.js").read_text(encoding="utf-8")
lay = (src / "routes" / "+layout.svelte").read_text(encoding="utf-8")
pruefe("export function nachfragen" in rf and "<Rueckfrage />" in lay, "Rueckfrage im Layout eingebunden")

ende()
