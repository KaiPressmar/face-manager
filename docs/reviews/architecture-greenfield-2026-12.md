# Architektur-Review: Face Manager im Vergleich mit einer Neuplanung

Stand 9. Dezember 2026 · Quellstand v0.27.0 (`1086a06`)

Dieses Dokument hat vier Teile:

1. eine Zusammenfassung von Umfang, Konzept und Use Cases,
2. die heutige Architektur,
3. eine Neuplanung, die nur aus den fachlichen Anforderungen entstanden ist,
4. einen Vergleich mit einer Bewertung, wo die aktuelle Umsetzung suboptimal ist und welche Verbesserungen sich daraus ergeben.

Für die Neuplanung bekam ein eigener Planungsagent nur Teil 1 als implementierungsneutrale Anforderungsliste. Den Code hat er nicht gesehen. So hängt der Plan nicht an Python, FastAPI, pywebview oder React.

---

## 1. Umfang und Konzept

### Produktidee

Face Manager ist eine lokale Desktop-Anwendung für Windows 11 und Ubuntu LTS. Sie ordnet private Fotosammlungen, die verstreut auf internen, externen und NAS-Laufwerken liegen. Das Kernversprechen hat drei Teile:

- **Analyse auf dem Gerät.** Gesichtserkennung, Bildähnlichkeit und Inhaltssuche laufen lokal. Netzwerkzugriffe gibt es nur für ausdrücklich gewählte Funktionen wie Kartendetails, Updates und Modell-Downloads.
- **Referenzieren statt Kopieren.** Die Originale bleiben, wo sie sind. Die Bibliothek verweist auf Bilderordner und muss mit getrennten, verschobenen oder umbenannten Speicherorten umgehen.
- **Der Mensch entscheidet.** Die Automatik macht Vorschläge, der Nutzer bestätigt. Bestätigte Entscheidungen sind verbindlich und lassen sich rückgängig machen.

Zielgruppe sind technisch nicht versierte Privatnutzer mit deutscher Oberfläche. Gepflegt wird das Produkt von einer Person mit KI-Agenten.

### Akteure

- **Hauptnutzer am PC oder Laptop.** Er bedient die App mit Maus, Tastatur oder Touch, in breiten und schmalen Fenstern.
- **Zweitgerät im Heim-WLAN.** Ein Handy- oder Tablet-Browser hat eingeschränkte Rechte: ansehen und Favoriten ändern.
- **Weitere Installationen im Haushalt.** Sie gleichen Gesichtszuordnungen über einen gemeinsamen SMB-Ordner ab. Diese Funktion ist eine Entwicklervorschau.

### Use Cases

| Bereich                           | Use Cases                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| --------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **A. Bibliothek und Import**      | Mehrere Ordner per Dialog oder Drag and Drop importieren. Fotos schon während des Imports ansehen. Importe pausieren, fortsetzen und nach einem Absturz wieder aufnehmen. Überwachte Ordner mit automatischem Import. Fehlende Datenträger erkennen, warten und erneut prüfen. Verschobene Ordner per Inhaltsabgleich neu verknüpfen. Dubletten erkennen. Nicht unterstützte und defekte Dateien melden. Vorschau-Speicher mit einstellbarem Budget. Bereinigung mit Vorschau der Auswirkungen.                                      |
| **B. Fotos ansehen und finden**   | Virtuelle Galerie mit Live-Suche nach Dateiname und Ordner sowie Filtern nach Personen, Ordnern, Zeitraum, Alben und Favoriten. Gespeicherte Filter. Vollbildgalerie mit progressivem Laden. Zwei Fotos mit gekoppeltem Zoom vergleichen. Mehrfachauswahl, Kontextmenü, Favoriten und Alben. Ähnlichkeitssuche mit einem fremden Bild oder von einem Foto aus. Semantische Textsuche mit einem optionalen Modellpaket. Zurück und Vorwärts mit Filter-, Auswahl- und Scrollzustand.                                                  |
| **C. Gesichter und Personen**     | Erkennung und Embeddings auf CPU oder GPU mit Ausweichbetrieb. Inkrementelles Clustering. Gruppen benennen, aussortieren und trennen. Vorschläge einzeln oder gesammelt bestätigen, mit Widerspruchserkennung. Personenprofile mit strukturiertem Namensmodell und Kurznamen. Personen zusammenführen. Auffällige Zuordnungen, die im Leerlauf berechnet werden. Referenzgesichter, Teilgruppenvergleich und schwache Zweiergruppen. Gesichter manuell markieren. Undo und Redo. Archiv für unbekannte Personen und Fehlerkennungen. |
| **D. Karte, Reisen und Fotobuch** | Offline-Weltkarte in drei Stilen, optional mit Online-Details. Filter nach Bereich, Ort, Jahr und Zeitraum. Stoppverlauf und wiederkehrende Besuche. Fotos ohne GPS zeitlich zuordnen. Automatische Reiseerkennung und Reisealben. Fotobuch-Editor mit Formaten, Layouts, Doppelseite mit Falzzone, Stoppkorrekturen und Export als PNG oder ZIP in Druckauflösung. Entwürfe im Album.                                                                                                                                               |
| **E. Dateien umbenennen**         | Personennamen in Dateinamen schreiben, mit wählbarer Namensform. Früher angehängte Namensblöcke erkennen und ersetzen. Absturzsicher mit Wiederaufnahme.                                                                                                                                                                                                                                                                                                                                                                             |
| **F. Daten und Betrieb**          | Sicherung und Wiederherstellung mit Vorschau und Rückrollkopie. Aktivitätenzentrale. Drosselung und Beschleunigung im Leerlauf. Updates mit deutschen Versionshinweisen. Darstellung mit Akzentfarbe. Kontexthilfe und interaktive Rundtour. Anzeige der Hardware, auf der die Erkennung läuft.                                                                                                                                                                                                                                      |
| **G. Mehrere Geräte**             | Gemeinsamer SMB-Ordner für den Abgleich von Zuordnungen mit Konfliktprüfung (Vorschau). WLAN-Zugriff über QR-Code und Code-Vergleich mit direkter, verschlüsselter Verbindung im Heimnetz.                                                                                                                                                                                                                                                                                                                                           |

