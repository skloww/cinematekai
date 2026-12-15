<script>
  /* Schriftzug fuer Anmeldung und Einrichtung. Vorher ein Bild mit
     "CINEMATEK" — der Name der App ist CinematekAI (Testbericht). Als Text
     statt Bild: scharf auf jedem Schirm und in der Hausschrift. */
  /** @type {{ klein?: boolean }} */
  let { klein = false } = $props();
</script>

<div class="wortmarke" class:klein role="img" aria-label="CinematekAI">
  <span class="name" aria-hidden="true">CINEMATEK<span class="ki">AI</span></span>
  <span class="linie" aria-hidden="true"><span class="raute"></span></span>
</div>

<style>
  .wortmarke {
    display: flex; flex-direction: column; align-items: center;
    margin: 0 auto 10px; max-width: 100%;
  }
  .name {
    font-family: var(--font-display); font-weight: 500;
    font-size: 40px; line-height: 1.1; letter-spacing: 0.22em;
    /* Der Buchstabenabstand haengt sonst rechts als Luecke an. */
    margin-right: -0.22em;
    color: var(--accent); white-space: nowrap;
  }
  .ki { color: var(--gold-bright); font-weight: 600; }
  .linie {
    position: relative; display: block;
    width: 160px; height: 1px; margin-top: 10px;
    background: var(--gold-ring, rgba(200, 169, 110, 0.45));
  }
  .raute {
    position: absolute; left: 50%; top: 50%;
    width: 6px; height: 6px; background: var(--accent);
    transform: translate(-50%, -50%) rotate(45deg);
  }
  .klein .name { font-size: 32px; }
  @media (max-width: 420px) {
    .name { font-size: 30px; letter-spacing: 0.16em; margin-right: -0.16em; }
  }
</style>
