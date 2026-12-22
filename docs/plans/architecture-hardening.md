# Architektur-Härtung: Review der Erkenntnisse und Änderungsplan

Stand 9. Dezember 2026 · Quellstand v0.27.0 (`1086a06`) · Grundlage: [Architektur-Review](../reviews/architecture-greenfield-2026-12.md)

Das Architektur-Review hat den Ist-Stand mit einer unabhängigen Neuplanung verglichen. Für dieses Dokument wurden alle Empfehlungen daraus noch einmal gezielt am Code geprüft. Teil 1 bewertet, welche Erkenntnisse halten. Teil 2 ist der konkrete Änderungsplan.

---

## 1. Review der Erkenntnisse

### Bestätigt und geschärft

| Erkenntnis                                     | Befund im Code                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 | Folge für den Plan                                                                                                                                                                |
| ---------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Keine Schema-Versionierung**                 | `init_db()` (`backend/db/schema.py:1258`) ruft beim Start `_initialize_schema()` auf: etwa 26 idempotente `PRAGMA table_info`- und `ALTER`-Prüfungen, dazu datenverändernde Schritte (`_migrate_legacy_faces`, `_migrate_image_locations` mit Dublettenzusammenführung, `_repair_person_name_duplicates`). Vor diesen Schritten gibt es **keine Sicherungskopie**. Ein **älterer Stand öffnet eine neuere Bibliothek ohne Warnung**. Neuere Trigger feuern dabei weiter. Eine Wiederherstellung (`validate_database_file`, `app.py:296`) lehnt Sicherungen aus einer neueren Version nicht ab. | Wichtiger als bisher eingeschätzt: Ein Downgrade nach einem fehlgeschlagenen Update oder das Einspielen einer neueren Sicherung kann die Bibliothek beschädigen. **Priorität 1.** |
| **Kein Modellfingerabdruck an den Embeddings** | `face.embedding` ist float32, 512-d. Ein Fingerabdruck aus Gewichten und Vorverarbeitung wird zwar berechnet (`face_model.py:455-505`), aber nur für den SMB-Abgleich genutzt und nicht gespeichert. Ändert sich das Modell, mischen sich alte und neue Vektoren stillschweigend.                                                                                                                                                                                                                                                                                                              | **Priorität 1**, weil ein Modellwechsel (Lizenz, Qualität) sonst nicht sicher möglich ist.                                                                                        |
| **Modelle: Lizenz und Herkunft**               | `ensure_available("models", "buffalo_l")` (`face_model.py:325`) lädt über die InsightFace-Bibliothek. Das Repo pinnt **keine Prüfsumme** der heruntergeladenen Gewichte. Es gibt keine `LICENSE`-Datei im Repo und keine Drittanbieterhinweise. Nur SigLIP und MobileNetV2 haben Lizenzangaben.                                                                                                                                                                                                                                                                                                | Zwei getrennte Punkte: **Integrität** (technisch lösbar) und **Lizenz** (Entscheidung des Maintainers).                                                                           |
| **Absturz bei defekten Dateien**               | Dekodierung (Pillow) und Inferenz (ONNX) laufen in Threads im Hauptprozess (`pipeline.py:295-328`, `516`). Abgefangen werden nur Python-Ausnahmen. Beim Start setzt `import_queue.py:471-504` Jobs fort, **ohne zu wissen, welche Datei gerade in Arbeit war**. Bringt eine Datei den Prozess nativ zum Absturz, stürzt er beim Fortsetzen voraussichtlich wieder ab (abgeleitet).                                                                                                                                                                                                             | Ein günstiger Schutz ist eine Markierung für die laufende Datei. Workerprozesse sind erst der zweite Schritt.                                                                     |
| **Dateinamensuche skaliert nicht**             | `_matching_images_cte` (`storage.py:1664-1700`) ruft pro Zeile zweimal die Python-UDF `photo_search_key` auf (`storage.py:1976`). Kein Index kann helfen. Es gibt keinen Skalierungstest für die Suche.                                                                                                                                                                                                                                                                                                                                                                                        | Vorberechnete Suchschlüssel und ein Benchmark.                                                                                                                                    |
| **God-Module**                                 | `app.py` hat etwa 125 Routen, `storage.py` lässt sich klar in Fachbereiche schneiden. Die Tests greifen auf **124 private Namen** in `storage` zu und patchen etwa **135-mal** `storage.*`.                                                                                                                                                                                                                                                                                                                                                                                                    | Zerlegung ist machbar, aber nur schrittweise pro Fachbereich, mit Umstellung der Patch-Ziele im selben PR.                                                                        |
| **LAN-Startseite extern**                      | `_BOOTSTRAP` ist fest codiert (`lan_access.py:38`). Für die Startseite gibt es **keinen Deploy-Workflow** (vermutlich manuell gepflegt). Laut Plan (`wlan-browser-access.md:65`) ist die externe Seite eine bewusste Produktentscheidung, ein Hosting-Vergleich fehlt.                                                                                                                                                                                                                                                                                                                         | Hosting über die CI des Projekts. Die Wahl des Hosts trifft der Maintainer.                                                                                                       |
| **Updates nur mit Prüfsumme**                  | `update_manager.py` prüft Release-URL, Host und SHA-256 aus demselben Release. Es gibt keinen Signaturschlüssel. `build-release.ps1` hat `-RequireSigned`, die CI nutzt es aber nicht.                                                                                                                                                                                                                                                                                                                                                                                                         | Signatur mit eingebettetem öffentlichem Schlüssel. Authenticode braucht ein Zertifikat (Entscheidung zu den Kosten).                                                              |

