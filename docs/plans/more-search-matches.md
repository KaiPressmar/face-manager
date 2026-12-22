# Mehr Treffer in Inhalts- und Ähnlichkeitssuche

## Ziel

„Fotos nach Inhalt suchen“ und „Ähnliche Fotos“ zeigen heute höchstens 24
Treffer. Künftig ermittelt Face Manager bis zu 200 Treffer in einem Durchgang
und blendet sie im Dialog schrittweise ein. „Treffer in Bilder öffnen“
übernimmt alle gefundenen Treffer.

## Plan und unabhängiger Review

Zwei Review-Runden prüften Backend, Bedienung und Barrierefreiheit, Tests und
Ablauf sowie die Sicht der Nutzer. Der umsetzungsreife Plan berücksichtigt
folgende Änderungen.

| Befund                                                                                                                                                                                               | Entscheidung                                                                                                                                                                                                                                                                                             |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Ein wachsender Anfrageparameter würde für jede Stufe den ganzen Index erneut durchsuchen und Beispielbilder erneut hochladen. Ein Zwischenspeicher müsste Vektor und Fingerabdruck gemeinsam halten. | Der Server ermittelt einmal bis zu 200 Treffer. Der Dialog blendet sie ohne neue Anfrage ein. Es gibt keinen neuen Anfrageparameter und keinen neuen Zwischenspeicher.                                                                                                                                   |
| Die Rangfolge kostet bei 100.000 Fotos mit 200 statt 24 Treffern rund 0,5 ms mehr. Die Antwort wächst auf etwa 20 KB.                                                                                | Die Tiefe 200 ist unkritisch. Die Zeitgrenze von 5 s bleibt unverändert.                                                                                                                                                                                                                                 |
| Der Verlauf speichert höchstens 200 Foto-IDs (`MAX_HISTORY_PHOTO_IDS`). Darüber geht die Auswahl bei „Zurück“ oder Neuladen verloren.                                                                | Die Suchtiefe beträgt genau 200. Ein Test stellt sicher, dass sie die Verlaufsgrenze nicht überschreitet.                                                                                                                                                                                                |
| Die Inhaltssuche hat keine Mindestähnlichkeit. „Mehr als 200“ trifft deshalb fast immer zu. Eine Aufforderung, den Suchbereich einzugrenzen, wäre ein Dauerhinweis.                                  | Die Antwort meldet `truncated` und die Zahl der bewerteten Fotos (`candidates`). Die Oberfläche zeigt einen sachlichen Hinweis erst, wenn alle Treffer eingeblendet sind. Ähnlichkeitswerte erscheinen nicht. Eine Mindestähnlichkeit für Text folgt erst nach einer Auswertung mit echten Bibliotheken. |
| Bei „Ähnliche Fotos“ sagt `truncated` nichts über weitere deutliche Treffer, weil der 0,55-Filter erst im Dialog greift.                                                                             | Der Hinweis „200 ähnlichste Fotos“ erscheint nur, wenn auch der letzte gelieferte Treffer den Filter besteht oder schwächere Treffer eingeblendet sind.                                                                                                                                                  |
| Die gefilterte Liste entsteht bei jedem Rendern neu. Ein Zurücksetzen anhand dieser Liste würde ständig auslösen.                                                                                    | Die Zahl der eingeblendeten Treffer wird nur bei einem neuen Serverergebnis und in `clearResults` zurückgesetzt. Beim Umschalten auf schwächere Treffer bleibt sie erhalten.                                                                                                                             |
| Die Vergleichsansicht sucht im sichtbaren Ausschnitt.                                                                                                                                                | Der Vergleich bezieht sich auf die vollständige gefilterte Liste.                                                                                                                                                                                                                                        |
| Nach dem letzten Einblenden verschwindet der Knopf, und der Fokus fiele auf die Seite.                                                                                                               | Der Fokus springt nach dem Rendern auf den ersten neuen Treffer, ermittelt über die ID. Ohne neuen Treffer springt er auf die Trefferüberschrift. Dasselbe gilt für „Auch schwächere Ergebnisse zeigen“.                                                                                                 |
| Hinweise im Live-Bereich würden bei jedem Einblenden erneut vorgelesen.                                                                                                                              | `role="status"` enthält nur die kurze Zählung. Hinweise zu vorbereiteten Fotos und zur Obergrenze stehen in einem eigenen Absatz ohne Live-Ansage.                                                                                                                                                       |
| Wird die Obergrenze vor dem Anhängen von `+1` angewendet, ist `truncated` an der Grenze nie wahr. Mehrere Rückgabewege liefern heute eine leere Liste.                                               | Zuerst wird auf 200 begrenzt, dann sucht der Heap `limit + 1` Treffer. Alle Rückgabewege liefern `truncated` und `candidates`. Das gilt auch für einen leeren Suchbereich, einen fehlenden Index und den Zwischenspeicher der Textsuche.                                                                 |
| Die Browserabläufe laufen über `check-ui.sh`, nicht über `check-all.sh`.                                                                                                                             | Die Logik fürs Einblenden bekommt einen Unit-Test (`*.test.cjs`). Die Abläufe werden zusätzlich mit `check-ui.sh` geprüft.                                                                                                                                                                               |
| WLAN-Zugriff erreicht die Suchen nicht (`lan_access.py` leitet nur `/api/lan/*` weiter).                                                                                                             | Für den WLAN-Zugriff ist nichts anzupassen.                                                                                                                                                                                                                                                              |

