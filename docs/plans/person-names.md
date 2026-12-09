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

| Begriff | Bedeutung | Gespeichert |
| --- | --- | --- |
| Vorname | Rufname einschließlich Zweitnamen („Anna Maria“) | `person.first_name` |
| Nachname | Familienname einschließlich Namenszusatz und Doppelname („von Berg“, „Müller-Schmidt“, „Müller Schmidt“) | `person.last_name` |
| Spitzname | Wird statt des Vornamens angezeigt („Hanni“, „Oma Gerda“) | `person.nickname` |
| Vollständiger Name | Eindeutige Kennung der Person, bisher „Name“ | `person.name` (unverändert) |
| Anzeigename | Kurzer, eindeutiger Name für alle Ansichten | nie, wird berechnet |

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

| Spalte | Typ | Zweck |
| --- | --- | --- |
| `first_name` | `TEXT NULL` | Vorname |
| `last_name` | `TEXT NULL` | Nachname |
| `nickname` | `TEXT NULL` | Spitzname |
| `name_parts_basis` | `TEXT NULL` | Der `name`, aus dem die Teile stammen. Weicht er von `name` ab, werden die Teile neu ermittelt |
| `name_needs_review` | `INTEGER NOT NULL DEFAULT 0` | Aufteilung war nicht sicher |

- Werte werden bereinigt: NFC, keine Leerzeichen am Rand, keine mehrfachen
  Leerzeichen. Leere Werte werden `NULL`. Höchstens 255 Zeichen je Feld und für
  den vollständigen Namen.
- `name` bleibt `NOT NULL` und eindeutig (`idx_person_name_normalized`). Neue
  oder geänderte Namen werden in NFC gespeichert.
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
  Gebietsschema und Zeit. Die Tests halten `unicodedata.unidata_version` fest,
  damit eine neue Python-Version mit geänderten Unicode-Daten auffällt.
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
   - **„y“ zwischen zwei Wörtern** (spanisch, „Juan García y López“): Das Wort
     davor, „y“ und das Wort danach bilden den Nachnamen. Prüfen.
   - **Drei oder mehr Wörter ohne Zusatz** („Anna Maria Müller“): Das letzte
     Wort ist der Nachname, alles davor der Vorname mit Zweitnamen.
     - Zur Prüfung markiert, weil „Anna Müller Schmidt“ ein Doppelname ohne
       Bindestrich sein kann. Seit der Namensrechtsreform 2025 kommt das
       häufiger vor.
     - Der Zweitname bleibt der Standard, weil die Anforderung von „Vorname oder
       Vorname + Nachname“ ausgeht.

Die Testvektoren liegen in `backend/tests/fixtures/person_name_split_cases.json`:

| Eingabe | Vorname | Nachname | Spitzname | Prüfen |
| --- | --- | --- | --- | --- |
| Anna | Anna | – | – | nein |
| Anna Müller | Anna | Müller | – | nein |
| anna müller | anna | müller | – | nein |
| Kai P. | Kai | P. | – | nein |
| Hans-Peter Müller-Schmidt | Hans-Peter | Müller-Schmidt | – | nein |
| Anna Maria Müller | Anna Maria | Müller | – | ja |
| Anna Müller Schmidt | Anna Müller | Schmidt | – | ja |
| Ludwig van Beethoven | Ludwig | van Beethoven | – | nein |
| Maria de la Cruz | Maria | de la Cruz | – | nein |
| Anna De Luca | Anna | De Luca | – | ja |
| Juan García y López | Juan | García y López | – | ja |
| Müller, Anna | Anna | Müller | – | ja |
| Johanna „Hanni“ Müller | Johanna | Müller | Hanni | nein |
| Dr. Anna Müller | Anna | Müller | – | nein |
| Frau Müller | – | Müller | Frau Müller | ja |
| Oma Gerda | Gerda | – | Oma Gerda | ja |
| Oma | – | – | Oma | ja |
| Anna Müller (Schule) | Anna | Müller | – | ja |
| Familie Müller | – | – | Familie Müller | ja |
| Anna & Tom | – | – | Anna & Tom | ja |
| Anna 🌸 | – | – | Anna 🌸 | ja |