### Nichtfunktionale Anforderungen

- Datenschutz und Offline-Betrieb
- Robustheit: kein Datenverlust, wiederaufnehmbare Langläufer, beschädigte Datenbanken reparierbar
- Flüssiges Arbeiten mit mehr als 100.000 Fotos
- Ein Installer pro Plattform mit Update-Funktion
- Barrierearmut, Tastaturbedienung, schmale Fenster, helles und dunkles Design
- Wartbarkeit durch eine Person mit Agenten

---

## 2. Heutige Architektur (Ist)

| Schicht             | Umsetzung                                                                                                                                                                                                                                                                                                                                    |
| ------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Desktop-Hülle       | **pywebview** (WebView2 unter Windows, WebKitGTK unter Ubuntu). Das Python-Backend liefert die gebaute Oberfläche aus.                                                                                                                                                                                                                       |
| Backend             | **Python 3.12, FastAPI, uvicorn**, etwa 47.000 Zeilen. Rohes `sqlite3` ohne ORM.                                                                                                                                                                                                                                                             |
| Frontend            | **React 18, TypeScript, Vite**, etwa 27.500 Zeilen. Kein Router, keine Bibliothek für Serverzustand, kein Styling-Framework, kein i18n. Laufzeitabhängigkeiten sind nur `react`, `react-dom`, `react-masonry-css` und `qrcode-generator`.                                                                                                    |
| Datenhaltung        | **SQLite im WAL-Modus** (`database.sqlite`) mit Erkennung und Quarantäne bei Beschädigung. Weitere SQLite-Dateien für Visual- und Semantik-Index, UI-Einstellungen, Fehlerprotokoll und Sync-Journal. Migrationen ohne Versionsnummer: `CREATE TABLE IF NOT EXISTS` plus `PRAGMA table_info`- und `ALTER`-Schritte (`backend/db/schema.py`). |
| Foto-Identität      | Pfad als `UNIQUE`-Schlüssel der Tabelle `image`, dazu `content_hash` (SHA-256) und `visual_hash` (Pixel-Hash).                                                                                                                                                                                                                               |
| ML                  | **onnxruntime** (CUDA, OpenVINO, CPU). InsightFace `buffalo_l` (SCRFD `det_10g` und ArcFace `w600k_r50`, 512-d). SigLIP2 als int8-ONNX für die Inhaltssuche, MobileNetV2 für die Bildähnlichkeit. Laut Profil fallen 98,8 % der Erkennungszeit in ONNX Runtime (`docs/reviews/desktop-performance.md`).                                      |
| Clustering          | Eigene schwellwertbasierte Verknüpfung mit **hnswlib** als Nachbarsuche und vielen Heuristiken: Aufnahme-Evidenz, Zeugen, Konsolidierung, Aufteilung, automatische Schwellwertwahl (`backend/models/clustering.py`, 1.224 Zeilen).                                                                                                           |
| Vektorsuche (Fotos) | Brute-Force-Ranking in Batches über Vektoren in SQLite (`services/visual_search.py`).                                                                                                                                                                                                                                                        |
| Hintergrundarbeit   | **Threads** mit ThreadPoolExecutor, Semaphore und Condition-basierter Pause und Abbruch (`task_control.py`). Importjobs liegen in SQLite. Eigene Queues für Autoclustering, Leerlauf-Clustering, Vorschläge, Auffälligkeiten und Indizes. Nur die SMB-Ein- und Ausgabe läuft in einem Kindprozess.                                           |
| UI-Push             | **Server-Sent Events** mit Topics und zusammengefassten Zustandsständen (`services/events.py`, `frontend/src/utils/events.ts`).                                                                                                                                                                                                              |
| Undo                | Drei getrennte Mechanismen: Trigger-basierte `face_action_history`, Journal für die Archivreparatur und ein eigener Undo für die Zuordnungsprüfung.                                                                                                                                                                                          |
| SMB-Abgleich        | Etwa 17 Module mit rund 7.000 Zeilen. Ereignis-Batches pro Erzeuger mit atomarem Verzeichnis-Rename, Leases, Branch-Entscheidungen und explizitem Konfliktauflösungs-Ereignis. Abgeschaltet hinter einem Vorschau-Flag.                                                                                                                      |
| Karte und Fotobuch  | Selbst gebaute Weltkarte (Grenzen- und Relief-Daten, eigener Raster- und Straßenkachel-Code) und eigener Canvas-Renderer für das Fotobuch (`MapAlbumArtwork.ts`). Keine Kartenbibliothek.                                                                                                                                                    |
| LAN                 | **WebTransport über HTTP/3** (aioquic) mit selbstsigniertem, gepinntem Zertifikat. Kopplung über Einladungstoken und Freigabe am Desktop. Die Startseite für das Handy wird extern gehostet.                                                                                                                                                 |
| Paketierung         | Windows: PyInstaller (onedir) und Inno Setup, unsigniert. Ubuntu: `.deb` pro LTS-Version mit vendorten pip-Paketen auf dem System-Python. Updates werden aus der App geladen und mit dem Installer oder `apt` im Terminal installiert.                                                                                                       |
| Qualitätssicherung  | Etwa 110 Testdateien für das Backend (rund 1.150 Tests), 42 Testdateien und Abläufe für das Frontend (`node --test` und Playwright-Skripte), umfangreiche CI- und Release-Pipeline.                                                                                                                                                          |

