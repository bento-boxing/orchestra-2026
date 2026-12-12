import { fmt, type AppData } from "../data";

export function Town({ data }: { data: AppData }) {
  const { town, jury } = data;
  const t = town.compare.town;
  const c = town.compare.county;
  const latest = town.presidential[town.presidential.length - 1];
  const waves = Object.entries(town.arrival_waves);
  const maxWave = Math.max(...waves.map(([, v]) => v));
  const noHispanic = jury.per_jury.hispanic.pct_zero;

  return (
    <section id="town" className="chapter snow">
      <div className="chapter-inner">
        <p className="kicker">Storm Lake, Iowa. Population {fmt.format(t.population)}.</p>
        <h2 className="headline">Families who have farmed here for a century, and families who came for the plant.</h2>
        <p className="lede">
          A lake town in northwest Iowa, seat of Buena Vista County. The pork plant has drawn workers from Laos, Mexico
          and beyond for decades. Today {Math.round(t.pct_hispanic_population)}% of the town is Hispanic, and the county
          around it voted {Math.round(latest.gop_pct)}% Republican in {latest.year}.
        </p>

        <div className="town-grid">
          <div>
            <div className="facts">
              <div className="fact">
                <b>{t.pct_foreign_born}%</b>
                <span>of town residents were born outside the US</span>
              </div>
              <div className="fact">
                <b>{t.pct_speak_non_english_at_home}%</b>
                <span>speak a language other than English at home</span>
              </div>
              <div className="fact">
                <b>{t.pct_employed_in_manufacturing}%</b>
                <span>of working residents are in manufacturing, mostly food processing</span>
              </div>
              <div className="fact">
                <b>{town.economy.meatpacking_establishment_location_quotient}×</b>
                <span>the national concentration of meatpacking plants, county-wide</span>
              </div>
            </div>

            <div style={{ marginTop: "2.5rem" }}>
              <h3 className="panel-title">Residents born abroad, by when they arrived</h3>
              <div className="waves" role="img" aria-label={waves.map(([k, v]) => `${k}: ${v}`).join(", ")}>
                {waves.map(([label, v]) => (
                  <div className="wave" key={label}>
                    <em>{fmt.format(v)}</em>
                    <i style={{ height: `${(v / maxWave) * 75}%` }} />
                    <small>{label}</small>
                  </div>
                ))}
              </div>
            </div>
          </div>

          <div>
            <h3 className="panel-title">Who gets called for jury duty</h3>
            <p className="panel-sub">Share Hispanic at each step. Only adult citizens of the county can serve.</p>
            <div className="bars">
              {town.funnel.map((f, i) => (
                <div className={`bar-row ${i === town.funnel.length - 1 ? "emph" : ""}`} key={f.label}>
                  <span>{f.label}</span>
                  <div className="bar-track">
                    <div className="bar-fill" style={{ width: `${f.pct_hispanic * 2}%` }} />
                  </div>
                  <span className="num">{f.pct_hispanic}%</span>
                </div>
              ))}
            </div>
            <p className="callout">
              A town that is <b>{Math.round(t.pct_hispanic_population)}% Hispanic</b> draws its juries from a county pool
              that is <b>{Math.round(c.pct_hispanic_jury_pool)}%</b>. In {noHispanic}% of the juries we seated, there was
              no Hispanic juror at all.
            </p>
          </div>
        </div>

        <p className="source-note">
          {town.acs_release} (US Census Bureau), BLS QCEW, county election returns. Jury pool: {fmt.format(jury.pool_size)}{" "}
          synthetic residents built from census microdata, {fmt.format(jury.juries_drawn)} juries drawn at random.
        </p>
      </div>
    </section>
  );
}
