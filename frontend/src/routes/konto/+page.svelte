<script>
  /* Mein Konto: Einstellungen, die nur die Person selbst aendert
     (backend/persoenlich.py, /api/konto). Erreichbar ueber den eigenen Namen
     oben rechts. Jede Aenderung wird sofort gespeichert; eine kurze
     Rueckmeldung daneben sagt, ob es geklappt hat. */
  import { onMount } from 'svelte';
  import Fenster from '$lib/components/Fenster.svelte';
  import Kennenlernen from '$lib/components/Kennenlernen.svelte';
  import { api } from '$lib/api.js';
  import { user } from '$lib/auth.svelte.js';
  import { t } from '$lib/i18n.svelte.js';

  let daten = $state(/** @type {{einstellungen:{gesehen_markieren:string, lieblinge_zeigen:boolean, jellyfin_listen:boolean}, gemeinsam:boolean, listen:{art:string, name:string, anzahl:number}[]}|null} */(null));
  // Listen in Jellyfin: laeuft gerade? und die Rueckmeldung danach (Text)
  let listenLaeuft = $state(false);
  let listenMeldung = $state(/** @type {{text:string, ok:boolean}|null} */(null));
  let ladeFehler = $state(false);
  // Rueckmeldung je Abschnitt: {wo, ok}
  let meldung = $state(/** @type {{wo:string, ok:boolean}|null} */(null));
  let meldungUhr = null;
  let schaltet = $state(false);
  let frageAussteigen = $state(false);

  const GESEHEN = ['fragen', 'immer', 'nie'];

  onMount(async () => {
    const r = await api('/api/konto');
    if (r.ok) daten = r.daten;
    else ladeFehler = true;
    return () => clearTimeout(meldungUhr);
  });

  function melden(wo, ok) {
    meldung = { wo, ok };
    clearTimeout(meldungUhr);
    meldungUhr = setTimeout(() => (meldung = null), ok ? 2500 : 6000);
  }

  async function setzen(wo, feld, wert) {
    if (!daten) return;
    const vorher = daten.einstellungen[feld];
    daten.einstellungen[feld] = wert;          // sofort zeigen ...
    const r = await api('/api/konto/einstellungen', { method: 'PUT', body: { [feld]: wert } });
    if (r.ok) {
      daten.einstellungen = r.daten.einstellungen;
      melden(wo, true);
    } else {
      daten.einstellungen[feld] = vorher;      // ... und bei Fehler zuruecknehmen
      melden(wo, false);
    }
  }

  /* Ein- und Ausschalten legt die Listen sofort an bzw. entfernt sie - das
     dauert einen Moment, deshalb ohne vorweggenommenen Zustand. */
  async function listenSchalten() {
    if (!daten || listenLaeuft) return;
    const an = !daten.einstellungen.jellyfin_listen;
    listenLaeuft = true;
    listenMeldung = null;
    const r = await api('/api/konto/jellyfin-listen', { method: 'PUT', body: { an } });
    listenLaeuft = false;
    if (!r.ok) { listenMeldung = { text: t('konto.speicherFehler'), ok: false }; return; }
    daten.einstellungen = r.daten.einstellungen;
    daten.listen = r.daten.listen || [];
    const e = r.daten.ergebnis || {};
    if (!an) {
      listenMeldung = e.offen ? { text: t('konto.listenOffen', { n: e.offen }), ok: false }
                              : { text: t('konto.listenEntfernt'), ok: true };
    } else if (e.ausstehend) {
      listenMeldung = { text: t('konto.listenAusstehend'), ok: true };
    } else if (Object.values(e).includes('fehler')) {
      listenMeldung = { text: t('konto.listenFehler'), ok: false };
    } else {
      listenMeldung = { text: t('konto.listenAngelegt'), ok: true };
    }
  }

  async function freigabe(an) {
    frageAussteigen = false;
    schaltet = true;
    const r = await api('/api/together/freigabe', { method: 'PUT', body: { an } });
    schaltet = false;
    if (!r.ok) { melden('gemeinsam', false); return; }
    daten.gemeinsam = !!r.daten?.freigegeben;
    user.gemeinsam = daten.gemeinsam;
    user.gemeinsamGefragt = true;
    melden('gemeinsam', true);
  }
</script>

<svelte:head><title>{t('konto.seitentitel')}</title></svelte:head>

