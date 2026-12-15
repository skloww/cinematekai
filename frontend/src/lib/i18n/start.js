/* Texte der Startseite (src/routes/+page.svelte). */
export default {
  de: {
    startseite: 'CinematekAI — Startseite',

    // Datenstand ganz unten
    standHeute: 'Stand: heute, {uhr}',
    standGestern: 'Stand: gestern, {uhr}',
    standTag: 'Stand: {tag}, {uhr}',
    letzterAbgleich: 'Letzter Abgleich mit Jellyfin',

    // Begruendung aus tmdb_because, wenn die KI nichts geschrieben hat
    tmdbNebenZwei: 'Taucht bei TMDB immer wieder neben „{a}“ und „{b}“ auf.',
    tmdbNebenEins: 'Taucht bei TMDB immer wieder neben „{a}“ auf.',

    // Rueckmeldung zum Ausblenden
    ausgeblendet: '„{name}“ ausgeblendet — 60 Tage',
    ausblendenFehler: 'Ausblenden hat nicht geklappt.',
    wiederEingeblendet: 'Wieder eingeblendet.',
    rueckgaengigFehler: 'Rückgängig hat nicht geklappt.',
    rueckgaengig: 'Rückgängig',

    // Lade- und Fehlerzustand
    ladeEmpfehlungen: 'Lade Empfehlungen…',
    ladeFehler: 'Die Startseite konnte nicht geladen werden — CinematekAI ist gerade nicht erreichbar.',
    erneutVersuchen: 'Erneut versuchen',

    // Hero
    filmDesTages: 'Film des Tages',
    filmDesTagesKi: 'Film des Tages · KI-kuratiert',

    // Fakten
    minuten: '{n} min',
    folgen: ({ n }) => `${n} Folgen`,
    folgenVon: '{gesehen} / {gesamt} Folgen',

    // Weiterschauen
    weiterschauen: 'Weiterschauen',
    weiterschauenSub: 'wo du stehen geblieben bist',
    weiterschauenSubReihen: 'wo du stehen geblieben bist – und der nächste Teil deiner Filmreihen',
    naechsteFolge: 'Nächste Folge',
    folgeMinuten: ({ n, geschaetzt }) => `${geschaetzt ? 'ca. ' : ''}${n} min`,
    teilVon: 'Teil {n} von {gesamt}',
    nochMinuten: 'Noch {n} min',
    weiterMitTeil: 'weiter mit {name}',

    // Diese Woche
    dieseWoche: 'Diese Woche',
    serieDerWoche: 'Serie der Woche',
    weiterOderWeg: 'Weiter oder weg?',
    weiterMit: 'weiter mit {folge}',
    coqGrund: 'Du hast nur ein paar Folgen geschaut und dann nichts mehr.',
    coqBehalten: 'Gut – die Serie bleibt in „Weiterschauen“.',
    coqWeggelegt: 'Aus dem Stapel: Die Serie taucht in „Weiterschauen“ nicht mehr auf.',
    weitermachen: 'Weitermachen',
    ausDemStapel: 'Aus dem Stapel',

    // Kuratiert
    auchInteressant: 'Auch interessant',
    rausAusDerBlase: 'Raus aus der Blase',
    rausAusDerBlaseSub: 'Genres, die sonst selten bei dir vorkommen',
    fehltInSammlung: 'Fehlt in deiner Sammlung',
    ausTmdb: 'Aus TMDB-Empfehlungen',
    nichtInJellyfin: 'Nicht in Jellyfin',
    anfragen: 'Anfragen ↗',
    schonAngefragt: 'Schon angefragt',
    vonDirAngefragt: 'Von dir angefragt',
    vonDirAngefragtSub: 'In Seerr gewünscht – jetzt ist es da',
    angefragtWann: 'Angefragt {wann}',
    tmdbQuelle: 'Quelle der Titel und Poster: TMDB – The Movie Database (öffnet in neuem Tab)',

    // Wie viel Zeit hast du?
    wieVielZeit: 'Wie viel Zeit hast du?',
    bisMin: 'Bis {n} min',
    // by-time liefert seit Paket 4 auch die naechste Folge laufender Serien.
    zeitKurz: 'Kurzer Film oder Folge',
    zeitKompakt: 'Kompakter Film',
    zeitNormal: 'Normaler Abend',
    zeitViel: 'Ich hab Zeit',
    suche: 'Suche…',
    passendUngesehen: ({ n }) => `${n} passende Filme ungesehen`,
    bisMinuten: 'Bis {n} Minuten',
    nichtsImZeitfenster: 'Nichts Ungesehenes in diesem Zeitfenster.',

    // Archiv
    merkliste: 'Deine Merkliste',
    serie: 'Serie',
    ausDeinenSerien: 'Aus deinen Serien',
    alleSerien: 'alle Serien',
    laeuft: 'Wird fortgesetzt',
    zuletztHinzugefuegt: 'Zuletzt hinzugefügt',
    alleFilme: 'alle Filme',
  },
  en: {
    startseite: 'CinematekAI — Home',

    // Datenstand ganz unten
    standHeute: 'Updated today, {uhr}',
    standGestern: 'Updated yesterday, {uhr}',
    standTag: 'Updated {tag}, {uhr}',
    letzterAbgleich: 'Last sync with Jellyfin',

    // Begruendung aus tmdb_because, wenn die KI nichts geschrieben hat
    tmdbNebenZwei: 'Keeps showing up on TMDB next to “{a}” and “{b}”.',
    tmdbNebenEins: 'Keeps showing up on TMDB next to “{a}”.',

    // Rueckmeldung zum Ausblenden
    ausgeblendet: '“{name}” hidden — 60 days',
    ausblendenFehler: "Couldn't hide it.",
    wiederEingeblendet: 'Shown again.',
    rueckgaengigFehler: "Couldn't undo it.",
    rueckgaengig: 'Undo',

    // Lade- und Fehlerzustand
    ladeEmpfehlungen: 'Loading recommendations…',
    ladeFehler: "The home page couldn't be loaded — CinematekAI can't be reached right now.",
    erneutVersuchen: 'Try again',

    // Hero
    filmDesTages: 'Movie of the Day',
    filmDesTagesKi: 'Movie of the Day · AI-curated',

    // Fakten
    minuten: '{n} min',
    folgen: ({ n }) => (n === 1 ? '1 episode' : `${n} episodes`),
    folgenVon: '{gesehen} / {gesamt} episodes',

    // Weiterschauen
    weiterschauen: 'Continue watching',
    weiterschauenSub: 'where you left off',
    weiterschauenSubReihen: 'where you left off – plus the next part of your film series',
    naechsteFolge: 'Next episode',
    folgeMinuten: ({ n, geschaetzt }) => `${geschaetzt ? 'approx. ' : ''}${n} min`,
    teilVon: 'Part {n} of {gesamt}',
    nochMinuten: '{n} min left',
    weiterMitTeil: 'next: {name}',

    // Diese Woche
    dieseWoche: 'This week',
    serieDerWoche: 'Series of the week',
    weiterOderWeg: 'Keep going or drop it?',
    weiterMit: 'next: {folge}',
    coqGrund: 'You watched a few episodes and then stopped.',
    coqBehalten: 'Got it – the series stays in “Continue watching”.',
    coqWeggelegt: 'Dropped: the series won’t show up in “Continue watching” anymore.',
    weitermachen: 'Keep watching',
    ausDemStapel: 'Drop it',

    // Kuratiert
    auchInteressant: 'Also worth a look',
    rausAusDerBlase: 'Out of your bubble',
    rausAusDerBlaseSub: "Genres you don't usually watch",
    fehltInSammlung: 'Missing from your collection',
    ausTmdb: 'From TMDB recommendations',
    nichtInJellyfin: 'Not in Jellyfin',
    anfragen: 'Request ↗',
    schonAngefragt: 'Already requested',
    vonDirAngefragt: 'You requested',
    vonDirAngefragtSub: 'Wished for in Seerr – now it’s here',
    angefragtWann: 'Requested {wann}',
    tmdbQuelle: 'Source of titles and posters: TMDB – The Movie Database (opens in a new tab)',

    // Wie viel Zeit hast du?
    wieVielZeit: 'How much time do you have?',
    bisMin: 'Up to {n} min',
    // by-time liefert nur Filme — "One episode" versprach etwas anderes.
    zeitKurz: 'Short film or an episode',
    zeitKompakt: 'A compact movie',
    zeitNormal: 'A regular evening',
    zeitViel: "I've got time",
    suche: 'Searching…',
    passendUngesehen: ({ n }) => (n === 1
      ? '1 matching unwatched movie'
      : `${n} matching unwatched movies`),
    bisMinuten: 'Up to {n} minutes',
    nichtsImZeitfenster: 'Nothing unwatched in this time slot.',

    // Archiv
    merkliste: 'Your watchlist',
    serie: 'Series',
    ausDeinenSerien: 'From your series',
    alleSerien: 'all series',
    laeuft: 'Continuing',
    zuletztHinzugefuegt: 'Recently added',
    alleFilme: 'all movies',
  },
};
