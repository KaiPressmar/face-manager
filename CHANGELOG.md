# Änderungsprotokoll

Dieses Protokoll wird in Face Manager angezeigt und beschreibt ausschließlich
Änderungen, die Anwender in der veröffentlichten Anwendung wahrnehmen können.
Technische Entwicklungs-, Test- und Release-Details gehören in Commits und Pull
Requests, nicht in diese Versionshinweise.

## [Unreleased]

### Neu

### Verbessert

- Unter „Modelle und Suche“ kannst du beide Suchmodelle gemeinsam laden und aktivieren und das Gesichtsmodell importieren. Fehlen Modelle, weist Face Manager auch nach dem Update einmal darauf hin.

### Behoben

## [0.33.0] - 2026-12-24

### Neu

- Mit „Rahmen bearbeiten“ kannst du ein Gesicht verschieben oder neu umrahmen, ohne die Zuordnung zu verlieren. Der Ausschnitt bleibt beim erneuten Import erhalten und wird von automatischen Vergleichen ausgenommen.
- Direkt am Foto kannst du einem einzelnen Gesicht eine Person zuweisen oder es als unbekannt markieren. Über „Gesichtsgruppe öffnen“ wechselst du zur gemeinsamen Bearbeitung. In den Bilddetails erreichst du die Gesichter auch bei ausgeblendeten Markierungen.

### Verbessert

- Unsichere Personenvorschläge kannst du am Foto übernehmen oder korrigieren. In der Vorschlagsansicht kannst du für ausgewählte Gesichter auch eine andere Person wählen.
- Offene Ecken und Namensschilder lassen erkannte Gesichter frei. Über das Gesichtssymbol blendest du die Markierungen in der Fotoübersicht, in allen Galerien und beim manuellen Markieren gemeinsam ein oder aus. Die Auswahl „Nur zugeordnete Gesichter“ bleibt dabei erhalten.

## [0.32.0] - 2026-12-24

### Neu

- Unter „Besuche“ findest du Fototage, Ereignisse und Reisen im Kartenausschnitt und kannst passende Vorschläge als Album speichern.
- Die Albumvorschläge lassen sich nach wiederkehrenden Orten, Ausflügen und Speicherstatus filtern. Aus Reisealben kommst du direkt zur Karte.
- Für Reiseabschnitte kannst du jetzt auch ein Motorrad auswählen.
- Mit Umschalt und Ziehen wählst du einen Kartenbereich, mit Umschalt+Enter fixierst du den Ausschnitt.
- Unter „Bilder → Ansicht“ kannst du Fotos nach Jahr, Monat, Tag oder Ordner gruppieren.

### Verbessert

- Auf der Fotokarte findest du Bilder über Fotovorschauen und die gemeinsame Suche nach Ort und Jahr und kannst den Kartenausschnitt fixieren.
- Die Fotokarte zeigt Gelände und Aufnahmeorte zusammen und öffnet die Galerie direkt bei den Treffern.
- Kartendetails sind beim Zoomen standardmäßig online aktiv. Die Anbieter erhalten den angefragten Bereich und deine IP-Adresse. Unter „Kartendarstellung“ kannst du das dauerhaft ausschalten.
- Auch kürzere Tagesausflüge können als Reise vorgeschlagen werden, wenn mehrere Fotos einen Aufenthalt und die Rückkehr belegen.
- Die Vorschläge für Verkehrsmittel berücksichtigen Entfernung und Zeit zwischen den Fotos und zeigen bei mehrdeutigen Strecken mehrere Möglichkeiten.
- Fotobuchkarten haben eine neue Gestaltung mit Verkehrsmittelsymbolen und lassen sich vor dem Speichern in Originalgröße prüfen.

## [0.31.0] - 2026-12-23

### Neu

- Unter „Hilfe → Tastenkürzel“ oder mit Alt+K findest du die Tasten für Suche, Filter, Aktivitäten und Navigation.
- Du kannst auch WebP, AVIF, GIF, TIFF, BMP und JFIF importieren, ansehen und Gesichter darin erkennen lassen.
- Unter „Bilder“ findest du auch Videos. Spiele Clips und animierte GIFs ab, kopiere Einzelbilder oder speichere sie als PNG. Erkannte Gesichter führen zur passenden Stelle im Video.
- Unter „Alben“ findest du deine Sammlungen nach Albumtitel, Reisename oder Reisejahr und kannst Reisealben und Fotobuchentwürfe direkt öffnen. In schmalen Fenstern findest du die Übersicht unter „Mehr“.
- Unter „Alben → Vorschläge“ findest du Ereignisse, Reisen und mögliche Urlaube, prüfst die Fotos und erstellst daraus ein Album.
- Der Weihnachtslook bringt eine Lichterkette und ein verschneites Winterdorf in die App. Klicke in den Schnee, um einen Schneemann zu bauen. Die Animationen kannst du jederzeit pausieren.
- Während eines Imports kannst du bereits verarbeitete Gesichter auswählen und einer Person zuordnen.
- Du kannst Fotos auch ohne eingerichtete Gesichtserkennung hinzufügen. Unter „Aktivitäten“ holst du die ausstehende Analyse nach, sobald das Modell eingerichtet ist.
- Unter „Modelle einrichten“ bereitest du Gesichtserkennung, ähnliche Fotos und Inhaltssuche an einem Ort vor. Vorhandene Modelle werden erkannt; Downloads startest du selbst.
- Unter „Bilder → Ordner verwalten“ kannst du einzelne Unterordner vom Import ausschließen und wieder einbeziehen, auch wenn sie gerade nicht erreichbar sind.
- In der Ordnerverwaltung kannst du bereits importierte Fotos eines Zweigs aus der Bibliothek ausblenden und wieder einblenden, ohne Dateien oder Zuordnungen zu löschen. Die Vorschau zeigt dir, welche Fotos betroffen sind.
- Unter „Bilder“ filterst du nach Aufnahmetag, Zeitraum oder Monat. Die Zeitleiste springt zum Dateidatum. „Alle N Treffer wählen“ wählt bis zu 2.000 Treffer einer Suche, nicht nur die bisher gezeigten.
- Bei den Vorschlägen einer Person kannst du abgelehnte Gesichter wieder für neue Vorschläge freigeben.
- Ist für eine Person noch kein Gesicht bestätigt, zeigt „Auffällige Gesichter“ unter „Als typisch verwendet“, womit Face Manager vergleicht. Mit „Das ist …“ und dem Namen der Person bestätigst du mit einem Klick die richtige Gruppe.
- Die Personenliste lässt sich nach Name oder nach Anzahl der Gesichter sortieren und zeigt, wo noch Gruppen oder Vorschläge zu prüfen sind.

### Verbessert

