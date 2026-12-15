<script>
  /* Antwort des Modells mit echten Absaetzen und Aufzaehlungen statt
     "- "-Zeilen. Alles bleibt Text — kein {@html}. */
  import { bloecke } from '$lib/kitext.js';

  /* ``links``: {schluessel: Pfad} zu Titeln in Anfuehrungszeichen oder fett
     (backend/chat_engine.py titel_links) — nur Titel, die es in der
     Bibliothek gibt und die das Konto sehen darf. Kommt erst mit der fertigen
     Antwort; waehrend sie entsteht, bleibt alles Text. */
  /** @type {{ text: string, streaming?: boolean, links?: Record<string, string> }} */
  let { text, streaming = false, links = {} } = $props();

  const liste = $derived(bloecke(text));
  const ziel = (s) => (!streaming && s.schluessel && links?.[s.schluessel]) || null;
</script>

{#snippet titel(s)}{#if ziel(s)}<a class="titel" href={ziel(s)}>{s.text}</a>{:else}{s.text}{/if}{/snippet}
{#snippet zeile(teile)}{#each teile as s}{#if s.art === 'fett'}<strong>{@render titel(s)}</strong>{:else if s.art === 'zitat'}{s.auf}{@render titel(s)}{s.zu}{:else}{s.text}{/if}{/each}{/snippet}
{#snippet cursor()}<span class="cursor" aria-hidden="true"></span>{/snippet}

{#each liste as b, bi}
  {@const letzter = bi === liste.length - 1}
  {#if b.art === 'liste'}
    {#if b.nummeriert}
      <ol start={b.start}>{#each b.punkte as p, pi}<li>{@render zeile(p)}{#if streaming && letzter && pi === b.punkte.length - 1}{@render cursor()}{/if}</li>{/each}</ol>
    {:else}
      <ul>{#each b.punkte as p, pi}<li>{@render zeile(p)}{#if streaming && letzter && pi === b.punkte.length - 1}{@render cursor()}{/if}</li>{/each}</ul>
    {/if}
  {:else}
    <p>{#each b.zeilen as z, zi}{#if zi > 0}<br />{/if}{@render zeile(z)}{/each}{#if streaming && letzter}{@render cursor()}{/if}</p>
  {/if}
{:else}
  {#if streaming}<p>{@render cursor()}</p>{/if}
{/each}

<style>
  p, ul, ol { margin: 0; }
  p + p, p + ul, p + ol, ul + p, ol + p, ul + ul, ol + ol, ul + ol, ol + ul { margin-top: 0.75em; }
  ul, ol { padding-left: 1.3em; }
  li + li { margin-top: 0.35em; }
  /* Aufzaehlungszeichen in Gold, aber aufrecht — die Kursive bleibt beim Text. */
  li::marker { color: var(--accent); font-style: normal; }
  strong { font-weight: 600; color: var(--text); }
  /* Titel mit Detailseite: dezent unterstrichen, damit der Text ruhig bleibt. */
  a.titel {
    color: inherit;
    text-decoration: underline;
    text-decoration-color: var(--accent-muted);
    text-decoration-thickness: 1px;
    text-underline-offset: 3px;
    transition: color var(--dur-fast) var(--ease), text-decoration-color var(--dur-fast) var(--ease);
  }
  a.titel:hover, a.titel:focus-visible { color: var(--accent); text-decoration-color: var(--accent); }
  .cursor {
    display: inline-block; width: 7px; height: 1.1em; margin-left: 2px;
    background: var(--accent); vertical-align: -2px;
    animation: blinken 1s steps(2) infinite;
  }
  @keyframes blinken { 50% { opacity: 0; } }
</style>
