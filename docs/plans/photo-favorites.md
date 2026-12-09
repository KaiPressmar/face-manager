# Favoriten für Fotos

Ausgangspunkt ist `develop` nach PR #251. Anwender sollen jedes Foto mit einem
Herz als Favorit markieren und überall, wo Fotos gefiltert werden, auf Favoriten
einschränken können. Der Plan legt Datenmodell, Schnittstellen, alle
Bedienstellen und die Abnahme fest.

## Grundsätze

- **Ein Favorit gehört zum Foto, nicht zur Datei.** Face Manager führt Kopien
  mit gleichem Inhalt als ein Foto mit mehreren Speicherorten. Das Herz gilt für
  das Foto und bleibt erhalten, wenn ein Speicherort verschwindet oder Dubletten
  zusammengeführt werden.
- **Lokal in der Bibliothek.** Favoriten sind eine persönliche Markierung.
  Gemeinsame Bibliotheken gleichen nur Gesichtsbelege ab; Favoriten werden wie
  Alben nicht übertragen. Sicherung und Wiederherstellung enthalten sie, weil
  die ganze Datenbank gesichert wird.
- **Ein Filterbegriff für alle Fotobereiche.** Der Filter „Nur Favoriten“ ist
  Teil der gemeinsamen Fotoauswahl (`GeoPhotoSelection`), genau wie Album und
  Zeitraum. So wirkt er ohne Sonderwege in Bildern, Karte, Reiseverlauf,
  Inhalts- und Ähnlichkeitssuche, beim Hinzufügen einer Auswahl zu einem Album
  und in der Adresszeile.
- **Ein Herz-Bedienelement.** Eine gemeinsame Komponente `FavoriteToggle`
  liefert Symbol, Beschriftung, `aria-pressed`, Fokusdarstellung und
  Fehlermeldung, damit alle Ansichten gleich aussehen und sich gleich verhalten.

## Datenmodell (Backend)

Neue Tabelle in `backend/db/schema.py` neben `album_photo`:

```sql
CREATE TABLE IF NOT EXISTS image_favorite (
    image_id INTEGER PRIMARY KEY REFERENCES image(id) ON DELETE CASCADE,
    favorited_at TEXT NOT NULL
);
```

- Idempotent in `_initialize_schema` anlegen; ältere Bibliotheken erhalten die
  leere Tabelle beim Öffnen oder nach einer Wiederherstellung.
- Eine eigene Tabelle statt einer Spalte hält `image` frei von Nutzerdaten,
  liefert den Zeitpunkt für spätere Sortierung und wird per `ON DELETE CASCADE`
  beim Entfernen eines Fotos mitgelöscht. Fremdschlüssel sind aktiv (wie bei
  `album_photo`); das ist im Test zu belegen.
- Dubletten: `_merge_duplicate_favorites(cur, canonical_id, duplicate_id)` wird
  neben `_merge_duplicate_album_photos` aufgerufen und übernimmt den Favoriten
  (`INSERT … ON CONFLICT DO UPDATE SET favorited_at = MIN(…)`).
- Bereinigung fehlender Pfade (`services/image_path_cleanup.py`): `_impact`
  zählt betroffene Favoriten mit, damit die Prüfung eine zwischenzeitliche
  Änderung erkennt; die Vorschau nennt „n Favoriten“ neben Alben, wenn das Feld
  dort bereits Albenzahlen ausgibt.
- Gemeinsame Bibliotheken: Die Trigger in `shared_sync_outbox.py` beobachten
  die neue Tabelle nicht. Ein Test stellt sicher, dass ein Favoritenwechsel
  keinen Abgleich auslöst.

## Dienst und Schnittstellen (Backend)

Neues Modul `backend/services/favorites.py`:

- `set_favorites(image_ids: list[int] | None, selection: GeoPhotoSelection | None, favorite: bool) -> dict`
  setzt oder entfernt das Herz für einzelne Fotos oder für eine ganze Auswahl
  (wie `albums.add_album_photos`). Unbekannte IDs werden ignoriert. Rückgabe:
  `{"changed": n, "favorite": bool, "image_ids": [...]}` (IDs nur bei
  ID-Aufrufen, sonst begrenzt auf die geänderten IDs bis 5 000).
