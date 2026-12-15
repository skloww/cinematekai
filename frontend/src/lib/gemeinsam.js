/* Gemeinsam schauen: die Auswahl der Mitschauenden, geteilt von der Seite
   /together und dem Chat. Sie gilt fuer diesen Browser-Tab (sessionStorage):
   wer heute Abend mit Max schaut, soll morgen nicht unbemerkt weiter "mit
   Max" fragen. Fehlt der Speicher (privates Fenster, gesperrt), gilt die
   Auswahl eben nur bis zum Neuladen. */
import { api } from './api.js';

const SCHLUESSEL = 'cinematekai_gemeinsam_mit';

export function auswahlLaden() {
  try {
    const roh = JSON.parse(sessionStorage.getItem(SCHLUESSEL) || '[]');
    return Array.isArray(roh) ? roh.filter((x) => Number.isInteger(x)) : [];
  } catch {
    return [];
  }
}

export function auswahlSpeichern(ids) {
  try { sessionStorage.setItem(SCHLUESSEL, JSON.stringify(ids)); } catch { /* ohne Speicher */ }
}

/** {freigegeben, personen: [{id, name}], max_mitschauende} oder null */
export async function statusLaden() {
  const r = await api('/api/together/status');
  return r.ok ? r.daten : null;
}

/* Erkennt Namen auswaehlbarer Personen in einem Text (fuer den Vorschlag im
   Chat). Ganzes Wort, Gross/Klein egal, mindestens drei Zeichen — "Max" in
   "Mad Max" wird trotzdem erkannt, deshalb nur ein Vorschlag zum Bestaetigen. */
export function namenImText(text, personen, ausgewaehlt) {
  const t = String(text || '');
  if (!t.trim()) return [];
  return (personen || []).filter((p) => {
    if (ausgewaehlt.includes(p.id)) return false;
    const name = String(p.name || '').trim();
    if (name.length < 3) return false;
    const muster = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    try {
      return new RegExp(`(?<![\\p{L}\\p{N}])${muster}(?![\\p{L}\\p{N}])`, 'iu').test(t);
    } catch {
      return t.toLowerCase().includes(name.toLowerCase());
    }
  });
}
