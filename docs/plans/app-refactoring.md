# Face Manager schrittweise refaktorieren

**Stand:** Dezember 2026. **Ziel:** Die Desktop- und Browser-App bleibt bedienbar und
kompatibel, während Code, Zustandsbesitz und Grenzen nachvollziehbarer werden.
Der [Backend-Review](../reviews/backend-architecture-2026-12.md) begründet die
Backend-Schnitte und enthält die Quellenrecherche. Dieser Plan ergänzt ihn um
Frontend, Desktop, LAN, Paketierung und Validierung. Er ersetzt keine
Produktentscheidungen aus den vorhandenen Fachplänen.

## Ziele und Grenzen

1. **Robustheit zuerst:** Import, Abbruch, Bibliothekswechsel und Wiederanlauf
   absichern. Verbesserungen nur als solche melden, wenn ein Test oder eine
   Messung den alten und neuen Zustand unterscheidet.
2. **Wartbarkeit messbar machen:** Für „Vorschlag übernehmen“, „Foto importieren“
   und „Sicherung wiederherstellen“ müssen Einstieg, Besitzer, Fehlerpfad und
   Transaktion direkt auffindbar sein. Erfolg ist nicht eine niedrige Zeilenzahl.
3. **Nicht nebenbei ändern:** Klassifizierung und Ranking, Vorschlags- und
   Medienrevisionen, manuelle Entscheidungen sowie Undo, Pfade/Hashes,
   Galerie-Reihenfolge, API-/SSE-Verträge, Tastaturabläufe, URLs,
   Paket-Entrypoints und ältere Bibliotheken bleiben kompatibel. Ein gewünschter
   Produktwechsel bekommt einen eigenen PR mit eigenem Vorher-/Nachher-Test.
4. **Stack beibehalten:** FastAPI, SQLite/WAL lokal, React/TypeScript/Vite,
   pywebview und bestehende Build-/Testwerkzeuge. Kein Microservice-, ORM-,
   State-Framework- oder CSS-Framework-Wechsel. Keine neue Modellverteilung.
   Abstraktionen nur für nachweislich geteilte, gleichartige Verträge.

## Abhängigkeiten und Integrationsreihenfolge

