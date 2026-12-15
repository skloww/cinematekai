<script>
  /* Neue Startseite. Liegt bewusst auf einer eigenen Route — die alte
     bleibt unter "/" unveraendert erreichbar, bis diese hier uebernimmt.

     Der Umbau gegenueber "/": aus zehn gleich lauten Sektionen werden drei
     Ebenen. Der Film des Tages steigt aus einem umrandeten Kasten in der
     Seitenmitte in einen Hero mit Backdrop. Poster tragen ihren Titel im
     Overlay statt darunter, dadurch passen sie doppelt so gross in dieselbe
     Reihenhoehe. Emoji-Symbole entfallen; die Hierarchie traegt die
     Schriftgroesse. */
  import { onMount } from 'svelte';
  import Hero from '$lib/components/Hero.svelte';
  import Row from '$lib/components/Row.svelte';
  import PosterCard from '$lib/components/PosterCard.svelte';
  import WideCard from '$lib/components/WideCard.svelte';
  import SpotlightTile from '$lib/components/SpotlightTile.svelte';
  import { t, datum, genre } from '$lib/i18n.svelte.js';
  import { user } from '$lib/auth.svelte.js';
  import { dockKontext } from '$lib/chatdock.svelte.js';

  /* Quick Start fuer neue Konten (kaum Wertungen, siehe
     bewerten.schnellstart_vorschlagen). "Spaeter" merkt sich der Browser
     eine Woche lang; danach fragt die Seite noch einmal, solange das Konto
     weiter kaum Wertungen hat. */
  const SPAETER = 'cinematekai.schnellstart.spaeter';
  let spaeterBis = $state(0);
  try { spaeterBis = Number(localStorage.getItem(SPAETER)) || 0; } catch { /* egal */ }
  const mitSchnellstart = $derived(user.schnellstart && spaeterBis < Date.now());
  function schnellstartSpaeter() {
    spaeterBis = Date.now() + 7 * 86400000;
    try { localStorage.setItem(SPAETER, String(spaeterBis)); } catch { /* egal */ }
  }

  let continueItems = $state([]);
  let coqItems = $state([]);
  let coqPending = $state(null);
  /* Rueckmeldung nach "Weitermachen" / "Aus dem Stapel". Bis 12/2026
     verschwand die Kachel kommentarlos, und neben der Serie der Woche blieb
     eine leere Flaeche. Jetzt steht an ihrer Stelle die Bestaetigung (bei
     "Aus dem Stapel" mit Rueckgaengig), bis die Seite neu geladen wird. */
  let coqQuittung = $state(null);   // { it, decision, weiter }
  let weeklySeries = $state(null);
  let daily = $state(null);
  let dailyPlayUrl = $state(null);
  let dailyLoading = $state(false);
  let dismissing = $state(false);
  let missing = $state(null);
  let angefragt = $state([]);
  let topSeries = $state([]);
  let recentMovies = $state([]);
  let watchlist = $state([]);

  /* Zeitpunkt des letzten Jellyfin-Abgleichs. Bisher stand nirgends, wie
     frisch die Daten sind — im Test meldete der Chat "noch nichts gesehen",
     weil der naechtliche Abgleich fuer das neue Konto schlicht noch nicht
     gelaufen war. Das sah nach einem Fehler aus und war keiner. */
  let stand = $state(null);

  /* Die Seite hatte weder Lade- noch Fehlerzustand: war das Backend nicht
     erreichbar, lieferte `j` ueberall null, und es stand nichts da — ohne
     einen Hinweis, woran es liegt. */
  let laedt = $state(true);
  let fehler = $state(false);

  const ZEIT_OPTIONEN = [60, 90, 120, 150];
  let zeitMinuten = $state(null);
  let zeitResults = $state([]);
  let zeitFolgen = $state([]);
  let zeitLoading = $state(false);
  let zeitPool = $state(0);

  const j = async (url) => {
    try {
      const r = await fetch(url, { credentials: 'include' });
      if (r.status === 401) { window.location.href = '/login'; return null; }
      return r.ok ? await r.json() : null;
    } catch { return null; }
  };

  /* /status schickt last_sync_at als reine UTC-Zeit ohne Kennung
     ("2026-09-29T08:30:13.832067" — datetime.utcnow() in backend/sync.py).
     Einen solchen String liest JavaScript als Ortszeit; im Sommer waeren das
     zwei Stunden zu frueh. Darum das Z anhaengen, wenn keine Zone dasteht. */
  function alsDatum(iso) {
    if (!iso) return null;
    const mitZone = /[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`;
    const d = new Date(mitZone);
    return isNaN(d.getTime()) ? null : d;
  }

  const tagesbeginn = (d) =>
    new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();

  /* „heute" und „gestern" zaehlen Kalendertage, nicht 24-Stunden-Schritte:
     ein Abgleich um 10:30 ist am naechsten Morgen um 9:00 „gestern" und
     nicht „vor 22 Stunden". */
  const standZeile = $derived.by(() => {
    if (!stand) return null;
    const uhr = datum(stand, { hour: '2-digit', minute: '2-digit' });
    const tage = Math.round((tagesbeginn(new Date()) - tagesbeginn(stand)) / 86400000);
    if (tage <= 0) return t('start.standHeute', { uhr });
    if (tage === 1) return t('start.standGestern', { uhr });
    const tag = datum(stand, { day: '2-digit', month: '2-digit', year: 'numeric' });
    return t('start.standTag', { tag, uhr });
  });

  /* Fakten in einer Zeile. Absichtlich hier zusammengebaut statt in der
     Karte: so bleibt PosterCard frei von Wissen ueber Filme. */
  function facts(...parts) {
    return parts.filter(Boolean).join(' · ');
  }
  const genreLine = (g, n = 2) => (g ?? []).slice(0, n).map((x) => genre(x)).join(', ');

  /* An Tagen ohne KI-Kuratierung fehlt den thematischen Vorschlaegen das Feld
     `curator_reason`, und die Kachel blieb ohne Begruendung. Einen Satz pro
     Titel liefert /recommendations/daily dann zwar nicht, wohl aber
     `tmdb_because`: die eigenen Titel, ueber die der Film gefunden wurde.
     Daraus wird hier dieselbe mechanische Begruendung, die das Backend fuer
     den Film des Tages baut. */
  function themaGrund(film) {
    if (film.curator_reason) return film.curator_reason;
    const weil = film.tmdb_because ?? [];
    if (weil.length >= 2)
      return t('start.tmdbNebenZwei', { a: weil[0], b: weil[1] });
    if (weil.length) return t('start.tmdbNebenEins', { a: weil[0] });
    return null;
  }

  /* Die Kacheln der Reihe "Fehlt in deiner Sammlung" fuehren nach Seerr, also
     aus der App heraus — vor dem Umbau ging das in einem neuen Tab auf.
     PosterCard nimmt kein target entgegen und soll es auch nicht lernen: die
     Karte weiss nichts darueber, wohin sie fuehrt. Die Anker bekommen die
     Attribute deshalb hier nachtraeglich. Der Traeger sitzt um die ganze
     Reihe statt um jede Karte, damit die Karten Flex-Kinder der Reihe
     bleiben und ihre Breite behalten. */
  let seerrReihe = $state(null);
  $effect(() => {
    missing?.items;            // erneut laufen, wenn die Reihe neu geladen wurde
    if (!seerrReihe) return;
    for (const a of seerrReihe.querySelectorAll('a[href]')) {
      a.target = '_blank';
      a.rel = 'noopener';
    }
  });

  /* Die Empfehlungslisten schwanken stark: "Raus aus der Blase" liefert mal
     einen Treffer, mal acht. Eine Reihe mit einer einzelnen Karte laesst
     vier Fuenftel der Breite leer und sieht aus wie ein Ladefehler — bis zu
     dieser Zahl werden die Eintraege deshalb als breite Kacheln gesetzt,
     die die Zeile fuellen. Darueber lohnt sich die scrollbare Reihe.
     Seit 12/2026 zaehlen "Auch interessant" und "Raus aus der Blase"
     zusammen: der Ausreisser ist die vierte Kachel. */
  const KACHEL_BIS = 4;

  /* Das Chat-Fenster (✦ in der Kopfzeile) weiss, welcher Film oben steht. */
  $effect(() => dockKontext(daily?.film_of_day?.name));

  /* Zaehler gegen ueberholte Antworten: der Hinweis zum Ausblenden steht
     jetzt schon waehrend des Nachladens da, und wer dort "Rueckgaengig"
     klickt, darf vom spaeter eintreffenden neuen Vorschlag nicht wieder
     ueberschrieben werden. */
  let dailyLauf = 0;
  /* Bis die Tagesempfehlung zum ersten Mal da ist, haelt ein leerer Platz in
     Hero-Hoehe die Reihen unten. Vorher standen sie oben und sprangen um
     eine Bildschirmhoehe nach unten, sobald der Hero kam (Testbericht). */
  let dailyErstmals = $state(true);

  async function loadDaily(force = false) {
    const meins = ++dailyLauf;
    dailyLoading = true;
    const neu = await j('/api/recommendations/daily' + (force ? '?force=true' : ''));
    if (meins !== dailyLauf) return;
    daily = neu;
    dailyLoading = false;
    dailyErstmals = false;
    dailyPlayUrl = null;
    /* Der Hero braucht den Jellyfin-Link. Die Tagesempfehlung liefert ihn
       nicht mit, das Detail schon — ein Nachschlag, damit der wichtigste
       Knopf der Seite direkt in den Player fuehrt statt auf eine Zwischenseite. */
    const id = daily?.film_of_day?.movie_id;
    if (!id) return;

    const d = await j(`/api/movies/${id}/detail`);
    if (meins !== dailyLauf) return;
    dailyPlayUrl = d?.play_url ?? null;
  }

  /* Das Ausblenden lief bisher stumm: der Hero wechselte einfach den Film,
     und wer versehentlich auf das Kreuz kam, hatte einen Titel fuer 60 Tage
     weg — ohne Hinweis, dass ueberhaupt etwas passiert ist, und ohne Weg
     zurueck. Acht Sekunden waren zu knapp, zumal der Hinweis erst nach dem
     Nachladen kam: jetzt zwoelf, ab der Antwort auf das Ausblenden, und
     solange Maus oder Tastaturfokus auf dem Hinweis liegen, steht die Uhr. */
  const HINWEIS_MS = 12000;
  let hinweis = $state(null);   // { text, zurueck } — zurueck ist optional
  let hinweisUhr = null;
  let hinweisRest = 0;          // verbleibende ms, falls angehalten
  let hinweisSeit = 0;          // Start des laufenden Abschnitts
  let mausDrauf = false;
  let fokusDrin = false;
  let zurueckPending = $state(false);

  function zeigeHinweis(text, zurueck = null, ms = HINWEIS_MS) {
    hinweis = { text, zurueck };
    clearTimeout(hinweisUhr);
    hinweisRest = ms;
    /* Ohne Knopf kann nichts im Hinweis den Fokus halten — der
       Rueckgaengig-Knopf verschwindet mit dem Folgehinweis, und nicht jeder
       Browser meldet dabei ein focusout. */
    if (!zurueck) fokusDrin = false;
    if (!mausDrauf && !fokusDrin) uhrLaeuft();
  }

  function uhrLaeuft() {
    clearTimeout(hinweisUhr);
    hinweisSeit = Date.now();
    hinweisUhr = setTimeout(() => {
      hinweis = null;
      // Mit dem Kasten verschwindet auch der Anlass fuer mouseleave/focusout.
      mausDrauf = false;
      fokusDrin = false;
    }, hinweisRest);
  }

  function uhrHalten() {
    clearTimeout(hinweisUhr);
    hinweisRest = Math.max(0, hinweisRest - (Date.now() - hinweisSeit));
  }

  function hinweisHalten(art, an) {
    const vorher = mausDrauf || fokusDrin;
    if (art === 'maus') mausDrauf = an; else fokusDrin = an;
    const jetzt = mausDrauf || fokusDrin;
    if (!hinweis || vorher === jetzt) return;
    if (jetzt) uhrHalten(); else uhrLaeuft();
  }

  // Beim Verlassen der Seite darf kein Timer mehr auf die Zustandsvariable
  // schreiben.
  $effect(() => () => clearTimeout(hinweisUhr));

  async function dismissDaily() {
    const f = daily?.film_of_day;
    if (!f || dismissing) return;
    const id = f.movie_id;
    /* Den bisherigen Vorschlag festhalten, bevor er ersetzt wird: das
       Zuruecknehmen soll genau den Film wiederherstellen, den der Nutzer
       gerade weggeklickt hat. Ein erneutes Laden wuerde das nicht leisten —
       der Server waehlt dann frei aus dem Kandidatenpool. */
    const vorher = daily;
    const vorherPlay = dailyPlayUrl;
    dismissing = true;
    try {
      const r = await fetch(`/api/recommendations/dismiss/${id}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ days: 60 }),
      });
      if (!r.ok) throw new Error('HTTP ' + r.status);
    } catch {
      zeigeHinweis(t('start.ausblendenFehler'), null, 5000);
      dismissing = false;
      return;
    }
    /* Hinweis sofort, nicht erst nach dem Nachladen: das dauert ein, zwei
       Sekunden, und so lange sah es aus, als sei nichts passiert. */
    zeigeHinweis(t('start.ausgeblendet', { name: f.name }),
                 () => ausblendenZurueck(id, vorher, vorherPlay));
    try { await loadDaily(true); } finally { dismissing = false; }
  }

  /* Nimmt die Ausblendung zurueck (DELETE /recommendations/dismiss/{id})
     und setzt den alten Vorschlag wieder ein. War es der Film des Tages, holt
     der Endpunkt auch im Zwischenspeicher die Auswahl von vor dem Ausblenden
     zurueck (recommendations.tagesauswahl_zurueck) - so bleibt sie auch nach
     dem Neuladen. */
  async function ausblendenZurueck(id, vorher, vorherPlay) {
    if (zurueckPending) return;
    zurueckPending = true;
    try {
      const r = await fetch(`/api/recommendations/dismiss/${id}`, {
        method: 'DELETE',
        credentials: 'include',
      });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      // Ein noch laufendes Nachladen verwerfen, sonst ersetzt es gleich
      // wieder den eben zurueckgeholten Film.
      dailyLauf++;
      dailyLoading = false;
      daily = vorher;
      dailyPlayUrl = vorherPlay;
      zeigeHinweis(t('start.wiederEingeblendet'), null, 4000);
    } catch {
      zeigeHinweis(t('start.rueckgaengigFehler'), null, 5000);
    } finally { zurueckPending = false; }
  }

  async function decideCoQ(it, decision) {
    if (coqPending) return;
    coqPending = it.id;
    try {
      const r = await fetch(`/api/series/${it.id}/coq-decision`, {
        method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ decision }),
      });
      if (r.ok) {
        coqItems = coqItems.filter(x => x.id !== it.id);
        /* Bis zum Klick war die Serie aus "Weiterschauen" herausgefiltert
           (siehe seite). Weggelegt soll sie dort nicht wieder
           auftauchen; das Backend fuehrt sie ab jetzt als abgebrochen. */
        const weiter = continueItems.find(x => x.type === 'series' && x.id === it.id) ?? null;
        if (decision === 'drop')
          continueItems = continueItems.filter(x => !(x.type === 'series' && x.id === it.id));
        coqQuittung = { it, decision, weiter };
      }
    } catch {} finally { coqPending = null; }
  }

  /* "Aus dem Stapel" zuruecknehmen: die Entscheidung wird "Weitermachen",
     die Serie steht wieder in "Weiterschauen". */
  async function coqZurueck() {
    const q = coqQuittung;
    if (!q || coqPending) return;
    coqPending = q.it.id;
    try {
      const r = await fetch(`/api/series/${q.it.id}/coq-decision`, {
        method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ decision: 'keep' }),
      });
      if (r.ok) {
        if (q.weiter && !continueItems.some(x => x.type === 'series' && x.id === q.it.id))
          continueItems = [...continueItems, q.weiter];
        coqQuittung = { ...q, decision: 'keep' };
      }
    } catch {} finally { coqPending = null; }
  }

  /* Jeder Titel nur einmal pro Seite. Bis 12/2026 galt das nur fuer Serien
     (Brooklyn Nine-Nine stand dreimal da); am 27.11. standen trotzdem sechs
     Titel doppelt — Mr. Robot als Serie der Woche und unter "Von dir
     angefragt", The Rookie in "Weiterschauen" und "Angefragt" usw.
     Ein Titel bleibt dort, wo er am meisten sagt, in dieser Reihenfolge:
     Film des Tages, Serie der Woche und "Weiter oder weg?", Weiterschauen,
     Von dir angefragt, Vorschlaege, Bibliotheksreihen. Ausgenommen sind die
     eigene Merkliste und die Ergebnisse von "Wie viel Zeit hast du?" — die
     hat man selbst angelegt bzw. gerade erst angefordert.
     Reihen in "Weiterschauen" tragen die ID ihres naechsten Teils; ist der
     Film des Tages, faellt die Reihe dort weg. */
  const seite = $derived.by(() => {
    const schon = new Set();
    const nimm = (id) => {
      if (id == null || schon.has(id)) return false;
      schon.add(id);
      return true;
    };
    const nurNeue = (liste, id = (x) => x.id) => (liste ?? []).filter((x) => nimm(id(x)));

    nimm(daily?.film_of_day?.movie_id);
    const woche = weeklySeries?.series && nimm(weeklySeries.series.movie_id)
      ? weeklySeries.series : null;
    // Nur die gezeigte Frage zaehlt; die naechste rueckt nach der Antwort auf.
    const frage = coqQuittung ? null : coqItems.find((it) => !schon.has(it.id)) ?? null;
    if (frage) nimm(frage.id);
    const weiter = nurNeue(continueItems);
    const angefragtNeu = nurNeue(angefragt);
    const thema = nurNeue(daily?.thematic, (x) => x.movie_id);
    const blase = nurNeue(daily?.exploration, (x) => x.movie_id);
    const serien = nurNeue(topSeries);
    const neueFilme = nurNeue(recentMovies);
    return {
      woche, coq: frage ? [frage] : [], quittung: coqQuittung, weiter, angefragt: angefragtNeu,
      vorschlaege: [
        ...thema.map((x) => ({ ...x, blase: false })),
        ...blase.map((x) => ({ ...x, blase: true })),
      ],
      serien, neueFilme,
    };
  });
  /* Weiterschauen und "Reihen fortsetzen" sind seit 12/2026 eine Reihe.
     Die Reihenfolge bleibt die des Backends (_weiterschauen_ordnen):
     Angefangenes nach Datum, die naechsten Teile von Filmreihen dahinter —
     so steht der Teil einer lange ruhenden Reihe nicht zwischen dem Film
     von gestern und der laufenden Serie (Testbericht). */
  const mitReihen = $derived(seite.weiter.some((it) => it.type === 'collection'));

  async function sucheNachZeit(min) {
    if (zeitMinuten === min) { zeitMinuten = null; zeitResults = []; zeitFolgen = []; return; }
    zeitMinuten = min; zeitLoading = true; zeitResults = []; zeitFolgen = [];
    const d = await j(`/api/recommendations/by-time?minutes=${min}&k=12`);
    zeitResults = d?.results ?? [];
    zeitFolgen = d?.folgen ?? [];
    zeitPool = d?.pool_size ?? 0;
    zeitLoading = false;
  }

  /* Einzelne leere Reihen sind hier normal — ein Tag ohne Ausreisser, eine
     leere Merkliste. Erst wenn auch die Tagesempfehlung und beide
     Bibliothekslisten nichts liefern, liegt es nicht am Bestand, sondern am
     Server. Nur diese drei entscheiden deshalb ueber den Fehlerzustand. */
  async function ladeStartseite() {
    laedt = true;
    fehler = false;
    /* Jede Reihe erscheint, sobald ihre eigene Antwort da ist. Vorher wurden
       Serien und Filme erst nach Promise.all gesetzt und warteten damit auf
       die langsamste der acht Abfragen. */
    const [serien, filme] = await Promise.all([
      j('/api/series?sort=ai_match&order=desc&limit=12').then(d => (topSeries = d?.items ?? [], d)),
      j('/api/movies?sort=added&order=desc&limit=16').then(d => (recentMovies = d?.items ?? [], d)),
      j('/api/home/continue-watching').then(d => continueItems = d?.items ?? []),
      j('/api/home/continue-or-quit').then(d => coqItems = d?.items ?? []),
      j('/api/recommendations/weekly-series').then(d => weeklySeries = d),
      j('/api/recommendations/missing').then(d => missing = d),
      j('/api/recommendations/angefragt').then(d => angefragt = d?.items ?? []),
      j('/api/watchlist').then(d => watchlist = d?.items ?? []),
      j('/api/status').then(d => stand = alsDatum(d?.last_sync_at)),
      loadDaily(),
    ]);
    fehler = !daily && !serien && !filme;
    laedt = false;
  }

  onMount(ladeStartseite);

  /* Label und Fortschritt fuer "Weiterschauen" haengen am Typ: Film, Serie
     oder Filmreihe. Die alte Seite loeste das mit drei ineinander
     geschachtelten Bedingungen mitten im Markup. */
  function continueLabel(it) {
    if (it.type === 'series') return it.next_up_label || null;
    if (it.type === 'collection')
      return t('start.teilVon', { n: it.part_position ?? it.watched_count + 1, gesamt: it.total_count });
    return t('start.nochMinuten', { n: it.remaining_min ?? 0 });
  }
  /* Kein "6 %" mehr: Prozent heisst auf der ganzen Seite Passung. Wie weit
     man ist, zeigen der Balken und das Schild ("Noch 114 min"). */
  function continueSub(it) {
    if (it.type === 'series')
      return t('start.folgenVon', { gesehen: it.episodes_watched, gesamt: it.total_episodes });
    if (it.type === 'collection') return t('start.weiterMitTeil', { name: it.name });
    return it.runtime_min ? t('start.minuten', { n: it.runtime_min }) : null;
  }
  const zeitText = (m) => (m <= 60 ? t('start.zeitKurz') : m <= 90 ? t('start.zeitKompakt')
    : m <= 120 ? t('start.zeitNormal') : t('start.zeitViel'));
  function continueProgress(it) {
    if (it.type === 'collection' && it.total_count)
      return Math.round((it.watched_count / it.total_count) * 100);
    if (it.type === 'series' && it.total_episodes)
      return Math.round((it.episodes_watched / it.total_episodes) * 100);
    return it.progress_pct ?? 0;
  }
