<script>
  import { onMount } from 'svelte';
  import { goto } from '$app/navigation';
  import { page } from '$app/stores';
  import { user, backend, fetchMe, doLogout } from '$lib/auth.svelte.js';
  import { api } from '$lib/api.js';
  import SearchBar from '$lib/components/SearchBar.svelte';
  import SprachWahl from '$lib/components/SprachWahl.svelte';
  import GemeinsamHinweis from '$lib/components/GemeinsamHinweis.svelte';
  import GesehenFrage from '$lib/components/GesehenFrage.svelte';
  import RundenHinweis from '$lib/components/RundenHinweis.svelte';
  import Rueckfrage from '$lib/components/Rueckfrage.svelte';
  import ChatDock from '$lib/components/ChatDock.svelte';
  import NichtGefunden from '$lib/components/NichtGefunden.svelte';
  import { dock, dockUmschalten } from '$lib/chatdock.svelte.js';
  import { vorgabeUebernehmen, t } from '$lib/i18n.svelte.js';
  import '$lib/theme.css';

  let { children } = $props();
  let ready = $state(false);
  let menuOpen = $state(false);
  /* Namensmenue (seit 12/2026): Mein Konto, Admin, Sprache und Abmelden
     standen vorher als vier eigene Elemente in der Leiste. */
  let kontoOffen = $state(false);
  let kontoBereich = $state(null);

  const istSetup = (pfad) => pfad === '/setup' || pfad.startsWith('/setup/');
  // Seiten, die ohne Anmeldung erreichbar sein muessen.
  const istOffen = (pfad) => pfad.startsWith('/login') || istSetup(pfad);

  onMount(async () => {
    /* Erst fragen, ob CinematekAI ueberhaupt eingerichtet ist. Ein frischer
       Container hat weder Jellyfin noch Nutzer — dort fuehrte der Weg sonst
       auf eine Anmeldung, die gar nicht klappen kann. Schlaegt die Abfrage
       fehl (aelteres Backend, Netzfehler), bleibt alles wie bisher.
       Von /setup wird nie weggeleitet: nach Schritt 1 gilt die Einrichtung
       als erledigt, der Assistent hat aber noch vier Schritte vor sich. */
    const status = await api('/api/setup/status');
    // Vorgabe-Sprache des Admins fuer Browser ohne eigene Wahl.
    if (status.ok && status.daten?.sprache) vorgabeUebernehmen(status.daten.sprache);
    if (status.ok && status.daten?.eingerichtet === false && !istSetup($page.url.pathname)) {
      // Erst umleiten, dann rendern — sonst laedt die Startseite kurz an und
      // feuert lauter Anfragen, die alle mit 503 enden.
      await goto('/setup', { replaceState: true });
    }
    await fetchMe();
    ready = true;
    // Die Weiterleitung zur Anmeldung uebernimmt der Waechter unten.
  });

  /* Waechter: Die Anmeldung wurde bisher nur einmal beim Laden geprueft.
     Nach dem Abmelden fuehrte "Zurueck" im Browser deshalb auf die vorige
     Seite — ohne Leiste und mit "Der Empfehlungsdienst antwortet gerade
     nicht", weil jede Anfrage mit 401 endete. Jetzt laeuft die Pruefung bei
     jedem Seitenwechsel und bei jeder Aenderung des Anmeldezustands.
     replaceState, damit die geschuetzte Seite nicht als Eintrag in der
     Verlaufsliste stehen bleibt, zu dem "Zurueck" wieder fuehren koennte. */
  $effect(() => {
    if (ready && !user.loggedIn && !istOffen($page.url.pathname)) {
      goto('/login', { replaceState: true });
    }
  });

  /* Holt der Browser eine Seite aus seinem Zurueck-Speicher (bfcache), laeuft
     kein Skript neu - der alte Zustand "angemeldet" stuende wieder da. Dann
     die Anmeldung frisch abfragen; der Waechter oben leitet danach um. */
  onMount(() => {
    const zurueckGeholt = (e) => { if (e.persisted) fetchMe(); };
    window.addEventListener('pageshow', zurueckGeholt);
    return () => window.removeEventListener('pageshow', zurueckGeholt);
  });

  /* Abgemeldet wird eine geschuetzte Seite gar nicht erst gezeichnet — sonst
     blitzen bis zur Weiterleitung ihre Fehlermeldungen auf. */
  let inhaltErlaubt = $derived(user.loggedIn || istOffen($page.url.pathname));

  async function logout() {
    closeMenu();
    dock.offen = false;
    await doLogout();
    goto('/login', { replaceState: true });
  }

  function closeMenu() { menuOpen = false; kontoOffen = false; }

  /* Beide Menues schliessen beim Seitenwechsel — auch bei Zurueck im
     Browser, wo kein Klick auf einen Eintrag vorausging. */
  $effect(() => {
    void $page.url.pathname;
    menuOpen = false;
    kontoOffen = false;
  });

  /* Namensmenue: ein Klick daneben oder Escape schliesst es. */
  $effect(() => {
    if (!kontoOffen) return;
    const daneben = (e) => { if (kontoBereich && !kontoBereich.contains(e.target)) kontoOffen = false; };
    const taste = (e) => {
      if (e.key !== 'Escape') return;
      kontoOffen = false;
      kontoBereich?.querySelector('.konto-knopf')?.focus();
    };
    document.addEventListener('pointerdown', daneben);
    document.addEventListener('keydown', taste);
    return () => {
      document.removeEventListener('pointerdown', daneben);
      document.removeEventListener('keydown', taste);
    };
  });

  const anfangsbuchstabe = $derived((user.displayName || '?').trim().charAt(0).toUpperCase() || '?');
  const aufKonto = $derived($page.url.pathname.startsWith('/konto') || $page.url.pathname.startsWith('/admin'));
  const aufChat = $derived($page.url.pathname.startsWith('/chat'));

  /* Die Startseite beginnt mit einem randlosen Hero. Damit das Bild bis unter
     die Leiste laeuft, schwebt sie dort ueber dem Inhalt statt ihn nach unten
     zu schieben. Alle anderen Seiten behalten die feste Leiste. */
  let ueberlagernd = $derived($page.url.pathname === '/');
  /* Admin-Seiten fuer Personen ohne Admin-Rechte: ein Hinweis statt der
     stillen Umleitung auf die Startseite (Testbericht 12/2026). Die Seiten
     selbst leiten bei 401/403 weiterhin um - das hier faengt den Normalfall
     ab, bevor sie laden. */
  let nurFuerAdmins = $derived(user.loggedIn && !user.isAdmin
                               && $page.url.pathname.startsWith('/admin'));
  /* Suche im Kopf auf jeder Seite ausser den Film- und Serienlisten: die
     haben direkt ueber der Liste ein eigenes Feld, das zugleich filtert.
     Bis 12/2026 gab es sie nur auf der Startseite (Testbericht). */
  let mitSuche = $derived(!['/movies', '/series'].includes($page.url.pathname));

  /* Der Assistent zeigt wie die Anmeldung keine Leiste: nach Schritt 1 ist
     man zwar angemeldet, die Links fuehrten aber auf Seiten, die ohne
     Bibliothek leer sind — und weg vom Assistenten. */
  let ohneLeiste = $derived(istSetup($page.url.pathname));

  /* Abspann mit der Quellenangabe fuer TMDB. Pflicht nach den TMDB-API-
     Nutzungsbedingungen (Abschnitt 3 "Attribution"): TMDB-Logo plus
     Hinweis, im "About"- oder "Credits"-Bereich der Anwendung (TMDB-FAQ).
     Eine eigene Ueber-Seite gibt es nicht, also ein Abspann unter jeder
     Seite, die auch die Leiste hat.

     Immer, nicht nur bei eingetragenem TMDB-Token: weder /api/setup/status
     noch /api/app-info sagen, ob TMDB eingerichtet ist, und nach dem
     Entfernen des Tokens zeigt die Startseite die zwischengespeicherten
     TMDB-Titel weiter an.

     Nicht im Chat: der fuellt das Fenster genau bis zur Unterkante
     (100dvh minus Leiste), ein Abspann darunter braechte die Bildlaufleiste
     zurueck, die dort eigens entfernt wurde. Anmeldung und Assistent zeigen
     keine TMDB-Daten und haben schon keine Leiste. */
  let mitAbspann = $derived(user.loggedIn && !ohneLeiste && !$page.url.pathname.startsWith('/chat'));

  /* Das Chat-Fenster (Bild im Bild) gibt es auf jeder Seite mit Leiste,
     ausser im grossen Chat selbst — dort waere es dasselbe Gespraech zweimal. */
  let mitChatFenster = $derived(user.loggedIn && !ohneLeiste && !aufChat);

  /* Einmal nach "Gemeinsam schauen" fragen: nur angemeldet, solange noch
     keine Entscheidung gefallen ist, nur wenn es andere Konten gibt, und
     nicht auf /together selbst — dort steht die Erklaerung ohnehin. */
  let mitGemeinsamHinweis = $derived(user.loggedIn && !ohneLeiste && !user.gemeinsamGefragt
    && user.gemeinsamAndere && !$page.url.pathname.startsWith('/together'));

  /* "Gemeinsam gesehen": jemand hat einen Film als gemeinsam gesehen
     markiert, und die Person soll gefragt oder benachrichtigt werden.
     Nie zusammen mit dem Hinweis oben (der kommt nur vor der Entscheidung,
     Nachfragen gibt es nur fuer Mitmachende). */
  let mitGesehenFrage = $derived(user.loggedIn && !ohneLeiste && user.gesehenOffen > 0
    && !mitGemeinsamHinweis);

  /* Einladung zu einer Wisch-/Veto-Runde: nur fuer Mitmachende, nicht auf
     /together (dort steht die Liste) und nie zusammen mit den Fenstern oben. */
  let mitRundenHinweis = $derived(user.loggedIn && !ohneLeiste && user.gemeinsam
    && !$page.url.pathname.startsWith('/together') && !mitGemeinsamHinweis && !mitGesehenFrage);

  /* Noch kein Abgleich mit Jellyfin (z. B. scheiterte er bei der ersten
     Anmeldung): bis dahin zeigt das Backend keinen Titel, damit nichts
     auftaucht, was fuer das Konto gesperrt ist (sichtbarkeit.py). Ohne
     Hinweis saehe das wie eine kaputte App aus. Alle 20 s nachfragen — jede
     Nachfrage stoesst den Abgleich im Backend erneut an (hoechstens einmal
     pro Minute) —, und sobald er geklappt hat, die Seite neu laden, damit
     sie ihre Inhalte holt. Nicht im Assistenten: der laedt nie von selbst.

     Eigene Abfrage statt fetchMe(): fetchMe meldet bei jedem Fehler ab, und
     ein kurzer 502 (Container startet neu, NAS haengt) schickte sonst mitten
     im Warten zur Anmeldung. Hier zaehlt nur ein klares "nicht angemeldet";
     alles andere wird beim naechsten Mal neu versucht. */
  let mitAbgleichHinweis = $derived(user.loggedIn && !ohneLeiste && user.abgleichAusstehend);
  let abgleichText = $derived(
    user.abgleichTypen.length === 1 && user.abgleichTypen[0] === 'series' ? t('layout.abgleichSerien')
    : user.abgleichTypen.length === 1 && user.abgleichTypen[0] === 'movie' ? t('layout.abgleichFilme')
    : t('layout.abgleichAusstehend'));
  $effect(() => {
    if (!mitAbgleichHinweis) return;
    const timer = setInterval(async () => {
      let d;
      try {
        const r = await fetch('/api/auth/me');
        if (!r.ok) return;
        d = await r.json();
      } catch {
        return;
      }
      if (!d.logged_in) { await fetchMe(); return; }   // wirklich abgemeldet: der Waechter leitet um
      const typen = Array.isArray(d.abgleich_typen) ? d.abgleich_typen : [];
      // Fertig - oder wenigstens ein Typ dazugekommen (z. B. Filme da, Serien
      // noch nicht): neu laden, damit die Seite die neuen Titel holt.
      if (!d.abgleich_ausstehend || typen.length < user.abgleichTypen.length) { location.reload(); return; }
      user.abgleichTypen = typen;
    }, 20000);
    return () => clearInterval(timer);
  });
