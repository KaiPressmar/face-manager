# Favoriten für Fotos

Ausgangspunkt ist `develop` nach PR #251. Anwender sollen jedes Foto mit einem
Herz als Favorit markieren und überall, wo Fotos gefiltert werden, auf Favoriten
einschränken können. Der Plan legt Datenmodell, Schnittstellen, alle
Bedienstellen und die Abnahme fest. Er wurde nach einem unabhängigen Review
gegen den Code überarbeitet (Abschnitt „Review-Ergebnis“).

## Grundsätze

- **Ein Favorit gehört zum Foto, nicht zur Datei.** Face Manager führt Kopien
  mit gleichem Inhalt als ein Foto mit mehreren Speicherorten. Das Herz gilt für
  das Foto und bleibt erhalten, wenn ein Speicherort verschwindet oder Dubletten
  zusammengeführt werden.
- **Lokal in der Bibliothek.** Favoriten sind eine persönliche Markierung.
  Gemeinsame Bibliotheken gleichen nur Gesichtsbelege ab; Favoriten werden wie
  Alben nicht übertragen. Sicherung und Wiederherstellung enthalten sie, weil
  die ganze Datenbank gesichert wird.
- **Ein Filterbegriff für alle Fotobereiche.** „Nur Favoriten“ ist Teil der
  gemeinsamen Fotoauswahl (`GeoPhotoSelection.favorites_only`), genau wie Album
  und Zeitraum. Jeder Endpunkt, der heute Album oder Zeitraum annimmt, nimmt
  auch den Favoritenfilter an.
- **Ein Herz-Bedienelement, ein Zustand.** Eine gemeinsame Komponente
  `FavoriteToggle` liest den Zustand aus einem clientseitigen Favoritenspeicher.
  Alle Ansichten, Galerien und Fenster zeigen dadurch für dasselbe Foto immer
  dasselbe Herz, ohne dass jede Ansicht ihre Listen einzeln patchen muss.

## Datenmodell (Backend)

Neue Tabelle in `backend/db/schema.py` neben `album_photo`, angelegt vor
`_migrate_image_locations`:

```sql
CREATE TABLE IF NOT EXISTS image_favorite (
    image_id INTEGER PRIMARY KEY REFERENCES image(id) ON DELETE CASCADE,
    favorited_at TEXT NOT NULL
);
```

- Idempotent in `_initialize_schema`; ältere Bibliotheken erhalten die leere
  Tabelle beim Öffnen oder nach einer Wiederherstellung. Fremdschlüssel sind je
  Verbindung aktiv (`schema.py:230`), Löschen eines Fotos entfernt den Favoriten.
- Dubletten: `_merge_duplicate_favorites(cur, canonical_id, duplicate_id)` neben
  `_merge_duplicate_album_photos` übernimmt den Favoriten
  (`ON CONFLICT DO UPDATE SET favorited_at = MIN(…)`).
- Bereinigung fehlender Pfade (`services/image_path_cleanup.py`): `_CleanupImpact`
  erhält `favorites`, `summary` nennt die Anzahl; die Vorschau in den
  Einstellungen (`libraryMaintenance.ts`, `SettingsPage.tsx`) zeigt
  „n Favoriten“ neben den Alben. Ein Favoritenwechsel zwischen Prüfung und
  Anwendung führt wie bei Alben zu `CleanupReviewChanged`.
- Gemeinsame Bibliotheken: Die Trigger in `shared_sync_outbox.py` beobachten
  die Tabelle nicht. Ein Test belegt, dass ein Favoritenwechsel keinen Abgleich
  auslöst.

## Dienst, Ereignis und Schnittstellen (Backend)

Neues Modul `backend/services/favorites.py`:

- `set_favorites(image_ids: list[int], favorite: bool) -> dict` setzt oder
  entfernt das Herz für bis zu 10 000 Fotos (Mehrfachauswahl). Unbekannte IDs
  werden ignoriert. Rückgabe `{"favorite", "image_ids", "changed"}` mit den
  tatsächlich existierenden IDs. Eine Variante für eine ganze Auswahl gibt es
  nicht: `GeoPhotoSelection` bildet Personen, Ordner, Suche und Gesichtsstatus
  nicht ab und könnte daher mehr markieren, als die Ansicht zeigt.