Bei allen Beispielen bleibt der vollständige Name die ursprüngliche Eingabe.

### Unsichere Fälle prüfen

- In der Personenübersicht steht ein zurückhaltender Hinweis, solange Personen
  mit `name_needs_review` existieren: „Bei n Personen sind Vor- und Nachname
  nicht sicher erkannt. Prüfen“. Der Hinweis setzt einen Filter „Namen prüfen“.
  Ein eigener Assistent ist nicht nötig.
- Die Karten dieser Personen tragen die Markierung „Namen prüfen“. Ein Klick
  öffnet das normale Formular „Person verwalten“. Bei Regel 8 zeigt es die
  Alternative als eine Schaltfläche an: „Als Doppelname: Anna · Müller
  Schmidt“.
- „Übernehmen“ im Formular setzt `name_needs_review = 0` und ändert `name`
  nicht, solange der Anwender den vollständigen Namen nicht selbst ändert.
- Ohne Prüfung funktioniert alles. Die Markierung verschwindet auch, sobald der
  Anwender die Person auf anderem Weg bearbeitet.

## Anzeigename

### Ort der Berechnung

Die einzige Implementierung liegt im Backend:
`compute_person_labels(persons, base=...)` in `services/person_names.py`.
Sie wird auch für Dateinamen gebraucht (Namensform „Anzeigename“ und
Unterscheidung gleicher Vornamen in einem Foto, siehe unten). Das Ergebnis wird
unter dem Cache-Tag `persons` zwischengespeichert. `GET /api/persons` liefert es
mit. Die Live-Vorschau im Formular fragt `POST /api/persons/name-preview` mit
200 ms Verzögerung. Der Server läuft lokal, eine Abfrage kostet wenige
Millisekunden.

### Regeln

- `key(s)` = NFC + `casefold()` + Leerzeichen zusammengefasst.
  Akzente zählen: „Max“ und „Mäx“ sind verschieden, weil sie sichtbar
  verschieden sind. Akzente werden nur beim Suchen ignoriert.
- **Basis** ist der Spitzname, sonst der Vorname, sonst der Nachname, sonst
  `name`.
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
- `qualified` ist wahr, sobald Stufe 1 oder später gegriffen hat.

| Personen (Vorname Nachname „Spitzname“) | Anzeigenamen |
| --- | --- |
| Anna Müller, Tom Schmidt | Anna, Tom |
| Anna Müller, Anna Schmidt | Anna M., Anna S. |
| Anna Müller, Anna Maier, Anna Schmidt | Anna Mü., Anna Ma., Anna S. |
| Anna Müller, Anna | Anna M., Anna |
| Anna Müller, Anna Müller-Schmidt | Anna Müller, Anna Müller-S. |
| Anna von Berg, Anna Becker | Anna von Berg, Anna Bec. |
| Johanna Müller „Anna“, Anna Müller | Anna (Johanna Müller), Anna Müller |
| Max Mustermann „Mäx“, Max Meyer | Mäx, Max |
| Anna Müller (vollständiger Name „Anna Müller (Oma)“), Anna Müller | Anna Müller (Oma), Anna Müller |
| „Oma Gerda“ (nur Spitzname) | Oma Gerda |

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
Liste, Zählung, Vorschau und Umbenennen. Zur Auswahl stehen:

| Wert | Beschriftung | Beispiel für Anna Müller „Anni“ | Rückfall ohne den Teil |
| --- | --- | --- | --- |
| `full` (Standard) | Vollständiger Name | Anna Müller | – |
| `first` | Vorname | Anna | Spitzname, Nachname, vollständiger Name |
| `nickname` | Spitzname oder Vorname | Anni | Vorname, Nachname, vollständiger Name |
| `display` | Wie in Face Manager angezeigt | Anni bzw. Anna M. | – |

