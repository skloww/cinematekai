"""Test Paket 12 (12/2026): Aufraeumen mit Links nach Radarr und Sonarr.

Aufruf (Python 3.11-venv mit backend/requirements.txt):
    python test_paket12.py

Die Passungswerte werden wie in test_loeschempfehlung.py fest vorgegeben.
Geprueft:
  * Einstellungen: Abschnitte radarr/sonarr (nur Adresse, kein Schluessel),
    Pruefung der Adresse, Speichern ueber die API nur fuer Admins
  * Links: Radarr /movie/<TMDB-ID>, Sonarr-Suche tvdb:<ID>, sonst Suche nach
    dem Namen (kodiert); ohne Adresse kein Link
  * Seerr: juenger als 12 Monate angefragt = still raus, abgelehnt zaehlt
    nicht, aelter = nur Markierung "angefragt" (ohne wer/wann); Kriterium nur,
    wenn Anfragen bekannt sind
  * TVDB-ID: Spalte (Migration 13) und aus Jellyfins ProviderIds gelesen
  * Texte de/en vollstaendig, kein Schreibaufruf an Jellyfin
"""
import _aufbau  # noqa: E402
from _aufbau import (pruefe, ende, starten, client, jf_zeit, BACKEND, JA, JB, JC, M1, M2, M3, M4, M5,
                     M6, M7, M8, M9, M10, X, S1, S2)

import re  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

jetzt = datetime.utcnow()
jf, ids = starten({
    (JA, M2): {"Played": True, "PlayCount": 1, "LastPlayedDate": jf_zeit(jetzt - timedelta(days=700))},
})
A, B, C = ids["A"], ids["B"], ids["C"]

import loeschempfehlung as L  # noqa: E402
import migrations  # noqa: E402
import settings  # noqa: E402
import jellyfin  # noqa: E402
from database import Movie, SeerrAnfrage, Series, get_session, _engine  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlmodel import delete  # noqa: E402

NIEDRIG = {m: 10 for m in (M1, M2, M3, M4, M5, M6, M7, M8, M9, M10, S1, S2, X)}
PASSUNG = {A: dict(NIEDRIG), B: dict(NIEDRIG), C: {}}
L._passung = lambda konten: {uid: PASSUNG.get(uid, {}) for uid in konten}

with get_session() as s:
    m1, m2, s2 = s.get(Movie, M1), s.get(Movie, M2), s.get(Series, S2)
    m1.tmdb_id, m2.tmdb_id = "603", None
    m2.name = "Sternenstaub & Co"
    s2.tmdb_id, s2.tvdb_id = "1399", "121361"
    s.add_all([m1, m2, s2])
    s.commit()

ca, cb = client(A), client(B)
jf.anfragen.clear()


def liste(admin=A):
    d = L.berechnen(admin)
    return d, {x["id"]: x for k in d["kategorien"] for x in k["titel"]}


print("[Einstellungen]")
pruefe(settings.STANDARD.get("radarr") == {"url": ""} and settings.STANDARD.get("sonarr") == {"url": ""},
       "Abschnitte radarr/sonarr nur mit Adresse")
pruefe("radarr" not in settings.GEHEIM and "sonarr" not in settings.GEHEIM, "kein Schluessel, nichts Geheimes")
try:
    settings.speichern("radarr", {"url": "ftp://nas:7878"})
    pruefe(False, "ungueltige Adresse abgelehnt")
except settings.EinstellungFehler:
    pruefe(True, "ungueltige Adresse abgelehnt")
try:
    settings.speichern("sonarr", {"api_key": "x"})
    pruefe(False, "unbekanntes Feld abgelehnt")
except settings.EinstellungFehler:
    pruefe(True, "unbekanntes Feld (api_key) abgelehnt")
r = cb.put("/admin/settings/radarr", json={"url": "http://nas:7878"})
pruefe(r.status_code == 403, f"Nicht-Admin darf nicht speichern ({r.status_code})")