### Korrigiert

| Ursprüngliche Aussage                                      | Tatsächlicher Befund                                                                                                                                                                                                                                                                           | Neue Bewertung                                                                                                                                                                      |
| ---------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| „Drei Undo-Mechanismen“                                    | Es gibt **zwei** Speichermechanismen: `face_action_history` mit Triggern und Vorher-/Nachher-Zustand, und `archive_repair` mit Batch-Journal. Das Undo der Zuordnungsprüfung (`app.py:3724`) ist nur ein zweiter Einstieg in `archive_repair`.                                                 | Ein gemeinsames Ereignislog lohnt sich nicht. Die eigentliche Lücke ist die **Abdeckung**: Umbenennen, Zusammenführen und Löschen von Personen lassen sich nicht rückgängig machen. |
| „Mensch gegen Algorithmus ist nur eine Konvention“         | Menschliche Entscheidungen sind ausdrücklich gespeichert: `face_person_rejection` (nicht diese Person), `face_pair_separation` (Cannot-Link), `face_pair_confirmation`, `face_assignment_metadata` (Herkunft, Referenz) und Dismissal-Tabellen. Re-Clustering berührt nur Cluster ohne Person. | Strukturell solide. **Kein Umbau.**                                                                                                                                                 |
| „OpenAPI-Client generieren, schnell zu beheben“            | **Keine** der etwa 171 Routen hat `response_model`. Die Antworten sind untypisierte Dicts. Ein generierter Client typisiert nur Pfade und Request-Bodies und ersetzt kaum etwas von `api.ts`.                                                                                                  | Herabgestuft. Antwortmodelle nur bei ausgelagerten Routern schrittweise einführen. Kurzfristig den Fehlerpfad in `api.ts` vereinheitlichen.                                         |
| „Ein `.deb` mit eingebettetem Python“                      | Die drei Pakete gibt es nicht nur wegen der Python-ABI. pywebview mit GTK braucht PyGObject gegen die GTK- und WebKit-Bibliotheken des Systems (`launch.py`, `bundle.py:76-125`).                                                                                                              | **Gestrichen.**                                                                                                                                                                     |
| „Must-Link und Cannot-Link als Entscheidungen modellieren“ | Bereits vorhanden (siehe oben).                                                                                                                                                                                                                                                                | **Gestrichen.**                                                                                                                                                                     |

