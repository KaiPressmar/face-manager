import { FaceVisibilityControl } from "./components/people/FaceVisibilityControl";
import type { FaceOverlayMode } from "./components/people/ImageGrid";
import { ActivityDisclosure } from "./components/import/ActivityDisclosure";
import { ActivityProgress } from "./components/import/ActivityProgress";
import "./components/import/activities.css";
import { SettingsLoading } from "./components/shared/WorkspaceLoading";
// Vite development entry only. Deliberately independent of the library, storage and app router.
import { createRoot } from "react-dom/client";
import { useState } from "react";
import { ActionButton } from "./components/shared/ActionButton";
import ActionPopover from "./components/shared/ActionPopover";
import ConfirmActionDialog from "./components/shared/ConfirmActionDialog";
import { Icon } from "./components/shared/Icon";
import { OptionGroup } from "./components/shared/OptionGroup";
import { SectionNavigation } from "./components/shared/SectionNavigation";
import { ModeSwitch } from "./components/shared/ModeSwitch";
import SearchField from "./components/shared/SearchField";
import "./styles/theme.css";
import "./styles/global.css";
import "./styles/neon.css";
import "./styles/controls.css";
import "./components/layout/workspace-history.css";
import "./styles/styleguide.css";

const roles = [
  ["canvas", "Arbeitsfläche"],
  ["sidebar", "Navigation"],
  ["panel", "Bereich"],
  ["group", "Gruppe"],
  ["action", "Aktion"],
  ["selected", "Auswahl"],
  ["focus", "Fokus"],
  ["danger", "Gefahr"],
];
const people = ["Ada", "Ellen", "Emil", "Grace"];
function Styleguide() {
  const [scheme, setScheme] = useState<"light" | "dark">("light");
  const [markers, setMarkers] = useState<FaceOverlayMode>("all");
  const [lastMarkers, setLastMarkers] = useState<"all" | "assigned">("all");
  const [query, setQuery] = useState("");
  const [reverse, setReverse] = useState(false);
  const [loading, setLoading] = useState(false);
  const [removed, setRemoved] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [mapView, setMapView] = useState<"places" | "journey">("places");
  const [expanded, setExpanded] = useState(false);
  const [paused, setPaused] = useState(false);
  const [scope, setScope] = useState<"all" | "recent">("all");
  const names = (scope === "all" ? people : people.slice(-2)).filter((name) =>
    name.toLowerCase().includes(query.trim().toLowerCase()),
  );
  if (reverse) names.reverse();
  return (
    <main className="specimen">
      <header>
        <div>
          <img src="/favicon.svg" alt="" width="36" height="36" /> Face Manager
        </div>
        <ModeSwitch
          label="Farbschema"
          value={scheme}
          options={[
            { value: "light", label: "Hell" },
            { value: "dark", label: "Dunkel" },
          ]}
          onChange={(value) => {
            document.documentElement.dataset.colorScheme = value;
            setScheme(value);
          }}
        />
      </header>
      <h1>Komponenten ausprobieren</h1>
      <p>Alle Beispiele laufen lokal mit Beispieldaten. Die Bibliothek bleibt unverändert.</p>
      <section>
        <h2>Farbrollen</h2>
        <ul className="specimen-colors">
          {roles.map(([role, name]) => (
            <li key={role}>
              <span style={{ background: `var(--theme-${role})` }} />
              {name}
              <code>--theme-{role}</code>
            </li>
          ))}
        </ul>
      </section>
      <section>
        <h2>Bereich, Suche und Sortierung</h2>
        <p>
          Unterseiten haben eigene Ziele. Die Akzentfläche markiert das aktuelle Ziel, die Zahl
          daneben den Umfang. Im schmalen Fenster öffnet der Titel das Menü.
        </p>
        <SectionNavigation<"all" | "recent">
          label="Personen"
          switchLabel="Bereich wechseln"
          threshold={390}
          current={scope}
          onChange={setScope}
          options={[
            { value: "all", icon: "people", label: "Alle Personen", count: people.length },
            { value: "recent", icon: "history", label: "Zuletzt geöffnet", count: 2 },
          ]}
        />
        <div className="specimen-row">
          <SearchField
            label="Person suchen"
            className="specimen-search"
            value={query}
            onChange={setQuery}
          />
          <ActionPopover label={reverse ? "Name Z–A" : "Name A–Z"}>
            <OptionGroup
              label="Sortieren nach"
              value={reverse ? "desc" : "asc"}
              options={[
                { value: "asc", label: "Name A–Z" },
                { value: "desc", label: "Name Z–A" },
              ]}
              onChange={(order) => setReverse(order === "desc")}
            />
          </ActionPopover>
        </div>
        <p role="status">
          {names.length
            ? names.join(" · ")
            : "Keine Person gefunden. Versuche einen kürzeren Namen."}
        </p>
      </section>
      <section>
        <h2>Gesichter im Foto</h2>
        <p>
          Das Gesichtssymbol blendet die Rahmen aus und stellt die letzte Auswahl wieder her. Der
          Pfeil öffnet alle drei Anzeigeoptionen.
        </p>
        <FaceVisibilityControl
          mode={markers}
          scope={lastMarkers}
          onChange={(value) => {
            if (value !== "none") setLastMarkers(value);
            setMarkers(value);
          }}
        />
      </section>
      <section>
        <h2>Ansicht wechseln</h2>
        <p>
          Die Auswahl bleibt beim Wechsel erhalten. Neben den Treffern ist kein zweiter Schalter
          nötig.
        </p>
        <div className="specimen-row">
          <strong>Fotokarte</strong>
          <ModeSwitch<"places" | "journey">
            label="Kartenansicht"
            value={mapView}
            options={[
              { value: "places", label: "Standorte" },
              {
                value: "journey",
                label: "Verlauf",
                description: "Aufnahmeorte in zeitlicher Reihenfolge",
              },
            ]}
            onChange={setMapView}
          />
        </div>
        <p role="status">Gardasee · 12. Mai · 18 Fotos</p>
        {mapView === "places" ? (
          <p>Bardolino (7) · Garda (8) · Lazise (3)</p>
        ) : (
          <ol>
            <li>09:20 Uhr · Lazise</li>
            <li>11:35 Uhr · Bardolino</li>
            <li>15:00 Uhr · Garda</li>
          </ol>
        )}
      </section>
      <section>
        <h2>Aktivitäten</h2>
        <p>
          Beispiel mit festem Fortschritt. Die Warteschlange bleibt der laufenden Aufgabe
          nachgeordnet.
        </p>
        <div className="specimen-activity">
          <div className="specimen-row">
            <Icon name="activity" />
            <strong>Bilder aus „Urlaub“ hinzufügen</strong>
          </div>
          <div role="status">{paused ? "Pausiert" : "In Arbeit"} · 32 von 80 Bildern geprüft</div>
          <ActivityProgress value={40} label="Urlaubsbilder" />
          <ActionButton onClick={() => setPaused(!paused)}>
            {paused ? "Fortsetzen" : "Pausieren"}
          </ActionButton>
          <ActivityDisclosure
            label="Warteschlange"
            expanded={expanded}
            controls="example-queue"
            onToggle={() => setExpanded(!expanded)}
            count={2}
          />
          <ul id="example-queue" hidden={!expanded}>
            <li>Vorschauen vorbereiten</li>
            <li>Gesichtsvorschläge</li>
          </ul>
        </div>
      </section>
      <section>
        <h2>Während des Ladens</h2>
        <p>
          Der Aufbau bleibt sichtbar. Bei längeren Wartezeiten pulsiert die Vorschau kurz, sofern
          Bewegung erlaubt ist.
        </p>
        <ActionButton aria-expanded={loading} onClick={() => setLoading(!loading)}>
          {loading ? "Vorschau ausblenden" : "Ladezustand ansehen"}
        </ActionButton>
        {loading && <SettingsLoading />}
      </section>
      <section>
        <h2>Auswahl und Bestätigung</h2>
        <label>
          Reisezeitraum{" "}
          <select defaultValue="all">
            <option value="all">Alle Jahre</option>
            <option>2026</option>
            <option>2025</option>
          </select>
        </label>
        <div className="specimen-row">
          <span role="status">
            <Icon name="album" />{" "}
            {removed ? "Album „Herbst“ ist leer." : "3 Fotos im Album „Herbst“ ausgewählt"}
          </span>
          <ActionButton variant="primary" disabled={removed} onClick={() => setConfirm(true)}>
            Aus Album entfernen …
          </ActionButton>
          <ActionButton disabled={!removed} onClick={() => setRemoved(false)}>
            Rückgängig
          </ActionButton>
        </div>
        {confirm && (
          <ConfirmActionDialog
            title="3 Fotos aus „Herbst“ entfernen?"
            confirmLabel="Aus Album entfernen"
            onConfirm={() => setRemoved(true)}
            onClose={() => setConfirm(false)}
          >
            <p>Die Fotos bleiben in der Bibliothek und in allen anderen Alben erhalten.</p>
          </ConfirmActionDialog>
        )}
      </section>
    </main>
  );
}
createRoot(document.getElementById("root")!).render(<Styleguide />);
