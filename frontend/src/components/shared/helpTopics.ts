import type { AppPage } from "../../utils/navigation";

export type HelpTopic =
  | "photos"
  | "people"
  | "map"
  | "journeys"
  | "photobook"
  | "files"
  | "settings"
  | "activities"
  | "albums";
export type HelpDestination = "import" | "review" | "map" | "activities";
export type HelpAdvance = "suggestions" | "unnamed" | "journey" | "choose-trip" | "maintenance";
export interface HelpMapAction {
  type: "journey" | "choose-trip";
  sequence: number;
}

interface HelpStep {
  title: string;
  text: string;
  anchors: readonly string[];
  note?: string;
  emptyLibraryNote?: string;
  action?: { destination: HelpDestination; label: string };
  advance?: { destination: HelpAdvance; label: string };
}

interface Topic {
  title: string;
  workspace?: AppPage;
  steps: readonly HelpStep[];
}

const openImport = { destination: "import", label: "Bilder hinzufügen" } as const;
const openActivities = { destination: "activities", label: "Aktivitäten öffnen" } as const;
const openReview = { destination: "review", label: "Gesichter prüfen öffnen" } as const;

export const introduction: readonly HelpStep[] = [
  {
    title: "Bilder hinzufügen",
    text: "Wähle einen oder mehrere Bilderordner. Ohne Gesichtsmodell fügt Face Manager die Fotos trotzdem hinzu. Nach der Einrichtung kannst du die Gesichtsanalyse unter „Aktivitäten“ starten.",
    anchors: ["import"],
    action: openImport,
  },
  {
    title: "Importe verfolgen",
    text: "Hier siehst du, wie weit ein Import ist und welche Fotos hinzugefügt wurden. Währenddessen kannst du weiterarbeiten. Klicke auf „Aktivitäten“, wenn du Details sehen willst.",
    anchors: ["activities"],
  },
  {
    title: "Bilder finden",
    text: "Im Suchfeld findest du Fotos nach Dateiname oder Ordner. Mit „Filter“ grenzt du nach Personen, Ordnern oder Aufnahmezeitraum ein. „Ansicht“ öffnet Sortierung, Gruppierung, Bildgröße und Gesichtsmarkierungen.",
    anchors: ["photo-search", "photo-filters"],
  },
  {
    title: "Gesichtern Namen geben",
    text: "Öffne Personen, um bekannte Gesichter wiederzufinden. Wähle „Vorschläge“ zum Vergleichen oder „Ohne Namen“ zum Zuordnen. In kleinen Fenstern öffnet der aktuelle Bereich, etwa „Alle Personen“, die Liste der anderen Bereiche.",
    anchors: ["nav-people"],
    action: openReview,
  },
  {
    title: "Personenprofil",
    text: "Wähle in der Personenübersicht eine Person. Im Profil siehst du ihre Fotos und kannst Namen pflegen, Vorschläge prüfen und Gesichter korrigieren, die nicht zu ihr gehören.",
    anchors: ["nav-people"],
  },
  {
    title: "Fotos auf der Karte finden",
    text: "Auf der Karte findest du Fotos mit gespeichertem Aufnahmeort. „Besuche“ neben „Galerie“ zeigt Fototage und Vorschläge für den Ausschnitt. Prüfe vor dem Speichern auch die Fotos außerhalb des Ausschnitts. Aus einer Auswahl kannst du ein Reisealbum oder eine Seite fürs Fotobuch gestalten.",
    anchors: ["nav-map"],
    action: { destination: "map", label: "Karte öffnen" },
  },
  {
    title: "Einstellungen",
    text: "Du findest „Einstellungen“ links unter „Verwaltung“, im schmalen Fenster unter „Mehr“. Unter „Darstellung“ wählst du das Farbschema und den Weihnachtslook. Klicke ins Winterdorf, um einen Schneemann zu bauen. Mit „Schnee pausieren“ hältst du die Animationen an. Weiter unten findest du Sicherungen, Updates und die Erkennungseinstellungen „Für Fortgeschrittene“.",
    anchors: ["nav-settings", "nav-more"],
  },
];