### Unverändert offen, nicht im Plan

- **Rust, Electron, MapLibre:** Es gibt keinen gemessenen Bedarf. Ein MapLibre-Spike bleibt optional.
- **i18n:** Eine zweite Sprache ist nicht geplant.
- **WebP und Pack-Dateien für Vorschauen:** erst nach einer Messung unter Windows.

---

## 2. Änderungsplan

Jeder Arbeitsschritt ist ein eigener PR in `develop` und folgt `CONTRIBUTING.md`. Pro Schritt ist die Changelog-Klasse nach `AGENTS.md` angegeben. Aufwand: S = bis 1 Tag, M = 2–4 Tage, L = über eine Woche.

### Phase 1: Datensicherheit (nächstes Release)

#### A1 Schema-Version, Sicherung vor Migration, Schutz vor Downgrade (M)

- **Datenbankversion:** `PRAGMA user_version` in `database.sqlite`.
  - Version 1 bedeutet: Der heutige Ablauf von `_initialize_schema()` ist durchgelaufen.
  - Neue Schritte stehen als nummerierte Liste `MIGRATIONS = [(2, fn), …]` in einem neuen Modul `backend/db/migrations.py`.
  - Jeder Schritt läuft in einer Transaktion und setzt `user_version` im selben Commit.
- **Ablauf in `init_db()`:**
  1. Version lesen.
  2. Ist sie **höher als unterstützt**, nicht öffnen. Stattdessen den bestehenden Zustand `library_recovery_required` (503) mit dem neuen Grund `library_newer_than_app` melden. Die Oberfläche zeigt einen Hinweis mit Updatemöglichkeit und dem Pfad der Bibliothek. `requiresLibraryRecovery` gibt es im Frontend bereits.
  3. Ist sie niedriger und die Datenbank nicht leer, vor dem ersten Schritt eine Kopie mit `snapshot_database_backup` (SQLite-Backup-API, `app.py:1901`) unter `pre-migration-backups/` anlegen. Davon die letzten 3 behalten.
  4. Danach die alten idempotenten Prüfungen als Migration 1 und anschließend die nummerierten Schritte ausführen.
- **Reparaturen trennen:** Was bei jedem Start läuft (`_repair_cluster_integrity`, `_reassign_zero_cluster_id`), heißt künftig „Integritätsprüfung“ und wird von den Migrationen getrennt aufgerufen.
- **Wiederherstellung:** `validate_database_file` lehnt Sicherungen mit höherer `user_version` mit einer verständlichen Meldung ab.
- **Tests** (neu `backend/tests/test_schema_versioning.py`):
  - neue Bibliothek bekommt die aktuelle Version
  - Altbestand ohne Version wird migriert und gesichert
  - zweiter Start erzeugt keine Kopie
  - zu neue Version wird abgelehnt
  - Sicherung aus einer neueren Version wird abgelehnt
  - Abbruch mitten in einem Schritt lässt die Version unverändert
- **Changelog:** gemischt. `Verbessert`: „Face Manager sichert deine Bibliothek vor einer Aktualisierung automatisch und schützt sie davor, von einer älteren Version geöffnet zu werden.“

#### A2 Modellherkunft prüfen und Embedding-Raum festhalten (M)

- **Prüfsummen der Gewichte:** SHA-256 von `det_10g.onnx` und `w600k_r50.onnx` als Konstanten in `face_model.py`. Die Hashes werden bereits berechnet (`face_model.py:470-505`). Bei Abweichung keine Analyse. Stattdessen eine Meldung unter **Aktivitäten → Hardware** mit **Modell erneut herunterladen**.
- **Embedding-Raum:**
  - `embedding_space` = Hash aus Gewichten und `_SHARED_PREPROCESSING_VERSION`, ohne Bibliotheksversionen, damit es bei Updates keine Fehlalarme gibt.
  - Der Wert wird als Spalte `face.embedding_space` gespeichert (Migration 2 aus A1). Altbestände werden einmalig mit dem aktuellen Raum befüllt, wenn die geprüften Gewichte übereinstimmen.
  - Clustering, Vorschläge und Zuordnungsprüfung vergleichen nur Vektoren desselben Raums.
  - Weicht der Raum ab, zeigt die App einen Hinweis. Die Neuberechnung im Hintergrund ist Schritt C3.
