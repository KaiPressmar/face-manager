import ReviewPlaceholder from "./ReviewPlaceholder";
import ReviewNavigation from "./ReviewNavigation";
import FaceActionHistory from "./FaceActionHistory";
import PersonGridAppearance, { PersonListTools, type GridSize } from "./PersonGridAppearance";
import SearchField from "../shared/SearchField";
import LoadingStatus from "../shared/LoadingStatus";
import React, {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useWorkspaceNavigation } from "../../hooks/useWorkspaceNavigation";
import { faceCropUrl, imageThumbnailUrl, type FaceImage } from "../../utils/api";
import { subscribeToTopic } from "../../utils/events";
import { useFavoritesRefresh } from "../../utils/favorites";
import { countWithLabel } from "../../utils/germanFormatting";
import { navigationHash, type ReviewView } from "../../utils/navigation";
import { pathBasename } from "../../utils/pathDisplay";
import { undoRecordedPersonChange } from "../../utils/personChangeUndo";
import {
  fetchPersonPhotos,
  fetchPersonProfile,
  type PersonDirectoryEntry,
} from "../../utils/personDirectoryApi";
import {
  fetchPersonDirectoryListing,
  type PersonReviewCounts,
} from "../../utils/personDirectoryListApi";
import { personInitials } from "../../utils/personNameCore";
import { usePersons } from "../../utils/personNames";
import type { NavigateToFaceGroup } from "../people/FaceOverlay";
import FullscreenImageGallery from "../people/FullscreenImageGallery";
import { formatMediaTime } from "../people/GalleryMotion";
import { Icon } from "../shared/Icon";
import FavoriteToggle, { FavoriteHeartIcon } from "../shared/FavoriteToggle";
import { REVIEW_TERMS } from "../shared/reviewTerms";
import {
  DIRECTORY_SORTS,
  type DirectorySort,
  directorySortParam,
  isDirectorySort,
  readDirectorySort,
  sessionSortStorage,
  writeDirectorySort,
} from "./personDirectorySort";
import PersonManagement, { type PersonChangeOutcome } from "./PersonManagement";
import "./person-directory.css";

const PAGE_SIZE = 32;
/** The first portraits are the ones in sight when the directory opens: they load eagerly. */
const EAGER_PORTRAITS = 8;
/** A change notice goes stale quickly. */
const NOTICE_LIFETIME_MS = 60_000;
const HIGH_FETCH_PRIORITY = { fetchpriority: "high" } as React.ImgHTMLAttributes<HTMLImageElement>;

interface Page<T> {
  items: T[];
  offset: number;
  total: number;
  has_more: boolean;
}

type PagedResult<T> = {
  key: string;
  revision: number;
  page?: Page<T>;
  nextOffset: number;
  error?: string;
};

