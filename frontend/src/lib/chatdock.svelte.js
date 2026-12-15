/* Gemeinsamer Zustand des Chat-Fensters (ChatDock, im Layout).

   Bis 12/2026 hatte nur die Startseite das Fenster, mit eigenem runden
   Knopf unten rechts — der lag auf den Reihen-Pfeilen, und "Chat" in der
   Leiste fuehrte zu einer anderen Ansicht desselben Gesprächs. Jetzt
   oeffnet der ✦-Knopf in der Kopfzeile das Fenster auf jeder Seite.

   `kontext` setzt die Seite, auf der man gerade ist (Startseite: der Film
   des Tages, Film- und Serienseite: der Titel). Das Fenster nimmt ihn in
   die Frage auf, damit "Ist der was fuer Kinder?" weiss, wer gemeint ist.
   `ausloeser` ist der Knopf, der das Fenster geoeffnet hat — beim
   Schliessen kehrt der Tastaturfokus dorthin zurueck. */
export const dock = $state({ offen: false, kontext: null, ausloeser: null });

export function dockUmschalten(knopf = null) {
  if (knopf) dock.ausloeser = knopf;
  dock.offen = !dock.offen;
}

/* Fuer Seiten: Kontext setzen und beim Verlassen wieder loeschen — aber nur,
   wenn inzwischen keine andere Seite ihren eigenen gesetzt hat. Aufruf in
   einem $effect, die Rueckgabe ist dessen Aufraeumfunktion. */
export function dockKontext(text) {
  const wert = text || null;
  dock.kontext = wert;
  return () => {
    if (dock.kontext === wert) dock.kontext = null;
  };
}