- Schreiben unter `library.write_lock` mit Generationsprüfung wie `_album_call`
  (503/409/404/422). Danach nur `QUERY_CACHE_TAG_IMAGES` invalidieren (nicht
  Gruppen- und Gesichtscaches).
- Ereignis auf **eigenem Thema `favorites`** mit
  `{library_id, revision, image_ids, favorite}`; `revision` zählt je Prozess
  hoch. Das Thema `clusters` bleibt unberührt, weil es dort volle Neuladungen
  von Bildern und Prüfwarteschlangen auslöst und als zusammengefasstes letztes
  Ereignis andere Gründe verdrängen würde. Das Ereignis enthält alle
  geänderten IDs (höchstens 10 000), damit andere Fenster geladene Herzen
  aktualisieren.

Neuer Router `backend/api/favorites.py`:

| Route                                             | Zweck                                                 |
| ------------------------------------------------- | ----------------------------------------------------- |
| `PUT /api/images/{id}/favorite`                   | Herz setzen (idempotent, 404 für unbekanntes Foto)    |
| `DELETE /api/images/{id}/favorite`                | Herz entfernen (idempotent, 404 für unbekanntes Foto) |
| `POST /api/favorites` mit `{favorite, image_ids}` | Mehrfachauswahl                                       |

Gemeinsame Auswahl:

- `GeoPhotoSelection.favorites_only: bool = False` als letztes Feld.
- `photo_selection_sql(selection, *, alias="i")` ergänzt
  `{alias}.id IN (SELECT image_id FROM image_favorite)`. Der Textumbau `i.` →
  `image.` in `services/visual_search.py` entfällt zugunsten des Parameters.
- `_GeoSelectionBody.favorites_only` und `to_selection`; eine Auswahl nur mit
  dem Favoritenfilter ist eine echte, nicht leere Auswahl (auch für
  `albums._insert_photos`, das sonst mit 422 ablehnt).

Antwortfeld `is_favorite: bool`:

- `_group_image_rows` und die SELECTs in `storage.list_images_page` und
  `get_image_detail_rows` (Bilder, Personenfotos, Bilddetails,
  `/api/faces/{id}/image`).
- Karte: `list_map_images`, `list_selected_map_images`.
- Inhalts- und Ähnlichkeitssuche: `_with_photo_names`.

Filter je Endpunkt (`favorites_only`):

