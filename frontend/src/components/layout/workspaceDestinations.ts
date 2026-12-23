import type { IconName } from "../shared/Icon";
import type { AppPage } from "../../utils/navigation";

interface WorkspaceDestination {
  page: AppPage;
  icon: IconName;
  label: string;
  hint: string;
}

export const PRIMARY_ITEMS: WorkspaceDestination[] = [
  { page: "people", icon: "photos", label: "Bilder", hint: "Zur Bilderübersicht" },
  { page: "review", icon: "people", label: "Personen", hint: "Zum Personenverzeichnis" },
  { page: "map", icon: "map", label: "Karte", hint: "Zur Kartenübersicht" },
];

export const COLLECTION_ITEM: WorkspaceDestination = {
  page: "albums",
  icon: "album",
  label: "Alben",
  hint: "Zu Alben und Fotobuchentwürfen",
};

export const MANAGEMENT_ITEMS: WorkspaceDestination[] = [
  { page: "renaming", icon: "rename", label: "Dateinamen", hint: "Zur Dateinamenübersicht" },
  { page: "settings", icon: "settings", label: "Einstellungen", hint: "Zu den Einstellungen" },
];

export const SECONDARY_ITEMS = [COLLECTION_ITEM, ...MANAGEMENT_ITEMS];
