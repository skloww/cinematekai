"""Konto-IDs werden nie neu vergeben (Migration 10), Reste entfernter Konten,
FastAPI-Telemetrie aus.

Eigener Datenordner, kein Netz. Ablauf:
  * neue Datenbank: user hat AUTOINCREMENT, Migration 10 meldet "bereits vorhanden"
  * Datenbank wie vor 1.2.0 nachgestellt (user ohne AUTOINCREMENT, Spalten per
    ALTER mit DEFAULT nachgetragen, eine Altspalte, Reste entfernter Konten mit
    hoeheren IDs): Migration baut die Tabelle neu - Konten samt aller Werte da,
    eindeutiger Index da, Verweise der anderen Tabellen zeigen weiter auf
    "user", naechste ID hinter dem hoechsten Rest, keine Wiedervergabe
  * Rest eines abgebrochenen Versuchs (nur user_neu da) wird abgeschlossen
  * konten.reste_entfernen: Reste weg, lebende Konten und hoehere IDs bleiben
  * main.app: Telemetrie aus, auch mit FASTAPI_OTEL_AUTO_CONFIGURE=true
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[2] / "backend")
ordner = Path(tempfile.mkdtemp(prefix="cinematekai-ids-"))
os.environ["CINEMATEKAI_DATA"] = str(ordner / "data")
os.environ["CINEMATEKAI_CONFIG"] = str(ordner / "gibt-es-nicht.yaml")
os.environ["ANONYMIZED_TELEMETRY"] = "False"
os.environ["FASTAPI_OTEL_AUTO_CONFIGURE"] = "true"      # darf nichts einschalten
sys.path.insert(0, str(BACKEND))

fehler = []


def pruefe(ok, text):
    print(("  ok    " if ok else "  FEHLER ") + text, flush=True)
    if not ok:
        fehler.append(text)


import database  # noqa: E402
from database import get_session, User, WatchState, UserSession, RecommendationCache  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlmodel import select  # noqa: E402

database.init_db()
import migrations  # noqa: E402


def sql(q, **p):
    with database._engine.begin() as conn:
        r = conn.execute(text(q), p)
        return r.fetchall() if r.returns_rows else []


def user_ddl():
    r = sql("select sql from sqlite_master where type='table' and name='user'")
    return r[0][0] if r else None


print("[Neue Datenbank]")
lauf = migrations.run_migrations()
m10 = [z for z in lauf["applied"] if z.startswith("010")]
pruefe("AUTOINCREMENT" in (user_ddl() or "").upper(), "user hat AUTOINCREMENT (aus dem Modell)")
pruefe(m10 and "bereits vorhanden" in m10[0], f"Migration 10: {m10}")

print("[Datenbank wie vor 1.2.0]")
# So legte SQLModel die Tabelle bis 1.2.0 an; language und gemeinsam* kamen
# spaeter per ALTER mit DEFAULT dazu (Migrationen 5 und 8).
alt_ddl = """CREATE TABLE user (
	id INTEGER NOT NULL,
	jellyfin_user_id VARCHAR NOT NULL,
	jellyfin_username VARCHAR NOT NULL,
	display_name VARCHAR NOT NULL,
	is_admin BOOLEAN NOT NULL,
	created_at DATETIME NOT NULL,
	last_login_at DATETIME,
	PRIMARY KEY (id)
)"""
with database._engine.begin() as conn:
    conn.execute(text('DROP TABLE "user"'))
    conn.execute(text("DELETE FROM sqlite_sequence WHERE name = 'user'"))
    conn.execute(text(alt_ddl))
    conn.execute(text('CREATE UNIQUE INDEX ix_user_jellyfin_user_id ON "user" (jellyfin_user_id)'))
    conn.execute(text("""ALTER TABLE "user" ADD COLUMN language VARCHAR NOT NULL DEFAULT ''"""))
    conn.execute(text('ALTER TABLE "user" ADD COLUMN gemeinsam BOOLEAN NOT NULL DEFAULT 0'))
    conn.execute(text('ALTER TABLE "user" ADD COLUMN gemeinsam_gefragt BOOLEAN NOT NULL DEFAULT 0'))
    conn.execute(text('ALTER TABLE "user" ADD COLUMN altspalte VARCHAR'))
    conn.execute(text("DELETE FROM schema_migration WHERE version = 10"))
pruefe("AUTOINCREMENT" not in user_ddl().upper(), "alte Tabelle ohne AUTOINCREMENT nachgestellt")
with get_session() as s:
    for i, (jf, name, admin, sprache, gem) in enumerate(
            (("a1" * 16, "anna", True, "de", True), ("b2" * 16, "ben", False, "en", False),
             ("c3" * 16, "carl", False, "", True)), 1):
        s.add(User(id=i, jellyfin_user_id=jf, jellyfin_username=name, display_name=name.title(),
                   is_admin=admin, language=sprache, gemeinsam=gem, gemeinsam_gefragt=True))
    s.commit()
sql("update \"user\" set altspalte = 'x' where id = 1")
# Carl (3) wird "entfernt" wie vor 1.2.0: Zeilen bleiben. Dazu Reste noch
# hoeherer, laengst entfernter Konten (5 im Sehstand, 8 in einer Gruppe).
sql('delete from "user" where id = 3')
with get_session() as s:
    for uid, mid in ((1, "11" * 16), (3, "33" * 16), (5, "55" * 16)):
        s.add(WatchState(user_id=uid, movie_id=mid, played=True))
    s.add(RecommendationCache(key="u:3:daily:x:de", payload_json="{}"))
    s.add(RecommendationCache(key="u:1:daily:x:de", payload_json="{}"))
    s.add(RecommendationCache(key="gemeinsam:de:-1-8-:x", payload_json="{}"))
    s.add(RecommendationCache(key="gemeinsam:de:-1-2-:x", payload_json="{}"))
    s.commit()
vorher = sql('select id, jellyfin_user_id, jellyfin_username, display_name, is_admin, created_at, '
             'last_login_at, language, gemeinsam, gemeinsam_gefragt from "user" order by id')
ws_ddl_vorher = sql("select sql from sqlite_master where name = 'watchstate'")[0][0]

lauf = migrations.run_migrations()
pruefe(lauf["count"] == 1 and "neu angelegt: 2 Konten" in lauf["applied"][0]
       and "naechste ID ab 9" in lauf["applied"][0] and "altspalte" in lauf["applied"][0],
       f"Migration 10 baut neu ({lauf['applied']})")
pruefe("AUTOINCREMENT" in user_ddl().upper(), "user hat jetzt AUTOINCREMENT")
nachher = sql('select id, jellyfin_user_id, jellyfin_username, display_name, is_admin, created_at, '
              'last_login_at, language, gemeinsam, gemeinsam_gefragt from "user" order by id')
pruefe(nachher == vorher, "Konten samt aller Werte unveraendert")
pruefe(sql("select name from sqlite_master where name = 'user_neu' or sql like '%user_neu%'") == [],
       "keine Spur von user_neu im Schema")
pruefe(sql("select sql from sqlite_master where name = 'watchstate'")[0][0] == ws_ddl_vorher
       and ("REFERENCES user " in ws_ddl_vorher or 'REFERENCES "user"' in ws_ddl_vorher),
       "Verweis von watchstate zeigt weiter auf user")
idx = sql("select sql from sqlite_master where type = 'index' and tbl_name = 'user'")
pruefe(any("UNIQUE" in (z[0] or "").upper() and "jellyfin_user_id" in (z[0] or "") for z in idx),
       f"eindeutiger Index auf jellyfin_user_id ({len(idx)} Index)")
pruefe(sql("pragma integrity_check")[0][0] == "ok", "integrity_check ok")
try:
    with get_session() as s:
        s.add(User(jellyfin_user_id="a1" * 16, jellyfin_username="doppelt"))
        s.commit()
    pruefe(False, "doppelte Jellyfin-ID abgelehnt")
except IntegrityError:
    pruefe(True, "doppelte Jellyfin-ID abgelehnt")


def neu_anlegen(jf):
    with get_session() as s:
        u = User(jellyfin_user_id=jf, jellyfin_username=jf[:4])
        s.add(u)
        s.commit()
        s.refresh(u)
        return u.id


d = neu_anlegen("d4" * 16)
pruefe(d == 9, f"naechstes Konto bekommt 9, hinter dem hoechsten Rest (8) - {d}")
sql(f'delete from "user" where id = {d}')
e = neu_anlegen("e5" * 16)
pruefe(e == 10, f"nach dem Entfernen von 9 keine Wiedervergabe ({e})")
pruefe(migrations.run_migrations()["count"] == 0, "zweiter Lauf: nichts zu tun")
with database._engine.begin() as conn:
    # Die Meldung nennt seit 1.2.0 zusaetzlich die naechste ID ("..., naechste ID ab N").
    pruefe(migrations._m010_konto_ids_nie_neu(conn).startswith("bereits vorhanden"), "10 direkt erneut: bereits vorhanden")

print("[Rest eines abgebrochenen Versuchs]")
with database._engine.begin() as conn:
    conn.execute(text('ALTER TABLE "user" RENAME TO "user_neu"'))
    conn.execute(text("DROP INDEX IF EXISTS ix_user_jellyfin_user_id"))
    pruefe(migrations._m010_konto_ids_nie_neu(conn).startswith("Rest eines frueheren Versuchs abgeschlossen"),
           "nur user_neu da: umbenannt")
pruefe("AUTOINCREMENT" in user_ddl().upper() and len(sql('select id from "user"')) == 3
       and sql("select count(*) from sqlite_master where type='index' and name='ix_user_jellyfin_user_id'")[0][0] == 1,
       "Tabelle, Konten und Index wieder da")

print("[Reste entfernter Konten]")
import konten  # noqa: E402
import embeddings  # noqa: E402
profile = embeddings._speicher.sammlung("user_profiles__bge_m3")
for i in ("1", "3", "50", "gruppe"):
    profile.schreiben(i, [1.0, 0.0])
with get_session() as s:
    s.add(WatchState(user_id=50, movie_id="66" * 16, played=True))      # hoeher als je vergeben
    s.add(UserSession(token="t1", user_id=1, expires_at=database.datetime.utcnow()))
    s.commit()
erg = konten.reste_entfernen()
with get_session() as s:
    ws_uids = sorted({w.user_id for w in s.exec(select(WatchState)).all()})
    keys = sorted(r.key for r in s.exec(select(RecommendationCache)).all())
pruefe(erg == {"konten": 3, "profilvektoren": 1}, f"Ergebnis {erg}")
pruefe(ws_uids == [1, 50], f"Sehstand: nur lebendes Konto 1 und die hoehere ID 50 bleiben ({ws_uids})")
pruefe(keys == ["gemeinsam:de:-1-2-:x", "u:1:daily:x:de"], f"Zwischenspeicher: {keys}")
pruefe(sorted(profile.ids()) == ["1", "50", "gruppe"], f"Profilvektoren: {sorted(profile.ids())}")

print("[Telemetrie]")
import main  # noqa: E402
pruefe(main.app._telemetry["auto_configure"] is False and not main.app._native_telemetry.enabled()
       and not any(main.app._telemetry[k] for k in ("tracing", "metrics", "logs", "operation_spans")),
       "FastAPI-Telemetrie aus, auch mit FASTAPI_OTEL_AUTO_CONFIGURE=true")

print(f"\n{len(fehler)} Fehler")
database._engine.dispose()
shutil.rmtree(ordner, ignore_errors=True)
sys.exit(1 if fehler else 0)
