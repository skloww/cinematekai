<script>
  /* Hinweis oben auf den Admin-Seiten zu den Trailer-Clips
     (GET /api/admin/trailer/hinweis, backend/trailerclips.py hinweis()):
     yt-dlp fehlt, es gibt eine neue Fassung, oder YouTube sperrt gerade.
     Nur im Modus „Abspielen und anlegen“. YouTube weist veraltete
     yt-dlp-Fassungen ab - im Herbst 2026 kam dadurch monatelang kein neuer
     Clip dazu, ohne dass es jemand bemerkte. */
  import { onMount } from 'svelte';
  import { t, datum } from '$lib/i18n.svelte.js';
  import { trailerHinweis, trailerHinweisLaden } from '$lib/trailerhinweis.svelte.js';

  onMount(trailerHinweisLaden);
  const h = $derived(trailerHinweis.wert);
</script>

{#if h}
  <div class="hinweis" class:ernst={h.art !== 'update'} role="status">
    <p class="kopf">{t(`einstellungen.trHinweisKopf_${h.art}`)}</p>
    <p>
      {#if h.art === 'update'}
        {t('einstellungen.trHinweisUpdate', { version: h.version, neu: h.neueste })}
      {:else if h.art === 'gesperrt'}
        {t('einstellungen.trHinweisGesperrt', { seit: datum(h.seit) })}
        {#if h.update}{' '}{t('einstellungen.trHinweisGesperrtUpdate', { neu: h.neueste })}{/if}
      {:else}
        {t('einstellungen.trHinweisFehlt')}
      {/if}
    </p>
    <p class="wege"><a href="/admin/einstellungen#trailer">{t('einstellungen.trHinweisLink')}</a></p>
  </div>
{/if}

<style>
  .hinweis {
    border: 1px solid var(--border-strong);
    border-left: 4px solid var(--accent);
    background: var(--layer-1);
    border-radius: var(--r-md);
    padding: var(--s-4) var(--s-5);
    margin: 0 0 var(--s-5);
    max-width: var(--kasten);
  }
  .hinweis.ernst { border-color: var(--danger); background: rgba(196, 98, 98, 0.08); }
  p { margin: 0; line-height: 1.5; }
  p + p { margin-top: var(--s-2); }
  .kopf { color: var(--text); font-weight: 600; }
  .wege a { color: var(--accent); }
</style>
