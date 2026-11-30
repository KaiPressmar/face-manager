# Gestaltung und Bedienung in Face Manager 0.22.0

Die häufigsten Aufgaben beginnen mit dem Import, der Prüfung von Gesichtern und dem Wiederfinden eines Fotos. Die Überarbeitung hält diese Wege kurz, macht Fehler und offene Entscheidungen sichtbar und hält Auswahl sowie Fokus beim Navigieren stabil. Die Prüfung umfasst Bildschirmbreiten von 320 bis 1440 Pixeln, Hell und Dunkel, Tastatur und Touch sowie die nativen Abläufe für Start und Export.

## Navigation und visuelle Hierarchie

Auf schmalen Bildschirmen teilen sich Navigation, Verlauf und Aktionen den Platz oberhalb der Arbeitsfläche. Die Kopfleiste gruppiert Import und Aktivitäten links und Hilfe, Hardware und Darstellung rechts. Die Farbauswahl öffnet direkt alle drei verfügbaren Modi. Die gewählte Einstellung gilt sofort und kann nach einem Speicherfehler erneut gespeichert werden. Die Einstellungen bieten auf schmalen Bildschirmen eine kompakte, beim Scrollen erreichbare Bereichsauswahl. [Darstellung](../screenshots/appearance.webp) · [Schmale Einstellungen](../screenshots/settings-compact.webp)

## Bilder, Alben und Personen

In der Fotoliste konkurrieren Auswahlzustand, Filter, Alben und das Öffnen eines Bildes um Aufmerksamkeit. Die Auswahl bleibt mit ihrem Umfang an der Liste sichtbar. Ein geöffneter Bildausschnitt und die Auswahl bleiben auch bei Aktualisierungen erreichbar. Beim langen Scrollen erzeugt die App Karten für den sichtbaren Bereich und dessen Umgebung. Die Bilderliste lädt geänderte Daten bei Bedarf nach. Tastaturbedienung, sichtbare Auswahl, die Rückkehr aus der Vollbildansicht und die Albumzugehörigkeit bleiben bei schmalen Fenstern geprüft. [Fotobibliothek](../screenshots/photo-library.webp)

In der Gesichtsprüfung erschien bei Serverfehlern dieselbe Leermeldung wie nach erledigter Prüfung. Gruppenliste, Details und Archiv melden nun Ladefehler an Ort und Stelle. Die Wiederholung setzt die Prüfung am gewählten Eintrag fort. Nach einer Bibliothekswiederherstellung werden ältere Gruppendetails und ausstehende Anfragen verworfen. Änderungen an ausgewählten Gesichtern prüfen Bibliothek und Zuordnungsstand. Die Abnahme verwendet zwei Bibliotheken mit gleich nummerierten Gruppen und unterschiedlichen Fotos. [Schmale Gesichtsprüfung](../screenshots/people-review-compact.webp)

## Import und Aktivitäten

Lange Ordnernamen und verschachtelte Scrollbereiche erschwerten es, betroffene Pfade und Aktionen zu finden. Das Aktivitätenfenster scrollt als Einheit. Seine Schließen-Schaltfläche bleibt erreichbar. Die Historie ist beim Start verfügbar und zeigt übersprungene Dateien und Ordner mit Grund. Liegt eine vollständige Pfadliste vor, lassen sich die Einträge gezielt erneut prüfen. Importe werden nach einer Unterbrechung fortgesetzt, eine Pause bleibt bestehen und bestätigte Abbrüche werden gespeichert. Aus einer wiederhergestellten Sicherung übernommene offene Importe bleiben in Pause. [Aktivitäten](../screenshots/activities.webp)

## Karte, Reisen und Fotobuch

Bei 390 Pixeln Breite begannen die Karteninhalte weit unten, während der Export im schmalen Fotobuchdialog erst nach Scrollen erreichbar war. Die Kartendetails erscheinen unter der Karte. In der erfassten Ansicht beginnt die Karte dadurch rund 79 Pixel weiter oben. Zwei Finger zoomen um ihren Mittelpunkt, auch bei aktiver Bereichsauswahl. Markertippen, Verschieben und Auswahl bleiben eigene Gesten. Die Beschreibung der Aufnahmedaten bleibt am ausgewählten Reisestopp sichtbar. Exportaktionen sitzen neben der Vorschau. [Schmale Karte](../screenshots/photo-map-compact.webp) · [Fotobuch](../screenshots/photobook.webp)

