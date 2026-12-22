# Refactoring der Bildverarbeitung

Die Untersuchung prüft, welche Arbeit Face Manager bei Import, Vorschau und
Fotosuche doppelt ausführt. Optimierungen werden anhand derselben Fotoquellen,
Originalpixel, Koordinaten und Suchergebnisse abgenommen. Der unabhängige
Review des Plans bestätigte die Änderungen unter den unten beschriebenen
Bedingungen für Last, Datenkonsistenz und Abfragepläne.

## Ergebnisse der Prüfung

- **Import.** Bei zwölf 4K-Dateien dekodierte der Import jedes Original einmal.
  Gesichtserkennung, Qualitätsprüfung, Fotovorschau und Gesichtsausschnitte
  nutzen den gemeinsamen Puffer. Beim erneuten Import unveränderter Dateien
  waren keine weiteren Dekodierungen nötig.
- **Kalte Vorschauen.** Für eine Fotovorschau und drei Gesichtsausschnitte des
  selben Fotos kann der Quellenpool vier vollständige Verifikationen und
  Dekodierungen ausführen. Beim Vergleich mit sechs 4K-JPEG- und sechs
  PNG-Dateien erzeugte eine gemeinsame Dekodierung dieselben Vorschauen
  bytegenau. Der Prototyp verkürzte die mediane Zeit für alle vier parallelen
  Antworten von 161 auf 121 ms für JPEG und von 413 auf 288 ms für PNG.
- **Gesichter aus Vorschauen.** Die 480-Pixel-Galerievorschau verlor 9 von 105
  zuvor erkannten Zielgesichtern. Bei 15 der 96 wiedererkannten Gesichter lag
  der Abstand zum Originalmerkmal über der Gruppierungsschwelle 0,50. Die
  256-Pixel-Gesichtsausschnitte eignen sich für die Anzeige. Für Gruppierung
  und Fehlerprüfung stehen die gespeicherten ausgerichteten Merkmale bereit.
- **Bildähnlichkeit.** Bei 3.130 Fotos und 242 Suchen lag der erwartete Treffer
  mit Originalmerkmalen in 217 Fällen unter den ersten 24, mit den
  Galerie-JPEGs in 218. Bei 60 Anfragen wechselte das Foto auf Rang eins. Die
  Analyse eines vorhandenen Galerie-JPEGs war bei sechs 4K-JPEGs schneller
  als der direkte Originalpfad (10 gegenüber 50 ms CPU). Die Vorschau erst
  für die Analyse zu erzeugen kostete insgesamt 133 ms.
- **Dateiformat.** Auf 96 Foto-Rastern kostete der aktuelle JPEG-Schreiber im
  Median 1,25 ms fürs Kodieren und 1,01 ms fürs Lesen. JPEG ohne Optimierung
  ergab dieselben dekodierten Pixel, kostete 0,58 und 0,94 ms und vergrößerte
  die mediane Datei von 27,4 auf 28,1 kB. WebP verkleinerte sie auf 16,4 kB
  und brauchte 18,1 ms zum Kodieren und 2,46 ms zum Lesen. PNG lag bei
  212 kB und 67,3 beziehungsweise 5,20 ms. Für den Galerie-Cache bleibt
  kompaktes JPEG der gemessene Kompromiss.

### Arbeitsgröße für Gesichter

Der produktive Detektor rechnet mit einer festen Eingabegröße von 1.024
Pixeln. Die Tabelle ändert die **dekodierte Arbeitskopie**, die dem Detektor
und der Merkmalsberechnung zugrunde liegt. Das sind zwei verschiedene
Stellschrauben. Bei den zehn 4K-JPEGs gab es 50 bekannte Zielgesichter, von
denen der Originalpfad 45 erkannte. Alle Zeiten sind Median-CPU-Zeiten auf
Linux. Die Pfade nutzten Pillow und das produktive Modell.

