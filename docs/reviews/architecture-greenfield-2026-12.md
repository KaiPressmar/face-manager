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

| Bereich | Use Cases |
| --- | --- |
| **A. Bibliothek und Import** | Mehrere Ordner per Dialog oder Drag and Drop importieren. Fotos schon während des Imports ansehen. Importe pausieren, fortsetzen und nach einem Absturz wieder aufnehmen. Überwachte Ordner mit automatischem Import. Fehlende Datenträger erkennen, warten und erneut prüfen. Verschobene Ordner per Inhaltsabgleich neu verknüpfen. Dubletten erkennen. Nicht unterstützte und defekte Dateien melden. Vorschau-Speicher mit einstellbarem Budget. Bereinigung mit Vorschau der Auswirkungen. |
| **B. Fotos ansehen und finden** | Virtuelle Galerie mit Live-Suche nach Dateiname und Ordner sowie Filtern nach Personen, Ordnern, Zeitraum, Alben und Favoriten. Gespeicherte Filter. Vollbildgalerie mit progressivem Laden. Zwei Fotos mit gekoppeltem Zoom vergleichen. Mehrfachauswahl, Kontextmenü, Favoriten und Alben. Ähnlichkeitssuche mit einem fremden Bild oder von einem Foto aus. Semantische Textsuche mit einem optionalen Modellpaket. Zurück und Vorwärts mit Filter-, Auswahl- und Scrollzustand. |
| **C. Gesichter und Personen** | Erkennung und Embeddings auf CPU oder GPU mit Ausweichbetrieb. Inkrementelles Clustering. Gruppen benennen, aussortieren und trennen. Vorschläge einzeln oder gesammelt bestätigen, mit Widerspruchserkennung. Personenprofile mit strukturiertem Namensmodell und Kurznamen. Personen zusammenführen. Auffällige Zuordnungen, die im Leerlauf berechnet werden. Referenzgesichter, Teilgruppenvergleich und schwache Zweiergruppen. Gesichter manuell markieren. Undo und Redo. Archiv für unbekannte Personen und Fehlerkennungen. |
| **D. Karte, Reisen und Fotobuch** | Offline-Weltkarte in drei Stilen, optional mit Online-Details. Filter nach Bereich, Ort, Jahr und Zeitraum. Stoppverlauf und wiederkehrende Besuche. Fotos ohne GPS zeitlich zuordnen. Automatische Reiseerkennung und Reisealben. Fotobuch-Editor mit Formaten, Layouts, Doppelseite mit Falzzone, Stoppkorrekturen und Export als PNG oder ZIP in Druckauflösung. Entwürfe im Album. |
| **E. Dateien umbenennen** | Personennamen in Dateinamen schreiben, mit wählbarer Namensform. Früher angehängte Namensblöcke erkennen und ersetzen. Absturzsicher mit Wiederaufnahme. |
| **F. Daten und Betrieb** | Sicherung und Wiederherstellung mit Vorschau und Rückrollkopie. Aktivitätenzentrale. Drosselung und Beschleunigung im Leerlauf. Updates mit deutschen Versionshinweisen. Darstellung mit Akzentfarbe. Kontexthilfe und interaktive Rundtour. Anzeige der Hardware, auf der die Erkennung läuft. |
| **G. Mehrere Geräte** | Gemeinsamer SMB-Ordner für den Abgleich von Zuordnungen mit Konfliktprüfung (Vorschau). WLAN-Zugriff über QR-Code und Code-Vergleich mit direkter, verschlüsselter Verbindung im Heimnetz. |

### Nichtfunktionale Anforderungen

- Datenschutz und Offline-Betrieb
- Robustheit: kein Datenverlust, wiederaufnehmbare Langläufer, beschädigte Datenbanken reparierbar
- Flüssiges Arbeiten mit mehr als 100.000 Fotos
- Ein Installer pro Plattform mit Update-Funktion
- Barrierearmut, Tastaturbedienung, schmale Fenster, helles und dunkles Design
- Wartbarkeit durch eine Person mit Agenten

---

## 2. Heutige Architektur (Ist)