## Backend

- `backend/services/visual_search.py`:
  - `_MAX_RESULTS` wird durch die öffentliche Konstante `RESULT_DEPTH = 200` ersetzt.
  - `_rank_batches` begrenzt zuerst auf `RESULT_DEPTH` und hält dann `limit + 1` Treffer im Heap. Es liefert die Treffer, `truncated` und `candidates`, die Zahl der gültig bewerteten Fotos.
- `similar()`, `search_image()` und `search_text()` geben in allen Rückgabewegen `truncated` und `candidates` zurück. Das gilt auch für den Zwischenspeicher der Textsuche, dessen Tupel um diese Felder erweitert wird.
- `backend/api/visual_search.py` und `backend/api/semantic_search.py` rufen den Service mit `limit=RESULT_DEPTH` auf. Das Format der Anfragen bleibt gleich.
- Gemäß `AGENTS.md` kommt nichts in `app.py` oder `storage.py`.

## Oberfläche

- **Typen:** `VisualSearchResult` erhält `truncated?: boolean` und `candidates?: number`.
- **Neuer Hook** `components/visual-search/useRevealedMatches.ts` mit reiner Hilfsfunktion für den Unit-Test:
  - Er liefert `visible`, `hasMore`, `showMore` und `firstNewId`.
  - Pro Schritt kommen 24 Treffer hinzu. Zurückgesetzt wird über einen Ergebnisschlüssel.
- **Knopf „Weitere Treffer anzeigen“:** Er steht direkt unter dem Raster. Die übrigen Aktionen bleiben in der Werkzeugzeile.
- **Status** (`role="status"`, über `countWithLabel`): „24 von 137 Treffern angezeigt“ bzw. „137 Treffer“, wenn alle eingeblendet sind.
- **Hinweis an der Obergrenze** (eigener Absatz, nur bei `truncated` und vollständig eingeblendeter Liste):
  - Inhaltssuche: „Angezeigt werden die 200 passendsten Fotos. Mit einem genaueren Suchbegriff oder einem kleineren Zeitraum findest du gezielter.“
  - Ähnliche Fotos: „Angezeigt werden die 200 ähnlichsten Fotos.“
- **VisualSearchDialog:**
  - Zuerst wirkt der 0,55-Filter, Varianten werden immer gezeigt. Danach blendet der Dialog weitere Treffer ein.
  - „Auch schwächere Ergebnisse zeigen“ erscheint erst, wenn alle deutlichen Treffer eingeblendet sind.
  - `clearResults` und damit auch Wiederholen, Wechsel des Suchbereichs und Wechsel der Vorlage setzen die eingeblendete Zahl zurück.