- Unter „Personen“ und „Alben“ erkennst du den aktiven Bereich an der farbigen Fläche. Suchfelder und Schaltflächen haben eine einheitliche Form. Beim Seitenwechsel behalten Navigation und Inhalte während des Ladens ihren Platz. Dezente Platzhalter zeigen, wo Fotos, Personen und die Karte erscheinen.
- Die Seitenleiste lässt sich auf Symbole verkleinern. So bleibt mehr Platz für Fotos und Karte. Unter „Ansicht“ passt du die Bildgröße an. In „Bilder“ findest du dort auch die Sortierung und die Gesichtsmarkierungen.
- Unter „Personen“ wechselst du über dieselbe Leiste zwischen dem Verzeichnis und allen Prüfbereichen. „Mögliche Fehler“ zählt offene Hinweise nach abgeschlossener Prüfung, „Aussortiert“ die abgelegten Gesichter. Unter „Vergleichsgrenzen“ erfährst du bei Bedarf, weshalb nur ein Teil geprüft werden konnte. Sortierung und Größe wählst du direkt im Menü.
- In der Kartensuche wechselst du zwischen Ort, Tag und Reise. Mit den Pfeiltasten wählst du Orte und Aufnahmejahre aus. Wechsle oben zwischen „Standorte“ und „Verlauf“, um die Aufnahmeorte deines Bereichs in zeitlicher Reihenfolge zu sehen. Am Computer durchsuchst du die Einstellungen, während die aktuelle Aufgabe sichtbar bleibt.
- Beim Prüfen stehen die Gesichter im Vordergrund. Wähle gezielt einzelne Gesichter, eine Auswahl oder eine ganze Gruppe. Im Originalfoto weist du das markierte Gesicht direkt zu, ohne andere Gesichter auf dem Bild zu verändern. Auch während eines Imports kannst du bereits verfügbare Gesichter bearbeiten.
- Unter „Ohne Namen“ prüfst du eine Gruppe auf einmal und blätterst innerhalb deiner Suchtreffer weiter. Einen passenden Vorschlag für die ganze Gruppe kannst du direkt bestätigen. Unter „Aussortiert“ bleiben die Zahlen neben den Kategorien lesbar; Vorschaubilder helfen, Gruppen wiederzufinden.
- Reisevorschläge finden auch kurze Folgen von Fotos ohne Standort und bieten weitere passende Aufnahmen zur Auswahl an.
- Auf der Fotokarte und im Reiseverlauf bleibt mehr Platz für die Karte; die Fotos eines Stopps findest du direkt beim Stopp.
- In der Galerie ersetzt die Fotoauswahl Suche und Filter, ohne den aktuellen Bereich zu verbergen. Die Bild- und Inhaltssuche zeigt, welche Fotos sie durchsucht, und fragt nach, wenn sie einen Filter nicht übernehmen kann.
- Im schmalen Fotovergleich wechselst du zwischen zwei großen Bildern; bei gekoppeltem Zoom reicht ein Satz Bedienelemente.
- Auf der Karte erkennst du, ob die Fotos aus dem sichtbaren Ausschnitt oder einem festen Bereich stammen. In der Kartengalerie kannst du einzelne Fotos markieren und nur diese in „Bilder“ öffnen oder einem Album hinzufügen.
- Die Suche nach Einstellungen wie Sicherung oder Vorschau bleibt beim Wechsel zwischen Einstellungsbereichen erreichbar.
- Unter „Aktivitäten“ erkennst du Fortschritt und Ergebnisse laufender Importe auf einen Blick. Die Warteschlange öffnest du bei Bedarf. Warnungen bleiben sichtbar. Hintergrundoptionen öffnen getrennt von den Aufgaben; laufende und pausierte Fotoindizes bleiben erkennbar.
- Bei Gesichtsvorschlägen siehst du, ob sie auf laufende Importe warten oder schon berechnet werden. Ist genau ein laufender Import der Grund, springst du direkt zu seinem Fortschritt. Bereits verfügbare Vorschläge kannst du inzwischen prüfen.
- Unter „Mögliche Fehler“ siehst du, ob Face Manager noch wartet oder Gesichter prüft und wie viele bereits geprüft wurden. Aus „Aktivitäten“ gelangst du direkt zu den Hinweisen.
- Unter „Aktivitäten“ findest du auch laufende Sicherungen, Wiederherstellungen und längere Sammelumbenennungen sowie den Weg zurück zur passenden Ansicht.
- Bei der Sammelprüfung übernimmst du standardmäßig nur bereits angesehene Gesichter. Möchtest du auch ungesehene Gesichter zuordnen, zeigt eine separate Bestätigung den genauen Umfang.
- Eine Zuordnung lässt sich in der Erfolgsmeldung rückgängig machen. Passt beim Tippen genau eine vorhandene Person, übernimmt Enter ihren Namen.
- „Vorschläge“ öffnet eine gemeinsame Liste. Die Sammelprüfung nach Person ist ein eigener Einstieg; laufende Aktualisierungen wechseln die Ansicht nicht.
- Hat eine Person erst wenige zugeordnete Gesichter, erklärt die Sammelprüfung, warum es noch keine Vorschläge gibt, wie viele Gesichter aus verschiedenen Aufnahmen noch fehlen und wo passende Gruppen zu finden sind.
- Nach einem Update ist das Neuordnen aller Gesichtsgruppen in großen Bibliotheken deutlich schneller fertig.
- In großen Bibliotheken laden „Bilder“, „Dateinamen“ und die Ordneransicht spürbar schneller, auch direkt nach dem Start, und Zuordnen oder Rückgängigmachen direkt nach dem Aktualisieren der Vorschläge meldet seltener „Bibliothek ist kurz beschäftigt“.
- Zahlen erscheinen überall einheitlich, zum Beispiel „30.000“ statt „30,000“. Die Galerie zeigt die Gesamtzahl der Fotos, etwa „Foto 269 von 71.183“.
- Die Schaltfläche für das Farbschema hat ein gut erkennbares Symbol. „Fotos vergleichen“ ist bei der Fotoauswahl immer sichtbar und nennt, dass dafür genau zwei Fotos nötig sind.
- Auf der Karte kannst du alle Treffer direkt unter „Bilder“ öffnen oder über das Häkchen einzelne Fotos auswählen. In niedrigen Fenstern bleibt mehr Platz für die Karte.
- Unter „Dateinamen“ bleiben Auswahl und Dateiaktionen über der Liste. Die Umbenennungsvorschau trennt unveränderte Namen von Konflikten und zeigt genau, welche Dateien geändert werden.
- Die Rundtour ordnet ihre Schaltflächen übersichtlich an, und unter „Aktivitäten“ zeigen pausierte Aufgaben keine widersprüchliche Restzeit mehr.
- Die Suche nach Inhalt und nach ähnlichen Fotos zeigt jetzt bis zu 200 statt 24 Treffer. Mit „Weitere Treffer anzeigen“ blendest du sie schrittweise ein, und „In Bilder öffnen“ übernimmt alle gefundenen Treffer.
- Große Bibliotheken mit über 100.000 Gesichtern laden „Ohne Namen“, „Vorschläge“ und die Sammelprüfung deutlich schneller und mit viel weniger Daten. Nach dem Übernehmen eines Vorschlags lädt nur noch der geänderte Teil neu, und nach einem Neustart sind die Sammelvorschläge sofort bereit, solange sich die Bibliothek nicht geändert hat.
- Nach einer Bestätigung zeigt die Sammelprüfung in großen Bibliotheken die aktualisierten Vorschläge nach etwa 20 Sekunden statt nach bis zu einer Minute. Gesichter ohne Namen ordnet Face Manager im Hintergrund in kleinen Schritten neu, deine Zuordnungen laufen dabei ohne Wartezeit weiter, und neue Gesichtsgruppen aus einem Import landen danach automatisch in passenden vorhandenen Gruppen.
- „Auffällige Gesichter“ findet fremde Gesichter jetzt auch innerhalb einer gemischten Gruppe, und neue Vorschläge erscheinen früher, während die Reihenfolge noch berechnet wird.
- Große Zuordnungen aus der Sammelprüfung mit mehr als 5.000 Gesichtern stehen im Änderungsverlauf als ein einziger Schritt und lassen sich auf einmal rückgängig machen, bis 50.000 Gesichter je Schritt.
- Die Namensauswahl zeigt zuletzt benutzte Personen oben. Ist ein Prüfbereich leer, geht es automatisch zum nächsten weiter, und Hinweise zu mehreren Fotos nennen den Dateinamen.
- Das Personenprofil zeigt zuerst die Fotos. Über „Zuordnungen prüfen“ erreichst du Korrekturen und gezielte Prüfungen für diese Person.
- Unter „Ohne Namen“ gilt ein Name ohne Markierung für die ganze Gruppe. Bei mehr als 200 Gesichtern fragt die App vorher nach.
- Unter „Bilder“ folgt die Tastatur der Lesereihenfolge des Rasters, und auch bei Zehntausenden Fotos bleibt das Raster flüssig. Viele unbenannte Gesichter auf einem Foto fasst ein einziger Hinweis zusammen, die gewählte Gesichtsmarkierung bleibt gespeichert, und während einer neuen Suche bleiben die bisherigen Treffer abgedunkelt sichtbar.
- In der Galerie wechselst du mit den Pfeiltasten ohne Verzögerung zwischen Fotos. Nach dem Anlegen eines Albums führt „Album anzeigen“ direkt dorthin, und weniger häufige Aktionen der Auswahlleiste liegen unter „Mehr“.
- Die Fotoliste der Karte lädt beim Scrollen automatisch nach, und die Markierungen auf der Karte sind auch auf kleinen Bildschirmen gut zu treffen.
- Die Suche nach Inhalt und nach ähnlichen Fotos antwortet nach der ersten Suche deutlich schneller. Die Inhaltssuche bereitet sich schon beim Öffnen vor, sodass auch die erste Suche nach dem Start zügig antwortet.
- Beim Laden des Modells für die Inhaltssuche siehst du Quelle und Größe. Falls der direkte Download nicht klappt, kannst du die passende ZIP-Datei separat herunterladen und offline installieren.
- Vorschaubilder in „Bilder“, in der Bildansicht und auf der Karte, Gesichtsausschnitte, Personenporträts, Albumcover und Suchtreffer erscheinen beim erneuten Öffnen oder nach einem Neuladen sofort, ohne erneute Anfrage an den Server. Geänderte Fotos und Gesichtsmarkierungen erscheinen weiterhin sofort aktuell.
- Die Einstellungen beginnen mit „Darstellung“, selten benötigte Optionen stehen unter „Für Fortgeschrittene“, und das vollständige Neugruppieren fragt vorher nach. Ein Link auf einen Einstellungsbereich öffnet ihn direkt.
- Die Rundtour führt in sieben Schritten durch die App und merkt sich, wo du warst. Fokusrahmen, Beschriftungen für Bildschirmleser und Tastaturbedienung sind in Hilfe, Personenauswahl und Galerie verbessert.
- Unter „Aktivitäten“ heißt die Leistungseinstellung „Rechenleistung“, laufende Aufgaben hältst du mit „Anhalten“ an, und abgelöste Gruppierungsläufe erscheinen als „Abgebrochen“ statt als Fehler.
- Nach dem Umbenennen einer Person bestätigt das Profil den neuen Namen, und der Verlauf beschriftet Umbenennungen richtig.

### Behoben

- Unter „Dateinamen“ ersetzt Face Manager auch ältere Zusätze mit einzelnen Vornamen, Spitznamen oder abgekürzten Namen, damit sie beim Umbenennen nicht doppelt erscheinen.
- Bricht das Einlesen eines Videos wiederholt ab, zeigt Face Manager den Clip unter „Betroffene Pfade ansehen“ und fährt mit dem Import fort.
- Nach einem Bibliothekswechsel bleiben alte Prüfungsergebnisse ausgeblendet, bis die neue Bibliothek geladen ist.
- Der Hinweis „Bibliothek ist kurz beschäftigt – wird wiederholt …“ verschwindet auch dann, wenn die Verbindung beim erneuten Versuch abbricht.
- Die Namensvorschau bleibt bedienbar, wenn einzelne Angaben zu anderen betroffenen Personen fehlen.
- Nach dem Löschen von Originalen kannst du fehlende Fotos gezielt je Bilderordner oder Unterordner prüfen und verwaiste Einträge nach einer Vorschau entfernen. Andere verfügbare Speicherorte und Originaldateien bleiben erhalten.
- Eine aufgehobene Fotoauswahl bleibt leer, auch wenn gerade alle Treffer geladen werden. Die Zeitleiste springt auch bei erneuter Wahl desselben Monats zu dessen Anfang, und bei weiteren Suchtreffern landet der Tastaturfokus auf dem ersten neu angezeigten Foto.
- „Abbrechen“ hält das Neuordnen unbenannter Gesichter auch dann an, wenn es gerade auf die Bibliothek wartet.
- Bei einer unvollständigen Favoritenänderung siehst du, wie viele Fotos bestätigt wurden und für welche noch keine Bestätigung vorliegt.
- Eine beschädigte Bibliothek wird im laufenden Betrieb nicht mehr automatisch durch eine leere ersetzt.
- Der Fotovergleich zeigt für jedes Bild getrennt, ob das Original oder die Vorschau lädt. Ist ein Foto nicht erreichbar, kannst du es erneut laden, ohne den Vergleich zu schließen.
- In sehr kleinen Fenstern lässt die Navigation mehr Platz für Fotos. Das erste Foto im Personenprofil und die ersten Prüfhinweise sind wieder ohne Scrollen erreichbar.
- Unter „Ohne Namen“ zeigen Überschrift, Gesichter und Aktionen nach einer Zuordnung oder nach dem Umsortieren der Liste wieder dieselbe Gruppe.
- Hintergrundaufgaben bleiben in Containern oder Diensten mit Speicherlimit nicht mehr dauerhaft auf „Pausiert“ stehen.
- Fotos, die über verknüpfte Ordner (Symlinks) mehrfach gefunden wurden, erscheinen nach dem Start, einem Import oder einer Wiederherstellung nur noch einmal.
- Selbst eingegebene Namen wie „Tante Berta“ landen nicht mehr unter „Namensteile prüfen“.
- Scheitert nach einer Zuordnung unter „Ohne Namen“ das Neuladen der Liste, bleibt keine verschwundene Gruppe mehr ausgewählt.
- Unter „Ohne Namen“ erscheint dieselbe Gruppe nicht mehr doppelt in der Liste.
- Die automatische Neuordnung der Gesichtsgruppen bricht nicht mehr ab, wenn du währenddessen Gesichter zuordnest.
- Neue Gruppen zeigen wieder „Wird einsortiert …“, solange Face Manager sie einsortiert.
- Wenn du einem Gerät den WLAN-Zugriff entziehst, wird die offene Verbindung zuverlässig beendet.

## [0.30.0] - 2026-12-12

### Neu

- Gesichter lassen sich in der Prüfansicht mit der Tastatur zuordnen: J und K springen zur nächsten oder vorigen Gruppe, Leertaste oder X wählt die ganze Gruppe aus, Strg+Z und Strg+Umschalt+Z machen Änderungen rückgängig oder wiederholen sie. Schlägt Face Manager für die ausgewählten Gesichter eine Person vor, übernimmst du sie mit Enter.

### Verbessert

