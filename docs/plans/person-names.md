# Vorname, Nachname und Spitzname für Personen

Ausgangspunkt ist `develop` nach PR #252. Personen haben heute genau ein Feld
`person.name`. Anwender tragen dort mal nur den Vornamen, mal den vollen Namen
ein. Volle Namen machen Filter, Chips und Gesichtsmarken lang. Künftig lassen
sich Vorname, Nachname und Spitzname getrennt pflegen. Jede Ansicht zeigt einen
kurzen, **immer eindeutigen** Anzeigenamen. Bestehende Bibliotheken werden beim
Öffnen automatisch und verlustfrei aufgeteilt.

**Hauptgrund ist die Dateibenennung.** Unter „Dateinamen“ lässt sich wählen,
welche Namensform in Dateinamen geschrieben wird. Auch wer vollständige Namen
pflegt, kann zum Beispiel nur die Vornamen übernehmen:
„IMG_1234 Anna, Tom.jpg“ statt „IMG_1234 Anna Müller, Tom Schmidt.jpg“.

Der Plan wurde nach einer Recherche zu anderen Anwendungen und zwei
unabhängigen Reviews gegen den Code überarbeitet (Abschnitt „Review-Ergebnis“).

## Begriffe

| Begriff            | Bedeutung                                                                                                 | Gespeichert                 |
| ------------------ | --------------------------------------------------------------------------------------------------------- | --------------------------- |
| Vorname            | Vorname einschließlich Zweitnamen („Anna Maria“). Angezeigt wird nur das erste Wort, der Rufname („Anna“) | `person.first_name`         |
| Nachname           | Familienname einschließlich Namenszusatz und Doppelname („von Berg“, „Müller-Schmidt“, „Müller Schmidt“)  | `person.last_name`          |
| Spitzname          | Wird statt des Vornamens angezeigt („Hanni“, „Oma Gerda“)                                                 | `person.nickname`           |
| Vollständiger Name | Eindeutige Kennung der Person, bisher „Name“                                                              | `person.name` (unverändert) |
| Anzeigename        | Kurzer, eindeutiger Name für alle Ansichten                                                               | nie, wird berechnet         |

## Grundsätze