<main id="inhalt">
  <div class="kopf">
    <h1>{t('konto.titel')}</h1>
    <span class="unter">{user.displayName}{#if user.username && user.username !== user.displayName} · {t('konto.jellyfinKonto', { name: user.username })}{/if}</span>
  </div>

  {#if ladeFehler}
    <p class="fehler-text">{t('konto.ladeFehler')}</p>
  {:else if !daten}
    <div class="laedt"><div class="spinner" aria-hidden="true"></div></div>
  {:else}
    <section class="block" aria-labelledby="gemeinsam-titel">
      <div class="block-kopf">
        <h2 id="gemeinsam-titel">{t('konto.gemeinsamTitel')}</h2>
        <!-- Live-Bereiche immer im DOM, nur der Text wechselt: ein erst
             eingefuegtes role="status" lesen Screenreader oft nicht vor. -->
        <span class="meldung" class:schlecht={meldung?.wo === 'gemeinsam' && !meldung.ok} role="status">
          {#if meldung?.wo === 'gemeinsam'}{meldung.ok ? t('konto.gespeichert') : t('konto.speicherFehler')}{/if}</span>
      </div>
      <div class="zeile">
        <p>{daten.gemeinsam ? t('konto.machtMit') : t('konto.machtNichtMit')}</p>
        {#if daten.gemeinsam}
          <button class="neben" onclick={() => (frageAussteigen = true)} disabled={schaltet}>{t('konto.aussteigen')}</button>
        {:else}
          <button class="haupt" onclick={() => freigabe(true)} disabled={schaltet}>{t('konto.mitmachen')}</button>
        {/if}
      </div>
      <details class="mehr">
        <summary>{t('konto.mehrZuGemeinsam')}</summary>
        <ul>
          <li>{t('gemeinsam.sehen1')}</li>
          <li>{t('gemeinsam.sehen2')}</li>
          <li>{t('gemeinsam.sehen3')}</li>
          <li>{t('gemeinsam.sehen4')}</li>
        </ul>
      </details>

      <fieldset class="wahl">
        <legend>{t('konto.gesehenTitel')}</legend>
        <p class="erklaerung">{t('konto.gesehenErklaerung')}</p>
        {#each GESEHEN as wert}
          <label class="option" class:an={daten.einstellungen.gesehen_markieren === wert}>
            <!-- Name und Beschreibung ausdruecklich: Screenreader lasen sonst
                 teils den Wert ("fragen", "immer", "nie") - auch auf Englisch. -->
            <input type="radio" name="gesehen" value={wert}
                   aria-label={t(`konto.gesehen_${wert}`)}
                   aria-describedby={`gesehen-${wert}-text`}
                   checked={daten.einstellungen.gesehen_markieren === wert}
                   onchange={() => setzen('gesehen', 'gesehen_markieren', wert)} />
            <span class="option-text">
              <span class="option-titel">{t(`konto.gesehen_${wert}`)}</span>
              <span class="option-erklaerung" id={`gesehen-${wert}-text`}>{t(`konto.gesehen_${wert}Text`)}</span>
            </span>
          </label>
        {/each}
        <p class="klein">{t('konto.gesehenFussnote')}
          <span class="meldung" class:schlecht={meldung?.wo === 'gesehen' && !meldung.ok} role="status">
            {#if meldung?.wo === 'gesehen'}{meldung.ok ? t('konto.gespeichert') : t('konto.speicherFehler')}{/if}</span>
        </p>
      </fieldset>

      <div class="schalter-block">
        <div class="schalter-text">
          <h3 id="lieblinge-titel">{t('konto.lieblingeTitel')}</h3>
          <p>{t('konto.lieblingeText', { name: user.displayName })}</p>
          <p class="klein">{t('konto.lieblingePrivat')}</p>
        </div>
        <button class="schalter" role="switch" aria-checked={daten.einstellungen.lieblinge_zeigen}
                aria-labelledby="lieblinge-titel"
                onclick={() => setzen('lieblinge', 'lieblinge_zeigen', !daten.einstellungen.lieblinge_zeigen)}>
          <span class="knopf" aria-hidden="true"></span>
          <span class="schalter-wort">{daten.einstellungen.lieblinge_zeigen ? t('konto.an') : t('konto.aus')}</span>
        </button>
      </div>
      <p class="meldung" class:schlecht={meldung?.wo === 'lieblinge' && !meldung.ok} role="status">
        {#if meldung?.wo === 'lieblinge'}{meldung.ok ? t('konto.gespeichert') : t('konto.speicherFehler')}{/if}</p>
    </section>

    <section class="block" aria-labelledby="listen-titel">
      <h2 id="listen-titel">{t('konto.listenTitel')}</h2>
      <div class="schalter-block erster">
        <div class="schalter-text">
          <p>{t('konto.listenText')}</p>
          <ul class="listen">
            <li>{t('konto.listeFuerDich')}</li>
            <li>{t('konto.listeMerkliste')}</li>
            <li>{t('konto.listeGemeinsam')}</li>
          </ul>
          <p class="klein">{t('konto.listenKlein')}</p>
        </div>
        <button class="schalter" role="switch" aria-checked={daten.einstellungen.jellyfin_listen}
                aria-label={t('konto.listenSchalter')} aria-busy={listenLaeuft}
                disabled={listenLaeuft} onclick={listenSchalten}>
          <span class="knopf" aria-hidden="true"></span>
          <span class="schalter-wort">{listenLaeuft ? t('konto.listenLaeuft') : daten.einstellungen.jellyfin_listen ? t('konto.an') : t('konto.aus')}</span>
        </button>
      </div>
      <p class="meldung" class:schlecht={listenMeldung && !listenMeldung.ok} role="status">{listenMeldung?.text ?? ''}</p>
      {#if daten.einstellungen.jellyfin_listen && daten.listen?.length}
        <p class="klein stand">{t('konto.listenStand')}</p>
        <ul class="listen stand-liste">
          {#each daten.listen as l (l.art)}<li>{t('konto.listenAnzahl', { name: l.name, n: l.anzahl })}</li>{/each}
        </ul>
      {/if}
    </section>
    <Kennenlernen />
  {/if}
</main>

<Fenster bind:offen={frageAussteigen} id="aussteigen-frage" titel={t('gemeinsam.aussteigenTitel')}>
  <p>{t('gemeinsam.aussteigenFrage')}</p>
  {#snippet knoepfe()}
    <button class="haupt" onclick={() => freigabe(false)} disabled={schaltet}>{t('gemeinsam.aussteigen')}</button>
    <button class="neben" onclick={() => (frageAussteigen = false)}>{t('gemeinsam.abbrechen')}</button>
  {/snippet}
</Fenster>

<style>
  main {
    max-width: 760px; margin: 0 auto;
    padding: var(--s-6) var(--s-7) var(--s-9);
    color: var(--text); font-family: var(--font-ui);
  }
  .kopf {
    display: flex; align-items: baseline; gap: var(--s-4);
    flex-wrap: wrap; margin-bottom: var(--s-6);
  }
  .kopf h1 {
    font-family: var(--font-display); font-size: 30px; font-weight: 600;
    margin: 0; letter-spacing: 0.01em;
  }
  .unter { font-size: 13px; color: var(--text-dim); }

  .block {
    background: var(--layer-1); border: 1px solid var(--border);
    border-radius: var(--r-lg); padding: var(--s-6); margin-bottom: var(--s-6);
  }
  .block-kopf { display: flex; align-items: baseline; gap: var(--s-3); flex-wrap: wrap; }
  .block h2 {
    font-family: var(--font-display); font-size: 24px; font-weight: 600; margin: 0 0 var(--s-3);
  }
  .block p { margin: 0 0 var(--s-3); line-height: 1.55; color: var(--text-muted); font-size: 15px; }
  .zeile {
    display: flex; align-items: center; justify-content: space-between;
    gap: var(--s-4); flex-wrap: wrap;
  }
  .zeile p { margin: 0; flex: 1 1 260px; }
  .klein, .block p.klein { font-size: 12px; color: var(--text-dim); line-height: 1.5; margin: var(--s-2) 0 0; }
  .mehr { margin: var(--s-2) 0 0; font-size: 13px; color: var(--text-muted); }
  .mehr summary { cursor: pointer; color: var(--text-muted); width: fit-content; }
  .mehr summary:hover { color: var(--accent); }
  .mehr ul { margin: var(--s-2) 0 0; padding-left: 1.2em; line-height: 1.6; }

  .wahl {
    border: 0; margin: var(--s-6) 0 0; padding: var(--s-5) 0 0;
    border-top: 1px solid var(--border);
  }
  .wahl legend, .schalter-text h3 {
    font-size: 16px; font-weight: 600; color: var(--text); padding: 0; margin: 0 0 var(--s-2);
  }
  .wahl .erklaerung { font-size: 14px; }
  .option {
    display: flex; gap: var(--s-3); align-items: flex-start;
    padding: var(--s-3) var(--s-4); margin-bottom: var(--s-2);
    border: 1px solid var(--border-strong); border-radius: var(--r-md);
    cursor: pointer;
    transition: border-color var(--dur-fast) var(--ease), background var(--dur-fast) var(--ease);
  }
  .option:hover { border-color: var(--accent); }
  .option.an { background: var(--gold-wash); border-color: var(--gold-ring); }
  .option input { margin-top: 4px; accent-color: var(--accent); width: 18px; height: 18px; flex: none; }
  .option-text { display: flex; flex-direction: column; gap: 2px; }
  .option-titel { font-size: 15px; color: var(--text); }
  .option-erklaerung { font-size: 13px; color: var(--text-muted); line-height: 1.45; }

  .schalter-block {
    display: flex; gap: var(--s-5); align-items: flex-start; justify-content: space-between;
    margin-top: var(--s-6); padding-top: var(--s-5); border-top: 1px solid var(--border);
  }
  .schalter-text { flex: 1 1 auto; min-width: 0; }
  .schalter {
    flex: none; display: inline-flex; align-items: center; gap: var(--s-2);
    min-height: 44px; padding: 0 var(--s-3) 0 var(--s-2);
    background: transparent; border: 1px solid var(--border-strong); border-radius: var(--r-full);
    color: var(--text-muted); font-family: var(--font-ui); font-size: 13px; cursor: pointer;
  }
  .schalter .knopf {
    position: relative; width: 36px; height: 20px; border-radius: var(--r-full);
    background: var(--layer-3); transition: background var(--dur-fast) var(--ease);
  }
  .schalter .knopf::after {
    content: ''; position: absolute; top: 2px; left: 2px; width: 16px; height: 16px;
    border-radius: 50%; background: var(--text-muted);
    transition: transform var(--dur-fast) var(--ease), background var(--dur-fast) var(--ease);
  }
  .schalter[aria-checked='true'] { border-color: var(--gold-ring); color: var(--gold-bright); }
  .schalter[aria-checked='true'] .knopf { background: var(--accent); }
  .schalter[aria-checked='true'] .knopf::after { transform: translateX(16px); background: var(--bg); }
  .schalter:hover { border-color: var(--accent); }
  @media (prefers-reduced-motion: reduce) {
    .schalter .knopf, .schalter .knopf::after { transition: none; }
  }

  .schalter-block.erster { margin-top: 0; padding-top: 0; border-top: 0; }
  .listen { margin: 0 0 var(--s-3); padding-left: 1.2em; line-height: 1.6; font-size: 14px; color: var(--text-muted); }
  .block p.stand { margin-top: var(--s-3); }
  .block p.meldung { margin: var(--s-2) 0 0; }
  .stand-liste { margin: var(--s-1) 0 0; font-size: 13px; }

  .meldung { font-size: 12px; color: var(--success, var(--gold-bright)); }
  .meldung.schlecht { color: var(--danger); }

  .haupt {
    min-height: 44px; padding: 0 var(--s-5);
    background: var(--accent); color: var(--bg); border: 0;
    border-radius: var(--r-full); cursor: pointer;
    font-family: var(--font-ui); font-size: 14px; font-weight: 500;
  }
  .haupt:hover:not(:disabled) { background: var(--gold-bright); }
  .neben {
    min-height: 44px; padding: 0 var(--s-4);
    background: transparent; color: var(--text-muted);
    border: 1px solid var(--border-strong); border-radius: var(--r-full);
    font-family: var(--font-ui); font-size: 14px; cursor: pointer;
  }
  .neben:hover:not(:disabled) { border-color: var(--accent); color: var(--accent); }
  button:disabled { opacity: 0.5; cursor: wait; }
  .fehler-text { color: var(--danger); font-size: 14px; }

  .laedt { text-align: center; padding: var(--s-8) var(--s-4); }
  .spinner {
    width: 44px; height: 44px; margin: 0 auto;
    border: 2px solid var(--layer-3); border-top-color: var(--accent);
    border-radius: var(--r-full); animation: dreh 0.9s linear infinite;
  }
  @keyframes dreh { to { transform: rotate(360deg); } }

  @media (max-width: 820px) {
    main { padding: var(--s-4) var(--s-4) var(--s-8); }
    .kopf h1 { font-size: 24px; }
    .block { padding: var(--s-4); }
    .schalter-block { flex-direction: column; }
  }
</style>