- „Aus Person entfernen“ und „Erneut prüfen“ reagieren auch in großen Bibliotheken sofort, statt die Bibliothek minutenlang zu blockieren. Face Manager sortiert die Gesichter danach im Hintergrund in passende Gruppen ein und zeigt dabei „Wird einsortiert …“.
- „Auffällige Zuordnungen“, die Übersicht der Gesichtsgruppen und „Ohne Namen“ öffnen in großen Bibliotheken deutlich schneller und bleiben auch mit zehntausenden Gruppen flüssig bedienbar.
- Unter „Dateinamen“ laden auch die letzten Seiten sofort, und die Gesamtzahl bleibt beim Blättern gleich. Wiederholte Suchen nach Bildinhalten antworten schneller.
- Personenvorschläge bleiben nach dem Annehmen sichtbar und prüfbar, während Face Manager im Hintergrund weiterrechnet oder neu gruppiert. Änderungen, die keinen Vorschlag betreffen, lösen keine Neuberechnung mehr aus. Sammelvorschläge annehmen geht auch in großen Bibliotheken in rund einer Sekunde, und „Pro Person“ zeigt die ersten Vorschläge nach wenigen Sekunden.
- „Gesichter korrigieren“ bleibt auch bei Personen mit hunderten Untergruppen flüssig, weil zunächst nur die nächsten Gruppen angezeigt werden.
- Enter legt im Namensfeld keine neue Person mehr an, damit ein Tippfehler keine doppelte Person erzeugt. Neue Personen legst du weiter über die eigene Schaltfläche an.

### Behoben

- Wird „Person anlegen und zuordnen“ rückgängig gemacht, verschwindet auch die neu angelegte Person wieder, statt leer im Verzeichnis zu bleiben. Nach dem Umbenennen einer Person lassen sich ältere Änderungen wieder rückgängig machen.
- Nach „Rückgängig“ erscheinen Personen bei den Sammelvorschlägen und Gruppen unter „Ohne Namen“ wieder, ohne die Seite neu zu laden. „Pro Person wird berechnet …“ bleibt nicht mehr stehen.
- „Gesichter korrigieren“ im Personenprofil reagiert wieder zuverlässig. Die Dialoge „Andere Person …“ und „Zusammenführen“ zeigen ihre Vorschlagsliste und die Bestätigung vollständig. „Nur geladene Gruppen zuordnen“ beschreibt jetzt, welche Gruppen gemeint sind.
- Das Satellitenbild der Karte scheint nach einem Seitenwechsel nicht mehr durch andere Seiten.
- Fotos, die über eine Ordnerverknüpfung ein zweites Mal erfasst wurden, erscheinen im Ordnerbaum und unter „Dateinamen“ nicht mehr doppelt. „Bilderordner hinzufügen“ meldet Ordner, die es nicht gibt.
- Kleinere Korrekturen in Fotos, Alben und Suche: Bilddetails zeigen Aufnahmedatum und Bildgröße, nach dem Schließen der Vollansicht steht der Fokus auf dem zuletzt gezeigten Foto, „Aus Album entfernen“ wirkt auch auf eine Auswahl, leere Filter lassen sich nicht mehr speichern, das Menü „Sucharten“ wird nicht mehr verdeckt, und Hinweise zu Fotobuchgrößen, leeren Alben und fehlenden Ordnern sind klarer.

## [0.29.0] - 2026-12-11

### Neu

- Im Personenprofil siehst du direkt passende unbenannte Gesichter und Hinweise auf bestehende Zuordnungen, die sich zu prüfen lohnen.
- In den Gesamtlisten für Vorschläge und Prüfhinweise kannst du Personen nach Namen suchen und die Einträge alphabetisch sortieren.
- Sammelvorschläge pro Person: Unter „Vorschläge“ zeigt Face Manager für jede Person alle passenden unbenannten Gesichter auf einer Karte, auch einzelne Gesichter und Kleinstgruppen, etwa „120 Gesichter in 40 Gruppen sehen aus wie Anna“. Alles ist vorausgewählt: Du wählst nur Unpassendes ab, per Klick, Leertaste oder mit X für eine ganze Gruppe, und ordnest dann alle übrigen mit einem Klick oder Enter zu, auch in Gruppen, die du noch nicht angesehen hast. „Nicht diese Person“ schlägt die abgewählten Gesichter nicht erneut vor, auch nach einer Neugruppierung. Die bisherige Ansicht findest du unter „Einzelne Gruppen“.
- In „Ohne Namen“ kannst du Gruppen nach Größe sortieren und filtern, zum Beispiel nur Einzelgesichter oder Gruppen mit mehr als 10 Gesichtern. Mehrere Gruppen wählst du per Häkchen aus und ordnest sie gemeinsam einer Person zu oder sortierst sie aus. Die Suche findet auch Gruppen, für die eine Person vorgeschlagen wird.
- Im Personenprofil zeigt „Auffälligste zuerst“ die Gesichter, die am wenigsten zur Person passen, mit einem kurzen Grund wie „Ähnelt eher …“. Du kannst sie einzeln oder gemeinsam zur vorgeschlagenen oder einer anderen Person verschieben, aus der Person entfernen oder als „Kein Gesicht“ aussortieren, auch mit der Tastatur. Von dir zugeordnete oder bestätigte Gesichter sind markiert und werden nie automatisch verändert. Ganze Gruppen, die nicht zur Person passen, erscheinen oben als eigener Abschnitt; du ordnest sie auf einmal zu oder prüfst vorher die einzelnen Gesichter. Die Profilübersicht weist darauf hin, wenn Gesichter oder ganze Gruppen einer anderen Person ähneln.

### Verbessert

- Der Änderungsverlauf zeigt bis zu 50 Änderungen („Mehr anzeigen“), kleine Vorschaubilder der betroffenen Gesichter und die Person, aus der sie kamen. Zugeordnete Sammelvorschläge sind darin erkennbar.
- Gesichtsvorschläge sind schneller verfügbar. Du kannst geladene Vorschläge bereits zuordnen, während weitere Vorschauen noch laden.
- Face Manager fasst ähnliche Gesichter zu weniger, dafür größeren Gruppen zusammen. Unter „Ohne Namen“ findest du dadurch weniger Kleinstgruppen, und die Gesichter einer Person verteilen sich auf weniger Teilgruppen. Gesichter verschiedener Personen, getrennte Gesichter und abgelehnte Vorschläge bleiben weiterhin getrennt.
- Nach dem Update gruppiert Face Manager die Gesichter einmalig automatisch im Hintergrund neu. Zuordnungen zu Personen bleiben erhalten, und selbst gewählte Einstellungen für die Gruppierung werden nicht überschrieben.
- Ist die Bibliothek kurz beschäftigt, wiederholt Face Manager Zuordnungen und andere Änderungen in der Prüfansicht automatisch und zeigt dabei „Bibliothek ist kurz beschäftigt – wird wiederholt …“.
- Die Prüfansicht lädt nach Änderungen nichts mehr doppelt nach und reagiert dadurch schneller. Neue Vorschläge erscheinen von selbst, sobald sie fertig berechnet sind.

### Behoben

- In schmalen Fenstern zerreißen die Bereiche „Personenverzeichnis“, „Vorschläge“ und „Ohne Namen“ ihre Namen und Zahlen nicht mehr mitten im Wort.
- Bei widersprüchlichen Gesichtern markiert Face Manager auch in der Einzelansicht die betroffenen Ausschnitte. Du kannst die Auswahl direkt korrigieren.
- Personen lassen sich wieder entfernen, wenn ihre Gesichter zurück zu „Ohne Namen“ wechseln sollen.
- Gruppiert Face Manager im Hintergrund neu, bleiben deine markierten Gesichter erhalten, und die geöffnete Gruppe springt zu der Gruppe, in der diese Gesichter jetzt liegen, statt mit einer Fehlermeldung zu verschwinden.
- Umbenennen, Zusammenführen und Entfernen von Personen sowie das Benennen von Gesichtsgruppen bleiben nicht mehr minutenlang hängen, während im Hintergrund gearbeitet wird. Ist die Bibliothek kurz beschäftigt, kannst du es direkt erneut versuchen.
- „Rückgängig“ nimmt ein Zusammenführen oder Umbenennen von Personen in der Prüfansicht jetzt schon beim ersten Klick zurück.
- Nach dem Umbenennen oder Zusammenführen einer Person zeigt die Namensauswahl sofort die aktuellen Namen, ohne die Seite neu zu laden.
- „Erneut prüfen“ für aussortierte Gesichter lässt sich jetzt rückgängig machen und wiederholen, statt mit einer Fehlermeldung zu scheitern.
- Passt ein eingegebener Name auf mehrere vorhandene Personen, legt Face Manager nicht mehr versehentlich eine doppelte Person an. Du wählst zuerst eine Person aus; „neu anlegen“ bleibt als eigener Schritt möglich.
- „Aussortiert“ öffnet auf einer Kategorie mit Gesichtern statt auf einer leeren. Nach einer Zuordnung bei aktiver Suche zeigt die Liste nicht mehr „Keine Treffer“, während rechts schon die nächste Gruppe erscheint.
- Hinweise wie „Rückgängig gemacht …“ verschwinden beim Wechsel der Ansicht oder nach kurzer Zeit.
- Die Karte „Mehrfach auf demselben Foto“ im Personenprofil bricht nicht mehr Wort für Wort um, und „Pfad“ und „Ordner“ in der Bilderübersicht verdecken die Namen an den Gesichtern nicht mehr.
- Nach dem Annehmen eines Personenvorschlags lassen sich weitere Vorschläge wieder zügig prüfen. Zuvor konnten Vorschläge, passende Gesichter und auffällige Zuordnungen dauerhaft „wird aktualisiert“ anzeigen, und eine einzelne Zuordnung löste eine minutenlange Neugruppierung aller unbenannten Gesichter aus.
- Hintergrund-Neugruppierungen verwerfen keine Auswahl oder Aktion mehr und lassen abgelehnte Vorschläge abgelehnt, solange sich eine Gruppe nicht verändert.
- Face Manager reagiert nicht mehr minutenlang verzögert, wenn mehrere Hintergrundarbeiten und eine Änderung zusammentreffen. Ist die Bibliothek beim Rückgängigmachen oder Wiederholen kurz beschäftigt, kannst du es direkt erneut versuchen.

## [0.28.0] - 2026-12-10

### Neu

- Umbenennen und Zusammenführen von Personen lässt sich im Änderungsverlauf rückgängig machen und wiederholen.

### Verbessert

- Face Manager prüft vor der Installation die digitale Signatur eines Updates.
- Vor einer Aktualisierung legt Face Manager automatisch eine Kopie deiner Bibliothek an. Eine Bibliothek, die eine neuere Version gespeichert hat, öffnet eine ältere Version nicht mehr, sondern lässt sie unverändert und bittet um ein Update. Sicherungen aus einer neueren Version lassen sich aus demselben Grund erst nach einem Update wiederherstellen.
- Face Manager prüft das heruntergeladene Gesichtsmodell und lädt beschädigte oder veränderte Dateien selbstständig neu herunter.
- Die Startseite für den Zugriff vom Handy im Heimnetz kommt jetzt direkt aus dem Face-Manager-Projekt.
- Die Suche nach Dateinamen und Ordnern reagiert in großen Bibliotheken schneller.

### Behoben

- Stürzt das Einlesen eines beschädigten Fotos ab, beendet das Face Manager nicht mehr. Bringt ein Foto die Analyse wiederholt zum Absturz, hält es den Import ebenfalls nicht mehr auf. In beiden Fällen überspringt Face Manager das Foto und zeigt es unter „Betroffene Pfade ansehen“, wo du es gezielt erneut prüfen kannst.

## [0.27.0] - 2026-12-09

### Neu