</script>

<svelte:head><title>CinematekAI</title></svelte:head>

<h1 class="sr-only">{t('start.startseite')}</h1>

{#if daily?.film_of_day}
  {@const f = daily.film_of_day}
  <Hero
    id={f.movie_id}
    name={f.name}
    year={f.year}
    facts={facts(f.year, genreLine(f.genres, 3),
                 f.runtime_min ? t('start.minuten', { n: f.runtime_min }) : null,
                 f.rating ? `★ ${f.rating.toFixed(1)}` : null)}
    score={typeof f.match_score === 'number' ? f.match_score : null}
    reason={daily.llm_reason || daily.reason}
    overview={f.overview}
    playHref={dailyPlayUrl}
    trailerSrc={user.trailer ? `/api/items/${f.movie_id}/trailer` : null}
    detailHref={`/movie/${f.movie_id}`}
    label={daily.curated ? t('start.filmDesTagesKi') : t('start.filmDesTages')}
    onRefresh={() => loadDaily(true)}
    onDismiss={dismissDaily}
    busy={dailyLoading || dismissing}
  />
{:else if dailyErstmals}
  <div class="hero-platz" aria-hidden="true"></div>
{/if}

<main class="sections" class:mit-hero={!!daily?.film_of_day || dailyErstmals} id="inhalt">
  {#if laedt}
    <p class="zustand">{t('start.ladeEmpfehlungen')}</p>
  {:else if fehler}
    <div class="zustand fehler">
      <p>{t('start.ladeFehler')}</p>
      <button class="mini" onclick={ladeStartseite}>{t('start.erneutVersuchen')}</button>
    </div>
  {/if}

  <!-- Wie viel Zeit hast du? Seit 12/2026 eine Zeile kleiner Knoepfe direkt
       unter dem Film des Tages statt grosser Kacheln an neunter Stelle: es
       ist dieselbe Frage wie oben — was schaue ich heute? -->
  <section class="zeit" aria-labelledby="zeit-titel">
    <h2 id="zeit-titel" class="zeit-titel">{t('start.wieVielZeit')}</h2>
    <div class="zeit-chips">
      {#each ZEIT_OPTIONEN as m}
        <button class="chip" class:active={zeitMinuten === m} aria-pressed={zeitMinuten === m}
                title={zeitText(m)} onclick={() => sucheNachZeit(m)} disabled={zeitLoading}>
          {t('start.bisMin', { n: m })}
        </button>
      {/each}
    </div>
    {#if zeitMinuten}
      <p class="zeit-hint" role="status">
        {zeitLoading ? t('start.suche') : t('start.passendUngesehen', { n: zeitPool })}
      </p>
    {/if}
  </section>
  {#if zeitMinuten && zeitFolgen.length}
    <Row title={t('start.naechsteFolge')} wide>
      {#each zeitFolgen as f (f.series_id)}
        <WideCard
          id={f.series_id}
          name={f.name}
          href={f.detail_url}
          sub={facts(f.label, f.episode_name)}
          badge={t('start.folgeMinuten', { n: f.runtime_min, geschaetzt: f.geschaetzt })}
        />
      {/each}
    </Row>
  {/if}
  {#if zeitMinuten && zeitResults.length}
    <Row title={t('start.bisMinuten', { n: zeitMinuten })}>
      {#each zeitResults as r (r.movie_id)}
        <PosterCard
          id={r.movie_id}
          name={r.name}
          href={`/movie/${r.movie_id}`}
          facts={facts(r.year, r.runtime_min ? t('start.minuten', { n: r.runtime_min }) : null)}
        />
      {/each}
    </Row>
  {:else if zeitMinuten && !zeitLoading && !zeitFolgen.length}
    <p class="leer">{t('start.nichtsImZeitfenster')}</p>
  {/if}

  {#if mitSchnellstart}
    <section class="schnellstart" aria-labelledby="schnellstart-titel">
      <div>
        <h2 id="schnellstart-titel">{t('bewerten.bannerTitel')}</h2>
        <p>{t('bewerten.bannerText')}</p>
      </div>
      <div class="schnellstart-knoepfe">
        <a class="schnellstart-los" href="/bewerten?modus=start">{t('bewerten.bannerLos')}</a>
        <button class="mini" onclick={schnellstartSpaeter}>{t('bewerten.bannerSpaeter')}</button>
      </div>
    </section>
  {/if}

  <!-- Weiterschauen, mit dem naechsten Teil angefangener Filmreihen dahinter
       (bis 12/2026 eine eigene Reihe "Reihen fortsetzen"). -->
  {#if seite.weiter.length}
    <Row title={t('start.weiterschauen')}
         sub={mitReihen ? t('start.weiterschauenSubReihen') : t('start.weiterschauenSub')} wide>
      {#each seite.weiter as it (`${it.type}-${it.type === 'collection' ? it.collection_id : it.id}`)}
        <WideCard
          id={it.id}
          name={it.type === 'collection' ? it.collection_name : it.name}
          href={it.detail_url}
          sub={continueSub(it)}
          badge={continueLabel(it)}
          progress={continueProgress(it)}
        />
      {/each}
    </Row>
  {/if}

  <!-- In Seerr angefragt, jetzt da, noch nicht gesehen (seerr.py). Ohne
       Seerr-Schluessel leer. -->
  {#if seite.angefragt.length}
    <Row title={t('start.vonDirAngefragt')} sub={t('start.vonDirAngefragtSub')}>
      {#each seite.angefragt as a (`${a.media_type}-${a.id}`)}
        <PosterCard
          id={a.id}
          name={a.name}
          href={a.media_type === 'series' ? `/series/${a.id}` : `/movie/${a.id}`}
          facts={facts(a.year, t('start.angefragtWann', { wann: a.wann }))}
          badge={a.staffel ?? (a.media_type === 'series' ? t('start.serie') : null)}
        />
      {/each}
    </Row>
  {/if}

  <!-- Diese Woche: Serie der Woche und "Weiter oder weg?" nebeneinander.
       Vorher standen sie untereinander, jede nur halb so breit wie die Seite
       (auto-fit mit 760px Hoechstbreite passte erst ab 1536px zweimal). -->
  {#if seite.woche || seite.coq.length || seite.quittung}
    {@const anzahl = (seite.woche ? 1 : 0) + seite.coq.length + (seite.quittung ? 1 : 0)}
    <section class="abschnitt" aria-labelledby="woche-titel">
      <h2 id="woche-titel" class="abschnitt-kopf">{t('start.dieseWoche')}</h2>
      <div class="kacheln" data-anzahl={anzahl}>
        {#if seite.woche}
          {@const s = seite.woche}
          <SpotlightTile
            id={s.movie_id}
            name={s.name}
            href={`/series/${s.movie_id}`}
            label={t('start.serieDerWoche')}
            facts={facts(s.year, genreLine(s.genres, 3),
                         s.episode_count ? t('start.folgen', { n: s.episode_count }) : null,
                         s.rating ? `★ ${s.rating.toFixed(1)}` : null)}
            score={typeof weeklySeries.match_score === 'number' ? weeklySeries.match_score : null}
            reason={weeklySeries.reason}
          />
        {/if}
        {#each seite.coq as it (it.id)}
          <SpotlightTile
            id={it.id}
            name={it.name}
            href={it.detail_url}
            label={t('start.weiterOderWeg')}
            facts={facts(t('start.folgenVon', { gesehen: it.episodes_watched, gesamt: it.total_episodes }),
                         it.next_up_label ? t('start.weiterMit', { folge: it.next_up_label }) : null)}
            reason={t('start.coqGrund')}
          >
            {#snippet children()}
              <button class="mini" disabled={coqPending}
                      onclick={() => decideCoQ(it, 'keep')}>↻ {t('start.weitermachen')}</button>
              <button class="mini" disabled={coqPending}
                      onclick={() => decideCoQ(it, 'drop')}>✕ {t('start.ausDemStapel')}</button>
            {/snippet}
          </SpotlightTile>
        {/each}
        {#if seite.quittung}
          {@const q = seite.quittung}
          <div role="status" aria-live="polite" class="quittung-zelle">
            <SpotlightTile
              id={q.it.id}
              name={q.it.name}
              href={q.it.detail_url}
              label={t('start.weiterOderWeg')}
              reason={q.decision === 'drop' ? t('start.coqWeggelegt') : t('start.coqBehalten')}
            >
              {#snippet children()}
                {#if q.decision === 'drop'}
                  <button class="mini" disabled={coqPending} onclick={coqZurueck}>
                    ↶ {t('start.rueckgaengig')}
                  </button>
                {/if}
              {/snippet}
            </SpotlightTile>
          </div>
        {/if}
      </div>
    </section>
  {/if}

  <!-- Auch interessant, mit "Raus aus der Blase" als letzter Kachel. Gold
       (Etikett, ✦) nur, wenn die KI die Begruendung geschrieben hat; die
       Rueckfall-Begruendung aus den TMDB-Nachbarn bleibt ohne. -->
  {#if seite.vorschlaege.length}
    {#if seite.vorschlaege.length <= KACHEL_BIS}
      <section class="abschnitt" aria-labelledby="interessant-titel">
        <h2 id="interessant-titel" class="abschnitt-kopf">{t('start.auchInteressant')}</h2>
        <div class="kacheln" data-anzahl={seite.vorschlaege.length}>
          {#each seite.vorschlaege as x (x.movie_id)}
            <SpotlightTile
              id={x.movie_id}
              name={x.name}
              href={`/movie/${x.movie_id}`}
              label={x.blase ? t('start.rausAusDerBlase') : null}
              labelKi={x.blase && !!x.curator_reason}
              labelTitel={x.blase ? t('start.rausAusDerBlaseSub') : null}
              facts={facts(x.year, genreLine(x.genres, 3))}
              score={typeof x.match_score === 'number' ? x.match_score : null}
              reason={x.blase ? x.exploration_reason : themaGrund(x)}
              reasonKi={!!x.curator_reason}
            />
          {/each}
        </div>
      </section>
    {:else}
      <Row title={t('start.auchInteressant')}>
        {#each seite.vorschlaege as x (x.movie_id)}
          <PosterCard
            id={x.movie_id}
            name={x.name}
            href={`/movie/${x.movie_id}`}
            facts={facts(x.year, genreLine(x.genres))}
            hint={x.blase ? x.exploration_reason : themaGrund(x)}
            badge={x.blase ? t('start.rausAusDerBlase') : null}
            score={typeof x.match_score === 'number' ? x.match_score : null}
          />
        {/each}
      </Row>
    {/if}
  {/if}

  {#if watchlist.length}
    <Row title={t('start.merkliste')}>
      {#each watchlist as w (w.movie_id)}
        <PosterCard
          id={w.movie_id}
          name={w.name}
          href={w.media_type === 'series' ? `/series/${w.movie_id}` : `/movie/${w.movie_id}`}
          facts={facts(w.year, w.runtime_min ? t('start.minuten', { n: w.runtime_min }) : null)}
          badge={w.media_type === 'series' ? t('start.serie') : null}
        />
      {/each}
    </Row>
  {/if}
  {#if seite.serien.length}
    <Row title={t('start.ausDeinenSerien')} moreHref="/series" moreLabel={t('start.alleSerien')}>
      {#each seite.serien as s (s.id)}
        <PosterCard
          id={s.id}
          name={s.name}
          href={`/series/${s.id}`}
          facts={facts(s.year, s.episode_count ? t('start.folgen', { n: s.episode_count }) : null)}
          badge={s.status === 'continuing' ? t('start.laeuft') : null}
          score={typeof s.match_score === 'number' ? s.match_score : null}
        />
      {/each}
    </Row>
  {/if}
  {#if seite.neueFilme.length}
    <Row title={t('start.zuletztHinzugefuegt')} moreHref="/movies" moreLabel={t('start.alleFilme')}>
      {#each seite.neueFilme as m (m.id)}
        <PosterCard
          id={m.id}
          name={m.name}
          href={`/movie/${m.id}`}
          facts={facts(m.year, m.runtime_min ? t('start.minuten', { n: m.runtime_min }) : null)}
        />
      {/each}
    </Row>
  {/if}

  <!-- Fehlt in deiner Sammlung — ans Ende gerueckt (es ist kein Angebot
       zum Schauen, sondern zum Anfragen) und deutlich als fremd markiert:
       Schild, zurueckgenommenes Bild und darunter, was ein Klick tut.
       Ohne eingetragene Seerr-Adresse liefert das Backend seerr_url: null;
       die Karte ist dann ein blosser Hinweis ohne Link. Die Beizeile nennt
       nur die Quelle — die Reihe ist eine eigenstaendige TMDB-Funktion. -->
  {#if missing?.items?.length}
    <div bind:this={seerrReihe}>
      <Row title={t('start.fehltInSammlung')} sub={t('start.ausTmdb')}>
        <!-- Quellenangabe: Titel und Poster dieser Reihe kommen von TMDB, und
             die TMDB-Nutzungsbedingungen verlangen, die Nutzung mit dem
             TMDB-Logo kenntlich zu machen. Klein wie ein Wort der Beizeile,
             also deutlich leiser als das CINEMATEK-Logo oben; der
             Pflichthinweis selbst steht im Abspann (+layout.svelte). -->
        {#snippet quelle()}
          <a class="tmdb-quelle" href="https://www.themoviedb.org" target="_blank"
             rel="noopener noreferrer" aria-label={t('start.tmdbQuelle')}>
            <img src="/tmdb/tmdb-logo.svg" alt="TMDB" width="77" height="10" />
          </a>
        {/snippet}
        {#each missing.items as m (m.tmdb_id)}
          <PosterCard
            id={m.tmdb_id}
            name={m.title}
            href={m.seerr_url || undefined}
            imgSrc={m.poster_url}
            facts={facts(m.year, m.vote_average ? `★ ${m.vote_average.toFixed(1)}` : null)}
            hint={m.reason}
            badge={t('start.nichtInJellyfin')}
            fremd
            fuss={m.angefragt ? t('start.schonAngefragt') : (m.seerr_url ? t('start.anfragen') : null)}
            fussLeise={!!m.angefragt}
          />
        {/each}
      </Row>
    </div>
  {/if}

  <!-- Datenstand. Bewusst klein und ganz unten: eine Angabe zum Nachsehen,
       kein Hinweis, der jeden Besuch unterbricht. -->
  {#if standZeile}
    <footer class="fuss">
      <span title={t('start.letzterAbgleich')}>{standZeile}</span>
    </footer>
  {/if}
</main>
<!-- Rueckmeldung zum Ausblenden. Liegt ausserhalb von <main>, damit sie beim
     Scrollen unten stehen bleibt. -->
{#if hinweis}
  <!-- Maus oder Fokus auf dem Kasten halten die Uhr an (hinweisHalten). -->
  <div class="rueckmeldung" role="status" aria-live="polite"
       onpointerenter={(e) => { if (e.pointerType === 'mouse') hinweisHalten('maus', true); }}
       onpointerleave={(e) => { if (e.pointerType === 'mouse') hinweisHalten('maus', false); }}
       onfocusin={() => hinweisHalten('fokus', true)}
       onfocusout={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) hinweisHalten('fokus', false); }}>
    <span>{hinweis.text}</span>
    {#if hinweis.zurueck}
      <button class="mini" onclick={hinweis.zurueck} disabled={zurueckPending}>
        {t('start.rueckgaengig')}
      </button>
    {/if}
  </div>
{/if}


<style>
  /* Der Hero laeuft nach unten ins Schwarz aus; die erste Reihe schiebt
     sich ein Stueck darueber, damit die Kante nicht als Linie liest.

     Der negative Rand haengt am Hero: ohne Tagesempfehlung (Backend weg oder
     leerer Kandidatenpool) gibt es nichts, worunter man sich schieben
     koennte — der Inhalt begann dann oberhalb des Bildschirms und lag unter
     der fixierten Kopfleiste. Ohne Hero traegt die Seite deren Hoehe selbst. */
  .sections {
    position: relative; z-index: 2;
    padding-top: var(--topbar-h);
    padding-bottom: var(--s-9);
  }
  .sections.mit-hero { margin-top: calc(var(--s-8) * -1); padding-top: 0; }
  /* Gleiche Mindesthoehe wie der Hero, damit nichts springt. */
  .hero-platz {
    min-height: clamp(620px, 88vh, 1040px);
    background: linear-gradient(180deg, var(--layer-1) 0%, var(--layer-0) 100%);
  }

  .zustand { padding: var(--s-5) var(--s-7); color: var(--text-dim); font-style: italic; }
  .schnellstart {
    display: flex; align-items: center; justify-content: space-between;
    gap: var(--s-5); flex-wrap: wrap;
    margin: var(--s-5) var(--s-7) var(--s-3);
    padding: var(--s-5) var(--s-6);
    background: var(--layer-2); border: 1px solid var(--gold-ring);
    border-radius: var(--r-lg);
  }
  .schnellstart h2 {
    margin: 0 0 var(--s-1);
    font-family: var(--font-display); font-size: 22px; font-weight: 600; color: var(--text);
  }
  .schnellstart p { margin: 0; color: var(--text-muted); font-size: 14px; line-height: 1.5; }
  .schnellstart-knoepfe { display: flex; align-items: center; gap: var(--s-3); }
  .schnellstart-los {
    display: inline-flex; align-items: center; min-height: 44px; padding: 0 var(--s-5);
    background: var(--accent); color: var(--bg); border-radius: var(--r-full);
    font-family: var(--font-ui); font-size: 13px; font-weight: 500;
    letter-spacing: 0.06em; text-transform: uppercase; text-decoration: none;
  }
  .schnellstart-los:hover { background: var(--gold-bright); }
  .zustand.fehler { font-style: normal; }
  .zustand.fehler p { color: var(--danger); font-size: 14px; margin: 0 0 var(--s-4); }

  /* Kachelgruppen ("Diese Woche", "Auch interessant") tragen dieselbe
     Ueberschrift wie die Reihen (Row.svelte): eine Gestalt fuer alles. */
  .abschnitt { margin-top: var(--s-8); }
  .abschnitt-kopf {
    margin: 0 0 var(--s-4); padding: 0 var(--s-7);
    font-family: var(--font-ui); font-size: 19px; font-weight: 600;
    letter-spacing: 0.01em; line-height: 1.25; text-transform: none; color: var(--text);
  }
  /* Spaltenzahl nach Anzahl: zwei oder vier Kacheln zwei Spalten, drei
     ab 1281px drei Spalten (sonst zwei plus Loch, Testbericht), eine allein
     nicht ueber die halbe Breite gedehnt. Die Obergrenze haelt die Kacheln
     auf 4K-Schirmen lesbar. */
  .kacheln {
    display: grid; grid-template-columns: minmax(0, 1fr);
    gap: var(--s-4); padding: 0 var(--s-7); max-width: 1720px;
  }
  .kacheln[data-anzahl='1'] { max-width: 860px; }
  /* Eigene Zelle statt display: contents - das nimmt manchen Browsern die
     Rolle "status" aus dem Barrierefreiheitsbaum. */
  .quittung-zelle { display: flex; min-width: 0; }
  .quittung-zelle > :global(*) { flex: 1; min-width: 0; }
  @media (min-width: 821px) {
    .kacheln[data-anzahl='2'], .kacheln[data-anzahl='4'] { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  @media (min-width: 1281px) {
    .kacheln[data-anzahl='3'] { grid-template-columns: repeat(3, minmax(0, 1fr)); max-width: 2400px; }
  }

  .zeit {
    display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-2) var(--s-3);
    padding: 0 var(--s-7); margin-top: var(--s-2);
  }
  .zeit-titel {
    margin: 0 var(--s-2) 0 0; font-family: var(--font-ui); font-size: 14px;
    font-weight: 400; letter-spacing: 0; color: var(--text-muted);
  }
  .zeit-chips { display: flex; flex-wrap: wrap; gap: var(--s-2); }
  .chip {
    min-height: 34px; padding: 0 var(--s-4); border-radius: var(--r-full);
    border: 1px solid rgba(255, 255, 255, 0.14); background: var(--layer-2);
    color: var(--text); font-family: var(--font-ui); font-size: 13px; cursor: pointer;
    transition: border-color var(--dur-fast) var(--ease), background var(--dur-fast) var(--ease);
  }
  .chip:hover:not(:disabled) { border-color: var(--gold-ring); background: var(--layer-3); }
  .chip.active { border-color: var(--accent); background: var(--layer-3); }
  .chip:disabled { opacity: 0.6; cursor: default; }
  .zeit-hint { flex-basis: 100%; font-size: 12px; color: var(--text-dim); margin: var(--s-1) 0 0; }
  .leer {
    color: var(--text-dim); font-style: italic;
    padding: var(--s-4) var(--s-7);
  }

  .fuss {
    margin-top: var(--s-8); padding: 0 var(--s-7);
    font-size: 12px; color: var(--text-dim);
  }

  /* TMDB-Logo in der Beizeile von "Fehlt in deiner Sammlung". 10px hoch, so
     hoch wie die Versalien der 16px-Beizeile; die Unterkante sitzt auf deren
     Grundlinie, das Logo liest sich also wie ein Wort. Nur die Hoehe wird
     gesetzt: TMDB verbietet Aenderungen an Farbe und Seitenverhaeltnis, darum
     auch keine Deckkraft und kein Filter. */
  .tmdb-quelle {
    display: inline-block; vertical-align: baseline;
    margin-left: var(--s-1); border-radius: 2px;
  }
  .tmdb-quelle img { display: block; height: 10px; width: auto; }

  /* Sitzt unten links statt mittig: unten rechts oeffnet sich das
     Chat-Fenster (z-index 150 gegen 201). */
  .rueckmeldung {
    position: fixed; z-index: 150;
    /* border-box, weil die Deckelung sonst nur den Inhalt meint: mit 16px
       Polster links und rechts war der Kasten 34px breiter als gerechnet und
       lag auf dem Chat-Knopf. */
    box-sizing: border-box;
    left: var(--s-5); bottom: var(--s-5);
    max-width: min(440px, calc(100vw - 2 * var(--s-5)));
    display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-3);
    padding: var(--s-3) var(--s-4);
    background: var(--layer-3); border: 1px solid var(--border-strong);
    border-radius: var(--r-md); box-shadow: var(--elev-2);
    font-size: 13px; color: var(--text); line-height: 1.4;
    animation: hereinschieben var(--dur-base) var(--ease);
  }
  @keyframes hereinschieben {
    from { opacity: 0; transform: translateY(8px); }
    to   { opacity: 1; transform: none; }
  }

  /* Sekundaere Handlungen: Goldrand statt Goldflaeche. Vollgold bleibt
     dem Abspielen-Knopf im Hero vorbehalten. */
  .mini {
    background: transparent; border: 1px solid var(--border-strong);
    color: var(--text-muted); padding: 7px 12px;
    border-radius: var(--r-sm); font-size: 12px;
    font-family: var(--font-ui); cursor: pointer; white-space: nowrap;
    transition: border-color var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease);
  }
  .mini:hover:not(:disabled) { border-color: var(--accent); color: var(--accent); }
  .mini:disabled { opacity: 0.5; cursor: wait; }

  @media (max-width: 820px) {
    .sections.mit-hero { margin-top: calc(var(--s-6) * -1); }
    .hero-platz { min-height: max(480px, 72vh); }
    .abschnitt { margin-top: var(--s-6); }
    .abschnitt-kopf { font-size: 18px; }
    .abschnitt-kopf, .kacheln, .zeit, .zustand, .fuss { padding-left: var(--s-4); padding-right: var(--s-4); }
    .leer { padding-left: var(--s-4); }
    .rueckmeldung { left: var(--s-4); bottom: var(--s-4); }
    .chip { min-height: 40px; }
    .schnellstart { margin: var(--s-4) var(--s-4) var(--s-2); padding: var(--s-4); }
    .schnellstart .mini { min-height: 44px; }
  }
</style>
