import { fmt, type AppData } from "../data";
import { useSeen } from "../ui";
import { Locator } from "./Locator";


/** Storm Lake's story, from published history; see the source note. */
const ERAS = [
  { year: "1870", text: "The railroad lays out a town on the north shore of the lake. German, Irish, Swedish and Norwegian farm families take up the land around it." },
  { year: "1975", text: "Refugees from Laos and Vietnam arrive under Governor Robert Ray's resettlement program. Laos is still the second most common birthplace here." },
  { year: "1981", text: "The Hygrade packing plant closes. About 600 jobs go, the best-paid in town." },
  { year: "1982", text: "IBP buys the plant and reopens it within months, as its first pork plant." },
  { year: "1990s", text: "Workers come for the plant: first from Mexico, later from Cuba, Burma and Micronesia." },
  { year: "2001", text: "Tyson buys IBP. The plant on the edge of town becomes Tyson's." },
];

/** Hispanic share of Storm Lake's population, by census. The last point is our ACS release. */
const HISPANIC_SHARE = [
  { year: 1990, pct: 1, label: "1990" },
  { year: 2000, pct: 21, label: "2000" },
  { year: 2010, pct: 36, label: "2010" },
];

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
          <title>{`${p.label}: ${p.pct}% Hispanic`}</title>
          <circle cx={x(p.year)} cy={y(p.pct)} r={5} className="dot" />
          <circle cx={x(p.year)} cy={y(p.pct)} r={16} className="hit" />
          <text x={x(p.year)} y={y(p.pct) - 12} className="val">{p.pct}%</text>
          <text x={x(p.year)} y={H - 6} className="yr">{p.label}</text>
        </g>
      ))}
    </svg>
  );
}

export function Town({ data }: { data: AppData }) {
  const { town, jury } = data;
  const t = town.compare.town;
  const c = town.compare.county;
  const noHispanic = jury.per_jury.hispanic.pct_zero;
  const waves = Object.entries(town.arrival_waves);
  const maxWave = Math.max(...waves.map(([, n]) => n));
  const gop = town.presidential[town.presidential.length - 1];
  const [histRef, histSeen] = useSeen<HTMLDivElement>(0.3);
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

        <h3 className="sub-head">How it got here</h3>
        <div className="history">
          <ol className="eras">
            {ERAS.map((e) => (
              <li key={e.year}>
                <time>{e.year}</time>
                <span>{e.text}</span>
              </li>
            ))}
            <li className="now">
              <time>Today</time>
              <span>
                One of the only Iowa cities where most residents are not white. The county around it voted{" "}
                {Math.round(gop.gop_pct)}% Republican in {gop.year}.
              </span>
            </li>
          </ol>

          <div className={`history-charts grow ${histSeen ? "in" : ""}`} ref={histRef}>
            <div>
              <h4 className="panel-title">Hispanic share of the town</h4>
              <ShareChart today={t.pct_hispanic_population} />
            </div>
            <div>
              <h4 className="panel-title">Immigrants living here now, by when they arrived</h4>
              <div className="bars">
                {waves.map(([label, n], i) => (
                  <div className="bar-row" key={label} style={{ ["--i" as string]: i }}>
                    <span>{label}</span>
                    <div className="bar-track">
                      <div className="bar-fill" style={{ width: `${(n / maxWave) * 100}%` }} />
                    </div>
                    <span className="num">{fmt.format(n)}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>

        <h3 className="sub-head">Who lives here now</h3>
        <div className={`town-grid grow ${nowSeen ? "in" : ""}`} ref={nowRef}>
          <div className="facts">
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

          <div>
            <h3 className="panel-title">Share Hispanic, from town to jury pool</h3>
            <div className="bars">
              {town.funnel.map((f, i) => (
                <div
                  className={`bar-row ${i === town.funnel.length - 1 ? "emph" : ""}`}
                  key={f.label}
                  style={{ ["--i" as string]: i }}
                >
                  <span>{f.label}</span>
                  <div className="bar-track">
                    <div className="bar-fill" style={{ width: `${f.pct_hispanic * 2}%` }} />
                  </div>
                  <span className="num">{f.pct_hispanic}%</span>
                </div>
              ))}
            </div>
            <p className="callout">
              <b>{Math.round(t.pct_hispanic_population)}%</b> of the town, <b>{Math.round(c.pct_hispanic_jury_pool)}%</b> of
              the jury pool. {noHispanic}% of our juries had no Hispanic juror.
            </p>
          </div>
        </div>

        <p className="source-note">
          {town.acs_release} (US Census Bureau), BLS QCEW, county election returns. History: City of Storm Lake, State
          Historical Society of Iowa, Annals of Iowa; 1990–2010 shares from the decennial census as reported by the Iowa
          League of Cities and press.
        </p>
      </div>
    </section>
  );
}