| Endpunkt                                                                                                         | Änderung                                                                                                                                                                                                                                  |
| ---------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /api/images` (baut die Auswahl heute nur für Ausschnitt, Datum, Album), `POST /api/images/search`           | Query bzw. `selection.favorites_only`                                                                                                                                                                                                     |
| `GET /api/person-directory/{id}/photos`                                                                          | Query                                                                                                                                                                                                                                     |
| `/api/map/years`, `/points`, `/points/selection`, `/images`, `/images/selection`, `/journey`, `/observed-places` | mit Schlüsselwortparametern statt positionsweise durchreichen; `_status`-Summen der Karte und `has_hidden_observation` / `undated_filter` im Reiseverlauf berücksichtigen den Filter, damit Routen nicht durch ausgeblendete Fotos führen |
| Inhaltssuche (`SemanticQuery`, `_scope`)                                                                         | Feld ergänzen, Favoritenfilter zählt als Bereich                                                                                                                                                                                          |
| Ähnlichkeitssuche (`VisualSearchPhoto`, `/example`-Query, `_scope`)                                              | Feld ergänzen, Favoritenfilter zählt als Bereich; `PhotoSearchScope.sources()` startet bei Favoriten von `image_favorite`                                                                                                                 |
| Album hinzufügen per Auswahl                                                                                     | über die Auswahl (siehe oben)                                                                                                                                                                                                             |
| Fotobuch-Entwurf (`_AlbumDraftSource`, `extra=forbid`)                                                           | Feld `favoritesOnly` wie die übrigen Entwurfsfelder                                                                                                                                                                                       |
| Gespeicherte Filter (`ui_preferences._valid_saved_filter`)                                                       | Schlüssel `favoritesOnly` (bool) erlauben                                                                                                                                                                                                 |

## Frontend

### Grundlagen

- `utils/api.ts`: `FaceImage.is_favorite?`, `MapImage.is_favorite?`,
  Suchtreffer ebenso; `MapFilters.favorites_only?`; `setImageFavorite(id,
favorite)` und `setFavorites(imageIds, favorite)` mit deutschen
  Fehlertexten. `fetchImages` überträgt den Filter im GET- und POST-Zweig.
- `utils/geoPhotoSelection.ts`: `favorites_only?: true`; `hasGeoPhotoSelection`
  beachtet es. Entfernen setzt `undefined`, nie `false`.
- `utils/events.ts`: Thema `favorites` in `EventTopic` und `ALL_TOPICS`.
- `utils/favorites.ts` (Favoritenspeicher): Überschreibungen
  `Map<imageId, boolean>` je verifizierter Bibliotheks-ID, `useFavorite(id,
serverValue)`, `subscribeToFavoriteChanges`. Quelle sind eigene Änderungen
  (optimistisch, Rücksprung bei Fehler, jeweils letzter gewünschter Zustand je
  Foto) und `favorites`-Ereignisse (nur mit passender `library_id`). Springt
  `revision` oder ist `image_ids` leer, melden die Abonnenten „unbekannte
  Änderung“; Ansichten mit aktivem Favoritenfilter laden dann neu.
  Bibliothekswechsel leert den Speicher.
- `components/shared/FavoriteToggle.tsx` + `favorite-toggle.css`: Inline-SVG-Herz
  (leer/gefüllt, `currentColor`) nach dem Vorbild `TaskActionIcon`; neues Token
  `--theme-favorite` für helles und dunkles Theme mit mindestens 3:1 Kontrast,
  nicht `--theme-danger`. Fester zugänglicher Name „Favorit: {Dateiname}“
  bzw. „Favorit“ in Kopfzeilen, Zustand nur über `aria-pressed`; `title`
  „Als Favorit markieren“ / „Aus Favoriten entfernen“. Während der Anfrage
  `aria-busy`, nicht `disabled`, damit der Fokus bleibt. `stopPropagation`
  für Maus und Tastatur. Varianten `overlay` (Kachel), `toolbar`
  (Galerie, mit sichtbarer Beschriftung „Favorit“ im kompakten Fenster, weil
  dort Symbole in Knöpfen ausgeblendet werden), `badge` (nur Anzeige).
  Fehler erscheinen über eine kleine `role="alert"`-Meldung der Komponente.

### Bedienstellen für das Herz

| Ansicht                                                 | Herz setzen                                                                                                                                                                                                                                     | Anzeige / Filter                                                                                                                                                             |
| ------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Bilder (`ImageGrid`)                                    | Herz **unten rechts** auf der Kachel (oben rechts sitzt „n Speicherorte“, oben links Pfad/Ordner und Auswahl): bei Favoriten dauerhaft gefüllt, sonst bei Hover/Fokus; bei `hover: none` immer sichtbar. Im Auswahlmodus nur Anzeige (`badge`). | Filter „Favoriten“                                                                                                                                                           |
| Kontextmenü „Fotoaktionen“                              | „Als Favorit markieren“ / „Aus Favoriten entfernen“; bei Mehrfachauswahl „Auswahl zu Favoriten hinzufügen (n)“ und „Auswahl aus Favoriten entfernen (n)“                                                                                        | –                                                                                                                                                                            |
| Auswahlleiste „Fotoauswahl“                             | „Zu Favoriten“ / „Aus Favoriten“ für alle ausgewählten Fotos, auch nicht geladene IDs                                                                                                                                                           | –                                                                                                                                                                            |
| Galerie (`FullscreenImageGallery`, alle fünf Gastgeber) | Herz in der Kopfzeile vor „Zum Album“; Taste **F** ohne Modifikatoren, nicht bei `isComposing`/`repeat`, nicht in Eingaben, Auswahllisten und `.gallery-details`; `aria-keyshortcuts="F"`                                                       | –                                                                                                                                                                            |
| Personenprofil (Fotos, `PersonDirectory`)               | über Kachel und Galerie                                                                                                                                                                                                                         | Umschalter „Favoriten“ in der Fotoliste                                                                                                                                      |
| Gesichtsgruppen, Zuordnungsprüfung, Importprüfung       | kein Herz an Gesichtsausschnitten; die geöffnete Galerie bietet es (gleicher Zustand für mehrere Gesichter desselben Fotos über den Speicher)                                                                                                   | –                                                                                                                                                                            |
| Karte (`MapGallery`, Stoppliste)                        | Herz als Geschwister-Overlay neben dem Kachelknopf in `MapPhotoTile` (kein verschachtelter Knopf; Raster und Fokusrückgabe `data-gallery-index` erhalten)                                                                                       | Kartenfilter „Favoriten“; wirkt auf Punkte, Jahre, Summen, Fotos, Reiseverlauf, Reisen und beobachtete Orte; Chip und Zurücksetzen wie beim Album; Zustand in `MapWorkspace` |
| Fotobuch (`MapAlbumDialog`)                             | –                                                                                                                                                                                                                                               | Übernimmt den Favoritenfilter der Karte im Entwurf                                                                                                                           |
| Inhalts- und Ähnlichkeitssuche                          | Herz als Anzeige an Treffern                                                                                                                                                                                                                    | Suche innerhalb der aktuellen Auswahl inklusive Favoritenfilter; „In Bilder öffnen“ behält ihn                                                                               |
| Fotovergleich                                           | Herz je Foto, nur wenn vollständige Fotodaten vorliegen (Bilder); in der Zuordnungsprüfung nicht                                                                                                                                                | –                                                                                                                                                                            |
| Alben                                                   | Alben öffnen in Bilder; dort Herz und Filter                                                                                                                                                                                                    | Album + Favoriten kombinierbar                                                                                                                                               |
| Dateinamen                                              | – (bewusst zurückgestellt, siehe unten)                                                                                                                                                                                                         | –                                                                                                                                                                            |

### Filter in der Bilder-Ansicht (`PeoplePage`, `LibraryFilterBar`)

- Umschaltknopf „Favoriten“ mit Herzsymbol in der Werkzeugzeile neben „Alben“
  (`filter-bar__control`, `aria-pressed`, `data-help-anchor="photo-favorites"`).
  Der Zustand lebt in `geoSelection.favorites_only`; Umschalten ruft
  `checkpoint()` wie `setDateRange`, damit Zurück/Vorwärts funktioniert. Die
  Auswahl liegt im Verlaufszustand (`#/bilder/auswahl`), nicht in der Adresse.
