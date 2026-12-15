<script>
  /* Serienuebersicht, auf dieselben Bausteine gebracht wie die Filmseite:
     PosterCard statt eigener Kachel, gleiche Filterzeile, gleicher Kopf.

     Seit Paket 4 (Testbericht) auch mit denselben Filtern wie die Filmliste
     (Fortschritt, Jahrzehnt, deutscher Ton, Favoriten, Merkliste) und mit der
     KI-Beschreibungssuche. Die laeuft hier mit media_type=series, liefert
     also nur Serien - der alte Einwand (gemischte Treffer) gilt nicht mehr. */
  import { onMount } from 'svelte';
  import { page } from '$app/stores';
  import PosterCard from '$lib/components/PosterCard.svelte';
  import Row from '$lib/components/Row.svelte';
  import { t, genre as genreText } from '$lib/i18n.svelte.js';
  import { stufe } from '$lib/stufen.js';

  let items = $state([]);
  let total = $state(0);
  let loading = $state(true);
  let error = $state('');
  let q = $state('');
  let genre = $state('');
  let jahrzehnt = $state('');
  let fortschritt = $state('');
  let deutschOnly = $state(false);
  let favOnly = $state(false);
  let merkOnly = $state(false);
  const STANDARD_SORT = 'name';
  let sort = $state(STANDARD_SORT);
  let order = $state('asc');

  /* KI-Suche ab drei Woertern, wie in der Filmliste. */
  const KI_AB_WOERTERN = 3;
  let kiTreffer = $state([]);
  let kiLaeuft = $state(false);
  let kiHinweis = $state('');
  /* Starke Treffer, die man schon gesehen hat (die Suche zeigt nur Ungesehenes). */
  let kiBekannt = $state([]);
  const wortzahl = (x) => x.trim().split(/\s+/).filter(Boolean).length;
  const kiGefragt = $derived(wortzahl(q) >= KI_AB_WOERTERN);
  const kiStattLeere = $derived(kiGefragt && !loading && items.length === 0
                                && (kiTreffer.length > 0 || kiLaeuft));

  /* Antworten kommen nicht zwingend in der Reihenfolge zurueck, in der sie
     losgeschickt wurden - die letzte Anfrage gewinnt. */
  let ladeLauf = 0;

  async function load() {
    const meins = ++ladeLauf;
    loading = true;
    error = '';
    try {
      const params = new URLSearchParams({ sort, order, limit: '500' });
      if (q.trim()) params.set('q', q.trim());
      if (genre) params.set('genre', genre);
      if (jahrzehnt) params.set('decade', jahrzehnt);
      if (fortschritt) params.set('fortschritt', fortschritt);
      if (deutschOnly) params.set('audio_lang', 'de');
      if (favOnly) params.set('favorites_only', 'true');
      if (merkOnly) params.set('watchlist_only', 'true');
      const r = await fetch(`/api/series?${params}`, { credentials: 'include' });
      if (r.status === 401) { window.location.href = '/login'; return; }
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data = await r.json();
      if (meins !== ladeLauf) return;
      items = data.items || [];
      total = data.total || 0;
    } catch (e) {
      if (meins !== ladeLauf) return;
      error = String(e?.message || e);
    } finally {
      if (meins === ladeLauf) loading = false;
    }
  }

  let kiLauf = 0;
  async function ladeKi(text) {
    const meins = ++kiLauf;
    kiLaeuft = true;
    try {
      const r = await fetch('/api/recommendations/mood?media_type=series&k=12&q=' + encodeURIComponent(text));
      if (meins !== kiLauf) return;
      const d = r.ok ? await r.json() : null;
      kiTreffer = d?.results || [];
      kiBekannt = d?.bekannt || [];
      kiHinweis = (d?.ungefaehr || d?.nach_profil) ? (d.hinweis || '') : '';
    } catch { if (meins === kiLauf) { kiTreffer = []; kiBekannt = []; kiHinweis = ''; } }
    finally { if (meins === kiLauf) kiLaeuft = false; }
  }

  let sucheTimer = null;
  function beiEingabe() {
    clearTimeout(sucheTimer);
    sucheTimer = setTimeout(() => {
      load();
      const text = q.trim();
      if (wortzahl(text) >= KI_AB_WOERTERN) ladeKi(text);
      else { kiTreffer = []; kiBekannt = []; kiLauf++; kiLaeuft = false; }
    }, 250);
  }

  /* Die Auswahllisten (Genres, Jahrzehnte) kommen aus dem ungefilterten
     Bestand: aus den angezeigten Treffern gebaut, schrumpften sie mit jedem
     gesetzten Filter. Ein Serien-Facettenendpunkt existiert nicht, also wird
     der Bestand einmal ungefiltert geholt. */
  let alleGenres = $state([]);
  let jahrzehnte = $state([]);

  async function ladeBestand() {
    try {
      const r = await fetch('/api/series?limit=500', { credentials: 'include' });
      if (!r.ok) return;
      const d = await r.json();
      // Mit Anzahl je Genre wie bei den Filmen (Testbericht).
      const set = new Map();
      const dek = new Map();
      for (const x of (d.items || [])) {
        for (const g of (x.genres || [])) set.set(g, (set.get(g) ?? 0) + 1);
        if (x.year) {
          const j = Math.floor(x.year / 10) * 10;
          dek.set(j, (dek.get(j) ?? 0) + 1);
        }
      }
      alleGenres = [...set].sort((a, b) => b[1] - a[1]).map(([name, anzahl]) => ({ name, anzahl }));
      jahrzehnte = [...dek].sort((a, b) => b[0] - a[0]).map(([j, anzahl]) => ({ j, anzahl }));
    } catch {}
  }

  const filterAktiv = $derived(!!(q || genre || jahrzehnt || fortschritt || deutschOnly || favOnly || merkOnly
                                   || sort !== STANDARD_SORT || order !== 'asc'));
  /* Setzt auch die Sortierung zurueck (Testbericht 12/2026). */
  function zuruecksetzen() {
    q = ''; genre = ''; jahrzehnt = ''; fortschritt = '';
    deutschOnly = false; favOnly = false; merkOnly = false;
    sort = STANDARD_SORT; order = 'asc';
    kiTreffer = []; kiBekannt = []; kiLauf++; kiLaeuft = false;
    load();
  }

  function jahrText(s) {
    if (!s.year) return '';
    if (s.status === 'ended' && s.end_year && s.end_year !== s.year) return `${s.year}–${s.end_year}`;
    if (s.status === 'continuing') return `${s.year}–`;
    return `${s.year}`;
  }

  const fakten = (s) => [jahrText(s),
                         s.episode_count ? t('serien.folgen', { n: s.episode_count }) : null,
                         s.rating ? `★ ${s.rating.toFixed(1)}` : null]
                        .filter(Boolean).join(' · ');

  /* Filter und Scrollposition im Verlauf merken, wie auf der Filmseite:
     "Zurueck" von einer Serie fuehrt sonst auf eine frisch geladene Liste
     ganz oben. Wiederherstellung und onMount melden die Ladung nur an,
     ausgefuehrt wird sie einmal am Ende des Ticks. */
  let ausSchnappschuss = false;
  let startTimer = null;
  let zielScrollY = 0;
  function starteLadung(scrollY = 0) {
    zielScrollY = scrollY;
    clearTimeout(startTimer);
    startTimer = setTimeout(async () => {
      await load();
      if (kiGefragt) ladeKi(q);
      if (zielScrollY) requestAnimationFrame(() => window.scrollTo(0, zielScrollY));
    }, 0);
  }

  export const snapshot = {
    capture: () => ({ q, genre, jahrzehnt, fortschritt, deutschOnly, favOnly, merkOnly, sort, order,
                      scrollY: typeof window !== 'undefined' ? window.scrollY : 0 }),
    restore: (s) => {
      if (!s) return;
      ausSchnappschuss = true;
      q = s.q ?? ''; genre = s.genre ?? ''; jahrzehnt = s.jahrzehnt ?? '';
      fortschritt = s.fortschritt ?? ''; deutschOnly = !!s.deutschOnly;
      favOnly = !!s.favOnly; merkOnly = !!s.merkOnly;
      sort = s.sort ?? 'name'; order = s.order ?? 'asc';
      starteLadung(s.scrollY ?? 0);
    },
  };

  onMount(() => {
    if (!ausSchnappschuss) {
      const sp = $page.url.searchParams;
      if (sp.get('genre')) genre = sp.get('genre');
      if (sp.get('q')) q = sp.get('q');
      if (sp.get('decade')) jahrzehnt = sp.get('decade');
      starteLadung();
    }
    ladeBestand();
    return () => { clearTimeout(startTimer); clearTimeout(sucheTimer); };
  });
