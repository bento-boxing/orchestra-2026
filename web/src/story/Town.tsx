import { fmt, type AppData } from "../data";
import { useSeen } from "../ui";
import { Locator } from "./Locator";


/** Hispanic share of Storm Lake's population, by census. The last point is our ACS release. */
const HISPANIC_SHARE = [
  { year: 1990, pct: 1, label: "1990" },
  { year: 2000, pct: 21, label: "2000" },
  { year: 2010, pct: 36, label: "2010" },
];

/** The share line; it draws left to right once the chart is on screen (see .grow in styles.css). */
function ShareChart({ today }: { today: number }) {
  const points = [...HISPANIC_SHARE, { year: 2022, pct: Math.round(today), label: "Today" }];
  const W = 480, H = 200, L = 8, R = 40, T = 28, B = 30;
  const x = (y: number) => L + ((y - 1990) / (2022 - 1990)) * (W - L - R);
  const y = (p: number) => T + (1 - p / 50) * (H - T - B);
  const path = points.map((p, i) => `${i ? "L" : "M"}${x(p.year)},${y(p.pct)}`).join(" ");
  return (
    <svg className="share-chart" viewBox={`0 0 ${W} ${H}`} role="img"
      aria-label={`Hispanic share of Storm Lake: ${points.map((p) => `${p.label} ${p.pct}%`).join(", ")}`}>
      <line x1={L} x2={W - R} y1={y(0)} y2={y(0)} className="base" />
      <path d={path} className="line" pathLength={1} />
      {points.map((p) => (
        <g key={p.label} className="pt" style={{ transitionDelay: `${((p.year - 1990) / 32) * 2.2}s` }}>
          <circle cx={x(p.year)} cy={y(p.pct)} r={5} className="dot" />
          <text x={x(p.year)} y={y(p.pct) - 12} className="val">{p.pct}%</text>
        </g>
      ))}
      {points.map((p) => (
        <text key={p.label} x={x(p.year)} y={H - 6} className="yr">{p.label}</text>
      ))}
    </svg>
  );
}

export function Town({ data }: { data: AppData }) {
  const { town } = data;
  const t = town.compare.town;
  const [shareRef, shareSeen] = useSeen<HTMLDivElement>(0.5);
  const [nowRef, nowSeen] = useSeen<HTMLDivElement>(0.3);

  return (
    <section id="town" className="chapter snow">
      <div className="chapter-inner">
        <p className="kicker">Storm Lake, Iowa. Population {fmt.format(t.population)}.</p>
        <h2 className="headline">Families who have farmed here for a century, and families who came for the plant.</h2>

        <Locator />

        <figure className="town-photo">
          <img
            src="/photos/storm-lake-aerial.jpg"
            alt="Storm Lake from the air: tree-lined streets of houses on the north shore of the lake, with flat farmland beyond"
            loading="lazy"
          />
          <figcaption>The town on the north shore of the lake, farmland on every side.</figcaption>
        </figure>

        <h3 className="sub-head">Hispanic share of the town</h3>
        <div className={`share grow ${shareSeen ? "in" : ""}`} ref={shareRef}>
          <ShareChart today={t.pct_hispanic_population} />
        </div>

        <h3 className="sub-head">Who lives here now</h3>
        <div className={`facts grow ${nowSeen ? "in" : ""}`} ref={nowRef}>
          <div className="fact">
            <b>{Math.round(t.pct_hispanic_population)}%</b>
            <span>Hispanic</span>
          </div>
          <div className="fact">
            <b>{Math.round(t.pct_foreign_born)}%</b>
            <span>born abroad</span>
          </div>
          <div className="fact">
            <b>{Math.round(t.pct_speak_non_english_at_home)}%</b>
            <span>speak another language at home</span>
          </div>
          <div className="fact">
            <b>{Math.round(t.pct_employed_in_manufacturing)}%</b>
            <span>work in manufacturing</span>
          </div>
        </div>

        <p className="source-note">
          {town.acs_release} (US Census Bureau), BLS QCEW. 1990–2010 Hispanic shares from the decennial census as reported by the Iowa
          League of Cities and press.
        </p>
      </div>
    </section>
  );
}