- **Tests:**
  - manipulierte Gewichte werden abgewiesen
  - gemischte Räume werden nie verglichen
  - Altbestand wird korrekt befüllt
- **Changelog:** `Verbessert`: „Face Manager prüft das heruntergeladene Gesichtsmodell und meldet beschädigte oder veränderte Modelldateien.“

#### A3 Datei markieren, die zum Absturz führt (S–M)

- **Markierung vor der Arbeit:** Vor Dekodierung und Erkennung trägt die Pipeline `image_location.id`, den Job und die Zeit in eine neue Tabelle `import_inflight` ein und löscht den Eintrag nach Abschluss. Für den Durchsatz geschieht das in derselben Transaktion wie die bestehenden Schreibzugriffe pro Foto, wo möglich.
- **Beim Start:** Ein verbliebener Eintrag erhöht `crash_count`. Ab 2 überspringt der Import die Datei und meldet sie über den vorhandenen Pfad `image_unreadable` mit dem neuen Grund „Analyse abgebrochen“. Sie erscheint unter **Betroffene Pfade ansehen** und lässt sich dort gezielt erneut prüfen (`import_queue.py:1060`).
- **Tests:**
  - Startsimulation mit verbliebener Markierung
  - beim zweiten Mal wird die Datei übersprungen und gemeldet
  - normaler Import hinterlässt keine Markierungen
- **Changelog:** `Behoben`: „Ein Foto, das die Analyse wiederholt abbrechen lässt, blockiert den Import nicht mehr. Es erscheint bei den betroffenen Pfaden.“

#### A4 Drittanbieterhinweise und Lizenzentscheidung (S plus Entscheidung)

- **Hinweisdatei:** `THIRD_PARTY_NOTICES.md` mit allen Modellen (InsightFace `buffalo_l`, SigLIP 2, MobileNetV2), Kartendaten und gebündelten Bibliotheken. `scripts/inventory-dependencies.py` liefert die Paketliste. In **Einstellungen → Updates** oder **Hilfe** wird darauf verlinkt.
- **Entscheidung des Maintainers:** Projektlizenz (`LICENSE` fehlt) und Umgang mit den InsightFace-Gewichten (Bedingungen prüfen lassen, weiter nutzen oder ersetzen). Ein Ersatz setzt A2 voraus und verwendet dann C3.
- **Changelog:** nur der In-App-Link als `Neu`, sonst intern.

### Phase 2: Wartbarkeit und Leistung

#### B1 Fachbereich Dateinamen aus den God-Modulen lösen (M)

- **Backend verschieben:**
  - `storage.py` etwa 5245–6337 (Kandidaten, Ausführung und Wiederaufnahme von Umbenennungen) nach `backend/services/filename_rename.py`.
  - Die 6 Routen `/api/image-renames` nach `backend/api/image_renames.py` im vorhandenen Router-Factory-Muster (`create_…_router(deps)`).
- **Keine stille Rückwärtskompatibilität:** Tests patchen das neue Modul direkt (die Patch-Ziele werden im selben PR umgestellt). `storage.py` exportiert nur noch die Namen weiter, die andere Produktionsmodule brauchen.
- **Modulgrenzen dokumentieren:** In `AGENTS.md` einen Abschnitt „Modulgrenzen“ ergänzen (neue Fachlogik nicht mehr in `storage.py` oder `app.py`).
- **Abnahme:** Kein Verhaltensunterschied, `./scripts/check-all.sh` grün, `storage.py` etwa 1.100 und `app.py` etwa 300 Zeilen kleiner.
- **Changelog:** intern.