- Aktiver Filter erscheint als Chip „Favoriten“ mit „Favoritenfilter entfernen“
  wie die Album- und Zeitraumchips; „Filter zurücksetzen“ entfernt ihn.
- Gespeicherte Filter: `PhotoFilter.favoritesOnly`; `fits` und `onApply`
  berücksichtigen es; ein gespeicherter Filter ohne Feld entfernt den
  Favoritenfilter.
- Die Karte führt einen eigenen Favoritenfilter im Kartenzustand. „In Bilder
  öffnen“ aus Karte und Suche übernimmt ihn in die Auswahl von Bilder.
- Leerer Zustand bei aktivem Filter: „Noch keine Favoriten. Markiere Fotos mit
  dem Herz, um sie hier zu sammeln.“ bzw. „Keine Favoriten für diese Filter.“
- Entfernt man bei aktivem Filter ein Herz, lädt die Liste neu und das Foto
  verschwindet; die offene Galerie bleibt auf dem Foto (bestehendes Verhalten).
- Ohne aktiven Filter lädt eine Herzänderung keine Liste neu.

### Aktualisierung

Der Speicher aktualisiert alle sichtbaren Herzen sofort. Ansichten mit aktivem
Favoritenfilter (Bilder, Personenfotos, Karte) laden bei einer Änderung neu,
sonst nicht. Andere Ereignisse und Prüfwarteschlangen sind nicht betroffen.

