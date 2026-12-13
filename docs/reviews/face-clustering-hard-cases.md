# Belastungstest für die Gesichtsklassifizierung

Ausgangsstand `5377665db490fa68e664fbb5f6e298c27abf0594` auf `develop`. Geprüft wurden Gesichtserkennung und Gruppierung beim Import, ein kompletter Neuaufbau und die serverseitige Prüfung benannter Profile. Der neue Satz enthält 1.497 Forschungsfotos, 980 im Test erzeugte Bildvarianten und 7.350 synthetische Gesichtseinträge über zehn Wiederholungen. Die Fälle zu benannten Profilen liefen in separaten SQLite-Datenbanken mit künstlichen Gruppen, Namen und Zuordnungen.

## Import, Neuaufbau und Kopien

Der synthetische Testsatz enthält je fünf Varianten mit 660 Gesichtern aus 60 Identitäten und fünf Varianten mit 810 Gesichtern aus 30 Identitäten. Die erste Serie enthält ähnlich aussehende Personen mit gemeinsamen Fotos und sehr ähnlichen Einzelansichten. Die zweite vervielfacht je eine Aufnahme 24-mal und lässt andere Ansichten derselben Person unterrepräsentiert. Die Vektoren modellieren kontrollierte Grenzfälle. Sie liefern keine Schätzung, wie häufig diese Fehler in privaten Sammlungen auftreten.

| Versuch | Befund |
| --- | --- |
| Ähnliche Personen in Serienfolge importiert | 0 falsche und 260–280 verpasste richtige Paare je Variante |
| Dieselben Serien gemischt importiert | 120–204 falsche und 445–596 verpasste richtige Paare je Variante |
| Vollständiger Neuaufbau der Serien | 30–80 falsche und 330–380 verpasste richtige Paare je Variante. Gemischte Eingaben ergaben dieselbe Partition. |
| Index nach je 61 Zeilen neu geladen | Derselbe Paarbestand wie beim jeweiligen gemischten Import |
| Vervielfachte Aufnahme in einer Gruppe | 780 verpasste richtige Paare je geordnetem Import, 1.050–1.378 im gemischten Import. Im Neuaufbau wurden alle gefunden. |
| Prototyp mit gleichem Gewicht je exakter Aufnahme | Im Testzweig 0 verpasste Paare beim geordneten Import, 504–936 beim gemischten Import. Die Fehler bei ähnlich aussehenden Personen blieben. |
| Früherer Foto-Abnahmesatz mit Brillen und Altersunterschieden | 533 von 648 richtige Paare nach gemischtem Import und 551 nach Neuaufbau, in beiden Läufen 0 falsche Paare. Die Prototypänderung änderte diese Werte nicht. |