Die erste detaillierte Zoomstufe verwendet rund 257 kB komprimiertes Kartenmaterial im Produktionsbuild. Vorher wurden dort rund 391 kB geladen. Weitere Gewässer und Ortsnamen werden erst bei Bedarf geladen. Die entwicklungsseitige Transfermessung ist getrennt vom Produktionsbuild. Geprüft wurden Offline-Karte, simulierte Online-Kacheln, mehrere Reisetage, Seitenvorschau und PNG- und ZIP-Ausgabe. [Kartenansicht](../screenshots/photo-map.webp) · [ZIP-Export](../screenshots/photobook-zip.webp)

## Dateinamen und Wartung

Bei der Dateiauswahl saß die Rückmeldung unterhalb der Vorschauaktion. Die Zeilen boten für die Auswahl kleine Kontrollkästchen. Die Auswahl steht jetzt neben der Vorschauaktion und die Zeilen bieten größere Touch-Ziele. Bei einem Fehler lässt sich die Vorschau im Dialog wiederholen. In den Einstellungen werden die Überschriften für Trennzeichen und ihre Beispiele in lesbarer Breite angezeigt. Fehlende Originale lassen sich zählen, bevor eine Bereinigung bestätigt wird. [Dateinamen](../screenshots/filenames.webp) · [Benennungsschema](../screenshots/settings-compact.webp)

Die Sicherungsvorschau zeigt Datei, Datum und Umfang sowie den Weg zum bisherigen Stand. Das Startfenster verwendet auf Desktop deutsche Meldungen und hält den Protokollpfad bei schmaler Breite lesbar. [Wiederherstellung](../screenshots/restore.webp)

## Leistung und Abnahme

Die synthetische Bibliothek umfasst 40.000 Fotoeinträge und 20.000 Gesichtszuordnungen. Der Median für 40 Einträge lag auf dem Testrechner bei 149 ms für die erste Seite, 249 ms ab Position 39.000 und 182 ms mit Personenfilter. Gemessen wurde der Backend-Aufruf mit geleertem Anwendungscache. Im Chromium-Test mit 40.000 gemeldeten Fotos waren rund 2.000 Fotos nachgeladen. Im tiefen Listenbereich waren 22 Karten am Desktop und 24 bei 390 Pixeln im DOM. Die Browserwerte stammen aus Testdaten mit simulierten Seitenantworten.

Die Browserprüfungen kombinieren reguläre Abläufe mit gezielten Fehlern und Bibliothekswechseln. Die Freigabeprüfungen für Windows und Ubuntu bauen die Desktop-Pakete. Zwei SMB-Mounts und der Wechsel zwischen Windows und Ubuntu sind Gegenstand eigener CI-Abläufe.

## Standortverlauf und Reiseerkennung

Der Standortverlauf gruppiert zeitlich benachbarte Fotos um den ersten beobachteten Punkt eines Stopps. Im Reiseüberblick sind es derzeit bis zu 1 km Abstand und bis zu zwei Stunden zwischen Fotos. Für Stadtwege sind es 100 m und 45 Minuten. Reisevorschläge verwenden außerdem Tagesabstände, erkennbare Übergänge und einen freiwillig gesetzten Heimatort. Die Karte zeigt beobachtete Stopps. Die Verbindung zwischen ihnen ist eine Luftlinie.

