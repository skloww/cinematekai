<script>
  /* Eine Wisch- oder Veto-Runde von "Gemeinsam schauen" (backend/runden.py).
     Jede Person stimmt auf dem eigenen Geraet ab; die Komponente fragt alle
     paar Sekunden nach dem Stand, solange die Runde laeuft und der Tab
     sichtbar ist. Das Backend liefert nur die eigenen Stimmen und wer fertig
     ist - wer wofuer gestimmt hat, steht nirgends.

     Wischen: eine Karte nach der anderen. Ziehen nach rechts = Ja, nach links
     = Nein (Maus, Finger oder Stift), dazu Knoepfe und Pfeiltasten.
     Veto: alle Titel auf einmal, je einer laesst sich streichen. */
  import { onMount, tick } from 'svelte';
  import { api } from '$lib/api.js';
  import { t, genre } from '$lib/i18n.svelte.js';

  let { id, onschliessen = () => {}, onstand = () => {} } = $props();

  const TAKT_MS = 3000;
  const SCHWELLE_PX = 90;

  let r = $state(/** @type {any} */(null));
  let fehler = $state('');
  let laeuft = $state(false);
  let weg = $state(false);           // 404: Runde gibt es nicht (mehr)
  let dx = $state(0);
  let zieht = $state(false);
  let startX = 0;
  let ueberschrift = $state(/** @type {HTMLElement|null} */(null));
  let bereich = $state(/** @type {HTMLElement|null} */(null));

  async function laden() {
    const a = await api(`/api/together/runde/${id}`);
    if (a.status === 404) { weg = true; r = null; onstand(null); return; }
    if (!a.ok) { if (!r) fehler = a.fehler; return; }
    fehler = '';
    r = a.daten;
    onstand(r);
  }

  onMount(async () => {
    await laden();
    await tick();
    ueberschrift?.focus();
  });

  // Nachfragen, solange die Runde laeuft - nur im sichtbaren Tab.
  $effect(() => {
    if (!r || r.status !== 'offen') return;
    // Nicht, waehrend die eigene Stimme unterwegs ist - sonst spraenge die
    // Karte kurz zurueck.
    const uhr = setInterval(() => {
      if (document.visibilityState === 'visible' && !laeuft) laden();
    }, TAKT_MS);
    const sichtbar = () => { if (document.visibilityState === 'visible' && !laeuft) laden(); };
    document.addEventListener('visibilitychange', sichtbar);
    return () => { clearInterval(uhr); document.removeEventListener('visibilitychange', sichtbar); };
  });

  let offene = $derived(r?.art === 'wischen' ? (r.titel ?? []).filter((x) => x.meine_stimme == null) : []);
  let aktuell = $derived(offene[0] ?? null);
  let nummer = $derived(aktuell ? r.titel.indexOf(aktuell) + 1 : 0);
  let andere = $derived((r?.personen ?? []).filter((p) => !p.ich).map((p) => p.name).join(', '));
  // Nur die anderen: die eigene Karte liegt ohnehin vor einem.
  let fehlen = $derived((r?.personen ?? []).filter((p) => !p.fertig && !p.ich).map((p) => p.name).join(', '));
  let artName = $derived(r ? t(r.art === 'veto' ? 'gemeinsam.rundeArtVeto' : 'gemeinsam.rundeArtWischen') : '');

  async function stimmen(movieId, ja = null) {
    if (laeuft || r?.status !== 'offen') return;
    laeuft = true; fehler = '';
    const body = { movie_id: movieId };
    if (ja !== null) body.ja = ja;
    // Gleich weiterblaettern; die Antwort bringt den echten Stand.
    dx = 0;
    if (ja !== null) {
      const x = r.titel.find((t) => t.movie_id === movieId);
      if (x) x.meine_stimme = ja;
    }
    const a = await api(`/api/together/runde/${id}/stimme`, { method: 'POST', body });
    laeuft = false;
    dx = 0;
    if (a.ok) { r = a.daten; onstand(r); return; }
    if (a.status === 404) { weg = true; r = null; onstand(null); return; }
    fehler = a.status === 409 ? '' : a.fehler;
    await laden();
  }

  // --- Ziehen (Maus, Finger, Stift) -------------------------------------
  function runter(e) {
    if (!aktuell || laeuft) return;
    zieht = true; startX = e.clientX; dx = 0;
    e.currentTarget.setPointerCapture?.(e.pointerId);
  }
  function ziehen(e) { if (zieht) dx = e.clientX - startX; }
  function los() {
    if (!zieht) return;
    zieht = false;
    if (aktuell && Math.abs(dx) >= SCHWELLE_PX) stimmen(aktuell.movie_id, dx > 0);
    else dx = 0;
  }

  function taste(e) {
    if (!aktuell || laeuft || e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
    // Nur, wenn nichts anderes den Fokus hat oder er in der Runde liegt -
    // sonst stimmte ein Pfeil auf einem anderen Knopf versehentlich ab.
    const ziel = /** @type {HTMLElement} */(e.target);
    if (!(ziel === document.body || bereich?.contains(ziel))) return;
    if (ziel?.closest?.('input, textarea, select, [contenteditable="true"], dialog')) return;
    if (e.key === 'ArrowRight') { e.preventDefault(); stimmen(aktuell.movie_id, true); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); stimmen(aktuell.movie_id, false); }
  }

  async function beenden() {
    laeuft = true;
    await api(`/api/together/runde/${id}/beenden`, { method: 'POST' });
    laeuft = false;
    onschliessen();
  }

  const fakten = (x) => [
    x.year,
    x.runtime_min ? (x.media_type === 'series' ? t('serie.minProFolge', { n: x.runtime_min })
                                               : `${x.runtime_min} min`) : null,
    (x.genres ?? []).slice(0, 2).map(genre).join(', '),
  ].filter(Boolean).join(' · ');
  const link = (x) => (x.media_type === 'series' ? `/series/${x.movie_id}` : `/movie/${x.movie_id}`);
  const bild = (x, w = 400) => `/api/image/${x.movie_id}?w=${w}`;
