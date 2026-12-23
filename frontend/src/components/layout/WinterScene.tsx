import { useEffect, useRef, useId } from "react";
import { useTheme } from "../../theme/ThemeContext";
import { useWinterSurprises } from "./useWinterSurprises";
import WinterSleigh from "./WinterSleigh";
import WinterVillage from "./WinterVillage";
import { animateSnow } from "./winterSnow";
import "./winter-scene.css";

// Two mirrored swags frame a snowflake. The wire is confined to the free header space.
function Garland() {
  const gradient = useId();
  const flake = useId();
  return (
    <>
      <svg
        className="winter-garland"
        viewBox="0 0 400 44"
        preserveAspectRatio="xMidYMin meet"
        fill="none"
      >
        <defs>
          <radialGradient id={gradient}>
            <stop stopColor="currentColor" stopOpacity=".45" />
            <stop offset="1" stopColor="currentColor" stopOpacity="0" />
          </radialGradient>
        </defs>
        {[false, true].map((mirror) => (
          <g key={String(mirror)} transform={mirror ? "translate(400 0) scale(-1 1)" : undefined}>
            <path d="M4 -2Q102 39 200 1" stroke="var(--winter-cord)" strokeWidth="1.5" />
            {[24, 54, 85, 116, 147, 178].map((x) => {
              const t = (x - 4) / 196;
              const y = -2 + 82 * t - 79 * t * t;
              return (
                <g
                  key={x}
                  className="winter-bulb"
                  transform={`translate(${x} ${y}) rotate(${(t - 0.5) * 36})`}
                >
                  <path d="M0 -1V4" stroke="var(--winter-cord)" strokeWidth="2.5" />
                  <circle cy="7" r="13" fill={`url(#${gradient})`} />
                  <rect x="-2.7" y="3" width="5.4" height="8" rx="2.7" fill="currentColor" />
                  <path d="M-1 5v2" stroke="#fff9db" strokeWidth="1.2" strokeLinecap="round" />
                </g>
              );
            })}
          </g>
        ))}
        <path d="M200 0v15" stroke="currentColor" />
        <path
          id={flake}
          transform="translate(200 24)"
          stroke="currentColor"
          strokeLinecap="round"
          strokeWidth="1.5"
          d="M0 -11V11M-9.53 -5.5L9.53 5.5M-9.53 5.5L9.53 -5.5 M-3 -8L0 -5L3 -8 M-3 8L0 5L3 8 M-8 -1L-4.33 -2.5L-5 -7 M8 1L4.33 2.5L5 7 M-8 1L-4.33 2.5L-5 7 M8 -1L4.33 -2.5L5 -7"
        />
      </svg>
      <svg className="winter-pendant" viewBox="188 0 24 38" fill="none">
        <path d="M200 0v15" stroke="currentColor" />
        <use href={`#${flake}`} />
      </svg>
    </>
  );
}

export function WinterLights() {
  const { holidayLook, snowPaused, snowmanStage } = useTheme();
  const surprise = useWinterSurprises(holidayLook && !snowPaused);
  if (!holidayLook) return null;
  return (
    <>
      <div
        className="winter-lights"
        data-surprise={surprise}
        data-paused={snowPaused}
        aria-hidden="true"
      >
        <Garland />
        <WinterSleigh />
      </div>
      {snowmanStage === 3 && (
        <span className="winter-finale" data-paused={snowPaused} aria-hidden="true">
          {Array.from({ length: 44 }, (_, i) => (
            <span
              key={i}
              style={{
                left: ((i * 37) % 100) + "%",
                animationDelay: ((i * 13) % 19) / 10 + "s",
                animationDuration: 2.8 + ((i * 7) % 13) / 10 + "s",
                fontSize: 12 + (i % 4) * 4,
              }}
            >
              {i % 4 ? "❄" : "✦"}
            </span>
          ))}
        </span>
      )}
    </>
  );
}

function Snowman({ stage }: { stage: number }) {
  return (
    <svg className="winter-snowman" viewBox="0 0 240 140" aria-hidden="true">
      <g transform="translate(186 117)">
        <ellipse cx="1" cy="4" rx="26" ry="3" fill="#709fbf" opacity=".46" />
        {stage >= 1 && (
          <g className="winter-ball">
            <ellipse cy="-9" rx="16" ry="14" fill="#c5e0f1" />
            <ellipse cx="-2" cy="-11" rx="14" ry="12" fill="#fcfeff" />
          </g>
        )}
        {stage >= 2 && (
          <g className="winter-ball">
            <path
              d="M-9 -24l-13 -9m4 3v-6 M10 -25l12 -10m-5 4 6 1"
              stroke="#58382d"
              fill="none"
              strokeLinecap="round"
              strokeWidth="2"
            />
            <ellipse cy="-27" rx="12" ry="11" fill="#cce4f6" />
            <circle cx="-1" cy="-28" r="10.5" fill="#fff" />
            <circle cy="-26" r="1.5" fill="#20354b" />
            <circle cy="-20" r="1.5" fill="#20354b" />
          </g>
        )}
        {stage === 3 && (
          <g className="winter-ball">
            <path d="M5 -35 Q14 -24 21 -27" stroke="#b22039" strokeWidth="5" fill="none" />
            <circle cy="-43" r="10.5" fill="#e1eff9" />
            <circle cx="-1" cy="-44" r="9.5" fill="#fff" />
            <path
              d="M-9 -35Q0 -32 9 -35"
              stroke="#e64344"
              strokeLinecap="round"
              strokeWidth="5"
              fill="none"
            />
            <circle cx="-5.5" cy="-44" r="1.2" fill="#10253d" />
            <circle cx="2" cy="-44" r="1.2" fill="#10253d" />
            <path d="M-2 -43l-11 3h11Z" fill="#ef842b" />
            <path d="M-3 -38q4 2 6 -2" stroke="#163953" fill="none" strokeLinecap="round" />
            <g transform="rotate(10 0 -49)">
              <path d="M-10 -49Q-9 -65 8 -61l8 6 -8 -1 2 7Z" fill="#e33847" />
              <path d="M-10 -49h20" stroke="#fff4dd" strokeLinecap="round" strokeWidth="4" />
              <circle cx="16" cy="-55" r="3" fill="white" />
            </g>
          </g>
        )}
      </g>
    </svg>
  );
}

const actions = [
  "Schneemann bauen",
  "Zweite Schneekugel aufsetzen",
  "Schneemann fertigstellen",
  "Schneemann neu bauen",
];

export function WinterScene() {
  const { holidayLook, setHolidayLook, snowmanStage, buildSnowman, snowPaused } = useTheme();
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    if (canvas.current && holidayLook) return animateSnow(canvas.current);
  }, [holidayLook]);
  const label = holidayLook ? actions[snowmanStage] : "Winterdorf einschalten";
  return (
    <button
      type="button"
      className="winter-scene"
      data-stage={snowmanStage}
      data-paused={!holidayLook || snowPaused}
      title={label}
      aria-label={label}
      onClick={holidayLook ? buildSnowman : () => setHolidayLook(true)}
    >
      <WinterVillage />
      {holidayLook && <span className="winter-comet winter-comet--distant" aria-hidden="true" />}
      {snowmanStage === 3 && <span className="winter-comet" aria-hidden="true" />}
      {holidayLook && (
        <canvas
          ref={canvas}
          width="480"
          height="280"
          data-paused={snowPaused}
          data-stage={snowmanStage}
          aria-hidden="true"
        />
      )}
      {snowmanStage > 0 && <Snowman stage={snowmanStage} />}
    </button>
  );
}
