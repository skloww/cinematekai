<script>
  /* "Gemeinsam gesehen": Nachfragen und Hinweise an die angemeldete Person
     (backend/gemeinsam_gesehen.py). Das Layout bindet die Komponente ein,
     sobald /auth/me wartende Eintraege meldet (user.gesehenOffen).

     Eine Nachfrage (Einstellung "jedes Mal fragen"): Ja / Nein / Spaeter.
     Ein Hinweis (Einstellung "ohne Nachfrage"): OK / Rueckgaengig.
     Ein Eintrag nach dem anderen im selben Fenster. "Spaeter", Escape und
     ein Klick daneben verschieben nur fuer diesen Tab (sessionStorage): beim
     naechsten Besuch kommt der Eintrag wieder, bis seine Frist ablaeuft. */
  import { onMount, tick } from 'svelte';
  import Fenster from '$lib/components/Fenster.svelte';
  import { user } from '$lib/auth.svelte.js';
  import { api } from '$lib/api.js';
  import { t, datum } from '$lib/i18n.svelte.js';

  const SPAETER = 'cinematekai_gesehen_spaeter';

  let eintraege = $state(/** @type {any[]} */([]));
  let offen = $state(false);
  let laeuft = $state(false);
  let fehler = $state('');
  // Rueckmeldung nach "Rueckgaengig", wenn es nicht mehr ging
  let notiz = $state('');

  let aktuell = $derived(eintraege[0] ?? null);

  function verschoben() {
    try {
      const roh = JSON.parse(sessionStorage.getItem(SPAETER) || '[]');
      return Array.isArray(roh) ? roh : [];
    } catch {
      return [];
    }
  }
  function verschieben(ids) {
    try {
      sessionStorage.setItem(SPAETER, JSON.stringify([...new Set([...verschoben(), ...ids])]));
    } catch { /* ohne Speicher */ }
  }

  onMount(() => {
    // Nach dem Seitenaufbau, wie der Hinweis auf "Gemeinsam schauen".
    const zeit = setTimeout(laden, 900);
    return () => clearTimeout(zeit);
  });

  async function laden() {
    const r = await api('/api/together/gesehen');
    if (!r.ok) return;
    const weg = verschoben();
    eintraege = (r.daten?.eintraege ?? []).filter((e) => !weg.includes(e.id));
    if (eintraege.length) offen = true;
    else fertig();
  }

  async function fertig() {
    offen = false;
    // Erst das Fenster richtig schliessen (gibt den Fokus an die Seite
    // zurueck), dann nimmt das Layout die Komponente heraus - sonst
    // verschwaende das offene <dialog> samt Fokus einfach aus dem DOM.
    await tick();
    user.gesehenOffen = 0;
  }

  // Mit einer Notiz bleibt das Fenster offen, bis sie gelesen ist (OK).
  function weiter() {
    fehler = '';
    eintraege = eintraege.slice(1);
    if (!eintraege.length && !notiz) fertig();
  }

  async function antworten(antwort) {
    if (!aktuell || laeuft) return;
    laeuft = true; fehler = ''; notiz = '';
    const r = await api('/api/together/gesehen/antwort', {
      method: 'POST', body: { id: aktuell.id, antwort },
    });
    laeuft = false;
    // 404: inzwischen erledigt oder abgelaufen - einfach weiter.
    if (!r.ok && r.status !== 404) { fehler = r.fehler; return; }
    const ergebnis = r.daten?.ergebnis;
    if (ergebnis === 'geaendert') notiz = t('konto.gesehenGeaendert', { name: aktuell.name });
    else if (ergebnis === 'nicht_mehr') notiz = t('konto.gesehenNichtMehr', { name: aktuell.name });
    weiter();
  }

  function spaeter() {
    if (aktuell) verschieben([aktuell.id]);
    weiter();
  }

  // Escape oder Klick daneben: alles, was noch da ist, fuer diesen Tab verschieben.
  function abbrechen() {
    verschieben(eintraege.map((e) => e.id));
    eintraege = [];
    notiz = '';
    user.gesehenOffen = 0;
  }

  const tag = (iso) => datum(iso, { day: 'numeric', month: 'long' });
</script>

<Fenster bind:offen id="gesehen-frage" onschliessen={abbrechen}
         titel={aktuell ? t(aktuell.art === 'frage' ? 'konto.gesehenFrageTitel' : 'konto.gesehenHinweisTitel')
                        : t('konto.gesehenFertigTitel')}>
  {#if notiz}<p class="leise" role="status">{notiz}</p>{/if}
  {#if aktuell}
    <p>{t('konto.gesehenText', { von: aktuell.von, name: aktuell.name, tag: tag(aktuell.gesehen_am) })}</p>
    {#if aktuell.art === 'frage'}
      <p class="frage">{t('konto.gesehenFrage')}</p>
    {:else}
      <p>{t('konto.gesehenUebernommen')}</p>
    {/if}
  {/if}
  {#snippet knoepfe()}
    {#if !aktuell}
      <button class="haupt" onclick={() => { notiz = ''; fertig(); }}>{t('konto.ok')}</button>
    {:else if aktuell.art === 'frage'}
      <button class="haupt" onclick={() => antworten('ja')} disabled={laeuft}>{t('konto.gesehenJa')}</button>
      <button class="neben" onclick={() => antworten('nein')} disabled={laeuft}>{t('konto.gesehenNein')}</button>
      <button class="link" onclick={spaeter} disabled={laeuft}>{t('konto.spaeter')}</button>
    {:else}
      <button class="haupt" onclick={() => antworten('ok')} disabled={laeuft}>{t('konto.ok')}</button>
      <button class="neben" onclick={() => antworten('zurueck')} disabled={laeuft}>{t('konto.rueckgaengig')}</button>
    {/if}
  {/snippet}
  {#snippet fuss()}
    {#if fehler}<p class="fehler" role="alert">{fehler}</p>{/if}
    {#if aktuell}
      <p class="klein">
        {aktuell.art === 'frage' ? t('konto.gesehenPrivat', { von: aktuell.von }) : ''}
        <a href="/konto" onclick={abbrechen}>{t('konto.einstellungAendern')}</a>
      </p>
    {/if}
  {/snippet}
</Fenster>

<style>
  a { color: var(--text-muted); }
  a:hover { color: var(--accent); }
</style>