#### B2 Vorberechnete Suchschlüssel für die Dateinamensuche (M)

- **Benchmark zuerst:** `backend/tests/test_search_performance.py` mit 200.000 synthetischen `image_location`-Zeilen. Gemessen wird p95 für Teilwort-, Ordner- und kombinierte Suchen. Ziel: unter 150 ms auf der CI-Maschine (als Bericht, das Gate erst nach Kalibrierung).
- **Neue Spalten:** `search_filename_key` und `search_path_key` (Migration 3 aus A1, Befüllung in Batches).
  - Die Schlüssel werden an allen Schreibstellen gepflegt: Import, Neu verknüpfen, Umbenennen, Pfadbereinigung.
  - Die Abfrage nutzt `instr(spalte, ?)` ohne UDF-Aufruf pro Zeile.
  - Eine Konsistenzprüfung im Test vergleicht Spalte und `_photo_search_key()`.
- **FTS5:** Nur wenn das Ziel danach nicht erreicht wird, eine FTS5-Tabelle mit Trigram-Tokenizer (SQLite ab 3.34, Ubuntu 22.04 hat 3.37).
- **Changelog:** `Verbessert`: „Die Suche nach Dateinamen und Ordnern reagiert in großen Bibliotheken schneller.“ Nur aufnehmen, wenn sich das messbar zeigt.

#### B3 Einheitlicher Fehlerpfad im Frontend-Client (S)

- **`requestJson<T>()`:** in `frontend/src/utils/api.ts` neben `apiFetch`. Ersetzt die etwa 66 Wiederholungen von `if (!res.ok) throw new Error(await readApiError(res))`. Die 3 direkten `fetch`-Aufrufe in `api.ts` und die in `visualSearchApi.ts` und `semanticSearchApi.ts` laufen dann über denselben Pfad, damit 409- und 503-Behandlung überall gilt.
- **Tests:** vorhandene `frontend/tests/*.test.cjs` und `npm run check`.
- **Changelog:** intern, außer es behebt sichtbar fehlende Fehlermeldungen in der Bildsuche. Dann `Behoben`.

#### B4 Personenvorschläge auslagern und Antworten typisieren (M)

- **Verschieben:** `storage.py` etwa 2682–3560 nach `backend/services/person_suggestions.py`, dazu die Routen `/api/person-suggestions` und `/api/review-suggestions` in einen eigenen Router.
- **Probe für Antwortmodelle:** Erstmals Pydantic-`response_model` für diese Routen. Daraus erzeugt `openapi-typescript` (Dev-Abhängigkeit) nur die Typen dieses Routers, und ein CI-Diff prüft sie. Nach diesem Schritt fällt die Entscheidung, ob das Muster für weitere Router gilt.
- **Changelog:** intern.

#### B5 Personen umbenennen und zusammenführen rückgängig machen (M)

- **Neue Aktionen:** `rename_person` und `merge_persons` mit Vorher- und Nachher-Zustand im vorhandenen `face_action_history`.
  - Zusammenführen speichert die betroffenen Face- und Cluster-IDs sowie Namen und Referenzen beider Personen.
  - Die Konfliktprüfung über Watch-Revisionen bleibt unverändert.
- **Entfernen einer Person:** zunächst nicht, wegen der vielen abhängigen Tabellen. Stattdessen bleibt die Vorschau verpflichtend.
- **Gemeinsame Bibliothek:** In der Vorschau mit gemeinsamer Bibliothek bleibt die Sperre wie bei den übrigen Aktionen.
- **Tests:**
  - Rückgängig und Wiederholen
  - Konflikt nach späterer Änderung
  - Rückgängig nach Import neuer Gesichter
- **Changelog:** `Neu`: „Umbenennen und Zusammenführen von Personen lässt sich im Änderungsverlauf rückgängig machen.“