</script>

<svelte:head><title>{t('serien.seitentitel')}</title></svelte:head>

<main id="inhalt">
  <h1 class="sr-only">{t('serien.ueberschrift')}</h1>

  <div class="kopf">
    <h2>{t('serien.deine')}</h2>
    {#if !kiStattLeere}
      <span class="zahl">{loading ? '…' : t('serien.anzahl', { n: items.length, gesamt: total })}</span>
    {/if}
  </div>

  <div class="suchzeile">
    <label class="feld">
      <span class="lupe" aria-hidden="true">⌕</span>
      <input type="search" bind:value={q} oninput={beiEingabe}
             placeholder={t('serien.suchePlatzhalterKi')}
             aria-label={t('serien.sucheLabel')} />
      {#if q}
        <button class="leeren" onclick={() => { q = ''; beiEingabe(); }}
                aria-label={t('serien.sucheLeeren')}>✕</button>
      {/if}
    </label>
    {#if filterAktiv}
      <button class="zuruecksetzen" onclick={zuruecksetzen}>{t('serien.filterZuruecksetzen')}</button>
    {/if}
  </div>

  <div class="filter">
    <select bind:value={genre} onchange={load} aria-label={t('serien.genre')}>
      <option value="">{t('serien.alleGenres')}</option>
      {#each alleGenres as g}<option value={g.name}>{genreText(g.name)} ({g.anzahl})</option>{/each}
    </select>
    <select bind:value={jahrzehnt} onchange={load} aria-label={t('serien.jahrzehnt')}>
      <option value="">{t('serien.alleJahrzehnte')}</option>
      {#each jahrzehnte as d}
        <option value={String(d.j)}>{t('serien.jahrzehntName', { j: d.j })} ({d.anzahl})</option>
      {/each}
    </select>
    <select bind:value={fortschritt} onchange={load} aria-label={t('serien.fortschritt')}>
      <option value="">{t('serien.fortschrittAlle')}</option>
      <option value="neu">{t('serien.fortschrittNeu')}</option>
      <option value="angefangen">{t('serien.fortschrittAngefangen')}</option>
      <option value="durch">{t('serien.fortschrittDurch')}</option>
    </select>
    <label class="schalter" class:an={favOnly}>
      <input type="checkbox" bind:checked={favOnly} onchange={load} aria-label={t('serien.favoriten')} />
      <span aria-hidden="true">♥︎ {t('serien.favoriten')}</span>
    </label>
    <label class="schalter" class:an={merkOnly}>
      <input type="checkbox" bind:checked={merkOnly} onchange={load} aria-label={t('serien.merkliste')} />
      <span aria-hidden="true">{t('serien.merkliste')}</span>
    </label>
    <label class="schalter" class:an={deutschOnly}>
      <input type="checkbox" bind:checked={deutschOnly} onchange={load} aria-label={t('serien.deutscherTon')} />
      <span aria-hidden="true">{t('serien.deutscherTon')}</span>
    </label>
    <select bind:value={sort} aria-label={t('serien.sortierung')}
            onchange={() => { if (sort === 'ai_match' && order === 'asc') order = 'desc'; load(); }}>
      <option value="name">{t('serien.sortTitel')}</option>
      <option value="year">{t('serien.sortJahr')}</option>
      <option value="rating">{t('serien.sortBewertung')}</option>
      <option value="added">{t('serien.sortHinzugefuegt')}</option>
      <option value="ai_match">{t('serien.sortPassung')}</option>
    </select>
    <select bind:value={order} onchange={load} aria-label={t('serien.reihenfolge')}>
      <option value="asc">{t('serien.aufsteigend')}</option>
      <option value="desc">{t('serien.absteigend')}</option>
    </select>
  </div>

  {#if kiGefragt}
    {#if kiTreffer.length}
      <Row title={t('serien.kiVorschlaege')} level={2}
           sub={kiLaeuft ? t('serien.kiSuchtNoch') : (kiHinweis || t('serien.kiPassendZu', { q }))}>
        {#each kiTreffer as r (r.movie_id)}
          <PosterCard
            id={r.movie_id}
            name={r.name}
            href={`/series/${r.movie_id}`}
            facts={[r.year, r.episode_count ? t('serien.folgen', { n: r.episode_count }) : null].filter(Boolean).join(' · ')}
            badge={r.relevanz != null ? t(`serien.treffer${stufe(r.relevanz)}`) : null}
          />
        {/each}
      </Row>
      {#if kiBekannt.length && !kiLaeuft}
        <p class="bekannt">{t('serien.kennstDuSchon')}
          {#each kiBekannt as b, i (b.movie_id)}{i ? ', ' : ' '}<a href={b.media_type === 'series' ? `/series/${b.movie_id}` : `/movie/${b.movie_id}`}>{b.name}</a>{/each}
        </p>
      {/if}
    {:else if kiLaeuft}
      <p class="hinweis">{t('serien.kiSucht')}</p>
    {/if}
  {/if}

  {#if error}
    <p class="hinweis fehler">{t('serien.fehlerText', { text: error })}</p>
  {:else if loading}
    <p class="hinweis">{t('serien.ladeSerien')}</p>
  {:else if kiStattLeere}
    {#if kiTreffer.length}
      <p class="hinweis">{t('serien.nurKiTreffer')}</p>
    {/if}
  {:else if items.length === 0}
    <div class="leer">
      <p>{q.trim() ? t('serien.keinTreffer') : filterAktiv ? t('serien.keinFilter') : t('serien.nochKeine')}</p>
    </div>
  {:else}
    <div class="gitter">
      {#each items as s (s.id)}
        <PosterCard
          id={s.id}
          name={s.name}
          href={`/series/${s.id}`}
          facts={fakten(s)}
          badge={s.status === 'continuing' ? t('serien.laeuft') : null}
          badgeStrong={s.status === 'continuing'}
          score={typeof s.match_score === 'number' ? s.match_score : null}
        />
      {/each}
    </div>
  {/if}
</main>

<style>
  main {
    padding: var(--s-6) var(--s-7) var(--s-9);
    color: var(--text); font-family: var(--font-ui);
  }

  .kopf {
    display: flex; align-items: baseline; gap: var(--s-4);
    margin-bottom: var(--s-5);
  }
  .kopf h2 {
    font-family: var(--font-display); font-size: 30px; font-weight: 600;
    margin: 0; letter-spacing: 0.01em;
  }
  .zahl { font-size: 13px; color: var(--text-dim); }

  .suchzeile {
    display: flex; gap: var(--s-3); align-items: center;
    margin-bottom: var(--s-3); flex-wrap: wrap;
  }
  .feld {
    flex: 1; min-width: 260px;
    display: flex; align-items: center; gap: var(--s-3);
    height: 46px; padding: 0 var(--s-4);
    border-radius: var(--r-full); background: var(--layer-2);
    border: 1px solid transparent; cursor: text;
    transition: border-color var(--dur-base) var(--ease),
                box-shadow var(--dur-base) var(--ease);
  }
  .feld:focus-within {
    border-color: var(--gold-ring); box-shadow: 0 0 0 4px var(--gold-wash);
  }
  .lupe { color: var(--text-dim); font-size: 17px; }
  .feld input {
    flex: 1; min-width: 0; background: none; border: 0; outline: 0;
    color: var(--text); font-family: var(--font-ui); font-size: 15px;
  }
  .feld input::placeholder { color: var(--text-dim); }
  .feld input::-webkit-search-cancel-button { display: none; }
  .leeren {
    background: none; border: 0; color: var(--text-dim);
    cursor: pointer; font-size: 14px; padding: 2px 4px;
  }
  .leeren:hover { color: var(--text); }

  .zuruecksetzen {
    background: transparent; border: 1px solid var(--border-strong);
    color: var(--text-muted); padding: 10px var(--s-4);
    border-radius: var(--r-full); font-size: 13px;
    font-family: var(--font-ui); cursor: pointer; white-space: nowrap;
    transition: border-color var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease);
  }
  .zuruecksetzen:hover { border-color: var(--accent); color: var(--accent); }

  .filter {
    display: flex; gap: var(--s-2); flex-wrap: wrap; align-items: center;
    margin-bottom: var(--s-6);
  }
  .filter select {
    height: 38px; padding: 0 var(--s-3);
    background: var(--layer-2); color: var(--text);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: var(--r-sm);
    font-family: var(--font-ui); font-size: 13px; cursor: pointer;
    transition: border-color var(--dur-fast) var(--ease);
  }
  .filter select:hover { border-color: var(--gold-ring); }
  .filter select:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }

  .schalter {
    /* border-box: sonst kamen Innenabstand und Rand zur halben Breite dazu,
       und am Handy stand jeder Schalter allein in seiner Zeile. */
    box-sizing: border-box;
    display: flex; align-items: center; gap: 7px;
    height: 38px; padding: 0 var(--s-3);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: var(--r-sm); cursor: pointer;
    font-size: 13px; color: var(--text-muted); user-select: none;
    transition: all var(--dur-fast) var(--ease);
  }
  .schalter:hover { border-color: var(--gold-ring); }
  .schalter.an { color: var(--accent); border-color: var(--accent); background: var(--gold-wash); }
  .schalter input { accent-color: var(--accent); margin: 0; }

  /* Volle Breite, Spaltenzahl in festen Stufen. Vorher deckelte main auf
     1800px: auf einem 3840px-Schirm blieben 1944px ungenutzt, waehrend die
     Kacheln bei 243px klein blieben. Jetzt 12 Spalten a 297px statt 7 a 243px
     — groessere Poster UND weniger Scrollen, bezahlt aus dem Leerraum.
     Stufen statt clamp(vw): vw skaliert linear und sprang auf Laptopbreiten
     unguenstig um. */
  .gitter {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
    gap: var(--s-4);
  }
  @media (min-width: 1200px) {
    .gitter { grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); }
  }
  @media (min-width: 2000px) {
    .gitter { grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); }
  }
  @media (min-width: 3000px) {
    .gitter { grid-template-columns: repeat(auto-fill, minmax(290px, 1fr)); }
  }

  .hinweis { color: var(--text-dim); font-style: italic; padding: var(--s-5) 0; }
  .bekannt { color: var(--text-dim); margin: calc(-1 * var(--s-3)) 0 var(--s-5); }
  .bekannt a { color: var(--text); }
  .hinweis.fehler { color: var(--danger); font-style: normal; }
  .leer { padding: var(--s-7) 0; }
  .leer p { color: var(--text-muted); margin: 0; }

  @media (max-width: 820px) {
    main { padding: var(--s-4) var(--s-4) var(--s-8); }
    .kopf h2 { font-size: 24px; }
    .filter select, .schalter { flex: 1 1 calc(50% - var(--s-2)); }
    .gitter { gap: var(--s-3); }
  }
</style>
