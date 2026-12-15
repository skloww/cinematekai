<script>
  /* Fenster im Design der App, statt des grauen Browser-Fensters (confirm()).

     Natives <dialog> mit showModal(): der Fokus bleibt im Fenster, Escape
     schliesst, der Rest der Seite ist fuer Screenreader ausgeblendet.

     `offen` (bindbar) steuert es. Schliesst die Person es selbst (Escape,
     Klick auf den abgedunkelten Rand), wird `offen` falsch und
     `onschliessen` gerufen; ein Schliessen aus dem Code (offen = false) ruft
     es nicht. Die Knoepfe kommen als Snippet `knoepfe` - die Klassen
     haupt, neben und link sind vorbereitet -, was darunter steht (Fehler,
     Kleingedrucktes) als Snippet `fuss`.

     Beispiel:
       <Fenster bind:offen titel="Wirklich?" id="frage">
         <p>Erklaerung</p>
         {#snippet knoepfe()}
           <button class="haupt" onclick={ja}>Ja</button>
           <button class="neben" onclick={() => (offen = false)}>Nein</button>
         {/snippet}
       </Fenster> */
  let {
    offen = $bindable(false),
    titel = '',
    marke = '',
    id = 'fenster',
    klickDaneben = true,
    onschliessen = () => {},
    children,
    knoepfe,
    fuss,
  } = $props();

  let dialog = $state(/** @type {HTMLDialogElement|null} */(null));

  $effect(() => {
    if (!dialog) return;
    if (offen && !dialog.open) dialog.showModal();
    else if (!offen && dialog.open) dialog.close();
  });

  function beimSchliessen() {
    if (!offen) return;          // aus dem Code geschlossen
    offen = false;
    onschliessen();
  }

  // Klick auf den Rand (das <dialog> selbst, nicht sein Inhalt)
  function randKlick(e) {
    if (klickDaneben && e.target === dialog) dialog.close();
  }
</script>

<dialog bind:this={dialog} class="fenster" aria-labelledby={titel ? `${id}-titel` : undefined}
        onclose={beimSchliessen} onclick={randKlick}>
  <div class="inhalt">
    {#if marke}<span class="marke">{marke}</span>{/if}
    {#if titel}<h2 id="{id}-titel">{titel}</h2>{/if}
    {@render children?.()}
    {#if knoepfe}<div class="knoepfe">{@render knoepfe()}</div>{/if}
    {@render fuss?.()}
  </div>
</dialog>

<style>
  .fenster {
    width: min(520px, calc(100vw - 32px)); box-sizing: border-box;
    padding: 0; margin: auto;
    background: var(--layer-1); color: var(--text);
    border: 1px solid var(--border-strong); border-radius: var(--r-lg);
    box-shadow: var(--elev-2, 0 20px 60px rgba(0, 0, 0, 0.6));
    font-family: var(--font-ui);
  }
  .fenster::backdrop { background: rgba(0, 0, 0, 0.62); }
  .inhalt { padding: var(--s-6); max-height: calc(100dvh - 64px); overflow-y: auto; box-sizing: border-box; }

  .marke {
    display: inline-block; margin-bottom: var(--s-3);
    font-size: 11px; font-weight: 600; letter-spacing: 0.12em; text-transform: uppercase;
    color: var(--bg); background: var(--accent);
    border-radius: var(--r-full); padding: 2px 10px;
  }
  h2 {
    margin: 0 0 var(--s-3);
    font-family: var(--font-display); font-size: 28px; font-weight: 600; letter-spacing: 0.01em;
  }
  .inhalt :global(p) { margin: 0 0 var(--s-3); line-height: 1.55; color: var(--text-muted); font-size: 15px; }
  .inhalt :global(.klein) { font-size: 12px; color: var(--text-dim); margin: 0; }
  .inhalt :global(.leise) { font-size: 13px; color: var(--text-dim); }
  .inhalt :global(.fehler) { color: var(--danger); font-size: 13px; }
  .inhalt :global(.frage) {
    font-family: var(--font-display); font-style: italic; font-size: 19px;
    color: var(--gold-bright); margin-top: var(--s-4);
  }
  .knoepfe {
    display: flex; flex-wrap: wrap; align-items: center; gap: var(--s-3);
    margin: var(--s-4) 0 var(--s-3);
  }
  .knoepfe :global(.haupt) {
    min-height: 44px; padding: 0 var(--s-5);
    background: var(--accent); color: var(--bg); border: 0;
    border-radius: var(--r-full); cursor: pointer;
    font-family: var(--font-ui); font-size: 14px; font-weight: 500;
    transition: background var(--dur-fast) var(--ease);
  }
  .knoepfe :global(.haupt:hover:not(:disabled)) { background: var(--gold-bright); }
  .knoepfe :global(.neben) {
    min-height: 44px; padding: 0 var(--s-4);
    background: transparent; color: var(--text-muted);
    border: 1px solid var(--border-strong); border-radius: var(--r-full);
    font-family: var(--font-ui); font-size: 14px; cursor: pointer;
    transition: border-color var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease);
  }
  .knoepfe :global(.neben:hover:not(:disabled)) { border-color: var(--accent); color: var(--accent); }
  .knoepfe :global(.link) {
    min-height: 44px; padding: 0 var(--s-2);
    background: none; border: 0; cursor: pointer;
    color: var(--text-muted); text-decoration: underline; font: inherit; font-size: 14px;
  }
  .knoepfe :global(.link:hover:not(:disabled)) { color: var(--accent); }
  .knoepfe :global(button:disabled) { opacity: 0.5; cursor: wait; }

  @media (max-width: 820px) {
    .inhalt { padding: var(--s-5) var(--s-4); }
    h2 { font-size: 24px; }
    .knoepfe :global(.haupt), .knoepfe :global(.neben) { flex: 1 1 140px; }
  }
</style>