- Für jede Person kannst du Vor- und Nachnamen sowie einen Spitznamen hinterlegen. Filter, Gesichter und Listen zeigen einen kurzen Namen, der den Nachnamen nur bei gleichen Vornamen so weit ergänzt, wie es zur Unterscheidung nötig ist. Face Manager teilt vorhandene Namen automatisch auf und markiert unsichere Fälle unter „Personen“ zur Prüfung.
- Unter „Einstellungen → Dateinamen“ wählst du, ob vollständige Namen, nur Vornamen oder Spitznamen in die Dateinamen kommen. Beim nächsten Umbenennen ersetzt Face Manager den bisherigen Namenszusatz, wenn er ihn erkennt.
- Öffne Bilder, Personen und die Weltkarte per QR-Code auf einem Gerät im Heimnetz, setze Favoriten und verwalte verbundene Geräte am Computer.
- Markiere Lieblingsfotos mit einem Herz unter „Bilder“, in der Galerie, im Personenprofil und auf der Karte. Mit dem Filter „Favoriten“ siehst du nur diese Fotos, auch auf der Karte, im Reiseverlauf, im Fotobuch und bei der Bildsuche.
- Du kannst zwei Originalfotos nebeneinander öffnen und beim Vergleichen Zoom und Ausschnitt koppeln.
- Speichere häufig verwendete Foto- und Prüffilter unter einem Namen, um sie später wieder zu öffnen.
- Wähle unter „Darstellung“ deine Akzentfarbe. Face Manager passt sie für helle und dunkle Fenster an, damit Texte und Bedienelemente lesbar bleiben.

### Verbessert

- Beim Umbenennen erkennt Face Manager früher angehängte Namen zuverlässiger, auch mit „und“, anderen Trennzeichen oder Personen, die nicht mehr im Foto sind. Der ursprüngliche Dateiname bleibt dabei erhalten, statt einen zweiten Namensblock zu bekommen.
- Die Desktop-App merkt sich Fenstergröße, Maximierung und Ansichtszoom. Die Bilddetails in der Galerie lassen sich in der gewünschten Breite anzeigen.
- Das Kontextmenü am Foto bündelt Aktionen für das Foto und die aktuelle Auswahl.
- Mit Strg+O öffnest du die Importauswahl, mit Strg+F springst du zur Suche im aktuellen Bereich. In der Desktop-App kannst du Bilderordner vor dem Import per Ziehen zur Auswahl hinzufügen.
- Die Hauptnavigation öffnet jeden Bereich in seiner Standardansicht. Mit den Pfeilen neben dem Bereichsnamen gelangst du zu früheren Ansichten samt Filtern und Auswahl zurück.
- In jedem Personenprofil sind Fotos, Prüfhinweise und Gesichtskorrektur über dieselben Bereichslinks erreichbar. Über „Alle Personen“ gelangst du mit deiner Suche zurück zur Übersicht.
- In schmalen und vergrößerten Fenstern passen sich die Kopfzeile und Menüs der verfügbaren Breite an. Fotoergebnisse, Karte und Prüfbelege erscheinen früher im Arbeitsbereich.
- Du kannst Speicherwarnungen für absichtlich getrennte Datenträger unter „Aktivitäten“ ausblenden. Face Manager prüft die Verbindung weiter.
- Nach dem Wiedereinhängen erkennt Face Manager wieder erreichbare Originale zuverlässiger und aktualisiert die Speicherwarnung unter „Aktivitäten“.
- Die Bilderansicht lädt beim Start weniger Daten.
- Große Fotoimporte laufen zügiger weiter, während du Bilder ansiehst oder Gesichter prüfst.
- Bildähnlichkeit und Inhaltssuche bereiten Fotos schneller vor und arbeiten beim Durchsehen der Bibliothek weiter.
- Unter „Aktivitäten“ siehst du, was die Fotoindizes gerade vorbereiten und worauf sie warten.
- Bei der Suche nach ähnlichen Fotos wird das ausgewählte Foto bevorzugt vorbereitet, und Suchen in Alben und Personenansichten starten schneller.
- Bei vorhandener Vorschau zeigt die Galerie das Foto bereits an, während das Original lädt.
- In der Galerie bleibt das gesamte Foto neben oder über den Bilddetails sichtbar. Eine Listenaktualisierung lässt das geöffnete Foto im Blick.
- Auch große Sammlungen mit vielen Gesichtern lassen sich zuverlässig importieren und schneller neu gruppieren.
- Kartenbewegungen werden flüssiger angezeigt und der Reiseverlauf lädt schneller.
- Große Sicherungsexporte benötigen weniger Arbeitsspeicher.
- In der Desktop-App lassen sich die Speicherorte der Bibliothek, von Sicherungen und des Fehlerprotokolls sowie Foto- und Abgleichordner direkt im Dateimanager öffnen.

### Behoben

- Unter Ubuntu führen die seitlichen Maustasten im Desktop-Fenster wieder zuverlässig vor und zurück.
- Unter „Aktivitäten“ verschwinden Speicherwarnungen für Ordner, die Face Manager nach einem Speicherortwechsel nicht mehr verwendet.
- Nach einem kurzen Verbindungsfehler aktualisiert die Inhaltssuche den Fortschritt wieder automatisch.
- Die Einstellungen zur Bildähnlichkeit melden, wenn die Vorbereitung auf freien Speicherplatz wartet.
- Wenn der Status unterbrochener Umbenennungen nicht geladen werden kann, zeigt Face Manager den Fehler an und bietet einen erneuten Versuch an.

## [0.26.1] - 2026-12-04

### Neu

- Face Manager lässt sich jetzt auch auf Ubuntu 22.04 LTS und 24.04 LTS als Desktop-App installieren und aktualisieren.

### Verbessert

- Face Manager bündelt schnell aufeinanderfolgende Gesichtszuordnungen für die Aktualisierung der Gesichtsgruppen.
- Bei einem Widerspruch in der Sammelauswahl führt dich Face Manager direkt zur Schaltfläche „Ersten Widerspruch anzeigen“ und gibt die Zuordnung nach der Korrektur frei.

### Behoben

- Face Manager startet die Vorbereitung der Inhaltssuche, sobald genug Arbeitsspeicher dafür frei ist.
- Unter Ubuntu erkennt Face Manager wieder erreichbare Bilderordner nach dem Einhängen des Datenträgers und blendet die Warnung in „Aktivitäten“ aus.

## [0.26.0] - 2026-12-04

### Neu

- Aktiviere unter „Aktivitäten“ die automatische Beschleunigung. Wenn du Face Manager eine Weile nicht bedienst, erhalten Hintergrundaufgaben mehr Rechenleistung.

### Verbessert

- Die Fotoindizes teilen sich die Rechenzeit mit der Gesichtsgruppierung. Eine pausierte Gruppierung hält die Fotosuche nicht mehr auf.
- Gespeicherte Gesichtsgruppen werden nach einem Neustart einer unterbrochenen Aktualisierung nicht erneut geprüft. Reguläre Programmupdates starten keine vollständige Gruppierung, solange sich das Gruppierungsverfahren nicht geändert hat.
- Markiere passende Vorschläge für dieselbe Person auf einmal. Bei einem Widerspruch zeigt Face Manager die betroffenen Gesichtsausschnitte, damit du sie gezielt prüfen kannst.

### Behoben

- Unter Ubuntu lässt sich ein gültiges Update-Paket wieder über „Face Manager schließen und installieren“ installieren.
- „Jetzt erneut prüfen“ startet eine neue Prüfung des Fotospeichers, auch wenn gerade eine ältere Prüfung läuft. Nach erfolgreicher Prüfung verschwindet die Warnung in „Aktivitäten“.
- „Gesichtsgruppen aktualisieren“ zeigt die letzten Arbeitsschritte wie Speichern und Aufbereiten ohne irreführende Restzeit an.
- Die Galerie zeigt das ganze Foto auch nach dem Laden an. „Auf Karte zeigen“ steht bei Fotos mit Aufnahmeort zur Verfügung.
- Das Farbschema-Menü in der Kopfleiste übernimmt die helle oder dunkle Darstellung der Anwendung.
- Speichere Sicherungen über den Dateidialog. Face Manager bestätigt den Speicherort nach dem erfolgreichen Speichern.
- Nach dem Wiederherstellen älterer Sicherungen kannst du sofort neue Bilder hinzufügen. Verzögerte Ordnerprüfungen starten automatisch, sobald Face Manager bereit ist.
- Bei einer vorübergehenden Sperre bleiben ausgewählte Referenzgesichter für einen weiteren Versuch markiert.
- Fotobuch-Doppelseiten lassen sich im Album speichern und später wieder öffnen. Der Fotobuch-Dialog bleibt auch bei sichtbaren Importhinweisen vollständig bedienbar.

## [0.25.0] - 2026-12-03

### Neu

- Bette in kleinen Ausschnitten deiner Fotobuchkarte auf Wunsch Straßen und Gebäude ein.
- Lade für den Satellitenstil auf Wunsch höher aufgelöste Bilddetails. Kartenausschnitt und Druckauflösung bestimmen die Detailstufe.
- Verschiebe Stopps auf deiner Fotobuchkarte über einen Ortsvorschlag oder Koordinaten und blende unerwünschte Stopps aus.
- Gestalte Fotobuchkarten im Format 28 × 21 cm oder 21 × 28 cm und mit der Farbwelt „Tinte & Papier“.
- Gestalte eine durchgehende Karte für eine Fotobuch-Doppelseite mit einer einstellbaren Falzhilfe.
- „Aktivitäten“ meldet nicht erreichbare Foto-Speicherorte. Sobald der Datenträger wieder verfügbar ist, setzt Face Manager wartende Aufgaben fort.
- Suche in „Bilder“ nach Motiven wie „Zug“ oder „Hund“. Das Modellpaket kannst du direkt laden oder aus einer ZIP-Datei installieren.
- Wenn du den Rechner gerade frei hast, kannst du in „Aktivitäten“ die Vorbereitung beider Fotosuchen vorübergehend beschleunigen.

### Verbessert