- Der Standard `full` entspricht dem bisherigen Verhalten. Bestehende
  Bibliotheken benennen ohne Zutun weiter wie bisher.
- Bei `first` wird der ganze Vorname mit Zweitnamen geschrieben („Anna Maria“).
- Bei `first` und `nickname` können zwei verschiedene Personen **im selben
  Foto** dieselbe Form haben, etwa zwei Annas. Dann unterscheidet der
  Anzeigenamen-Algorithmus nur diese Personen des Fotos: „Anna M., Anna S.“.
  Bisher hätte `_dedupe_names_in_order` beide zu einer „Anna“ zusammengefasst.
  Fotos mit nur einer Anna bekommen nur „Anna“.
- **In Dateinamen steht kein Abkürzungspunkt:** „Anna M“ statt „Anna M.“. So
  entsteht kein „Anna M..jpg“, und unter Windows endet ein Name nie auf einen
  Punkt.
- Die Form `display` hängt von allen Personen der Bibliothek ab. Kommt eine
  zweite Anna hinzu, schlägt „Dateinamen“ für bereits benannte Fotos „Anna M“
  vor. Der Hinweis unter der Auswahl sagt das: „Kann sich ändern, wenn
  Personen mit gleichem Vornamen hinzukommen.“
- `dedupe` erfolgt künftig über die Personen-ID, nicht über den Text.
- `persons`-Filter und Zählungen bleiben unverändert.

### Vorhandenen Namensblock erkennen

Heute erkennt `_extract_trailing_person_names` einen vorhandenen Namensblock nur
über die **aktuellen** Namen der Personen im Foto. Ohne Anpassung würde ein
Wechsel der Namensform den alten Block nicht ersetzen. Aus „IMG_1234 Anna
Müller, Tom Schmidt.jpg“ würde dann „IMG_1234 Anna Müller, Tom Schmidt Anna,
Tom.jpg“.

- `build_person_filename_preview` erhält je Person im Foto die zu schreibende
  Form und zusätzlich **alle bekannten Formen**:
  - vollständiger Name
  - Vorname
  - Spitzname
  - Vorname mit Nachname
  - globaler Anzeigename mit und ohne Abkürzungspunkt
  - die fotobezogenen Unterscheidungsformen
- Der Block wird erkannt, wenn er vollständig aus Formen von Personen dieses
  Fotos besteht. Längste Form zuerst, Groß- und Kleinschreibung egal, wie
  bisher.
- Erkannt wird ein Block nur, wenn jede Person höchstens einmal vorkommt. Kurze
  Formen wie „Anna“ werden damit nicht mit beliebigem Dateitext verwechselt.
  Wie bisher muss vor dem Block das Trennzeichen stehen und der ganze Rest des
  Dateinamens bis zur Endung aus Namen bestehen.
- Der Vergleich „nichts zu tun“ läuft über die Personen-IDs und die geschriebene
  Form. Ein Foto mit „Anna Müller“ erscheint also nach dem Wechsel auf
  „Vorname“ als Vorschlag „Anna“, nach dem Umbenennen nicht mehr.
- Die Längenbegrenzung kürzt wie bisher nur ganze Namen. Kürzere Formen passen
  häufiger vollständig.

### Einstellungen und Dateinamen-Seite

- **Einstellungen → Dateinamen:** neue Karte „Welcher Name?“ vor „Zwischen
  Dateiname und Namen“.
  - Optionsgruppe mit den vier Formen und je einer Beispielzeile.
  - Die Live-Vorschau des Musters nutzt die Beispielpersonen „Anna Müller
    (Spitzname Anni)“ und „Tom Schmidt“ statt „Kai“/„Regina“, damit die Formen
    unterscheidbar sind.
  - Speichern über denselben Knopf wie die Trennzeichen
    (`PATCH /api/settings` mit `filename_person_name_form`,
    `renames_changed=True`).
  - Die Erklärung unterhalb der Liste gilt auch für `display` (siehe oben).
