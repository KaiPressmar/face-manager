import { Icon } from "../shared/Icon";
import LoadingStatus from "../shared/LoadingStatus";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import WorldMap, {
  boundsForView,
  type MapBounds,
  type MapGrid,
  type MapView,
} from "../map/WorldMap";
import type { MapPoint } from "../../utils/api";
import { FavoriteHeartIcon } from "../shared/FavoriteToggle";
import {
  LanRequestError,
  sessionEnded,
  type LanClient,
  type LanPage,
  type LanPerson,
  type LanPhoto,
} from "./lanApi";
import "../map/map.css";
import "../map/cartography.css";

const PAGE_SIZE = 24;
const pictures = "#/bilder";
const people = "#/gesichter-pruefen/verzeichnis";
const map = "#/weltkarte";
const world: MapView = { zoom: 1, longitude: 0, latitude: 0 };

interface LibraryRoute {
  area: "photos" | "people" | "map";
  person?: number;
  photo?: number;
}

function parseRoute(hash: string): LibraryRoute {
  const photo = /^#\/(bilder|weltkarte)\/foto\/(\d+)$/.exec(hash);
  if (photo && Number.isSafeInteger(Number(photo[2]))) {
    return { area: photo[1] === "weltkarte" ? "map" : "photos", photo: Number(photo[2]) };
  }
  if (hash.startsWith("#/gesichter-pruefen")) {
    const person = Number(/^#\/gesichter-pruefen\/person\/(\d+)$/.exec(hash)?.[1]);
    return {
      area: "people",
      person: Number.isSafeInteger(person) && person > 0 ? person : undefined,
    };
  }
  return { area: hash === map ? "map" : "photos" };
}

interface LibraryContext {
  client: LanClient;
  refresh: number;
  onChange: () => void;
  onSessionEnded: () => void;
}

function useResource<T>(
  path: string | null,
  { client, refresh, onSessionEnded }: LibraryContext,
): { data?: T; error?: number } {
  const [result, setResult] = useState<{ path: string; data?: T; error?: number }>();
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    void client
      .request<T>(`library/${path}`, { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted) setResult({ path, data });
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        if (sessionEnded(error)) onSessionEnded();
        else setResult({ path, error: error instanceof LanRequestError ? error.status : 0 });
      });
    return () => controller.abort();
  }, [client, path, refresh, onSessionEnded]);
  return result?.path === path ? result : {};
}

function Preview({
  id,
  size,
  context: { client, onSessionEnded },
}: {
  id: number;
  size?: "screen";
  context: LibraryContext;
}) {
  const [result, setResult] = useState<{ id: number; url?: string }>();
  const anchor = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let url: string | undefined;
    let observer: IntersectionObserver | undefined;
    const load = () => {
      void client
        .preview(id, size ?? "grid", signal)
        .then((blob) => {
          if (signal.aborted) return;
          url = URL.createObjectURL(blob);
          setResult({ id, url });
        })
        .catch((error) => {
          if (signal.aborted) return;
          if (sessionEnded(error)) onSessionEnded();
          else setResult({ id });
        });
    };
    if (size === "screen" || !anchor.current || typeof IntersectionObserver !== "function") load();
    else {
      observer = new IntersectionObserver(
        (entries) => {
          if (entries.some((entry) => entry.isIntersecting)) {
            observer.disconnect();
            load();
          }
        },
        { rootMargin: "160px" },
      );
      observer.observe(anchor.current);
    }
    return () => {
      observer?.disconnect();
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [client, id, size, onSessionEnded]);

  if (result?.id !== id)
    return <span className="lan-preview-pending" ref={anchor} aria-hidden="true" />;
  if (!result.url) return <span className="lan-preview-fallback">Vorschau nicht verfügbar</span>;
  return (
    <img alt={size ? "Fotovorschau" : ""} src={result.url} onError={() => setResult({ id })} />
  );
}

