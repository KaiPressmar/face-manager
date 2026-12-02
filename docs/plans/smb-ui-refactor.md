# Refactoring nach dem Samba-Praxistest

Ausgangspunkt ist `develop` `144f851`. Die produktiv gebaute UI lief an echten
FastAPI-Backends mit isolierten Datenbanken. Samba 4.22 handelte SMB 3.1.1 aus.
Der lokale POSIX-Pfad liegt auf einem FUSE-SMB-Client in einem separaten Container.
Diese Umgebung misst die Abläufe und den relativen Aufwand im Container.
Windows-CIFS/WSL und Linux-CIFS werden anhand der vorhandenen CI-Jobs geprüft.

## Befunde

- **Restzeit.** In einem neuen Import mit 68 unterstützten Dateien zeigte die
  Queue bei 25 geprüften Dateien 1 s Restzeit. Lokal dauerte der gesamte Lauf
  156 s. Über SMB stand bei 25 Dateien nach 80,5 s und bei 51 Dateien nach
  120 s ebenfalls 1 s in der Antwort, die die Aktivitäten anzeigen. Der
  Durchsatz muss anfänglich, bei längeren Blockaden und nach Wechseln zwischen
  günstigen und aufwendigen Dateien als Schätzung erkennbar bleiben.
- **EXIF und Gesichtserkennung.** Acht absichtlich identische aufrechte
  Darstellungen wurden mit verschiedenen Rohpixel-Transformationen und den
  EXIF-Tags 1–8 gespeichert. Die Gesichtserkennung verwendet die Rohpixel.
  Tag 4 ergab für dieselbe Person einen Merkmalsabstand von 0,972 zum
  Referenzbild und eine zweite Gruppe. Die aufrechte Vorschau zeigte überall
  dieselben Pixel. EXIF 3 und 8 ergaben Abstände von 0,472 und 0,364.
- **Unveränderter Netzwerkordner.** Der SMB/FUSE-Client lieferte auf 7.520 von
  15.260 registrierten Speicherorten Inodes oberhalb der vorzeichenbehafteten
  SQLite-INTEGER-Grenze. Das bisherige NULL führt zu einem erneuten Lesen und
  Hashen. Auf ausgewählten Dateien stimmen die Inodes in `stat` und `fstat`
  über mehrere Messungen überein. Der Client bildet Änderungszeit und
  Schreibzeit aber identisch ab. Eine Änderung mit zurückgesetzter Schreibzeit
  ließ sich über das Tupel nicht erkennen. Auch der Inode kann bei Rename
  wechseln. Die gemessene theoretische Ersparnis reicht für das Vertrauen
  in die Dateikennung daher nicht aus. Beim Speichern einer bereits
  verifizierten Umbenennung gibt es zudem einen vorhandenen Integer-Überlauf,
  weil der Rename-Pfad als einziger die gleichen IDs ohne SQLite-Filter
  einträgt.
- **Album unter Last.** In der großen Bibliothek lieferte „Album erstellen“
  während paralleler Hintergrundarbeit nach etwa 5 s einen HTTP 500. Das
  App-Protokoll zeigt `database is locked` bei `BEGIN IMMEDIATE`, vor einem
  Schreibvorgang. Ein anderer Lauf speicherte das Album und die 82,8-MB-Sicherung.
- **Ordner unter Last.** Beim erneuten Import der großen Bibliothek trat
  derselbe SQLite-Schreibkonflikt während der Ordnerregistrierung auf.
  Der Dialog behielt die Auswahl. Nach erneutem Start trat derselbe
  Schreibkonflikt beim Statuswechsel von „Wartet“ zu „In Arbeit“ auf,
  bevor der Auftrag einen Worker erreichte. Die Warteschlange blieb stehen.

Die vollständige Datei- und Pixelprüfung las 15.316 Pfade. Über SMB und
lokal stimmten Hashes, Geometrie und EXIF überein. 15.303 Dateien ließen sich
dekodieren. Nach den produktiven Regeln für exakte Duplikate blieben 15.242
verschiedene Fotos. 75 Dateien lagen bei mindestens 8 Megapixeln. Es gab acht
übersprungene Formateinträge und fünf nicht lesbare Dateien.

## Umsetzung