d, titel = liste()
pruefe(d["verwaltung"] == {"radarr": False, "sonarr": False}, "ohne Adressen: verwaltung beide falsch")
pruefe(titel and all(x["verwaltung_link"] is None for x in titel.values()), "ohne Adressen: kein Link")

r1 = ca.put("/admin/settings/radarr", json={"url": "http://nas.local:7878/"})
r2 = ca.put("/admin/settings/sonarr", json={"url": "https://sonarr.example.org"})
pruefe(r1.status_code == 200 and r1.json()["abschnitt"] == {"url": "http://nas.local:7878"}
       and r2.status_code == 200, "Admin speichert beide Adressen (Schraegstrich am Ende weg)")
alle = ca.get("/admin/settings").json()["einstellungen"]
pruefe(alle.get("radarr", {}).get("url") == "http://nas.local:7878"
       and alle.get("sonarr", {}).get("url") == "https://sonarr.example.org", "Adressen in /admin/settings")

print("[Links]")
d, titel = liste()
pruefe(d["verwaltung"] == {"radarr": True, "sonarr": True}, "mit Adressen: verwaltung beide wahr")
pruefe(titel[M1]["verwaltung_link"] == "http://nas.local:7878/movie/603", f"Film mit TMDB-ID: Radarr-Filmseite ({titel[M1]['verwaltung_link']})")
pruefe(titel[M2]["verwaltung_link"] == "http://nas.local:7878/add/new?term=Sternenstaub%20%26%20Co",
       f"Film ohne TMDB-ID: Radarr-Suche nach dem Namen, kodiert ({titel[M2]['verwaltung_link']})")
pruefe(titel[S2]["verwaltung_link"] == "https://sonarr.example.org/add/new?term=tvdb:121361",
       f"Serie mit TVDB-ID: Sonarr-Suche tvdb:<id> ({titel[S2]['verwaltung_link']})")
with get_session() as s:
    s2 = s.get(Series, S2)
    s2.tvdb_id = None
    s.add(s2)
    s.commit()
d, titel = liste()
pruefe(titel[S2]["verwaltung_link"] == "https://sonarr.example.org/add/new?term=Herzensdinge",
       "Serie ohne TVDB-ID: Sonarr-Suche nach dem Namen")
pruefe(all(x["link"].startswith(("http://", "https://")) for x in titel.values()), "Jellyfin-Link bleibt")
pruefe("angefragt" not in str(list(titel.values())) and d["kriterien"]["anfrage_monate"] is None,
       "ohne Seerr-Anfragen: keine Markierung, kein Kriterium")
settings.speichern("sonarr", {"url": ""})
d, titel = liste()
pruefe(d["verwaltung"] == {"radarr": True, "sonarr": False} and titel[S2]["verwaltung_link"] is None
       and titel[M1]["verwaltung_link"], "Sonarr-Adresse geleert: nur Serien ohne Link")
settings.speichern("sonarr", {"url": "https://sonarr.example.org"})

print("[Seerr-Anfragen]")


def anfrage(aid, tmdb, typ, tage, status=2):
    with get_session() as s:
        s.add(SeerrAnfrage(id=aid, user_id=B, tmdb_id=tmdb, media_type=typ, status=status,
                           angefragt_am=jetzt - timedelta(days=tage)))
        s.commit()


anfrage(1, "603", "movie", 30)
d, titel = liste()
pruefe(M1 not in titel, "vor 30 Tagen angefragt: still raus")
pruefe(d["kriterien"]["anfrage_monate"] == 12, "Kriterium '12 Monate nicht angefragt' erscheint")
with get_session() as s:
    s.exec(delete(SeerrAnfrage))
    s.commit()
anfrage(2, "603", "movie", 30, status=3)
d, titel = liste()
pruefe(M1 in titel and "angefragt" not in titel[M1], "abgelehnte Anfrage zaehlt nicht")
anfrage(3, "603", "movie", 400)
anfrage(4, "1399", "series", 500)
d, titel = liste()
pruefe(titel[M1].get("angefragt") is True and titel[S2].get("angefragt") is True,
       "vor ueber einem Jahr angefragt: bleibt, mit Markierung (Film und Serie)")