- Schreiben unter `library.write_lock` mit Generationsprüfung wie `_album_call`
  (503/409/404/422 gleich abbilden), danach `invalidate_image_query_cache()` und
  `publish_active_cluster_change("favorites_changed")`, damit offene Ansichten
  und andere Fenster aktualisieren.

Neuer Router `backend/api/favorites.py` (in `app.py` registriert):

| Route | Zweck |
| --- | --- |
| `PUT /api/images/{id}/favorite` | Herz setzen (idempotent) |
| `DELETE /api/images/{id}/favorite` | Herz entfernen (idempotent) |
| `POST /api/favorites` mit `{favorite, image_ids}` oder `{favorite, selection}` | Mehrfachauswahl, ganze gefilterte Auswahl |

Gemeinsame Auswahl (`services/geo_query.py`, `api/photo_selection.py`):

- `GeoPhotoSelection.favorites_only: bool = False` als **letztes** Feld (die
  Klasse wird positionsweise erzeugt).
- `photo_selection_sql` ergänzt
  `EXISTS (SELECT 1 FROM image_favorite fav WHERE fav.image_id = i.id)`.
  Den Alias-Umbau `i.` → `image.` in `services/visual_search.py` durch einen
  Parameter `alias` in `photo_selection_sql` ersetzen, damit das neue `fav.`
  nicht versehentlich verändert wird.
- `_GeoSelectionBody` erhält `favorites_only: bool = False`; `to_selection` und
  `optional_map_bounds`-Aufrufer reichen es durch.
- Ein Auswahlobjekt nur mit `favorites_only` gilt als echte Auswahl (Cache-
  Umgehung in `list_images_page` und `hasGeoPhotoSelection` im Frontend).

Antwortfelder:

- `_group_image_rows` und die SELECTs in `storage.list_images_page` und
  `get_image_detail_rows` liefern `is_favorite: bool`. Damit kennen Galerie,
  Personenfotos, Bilddetails und alle Galerien, die `fetchImageDetail` oder
  `fetchFaceImage` nutzen, den Zustand.
- Karte: `list_map_images`/`list_selected_map_images` liefern `is_favorite`.
- Inhalts- und Ähnlichkeitssuche: `_with_photo_names` ergänzt `is_favorite`,
  damit Trefferlisten das Herz anzeigen.
- Gruppen- und Personengesichter (`/api/clusters/{id}/faces`) bleiben ohne Feld;
  dort öffnet die Galerie das Foto über die Bilddetails.

Filterparameter je Endpunkt (Query `favorites_only=true` bzw. Feld in der
Auswahl):

| Endpunkt | Änderung |
| --- | --- |
| `GET /api/images`, `POST /api/images/search` | Query bzw. `selection.favorites_only` |
| `GET /api/person-directory/{id}/photos` | Query `favorites_only` |
| `/api/map/years`, `/points`, `/points/selection`, `/images`, `/images/selection`, `/journey`, `/observed-places` | wie `album_id` durchreichen, Cache-Schlüssel ergänzen |
| Inhalts- und Ähnlichkeitssuche | über `PhotoSearchScope.selection` |
| `POST /api/albums/{id}/photos` mit `selection` | automatisch über die Auswahl |
| `GET /api/image-renames`, `/count`, `/preview` und Umbenennen | Query `favorites_only` in `list_filename_rename_candidates`; die Vorschau und das Ausführen verwenden denselben Filter |

## Frontend

### Typen und API (`utils/api.ts`, `utils/geoPhotoSelection.ts`)

- `FaceImage.is_favorite?: boolean`, `MapImage.is_favorite?: boolean`, Treffer
  der Suche ebenso.
- `GeoPhotoSelection.favorites_only?: true`; `hasGeoPhotoSelection` beachtet es.
- `setImageFavorite(id, favorite)` und `setFavorites({favorite, image_ids | selection})`
  mit deutschen Fehlertexten („Der Favorit konnte nicht gespeichert werden.“).
- `fetchImages` überträgt `favorites_only` im GET- und POST-Zweig;
  `MapFilters`, Karten-, Reise-, Personenfoto- und Umbenennungsabrufe ebenso.