| Lange Kante | Erkannte Zielgesichter | RGB-Puffer | Dekodierung | Max. Abstand zum Originalmerkmal |
| ----------- | ---------------------: | ---------: | ----------: | -------------------------------: |
| Original    |                     45 |  23,73 MiB |    88,67 ms |                                0 |
| 768 px      |                     42 |   0,95 MiB |    25,27 ms |                            0,843 |
| 1.024 px    |                     45 |   1,69 MiB |    40,42 ms |                            0,626 |
| 1.280 px    |                     44 |   2,64 MiB |    45,57 ms |                            0,474 |
| 1.536 px    |                     45 |   3,80 MiB |    53,39 ms |                            0,371 |
| 1.792 px    |                     44 |   5,17 MiB |    52,27 ms |                            0,275 |
| 1.920 px    |                     45 |   5,93 MiB |    21,07 ms |                            0,186 |
| 2.048 px    |                     45 |   6,75 MiB |   148,29 ms |                            0,167 |
| 2.560 px    |                     45 |  10,55 MiB |   145,56 ms |                            0,081 |
| 3.072 px    |                     45 |  15,19 MiB |   155,31 ms |                            0,029 |

**Geeigneter nächster Kandidat für 4K-JPEGs ist die native Halbdekodierung.**
Bei 3.840 Pixeln führt sie zu 1.920 Pixeln und hat im Test alle zuvor
sichtbaren Gesichter behalten. Mittels JPEG-Dekoder benötigte sie deutlich
weniger Arbeit als die anderen Größen, die vollständig dekodierten oder
zusätzlich skalierten. Bei drei PNG-Pendants brachte 1.920 Pixel zwar einen
kleineren RGB-Puffer und dieselben 13 erkannten Gesichter, aber keine
CPU-Einsparung. Die Merkmalabstände zeigen, dass unveränderte Trefferzahlen
allein für eine Umstellung zu wenig belegen. Für den exakten Pixelvergleich
beim Import werden die Originalpixel außerdem ohnehin benötigt. Die
Freigabe einer Modelleingabe braucht einen weiteren Test mit echten
hochauflösenden Gruppenaufnahmen, kleinen Gesichtern, EXIF und Paarabständen
vor und nach dem Skalieren.

## Erste Umsetzung

1. Kalte registrierte Foto- und Gesichtsvorschauen desselben Fotos werden vor
   dem Quellenpool zusammengeführt. Pro aktiver Dekodierung werden nur
   angeforderte Ausgaben erstellt. Sie nutzen die bestehenden Schreiber. Jeder
   fertige Ausschnitt kann sofort geliefert werden. Generation, aktueller
   Inhalts-Hash und Ausschnitt werden vor der Veröffentlichung geprüft.
   Cache-Treffer gehen direkt über den bestehenden Antwortpfad. Die
   Dateiverifikation und das Fehlerverhalten für alte Datensätze bleiben Teil
   der Abnahme. Ein Abbruch betrifft nur seine Anfrage. Blockierende
   Betriebssystemzugriffe geben ihren begrenzten Worker nach Rückkehr frei.
2. Die eingegrenzte Bildsuche filtert selektive Album- und Personenmengen
   bereits bei der SQLite-Abfrage vor dem Lesen der Vektoren. Ranking und
   Gleichstände bleiben erhalten. Die vollständige Suche behält ihren
   Scanpfad. Abgenommen werden leere, kleine, große und fast vollständige
   Mengen, der Ausschluss des Ausgangsfotos und die Primärschlüsselzugriffe.
3. Die Dateinamensuche verwendet eine gemeinsame materialisierte Trefferbasis
   für Seitenabruf und Gesamtzahl, wenn SQLite diese Syntax unterstützt. Für
   ältere SQLite-Versionen und Abfragen ohne Suchtext bleibt die bestehende
   Abfrage erhalten. Alternative Speicherorte, Unicode, Filter, Sortierung,
   sichtbare Gesichter und Trefferzahlen auf leeren Endseiten werden geprüft.

## Messung der Umsetzung

