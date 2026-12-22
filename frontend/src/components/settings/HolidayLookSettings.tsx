import { useEffect, useState } from "react";
import { useTheme } from "../../theme/ThemeContext";
import "./holiday-look.css";

const SNOW_DURATION = 6000;

export default function HolidayLookSettings() {
  const { holidayLook, setHolidayLook } = useTheme();
  const [snowing, setSnowing] = useState(false);

  useEffect(() => {
    if (!snowing) return;
    const timer = window.setTimeout(() => setSnowing(false), SNOW_DURATION);
    return () => window.clearTimeout(timer);
  }, [snowing]);

  useEffect(() => {
    if (!holidayLook) setSnowing(false);
  }, [holidayLook]);

  return (
    <section className="holiday-settings" aria-labelledby="holiday-look-title">
      <div className="holiday-settings__preview">
        <span className="holiday-settings__flake" aria-hidden="true">
          ❄
        </span>
        <div>
          <h3 id="holiday-look-title">Weihnachtslook</h3>
          <p>Festliche Akzente für deinen App-Rahmen. Fotos und Karte bleiben unverändert.</p>
        </div>
        {snowing && (
          <span className="holiday-settings__snow" aria-hidden="true">
            {[0, 1, 2, 3, 4, 5, 6].map((flake) => (
              <span key={flake}>❄</span>
            ))}
          </span>
        )}
      </div>
      <div className="holiday-settings__actions">
        <button
          type="button"
          className="secondary-button"
          onClick={() => setHolidayLook(!holidayLook)}
        >
          {holidayLook ? "Weihnachtslook ausschalten" : "Weihnachtslook aktivieren"}
        </button>
        <button type="button" className="secondary-button" onClick={() => setSnowing(!snowing)}>
          {snowing ? "Schnee stoppen" : "Schnee kurz rieseln lassen"}
        </button>
      </div>
    </section>
  );
}