function usePagedResults<T extends { id: number }>(
  key: string,
  revision: number,
  active: boolean,
  fetchPage: (offset: number, signal: AbortSignal) => Promise<Page<T>>,
  minimumCount = 0,
) {
  const [result, setResult] = useState<PagedResult<T>>();
  const [loading, setLoading] = useState(false);
  const completed = useRef<PagedResult<T>>();
  const request = useRef<AbortController>();
  const pendingPage = useRef<{ key: string; offset: number }>();
  const current = result?.key === key ? result : undefined;

  const load = useCallback(
    async (offset = 0) => {
      if (!active || request.current) return;
      if (offset > 0) pendingPage.current = { key, offset };
      const controller = new AbortController();
      request.current = controller;
      setLoading(true);
      try {
        const prior = completed.current;
        const items = new Map<number, T>();
        if (offset && prior?.key === key)
          prior.page?.items.forEach((item) => items.set(item.id, item));
        const loadedCount = prior?.key === key ? (prior.page?.items.length ?? 0) : 0;
        const requestedCount =
          pendingPage.current?.key === key ? pendingPage.current.offset + 1 : 0;
        const loadedUntil = offset ? offset : Math.max(loadedCount, requestedCount, minimumCount);
        let page = await fetchPage(offset, controller.signal);
        for (;;) {
          if (controller.signal.aborted) return;
          page.items.forEach((item) => items.set(item.id, item));
          const end = page.offset + page.items.length;
          if (!page.has_more || !page.items.length || end >= loadedUntil) break;
          page = await fetchPage(end, controller.signal);
        }
        const next: PagedResult<T> = {
          key,
          revision,
          page: {
            ...page,
            items: [...items.values()],
            has_more: page.has_more && page.items.length > 0,
          },
          nextOffset: page.offset + page.items.length,
        };
        if (pendingPage.current?.key === key) pendingPage.current = undefined;
        completed.current = next;
        setResult(next);
      } catch (error) {
        if (controller.signal.aborted) return;
        const prior = completed.current?.key === key ? completed.current : undefined;
        const next = {
          key,
          revision,
          page: prior?.page,
          nextOffset: offset,
          error: error instanceof Error ? error.message : "Die Daten konnten nicht geladen werden.",
        };
        completed.current = next;
        setResult(next);
      } finally {
        if (request.current === controller) {
          request.current = undefined;
          setLoading(false);
        }
      }
    },
    [active, fetchPage, key, revision, minimumCount],
  );

  useEffect(() => {
    if (pendingPage.current?.key !== key) pendingPage.current = undefined;
    const last = completed.current;
    const needsMore = last?.page?.has_more && last.page.items.length < minimumCount;
    if (
      active &&
      (last?.key !== key ||
        last.revision !== revision ||
        pendingPage.current?.key === key ||
        needsMore)
    )
      void load();
    return () => {
      request.current?.abort();
      request.current = undefined;
      setLoading(false);
    };
  }, [active, key, revision, load, minimumCount]);

  return {
    page: current?.page,
    error: current?.error,
    loading: active && (loading || current?.revision !== revision),
    loadMore: () => void load(current?.nextOffset),
    replaceItem: (item: T) => {
      const latest = completed.current;
      if (latest?.key !== key || !latest.page?.items.some(({ id }) => id === item.id)) return;
      const next = {
        ...latest,
        page: {
          ...latest.page,
          items: latest.page.items.map((entry) => (entry.id === item.id ? item : entry)),
        },
      };
      completed.current = next;
      setResult(next);
    },
  };
}

function Preview({
  src,
  fallback,
  eager = false,
  layered = false,
}: {
  src?: string;
  fallback: ReactNode;
  eager?: boolean;
  /** The fallback (initials) stays underneath until the image has loaded, then the image fades in. */
  layered?: boolean;
}) {
  const [state, setState] = useState<{ src: string; status: "loaded" | "failed" }>();
  const status = state && state.src === src ? state.status : undefined;
  const image =
    src && status !== "failed" ? (
      <img
        src={src}
        alt=""
        loading={eager ? "eager" : "lazy"}
        decoding="async"
        {...(eager ? HIGH_FETCH_PRIORITY : {})}
        data-loaded={status === "loaded" || undefined}
        ref={(element) => {
          if (element?.complete && element.naturalWidth > 0 && status === undefined)
            setState({ src, status: "loaded" });
        }}
        onLoad={() => setState({ src, status: "loaded" })}
        onError={() => setState({ src, status: "failed" })}
      />
    ) : null;
  return (
    <span
      className={
        layered
          ? "person-directory__preview person-directory__preview--layered"
          : "person-directory__preview"
      }
    >
      {(layered || !image) && (
        <span className="person-directory__preview-fallback" aria-hidden="true">
          {fallback}
        </span>
      )}
      {image}
    </span>
  );
}

function Portrait({ person, eager }: { person: PersonDirectoryEntry; eager?: boolean }) {
  const initials = personInitials(person);
  return (
    <Preview
      src={
        person.representative_face_id == null
          ? undefined
          : faceCropUrl(person.representative_face_id)
      }
      fallback={initials}
      eager={eager}
      layered
    />
  );
}

