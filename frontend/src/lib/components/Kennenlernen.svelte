<script>
  /* Kennenlernen (backend/kennenlernen.py): drei Fragen, eine Auswertung
     durch das eingestellte Sprachmodell, eine Vorschau - gespeichert wird
     erst, wenn die Person sie bestaetigt, und nur das Ergebnis.

     Ablauf: ansicht -> hinweis (wohin die Antworten gehen) -> fragen ->
     laeuft -> vorschau -> ansicht. Der Hinweis kommt jedes Mal, nicht nur
     beim ersten: der eingestellte Anbieter kann sich inzwischen geaendert
     haben. */
  import { onMount } from 'svelte';
  import Fenster from '$lib/components/Fenster.svelte';
  import { api } from '$lib/api.js';
  import { t, genre, datum } from '$lib/i18n.svelte.js';

  let stand = $state(/** @type {{ergebnis:any, ki:any}|null} */(null));
  let ladeFehler = $state(false);
  let stufe = $state(/** @type {'ansicht'|'hinweis'|'fragen'|'laeuft'|'vorschau'} */('ansicht'));
  let antworten = $state({ lieblinge: '', nogos: '', kinder: '' });
  let vorschau = $state(/** @type {any} */(null));
  let fehler = $state('');
  let speichert = $state(false);
  let frageLoeschen = $state(false);

  const FRAGEN = ['lieblinge', 'nogos', 'kinder'];

  onMount(laden);

  async function laden() {
    const r = await api('/api/konto/kennenlernen');
    if (r.ok) stand = r.daten;
    else ladeFehler = true;
  }

  function starten() {
    fehler = '';
    stufe = 'hinweis';
  }

  async function auswerten() {
    fehler = '';
    stufe = 'laeuft';
    const r = await api('/api/konto/kennenlernen/vorschau', { method: 'POST', body: antworten });
    if (!r.ok) {
      fehler = r.fehler;
      stufe = 'fragen';
      return;
    }
    vorschau = r.daten;
    stufe = 'vorschau';
  }

  async function speichern() {
    speichert = true; fehler = '';
    const r = await api('/api/konto/kennenlernen', {
      method: 'PUT',
      body: {
        genres: vorschau.genres, nogos: vorschau.nogos,
        titel: vorschau.titel.map((x) => ({ id: x.id, media_type: x.media_type })),
        kinder: vorschau.kinder, kinder_alter: vorschau.kinder_alter,
      },
    });
    speichert = false;
    if (!r.ok) { fehler = r.fehler; return; }
    stand.ergebnis = r.daten.ergebnis;
    // Die Antworten werden nicht aufgehoben - auch nicht im Browser.
    antworten = { lieblinge: '', nogos: '', kinder: '' };
    vorschau = null;
    stufe = 'ansicht';
  }

  function verwerfen() {
    antworten = { lieblinge: '', nogos: '', kinder: '' };
    vorschau = null;
    fehler = '';
    stufe = 'ansicht';
  }

  async function loeschen() {
    frageLoeschen = false;
    const r = await api('/api/konto/kennenlernen', { method: 'DELETE' });
    if (!r.ok) { fehler = r.fehler; return; }
    stand.ergebnis = null;
  }

  const titelText = (x) => (x.year ? `${x.name} (${x.year})` : x.name);
</script>

