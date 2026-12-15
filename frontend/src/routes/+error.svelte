<script>
  import { page } from '$app/stores';
  import { t } from '$lib/i18n.svelte.js';
  import NichtGefunden from '$lib/components/NichtGefunden.svelte';
</script>

<svelte:head><title>{t('layout.fehlerSeitentitel')}</title></svelte:head>

<div id="inhalt">
  {#if $page.status === 404}
    <NichtGefunden />
  {:else}
    <NichtGefunden
      titel={t('layout.schiefgelaufen')}
      text={`${$page.error?.message ?? t('layout.unbekannterFehler')} ${t('layout.fehlerCode', { status: $page.status })}`}
    />
  {/if}
</div>
