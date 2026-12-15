<script>
  /* Die 2:3-Karte. Im Ruhezustand ist nur das Bild zu sehen — Titel und
     Fakten blenden erst beim Ueberfahren ein. Das ist der Grund, warum die
     Karten jetzt 184px statt 85px breit sein koennen, ohne dass die Reihe
     hoeher wird: der Text sitzt im Bild, nicht darunter. Auf Touch-Geraeten
     gibt es kein Hover, deshalb ist das Overlay dort dauerhaft sichtbar. */
  import { t } from '$lib/i18n.svelte.js';

  let {
    id,
    name,
    href,
    year = null,
    facts = null,        // vorformatiert, z. B. "2014 · 122 min · ★ 6.8"
    badge = null,        // Schild oben links, z. B. "Staffel 1 ist da"
    badgeStrong = false, // halbfett statt normal (Gold gibt es dafuer nicht mehr)
    progress = null,     // 0-100, zeigt den Balken unten
    hint = null,         // zwei Zeilen im Overlay, z. B. die Begruendung
    imgSrc = null,       // ueberschreibt den Bild-Pfad (fuer TMDB-Vorschlaege)
    width = 400,
    /* Marker fuer die Bibliotheksansicht. Bewusst einzelne Eigenschaften
       statt einer Liste: so steht im Aufruf, was gemeint ist, und die Karte
       entscheidet ueber die Platzierung. */
    score = null,        // Passung zum Profil, 0-100
    seen = false,
    favorite = false,
    /* Titel, die (noch) nicht in der Bibliothek stehen ("Fehlt in deiner
       Sammlung"): etwas zurueckgenommenes Bild und eine Zeile unter dem
       Poster, die sagt, was ein Klick tut. Ohne die sahen die TMDB-Poster
       aus wie die eigene Bibliothek. */
    fremd = false,
    fuss = null,         // z. B. "Anfragen ↗"
    fussLeise = false,   // gestrichelt, z. B. "Schon angefragt"
  } = $props();

  let failed = $state(false);
  const src = $derived(imgSrc ?? `/api/image/${id}?w=${width}`);
</script>

