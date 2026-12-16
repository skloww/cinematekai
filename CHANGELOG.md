# Changelog

All notable changes to this project are documented in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [1.3.2] - 2026-12-16

### Security
- Vite 6.4.5 -> 6.4.6, which fixes an advisory published on the day of 1.3.1 (arbitrary code execution through a
  crafted request to a network-exposed development server; it only applies when the Vite development server is
  started with `--host`). CinematekAI uses Vite only to build the web interface: the image contains neither Node nor a
  development server, so nothing in a running installation was affected.
- Still open, unchanged from 1.3.1: the SvelteKit advisories that are only fixed in version 3 (see below).

## [1.3.1] - 2026-12-16

### Security
- Closes the open dependency advisories that have a fix within the current major versions: `opentelemetry-api`
  1.45.1 -> 1.45.2 (denial of service through quadratic-time parsing of a `traceparent` header; tracing is switched
  off in CinematekAI, so no such header is parsed) and the build tools SvelteKit 2.70.4, Vite 6.4.5 and
  adapter-static 3.0.11. The build tools only run while the web interface is built; the image contains no Node.
- Still open: SvelteKit advisories that are only fixed in version 3 (remote-function forms, enhanced form submissions,
  headers of prerendered pages). CinematekAI uses none of these features (the interface is a static single-page app,
  `ssr` and `prerender` are off, there are no server forms), and SvelteKit does not run in the image. Version 3
  needs Vite 8 and a newer Svelte plugin, so it follows with a larger update of the build tools.

## [1.3.0] - 2026-12-11

Coming from 1.1.0: 1.2.0 was not published on its own, so this release also brings everything listed under 1.2.0
below. Read the notes of both versions, and back up `data/` before updating.

### Added

- **My account** (new page; click your name at the top): settings that only you change for yourself - taking part
  in "Watch together", what happens when someone marks a movie as watched together with you, your favourite movie
  and "Getting to know you". "What the others see about you" lists exactly that.
- **Watched together.** After an evening together, one person marks the movie under "Together" as watched by the
  group. In Jellyfin it is marked as watched for that person right away (undo within two minutes). For everyone else
  their own setting decides: "Ask me every time" (default; a question the next time they open CinematekAI),
  "Apply without asking" (marked in Jellyfin, with a notice and an undo button) or "Never".
  - The person who marks gets no feedback on what the others set or answered: the reply is the same in every case.
  - A movie someone has already watched stays as it is. If something changed in the meantime (for example, they
    watched it themselves), an undo leaves it alone and says so.
  - Questions and notices expire after 14 days, only appear if the person may still see the movie, and are shown
    one at a time. At most 20 marks per person and day.
  - If Jellyfin cannot take an undo back, nothing is deleted locally and you can try again.
- **Show your favourite movie** (off by default). When you watch with others, "Together" shows up to three of your
  Jellyfin favourites that the others don't know yet, labelled with your name. The others see only these titles - not
  your other favourites, your history or your ratings - and none of it goes to the language model.
- **Getting to know you.** Three short questions (what you like, what you'd rather not see, whether you watch with
  children). The configured language model reads favourite genres, favourite titles and no-go genres from your
  answers; you see the result and save it, change your answers or discard it.
  - A notice before the first question says where the answers go (the provider of the language model, and whether
    it runs in your network or at a cloud provider), that the saved result goes along with your chat questions, and
    which model takes over if the main one fails.
  - Only the result is stored, never the answers. Only you see it, on "My account", and you can delete it at any
    time; your taste profile is then computed again without it.
  - It only affects your own picks and your own chat: favourite genres and titles feed into your taste profile, and
    no-go genres are no longer suggested unless you ask for them. It is not used in the chat for several people.
  - Genres from your own words win over the model: a genre you mention only as a no-go never ends up as a favourite.
- **Clean-up** (Admin -> Clean-up): titles that probably nobody needs any more - in the library for more than six
  months, not watched by anyone who may see it for a year, nobody's favourite or on a watchlist, not rated well, not
  started, and with a match below 35 % for everyone.
  - Only categories ("Never watched", "Not watched for a long time"), no numbers per person and not who watched
    what. With fewer than three accounts the categories are combined, and so are titles that fewer than three
    accounts may see. An admin only sees titles their own account may see.
  - Nothing is deleted: "Open in Jellyfin" leads to the title, where you delete it by hand. "Keep" takes a title off
    the list for good (for all admins); "Put back" undoes that.
  - Without the watch history of every account there is no list, so nobody's favourite movie ends up on it.
  - With the addresses of Radarr and Sonarr set (Admin -> Settings -> Radarr and Sonarr), every movie also links to
    its page in Radarr and every series to Sonarr, where it is best deleted, files included: deleted only in
    Jellyfin, a monitored title may be downloaded again. No key is needed; nothing is read or changed there. Series
    are found in Sonarr by their TVDB ID, which the library sync now reads from Jellyfin; until then by name.
  - Titles someone requested in Seerr during the last twelve months are left out. Older requests only mark the
    title ("requested over a year ago"), without saying who or when. Declined requests don't count.
  - **Single seasons** of series that stay: seasons nobody watched in the last year and nobody still has ahead.
    Whoever is in season 4 keeps season 4 and all later ones - unless they haven't continued for six months or chose
    "Drop it" under "Keep going or drop it?". Someone who hasn't started a series that suits them well keeps all of
    it; a favourite, a good rating, a watchlist entry or "Keep watching" keeps the whole series.
  - Seasons only show up for series at least three accounts may see (with fewer, the list would tell where one
    particular person is), and only once their newest episode has been in the library for six months. If nobody
    needs any season, that is the whole series - and the rule for whole series decides. "Keep" works per season;
    the links lead to the season in Jellyfin and to the series in Sonarr, where you unmonitor the season and
    delete its files.