1. **Gespeicherte Namensteile, berechneter Anzeigename.** Apple trennt die
   gespeicherten Namensteile ebenfalls von der Darstellung als „Kurzname“
   (Vorname, Vorname mit Initiale, Spitznamen bevorzugen). Der Kurzname gilt
   auch in Fotos. [Apple Kurzname](https://support.apple.com/HT202590)
2. **Der vollständige Name bleibt die Kennung.** `person.name` bleibt eindeutig
   und wird nur geändert, wenn der Anwender Vor- oder Nachnamen bewusst ändert.
   Folgende Teile arbeiten deshalb unverändert mit `name`:
   - Filter und gespeicherte Filter
   - Zuordnungen
   - Aktionsverlauf mit Rückgängig
   - Archivreparatur
   - Umbenennen von Dateien
   - Abgleich gemeinsamer Bibliotheken

   Slack trennt ebenso den änderbaren Anzeigenamen von der stabilen Kennung.
   [Slack Anzeigename](https://slack.com/help/articles/216360827-Change-your-display-name) ·
   [Slack: Erwähnungen über IDs](https://docs.slack.dev/changelog/2017-09-the-one-about-usernames)

3. **Nur so viel Nachname wie nötig.** Ein eindeutiger Vorname steht allein.
   Bei gleichen Vornamen kommt der kürzeste unterscheidende Anfang des Nachnamens
   dazu: „Anna M.“, bei Bedarf „Anna Mü.“.
4. **Eine Bibliothek, ein Anzeigename je Person.** Berechnet wird über alle
   Personen der Bibliothek, nicht über die gerade sichtbaren. Dieselbe Person
   heißt in Filter, Gesichtsmarke, Profil, Galerie und Meldungen gleich. Eine
   Berechnung je Ansicht wäre kürzer, würde dieselbe Person aber je nach Filter
   anders benennen.
5. **Der vollständige Name ist immer erreichbar.** Er steht in Auswahllisten als
   zweite Zeile, als Tooltip und im zugänglichen Namen, sobald der Anzeigename
   abweicht.
6. **Keine Pflichtfelder außer einem.** Mindestens Vorname, Nachname oder
   Spitzname muss gesetzt sein. Folgende Fälle bleiben möglich, weil der
   Spitzname immer Vorrang hat:
   - Einzelnamen
   - Familienname zuerst
   - Schriften ohne Initialen

   [W3C Personal names around the world](https://www.w3.org/International/questions/qa-personal-names)

## Datenmodell

Neue Spalten in `person`, angelegt nach dem Muster `PRAGMA table_info` und
`ALTER TABLE ADD COLUMN` in `_initialize_schema`:

| Spalte              | Typ                          | Zweck                                                                                          |
| ------------------- | ---------------------------- | ---------------------------------------------------------------------------------------------- |
| `first_name`        | `TEXT NULL`                  | Vorname                                                                                        |
| `last_name`         | `TEXT NULL`                  | Nachname                                                                                       |
| `nickname`          | `TEXT NULL`                  | Spitzname                                                                                      |
| `name_parts_basis`  | `TEXT NULL`                  | Der `name`, aus dem die Teile stammen. Weicht er von `name` ab, werden die Teile neu ermittelt |
| `name_needs_review` | `INTEGER NOT NULL DEFAULT 0` | Aufteilung war nicht sicher                                                                    |

- Werte werden bereinigt: NFC, keine Leerzeichen am Rand, keine mehrfachen
  Leerzeichen. Leere Werte werden `NULL`. Höchstens 255 Zeichen je Feld und für
  den vollständigen Namen.
- `name` bleibt `NOT NULL` und eindeutig (`idx_person_name_normalized`). Seine
  Normalisierung bleibt wie bisher (nur Leerzeichen am Rand), siehe Review.
- Es gibt keine erzwungene Regel `name == Vorname + Nachname`. Ein
  vollständiger Name wie „Müller, Anna“, „Oma Gerda“ oder „Anna Müller (Oma)“
  bleibt gültig.
- Ein Spitzname darf mehrfach vorkommen. Der Anzeigename unterscheidet trotzdem.
- **Schreibregel:** Updates, die nur Namensteile ändern, nehmen `name` nicht
  in `SET` auf. Grund: `shared_sync_invalidate_person` in
  `shared_sync_apply.py:80` feuert bei jedem `UPDATE OF name`, auch bei gleichem
  Wert, und beendet damit die Herkunft aus dem Abgleich.
- **Zentrale Hilfsfunktion** `sync_person_name_parts(cur, person_id=None)` in
  `services/person_names.py`. Sie teilt jede Person neu auf, bei der
  `name_parts_basis IS NOT name` gilt. Sie läuft:
  - beim Öffnen der Bibliothek, nach `_ensure_person_name_indexes`;
  - am Ende jedes Schreibpfads, der eine Person anlegt oder nur ihren `name`
    ändert. Das sind `_resolve_person_id`, `rename_person` ohne Teile,
    Zusammenführen und Personen aus dem Abgleich (`shared_sync_apply.py:251`).
- Zusammenführen: Die Zielperson behält Name und Teile. Die Quelle wird wie
  bisher gelöscht.

## Migration bestehender Bibliotheken

### Ablauf und Sicherheit

- Beim ersten Öffnen mit der neuen Version legt `_initialize_schema` die Spalten
  an. `sync_person_name_parts` teilt dann jeden vorhandenen `name` auf.
  `name_parts_basis = name`, und bei unsicherer Aufteilung gilt
  `name_needs_review = 1`.
- **`name` wird nie verändert.** Verlauf, gespeicherte Filter, Dateinamen,
  Archivreparatur und Abgleich sehen exakt dieselben Werte. Alle Trigger an
  `person` beobachten nur `UPDATE OF name`. Das gilt für Vorschläge
  (`schema.py:944`), Abgleich (`shared_sync_outbox.py:63`,
  `shared_sync_apply.py:80`) und Verlauf (`face_action_history.py:68`). Die
  Migration erzeugt deshalb keine Abgleichs-, Verlaufs- oder
  Vorschlagsänderungen.
- **Idempotent:** Ein zweiter Start findet keine Zeile mit abweichender Basis.
- **Wiederherstellung einer alten Sicherung:** Die Spalten fehlen und werden
  beim Öffnen wie oben ergänzt.
- **Rückkehr zu einer älteren Version:** Sie ignoriert die zusätzlichen
  Spalten. Benennt sie eine Person um, weicht `name_parts_basis` ab. Die neue
  Version teilt beim nächsten Start neu auf, sodass keine veralteten Teile
  bleiben.
- **Gemeinsame Bibliotheken:** Namensteile werden nicht übertragen, jeder
  Rechner teilt lokal auf. Die Aufteilung ist deterministisch und unabhängig von
  Gebietsschema und Zeit. Die Testvektoren decken NFD-Eingaben ab.
- Die Datenbanksicherung vor Updates enthält die Spalten automatisch, weil die
  ganze Datei gesichert wird.

### Aufteilungsregeln

Eine einzige Funktion `split_person_name(name) -> NameParts(first, last,
nickname, needs_review)` in `backend/services/person_names.py`. Sie arbeitet
nur im Backend. Grundannahme laut Anforderung: Meist steht nur ein Vorname oder
Vorname und Nachname im Feld. Die Groß- und Kleinschreibung der Eingabe bleibt
erhalten, nichts wird automatisch großgeschrieben.

Die Regeln gelten in dieser Reihenfolge:

1. **Bereinigen und zerlegen:** NFC, Leerzeichen zusammenfassen, an Leerzeichen
   in Wörter trennen. Bindestriche und Apostrophe verbinden: „Hans-Peter“,
   „Müller-Schmidt“ und „O'Brien“ bleiben je ein Wort.
2. **Mehrere Personen oder kein Personenname:** Das trifft zu, wenn die Eingabe
   eines dieser Merkmale hat:
   - eine Ziffer
   - eines der Zeichen `&`, `+` oder `/`
   - eines der Wörter „und“ oder „u.“
   - das Wort „Familie“ am Anfang
   - ein Wort ohne Buchstaben, etwa ein Emoji

   Dann wird der ganze Text zum Spitznamen, die übrigen Felder bleiben leer.
   Die Anzeige bleibt wie bisher. Prüfen.

3. **Spitzname in Anführungszeichen:** Aus `Johanna "Hanni" Müller` und
   `Johanna „Hanni“ Müller` wird der Spitzname „Hanni“. Der Rest wird weiter
   aufgeteilt. Sicher.
4. **Klammerzusatz:** Aus „Anna Müller (Schule)“ wird „Anna Müller“ wie unten
   aufgeteilt. Der vollständige Name behält den Zusatz und damit die
   Unterscheidung. Prüfen.
5. **Komma:** Bei genau einem Komma gilt links der Nachname und rechts der
   Vorname („Müller, Anna“). Prüfen, weil „Anna, Tom“ gleich aussieht.
6. **Titel und Anrede:**
   - Titel („Dr.“, „Prof.“, „Dr. med.“) und die Anreden „Herr“ und „Frau“ am
     Anfang gehören zu keinem Teil. Der vollständige Name behält sie.
   - Bleibt nur ein Wort übrig, ist es der Nachname, und der ganze Text wird
     Spitzname. Aus „Frau Müller“ wird Nachname „Müller“ und Spitzname
     „Frau Müller“. Prüfen.
   - Mit mehr Wörtern geht es mit Regel 8 weiter. „Dr. Anna Müller“ ergibt
     „Anna“ und „Müller“. Sicher.
7. **Verwandtschaftswort am Anfang** (Oma, Opa, Uroma, Uropa, Omi, Opi, Tante,
   Onkel, Mama, Papa, Mutti, Vati):
   - Der ganze Text wird Spitzname, damit „Oma Gerda“ unverändert angezeigt wird.
   - Ein einzelnes folgendes Wort ist der Vorname.
   - Mehr Wörter werden mit Regel 8 aufgeteilt.
   - Steht das Wort allein („Oma“), wird es nur Spitzname.
   - Prüfen.
8. **Wörter verteilen:**
   - **Ein Wort**: Vorname („Anna“). Sicher.
   - **Zwei Wörter**: Vorname und Nachname („Anna Müller“, „Kai P.“,
     „Anna M.“). Sicher. Ein abgekürzter Nachname bleibt mit Punkt gespeichert.
   - **Namenszusätze:** Die ganze Folge von Zusätzen direkt vor dem letzten Wort
     gehört zum Nachnamen. Zusätze sind: von, vom, van, de, der, den, del,
     della, di, da, du, le, la, zu, zur, zum, ten, ter, dos, das. Beispiele sind
     „Ludwig van Beethoven“ und „Maria de la Cruz“ mit „de la Cruz“. Das erste
     Wort ist nie ein Zusatz.
     - Ein kleingeschriebener Zusatz ist sicher.
     - Ein großgeschriebener Zusatz mitten im Namen („Anna De Luca“) wird
       ebenso behandelt, aber zur Prüfung markiert.
   - **Drei oder mehr Wörter ohne Zusatz** („Anna Maria Müller“): Das letzte
     Wort ist der Nachname, alles davor der Vorname mit Zweitnamen.
     - Zur Prüfung markiert, weil „Anna Müller Schmidt“ ein Doppelname ohne
       Bindestrich sein kann. Seit der Namensrechtsreform 2025 kommt das
       häufiger vor.
     - Der Zweitname bleibt der Standard, weil die Anforderung von „Vorname oder
       Vorname + Nachname“ ausgeht.

Die Testvektoren liegen in `backend/tests/fixtures/person_name_split_cases.json`:

| Eingabe                   | Vorname       | Nachname       | Spitzname      | Prüfen |
| ------------------------- | ------------- | -------------- | -------------- | ------ |
| Anna                      | Anna          | –              | –              | nein   |
| Anna Müller               | Anna          | Müller         | –              | nein   |
| anna müller               | anna          | müller         | –              | nein   |
| Kai P.                    | Kai           | P.             | –              | nein   |
| Hans-Peter Müller-Schmidt | Hans-Peter    | Müller-Schmidt | –              | nein   |
| Anna Maria Müller         | Anna Maria    | Müller         | –              | ja     |
| Anna Müller Schmidt       | Anna Müller   | Schmidt        | –              | ja     |
| Ludwig van Beethoven      | Ludwig        | van Beethoven  | –              | nein   |
| Maria de la Cruz          | Maria         | de la Cruz     | –              | nein   |
| Anna De Luca              | Anna          | De Luca        | –              | ja     |
| Juan García y López       | Juan García y | López          | –              | ja     |
| Müller, Anna              | Anna          | Müller         | –              | ja     |
| Johanna „Hanni“ Müller    | Johanna       | Müller         | Hanni          | nein   |
| Dr. Anna Müller           | Anna          | Müller         | –              | nein   |
| Frau Müller               | –             | Müller         | Frau Müller    | ja     |
| Oma Gerda                 | Gerda         | –              | Oma Gerda      | ja     |
| Oma                       | –             | –              | Oma            | ja     |
| Anna Müller (Schule)      | Anna          | Müller         | –              | ja     |
| Familie Müller            | –             | –              | Familie Müller | ja     |
| Anna & Tom                | –             | –              | Anna & Tom     | ja     |
| Anna 🌸                   | –             | –              | Anna 🌸        | ja     |

Bei allen Beispielen bleibt der vollständige Name die ursprüngliche Eingabe.

### Unsichere Fälle prüfen

- In der Personenübersicht steht ein zurückhaltender Hinweis, solange Personen
  mit `name_needs_review` existieren: „Bei n Personen sind Vor- und Nachname
  nicht sicher erkannt. Prüfen“. Der Hinweis setzt einen Filter „Namen prüfen“.
  Ein eigener Assistent ist nicht nötig.
- Die Karten dieser Personen tragen die Markierung „Namen prüfen“. Ein Klick
  öffnet das normale Formular „Person verwalten“ mit einem Hinweis, was
  unsicher ist, etwa „Zweitname oder Doppelname?“.
- „Übernehmen“ im Formular setzt `name_needs_review = 0` und ändert `name`
  nicht, solange der Anwender den vollständigen Namen nicht selbst ändert.
- Ohne Prüfung funktioniert alles. Die Markierung verschwindet auch, sobald der
  Anwender die Person auf anderem Weg bearbeitet.

## Anzeigename

### Ort der Berechnung

Die einzige Implementierung liegt im Backend:
`compute_person_labels(persons, base=...)` in `services/person_names.py`.
Dieselbe Funktion unterscheidet in Dateinamen gleiche Vornamen innerhalb eines
Fotos (siehe unten). Das Ergebnis wird
unter dem Cache-Tag `persons` zwischengespeichert. `GET /api/persons` liefert es
mit. Die Live-Vorschau im Formular fragt `POST /api/persons/name-preview` mit
200 ms Verzögerung. Der Server läuft lokal, eine Abfrage kostet wenige
Millisekunden.

### Regeln

- `key(s)` = NFC + `casefold()` + Leerzeichen zusammengefasst.
  Akzente zählen: „Max“ und „Mäx“ sind verschieden, weil sie sichtbar
  verschieden sind. Akzente werden nur beim Suchen ignoriert.
- **Basis** ist der Spitzname, sonst der Rufname (erstes Wort des Vornamens,
  „Hans-Peter“ bleibt ein Wort), sonst der Nachname, sonst `name`.
- Personen mit gleichem `key(Basis)` bilden eine Gruppe. Wer allein ist, zeigt
  die Basis.
- **Stufe 1, Nachnamensanfang:**
  - Verglichen wird der Kern des Nachnamens ohne vorangestellte Zusätze („von
    Berg“ wird „Berg“), Graphem für Graphem nach `key`. Ein Graphem ist ein
    Grundzeichen mit folgenden Kombinationszeichen, Variantenselektoren und
    ZWJ-Folgen, ohne zusätzliche Abhängigkeit.
  - Jede Person erhält die kleinste Länge k ≥ 1, die sie von jedem anderen
    Nachnamen der Gruppe unterscheidet. Das ist 1 plus der längste gemeinsame
    Anfang mit einem anderen Mitglied.
  - Endet der Anfang vor einem Bindestrich, Leerzeichen oder Apostroph, wird er
    bis zum nächsten Buchstaben verlängert.
  - Fehlt höchstens ein Graphem zum ganzen Kern, wird der ganze Nachname
    gezeigt.
  - Ergebnis: „Anna Mü.“ mit Punkt oder „Anna Müller“ ohne Punkt.
  - Personen ohne Nachnamen behalten in der Gruppe die Basis allein. Sie
    unterscheiden sich, weil alle anderen einen Zusatz tragen.
- **Stufe 2, vollständiger Name:** Wer danach noch mit jemandem übereinstimmt,
  bekommt den vollständigen Namen. Das betrifft gleiche Nachnamen oder mehrere
  ohne Nachnamen. Bei einem Spitznamen als Basis steht der vollständige Name in
  Klammern: „Anna (Johanna Müller)“. Sonst steht er allein: „Anna Müller“.
- **Abschluss:** Alle Ergebnisse werden mit `key` verglichen, bis sich nichts
  mehr ändert. Wer noch mit jemandem übereinstimmt, bekommt `name`. Das betrifft
  etwa einen Spitznamen, der wörtlich „Anna M.“ lautet, oder Namen, die sich
  nur in NFC/NFD unterscheiden. Bleibt danach noch eine Doppelung, bekommt die
  jüngere Person (höhere ID) „ (2)“ angehängt. Das Ergebnis ist damit immer
  eindeutig.

| Personen (Vorname Nachname „Spitzname“)                           | Anzeigenamen                       |
| ----------------------------------------------------------------- | ---------------------------------- |
| Anna Müller, Tom Schmidt                                          | Anna, Tom                          |
| Anna Müller, Anna Schmidt                                         | Anna M., Anna S.                   |
| Anna Müller, Anna Maier, Anna Schmidt                             | Anna Mü., Anna Ma., Anna S.        |
| Anna Müller, Anna                                                 | Anna M., Anna                      |
| Anna Müller, Anna Müller-Schmidt                                  | Anna Müller, Anna Müller-S.        |
| Anna von Berg, Anna Becker                                        | Anna von Berg, Anna Bec.           |
| Johanna Müller „Anna“, Anna Müller                                | Anna (Johanna Müller), Anna Müller |
| Max Mustermann „Mäx“, Max Meyer                                   | Mäx, Max                           |
| Anna Müller (vollständiger Name „Anna Müller (Oma)“), Anna Müller | Anna Müller (Oma), Anna Müller     |
| „Oma Gerda“ (nur Spitzname)                                       | Oma Gerda                          |

Zur Zeile „Anna von Berg, Anna Becker“: Die Kerne „Berg“ und „Becker“ teilen
„Be“, also k = 3. „Ber“ ist nur ein Graphem kürzer als „Berg“, daher erscheint
der ganze Nachname „von Berg“. „Becker“ wird zu „Bec.“.

**Bewusst in Kauf genommen:** Kommt eine zweite Anna hinzu, wird aus „Anna“ der
Anzeigename „Anna M.“. Eindeutigkeit hat Vorrang. Das Formular zeigt diese
Auswirkung vor dem Speichern. Wer einen festen Anzeigenamen möchte, vergibt einen
Spitznamen.

## Personennamen in Dateinamen

### Namensform

Neue Einstellung `filename_person_name_form` in den App-Einstellungen, neben
`filename_person_joiner` und `filename_person_block_separator`. Sie gilt für
Liste, Zählung, Vorschau und Umbenennen:

| Wert              | Beschriftung             | Beispiel für Anna Maria Müller „Anni“ | Rückfall ohne den Teil                  |
| ----------------- | ------------------------ | ------------------------------------- | --------------------------------------- |
| `full` (Standard) | Vollständiger Name       | Anna Maria Müller                     | –                                       |
| `first`           | Vorname (Rufname)        | Anna                                  | Spitzname, Nachname, vollständiger Name |
| `nickname`        | Spitzname, sonst Vorname | Anni                                  | Vorname, Nachname, vollständiger Name   |

- **Standard und bisheriges Verhalten:** `full` ist Standard und benennt exakt
  wie bisher, mit denselben Vorschlägen und derselben Erkennung. Unbekannte
  gespeicherte Werte gelten als `full`.
- **Gleiche Form im selben Foto:** Bei `first` und `nickname` können zwei
  verschiedene Personen im selben Foto dieselbe Form haben, etwa zwei Annas.
  Dann unterscheidet der Anzeigenamen-Algorithmus nur die Personen dieses Fotos,
  mit der gewählten Form als Basis: „Anna M, Anna S“. Ein Foto mit nur einer
  Anna bekommt „Anna“. Doppelte Einträge werden über die Personen-ID entfernt,
  nicht über den Text.
- **Kein zusätzlicher Abkürzungspunkt:** Der Algorithmus setzt in Dateinamen
  keinen Punkt („Anna M“), damit kein „Anna M..jpg“ entsteht. Ein vom Anwender
  gespeicherter Punkt, etwa in „Kai P.“, bleibt erhalten.
- **Keine Anzeigenamen-Form:** Eine Form „wie in Face Manager angezeigt“ gibt
  es bewusst nicht. Sie hinge von allen Personen der Bibliothek ab und würde
  bei jeder neuen Anna alle Anna-Fotos erneut zum Umbenennen vorschlagen. Die
  fotobezogene Unterscheidung erreicht dasselbe Ziel stabil.
- **Kollisionen:** Erhalten zwei Fotos eines Ordners denselben neuen Namen,
  gilt wie bisher `batch_target_conflict` bzw. `target_exists`
  (`storage.py:5587-5615`). Sie werden übersprungen und nicht durchnummeriert.
- **Änderung zwischen Vorschau und Anwenden:** Ändern sich Namensform oder
  Namen dazwischen, berechnet das Anwenden die Kandidaten neu und meldet wie
  bisher `preview_changed` (`storage.py:5983-5994`).

### Vorhandenen Namensblock erkennen

Heute erkennt `_extract_trailing_person_names` einen vorhandenen Namensblock nur
über die aktuellen vollständigen Namen. Ein Wechsel der Namensform darf den
alten Block weder doppeln („IMG Anna Müller Anna.jpg“) noch fremde Wörter
ersetzen. Eine Liste aller denkbaren Formen ist keine Lösung: Sie würde im
Standard Wörter wie „Oma“ in „Besuch bei Oma.jpg“ fälschlich als Namen erkennen
und frühere Formen trotzdem verfehlen. Deshalb gilt:

1. **Gespeicherter Block:** Neue Spalte `image_location.person_name_suffix
TEXT NULL`. Beim Umbenennen speichert Face Manager in derselben Transaktion
   wie den neuen Pfad (`_publish_registered_rename`) den exakt angehängten Text
   einschließlich Trennzeichen, etwa `" Anna, Tom"`. Endet der aktuelle
   Dateistamm später genau auf diesen Text und bleibt davor Text übrig, wird
   genau dieser Block ersetzt. Das gilt unabhängig von späteren Änderungen an
   Namen, Spitznamen, Namensform, Trennzeichen oder Zuordnungen. Es gilt auch
   bei leerem Trennzeichen.
2. **Rückfall ohne gespeicherten Block:** Dateien, die vor dieser Version oder
   außerhalb von Face Manager benannt wurden, erkennt der Parser. Er kennt die
   vollständigen Namen der Personen im Foto und zusätzlich deren Formen in der
   **gewählten** Namensform. Bei `first` wird so „IMG Anna Müller, Tom
   Schmidt.jpg“ zu „IMG Anna, Tom.jpg“. Damit früher benannte Dateien ihre
   Basis behalten, erkennt er außerdem:
   - Groß- und Kleinschreibung sowie andere Unicode-Normalisierung (NFD, etwa
     von macOS). Der Text davor bleibt Byte für Byte erhalten.
   - Verbindungswörter wie „und“, „and“, „u.“ sowie `&` und `+` zwischen Namen.
   - Andere Trennzeichen vor dem Block, etwa „IMG_7_Anna Müller_Tom
     Schmidt.jpg“. Dieser Rückfall greift nur, wenn das eingestellte
     Trennzeichen keinen Block findet.
   - Vollständige Namen anderer Personen der Bibliothek, etwa wenn eine Person
     nicht mehr zugeordnet ist („IMG Anna Müller, Ben Becker.jpg“ → „IMG Anna
     Müller.jpg“).
   - Kurzformen der Personen im Foto (Vorname, Rufname, Spitzname), etwa
     „IMG Anna, Tom.jpg“ nach dem Wechsel zurück zu `full`.

   Kurzformen und andere Personen gelten nur in einem Block, der eindeutig eine
   Liste ist: mindestens zwei Namen, getrennt durch das eingestellte
   Verbindungszeichen, Komma, Semikolon, `&`, `+` oder ein Verbindungswort, und
   mindestens eine Person des Fotos. „Besuch bei Oma.jpg“ und „Urlaub mit Ben
   Becker.jpg“ bleiben so unverändert. Ist der Dateiname mit dem strengen
   Parser bereits genau richtig, bleibt er unverändert, auch wenn davor ein
   Name steht („Ausflug mit Tom Anna Müller, Tom Schmidt.jpg“).
   Nicht erkennbar sind Blöcke unter einem **früheren** Namen einer Person,
   denn Face Manager speichert keine Namenshistorie. Solche Dateien erhalten
   einen zusätzlichen Block, den die Vorschau vor dem Umbenennen zeigt. Nach
   der ersten Umbenennung mit dieser Version greift Regel 1.

3. „Nichts zu tun“ bleibt der Textvergleich `proposed == current`.
4. Wird der Dateiname außerhalb von Face Manager geändert, passt der
   gespeicherte Block nicht mehr und Regel 2 greift.

### Einstellungen und Dateinamen-Seite

- **Einstellungen → Dateinamen:** neue Karte „Welcher Name?“ vor „Zwischen
  Dateiname und Namen“.
  - Optionsgruppe mit den drei Formen und je einem Beispiel.
  - Die Live-Vorschau des Musters nutzt die Beispielpersonen „Anna Maria Müller
    (Spitzname Anni)“ und „Tom Schmidt“ statt „Kai“/„Regina“.
  - Gespeichert wird über denselben Knopf wie die Trennzeichen
    (`PATCH /api/settings` mit `filename_person_name_form`). Die Einstellung
    zählt zu den Umbenennungsschlüsseln (`rename_keys`, `app.py:2098`).
  - Ungültige Werte ergeben 400. Beide Antwortobjekte der Einstellungen
    (`app.py:2010-2031`, `2149-2170`) enthalten Wert und Standard.
- **Dateinamen-Seite (`ImageRenamePage`):**
  - Neben dem Muster steht die aktive Namensform mit Link „Ändern“ zu den
    Einstellungen.
  - Die Liste zeigt die Namen so, wie sie geschrieben werden, mit den
    vollständigen Namen als Tooltip.
  - Die Seite lädt bei `clusters`-Ereignissen neu, also auch nach
    Namensänderungen.
- Die Namensform wird wie Trennzeichen und Verbinder in `storage.py` gelesen.
  Die Kandidatenabfragen (`storage.py:5225-5241`, `5373-5393`) liefern dazu
  `p.id` und die Namensteile.

## Schnittstellen (Backend)

| Route                                                                                | Änderung                                                                                                                                                                                                                                                                                                                                      |
| ------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /api/persons`                                                                   | Bleibt eine Liste. Je Eintrag zusätzlich `first_name`, `last_name`, `nickname`, `name_needs_review`, `label`.                                                                                                                                                                                                                                 |
| `POST /api/persons/name-preview` (neu)                                               | Nimmt `person_id` (optional) mit `first_name`, `last_name`, `nickname` und optional `name` an. Liefert ohne Schreibzugriff: `label`, `name_conflict` (`{id, name}` einer anderen Person mit gleichem vollständigem Namen) und `affected` (`[{id, name, label_before, label_after}]`).                                                         |
| `GET/PATCH /api/settings`                                                            | Neues Feld `filename_person_name_form` mit `_default` und den erlaubten Werten. Ungültige Werte ergeben 400.                                                                                                                                                                                                                                  |
| `GET /api/person-directory`, `/{id}`                                                 | Einträge mit denselben Feldern einschließlich `label`. Neuer Parameter `needs_review`.                                                                                                                                                                                                                                                        |
| Dateinamen: `/api/image-renames`, `/count`, `/preview`, `/apply`                     | Nutzen die Namensform und den gespeicherten Block. `detected_person_names` enthält die geschriebenen Formen, neu `detected_person_full_names`.                                                                                                                                                                                                |
| Suche im Verzeichnis                                                                 | Jedes Wort der Suche muss als Teilzeichenfolge in Vorname, Nachname, Spitzname oder `name` vorkommen. Groß- und Kleinschreibung sowie Akzente zählen nicht, so wie bisher bei der Teilzeichenfolgensuche. „ller“ findet Müller weiterhin, „an mü“ findet Anna Müller. Neue SQLite-Funktion `person_search_text(first, last, nickname, name)`. |
| Sortierung im Verzeichnis                                                            | Bleibt nach `name` (`person_name_sort_key`), damit die Paginierung in SQL bleibt. Bei fast allen Personen beginnt `name` mit dem Anzeigenamen. Listen im Frontend wie Filterchips und Auswahllisten sortieren nach dem Anzeigenamen.                                                                                                          |
| `PATCH /api/persons/{id}`                                                            | Neu: `first_name`, `last_name`, `nickname`, `name_needs_review`, `expected_name` (Pflicht mit Teilen). Ein `name` ist nur dabei, wenn der vollständige Name sich ändern soll.                                                                                                                                                                 |
| `PATCH` ohne `name`                                                                  | Schreibt nur Teile, `name_parts_basis` bleibt gleich. Kein Trigger. Ereignis `clusters` mit `reason: "person_names"`.                                                                                                                                                                                                                         |
| `PATCH` mit `name`                                                                   | Bestehender Weg `rename_person` mit den Guards `expected_target_person_id` und `expected_source_name`. Teile und `name_parts_basis = name` in derselben Transaktion. Ereignis `clusters` wie bisher.                                                                                                                                          |
| `PATCH` mit kollidierendem `name`                                                    | 409 mit `{id, name}` der anderen Person. Der Anwender führt zusammen (bestehender Ablauf) oder ändert den vollständigen Namen, etwa in „Anna Müller (Oma)“.                                                                                                                                                                                   |
| `PATCH` nur mit `name` (ältere Clients, Tests)                                       | Wie bisher. `sync_person_name_parts` teilt danach neu auf.                                                                                                                                                                                                                                                                                    |
| Zuordnen per `person_name` (Gruppen, Gesichterstapel, manuelle Gesichter, Prüfziele) | Unverändert. Eine neu angelegte Person wird mit `split_person_name` aufgeteilt. Unsichere Fälle werden zur Prüfung markiert.                                                                                                                                                                                                                  |
| Antworten mit `person_name`                                                          | Unverändert. Das Frontend übersetzt über den Personenspeicher.                                                                                                                                                                                                                                                                                |

**Ereignisse:**

- Änderungen nur an Namensteilen senden `clusters` mit `reason: "person_names"`.
  Ein eigenes Thema entfällt. Spitznamenänderungen sind selten.
- Der Personenspeicher lädt bei jedem `clusters`-Ereignis neu. Damit
  sind alle Wege abgedeckt, die Personen anlegen, umbenennen, zusammenführen oder
  löschen, auch der Abgleich. Ein einzelnes `GET /api/persons` ist billig.
- Der Cache-Tag `persons` wird bei jedem Personenschreiben ungültig.

**Gemeinsame Bibliotheken:**

- Über die Leitung geht unverändert nur `person_name`. `Assignment` hat ein
  festes Schlüsselset (`shared_sync_reconcile.py:45-58`), ältere Gegenstellen
  bleiben deshalb kompatibel.
- Namensteile und Spitznamen bleiben lokal, wie Favoriten.
- Wird eine Person aus dem Abgleich angelegt, teilt `sync_person_name_parts` sie
  auf.

## Frontend

### Grundlagen

- **Personenspeicher `utils/personNames.ts`:**
  - Er lädt `GET /api/persons` je verifizierter Bibliotheks-ID beim Start, bei
    `clusters`-Ereignissen und beim Bibliothekswechsel.
  - Er ersetzt den 30-Sekunden-Cache von `listPersons`.
  - Er übernimmt `label` vom Server und rechnet selbst nichts.
  - Er sucht Personen zuerst über den exakten `name`, weil Antworten `p.name`
    unverändert zurückgeben. Danach sucht er über `key(name)`.
  - Der Platzhalter „Unbekannt“ bzw. `UNASSIGNED_FILTER_VALUE` umgeht den
    Speicher.
  - Er bietet folgende Hilfen:
    - `usePersonName(name)` liefert `{label, fullName, person}`.
    - `personLabel(name)` für Meldungen und aria-Texte.
    - `matchesPerson(person, query)` wendet dieselbe Regel an wie die
      Serversuche. Treffer am Wortanfang stehen vorn.
    - `comparePersons` sortiert nach dem Anzeigenamen mit
      `localeCompare("de", {sensitivity: "base"})`.
  - Diese Hilfen ersetzen `personKey(...).includes` in `PersonCombobox`,
    `LibraryFilterBar` und `ClusterList`.
- Solange der Speicher lädt, zeigen Listen den vollständigen Namen.
  Gesichtsmarken warten auf den Speicher, damit sie nicht nach dem Laden die
  Spur wechseln. Der Speicher lädt beim App-Start parallel zur Bibliothek.
- `utils/faceLabels.ts`: `faceLabelText` nutzt den Anzeigenamen. Die
  Breitenschätzung arbeitet damit automatisch mit kürzeren Texten.
- **Komponente `components/shared/PersonName.tsx`:**
  - Zeigt den Anzeigenamen und als Tooltip (`title`) den vollständigen Namen.
  - Ist sie Teil eines Bedienelements, erhält dieses einen zugänglichen Namen
    „Anna M., Anna Müller“. Es gibt keinen zusätzlichen versteckten Text, der
    doppelt vorgelesen würde.
  - Auf Touch-Geräten und per Tastatur ist der vollständige Name über das Profil
    und die zweite Zeile in Auswahllisten erreichbar.
- `PersonOption` in `PersonCombobox` wird um die Felder `label`, `fullName`,
  `firstName`, `lastName` und `nickname` erweitert.
- Arbeitsbereichsverlauf und Navigation (`ClusterPage.tsx:405`,
  `navigation.ts`) speichern weiterhin `name` und zeigen erst beim Rendern den
  Anzeigenamen.

### Personen bearbeiten

**„Person verwalten“ (`PersonManagement`)**

- **Felder:**
  - Vorname mit dem Hinweis „mit Zweitnamen“
  - Nachname
  - Spitzname mit dem Hinweis „wird statt des Vornamens angezeigt“
- **Vollständiger Name:** Darunter steht die Zeile „Vollständiger Name: Anna
  Müller · Ändern“.
  - Ändert der Anwender Vor- oder Nachnamen, schlägt das Formular den neuen
    vollständigen Namen „Vorname Nachname“ vor. Er wird nur gespeichert, wenn
    er sich wirklich ändert.
  - Eine Spitznamenänderung lässt den vollständigen Namen immer unverändert.
- **Live-Vorschau** über `name-preview`, 200 ms nach der letzten Eingabe:
  „Angezeigt als **Anna M.**“. Dazu kommen diese Hinweise:
  - Andere betroffene Personen: „Anna Schmidt wird künftig als ‚Anna S.‘
    angezeigt.“
  - **Gleicher vollständiger Name:** Es gibt zwei Wege.
    - „Zusammenführen“ nutzt den bestehenden Ablauf mit
      `expected_target_person_id`.
    - Oder der Anwender ergänzt den vollständigen Namen um einen Zusatz, etwa
      „Anna Müller (Oma)“ oder „Anna Müller jun.“. Damit sind zwei Personen mit
      gleichem Vor- und Nachnamen möglich, wie bisher.
- **Markierung „Namen prüfen“:** Bei markierten Personen zeigt das Formular
  einen Hinweis und gegebenenfalls die Doppelname-Alternative (siehe
  Migration).

**Schnellanlage (`PersonAssignment`)**

- Das eine Freitextfeld bleibt, denn Zuordnen muss schnell gehen. Treffer zeigen
  Anzeigename und vollständigen Namen.
- Ohne Treffer legt „‚Anna Maria Müller‘ anlegen und 3 zuordnen“ die Person an.
  Der Server teilt den Namen auf.
- Ist die Aufteilung unsicher, meldet die Bestätigung „Vor- und Nachname kannst
  du unter ‚Person verwalten‘ anpassen“ mit Link zum Formular.
- Das gilt für alle Gastgeber:
  - Gruppen
  - Vorschläge
  - Zuordnungsprüfung
  - manuelle Gesichter
  - Importprüfung

**Personenprofil**

- Die Überschrift zeigt den Anzeigenamen. Weicht der vollständige Name ab,
  steht er klein darunter, zusammen mit dem Spitznamen, falls einer gesetzt ist.
- Das Monogramm zeigt die Initialen von Vor- und Nachname. Ohne diese zeigt es
  die ersten zwei Buchstaben der Basis (`PersonDirectory.tsx:129`).

### Anzeige in allen Ansichten

| Ansicht                                                      | Anzeige                                                                                                                       | Vollständiger Name                                                          | Suche und Sortierung                                                                       |
| ------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| Personenübersicht (`PersonDirectory`)                        | Anzeigename auf der Karte                                                                                                     | Zweite Zeile bei Abweichung. Markierung „Namen prüfen“                      | Serversuche über alle Teile, Sortierung entspricht dem Anzeigenamen, Filter „Namen prüfen“ |
| Profil: Fotos, Prüfhinweise, Korrigieren                     | Überschrift                                                                                                                   | Untertitel                                                                  | –                                                                                          |
| Filter in Bilder und Dateinamen (`LibraryFilterBar`)         | Auswahl- und aktive Chips                                                                                                     | `title`. Zugänglicher Name „Personenfilter entfernen: Anna M., Anna Müller“ | `matchesPerson`, `comparePersons`. Der Filterwert bleibt `name`                            |
| Gespeicherte Filter                                          | Zusammenfassung mit Anzeigenamen                                                                                              | –                                                                           | Gespeichert bleibt `name`                                                                  |
| Gesichtsmarken (`FaceOverlay`, `ImageGrid`)                  | Anzeigename                                                                                                                   | `title`, zugänglicher Name                                                  | –                                                                                          |
| Galerie „Gesichtszuordnungen“                                | Anzeigename. Der Zusatz „(Gesicht N)“ bleibt wie bisher für dieselbe Person mehrfach im Foto                                  | `title`                                                                     | –                                                                                          |
| Gruppenbaum (`ClusterList`), Gruppenansicht (`ClusterPage`)  | Anzeigename                                                                                                                   | `title`                                                                     | `matchesPerson`. Gruppiert und aufgeklappt wird weiter über `name`                         |
| Auswahllisten (`PersonCombobox`)                             | Zeile 1: Anzeigename                                                                                                          | Zeile 2 grau: vollständiger Name und Spitzname, falls abweichend            | `matchesPerson`. Exakter Treffer auf Anzeigename, `name` oder Spitzname zuerst             |
| Vorschläge (`ReviewInbox`), Zuordnungsprüfung, Importprüfung | „Zuordnung zu Anna M.“                                                                                                        | `title`                                                                     | Stapel weiter über `name`                                                                  |
| „Ähnlicher Name“ in der Prüfung                              | Vollständige Namen, weil es um die Namen selbst geht                                                                          | –                                                                           | –                                                                                          |
| Aktionsverlauf, Archivreparatur                              | Anzeigename, wenn die Person lokal existiert, sonst der gespeicherte Name                                                     | `title`                                                                     | –                                                                                          |
| Abgleichsprüfung                                             | Name der Gegenstelle unverändert. Bei verknüpfter lokaler Person deren Anzeigename                                            | –                                                                           | –                                                                                          |
| Meldungen und Toasts                                         | Anzeigename                                                                                                                   | –                                                                           | –                                                                                          |
| Karte, Inhalts- und Ähnlichkeitssuche                        | „Person ‚Anna M.‘“ als Bereich                                                                                                | –                                                                           | –                                                                                          |
| Dateinamen umbenennen                                        | Filter mit Anzeigenamen. Liste und Vorschau zeigen die Namen in der gewählten Namensform, also so, wie sie geschrieben werden | Tooltip                                                                     | –                                                                                          |
| Einstellungen → Dateinamen                                   | Neue Auswahl „Welcher Name?“ (siehe Dateinamen)                                                                               | –                                                                           | –                                                                                          |

In schmalen Fenstern bleibt die bestehende Kürzung mit Auslassungspunkten als
Sicherung. Durch die kürzeren Anzeigenamen greift sie seltener.

### Hilfe, README und Versionshinweise

- `helpTopics.ts` → „Gesichtern Namen geben“ (`helpTopics.ts:104-121`): ein
  kurzer Hinweis zu Vorname, Nachname und Spitzname und wann der Nachname
  ergänzt wird. Anker auf „Person verwalten“.
- README: „Personenverzeichnis, Profil und Verwaltung“
  (`README.md:130-142`) und Zeile 151 anpassen. Screenshot
  `people-management.webp` im breiten und schmalen Fenster erneuern. Den
  Filter-Screenshot prüfen.
- `CHANGELOG.md` → `Unreleased` → `Neu`, zwei Einträge:
  - „Personen haben jetzt Vorname, Nachname und Spitzname. Überall erscheint ein
    kurzer Name, der den Nachnamen nur bei gleichen Vornamen ergänzt. Vorhandene
    Namen werden automatisch aufgeteilt.“
  - „Unter Dateinamen wählst du, ob vollständige Namen, nur Vornamen oder
    Spitznamen in die Dateinamen kommen. Bereits benannte Fotos werden dabei
    sauber umgestellt.“
- README „Dateinamen“: die Namensform beschreiben, Screenshot der Einstellungen
  prüfen. Hilfe „Dateinamen“ (`helpTopics.ts:195-205`) ergänzen.
- Die Changelog-Einträge beschreiben nach AGENTS.md nur das Ergebnis. Technik und
  Migration gehören in die Developer notes des PRs.

## Tests

Backend: `test_person_names.py` und Ergänzungen.

- **Aufteilung:** Alle Fixture-Fälle, NFD-Eingaben und die festgehaltene
  Unicode-Version.
- **Migration:**
  - Eine alte Datenbank ohne Spalten wird aufgeteilt, und `name` ist
    byte-gleich.
  - Ein zweiter Start ist idempotent.
  - Es entstehen keine Outbox-, Verlaufs- oder `shared_sync_invalidate_person`-
    Einträge und keine neue Vorschlagsgeneration.
  - Eine wiederhergestellte alte Sicherung wird aufgeteilt.
  - Nach einer Umbenennung durch eine simulierte ältere Version (abweichende
    `name_parts_basis`) wird neu aufgeteilt.
  - `test_shared_sync_outbox.py:150` befüllt `person` positionsweise und wird
    auf benannte Spalten umgestellt.
- **Schreiben:**
  - PATCH nur mit Teilen: `name` ist nicht im Update. Der Test prüft das über
    die Trigger.
  - PATCH mit neuem `name`: Guards, Zusammenführung, 409 bei Kollision,
    Längengrenzen.
  - Zuordnen mit neuem Namen: Die Person wird aufgeteilt, unsichere Fälle
    werden markiert.
  - Zusammenführen: Die Zielperson behält ihre Teile.
  - Abgleich: Eine angelegte Person wird aufgeteilt, `Assignment` ist
    unverändert.
- **Verzeichnis:**
  - Suche über Teile, darunter die Teilzeichenfolge „ller“ und mehrere Wörter.
  - Filter `needs_review` mit Paginierung.
- **Dateinamen:**
  - Alle drei Namensformen, jeweils mit Rückfällen. `full` ist byte-gleich mit
    dem bisherigen Verhalten, gemessen an den bestehenden Tests in
    `test_filename_rename_preview.py`.
  - Zwei Annas im selben Foto ergeben „Anna M“ und „Anna S“, ein Foto mit nur
    einer Anna ergibt „Anna“.
  - Kein Abkürzungspunkt.
  - Wechsel von `full` auf `first` ersetzt „Anna Müller, Tom Schmidt“ durch
    „Anna, Tom“, sowohl über den gespeicherten Block als auch über den Rückfall
    ohne gespeicherten Block. Das gilt auch, wenn die Längenbegrenzung zuvor
    Namen weggelassen hat.
  - Gespeicherter Block: Er wird nach Spitznamenänderung, Neuzuordnung und mit
    leerem Trennzeichen ersetzt. „Besuch bei Oma.jpg“ bleibt bei `full`
    unverändert.
  - Rückwechsel funktioniert, nach dem Umbenennen gibt es keinen erneuten
    Vorschlag.
  - Text, der zufällig wie ein Vorname aussieht, aber keiner Person des Fotos
    gehört, bleibt erhalten.
  - Die Einstellung wird geprüft und gespeichert. Ein unbekannter Wert gilt als
    `full`. `test_settings_api.py:328` bleibt gültig, weil storage die
    Einstellung selbst liest.
- **Bestehender Test:** `test_shared_sync_outbox.py:150` fügt Personen ohne
  Spaltennamen ein und wird auf benannte Spalten umgestellt.
- **Anzeigename:** Alle Beispiele aus der Tabelle. Eigenschaftstest: Ergebnisse
  sind über zufällige Personenmengen immer eindeutig. Dazu Graphemfälle und die
  Vorschau mit betroffenen Personen.
- **Rückgängig:** Ein Verlaufseintrag lässt sich nach einer reinen
  Spitznamenänderung weiter rückgängig machen.

Frontend:

- **Einheit:**
  - `matchesPerson`, `comparePersons`.
  - Speicher: Suche über den exakten Namen, „Unbekannt“, Ereignisse,
    Bibliothekswechsel.
- **Neuer Browserablauf `tests/person-names-flow.cjs`:**
  - Bearbeiten mit Vorschau und betroffener Person.
  - Kollision des vollständigen Namens mit Zusatz statt Zusammenführung.
  - Schnellanlage mit unsicherer Aufteilung.
  - Hinweis und Filter „Namen prüfen“.
  - Zwei Annas in Filterchips und Gesichtsmarken.
  - Tooltip und zugänglicher Name.
  - Kompaktes Fenster mit 320 CSS-Pixeln.
  - Namensform in den Einstellungen wählen, die Dateinamen-Liste zeigt dann
    Vornamen.
- Bestehende Abläufe, die `/api/persons` nachbilden, erhalten die neuen Felder.
  Andernfalls fällt der Speicher auf `name` zurück.

## Abnahme

- `./scripts/check-all.sh` grün, gezielte Backendtests, `./scripts/check-ui.sh`
  mit dem neuen Ablauf.
- Manuell mit einer Kopie einer echten älteren Bibliothek:
  - Aufteilung prüfen.
  - Keine Änderung an Dateinamen-Vorschau, gespeicherten Filtern und Rückgängig.
  - Gemeinsame Bibliothek mit einer älteren Gegenstelle.
- Desktop- und kompaktes Fenster, Tastatur, Textzoom.
- Dateinamen mit allen drei Formen an einer Kopie echter Fotos umbenennen und
  zurückwechseln.

## Nicht Teil dieses Umfangs

- Sortierung nach Nachnamen, Reihenfolge „Familienname zuerst“, Titel als
  eigenes Feld, Geburtsdatum als Unterscheidung.
- Abgleich von Namensteilen und Spitznamen zwischen gemeinsamen Bibliotheken.
  Das braucht eine neue Protokollversion.
- Umstellung von Filtern, gespeicherten Filtern und Zuordnungen von `name` auf
  Personen-IDs.
- Hinweis auf mögliche Dubletten wie „Anna“ und „Anna Müller“ nach der
  Migration. Das wäre eine sinnvolle Ergänzung für die Zuordnungsprüfung
  („Ähnliche Personennamen“).

## Review-Ergebnis

**Recherche.** Apple (Kurzname mit Spitznamen-Vorrang), Slack (Anzeigename und
stabile Kennung) und W3C (keine Pflichtfelder, Spitzname als Ausweg)
bestätigten das Modell aus gespeicherten Teilen und berechneter Anzeige.

Für Apple Fotos, Google Fotos und Immich ließ sich keine dokumentierte
Disambiguierung finden. Immich führt Name und Geburtsdatum. Den adaptiven
Nachnamensanfang („Anna Mü.“) leitet dieser Plan deshalb selbst her.

Die Recherche empfahl eine Berechnung je Ansicht. Verworfen wurde sie zugunsten
gleicher Namen in allen Ansichten. Die Auswirkung bei neuen Personen zeigt das
Formular vor dem Speichern.

**Unabhängiges Review gegen den Code.** Bestätigt wurden:

- `name` als Kennung
- keine neuen Felder im Abgleich
- Migration ohne Trigger-Nebenwirkungen
- globale Anzeigenamen
- stabile Dateinamen im Standard

Übernommene Korrekturen:

- `name` wird nicht mehr aus den Teilen zusammengesetzt. Eine Spitznamen- oder
  Prüfänderung hätte sonst Verlauf, Rückgängig, Dateinamenerkennung und
  gespeicherte Filter gebrochen und Abgleichs-Trigger ausgelöst. Grundlage sind
  `face_action_history.py:271-273`, `archive_repair.py:807-808`,
  `filename_format.py:41-111` und `shared_sync_apply.py:80`.
- Gleichnamige Personen bleiben über einen Zusatz im vollständigen Namen
  möglich.
- `name_parts_basis` statt „alle Teile leer“, für Rückkehr zu älteren
  Versionen und Umbenennungen über alte Wege. `name_origin` entfällt.
- Gruppierung ohne Akzentfaltung. Abschluss mit Fixpunkt und Zähler.
  Graphemweiser Vergleich. Kein Anfang, der auf einem Bindestrich endet.
- Weitere Aufteilungsregeln: Anführungszeichen, Titel, „und“, Emoji, Folgen von
  Zusätzen, großgeschriebene Zusätze, Komma als unsicher.
- Exakte Namenssuche im Speicher, Sonderfall „Unbekannt“. `/api/persons` bleibt
  eine Liste.
- Der Speicher lädt auch bei `clusters`-Ereignissen.
- Sortierung und Suche im Verzeichnis per SQLite-Funktion, damit die
  Paginierung in SQL bleibt. Die Teilzeichenfolgensuche bleibt erhalten.
- Vereinfachungen:
  - keine Teilparameter an Zuordnungsrouten
  - Prüffilter statt eigenem Dialog
- Zusammenführen behält die Teile der Zielperson.
- Zugänglicher Name ohne doppelte Ansage. Gesichtsmarken warten auf den
  Speicher.
- Hilfe, README und Changelog nach AGENTS.md.

**Erweiterung um die Namensform in Dateinamen.** Die wählbare Namensform für
Dateinamen ist der Hauptgrund der Änderung. Dadurch wird der Anzeigename im
Backend berechnet: Die Form „Anzeigename“ und die fotobezogene Unterscheidung
brauchen ihn dort. Die Vorschau im Formular fragt deshalb wieder den Server. Der
erste Review-Vorschlag „nur im Frontend“ ist damit überholt. Der Grundsatz
„eine Implementierung“ bleibt.

Die Erkennung vorhandener Namensblöcke prüft alle Formen der Personen im Foto.
Ohne das würde ein Wechsel der Namensform Namen doppelt anhängen.

**Zweites unabhängiges Review (gesamter Plan mit Dateinamen).** Bestätigt:

- Neuberechnung beim Anwenden mit `preview_changed`
- Kollisionsbehandlung im Ordner
- Migration ohne Trigger-Nebenwirkungen
- Fixpunkt des Anzeigenamens

Übernommen:

- **Gespeicherter Block statt Formenliste.** Die Liste aller Formen hätte
  im Standard fremde Wörter wie „Oma“ ersetzt und frühere Formen trotzdem
  verfehlt. Jetzt speichert `image_location.person_name_suffix` den
  geschriebenen Block. Der bisherige Parser bleibt als Rückfall und kennt nur
  die vollständigen Namen und die gewählte Form. Das deckt auch ein leeres
  Trennzeichen ab.
- **Keine Dateinamen-Form „Anzeigename“.** Sie würde bei jeder neuen
  gleichnamigen Person Massenvorschläge auslösen.
- **Einstellungs-API vollständig:** Umbenennungsschlüssel, beide
  Antwortobjekte und Rückfall auf `full`.
- **Kandidatenabfragen und Punkt:** Sie liefern IDs und Namensteile. Der
  Abkürzungspunkt entfällt nur dort, wo der Algorithmus ihn setzt.
- **Kein Ereignisthema `persons`, nur `clusters` mit Grund.**
- **Gekürzt:**
  - `keep_separate`, stattdessen Zusatz im vollständigen Namen
  - `qualified`
  - eigener Sortierschlüssel
  - Doppelname-Schaltfläche
  - „y“-Regel
  - festgehaltene Unicode-Version
- **`name` wird nicht auf NFC umgestellt.** `_resolve_person_id` vergleicht
  mit `LOWER(TRIM(name))`, eine Umstellung würde Dubletten erzeugen.
- **Testkorrektur in `test_shared_sync_outbox.py:150`.**

**Befund bei der Umsetzung.** In einer Beispielbibliothek zeigte „Eileen Marie
Collins“ den Anzeigenamen „Eileen Marie“. Weil das Feld Vorname auch Zweitnamen
enthält, nutzen Anzeigename und die Dateinamen-Form „Vorname“ nur das erste Wort
des Vornamens, den Rufname. Wer anders gerufen wird, vergibt einen Spitznamen.