1. Die ETA verwendet die rohe rollierende Medianrate aus dem bestehenden
   begrenzten Zeitfenster und zeigt die aktuelle Phase nach mehreren
   abgeschlossenen Intervallen an. Die erste Phase `processing` kann bei
   verzögerter Indexinitialisierung unmittelbar nach der ersten Erkennung
   beginnen. Das erste Intervall misst dann nur den Abschluss dieser Datei.
   Die ersten Intervalle dürfen spätere Raten daher nicht dauerhaft begrenzen.
   Eine Aufwärtskorrektur startet beim bisherigen Anzeigewert, damit der
   laufende Countdown sie nicht wieder aufhebt. Einzelne Ausreißer,
   beobachtungsfrequenzunabhängige Glättung, Pausen und fehlende ETA während des
   Scans werden separat abgesichert. Aus den realen
   Importen werden feste Regressionen und eine erneute Vergleichsmessung abgeleitet.
2. Derselbe Adapter für reguläre und verteilte Erkennung bringt RGB für die
   Modelle aufrecht und bildet die erkannten Boxen in den bisherigen
   Rohpixel-Koordinatenraum zurück. Bei EXIF 1 geht der vorhandene Puffer direkt
   ans Modell. Der Adapter arbeitet vor der Inferenz und lässt Originalhash,
   Rohpixel-Hash, Boxspeicherung und die vorhandene Vorschauaufbereitung intakt.
   Die geteilte Pipeline-Signatur wird versioniert, damit Ergebnisse beider
   Verfahren nicht austauschbar sind. Vorhandene Bibliotheken behalten ihre
   Zuordnungen. Tests prüfen alle acht Orientierungen und eine nichtquadratische
   Geometrie, beide Importpfade und die harten Referenzbilder mit echten Modellen.
3. Der vorhandene konservative SQLite-Filter für Geräte- und Datei-IDs wird
   gemeinsam bei Import, Wiederverknüpfung und abgeschlossener Umbenennung
   verwendet. Unrepräsentierbare Geräte und Inodes bleiben NULL und lösen
   weiterhin den Hash-Fallback aus. Für laufende Dateivorgänge, Vergleiche
   und Wiederherstellung bleibt die vollständige rohe ID verfügbar. Auf SMB
   mit wechselndem Inode bleiben die bestehenden Sperren für sichere
   Umbenennungen aktiv. Tests decken den erfolgreichen Datenbankabschluss
   mit unrepräsentierbaren IDs, den geschützten Konflikt und alte Einträge ab.
4. Erwartete SQLite-Schreibkonflikte im Album-Router führen zu einer
   verständlichen kurzfristigen Fehlermeldung. Die UI hält Albumname und
   Auswahl zum erneuten Speichern bereit. Klassifiziert werden nur
   BUSY/LOCKED-Fehler, einschließlich der vorhandenen Python-3.10-Meldungen.
   Andere Fehler gehen weiterhin durch die allgemeine Fehlerbehandlung.
   Kein automatisches Wiederholen nach unklarem Transaktionsergebnis.
   Quelltests reproduzieren belegte Schreibkonkurrenz und manuelles Retry.
   Nach Prüfung der Planergänzung gilt dieselbe Klassifikation für
   Ordnerverwaltung und Importstart. Die Registrierung kann wiederholt
   werden. Die Warteschlange übernimmt einen Auftrag erst nach dem Commit.
5. Der Dispatcher übernimmt den nächsten Auftrag erst, wenn der neue
   Status erfolgreich gespeichert ist. Bei einer SQLite-Schreibsperre
   bleibt der bisherige Zustand erhalten. Der Dispatcher wartet kurz und
   prüft danach die aktuelle Warteschlange erneut. Ein Test hält eine
   zweite echte Schreibtransaktion offen und prüft nach Freigabe, dass
   beide wartenden Aufträge genau einmal in ihrer Reihenfolge laufen.

Ein Beschleunigungspfad für unveränderte unsignierte SMB-IDs und eine
Umbenennung auf Mounts mit wechselnden Inodes sind weitere Prüfaufgaben.
Dafür ist ein belastbarer Änderungsnachweis nötig. Der vorhandene sichere
Hash-Fallback wird im vorliegenden Paket überall konsistent angewendet.

## Beobachtungen aus der laufenden Anwendung