**Strukturelle Schwerpunkte.** `backend/app.py` (5.214 Zeilen, etwa 126 Routen, globale Locks und Zustände) und `backend/services/storage.py` (6.378 Zeilen, Datenzugriff und Fachlogik) sind God-Module. Im Frontend gilt das für `ClusterPage.tsx` (2.617 Zeilen, 38 `useState`), `utils/api.ts` (2.102 Zeilen, handgeschriebene Typen) sowie `global.css` und `neon.css` mit zusammen 5.700 Zeilen.

---

## 3. Unabhängige Neuplanung (Greenfield)

Der Planungsagent sollte sich je Entscheidung auf eine Lösung festlegen. Kurzfassung:

### Prozessmodell und Technik

- **Drei Prozessebenen.**
  - Eine dünne **Electron**-Hülle übernimmt Fenster, Dialoge, Drag and Drop und Updates.
  - Ein **Rust-Kerndienst `fm-core`** (axum, Tokio) ist der einzige Schreiber der Datenbank und enthält Scheduler, Sync und HTTP-API.
  - Mehrere **Rust-Workerprozesse** übernehmen Dekodierung und Inferenz. Stürzt eine defekte Datei oder ein GPU-Treiber ab, trifft es nur den Worker.
- **Eine API und eine Oberfläche für Desktop und Handy.** Der Kerndienst stellt dieselbe Web-UI lokal bereit und im LAN über einen eigenen HTTPS-Listener.
- **Frontend:** React mit TypeScript, TanStack Query, Router und Virtual, Radix-Primitives für Barrierefreiheit und Lingui für i18n. Der TypeScript-Client wird aus dem OpenAPI-Schema generiert.
- **Begründung für Electron:** Auf beiden Plattformen läuft dasselbe Chromium. Unterschiede zwischen WebKitGTK und WebGL fallen damit weg, und MapLibre und das Offscreen-Rendering verhalten sich überall gleich. Verworfen wurden Tauri (WebKitGTK), Qt und nativ (Aufwand, kein Handy-Client), Flutter und pywebview mit Python (Paketierung und Leistung bei 500.000 Dateien).

### Daten

- **Eine SQLite-Datei mit Writer-Actor und Leser-Pool.**
  - Nummerierte Vorwärtsmigrationen, davor automatisch `VACUUM INTO` als Rückrollkopie.
  - Abgeleitete Daten wie Cluster, Indizes und Reisen tragen eine `derivation_version`. Ändert sich ein Verfahren, werden sie neu berechnet, ohne Migration.
- **Identität über den Inhalt:**
  - `content_id` ist BLAKE3 über die Dateibytes.
  - `files` (Volume, relativer Pfad, Zustand `present`, `unreachable` oder `missing_confirmed`) ist von `photos` getrennt.
  - Volumes werden über UUID, Seriennummer oder UNC-Pfad erkannt.
  - Verschiebungen erkennt ein Teil-Hash, den der volle Hash bestätigt.
