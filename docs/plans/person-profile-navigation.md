# Navigation im Personenbereich

Der Plan ergänzt das [Review der Personenansichten](../reviews/people-workspace.md) um die Navigation innerhalb eines einzelnen Profils.

## Leitfaden

1. Die Personenübersicht dient dem Finden und Wechseln von Personen. Die Detailansicht zeigt die ausgewählte Person und ihre Inhalte. Die Hauptnavigation, die übergeordnete Übersicht und der chronologische Verlauf erfüllen jeweils eine eigene Aufgabe. [Microsoft Listen- und Detailansichten](https://learn.microsoft.com/windows/apps/develop/ui/controls/list-details) · [Microsoft Navigationsverlauf](https://learn.microsoft.com/windows/apps/develop/ui/navigation/navigation-history-and-backwards-navigation)
2. Wiederkehrende Bereiche behalten Namen, Reihenfolge und Position. Links sind direkt adressierbar. Der sichtbare und programmatisch ausgezeichnete aktuelle Bereich gibt Orientierung. [WAI Breadcrumb Pattern](https://www.w3.org/WAI/ARIA/apg/patterns/breadcrumb/)
3. Fotos erhalten den meisten Platz. Korrektur und Prüfung sind eigene Arbeitsbereiche. Seltenere Aktionen wie Umbenennen und Zusammenführen bleiben an der betroffenen Person. Immich hält den Listenstand vor. PhotoPrism und digiKam machen die Bearbeitung offener Gesichter getrennt von benannten Personen auffindbar. [Immich Personenliste](<https://github.com/immich-app/immich/blob/main/web/src/routes/(user)/people/%2Bpage.svelte>) · [PhotoPrism Personen](https://github.com/photoprism/photoprism/blob/develop/frontend/src/page/people.vue) · [digiKam Personenansicht](https://docs.digikam.org/en/left_sidebar/people_view.html)
4. Die Oberfläche bleibt bei 320 CSS-Pixeln bedienbar. Links und Schaltflächen behalten sichtbaren Tastaturfokus. Beim Zurückgehen wird der zuvor verwendete Einstieg wieder erreichbar. [WCAG Reflow](https://www.w3.org/WAI/WCAG22/Understanding/reflow.html) · [WCAG Focus Not Obscured](https://www.w3.org/WAI/WCAG22/Understanding/focus-not-obscured-minimum.html)

## Befund am bestehenden Profil

Im Profil konkurrierten die allgemeine Gesichtsprüfung, zwei personenbezogene Arbeitsbereiche und die Verwaltung mit den Fotos. Bei 1240 × 800 begann das erste Foto bei y=406, bei 390 × 844 bei y=530 und bei 320 × 568 bei y=635. Gemessen wurde in Chromium mit der Testbibliothek. In der Korrektur stand der Rückweg oben, in der Zuordnungsprüfung erst unter den Prüfinhalten.

## Umsetzungsplan

1. Die drei bestehenden Profilrouten erhalten eine gemeinsame Navigation am oberen Rand, mit „Alle Personen“ als Link zur Übersicht und den Bereichen „Fotos“, „Prüfhinweise“ und „Gesichter korrigieren“. Die Links verwenden die vorhandenen Routen inklusive Browser-Verlauf. Der aktuelle Bereich ist sichtbar und mit `aria-current="page"` ausgezeichnet. Die Navigation bleibt bei Unterrouten der Prüfung und Korrektur sichtbar. Ein Einstieg aus der Bilderansicht behält seinen Rückweg zum Foto.
2. Im Fotoprofil werden die globalen Prüfaktionen und die doppelten Einstiege entfernt. Name, Portrait und Fotoanzahl bleiben direkt bei den Fotos. „Person verwalten“ bleibt als kompakte Aktion im Profil. In der Prüfung und Korrektur entfallen die doppelten „Zur Person“-Schaltflächen. Berechtigte kontextbezogene Wege, etwa aus einem Prüffall zum Profil einer anderen Person, bleiben erreichbar. Die jeweilige Ansicht identifiziert die Person im Inhalt.
3. „Alle Personen“ öffnet die Übersicht im aktuellen Arbeitsbereich mit übernommenem Filter. „Personen“ in der Hauptnavigation öffnet die ungefilterte Übersicht. Der Verlauf stellt vorherige Ansicht, Scrollposition und Fokus wieder her. Bereits gespeicherte Links, direkte Einstiege und Browser-Vor-/Zurück bleiben verwendbar. Die vorhandenen Abfragen für die Fotos und die Personenliste bleiben bedarfsgesteuert. Ein dauerhafter Listenbereich würde mit der Anwendungsseitenleiste und den Prüfinhalten um Platz konkurrieren. Die gemeinsame Navigation nimmt auch bei schmalen Fenstern wenig Raum ein.
4. Prüfen mit bestehender Testbibliothek und UI-Flows. Abzudecken sind alle drei Ziele, Unterrouten und direkter Einstieg, Tastatur und Verlauf, Foto-Galerie und Personenverwaltung, Filter und globaler Prüfungseinstieg, 320 CSS-Pixel ohne horizontales Scrollen sowie sichtbare Profilfotos bei 320 × 568. README und Hilfe auf die tatsächlichen Beschriftungen abgleichen.

## Unabhängiges Review

Das Review vor der Umsetzung hat den Entwurf anhand der vorhandenen Routen, der Verlaufslogik und der Fokusführung geprüft. Daraus folgen drei zusätzliche Abnahmepunkte.

- Der Geltungsbereich der Navigation folgt der Personen-ID und der aktuellen Profilroute. Globale Prüfungen und Prüfungen zu einzelnen Gesichtern behalten ihre eigene Navigation. Normale Klicks nutzen den vorhandenen Verlauf. Kopierbare Links und modifizierte Klicks bleiben möglich.
- Ein aktivierter Bereichslink beginnt oben. Vor und Zurück übernehmen gespeicherten Fokus und Scrollstand, auch wenn die neue Ansicht beim Laden ihre Überschrift fokussiert. Die vorhandenen Unterrouten halten Prüffälle und Korrekturgruppen direkt adressierbar.
- „Alle Personen“ bleibt bei Ladefehlern und gelöschten Profilen sichtbar. Bei 320 × 568 wird die erste Fotokachel auf tatsächliche Erreichbarkeit geprüft.

## Ergebnis im Testfenster

Mit derselben Chromium-Testbibliothek begann das erste Foto nach der Änderung bei 1240 × 800 auf y=247, bei 390 × 844 auf y=372 und bei 320 × 568 auf y=432. Bei 320 × 568 waren 136 Pixel der ersten Fotokachel direkt sichtbar. Die README zeigt das Profil und seine Navigation im breiten und im schmalen Fenster mit den dokumentierten Beispielporträts. Der Browsertest öffnet aus einer gefilterten Bilderansicht die Prüfung, wechselt über das Personenprofil in die Prüfhinweise und kehrt zum ursprünglichen Foto mit demselben Suchfilter zurück.
