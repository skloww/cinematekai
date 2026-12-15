<script>
  import { onMount, tick } from 'svelte';
  import { t } from '$lib/i18n.svelte.js';
  import { auswahlLaden, auswahlSpeichern, statusLaden, namenImText } from '$lib/gemeinsam.js';
  import { api } from '$lib/api.js';
  import KiText from '$lib/components/KiText.svelte';
  import Fenster from '$lib/components/Fenster.svelte';

  /* `fehler`: eine Fehlermeldung der Seite selbst (nicht des Modells), als
     Schluessel gemerkt und erst beim Anzeigen uebersetzt — so wechselt sie
     mit der Sprache. Inhalte vom Backend stehen in `content`. */
  /** @typedef {{id?:number, role:'user'|'assistant', content:string, status?:string, fehler?:{key:string, werte?:object}, mit?:string[]}} Msg */

  let messages = $state(/** @type {Msg[]} */([]));
  let input = $state('');
  let streaming = $state(false);
  let scrollBox;
  let loadingHistory = $state(true);
  let streamStartedAt = $state(0);
  let streamingNow = $state(0);   // seconds since stream start, ticks every 1s
  let streamTimer = null;
  // Fuer den Wiederholen-Knopf: die letzte Frage, die nicht durchkam.
  let letzteFrage = $state('');

  /* Gemeinsam schauen: wer mitschaut (Konto-IDs). Dieselbe Auswahl wie auf
     /together, fuer diesen Tab. Die Leiste erscheint nur, wenn man selbst
     mitmacht und es jemanden zum Auswaehlen gibt. Erkennt die Seite einen
     Namen in der Frage, schlaegt sie die Person nur vor — "Max" steckt auch
     in "Mad Max". */
  // Touch-Geraet: "Enter zum Senden" waere dort sinnlos (Testbericht).
  const beruehrung = typeof matchMedia !== 'undefined'
    && matchMedia('(hover: none), (pointer: coarse)').matches;

  let gemeinsam = $state(/** @type {{freigegeben:boolean, personen:{id:number,name:string}[], max_mitschauende:number}|null} */(null));
  let mit = $state(/** @type {number[]} */([]));
  const mitPersonen = $derived((gemeinsam?.personen ?? []).filter((p) => mit.includes(p.id)));
  const erkannt = $derived(gemeinsam?.freigegeben && mit.length < (gemeinsam?.max_mitschauende ?? 5)
    ? namenImText(input, gemeinsam.personen, mit).slice(0, 2) : []);

  function mitUmschalten(id) {
    if (mit.includes(id)) mit = mit.filter((x) => x !== id);
    else if (mit.length < (gemeinsam?.max_mitschauende ?? 5)) mit = [...mit, id];
    auswahlSpeichern(mit);
  }

  function gemeinsamNeuLaden() {
    statusLaden().then((st) => {
      if (!st) return;
      gemeinsam = st;
      const erlaubt = new Set(st.freigegeben ? st.personen.map((p) => p.id) : []);
      mit = (mit.length ? mit : auswahlLaden()).filter((id) => erlaubt.has(id));
      auswahlSpeichern(mit);
    });
  }

  function fehlertext(status) {
    if (status === 503) return { key: 'chat.dienstWeg' };
    if (status === 401) return { key: 'chat.sitzungAbgelaufen' };
    if (status >= 500) return { key: 'chat.serverfehler', werte: { status } };
    return { key: 'chat.abgelehnt', werte: { status } };
  }

  function startStreamClock() {
    streamStartedAt = Date.now();
    streamingNow = 0;
    if (streamTimer) clearInterval(streamTimer);
    streamTimer = setInterval(() => {
      streamingNow = Math.floor((Date.now() - streamStartedAt) / 1000);
    }, 1000);
  }
  function stopStreamClock() {
    if (streamTimer) { clearInterval(streamTimer); streamTimer = null; }
    streamingNow = 0;
  }

  /* Die Frage geht in der Sprache der Oberflaeche ans Backend, deshalb
     $derived: nach dem Umschalten stehen und gehen die neuen Texte. */
  const suggestions = $derived([
    { key: 'recent',        prompt: t('chat.vorschlagRecent') },
    { key: 'sunday_calm',   prompt: t('chat.vorschlagSunday') },
    { key: 'dark_thriller', prompt: t('chat.vorschlagThriller') },
    { key: 'mcu_unseen',    prompt: t('chat.vorschlagMcu') },
  ]);
  /* Vorbereitete Antworten mit der Frage, zu der sie entstanden sind. Eine
     Antwort gilt nur, wenn ihre Frage wortgleich der Frage des Knopfs in der
     aktuellen Sprache ist — sonst stuende nach dem Umschalten eine deutsche
     Antwort unter einer englischen Frage. Dann wird live gefragt. */
  let preloaded = $state(/** @type {Record<string,{prompt:string, answer:string}>} */({}));
  function vorbereitet(s) {
    const p = preloaded[s.key];
    return p && (p.prompt ?? '').trim() === s.prompt.trim() ? p.answer : null;
  }

  onMount(async () => {
    gemeinsamNeuLaden();
    try {
      const r = await fetch('/api/chat/history');
      if (r.ok) {
        const data = await r.json();
        messages = (data.items || []).map(it => ({
          id: it.id, role: it.role, content: it.content, status: it.status,
          links: it.links || {},
        }));
        await scrollBottom();
        const last = messages[messages.length - 1];
        if (last && last.role === 'assistant' && last.status === 'streaming') {
          streaming = true; startStreamClock();
          resumeStream(last.id);
        }
      }
    } catch {}
    try {
      const r = await fetch('/api/chat/preload');
      if (r.ok) {
        const data = await r.json();
        for (const it of data.items || []) {
          if (it.fresh && it.answer) preloaded[it.key] = { prompt: it.prompt, answer: it.answer };
        }
      }
    } catch {}
    loadingHistory = false;
  });

  async function send() {
    const text = input.trim();
    if (!text || streaming || uebernimmt) return;
    input = '';
    const gruppe = mitPersonen;
    messages.push({ role: 'user', content: text, mit: gruppe.map((p) => p.name) });
    messages.push({ role: 'assistant', content: '', status: 'streaming' });
    streaming = true; startStreamClock();
    await scrollBottom();

    try {
      const res = await fetch('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: text, history: [], mit: gruppe.map((p) => p.id) }),
      });
      if (!res.ok || !res.body) {
        // Vorher stand hier nur "[Fehler 503]" bzw. bei jedem Problem
        // "[Netzwerk-Fehler: TypeError]" — auch dann, wenn der Server sauber
        // mit einem Status geantwortet hatte.
        // Eine abgelehnte Gruppe (jemand macht nicht mehr mit) bringt ihre
        // Meldung im Text mit; dann auch die Auswahl neu laden.
        let detail = '';
        if (gruppe.length && (res.status === 400 || res.status === 403)) {
          try { detail = (await res.json())?.detail || ''; } catch {}
          gemeinsamNeuLaden();
        }
        messages[messages.length - 1].fehler = typeof detail === 'string' && detail
          ? { key: 'chat.gruppeFehler', werte: { text: detail } }
          : fehlertext(res.status);
        messages[messages.length - 1].status = 'error';
        letzteFrage = text;
        streaming = false; stopStreamClock();
        return;
      }
      letzteFrage = '';
      await consumeSSE(res);
    } catch (e) {
      /* Der Strom kann abreissen, waehrend die Antwort im Hintergrund
         weiterlaeuft — das Backend schreibt sie ohnehin in die Datenbank.
         Solange wir die Zeilennummer kennen, haengen wir uns wieder an,
         statt einen Fehler zu behaupten, den es gar nicht gibt. */
      const letzte = messages[messages.length - 1];
      if (letzte?.id) await resumeStream(letzte.id);
      if (!letzte?.id || letzte.status === 'streaming') {
        messages[messages.length - 1].fehler = { key: 'chat.keineVerbindung' };
        messages[messages.length - 1].status = 'error';
        letzteFrage = text;
      }
    } finally {
      streaming = false; stopStreamClock();
    }
  }

  // Laeuft gerade die Uebernahme einer vorbereiteten Antwort? Bis sie da ist,
  // nehmen weder Knoepfe noch Eingabe etwas an - ein Doppelklick schrieb
  // Frage und Antwort sonst zweimal in den Verlauf.
  let uebernimmt = $state(false);

  async function sendChip(s) {
    if (streaming || uebernimmt) return;
    /* Vorbereitet sind nur Antworten fuer die Person allein. Schaut jemand
       mit, muss live gefragt werden, sonst kaeme eine Einzelantwort. */
    const cached = mitPersonen.length ? null : vorbereitet(s);
    if (cached) {
      /* Erst ins Backend: dort kommen Frage und Antwort in den Verlauf, damit
         eine Rueckfrage Zusammenhang hat und die Antwort das Neuladen
         uebersteht. Klappt das nicht (schon verworfen, keine Verbindung),
         wird live gefragt statt einer Antwort, die nirgends steht. */
      uebernimmt = true;
      let r;
      try {
        r = await api('/api/chat/preload/use', { method: 'POST', body: { key: s.key, prompt: s.prompt } });
      } finally {
        uebernimmt = false;
      }
      // Gibt es sie nicht mehr (verworfen, abgelaufen), auch den Haken weg.
      if (r.status === 404) delete preloaded[s.key];
      if (r.ok) {
        messages.push({ id: r.daten.frage_id, role: 'user', content: r.daten.prompt });
        messages.push({ id: r.daten.antwort_id, role: 'assistant', content: r.daten.answer, status: 'complete',
                        links: r.daten.links || {} });
        await scrollBottom();
        return;
      }
    }
    input = s.prompt;
    await send();
  }

  async function resumeStream(rowId) {
    try {
      const res = await fetch(`/api/chat/resume/${rowId}`);
      if (!res.ok || !res.body) {
        streaming = false; stopStreamClock();
        return;
      }
      await consumeSSE(res, true);
    } catch {}
    streaming = false; stopStreamClock();
  }

  async function consumeSSE(res, replaceContent = false) {
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    let firstText = replaceContent;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });

      const parts = buf.split('\n\n');
      buf = parts.pop() || '';
      for (const part of parts) {
        const line = part.split('\n').find(l => l.startsWith('data: '));
        if (!line) continue;
        try {
          const j = JSON.parse(line.slice(6));
          if (j.text) {
            if (firstText) {
              messages[messages.length - 1].content = j.text;
              firstText = false;
            } else {
              messages[messages.length - 1].content += j.text;
            }
            if (amEnde) await scrollBottom();
          } else if (j.done) {
            messages[messages.length - 1].status = 'complete';
            messages[messages.length - 1].links = j.links || {};
          } else if (j.error) {
            messages[messages.length - 1].content += `\n${t('chat.fehlerImStrom', { fehler: j.error })}`;
            messages[messages.length - 1].status = 'error';
          } else if (j.row_id) {
            messages[messages.length - 1].id = j.row_id;
          }
        } catch {}
      }
    }
  }

  /* Rueckfrage im Fenster der App statt im grauen Browser-confirm(). */
  let loeschenOffen = $state(false);
  function clearChat() {
    if (streaming) return;
    loeschenOffen = true;
  }
  async function wirklichLoeschen() {
    loeschenOffen = false;
    try {
      await fetch('/api/chat/clear', { method: 'POST' });
    } catch {}
    messages = [];
  }

  async function scrollBottom() {
    await tick();
    if (scrollBox) scrollBox.scrollTop = scrollBox.scrollHeight;
    amEnde = true;
  }

  /* Unten festhalten: Wer am Ende des Verlaufs steht, bleibt dort — auch
     wenn die Bildschirmtastatur aufgeht, die Eingabe waechst oder das
     Handy gedreht wird. Am Handy verschwand die letzte Antwort sonst hinter
     der Eingabeleiste (Testbericht). Wer nach oben gescrollt hat, um etwas
     nachzulesen, wird dagegen nicht nach unten gerissen. */
  let amEnde = true;
  function beimScrollen() {
    if (!scrollBox) return;
    amEnde = scrollBox.scrollHeight - scrollBox.scrollTop - scrollBox.clientHeight < 48;
  }
  function festhalten() {
    if (amEnde && scrollBox) scrollBox.scrollTop = scrollBox.scrollHeight;
  }
  onMount(() => {
    const ro = new ResizeObserver(festhalten);
    if (scrollBox) ro.observe(scrollBox);
    const vv = window.visualViewport;
    vv?.addEventListener('resize', festhalten);
    return () => { ro.disconnect(); vv?.removeEventListener('resize', festhalten); };
  });

  function onKey(e) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  }