function Favorite({
  photo,
  context,
  disabled,
}: {
  photo: LanPhoto;
  context: LibraryContext;
  disabled?: boolean;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(false);
  const active = photo.is_favorite;

  async function toggle() {
    if (pending) return;
    setPending(true);
    setError(false);
    try {
      await context.client.request(`library/photos/${photo.id}/favorite`, {
        method: active ? "DELETE" : "PUT",
      });
    } catch (failure) {
      if (sessionEnded(failure)) context.onSessionEnded();
      else setError(true);
    } finally {
      context.onChange();
      setPending(false);
    }
  }

  return (
    <div className="lan-favorite">
      <button
        className={`favorite-toggle ${active ? "favorite-toggle--active" : ""}`}
        type="button"
        aria-pressed={active}
        aria-busy={pending || undefined}
        aria-label={`Favorit: ${photo.filename}`}
        disabled={disabled || pending}
        onClick={() => void toggle()}
      >
        <FavoriteHeartIcon filled={active} />
      </button>
      {error && (
        <span className="lan-error" role="alert">
          Favorit konnte nicht gespeichert werden.
        </span>
      )}
    </div>
  );
}

function Pagination({
  offset,
  more,
  onChange,
}: {
  offset: number;
  more: boolean;
  onChange: (offset: number) => void;
}) {
  if (!offset && !more) return null;
  return (
    <nav className="lan-actions" aria-label="Ergebnisseiten">
      <button
        className="secondary-button"
        type="button"
        disabled={!offset}
        onClick={() => onChange(offset - PAGE_SIZE)}
      >
        Vorherige Seite
      </button>
      <button
        className="secondary-button"
        type="button"
        disabled={!more}
        onClick={() => onChange(offset + PAGE_SIZE)}
      >
        Nächste Seite
      </button>
    </nav>
  );
}

type OpenPhoto = (id: number, siblings: number[]) => void;

function PhotoList({
  filters,
  context,
  open,
}: {
  filters: string;
  context: LibraryContext;
  open: OpenPhoto;
}) {
  const [offset, setOffset] = useState(0);
  const query = `photos?limit=${PAGE_SIZE}&offset=${offset}&${filters}`;
  const { data, error } = useResource<LanPage<LanPhoto>>(query, context);
  if (error !== undefined)
    return (
      <p className="lan-error" role="alert">
        Bilder konnten nicht geladen werden.{" "}
        <button type="button" className="secondary-button" onClick={context.onChange}>
          Erneut versuchen
        </button>
      </p>
    );
  if (!data) return <LoadingStatus>Bilder werden geladen …</LoadingStatus>;
  if (!data.items.length && !offset) return <p>Für diese Auswahl gibt es keine Bilder.</p>;
  const siblings = data.items.map((photo) => photo.id);
  return (
    <>
      <ul className="lan-photo-grid">
        {data.items.map((photo) => (
          <li key={photo.id}>
            <button
              className="lan-photo-link"
              type="button"
              onClick={() => open(photo.id, siblings)}
            >
              <span className="lan-photo-preview">
                <Preview id={photo.id} context={context} />
              </span>
              <span className="lan-photo-name">{photo.filename}</span>
            </button>
            <Favorite photo={photo} context={context} />
          </li>
        ))}
      </ul>
      <Pagination offset={offset} more={data.has_more} onChange={setOffset} />
    </>
  );
}

function Pictures({ context, open }: { context: LibraryContext; open: OpenPhoto }) {
  const [year, setYear] = useState("");
  const [selectedYear, setSelectedYear] = useState("");
  const [favorites, setFavorites] = useState(false);
  const filters = new URLSearchParams();
  if (selectedYear) filters.set("year", selectedYear);
  if (favorites) filters.set("favorites_only", "true");
  return (
    <>
      <h1>Bilder</h1>
      <form
        className="lan-actions"
        onSubmit={(event) => {
          event.preventDefault();
          setSelectedYear(year);
        }}
      >
        <label>
          Aufnahmejahr{" "}
          <input
            type="number"
            inputMode="numeric"
            min="1"
            max="9999"
            value={year}
            onChange={(event) => setYear(event.target.value)}
            placeholder="Alle Jahre"
          />
        </label>
        <button className="secondary-button" type="submit">
          Anwenden
        </button>
        <button
          className="secondary-button"
          type="button"
          aria-pressed={favorites}
          onClick={() => setFavorites((value) => !value)}
        >
          <FavoriteHeartIcon filled={favorites} /> Favoriten
        </button>
      </form>
      <PhotoList
        key={filters.toString()}
        filters={filters.toString()}
        context={context}
        open={open}
      />
    </>
  );
}

function People({
  person,
  context,
  open,
}: {
  person?: number;
  context: LibraryContext;
  open: OpenPhoto;
}) {
  const [offset, setOffset] = useState(0);
  const directory = useResource<LanPage<LanPerson>>(
    person ? null : `people?limit=${PAGE_SIZE}&offset=${offset}`,
    context,
  );
  const profile = useResource<LanPerson>(person ? `people/${person}` : null, context);
  if (person)
    return (
      <>
        <a className="lan-back" href={people}>
          Alle Personen
        </a>
        <h1>{profile.data?.name ?? "Personenprofil"}</h1>
        {profile.error !== undefined ? (
          <p role="status">Das Personenprofil ist gerade nicht verfügbar.</p>
        ) : profile.data ? (
          <PhotoList key={person} filters={`person_id=${person}`} context={context} open={open} />
        ) : (
          <LoadingStatus>Personenprofil wird geladen …</LoadingStatus>
        )}
      </>
    );
  return (
    <>
      <h1>Personen</h1>
      {directory.error !== undefined ? (
        <p role="alert">Personen konnten nicht geladen werden.</p>
      ) : !directory.data ? (
        <LoadingStatus>Personen werden geladen …</LoadingStatus>
      ) : (
        <>
          {!directory.data.items.length && (
            <p>In dieser Auswahl gibt es keine benannten Personen.</p>
          )}
          <ul className="lan-person-list">
            {directory.data.items.map((item) => (
              <li key={item.id}>
                <a href={`#/gesichter-pruefen/person/${item.id}`}>
                  {item.photo_id != null && (
                    <span className="lan-person-preview">
                      <Preview id={item.photo_id} context={context} />
                    </span>
                  )}
                  <span>
                    <strong>{item.name}</strong>
                    <small>
                      {item.photo_count} {item.photo_count === 1 ? "Foto" : "Fotos"}
                    </small>
                  </span>
                </a>
              </li>
            ))}
          </ul>
          <Pagination offset={offset} more={directory.data.has_more} onChange={setOffset} />
        </>
      )}
    </>
  );
}

function boundsQuery(bounds: MapBounds): string {
  return new URLSearchParams(
    Object.entries(bounds).map(([key, value]) => [key, String(value)]),
  ).toString();
}

function Map({ context, open }: { context: LibraryContext; open: OpenPhoto }) {
  const [view, setView] = useState(world);
  const [grid, setGrid] = useState<MapGrid | null>(null);
  const [selection, setSelection] = useState<MapBounds | null>(null);
  const desired = useMemo(() => {
    const columns = grid?.columns ?? 8;
    const rows = grid?.rows ?? 4;
    return `map?${boundsQuery(boundsForView(view))}&zoom=${view.zoom}&columns=${columns}&rows=${rows}`;
  }, [view, grid]);
  const [query, setQuery] = useState(desired);
  useEffect(() => {
    const timer = setTimeout(() => setQuery(desired), 180);
    return () => clearTimeout(timer);
  }, [desired]);
  const { data, error } = useResource<{ items: MapPoint[]; grid: MapGrid }>(query, context);
  return (
    <>
      <h1>Weltkarte</h1>
      <div className="gps-page" data-small>
        <WorldMap
          view={view}
          onViewChange={setView}
          grid={data?.grid ?? grid}
          onGridChange={setGrid}
          points={data?.items ?? []}
          selection={selection}
          onSelectionChange={setSelection}
          onMarkerClick={(point) =>
            setSelection({
              west: point.west,
              east: point.east,
              south: point.south,
              north: point.north,
            })
          }
          selectionMode={false}
          onCancelSelection={() => setSelection(null)}
          compactControls
        />
      </div>
      {error !== undefined ? (
        <p className="lan-error" role="alert">
          Aufnahmeorte konnten nicht geladen werden.{" "}
          <button type="button" className="secondary-button" onClick={context.onChange}>
            Erneut versuchen
          </button>
        </p>
      ) : !data ? (
        <LoadingStatus>Aufnahmeorte werden geladen …</LoadingStatus>
      ) : (
        !selection && (
          <p>
            {data.items.length
              ? "Wähle eine Markierung, um ihre Fotos anzusehen."
              : "Keine Fotostandorte in diesem Ausschnitt."}
          </p>
        )
      )}
      {selection ? (
        <>
          <h2>Fotos im gewählten Bereich</h2>
          <PhotoList
            key={boundsQuery(selection)}
            filters={boundsQuery(selection)}
            context={context}
            open={open}
          />
        </>
      ) : null}
    </>
  );
}

function PhotoViewer({
  id,
  context,
  siblings,
  back,
}: {
  id: number;
  context: LibraryContext;
  siblings: number[];
  back: string;
}) {
  const { data, error } = useResource<LanPhoto>(`photos/${id}`, context);
  const index = siblings.indexOf(id);
  const prefix = location.hash.startsWith(map) ? map : pictures;
  const captured = data?.captured_at ? new Date(data.captured_at) : undefined;
  return (
    <>
      <nav className="lan-actions" aria-label="Galerie">
        <a className="lan-back" href={back}>
          Zur Übersicht
        </a>
        {index > 0 && (
          <a className="lan-back" href={`${prefix}/foto/${siblings[index - 1]}`}>
            Vorheriges Foto
          </a>
        )}
        {index >= 0 && index < siblings.length - 1 && (
          <a className="lan-back" href={`${prefix}/foto/${siblings[index + 1]}`}>
            Nächstes Foto
          </a>
        )}
      </nav>
      <h1>{data?.filename ?? "Foto"}</h1>
      {error !== undefined ? (
        <p role="status">Dieses Foto ist gerade nicht verfügbar.</p>
      ) : !data ? (
        <LoadingStatus>Foto wird geladen …</LoadingStatus>
      ) : (
        <>
          <div className="lan-screen-preview">
            <Preview key={id} id={id} size="screen" context={context} />
          </div>
          <Favorite key={id} photo={data} context={context} />
          {captured && Number.isFinite(captured.getTime()) && (
            <p>
              Aufgenommen am{" "}
              {new Intl.DateTimeFormat("de-DE", { dateStyle: "medium" }).format(captured)}
            </p>
          )}
          {data.people.length > 0 && (
            <div className="lan-actions">
              Personen{" "}
              {data.people.map((person) => (
                <a
                  className="lan-back"
                  key={person.id}
                  href={`#/gesichter-pruefen/person/${person.id}`}
                >
                  {person.name}
                </a>
              ))}
            </div>
          )}
        </>
      )}
    </>
  );
}

export default function LanLibrary({
  client,
  onSessionEnded: endSession,
}: {
  client: LanClient;
  onSessionEnded: (client: LanClient) => void;
}) {
  const [route, setRoute] = useState(() => parseRoute(location.hash));
  const [refresh, setRefresh] = useState(0);
  const neighbors = useRef<{ ids: number[]; back: string }>();
  const onSessionEnded = useCallback(() => endSession(client), [client, endSession]);

  useEffect(() => {
    const sync = () => setRoute(parseRoute(location.hash));
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, []);

  useEffect(() => {
    let revision: number | undefined;
    let request: AbortController | undefined;
    async function check() {
      if (document.visibilityState !== "visible" || request) return;
      request = new AbortController();
      const { signal } = request;
      try {
        const current = await client.request<{ revision: number }>("library/revision", { signal });
        if (!signal.aborted && current.revision !== revision) setRefresh((value) => value + 1);
        revision = current.revision;
      } catch (error) {
        if (!signal.aborted && sessionEnded(error)) onSessionEnded();
      } finally {
        request = undefined;
      }
    }
    void check();
    const timer = setInterval(check, 4_000);
    document.addEventListener("visibilitychange", check);
    return () => {
      request?.abort();
      clearInterval(timer);
      document.removeEventListener("visibilitychange", check);
    };
  }, [client, onSessionEnded]);

  const context = {
    client,
    refresh,
    onSessionEnded,
    onChange: () => setRefresh((value) => value + 1),
  };
  const openPhoto: OpenPhoto = (id, ids) => {
    neighbors.current = { ids, back: location.hash || pictures };
    location.hash = `${route.area === "map" ? map : pictures}/foto/${id}`;
  };
  const defaultBack = route.area === "map" ? map : pictures;
  const matchingNeighbors =
    route.photo !== undefined && neighbors.current?.ids.includes(route.photo)
      ? neighbors.current
      : undefined;
  const workspace =
    route.photo === undefined ? route : parseRoute(matchingNeighbors?.back ?? defaultBack);

  return (
    <>
      <nav className="lan-navigation" aria-label="Bibliotheksbereiche">
        <a href={pictures} aria-current={route.area === "photos" ? "page" : undefined}>
          <Icon name="photos" />
          Bilder
        </a>
        <a href={people} aria-current={route.area === "people" ? "page" : undefined}>
          <Icon name="people" />
          Personen
        </a>
        <a href={map} aria-current={route.area === "map" ? "page" : undefined}>
          <Icon name="map" />
          Weltkarte
        </a>
      </nav>
      <main className="lan-library">
        <div hidden={route.photo !== undefined}>
          {workspace.area === "map" ? (
            <Map context={context} open={openPhoto} />
          ) : workspace.area === "people" ? (
            <People person={workspace.person} context={context} open={openPhoto} />
          ) : (
            <Pictures context={context} open={openPhoto} />
          )}
        </div>
        {route.photo !== undefined && (
          <PhotoViewer
            id={route.photo}
            context={context}
            siblings={matchingNeighbors?.ids ?? []}
            back={matchingNeighbors?.back ?? defaultBack}
          />
        )}
      </main>
    </>
  );
}
