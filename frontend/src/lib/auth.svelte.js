/** Reactive auth state for CinematekAI. Mutate properties, never reassign. */
import { sprachWaehlen, vorgabeUebernehmen } from '$lib/i18n.svelte.js';

export let user = $state({
  loggedIn: false,
  userId: null,
  displayName: '',
  isAdmin: false,
  username: '',
  // Gemeinsam schauen: macht mit / hat sich entschieden / es gibt andere Konten
  gemeinsam: false,
  gemeinsamGefragt: true,
  gemeinsamAndere: false,
  // Wartende "Gemeinsam gesehen"-Nachfragen und -Hinweise (GesehenFrage.svelte)
  gesehenOffen: 0,
  // Offene Wisch-/Veto-Runden, in denen die Person noch abstimmen kann (RundenHinweis.svelte)
  rundenOffen: 0,
  // Noch kein Abgleich mit Jellyfin: bis dahin zeigt das Backend nichts
  // (sichtbarkeit.py), die Leiste zeigt einen Hinweis (+layout.svelte).
  abgleichAusstehend: false,
  abgleichTypen: [],          // ['movie'], ['series'] oder beide
  // Nur Admins: das Hauptmodell scheitert gerade in Folge (Punkt an "Admin").
  kiWarnung: false,
  // Neues Konto mit kaum Bewertungen: die Startseite bietet den Quick Start an.
  schnellstart: false,
  // Trailer-Modus nicht "aus": die Startseite laedt den Clip beim Film des Tages.
  trailer: true,
});

/* Version des laufenden Backends, für den Abspann. Kommt mit /api/auth/me,
   das ohnehin bei jedem Laden und nach jeder Anmeldung abgefragt wird — so
   braucht es dafür keine eigene Anfrage. Bleibt beim Abmelden stehen: die
   Version hängt nicht am Nutzer. */
export let backend = $state({ version: '' });

export async function fetchMe() {
  try {
    const r = await fetch('/api/auth/me');
    if (!r.ok) { _reset(); return; }
    const d = await r.json();
    if (d.logged_in) {
      if (d.version) backend.version = d.version;
      user.loggedIn = true;
      user.userId = d.user_id;
      user.displayName = d.display_name;
      user.isAdmin = d.is_admin;
      user.username = d.jellyfin_username;
      user.gemeinsam = !!d.gemeinsam;
      // Fehlt das Feld (aelteres Backend), gilt es als gefragt: kein Hinweis.
      user.gemeinsamGefragt = d.gemeinsam_gefragt !== false;
      user.gemeinsamAndere = !!d.gemeinsam_andere;
      user.gesehenOffen = Number(d.gesehen_offen) || 0;
      user.rundenOffen = Number(d.runden_offen) || 0;
      user.abgleichAusstehend = !!d.abgleich_ausstehend;
      user.abgleichTypen = Array.isArray(d.abgleich_typen) ? d.abgleich_typen : [];
      user.kiWarnung = !!d.ki_warnung;
      user.schnellstart = !!d.schnellstart;
      // Fehlt das Feld (aelteres Backend), bleibt es wie bisher: Trailer an.
      user.trailer = d.trailer !== false;
      // Eigene Wahl des Nutzers gewinnt (gilt auf jedem Geraet); ohne
      // eigene Wahl nur die Vorgabe, falls dieser Browser nichts gewaehlt hat.
      if (d.sprache_gewaehlt) sprachWaehlen(d.sprache);
      else if (d.sprache) vorgabeUebernehmen(d.sprache);
    } else {
      _reset();
    }
  } catch {
    _reset();
  }
}

export async function doLogout() {
  await fetch('/api/auth/logout', { method: 'POST' });
  _reset();
}

function _reset() {
  user.loggedIn = false;
  user.userId = null;
  user.displayName = '';
  user.isAdmin = false;
  user.username = '';
  user.gemeinsam = false;
  user.gemeinsamGefragt = true;
  user.gemeinsamAndere = false;
  user.gesehenOffen = 0;
  user.rundenOffen = 0;
  user.abgleichAusstehend = false;
  user.abgleichTypen = [];
  user.kiWarnung = false;
  user.schnellstart = false;
  user.trailer = true;
}