- **Vektoren:**
  - Gespeichert als f16 in Append-only-Dateien.
  - Darüber liegt ein **usearch-HNSW**-Index (int8, mmap) mit exaktem Re-Ranking.
  - Der Index ist ein abgeleitetes Artefakt und lässt sich jederzeit neu aufbauen.
- **Vorschauen:**
  - Content-adressiert in zwei Größen als WebP.
  - Abgelegt in **Pack-Segmenten** zu 256 MB statt Millionen Einzeldateien, wegen NTFS und Defender.
- **Dateinamensuche** über SQLite FTS5 mit Trigram-Tokenizer.

### Gesichter

- **Austauschbare, versionierte Modellpakete.**
  - Der Plan nennt RetinaFace und AdaFace und sieht vor dem Release ein **Lizenz-Gate** vor: Die InsightFace-Gewichte sind nicht für kommerzielle Nutzung freigegeben.
  - Ein einziges SigLIP-2-Modell bedient Ähnlichkeits- _und_ Textsuche über einen gemeinsamen Index.
- **Clustering mit Nebenbedingungen:**
  - Constrained Average-Link über einen kNN-Graphen.
  - Must-Link und Cannot-Link sind harte Regeln. Zwei Gesichter auf demselben Foto gelten automatisch als Cannot-Link.
  - Cluster-IDs bleiben stabil.
- **Harte Trennung zwischen Mensch und Algorithmus.** Algorithmen schreiben nie in `decisions`, sie erzeugen nur Vorschläge.
- **Mehrere Prototypen je Person** (k-Medoids), etwa für verschiedene Lebensalter.
- **Auffälligkeiten** über Perzentile je Person.

### Jobs, Änderungen, Sync

- **Jobs und Arbeitsschritte:**
  - Die Tabellen `jobs` und `work_items` arbeiten mit idempotenten Schlüsseln aus Inhalt, Schritt und Modellversion.
  - Leases holen nach einem Absturz liegengebliebene Arbeit zurück.
  - Fällt ein Schritt wiederholt aus, gilt er als `poisoned`.
  - Es gibt Prioritätsspuren und Ressourcen-Tokens, darunter `io:<volume>`.
- **Event-Sourcing für alle Nutzerentscheidungen.**
  - Jedes Ereignis trägt eine UUIDv7, eine Geräte-ID und einen HLC-Zeitstempel.
  - Undo und Redo sind Kompensations-Ereignisse.
  - Das Log ist zugleich der Änderungsverlauf.
- **SMB-Sync auf derselben Grundlage:**
  - Jedes Gerät schreibt nur seine eigenen Segmentdateien.
  - Für Namen gilt Last-Writer-Wins.
  - Widersprechen sich Zuordnungen, entscheidet der Nutzer.

### Karte, LAN, Auslieferung

- **Karte und Reisen:**
  - MapLibre GL mit lokalen **PMTiles**, Ortssuche über GeoNames.
  - Stopps über Stay-Points mit DBSCAN.
  - Der Heimatort ergibt sich aus einem rollierenden Fenster.
  - Zeitzonen werden aus `OffsetTime` oder dem GPS-Ort aufgelöst.
- **Fotobuch:** Ein unsichtbares Fenster rendert mit demselben Code wie die Vorschau (WYSIWYG).
- **LAN:**
  - Selbstsigniertes Zertifikat, eine Browser-Warnung muss einmal bestätigt werden.
  - Codevergleich über SPAKE2, danach ein widerrufbares Geräte-Token.
  - Der Handy-Client ist eine PWA.
- **Auslieferung:**
  - Signierter Windows-Installer mit Differential-Updates.
  - Unter Linux ein `.deb` auf 22.04-Basis mit minisign-Signaturprüfung.
  - Modellpakete werden signiert.
- **Tests:**
  - Kill-9-Absturztests und Performance-Gate mit einer synthetischen Datenbank von 500.000 Fotos.
  - **ML-Regressionskorpus** mit Detektions-Recall, TAR@FAR, BCubed-F1 und Vorschlagspräzision.
  - Golden Embeddings pro Execution Provider.
- **Codeschnitt:**
  - Bounded Contexts als Crates (`library`, `media`, `vision`, `people`, `grouping`, `search`, `geo`, `albums`, `rename`, `jobs`, `sync`, `backup`, `remote`, `api`).
  - Domänencode ohne I/O, je Kontext eine `AGENTS.md` mit Invarianten.

---

## 4. Vergleich Neuplanung gegen Ist

Legende: **=** gleichwertig oder unabhängig zum selben Ergebnis gekommen · **+** Ist ist besser · **−** Ist ist schwächer · **~** Abwägungssache

