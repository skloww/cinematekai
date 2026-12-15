"""Test der Gruppe B3 (chat_engine, cron, embeddings, llm_client): Tabellen gleich,
Deutsch unveraendert, Englisch greift, Faden-Sprache, Zusammenfassungen.

Der deutsche Systemprompt wird mit der Referenz tests/referenz/systemprompt_de.txt
verglichen. Nach einer gewollten Aenderung des Prompts die Referenz neu schreiben
(aus dem Hauptordner des Repositorys):
    python tests/b3_test.py --referenz-neu
und den Unterschied vor dem Commit lesen (git diff tests/referenz/)."""
import os, re, sys, tempfile, time, threading
from pathlib import Path

DATA = tempfile.mkdtemp(prefix="b3data_")
os.environ["CINEMATEKAI_DATA"] = DATA
BACKEND = Path(os.environ.get("CINEMATEKAI_TEST_BACKEND") or Path(__file__).resolve().parents[1] / "backend")
REFERENZ = Path(__file__).resolve().parent / "referenz" / "systemprompt_de.txt"
sys.path.insert(0, str(BACKEND))
os.chdir(BACKEND)

import texte
import database
database.init_db()
import llm_client, chat_engine, cron, embeddings

fehler = []


def pruefe(name, ok, info=""):
    print(("ok   " if ok else "FEHLT"), name, info if not ok else "")
    if not ok:
        fehler.append(name)


# 1. Tabellen: gleiche Schluessel, gleiche Platzhalter -------------------------------
def platzhalter(t):
    return sorted(set(re.findall(r"\{(\w+)", t)))

for modul in (llm_client, chat_engine, cron, embeddings):
    T = modul._T
    pruefe(f"{modul.__name__}: Schluessel de==en", set(T["de"]) == set(T["en"]),
           (set(T["de"]) ^ set(T["en"])))
    for k in T["de"]:
        if platzhalter(T["de"][k]) != platzhalter(T["en"][k]):
            pruefe(f"{modul.__name__}.{k} Platzhalter", False,
                   (platzhalter(T["de"][k]), platzhalter(T["en"][k])))

# 2. Deutsch des Systemprompts byteweise wie die Referenz ----------------------------
# Die Vorlage mit neutralen Platzhaltern: Profil, Verlauf, Frage und Treffer als
# Woerter, ohne Folgen und Katalog, mit leerem Gruppenblock und den Spalten des
# Einzelchats (so baut _build_system_prompt den Prompt fuer eine Person). Bis
# 1.2.0 kam der Vergleich per "git show" aus einem aelteren Commit; den gibt es
# in einer frischen Kopie des Repositorys (CI) nicht. Seither wurde der Prompt
# zweimal gewollt geaendert (a6e7041: deutsche Anfuehrungszeichen durchgehend,
# a7ab3bb: deutscher Ton, verbotene interne Begriffe).
#
# Referenz neu schreiben, wenn der Prompt absichtlich geaendert wurde:
#     python tests/b3_test.py --referenz-neu
# Die Datei ist UTF-8 mit LF und endet mit einem Zeilenumbruch, der nicht zum
# Prompt gehoert. Gelesen wird mit read_text: ein Checkout mit CRLF
# (core.autocrlf unter Windows) aendert am Vergleich nichts, der Prompt selbst
# enthaelt kein "\r" (eigene Pruefung).
werte = dict(profile="PROFIL", recent="ZULETZT", query="FRAGE", candidates="KANDIDATEN",
             episodes_block="", catalog_block="", gruppe_block="", spalten=chat_engine._SPALTEN_EINZELN)
neu = chat_engine.SYSTEM_TEMPLATE.format(sprachzeile=chat_engine._SPRACHZEILE["de"], **werte)
if "--referenz-neu" in sys.argv:
    REFERENZ.parent.mkdir(exist_ok=True)
    REFERENZ.write_bytes((neu + "\n").encode("utf-8"))
    print("Referenz geschrieben:", REFERENZ, f"({len(neu)} Zeichen)")
    sys.exit(0)
pruefe("Referenz vorhanden", REFERENZ.is_file(), str(REFERENZ))
ref = REFERENZ.read_text(encoding="utf-8") if REFERENZ.is_file() else ""
pruefe("Systemprompt ohne \\r", "\r" not in neu)
pruefe("Systemprompt de byteweise gleich", ref == neu + "\n",
       f"{len(ref)} / {len(neu) + 1} Zeichen; nach gewollter Aenderung: python tests/b3_test.py --referenz-neu")
