# Von der Foto-App zum Designsystem für Face Manager

Die Referenzen beantworten drei verschiedene Fragen. Wo finde ich meine Bilder? Wie wechsle ich die Sicht auf denselben Bestand? Welche Entscheidung treffe ich gerade über welche Person? Für die dritte Frage braucht Face Manager ein eigenes Muster. Ein Gesichtsvorschlag, eine bestätigte Zuordnung und eine Auswahl zum Bearbeiten dürfen nie gleich aussehen.

## Vom Porträt zur Zuordnung

| Vorbild                                                                | Beobachtung                                                                                                           | Entscheidung für Face Manager                                                                                        |
| ---------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| [Immich](https://docs.immich.app/features/facial-recognition/)         | Die Fotodetails verbinden erkannte Personen mit weiteren Aufnahmen.                                                   | Die Personenliste sitzt direkt beim Foto und funktioniert auch mit ausgeblendeten Markierungen.                      |
| [Google Fotos](https://support.google.com/photos/answer/6128838?hl=de) | Gesichter lassen sich gruppieren und mit einem Namen versehen. Eine falsche Zuordnung kann einzeln korrigiert werden. | Vor einer Änderung stehen das betroffene Porträt und der bisherige Name. Für Gruppen gibt es einen eigenen Einstieg. |
| [Apple Fotos](https://support.apple.com/en-us/108795)                  | Kleine Gesichtsporträts dienen als wiedererkennbare Einstiegspunkte.                                                  | Runde Ausschnitte verbinden Bilddetails und Bearbeitungsdialog. Im Foto selbst bleibt das Gesicht frei.              |

## Was als Regel festgehalten werden muss

Das [U.S. Web Design System](https://designsystem.digital.gov/design-tokens/) beschränkt kontinuierliche Gestaltungswerte auf eine überschaubare Skala. Die [Dokumentation einer Schaltfläche](https://designsystem.digital.gov/components/button/) behandelt Einsatz, Varianten, Bedienung und Implementierung zusammen. Das ergibt für Face Manager vier unterschiedlich stabile Ebenen.

1. **Grundsatz** – Das relevante Bild bleibt sichtbar. Eine neue Option bekommt ihren Platz nach ihrem Geltungsbereich.
2. **Gestaltungswert** – Eine benannte Rolle für Text, Oberfläche, Auswahl, Fokus oder Gefahr verweist auf einen Wert des jeweiligen Themes. Bei einer Änderung der Akzentfarbe behält eine Warnung ihre Bedeutung.
3. **Komponente** – Ein wiederkehrendes Element hat einen Namen, eine definierte Anatomie, erlaubte Varianten, Eingaben, Zustände, Tastaturverhalten und ein lebendes Beispiel im Code.
4. **Ablauf** – Die Seite entscheidet, welche Objekte betroffen sind, woher sie kommen, welche Auswirkungen die Aktion hat und wohin der Nutzer zurückkehrt. Eine Schaltfläche kann diese Entscheidung nicht treffen.

Bei Änderungen zuerst die niedrigste betroffene Ebene ermitteln. Eine schwer auffindbare Albumaktion braucht eine andere Platzierung. Ein zu schwacher Fokus in allen Listen braucht eine gemeinsame Korrektur. Die [UI-Richtlinien](ui-guidelines.md) halten die daraus abgeleiteten Regeln fest.

## Welche Muster wir übernehmen

### Immich – vom Bestand zum Suchergebnis

Die [Webansicht auf der Produktseite](https://immich.app/) zeigt die Bibliothek als zusammenhängende Bildfläche. Die [dokumentierte erweiterte Suche mit Abbildung](https://docs.immich.app/features/searching/) führt unter anderem Personen, Orte und Alben als kombinierbare Kriterien.

**Übertragung.** Eine Person als Suchkriterium bleibt im Bilderbereich. Erst „Person öffnen“ wechselt ins Profil. Ein Album als Quelle bleibt beim Wechsel der Suchart sichtbar. Eine Suche im Album muss auch nach dem Schließen des Filters von einer Suche im gesamten Bestand unterscheidbar sein. Bei null Treffern zuerst die Einschränkungen zeigen und eine davon gezielt entfernbar machen.

### Google Fotos – von der Übersicht zum Ort und zum Einzelbild

Google beschreibt im [mobilen Entwurf von 2020 mit Galerie und Kartenansicht](https://blog.google/products-and-platforms/products/photos/reDesigned-google-photos/) größere Miniaturen, engere Zwischenräume und Orte als Einstieg in Bilder. Die [Produktübersicht](https://www.google.com/photos/about/) zeigt außerdem eine Stapelgröße direkt am Deckbild. Diese Beispiele dokumentieren die jeweilige Darstellung. Die damalige mobile Tabfolge ist kein Maßstab für die heutige Desktopnavigation.

**Übertragung.** Die Fotos bilden zusammen eine Fläche. Ein Rand um jedes Bild, eine zweite Karte und eine dauerhafte Befehlszeile pro Foto verbrauchen Platz, den man zum Erkennen eines Gesichts braucht. Ein kleiner Zähler beschreibt eine Gruppe. Vor einer Aktion steht die tatsächliche Zahl betroffener Fotos. Auf der Karte liegen Zoom und Position am Kartenausschnitt, die Aktion für die gefundenen Fotos steht bei den Treffern.

### Apple Fotos – von der Sammlung zur lokalen Ansicht

Apple trennt in der [Mediathek am Mac](https://support.apple.com/de-de/guide/photos/pht53854a251/mac) die Auswahl in der Seitenleiste von Ansicht und Miniaturgröße in der Werkzeugleiste. Die [Abbildung des Filtermenüs](https://support.apple.com/de-de/guide/photos/pht5f5daeb1b/mac) zeigt die aktuelle Auswahl im geöffneten Menü. Mehrere Kriterien können gemeinsam wirken.

**Übertragung.** Die Seitenleiste wechselt den Arbeitsbereich. Ein Ansichtswechsel am Titel behält die Quelle. Filter verändern die Treffermenge, Zoom und Sortierung die Darstellung. Ein Filterzähler am Auslöser bleibt auch nach dem Schließen lesbar. Ein Entwurf mit mehreren Eingabefeldern bekommt „Anwenden“ und „Abbrechen“. Eine sofort wirksame Darstellungsoption braucht keine Bestätigung.

## Visueller Befund vor dem Umbau

Ausgangsmaterial sind die lokalen Beispielaufnahmen des [Screenshot-Ablaufs](screenshots/maintenance.md) mit öffentlichen Fotos. Die Messwerte beschreiben den Ausgangszustand mit aktiver Suche „Porträt“ und einem Filter. Sie sind keine festen Höhenvorgaben.

| Ansicht                      | Beobachtung                                                                                                                                        | Vergleich bei der nächsten Änderung                                                                                                                |
| ---------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| Bilder, 1440 × 900           | Das erste Foto beginnt bei ungefähr 249 px. „Bilder“ erscheint in Navigation, Kopfzeile und Seitentitel.                                           | Bei gleicher Kachelgröße Anfang der ersten Reihe messen. Die Kopfzeile muss zusätzliche Orientierung liefern, etwa einen Rückweg.                  |
| Bilder, 390 × 844            | Das erste Foto beginnt bei ungefähr 346 px. Zwei Navigationszeilen, Titel, Suche, weitere Aktionen und Trefferstatus belegen rund 41 % der Höhe.   | Prüfen, wie viel vom ersten Gesicht sichtbar bleibt. Bei offenem Filter muss dieselbe Kachel an derselben Stelle bleiben.                          |
| Personen                     | Zwei Porträts stehen unter einem langen Suchfeld. „Gesichter prüfen“ mit Anzahl liegt rechts beim Titel.                                           | Die Prüfung bleibt direkt erreichbar. Die Zahl bezeichnet offene Fälle, die Zahl am Porträt dagegen Fotos. Beides mit fünfstelligen Werten prüfen. |
| Karte                        | „Fotos ansehen“ im rechten Bereich und „Zu den Fotos“ unter der Karte konkurrieren.                                                                | Navigation zum Trefferbereich und Öffnen einer Fotoansicht eindeutig beschriften. Bereich, Album und Rückweg beim Wechsel prüfen.                  |
| Dateinamen und Einstellungen | „Dateinamen“ bezeichnet eine Tabelle zum Umbenennen und eine Kategorie zur Konfiguration. Die Tabelle zeigt die Auswahlzahl zweimal nebeneinander. | Ziel und Verb trennen, etwa „Umbenennung prüfen“ und „Benennungsschema ändern“. Ein Zähler je Auswahlgruppe genügt.                                |
| Einzelbild und Vergleich     | Bilddetails nutzen die rechte Spalte. Im Vergleich steht der Zoom jeweils über dem zugehörigen Bild, die Kopplung über beiden.                     | Bei schmaler Breite zuerst den Platz für die Fotos sichern. Eine gemeinsame Aktion darf nicht wie eine Aktion nur für das rechte Bild aussehen.    |

## Detailvergleich für Unterseiten, Karte und Aktivitäten

[Apple Fotos](https://support.apple.com/en-asia/guide/photos/pht56eafa987/mac) bündelt die Zeitansichten in einer kurzen Gruppe über dem Raster. [Immich](https://docs.immich.app/features/facial-recognition/) trennt die Personenübersicht von den Werkzeugen einer bestimmten Person. [Google Fotos](https://blog.google/products-and-platforms/products/photos/google-photo-tools-holiday-season-2026/) bietet in geteilten Alben einen direkten Personenfilter. Für Face Manager bleibt der Wechsel zwischen Prüfbereichen sichtbar. Die Suche darunter gilt dem jeweiligen Bereich. Ein Porträt öffnet eine Person. Die Akzentfläche hat auch bei mehreren vierstelligen Zahlen Vorrang vor den ruhigeren Mengenangaben.

Die folgenden Grenzen beziehen sich auf die Übertragung nach Face Manager. Die Abbildungen zeigen konkrete Versionen und keine universellen Regeln für die Referenzprodukte.

| Beobachtung in der Abbildung                                                                                                                                                                                | Risiko bei unserer Nutzung                                                                                                                             | Abgeleitete Entscheidung                                                                                                                                                                                          |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [Apple Fotos am Mac](https://support.apple.com/de-de/guide/photos/pht5f5daeb1b/mac) gruppiert Jahre, Monate und alle Fotos in einer gemeinsamen Auswahl. Ein separates Menü markiert den gewählten Filter.  | Fünf lange Namen mit Zählern und einer zusätzlichen Freigabe überladen ein solches Segment.                                                            | Die gemeinsame Fläche bündelt verwandte Ziele. Unterseiten tragen Namen, optionale Symbole, Zahlen und ein aktuelles Ziel. Bei Platzmangel verschwinden zuerst die Symbole, dann öffnet das aktive Ziel ein Menü. |
| [Google Fotos, Kartenansicht im Entwurf von 2020](https://blog.google/products-and-platforms/products/photos/reDesigned-google-photos/) koppelt Karte und chronologisch gruppierte Fotos im selben Fenster. | Bei einem zusätzlichen festgelegten Ausschnitt ist unklar, ob das Schwenken die Auswahl verändert. Zwei Tasten „Verlauf“ verschärfen diese Unklarheit. | Eine gemeinsame Ortsauswahl. Der Wechsel zur Zeitfolge sitzt einmal am Titel. Welche Auswahl gilt, bleibt am Inhalt lesbar.                                                                                       |
| [Immich, Verwaltung der Hintergrundaufgaben](https://docs.immich.app/administration/jobs-workers/) ordnet jeder Aufgabe ihren Zustand und eigene Aktionen zu.                                               | In einem kleinen Fenster konkurrieren viele gleich betonte Aufgaben mit dem laufenden Import.                                                          | Laufende Arbeit zuerst, Ergebniszugang beim Import, danach Warteschlange und abgeschlossene Arbeit. Prozent nur bei messbarem Fortschritt.                                                                        |

Die [Umsetzung für Prüfbereiche](screenshots/people-findings.webp), die [Fotokarte](screenshots/photo-map.webp) und das [Aktivitätenfenster](screenshots/activities.webp) mit Beispieldaten gegen die [Abnahmeregeln](design-system.md#unterseiten-ansichten-und-aufgaben) prüfen.

## Abgleich nach der Umsetzung

Mit denselben öffentlichen Beispielfotos und der Suche „Porträt“ beginnt das erste Motiv in der [breiten Ansicht](screenshots/photo-library.webp) bei rund 234 px statt 249 px. Im [schmalen Fenster](screenshots/photo-library-compact.webp) beginnt es bei rund 331 px statt 346 px. Die Werte sind aus den gerenderten Aufnahmen abgelesen. In beiden Fällen bleiben Suche, Anzahl und Rücksetzen erreichbar. Eine Aussage über die Geschwindigkeit realer Nutzer lässt sich daraus nicht ableiten.

- **Immich.** Das zusammenhängende Raster und die dauerhaft sichtbare Suche prägen die Bilderseite. Die Zeitleiste ist ein gezielter Sprung, weil die App unterschiedliche Datumsquellen und Sortierungen unterstützt. Die Seitenleiste lässt sich zugunsten der Bilder verkleinern.
- **Google Fotos.** In [Personen](screenshots/people-directory.webp) führen runde Porträts zum Wiederfinden. Dieselbe Bereichsleiste erschließt Verzeichnis und Prüfaufgaben. Die frühere Aufgabenliste rechts konkurrierte mit der horizontalen Navigation nach dem Seitenwechsel. Die [Ortssuche](screenshots/photo-map-place-years.webp) zeigt die in der eigenen Sammlung belegten Jahre.
- **Apple Fotos.** Die [Ansichtsoptionen](screenshots/photo-view.webp) öffnen direkt am Auslöser. Man kann die Auswirkung der Bildgröße im Raster sehen. Auf der [Karte](screenshots/photo-map.webp) bleibt die Ergebnisliste daneben, schmal wechselt man gezielt zwischen Fotos und Karte.
- **Fachspezifische Aufgaben.** In [Dateinamen](screenshots/filenames.webp) erscheint die Auswahlzahl einmal bei der Prüfung. Die [Wartungsübersicht](screenshots/settings-tasks.webp) gruppiert Aufgaben zum Bestand und zur Suche. Beide Seiten lassen komplexe Aktionen erst am jeweiligen Gegenstand erscheinen.

## Erneute Prüfung mit einer gefüllten Bibliothek

Die drei Rückmeldungen zum Personenbereich zeigen denselben Bruch aus verschiedenen Blickwinkeln. Die Sortierung hatte eine weitere Auswahl hinter dem Menü, eine dauerhafte rechte Spalte entzog dem Raster Platz und beim Wechsel zu Vorschlägen änderten sich Titel, Reihenfolge und Menüort. Das aktuelle Verzeichnis und die Vorschläge teilen sich Titel, Bereichsleiste und Suchwerkzeuge. Bei 1440 px Fensterbreite lag die Oberkante der Leiste in beiden Ansichten bei rund 128 px. Das wurde im laufenden Entwicklungsstand geprüft. Private Bilder und Namen werden für diese Dokumentation nicht übernommen.

## Schablone für eine neue oder überarbeitete Komponente

Die folgenden Angaben gehören zur Beschreibung einer Änderung. Das Beispiel lässt sich für andere Komponenten überschreiben.

| Frage                              | Beispiel „Filter“                                                                                                                                                 |
| ---------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Welchen Zweck erfüllt das Element? | Treffer der aktuellen Quelle eingrenzen. Für die Miniaturgröße die Darstellung verwenden.                                                                         |
| Wo liegt es, was gehört dazu?      | Bei der Suche. Auslöser mit Name, aktiver Anzahl und Öffnungszustand. Panel mit benannten Gruppen und gegebenenfalls Abschlussaktionen.                           |
| Wem gehört der Zustand?            | Die Ansicht hält die angewandten Kriterien. Das Panel hält nur den unbestätigten Entwurf. Die Anzahl zählt wirksame Kriterien, keine Treffer.                     |
| Was passiert bei wenig Platz?      | Name oder verständliches Symbol mit zugänglichem Namen und Anzahl erhalten. Panel im Fenster begrenzen, Inhalt separat scrollen.                                  |
| Wie wird es bedient?               | Öffnen per Klick, Eingabe- oder Leertaste. Tab erreicht Eingaben. Escape schließt die oberste Ebene und verwirft den Entwurf. Fokus zurück zum Auslöser.          |
| Was sieht man im Sonderfall?       | Bei leerem Ergebnis Kriterien behalten. Nach einer fehlgeschlagenen Anfrage den Entwurf für einen neuen Versuch erhalten.                                         |
| Was belegt die Umsetzung?          | Aufrufstelle und gemeinsamen Baustein verlinken. Geschlossen, geöffnet, angewandt und zurückgesetzt mit identischer Quelle und identischem Bildausschnitt prüfen. |

Für den Vergleich eine Ausgangsaufnahme und eine Aufnahme nach der Änderung mit demselben Bestand, Fenster, Zoom, Theme und Scrollanker gegenüberstellen. Die Höhe bis zum ersten Medium, sichtbare vollständige Gesichter und Anzahl gleichrangiger Aktionen erfassen. Anschließend Tastaturweg und Rückkehr separat testen. Ein Screenshot allein belegt weder Fokusführung noch den tatsächlichen Aktionsumfang.

## Barrierefreiheit als Abnahmekriterium

- [WCAG 2.2, Kontrast](https://www.w3.org/TR/WCAG22/#contrast-minimum) verlangt in Stufe AA für gewöhnlichen Text mindestens 4,5 zu 1, für großen Text mindestens 3 zu 1. Für [erforderliche visuelle Merkmale von Bedienelementen und Zuständen](https://www.w3.org/TR/WCAG22/#non-text-contrast) gelten grundsätzlich 3 zu 1 zur angrenzenden Farbe. Beschriftungen über Fotos auf hellen und dunklen Motiven prüfen.
- [Zielgröße](https://www.w3.org/TR/WCAG22/#target-size-minimum) bezieht sich auf die anklickbare Fläche. Der AA-Richtwert beträgt 24 × 24 CSS-Pixel mit definierten Ausnahmen. Für kleine Symbole die Trefferfläche vergrößern. [Tastaturfokus](https://www.w3.org/TR/WCAG22/#focus-not-obscured-minimum) darf durch fixierte Leisten nicht vollständig verdeckt sein. Für Face Manager den ganzen Fokusring sichtbar halten.
- Das W3C beschreibt für [Befehlsmenüs](https://www.w3.org/WAI/ARIA/apg/patterns/menubar/) Pfeiltasten und die Rückkehr aus Untermenüs. Ein Filterformular mit Eingaben bleibt ein Formular. Für [modale Dialoge](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/) den Fokus hineinsetzen, Tab im Dialog halten und beim Schließen zurückführen. Bei unwiderruflichen Aktionen zuerst eine sichere Option fokussieren.

## Vom Aufnahmeort zur Fotobuchseite

Die folgenden Beobachtungen beruhen auf den verlinkten Bedienhilfen und dem Webcode von Immich. Sie beschreiben jeweils die genannte Plattform.

- [Immich Web](https://github.com/immich-app/immich/blob/main/web/src/routes/%28user%29/map/%5B%5Bphotos%3Dphotos%5D%5D/%5B%5BassetId%3Did%5D%5D/%2Bpage.svelte) öffnet zur Ortsgruppe eine schließbare Fotoansicht mit Anzahl und Auswahlaktionen. Auf breiten Bildschirmen liegt sie neben der Karte, auf schmalen darunter. Bei uns bleibt das Raster am Desktop sichtbar. Im kleinen Fenster zeigen vier Vorschaubilder, was sich hinter „Fotos“ verbirgt.
- [Google Fotos für Android](https://support.google.com/photos/answer/6153599?hl=de&co=GENIE.Platform%3DAndroid) verbindet unter „Orte“ eine Karte mit den Bildern im sichtbaren Ausschnitt. Die Heatmap hilft, Schwerpunkte zu finden. Face Manager braucht zusätzlich einen festen Bereich, damit man beim Vergleichen benachbarter Orte und beim Gestalten einer Buchseite dieselben Fotos behält.
- [Apple Fotos auf dem iPhone](https://support.apple.com/de-de/guide/iphone/iph390138909/ios) bietet die Karte in der Mediathek und in Sammlungen an. Eine Miniatur führt zu den Bildern des Aufnahmeorts. Für ein Album ist der räumliche Zusammenhang seiner eigenen Bilder relevant. Deshalb startet ein Fotoalbum mit seinen Aufnahmeorten im Bild und behält den Rückweg zur Sammlung.

### Prüfwege

1. **Stöbern.** Karte verschieben, eine Fotogruppe öffnen und die Karte erneut verschieben. Die Liste bleibt auf die gewählte Gruppe begrenzt. „Fixierung lösen“ wechselt zurück zum sichtbaren Ausschnitt. Ein Foto mit dem Herz markieren und zur Liste zurückkehren.
2. **Wiederfinden.** Ort mit mehreren Aufnahmejahren suchen. „Moab 2025“ soll dieselbe Auswahl liefern wie der Jahresknopf bei Moab. Bei einem widersprechenden Zeitfilter den Filter sichtbar lassen. Aus der Suche zu den Reisevorschlägen wechseln und den Suchtext übernehmen.
3. **Eingrenzen.** Album, Jahr und Favoriten kombinieren. Bei leerem Ausschnitt zuerst die räumliche Begrenzung erweitern können. „Alle Standorte anzeigen“ setzt auch die übrigen Filter zurück.
4. **Reise nachvollziehen.** Vom Foto zum Aufnahmeort, dann zum Verlauf und zu einem wiederholten Besuch wechseln. Stoppfotos, alle Treffer und markierte Einzelbilder sind unterschiedliche Mengen. Vom Stopp zur Liste und vom Verlauf zum ursprünglichen Foto zurückkehren.
5. **Drucken.** Dieselbe Reise als Einzel- und Doppelseite prüfen. Ortsnamen, Route und Falz in der vergrößerten Vorschau kontrollieren. „Zum Ausschnitt“ ändert den Arbeitsbereich. Erst die dortigen Regler ändern die Ausgabe. Die Falzhilfe bleibt beim Export unsichtbar.

## Welche Aufgabe gehört auf welche Fläche?

Die Karte beantwortet zuerst „Wo sind meine Fotos?“. Danach können Nutzer den zeitlichen Ablauf ansehen oder eine druckbare Seite gestalten. Ein Entwurf mit drei gleichrangigen Seiten für Orte, Reisen und Ausgabe hätte die Suche, den aktuellen Bereich und die Auswahl auf jeder Seite gebraucht. Beim Rückweg wäre unklar, welche Auswahl noch gilt. Deshalb teilen sich Standorte und Verlauf eine Karte. Die Druckgestaltung bekommt einen eigenen Dialog mit eigener Auswahl der Etappen und einer unabhängigen Vorschau.

| Beobachtung am bisherigen Stand                                                                                                                      | Entscheidung und Abgleich mit den Vorbildern                                                                                                                                                                                                                         |
| ---------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Auf breiten Bildschirmen standen Titel, Suchfeld und Aktionen weit auseinander. Auf kleinen Laptops brach die Ergebnisüberschrift mitten im Wort um. | Auf breiten Bildschirmen liegen Modus, Suche, Filter und Fotobuch in einer Zeile. Darunter bleibt die Auswahl sichtbar. Bei weniger Platz rücken Suche und Filter in diese Zeile. Wie bei Immich bleiben die Ergebnisse am Desktop neben der Karte.                  |
| Der gleiche Filter war als Zahl und als einzelner entfernbarer Chip sichtbar. Dazu kamen dauerhafte Hinweise zur Offline-Nutzung und zur Karte.      | Die Zahl bleibt in der kompakten Ansicht. Den Offline-Hinweis zeigt das Ebenenmenü an der Stelle, an der man Online-Daten freigibt. Die Quelle bleibt sichtbar.                                                                                                      |
| Größere regionale Ausschnitte zeigten Städte ohne Bezug zu den Fotos.                                                                                | Wie bei Apple führen Vorschaubilder zu den Aufnahmen. Das lokale Ortsverzeichnis liefert auch Namen in der Nähe der Fotos. Sie haben Vorrang vor anderen Städten. Die mitlaufende Auswahl nach dem Vorbild von Google Fotos lässt sich für einen Vergleich fixieren. |
| Die reine Luftlinie wirkte im Buch wie eine tatsächlich zurückgelegte Strecke.                                                                       | Die Legende erklärt die gestrichelte Linie. Die Vorschläge nennen Luftlinie und Zeitabstand. Auto, Motorrad und Zug können dieselben Aufnahmedaten erklären. Erst eine bestätigte Wahl erscheint im Entwurf.                                                         |

Bei der Abnahme auch das Beispielalbum auf 1024 × 768 und 1440 × 940 öffnen. Die Rückkehr zum Album, die Ergebnisüberschrift und die Kartenwerkzeuge müssen lesbar bleiben. In der Gestaltung eine Etappe auf „Motorrad“ setzen, einen Endpunkt ausblenden und dessen Position wiederherstellen. Vorschläge dürfen keine bereits getroffene Wahl ersetzen.

### Rückweg oder neue Auswahl?

Wer ein Album auf der Karte betrachtet, möchte oft die ursprüngliche Sortierung oder Auswahl wiedersehen. Der Pfeil am Albumnamen führt dorthin zurück. Das × daneben löst nur den Filter. Beim Einstieg aus der Albenübersicht oder einem einzelnen Foto steht der jeweilige Rückweg beim Seitentitel. Die kompakte Ansicht zeigt ihn ebenfalls dort, weil die Filter in einem Menü liegen.

Für die Treffer hat das Durchsehen Vorrang. „Galerie“ öffnet die Aufnahmen im Kartenkontext. Die drei Punkte bieten den Wechsel zur Bilderübersicht mit der aktuellen Teilmenge, etwa um sie zusätzlich nach Personen zu filtern. Die Position der Aktionen bleibt beim Verschieben der Karte gleich.

Die Standardkarte erhält im hellen Modus helle Wasserflächen und dunkle Ortsnamen, im dunklen Modus dunkle Wasserflächen und helle Schrift. Das Druckmotiv bleibt unabhängig vom Bildschirmmodus. Die Kartenansicht lädt bei passendem Zoom standardmäßig Online-Details. Eine gespeicherte Offline-Wahl hat Vorrang. Für Druckdetails gilt eine eigene Freigabe.

### Viele Fotos am gleichen Ort

Wer weiß, dass die Familie öfter in Potsdam war, beginnt mit der Karte. Wer eine Feier anhand des Datums sucht, beginnt bei den Albumvorschlägen. Beide Wege führen zur gleichen Fotoauswahl mit derselben Zuordnung zum gespeicherten Album. Eine weitere Hauptseite für Ausflüge würde diese Entscheidung verdoppeln.

- **Wo war das?** Fotos im Ausschnitt folgen der Karte. Ein fester Bereich bleibt beim Verschieben erhalten. „Besuche“ fragt erst beim Öffnen die zugehörigen Fototage ab. Der neueste passende Jahrgang wird zuerst angezeigt.
- **Welcher Samstag war es?** Tage enthalten nur Fotos der Auswahl. Uhrzeiten unterscheiden mehrere Ereignisse am selben Tag. Die Liste der Tage bleibt auch dann verfügbar, wenn die Vorschläge für einen Jahrgang begrenzt sind.
- **Wie bekomme ich die gesamte Reise?** Ein gemeinsames Foto verbindet den Kartentreffer mit einem Anlass. Eine zeitliche Überschneidung allein würde die parallele Reise eines anderen Familienmitglieds einschließen. Der Vorschlag darf weitere Fotos enthalten und weist die Teilmenge aus.
- **Habe ich das schon sortiert?** Ein gespeicherter Vorschlag öffnet sein Album. Den nächsten offenen Anlass findet man unter „Alben“. Das Titelbild öffnet die Fotos, „Reise auf Karte“ den Verlauf und „Entwurf öffnen“ eine bereits gestaltete Buchseite.

Für die Browserprüfung erzeugt `UI_SMOKE_FAMILY=1 UI_SMOKE_ONLY=familyVisits ./scripts/check-ui.sh` eine isolierte Bibliothek mit 25.285 synthetischen Bildern. Die Serie enthält wiederkehrende Ausflüge, Gruppen am selben Tag, Aufnahmen ohne Position und mehrtägige Reisen. Die Platzhalter prüfen die zeitliche und räumliche Zuordnung. Sie erlauben keine Aussage über die Qualität der visuellen Ähnlichkeitssuche in echten Familienfotos.
