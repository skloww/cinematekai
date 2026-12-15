<script>
  /* Der Einstiegsmoment. Vorher begann die Startseite oben links mit einer
     Reihe 85px breiter Poster; der "Film des Tages" steckte weit unten in
     einem umrandeten Kasten. Hier fuellt er den Bildschirm.

     Backdrop und Logo liefert der Bild-Proxy bereits (backend/main.py:1412
     erlaubt Primary|Backdrop|Thumb|Logo) — die App hat beides nur nie
     abgerufen. Faellt das Logo aus, traegt der Titel in Cormorant. */
  import { tick, untrack } from 'svelte';
  import { t } from '$lib/i18n.svelte.js';

  let {
    id,
    name,
    year = null,
    facts = null,
    score = null,       // Passung 0-100 (Pille hinter den Fakten), null = keine
    reason = null,      // die Begruendung der KI — Serif
    overview = null,    // Handlung — aufklappbar, siehe unten
    playHref = null,
    detailHref = null,
    label = null,       // ohne Angabe: "Film des Tages" in der aktuellen Sprache
    useLogo = true,
    onRefresh = null,
    onDismiss = null,
    busy = false,
    trailerSrc = null,    // URL des lokalen Trailers, oder null
  } = $props();

  /* Der Trailer legt sich nach kurzer Verzoegerung ueber das Standbild.
     Die Wartezeit ist Absicht: sofort startendes Video laesst die Seite
     unruhig wirken, und wer gleich weiterscrollt, laedt ihn gar nicht erst.

     Die Datei kommt aus der eigenen Bibliothek — die Trailer liegen als
     <Filmordner>/backdrops/trailer.mp4 neben den Filmen (318 von 444).
     Kein YouTube, kein Netz, keine Einbettungsrechte.

     Auf Touch-Geraeten startet nichts von allein: mobile Daten, und iOS
     unterbindet Autoplay ohnehin haeufig. */
  const START_NACH_MS = 2600;

  let zeigeTrailer = $state(false);
  let laeuft = $state(false);   // erst wenn wirklich Bilder kommen
  let ton = $state(false);
  let video = $state(null);
  let uhr = null;

  const magBewegung = () =>
    typeof matchMedia === 'function' &&
    !matchMedia('(prefers-reduced-motion: reduce)').matches &&
    !matchMedia('(hover: none)').matches;

  /* Auch busy setzt zurueck: nach "Neuer Vorschlag" oder dem Ausblenden lief
     der alte Trailer bis zum Eintreffen des neuen Films weiter — mitsamt Ton.
     Jetzt verstummt er beim Klick, und erst wenn der Hero wieder frei ist,
     beginnt die Wartezeit fuer den naechsten. Das Video wird vor dem
     Ausblenden selbst angehalten, statt sich auf das Entfernen aus dem DOM zu
     verlassen; untrack, weil das Binden des neuen Videos diesen Effekt sonst
     erneut ausloesen und den Trailer gleich wieder verstecken wuerde. */
  $effect(() => {
    const quelle = trailerSrc;
    const wartet = busy;
    untrack(() => {
      if (video) { video.muted = true; video.pause(); }
    });
    zeigeTrailer = false;
    laeuft = false;
    ton = false;
    clearTimeout(uhr);
    if (!quelle || wartet || !magBewegung()) return;
    uhr = setTimeout(() => (zeigeTrailer = true), START_NACH_MS);
    return () => clearTimeout(uhr);
  });

  /* Der Trailer lief bisher weiter, sobald der Hero aus dem Bild gescrollt
     war — mitsamt Ton, falls der Nutzer ihn eingeschaltet hatte. Man hoerte
     einen Film, den man nicht mehr sah. */
  let abschnitt = $state(null);
  let imBild = $state(true);
  let imBlick = $state(true);

  $effect(() => {
    const el = abschnitt;
    if (!el || typeof IntersectionObserver !== 'function') return;
    const beobachter = new IntersectionObserver(
      ([eintrag]) => (imBild = eintrag.isIntersecting),
      { threshold: 0.2 },
    );
    beobachter.observe(el);
    return () => beobachter.disconnect();
  });

  /* Ein Tab im Hintergrund haelt Videos nicht von selbst an: der Hero steht
     dann zwar im Bild, zu sehen ist er aber nicht — und der Ton liefe weiter,
     waehrend der Nutzer laengst woanders ist. Die Sichtbarkeit des Dokuments
     zaehlt deshalb genauso wie die des Abschnitts. */
  $effect(() => {
    const merken = () => (imBlick = !document.hidden);
    merken();
    document.addEventListener('visibilitychange', merken);
    return () => document.removeEventListener('visibilitychange', merken);
  });

  $effect(() => {
    const v = video;
    if (!v) return;
    if (imBild && imBlick) {
      const p = v.play();
      /* Browser lehnen Autoplay gelegentlich ab — das ist kein Fehlerfall,
         dann bleibt schlicht das Standbild stehen. */
      if (p && typeof p.catch === 'function') p.catch(() => {});
    } else {
      v.pause();
    }
  });

  /* Das Standbild weicht erst, wenn das Video tatsaechlich spielt. Hat der
     Film keinen Trailer, antwortet der Endpunkt mit 404 — dann bleibt es
     beim Bild, und zu sehen ist davon nichts. */
  function laeuftJetzt() { laeuft = true; }
  function ging_nicht() { zeigeTrailer = false; laeuft = false; }

  /* Viele Trailer beginnen mit eingeblendeten Titeln, Studio-Logos oder
     "Offizieller Trailer"-Tafeln und enden mit Abspann und Starttermin
     (Testbericht). Im Hero laeuft deshalb nur der Mittelteil in Schleife:
     ab VORLAUF_S, zurueck kurz vor dem Ende. Kurze Clips bleiben ganz. */
  const VORLAUF_S = 6;
  const ABSPANN_S = 8;
  const KUERZEN_AB_S = 40;
  const kuerzen = (v) => v && Number.isFinite(v.duration) && v.duration >= KUERZEN_AB_S;
  function vorbereiten() { if (kuerzen(video)) video.currentTime = VORLAUF_S; }
  function zeitPruefen() {
    if (kuerzen(video) && video.currentTime >= video.duration - ABSPANN_S) video.currentTime = VORLAUF_S;
  }
  function amEnde() {
    if (!video) return;
    video.currentTime = kuerzen(video) ? VORLAUF_S : 0;
    const p = video.play();
    if (p && typeof p.catch === 'function') p.catch(() => {});
  }

  function tonUmschalten() {
    ton = !ton;
    if (video) video.muted = !ton;
  }

  /* Merkt sich, bei WELCHEM Film das Logo nicht geladen hat, nicht bloss
     DASS es nicht geladen hat. Sonst bliebe nach einem Fehlschlag auch der
     naechste Vorschlag ohne Logo, weil der Merker nie zuruecksetzt. */
  let logoFehlteBei = $state(null);
  const logoOk = $derived(useLogo && logoFehlteBei !== id);

  /* Die Handlung ist seit 12/2026 zugeklappt: unter der Begruendung stand
     sie als zweiter Absatz und nahm ihr die Wirkung. Ganz weg sollte sie
     nicht — wer in der Familie entscheidet, will meist wissen, worum es
     geht, ohne erst die Seite zu wechseln. Ein neuer Film faengt wieder
     zugeklappt an. */
  let handlungOffen = $state(false);
  /* Der Textblock steht unten im Bild. Waechst er, rutscht alles darueber
     nach oben - war die Seite etwas gescrollt, verschwand im Test der Titel
     unter der Kopfleiste, und der Knopf sprang unter dem Finger weg. Jetzt
     bleibt der Knopf, wo er war, und die Handlung klappt nach unten auf. */
  async function handlungUmschalten(e) {
    const knopf = e.currentTarget;
    const vorher = knopf.getBoundingClientRect().top;
    handlungOffen = !handlungOffen;
    await tick();
    const versatz = knopf.getBoundingClientRect().top - vorher;
    if (Math.abs(versatz) > 1) window.scrollBy({ top: versatz, behavior: 'instant' });
  }
  $effect(() => {
    void overview;
    handlungOffen = false;
  });
