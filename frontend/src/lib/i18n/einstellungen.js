/* Texte der Einstellungsseite (routes/admin/einstellungen/+page.svelte).
   Die Formulare für Jellyfin und die KI-Anbieter haben ihr eigenes Wörterbuch
   (formular.js). Gemeinsame Wörter wie "Speichern" stehen in allgemein.js. */
export default {
  de: {
    titel: 'Einstellungen · CinematekAI',
    seitenueberschrift: 'CinematekAI — Admin: Einstellungen',
    ladeFehler: 'Einstellungen nicht geladen: {fehler}',
    abschnitte: 'Abschnitte der Einstellungen',

    // Kartennamen (Sprungliste und Überschriften)
    kJellyfin: 'Jellyfin',
    kSprachmodell: 'Sprachmodell',
    kRueckfall: 'Rückfallmodell',
    kEmbeddings: 'Embeddings',
    kTmdb: 'TMDB',
    kSeerr: 'Seerr',
    kVerwaltung: 'Radarr und Sonarr',
    kAllgemein: 'Allgemein',

    // Jellyfin, Sprachmodell, Rückfallmodell
    jellyfinText: 'Woher CinematekAI Filme, Serien und den Gesehen-Stand holt. Angemeldet wird '
      + 'weiterhin mit dem Jellyfin-Konto.',
    sprachmodellText: 'Führt den Chat, wählt den Film des Tages aus und begründet Empfehlungen. Mit einem '
      + 'Kontextfenster ab 16.000 Tokens laufen auch die KI-Auswahl und der Katalog im Chat.',
    rueckfallText: 'Springt ein, wenn das Sprachmodell nicht antwortet — z. B. ein lokales Modell als '
      + 'Ersatz für einen Cloud-Anbieter. Optional.',

    // Embeddings
    embeddingsText: 'Grundlage für die Suche nach Stimmung, die Passung in Prozent und ähnliche Titel. '
      + 'Bei einem Cloud-Anbieter gehen Titel, Handlung und Genres deiner Bibliothek an '
      + 'diesen Anbieter.',
    stand: 'Stand',
    modell: 'Modell',
    nichtEingerichtet: 'nicht eingerichtet',
    sammlung: 'Sammlung',
    vektoren: 'Vektoren',
    eingebettet: 'Eingebettet',
    eingebettetVon: '{fertig} von {gesamt}',
    fehlend: 'Fehlend',
    letzterLauf: 'Letzter Lauf',
    laufErgebnis: ({ ok, fehl }) => `${ok} ok${fehl ? `, ${fehl} fehlgeschlagen` : ''}`,
    fortschritt: '{phase}: {fertig} von {gesamt}',
    einbettungLaeuft: 'Einbettung läuft …',
    fortschrittLabel: 'Fortschritt der Einbettung',
    letzterLaufFehler: 'Letzter Lauf: {fehler}',
    skalaTitel: 'Passungs-Skala',
    skalaPassung: 'Passung {von} – {bis}',
    skalaStimmung: 'Stimmung ab {min} (Skala {von} – {bis})',
    skalaHinweis: 'Miss die Skala, sobald die Bibliothek eingebettet ist und es Nutzerprofile gibt — '
      + 'sonst passen die Prozentwerte nicht zum Modell.',
    quelleGemessen: 'gemessen',
    quelleGemessenAm: 'gemessen am {zeit}',
    quelleVoreingestellt: 'voreingestellt (Werte für bge-m3)',
    quelleVorlaeufig: 'vorläufig — für dieses Modell noch nicht gemessen',
    starte: 'Starte …',
    fehlendeEinbetten: 'Fehlende einbetten',
    allesNeuEinbetten: 'Alles neu einbetten',
    messe: 'Messe …',
    skalaNeuMessen: 'Skala neu messen',
    anbieterUndModell: 'Anbieter und Modell',
    statusNichtAbrufbar: 'Status nicht abrufbar: {fehler}',
    neuEinbettenTitel: 'Alles neu einbetten?',
    neuEinbettenJa: 'Neu einbetten',
    tokenEntfernenTitel: 'TMDB-Token entfernen?',
    entfernenJa: 'Entfernen',
    neuEinbettenFrage: 'Alle Einträge werden mit dem aktuellen Modell neu eingebettet. '
      + 'Mit einem lokalen Modell kann das Stunden dauern. Fortfahren?',
    einbettungLaeuftSchon: 'Es läuft schon eine Einbettung.',
    neuEingebettetGestartet: 'Neu-Einbettung gestartet.',
    fehlendeWerdenEingebettet: 'Fehlende Einträge werden eingebettet.',
    messeSkala: 'Messe die Skala … Das bettet einige Probe-Anfragen ein und kann etwas dauern.',
    skalaGemessen: 'Skala neu gemessen.',
    restMinute: 'noch etwa eine Minute',
    restMinuten: 'noch etwa {n} min',
    restStunden: 'noch etwa {n} h',

    // TMDB
    tmdbText: 'TMDB (The Movie Database) liefert „Wer das mochte, mochte auch“ und „Fehlt in deiner Sammlung“. '
      + 'Den Lesezugriffs-Token (API Read Access Token) gibt es kostenlos bei themoviedb.org '
      + 'unter Einstellungen → API.',
    token: 'Token',
    tokenZuerst: 'Trag zuerst den Token ein.',
    tokenGueltig: ({ zeit }) => `OK · Token gültig${zeit ? ` · ${zeit}` : ''}`,
    tokenAbgelehnt: 'TMDB lehnt den Token ab.',
    tokenEntfernenFrage: 'TMDB-Token wirklich entfernen? „Wer das mochte, mochte auch“ und „Fehlt in deiner '
      + 'Sammlung“ bekommen dann keine neuen Daten mehr.',
    tokenEntfernt: 'Token entfernt.',
    tokenEntfernen: 'Token entfernen',
    keinToken: 'Kein Token gespeichert',

    // Radarr und Sonarr (nur Links aus „Aufräumen“)
    verwaltungText: 'Mit eingetragenen Adressen führt „Aufräumen“ jeden Film direkt zu Radarr und jede '
      + 'Serie zu Sonarr – dort löschst du ihn samt Dateien. Nur in Jellyfin gelöscht, laden Radarr '
      + 'und Sonarr einen überwachten Titel womöglich wieder herunter. CinematekAI liest und ändert '
      + 'dort nichts, ein Schlüssel ist nicht nötig. Leer lassen blendet die Links aus.',
    radarrAdresse: 'Adresse von Radarr',
    radarrBeispiel: 'http://192.168.1.10:7878',
    sonarrAdresse: 'Adresse von Sonarr',
    sonarrBeispiel: 'http://192.168.1.10:8989',
    verwaltungHilfe: 'So, wie dein Browser Radarr bzw. Sonarr öffnet.',
    verwaltungOeffnen: 'Öffnen ↗',
    verwaltungOeffnenLang: '{dienst} in neuem Tab öffnen',

    // Seerr
    seerrText: 'Mit Seerr (früher Jellyseerr) lassen sich fehlende Filme anfragen. Ist eine Adresse '
      + 'eingetragen, führen „Fehlt in deiner Sammlung“ und die Filmsuche dorthin; leer '
      + 'lassen blendet die Links aus.',
    seerrBeispiel: 'https://seerr.example.de',
    seerrHilfe: 'So, wie dein Browser Seerr öffnet.',
    seerrAusgeblendet: 'Gespeichert. Die Seerr-Links sind jetzt ausgeblendet.',
    seerrAnfragenText: 'Optional: Mit dem API-Schlüssel liest CinematekAI, wer was angefragt hat. Angefragte Titel erscheinen dann auf der Startseite der Person, sobald sie da sind, und rücken für sie leicht nach vorn. In Seerr wird nichts geändert.',
    seerrServer: 'Adresse für den Server (optional)',
    seerrServerHilfe: 'Nur nötig, wenn der Server Seerr anders erreicht als dein Browser, z. B. http://192.168.1.10:5055. Leer = die Adresse oben.',
    seerrSchluessel: 'API-Schlüssel',
    seerrSchluesselHilfe: 'In Seerr unter Einstellungen → Allgemein → API-Schlüssel.',
    seerrKeinSchluessel: 'Kein Schlüssel gespeichert – Anfragen werden nicht gelesen',
    seerrSchluesselEntfernen: 'Schlüssel entfernen',
    seerrSchluesselEntfernenTitel: 'Seerr-Schlüssel entfernen?',
    seerrSchluesselEntfernenFrage: 'Danach liest CinematekAI keine Anfragen mehr, und die gelesenen werden verworfen. Die Links nach Seerr bleiben.',
    seerrSchluesselEntfernt: 'Schlüssel entfernt.',
    seerrVerbunden: 'Verbunden ({zeit}).',
    seerrVerbundenAnzahl: 'Verbunden ({zeit}) – {n} Anfragen in Seerr.',
    seerrZuordnung: '{z} von {p} Personen mit Anfragen haben hier ein Konto.',

    // Allgemein
    sitzungsdauer: 'Sitzungsdauer (Tage)',
    sitzungsdauerHilfe: 'So lange bleibt man angemeldet. Gilt ab der nächsten Anmeldung.',
    sitzungsdauerGrenzen: 'Sitzungsdauer: erlaubt sind 1 bis 365 Tage.',
    medienpfad: 'Medienpfad im Container',
    medienpfadHilfe: 'Wo der Medienordner im Container eingehängt ist (z. B. /media). Dort sucht '
      + 'CinematekAI lokale Trailer.',
    medienpfadFehler: 'Der Medienpfad muss mit / beginnen, z. B. /media.',
    spracheVorgabe: 'Sprache (Vorgabe)',
    spracheVorgabeHilfe: 'Gilt für alle, die selbst keine Sprache gewählt haben, und für die Anmeldeseite.',
    vorlauf: 'Chat-Vorschläge vorberechnen',
    vorlaufAuto: 'Automatisch – nur wenn der Chat langsam ist',
    vorlaufImmer: 'Immer',
    vorlaufNie: 'Nie',
    vorlaufHilfe: 'Rechnet beim täglichen Lauf die Antworten auf die vier Vorschlagsknöpfe im Chat vor, '
      + 'damit sie sofort da sind. Automatisch heißt: nur, wenn das Sprachmodell laut KI-Protokoll im Median '
      + 'länger als 20 Sekunden bis zum ersten Wort braucht – Ausfälle eingerechnet. Mit weniger als 5 '
      + 'Messungen in den letzten 7 Tagen wird vorgerechnet.',
    zeitplanVor: 'Den Zeitplan für den täglichen Lauf stellst du unter',
    benutzerJobs: 'Benutzer & Jobs',
    zeitplanNach: ' ein.',

    // Trailer (backend/trailerclips.py, Abschnitt "trailer": off | play | create)
    kTrailer: 'Trailer',
    trText: 'CinematekAI spielt beim Film des Tages einen stummen Clip aus dem Trailer ab – die Datei '
      + 'backdrops/trailer.mp4 im Ordner des Titels, dort, wo Jellyfin Theme-Videos sucht (Jellyfin zeigt sie im '
      + 'Hintergrund der Detailseite, in der Jellyfin-App unter „Theme-Videos“ einschaltbar). Auf Wunsch legt '
      + 'CinematekAI diese Clips auch selbst an: offizielle Trailer der Studios zuerst, Kanäle mit eigenem Logo '
      + 'zuletzt, Beginn erst nach Studio-Logo und Freigabe-Tafel.',
    trModus: 'Was soll CinematekAI mit Trailern tun?',
    trModus_off: 'Keine Trailer',
    trModusText_off: 'Spielt keine Trailer ab und legt keine an. Der Medienordner wird weder gelesen noch '
      + 'beschrieben und muss nicht eingebunden sein; der Film des Tages zeigt nur das Standbild.',
    trModus_play: 'Nur abspielen',
    trModusText_play: 'Spielt vorhandene Clips ab, lädt nichts herunter und schreibt nichts. Lesend eingebunden '
      + '(„:ro“) reicht.',
    trModus_create: 'Abspielen und anlegen',
    trModusText_create: 'Legt zusätzlich fehlende Clips an und ersetzt schwache durch offizielle – am Ende des '
      + 'täglichen Laufs, je Lauf bis zu 40 neue und 15 Ersetzungen. Lädt dafür Videos von YouTube (mit yt-dlp) und '
      + 'braucht den Medienordner mit Schreibrecht. Geschrieben wird nur backdrops/trailer.mp4 (kurz davor eine '
      + 'versteckte Zwischendatei daneben). Clips mit Ton oder länger als 35 Sekunden stammen nicht von '
      + 'CinematekAI und bleiben unangetastet.',
    trEingestellt: 'eingestellt',
    trGespeichert_off: 'Gespeichert: keine Trailer. CinematekAI liest und schreibt nichts im Medienordner.',
    trGespeichert_play: 'Gespeichert: nur abspielen. Es wird nichts heruntergeladen und nichts geschrieben.',
    trGespeichert_create: 'Gespeichert. Der nächste tägliche Lauf legt die Clips an; sofort geht es unter '
      + 'Benutzer & Jobs mit „trailer_clips“.',
    trGespeichertOhneYtdlp: 'Gespeichert. Jetzt noch yt-dlp installieren (Knopf unten) – danach legt der nächste '
      + 'tägliche Lauf die Clips an.',
    trGespeichertNurLesend: 'Gespeichert. Der Medienordner ist aber nur lesend eingebunden – so wird noch nichts '
      + 'angelegt (siehe unten).',
    trClipsFremd: 'fremde Clips (mit Ton oder länger), bleiben unangetastet: {n}',
    trLaufUmgestellt: 'angehalten, weil der Modus umgestellt wurde',
    trStand_off: 'Keine Trailer: CinematekAI fasst den Medienordner nicht an und lädt nichts herunter.',
    trStand_play: 'Nur abspielen: CinematekAI lädt nichts herunter und schreibt nichts in den Medienordner – auch '
      + 'wenn er beschreibbar eingebunden ist.',
    trMedien: 'Medienordner',
    trMedienFehlt: 'nicht eingebunden',
    trSchreibbar: 'beschreibbar',
    trNurLesend: 'nur lesend',
    trNurLesendHilfe: 'Zum Anlegen muss der Medienordner schreibend eingebunden sein: in der docker-compose.yml '
      + 'beim Medien-Eintrag „:ro“ entfernen und den Container mit „docker compose up -d“ neu erstellen (ein '
      + 'einfacher Neustart behält die alte Einbindung). Zum Abspielen reicht lesend.',
    trZuordnung: 'Jellyfin sieht {jf}, CinematekAI dieselben Ordner unter {hier} (automatisch erkannt).',
    trNichtInstalliert: 'nicht installiert',
    trNeuVerfuegbar: 'Neue Fassung verfügbar: {version}',
    trAktuell: 'aktuell',
    trGeprueft: 'zuletzt bei GitHub nachgesehen: {zeit}',
    trPruefFehler: 'GitHub ist gerade nicht erreichbar. Später noch einmal versuchen.',
    trHelfer: 'Helfer im Image',
    trClips: 'Clips',
    trClipsVon: '{n} von {gesamt} Titeln',
    trClipsDetail: 'davon {offiziell} sicher offiziell · ohne Trailer: {ohne} · gescheitert: {fehl}',
    trLaufText: '+{neu} neu, {ersetzt} ersetzt, {fehl} gescheitert',
    trGesperrt: 'YouTube weist die Downloads seit {zeit} ab. Meist hilft eine neue yt-dlp-Fassung; sonst '
      + 'versucht es der nächste Lauf von selbst wieder.',
    trInstallieren: 'yt-dlp installieren',
    trAktualisieren: 'Auf {version} aktualisieren',
    trLaedtKurz: 'Lädt …',
    trLaedt: 'Lade yt-dlp von GitHub und prüfe die Prüfsumme …',
    trYtdlpOk: 'yt-dlp {version} ist installiert.',
    trPruefen: 'Jetzt nach Updates sehen',
    trPrueft: 'Sehe nach …',
    trZurueck: 'Zurück zu {version}',
    trZurueckTitel: 'Vorige yt-dlp-Fassung nehmen?',
    trZurueckFrage: 'CinematekAI nimmt wieder yt-dlp {version}. Die jetzige Fassung bleibt als „vorige“ '
      + 'liegen, du kannst also jederzeit zurücktauschen.',
    trZurueckJa: 'Zurücktauschen',
    trZurueckOk: 'yt-dlp {version} ist wieder aktiv.',
    trQuelle: 'yt-dlp kommt von den offiziellen Releases auf GitHub (github.com/yt-dlp/yt-dlp) und wird vor '
      + 'dem Einsetzen gegen deren Prüfsumme geprüft. Ob es eine neue Fassung gibt, sieht CinematekAI nur in '
      + 'diesem Modus nach – höchstens zweimal am Tag.',
    // Hinweis oben auf den Admin-Seiten (TrailerHinweis.svelte)
    trHinweisKopf_update: 'Neue yt-dlp-Fassung für die Trailer-Clips',
    trHinweisKopf_gesperrt: 'YouTube weist die Trailer-Downloads ab',
    trHinweisKopf_fehlt: 'yt-dlp fehlt für die Trailer-Clips',
    trHinweisUpdate: 'Installiert ist {version}, verfügbar {neu}. YouTube weist ältere Fassungen früher oder '
      + 'später ab – mit einem Klick aktualisieren.',
    trHinweisGesperrt: 'Seit {seit} lädt kein Trailer mehr.',
    trHinweisGesperrtUpdate: 'Es gibt eine neue yt-dlp-Fassung ({neu}) – die behebt das meistens.',
    trHinweisFehlt: 'Eingestellt ist „Abspielen und anlegen“, aber yt-dlp ist noch nicht installiert.',
    trHinweisLink: 'Zu den Trailer-Einstellungen',
  },
  en: {
    titel: 'Settings · CinematekAI',
    seitenueberschrift: 'CinematekAI — Admin: Settings',
    ladeFehler: 'Settings could not be loaded: {fehler}',
    abschnitte: 'Settings sections',

    // Kartennamen (Sprungliste und Überschriften)
    kJellyfin: 'Jellyfin',
    kSprachmodell: 'Language model',
    kRueckfall: 'Fallback model',
    kEmbeddings: 'Embeddings',
    kTmdb: 'TMDB',
    kSeerr: 'Seerr',
    kVerwaltung: 'Radarr and Sonarr',
    kAllgemein: 'General',

    // Jellyfin, Sprachmodell, Rückfallmodell
    jellyfinText: 'Where CinematekAI gets movies, series and watch status from. Sign-in still uses '
      + 'the Jellyfin account.',
    sprachmodellText: 'Runs the chat, picks the movie of the day and explains recommendations. With a '
      + 'context window of 16,000 tokens or more, the AI pick and the catalog in chat also run.',
    rueckfallText: "Steps in when the language model doesn't respond — e.g. a local model as a "
      + 'stand-in for a cloud provider. Optional.',

    // Embeddings
    embeddingsText: 'The basis for mood search, the match percentage and similar titles. '
      + 'With a cloud provider, the titles, plots and genres of your library are sent to '
      + 'that provider.',
    stand: 'Status',
    modell: 'Model',
    nichtEingerichtet: 'not set up',
    sammlung: 'Collection',
    vektoren: 'Vectors',
    eingebettet: 'Embedded',
    eingebettetVon: '{fertig} of {gesamt}',
    fehlend: 'Missing',
    letzterLauf: 'Last run',
    laufErgebnis: ({ ok, fehl }) => `${ok} ok${fehl ? `, ${fehl} failed` : ''}`,
    fortschritt: '{phase}: {fertig} of {gesamt}',
    einbettungLaeuft: 'Embedding in progress …',
    fortschrittLabel: 'Embedding progress',
    letzterLaufFehler: 'Last run: {fehler}',
    skalaTitel: 'Match scale',
    skalaPassung: 'Match {von} – {bis}',
    skalaStimmung: 'Mood from {min} (scale {von} – {bis})',
    skalaHinweis: "Measure the scale once the library is embedded and user profiles exist — "
      + "otherwise the percentages won't fit the model.",
    quelleGemessen: 'measured',
    quelleGemessenAm: 'measured on {zeit}',
    quelleVoreingestellt: 'preset (values for bge-m3)',
    quelleVorlaeufig: 'provisional — not yet measured for this model',
    starte: 'Starting …',
    fehlendeEinbetten: 'Embed missing',
    allesNeuEinbetten: 'Re-embed everything',
    messe: 'Measuring …',
    skalaNeuMessen: 'Re-measure scale',
    anbieterUndModell: 'Provider and model',
    statusNichtAbrufbar: 'Could not fetch status: {fehler}',
    neuEinbettenTitel: 'Re-embed everything?',
    neuEinbettenJa: 'Re-embed',
    tokenEntfernenTitel: 'Remove TMDB token?',
    entfernenJa: 'Remove',
    neuEinbettenFrage: 'All entries will be re-embedded with the current model. '
      + 'With a local model this can take hours. Continue?',
    einbettungLaeuftSchon: 'An embedding run is already in progress.',
    neuEingebettetGestartet: 'Re-embedding started.',
    fehlendeWerdenEingebettet: 'Missing entries are being embedded.',
    messeSkala: 'Measuring the scale … This embeds a few sample queries and may take a moment.',
    skalaGemessen: 'Scale re-measured.',
    restMinute: 'about a minute left',
    restMinuten: 'about {n} min left',
    restStunden: 'about {n} h left',

    // TMDB
    tmdbText: 'TMDB (The Movie Database) provides “People who liked this also liked” and “Missing from your '
      + 'collection”. You can get the read access token (API Read Access Token) for free at '
      + 'themoviedb.org under Settings → API.',
    token: 'Token',
    tokenZuerst: 'Enter the token first.',
    tokenGueltig: ({ zeit }) => `OK · Token valid${zeit ? ` · ${zeit}` : ''}`,
    tokenAbgelehnt: 'TMDB rejects the token.',
    tokenEntfernenFrage: 'Really remove the TMDB token? “People who liked this also liked” and “Missing '
      + 'from your collection” will then get no new data.',
    tokenEntfernt: 'Token removed.',
    tokenEntfernen: 'Remove token',
    keinToken: 'No token saved',

    // Radarr and Sonarr (links from “Clean-up” only)
    verwaltungText: 'With addresses entered, “Clean-up” links every movie straight to Radarr and every '
      + 'series to Sonarr – delete it there, files included. Deleted only in Jellyfin, Radarr and '
      + 'Sonarr may download a monitored title again. CinematekAI reads and changes nothing there, '
      + 'no key needed. Leave empty to hide the links.',
    radarrAdresse: 'Radarr address',
    radarrBeispiel: 'http://192.168.1.10:7878',
    sonarrAdresse: 'Sonarr address',
    sonarrBeispiel: 'http://192.168.1.10:8989',
    verwaltungHilfe: 'The address your browser uses to open Radarr or Sonarr.',
    verwaltungOeffnen: 'Open ↗',
    verwaltungOeffnenLang: 'Open {dienst} in a new tab',

    // Seerr
    seerrText: 'Seerr (formerly Jellyseerr) lets you request missing movies. With an address entered, '
      + '“Missing from your collection” and the movie search link there; leave it empty to hide '
      + 'the links.',
    seerrBeispiel: 'https://seerr.example.com',
    seerrHilfe: 'The address your browser uses to open Seerr.',
    seerrAusgeblendet: 'Saved. The Seerr links are now hidden.',
    seerrAnfragenText: 'Optional: with the API key, CinematekAI reads who requested what. Requested titles then show up on that person’s home page once they’re here, and move up slightly for them. Nothing is changed in Seerr.',
    seerrServer: 'Address for the server (optional)',
    seerrServerHilfe: 'Only needed if the server reaches Seerr differently than your browser, e.g. http://192.168.1.10:5055. Empty = the address above.',
    seerrSchluessel: 'API key',
    seerrSchluesselHilfe: 'In Seerr under Settings → General → API Key.',
    seerrKeinSchluessel: 'No key saved – requests are not read',
    seerrSchluesselEntfernen: 'Remove key',
    seerrSchluesselEntfernenTitel: 'Remove Seerr key?',
    seerrSchluesselEntfernenFrage: 'CinematekAI then stops reading requests and drops the ones it has read. The links to Seerr stay.',
    seerrSchluesselEntfernt: 'Key removed.',
    seerrVerbunden: 'Connected ({zeit}).',
    seerrVerbundenAnzahl: 'Connected ({zeit}) – {n} requests in Seerr.',
    seerrZuordnung: '{z} of {p} people with requests have an account here.',

    // Allgemein
    sitzungsdauer: 'Session length (days)',
    sitzungsdauerHilfe: 'How long people stay signed in. Applies from the next sign-in.',
    sitzungsdauerGrenzen: 'Session length: 1 to 365 days allowed.',
    medienpfad: 'Media path in the container',
    medienpfadHilfe: 'Where the media folder is mounted in the container (e.g. /media). CinematekAI '
      + 'looks for local trailers there.',
    medienpfadFehler: 'The media path must start with /, e.g. /media.',
    spracheVorgabe: 'Language (default)',
    spracheVorgabeHilfe: "Applies to everyone who hasn't picked a language themselves, and to the sign-in page.",
    vorlauf: 'Precompute chat suggestions',
    vorlaufAuto: 'Automatic – only when the chat is slow',
    vorlaufImmer: 'Always',
    vorlaufNie: 'Never',
    vorlaufHilfe: 'During the daily run, answers to the four suggestion buttons in the chat are prepared so '
      + 'they appear instantly. Automatic means: only if, according to the AI log, the language model needs '
      + 'more than 20 seconds (median) for the first word, failures included. With fewer than 5 '
      + 'measurements in the last 7 days, answers are prepared.',
    zeitplanVor: 'You set the schedule for the daily run under',
    benutzerJobs: 'Users & Jobs',
    zeitplanNach: '.',

    // Trailers (backend/trailerclips.py, section "trailer": off | play | create)
    kTrailer: 'Trailers',
    trText: 'CinematekAI plays a silent clip from the trailer with the pick of the day – the file '
      + 'backdrops/trailer.mp4 in the title’s folder, where Jellyfin looks for theme videos (Jellyfin shows them '
      + 'behind the details page; switch on “Theme videos” in the Jellyfin app). If you like, CinematekAI also '
      + 'creates these clips itself: official studio trailers first, channels with their own logo last, starting '
      + 'only after the studio logo and rating card.',
    trModus: 'What should CinematekAI do with trailers?',
    trModus_off: 'No trailers',
    trModusText_off: 'Plays no trailers and creates none. The media folder is neither read nor written and does '
      + 'not need to be mounted; the pick of the day shows only the still image.',
    trModus_play: 'Play only',
    trModusText_play: 'Plays existing clips, downloads nothing and writes nothing. Mounted read-only (“:ro”) is '
      + 'enough.',
    trModus_create: 'Play and create',
    trModusText_create: 'Also creates missing clips and replaces weak ones with official trailers – at the end of '
      + 'the daily run, up to 40 new and 15 replacements per run. It downloads videos from YouTube (with yt-dlp) and '
      + 'needs write access to the media folder. Only backdrops/trailer.mp4 is written (with a hidden temporary file '
      + 'next to it just before). Clips with sound or longer than 35 seconds did not come from CinematekAI and are '
      + 'left alone.',
    trEingestellt: 'current setting',
    trGespeichert_off: 'Saved: no trailers. CinematekAI neither reads nor writes the media folder.',
    trGespeichert_play: 'Saved: play only. Nothing is downloaded and nothing is written.',
    trGespeichert_create: 'Saved. The next daily run creates the clips; to start now, run “trailer_clips” under '
      + 'Users & jobs.',
    trGespeichertOhneYtdlp: 'Saved. Now install yt-dlp (button below) – after that the next daily run creates the '
      + 'clips.',
    trGespeichertNurLesend: 'Saved. The media folder is mounted read-only, though – so nothing is created yet (see '
      + 'below).',
    trClipsFremd: 'clips from elsewhere (with sound or longer), left alone: {n}',
    trLaufUmgestellt: 'stopped because the mode was changed',
    trStand_off: 'No trailers: CinematekAI does not touch the media folder and downloads nothing.',
    trStand_play: 'Play only: CinematekAI downloads nothing and writes nothing to the media folder – even if it is '
      + 'mounted writable.',
    trMedien: 'Media folder',
    trMedienFehlt: 'not mounted',
    trSchreibbar: 'writable',
    trNurLesend: 'read-only',
    trNurLesendHilfe: 'To create clips the media folder must be mounted writable: remove “:ro” from the media '
      + 'entry in docker-compose.yml and recreate the container with “docker compose up -d” (a plain restart keeps '
      + 'the old mount). Read-only is enough for playing them.',
    trZuordnung: 'Jellyfin sees {jf}, CinematekAI the same folders under {hier} (detected automatically).',
    trNichtInstalliert: 'not installed',
    trNeuVerfuegbar: 'New version available: {version}',
    trAktuell: 'up to date',
    trGeprueft: 'last checked on GitHub: {zeit}',
    trPruefFehler: 'GitHub cannot be reached right now. Try again later.',
    trHelfer: 'Helpers in the image',
    trClips: 'Clips',
    trClipsVon: '{n} of {gesamt} titles',
    trClipsDetail: '{offiziell} of them confirmed official · no trailer: {ohne} · failed: {fehl}',
    trLaufText: '+{neu} new, {ersetzt} replaced, {fehl} failed',
    trGesperrt: 'YouTube has been rejecting the downloads since {zeit}. A new yt-dlp version usually helps; '
      + 'otherwise the next run tries again by itself.',
    trInstallieren: 'Install yt-dlp',
    trAktualisieren: 'Update to {version}',
    trLaedtKurz: 'Loading …',
    trLaedt: 'Downloading yt-dlp from GitHub and checking the checksum …',
    trYtdlpOk: 'yt-dlp {version} is installed.',
    trPruefen: 'Check for updates now',
    trPrueft: 'Checking …',
    trZurueck: 'Back to {version}',
    trZurueckTitel: 'Use the previous yt-dlp version?',
    trZurueckFrage: 'CinematekAI goes back to yt-dlp {version}. The current version is kept as “previous”, so '
      + 'you can swap back at any time.',
    trZurueckJa: 'Swap back',
    trZurueckOk: 'yt-dlp {version} is active again.',
    trQuelle: 'yt-dlp comes from the official releases on GitHub (github.com/yt-dlp/yt-dlp) and is checked '
      + 'against their checksum before it is used. CinematekAI only looks for a new version in this mode – at '
      + 'most twice a day.',
    // Notice at the top of the admin pages (TrailerHinweis.svelte)
    trHinweisKopf_update: 'New yt-dlp version for the trailer clips',
    trHinweisKopf_gesperrt: 'YouTube is rejecting the trailer downloads',
    trHinweisKopf_fehlt: 'yt-dlp is missing for the trailer clips',
    trHinweisUpdate: '{version} is installed, {neu} is available. YouTube rejects older versions sooner or '
      + 'later – update with one click.',
    trHinweisGesperrt: 'No trailer has downloaded since {seit}.',
    trHinweisGesperrtUpdate: 'There is a new yt-dlp version ({neu}) – it usually fixes this.',
    trHinweisFehlt: '“Play and create” is set, but yt-dlp is not installed yet.',
    trHinweisLink: 'Go to the trailer settings',
  },
};