- **Lists in Jellyfin** (My account, off by default, each person for themselves): CinematekAI creates private
  playlists in your own Jellyfin account and keeps them up to date - "CinematekAI · For you" (the film of the day
  and the other picks of the day) and "CinematekAI · Watchlist" (the movies on your watchlist, latest first). Under
  "Watch together", "Save in Jellyfin" stores the movies shown as "CinematekAI · Together".
  - Movies only (a series would turn into all of its episodes), and only titles you may see.
  - The lists are updated when something changes in CinematekAI and once more in the nightly run; changes made to
    them in Jellyfin are overwritten. A list deleted in Jellyfin comes back while the setting is on.
  - Switching off removes the lists from Jellyfin, and so does removing the account. CinematekAI only ever deletes a
    list it created itself and that Jellyfin reports as a playlist of that person.
- **ARM image.** The published image now also runs on 64-bit ARM (`linux/arm64`), for example a Raspberry Pi 4 or
  5 with a 64-bit system. The same tags cover both platforms; Docker pulls the matching one.
- **Tests in the repository.** The test suite is now part of the repository (`tests/`, run with
  `python tests/alle_tests.py`). It needs no Jellyfin, no AI service and no internet: every outside service is replaced
  by a stand-in. GitHub Actions runs it and builds the interface on every push, and a version tag only publishes an
  image when both pass.
- **Screenshots** in the README, taken from a made-up demo library (`tools/demo/`): invented titles, people and
  posters, a simulated Jellyfin and language model, nothing from a real library.
- **Discover** asks more: "With kids" (rated up to 6) and "With teens" (rated up to 12) set a hard age limit,
  "Just released" looks for titles that are new to you and from the last few years, and Crime, Animation, Family
  and Documentary join the genres. "Old or new?" is now "New to you or a rewatch?".
- **Episodes** on a series page open in Jellyfin with a click.
- **Decades** instead of eighty single years in the year filter of the movie list.
- **Titles in chat answers are links.** A title in quotation marks or in bold leads to its movie or series page -
  only if it is in your library and you may see it. Two titles with the same name are only linked if the answer
  gives the year.
- **Warning when the main language model keeps failing.** After three failed calls in a row, the "Admin" link gets
  a red dot and the admin pages say which model, since when, the most common error and whether the fallback is
  stepping in. It goes away with the next successful call or a change of model. A chat answer you stop yourself
  does not count.
