<script>
  /* Eine horizontale Reihe. Bis 12/2026 entschied die Ebene (1 laufend,
     2 kuratiert, 3 Archiv) ueber drei verschiedene Ueberschriften: gross in
     Serif, mittel, klein in Versalien. Zusammen mit den Kacheln waren das
     vier Stile auf einer Seite — jetzt sieht jede Reihe gleich aus, die
     Reihenfolge der Seite traegt die Wichtigkeit. `level` bleibt als
     Eigenschaft stehen, damit aeltere Aufrufe weiter funktionieren. */
  import { t } from '$lib/i18n.svelte.js';

  let {
    title,
    level = 2,
    sub = null,       // leise Beizeile neben der Ueberschrift
    moreHref = null,
    moreLabel = null, // ohne Angabe: "alle ansehen" in der aktuellen Sprache
    wide = false,     // Querformat-Karten statt Poster
    /* Quellenangabe hinter der Beizeile, z. B. das TMDB-Logo bei "Fehlt in
       deiner Sammlung". Ein Snippet, weil es ein Link mit Bild ist und kein
       Text. Steht innerhalb der Beizeile, damit es wie ein Wort mit ihr
       umbricht — die Kopfzeile selbst bleibt unveraendert. */
    quelle = null,
    children,
  } = $props();

  let rail = $state(null);
  let atStart = $state(true);
  let atEnd = $state(false);

  function measure() {
    if (!rail) return;
    atStart = rail.scrollLeft < 8;
    atEnd = rail.scrollLeft + rail.clientWidth >= rail.scrollWidth - 8;
  }

  /* atEnd wurde bisher erst beim ersten Scrollen berechnet. Eine Reihe mit
     drei Karten, die gar nicht scrollen kann, bot deshalb einen Pfeil nach
     rechts an, der ins Leere fuehrte. Beim Einhaengen einmal messen — und
     danach bei jeder Groessenaenderung, weil die Kartenbreite an der
     Fensterbreite haengt (clamp im CSS weiter unten). */
  $effect(() => {
    if (!rail) return;
    measure();
    const groesse = new ResizeObserver(measure);
    groesse.observe(rail);
    /* Der Kasten der Schiene aendert sich nicht, wenn Karten dazukommen:
       die Breite haengt am Elternteil, die Hoehe am festen Seitenverhaeltnis
       der Karten. Nachgeladene Reihen (die Startseite fuellt fast alle
       nachtraeglich) wuerden sonst mit dem Messwert von null Karten
       weiterlaufen und den rechten Pfeil verstecken. */
    const inhalt = new MutationObserver(measure);
    inhalt.observe(rail, { childList: true, subtree: true });
    return () => { groesse.disconnect(); inhalt.disconnect(); };
  });

  function scrollBy(dir) {
    if (!rail) return;
    /* Wer Bewegung reduziert haben moechte, bekommt den Sprung ohne die
       Rutschfahrt — dieselbe Ruecksicht nimmt der Rest der App auch. */
    const sanft = typeof matchMedia !== 'function'
      || !matchMedia('(prefers-reduced-motion: reduce)').matches;
    rail.scrollBy({
      left: dir * rail.clientWidth * 0.8,
      behavior: sanft ? 'smooth' : 'auto',
    });
  }
</script>

