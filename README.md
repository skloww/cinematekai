# CinematekAI

**English** | [Deutsch](README.de.md)

**What should we watch tonight?** CinematekAI answers that from the films and series already in your Jellyfin
library. It is a self-hosted web app for you or your whole household: an AI curator picks a movie of the day, you
can search by mood, every film shows how well it fits you, you can chat about your collection, and when several of
you watch together, it looks for what suits everyone.

> [!WARNING]
> **Vibe-coded, not reviewed.** CinematekAI was written almost entirely with an AI coding assistant ("vibe
> coding"). The code has not been reviewed line by line by an experienced developer. There is no guarantee of
> security or correctness - use it at your own risk, ideally only in your home network and not directly reachable
> from the internet.

*CinematekAI is an independent hobby project and is not affiliated with CINEMATEK, the Royal Film Archive of
Belgium.*

## Why CinematekAI?

Many recommendation tools for Jellyfin look for new titles to request or download. CinematekAI starts from the
other end: what is already on your server.

- **Five ways to pick, all from your own library.** Movie of the day, mood search, match in percent, watch
  together and chat work with the titles already in your Jellyfin library. Nothing is requested or downloaded automatically, so no film
  lands on your disk uninvited.
- **Set up in the browser.** One container with the database and vector index built in: no separate database
  server, no configuration file, no `.env`. A five-step wizard does the rest, and later changes apply without a
  restart.
- **Made for the whole household.** Each person signs in with their own Jellyfin account and picks German or
  English. Everyone only sees what their account may see: library access, parental rating limit and blocked tags
  apply to lists, search, recommendations, chat, posters and trailers.
- **Picks for the whole sofa.** Choose who is watching and get titles that suit everyone, with the match for each
  person - on its own page and in the chat. Only people who switched this on themselves can be picked, and the
  others see how well a title suits them, not what they have watched.
- **A fallback model and an AI log.** If the main model fails or stalls, an optional fallback model can take over.
  The AI log keeps every language model call for 180 days and shows admins, per task and model, the success rate,
  response times and how often the fallback was needed.
- **Privacy built in.** Chat and embeddings are set up separately and can run locally, in the cloud or mixed; with
  local models, none of your library data goes to a cloud AI service. No telemetry, the fonts ship with the app,
  and API keys never reach the browser.
- **Runs beside Jellyfin, not inside it.** CinematekAI is its own app, not a plugin, and talks to Jellyfin over its
  API. It works with Jellyfin 12, which accepts API keys only in the `Authorization` header.

## Screenshots

<p>
  <img src="docs/screenshots/en/start-desktop.webp" alt="Start page with the movie of the day, picked and explained by the AI curator" width="49%">
  <img src="docs/screenshots/en/gemeinsam-desktop.webp" alt="Watch together: titles for two people with the match for each" width="49%">
</p>
<p>
  <img src="docs/screenshots/en/chat-desktop.webp" alt="Chat: asked whether it would recommend a title, it answers with a clear verdict" width="49%">
  <img src="docs/screenshots/en/konto-desktop.webp" alt="My account: what happens when someone marks a movie as watched together" width="49%">
</p>
<p>
  <img src="docs/screenshots/en/start-mobil.webp" alt="Start page on a phone" width="24%">
  <img src="docs/screenshots/en/gesehen-frage-mobil.webp" alt="Question after a movie was marked as watched together" width="24%">
  <img src="docs/screenshots/en/aufraeumen-mobil.webp" alt="Clean-up suggestions for admins on a phone" width="24%">
</p>

*All screenshots show a made-up demo library: titles, people and posters are invented, and Jellyfin and the
language model are simulated ([tools/demo](tools/demo)).*

## Features

- **Movie of the day** - for each person, an AI curator picks one film from your library and explains the choice.
  Without a suitable language model the pick is made mechanically.
- **Search by mood** - describe what you feel like ("a funny animal film for kids") and get matching titles.
  Genres and requests for children are recognised from the text; for children, titles with too high an age rating
  are left out. This needs only the embedding model, no language model.
- **Match in percent** - every film shows how well it fits you, based on what you have watched and rated.
- **Watch together** - pick up to five people and get titles that everyone may see and nobody has watched yet,
  optionally for a mood. Each card shows the match for every person; the shared score counts the person a title
  suits least, so no single taste decides. If your tastes hardly overlap, it says so. On request, the AI explains
  why a title suits the group. In the chat, "Together with:" asks for everyone at once. Taking part is switched on
  by each person for themselves. To decide, start a swipe round (first title everyone says yes to wins) or a veto
  round (everyone strikes one): each person votes on their own phone, and nobody sees who voted for what. When your
  tastes are far apart, "Tonight it's Ben's turn" suggests whose taste got its way least often lately.
- **Chat about your collection** - ask for suggestions and the answer comes from the films and series you actually
  own. The chat knows runtimes and audio languages ("under 90 minutes, with German audio") and gives a clear yes,
  rather not or no when you ask whether it would recommend a title.
- **More on the start page** - continue watching, a series of the week, "How much time do you have?" (unwatched
  films that fit your evening), "Out of your bubble" (genres you don't usually watch), "Keep going or drop it?" for
  series you got stuck in, and a watchlist.
- **Movies and series** with favourites and ratings that are written back to Jellyfin.
- **My account** - each person decides for themselves: whether they take part in "Watch together", what happens
  when someone marks a movie as watched together with them (ask every time, apply without asking, never), whether
  others see their favourite movie there, and "Getting to know you" - three short questions about your taste that
  help while you haven't watched much yet. Only the result is kept, only you see it, and you can delete it.
- **Lists in Jellyfin** (optional, each person for themselves under My account) - "CinematekAI · For you" (film of
  the day and the other picks of the day) and "CinematekAI · Watchlist" appear as private playlists in your own
  Jellyfin account and stay up to date, so your picks are ready on the TV in any Jellyfin app. Under "Watch
  together", "Save in Jellyfin" stores the movies shown as "CinematekAI · Together". Movies only; switching off
  removes the lists again.
- **Clean-up for admins** - titles that probably nobody needs any more: long in the library, not watched for a long
  time and not suiting anyone. For series that stay, also single seasons nobody still has ahead - whoever is in
  season 4 keeps season 4 and later. Only categories, never who watched what, and nothing is deleted automatically.

### Optional: TMDB

With a free [TMDB](https://www.themoviedb.org) token, the start page also shows **Missing from your collection**: good
films you do not have yet, taken from TMDB's "people who liked this also liked" lists for the titles you have
watched. With a [Seerr](https://github.com/seerr-team/seerr) address (formerly Jellyseerr) set, each title links
straight to its page in Seerr, where you can request it yourself - nothing is requested automatically.

### Optional: Seerr requests

With Seerr's API key (Admin -> Settings -> Seerr), CinematekAI also reads who requested what. Once a requested title
is in your library, it shows up on the requester's home page under **You requested** and moves up slightly in their
suggestions for a while. Clean-up leaves out anything requested in the last twelve months. CinematekAI only reads;
it never requests or changes anything in Seerr.

### Optional: Radarr and Sonarr

With the addresses of [Radarr](https://radarr.video) and [Sonarr](https://sonarr.tv) set (Admin -> Settings ->
Radarr and Sonarr), Clean-up links every movie to its page in Radarr and every series to Sonarr - the best place to
delete it, files included, since a title deleted only in Jellyfin may be downloaded again. No key is needed:
CinematekAI only builds the links and never reads or changes anything there.

### Optional: Trailer clips

The pick of the day plays a silent clip from the trailer: `backdrops/trailer.mp4` in the title's folder, where
Jellyfin looks for theme videos (Jellyfin plays it behind the details page; switch on "Theme videos" in the Jellyfin
app). Under Admin -> Settings -> Trailers you choose one of three modes:

- **No trailers** - CinematekAI plays none and creates none. The media folder is neither read nor written and does
  not need to be mounted.
- **Play only** (default) - existing clips are played. Nothing is downloaded and nothing is written; a read-only
  mount is enough.
- **Play and create** - CinematekAI also creates a 25-second clip for every movie and series that has none. Only in
  this mode does it download anything or write to the media folder:
  - Official studio trailers come first (from TMDB and Jellyfin's trailer links), channels that put their own logo
    on trailers last. The clip starts after the studio logo and rating card. A clip from a weaker source is
    replaced once an official trailer turns up.
  - It runs at the end of the daily run: up to 40 new clips and 15 replacements per run, one after the other, so
    the first run on a large library takes a few days. Titles without a trailer are tried again after 30 days.
  - Downloads use [yt-dlp](https://github.com/yt-dlp/yt-dlp). It is not part of the image: the admin installs it
    with one click and sees when a new version is out - YouTube rejects old versions sooner or later. It comes from
    the official GitHub releases and is checked against their checksum; the previous version is kept for going
    back.
  - The media folder must be mounted **writable** (without `:ro`). CinematekAI only ever writes
    `backdrops/trailer.mp4` (with a hidden temporary file next to it just before) and leaves a title alone if it
    shares its folder with other titles. It finds the folders even if Jellyfin sees them under a different path.
  - Clips with sound or longer than 35 seconds came from somewhere else (another tool, your own) and are never
    replaced.
  - Switching to another mode stops a run that is already going before the next title.

## Requirements

- A **Jellyfin** server and an account with administrator rights (used once, for setup).
- A **language model provider** for the AI features (chat, curator, explanations). Without one, the daily pick
  stays purely mechanical.
- An **embedding model** for search and match values, for example [Ollama](https://ollama.com) running locally
  with `bge-m3`:

```bash
ollama pull bge-m3
```

Optional: a free [TMDB](https://www.themoviedb.org) API read access token (needed for "Missing from your collection")
and a Seerr address.

## Quick start

With `docker run`:

```bash
docker run -d --name cinematekai --restart unless-stopped -p 8095:8095 -v ./data:/app/data ghcr.io/skaski04/cinematekai:latest
```

Or with Compose - clone or download this repository, then, in the folder with `docker-compose.yml`:

```bash
docker compose up -d
```

Open `http://<your-server>:8095`. The first visit starts the setup wizard.

- The image is available for 64-bit x86 (`linux/amd64`) and 64-bit ARM (`linux/arm64`, for example a Raspberry Pi
  4 or 5 with a 64-bit system); Docker pulls the matching one.
- Set the time zone of the daily jobs with `-e TZ=Europe/London` (Compose: `TZ` in the file). The default is
  `Europe/Berlin`; the wizard also offers your browser's zone.
- **Local trailers (optional):** mount your media folder, for example `-v /path/to/media:/media:ro`. Read-only is
  enough for playing clips; drop `:ro` only for the mode "Play and create" (see *Optional: Trailer clips*). If you
  mount it somewhere other than `/media`, enter that path under *Admin -> Settings* as "Media path in the
  container". It does not have to match the path Jellyfin uses.

## Setup in the browser

The wizard has five steps. Everything can be changed later under **Admin -> Settings**, without a restart.

1. **Jellyfin** - enter the address (as the container sees it, see below) and sign in with a Jellyfin
   administrator. CinematekAI creates its own API key in Jellyfin; your password is not stored. The person who
   sets it up becomes the first admin of CinematekAI; further Jellyfin users are added to an allowlist by an admin.
2. **Language model** - for chat, the curator and explanations. Optional.
3. **Embeddings** - for search and match values. Without them there is no search by mood.
4. **Extras** - all optional: the time of the nightly run and its time zone, and a fallback model that takes over
   when the main model fails.
5. **Read the library** - runs the whole chain once (sync, embed, daily picks). With a local embedding model on a
   CPU this can take hours for a large library; progress is shown.

Step 4 is also where the TMDB token and the Seerr address go (see [Optional: TMDB](#optional-tmdb)).

## Supported providers

Chat and embeddings are configured separately, so you can mix them (for instance a cloud chat model with local
embeddings).

| Provider | Chat | Embeddings | Note |
|---|:-:|:-:|---|
| OpenAI | yes | yes | e.g. `text-embedding-3-small` |
| Anthropic (Claude) | yes | - | official SDK; models e.g. `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5`; no embedding service, use e.g. Voyage AI for that |
| Google Gemini | yes | yes | key from Google AI Studio; e.g. `gemini-embedding-001` |
| Mistral AI | yes | yes | `mistral-embed` |
| DeepSeek | yes | - | |
| OpenRouter | yes | - | many models under one key |
| Groq | yes | - | |
| Together AI | yes | yes | |
| Fireworks AI | yes | yes | |
| xAI (Grok) | yes | - | |
| Cerebras | yes | - | |
| Cohere | yes | yes | e.g. `embed-multilingual-v3.0` |
| ArliAI | yes | - | the Core plan allows only one request at a time |
| NVIDIA | yes | - | |
| Voyage AI | - | yes | e.g. `voyage-3.5` |
| Jina AI | - | yes | e.g. `jina-embeddings-v3` |
| Azure OpenAI | yes | yes | address `https://<resource>.openai.azure.com/openai/v1`, model = name of the deployment |
| Ollama | yes | yes | talked to through its own API so the context window can be set |
| LM Studio | yes | yes | |
| Other (OpenAI-compatible) | yes | yes | vLLM, LocalAI, llama.cpp, LiteLLM and anything that speaks `/chat/completions` |

**Context window.** The AI curator and the full library catalogue in the chat need a main model with a
context window of at least 16,000 tokens (field "Context window (tokens)" in the provider form). With a
smaller window the curator is skipped, so the daily pick stays mechanical, and the chat works without the
catalogue.

## Good to know

- **`localhost` inside the container is the container itself.** If Jellyfin, Ollama or LM Studio run on the
  host or on another machine, enter that machine's network address (for example `http://<host>:11434`),
  not `localhost`.
- **Cloud embeddings send data to the provider.** Title, plot, cast and genres of every film in your library are
  sent to it. Cloud language models see whatever the chat or curator puts into a prompt, such as titles. If that
  is not acceptable, use local models.
- **"Getting to know you" sends your answers to the language model set up here.** Before the first question it says
  which one and whether it runs in your network or in the cloud. Only the result is stored; it goes along with your
  own chat questions, never into the chat for several people.
- **A new embedding model means re-embedding the whole library.** The vectors of the old model are kept, so
  switching back is instant. The percentage scale is re-measured for the new model (Admin -> Settings ->
  Embeddings -> "Re-measure scale").
- **Keys never leave the backend.** The interface only shows whether a key is set and its last four characters. If you
  change the provider or address without entering a new key, the old key is discarded so that it cannot reach
  the wrong provider.
- **Everyone only sees what their Jellyfin account may see.** Lists, search, recommendations, chat, posters and
  trailers follow the account's library access, parental rating limit and blocked tags in Jellyfin. CinematekAI
  reads these rights at every sync (sign-in, the daily run, "Sync"). Until a person's first successful sync it
  shows them no titles at all, says why and retries the sync on its own.
- **Jellyfin is read in bulk, not polled.** The library and everyone's watch state are read in the daily run; an
  admin can start a library sync with "Sync", and each person's watch state is also read when they sign in. In
  between, lists, search, recommendations and chat work from CinematekAI's own copy, so something you just watched
  in Jellyfin shows up after the next sync. Posters and episode lists are fetched from Jellyfin when you open them,
  trailer clips are read from the mounted media folder (at the path Jellyfin reports), and favourites and ratings
  you set are written back to Jellyfin.

## Data and backup

Everything the app keeps - database, vector index, settings including API keys - lives in `/app/data`
(`./data` in the examples above). **That folder is all you need to back up.** Stop the container while you copy
it, or the copy may be inconsistent. Treat it as confidential: it contains your API keys.

Lists fetched from TMDB and all cached suggestions are deleted automatically after 170 days at the latest, because
TMDB's terms of use allow caching its data for no more than six months.

## Updating

With Compose:

```bash
docker compose pull && docker compose up -d
```

With `docker run`: fetch the new image, remove the old container and start it again with the same command as in
the quick start (your data in `./data` stays):

```bash
docker pull ghcr.io/skaski04/cinematekai:latest
```

```bash
docker rm -f cinematekai
```

Your data is kept; database changes are applied automatically at start. Besides `latest` there are fixed tags such
as `1`, `1.3` and `1.3.0` if you prefer to update deliberately.

**Updating from 1.0.x to 1.1 or later:** since 1.1 the vectors live in the database instead of a separate ChromaDB
index. To keep them, export them once **before** updating, while the old container is still running (but not in
the middle of an embedding run) - from the folder with a copy of this repository (or download
`tools/chroma_export.py` first):

```bash
docker exec -i cinematekai python - < tools/chroma_export.py
```

Then update as above; the new version imports the export when it first starts. Without the export the library is
embedded again automatically - in the daily run, or right away with Admin -> Settings -> Embeddings -> "Embed
missing". With a local model on a CPU that takes hours, and until then search and match values stay empty. The old
folder `data/chroma` is left untouched, so you can still go back to 1.0.x; once everything works you can delete
the folder.

## Build it yourself

```bash
docker build -t cinematekai .
```

For another platform than the one you build on, for example ARM on an x86 machine (needs Docker Buildx and QEMU):
`docker buildx build --platform linux/arm64 -t cinematekai --load .`

To build with Compose instead, uncomment `build: .` in `docker-compose.yml` and run `docker compose up -d --build`.
Local additions to the Compose file (paths, ports, limits) can go into a `docker-compose.override.yml` next to it,
which Compose loads automatically.

## Development

Backend (Python 3.12), from the repository root:

```bash
pip install -r backend/requirements.txt
```

```bash
cd backend && CINEMATEKAI_DATA=../data CINEMATEKAI_STATIC=../frontend/build uvicorn server:app --port 8095
```

Frontend (Node 22 or newer, SvelteKit):

```bash
cd frontend && npm install && npm run dev
```

The Vite dev server (port 5173) forwards `/api` to `http://localhost:8095`; set `BACKEND_URL` to use another
target. `npm run build` creates the static interface in `frontend/build`, which the backend serves when
`CINEMATEKAI_STATIC` points to it.

| Environment variable | Meaning | Default |
|---|---|---|
| `CINEMATEKAI_DATA` | folder for database, vectors and settings | `/app/data` |
| `CINEMATEKAI_STATIC` | built web interface that the backend serves | `/app/static` |
| `CINEMATEKAI_CORS_REGEX` | pattern for allowed cross-origin sites; only needed if the interface is served from a different address than the API | off (not needed: interface and API share one address) |
| `CINEMATEKAI_API_DOCS` | `1` turns on the automatic API documentation under `/api/docs`, `/api/redoc` and `/api/openapi.json` | off |
| `TZ` | default time zone of the daily jobs | `Europe/Berlin` |

Tests, from the repository root (Python 3.12 with `backend/requirements.txt`; no Jellyfin, AI service or internet
needed, every outside service is replaced by a stand-in):

```bash
python tests/alle_tests.py
```

A name restricts the run, for example `python tests/alle_tests.py paket18`. GitHub Actions runs the tests and builds
the interface on every push; an image is only published when both pass.

## Ports and endpoints

| What | Where |
|---|---|
| Web interface and API | port `8095` (the API under `/api/...`) |
| Health check | `/health` returns `{"ok": true}` plus the running `version` (the container's own check uses `/api/health`) |
| Metrics | `/metrics` in Prometheus text format: counters and states only, no titles or names |

`/health` and `/metrics` need no sign-in so that monitoring tools can reach them. Do not publish the port to the
internet without a reverse proxy that restricts access.

## Third-party

- **Fonts** - *Cormorant Garamond* and *DM Sans* are bundled under `frontend/static/fonts` so the interface makes
  no requests to external font servers. Both are licensed under the
  [SIL Open Font License 1.1](https://openfontlicense.org); copyright notices and the license text are in
  `frontend/static/fonts/OFL-CormorantGaramond.txt` and `frontend/static/fonts/OFL-DMSans.txt`.
- **Movie data** - titles and posters in the "Missing from your collection" list, and the "people who liked this
  also liked" lists that feed into the recommendations, come from [TMDB](https://www.themoviedb.org). This product
  uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB.
- **TMDB logo** - `frontend/static/tmdb/tmdb-logo.svg` is TMDB's unmodified "Alt short (blue)" logo from its
  [logos & attribution](https://www.themoviedb.org/about/logos-attribution) page. The logo is a trademark of TMDB and
  is used according to TMDB's attribution rules: together with the notice above in the credits at the bottom of the
  pages, and as a source mark next to "Missing from your collection", always smaller than the CinematekAI logo. It is
  not covered by this project's license.
- **Software** - FastAPI, SQLModel, NumPy, APScheduler, SvelteKit and other open-source packages; see
  `backend/requirements.txt` and `frontend/package.json` for the full list.
- **Trailer clips** - the image contains [FFmpeg](https://ffmpeg.org) as it ships with the
  [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) package (a separate program under the GPL; its source
  is available from ffmpeg.org) and [QuickJS](https://bellard.org/quickjs/) from Debian (MIT).
  [yt-dlp](https://github.com/yt-dlp/yt-dlp) (Unlicense) is not part of the image; an admin downloads it from its
  GitHub releases. These programs are not covered by this project's license.

## License

CinematekAI is licensed under the [PolyForm Noncommercial License 1.0.0](LICENSE).

Free to use for private use, education, research and charitable or other noncommercial organizations. **Commercial
use is not permitted.** If you want to use CinematekAI commercially, get in touch through GitHub.
