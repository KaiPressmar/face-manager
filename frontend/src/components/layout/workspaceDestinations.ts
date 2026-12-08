import type { AppPage } from "../../utils/navigation";

interface WorkspaceDestination {
  page: AppPage;
  icon: string;
  label: string;
  hint: string;
}

export const PRIMARY_ITEMS: WorkspaceDestination[] = [
  { page: "people", icon: "▦", label: "Bilder", hint: "Zur Bilderübersicht" },
  { page: "review", icon: "◉", label: "Personen", hint: "Zum Personenverzeichnis" },
  { page: "map", icon: "◎", label: "Karte", hint: "Zur Kartenübersicht" },
];

export const SECONDARY_ITEMS: WorkspaceDestination[] = [
  { page: "renaming", icon: "Aa", label: "Dateinamen", hint: "Zur Dateinamenübersicht" },
  { page: "settings", icon: "⚙︎", label: "Einstellungen", hint: "Zu den Einstellungen" },
];
