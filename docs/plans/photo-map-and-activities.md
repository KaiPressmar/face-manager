# Fotokarte, Reiseauswahl und Aktivitäten

## Fester Umfang für 0.17.0

Der Release bündelt kombinierte Zeit-, Gebiet- und Albumfilter, Fotoorte aus der Bibliothek, Stadtzoom und eine Offline-Satellitenansicht. Bearbeitbare Reisevorschläge unterstützen die Auswahl einzelner Tage sowie An- und Rückreise. Fotoalben und Reisealben lassen sich aus Bildern, Galerie und Karte befüllen. Der Fotobuchexport bietet eigene Farben, Maße, Rahmen, Layouts und speicherbare Entwürfe. Verkehrsmittel bleiben bestätigbare Hinweise.

Die Aufgabenübersicht zeigt Metadatenprüfung, Pfadprüfung und Update-Downloads neben Import, Gruppierung, Vorschauen und gemeinsamen Ordnern. Der Hardwarestatus erklärt die GPU-Prüfung und Rückfälle und bietet einen freiwilligen Test. Die Einführung verbindet diese Funktionen in deutscher Alltagssprache. Die Abnahme umfasst unabhängige Reviews, bestehende App-Abläufe, eine SQLite-Bibliothek mit 400 Fotos und neun Reisen, Tastatur und schmale Ansichten sowie die Windows- und Ubuntu-Paketprüfungen.

Die README erklärt Installation, erste Schritte und alle Funktionsbereiche kurz auf Deutsch. Ein bebilderter Rundgang zeigt tatsächliche Ansichten der App mit Beispieldaten. Zur Freigabe prüfen wir die Bildbeschreibungen und Links sowie die sichtbaren Beschriftungen in App und README. [README](../../README.md)

## Verständliche Hilfe

In der Kopfzeile bleibt „Hilfe“ auf allen Seiten an derselben Stelle. Eine einmalige Einladung fragt, ob die ersten Schritte gezeigt werden sollen. „Später“ schließt die Einladung. Der Dialog öffnet sich erst auf Wunsch und lässt sich jederzeit wieder aufrufen. Beim Einstieg über „Hilfe“ erscheint das passende Thema der aktuellen Seite. Die anderen Themen bleiben erreichbar.

