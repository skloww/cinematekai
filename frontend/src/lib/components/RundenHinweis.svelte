<script>
  /* Einladung zu einer Wisch- oder Veto-Runde (backend/runden.py) auf allen
     Seiten ausser /together selbst - dort steht die Liste ohnehin. Das
     Layout bindet die Komponente nur fuer Mitmachende ein.

     Fragt alle 30 s nach, nur im sichtbaren Tab; gleich beim Laden nur, wenn
     /auth/me eine offene Runde meldet. "Spaeter" gilt fuer diesen Tab und
     diese Runde (sessionStorage). */
  import { onMount } from 'svelte';
  import { api } from '$lib/api.js';
  import { user } from '$lib/auth.svelte.js';
  import { t } from '$lib/i18n.svelte.js';

  // ``hoch``: auf der Startseite sitzt unten rechts der Chat-Knopf.
  let { hoch = false } = $props();

  const TAKT_MS = 30000;
  const SPAETER = 'cinematekai_runden_spaeter';

  let einladung = $state(/** @type {any} */(null));

  function verschoben() {
    try {
      const roh = JSON.parse(sessionStorage.getItem(SPAETER) || '[]');
      return Array.isArray(roh) ? roh : [];
    } catch {
      return [];
    }
  }

  async function laden() {
    const r = await api('/api/together/runden');
    if (!r.ok) return;
    const weg = verschoben();
    einladung = (r.daten?.runden ?? []).find((x) => x.status === 'offen' && !x.ich_fertig
      && !x.ich_starte && !weg.includes(x.id)) ?? null;
    user.rundenOffen = einladung ? 1 : 0;
  }

  onMount(() => {
    const start = setTimeout(() => { if (user.rundenOffen > 0) laden(); }, 1200);
    const uhr = setInterval(() => { if (document.visibilityState === 'visible') laden(); }, TAKT_MS);
    return () => { clearTimeout(start); clearInterval(uhr); };
  });

  function spaeter() {
    if (!einladung) return;
    try {
      sessionStorage.setItem(SPAETER, JSON.stringify([...new Set([...verschoben(), einladung.id])]));
    } catch { /* ohne Speicher */ }
    einladung = null;
  }

  let art = $derived(einladung ? t(einladung.art === 'veto' ? 'gemeinsam.rundeArtVeto' : 'gemeinsam.rundeArtWischen') : '');
</script>

{#if einladung}
  <div class="einladung" class:hoch role="status" aria-live="polite">
    <span>{einladung.von
      ? t('gemeinsam.rundeEinladung', { name: einladung.von.name, art })
      : t('gemeinsam.rundeEinladungOhne', { art })}</span>
    <span class="knoepfe">
      <a class="haupt" href={`/together?runde=${einladung.id}`} onclick={() => (einladung = null)}>{t('gemeinsam.rundeMitmachen')}</a>
      <button class="neben" onclick={spaeter}>{t('gemeinsam.rundeSpaeter')}</button>
    </span>
  </div>
{/if}

<style>
  .einladung {
    position: fixed; z-index: 140; box-sizing: border-box;
    right: var(--s-5); bottom: var(--s-5);
    max-width: min(420px, calc(100vw - 2 * var(--s-5)));
    display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-3);
    padding: var(--s-3) var(--s-4);
    background: var(--layer-3); border: 1px solid var(--gold-ring);
    border-radius: var(--r-md); box-shadow: var(--elev-2);
    font-family: var(--font-ui); font-size: 14px; color: var(--text); line-height: 1.4;
    animation: rein var(--dur-base) var(--ease);
  }
  .einladung.hoch { bottom: calc(var(--s-5) + 76px); }
  .knoepfe { display: flex; gap: var(--s-2); margin-left: auto; }
  .haupt, .neben {
    display: inline-flex; align-items: center; min-height: 36px; padding: 0 var(--s-4);
    border-radius: var(--r-full); font-family: var(--font-ui); font-size: 13px; cursor: pointer;
    text-decoration: none;
  }
  .haupt { background: var(--accent); color: var(--bg); border: 0; font-weight: 500; }
  .haupt:hover { background: var(--gold-bright); }
  .neben { background: transparent; color: var(--text-muted); border: 1px solid var(--border-strong); }
  .neben:hover { border-color: var(--accent); color: var(--accent); }
  @keyframes rein {
    from { opacity: 0; transform: translateY(8px); }
    to   { opacity: 1; transform: none; }
  }
  @media (max-width: 820px) {
    .einladung { left: var(--s-4); right: var(--s-4); bottom: var(--s-4); max-width: none; }
    .einladung.hoch { bottom: calc(var(--s-4) + 72px); }
  }
</style>