- Navigation, Arbeitsbereiche und Dialoge haben in beiden Farbschemata weniger Rahmen. Suchfelder, Filter und Aktionen sind in klaren Reihen angeordnet und lassen sich auch in schmalen Fenstern leichter finden.
- Markiere in „Bilder“ zusammenhängende Fotos mit Umschalt-Klick und öffne ein Foto, während die Auswahl bestehen bleibt.
- Face Manager ergänzt bei älteren Bibliotheken fehlende Fotodaten und Vorschauen im Hintergrund und bereitet die Fotos für die Suche vor, sobald die Originale wieder erreichbar und überprüfbar sind.
- Beide Fotosuchen bereiten auch Bibliotheken mit mehr als 50.000 Fotos vor. Die Beschleunigung passt sich der verfügbaren Rechnerleistung an und läuft auf Wunsch bis zum Abschluss.
- Die Landschaftskarte nutzt im Fotobuch feinere Geländedetails aus lokal mitgelieferten Daten.
- Wähle aus allen vorhandenen Personennamen und prüfe mehrere Vorschläge für dieselbe Person gemeinsam.
- Vergrößere die Oberfläche oder die Karte mit Strg und Mausrad.
- Unter Ubuntu zeigt Face Manager Prozessor und erkannte Grafikkarten schon vor der ersten Analyse. Das Ergebnis einer Update-Installation bleibt in den Einstellungen sichtbar.
- Das Ubuntu-Paket zeigt vor der Installation eine klarere Beschreibung von Face Manager und liefert Anwendungsinformationen für unterstützte Software-Kataloge.
- Andere Importe können weiterlaufen, während ein Import pausiert. Beim Fortsetzen bleiben bereits hinzugefügte Fotos und offene Prüfungen erhalten.
- Karten, Vorschauen und Aktionen erhalten Vorrang, wenn Face Manager gleichzeitig Fotos und Gesichter im Hintergrund verarbeitet.
- Beim Zoomen blendet die Karte passende Stadtdetails ein, von Hauptstraßen bis zu Wegen und Gebäuden.
- Personen, Profile und Gesichtsgruppen sind mit größeren Porträts, weniger Rahmen und klarer hervorgehobenen Aktionen leichter zu überblicken.
- Aktive Filter lassen sich in „Bilder“ und „Dateinamen“ direkt entfernen. In „Bilder“ kannst du die Suche mit „Suchen“ sofort anwenden.
- Die Fotokarte trennt die Ortswahl von der Kartendarstellung. Die Galerie ist bei Fototreffern direkt als erste Aktion sichtbar.
- Übernimm den sichtbaren Kartenausschnitt direkt und springe bei einem gesperrten Fotobuchexport zur betroffenen Stoppkorrektur.
- Reisevorschläge lassen sich nach Reisejahr eingrenzen und nach Beginn sortieren.
- Beim Entfernen von Fotos, Trennen gemeinsamer Ordner und Löschen von Verlaufseinträgen zeigt Face Manager im Bestätigungsfenster, was sich ändert.
- Neue Fotobuchkarten starten im Querformat mit der Farbwelt „Sand & Salbei“ und einer Landschaftskarte. Format und Gestaltung bleiben anpassbar.
- Im Fotobuch-Editor sind Seiteneinstellungen, Bildausschnitt und Darstellung besser gegliedert. Entwurf und Datei-Export haben eigene Bereiche.

### Behoben

- „Diese Seite auswählen“ erhält Markierungen auf anderen Dateinamensseiten. Beim Wechsel zu anderen Filtern meldet Face Manager, wenn die Auswahl zurückgesetzt wird.
- Beim Öffnen und Beenden der Sammelauswahl für Gesichter bleibt der Tastaturfokus bei der passenden Aktion.
- Nach einem Abbruch beim Wiederherstellen einer Sicherung kann Face Manager beim nächsten Start den vorherigen Bibliotheksstand laden.
- Wenn die auf diesem Gerät angelegte Sicherung fehlt, kannst du eine geprüfte externe Sicherung verwenden. Die Vorschau erklärt, was vom bisherigen Stand auf diesem Gerät erhalten bleibt.
- Galerien und die geführte Hilfe bleiben auch bei vergrößerter Oberfläche korrekt ausgerichtet.
- Die Suche nach Bildinhalten meldet frühzeitig, wenn der Arbeitsspeicher nicht ausreicht. Bei der erneuten Installation des Modellpakets bleibt eine Sicherung der vorherigen Installation erhalten.
- Vorübergehend getrennte Datenträger in Unterordnern werden bei Import und Bibliotheksbereinigung berücksichtigt. Eine blockierte Prüfung hält andere Speicherorte nicht auf.
- Fehlgeschlagene Vorschaubilder werden in der geöffneten Galerie erneut geladen, sobald der zugehörige Fotoordner wieder erreichbar ist.
- Die Karte zeigt zuverlässiger an, wann zusätzliche Details geladen sind. Im Fotobuch bleiben feine Geländedetails auch bei einer Störung der Kartenübersicht verfügbar.
- Die Ubuntu-Updateansicht aktualisiert das Installationsergebnis, während sie geöffnet ist.
- Gültige Personenvorschläge kannst du während eines Imports bestätigen. Bei einer vorübergehenden Sperre steht der Grund direkt an der Aktion.
- Der Importhinweis gibt beim Öffnen des Aktivitätenmenüs sofort Platz frei.
- Beim Import bleiben Leerzeichen am Ende von Linux-Ordnernamen erhalten. So wird der gewählte Ordner gescannt.
- Die Wiederherstellungsvorschau meldet direkt, wenn eine ausgewählte Sicherungsdatei leer ist.
- Wenn Face Manager gerade andere Änderungen speichert, bleiben deine Auswahlen erhalten und du kannst Zuordnungen, Einstellungen oder die Bestätigung der Versionshinweise erneut speichern.
- Ein unterbrochener Import lässt sich mit den bereits gespeicherten Fotos und Gesichtern fortsetzen.
- Im Normalbetrieb warten neue Importarbeiten, während du Fotos ansiehst oder Änderungen speicherst. Bei der bewussten Beschleunigung kann die Analyse mehr Leistung nutzen.
- Nach einer bestätigten Zuordnung kannst du weitere gültige Personenvorschläge sofort prüfen, während Face Manager die Liste im Hintergrund aktualisiert.

## [0.24.1] - 2026-12-02

### Neu

- Öffne unter „Aktivitäten“ die Fotos eines Imports und prüfe gezielt die Gesichter, die dabei hinzugekommen sind.
- Suche in „Bilder“ nach Dateinamen oder Ordnerpfaden und kombiniere die Suche mit Filtern für Personen, Alben und Zeiträume.
- Suche mit einem Beispielbild oder direkt aus der Galerie nach ähnlichen Fotos und vergleiche die Treffer mit deiner Vorlage. Face Manager bereitet deine Fotos dafür auf Wunsch im Hintergrund vor.

### Verbessert

- Wenn du ein Foto und die darauf erkannten Gesichter gleichzeitig ansiehst, laden die Vorschauen schneller. Auch die Suche nach Dateinamen und nach ähnlichen Fotos in einem Album oder Personenprofil reagiert zügiger.
- Hell und Dunkel sind in der ganzen App aufeinander abgestimmt. Hauptaktionen, ausgewählte Einträge und der Tastaturfokus sind leichter zu unterscheiden.
- Face Manager läuft auf Windows und Ubuntu. Bis einschließlich v0.23.0 lässt sich die App auch für Android aus dem Quellcode bauen.
- In kleineren Laptopfenstern bleiben die Karte und ihre Fotos oder Reisestopps nebeneinander sichtbar.
- Die Rundtour markiert wichtige Bedienelemente direkt in der App und lässt sich an der zuletzt besuchten Stelle fortsetzen.
- „Gesichter prüfen“ führt zu offenen Vorschlägen oder unbenannten Gesichtern. Aus der Prüfung oder von der Karte findest du direkt zum Ausgangsfoto oder Album zurück.
- In den Aktivitäten siehst du, wie viele Dateien wegen eines nicht unterstützten Bildformats ausgelassen wurden.
- Unter „Daten und Wartung“ siehst du den letzten auf diesem Gerät erstellten Sicherungsexport und die Folgen einer Bibliotheksbereinigung vor dem Bestätigen.

### Behoben

- Die Import-Restzeit berücksichtigt bereits bekannte und neu analysierte Fotos. Bei stark wechselndem Aufwand zeigt Face Manager den Fortschritt ohne Restzeit an.
- Die Bildsuche findet auch stark verkleinerte oder komprimierte Versionen derselben Aufnahme leichter.
- Beim Import erkennt Face Manager Gesichter in gedrehten und gespiegelten Fotos in ihrer aufrechten Ausrichtung.
- Wenn die Bibliothek gerade Änderungen speichert, kannst du die Bildsuche, den Import oder das Speichern eines Albums mit deinen bisherigen Eingaben erneut versuchen.

## [0.23.0] - 2026-11-30

### Neu

- Zoome die Fotokarte mit zwei Fingern und speichere Fotobuchbilder und ZIP-Dateien unter Android am gewählten Speicherort.
- Unter „Bilder → Ordner verwalten“ kannst du gespeicherte Ordner jederzeit prüfen und festlegen, ob neue Fotos automatisch importiert werden.
- In „Bilder“ kannst du Fotos nach Aufnahmezeitraum filtern.
- Auf dem Touchscreen kannst du ein Gesicht markieren, indem du zwei Ecken antippst.
- „Gesichter prüfen“ bündelt Namensvorschläge, unbenannte Gesichter und die Prüfung bestehender Zuordnungen. Face Manager sucht im Hintergrund nach Auffälligkeiten. Du kannst Hinweise und frühere Sicherungen prüfen und mehrere ausgewählte Gesichter gemeinsam korrigieren.
- Unter „Zuordnungen prüfen“ kannst du Zweiergruppen mit wenig Vergleichsmaterial einblenden, bestätigen oder in zwei Einzelgesichter trennen.
- Bei unklaren Personenprofilen kannst du unterschiedlich aussehende Gruppen und ihre Originalfotos nebeneinander vergleichen.
- Öffne vom Foto aus seinen Aufnahmeort, entdecke Reisen um den Aufnahmetag und kehre direkt zum Foto zurück.

### Verbessert

- Ähnliche Gesichter werden vorsichtiger gruppiert. Namensvorschläge berücksichtigen unterschiedliche Aufnahmen. Du kannst bestätigte Vorschläge im lokalen Verlauf rückgängig machen.
- Die Prüfung berücksichtigt auch später bestätigte Vergleichsfotos, etwa wenn jemand eine Brille trägt oder auf älteren Bildern anders aussieht.
- Bei schwer vergleichbaren Gesichtsausschnitten zeigt Face Manager weniger vorschnelle Korrekturhinweise.
- Bei vielen Serienbildern berücksichtigt die Gruppierung auch Vergleichsfotos aus anderen Aufnahmen. Die Zuordnungsprüfung zeigt, wenn ein Vergleich nur teilweise möglich war, und bietet „Rückgängig“ direkt nach einer Korrektur an.
- Beim Verbinden von Gesichtsgruppen zählen mehrere unabhängige Aufnahmen. Face Manager prüft Namensvorschläge direkt vor dem Speichern erneut auf Widersprüche.
- Auf unterstützten Desktop-Systemen erkennt Face Manager Gesichter in kleinen, eng zugeschnittenen Porträts zuverlässiger.
- In den Aktivitäten siehst du neue, bereits vorhandene und nicht lesbare Fotos getrennt. Von dort kannst du betroffene Pfade erneut prüfen oder zu neuen Gesichtern wechseln.
- Große Fotolisten behalten die Auswahl und Scrollposition bei Aktualisierungen und beim Zurückkehren aus anderen Bereichen.
- Wechsle direkt zwischen Hell, Dunkel und System und öffne Einstellungsbereiche auch in schmalen Fenstern schnell.
- Prüfe fehlende Originale, bevor du Bibliothekseinträge entfernst. Bei der Umbenennung siehst du beide Namen und die genaue Zahl der Dateien, die geändert werden.
- Fotos, Filter und Auswahl sind in der Bibliothek übersichtlicher angeordnet. Die Galerie bündelt Dateiaktionen unter „Bilddetails“.
- Die Karte zeigt, ob du Fotos im sichtbaren Ausschnitt oder aus einer festen Auswahl betrachtest. Erste Ortstreffer erscheinen schon während der Suche.
- Eine ausgewählte Reise zeigt ihren Zeitraum, die Reihenfolge der Stopps und die Luftlinie zwischen verbundenen Stopps.
- Auffällige Gesichter kannst du direkt im Vergleich bestätigen oder korrigieren und die Entscheidung rückgängig machen.
- Öffne den Fotobuchentwurf direkt aus dem Reisealbum. In kleinen Fenstern erreichst du die Exportaktionen bei der Vorschau und kannst beim Schließen den Entwurf speichern.
- Unter „Daten und Wartung“ findest du Sicherung, gemeinsame Ordner und Diagnose schneller. Versionshinweise lassen sich nach einem Update bei Bedarf öffnen.
- Große Fotobibliotheken öffnen sich schneller und lange Fotolisten scrollen flüssiger.
- Verschobene Fotos lassen sich mit ihren bisherigen Zuordnungen wiederfinden. Beim Wechsel eines ganzen Ordners siehst du vorab, welche Fotos Face Manager sicher zuordnen kann.

