<script>
  /* "Zurueck" fuehrt dorthin, wo man herkam — mit Filtern und Scrollposition,
     denn die Listen merken sich beides im Verlauf (snapshot). Vorher war es
     ein fester Link auf die Liste: die Filter waren weg und man stand wieder
     oben (Testbericht). Kam man von aussen (Lesezeichen, geteilter Link),
     gibt es kein "vorher" in der App — dann geht es zur Liste. */
  import { afterNavigate } from '$app/navigation';
  import { t } from '$lib/i18n.svelte.js';

  /** @type {{ href: string, label: string, klasse?: string }} */
  let { href, label, klasse = 'back' } = $props();

  let vorher = $state(false);
  afterNavigate(({ from }) => { vorher = !!from?.url; });

  function klick(e) {
    if (!vorher || e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    history.back();
  }
</script>

<a class={klasse} {href} onclick={klick}>{vorher ? t('layout.zurueck') : label}</a>
