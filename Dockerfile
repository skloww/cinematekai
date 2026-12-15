# CinematekAI - ein Image fuer Oberflaeche und Backend.
#
# Gebaut wird aus dem Repo-Wurzelordner (docker compose build tut dasselbe):
#
#     docker build -t cinematekai:latest .
#
# Stufe 1 baut die SvelteKit-Oberflaeche zu statischen Dateien, Stufe 2 ist
# das Python-Backend, das diese Dateien neben der API unter demselben Port
# ausliefert (server.py). Node wird nur zum Bauen gebraucht und landet nicht
# im fertigen Image - frueher lief dafuer ein zweiter Container dauerhaft mit.

# ---------------------------------------------------------------------------
# Stufe 1: Oberflaeche
# ---------------------------------------------------------------------------
# Node 22 (LTS) statt 20: Node 20 bekommt seit Ende April 2026 keine
# Sicherheitsupdates mehr. Betrifft nur das Bauen - im fertigen Image steckt
# kein Node.
#
# --platform=$BUILDPLATFORM: Die Oberflaeche sind am Ende nur HTML-, CSS- und
# JS-Dateien, fuer jede Plattform dieselben. Diese Stufe laeuft deshalb immer
# auf der Plattform, auf der gebaut wird - beim Bau fuer arm64 auf einem
# x86-Rechner also ohne Emulation (die machte npm ci und vite um ein
# Vielfaches langsamer). Nur Stufe 2 wird fuer die Zielplattform gebaut.
FROM --platform=$BUILDPLATFORM node:22-alpine AS oberflaeche
WORKDIR /src

# Erst nur die Paketlisten: solange sie sich nicht aendern, nimmt Docker die
# installierten Pakete aus dem Zwischenspeicher, und eine geaenderte
# Svelte-Datei baut erst ab dem naechsten COPY neu. npm ci haelt sich exakt
# an das Lockfile - derselbe Stand wie beim Entwickeln, kein stilles Update.
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund

# node_modules und alte Builds haelt .dockerignore fern. Kaemen die Pakete
# vom Windows-Rechner mit, ueberschrieben sie die eben fuer Linux
# installierten (esbuild und rollup bringen je Plattform eigene Programme mit).
COPY frontend/ ./
RUN npm run build

# ---------------------------------------------------------------------------
# Stufe 2: Laufzeit
# ---------------------------------------------------------------------------
# Ausdruecklich Debian 13 (trixie): erst dort gibt es QuickJS in der Fassung
# 2025.04.26, die yt-dlp ohne minutenlange Wartezeiten nutzen kann (siehe unten).
FROM python:3.12-slim-trixie

WORKDIR /app

# curl nur fuer den HEALTHCHECK. Einen Compiler (frueher build-essential)
# braucht es nicht: die kompilierten Abhaengigkeiten (numpy, pydantic-core,
# SQLAlchemy/greenlet, PyYAML, uvloop, httptools, watchfiles, websockets) gibt
# es fuer Python 3.12 auf x86_64 und aarch64 als fertige Wheels (auf PyPI
# nachgesehen am 14.10.2026, fuer alle installierten Pakete erneut am
# 09.12.2026). Faellt ein Bau doch auf das Kompilieren aus dem Quelltext
# zurueck, hier build-essential wieder ergaenzen.
#
# quickjs (Programm qjs, etwa 1 MB) nur fuer die Trailer-Clips: yt-dlp braucht
# fuer YouTube eine JavaScript-Laufzeit. Vorgabe dort ist deno (rund 90 MB);
# QuickJS ab 2025-04-26 wird ebenso unterstuetzt. yt-dlp selbst steckt nicht
# im Image, es liegt in data/werkzeuge und wird im Admin-Bereich mit einem
# Klick aktualisiert (trailerclips.py) - YouTube weist alte Fassungen ab.
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl quickjs \
 && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Nur die Module der obersten Ebene. Die Wegwerf-Skripte in backend/dev/
# landen dadurch nicht im Image (und schon gar nicht im Build-Kontext, siehe
# .dockerignore).
COPY backend/*.py ./
COPY --from=oberflaeche /src/build ./static

# CINEMATEKAI_CONFIG wird nur noch fuer die einmalige Uebernahme einer alten
# config.yaml gelesen (settings.py); fehlt die Datei, startet alles trotzdem.
# PYTHONUNBUFFERED, damit Log-Zeilen sofort in `docker logs` stehen und nicht
# erst, wenn ein Puffer voll ist.
ENV CINEMATEKAI_DATA=/app/data \
    CINEMATEKAI_STATIC=/app/static \
    CINEMATEKAI_CONFIG=/app/config.yaml \
    PYTHONUNBUFFERED=1

EXPOSE 8095

# Bewusst ueber /api/health und nicht /health: so nimmt die Pruefung denselben
# Weg durch server.py wie jede API-Anfrage aus dem Browser (Praefix abnehmen,
# weiter an main.app). /health ohne Praefix bleibt fuer ein externes
# Monitoring erhalten, das den Dienst ohne /api-Praefix abfragt.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD curl -fsS http://localhost:8095/api/health || exit 1

CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8095"]
