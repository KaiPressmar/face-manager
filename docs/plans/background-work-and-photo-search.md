# Aufgabensteuerung und lokale Fotosuche

## GitHub-Issues und geprüfter Umfang

Die sechs offenen Issues wurden vor der Umsetzung gelesen. Der Plan wurde unabhängig geprüft. Bei der bestehenden Bildsuche und der neuen Inhaltssuche sind getrennte Indexdateien, Bibliotheks- und Modellprüfungen, erkennbare Teilergebnisse und ein reversibler Schnellmodus Teil derselben Umsetzung.

| Issue | Bezug zu diesem Stand |
| --- | --- |
| [#196](https://github.com/KaiPressmar/face-manager/issues/196) | Die Übergabe an den Installer sperrt neue Änderungen und wartet auf laufende Indexarbeit. Der gemeldete Terminalfehler unter Ubuntu braucht eine Reproduktion mit Terminalausgabe. |
| [#197](https://github.com/KaiPressmar/face-manager/issues/197) | Bereits geprüfte Zuordnungsvorschläge sind während der Berechnung weiterer Vorschläge bedienbar. Die Prüfung auf veraltete Vorschläge bleibt beim Annehmen aktiv. |
| [#198](https://github.com/KaiPressmar/face-manager/issues/198) | Der Importhinweis verdeckt das geöffnete Aktivitätenmenü nicht mehr. Die Aktivität selbst bleibt dort sichtbar. |
| [#199](https://github.com/KaiPressmar/face-manager/issues/199) | Der Zustand vor der ersten Hardwareprüfung wird verständlich angezeigt und verweist auf die manuelle Prüfung. Das gemeldete Verhalten des Ubuntu-Installationspakets braucht einen Test auf dem Zielgerät. |
| [#200](https://github.com/KaiPressmar/face-manager/issues/200) | Eigenständige Arbeit an der vollständigen Namensauswahl. |
| [#201](https://github.com/KaiPressmar/face-manager/issues/201) | Eigenständige Arbeit an prüfbaren, gemeinsam bestätigbaren Vorschlägen je Person. |

## Erster produktiver Schritt

- Ein gemeinsames Budget steuert die Indexierung für MobileNetV2 und SigLIP 2. In der Automatik wird ein Foto gleichzeitig zugelassen. Der befristete Schnellmodus nutzt bis zu vier Inferenzplätze mit je einem ONNX-Thread, abhängig von der verfügbaren CPU-Kapazität. Bedienung und laufende Bibliotheksarbeiten können den Start weiterer Fotos zurückstellen.
- Die Inhaltssuche ist optional und verwendet das geprüfte SigLIP‑2-INT8-Paket. Die Anwendung nimmt das bereitgestellte ZIP lokal entgegen und prüft das Archiv und die einzelnen Modelle. Die Vorschau setzt das separat bereitgestellte Paket voraus. Die Bilder bleiben im lokalen Arbeitsbereich der Anwendung.
- MobileNet behält seine bestehenden Daten. Die Inhaltssuche speichert den Fortschritt pro Foto in einer zweiten Indexdatei. Treffer während des Aufbaus sind mit ihrer Abdeckung gekennzeichnet. Bei einer Wiederherstellung werden Abfragen beider Indizes geordnet abgewickelt.
- Der Schnellmodus gilt für die aktuelle Sitzung. Auf „Beschleunigung beenden“, nach Abschluss, bei einem Restore und beim Beenden der App kehrt das Budget zur Automatik zurück. Ein Geräte-Benchmark mit verschiedenen CPU-, Speicher- und Datenträgerprofilen wird für spätere Anpassungen der Parallelität gebraucht.

## Weitere Etappen der app-weiten Steuerung

1. Reaktionszeiten von sichtbaren Vorschauen, Karte und Schreibaktionen unter konkurrierender Arbeit messen. Die bestehenden Import-, Vorschau- und Gesichtsdienste liefern dabei Messwerte für Wartedauer, Ausführung und Commit.
2. Imports bei einer Pause an einem dauerhaften Bildzwischenstand freigeben. Die teure Berechnung der Neugruppierung außerhalb der Schreibtransaktion durchführen und den vorbereiteten Stand beim kurzen Commit erneut prüfen.
3. Die übrigen Worker schrittweise an gemeinsame CPU-, RAM-, GPU- und Gerätebudgets anschließen. Die unabhängigen Kapazitäten für sichtbare Vorschauen und gemeinsame Ordner beim Umstieg prüfen.
4. Wiederherstellung und Beenden auf den Fehlerpfaden end-to-end prüfen. Dabei den gesicherten alten Bibliotheksstand bei fehlgeschlagenem Rollback, blockierte Dateiquellen und den kontrollierten Wiederanlauf abdecken.

Der erste Schritt ist als lokale opt-in Vorschau abgegrenzt. Für eine allgemeine Modellverteilung braucht das Projekt eine dauerhaft verfügbare, versionsgebundene Quelle für das geprüfte ZIP. Die vorgenannten Etappen sind die Grundlage für die Migration der übrigen Aufgaben und die Lastabnahme auf Windows und Ubuntu.
