<script>
  /* Loeschempfehlung fuer Admins (backend/loeschempfehlung.py): Titel und
     einzelne Staffeln, die vermutlich niemand mehr braucht. Nur Kategorien,
     keine Zahlen je Person;
     geloescht wird hier nichts - die Links fuehren zum Titel in Radarr bzw.
     Sonarr (wenn deren Adressen eingetragen sind) und in Jellyfin.
     "Behalten" nimmt einen Titel dauerhaft aus der Liste (fuer alle Admins). */
  import { onMount } from 'svelte';
  import { goto } from '$app/navigation';
  import AdminNav from '$lib/components/AdminNav.svelte';
  import { api } from '$lib/api.js';
  import { t, zahl } from '$lib/i18n.svelte.js';

  let daten = $state(/** @type {any} */(null));
  let ladeFehler = $state('');
  let laeuft = $state(/** @type {Record<string, boolean>} */({}));
  let meldung = $state('');

  onMount(laden);

  async function laden() {
    const r = await api('/api/admin/loeschempfehlung');
    if (!r.ok) {
      if (r.status === 401 || r.status === 403) { goto('/'); return; }
      ladeFehler = r.fehler;
      return;
    }
    daten = r.daten;
  }

  async function behalten(x) {
    laeuft[x.id] = true; meldung = '';
    const r = await api('/api/admin/loeschempfehlung/behalten', { method: 'POST', body: { item_id: x.id } });
    laeuft[x.id] = false;
    if (!r.ok) { meldung = r.fehler; return; }
    for (const k of daten.kategorien) k.titel = k.titel.filter((y) => y.id !== x.id);
    daten.behalten = [...daten.behalten, x]
      .sort((a, b) => a.name.localeCompare(b.name) || (a.staffel ?? 0) - (b.staffel ?? 0));
    meldung = t('aufraeumen.behaltenOk', { name: anzeige(x) });
  }

  async function wiederAufnehmen(x) {
    laeuft[x.id] = true; meldung = '';
    const r = await api(`/api/admin/loeschempfehlung/behalten/${encodeURIComponent(x.id)}`, { method: 'DELETE' });
    laeuft[x.id] = false;
    if (!r.ok) { meldung = r.fehler; return; }
    meldung = t('aufraeumen.wiederOk', { name: anzeige(x) });
    await laden();
  }

  function dauer(x) {
    if (!x.laufzeit_min) return '';
    if (x.laufzeit_min < 120) return t('aufraeumen.minuten', { n: x.laufzeit_min });
    return t('aufraeumen.stunden', { n: zahl(x.laufzeit_min / 60, 1) });
  }

  /* Schluessel fuer {#each}: ein doppelter wirft auch im fertigen Build und
     liesse die ganze Seite leer. */
  const schluessel = (x) => `${x.media_type}:${x.id}:${x.staffel ?? ''}`;

  /* Name fuer Meldungen und Screenreader: bei einer Staffel mit Nummer. */
  const anzeige = (x) => (x.media_type === 'season'
    ? `${x.name} – ${t('aufraeumen.staffel', { n: x.staffel })}` : x.name);

  const fakten = (x) => [
    x.year,
    x.media_type === 'season' ? t('aufraeumen.staffel', { n: x.staffel })
      : x.media_type === 'series' ? t('aufraeumen.serie') : t('aufraeumen.film'),
    x.folgen ? t('aufraeumen.folgen', { n: x.folgen }) : null,
    dauer(x),
    x.angefragt ? t('aufraeumen.angefragt') : null,
  ].filter(Boolean).join(' · ');

  /* Welche Adresse fehlt noch ("Radarr", "Sonarr" oder beide) - null, wenn
     beide eingetragen sind. */
  const verwaltungFehlt = $derived.by(() => {
    const v = daten?.verwaltung;
    if (!v) return null;
    const fehlt = [!v.radarr && 'Radarr', !v.sonarr && 'Sonarr'].filter(Boolean);
    return fehlt.length ? { fehlt: fehlt.join(` ${t('aufraeumen.und')} `), n: fehlt.length } : null;
  });

  let anzahl = $derived(daten ? daten.kategorien.reduce((n, k) => n + k.titel.length, 0) : 0);