</script>

<svelte:window onkeydown={taste} />

<section class="runde" aria-labelledby="runde-titel-{id}" bind:this={bereich}>
  {#if weg}
    <p class="leise">{t('gemeinsam.rundeNichtGefunden')}</p>
    <button class="neben" onclick={onschliessen}>{t('gemeinsam.rundeSchliessen')}</button>
  {:else if !r}
    {#if fehler}<p class="fehler-text">{fehler}</p>{:else}<div class="spinner" aria-hidden="true"></div>{/if}
  {:else}
    <header class="kopf">
      <h2 id="runde-titel-{id}" tabindex="-1" bind:this={ueberschrift}>
        {artName}{#if andere}{' '}<span class="mit">{t('gemeinsam.rundeMit', { namen: andere })}</span>{/if}
      </h2>
      <p class="leise">{r.ich_starte ? t('gemeinsam.rundeVonDir')
        : r.von ? t('gemeinsam.rundeVon', { name: r.von.name }) : ''}</p>
    </header>

    <div aria-live="polite">
      {#if r.status === 'fertig'}
        <div class="ergebnis">
          {#if r.ergebnis}
            <p class="ergebnis-text">{t(r.ergebnis_art === 'einig' ? 'gemeinsam.rundeEinig'
              : r.ergebnis_art === 'veto' ? 'gemeinsam.rundeVetoErgebnis' : 'gemeinsam.rundeNaechste')}</p>
            <a class="sieger" href={link(r.ergebnis)}>
              <img src={bild(r.ergebnis)} alt="" />
              <span class="sieger-text">
                <strong>{r.ergebnis.name}</strong>
                <span class="leise">{fakten(r.ergebnis)}</span>
                <span class="zum-titel">{t('gemeinsam.rundeZumTitel')} →</span>
              </span>
            </a>
          {:else}
            <p class="ergebnis-text">{t('gemeinsam.rundeKeins')}</p>
          {/if}
        </div>
      {:else if r.status !== 'offen'}
        <p class="leise">{t(r.status === 'abgelaufen' ? 'gemeinsam.rundeAbgelaufen' : 'gemeinsam.rundeAbgebrochen')}</p>
      {:else if fehlen}
        <p class="stand">{t('gemeinsam.rundeWartetAuf', { namen: fehlen })}</p>
      {:else if r.ich_fertig}
        <p class="stand">{t('gemeinsam.rundeAlleFertig')}</p>
      {/if}
    </div>

    {#if r.status === 'offen' && r.art === 'wischen'}
      {#if aktuell}
        <p class="zahl">{t('gemeinsam.rundeTitelZahl', { n: nummer, gesamt: r.titel.length })}</p>
        <div class="stapel">
          {#key aktuell.movie_id}
            <div class="karte" class:zieht
                 style="transform: translateX({dx}px) rotate({dx / 18}deg)"
                 onpointerdown={runter} onpointermove={ziehen} onpointerup={los} onpointercancel={los}>
              <img src={bild(aktuell, 600)} alt="" draggable="false" />
              <span class="stempel ja" style="opacity:{Math.max(0, Math.min(1, dx / SCHWELLE_PX))}">{t('gemeinsam.rundeJa')}</span>
              <span class="stempel nein" style="opacity:{Math.max(0, Math.min(1, -dx / SCHWELLE_PX))}">{t('gemeinsam.rundeNein')}</span>
              <div class="karte-text">
                <strong>{aktuell.name}</strong>
                <span>{fakten(aktuell)}</span>
                {#if aktuell.gemeinsam != null}<span class="passt">{t('gemeinsam.rundePasst', { n: aktuell.gemeinsam })}</span>{/if}
              </div>
            </div>
          {/key}
        </div>
        <div class="wahl">
          <button class="nein-knopf" onclick={() => stimmen(aktuell.movie_id, false)} disabled={laeuft}
                  aria-label={t('gemeinsam.rundeNeinLang', { name: aktuell.name })}>✕ {t('gemeinsam.rundeNein')}</button>
          <a class="mini" href={link(aktuell)} target="_blank" rel="noopener">{t('gemeinsam.rundeZumTitel')}</a>
          <button class="ja-knopf" onclick={() => stimmen(aktuell.movie_id, true)} disabled={laeuft}
                  aria-label={t('gemeinsam.rundeJaLang', { name: aktuell.name })}>♥ {t('gemeinsam.rundeJa')}</button>
        </div>
        <p class="klein">{t('gemeinsam.rundeWischHilfe')}</p>
      {:else}
        <p class="durch">{t('gemeinsam.rundeDurch')}</p>
      {/if}
    {:else if r.status === 'offen' && r.art === 'veto'}
      <p class="klein">{t('gemeinsam.rundeVetoHilfe')}</p>
      <ul class="veto">
        {#each r.titel as x (x.movie_id)}
          <li class:gestrichen={x.gestrichen}>
            <a href={link(x)} target="_blank" rel="noopener" class="veto-bild"><img src={bild(x, 300)} alt="" loading="lazy" /></a>
            <span class="veto-text">
              <strong>{x.name}</strong>
              <span class="leise">{fakten(x)}</span>
            </span>
            <button class="mini" onclick={() => stimmen(x.movie_id)} disabled={laeuft || x.gestrichen}
                    aria-pressed={x.gestrichen} aria-label={t('gemeinsam.rundeStreichenLang', { name: x.name })}>
              {x.gestrichen ? `✓ ${t('gemeinsam.rundeGestrichen')}` : t('gemeinsam.rundeStreichen')}
            </button>
          </li>
        {/each}
      </ul>
    {/if}

    {#if fehler}<p class="fehler-text">{fehler}</p>{/if}

    <div class="fuss">
      {#if r.status === 'offen'}
        <button class="neben" onclick={beenden} disabled={laeuft}>
          {t(r.ich_starte ? 'gemeinsam.rundeBeenden' : 'gemeinsam.rundeVerlassen')}</button>
      {:else}
        <button class="neben" onclick={onschliessen}>{t('gemeinsam.rundeSchliessen')}</button>
      {/if}
    </div>
  {/if}
</section>

<style>
  .runde {
    background: var(--layer-1); border: 1px solid var(--border);
    border-radius: var(--r-lg); padding: var(--s-5); margin-bottom: var(--s-6);
  }
  .kopf h2 {
    font-family: var(--font-display); font-size: 22px; font-weight: 600; margin: 0; outline: 0;
  }
  .kopf .mit { font-family: var(--font-ui); font-size: 15px; font-weight: 400; color: var(--text-muted); }
  .leise { color: var(--text-dim); font-size: 13px; margin: var(--s-1) 0 var(--s-3); }
  .stand { color: var(--text-muted); font-size: 14px; margin: 0 0 var(--s-3); }
  .zahl { font-size: 12px; color: var(--text-dim); margin: 0 0 var(--s-2); text-align: center; }
  .klein { font-size: 12px; color: var(--text-dim); line-height: 1.5; margin: var(--s-3) 0; text-align: center; }
  .fehler-text { color: var(--danger); font-size: 14px; margin: var(--s-3) 0; }
  .durch {
    text-align: center; font-family: var(--font-display); font-style: italic;
    font-size: 18px; color: var(--gold-bright); margin: var(--s-5) 0;
  }

  .stapel { display: flex; justify-content: center; padding: var(--s-2) 0; overflow: hidden; }
  .karte {
    position: relative; width: min(280px, 72vw); aspect-ratio: 2 / 3;
    border-radius: var(--r-md); overflow: hidden; background: var(--layer-2);
    box-shadow: var(--elev-2); touch-action: pan-y; user-select: none; cursor: grab;
    transition: transform var(--dur-base) var(--ease);
  }
  .karte.zieht { transition: none; cursor: grabbing; }
  .karte img { width: 100%; height: 100%; object-fit: cover; display: block; pointer-events: none; }
  .karte-text {
    position: absolute; left: 0; right: 0; bottom: 0;
    display: flex; flex-direction: column; gap: 2px;
    padding: var(--s-6) var(--s-3) var(--s-3);
    background: linear-gradient(to top, rgba(0, 0, 0, 0.88), rgba(0, 0, 0, 0));
    color: #fff; font-size: 12px;
  }
  .karte-text strong { font-size: 16px; }
  .passt { color: var(--gold-bright); }
  .stempel {
    position: absolute; top: var(--s-4); padding: 2px 10px;
    font-weight: 700; font-size: 20px; letter-spacing: 0.1em; text-transform: uppercase;
    border: 3px solid currentColor; border-radius: var(--r-sm); pointer-events: none;
    background: rgba(0, 0, 0, 0.35);
  }
  .stempel.ja { left: var(--s-4); color: #6fd38b; transform: rotate(-12deg); }
  .stempel.nein { right: var(--s-4); color: #f07a7a; transform: rotate(12deg); }

  .wahl { display: flex; justify-content: center; align-items: center; gap: var(--s-3); margin-top: var(--s-4); flex-wrap: wrap; }
  .ja-knopf, .nein-knopf {
    min-height: 48px; min-width: 112px; padding: 0 var(--s-5);
    border-radius: var(--r-full); font-family: var(--font-ui); font-size: 15px; font-weight: 500; cursor: pointer;
  }
  .ja-knopf { background: var(--accent); color: var(--bg); border: 0; }
  .ja-knopf:hover:not(:disabled) { background: var(--gold-bright); }
  .nein-knopf { background: transparent; color: var(--text-muted); border: 1px solid var(--border-strong); }
  .nein-knopf:hover:not(:disabled) { border-color: var(--danger); color: var(--danger); }
  .ja-knopf:disabled, .nein-knopf:disabled { opacity: 0.5; cursor: wait; }

  .veto { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--s-3); }
  .veto li {
    display: grid; grid-template-columns: 56px 1fr auto; gap: var(--s-3); align-items: center;
    padding: var(--s-2); border-radius: var(--r-md); background: var(--layer-2);
    transition: opacity var(--dur-fast) var(--ease);
  }
  .veto li.gestrichen { opacity: 0.5; }
  .veto li.gestrichen strong { text-decoration: line-through; }
  .veto-bild img { width: 56px; aspect-ratio: 2 / 3; object-fit: cover; border-radius: var(--r-sm); display: block; }
  .veto-text { display: flex; flex-direction: column; min-width: 0; }
  .veto-text strong { font-size: 14px; overflow-wrap: anywhere; }
  .veto-text .leise { margin: 0; font-size: 12px; }

  .ergebnis { margin: var(--s-2) 0 var(--s-4); }
  .ergebnis-text {
    font-family: var(--font-display); font-style: italic; font-size: 20px;
    color: var(--gold-bright); margin: 0 0 var(--s-3);
  }
  .sieger {
    display: flex; gap: var(--s-4); align-items: center; text-decoration: none; color: var(--text);
    background: var(--layer-2); border-radius: var(--r-md); padding: var(--s-3);
    border: 1px solid var(--gold-ring);
  }
  .sieger img { width: 96px; aspect-ratio: 2 / 3; object-fit: cover; border-radius: var(--r-sm); }
  .sieger-text { display: flex; flex-direction: column; gap: var(--s-1); min-width: 0; }
  .sieger-text strong { font-size: 18px; }
  .zum-titel { color: var(--accent); font-size: 13px; }

  .fuss { margin-top: var(--s-4); display: flex; justify-content: flex-end; }
  .neben {
    min-height: 44px; padding: 0 var(--s-4);
    background: transparent; color: var(--text-muted);
    border: 1px solid var(--border-strong); border-radius: var(--r-full);
    font-family: var(--font-ui); font-size: 13px; cursor: pointer;
  }
  .neben:hover:not(:disabled) { border-color: var(--accent); color: var(--accent); }
  .mini {
    background: transparent; border: 1px solid var(--border-strong);
    color: var(--text-muted); padding: 7px 12px; min-height: 32px;
    border-radius: var(--r-sm); font-size: 12px; text-decoration: none;
    font-family: var(--font-ui); cursor: pointer; white-space: nowrap;
  }
  .mini:hover:not(:disabled) { border-color: var(--accent); color: var(--accent); }
  .mini:disabled { cursor: default; }
  .spinner {
    width: 36px; height: 36px; margin: var(--s-4) auto;
    border: 2px solid var(--layer-3); border-top-color: var(--accent);
    border-radius: var(--r-full); animation: dreh 0.9s linear infinite;
  }
  @keyframes dreh { to { transform: rotate(360deg); } }

  @media (max-width: 820px) {
    .runde { padding: var(--s-4); }
    /* Nein und Ja nebeneinander, "Zum Titel" darunter. */
    .wahl .mini { order: 3; flex-basis: 100%; text-align: center; max-width: 240px; }
    .ja-knopf, .nein-knopf { flex: 1 1 0; min-width: 0; max-width: 160px; }
    .veto li { grid-template-columns: 48px 1fr; }
    .veto li .mini { grid-column: 1 / -1; justify-self: start; }
    .veto-bild img { width: 48px; }
  }
</style>