<section class="row">
  <div class="head" data-ebene={level}>
    <h2>{title}</h2>
    {#if sub || quelle}<span class="sub">{sub ?? ''}{#if quelle}{' '}{@render quelle()}{/if}</span>{/if}
    {#if moreHref}<a class="more" href={moreHref}>{moreLabel ?? t('karten.alleAnsehen')} →</a>{/if}
  </div>

  <div class="rail-wrap">
    <button class="arrow l" class:hidden={atStart} onclick={() => scrollBy(-1)}
            aria-label={t('karten.zurueck')}>‹</button>
    <div class="rail" class:wide bind:this={rail} onscroll={measure}>
      {@render children()}
    </div>
    <button class="arrow r" class:hidden={atEnd} onclick={() => scrollBy(1)}
            aria-label={t('karten.weiter')}>›</button>
  </div>
</section>

<style>
  .row { margin-top: var(--s-8); }

  .head {
    display: flex; align-items: baseline; gap: var(--s-4);
    padding: 0 var(--s-7); margin-bottom: var(--s-3);
  }
  /* Eine Gestalt fuer alle Reihen und Kachelgruppen der App (dieselben
     Werte stehen in .abschnitt-kopf auf der Startseite). DM Sans, weil
     Serif den Titeln und der Begruendung des Films des Tages gehoert. */
  .head h2 {
    margin: 0; font-family: var(--font-ui); font-size: 19px; font-weight: 600;
    letter-spacing: 0.01em; line-height: 1.25; text-transform: none; color: var(--text);
  }

  .sub {
    font-family: var(--font-ui); font-size: 13px; color: var(--text-dim);
  }
  /* Immer sichtbar: dass es "alle ansehen" gibt, sah man vorher nur beim
     Darueberfahren — auf dem Handy gar nicht, ausser per Zufall. */
  .more {
    margin-left: auto; flex: none; font-size: 13px; color: var(--text-muted);
    text-decoration: none; transition: color var(--dur-base) var(--ease);
  }
  .more:hover { color: var(--accent); }

  .rail-wrap { position: relative; }
  .rail {
    display: flex; gap: var(--s-3);
    padding: var(--s-4) var(--s-7) var(--s-5);
    overflow-x: auto;
    /* proximity statt mandatory: mandatory springt beim Laden auf die erste
       Karte und frisst dabei das linke Seitenpolster. */
    scroll-snap-type: x proximity;
    scroll-padding-left: var(--s-7);
    scrollbar-width: none;
  }
  .rail::-webkit-scrollbar { display: none; }
  /* Waechst mit der Schirmbreite. Fest 184px hiessen auf einem 4K-Monitor
     zwanzig Poster nebeneinander — bei 443 Filmen ist die Bibliothek nicht
     gross genug, dass das noch nach Auswahl aussieht statt nach Briefmarken. */
  .rail > :global(*) { flex: 0 0 clamp(184px, 12.5vw, 290px); }
  .rail.wide > :global(*) { flex: 0 0 clamp(340px, 23vw, 480px); }

  .arrow {
    position: absolute; top: 50%; transform: translateY(-50%); z-index: 5;
    width: 56px; height: 120px; border: 0; cursor: pointer;
    color: var(--text); font-size: 40px; line-height: 1;
    display: flex; align-items: center; justify-content: center;
    background: rgba(8, 8, 10, 0.72); backdrop-filter: blur(8px);
    opacity: 0.85;
    transition: opacity var(--dur-base) var(--ease), background var(--dur-base) var(--ease),
                color var(--dur-base) var(--ease);
  }
  .arrow.l { left: 0; border-radius: 0 var(--r-md) var(--r-md) 0; }
  .arrow.r { right: 0; border-radius: var(--r-md) 0 0 var(--r-md); }
  /* Dauerhaft sichtbar statt erst beim Darueberfahren — dass man blaettern
     kann, sah man vorher nicht (Testbericht). */
  .rail-wrap:hover .arrow:not(.hidden) { opacity: 1; }
  .arrow:focus-visible { opacity: 1; }
  .arrow:hover { background: rgba(8, 8, 10, 0.95); color: var(--accent); }
  .arrow.hidden { opacity: 0 !important; pointer-events: none; }

  /* Auf Touch wird gewischt, Pfeile waeren nur im Weg. */
  @media (hover: none) {
    .arrow { display: none; }
  }
  @media (max-width: 820px) {
    .row { margin-top: var(--s-6); }
    .head { padding: 0 var(--s-4); flex-wrap: wrap; row-gap: 2px; }
    .head h2 { font-size: 18px; }
    .rail { padding: var(--s-3) var(--s-4) var(--s-4); scroll-padding-left: var(--s-4); }
    .rail > :global(*) { flex: 0 0 138px; }
    .rail.wide > :global(*) { flex: 0 0 min(260px, 72vw); }
  }
</style>
