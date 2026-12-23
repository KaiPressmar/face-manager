# Aufgabensteuerung und lokale Fotosuche

## GitHub-Issues und geprüfter Umfang

Die offenen Issues wurden vor der Umsetzung und vor dem Abschluss der Folgeetappen geprüft. Der Plan wurde unabhängig geprüft. Bei der bestehenden Bildsuche und der neuen Inhaltssuche sind getrennte Indexdateien, Bibliotheks- und Modellprüfungen, erkennbare Teilergebnisse und ein reversibler Schnellmodus Teil derselben Umsetzung.

| Issue                                                          | Bezug zu diesem Stand                                                                                                                                                                                      |
| -------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [#196](https://github.com/KaiPressmar/face-manager/issues/196) | Die Übergabe an den Installer sperrt neue Änderungen und wartet auf laufende Indexarbeit. Der gemeldete Terminalfehler unter Ubuntu braucht eine Reproduktion mit Terminalausgabe.                         |
| [#197](https://github.com/KaiPressmar/face-manager/issues/197) | Bereits geprüfte Zuordnungsvorschläge sind während der Berechnung weiterer Vorschläge bedienbar. Die Prüfung auf veraltete Vorschläge bleibt beim Annehmen aktiv.                                          |
| [#198](https://github.com/KaiPressmar/face-manager/issues/198) | Der Importhinweis verdeckt das geöffnete Aktivitätenmenü nicht mehr. Die Aktivität selbst bleibt dort sichtbar.                                                                                            |
| [#199](https://github.com/KaiPressmar/face-manager/issues/199) | Der Zustand vor der ersten Hardwareprüfung wird verständlich angezeigt und verweist auf die manuelle Prüfung. Das gemeldete Verhalten des Ubuntu-Installationspakets braucht einen Test auf dem Zielgerät. |
| [#200](https://github.com/KaiPressmar/face-manager/issues/200) | Eigenständige Arbeit an der vollständigen Namensauswahl.                                                                                                                                                   |
| [#201](https://github.com/KaiPressmar/face-manager/issues/201) | Eigenständige Arbeit an prüfbaren, gemeinsam bestätigbaren Vorschlägen je Person.                                                                                                                          |
| [#202](https://github.com/KaiPressmar/face-manager/issues/202) | Eigenständige Prüfung von Tastenkombinationen und Gesten für Kartenzoom und Ansichtsgröße.                                                                                                                 |

## Erster produktiver Schritt

- Ein gemeinsames Budget steuert die Indexierung für MobileNetV2 und SigLIP 2. In der Automatik wird ein Foto gleichzeitig zugelassen. Der befristete Schnellmodus nutzt bis zu vier Inferenzplätze mit je einem ONNX-Thread, abhängig von der verfügbaren CPU-Kapazität. Bedienung und laufende Bibliotheksarbeiten können den Start weiterer Fotos zurückstellen.
- Die Inhaltssuche ist optional und verwendet das geprüfte SigLIP‑2-INT8-Paket. Die Anwendung nimmt das bereitgestellte ZIP lokal entgegen und prüft das Archiv und die einzelnen Modelle. Die Vorschau setzt das separat bereitgestellte Paket voraus. Die Bilder bleiben im lokalen Arbeitsbereich der Anwendung.
- MobileNet behält seine bestehenden Daten. Die Inhaltssuche speichert den Fortschritt pro Foto in einer zweiten Indexdatei. Treffer während des Aufbaus sind mit ihrer Abdeckung gekennzeichnet. Bei einer Wiederherstellung werden Abfragen beider Indizes geordnet abgewickelt.
- Der Schnellmodus gilt für die aktuelle Sitzung. Auf „Beschleunigung beenden“, nach Abschluss, bei einem Restore und beim Beenden der App kehrt das Budget zur Automatik zurück. Ein Geräte-Benchmark mit verschiedenen CPU-, Speicher- und Datenträgerprofilen wird für spätere Anpassungen der Parallelität gebraucht.

## App-weite Steuerung

| Etappe                                             | Umsetzung                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Reaktions- und Schreibzeiten messen                | `GET /api/photo-work/metrics` meldet Stichprobengröße und p95 je Arbeitsart. Für HTTP erfasst die App die Zeit bis zur Antwort, für Fotoquellen zusätzlich Warteschlange und Ausführung. Import und Neugruppierung messen auch das Warten auf die SQLite-Schreibtransaktion und ihren Commit. Die Werte bleiben im Arbeitsspeicher und enthalten keine Dateipfade oder Personen.                                                                                                                                                                        |
| Importe pausieren und kürzere Schreibtransaktionen | Ein pausierter Import gibt am nächsten sicheren Bildzwischenstand seinen Worker frei. Bereits gespeicherte Bilder, Prüfzuordnungen und Warnungen bleiben beim Fortsetzen erhalten. Neugruppierung, Altbestandsreparatur und nachgelagerte Prüfvorschläge berechnen ihren Plan außerhalb der SQLite-Schreibtransaktion. Vor dem Commit prüfen sie die Identität und den Änderungsstand der Bibliothek.                                                                                                                                                   |
| Gemeinsame Ressourcen                              | Die Fotoindizes, Import-Inferenz und Dateivorbereitung, Neugruppierung, Prüfung von Personen- und Gesichtsvorschlägen, Standortdaten, Ordnerinventur, Pfadprüfung, Vorschaubild-Vorbereitung und lokale Mithilfe bei geteilten Importen nutzen das gemeinsame Budget. Es schätzt Speicherbedarf pro Arbeitsschritt und berücksichtigt verfügbare CPU-Plätze, den GPU-Platz und die Anzahl gleichzeitiger Dateizugriffe. Sichtbare Vorschauen behalten ihre eigene begrenzte Warteschlange. Freigabezugriffe behalten die unterbrechbaren Hilfsprozesse. |
| Sicherer Wiederanlauf                              | Vor einem Bibliothekswechsel werden neue Bibliotheksleser gesperrt und laufende Zugriffe bekommen Zeit zum Beenden. Ein dauerhafter Vermerk verweist auf eine separate geprüfte Sicherung. Wenn der Prozess während des Wechsels abbricht, lädt der nächste Start zuerst diesen Stand. Schlägt auch das Zurückspielen fehl, bleiben Vermerk und Sicherung erhalten. Beim Beenden erhalten alle Worker ein Stoppsignal mit gemeinsamer Wartefrist.                                                                                                       |

Die Automatik lässt jeweils eine spekulative Aufgabe laufen und wartet nach interaktiven Bibliothekszugriffen kurz auf Ruhe. Der Schnellmodus gibt bis zu vier Plätze für die Fotoindizes frei, soweit CPU, Speicher und Dateizugriff es erlauben. Laufende Arbeit endet an ihren jeweiligen Prüfpunkten. Die Wartefrist begrenzt das Warten der Anwendung. Ein blockierter nativer Dateizugriff kann länger laufen.

## Lastprüfung

Die Prüfung verwendete 2.400 öffentliche Beispielbilder, echte MobileNetV2- und SigLIP‑2-INT8-Modelle und ergänzte Standortdaten. Vor dem Indexieren und während der Beschleunigung wurden jeweils 20 Vorschaubilder, 20 Kartenansichten und 20 Albumaktionen in drei parallelen Abläufen angefragt. Die Bibliothek befand sich in einem temporären Verzeichnis.

| HTTP-Antwort bis zum Handler-Ergebnis | p95 vor Indexierung | p95 nach Hinzunahme der Messreihe unter Last |
| ------------------------------------- | ------------------: | -------------------------------------------: |
| Vorschaubilder                        |             50,0 ms |                                      70,2 ms |
| Kartenansichten                       |             28,0 ms |                                      28,0 ms |
| Albumaktionen                         |             16,9 ms |                                      24,4 ms |

Beide Indizes erfassten alle 2.400 Fotos in rund 228 Sekunden im Schnellmodus. Während des Indexaufbaus lieferte die Suche nach „Ein Zug“ Teilergebnisse bei 104 erfassten Fotos. Am Ende zeigten die ersten fünf Treffer Züge. Die Angaben stammen aus einem einzelnen Linux-Lauf. Die kombinierte p95-Spalte umfasst pro Arbeitsart beide Messreihen und eignet sich als Vergleichswert für weitere Messungen auf Windows und Ubuntu.

## Datenträger und ältere Bibliotheken

Ein registrierter Bilderordner wird auch dann geprüft, wenn seine automatische Ordnerinventur ausgeschaltet ist. Die Prüfung läuft außerhalb der HTTP-Anfragen und bündelt Warnungen in „Aktivitäten“ nach bekanntem Einhängepunkt. Der Dateimanager bindet Datenträger ein. Face Manager prüft die Erreichbarkeit mit begrenzten Wiederholungen und bietet „Jetzt erneut prüfen“ an. Ein dauerhaft verschobener Ordner lässt sich über „Speicherort ändern“ neu verknüpfen.

Ein erreichbarer Pfad allein bestätigt keine Rückkehr. Bekannte Mountpunkte müssen eingehängt sein. Wenn sich die gespeicherte Ordneridentität verändert hat, verifiziert Face Manager registrierte Originalbytes, bevor er fortsetzt. Die Pfadprüfung bewertet einen nicht eingehängten Speicherort als vorübergehend nicht verfügbar. Zwischengespeicherte Vorschauen und erreichbare Zweitkopien lassen sich weiter nutzen. Ein Bibliothekswechsel verwirft veraltete Prüfergebnisse.

Ein gedrosselter Hintergrundlauf ergänzt fehlende Dateimerkmale, Aufnahmezeiten, Bildgeometrie und Fingerabdrücke aus überprüfbaren Originalen. Bereits zugeordnete Gesichter, Albumzugehörigkeiten und vorhandene Werte bleiben erhalten. Bei einem alten Eintrag ohne Hash braucht die automatische Übernahme eine nachprüfbare gespeicherte Dateiidentität. Hashkonflikte mit anderen Foto-IDs bleiben zur Prüfung offen.

Fehlende oder ungültige Einträge in aktivierten Fotosuchen werden erneut berechnet. Beschädigte Suchindexdateien werden separat archiviert und neu aufgebaut. Pausierte und deaktivierte Suchen behalten ihren Zustand. Fehlende oder beschädigte Galerievorschauen und Gesichtsausschnitte werden innerhalb des eingestellten Vorschau-Speicherlimits neu erstellt.

## Modellverteilung

Das geprüfte SigLIP‑2-INT8-ZIP ist versionsgebunden per Git LFS verfügbar. Die App lädt es auf ausdrückliche Auswahl herunter, prüft Archiv und Modelldateien und veröffentlicht erst das geprüfte Paket lokal. Die manuelle ZIP-Installation bleibt verfügbar. [Paket und Prüfsumme](../../model-assets/README.md)

## Ausbau und unabhängige Prüfung

Der unabhängige Review verlangte einen geprüften Download, den Erhalt eines intakten Pakets bei Installationsfehlern, begrenzte Arbeitsschritte beim Lesen großer Indizes und Tests für die Rückkehr größerer Speicherorte. Der Schnellmodus ermittelt aus CPU-Affinität, Containergrenzen und Arbeitsspeicher höchstens zwölf parallele Fotoaufgaben. Interaktive Arbeit hat Vorrang. Die Beschleunigung kann bis zum Abschluss der aktuellen Vorbereitung laufen.

Die Fotoindizes verarbeiten jetzt auch Einträge jenseits der alten 50.000-Foto-Grenze. Vorhandene gültige Vektoren werden weiterverwendet. Geprüft werden begrenzte Kandidatenstapel und Suchlaufzeiten, Freigabe bei knappem Datenträgerspeicher und der Wiederanlauf nach einem Bibliothekswechsel. Wieder erreichbare Verzeichnisse werden anhand fortlaufender Foto-IDs in begrenzten Stapeln an Indexierung und Vorschauerstellung gemeldet.
