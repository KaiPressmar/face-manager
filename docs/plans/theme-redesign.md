# Bedienung und Farbgestaltung von Face Manager

Face Manager bekommt helle, leicht warme Grautöne und ein dunkles Graphit-Theme. Ein gedämpftes Petrol verbindet beide Darstellungen. Fotos, Gesichter und Karten behalten den visuellen Vorrang. Für Hauptaktionen, Auswahl, Tastaturfokus und Status gelten dieselben Regeln in allen Arbeitsbereichen. Die Palette ist ein Entwurf für den Pilot, die Abnahmekriterien gelten für die gesamte Anwendung.

## Funktionsverbesserungen und Abnahme

Die folgenden Abläufe wurden in Chromium mit einer leeren Bibliothek und einer Bibliothek mit 400 Bildern untersucht. Die neuen Ansichten verwenden die gemeinsamen Komponenten und Farbregeln dieses Plans.

| Priorität | Beobachtung | Umsetzung und Abnahme |
| --- | --- | --- |
| 1. Fotos wiederfinden | Die vorhandenen Filter beantworten Fragen nach Personen, Zeitraum und Ordner. Ein bekannter Dateiname lässt sich bisher nicht direkt eingeben. | Ein beschriftetes Suchfeld in „Bilder“ durchsucht Dateinamen und gespeicherte Pfade lokal über die gesamte Bibliothek. Der Backendfilter greift auch bei Folgeseiten, Aktualisierungen und expliziter Karten- oder Reiseauswahl. Er wird mit Album, Zeitraum, Person und Ordner kombiniert. Treffer bleiben bei mehreren Speicherorten eindeutig. Abnahme mit Umlauten, Leerzeichen und literalen Sonderzeichen sowie bei Leerzustand, Rücknavigation und 320 px. Gespeicherte Filter sind eine Folgeausbaustufe nach der ersten Erprobung. |
| 2. Offene Arbeit fortsetzen | „Gesichter prüfen“ kann „Vorschläge · 0“ zeigen, während Gesichter ohne Namen warten. Eine früh geschlossene Rundtour lässt sich nur neu starten. | Der allgemeine Einstieg wählt nach geladenen Zählern verfügbare Vorschläge oder offene Gesichter. Explizite Ziele und Links aus einzelnen Importen behalten ihren Umfang. Rundtour-Fortschritt und abgeschlossen oder bewusst übersprungen werden getrennt gespeichert. „Hilfe“ bietet Fortsetzen und Neustart. Abnahme für vorhandene Nutzerpräferenzen, Abbruch, Neustart und einen noch ladenden Prüfbereich. |
| 3. Zum Ausgangspunkt zurückkehren | Der Ansichtsverlauf stellt ein Album wieder her. Auf der Karte fehlt eine ausdrücklich beschriftete Rückkehr zum Album. Bei Gesichtskorrektur aus einem Foto fehlt ein gleichartiger Rückweg. | „Zurück zum Album“ und „Zurück zum Foto“ nutzen vorhandenen Verlauf und stellen den zugehörigen Kontext wieder her. Wird ein Ursprung durch Bibliothekswechsel oder Löschung ungültig, bleibt der sinnvolle allgemeine Rückweg. Abnahme mit vorheriger Auswahl, Filtern und eingebetteter Galerie sowie mit einem direkt geöffneten Ziel. |
| 4. Import klar zusammenfassen | Beim Import eines Ordners mit PNG und WebP meldete „Aktivitäten“ ein neues Foto. Das ausgelassene WebP war nicht erkennbar. | Erkennbar nicht unterstützte Bildformate je Import nach Endung zählen und im Importergebnis anzeigen, auch ohne hinzugefügte Fotos. Sonstige Dateien zählen dabei nicht als Fotos. Kaputte oder unerreichbare unterstützte Bilder bleiben einzeln prüfbare Fehler. HEIC und WebP auf Decoder, EXIF-Orientierung, Datum, GPS und Installationsaufwand prüfen, bevor die unterstützten Formate erweitert werden. Abnahme mit gemischtem Ordner, Ordnern mit ausschließlich nicht unterstützten Bildern, Wiederholung und älteren Importen. |
| 5. Bibliothek und Originale sicher pflegen | „Daten und Wartung“ zeigt Aktionen und Prüfung. Zuletzt erstellte Sicherung und Folgen einer Bereinigung sind vor der Entscheidung schwer ersichtlich. | Letzte in Face Manager erzeugte Bibliothekssicherung und letzter bekannter Erreichbarkeitsstand erscheinen zusammen. Die Oberfläche erklärt die separate Sicherung der Originale. Bereinigung zeigt prüfbare Auswirkungen auf Fotos, Gesichter und Albumzugehörigkeiten vor der Bestätigung. Sie verwendet dieselben Schutzregeln wie die eigentliche Bereinigung. Bei einer geänderten Auswahl oder Auswirkungen muss erneut geprüft und bestätigt werden. Abnahme mit Mehrfachpfaden, abgezogenem Laufwerk, umbenannter oder seit der Vorschau wieder verfügbarer Datei und älteren Installationen. |