</script>

<svelte:head><title>{t('chat.seitentitel')}</title></svelte:head>

<Fenster bind:offen={loeschenOffen} titel={t('chat.verlaufLoeschenFrage')} id="chat-loeschen">
  {#snippet knoepfe()}
    <button class="haupt" onclick={wirklichLoeschen}>{t('chat.verlaufLoeschen')}</button>
    <button class="neben" onclick={() => (loeschenOffen = false)}>{t('allgemein.abbrechen')}</button>
  {/snippet}
</Fenster>

<div class="chat" id="inhalt">
  <h1 class="sr-only">{t('chat.ueberschriftSr')}</h1>

  <header>
    <div class="spalte kopf">
      <div>
        <h2>{t('chat.titel')}</h2>
        <p class="sub">{t('chat.verlaufHinweis')}</p>
      </div>
      <button class="sekundaer" onclick={clearChat} disabled={streaming || !messages.length}>
        {t('chat.verlaufLoeschen')}
      </button>
    </div>
  </header>

  <div class="verlauf" bind:this={scrollBox} onscroll={beimScrollen}>
    <div class="spalte strang">
      {#if loadingHistory}
        <p class="status">{t('chat.ladeVerlauf')}</p>
      {:else if !messages.length}
        <div class="start">
          <p class="start-text">{t('chat.start')}</p>
          <div class="chips">
            {#each suggestions as s (s.key)}
              <button class="chip" onclick={() => sendChip(s)} disabled={streaming || uebernimmt}>
                {s.prompt}
                {#if !mitPersonen.length && vorbereitet(s)}<span class="bereit"><span aria-hidden="true">✓</span><span class="sr-only">{t('chat.vorbereitet')}</span></span>{/if}
              </button>
            {/each}
          </div>
        </div>
      {/if}

      <!-- Schluessel muessen eindeutig sein: aus der Historie geladene Nachrichten
           haben eine DB-id, lokal angehaengte nicht. Ohne Praefix kollidiert die
           DB-id 2 mit dem Index 2 einer neuen Nachricht → each_key_duplicate,
           und die Seite reagiert nicht mehr. -->
      {#each messages as m, i (m.id != null ? `db${m.id}` : `tmp${i}`)}
        {#if m.role === 'user'}
          <p class="msg ich">{m.content}</p>
          {#if m.mit?.length}<p class="mit-zeile">{t('chat.mitNamen', { namen: m.mit.join(', ') })}</p>{/if}
        {:else}
          <!-- Der Inhalt steht bewusst dicht am Tag: .msg traegt pre-wrap, jede
               Einrueckung im Quelltext wuerde sonst mitgerendert. -->
          {#if m.fehler || m.status === 'error'}
            <p class="msg ki fehler">{m.fehler ? t(m.fehler.key, m.fehler.werte) : m.content}</p>
          {:else}
            <div class="msg ki"><KiText text={m.content} streaming={m.status === 'streaming'} links={m.links} /></div>
          {/if}
        {/if}
      {/each}

      {#if letzteFrage && !streaming}
        <div class="retry-zeile">
          <button class="sekundaer" onclick={() => { const frage = letzteFrage; letzteFrage = ''; input = frage; send(); }}>
            <span aria-hidden="true">⟳</span> {t('chat.erneut')}
          </button>
        </div>
      {/if}

      <!-- Das Modell denkt erst nach und schreibt dann — vor dem Ende des
           Nachdenkens kommt kein sichtbarer Text. Deshalb sagen wir von der
           ersten Sekunde an, was gerade passiert, statt nur zu blinken. -->
      {#if streaming}
        <p class="geduld">
          {#if streamingNow >= 90}
            {t('chat.geduldLang')}
          {:else}
            {t('chat.geduldVor')}<strong>{t('chat.geduldDauer')}</strong>{t('chat.geduldNach')}
          {/if}
          <span class="verstrichen">{Math.floor(streamingNow / 60)}:{(streamingNow % 60).toString().padStart(2,'0')}</span>
        </p>
      {/if}
    </div>
  </div>

  <div class="eingabe">
    {#if gemeinsam?.freigegeben && gemeinsam.personen.length}
      <div class="spalte gruppe" role="group" aria-label={t('chat.gemeinsamHinweis')}>
        <span class="gruppe-titel">{t('chat.gemeinsamMit')}</span>
        {#each gemeinsam.personen as p (p.id)}
          <button class="mit-chip" class:an={mit.includes(p.id)} aria-pressed={mit.includes(p.id)}
                  onclick={() => mitUmschalten(p.id)} disabled={streaming}>
            {#if mit.includes(p.id)}<span aria-hidden="true">✓</span>{/if}{p.name}
          </button>
        {/each}
        {#each erkannt as p (p.id)}
          <button class="vorschlag-chip" onclick={() => mitUmschalten(p.id)} disabled={streaming}>
            {t('chat.mitnehmen', { name: p.name })}
          </button>
        {/each}
      </div>
      {#if mitPersonen.length}
        <!-- Die Auswahl kommt auch von der Seite "Gemeinsam" mit. Damit niemand
             aus Versehen "fuer euch" fragt, steht es ausdruecklich da - mit
             einem Klick zurueck zur Einzelfrage. -->
        <p class="spalte fuer-wen">
          {t('chat.fuerEuch', { namen: mitPersonen.map((p) => p.name).join(', ') })}
          <button class="nur-ich" onclick={() => { mit = []; auswahlSpeichern([]); }}
                  disabled={streaming}>{t('chat.nurFuerMich')}</button>
        </p>
      {/if}
    {/if}
    <div class="spalte zeile">
      <textarea
        bind:value={input}
        onkeydown={onKey}
        placeholder={streaming ? t('chat.platzhalterAntwortet') : mit.length ? t('chat.platzhalterGruppe')
                     : beruehrung ? t('chat.platzhalterTouch') : t('chat.platzhalter')}
        disabled={streaming}
        rows="2"
        aria-label={t('chat.nachricht')}
      ></textarea>
      <button class="senden" onclick={send} disabled={streaming || !input.trim()}
              aria-label={t('chat.senden')}>
        {streaming ? '…' : '↑'}
      </button>
    </div>
  </div>
</div>

<style>
  /* Der Chat fuellt den Rest des Fensters, damit die Eingabezeile unten
     stehen bleibt. Die Leistenhoehe kommt aus --topbar-h (im Layout gesetzt)
     statt aus einer geratenen Zahl — dort standen 52px, die Leiste misst
     aber 61px, das Fenster war also zu hoch und erzeugte eine Bildlaufleiste.
     dvh statt vh, weil mobile Browser die Adressleiste ein- und ausblenden. */
  .chat {
    display: flex; flex-direction: column;
    height: calc(100dvh - var(--topbar-h, 61px));
    font-family: var(--font-ui); color: var(--text);
  }

  /* Eine gemeinsame Spalte fuer Kopf, Verlauf und Eingabe. Bei voller
     Fensterbreite klebten Frage und Antwort sonst an gegenueberliegenden
     Bildschirmraendern. */
  .spalte { width: 100%; max-width: 900px; margin: 0 auto; box-sizing: border-box; }

  header { padding: var(--s-5) var(--s-5) var(--s-4); }
  .kopf {
    display: flex; align-items: flex-start; justify-content: space-between;
    gap: var(--s-4);
  }
  .kopf h2 {
    margin: 0; font-family: var(--font-display); font-size: 30px;
    font-weight: 600; letter-spacing: 0.01em;
  }
  .sub { margin: var(--s-1) 0 0; font-size: 13px; color: var(--text-dim); }

  /* Alle Knoepfe ausser Senden: Rand statt Flaeche. */
  .sekundaer {
    flex: none; background: transparent;
    border: 1px solid var(--border-strong); color: var(--text-muted);
    min-height: 38px; padding: 0 var(--s-4); border-radius: var(--r-full);
    font-family: var(--font-ui); font-size: 13px; cursor: pointer;
    white-space: nowrap;
    transition: border-color var(--dur-fast) var(--ease),
                color var(--dur-fast) var(--ease);
  }
  .sekundaer:hover:not(:disabled) { border-color: var(--accent); color: var(--accent); }
  .sekundaer:disabled { opacity: 0.4; cursor: not-allowed; }

  .verlauf { flex: 1; overflow-y: auto; padding: var(--s-2) var(--s-5) var(--s-6); }
  .strang { display: flex; flex-direction: column; gap: var(--s-4); }

  /* Zustandsmeldung des Systems, nicht Rede der KI — deshalb Grotesk. */
  .status {
    margin: 0; padding: var(--s-5) 0; white-space: normal;
    color: var(--text-dim); font-size: 14px;
  }

  .start { padding: var(--s-6) 0 var(--s-2); }
  /* Die Begruessung ist fest im Quelltext: hier darf kein pre-wrap greifen. */
  .start-text {
    margin: 0; white-space: normal;
    font-family: var(--font-display); font-style: italic;
    font-size: 19px; color: var(--gold-bright); line-height: 1.5;
  }

  .chips { display: flex; flex-wrap: wrap; gap: var(--s-2); margin-top: var(--s-5); }
  .chip {
    display: inline-flex; align-items: center; gap: var(--s-2);
    background: transparent; border: 1px solid var(--border-strong);
    color: var(--text-muted); min-height: 38px; padding: var(--s-2) var(--s-4);
    border-radius: var(--r-full); font-family: var(--font-ui); font-size: 13px;
    text-align: left; cursor: pointer;
    transition: border-color var(--dur-fast) var(--ease),
                color var(--dur-fast) var(--ease);
  }
  .chip:hover:not(:disabled) { border-color: var(--accent); color: var(--accent); }
  .chip:disabled { opacity: 0.4; cursor: not-allowed; }
  /* Der Haken sagt: die Antwort liegt schon bereit und kommt ohne Wartezeit. */
  .bereit { color: var(--accent); font-size: 12px; line-height: 1; }

  /* pre-wrap gehoert nur an Text, der aus dem Modell oder von der Tastatur
     kommt — dort stehen Absaetze drin. */
  .msg {
    max-width: 78%; margin: 0; line-height: 1.55;
    white-space: pre-wrap; overflow-wrap: anywhere;
  }
  .msg.ich {
    align-self: flex-end; background: var(--layer-3); color: var(--text);
    font-size: 14px; padding: var(--s-3) var(--s-4);
    border-radius: var(--r-lg) var(--r-lg) var(--r-sm) var(--r-lg);
  }
  /* Die KI spricht Serif und ohne Blase — dieselbe Erscheinung wie im Dock,
     damit der Wechsel ins Vollbild nichts veraendert. Aufrecht statt kursiv,
     weil hier ganze Absaetze stehen und nicht ein Satz Begruendung. */
  /* Kursiv gehoert zur Stimme der KI: Hero, Karten und das Chat-Fenster
     setzen sie so, hier fehlte sie. */
  .msg.ki {
    align-self: flex-start; font-family: var(--font-display); font-style: italic;
    font-size: 17px; color: var(--gold-bright); line-height: 1.55;
  }
  /* Die Antwort setzt Absaetze und Listen selbst (KiText) — pre-wrap wuerde
     dort die Einrueckung der Vorlage mitrendern. */
  div.msg.ki { white-space: normal; }
  /* Aufzaehlungen aufrecht und in Textfarbe: eine Liste von Titeln liest
     sich so besser als ein Block Goldkursiv. */
  div.msg.ki :global(ul), div.msg.ki :global(ol) {
    font-style: normal; color: var(--text); font-size: 16px;
  }
  /* Eine Fehlermeldung ist Systemtext, nicht die Stimme des Modells — sie
     setzt deshalb auch die Kursive von .msg.ki wieder zurueck. */
  .msg.ki.fehler {
    color: var(--danger); font-family: var(--font-ui); font-style: normal;
    font-size: 14px;
  }

  .retry-zeile { display: flex; justify-content: center; }

  /* Fest im Quelltext stehender Hinweis: white-space normal, sonst stuende
     die Einrueckung der Vorlage sichtbar in der Seite. */
  .geduld {
    margin: 0; white-space: normal; text-align: center;
    background: var(--gold-wash); border-radius: var(--r-md);
    padding: var(--s-3) var(--s-4);
    color: var(--text-dim); font-size: 13px; line-height: 1.55;
  }
  .geduld strong { color: var(--accent); font-weight: 600; }
  /* Gemessene Zeit — Grotesk, mit festen Ziffernbreiten gegen das Zappeln. */
  .verstrichen {
    display: inline-block; margin-left: var(--s-2);
    color: var(--accent); font-variant-numeric: tabular-nums;
  }

  /* Wer bei der Frage mitschaute — klein unter der eigenen Blase. */
  .mit-zeile {
    align-self: flex-end; margin: calc(-1 * var(--s-3)) 0 0; white-space: normal;
    font-size: 12px; color: var(--text-dim);
  }

  /* Gemeinsam schauen: Auswahl ueber dem Eingabefeld, so knapp wie die
     Vorschlags-Chips oben. */
  .gruppe {
    display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-2);
    margin-bottom: var(--s-3);
  }
  .gruppe-titel { font-size: 12px; color: var(--text-dim); margin-right: var(--s-1); }
  .fuer-wen {
    margin: calc(-1 * var(--s-1)) auto var(--s-3); font-size: 12px; color: var(--gold-bright);
    display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-2);
  }
  .nur-ich {
    background: none; border: 0; padding: 0; cursor: pointer; font: inherit;
    color: var(--text-muted); text-decoration: underline;
  }
  .nur-ich:hover:not(:disabled) { color: var(--accent); }
  .mit-chip, .vorschlag-chip {
    display: inline-flex; align-items: center; gap: var(--s-1);
    min-height: 32px; padding: 0 var(--s-3); border-radius: var(--r-full);
    background: transparent; border: 1px solid var(--border-strong); color: var(--text-muted);
    font-family: var(--font-ui); font-size: 13px; cursor: pointer;
    transition: border-color var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease);
  }
  .mit-chip:hover:not(:disabled), .vorschlag-chip:hover:not(:disabled) {
    border-color: var(--accent); color: var(--accent);
  }
  .mit-chip.an { background: var(--gold-wash); border-color: var(--gold-ring); color: var(--gold-bright); }
  .vorschlag-chip { border-style: dashed; color: var(--accent); }
  .mit-chip:disabled, .vorschlag-chip:disabled { opacity: 0.4; cursor: not-allowed; }

  /* Die hellere Flaeche trennt Eingabe und Verlauf, nicht ein Strich. */
  .eingabe { background: var(--layer-1); padding: var(--s-4) var(--s-5); }
  .zeile { display: flex; align-items: flex-end; gap: var(--s-3); }
  .zeile textarea {
    flex: 1; min-width: 0; resize: none;
    background: var(--layer-2); color: var(--text);
    border: 1px solid transparent; border-radius: var(--r-lg);
    padding: var(--s-3) var(--s-4); outline: 0;
    font-family: var(--font-ui); font-size: 15px; line-height: 1.5;
    transition: border-color var(--dur-base) var(--ease),
                box-shadow var(--dur-base) var(--ease);
  }
  .zeile textarea:focus {
    border-color: var(--gold-ring); box-shadow: 0 0 0 4px var(--gold-wash);
  }
  .zeile textarea::placeholder { color: var(--text-dim); }
  .zeile textarea:disabled { opacity: 0.6; }

  /* Der einzige Vollgold-Knopf dieser Seite — Senden ist, worum es hier geht. */
  .senden {
    flex: none; width: 48px; height: 48px; border: 0; border-radius: 50%;
    background: var(--accent); color: var(--bg);
    font-size: 18px; cursor: pointer;
    transition: background var(--dur-fast) var(--ease);
  }
  .senden:hover:not(:disabled) { background: var(--gold-bright); }
  .senden:disabled { opacity: 0.4; cursor: default; }

  @media (max-width: 820px) {
    header { padding: var(--s-4) var(--s-4) var(--s-3); }
    .kopf h2 { font-size: 24px; }
    .verlauf { padding: var(--s-2) var(--s-4) var(--s-5); }
    .msg { max-width: 92%; }
    .chip, .sekundaer, .mit-chip, .vorschlag-chip { min-height: 44px; }
    .eingabe {
      padding: var(--s-3) var(--s-4);
      padding-bottom: calc(var(--s-3) + env(safe-area-inset-bottom));
    }
    /* 16px verhindert, dass iOS beim Fokus in das Feld hineinzoomt. */
    .zeile textarea { font-size: 16px; min-height: 44px; }
  }
</style>