export const helpTopics: Record<HelpTopic, Topic> = {
  photos: {
    title: "Bilder hinzufügen",
    workspace: "people",
    steps: [
      {
        title: "Ordner importieren",
        text: "Öffne „Bilder hinzufügen“ über das Plus in der Kopfleiste und nutze „Ordner auswählen“. Prüfe die Liste und starte mit „Ordner importieren“. Face Manager unterstützt gängige Bildformate sowie MP4, MOV, M4V und WebM. In den Aktivitäten kannst du den Fortschritt verfolgen.",
        note: "Mit Strg+O öffnest du die Importauswahl. In der Desktop-App kannst du Ordner aus dem Dateimanager ablegen. Einen eingegebenen Pfad kannst du mit „Ordner importieren“ direkt starten oder mit „Zur Liste hinzufügen“ erst sammeln.",
        action: openImport,
        anchors: ["import"],
      },
      {
        title: "Ordner im Blick behalten",
        text: "Öffne unter „Bilder“ die Ordnerverwaltung. Mit „Ordner hinzufügen“ kannst du Fotos importieren oder einen Ordner nur merken. Unter „Unterordner und Ausnahmen“ schließt du einen Zweig auch dann aus, wenn er gerade nicht erreichbar ist. Bereits importierte Fotos bleiben erhalten.",
        note: "„Aus Bibliothek ausblenden …“ zeigt vorher, welche importierten Fotos verborgen werden. Dateien, Zuordnungen und Importregeln bleiben unverändert. Für gelöschte Originale prüfst du die Speicherorte des Ordners oder Unterordners erst in einer Vorschau. Bei einem verschobenen Ordner wähle „Speicherort ändern“.",
        anchors: ["folders"],
      },
      {
        title: "Aufnahmezeitraum eingrenzen",
        text: "Öffne „Filter“. Unter „Zeitraum“ wählst du „Tag“, „Von–bis“ oder „Monat“. Für einen Ausflug gibst du unter „Aufgenommen am“ das Datum ein und wählst „Tag anzeigen“. Für einen Urlaub kannst du auch nur den Anfang oder das Ende setzen. Die „Zeitleiste“ springt zu einem Monat des Dateidatums. Dieses kann vom Aufnahmedatum abweichen.",
        emptyLibraryNote:
          "Sobald deine Bibliothek Fotos enthält, findest du den Zeitraum bei den Filtern.",
        anchors: ["photo-dates", "photo-filters"],
      },
      {
        title: "Fotos suchen",
        text: "Gib einen Teil des Dateinamens oder des Ordnerpfads in das Suchfeld „Fotos suchen“ ein. Mit der Lupe oder der Eingabetaste suchst du sofort. Die Suche lässt sich mit Filtern für Personen, Alben und Aufnahmezeiträume kombinieren. Bei mehreren Personen müssen alle auf demselben Foto sein. Unter „Ansicht“ wählst du Sortierung, Bildgröße und Gesichtsmarkierungen. Bei zeitlicher Sortierung kannst du nach Jahr, Monat oder Tag des Dateidatums gruppieren, bei Ordnersortierung nach Ordner. „Keine Gruppierung“ zeigt wieder das durchgehende Raster. Unter „Gespeicherte Filter“ kannst du häufige Suchen benennen und wieder öffnen.",
        emptyLibraryNote:
          "Sobald deine Bibliothek Fotos enthält, findest du das Suchfeld über dem Fotoraster.",
        anchors: ["photo-search"],
      },
      {
        title: "Gesichter auf Fotos",
        text: "Das Gesichtssymbol blendet die Markierungen in der Übersicht und in allen Galerien ein oder aus. Am Pfeil daneben wählst du alle oder nur zugeordnete Gesichter.",
        note: "Wähle ein Gesicht im Foto oder sein Porträt in den Bilddetails. „Person zuweisen“ und „Als unbekannt markieren“ betreffen nur dieses Gesicht. Über „Gesichtsgruppe öffnen“ kannst du die ganze Gruppe prüfen und bearbeiten.",
        anchors: ["photo-filters"],
      },
      {
        title: "Gesichtsrahmen korrigieren",
        text: "Wähle ein Gesicht und dann „Rahmen bearbeiten“. Ziehe den Rahmen in der Mitte oder verändere die Größe an den Ecken. Die Pfeiltasten verschieben ihn, mit Umschalt ändern sie die Größe.",
        note: "„Rahmen speichern“ erhält die Personenzuordnung. Der korrigierte Ausschnitt bleibt beim nächsten Import erhalten und wird von automatischen Vergleichen ausgenommen.",
        anchors: ["photo-filters"],
      },
      {
        title: "Favoriten markieren",
        text: "Markiere Lieblingsfotos mit dem Herz am Foto oder in der Galerie mit „Favorit“. Mit „Favoriten“ neben „Albumfilter“ zeigst du nur deine Favoriten an und kannst sie mit Suche und Filtern kombinieren.",
        note: "In der Galerie setzt oder entfernst du das Herz mit der Taste F. Auch auf der Karte und im Personenprofil kannst du dich auf Favoriten beschränken.",
        emptyLibraryNote:
          "Sobald deine Bibliothek Fotos enthält, findest du den Favoritenfilter neben den Alben.",
        anchors: ["photo-favorites", "photo-search"],
      },
      {
        title: "Mehrere Fotos auswählen",
        text: "Wähle „Fotos auswählen“ und markiere Fotos. Die Auswahlleiste zeigt den aktiven Bereich. Unter „Mehr“ wählst du mit „Geladene Fotos wählen (N)“ die aktuell geladenen Fotos. „Alle N Treffer wählen“ nimmt alle Treffer der Suche oder des Filters dazu, auch wenn sie noch nicht angezeigt werden. Mit „Abbrechen“ stoppst du das Laden und behältst deine bisherige Auswahl.",
        note: "Bei sehr vielen Treffern begrenzt Face Manager die Auswahl und nennt die Zahl im Button. Mit genau zwei markierten Fotos öffnet „Fotos vergleichen“ den direkten Vergleich. Ist ein Original nicht erreichbar, bleibt das andere Foto nutzbar; „Original erneut laden“ versucht es nur für das betroffene Bild erneut.",
        emptyLibraryNote: "Sobald deine Bibliothek Fotos enthält, kannst du Fotos auswählen.",
        anchors: ["photo-search"],
      },
      {
        title: "Fotos auf einem anderen Gerät öffnen",
        text: "Öffne in der Desktop-Kopfleiste „Auf anderem Gerät öffnen“. Scanne den QR-Code mit dem Handy im gleichen Heimnetz und bestätige den Vergleichscode am Rechner.",
        note: "Unter „Verbundene Geräte“ siehst du, welche Browser gekoppelt sind, und kannst ihren Zugriff einzeln beenden.",
        anchors: ["lan-access"],
      },
      {
        title: "Mit Bild oder nach Inhalt suchen",
        text: "Unter „Sucharten“ wählst du „Mit Bild suchen“ für ähnliche Fotos oder „Fotos nach Inhalt suchen“ für Begriffe. Der „Suchbereich“ zeigt, welche Fotos berücksichtigt werden. Kann die Suche einen aktiven Filter nicht übernehmen, wählst du zuerst einen anderen Bereich. Für die Inhaltssuche lädst du einmal das Modellpaket und aktivierst die Suche. Klappt der direkte Download nicht, findest du unter „Modellpaket manuell installieren“ die passende ZIP-Datei. In der Galerie startest du mit „Ähnliche Fotos“ vom geöffneten Bild. „Weitere Treffer anzeigen“ blendet bis zu 200 Treffer ein.",
        note: "Nach dem Einschalten erfasst Face Manager deine Fotos im Hintergrund. Bereits erfasste Fotos sind sofort durchsuchbar.",
        anchors: ["visual-photo-search", "photo-search"],
      },
      {
        title: "Videos und GIFs abspielen",
        text: "Öffne einen Clip oder ein animiertes GIF in „Bilder“. Pausiere an der gewünschten Stelle und wähle „Einzelbild kopieren“ oder „PNG speichern …“. Öffnest du in der Personenprüfung einen Videotreffer, springt die Galerie zur erkannten Stelle.",
        anchors: ["photo-search"],
      },
    ],
  },
  people: {
    title: "Gesichtern Namen geben",
    workspace: "review",
    steps: [
      {
        title: "Gesichter prüfen",
        text: "Öffne „Personen“, um nach Namen zu suchen. Im Profil siehst du zuerst die Fotos. Unter „Zuordnungen prüfen“ korrigierst du die Gesichter dieser Person. „Weitere Prüfungen“ führt zu passenden Gesichtern, möglichen Fehlern und auffälligen Gesichtern. Unter dem Titel wechselst du zwischen „Alle Personen“ und den Prüfbereichen. „Vorschläge“ zeigt mögliche Namen, „Ohne Namen“ alle offenen Gruppen. Sortierung und Größe wählst du direkt über „Sortierung“ und „Ansicht“.",
        note: "Unsichere Vorschläge kannst du vergleichen und bestätigen oder über „Andere Person wählen“ ändern. „Mögliche Fehler“ zählt offene Hinweise nach abgeschlossener Prüfung. Ein Strich bedeutet, dass die Gesamtzahl noch nicht feststeht. Bei einem eingeschränkten Vergleich erklärt „Vergleichsgrenzen“ den Grund.",
        anchors: ["review-entry", "suggestions", "nav-people"],
        advance: { destination: "suggestions", label: "Vorschläge öffnen und weiter" },
      },
      {
        title: "Namensvorschläge prüfen",
        text: "Die Zahl bei „Vorschläge“ zählt Gruppen mit Namensvorschlag. Öffne einen Treffer und vergleiche die Gesichter mit den vorhandenen Aufnahmen. Unter „Sammelprüfung nach Person“ kannst du mehrere Gruppen derselben Person prüfen. Die Hauptaktion übernimmt nur die ausgewählten Gesichter, deren Ausschnitte bereits sichtbar waren.",
        note: "Wenn auch noch ungesehene Gesichter übernommen werden sollen, wähle ausdrücklich die gesamte Auswahl und prüfe die Rückfrage. Überspringen lehnt nichts ab. Eine Ablehnung kannst du bei den Vorschlägen dieser Person unter „Abgelehnte Vorschläge“ zurücknehmen. Eine gespeicherte Zuordnung lässt sich mit Strg+Z rückgängig machen.",
        anchors: ["suggestions"],
        advance: { destination: "unnamed", label: "Ohne Namen öffnen und weiter" },
      },
      {
        title: "Gesichter zuordnen",
        text: "Öffne unter „Ohne Namen“ eine Gruppe. Die Pfeile oder J/K wechseln zum nächsten bzw. vorherigen Suchtreffer, ohne etwas zu speichern. „Person zuweisen“ oder „Das ist …“ betrifft die ganze Gruppe. Über „Auswählen“ (Häkchen) beschränkst du die Aktion auf markierte Ausschnitte. Im Original betrifft die Zuordnung nur das eingerahmte Gesicht.",
        note: "„Aussortieren…“ bietet für Gruppen und einzelne Gesichter dieselben Gründe: unbekannte Person oder Fehlerkennung. Unter „Aussortiert“ kannst du die Entscheidung erneut prüfen. Eine gespeicherte, rückgängig machbare Änderung nimmst du mit Strg+Z oder im Verlauf zurück. Fehlt ein Gesicht? Öffne das Foto, wähle „Gesicht markieren“ und zeichne einen Rahmen.",
        anchors: ["unnamed"],
      },
    ],
  },
  map: {
    title: "Fotos auf der Karte finden",
    workspace: "map",
    steps: [
      {
        title: "Fotostandorte ansehen",
        text: "Wähle „Standorte“ und tippe eine Fotovorschau oder Zahl auf der Karte an, um Fotos von diesem Ort zu sehen. Unter „Karte positionieren“ springst du zu einem Land. Das Ebenensymbol öffnet „Kartendarstellung“. Dort kannst du „Kartendetails online“ abschalten. Beim Zoomen erhalten Kartenanbieter sonst den angefragten Bereich und deine IP-Adresse. Auf dem Touchscreen kannst du mit zwei Fingern zoomen.",
        anchors: ["map-locations"],
      },
      {
        title: "Fotos nach Zeit filtern",
        text: "Öffne „Kartenfilter“ und wähle unter „Zeitraum“ ein Aufnahmejahr oder einen eigenen Zeitraum.",
        anchors: ["map-period", "map-filters"],
      },
      {
        title: "Aufnahmeorte suchen",
        text: "Öffne die Suche mit Strg+F oder der Lupe. Gib unter „Ort“ den Ort mit Jahr ein, etwa „Moab 2025“, oder wähle das Jahr beim Treffer. Unter „Tag“ findest du den Kalender. Wähle „Reise“, gib etwa „Paris 2025“ ein und drücke Enter oder „Reisen suchen“.",
        anchors: ["map-search", "map-filters"],
      },
      {
        title: "Kartenausschnitt auswählen",
        text: "„Ausschnitt fixieren“ hält die Treffer beim Verschieben fest. Ziehe mit gedrückter Umschalttaste und linker Maustaste ein Rechteck auf oder wähle „Bereich zeichnen“. Mit Fokus auf der Karte fixiert Umschalt+Enter den Ausschnitt. Esc bricht das Zeichnen ab. Über „Fixierung lösen“ folgen die Fotos wieder der Karte. „Galerie“ öffnet die Treffer hier. Unter „Weitere Fotoaktionen“ übergibt „In »Bilder« öffnen“ die Treffer an die Bilderübersicht.",
        note: "Alle Treffer kannst du direkt unter „Bilder“ öffnen. Für einzelne Fotos wähle das Häkchen „Fotos auswählen“. Über die drei Punkte öffnest du die Galerie oder fügst die Treffer einem Album hinzu.",
        anchors: ["map-area", "map-position"],
      },
    ],
  },
  journeys: {
    title: "Eine Reise als Album sammeln",
    workspace: "map",
    steps: [
      {
        title: "Fotos in zeitlicher Reihenfolge sehen",
        text: "Wechsle neben „Standorte“ zu „Verlauf“. Der Verlauf ordnet die Aufnahmeorte zeitlich. Er übernimmt den gewählten Ort oder Bereich, sonst den sichtbaren Kartenausschnitt. Zeitraum, Album und Favoriten bleiben erhalten. „Standorte“ bringt dich zurück.",
        anchors: ["map-journey"],
        advance: { destination: "journey", label: "Verlauf öffnen und weiter" },
      },
      {
        title: "Eine Reise aus den Vorschlägen wählen",
        text: "Unter „Reisen entdecken“ grenzt du Reisevorschläge nach Ort oder Jahr ein. Nach der Auswahl geht die Hilfe beim Speichern als Album weiter.",
        anchors: ["map-trips"],
        advance: { destination: "choose-trip", label: "Reise auswählen" },
      },
      {
        title: "Die Reise als Album speichern",
        text: "Wähle nach „Fertig“ die Schaltfläche „Reisealbum erstellen“ und gib dem Album einen Namen. In schmalen Fenstern findest du die Aktion unter „Aktionen“. Öffne später „Alben“ in der Navigation, bei wenig Platz unter „Mehr“. Dort kannst du Titel suchen und nur Reisealben anzeigen. In „Bilder“ kannst du über „Albumfilter“ die Suche auf ein Album beschränken.",
        anchors: ["map-save-trip", "map-selection"],
      },
    ],
  },
  photobook: {
    title: "Ein Bild fürs Fotobuch speichern",
    workspace: "map",
    steps: [
      {
        title: "Fotobuchgestaltung öffnen",
        text: "Wähle auf der Karte einen Bereich, eine Reise oder ein Album. Über der Karte öffnest du mit „Fotobuchbild gestalten“ die Vorschau. In schmalen Fenstern findest du die Aktion unter „Aktionen“.",
        anchors: ["photobook", "map-selection", "map-area", "map-journey"],
      },
      {
        title: "Gestaltung weiterverwenden",
        text: "Wähle Format und Layout. In einem schmalen Fenster findest du beides unter „Gestaltung“. Prüfe mit „100 %“ die Details und kehre mit „Einpassen“ zur ganzen Seite zurück. Über „Zum Ausschnitt“ änderst du den gedruckten Bereich. Unter „Stopps beschriften“ kannst du Stopps verschieben, benennen oder ausblenden. Unter „Route gestalten“ wählst du pro Etappe ein Verkehrsmittel, zum Beispiel „Motorrad“. Vorschläge aus Luftlinie und Aufnahmezeiten übernimmst du per Klick. Am unteren Rand speicherst du einzelne Seiten als PNG oder mehrere als ZIP.",
        note: "Bei „Doppelseite“ ist die Falzzone als Vorschauhilfe einstellbar. Die Landschaftskarte nutzt feinere lokale Geländedetails. Unter „Darstellung“ kannst du Straßen, Gebäude und beim Satellitenstil höher aufgelöste Satellitenbilder einbetten. Mit „Entwurf im Album speichern“ kannst du später unter „Alben → Fotobuchentwürfe“ mit denselben Einstellungen weiterarbeiten.",
        anchors: ["photobook"],
      },
    ],
  },
  files: {
    title: "Dateinamen vorab prüfen",
    workspace: "renaming",
    steps: [
      {
        title: "Namensvorschläge vergleichen",
        text: "Vergleiche die aktuellen und vorgeschlagenen Dateinamen. Über „Benennungsschema ändern“ legst du unter „Welcher Name?“ fest, ob der vollständige Name, der Vorname oder der Spitzname im Dateinamen steht. Erkannte alte Namenszusätze werden ersetzt, etwa ein einzelner Vorname beim Wechsel zum vollständigen Namen.",
        anchors: ["rename-schema"],
      },
      {
        title: "Endgültige Namen kontrollieren",
        text: "Markiere die gewünschten Dateien und wähle „Umbenennung prüfen“. Dort siehst du die endgültigen Namen. Erst deine Bestätigung ändert die Dateien.",
        note: "Wenn der Status unterbrochener Umbenennungen nicht geladen werden konnte, wähle „Status erneut laden“.",
        anchors: ["rename-review"],
      },
    ],
  },
  settings: {
    title: "Zuordnungen und Einstellungen sichern",
    workspace: "settings",
    steps: [
      {
        title: "Daten und Wartung öffnen",
        text: "„Einstellungen finden“ durchsucht die linke Bereichsliste. In kleinen Fenstern öffnet die Lupe die Suche. Unter „Daten und Wartung“ kannst du eine Sicherung erstellen oder wiederherstellen und die Speicherorte deiner Bibliothek prüfen. Unter „Modelle und Suche“ kannst du beide Suchmodelle gemeinsam laden und aktivieren und dein berechtigtes ZIP-Paket für die Gesichtserkennung importieren.",
        note: "„Gesichtsgruppen jetzt neu ordnen“ fragt vorher nach. Bei großen Bibliotheken kann es Minuten bis Stunden dauern. Du kannst währenddessen weiterarbeiten. Ordnest du Gesichter zu, unterbricht das die Neuordnung, und sie startet nicht von selbst neu.",
        anchors: ["maintenance"],
        advance: { destination: "maintenance", label: "Daten und Wartung öffnen und weiter" },
      },
      {
        title: "Sicherung erstellen",
        text: "Wähle in der Desktop-Anwendung im Dateidialog aus, wo du die Sicherung speichern möchtest. Anschließend springst du mit „Sicherungsordner öffnen“ direkt dorthin. Prüfe beim Wiederherstellen anhand der Vorschau, ob du die richtige Bibliothek gewählt hast.",
        note: "Die Sicherung enthält unter anderem Namen, Zuordnungen und Einstellungen. Sichere deine Fotodateien separat. Eine beschädigte Bibliothek wird im laufenden Betrieb nicht durch eine leere ersetzt.",
        anchors: ["backup"],
      },
    ],
  },
  activities: {
    title: "Fortschritt und Hilfe finden",
    steps: [
      {
        title: "Aktivitäten ansehen",
        text: "Alt+A öffnet die Aktivitäten. Laufende Aufgaben wie die Installation eines Modells stehen oben. Die Modelleinstellungen erreichst du von dort direkt. Öffne die „Warteschlange“, um ausstehende Aufgaben zu sehen. „Mögliche Fehler ansehen“ führt zu den verfügbaren Prüfhinweisen. Wartet ein Vorschlag auf genau einen laufenden Import, führt „Import ansehen“ zu dessen Fortschritt. Unter „Zuletzt beendet“ stehen die Ergebnisse. Ausgelassene Bildformate stehen im Importergebnis. Unter „Betroffene Pfade ansehen“ siehst du die beim Import erfassten Fehler. Screenreader melden, wenn Hintergrundaufgaben starten oder alle abgeschlossen sind.",
        note: "Mit „Verarbeitete Gesichter prüfen“ kannst du manuell zuordnen, während der Import weiterläuft. Nach dem Import öffnet „Neue Gesichter prüfen“ die Gruppen. Hintergrundaufgaben wie das Ordnen von Gesichtsgruppen oder das Vorbereiten von Bildvorschauen kannst du mit „Anhalten“ stoppen; nur Importe brechen mit „Abbrechen“ ab. Ändert eine Zuordnung von dir eine mit „Jetzt neu ordnen“ gestartete Gruppierung, steht dort „Pausiert wegen deiner Änderung – wird automatisch fortgesetzt“. Die automatische Neuordnung im Hintergrund läuft weiter und lässt Gesichter aus, die du gerade geändert hast. Unter „Rechenleistung“ siehst du, ob Face Manager den Prozessor oder die Grafikkarte zur Erkennung verwendet.",
        anchors: ["activities"],
        action: openActivities,
      },
      {
        title: "Navigation und Hilfe",
        text: "Wähle einen Bereich in der Hauptnavigation, um seine Übersicht zu öffnen. Mit den Pfeilen in der Kopfleiste wechselst du zwischen besuchten Ansichten. Am Computer kannst du mit „Seitenleiste verkleinern“ links mehr Platz für Fotos schaffen. Unter „Hilfe“ findest du diese Tipps und die Rundtour jederzeit wieder.",
        anchors: ["help"],
      },
    ],
  },
  albums: {
    title: "Alben und Entwürfe finden",
    workspace: "albums",
    steps: [
      {
        title: "Album suchen",
        text: "Kombiniere Teile des Albumtitels, des Reisenamens und das Jahr von Reisebeginn oder Reiseende. In kleinen Fenstern öffnet „Alle Alben“ die Auswahl. Wähle „Reisealben“ für gespeicherte Reisen. Öffne das Titelbild, um die Fotos zu sehen. Der Zurück-Pfeil bringt dich zu deiner Suche zurück.",
        note: "Unter „Vorschläge“ findest du Ereignisse, Ausflüge, Reisen und mögliche Urlaube. „Wiederkehrende Orte“ zeigt getrennte Besuche im selben Jahr. Mit „Offen“ blendest du gespeicherte Alben aus. Öffne eine Gruppe, prüfe die Fotos und speichere deine Auswahl als Album. „Auswahl in Bilder öffnen“ zeigt die ausgewählten Fotos im normalen Raster.",
        anchors: ["album-search"],
      },
      {
        title: "Am Fotobuch weiterarbeiten",
        text: "Wähle „Fotobuchentwürfe“ und dann „Entwurf öffnen“ beim gewünschten Album. Um einen Entwurf anzulegen, öffne das Album auf der Karte, wähle „Fotobuchbild gestalten“ und danach „Entwurf im Album speichern“.",
        anchors: ["album-types"],
      },
    ],
  },
};
