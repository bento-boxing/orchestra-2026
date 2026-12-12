import { useSeen } from "../ui";
import { IOWA_MAP, MILES_FROM_STORM_LAKE as MI, US_MAP } from "./mapData";

/** Where Storm Lake sits: the US with Iowa marked, then Iowa with Buena Vista County. */
export function Locator() {
  const [sx, sy] = US_MAP.stormLake;
  const [cx, cy] = US_MAP.chicago;
  const [lx, ly] = IOWA_MAP.stormLake;
  const [ref, seen] = useSeen<HTMLElement>(0.4);
  return (
    <figure className={`locator visual-wide ${seen ? "in" : ""}`} ref={ref}>
      <svg viewBox={`0 0 ${US_MAP.w} ${US_MAP.h}`} role="img" aria-label="Map of the United States with Iowa highlighted in the upper Midwest">
        <path d={US_MAP.nation} className="land" />
        <path d={US_MAP.borders} className="borders" />
        <path d={US_MAP.iowa} className="iowa" />
        <circle cx={cx} cy={cy} r={7} className="city" />
        <text x={cx + 14} y={cy + 10} className="lbl us">Chicago</text>
        <circle cx={sx} cy={sy} r={9} className="pin" style={{ transformOrigin: `${sx}px ${sy}px` }} />
      </svg>
      <svg viewBox={`0 0 ${IOWA_MAP.w} ${IOWA_MAP.h}`} role="img" aria-label="Map of Iowa with Buena Vista County and Storm Lake in the northwest">
        <path d={IOWA_MAP.outline} className="land" />
        <path d={IOWA_MAP.bv} className="county" />
        <path d={IOWA_MAP.counties} className="borders" />
        <path d={IOWA_MAP.outline} className="edge" pathLength={1} />
        {IOWA_MAP.cities.map((c) => (
          <g key={c.name}>
            <circle cx={c.at[0]} cy={c.at[1]} r={4} className="city" />
            <text x={c.at[0] + 8} y={c.at[1] + 16} className="lbl">{c.name}</text>
          </g>
        ))}
        <circle cx={lx} cy={ly} r={7} className="pin" style={{ transformOrigin: `${lx}px ${ly}px` }} />
        <g className="sl-labels">
          <text x={lx + 28} y={ly + 2} className="lbl strong">Storm Lake</text>
          <text x={lx + 28} y={ly + 22} className="lbl small">Buena Vista County</text>
        </g>
      </svg>
      <figcaption>
        Northwest Iowa. {MI["Sioux City"]} miles from Sioux City, {MI["Des Moines"]} from Des Moines, {MI.Chicago} from
        Chicago, as the crow flies.
      </figcaption>
    </figure>
  );
}
