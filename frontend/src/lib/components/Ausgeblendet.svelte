<script>
  /* "Ausgeblendet bis … – Wieder einblenden" auf den Detailseiten
     (Testbericht). Vorher sah man einem ausgeblendeten Titel nicht an, dass
     er aus allen Vorschlaegen verschwunden war, und zurueckholen ging nur
     direkt nach dem Klick per Rueckgaengig. */
  import { t, datum } from '$lib/i18n.svelte.js';

  let { id, bis, onWieder = null } = $props();

  let laeuft = $state(false);
  let fehler = $state(false);

  async function einblenden() {
    if (laeuft) return;
    laeuft = true; fehler = false;
    try {
      const r = await fetch(`/api/recommendations/dismiss/${id}`, {
        method: 'DELETE', credentials: 'include',
      });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      onWieder?.();
    } catch {
      fehler = true;
    } finally {
      laeuft = false;
    }
  }
</script>

<div class="ausgeblendet" role="status">
  <span>{t('allgemein.ausgeblendetBis', { datum: datum(bis, { year: 'numeric', month: 'long', day: 'numeric' }) })}</span>
  <button onclick={einblenden} disabled={laeuft}>{t('allgemein.wiederEinblenden')}</button>
  {#if fehler}<span class="fehler">{t('allgemein.einblendenFehler')}</span>{/if}
</div>

<style>
  .ausgeblendet {
    display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-3);
    margin: var(--s-3) 0; padding: var(--s-3) var(--s-4);
    background: var(--layer-2); border-left: 2px solid var(--text-dim);
    border-radius: 0 var(--r-sm) var(--r-sm) 0;
    font-size: 14px; color: var(--text-muted);
  }
  button {
    background: transparent; border: 1px solid var(--border-strong);
    color: var(--text); padding: 6px var(--s-4); border-radius: var(--r-full);
    font-family: var(--font-ui); font-size: 13px; cursor: pointer;
    transition: border-color var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease);
  }
  button:hover:not(:disabled) { border-color: var(--accent); color: var(--accent); }
  button:disabled { opacity: 0.5; cursor: wait; }
  .fehler { color: var(--danger); }
</style>