- Dieselben zwölf 4K-Dateien liefen je zweimal über den bisherigen und den
  neuen Vorschau-Endpunkt. Für jeweils eine Fotovorschau und drei Ausschnitte
  sank die Zahl der Dekodierungen von vier auf eine. Die JPEG-Bytes und ETags
  waren identisch. Bei JPEG sank die mediane Gesamtzeit von 164 auf 154 ms
  und die CPU-Zeit von 297 auf 149 ms. Bei PNG sanken diese Werte von 520 auf
  325 ms und von 943 auf 320 ms. Warme Cache-Treffer benötigten keine
  Dekodierung. Die Messung lief auf Linux mit lokalen Dateien.
- In der Bibliothek mit rund 15.200 Fotos sank die Zeit für die Rangliste
  eines Bereichs mit 250 Kandidaten im Median von 33,5 auf 2,6 ms. Bei 3.000
  Kandidaten sank sie von 54,6 auf 31,7 ms. Ohne Filter blieb sie bei etwa
  144 ms. Ein künstlicher Filter, der sämtliche 15.191 Vektoren einschloss,
  kostete rund 5 ms mehr. Die Ranglisten stimmten in allen Fällen überein.
- Eine Dateinamensuche mit einem Treffer sank im Median von 27,4 auf 14,1 ms.
  Für die breit passende Suche nach `.jpg` sank die Zeit von 26,5 auf
  24,5 ms. Auch leere und tiefe Seiten wurden schneller. Ergebnisse,
  Reihenfolge und Trefferzahlen blieben gleich.

## Weitere Schritte mit eigenen Messungen

| Bereich                                    | Entscheidung                                                                                                                                                                                                                                                                                                                                                        |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Manuelle Gesichtsmarkierung und Vorschläge | Beide verifizieren und dekodieren dieselbe Quelle. Der Prototyp teilt den vorhandenen 1.536-Pixel-Puffer und erzeugt identische Ausgabe und Koordinaten. Bei getrennten Requests einen kurzlebigen Speicherdeckel, Quell- und Bibliotheksversion sowie das Verfahren für den Originalnachweis gemeinsam absichern.                                                  |
| Optionale Bildanalyse                      | Eine Variante mit reduziertem Dekodieren oder vorhandenem Galerie-JPEG braucht eine definierte Vorverarbeitungsversion. Cache-Fehler, Originalgrenzen und unterschiedliche Dateiformate mitprüfen. Kleine Schreibgruppen für den SQLite-Index erst nach einer getrennten Messung des Hintergrundschreibens erwägen.                                                 |
| SQLite und Fotosuche                       | Der Primärschlüsselzugriff für 250 Vektoren lag bei etwa 0,60 ms gegenüber 48,62 ms für alle 15.191. SQLite/WAL und die lokale Trennung des Bildindex sind sinnvoll. Bei weiterem Wachstum Dateinamensuche und Offset mit echten Bibliotheken messen. FTS5, Cursor oder ein anderer Index brauchen Abnahme für Teilstrings, Unicode, Navigation und exakte Treffer. |
| App-Cache                                  | Acht parallele Anfragen nach einem synthetischen kalten Schlüssel führten acht Loader aus. Auf realen Routen Häufigkeit, Kosten und Invalidierungen messen, bevor Cache-Ladevorgänge allgemein zusammengeführt werden.                                                                                                                                              |
| Frameworks und API                         | React/Vite, FastAPI und pywebview beibehalten. Die Galerie rendert bereits fensterweise und Karte, Tour und visuelle Suche werden verzögert geladen. Startzeiten nach SQL, Netzwerk und Rendering aufschlüsseln. API-Funktionen schrittweise in fachliche Router ziehen, sobald ihr Verhalten mit Tests abgesichert ist.                                            |

## Abnahme

Die Vorschauprüfung umfasst parallel nachgefragte Derivate, bytegleiche JPEGs,
Cache-Eviction und 304, Teilfehler, Generation und Inhaltswechsel, den Abbruch
eines Abonnenten sowie weiter verfügbare Worker für andere Fotos. Für SQL
werden Ergebnismengen und Abfragepläne auf derselben Bibliothek verglichen.
Die lokale Prüfung und GitHub CI testen die bestehenden Arbeitsabläufe vor
dem Merge nach `develop`.
