import { fmt, type AppData } from "../data";

const PHOTOS = [
  { src: "/photos/lake.jpg", alt: "Storm Lake at dusk from the shore", caption: "The lake" },
  { src: "/gen/town-plant.jpg", alt: "Workers walking to the plant through snow at shift change", caption: "The plant" },
  { src: "/photos/farm.jpg", alt: "A lone farmhouse on a snowy hill at dusk", caption: "The farms" },
];

export function Town({ data }: { data: AppData }) {
  const { town, jury } = data;
  const t = town.compare.town;
  const c = town.compare.county;
  const noHispanic = jury.per_jury.hispanic.pct_zero;

  return (
    <section id="town" className="chapter snow">
      <div className="chapter-inner">
        <p className="kicker">Storm Lake, Iowa. Population {fmt.format(t.population)}.</p>
        <h2 className="headline">Families who have farmed here for a century, and families who came for the plant.</h2>

        <div className="town-photos visual-wide">
          {PHOTOS.map((p) => (
            <figure key={p.src} className="photo">
              <img src={p.src} alt={p.alt} loading="lazy" />
              <figcaption>{p.caption}</figcaption>
            </figure>
          ))}
        </div>

        <div className="town-grid">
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
              <b>{Math.round(t.pct_hispanic_population)}%</b> of the town, <b>{Math.round(c.pct_hispanic_jury_pool)}%</b> of
              the jury pool. {noHispanic}% of our juries had no Hispanic juror.
            </p>
          </div>
        </div>

        <p className="source-note">{town.acs_release} (US Census Bureau), BLS QCEW, county election returns.</p>
      </div>
    </section>
  );
}