- **Dateinamen-Seite (`ImageRenamePage`):**
  - Neben dem Muster steht die aktive Namensform, mit Link „Ändern“ zu den
    Einstellungen.
  - Die Liste zeigt die Namen so, wie sie geschrieben werden.
  - Im Detail stehen als Tooltip die vollständigen Namen.
- Cache-Schlüssel für Liste und Zählung enthalten die Namensform. Der Tag
  `persons` ist schon enthalten.

## Schnittstellen (Backend)

| Route | Änderung |
| --- | --- |
| `GET /api/persons` | Bleibt eine Liste. Je Eintrag zusätzlich `first_name`, `last_name`, `nickname`, `name_needs_review`, `label`, `qualified`. |
| `POST /api/persons/name-preview` (neu) | Nimmt `person_id` (optional) mit `first_name`, `last_name`, `nickname` und optional `name` an. Liefert ohne Schreibzugriff: `label`, `full_name` (Vorschlag), `name_conflict` (`{id, name}` einer Person mit gleichem vollständigem Namen), `nickname_duplicates` und `affected` (`[{id, name, label_before, label_after}]`). |
| `GET/PATCH /api/settings` | Neues Feld `filename_person_name_form` mit `_default` und den erlaubten Werten. Ungültige Werte ergeben 400. |
| `GET /api/person-directory`, `/{id}` | Einträge mit denselben Feldern einschließlich `label`. Neuer Parameter `needs_review`. |
| Dateinamen: `/api/image-renames`, `/count`, `/preview`, `/apply` | Nutzen die Namensform. `detected_person_names` enthält die geschriebenen Formen, neu `detected_person_full_names`. |
| Suche im Verzeichnis | Jedes Wort der Suche muss als Teilzeichenfolge in Vorname, Nachname, Spitzname oder `name` vorkommen. Groß- und Kleinschreibung sowie Akzente zählen nicht, so wie bisher bei der Teilzeichenfolgensuche. „ller“ findet Müller weiterhin, „an mü“ findet Anna Müller. Neue SQLite-Funktion `person_search_text(first, last, nickname, name)`. |
| Sortierung im Verzeichnis | Neue SQLite-Funktion `person_display_sort_key(nickname, first, last, name)` → (Basis gefaltet, Nachnamenskern gefaltet, `name`-Schlüssel). Das entspricht der Reihenfolge der Anzeigenamen. `LIMIT/OFFSET` bleibt in SQL. |
| `PATCH /api/persons/{id}` | Neu: `first_name`, `last_name`, `nickname`, `name_needs_review`, `expected_name` (Pflicht mit Teilen). Ein `name` ist nur dabei, wenn der vollständige Name sich ändern soll. |
| `PATCH` ohne `name` | Schreibt nur Teile, `name_parts_basis` bleibt gleich. Kein Trigger. Ereignis `persons`. |
| `PATCH` mit `name` | Bestehender Weg `rename_person` mit den Guards `expected_target_person_id` und `expected_source_name`. Teile und `name_parts_basis = name` in derselben Transaktion. Ereignis `clusters` wie bisher. |
| `PATCH` mit `keep_separate` | Bei einer Namenskollision speichert der Server den vom Anwender gewählten unterscheidenden vollständigen Namen. 409 bei erneuter Kollision. |
| `PATCH` nur mit `name` (ältere Clients, Tests) | Wie bisher. `sync_person_name_parts` teilt danach neu auf. |
| Zuordnen per `person_name` (Gruppen, Gesichterstapel, manuelle Gesichter, Prüfziele) | Unverändert. Eine neu angelegte Person wird mit `split_person_name` aufgeteilt. Unsichere Fälle werden zur Prüfung markiert. |
| Antworten mit `person_name` | Unverändert. Das Frontend übersetzt über den Personenspeicher. |