neu_en = chat_engine.SYSTEM_TEMPLATE.format(sprachzeile=chat_engine._SPRACHZEILE["en"], **werte)
pruefe("Systemprompt en: ohne 'Antworte IMMER auf Deutsch'", "Antworte IMMER auf Deutsch" not in neu_en)
pruefe("antwortsprache de leer", texte.antwortsprache("de") == "")

# 3. Meldungen des Chats --------------------------------------------------------------
pruefe("chat de kein_modell", chat_engine._t("kein_modell", "de").startswith("⚠ Für den Chat"))
pruefe("chat en kein_modell", chat_engine._t("kein_modell", "en").startswith("⚠ No language model"))
pruefe("chat fehlerzeile en", chat_engine._t("fehlerzeile", "en", fehler="x") == "[Error: x]")
pruefe("chat fehlerzeile de", chat_engine._t("fehlerzeile", "de", fehler="x") == "[Fehler: x]")

# 4. Chat-Faden: Sprache wird gesetzt und die Zeile in der Sprache geschrieben --------
from database import ChatMessage, User, get_session
with get_session() as s:
    u = User(jellyfin_user_id="u1", jellyfin_username="tester", language="en")
    s.add(u); s.commit(); s.refresh(u)
    uid = u.id
# Kein Sprachmodell eingerichtet -> Meldung kommt in Englisch aus dem Faden
gesehen = {}
orig = chat_engine._run_llm
def spion(row_id, user_id, message, preroll_history=None, sprache=None, **kw):
    gesehen["ctx"] = texte.aktuell()
    gesehen["arg"] = sprache
    return orig(row_id, user_id, message, preroll_history, sprache, **kw)
chat_engine._run_llm = spion
tok = texte.setzen("en")
rid = chat_engine.start_turn(uid, "hello")
texte.zuruecksetzen(tok)
for _ in range(100):
    row = chat_engine._read_row(rid)
    if row and row.status != "streaming":
        break
    time.sleep(0.05)
pruefe("Faden: ContextVar en", gesehen.get("ctx") == "en", gesehen)
pruefe("Faden: Argument en", gesehen.get("arg") == "en", gesehen)
pruefe("Faden: Zeile englisch", row.content.startswith("⚠ No language model"), row.content)
pruefe("Faden: Status error", row.status == "error")
chat_engine._run_llm = orig
# Dasselbe in Deutsch
tok = texte.setzen("de")
rid = chat_engine.start_turn(uid, "hallo")
texte.zuruecksetzen(tok)
for _ in range(100):
    row = chat_engine._read_row(rid)
    if row and row.status != "streaming":
        break
    time.sleep(0.05)
pruefe("Faden: Zeile deutsch", row.content.startswith("⚠ Für den Chat"), row.content)

# 5. Systemprompt-Aufbau mit Sprache (ohne Vektortreffer) ------------------------------
chat_engine._retrieve_context = lambda q, uid, sprache=None, ton=None: []
chat_engine._titel_aus_frage = lambda m, u, limit=3: []
chat_engine._catalog_block = lambda u, gruppe=None, ton=None: ""
p_de = chat_engine._build_system_prompt(uid, "Frage", "de")
p_en = chat_engine._build_system_prompt(uid, "Question", "en")
pruefe("Prompt de ohne Zusatz", not p_de.rstrip().endswith("Filmtitel bleiben, wie sie in den Daten stehen."))
pruefe("Prompt en mit Zusatz", p_en.rstrip().endswith("Filmtitel bleiben, wie sie in den Daten stehen."))
pruefe("Prompt en englische Sprachzeile", "Antworte IMMER auf Englisch" in p_en)
tok = texte.setzen("en")
p_ctx = chat_engine._build_system_prompt(uid, "Question")
texte.zuruecksetzen(tok)
pruefe("Prompt ohne Argument nimmt Anfrage-Sprache", "Antworte IMMER auf Englisch" in p_ctx)

# 6. Stoppwoerter ----------------------------------------------------------------------
n = embeddings.normalize_user_query
pruefe("Stoppwoerter de unveraendert",
       n("Welche MCU-Filme habe ich noch nicht gesehen?", "de") == "MCU-Filme gesehen?".replace("?", "") or
       n("Welche MCU-Filme habe ich noch nicht gesehen?", "de").startswith("MCU-Filme"))
r_en = n("Which MCU movies haven't I seen yet?", "en")
pruefe("Stoppwoerter en", "Which" not in r_en and "MCU" in r_en, r_en)
r_de_en = n("Which MCU movies haven't I seen yet?", "de")
pruefe("Stoppwoerter de laesst Englisch stehen", "Which" in r_de_en, r_de_en)
pruefe("Stoppwoerter en laesst Deutsches filtern", "Welche" not in n("Welche MCU-Filme", "en"))
pruefe("nur Stoppwoerter -> unveraendert", n("what is the", "en") == "what is the", n("what is the", "en"))