Jede Anleitung nennt einen Schritt pro Satz und verwendet die Beschriftung der Schaltflächen. Die Schritte lassen sich vor- und zurückblättern. Die App wechselt nur auf ausdrücklichen Wunsch in einen anderen Bereich. Text, Kontrast, Tastaturfokus und große Schaltflächen helfen bei eingeschränktem Sehvermögen, langsamem Lesen und unsicherer Bedienung. Wir prüfen die Einführung auf schmalen Geräten, mit vergrößerter Schrift und per Tastatur. Versionshinweise bleiben eine eigene Ansicht. [W3C zu älteren Nutzern](https://www.w3.org/WAI/older-users/developing/) · [W3C zu klaren Anleitungen](https://www.w3.org/WAI/WCAG2/supplemental/patterns/o4p07-step-instructions/) · [W3C zu konsistenter Hilfe](https://www.w3.org/WAI/WCAG22/Understanding/consistent-help.html)

## Einheitliche Bedienung in der gesamten Anwendung

Die Anwendung verwendet drei vertraute Werkzeuge. **Filter** bestimmen, was sichtbar ist. **Auswahl** bezeichnet die Fotos, die bei einer Aktion berücksichtigt werden. **Alben** merken eine Auswahl dauerhaft. In „Bilder“ und „Karte“ zeigen dieselben abwählbaren Chips die aktiven Filter. Ein Wechsel zwischen beiden Ansichten erhält die Auswahl. Zurück, Tastaturfokus, leere Trefferlisten und der Umgang mit inzwischen gelöschten Fotos folgen demselben Verhalten.

| Bereich                              | Vorhandener Einstieg                               | Geplante Integration                                                                                                                                                                                                                                       |
| ------------------------------------ | -------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Bilder, Ordner und Vollbild          | Bilderliste, Galerie und „In Bilder öffnen“        | Eine gemeinsame Fotoauswahl mit Anzahl und „Zum Album hinzufügen“. Album, Person, Ordner, Zeitraum und Gebiet lassen sich kombinieren. Die Oberfläche unterscheidet die sichtbare Seite und alle Treffer.                                                  |
| Karte und Reiseverlauf               | Standortmarker, gezeichnete Bereiche und Stopps    | Derselbe Fotofilter und dieselbe Galerie. „Auswahl öffnen“, „Zum Album hinzufügen“ und „Bild exportieren“ verwenden den angezeigten Umfang.                                                                                                                |
| Personen und Gesichter prüfen        | Person, Gesichtsauswahl und Vorschlagsprüfung      | Aus einer Person heraus Fotos öffnen und sammeln. Bei Änderungen an Gesichtern bleiben die betroffenen Gesichter und Bilder sichtbar. Ein Album kann den Suchraum begrenzen.                                                                               |
| Dateinamen                           | Vorschau und Prüfung von Änderungen                | Bei Bedarf auf ein Album einschränken. Die Vorschau zeigt die betroffenen Dateien und liefert die Grundlage für die anschließende Bestätigung.                                                                                                             |
| Gemeinsame Ordner                    | Ordnerstatus und Konfliktprüfung                   | Gemeinsame Statusdarstellung in Aktivitäten. Die Detailansicht behandelt Konflikte und Freigaben. Die Albumfreigabe erfolgt ausdrücklich.                                                                                                                  |
| Einstellungen, Sicherung und Updates | Einstellungen für Erkennung, Darstellung und Daten | Globale Vorgaben wie GPU-Modus oder Exportformat hier verwalten. Entwürfe behalten ihre abweichenden Einstellungen. Sicherung, Wiederherstellung und Updates behalten ihr direktes Feedback und können ihren Fortschritt zusätzlich in Aktivitäten melden. |

Technisch beginnt die Wiederverwendung bei der vorhandenen Fotoabfrage und dem Transfer „Karte → Bilder“. `navigation.ts` trägt eine konkrete Auswahl im lokalen Navigationszustand. Nach Bibliothekswechsel oder Wiederherstellung werden alte Auswahlen verworfen. Die Fotoabfrage wird um Album und Reisetag ergänzt und serverseitig einheitlich ausgewertet. Bereichsgrenzen, Datumsgrenzen und feste Foto-IDs werden gemeinsam validiert. „Alle Treffer“ umfasst ungeladene Seiten und berücksichtigt abgewählte Fotos. Seitenübergreifende Aktionen nutzen denselben Umfang wie ihre Vorschau. Albumzugehörigkeit referenziert stabile Foto-IDs. Gesicht und Dateifundort behalten eigene IDs.

Die Oberfläche verwendet `LibraryFilterBar` und `FolderFilterModal` für Filter und `FullscreenImageGallery` sowie `useModalFocus` für Bilder und Dialoge. Aus Anwendungsdaten entstehen Vorschläge für Orte, Tage, Titel und Verkehrsmittel. Neue Vorschläge lassen sich prüfen und übernehmen. Bereits gewählte Werte bleiben erhalten. Ändernde Aktionen zeigen vorab ihren Umfang. Dazu testen wir die Wege vom Import zu Karte, Album und Fotobuch sowie **Karte → Bild → Person → zurück**. Weitere Prüffälle sind geänderte Pfade, mehrere Fundorte eines Originals, teils fehlgeschlagene Sammelaktionen und eine Wiederherstellung bei geöffneter Auswahl.

## Abnahme und Leistung

- Die normale Bibliothek und die eigene Testbibliothek mit 400 Fotos decken Import, Vorschau, Personenprüfung, Dateinamen, Aktivitäten und Wiederherstellung sowie Stadtwege und wiederkehrende Reiseziele ab. Die Testbibliothek enthält neun Reisen. In ihr vergleichen wir eine Urlaubsübersicht, einen Tag, einen festen Kartenausschnitt und dieselben Fotos im Album.
- Filter und Kartenwechsel müssen abgebrochene oder verspätete Anfragen verwerfen. Fotolisten und Ortsvorschläge bleiben seitenweise abrufbar. Satellitenbilder und Ortsdaten werden lokal und bei Bedarf geladen. Der Export speichert Einstellungen und baut eine druckfertige Seite, wenn sie gebraucht wird.
- Vorschläge für Reisen und Verkehrsmittel zeigen, welche Aufnahmen und Zeiten sie stützen. Mehrdeutige oder fehlende Angaben führen zu weniger Vorschlägen. Die Tests prüfen dabei jeweils auch einen Fall, in dem ein Vorschlag unterbleiben muss.
- Rechenleistung prüfen wir je nach Gerät getrennt. Eine Probe mit denselben Modellen und Fotos vergleicht Kaltstart und Ergebnis vor und nach einer Änderung. Der Windows-Installer muss außerdem die Upgrade- und Sicherungsprüfungen bestehen. Für Rückschlüsse auf NVIDIA ist ein Geräte-Test erforderlich.

## Auswahl aus der Fotobibliothek

Die Karte soll Zeitraum und Gebiet gemeinsam anwenden. Ein Gebiet bleibt beim Zoomen und Verschieben erhalten. Der Nutzer sieht es als Filter und kann es einzeln entfernen. Ortsvorschläge sollen aus vorhandenen Fotostandorten entstehen. Die Liste zeigt Ort, Anzahl der Fotos und vorhandene Aufnahmetage. Wegpunkte ohne eindeutigen Ortsnamen erscheinen als Kartenbereiche. Gleichnamige Orte lassen sich anhand von Land oder Region unterscheiden.

Auf der Karte soll dieselbe Auswahl über einen gespeicherten Ort, den sichtbaren Ausschnitt oder ein gezeichnetes Rechteck möglich sein. Mehrere Gebiete können später als Vereinigung gewählt werden. Der Zeitraum schränkt diese Vereinigung weiter ein. Ein bekannter Stopp außerhalb der Auswahl unterbricht eine Verbindung. Das gilt auch für Wege über die Datumsgrenze.

## Bearbeitbare Reisevorschläge

1. Ein optional festgelegter Heimatumkreis dient als Bezugspunkt. Ohne ihn beginnen Vorschläge bei zeitlich zusammenhängenden, räumlich konzentrierten Fototagen. Fotos ohne verlässliche Zeit liefern keine Hinweise auf die Reihenfolge.
2. Für einen ersten Prototyp gruppieren wir aufeinanderfolgende Tage mit räumlich zusammenhängenden Stopps. Ein Aufenthalt mit mindestens zwei Aufnahmetagen außerhalb eines Heimatumkreises von beispielsweise 40 km ist ein prüfbarer Ausgangspunkt. Beobachtete Rückkehr, eine längere Aufnahmepause oder ein klarer Ortswechsel geben Hinweise auf das Ende. Die Schwellenwerte werden an unterschiedlichen Testreisen überprüft.
3. Der Vorschlag zeigt Zeitraum, Orte, Anzahl der Fotos und unsichere Übergänge. Der Nutzer kann Tage und Stopps ändern sowie An- und Rückreise getrennt einblenden. Ein Wochenendurlaub, zwei Besuche der gleichen Stadt und eine einzelne Tagestour brauchen eigene Testfälle.
4. Der Export übernimmt den gewählten Reiseausschnitt. Für lange Transfers eignen sich eine Übersichtskarte und separate Tagesblätter. Die lokale Karte wird aus den Stopps des jeweiligen Tages gerahmt. Stadtstopps bleiben dadurch auch bei einer mehrere hundert Kilometer langen Anreise sichtbar.

## Fotoalben und Reisealben

Ein Album ist eine benannte Auswahl von Fotos in **Bilder**. Aus der Bilderliste, der Vollbildgalerie und der Kartenauswahl lassen sich markierte Fotos einem bestehenden Album hinzufügen oder in einem neuen Album sammeln. Ein Foto kann in mehreren Alben erscheinen. Aus einem Album entfernen und aus der Bibliothek löschen bleiben getrennte Aktionen. Titel, Titelbild und Sortierung gehören zum Album.

Der Albumfilter in **Bilder** lässt sich mit Person, Zeitraum und Standort kombinieren. Derselbe Filter kann in **Karte** nur die Standorte dieses Albums zeigen. Aus einer Reise lässt sich ein Reisealbum mit fester Fotoauswahl anlegen. Es speichert die ausgewählten Reisetage, bearbeitete Stopps und die Entscheidungen zur An- und Rückreise, damit sich eine Fotobuchseite später wieder öffnen lässt. Neu importierte Fotos können dem Album gezielt hinzugefügt werden. Ein optionaler gespeicherter Suchfilter, der neue Treffer automatisch aufnimmt, ist ein eigener späterer Schritt.

Als erster Schnitt eignen sich manuelle Alben mit Hinzufügen, Entfernen und Filterung. Danach folgen Reisealben und gespeicherte Fotobuchentwürfe. Die Abnahme prüft überlappende Albumzugehörigkeit, umbenannte oder verschobene Originale, Filterkombinationen und die Wiederherstellung aus einer Sicherung. Für gemeinsam genutzte Bibliotheken bleibt die Freigabe von Alben eine eigene Entscheidung.

## Kartenebenen

Die Offline-Satellitenübersicht verwendet einen lokal gebündelten NASA-Blue-Marble-Datensatz und zeigt die Quelle auch im Fotobuch. Die Quelle hat weltweit 500 Meter pro Pixel. Das Heranzoomen an die Fotostopps funktioniert bis ins Stadtviertel. Für sichtbare Straßen oder hochauflösende Dachdetails brauchen wir regionales Bildmaterial oder eine zusätzliche Straßenebene. Sentinel-2 ist eine mögliche Datenquelle für regionale Rasterpakete. Vor der Auswahl prüfen wir Rechte, Quellenangabe, Größe, Zoomstufen und Drucknutzung. [NASA Blue Marble](https://science.nasa.gov/earth/earth-observatory/blue-marble-next-generation/) · [NASA-Nutzungshinweise](https://www.nasa.gov/nasa-brand-center/images-and-media/) · [Copernicus-Nutzungsbedingungen](https://dataspace.copernicus.eu/terms-and-conditions)

Eine optionale Online-Ebene braucht eine bewusste Aktivierung, da der Anbieter aus Kachelanfragen den betrachteten Bereich ableiten kann. Fotos und die Stoppliste bleiben lokal. Die Exportvorschau übernimmt die Quellenangabe der gewählten Ebene. Google Maps Tiles hat Beschränkungen für Offline-Nutzung und die Ausfuhr von Karteninhalten. Für Fotobücher planen wir mit Bildmaterial, dessen Lizenz den konkreten Export erlaubt. [Google Maps Tile API Policies](https://developers.google.com/maps/documentation/tile/policies) · [EOxCloudless-Lizenzen](https://cloudless.eox.at/documentation/license)

## Hinweise auf Verkehrsmittel

Wir verwenden ausschließlich verbundene Etappen mit verlässlicher Zeit. Die Differenz zwischen dem letzten Foto am Start und dem ersten Foto am Ziel liefert zusammen mit der Luftlinie eine Untergrenze für die Durchschnittsgeschwindigkeit. Ein kurzer Fußweg oder eine sehr schnelle, lange Strecke kann einen Vorschlag liefern. Bei typischen Überlandgeschwindigkeiten bleibt die Wahl zwischen Auto und Zug offen. Ein Symbol erscheint im Fotobuch nach einer Auswahl durch den Nutzer.

Die Tests enthalten einen Stadtspaziergang in Wien, eine plausible Flugzeit Berlin–Paris, eine mögliche Autofahrt oder Zugfahrt Berlin–München, einen Sprung über die Datumsgrenze sowie fehlende, widersprüchliche und zu weit auseinanderliegende Aufnahmezeiten. Weitere Hinweise wie Flughafennähe kommen erst nach Tests mit Reisen in unterschiedlichen Regionen hinzu.

## Fehlende und widersprüchliche Fotodaten

Ein einzelnes Foto ohne Standort kann zu einem bestehenden Stopp passen. Dafür muss es nach verlässlicher Aufnahmezeit zwischen zwei belegten Fotos desselben Stopps liegen. Jedes der beiden Fotos darf höchstens 15 Minuten vom fraglichen Foto entfernt sein. Ihre belegten Aufnahmeorte liegen höchstens 100 Meter auseinander. Die Anzeige erklärt die Zuordnung. Der Nutzer kann solche Fotos ausblenden. Originaldatei, gespeicherte Koordinaten und Routenlinien bleiben unverändert. Mehrere Fotos ohne Koordinaten hintereinander, gleiche oder widersprüchliche Zeiten, Abstecher aus dem Gebiet und Belege außerhalb des Albums führen zu keiner Zuordnung.

Bei der Sortierung gilt weiterhin der örtliche Aufnahmetag für den Datumsfilter. Für eine verlässliche Reihenfolge nutzen wir eine eindeutig zuordenbare Zeitzone oder die GPS-Zeit. Das Erstellungsdatum einer Kopie und der Zeitpunkt eines Scans können Jahre nach der Aufnahme liegen. Eine fehlende Aufnahmezeit bleibt daher sichtbar. Auch bei vorübergehend fehlenden Originalen bleibt die lokale Vorschau zugänglich, wenn sie vorhanden ist. [Adobe über Aufnahmezeiten, Zeitzonen und Scans](https://helpx.adobe.com/lightroom-classic/desktop/organize-photos-in-lightroom-classic/metadata-basics-actions.html) · [Google Fotos über geschätzte Orte](https://support.google.com/photos/answer/6153599)

### Personen als zusätzlicher Prüfhinweis

Face Manager lädt das Modell zur Gesichtserkennung und das Modell zum Vergleichen von Gesichtern. Die Gesichtsdatenbank enthält keine Altersschätzungen. Das separat verfügbare Altersmodell aus dem Paket würde beim zeitlichen Einordnen nur eine Altersspanne liefern. NIST bewertet die Abweichungen solcher Modelle in Jahren und untersucht Abhängigkeiten von Bildern und Personengruppen. Eine Altersschätzung liefert damit weder einen Aufnahmetag noch einen Ort. In 0.17.0 werden für diesen Zweck keine Alterswerte berechnet oder gespeichert. [InsightFace-Modellübersicht](https://github.com/deepinsight/insightface/blob/master/python-package/docs/model_zoo.md) · [NIST-Studie zur Altersschätzung](https://www.nist.gov/publications/face-analysis-technology-evaluation-age-estimation-and-verification)

Für eine später freiwillig aufrufbare Prüfung eignet sich eher der Vergleich mit sicher datierten Fotos und bereits bestätigten Personen. Eine bestätigte Person kann die Vergleichsfotos eingrenzen, nachdem andere Hinweise wie Ordner, Datum und belegter Ort widersprechen. Die Oberfläche sollte die Vergleichsfotos und den Unterschied zeigen. Wiederholte Familienfeiern, gleich aussehende Personen, gescannte Bilder, unsichere Zuordnungen und unterschiedliche Zeitzonen sind Testfälle. Der Nutzer entscheidet über jede Berichtigung. Der erste Prototyp misst, wie oft brauchbare Hinweise gefunden werden und wie viele Fotos fälschlich als widersprüchlich erscheinen.

## Fehlende Gesichter markieren

Im geöffneten Foto startet **Gesicht markieren** einen eigenen Bearbeitungsmodus. Ein Rahmen lässt sich mit Maus oder Finger aufziehen, per Tastatur platzieren und in Lage und Größe ändern. Zum Benennen verwenden wir dieselbe Personensuche wie bei erkannten Gesichtern. Abbrechen führt zur Bildansicht zurück. Die Galerie zeigt die gespeicherte Markierung direkt im Foto.

**Vorschläge anzeigen** sucht auf Wunsch auf diesem einen Bild nach weiteren möglichen Gesichtern. Ein Vorschlag setzt beim Anklicken einen bearbeitbaren Rahmen. Gespeichert wird erst mit der bestätigten Namenszuordnung. Die Suche nutzt schwächere Bildhinweise, hält Abstand zu vorhandenen Markierungen und lässt auch eine vollständig manuelle Auswahl zu. Beim normalen Import gelten die bisherigen Erkennungskriterien.

Der Editor bindet die angezeigte Vorschau an das registrierte Foto. Er meldet eine ausgetauschte Datei, bevor er einen Namen am falschen Bild speichern kann. Der Review priorisiert gedrehte und gespiegelte Fotos, abgeschnittene Gesichter am Rand, mehrere nahe Gesichter, erneuten Import, alte Bibliotheken und den Erhalt der Zuordnung bei Sicherung und Wiederherstellung. Der Geräteabgleich kann die Entscheidung einem bereits vorhandenen, eindeutig passenden Rahmen zuordnen. Bei einem offenen Abgleich ohne passenden Rahmen lässt sich das Gesicht am zweiten Gerät manuell ergänzen.

## Aktivitäten

Die Kopfzeile bietet einen festen Einstieg per Klick. Import, Gruppierung und Bildvorschauen behalten ihre Aktionen. Der Standort- und Zeitabgleich meldet geprüfte Fotos, nicht erreichbare Dateien und den Abschluss. Detailansichten können weiterhin kurz zeigen, warum ihre Daten noch unvollständig sind.

Pfadprüfung und laufende Update-Downloads nutzen dieselbe Ansicht. Gemeinsame Ordner melden Zustand und Konflikte. Sobald der Abgleich verlässliche Teilfortschritte liefert, können diese dazukommen. Filter für laufende, wartende und abgeschlossene Aufgaben sind bei ausreichender Anzahl sinnvoll. Aktionen bleiben beim zuständigen Auftrag. Diagnostik, Cache-Bereinigung und Timer erscheinen nur, wenn ein Nutzer eingreifen kann. Beim Wiederverbinden zeigt der Server den aktuellen Stand. Nach einer Wiederherstellung gehören geographische Fortschrittsdaten zur neuen Bibliothek. Für Aufgaben ohne belastbare Schätzung entfällt die Restzeit.

## GPU und Anzeige

Der unabhängige Review bestätigt, dass InsightFace 0.7.3 Modellsitzungen auch für später ausgeschlossene ONNX-Dateien startet. Zuerst sollten wir die Initialisierungszeit messen und prüfen, ob nur Gesichtserkennung und Einbettung mit unverändertem Modell und unveränderter Vorverarbeitung geladen werden können. Die Importmessung soll Dekodieren, Inferenz und Vorschauerstellung getrennt erfassen. Beim ersten Import wird die Zahl der Vorbereitungs-Worker bereits gewählt, bevor der tatsächliche Anbieter feststeht.

Die Anzeige unterscheidet Leerlauf, Modellinitialisierung, aktiv geprüften Anbieter und einen Rückfall mit Grund. Eine manuelle Diagnose braucht eine begrenzte Laufzeit. Bei einem blockierenden nativen Aufruf ist eine Prozessgrenze nötig. Vor einer Freigabe prüfen wir den installierten Windows-Build auf NVIDIA-Hardware einschließlich beider produktiven Modelle, CPU-Ersatzpfad und Upgrade. Für die GPU-Verifikation sollten ausgeführte CUDA-Kernel nachweisbar sein.
