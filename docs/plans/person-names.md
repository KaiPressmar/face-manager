# Vorname, Nachname und Spitzname für Personen

Ausgangspunkt ist `develop` nach PR #252. Personen haben heute genau ein Feld
`person.name`. Anwender tragen dort mal nur den Vornamen, mal den vollen Namen
ein. Volle Namen machen Filter, Chips und Gesichtsmarken lang. Künftig lassen
sich Vorname, Nachname und Spitzname getrennt pflegen. Jede Ansicht zeigt einen
kurzen, **immer eindeutigen** Anzeigenamen. Bestehende Bibliotheken werden
automatisch und verlustfrei migriert.

ENTWURF – vor dem unabhängigen Review.

## Grundsätze

1. **Gespeicherte Namensteile, berechneter Anzeigename.** Gespeichert werden
   Vorname (inklusive Zweitnamen), Nachname und Spitzname. Der Anzeigename wird
   nie gespeichert, sondern bei Bedarf aus allen Personen der Bibliothek
   berechnet. Apple Kontakte trennt genauso zwischen gespeicherten Namensteilen
   und der „Kurzname“-Darstellung. [Apple Kurzname](https://support.apple.com/HT202590)
2. **`person.name` bleibt die stabile, eindeutige Kennung.** Er enthält den
   vollständigen Namen und bleibt eindeutig, unabhängig von Groß- und
   Kleinschreibung. Filter, gespeicherte Filter, Zuordnungen, der
   Aktionsverlauf, die Archivreparatur, das Umbenennen von Dateien und der
   Abgleich gemeinsamer Bibliotheken arbeiten weiter damit. Das Frontend
   übersetzt ihn nur für die Anzeige. So bleiben die vielen namensbasierten
   Verträge unverändert, und das Risiko der Umstellung sinkt erheblich.
3. **Eindeutig nur dort, wo nötig.** Ein Vorname allein reicht, solange er
   eindeutig ist. Vom Nachnamen wird nur so viel ergänzt, wie zur Unterscheidung
   nötig ist („Anna M.“, „Anna Mü.“, „Anna Ma.“). Das entspricht dem Muster
   „Vorname und Initiale des Nachnamens“ von Apple, ist aber adaptiv. Slack
   zeigt den Anzeigenamen und den vollen Namen zusätzlich, verweist intern aber
   über die ID. [Slack Anzeigename](https://slack.com/help/articles/216360827-Change-your-display-name)
4. **Global statt je Ansicht.** Der Anzeigename wird über alle Personen der
   Bibliothek berechnet, nicht über die gerade sichtbaren. Dieselbe Person
   heißt in Filter, Gesichtsmarke, Profil und Galerie gleich. Eine Berechnung
   je Ansicht wäre zwar kürzer, würde dieselbe Person aber je nach Filter
   unterschiedlich benennen.
5. **Der volle Name ist immer erreichbar.** Er erscheint als Tooltip, als
   zweite Zeile in Auswahllisten und im zugänglichen Namen, wann immer der
   Anzeigename kürzer ist.
6. **Nichts ist Pflicht außer einem Namen.** Mindestens Vorname, Nachname oder
   Spitzname muss gesetzt sein. Personen mit nur einem Namen, Familiennamen
   zuerst oder Namen ohne Initialen bleiben möglich: Der Spitzname gewinnt immer.
   [W3C Personal names around the world](https://www.w3.org/International/questions/qa-personal-names)

## Datenmodell

Neue, optionale Spalten in `person` (Muster `PRAGMA table_info` + `ALTER TABLE
ADD COLUMN` in `_initialize_schema`):

| Spalte | Typ | Bedeutung |
| --- | --- | --- |
| `first_name` | `TEXT NULL` | Vorname inklusive Zweitnamen („Anna Maria“) |
| `last_name` | `TEXT NULL` | Nachname inklusive Namenszusatz und Doppelnamen („von Berg“, „Müller-Schmidt“, „Müller Schmidt“) |
| `nickname` | `TEXT NULL` | Spitzname; hat Vorrang in der Anzeige |
| `name_origin` | `TEXT NULL` | `user`, `migrated`, `migrated_review`, `shared` |

- `name` bleibt `NOT NULL` und eindeutig (`idx_person_name_normalized`). Beim
  Speichern der Namensteile setzt der Server `name = Vorname + " " +
  Nachname` mit bereinigten Leerzeichen. Ohne beides gilt `name = Spitzname`.
- Leere Zeichenketten werden als `NULL` gespeichert. Jedes Feld wird bereinigt
  (NFC, Leerzeichen am Rand entfernt, mehrfache Leerzeichen zusammengefasst)
  und darf höchstens 255 Zeichen lang sein.
- Ein Spitzname darf mehrfach vorkommen. Der Algorithmus unterscheidet ihn
  trotzdem (siehe unten), und das Formular weist auf die Doppelung hin.

## Migration bestehender Bibliotheken

### Wann

`_migrate_person_name_parts(cur)` läuft in `_initialize_schema` nach
`_ensure_person_name_indexes`. Es bearbeitet jede Zeile, bei der `first_name`,
`last_name` und `nickname` alle `NULL` sind. Dadurch gilt:

- Es ist idempotent: Ein zweiter Start ändert nichts.
- Eine wiederhergestellte ältere Sicherung wird beim Öffnen ebenfalls migriert.
- Personen, die eine ältere App-Version in einer bereits migrierten Datenbank
  angelegt hat, werden beim nächsten Start nachgezogen.
- `name` wird **nie** verändert. Verlauf, gespeicherte Filter, Dateinamen,
  Archivreparatur und Abgleich sehen exakt dieselben Werte wie vorher.
- Die Migration löst keine Trigger aus, weil sie `name` nicht ändert. Es gibt
  daher keine Abgleichsmarkierung und keine neue Vorschlagsgeneration.

### Wie: Aufteilung von `name`

Eine einzige Funktion `split_legacy_person_name(name) -> NameParts(first,
last, nickname, uncertain)` in `backend/services/person_names.py`. Sie ist
deterministisch, damit alle Rechner einer gemeinsamen Bibliothek identisch
migrieren. Annahme laut Anforderung: Fast immer steht nur ein Vorname oder
Vorname und Nachname im Feld.

Regeln, in dieser Reihenfolge:

1. **Bereinigen:** NFC, Leerzeichen zusammenfassen. Wörter werden an
   Leerzeichen getrennt. Bindestriche verbinden („Müller-Schmidt“,
   „Hans-Peter“ bleiben ein Wort).
2. **Kein Personenname erkennbar** (enthält Ziffern, `&`, `+`, `/`, Klammern
   oder beginnt mit „Familie“): Der ganze Text wird Spitzname. Vor- und
   Nachname bleiben leer, `uncertain`. Die Anzeige bleibt unverändert.
3. **Komma-Schreibweise** „Müller, Anna“ mit genau einem Komma: links
   Nachname, rechts Vorname.
4. **Ein Wort** („Anna“): Vorname. Sicher.
5. **Verwandtschafts- oder Anredewort vorn** (Oma, Opa, Uroma, Uropa, Tante,
   Onkel, Mama, Papa, Mutti, Vati, Herr, Frau): Der ganze Text wird Spitzname,
   damit „Oma Gerda“ so angezeigt wird wie bisher. Der Rest wird nach den Regeln
   6–8 aufgeteilt. Nach „Herr“ oder „Frau“ ist ein einzelnes Wort ein Nachname,
   sonst ein Vorname. `uncertain`.
6. **Zwei Wörter** („Anna Müller“, „Anna M.“): Vorname und Nachname. Sicher.
   Ein abgekürzter Nachname („M.“) bleibt so gespeichert.
7. **Namenszusätze:** Kleingeschriebene Wörter aus `von, van, de, der, den, del,
   della, di, da, du, le, la, zu, zur, vom, zum, ten, ter, y` direkt vor dem
   letzten Wort gehören zum Nachnamen („Ludwig van Beethoven“ → „Ludwig“ / „van
   Beethoven“). Sicher. Das erste Wort ist nie ein Zusatz.
8. **Drei oder mehr Wörter ohne Zusatz** („Anna Maria Müller“): Das letzte Wort
   ist der Nachname, alles davor der Vorname mit Zweitnamen. In Deutschland
   werden Doppelnamen meist mit Bindestrich geschrieben, der Zweitname ist daher
   die wahrscheinlichere Lesart. `uncertain`, weil „Anna Müller Schmidt“ ein
   Doppelname ohne Bindestrich sein kann.

Ergebnis: `name_origin = migrated` oder `migrated_review` (bei `uncertain`).

Testvektoren liegen in `backend/tests/fixtures/person_name_split_cases.json`.
Das Backend prüft sie mit pytest. Die Schnellanlage im Frontend nutzt dieselbe
Funktion über die Vorschau-Schnittstelle.

### Prüfen unsicherer Fälle

- In **Personen** erscheint ein zurückhaltender Hinweis, solange Personen mit
  `migrated_review` existieren: „Bei n Personen konnten Vor- und Nachname nicht
  sicher erkannt werden. Prüfen“.
- Der Dialog „Namen prüfen“ listet je Person den bisherigen Namen und die
  vorgeschlagenen Felder Vorname / Nachname / Spitzname zum Bearbeiten. Bei
  Regel 8 bietet ein Umschalter die Alternative „Zweitname“ oder „Doppelname“
  an („Anna Maria | Müller“ ↔ „Anna | Maria Müller“).
- „Alle übernehmen“ setzt `name_origin = user`. Einzelne Zeilen lassen sich
  bestätigen oder bearbeiten. „Später“ blendet den Hinweis für die Sitzung aus.
  Die Anzeige funktioniert auch ohne Prüfung.
- Ändert die Prüfung Vor- oder Nachnamen so, dass sich der zusammengesetzte Name
  ändert, ist das eine normale Umbenennung (siehe Bearbeiten).

## Anzeigename (Algorithmus)

`compute_person_labels(persons) -> dict[id, Label(label, full_name, qualified)]`
in `services/person_names.py`. Es ist die einzige Implementierung und wird mit
dem Personencache neu berechnet.

- `fold(s)` = NFKD, Kombinationszeichen entfernt, `casefold`, Leerzeichen
  zusammengefasst. Damit gelten „Änne“ und „Anne“ als gleich, weil sie sonst
  leicht verwechselt würden.
- **Basis** = Spitzname, sonst Vorname, sonst Nachname, sonst `name`.
- Personen mit gleicher `fold(Basis)` bilden eine Gruppe. Eine einzelne Person
  zeigt nur die Basis: „Anna“.
- **Stufe 1 – Nachnamensanfang:** Für jede Person der Gruppe mit Nachnamen gilt
  der Kern ohne vorangestellte Zusätze („von Berg“ → „Berg“). Sie bekommt die
  kürzeste Länge k ≥ 1, deren Anfang sich von allen anderen Nachnamen der
  Gruppe unterscheidet (k = 1 + längster gemeinsamer Anfang). Gezählt wird in
  Zeichen nach NFC, nicht in Bytes. Ist k kürzer als der Kern: „Anna Mü.“.
  Sonst der ganze Nachname ohne Punkt: „Anna Müller“.
- **Stufe 2 – voller Name:** Wer nach Stufe 1 noch mit jemandem
  übereinstimmt (gleicher Nachname oder keiner), bekommt den vollen Namen. Wenn
  die Basis ein Spitzname war, steht er in Klammern dahinter: „Anna (Johanna
  Müller)“. Ohne Spitznamen ist es der volle Name selbst: „Anna Müller“.
- **Schutz:** Bleiben danach noch Doppelungen über alle Gruppen hinweg (etwa ein
  Spitzname, der wörtlich „Anna M.“ lautet), wird `name` verwendet. `name` ist
  eindeutig, also ist das Ergebnis immer eindeutig.
- `qualified = true`, sobald Stufe 1 oder 2 gegriffen hat. Damit kann die
  Oberfläche erklären, warum ein Nachname erscheint.

Beispiele:

| Personen | Anzeigenamen |
| --- | --- |
| Anna Müller, Tom Schmidt | Anna, Tom |
| Anna Müller, Anna Schmidt | Anna M., Anna S. |
| Anna Müller, Anna Maier, Anna Schmidt | Anna Mü., Anna Ma., Anna S. |
| Anna Müller, Anna (nur Vorname) | Anna M., Anna |
| Johanna Müller „Anna“, Anna Müller | Anna (Johanna Müller), Anna Müller |
| Max Mustermann „Mäx“, Max Meyer | Mäx, Max |
| Oma Gerda (nur Spitzname) | Oma Gerda |

Bewusst in Kauf genommen: Kommt eine neue Anna hinzu, wechselt die bisherige
„Anna“ zu „Anna M.“. Das ist gewollt, weil Eindeutigkeit Vorrang hat. Wer
einen festen Namen möchte, vergibt einen Spitznamen.

## Schnittstellen

| Route | Änderung |
| --- | --- |
| `GET /api/persons` | Je Person zusätzlich `first_name`, `last_name`, `nickname`, `label`, `full_name`, `qualified`, `needs_name_review`. Dazu `revision` für den Client-Speicher. |
| `GET /api/person-directory` | Einträge mit denselben Zusatzfeldern. Die Suche trifft Vorname, Nachname, Spitzname, `name` und Anzeigenamen, jedes Wort als Anfang, ohne Akzente („an mü“ findet Anna Müller). Sortiert wird nach dem gefalteten Anzeigenamen, dann nach `name`. |
| `PATCH /api/persons/{id}` | Nimmt neben `name` auch `first_name`, `last_name`, `nickname` an. Der Server setzt `name` neu zusammen. Ändert sich `name`, läuft der bestehende Umbenennungs- und Zusammenführungsweg mit den Guards `expected_target_person_id` und `expected_source_name`. Sonst werden nur die Namensteile geschrieben. `name_origin = user`. |
| `POST /api/persons/name-preview` (neu) | Für Personen-ID (optional) und Felder bzw. Freitext: zusammengesetzter `name`, Anzeigename, Kollision mit vorhandener Person (Zusammenführung), gleich lautender Spitzname, **und welche anderen Personen dadurch einen anderen Anzeigenamen bekommen**. Ohne Schreibzugriff. |
| `POST /api/persons/name-review` (neu) | Bestätigt mehrere Personen auf einmal mit `{id, first_name, last_name, nickname, expected_name}`. Bei einer Kollision gibt es 409 je Zeile. |
| Zuordnen per `person_name` (Cluster, Gesichterstapel, manuelle Gesichter, Prüfziele) | Bleibt unverändert. Optional `first_name/last_name/nickname` für eine **neu angelegte** Person. Fehlen sie, gilt die Aufteilung aus der Migration mit `name_origin = user`, weil der Anwender die Vorschau gesehen hat. |
| Alle Antworten mit `person_name` | Bleiben unverändert. Das Frontend übersetzt über den Personenspeicher. |

Ereignisse: Ein neues Thema `persons` mit `{library_id, revision}` wird nach
jeder Änderung an Namensteilen, Anlage, Umbenennung, Zusammenführung und Löschung
gesendet. Eine reine Spitznamenänderung löst kein `clusters`-Ereignis aus,
weil das volle Neuladungen anstößt.

Gemeinsame Bibliotheken: Über die Leitung geht weiter nur `person_name`. Ältere
Gegenstellen bleiben kompatibel, weil `Assignment` ein festes Schlüsselset hat.
Eine aus dem Abgleich angelegte Person wird mit `split_legacy_person_name`
aufgeteilt (`name_origin = shared`). Spitznamen und die Aufteilung bleiben
lokal, wie Favoriten. Die Trigger beobachten weiter nur `name`. Das ist richtig,
weil nur `name` übertragen wird.

## Frontend

### Grundlagen

- `utils/personNames.ts` (Personenspeicher): Er lädt `/api/persons` je
  verifizierter Bibliotheks-ID und hält Zuordnungen `name-key → Person` und
  `id → Person`. Er lädt bei `persons`-Ereignissen und Bibliothekswechsel neu.
  Er ersetzt den 30-s-Cache von `listPersons`. Hilfen:
  - `usePersonLabel(nameOrId)` → `{label, fullName, qualified}`. Das ist die
    einzige Quelle für Anzeigenamen. Solange nichts geladen ist, wird `name`
    zurückgegeben.
  - `personLabel(name)` für Nicht-React-Code (Toasts, aria-label).
  - `matchesPerson(person, query)`: Jedes Wort der Suche trifft den Anfang eines
    Wortes in Vorname, Nachname, Spitzname, `name` oder Anzeigename, ohne
    Akzente. Das ersetzt `personKey(...).includes` in `PersonCombobox`,
    `LibraryFilterBar` und `ClusterList`.
  - `comparePersons(a, b)`: Sortierung nach dem Anzeigenamen mit
    `localeCompare("de", {sensitivity: "base"})`.
- `utils/faceLabels.ts`: `faceLabelText` nutzt den Anzeigenamen. Die
  Breitenschätzung der Gesichtsmarken arbeitet damit automatisch mit kürzeren
  Texten.
- Neue Komponente `components/shared/PersonName.tsx`: Sie rendert den
  Anzeigenamen mit `title` und einem visuell versteckten vollen Namen, wenn
  `label ≠ fullName`. Sie wird überall eingesetzt, wo heute `person_name`
  direkt steht.
- `PersonOption` in `PersonCombobox` wird um `label`, `fullName`,
  `firstName`, `lastName` und `nickname` erweitert.

### Personen bearbeiten

- **„Person verwalten“ (`PersonManagement`)**: Statt eines Namensfeldes gibt es
  Vorname, Nachname und Spitzname mit den Hilfetexten „Inklusive Zweitnamen“
  und „Wird statt des Vornamens angezeigt“. Darunter steht eine Live-Vorschau
  über `name-preview`: „Angezeigt als **Anna M.** · Vollständiger Name: Anna
  Müller“. Darunter stehen Hinweise:
  - Kollision des vollen Namens → der bestehende Zusammenführungsablauf
    („Anna Müller gibt es schon. Zusammenführen?“).
  - Gleicher Spitzname → Hinweis ohne Sperre.
  - Andere betroffene Personen → „Anna Schmidt wird künftig als ‚Anna S.‘
    angezeigt.“
- **Schnellanlage (`PersonAssignment`)**: Das eine Freitextfeld bleibt, denn
  Zuordnen muss schnell gehen. Ist kein Treffer vorhanden, zeigt die
  Aktionszeile die Aufteilung: „‚Anna Maria Müller‘ anlegen (Vorname Anna Maria
  · Nachname Müller) und 3 zuordnen“. Über „Namen anpassen“ klappen die drei
  Felder auf. Das gilt für alle Gastgeber: Gruppen, Vorschläge, Prüfung,
  manuelle Gesichter und Importprüfung.
- **Personenprofil**: Die Überschrift ist der Anzeigename. Darunter stehen klein
  der volle Name und gegebenenfalls „Spitzname“. Das Porträt-Monogramm nimmt
  die Initialen von Vor- und Nachname, sonst die ersten zwei Buchstaben der
  Basis.
- **Prüfhinweis nach dem Update** in Personen (siehe Migration).

### Anzeige in allen Ansichten

| Ansicht | Anzeige | Voller Name | Suche / Sortierung |
| --- | --- | --- | --- |
| Personenübersicht (`PersonDirectory`) | Karte: Anzeigename | Zweite Zeile, wenn qualifiziert oder Spitzname | Server-Suche über alle Teile, sortiert nach Anzeigename |
| Profil (Fotos, Prüfhinweise, Korrigieren) | Überschrift Anzeigename | Untertitel | – |
| Filter in Bilder und Dateinamen (`LibraryFilterBar`) | Chips und aktive Chips: Anzeigename | `title`, aria-label „Personenfilter entfernen: Anna M. (Anna Müller)“ | `matchesPerson`, `comparePersons`; Filterwert bleibt `name` |
| Gespeicherte Filter | Zusammenfassung mit Anzeigenamen | – | Gespeichert bleibt `name` |
| Gesichtsmarken (`FaceOverlay`, `ImageGrid`) | Anzeigename | `title` | – |
| Galerie „Personen im Foto“ | Anzeigename. Der Zusatz „(Gesicht N)“ nur noch, wenn **dieselbe** Person zweimal im Foto ist | `title` | – |
| Gruppenbaum (`ClusterList`), Gruppenansicht (`ClusterPage`) | Anzeigename | `title` | `matchesPerson`; Gruppierung weiter über `name` |
| Auswahllisten (`PersonCombobox`) | Zeile 1 Anzeigename | Zeile 2 grau: voller Name und Spitzname, falls abweichend | `matchesPerson`; exakter Treffer auf Anzeigename, `name` oder Spitzname zuerst |
| Vorschläge (`ReviewInbox`), Zuordnungsprüfung, Importprüfung | „Zuordnung zu Anna M.“ | `title` | – |
| Ähnliche Namen (Prüfung) | Volle Namen, weil es dort um die Namen selbst geht | – | – |
| Aktionsverlauf, Archivreparatur, Abgleichsprüfung | Anzeigename für lokale Personen. Fremde Namen aus dem Abgleich unverändert | `title` | – |
| Toasts und Statusmeldungen | Anzeigename | – | – |
| Karte, Inhalts- und Ähnlichkeitssuche | Bereichsname „Person ‚Anna M.‘“ | – | – |
| Dateinamen umbenennen | Liste und Vorschau zeigen den Anzeigenamen. **In den Dateinamen geschrieben wird weiterhin `name`** | – | – |
| Einstellungen → Dateinamen | Beispielnamen unverändert | – | – |

### Hilfe und Texte

- `helpTopics.ts`: Abschnitt „Personen“ erklärt Vorname, Nachname und
  Spitzname und wann Face Manager den Nachnamen ergänzt. Der Schritt
  „Gesichtern Namen geben“ nennt „Namen anpassen“.
- README „Personen“: ein Absatz mit Beispiel. Screenshots von Filter und
  Personenverwaltung prüfen.
- `CHANGELOG.md` → `Unreleased` → `Neu`: „Personen erhalten Vorname, Nachname
  und Spitzname. Überall erscheint ein kurzer Name, der nur bei gleichen
  Vornamen so viel vom Nachnamen zeigt, wie zur Unterscheidung nötig ist.
  Vorhandene Namen werden automatisch aufgeteilt; unsichere Fälle kannst du
  prüfen.“

## Tests

Backend (`test_person_names.py` und Ergänzungen):

- Aufteilung: alle Fixture-Fälle, darunter Einwort, Zweiwort, Zweitname,
  Bindestrich-Doppelname, Zusatz, Komma, Kürzel, Verwandtschaftswort, Anrede,
  Familie, Ziffern, Klammern, Unicode und Leerzeichen.
- Anzeigename: alle Tabellenbeispiele. Eindeutigkeit als Eigenschaftstest über
  zufällige Personenmengen. Stabilität bei unveränderter Menge.
- Migration: alte Datenbank ohne Spalten, idempotent, `name` unverändert, keine
  Outbox- oder Verlaufseinträge, Wiederherstellung einer alten Sicherung,
  nachträglich von alter Version angelegte Person.
- API: PATCH mit Teilen (ohne und mit Namensänderung, Kollision mit
  Zusammenführung, Guards), Vorschau mit betroffenen Personen, Prüfung im
  Stapel, Verzeichnis-Suche über Teile, Ereignis `persons`, Abgleich legt eine
  Person mit Aufteilung an, `Assignment` unverändert.

Frontend:

- Einheit: `matchesPerson`, `comparePersons`, Speicher mit Ereignis und
  Bibliothekswechsel.
- Neuer Browserablauf `tests/person-names-flow.cjs`: Bearbeiten mit Vorschau,
  Schnellanlage mit Aufteilung, Filterchips kurz mit Tooltip, zwei Annas,
  Prüfhinweis, Galerie, Gesichtsmarke, kompaktes Fenster (320 px).
- Bestehende Abläufe mit `person_name`-Attrappen bekommen `/api/persons` mit
  Anzeigenamen.

## Nicht Teil dieses Umfangs

- Anzeigename oder Spitzname in Dateinamen (Einstellung). Ein Anzeigename kann
  sich ändern, Dateinamen sollen stabil bleiben.
- Sortierung nach Nachnamen, Namensreihenfolge „Familienname zuerst“, Anrede
  und Titel als eigene Felder, Geburtsdatum.
- Abgleich von Spitznamen und Namensteilen zwischen gemeinsamen Bibliotheken.
- Umstellung aller Filter und gespeicherten Filter von `name` auf Personen-IDs.