**Ereignisse:**

- Neues Thema `persons` mit `{library_id}` nach Änderungen, die nur Namensteile
  betreffen. Es löst keine vollständigen Neuladungen aus.
- Der Personenspeicher lädt zusätzlich bei jedem `clusters`-Ereignis neu. Damit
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
    den Ereignissen `persons` und `clusters` und beim Bibliothekswechsel.
  - Er ersetzt den 30-Sekunden-Cache von `listPersons`.
  - Er übernimmt `label` und `qualified` vom Server und rechnet selbst nichts.
  - Er sucht Personen zuerst über den exakten `name`, weil Antworten `p.name`
    unverändert zurückgeben. Danach sucht er über `key(name)`.
  - Der Platzhalter „Unbekannt“ bzw. `UNASSIGNED_FILTER_VALUE` umgeht den
    Speicher.
  - Er bietet folgende Hilfen:
    - `usePersonName(name)` liefert `{label, fullName, qualified, person}`.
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
  - Gleicher Spitzname: Hinweis ohne Sperre.
  - **Gleicher vollständiger Name:** Es gibt zwei Wege.
    - „Zusammenführen“ nutzt den bestehenden Ablauf mit
      `expected_target_person_id`.
    - „Als eigene Person behalten“ verlangt einen unterscheidenden vollständigen
      Namen. Vorgeschlagen wird „Anna Müller (Spitzname)“, sonst muss der
      Anwender einen Zusatz eintragen.
    - Damit sind zwei Personen mit gleichem Vor- und Nachnamen möglich, wie
      bisher über Zusätze wie „jun.“.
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

| Ansicht | Anzeige | Vollständiger Name | Suche und Sortierung |
| --- | --- | --- | --- |
| Personenübersicht (`PersonDirectory`) | Anzeigename auf der Karte | Zweite Zeile bei Abweichung. Markierung „Namen prüfen“ | Serversuche über alle Teile, Sortierung entspricht dem Anzeigenamen, Filter „Namen prüfen“ |
| Profil: Fotos, Prüfhinweise, Korrigieren | Überschrift | Untertitel | – |
| Filter in Bilder und Dateinamen (`LibraryFilterBar`) | Auswahl- und aktive Chips | `title`. Zugänglicher Name „Personenfilter entfernen: Anna M., Anna Müller“ | `matchesPerson`, `comparePersons`. Der Filterwert bleibt `name` |
| Gespeicherte Filter | Zusammenfassung mit Anzeigenamen | – | Gespeichert bleibt `name` |
| Gesichtsmarken (`FaceOverlay`, `ImageGrid`) | Anzeigename | `title`, zugänglicher Name | – |
| Galerie „Gesichtszuordnungen“ | Anzeigename. Der Zusatz „(Gesicht N)“ bleibt wie bisher für dieselbe Person mehrfach im Foto | `title` | – |
| Gruppenbaum (`ClusterList`), Gruppenansicht (`ClusterPage`) | Anzeigename | `title` | `matchesPerson`. Gruppiert und aufgeklappt wird weiter über `name` |
| Auswahllisten (`PersonCombobox`) | Zeile 1: Anzeigename | Zeile 2 grau: vollständiger Name und Spitzname, falls abweichend | `matchesPerson`. Exakter Treffer auf Anzeigename, `name` oder Spitzname zuerst |
| Vorschläge (`ReviewInbox`), Zuordnungsprüfung, Importprüfung | „Zuordnung zu Anna M.“ | `title` | Stapel weiter über `name` |
| „Ähnlicher Name“ in der Prüfung | Vollständige Namen, weil es um die Namen selbst geht | – | – |
| Aktionsverlauf, Archivreparatur | Anzeigename, wenn die Person lokal existiert, sonst der gespeicherte Name | `title` | – |
| Abgleichsprüfung | Name der Gegenstelle unverändert. Bei verknüpfter lokaler Person deren Anzeigename | – | – |
| Meldungen und Toasts | Anzeigename | – | – |
| Karte, Inhalts- und Ähnlichkeitssuche | „Person ‚Anna M.‘“ als Bereich | – | – |
| Dateinamen umbenennen | Filter mit Anzeigenamen. Liste und Vorschau zeigen die Namen in der gewählten Namensform, also so, wie sie geschrieben werden | Tooltip | – |
| Einstellungen → Dateinamen | Neue Auswahl „Welcher Name?“ (siehe Dateinamen) | – | – |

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
  - „Unter Dateinamen wählst du, ob vollständige Namen, nur Vornamen,
    Spitznamen oder die Kurznamen aus Face Manager in Dateinamen kommen.“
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
  - Bestehende Tests, die `person` positionsweise befüllen
    (`test_shared_sync_outbox.py:150`, `test_windows_library_backup.py:22`,
    `test_shared_sync_backup.py:41`), laufen weiter.