</script>

{#if ready}
  {#if user.loggedIn && !ohneLeiste}
    <a class="skip-link" href="#inhalt">{t('layout.zumInhalt')}</a>
    <nav class="topbar" class:ueber={ueberlagernd}>
      <a href="/" class="brand" onclick={closeMenu}>
        <img src="/cinematek_logo_128.png" alt="" class="brand-mark" />
        <span class="brand-text">CinematekAI</span>
      </a>
      <div class="nav-links" id="hauptmenue" class:open={menuOpen}>
        <a href="/" class="nav-link" class:active={$page.url.pathname === '/'} onclick={closeMenu}>{t('layout.home')}</a>
        <a href="/movies" class="nav-link" class:active={$page.url.pathname.startsWith('/movies') || $page.url.pathname.startsWith('/movie/')} onclick={closeMenu}>{t('layout.filme')}</a>
        <a href="/series" class="nav-link" class:active={$page.url.pathname.startsWith('/series')} onclick={closeMenu}>{t('layout.serien')}</a>
        <a href="/discover" class="nav-link" class:active={$page.url.pathname.startsWith('/discover')} onclick={closeMenu}>{t('layout.discover')}</a>
        <a href="/together" class="nav-link" class:active={$page.url.pathname.startsWith('/together')} onclick={closeMenu}>{t('layout.gemeinsam')}</a>
        <a href="/bewerten" class="nav-link" class:active={$page.url.pathname.startsWith('/bewerten') || $page.url.pathname.startsWith('/favorites')} onclick={closeMenu}>{t('layout.bewerten')}</a>
        {#if mitSuche}
          <div class="such-slot"><SearchBar /></div>
        {/if}
      </div>
      <div class="werkzeuge">
        <!-- ✦ oeffnet das Chat-Fenster auf jeder Seite. Bis 12/2026 standen
             "Chat" in der Leiste und ein runder ✦-Knopf unten rechts auf der
             Startseite nebeneinander — zwei Wege zu einem Gespraech. -->
        {#if aufChat}
          <a href="/chat" class="ki-knopf aktiv" aria-current="page" title={t('layout.assistent')}>
            <span class="ki-zeichen" aria-hidden="true">✦</span><span class="ki-text">{t('layout.assistent')}</span>
          </a>
        {:else}
          <button type="button" class="ki-knopf" class:aktiv={dock.offen}
                  aria-expanded={dock.offen} aria-label={t('layout.assistentOeffnen')}
                  title={t('layout.assistentOeffnen')}
                  onclick={(e) => { closeMenu(); dockUmschalten(e.currentTarget); }}>
            <span class="ki-zeichen" aria-hidden="true">✦</span><span class="ki-text">{t('layout.assistent')}</span>
          </button>
        {/if}

        <div class="konto" bind:this={kontoBereich}>
          <button type="button" class="konto-knopf" class:active={aufKonto}
                  aria-expanded={kontoOffen} aria-controls="kontomenue"
                  aria-label={t('layout.kontoMenue', { name: user.displayName })}
                  onclick={() => { menuOpen = false; kontoOffen = !kontoOffen; }}>
            <span class="avatar" aria-hidden="true">{anfangsbuchstabe}{#if user.isAdmin && user.kiWarnung}<span class="warnpunkt"></span>{/if}</span>
            <span class="name-text">{user.displayName}</span>
            <span class="pfeil" aria-hidden="true">▾</span>
          </button>
          {#if user.isAdmin && user.kiWarnung}<span class="sr-only">{t('layout.kiWarnung')}</span>{/if}
          {#if kontoOffen}
            <div class="konto-menue" id="kontomenue">
              <p class="konto-name">{user.displayName}</p>
              <a href="/konto" class="konto-eintrag" class:active={$page.url.pathname.startsWith('/konto')}
                 onclick={closeMenu}>{t('konto.titel')}</a>
              {#if user.isAdmin}
                <a href="/admin" class="konto-eintrag" class:active={$page.url.pathname.startsWith('/admin')}
                   onclick={closeMenu} title={user.kiWarnung ? t('layout.kiWarnung') : undefined}>
                  <span>{t('layout.admin')}</span>
                  {#if user.kiWarnung}<span class="warnpunkt" aria-hidden="true"></span><span class="sr-only">{t('layout.kiWarnung')}</span>{/if}
                </a>
              {/if}
              <div class="konto-eintrag sprache">
                <span>{t('allgemein.sprache')}</span>
                <SprachWahl kompakt />
              </div>
              <hr />
              <button type="button" class="konto-eintrag" onclick={logout}>{t('layout.logout')}</button>
            </div>
          {/if}
        </div>

        <button class="hamburger" class:offen={menuOpen} aria-label={t('layout.menue')}
                aria-expanded={menuOpen} aria-controls="hauptmenue"
                onclick={() => { kontoOffen = false; menuOpen = !menuOpen; }}>
          <span></span><span></span><span></span>
        </button>
      </div>
    </nav>
  {/if}
  {#if mitAbgleichHinweis}
    <div class="abgleich-hinweis" class:unter-leiste={ueberlagernd} role="status">
      {abgleichText}
    </div>
  {/if}
  {#if inhaltErlaubt && nurFuerAdmins}
    <main id="inhalt">
      <NichtGefunden titel={t('layout.nurAdminsTitel')} text={t('layout.nurAdminsText')}
                     listeHref="/konto" listeText={t('layout.meinKonto')} />
    </main>
  {:else if inhaltErlaubt}
    {@render children()}
  {:else}
    <div style="color:var(--text-muted); padding:40px; text-align:center; font-family:var(--font-ui)">{t('layout.laden')}</div>
  {/if}
  {#if mitGemeinsamHinweis}<GemeinsamHinweis />{/if}
  {#if mitGesehenFrage}<GesehenFrage />{/if}
  {#if mitRundenHinweis}<RundenHinweis />{/if}
  {#if mitChatFenster}<ChatDock />{/if}
  <!-- Rueckfragen statt confirm() (lib/rueckfrage.svelte.js) -->
  <Rueckfrage />
  {#if mitAbspann}
    <!-- Logo: unveraenderte Datei "Alt short (blue)" von
         https://www.themoviedb.org/about/logos-attribution, lokal
         mitgeliefert wie die Schriften (keine Anfrage an fremde Server).
         12px hoch gegen 32px Bildmarke plus 24px Schriftzug oben — TMDB
         verlangt, dass ihr Logo weniger auffaellt als das der App. -->
    <footer class="abspann" aria-labelledby="abspann-titel">
      <h2 id="abspann-titel" class="abspann-titel">{t('layout.abspann')}</h2>
      <div class="abspann-zeile">
        <a class="abspann-logo" href="https://www.themoviedb.org" target="_blank"
           rel="noopener noreferrer" aria-label={t('layout.tmdbLink')}>
          <img src="/tmdb/tmdb-logo.svg" alt="TMDB" width="92" height="12" />
        </a>
        <p class="abspann-text">
          {t('layout.tmdbHinweis')}
          {#if t('layout.tmdbHinweisOriginal')}
            <span class="abspann-original" lang="en">{t('layout.tmdbHinweisOriginal')}</span>
          {/if}
        </p>
      </div>
      {#if backend.version}
        <!-- Version des laufenden Backends (aus /api/auth/me), nicht die beim
             Bauen: nach einem Update steht hier, was wirklich läuft. In beiden
             Sprachen gleich, nur Name und Nummer. -->
        <p class="abspann-version">CinematekAI {backend.version}</p>
      {/if}
    </footer>
  {/if}
{:else}
  <div style="color:var(--text-muted); padding:40px; text-align:center; font-family:var(--font-ui)">{t('layout.laden')}</div>
{/if}

<style>
  .skip-link {
    position: absolute; left: -9999px; top: 8px; z-index: 100;
    background: var(--accent); color: var(--bg); padding: 8px 14px;
    border-radius: 2px; font-size: 14px; text-decoration: none;
  }
  .skip-link:focus { left: 8px; }

  :global(body) {
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: var(--font-ui);
  }
  /* Die Hoehe wird als Variable veroeffentlicht, damit Seiten, die den Rest
     des Fensters fuellen wollen (der Chat), sie nicht raten muessen. Vorher
     stand dort 52px — tatsaechlich sind es 14 + 32 + 14 + 1 = 61px. */
  :global(:root) { --topbar-h: 61px; }
  /* 900px statt 720px: bei 768px (Tablet hochkant) passte die ausgeklappte
     Leiste nicht mehr — Menue und Logout ragten 29px ueber den Rand. */
  @media (max-width: 900px) { :global(:root) { --topbar-h: 57px; } }

  .topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 14px 28px;
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    position: relative;
  }
  .brand {
    display: flex; align-items: center; gap: 10px;
    font-family: var(--font-display);
    font-size: 24px; font-weight: 600; letter-spacing: 0.08em;
    color: var(--accent); text-decoration: none;
  }
  .brand-mark { width: 32px; height: 32px; object-fit: contain; }
  .brand-text { line-height: 1; }

  /* Ueberlagernde Variante: nur auf der Startseite. Der Verlauf haelt die
     Beschriftung lesbar, solange das Backdrop dahinter hell ist. */
  .topbar.ueber {
    position: fixed; inset: 0 0 auto 0; z-index: 100;
    background: linear-gradient(180deg, rgba(8, 8, 10, 0.92), rgba(8, 8, 10, 0));
    border-bottom: 0;
    backdrop-filter: blur(10px);
    -webkit-backdrop-filter: blur(10px);
  }
  /* Der Farbton der Marke soll auch ueber hellen Szenen stehen. */
  .topbar.ueber .brand { text-shadow: 0 2px 10px rgba(0, 0, 0, 0.8); }
  .topbar.ueber .nav-link { text-shadow: 0 1px 6px rgba(0, 0, 0, 0.7); }


  /* Hinweis "Abgleich steht aus". Auf der Startseite schwebt die Leiste
     ueber dem Inhalt, der Hinweis rueckt dort um ihre Hoehe nach unten. */
  .abgleich-hinweis {
    padding: 12px 28px;
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    border-left: 3px solid var(--accent);
    color: var(--text-muted);
    font-size: 14px; line-height: 1.5;
  }
  .abgleich-hinweis.unter-leiste { padding-top: calc(var(--topbar-h) + 12px); }
  @media (max-width: 900px) {
    .abgleich-hinweis { padding-left: 16px; padding-right: 16px; }
  }

  /* Leiste seit 12/2026: links die sechs Bereiche (auf der Startseite
     rechtsbuendig die Suche), rechts ✦ und das Namensmenue. Auf schmalen
     Schirmen klappen nur die Bereiche samt Suche ins Menue; ✦ und Name
     bleiben in der Leiste. */
  .nav-links {
    flex: 1; min-width: 0;
    display: flex; align-items: center; gap: 22px; margin-left: 40px;
  }
  .such-slot { margin-left: auto; }
  .werkzeuge { display: flex; align-items: center; gap: 10px; margin-left: 14px; flex: none; }

  .nav-link {
    color: var(--text-muted); text-decoration: none; font-size: 14px;
    letter-spacing: 0.03em; transition: color 0.15s; white-space: nowrap;
  }
  .nav-link:hover { color: var(--text); }
  /* Aktiv: helle Schrift, goldener Strich. Gold als Flaeche bleibt dem
     Abspielen, der KI und der Passung vorbehalten. */
  .nav-link.active {
    color: var(--text);
    box-shadow: inset 0 -2px 0 var(--accent);
    padding-bottom: 4px;
  }
  /* Das KI-Hauptmodell scheitert gerade in Folge (nur Admins, /auth/me). */
  .warnpunkt {
    display: inline-block; width: 8px; height: 8px; margin-left: 5px;
    border-radius: 50%; background: var(--danger, #e5484d); vertical-align: 2px;
  }

  /* ✦ — der Assistent ist KI, also darf er Gold tragen (als Rand). */
  .ki-knopf {
    display: inline-flex; align-items: center; gap: 7px;
    height: 32px; padding: 0 14px; box-sizing: border-box;
    border-radius: var(--r-full); border: 1px solid var(--gold-ring);
    background: var(--gold-wash); color: var(--gold-bright);
    font-family: var(--font-ui); font-size: 13px; font-weight: 500;
    text-decoration: none; cursor: pointer; white-space: nowrap;
    transition: background var(--dur-fast) var(--ease), border-color var(--dur-fast) var(--ease);
  }
  .ki-knopf:hover { background: rgba(200, 169, 110, 0.16); color: var(--gold-bright); }
  .ki-knopf.aktiv { background: rgba(200, 169, 110, 0.2); border-color: var(--accent); }
  .ki-zeichen { font-size: 14px; line-height: 1; }

  .konto { position: relative; }
  .konto-knopf {
    display: inline-flex; align-items: center; gap: 8px;
    height: 32px; padding: 0 6px 0 2px; border: 0; border-radius: var(--r-full);
    background: transparent; color: var(--text-muted); cursor: pointer;
    font-family: var(--font-ui); font-size: 13px;
  }
  .konto-knopf:hover, .konto-knopf[aria-expanded='true'] { color: var(--text); }
  .konto-knopf.active .avatar { box-shadow: 0 0 0 2px var(--gold-ring); }
  .avatar {
    position: relative; width: 28px; height: 28px; border-radius: 50%; flex: none;
    display: grid; place-items: center;
    background: var(--layer-4); color: var(--text); font-weight: 600; font-size: 13px;
  }
  /* Der rote Punkt sitzt auf dem Namen, solange das Menue zu ist. */
  .avatar .warnpunkt {
    position: absolute; top: -2px; right: -2px; margin: 0;
    box-shadow: 0 0 0 2px var(--surface);
  }
  .pfeil { font-size: 10px; }

  .konto-menue {
    position: absolute; top: calc(100% + 10px); right: 0; z-index: 120;
    width: 248px; box-sizing: border-box; padding: 6px;
    background: var(--layer-2); border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: var(--r-md); box-shadow: var(--elev-3);
  }
  .konto-name {
    margin: 0; padding: 8px 12px 6px; font-size: 12px; color: var(--text-dim);
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .konto-eintrag {
    display: flex; align-items: center; justify-content: space-between; gap: var(--s-3);
    width: 100%; min-height: 40px; box-sizing: border-box; padding: 0 12px;
    border: 0; border-radius: var(--r-sm); background: transparent;
    color: var(--text); font-family: var(--font-ui); font-size: 14px;
    text-decoration: none; text-align: left; cursor: pointer;
  }
  a.konto-eintrag:hover, button.konto-eintrag:hover, .konto-eintrag.active {
    background: var(--layer-3); color: var(--text);
  }
  .konto-eintrag.sprache { cursor: default; }
  .konto-menue hr { border: 0; border-top: 1px solid rgba(255, 255, 255, 0.07); margin: 4px 0; }

  .hamburger {
    display: none; background: transparent; border: 0; cursor: pointer;
    width: 32px; height: 32px; padding: 6px; flex-direction: column;
    justify-content: space-between; box-sizing: border-box;
  }
  .hamburger span {
    display: block; height: 2px; background: var(--accent); border-radius: 1px;
    transition: transform var(--dur-fast) var(--ease), opacity var(--dur-fast) var(--ease);
  }
  /* Offen wird aus den drei Strichen ein X, sonst sah man nicht, wie das
     Menue wieder zugeht. 20px Innenhoehe: die Striche liegen bei 0, 9 und
     18px, die aeusseren ruecken also je 9px zur Mitte. */
  .hamburger.offen span:nth-child(1) { transform: translateY(9px) rotate(45deg); }
  .hamburger.offen span:nth-child(2) { opacity: 0; }
  .hamburger.offen span:nth-child(3) { transform: translateY(-9px) rotate(-45deg); }
  @media (prefers-reduced-motion: reduce) {
    .hamburger span { transition: none; }
  }

  /* Laptop-Breiten: Name und das Wort "Assistent" fallen weg, die Abstaende
     werden enger. Gemessen am 11.10.2026: bei 1024 px lag die alte Leiste
     275 px ausserhalb des Fensters. */
  @media (min-width: 901px) and (max-width: 1240px) {
    .nav-links { gap: 14px; margin-left: 20px; }
    .topbar { padding: 14px 20px; }
    .name-text, .ki-text { display: none; }
    .ki-knopf { width: 32px; padding: 0; justify-content: center; }
  }

  @media (max-width: 900px) {
    .topbar { padding: 12px 16px; }
    .brand { font-size: 20px; }
    .hamburger { display: flex; }
    .name-text, .ki-text { display: none; }
    .ki-knopf { width: 36px; height: 36px; padding: 0; justify-content: center; }
    .konto-knopf { height: 36px; }
    .nav-links {
      display: none; position: absolute; top: 100%; left: 0; right: 0; margin: 0;
      flex-direction: column; align-items: stretch;
      background: var(--surface); border-bottom: 1px solid var(--border);
      padding: 12px 16px; gap: 14px; z-index: 50;
    }
    .nav-links.open { display: flex; }
    /* Im Klappmenue fluchtet die Suche mit den Links statt eingerueckt zu
       stehen, und sie nimmt die volle Breite (SearchBar ab 900px). */
    .such-slot { margin-left: 0; width: 100%; }
    .nav-link { min-height: 44px; display: flex; align-items: center; }
    .nav-link.active { box-shadow: inset 3px 0 0 var(--accent); padding: 0 0 0 12px; }
    .konto-eintrag { min-height: 44px; }
  }

  /* Abspann. Leise wie die Datenstand-Zeile der Startseite: kleine Schrift in
     --text-dim (5,42:1 auf --bg, AA). Seitenrand wie die Reihen der
     Startseite (48px, schmal 16px), damit Logo und Text mit ihnen fluchten. */
  .abspann {
    margin-top: var(--s-5);
    padding: var(--s-5) var(--s-7) var(--s-6);
    border-top: 1px solid var(--border);
    font-family: var(--font-ui); color: var(--text-dim);
  }
  /* Ueberschrift im Stil der Archiv-Reihen (Versalien, gesperrt), nur
     kleiner. Ueberschreibt die Serifen-Vorgabe fuer h2 aus theme.css. */
  .abspann-titel {
    margin: 0 0 var(--s-2);
    font-family: var(--font-ui); font-size: 11px; font-weight: 500;
    letter-spacing: 0.14em; text-transform: uppercase; color: var(--text-muted);
  }
  .abspann-zeile {
    display: flex; flex-wrap: wrap; align-items: flex-start;
    gap: var(--s-2) var(--s-4);
  }
  /* 6px Polster oben und unten machen die Klickflaeche 24px hoch
     (WCAG 2.5.8), ohne das Logo selbst zu vergroessern; -3px oben setzt es
     mittig auf die erste Textzeile (18px hoch). Nur die Hoehe wird gesetzt:
     Farbe und Seitenverhaeltnis darf man laut TMDB nicht aendern. */
  .abspann-logo {
    flex: none; display: block; padding: 6px 0; margin-top: -3px;
    border-radius: 2px;
  }
  .abspann-logo img { display: block; height: 12px; width: auto; }
  .abspann-text {
    flex: 1 1 260px; max-width: var(--lese);
    margin: 0; font-size: 12px; line-height: 1.5;
  }
  .abspann-original { display: block; margin-top: 2px; font-size: 11px; font-style: italic; }
  /* Noch leiser als der Hinweis darüber: eine Zeile für Fehlerberichte, kein
     Inhalt. Dieselbe Farbe, damit der Kontrast (AA) erhalten bleibt. */
  .abspann-version {
    margin: var(--s-3) 0 0;
    font-size: 11px; letter-spacing: 0.04em;
  }

  /* viewport-fit=cover (app.html): ohne den sicheren Bereich laege die
     letzte Zeile auf dem iPhone unter dem Home-Balken. */
  @media (max-width: 820px) {
    .abspann {
      padding: var(--s-4) var(--s-4) calc(var(--s-5) + env(safe-area-inset-bottom, 0px));
    }
  }
</style>
