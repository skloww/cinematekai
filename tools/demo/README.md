# Demo library

The screenshots in the README come from here. Everything is made up: titles, plots, people, accounts and posters
(`katalog.py`, posters rendered by `poster.py`). No real library, no TMDB data, no images from anywhere else.

`demo.py` starts the real backend with the built interface (`frontend/build`) on `127.0.0.1`, with a fresh data
folder in the temp directory. Jellyfin and the language model are simulated inside the same process
(`jellyfin_nachbau.py`, `ki_nachbau.py`, `ki_kurator.py`); every other network connection is blocked. The
simulated embedding model is called `bge-m3` so that the app uses its fixed match scale.

```
cd frontend && npm run build && cd ..
python tools/demo/demo.py --sprache en --port 8198      # wait for "DEMO bereit"
python tools/demo/bilder.py --sprache en --url http://127.0.0.1:8198
```

Sign in as Mira (admin), Jonas, Lea or Pip (a child account limited to age rating 6) with any password.
`bilder.py` writes `docs/screenshots/<language>/`; at the end it marks a movie as watched together, so restart
the demo before using it any further.

Needs the Python packages from `backend/requirements.txt` plus `websocket-client`, and Edge or Chrome for the
posters and screenshots (`cdp.py`).
