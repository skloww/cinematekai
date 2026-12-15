/* Hinweis zu den Trailer-Clips oben auf den Admin-Seiten (TrailerHinweis.svelte).
   Ein gemeinsamer Stand, damit die Einstellungsseite ihn nach einem
   yt-dlp-Update sofort neu laden kann und der Hinweis verschwindet. */
export const trailerHinweis = $state({ wert: null });

export async function trailerHinweisLaden() {
  try {
    const r = await fetch('/api/admin/trailer/hinweis');
    if (!r.ok) return;
    trailerHinweis.wert = (await r.json()).hinweis || null;
  } catch {}
}