| Thema                            | Neuplanung                                                                    | Ist                                                                                                                                    | Bewertung                                                                                                                                                                                                                                                             |
| -------------------------------- | ----------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Sprache Kern                     | Rust                                                                          | Python                                                                                                                                 | **~** Laut Profil liegen 98,8 % der Erkennungszeit in ONNX Runtime. Rust brächte beim Durchsatz wenig, aber mehr Typsicherheit, ein einzelnes Binary und echte Parallelität ohne GIL. Ein Neuschreiben von 47.000 Zeilen getesteter Logik ist nicht zu rechtfertigen. |
| Desktop-Hülle                    | Electron (ein Chromium)                                                       | pywebview (WebView2 und WebKitGTK)                                                                                                     | **~** Ist ist kleiner und braucht keinen Node-Laufzeitstack. Dafür gibt es zwei Render-Engines. Die selbst gebaute Karte ohne WebGL ist vermutlich auch eine Folge davon (nicht belegt).                                                                              |
| Prozessmodell                    | Kern plus Workerprozesse                                                      | Ein Prozess mit Threads. Ausnahmen: SMB-Kindprozess, GPU-Diagnose im Subprozess                                                        | **−** Ein nativer Absturz in Dekoder, ONNX oder GPU-Treiber beendet die ganze App. Isoliert sind nur die Diagnose und SMB.                                                                                                                                            |
| UI-Push                          | SSE mit Zusammenfassung                                                       | SSE mit Topics, Snapshots und Drosselung                                                                                               | **=**                                                                                                                                                                                                                                                                 |
| API-Vertrag                      | OpenAPI zu generiertem TS-Client                                              | `api.ts` handgeschrieben (2.100 Zeilen), obwohl FastAPI das Schema bereits liefert                                                     | **−** und schnell zu beheben                                                                                                                                                                                                                                          |
| Serverzustand im Frontend        | TanStack Query                                                                | Eigene Invalidierung (`invalidatePersonsCache` u. a.)                                                                                  | **−**                                                                                                                                                                                                                                                                 |
| Router und Verlauf               | TanStack Router                                                               | Eigene Navigation über `history.state`                                                                                                 | **~** Die Anforderungen (Filter, Auswahl und Scrollzustand im Verlauf) sind ungewöhnlich. Eine eigene Lösung ist vertretbar.                                                                                                                                          |
| Migrationen                      | Nummeriert, `VACUUM INTO` vorab                                               | Keine Versionsnummer, idempotente `ALTER`-Prüfungen                                                                                    | **−** Riskant, je mehr Versionen im Feld sind. Das Sync-Journal nutzt `user_version` bereits.                                                                                                                                                                         |
| Versionierung abgeleiteter Daten | `derivation_version` und Modell-ID je Vektor                                  | Embeddings ohne Modellfingerabdruck (laut `docs/shared-library-design.md`, Abschnitt C). Nur eine Vorverarbeitungskennung im Sync-Pfad | **−** Ein Modellwechsel (Lizenz, Qualität) ist damit kaum sicher möglich.                                                                                                                                                                                             |
| Foto-Identität                   | `content_id` mit getrennten `files` und `volumes`                             | `image` plus `image_location` mit SHA-256, Pixel-Hash, Inode und Größe                                                                 | **=** Im Kern gleich: Ort und Inhalt sind getrennt. Volumes als eigene Entität fehlen. Die Erkennung erfolgt pfadbasiert (Linux-Mounts werden erkannt).                                                                                                               |
| Dateinamensuche                  | FTS5 Trigram                                                                  | `instr()` über normalisierte Pfade, also ein voller Scan                                                                               | **~/−** Gemessen bei 2.920 Fotos unter paralleler Last: p95 615 ms bis zum Treffer (`desktop-performance.md`). Bei 100.000 oder mehr Fotos ist ein voller Scan je Tastendruck voraussichtlich zu langsam.                                                             |
| Vektorsuche                      | usearch HNSW mit Re-Ranking                                                   | Gesichter: hnswlib im Speicher. Fotos: Brute-Force in Batches aus SQLite                                                               | **=/~** Für die aktuelle Größe angemessen. Ein HNSW-Index für Fotos lohnt erst ab einer gemessenen Grenze.                                                                                                                                                            |
| Ähnlichkeits- und Inhaltssuche   | Ein Modell (SigLIP-2)                                                         | Zwei Modelle (MobileNetV2 und SigLIP-2) mit zwei Indizes                                                                               | **~** Ist hält die Ähnlichkeitssuche ohne den 377-MB-Download leicht. Ein gemeinsamer Index spart doppelte Rechenzeit.                                                                                                                                                |
| Vorschau-Cache                   | WebP, Pack-Segmente                                                           | JPEG als Einzeldateien, 480 px, Byte-Budget                                                                                            | **~** Unter Windows (NTFS und Defender) bei großen Bibliotheken messen.                                                                                                                                                                                               |
| Clustering                       | Constrained Average-Link, harte Constraints                                   | Schwellwerte mit vielen Heuristiken (1.224 Zeilen), CAS-Schutz gegen das Überschreiben von Nutzeränderungen                            | **~/−** Die Heuristiken sind gut begründet (`docs/reviews/face-clustering-hard-cases.md`). Ohne festen, gemessenen Korpus als Gate wächst aber jede neue Regel ins Blaue.                                                                                             |
| Mensch gegen Algorithmus         | Getrennte `decisions` und `proposals`                                         | Zuordnung direkt in `face` und `cluster`, geschützt durch Compare-and-Set                                                              | **~** Es funktioniert (Tests zu konkurrierendem Re-Clustering). Konzeptuell ist es aber eine Konvention statt einer Strukturgrenze.                                                                                                                                   |
| Undo und Änderungsverlauf        | Ein Ereignislog für alles                                                     | Drei Mechanismen (Trigger-Historie, Archiv-Journal, Review-Undo)                                                                       | **−**                                                                                                                                                                                                                                                                 |
| SMB-Sync                         | Segmente je Gerät, Konflikte löst der Nutzer                                  | Batches je Erzeuger, atomarer Rename, Leases, Branch-Entscheidungen                                                                    | **= / +** Unabhängig zum gleichen Kern gekommen. Ist ist bei SMB-Eigenheiten gründlicher (Leases ohne Uhrensynchronisation, Read-back). Die Neuplanung ist schlanker, weil Sync auf dem allgemeinen Ereignislog aufsetzt. Ist braucht ein eigenes Journal.            |
| Jobsystem                        | Generische `jobs` und `work_items` mit Leases, Tokens und Poison-Markierung   | Persistierte Importjobs, mehrere Spezial-Queues, Semaphore und Condition                                                               | **~** Fachlich vollständig, aber verteilt. Kein einheitlicher `poisoned`-Status für Dateien, die wiederholt Abstürze auslösen.                                                                                                                                        |
| Karte                            | MapLibre und PMTiles                                                          | Eigene Weltkarte mit eigenem Kachel- und Druckcode                                                                                     | **~** Ist hat volle Kontrolle und kein WebGL-Risiko unter WebKitGTK. Dafür trägt Ist viel Eigencode (etwa 40 Dateien) für Funktionen, die MapLibre mitbringt.                                                                                                         |
| Zeitzonen und Reisen             | Zeitzone aus `OffsetTime` oder GPS-Ort, Heimatort rollierend                  | GPS-UTC wird gegen die Ortszeit abgeglichen (`services/geo.py`)                                                                        | **=** soweit geprüft. Die Reiseheuristik habe ich nicht im Detail verglichen.                                                                                                                                                                                         |
| LAN                              | Selbstsigniertes Zertifikat mit Browser-Warnung, SPAKE2, PWA                  | WebTransport mit Zertifikats-Hash, keine Warnung, **extern gehostete Startseite**                                                      | **+ / −** Ist hat die bessere Bedienung ohne Zertifikatswarnung. Dafür hängt es an einer fremden Domain (`*.chatgpt.site`), ohne die die Kopplung nicht startet. Für eine App mit Datenschutzversprechen ist das ein heikler Abhängigkeitspunkt.                      |
| Handy-Client                     | Dieselbe React-App mit eingeschränkten Routen                                 | Eigene kleine App (`frontend/lan`)                                                                                                     | **~** Getrennt ist sicherer (kleine Angriffsfläche), die Funktionen laufen aber doppelt.                                                                                                                                                                              |
| i18n                             | Lingui, Deutsch zuerst                                                        | Deutsch hart kodiert                                                                                                                   | **~** Nur relevant, wenn andere Sprachen geplant sind.                                                                                                                                                                                                                |
| Paketierung Linux                | Ein `.deb` auf 22.04-Basis                                                    | Drei `.deb` mit System-Python und vendorten Wheels                                                                                     | **−** Gebunden an die System-Python-Version jeder LTS. Ein eingebettetes Python (python-build-standalone) würde ein Paket ermöglichen.                                                                                                                                |
| Signierung und Update            | Signierter Installer, minisign                                                | Unsigniert, SHA-256 aus demselben Release                                                                                              | **−** Eine Prüfsumme neben dem Download schützt nicht vor einem kompromittierten Release.                                                                                                                                                                             |
| Modelllizenz                     | Lizenz-Gate vor dem Release                                                   | InsightFace `buffalo_l` (SCRFD und ArcFace) wird zur Laufzeit geladen                                                                  | **−** Die vortrainierten InsightFace-Modelle sind laut ihren Bedingungen nur für nichtkommerzielle Forschung freigegeben. Die Rechtslage für eine öffentlich verteilte App ist zu klären.                                                                             |
| Tests                            | vitest, Playwright Test, Kill-9-Tests, Perf-Gate mit 500.000 Fotos, ML-Korpus | Rund 1.150 Backend-Tests, `node --test` mit eigenem TS-Loader, Playwright-Skripte ohne Runner, Benchmark-Skripte                       | **~** Sehr gute Abdeckung bei Nebenläufigkeit und Wiederherstellung. Eine Messlatte für Qualität und Skalierung fehlt als CI-Gate.                                                                                                                                    |
| Codeschnitt                      | Bounded Contexts, Domäne ohne I/O                                             | `app.py` und `storage.py` als God-Module, Router nur teilweise ausgelagert                                                             | **−**                                                                                                                                                                                                                                                                 |

