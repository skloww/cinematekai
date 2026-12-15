/* Rahmen der Oberfläche: obere Leiste und Abspann (+layout.svelte),
   Fehlerseite (+error.svelte) und die Unternavigation des Admin-Bereichs
   (AdminNav). */

/* Pflichthinweis aus den TMDB-API-Nutzungsbedingungen, Abschnitt 3
   „Attribution“ (https://www.themoviedb.org/api-terms-of-use, Stand
   20.10.2023), mit „product“ aus der dort zur Wahl gestellten Klammer. Die
   kürzere Fassung aus der TMDB-FAQ („…uses the TMDB API but is not endorsed
   or certified by TMDB.“) ist darin vollständig enthalten; maßgeblich ist der
   Vertragstext. Er steht nur auf Englisch, und die Regeln sagen nichts über
   Übersetzungen — deshalb zeigt die deutsche Oberfläche unter ihrer
   Übersetzung zusätzlich den Originalsatz. Wortlaut nicht verändern. */
const TMDB_HINWEIS = 'This product uses TMDB and the TMDB APIs but is not endorsed, certified, '
  + 'or otherwise approved by TMDB.';

export default {
  de: {
    // Leiste
    zumInhalt: 'Zum Inhalt springen',
    menue: 'Menü',
    home: 'Start',
    filme: 'Filme',
    serien: 'Serien',
    discover: 'Entdecken',
    gemeinsam: 'Gemeinsam',
    bewerten: 'Bewerten',
    chat: 'Chat',
    admin: 'Admin',
    assistent: 'Assistent',
    assistentOeffnen: 'Assistent öffnen – fragt auf jeder Seite mit',
    kontoMenue: 'Menü von {name}: Konto, Sprache, Abmelden',
    kiWarnung: 'Das KI-Hauptmodell scheitert gerade – Einzelheiten unter Admin',
    logout: 'Abmelden',
    laden: 'Lade…',
    abgleichAusstehend: 'Dein Konto wird gerade mit Jellyfin abgeglichen. Bis das geklappt hat, zeigt '
      + 'CinematekAI keine Titel an – so taucht nichts auf, was für dein Konto gesperrt ist. Die Seite '
      + 'lädt von selbst neu, sobald es so weit ist.',
    abgleichSerien: 'Dein Konto wird gerade mit Jellyfin abgeglichen. Filme sind schon da, Serien zeigt '
      + 'CinematekAI erst danach an – so taucht nichts auf, was für dein Konto gesperrt ist. Die Seite lädt '
      + 'von selbst neu, sobald es so weit ist.',
    abgleichFilme: 'Dein Konto wird gerade mit Jellyfin abgeglichen. Serien sind schon da, Filme zeigt '
      + 'CinematekAI erst danach an – so taucht nichts auf, was für dein Konto gesperrt ist. Die Seite lädt '
      + 'von selbst neu, sobald es so weit ist.',

    // Abspann (Quellenangabe TMDB)
    abspann: 'Abspann',
    tmdbLink: 'TMDB – The Movie Database (öffnet in neuem Tab)',
    tmdbHinweis: 'Dieses Produkt nutzt TMDB und die TMDB-APIs, wird aber von TMDB nicht befürwortet, '
      + 'zertifiziert oder anderweitig genehmigt.',
    tmdbHinweisOriginal: TMDB_HINWEIS,

    // Admin-Unternavigation
    adminBereiche: 'Admin-Bereiche',
    adminBenutzerJobs: 'Benutzer & Jobs',
    adminEinstellungen: 'Einstellungen',
    adminAufraeumen: 'Aufräumen',

    // Fehlerseite
    fehlerSeitentitel: 'Seite nicht gefunden — CinematekAI',
    nichtGefunden: 'Seite nicht gefunden',
    nurAdminsTitel: 'Nur für Admins',
    nurAdminsText: 'Diesen Bereich sehen nur Personen mit Admin-Rechten. Wenn du etwas einstellen möchtest, frag die Person, die CinematekAI eingerichtet hat.',
    meinKonto: 'Zu meinem Konto',
    schiefgelaufen: 'Da ist etwas schiefgelaufen',
    nichtGefundenText: 'Diese Adresse gibt es nicht. Vielleicht wurde der Titel aus der Bibliothek entfernt oder der Link ist veraltet.',
    unbekannterFehler: 'Unbekannter Fehler',
    fehlerCode: '(Code {status})',
    zurStartseite: 'Zur Startseite',
    zurueck: '← Zurück',
    zurFilmliste: 'Zur Filmliste',
  },
  en: {
    // Leiste
    zumInhalt: 'Skip to content',
    menue: 'Menu',
    home: 'Home',
    filme: 'Movies',
    serien: 'Series',
    discover: 'Discover',
    gemeinsam: 'Together',
    bewerten: 'Rate',
    chat: 'Chat',
    admin: 'Admin',
    assistent: 'Assistant',
    assistentOeffnen: 'Open the assistant – works on every page',
    kontoMenue: 'Menu for {name}: account, language, log out',
    kiWarnung: 'The main AI model is currently failing – details under Admin',
    logout: 'Log out',
    laden: 'Loading…',
    abgleichAusstehend: 'Your account is being matched with Jellyfin. Until that has worked, CinematekAI '
      + 'shows no titles, so nothing that is blocked for your account appears. The page reloads by itself '
      + 'once it is ready.',
    abgleichSerien: 'Your account is being matched with Jellyfin. Movies are already there; series appear once '
      + 'that has worked, so nothing that is blocked for your account shows up. The page reloads by itself '
      + 'once it is ready.',
    abgleichFilme: 'Your account is being matched with Jellyfin. Series are already there; movies appear once '
      + 'that has worked, so nothing that is blocked for your account shows up. The page reloads by itself '
      + 'once it is ready.',

    // Abspann (Quellenangabe TMDB)
    abspann: 'Credits',
    tmdbLink: 'TMDB – The Movie Database (opens in a new tab)',
    tmdbHinweis: TMDB_HINWEIS,
    // Leer: auf Englisch steht der Originalsatz schon oben.
    tmdbHinweisOriginal: '',

    // Admin-Unternavigation
    adminBereiche: 'Admin sections',
    adminBenutzerJobs: 'Users & Jobs',
    adminEinstellungen: 'Settings',
    adminAufraeumen: 'Clean-up',

    // Fehlerseite
    fehlerSeitentitel: 'Page not found — CinematekAI',
    nichtGefunden: 'Page not found',
    nurAdminsTitel: 'Admins only',
    nurAdminsText: 'Only people with admin rights can see this area. If you want to change a setting, ask whoever set up CinematekAI.',
    meinKonto: 'Go to my account',
    schiefgelaufen: 'Something went wrong',
    nichtGefundenText: "This address doesn't exist. Maybe the title was removed from the library or the link is out of date.",
    unbekannterFehler: 'Unknown error',
    fehlerCode: '(code {status})',
    zurStartseite: 'Back to home',
    zurueck: '← Back',
    zurFilmliste: 'Go to movies',
  },
};