### Behoben

- Die Zuordnungsprüfung berücksichtigt bereits abgelehnte Personen und doppelt erfasste Gesichtsausschnitte zuverlässiger.
- Verschiedene Gesichter auf exakten Fotokopien bleiben beim automatischen Gruppieren getrennt.
- Bei unvollständigen Vergleichen zeigt Face Manager keinen konkreten Namensvorschlag.
- Face Manager hat ein neues App-Symbol und zeigt es unter Ubuntu auch bei geöffnetem Fenster im Dock an.
- Beim erneuten Import bleiben Zuordnungen und Alben bei nachweislich unveränderten Fotos erhalten. Geänderte Originale werden gemeldet.
- Nach einer Wiederherstellung zeigt Face Manager die Aktivitäten, Gesichtsgruppen und Darstellung der gewählten Sicherung. Offene Importe kannst du bewusst fortsetzen.
- Unterbrochene Umbenennungen lassen sich beim erneuten Start prüfen und wiederherstellen. Bestätigte Importabbrüche bleiben nach einem Neustart wirksam.
- Wenn Gesichtsgruppen vorübergehend nicht geladen werden können, zeigt die Prüfung einen Fehler und bietet einen erneuten Versuch.
- Bei Ladefehlern kannst du einen geöffneten Vorschlag oder fehlende Vorschaubilder in der Sammelprüfung direkt erneut laden.
- Beim Abwählen des letzten Gesichts bleibt die Auswahl leer. Nachgeladene Vorschlagsbilder werden nicht ungefragt mit ausgewählt.
- Eine Android-Sicherung zeigt den Speicherfortschritt und bestätigt den Export erst nach erfolgreichem Schreiben.
- Du kannst leere Alben erstellen. Beim Abbrechen kehrst du in der Albenliste an dieselbe Stelle zurück.
- Die Ergebnisse der Ortssuche bleiben sichtbar, während neue Fotos eingelesen werden.
- Die Karte lässt eine Verbindung aus, wenn die Zeit zwischen den Aufnahmen für die Strecke zu kurz ist. Fotos ohne Standort werden einem Stopp nur zugeordnet, wenn auch die Aufnahmen außerhalb des gewählten Albums und Zeitraums dazu passen.
- Beim Speichern eines Fotobuchentwurfs merkt sich Face Manager auch den Kartenausschnitt. Beim Wiederöffnen siehst du den letzten gespeicherten Stand.
- Direkte Albumlinks auf der Karte bleiben auch erhalten, wenn die Albumliste noch lädt oder das Album kurzzeitig unerreichbar ist.
- „Alle Standorte anzeigen“ bringt dich aus einem leeren Kartenausschnitt zur Weltkarte zurück.
- Bei der Album-Auswahl bleiben nur verfügbare Fotos markiert. Die Dateiauswahl bleibt beim Sortieren und Ändern der Seitengröße erhalten.
- Nach dem Entfernen eines Filters bleibt die Tastaturbedienung an der Filterleiste. „Zurück“ schließt in der Galerie zuerst die Bilddetails.
- Die geprüfte Vorschau eines neuen Ordners bleibt erhalten, bis du sie übernimmst oder verwirfst.
- Nach einem fehlgeschlagenen Ordnerwechsel kannst du die Vorschau verwerfen und den bisherigen Ordner erneut prüfen.
- Unter Windows funktioniert die Suche auch bei Ordnernamen mit Umlauten.
- Unterbrochene Umbenennungen aus einer anderen Sicherung kannst du anhand ihrer Dateipfade prüfen und die Bibliothek dabei weiterverwenden.
- Eigene Ortsnamen und Verkehrsmittel in Fotobuchentwürfen bleiben erhalten, wenn neue Fotos zu einem Stopp hinzukommen.
- Beim Blättern durch Prüffälle bleiben Hinweise auch bei einer Aktualisierung auffindbar.
- Nach dem Ausschalten der automatischen Update-Prüfung erscheint kein Hinweis mehr aus einer noch laufenden Prüfung.
- In schmalen Fenstern bleibt die Karte nach „Fotoorte auf Karte zeigen“ oder „Stopp auf Karte zeigen“ direkt mit der Tastatur bedienbar.
- Beim Schließen der Galerie kehrt der Tastaturfokus auch in langen Fotolisten zum ursprünglich geöffneten Foto zurück.
- Beim Schließen unterbrochene Importe laufen beim nächsten Öffnen weiter. Ist ein Ordner nicht erreichbar, wartet sein Import, bis die Quelle wieder verfügbar ist.

## [0.22.0] - 2026-11-27

### Verbessert

- Mit „Kartendetails online“ siehst du beim Zoomen Straßen und Gebäude sowie feinere Gelände- und Satellitenbilder. Ein Maßstab zeigt die Entfernung im aktuellen Ausschnitt.
- Öffne den Verlauf direkt aus einer Standortauswahl und speichere ihn als Reisealbum. In langen Listen findest du Reisen und Stopps über Ort oder Datum.
- Gestalte ein randloses Fotobuchbild, verschiebe oder zoome den Ausschnitt in der Vorschau und passe Ortsnamen, Markierungen und Verbindungslinien an.

### Behoben

- Beim Wechsel zwischen Verlauf und Standorten bleibt die gewählte Reise erhalten. Kartenmarkierungen berücksichtigen den gewählten Bereich.

## [0.21.0] - 2026-11-27

### Verbessert

- In „Karte“ findest du wiederkehrende Reiseziele über die Ortssuche und kannst direkt die Fotos eines Aufnahmejahres auswählen.
- Der Reiseverlauf passt die Karte an die Auswahl an. Liegen mehrere Stopps nah beieinander, kannst du sie über eine gemeinsame Markierung einzeln öffnen.
- „Fotobuchbild gestalten“ ist direkt in der Fotokarte erreichbar. Eine übersichtliche Kartenseite ist voreingestellt, und du kannst quadratische Buchformate, einen eigenen Kartenausschnitt oder eine zusätzliche Stoppliste wählen.

### Behoben

- Einzelne Fotos mit unklarer Aufnahmezeit teilen zusammenhängende Reisen seltener in mehrere Vorschläge auf.

## [0.20.0] - 2026-11-27

### Neu

- In „Personen“ findest du bekannte Personen über ein Verzeichnis mit Porträts und Suche. Jedes Profil zeigt die zugehörigen Fotos und bietet direkte Aktionen zum Korrigieren und Bearbeiten.

### Verbessert

- Unter „Prüfen“ öffnest du Zuordnungsvorschläge einzeln. Dort kannst du Gesichter direkt mit bestätigten Fotos vergleichen. Für mehrere Vorschläge gibt es einen eigenen Auswahlmodus.
- Umbenennen, Zusammenführen und Entfernen sind im jeweiligen Personenprofil gebündelt. Die letzten Änderungen öffnest du bei Bedarf über den Verlauf.
- In „Personen“ siehst du Vorschläge und Gesichter auch in kleineren Fenstern früher. Häufige Aktionen stehen direkt bei der Auswahl.
- Beim Abgleich gemeinsamer Ordner kannst du die beiden Gesichtsausschnitte direkt vergleichen und zur Fallliste zurückkehren.

### Behoben

- Die Suche in „Personen“ filtert beim Wechsel in einen anderen Prüfbereich nicht mehr die neue Liste.
- Beim Schließen eines Originalfotos bleibt der Tastaturfokus am zugehörigen Gesicht. Direkte Links zu aussortierten Fehlerkennungen öffnen die richtige Kategorie.

## [0.19.0] - 2026-11-27

### Neu

- Unter Ubuntu kannst du Updates direkt in Face Manager herunterladen und die Installation aus der App starten.

### Verbessert

- Face Manager räumt nicht mehr benötigte Update-Dateien automatisch auf.
- Die Kopfleiste ist übersichtlicher. Zwischen den Bereichen wechselst du über die Seitenleiste.
- Face Manager merkt sich Kartenstil, Ländernamen, Rastergröße und den Status der Einführung über Neustarts hinweg.
- Ansichten öffnen sich direkt. Kartenfotos, Bildauswahl und der aktuelle Bildausschnitt bleiben bei Hintergrundaktualisierungen und beim Wiederöffnen erhalten.
- Mit der Tastatur kannst du direkt zum Hauptinhalt springen.
- Statusangaben unter „Personen“ sind im hellen Design besser lesbar.
- In kleinen Fenstern kannst du Gesichtsgruppen auf voller Breite prüfen und direkt zur Gruppenliste zurückkehren.
- Auf der Fotokarte wechselst du in kleinen Fenstern direkt zwischen Karte, Fotos und Reisestopps.
- Navigation und Filter brauchen in kleinen Fenstern weniger Platz, sodass du Fotos, Dateien und Einstellungen früher siehst.

### Behoben

- Die Fotokarte öffnet sich unter Ubuntu wieder.
- Der Ansichtsverlauf funktioniert auch nach dem Neuladen bei gesperrtem Browserspeicher.
- Beim Bestätigen einer Zuordnung bleiben die übrigen Vorschläge und die Scrollposition erhalten.

## [0.18.0] - 2026-11-26

### Neu

- Mit „Zurück“ und „Vorwärts“ erreichst du deine früheren Ansichten. „Zur Ausgangsansicht“ setzt die aktuelle Seite bewusst zurück.
- Mit „Schnellwechsel“ findest du Bereiche anhand von Begriffen wie „Karte“ oder „Sicherung“.
- Lokale Namenszuordnungen und Archivaktionen lassen sich unter „Personen“ rückgängig machen und wiederholen.

### Verbessert

- Fotos und Karte bekommen mehr Platz. Beschriftungen, Tastaturfokus und Statusmeldungen sind deutlicher sichtbar.
- Die Fotobuchvorschau erscheint in schmalen Fenstern weiter oben. Beim Aktualisieren bleibt die Seitenauswahl erreichbar.
- In den Einstellungen stehen Rückmeldungen bei der jeweiligen Aktion. Technische Speicherorte kannst du bei Bedarf aufklappen.

### Behoben

- Der erste Start führt direkt zur Bibliothek und zur freiwilligen Einführung.
- Beim Wechsel von Bilderfiltern lassen sich nur Fotos aus der aktuellen Auswahl bearbeiten.
- Beim Umblättern in „Dateinamen“ bleibt die gewählte Seite auch bei einer Aktualisierung erhalten.

## [0.17.1] - 2026-11-26

### Neu

- Unter „Daten und Wartung“ kannst du in früheren Sicherungen nachsehen und ein versehentlich wieder benanntes Gesicht erneut aussortieren.

### Verbessert

