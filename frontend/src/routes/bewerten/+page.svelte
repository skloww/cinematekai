<script>
  /* Bewerten: ein Titel nach dem anderen, drei Antworten wie bei Netflix
     (Nicht meins 2 · Mag ich 8 · Liebe ich 10 + Favorit) plus "Kenne ich
     nicht"/"Ueberspringen". Daneben "Meine Bewertungen" als Uebersicht mit
     Filtern — das ist zugleich die Favoritenliste.

     Den Stapel stellt das Backend zusammen (bewerten.py): er richtet sich
     nach den bisherigen Antworten, deshalb holt die Seite immer nur ein paar
     Karten im Voraus und schickt mit, was in dieser Runde schon gezeigt oder
     als unbekannt beantwortet wurde. */
  import { onMount, onDestroy } from 'svelte';
  import { page } from '$app/stores';
  import { goto } from '$app/navigation';
  import PosterCard from '$lib/components/PosterCard.svelte';
  import { t, genre, datum } from '$lib/i18n.svelte.js';
  import { api } from '$lib/api.js';
  import { user } from '$lib/auth.svelte.js';

  const MODI = ['kennst', 'gesehen', 'serien'];
  const START_ZIEL = 25;          // bewerten.SCHNELLSTART_ANZAHL
  const VORRAT = 3;               // ab so wenigen Karten nachladen
  const ANTWORT_WERT = { nicht_meins: 2, mag_ich: 8, liebe_ich: 10 };

  function ausUrl(name, erlaubt, vorgabe) {
    const v = $page.url.searchParams.get(name);
    return erlaubt.includes(v) ? v : vorgabe;
  }

  let ansicht = $state(ausUrl('ansicht', ['stapel', 'meine', 'ausgeblendet'], 'stapel'));
  let modus = $state(ausUrl('modus', [...MODI, 'start'], 'kennst'));

  // ---------------------------------------------------------------- Stapel
  let karten = $state([]);        // karten[0] ist die aktuelle
  let rest = $state(0);           // wie viele noch offen sind (Zaehler)
  let ende = $state(false);       // das Backend hat nichts mehr nachgeliefert
  let laedt = $state(true);
  let holt = false;
  let fehler = $state('');
  let verlauf = $state([]);       // [{karte, art: 'antwort'|'weiter', auftrag, unbekannt}]
  let beantwortet = $state(0);    // Antworten in dieser Runde (Quick Start)
  let gesperrt = $state(false);   // waehrend die Karte hinausfliegt
  let raus = $state(null);        // 'links' | 'rechts' | 'oben' | 'unten'
  let toast = $state('');
  let toastTimer = null;
  let gesehenGemeldet = false;
  let runde = 0;                  // verwirft Antworten aus einem frueheren Modus
  const weiter = new Set();       // in dieser Runde uebersprungen

  const aktuell = $derived(karten[0] ?? null);
  const fertig = $derived(!laedt && !fehler && (karten.length === 0 && ende
                                                || (modus === 'start' && beantwortet >= START_ZIEL)));
  const leer = $derived(fertig && verlauf.length === 0);
  const kenntFrage = $derived(modus === 'kennst' || modus === 'start');
  // "Kenne ich nicht" passt nur zu Filmen, die hier noch nicht gesehen sind.
  const weiterText = $derived(aktuell && kenntFrage && aktuell.typ === 'movie' && !aktuell.played
                              ? t('bewerten.kenneNicht') : t('bewerten.ueberspringen'));

  /* "Kenne ich nicht" merkt sich der Browser eine Weile — sonst stuende
     beim naechsten Besuch wieder dieselbe Reihe unbekannter Filme vorn
     (die Reihenfolge ist je Konto fest, siehe bewerten._streuung). */
  const UNBEKANNT_TAGE = 60;
  const UNBEKANNT_MAX = 120;
  const speicherName = () => `cinematekai.bewerten.unbekannt.${user.userId ?? 'x'}`;

  function unbekanntLesen() {
    try {
      const roh = JSON.parse(localStorage.getItem(speicherName()) || '[]');
      const grenze = Date.now() - UNBEKANNT_TAGE * 86400000;
      return Array.isArray(roh) ? roh.filter((e) => e && e.id && e.t > grenze) : [];
    } catch { return []; }
  }
  function unbekanntSchreiben(liste) {
    try { localStorage.setItem(speicherName(), JSON.stringify(liste.slice(-UNBEKANNT_MAX))); }
    catch { /* privater Modus: dann eben nur fuer diese Runde */ }
  }
  let unbekannt = $state([]);

  function zeigeToast(text) {
    toast = text;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toast = ''; }, 3200);
  }

  async function nachladen() {
    if (holt || ende) return;
    holt = true;
    const meineRunde = runde;
    const ohne = [...karten.map((k) => k.id), ...weiter, ...unbekannt.map((e) => e.id)];
    const q = new URLSearchParams({ modus, n: '10' });
    if (ohne.length) q.set('ohne', [...new Set(ohne)].join(','));
    if (unbekannt.length) q.set('unbekannt', unbekannt.map((e) => e.id).join(','));
    const r = await api(`/api/bewerten/stapel?${q}`);
    holt = false;
    if (meineRunde !== runde) return;
    laedt = false;
    if (!r.ok) { fehler = r.fehler; return; }
    const da = new Set(karten.map((k) => k.id));
    const neu = (r.daten.karten || []).filter((k) => !da.has(k.id));
    // Das Backend zaehlt ohne die Karten, die hier schon im Vorrat liegen.
    rest = (r.daten.rest ?? 0) + karten.length;
    karten = [...karten, ...neu];
    if (neu.length === 0) ende = true;
  }

  function neueRunde() {
    runde += 1;
    karten = [];
    verlauf = [];
    weiter.clear();
    beantwortet = 0;
    rest = 0;
    ende = false;
    fehler = '';
    laedt = true;
    raus = null;
    gesperrt = false;
    holt = false;
    nachladen();
  }

  function urlSetzen() {
    const q = new URLSearchParams();
    if (ansicht !== 'stapel') q.set('ansicht', ansicht);
    else if (modus !== 'kennst') q.set('modus', modus);
    const s = q.toString();
    goto(`/bewerten${s ? `?${s}` : ''}`, { replaceState: true, noScroll: true, keepFocus: true });
  }

  function modusWaehlen(m) {
    if (m === modus && ansicht === 'stapel') return;
    modus = m;
    ansicht = 'stapel';
    urlSetzen();
    neueRunde();
  }

  function ansichtWaehlen(a) {
    if (a === ansicht) return;
    ansicht = a;
    urlSetzen();
    if (a === 'meine') meineLaden();
    else if (a === 'ausgeblendet') ausgeblendetLaden();
    else if (karten.length === 0 && !ende) neueRunde();
  }

  /* Die Karte fliegt sofort hinaus, die Antwort laeuft im Hintergrund.
     Rueckgaengig wartet auf sie (auftrag), weil es ihr Token braucht. */
  function weg(richtung, danach) {
    if (!aktuell || gesperrt) return;
    gesperrt = true;
    raus = richtung;
    setTimeout(() => {
      danach();
      raus = null;
      gesperrt = false;
      if (karten.length <= VORRAT) nachladen();
    }, 200);
  }

  function antworten(antwort) {
    const karte = aktuell;
    if (!karte) return;
    const meineRunde = runde;
    const gesehen = kenntFrage && karte.typ === 'movie' && !karte.played;
    const auftrag = api('/api/bewerten/antwort', {
      method: 'POST', body: { id: karte.id, typ: karte.typ, antwort, gesehen },
    }).then((r) => {
      if (!r.ok) {
        if (meineRunde === runde) {
          // Nicht gespeichert: Karte zurueck nach vorn, Eintrag aus dem Verlauf.
          verlauf = verlauf.filter((v) => v.auftrag !== auftrag);
          if (!karten.some((k) => k.id === karte.id)) karten = [karte, ...karten];
          beantwortet = Math.max(0, beantwortet - 1);
          rest += 1;
        }
        zeigeToast(t('bewerten.fehlerText', { text: r.fehler }));
        return null;
      }
      if (!r.daten.jellyfin_ok) zeigeToast(t('bewerten.jellyfinFehler'));
      else if (r.daten.als_gesehen_markiert && !gesehenGemeldet) {
        gesehenGemeldet = true;
        zeigeToast(t('bewerten.alsGesehen'));
      }
      return r.daten.token;
    });
    const richtung = antwort === 'nicht_meins' ? 'links' : antwort === 'mag_ich' ? 'rechts' : 'oben';
    weg(richtung, () => {
      verlauf = [...verlauf, { karte, art: 'antwort', auftrag }];
      karten = karten.slice(1);
      beantwortet += 1;
      rest = Math.max(0, rest - 1);
    });
  }

  function ueberspringen() {
    const karte = aktuell;
    if (!karte) return;
    const istUnbekannt = kenntFrage && karte.typ === 'movie' && !karte.played;
    weg('unten', () => {
      if (istUnbekannt) {
        unbekannt = [...unbekannt.filter((e) => e.id !== karte.id), { id: karte.id, t: Date.now() }];
        unbekanntSchreiben(unbekannt);
      } else {
        weiter.add(karte.id);
      }
      verlauf = [...verlauf, { karte, art: 'weiter', unbekannt: istUnbekannt }];
      karten = karten.slice(1);
      rest = Math.max(0, rest - 1);
    });
  }

  async function rueckgaengig() {
    if (gesperrt || verlauf.length === 0) return;
    const letzter = verlauf[verlauf.length - 1];
    gesperrt = true;
    try {
      if (letzter.art === 'antwort') {
        const token = await letzter.auftrag;
        if (token) {
          const r = await api('/api/bewerten/rueckgaengig', { method: 'POST', body: { token } });
          if (!r.ok) { zeigeToast(t('bewerten.undoFehler', { text: r.fehler })); return; }
          if (r.daten.gesehen_zurueck === false) zeigeToast(t('bewerten.undoGesehenFehler'));
          else if (!r.daten.jellyfin_ok) zeigeToast(t('bewerten.jellyfinFehler'));
        }
        beantwortet = Math.max(0, beantwortet - 1);
      } else if (letzter.unbekannt) {
        unbekannt = unbekannt.filter((e) => e.id !== letzter.karte.id);
        unbekanntSchreiben(unbekannt);
      } else {
        weiter.delete(letzter.karte.id);
      }
      verlauf = verlauf.filter((v) => v !== letzter);
      karten = [letzter.karte, ...karten.filter((k) => k.id !== letzter.karte.id)];
      rest += 1;
    } finally {
      gesperrt = false;
    }
  }

  // Tasten: ← Nicht meins, → Mag ich, ↑ Liebe ich, ↓/Leertaste weiter, ⌫ zurueck
  function taste(ev) {
    if (ansicht !== 'stapel' || ev.altKey || ev.ctrlKey || ev.metaKey) return;
    const ziel = ev.target?.tagName;
    if (ziel === 'INPUT' || ziel === 'TEXTAREA' || ziel === 'SELECT') return;
    const aufKnopf = ziel === 'BUTTON' || ziel === 'A';
    const k = ev.key;
    if (k === 'Backspace' || k === 'z' || k === 'Z') { ev.preventDefault(); rueckgaengig(); return; }
    if (!aktuell || fertig) return;
    if (k === 'ArrowLeft') { ev.preventDefault(); antworten('nicht_meins'); }
    else if (k === 'ArrowRight') { ev.preventDefault(); antworten('mag_ich'); }
    else if (k === 'ArrowUp') { ev.preventDefault(); antworten('liebe_ich'); }
    else if (k === 'ArrowDown' || (k === ' ' && !aufKnopf)) { ev.preventDefault(); ueberspringen(); }
  }

  // Wischen: links/rechts/oben antworten, unten weiter.
  let startX = 0, startY = 0;
  let dx = $state(0), dy = $state(0);
  let zieht = $state(false);
  const SCHWELLE = 90;
  const wischRichtung = $derived(
    !zieht ? null
      : Math.abs(dx) < 30 && Math.abs(dy) < 30 ? null
      : Math.abs(dy) > Math.abs(dx) ? (dy < 0 ? 'oben' : 'unten')
      : dx < 0 ? 'links' : 'rechts');

  function beruehrtStart(ev) {
    if (gesperrt || ev.touches.length !== 1) return;
    startX = ev.touches[0].clientX;
    startY = ev.touches[0].clientY;
    dx = 0; dy = 0;
    zieht = true;
  }
  function beruehrtZug(ev) {
    if (!zieht) return;
    dx = ev.touches[0].clientX - startX;
    dy = ev.touches[0].clientY - startY;
  }
  function beruehrtEnde() {
    if (!zieht) return;
    const r = wischRichtung;
    const weit = Math.max(Math.abs(dx), Math.abs(dy)) > SCHWELLE;
    zieht = false;
    dx = 0; dy = 0;
    if (!weit || !r) return;
    if (r === 'links') antworten('nicht_meins');
    else if (r === 'rechts') antworten('mag_ich');
    else if (r === 'oben') antworten('liebe_ich');
    else ueberspringen();
  }

  // ------------------------------------------------------ Meine Bewertungen
  let meine = $state([]);
  let meineLaedt = $state(false);
  let meineFehler = $state('');
  let filter = $state('alle');    // alle | liebe | mag | gehtso | nicht | favoriten
  let art = $state('alle');       // alle | movie | series
  const arbeitet = $state({});    // id -> true, solange eine Aenderung laeuft

  /* Eigene Wertungen koennen auch von frueher stammen (Sterne, Jellyfin):
     2/8/10 sind die drei Antworten, alles dazwischen ordnet die Stufe ein. */
  function stufe(w) {
    if (w == null) return null;
    if (w >= 9) return 'liebe';
    if (w >= 7) return 'mag';
    if (w >= 4) return 'gehtso';
    return 'nicht';
  }
  const STUFE_TEXT = { liebe: 'liebeIch', mag: 'magIch', gehtso: 'wertungGehtSo', nicht: 'nichtMeins' };
  const STUFE_ZEICHEN = { liebe: '♥︎', mag: '👍︎', gehtso: '≈', nicht: '👎︎' };

  function wertungText(w) {
    const s = stufe(w);
    if (!s) return t('bewerten.ohneWertung');
    const text = t(`bewerten.${STUFE_TEXT[s]}`);
    const genau = Object.values(ANTWORT_WERT).includes(Number(w));
    return genau ? text : `${text} · ${t('bewerten.wertungGenau', { w: Math.round(w * 10) / 10 })}`;
  }

  const gefiltert = $derived(meine.filter((m) =>
    (art === 'alle' || m.typ === art)
    && (filter === 'alle'
        || (filter === 'favoriten' ? m.favorite : stufe(m.user_rating) === filter))));

  async function meineLaden() {
    meineLaedt = true;
    meineFehler = '';
    const r = await api('/api/bewerten/meine');
    meineLaedt = false;
    if (!r.ok) { meineFehler = r.fehler; return; }
    meine = r.daten.items || [];
  }

  function eintragSetzen(id, felder) {
    meine = meine.map((m) => (m.id === id ? { ...m, ...felder } : m));
  }

  async function meineAntwort(m, antwort) {
    if (arbeitet[m.id]) return;
    arbeitet[m.id] = true;
    const r = await api('/api/bewerten/antwort', {
      method: 'POST', body: { id: m.id, typ: m.typ, antwort, gesehen: false },
    });
    arbeitet[m.id] = false;
    if (!r.ok) { zeigeToast(t('bewerten.fehlerText', { text: r.fehler })); return; }
    eintragSetzen(m.id, { user_rating: r.daten.user_rating, favorite: r.daten.favorite });
    if (!r.daten.jellyfin_ok) zeigeToast(t('bewerten.jellyfinFehler'));
  }

  async function meineEntfernen(m) {
    if (arbeitet[m.id]) return;
    arbeitet[m.id] = true;
    const r = await api('/api/bewerten/entfernen', { method: 'POST', body: { id: m.id, typ: m.typ } });
    arbeitet[m.id] = false;
    if (!r.ok) { zeigeToast(t('bewerten.fehlerText', { text: r.fehler })); return; }
    eintragSetzen(m.id, { user_rating: null });
    if (!r.daten.jellyfin_ok) zeigeToast(t('bewerten.jellyfinFehler'));
  }

  async function meineFavorit(m) {
    if (arbeitet[m.id]) return;
    arbeitet[m.id] = true;
    const an = !m.favorite;
    const r = await api('/api/bewerten/favorit', {
      method: 'POST', body: { id: m.id, typ: m.typ, favorite: an },
    });
    arbeitet[m.id] = false;
    if (!r.ok) { zeigeToast(t('bewerten.fehlerText', { text: r.fehler })); return; }
    eintragSetzen(m.id, { favorite: an });
    if (!r.daten.jellyfin_ok) zeigeToast(t('bewerten.jellyfinFehler'));
  }

  const detailLink = (k) => (k.typ === 'series' ? `/series/${k.id}` : `/movie/${k.id}`);

  /* Ausgeblendete Titel ("Nicht interessiert") zum Zurueckholen
     (Testbericht). Sie gehoeren zum Geschmack wie die Bewertungen, deshalb
     hier und nicht in den Einstellungen. */
  let ausgeblendet = $state([]);
  let ausgeblendetLaedt = $state(false);
  let ausgeblendetFehler = $state('');

  async function ausgeblendetLaden() {
    ausgeblendetLaedt = true;
    ausgeblendetFehler = '';
    const r = await api('/api/recommendations/dismissed');
    ausgeblendetLaedt = false;
    if (!r.ok) { ausgeblendetFehler = r.fehler; return; }
    ausgeblendet = r.daten.items || [];
  }

  async function einblenden(it) {
    if (arbeitet[it.movie_id]) return;
    arbeitet[it.movie_id] = true;
    const r = await api(`/api/recommendations/dismiss/${it.movie_id}`, { method: 'DELETE' });
    arbeitet[it.movie_id] = false;
    if (!r.ok) { zeigeToast(t('bewerten.fehlerText', { text: r.fehler })); return; }
    ausgeblendet = ausgeblendet.filter((x) => x.movie_id !== it.movie_id);
    zeigeToast(t('bewerten.wiederDa', { name: it.name }));
  }

  onMount(() => {
    unbekannt = unbekanntLesen();
    if (ansicht === 'meine') { laedt = false; meineLaden(); }
    else if (ansicht === 'ausgeblendet') { laedt = false; ausgeblendetLaden(); }
    else nachladen();
    window.addEventListener('keydown', taste);
  });
  onDestroy(() => {
    if (typeof window !== 'undefined') window.removeEventListener('keydown', taste);
    if (toastTimer) clearTimeout(toastTimer);
  });
