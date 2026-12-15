<script>
  /* Einmaliger Hinweis auf "Gemeinsam schauen" mit der Frage, ob man
     mitmachen will. Das Layout zeigt ihn nur, solange sich die Person noch
     nicht entschieden hat (user.gemeinsamGefragt) und es andere Konten gibt.

     Ja und Nein werden im Backend gespeichert (/together/freigabe setzt
     gemeinsam_gefragt) und gelten damit auf jedem Geraet. Escape, ein Klick
     daneben oder "Mehr erfahren" sind keine Entscheidung: dann ruht der
     Hinweis nur fuer diesen Tab und kommt beim naechsten Besuch wieder.

     Das Fenster selbst ist Fenster.svelte (natives <dialog>). */
  import { onMount } from 'svelte';
  import { goto } from '$app/navigation';
  import Fenster from '$lib/components/Fenster.svelte';
  import { user } from '$lib/auth.svelte.js';
  import { api } from '$lib/api.js';
  import { t } from '$lib/i18n.svelte.js';

  const SPAETER = 'cinematekai_gemeinsam_spaeter';

  let offen = $state(false);
  let stufe = $state(/** @type {'frage'|'danke'} */('frage'));
  let laeuft = $state(false);
  let fehler = $state('');

  function spaeterGemerkt() {
    try { return sessionStorage.getItem(SPAETER) === '1'; } catch { return false; }
  }
  function spaeterMerken() {
    try { sessionStorage.setItem(SPAETER, '1'); } catch { /* ohne Speicher */ }
  }

  onMount(() => {
    // Erst die Seite, dann der Hinweis — sonst springt er beim Laden ins Bild.
    const zeit = setTimeout(() => {
      if (!spaeterGemerkt()) offen = true;
    }, 700);
    return () => clearTimeout(zeit);
  });

  /* Bei jedem Schliessen (Knopf, Escape, Rand). Nach dem Dank ist die
     Entscheidung gefallen; erst dann verschwindet die Komponente ganz. */
  function abschliessen() {
    if (stufe === 'danke') user.gemeinsamGefragt = true;
    else if (!user.gemeinsamGefragt) spaeterMerken();
  }

  function schliessen() {
    offen = false;
    abschliessen();
  }

  async function entscheiden(an) {
    laeuft = true; fehler = '';
    const r = await api('/api/together/freigabe', { method: 'PUT', body: { an } });
    laeuft = false;
    if (!r.ok) { fehler = t('gemeinsam.hinweisFehler'); return; }
    user.gemeinsam = an;
    if (an) {
      stufe = 'danke';
    } else {
      user.gemeinsamGefragt = true;
      schliessen();
    }
  }

  function zurSeite() {
    schliessen();
    goto('/together');
  }
</script>

<Fenster bind:offen id="gemeinsam-hinweis" onschliessen={abschliessen}
         marke={stufe === 'frage' ? t('gemeinsam.hinweisMarke') : ''}
         titel={stufe === 'frage' ? t('gemeinsam.hinweisTitel') : t('gemeinsam.hinweisDankeTitel')}>
  {#if stufe === 'frage'}
    <p>{t('gemeinsam.hinweisText')}</p>
    <p class="leise">{t('gemeinsam.hinweisPrivat')}</p>
    <p class="frage">{t('gemeinsam.hinweisFrage')}</p>
  {:else}
    <p>{t('gemeinsam.hinweisDankeText')}</p>
  {/if}
  {#snippet knoepfe()}
    {#if stufe === 'frage'}
      <button class="haupt" onclick={() => entscheiden(true)} disabled={laeuft}>{t('gemeinsam.hinweisJa')}</button>
      <button class="neben" onclick={() => entscheiden(false)} disabled={laeuft}>{t('gemeinsam.hinweisNein')}</button>
      <button class="link" onclick={zurSeite} disabled={laeuft}>{t('gemeinsam.hinweisMehr')}</button>
    {:else}
      <button class="haupt" onclick={zurSeite}>{t('gemeinsam.hinweisAusprobieren')}</button>
      <button class="neben" onclick={schliessen}>{t('gemeinsam.schliessen')}</button>
    {/if}
  {/snippet}
  {#snippet fuss()}
    {#if stufe === 'frage'}
      {#if fehler}<p class="fehler" role="alert">{fehler}</p>{/if}
      <p class="klein">{t('gemeinsam.hinweisAenderbar')}</p>
    {/if}
  {/snippet}
</Fenster>
