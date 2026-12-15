<script>
  /* Das Fenster zu nachfragen() (lib/rueckfrage.svelte.js). Der Fokus
     startet auf "Abbrechen": die Fragen betreffen Entfernen und lange
     Rechenlaeufe, ein versehentliches Enter soll nichts ausloesen. */
  import Fenster from './Fenster.svelte';
  import { rueckfrage, beantworten } from '$lib/rueckfrage.svelte.js';
  import { t } from '$lib/i18n.svelte.js';
</script>

<Fenster bind:offen={rueckfrage.offen} id="rueckfrage" titel={rueckfrage.titel}
         onschliessen={() => beantworten(false)}>
  <p>{rueckfrage.text}</p>
  {#snippet knoepfe()}
    <button class="haupt" onclick={() => beantworten(true)}>{rueckfrage.ja}</button>
    <!-- svelte-ignore a11y_autofocus -->
    <button class="neben" autofocus onclick={() => beantworten(false)}>{t('allgemein.abbrechen')}</button>
  {/snippet}
</Fenster>