- **SemanticSearchDialog:** Eine neue Suche setzt die Zahl zurück. Einblenden löst keine Anfrage aus und lässt das Suchfeld frei.
- **„Treffer in Bilder öffnen“:** Der Knopf heißt jetzt „Alle 137 Treffer in Bilder öffnen“ und übergibt alle gefundenen Treffer der aktuellen Liste, höchstens 200. Bei „Ähnliche Fotos“ ist das die gefilterte Liste.
- **Darstellung:** Kein neues Scroll-CSS. Der Dialog scrollt bereits. `Thumbnail` lädt Vorschaubilder verzögert (`loading="lazy"`).

## Tests

- **Backend**, mit `ColourEncoder` und kleinen Grenzen:
  - `truncated` bei genau `limit` und bei `limit + 1` Kandidaten.
  - Grenze bei `RESULT_DEPTH`, mit gepatchter Konstante.
  - Ausschluss der Quelle und Varianten mit niedriger Ähnlichkeit.
  - Leerer Suchbereich und fehlender Index.
  - Der Zwischenspeicher der Textsuche liefert `truncated` und `candidates`.
  - Die Routen übergeben `RESULT_DEPTH`.
  - `RESULT_DEPTH` ist höchstens `MAX_HISTORY_PHOTO_IDS`. Der Test liest `frontend/src/utils/navigation.ts`.
- **Unit-Test** (`frontend/tests/revealed-matches.test.cjs`): Schritte von 24, Grenzen bei 24 und 48, Zurücksetzen, `firstNewId`.
- **`navigation.test.cjs`:** 200 IDs bleiben im Verlauf, 201 nicht.
- **Abläufe** (`semantic-search-flow.cjs`, `visual-search-flow.cjs`, erzeugte Mock-Listen mit 20, 60 und 201 Einträgen):
  - Der Knopf erscheint oder fehlt richtig.
  - Fokus und Statustext stimmen.
  - Der Hinweis an der Obergrenze erscheint erst am Ende.
  - Reihenfolge mit dem 0,55-Filter.
  - Zurücksetzen bei neuer Suche und neuer Vorlage.
  - „Alle … Treffer in Bilder öffnen“ übergibt alle IDs.
  - Bestehende Prüfungen auf den Knopfnamen „Treffer in Bilder öffnen“ werden angepasst.

## Doku, Changelog und Prüfung

- **`CHANGELOG.md`**, `Unreleased`, **Verbessert**: „Die Suche nach Inhalt und nach ähnlichen Fotos findet jetzt bis zu 200 Treffer. Weitere Treffer blendest du schrittweise ein und kannst alle in Bilder öffnen.“
- **README und Hilfe:** README Zeilen 84 und 86 sowie `helpTopics.ts` ergänzen. Fehlt in der Hilfe ein Eintrag zur Inhaltssuche, kommt einer dazu.
- **Screenshots** der beiden Suchdialoge (`semantic-photo-search*.webp`, `visual-photo-search*.webp`) nach `docs/screenshots/maintenance.md` neu aufnehmen, weil sich Knöpfe ändern.
- **Prüfung:**
  - `python3 scripts/changelog.py check`, `./scripts/check-all.sh` und `./scripts/check-ui.sh`.
  - Von Hand im Desktopfenster und im kompakten Fenster, mit vergrößertem Text und nur mit der Tastatur.

## Zurückgestellt

- Mindestähnlichkeit oder Kennzeichnung schwacher Treffer in der Inhaltssuche, erst nach einer Auswertung mit echten Bibliotheken.
- Sortierung „Nach Relevanz“ in „Bilder“ für geöffnete Treffer.
- Ein einstellbarer Schwellenwert für die Ähnlichkeit.
- Mehr als 200 Treffer, das würde einen Umbau des Verlaufs voraussetzen.
