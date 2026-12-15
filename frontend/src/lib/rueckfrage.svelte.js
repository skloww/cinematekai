/* Rueckfrage im Fenster der App statt im grauen Browser-confirm().

   Aufruf wie confirm(), nur mit await:
     if (!(await nachfragen({ titel, text, ja }))) return;
   ``ja`` ist die Beschriftung des Bestaetigungsknopfs ("Entfernen"), nicht
   "OK" - so steht im Fenster, was passiert. Abbrechen, Escape und ein Klick
   daneben antworten mit false. Das Fenster selbst (Rueckfrage.svelte) bindet
   das Layout einmal ein. Kommt eine neue Frage, bevor die alte beantwortet
   ist, gilt die alte als abgebrochen. */

export const rueckfrage = $state({ offen: false, titel: '', text: '', ja: '' });

let erledigen = /** @type {((antwort: boolean) => void) | null} */ (null);

/** @param {{titel: string, text: string, ja: string}} frage */
export function nachfragen({ titel, text, ja }) {
  erledigen?.(false);
  rueckfrage.titel = titel;
  rueckfrage.text = text;
  rueckfrage.ja = ja;
  rueckfrage.offen = true;
  return new Promise((resolve) => { erledigen = resolve; });
}

/** @param {boolean} antwort */
export function beantworten(antwort) {
  rueckfrage.offen = false;
  const fertig = erledigen;
  erledigen = null;
  fertig?.(antwort);
}
