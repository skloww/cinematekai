<script>
  /* Breite Kachel fuer "Diese Woche" und "Auch interessant". Seit dem
     Redesign 12/2026 nach den gemeinsamen Regeln: Serif nur fuer den Titel,
     die Begruendung in DM Sans auf hoechstens zwei Zeilen (der volle Text
     steht im Tooltip), Gold nur, wenn wirklich die KI spricht (✦ und
     goldenes Etikett), und die Passung als dieselbe Pille wie ueberall.
     Kein Rahmen: die Abgrenzung macht die hellere Flaeche. */
  import { t } from '$lib/i18n.svelte.js';

  let {
    id,
    name,
    href,
    label = null,      // kleine Zeile ueber dem Titel
    labelKi = false,   // Etikett in Gold — nur, wenn die Auswahl von der KI kommt
    labelTitel = null, // Erklaerung zum Etikett (Tooltip), z. B. was "Raus aus der Blase" heisst
    facts = null,
    score = null,      // Passung 0-100, null = keine Angabe
    reason = null,
    reasonKi = false,  // die Begruendung hat die KI geschrieben (✦ davor)
    imgSrc = null,
    children = null,   // optionale Knoepfe
  } = $props();

  let failed = $state(false);
  const src = $derived(imgSrc ?? `/api/image/${id}?w=300`);
</script>

<div class="tile">
  <a class="shot" {href} aria-label={t('karten.oeffnen', { name })}>
    {#if failed}
      <span class="fallback">{name}</span>
    {:else}
      <img src={src} alt="" loading="lazy" onerror={() => (failed = true)} />
    {/if}
  </a>

  <div class="tx">
    {#if label}<p class="label" class:ki={labelKi} title={labelTitel}>{label}</p>{/if}
    <h3><a {href}>{name}</a></h3>
    {#if facts || (score != null && score >= 0)}
      <p class="facts">
        {#if facts}<span>{facts}</span>{/if}
        {#if score != null && score >= 0}
          <span class="passung" title={t('karten.passung')}>{t('karten.passungProzent', { n: score })}</span>
        {/if}
      </p>
    {/if}
    {#if reason}
      <p class="reason" title={reason}>{#if reasonKi}<span class="ki-mark" aria-hidden="true">✦</span>{/if}{reason}</p>
    {/if}
    {#if children}<div class="actions">{@render children()}</div>{/if}
  </div>
</div>

<style>
  .tile {
    display: flex; gap: var(--s-4); padding: var(--s-4);
    border-radius: var(--r-lg); background: var(--layer-1);
    border: 1px solid rgba(255, 255, 255, 0.04);
    transition: background var(--dur-base) var(--ease);
    min-width: 0;
  }
  .tile:hover { background: var(--layer-2); }

  .shot {
    width: 96px; flex: none; aspect-ratio: 2 / 3; align-self: flex-start;
    border-radius: var(--r-sm); overflow: hidden;
    background: var(--layer-2); display: block;
  }
  .shot img { width: 100%; height: 100%; object-fit: cover; display: block; }
  .fallback {
    display: flex; height: 100%; align-items: center; justify-content: center;
    padding: var(--s-2); text-align: center;
    font-family: var(--font-display); font-size: 14px; color: var(--accent-muted);
  }

  .tx { display: flex; flex-direction: column; justify-content: center; min-width: 0; }
  .label {
    font-size: 11px; font-weight: 500; letter-spacing: 0.16em; text-transform: uppercase;
    color: var(--text-muted); margin: 0 0 6px;
  }
  .label.ki { color: var(--accent); }
  h3 { margin: 0; font-family: var(--font-display); font-size: 24px; font-weight: 600; line-height: 1.15; }
  h3 a { color: inherit; text-decoration: none; }
  h3 a:hover { color: var(--gold-bright); }
  .facts {
    display: flex; align-items: center; flex-wrap: wrap; gap: 6px var(--s-3);
    font-size: 12px; color: var(--text-dim); margin: 6px 0 0;
  }
  /* Hoechstens zwei Zeilen. Die KI bekommt seit 12/2026 ohnehin eine
     Laengenvorgabe; die Kappung ist nur das Sicherheitsnetz. */
  .reason {
    font-size: 14px; line-height: 1.5; color: var(--text-muted); margin: 10px 0 0;
    display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .ki-mark { color: var(--accent); margin-right: 6px; }
  .actions { display: flex; gap: var(--s-2); margin-top: var(--s-3); flex-wrap: wrap; }

  @media (max-width: 820px) {
    h3 { font-size: 20px; }
    .shot { width: 74px; }
    .reason { -webkit-line-clamp: 3; }
  }
</style>