<a class="card" class:fremd {href} title={name}>
  <div class="shot" class:empty={failed}>
    {#if failed}
      <span class="fallback">{name}</span>
    {:else}
      <!-- Solange das Bild laedt, steht der Titel da statt einer leeren
           grauen Kachel (im Test dauerten Poster bis zu 5 s). Das Bild legt
           sich darueber, sobald es da ist. -->
      <span class="vorab" aria-hidden="true">{name}</span>
      <img src={src} alt="" loading="lazy" decoding="async" onerror={() => (failed = true)} />
    {/if}

    {#if badge}
      <span class="schild" class:stark={badgeStrong}>{badge}</span>
    {/if}

    <div class="meta">
      <div class="t">{name}</div>
      {#if facts}<div class="f">{facts}</div>{:else if year}<div class="f">{year}</div>{/if}
      {#if hint}<div class="hint">{hint}</div>{/if}
    </div>

    {#if seen || favorite}
      <span class="marker">
        {#if seen}<i class="gesehen" title={t('karten.gesehen')} aria-label={t('karten.gesehen')}>✓</i>{/if}
        {#if favorite}<i class="favorit" title={t('karten.favorit')} aria-label={t('karten.favorit')}>♥︎</i>{/if}
      </span>
    {/if}

    {#if score != null && score >= 0}
      <span class="passung score" title={t('karten.passung')}>{t('karten.prozent', { n: score })}</span>
    {/if}

    {#if progress != null}
      <div class="bar"><i style="width: {Math.max(2, Math.min(100, progress))}%"></i></div>
    {/if}
  </div>
  {#if fuss}<span class="fuss" class:leise={fussLeise}>{fuss}</span>{/if}
</a>

<style>
  .card {
    display: block; text-decoration: none; color: inherit;
    scroll-snap-align: start;
    transition: transform var(--dur-base) var(--ease);
    transform-origin: center bottom;
  }
  .card:hover, .card:focus-visible { transform: scale(1.07) translateY(-6px); z-index: 10; }

  .shot {
    position: relative; aspect-ratio: 2 / 3;
    border-radius: var(--r-md); overflow: hidden;
    background: var(--layer-2); box-shadow: var(--elev-1);
    transition: box-shadow var(--dur-base) var(--ease);
  }
  .card:hover .shot, .card:focus-visible .shot { box-shadow: var(--elev-3); }
  .shot img { position: relative; width: 100%; height: 100%; object-fit: cover; display: block; }
  .vorab {
    position: absolute; inset: 0;
    display: flex; align-items: center; justify-content: center;
    padding: var(--s-4); text-align: center; overflow: hidden;
    font-family: var(--font-display); font-size: 17px; line-height: 1.3;
    color: var(--text-dim);
  }

  /* Fehlt das Bild, stand hier bisher eine graue Box. Der Titel in Cormorant
     auf dunklem Verlauf ist kein Notbehelf, sondern eine eigene Gestalt. */
  .shot.empty {
    display: flex; align-items: center; justify-content: center;
    padding: var(--s-4); text-align: center;
    background: linear-gradient(145deg, var(--layer-3), var(--layer-1));
    border: 1px solid var(--gold-wash);
  }
  .fallback {
    font-family: var(--font-display); font-size: 19px; line-height: 1.3;
    color: var(--accent-muted);
  }

  .meta {
    position: absolute; inset: auto 0 0 0;
    padding: var(--s-6) var(--s-3) var(--s-3);
    background: linear-gradient(transparent, rgba(8, 8, 10, 0.94) 55%);
    opacity: 0; transform: translateY(8px);
    transition: opacity var(--dur-base) var(--ease), transform var(--dur-base) var(--ease);
  }
  .card:hover .meta, .card:focus-visible .meta { opacity: 1; transform: none; }
  .meta .t {
    font-size: 13px; font-weight: 500; line-height: 1.3;
    display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .meta .f { font-size: 11px; color: var(--text-muted); margin-top: 3px; }
  /* Serif gehoert seit 12/2026 nur noch den grossen Titeln und der
     Begruendung des Films des Tages; auf Karten spricht alles DM Sans. */
  .meta .hint {
    font-size: 12px; line-height: 1.4; color: var(--text-muted); margin-top: 5px;
    display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
    overflow: hidden;
  }

  /* Das Schild selbst steht in theme.css (.schild), fuer alle Karten gleich. */
  .schild.stark { font-weight: 600; }

  /* Oben rechts, damit sie sich nicht mit dem Kennzeichen oben links
     ueberlagern. Keine farbigen Emoji, sondern Schriftzeichen — die passen
     sich der Textfarbe an und rendern auf jedem System gleich. */
  .marker {
    position: absolute; top: var(--s-2); right: var(--s-2);
    display: flex; gap: 5px; align-items: center;
    padding: 3px 7px; border-radius: var(--r-sm);
    background: rgba(8, 8, 10, 0.72); backdrop-filter: blur(6px);
    font-size: 11px; line-height: 1; font-style: normal;
  }
  .marker i { font-style: normal; }
  .marker .gesehen { color: var(--success); }
  .marker .favorit { color: var(--accent); }

  /* Die Pille selbst steht in theme.css (.passung); hier nur der Platz. */
  .score { position: absolute; bottom: var(--s-2); right: var(--s-2); }
  /* Beim Ueberfahren uebernimmt die Textebene — der Wert wuerde sonst
     mitten im Titel stehen. */
  .card:hover .score { opacity: 0; transition: opacity var(--dur-fast) var(--ease); }

  .bar {
    position: absolute; left: 0; right: 0; bottom: 0;
    height: 3px; background: rgba(255, 255, 255, 0.18);
  }
  /* Fortschritt ist kein Gold-Thema: hell statt gold. */
  .bar i { display: block; height: 100%; background: var(--text); opacity: 0.85; }

  .card.fremd .shot img { filter: saturate(0.75) brightness(0.82); }
  .card.fremd:hover .shot img { filter: none; }
  .fuss {
    display: flex; align-items: center; justify-content: center;
    min-height: 32px; margin-top: var(--s-2); padding: 0 var(--s-2);
    border: 1px solid var(--border-strong); border-radius: var(--r-sm);
    color: var(--text); font-size: 12.5px; font-weight: 500; text-align: center;
    transition: border-color var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease);
  }
  .card:hover .fuss:not(.leise) { border-color: var(--accent); color: var(--accent); }
  .fuss.leise { border-style: dashed; color: var(--text-dim); }

  /* Ohne Hover kein Overlay — auf dem Handy waere der Titel sonst nie zu sehen. */
  @media (hover: none) {
    .meta { opacity: 1; transform: none; }
    .card:hover { transform: none; }
  }
</style>
