import { useTheme } from "../../theme/ThemeContext";
import { WinterScene } from "../layout/WinterScene";
import "./holiday-look.css";

export default function HolidayLookSettings() {
  const { holidayLook, setHolidayLook, snowPaused, setSnowPaused, snowmanStage } = useTheme();
  return (
    <section className="holiday-settings" aria-labelledby="holiday-look-title">
      <WinterScene />
      <div className="holiday-settings__copy">
        <h3 id="holiday-look-title">Weihnachtslook</h3>
        <p aria-live="polite">
          {!holidayLook
            ? "Lichter in der Kopfleiste und ein verschneites Dorf in der Seitenleiste."
            : [
                "Klicke in den Schnee. Vielleicht entsteht mehr als ein Schneeberg …",
                "Eine Kugel liegt schon. Was kommt obendrauf?",
                "Noch ein Klick und der Wintergast ist da!",
                "Frohe Weihnachten! Noch eine Runde?",
              ][snowmanStage]}
        </p>
        <div className="holiday-settings__actions">
          <button
            type="button"
            className="secondary-button"
            onClick={() => setHolidayLook(!holidayLook)}
          >
            {holidayLook ? "Weihnachtslook ausschalten" : "Weihnachtslook aktivieren"}
          </button>
          {holidayLook && (
            <button
              type="button"
              className="secondary-button"
              onClick={() => setSnowPaused(!snowPaused)}
            >
              {snowPaused ? "Schnee fortsetzen" : "Schnee pausieren"}
            </button>
          )}
        </div>
      </div>
    </section>
  );
}
