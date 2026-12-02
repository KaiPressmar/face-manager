# Reisekarte für ein Fotobuch

## Nutzung und Referenzen

Nach dem Urlaub möchte ich aus mehreren Jahren Fotos zuerst meine Reise finden, ihre Tage prüfen und ein Album für die spätere Bearbeitung speichern. Im Buch soll die Karte zum Seitenformat und zur Farbgestaltung passen. Einzelne Aufenthalte sollen etwa „Unser Ferienhaus“ heißen. Ein irrtümlich zugeordneter Ort oder eine private Adresse soll im Buch fehlen oder an der gewünschten Stelle erscheinen.

CEWE beschreibt Formatwahl vor der Gestaltung und das Platzieren von Bildern in der Fotobuchsoftware. Das XL-Format hat etwa 30 × 30 cm, andere Formate hängen vom Produkt ab. Der Müller Fotoservice bietet Fotobücher von CEWE an. Die Bildgröße richtet sich daher nach der tatsächlich belegten Fläche im Buch. Die Vorschau der Fotobuchsoftware bleibt für Beschnitt und Falz entscheidend. [CEWE Fotobuch-Leitfaden](https://www.cewe.de/inspiration/cewe-fotobuch-leitfaden-fuer-einsteiger-mobil-gestalten.html), [CEWE XL](https://www.cewe.de/cewe-fotobuch/xl.html), [CEWE Bildplatzierung](https://www.cewe.de/inspiration/cewe-fotobuch-fotos-genau-platzieren-und-anpassen.html), [Müller Fotoservice](https://foto.mueller.de/)

## Umsetzungsvorschlag

1. **Reise finden und prüfen.** Vorhandene Vorschläge, Datumsfilter, Tage und An-/Rückreise erhalten. Trefferauswahl mit Sortierung und Zeitraum für große Bestände leichter eingrenzen. Nach dem Speichern zum Reisealbum und seiner Fotobuchgestaltung weiterführen.
2. **Druck und Gestaltung.** Buchnahe Formate 28 × 21 cm und 21 × 28 cm ergänzen. Eigene Maße für andere Buchseiten oder Bildfelder beibehalten. Druckgröße, Auflösung und Pixelzahl gemeinsam anzeigen und den maßgeblichen Beschnitt in der Fotobuchsoftware erklären. Einen ruhigen, druckorientierten Farbstil ergänzen und für Standortkarte und Verlauf denselben Exportweg verwenden.
3. **Stopps für den Druck bearbeiten.** Ortsname, Kartenposition und Sichtbarkeit pro Stopp. Suche in der Stoppliste, erkennbare automatische Ortsangabe, explizite Übernahme begrenzter Koordinaten und Rückkehr zur ermittelten Position. Die Korrekturen gehören zum Buchentwurf. Sie ändern weder Fotos noch GPS noch Reiseerkennung. Stoppmarker, Kartenausschnitt, Liste und existierende Routenabschnitte nutzen dieselbe bearbeitete Geometrie. Ausgeblendete Stopps verlieren ihre angrenzenden Abschnitte. Fehlende Abschnitte werden nicht ergänzt. Der letzte sichtbare Stopp bleibt nötig.
4. **Dauerhaft und überprüfbar.** Vorhandenes Entwurfsformat optional erweitern. Zuordnung über vorhandene Fotoanker. Bei fehlender oder mehrdeutiger Zuordnung verbleibt die Korrektur im Entwurf und kann gezielt entfernt oder neu zugeordnet werden. PNG-Abmessungen, DPI-Metadaten, Vorschau, Wiederöffnen, Rücksetzen, mehrjährige Daten und kompakte Bedienung prüfen. Kein echter Druckauftrag.


## Unabhängige Prüfung und Entscheidungen

Die Prüfung hat den Vorschlag mit Anforderungen an die Datenintegrität freigegeben. Korrekturen werden gegen die ursprünglichen Stopps aufgelöst. Nummern und der als Seitentext angebotene Reisezeitraum beziehen sich auf die ursprüngliche Reise. Der Zeitraum kann ausgeblendet werden. Eine mehrdeutige ausgeblendete Position sperrt den Export bis zur Wiederzuordnung oder Entfernung der Korrektur. Ein fester Ausschnitt kann einen korrekt verschobenen Punkt außerhalb des Bilds lassen. Die Vorschau zeigt deshalb die Anzahl sichtbarer Stopps. Koordinaten lassen sich direkt oder über einen Offline-Ortsvorschlag übernehmen.

Die Druckwerte beschreiben die exportierte Bilddatei. Buchfalz und produktspezifischer Beschnitt werden im Fotobuchprogramm kontrolliert. Für abweichende Buchformate oder kleinere Bildfelder stehen eigene Maße zur Verfügung.

## Prüfdaten

`UI_SMOKE_JOURNEY_ONLY=1 UI_SMOKE_LARGE_JOURNEY=1 ./scripts/check-ui.sh` verwendet 2.920 Fotos einschließlich 2.835 Reiseaufnahmen aus 81 vorbereiteten Reisen über mehrere Jahre. Der Ablauf prüft die Suche, Jahreswahl, Sortierung, An- und Rückreise, das Reisealbum, bearbeitete und ausgeblendete Stopps, erneutes Öffnen und PNG-Druckparameter.

## Weitere Möglichkeiten

Für ein ganzes Panorama-Doppelseitenbild wären frei konfigurierbare Falz- und Sicherheitszonen hilfreich. Ein detaillierter Stadtausschnitt könnte von einer optionalen Straßenebene profitieren. Dafür müssten Datenquelle, Lizenz und Verfügbarkeit im Offline-Export geklärt sein. Der aktuelle Entwurf setzt auf die vorhandene Offline-Karte und die Ausgabe als einsetzbares Bild. Anbieter- und buchproduktspezifische Bestellabläufe gehören nicht zur Anwendung.

## Abnahmeergebnis

Die lokale Prüfung und der vollständige Chromium-Lauf waren erfolgreich, ebenso der Reiseablauf mit 2.920 Fotos. Der Test hat den korrigierten Entwurf erneut geöffnet, im SVG zwei verbleibende Routenabschnitte geprüft und aus dem heruntergeladenen PNG 3.307 × 2.480 Pixel sowie den Dichtewert für 300 dpi gelesen. Die kompakten und mehrdeutigen Fälle wurden zusätzlich mit einer kontrolliert veränderten Stoppliste geprüft.