{#snippet ergebnisListe(e)}
  <dl class="ergebnis">
    <dt>{t('konto.kGenres')}</dt>
    <dd>{#if e.genres.length}{#each e.genres as g}<span class="chip">{genre(g)}</span>{/each}{:else}<span class="leer">–</span>{/if}</dd>
    <dt>{t('konto.kTitel')}</dt>
    <dd>{#if e.titel.length}{#each e.titel as x}<a class="chip" href={x.media_type === 'series' ? `/series/${x.id}` : `/movie/${x.id}`}>{titelText(x)}</a>{/each}{:else}<span class="leer">–</span>{/if}</dd>
    <dt>{t('konto.kNogos')}</dt>
    <dd>{#if e.nogos.length}{#each e.nogos as g}<span class="chip nein">{genre(g)}</span>{/each}{:else}<span class="leer">–</span>{/if}</dd>
    <dt>{t('konto.kKinder')}</dt>
    <dd>{e.kinder ? (e.kinder_alter != null ? t('konto.kKinderJaAlter', { alter: e.kinder_alter }) : t('konto.kKinderJa')) : t('konto.kKinderNein')}</dd>
  </dl>
{/snippet}

<section class="block" aria-labelledby="kennenlernen-titel">
  <h2 id="kennenlernen-titel">{t('konto.kTitelBlock')}</h2>

  {#if ladeFehler}
    <p class="fehler-text">{t('konto.ladeFehler')}</p>
  {:else if !stand}
    <p class="leise">…</p>
  {:else if stufe === 'ansicht'}
    {#if stand.ergebnis}
      <p>{t('konto.kGespeichertAm', { datum: datum(stand.ergebnis.erstellt_am, { dateStyle: 'medium' }) })}</p>
      {@render ergebnisListe(stand.ergebnis)}
      <p class="klein">{t('konto.kWirkung')}</p>
      <div class="knoepfe">
        <button class="neben" onclick={starten} disabled={!stand.ki.verfuegbar}>{t('konto.kNeu')}</button>
        <button class="link" onclick={() => (frageLoeschen = true)}>{t('konto.kLoeschen')}</button>
      </div>
      {#if fehler}<p class="fehler-text" role="alert">{fehler}</p>{/if}
    {:else}
      <p>{t('konto.kEinleitung')}</p>
      <div class="knoepfe">
        <button class="haupt" onclick={starten} disabled={!stand.ki.verfuegbar}>{t('konto.kStarten')}</button>
      </div>
    {/if}
    {#if !stand.ki.verfuegbar}<p class="klein">{t('konto.kKeinModell')}</p>{/if}
  {:else if stufe === 'hinweis'}
    <div class="hinweis-kasten" role="note">
      <h3>{t('konto.kHinweisTitel')}</h3>
      <p>{stand.ki.lokal ? t('konto.kHinweisLokal', { anbieter: stand.ki.anbieter })
                         : t('konto.kHinweisCloud', { anbieter: stand.ki.anbieter })}</p>
      <p>{t('konto.kHinweisSpeichern')}</p>
      <p>{t('konto.kHinweisChat', { anbieter: stand.ki.anbieter, rueckfall: stand.ki.rueckfall })}</p>
      {#if stand.ki.einbettung}
        <p>{stand.ki.einbettung_lokal ? t('konto.kHinweisVektorLokal', { anbieter: stand.ki.einbettung })
                                      : t('konto.kHinweisVektorCloud', { anbieter: stand.ki.einbettung })}</p>
      {/if}
      <p class="klein">{t('konto.kHinweisSicherung')}</p>
    </div>
    <div class="knoepfe">
      <button class="haupt" onclick={() => (stufe = 'fragen')}>{t('konto.kVerstanden')}</button>
      <button class="neben" onclick={verwerfen}>{t('gemeinsam.abbrechen')}</button>
    </div>
  {:else if stufe === 'fragen' || stufe === 'laeuft'}
    <form onsubmit={(e) => { e.preventDefault(); auswerten(); }}>
      {#each FRAGEN as f, i}
        <div class="frage-feld">
          <label class="frage-text" for="kennenlernen-{f}">{i + 1}. {t(`konto.kFrage_${f}`)}</label>
          <textarea id="kennenlernen-{f}" bind:value={antworten[f]} maxlength="500" rows="3"
                    aria-describedby="kennenlernen-{f}-zaehler"
                    placeholder={t(`konto.kBeispiel_${f}`)} disabled={stufe === 'laeuft'}></textarea>
          <span class="zaehler" id="kennenlernen-{f}-zaehler">{antworten[f].length} / 500</span>
        </div>
      {/each}
      {#if fehler}<p class="fehler-text" role="alert">{fehler}</p>{/if}
      <div class="knoepfe">
        <button class="haupt" type="submit"
                disabled={stufe === 'laeuft' || !(antworten.lieblinge.trim() || antworten.nogos.trim() || antworten.kinder.trim())}>
          {stufe === 'laeuft' ? t('konto.kLaeuft') : t('konto.kAuswerten')}</button>
        <button class="neben" type="button" onclick={verwerfen} disabled={stufe === 'laeuft'}>{t('gemeinsam.abbrechen')}</button>
      </div>
    </form>
  {:else if stufe === 'vorschau' && vorschau}
    <p>{t('konto.kVorschauText')}</p>
    {@render ergebnisListe(vorschau)}
    {#if vorschau.nicht_gefunden?.length}
      <p class="klein">{t('konto.kNichtGefunden', { titel: vorschau.nicht_gefunden.join(', ') })}</p>
    {/if}
    {#if fehler}<p class="fehler-text" role="alert">{fehler}</p>{/if}
    <div class="knoepfe">
      <button class="haupt" onclick={speichern} disabled={speichert}>{t('konto.kSpeichern')}</button>
      <button class="neben" onclick={() => (stufe = 'fragen')} disabled={speichert}>{t('konto.kAendern')}</button>
      <button class="link" onclick={verwerfen} disabled={speichert}>{t('konto.kVerwerfen')}</button>
    </div>
  {/if}
</section>

<Fenster bind:offen={frageLoeschen} id="kennenlernen-loeschen" titel={t('konto.kLoeschenTitel')}>
  <p>{t('konto.kLoeschenText')}</p>
  {#snippet knoepfe()}
    <button class="haupt" onclick={loeschen}>{t('konto.kLoeschen')}</button>
    <button class="neben" onclick={() => (frageLoeschen = false)}>{t('gemeinsam.abbrechen')}</button>
  {/snippet}
</Fenster>

<style>
  .block {
    background: var(--layer-1); border: 1px solid var(--border);
    border-radius: var(--r-lg); padding: var(--s-6); margin-bottom: var(--s-6);
  }
  h2 { font-family: var(--font-display); font-size: 24px; font-weight: 600; margin: 0 0 var(--s-3); }
  h3 { font-size: 15px; font-weight: 600; margin: 0 0 var(--s-2); color: var(--text); }
  p { margin: 0 0 var(--s-3); line-height: 1.55; color: var(--text-muted); font-size: 15px; }
  .klein { font-size: 12px; color: var(--text-dim); line-height: 1.5; }
  .leise { color: var(--text-dim); }
  .fehler-text { color: var(--danger); font-size: 14px; }

  .hinweis-kasten {
    background: var(--gold-wash); border: 1px solid var(--gold-ring);
    border-radius: var(--r-md); padding: var(--s-4) var(--s-5); margin-bottom: var(--s-3);
  }
  .hinweis-kasten p { font-size: 14px; }
  .hinweis-kasten p:last-child { margin-bottom: 0; }

  .ergebnis {
    display: grid; grid-template-columns: max-content 1fr; gap: var(--s-2) var(--s-4);
    margin: 0 0 var(--s-4); align-items: baseline;
  }
  .ergebnis dt { font-size: 13px; color: var(--text-dim); }
  .ergebnis dd { margin: 0; display: flex; flex-wrap: wrap; gap: 6px; color: var(--text); font-size: 14px; }
  .chip {
    display: inline-block; padding: 3px 10px; border-radius: var(--r-full);
    background: var(--layer-2); border: 1px solid var(--border-strong);
    font-size: 13px; color: var(--text); text-decoration: none;
  }
  a.chip:hover { border-color: var(--accent); color: var(--accent); }
  .chip.nein { color: var(--text-muted); text-decoration: line-through; text-decoration-color: var(--text-dim); }
  .leer { color: var(--text-dim); }

  .frage-feld { display: flex; flex-direction: column; gap: var(--s-2); margin-bottom: var(--s-4); }
  .frage-text { font-size: 15px; color: var(--text); }
  textarea {
    width: 100%; box-sizing: border-box; resize: vertical; min-height: 72px;
    background: var(--layer-2); color: var(--text);
    border: 1px solid transparent; border-radius: var(--r-md);
    padding: var(--s-3); font-family: var(--font-ui); font-size: 15px; line-height: 1.5; outline: 0;
  }
  textarea:focus { border-color: var(--gold-ring); box-shadow: 0 0 0 4px var(--gold-wash); }
  textarea::placeholder { color: var(--text-dim); }
  .zaehler { align-self: flex-end; font-size: 11px; color: var(--text-dim); }

  .knoepfe { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-3); margin-top: var(--s-2); }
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
  .link {
    min-height: 44px; padding: 0 var(--s-2); background: none; border: 0; cursor: pointer;
    color: var(--text-muted); text-decoration: underline; font: inherit; font-size: 14px;
  }
  .link:hover:not(:disabled) { color: var(--accent); }
  button:disabled { opacity: 0.45; cursor: not-allowed; }

  @media (max-width: 820px) {
    .block { padding: var(--s-4); }
    .ergebnis { grid-template-columns: 1fr; gap: var(--s-1) 0; }
    .ergebnis dd { margin-bottom: var(--s-2); }
    /* 16px verhindert, dass iOS beim Fokus hineinzoomt. */
    textarea { font-size: 16px; }
  }
</style>
