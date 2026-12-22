# Bildsuche anhand einer Vorlage

## Plan und unabhängiger Review

Der Pilot verglich 14 Ausgangsfotos mit 42 Varianten. Bei Ausschnitten fand
MobileNetV2 das richtige Ausgangsfoto in 14 von 14 Fällen auf Rang eins. Der
Bildhash kam auf 6 von 14. Bei Kompression und Aufhellung erreichten beide
14 von 14 pro Veränderung. Der Test eignet sich zur Wahl des ersten Features.
Für automatische Gruppen fehlt eine Auswertung mit echten Serien, schwierigen
Gegenbeispielen und großen Bibliotheken.

Der unabhängige Review vor der Umsetzung prüfte Datenintegrität, Ressourcen,
Qualität und Stellen in der Anwendung. Der umsetzungsreife Plan berücksichtigt
folgende Änderungen.

| Befund                                                                                                  | Entscheidung                                                                                                                                                                                                                            |
| ------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Foto-IDs können nach einer Wiederherstellung wiederverwendet werden.                                    | Der Index verbindet Foto-ID, registrierten Inhalts-Hash und Modellversion. Anfragen und Schreibvorgänge prüfen zusätzlich die Generation der geöffneten Bibliothek.                                                                     |
| Eine freie Importwarteschlange allein reicht als Leerlaufsignal nicht aus.                              | Sichtbare Bild- und Prüfungsanfragen, Import samt Abschlussarbeiten, Clustering, Gesichtsvorschläge, Vorschauen und Speicherortprüfung haben Vorrang. Ein einzelner CPU-Thread verarbeitet jeweils ein Foto.                            |
| Ein eigener Index spart Wiederholungsarbeit und kann wachsen.                                           | Die getrennte, lokale SQLite-Datei speichert kompakte Vektoren für bis zu 50.000 Fotos. Die Suche verwendet vorhandene Einträge auch bei pausierter Analyse. Backups und gemeinsame Bibliotheken bleiben unabhängig von der Indexdatei. |
| Eine defekte oder große Beispieldatei kann Ressourcen belegen.                                          | Die API nimmt statische JPEG-, PNG- und WebP-Bilder mit begrenzter Dateigröße und Auflösung an. Das Beispielbild wird nur für die Anfrage verarbeitet.                                                                                  |
| Der Pilot liefert Ähnlichkeitsränge, aber keine verlässliche Aussage über die Identität einer Aufnahme. | Die Oberfläche zeigt ähnliche Fotos zum Vergleichen und blendet schwächere Treffer zunächst aus. Die Rangfolge löst keine Dateioperationen, automatischen Gruppen oder Änderungen an Personenzuordnungen aus.                           |

## Einstiege und weitere Einsatzmöglichkeiten

| Stelle                    | Nutzeraufgabe                                                                                                                | Umfang                                                                                                                                                                           |
| ------------------------- | ---------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Bilder                    | Mit einem Screenshot, Ausschnitt oder vorhandenen Foto ein gesuchtes Bild wiederfinden.                                      | „Mit Bild suchen“ mit Dateiauswahl sowie Bibliotheksfotos als Vorlage über die Galerie.                                                                                          |
| Galerie und Bilddetails   | Vom geöffneten Foto aus ähnliche Bilder finden und Vorlagen und Treffer nebeneinander ansehen.                               | Gemeinsamer Einstieg für Bibliothek, Karte, Alben und Personenprofile. Treffer lassen sich in „Bilder“ öffnen.                                                                   |
| Album und Personenprofil  | Bei der Suche im aktuellen Album oder bei einer Person bleiben.                                                              | Der Bildvergleich bietet bei entsprechendem Einstieg den passenden Suchbereich. Der Filter wird vor der Rangfolge angewendet.                                                    |
| Daten und Wartung         | Sehen, wie viele Fotos erfasst sind. Analyse bei Bedarf anhalten, fortsetzen, abschalten oder gespeicherte Merkmale löschen. | Kontrollen dort sowie bei der Bildsuche. Die App lädt das Modell erst beim Einschalten.                                                                                          |
| In-App-Hilfe              | Den Einstieg finden und verstehen, wann Ergebnisse verfügbar sind.                                                           | Kontextbezogener Hinweis bei „Mit Bild suchen“. Der Fortschritt steht direkt im Suchdialog.                                                                                      |
| Import und Aktivitäten    | Eine neu importierte Serie oder mögliche Varianten zügig durchsehen.                                                         | Prüfen, ob eine Auswertung pro Import nach der Indexierung hilft. Dafür zunächst Varianten und ähnliche Motive anhand realer Serien trennen.                                     |
| Karte, Alben und Fotobuch | Fehlende Motive entdecken oder eine ähnlich aussehende Alternative für eine Seite finden.                                    | Der Galerieeinstieg ist unmittelbar nutzbar. Ergänzungsvorschläge in Album- und Fotobuch-Editoren anhand echter Zusammenstellungen evaluieren.                                   |
| Gesichtsprüfung           | Verschiedene Aufnahmesituationen zum Sichtvergleich finden.                                                                  | Der Galerieeinstieg bleibt verfügbar. Die Bildähnlichkeit liefert keine Hinweise über die Identität von Personen. Änderungen am Prüfungsablauf erfordern eine eigene Evaluation. |
| Dateinamen und Wartung    | Ersatz bei fehlenden Originalen oder Alternativen vor einer Dateiauswahl sehen.                                              | Ähnliche Fotos können manuell in „Bilder“ geprüft werden. Automatische Wiederverknüpfung oder Bereinigung bleiben an die vorhandene Identitätsprüfung gebunden.                  |

Für eine weitere Phase sind echte Serien, stark zugeschnittene oder bearbeitete
Fotos, ähnliche Motive aus verschiedenen Sammlungen und Bibliotheken am
Speicherlimit entscheidend. Zu messen sind Trefferqualität, Zeit bis zum
ersten brauchbaren Treffer, Importdurchsatz und Verzögerung beim Öffnen von
Fotos und Prüfungsansichten.