| Schicht | Umsetzung |
| --- | --- |
| Desktop-Hülle | **pywebview** (WebView2 unter Windows, WebKitGTK unter Ubuntu). Das Python-Backend liefert die gebaute Oberfläche aus. |
| Backend | **Python 3.12, FastAPI, uvicorn**, etwa 47.000 Zeilen. Rohes `sqlite3` ohne ORM. |
| Frontend | **React 18, TypeScript, Vite**, etwa 27.500 Zeilen. Kein Router, keine Bibliothek für Serverzustand, kein Styling-Framework, kein i18n. Laufzeitabhängigkeiten sind nur `react`, `react-dom`, `react-masonry-css` und `qrcode-generator`. |
| Datenhaltung | **SQLite im WAL-Modus** (`database.sqlite`) mit Erkennung und Quarantäne bei Beschädigung. Weitere SQLite-Dateien für Visual- und Semantik-Index, UI-Einstellungen, Fehlerprotokoll und Sync-Journal. Migrationen ohne Versionsnummer: `CREATE TABLE IF NOT EXISTS` plus `PRAGMA table_info`- und `ALTER`-Schritte (`backend/db/schema.py`). |
| Foto-Identität | Pfad als `UNIQUE`-Schlüssel der Tabelle `image`, dazu `content_hash` (SHA-256) und `visual_hash` (Pixel-Hash). |
| ML | **onnxruntime** (CUDA, OpenVINO, CPU). InsightFace `buffalo_l` (SCRFD `det_10g` und ArcFace `w600k_r50`, 512-d). SigLIP2 als int8-ONNX für die Inhaltssuche, MobileNetV2 für die Bildähnlichkeit. Laut Profil fallen 98,8 % der Erkennungszeit in ONNX Runtime (`docs/reviews/desktop-performance.md`). |
| Clustering | Eigene schwellwertbasierte Verknüpfung mit **hnswlib** als Nachbarsuche und vielen Heuristiken: Aufnahme-Evidenz, Zeugen, Konsolidierung, Aufteilung, automatische Schwellwertwahl (`backend/models/clustering.py`, 1.224 Zeilen). |
| Vektorsuche (Fotos) | Brute-Force-Ranking in Batches über Vektoren in SQLite (`services/visual_search.py`). |
| Hintergrundarbeit | **Threads** mit ThreadPoolExecutor, Semaphore und Condition-basierter Pause und Abbruch (`task_control.py`). Importjobs liegen in SQLite. Eigene Queues für Autoclustering, Leerlauf-Clustering, Vorschläge, Auffälligkeiten und Indizes. Nur die SMB-Ein- und Ausgabe läuft in einem Kindprozess. |
| UI-Push | **Server-Sent Events** mit Topics und zusammengefassten Zustandsständen (`services/events.py`, `frontend/src/utils/events.ts`). |
| Undo | Drei getrennte Mechanismen: Trigger-basierte `face_action_history`, Journal für die Archivreparatur und ein eigener Undo für die Zuordnungsprüfung. |
| SMB-Abgleich | Etwa 17 Module mit rund 7.000 Zeilen. Ereignis-Batches pro Erzeuger mit atomarem Verzeichnis-Rename, Leases, Branch-Entscheidungen und explizitem Konfliktauflösungs-Ereignis. Abgeschaltet hinter einem Vorschau-Flag. |
| Karte und Fotobuch | Selbst gebaute Weltkarte (Grenzen- und Relief-Daten, eigener Raster- und Straßenkachel-Code) und eigener Canvas-Renderer für das Fotobuch (`MapAlbumArtwork.ts`). Keine Kartenbibliothek. |
| LAN | **WebTransport über HTTP/3** (aioquic) mit selbstsigniertem, gepinntem Zertifikat. Kopplung über Einladungstoken und Freigabe am Desktop. Die Startseite für das Handy wird extern gehostet. |
| Paketierung | Windows: PyInstaller (onedir) und Inno Setup, unsigniert. Ubuntu: `.deb` pro LTS-Version mit vendorten pip-Paketen auf dem System-Python. Updates werden aus der App geladen und mit dem Installer oder `apt` im Terminal installiert. |
| Qualitätssicherung | Etwa 110 Testdateien für das Backend (rund 1.150 Tests), 42 Testdateien und Abläufe für das Frontend (`node --test` und Playwright-Skripte), umfangreiche CI- und Release-Pipeline. |

**Strukturelle Schwerpunkte.** `backend/app.py` (5.214 Zeilen, etwa 126 Routen, globale Locks und Zustände) und `backend/services/storage.py` (6.378 Zeilen, Datenzugriff und Fachlogik) sind God-Module. Im Frontend gilt das für `ClusterPage.tsx` (2.617 Zeilen, 38 `useState`), `utils/api.ts` (2.102 Zeilen, handgeschriebene Typen) sowie `global.css` und `neon.css` mit zusammen 5.700 Zeilen.

<!-- PLAN -->
