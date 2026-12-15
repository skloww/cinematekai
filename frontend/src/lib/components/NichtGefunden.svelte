<script>
  /* Dieselbe Erscheinung wie die 404-Seite (routes/+error.svelte) — ein
     Film oder eine Serie, die es nicht mehr gibt, sah vorher aus wie ein
     liegengebliebener Ladefehler (Testbericht). */
  import { t } from '$lib/i18n.svelte.js';

  /** @type {{ titel?: string, text?: string, listeHref?: string, listeText?: string }} */
  let { titel = '', text = '', listeHref = '/movies', listeText = '' } = $props();
</script>

<main class="fehler">
  <h1>{titel || t('layout.nichtGefunden')}</h1>
  <p>{text || t('layout.nichtGefundenText')}</p>
  <div class="aktionen">
    <a class="knopf" href="/">{t('layout.zurStartseite')}</a>
    <a class="knopf ghost" href={listeHref}>{listeText || t('layout.zurFilmliste')}</a>
  </div>
</main>

<style>
  .fehler {
    max-width: 640px; margin: 0 auto; padding: 80px 24px;
    text-align: center; color: var(--text); font-family: var(--font-ui);
  }
  h1 { font-family: var(--font-display); color: var(--accent); font-weight: 400; }
  p { color: var(--text-muted); line-height: 1.6; }
  .aktionen { display: flex; gap: 10px; justify-content: center; margin-top: 24px; flex-wrap: wrap; }
  .knopf {
    background: var(--accent); color: var(--bg); text-decoration: none;
    padding: 8px 16px; border-radius: 2px; font-size: 14px; font-weight: 600;
  }
  .knopf.ghost {
    background: transparent; color: var(--text-muted);
    border: 1px solid var(--border-strong);
  }
</style>
