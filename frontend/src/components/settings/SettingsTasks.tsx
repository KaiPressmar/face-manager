import { Icon } from "../shared/Icon";
import type { SettingsSection } from "../../utils/navigation";

export type SettingsTarget = SettingsSection | "shared-library-title" | "settings-diagnostics";

interface SettingsTask {
  section: SettingsTarget;
  label: string;
  keywords: string;
}

export const SETTINGS_NAV_ITEMS: (SettingsTask & {
  section: SettingsSection;
  advanced?: boolean;
})[] = [
  {
    section: "darstellung",
    label: "Darstellung",
    keywords:
      "hell dunkel akzent farbe farbschema theme design modus hellmodus dunkelmodus weihnachten weihnachtslook winterdorf schneemann schnee system",
  },
  {
    section: "modelle",
    label: "Modelle und Suche",
    keywords:
      "einrichten herunterladen download installieren importieren paket gesichtserkennung gesichter bildähnlichkeit ähnliche fotos beispielbild bildsuche bildindex suchindex suchindizes bilder worte textsuche",
  },
  {
    section: "dateinamen",
    label: "Dateinamen",
    keywords:
      "umbenennen namen personen vorname nachname spitzname format trennzeichen benennungsschema",
  },
  {
    section: "erkennung",
    label: "Erkennung und Gruppierung",
    advanced: true,
    keywords:
      "cluster gesichter neu ordnen genauigkeit schwelle schwellenwert präzision ähnlichkeit",
  },
  { section: "updates", label: "Updates", keywords: "version aktualisierung automatisch suchen" },
  { section: "daten", label: "Daten und Wartung", keywords: "bibliotheksstatus" },
];

const maintenance = [
  {
    title: "Bibliothek verwalten",
    tasks: [
      {
        section: "sicherung",
        label: "Sicherung",
        keywords: "backup export wiederherstellen restore",
      },
      {
        section: "speicherorte",
        label: "Speicherorte und Vorschauen",
        keywords: "originale pfade vorschau cache speicherplatz miniaturen thumbnails",
      },
      {
        section: "shared-library-title",
        label: "Gemeinsame Ordner",
        keywords: "freigabe abgleich netzwerk teilen synchronisieren",
      },
      {
        section: "archivkorrektur",
        label: "Aussortierte Gesichter",
        keywords: "archiv falsch verworfen",
      },
    ],
  },
  {
    title: "Suche und Diagnose",
    tasks: [
      {
        section: "inhaltssuche",
        label: "Inhaltssuche",
        keywords: "motiv bilder suche siglip fotos text beschreibung semantisch worten begriffe",
      },
      {
        section: "settings-diagnostics",
        label: "Diagnose",
        keywords: "fehlerprotokoll detailgrad logs protokollierung",
      },
    ],
  },
] satisfies { title: string; tasks: SettingsTask[] }[];

export function settingsTasks(sharedAvailable: boolean, query?: string) {
  const groups =
    query === undefined
      ? maintenance
      : [{ title: "Anwendung", tasks: SETTINGS_NAV_ITEMS }, ...maintenance];
  const words = query?.toLocaleLowerCase("de").split(/\s+/).filter(Boolean) ?? [];
  return groups
    .map(({ title, tasks }) => ({
      title,
      tasks: tasks.filter(
        ({ section, label, keywords }) =>
          (section !== "shared-library-title" || sharedAvailable) &&
          words.every((word) => `${label.toLocaleLowerCase("de")} ${keywords}`.includes(word)),
      ),
    }))
    .filter(({ tasks }) => tasks.length > 0);
}

export default function SettingsTasks({
  groups,
  onChoose,
}: {
  groups: ReturnType<typeof settingsTasks>;
  onChoose: (target: SettingsTarget) => void;
}) {
  return (
    <>
      {groups.map(({ title, tasks }) => (
        <div className="settings-tasks" key={title}>
          <h3>{title}</h3>
          <ul aria-label={title}>
            {tasks.map(({ section, label }) => (
              <li key={section}>
                <button
                  className="settings-nav__link"
                  type="button"
                  onClick={() => onChoose(section)}
                >
                  {label}
                  <Icon name="forward" size={16} />
                </button>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </>
  );
}