- Laufende Arbeiten zu [Connected Workspaces](https://github.com/KaiPressmar/face-manager/pull/328)
  und [SigLIP/Lizenzen](https://github.com/KaiPressmar/face-manager/pull/329) landen
  vor dem ersten Refactoring-Merge. Vor dem Merge auf deren endgültigen Stand
  abgleichen und volle Checks auf dem daraus entstandenen PR-Head abwarten.
  Nicht deren Fortschrittsanzeige, Unterordner-Ausschlüsse oder Lizenzhunks
  erneut implementieren. In der isolierten Branch bleiben die anderen lokalen
  Änderungen unangetastet.
- Connected Workspaces ändert u. a. Vorschlagsstatus, Quellenausschlüsse und
  Modelltransferstatus. Quellenfilter müssen in Scan, gezieltem Wiederholen,
  automatischer Inventur und Neuverknüpfung übereinstimmen. Nummerierte
  Bibliotheksmigrationen werden nicht überschrieben oder rückwirkend geändert.
- Connected Workspaces besitzt die gemeinsame Anzeige für Download und
  ZIP-Installation; der separate SigLIP-/Lizenz-PR liefert keinen zweiten
  Fortschrittsendpunkt. Der refaktorierte Code übernimmt den gemergten Statusvertrag
  für Download/ZIP. Vorgangs-ID, Phase, Fehler/Retry, verifizierter Modelltausch
  und „Installation ist nicht Aktivierung“ gehören zur Abnahme.
- Die schon bearbeiteten Cursor-, Regroup-Abbruch-, Galerie- und
  Review-Auswahlfälle als Charakterisierung verwenden, sobald sie auf der
  Zielbasis vorhanden sind. Bis dahin im Backlog als abhängige Änderungen
  markieren, nicht als fehlende Architektur.
- [Architektur-Härtung](architecture-hardening.md), [Bildverarbeitung](photo-processing-refactor.md),
  [Native Desktop-Abläufe](native-desktop-workflows.md) und
  [WLAN-Browserzugriff](wlan-browser-access.md) beschreiben bereits erreichte
  Grenzen. Für [Design und Layout](app-design-and-layout.md) und
  [Aktivitäten](activities-across-app.md) gelten die jeweiligen Produktpläne;
  das Refactoring liefert ihre technischen Voraussetzungen, kein konkurrierendes UI.

## Umsetzungsstand der Bibliotheksgrenze

Der neutrale Bibliotheksepochendienst und die Verbindungs-/Recovery-Grenze sind bereits im Einsatz.
Der HTTP-Endpunkt zur Wiederherstellung delegiert den Anwendungsfall an
[library_restore.py](../../backend/services/library_restore.py). Der App-Lifespan besitzt weiterhin die
Recovery-Task; die Warte- und Sperrlogik liegt in
[library_worker_start.py](../../backend/services/library_worker_start.py).
Die Reihenfolge der bestehenden Worker und der Wiederherstellungsvertrag bleiben gleich.

Dies ist noch keine instanzgebundene Worker-Verwaltung. Die übrigen
Fachgrenzen sowie ihre nativen Abnahmen folgen der Reihenfolge unten.

## Auslieferbare Arbeitspakete

Jede Zeile ist eine Abfolge kleiner, für sich veröffentlichbarer PRs. Innerhalb
eines Pakets zuerst Tests/Vertrag, dann Umzug, dann optionale Verbesserung;
kritische Pakete nicht großflächig parallel verschieben.

| Reihenfolge                                      | Abarbeitung und Eigentümer                                                                                                                                                                                                                                                                                                                                                                                                                                    | Abnahme vor dem nächsten abhängigen PR                                                                                                                                                                                                                                     |
| ------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **0 · Basis und erster Import-Schnitt**          | Dieser PR: Architekturplan versionieren. Beim Import und der Hilfe für geteilte Bibliotheken die tatsächlich erworbene Analyse-Kapazität bis zur Freigabe mitführen. Keine Änderung der Kapazitätspolitik. Danach je Releasebasis Verträge, Datenbankbesitzer, Cold-/Warm-Läufe und Browserabläufe erfassen.                                                                                                                                                  | Deterministischer Test tauscht die Kapazität, während ein Import seinen Platz hält. Alter und neuer Platz bleiben konsistent. Normaler Import, Pause, Abbruch, Retry und Quellenfilter laufen weiter.                                                                      |
| **1 · Bibliothek, Recovery und Worker-Laufzeit** | Neutrale Bibliotheksidentität aus Personenvorschlägen lösen. SQL-Verbindungsfabrik von Schema, Migration und expliziter Recovery trennen. Bibliothekswechsel und Restore aus HTTP herausziehen. Dann Start, Shutdown und Worker-Koordination instanzgebunden machen; alte Startbefehle bleiben Einstiegspunkte.                                                                                                                                               | Alte, aktuelle und zu neue synthetische Bibliothek; Fehler mitten in Migration/Restore mit Neustart; gleichzeitig laufender Leser; Token/Preview/Undo/SSE nach Wechsel; keine doppelten Worker nach erneutem Start. SQLite-Lock-Zeiten messen, bevor sie verändert werden. |
| **2 · Personenvorschläge und Zuordnungsprüfung** | Referenzdaten, Bewertung, Publikation/Cache, Listing/Cursor und Annahme separat verantworten. Gemeinsame Geometrie, vergleichbare Einbettungen und Capture-Evidenz wiederverwenden, nicht unterschiedliche Review-Abläufe zusammenwerfen. API-DTO und Frontend-Aufrufer gemeinsam absichern.                                                                                                                                                                  | Identische Reihenfolge, Token, Treffer und Referenzen. Stale- und Fotokonflikte, Ablehnungen, Teilauswahl, Batch-Atomizität, Undo und parallele Neugruppierung nachweisen.                                                                                                 |
| **3 · Frontend-Shell und Transport**             | [App](../../frontend/src/App.tsx) als Komposition: Hilfe-/Release-Steuerung auslagern, Routing-Zustand mit dem vorhandenen [useAppNavigation](../../frontend/src/hooks/useAppNavigation.ts) konsolidieren. Browser-Back, Fokus, Scroll und bereits besuchte Workspaces explizit halten. [api.ts](../../frontend/src/utils/api.ts) auf gemeinsame Transport-/Header-/Fehler-/Retry-Funktionen zurückführen, je Fachgebiet DTOs und Abfragen separat migrieren. | Deep Link, Hash, Desktop-/Browser-Zurück, WLAN-Verbindungsabbruch, 409/503 und Bibliothekswechsel. Keine Änderung am Reset einer Auswahl oder an bei Navigation erhaltenen Ansichten.                                                                                      |
| **4 · Aktivitäten vertikal anbinden**            | [#328](https://github.com/KaiPressmar/face-manager/pull/328) liefert die ersten Anzeigen für „Pro Person“ und den Modelltransfer. Bestehende Statusadapter erhalten und ihre Projektion bei weiteren Arbeitsabläufen schrittweise vereinheitlichen. [BackgroundTasksStatus](../../frontend/src/components/import/BackgroundTasksStatus.tsx) in pure Anzeigenableitung, Daten/Kommandos und Popup-UI trennen. Keine zweite Job-Engine.                         | Lauf-ID, Bibliothek, Revision, Wiederverbindung nach verborgenem Tab, leere/alte Snapshots; unbekannter Fortschritt ist nicht 0 %. „Warten“, „pausiert“, „teilweise bereit“ und Verbindungsfehler bleiben unterscheidbar.                                                  |
| **5 · Fotos, Orte, Sammlungen und Suche**        | Galerie/Timeline/Auswahl teilen denselben Filtervertrag, nicht dieselbe Darstellung. Detail, Vorschau, Dateiumbenennung und Kartenansicht behalten explizite Besitzer; Alben, Favoriten, Bild- und Inhaltssuche erhalten eigene Clientmodule. Backend: fachliche SQL-Zugriffe aus Storage ziehen; Medienindex/Rangliste und Inferenzadapter separat.                                                                                                          | Tiefe Seiten, Unicode, Duplikatpfade, Karten-/Albumfilter, gleiches Suchranking und ETags. Keine zusätzlichen Decodes oder SQL-Last. Mehrfachauswahl bleibt nach Filterwechsel, Abbruch und Rücknavigation korrekt.                                                        |
| **6 · Import und geteilte Bibliotheken**         | Import-ETA von durablem Jobstatus trennen; Vorbereitung, Foto-Commit und Cleanup explizit machen. Vergleich, Plan/Apply, Revision und Journal des SMB-Abgleichs getrennt lesbar machen. Exporte/Backup behalten reproduzierbare und atomare Dateiausgabe.                                                                                                                                                                                                     | Quellenausschlüsse, Quelle offline/neu verbunden, Wiederanlauf nach Crash, gleichzeitige manuelle Zuordnung; Windows UNC und Ubuntu CIFS gegen denselben Testshare, doppelte Ereignisse und Teilfehler.                                                                    |
| **7 · UI, Barrierefreiheit und Layout**          | Bestehende Tokens/Themes nutzen. Zuerst eine sichtbare Aktivitätskarte und „Bilder“-Aktionen als Pilot, dann Auswahlleisten, Dialoge/Umbenennung, Karte und Einstellungen. Komponentennahe Styles statt neue globale Ausnahmen. Semantisches HTML, Fokus, Tastatur und Screenreader mitprüfen. Kein visuelles Redesign ohne Anforderung.                                                                                                                      | Desktop und 320×568 / 390×844, Resize, 200 % Zoom, Kontrast, reduzierte Bewegung, Tastatur und hell/dunkel. Bestehende Screenshot-Pfade, Tour und deutsche Hilfetexte nur bei geänderter Nutzerführung aktualisieren.                                                      |
| **8 · Desktop, WLAN, Distribution**              | [Desktop-Entrypoint](../../backend/desktop_main.py) erst Fenster/Geometrie, dann Native Commands und Server-Lebensdauer trennen. [LAN-Transport](../../backend/lan_transport.py), Einladung/Sitzung und separaten WLAN-Entry nicht mit Desktop-Bridge vermischen. Ressourcenpfade, Modellprüfung, Updater und Launcher isoliert halten.                                                                                                                       | Browser-Test zusätzlich zu echten Frozen-Windows- und Ubuntu-Paketpfaden, WebKit/GTK, Paket-Update/-Start und Recovery. Kein Zugriff auf native Befehle im Browser-Client. CPU-Fallback und reale GPU nur für geänderte Hardwarepfade.                                     |
| **9 · Abschluss und Regeln im Alltag**           | Verbleibende Durchreicher nach Verbraucher-/Script-Suche entfernen. Architekturdoku, Fachglossar und Navigation des Repos auf Ist-Stand bringen. Neue Module mit Prüfregeln gegen neue Zyklen absichern; bestehende Fehler nicht durch flächendeckende Neuformatierung verstecken.                                                                                                                                                                            | Keine zusätzlichen Importzyklen; App-Import öffnet keine Bibliothek und startet keine Worker. Runbook für Import, Restore, Dev-Start, Paketbetrieb und Rückabwicklung durchspielen.                                                                                        |

### Zielgrenzen in Frontend und Backend

```text
Desktop / LAN / Browser → App-Shell → Fachansicht → Fach-Client → HTTP
               HTTP → Anwendungsfall → Fachregel → DB-/Datei-/ML-Adapter
             Runtime → startet und stoppt explizite Ressourcen beider Seiten
```

- **Frontend:** Einstiegspunkte, Route/History und Provider in der Shell;
  `components/<fachbereich>` bleibt Ausgangspunkt und wird nur bei echten
  Verantwortungsgrenzen feiner aufgeteilt. Lokaler UI-Zustand bleibt lokal;
  serverseitiger Zustand, Bibliotheksidentität und Events gehören nicht in
  Präsentationskomponenten. Adapter teilen HTTP-Transport, nicht beliebige
  Fachmodelltypen. Gemeinsame Komponenten kapseln konsistente Bedienung, nicht
  bereichsspezifische Workflows.
- **Backend:** Router übersetzen Ein-/Ausgabe und Fehler; Fachregeln importieren
  keine HTTP-Typen und öffnen keine Datenbank, wenn sie nur bewerten; transaktionale
  Anwendungsfälle benennen den Besitzer; Adapter kapseln Betriebssystem und
  Persistenz. State-/Lock-Kommentare erklären Zweck, Reihenfolge und Crashfenster.
- **Plattform:** Keine Vermischung von Medienidentität, physischem Pfad, aktiver
  Bibliothek, Job-Generation und UI-Zustand. Keine SQLite-WAL-Bibliothek auf
  das Mehrhost-Netzlaufwerk verschieben. Produzierten Code und dauerhafte
  Nutzerdaten in Fixture- und CI-Läufen strikt trennen.

## Messung, Tests und Rückweg

| Änderung                           | Vorher/Nachher-Nachweis                                                                                                                                                                                                                                  |
| ---------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Cache, DB, Scheduler               | Gleicher synthetischer Datenstand: Cold-Start, erster und warmer Gallery-/Vorschlagsabruf, p50/p95, Decode-/SQL-Zähler und Sperrhaltezeit vor/nach Vergleich. Keine unkalibrierten harten Zeitgrenzen; auffällige Abweichungen wiederholen und erklären. |
| API, Client, Aktivitäten           | Pfade, Payload-/Header-/Fehlerfälle und Ereignisse vergleichen, dann relevante Browser-Reisen gegen Desktop- und WLAN-Builds. Navigation und schreibende Aktionen auch bei unterbrochener Verbindung absichern.                                          |
| Schema, Restore, Schreiboperation  | Bestehende Nummern unverändert, Upgrade auf einer isolierten Bibliothekskopie, Wiederöffnung und vom Fehlerpunkt erholbarer Zustand. Nachweis für Zuordnungen, Ablehnungen, getrennte/bestätigte Paare, Pfade und Verlauf.                               |
| Installer, native Brücke, Hardware | CI-Paketprüfung plus Zielplattformtest nach betroffener Verantwortung: Windows frozen, unterstützte Ubuntu-LTS, echter GPU-Anbieter/Fallback oder SMB-Interop. Browser-Tests ersetzen das nicht.                                                         |

Pro PR den gezielten Test und [check-all.sh](../../scripts/check-all.sh) ausführen;
Browser- und Paket-Gates separat, wo der Schnitt sie berührt. Prüfschritte,
Risiken und Messergebnisse gehören in die Developer Notes. Nur beobachtbare
Produktänderungen gehören ins deutsche Unreleased. Refactoring-PRs müssen
einzeln rücknehmbar bleiben; für tatsächlich nötige DB-Änderungen gilt die
bestehende Backup-/Restore-Strategie statt eines impliziten Downgrades.
