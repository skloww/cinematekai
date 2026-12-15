<script>
  /* Gemeinsam schauen: Vorschlaege fuer mehrere Personen (backend/gemeinsam.py).
     Aufbau wie /discover — Kopf, Abschnitte, Kartengitter mit PosterCard und
     der Begruendung darunter. Zusaetzlich steht unter jeder Karte, wie gut der
     Titel zu jeder einzelnen Person passt: das ist hier die eigentliche
     Auskunft, die gemeinsame Zahl auf der Karte ist nur der Durchschnitt. */
  import { onMount, tick } from 'svelte';
  import PosterCard from '$lib/components/PosterCard.svelte';
  import Fenster from '$lib/components/Fenster.svelte';
  import Runde from '$lib/components/Runde.svelte';
  import { page } from '$app/stores';
  import { api } from '$lib/api.js';
  import { user } from '$lib/auth.svelte.js';
  import { auswahlLaden, auswahlSpeichern, statusLaden } from '$lib/gemeinsam.js';
  import { t, genre } from '$lib/i18n.svelte.js';
  import { stufe } from '$lib/stufen.js';

  let status = $state(/** @type {{freigegeben:boolean, personen:{id:number,name:string}[], max_mitschauende:number}|null} */(null));
  let laedtStatus = $state(true);
  let mit = $state(/** @type {number[]} */([]));
  let lust = $state('');
  let typ = $state('movie');
  let ergebnis = $state(null);
  // Fuer wen die angezeigten Vorschlaege berechnet wurden. "Warum?" und
  // "Gemeinsam gesehen" gehen an diese Gruppe, nicht an eine inzwischen
  // geaenderte Auswahl.
  let ergebnisMit = $state(/** @type {number[]} */([]));
  let laedt = $state(false);
  let fehler = $state('');
  let schaltet = $state(false);
  // KI-Begruendungen je Titel-ID; ki: null = nicht gefragt, 'laeuft', 'fertig', 'keine'
  let kiSaetze = $state(/** @type {Record<string,string>} */({}));
  let ki = $state(/** @type {null|'laeuft'|'fertig'|'keine'} */(null));
  let frageAussteigen = $state(false);
  // "Gemeinsam gesehen": Titel-ID -> 'laeuft' | 'markiert'
  let gesehen = $state(/** @type {Record<string,string>} */({}));

  // --- Wisch- und Veto-Runden (backend/runden.py) ----------------------
  const LISTE_MS = 6000;
  let runden = $state(/** @type {any[]} */([]));
  let aktiveRunde = $state(/** @type {number|null} */(null));
  let startet = $state(/** @type {null|'wischen'|'veto'} */(null));
  let rundeFehler = $state('');
  let rundeBereich = $state(/** @type {HTMLElement|null} */(null));

  async function rundenLaden() {
    const r = await api('/api/together/runden');
    if (r.ok) runden = r.daten?.runden ?? [];
  }

  // "Listen in Jellyfin" (Mein Konto) an? Dann gibt es unter den
  // Vorschlaegen den Knopf "In Jellyfin speichern".
  let listenAn = $state(false);
  let jfListe = $state(/** @type {null|'laeuft'|{ok:boolean, text:string}} */(null));

  async function inJellyfin() {
    if (!ergebnis?.results?.length || jfListe === 'laeuft') return;
    const filme = ergebnis.results.filter((x) => x.media_type !== 'series');
    jfListe = 'laeuft';
    const r = await api('/api/konto/jellyfin-listen/gemeinsam', {
      method: 'POST', body: { ids: filme.map((x) => x.movie_id) },
    });
    if (!r.ok) {
      jfListe = { ok: false, text: r.status === 0 ? t('gemeinsam.keineVerbindung') : r.fehler };
      if (r.status === 409) listenAn = false;
      return;
    }
    const ohneSerien = filme.length < ergebnis.results.length ? ' ' + t('gemeinsam.inJellyfinOhneSerien') : '';
    jfListe = { ok: true, text: t('gemeinsam.inJellyfinOk', { name: r.daten.name, n: r.daten.anzahl }) + ohneSerien };
  }

  onMount(async () => {
    api('/api/konto').then((r) => { if (r.ok) listenAn = !!r.daten?.einstellungen?.jellyfin_listen; });
    status = await statusLaden();
    laedtStatus = false;
    if (status?.freigegeben) {
      const erlaubt = new Set(status.personen.map((p) => p.id));
      mit = auswahlLaden().filter((id) => erlaubt.has(id));
      const aus = Number($page.url.searchParams.get('runde'));
      if (Number.isInteger(aus) && aus > 0) aktiveRunde = aus;
      await rundenLaden();
    }
  });

  // Einladungen und Ergebnisse der anderen: regelmaessig nachsehen, nur im
  // sichtbaren Tab und nur, solange man mitmacht.
  $effect(() => {
    if (!status?.freigegeben) return;
    const uhr = setInterval(() => {
      if (document.visibilityState === 'visible') rundenLaden();
    }, LISTE_MS);
    return () => clearInterval(uhr);
  });

  async function rundeStarten(art) {
    if (!mit.length || startet) return;
    startet = art; rundeFehler = '';
    const r = await api('/api/together/runde', {
      method: 'POST', body: { mit, art, q: lust.trim() || null, media_type: typ },
    });
    startet = null;
    if (!r.ok) {
      rundeFehler = r.status === 0 ? t('gemeinsam.keineVerbindung') : r.fehler;
      if (r.status === 400 || r.status === 403) status = (await statusLaden()) ?? status;
      return;
    }
    await rundeOeffnen(r.daten.id);
    rundenLaden();
  }

  async function rundeOeffnen(rid) {
    aktiveRunde = null;
    await tick();
    aktiveRunde = rid;
    await tick();
    rundeBereich?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function rundeSchliessen() {
    aktiveRunde = null;
    if ($page.url.searchParams.has('runde')) history.replaceState(history.state, '', '/together');
    rundenLaden();
  }

  // Stand der offenen Runde in die Liste uebernehmen (ohne auf die Liste zu warten).
  function rundeStand(x) {
    if (!x) return;
    runden = runden.map((v) => (v.id === x.id ? { ...v, status: x.status, ich_fertig: x.ich_fertig,
                                                    ergebnis: x.ergebnis } : v));
  }

  let andereRunden = $derived(runden.filter((x) => x.id !== aktiveRunde));
  const rundenArt = (x) => t(x.art === 'veto' ? 'gemeinsam.rundeArtVeto' : 'gemeinsam.rundeArtWischen');
  const rundenNamen = (x) => x.personen.filter((p) => !p.ich).map((p) => p.name).join(', ');

  async function freigabe(an) {
    frageAussteigen = false;
    schaltet = true; fehler = '';
    const r = await api('/api/together/freigabe', { method: 'PUT', body: { an } });
    schaltet = false;
    if (!r.ok) { fehler = r.fehler; return; }
    status = r.daten;
    // Entschieden: der Hinweis im Layout fragt nicht mehr nach.
    user.gemeinsam = an;
    user.gemeinsamGefragt = true;
    ergebnis = null; kiSaetze = {}; ki = null; gesehen = {};
    if (!an) { mit = []; auswahlSpeichern([]); }
  }

  function umschalten(id) {
    if (mit.includes(id)) mit = mit.filter((x) => x !== id);
    else if (mit.length < (status?.max_mitschauende ?? 5)) mit = [...mit, id];
    auswahlSpeichern(mit);
  }

  /* ``fuer``: "Heute ist X dran" - die Vorschlaege zuerst nach dieser
     Person sortiert (backend: gemeinsam.vorschlaege, runden.wer_ist_dran). */
  async function holen(fuer = null) {
    if (!mit.length || laedt) return;
    laedt = true; fehler = ''; ergebnis = null; kiSaetze = {}; ki = null; gesehen = {}; jfListe = null;
    const gruppe = [...mit];
    const q = new URLSearchParams();
    for (const id of mit) q.append('mit', String(id));
    if (lust.trim()) q.set('q', lust.trim());
    q.set('media_type', typ);
    if (fuer != null) q.set('fuer', String(fuer));
    const r = await api(`/api/together/recommendations?${q}`);
    laedt = false;
    if (!r.ok) {
      fehler = r.status === 0 ? t('gemeinsam.keineVerbindung')
        : r.status === 401 ? t('gemeinsam.sitzungAbgelaufen')
        : r.status >= 500 ? t('gemeinsam.dienstAntwortetNicht')
        : r.fehler;
      // Hat jemand inzwischen abgeschaltet, stimmt die Liste nicht mehr.
      if (r.status === 400 || r.status === 403) status = (await statusLaden()) ?? status;
      return;
    }
    ergebnisMit = gruppe;
    ergebnis = r.daten;
  }

  async function warum() {
    if (!ergebnis?.results?.length || ki === 'laeuft') return;
    ki = 'laeuft';
    const r = await api('/api/together/explain', {
      method: 'POST',
      body: { mit: ergebnisMit, ids: ergebnis.results.map((x) => x.movie_id) },
    });
    if (r.ok && r.daten?.ki && Object.keys(r.daten.begruendungen || {}).length) {
      kiSaetze = r.daten.begruendungen;
      ki = 'fertig';
    } else {
      ki = 'keine';
    }
  }

  /* Als gemeinsam gesehen markieren: bei mir sofort, an die anderen je
     nach deren Einstellung (backend/gemeinsam_gesehen.py). Die Rueckmeldung
     ist absichtlich immer dieselbe - wer was eingestellt hat, erfaehrt
     niemand. Zwoelf Sekunden Rueckgaengig, angehalten solange Maus oder
     Fokus auf dem Hinweis liegen (wie auf der Startseite). */
  async function alsGesehen(r, ev) {
    if (gesehen[r.movie_id]) return;
    // Per Tastatur ausgeloest: danach den Fokus auf "Rueckgaengig" setzen -
    // der Knopf selbst verschwindet, und der Fokus fiele sonst ins Leere.
    const tastatur = !!ev?.currentTarget?.matches?.(':focus-visible');
    gesehen[r.movie_id] = 'laeuft';
    const antwort = await api('/api/together/gesehen', {
      method: 'POST', body: { mit: ergebnisMit, movie_id: r.movie_id },
    });
    if (!antwort.ok) {
      delete gesehen[r.movie_id];
      zeigeHinweis(antwort.status === 0 ? t('gemeinsam.keineVerbindung') : antwort.fehler);
      return;
    }
    gesehen[r.movie_id] = 'markiert';
    const aktion = antwort.daten.aktion;
    const text = antwort.daten.ich === 'schon_gesehen'
      ? t('gemeinsam.gesehenSchonBeiDir', { name: r.name })
      : t('gemeinsam.gesehenMarkiert', { name: r.name });
    zeigeHinweis(text, () => gesehenZurueck(r, aktion));
    if (tastatur) { await tick(); zurueckKnopf?.focus(); }
  }

  async function gesehenZurueck(r, aktion) {
    zurueckLaeuft = true;
    const antwort = await api('/api/together/gesehen/zurueck', { method: 'POST', body: { aktion } });
    zurueckLaeuft = false;
    if (!antwort.ok) { zeigeHinweis(antwort.fehler); return; }
    delete gesehen[r.movie_id];
    zeigeHinweis(t('gemeinsam.gesehenZurueck', { name: r.name }));
  }

  // --- Rueckmeldung mit Rueckgaengig (Muster der Startseite) -------------
  const HINWEIS_MS = 12000;
  let hinweis = $state(/** @type {{text:string, zurueck:Function|null}|null} */(null));
  let zurueckLaeuft = $state(false);
  let zurueckKnopf = $state(/** @type {HTMLButtonElement|null} */(null));
  let hinweisUhr = null;
  let hinweisRest = 0;
  let hinweisSeit = 0;
  let mausDrauf = false;
  let fokusDrin = false;

  function zeigeHinweis(text, zurueck = null) {
    hinweis = { text, zurueck };
    clearTimeout(hinweisUhr);
    hinweisRest = HINWEIS_MS;
    if (!zurueck) fokusDrin = false;
    if (!mausDrauf && !fokusDrin) uhrLaeuft();
  }
  function uhrLaeuft() {
    clearTimeout(hinweisUhr);
    hinweisSeit = Date.now();
    hinweisUhr = setTimeout(() => { hinweis = null; mausDrauf = false; fokusDrin = false; }, hinweisRest);
  }
  function hinweisHalten(art, an) {
    const vorher = mausDrauf || fokusDrin;
    if (art === 'maus') mausDrauf = an; else fokusDrin = an;
    const jetzt = mausDrauf || fokusDrin;
    if (!hinweis || vorher === jetzt) return;
    if (jetzt) {
      clearTimeout(hinweisUhr);
      hinweisRest = Math.max(0, hinweisRest - (Date.now() - hinweisSeit));
    } else {
      uhrLaeuft();
    }
  }
  $effect(() => () => clearTimeout(hinweisUhr));

  const fakten = (r) => [
    r.year,
    // Bei Serien ist runtime_min die mittlere Folgenlaenge.
    r.runtime_min ? (r.media_type === 'series' ? t('serie.minProFolge', { n: r.runtime_min })
                                               : `${r.runtime_min} min`) : null,
    (r.genres ?? []).slice(0, 2).map(genre).join(', '),
  ].filter(Boolean).join(' · ');

  /* "du" kommt vom Backend klein (es steht auch mitten im Satz); als
     Beschriftung unter der Karte steht es gross. */
  const anzeigeName = (p) => (p.ich ? t('gemeinsam.du') : p.name);
</script>

<svelte:head><title>{t('gemeinsam.seitentitel')}</title></svelte:head>

<main id="inhalt">
  <div class="kopf">
    <h1>{t('gemeinsam.titel')}</h1>
    <span class="zahl">{t('gemeinsam.unterzeile')}</span>
  </div>

  {#if laedtStatus}
    <div class="laedt"><div class="spinner" aria-hidden="true"></div></div>
  {:else if !status}
    <p class="fehler-text">{t('gemeinsam.dienstAntwortetNicht')}</p>
  {:else if !status.freigegeben}
    <section class="einladung">
      <h2>{t('gemeinsam.einladungTitel')}</h2>
      <p>{t('gemeinsam.einladungText')}</p>
      <div class="spalten">
        <div>
          <h3>{t('gemeinsam.sehenTitel')}</h3>
          <ul>
            <li>{t('gemeinsam.sehen1')}</li>
            <li>{t('gemeinsam.sehen2')}</li>
            <li>{t('gemeinsam.sehen3')}</li>
            <li>{t('gemeinsam.sehen4')}</li>
          </ul>
        </div>
        <div>
          <h3>{t('gemeinsam.nichtTitel')}</h3>
          <ul>
            <li>{t('gemeinsam.nicht1')}</li>
            <li>{t('gemeinsam.nicht2')}</li>
          </ul>
        </div>
      </div>
      <p class="klein">{t('gemeinsam.kiHinweis')}</p>
      <button class="haupt" onclick={() => freigabe(true)} disabled={schaltet}>{t('gemeinsam.mitmachen')}</button>
      {#if fehler}<p class="fehler-text">{fehler}</p>{/if}
    </section>
  {:else}
    <section class="abschnitt-block">
      <h2 class="abschnitt">{t('gemeinsam.werTitel')}</h2>
      {#if !status.personen.length}
        <p class="hinweis">{t('gemeinsam.niemand')}</p>
      {:else}
        <div class="personen">
          {#each status.personen as p (p.id)}
            <button class="person" class:an={mit.includes(p.id)} aria-pressed={mit.includes(p.id)}
                    onclick={() => umschalten(p.id)}>
              {#if mit.includes(p.id)}<span aria-hidden="true">✓</span>{/if}{p.name}
            </button>
          {/each}
        </div>
        {#if mit.length >= status.max_mitschauende}
          <p class="klein">{t('gemeinsam.hoechstens', { n: status.max_mitschauende })}</p>
        {/if}
      {/if}
    </section>

    {#if status.personen.length}
      <section class="abschnitt-block">
        <h2 class="abschnitt">{t('gemeinsam.lustTitel')}</h2>
        <form class="suche" onsubmit={(e) => { e.preventDefault(); holen(); }}>
          <input type="text" bind:value={lust} maxlength="300"
                 placeholder={t('gemeinsam.lustPlatzhalter')} aria-label={t('gemeinsam.lustTitel')} />
          <div class="typ" role="radiogroup" aria-label={t('gemeinsam.typBeschriftung')}>
            {#each [['movie', 'typFilm'], ['series', 'typSerie'], ['any', 'typBeides']] as [wert, key]}
              <button type="button" role="radio" aria-checked={typ === wert} class:an={typ === wert}
                      onclick={() => (typ = wert)}>{t(`gemeinsam.${key}`)}</button>
            {/each}
          </div>
          <button class="haupt" type="submit" disabled={!mit.length || laedt}
                  aria-describedby={mit.length ? undefined : 'erst-auswaehlen'}>{t('gemeinsam.holen')}</button>
        </form>
        {#if !mit.length}
          <!-- Sonst war der Knopf grau, ohne dass man erfuhr, warum. -->
          <p class="klein" id="erst-auswaehlen">{t('gemeinsam.erstAuswaehlen')}</p>
        {/if}
      </section>

      <section class="abschnitt-block">
        <h2 class="abschnitt">{t('gemeinsam.rundeTitel')}</h2>
        <p class="klein oben">{t('gemeinsam.rundeErklaerung')}</p>
        <div class="runden-start">
          <div class="start-karte">
            <button class="neben" onclick={() => rundeStarten('wischen')} disabled={!mit.length || !!startet}
                    aria-describedby="wischen-text">{t('gemeinsam.rundeWischen')}</button>
            <p class="klein" id="wischen-text">{t('gemeinsam.rundeWischenText')}</p>
          </div>
          <div class="start-karte">
            <button class="neben" onclick={() => rundeStarten('veto')} disabled={!mit.length || !!startet}
                    aria-describedby="veto-text">{t('gemeinsam.rundeVeto')}</button>
            <p class="klein" id="veto-text">{t('gemeinsam.rundeVetoText')}</p>
          </div>
        </div>
        {#if startet}<p class="ki-laeuft"><span class="spinner klein-spinner" aria-hidden="true"></span>{t('gemeinsam.rundeStartet')}</p>{/if}
        {#if rundeFehler}<p class="fehler-text" role="alert">{rundeFehler}</p>{/if}
        {#if andereRunden.length}
          <ul class="runden-liste" aria-label={t('gemeinsam.rundeOffenTitel')}>
            {#each andereRunden as x (x.id)}
              <li>
                <span>
                  <strong>{rundenArt(x)}</strong>{#if rundenNamen(x)}{' '}{t('gemeinsam.rundeMit', { namen: rundenNamen(x) })}{/if}
                  <span class="leise">· {x.status === 'fertig' ? t('gemeinsam.rundeErgebnisDa')
                    : x.ich_fertig ? t('gemeinsam.rundeDuFertig')
                    : x.ich_starte ? t('gemeinsam.rundeVonDir') : x.von ? t('gemeinsam.rundeVon', { name: x.von.name }) : ''}</span>
                </span>
                <button class="mini" onclick={() => rundeOeffnen(x.id)}>{t('gemeinsam.rundeOeffnen')}</button>
              </li>
            {/each}
          </ul>
        {/if}
      </section>
    {/if}

    <div bind:this={rundeBereich} class="runde-anker">
      {#if aktiveRunde}
        {#key aktiveRunde}
          <Runde id={aktiveRunde} onschliessen={rundeSchliessen} onstand={rundeStand} />
        {/key}
      {/if}
    </div>

    {#if fehler}<p class="fehler-text">{fehler}</p>{/if}

    {#if laedt}
      <div class="laedt">
        <div class="spinner" aria-hidden="true"></div>
        <p>{t('gemeinsam.sucht')}</p>
      </div>
    {:else if ergebnis}
      <section class="treffer" aria-live="polite">
        <h2 class="abschnitt">{t('gemeinsam.ergebnisTitel')}</h2>
        {#each ergebnis.hinweise as h}
          <p class="hinweis">{h}</p>
        {/each}
        {#if ergebnis.fuer}
          <p class="dran-zurueck"><button class="neben" onclick={() => holen()}>{t('gemeinsam.dranZurueck')}</button></p>
        {:else if ergebnis.dran}
          <!-- Geschmaecker weit auseinander: wer kam zuletzt am seltensten zum Zug? -->
          <div class="dran">
            <strong>{ergebnis.dran.ich ? t('gemeinsam.dranIch') : t('gemeinsam.dranName', { name: ergebnis.dran.name })}</strong>
            <p>{ergebnis.dran.ich ? t('gemeinsam.dranTextIch', { n: ergebnis.dran.abende })
                                  : t('gemeinsam.dranText', { name: ergebnis.dran.name, n: ergebnis.dran.abende })}</p>
            <button class="haupt" onclick={() => holen(ergebnis.dran.id)}>
              {ergebnis.dran.ich ? t('gemeinsam.dranKnopfIch') : t('gemeinsam.dranKnopf', { name: ergebnis.dran.name })}</button>
          </div>
        {/if}
        {#if ergebnis.results.length}
          <!-- Mit Stimmung zaehlt zuerst, wie gut ein Titel zu ihr passt; die
               Prozente sind die Passung zur Gruppe. Ohne diesen Satz und das
               Schild wirkte die Reihenfolge (z. B. 71, 84, 76) im Test
               zufaellig. -->
          {#if ergebnis.stimmung}
            <p class="sortierung">{t('gemeinsam.sortiertStimmung', { stimmung: ergebnis.stimmung })}</p>
          {/if}
          <div class="gitter">
            {#each ergebnis.results as r (r.movie_id)}
              <article class="vorschlag">
                <PosterCard
                  id={r.movie_id}
                  name={r.name}
                  href={r.media_type === 'series' ? `/series/${r.movie_id}` : `/movie/${r.movie_id}`}
                  facts={fakten(r)}
                  badge={[r.media_type === 'series' ? t('gemeinsam.serie') : null,
                          ergebnis.stimmung && typeof r.relevanz === 'number'
                            ? t(`filme.treffer${stufe(r.relevanz)}`) : null]
                         .filter(Boolean).join(' · ') || null}
                  score={r.gemeinsam}
                />
                <p class="je-person">
                  {#each r.personen as p, i}
                    {#if i}<span class="trenner" aria-hidden="true">{' · '}</span>{/if}<span class:ich={p.ich}>{p.prozent == null
                      ? t('gemeinsam.personOhne', { name: anzeigeName(p) })
                      : t('gemeinsam.personProzent', { name: anzeigeName(p), prozent: p.prozent })}</span>
                  {/each}
                </p>
                {#if kiSaetze[r.movie_id]}
                  <p class="grund"><span class="marke">{t('gemeinsam.kiMarke')}</span> {kiSaetze[r.movie_id]}</p>
                {:else if r.match_reason}
                  <p class="grund">{r.match_reason}</p>
                {/if}
                {@render gesehenKnopf(r)}
              </article>
            {/each}
          </div>
          <div class="aktionen">
            {#if ki === 'laeuft'}
              <p class="ki-laeuft"><span class="spinner klein-spinner" aria-hidden="true"></span>{t('gemeinsam.kiDenkt')}</p>
            {:else if ki === 'keine'}
              <p class="klein">{t('gemeinsam.kiKeine')}</p>
            {:else if ki !== 'fertig'}
              <button class="neben" onclick={warum}>{t('gemeinsam.warum')}</button>
            {/if}
            {#if listenAn && ergebnis.results.some((x) => x.media_type !== 'series')}
              <button class="neben" onclick={inJellyfin} disabled={jfListe === 'laeuft'}
                      title={t('gemeinsam.inJellyfinLang')}>
                {jfListe === 'laeuft' ? t('gemeinsam.inJellyfinLaeuft') : t('gemeinsam.inJellyfin')}</button>
            {/if}
            <p class="jf-meldung" class:schlecht={jfListe && jfListe !== 'laeuft' && !jfListe.ok} role="status">{jfListe && jfListe !== 'laeuft' ? jfListe.text : ''}</p>
          </div>
        {:else if !ergebnis.hinweise.length}
          <p class="leer">{t('gemeinsam.leer')}</p>
        {/if}
      </section>
      {#if ergebnis.lieblinge?.length}
        <section class="treffer lieblinge" aria-labelledby="lieblinge-titel">
          <h2 class="abschnitt" id="lieblinge-titel">{t('gemeinsam.lieblingeTitel')}</h2>
          <div class="gitter">
            {#each ergebnis.lieblinge as r (r.movie_id)}
              <article class="vorschlag">
                <p class="von">{r.von.ich
                  ? t(r.media_type === 'series' ? 'gemeinsam.deineLieblingsserie' : 'gemeinsam.deinLieblingsfilm')
                  : t(r.media_type === 'series' ? 'gemeinsam.lieblingsserieVon' : 'gemeinsam.lieblingsfilmVon', { name: r.von.name })}</p>
                <PosterCard
                  id={r.movie_id}
                  name={r.name}
                  href={r.media_type === 'series' ? `/series/${r.movie_id}` : `/movie/${r.movie_id}`}
                  facts={fakten(r)}
                  badge={r.media_type === 'series' ? t('gemeinsam.serie') : null}
                  score={r.gemeinsam}
                />
                <p class="je-person">
                  {#each r.personen as p, i}
                    {#if i}<span class="trenner" aria-hidden="true">{' · '}</span>{/if}<span class:ich={p.ich}>{p.prozent == null
                      ? t('gemeinsam.personOhne', { name: anzeigeName(p) })
                      : t('gemeinsam.personProzent', { name: anzeigeName(p), prozent: p.prozent })}</span>
                  {/each}
                </p>
                {@render gesehenKnopf(r)}
              </article>
            {/each}
          </div>
          <p class="klein">{t('gemeinsam.lieblingeHinweis')}</p>
        </section>
      {/if}
    {/if}

    <footer class="fuss">
      <span>{t('gemeinsam.machtMit')}</span>
      <a class="link" href="/konto">{t('gemeinsam.einstellungen')}</a>
      <button class="link" onclick={() => (frageAussteigen = true)} disabled={schaltet}>{t('gemeinsam.aussteigen')}</button>
    </footer>
  {/if}
</main>

{#snippet gesehenKnopf(r)}
  <!-- Nur Filme: eine Serie als gesehen zu markieren, markierte in
       Jellyfin jede Folge. -->
  {#if r.media_type === 'movie'}
    {#if gesehen[r.movie_id] === 'markiert'}
      <p class="gesehen-ok">✓ {t('gemeinsam.gesehenErledigt')}</p>
    {:else}
      <button class="mini" onclick={(ev) => alsGesehen(r, ev)} disabled={gesehen[r.movie_id] === 'laeuft'}
              aria-label={t('gemeinsam.gesehenKnopfLang', { name: r.name })}>{t('gemeinsam.gesehenKnopf')}</button>
    {/if}
  {/if}
{/snippet}

<Fenster bind:offen={frageAussteigen} id="aussteigen-frage" titel={t('gemeinsam.aussteigenTitel')}>
  <p>{t('gemeinsam.aussteigenFrage')}</p>
  {#snippet knoepfe()}
    <button class="haupt" onclick={() => freigabe(false)} disabled={schaltet}>{t('gemeinsam.aussteigen')}</button>
    <button class="neben" onclick={() => (frageAussteigen = false)}>{t('gemeinsam.abbrechen')}</button>
  {/snippet}
</Fenster>

{#if hinweis}
  <!-- Maus oder Fokus auf dem Kasten halten die Uhr an (hinweisHalten). -->
  <div class="rueckmeldung" role="status" aria-live="polite"
       onpointerenter={(e) => { if (e.pointerType === 'mouse') hinweisHalten('maus', true); }}
       onpointerleave={(e) => { if (e.pointerType === 'mouse') hinweisHalten('maus', false); }}
       onfocusin={() => hinweisHalten('fokus', true)}
       onfocusout={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) hinweisHalten('fokus', false); }}>
    <span>{hinweis.text}</span>
    {#if hinweis.zurueck}
      <button class="mini" bind:this={zurueckKnopf} onclick={hinweis.zurueck} disabled={zurueckLaeuft}>{t('gemeinsam.rueckgaengig')}</button>
    {/if}
  </div>
{/if}

<style>
  .sortierung { margin: 0 0 var(--s-4); max-width: var(--lese); font-size: 13px; line-height: 1.5; color: var(--text-dim); }
  main {
    max-width: 900px; margin: 0 auto;
    padding: var(--s-6) var(--s-7) var(--s-9);
    color: var(--text); font-family: var(--font-ui);
  }
  .kopf {
    display: flex; align-items: baseline; gap: var(--s-4);
    flex-wrap: wrap; margin-bottom: var(--s-6);
  }
  .kopf h1 {
    font-family: var(--font-display); font-size: 30px; font-weight: 600;
    margin: 0; letter-spacing: 0.01em;
  }
  .zahl { font-size: 13px; color: var(--text-dim); }

  .einladung {
    background: var(--layer-1); border: 1px solid var(--border);
    border-radius: var(--r-lg); padding: var(--s-6);
  }
  .einladung h2 {
    font-family: var(--font-display); font-size: 26px; font-weight: 600; margin: 0 0 var(--s-3);
  }
  .einladung p { margin: 0 0 var(--s-4); line-height: 1.55; color: var(--text-muted); }
  .spalten {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
    gap: var(--s-5); margin-bottom: var(--s-4);
  }
  .spalten h3 { font-size: 14px; font-weight: 600; margin: 0 0 var(--s-2); color: var(--text); }
  .spalten ul { margin: 0; padding-left: 1.2em; color: var(--text-muted); line-height: 1.55; font-size: 14px; }

  .abschnitt-block { margin-bottom: var(--s-6); }
  .abschnitt {
    font-family: var(--font-ui); font-size: 17px; font-weight: 500;
    letter-spacing: 0.02em; margin: 0 0 var(--s-4);
  }

  .personen { display: flex; flex-wrap: wrap; gap: var(--s-2); }
  .person, .typ button {
    display: inline-flex; align-items: center; gap: var(--s-2);
    min-height: 44px; padding: 0 var(--s-4);
    background: transparent; color: var(--text-muted);
    border: 1px solid var(--border-strong); border-radius: var(--r-full);
    font-family: var(--font-ui); font-size: 14px; cursor: pointer;
    transition: border-color var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease),
                background var(--dur-fast) var(--ease);
  }
  .person:hover, .typ button:hover { border-color: var(--accent); color: var(--accent); }
  .person.an, .typ button.an {
    background: var(--gold-wash); border-color: var(--gold-ring); color: var(--gold-bright);
  }

  .suche { display: flex; flex-wrap: wrap; gap: var(--s-3); align-items: center; }
  .suche input {
    flex: 1 1 260px; min-width: 0; min-height: 44px; box-sizing: border-box;
    background: var(--layer-2); color: var(--text);
    border: 1px solid transparent; border-radius: var(--r-full);
    padding: 0 var(--s-4); font-family: var(--font-ui); font-size: 15px; outline: 0;
  }
  .suche input:focus { border-color: var(--gold-ring); box-shadow: 0 0 0 4px var(--gold-wash); }
  .suche input::placeholder { color: var(--text-dim); }
  .typ { display: flex; gap: var(--s-2); flex-wrap: wrap; }

  .haupt {
    min-height: 44px; padding: 0 var(--s-5);
    background: var(--accent); color: var(--bg); border: 0;
    border-radius: var(--r-full); cursor: pointer;
    font-family: var(--font-ui); font-size: 14px; font-weight: 500;
    transition: background var(--dur-fast) var(--ease);
  }
  .haupt:hover:not(:disabled) { background: var(--gold-bright); }
  .haupt:disabled { opacity: 0.4; cursor: not-allowed; }
  .neben {
    min-height: 44px; padding: 0 var(--s-4);
    background: transparent; color: var(--text-muted);
    border: 1px solid var(--border-strong); border-radius: var(--r-full);
    font-family: var(--font-ui); font-size: 13px; cursor: pointer;
  }
  .neben:hover { border-color: var(--accent); color: var(--accent); }

  .hinweis {
    margin: 0 0 var(--s-4); padding: var(--s-3) var(--s-4);
    background: var(--gold-wash); border-radius: var(--r-md);
    color: var(--text-muted); font-size: 14px; line-height: 1.5;
  }
  .klein { font-size: 12px; color: var(--text-dim); line-height: 1.5; margin: var(--s-2) 0; }
  .fehler-text { color: var(--danger); font-size: 14px; margin: var(--s-3) 0; }

  .laedt { text-align: center; padding: var(--s-8) var(--s-4); }
  .spinner {
    width: 44px; height: 44px; margin: 0 auto;
    border: 2px solid var(--layer-3); border-top-color: var(--accent);
    border-radius: var(--r-full); animation: dreh 0.9s linear infinite;
  }
  .klein-spinner {
    display: inline-block; width: 14px; height: 14px; margin: 0 var(--s-2) 0 0;
    vertical-align: -2px;
  }
  @keyframes dreh { to { transform: rotate(360deg); } }
  .laedt p, .ki-laeuft {
    font-family: var(--font-display); font-style: italic; font-size: 17px;
    color: var(--gold-bright); margin: var(--s-4) 0 0;
  }

  .gitter {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
    gap: var(--s-5);
  }
  .vorschlag { display: flex; flex-direction: column; gap: var(--s-2); min-width: 0; }
  .je-person { margin: 0; font-size: 12px; color: var(--text-dim); line-height: 1.5; }
  .je-person .ich { color: var(--text-muted); }
  .grund {
    margin: 0; font-family: var(--font-display); font-style: italic;
    font-size: 15px; line-height: 1.4; color: var(--gold-bright);
  }
  .marke {
    font-family: var(--font-ui); font-style: normal; font-size: 10px; font-weight: 600;
    letter-spacing: 0.08em; color: var(--accent);
    border: 1px solid var(--gold-ring); border-radius: var(--r-sm); padding: 0 4px;
    vertical-align: 2px;
  }
  .leer { text-align: center; padding: var(--s-6) 0; color: var(--text-dim); font-style: italic; }
  .aktionen { margin-top: var(--s-6); text-align: center; display: flex; flex-wrap: wrap;
              gap: var(--s-3); justify-content: center; align-items: center; }
  .jf-meldung { flex-basis: 100%; margin: 0; font-size: 13px; color: var(--text-muted); }
  .jf-meldung.schlecht { color: var(--danger); }

  .fuss {
    margin-top: var(--s-8); padding-top: var(--s-4); border-top: 1px solid var(--border);
    display: flex; gap: var(--s-3); flex-wrap: wrap; align-items: center;
    font-size: 12px; color: var(--text-dim);
  }
  .link {
    background: none; border: 0; padding: 0; cursor: pointer;
    color: var(--text-muted); text-decoration: underline; font: inherit;
  }
  .link:hover { color: var(--accent); }

  .lieblinge { margin-top: var(--s-7); }

  .oben { margin-top: calc(-1 * var(--s-2)); margin-bottom: var(--s-3); }
  .runden-start {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: var(--s-4);
  }
  .start-karte { display: flex; flex-direction: column; align-items: flex-start; gap: var(--s-1); }
  .start-karte .klein { margin: 0; }
  .runden-liste {
    list-style: none; margin: var(--s-4) 0 0; padding: 0;
    display: flex; flex-direction: column; gap: var(--s-2);
  }
  .runden-liste li {
    display: flex; justify-content: space-between; align-items: center; gap: var(--s-3);
    padding: var(--s-2) var(--s-3); background: var(--layer-1);
    border: 1px solid var(--border); border-radius: var(--r-md); font-size: 14px;
  }
  .runden-liste .leise { color: var(--text-dim); font-size: 12px; }
  .runde-anker { scroll-margin-top: 80px; }
  .dran {
    margin: 0 0 var(--s-4); padding: var(--s-4);
    border: 1px solid var(--gold-ring); border-radius: var(--r-md); background: var(--layer-1);
  }
  .dran strong { font-family: var(--font-display); font-size: 18px; color: var(--gold-bright); }
  .dran p { margin: var(--s-2) 0 var(--s-3); color: var(--text-muted); font-size: 14px; line-height: 1.5; }
  .dran-zurueck { margin: 0 0 var(--s-4); }
  .von {
    margin: 0; font-size: 11px; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase;
    color: var(--accent);
  }
  .mini {
    align-self: flex-start;
    background: transparent; border: 1px solid var(--border-strong);
    color: var(--text-muted); padding: 7px 12px; min-height: 32px;
    border-radius: var(--r-sm); font-size: 12px;
    font-family: var(--font-ui); cursor: pointer; white-space: nowrap;
    transition: border-color var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease);
  }
  .mini:hover:not(:disabled) { border-color: var(--accent); color: var(--accent); }
  .mini:disabled { opacity: 0.5; cursor: wait; }
  .gesehen-ok { margin: 0; font-size: 12px; color: var(--gold-bright); }

  .rueckmeldung {
    position: fixed; z-index: 150; box-sizing: border-box;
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

  @media (max-width: 820px) {
    main { padding: var(--s-4) var(--s-4) var(--s-8); }
    .kopf h1 { font-size: 24px; }
    .einladung { padding: var(--s-4); }
    .gitter { grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: var(--s-4); }
    .grund { font-size: 14px; }
    /* 16px verhindert, dass iOS beim Fokus in das Feld hineinzoomt. */
    .suche input { font-size: 16px; }
    .suche .haupt { flex: 1 1 100%; }
    .rueckmeldung { left: var(--s-4); bottom: var(--s-4); max-width: calc(100vw - 2 * var(--s-4)); }
  }
</style>