| Kontrollierter Versuch | Ergebnis und Entscheidung |
| --- | --- |
| Berlin und Wien in 20 Minuten bei eindeutigen Zeitstempeln | Rund 524 km ergaben im Verlauf zuvor eine Verbindung, während die Reiseerkennung den Übergang verwarf. Beide Wege wenden nun die vorhandene Grenze für sehr lange, zu schnelle Übergänge an. Beide Stopps bleiben sichtbar. |
| Fünf ähnliche Pendelfahrten an Werktagen | Der gesetzte Heimatort ließ fünf eigenständige Reisevorschläge zu. Ein lokaler Rhythmus aus Wochentag, Rückkehr und wiederholtem Ziel eignet sich als Signal zum Sortieren oder Zurückstellen solcher Vorschläge. |
| Zweitägiger Ausflug mit Stopps 23 bis 35 km vom Heimatort | Der feste 40-km-Umkreis ließ den Vorschlag aus. Ein engerer Wohnbereich und mehrere beobachtete Tage am Ziel sind Vergleichskandidaten. Sie sollen die tatsächliche Entfernung allein weniger stark gewichten. |
| Zwei Fotos ohne Standort innerhalb eines kurzen Stopps | Ein Prototyp schlug zwei Zuordnungen mit eindeutigen UTC-Zeiten und nahen Fotos davor und danach vor. Bei einer längeren Lücke, widersprüchlichen Zeiten oder weiter auseinanderliegenden Ankern enthielt er sich. |

Der unabhängige Review der GPS-Ergänzung fand einen bestehenden Filterfehler. Ein Album- oder Datumsfilter kann ein widersprechendes Foto ausblenden und dadurch einen scheinbar eindeutigen Zusammenhang erzeugen. Die bestehende Einzelbild-Zuordnung prüft jetzt auch die übrigen geokodierten Fotos im betreffenden UTC-Zeitfenster. Der nächste Vergleich begrenzt längere Lücken auf zwei oder drei Fotos, verlangt einen davor und danach beobachteten Stopp mit höchstens 100 m Abstand und höchstens 15 Minuten Gesamtspanne und kennzeichnet jede vermutete Stoppzuordnung. Die Erweiterung braucht zusätzliche Abnahmefälle und eine ausdrückliche Auswahl für die Übernahme in einen Albumentwurf.

Für eine nächste Auswertung eignet sich eine Reihenfolge aus erklärbaren Ansätzen. Zuerst verbessern zeitliche Nachbarschaft und robuste Stoppzentren die Trennung von Besuchen. Dann werden wiederkehrende Tagesmuster und nachweisbare Übernachtungen als Hinweise für die Rangfolge von Reisevorschlägen gemessen. ST-DBSCAN und PELT sind Vergleichsverfahren für räumlich-zeitliche Stopps und mögliche Reisegrenzen. Die Abnahme braucht getrennte Personen und Fälle für Pendeln, Nahurlaub, Mehrzielreisen, Fotoarme Tage und Zeitzonenwechsel. Gemessen werden richtige Vorschläge, übersehene Reisen, unerwünschte Zusammenführungen, Abweichungen bei Reisebeginn und Reiseende sowie die Zahl der nötigen Korrekturen. [Zheng et al. zu GPS-Stopps und Reiseabfolgen](https://www.microsoft.com/en-us/research/publication/mining-interesting-locations-and-travel-sequences-from-gps-trajectories/) · [Birant und Kut zu ST-DBSCAN](https://www.sciencedirect.com/science/article/pii/S0169023X06000218) · [Killick et al. zu PELT](https://research.lancaster-university.uk/en/publications/optimal-detection-of-changepoints-with-a-linear-computational-cos/)

Für Funktionstests kann der öffentliche Forschungsdatensatz GeoLife auf typische Fotoabstände ausgedünnt werden. Dichte GPS-Daten und Transportannotationen geben einen Anhaltspunkt für Stopps und Übergänge. Ob eine Fahrt ein Urlaub war, braucht eine eigene Prüfung mit bestätigten Beispielen. Ein Straßenmodell wie das Hidden-Markov-Verfahren von Newson und Krumm ist vor allem für aufeinanderfolgende Punkte einer GPS-Aufzeichnung interessant. Gelegentliche Fotos liefern für exakte Straßenverläufe zu wenig Information. [GeoLife](https://www.microsoft.com/en-us/download/details.aspx?id=52367) · [Newson und Krumm](https://www.microsoft.com/en-us/research/wp-content/uploads/2016/12/map-matching-ACM-GIS-camera-ready.pdf)