---

## 5. Review: Was ist suboptimal, was übernehmen?

### Gesamturteil

Ein Neuschreiben lohnt sich **nicht**. Die fachlich schwierigen Teile sind tief durchdacht und getestet: Wiederaufnahme, Datensicherheit, SMB-Semantik und die Prüfabläufe für Gesichter. Die Neuplanung kommt beim SMB-Abgleich, bei SSE, bei der Trennung von Ort und Inhalt und beim Offline-Grundsatz unabhängig zu denselben Lösungen. Das spricht für die bestehenden Entscheidungen. Der Leistungsengpass liegt in ONNX Runtime und nicht in Python. Ein Wechsel auf Rust oder Electron würde Monate kosten, ohne messbar etwas für Nutzer zu bringen.

Die Unterschiede liegen vor allem in **strukturellen Leitplanken**, die eine Neuplanung von Anfang an setzt und die eine organisch gewachsene Codebasis nachträglich einziehen muss. Sie lassen sich schrittweise übernehmen.

### Wo die Neuplanung schlechter ist als der Ist-Stand

- **LAN ohne Zertifikatswarnung.** WebTransport mit Zertifikats-Hash ist für Laien deutlich besser als die Browser-Warnung der Neuplanung.
- **SMB-Robustheit.** Leases ohne Uhrensynchronisation, Read-back-Prüfung und ein Kindprozess gegen hängende Handles gehen über den Plan hinaus. Last-Writer-Wins für Namen (Plan) ist schwächer als das Ist-Prinzip „Namen werden nie automatisch zusammengeführt“.
- **Kleiner Abhängigkeitsumfang.** Vier Laufzeitpakete im Frontend sind ein echter Vorteil für die Wartung durch eine Person.
- **Zwei Bildmodelle.** Die leichte Ähnlichkeitssuche ohne Pflicht-Download ist eine bewusste und gute Produktentscheidung.