- Beim Wiederherstellen einer Sicherung siehst du vorab, welche Bibliothek du übernimmst. Den vorherigen Stand kannst du danach herunterladen.
- Vor dem Umbenennen siehst du die endgültigen Dateinamen und erkennst belegte Ziele.
- Fotobuchseiten lassen sich zusammen als ZIP speichern. Eigene Bildmaße kannst du auch in Millimetern eingeben.
- In der Karte kannst du deutsche Datumsangaben eingeben und erkennst leichter, welche Fotos einem Stopp anhand ihrer Aufnahmezeit zugeordnet wurden.

### Behoben

- Bei der Namenszuordnung bleibt die Auswahl auf die markierten Gesichter oder die geöffnete Gruppe begrenzt. Eindeutige Widersprüche bei aussortierten Gesichtern korrigiert die App beim Öffnen der Bibliothek.
- Die Hardwareanzeige erscheint einmal und schließt sich beim Wechsel in einen anderen Bereich.

## [0.17.0] - 2026-11-26

### Neu

- Unter „Bilder“ und „Karte“ kannst du Fotoalben anlegen, befüllen und als Filter verwenden.
- Die Karte bietet eine Offline-Satellitenansicht sowie eine Auswahl aus den Orten deiner Fotos.
- Reisevorschläge lassen sich nach Tagen und mit oder ohne An- und Rückreise ansehen und als Reisealbum speichern.
- Unter „Hilfe“ findest du eine kurze Einführung zu Bildern, Personen, Karte, Reisealben, Fotobuch und Aktivitäten.
- Fehlt ein Gesicht, kannst du es direkt im geöffneten Foto markieren und einer Person zuordnen. Auf Wunsch zeigt dir die App mögliche Gesichter als Vorschlag.

### Verbessert

- Im Standortverlauf lassen sich Zeitraum und Kartenausschnitt kombinieren und wiederkehrende Orte in der Stoppliste leichter finden.
- Mit „Stadt und Spaziergang“ zeigt die Karte auch kurze Ortswechsel und lässt sich bis ins Stadtviertel vergrößern.
- Fotobuchbilder lassen sich mit eigenen Farben, Bildmaßen und Druckauflösungen gestalten und in Schrift und Seitenaufteilung anpassen.
- Beim Gestalten einer Reise schlägt die App bei passenden Entfernungen und Zeiten mögliche Verkehrsmittel vor.
- Unter „Aktivitäten“ siehst du, wie weit das Einlesen von Fotostandorten und Aufnahmezeiten ist. Dort findest du auch den Stand der Ordnerprüfung und von Update-Downloads.
- Ob die Gesichtserkennung die Grafikkarte oder den Prozessor verwendet, siehst du oben in der Anwendung.
- Fotobuchentwürfe lassen sich im Album speichern und später weiter gestalten.
- Der Standortverlauf kann einzelne Fotos ohne Standort einem passenden Stopp zuordnen. Du erkennst sie am Hinweis zur Aufnahmezeit und kannst sie ausblenden.

### Behoben

- Beim Einlesen bleibt die Aufnahmezeit eines Scans offen, wenn nur der Zeitpunkt der Digitalisierung bekannt ist.

## [0.16.0] - 2026-11-26

### Neu

- Der Standortverlauf zeigt Stopps und Ortswechsel in zeitlicher Reihenfolge und nennt passende Orte in der Nähe.
- Die Fotokarte bietet eine Landschaftsansicht und einblendbare Ländernamen.
- Kartenauswahlen lassen sich als große Galerie öffnen oder zum Filtern in die Bilderbibliothek übernehmen.
- Kartenausschnitte und Standortverläufe lassen sich als PNG-Bilder fürs Fotobuch speichern. Format, Farben, Bildausschnitt und Beschriftungen sind einstellbar. Für Reiseetappen können Symbole für Verkehrsmittel ergänzt werden.

### Verbessert

- Der Import zeigt getrennt an, wie viele Bilder unlesbar oder nicht erreichbar waren.
- Bei zu langen Dateinamen kürzt die Vorschau die angehängte Namensliste und behält den ursprünglichen Namensteil bei.
- Ländergrenzen erleichtern die Orientierung auf der Fotokarte auch offline.

### Behoben

- Gesichtsrahmen erscheinen auch bei älteren Fotos weiter unten in großen Bibliotheken wieder zuverlässig.

## [0.15.0] - 2026-11-25

### Verbessert

- Die bisherige Windows-GPU-Ausgabe kann über das normale App-Update zum gemeinsamen Installer wechseln. Beim Update bleibt die Fotobibliothek erhalten.

### Behoben

- Windows-Netzwerkordner werden beim Einreihen im Hintergrund geprüft. Dadurch bleibt die App während der Ordnerprüfung bedienbar.
- Beim erneuten Import eines Windows-Netzwerkordners erkennt Face Manager unveränderte Fotos zuverlässig wieder.

## [0.14.2] - 2026-11-24

### Neu

- Auf der Projektseite findest du eine bebilderte Tour durch alle Hauptansichten und ein kurzes Bedienvideo.

## [0.14.1] - 2026-11-24

### Neu

- In den Einstellungen lässt sich die Größe des lokalen Vorschau-Speichers ändern oder auf „Ohne Grenze“ setzen.

### Verbessert

- Die Fotoliste bleibt bei langsamen Laufwerken reaktionsfähig. Face Manager erstellt Vorschauen beim Import und zeigt vorhandene Vorschauen auch bei getrennter Quelle an.
- Face Manager räumt ältere Foto- und Gesichtsvorschauen automatisch im Hintergrund auf, damit der lokale Zwischenspeicher begrenzt bleibt.
- Abgebrochene Importe lassen sich aus dem Verlauf wiederholen. Beim Sichern und Wiederherstellen erscheint die Rückmeldung direkt bei der Aktion.

### Behoben

- Fotokacheln öffnen die Galerie per Maus und Touch. „Personen zuordnen“ führt direkt zu den noch unbenannten Gesichtern.
- Eine kurzzeitig getrennte Fotoquelle bleibt als Speicherort in der Bibliothek erhalten.
- Unter Ubuntu lässt sich das App-Fenster schmaler machen. Bei Problemen mit der Ordnerauswahl kannst du den Pfad eingeben.

## [0.14.0] - 2026-11-24

### Neu

- Face Manager lässt sich auf Ubuntu 26.04 als Desktop-App installieren.

### Verbessert

- Ein Windows-Installer deckt Rechner mit und ohne Grafikkarte ab. Unter Windows und Ubuntu nutzt die App bevorzugt NVIDIA, danach eine geeignete Intel-Grafik und bei Bedarf den Prozessor.
- Wer bisher die Windows-GPU-Ausgabe nutzt, kann von der Release-Seite einmalig zum gemeinsamen Installer wechseln.

## [0.13.0] - 2026-11-24

### Neu

- Mehrere Bilderordner lassen sich in einem Schritt auswählen. Falls ein Ordner nicht hinzugefügt werden konnte, kannst du ihn einzeln oder zusammen mit weiteren ausstehenden Ordnern erneut versuchen.

### Verbessert

- Bilder und Personen sind auch auf schmalen Bildschirmen direkt erreichbar. Die Bibliothek zeigt beim Einstieg, wie Fotos gesammelt und Gesichter zugeordnet werden.
- Bei Personenvorschlägen kannst du Vergleichsfotos ansehen, einzelne Gesichter auswählen oder mehrere geprüfte Vorschläge gemeinsam bestätigen. Die Ansicht passt sich auch an schmale Fenster an.
- Vor dem Umbenennen kannst du prüfen, welche Dateien betroffen sind. Anschließend siehst du, welche Änderungen gelungen sind und welche Dateien übersprungen wurden.

### Behoben

- In der Bibliothek erscheinen auch Fotos ohne erkannte Gesichter. Die Originale bleiben an ihren Speicherorten.
- Dateinamen bleiben beim erneuten Prüfen korrekt. Ein ungeeigneter Personenname oder Trenner verschiebt keine Fotos in andere Ordner.
- Auf kleinen Bildschirmen bleibt das Foto sichtbar, auch wenn es viele Kopien an verschiedenen Orten gibt. Auf der Karte lässt sich die Ansicht auch über einer Markierung ziehen.
- Nach einem Import oder einer Bestätigung werden passende Vorschläge weiter vorbereitet. Eine veraltete Vorschlagskarte kann inzwischen hinzugekommene Gesichter nicht mit zuordnen.

## [0.12.3] - 2026-11-24

### Verbessert

- Das Bildraster lädt kleinere Vorschauen beim Scrollen. Das Original wird in der Vollbildansicht geöffnet.
- Die Dateinamenansicht findet Vorschläge auch in großen Bibliotheken schneller.

### Behoben

- Die Dateinamenansicht berücksichtigt den gewählten Ordner auch bei Fotos mit mehreren Speicherorten und findet ältere Vorschläge zuverlässig.
- Die Suche nach Personen findet auch Namen mit Umlauten und anderen Sonderzeichen.
- Änderungen an einer Datei während des Imports lassen sich erneut versuchen. Fehler bei der Erkennung werden angezeigt, und weitere Importe können nach einem Fehler weiterlaufen.
- Nach dem Wechsel der Bibliothek zeigt Face Manager die Gesichtsvorschauen der aktuellen Fotos.
- Dialoge behalten den Tastaturfokus, und die Einstellungen lassen sich nach einem Ladefehler erneut abrufen.
- Auf der Weltkarte lässt sich das Öffnen eines Fotos nach einem Ladefehler wiederholen.
- Bildraster, Dialoge und Importanzeige funktionieren auch mit der älteren Android-12-WebView.
- Der Windows-GPU-Installer enthält die benötigten Dateien für die Beschleunigung. Die Anzeige berücksichtigt, wenn die Erkennung auf den Prozessor zurückfällt.

## [0.12.2] - 2026-11-24

### Behoben

- Eine fehlgeschlagene Wiederherstellung schützt die bisherige Fotobibliothek und behält bei Bedarf eine Kopie zur Wiederherstellung.
- Wenn ein Fotolaufwerk vorübergehend fehlt, bleiben Bilder und Personenzuordnungen in der Bibliothek erhalten.
- Beim Zusammenführen identischer Fotos aus älteren Bibliotheken bleiben vorhandene Gesichtszuordnungen erhalten.
- Die Vollbildgalerie bleibt beim geöffneten Foto, wenn sich die Bibliothek im Hintergrund ändert. Die Fotokarte zeigt neue Änderungen auch bei geöffneter Ansicht an.
- Veraltete Links zu Gesichtsgruppen blockieren die Auswahl nicht mehr. Die Dateinamenliste springt nach dem Umbenennen auf eine gültige Seite, und das Änderungsprotokoll lässt sich nach einem Fehler erneut laden.
- Folgeaufgaben zur Gesichtergruppierung bleiben erhalten, wenn ein abgeschlossener Eintrag ausgeblendet wird.
- Der Windows-Start und fehlgeschlagene Update-Downloads lassen sich zuverlässig wiederholen. Auf Android lässt sich Face Manager nach Abbruch der Installation weiter bedienen.

## [0.12.1] - 2026-11-24

### Verbessert

- Die Fotokarte gruppiert Standorte passend zur Bildschirmgröße, damit die Markierungen auch auf kleinen Bildschirmen einzeln antippbar bleiben.
- Die Fotokarte lässt sich leichter per Tastatur bedienen. Der sichtbare Bereich kann direkt ausgewählt werden und die Fotoliste ist schneller erreichbar.

