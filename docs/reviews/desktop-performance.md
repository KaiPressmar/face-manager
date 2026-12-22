# Desktop-Performance messen

## Wiederholbarer Browserlauf

Der Benchmark baut die Produktionsoberfläche, startet die echte FastAPI-Anwendung auf einem freien lokalen Port und verwendet eine temporäre Bibliothek mit 85 synthetischen JPEGs. Er braucht dieselben externen Playwright- und Chromium-Installationen wie `scripts/check-ui.sh`.

```bash
NODE_PATH=/pfad/zu/node_modules \
PLAYWRIGHT_BROWSERS_PATH=/pfad/zu/playwright-browsern \
./scripts/benchmark-desktop.sh > desktop-benchmark.json
```

Mit `DESKTOP_BENCHMARK_LARGE=1` verwendet der Lauf zusätzlich den großen synthetischen Reisebestand. Die Ergebnisdatei enthält die tatsächliche Fotomenge.

Der erste Aufruf läuft mit einem neuen Browserprofil und leeren Vorschau-Caches der Testbibliothek. Die Startmessung beginnt beim Aufruf der URL nach dem Start des Backends. Nach einem Aufwärmdurchlauf misst das Skript 20 Wiederholungen. `DESKTOP_BENCHMARK_SAMPLES` ändert die Zahl für Vergleichsläufe. Die Zeiten beinhalten Playwright und zwei Animationsframes nach dem beobachteten Ergebnis. Sie sind ein reproduzierbarer Näherungswert für die sichtbare Reaktion.

| Messpunkt       | Ende der Messung                                                   |
| --------------- | ------------------------------------------------------------------ |
| Erste Vorschau  | Die Fotobibliothek zeigt das erste dekodierte Vorschaubild         |
| Scrollen        | Ein Mausradschritt hat die Bibliothek um mehr als 300 Pixel bewegt |
| Dateinamensuche | Nach Eingabe und Enter ist das erwartete Foto der einzige Treffer  |
| Foto öffnen     | Das mit Enter geöffnete Original ist in der Galerie dekodiert      |

Für einen Vergleich pro Stand mehrere vollständige Läufe auf demselben Rechner ausführen und die Verteilung der Laufwerte mit der JSON-Datei dokumentieren. Für einen archivierten Quellstand ohne Git-Metadaten `DESKTOP_BENCHMARK_REVISION` setzen. Der Standardlauf verwendet 85 Fotos. Beide Testbibliotheken verwenden lokale synthetische JPEGs. Die Scrollmessung erfasst eine einzelne Reaktion, die Bildrate beim kontinuierlichen Scrollen braucht eine eigene Aufzeichnung.

### Vergleich in der Cloud

Cloud-Linux x64, AMD EPYC 9V74, vier dem Prozess verfügbare logische CPUs, Chromium 156.0.8078.79 ohne sichtbares Fenster, 1280 × 800. Gemessen wurden der unveränderte Quellstand `f6dc966` aus einem Git-Archiv und der abschließende Stand der Desktop-Überarbeitung am 8. Dezember 2026. Der Vergleich lief nacheinander nach Ende der Paketbauten. Pro Quellstand gab es einen ersten Aufruf und 20 warme Wiederholungen.

| Messpunkt       | Vorher p50 / p95 | Überarbeiteter Stand p50 / p95 |
| --------------- | ---------------: | -----------------------------: |
| Scrollen        |  82,8 / 100,0 ms |                99,4 / 100,6 ms |
| Dateinamensuche |  66,3 / 128,3 ms |                66,7 / 122,4 ms |
| Foto öffnen     |  69,5 / 131,6 ms |                 50,2 / 85,9 ms |

Die erste Vorschau erschien nach 473,3 ms beziehungsweise 503,7 ms. Die Streuung zwischen vollständigen Läufen auf einem Referenzrechner und das Ergebnis der installierten WebViews stehen noch aus.

Der große Lauf mit 2.920 Fotos hat die wiederholbaren Abläufe zehnmal durchlaufen. Währenddessen liefen Paketbauten und weitere Prüfungen auf derselben Maschine. Unter dieser kombinierten Last lagen die 95. Perzentile bei 401,1 ms für den gemessenen Scrollschritt, 615,3 ms bis zum Suchergebnis und 817,5 ms bis zum dekodierten Original. Die Werte dienen zur Prüfung des Messablaufs unter Last. Für einen Größenvergleich braucht es beide Bibliotheksgrößen bei gleicher Hintergrundlast.

## Installierte Anwendung

1. Auf einem Windows- und einem Ubuntu-Referenzrechner dieselben Pakete, Displayauflösung, Skalierung und Energiesparoptionen für Vorher und Nachher festhalten. Je Paket Betriebssystem, WebView-Runtime, Auflösung, Prozessor, Grafikgerät und Speichermedium notieren. Die App mit einer isolierten Bibliothek starten. Vorher und Nachher benötigen wiederherstellbare getrennte Kopien mit denselben Pfaden und Vorschauen.
2. Jeden Ablauf einmal nach einem Neustart und dann wiederholt mit warmen Caches aufzeichnen. Den Programmstart ab Auslösen im Programmmenü bis zur bedienbaren Bibliothek und zur ersten Vorschau erfassen. Bei Suche und Fotoöffnung die sichtbare Rückmeldung auf die Eingabe, die vollständigen Treffer und das dekodierte Original jeweils getrennt bewerten. Eine Bildschirmaufzeichnung mit mindestens 60 Bildern pro Sekunde liefert dafür vergleichbare Zeitpunkte. Die Auflösung einer solchen Messung beträgt etwa 17 ms.
3. Scrollen in der üblichen Bibliothek und einer großen repräsentativen Bibliothek messen. Einmal im Leerlauf und einmal während eines Imports dieselbe Strecke mit dem Mausrad abfahren. In der Aufzeichnung sichtbare Ruckler zählen und die längste Unterbrechung angeben. Bei auffälligen Ergebnissen einen Leistungs-Trace des WebViews erfassen und Renderzeit, Netzwerkwartezeit und Bilddekodierung unterscheiden.
4. Menüs, Fokus, Maus-Zurück, native Dateiauswahl und Wiederherstellung der Fenstergröße am tatsächlich installierten Paket prüfen. Das ist eine eigene Abnahme für WebView2 beziehungsweise WebKitGTK und die jeweiligen Betriebssystem-Dialoge.