</script>

<svelte:head><title>{t('aufraeumen.seitentitel')}</title></svelte:head>

<div class="admin" id="inhalt">
  <h1 class="sr-only">{t('aufraeumen.titel')}</h1>
  <AdminNav />

  {#if ladeFehler}
    <p class="fehler" role="alert">{ladeFehler}</p>
  {:else if !daten}
    <p class="leise" aria-live="polite">{t('allgemein.laden')}</p>
  {:else}
    <section class="einleitung">
      <h2>{t('aufraeumen.titel')}</h2>
      <p>{t('aufraeumen.einleitung', { konten: daten.konten })}</p>
      <ul class="kriterien">
        <li>{t('aufraeumen.kSchonfrist', { n: daten.kriterien.schonfrist_monate })}</li>
        <li>{t('aufraeumen.kUngesehen', { n: daten.kriterien.ungesehen_monate })}</li>
        <li>{t('aufraeumen.kHalten')}</li>
        {#if daten.kriterien.anfrage_monate}
          <li>{t('aufraeumen.kAnfrage', { n: daten.kriterien.anfrage_monate })}</li>
        {/if}
        <li>{t('aufraeumen.kPassung', { n: daten.kriterien.passung_unter })}</li>
      </ul>
      <p class="klein">{t('aufraeumen.datenschutz')}</p>
      <p class="klein">{t('aufraeumen.loeschTipp')}</p>
      {#if verwaltungFehlt}
        <p class="klein">{t('aufraeumen.verwaltungFehlt', verwaltungFehlt)}
          <a href="/admin/einstellungen#verwaltung">{t('aufraeumen.verwaltungEinstellungen')}</a></p>
      {/if}
    </section>

    <p class="meldung" role="status" aria-live="polite">{meldung}</p>

    {#if daten.ausstehend}
      <p class="hinweis">{t('aufraeumen.ausstehend', { n: daten.ausstehend })}</p>
    {:else if !anzahl}
      <p class="hinweis">{t('aufraeumen.nichts')}</p>
    {/if}

    {#each daten.kategorien as k (k.art)}
      {#if k.titel.length}
        <section class="kategorie" aria-labelledby="kat-{k.art}">
          <h3 id="kat-{k.art}">{t(`aufraeumen.kat_${k.art}`)} <span class="zahl">{k.titel.length}</span></h3>
          <p class="klein">{t(`aufraeumen.kat_${k.art}Text`, { pause: daten.kriterien.staffel_pause_monate })}</p>
          <ul class="liste">
            {#each k.titel as x (schluessel(x))}
              <li>
                <img src="/api/image/{x.bild_id ?? x.id}" alt="" loading="lazy" width="40" height="60" />
                <div class="text">
                  <span class="name">{x.name}</span>
                  <span class="fakten">{fakten(x)}</span>
                </div>
                <div class="knoepfe">
                  {#if x.verwaltung_link}
                    {@const dienst = x.media_type === 'movie' ? 'Radarr' : 'Sonarr'}
                    <a class="mini" href={x.verwaltung_link} target="_blank" rel="noopener noreferrer"
                       aria-label={t(`aufraeumen.in${dienst}Lang`, { name: anzeige(x) })}>{t(`aufraeumen.in${dienst}`)}</a>
                  {/if}
                  <a class="mini" href={x.link} target="_blank" rel="noopener noreferrer"
                     aria-label={t('aufraeumen.inJellyfinLang', { name: anzeige(x) })}>{t('aufraeumen.inJellyfin')}</a>
                  <button class="mini" onclick={() => behalten(x)} disabled={laeuft[x.id]}
                          aria-label={t('aufraeumen.behaltenLang', { name: anzeige(x) })}>{t('aufraeumen.behalten')}</button>
                </div>
              </li>
            {/each}
          </ul>
        </section>
      {/if}
    {/each}

    {#if daten.behalten.length}
      <section class="kategorie" aria-labelledby="kat-behalten">
        <h3 id="kat-behalten">{t('aufraeumen.behaltenTitel')} <span class="zahl">{daten.behalten.length}</span></h3>
        <p class="klein">{t('aufraeumen.behaltenText')}</p>
        <ul class="liste">
          {#each daten.behalten as x (schluessel(x))}
            <li>
              <div class="text">
                <span class="name">{x.name}</span>
                <span class="fakten">{fakten(x)}</span>
              </div>
              <div class="knoepfe">
                <button class="mini" onclick={() => wiederAufnehmen(x)} disabled={laeuft[x.id]}
                        aria-label={t('aufraeumen.wiederLang', { name: anzeige(x) })}>{t('aufraeumen.wieder')}</button>
              </div>
            </li>
          {/each}
        </ul>
      </section>
    {/if}
  {/if}
</div>

<style>
  .admin { padding: 24px 28px; max-width: 1000px; color: var(--text); font-family: var(--font-ui); }
  h2 { margin: 0 0 12px; font-family: var(--font-display); font-weight: 600; letter-spacing: 0.02em; }
  h3 { margin: 0 0 4px; font-size: 16px; font-weight: 600; }
  .zahl { font-weight: 400; color: var(--text-dim); font-size: 13px; margin-left: 6px; }
  p { margin: 0 0 10px; line-height: 1.55; color: var(--text-muted); font-size: 14px; }
  .klein { font-size: 12px; color: var(--text-dim); }
  .klein a { color: var(--accent); }
  .leise { color: var(--text-dim); }
  .fehler { color: var(--danger); }
  .einleitung {
    background: var(--layer-1); border: 1px solid var(--border);
    border-radius: var(--r-lg); padding: 20px 24px; margin-bottom: 16px;
  }
  .kriterien { margin: 0 0 10px; padding-left: 1.2em; color: var(--text-muted); font-size: 14px; line-height: 1.6; }
  .hinweis {
    padding: 12px 16px; background: var(--gold-wash); border-radius: var(--r-md);
    color: var(--text-muted);
  }
  .meldung { min-height: 1.2em; font-size: 13px; color: var(--gold-bright); margin: 0 0 8px; }
  .kategorie { margin: 24px 0; }
  .liste { list-style: none; margin: 10px 0 0; padding: 0; border-top: 1px solid var(--border); }
  .liste li {
    display: flex; align-items: center; gap: 12px;
    padding: 8px 0; border-bottom: 1px solid var(--border);
  }
  .liste img {
    width: 40px; height: 60px; object-fit: cover; border-radius: var(--r-sm);
    background: var(--layer-2); flex: none;
  }
  .text { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  .name { font-size: 14px; color: var(--text); overflow-wrap: anywhere; }
  .fakten { font-size: 12px; color: var(--text-dim); }
  .knoepfe { display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; flex: none; }
  .mini {
    display: inline-flex; align-items: center; min-height: 36px;
    background: transparent; border: 1px solid var(--border-strong);
    color: var(--text-muted); padding: 0 12px;
    border-radius: var(--r-sm); font-size: 12px; text-decoration: none;
    font-family: var(--font-ui); cursor: pointer; white-space: nowrap;
  }
  .mini:hover:not(:disabled) { border-color: var(--accent); color: var(--accent); }
  .mini:disabled { opacity: 0.5; cursor: wait; }

  @media (max-width: 820px) {
    .admin { padding: 16px 14px; }
    .einleitung { padding: 16px; }
    .liste li { flex-wrap: wrap; }
    .knoepfe { flex: 1 1 100%; box-sizing: border-box; justify-content: flex-start; padding-left: 52px; }
  }
</style>