- `utils/navigation.ts` kodiert und liest `favorites_only` in der Adresszeile
  (Verlauf, Zurück/Vorwärts, „In Bilder öffnen“ aus Karte und Suche).
- `utils/savedFilters.ts`: `PhotoFilter.favoritesOnly?: boolean`, damit
  gespeicherte Filter das Herz enthalten; ältere gespeicherte Filter bleiben
  gültig.

### Gemeinsame Bausteine

- `components/shared/FavoriteToggle.tsx` + `favorite-toggle.css`: Knopf mit
  Inline-SVG-Herz (leer/gefüllt, `currentColor`, Akzent über `--theme-danger`
  oder ein neues Token `--theme-favorite`), `aria-pressed`,
  `aria-label` „{Dateiname} als Favorit markieren“ / „{Dateiname} aus Favoriten
  entfernen“, `title` gleichlautend, `stopPropagation` für Maus und Tastatur,
  Varianten `overlay` (Kachel), `toolbar` (Galerie), `inline` (Listen).
  Während der Anfrage deaktiviert; bei Fehler Rücksprung und `role="alert"`
  über den vorhandenen Hinweisweg der Ansicht.
- `hooks/useFavoriteToggle.ts`: optimistische Änderung, Anfrage, Rücksprung bei
  Fehler, Rückruf `onFavoriteChange(id, favorite)` an die Elternansicht.

### Bedienstellen für das Herz

| Ansicht | Herz setzen | Anzeige / Filter |
| --- | --- | --- |
| Bilder (`ImageGrid`) | Herz oben rechts auf jeder Kachel: bei Favoriten dauerhaft gefüllt, sonst bei Hover/Fokus sichtbar; auf Touch/schmal immer sichtbar. Im Auswahlmodus nur Anzeige. | Filter „Favoriten“ in der Filterleiste |
| Kontextmenü „Fotoaktionen“ | „Als Favorit markieren“ / „Aus Favoriten entfernen“; bei Mehrfachauswahl „Auswahl zu Favoriten hinzufügen (n)“ / „… entfernen“ | – |
| Auswahlleiste „Fotoauswahl“ | „Zu Favoriten“ und „Aus Favoriten“ für alle ausgewählten Fotos (auch nicht geladene IDs) | – |
| Galerie (`FullscreenImageGallery`) | Herz in der Kopfzeile vor „Zum Album“, Tastenkürzel **F** (nicht in Eingabefeldern und Detailformularen); Zustand in den Bilddetails sichtbar | – |
| Personenprofil (Fotos) | wie Bilder-Kachel, sofern `ImageGrid` verwendet wird, sonst Herz über der Fotokachel | Filter „Nur Favoriten“ in der Fotoliste des Profils |
| Karte (`MapGallery`, `MapPhotoTile`) | Herz als Geschwister-Overlay der Kachel (kein verschachtelter Knopf); Galerie aus der Karte wie oben | Filter „Favoriten“ bei den Kartenfiltern; wirkt auf Punkte, Jahre, Fotos, Reiseverlauf und beobachtete Orte |
| Inhalts- und Ähnlichkeitssuche | gefülltes Herz als Anzeige an Treffern | Suche innerhalb der aktuellen Auswahl inklusive Favoritenfilter |
| Fotovergleich | Herz je Foto in der Kopfzeile des jeweiligen Fotos | – |
| Dateinamen | Herzsymbol als Anzeige in der Dateiliste | Filter „Nur Favoriten“ in der Filterleiste |
| Alben | Albenansicht nutzt die Bilder-Ansicht; dort Herz und Filter | „Favoriten“ kombiniert mit Album zeigt die Favoriten eines Albums |
| Gesichtsprüfung, Gruppen, Zuordnungsprüfung | kein Herz an Gesichtsausschnitten (es geht um Gesichter, nicht Fotos); die von dort geöffnete Galerie bietet das Herz | – |

### Filter in der Bilder-Ansicht (`PeoplePage`, `LibraryFilterBar`)

- Umschaltknopf „Favoriten“ mit Herzsymbol in der Werkzeugzeile neben „Alben“
  (gleiche Klasse `filter-bar__control`, `aria-pressed`). Der Zustand lebt in
  `geoSelection.favorites_only`, damit Adresszeile, Verlauf, „Auf Karte
  zeigen“ und gespeicherte Filter ihn übernehmen.