- **Rate** (formerly "Favorites"): one title at a time with three answers - "Not for me", "Like it" and "Love it"
  (which also makes it a favorite) - plus "Don't know it" or "Skip". Swipe left, right or up on a phone, or use the
  arrow keys. The buttons stay at the bottom of the screen on a phone, and one counter shows how many are left.
  - Three stacks: "Seen these?" (movies you haven't watched here), "Rate watched" and "Series".
  - "Seen these?": a rating means you know the movie, so it is marked as watched in Jellyfin with an older date.
    Undo takes back the rating, the favorite and that mark, also in Jellyfin - unless something changed there in
    the meantime, then "watched" stays and the page says so.
  - Ratings and favorites go to Jellyfin right away; if Jellyfin does not answer, they are saved here and the next
    sync catches up.
  - **My ratings** lists everything you rated or marked as a favorite, with filters ("Love it", "Like it", "So-so",
    "Not for me", "Favorites"; movies or series). Change a rating, remove it or toggle the favorite right there.
  - Series can be rated now; the rating feeds into your taste profile like a movie rating and is read back from
    Jellyfin.
- **Quick Start** for new accounts: the home page offers about 25 quick questions about movies, and each answer
  shapes the next question. Everyone can run it again under Rate -> "Sharpen profile". Only titles your account may
  see are asked about.
- **"Remove rating"** button on the movie page, next to the stars.
- **Series list filters** like in the movie list: progress (never started, started, finished), decade, German audio,
  favorites and watchlist.
- **Describe a series** in the search field of the series list ("a funny series set in an office"): from three
  words on, the AI suggestions show matching series above the list, as in the movie list.
- **Stars and watchlist for series** on the series page. Stars go to Jellyfin like movie ratings.
- **Hidden titles** (Rate -> "Hidden"): everything you hid with "Not interested", with the date it comes back on its
  own; "Show again" brings it back earlier. Movie and series pages say "Hidden until ..." with the same button.
- **"How much time do you have?"** also offers the next episode of series you are watching, if it fits the time.
- **Pick together** under "Together": everyone votes on their own phone.
  - **Swipe round:** everyone says yes or no to the same titles in the same order. The first title everyone says
    yes to wins straight away. If none gets a yes from everyone, the round names the closest one or says honestly
    that nothing landed.
  - **Veto round:** five picks (one more than there are people in larger groups), everyone strikes one, and the
    best one left wins. You can change your strike until everyone has voted.
  - Nobody sees who voted for what, only who is done. A notice on the other pages invites the others to join.
    Rounds end after three hours and are deleted a day later.
  - Leaving "Watch together" or removing an account takes the person out of open rounds, votes included.
- **"Tonight it's Ben's turn."** When your tastes are far apart, "Together" looks at your last evenings as the same
  group and suggests whose taste got its way least often, with a button for picks that suit that person first and
  still work for the others. Only the group, the title and the date of an evening are kept (up to 180 days), and
  only for the same group.
- **Requests from Seerr** (optional; Admin -> Settings -> Seerr, with Seerr's API key). CinematekAI reads who
  requested what, every 30 minutes, and never changes anything in Seerr.
  - **"You requested"** on the home page: titles you requested in the last 60 days that are now in the library and
    that you haven't watched yet, series with "Season 2 is here". Only your own requests.
  - A requested title moves up slightly in your own suggestions, fading out over 90 days and gone once you've watched
    it. The match percentage stays the same, and a request does not count as "I like this" in your taste profile.
    The explanation says "You requested this 3 days ago", and the chat knows what you requested.
  - In "Together", a title someone in the group requested moves up slightly too, without saying who.
  - "Missing from your collection" marks movies that have already been requested.
  - Accounts are matched by their Jellyfin account in Seerr. Removing the key drops the requests that were read.
- **Movies list: watchlist filter**, like the series list already had. The series list shows how many series each
  genre has, like the movies list.
- **Trailer modes** (Admin -> Settings -> Trailers): "No trailers" (nothing is played or created, the media folder
  is not touched), "Play only" (default, as before: existing clips are played, nothing is downloaded or written) and
  "Play and create".
- **Trailer clips** (mode "Play and create"): a silent 25-second clip from the trailer for every movie and series,
  saved as `backdrops/trailer.mp4` in the title's folder, where Jellyfin picks it up as a theme video. CinematekAI
  shows it with the pick of the day. Only this mode downloads anything.
  - Official studio trailers come first, channels that put their own logo on trailers last; the clip starts after
    the studio logo and rating card. A clip from a weaker source is replaced once an official trailer turns up.
  - Runs at the end of the daily run (job `trailer_clips`): up to 40 new clips and 15 replacements per run. If
    YouTube rejects the downloads, the run stops early without marking titles as failed.
  - yt-dlp is installed and updated by the admin with one click (from the official GitHub releases, checked against
    their checksum; the previous version is kept). A notice on the admin pages says when a new version is out,
    when yt-dlp is missing or when YouTube is rejecting downloads.
  - Needs the media folder mounted writable (read-only is enough for the other modes). Only
    `backdrops/trailer.mp4` is written (with a hidden temporary file next to it just before), and titles that share
    a folder with other titles are left alone. Clips with sound or longer than 35 seconds came from somewhere else
    and are never replaced. Paths are matched automatically if Jellyfin sees the media under a different path.
  - Switching to "Play only" or "No trailers" stops a run that is already going before the next title; a clip that
    is still being made is not put in place.

### Changed

- **Claude through Anthropic's official SDK.** The provider "Anthropic (Claude)" now uses the official Python SDK
  (`anthropic`) and the current API version, so today's models work, e.g. `claude-opus-5-5`, `claude-sonnet-5-5`
  or `claude-haiku-5-5`.
  - No temperature is sent; the current API no longer accepts one. The models choose how much to think at a set
    effort: low in the chat, so the first words come quickly, medium for everything else.
  - In the chat, the part of the request that repeats from question to question is read from Anthropic's prompt
    cache, which costs less.
  - If a model declines a request, models that support it hand it on to another Claude model within the same
    call (Anthropic's refusal fallback, a beta feature, billed at that model's rates). Otherwise the fallback
    model set up in CinematekAI answers, as with every other provider.
  - Errors, token counts and the AI log work as for the other providers; the key never appears in a message.
- **Cleaner home page and top bar.** Same features, fewer places to look:
  - The top bar has six sections (Home, Movies, Series, Discover, Together, Rate). My account, Admin, the language
    switch and Log out are in the menu behind your name; a red dot there shows the admin warning.
  - The ✦ button next to the search opens the chat window on every page (it used to be a round button on the home
    page only, on top of the row arrows). On a movie or series page it knows which title is open. "Full chat" in
    the window leads to the big chat, which is no longer a separate menu item.
  - Home page in this order: film of the day, "How much time do you have?" as a row of small buttons right below it,
    Continue watching (with the next part of your movie collections), You requested, This week (series of the week
    and "Keep going or drop it?" side by side), Also interesting (with "Out of your bubble" as the last tile),
    watchlist, your series, recently added, and "Missing from your collection" at the end.
  - Every title appears only once per page, in the place where it says the most. Your watchlist and the results of
    "How much time do you have?" are left complete.
  - Film of the day: the match is shown next to the facts, the buttons say what they do ("Another suggestion",
    "Not interested"), the sound button sits on the trailer, and the plot opens with "Show plot".
  - "Missing from your collection" is marked as not in your library (label, dimmed poster) and says below each
    poster what a click does ("Request ↗" or "Already requested").
  - One style for all row headings and labels; serif type only for titles and the reason of the film of the day.
    Gold only for the main action, the AI and the match.
  - "%" now always means the match with your taste, shown the same way everywhere. Progress in "Continue watching"
    is shown by the bar and the label, similar movies say "Very similar", "Similar" or "Loosely similar", and AI
    search results say how well they fit the request in words.
  - Shorter search placeholder ("Search or describe …"), one name per action ("Sharpen profile" instead of also
    "Quick Start").
- Reasons for the daily picks are shorter (one sentence on tiles, at most two for the film of the day).
- The search in the top bar is on every page except the movie and series lists (they have their own). Enter shows
  all results on the movies page; before, Enter did nothing unless a result was selected with the arrow keys.
- Rating a movie on its page marks it as watched, as the "Rate" page already did (with a date in the past, so it
  doesn't show up as "recently watched"). Removing the rating keeps it marked as watched.
- "Keep watching" and "Drop it" under "Keep going or drop it?" now confirm what happened in place of the tile, and
  "Drop it" can be undone there.
- The badge on running series says "Continuing" instead of "Ongoing", which could also be read as "you're watching
  it".
- A series page opens only the season you're in, not all of them at once.
- "Reset filters" also resets the sort order.
- Sorting A–Z treats numbers as numbers and ignores case and accents: "2 Fast 2 Furious" comes before "12 Years a
  Slave", and lower-case titles and umlauts are no longer sorted after "Z". In the title search, parts of the same
  collection stand together in the order they came out.
- The first cards on the "Rate" page are movies people are likely to know: documentaries and short films come
  later, and very high ratings from few votes count less.
- "Discover" says when the chosen genre had to be dropped (for example horror for children), instead of silently
  showing other movies.
- "Together" with a mood explains the order: best fit for the mood first, the percentage is the match for the
  group. Each tile says how well it fits the mood.
- Admin pages show "Admins only" to other accounts instead of silently returning to the home page.
- Before you save "Getting to know you", the note on where your answers go names the service's domain or "home
  server" instead of "Other (OpenAI-compatible)".
- While a poster is loading, the tile shows the title instead of an empty grey area.
- With a saved "Getting to know you" result, the single-person chat prompt has one more line with it in the taste
  profile. Without one, the prompt is unchanged character for character. The chat for several people never gets it.
- Removing an account also deletes its settings, its "Getting to know you" result and its "Watched together"
  entries. The nightly cleanup removes "Watched together" entries that are done or expired.
- Chat answers show lists as real lists, with bold titles. The chat stays at the bottom when the on-screen keyboard
  opens or the window changes size; if you scrolled up to read, it leaves you there.
- "Back" on a movie or series page returns to where you came from, with filters and scroll position. The series list
  now remembers its filters as well.
- Home page: it no longer jumps while loading, the expanded plot grows downwards instead of under the top bar, three
  tiles sit in one row instead of two plus a gap, and the arrows in the rows are larger and always visible.
- Movie page: the collection chip jumps to the collection, long studio lists are shortened ("+3 more"), and the line
  under the title only shows a real tagline - it used to repeat the first sentence of the plot.
- "Movie not found" and "Series not found" look like the normal "Page not found".
- Login and setup show "CinematekAI" instead of the old "CINEMATEK" banner.
- The German interface no longer has English menu items.
- Mood search: what you exclude is left out of the search itself. "A heist, but no crime movie" used to search for
  crime movies and then throw them all out - 0 results. If only exclusions are left ("please nothing funny"), you get
  what suits your taste best, without the excluded genres. If nothing is a good match, the closest titles are shown
  with a note and without a percentage, instead of an empty list; if you have already seen what matches, the note
  says so. "Watch together" leaves exclusions out of its mood search as well.
- "Continue watching" on the home page shows what you actually started first, the most recent first, and after
  that the next part of your movie collections (at most eight).
- Similar movies have their own measure: how close the content is, shared genres, and the same director or
  collection. The list is sorted by it, and each movie says how similar it is. The old number was the match with
  your profile, which said little here.
- Discover picks by mood and by your taste profile together, and the mood share of the number is absolute: three
  weak matches no longer get "100 %" for the best of them.
- Mood search also looks for the words of your request in titles and plots: "a movie about a bank robbery" finds
  the heist movie whose plot says "bank robbery", even if it is further away in the search. Parts of compound words
  count a little less, and words that appear in many plots ("exciting", "story") don't count.
- Documentaries about real crimes or abuse are no longer suggested unasked - not as film of the day, "Also
  interesting", "Out of your bubble", series of the week, in Discover, "How much time do you have?" or "Watch
  together". They stay in the library, the lists and the search, and show up when you ask for documentaries.
- The trailer behind the film of the day skips the first seconds and the end, where many trailers show title cards
  and release dates.
- "Missing from your collection" shows titles and plot summaries in your language. The nightly run now fetches them
  from TMDB in German and English (if a summary is missing in one language, the other one is shown); lists fetched
  before are fetched once more in the next night.
- Questions before removing an account or a saved key or token, before re-embedding everything and before
  changing or turning off the embedding model appear in the app's own window instead of the browser's grey box,
  with a button that says what happens ("Remove", "Re-embed"). "Cancel" is selected first.
- **One selection for both languages.** Switching between German and English shows the same film of the day, the
  same "Also interesting" and the same "Missing from your collection" list. Only the texts change: standard reasons
  are written again in the new language, and the sentences of the language model are translated in the background
  (until then, the standard reasons are shown - never a sentence in the wrong language). "Another suggestion" changes
  the film of the day in both languages. The admin AI log lists the translations as their own task.
- Searching by description (movies and series lists) still suggests only titles you haven't seen, but now names the
  strong matches you already know below the suggestions ("Also a match, already seen: ..."). Before, a search for a
  heist movie seemed to miss the heist movies you had watched. With a genre word only titles of that genre are named.
- Discover leaves out weakly rated titles as long as there are enough others, prefers better-rated titles and genres
  that fit the mood (comedies for "Funny"), and looks further when an age limit is set. The percentage shown stays the
  fit with the mood and your taste.
- Reasons only name genres that are on the tile (the first two). "Adventure - your most watched genre" stood under a
  comedy whose third genre was adventure.
- Similar movies only lists titles that are at least "Similar". If none are, the list is left out instead of showing
  only loosely similar movies.
- In the chat for several people, the assistant suggests up to three titles for "What should we watch?" instead of a
  single one.

### Fixed

- "Continue watching" showed the wrong part of a movie collection: "Part 2 of 2" for the first Top Gun if you had
  only seen the second. It now shows where the movie sits in the collection.
- After a star or a favorite, "Missing from your collection" came back with standard reasons only until the next
  night, even after undoing it, and the series of the week was picked again in the middle of the week (once it was
  missing entirely). Both now stay; the list is renewed the next night. The nightly run also renewed the list
  every night instead of every six days.
- "Show plot" on the film of the day pushed the title up under the top bar when the page was scrolled. The plot now
  opens downwards.
- The chat showed asterisks around titles written in italics ("*Guardians of the Galaxy*").
- On phones, the tabs of the "Rate" page and the "/" hint in the menu search were cut off.
- Screen readers: the filter switches, the answer buttons on "Discover" and the choices on "My account" have
  proper names in both languages.
- The page title of a missing movie or series said "Movie — CinematekAI" instead of "not found".
- The series of the week always showed a match of 50 %. It now shows the real match with your taste, or none if
  it can't be computed yet.
- Reasons written by the language model could repeat internal list names from its instructions ("(heart list)") or
  claim that a movie was missing from your collection. Both are ruled out in the instructions, and list names are
  removed from reasons that were already saved.
- The film of the day could be a series, and its button led to "not found". The daily picks are movies only now.
- The year next to the title of the film of the day had no space before it ("Title(2011)").
- "Similar movies" could contain series, and their tiles led to "not found".
- Asked for something "in German", the chat only saw the audio tracks of a few titles and claimed that other titles
  had no German audio - while the movie list found dozens. It now only looks at titles with a German audio track
  (including the full list of your collection) and no longer makes claims about titles it doesn't see. An outdated
  number of German-audio movies was removed from its instructions.
- The assistant could repeat internal terms from its instructions ("in the search results", "the group's top list",
  "shared match"). They are ruled out in the instructions and replaced in the answer, also in the prepared answers
  of the suggestion buttons.

- If a database migration failed at start-up, CinematekAI only logged it and kept running on the old schema, with
  errors in places that had nothing to do with the cause. It now stops: every page shows a short explanation
  (German and English), the API and `/health` answer 503, so the container is reported as unhealthy, and nothing
  else starts (no library sync, no schedule). All pending migrations run in a single transaction, so a failed one
  also rolls back the ones before it and the database stays as it was. The cause is in the container log.

### Notes

- The new tables (`personeinstellung`, `kennenlernen`, `gemeinsamgesehen`, `loeschbehalten`) are created
  automatically at start-up; existing data is not changed.
- Migration 12 adds the column `user_rating` to `seriesprogress` (series ratings); existing rows are not changed.
- Migration 13 adds the column `tvdb_id` to `series` (links to Sonarr); the next library sync fills it.
- Migration 14 adds the column `jellyfin_listen` to `personeinstellung` (off for everyone). The new table
  `jellyfinliste` remembers which playlists CinematekAI created in Jellyfin.
- The old address `/favorites` forwards to the new page `/bewerten`.
- New dependency `anthropic` (Anthropic's SDK, with `httpx2`, `httpcore2`, `jiter`, `docstring-parser` and
  `truststore`). It is only loaded when Claude is set up as a language model.
- The image is now based on Debian 13 (`python:3.12-slim-trixie`) and contains QuickJS (for yt-dlp). New
  dependency `imageio-ffmpeg` (brings FFmpeg along) for the trailer clips. The new table `trailerclip` is created
  automatically.
- Local trailers no longer need the media folder mounted under the same path as in Jellyfin; CinematekAI matches the
  paths itself.
- The new tables `staffel` (seasons with files) and `staffelstand` (how far each person got, per season) are created
  automatically; the next nightly run fills them, and until then Clean-up shows no single seasons. Reading the
  episodes now also asks Jellyfin for the date they were added.

## [1.2.0] - 2026-10-14

Not published on its own; these changes reached GitHub together with 1.3.0.

### Added

- **Watch together** (new page "Together" and in the chat): pick up to five people and get titles that suit
  everyone.
  - Only titles that every person may see (the intersection of their Jellyfin permissions), that nobody has
    watched and nobody has hidden.
  - Each card shows the match for every person. The shared score is half the average and half the weakest match,
    so a title one person loves and another dislikes does not win over a fair compromise. A minimum for the
    weakest match is lowered step by step (50, 35, 20, 0 %) until there are enough titles; if your tastes hardly
    overlap, a note says so.
  - Optional mood, with the same genre and age detection as the mood search; movies, series or both.
  - A short explanation per title from shared favourite genres, directors or cast; on request, the language model
    writes one sentence per title (cached for 24 hours, logged as "Watch together" in the AI log).
  - In the chat, "Together with:" above the input asks for everyone at once. Names mentioned in a question are only
    suggested, never added on their own.
- **A one-time prompt** after signing in introduces the feature and asks whether you want to take part ("Yes" /
  "No, thanks"; Escape or "Learn more" asks again on the next visit). It only appears if there are other accounts
  and stops once you have decided, on every device.
- **Taking part is opt-in per account.** Each person switches "Watch together" on for themselves (off by default);
  only people who take part can pick or be picked. Others see how well a title suits you and, in the chat, whether
  you already know one of the titles mentioned - not your history, ratings or favourites. The language model only
  gets a rough taste (favourite genres, directors, cast) of the others, without titles or numbers. Switching it off
  takes effect at once and deletes cached explanations that included you.

### Changed

- **Chat suggestions are precomputed only when it helps.** New setting under Admin -> Settings -> General:
  "Precompute chat suggestions" - automatic (default), always or never. Automatic prepares the answers to the four
  suggestion buttons only if, according to the AI log, the current main model needs more than 20 seconds (median,
  failed attempts included) for the first word, or if there are fewer than 5 measurements in the last 7 days; with a
  fast cloud model the nightly calls are skipped.
- A prepared answer that you use now lands in the chat history, so follow-up questions have context and the answer
  survives a reload. Prepared answers count as stale after 30 hours (was 48) and are dropped when you rate,
  favourite or hide something, and when the next sync with Jellyfin (sign-in, daily run) finds something newly
  watched. With "Together with:" selected, the buttons always ask live.

### Fixed

Found in an independent manual test before the release:

- **Watch together: a mood returned nothing** – including the two examples in the input field („etwas Lustiges“,
  „Science-Fiction“). The mood search now covers the whole library; if nothing reaches the mood threshold, the
  closest titles are shown with an honest note (with a genre word: titles of that genre). If the best matches are
  already known to someone, the note says so and the closest new titles are shown anyway. Words like "lustig",
  "witzig", "Humor" and "funny" now count as asking for a comedy – in the mood search, too (not when negated,
  as in "nichts Lustiges" or "humorlos"). A genre that is clearly excluded ("nichts Lustiges", "kein Horror",
  "Komödie ohne Krieg", "Horror bitte nicht", "lieber Komödie als Horror", "alles außer Horror") is now left out
  of the results in both searches. A negation only reaches as far as the comma or "aber": "Kein Horror, Komödie"
  asks for comedies; "nichts als Horror" and "nicht nur lustig" are not exclusions. When it is unclear what is
  meant ("Habt ihr keine Komödie?", "keine romantische Komödie"), nothing is left out.
- **Later parts of a film series were recommended before earlier ones** (part 3 while part 2 was unwatched) as
  movie of the day, in "Also interesting", among the outliers and in Watch together. The earliest unwatched part
  takes its place; if you hid an earlier part, later ones are left out too.
- **"Keep watching" in "Keep going or drop it?" failed with an error** and the card came back; both decisions now
  stick (also after the nightly sync). "Drop it" also removes the series from Continue watching; watching another
  episode lifts the decision. Database migration 009 adds the columns for this.
- **The movie of the day changed during the day** after rating or hiding a title and lost its AI text. It now
  stays; a hidden title disappears from the page, and hiding the movie of the day itself brings the next one.
- **Odd explanations:** a favourite is only named as a comparison when it is really close (at least two shared
  genres or half of them, at most 30 years apart) – no more "like Pulp Fiction" for a comedy from 1935; "rarely on
  your list" only for genres below 10 % of what you watch; collection names without a doubled "Filmreihe".
- **AI explanations in Watch together** no longer talk titles down, no longer borrow directors from someone's
  taste ("à la Nolan" for Guy Ritchie – such sentences are discarded), and stay sober for documentaries about real
  crimes or abuse.
- Similar films: unwatched ones come from their own search, and the card shows your match instead of a raw
  similarity that was always about 67 %. Title search lists title matches first ("Ocean" shows Ocean's Eleven
  before Casino Royale). The mood search no longer loses unwatched hits among watched ones.
- Smaller fixes: after signing out, Back leads to the sign-in page (which has its own tab title); the undo note
  for hiding appears at once, stays 12 s and pauses while hovered; the previous trailer stops when a new pick
  loads; "Next part" no longer links to the page you are on; no "No results" under AI suggestions in the movie
  list; no series three times on the start page; switching the language reloads the generated texts; mobile menu
  button turns into an X; readable user name; no keyboard hints on touch devices; German quotation marks „…“
  in chat answers and suggestions; texts in Discover and "How much time do you have?".
- Watch together: a note explains why "Get picks" is greyed out; series show their runtime per episode; the chat
  shows clearly when you are asking for several people, with "Ask just for me".

### Security

- **A new account could see titles that are blocked for it** if the sync with Jellyfin failed at its first sign-in
  (Jellyfin briefly unreachable, a timeout). Without stored permissions no filter applied, so until the next
  successful sync (sign-in, library sync, daily run) lists, search, recommendations, detail pages, posters and the
  chat showed the whole library - including libraries without access, titles above the parental rating and
  blocked tags. Playback was always refused by Jellyfin itself. Now an account without a stored sync sees no titles:
  a note at the top says why, CinematekAI retries the sync in the background (at most once a minute) and reloads
  the page once it has worked. If only the series part failed, only series are hidden and the chat works with the
  movies. Without any sync the chat answers with the same note instead of asking the language model. Precomputed
  chat answers are neither shown nor computed while a sync is missing, and old ones are discarded. The first
  successful sync discards anything cached in the meantime. Setup now syncs the first admin right away.
- **Removing an account now deletes everything that belongs to it, and its ID is never given out again.** Until
  now only sessions, watch state and permissions were deleted, and SQLite gave the internal ID of a removed account
  to the next new one, which inherited the rest: series progress, watchlist, hidden titles, chat history,
  precomputed answers, cached recommendations, Watch together explanations and the taste profile used for match
  scores. Database migration 010 rebuilds the `user` table with `AUTOINCREMENT` (accounts and their IDs stay the
  same; numbering continues after the highest ID still found anywhere). A sync that is still running when an
  account is removed stops instead of writing for it. Anything another job (nightly run, a long model answer)
  still writes for a removed account is deleted by the nightly cleanup, together with leftovers of accounts removed
  before this version.
- When Jellyfin takes a title away from an account, its cached recommendations are discarded as well, together with
  Watch together explanations for groups that include it and the chat history (it goes into every new chat
  request). The free text next to the titles (daily selection "Fans of …", model reasons, "Missing from your
  collection") could otherwise name the title until the cache expired. Jobs that were already working for the
  account at that moment (model reasons, the curator, "Missing from your collection", Watch together, precomputed
  chat answers) no longer write their old result back afterwards, not even when the change lands in the same
  instant they save. A chat answer that is still being written when its row is deleted no longer ends up in
  another row: database migration 011 rebuilds the `chatmessage` table with `AUTOINCREMENT`, so the ID of a deleted
  message is never given out again (until now the next new message, possibly another account's, got it and the
  running answer was written into it). The same migration clears the chat history from before this version: back
  then no filter applied without a sync, and taking a title away left the history in place, so an older answer
  could name a title the account may no longer see and was sent along with every new question. The chat history
  only covers 24 hours anyway.
  "Missing from your collection" also checks lists cached before this version: a title the account may not see
  disappears from "Fans of …", and a reason that names one is replaced by a neutral one.
- FastAPI 0.115.0 -> 0.162.0, Starlette 0.38.6 -> 1.10.0 (now pinned in `requirements.txt`) and uvicorn 0.32.0 ->
  0.54.0. Starlette 0.38.6 had seven published advisories (form parsing, Host header, `StaticFiles` on Windows,
  `HTTPEndpoint`); none of them was reachable in CinematekAI. uvicorn had to be updated with it: with 0.32,
  Starlette 1.x no longer noticed when a browser cancelled a streamed answer, so cancelled chat answers kept
  streaming and trailers kept being read to the end. Trailer requests with a Range header that CinematekAI
  ignores (unknown unit, malformed, several ranges) still get the whole file instead of an error, and the files of
  the interface always do. FastAPI 0.162 brings OpenTelemetry along (`opentelemetry-api`, `annotated-doc`, now
  pinned too). Nothing was sent, since the image has no OpenTelemetry SDK, but CinematekAI switches tracing,
  metrics and logs off explicitly, so no environment variable can turn them on.

### Notes

- Database migration 008 adds the columns `user.gemeinsam` and `user.gemeinsam_gefragt` (off / not asked yet for
  all existing accounts).
- Database migrations 010 and 011 rebuild the `user` and `chatmessage` tables once at start-up (see Security). As
  before any update, back up `data/` first. Accounts keep their IDs and data; the chat history (last 24 hours) is
  cleared once. Both migrations run in a single transaction: if the start is interrupted, nothing is left half
  done, and the next start runs them again.
- The single-person chat prompt is unchanged character for character.

## [1.1.0] - 2026-10-14

> **Updating from 1.0.x? Export your vector index first**, or it will be rebuilt from scratch (with a local
> embedding model on a CPU that can take hours). While the old version is still running, from the folder with this
> repository:
>
> ```bash
> docker exec -i cinematekai python - < tools/chroma_export.py
> ```
>
> Then update as usual; 1.1.0 imports the export on its first start. Without an export nothing breaks - search and
> match values fill up again as the library is re-embedded.

### Changed

- **Own vector store instead of ChromaDB.** Vectors now live in a table of the app's SQLite database and are searched
  exactly (ChromaDB searched approximately). Results and match percentages stay the same.
- **Much smaller image:** 31 instead of about 95 Python packages; ChromaDB with onnxruntime, Kubernetes client,
  gRPC and its telemetry library is gone (estimated ~90 MB instead of 163 MB compressed).
- Build tools of the web interface updated (Vite 6.4); this closes the open security advisories for Vite, esbuild,
  source-map-js and cookie. All of them only affected building or the local development server.

### Removed

- The ChromaDB dependency, including its three security advisories (they concerned ChromaDB's server mode, which
  CinematekAI never used) and the telemetry error lines in the log.

## [1.0.1] - 2026-10-13

### Security

- The image proxy (`/api/image/...`) now requires a signed-in user, accepts only Jellyfin item IDs, encodes them
  before passing them on and returns raster images only. Before, anyone who could reach the port could make the
  backend send arbitrary requests to Jellyfin with its admin key.
- `/api/status` and `/api/ollama/status` require a signed-in user.
- Failed sign-ins no longer reveal the internal Jellyfin address; wrong credentials and an unreachable Jellyfin
  are reported separately.
- CORS is off by default (interface and API share one origin); set `CINEMATEKAI_CORS_REGEX` only if you serve the
  interface from another address.
- Security headers on every response (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`).
- The interactive API documentation is off by default; `CINEMATEKAI_API_DOCS=1` turns it on.
- Telemetry of the bundled vector database (Chroma) is switched off.

### Added

- **Per-account visibility**: everyone only sees and gets recommended what their own Jellyfin account may see
  (library access, parental rating, blocked tags) - in lists, search, recommendations, chat, images and trailers.
  The allowed titles are read at every sync; until the first sync after the update nothing is filtered.
- The running version is shown in the credits and returned by `/health`.

### Changed

- The web interface is built with Node 22 (Node 20 is end-of-life).
- Local trailers use the current Jellyfin item route instead of a deprecated one.
- Removed the unused `python-multipart` dependency.

## [1.0.0] - 2026-10-12

First public release.

### Added

- **Movie of the day** with an AI curator that picks a film per user from the library and explains the choice.
  Without a suitable language model the pick stays mechanical.
- **Search by mood** with genre detection, based on embeddings of the library.
- **Match in percent** for every film, derived from each user's watch history and ratings. The scale measures
  itself again whenever the embedding model changes.
- **Chat about your collection**, streamed, with an optional fallback model that takes over when the main model
  fails or stays silent.
- **"Missing from your collection"** (optional, needs a TMDB token): good films that are not in the library yet,
  taken from TMDB's "people who liked this also liked" lists, with an optional link to a Seerr instance.
- Browsing of **movies and series**, favourites, sign-in with Jellyfin accounts and an allowlist managed by admins.
- **German and English** interface, switchable per user, with a configurable default language.
- **AI log** in the admin area: every language model call for 180 days, with success rate, response times,
  fallback use and unusable answers.
- **Setup wizard** (`/setup`) and **Admin -> Settings**: Jellyfin, language model, embeddings, fallback model,
  schedule, media path and the optional services are all set in the browser and stored in the database. No
  configuration file is needed, and changes apply without a restart.
- **Any common AI provider**: OpenAI, Anthropic, Google Gemini, Mistral, DeepSeek, OpenRouter, Groq, Together AI,
  Fireworks AI, xAI, Cerebras, Cohere, ArliAI, Voyage AI, Jina AI, Azure OpenAI, Ollama, LM Studio and any
  OpenAI-compatible service. Chat and embeddings are configured separately.
- **Nightly job chain** (library sync, watch state, embeddings, daily picks, chat suggestions) with a configurable
  time and time zone.
- **Single container** serving the API and the web interface on port 8095, with a health check, `/health` and a
  Prometheus-style `/metrics` endpoint.
- Installable as a web app on phones (manifest and icons).
- Fonts are bundled, so the interface makes no requests to external font servers.
- **TMDB attribution** as TMDB's terms require: a small credits footer with the official TMDB logo (bundled, not
  loaded from TMDB) and the required notice (the German interface also shows its original English wording), plus the
  logo as a source mark next to "Missing from your collection".
- **TMDB data retention**: lists fetched from TMDB and all cached suggestions are deleted after 170 days at the
  latest, so nothing from TMDB is kept longer than the six months TMDB's terms of use allow. The cleanup runs daily,
  also when the nightly job chain is switched off.
- Published as a container image on the GitHub Container Registry (`ghcr.io`), built by a GitHub Actions workflow
  on version tags.

### Notes

- Licensed under the PolyForm Noncommercial License 1.0.0; commercial use is not permitted.
- Installations that still have a `config.yaml` from before the settings moved into the database have its values
  imported once at first start; the file is not read afterwards.