- **Schreiben:**
  - PATCH nur mit Teilen: `name` ist nicht im Update. Der Test prüft das über
    die Trigger.
  - PATCH mit neuem `name`: Guards, Zusammenführung, `keep_separate`, 409,
    Längengrenzen.
  - Zuordnen mit neuem Namen: Die Person wird aufgeteilt, unsichere Fälle
    werden markiert.
  - Zusammenführen: Die Zielperson behält ihre Teile.
  - Abgleich: Eine angelegte Person wird aufgeteilt, `Assignment` ist
    unverändert.
- **Verzeichnis:**
  - Suche über Teile, darunter die Teilzeichenfolge „ller“ und mehrere Wörter.
  - Sortierschlüssel.
  - Filter `needs_review` mit Paginierung.
- **Dateinamen:**
  - Alle vier Namensformen, jeweils mit Rückfällen.
  - Zwei Annas im selben Foto ergeben „Anna M“ und „Anna S“, ein Foto mit nur
    einer Anna ergibt „Anna“.
  - Kein Abkürzungspunkt.
  - Wechsel von `full` auf `first` ersetzt „Anna Müller, Tom Schmidt“ durch
    „Anna, Tom“, und zwar auch nach Verschieben des Blocks durch die
    Längenbegrenzung.
  - Rückwechsel funktioniert, nach dem Umbenennen gibt es keinen erneuten
    Vorschlag.
  - Text, der zufällig wie ein Vorname aussieht, aber keiner Person des Fotos
    gehört, bleibt erhalten.
  - Die Einstellung wird geprüft und gespeichert, Cache-Schlüssel
    berücksichtigen sie.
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
  - Kollision mit „Als eigene Person behalten“.
  - Schnellanlage mit unsicherer Aufteilung.
  - Hinweis und Filter „Namen prüfen“.
  - Zwei Annas in Filterchips und Gesichtsmarken.
  - Tooltip und zugänglicher Name.
  - Kompaktes Fenster mit 320 CSS-Pixeln.
  - Namensform in den Einstellungen wählen, Dateinamen-Liste zeigt Vornamen.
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
- Dateinamen mit allen vier Formen an einer Kopie echter Fotos umbenennen und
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
- „Als eigene Person behalten“, damit gleichnamige Personen möglich bleiben.
- `name_parts_basis` statt „alle Teile leer“, für Rückkehr zu älteren
  Versionen und Umbenennungen über alte Wege. `name_origin` entfällt.
- Gruppierung ohne Akzentfaltung. Abschluss mit Fixpunkt und Zähler.
  Graphemweiser Vergleich. Kein Anfang, der auf einem Bindestrich endet.
- Weitere Aufteilungsregeln: Anführungszeichen, Titel, „und“, Emoji, Folgen von
  Zusätzen, großgeschriebene Zusätze, „y“, Komma als unsicher.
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
