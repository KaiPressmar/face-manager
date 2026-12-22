# Desktop-Bedienung und Performance

## Umsetzung und Abnahme

| Schritt                 | Umfang                                                                                                                                                                      | Abnahme                                                                                                                                                                                             |
| ----------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1. Messgrundlage        | Start, Suche, Scrollen, Fotoöffnung und Import. Wiederholungen mit identischer Bibliothek und identischen Einstellungen.                                                    | Start bis zur bedienbaren Ansicht, sichtbare Reaktion und vollständiges Ergebnis getrennt erfassen. Plattform, Host, Bibliotheksgröße, Cache-Zustand und Importlast mit dem Ergebnis dokumentieren. |
| 2. Fenster und Eingaben | Fenstergröße, Maximierung und Ansichtszoom gerätebezogen speichern. Menü, Tastatur und Verlauf zusammenführen. Ordner aus der Dateiverwaltung zur Importauswahl hinzufügen. | App neu starten, Monitor wechseln, Eingaben in Dialogen und Textfeldern prüfen, beide Maustasten je einmal auslösen. Abgelegte Ordner prüfen, entfernen oder bestätigen können.                     |
| 3. Bilder und Galerie   | Vorhandene Auswahl mit Maus und Tastatur bedienen. Fotoaktionen im Kontext anbieten. Detailfläche bei Bedarf ausblenden.                                                    | Bei Filtern, Größenwechsel und Rückkehr aus einer Ansicht weder eine andere Auswahl übernehmen noch den Fokus auf ein falsches Foto setzen.                                                         |
| 4. Vergleich            | Zwei Originalfotos aus der Auswahl vergleichen. Gekoppelte Navigation optional anbieten.                                                                                    | Auswahl, Scrollposition und Fokus beim Schließen wiederfinden. Fehlende Originale verständlich anzeigen.                                                                                            |
| 5. Arbeitslisten        | Benannte Foto- und Prüffilter speichern und gezielt öffnen.                                                                                                                 | Seitenleiste führt zur Standardansicht. Ein gespeicherter Filter enthält keine laufende Auswahl, temporäre Kartenansicht oder Import-ID. Bibliothekswechsel prüfen.                                 |
| 6. Erneute Messung      | Dieselben Abläufe nach der Umsetzung wiederholen.                                                                                                                           | Das Ziel von 100 ms bezieht sich auf sichtbare Rückmeldung zur Eingabe auf einer definierten Referenzmaschine. Die Laufzeit bis zur vollständig geladenen Vorschau separat ausweisen.               |

Messprotokoll und Messwerte stehen in der [Performance-Prüfung](../reviews/desktop-performance.md).

## Sprachentscheidung

ONNX Runtime, NumPy und SQLite führen bereits wesentliche Operationen in nativem Code aus. Ein Prototyp in Rust oder C++ ist sinnvoll, wenn ein Profil wiederholt einen Python-Engpass zeigt, der die gemessene Wartezeit oder den Importdurchsatz relevant bestimmt. Für die Entscheidung zählen der Gewinn im gesamten Arbeitsablauf, CPU- und Speicherbedarf sowie die Paketierbarkeit auf Windows und Ubuntu. Bei Rendering, Vorschau-I/O und Initialisierung wird die jeweilige Ursache gemessen und bearbeitet.

## Unabhängiges Review vor der Umsetzung

- Geräteeinstellungen vom Bibliothekszustand trennen. Fenstergrenzen beachten und unter Wayland die Platzierung dem Fenstermanager überlassen.
- Bestehende Fotoauswahl und Importvorauswahl verwenden. Ein Drop löst allein keinen Import aus.
- Tastatur in Texteingaben, Eingabemethoden und offenen Dialogen prüfen. Für seitliche Maustasten doppelte Verlaufsbewegungen ausschließen.
- Den Vergleich lesend beginnen. Nur stabile Filterwerte speichern und ungültige Verweise beim Anwenden sichtbar machen.
- Browsermessungen und Messungen der installierten WebView getrennt ausweisen. Großes Archiv, Hintergrundlast, Tastatur, schmales Fenster und hohe Skalierung in die Abnahme aufnehmen.

## Abnahme dieser Umsetzung

- `scripts/check-all.sh` und der abschließende Frontend-Build bestanden. Die Browserabläufe wurden in zwei Abschnitten geprüft. Das kompakte Prüflayout und die Gesichtsrahmen im paginierten Raster wurden nach den jeweiligen Korrekturen erneut geprüft.
- Ubuntu 22.04, 24.04 und 26.04 wurden gebaut, installiert und mit WebKitGTK sowie CPU-Inferenz geprüft. Das installierte Fenster erschien jeweils unter Xvfb. Unter Ubuntu 26.04 öffnete der GTK-Menübefehl die Importauswahl in der laufenden App.
- Die Windows-DPI-Umrechnung hat einen automatisierten Test. Die interaktive Windows-Abnahme für WebView2, Maus und Dateimanager sowie die Zielmessung auf Windows- und Ubuntu-Referenzhardware stehen aus.