#### B6 LAN-Startseite aus der Projekt-CI ausliefern (S–M, nach Entscheidung)

- **Entscheidung des Maintainers:** Host, zum Beispiel GitHub Pages des Repos.
- **Workflow `lan-start-page.yml`:**
  - Baut beim Release `dist-lan/lan` mit `npm --prefix frontend run build:lan` und veröffentlicht es.
  - Den SHA-256 des Bundles schreibt der Workflow in die Release-Assets, damit der Stand nachvollziehbar ist.
- **Konfiguration:** `_BOOTSTRAP` wird aus einer Konstante mit Umgebungs-Override für Tests gelesen. `test_lan_access.py:59` und der Link in der README ziehen mit.
- **Übergang:** Die alte Adresse bleibt verfügbar, bis die Mehrheit der Installationen aktualisiert ist.
- **Changelog:** nur wenn sich die angezeigte Adresse ändert. `Verbessert`: „Die Startseite für den WLAN-Zugriff wird direkt aus dem Face-Manager-Projekt bereitgestellt.“

### Phase 3: nach Messung oder Entscheidung

| Schritt                                                                                                                                                                                                                    | Auslöser                                                          |
| -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------- |
| **C1 Signierte Updates:** minisign-Signatur im Release-Workflow (geheimer Schlüssel als Secret), öffentlicher Schlüssel in `update_manager.py`, Prüfung vor der Installation. Optional Authenticode über `-RequireSigned`. | Entscheidung zum Schlüsselmanagement und zu den Zertifikatskosten |
| **C2 Workerprozess für Dekodierung und Inferenz:** baut auf A3 auf und nutzt das Muster aus `gpu_diagnostics.py`.                                                                                                          | A3 meldet im Feld wiederholt Abstürze                             |
| **C3 Neuberechnung der Embeddings im Hintergrund:** Gesichter mit fremdem `embedding_space` neu einbetten, bestätigte Zuordnungen bleiben über `face.id` erhalten.                                                         | Modellwechsel aus A4                                              |
| **C4 Qualitäts-Gate für das Clustering:** Aus `scripts/benchmark-face-clustering.py` und `face-clustering-hard-cases.md` wird ein CI-Job mit BCubed-F1 und Fehlzuordnungsrate.                                             | Ein lizenzsauberer, annotierter Korpus ist verfügbar              |
| **C5 Weitere Zerlegung:** Bildliste und Suche, Re-Clustering, Personenverzeichnis, jeweils wie B1 und B4.                                                                                                                  | B1 und B4 abgeschlossen                                           |
| **C6 Serverzustand im Frontend:** kleiner Hook `useApiResource(key, loader, { topics })`, der SSE-Topics an das Neuladen bindet. Pilot: `PeoplePage`.                                                                      | B3 abgeschlossen                                                  |
| **C7 Vorschau-Speicher unter Windows messen:** Dateizahl, Defender-Last, Speicherplatz.                                                                                                                                    | Bericht aus dem Feld oder Benchmark                               |

### Umsetzungsstand (Dezember 2026)