</script>

<section class="hero" bind:this={abschnitt}>
  <div class="media">
    <!-- {#key}: ein neues Element je Film. Bei blossem Tausch von src zeigt
         der Browser das alte Bild, bis das neue geladen ist — dann stand der
         neue Titel kurz auf dem Backdrop des alten Films. -->
    {#key id}
      <img class="backdrop" class:zurueck={zeigeTrailer && laeuft}
           src="/api/image/{id}?type=Backdrop&w=1920" alt="" />
    {/key}
    {#if zeigeTrailer && trailerSrc}
      <video bind:this={video} class="trailer" src={trailerSrc}
             autoplay muted playsinline preload="none"
             onloadedmetadata={vorbereiten} ontimeupdate={zeitPruefen} onended={amEnde}
             onplaying={laeuftJetzt} onerror={ging_nicht}></video>
    {/if}
  </div>

  <div class="body">
    <p class="eyebrow">{label ?? t('karten.filmDesTages')}</p>

    <!-- Aus demselben Grund wie beim Backdrop: das Logo gehoert zum Film. -->
    {#key id}
      {#if logoOk}
        <img class="logo" src="/api/image/{id}?type=Logo" alt={name}
             onerror={() => (logoFehlteBei = id)} />
      {:else}
        <!-- Das Leerzeichen als Ausdruck: am Anfang des Elements schnitt Svelte
             es ab ("Nebels(2011)"). -->
        <h2 class="title">{name}{#if year}<span class="year">{` (${year})`}</span>{/if}</h2>
      {/if}
    {/key}

    {#if facts || (score != null && score >= 0)}
      <p class="facts">
        {#if facts}<span>{facts}</span>{/if}
        {#if score != null && score >= 0}
          <span class="passung" title={t('karten.passung')}>{t('karten.passungProzent', { n: score })}</span>
        {/if}
      </p>
    {/if}
    {#if reason}<p class="reason">{reason}</p>{/if}
    {#if overview}
      <div class="handlung">
        <button class="mehr" onclick={handlungUmschalten}
                aria-expanded={handlungOffen} aria-controls="hero-handlung">
          {handlungOffen ? t('karten.handlungZu') : t('karten.handlungAuf')}
          <span class="pfeil" class:offen={handlungOffen} aria-hidden="true">▾</span>
        </button>
        {#if handlungOffen}<p class="overview" id="hero-handlung">{overview}</p>{/if}
      </div>
    {/if}

    <div class="actions">
      {#if playHref}
        <a class="btn play" href={playHref} target="_blank" rel="noopener">▶︎ {t('karten.inJellyfinAbspielen')}</a>
      {/if}
      {#if detailHref}
        <a class="btn ghost" href={detailHref}>{t('karten.details')}</a>
      {/if}
      <!-- Mit Text statt nur Zeichen: ⟳ und ✕ allein musste man erraten. -->
      {#if onRefresh}
        <button class="btn leise" onclick={onRefresh} disabled={busy}>
          <span aria-hidden="true">⟳</span> {t('karten.andererVorschlag')}
        </button>
      {/if}
      {#if onDismiss}
        <button class="btn leise" onclick={onDismiss} disabled={busy}
                title={t('karten.ausblenden60')}>
          <span aria-hidden="true">✕</span> {t('karten.nichtInteressiert')}
        </button>
      {/if}
    </div>
  </div>

  <!-- Der Ton gehoert zum Trailer, nicht zu den Handlungen fuer den Film:
       er sitzt unten rechts auf dem Bild. -->
  {#if zeigeTrailer && laeuft}
        <button class="btn ghost ton" onclick={tonUmschalten}
                title={ton ? t('karten.tonAus') : t('karten.tonAn')}
                aria-label={ton ? t('karten.tonAus') : t('karten.tonAn')}>
          <!-- SVG statt Emoji: das Lautsprecher-Emoji rendert bunt und je
               nach System anders; der Strich erbt die Knopffarbe. -->
          {#if ton}<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M11 5 6 9H2v6h4l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/><path d="M19 5a10 10 0 0 1 0 14"/></svg>{:else}<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M11 5 6 9H2v6h4l5 4z"/><path d="m22 9-6 6"/><path d="m16 9 6 6"/></svg>{/if}
          <span>{ton ? t('karten.tonAus') : t('karten.tonAn')}</span>
        </button>
  {/if}
</section>

<style>
  /* Die Deckelung ist fuer grosse Schirme: auf einem 4K-Monitor ergab 88vh
     einen 1898px hohen Hero — man scrollte an zwei Bildschirmhoehen vorbei,
     bevor die erste Reihe kam.
     Mindest- statt fester Hoehe und oben Platz fuer die Kopfleiste: mit
     aufgeklappter Handlung wuchs der Text sonst nach oben unter die Leiste.
     Jetzt waechst der Hero nach unten. */
  .hero {
    position: relative; min-height: clamp(620px, 88vh, 1040px);
    display: flex; align-items: flex-end;
    padding: calc(var(--topbar-h, 61px) + var(--s-5)) var(--s-7) var(--s-9);
  }

  .media { position: absolute; inset: 0; overflow: hidden; }
  .backdrop {
    width: 100%; height: 100%; object-fit: cover; object-position: center 22%;
    transform: scale(1.04);
    animation: kenburns 28s ease-out infinite alternate;
  }
  @keyframes kenburns { to { transform: scale(1.14) translateY(-1.5%); } }

  /* Das Standbild bleibt liegen und tritt zurueck, statt zu verschwinden —
     so ist der Uebergang ein Ueberblenden und kein Sprung, und falls der
     Trailer nicht startet, steht immer noch ein Bild da. */
  .backdrop.zurueck { opacity: 0; transition: opacity var(--dur-slow) var(--ease); }

  /* Eigene Datei statt Einbettung: object-fit erledigt hier, wofuer bei
     einem iframe die Ueberdimensionierung noetig waere. */
  .trailer {
    position: absolute; inset: 0;
    width: 100%; height: 100%; object-fit: cover; object-position: center 22%;
    pointer-events: none;
    animation: einblenden var(--dur-slow) var(--ease) both;
  }
  @keyframes einblenden { from { opacity: 0; } to { opacity: 1; } }

  /* Unten rechts auf dem Bild, auf Hoehe der Knopfzeile. */
  .btn.ton {
    position: absolute; right: var(--s-7); bottom: var(--s-9); z-index: 2;
    height: 40px; padding: 0 var(--s-4); font-size: 13px; gap: 8px;
    border-radius: var(--r-full); background: rgba(8, 8, 10, 0.55);
  }

  /* Zwei Verlaeufe: einer traegt den Text unten, einer haelt die linke Seite
     frei. Auf dem Handy uebernimmt weiter unten ein rein vertikaler. */
  .media::after {
    content: ''; position: absolute; inset: 0;
    background:
      linear-gradient(180deg, rgba(8,8,10,0.55) 0%, rgba(8,8,10,0.1) 32%,
                      rgba(8,8,10,0.82) 74%, var(--layer-0) 100%),
      linear-gradient(90deg, rgba(8,8,10,0.88) 0%, rgba(8,8,10,0.35) 46%, transparent 78%);
  }

  /* Waechst auf breiten Schirmen mit, bleibt aber lesbar: bei 3840px sassen
     620px Text als schmale Spalte in der Ecke des Bildes. */
  .body { position: relative; max-width: clamp(620px, 34vw, 980px); min-width: 0; }

  .eyebrow {
    display: flex; align-items: center; gap: var(--s-2);
    font-size: 11px; letter-spacing: 0.24em; text-transform: uppercase;
    color: var(--accent); margin: 0 0 var(--s-5);
  }
  .eyebrow::before { content: ''; width: 22px; height: 1px; background: var(--accent); }

  /* Feste Pixelbreite war bei sehr schmalen Fenstern zwei Pixel breiter als
     der Platz und hat die ganze Seite seitlich scrollen lassen. Die Deckelung
     greift jetzt erst, wenn der Platz ueberhaupt da ist. */
  .logo {
    max-width: min(clamp(400px, 26vw, 620px), 100%);
    max-height: clamp(130px, 9vw, 200px);
    margin-bottom: var(--s-4); object-fit: contain;
    filter: drop-shadow(0 4px 18px rgba(0, 0, 0, 0.7));
  }
  .title {
    font-family: var(--font-display); font-size: clamp(56px, 4vw, 92px);
    font-weight: 600; line-height: 1.05; margin: 0 0 var(--s-4);
    text-shadow: 0 4px 18px rgba(0, 0, 0, 0.7);
  }
  .year { color: var(--text-dim); font-weight: 400; }

  .facts {
    display: flex; align-items: center; flex-wrap: wrap; gap: var(--s-2) var(--s-3);
    font-size: clamp(14px, 0.95vw, 20px); color: var(--text-muted); margin: 0 0 var(--s-5);
  }

  /* Die Stimme der KI. Serif und kursiv, damit ohne zweite Akzentfarbe
     erkennbar ist, was gemessen und was gefolgert wurde. */
  .reason {
    font-family: var(--font-display); font-size: clamp(23px, 1.5vw, 34px);
    font-style: italic; line-height: 1.5; color: var(--gold-bright);
    margin: 0 0 var(--s-3); padding-left: var(--s-4);
    border-left: 2px solid var(--gold-ring);
  }

  .handlung { margin: 0 0 var(--s-6); padding-left: calc(var(--s-4) + 2px); }
  /* Der Hero steht am unteren Rand — ohne Deckelung wuechse die
     aufgeklappte Handlung oben aus dem Bild heraus. Lieber eine eigene
     Bildlaufleiste als Text unter der Kopfleiste. */
  .overview {
    font-size: clamp(15px, 1vw, 21px); line-height: 1.65; color: var(--text-muted);
    margin: var(--s-2) 0 0; max-width: var(--lese);
    max-height: min(34vh, 320px); overflow-y: auto;
  }

  .mehr {
    display: inline-flex; align-items: center; gap: 6px;
    min-height: 24px; padding: 0; background: none; border: 0;
    color: var(--text-dim); font-family: var(--font-ui); font-size: 13px;
    cursor: pointer;
  }
  .mehr:hover { color: var(--text); }
  .pfeil { font-size: 11px; transition: transform var(--dur-fast) var(--ease); }
  .pfeil.offen { transform: rotate(180deg); }

  /* Die Knopfzeile darf breiter sein als die Textspalte: seit "Anderer
     Vorschlag" und "Nicht interessiert" Text tragen, brach sonst schon bei
     1440px der letzte Knopf in eine eigene Zeile. */
  .actions {
    display: flex; align-items: center; gap: var(--s-3); flex-wrap: wrap;
    width: max-content; max-width: calc(100vw - 2 * var(--s-7));
  }

  .btn {
    display: inline-flex; align-items: center; gap: 10px;
    height: 48px; padding: 0 var(--s-5); border: 0;
    border-radius: var(--r-md);
    font-family: var(--font-ui); font-size: 15px; font-weight: 500;
    text-decoration: none; cursor: pointer; white-space: nowrap;
    transition: background var(--dur-base) var(--ease),
                transform var(--dur-base) var(--ease),
                box-shadow var(--dur-base) var(--ease);
  }
  /* Der einzige Vollgold-Knopf der App. Gold als Flaeche wirkt billig,
     Gold als Akzent edel — also bekommt ihn nur die wichtigste Handlung. */
  .btn.play {
    background: var(--accent); color: var(--bg);
    font-weight: 700; padding: 0 var(--s-6);
  }
  .btn.play:hover {
    background: var(--gold-bright); transform: translateY(-1px);
    box-shadow: 0 8px 24px rgba(200, 169, 110, 0.32);
  }
  .btn.ghost {
    background: rgba(255, 255, 255, 0.09); color: var(--text);
    border: 1px solid rgba(255, 255, 255, 0.14); backdrop-filter: blur(8px);
  }
  .btn.ghost:hover { background: rgba(255, 255, 255, 0.16); }
  /* Zweitrangige Handlungen am Film: nur Rand, leiser als "Details". */
  .btn.leise {
    background: transparent; color: var(--text-muted);
    border: 1px solid rgba(255, 255, 255, 0.14); gap: 8px;
  }
  .btn.leise:hover { color: var(--text); border-color: rgba(255, 255, 255, 0.3); }
  .btn:disabled { opacity: 0.5; cursor: wait; }

  @media (max-width: 820px) {
    .hero {
      min-height: max(480px, 72vh);
      padding: calc(var(--topbar-h, 61px) + var(--s-4)) var(--s-4) var(--s-7);
    }
    .body { max-width: 100%; }
    .actions { max-width: calc(100vw - 2 * var(--s-4)); }
    .backdrop { object-position: center 12%; }
    .media::after {
      background: linear-gradient(180deg,
        rgba(8,8,10,0.55) 0%, rgba(8,8,10,0.15) 20%, rgba(8,8,10,0.8) 42%,
        rgba(8,8,10,0.95) 62%, var(--layer-0) 100%);
    }
    .logo { max-width: min(240px, 100%); max-height: 80px; }
    .title { font-size: 30px; overflow-wrap: break-word; }
    .reason {
      font-size: 18px; padding-left: var(--s-3);
      display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical;
      overflow: hidden;
    }
    /* Zugeklappt kostet die Handlung auch auf dem Handy nur eine Zeile. */
    .handlung { padding-left: calc(var(--s-3) + 2px); margin-bottom: var(--s-5); }
    .btn { height: 44px; font-size: 14px; padding: 0 var(--s-4); }
    /* Die beiden Zweitknoepfe passen so nebeneinander in 375px. */
    .btn.leise { padding: 0 var(--s-3); font-size: 13px; gap: 6px; }
    .btn.ton { right: var(--s-4); bottom: auto; top: calc(var(--topbar-h, 61px) + var(--s-3)); }
  }
</style>