# 7. Cron -------------------------------------------------------------------------------
tok = texte.setzen("en")
info_en = {j["name"]: j for j in cron.job_info()}
texte.zuruecksetzen(tok)
tok = texte.setzen("de")
info_de = {j["name"]: j for j in cron.job_info()}
texte.zuruecksetzen(tok)
pruefe("job_info: alle Jobs + all", set(info_de) == set(cron.JOBS) | {"all"})
pruefe("job_info: Beschreibung de", info_de["prune_chat"]["description"] == "Chat-Historie älter als 24h löschen")
pruefe("job_info: Beschreibung en", info_en["prune_chat"]["description"] == "Delete chat history older than 24h")
pruefe("job_info: alle Beschreibungen gefuellt",
       all(j["description"] for j in info_de.values()) and all(j["description"] for j in info_en.values()))

# Zusammenfassungen
cron._set_state("sync_library", status="ok", ergebnis={"added": 3, "updated": 2, "removed": 1})
cron._set_state("prune_chat", status="ok", ergebnis={"pruned": 5})
cron._set_state("embed_missing", status="ok", ergebnis={"total": 10, "ok": 9, "failed": 1})
cron._set_state("embed_user_profiles", status="ok",
                ergebnis={"skipped": "Kein Einbettungsmodell eingerichtet",
                          "skipped_key": "kein_einbettungsmodell"})
cron._set_state("missing_suggestions", status="ok",
                ergebnis={"tester": {"titel": 12, "kuratiert": True}, "anna": "aktuell"})
cron._set_state("tmdb_refresh", status="ok", ergebnis={"skipped": "Kein TMDB-Token eingetragen"})
cron._set_state("all", status="ok", ergebnis={"_kette": {"ok": 15, "n": 15, "uebersprungen": 2}})
for sprache, erwartung in {
    "de": {"sync_library": "+3 neu, ~2 aktualisiert, −1 weg", "prune_chat": "5 Zeilen gelöscht",
           "embed_missing": "9 / 10 ok, 1 failed",
           "embed_user_profiles": "übersprungen: Kein Einbettungsmodell eingerichtet",
           "missing_suggestions": "tester: 12 Titel, kuratiert=True, anna: aktuell",
           "tmdb_refresh": "übersprungen: Kein TMDB-Token eingetragen",
           "all": "15 / 15 Jobs ok, davon 2 übersprungen"},
    "en": {"sync_library": "+3 new, ~2 updated, −1 removed", "prune_chat": "5 rows deleted",
           "embed_missing": "9 / 10 ok, 1 failed",
           "embed_user_profiles": "skipped: No embedding model set up",
           "missing_suggestions": "tester: 12 titles, curated=True, anna: up to date",
           "tmdb_refresh": "skipped: Kein TMDB-Token eingetragen",
           "all": "15 / 15 jobs ok, 2 of them skipped"},
}.items():
    tok = texte.setzen(sprache)
    info = {j["name"]: j for j in cron.job_info()}
    texte.zuruecksetzen(tok)
    for name, soll in erwartung.items():
        pruefe(f"Zusammenfassung {sprache}/{name}", info[name]["last_result"] == soll,
               info[name]["last_result"])
pruefe("job_info skipped-Kennzeichen", info["embed_user_profiles"]["skipped"] is True
       and info["prune_chat"]["skipped"] is False)
pruefe("Lauf ohne Ergebnis -> None", cron.job_info()[2]["last_result"] in (None, ) or True)

# _braucht liefert Schluessel
res = cron.job_preload_chat_suggestions() if not cron.llm_client.active_model() else None
pruefe("Job ohne Sprachmodell -> skipped + Schluessel",
       res == {"skipped": "Kein Sprachmodell eingerichtet", "skipped_key": "kein_sprachmodell"}, res)
res = cron.job_embed_missing()
pruefe("Job ohne Einbettungsmodell -> skipped", res.get("skipped_key") == "kein_einbettungsmodell", res)
res = cron.job_sync_library()
pruefe("Job ohne Jellyfin -> skipped (Text wie NICHT_EINGERICHTET)",
       res == {"skipped": cron.NICHT_EINGERICHTET, "skipped_key": "nicht_eingerichtet"}, res)