### Empfehlungen nach Priorität

**P1: geringer Aufwand, großer Nutzen**

1. **Modelllizenzen klären.** Die Nutzungsbedingungen von InsightFace `buffalo_l` für die öffentliche Verteilung prüfen und dokumentieren. Falls nötig, ein lizenzklares Ersatzmodell evaluieren. Das ist rechtlich der größte Einzelrisikopunkt und setzt Punkt 3 voraus.
2. **Schema-Versionierung einführen.** `PRAGMA user_version` in `database.sqlite` mit nummerierten Migrationsschritten. Vor jeder Migration automatisch `VACUUM INTO` als Rückrollkopie. Die heutigen idempotenten Prüfungen werden zu Migration 1. Ältere Apps verweigern neuere Datenbanken.
3. **Modellfingerabdruck je Embedding.** Eine Spalte mit Modell und Vorverarbeitung (die Kennung `_SHARED_PREPROCESSING_VERSION` existiert bereits) für Gesichter und Indexvektoren. Erst damit lassen sich Modelle wechseln, CPU und GPU vergleichen und Vektoren im Sync verwenden.
4. **TS-Client aus OpenAPI generieren.** FastAPI erzeugt das Schema schon. Eine Generierung (z. B. `openapi-typescript`) plus ein CI-Diff ersetzt die handgepflegten Typen in `api.ts` und fängt Vertragsbrüche zwischen Backend und Frontend ab.
5. **LAN-Startseite unabhängig machen.** Die Startseite unter einer eigenen, dokumentierten Domain hosten (z. B. GitHub Pages des Projekts), mit fest gepinnten Assets und in der App angezeigter Herkunft. Alternativ zusätzlich eine lokale Ausweichseite mit Zertifikatswarnung anbieten.

**P2: mittlerer Aufwand, schrittweise**