pruefe(set(titel[M1]) == {"id", "name", "year", "media_type", "laufzeit_min", "folgen", "link",
                          "verwaltung_link", "angefragt"},
       "Markierung ohne wer und wann - keine weiteren Felder")
anfrage(5, "1399", "movie", 10)
d, titel = liste()
pruefe(S2 in titel, "Anfrage mit gleicher TMDB-ID, aber anderer Art (Film) schuetzt die Serie nicht")
anfrage(6, "1399", "series", 100)
d, titel = liste()
pruefe(S2 not in titel, "juengste Anfrage zaehlt: Serie vor 100 Tagen erneut angefragt -> raus")
with get_session() as s:
    s.exec(delete(SeerrAnfrage))
    s.commit()

print("[TVDB-ID]")
with _engine.connect() as conn:
    spalten = {r[1] for r in conn.execute(text('PRAGMA table_info("series")')).fetchall()}
    pruefe("tvdb_id" in spalten, "Spalte series.tvdb_id vorhanden")
    pruefe(migrations._m013_tvdb_ids(conn) == "bereits vorhanden", "Migration 13 erkennt vorhandene Spalte")
pruefe(any(v == 13 for v, _, _ in migrations.MIGRATIONS), "Migration 13 eingetragen")
roh = {"Id": "ab" * 16, "Name": "Test", "Type": "Series", "Status": "Ended",
       "ProviderIds": {"Tmdb": "1399", "Tvdb": "121361"}}
n = jellyfin.normalize_series(roh)
pruefe(n.get("tvdb_id") == "121361" and n.get("tmdb_id") == "1399", "normalize_series liest Tvdb aus ProviderIds")
pruefe(jellyfin.normalize_series(dict(roh, ProviderIds={})).get("tvdb_id") is None, "ohne Tvdb: None")
import sync  # noqa: E402
sync.sync_series_library()
with get_session() as s:
    pruefe(s.get(Series, S2) is not None, "Serien-Sync laeuft mit neuer Spalte")

print("[Texte]")
FRONT = Path(BACKEND).parent / "frontend" / "src"


def schluessel(datei, sprache):
    t = (FRONT / "lib" / "i18n" / datei).read_text(encoding="utf-8")
    de, en = t.split("\n  en: {", 1)
    block = de if sprache == "de" else en
    return set(re.findall(r"^\s{4}(\w+):", block, re.M))


for datei, keys in (("aufraeumen.js", {"kAnfrage", "loeschTipp", "verwaltungFehlt", "verwaltungEinstellungen",
                                       "und", "inRadarr", "inRadarrLang", "inSonarr", "inSonarrLang",
                                       "angefragt"}),
                    ("einstellungen.js", {"kVerwaltung", "verwaltungText", "radarrAdresse", "radarrBeispiel",
                                          "sonarrAdresse", "sonarrBeispiel", "verwaltungHilfe",
                                          "verwaltungOeffnen", "verwaltungOeffnenLang"})):
    pruefe(keys <= schluessel(datei, "de") and keys <= schluessel(datei, "en"),
           f"{datei}: neue Texte de und en ({sorted(keys - (schluessel(datei, 'de') & schluessel(datei, 'en')))})")
seite = (FRONT / "routes" / "admin" / "aufraeumen" / "+page.svelte").read_text(encoding="utf-8")
pruefe("verwaltung_link" in seite and 'rel="noopener noreferrer"' in seite, "Aufraeumen-Seite verlinkt mit noopener")
eins = (FRONT / "routes" / "admin" / "einstellungen" / "+page.svelte").read_text(encoding="utf-8")
pruefe('id="verwaltung"' in eins and "radarr-url" in eins and "sonarr-url" in eins,
       "Einstellungen: Karte 'Radarr und Sonarr' mit beiden Feldern")

pruefe(not jf.schreibende(), "kein Schreib- oder Loeschaufruf an Jellyfin")

ende()