- Aktiver Filter erscheint als Chip „Favoriten ×“ (`Favoritenfilter entfernen`)
  und zählt im Zähler für aktive Filter mit; „Filter zurücksetzen“ entfernt ihn.
- Leerer Zustand bei aktivem Filter: „Noch keine Favoriten. Markiere Fotos mit
  dem Herz, um sie hier zu sammeln.“ bzw. „Keine Favoriten für diese Filter.“
- Entfernt man bei aktivem Filter ein Herz, verschwindet das Foto nach dem
  nächsten Neuladen aus der Liste; die offene Galerie bleibt auf dem Foto, bis
  man weiterblättert.
- Personenfilter, Ordner, Suche, Gesichtsstatus und Sortierung bleiben
  kombinierbar.

### Aktualisierung

- Nach einer lokalen Änderung patcht die Ansicht ihren Zustand sofort
  (`images`, Galeriebild, Kartenkacheln). Das Ereignis `favorites_changed`
  auf dem Thema `clusters` lässt Bilder, Karte und Profil neu laden; ist der
  Favoritenfilter aktiv, verschwinden entfernte Favoriten.
- Ein Neuladen nach dem eigenen Ereignis darf die Scrollposition und die
  geöffnete Galerie nicht zurücksetzen (bestehende `scheduleRefresh`-Logik).

## Dokumentation und Hilfe

- `CHANGELOG.md` → `Unreleased` → `Neu`: ein Eintrag zu Herz und Filter.
- README „Bilder, Galerie und Import“ und Kartenabschnitt um Herz, Taste F und
  Filter ergänzen; Galerie- und Bilder-Screenshots prüfen und bei sichtbarer
  Änderung ersetzen (`docs/screenshots/maintenance.md`).
- In-App-Hilfe (`helpTopics.ts`, Thema „photos“): Schritt „Favoriten“ mit
  Anker am Filterknopf; Tastenkürzel-Liste um F ergänzen.

## Tests

Backend (`backend/tests/test_favorites.py`):

- Setzen, Entfernen, Idempotenz, unbekannte IDs, Auswahl-Variante.
- Filter in `list_images_page` (mit/ohne weitere Filter, Personenfotos), Karte
  (Punkte, Bilder, Jahre, Reise), Suche-Scope, Album-Hinzufügen per Auswahl,
  Dateinamen-Kandidaten.
- `is_favorite` in Galerie-, Detail- und Kartenantworten; Cache wird nach dem
  Umschalten ungültig.
- Dubletten-Zusammenführung übernimmt den Favoriten; Löschen eines Fotos
  entfernt ihn; Bereinigung zählt ihn in der Prüfung.
- Ältere Datenbank ohne Tabelle öffnet und erhält sie; Favoritenwechsel
  erzeugt keinen Eintrag im Abgleichsausgang.

Frontend:

- `tests/navigation.test.cjs`: `favorites_only` in Adresse hin und zurück.
- Gespeicherte Filter: ältere Einträge ohne Feld laden weiterhin.
- Neuer Browserablauf `tests/favorites-flow.cjs` (in `browser-smoke.cjs`):
  Herz an Kachel setzen, Filter aktivieren, Herz in der Galerie per Taste F
  entfernen, Mehrfachauswahl zu Favoriten, Filter in der Karte, Chip entfernen,
  Neuladen über die Adresse. Desktop- und kompaktes Fenster.

## Abnahme

- `./scripts/check-all.sh` grün; gezielte Backendtests; `./scripts/check-ui.sh`
  mit dem neuen Ablauf, sofern Playwright verfügbar ist.
- Manuell: Herz in jeder Ansicht der Tabelle setzen und entfernen, Filter in
  Bildern, Personenprofil, Karte und Dateinamen, Kombination mit Album,
  Zeitraum und Suche, Tastatur- und Screenreader-Beschriftung, schmales
  Fenster und Textzoom.

## Nicht Teil dieses Umfangs

- Abgleich von Favoriten zwischen gemeinsamen Bibliotheken.
- Mehrstufige Bewertungen (Sterne) und Sortierung nach Favorisierungszeit.
- Schreiben des Favoriten in Bilddateien (XMP/EXIF).
