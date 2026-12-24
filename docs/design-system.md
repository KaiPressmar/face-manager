# Face Manager – Gestaltung und Aufbau

Die Bibliothek gehört den Menschen, die ihre Fotos ordnen. In der Übersicht möchten sie Bilder wiedererkennen, beim Prüfen Unterschiede sehen und vor einer Änderung deren Folgen verstehen. Daraus ergeben sich drei Prioritäten in dieser Reihenfolge.

1. **Das Motiv bleibt sichtbar.** Fotos, Gesichter, Karte oder Druckvorschau bekommen die größte zusammenhängende Fläche.
2. **Der Kontext bleibt lesbar.** Bereich, Quelle und Auswahl beantworten verschiedene Fragen. Jede Angabe hat genau einen Ort.
3. **Eine Entscheidung ist nachvollziehbar.** Ein Vorschlag bleibt erkennbar, bis jemand ihn bestätigt. Ein Filter, ein geöffneter Dialog oder ein Seitenwechsel darf keine Zuordnung erzeugen.

Die [Referenzanalyse](design-research.md) begründet die Entscheidungen. Der [Seitenplan mit Such- und Menüregeln](information-architecture.md) ordnet bestehende und neue Aufgaben ein. Die [Kurzprüfung](ui-guidelines.md) gehört zum Review. Dieser Leitfaden beschreibt das Ziel für neue und überarbeitete Ansichten. Die verlinkten Bausteine sind ausführbar. Ältere Spezialansichten können noch abweichende Bedienelemente enthalten.

