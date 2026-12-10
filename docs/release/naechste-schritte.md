# Übergabe: offene Punkte und Release v0.28.0

Stand 10. Dezember 2026 · `develop` = `270ca4d` (PR #258, #259, #260 gemergt)

Diese Datei liegt nur auf dem Branch `ccr-3d4d097f-6x75l1`. Sie fasst zusammen, was nach der Architektur-Härtung noch zu tun ist, und beschreibt das Release-Skript `scripts/face-manager-release.sh`.

## 1. Was bereits in `develop` ist

| Bereich | Inhalt | PR |
| --- | --- | --- |
| Datensicherheit | Schema-Version mit Sicherung vor Migrationen, Schutz vor älteren App-Versionen, Prüfung der Modellgewichte, Absturzmarkierung beim Import | #258 |
| Lizenz | MIT-Lizenz (`LICENSE`), `THIRD_PARTY_NOTICES.md`, Lizenztexte in den Installern, AGPL-Schutz für albumentations | #258, #260 |
| WLAN-Startseite | Workflow `lan-start-page.yml` veröffentlicht die Startseite über GitHub Pages | #258 |
| Bedienung | Umbenennen und Zusammenführen von Personen rückgängig machen | #258 |
| Leistung | Vorberechnete Suchschlüssel für Dateinamen und Ordner | #259 |
| Wartbarkeit | Aufteilung von `storage.py` und `app.py` in Fachmodule und Router | #259, #260 |
| Phase 3 | Signierte Updates (vorbereitet), Dekodierung in Hilfsprozessen, Neuberechnung bei Modellwechsel, Clustering-Qualitätsschranke, `useApiResource`, Messung des Vorschau-Speichers unter Windows | #260 |

Details und Begründungen: `docs/plans/architecture-hardening.md` (Abschnitt „Umsetzungsstand“) und `docs/reviews/architecture-greenfield-2026-12.md`.

## 2. Offene Punkte für den Maintainer

### Vor dem nächsten Release (Pflicht)

1. **GitHub Pages einschalten.** Settings → Pages → Source: **GitHub Actions**. Ohne diese Einstellung ist die neue WLAN-Startseite (`https://kaipressmar.github.io/face-manager/`) nicht erreichbar. Das Release-Skript erledigt das in Schritt 1 über die GitHub-API.

### Optional

2. **Update-Signatur aktivieren.** Ohne Schlüssel bleiben Updates wie bisher nur über SHA-256 geprüft. Das Skript erledigt alles in Schritt 2:
   - Schlüssel erzeugen (`~/face-manager-update-signing.key`)
   - Secret `UPDATE_SIGNING_KEY` setzen
   - öffentlichen Schlüssel per PR in `backend/services/update_signing.py` eintragen

   Danach den privaten Schlüssel **offline sichern und vom Rechner löschen**. Rotation und Notfall: `CONTRIBUTING.md`, Abschnitt „Release invariants“.
3. **Kostenlose Windows-Signierung beantragen** bei der [SignPath Foundation](https://signpath.org/). Ohne Authenticode-Signatur zeigt Windows beim Installieren eine Warnung (SmartScreen). Nicht nötig für dieses Release.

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

## 3. Release mit dem Skript

Vorgesehene Version: **0.28.0** (`minor`, weil `Unreleased` eine neue Funktion enthält).

### Voraussetzungen

- `git`, `gh` (angemeldet mit Admin-Rechten auf `KaiPressmar/face-manager`), `python3`, `npm`
- Entwicklungsumgebung: `./scripts/setup-dev.sh` (für `check-all.sh` und das Signaturwerkzeug)
- sauberer Arbeitsbaum

### Aufruf (im VS-Code-Terminal, Wurzelordner des Repos)

```bash
git fetch origin
git switch ccr-3d4d097f-6x75l1        # dieser Branch mit Skript und Übergabe
./scripts/face-manager-release.sh minor
```

Das Skript kopiert sich beim Start in einen temporären Ordner. Es läuft daher weiter, wenn es selbst auf `develop` wechselt, wo es die Datei nicht gibt.

| Schritt | Was passiert | Rückfrage |
| --- | --- | --- |
| 1 | GitHub Pages auf „GitHub Actions“ stellen | – |
| 2 | Optional: Signaturschlüssel, Secret, PR mit öffentlichem Schlüssel, CI abwarten, Squash-Merge | ja/nein, vor dem Merge |
| 3 | Screenshot-Prüfung bestätigen, `release-version.sh`, Versionshinweise ansehen oder bearbeiten, `check-all.sh`, Vorbereitungs-PR nach `develop`, CI, Squash-Merge | Screenshots, Version, Merge |
| 4 | Release-PR `develop` → `main`, CI inkl. „Require develop as source“, Merge-Commit | Merge |
| 5 | CI auf `main` und „Publish Release“ abwarten; Tag, Entwurfsstatus, drei Installer, Prüfsummen und ggf. `.sig` prüfen | – |
| 6 | Veröffentlichung der WLAN-Startseite prüfen, lokale `main`/`develop` aktualisieren | – |

### Optionen

- `--from N` setzt nach einer Unterbrechung bei Schritt N fort, z. B. `./scripts/face-manager-release.sh --from 4`.
- `--skip-signing` überspringt Schritt 2.
- `patch`, `major` oder `X.Y.Z` statt `minor`.

### Wenn etwas schiefgeht

- **CI rot:** Das Skript bricht mit dem passenden `gh`-Befehl ab. Fehler per PR in `develop` beheben und mit `--from` fortsetzen.
- **Release-PR „BEHIND“ oder „DIRTY“:** `develop` erst mit `main` abgleichen. Die Anleitung steht in `.agents/skills/release-cut/SKILL.md`, Schritt 7.
- **Installer-Job fehlgeschlagen:** `gh run view <id> --log-failed`. Nur bei klar vorübergehenden Fehlern `gh run rerun <id> --failed`. Nie selbst taggen oder ein Release anlegen.
- **Getestet:** Lokal getestet sind die Versionsvorbereitung (0.27.0 → 0.28.0, genau vier Dateien), die Ausgabe der Versionshinweise und das Eintragen des Signaturschlüssels samt Changelog-Eintrag. Die Schritte, die GitHub ändern, sind nicht im Trockenlauf getestet.

## 4. Danach

- Ältere App-Versionen öffnen weiter die bisherige Startseiten-Adresse. Sie sollte erreichbar bleiben, bis die meisten Installationen 0.28.0 nutzen (`docs/plans/architecture-hardening.md`, B6).
- Diesen Branch nach dem Release löschen oder auf `develop` zurücksetzen. Die Übergabe-Datei gehört nicht nach `develop`.
