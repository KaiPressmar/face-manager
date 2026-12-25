# Face Manager

Face Manager ordnet deine Fotos auf deinem PC oder Laptop mit Windows oder Ubuntu. Du kannst Gesichtern Namen geben, Aufnahmeorte auf der Fotokarte finden und Reisen als Album oder Fotobuchbild festhalten.

[Download](#download-und-installation) · [Erste Schritte](#erste-schritte) · [Bebilderte Tour](#bebilderte-tour) · [Datenschutz](#daten-und-datenschutz) · [Lizenz](#lizenz) · [Quellcode](#aus-dem-quellcode-starten)

![Face Manager mit den Fotos des Albums Nationalparks im Westen auf der Karte, dem Rückweg zum Album und der Auswahl einzelner Fotos](docs/screenshots/photo-map.webp)

<a id="download-and-install"></a>

## Download und Installation

Wähle unter **Assets** das Paket für dein System. Zu den Installationspaketen gibt es SHA-256-Prüfsummen. [Aktuelle Version herunterladen](https://github.com/KaiPressmar/face-manager/releases/latest)

| System                 | Paket                                       | Installation                                    |
| ---------------------- | ------------------------------------------- | ----------------------------------------------- |
| Windows 11 x64         | `FaceManager-Setup-X.Y.Z.exe`               | Öffne den Installer.                            |
| Ubuntu 22.04 LTS amd64 | `face-manager_X.Y.Z_ubuntu-22.04_amd64.deb` | Installiere die heruntergeladene Datei mit APT. |
| Ubuntu 24.04 LTS amd64 | `face-manager_X.Y.Z_ubuntu-24.04_amd64.deb` | Installiere die heruntergeladene Datei mit APT. |
| Ubuntu 26.04 LTS amd64 | `face-manager_X.Y.Z_amd64.deb`              | Installiere die heruntergeladene Datei mit APT. |

Führe unter Ubuntu im Download-Ordner `sudo apt install` mit dem Dateinamen des passenden Pakets aus. Für ein manuelles Update schließt du zuerst Face Manager und verwendest denselben Befehl mit der neuen Datei. Nach einem Upgrade von Ubuntu installierst du das Paket für die neue Ubuntu-Version.

Ubuntu App Center zeigt beim Öffnen einer lokalen `.deb`-Datei den Paketnamen `face-manager`, die Kurzbeschreibung und ein allgemeines Paketsymbol. Nach der Installation erscheint Face Manager mit seinem eigenen Symbol im Anwendungsmenü. [Quellcode der lokalen Paketansicht](https://github.com/ubuntu/app-center/blob/203f985b128142350011a1a389b0087c257919d8/packages/app_center/lib/apps/app_title_bar.dart#L53-L64)

```bash
# Beispiel für Ubuntu 22.04. Ersetze X.Y.Z durch die heruntergeladene Version.
sudo apt install ./face-manager_X.Y.Z_ubuntu-22.04_amd64.deb
```

Öffne Face Manager im Anwendungsmenü. Fehlen Modelle, erscheint in **Bilder** einmal der Dialog **Modelle einrichten**. Das gilt nach dem Update auch für vorhandene Bibliotheken. Du kannst den Schritt überspringen und später unter **Einstellungen → Modelle und Suche** nachholen. Das Programm lässt sich auch ohne Internet installieren.

Mit **Suchmodelle laden und aktivieren** lädst du nur die fehlenden Modelle für Bildähnlichkeit und Inhaltssuche. Face Manager aktiviert beide Suchen und setzt pausierte Analysen fort. Die Suchindizes entstehen lokal im Hintergrund. Unter **Aktivitäten → Fotoindizes** siehst du, wie viele Fotos bereits durchsuchbar sind. Wenn du nur eine Suche möchtest, wähle **Suchmodelle einzeln einrichten** und aktiviere die gewünschte Suche nach dem Download.

Für den Import neuer Fotos mit Gesichtsanalyse brauchst du ein eingerichtetes Gesichtsmodell. Face Manager lädt `buffalo_l` nicht herunter. Wenn du bereits ein Modellpaket und die erforderlichen Nutzungsrechte hast, kannst du das ZIP im Dialog prüfen und installieren. Vorhandene Bibliotheken und Zuordnungen bleiben auch ohne neues Modell einsehbar.

Fotos kannst du auch ohne Gesichtsmodell importieren. Sie sind unter **Aktivitäten → Fotos ansehen** erreichbar und bleiben als **Gesichtsanalyse ausstehend** gekennzeichnet. Nach der Einrichtung des Modells wählst du beim Import **Gesichter analysieren**. Auch nach einem Neustart wird nur die noch ausstehende Analyse dieses Imports nachgeholt.

Für das Nachholen braucht Face Manager einen registrierten Speicherort des unveränderten Fotos im verknüpften Bilderordner. Wenn der Ordner umgezogen ist, verknüpfe seinen neuen Speicherort vor dem Fortsetzen. Kopien außerhalb dieses Ordners werden nicht automatisch verwendet; solche Fotos bleiben ausstehend.

![Modelle einrichten mit Gesichtserkennung, ähnlichen Fotos und Inhaltssuche](docs/screenshots/model-setup.webp)

[Modelleinrichtung im schmalen Fenster](docs/screenshots/model-setup-compact.webp) · [Modelle und Suche in den Einstellungen](docs/screenshots/settings-models.webp)

Unter **Einstellungen → Updates → Jetzt nach Updates suchen** kannst du prüfen, ob eine neue Version verfügbar ist. Wähle **Update herunterladen** und anschließend **Update installieren**. Face Manager prüft vor der Installation die digitale Signatur des Updates. Unter Ubuntu schließt sich Face Manager und du bestätigst die Installation im Terminal. Falls dein System den Start der Installation aus der App nicht unterstützt, erreichst du das Paket über **GitHub öffnen**.

Beim manuellen Update unter Windows wähle **Keep current data and update the application (recommended)**, falls der Installer nachfragt. Windows SmartScreen kann beim unsignierten Installer einen Hinweis anzeigen. [Versionshinweise](CHANGELOG.md)

<a id="first-import"></a>

## Erste Schritte

1. Öffne **Bilder hinzufügen** über das Plus in der Kopfleiste und wähle einen oder mehrere Bilderordner und starte mit **Ordner importieren**. Unter **Aktivitäten** siehst du den Fortschritt.
2. Öffne **Personen → Ohne Namen**, öffne eine Gruppe und markiere die passenden Gesichter. Unter **Vorschläge** kannst du mögliche Zuordnungen prüfen.
3. In **Bilder** findest du Fotos über das Suchfeld **Fotos suchen**. Die Suche aktualisiert sich beim Tippen. Mit der Lupe oder Enter kannst du sie sofort anwenden. Kombiniere die Suche mit Personen, Ordnern, Alben oder deinen **Favoriten**. Unter **Karte** findest du Fotos mit gespeicherten Aufnahmeorten.

Unter **Hilfe → Rundtour starten** zeigt dir Face Manager die wichtigsten Bereiche in sieben Schritten und markiert die passenden Schaltflächen. Face Manager merkt sich, wo du warst. Eine unterbrochene Tour setzt du mit **Einführung fortsetzen** fort. Über **Tipps anzeigen** bekommst du Hinweise zur aktuellen Ansicht oder zu einem Thema deiner Wahl.

Mit **Seitenleiste verkleinern** links neben den Pfeilen blendest du die Beschriftungen aus. **Seitenleiste erweitern** zeigt sie wieder an. Die Hauptnavigation öffnet die Standardansicht des gewählten Bereichs. Wähle den aktuellen Bereich erneut, um Details und Filter der Ansicht zurückzusetzen. Die Pfeile **Zurück** und **Vorwärts** in der Kopfleiste führen zu früheren Ansichten mit ihren jeweiligen Filtern und Auswahlen. In schmalen Fenstern findest du **Alben**, **Dateinamen** und **Einstellungen** unter **Mehr**.

[Hauptnavigation mit geöffnetem Mehr-Menü im schmalen Fenster](docs/screenshots/navigation-compact.webp)

**Alt+K** öffnet **Hilfe → Tastenkürzel**. Mit **Alt+A** öffnest und schließt du die Aktivitäten, mit **Alt+B** änderst du die Breite der Seitenleiste. **Strg+Umschalt+F** öffnet die Filter in Bilder, Karte und Dateinamen. In Suchfeldern leert **Esc** zuerst die Eingabe.

**Strg+O** öffnet die Importauswahl. **Strg+F** springt zum sichtbaren Suchfeld des aktuellen Bereichs. In der Desktop-App kannst du Bilderordner auch aus dem Dateimanager in die Importauswahl ziehen. Prüfe die Liste und starte den Import, wenn die richtigen Ordner ausgewählt sind.

<a id="app-tour"></a>

## Bebilderte Tour

Die meisten Screenshots zeigen Face Manager im Modus **Dunkel**. Die Landschaftsaufnahmen stammen vom U.S. National Park Service. [Bildnachweise zu den Nationalparkfotos](docs/screenshots/photo-credits.md)

Die Porträts und Reisefotos im älteren Bedienvideo wurden mit OpenAI erzeugt. [Älteres Bedienvideo mit englischen Texteinblendungen (ohne Ton)](docs/screenshots/face-manager-demo.mp4?raw=true)

<details>
<summary>Bilder, Galerie und Import</summary>

Wähle unter **Bilder hinzufügen** mehrere Ordner auf einmal aus und starte mit **Ordner importieren**. Bei mehreren Ordnern steht die Anzahl im Button. Während des Imports kannst du bereits hinzugefügte Fotos öffnen und vorhandene Gesichter prüfen. In **Bilder** kannst du nach Dateinamen und Ordnerpfaden suchen. Unter **Filter** grenzt du die Auswahl nach Personen, Ordnern und Aufnahmezeitraum ein. Wenn du mehrere Personen auswählst, müssen alle auf demselben Foto vorkommen.

Unter **Filter → Zeitraum** wählst du **Tag**, **Von–bis** oder **Monat**. Für einen Ausflug reicht **Aufgenommen am → Tag anzeigen**. Bei einem Urlaub kannst du die erste und letzte Aufnahme mit **Zeitraum anwenden** einschließen. Für einen ganzen Monat genügt **Aufnahmemonat → Monat anzeigen**.

Face Manager importiert JPEG (JPG, JPEG, JFIF), PNG, WebP, AVIF, GIF, TIFF (TIF, TIFF) und BMP sowie Videos in MP4, MOV, M4V und WebM. GIFs kannst du in der Galerie abspielen. Für die Gesichtserkennung in animierten Bildern und für mehrseitige TIFF-Dateien verwendet Face Manager das erste Bild. Neu unterstützte Dateien, die bei einem früheren Import übersprungen wurden, findest du über **Bilder → Ordner verwalten → Jetzt prüfen**. Mit **Neue Fotos importieren** fügst du sie hinzu.

[Sucharten im Überblick](docs/screenshots/photo-search-modes.webp) · [Tagesfilter](docs/screenshots/photo-filters.webp) · [Filter im schmalen Fenster](docs/screenshots/photo-filters-compact.webp)

Die **Zeitleiste** springt dagegen zu einem Monat des Dateidatums, nach dem die Liste sortiert ist. Das Aufnahmedatum der Kamera kann abweichen. Über die Verlaufspfeile kehrst du zu deiner Fotoauswahl und Scrollposition zurück. In der Ubuntu-Desktop-App kannst du dafür auch die seitlichen Maustasten nutzen. Öffne ein Foto für die Vollbildgalerie. Ist eine Vorschau verfügbar, siehst du sie schon während das Original lädt. Unter **Bilddetails** findest du die Speicherorte und Dateiaktionen neben dem Foto oder bei wenig Platz darunter. In einem breiten Fenster kannst du die Breite der Bilddetails einstellen und festlegen, ob sie beim Öffnen eines Fotos angezeigt werden. Unter **Ansicht** änderst du die Sortierung und die Bildgröße im Raster.

**Ansicht → Gruppierung nach Dateidatum** unterteilt das Raster auf Wunsch nach **Jahr**, **Monat** oder **Tag**. Fotos ohne Dateidatum stehen unter **Ohne Datum**. Bei **Ordner A–Z** oder **Ordner Z–A** kannst du stattdessen unter **Gruppierung** den **Ordner** als Überschrift einblenden. Face Manager merkt sich beide Einstellungen getrennt. Mit **Keine Gruppierung** kehrst du zum durchgehenden Raster zurück.

Das **Gesichtssymbol** schaltet Markierungen in der Fotoübersicht, den Galerien und beim manuellen Markieren gemeinsam ein oder aus. Am Pfeil wählst du alle oder nur zugeordnete Gesichter. Über **Ansicht → Gesichtsmarkierungen** wählst du, welche Gesichtsrahmen in den Fotos erscheinen. Face Manager merkt sich die Auswahl. Viele unbenannte Gesichter auf einem Foto fasst ein einziger Hinweis wie „12 Gesichter“ zusammen. Er öffnet das Foto in der Galerie.

Wähle ein Gesicht oder sein Porträt in den **Bilddetails**, um nur dieses Gesicht zuzuweisen oder als unbekannt zu markieren. Über **Gesichtsgruppe öffnen** bearbeitest du die Gruppe. Aus dem Raster öffnet sich die Bearbeitung im gewählten Farbschema. In der Vollbildgalerie bleibt auch die Bearbeitung dunkel.

[Gesicht in der Galerie bearbeiten](docs/screenshots/face-assignment.webp) · [Gesicht im hellen Raster bearbeiten](docs/screenshots/face-assignment-light.webp)

![Ansicht mit Sortierung, Gruppierung, Bildgröße und Gesichtsmarkierungen](docs/screenshots/photo-view.webp)

Markiere zwei Fotos und wähle **Fotos vergleichen**. Bei einem Profilvergleich führt **Originalfotos vergleichen** direkt zu den beiden Bildern. Im Vergleich kannst du beide Originale einzeln zoomen oder **Zoom und Ausschnitt koppeln**. Im schmalen Fenster wechselst du zwischen **A** und **B**, ohne dass die Bilder nebeneinander Platz finden müssen. Das Rechtsklickmenü am Foto enthält die Aktionen für die aktuelle Auswahl. Unter **Gespeicherte Filter** kannst du wiederkehrende Foto- und Prüfsuchen benennen und erneut aufrufen.

Ist ein Original nicht erreichbar, lädt der Vergleich für dieses Bild eine Vorschau. Das andere Foto bleibt nutzbar. Mit **Original erneut laden** versuchst du es für das betroffene Bild erneut.

![Zwei Originalfotos von Grace Hopper im Vergleich mit getrenntem Zoom und optionaler Kopplung](docs/screenshots/photo-comparison.webp)

[Fotovergleich im schmalen Fenster](docs/screenshots/photo-comparison-compact.webp)

Mit **Fotos auswählen** markierst du Fotos für ein Album. Die Auswahlleiste ersetzt Suche und Filter und zeigt weiterhin den aktiven Bereich. Ein Umschalt-Klick markiert den Bereich seit dem letzten Klick. Über den Pfeil am einzelnen Foto kannst du es ansehen und danach mit deiner Auswahl weiterarbeiten. **Auswahl aufheben** leert die Markierungen. Unter **Mehr** markiert **Geladene Fotos wählen (N)** die bereits geladenen Fotos. **Alle N Treffer wählen** markiert alle Treffer der Suche oder des Filters, auch wenn sie noch nicht angezeigt werden. Bei mehr als 2.000 Treffern wählt der Button die ersten 2.000 (**Ersten 2.000 Treffer wählen**). Mit **Abbrechen** stoppst du das Laden und behältst deine bisherige Auswahl. Die Zahl N steht jeweils im Button.

Markiere Lieblingsfotos mit dem **Herz** unten rechts am Foto oder in der Galerie mit **Favorit**. In der Galerie setzt oder entfernst du das Herz auch mit der Taste **F**. Für mehrere Fotos wählst du in der Fotoauswahl **Zu Favoriten** oder **Aus Favoriten**, alternativ im Rechtsklickmenü. Die Schaltfläche **Favoriten** neben **Albumfilter** zeigt nur deine Favoriten. Du kannst sie mit Suche, Personen, Ordnern, Zeitraum und Alben kombinieren und unter **Gespeicherte Filter** sichern. Auch im Personenprofil, auf der Karte und bei der Suche mit Bild oder nach Inhalt kannst du dich auf Favoriten beschränken. Favoriten gelten nur für deine eigene Bibliothek und werden nicht mit einer gemeinsamen Bibliothek abgeglichen.

![Bilder mit aktivem Filter Favoriten und Herzen an den markierten Fotos](docs/screenshots/photo-favorites.webp)

[Favoritenfilter im schmalen Fenster](docs/screenshots/photo-favorites-compact.webp)

Beim Entfernen zeigt dir Face Manager den Umfang der Änderung. **Aus Album entfernen** löst die Verknüpfung zum geöffneten Album. **Aus Bibliothek entfernen** entfernt das Foto und seine Zuordnungen aus Face Manager. Die Originaldatei bleibt am Speicherort.

![Bestätigung für das Entfernen eines ausgewählten Fotos aus einem Album](docs/screenshots/album-remove-confirmation.webp)

Unter **Sucharten → Mit Bild suchen** kannst du zum Beispiel einen Ausschnitt aus einem Chat auswählen und ihn mit ähnlichen Fotos aus deiner Bibliothek vergleichen. In der Galerie startest du mit **Ähnliche Fotos** direkt vom geöffneten Bild aus. Die optionale Bildanalyse speichert ihre Ergebnisse auf deinem Gerät und arbeitet im Hintergrund. Du kannst bereits erfasste Fotos durchsuchen und den Index unter **Modelle und Suche** verwalten. Face Manager zeigt zuerst die 24 ähnlichsten Fotos. Mit **Weitere Treffer anzeigen** blendest du bis zu 200 Treffer ein, und **Alle … Treffer in Bilder öffnen** übernimmt sie in **Bilder**.

Unter **Sucharten → Fotos nach Inhalt suchen** findest du Fotos anhand von Begriffen. Mit **Modell herunterladen und installieren** lädt Face Manager das einmalig benötigte Paket von GitHub. Falls der direkte Download nicht klappt, kannst du unter **Modellpaket manuell installieren** das passende ZIP separat herunterladen und anschließend auf dem Rechner ohne Internetverbindung installieren. Aktiviere danach die Inhaltssuche. Face Manager wertet deine Fotos lokal aus. Unter **Modell reparieren** kannst du das geprüfte Paket erneut installieren. Während der Vorbereitung siehst du, wie viele Fotos im Suchbereich bereits erfasst sind. Die Treffer sind nach Übereinstimmung sortiert. Mit **Weitere Treffer anzeigen** siehst du bis zu 200 passende Fotos.

Der **Suchbereich** zeigt Album, Personen, Aufnahmezeitraum und Favoriten, die bei der Suche berücksichtigt werden. Kann die Bild- oder Inhaltssuche einen anderen aktiven Filter nicht übernehmen, etwa den Dateinamen oder einen Kartenausschnitt, nennt sie ihn und fragt vorher, in welchem Bereich du suchen möchtest.

Beim Einrichten eines Modells zeigt **In Aktivitäten ansehen** die Übertragung und anschließend die Prüfung und Installation. Eine Prozentzahl erscheint nur, wenn der Umfang der Übertragung bekannt ist. Die Aktivität führt zurück zur jeweiligen Modellsuche oder zu **Einstellungen → Modelle und Suche**. Du kannst innerhalb der App weiterarbeiten. Das Schließen der App kann die Übertragung unterbrechen.

Unter **Aktivitäten → Fotoindizes** siehst du den Fortschritt beider Suchen, die aktuelle Phase und den Grund, falls eine Suche wartet. Du kannst den Aufbau der Indizes vorübergehend beschleunigen. Suchst du von einem noch nicht vorbereiteten Foto aus nach ähnlichen Bildern, bereitet Face Manager dieses Ausgangsfoto mit Vorrang vor.

Mit **Aktivitäten → Hintergrundoptionen → Bei Inaktivität automatisch beschleunigen** gibst du Hintergrundaufgaben nach 90 Sekunden ohne Eingabe in Face Manager mehr Rechenleistung. Bei der nächsten Eingabe plant die App neue Arbeit wieder mit dem normalen Umfang. Sie berücksichtigt dabei die verfügbaren Prozessorkerne und den freien Arbeitsspeicher.

![Fotobibliothek mit der Suche nach Porträt und nach Jahren gruppierten Treffern](docs/screenshots/photo-library.webp)

![Schmale Fotobibliothek mit Fotosuche und Jahresüberschriften](docs/screenshots/photo-library-compact.webp)

![Bildvergleich zwischen einem mitgebrachten Ausschnitt und dem Original in der Fotobibliothek](docs/screenshots/visual-photo-search.webp)

[Bildvergleich im schmalen Fenster](docs/screenshots/visual-photo-search-compact.webp)

![Inhaltssuche nach Felsbögen in der Wüste mit passenden Nationalparkfotos](docs/screenshots/semantic-photo-search.webp)

[Inhaltssuche im schmalen Fenster](docs/screenshots/semantic-photo-search-compact.webp)

![Importdialog mit ausgewählten Bilderordnern](docs/screenshots/import-sources.webp)

### Videos abspielen und Einzelbilder sichern

Videos erscheinen in **Bilder** neben den Fotos. Ihre Kacheln zeigen ein Wiedergabesymbol und die Länge des Clips. Über **Filter** kannst du nur Videos anzeigen. Öffne eine Kachel, spiele den Clip ab und pausiere an der gewünschten Stelle. Mit **Einzelbild kopieren** übernimmst du das Bild in die Zwischenablage. Mit **PNG speichern …** bekommst du eine Datei in der Auflösung des Videobilds. Dieselben Aktionen stehen für animierte GIFs bereit.

Mit eingerichtetem Gesichtsmodell prüft Face Manager Videos lokal an ausgewählten Zeitpunkten. In der Personenprüfung öffnet ein Videotreffer den Clip an der erkannten Stelle. Kurze Auftritte können zwischen zwei geprüften Stellen liegen. Videos und ihre Gesichtszuordnungen sind in der Desktop-Bibliothek verfügbar. Die WLAN-Ansicht zeigt ein Vorschaubild, und gemeinsame Ordner übertragen Gesichtszuordnungen für Fotos.

Die Wiedergabe in der Galerie hängt vom Codec deines Systems ab. Wenn ein Clip dort nicht abspielbar ist, kannst du verfügbare Einzelbilder weiterhin ansehen und speichern. Mit **Speicherort öffnen** gelangst du zur Originaldatei für den Videoplayer deines Systems.

![Pausiertes Video mit Zeitleiste, erkannten Gesichtern und den Aktionen zum Kopieren und Speichern des Einzelbilds](docs/screenshots/video-frame.webp)

[Einzelbild im schmalen Fenster sichern](docs/screenshots/video-frame-compact.webp)

![Blick durch North Window auf Turret Arch in der Vollbildgalerie mit geöffneten Bilddetails zu Aufnahmedatum, Bildgröße und Speicherort sowie den Aktionen Favorit und Ähnliche Fotos](docs/screenshots/photo-gallery.webp)

Unter **Bilder → Ordner verwalten** findest du deine Bilderordner auch nach dem Löschen der Importhistorie. Mit **Ordner hinzufügen** öffnest du dieselbe Auswahl wie über das Plus. Dort kannst du direkt importieren oder den Ordner **Nur merken**. In der Desktop-Anwendung zeigt **Ordner öffnen** den Speicherort im Dateimanager. Mit **Jetzt prüfen** suchst du nach neuen Fotos und Unterordnern. Anschließend kannst du **Neue Fotos importieren** wählen oder den automatischen Import für diesen Ordner aktivieren. Für Ordner, die aus einer älteren Importhistorie übernommen wurden, kannst du **Automatisch prüfen** einschalten.

Unter **Unterordner und Ausnahmen** wählst du einen bekannten Zweig oder gibst den relativen Pfad ein, falls der Ordner nicht erreichbar ist. **Unterordner ausschließen** verhindert die weitere Erfassung dieses Zweigs, auch bei überlappenden Importordnern. **Wieder einbeziehen** hebt die gewählte Ausnahme auf. Bereits importierte Fotos und Originaldateien bleiben erhalten. Für dauerhaft gelöschte Dateien wähle **Speicherorte im Unterordner prüfen …** oder **Speicherorte in diesem Ordner prüfen …**. Die Vorschau zeigt fehlende Speicherorte und welche Fotos ihren letzten Speicherort verlieren würden. Erst nach deiner Bestätigung werden verwaiste Bibliothekseinträge entfernt. Face Manager löscht dabei keine Originaldateien und behandelt einen nicht verbundenen Datenträger nicht als gelöschten Ordner. In den Einstellungen gibt es weiterhin eine bibliotheksweite Prüfung.

Mit **Aus Bibliothek ausblenden …** versteckst du bereits importierte Fotos des Zweigs in den Bibliotheksansichten. Vor dem Bestätigen siehst du, wie viele Fotos betroffen sind und wie viele über andere Speicherorte sichtbar bleiben. **In Bibliothek einblenden …** nimmt die Änderung zurück. Das ändert keine Importregel und löscht weder Dateien noch Zuordnungen.

Wenn eine zweite oder externe Festplatte beim Start fehlt, erscheint der Speicherort unter **Aktivitäten**. Binde den Datenträger über den Dateimanager wieder ein. Face Manager prüft die Verbindung automatisch. Fehlt nur der Ordner und ist der Datenträger verbunden, lautet die Meldung **Bilderordner nicht erreichbar**. Mit **Jetzt erneut prüfen** kannst du die Prüfung sofort anstoßen. Sobald die Quelle bestätigt ist, verschwindet ihre Warnung. Die offene Galerie lädt fehlgeschlagene Vorschauen von dort erneut. Falls du den Ordner verschoben hast, verwende **Speicherort ändern** unter **Bilder → Ordner verwalten**.

Bleibt ein Datenträger absichtlich getrennt, wähle unter **Aktivitäten** die Aktion **Warnung ausblenden**. Face Manager prüft den Speicherort weiter. Mit **Speicherwarnungen wieder anzeigen** holst du die Warnung zurück.

Unter Linux merkt sich Face Manager auch erkannte Datenträger, die innerhalb eines Fotoordners eingebunden sind. Fehlt einer davon, warten die betroffenen Importe, und die Pfadbereinigung erhält die zugehörigen Bildpfade.

Mit **Speicherort ändern** prüfst du einen verschobenen Ordner am neuen Pfad. Die Vorschau zeigt verifizierte, unklare und fehlende Fotos. Bestätige den passenden Ordner mit **Neuen Speicherort übernehmen**. Bei mehreren passenden Dateien hilft **Unklare Speicherorte prüfen**. Die gewöhnliche Ordnerprüfung ist wieder verfügbar, sobald du die Vorschau übernommen oder verworfen hast.

![Ordnerverwaltung mit einem gefundenen neuen Foto und den Aktionen zur Speicherortprüfung und zum Import](docs/screenshots/photo-sources.webp)

![Ordnerverwaltung in einem schmalen Fenster](docs/screenshots/photo-sources-compact.webp)

</details>

<details>
<summary>Personen und Gesichtsgruppen</summary>

Unter **Personen** wechselst du direkt zwischen **Alle Personen**, **Vorschläge**, **Ohne Namen**, **Mögliche Fehler** und **Aussortiert**. Bei eingerichteter Freigabe kommt **Abgleich prüfen** hinzu. Die farbige Fläche markiert den aktuellen Bereich. Mit **←** und **→** bewegst du den Fokus, mit **Enter** wechselst du den Bereich. In schmalen Fenstern öffnet der Name der aktuellen Ansicht die anderen Ziele.

[Zwischen Personen und Prüfbereichen im schmalen Fenster wechseln](docs/screenshots/people-sections-compact.webp)

Die Zahl bei **Vorschläge** zählt Gruppen mit Namensvorschlag. Die Zahl der Vorschläge zum Aussortieren steht bei ihrer eigenen Liste. Wähle **Vorschläge** für die Namensprüfung oder **Ohne Namen** für alle offenen Gruppen. Eine Gesichtsgruppe enthält Gesichter, die Face Manager als ähnlich erkannt hat. Über **Aktivitäten → Neue Gesichter prüfen** gelangst du zu den offenen Gruppen eines Imports. Im Filter für die Quelle kannst du wieder alle offenen Gruppen anzeigen.

<details>
<summary>Personenverzeichnis, Profil und Verwaltung</summary>

Suche eine Person und öffne ihr Profil. Öffne **Sortierung** und wähle direkt **Name** oder **Anzahl Gesichter**. Der Haken zeigt die aktuelle Reihenfolge. Unter **Ansicht** stellst du die Porträtgröße im Verzeichnis, die Vorschaugröße bei Vorschlägen und die Fotogröße im Profil getrennt ein. In kleinen Fenstern stehen Pfeile für die Sortierung und ein Raster für die Ansicht. Im Profil stehen zuerst die **Fotos**. Über **Zuordnungen prüfen** bearbeitest du die erkannten Gesichter dieser Person. Unter **Weitere Prüfungen** findest du **Passende Gesichter**, **Mögliche Fehler** und **Auffällige Gesichter** für genau diese Person. **Alle Personen** bringt dich zurück zur Verzeichnissuche. **In Bilder anzeigen** öffnet die Fotos der Person in der Bibliothek.

[Sortierung im Personenverzeichnis](docs/screenshots/people-order.webp)

Unter **Person verwalten** pflegst du **Vorname** (mit Zweitnamen), **Nachname** und **Spitzname**, führst die Person mit einem anderen Eintrag zusammen oder entfernst sie aus dem Verzeichnis. Vor dem Zusammenführen oder Entfernen siehst du, wohin die zugeordneten Gesichter wechseln.

Face Manager zeigt überall einen kurzen Namen: den Spitznamen, sonst den ersten Vornamen ohne Zweitnamen. Gibt es den Vornamen mehrfach, kommt nur so viel vom Nachnamen dazu, wie zur Unterscheidung nötig ist, zum Beispiel „Anna M.“ und „Anna S.“. Den vollständigen Namen siehst du im Profil, in Auswahllisten und als Hinweis beim Zeigen auf den Namen. Beim ersten Start teilt Face Manager vorhandene Namen automatisch in Vor- und Nachname auf. Konnte das nicht sicher erkannt werden, etwa bei Zweit- oder Doppelnamen ohne Bindestrich, findest du sie im Verzeichnis über **Namensteile prüfen**. Namen, die du selbst eingibst, etwa „Tante Berta“, markiert Face Manager nicht. Die Markierung gibt es nur für automatisch aufgeteilte Namen.

![Personenverzeichnis mit Porträts, Namenssuche, Filter und Einstieg in die Gesichtsprüfung](docs/screenshots/people-directory.webp)

![Personenprofil mit Fotos und dem Einstieg Zuordnungen prüfen](docs/screenshots/people-profile.webp)

[Personenprofil im schmalen Fenster](docs/screenshots/people-profile-compact.webp)

![Person verwalten mit Vorname, Nachname, Spitzname, vollständigem Namen und der Vorschau Angezeigt als Ellie](docs/screenshots/people-management.webp)

</details>

<details>
<summary>Vorschläge</summary>

Unter **Vorschläge** siehst du die verfügbaren Namens- und Aussortiervorschläge. Unter **Sammelprüfung nach Person** kannst du mehrere Gruppen derselben Person gemeinsam prüfen. Scrolle durch die Ausschnitte und wähle unpassende ab. Die Hauptaktion übernimmt nur ausgewählte Gesichter, deren Ausschnitte bereits sichtbar waren. Wenn du bewusst auch ungesehene Gesichter übernehmen willst, wähle die separate Aktion für die gesamte Auswahl. Vor dem Speichern zeigt Face Manager, wie viele Gesichter davon noch nicht angesehen wurden. Mit **X** wählst du die aktuelle Gruppe ab, mit **J** und **K** wechselst du die Gruppe und mit **Enter** ordnest du die geprüfte Auswahl zu. Eine Ablehnung sorgt dafür, dass ein Gesicht dieser Person nicht wieder vorgeschlagen wird. Unter **Abgelehnte Vorschläge** bei den Vorschlägen dieser Person kannst du es wieder freigeben. Überspringen lehnt nichts ab.

Über die Personensuche und **Sortierung** findest du Vorschläge nach Vor-, Nach- oder Spitzname.

Öffne einen Vorschlag, um die Gesichter mit bereits bestätigten Fotos zu vergleichen. Die Ansicht zeigt, wie viele Gesichter geladen und markiert sind. Lädt ein Foto noch, kannst du mit **Geladene Gesichter auswählen** bereits die verfügbaren Gesichter prüfen und zuordnen. Weitere Gesichter bleiben unter **Ohne Namen**. Unter **Weitere Aktionen** kannst du die Gesichtsgruppe öffnen oder den Vorschlag verwerfen.

Bei **Unsicherer Vorschlag** vergleichst du die Porträts und wählst die passenden Gesichter aus. Du kannst die Auswahl bestätigen oder über **Andere Person wählen** einen Namen suchen oder neu anlegen. Unsichere Hinweise sind von der Sammelbestätigung ausgenommen. Im Foto gilt **Vorschlag übernehmen** nur für das geöffnete Gesicht. Alternativ kannst du dort direkt einen anderen Namen eingeben.

Mit **Mehrere auswählen** kannst du gut belegte Gruppenvorschläge gemeinsam bestätigen. Über **Vorschläge auswählen** öffnest du die Sammelauswahl für eine Person. **Alle verfügbaren Empfehlungen markieren** wählt die angezeigten Empfehlungen aus, deren Vorschauen bereits geladen sind. Du kannst einzelne Gesichter abwählen oder **Weitere Personenvorschläge anzeigen**. Bei einem Widerspruch führt **Ersten Widerspruch anzeigen** in der Sammel- und Einzelansicht zum ersten betroffenen Ausschnitt. Sobald du den Widerspruch in der Auswahl aufgelöst hast, kannst du die übrigen Gesichter zuordnen. Hinweise zu einzelnen ähnlichen Gesichtern prüfst du im Detail. Bei der manuellen Zuordnung kannst du durch alle vorhandenen Personennamen scrollen oder die Liste durch Tippen filtern. Nach der ersten Namensvergabe führt **Weitere passende Gesichter prüfen** zurück zu den Vorschlägen. Bestätigte Vorschläge kannst du über den lokalen Änderungsverlauf rückgängig machen.

Ein laufender Import lässt gültige Vorschläge bedienbar. Nach einer Bestätigung kannst du direkt den nächsten gültigen Vorschlag prüfen. Face Manager bündelt aufeinanderfolgende Zuordnungen für die Aktualisierung der Gesichtsgruppen. Die Vorschlagsliste aktualisiert sich im Hintergrund und zeigt bei einer vorübergehenden Sperre den Grund an.

Unter **Aktivitäten → Verarbeitete Gesichter prüfen** kannst du schon während des Imports die verfügbaren Ausschnitte ansehen, einzelne Gesichter markieren, zuordnen oder aussortieren. **Liste aktualisieren** holt weitere Gesichter, ohne sie zu markieren. Nach dem Import führt **Neue Gesichter prüfen** zur Prüfung der Gruppen.

![Vorschlagsliste mit Namenssuche und Vorschlägen für Eileen und Grace](docs/screenshots/people-review.webp)

[Vorschlagsliste im schmalen Fenster](docs/screenshots/people-suggestions-compact.webp)

![Personenbezogene Sammelprüfung mit Vorschlägen für Eileen](docs/screenshots/people-suggestion-batch.webp)

[Personenbezogene Sammelprüfung im schmalen Fenster](docs/screenshots/people-suggestion-batch-compact.webp)

![Bestätigung für die gesamte Auswahl mit der Zahl noch ungesehener Gesichter](docs/screenshots/people-suggestion-batch-confirm.webp)

![Detailansicht eines Personenvorschlags mit Gesichtsauswahl und Vergleichsfotos](docs/screenshots/people-suggestion-detail.webp)

</details>

<details>
<summary>Ohne Namen</summary>

Öffne eine Gruppe. Die Detailansicht zeigt nur ihre Gesichter. Die Pfeile neben der Position (oder **J** und **K**) wechseln innerhalb deiner aktuellen Suchtreffer, ohne etwas zu speichern. Ist eine Gruppe vollständig bearbeitet, öffnet sich die nächste passende Gruppe. In schmalen Fenstern führt **Zur Gruppenliste** zurück zur Übersicht.

Ohne Auswahl wirkt **Person zuweisen** auf die ganze Gruppe. Gibt es einen passenden Vorschlag für alle Gesichter, kannst du ihn mit **Das ist …** übernehmen oder **Andere Person…** wählen. Über **Auswählen** (das Häkchen im schmalen Fenster) begrenzt du den Vorgang auf bestimmte Ausschnitte. Außerhalb des Auswahlmodus öffnet ein Klick auf den Ausschnitt das Originalfoto. Dort wirken **Person zuweisen** und **Aussortieren** nur auf das eingerahmte Gesicht, auch wenn weitere Personen auf dem Foto sind. Nach einer Zuordnung bleibt das Original offen. **Aussortieren…** bietet für die ganze Gruppe und für die Auswahl dieselben Gründe: unbekannte Person oder Fehlerkennung. Eine ganze Gruppe wird erst nach Bestätigung aussortiert.

Unter **Filter** stellst du Quelle, Reihenfolge und Gruppengröße ein. In der Übersicht kannst du mit **Gruppen auswählen** ganze Gruppen gemeinsam bearbeiten. Ein Klick auf eine Zeile markiert sie dann, statt sie zu öffnen. Bei der Namenssuche übernimmt Enter einen eindeutigen vorhandenen Namen, legt aber nie eine Person an. Eine neue Person legst du mit der ausdrücklich beschrifteten Schaltfläche an. Eine rückgängig machbare Zuordnung nimmst du in der Erfolgsmeldung oder mit Strg+Z zurück.

![Offene Gesichtsgruppe mit kompakten Aktionen, Gruppe und Filter links sowie großen Gesichtsausschnitten rechts](docs/screenshots/people-unnamed.webp)

[Person direkt im Originalfoto zuweisen](docs/screenshots/people-original-assignment.webp)

![Nach Größe sortierte und auf 4 bis 10 Gesichter gefilterte Gruppenliste mit Häkchen im schmalen Fenster](docs/screenshots/people-unnamed-list-compact.webp)

![Geöffnete Gesichtsgruppe im schmalen Fenster mit den Aktionen Person zuweisen und Aussortieren](docs/screenshots/people-review-compact.webp)

![Gesichtsprüfung eines Imports mit zwei markierten neuen und drei älteren Gesichtern in derselben Gruppe](docs/screenshots/people-import-review.webp)

![Dieselbe Gesichtsprüfung im verkleinerten Desktopfenster mit Importname, markierten Gesichtern und direktem Einstieg zur Personenzuweisung](docs/screenshots/people-import-review-narrow.webp)

</details>

<details>
<summary>Bestehende Zuordnungen korrigieren</summary>

Öffne im Profil **Zuordnungen prüfen** und markiere falsch zugeordnete Gesichter. Weise sie einer anderen Person zu oder lege sie erneut zur Prüfung vor. Bibliotheksweite Hinweise findest du unter **Personen → Mögliche Fehler**.

Unter **Weitere Prüfungen → Auffällige Gesichter** stehen Gruppen und Gesichter, die möglicherweise nicht zur Person passen. **Gesichter ansehen** öffnet die Ausschnitte einer Gruppe für die gezielte Prüfung. Markiere betroffene Gesichter, um sie einer anderen Person zuzuweisen, unter „Ohne Namen“ abzulegen oder als Fehlerkennung auszusortieren. Wenn Face Manager noch kein bestätigtes Gesicht hat, zeigt **Als typisch verwendet** die aktuellen Vergleichsgesichter. Eigene Zuordnungen bleiben als **Manuell** oder **Bestätigt** erkennbar. Sie sind nicht vorausgewählt und erfordern vor einer Änderung eine Bestätigung.

![Auffällige Gesichter im Personenprofil mit einer Gruppe zur näheren Prüfung](docs/screenshots/people-outliers.webp)

[Auffällige Gesichter im schmalen Fenster](docs/screenshots/people-outliers-compact.webp)

Unter **Personen → Mögliche Fehler** siehst du mögliche Widersprüche, die Face Manager in ruhigen Momenten lokal prüft. Dazu gehören zwei getrennte Gesichtsausschnitte derselben Person auf einem Foto, ungewöhnliche Ähnlichkeiten oder Abweichungen. Hinweise aus Sicherungen stehen unter **Prüfoptionen → Frühere Aussortierung**. Wähle in **Person suchen** einen Namen aus, um alle möglichen Fehler dieser Person zu öffnen. Die Gesamtliste kannst du unter **Sortierung** nach Person ordnen. Unter **Gesichter im Profil** kannst du eindeutige Aufnahmen als Referenz bestätigen oder Gesichter aus mehreren Gruppen gemeinsam korrigieren. Öffne das jeweilige Foto für den Zusammenhang, markiere die betroffenen Gesichter und entscheide über das Ziel. **Zu „Ohne Namen“ verschieben** hält sie für die spätere Benennung sichtbar. **Als unbekannt aussortieren** verschiebt sie ins Archiv.

Referenzen mit Brille, aus verschiedenen Blickwinkeln oder aus unterschiedlichen Jahren helfen, das Profil bei späteren Prüfungen einzuordnen.

Die Zahl bei **Mögliche Fehler** zählt die offenen Hinweise der abgeschlossenen Prüfung. Ein Strich bedeutet, dass noch keine verlässliche Gesamtzahl vorliegt. **Vergleichsgrenzen** erklärt bei Bedarf, warum nur ein Teil geprüft werden konnte. **Aussortiert** zählt die abgelegten Gesichter.

[Übersicht der Prüfhinweise ansehen](docs/screenshots/people-findings.webp)

Die Übersicht zeigt, wenn weitere Prüfbereiche ausstehen oder nur ein Teil des Vergleichs möglich war. Die Ausschnitte öffnen die Originalfotos. Wenn du von einem Foto aus prüfst, bleiben die Vergleichsgesichter sichtbar. Auswählbar ist das Gesicht, über das du den Hinweis geöffnet hast. **Zuordnung als Referenz bestätigen** speichert die ausgewählte Zuordnung als Beleg für spätere Prüfungen. **Hinweis ausblenden** blendet die Karte aus. Nach einer Korrektur oder Bestätigung findest du **Rückgängig** direkt bei der Rückmeldung.

![Prüfansicht mit möglichen Fehlern und markierten Gesichtern im Personenprofil](docs/screenshots/people-assignment-review.webp)

Mit **Prüfoptionen → Profilaufnahmen vergleichen** kannst du unterschiedliche Teilgruppen desselben Personenprofils gegenüberstellen. Die Ansicht zeigt die Zahl der Gesichter und Beispielausschnitte zu beiden Teilgruppen. Öffne die Originalfotos, um Blickwinkel, Alter oder Aufnahmesituation zu vergleichen. Mit **Gesichter auswählen** markierst du einzelne Gesichter aus beiden Teilgruppen zur Bestätigung oder Korrektur, wenn der Änderungsverlauf verfügbar ist. Vom Personenprofil kehrst du mit Zurück zum geöffneten Vergleich zurück.

![Zwei Teilgruppen desselben Personenprofils mit gleichwertigen Bildvorschauen und Gruppengrößen](docs/screenshots/people-profile-comparison.webp)

[Profilvergleich im schmalen Fenster](docs/screenshots/people-profile-comparison-compact.webp)

Mit **Prüfoptionen → Unbenannte Gruppen prüfen** kannst du Zweiergruppen mit wenig Vergleichsmaterial und getrennte Ausschnitte desselben Fotos oder einer exakten Kopie einblenden. Öffne die Originalfotos. Bei einem Hinweis auf wenig Vergleichsmaterial kannst du beide Gesichter auswählen und die Gruppe bestätigen oder in zwei Einzelgesichter trennen. Beide Entscheidungen lassen sich rückgängig machen. **Hinweis ausblenden** ist auch ohne Auswahl möglich.

![Schmale Prüfungsansicht für eine unbenannte Zweiergruppe mit zwei ausgewählten Gesichtsausschnitten](docs/screenshots/people-weak-pair-review.webp)

Direkt im Foto findest du in den **Bilddetails** neben der Person **Zuordnung prüfen**. Unter **Frühere Aussortierung** kannst du eine ältere Sicherung zum Vergleich hinzufügen. Wenn die Bibliothek den lokalen Änderungsverlauf unterstützt, kannst du bestätigte Gesichtskorrekturen rückgängig machen.

![Personenansicht zum Prüfen und Korrigieren vorhandener Zuordnungen](docs/screenshots/people-corrections.webp)

![Korrekturübersicht mit der Suche nach Personen, den Gesichtsgruppen von Eileen und den Gesichtern der geöffneten Gruppe](docs/screenshots/people-correction-overview.webp)

</details>

<details>
<summary>Aussortiert</summary>

Wähle zuerst **Unbekannte Personen** für aussortierte Gesichter oder **Fehlerkennungen** für falsche Gesichtsausschnitte. Rechts neben den Kategorien stehen die jeweiligen Gesamtzahlen. Die Gruppen darunter erkennst du am Vorschaubild; dort kannst du auch nach einer Gruppe suchen. Mit **Erneut prüfen** legst du ausgewählte Treffer wieder unter **Ohne Namen** vor.

![Übersicht der Kategorien unter Aussortiert](docs/screenshots/people-archive.webp)

![Kategorie Unbekannte Personen mit aussortierten Gesichtern](docs/screenshots/people-archive-unknown.webp)

![Archivkategorie für Fehlerkennungen](docs/screenshots/people-archive-not-face.webp)

</details>

<details>
<summary>Abgleich prüfen</summary>

Wenn du einen gemeinsamen Ordner eingerichtet hast, kannst du hier abweichende Zuordnungen prüfen. Vergleiche die Bildausschnitte und wähle bei einer beschreibbaren Freigabe **Entscheidung dieses Geräts übernehmen** oder **Entscheidung der Freigabe übernehmen**. Mit **Zur Fallliste** lässt du den Fall offen.

![Fall aus einem gemeinsamen Ordner mit zwei nebeneinander angezeigten Entscheidungen und Bildausschnitten](docs/screenshots/people-shared-review.webp)

</details>

<details>
<summary>Änderungsverlauf und Gesichter manuell markieren</summary>

Im **Änderungsverlauf** siehst du kürzlich ausgeführte Aktionen, darunter auch angenommene Sammelvorschläge. Zu jeder Änderung siehst du Vorschaubilder der betroffenen Gesichter und, wenn bekannt, die Person, aus der sie kamen. **Mehr anzeigen** lädt ältere Einträge nach, bis zu 50. Mit **Rückgängig** und **Wiederholen** kannst du unterstützte Änderungen wie das Umbenennen und Zusammenführen von Personen zurücknehmen und erneut ausführen. Das geht, solange die betroffenen Personen und ihre Gesichter seitdem unverändert sind. Im schmalen Fenster findest du beide Aktionen im Dialog unter **Verlauf**.

![Änderungsverlauf mit Gesichtsvorschauen und der Angabe, aus welcher Person die Gesichter kamen](docs/screenshots/people-history.webp)

[Änderungsverlauf mit Gesichtsvorschauen im schmalen Fenster](docs/screenshots/people-history-compact.webp)

Sitzt eine Markierung falsch, wähle das Gesicht im Foto oder in den **Bilddetails** und dann **Rahmen bearbeiten**. Ziehe die Mitte zum Verschieben oder eine Ecke zum Vergrößern und Verkleinern. Mit den Pfeiltasten verschiebst du den Rahmen, mit Umschalt und Pfeiltasten änderst du die Größe. Über **Zurücksetzen** kannst du vor dem Speichern neu beginnen.

**Rahmen speichern** behält die Zuordnung zur Person und zur Gruppe bei. Das Originalfoto bleibt unverändert. Der manuell korrigierte Ausschnitt bleibt beim erneuten Import erhalten. Da die bisherigen Erkennungsmerkmale zum alten Ausschnitt gehören, wird das Gesicht für automatische Ähnlichkeitsvergleiche nicht mehr verwendet.

![Gesichtsrahmen mit vier Griffen zum Anpassen des Ausschnitts](docs/screenshots/face-correction.webp)

Fehlt ein Gesicht, öffne das Foto und wähle **Gesicht markieren**. Ziehe einen Rahmen auf oder wähle **Zwei Ecken antippen**. Wähle danach die passende Person.

![Ein manuell gesetzter Rahmen um das Gesicht von Eileen Collins](docs/screenshots/manual-face-marking.webp)

</details>

Die Beispielporträts stammen von der NASA und der U.S. Navy. [NASA-Porträt in scikit-image](https://scikit-image.org/docs/stable/api/skimage.data.html#skimage.data.astronaut) · [Grace Hopper in den Matplotlib-Beispieldaten](https://github.com/matplotlib/matplotlib/blob/main/lib/matplotlib/mpl-data/sample_data/grace_hopper.jpg)

</details>

<details>
<summary>Dateinamen</summary>

Unter **Einstellungen → Dateinamen** legst du fest, welcher Name in die Dateinamen kommt: **Vollständiger Name**, **Vorname** oder **Spitzname, sonst Vorname**. So kannst du vollständige Namen pflegen und trotzdem kurze Dateinamen wie „IMG_1234 Anna, Tom.jpg“ erhalten. Sind zwei Personen mit gleichem Vornamen auf einem Foto, ergänzt Face Manager den Anfang des Nachnamens. Wechselst du die Namensform, ersetzt die nächste Umbenennung den früher angehängten Namensblock, statt einen zweiten anzuhängen. Das gilt auch für Dateien, die eine ältere Version benannt hat, etwa mit einem einzelnen Vornamen, einem abgekürzten Namen, „und“ zwischen den Namen oder einem Unterstrich als Trennzeichen. In der Vorschau siehst du, wie Face Manager ältere Dateinamen einordnet. Prüfe sie besonders bei früheren Namen oder eigenen Trennzeichen.

![Einstellungen für Dateinamen mit der Auswahl Welcher Name und der Vorschau Sommerurlaub Anna, Tom](docs/screenshots/settings-filenames.webp)

[Namensform für Dateinamen im schmalen Fenster](docs/screenshots/settings-filenames-compact.webp)

Unter **Dateinamen** markierst du Dateien über das Kontrollkästchen oder den Dateinamen. **Auswahl → Diese Seite auswählen** ergänzt die Markierungen der aktuellen Seite. **Umbenennung prüfen** zeigt den aktuellen und den vorgesehenen Namen und trennt blockierte Dateien von bereits passenden Namen. Die letzte Schaltfläche nennt nur die Dateien, die umbenannt werden. Deine Markierungen bleiben erhalten, wenn du die Treffer anders sortierst oder die Seitengröße änderst. Beim Wechsel zu anderen Filtern meldet Face Manager, wenn es die Auswahl zurücksetzt.
Nach einem Abbruch prüft Face Manager offene Umbenennungen. Unter **Unterbrochene Umbenennungen** kannst du die betroffenen Pfade kopieren und die Prüfung erneut starten.
Unter **Umbenennungen aus einer Sicherung** findest du Pfade aus fremden Bibliothekssicherungen zur manuellen Prüfung. Du kannst die Bibliothek währenddessen weiterverwenden.

Falls Face Manager den Status unterbrochener Umbenennungen nicht laden kann, versuche es mit **Status erneut laden**.

![Dateiliste mit der Namensform Vorname, vorgeschlagenen Namen wie Porträt-118 Grace.jpg und zwei markierten Dateien](docs/screenshots/filenames.webp)

</details>

<details>
<summary>Fotokarte, Reiseverlauf und Alben</summary>

### Fotos eines Ortes aus einem bestimmten Jahr ansehen

Öffne ein Foto mit Aufnahmeort und wähle **Auf Karte zeigen**. Wechsle neben dem Titel zu **Verlauf**. **Reisen um den Aufnahmetag** sucht im passenden Zeitraum auch außerhalb des Aufnahmeorts. **Zurück zum Foto** bringt dich zur ursprünglichen Galerieansicht. Kommst du aus einem Album in „Bilder“, führt der Pfeil am Albumnamen zur ursprünglichen Auswahl zurück. Das × daneben entfernt lediglich den Albumfilter. In kleinen Fenstern steht der Rückweg beim Titel. Bei einem Einstieg aus der Albenübersicht führt „Zurück zu Alben“ dorthin zurück.

![Vom Foto geöffnete Karte mit Aufnahmeort, Datum und den Aktionen für Verlauf, Reisen und Rückkehr zum Foto](docs/screenshots/photo-map-from-gallery.webp)

Öffne **Karte → Standorte** und gib unter **Ort, Tag oder Reise** einen Aufnahmeort oder ein Datum ein. Du kannst Ort und Jahr direkt kombinieren, etwa „Moab 2025“. Im schmalen Fenster öffnet die Lupe das Feld. Unter **Tag** findest du den Kalender. Wähle **Reise**, gib etwa „Paris 2025“ ein und bestätige mit **Enter** oder **Reisen suchen**. Unter **Ort** wechselst du mit den Pfeiltasten zwischen Treffern und Jahren. Wähle ein Jahr beim gewünschten Ort, um Ort und Aufnahmejahr gemeinsam zu filtern. Unter **Zeitraum** kannst du auch alle Fotos eines Aufnahmejahrs anzeigen oder eigene Daten eingeben.

![Fotoort bei Moab in der Ortssuche mit Aufnahmejahren 2025, 2024 und 2023](docs/screenshots/photo-map-place-years.webp)

Die aktiven Filter stehen über der Karte. Die Trefferzahl findest du bei den Fotos rechts, im schmalen Fenster über der Karte. Unter **Standorte** folgen die Fotos dem sichtbaren Kartenausschnitt, bis du einen festen Bereich auswählst. Die Fotoliste neben der Karte lädt beim Scrollen automatisch nach. **Galerie** zeigt die Treffer, ohne die Karte zu verlassen. Über das Häkchen **Fotos auswählen** markierst du einzelne Treffer. Die drei Punkte bieten **In „Bilder“ öffnen** für die weitere Suche in allen aktuellen Kartentreffern und **Zum Album hinzufügen**.

Halte **Umschalt** gedrückt und ziehe mit der linken Maustaste ein Rechteck auf. **Esc** bricht die Auswahl ab. Hat die Karte den Fokus, verschiebst du sie mit den Pfeiltasten und fixierst den sichtbaren Ausschnitt mit **Umschalt+Enter**. Auch mit **Ausschnitt fixieren** oder **Bereich zeichnen** legst du fest, welche Fotos beim Verschieben der Karte sichtbar bleiben. **Fixierung lösen** lässt die Treffer wieder dem Ausschnitt folgen. Mit **Fotoorte auf Karte zeigen** zentrierst du die Karte auf die Fotoauswahl. In kleinen Fenstern wechselt die Ansicht dabei zur Karte, wo du mit der Tastatur weiterarbeiten kannst. Wechsle neben **Fotokarte** von **Standorte** zu **Verlauf**. Ein gewählter Ort oder Bereich hat Vorrang. Hast du nur hineingezoomt, übernimmt der Verlauf den sichtbaren Ausschnitt. Bei der Weltansicht ohne Ortsfilter gilt die ganze Karte. Zeitraum, Album und Favoriten bleiben erhalten. Für einen eingegrenzten Ausschnitt kannst du **Passende Fotos ohne Standort einbeziehen**. Mit **Standorte** kehrst du zur vorherigen Ansicht zurück. Mit **Favoriten** zeigt die Karte nur deine Favoriten an. Das gilt auch für Fotoorte, den Verlauf und Fotobücher aus dieser Auswahl.

![Drei Fotos aus Moab im Jahr 2025 mit Ortsfilter, Jahresfilter und dem Umschalter für den Verlauf](docs/screenshots/photo-map-place-selection.webp)

### Mehrere Besuche am selben Ort unterscheiden

Wähle einen Ort oder ziehe einen Bereich auf. Bei mehreren Treffern öffnet **Besuche** neben **Galerie** die passenden Fototage und Albumvorschläge. Im schmalen Fenster wechselst du zuerst zu **Fotos**. Wähle Jahr, Monat und unter **Ansicht** etwa **Ausflüge** oder **Ereignisse**. **Fototage** grenzt die Karte auf den gewählten Tag ein. Der Ortsfilter bleibt erhalten.

Ein Vorschlag zeigt den ganzen Anlass. „8 von 28 Fotos in der Auswahl“ bedeutet, dass acht Bilder zu deinen Kartenfiltern passen. Die anderen zwanzig gehören zum selben Vorschlag. Prüfe die Auswahl vor dem Speichern. Bereits gespeicherte Vorschläge führen zum Album.

![Besuche im Kartenausschnitt mit Jahr, Monat und einem möglichen Urlaub](docs/screenshots/photo-map-visits.webp)

Unter **Alben → Vorschläge** findest du getrennte Besuche im ausgewählten Jahr über **Wiederkehrende Orte**. Mit **Offen** blendest du gespeicherte Vorschläge aus. Du kannst einen Tagesausflug als Reise speichern und über **Reise auf Karte** zum Verlauf und zum Fotobuch wechseln.

### Wiederkehrende Stopps und einzelne Reisen finden

**Verlauf** ordnet die Stopps nach Aufnahmezeit. Eine Markierung mit **×3** steht beispielsweise für drei Stopps am selben Kartenausschnitt. Öffne die Markierung und wähle in der Liste den gewünschten Besuch nach Datum. **Zur Stoppliste** bringt dich zurück zur Auswahl. Für kurze Wege gibt es unter **Stoppabstand** die Option **Stadt und Spaziergang**. Fotos ohne Standort, die zeitlich zu einem Stopp passen, sind gekennzeichnet und lassen sich ausblenden.

![Drei Besuche bei Moab als gemeinsame Kartenmarkierung mit Aufnahmezeiten in der Stoppliste](docs/screenshots/photo-map-repeat-stops.webp)

![Ausgewählter Stopp bei Moab mit drei Fotos und Zurück-Schaltfläche zur Stoppliste](docs/screenshots/photo-map-stop-photos.webp)

Öffne **Reisen entdecken**, um eine Reise nach Ort und Datum auszuwählen. Bei vielen Vorschlägen helfen **Reisen suchen**, **Reisejahr** und **Reihenfolge**. Ortssuche und Reisejahr lassen sich kombinieren. Die ausgewählte Reise zeigt ihren Zeitraum, die Reihenfolge der Stopps und die Luftlinie zwischen verbundenen Stopps. Auf dem Laptop stehen die Karte und die Stoppliste nebeneinander, sobald das Fenster genug Platz bietet. In schmalen Fenstern wechselst du über **Karte** und **Stopps** zwischen beiden Ansichten. **Zurück zu den Reisen** öffnet wieder die Vorschläge. Du kannst einen Reisetag wählen und bei Bedarf An- oder Rückreise einbeziehen. **Route einpassen** bringt alle Stopps wieder ins Blickfeld. Über **Reisealbum erstellen** speicherst du die Auswahl und kannst anschließend das Album oder sein Fotobuch öffnen. Du findest das Reisealbum später unter **Alben → Reisealben** oder unter **Album** in der Karte. Mit **Zum Album hinzufügen** sammelst du weitere Fotos aus Galerie oder Karte.

![Ausgewählte Reise mit Zeitraum, Route und chronologischen Stopps](docs/screenshots/photo-map-selected-journey.webp)

![Reise vom Grand Canyon nach Moab im Laptopfenster mit Karte und Stoppliste nebeneinander](docs/screenshots/photo-map-selected-journey-laptop.webp)

![Ausgewählte Reise in einem schmalen Fenster mit Reiseübersicht und Stoppfolge](docs/screenshots/photo-map-selected-journey-compact.webp)

![Reisealbum „Nationalparks im Westen“ in Bilder mit der Schaltfläche „Auf Karte zeigen“](docs/screenshots/travel-album.webp)

### Alben wiederfinden und erstellen

Öffne **Alben** in der Seitenleiste oder im kleinen Fenster unter **Mehr → Alben**. Kombiniere Teile des Titels oder Reisenamens mit dem Start- oder Endjahr der Reise. Über **Alben verwalten** änderst oder löschst du Alben. Wähle bei Bedarf **Reisealben** oder **Fotobuchentwürfe**. Das Titelbild öffnet die Fotos des Albums. **Reise auf Karte** zeigt die Stopps eines Reisealbums. **Entwurf öffnen** führt direkt zur Gestaltung. Über den Zurück-Pfeil kommst du zur gefilterten Übersicht zurück. Wenn du bereits in **Bilder** suchst, grenzt **Albumfilter** die aktuelle Suche ein. Bei wenig Platz öffnet **Alle Alben** die Auswahl der Sammlungen.

![Albumübersicht mit Titelsuche, Reisealben und Fotobuchentwürfen](docs/screenshots/albums.webp)

![Albumübersicht im schmalen Fenster](docs/screenshots/albums-compact.webp)

Öffne **Alben → Vorschläge**, um Ereignisse, Reisen und mögliche Urlaube nach Typ und Jahr einzugrenzen. Wähle einen Vorschlag, prüfe die vorausgewählten Fotos und füge bei Bedarf weitere mögliche Treffer hinzu. Ein kurzer Abschnitt ohne GPS kann zur Reise gehören, wenn die Standortaufnahmen davor und danach zusammenpassen. Vorhandene Bildähnlichkeit und bestätigte Personen helfen, weitere passende Fotos anzubieten. Wähle Titel und Kategorie und speichere anschließend das Album mit der angezeigten Fotoanzahl.

![Albumvorschläge mit Filtern für Ereignisse, Reisen, Urlaube und Aufnahmejahr](docs/screenshots/album-suggestions.webp)

![Fotoauswahl eines Albumvorschlags im schmalen Fenster](docs/screenshots/album-suggestion-compact.webp)

Mit **Auswahl in Bilder öffnen** siehst du die ausgewählte Fotogruppe im normalen Raster. Dort kannst du zum Beispiel nach einer Person filtern oder nur Favoriten anzeigen. Den Einstieg findest du auch unter **Bilder → Filter → Ereignis, Reise oder Urlaub auswählen** und in der Karte unter **Reisen entdecken**.

Für ein leeres Album wählst du **Alben → Neues Album**. Gib einen Namen ein und bestätige mit **Album erstellen**. Mit **Schließen** oder **Esc** kehrst du zu derselben Stelle in der Albenliste zurück. Beim Erstellen unter **Alben** öffnen sich die enthaltenen Fotos direkt. Nach dem Hinzufügen von Bildern kannst du **Album anzeigen** in der Meldung wählen.

![Dialog zum Anlegen des Albums „Meine Favoriten“ mit ausgewähltem Namensfeld](docs/screenshots/album-erstellen.webp)

![Dialog zum Anlegen eines Albums in einem schmalen Fenster](docs/screenshots/album-erstellen-kompakt.webp)

### Karte in einem kleinen Fenster oder mit mehr Details nutzen

In kleinen Fenstern wechselst du zwischen **Karte** und **Fotos** oder **Stopps**. Der Fotostreifen unter der Karte öffnet einzelne Bilder direkt. Über das Raster daneben siehst du alle Treffer. Unter **Kartenfilter** wählst du Zeitraum, Album und Favoriten. Unter der Karte findest du Zoom, **Karte positionieren**, **Kartendarstellung** und die Bereichswahl. Das Ebenensymbol öffnet **Kartendarstellung** mit einer Vorschau für jeden Kartenstil. Beim regionalen Zoom nutzt die Standardkarte das feinere lokale Relief und zeigt nahe Orte an, wenn genug Platz bleibt. Weitere Fotoaktionen öffnest du über die drei Punkte neben dem Häkchen. Den Schalter **Verlauf** findest du auch hier neben **Standorte**. Unter **Aktionen** findest du **Reisealbum erstellen** und **Fotobuchbild gestalten**. Öffnest du die Fotos eines Stopps, siehst du nur dessen Treffer; **Zur Stoppliste** führt zur Reise zurück. Über **Fotos auswählen** markierst du einzelne Treffer, um nur diese in **Bilder** zu öffnen oder in ein Album aufzunehmen.

![Fotokarte im schmalen Fenster mit Kartenansicht, Fotoansicht und Kartenfilter](docs/screenshots/photo-map-compact.webp)

![Fotoansicht der Kompaktkarte mit Aufnahmen aus dem Kartenausschnitt](docs/screenshots/photo-map-compact-photos.webp)

Unter **Karte positionieren** kannst du ein Land auf der Karte anzeigen. In einem kleinen Fenster findest du dort auch **Kartenausschnitt**. Die Positionswahl lässt einen fest gewählten Filterbereich bestehen.

Die Markierungen zeigen eine Fotovorschau und die Anzahl der Bilder. Bei vielen Markierungen siehst du zunächst nur Zahlen. Unter **Kartendarstellung** kannst du **Fotovorschauen anzeigen** ausschalten.

Die Offline-Übersicht gibt es unter **Kartendarstellung** in den Stilen **Standard**, **Landschaft** und **Satellit**. **Kartendetails online** ist standardmäßig aktiv. Beim Zoomen lädt die App Straßen, Gebäude und feinere Gelände- oder Satellitenbilder. Die Anbieter erhalten den angefragten Bereich und deine IP-Adresse. Schalte die Option im Ebenenmenü aus, um ausschließlich die lokalen Karten zu nutzen. Diese Wahl bleibt gespeichert. Zoome mit **+**, per Doppelklick, mit **Strg und Mausrad** über der Karte oder auf dem Touchscreen mit zwei Fingern. Außerhalb der Karte ändert **Strg und Mausrad** die Ansichtsgröße. **Strg+0** setzt die Ansichtsgröße zurück. Die Satellitendetails haben eine Auflösung von etwa zehn Metern pro Pixel. Die Straßenkarte zeigt je nach Maßstab zuerst Hauptstraßen, danach kleinere Straßen und beim Heranzoomen auch Wege, Straßennamen und Gebäudekonturen.

![Offline-Satellitenansicht mit Ländernamen, Fotostandorten und NASA-Quellenangabe](docs/screenshots/satellite.webp)

</details>

<details>
<summary>Fotobuchbild gestalten</summary>

### Format und Layout wählen

Wähle in **Karte** die gewünschten Fotos oder eine Reise und klicke über der Karte auf **Fotobuchbild gestalten**. Bei wenig Platz findest du die Funktion unter **Aktionen**. In schmalen Fenstern wechselst du zwischen **Vorschau** und **Gestaltung**. Stelle unter **Format** die Maße deiner Fotobuchseite ein. Es gibt Fotobuchformate mit 28 × 21 cm und 21 × 28 cm, A4, zwei Quadratformate und **Eigene Größe** für Maße in Millimetern oder Pixeln. Wähle die Größe der Fläche, auf der das Bild im Buch stehen soll. Die Vorschau zeigt die Druckgröße, Auflösung und Pixelmaße.

Über **100 %** prüfst du die Details der Druckvorschau in Originalgröße. Scrolle zu den Ortsnamen und kontrolliere, ob die Route gut erkennbar ist. Mit **Einpassen** oder **Esc** siehst du wieder die ganze Seite. **Zum Ausschnitt** führt direkt zur Einstellung des Bildausschnitts. Der Vorschauzoom verändert die gespeicherte Datei nicht.

Neue Entwürfe starten als einseitige Landschaftskarte mit **Sand & Salbei** in **28 × 21 cm bei 300 dpi**. Ein Nordpfeil und der Maßstab helfen bei der Orientierung. Gestrichelte Linien verbinden die Aufnahmeorte in zeitlicher Reihenfolge. Die tatsächlich gefahrene Strecke kann davon abweichen.

**Doppelseite (56 × 21 cm)** speichert die Karte als ein durchgehendes Bild mit bis zu 300 dpi. Mit **Entwurf im Album speichern** kannst du sie später mit denselben Einstellungen für die **Falzzone** weiterbearbeiten. Die App meldet Markierungen im Falzbereich. Die Hilfsfläche bleibt auf die Vorschau beschränkt.

![Doppelseite mit einstellbarer Falzzone in der Druckvorschau](docs/screenshots/photobook-spread.webp)

Unter **Layout** liefert **Karte auf einer Seite** eine einzelne Seite mit Platz für einen Titel. **Randlose Karte** füllt die gesamte Bildfläche mit der Karte. Für Reisen bietet **Karte mit Stoppliste** Platz für eine nummerierte Liste.

![Fotobuch-Editor mit Druckvorschau der Reisekarte und der Aktion PNG speichern](docs/screenshots/photobook.webp)

### Ausschnitt und Beschriftung gestalten

Wähle **Ganze Auswahl einrahmen**, um alle ausgewählten Stopps einzubeziehen. Mit **Sichtbarer Kartenausschnitt** übernimmst du den Ausschnitt aus der Karte. Unter **Ausschnitt anpassen** kannst du den Ausschnitt mit **Zoom** und den Pfeilen in der Vorschau ändern. Die Angabe unter der Vorschau zeigt, wie viele Stopps oder Fotos im Bild liegen. **Ausschnitt zurücksetzen** stellt die ursprüngliche Rahmung wieder her.

![Randlose Karte mit geöffneten Zoom- und Verschiebereglern und der Anzahl sichtbarer Fotos](docs/screenshots/photobook-crop.webp)

Unter **Darstellung** kannst du Kartenstil, Markierungen, Ortsnamen und Verbindungslinien einstellen. **Tinte & Papier** bietet eine zurückhaltende Farbwelt. Unter **Stopps beschriften** kannst du einen Stopp suchen, ihm einen eigenen Namen geben, seine Position über einen Ortsvorschlag oder Koordinaten korrigieren und ihn im Fotobuch ausblenden. Die Korrektur gilt für diesen Entwurf. Die Nummern entsprechen dem Reiseverlauf. Wenn ein Stopp ausgeblendet ist, entfallen seine angrenzenden Linien.

![Fotobuchvorschau mit eigenem Ortsnamen, ausgeblendetem Stopp und korrigierbaren Koordinaten](docs/screenshots/photobook-stop-overrides.webp)

Unter **Route gestalten** wählst du für jede Etappe **Auto**, **Motorrad**, **Zug**, **Flugzeug**, **Zu Fuß**, **Fahrrad** oder **Schiff**. Die App vergleicht Luftlinie und Aufnahmezeiten. Bei ähnlichen Geschwindigkeiten stehen mehrere Vorschläge zur Wahl. Erst deine Auswahl wird gespeichert. Bei „Karte auf einer Seite“ fasst eine Legende die Etappen pro Verkehrsmittel zusammen. Auf kurzen Abschnitten kann das Symbol aus Platzgründen entfallen. Im Layout mit Stoppliste steht die Anreise beim jeweiligen Ziel.

![Verkehrsmittel je Etappe mit Motorrad und Symbolen in der Druckvorschau](docs/screenshots/photobook-transport.webp)

Die **Landschaft** nutzt das feinere, mitgelieferte Relief automatisch. Unter **Darstellung** kannst du es ausschalten, Straßen und Gebäude einbetten oder für den Stil **Satellit** hochauflösende Satellitendetails laden. Der Ausschnitt und die Pixelmaße der Kartenfläche bestimmen die Detailstufe. Die Vorschau entspricht der PNG-Datei und weist auf fehlende Kacheln oder die begrenzte Auflösung der Quelle hin. Die Offline-Karte bleibt als Grundlage sichtbar, wenn Kacheln fehlen. Quellenangaben stehen im Kartenbild.

![Druckvorschau mit Offline-Satellitenübersicht und der Option für hochauflösende Satellitendetails](docs/screenshots/photobook-satellite-settings.webp)

![Druckvorschau mit dem lokal mitgelieferten Relief in der Landschaftskarte](docs/screenshots/photobook-print-relief.webp)

### Als PNG oder ZIP speichern

Am unteren Rand speicherst du das fertige Bild mit **PNG speichern** und fügst es in deinem Fotobuchprogramm ein, etwa bei CEWE oder Müller. Prüfe in dessen Vorschau Größe, Beschnitt und Falz. Wenn die Stoppliste mehrere Seiten umfasst, blättere in der Vorschau und speichere die aktuelle Seite über **Diese Seite als PNG speichern**. **Alle Seiten als ZIP speichern** bündelt die einzelnen PNG-Dateien. Unter **Entwurf im Album** sicherst du die bearbeitbare Gestaltung mit **Entwurf im Album speichern**. Beim Schließen kannst du **Entwurf speichern und schließen** wählen. Über **Fotobuchentwurf öffnen** in den Alben kannst du später mit dem gespeicherten Kartenausschnitt weiterarbeiten.

![Druckvorschau im schmalen Fenster mit dauerhaft erreichbarem PNG-Export](docs/screenshots/photobook-compact.webp)

![A4-Fotobuchvorschau mit Stoppliste, Seitenwahl und Bestätigung für den ZIP-Export](docs/screenshots/photobook-zip.webp)

</details>

<details>
<summary>Hilfe, Aktivitäten und Hardware</summary>

Unter **Hilfe** ist unter **Hilfethema** ein Thema zur aktuellen Ansicht vorausgewählt. Wähle **Tipps anzeigen**, um die passenden Bedienelemente Schritt für Schritt zu finden. Mit **Rundtour starten** beginnst du die Tour durch die wichtigsten Bereiche. Eine begonnene Rundtour setzt du mit **Einführung fortsetzen** fort. Mit **Alle Themen** kommst du zurück zur Auswahl.

![Hilfemenü einer unterbrochenen Rundtour mit der Aktion Einführung fortsetzen](docs/screenshots/help-resume.webp)

In der Hilfe zu Reisealben öffnet **Verlauf öffnen und weiter** die richtige Kartenansicht. Mit **Reise auswählen** kannst du einen Vorschlag aus deinen Fotos wählen. Danach zeigt dir die Hilfe direkt **Reisealbum erstellen**.

**Aktivitäten** zeigt laufende Aufgaben und ihren Fortschritt zuerst. Öffne die **Warteschlange**, um zu sehen, was noch aussteht. Unter **Zuletzt beendet** findest du die Ergebnisse. **Fotos ansehen** öffnet die bereits verfügbaren Bilder des jeweiligen Imports. Sobald die Gesichter prüfbereit sind, führt **Neue Gesichter prüfen** direkt zu ihnen. Hintergrundaufgaben wie das Ordnen von Gesichtsgruppen hältst du mit **Anhalten** an. Nur Importe brichst du mit **Abbrechen** ab. Ändert eine Zuordnung von dir eine mit **Jetzt neu ordnen** gestartete Gruppierung, steht dort „Pausiert wegen deiner Änderung – wird automatisch fortgesetzt“. Die automatische Neuordnung im Hintergrund läuft weiter und lässt Gesichter aus, die du gerade geändert hast. Übersprungene Bildformate wie HEIC und Kamera-RAW stehen direkt im Importergebnis. Nicht erreichbare oder beschädigte Dateien findest du unter **Betroffene Pfade ansehen**. Dort stehen auch Fotos und Videos, deren Einlesen abgestürzt ist, sowie Dateien, deren Analyse Face Manager zweimal beendet hat. Sie werden übersprungen, bis du sie erneut prüfst. Sind alle betroffenen Einträge sichtbar, kannst du sie gezielt erneut prüfen. Beim Löschen aus der Historie zeigt dir die Bestätigung, ob ein Eintrag oder die gesamte Historie betroffen ist. Pausierte Importe geben ihren Platz für andere Importe frei, sobald das aktuelle Foto sicher abgeschlossen ist. Bereits hinzugefügte Fotos und offene Prüfungen bleiben beim Fortsetzen erhalten.

Verbinde oder mounte einen fehlenden Fotospeicher und wähle bei Bedarf **Jetzt erneut prüfen**. „Aktivitäten“ zeigt die laufende Prüfung. Sobald Face Manager die Originale wieder verifizieren kann, verschwindet die Warnung. Bei der Gesichtsgruppierung erscheinen die Schritte zum Speichern und Aufbereiten der Ergebnisse nach der Prüfung der Gesichter.

Bei Gesichtsvorschlägen unterscheidet **Aktivitäten**, ob die Berechnung noch wartet oder bereits läuft. Über **Vorschläge ansehen** öffnest du die passende Prüfung. Sicherungen, Wiederherstellungen und Sammelumbenennungen erscheinen während der Arbeit ebenfalls hier. Nach einem Fotobuch-Export kannst du zum vorhandenen gespeicherten Entwurf zurückkehren. Die Dateiauswahl bleibt im zugehörigen Dialog; bei einem Browser-Download meldet die App den Start, nicht einen bestätigten Speicherort.

Warten Vorschläge eindeutig auf einen einzelnen laufenden Import, führt **Import in Aktivitäten ansehen** zu seiner Fortschrittsanzeige. Stehen mehrere Importe an, bleibt der Hinweis allgemein. Aus einer Warnung über einen fehlenden Originalspeicher führt **Ordner ansehen** zur konkreten Quelle, wenn sie noch eindeutig zugeordnet ist.

**Mögliche Fehler** zeigt in der Prüfansicht und in **Aktivitäten**, ob Face Manager auf die nächste Prüfung wartet oder gerade Gesichter prüft. Bereits vorhandene Hinweise bleiben zum Prüfen verfügbar.

Unter **Aktivitäten** zeigt **Rechenleistung**, ob die Gesichtserkennung den Prozessor (**CPU**) oder die Grafikkarte (**GPU**) nutzt. Face Manager prüft die Gesichtsmodelldateien anhand fester Prüfsummen. Falls sie fehlen oder verändert sind, kannst du unter **Einstellungen → Modelle und Suche** ein berechtigtes Paket installieren. Einen Wechsel zum Prozessor zeigt die App als **CPU-Ersatzbetrieb** an. Unter Ubuntu zeigt Face Manager bereits vor der ersten Analyse den Prozessor und die erkannten PCI-Grafikgeräte. Mit **Hardware prüfen** startest du eine manuelle Prüfung der Gesichtserkennung.

Wenn die Fotovorbereitung unerwartet unterbrochen wird, pausiert der Import mit einem Hinweis unter **Aktivitäten**. Dort kannst du ihn über **Fortsetzen** wieder aufnehmen.

![Die Hilfe markiert nach der Reiseauswahl die Schaltfläche „Reisealbum erstellen“](docs/screenshots/help.webp)

![Die Hilfe pausiert im schmalen Fenster, während du einen Reisevorschlag auswählst](docs/screenshots/help-compact.webp)

![Abgeschlossener Import in den Aktivitäten mit Fotozugriff und Hinweis auf ein übersprungenes Bildformat](docs/screenshots/activities.webp)

![Aktivitäten mit der aktuellen Phase, dem Fortschritt und dem letzten Fortschrittszeitpunkt der beiden Fotoindizes beim Vorbereiten der Bibliothek](docs/screenshots/photo-index-activities.webp)

[Fotoindizes im schmalen Fenster](docs/screenshots/photo-index-activities-compact.webp)

![Aktivitäten mit der Warnung „Bilderordner nicht erreichbar“, dem Grund für den fehlenden Ordner und einem wartenden Import](docs/screenshots/photo-source-unavailable.webp)

![Warnung „Bilderordner nicht erreichbar“ im kompakten Aktivitätenmenü mit den Aktionen „Jetzt erneut prüfen“ und „Warnung ausblenden“](docs/screenshots/photo-source-unavailable-compact.webp)

![Hardwarestatus der Gesichtserkennung unter Aktivitäten](docs/screenshots/hardware.webp)

</details>

<details>
<summary>Einstellungen und gemeinsame Ordner</summary>

Am Computer kannst du links eine Aufgabe wählen oder mit **Einstellungen finden** die Liste eingrenzen. Gibt es genau einen Treffer, öffnet die Eingabetaste das Ziel. In kleinen Fenstern öffnet die Lupe die Suche. **Daten und Wartung** gliedert sich in **Bibliothek verwalten** und **Suche und Diagnose**. Die **Einstellungen** beginnen mit **Darstellung**. Danach folgen **Modelle und Suche**, **Dateinamen**, **Erkennung und Gruppierung**, **Updates** und **Daten und Wartung**. Selten benötigte Optionen wie **Erkennung und Gruppierung** sind mit **Für Fortgeschrittene** gekennzeichnet. Dort legst du unter **Wie genau soll gruppiert werden?** fest, ob nur sehr ähnliche Gesichter eine Gruppe bilden oder ob Face Manager großzügiger zusammenfasst; im Zweifel hilft **Automatisch optimieren**. Wenn du **Gesichtsgruppen jetzt neu ordnen** wählst, fragt Face Manager vorher nach, denn das kann bei großen Bibliotheken Minuten bis Stunden dauern. Ein Link auf einen Einstellungsbereich öffnet diesen Bereich direkt.

Wähle **Hell**, **Dunkel** oder **System** über das Farbschema-Symbol in der Kopfleiste oder unter **Einstellungen → Darstellung**. **System** übernimmt die Einstellung deines Betriebssystems. Über **Einstellungen finden** (in schmalen Fenstern die Lupe neben **Einstellungsbereich**) springst du direkt zu einer Aufgabe, etwa Sicherung oder Vorschau. Die Suche bleibt beim Wechsel zwischen Bereichen erreichbar.

Unter **Einstellungen → Darstellung → Weihnachtslook aktivieren** schaltest du eine Lichterkette und ein Winterdorf ein. Die Flocken sammeln sich zu Schneebergen. Beim Blättern, Scrollen oder Klicken überraschen dich gelegentlich eine Sternschnuppe, eine tanzende Mütze oder ein fliegender Schlitten. Bewege die Maus über das Dorf, um den Schnee zu verwehen. Klicke dreimal ins Dorf oder drücke dort dreimal die Leertaste. Auf kleinen Bildschirmen kannst du direkt in der Vorschau spielen.

Mit **Schnee pausieren** hältst du die Animationen an. Die Pause bleibt nach dem Neustart erhalten. Bei reduzierter Bewegung bleibt die Landschaft von selbst ruhig. Den Weihnachtslook schaltest du auch über das Farbschema oben rechts wieder aus. Deine Farben bleiben erhalten.

![Winterdorf mit Schneemann in der Seitenleiste und in der Vorschau](docs/screenshots/winter-village.webp)

[Winterdorf im schmalen Fenster](docs/screenshots/winter-village-compact.webp)

Unter **Einstellungen → Darstellung** kannst du außerdem eine **Akzentfarbe** wählen. Nutze eine Vorgabe oder stelle eine eigene Wunschfarbe zusammen. In der Vorschau siehst du, wie die Anwendung sie für Schaltflächen, Auswahl und Tastaturfokus einsetzt. Face Manager passt dieselbe Wunschfarbe an das helle oder dunkle Design an.

![Daten und Wartung mit Aufgaben für Bibliothek, Suche und Diagnose](docs/screenshots/settings-tasks.webp)

[Einstellungen nach Aufgabe finden](docs/screenshots/settings-find.webp)

Unter **Daten und Wartung → Sicherung** erstellst du eine Sicherung. In der Desktop-Anwendung wählst du den Speicherort im Dateidialog. Nach dem Speichern führt dich **Sicherungsordner öffnen** direkt dorthin. **Bibliotheksordner öffnen** zeigt den Speicherort der aktiven Bibliothek. Unter **Diagnose** findest du **Protokollordner öffnen**. Im Bibliotheksstatus steht der Zeitpunkt des letzten Sicherungsexports. Unter **Speicherorte und Vorschauen** stellst du die Größe des lokalen Vorschau-Speichers ein. **Speicherorte prüfen** zählt vorübergehend nicht erreichbare Originale. Mit **Bereinigung prüfen** siehst du vor der Bestätigung, wie viele Fotos, Gesichtszuordnungen und Albumzugehörigkeiten betroffen wären.

**Gemeinsame Ordner** lassen sich in einer Entwicklervorschau für den Abgleich von Zuordnungen über eine eingerichtete Freigabe nutzen. In der Desktop-Anwendung kannst du den Fotoordner und den Abgleichordner direkt im Dateimanager öffnen. [Stand und Einrichtung der Vorschau](docs/shared-library-design.md)

![Geöffnetes Farbschema-Menü mit ausgewähltem Modus System](docs/screenshots/appearance.webp)

[Farbschema-Menü im schmalen Fenster](docs/screenshots/appearance-compact.webp)

![Eigene goldene Akzentfarbe mit Vorschau für helle und dunkle Flächen](docs/screenshots/appearance-accent.webp)

![Kompakter Bibliotheksstatus mit Zeitpunkt des letzten Sicherungsexports](docs/screenshots/settings-compact.webp)

![Bereinigungsvorschau mit betroffenen Fotos, Gesichtern und Alben](docs/screenshots/cleanup-preview.webp)

![Einstellungen für den lokalen Vorschau-Speicher](docs/screenshots/settings.webp)

![Wiederherstellungsvorschau mit Datum und Anzahl der Fotos, Personen und Alben in der Sicherung](docs/screenshots/restore.webp)

![Gemeinsame Ordner mit dem verbundenen Porträtordner, Lese- und Schreibzugriff und dem Abgleichordner](docs/screenshots/shared-library.webp)

![Benachrichtigung zu einer neuen Version mit Versionshinweisen und Download-Schaltfläche](docs/screenshots/updates.webp)

Ist das Speichern der Bestätigung für die Versionshinweise gerade blockiert, bleibt der Hinweis verfügbar. Wähle **Erneut versuchen**, um die Bestätigung zu speichern.

Unter Ubuntu versucht Face Manager bei einem fehlgeschlagenen Terminalstart das nächste unterstützte Terminal. Unter **Einstellungen → Updates** findest du das Ergebnis der letzten Installation, auch wenn das Terminal inzwischen geschlossen ist.

</details>

<details>
<summary>Face Manager auf einem anderen Gerät öffnen</summary>

Öffne **Auf anderem Gerät öffnen** in der Desktop-Kopfleiste oder in den **Bilddetails**. Starte die Freigabe, scanne den QR-Code oder kopiere den Link. Vergleiche den Code auf dem zweiten Gerät mit dem Code am Computer und wähle **Zulassen**. Face Manager muss auf dem Computer geöffnet bleiben. Verwende auf beiden Geräten das normale Heimnetz. Falls der Browser nach Zugriff aufs lokale Netzwerk fragt, erlaube ihn für die Freigabe.

Auf dem zweiten Gerät kannst du Bilder, Personen und die Weltkarte ansehen und Favoriten ändern. Auch ein Link, der mit einem einzelnen Foto startet, gewährt den mobilen Zugriff auf die aktive Bibliothek. Unter **Verbundene Geräte** siehst du die gekoppelten Browser, ihre Aktivität und **Gerät trennen**. Mit **Freigabe beenden** meldest du alle Geräte ab.

![WLAN-Freigabe mit Einladungs-QR und einem verbundenen Browser](docs/screenshots/wlan-access.webp)

[Geräteübersicht im schmalen Fenster](docs/screenshots/wlan-access-compact.webp) · [Weltkarte und Favoriten im Handy-Browser](docs/screenshots/wlan-mobile.webp)

Die Startseite wird von GitHub Pages über das Internet geladen. [GitHub protokolliert dabei die IP-Adresse](https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages#data-collection). Fotos, Personennamen, Kartenorte und Änderungen werden anschließend direkt und verschlüsselt zwischen den Geräten im Heimnetz übertragen. Eine eigene Domain und Änderungen an der FRITZ!Box sind für diesen Ablauf unnötig. Verwende auf Android einen aktuellen Chrome und auf iPhone oder iPad Safari ab iOS bzw. iPadOS 26.4. Eine isolierte Gastverbindung oder die Firewall am Rechner kann den Zugriff blockieren. Nach einem Neuladen des Browser-Tabs öffnest du einen neuen Link am Rechner. [Startseite für den WLAN-Zugriff](https://kaipressmar.github.io/face-manager/) · [Technischer Plan und Abnahme](docs/plans/wlan-browser-access.md#automatisches-https-im-fritzbox-heimnetz)

</details>

<a id="data-and-privacy"></a>

## Daten und Datenschutz

Die Fotoanalyse läuft auf deinem Gerät. Namen, Zuordnungen und Merkmale erkannter Gesichter speichert Face Manager in einer lokalen Bibliothek. Die Bibliothek verweist auf deine Fotoordner. Face Manager ergänzt fehlende Fotodaten aus überprüfbaren Originalen und füllt aktivierte Fotosuchen und den Vorschau-Speicher im Hintergrund wieder auf. Wenn du einen Ordner verschiebst, verbinde ihn über **Bilder → Ordner verwalten → Speicherort ändern** mit seinem neuen Pfad.

Gesichtsmerkmale, die zur eindeutigen Identifizierung verwendet werden, können biometrische Daten im Sinne der [DSGVO (Art. 4 Nr. 14 und Art. 9)](https://eur-lex.europa.eu/eli/reg/2016/679/oj?locale=de) sein. Außerhalb rein persönlicher oder familiärer Tätigkeiten muss der Betreiber die Voraussetzungen für die Verarbeitung und eine Freigabe prüfen. Lokale Verarbeitung allein schafft keine Ausnahme. Veröffentliche keine Bibliotheken, Sicherungen oder identifizierbaren Screenshots in GitHub-Issues.

Bevor eine neue Version von Face Manager deine Bibliothek aktualisiert, legt sie im Datenordner unter `pre-migration-backups` eine Kopie an. Die drei neuesten Kopien bleiben erhalten. Hat eine neuere Version die Bibliothek bereits gespeichert, öffnet eine ältere Version sie nicht und lässt sie unverändert. Installiere dann die aktuelle Version.

Unter **Einstellungen → Daten und Wartung** kannst du die Bibliothek sichern oder eine frühere Sicherung wiederherstellen. Die Vorschau zeigt, wie viele Fotos, Personen und Alben in der gewählten Datei stehen. Die Darstellung wird aus der Sicherung übernommen. Die Größe des Vorschau-Speichers bleibt eine Einstellung deines Geräts. Nach der Bestätigung kannst du den vorherigen Stand speichern. Offene Importe aus der Sicherung lassen sich unter **Aktivitäten** fortsetzen. Sichere deine Originalfotos separat.

Wird die Bibliothek im laufenden Betrieb als beschädigt erkannt, ersetzt Face Manager sie nicht durch eine leere Bibliothek.

Fehlt die interne Rückrollkopie nach einer unterbrochenen Wiederherstellung, führt **Wiederherstellung öffnen** zur Auswahl einer externen Sicherung. Prüfe die Vorschau und bestätige anschließend die Wiederherstellung. Face Manager bewahrt die Dateien des unterbrochenen Vorgangs im Datenordner auf.

<details>
<summary>Wiederherstellung bei fehlender Rückrollkopie</summary>

![Bestätigung einer externen Sicherung mit dem Hinweis auf lokal aufbewahrte Bibliotheksdateien](docs/screenshots/settings-recovery.webp)

![Bestätigung der externen Sicherung in der kompakten Ansicht](docs/screenshots/settings-recovery-compact.webp)

</details>

Unter **Aussortierte Gesichter prüfen** kannst du frühere Sicherungen vergleichen und eine eigene Sicherung derselben Bibliothek hinzufügen. Die gefundenen Hinweise erscheinen auch unter **Mögliche Fehler** bei der betroffenen Person. Die Sicherung zeigt den früheren Archivstatus. Wähle die Gesichter aus, für die er wieder gelten soll.

Karte, Reiseverlauf und Fotobuch-Export verwenden lokal mitgelieferte Karten- und Satellitendaten. Für **Kartendetails online** fragt Face Manager beim Zoomen standardmäßig die benötigten Kartenkacheln bei EOX und OpenFreeMap ab. Du kannst das unter **Kartendarstellung** dauerhaft ausschalten. In der Fotobuchgestaltung werden Straßen- und Satellitenkacheln nach separater Aktivierung für den Druckausschnitt geladen. Die Anbieter erhalten den gewählten Kartenbereich und die IP-Adresse der Verbindung. Fotos, Foto-IDs und Aufnahmezeiten bleiben auf dem Gerät. Die separate Freigabe der Druckdetails gilt für die laufende Fotobuchsitzung. Die optionale Update-Suche fragt GitHub nach neuen Versionen. Das Modell für ähnliche Fotos kannst du ausdrücklich von PyTorch laden, das Modellpaket für die Inhaltssuche von GitHub oder aus einer lokalen Datei. Fotos, Beispielbilder und Suchindizes bleiben auf dem Gerät. [Kartendaten und Quellen](frontend/src/components/map/world-land.LICENSE.md) · [Datenaustausch in der Vorschau für gemeinsame Ordner](docs/shared-library-design.md)

<a id="license"></a>

## Lizenz

Der eigene Quellcode von Face Manager steht unter der [MIT-Lizenz](LICENSE). Für Bibliotheken, Modelle, Karten und Fotos von Dritten gelten eigene Bedingungen; sie sind in den [Drittanbieterhinweisen](THIRD_PARTY_NOTICES.md) beschrieben.

**Gesichtserkennung:** Face Manager liefert `buffalo_l` nicht mit und lädt es nicht herunter. Die öffentliche Freigabe der Gewichte gilt laut [InsightFace für nichtkommerzielle Forschung](https://github.com/deepinsight/insightface#license), nicht allgemein für private, gemeinnützige oder geschäftliche Fotoverwaltung. Das gilt auch beim manuellen Download. Für andere Zwecke ist eine gesonderte Freigabe vom Rechteinhaber zu klären. Weder der lokale Import noch die MIT-Lizenz von Face Manager erteilen diese Freigabe.

<a id="run-from-source"></a>

## Aus dem Quellcode starten

Für Ubuntu ab 22.04 und WSL2 richtet das Setup die Entwicklungsumgebung ein.

```bash
git clone https://github.com/KaiPressmar/face-manager.git
cd face-manager
./scripts/setup-dev.sh
```

**Mit VS Code:** Öffne den Projektstamm, unter Windows im Ubuntu-WSL-Fenster (in Ubuntu aus dem Projektordner: `code .`). Installiere die empfohlenen Erweiterungen. Der Task **Setup: Development environment** führt das gleiche Setup aus. Der Task **Full Stack: Dev servers** startet Backend und Frontend bei jedem Aufruf neu. **Full Stack: Debug** räumt vor dem Debuggen ebenfalls auf. **Full Stack: Stop dev servers** beendet beide Server. Erkannt werden nur Entwicklungsserver dieses Projektordners auf den vorgesehenen Ports. Fremde Dienste bleiben aktiv. Wenn VS Code noch einen anderen Python-Interpreter aus einer früheren Sitzung verwendet, wähle unter **Python: Select Interpreter** die Umgebung `backend/.venv` dieses Checkouts aus.

**Ohne VS Code:** Mit `backend/.venv/bin/python scripts/dev-stack.py` startest du beide Server neu. Zum Beenden drücke Strg+C oder ergänze beim Aufruf `--stop-only`. Für getrennte Terminals starte im Projektordner `./scripts/dev-backend.sh` und in einem zweiten Terminal `npm --prefix frontend run dev`. Beide Entwicklungsserver sind standardmäßig auf diesem Rechner erreichbar. Setze `FACE_MANAGER_DEV_HOST` für Zugriffe aus einem vertrauenswürdigen Testnetz ausdrücklich auf eine passende Netzwerkadresse. [Anwendung öffnen](http://127.0.0.1:5173) · [API-Dokumentation](http://127.0.0.1:8000/docs) · [Entwicklung und Beiträge](CONTRIBUTING.md)

<a id="build-desktop-installers"></a>

<details>
<summary>Tests und Desktop-Installer</summary>

Führe `./scripts/check-all.sh` aus, um Änderungen zu prüfen. Baue Installationspakete mit `./packaging/windows/build-release.ps1` unter Windows oder `./scripts/package-linux.sh` auf der jeweiligen Ubuntu-LTS-Version (22.04, 24.04 oder 26.04). [Voraussetzungen und Release-Prozess](CONTRIBUTING.md) · [Build-Konfiguration](.github/workflows/release.yml) · [Plan für Karte, Alben und Aktivitäten](docs/plans/photo-map-and-activities.md)

</details>