- Die reguläre Browser-Suite bestand 35 Abläufe. Der separate Reiselauf
  bestand die drei Abläufe mit 400 Fotos in einer eigenen Bibliothek.
- Der kalte CPU-Import über SMB hat 68 unterstützte Pfade bearbeitet und
  66 neue Fotos mit 221 Gesichtern erfasst. Er erkannte eine Byte-Kopie,
  einen defekten JPEG-Pfad und vier übersprungene Formate. Auf der Karte
  wurden 19 der 20 GPS-Kontrollen angezeigt. Der fehlende Pin gehört zur
  absichtlich ungültigen GPS-Kontrolle.
- Eine Bibliothek mit 15.196 registrierten Fotos, 15.129 vorberechneten
  Gesichtsergebnissen und 15.191 gespeicherten Bildvektoren war über die UI
  nutzbar. Geprüft wurden sichtbare Vorschauen, Dateinamensuche, Öffnen und
  Schließen eines Originals per Tastatur, Bildsuche mit gespeicherter Probe,
  Vergleich und Rückkehr zur Trefferliste, Personenprofil, Album und
  Dateinamensvorschau. Eine heruntergeladene Sicherung mit 82,8 MB ließ sich
  in derselben isolierten Testbibliothek wiederherstellen. Während laufender
  Hintergrundarbeiten verweigerte die Wiederherstellung den Start und bot
  einen erneuten Versuch an.
- Nach Abschalten des SMB-Servers blieb die lokale Vorschau sichtbar. Nach
  dem Neustart des Servers öffnete „Original erneut laden“ das Foto wieder.
  Bei einem frühen Versuch nach dem Wiederverbinden hing der SMB-Client
  noch am alten Verbindungszustand. Die gemessene Zeit dafür betrifft diese
  FUSE-Umgebung.
- Der gemountete FUSE-Client unterstützt exklusives Umbenennen nicht. Die
  Sicherheitsprüfung erhielt die Quelle. Die neue SQLite-Regel ist für
  bereits erfolgreich verifizierte Dateivorgänge gedacht. Sie wurde mit
  einem echten SQLite-Datensatz und einer gemessenen breiten Inode geprüft.

Beim Vergleich mit dem produktiven CPU-Modell fiel der maximale Abstand
zwischen gleich dargestellten EXIF-Varianten von 0,972 auf 0,00000. Die acht
Varianten wurden gemeinsam gruppiert. Nach der Korrektur stimmten auch die
angezeigten Gesichtsrahmen für alle acht Dateien überein.

Im erneuten SMB-Import schätzte die Queue bei 25 von 68 Pfaden noch 58 s
statt 1 s. In der großen UI-Bibliothek hielt eine zweite SQLite-Verbindung
die Schreibsperre. Der Albumdialog zeigte die neue Meldung und behielt die
Eingaben. Nach Freigabe der Sperre speicherte ein erneuter Klick genau ein
Album. Die API antwortete dabei zuerst mit 503 und dann mit 201.

## Abnahme vor Develop

- Produktive UI mit realem Backend, großem wiederverwendetem Index, echter
  SMB-Freigabe, vollständigem Hash-/Dekodierlauf und Modell-Neuimport für
  kontrollierte Grenzfälle. Daten werden lokal getestet. Vorhandene Cluster
  werden vom neu gestarteten Modelltest getrennt ausgewertet.
- UI-Abläufe für Erstimport, Fortschritt, Wiederaufnahme, Foto- und
  Bildähnlichkeitssuche, Galerie, Personen, Karte, Alben, Dateinamen,
  Wartung, Sicherung und Wiederherstellung sowie kompakte Anzeige und Hilfe.
- Fokussierte Backend-Regressionsprüfungen, vollständige lokale Prüfkette,
  Chromium-Workflows sowie CI des Pull Requests und des Merge-Commits.
- Browser-Abläufe mit kontrollierten Fehlern, SMB-FUSE und den eigenständigen
  nativen CIFS-Tests separat ausweisen. Ein Neulauf mit Modellinferenz über
  alle 15.000 Fotos kostet auf dieser CPU voraussichtlich Stunden. Vollständige
  Datei-/Pixelprüfung, bereitgestellte Modellresultate und frisch inferierte
  Grenzfälle erhalten getrennte Zahlen.
