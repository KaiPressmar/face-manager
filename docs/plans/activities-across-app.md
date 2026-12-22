# Aktivitäten durch die ganze Anwendung

**Ziel:** Wer auf etwas wartet, soll erkennen, was gerade passiert, warum es
gegebenenfalls wartet, was schon nutzbar ist und wo es weitergeht. Die
Fachansicht erklärt den Vorgang an Ort und Stelle; **Aktivitäten** behält ihn
beim Ansichtswechsel im Blick. Beide zeigen denselben Zustand.

Dieser Plan baut auf [Karte, Alben und Aktivitäten](photo-map-and-activities.md#aktivitäten)
und [Hintergrundarbeit und Fotosuche](background-work-and-photo-search.md) auf.
Der ergänzende [Design- und Layoutplan](app-design-and-layout.md) legt fest,
wie diese Rückmeldungen in die übrige Oberfläche passen.
Für Hinweise zu nicht erreichbaren Ordnern und laufende Ordnerprüfungen ist
die [verlinkbare Ordnerverwaltung](app-design-and-layout.md#6-bilderordner-als-eigene-verlinkbare-arbeitsfläche)
das gemeinsame Ziel.
Er ändert weder Aufgabenprioritäten noch Import-, Speicher- oder Abbruchregeln.

### Recherche: Was Face Manager übernimmt – und was nicht

| Referenz                                                                                                                                                                                                                                                                                                  | Konkrete Entscheidung für Face Manager                                                                                                                                                                                                                                                                                        |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [Adobe Lightroom Classic: Sync-Status](https://helpx.adobe.com/lightroom-classic/desktop/technical-support/workflow-issues/sync-issues/sync-faq.html), [Apple Fotos: Bibliotheksstatus](https://support.apple.com/en-ug/119921)                                                                           | Ein fester Einstieg gibt den Überblick; Details und betroffene Fotos liegen im passenden Kontext. Face Manager übernimmt die Staffelung **Kopfleiste → Aufgabe → Ergebnis**, nicht die Optik oder Cloud-Logik. Gründe und Aktionen müssen auch ohne Hover erreichbar sein.                                                    |
| [Microsoft Fluent 2: Skeletons](https://fluent2.microsoft.design/components/web/react/core/skeleton/usage/), [Apple HIG: Fortschritt](https://developer.apple.com/design/human-interface-guidelines/progress-indicators)                                                                                  | Platzhalter nur für einen bekannten Aufbau beim Erstabruf, nicht für einen unbestimmt langen Hintergrundprozess. Task-Status an einem festen Ort; bei bekanntem Fortschritt ein beschrifteter Balken, sonst eine Phase ohne Prozent. Ein später bekannter Wert darf nicht Status-Text, Bedienelemente oder Liste verschieben. |
| [Apple HIG: Feedback](https://developer.apple.com/design/human-interface-guidelines/feedback), [GOV.UK: Notification banner](https://design-system.service.gov.uk/components/notification-banner/), [Fluent 2: Message bar](https://fluent2.microsoft.design/components/web/react/core/messagebar/usage/) | Rückmeldung zuerst am betroffenen Inhalt. Ein globaler Hinweis ist für einen relevanten Übergang außerhalb dieser Ansicht gedacht, nicht als Kopie jeder Statuszeile. Ein Problem, das eine Aktion erfordert, darf nicht nur in einer kurzlebigen Meldung stehen.                                                             |
| [W3C: Statusmeldungen](https://www.w3.org/WAI/WCAG22/Understanding/status-messages.html), [WAI-ARIA: Fortschritt](https://www.w3.org/TR/wai-aria/#progressbar), [WCAG 2.2: Bewegung und Aktualisierung](https://www.w3.org/WAI/WCAG22/Understanding/pause-stop-hide.html)                                 | Status ohne Fokuswechsel zugänglich machen. Dekorative Dauerschleifen vermeiden; Animation aus und Aufgabe pausieren sind verschiedene Dinge. Live-Ansagen an sinnvollen Meilensteinen statt bei jedem Fortschrittswert.                                                                                                      |
| [web.dev: Layoutstabilität](https://web.dev/articles/optimize-cls), [web.dev: Reaktionszeit](https://web.dev/articles/optimize-inp)                                                                                                                                                                       | Platz für Medien, Hinweis und Aktionen vor dem Erscheinen vorsehen und die Bedienbarkeit unter Last nachmessen. Messwerte sind Vergleichswerte für die lokalen Testabläufe, keine pauschalen Web-Vitals-Zusagen für die Desktop-App.                                                                                          |

## 1. Was heute fehlt

**Beobachtung in der laufenden App:** Während eines laufenden Imports stieg der
Fortschritt von 54 auf 81 Prozent. „Gesichtsgruppen aufräumen“ wartete. Die
Vorschlagsanfragen antworteten schnell, aber die Berechnung stand noch aus. In
der Prüfansicht blieb „Vorschläge werden geladen …“ stehen; in Aktivitäten
fehlte die wartende Vorschlagsarbeit. Nach Abschluss waren zwei Vorschläge
sichtbar. Das ist kein hängender Abruf, sondern ein nicht erklärter
Abhängigkeitszustand.

**Nachprüfung an der Testinstanz:** Der abgeschlossene Import meldete 1.575
verfügbare Fotos, 7 übersprungene Dateien und 1.321 Gesichter zur Prüfung.
„Fotos ansehen“ öffnete die exakt gefilterte Fotoliste, „Neue Gesichter prüfen“
den passenden Importfilter. Diese Ergebnisübergänge behalten. Die Speicherwarnung
führte mit „Bilder öffnen“ nur auf die allgemeine Fotoseite; gleichzeitig meldete
die Live-Region „Alle Hintergrundaufgaben abgeschlossen“. Beides kann zutreffen,
aber die Zusammenfassung muss den verbliebenen Handlungsbedarf mitbenennen.
Escape schloss das Menü und gab den Fokus an „Aktivitäten“ zurück.

**Weiterer Ladefall:** Nach Navigation vom Importfilter zu Vorschlägen zeigte
die Testinstanz zunächst „Keine Vorschläge offen“. Die API meldete für
„Einzelne Gruppen“ fertig/0 und für „Pro Person“ fertig/1. Nach dem Neuladen
erschien „Pro Person 1“, „Einzelne Gruppen“ blieb im ausgeblendeten Browser-Tab
aber bei „wird geladen“. Das belegt einen Unterschied zwischen Anzeige und
Serverstand im ausgeblendeten Tab, keinen hängenden Worker und noch keinen
Nachweis für dasselbe Verhalten bei sichtbarem Tab. Als eigener Regressionstest:
verdeckter Tab → Abschluss → zurück in den sichtbaren Tab, ohne Neuladen oder
Moduswechsel.

- Die [Prüfansicht](../../frontend/src/components/clusters/ClusterPage.tsx)
  fasst „Abruf läuft“ und „Berechnung steht aus“ zusammen. Die
  [Vorschlags- und Prüfworker](../../backend/app.py) signalisieren neue Daten,
  melden aber keinen nutzbaren Arbeitszustand an Aktivitäten.
- Die [Aktivitätenzentrale](../../frontend/src/components/import/BackgroundTasksStatus.tsx)
  setzt mehrere Feeds zusammen. [Fotoindizes](../../frontend/src/components/import/PhotoIndexActivity.tsx)
  liefern bereits gute Detailinformationen, werden aber separat abgefragt.
  Sie und der geteilte Ordner fließen nicht wie andere Aufgaben in die
  Kopfleisten-Zusammenfassung ein. Außerdem unterscheiden deren Zähler nicht
  durchgängig „wartet“, „pausiert“ und „wird beendet“.
- Der [gemeinsame Hintergrundfeed](../../backend/services/background_activities.py)
  kennt derzeit nur wenige Zustände und behält jeweils einen Eintrag pro
  Aufgabenart. Aufträge derselben Art, Wartegründe und ein Wechsel der
  Bibliothek brauchen einen eindeutigen Bezug. Die vorhandenen Spezialfeeds
  sind nicht das Problem: Sie bleiben für Steuerung und Detaildaten zuständig.

## 2. Verbindliches UX-Muster

| Zustand                                                | Anzeige                                                                                     | Wann die App einen nächsten Schritt anbietet                                                                                                                                                             |
| ------------------------------------------------------ | ------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Abruf                                                  | „Vorschläge werden geladen …“ nur während des tatsächlichen Abrufs                          | Bei einem Abruffehler „Erneut laden“; keine Hintergrundaufgabe dafür erzeugen.                                                                                                                           |
| Wartet automatisch                                     | „Wartet auf den Bildimport“ oder „Wartet auf freie Rechenleistung“                          | Zum eindeutig blockierenden Auftrag verlinken; bei mehreren oder unbekannten Aufträgen „Importe ansehen“. Kein „Fortsetzen“, wenn der Start automatisch erfolgt.                                         |
| Arbeitet                                               | Tätigkeitsname plus echte Phase, z. B. „Vorschläge werden berechnet“                        | Wenn vorhanden: „Bisherige Vorschläge prüfen“. Fortschritt als Zähler mit Einheit; Prozent und Restzeit nur bei belastbarer Gesamtmenge bzw. Schätzung.                                                  |
| Pausiert oder braucht Hilfe                            | Unterscheiden: manuell pausiert, vorübergehend automatisch unterbrochen oder Eingriff nötig | „Fortsetzen“, „Jetzt erneut prüfen“ oder „Speicherort ändern“ nur, wenn die Aktion im betreffenden Zustand möglich ist. Den Wiederanlauf erklären.                                                       |
| Wird beendet                                           | „Hält nach dem aktuellen Schritt an“ bzw. „Wird abgebrochen“                                | Sagen, ob bereits gespeicherte Ergebnisse erhalten bleiben. Nicht „abgeschlossen“ anzeigen, bevor die Arbeit wirklich beendet ist.                                                                       |
| Fertig, mit Hinweisen, fehlgeschlagen oder abgebrochen | Ergebnis und Folgen: z. B. „851 Fotos verfügbar · 7 Dateien übersprungen“                   | Ergebnis oder betroffene Einträge öffnen; Wiederholen, Hilfe oder Wiederherstellung nur dort anbieten, wo es sicher und unterstützt ist. „Keine Vorschläge“ ist ein erfolgreiches Ergebnis, kein Fehler. |

**Was global sichtbar wird:** Arbeit, die nach einem Ansichtswechsel weiterläuft,
eine andere sichtbare Funktion warten lässt, einen Eingriff braucht oder ein
später relevantes Ergebnis erzeugt. Kurze Sucheingaben, einzelne Bildvorschauen
und kleine Änderungen erklären sich lokal. Eine Warnung (etwa ein nicht
erreichbarer Ordner) ist kein laufender Auftrag: Sie bleibt sichtbar, darf
aber Zähler und Bereitschaft nicht verfälschen. Detail- und globale Anzeige
sollen nicht dieselbe Meldung doppelt vorlesen.

**Arbeitszustand, Ergebnisstand und Verbindung sind getrennt.** „Arbeitet“
antwortet nicht darauf, ob der Nutzer bereits Ergebnisse prüfen kann. Dafür
unterscheiden wir: noch kein veröffentlichter Stand, aktueller Stand, älterer
noch prüfbarer Stand und älterer nur lesbarer Stand. Ein Verbindungsverlust
markiert den letzten bekannten Stand, setzt aber keinen laufenden Auftrag auf
„fehlgeschlagen“. Abruffehler („Vorschläge konnten nicht abgerufen werden“) und
bestätigter Berechnungsfehler („Vorschläge konnten nicht berechnet werden“)
haben verschiedene Aktionen. „Keine Vorschläge“ erst nach vollständiger,
veröffentlichter Berechnung für Bibliothek und gewählten Modus anzeigen,
nicht bei pausiertem Abruf, fehlender Antwort oder einem Teilergebnis.

## 3. Ladeanzeigen, die erklären statt nur zu drehen

| Wo und was                                              | Beibehalten / verbessern                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               | Verbindung zu Aktivitäten                                                                                                                                                                                                               |
| ------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Prüfbereiche, Vorschläge und Profile**                | Reiter und Zähler sollen „noch nicht abgefragt“, „Abruf läuft“, „0 Treffer“ und „Daten werden berechnet“ unterscheiden. Ein versteckter Reiter zeigt den letzten bekannten Wert oder einen neutralen Platzhalter, keinen Dauer-Spinner. Bei Rückkehr aktuellen Stand abrufen, ohne Fokus, Abwahl oder Scrollposition zu verlieren. Gruppen-Paginierung zeigt den Loader an der zusätzlichen Seite, nicht über der gesamten Liste.                                                                                                      | Bei tatsächlich wartender oder laufender Berechnung denselben Wartegrund und „In Aktivitäten ansehen“ zeigen. Vorschau-/Profilabrufe und „Weitere Gruppen laden“ bleiben lokal.                                                         |
| **Bilder, Galerie, Personenverzeichnis und Dateinamen** | Erste Seite mit stabilen Platzhaltern, danach vorhandene Inhalte behalten. Änderungen an Suche/Filter getrennt benennen, z. B. „Neue Treffer werden geladen“; alte Treffer als solche kennzeichnen und keine Sammelaktion auf den falschen Filter zulassen. Foto-Vorschau, Original und nächstes Foto unterscheiden; ein fehlendes Original nicht mit einem Dauer-Loader verdecken. Auswahl aller Treffer zeigt den echten Zähler und „Abbrechen“. Bei Dateinamen klar trennen: Liste laden, Änderungen prüfen und Dateien umbenennen. | Suche, Blättern, Fotoabruf und reine Auswahl bleiben lokal. Nur wenn z. B. das Original fehlt oder ein tatsächlich laufender Import bzw. eine lange Umbenennung relevant ist, zum passenden Auftrag oder zur Speicherwarnung verlinken. |
| **Karte, Alben und Fotobuch**                           | Kartenkacheln, Fotos im Ausschnitt, Reiseverlauf und Druckvorschau dürfen unabhängig erscheinen. Ein Loader in der betroffenen Fläche statt einer Sperre der ganzen Karte. Bei Wechsel des Ausschnitts alte Daten nicht als neue Treffer ausgeben. Im Export zuerst auf Eingabe warten, dann „Druckdatei wird erstellt“ bzw. „Archiv wird geschrieben“ nur für die echte Phase.                                                                                                                                                        | Kacheln und einzelne Vorschauen bleiben lokal; fehlende Originale, laufender Standortabgleich oder langlebige Exporte erhalten den passenden Statuslink.                                                                                |
| **Inhalts- und Ähnlichkeitssuche**                      | Vier Schritte trennen: Suchstatus abrufen, Modell vorbereiten, Bibliothek indexieren, Treffer zur Anfrage suchen. Wenn möglich alte Treffer oder Teilergebnisse stehen lassen und „X von Y Fotos durchsucht“ nur bei belegbarer Bezugsmenge nennen. „Noch nicht vorbereitet“ ist weder „0 Treffer“ noch „Suche lädt“.                                                                                                                                                                                                                  | Modell- und Indexstand zu Aktivitäten verknüpfen; die kurze Anfrage selbst bleibt im Suchdialog. Bei Fehler Indexverwaltung oder Modellinstallation gezielt öffnen.                                                                     |
| **Aktivitäten, Ordner und Einstellungen**               | „Aufgaben werden geladen“ nur bis zur Antwort. Danach „Keine laufenden Aufgaben“, „Verbindung unterbrochen · letzter Stand …“ oder konkrete Fehlermeldung. „Wiederverbindung wird geprüft“ nur während tatsächlicher Prüfung, sonst „Ordner nicht erreichbar“. Sicherung: Speicherdialog, Erstellung und Ergebnis unterscheiden; Wiederherstellung: Prüfung, Wechsel und erneutes Öffnen unterscheiden.                                                                                                                                | Zum zuständigen Ordner oder zur Wiederherstellung führen. Warnungen sichtbar halten, aber nicht als Ladezustand zählen. Keine neue globale Zeile je Foto, Vorschau oder Polling-Abruf.                                                  |

**Ein gemeinsames Ladeverhalten, drei Stufen:**

1. **Kurzer Abruf:** sofort auf die Eingabe reagieren; flackernde Spinner bei
   sehr schnellen Antworten vermeiden, etwa visuell erst nach 200–300 ms
   anzeigen. Wenn noch kein Inhalt da ist, hält ein sparsamer Platzhalter den
   Platz frei. Bei einem Wiederabruf vorhandene Inhalte bevorzugen.
2. **Spürbare Wartezeit:** nach einem als Startwert zu prüfenden Intervall
   von etwa zwei Sekunden konkreten Text und gegebenenfalls den letzten
   gültigen Stand zeigen. Was kann man inzwischen tun? „Du kannst bereits
   importierte Fotos öffnen“ hilft mehr als „Bitte warten“. Prozent, Dauer
   oder Abbrechen nur bei tatsächlichem Fortschritt, einer belastbaren
   Schätzung oder einer echten Abbruchmöglichkeit. Keine animierten
   Scheinfortschritte und keine erfundenen Zeitversprechen.
3. **Lange Wartezeit oder Unterbrechung:** bei langlebiger Arbeit auf die
   konkrete Aktivität verlinken und die Ansicht benutzbar lassen, soweit es
   sicher ist. Bei einem tatsächlich abgebrochenen, fehlgeschlagenen oder
   technisch zeitüberschrittenen Abruf den Loader beenden und
   Wiederholen/Fallback anbieten; ein Zeitablauf des Hinweises allein ist
   kein Fehler. Beim Neuverbinden, Wiederanzeigen und Filterwechsel neu
   abgleichen; verspätete Antworten dürfen keinen alten Loader zurückbringen.

Für Erstabruf, weitere Seite, Aktualisierung und Hintergrundarbeit separate
Zustände verwenden. `aria-busy` nur an der tatsächlich aktualisierten Region,
Bedienelemente ohne Grund nicht sperren, Statuswechsel dezent ankündigen und
nicht jeden Tick vorlesen. Animationen respektieren reduzierte Bewegung;
beim Abschluss keinen Fokus ungefragt verschieben.

### Bewegung: dieselbe Formensprache in Fachansicht und Aktivitäten

Heute gibt es unterschiedliche Glanz- und Pulsanimationen für allgemeine
[Platzhalter](../../frontend/src/styles/neon.css), Gruppen und Dateinamen
[in den gemeinsamen Stilen](../../frontend/src/styles/global.css) sowie
[auf der Karte](../../frontend/src/components/map/map.css). Diese schrittweise
vereinheitlichen, ohne die Layouts, Farben oder Erkennbarkeit der einzelnen
Ansichten zu verlieren.

| Tatsächlicher Zustand                       | Entwurf                                                                                                                                                                                                                                                                              |
| ------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **Erster Abruf**                            | Formtreue Platzhalter in der Größe der späteren Foto-, Karten- oder Listenfläche. Bei spürbarem Abruf höchstens ein ruhiger Lichtverlauf pro sichtbarer Fläche, nicht pro Foto. Inhalt ersetzt den Platzhalter ohne Größen- oder Scrollsprung.                                       |
| **Aktualisierung / nächste Seite**          | Bisherigen Inhalt belassen; ein kleiner bewegter Indikator an der Überschrift bzw. direkt an „Weitere … laden“. Keine zweite Animation in der Kopfleiste für einen bloßen Abruf. Bei Filterwechsel bisherige Treffer als alten Stand kennzeichnen, nicht als neue Treffer behandeln. |
| **Wartet / pausiert / Verbindung fehlt**    | Statisches Symbol und verständlicher Grund. Kein Spinner, Glanz oder pulsierender Balken: Es wird gerade nicht gerechnet bzw. der aktuelle Stand ist unbekannt. „In Aktivitäten ansehen“ nur bei echter Aktivität.                                                                   |
| **Berechnung läuft, Gesamtmenge unbekannt** | Ein kleiner, ruhiger Indikator neben der echten Phase. Kein wandernder Fortschrittsbalken, der wie ein Prozentwert wirkt. Sobald ein Teil verwendbar ist, dort einen Link oder Hinweis statt eines zweiten Loaders anzeigen.                                                         |
| **Fortschritt messbar**                     | Schmaler Balken in der vorhandenen Akzentfarbe mit Zähler und Einheit. Nur bis zum zuletzt bestätigten Wert animieren; zwischen Meldungen nicht weiterlaufen lassen. Neue Phasen und geänderte Gesamtmengen kennzeichnen statt scheinbar zurückzuspringen.                           |
| **Fertig / fertig mit Hinweisen / Fehler**  | Bewegung stoppt unmittelbar. Der Platz bleibt für Ergebnis, Hinweis oder Aktion erhalten. Ein kurzer Wechsel von Symbol und Text reicht; keine Erfolgsanimation, die die Arbeit unterbricht, kein Rütteln bei Fehlern.                                                               |

**Richtwerte zum Testen:** Ein-/Ausblenden ca. 120–180 ms, echte
Fortschrittsschritte ca. 150–220 ms, langsamer Lichtverlauf ca. 1,6–2 s.
Das sind Entwurfswerte, keine Vorgaben aus den Quellen. Einen schnellen
Erfolg nie künstlich verzögern, um eine Animation zu Ende zu spielen.
Nur Deckkraft/Transformation animieren, wenn das Layout gleich bleiben soll;
keine flächigen Unschärfen oder endlosen Effekte im gesamten Raster. Bei
ausgeblendeten Tabs oder Bereichen keine Animation laufen lassen. Bei
`prefers-reduced-motion` nur statische Formen und direkt gesetzte Werte
verwenden. Bedeutung kommt immer aus Text und Symbol, nicht allein aus Farbe
oder Bewegung. Hell, dunkel, hoher Kontrast und kompakte Fenster gehören zur
Abnahme.

**Lang laufende Anzeigen:** Nicht wesentlichen Schimmer neben weiter
bedienbaren Inhalten spätestens nach fünf Sekunden statisch werden lassen.
Status und Fortschrittswerte bleiben lesbar. Nicht wesentliche laufende
Detailaktualisierungen im Aktivitätenmenü lassen sich durch Schließen
ausblenden, ohne den Auftrag zu stoppen; beim Öffnen gilt wieder der aktuelle
Stand. Text und Aktion liegen neben dem Balken, nicht im Balken. Für bekannte
Mengen ein beschriftetes natives `progress` verwenden; bei unbekanntem
Wert kein `value` bzw. kein `aria-valuenow`. Der Balken ist
[selbst keine Live-Region](https://www.w3.org/WAI/WCAG22/Techniques/aria/ARIA25):
wichtige Phasen und Ergebnisse werden einmal über `role="status"` gemeldet.

### Proaktive UI: am richtigen Ort zum richtigen Zeitpunkt

Die Oberfläche reagiert auf **relevante Zustandswechsel**, nicht auf einen
Timer oder jeden Fortschrittsschritt. In der Fachansicht steht der nächste
nützliche Schritt direkt bei der betroffenen Fläche. Außerhalb der Ansicht
genügt der Eintrag in Aktivitäten. Ein zusätzlicher Hinweis in der Kopfleiste
ist sinnvoll, wenn etwas eine Entscheidung braucht oder ein ausdrücklich
angeforderter langer Vorgang ein Ergebnis geliefert hat. Pro Lauf und Anlass
höchstens eine zusätzliche Meldung; keine Pop-ups für Routinearbeit, keine
automatischen Ansichtswechsel und kein unerwarteter Fokuswechsel.

**Entscheidung vor jeder Meldung:** Betrifft sie die aktuelle Ansicht, bleibt
sie dort. Ist das Ergebnis noch nicht relevant, reicht Aktivitäten. Ist
außerhalb der aktuellen Ansicht ein Eingriff nötig, zeigt die Kopfleiste
„Handlung nötig“ und öffnet beim Klick die betroffene Aufgabe. Nur wenn die
angeforderte Aktion ohne Entscheidung nicht sicher weitergehen kann, ist ein
Dialog angemessen. „Hinweis ausblenden“ stellt nur die Anzeige zurück und
pausiert keine Arbeit; ein unverändertes Problem darf nicht bei jedem
Polling oder Reconnect erneut aufspringen.

| Situation                                                   | Was die Person sieht und tun kann                                                                                                                                                                                                                                                                                          |
| ----------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Import läuft, Vorschläge warten**                         | Vorschläge: **„Wartet auf den Bildimport“**. Wenn bereits Fotos verfügbar sind: **„Importierte Fotos ansehen“** als nützliches Ziel, daneben der gezielte Link zur Aktivität. Ohne verfügbare Fotos kein leerer Ergebnislink. Bei mehreren blockierenden Importen zur Importübersicht statt zu einem beliebigen Auftrag.   |
| **Vorschläge werden berechnet, früherer Stand ist prüfbar** | Die Liste bleibt an Ort und Stelle. **„Vorschläge werden aktualisiert. Du kannst die bisherigen weiter prüfen.“** Neue Ergebnisse bei laufender Auswahl oder Tastaturbedienung ankündigen, statt die Liste unerwartet umzubauen. Wenn der alte Stand nur lesbar ist, sagen warum und Schreibaktionen entsprechend sperren. |
| **Suche ist teilweise vorbereitet**                         | **„Suche in den bereits vorbereiteten Fotos“** und Link **„Indexfortschritt ansehen“**. Sobald mehr Fotos durchsucht werden können, bei Bedarf **„Erneut suchen“** anbieten; die aktuelle Trefferliste nicht ungefragt austauschen.                                                                                        |
| **Speicher fehlt, Vorschau vorhanden**                      | Vorschau stehen lassen. **„Original nicht erreichbar. Die gespeicherte Vorschau ist verfügbar.“** Zum betroffenen Ordner verlinken; **„Jetzt erneut prüfen“** nur dort, wo die App tatsächlich prüfen kann.                                                                                                                |
| **Arbeit fertig oder Eingriff nötig**                       | Ergebnis direkt nutzbar machen: **„Neue Gesichter prüfen“**, **„Datei zeigen“** oder **„Betroffene Pfade ansehen“**. Bei Problemen unterscheiden: „Face Manager versucht es erneut“ oder „Du musst den Ordner wieder verbinden“. Einen kurzen Erfolg lokal bestätigen und im Verlauf auffindbar halten.                    |

**Erste Umsetzung:** Vier Zustände für Vorschläge in einer Desktop- und
einer kompakten Variante gestalten: Erstabruf, Wartet mit Importlink,
Berechnung mit prüfbarem Altstand, Ergebnis oder behebbare Störung.
Erst wenn sich dieses Muster bewährt, die Darstellung für Galerie,
Karte und Suchdialoge übernehmen. Die Animation bleibt eine Darstellung
des gemeinsamen Status, kein eigener Timer für den Abschluss.

## 4. Abdeckung nach Arbeitsablauf

| Priorität · Arbeitsablauf                                   | Heute sichtbar / was noch fehlt                                                                                                                                                                            | Verbindung und nächster Schritt                                                                                                                                                                                                                                                                                                                                                               |
| ----------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **P0 · Vorschläge und Pro Person; P1 · mögliche Fehler**    | Abruf, Warteschlange und laufende Berechnung sind nicht durchgängig getrennt; „Unsicherste zuerst“ und Prüfhinweise haben eigene Ladehinweise. Keine zentrale Sicht auf die Berechnung.                    | Zuerst Vorschläge in beiden Modi an Aktivitäten anbinden. Bei eindeutigem Blocker zum konkreten Import, sonst zur Importübersicht. „Vorschläge prüfen“ → passende Prüfansicht bzw. verfügbares Personenprofil. Beim Wechsel von Modus, Filter oder Profil nur Ergebnisse des neuen Geltungsbereichs als aktuell ausweisen. „Mögliche Fehler“ mit seinem eigenen Worker anschließend anbinden. |
| **P0 · Import, Gesichtserkennung, Gruppierung**             | Importfortschritt, „Fotos ansehen“ und „Neue Gesichter prüfen“ sind gute Vorbilder. Bei anschließender Gruppierung oder verzögerter Prüfbarkeit ist der Zusammenhang nicht immer sichtbar.                 | Import → bereits verfügbare Fotos → offene Gesichter genau dieses Imports. „Fotos verfügbar“ und „Gesichter prüfbereit“ getrennt melden. Nur tatsächlich abhängige Arbeit verknüpfen; eine automatisch geplante Gruppierung kann mehrere Importe verarbeiten. Fehlende Dateien über „Betroffene Pfade ansehen“ statt einer pauschalen Wiederholung prüfen.                                    |
| **P1 · Inhalts- und Ähnlichkeitssuche, Modelle**            | Indexphase, Zähler und Sperrgrund sind im Menü vorhanden; separate Abfrage und Zusammenfassung. Noch nicht vorbereitete Ausgangsfotos, Modellsuche und Indexaufbau werden leicht verwechselt.              | Je Suche „X von Y Fotos vorbereitet“, „Jetzt mit Teilergebnissen suchen“ und „Index verwalten“. Priorisierte Vorbereitung nur beim betreffenden Foto erklären. Freiwilligen Modelldownload, Prüfung/Installation und Indexaufbau getrennt zeigen; nicht bei Modellfehlern „Suche lädt“ anzeigen.                                                                                              |
| **P1 · Ordner, Pfadprüfung, Vorschauen, Standort und Zeit** | Speicherwarnungen, Ordnerprüfung und Vorschauaufbau sind sichtbar. In Galerie/Karte ist nicht immer klar, ob Original, Vorschau oder Standortdaten fehlen.                                                 | Warnung → konkreter Speicherort bzw. Ordnerverwaltung; Pfadprüfung → betroffene Pfade bzw. ausstehende Bestätigung; Vorschau → „Original derzeit nicht erreichbar, gespeicherte Vorschau verfügbar“ statt globaler Foto-Einzelaufträge. Standortarbeit → Karte nur mit tatsächlich passender Fotoauswahl; klar zwischen „noch nicht geprüft“ und „kein Standort vorhanden“ unterscheiden.     |
| **P1 · Sicherung, Wiederherstellung, Start nach Update**    | Einstellungen zeigen Bestätigung und Ergebnis, Installation und Bibliothekswechsel haben eigene Zustände. Ein eingeschränkter Bibliothekszugriff braucht einen verständlichen Grund an anderen Einstiegen. | Der Speicherdialog bleibt lokal; Sicherung, Prüfung und Wiederherstellung nur mit beobachtbarem Arbeitszustand im Zentrum zeigen. „Bibliothek wird geprüft/wiederhergestellt“ von „Neustart nötig“ trennen. Bei Fehler zur vorhandenen Rettungsansicht, bei Erfolg zur neuen Bibliothek; alte Aufträge und Links nicht auf neue Datensätze anwenden.                                          |
| **P2 · Dateinamen und Sammeländerungen**                    | Vorschau, Schreiben, Rückgängig und Wiederherstellung liegen im Fachbereich. Bei großen Aktionen sind „wartet auf Bibliothek“, „schreibt“ und „teilweise durchgeführt“ besonders wichtig.                  | Kurze Änderungen bleiben lokal. Nur verlässlich verfolgte lange Schreibvorgänge global anzeigen. Rücklink zur konkreten Ergebnis- oder Wiederherstellungsansicht mit bearbeitet/übersprungen/fehlgeschlagen; vorhandene Bestätigungen und Rückgängig-Funktionen beibehalten, keinen generischen Wiederholknopf für Schreibvorgänge.                                                           |
| **P2 · Karte, Alben, Fotobuch und Exporte**                 | Karten-, Druck- und Archivvorschauen zeigen ihren eigenen Status. Nicht jeder Export überlebt einen Ansichtswechsel.                                                                                       | Vor Abruf, Rendering, Archivierung und Speichern unterscheiden. Nur Aufträge mit verlässlichem Lebenszyklus global aufnehmen; Ergebnis → entsprechender Entwurf oder, wo unterstützt, „Datei zeigen“. Externe Kartenkacheln und gewöhnliche Vorschauen bleiben lokal.                                                                                                                         |
| **P2 · Gemeinsame Bibliothek und WLAN**                     | Der geteilte Ordner hat einen eigenen Status; Konflikte und Freigaben werden in ihrer Fachansicht bearbeitet. Einladungen und Verbindungen sind keine Jobfortschritte.                                     | Lokales Warten, Offline, laufender Abgleich und „Konflikte prüfen“ trennen. Aus Aktivitäten zum betroffenen gemeinsamen Ordner bzw. zur Konfliktliste, nicht zu allgemeinen Einstellungen. WLAN-Einladung/Bestätigung lokal; global nur eine relevante Verbindungsstörung, die der Nutzer beheben kann. Keine Zugangsdaten oder Freigabedetails in der Historie.                              |
| **P2 · Updates, Hardware und Modellausfälle**               | Download und Hardware sind schon sichtbar, aber nicht jeder Übergang zwischen Prüfen, Herunterladen, Installieren und Neustart ist gleich erklärt.                                                         | Zum passenden Einstellungsabschnitt oder zur Hardwarediagnose verlinken; CPU-Ersatzbetrieb ausdrücklich von einer blockierten Analyse trennen. „Neustart erforderlich“ ist eine Aufforderung, kein laufender Fortschritt.                                                                                                                                                                     |

## 5. Status und Links technisch vereinheitlichen

1. **Ein gemeinsames Anzeigeformat, keine neue Job-Engine.** Backend-Adapter
   übernehmen aus den vorhandenen Quellzuständen: Aufgabenart, stabile
   Lauf-ID und Bibliotheksbezug, Zustand und optionale Phase, Wartegrund,
   optional den konkreten blockierenden Lauf, Fortschritt mit Einheit,
   Ergebnis und erlaubte Aktionen. Unbekannte Gesamtmengen bleiben unbekannt.
   Tatsächlich ausstehende Berechnung von Worker-Zulassung und Ergebnisstand
   trennen: Ein zugelassener Worker kann nichts zu tun haben. Teilpublikation,
   verworfene Generation und automatischer Wiederholversuch sind kein Abschluss
   und keine neue Zeile. Einen bestätigten Fehler nicht aus einer booleschen
   Rückgabe oder einem kurz belegten Schreibzugriff ableiten. Scheduler-Regeln
   und Reihenfolge der Sperren nicht ändern. Bei Importen aktive/ausstehende
   Arbeit und Finalisierung unterscheiden; manuell pausierte Aufträge blockieren
   nicht automatisch. Vorhandene Arbeits- und Indexsignale als Hinweise nutzen,
   nicht als Beweis für einen noch offenen Auftrag.
2. **Lokal und global aus derselben Quelle lesen.** Zustände beim Verbinden
   als vollständigen Snapshot liefern, auch wenn sie explizit leer sind;
   bestehende Ereignisse werden zusammengefasst, der Client darf keine
   lückenlose Übergangsfolge voraussetzen. Snapshots an die verifizierte
   Bibliothek und eine Laufzeitkennung binden und per monotoner Revision
   ältere HTTP- oder Live-Antworten abweisen. Nach Verbindungsverlust den
   letzten Stand kennzeichnen; bei Bibliothekswechsel alte Daten und Aktionen
   verwerfen. Persistente Fachhistorie beibehalten, rein temporäre Einträge
   nicht über Neustarts versprechen. Wiederholungen und Wiederverbindung nach
   Lauf-ID deduplizieren. Mehrere Importe bleiben getrennte Aufträge.
   Beim [Wiederanzeigen des Fensters](https://developer.mozilla.org/en-US/docs/Web/API/Page_Visibility_API)
   einmal die betroffenen Daten abgleichen und Doppelabrufe mit dem
   Verbindungsereignis bündeln. Automatisches Wiederverbinden per
   [EventSource](https://html.spec.whatwg.org/multipage/server-sent-events.html#server-sent-events)
   setzt allein keinen fachlichen Stand voraus. Eine ausbleibende Meldung oder
   ein alter Zeitstempel beweist keinen Stillstand. Nur mit erneuertem Stand
   „gerade aktualisiert“ zeigen.
3. **Zwei Richtungen, eine Navigation.** Aus der Fachansicht
   „In Aktivitäten ansehen“ → vorhandenes Menü öffnen und passenden Auftrag
   fokussieren. Aus der Aufgabe → passende Fachansicht mit vorhandenem
   [Navigationsformat](../../frontend/src/utils/navigation.ts), Filter und
   Fokus auf Ergebnis, Warnung oder Wiederherstellung. Spezifische Ziele nur
   anbieten, wenn sie verfügbar sind; bei erledigten/entfernten Aufgaben
   mit kurzer Erklärung zur passenden Übersicht zurückfallen. Das gilt auch
   bei deaktivierter Funktion oder fehlender Berechtigung. Zurück und Escape
   müssen funktionieren, inklusive Rückgabe des Fokus an den Auslöser, ohne
   lokale Auswahl oder Scrollposition unnötig zu verlieren.
4. **Aufgeräumte Zusammenfassung.** In der Kopfleiste „In Arbeit“,
   „Wartet“ und „Handlung nötig“ unterscheiden. Nutzerpausen nicht als
   laufende Arbeit zählen; bei einer Warnung nicht irreführend „Alles bereit“
   suggerieren. Angehaltene Aufgaben und Historie bleiben auffindbar. Die
   gleiche Anwendung zeigt nicht gleichzeitig Banner, Toast und Statuszeile
   für jedes Fortschritts-Update. Erreichbarkeit auf kurzen Fenstern, Fokus,
   Screenreader-Ansagen und Kontrast prüfen.

## 6. Aktivitäten-Popup: vom langen Stapel zur Schnellübersicht

**Geprüft:** Die laufende Instanz zeigt oben „Keine laufenden Importe oder
Wartungsaufgaben“, darunter aber einen Ordner mit Handlungsbedarf. Im
[Fotoindex-Beispiel](../screenshots/photo-index-activities.webp) steht derselbe
Leerlauftext über zwei Fotoindizes mit Fortschritt. Die
[kompakte Speicherwarnung](../screenshots/photo-source-unavailable-compact.webp)
wiederholt denselben Grund und zwei ähnliche Prüfaktionen in Warnung und
Import. In der [Desktop-Historie](../screenshots/activities.webp) beanspruchen
abgeschlossene Aufträge mit Metadaten und Löschsymbolen viel Platz. Die
[aktiven Popup-Stile](../../frontend/src/components/import/activities.css)
setzen Titel auf 13 px, Erläuterungen auf 12 px und Status auf 11 px; der
Status kann neben dem Titel bis zu 45 % der Zeile beanspruchen. Das macht
lange deutsche Titel auf schmalen Breiten unnötig schwer erfassbar.

### Aufbau und visuelle Prioritäten

1. **Fester Kopf:** „Aktivitäten“, darunter eine aus denselben Aufgaben
   gebildete Kurzlage, etwa „1 braucht Hilfe · 1 läuft · 1 wartet“. Leere
   Kategorien weglassen. Wenn nur eine Warnung offen ist: „Keine laufenden
   Aufgaben · 1 Speicherwarnung“; nicht einfach „Bereit“. Schließen bleibt
   erreichbar. Der vorhandene haftende Kopf und **eine** gemeinsame
   Scrollfläche bleiben; keine getrennte Scrollbox für die Historie.
2. **Handlung nötig vor laufender Arbeit:** Eine kurze Zeile pro Problem:
   „Bilderordner nicht erreichbar“, dann Folge und ein Hauptweg, z. B.
   „1 Import wartet“ · „Ordner verwalten“. Pfad, Diagnose, Wiederprüfung
   und Ausblenden sind bei Bedarf direkt in den Details erreichbar. Der
   wartende Import verweist auf dieses Problem; er wiederholt weder die
   Anleitung noch den Prüfknopf. Mehrere betroffene Vorgänge können auf
   dieselbe Warnung zeigen. Keine Warnung verstecken, um Platz zu gewinnen.
3. **Aufgaben als gut lesbare Zeilen:** Titel zuerst, dann kompakter
   Status mit Text und Symbol, dann höchstens eine kurze Phase oder Folge.
   Bei messbarer Arbeit folgt ein Balken mit Zähler. Eine führende Aktion
   wird direkt gezeigt; zweite Ergebnislinks wie „Fotos ansehen“ und „Neue
   Gesichter prüfen“ bleiben erreichbar, wenn beide eigenständig nützlich
   sind. Weniger häufige Details und Verwaltungsaktionen liegen unter
   „Mehr“, nie nur hinter Hover. Neue Live-Zustände sortieren eine Zeile
   nicht unter dem Fokus weg.
4. **„Zuletzt“ als kompakter Verlauf:** Zwei bis drei jüngste Ergebnisse
   auf einen Blick, dann „Verlauf anzeigen“. Dauer und Zeitpunkt sind
   sekundär; wichtige Hinweise und Ergebnislinks bleiben sichtbar.
   Einzelne Einträge löschen und „Gesamten Verlauf löschen“ gehören in die
   explizite Verlaufsverwaltung mit bestehender Bestätigung. Sie sollen
   nicht neben den Hauptaktionen konkurrieren.
5. **Technik nachrangig:** Fotoindizes als laufende oder wartende Aufgaben
   mitzählen. Einstellungen zur automatischen Beschleunigung, Rechenleistung
   und Hardwaredetails in einen kompakten Bereich „Hintergrundarbeit“ mit
   aufklappbaren Details verschieben. Wichtige Abweichungen wie ein
   notwendiger Eingriff erscheinen trotzdem oben.

**Gestaltung:** Eine ruhige, deckende Oberfläche aus den bestehenden
Theme-Farben; Abstände und klare Textgrößen statt Rahmen um jede Zeile.
Startwerte: Titel 18 px, Aufgabentitel 14–15 px, erklärender Text 13–14 px
mit ca. 1,4–1,5 Zeilenhöhe. Normale Sätze statt Kleinstschrift oder
Versalien. Violett für die aktuelle Hauptaktion; Warnfarbe gezielt für
tatsächlichen Handlungsbedarf; abgeschlossene Routineläufe neutral halten.
Zeit, Zähler und Status dürfen nie nur durch Farbe unterscheidbar sein.
Am Desktop ein an der Kopfleiste verankertes Panel, Breite um 440–480 px
als zu prüfender Entwurfswert. Auf 320 px Titel und Status untereinander,
lange Pfade umbrechen, Aktionen bei Platzmangel untereinander und die
vorhandenen 44-px-Touchziele bewahren. Bei sehr kurzem Fenster oder starkem
Zoom Pinning und Panelhöhe prüfen, bevor eine zusätzliche Overlay-Variante
eingeführt wird.

**Skizze: möglicher erster Blick**

```text
Aktivitäten                                Schließen
1 braucht Hilfe · 1 läuft · 1 wartet

Handlung nötig
Bilderordner nicht erreichbar
1 Import wartet                     Ordner verwalten

Läuft
Inhaltssuche
67 von 155 Fotos vorbereitet        [Fortschritt]

Wartet
Vorschläge · Wartet auf den Import   Import ansehen

Zuletzt
Import abgeschlossen · 7 Hinweise   Fotos ansehen
Verlauf anzeigen

Hintergrundarbeit                   Details anzeigen
```

**Abnahme:** In 320×568, 390×844, an einem Desktop und bei 200 % Zoom
sind Kurzlage, erstmals nötige Aktion und laufende Arbeit ohne horizontales
Scrollen zu erkennen. Bei einem blockierten Import gibt es nur eine
Wiederprüfung für dasselbe Problem; bei einem isoliert laufenden Fotoindex
nie einen Leerlauftext. Prüfen außerdem: leeres Panel, langer Pfad, mehrere
Warnungen, große Historie, helle/dunkle Darstellung, sichtbare Fokusmarkierung
und Escape mit Fokusrückgabe. Vor dem Ausrollen die drei Demo-Szenen oben
offen nebeneinander vergleichen: Quelle fehlt, Index aktiv, Import fertig.

## 7. Modell-Download, Prüfung und Installation

**Ist-Stand:** [Inhaltssuche](../../frontend/src/components/visual-search/SemanticSearchControls.tsx)
zeigt die Paketgröße und während der Aktion einen lokalen Sammeltext. Der
[Download-Endpunkt](../../backend/api/semantic_search.py) wartet auf das Ende
von Download und Installation; die
[Download-Routine](../../backend/models/semantic_model.py) zählt bereits
empfangene Bytes, veröffentlicht aber keinen Fortschritt fürs Menü. Die
ZIP-Installation hat denselben Statusbruch. Der Import meldet
[„Bilderkennung wird vorbereitet“](../../frontend/src/components/import/ImportProgress.tsx);
das unterscheidet noch nicht zuverlässig, ob er ein Modell lädt, herunterlädt
oder initialisiert. Der vorhandene Update-Download in Aktivitäten ist ein
Vorbild für die Darstellung, nicht automatisch ein wiederverwendbarer Worker.

| Phase                             | Anzeige in Einstellungen/Suchdialog und Aktivitäten                                                                                                                                                                                                                                                                                                    |
| --------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **Vor dem Start**                 | Zweck und Paketgröße anzeigen, klar sagen: Das Paket wird heruntergeladen, die Fotoanalyse läuft auf dem Gerät. Download erst nach vorhandener Zustimmung/Startaktion. Für eine vorhandene ZIP-Datei „Modellpaket installieren“, nicht „Download“.                                                                                                     |
| **Verbindung / Übertragung**      | Sofort auf den Klick reagieren, dann „Verbindung zur Modellquelle wird aufgebaut“ oder „Modell wird heruntergeladen · X von Y MB“. Prozent nur auf Basis belegbarer Größe und empfangener Bytes; ohne bekannte Größe kein erfundener Wert. Lokale ZIP-Übertragung getrennt benennen.                                                                   |
| **Prüfung / Installation**        | Am selben Platz zu „Paket wird geprüft“ und „Modell wird installiert“ wechseln. 100 % Download heißt nicht „fertig“: den Downloadbalken als abgeschlossene Teilphase behandeln, die Installation nur mit echten Phasen oder Messwerten anzeigen.                                                                                                       |
| **Bereit**                        | „Modell installiert“ mit „Inhaltssuche öffnen“ oder „Index vorbereiten“, je nach tatsächlich verfügbarem nächsten Schritt. Ein nachfolgender Indexaufbau ist ein eigener, verknüpfter Auftrag; wenn der Nutzer die Suche noch aktivieren muss, nicht behaupten, dass sie bereits indexiert.                                                            |
| **Unterbrochen / fehlgeschlagen** | Ursache und Handlung nennen: Modellquelle nicht erreichbar → „Erneut versuchen“ oder „Vorhandene ZIP wählen“; Speicherproblem → Platz schaffen; ungültiges Paket → anderes Modellpaket wählen. Falls eine frühere, weiterhin nutzbare Installation vorhanden ist, ihren Fortbestand nennen. Kein generischer Spinner nach Fehler oder Request-Abbruch. |

**Auftrag und Navigation:** Für denselben Modellvorgang in Suche,
Einstellungen und Aktivitäten dieselbe serverseitige Lauf-ID und Phase
verwenden. Zweiter Start öffnet/zeigt den bestehenden Vorgang statt einen
zweiten Download vorzutäuschen. „In Aktivitäten ansehen“ fokussiert die
Modellaufgabe; zurück geht es zu den Modelleinstellungen oder zur passenden
Suche. Langlebige Modellarbeit erhält nur dann „Läuft im Hintergrund“ als
Zusage, wenn das Backend den Auftrag unabhängig vom Dialog verlässlich
weiterführt. Beim Reconnect aktuellen Stand abgleichen. Abbrechen,
Fortsetzen oder Wiederaufnahme nach Prozessneustart nur anbieten, wenn sie
für die jeweilige Phase implementiert sind; die bestehende sichere
Veröffentlichung eines geprüften Modells nicht verändern.

**Reihenfolge:** Zuerst den expliziten Paketdownload der Inhaltssuche und
die dazugehörige ZIP-Installation abdecken. Danach Bildähnlichkeit und
Gesichtserkennung mit ihren tatsächlichen Vorbereitungsphasen ergänzen.
Bei importabhängiger Vorbereitung nur einen Modellauftrag anzeigen und den
Import darauf verweisen; wenn kein Download stattfindet, nur „Modell wird
geladen“ oder „Bilderkennung wird eingerichtet“ melden.

**Abnahme ohne echte große Downloads:** Gedrosselte Testübertragung mit
bekannter und unbekannter Gesamtmenge; Dialog schließen und erneut öffnen;
doppelter Start; Download komplett, Prüfung noch offen; Netzabbruch,
ungültige ZIP und voller Datenträger; vorhandene Installation bleibt
nutzbar; erfolgreicher Übergang zur separaten Indexierung. Auf Desktop
und kompakt prüfen, dass der Statuswechsel lesbar bleibt und nicht bei jedem
Byte-Update vorgelesen wird.

## 8. Zweiter Rundgang: Aktionen, die sonst durchs Raster fallen

Geprüft wurden alle fünf Hauptbereiche der [Navigation](../../frontend/src/utils/navigation.ts)
sowie Kopfleiste, Dialoge, Start, Desktop-Brücke und WLAN-Ansichten.
Die folgende Liste ergänzt die Abdeckungstabelle um konkrete Fälle, nicht
um weitere Pflichtzeilen für Aktivitäten.

| Bereich · fehlende oder mehrdeutige Rückmeldung                                                                                                                                                                                                                                                                                                                                                                                                     | Entscheidung für das Aktivitäten-Konzept                                                                                                                                                                                                                                                                                                                                               |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Start ohne erreichbaren Aufgabenfeed.** [App-Start](../../frontend/src/App.tsx) zeigt übergreifend „Bibliothek wird geprüft …“, solange die Navigation nicht bereit ist. Das unterscheidet noch nicht zuverlässig zwischen Dienstverbindung, Bibliotheksprüfung und Wiederherstellung.                                                                                                                                                            | **P0 beim Start.** Aussagekräftigen lokalen Einstieg beibehalten, auch wenn Aktivitäten noch keine Daten hat. Nur bestätigte Phasen nennen: „Verbindung wird hergestellt“, „Bibliothek wird geprüft“, ggf. „Sicherheitskopie wird erstellt“ oder „Wiederherstellung nötig“. Direkt zum bestehenden Rettungsweg. Globale Sicht erst ergänzen, sobald sie einen verlässlichen Stand hat. |
| **Ordner neu verknüpfen, nicht neu importieren.** [Ordner verwalten](../../frontend/src/components/import/ImportSourcesWorkspace.tsx) prüft den neuen Ort und wartet ggf. auf die Bestätigung verifizierter Treffer. „Prüfung fertig“ heißt noch nicht „Ort gewechselt“.                                                                                                                                                                            | **P1.** Lange Prüfung mit Link zum genauen Ordner; danach „Neuen Speicherort bestätigen“ als Handlung. Bis zur Bestätigung den bisherigen Ort als unverändert erklären. Automatische Inventur, Prüfung, Import und Entfernen eines verwalteten Ordners nicht gleichsetzen; beim Entfernen klar sagen, was mit Originalen und Bibliothek geschieht.                                     |
| **Schreibaktion blockiert oder Ergebnis unbekannt.** Der [Bibliothek-beschäftigt-Hinweis](../../frontend/src/components/shared/LibraryBusyNotice.tsx) erscheint auch bei lokalen Aktionen. Nach Verbindungsabbruch kann der Schreibvorgang bereits gespeichert sein, obwohl die Oberfläche keine Antwort hat.                                                                                                                                       | **P1, lokal.** „Wartet / wird erneut versucht“, „nicht gespeichert“ und „Ergebnis noch unbekannt“ unterscheiden. Im letzten Fall zuerst über die passende Ansicht bzw. den Änderungsverlauf abgleichen; keine ungesicherte Wiederholung. Nur bei belegtem Grund zur blockierenden Aktivität verlinken.                                                                                 |
| **Fotos auswählen, Favoriten, Alben und einzelne Dateibefehle.** [Bilder](../../frontend/src/components/people/PeoplePage.tsx) können Favoriten in mehreren Aufrufen speichern; ein Fehler nach dem ersten Schritt ist nicht dasselbe wie „nichts gespeichert“. [Galerie](../../frontend/src/components/people/FullscreenImageGallery.tsx) hat außerdem Kopieren, Speicherort öffnen und Löschen.                                                   | **P1, überwiegend lokal.** Bei Sammeländerungen bestätigte und offene Fotos nennen und den Rest gezielt weiterbearbeiten lassen. Für Foto löschen den tatsächlich bestätigten Umfang und ggf. nicht entfernte Speicherorte nennen; „Pfad kopiert“ und „Speicherort nicht verfügbar“ knapp am Auslöser. Fehlendes Original → zugehörige Quelle statt globaler Foto-Einzelaufträge.      |
| **Personen verwalten, manuell markieren, Zuordnungen rückgängig machen.** [Personenverwaltung](../../frontend/src/components/clusters/PersonManagement.tsx) nutzt einen Sammelzustand fürs Speichern; [Änderungsverlauf](../../frontend/src/components/clusters/FaceActionHistory.tsx) ist ein anderer Zweck als Aktivitäten. Ein Speichern kann nachgelagerte Neuberechnung auslösen.                                                              | **P1.** Lokal „Personen werden zusammengeführt“, „Markierung wird gespeichert“ oder „Zuordnung wird rückgängig gemacht“; danach bestätigtes Ergebnis und vorhandenes Undo. Eine nachfolgende Berechnung separat anzeigen, ohne die bereits gespeicherte Entscheidung als ausstehend darzustellen. Keine zweite globale Historie menschlicher Entscheidungen.                           |
| **Frühere Aussortierung aus Sicherungen prüfen.** [Archivkorrektur](../../frontend/src/components/settings/ArchiveRepair.tsx) fasst Vergleich, Anwenden und Rückgängig in einem Beschäftigt-Zustand zusammen. Die Änderung kann gespeichert sein, obwohl das erneute Laden der Treffer fehlschlägt.                                                                                                                                                 | **P1.** Einlesen, Vergleich, bestätigtes Anwenden, Undo und Aktualisieren der Vorschau trennen. „Gesichter wieder aussortiert · Vorschau konnte nicht neu geladen werden“ mit „Vorschau erneut laden“, nicht „Korrektur wiederholen“. Nur langer, verfolgbarer Sicherungsabgleich global; Link zur konkreten Korrekturliste.                                                           |
| **Kartenentwurf oder Fotobuch erneut öffnen.** [Fotobuch-Dialog](../../frontend/src/components/map/MapAlbumDialog.tsx) kann beim Wiederöffnen neben dem Datenabruf auf Standortdaten angewiesen sein. Das ist noch kein Export.                                                                                                                                                                                                                     | **P2.** „Entwurf wird geladen“, „Wartet auf Standortdaten“, „Einzelne Fotos fehlen“ und „Druckdatei wird erstellt“ getrennt. Nur belegte Abhängigkeit zum Standortauftrag bzw. zur Quelle verlinken. Den Entwurf und verfügbare Vorschau behalten, wo möglich.                                                                                                                         |
| **Einstellungen, Hardwaretest und Vorschaubereinigung.** [Erkennungseinstellungen](../../frontend/src/components/settings/SettingsPage.tsx) können eine Schwelle aus Beispielen bestimmen; [Hardware](../../frontend/src/components/layout/RuntimeStatus.tsx) hat eine eigene Diagnose. Eine gespeicherte [Cache-Einstellung](../../frontend/src/components/settings/PreviewCacheSettings.tsx) ist kein Nachweis einer abgeschlossenen Bereinigung. | **P2.** Speichern, Kalibrieren und Diagnose lokal erklären; zu wenig Beispiele als Ergebnis, nicht als Dauer-Loader. Nur wenn tatsächlich neu gruppiert oder ein Import wegen Hardware/Speicher blockiert wird, auf die betroffene Aktivität verlinken. Automatische Cache-Pflege bleibt leise; explizite Reparatur mit Ergebnis oder Handlungsbedarf ist sichtbar.                    |
| **Sicherung speichern, Update an Installer übergeben.** Die [Desktop-Brücke](../../backend/desktop_main.py) wählt einen Zielort und schreibt die Sicherung; im Browser kann die App nur die Download-Übergabe bestätigen. Ein gestarteter Installer belegt noch kein erfolgreiches Update.                                                                                                                                                          | **P1.** Dateiauswahl und neutralen Abbruch lokal lassen. Nach der Übergabe „Download gestartet“ statt „Datei gespeichert“, wenn der Schreibabschluss nicht beobachtbar ist. Bei Updates „An Installer übergeben“ bzw. „Neustart nötig“; bestätigtes Ergebnis nach Neustart verlinken, sofern verfügbar.                                                                                |
| **Geteilte Entscheidung und WLAN-Anfrage.** In [Abgleich prüfen](../../frontend/src/components/clusters/SharedLibraryReview.tsx) kann eine Entscheidung noch zur Prüfung vorgemerkt sein. Die [WLAN-Oberfläche](../../frontend/src/components/layout/LanAccessButton.tsx) hat eine eigene Gerätefreigabe.                                                                                                                                           | **P2.** „Vorgemerkt“, „übernommen“ und „konnte nicht übernommen werden“ trennen; zum betroffenen Konflikt zurückführen. WLAN-Einladung und ausstehende Bestätigung sind Entscheidungen, kein Fortschritt: bei geschlossenem Dialog höchstens Hinweis und Link zur eigenen Oberfläche, keine Codes oder Einladungslinks in Aktivitäten.                                                 |

**Abnahme für alle Schreibwege:** Mit synthetischen Daten gezielt „erste
Teilmenge gespeichert, zweite fehlgeschlagen“, „gespeichert, aber Folgeabruf
fehlgeschlagen“ und „Verbindung vor Bestätigung verloren“ prüfen. Eine
erneute Aktion darf nur den tatsächlich offenen Schritt auslösen. Bei
Bibliothekswechsel keine alten Aktionen oder Teilergebnisse als aktuell
ausgeben. Für Start und Wiederherstellung den Test zusätzlich ohne
verfügbaren Aktivitäten-Feed durchführen.

Der Favoriten-Teilfehler ist ein Abnahmefall für sehr große Auswahlen, kein
beobachteter Fehler der auf 2.000 Treffer begrenzten Fotoauswahl. Nach einem
Importabbruch zudem klar unterscheiden, ob ein Auftrag fortgesetzt werden
kann oder die Automatik des betroffenen Ordners erneut aktiviert werden muss.

## 9. Umsetzungsreihenfolge und Abnahme

Die fachlichen Abnahmen unten gelten weiterhin. Verbindliche Reihenfolge und
Stand pro Teilschnitt stehen im [gemeinsamen Umsetzungsnachweis](app-design-and-layout.md#7-gemeinsamer-umsetzungsnachweis).
Die erste Etappe darf noch keine Backend-Phasen, Wartegründe oder dauerhafte
Hintergrundarbeit versprechen, für die keine verlässliche Quelle existiert.

| Etappe                                                            | Liefern                                                                                                                                                                                                                                                                                                                                                                                          | Abnahme vor dem nächsten Schritt                                                                                                                                                                                                                                                                                                                                                                        |
| ----------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **1 · Vorschläge und Loader-Muster (P0)**                         | Zuerst Vorschläge/Pro Person samt beiden Linkrichtungen. Unterscheiden: Erstabruf, Warteschlange, Berechnung, Teilresultat, aktueller/leerer Stand, Abruf- und Berechnungsfehler. Erst danach das Muster ausweiten.                                                                                                                                                                              | Kontrollierter Import: Abfrage fertig, beide Ansichten nennen denselben Wartegrund, verlinken nur den eindeutig bekannten Auftrag. Mehrere wartende, pausierte und finalisierende Importe prüfen. Abschluss während verborgenem Tab bzw. Verbindungsunterbrechung muss beim Wiederanzeigen bzw. Reconnect ohne Reload erkennbar sein. Auch fertige 0, prüfbare Teilergebnisse und echten Fehler testen. |
| **2 · Bestehende Arbeit und Ladeanzeigen zusammenführen (P0/P1)** | „Mögliche Fehler“, Import/Gruppierung, Indizes und Quellen schrittweise als Adapter integrieren; vorhandene Steuerung und Importlinks behalten. Pro Lauf genau eine Zeile und ein Zähler; unbekannte Zustände neutral darstellen. Das Popup mit gemeinsamer Kurzlage, priorisierten Aufgaben und kompaktem Verlauf umbauen. Loader-Muster auf Bilder, Karte, Profile und Suchdialoge übertragen. | Schneller/langsamer Abruf mit kontrollierter Uhr, Wechsel von Filter/Modus, nicht erreichbares Original mit vorhandener Vorschau, Ladefehler mit Wiederholung. Keine doppelten Einträge, irreführenden Prozente oder falschen Links. Aktuelle Antwort nach Wiederverbindung muss eine verspätete Antwort der alten Bibliothek schlagen, auch bei explizit leerem Snapshot.                              |
| **3 · Wartung und Ergebnisse (P1/P2)**                            | Wiederherstellung und Sicherung, Updates/Modelle, Dateinamen, geteilte Bibliothek und Exporte jeweils separat nach tatsächlichem Lebenszyklus anbinden. Kurze lokale Vorgänge im Fachbereich belassen.                                                                                                                                                                                           | Deckung pro Weg: Start, Ansichtswechsel, Abbruch/Fehler, Ergebnislink und Neustart soweit unterstützt. Bei Wiederherstellung zu einer anderen Bibliothek müssen alte Aufgaben und Linkziele verschwinden.                                                                                                                                                                                               |
| **4 · Freigabe und Verständlichkeit**                             | README, In-App-Hilfe und betroffene Screenshots an die tatsächlich sichtbaren Begriffe anpassen. Details nur zeigen, wenn sie helfen zu handeln oder den Wartegrund zu verstehen.                                                                                                                                                                                                                | Testperson beantwortet ohne Entwicklerwissen: „Was passiert? Warum warte ich? Was kann ich schon tun? Was muss ich tun?“ Prüfen bei 320/390 px und am Desktop, per Tastatur und mit vergrößertem Text.                                                                                                                                                                                                  |

**Abnahme für Animation und proaktive Hinweise:** Schnelle Abrufe blenden
keinen flackernden Loader ein. Wartende, pausierte und abgeschlossene Aufgaben
bewegen sich nicht. Bei reduziertem Bewegungsmodus geht keine Information
verloren. Foto- und Gruppenraster springen beim Erscheinen der Daten nicht;
Navigation und Tastaturfokus bleiben stabil. Bei Reconnect, zwei gleichzeitigen
Aufgaben und Abschluss im Hintergrund gibt es weder doppelte Ansagen noch
unpassende Links. Screenshots zeigen die Zustände; kurze Bildschirmaufnahmen
im Test prüfen die Übergänge und den Bewegungsrhythmus.

**Messung vor der Ausweitung:** Dieselben Abläufe vor und nach dem ersten
Schnitt auf einem typischen und einem schwächeren Rechner vergleichen: Zeit
bis zur ersten nutzbaren Ansicht, sichtbare Layoutsprünge, Reaktion während
des Imports und Häufigkeit doppelter Hinweise. Vier kontrollierte Fälle
genügen für den Anfang: schneller Abruf, mehrsekündiger Abruf, nachlaufende
Berechnung mit Teilresultat und Verbindungsunterbrechung. Screenshots allein
entdecken weder ruckelnde Bedienung noch unnötige Ansagen. Keine Telemetrie
für private Bibliotheken einführen; synthetische Fixtures und lokale
Messungen reichen für diese Abnahme.

**Testbasis:** [Aktivitäten](../../frontend/tests/activity-notice-flow.cjs),
[Sammelvorschläge](../../frontend/tests/person-batch-review-flow.cjs),
[Importprüfung](../../frontend/tests/import-review-flow.cjs),
[Inhaltssuche](../../frontend/tests/semantic-search-flow.cjs) und
[Wiederherstellung](../../frontend/tests/settings-restore-flow.cjs) erweitern.
Für Wartegründe und Snapshot-Reihenfolge die vorhandenen
[Worker-](../../backend/tests/test_person_suggestion_worker.py) und
[Event-Tests](../../backend/tests/test_events.py) ergänzen. Backend-Tests
prüfen Wartegrund und Publikation, Browser-Tests sichtbare Texte, Fokus und
Ziele. Vor Freigabe `./scripts/check-all.sh`, Browserprüfung und die betroffenen
Windows-/Ubuntu-Wege ausführen.

**Nachprüfung für diesen Plan:** Zusätzlich zur laufenden Testinstanz wurden
die vorhandenen Chromium-Abläufe `activityNotice`, `personBatchReview` und
`importReview` in einer separaten synthetischen Bibliothek ausgeführt; alle
drei bestanden. Zwei unabhängige Reviews schärften Wartegründe, Ergebnisstand,
Wiederverbindung und die Reihenfolge der Umsetzung. Der [gemeinsame Umsetzungsnachweis](app-design-and-layout.md#7-gemeinsamer-umsetzungsnachweis) trennt diese Erhebung vom aktuellen Stand. Die Browserabläufe decken auch Fortschritt und Ziellinks beim Modelltransfer, die Übersicht wartender oder pausierter Fotoindizes, die gezielte Vorschau für fehlende Speicherorte und die Rückkehr zum gespeicherten Fotobuchentwurf ab. Eine native Fenster- und Screenreader-Abnahme folgt nicht aus diesen Tests.
