import type { AppPage } from "../../utils/navigation";

export type HelpTopic =
  "photos" | "people" | "map" | "journeys" | "photobook" | "files" | "settings" | "activities";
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
    text: "Im Suchfeld findest du Fotos nach Dateiname oder Ordner. Mit „Filter und Sortierung“ grenzt du nach Personen, Alben oder Aufnahmezeitraum ein.",
    anchors: ["photo-search", "photo-filters"],
  },
  {
    title: "Gesichtern Namen geben",
    text: "Öffne Personen, um bekannte Gesichter wiederzufinden. Unter „Gesichter prüfen“ kannst du Vorschläge vergleichen und neuen Gesichtern Namen geben.",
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
    text: "Auf der Karte findest du Fotos mit gespeichertem Aufnahmeort. Aus einer Auswahl kannst du ein Reisealbum oder eine Seite fürs Fotobuch gestalten.",
    anchors: ["nav-map"],
    action: { destination: "map", label: "Karte öffnen" },
  },
  {
    title: "Einstellungen",
    text: "Unter „Mehr“ findest du „Einstellungen“. Dort wählst du zuerst die Darstellung. Weiter unten sicherst du deine Bibliothek, prüfst Updates und findest die Erkennungseinstellungen „Für Fortgeschrittene“.",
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
        text: "Öffne „Bilder hinzufügen“ über das Plus in der Kopfleiste und nutze „Ordner auswählen“. Prüfe die Liste und starte den Import mit „Ordner importieren“ (bei mehreren Ordnern steht dort die Anzahl). In den Aktivitäten kannst du den Fortschritt verfolgen.",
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
        text: "Öffne „Filter und Sortierung“ und wähle unter „Zeitraum“ ein Start- und Enddatum. Du kannst auch nur eine Grenze setzen, um Fotos ab oder bis zu einem bestimmten Datum zu sehen. Unter „Nur Monat anzeigen (nach Aufnahmedatum)“ wählst du Monat und Jahr und zeigst mit „Nur diesen Monat anzeigen“ nur diesen Monat an. Die „Zeitleiste“ springt dagegen zu einem Monat des Dateidatums, nach dem die Fotoliste sortiert ist; es kann vom Aufnahmedatum abweichen.",
        emptyLibraryNote:
          "Sobald deine Bibliothek Fotos enthält, findest du den Zeitraum bei den Filtern.",
        anchors: ["photo-dates", "photo-filters"],
      },
      {
        title: "Fotos suchen",
        text: "Gib einen Teil des Dateinamens oder des Ordnerpfads in das Suchfeld „Dateiname oder Ordner“ ein. Über „Suchen“ wendest du die Eingabe sofort an. Die Suche lässt sich mit Filtern für Personen, Alben und Aufnahmezeiträume kombinieren. Unter „Gespeicherte Filter“ kannst du häufige Suchen benennen und wieder öffnen.",
        emptyLibraryNote:
          "Sobald deine Bibliothek Fotos enthält, findest du das Suchfeld über dem Fotoraster.",
        anchors: ["photo-search"],
      },
      {
        title: "Favoriten markieren",
        text: "Markiere Lieblingsfotos mit dem Herz am Foto oder in der Galerie mit „Favorit“. Mit „Favoriten“ neben „Alben“ zeigst du nur deine Favoriten an und kannst sie mit Suche und Filtern kombinieren.",
        note: "In der Galerie setzt oder entfernst du das Herz mit der Taste F. Auch auf der Karte und im Personenprofil kannst du dich auf Favoriten beschränken.",
        emptyLibraryNote:
          "Sobald deine Bibliothek Fotos enthält, findest du den Favoritenfilter neben den Alben.",
        anchors: ["photo-favorites", "photo-search"],
      },
      {
        title: "Mehrere Fotos auswählen",
        text: "Wähle „Fotos auswählen“ und markiere Fotos. Unter „Mehr“ wählst du mit „Bisher gezeigte N wählen“ die aktuell geladenen Fotos. „Alle N Treffer wählen“ nimmt alle Treffer der Suche oder des Filters dazu, auch wenn sie noch nicht angezeigt werden. Mit „Abbrechen“ stoppst du das Laden und behältst deine bisherige Auswahl.",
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
    ],
  },
  people: {
    title: "Gesichtern Namen geben",
    workspace: "review",
    steps: [
      {
        title: "Gesichter prüfen",
        text: "Öffne „Personen“, um nach Namen zu suchen. Unter „Fotos“ und „Gesichter korrigieren“ siehst du passende neue Gesichter und mögliche Fehler bei bestehenden Zuordnungen. „Vorschläge“ und „Zu prüfen“ öffnen die vollständigen Ansichten für diese Person. „Unsicherste zuerst“ zeigt die Gesichter, die am wenigsten zur Person passen, und lässt dich sie zur richtigen Person verschieben oder entfernen. Ist für eine Person noch kein Gesicht bestätigt, zeigt die Ansicht unter „Als typisch verwendet“, womit Face Manager vergleicht; mit „Das ist …“ und dem Namen der Person bestätigst du die richtige Gruppe. Für die ganze Bibliothek wählst du in der Personenübersicht „Gesichter prüfen“; seltener gebrauchte Bereiche wie „Mögliche Fehler“ und „Alle Zuordnungen“ stehen dort unter „Mehr“. Ein „?“ neben einem Begriff erklärt ihn in einem Satz.",
        anchors: ["review-entry", "suggestions", "nav-people"],
        advance: { destination: "suggestions", label: "Vorschläge öffnen und weiter" },
      },
      {
        title: "Namensvorschläge prüfen",
        text: "Unter „Vorschläge“ zeigt „Pro Person“ alle Gesichter, die zu einer Person passen, vorausgewählt auf einer Karte. Wähle Unpassendes per Klick oder Leertaste ab, mit X eine ganze Gruppe, und ordne den Rest mit Enter zu. „Nicht diese Person“ schlägt die abgewählten Gesichter nicht erneut vor. Unter „Mehr“ und „Mögliche Fehler“ vergleichst und korrigierst du bestehende Zuordnungen anhand der Originalfotos.",
        note: "J und K springen zur nächsten oder vorigen Gruppe. Hast du viele der ausgewählten Gesichter noch nicht gesehen, etwa weil sie weiter unten oder in noch nicht geladenen Gruppen liegen, fragt Face Manager vor dem Zuordnen nach. „Nur gesehene zuordnen“ übernimmt nur Gesichter, deren Vorschau bereits sichtbar war. Nach dem Zuordnen macht „Zuordnung rückgängig“ (oder Strg+Z) die Änderung rückgängig. Unter „Einzelne Gruppen“ prüfst du Vorschläge Gruppe für Gruppe und nutzt „Person suchen“ oder „Sortierung“. Bei einem Widerspruch führt „Ersten Widerspruch anzeigen“ zum ersten betroffenen Ausschnitt.",
        anchors: ["suggestions"],
        advance: { destination: "unnamed", label: "Ohne Namen öffnen und weiter" },
      },
      {
        title: "Gesichter zuordnen",
        text: "Öffne unter „Ohne Namen“ eine Gesichtsgruppe, also Gesichter, die Face Manager als ähnlich erkannt hat. Markiere die passenden Gesichter, suche die Person oder lege sie neu an. Prüfe vor dem Bestätigen, wie viele Gesichter ausgewählt sind. Ohne Auswahl gilt der Name für die ganze Gruppe; mit einer Auswahl nur für die markierten Gesichter. Gib den Namen frei ein, zum Beispiel „Anna Müller“. Auch Namen mit Verwandtschaftswort wie „Tante Berta“ nimmt Face Manager an, ohne sie zur Namensprüfung zu markieren. Unter „Person verwalten“ pflegst du Vorname, Nachname und Spitzname getrennt. Überall erscheint ein kurzer Name: der Spitzname oder Vorname, bei gleichen Vornamen mit dem Anfang des Nachnamens, etwa „Anna M.“. Der vollständige Name steht im Tooltip und im Profil.",
        note: "Mit „Größe“ und „Reihenfolge“ findest du etwa einzelne Gesichter schneller. Über die Häkchen vor den Gruppen ordnest du mehrere Gruppen auf einmal zu oder sortierst sie aus. Unter „Aus der Auswahl nehmen“ entfernst du markierte Gesichter aus der Gruppe oder legst sie als unbekannt oder ‚kein Gesicht‘ ab; abgelegte Gesichter findest du unter „Aussortiert“. Mit J und K springst du zur nächsten oder vorigen Gruppe, Leertaste oder X wählt die ganze Gruppe aus, Strg+Z oder „Zuordnung rückgängig“ in der Erfolgsmeldung macht die letzte Änderung rückgängig. Schlägt Face Manager für die Gruppe oder Auswahl eine Person vor, übernimmst du sie mit „Das ist …“ oder mit Enter. Passt beim Tippen im Namensfeld genau eine vorhandene Person, nimmt Enter diese Person. Fehlt ein Gesicht? Öffne das Foto, wähle „Gesicht markieren“ und zeichne einen Rahmen oder tippe zwei Ecken an.",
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
        text: "Wähle „Standorte“ und tippe einen Punkt auf der Karte an, um Fotos von diesem Ort zu sehen. Unter „Karte positionieren“ springst du zu einem Land. Auf dem Touchscreen kannst du mit zwei Fingern zoomen.",
        anchors: ["map-locations"],
      },
      {
        title: "Fotos nach Zeit filtern",
        text: "Unter „Zeitraum“ wählst du ein Aufnahmejahr oder einen eigenen Zeitraum. In schmalen Fenstern findest du die Auswahl unter „Kartenfilter“.",
        anchors: ["map-period", "map-filters"],
      },
      {
        title: "Aufnahmeorte suchen",
        text: "Unter „Ort suchen“ findest du Orte aus deinen Fotos. In einem schmalen Fenster öffnest du die Suche über „Kartenfilter“. Wähle einen Treffer, um den Ort auf der Karte zu sehen, oder grenze die Suche auf ein Aufnahmejahr ein.",
        anchors: ["map-search", "map-filters"],
      },
      {
        title: "Kartenausschnitt auswählen",
        text: "Mit „Sichtbaren Bereich wählen“ übernimmst du den ganzen sichtbaren Ausschnitt. Wähle „Bereich wählen“ und ziehe ein Rechteck für einen eigenen Ausschnitt.",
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
        text: "Wechsle zu „Verlauf“ und grenze den Zeitraum ein. Wenn du bereits Fotos auf der Karte ausgewählt hast, nutze „Verlauf dieser Auswahl“. In schmalen Fenstern findest du diese Aktion unter „Auswahl“.",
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
        text: "Wähle nach „Fertig“ die Schaltfläche „Reisealbum erstellen“ und gib dem Album einen Namen. In schmalen Fenstern findest du die Aktion unter „Auswahl“. Du findest dein Album später über „Alben“ in „Bilder“ oder über den Albumfilter der Karte.",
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
        text: "Wähle auf der Karte einen Bereich, eine Reise oder ein Album. Über „Fotobuchbild gestalten“ öffnest du die Vorschau. In schmalen Fenstern findest du die Aktion unter „Auswahl“.",
        anchors: ["photobook", "map-selection", "map-area", "map-journey"],
      },
      {
        title: "Gestaltung weiterverwenden",
        text: "Wähle Format und Layout. In einem schmalen Fenster findest du beides unter „Gestaltung“. Mit „Ausschnitt anpassen“ kannst du die Karte in der Vorschau verschieben und vergrößern. Unter „Stopps beschriften“ kannst du Namen und Position von Stopps ändern oder sie ausblenden. Am unteren Rand speicherst du einzelne Seiten als PNG oder mehrere als ZIP.",
        note: "Bei „Doppelseite“ ist die Falzzone als Vorschauhilfe einstellbar. Die Landschaftskarte nutzt feinere lokale Geländedetails. Unter „Darstellung“ kannst du Straßen, Gebäude und beim Satellitenstil höher aufgelöste Satellitenbilder einbetten. Mit „Entwurf im Album speichern“ kannst du später unter „Bilder → Alben“ mit denselben Einstellungen weiterarbeiten.",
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
        text: "Vergleiche die aktuellen und vorgeschlagenen Dateinamen. Über „Benennungsschema ändern“ legst du fest, welche Angaben Face Manager in den Namen übernimmt. Unter „Welcher Name?“ wählst du, ob der vollständige Name, nur der Vorname oder der Spitzname im Dateinamen steht.",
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
        text: "Unter „Daten und Wartung“ kannst du eine Sicherung erstellen oder wiederherstellen und die Speicherorte deiner Bibliothek prüfen. Dort findest du unter „Modelle“ auch die Einrichtung für Gesichtserkennung, ähnliche Fotos und Inhaltssuche.",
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
        text: "Unter „Aktuell“ findest du laufende Aufgaben wie die Übertragung, Prüfung und Installation eines Modells. Die Modelleinstellungen erreichst du von dort direkt. „Mögliche Fehler ansehen“ führt zu den verfügbaren Prüfhinweisen. Wartet ein Vorschlag auf genau einen laufenden Import, führt „Import ansehen“ zu dessen Fortschritt. Unter „Zuletzt beendet“ stehen die Ergebnisse. Ausgelassene Bildformate stehen im Importergebnis. Unter „Betroffene Pfade ansehen“ siehst du die beim Import erfassten Fehler. Screenreader melden, wenn Hintergrundaufgaben starten oder alle abgeschlossen sind.",
        note: "Mit „Verarbeitete Gesichter prüfen“ kannst du manuell zuordnen, während der Import weiterläuft. Nach dem Import öffnet „Neue Gesichter prüfen“ die Gruppen. Hintergrundaufgaben wie das Ordnen von Gesichtsgruppen oder das Vorbereiten von Bildvorschauen kannst du mit „Anhalten“ stoppen; nur Importe brechen mit „Abbrechen“ ab. Ändert eine Zuordnung von dir eine mit „Jetzt neu ordnen“ gestartete Gruppierung, steht dort „Pausiert wegen deiner Änderung – wird automatisch fortgesetzt“. Die automatische Neuordnung im Hintergrund läuft weiter und lässt Gesichter aus, die du gerade geändert hast. Unter „Rechenleistung“ siehst du, ob Face Manager den Prozessor oder die Grafikkarte zur Erkennung verwendet.",
        anchors: ["activities"],
        action: openActivities,
      },
      {
        title: "Navigation und Hilfe",
        text: "Wähle einen Bereich in der Hauptnavigation, um seine Übersicht zu öffnen. Die Pfeile neben dem Bereichsnamen führen zu früheren Ansichten. Unter „Hilfe“ findest du diese Tipps und die Rundtour jederzeit wieder.",
        anchors: ["help"],
      },
    ],
  },
};
