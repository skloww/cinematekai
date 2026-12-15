<script>
  /* Hinweis oben auf den Admin-Seiten: Das Hauptmodell scheitert gerade in
     Folge (GET /api/admin/ki-warnung, backend/ki_protokoll.py warnung()).
     Anlass: Im Oktober 2026 schaltete ein Anbieter das Hauptmodell ab, der
     Rueckfall sprang still ein, und zwoelf Tage lang fiel es niemandem auf.
     Der Punkt an "Admin" in der Leiste kommt aus /auth/me; hier wird er mit
     dem aktuellen Stand abgeglichen, damit er nach der Behebung verschwindet. */
  import { onMount } from 'svelte';
  import { user } from '$lib/auth.svelte.js';
  import { t, hat, datum } from '$lib/i18n.svelte.js';

  let w = $state(null);

  onMount(async () => {
    try {
      const r = await fetch('/api/admin/ki-warnung');
      if (!r.ok) return;
      w = (await r.json()).warnung || null;
      user.kiWarnung = !!w;
    } catch {}
  });

  function fehlerart(f) {
    if (/^http_\d+$/.test(f)) return `HTTP ${f.slice(5)}`;
    return hat(`kiprotokoll.fehler_${f}`) ? t(`kiprotokoll.fehler_${f}`) : f;
  }
</script>

{#if w}
  <div class="warnung" role="alert">
    <p class="kopf">{t('kiprotokoll.warnungTitel')}</p>
    <p>{t('kiprotokoll.warnungText', {
      modell: w.modell,
      n: w.mehr ? t('kiprotokoll.warnungMehr', { n: w.in_folge }) : w.in_folge,
      seit: datum(w.seit),
      zuletzt: datum(w.zuletzt),
      art: fehlerart(w.fehlerart),
    })}</p>
    <p>{!w.rueckfall_eingerichtet ? t('kiprotokoll.warnungOhneRueckfall')
        : w.rueckfall_ok > 0 ? t('kiprotokoll.warnungRueckfallOk', { n: w.rueckfall_ok })
        : t('kiprotokoll.warnungRueckfallNicht')}</p>
    <p class="wege">
      <a href="/admin/einstellungen">{t('kiprotokoll.warnungEinstellungen')}</a>
      <a href="/admin#ki-protokoll">{t('kiprotokoll.warnungProtokoll')}</a>
    </p>
  </div>
{/if}

<style>
  .warnung {
    border: 1px solid var(--danger);
    border-left-width: 4px;
    background: rgba(196, 98, 98, 0.08);
    border-radius: var(--r-md);
    padding: var(--s-4) var(--s-5);
    margin: 0 0 var(--s-5);
    max-width: var(--kasten);
  }
  p { margin: 0; line-height: 1.5; }
  p + p { margin-top: var(--s-2); }
  .kopf { color: var(--text); font-weight: 600; }
  .wege { display: flex; flex-wrap: wrap; gap: var(--s-2) var(--s-5); }
  .wege a { color: var(--accent); }
</style>