### Behoben

- Beim Wechsel von Kartenausschnitt oder Zeitraum passen die angezeigten Standorte und Fotos zum gewählten Filter. Auch an der Datumsgrenze öffnen Kartenmarkierungen die richtigen Fotos.
- Beim Nachladen verschieben neu hinzugekommene oder entfernte Fotos die nächste Seite nicht mehr.
- Vorhandene Fotos werden auch dann weiter für die Karte geprüft, wenn die Bibliothek gleichzeitig aktualisiert wird.
- Wenn sich eine Bilddatei nicht öffnen lässt, zeigt die Bildansicht eine Meldung an.
- Alte, länger nicht verwendete Fotovorschauen werden beim Start nach und nach aufgeräumt.
- Erfolgreiche Personenänderungen schließen den Dialog auch dann, wenn die Liste gerade nicht neu geladen werden kann. Lade- und Aktionsfehler bei Dateinamen erscheinen jeweils einmal.

## [0.12.0] - 2026-10-01

### Neu

- Face Manager ist jetzt auch als eigenständige Android-App verfügbar: Fotos und Gesichter direkt auf dem Handy verwalten, die Weltkarte nutzen und dieselben Ansichten und Werkzeuge wie am PC öffnen. Hinweise helfen beim Freigeben von Fotos, Benachrichtigungen und App-Updates.

## [0.11.0] - 2026-10-01

### Neu

- Die neue Weltkarte zeigt Fotos an ihren Aufnahmeorten und hilft, Bilder nach Regionen und Aufnahmezeitraum zu finden.

### Verbessert

- Auch in schmalen Fenstern bleiben die Navigation und die Bedienelemente aller Ansichten erreichbar.
- Dialoge und die Gesichtsauswahl lassen sich leichter mit der Tastatur bedienen; häufige Aktionen benötigen weniger Klicks.

### Behoben

- Bei Ladeproblemen zeigen Bilder und Ordner eine verständliche Fehlermeldung und lassen sich erneut laden, ohne die Auswahl zu verlieren.
- Fehlgeschlagene Änderungen an Personen oder Gruppen bleiben zur Korrektur geöffnet und zeigen den Grund an.
- Beim wiederholten Öffnen von Ansichten werden kürzlich geladene Inhalte seltener unnötig neu geladen.

## [0.10.2] - 2026-07-22

### Verbessert

- Die Restzeit großer Bilderimporte wird ruhiger und verlässlicher angezeigt und springt bei einzelnen schnellen oder langsamen Bildern nicht mehr ständig hin und her.

### Behoben

- Die Neuordnung sehr großer Bildbestände bricht bei vielen noch nicht zugeordneten Gesichtern nicht mehr vorzeitig ab.
- Sehr lange Windows-Pfade und leicht unvollständige Bilddateien werden beim Import zuverlässiger verarbeitet; Dateien, die tatsächlich keine Bilder sind, werden sicher übersprungen.

## [0.10.1] - 2026-07-22

### Behoben

- Nach einem Update zeigen Desktop und Startmenü zuverlässig das aktuelle einheitliche Anwendungssymbol statt einer alten zwischengespeicherten Version.

## [0.10.0] - 2026-07-22

### Neu

- Nicht mehr vorhandene Bilddateien werden im Leerlauf bereinigt; zusätzlich lässt sich die Prüfung unter „Daten und Wartung“ jederzeit manuell starten.

### Verbessert

- Große Bilderordner werden schneller importiert; bereits bekannte Dateien werden zügiger übersprungen und Vorschaubilder bremsen den Import nicht mehr aus.

### Behoben

- Die Ordnerfilterung berücksichtigt unter Windows wieder zuverlässig alle Unterordner, auch bei Leerzeichen und Sonderzeichen im Pfad.
- Liefert ein Bilderfilter keine Treffer, bleibt die Bibliothek mit einer Möglichkeit zum Zurücksetzen sichtbar, statt fälschlich zum ersten Import aufzufordern.
- Bilddateien lassen sich aus Face Manager zuverlässig im Windows-Explorer öffnen und markieren, auch bei Netzwerkpfaden, Leerzeichen und Sonderzeichen.

## [0.9.1] - 2026-07-22

### Verbessert

- Die Steuerung laufender Aktivitäten ist mit kompakten, klar erkennbaren Symbolen übersichtlicher und platzsparender.
- Die geschätzte Restzeit großer Importe passt sich stabiler an und wird durch einzelne langsame Bilder oder Pausen weniger verzerrt.
- Beim Hinzufügen von Bilderordnern zeigt die installierte Anwendung nur noch die passende Windows-Ordnerauswahl; die manuelle Pfadeingabe bleibt gezielt der Entwicklungsumgebung vorbehalten.

## [0.9.0] - 2026-07-22

### Neu

- Laufende Importe, Neuordnungen und Vorschauarbeiten lassen sich pausieren, fortsetzen oder abbrechen; beendete Aufgaben können einzeln oder vollständig aus der Historie gelöscht werden.

### Behoben

- Während laufender Importe bleiben alle Ansichten reaktionsfähig; neue Inhalte werden ruhig gebündelt und unterbrechen weder Scrollposition noch Auswahl.

## [0.8.0] - 2026-07-22

### Neu

- Bilder und Gesichtsgruppen aktualisieren sich während laufender Importe und Neu-Gruppierungen automatisch, ohne die aktuelle Arbeitsposition zu verändern.
- In der Bilderansicht lässt sich die Größe der Bilder im Raster jetzt zwischen sehr klein, klein, mittel und groß wählen; die Auswahl bleibt für den nächsten Start erhalten.

### Verbessert

- Zuordnungen lassen sich während eines Bildimports sicher weiterbearbeiten; manuelle Änderungen behalten Vorrang und neue Gesichter werden zuverlässig einsortiert.
- Filter, Sortierung und Darstellungsoptionen sind in den Bilder- und Dateiansichten übersichtlicher angeordnet und bleiben auch auf schmalen Fenstern gut bedienbar.

### Behoben

- Der Sprung von einem Bild zu einer Gesichtsgruppe zeigt jetzt bereits beim ersten Versuch zuverlässig die ausgewählte Gruppe und ihre Gesichter.

## [0.7.1] - 2026-07-22

### Verbessert

- Face Manager hat ein neues, klareres App-Icon, das im Programmfenster, im Browser-Tab und in der Seitenleiste einheitlich erscheint.

## [0.7.0] - 2026-07-22

### Verbessert

- Nach einem Update zeigt Face Manager jetzt die Neuerungen aller übersprungenen Versionen an und nicht mehr nur der neuesten. Das vollständige Änderungsprotokoll lässt sich jederzeit über die Versionsnummer öffnen.
- Während laufender Importe reagiert die Oberfläche flüssiger, und Gesichts-Vorschauen stehen nach Importen und Neu-Gruppierungen schneller bereit.

### Behoben

- Ein von Hand gestartetes Neu-Ordnen der Gesichtsgruppen wird jetzt auch während eines laufenden Bildimports zuverlässig übernommen und beginnt automatisch, sobald der Import abgeschlossen ist. Face Manager zeigt dabei an, dass die Aufgabe eingeplant ist.

## [0.6.1] - 2026-07-20

### Behoben

- Windows-Installationsdateien werden für neue Versionen wieder vollständig zum Download bereitgestellt.

## [0.6.0] - 2026-07-20

### Neu

- Eine neue Prüfansicht bündelt unsichere Gesichter, mögliche Fehl-Erkennungen und Vorschläge für bereits bekannte Personen an einem Ort.
- Bilder und Umbenennungen lassen sich jetzt flexibel nach mehreren Personen, Ordnern und Sortierungen filtern.
- Die Oberfläche unterstützt helle, dunkle und automatisch vom Betriebssystem übernommene Darstellung.
- Datenbank-Sicherungen können direkt in den Einstellungen exportiert und wieder eingespielt werden.
- Nach einem Update zeigt Face Manager die wichtigsten Neuerungen beim ersten Start an; über die Versionsnummer bleiben sie später erreichbar.
- Face Manager prüft stündlich auf neue GitHub-Versionen und kann den passenden Windows-Installer nach einer Sicherheitsprüfung herunterladen und auf ausdrücklichen Wunsch starten.

### Verbessert

- In der Vollbildansicht lässt sich direkt durch alle Gesichter der geöffneten Gruppe navigieren; dabei werden die zugehörige Person oder Kategorie, die konkrete Gesichtsgruppe und ausschließlich der Rahmen des aktuellen Crops angezeigt, ohne dort versehentlich ganze Bilder entfernen zu können.
- Dateipfade lassen sich in Bild-, Vollbild- und Umbenennungsansichten eindeutig kopieren oder im Explorer beziehungsweise Dateimanager öffnen; bei mehreren Speicherorten bleibt jeder Pfad separat auswählbar.
- Navigation, Seitenüberschriften, Einstellungen und Dialoge sind einheitlich benannt und leicht verständlich formuliert. Einheitliche Boxen, Hervorhebungen und Schatten machen Inhalte und Handlungsebenen schneller erfassbar.
- Seiten und Einstellungsbereiche besitzen einheitliche, aktualisierungssichere Adressen. Dadurch bleiben die aktuelle Ansicht sowie Zurück- und Vorwärtsnavigation im Browser und in der installierten Anwendung zuverlässig erhalten.
- Die Gesichtserkennung gruppiert vorsichtiger, berücksichtigt bestätigte Personen und kann ihre Empfindlichkeit anhand vorhandener Zuordnungen abstimmen.
- Die Kopfleiste ist platzsparend nach Bildimport, Aktivitäten und Darstellung gegliedert; Versionsinformationen und verfügbare Updates sind dezent in den Markenbereich der Sidebar integriert. Einheitliche Größen und Darstellungen sorgen für ein ruhigeres Gesamtbild. Hintergrundaufgaben bleiben dezent sichtbar, ihre verständlichen Einzelheiten und kürzlich abgeschlossene Arbeiten sind ohne Klick per Maus erreichbar. Parallele Bildimporte werden in der gemeinsamen Zeitprognose korrekt berücksichtigt.
- Die Dateinamenseite konzentriert sich auf Auswahl und Umbenennung und führt bei Bedarf direkt zum Benennungsschema. Dessen Regeln für den Personen-Anhang und mehrere erkannte Personen sind klar getrennt und werden gemeinsam in einer verständlichen Vorschau gezeigt.
- Gesichts-Vorschaubilder werden im Hintergrund vorbereitet, wodurch Prüfansichten und die Navigation in großen Bibliotheken schneller reagieren.
- Die Windows-Installer enthalten konsistente Versions- und Projektangaben sowie überprüfbare Prüfsummen und Herkunftsnachweise.

### Behoben

- In „Personen korrigieren“ ist die Bearbeitung des Personennamens sofort erreichbar und nicht mehr vom vorherigen Öffnen der Gruppen-Umbenennung abhängig.
- Zuordnungen und Cluster bleiben auch bei parallelen Importen, späteren Korrekturen und automatischen Neu-Gruppierungen konsistent.
- Doppelte, verschobene oder ersetzte Bilddateien sowie ältere Datenbankstände werden zuverlässiger erkannt und repariert.
- Hintergrundarbeiten geben manuellen Änderungen Vorrang und blockieren die Oberfläche nicht länger als nötig.