## Import und Entscheidung über Python, Rust oder C++

- Einen vereinheitlichten Ordner mit repräsentativen Originalen und bekannten Ausgangsdaten in getrennte frische Bibliotheken importieren. Für jeden Lauf die Dateizahl, Dateiformate, Fehler, hinzugefügte Fotos, Gesichtszahl, Gesamtdauer, Durchsatz und Spitzenverbrauch erfassen. Den ersten Import nach Prozessstart und weitere Importe im selben Prozess getrennt messen. Der Prozessstart, Provider-Start, Speicher-I/O und die tatsächliche Modellausführung können unterschiedliche Engpässe haben. `GET /api/imports` liefert Status, Stationen und Laufzeit des Jobs.
- `GET /api/runtime` liefert nach dem Import den tatsächlich aktiven ONNX-Anbieter und dessen Initialisierungszeiten. CPU-Basisläufe bei identischen Gewichten mit `FACE_MANAGER_CPU_ONLY=1` erzwingen. GPU-Läufe gesondert kennzeichnen und einen möglichen Rückfall auf CPU anhand von `execution_provider` prüfen. `POST /api/runtime/gpu-diagnostic` prüft die installierten Modelle in einem frischen Prozess außerhalb laufender Importe. Seine Initialisierungswerte sind keine Messung des Importdurchsatzes.
- `scripts/benchmark-face-clustering.py extract --help` dokumentiert den vorhandenen CPU-Lauf zur Entnahme von Embeddings aus einem lokal erlaubten Korpus. Mit denselben Modellgewichten, demselben Korpus und festen Threadzahlen wiederholen. Die Option `--detector-pixels 1024` entspricht der Auflösung der App. Für diesen eigenständigen Lauf kann `python -m cProfile -o /tmp/fm-embeddings.prof scripts/benchmark-face-clustering.py extract …` Python-Zeit sichtbar machen. In der installierten App den vollständigen Prozessbaum betrachten, etwa mit Windows Performance Recorder unter Windows oder `perf` unter Ubuntu. Nur so lassen sich Kosten in Python, nativen Bibliotheken, WebView und Dateisystem voneinander unterscheiden.
- Bei überwiegender Zeit in ONNX Runtime zuerst Ausführungsanbieter, Eingabegröße und Threadzahl im Vergleich untersuchen. Bei hoher Renderzeit die Fotoansicht profilieren. Bei I/O-Kosten Quelllaufwerk, Vorschau-Erzeugung und Cache prüfen. Erst ein wiederholt gemessener Python-Abschnitt, der die gesamte Wartezeit messbar bestimmt, ist ein Kandidat für einen kleinen Rust- oder C++-Prototyp. Den Prototyp mit denselben Eingaben, fachlichen Ergebnissen und Performance-Messungen vergleichen. Die Paketierung und einen sauberen CPU-Ausweichpfad auf Windows und Ubuntu in die Entscheidung einbeziehen.

### Kleiner CPU-Import in der Cloud

Der echte lokale Import lief mit geprüften InsightFace-Gewichten und dem Anbieter `CPUExecutionProvider`. Die vorbereitete QA-Bibliothek enthielt vor dem Versuch 400 Fotos. Für den ersten Ordner wurden vier neue Fotos und vier Gesichter verarbeitet. Der Auftrag dauerte 6,39 s, davon entfielen laut Laufzeitanzeige 2,45 s auf das Erstellen der ONNX-Sitzungen. Der nächste Ordner lief im selben Backend-Prozess, enthielt fünf Fotos einschließlich einer Dublette und dauerte 3,25 s. Der zweite Lauf verwendete das bereits geladene Modell. Die Ordner hatten unterschiedliche Eingaben und liefern keine isolierte Messung des Aufwärmeffekts. Diese Stichprobe belegt Modellinitialisierung als eigenen Kostenpunkt für den ersten Import. Die vollständige Import-Pipeline braucht dafür ein eigenes Profil.

### Stichprobe zur Gesichtserkennung

In einem separaten `cProfile`-Lauf rief der CPU-Anbieter die produktive Methode `FaceModel.detect_and_embed` auf den beiden öffentlichen QA-Porträts von Eileen Collins und Grace Hopper auf. Die Modelle wurden einmal initialisiert. Nach einem Aufwärmdurchlauf folgten zehn Wiederholungen pro Bild bei einer Detektorgröße von 1024 × 1024 Pixeln. Für die 20 Aufrufe maß das Profil 21,57 s, davon 21,32 s innerhalb von ONNX Runtime. Das sind 98,8 % der profilierten Laufzeit dieser isolierten Gesichtserkennung. Eine Portierung ihrer Python-Aufruflogik hat auf Basis dieser Stichprobe keine Priorität. Importplanung, Datei-I/O, Vorschauen und Rendering liegen außerhalb dieses Profils.