Phase 1 und 2 sind in `develop` (PR #258 und #259). Phase 3 wurde ohne laufende Kosten so umgesetzt:

| Schritt | Umsetzung                                                                                                                                                                                                                                                                                                                                                             | Offen                                                                                                                                                                                                        |
| ------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| C1      | Ed25519-Signaturen (`.sig`) über Asset-Name und SHA-256, geprüft vor Download und Installation (`services/update_signing.py`, `scripts/update-signing-key.py`). Der Release-Workflow signiert, sobald ein öffentlicher Schlüssel eingetragen ist, und erzeugt zusätzlich schlüssellose GitHub-Attestierungen.                                                         | Der Maintainer erzeugt einmalig den Schlüssel, setzt das Secret `UPDATE_SIGNING_KEY` und trägt den öffentlichen Schlüssel ein (`CONTRIBUTING.md`). Authenticode nur über die kostenlose SignPath Foundation. |
| C2      | Dekodierung in Hilfsprozessen mit Shared Memory ohne Kopie (`services/decode_workers.py`). Ein abstürzendes Foto wird einmal wiederholt und dann als `analysis_interrupted` übersprungen. Scheitern die Hilfsprozesse beim Start oder bei mehreren Fotos in Folge, dekodiert die App wie bisher selbst. Gemessen: Importdauer innerhalb der Messstreuung (etwa +3 %). | Die Inferenz bleibt im App-Prozess (ein GPU-Modell unter dem Slot-Budget); A3 schützt dort. Im gefrorenen Windows-Build noch nicht im Feld erprobt.                                                          |
| C3      | Hintergrund-Neuberechnung für Gesichter mit fremdem `embedding_space` (`services/embedding_refresh.py`), Zuordnung über IoU, menschliche Entscheidungen bleiben über `face.id` erhalten. Vergleiche schließen fremde Räume bis dahin aus (`services/comparable_embeddings.py`).                                                                                       | Greift erst bei einem Modellwechsel.                                                                                                                                                                         |
| C4      | CI-Schranke mit synthetischem, lizenzfreiem Embedding-Korpus über das Produktions-Clustering (BCubed-F1, Fehlzuordnungsrate; `scripts/check-clustering-quality.py`).                                                                                                                                                                                                  | Misst Regressionen des Verfahrens, nicht die Erkennungsqualität echter Gesichter.                                                                                                                            |
| C5      | `services/image_listing.py`, `services/person_directory.py`, `services/reclustering.py` mit Routern unter `backend/api/`. `storage.py` 4385 → etwa 2840 Zeilen.                                                                                                                                                                                                       | Dirty-Markierung und Inbox-Clustering bleiben wegen Importzyklen in `storage.py`.                                                                                                                            |
| C6      | `useApiResource` mit SSE-Topics; Pilot ist die Albenliste der Personenseite (`usePhotoAlbums`).                                                                                                                                                                                                                                                                       | Das Bildraster der Personenseite (Vorabladen, Scrollanker, Live-Aktualisierung) bleibt bewusst unverändert.                                                                                                  |
| C7      | `scripts/measure-preview-storage.py` misst Dateizahl, Platz auf dem Datenträger, Durchsatz und den Defender-Status im Windows-CI-Job.                                                                                                                                                                                                                                 | Entscheidung über WebP oder Pack-Dateien nach den ersten Messwerten.                                                                                                                                         |

### Reihenfolge und Abhängigkeiten

```text
A1 ──► A2 ──► (A4 Entscheidung) ──► C3
 │
 ├──► B2 (Migration 3)
A3 ──► C2
B1 ──► B4 ──► C5
B3 ──► C6
B5 (unabhängig)    B6 (nach Entscheidung)    C1 (nach Entscheidung)
```

A1 kommt zuerst, weil A2 und B2 Migrationen brauchen. A3, B1, B3 und B5 hängen nicht davon ab und können parallel laufen. Dabei gilt: pro Datei nur ein Schreiber. B1 und B4 berühren beide `storage.py` und `app.py` und laufen deshalb nacheinander.

### Entscheidungen des Maintainers

1. **Lizenz:** Projektlizenz und weiterer Umgang mit den InsightFace-Gewichten (A4).
2. **LAN-Startseite:** Host für die Startseite (B6).
3. **Signierung:** Schlüsselverwaltung für Update-Signaturen und gegebenenfalls Zertifikatskosten für die Windows-Signierung (C1).

### Bewusst nicht geplant

- **Neuschreiben oder Technologiewechsel:** Rust, Electron, ein einziges `.deb`.
- **Gemeinsames Ereignislog statt der beiden Undo-Mechanismen.**
- **Wechsel des Clustering-Verfahrens ohne Qualitäts-Gate.**
- **i18n und generierter API-Client für alle Routen auf einmal.**
