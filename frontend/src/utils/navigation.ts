import type { FaceReviewGroupKey } from "./api";
import type { GeoPhotoSelection } from "./geoPhotoSelection";

export type AppPage = "albums" | "people" | "map" | "renaming" | "review" | "settings";
export type ReviewView =
  "directory" | "suggestions" | "open" | "people" | "archive" | "shared" | "assignments";
export type SettingsSection =
  | "erkennung"
  | "dateinamen"
  | "darstellung"
  | "updates"
  | "daten"
  | "speicherorte"
  | "inhaltssuche"
  | "modelle"
  | "sicherung"
  | "archivkorrektur";

export type ReviewProposal = { kind: "person" | "archive"; clusterId: number };
export type AssignmentMode = "findings" | "weak_pairs" | "profile_comparisons" | "outliers";

export interface NavigationEntry {
  page: AppPage;
  clusterId?: number;
  groupKey?: FaceReviewGroupKey;
  archiveClusterId?: number;
  personName?: string | null;
  personId?: number;
  assignmentFaceId?: number;
  assignmentMode?: AssignmentMode;
  assignmentCaseId?: string;
  proposal?: ReviewProposal;
  reviewView?: ReviewView;
  sharedFolderId?: string;
  importJobId?: string;
  manageFolders?: true;
  importSourceId?: string;
  settingsSection?: SettingsSection;
  geoSelection?: GeoPhotoSelection;
  geoSelectionEpoch?: number;
  albumSuggestions?: true;
  mapAlbumId?: string;
  mapAlbumDraft?: true;
  mapPhotoId?: number;
}

const PAGE_SEGMENTS: Record<AppPage, string> = {
  albums: "alben",
  people: "bilder",
  map: "weltkarte",
  renaming: "dateinamen",
  review: "gesichter-pruefen",
  settings: "einstellungen",
};

const REVIEW_SEGMENTS: Record<ReviewView, string> = {
  directory: "verzeichnis",
  suggestions: "vorschlaege",
  open: "ohne-namen",
  people: "personen",
  archive: "archiv",
  shared: "abgleich",
  assignments: "zuordnungen",
};

export interface WorkspaceHistoryMarker {
  id: string;
  position: number;
  generation: number;
  libraryId?: string;
  hasForward?: boolean;
  nativeForwardEntries?: string[];
}

export const MAX_HISTORY_PHOTO_IDS = 200;
export const MAX_NATIVE_FORWARD_ENTRIES = 32;

export function workspaceHistoryMarker(state: unknown): WorkspaceHistoryMarker | undefined {
  const marker = (state as { faceManagerWorkspace?: WorkspaceHistoryMarker } | null)
    ?.faceManagerWorkspace;
  if (
    marker &&
    typeof marker.id === "string" &&
    marker.id &&
    Number.isSafeInteger(marker.position) &&
    marker.position >= 0 &&
    Number.isSafeInteger(marker.generation) &&
    marker.generation >= 0 &&
    (marker.hasForward === undefined || typeof marker.hasForward === "boolean") &&
    (marker.nativeForwardEntries === undefined ||
      (Array.isArray(marker.nativeForwardEntries) &&
        marker.nativeForwardEntries.length <= MAX_NATIVE_FORWARD_ENTRIES &&
        Array.from(marker.nativeForwardEntries).every((id) => typeof id === "string" && id)))
  )
    return marker;
  return undefined;
}

export function workspaceHistoryState(entry: NavigationEntry, marker: WorkspaceHistoryMarker) {
  const { geoSelection, geoSelectionEpoch: _oldEpoch, ...durable } = entry;
  if (!geoSelection) return { ...durable, faceManagerWorkspace: marker };
  const { image_ids, album_suggestion_label: _suggestionLabel, ...filters } = geoSelection;
  const limited = Boolean(image_ids && image_ids.length > MAX_HISTORY_PHOTO_IDS);
  const savedSelection = limited ? filters : geoSelection;
  const selection = Object.values(savedSelection).some((value) => value !== undefined)
    ? { geoSelection: savedSelection, geoSelectionEpoch: marker.generation }
    : {};
  // Keep large explicit ID sets in the live entry. Ordinary filters and
  // bounded lists are durable for browser Back, Forward and reload.
  return {
    ...durable,
    ...selection,
    faceManagerWorkspace: marker,
    ...(limited ? { faceManagerSelectionLimited: true } : {}),
  };
}