**Komponenten ausprobieren.** Im Projekt `npm --prefix frontend run dev` starten und [den lokalen Styleguide](http://127.0.0.1:5173/styleguide.html) öffnen. Er zeigt die echten Komponenten für Hell und Dunkel, Sortierung, Suche, leere Treffer, Bestätigung und Rücknahme mit Beispieldaten. Kein Backend nötig. Die [Vorlage](../frontend/src/styleguide.tsx) ist ein eigener Einstieg für die Entwicklung und erscheint nicht in der App.

## Markenbild

Das [App-Zeichen](../frontend/public/favicon.svg) verbindet zwei versetzte Fotoabzüge, eine Person und einen kleinen korallfarbenen Lichtpunkt. Diese Kombination unterscheidet das Produkt von einer allgemeinen Dateiablage. Das Zeichen unverzerrt auf neutralem Grund verwenden. Bei 36 px Kantenlänge mindestens 6 px Freiraum lassen. Im breiten Fenster stehen „Face Manager“ und die Version rechts daneben, im schmalen Fenster haben die Ziele Vorrang. Kein Wasserzeichen auf Fotos oder Exporten.

Petrol verbindet Navigation und primäre Handlungen. Koralle bleibt im Zeichen. Das Herz hat eine eigene Farbe, Gefahren ebenfalls. Verbindungen zwischen Personen und Markierungen auf Karten erhalten ihre unterscheidbaren Farben auch bei eigener Akzentwahl. Dunkle Flächen bleiben gedämpft, helle wirken wie neutrales Papier. Keine Farbverläufe auf Textflächen, keine farbigen Schatten an Kacheln. Bei der Beurteilung einer Aufnahme gehören Helligkeit und Farbe dem Bild.

**Sprache.** Direktes „du“ verwenden. Ziele heißen „Bilder“, „Personen“, „Karte“ und „Alben“. Handlungen beginnen mit dem Objekt oder dem Verb, etwa „Name speichern“, „3 Fotos auswählen“ oder „Zur Fotoliste springen“. „Gruppe“ bezeichnet gemeinsam gezeigte Gesichter. „Person“ bezeichnet die benannte Identität. „Aus Album entfernen“ und „Datei löschen“ sind verschiedene Vorgänge. Bei einem Fehler zuerst den betroffenen Gegenstand nennen, dann einen möglichen nächsten Schritt. Beispiel „Der Ordner ist nicht erreichbar. Verbinde das Laufwerk und prüfe den Ordner erneut.“

## Aufbau nach Geltungsbereich

Jede neue Funktion beginnt mit der Frage, worauf sie wirkt. Vom kleinsten passenden Kontext aus nach außen gehen.

| Gilt für                | Ort                                                          | Beispiel                                                                                | Bleibt bei einem Wechsel erhalten                            |
| ----------------------- | ------------------------------------------------------------ | --------------------------------------------------------------------------------------- | ------------------------------------------------------------ |
| Anwendung               | Kopfleiste rechts, getrennte Gruppen für Arbeit und Hilfe    | Bilder hinzufügen, Aktivitäten, Hilfe, Farbschema                                       | Laufender Import, Theme                                      |
| Arbeitsbereich          | Hauptnavigation links, kompakt oben                          | Bilder, Personen, Karte und Alben, darunter Verwaltung mit Dateinamen und Einstellungen | Verlauf. Erneutes Öffnen desselben Ziels führt zur Übersicht |
| Ansicht eines Bereichs  | Am Titel oder unmittelbar darunter                           | Standorte und Verlauf, Verzeichnis und Prüfbereiche                                     | Gültige Quelle, etwa das gewählte Album                      |
| Aktueller Bestand       | Such- und Filterleiste, aktive Kriterien bei der Trefferzahl | „Porträt“ in einem bestimmten Album                                                     | Kriterien beim Öffnen eines Fotos und bei Rückkehr           |
| Auswahl                 | Eigene Leiste anstelle der normalen Aktionen                 | „3 Fotos ausgewählt“, Album hinzufügen, Auswahl aufheben                                | Nur weiterhin gültige IDs aus derselben Bibliothek           |
| Einzelnes Objekt        | An Kachel, Zeile, Detailansicht oder im Inspektor            | Favorit, Dateiname, Person verwalten                                                    | Rücksprung zum Ausgangsobjekt, soweit vorhanden              |
| Vorübergehender Entwurf | Begrenztes Formular oder Dialog                              | Umbenennung prüfen, Album erstellen                                                     | Bei Fehlern die Eingabe, bei Abbruch der vorherige Stand     |

### Fenster und Navigation

```text
┌─────────────────┬──────────────────────────────────────────────────────────┐
│ Zeichen · Name  │ Seitenleiste  ‹  ›      Hinzufügen  Aktivitäten │ Hilfe ◐ │
│                 ├──────────────────────────────────────────────────────────┤
│ Bibliothek      │ Titel                                    lokale Aktion │
│   Bilder        │ [Ansichten, nur wenn es mehrere gibt]                  │
│   Personen      │ Suche   Filter                  Quelle   Auswahl       │
│   Karte         │ [Treffer und aktive Kriterien]                         │
│   Alben         │                                                        │
│ ─────────────── │                                                        │
│ Verwaltung      │ Medienfläche                          [Inspektor]      │
│   Dateinamen    │                                                        │
│   Einstellungen │                                                        │
└─────────────────┴──────────────────────────────────────────────────────────┘
```

- **Breit über 900 effektiven Pixeln.** Die Seitenleiste belegt 16 % der Fensterbreite, begrenzt auf 188–224 px. Die 72 px breite Symbolansicht behält alle sechs Ziele, den aktuellen Bereich neben den Pfeilen und das Änderungsprotokoll am Zeichen. Beim nächsten Start sind die Beschriftungen wieder sichtbar. Die Kopfleiste ist regulär mindestens 56 px hoch. Der Titel gehört in den Inhalt.
- **Bis 900 px.** Oben stehen drei benannte Hauptziele und „Mehr“. Darin liegen Alben, Verwaltung, Version und gegebenenfalls das Update. Die Kopfzeile darunter enthält Verlauf und globale Aktionen. Für weitere lokale Ziele öffnet der Name der aktuellen Unterseite die Liste. „Mehr“ ist für die Hauptnavigation reserviert, lokale Aktionen bekommen eigene Namen.
- **Bis 540 px.** Symbole stehen über den Zielnamen. Bis 360 px ersetzen beschriftete Symbole die langen globalen Aktionen. Bei weniger als 18 rem innerhalb der Navigation haben zwei Zeilen mit je zwei Namen Vorrang. Die Breite nach App-Zoom zählt. Für lokale Elemente die tatsächlich verfügbare Breite messen, etwa mit Containerabfragen. Fällt ein zweites Panel weg, wechselt ein lokaler Schalter zwischen den Flächen.
- **Kurze Fenster.** Bis 500 px Höhe Leistenabstände verkleinern. Bei Tastatur und Maus sind 32 px hohe kompakte Ziele möglich. Das aktive Objekt muss per Tastatur vollständig erreichbar bleiben. Keine fixe Mindesthöhe für den gesamten Inhalt.
- **Rückweg.** Links führen zu stabilen Adressen, Schaltflächen führen Handlungen aus. Strg+F fokussiert die lokale Suche, Strg+O öffnet den Import. Alt+Links und Alt+Rechts folgen dem Verlauf. Nach dem Schließen zur auslösenden Kachel zurückkehren. Ist sie entfallen, das nächste gültige Objekt oder die Überschrift fokussieren.

## Visuelle Werte

[theme.css](../frontend/src/styles/theme.css) ist die verbindliche Palette. Neue Komponenten verwenden die Rollen direkt. Werte für benutzerdefinierte Akzente entstehen in [accentColor.ts](../frontend/src/utils/accentColor.ts). Bei Änderungen der neutralen Flächen auch die Kontrastfälle in [accent-color.test.cjs](../frontend/tests/accent-color.test.cjs) anpassen.

| Rolle                                        | Hell              | Dunkel            | Verwendung                                              |
| -------------------------------------------- | ----------------- | ----------------- | ------------------------------------------------------- |
| `--theme-canvas`                             | #FFFFFF           | #151719           | Grundfläche und Inhaltskopf                             |
| `--theme-sidebar`                            | #F3F6F6           | #1B1E21           | Bereichswechsel                                         |
| `--theme-panel` / `--theme-group`            | #F9FBFB / #E9EFEF | #202427 / #2B3034 | Inspektor, zusammengehörige Regler                      |
| `--theme-overlay`                            | #F9FBFB           | #262B2F           | Aufklappende Optionen                                   |
| `--theme-text` / `--theme-text-secondary`    | #162226 / #4F6065 | #F4F6F7 / #B7C1C6 | Name und ergänzende Angaben                             |
| `--theme-action` / `--theme-on-action`       | #006761 / #FFFFFF | #82DED2 / #062F30 | Hauptaktion und Text darauf                             |
| `--theme-selected` / `--theme-selected-text` | #D6F2EE / #004F4B | #193F40 / #B5F6EF | Aktive Ansicht mit zusätzlicher Form oder Schriftstärke |
| `--theme-focus`                              | #006B77           | #80DFED           | Tastaturring mit Abstand zur Auswahl                    |
| `--theme-danger`                             | #97364A           | #FF9CAD           | Riskante Bestätigung, immer mit eindeutigem Verb        |

- **Schrift.** Systemschrift, deutscher Satzfall, linksbündig. Titel 24–32 px, Abschnitt 18 px, Lesetext 16 px, Bedienelement 14 px, Metadaten 12 px bei 16 px Grundschrift. Dafür `--font-title`, `--font-section`, `--font-body`, `--font-control` und `--font-meta` verwenden. Zeilenhöhe etwa 1,15 bei Titeln und 1,5 im Fließtext. Kurze Zahlen tabellarisch. Bei langen Dateipfaden Anfang und Dateiname zugänglich halten.
- **Abstände.** 4 px innerhalb eines Paares, 8 px zwischen Werkzeugen, 12–16 px innerhalb von Gruppen, 24–32 px zwischen Abschnitten. Außen `--workspace-inline` mit 14–32 px. Im Fotoraster sind 6 px Fuge ein eigener Wert aus [photoGridLayout.ts](../frontend/src/components/people/photoGridLayout.ts). Maße und Berechnung der sichtbaren Zeilen zusammen ändern.
- **Form.** Suchfelder, Schaltflächen, Filter, Reiter und ihre Ladeplatzhalter verwenden `--radius-control` (10 px). Auch eine kombinierte Suche mit „Sucharten“ hat nur eine Außenkontur. In einer segmentierten Auswahl folgt die Innenrundung dem Abstand zur gemeinsamen Außenkante. Die übrigen Rollen sind kleine Bildkanten (4 px), Menüs (12 px) und Dialoge (16 px). Runde Formen bleiben Porträts, kleinen Zählern, Farbmusterpunkten und Symbolen direkt auf Fotos vorbehalten. Einfache Trennlinien zwischen Bereichen, Schatten für frei liegende Menüs und Dialoge.
- **Interaktion.** Optisches Symbol 16–20 px mit runden Strichenden. Klickfläche regulär mindestens 36 px, auf Touchflächen möglichst 44 px. Fokus mindestens 2 px mit 2 px Abstand. Über Bildern hellen und dunklen Rand kombinieren. Hover gibt zusätzliche Orientierung. Sichtbare Namen und Tastaturbedienung bleiben ohne Hover erhalten. Übergänge 130 ms für Farbe, höchstens 200 ms für einen Ebenenwechsel. Bei reduzierter Bewegung ohne Verschiebung wechseln.

## Bausteine und Regeln

| Baustein                                                                                                                                              | Anatomie und Platz                                                                                                                                                                                          | Verhalten                                                                                                                                                                                             |
| ----------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [Icon](../frontend/src/components/shared/Icon.tsx)                                                                                                    | Einfarbig, links vom Text. Pfeil nach unten für ein Menü, zur Seite für einen nächsten Schritt.                                                                                                             | Dekorativ. Das umgebende Element trägt Namen und gegebenenfalls Tooltip. Keine Emoji als alleinige Befehle.                                                                                           |
| [ActionButton](../frontend/src/components/shared/ActionButton.tsx)                                                                                    | Pro aktiver Aufgabe höchstens eine gefüllte Hauptaktion rechts. Sekundär für Alternativen, ruhig für Hilfswege, Gefahr für den letzten riskanten Schritt.                                                   | Standardtyp button. Formulare wählen submit explizit. Bei laufender Arbeit Doppelklick sperren, Fortschritt ankündigen. Bei unklarer Sperre den Grund in der Nähe zeigen.                             |
| [SectionNavigation](../frontend/src/components/shared/SectionNavigation.tsx)                                                                          | Gleichrangige Unterseiten. Geordnete Ziele, Zähleinheit und aktueller Schlüssel. Bei wenig Platz genau ein Schalter mit der aktiven Bezeichnung und Pfeil.                                                  | [Personen](screenshots/people-directory.webp), [Alben](screenshots/albums-compact.webp)                                                                                                               |
| [OptionGroup](../frontend/src/components/shared/OptionGroup.tsx)                                                                                      | Im geöffneten Menü alle Alternativen direkt anwählbar. Ausgewählte Zeile mit Haken und aria-pressed. Sofortige Einzelwahl schließt, mehrere voneinander unabhängige Gruppen bleiben zur Anpassung geöffnet. | [Sortierung](screenshots/people-order.webp), [Bildansicht](screenshots/photo-view.webp)                                                                                                               |
| [ModeSwitch](../frontend/src/components/shared/ModeSwitch.tsx)                                                                                        | Zwei bis vier gleichrangige Ansichten direkt am betroffenen Inhalt.                                                                                                                                         | Genau ein gedrückter Wert. Jede Taste per Tab erreichbar, Leertaste oder Enter wechselt. Bei verschiedenen Zielseiten Navigation mit Links verwenden.                                                 |
| [SearchField](../frontend/src/components/shared/SearchField.tsx) und [LibraryFilterBar](../frontend/src/components/shared/LibraryFilterBar.tsx)       | Lupe links, Eingabe, Löschen rechts. Sucharten und Filter folgen. Quellen und Auswahl bilden eine eigene Gruppe.                                                                                            | Eingabetaste übernimmt sofort. Löschen betrifft nur den Suchtext. Aktive Filter anzeigen. Rastergröße und Sortierung dürfen die Treffermenge nicht verändern.                                         |
| [ActionPopover](../frontend/src/components/shared/ActionPopover.tsx)                                                                                  | Kurze Liste lokaler Aktionen am Auslöser. 6 px Abstand, mindestens 8 px Fensterrand, intern scrollen.                                                                                                       | Erstes bedienbares Element fokussieren. Tab wechselt die Optionen. Escape kehrt zum Auslöser zurück. Bei Fokuswechsel nach außen schließen. Für mehrteilige Eingaben einen eigenen Entwurf verwenden. |
| [DialogFrame](../frontend/src/components/shared/DialogFrame.tsx) und [ConfirmActionDialog](../frontend/src/components/shared/ConfirmActionDialog.tsx) | Titel, betroffene Objekte, Folge, etwaige Fehlermeldung, unten rechts Abbrechen und Aktionsverb. Für Bestätigungen höchstens 30 rem, außen 12 px Luft.                                                      | Fokus bleibt im Dialog. Sichere Option zuerst. Beim Speichern warten, bei Fehler Eingaben erhalten und erneut versuchen lassen.                                                                       |
| [LoadingStatus](../frontend/src/components/shared/LoadingStatus.tsx)                                                                                  | Statt eines noch nicht verfügbaren Inhalts oder bei dessen Überschrift.                                                                                                                                     | Erste Ladung ankündigen, kurze Wartezeit vor Animation. Beim Nachladen vorhandene Treffer stehen lassen und veraltete Aktionen sichern.                                                               |

### Gesichter auf Fotos

Das Gesichtssymbol wirkt auf alle Fotoansichten. [FaceVisibilityControl](../frontend/src/components/people/FaceVisibilityControl.tsx) kombiniert den Schalter mit einem `ActionPopover`. Die `OptionGroup` verwendet dieselben drei Werte wie „Bilder → Ansicht“. Der Haken zeigt die gespeicherte Wahl. Ausblenden und erneutes Einblenden stellen innerhalb der Sitzung die vorherige Auswahl wieder her. Beim Zeichnen bleibt der bearbeitete Entwurf sichtbar.

**Farbschema.** Wer ein Gesicht direkt im Raster öffnet, arbeitet im Farbschema der App. Die Vollbildgalerie hat eine dunkle Bildumgebung. Ihre Menüs, Bilddetails und nachgelagerten Dialoge nutzen durchgehend die dunklen Farbrollen einschließlich der dunklen Variante des gewählten Akzents. Beim Schließen gilt wieder das Schema des Ausgangsbereichs.

| Element                         | Regel                                                                                                                                                                                                                                                                |
| ------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Foto                            | Neutrale Umgebung. Keine Tönung der Haut oder flächige Abdunklung anderer Personen beim Überfahren.                                                                                                                                                                  |
| Erkanntes Gesicht               | Vier offene, gerundete Ecken mit dunkler Schattenkante. Die gesamte Fläche innerhalb der Ecken ist bedienbar.                                                                                                                                                        |
| Beschriftung                    | 28 px hohe dunkle Kapsel mit weißer Schrift und farbigem Symbol. Die 12 px kurze Bildunterschrift hat eine ausführliche Entsprechung in den Bilddetails. Person, Fragezeichen und Archiv unterscheiden die Zustände.                                                 |
| Aktuelles Gesicht einer Prüfung | Dauerhaft geschlossener, kräftigerer Umriss und ausgefülltes Schild. Die übrigen Personen bleiben auffindbar.                                                                                                                                                        |
| Tastatur und Maus               | Bei Fokus oder Hover schließen sich die Ecken in 220 ms. Auch das Porträt in den Bilddetails hebt das zugehörige Gesicht hervor. Das Symbol hebt sich einmal kurz. Fokus erhält zusätzlich eine feste Kontur. Bei reduzierter Bewegung wechseln die Zustände sofort. |
| Dialog                          | Porträt, Name und Dateiname bilden den Bezugspunkt. Eine Person suchen oder neu anlegen, die Auswahl bestätigen und anschließend zum Bild zurückkehren. Die Gruppenaktion steht getrennt darunter.                                                                   |

- **Viele Gesichter.** Ab vier unbenannten Gesichtern im Raster führt ein gemeinsamer Zähler zur Galerie. Dort bekommen einzelne Gesichter wieder eigene Schilder. Bei Platzmangel rücken diese an den Bildrand oder werden zum Symbol. Der Name bleibt in den Bilddetails erreichbar.
- **Einzelnes Gesicht.** Das Schild und das Porträt in den Bilddetails öffnen denselben `DialogFrame`. Ein unsicherer Vorschlag zeigt Vergleichsbild, Name und Hinweis. Nur der bestätigte Ausschnitt wechselt die Zuordnung. „Als unbekannt markieren“ verschiebt ihn ins Archiv.
- **Gesichtsgruppe.** „Gesichtsgruppe öffnen“ führt zur gemeinsamen Bearbeitung in „Personen“. Vor einer Zuordnung bleibt erkennbar, welche Gesichter gewählt wurden. Ein fehlgeschlagener Versuch erhält die Eingabe.
- **Rahmen bearbeiten.** Die Mitte verschiebt den Ausschnitt, die vier Griffe ändern seine Größe. Zwei Berührungen oder die Tastatur bieten Alternativen. „Rahmen speichern“ betrifft nur das aktuelle Gesicht. Die Zuordnung bleibt erhalten. Der Hinweis auf entfallende automatische Vergleiche steht vor dem Speichern.

[Einzelzuweisung in der Galerie](screenshots/face-assignment.webp) · [Rahmen in der Galerie](screenshots/face-correction.webp) · [Einzelzuweisung im hellen Raster](screenshots/face-assignment-light.webp) · [Rahmen im hellen Raster](screenshots/face-correction-light.webp)

### Menü oder Untermenü wählen

1. Ist es ein dauerhaftes Ziel? In die Hauptnavigation oder die lokale Navigationszeile aufnehmen. „Mehr“ darf seltene Ziele bündeln. Das gewählte Ziel auch bei geschlossenem Menü kenntlich machen.
2. Gehört es zu einem Objekt? Im Kontextmenü zuerst Öffnen und Anzeigen, dann Bearbeiten, zuletzt durch Abstand getrennt Entfernen. Dieselben Handlungen auch per sichtbarer Schaltfläche oder Tastatur anbieten. Ein Rechtsklick auf ein unmarkiertes Objekt darf keine andere Auswahl verändern.
3. Ist es ein Befehlssatz mit Pfeiltastennavigation? Das [Farbschema](../frontend/src/components/layout/Topbar.tsx) zeigt den vollständigen Menüvertrag mit Anfang, Ende, Auswahl und Escape. Ein Formular mit Feldern bleibt eine Gruppe mit Tab-Reihenfolge.
4. Braucht die Option weitere Angaben? Nur eine zusätzliche Ebene. Kurze Alternativen als Liste, zusammengehörige Filterfelder als benannte Gruppe. Beim nächsten Schritt ein fokussiertes Formular oder einen Inspektor öffnen. Kein drittes schwebendes Menü. Im schmalen Fenster den Inhalt derselben Fläche wechseln, mit eindeutigem Rückweg.
5. Ändert die Arbeit das Bild schrittweise? Inspektor oder Arbeitsansicht mit dauerhaft sichtbarer Vorschau. Die Arbeitsfläche beim Öffnen einer einzelnen Option weder verschieben noch neu zentrieren.

### Auswahl und Suche konsistent gestalten

- Suchfelder tragen eine Lupe, einen dauerhaft zugänglichen Namen und bei Inhalt eine Taste zum Leeren. Der Platzhalter zeigt die erwartete Eingabe. „Dateiname oder Pfad“ und „Ort, Tag oder Reise“ machen den Suchbereich sichtbar. Eine neue Suchart, die auf eine andere Seite führt, nennt das Ziel.
- Einfache Formularwerte verwenden ein beschriftetes Select. Die [gemeinsame Darstellung](../frontend/src/styles/controls.css) gestaltet die Liste in geeigneten Desktopbrowsern. Touchgeräte und ältere Webviews behalten die Systemauswahl. Ein angehaktes Element markiert den Wert, der Fokusrahmen die aktuelle Tastaturposition.
- Bei gleichrangigen Zielen bleibt die Schriftstärke konstant. Auswahl per Unterstreichung und Fläche markieren. Bei Menüaktionen erlauben Pfeile und Pos1/Ende den Sprung zwischen den sichtbaren Tasten. Eingabefelder behalten ihre eigenen Tasten.
- Häufige Aufgaben erhalten eine direkte Auswahl. Ein Aufnahmetag benötigt ein Datum, ein Monat einen Monatswert. Nur für eine Spanne zwei Datumsfelder zeigen. Die Zeitleiste bewegt die Ansicht zum Dateidatum. Sie setzt keinen Aufnahmefilter.
- Gespeicherte Filter zeigen ab sechs Einträgen eine lokale Suche. Vor dem Löschen fragt der Bestätigungsdialog mit dem konkreten Namen nach. Abbrechen erhält den Fokus am Auslöser. Die Fotos bleiben erhalten.

**Zustände in Leisten.** Ruhende Aktionen erhalten eine neutrale Fläche. Suchfelder haben einen sichtbaren Eingaberand und die Lupe links. Die aktive Unterseite erhält die Auswahlfarbe und `aria-current`. Beim Überfahren eines anderen Ziels hellt sich nur dessen Hintergrund neutral auf. Ein Ansichtsumschalter hebt den gewählten Wert mit Akzentfläche und `aria-pressed` hervor. Der Tastaturfokus bleibt ein eigener Ring. Beim Prüfen die tatsächlich berechneten Radien vergleichen, auch nach dem Laden einer weiteren Unterseite.

### Tastatur und Suche

- Ein Kürzel gehört zum sichtbaren Werkzeug. Hinweise am Auslöser, `aria-keyshortcuts`, Hilfe und Browsertest gemeinsam aktualisieren. Alt+K zeigt die Übersicht. Kein globaler Befehl darf hinter einem modalen Dialog wirken. Bei Texteingaben bleiben Pfeile und Zeichen im Feld.
- In Unterseiten bewegt links/rechts den Fokus, in Menüs oben/unten. Pos1 und Ende erreichen die Ränder. Erst Enter oder die Leertaste aktiviert den fokussierten Befehl. Escape leert zuerst ein belegtes Suchfeld, dann schließt es die darüberliegende Ansicht und stellt den Fokus wieder her.
- Die Kartensuche öffnet jeweils eine Aufgabe. „Ort“ kombiniert Ortsnamen und Aufnahmejahr. „Tag“ zeigt den Kalender. „Reise“ übergibt die Eingabe an die Reisevorschläge. Eingabe und Treffer bleiben räumlich verbunden. Die Fotobuchaktion steht am Desktop in der Titelzeile. Ab 1120 Pixeln Arbeitsbreite passen auch Suche und Kartenfilter in diese Zeile. Darunter bleiben aktive Kriterien sichtbar. Die kompakte Anzeige zählt sie am Filtersymbol. Die Aktionen an der Fotoliste gelten für die Treffer. Ortsmarkierungen zeigen ein Foto aus der gefilterten Gruppe mit Zähler. Bei mehr als 32 Gruppen oder fehlendem Vorschaubild bleibt der Zahlenpunkt. Dateinamen auf Fotokacheln bei Mauszeiger oder Tastaturfokus einblenden, auf Touchflächen dauerhaft zeigen.

### Unterseiten, Ansichten und Aufgaben

Vor dem Einbau einer neuen Taste ihr Ziel, die betroffenen Fotos und den Rückweg aufschreiben. Haben zwei Tasten dasselbe Ziel und dieselbe Menge, bleibt ein Einstieg. Bei abweichenden Mengen die Quelle am Inhalt ausweisen. Ein eigener Befehl für eine andere Menge nennt diese ausdrücklich.

- **Unterseite** – Personen und Alben verwenden `SectionNavigation` direkt unter dem Titel. Die gemeinsame Fläche endet nach dem letzten Ziel. Innenabstand 4 px, Abstand zwischen Zielen 2 px, Symbol 17 px, Zielhöhe mindestens 36 px und bei Touch 44 px. Eine feine Innenkante und die Auswahlfarbe markieren das aktuelle Ziel. Beim Wechsel bleiben Maße und Schriftgewicht unverändert. Bei knapper Breite zuerst die Symbole ausblenden. Zahlen stehen in gleich breiten Ziffern ohne eigene Fläche neben dem Namen. Ein Strich bezeichnet eine unbekannte Gesamtzahl. Passt die ganze Reihe nicht, öffnet das aktive Ziel ein Menü mit rechtsbündigen Zahlen. Bei sechsstelligen Werten und auf 320 px prüfen. Beim Wechsel bleiben Titel, Leiste und Suche an ihrer Position.
- **Ansicht** – Zwei kurze gleichrangige Sichten stehen zusammen am Titel. Auf der Karte wechselt nur „Standorte | Verlauf“ die zeitliche Darstellung. Vorrang haben der gewählte Ort oder feste Bereich, dann der gezoomte Ausschnitt, sonst die Weltkarte. Am Ergebnis die Quelle zeigen. Unter „Standorte“ wieder am Ausgangspunkt landen. Die Fotoliste darf Aktionen für alle Treffer und für markierte Fotos anbieten.
- **Aufgabe** – Der Kopf des Aktivitätenfensters hält Zusammenfassung und Schließen erreichbar. Direkt unter dem Kopf gehören Name, messbarer Fortschritt, verbleibende Zeit und Steuerung zusammen. Ergebnisse direkt der Aufgabe zuordnen. Warteschlange auf eine Zeile mit Anzahl reduzieren. Bei laufender Arbeit auch die Abschlüsse zusammenfassen. Fehler und manuelle Pausen sichtbar lassen. Direkte Sprünge öffnen die Gruppe und fokussieren den Eintrag. Automatisches Warten und eine vom Nutzer gewählte Pause unterscheiden. Keine leere Historie unter einer laufenden Aufgabe.
- **Abnahme** – Eine laufende Aufgabe und sechs wartende simulieren. Bei einer schmalen Anzeige müssen Ergebnislinks umbrechen dürfen. Eine unterbrochene Verbindung darf keinen falschen Abschluss anzeigen. Unterseiten per Tastatur wechseln, den eingeschränkten Vergleich öffnen und mit Escape schließen. Bei einem gefilterten Kartenbereich Hin- und Rückweg mit demselben Album prüfen.

### Zustände planen

Beim Wechsel bleiben Titel, Unterseitenleiste und Werkzeuge an denselben Positionen. Platz für Zähler, Suchfeld und Kartenkontext von Anfang an reservieren. Scrollposition und Fokus vor dem ersten sichtbaren Bild setzen. Beim Zurückgehen hat die gespeicherte Position Vorrang vor dem Standardziel.

- Beim ersten Laden die Form der erwarteten Inhalte mit denselben Rastermaßen wie im fertigen Zustand zeigen. Pro Bereich eine Statusmeldung für Screenreader, dekorative Formen ausblenden und keine bedienbar wirkenden Attrappen in die Tabfolge aufnehmen.
- Bei kurzen Wartezeiten bleiben die Formen ruhig. Nach 250 ms darf sich ihre Deckkraft dreimal über je 1,65 s sanft ändern. Bei reduzierter Bewegung und in inaktiven Ansichten bleiben sie statisch. [Ladezustand im Styleguide ausprobieren](../frontend/styleguide.html).
- Beim Aktualisieren nutzbare Inhalte stehen lassen. Ergebnisse einer alten Suche bis zum Austausch sichtbar absetzen und gegen Aktionen sperren. Beim Bibliothekswechsel keine alten Daten zeigen.
- Mit verzögerten Antworten und schmalem Fenster prüfen, ob der erste Inhalt an der vorgesehenen Stelle erscheint. Auch den Rückweg von einer tiefen Scrollposition und direkte Abschnittslinks testen.

| Zustand                          | Anzeige                                                     | Nächster Schritt                                          |
| -------------------------------- | ----------------------------------------------------------- | --------------------------------------------------------- |
| Leer                             | „Noch keine Bilder“ und ein Einstieg                        | Bilder hinzufügen                                         |
| Keine Treffer                    | Suchtext, Quelle und Kriterien bleiben stehen               | Eine Einschränkung lösen oder Suche leeren                |
| Teilweise verfügbar              | Geladenen Anteil von Gesamtzahl unterscheiden               | Weitere laden oder verfügbare Objekte ausdrücklich wählen |
| Markiert                         | Haken und Rand am Objekt, Anzahl und Umfang in der Leiste   | Ausführen oder Auswahl aufheben                           |
| In Arbeit                        | Fortschritt am Auslöser, längere Aufgaben unter Aktivitäten | Andere Bereiche weiterbenutzen                            |
| Fehler oder offline              | Fehler am betroffenen Feld, Ordner oder Foto                | Erneut versuchen, Quelle prüfen oder abbrechen            |
| Erfolg                           | Kurze Statusmeldung, bei Bedarf Rücknahme                   | Fokus im Arbeitskontext erhalten                          |
| Konflikt oder Bibliothekswechsel | Betroffene Auswahl nicht mehr ausführbar                    | Aktuellen Stand laden und erneut prüfen                   |

## Schablonen für Arbeitsbereiche

| Bereich                                                                                         | Komposition                                                                                                                                                                                                                                                                    | Bei wenig Platz                                                                                                                     |
| ----------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------- |
| [Bilder](screenshots/photo-library.webp)                                                        | Titel und Ordnerverwaltung, Suchzeile, Kriterien, dann lückenarmes Raster. Favorit unten rechts. Die Auswahl ersetzt die Suchwerkzeuge.                                                                                                                                        | [Kompakt](screenshots/photo-library-compact.webp) mit zweiter Aktionszeile. Sucharten können hinter Punkten liegen.                 |
| [Einzelbild](screenshots/photo-gallery.webp) und [Vergleich](screenshots/photo-comparison.webp) | Dunkle Bühne, Bildwechsel am Rand, Details rechts. Aktuelles Bild und Referenz benennen. Gemeinsamen Zoom über beiden zeigen.                                                                                                                                                  | Je ein großes Bild, expliziter Wechsel und gemeinsamer Zoom. Details auf eigener Ebene schließen, bevor die Galerie verlassen wird. |
| [Personen](screenshots/people-directory.webp)                                                   | Unter „Personen“ folgt die Bereichsleiste, darunter die Suche. Rundes Profilporträt mit Name und Fotoanzahl. Jede Prüfung hat ein festes Ziel in der Bereichsleiste.                                                                                                           | Der aktuelle Bereich öffnet die übrigen Ziele. Im Profil nur Aktionen für diese Person anzeigen.                                    |
| [Prüfung](screenshots/people-review.webp)                                                       | Bestätigtes Beispiel und Vorschlag voneinander trennen. Rechteckige Ausschnitte zum Vergleichen. Gruppen einer Zielperson zuordnen. Anzahl am jeweiligen Objekt.                                                                                                               | Gruppe einzeln mit Vor und Zurück. Zum Original und in die Ergebnisliste jeweils mit erhaltenem Bezug zurückkehren.                 |
| [Karte](screenshots/photo-map.webp)                                                             | Standorte und Verlauf beim Titel. Bereich und Filter über der Karte. Eine Werkzeugleiste direkt unter der Karte, rechts Fotos oder Stopps. „Galerie“ bleibt auf der Karte, das Häkchen startet die Auswahl. Unter den drei Punkten übernimmt „In »Bilder« öffnen“ die Treffer. | Fotostreifen unter der Karte. Karte und Treffer wechseln auf derselben Fläche. Stopp, Filter und Ausschnitt behalten.               |
| [Alben](screenshots/albums.webp)                                                                | Titelsuche und Teilmengen vor dem Titelraster. Das Titelbild öffnet Fotos, der eigene Befehl den Entwurf.                                                                                                                                                                      | [Kompakt](screenshots/albums-compact.webp) unter Mehr, längere Titel dürfen umbrechen.                                              |
| [Fotobuch](screenshots/photobook.webp)                                                          | Format und Layout gruppieren. Vorschau zentral. Seitenwechsel an der Vorschau, Export als Abschluss.                                                                                                                                                                           | Vorschau und Einstellungen gezielt wechseln. Vor dem Export Seitenzahl und Ziel kontrollieren.                                      |
| [Dateinamen](screenshots/filenames.webp)                                                        | Namensform und Link zum Schema beim Titel. Filter und Sortierung, dann Auswahl und Prüfung. Aktueller und vorgeschlagener Name nebeneinander, Zeilenaktionen rechts.                                                                                                           | Beide Namen übereinander mit Richtung und lesbarem Pfad. Status pro Datei erhalten.                                                 |
| [Einstellungen](screenshots/settings.webp)                                                      | Suche über der lokalen Bereichsliste. Rechts genau eine benannte Aufgabe je Gruppe. Sofortige und gespeicherte Änderungen kenntlich machen.                                                                                                                                    | Kategorie als Auswahlfeld. Nach einem Suchtreffer die konkrete Überschrift fokussieren.                                             |
| [Import](screenshots/import-sources.webp), [Aktivitäten](screenshots/activities.webp)           | Auswahl und Kontrolle im Importdialog. Nach Start Fortschritt rechts oben. Fehler, Wiederholung und betroffene Quelle beieinander.                                                                                                                                             | Menü intern scrollen. Status und letzte Aktion müssen per Tastatur erreichbar sein.                                                 |
| Einrichtung, Hilfe, Updates und Wiederherstellung                                               | Einrichtung erklärt Voraussetzungen und überspringbare Schritte. Hilfe zeigt auf den echten Auslöser. Bei Wiederherstellung Bibliothek, Sicherung und Folgen vor Bestätigung nennen.                                                                                           | Tour erst nach Schließen einer höheren Ebene fortsetzen. Wartung als eigene Aufgabe mit Rückweg öffnen.                             |
| [WLAN](screenshots/wlan-mobile.webp)                                                            | Verbindungsstatus und Trennen im Kopf. Darunter drei Bibliotheksziele. Gemeinsame Symbole, Farben, Gesichter und Fotofugen.                                                                                                                                                    | Keine Desktop-Verwaltung einblenden. Bei Verbindungsverlust den Zustand explizit zeigen.                                            |

## Kopiervorlage für die nächste Änderung

```tsx
// In der Ansicht bleiben Quelle, Auswahl und der auszuführende Befehl.
<ModeSwitch
  label="Kartenansicht"
  value={pane}
  options={[
    { value: "map", label: "Karte", controls: "map-panel" },
    { value: "results", label: "Fotos", controls: "result-panel" },
  ]}
  onChange={setPane}
/>
<ActionPopover label="Weitere Fotoaktionen">
  <ActionButton variant="quiet" icon="album" onClick={openAlbumPicker}>
    Zu Album hinzufügen
  </ActionButton>
</ActionPopover>
```

Für jede neue Seite die [Komponentenschablone](design-research.md#schablone-für-eine-neue-oder-überarbeitete-komponente) ausfüllen. Den passenden Bereich oben wählen, die Aktionsreihenfolge vor dem Layout festlegen und erst dann Breiten und Umbrüche bestimmen. Wiederkehrendes im gemeinsamen Baustein korrigieren. Sonderregeln direkt beim fachlichen Inhalt halten.

**Abnahme.** 1366 × 768 und 1920 × 1080 mit vielen Einträgen, 390 × 844 und 320 × 568 mit geöffnetem Menü, 640 × 360 mit geringer Höhe. Hell, Dunkel, eigene Akzentfarbe, Tastatur, 200 % Zoom und lange deutsche Texte abdecken. Prüfen, ob das erste Motiv, die Auswahl und der Rückweg erreichbar bleiben. Bei verändertem Verhalten den Browserablauf ergänzen und [Bilder der Tour](screenshots/maintenance.md) aktualisieren.

## Kartengrafik und Ausgabe

Die Standardkarte zeigt regionale Geländedetails aus dem lokalen Kartenbestand. Nahe Ortsnamen bekommen bei übersichtlichen Ausschnitten Platz neben den Fotogruppen. Berührungsflächen und Maßstab bleiben frei. Die Ebenenauswahl zeigt Ausschnitte aus dem jeweiligen Kartenmaterial. Petrol kennzeichnet die Auswahl, die Reise behält auf dem Bildschirm ihre warme Kontrastfarbe.

Der Fotobuchdruck nutzt standardmäßig eine serifenlose Schrift auf hellem Papier. Die Route erhält dort den dunklen Petrolton für ausreichenden Kontrast. Maßstab und Legende bleiben vom Motiv getrennt. Die Editoransicht und der Druck verwenden dieselben Vektorpfade für Verkehrsmittel. Text oder eine explizite Beschriftung begleitet jedes interaktive Symbol.
