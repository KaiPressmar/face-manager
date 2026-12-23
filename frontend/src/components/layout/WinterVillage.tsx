import { useId } from "react";
import "./winter-village.css";

const stars = [
  [8, 49, 1],
  [18, 16, 2],
  [45, 31, 1.4],
  [67, 13, 1],
  [77, 39, 2.1],
  [95, 25, 1.3],
  [139, 34, 2],
  [153, 12, 1],
  [208, 38, 1.5],
  [226, 15, 2],
  [231, 57, 1],
];

// Coordinates follow the sag of the cord beneath the snowy eaves.
const lights = [
  [52, 86],
  [59, 82],
  [66, 75],
  [73, 66],
  [80, 74],
  [88, 82],
  [96, 86],
  [104, 89],
  [113, 90],
  [122, 89],
  [131, 86],
];

export default function WinterVillage() {
  const id = useId();
  const paint = (name: string) => `url(#${id}-${name})`;
  return (
    <svg
      className="winter-village"
      viewBox="0 0 240 140"
      width="240"
      height="140"
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <linearGradient id={id + "-snow"} x2="0" y2="1">
          <stop stopColor="#f8ffff" />
          <stop offset="1" stopColor="#b6d8e6" />
        </linearGradient>
        <linearGradient id={id + "-glass"} x2="0.35" y2="1">
          <stop stopColor="#fff7b2" />
          <stop offset=".58" stopColor="#ffc662" />
          <stop offset="1" stopColor="#ff8d48" />
        </linearGradient>
        <radialGradient id={id + "-warmth"}>
          <stop stopColor="#ffbd51" stopOpacity=".78" />
          <stop offset="1" stopColor="#ff8f3a" stopOpacity="0" />
        </radialGradient>
        <radialGradient id={id + "-halo"}>
          <stop stopColor="#ffefb9" stopOpacity=".35" />
          <stop offset="1" stopColor="#ffe7a4" stopOpacity="0" />
        </radialGradient>
        <g id={id + "-fir"}>
          <path fill="#644336" d="M-2-15H2V0H-2Z" />
          <path
            fill="#143f46"
            d="M0-79Q-5-61-12-52L-7-53Q-12-41-17-35L-11-36Q-16-26-21-21L-14-22Q-19-14-24-9Q-14-6-5-9L0-6L6-9Q14-5 24-9L14-22L21-21L11-36L17-35L7-53L12-52Q5-63 0-79Z"
          />
          <path fill="#286464" d="M0-76L-10-53L-5-55L-15-36L-7-40L-18-22L-9-26L-21-10L-5-14L0-9Z" />
          <path
            fill="#98c9d4"
            d="M-24-11L-11-26L0-34L13-24L24-11Q17-9 12-12L8-10L0-15L-7-10L-13-12Q-18-9-24-11Z"
          />
          <path
            fill={paint("snow")}
            d="M-24-12L-11-27L0-35L15-23L23-13L13-16L10-14L1-20L-5-15L-10-16L-17-12Z"
          />
          <path
            fill="#b5dce2"
            d="M-21-24L0-50L21-24Q17-21 12-25L7-23L0-28L-7-24L-10-26Q-16-22-21-24Z"
          />
          <path fill="#f3ffff" d="M-21-24L0-50L18-27L9-30L7-28L0-34L-7-29L-10-30Z" />
          <path fill="#abd4df" d="M-17-37L0-61L16-38L11-37L4-40L0-38L-6-41L-12-37Z" />
          <path fill="#f4ffff" d="M-17-37L0-63L13-41L6-45L4-43L0-46L-4-44L-7-45Z" />
          <path fill={paint("snow")} d="M0-80Q-5-64-12-53L-6-55L-4-53L1-57L7-53L11-54Q5-64 0-80Z" />
        </g>
        <g id={id + "-window"}>
          <circle r="17" fill={paint("warmth")} />
          <rect x="-7" y="-8" width="14" height="16" rx="1" fill="#4a2d2b" />
          <rect x="-5.5" y="-6.5" width="11" height="12.5" fill={paint("glass")} />
          <path d="M0-7V7M-6-1H6" stroke="#794232" strokeWidth="1.3" />
          <path d="M-8 8Q-4 6 8 8" stroke="#e9f8ff" strokeWidth="2" strokeLinecap="round" />
        </g>
      </defs>

      <circle cx="181" cy="24" r="32" fill={paint("halo")} />
      <circle cx="181" cy="24" r="12" fill="#ffdf97" />
      <circle cx="179.5" cy="22.5" r="11" fill="#fff3c8" />
      <g fill="#eac88a" opacity=".58">
        <circle cx="174.5" cy="22" r="2" />
        <circle cx="180" cy="29" r="1.5" />
        <circle cx="185" cy="18" r="1.1" />
      </g>
      {stars.map(([x, y, r]) => (
        <path
          key={x}
          className="winter-village__star"
          transform={`translate(${x} ${y}) scale(${r})`}
          d="M0-2L.45-.45L1.6 0L.45.45L0 2L-.45.45L-1.6 0L-.45-.45Z"
        />
      ))}

      {/* Distant, cooler ridges leave the sky transparent. */}
      <path
        d="M0 84L17 69L32 72L55 52L91 80L121 72L148 50L172 69L183 65L204 84L231 61L240 67V119H0Z"
        fill="#6d9fac"
        opacity=".68"
      />
      <path
        fill="#c6e2eb"
        d="M32 72L55 52L74 67L58 61L55 65L50 61ZM126 68L148 50L172 69L152 60L148 66L143 60ZM215 75L231 61L240 67V73L232 68L228 71L227 68Z"
      />
      <path fill="#427782" d="M0 82Q40 67 95 91Q126 84 154 78T207 85L240 79V120H0Z" />
      {[
        [5, 106, 0.57],
        [43, 104, 0.67],
        [56, 102, 0.46],
        [133, 102, 0.56],
        [149, 104, 0.43],
        [159, 102, 0.31],
        [226, 102, 0.37],
        [239, 102, 0.54],
      ].map(([x, y, scale]) => (
        <use
          key={x}
          href={"#" + id + "-fir"}
          transform={`translate(${x} ${y}) scale(${scale})`}
          opacity=".74"
        />
      ))}
      <path fill="#a2c6d6" d="M0 91Q44 87 111 101T240 95V140H0Z" />
      <path fill={paint("snow")} d="M0 105Q44 98 99 108T180 109Q216 101 240 106V140H0Z" />
      <ellipse cx="92" cy="114" rx="57" ry="5" fill="#8bb4c9" opacity=".6" />

      {/* A log cabin, lit from within. */}
      <g strokeLinejoin="round">
        <path fill="#774336" d="M52 82L73 59L98 82V114H52Z" />
        <path fill="#533436" d="M98 82H132V114H98Z" />
        {[88, 94, 100, 106, 112].map((y) => (
          <path key={y} d={`M52 ${y}H132`} stroke="#301f2a" strokeOpacity=".44" strokeWidth="1.5" />
        ))}
        <path fill="#9e5941" d="M55 86L73 66L93 86Z" />
        <path fill="#402a2c" d="M63 92H77V114H63Z" />
        <path fill="#a95c3e" d="M65 94H75V114H65Z" />
        <path fill={paint("glass")} d="M67 96H73V102H67Z" />
        <circle fill="#ffd082" cx="73" cy="106" r="1" />
        <use href={"#" + id + "-window"} x="87" y="100" />
        <use href={"#" + id + "-window"} x="115" y="100" />
        <use href={"#" + id + "-window"} transform="translate(73 79) scale(.6)" />
        <path d="M46 83L73 54H111L139 83L136 86H97L73 63L49 87Z" fill="#472e32" />
        <path d="M73 56H110L136 81H97Z" fill="#a7cddf" />
        <path
          d="M47 81L71 54Q73 52 79 53H108Q112 52 116 57L137 79Q140 84 135 83L128 81Q124 86 119 82H102L96 83L73 60L51 84Q45 87 47 81Z"
          fill={paint("snow")}
        />
        <path d="M105 64V44H115V65Q109 68 105 64Z" fill="#89503d" />
        <path d="M112 44H115V65H112Z" fill="#562f30" />
        <path stroke="#4b3031" d="M104 49H115M105 57H115M110 49V57" />
        <rect x="103" y="43" width="14" height="5" rx="1" fill="#593538" />
        <path d="M103 44Q104 40 112 42Q117 41 117 45L108 44L105 46Z" fill="#effcff" />
        <g className="winter-village__smoke" fill="none" strokeLinecap="round">
          <path d="M110 39C110 32 123 34 119 26S116 18 126 11" strokeWidth="4" />
          <path d="M111 38C114 32 127 32 124 25S124 18 132 16" strokeWidth="2.5" />
        </g>
        <path
          fill="none"
          d="M49 85Q64 83 73 64Q88 83 98 85Q115 93 135 83"
          stroke="#322c31"
          strokeWidth="1.3"
        />
        {lights.map(([x, y], index) => (
          <g key={x} className="winter-village__light" transform={`translate(${x} ${y})`}>
            <circle r="5" fill={paint("warmth")} />
            <circle r="1.6" fill={["#ffc862", "#fff5b4", "#ff8573", "#8ff1d9"][index % 4]} />
          </g>
        ))}
      </g>

      <path
        d="M26 116Q36 110 67 115L85 114Q105 109 121 114Q138 108 151 115Q117 119 87 117Z"
        fill="#f8feff"
      />
      <path
        d="M66 114H76Q76 119 101 122T121 140H76Q94 131 78 125T66 114Z"
        fill="#94bacb"
        opacity=".54"
      />
      <path d="M63 114H80M60 117H83" stroke="#845044" strokeWidth="2" strokeLinecap="round" />
      <use href={"#" + id + "-fir"} transform="translate(23 114) scale(1.05)" />
      <use href={"#" + id + "-fir"} transform="translate(45 120) scale(.62)" />
      <path
        d="M0 117Q15 111 29 116T55 119Q67 120 68 125Q46 121 35 123Q11 127 0 123Z"
        fill="#f6feff"
      />
      <path d="M124 137Q144 125 168 132T240 125V140H124Z" fill="#f1fbff" opacity=".65" />
    </svg>
  );
}
