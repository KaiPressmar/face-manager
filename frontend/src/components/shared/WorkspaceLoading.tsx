import { Icon } from "./Icon";
import "./WorkspaceLoading.css";

/** Keep placeholders inert and announce the operation once, outside the decorative rows. */
export function LoadingRows({ count = 4 }: { count?: number }) {
  return (
    <div className="loading-rows" aria-hidden="true">
      {Array.from({ length: count }, (_, index) => (
        <div key={index}>
          <span className="loading-placeholder" />
          <span className="loading-placeholder" />
        </div>
      ))}
    </div>
  );
}

export function SettingsLoading() {
  return (
    <div className="settings-loading" role="status" aria-label="Einstellungen werden geladen">
      <div aria-hidden="true">
        <div className="loading-placeholder loading-search" />
        <LoadingRows count={5} />
      </div>
      <div aria-hidden="true">
        <div className="loading-placeholder loading-heading" />
        <div className="loading-options">
          {[0, 1, 2].map((i) => (
            <span key={i} className="loading-placeholder" />
          ))}
        </div>
        <LoadingRows count={3} />
      </div>
    </div>
  );
}

export default function WorkspaceLoading({ page }: { page: "settings" | "renaming" | "map" }) {
  if (page === "map")
    return (
      <section className="map-loading">
        <header>
          <h1>Fotokarte</h1>
          <span className="loading-placeholder" aria-hidden="true" />
        </header>
        <div className="map-loading__layout" role="status" aria-label="Karte wird geladen">
          <div className="map-loading__surface loading-placeholder" aria-hidden="true">
            <Icon name="map" size={40} />
          </div>
          <LoadingRows />
        </div>
      </section>
    );
  return (
    <section className="settings-page">
      <div className="settings-page__header">
        <h1 className="settings-page__title">
          {page === "settings" ? "Einstellungen" : "Dateinamen"}
        </h1>
        {page === "renaming" && (
          <div className="loading-placeholder loading-caption" aria-hidden="true" />
        )}
      </div>
      {page === "settings" ? (
        <SettingsLoading />
      ) : (
        <div role="status" aria-label="Dateinamen werden geladen">
          <div className="loading-placeholder loading-search" aria-hidden="true" />
          <LoadingRows count={6} />
        </div>
      )}
    </section>
  );
}