## Dokumentation und Hilfe

- `CHANGELOG.md` → `Unreleased` → `Neu`: ein Eintrag zu Herz und Filter.
- README „Bilder, Galerie und Import“ (Herz, Taste F, Filter) und Kartenabschnitt.
  Screenshots prüfen und bei sichtbarer Änderung ersetzen.
- In-App-Hilfe: Schritt „Favoriten“ mit Anker am Filterknopf in dem Thema, das
  die Bilder-Werkzeugzeile erklärt; die Taste F im Gallerieschritt nennen.

## Tests

Backend (`backend/tests/test_favorites.py`):

- Setzen, Entfernen, Idempotenz, 404 für unbekannte Einzel-ID, Mehrfach-IDs mit
  unbekannten Einträgen, Ereignis mit Revision.
- Filter: GET und POST `/api/images` nur mit Favoriten und kombiniert;
  Personenfotos; Karte (Jahre, Punkte, Summen, Bilder, Auswahl); Reiseverlauf
  mit ausgeblendetem Nicht-Favoriten zwischen zwei Favoritenstopps;
  beobachtete Orte; Inhalts- und Ähnlichkeitssuche; Album hinzufügen per
  Auswahl nur mit Favoriten; Fotobuch-Entwurf.
- `is_favorite` in Galerie-, Detail-, Karten- und Suchantworten; Bildcache ist
  nach dem Umschalten ungültig.
- Dubletten (beide / nur Dublette Favorit); Löschen entfernt den Favoriten;
  Bereinigung zählt und erkennt Änderungen; gespeicherte Filter mit und ohne
  `favoritesOnly`; ältere Datenbank ohne Tabelle; kein Abgleichseintrag.

Frontend:

- `tests/navigation.test.cjs`: `favorites_only` bleibt im Verlaufszustand
  (auch mit mehr als 200 IDs).
- Neuer Browserablauf `tests/favorites-flow.cjs`: Herz an Kachel, Filter und
  Chip, Taste F in der Galerie (Strg+F und F in Eingaben ignoriert),
  Mehrfachauswahl, Kontextmenü, Kartenfilter, gespeicherter Filter, kein
  Neuladen aller Seiten ohne aktiven Filter, Desktop- und kompaktes Fenster.

## Abnahme

- `./scripts/check-all.sh` grün; gezielte Backendtests; `./scripts/check-ui.sh`
  mit dem neuen Ablauf.
- Manuell bzw. per Browserablauf: Herz in jeder Ansicht der Tabelle, Filter in
  Bildern, Personenprofil und Karte, Kombination mit Album, Zeitraum, Suche und
  Person, Tastatur und zugängliche Namen, schmales Fenster.

## Nicht Teil dieses Umfangs

- Favoritenfilter in „Dateinamen“: berührt Liste, Zählung, Vorschau und
  Umbenennen samt Ausnahmen bei geringem Nutzen; später möglich.
- Markieren einer ganzen gefilterten Auswahl ohne Mehrfachauswahl.
- Abgleich zwischen gemeinsamen Bibliotheken, Sternebewertungen, Sortierung
  nach Favorisierungszeit, Schreiben in Bilddateien (XMP).

## Review-Ergebnis

Das unabhängige Review bestätigte Datenmodell, Fremdschlüssel, Routen,
Schreibsperre, Cache-Umgehung bei Auswahlen und die fehlende Synchronisierung.
Übernommene Korrekturen: eigenes Ereignisthema statt `clusters`; keine
Auswahlvariante für das Markieren; leere-Auswahl-Prüfung bei Alben;
gespeicherte Filter im Backend erlauben; Reiseverlauf, Kartensummen, Fotobuch,
Inhalts- und Ähnlichkeitssuche ausdrücklich angebunden; Verlaufszustand statt
Adresse; gemeinsamer Favoritenspeicher für alle Galerie-Gastgeber; Herz unten
rechts; fester zugänglicher Name mit `aria-pressed` und `aria-busy`;
Tastenkürzel abgesichert; eigenes Farbtoken; Dateinamen-Filter zurückgestellt;
Bereinigungsvorschau ergänzt.