</script>

<svelte:head><title>{t('bewerten.seitentitel')}</title></svelte:head>

<main id="inhalt" class:stapel={ansicht === 'stapel'}>
  <h1 class="sr-only">{t('bewerten.ueberschrift')}</h1>

  <div class="kopf">
    <div class="tabs" role="group" aria-label={t('bewerten.ansicht')}>
      <button class:active={ansicht === 'stapel'} aria-pressed={ansicht === 'stapel'}
              onclick={() => ansichtWaehlen('stapel')}>{t('bewerten.tabStapel')}</button>
      <button class:active={ansicht === 'meine'} aria-pressed={ansicht === 'meine'}
              onclick={() => ansichtWaehlen('meine')}>{t('bewerten.tabMeine')}</button>
      <button class:active={ansicht === 'ausgeblendet'} aria-pressed={ansicht === 'ausgeblendet'}
              onclick={() => ansichtWaehlen('ausgeblendet')}>{t('bewerten.tabAusgeblendet')}</button>
    </div>
  </div>

  {#if ansicht === 'stapel'}
    <div class="leiste">
      <div class="gruppe" role="group" aria-label={t('bewerten.modi')}>
        <button class:active={modus === 'kennst'} aria-pressed={modus === 'kennst'}
                onclick={() => modusWaehlen('kennst')}>{t('bewerten.modusKennst')}</button>
        <button class:active={modus === 'gesehen'} aria-pressed={modus === 'gesehen'}
                onclick={() => modusWaehlen('gesehen')}>{t('bewerten.modusGesehen')}</button>
        <button class:active={modus === 'serien'} aria-pressed={modus === 'serien'}
                onclick={() => modusWaehlen('serien')}>{t('bewerten.modusSerien')}</button>
      </div>
      <button class="schaerfen" class:active={modus === 'start'} aria-pressed={modus === 'start'}
              title={t('bewerten.modusStartTitel')}
              onclick={() => modusWaehlen('start')}>{t('bewerten.modusStart')}</button>
    </div>

    <p class="lead">
      {#if modus === 'start'}{t('bewerten.leadStart')}
      {:else if modus === 'gesehen'}{t('bewerten.leadGesehen')}
      {:else if modus === 'serien'}{t('bewerten.leadSerien')}
      {:else}{t('bewerten.leadKennst')}{/if}
      {kenntFrage ? t('bewerten.hinweisGesehen') : t('bewerten.hinweisJellyfin')}
    </p>

    {#if laedt}
      <p class="hinweis">{t('bewerten.laedt')}</p>
    {:else if fehler}
      <p class="hinweis fehler">{t('bewerten.fehlerText', { text: fehler })}</p>
      <div class="mitte"><button class="knopf" onclick={neueRunde}>{t('bewerten.nochmal')}</button></div>
    {:else if leer}
      <p class="hinweis">
        {#if modus === 'gesehen'}{t('bewerten.leerGesehen')}
        {:else if modus === 'serien'}{t('bewerten.leerSerien')}
        {:else if modus === 'start'}{t('bewerten.leerStart')}
        {:else}{t('bewerten.leerKennst')}{/if}
      </p>
    {:else if fertig}
      <div class="fertig">
        {#if modus === 'start'}
          <h2>{t('bewerten.startFertigTitel')}</h2>
          <p>{t('bewerten.startFertigText', { n: beantwortet })}</p>
        {:else}
          <h2>{t('bewerten.fertigTitel')}</h2>
          <p>{t('bewerten.fertigText')}</p>
        {/if}
        <div class="fertig-knoepfe">
          {#if modus === 'start'}
            <button class="knopf" onclick={() => modusWaehlen('kennst')}>{t('bewerten.weiterBewerten')}</button>
          {/if}
          <a class="knopf" href="/">{t('bewerten.zurStartseite')}</a>
          {#if verlauf.length}
            <button class="knopf leise" onclick={rueckgaengig}>↶ {t('bewerten.rueckgaengig')}</button>
          {/if}
        </div>
      </div>
    {:else if aktuell}
      <div class="stage">
        <div class="zaehler" aria-live="polite">
          {#if modus === 'start'}
            <span class="sr-only">{t('bewerten.fortschrittLabel', { n: beantwortet, von: START_ZIEL })}</span>
            <span aria-hidden="true">{t('bewerten.fortschritt', { n: beantwortet, von: START_ZIEL })}</span>
            <span class="balken" aria-hidden="true"><span style:width="{Math.min(100, beantwortet / START_ZIEL * 100)}%"></span></span>
          {:else}
            {t('bewerten.noch', { n: rest })}
          {/if}
        </div>

        <!-- Das Wischen ist eine Abkuerzung: dieselben Antworten liegen als
             Knoepfe darunter und auf den Pfeiltasten. -->
        <!-- svelte-ignore a11y_no_static_element_interactions -->
        <div
          class="card-wrap"
          class:raus-links={raus === 'links'}
          class:raus-rechts={raus === 'rechts'}
          class:raus-oben={raus === 'oben'}
          class:raus-unten={raus === 'unten'}
          style:transform={zieht ? `translate(${dx}px, ${dy}px) rotate(${dx * 0.04}deg)` : ''}
          ontouchstart={beruehrtStart}
          ontouchmove={beruehrtZug}
          ontouchend={beruehrtEnde}
          ontouchcancel={() => { zieht = false; dx = 0; dy = 0; }}
        >
          {#if wischRichtung}
            <div class="wischmarke {wischRichtung}">
              {wischRichtung === 'links' ? t('bewerten.wischNichtMeins')
                : wischRichtung === 'rechts' ? t('bewerten.wischMagIch')
                : wischRichtung === 'oben' ? t('bewerten.wischLiebeIch')
                : t('bewerten.wischWeiter')}
            </div>
          {/if}
          {#key aktuell.id}
            <article class="card">
              <div class="poster">
                <img src="/api{aktuell.poster_url}?w=500" alt="" draggable="false" />
              </div>
              <div class="info">
                <h2 class="title"><a href={detailLink(aktuell)}>{aktuell.name}</a></h2>
                <div class="sub">
                  {#if aktuell.year}{aktuell.year}{/if}
                  {#if aktuell.year && aktuell.runtime_min}<span class="dot">·</span>{/if}
                  {#if aktuell.runtime_min}{aktuell.runtime_min} min{/if}
                  {#if aktuell.rating}<span class="dot">·</span>★ {aktuell.rating.toFixed(1)}{/if}
                  {#if aktuell.typ === 'movie' && aktuell.played}
                    <span class="marke">{t('bewerten.markeGesehen')}</span>
                  {:else if aktuell.typ === 'series' && aktuell.state === 'completed'}
                    <span class="marke">{t('bewerten.markeAbgeschlossen')}</span>
                  {:else if aktuell.typ === 'series' && aktuell.state && aktuell.state !== 'not_started'}
                    <span class="marke">{t('bewerten.markeAngefangen')}</span>
                  {/if}
                </div>
                {#if aktuell.genres?.length}
                  <div class="genres">
                    {#each aktuell.genres as g}<span class="chip">{genre(g)}</span>{/each}
                  </div>
                {/if}
                {#if aktuell.typ === 'series' && aktuell.creators?.length}
                  <div class="meta-line"><em>{t('bewerten.showrunner')}</em> {aktuell.creators.join(', ')}</div>
                {:else if aktuell.directors?.length}
                  <div class="meta-line"><em>{t('bewerten.regie')}</em> {aktuell.directors.join(', ')}</div>
                {/if}
                {#if aktuell.actors?.length}
                  <div class="meta-line"><em>{t('bewerten.besetzung')}</em> {aktuell.actors.join(', ')}</div>
                {/if}
                {#if aktuell.overview}
                  <p class="overview">{aktuell.overview}</p>
                {/if}
              </div>
            </article>
          {/key}
        </div>

        <p class="tastenhinweis">
          <span class="nur-tasten">{t('bewerten.tasten')} {t('bewerten.tastenText')}</span>
          <span class="nur-touch">{t('bewerten.wischText')}</span>
        </p>
      </div>

      <!-- Am Handy bleiben die Knoepfe unten stehen, die Karte darf darueber
           laufen. Der Vollgold-Knopf ist "Liebe ich" — die staerkste Antwort. -->
      <div class="controls">
        <button class="ctrl undo" onclick={rueckgaengig} disabled={gesperrt || verlauf.length === 0}
                title={t('bewerten.titelRueckgaengig')} aria-label={t('bewerten.rueckgaengig')}>
          <span class="icon" aria-hidden="true">↶</span>
        </button>
        <button class="ctrl nicht" onclick={() => antworten('nicht_meins')} disabled={gesperrt}
                title={t('bewerten.titelNichtMeins')}>
          <span class="icon" aria-hidden="true">👎︎</span>
          <span class="label">{t('bewerten.nichtMeins')}</span>
        </button>
        <button class="ctrl mag" onclick={() => antworten('mag_ich')} disabled={gesperrt}
                title={t('bewerten.titelMagIch')}>
          <span class="icon" aria-hidden="true">👍︎</span>
          <span class="label">{t('bewerten.magIch')}</span>
        </button>
        <button class="ctrl liebe" onclick={() => antworten('liebe_ich')} disabled={gesperrt}
                title={t('bewerten.titelLiebeIch')}>
          <span class="icon" aria-hidden="true">♥︎</span>
          <span class="label">{t('bewerten.liebeIch')}</span>
        </button>
        <button class="ctrl weiter" onclick={ueberspringen} disabled={gesperrt}
                title={t('bewerten.titelWeiter', { text: weiterText })}>
          <span class="label">{weiterText}</span>
        </button>
      </div>
    {/if}
  {:else if ansicht === 'ausgeblendet'}
    <p class="lead">{t('bewerten.leadAusgeblendet')}</p>
    {#if ausgeblendetLaedt && ausgeblendet.length === 0}
      <p class="hinweis">{t('bewerten.laedt')}</p>
    {:else if ausgeblendetFehler}
      <p class="hinweis fehler">{t('bewerten.fehlerText', { text: ausgeblendetFehler })}</p>
    {:else if ausgeblendet.length === 0}
      <p class="hinweis">{t('bewerten.ausgeblendetLeer')}</p>
    {:else}
      <p class="anzahl">{t('bewerten.anzahl', { n: ausgeblendet.length })}</p>
      <div class="gitter">
        {#each ausgeblendet as it (it.movie_id)}
          <div class="kachel">
            <PosterCard id={it.movie_id} name={it.name}
                        href={it.media_type === 'series' ? `/series/${it.movie_id}` : `/movie/${it.movie_id}`}
                        imgSrc={`/api${it.poster_url}?w=400`}
                        facts={[it.year, it.media_type === 'series' ? t('bewerten.artSerien') : null].filter(Boolean).join(' · ')} />
            <div class="wertung">
              <span class="stufe leer">{t('bewerten.ausgeblendetBis', { datum: datum(it.hidden_until, { year: 'numeric', month: 'numeric', day: 'numeric' }) })}</span>
              <div class="zeile">
                <button class="klein" disabled={arbeitet[it.movie_id]}
                        aria-label={t('bewerten.einblendenLabel', { name: it.name })}
                        onclick={() => einblenden(it)}>{t('allgemein.wiederEinblenden')}</button>
              </div>
            </div>
          </div>
        {/each}
      </div>
    {/if}
  {:else}
    <div class="leiste">
      <div class="gruppe" role="group" aria-label={t('bewerten.filter')}>
        {#each [['alle', 'filterAlle'], ['liebe', 'filterLiebe'], ['mag', 'filterMag'],
                ['gehtso', 'filterGehtSo'], ['nicht', 'filterNicht'], ['favoriten', 'filterFavoriten']] as [wert, text]}
          <button class:active={filter === wert} aria-pressed={filter === wert}
                  onclick={() => (filter = wert)}>{t(`bewerten.${text}`)}</button>
        {/each}
      </div>
      <div class="gruppe" role="group" aria-label={t('bewerten.art')}>
        {#each [['alle', 'artAlle'], ['movie', 'artFilme'], ['series', 'artSerien']] as [wert, text]}
          <button class:active={art === wert} aria-pressed={art === wert}
                  onclick={() => (art = wert)}>{t(`bewerten.${text}`)}</button>
        {/each}
      </div>
    </div>

    {#if meineLaedt && meine.length === 0}
      <p class="hinweis">{t('bewerten.laedt')}</p>
    {:else if meineFehler}
      <p class="hinweis fehler">{t('bewerten.fehlerText', { text: meineFehler })}</p>
    {:else if meine.length === 0}
      <p class="hinweis">{t('bewerten.meineLeer')}</p>
    {:else if gefiltert.length === 0}
      <p class="hinweis">{t('bewerten.meineLeerFilter')}</p>
    {:else}
      <p class="anzahl">{t('bewerten.anzahl', { n: gefiltert.length })}</p>
      <div class="gitter">
        {#each gefiltert as m (m.id)}
          {@const s = stufe(m.user_rating)}
          <div class="kachel">
            <PosterCard id={m.id} name={m.name} href={detailLink(m)}
                        imgSrc={`/api${m.poster_url}?w=400`}
                        facts={[m.year, m.typ === 'series' ? t('bewerten.artSerien') : null].filter(Boolean).join(' · ')} />
            <div class="wertung">
              <span class="stufe" class:leer={!s}>
                {#if s}<span aria-hidden="true">{STUFE_ZEICHEN[s]}</span>{/if}
                {wertungText(m.user_rating)}
              </span>
              <div class="daumen" role="group" aria-label={t('bewerten.wertung')}>
                {#each [['nicht_meins', 'nicht', '👎︎', 'nichtMeins'], ['mag_ich', 'mag', '👍︎', 'magIch'],
                        ['liebe_ich', 'liebe', '♥︎', 'liebeIch']] as [antwort, st, zeichen, text]}
                  <button class:an={s === st} aria-pressed={s === st} disabled={arbeitet[m.id]}
                          title={t(`bewerten.${text}`)}
                          aria-label={t('bewerten.wertungLabel', { name: m.name, text: t(`bewerten.${text}`) })}
                          onclick={() => meineAntwort(m, antwort)}>{zeichen}</button>
                {/each}
              </div>
              <div class="zeile">
                <button class="klein" class:an={m.favorite} aria-pressed={m.favorite} disabled={arbeitet[m.id]}
                        aria-label={t('bewerten.favoritLabel', { name: m.name, an: m.favorite })}
                        onclick={() => meineFavorit(m)}>
                  {m.favorite ? `✓ ${t('bewerten.favorit')}` : `+ ${t('bewerten.favoritSetzen')}`}
                </button>
                {#if m.user_rating != null}
                  <button class="klein entfernen" disabled={arbeitet[m.id]}
                          aria-label={t('bewerten.wertungLabel', { name: m.name, text: t('bewerten.wertungEntfernen') })}
                          onclick={() => meineEntfernen(m)}>{t('bewerten.wertungEntfernen')}</button>
                {/if}
              </div>
            </div>
          </div>
        {/each}
      </div>
    {/if}
  {/if}

  {#if toast}<div class="toast" role="status">{toast}</div>{/if}
</main>

<style>
  main {
    padding: var(--s-6) var(--s-7) var(--s-9);
    color: var(--text);
    font-family: var(--font-ui);
  }
  main.stapel { max-width: 1100px; margin: 0 auto; }

  .kopf { margin-bottom: var(--s-4); }
  .tabs { display: flex; gap: var(--s-5); }
  .tabs button {
    background: none; border: none; padding: var(--s-2) 0;
    font-family: var(--font-display); font-size: 28px; font-weight: 600;
    color: var(--text-dim); cursor: pointer;
    border-bottom: 2px solid transparent;
    transition: color var(--dur-fast) var(--ease), border-color var(--dur-fast) var(--ease);
  }
  .tabs button:hover { color: var(--text-muted); }
  .tabs button.active { color: var(--text); border-bottom-color: var(--accent); }

  .leiste {
    display: flex; flex-wrap: wrap; align-items: center;
    justify-content: space-between; gap: var(--s-4);
    margin-bottom: var(--s-4);
  }
  .gruppe { display: flex; gap: var(--s-2); flex-wrap: wrap; }
  .gruppe button, .schaerfen {
    min-height: 40px; padding: 0 var(--s-4);
    background: transparent; color: var(--text-muted);
    border: 1px solid var(--border-strong); border-radius: var(--r-full);
    font-family: var(--font-ui); font-size: 12px;
    letter-spacing: 0.05em; text-transform: uppercase;
    white-space: nowrap; cursor: pointer;
    transition: color var(--dur-fast) var(--ease),
                border-color var(--dur-fast) var(--ease),
                background var(--dur-fast) var(--ease);
  }
  .gruppe button:hover, .schaerfen:hover { color: var(--accent); border-color: var(--accent); }
  .gruppe button.active, .schaerfen.active {
    color: var(--accent); border-color: var(--accent);
    background: var(--gold-wash);
  }
  .schaerfen { border-style: dashed; }
  .schaerfen.active { border-style: solid; }

  .lead {
    color: var(--text-muted);
    max-width: 760px; line-height: 1.6;
    margin: 0 0 var(--s-5);
    font-size: 14px;
  }

  .hinweis {
    color: var(--text-dim); font-style: italic;
    padding: var(--s-7) 0; text-align: center;
  }
  .hinweis.fehler { color: var(--danger); font-style: normal; }
  .mitte { text-align: center; }

  .fertig { padding: var(--s-7) 0; text-align: center; }
  .fertig h2 {
    font-family: var(--font-display); font-size: 30px;
    margin: 0 0 var(--s-2); color: var(--text);
  }
  .fertig p { color: var(--text-muted); margin: 0 0 var(--s-5); }
  .fertig-knoepfe { display: flex; gap: var(--s-3); justify-content: center; flex-wrap: wrap; }

  .knopf {
    display: inline-flex; align-items: center;
    min-height: 44px; padding: 0 var(--s-6);
    background: transparent; color: var(--text-muted);
    border: 1px solid var(--border-strong); border-radius: var(--r-full);
    font-family: var(--font-ui); font-size: 13px; text-decoration: none;
    letter-spacing: 0.06em; text-transform: uppercase; cursor: pointer;
    transition: color var(--dur-fast) var(--ease),
                border-color var(--dur-fast) var(--ease);
  }
  .knopf:hover { color: var(--accent); border-color: var(--accent); }
  .knopf.leise { border-color: transparent; }

  /* STAPEL */
  .stage {
    display: flex; flex-direction: column;
    align-items: center; gap: var(--s-3);
  }
  .zaehler {
    display: flex; align-items: center; gap: var(--s-3);
    color: var(--text-dim); font-size: 12px;
    letter-spacing: 0.1em; text-transform: uppercase;
    font-variant-numeric: tabular-nums;
  }
  .balken {
    width: 140px; height: 4px; border-radius: var(--r-full);
    background: var(--layer-3); overflow: hidden;
  }
  .balken span {
    display: block; height: 100%; background: var(--accent);
    transition: width var(--dur-fast) var(--ease);
  }
  .card-wrap {
    width: 100%; max-width: 760px;
    position: relative;
    /* 0,2 s: die Karte muss draussen sein, bevor weg() nach 200 ms die
       naechste nach vorn holt. */
    transition: transform 0.2s cubic-bezier(.5,.1,.3,1), opacity 0.2s;
    will-change: transform;
    user-select: none;
    /* Alle vier Richtungen sind Gesten - Bildlauf geht neben der Karte. */
    touch-action: none;
  }
  .card-wrap.raus-links { transform: translateX(-130%) rotate(-15deg) !important; opacity: 0; }
  .card-wrap.raus-rechts { transform: translateX(130%) rotate(15deg) !important; opacity: 0; }
  .card-wrap.raus-oben { transform: translateY(-120%) !important; opacity: 0; }
  .card-wrap.raus-unten { transform: translateY(40%) scale(0.9) !important; opacity: 0; }

  .card {
    display: grid;
    grid-template-columns: 280px 1fr;
    background: var(--layer-2);
    border-radius: var(--r-lg);
    overflow: hidden;
    box-shadow: var(--elev-3);
  }
  .poster { aspect-ratio: 2/3; background: var(--layer-1); }
  .poster img { width: 100%; height: 100%; object-fit: cover; display: block; -webkit-user-drag: none; }
  .info {
    padding: var(--s-5);
    display: flex; flex-direction: column; gap: var(--s-3);
    min-width: 0;
  }
  .title {
    font-family: var(--font-display);
    font-weight: 600; font-size: 28px;
    line-height: 1.15; margin: 0;
  }
  .title a { color: var(--text); text-decoration: none; }
  .title a:hover { color: var(--accent); }
  .sub { color: var(--text-dim); font-size: 13px; letter-spacing: 0.04em; }
  .dot { opacity: 0.5; margin: 0 var(--s-1); }
  .marke {
    margin-left: var(--s-2);
    border: 1px solid var(--border-strong); border-radius: var(--r-full);
    padding: 0 var(--s-2); font-size: 11px;
    text-transform: uppercase; letter-spacing: 0.06em; color: var(--text-muted);
  }
  .genres { display: flex; gap: var(--s-2); flex-wrap: wrap; }
  .chip {
    background: var(--gold-wash); color: var(--accent);
    padding: var(--s-1) var(--s-3); border-radius: var(--r-full);
    font-size: 11px; letter-spacing: 0.05em;
    text-transform: uppercase;
  }
  .meta-line { color: var(--text-muted); font-size: 13px; line-height: 1.4; }
  .meta-line em {
    font-style: normal; color: var(--text-dim);
    text-transform: uppercase; font-size: 11px;
    letter-spacing: 0.08em; margin-right: var(--s-1);
  }
  .overview {
    color: var(--text); font-size: 14px;
    line-height: 1.55; margin: var(--s-1) 0 0;
    display: -webkit-box;
    -webkit-line-clamp: 8; -webkit-box-orient: vertical;
    overflow: hidden;
  }

  .wischmarke {
    position: absolute; top: var(--s-5);
    padding: var(--s-2) var(--s-4); border-radius: var(--r-sm);
    font-family: var(--font-ui); font-weight: 700;
    font-size: 20px; letter-spacing: 0.12em;
    border: 3px solid; pointer-events: none;
    background: rgba(8, 8, 10, 0.6);
    z-index: 5;
  }
  .wischmarke.rechts { right: var(--s-5); transform: rotate(12deg); color: var(--accent); border-color: var(--accent); }
  .wischmarke.links { left: var(--s-5); transform: rotate(-12deg); color: var(--danger); border-color: var(--danger); }
  .wischmarke.oben { left: 50%; transform: translateX(-50%); color: var(--gold-bright); border-color: var(--gold-bright); }
  .wischmarke.unten { left: 50%; top: auto; bottom: var(--s-5); transform: translateX(-50%); color: var(--text-muted); border-color: var(--text-muted); }

  .tastenhinweis { margin: 0; font-size: 12px; color: var(--text-dim); text-align: center; }

  /* Die Knoepfe bleiben am unteren Rand stehen, wenn die Karte hoeher ist
     als das Fenster - am Handy immer, am Laptop oft. */
  .controls {
    position: sticky; bottom: 0; z-index: 20;
    display: flex; gap: var(--s-3); justify-content: center; align-items: stretch;
    flex-wrap: wrap; margin-top: var(--s-2);
    padding: var(--s-3) 0 calc(var(--s-3) + env(safe-area-inset-bottom, 0px));
    background: linear-gradient(to top, var(--bg) 75%, transparent);
  }
  .ctrl {
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    gap: var(--s-1); padding: var(--s-3) var(--s-4); min-width: 104px; min-height: 64px;
    background: transparent;
    border: 1px solid var(--border-strong);
    color: var(--text-muted);
    border-radius: var(--r-md); cursor: pointer;
    font-family: var(--font-ui);
    transition: color var(--dur-fast) var(--ease),
                border-color var(--dur-fast) var(--ease),
                transform var(--dur-fast) var(--ease);
  }
  .ctrl:hover:not(:disabled) { transform: translateY(-2px); }
  .ctrl:disabled { opacity: 0.4; cursor: not-allowed; }
  .ctrl .icon { font-size: 22px; line-height: 1; }
  .ctrl .label { font-size: 12px; letter-spacing: 0.08em; text-transform: uppercase; }
  .ctrl.undo, .ctrl.weiter { border-color: transparent; }
  .ctrl.undo { min-width: 56px; }
  .ctrl.weiter .label { text-transform: none; letter-spacing: 0.02em; font-size: 13px; }
  .ctrl.nicht:hover:not(:disabled) { color: var(--danger); border-color: var(--danger); }
  .ctrl.mag:hover:not(:disabled), .ctrl.undo:hover:not(:disabled),
  .ctrl.weiter:hover:not(:disabled) { color: var(--accent); border-color: var(--accent); }
  .ctrl.liebe {
    background: var(--accent); border-color: var(--accent);
    color: var(--bg); font-weight: 500;
  }
  .ctrl.liebe:hover:not(:disabled) { background: var(--gold-bright); border-color: var(--gold-bright); }

  /* MEINE BEWERTUNGEN */
  .anzahl { margin: 0 0 var(--s-3); font-size: 12px; color: var(--text-dim); letter-spacing: 0.06em; }
  .gitter {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
    gap: var(--s-5) var(--s-4);
  }
  @media (min-width: 1200px) { .gitter { grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); } }
  @media (min-width: 2000px) { .gitter { grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); } }
  .kachel { display: flex; flex-direction: column; gap: var(--s-2); min-width: 0; }
  .wertung { display: flex; flex-direction: column; gap: var(--s-2); }
  .stufe { font-size: 12px; color: var(--accent); letter-spacing: 0.04em; }
  .stufe.leer { color: var(--text-dim); font-style: italic; }
  .daumen { display: flex; gap: var(--s-1); }
  .daumen button {
    flex: 1 1 0; min-height: 36px;
    background: transparent; color: var(--text-muted);
    border: 1px solid var(--border-strong); border-radius: var(--r-sm);
    font-size: 16px; line-height: 1; cursor: pointer;
    transition: color var(--dur-fast) var(--ease), border-color var(--dur-fast) var(--ease),
                background var(--dur-fast) var(--ease);
  }
  .daumen button:hover:not(:disabled) { color: var(--accent); border-color: var(--accent); }
  .daumen button.an { color: var(--accent); border-color: var(--accent); background: var(--gold-wash); }
  .zeile { display: flex; gap: var(--s-2); flex-wrap: wrap; }
  .klein {
    min-height: 32px; padding: 0 var(--s-2);
    background: transparent; color: var(--text-muted);
    border: 1px solid transparent; border-radius: var(--r-sm);
    font-family: var(--font-ui); font-size: 12px; cursor: pointer;
  }
  .klein:hover:not(:disabled) { color: var(--accent); border-color: var(--border-strong); }
  .klein.an { color: var(--accent); }
  .klein.entfernen:hover:not(:disabled) { color: var(--danger); }
  .daumen button:disabled, .klein:disabled { opacity: 0.5; cursor: wait; }

  .toast {
    position: fixed; bottom: calc(var(--s-5) + 96px); left: 50%;
    transform: translateX(-50%);
    background: var(--layer-3);
    border: 1px solid var(--gold-ring);
    color: var(--text);
    padding: var(--s-3) var(--s-5); border-radius: var(--r-md);
    font-size: 14px; max-width: calc(100vw - 32px);
    box-shadow: var(--elev-2);
    z-index: 100;
  }

  @media (hover: none) {
    .ctrl:hover:not(:disabled) { transform: none; }
  }
  .nur-touch { display: none; }
  @media (hover: none), (pointer: coarse) {
    .nur-tasten { display: none; }
    .nur-touch { display: inline; }
  }

  @media (max-width: 820px) {
    main { padding: var(--s-4) var(--s-4) var(--s-6); }
    /* Bei 375px war "Ausgeblendet" rechts abgeschnitten (Testbericht):
       kleiner, enger, und notfalls in eine zweite Zeile. */
    .tabs { gap: 0 var(--s-3); flex-wrap: wrap; }
    .tabs button { font-size: 18px; white-space: nowrap; }
    .leiste { gap: var(--s-2); }
    /* Eine Zeile, seitlich verschiebbar - sonst schiebt die Leiste die
       Karte unter den Rand. */
    .gruppe { flex-wrap: nowrap; overflow-x: auto; max-width: 100%; scrollbar-width: none; }
    .gruppe::-webkit-scrollbar { display: none; }
    .gruppe button, .schaerfen { min-height: 40px; padding: 0 var(--s-3); }
    .lead { font-size: 13px; margin-bottom: var(--s-3); }
    .card { grid-template-columns: 1fr; }
    .poster { aspect-ratio: 16/10; }
    .poster img { object-position: center 20%; }
    .info { padding: var(--s-4); gap: var(--s-2); }
    .title { font-size: 22px; }
    .overview { -webkit-line-clamp: 4; font-size: 13px; }
    .controls {
      flex-wrap: nowrap; gap: var(--s-2);
      margin: var(--s-3) calc(-1 * var(--s-4)) 0;
      padding: var(--s-3) var(--s-4) calc(var(--s-3) + env(safe-area-inset-bottom, 0px));
      background: var(--bg);
      border-top: 1px solid var(--border);
    }
    .ctrl { min-width: 0; flex: 1 1 0; padding: var(--s-2) var(--s-1); min-height: 56px; }
    .ctrl.undo { flex: 0 0 44px; }
    .ctrl .label { font-size: 10px; letter-spacing: 0.04em; }
    .ctrl.weiter .label { font-size: 11px; }
    .daumen button { min-height: 44px; }
    .klein { min-height: 44px; }
    .toast { bottom: calc(var(--s-5) + 96px + env(safe-area-inset-bottom, 0px)); }
  }
</style>