export function workspaceSelectionLimited(state: unknown) {
  return (
    (state as { faceManagerSelectionLimited?: boolean } | null)?.faceManagerSelectionLimited ===
    true
  );
}

/** Addresses of earlier versions still open the right page; the address bar is rewritten to the current one. */
const LEGACY_PAGE_SEGMENTS: Record<string, string> = { karte: "weltkarte" };

const PAGES_BY_SEGMENT = Object.fromEntries(
  Object.entries(PAGE_SEGMENTS).map(([page, segment]) => [segment, page]),
) as Record<string, AppPage>;

const REVIEW_GROUPS = new Set<FaceReviewGroupKey>(["unassigned", "unknown_person", "not_face"]);

const SETTINGS_SECTIONS = new Set<SettingsSection>([
  "erkennung",
  "dateinamen",
  "darstellung",
  "updates",
  "daten",
  "speicherorte",
  "inhaltssuche",
  "modelle",
  "sicherung",
  "archivkorrektur",
]);

// SharedLibraries uses UUID hex IDs for registered folders and "library" for
// the single legacy profile. Neither is derived from a path or device name.
export function isSharedFolderRouteId(id?: string): id is string {
  return id === "library" || (id !== undefined && /^[a-f0-9]{32}$/.test(id));
}

/** Build a static-host-safe URL. Hash routes are never sent to the web server. */
export function navigationHash(entry: NavigationEntry): string {
  const base = `#/${PAGE_SEGMENTS[entry.page]}`;
  if (entry.page === "review" && entry.reviewView === "assignments") {
    if (entry.assignmentFaceId !== undefined)
      return `${base}/zuordnungen/gesicht/${entry.assignmentFaceId}`;
    const assignment =
      entry.personId === undefined
        ? `${base}/zuordnungen`
        : `${base}/person/${entry.personId}/zuordnungen`;
    if (entry.assignmentMode === "weak_pairs") return `${assignment}/schwache-paare`;
    if (entry.assignmentMode === "outliers" && entry.personId !== undefined)
      return `${assignment}/auffaelligste`;
    if (entry.assignmentMode === "profile_comparisons") {
      return entry.assignmentCaseId
        ? `${assignment}/profilvergleiche/${encodeURIComponent(entry.assignmentCaseId)}`
        : `${assignment}/profilvergleiche`;
    }
    if (entry.personId !== undefined && entry.assignmentCaseId)
      return `${assignment}/hinweis/${encodeURIComponent(entry.assignmentCaseId)}`;
    return assignment;
  }
  if (
    entry.page === "review" &&
    entry.reviewView === "suggestions" &&
    entry.personId !== undefined
  ) {
    const suggestions = `${base}/person/${entry.personId}/vorschlaege`;
    return entry.proposal?.kind === "person"
      ? `${suggestions}/gruppe/${entry.proposal.clusterId}`
      : suggestions;
  }
  if (entry.page === "review" && entry.proposal)
    return `${base}/vorschlaege/${entry.proposal.kind === "person" ? "person" : "ablage"}/${entry.proposal.clusterId}`;
  if (entry.page === "review" && entry.personId !== undefined) {
    const profile = `${base}/person/${entry.personId}`;
    if (entry.reviewView !== "people") return profile;
    return entry.clusterId === undefined
      ? `${profile}/korrigieren`
      : `${profile}/korrigieren/gruppe/${entry.clusterId}`;
  }
  if (entry.page === "review" && entry.groupKey !== undefined) {
    const group = `${base}/kategorie/${entry.groupKey}`;
    return entry.archiveClusterId === undefined
      ? group
      : `${group}/gruppe/${entry.archiveClusterId}`;
  }
  if (entry.page === "review" && entry.reviewView === "open" && entry.importJobId) {
    const importRoute = `${base}/ohne-namen/import/${entry.importJobId}`;
    return entry.clusterId === undefined ? importRoute : `${importRoute}/${entry.clusterId}`;
  }
  if (entry.page === "review" && entry.clusterId !== undefined)
    return `${base}/gruppe/${entry.clusterId}`;
  if (entry.page === "people" && entry.manageFolders) {
    return entry.importSourceId ? `${base}/ordner/${entry.importSourceId}` : `${base}/ordner`;
  }
  if (entry.page === "people" && entry.importJobId) return `${base}/import/${entry.importJobId}`;
  if (entry.page === "review" && entry.reviewView) {
    const subpage = `${base}/${REVIEW_SEGMENTS[entry.reviewView]}`;
    return entry.reviewView === "shared" && isSharedFolderRouteId(entry.sharedFolderId)
      ? `${subpage}/ordner/${entry.sharedFolderId}`
      : subpage;
  }
  if (entry.page === "settings" && entry.settingsSection !== undefined) {
    return `${base}/${entry.settingsSection}`;
  }
  if (entry.page === "albums" && entry.albumSuggestions) return `${base}/vorschlaege`;
  if (entry.page === "people" && entry.geoSelection) return `${base}/auswahl`;
  // Bilder with one person preselected, e.g. from the profile. Only the unique `person.name` is used.
  if (entry.page === "people" && entry.personName)
    return `${base}/person/${encodeURIComponent(entry.personName)}`;
  if (entry.page === "map" && entry.mapAlbumId) {
    const draftSuffix = entry.mapAlbumDraft ? "/entwurf" : "";
    return `${base}/album/${entry.mapAlbumId}${draftSuffix}`;
  }
  if (entry.page === "map" && entry.mapPhotoId !== undefined)
    return `${base}/foto/${entry.mapPhotoId}`;
  return base;
}

