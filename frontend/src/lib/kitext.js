/* Antworttext des Modells in Bloecke zerlegen — Absaetze und Aufzaehlungen.
   Bewusst ohne HTML: das Ergebnis sind reine Daten, die Svelte als Text
   ausgibt. Ein Modell, das "<script>" schreibt, bekommt genau diese
   Zeichen zu sehen und nichts weiter.

   Block:   { art: 'absatz', zeilen: Teil[][] }
          | { art: 'liste', nummeriert: boolean, start: number, punkte: Teil[][] }
   Teil:    { art: 'text', text: string }
          | { art: 'fett', text: string, schluessel: string }
          | { art: 'zitat', auf: string, text: string, zu: string, schluessel: string }

   Erkannt werden "- ", "* ", "• " und "1. " / "1) " am Zeilenanfang sowie
   **fett**. Ueberschriften im Markdown-Stil ("## Titel") werden zu einer
   fetten Zeile, damit keine Rauten im Text stehen bleiben.

   Titel-Links: Fett und Text in Anfuehrungszeichen tragen einen
   ``schluessel``; die Antwort bringt dazu {schluessel: Pfad} mit
   (backend/chat_engine.py, titel_links). Die Zerlegung dort ist dieselbe
   wie hier — erst fett, dann Anfuehrungszeichen im uebrigen Text, ein Jahr
   in Klammern gehoert zum Schluessel. Aendert sich eine Seite, muss die
   andere mit. */

const PUNKT = /^\s{0,3}[-*•]\s+(.*)$/;
const NUMMER = /^\s{0,3}(\d{1,3})[.)]\s+(.*)$/;
const TITEL = /^\s{0,3}#{1,4}\s+(.*)$/;

const FETT = /\*\*([^*\n]+?)\*\*/g;
/* *Kursiv* mit einem Sternchen: zeigen wir als normalen Text. Bis 12/2026
   standen die Sternchen woertlich da ("*Guardians of the Galaxy*"). Ein
   einzelnes Sternchen im Titel ("Thunderbolts*") bleibt stehen: davor ein
   Buchstabe, also kein Anfang. */
const KURSIV = /(?<![*\p{L}\p{N}])\*(?![\s*])([^*\n]+?)(?<![\s*])\*(?![*\p{L}\p{N}])/gu;
const ZITAT = /„([^“”"\n]{1,150})([“”"])|“([^”\n]{1,150})(”)|"([^"\n]{1,150})(")|»([^«\n]{1,150})(«)|«([^»\n]{1,150})(»)/g;
const JAHR_DANACH = /^\s*\((\d{4})\)/;
const JAHR_INNEN = /^(.*?)\s*\((\d{4})\)$/;
const RAHMEN = /^[„“"»«](.*)[“”"«»]$/;

/** Schluessel einer Fundstelle wie backend/chat_engine.py _link_schluessel. */
function schluessel(innen, danach) {
  let name = innen.trim();
  let m = name.match(RAHMEN);
  if (m) name = m[1].trim();
  let jahr = null;
  m = name.match(JAHR_INNEN);
  if (m) { name = m[1].trim(); jahr = m[2]; }
  else {
    m = danach.match(JAHR_DANACH);
    if (m) jahr = m[1];
  }
  return jahr ? `${name}|${jahr}` : name;
}

/** Text ohne Fett: Anfuehrungszeichen als eigene Teile. */
function zitate(stueck, out) {
  let pos = 0;
  let m;
  ZITAT.lastIndex = 0;
  while ((m = ZITAT.exec(stueck))) {
    if (m.index > pos) out.push({ art: 'text', text: stueck.slice(pos, m.index) });
    const i = [1, 3, 5, 7, 9].find((k) => m[k] !== undefined);
    const ende = m.index + m[0].length;
    out.push({ art: 'zitat', auf: m[0][0], text: m[i], zu: m[i + 1],
               schluessel: schluessel(m[i], stueck.slice(ende)) });
    pos = ende;
  }
  if (pos < stueck.length) out.push({ art: 'text', text: stueck.slice(pos) });
}

/** @param {string} zeile */
export function teile(zeile) {
  zeile = zeile.replace(KURSIV, '$1');
  const out = [];
  let pos = 0;
  let m;
  FETT.lastIndex = 0;
  while ((m = FETT.exec(zeile))) {
    if (m.index > pos) zitate(zeile.slice(pos, m.index), out);
    const ende = m.index + m[0].length;
    out.push({ art: 'fett', text: m[1], schluessel: schluessel(m[1], zeile.slice(ende)) });
    pos = ende;
  }
  if (pos < zeile.length) zitate(zeile.slice(pos), out);
  return out;
}

/** @param {string} text */
export function bloecke(text) {
  const out = [];
  let absatz = null;
  let liste = null;
  const absatzZu = () => { if (absatz) { out.push(absatz); absatz = null; } };
  const listeZu = () => { if (liste) { out.push(liste); liste = null; } };

  for (const roh of String(text ?? '').replace(/\r\n?/g, '\n').split('\n')) {
    const zeile = roh.replace(/\s+$/, '');
    if (!zeile.trim()) { absatzZu(); listeZu(); continue; }

    const p = zeile.match(PUNKT);
    const n = p ? null : zeile.match(NUMMER);
    if (p || n) {
      absatzZu();
      const nummeriert = !!n;
      if (!liste || liste.nummeriert !== nummeriert) {
        listeZu();
        liste = { art: 'liste', nummeriert, start: n ? Number(n[1]) : 1, punkte: [] };
      }
      liste.punkte.push(teile(p ? p[1] : n[2]));
      continue;
    }

    /* Eingerueckte Fortsetzung eines Listenpunkts haengt am Punkt. */
    if (liste && /^\s{2,}\S/.test(roh)) {
      const letzter = liste.punkte[liste.punkte.length - 1];
      letzter.push({ art: 'text', text: ' ' }, ...teile(zeile.trim()));
      continue;
    }

    listeZu();
    const t = zeile.match(TITEL);
    const kopf = t ? t[1].replace(/\*\*/g, '') : '';
    const inhalt = t ? [{ art: 'fett', text: kopf, schluessel: schluessel(kopf, '') }] : teile(zeile);
    if (!absatz) absatz = { art: 'absatz', zeilen: [] };
    absatz.zeilen.push(inhalt);
  }
  absatzZu();
  listeZu();
  return out;
}
