import React, { useId } from "react";
import { setFavorite, useFavorite } from "../../utils/favorites";
import "./favorite-toggle.css";

/** Heart outline or filled heart; inherits the text color. */
export const FavoriteHeartIcon: React.FC<{ filled: boolean }> = ({ filled }) => (
  <svg className="favorite-heart" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
    <path
      d="M10 16.6 3.9 10.8A3.9 3.9 0 0 1 9.4 5.3l.6.6.6-.6a3.9 3.9 0 0 1 5.5 5.5Z"
      fill={filled ? "currentColor" : "none"}
    />
  </svg>
);

export type FavoriteToggleVariant = "overlay" | "toolbar" | "inline" | "badge";

interface FavoriteToggleProps {
  imageId: number;
  /** Value from the loaded photo data; live changes come from the favorites store. */
  loaded?: boolean;
  /** Photo name for the accessible label, e.g. "Favorit: urlaub.jpg". */
  filename?: string;
  variant?: FavoriteToggleVariant;
  className?: string;
  /** Show the visible "Favorit" text (toolbar variant). */
  showLabel?: boolean;
  disabled?: boolean;
}

/**
 * The single heart control for photos. The accessible name stays fixed and
 * the state is exposed through aria-pressed, like the other toggles.
 */
const FavoriteToggle: React.FC<FavoriteToggleProps> = ({
  imageId,
  loaded,
  filename,
  variant = "inline",
  className,
  showLabel = variant === "toolbar",
  disabled = false,
}) => {
  const source = useId();
  const { favorite, pending, error } = useFavorite(imageId, loaded, source);
  const classes = [
    "favorite-toggle",
    `favorite-toggle--${variant}`,
    favorite && "favorite-toggle--active",
    className,
  ]
    .filter(Boolean)
    .join(" ");
  if (variant === "badge") {
    if (!favorite) return null;
    return (
      <span
        className={classes}
        role="img"
        aria-label={filename ? `Favorit: ${filename}` : "Favorit"}
        title="Favorit"
      >
        <FavoriteHeartIcon filled />
      </span>
    );
  }
  const label = filename ? `Favorit: ${filename}` : "Favorit";
  const stop = (event: React.SyntheticEvent) => event.stopPropagation();
  return (
    <>
      <button
        type="button"
        className={classes}
        aria-pressed={favorite}
        aria-busy={pending || undefined}
        aria-label={showLabel && !filename ? undefined : label}
        aria-keyshortcuts={variant === "toolbar" ? "F" : undefined}
        title={favorite ? "Aus Favoriten entfernen" : "Als Favorit markieren"}
        disabled={disabled}
        onPointerDown={stop}
        onMouseDown={stop}
        onKeyDown={(event) => {
          // Activation keys belong to the heart; menu and grid shortcuts keep working.
          if (event.key === "Enter" || event.key === " ") event.stopPropagation();
        }}
        onClick={(event) => {
          event.stopPropagation();
          event.preventDefault();
          setFavorite(imageId, !favorite, source);
        }}
      >
        <span className="favorite-toggle__icon" aria-hidden="true">
          <FavoriteHeartIcon filled={favorite} />
        </span>
        {showLabel && <span className="favorite-toggle__label">Favorit</span>}
      </button>
      {error && (
        <span className="favorite-toggle__error" role="alert">
          {error}
        </span>
      )}
    </>
  );
};

export default FavoriteToggle;
