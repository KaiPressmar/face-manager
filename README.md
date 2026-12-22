# Face Manager

Face Manager ordnet deine Fotos auf deinem PC oder Laptop mit Windows oder Ubuntu. Du kannst Gesichtern Namen geben, Aufnahmeorte auf der Offline-Karte finden und Reisen als Album oder Fotobuchbild festhalten.

[Download](#download-und-installation) · [Erste Schritte](#erste-schritte) · [Bebilderte Tour](#bebilderte-tour) · [Datenschutz](#daten-und-datenschutz) · [Lizenz](#lizenz) · [Quellcode](#aus-dem-quellcode-starten)

![Face Manager mit den Fotos des Albums Nationalparks im Westen auf der Karte, der Schaltfläche Zurück zum Album und Fotos ansehen](docs/screenshots/photo-map.webp)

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

Öffne Face Manager im Anwendungsmenü. In einer leeren Bibliothek bietet dir **Modelle einrichten** die Einrichtung für Gesichtserkennung, ähnliche Fotos und Inhaltssuche an. Bereits vorhandene Modelle musst du nicht erneut installieren. Die beiden Suchmodelle sind optional und werden erst nach deiner Auswahl heruntergeladen. Du kannst den Schritt überspringen und später unter **Einstellungen → Daten und Wartung → Modelle** nachholen. Das Programm lässt sich auch ohne Internet installieren.

Für den Import neuer Fotos mit Gesichtsanalyse brauchst du ein eingerichtetes Gesichtsmodell. Face Manager lädt `buffalo_l` nicht herunter. Wenn du bereits ein Modellpaket und die erforderlichen Nutzungsrechte hast, kannst du das ZIP im Dialog prüfen und installieren. Vorhandene Bibliotheken und Zuordnungen bleiben auch ohne neues Modell einsehbar.

Fotos kannst du auch ohne Gesichtsmodell importieren. Sie sind unter **Aktivitäten → Fotos ansehen** erreichbar und bleiben als **Gesichtsanalyse ausstehend** gekennzeichnet. Nach der Einrichtung des Modells wählst du beim Import **Gesichter analysieren**. Auch nach einem Neustart wird nur die noch ausstehende Analyse dieses Imports nachgeholt.

Für das Nachholen braucht Face Manager einen registrierten Speicherort des unveränderten Fotos im verknüpften Bilderordner. Wenn der Ordner umgezogen ist, verknüpfe seinen neuen Speicherort vor dem Fortsetzen. Kopien außerhalb dieses Ordners werden nicht automatisch verwendet; solche Fotos bleiben ausstehend.

![Modelle einrichten mit Gesichtserkennung, ähnlichen Fotos und Inhaltssuche](docs/screenshots/model-setup.webp)

[Modelleinrichtung im schmalen Fenster](docs/screenshots/model-setup-compact.webp)

Unter **Einstellungen → Updates → Jetzt nach Updates suchen** kannst du prüfen, ob eine neue Version verfügbar ist. Wähle **Update herunterladen** und anschließend **Update installieren**. Face Manager prüft vor der Installation die digitale Signatur des Updates. Unter Ubuntu schließt sich Face Manager und du bestätigst die Installation im Terminal. Falls dein System den Start der Installation aus der App nicht unterstützt, erreichst du das Paket über **GitHub öffnen**.

Beim manuellen Update unter Windows wähle **Keep current data and update the application (recommended)**, falls der Installer nachfragt. Windows SmartScreen kann beim unsignierten Installer einen Hinweis anzeigen. [Versionshinweise](CHANGELOG.md)

<a id="first-import"></a>

## Erste Schritte

1. Öffne **Bilder hinzufügen** über das Plus in der Kopfleiste und wähle einen oder mehrere Bilderordner und starte mit **Ordner importieren**. Unter **Aktivitäten** siehst du den Fortschritt.
2. Öffne **Personen → Gesichter prüfen → Ohne Namen**, öffne eine Gruppe und markiere die passenden Gesichter. Unter **Vorschläge** kannst du mögliche Zuordnungen prüfen.
3. In **Bilder** findest du Fotos über das Suchfeld **Dateiname oder Ordner**. Die Suche aktualisiert sich beim Tippen. Mit **Suchen** oder Enter kannst du sie sofort anwenden. Kombiniere die Suche mit Personen, Ordnern, Alben oder deinen **Favoriten**. Unter **Karte** findest du Fotos mit gespeicherten Aufnahmeorten.

Unter **Hilfe → Rundtour starten** zeigt dir Face Manager die wichtigsten Bereiche in sieben Schritten und markiert die passenden Schaltflächen. Face Manager merkt sich, wo du warst. Eine unterbrochene Tour setzt du mit **Einführung fortsetzen** fort. Über **Tipps anzeigen** bekommst du Hinweise zur aktuellen Ansicht oder zu einem Thema deiner Wahl.

Die Hauptnavigation öffnet die Standardansicht des gewählten Bereichs. Wähle den aktuellen Bereich erneut, um Details und Filter der Ansicht zurückzusetzen. Die Pfeile **Zurück** und **Vorwärts** in der Kopfleiste führen zu früheren Ansichten mit ihren jeweiligen Filtern und Auswahlen. In schmalen Fenstern findest du **Dateinamen** und **Einstellungen** unter **Mehr**.

[Hauptnavigation mit geöffnetem Mehr-Menü im schmalen Fenster](docs/screenshots/navigation-compact.webp)

**Strg+O** öffnet die Importauswahl. **Strg+F** springt zum sichtbaren Suchfeld des aktuellen Bereichs. In der Desktop-App kannst du Bilderordner auch aus dem Dateimanager in die Importauswahl ziehen. Prüfe die Liste und starte den Import, wenn die richtigen Ordner ausgewählt sind.

<a id="app-tour"></a>

## Bebilderte Tour

Die meisten Screenshots zeigen Face Manager im Modus **Dunkel**. Die Landschaftsaufnahmen stammen vom U.S. National Park Service. [Bildnachweise zu den Nationalparkfotos](docs/screenshots/photo-credits.md)

Die Porträts und Reisefotos im älteren Bedienvideo wurden mit OpenAI erzeugt. [Älteres Bedienvideo mit englischen Texteinblendungen (ohne Ton)](docs/screenshots/face-manager-demo.mp4?raw=true)

<details>
<summary>Bilder, Galerie und Import</summary>

Wähle unter **Bilder hinzufügen** mehrere Ordner auf einmal aus und starte mit **Ordner importieren**. Bei mehreren Ordnern steht die Anzahl im Button. Während des Imports kannst du bereits hinzugefügte Fotos öffnen und vorhandene Gesichter prüfen. In **Bilder** kannst du nach Dateinamen und Ordnerpfaden suchen. Unter **Filter und Sortierung** grenzt du die Auswahl nach Personen, Ordnern und Aufnahmezeitraum ein. Unter **Zeitraum** zeigst du mit **Nur Monat anzeigen (nach Aufnahmedatum)** einen einzelnen Monat: Wähle Monat und Jahr und dann **Nur diesen Monat anzeigen**. Die **Zeitleiste** springt dagegen zu einem Monat des Dateidatums, nach dem die Liste sortiert ist. Das Aufnahmedatum der Kamera kann abweichen. In sehr schmalen Fenstern heißt die Schaltfläche **Filter**. Über die Verlaufspfeile kehrst du zu deiner Fotoauswahl und Scrollposition zurück. In der Ubuntu-Desktop-App kannst du dafür auch die seitlichen Maustasten nutzen. Öffne ein Foto für die Vollbildgalerie. Ist eine Vorschau verfügbar, siehst du sie schon während das Original lädt. Unter **Bilddetails** findest du die Speicherorte und Dateiaktionen neben dem Foto oder bei wenig Platz darunter. In einem breiten Fenster kannst du die Breite der Bilddetails einstellen und festlegen, ob sie beim Öffnen eines Fotos angezeigt werden. Über **Gesichtsmarkierungen** wählst du, welche Gesichtsrahmen in den Fotos erscheinen. Face Manager merkt sich die Auswahl. Viele unbenannte Gesichter auf einem Foto fasst ein einziger Hinweis wie „12 Gesichter“ zusammen. Er öffnet das Foto in der Galerie.

Markiere zwei Fotos und wähle **Fotos vergleichen**. Bei einem Profilvergleich führt **Originalfotos vergleichen** direkt zu den beiden Bildern. Im Vergleich kannst du beide Originale einzeln zoomen oder **Zoom und Ausschnitt koppeln**. Im schmalen Fenster wechselst du zwischen **A** und **B**, ohne dass die Bilder nebeneinander Platz finden müssen. Das Rechtsklickmenü am Foto enthält die Aktionen für die aktuelle Auswahl. Unter **Gespeicherte Filter** kannst du wiederkehrende Foto- und Prüfsuchen benennen und erneut aufrufen.

Ist ein Original nicht erreichbar, lädt der Vergleich für dieses Bild eine Vorschau. Das andere Foto bleibt nutzbar. Mit **Original erneut laden** versuchst du es für das betroffene Bild erneut.

![Zwei Originalfotos von Grace Hopper im Vergleich mit getrenntem Zoom und optionaler Kopplung](docs/screenshots/photo-comparison.webp)

[Fotovergleich im schmalen Fenster](docs/screenshots/photo-comparison-compact.webp)

Mit **Fotos auswählen** markierst du Fotos für ein Album. Ein Umschalt-Klick markiert den Bereich seit dem letzten Klick. Über den Pfeil am einzelnen Foto kannst du es ansehen und danach mit deiner Auswahl weiterarbeiten. **Auswahl aufheben** leert die Markierungen. Unter **Mehr** markiert **Bisher gezeigte N wählen** die bereits geladenen Fotos. **Alle N Treffer wählen** markiert alle Treffer der Suche oder des Filters, auch wenn sie noch nicht angezeigt werden. Bei mehr als 2.000 Treffern wählt der Button die ersten 2.000 (**Ersten 2.000 Treffer wählen**). Mit **Abbrechen** stoppst du das Laden und behältst deine bisherige Auswahl. Die Zahl N steht jeweils im Button.

Markiere Lieblingsfotos mit dem **Herz** unten rechts am Foto oder in der Galerie mit **Favorit**. In der Galerie setzt oder entfernst du das Herz auch mit der Taste **F**. Für mehrere Fotos wählst du in der Fotoauswahl **Zu Favoriten** oder **Aus Favoriten**, alternativ im Rechtsklickmenü. Die Schaltfläche **Favoriten** neben **Alben** zeigt nur deine Favoriten. Du kannst sie mit Suche, Personen, Ordnern, Zeitraum und Alben kombinieren und unter **Gespeicherte Filter** sichern. Auch im Personenprofil, auf der Karte und bei der Suche mit Bild oder nach Inhalt kannst du dich auf Favoriten beschränken. Favoriten gelten nur für deine eigene Bibliothek und werden nicht mit einer gemeinsamen Bibliothek abgeglichen.

![Bilder mit aktivem Filter Favoriten und Herzen an den markierten Fotos](docs/screenshots/photo-favorites.webp)

[Favoritenfilter im schmalen Fenster](docs/screenshots/photo-favorites-compact.webp)

Beim Entfernen zeigt dir Face Manager den Umfang der Änderung. **Aus Album entfernen** löst die Verknüpfung zum geöffneten Album. **Aus Bibliothek entfernen** entfernt das Foto und seine Zuordnungen aus Face Manager. Die Originaldatei bleibt am Speicherort.

![Bestätigung für das Entfernen eines ausgewählten Fotos aus einem Album](docs/screenshots/album-remove-confirmation.webp)

Unter **Sucharten → Mit Bild suchen** kannst du zum Beispiel einen Ausschnitt aus einem Chat auswählen und ihn mit ähnlichen Fotos aus deiner Bibliothek vergleichen. In der Galerie startest du mit **Ähnliche Fotos** direkt vom geöffneten Bild aus. Die optionale Bildanalyse speichert ihre Ergebnisse auf deinem Gerät und arbeitet im Hintergrund. Du kannst bereits erfasste Fotos durchsuchen und den Index unter **Daten und Wartung** verwalten. Face Manager zeigt zuerst die 24 ähnlichsten Fotos. Mit **Weitere Treffer anzeigen** blendest du bis zu 200 Treffer ein, und **Alle … Treffer in Bilder öffnen** übernimmt sie in **Bilder**.

Unter **Sucharten → Fotos nach Inhalt suchen** findest du Fotos anhand von Begriffen. Mit **Modell herunterladen und installieren** lädt Face Manager das einmalig benötigte Paket von GitHub. Falls der direkte Download nicht klappt, kannst du unter **Modellpaket manuell installieren** das passende ZIP separat herunterladen und anschließend auf dem Rechner ohne Internetverbindung installieren. Aktiviere danach die Inhaltssuche. Face Manager wertet deine Fotos lokal aus. Unter **Modell reparieren** kannst du das geprüfte Paket erneut installieren. Während der Vorbereitung siehst du, wie viele Fotos im Suchbereich bereits erfasst sind. Die Treffer sind nach Übereinstimmung sortiert. Mit **Weitere Treffer anzeigen** siehst du bis zu 200 passende Fotos.

Der **Suchbereich** zeigt Album, Personen, Aufnahmezeitraum und Favoriten, die bei der Suche berücksichtigt werden. Kann die Bild- oder Inhaltssuche einen anderen aktiven Filter nicht übernehmen, etwa den Dateinamen oder einen Kartenausschnitt, nennt sie ihn und fragt vorher, in welchem Bereich du suchen möchtest.

Beim Einrichten eines Modells zeigt **In Aktivitäten ansehen** die Übertragung und anschließend die Prüfung und Installation. Eine Prozentzahl erscheint nur, wenn der Umfang der Übertragung bekannt ist. Die Aktivität führt zurück zur jeweiligen Modellsuche oder zu **Einstellungen → Daten und Wartung → Modelle**. Du kannst innerhalb der App weiterarbeiten. Das Schließen der App kann die Übertragung unterbrechen.

Unter **Aktivitäten → Fotoindizes** siehst du den Fortschritt beider Suchen, die aktuelle Phase und den Grund, falls eine Suche wartet. Du kannst den Aufbau der Indizes vorübergehend beschleunigen. Suchst du von einem noch nicht vorbereiteten Foto aus nach ähnlichen Bildern, bereitet Face Manager dieses Ausgangsfoto mit Vorrang vor.

Mit **Bei Inaktivität automatisch beschleunigen** gibst du Hintergrundaufgaben nach 90 Sekunden ohne Eingabe in Face Manager mehr Rechenleistung. Bei der nächsten Eingabe plant die App neue Arbeit wieder mit dem normalen Umfang. Sie berücksichtigt dabei die verfügbaren Prozessorkerne und den freien Arbeitsspeicher.

![Fotobibliothek mit der Suche nach Porträt und den passenden Fotos](docs/screenshots/photo-library.webp)

![Schmale Fotobibliothek mit Fotosuche und geschlossenem Filtermenü](docs/screenshots/photo-library-compact.webp)

![Bildvergleich zwischen einem mitgebrachten Ausschnitt und dem Original in der Fotobibliothek](docs/screenshots/visual-photo-search.webp)

[Bildvergleich im schmalen Fenster](docs/screenshots/visual-photo-search-compact.webp)

![Inhaltssuche nach Felsbögen in der Wüste mit passenden Nationalparkfotos](docs/screenshots/semantic-photo-search.webp)

[Inhaltssuche im schmalen Fenster](docs/screenshots/semantic-photo-search-compact.webp)

![Importdialog mit ausgewählten Bilderordnern](docs/screenshots/import-sources.webp)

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

Unter **Personen** findest du die bereits benannten Personen. **Gesichter prüfen** öffnet die verfügbaren Vorschläge oder die offenen Gesichtsgruppen ohne Namen. Eine Gesichtsgruppe sind Gesichter, die Face Manager als ähnlich erkannt hat. Oben stehen **Personenverzeichnis**, **Vorschläge**, **Ohne Namen** und **Aussortiert**; seltener gebrauchte Bereiche wie **Mögliche Fehler**, **Alle Zuordnungen** und **Abgleich prüfen** findest du unter **Mehr**. Ist einer davon geöffnet, steht er markiert neben **Mehr**. Ein **?** neben einem Begriff erklärt ihn in einem Satz; **Esc** schließt die Erklärung wieder. Über **Aktivitäten → Neue Gesichter prüfen** gelangst du direkt zu den offenen Gruppen eines Imports. Neue Gesichter sind markiert und lassen sich gezielt auswählen. Über **Alle offenen** erreichst du die übrigen Gruppen.

<details>
<summary>Personenverzeichnis, Profil und Verwaltung</summary>

Suche eine Person nach Namen und öffne ihr Profil. Über **Sortieren nach** ordnest du die Personen nach **Name** oder **Anzahl Gesichter**. Auf **Gesichter prüfen** steht die Zahl der offenen Gruppen. Im Profil öffnet **In Bilder anzeigen** die Fotos dieser Person unter **Bilder**. Oben wechselst du zwischen **Fotos**, **Vorschläge**, **Zu prüfen**, **Unsicherste zuerst** und **Gesichter korrigieren**. Unter **Fotos** und **Gesichter korrigieren** siehst du eine Vorschau für diese Person. **Passende Gesichter** führt zu noch unbenannten Aufnahmen, die du zuordnen kannst. **Mögliche Fehler** zeigt Hinweise zu Gesichtern, die bereits im Profil sind und sich zu prüfen lohnen; **Alles zu prüfen** öffnet die vollständige Liste. **Passt das Gesicht?** nennt, wie viele ganze Gruppen oder Gesichter eher zu einer anderen Person passen könnten, und öffnet **Unsicherste zuerst**. Öffne einen Ausschnitt für den jeweiligen Vorschlag oder Hinweis. Ist das Fotofenster schmal und niedrig, klappst du die Vorschau über **Vorschläge und mögliche Fehler** auf. **Alle Personen** führt zur Übersicht mit deinem Suchfilter. Über **Personen** in der Hauptnavigation öffnest du die Übersicht direkt ohne Filter. Mit den Verlaufspfeilen kannst du zu vorherigen Ansichten zurück- und wieder vorwärtsgehen.

Unter **Person verwalten** pflegst du **Vorname** (mit Zweitnamen), **Nachname** und **Spitzname**, führst die Person mit einem anderen Eintrag zusammen oder entfernst sie aus dem Verzeichnis. Vor dem Zusammenführen oder Entfernen siehst du, wohin die zugeordneten Gesichter wechseln.

Face Manager zeigt überall einen kurzen Namen: den Spitznamen, sonst den ersten Vornamen ohne Zweitnamen. Gibt es den Vornamen mehrfach, kommt nur so viel vom Nachnamen dazu, wie zur Unterscheidung nötig ist, zum Beispiel „Anna M.“ und „Anna S.“. Den vollständigen Namen siehst du im Profil, in Auswahllisten und als Hinweis beim Zeigen auf den Namen. Beim ersten Start teilt Face Manager vorhandene Namen automatisch in Vor- und Nachname auf. Konnte das nicht sicher erkannt werden, etwa bei Zweit- oder Doppelnamen ohne Bindestrich, markiert die Übersicht die Person mit **Namensteile prüfen**. Namen, die du selbst eingibst, etwa „Tante Berta“, markiert Face Manager nicht. Die Markierung gibt es nur für automatisch aufgeteilte Namen.

![Personenverzeichnis mit den Kurznamen Eileen und Grace, den vollständigen Namen darunter und dem Hinweis Namensteile prüfen](docs/screenshots/people-directory.webp)

![Profil von Eileen Collins mit den Karten Passende Gesichter, Mögliche Fehler und Passt das Gesicht?, dem Reiter Unsicherste zuerst und ihren Fotos](docs/screenshots/people-profile.webp)

[Personenprofil im schmalen Fenster mit den drei Übersichtskarten](docs/screenshots/people-profile-compact.webp)

![Person verwalten mit Vorname, Nachname, Spitzname, vollständigem Namen und der Vorschau Angezeigt als Ellie](docs/screenshots/people-management.webp)

</details>

<details>
<summary>Vorschläge</summary>

**Pro Person** fasst alle passenden unbenannten Gesichter einer Person auf einer Karte zusammen, auch einzelne Gesichter und Kleinstgruppen, etwa „120 Gesichter in 40 Gruppen sehen aus wie Anna“. Alles ist vorausgewählt. Wähle Unpassendes per Klick oder Leertaste ab; **X** wählt die ganze Gruppe ab, **J** und **K** springen zur nächsten oder vorigen Gruppe. Mit **Enter** oder der Hauptschaltfläche, etwa **Alle 120 Gesichter „Anna“ zuordnen**, ordnest du alle vorgeschlagenen Gesichter in einem Schritt zu, auch in Gruppen, die noch nicht geladen sind. Hast du viele der ausgewählten Gesichter noch nicht gesehen (ab 50 Gesichtern oder, ab mindestens 5 Gesichtern, einem Zehntel der Auswahl), fragt Face Manager vorher nach, wie viele Gesichter du noch nicht gesehen hast: **Nur gesehene zuordnen** übernimmt nur Gesichter, deren Vorschau bereits sichtbar war, **Alle N zuordnen** übernimmt alles, **Zurück** oder Esc bricht ab. Abgewählte Gesichter bleiben außen vor. Sehr große Zuordnungen speichert Face Manager in mehreren Teilen; im Änderungsverlauf stehen sie trotzdem als ein Schritt und lassen sich auf einmal rückgängig machen, bis 50.000 Gesichter je Schritt. Mit **Zu den Gesichtern** springst du per Tastatur direkt zur ersten Gruppe. Danach erscheint die nächste Person. Weitere Gruppen laden beim Scrollen oder über **Weitere Gruppen laden**. **Nicht diese Person** sorgt dafür, dass die abgewählten Gesichter dieser Person nicht erneut vorgeschlagen werden. Das gilt dauerhaft und steht nicht im Änderungsverlauf. Im Profil der Person nimmst du es unter **Abgelehnte Vorschläge** mit **Wieder vorschlagen** zurück. Nach einem Neustart stehen die zuletzt berechneten Vorschläge sofort bereit, solange sich an der Bibliothek nichts geändert hat. Solange Face Manager die Vorschläge noch berechnet, kannst du unter **Einzelne Gruppen** weiterarbeiten. Arbeitest du dort schon, bleibt die Ansicht stehen; der Hinweis „Pro Person ist jetzt bereit“ wechselt mit **Anzeigen**.

Unter **Einzelne Gruppen** findest du mit **Person suchen** Vorschläge nach Vor-, Nach- oder Spitzname. Über **Sortierung** ordnest du die Personen von **A–Z** oder **Z–A**. Die Suche erfasst auch Vorschläge, die weiter unten in der Liste stehen.

Öffne einen Vorschlag, um die Gesichter mit bereits bestätigten Fotos zu vergleichen. Die Ansicht zeigt, wie viele Gesichter geladen und markiert sind. Lädt ein Foto noch, kannst du mit **Geladene Gesichter auswählen** bereits die verfügbaren Gesichter prüfen und zuordnen. Weitere Gesichter bleiben unter **Ohne Namen**. Unter **Weitere Aktionen** kannst du die Gesichtsgruppe öffnen oder den Vorschlag verwerfen.

Mit **Mehrere auswählen** kannst du gut belegte Gruppenvorschläge gemeinsam bestätigen. Über **Vorschläge auswählen** öffnest du die Sammelauswahl für eine Person. **Alle verfügbaren Empfehlungen markieren** wählt die angezeigten Empfehlungen aus, deren Vorschauen bereits geladen sind. Du kannst einzelne Gesichter abwählen oder **Weitere Personenvorschläge anzeigen**. Bei einem Widerspruch führt **Ersten Widerspruch anzeigen** in der Sammel- und Einzelansicht zum ersten betroffenen Ausschnitt. Sobald du den Widerspruch in der Auswahl aufgelöst hast, kannst du die übrigen Gesichter zuordnen. Hinweise zu einzelnen ähnlichen Gesichtern prüfst du im Detail. Bei der manuellen Zuordnung kannst du durch alle vorhandenen Personennamen scrollen oder die Liste durch Tippen filtern. Nach der ersten Namensvergabe führt **Weitere passende Gesichter prüfen** zurück zu den Vorschlägen. Bestätigte Vorschläge kannst du über den lokalen Änderungsverlauf rückgängig machen.

Ein laufender Import lässt gültige Vorschläge bedienbar. Nach einer Bestätigung kannst du direkt den nächsten gültigen Vorschlag prüfen. Face Manager bündelt aufeinanderfolgende Zuordnungen für die Aktualisierung der Gesichtsgruppen. Die Vorschlagsliste aktualisiert sich im Hintergrund und zeigt bei einer vorübergehenden Sperre den Grund an.

Unter **Aktivitäten → Verarbeitete Gesichter prüfen** kannst du schon während des Imports die verfügbaren Ausschnitte ansehen, einzelne Gesichter markieren und einem Namen zuordnen. **Liste aktualisieren** holt weitere verarbeitete Gesichter, ohne sie zu markieren. Nach dem Import führt **Neue Gesichter prüfen** zur Prüfung der Gruppen.

![Vorschläge mit dem Umschalter Pro Person und Einzelne Gruppen sowie den Vorschlägen für Eileen und Grace](docs/screenshots/people-review.webp)

[Einzelne Gruppen im schmalen Fenster](docs/screenshots/people-suggestions-compact.webp)

![Karte Pro Person mit 74 vorausgewählten Gesichtern in 44 Gruppen, die wie Eileen aussehen, dem Link Zu den Gesichtern und der Schaltfläche Alle 74 Gesichter „Eileen“ zuordnen](docs/screenshots/people-suggestion-batch.webp)

[Karte Pro Person im schmalen Fenster](docs/screenshots/people-suggestion-batch-compact.webp)

![Rückfrage in „Pro Person“: 65 von 74 Gesichtern noch nicht gesehen, mit den Wahlmöglichkeiten „Nur gesehene zuordnen“, „Alle zuordnen“ und „Zurück“](docs/screenshots/people-suggestion-batch-confirm.webp)

![Detailansicht eines Personenvorschlags mit Gesichtsauswahl und Vergleichsfotos](docs/screenshots/people-suggestion-detail.webp)

</details>

<details>
<summary>Ohne Namen</summary>

Öffne eine Gruppe und markiere die passenden Gesichter. Ohne Markierung gilt der Name für die ganze Gruppe. Bei mehr als 200 Gesichtern fragt Face Manager vorher unter **Ganze Gruppe zuordnen?** nach. Gehören alle Gesichter zur selben Person, wähle **Ganze Gruppe auswählen**. Über **Aus der Auswahl nehmen** entfernst du markierte Gesichter aus der Gruppe oder legst sie als unbekannt oder „kein Gesicht“ ab. In schmalen Fenstern kehrst du mit **Zur Gruppenliste** zur Auswahl zurück.

Über **Reihenfolge** und **Größe** ordnest du die Liste nach der Anzahl der Gesichter oder zeigst nur Gruppen einer bestimmten Größe, etwa einzelne Gesichter. Mit den Häkchen vor den Gruppen oder per Schaltfläche für alle sichtbaren Gruppen wählst du mehrere Gruppen aus und ordnest sie gemeinsam einer Person zu oder sortierst sie als **Unbekannt** oder **Fehlerkennung** aus. Die Suche findet auch Gruppen, für die eine Person vorgeschlagen wird. Gilt der Vorschlag für genau die markierten Gesichter einer geöffneten Gruppe, zeigt das Namensfeld „Vermutlich: Name – Enter übernimmt“. Passt beim Tippen genau eine vorhandene Person, übernimmt Enter ihren Namen ins Feld, ein weiteres Enter ordnet zu. Enter legt im Namensfeld nie eine neue Person an; dafür gibt es die eigene Schaltfläche. Zuletzt benutzte Personen stehen in der Namensauswahl oben. Ist ein Prüfbereich leer, geht es automatisch zum nächsten weiter. Nach dem Zuordnen springt die Auswahl zur nächsten Gruppe und **Ganze Gruppe auswählen** ist direkt bereit. In der Erfolgsmeldung nimmst du die Änderung mit **Zuordnung rückgängig** oder Strg+Z zurück.

![Gesichtsprüfung im Bereich Ohne Namen mit Erfolgsmeldung und Zuordnung rückgängig, Reihenfolge, Größenfilter und zwei angehakten Gruppen zur gemeinsamen Zuordnung](docs/screenshots/people-unnamed.webp)

![Nach Größe sortierte und auf 4 bis 10 Gesichter gefilterte Gruppenliste mit Häkchen im schmalen Fenster](docs/screenshots/people-unnamed-list-compact.webp)

![Geöffnete Gesichtsgruppe im schmalen Fenster mit allen Gesichtern markiert, Personensuche, dem Vorschlag „Das ist Eileen“ mit „Enter übernimmt“ und Rückkehr zur Gruppenliste](docs/screenshots/people-review-compact.webp)

![Gesichtsprüfung eines Imports mit zwei markierten neuen und drei älteren Gesichtern in derselben Gruppe](docs/screenshots/people-import-review.webp)

![Dieselbe Gesichtsprüfung im verkleinerten Desktopfenster mit sichtbarem Importfilter und Bestätigungsbutton](docs/screenshots/people-import-review-narrow.webp)

</details>

<details>
<summary>Bestehende Zuordnungen korrigieren</summary>

Öffne im Profil **Gesichter korrigieren**, um die Gesichter dieser Person auszuwählen. Im allgemeinen Prüfbereich öffnet **Alle Zuordnungen** die Übersicht nach Personen und Gruppen. **Alle Zuordnungen**, **Mögliche Fehler** und **Abgleich prüfen** stehen unter **Mehr**. Markiere falsch zugeordnete Gesichter und weise sie einer anderen Person zu. Über die weiteren Aktionen kannst du die markierten Gesichter auch wieder zur Prüfung vorlegen.

**Unsicherste zuerst** im Profil sortiert alle Gesichter einer Person von „passt am wenigsten“ bis „passt am besten“ und nennt zu jedem den Grund, etwa „Ähnelt eher …“. Passt eine ganze Gruppe nicht zur Person, steht sie oben im Abschnitt **Gruppen, die nicht zu … passen** mit Vorschaubildern, Gesichterzahl und – falls Face Manager eine kennt – der wahrscheinlichen Person („Wohl …“). Du verschiebst die ganze Gruppe zum Vorschlag, wählst mit **Andere Person …** eine andere Person oder legst sie mit **Aus … entfernen** unter „Ohne Namen“ ab. **Gesichter ansehen** zeigt alle Gesichter der Gruppe, damit du einzelne vorher abwählen kannst. Face Manager findet solche Gruppen auch, wenn sie in einer gemischten Gruppe stecken. Ist die Gruppe größer als der Rest des Profils, weist Face Manager darauf hin, dass du prüfen sollst, welche Seite richtig ist. Ist für die Person noch kein Gesicht bestätigt, zeigt die Ansicht unter **Als typisch verwendet**, womit Face Manager vergleicht; mit **Das ist …**, etwa „Das ist Anna“, bestätigst du die richtige Gruppe mit einem Klick. Gesichter, die du selbst zugeordnet oder bestätigt hast, tragen die Markierung **Manuell** oder **Bestätigt** und sind nie vorausgewählt. Gibt es einen Vorschlag, verschiebt **Zu „Name“ verschieben** das Gesicht dorthin. **Andere Person …** öffnet die Personensuche, **Aus Person entfernen** legt das Gesicht unter „Ohne Namen“ ab und **Kein Gesicht** sortiert eine Fehlerkennung aus. Mit der Leertaste oder dem Kästchen markierst du mehrere Gesichter und wendest die Aktion gemeinsam an. Mit der Tastatur wechselst du mit **J** und **K** zwischen den Gesichtern, wählst mit der **Leertaste** aus, verschiebst mit **M** zum Vorschlag, entfernst mit **R** und öffnest mit **Eingabe** das Foto. Betrifft eine Aktion Gesichter, die du selbst zugeordnet hast, fragt Face Manager vorher nach. Das Gesicht verschwindet sofort aus der Liste; über **Rückgängig** oder den Änderungsverlauf holst du es zurück. Solange Face Manager die Reihenfolge noch berechnet, steht dort „Die Reihenfolge wird berechnet …“ oder „Die Reihenfolge wird noch berechnet …“.

![Unsicherste Gesichter zuerst für Eileen mit dem Abschnitt Gruppen, die nicht zu Eileen passen, der wahrscheinlichen Person Grace und den Schaltflächen zum Verschieben](docs/screenshots/people-outliers.webp)

[Unsicherste zuerst im schmalen Fenster](docs/screenshots/people-outliers-compact.webp)

Unter **Mehr → Mögliche Fehler** siehst du mögliche Widersprüche, die Face Manager in ruhigen Momenten lokal prüft. Dazu gehören zwei getrennte Gesichtsausschnitte derselben Person auf einem Foto, ungewöhnliche Ähnlichkeiten oder Abweichungen und frühere Aussortierungen aus Sicherungen. Wähle in **Person suchen** einen Namen aus, um alle möglichen Fehler dieser Person zu öffnen. Die Gesamtliste kannst du über **Sortierung** nach Person ordnen. Im Profil führt **Zu prüfen** ebenfalls dorthin. Unter **Gesichter im Profil** kannst du eindeutige Aufnahmen als Referenz bestätigen oder Gesichter aus mehreren Gruppen gemeinsam korrigieren. Öffne das jeweilige Foto für den Zusammenhang, markiere die betroffenen Gesichter und entscheide über das Ziel. **Zu „Ohne Namen“ verschieben** hält sie für die spätere Benennung sichtbar. **Als unbekannt aussortieren** verschiebt sie ins Archiv.

Referenzen mit Brille, aus verschiedenen Blickwinkeln oder aus unterschiedlichen Jahren helfen, das Profil bei späteren Prüfungen einzuordnen.

Die Übersicht zeigt, wenn weitere Prüfbereiche ausstehen oder nur ein Teil des Vergleichs möglich war. Die Ausschnitte öffnen die Originalfotos. Wenn du von einem Foto aus prüfst, bleiben die Vergleichsgesichter sichtbar. Auswählbar ist das Gesicht, über das du den Hinweis geöffnet hast. **Zuordnung als Referenz bestätigen** speichert die ausgewählte Zuordnung als Beleg für spätere Prüfungen. **Hinweis ausblenden** blendet die Karte aus. Nach einer Korrektur oder Bestätigung findest du **Rückgängig** direkt bei der Rückmeldung.

![Ungewöhnliche Gesichtsgruppe im Profilreiter Zu prüfen mit Vergleichsgesichtern und einem markierten Gesicht zur Korrektur](docs/screenshots/people-assignment-review.webp)

Mit **Profilaufnahmen vergleichen** kannst du unterschiedliche Teilgruppen desselben Personenprofils gegenüberstellen. Die Ansicht zeigt die Zahl der Gesichter und Beispielausschnitte zu beiden Teilgruppen. Öffne die Originalfotos, um Blickwinkel, Alter oder Aufnahmesituation zu vergleichen. Mit **Gesichter auswählen** markierst du einzelne Gesichter aus beiden Teilgruppen zur Bestätigung oder Korrektur, wenn der Änderungsverlauf verfügbar ist. Vom Personenprofil kehrst du mit Zurück zum geöffneten Vergleich zurück.

![Zwei Teilgruppen desselben Personenprofils mit gleichwertigen Bildvorschauen und Gruppengrößen](docs/screenshots/people-profile-comparison.webp)

[Profilvergleich im schmalen Fenster](docs/screenshots/people-profile-comparison-compact.webp)

Mit **Unbenannte Gruppen prüfen** kannst du Zweiergruppen mit wenig Vergleichsmaterial und getrennte Ausschnitte desselben Fotos oder einer exakten Kopie einblenden. Öffne die Originalfotos. Bei einem Hinweis auf wenig Vergleichsmaterial kannst du beide Gesichter auswählen und die Gruppe bestätigen oder in zwei Einzelgesichter trennen. Beide Entscheidungen lassen sich rückgängig machen. **Hinweis ausblenden** ist auch ohne Auswahl möglich.

![Schmale Prüfungsansicht für eine unbenannte Zweiergruppe mit zwei ausgewählten Gesichtsausschnitten](docs/screenshots/people-weak-pair-review.webp)

Direkt im Foto findest du in den **Bilddetails** neben der Person **Zuordnung prüfen**. Unter **Frühere Aussortierung** kannst du eine ältere Sicherung zum Vergleich hinzufügen. Wenn die Bibliothek den lokalen Änderungsverlauf unterstützt, kannst du bestätigte Gesichtskorrekturen rückgängig machen.

![Korrekturansicht von Eileen mit den Karten Passende Gesichter, Mögliche Fehler und Passt das Gesicht? über den zugeordneten Gesichtern](docs/screenshots/people-corrections.webp)

![Korrekturübersicht mit der Suche nach Personen, den Gesichtsgruppen von Eileen und den Gesichtern der geöffneten Gruppe](docs/screenshots/people-correction-overview.webp)

</details>

<details>
<summary>Aussortiert</summary>

Öffne **Unbekannte Personen** für aussortierte Gesichter oder **Keine Gesichter** für Fehlerkennungen. Mit **Erneut prüfen** legst du ausgewählte Treffer wieder unter **Ohne Namen** vor.

![Übersicht der Kategorien unter Aussortiert](docs/screenshots/people-archive.webp)

![Kategorie Unbekannte Personen mit aussortierten Gesichtern](docs/screenshots/people-archive-unknown.webp)

![Kategorie Keine Gesichter mit aussortierten Fehlerkennungen](docs/screenshots/people-archive-not-face.webp)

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

Fehlt ein Gesicht, öffne das Foto und wähle **Gesicht markieren**. Ziehe einen Rahmen auf oder wähle **Zwei Ecken antippen**. Wähle danach die passende Person.

![Ein manuell gesetzter Rahmen um das Gesicht von Eileen Collins](docs/screenshots/manual-face-marking.webp)

</details>

Die Beispielporträts stammen von der NASA und der U.S. Navy. [NASA-Porträt in scikit-image](https://scikit-image.org/docs/stable/api/skimage.data.html#skimage.data.astronaut) · [Grace Hopper in den Matplotlib-Beispieldaten](https://github.com/matplotlib/matplotlib/blob/main/lib/matplotlib/mpl-data/sample_data/grace_hopper.jpg)

</details>

<details>
<summary>Dateinamen</summary>

Unter **Einstellungen → Dateinamen** legst du fest, welcher Name in die Dateinamen kommt: **Vollständiger Name**, **Vorname** oder **Spitzname, sonst Vorname**. So kannst du vollständige Namen pflegen und trotzdem kurze Dateinamen wie „IMG_1234 Anna, Tom.jpg“ erhalten. Sind zwei Personen mit gleichem Vornamen auf einem Foto, ergänzt Face Manager den Anfang des Nachnamens. Wechselst du die Namensform, ersetzt die nächste Umbenennung den früher angehängten Namensblock, statt einen zweiten anzuhängen. Das gilt auch für Dateien, die eine ältere Version benannt hat, etwa mit „und“ zwischen den Namen, einem Unterstrich als Trennzeichen oder einer Person, die nicht mehr im Foto ist. Nur Namen, die du inzwischen geändert hast, erkennt Face Manager in älteren Dateinamen nicht mehr; die Vorschau zeigt das vor dem Umbenennen.

![Einstellungen für Dateinamen mit der Auswahl Welcher Name und der Vorschau Sommerurlaub Anna, Tom](docs/screenshots/settings-filenames.webp)

[Namensform für Dateinamen im schmalen Fenster](docs/screenshots/settings-filenames-compact.webp)

Unter **Dateinamen** markierst du Dateien über das Kontrollkästchen oder den Dateinamen. **Diese Seite auswählen** ergänzt die Markierungen der aktuellen Seite. **Umbenennung prüfen** zeigt den aktuellen und den vorgesehenen Namen. Die letzte Schaltfläche nennt die Zahl der Dateien, die umbenannt werden. Deine Markierungen bleiben erhalten, wenn du die Treffer anders sortierst oder die Seitengröße änderst. Beim Wechsel zu anderen Filtern meldet Face Manager, wenn es die Auswahl zurücksetzt.
Nach einem Abbruch prüft Face Manager offene Umbenennungen. Unter **Unterbrochene Umbenennungen** kannst du die betroffenen Pfade kopieren und die Prüfung erneut starten.
Unter **Umbenennungen aus einer Sicherung** findest du Pfade aus fremden Bibliothekssicherungen zur manuellen Prüfung. Du kannst die Bibliothek währenddessen weiterverwenden.

Falls Face Manager den Status unterbrochener Umbenennungen nicht laden kann, versuche es mit **Status erneut laden**.

![Dateiliste mit der Namensform Vorname, vorgeschlagenen Namen wie Porträt-118 Grace.jpg und zwei markierten Dateien](docs/screenshots/filenames.webp)

</details>

<details>
<summary>Fotokarte, Reiseverlauf und Alben</summary>

### Fotos eines Ortes aus einem bestimmten Jahr ansehen

Öffne ein Foto mit Aufnahmeort und wähle **Auf Karte zeigen**. **Verlauf dieser Auswahl** behält den sichtbaren Bereich bei. **Reisen um den Aufnahmetag** sucht im passenden Zeitraum auch außerhalb des Aufnahmeorts. **Zurück zum Foto** bringt dich zur ursprünglichen Galerieansicht. Wenn du ein Album auf der Karte geöffnet hast, führt **Zurück zum Album** wieder zu seiner Auswahl unter „Bilder“.

![Vom Foto geöffnete Karte mit Aufnahmeort, Datum und den Aktionen für Verlauf, Reisen und Rückkehr zum Foto](docs/screenshots/photo-map-from-gallery.webp)

Öffne **Karte → Standorte** und suche über **Ort suchen** nach einem Aufnahmeort. Wähle ein Jahr beim gewünschten Ort, um Ort und Aufnahmejahr gemeinsam zu filtern. Unter **Zeitraum** kannst du auch alle Fotos eines Aufnahmejahrs anzeigen oder eigene Daten eingeben.

![Fotoort bei Moab in der Ortssuche mit Aufnahmejahren 2025, 2024 und 2023](docs/screenshots/photo-map-place-years.webp)

Die Auswahlzeile oberhalb der Karte zeigt Trefferzahl und Filter. Unter **Standorte** folgen die Fotos dem sichtbaren Kartenausschnitt, bis du einen festen Bereich auswählst. Die Fotoliste neben der Karte lädt beim Scrollen automatisch nach. **Fotos ansehen** öffnet die Treffer der Auswahl als Galerie, in der die Liste ebenfalls beim Scrollen weiterlädt. Mit **Sichtbaren Bereich wählen** übernimmst du den aktuellen Ausschnitt. Über **Bereich wählen** kannst du ein eigenes Rechteck zeichnen. Mit **Fotoorte auf Karte zeigen** zentrierst du die Karte auf die Fotoauswahl. In kleinen Fenstern wechselt die Ansicht dabei zur Karte, wo du mit der Tastatur weiterarbeiten kannst. **Verlauf dieser Auswahl** öffnet den Verlauf für denselben Bereich und Zeitraum. Mit **Favoriten** zeigt die Karte nur deine Favoriten an. Das gilt auch für Fotoorte, den Verlauf und Fotobücher aus dieser Auswahl.

![Drei Fotos aus Moab im Jahr 2025 mit Ortsfilter, Jahresfilter und der Schaltfläche Verlauf dieser Auswahl](docs/screenshots/photo-map-place-selection.webp)

### Wiederkehrende Stopps und einzelne Reisen finden

**Verlauf** ordnet die Stopps nach Aufnahmezeit. Eine Markierung mit **×3** steht beispielsweise für drei Stopps am selben Kartenausschnitt. Öffne die Markierung und wähle in der Liste den gewünschten Besuch nach Datum. **Zur Stoppliste** bringt dich zurück zur Auswahl. Für kurze Wege gibt es unter **Stoppabstand** die Option **Stadt und Spaziergang**. Fotos ohne Standort, die zeitlich zu einem Stopp passen, sind gekennzeichnet und lassen sich ausblenden.

![Drei Besuche bei Moab als gemeinsame Kartenmarkierung mit Aufnahmezeiten in der Stoppliste](docs/screenshots/photo-map-repeat-stops.webp)

![Ausgewählter Stopp bei Moab mit drei Fotos und Zurück-Schaltfläche zur Stoppliste](docs/screenshots/photo-map-stop-photos.webp)

Öffne **Reisen entdecken**, um eine Reise nach Ort und Datum auszuwählen. Bei vielen Vorschlägen helfen **Reisen suchen**, **Reisejahr** und **Reihenfolge**. Ortssuche und Reisejahr lassen sich kombinieren. Die ausgewählte Reise zeigt ihren Zeitraum, die Reihenfolge der Stopps und die Luftlinie zwischen verbundenen Stopps. Auf dem Laptop stehen die Karte und die Stoppliste nebeneinander, sobald das Fenster genug Platz bietet. In schmalen Fenstern wechselst du über **Karte** und **Stopps** zwischen beiden Ansichten. **Zurück zu den Reisen** öffnet wieder die Vorschläge. Du kannst einen Reisetag wählen und bei Bedarf An- oder Rückreise einbeziehen. **Route einpassen** bringt alle Stopps wieder ins Blickfeld. Über **Reisealbum erstellen** speicherst du die Auswahl und kannst anschließend das Album oder sein Fotobuch öffnen. Du findest das Reisealbum später in **Bilder → Alben** oder unter **Album** in der Karte. Mit **Zum Album hinzufügen** sammelst du weitere Fotos aus Galerie oder Karte.

![Ausgewählte Reise mit Zeitraum, Route und chronologischen Stopps](docs/screenshots/photo-map-selected-journey.webp)

![Reise vom Grand Canyon nach Moab im Laptopfenster mit Karte und Stoppliste nebeneinander](docs/screenshots/photo-map-selected-journey-laptop.webp)

![Ausgewählte Reise in einem schmalen Fenster mit Reiseübersicht und Stoppfolge](docs/screenshots/photo-map-selected-journey-compact.webp)

![Reisealbum „Nationalparks im Westen“ in Bilder mit der Schaltfläche „Auf Karte zeigen“](docs/screenshots/travel-album.webp)

Für ein leeres Album wählst du **Bilder → Alben → Neues Album**. Gib einen Namen ein und bestätige mit **Album erstellen**. Mit **Schließen** oder **Esc** kehrst du zu derselben Stelle in der Albenliste zurück. Nach dem Anlegen oder Ergänzen eines Albums öffnet **Album anzeigen** in der Meldung direkt dieses Album.

![Dialog zum Anlegen des Albums „Meine Favoriten“ mit ausgewähltem Namensfeld](docs/screenshots/album-erstellen.webp)

![Dialog zum Anlegen eines Albums in einem schmalen Fenster](docs/screenshots/album-erstellen-kompakt.webp)

### Karte in einem kleinen Fenster oder mit mehr Details nutzen

In kleinen Fenstern wechselst du zwischen **Karte** und **Fotos** oder **Stopps**. **Kartenfilter** bündelt die Orts- und Zeitraumfilter. Unter **Auswahl** findest du Aktionen wie **Verlauf dieser Auswahl**, **Reisealbum erstellen** und **Fotobuchbild gestalten**.

![Fotokarte im schmalen Fenster mit Kartenansicht, Fotoansicht und Kartenfilter](docs/screenshots/photo-map-compact.webp)

![Fotoansicht der Kompaktkarte mit Aufnahmen aus dem Kartenausschnitt](docs/screenshots/photo-map-compact-photos.webp)

Unter **Karte positionieren** kannst du ein Land auf der Karte anzeigen. In einem kleinen Fenster findest du dort auch **Kartenausschnitt**. Die Positionswahl lässt einen fest gewählten Filterbereich bestehen.

Die Offline-Übersicht gibt es unter **Kartendarstellung** in den Stilen **Standard**, **Landschaft** und **Satellit**. Aktiviere dort **Kartendetails online**, um beim Zoomen Straßen, Gebäude und feinere Gelände- oder Satellitenbilder zu laden. Zoome mit **+**, per Doppelklick, mit **Strg und Mausrad** über der Karte oder auf dem Touchscreen mit zwei Fingern. Außerhalb der Karte ändert **Strg und Mausrad** die Ansichtsgröße. **Strg+0** setzt die Ansichtsgröße zurück. Die Satellitendetails haben eine Auflösung von etwa zehn Metern pro Pixel. Die Straßenkarte zeigt je nach Maßstab zuerst Hauptstraßen, danach kleinere Straßen und beim Heranzoomen auch Wege, Straßennamen und Gebäudekonturen.

![Offline-Satellitenansicht mit Ländernamen, Fotostandorten und NASA-Quellenangabe](docs/screenshots/satellite.webp)

</details>

<details>
<summary>Fotobuchbild gestalten</summary>

### Format und Layout wählen

Wähle in **Karte** die gewünschten Fotos oder eine Reise und klicke auf **Fotobuchbild gestalten**. In schmalen Fenstern wechselst du zwischen **Vorschau** und **Gestaltung**. Stelle unter **Format** die Maße deiner Fotobuchseite ein. Es gibt Fotobuchformate mit 28 × 21 cm und 21 × 28 cm, A4, zwei Quadratformate und **Eigene Größe** für Maße in Millimetern oder Pixeln. Wähle die Größe der Fläche, auf der das Bild im Buch stehen soll. Die Vorschau zeigt die Druckgröße, Auflösung und Pixelmaße.

Neue Entwürfe starten als einseitige Landschaftskarte mit **Sand & Salbei** in **28 × 21 cm bei 300 dpi**. Route und Stopps heben sich vom dezenten Relief ab. [Layouts und Farbwelten](docs/screenshots/photobook-layout-comparison.webp) · [Kartengrundlagen](docs/screenshots/photobook-basemap-comparison.webp) · [Druckformate](docs/screenshots/photobook-format-comparison.webp)

**Doppelseite (56 × 21 cm)** speichert die Karte als ein durchgehendes Bild mit bis zu 300 dpi. Mit **Entwurf im Album speichern** kannst du sie später mit denselben Einstellungen für die **Falzzone** weiterbearbeiten. Die App meldet Markierungen im Falzbereich. Die Hilfsfläche bleibt auf die Vorschau beschränkt.

![Doppelseite mit einstellbarer Falzzone in der Druckvorschau](docs/screenshots/photobook-spread.webp)

Unter **Layout** liefert **Karte auf einer Seite** eine einzelne Seite mit Platz für einen Titel. **Randlose Karte** füllt die gesamte Bildfläche mit der Karte. Für Reisen bietet **Karte mit Stoppliste** Platz für eine nummerierte Liste.

![Fotobuch-Editor mit Druckvorschau der Reisekarte und der Aktion PNG speichern](docs/screenshots/photobook.webp)

### Ausschnitt und Beschriftung gestalten

Wähle **Ganze Auswahl einrahmen**, um alle ausgewählten Stopps einzubeziehen. Mit **Sichtbarer Kartenausschnitt** übernimmst du den Ausschnitt aus der Karte. Unter **Ausschnitt anpassen** kannst du den Ausschnitt mit **Zoom** und den Pfeilen in der Vorschau ändern. Die Angabe unter der Vorschau zeigt, wie viele Stopps oder Fotos im Bild liegen. **Ausschnitt zurücksetzen** stellt die ursprüngliche Rahmung wieder her.

![Randlose Karte mit geöffneten Zoom- und Verschiebereglern und der Anzahl sichtbarer Fotos](docs/screenshots/photobook-crop.webp)

Unter **Darstellung** kannst du Kartenstil, Markierungen, Ortsnamen und Verbindungslinien einstellen. **Tinte & Papier** bietet eine zurückhaltende Farbwelt. Unter **Stopps beschriften** kannst du einen Stopp suchen, ihm einen eigenen Namen geben, seine Position über einen Ortsvorschlag oder Koordinaten korrigieren und ihn im Fotobuch ausblenden. Die Korrektur gilt für diesen Entwurf. Die Nummern entsprechen dem Reiseverlauf. Wenn ein Stopp ausgeblendet ist, entfallen seine angrenzenden Linien.

![Fotobuchvorschau mit eigenem Ortsnamen, ausgeblendetem Stopp und korrigierbaren Koordinaten](docs/screenshots/photobook-stop-overrides.webp)

Unter **Route gestalten** lassen sich Verkehrsmittel für einzelne Etappen eintragen. Die **Landschaft** nutzt das feinere, mitgelieferte Relief automatisch. Unter **Darstellung** kannst du es ausschalten, Straßen und Gebäude einbetten oder für den Stil **Satellit** hochauflösende Satellitendetails laden. Der Ausschnitt und die Pixelmaße der Kartenfläche bestimmen die Detailstufe. Die Vorschau entspricht der PNG-Datei und weist auf fehlende Kacheln oder die begrenzte Auflösung der Quelle hin. Die Offline-Karte bleibt als Grundlage sichtbar, wenn Kacheln fehlen. Quellenangaben stehen im Kartenbild.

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

**Aktivitäten** zeigt laufende und abgeschlossene Aufgaben wie Import, Standortprüfung und Updates. **Fotos ansehen** öffnet die bereits verfügbaren Bilder des jeweiligen Imports. Sobald die Gesichter prüfbereit sind, führt **Neue Gesichter prüfen** direkt zu ihnen. Hintergrundaufgaben wie das Ordnen von Gesichtsgruppen hältst du mit **Anhalten** an. Nur Importe brichst du mit **Abbrechen** ab. Ändert eine Zuordnung von dir eine mit **Jetzt neu ordnen** gestartete Gruppierung, steht dort „Pausiert wegen deiner Änderung – wird automatisch fortgesetzt“. Die automatische Neuordnung im Hintergrund läuft weiter und lässt Gesichter aus, die du gerade geändert hast. Übersprungene Bildformate wie HEIC und WebP stehen direkt im Importergebnis. Nicht erreichbare oder beschädigte Dateien findest du unter **Betroffene Pfade ansehen**. Dort stehen auch Fotos, deren Einlesen abgestürzt ist, und Fotos, deren Analyse Face Manager zweimal beendet hat. Sie werden übersprungen, bis du sie erneut prüfst. Sind alle betroffenen Einträge sichtbar, kannst du sie gezielt erneut prüfen. Beim Löschen aus der Historie zeigt dir die Bestätigung, ob ein Eintrag oder die gesamte Historie betroffen ist. Pausierte Importe geben ihren Platz für andere Importe frei, sobald das aktuelle Foto sicher abgeschlossen ist. Bereits hinzugefügte Fotos und offene Prüfungen bleiben beim Fortsetzen erhalten.

Verbinde oder mounte einen fehlenden Fotospeicher und wähle bei Bedarf **Jetzt erneut prüfen**. „Aktivitäten“ zeigt die laufende Prüfung. Sobald Face Manager die Originale wieder verifizieren kann, verschwindet die Warnung. Bei der Gesichtsgruppierung erscheinen die Schritte zum Speichern und Aufbereiten der Ergebnisse nach der Prüfung der Gesichter.

Bei Gesichtsvorschlägen unterscheidet **Aktivitäten**, ob die Berechnung noch wartet oder bereits läuft. Über **Vorschläge ansehen** öffnest du die passende Prüfung. Sicherungen, Wiederherstellungen und Sammelumbenennungen erscheinen während der Arbeit ebenfalls hier. Nach einem Fotobuch-Export kannst du zum vorhandenen gespeicherten Entwurf zurückkehren. Die Dateiauswahl bleibt im zugehörigen Dialog; bei einem Browser-Download meldet die App den Start, nicht einen bestätigten Speicherort.

Warten Vorschläge eindeutig auf einen einzelnen laufenden Import, führt **Import in Aktivitäten ansehen** zu seiner Fortschrittsanzeige. Stehen mehrere Importe an, bleibt der Hinweis allgemein. Aus einer Warnung über einen fehlenden Originalspeicher führt **Ordner ansehen** zur konkreten Quelle, wenn sie noch eindeutig zugeordnet ist.

**Mögliche Fehler** zeigt in der Prüfansicht und in **Aktivitäten**, ob Face Manager auf die nächste Prüfung wartet oder gerade Gesichter prüft. Bereits vorhandene Hinweise bleiben zum Prüfen verfügbar.

Unter **Aktivitäten** zeigt **Rechenleistung**, ob die Gesichtserkennung den Prozessor (**CPU**) oder die Grafikkarte (**GPU**) nutzt. Face Manager prüft die Gesichtsmodelldateien anhand fester Prüfsummen. Falls sie fehlen oder verändert sind, kannst du unter **Einstellungen → Daten und Wartung → Modelle** ein berechtigtes Paket installieren. Einen Wechsel zum Prozessor zeigt die App als **CPU-Ersatzbetrieb** an. Unter Ubuntu zeigt Face Manager bereits vor der ersten Analyse den Prozessor und die erkannten PCI-Grafikgeräte. Mit **Hardware prüfen** startest du eine manuelle Prüfung der Gesichtserkennung.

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

Die **Einstellungen** beginnen mit **Darstellung**. Danach folgen **Dateinamen**, **Erkennung und Gruppierung**, **Updates** und **Daten und Wartung**. Selten benötigte Optionen wie **Erkennung und Gruppierung** sind mit **Für Fortgeschrittene** gekennzeichnet. Dort legst du unter **Wie genau soll gruppiert werden?** fest, ob nur sehr ähnliche Gesichter eine Gruppe bilden oder ob Face Manager großzügiger zusammenfasst; im Zweifel hilft **Automatisch optimieren**. Wenn du **Gesichtsgruppen jetzt neu ordnen** wählst, fragt Face Manager vorher nach, denn das kann bei großen Bibliotheken Minuten bis Stunden dauern. Ein Link auf einen Einstellungsbereich öffnet diesen Bereich direkt.

Wähle **Hell**, **Dunkel** oder **System** über das Farbschema-Symbol in der Kopfleiste oder unter **Einstellungen → Darstellung**. **System** übernimmt die Einstellung deines Betriebssystems. In schmalen Fenstern wechselst du über **Einstellungsbereich** zu den gewünschten Optionen.

Unter **Einstellungen → Darstellung** kannst du außerdem eine **Akzentfarbe** wählen. Nutze eine Vorgabe oder stelle eine eigene Wunschfarbe zusammen. In der Vorschau siehst du, wie die Anwendung sie für Schaltflächen, Auswahl und Tastaturfokus einsetzt. Face Manager passt dieselbe Wunschfarbe an das helle oder dunkle Design an.

Unter **Daten und Wartung → Sicherung** erstellst du eine Sicherung. In der Desktop-Anwendung wählst du den Speicherort im Dateidialog. Nach dem Speichern führt dich **Sicherungsordner öffnen** direkt dorthin. **Bibliotheksordner öffnen** zeigt den Speicherort der aktiven Bibliothek. Unter **Diagnose** findest du **Protokollordner öffnen**. Im Bibliotheksstatus steht der Zeitpunkt des letzten Sicherungsexports. Unter **Speicherorte und Vorschauen** stellst du die Größe des lokalen Vorschau-Speichers ein. **Speicherorte prüfen** zählt vorübergehend nicht erreichbare Originale. Mit **Bereinigung prüfen** siehst du vor der Bestätigung, wie viele Fotos, Gesichtszuordnungen und Albumzugehörigkeiten betroffen wären.

**Gemeinsame Ordner** lassen sich in einer Entwicklervorschau für den Abgleich von Zuordnungen über eine eingerichtete Freigabe nutzen. In der Desktop-Anwendung kannst du den Fotoordner und den Abgleichordner direkt im Dateimanager öffnen. [Stand und Einrichtung der Vorschau](docs/shared-library-design.md)

![Geöffnetes Farbschema-Menü mit ausgewähltem Modus Dunkel](docs/screenshots/appearance.webp)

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

Karte, Reiseverlauf und Fotobuch-Export verwenden lokal mitgelieferte Karten- und Satellitendaten. Wenn du **Kartendetails online** einschaltest, fragt Face Manager beim Zoomen die benötigten Kartenkacheln bei EOX und OpenFreeMap ab. In der Fotobuchgestaltung werden Straßen- und Satellitenkacheln nach separater Aktivierung für den Druckausschnitt geladen. Die Anbieter erhalten den gewählten Kartenbereich und die IP-Adresse der Verbindung. Fotos, Foto-IDs und Aufnahmezeiten bleiben auf dem Gerät. Die Einstellung gilt für die laufende Karten- bzw. Fotobuchsitzung. Die optionale Update-Suche fragt GitHub nach neuen Versionen. Das Modell für ähnliche Fotos kannst du ausdrücklich von PyTorch laden, das Modellpaket für die Inhaltssuche von GitHub oder aus einer lokalen Datei. Fotos, Beispielbilder und Suchindizes bleiben auf dem Gerät. [Kartendaten und Quellen](frontend/src/components/map/world-land.LICENSE.md) · [Datenaustausch in der Vorschau für gemeinsame Ordner](docs/shared-library-design.md)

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

**Mit VS Code:** Öffne den Projektstamm, unter Windows im Ubuntu-WSL-Fenster (in Ubuntu aus dem Projektordner: `code .`). Installiere die empfohlenen Erweiterungen. Der Task **Setup: Development environment** führt das gleiche Setup aus. Danach startet **Full Stack: Debug** Backend und Frontend. Wenn VS Code noch einen anderen Python-Interpreter aus einer früheren Sitzung verwendet, wähle unter **Python: Select Interpreter** die Umgebung `backend/.venv` dieses Checkouts aus.

**Ohne VS Code:** Starte im Projektordner `./scripts/dev-backend.sh` und in einem zweiten Terminal `npm --prefix frontend run dev`. Beide Entwicklungsserver sind standardmäßig auf diesem Rechner erreichbar. Setze `FACE_MANAGER_DEV_HOST` für Zugriffe aus einem vertrauenswürdigen Testnetz ausdrücklich auf eine passende Netzwerkadresse. [Anwendung öffnen](http://127.0.0.1:5173) · [API-Dokumentation](http://127.0.0.1:8000/docs) · [Entwicklung und Beiträge](CONTRIBUTING.md)

<a id="build-desktop-installers"></a>

<details>
<summary>Tests und Desktop-Installer</summary>

Führe `./scripts/check-all.sh` aus, um Änderungen zu prüfen. Baue Installationspakete mit `./packaging/windows/build-release.ps1` unter Windows oder `./scripts/package-linux.sh` auf der jeweiligen Ubuntu-LTS-Version (22.04, 24.04 oder 26.04). [Voraussetzungen und Release-Prozess](CONTRIBUTING.md) · [Build-Konfiguration](.github/workflows/release.yml) · [Plan für Karte, Alben und Aktivitäten](docs/plans/photo-map-and-activities.md)

</details>