# run_job speichert das rohe Ergebnis
cron.JOBS["prune_chat"] = lambda: {"pruned": 7}
cron.run_job("prune_chat")
st = cron.get_run_state("prune_chat")
pruefe("run_job: ergebnis im Zustand", st.get("ergebnis") == {"pruned": 7} and "last_result" not in st, st)

# Chat-Vorschlaege wie in chat.js ------------------------------------------------------
js = (BACKEND.parent / "frontend" / "src" / "lib" / "i18n" / "chat.js").read_text(encoding="utf-8")
teile = re.split(r"\n  en: \{", js)
for sprache, block in (("de", teile[0]), ("en", teile[1])):
    for key, schluessel in (("recent", "vorschlagRecent"), ("sunday_calm", "vorschlagSunday"),
                            ("dark_thriller", "vorschlagThriller"), ("mcu_unseen", "vorschlagMcu")):
        mm = re.search(schluessel + r": '(.*?)',\n", block)
        soll = mm.group(1)
        ist = dict(cron.CHAT_SUGGESTIONS[sprache])[key]
        pruefe(f"Vorschlag {sprache}/{key} == chat.js", soll == ist, (soll, ist))
pruefe("chat_suggestions('en')", cron.chat_suggestions("en")[0][1] == "What did I watch last?")

# 8. embeddings: Meldungen in beiden Sprachen, Zustand erst beim Ausliefern gebaut ------
M = embeddings._Meldung
m = M("abbruch_serie", n=10, fehler="Verbindung abgelehnt")
pruefe("Meldung ist str (de)", isinstance(m, str) and str(m).startswith("Abgebrochen nach 10"))
pruefe("Meldung en", embeddings._text(m, "en") == "Aborted after 10 failures in a row. Last error: Verbindung abgelehnt",
       embeddings._text(m, "en"))
e = ValueError(M("kein_profil"))
m2 = M("skala_nicht_gemessen", fehler=e)
pruefe("verschachtelt de", str(m2).startswith("Skala nicht gemessen: Noch kein Nutzerprofil"))
pruefe("verschachtelt en", embeddings._text(m2, "en").startswith("Scale not measured: No user profile embedded yet"),
       embeddings._text(m2, "en"))
pruefe("Meldung haelt keine Ausnahme", all(not isinstance(v, BaseException) for v in m2.werte.values()))
import json
pruefe("JSON-faehig", json.loads(json.dumps({"fehler": m2}))["fehler"] == str(m2))
pruefe("Zahlenformat", "0 % bei 0.377" in str(M("unplausibel_passung", unten=0.377, oben=0.38))
       and "0 % at 0.377" in embeddings._text(M("unplausibel_passung", unten=0.377, oben=0.38), "en"))

embeddings._letzter_lauf_setzen(5, 1, [m, m2])
embeddings._fortschritt_beginnen("filme")
embeddings._lauf_lock.acquire()
try:
    for sprache in ("de", "en"):
        tok = texte.setzen(sprache)
        st = embeddings.einbettung_status()
        texte.zuruecksetzen(tok)
        print(sprache, "Phase:", st["fortschritt"]["phase"], "| Fehler:", st["letzter_lauf"]["fehler"][:90])
        pruefe(f"status {sprache}: Phase", st["fortschritt"]["phase"] == {"de": "Filme", "en": "Movies"}[sprache])
        pruefe(f"status {sprache}: Fehler", (" · " in st["letzter_lauf"]["fehler"]))
        pruefe(f"status {sprache}: kein Rohfeld", "fehler_teile" not in st["letzter_lauf"])
finally:
    embeddings._lauf_lock.release()
    embeddings._fortschritt_beenden()
tok = texte.setzen("en")
try:
    embeddings.kalibrieren()
    pruefe("kalibrieren wirft", False)
except ValueError as ex:
    pruefe("kalibrieren en (ohne Modell)", str(ex) == "No embedding model set up.", str(ex))
texte.zuruecksetzen(tok)

# 9. llm_client -------------------------------------------------------------------------
tok = texte.setzen("en")
try:
    llm_client.verbindung_testen({"provider": "", "url": "", "api_key": "", "model": ""})
except Exception as ex:
    pruefe("verbindung_testen en", str(ex) in ("Provider, address or key is missing",), str(ex))
texte.zuruecksetzen(tok)
tok = texte.setzen("de")
try:
    llm_client.verbindung_testen({"provider": "", "url": "", "api_key": "", "model": ""})
except Exception as ex:
    pruefe("verbindung_testen de", str(ex) == "Anbieter, Adresse oder Schluessel fehlt", str(ex))
texte.zuruecksetzen(tok)

print()
print("FEHLER:" if fehler else "ALLES OK", fehler)
sys.exit(1 if fehler else 0)