## Befund am aktuellen Stand

Verglichen wurde der Stand `3a79c83` mit derselben Beispielbibliothek in Chromium bei 1360 × 900. Geprüft wurden Bilder, Galerie, Personen, Gesichtsprüfung, Karte, Fotobuch, Dateinamen, Einstellungen, Hilfe, Import und Aktivitäten. Der Systemmodus wurde mit heller und dunkler Systemeinstellung separat gerendert.

| Beobachtung | Konsequenz für das Redesign |
| --- | --- |
| In „Bilder“ bleiben die Fotos auf beiden Grundflächen gut erkennbar. In „Personen“ fällt „Gesichter prüfen“ im Dunkelmodus durch starkes Cyan auf. Navigation, Filter und Hervorhebungen verwenden unterschiedliche Stärken desselben Akzents. | Die vorhandenen Foto- und Arbeitsflächen tragen das Design. Farbe gezielt für die nächste Aktion und für gewählte Zustände einsetzen. |
| In „Dateinamen“ hat die deaktivierte Schaltfläche „Umbenennung prüfen“ selbst im Dunkelmodus eine farbkräftige Füllung. Gesichtsprüfung, Einstellungen und Dateinamen verwenden unterschiedliche Flächen- und Rahmenabstufungen. | Deaktivierte Aktionen neutral darstellen. Dieselben Ebenen und Zustände für Filter, Listen, Vorschau und Bestätigung verwenden. |
| In Hell bleibt die Karte dunkel. Die Galerie verwendet in beiden Modi eine dunkle Bildumgebung. Die Bedienoberfläche der Fotobuchvorschau wechselt das Theme, die Papierseite behält ihre eigene Farbgebung. | Kartenrahmen, Galeriebedienung und Fotobuchdialog auf gemeinsame Rollen umstellen. Den dunklen Kartenstil und die frei gewählte Exportpalette als bewusst eigenständige Inhalte behandeln. |
| Der Importdialog dimmt und verwischt den Hintergrund, die Hilfe lässt ein markiertes Ziel hell und „Aktivitäten“ öffnet ein ungedimmtes Popover. | Dialog, Hilfe und Popover auf gemeinsame Flächen-, Fokus- und Abstandsregeln umstellen. Die jeweilige Interaktion bestimmt, ob und wie die Umgebung abgedunkelt wird. |
| Weißer markierter Text liegt im Hellmodus auf einem transparenten Cyan. Über Weiß ergibt das ungefähr 1,16:1 Kontrast. Die helle Farbpalette ist zudem für explizites Hell und für System/Hell doppelt definiert. | Textmarkierung als geprüfte Kombination aus Text- und Hintergrundfarbe führen. Pro Palette eine Definition verwenden. |

Die zentralen Werte liegen in `neon.css`. `global.css`, `workflow.css`, `hologram.css` und Komponentenstile ergänzen sie mit eigenen Farben. Der Produktionsimport läuft über `main.tsx`. [Theme-Werte](../../frontend/src/styles/neon.css) · [Globale Textauswahl](../../frontend/src/styles/global.css) · [Stylesheet-Einstieg](../../frontend/src/main.tsx)