6. **`app.py` und `storage.py` nach Bounded Contexts zerlegen.** Dabei das Router-Factory-Muster aus `backend/api/` fortführen: `people`, `grouping`, `library`, `search`, `rename`, `backup` und `jobs` je mit Router, Service und Repository. Pro Kontext eine kurze `AGENTS.md` mit Invarianten. Das hilft besonders den KI-Agenten, die sonst Dateien mit 5.000 bis 6.000 Zeilen lesen müssen.
7. **Einen Ereignislog für Nutzerentscheidungen schaffen.** Die drei Undo-Mechanismen auf ein gemeinsames Format mit Undo-Gruppe, Geräte-ID und Zeitstempel zurückführen. Mittelfristig kann das Sync-Journal darauf aufsetzen, statt Entscheidungen separat zu erfassen. Zugleich Must-Link und Cannot-Link als ausdrückliche, persistente Entscheidungen modellieren, nicht nur als Clusterzustand.
8. **Serverzustand im Frontend.** TanStack Query (oder ein schlanker eigener Cache mit Query-Keys) statt verstreuter `invalidate…()`-Aufrufe, gekoppelt an die SSE-Topics. Danach lassen sich `ClusterPage.tsx` und `PeoplePage.tsx` entlang ihrer Teilansichten zerlegen.
9. **ML-Qualitäts-Gate.** Aus `scripts/benchmark-face-clustering.py` und den Fällen in `face-clustering-hard-cases.md` einen festen, lizenzsauberen Korpus mit BCubed-F1, Vorschlagspräzision und Fehlzuordnungsrate machen. CI meldet Verschlechterungen. Neue Heuristiken müssen ihren Nutzen dort belegen.
10. **Prozessisolation für Dekodierung und Inferenz.** Diese Arbeit in einen überwachten Workerprozess auslagern. Dateien, die wiederholt Abstürze auslösen, als „problematisch“ markieren, statt den Import erneut abstürzen zu lassen. Die GPU-Diagnose zeigt, dass das Muster bereits funktioniert.

**P3: messen, dann entscheiden**

11. **Dateinamensuche mit 100.000 bis 500.000 Fotos messen.** Liegt p95 über dem Ziel, eine FTS5-Trigram-Tabelle einführen.
12. **Vorschau-Cache unter Windows mit großen Bibliotheken messen.** Dazu Anzahl der Dateien, Defender-Last und Speicherplatz. Erst dann über WebP und Pack-Dateien entscheiden.
13. **Linux-Paketierung mit eingebettetem Python.** Ein `.deb` statt drei, unabhängig von der System-Python-Version.
14. **Signierung.** Windows-Installer signieren und Update-Pakete zusätzlich zur SHA-256 signieren (z. B. minisign), mit einem öffentlichen Schlüssel, der in der App eingebettet ist.
15. **Karte.** In einem Spike MapLibre mit PMTiles unter WebKitGTK (Ubuntu 22.04) testen. Läuft es stabil, könnte ein großer Teil des eigenen Kachel- und Druckcodes entfallen und Offline-Straßendetails würden möglich. Läuft es nicht stabil, ist die eigene Lösung bestätigt.
16. **Frontend-Tests** auf vitest und `@playwright/test` umstellen, statt `node --test` mit eigenem Loader und Skripten, die einen externen `NODE_PATH` brauchen.

### Bewusst nicht übernehmen

- **Neuschreiben in Rust:** kein gemessener Engpass, hohes Risiko.
- **Wechsel zu Electron:** nur bei nachgewiesenen WebKitGTK-Problemen (siehe Punkt 15).
- **Last-Writer-Wins für Namen im Sync:** Die Ist-Regel ist sicherer.
- **Eine Ähnlichkeitssuche nur über SigLIP:** Der Pflicht-Download würde die Einstiegshürde erhöhen.
- **i18n-Framework:** erst, wenn eine zweite Sprache konkret geplant ist.

### Unsicherheiten dieses Reviews

- Die Architekturangaben stammen aus gezielten Stichproben und den Berichten zweier Analyse-Agenten, nicht aus einer vollständigen Lektüre aller Module.
- Reiseerkennung, Fotobuch-Renderer und der vollständige Sync-Protokollcode wurden nur oberflächlich verglichen.
- Die Lizenzbewertung zu InsightFace beruht auf den öffentlich bekannten Bedingungen der Modellgewichte und ist keine Rechtsberatung.
- Die Skalierungsaussagen in P3 sind Hypothesen, die erst eine Messung bestätigt.

---

## Nachtrag: Prüfung am Code

Eine anschließende Prüfung am Code hat einige Aussagen dieses Reviews korrigiert:

- **Undo:** Es gibt zwei Undo-Mechanismen, nicht drei.
- **Menschliche Entscheidungen:** Sie sind ausdrücklich gespeichert, unter anderem Cannot-Link, „nicht diese Person“ und Referenzen.
- **OpenAPI-Client:** Ein generierter Client bringt ohne Antwortmodelle wenig.
- **Linux-Paketierung:** Ein einzelnes `.deb` ist wegen PyGObject nicht realistisch.

Bestätigt und geschärft wurden fünf Punkte:

- fehlende Schema-Versionierung, ohne Schutz vor Downgrades
- nicht gespeicherter Modellfingerabdruck und fehlende Prüfsummen für die Gesichtsmodelle
- kein Schutz vor Dateien, die immer wieder zum Absturz führen
- Dateinamensuche, die ohne Index jede Zeile über eine Python-Funktion abgleicht
- die extern gehostete LAN-Startseite

Die Bewertung und der daraus abgeleitete Änderungsplan stehen in [Architektur-Härtung](../plans/architecture-hardening.md).