interface PersonDirectoryProps {
  personId?: number | null;
  active: boolean;
  onOpenPerson: (id: number) => void;
  onBack: () => void;
  onOpenReviewArea: (area: ReviewView) => void;
  sharedLibraryConfigured: boolean;
  navigation?: ReactNode;
  reviewCount?: number;
  onNavigateToCluster: NavigateToFaceGroup;
  onManualFaceSaved?: (detail: FaceImage, faceId: number) => void;
  revision?: number;
}

export default function PersonDirectory({
  personId,
  active,
  onOpenPerson,
  onBack,
  onOpenReviewArea,
  sharedLibraryConfigured,
  navigation,
  reviewCount,
  onNavigateToCluster,
  onManualFaceSaved,
  revision = 0,
}: PersonDirectoryProps) {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [needsReviewOnly, setNeedsReviewOnly] = useState(false);
  const [portraitSize, setPortraitSize] = useState<GridSize>("standard");
  const [photoSize, setPhotoSize] = useState<GridSize>("standard");
  const [sort, setSort] = useState<DirectorySort>(() => readDirectorySort(sessionSortStorage()));
  const [historyBusy, setHistoryBusy] = useState(false);
  const [directoryTotal, setDirectoryTotal] = useState<number>();
  const [reviewCounts, setReviewCounts] = useState<PersonReviewCounts>();
  const [notice, setNotice] = useState<{ message: string; actionId?: string; error?: boolean }>();
  const reviewNameCount = usePersons().filter((candidate) => candidate.needsReview).length;
  const root = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const searchField = useRef<HTMLInputElement>(null);
  const lastPerson = useRef<{ id: number; top: number; query: string }>();
  const previousPerson = useRef(personId);
  const [libraryRevision, setLibraryRevision] = useState(0);
  const [localRevision, setLocalRevision] = useState(0);
  const [manualRevision, setManualRevision] = useState(0);
  const [managing, setManaging] = useState(false);
  const [profile, setProfile] = useState<{
    id: number;
    value?: PersonDirectoryEntry | null;
    error?: string;
  }>();
  const [profileRetry, setProfileRetry] = useState(0);
  const [gallery, setGallery] = useState<{
    personId: number;
    imageId: number;
    pendingIndex?: number;
  }>();
  // The favorites filter belongs to the person whose photos are shown.
  const [favoriteFilter, setFavoriteFilter] = useState<{ personId: number; value: boolean }>();
  const favoritesOnly =
    personId != null && favoriteFilter?.personId === personId && favoriteFilter.value;
  const retainedPhoto = useRef<{ photo: FaceImage; index: number }>();
  const profileOpen = personId != null;
  const version = revision + localRevision;

  const [pagingKey, setPagingKey] = useState(0);
  const [savedPaging, setSavedPaging] = useState<{
    query: string;
    personId?: number;
    people: number;
    photos: number;
  }>();
  const [photoRevision, setPhotoRevision] = useState(0);
  const favoritesRefresh = useCallback(() => setPhotoRevision((value) => value + 1), []);
  // A heart only changes the list while it is filtered; missed events reload it too.
  useFavoritesRefresh(active && profileOpen && favoritesOnly, favoritesRefresh);

  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(search.trim()), 160);
    return () => window.clearTimeout(timer);
  }, [search]);

  const loadPeople = useCallback(
    async (offset: number, signal: AbortSignal) => {
      const result = await fetchPersonDirectoryListing({
        search: query,
        offset,
        limit: PAGE_SIZE,
        signal,
        needsReview: needsReviewOnly,
        sort: directorySortParam(sort),
      });
      if (!query && !needsReviewOnly && !signal.aborted) setDirectoryTotal(result.total);
      if (result.review_counts && !signal.aborted) setReviewCounts(result.review_counts);
      return result;
    },
    [query, needsReviewOnly, sort],
  );
  const loadPhotos = useCallback(
    (offset: number, signal: AbortSignal) =>
      fetchPersonPhotos(personId!, { offset, limit: PAGE_SIZE, signal, favoritesOnly }),
    [personId, favoritesOnly],
  );
  const people = usePagedResults(
    `${libraryRevision}:${pagingKey}:${query}:${needsReviewOnly ? "review" : "all"}:${sort}`,
    version + manualRevision,
    active && !profileOpen,
    loadPeople,
    savedPaging?.query === query ? savedPaging.people : 0,
  );
  const photos = usePagedResults(
    `${libraryRevision}:${pagingKey}:${personId}:${favoritesOnly ? "favorites" : "all"}`,
    version + photoRevision,
    active && profileOpen,
    loadPhotos,
    savedPaging && savedPaging.personId === personId ? savedPaging.photos : 0,
  );

  const { checkpoint } = useWorkspaceNavigation("person-directory", {
    capture: () => ({
      search,
      query,
      sort,
      lastPerson: lastPerson.current,
      favoriteFilter,
      paging: {
        query,
        personId,
        people: Math.max(
          people.page?.items.length ?? 0,
          savedPaging?.query === query ? savedPaging.people : 0,
        ),
        photos: Math.max(
          photos.page?.items.length ?? 0,
          savedPaging && savedPaging.personId === personId ? savedPaging.photos : 0,
        ),
      },
    }),
    restore: (saved) => {
      setSearch(saved?.search ?? "");
      setQuery(saved?.query ?? "");
      if (isDirectorySort(saved?.sort)) setSort(saved.sort);
      lastPerson.current = saved?.lastPerson;
      setSavedPaging(saved?.paging);
      setFavoriteFilter(saved?.favoriteFilter);
      if (!saved) setPagingKey((key) => key + 1);
      setManaging(false);
      setGallery(undefined);
    },
  });

  useEffect(() => {
    let refreshTimer: number | undefined;
    const unsubscribe = subscribeToTopic<{ reason?: string }>("clusters", (event) => {
      if (event?.reason === "library_identity") return;
      window.clearTimeout(refreshTimer);
      if (event?.reason === "database_import") {
        lastPerson.current = undefined;
        setDirectoryTotal(undefined);
        setReviewCounts(undefined);
        setLibraryRevision((value) => value + 1);
        setProfile(undefined);
        setManaging(false);
        setGallery(undefined);
        return;
      }
      refreshTimer = window.setTimeout(
        () => setLocalRevision((value) => value + 1),
        event?.reason === "background_progress" ? 1800 : 300,
      );
    });
    return () => {
      unsubscribe();
      window.clearTimeout(refreshTimer);
    };
  }, []);

  useEffect(() => {
    if (!active || personId == null) return;
    const controller = new AbortController();
    void fetchPersonProfile(personId, controller.signal).then(
      (value) => {
        if (!controller.signal.aborted) setProfile({ id: personId, value });
      },
      (error) => {
        if (!controller.signal.aborted)
          setProfile({
            id: personId,
            error:
              error instanceof Error
                ? error.message
                : "Das Personenprofil konnte nicht geladen werden.",
          });
      },
    );
    return () => controller.abort();
  }, [active, libraryRevision, personId, profileRetry, version]);

  useLayoutEffect(() => {
    if (!active || previousPerson.current === personId) return;
    previousPerson.current = personId;
    const scroller = root.current?.closest<HTMLElement>(".page-content");
    if (personId != null) {
      if (scroller) scroller.scrollTop = 0;
      heading.current?.focus({ preventScroll: true });
      return;
    }
    const last = lastPerson.current;
    if (last?.query === query) {
      const opener = root.current?.querySelector<HTMLElement>(
        `[data-directory-person="${last.id}"]`,
      );
      if (opener) {
        if (scroller) scroller.scrollTop = last.top;
        opener.focus({ preventScroll: true });
        return;
      }
    }
    heading.current?.focus({ preventScroll: true });
  }, [active, personId, query]);

  useEffect(() => {
    setManaging(false);
    setGallery(undefined);
  }, [active, personId]);

  const listedPhotos = photos.page?.items ?? [];
  const currentGallery = active && gallery?.personId === personId ? gallery : undefined;
  const listedIndex = currentGallery
    ? listedPhotos.findIndex(({ id }) => id === currentGallery.imageId)
    : -1;
  if (currentGallery && listedIndex >= 0)
    retainedPhoto.current = { photo: listedPhotos[listedIndex], index: listedIndex };
  // Unmarking the open photo while the favorites filter is active removes it
  // from the list; the gallery stays on it until the viewer moves on.
  const retained =
    favoritesOnly &&
    currentGallery &&
    listedIndex < 0 &&
    !photos.loading &&
    retainedPhoto.current?.photo.id === currentGallery.imageId
      ? retainedPhoto.current
      : undefined;
  const photoItems = retained
    ? [
        ...listedPhotos.slice(0, retained.index),
        retained.photo,
        ...listedPhotos.slice(retained.index),
      ]
    : listedPhotos;
  const galleryIndex = retained ? Math.min(retained.index, listedPhotos.length) : listedIndex;
  const activeProfile = profile?.id === personId ? profile : undefined;
  const person = activeProfile?.value;

  const pendingIndex = currentGallery?.pendingIndex;
  const nextPhotoId = pendingIndex === undefined ? undefined : photoItems[pendingIndex]?.id;
  useEffect(() => {
    if (nextPhotoId !== undefined) {
      setGallery((current) => current && { personId: current.personId, imageId: nextPhotoId });
    }
  }, [nextPhotoId]);

  useEffect(() => {
    if (!notice) return undefined;
    const timer = window.setTimeout(() => setNotice(undefined), NOTICE_LIFETIME_MS);
    return () => window.clearTimeout(timer);
  }, [notice]);
  const undoChange = async (actionId: string) => {
    setNotice((current) => current && { ...current, actionId: undefined });
    try {
      await undoRecordedPersonChange(actionId);
      setNotice({ message: "Rückgängig gemacht." });
      setLocalRevision((value) => value + 1);
    } catch (failure) {
      setNotice({
        message:
          failure instanceof Error
            ? failure.message
            : "Die Änderung konnte nicht rückgängig gemacht werden.",
        error: true,
      });
    }
  };
  const changeSort = (value: string) => {
    if (!isDirectorySort(value)) return;
    setSort(value);
    writeDirectorySort(sessionSortStorage(), value);
  };
  const noticeBox = notice && (
    <div className="person-directory__notice" role={notice.error ? "alert" : "status"}>
      <p>{notice.message}</p>
      {notice.actionId && (
        <button
          type="button"
          className="secondary-button"
          onClick={() => void undoChange(notice.actionId!)}
        >
          Rückgängig
        </button>
      )}
      <button type="button" className="secondary-button" onClick={() => setNotice(undefined)}>
        Schließen
      </button>
    </div>
  );

  const openPerson = (id: number) => {
    lastPerson.current = { id, query, top: root.current?.closest(".page-content")?.scrollTop ?? 0 };
    onOpenPerson(id);
  };
  const clearSearch = () => {
    setSearch("");
    setQuery("");
    searchField.current?.focus();
  };
  const openPhoto = (id: number) => {
    if (personId != null) setGallery({ personId, imageId: id });
  };
  const navigatePhoto = (index: number) => {
    const next = photoItems[index];
    if (next) openPhoto(next.id);
    else {
      setGallery((current) => current && { ...current, pendingIndex: index });
      photos.loadMore();
    }
  };

  const displayNameCounts = new Map<string, number>();
  for (const entry of people.page?.items ?? []) {
    const label = entry.label ?? entry.name;
    displayNameCounts.set(label, (displayNameCounts.get(label) ?? 0) + 1);
  }

  return (
    <section
      className={profileOpen ? "person-directory" : "person-directory person-directory--overview"}
      ref={root}
    >
      {!profileOpen ? (
        <div className="person-directory__layout">
          <header className="person-directory__heading" data-help-anchor="review-entry">
            <h1 ref={heading} tabIndex={-1} data-workspace-entry-heading>
              Personen
            </h1>
            <FaceActionHistory
              active={active}
              compact
              busy={historyBusy}
              revision={version}
              onBusy={setHistoryBusy}
              onChanged={async () => {
                setNotice(undefined);
                setLocalRevision((value) => value + 1);
              }}
            />
          </header>
          {active && (
            <ReviewNavigation
              current="directory"
              counts={{
                directory: directoryTotal,
                open: reviewCount ?? reviewCounts?.open_groups ?? (people.page ? undefined : null),
                suggestions: reviewCounts?.suggestions ?? (people.page ? undefined : null),
              }}
              sharedLibraryConfigured={sharedLibraryConfigured}
              onSelect={onOpenReviewArea}
            />
          )}
          <div className="person-directory__toolbar">
            <PersonListTools
              sort={sort}
              options={DIRECTORY_SORTS}
              onSort={changeSort}
              size={{ label: "Porträtgröße", value: portraitSize, onChange: setPortraitSize }}
            >
              <div
                className="person-directory__search"
                role="search"
                aria-label="Personenverzeichnis"
              >
                <SearchField
                  pageSearch
                  label="Person suchen"
                  className="person-directory__search-field"
                  inputRef={searchField}
                  value={search}
                  onChange={setSearch}
                  onClear={clearSearch}
                />
              </div>
            </PersonListTools>
            {(reviewNameCount > 0 || needsReviewOnly) && (
              <button
                type="button"
                className="secondary-button person-directory__name-filter"
                aria-pressed={needsReviewOnly}
                onClick={() => setNeedsReviewOnly((value) => !value)}
              >
                {REVIEW_TERMS.nameParts.label} · {reviewNameCount.toLocaleString("de-DE")}
                {needsReviewOnly && <span aria-hidden="true"> ×</span>}
              </button>
            )}
          </div>
          <div
            className="person-directory__results"
            aria-busy={people.loading || query !== search.trim()}
          >
            {noticeBox}
            {(query || needsReviewOnly) &&
              people.page &&
              !people.loading &&
              query === search.trim() &&
              people.page.total > 0 && (
                <p className="person-directory__hits">
                  {countWithLabel(people.page.total, "Treffer", "Treffer")}
                </p>
              )}
            {people.page?.items.length ? (
              <ul className="person-directory__grid" data-size={portraitSize}>
                {people.page.items.map((entry, index) => (
                  <li key={entry.id}>
                    <button
                      type="button"
                      className="person-directory__tile"
                      data-directory-person={entry.id}
                      onClick={() => openPerson(entry.id)}
                    >
                      <Portrait person={entry} eager={index < EAGER_PORTRAITS} />
                      <strong
                        title={(entry.label ?? entry.name) !== entry.name ? entry.name : undefined}
                      >
                        {(displayNameCounts.get(entry.label ?? entry.name) ?? 0) > 1
                          ? entry.name
                          : (entry.label ?? entry.name)}
                      </strong>
                      <span>{countWithLabel(entry.photo_count, "Foto", "Fotos")}</span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : people.page && query === search.trim() && !people.loading ? (
              query || needsReviewOnly ? (
                <div className="person-directory__empty">
                  <p>
                    {query
                      ? `Keine Personen für „${query}“ gefunden.`
                      : "Keine Namen mehr zu prüfen."}
                  </p>
                  <button
                    type="button"
                    className="secondary-button"
                    onClick={() => {
                      clearSearch();
                      setNeedsReviewOnly(false);
                    }}
                  >
                    Alle Personen zeigen
                  </button>
                </div>
              ) : (
                <div className="person-directory__empty">
                  <p>
                    Es sind noch keine Personen benannt. Öffne „Ohne Namen“ und gib einer
                    Gesichtsgruppe einen Namen.
                  </p>
                </div>
              )
            ) : null}
            {people.loading && !people.page ? (
              <ReviewPlaceholder portraits size={portraitSize}>
                Personen werden geladen …
              </ReviewPlaceholder>
            ) : (
              <PageControls
                loading={people.loading}
                error={people.error}
                hasMore={people.page?.has_more}
                loadMore={people.loadMore}
                itemLabel="Personen"
              />
            )}
          </div>
        </div>
      ) : (
        <>
          {navigation}
          <header className="person-directory__profile">
            {person && <Portrait person={person} eager />}
            <div className="person-directory__identity">
              <h1 ref={heading} tabIndex={-1} data-workspace-entry-heading>
                {person ? (person.label ?? person.name) : "Person"}
              </h1>
              {person && ((person.label ?? person.name) !== person.name || person.nickname) && (
                <p className="person-directory__full-name">
                  {[
                    (person.label ?? person.name) !== person.name ? person.name : "",
                    person.nickname && person.nickname !== (person.label ?? person.name)
                      ? `Spitzname ${person.nickname}`
                      : "",
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
              )}
              {person && (
                <div className="person-directory__profile-meta">
                  <p>
                    {favoritesOnly
                      ? photos.page
                        ? countWithLabel(photos.page.total, "Favorit", "Favoriten")
                        : "Favoriten werden geladen …"
                      : countWithLabel(photos.page?.total ?? person.photo_count, "Foto", "Fotos")}
                  </p>
                </div>
              )}
            </div>
            {person && (
              <button
                type="button"
                className="person-directory__manage"
                aria-label="Person verwalten"
                onClick={() => setManaging(true)}
              >
                Verwalten
              </button>
            )}
          </header>
          {noticeBox}
          {activeProfile?.error ? (
            <div className="person-directory__paging">
              <p role="alert">{activeProfile.error}</p>
              <button
                type="button"
                className="secondary-button"
                onClick={() => {
                  setProfile(undefined);
                  setProfileRetry((value) => value + 1);
                }}
              >
                Erneut versuchen
              </button>
            </div>
          ) : activeProfile?.value === null ? (
            <p>Diese Person ist in der Bibliothek nicht mehr vorhanden.</p>
          ) : !person ? (
            <LoadingStatus>Personenprofil wird geladen …</LoadingStatus>
          ) : (
            <>
              <section
                className="person-directory__photos"
                aria-label="Fotos"
                aria-busy={photos.loading}
              >
                <div
                  className="person-directory__photo-tools"
                  role="group"
                  aria-label="Fotoansicht"
                >
                  <button
                    type="button"
                    className={`secondary-button person-directory__favorites${favoritesOnly ? " person-directory__favorites--active" : ""}`}
                    aria-pressed={favoritesOnly}
                    title={
                      favoritesOnly ? "Nur Favoriten werden angezeigt" : "Nur Favoriten anzeigen"
                    }
                    onClick={() => {
                      checkpoint();
                      setFavoriteFilter({ personId: person.id, value: !favoritesOnly });
                    }}
                  >
                    <FavoriteHeartIcon filled={favoritesOnly} />
                    Favoriten
                  </button>
                  <PersonGridAppearance
                    label="Fotogröße"
                    value={photoSize}
                    onChange={setPhotoSize}
                  />
                  <a
                    className="person-directory__manage person-directory__show-photos"
                    aria-label="In Bilder anzeigen"
                    href={navigationHash({ page: "people", personName: person.name })}
                  >
                    In Bilder<span className="person-directory__link-verb"> anzeigen</span>
                  </a>
                </div>
                {listedPhotos.length > 0 && (
                  <ul
                    className="person-directory__grid person-directory__grid--photos"
                    data-size={photoSize}
                  >
                    {listedPhotos.map((photo) => (
                      <li key={photo.id} data-image-id={photo.id}>
                        <button
                          type="button"
                          className="person-directory__tile"
                          aria-label={`${photo.media_type === "video" ? "Video öffnen" : "Foto öffnen"}: ${photo.filename || pathBasename(photo.image_path) || "Bild"}`}
                          onClick={() => openPhoto(photo.id)}
                        >
                          <Preview
                            src={imageThumbnailUrl(photo)}
                            fallback="Vorschau nicht verfügbar"
                          />
                          {photo.media_type === "video" && (
                            <span className="person-directory__video-duration" aria-hidden="true">
                              <Icon name="play" size={14} />
                              {photo.duration_ms ? formatMediaTime(photo.duration_ms) : "Video"}
                            </span>
                          )}
                        </button>
                        <FavoriteToggle
                          imageId={photo.id}
                          loaded={photo.is_favorite}
                          variant="overlay"
                          filename={photo.filename || pathBasename(photo.image_path) || "Foto"}
                          className="person-directory__favorite"
                        />
                      </li>
                    ))}
                  </ul>
                )}
                {photos.page &&
                  listedPhotos.length === 0 &&
                  !photos.loading &&
                  (favoritesOnly ? (
                    <p>Noch keine Favoriten unter den Fotos dieser Person.</p>
                  ) : (
                    <p>Für diese Person sind keine Fotos vorhanden.</p>
                  ))}
                <PageControls
                  loading={photos.loading}
                  error={photos.error}
                  hasMore={photos.page?.has_more}
                  loadMore={photos.loadMore}
                  itemLabel="Fotos"
                />
              </section>
              {active && managing && (
                <PersonManagement
                  person={person}
                  onClose={() => setManaging(false)}
                  onChanged={(nextId?: number, outcome?: PersonChangeOutcome) => {
                    setManaging(false);
                    if (outcome)
                      setNotice({ message: outcome.message, actionId: outcome.historyActionId });
                    setLocalRevision((value) => value + 1);
                    if (nextId === undefined) onBack();
                    else if (nextId !== person.id) onOpenPerson(nextId);
                  }}
                />
              )}
              {galleryIndex >= 0 && (
                <FullscreenImageGallery
                  images={photoItems}
                  activeIndex={galleryIndex}
                  preferredPersonName={person.name}
                  visualSearchScope={
                    favoritesOnly
                      ? {
                          personId: person.id,
                          favoritesOnly: true,
                          label: `Person „${person.label ?? person.name}“, nur Favoriten`,
                        }
                      : { personId: person.id, label: `Person „${person.label ?? person.name}“` }
                  }
                  onNavigateToCluster={(...target) => {
                    setGallery(undefined);
                    onNavigateToCluster(...target);
                  }}
                  onChange={navigatePhoto}
                  onClose={() => setGallery(undefined)}
                  onManualFaceSaved={(detail, faceId) => {
                    photos.replaceItem(detail);
                    setManualRevision((value) => value + 1);
                    onManualFaceSaved?.(detail, faceId);
                  }}
                  sequence={{
                    activeIndex: galleryIndex,
                    length: photos.page?.has_more
                      ? photos.page.total + (retained ? 1 : 0)
                      : photoItems.length,
                    onChange: navigatePhoto,
                    itemLabel: "Foto",
                    wrap: false,
                    loading: pendingIndex !== undefined && photos.loading,
                    error: pendingIndex !== undefined ? photos.error : undefined,
                    onRetry: photos.loadMore,
                  }}
                />
              )}
            </>
          )}
        </>
      )}
    </section>
  );
}

function PageControls({
  loading,
  error,
  hasMore,
  loadMore,
  itemLabel,
}: {
  loading: boolean;
  error?: string;
  hasMore?: boolean;
  loadMore: () => void;
  itemLabel: string;
}) {
  return (
    <div className="person-directory__paging">
      {loading && <LoadingStatus>{itemLabel} werden geladen …</LoadingStatus>}
      {!loading && error && <p role="alert">{error}</p>}
      {(error || hasMore) && (
        <button type="button" className="secondary-button" disabled={loading} onClick={loadMore}>
          {error ? "Erneut versuchen" : `Weitere ${itemLabel} laden`}
        </button>
      )}
    </div>
  );
}