**Pixelgleiche Dateien mit getrennten Gesichtern.** In einer isolierten Bibliothek wurden zwei verschiedene Datei-Hashes mit demselben geprüften Pixel-Hash und zwei klar getrennten Ausschnitten angelegt. Der Import und der Neuaufbau gruppierten beide Gesichter zusammen. Bei derselben Bild-ID blieben sie in beiden Pfaden getrennt. Die Gruppierung verwendet für diese Sperre die Bild-ID. Die Personenvorschläge berücksichtigen bereits weitere exakte Bildschlüssel. Der Pixel-Hash umfasst Orientierung und Bildmaße. [Import](../../backend/services/pipeline.py#L1007) · [Neuaufbau](../../backend/services/storage.py#L4221) · [Bildidentität](../../backend/services/photo_identity.py#L65)

**Unterschiedliche Regeln für Serien.** In einer Matrix aus 48 Kombinationen von Zeitabstand, Verzeichnis und Herkunft des Zeitstempels widersprachen sich Gruppierung und Zuordnungsprüfung 26-mal. In allen 26 Fällen hielt die Zuordnungsprüfung die Bilder für dieselbe Aufnahme und die Gruppierung für unabhängig. Beispiele sind Zeitstempel mit Datenkonflikt, identische UTC-Zeiten über Verzeichnisse hinweg und vier Sekunden Abstand im selben Verzeichnis. Die Matrix betrifft die Auslegung vorhandener Metadaten. Sie bestimmt noch keine Wiedererkennungsrate für reale Serien. [Zuordnungsprüfung](../../backend/services/assignment_review.py#L143) · [Gemeinsame Aufnahmeregel](../../backend/services/capture_evidence.py)

## Falsche Mehrheiten und große Namenslisten

Die serverseitige Zuordnungsprüfung lief auf 124 synthetischen Konstellationen und 14 künstlich falsch zugeordneten Profilen mit echten LFW-Embeddings. Die beiden verwendeten Identitäten haben je sechs unabhängige Fotos. Die höchste Distanz innerhalb der jeweiligen Identität lag bei 0,344 beziehungsweise 0,329, die kleinste zwischen den Identitäten bei 0,884. Die Testfälle bilden gezielt einen alten, zusammenhängenden Fehlbestand nach. Die Häufigkeit solcher Fehler im Produkt lässt sich daraus nicht schätzen.

| Aufbau des Profils | Angezeigte Prüfung |
| --- | --- |
| 1 richtig, 6 falsch, keine bestätigte Referenz | Der Hinweis markierte nur das richtige Gesicht als einzelnen Ausreißer. |
| 3 richtig, 6 falsch, getrennte Teilgruppen, keine bestätigte Referenz | Der Hinweis markierte alle drei richtigen Gesichter. Die falsche Teilgruppe blieb ohne Hinweis. |
| 3 bestätigte richtige Referenzen, 6 falsch | Kein Hinweis. Der Vergleich meldete die verfügbare Prüfung als abgeschlossen. |
| 4 bestätigte Referenzen und eine gemischte Gruppe | Zwei zusammen falsch abgelegte Gesichter wurden gefunden. Bei drei oder mehr erschien kein Hinweis für die falsche Teilgruppe. |
| Getrennte falsche Teilgruppe, über 256 Einträge mit Embedding im Profil | Ein an der Grenze mit 256 Einträgen angezeigter Zweierfall blieb bei 257 aus. Die Oberfläche meldet dabei bereits, dass nur ein Teil verglichen wurde. |
| Derselbe Fall über zwei Prüfbereiche hinweg | Beide Fenster gaben denselben Fall zurück. Der Cache hielt einen Eintrag vor. Nach Ausblenden erschien er in keinem der beiden Fenster. |

Bei 4.001 Namen schlug die Prüfung für einen absichtlich falsch benannten Ausschnitt das zweitbeste Profil vor. Das ähnlich benannte beste Profil lag hinter der Grenze von 4.000 Namen. Das Entfernen eines unbeteiligten Platzhalters ließ das beste Profil bei unveränderten Fotos gewinnen. Die API kennzeichnete die erste Antwort als begrenzten Vergleich und lieferte trotzdem einen konkreten Namen. [Namensvergleich](../../backend/services/assignment_review.py#L417)

## Echte Profilansichten und Altersabstände

Der neue Sheffield/UMIST-Lauf umfasst 575 echte Graustufenfotos von 20 Personen, alle mit `buffalo_l` erkannt. Die nach Personen getrennte Abnahme enthält 277 Fotos von zehn Personen. Jede zusammenhängende Kopfbewegung zählt als eine Aufnahme. Die produktive Gruppierung fand 2.549 von 3.919 richtigen Paaren und verband keine zwei Personen. Acht der zehn Identitäten blieben auf mehrere Gruppen verteilt. Zwischen erstem und letztem Viertel der Aufnahme fanden sich 202 von 563 richtigen Paaren in derselben Gruppe. Die direkte Distanz hätte 416 dieser Paare bei 0,50 und 141 bei 0,35 gefunden. In diesen beiden Vierteln lag von 4.766 Vergleichen zwischen verschiedenen Personen keiner unter 0,50. Der Versuch deckt kontrollierte Profilansichten ab. Aufnahmewechsel, Hintergründe und ähnliche Verwandte sind dabei kaum vertreten. Er rechtfertigt deshalb keine allgemeine Lockerung der Schwellen. [Sheffield-Katalog bei NIST](https://tsapps.nist.gov/bdbc/Search/Details/307) · [Graham und Allinson](https://bmva-archive.org.uk/bmvc/1998/pdf/p162.pdf) · [Verwendete MAT-Quelle](https://raw.githubusercontent.com/Gitansh963/Clustering-Umist-data/4bdb8e63657f2568b1d101a8bec2d67418b66062/umist_cropped.mat)

FG-NET liefert 362 auswertbare Fotos von 64 Erwachsenen im Alter von 18 bis 69 Jahren. Die nach Identitäten getrennte Abnahme enthält 183 Fotos von 32 Personen. Die Gruppierung fand insgesamt 451 von 586 richtigen Paaren und verband keine zwei Personen. Zehn Personen blieben auf mehrere Gruppen verteilt.

| Altersabstand derselben Person | In gemeinsamer Gruppe | Im direkten Vergleich bei höchstens 0,50 |
| --- | ---: | ---: |
| Bis zu 3 Jahre | 102 von 113 | 105 von 113 |
| Mindestens 10 Jahre | 192 von 283 | 187 von 283 |
| Mindestens 20 Jahre | 58 von 102 | 51 von 102 |

Die altersähnlichen Fremdpaare stammen von verschiedenen Personen mit höchstens drei Jahren Altersabstand. Es gab bei direkten Distanzen von höchstens 0,50 keinen Treffer unter 3.630 solchen Paaren. Die kleinste Distanz lag bei 0,611. Bei den Abständen ab 20 Jahren lieferten 14 Testpersonen die 102 richtigen Paare. Für beide Datensätze gilt, dass viele Paare dieselben Fotos teilen und ein möglicher Überlapp mit den Trainingsdaten des Encoders unbekannt ist. In FG-NET diente die mitgelieferte Annotation dazu, im erkannten Bild das Zielgesicht auszuwählen. Der Encoder erhielt die Landmarken des Detektors. Das Alter stammt direkt aus den Beschriftungen. [FG-NET-Forschungsübersicht](https://doi.org/10.1049/iet-bmt.2014.0053) · [FG-NET-Datensatz bei Yanwei Fu](https://yanweifu.github.io/FG_NET_data/) · [Verwendetes ZIP-Archiv](https://raw.githubusercontent.com/yanweifu/yanweifu.github.io/2f4af24cb75d0b51bac5e10fc549eeb6e49a7843/FG_NET_data/FGNET.zip)

## Enge Zuschnitte, schwache Bilder und Verdeckung

**Verluste vor der Gruppierung.** Bei denselben 45 unveränderten und eng zugeschnittenen LFW-Fotos enthielten mit dem Desktop-Standard von 1.024 Pixeln nur 2 Treffer die Bildmitte. Bei 320 Pixeln und bei 1.024 Pixeln mit zusätzlichem grauem Bildrand waren es jeweils 45. Für den Rand verdoppelte der Versuch die Abmessungen, ohne die Originalpixel zu skalieren. Der produktive Einstieg `FaceModel.detect_and_embed` fand in einer direkten Stichprobe 0 von 6 Originalen und 6 von 6 mit zusätzlichem Rand. In der größeren Stichprobe hatten bei 1.024 Pixeln nur 2 von 140 Identitäten genügend mittig erkannte Originale, um drei Referenzen und ein Prüffoto zu bilden. Die Tabelle verwendet deshalb 320 Pixel. Die Stichprobe besteht aus bereits eng zugeschnittenen Gesichtern. Die Fehlerrate für normale Gruppenfotos und Bilder ohne Gesichter bleibt separat zu messen. [Desktop-Detektorgröße](../../backend/models/face_model.py#L36) · [Produktive Erkennung](../../backend/models/face_model.py#L466)

Für die Qualitätsprüfung wurden 560 LFW-Fotos von 140 Identitäten verwendet. Pro Person sind drei saubere Fotos Vergleichsbilder. Vom vierten Foto entstanden sieben Varianten. Der Detektor musste jede Variante erneut erkennen. Es gab 70 Identitäten pro Split. Die Tabelle zeigt die getrennte Abnahme. Beim Review erhielt derselbe Ausschnitt entweder seine richtige Person oder das im Original ähnlichste andere Profil in diesem Split. Die künstlichen Namen ähneln sich nicht. Die Fälle testen damit visuelle Fehlerprüfung. [LFW-Forschungsbericht](https://people.cs.umass.edu/~elm/papers/lfw.pdf) · [Archivversion](https://github.com/Ryao01/lfw/tree/768a31539f598ae7ac1444452c95e3a817985509)

| Variante | Mittelpunkt erkannt | Mit mindestens einer richtigen Referenz gruppiert | Falsche Warnungen bei korrekter Zuordnung | Künstliche Fehlzuordnungen angezeigt |
| --- | ---: | ---: | ---: | ---: |
| Original | 70 von 70 | 68 von 70 | 0 von 70 | 18 von 70 |
| Dunkel | 70 von 70 | 67 von 70 | 0 von 70 | 18 von 70 |
| Starke Bewegungsunschärfe | 70 von 70 | 2 von 70 | 11 von 70 | 18 von 70 |
| Gesicht auf 32 Pixel verkleinert | 70 von 70 | 65 von 70 | 0 von 70 | 18 von 70 |
| Stirn und Augen verdeckt | 70 von 70 | 29 von 70 | 3 von 70 | 18 von 70 |
| Unteres Gesicht verdeckt | 70 von 70 | 39 von 70 | 2 von 70 | 18 von 70 |
| Dunkel und Gesicht auf 24 Pixel verkleinert | 70 von 70 | 51 von 70 | 0 von 70 | 18 von 70 |
| Dunkles Foto mit lokalem Kontrastausgleich (CLAHE) | 70 von 70 | 68 von 70 | 0 von 70 | 18 von 70 |

In diesem Test folgte die stärkste Verschlechterung auf Bewegungsunschärfe und Verdeckung. Kein Prüffoto wurde in der Tabelle mit einer anderen Person verbunden. Die mit CLAHE bearbeitete Variante verbesserte die Zahl der mit der richtigen Gruppe verbundenen dunklen Bilder um zwei in der Abstimmung und um eins in der Abnahme. Dieser kleine Effekt reicht für eine automatische Einführung nicht aus. Künstliche Abdeckungen bilden die Mechanik von Verdeckung ab. Echte Hüte, Frisuren, Masken und Verdeckungen in Gruppenfotos bleiben für eine getrennte Prüfung offen.

## Qualitätsschranke in der CI

`scripts/check-clustering-quality.py` erzeugt aus festen Startwerten drei synthetische Korpora mit je rund 1.300 Gesichtsvektoren (512 Dimensionen, normiert). Sie enthalten ähnlich aussehende Identitäten, stark verrauschte Gesichter, Alterung, Einzelgesichter und eine Identität mit 300 Gesichtern, und die Abstände liegen um die Standardschwelle von 0,5. Das Skript führt darauf die produktive Neugruppierung `cluster_inbox_faces` mit den Standardwerten aus und vergleicht BCubed-F1 und Anteil falsch zugeordneter Gesichter mit `scripts/clustering-quality-baseline.json`. Der Backend-Job schlägt fehl, wenn F1 um mehr als 0,01 sinkt oder der Fehlzuordnungsanteil um mehr als 0,005 steigt. Die Vektoren sind erfunden, die Verteilungen angenommen und die Vergleichsqualitätsstufen nicht abgebildet. Die Schranke erkennt deshalb Rückschritte im Algorithmus, sagt aber nichts über die Trefferquote bei echten Gesichtern aus.

## Umsetzungsplan

Zwei unabhängige Reviews haben die Abfolge und die Freigabekriterien geprüft. Exakte Bildidentität und vollständige Namensvergleiche sind feste Voraussetzungen für jede entsprechende Empfehlung. Bei Altprofilen ohne unabhängige bestätigte Belege dürfen Teilgruppen nur als Vergleich erscheinen. Der zweite Detektorversuch braucht eine begrenzte Eingabe, unveränderte Originalkoordinaten und gesonderte Prüfdaten ohne Gesichter. Die Gewichtung exakter Aufnahmen ist separat vom Vorschlag für unsichere Verbindungen nach dem Import zu prüfen. Bildqualität beeinflusst ausschließlich Hinweise, die auf Abstand beruhen. Abgelehnte Zuordnungen und Widersprüche im gleichen Foto bleiben eigenständige Prüffälle.

| Reihenfolge | Änderung | Abnahme und Bedienung |
| --- | --- | --- |
| 1 | Sperre für getrennte Gesichter auf verifizierte exakte Datei- und Pixelidentität ausweiten. Exakte Bilder und zeitlich nahe Aufnahmen als verschiedene Arten von Evidenz modellieren. | Dieselbe Sperre beim Import, beim Laden des Index und beim Neuaufbau testen. Überlappende Ausschnitte desselben Gesichts, fehlende Hashes, EXIF-Ausrichtung und getrennte Serienfotos als Gegenproben aufnehmen. Bereits betroffene Gruppen als einen Prüffall anzeigen. |
| 2 | Wettbewerber bei Namenskorrekturen vollständig bestimmen, bevor ein konkreter Name angeboten wird. Für Zeitstempel und Serien in Zuordnungsprüfung und Gruppierung dieselbe Regel verwenden. | Unvollständige Suche lässt den konkreten Alternativnamen aus. Explizite Ablehnungen und getrennte Gesichter im selben Original bleiben prüfbar. Die Oberfläche verwendet den vorhandenen Hinweis zur begrenzten Prüfung. |
| 3 | Zusammenhängende verdächtige Teilgruppen benannter Profile im Hintergrund auswerten. Kandidaten aus unabhängigen Aufnahmen und mehreren bestätigten Erscheinungsbildern begründen. | Erst über die bestätigten Referenzen prüfen. Wenn ein anderes Profil den Verdacht unabhängig stützt, Originale und Begründung in einer Karte zeigen. Bei bloßer Distanz oder kaum bestätigten Vergleichsbildern beide Teilgruppen nur auf Wunsch und ohne Richtung anzeigen. Änderungen setzen eine Auswahl voraus und bleiben rückgängig zu machen. |
| 4 | Bei geeigneten engen Zuschnitten eine zweite Detektorgröße erproben. | Bei fehlender Erkennung auf einem kleinen Bild einen begrenzten zweiten Versuch messen. Normale Gruppenfotos, Motive ohne Gesichter, doppelte Boxen und Bildränder müssen mit in den Vergleich. Bei erfolgreicher Abnahme im bestehenden Import und unter **Erneut prüfen** integrieren. |
| 5 | Den Gruppenmittelpunkt nach unabhängigen Aufnahmen gewichten. Uneindeutige Randfälle nach dem Import gezielt aus einer lokal begrenzten Nachbarschaft erneut prüfen. | Kandidaten separat gegen gemischte Importe, Lookalikes und verfügbare echte Fotos messen. Vorhandene Korrekturen bleiben bindend. Erst bei vergleichbarer oder besserer Fehlerrate und weniger manueller Nacharbeit standardmäßig anzeigen. |
| 6 | Schwache Bilder und unbekannte Identität getrennt bewerten. Lokale Bildqualitätsmerkmale zunächst für eine vorsichtigere Begründung und bessere Vergleichsbilder nutzen. | Auflösung, Belichtung, Unschärfe, Verdeckung und Blickwinkel getrennt prüfen. Ein Wiederholungsversuch mit anderem Ausschnitt, lokaler Aufhellung oder zweitem Encoder arbeitet auf einer temporären Kopie und muss im getrennten Satz bei gleicher Fehlerrate zusätzlichen Nutzen zeigen. [NIST FATE zur Messung der Bildqualität](https://pages.nist.gov/frvt/html/frvt_quality.html) · [Probabilistic Face Embeddings](https://openaccess.thecvf.com/content_ICCV_2019/html/Shi_Probabilistic_Face_Embeddings_ICCV_2019_paper.html) |

Neue Regeln sollen zunächst im Hintergrund ausschließlich zählen. Ausgewertet werden falsche Verbindungen, richtig verbundene unabhängige Aufnahmen, Erkennungsverluste vor der Gruppierung und falsche oder fehlende Hinweise pro Fehlerart. Der Aufwand zählt pro sichtbarer Karte und pro betroffener Person. Messläufe erfassen Zeit und Speicher unter Windows und Ubuntu. Bei Vergleichen mit seltenen Erscheinungsbildern oder wenigen nahen Fremdgesichtern sind die Nenner Teil des Ergebnisses.

### Abnahme pro Schritt

- **Eindeutige Widersprüche.** Jede Produktionsstrecke muss die pixelgleichen Kopien mit getrennten Ausschnitten auseinanderhalten. Die Gegenprobe mit demselben, überlappenden Ausschnitt soll gültige Duplikate weiterhin erkennen. Bei der Namensgrenze testet die Abnahme denselben Fall mit und ohne unbeteiligte Platzhalter, jeweils mit der besten Person auf unterschiedlichen Seiten der bisherigen Grenze.
- **Verunreinigte Altprofile.** Varianten mit 1, 2, 3, 6, 16 und mehr falschen Aufnahmen durchspielen. Das jeweilige Gegenbeispiel ist eine echte zweite Erscheinungsform derselben Person, zum Beispiel Profil oder älteres Foto. Die Abnahme bewertet, ob die Karte die richtige Seite zeigt, welcher Vergleich sie stützt und wie viele Schritte die Korrektur braucht. Große Profile werden gestaffelt im Leerlauf ausgewertet. Die Oberfläche meldet den Bearbeitungsstand weiter am bestehenden Ort.
- **Echte Unsicherheit.** Verbesserungen nach Identität oder Familie getrennt abstimmen und abnehmen. Pro Person und nach Möglichkeit pro Aufnahmeverbund auswerten, weil Fotopaare häufig dieselben Bilder teilen. Vor einem breiteren Einsatz bleiben schwierige Gegenbeispiele mit echten ähnlichen Verwandten, Hüten, Frisurenwechseln und gleichzeitig schwacher Bildqualität Teil der offenen Abnahme.
- **Korrekturfluss.** Eine Karte pro nachvollziehbarer Teilgruppe in **Gesichter prüfen → Auffällige Zuordnungen**. Sie zeigt Beispielausschnitte, einen kurzen Grund und Originale. Die Auswahl, Bestätigung und Rückgängig-Funktion bleiben wie bei den bestehenden Korrekturen auffindbar. Ein Browserlauf prüft Tastatur, Touch, 320 Pixel Breite, eine inzwischen geänderte Gruppe und eine bewusst ausgeblendete Karte nach dem nächsten Scan.

## Abnahme der Korrekturen

- **Kopien und Serien.** Zwei verschiedene Ausschnitte desselben Originals bleiben auch mit unterschiedlichen Datei-Hashes getrennt. Der Test prüft Import, Neuaufbau und einen bereits geladenen Index, in dem der Pixel-Hash erst nachgetragen wurde. Ein getrenntes Foto aus einer Serie liefert weiterhin eigene Bildkoordinaten. Die Zuordnungsprüfung markiert Widersprüche in benannten Gruppen und bietet für bereits betroffene unbenannte Gruppen den Vergleich an. Geteilte Analysen können die Embeddings wiederverwenden und prüfen den Pixel-Hash bei lokal lesbaren Originalen selbst.
- **Namenslisten und Altprofile.** Der Versuch mit 4.001 Personen liefert bei abgeschnittener Namensliste keinen Alternativnamen. Bei vollständiger Liste erscheint wieder der besser gestützte Vorschlag. Die künstlich verunreinigten LFW-Profile mit 1 oder 3 richtigen und 6 falschen Aufnahmen ohne Bestätigungen zeigen je einen neutralen Vergleich. Die frühere Markierung der richtigen Minderheit entfällt. Mit bestätigten Referenzen werden auch die kontrollierten Teilgruppen mit 3 und 6 falschen Aufnahmen auffindbar. Der Fall mit 260 kontrollierten Vergleichseinträgen und 6 falschen Aufnahmen erscheint im freiwilligen Vergleich. Die normale Prüfung meldet bei dieser Größe ihre begrenzte Abdeckung.
- **Bildqualität.** Bei den 70 Bildern mit Bewegungsunschärfe sinken irreführende direkte Hinweise von 11 auf 2. Bei oberer Verdeckung sinken sie von 3 auf 0. In beiden Kategorien sinkt die Zahl direkter Hinweise auf absichtliche Fehlzuordnungen von 18 auf 14. Alle 18 Fälle bleiben in der Kombination aus regulärer Prüfung und freiwilligem Vergleich auffindbar. Die übrigen 52 absichtlich falschen Zuordnungen bilden weiterhin eine offene Lücke der visuellen Prüfung. Die Qualitätsprüfung läuft lokal auf dem Gesichtsausschnitt und bewertet ausschließlich dessen Vergleichbarkeit. Unbekannte Qualität, explizite Ablehnungen und Foto-Widersprüche bleiben unabhängig davon prüfbar.
- **Enge Porträts.** Der begrenzte zweite CPU-Detektorversuch verbessert die Erkennung im 45-Bilder-Satz von 2 auf 38 mittige Gesichter. Er ergänzt 36 einzelne eindeutige Treffer. In den beiden weiteren Fällen mit mehrdeutigen Boxen bleibt es bei der bisherigen Erkennung. Drei echte Gruppenfotos und ihre verkleinerten Fassungen behalten 2, 3 und 3 Treffer. Zwei gesichtslose Kontrollen erhielten keine neuen Boxen. Die bestehende Fehlerkennung auf einem Sudoku blieb gleich. Im Import und in der manuellen Vorschau läuft der Zusatzversuch bei geeigneten Bildern nur ohne gültigen Treffer des Hauptlaufs. Die Freigabe gilt für den dynamischen Desktop-CPU-Detektor. Die beschleunigte Desktop-Erkennung braucht eine eigene Abnahme.
- **Aufnahmegewichtung.** In den fünf geordneten Kopien-Stresstests verschwanden alle 780 verpassten richtigen Paare. Nach gemischtem Import blieben je 504–936 übrig. Die bisherigen LFW- und Faces94-Abnahmen änderten sich in der Prüfung der Aufnahmegewichtung nicht. Ein weiterer Prototyp für automatische Nachprüfung nutzte zwei unabhängige Kreuztreffer, gegenseitige Nachbarschaft und Abstand zum nächsten Konkurrenten. Er lieferte in beiden Foto-Splits und allen zehn großen synthetischen Varianten keinen brauchbaren Kandidaten. Die Regel ist deshalb ein Experiment.

## Verwandte und ähnlich aussehende Personen

Dieser Abschnitt misst, ob Verwandte miteinander verwechselt oder zusammengelegt werden: bei den Stapelvorschlägen für Personen, bei der Gruppierung unbenannter Gesichter und bei einer gemischten Gruppe. Das [Messprogramm](../../scripts/benchmark-face-lookalikes.py) nutzt das echte Gesichtsmodell der Anwendung (`FaceModel`, `buffalo_l` mit den fest hinterlegten Prüfsummen, Detektor 320 Pixel wie bei den anderen Prüfungen) und die echten Programmpfade (`_vote`, `_winners`, `_qualifies`, `_detect_foreign_groups`, `_rank_outliers`, `cluster_inbox_faces`). Es wertet nur aus und ändert keinen Anwendungscode.

### Daten und Nutzungsbedingungen

Grundlage ist LFW (Labeled Faces in the Wild, Huang et al., UMass Amherst, 2007) in der Hugging-Face-Spiegelung `logasja/lfw`, festgelegt auf Revision `0ee47979927a48dadf11083cb53b51439fa92dc9`. Die Datei `data/train-00000-of-00001.parquet` (13.233 Bilder, 5.749 Identitäten) hat SHA-256 `40a011f060ab5f67b9363c5bcf228a7bcde1d871e313717d7967fe592684f91b`. Das Programm lädt sie beim Start in ein frei gewähltes Zwischenverzeichnis und bricht bei abweichender Prüfsumme ab.

- **Erlaubt:** die Datei lokal zu Forschungszwecken laden und auswerten, Programm, Verwandtschaftsliste ([`lookalike-families.json`](../../scripts/lookalike-families.json), nur die öffentlichen LFW-Bezeichnungen) und aggregierte Zahlen im Repository zu veröffentlichen.
- **Nicht erlaubt bzw. nicht geklärt:** LFW trägt keine ausdrückliche Lizenz, die Weitergabe der Fotos ist nicht geregelt. Deshalb gehören weder Bilder noch Embeddings noch die NPZ-Zwischenstände ins Repository oder in einen Anhang. Sie bleiben im Zwischenverzeichnis.
- Geprüft und verworfen wurden FIW, KinFaceW, FG-NET und AgeDB: Sie sind nur für die Forschung freigegeben und haben keine klaren Weitergabebedingungen. **Ein frei weitergebbarer Datensatz mit Kindern oder Geschwistern in unterschiedlichem Alter wurde nicht gefunden. Kleine Kinder und Geschwister lassen sich mit öffentlich weitergebbaren Daten daher nicht auswerten.** Diese Fälle lassen sich nur an der eigenen Bibliothek messen (siehe unten).

### Methode

- **Auswahl (Startwert 20261213):** 28 Identitäten aus 13 Verwandtschaftsgruppen (höchstens 60 Gesichter je Identität), 158 Hintergrundpersonen mit mindestens 10 Bildern (höchstens 20) und 800 Einzelbilder als unverwandte Unbekannte. Das sind 3.488 Gesichter aus 979 Identitäten. Je Bild zählt das Gesicht, das der Bildmitte am nächsten liegt.
- **Stapelvorschläge, beide benannt:** Die Hälfte der Gesichter jeder Person ist benannt, die andere Hälfte wird abgefragt. Gezählt wird, ob der Vorschlag richtig, an den Verwandten, an Dritte oder gar nicht geht.
- **Stapelvorschläge, ein Verwandter unbekannt:** Alle Gesichter einer Person werden abgefragt, die Verwandten und alle anderen sind benannt.
- **Unverwandte Unbekannte:** 800 Einzelbilder gegen alle benannten Personen.
- **Gruppierung unbenannt:** Alle 3.488 Gesichter laufen durch `cluster_inbox_faces` mit dem aus der Standardschwelle 0,5 abgeleiteten Profil. Gemessen werden BCubed-Präzision und -Recall und Gruppen, die Verwandte mischen.
- **Gemischte Gruppe:** Zu den Gesichtern einer Person kommen 3 oder 5 Gesichter eines Verwandten oder eines Fremden in dieselbe benannte Gruppe. Gezählt wird, wie viele davon unter den ersten k Auffälligen des Rankings stehen, wie viele als fremde Gruppe gemeldet werden und wie viele eigene Gesichter fälschlich mit in der gemeldeten Gruppe landen. Gemessen wird ohne und mit der Teilung gemischter Gruppen ([`person_mixed_groups`](../../backend/services/person_mixed_groups.py)): Eine Gruppe wird nur geteilt, wenn beide Seiten mindestens 3 Gesichter haben und ihre Mittelpunkte mindestens 0,5 auseinanderliegen.
- **Falsche Teilungen:** Jede Identität mit mindestens 6 Gesichtern bildet eine reine Gruppe einer einzigen Person. Gezählt wird, wie viele davon die Teilung zerlegen würde.
- Fünf Durchgänge (Startwerte 0–4) mischen die Aufteilung benannt/abgefragt, die Zahlen sind Summen über alle fünf.

### Ergebnisse (5 Startwerte, `buffalo_l`, CPU)

Abstände sind 1 − Kosinusähnlichkeit der Personenmittelpunkte. Ein Gesicht liegt im Median 0,18 (p90 0,23) von seinem eigenen Mittelpunkt entfernt. Unverwandte Personen liegen mindestens 0,644 auseinander (p1 0,82, p5 0,88, Median 0,99). Verwandte: Serena/Venus Williams 0,549, George W./Jeb Bush 0,583, George W./George H. W. Bush 0,703, H. W./Jeb 0,722, Redgrave 0,776, Schumacher 0,781, Charles/Harry 0,828, Hawn/Hudson 0,855, Voight/Jolie 0,885. Der Stimmradius der Vorschläge liegt bei 0,5.

| Versuch | Ergebnis |
| --- | --- |
| Stapelvorschläge, beide benannt (680 Abfragen) | 418 richtig, 262 ohne Vorschlag, 0 an den Verwandten, 0 an Dritte |
| Stapelvorschläge, ein Verwandter unbekannt (1.270 Abfragen) | 1.265 ohne Vorschlag, 5 an den Verwandten (0,4 %), 0 an Dritte |
| Unverwandte Einzelbilder (4.000 Abfragen) | 0 Vorschläge |
| Gruppierung unbenannt (3.488 Gesichter) | 1.028 Gruppen, BCubed-Präzision 0,9987, Recall 0,952, 3 unreine Gruppen (32 Gesichter), 1 Gruppe mit Verwandten (2 Gesichter) |
| Gemischte Gruppe, Verwandter, 3 eingestreut (60 Fälle) | ohne Teilung: 150 von 180 unter den ersten 3 Auffälligen, 0 als fremde Gruppe gemeldet; mit Teilung: 151 von 180 unter den ersten 3, **102 von 180 (57 %) als fremde Gruppe gemeldet**, 2 eigene Gesichter mit gemeldet |
| Gemischte Gruppe, Verwandter, 5 eingestreut (55 Fälle) | ohne Teilung: 167 von 275 unter den ersten 5, 0 als fremde Gruppe; mit Teilung: 196 von 275 unter den ersten 5, **170 von 275 (62 %) als fremde Gruppe gemeldet**, 3 eigene Gesichter mit gemeldet |
| Gemischte Gruppe, Fremder, 3 / 5 eingestreut (je 45 Fälle) | ohne Teilung: 130 von 135 / 216 von 225 unter den ersten k, 0 als fremde Gruppe; mit Teilung: 135 von 135 / 225 von 225 unter den ersten k und **alle als fremde Gruppe gemeldet**, 0 eigene Gesichter mit gemeldet |
| Falsche Teilungen reiner Gruppen (163 Identitäten, 2.649 Gesichter) | **0** |

Die Vorbereitung der 3.488 Bilder (Gesichtserkennung und Embeddings) dauerte 711 s auf einem geteilten 4-Kern-Rechner, die Auswertung wenige Minuten.

### Deutung

- Erwachsene Verwandte liegen näher beieinander als typische Fremde, aber keines der Paare liegt innerhalb des Stimmradius von 0,5. Die vorhandenen Regeln für Stimmen und Abstand zum Zweitbesten halten: Sind beide benannt, geht kein Vorschlag an den Verwandten. Ist ein Verwandter unbekannt, entsteht in 0,4 % der Abfragen ein Vorschlag an den anderen, in allen übrigen Fällen keiner.
- Die unbenannte Gruppierung vermischt Verwandte praktisch nicht (eine Gruppe mit zwei Gesichtern).
- Die Schwachstelle war eine bereits gemischte benannte Gruppe: Das Ranking der Auffälligen zeigte die eingestreuten Gesichter überwiegend vorn (Verwandte 83 % bzw. 61 %, Fremde 96 %), aber die Erkennung fremder Teilgruppen meldete in keinem Fall eine Gruppe, weil sie eine Gruppe nur als Ganzes verglich. Seit sie gemischte Gruppen vorher teilt, meldet sie eingestreute Fremde vollständig und eingestreute Verwandte zu 57–62 % als eigene Karte „Gruppe passt nicht zu den übrigen Gesichtern“. Die übrigen Verwandten liegen in dieser Stichprobe näher als 0,5 an der Person (Serena/Venus Williams, George W./Jeb Bush) und erscheinen weiter im Ranking. Keine der 163 reinen Gruppen wurde geteilt. Auf der großen synthetischen Testbibliothek (17.000 benannte Gesichter, 887 teilbare Gruppen) kostet die Teilung beim ersten Durchgang etwa 0,05 s und danach, wenn sich die Gruppen nicht geändert haben, etwa 0,01 s.
- Grenzen: nur Erwachsene und Prominente, überwiegend Pressefotos, kleine Gruppen von 1 bis 60 Gesichtern je Verwandtem, nur ein Gesicht je Bild. **Kleine Kinder und Geschwister im Wachstum sind damit nicht abgedeckt.**

### Eigene Bibliothek (Kinder, Geschwister)

Das Programm liest die Bibliothek ausschließlich lesend (`mode=ro`) aus `DATA_DIR/database.sqlite`, importiert keinen Anwendungscode auf sie und gibt nur Zähler und Abstände aus. Die Namen dienen allein zum Auffinden der Personen und erscheinen weder in der Ausgabe noch im Bericht. Paare heißen dort nur „1“, „2“ usw. Dateinamen, Pfade, Kennungen und Bilder werden nie ausgegeben. Es werden nur Gesichter eines Einbettungsraums verglichen, bis zu 200 je Person und bis zu 150 Hintergrundpersonen mit je höchstens 20 Gesichtern. Bei einer laufenden Anwendung die Datenbank vorher kopieren.

```bash
backend/.venv/bin/python scripts/benchmark-face-lookalikes.py --cache /tmp/fm-lookalikes \
  --private-library /pfad/zum/datenverzeichnis --pairs "Anna:Bernd,Clara:Dora" \
  --output /tmp/fm-lookalikes/private-report.json
```

### Reproduktion der öffentlichen Messung

```bash
backend/.venv/bin/python -m pip install --target /tmp/fm-lookalikes/pylib pyarrow
backend/.venv/bin/python scripts/benchmark-face-lookalikes.py --cache /tmp/fm-lookalikes \
  --pylib /tmp/fm-lookalikes/pylib --output /tmp/fm-lookalikes/report.json
```

Der erste Lauf lädt das Parquet und die `buffalo_l`-Gewichte in das Zwischenverzeichnis (`HOME` und `FACE_MANAGER_DATA_DIR` zeigen für diesen Lauf dorthin, die eigenen Daten bleiben unberührt) und speichert die Embeddings; weitere Läufe mit demselben Verzeichnis nutzen sie wieder und dauern nur die Auswertung. Der Bericht (JSON) enthält ausschließlich aggregierte Zahlen und die LFW-Namen der Verwandtschaftsliste. Der Test `backend/tests/test_benchmark_lookalikes.py` prüft die reinen Teile ohne Netzwerk.

## Reproduktion

Die [Streaming-Prüfung](../../scripts/benchmark-face-streaming.py) läuft mit der vorhandenen Backend-Umgebung und erzeugt die synthetischen Daten bei jedem Start. Optional vergleicht sie lokale Foto-Embeddings im Format des bisherigen Benchmarks. Die [Fotoprüfung](../../scripts/benchmark-face-hard-cases.py) liest ein beschriftetes Bildarchiv und die lokal vorhandenen `buffalo_l`-Gewichte. Die NPZ-Datei bleibt lokal außerhalb des Repositorys. Beide Programme schreiben aggregierte JSON-Werte auf die Standardausgabe.

```bash
backend/.venv/bin/python scripts/benchmark-face-streaming.py
backend/.venv/bin/python scripts/benchmark-face-hard-cases.py \
  --photos /pfad/zu/lfw.tar.gz --weights /pfad/zu/buffalo_l \
  --detector-pixels 320 --cache /tmp/fm-hard-lfw.npz --split calibration
backend/.venv/bin/python scripts/benchmark-face-hard-cases.py \
  --cache /tmp/fm-hard-lfw.npz --split held_out
```

Für den 45-Bilder-Versuch stammen jeweils die ersten drei Fotos aus den ersten 15 mit Seed 2513 ausgewählten LFW-Identitäten. Die zweite Detektorgröße verwendet dieselben RGB-Pixel. Für die Variante mit Rand kommen an jeder Seite 50 Prozent der jeweiligen Eingabebreite oder -höhe in Neutralgrau (RGB 127) hinzu. Ein Treffer zählt, wenn seine Box den Bildmittelpunkt enthält. Das verwendete LFW-Archiv hat SHA-256 `f5337fe92b375a319f4935b5cb28488f58f6a4ff2a1c385cd1f7a5a5240da`.
