"""Test der TMDB-Aufbewahrung: nichts von TMDB bleibt laenger als 170 Tage,
anderes bleibt unberuehrt, und das Aufraeumen ist auch bei abgeschalteter
Kette eingeplant."""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta

ordner = tempfile.mkdtemp(prefix="tmdbauf-")
os.environ["CINEMATEKAI_DATA"] = ordner
os.environ["CINEMATEKAI_CONFIG"] = os.path.join(ordner, "keine.yaml")
os.environ["ANONYMIZED_TELEMETRY"] = "False"
sys.path.insert(0, os.environ.get("CINEMATEKAI_TEST_BACKEND") or os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "backend"))

from database import (init_db, get_session, LlmAufruf, RecommendationCache,  # noqa: E402
                      TmdbRecommendation, User)
init_db()
import cron  # noqa: E402
import settings  # noqa: E402
import tmdb_client  # noqa: E402
from sqlmodel import select  # noqa: E402

fehler = []


def pruefe(ok, text):
    print(("  ok    " if ok else "  FEHLER ") + text)
    if not ok:
        fehler.append(text)


jetzt = datetime.utcnow()


def vor(tage, stunden=0):
    return jetzt - timedelta(days=tage, hours=stunden)


LISTE = json.dumps([{"tmdb_id": 1, "title": "X"}])
with get_session() as s:
    s.add(User(jellyfin_user_id="u1", jellyfin_username="nutzer", display_name="Nutzer"))
    for sid, alter in (("frisch", vor(10)), ("knapp_drin", vor(169, 23)), ("knapp_drueber", vor(170, 1)),
                       ("alt", vor(400))):
        s.add(TmdbRecommendation(source_tmdb_id=sid, media_type="movie", payload_json=LISTE, fetched_at=alter))
    for key, alter in (("u:1:missing:de", vor(200)), ("u:1:missing:en", vor(3)), ("u:1:missing", vor(500)),
                       ("u:1:daily:2026-01-01:de", vor(250)), ("u:1:daily:2026-10-11:de", vor(1)),
                       ("u:1:weekly:2026-10", vor(180))):
        s.add(RecommendationCache(key=key, payload_json="{}", created_at=alter))
    # Gehoert nicht zu TMDB und darf nicht angefasst werden (eigene 180 Tage).
    s.add(LlmAufruf(zeit=vor(175), aufgabe="chat", rolle="haupt"))
    s.commit()

print("[_cached liefert nichts jenseits der Grenze]")
pruefe(tmdb_client._cached("alt", "movie") == (None, False), "400 Tage alt: nicht geliefert")
pruefe(tmdb_client._cached("knapp_drueber", "movie") == (None, False), "170 Tage + 1 h: nicht geliefert")
items, frisch = tmdb_client._cached("knapp_drin", "movie")
pruefe(items is not None and frisch is False, "169 Tage 23 h: geliefert, aber nicht frisch")
items, frisch = tmdb_client._cached("frisch", "movie")
pruefe(items is not None and frisch is True, "10 Tage: frisch")

print("[aufraeumen]")
weg = tmdb_client.aufraeumen()
pruefe(weg == {"tmdb_listen": 2, "empfehlungs_zwischenspeicher": 4}, f"Zaehlung {weg}")
with get_session() as s:
    listen = {r.source_tmdb_id for r in s.exec(select(TmdbRecommendation)).all()}
    caches = {r.key for r in s.exec(select(RecommendationCache)).all()}
    protokoll = len(s.exec(select(LlmAufruf)).all())
    nutzer = len(s.exec(select(User)).all())
pruefe(listen == {"frisch", "knapp_drin"}, f"Listen uebrig: {sorted(listen)}")
pruefe(caches == {"u:1:missing:en", "u:1:daily:2026-10-11:de"}, f"Zwischenspeicher uebrig: {sorted(caches)}")
pruefe(protokoll == 1 and nutzer == 1, "KI-Protokoll und Nutzer unberuehrt")
pruefe(tmdb_client.aufraeumen() == {"tmdb_listen": 0, "empfehlungs_zwischenspeicher": 0}, "zweiter Lauf: nichts mehr")

print("[im Aufraeum-Job der Kette]")
with get_session() as s:
    s.add(TmdbRecommendation(source_tmdb_id="alt2", media_type="tv", payload_json=LISTE, fetched_at=vor(300)))
    s.commit()
erg = cron.job_prune_stale()
pruefe(erg.get("tmdb_listen") == 1 and "empfehlungs_zwischenspeicher" in erg, f"prune_stale meldet TMDB ({erg})")
pruefe("ki_protokoll" in erg and "sessions" in erg, "uebrige Felder von prune_stale noch da")

print("[eigener Tagesjob, auch bei abgeschalteter Kette]")
settings.speichern("schedule", {"enabled": False})
cron.start()
try:
    job = cron._scheduler.get_job("tmdb_aufbewahrung")
    pruefe(job is not None, "Job tmdb_aufbewahrung eingeplant")
    pruefe(cron._scheduler.get_job("daily") is None, "Kette selbst ist aus")
    if job:
        abstand = job.next_run_time - datetime.now(job.next_run_time.tzinfo)
        pruefe(timedelta(minutes=3) < abstand <= timedelta(minutes=5, seconds=5),
               f"erster Lauf in ~5 min ({abstand})")
        pruefe(job.trigger.interval == timedelta(hours=24), "danach alle 24 h")
    settings.speichern("schedule", {"enabled": True})
    pruefe(cron._scheduler.get_job("tmdb_aufbewahrung") is not None
           and cron._scheduler.get_job("daily") is not None,
           "nach Einschalten der Kette: beide Jobs da (Umstellen loescht den TMDB-Job nicht)")
finally:
    cron.stop()

print("[Aufraeumen wirft nie]")
original = tmdb_client.aufraeumen
tmdb_client.aufraeumen = lambda: (_ for _ in ()).throw(RuntimeError("DB weg"))
try:
    pruefe(cron._tmdb_aufbewahrung() == {}, "Fehler wird geloggt, nicht geworfen")
finally:
    tmdb_client.aufraeumen = original

print(f"\n{len(fehler)} Fehler")
sys.exit(1 if fehler else 0)
