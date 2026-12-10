# Übergabe für Face Manager v0.28.0

Stand 10. Dezember 2026. Dieser Branch `ccr-3d4d097f-6x75l1` enthält den geprüften Release-Kandidaten, das lokale Release-Skript und diese Übergabe. Die Veröffentlichung läuft über die bestehenden PRs und `develop` → `main`.

## Erledigt

| Schritt | Stand |
| --- | --- |
| App-Änderungen | PRs #258–#260 sind in `develop`. Die Änderungen für Anwender stehen im Changelog unter `0.28.0`. |
| README und Screenshots | [PR #263](https://github.com/KaiPressmar/face-manager/pull/263) wurde nach grüner CI nach `develop` gemergt. Der Änderungsverlauf wurde bei 1440 × 900 und 390 × 844 mit dem laufenden Release-Kandidaten geprüft und neu aufgenommen. Alle 96 README-Links in das Screenshot-Verzeichnis sind gültig. |
| Lokale Tests | `./scripts/check-all.sh` bestand für den signierten Release-Stand mit Python 3.10 wie in CI. 1252 Backend-Tests mit einem vorgesehenen Skip, 98 Frontend-Tests, Typprüfung und beide Builds. Die 44 Browser-Prüfgruppen und der separate WLAN-Test mit zwei Geräten bestanden ebenfalls. Zwei zu breite Import-Test-Mocks scheitern unter Python 3.14. |
| Signierung | Das Repository-Secret `UPDATE_SIGNING_KEY` ist gesetzt. Der abgeglichene öffentliche Schlüssel ist über [PR #264](https://github.com/KaiPressmar/face-manager/pull/264) in `develop` (`f5e3c7e`). Ein lokaler Signaturtest war erfolgreich und erkannte eine veränderte Prüfsumme. Der private Schlüssel liegt auf Kais Rechner unter `~/face-manager-update-signing.key` (Modus `600`). Für die Weiterarbeit sind weder der lokale Rechner noch der private Schlüssel nötig. |
| Release-Vorbereitung | [PR #265](https://github.com/KaiPressmar/face-manager/pull/265) ist **offen**, Merge-Status **CLEAN**. Der geprüfte Head ist `45d4e9298d968d41f7452566b83aabb892d281ad`. `Metadata and scripts`, `Backend`, `Frontend`, `Preview cache (Windows)` und alle drei Ubuntu-Paketjobs waren grün. `Check release PR test results` wird auf diesem PR erwartungsgemäß übersprungen. Der PR ändert ausschließlich `VERSION`, `CHANGELOG.md`, `frontend/package.json` und `frontend/package-lock.json`. |
| WLAN-Startseite | GitHub Pages ist auf **GitHub Actions** eingestellt. Die öffentliche URL lieferte vor dem Release HTTP 404. Der Workflow ist in `develop` vorhanden und startet beim Merge nach `main`. |

## Von hier fortsetzen

1. Den aktuellen GitHub-Stand prüfen. Wenn #265 noch offen ist, den Head und alle anwendbaren Checks erneut abgleichen. Nur bei grünem unverändertem Head den PR mit `--squash --auto --match-head-commit <verifizierter SHA>` mergen und `state=MERGED` bestätigen. Falls er bereits gemergt ist, direkt weitergehen. **Die Version wurde bereits vorbereitet. Keinen weiteren Versionsbump starten.**
2. Auf aktuellem `origin/develop` die Version `0.28.0` und den leeren `Unreleased`-Abschnitt prüfen. Einen vorhandenen Release-PR wiederverwenden oder `Release v0.28.0` von `develop` nach `main` öffnen. Die PR-Vorlage liegt unter `.agents/skills/release-cut/assets/release-pr.md`. In den Validierungsnachweisen den lokalen Check (Python 3.10), die Screenshot-Prüfung (#263) und die aktivierte Signierung (#264) eintragen. Falls GitHub `BEHIND` oder `DIRTY` meldet, nach Schritt 7 des Release-Runbooks abgleichen und die Prüfungen für den neuen Head abwarten.
3. Die erfolgreiche CI für den aktuellen Head und `Require develop as source` abwarten. Den Release-PR per Merge-Commit mit `--merge --auto --match-head-commit <verifizierter SHA>` mergen. Den Merge-Commit festhalten. GitHub Actions erzeugt Tag und Release. Parallel auf `main` startet der Workflow **WLAN start page**.
4. Auf die erfolgreiche **CI** für den Merge-Commit und den Workflow **Publish Release** warten. Prüfen, dass `v0.28.0` auf den Merge-Commit zeigt und das Release veröffentlicht ist. Der aktuelle Workflow liefert **fünf** Installer (Windows Standard und GPU, Ubuntu 22.04, 24.04 und 26.04). Für jeden die passende `.sha256` und `.sig` prüfen. Die Signaturen mit `scripts/update-signing-key.py verify` und dem eingecheckten öffentlichen Schlüssel validieren. Installergrößen und SHA-256 im Abschlussbericht nennen. Installer-Jobs nur bei einem nachgewiesenen vorübergehenden Infrastrukturfehler erneut starten.
5. Den erfolgreichen Pages-Deploy und HTTP 200 für [die WLAN-Startseite](https://kaipressmar.github.io/face-manager/) prüfen. `main` und `develop` synchronisieren und den Stand dokumentieren. Die frühere WLAN-Adresse für ältere Installationen erreichbar lassen. Der Übergabe-Branch enthält eigene Dateien und bleibt als Referenz erhalten.

Detailablauf in [CONTRIBUTING.md](../../CONTRIBUTING.md) und im [Release-Cut-Runbook](../../.agents/skills/release-cut/SKILL.md). Das lokale Skript stammt aus dem ursprünglichen Arbeitsstand. Es beschreibt einzelne Rückfragen und prüft nur drei Installer. Für die Fortsetzung den aktuellen GitHub-Stand und die fünf Installer aus `.github/workflows/release.yml` verwenden.

## Weitere optionale Aufgaben

- Den privaten Schlüssel bei Bedarf offline sichern. Der Wert gehört weder ins Repository noch in PRs oder Chat.
- Authenticode-Signierung unter Windows ist separat. Eine Bewerbung etwa bei der SignPath Foundation kann der Maintainer später einreichen.

### Bekannte Grenzen, ohne Handlungsbedarf

- **Dekodierung in Hilfsprozessen:**
  - Der Windows-Installer ist in der CI gebaut, installiert und per Upgrade getestet. Mit echten beschädigten Fotos im Feld ist er noch nicht erprobt.
  - Starten die Hilfsprozesse nicht oder stürzen sie bei drei Fotos in Folge ab, dekodiert die App wie früher selbst.
  - `FACE_MANAGER_DECODE_ISOLATION=0` schaltet die Hilfsprozesse ab.
- **Neuberechnung der Gesichtsmerkmale:** greift erst bei einem Wechsel des Gesichtsmodells.
- **Clustering-Schranke:** prüft mit synthetischen Daten und erkennt Rückschritte im Verfahren, nicht die Erkennungsqualität echter Fotos.
- **`useApiResource`:** wird bisher nur für die Albenliste genutzt. Das Bildraster der Personenseite wurde bewusst nicht umgestellt (Vorabladen, Scrollanker, Live-Aktualisierung).
- **Vorschau-Speicher unter Windows:** gemessen mit 500 Fotos: 42 MB, auf dem Datenträger 46 MB, etwa 100 Dateien/s beim Schreiben. Defender war auf dem CI-Runner aus. Ein Wechsel auf WebP oder Pack-Dateien ist derzeit nicht nötig.
- **Lizenzen, nicht geprüft:**
  - die Lizenzen der einzelnen Bibliotheken im Ubuntu-Wheel von OpenVINO
  - `easydict` (LGPL-3.0) liegt im Ubuntu-Paket als Quelltext bei, wird aber nicht importiert. Siehe `THIRD_PARTY_NOTICES.md`.
- **InsightFace-Gewichte:** nur für nicht-kommerzielle Forschung. Eine kommerzielle Nutzung bräuchte eine Lizenz von InsightFace oder ein anderes Modell; die Neuberechnung bei Modellwechsel ist dafür vorbereitet.