function positiveId(raw?: string) {
  const id = raw && /^\d+$/.test(raw) ? Number(raw) : NaN;
  return Number.isSafeInteger(id) && id > 0 ? id : undefined;
}

function assignmentRoute(
  mode?: string,
  caseId?: string,
  personScoped = false,
): Pick<NavigationEntry, "assignmentMode" | "assignmentCaseId"> {
  const validCase = /^[a-zA-Z0-9_-]{1,128}$/.test(caseId ?? "") ? { assignmentCaseId: caseId } : {};
  if (mode === "schwache-paare") return { assignmentMode: "weak_pairs" };
  if (personScoped && mode === "auffaelligste") return { assignmentMode: "outliers" };
  if (mode === "profilvergleiche") return { assignmentMode: "profile_comparisons", ...validCase };
  if (personScoped && mode === "hinweis") return validCase;
  return {};
}

/** Restore a useful view after refresh or a directly opened hash URL. */
export function parseNavigationHash(hash: string, state?: NavigationEntry | null): NavigationEntry {
  const segments = hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  const pageSegment = Object.prototype.hasOwnProperty.call(LEGACY_PAGE_SEGMENTS, segments[0])
    ? LEGACY_PAGE_SEGMENTS[segments[0]]
    : segments[0];
  if (!Object.prototype.hasOwnProperty.call(PAGES_BY_SEGMENT, pageSegment))
    return { page: "people" };
  const page = PAGES_BY_SEGMENT[pageSegment];

  if (page === "people" && segments[1] === "ordner") {
    const importSourceId = /^[a-f0-9]{32}$/.test(segments[2] ?? "") ? segments[2] : undefined;
    return { page, manageFolders: true, ...(importSourceId && { importSourceId }) };
  }
  if (page === "people" && segments[1] === "import" && /^[a-f0-9]{32}$/.test(segments[2] ?? "")) {
    const importJobId = segments[2];
    return {
      page,
      importJobId,
      ...(state?.page === page && state.importJobId === importJobId && state.geoSelection
        ? { geoSelection: state.geoSelection, geoSelectionEpoch: state.geoSelectionEpoch }
        : {}),
    };
  }
  if (
    page === "review" &&
    segments[1] === "ohne-namen" &&
    segments[2] === "import" &&
    /^[a-f0-9]{32}$/.test(segments[3] ?? "")
  ) {
    const clusterId = positiveId(segments[4]);
    return {
      page,
      reviewView: "open",
      importJobId: segments[3],
      ...(clusterId === undefined ? {} : { clusterId }),
    };
  }

  if (page === "albums" && segments[1] === "vorschlaege") return { page, albumSuggestions: true };

  // Exact selections can include thousands of photo IDs. Keep the selection
  // in browser history state so neither the URL nor a copied link contains it.
  if (
    page === "people" &&
    segments[1] === "auswahl" &&
    state?.page === "people" &&
    state.geoSelection
  ) {
    return { page, geoSelection: state.geoSelection, geoSelectionEpoch: state.geoSelectionEpoch };
  }
  if (page === "people" && segments[1] === "person" && segments[2]) {
    try {
      const personName = decodeURIComponent(segments[2]);
      if (personName.trim()) return { page, personName };
    } catch {
      // A damaged address opens the plain photo list.
    }
    return { page };
  }
  if (page === "map" && segments[1] === "album" && /^[a-f0-9]{32}$/.test(segments[2] ?? "")) {
    if (segments.length === 4 && segments[3] === "entwurf") {
      return { page, mapAlbumId: segments[2], mapAlbumDraft: true };
    }
    return { page, mapAlbumId: segments[2] };
  }
  if (page === "map" && segments[1] === "foto") {
    const mapPhotoId = positiveId(segments[2]);
    return mapPhotoId === undefined ? { page } : { page, mapPhotoId };
  }

  if (page === "review" && segments[1] === "person") {
    const personId = positiveId(segments[2]);
    if (personId !== undefined) {
      if (segments[3] === "zuordnungen")
        return {
          page,
          reviewView: "assignments",
          personId,
          ...assignmentRoute(segments[4], segments[5], true),
        };
      if (segments[3] === "vorschlaege") {
        const clusterId = segments[4] === "gruppe" ? positiveId(segments[5]) : undefined;
        return {
          page,
          reviewView: "suggestions",
          personId,
          ...(clusterId === undefined ? {} : { proposal: { kind: "person", clusterId } }),
        };
      }
      if (segments[3] !== "korrigieren") return { page, reviewView: "directory", personId };
      const clusterId = segments[4] === "gruppe" ? positiveId(segments[5]) : undefined;
      return {
        page,
        reviewView: "people",
        personId,
        ...(clusterId === undefined ? {} : { clusterId }),
      };
    }
  }
  if (page === "review" && segments[1] === "zuordnungen" && segments[2] === "gesicht") {
    const assignmentFaceId = positiveId(segments[3]);
    return assignmentFaceId === undefined
      ? { page }
      : { page, reviewView: "assignments", assignmentFaceId };
  }
  if (page === "review" && segments[1] === "zuordnungen")
    return { page, reviewView: "assignments", ...assignmentRoute(segments[2], segments[3]) };
  if (page === "review" && segments[1] === "vorschlaege") {
    const kind =
      segments[2] === "person" ? "person" : segments[2] === "ablage" ? "archive" : undefined;
    const clusterId = positiveId(segments[3]);
    if (kind && clusterId !== undefined)
      return { page, reviewView: "suggestions", proposal: { kind, clusterId } };
  }
  if (page === "review" && segments[1] === "gruppe") {
    const clusterId = positiveId(segments[2]);
    if (clusterId !== undefined) {
      return { page, clusterId };
    }
  }
  if (page === "review" && segments[1] === "kategorie") {
    const groupKey = segments[2] as FaceReviewGroupKey;
    if (REVIEW_GROUPS.has(groupKey)) {
      const archiveClusterId = segments[3] === "gruppe" ? positiveId(segments[4]) : undefined;
      return archiveClusterId === undefined
        ? { page, groupKey }
        : { page, groupKey, archiveClusterId };
    }
  }
  if (
    page === "review" &&
    segments[1] === REVIEW_SEGMENTS.shared &&
    segments[2] === "ordner" &&
    segments.length === 4 &&
    isSharedFolderRouteId(segments[3])
  ) {
    return { page, reviewView: "shared", sharedFolderId: segments[3] };
  }
  if (page === "review") {
    const match = (Object.keys(REVIEW_SEGMENTS) as ReviewView[]).find(
      (view) => REVIEW_SEGMENTS[view] === segments[1],
    );
    if (match) return { page, reviewView: match };
  }
  if (page === "settings") {
    const settingsSection = segments[1] as SettingsSection;
    if (SETTINGS_SECTIONS.has(settingsSection)) return { page, settingsSection };
  }
  return { page };
}