## Referenzen und Übertragung auf Face Manager

- Lightroom Classic dimmt mit „Lights Out“ die Umgebung, damit das Foto im Vordergrund steht. darktable bietet eine neutrale Umgebung für die Beurteilung von Fotos. Für Face Manager ergibt sich daraus eine neutrale Fotoumgebung mit klarer Trennung von Bild und Bedienelementen. [Adobe Lightroom Classic](https://helpx.adobe.com/lightroom-classic/desktop/workspace/workspace-basics.html) · [darktable](https://docs.darktable.org/usermanual/5.6/en/module-reference/utility-modules/darkroom/color-assessment/)
- Fluent 2 trennt neutrale Grundfarben, Markenfarbe und Statusfarben. Carbon bindet Komponentenfarben an die Ebene, auf der sie erscheinen. Face Manager übernimmt die Rollenlogik und wählt dafür eine eigene Palette. [Fluent 2 Farbrollen](https://fluent2.microsoft.design/color-tokens/) · [Carbon Farbregeln](https://www.carbondesignsystem.com/building-blocks/foundations/color/guidelines)
- WCAG 2.2 gibt überprüfbare Ziele für Textkontrast, erkennbare Komponenten und sichtbaren Tastaturfokus. Die Werte werden auf der tatsächlich gerenderten Fläche geprüft. Auswahl, Fehler, Erfolg und Warnung erhalten zusätzlich zu Farbe ein erkennbares Merkmal wie Text, Häkchen oder Markierung am Rand. [WCAG 2.2](https://www.w3.org/TR/WCAG22/)

## Gestaltung und Farbrollen

Die Arbeitsfläche trägt Navigation und Inhalte. Gruppen und Karten haben eine abgegrenzte Fläche. Popover und Dialoge stehen als deckende Ebene darüber. Abstände und Rahmen übernehmen die Trennung im normalen Layout. Schatten markieren schwebende Ebenen. Als Ausgangswerte für die Form gelten 8 px Radius für Felder und Schaltflächen, 12 px für Karten und 16 px für Dialoge.

Die Systemschrift erhält eine gemeinsame Skala für die gesamte App. Fließtext und Hilfe verwenden `1rem`. Bedienbeschriftungen, Filter und wichtige Statusmeldungen verwenden mindestens `0.875rem`, bei 16 px Grundeinstellung also 14 px. `0.75rem` ist für ergänzende Metadaten wie Zeitstempel vorgesehen. Abschnitts- und Seitentitel beginnen bei `1.125rem` und `1.5rem`. Jeder migrierte Bereich wird bei 200 % Schriftgröße geprüft, einschließlich Dialogtiteln, Fortschritt, Auswahl und Fehlertext.

| Farbrolle | Hell | Dunkel |
| --- | --- | --- |
| Arbeitsfläche | `#F3F4F2` | `#121719` |
| Karte oder Panel | `#FFFFFF` | `#1B2225` |
| Abgesetzte Fläche für Gruppen | `#E9EEEA` | `#242D30` |
| Schwebender Dialog oder Popover | `#FFFFFF` | `#242D30` |
| Primärer Text | `#192522` | `#F1F5F3` |
| Sekundärer Text | `#4B5E56` | `#B6C5BF` |
| Umriss eines Bedienelements, wenn zur Erkennung nötig | `#768781` | `#6D8288` |
| Hauptaktion mit Textfarbe | `#14645D` / `#FFFFFF` | `#72D3C0` / `#102823` |
| Auswahlfläche und Akzenttext | `#DDEFE9` / `#145E57` | `#203B36` / `#A5E8D8` |
| Tastaturfokus, äußerer Ring | `#125F87` | `#8CCBF2` |
| Information, Text / Fläche | `#245F82` / `#E5F0F7` | `#9FCEEE` / `#243541` |
| Erfolg, Text / Fläche | `#236447` / `#E3F2E9` | `#8BDDAB` / `#21362C` |
| Warnung, Text / Fläche | `#784C0F` / `#F9EFDA` | `#F3C274` / `#3A3123` |
| Fehler, Text / Fläche | `#97364A` / `#F8E7EB` | `#FF9CAD` / `#3A2930` |

- **Aktion und Auswahl.** Pro Aufgabenbereich hat eine Aktion Vorrang. In der Bibliothek kann das der Import sein, im Fotobuchdialog der Export. Eine gegebenenfalls ebenfalls sichtbare globale Aktion bleibt dort sekundär. Ein gewählter Tab oder Filter bekommt eine leichte Tönung plus sichtbare Markierung oder Häkchen. Deaktivierte Aktionen werden neutral. Zustände für Zeigerkontakt, Betätigung, Auswahl und Fokus werden als Muster vor der Migration festgelegt.
- **Fokus, Status und Medien.** Der blaue Außenring wird mit einer kontrastierenden Innenkante kombiniert, auf der gefüllten Hauptaktion in Hell etwa in Weiß und in Dunkel in Graphit. Blau und Petrol direkt nebeneinander liegen bei rund 1:1. Ziel sind mindestens 3:1 zwischen Innenkante und Bedienelement sowie zwischen sichtbarer Außenkante und angrenzender App-Oberfläche. Auf Fotos und Karten wird die zweifarbige Kontur über repräsentativen hellen, dunklen und unruhigen Motiven geprüft. Statusfarben bleiben beschriftet. Personenfarben und Kartenkategorien erhalten eigene Rollen mit Namen, Symbolen oder Markierungen als zusätzliche Unterscheidung.
- **Geprüfte Farbpaare.** Sekundärer Text auf der abgesetzten Fläche erreicht 5,89:1 in Hell und 7,85:1 in Dunkel. Text auf der Hauptaktion erreicht 6,98:1 und 8,74:1. Der Umriss gegen die abgesetzte Fläche erreicht 3,22:1 und 3,48:1. Das sind berechnete Paare für die vorgeschlagenen Vollfarben. Transparenz, Fokus, Grafiken und Zustände werden im Pilot am gerenderten Ergebnis gemessen.

## Anwendung auf alle Arbeitsbereiche

| Bereich | Entwurf und konkrete Abnahme |
| --- | --- |
| Navigation, Kopfzeile und kompakte Ansicht | Aktiver Bereich erhält dieselbe Fläche und Randmarkierung in Seitenleiste und kompakter Navigation. Hilfe, Verlauf, Theme und „Mehr“ bleiben mit Tastaturfokus unterscheidbar. |
| Bilder, Alben und Galerie | Fotos ohne farbige Grundfläche. Filter und ausgewählte Fotos folgen einem Muster. Leere und fehlerhafte Vorschauen sind beschriftet. In der Galerie bleibt die Fotoumgebung neutral dunkel, Gesichtsrahmen und Bedienelemente bleiben auf hellen und dunklen Aufnahmen sichtbar. |
| Personen, Vorschläge und Zuordnungsprüfung | Verzeichnis, Liste, Detailansicht und Vergleich verwenden identische Auswahlkennzeichen. Bestätigt, vorgeschlagen, auffällig und aussortiert unterscheiden sich durch Beschriftung und Symbol. Sammelauswahl und Korrekturbestätigung separat begutachten. |
| Karte, Reise und Fotobuch | Kartenfilter, Reisetage, Ergebnisliste und Dialog bedienen sich derselben Rollen. Straßenkarten, Offline-Karte und andere Kartenstile behalten ihre eigenen Inhaltsfarben. Marker, gewählte Route und Stoppnummern auf den tatsächlich verwendeten Kartenstilen prüfen. Papier-, Druck- und Exportfarben folgen dem Fotobuchentwurf. |
| Dateinamen | Aktueller und vorgeschlagener Name bleiben über sichtbare Bezeichnung und Reihenfolge vergleichbar. Die Aktion zur Prüfung ist erst nach Auswahl farblich vorrangig. Vorschau, Konflikt, Fehler und Ergebnis verwenden dieselben Statusrollen wie der Rest der App. |
| Einstellungen | Abschnitte, Eingaben, Speichern, Fehler und „Daten und Wartung“ folgen denselben Regeln. Die drei Darstellungsoptionen zeigen Auswahl und Tastaturfokus auch bei langen Beschreibungen. |
| Hilfe, Import, Aktivitäten und weitere Dialoge | Gemeinsame Flächen, Titel, Fußzeilen und Bedienelemente. Hilfe behält Spotlight und die interaktive Reiseauswahl. Import und Bestätigungen verwenden einen gemeinsamen Dialoghintergrund. Aktivitäten und Tooltips bleiben kontextbezogene, ungedimmte Ebenen. Updates, Wiederherstellung und Dialoge zur Bestätigung in beiden Themes prüfen. |

## Zuordnung der vorhandenen Farbwerte

Die Zuordnung erfolgt nach der Verwendung einer Farbe. Beispielsweise vermittelt der Cyanwert in einer Flächenfüllung etwas anderes als derselbe Wert bei Fokus oder in einer Personenkategorie. In jedem Arbeitsbereich nennt die Änderung die überprüften Altwerte und ihre neue Rolle.

| Vorhandene Werte | Zuordnung im Redesign |
| --- | --- |
| `--bg`, `--surface-1`, `--panel-solid` | Arbeitsfläche, deckende Kartenfläche und Eingabefläche. |
| `--surface-2/3`, `--surface-raise`, `--wash-*`, `--card-grad-*` | Neutrale Gruppenebene, schwebende Ebene oder Zustandsfläche für Zeigerkontakt und Betätigung. Transparente Farben im jeweiligen Hintergrund prüfen. |
| `--text`, `--text-strong`, `--text-muted`, `--text-faint` | Primärer und sekundärer Text. Eine eigene Stufe für ergänzende Metadaten erst nach Prüfung der tatsächlichen Lesbarkeit. |
| `--border`, `--border-strong`, `--border-solid` | Dekorative Trennlinie oder erkennbarer Umriss eines Bedienelements. |
| `--neon-*`, `--accent*`, `--on-accent`, `--shadow-selected` | Aufgabenaktion, Auswahl oder Fokus je nach Verwendung. Die sichtbare Textmarkierung erhält ein geprüftes Farbpaar aus Text und Fläche. |
| `--focus-ring`, `--focus-color`, Schlagschatten | Zweifarbiger Fokus beziehungsweise Schatten für die tatsächliche Ebene. Die Fokusmarkierung folgt der Systemdarstellung bei erzwungenen Farben. |
| `--positive`, `--warning*`, `--danger*` und feste Cyan-, Rot- oder Amberwerte in UI-Styles | Beschriftete Statusrollen oder explizite Rollen für Aktion und Auswahl. Destruktive Bestätigungen erhalten eine eigene Variante. |
| `--series-*`, `--identity-neutral`, feste Karten-, Medien- und Druckfarben | Wiedererkennbare Kategorien und dokumentierte Werte für Fotos, Karten und Druck. Für jeden Sonderfall sind Oberfläche, Zweck und Prüfszenario angegeben. |

## Umsetzung in Etappen

Vor der nächsten Implementierung prüft ein unabhängiger Agent den gesamten Plan gegen Anwendung und Quellcode. Bewertet werden Nutzen, Vollständigkeit der Nutzerabläufe, Datenintegrität, technische Abhängigkeiten und prüfbare Abnahmekriterien. Die Befunde und ihre Auflösung werden in diesem Dokument festgehalten. Danach werden Funktion und Gestaltung gemeinsam je Arbeitsbereich umgesetzt.

1. **Farbvertrag und Pilot.** Einen gemeinsamen Katalog für Hintergrund, Oberfläche, Text, Rahmen, Aktion, Auswahl, Fokus und Status festlegen. Jede Rolle hat einen Wert je Palette. Explizites Hell und System/Hell beziehen dieselben Werte. Die vorhandene Einstellung mit Startwert aus dem Cache, gespeicherter Präferenz und Systemwechsel weiterverwenden. Im Pilot Navigation, Bilder mit gewähltem Filter, ein Eingabefeld und einen Dialog in beiden Themes direkt mit dem Ist-Stand vergleichen. Prüfen, ob die nächste Aktion, die aktuelle Auswahl und der Tastaturfokus auf Anhieb auseinanderzuhalten sind. [Theme-Steuerung](../../frontend/src/utils/theme.ts) · [Theme-Persistenz](../../frontend/src/theme/ThemeContext.tsx)
2. **Gemeinsame Komponenten zuerst.** Schaltflächen, Felder, Filter, Tabs, Status, Karten, Dialoge und Fokus zuerst in den bestehenden gemeinsamen Styles verwenden. Alte Variablen über vorübergehende Zuordnungen anbinden. Vor dem Löschen nach aktiven Verwendungen suchen. Je Etappe CSS, Inline-Styles, SVG-Füllungen und Canvas-Farben im betroffenen Bereich auf unzugeordnete Festwerte durchsuchen. Dokumentierte Werte für Medien, Kartografie und Export werden beim Vergleich mitgeprüft. [Gemeinsame Styles](../../frontend/src/styles/global.css) · [Arbeitsbereiche](../../frontend/src/styles/workflow.css)
3. **Bilder und Personen.** Suche, Einstieg in offene Prüfungen und Fortsetzen der Rundtour umsetzen. Neue Bedienelemente in beiden Themes entwickeln und gemeinsam mit Auswahl, Fehlern und Tastaturabläufen abnehmen.
4. **Kontext und Import.** Rückwege in Galerie, Gesichtsprüfung und Karten-Album ergänzen und mit Schmalansicht testen. Importdialog und Aktivitäten einschließlich Formatzusammenfassung und Prüfung veröffentlichter Formate angleichen. Fotobuch und Dateinamen in derselben Gestaltung abnehmen. [Kartendarstellung](../../frontend/src/components/map/map.css) · [Druck und Export](../../frontend/src/components/map/MapAlbumArtwork.ts)
5. **Wartung und Abschluss.** Sicherungsstatus und geschützte Bereinigungsvorschau ergänzen. Dieselbe öffentliche Beispielbibliothek in beiden Themes verwenden. Projektprüfungen und Browser-Suite ausführen und neue Aufnahmen vor der Übernahme nach `develop` zeigen. Betroffene README-Screenshots und Darstellungsvorschau anhand des freigegebenen Stands prüfen. Die native Desktop-Abnahme auf Windows und Ubuntu umfasst Start und Systemwechsel.

## Abnahme vor dem Merge

- Alle Arbeitsbereiche und Überlagerungen in Hell und Dunkel bei breitem und schmalem Fenster prüfen. Für kompakte Desktopfenster 390 px Breite und für vergrößerte Schrift 200 % prüfen. Ein zusätzlicher Test bei 320 px deckt enge geteilte Fenster ab.
- Hell, Dunkel und System testen. Gegen die jeweils andere Systemeinstellung prüfen, zwischen Systemfarben wechseln und neu starten. Das gespeicherte Theme und das Verhalten bei einem Bibliothekswechsel prüfen. Native Eingabefelder, Scrollleisten, erzwungene Systemfarben und reduzierte Bewegung mitprüfen.
- Für normalen Text mindestens 4,5:1, für großen Text mindestens 3:1 und für benötigte grafische Komponenten oder Zustandsmerkmale mindestens 3:1 nach WCAG 2.2 prüfen. Die beiden Fokus-Farbpaare als Projektziel ebenfalls mit mindestens 3:1 messen. Fokus auf Hauptaktion, Auswahl und in einem Dialog bei 200 % sowie bei erzwungenen Farben prüfen. Gesichter, Kartenmarker und Fotogalerie an hellen, dunklen und unruhigen Motiven abnehmen. [WCAG 2.2](https://www.w3.org/TR/WCAG22/)
- Je eine vollständige Aufgabe mit Tastatur und Maus durchführen. Fotos filtern, Gesichter prüfen, eine Reise auswählen, das Fotobuch öffnen, Dateinamen prüfen und eine Sicherung öffnen. Hilfe und Aktivitäten in den gleichen Abläufen öffnen. Die gleiche Fotobuchdatei mit identischem Entwurf in Hell und Dunkel vergleichen.
- Für jeden Bereich zwei aktuelle Bildschirmaufnahmen mit identischen Daten im Vergleich prüfen. Eine Etappe ist abnahmebereit, wenn Interaktion, Auswahl, Fokus und Status dieselben Farbrollen verwenden und begründete Sonderfälle in der Rollenübersicht vermerkt sind.

## Ergebnis des Peer-Reviews

Der Farbentwurf wurde separat auf Schriftgröße, Zuordnung alter Farbwerte und Fokuskontrast geprüft. Anschließend hat ein unabhängiger Agent den vollständigen Funktions- und Farbplan vor der Implementierung gegen den Quellcode geprüft. Die folgenden Änderungen sind aus diesem Review verbindlich in die Umsetzung eingeflossen.

- **Suche.** Der Suchbegriff gehört zur Identität einer Abfrage und ihrer vorgeladenen Seiten. Nach schneller Eingabe darf keine überholte Antwort angezeigt werden. Ordnerfilter und Suchbegriff müssen auf denselben Speicherort passen. Bei Duplikaten wird dieser Speicherort angezeigt. Windows-Pfade aus der Oberfläche, absolute Linux-Pfade und Groß- und Kleinschreibung mit Umlauten werden getestet.
- **Prüfung und Rückweg.** Die automatische Wahl gilt für den allgemeinen Einstieg. Fehler beim Laden bleiben von einem bekannten Nullwert unterscheidbar. Tourfortschritt wird begrenzt und mit der Version der Abfolge gespeichert. Eine alte, bereits ausgeblendete Einladung öffnet sich durch das Update nicht erneut. Ein Rückziel gilt für den konkreten Ursprung in derselben Bibliothek. Der Ansichtsverlauf wird bei passendem Verlaufseintrag genutzt. Ein direkt geöffnetes Ziel erhält einen nachvollziehbaren allgemeinen Rückweg.
- **Import und Sicherung.** Ganze Wiederholungen ersetzen die Zusammenfassung des Durchlaufs, selektive Wiederholungen beschreiben ihren eigenen Scanbereich. Alte Importe mit unbekanntem Ergebnis zeigen keine Nullwerte. Unvollständige Scans werden von abgeschlossenen Ergebnissen unterschieden. Der Sicherungszeitpunkt zeigt den zuletzt auf diesem Gerät erstellten Sicherungsexport. Eine vor der Wiederherstellung angelegte Kopie wird separat geführt. WebP kann lokal dekodiert werden, benötigt aber eigene Abnahme für den gesamten Importpfad. HEIC benötigt einen zusätzlichen Decoder und Paketprüfungen. Beide bleiben bis dahin in der Formatzusammenfassung sichtbar.
- **Bereinigung.** Der Server verlangt die konkrete Vorschau und bindet sie an Bibliothek, Kandidaten und betroffene Zuordnungen. Er bestätigt sie nur nach erneuter Prüfung und verwendet die bestehenden Regeln zum Schutz von Laufwerken und laufenden Umbenennungen. Seitdem neu fehlende Dateien werden nicht miterfasst. Veränderte Auswirkungen führen zu einer neuen Vorschau. Die Abnahme enthält Wiederherstellung, Wiedereinbinden eines Laufwerks, verschobene Dateien und verbleibende alternative Speicherorte.
- **Theme und Übergabe.** Hell und Dunkel sollen auch in den unterstützten Desktop-Webviews dieselben Farbwerte haben. Gemeinsame Regeln für Fokus und Zustände werden auf Formularen, Fotos und Karten geprüft. Die nativen Hosts werden getestet, soweit die Umgebung sie bereitstellt. Der geprüfte Arbeitsstand kommt per Pull Request nach `develop`. Screenshots werden vor dem Merge gezeigt. CI und der tatsächliche Merge werden geprüft.
