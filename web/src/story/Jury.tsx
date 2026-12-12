import { fmt, type AppData, type Juror } from "../data";
import { LeanTrack, Shot } from "../ui";

function Seat({ j }: { j: Juror }) {
  return (
    <div className="seat">
      <Shot ratio="1 / 1" src={`/gen/juror-${j.seat}.jpg`} alt={`Portrait of ${j.name}`} />
      <h3>{j.name}</h3>
      <p className="who">
        {j.age}, {j.occupation.toLowerCase() === "retired" ? "retired" : j.occupation}
      </p>
      <LeanTrack value={j.gut_leaning} />
    </div>
  );
}

export function Jury({ data }: { data: AppData }) {
  const { jury } = data;
  const js = jury.jurors;
  const count = (f: (j: Juror) => boolean) => js.filter(f).length;
  const hisp = jury.per_jury.hispanic;
  const thisJury = count((j) => j.ethnicity === "hispanic");
  const maxBin = Math.max(...hisp.hist.map((b) => b.juries));
  const shownBins = hisp.hist.filter((b) => b.n <= 8);

  return (
    <section id="jury" className="chapter snow">
      <div className="chapter-inner">
        <div className="jury-head">
          <div>
            <p className="kicker">The most typical of {fmt.format(jury.juries_drawn)} juries we seated</p>
            <h2 className="headline">Twelve people from Buena Vista County.</h2>
            <p className="lede">Synthetic residents, built from census data and calibrated to the county.</p>
          </div>
          <div className="jury-stats">
            <div>
              <b>{count((j) => j.community === "rural")}</b>
              <span>live in the country</span>
            </div>
            <div>
              <b>{thisJury}</b>
              <span>Hispanic</span>
            </div>
            <div>
              <b>{count((j) => j.gun_in_home === "yes")}</b>
              <span>keep a gun at home</span>
            </div>
            <div>
              <b>{count((j) => j.party === "republican")}</b>
              <span>Republicans</span>
            </div>
          </div>
        </div>

        <div className="jurybox">
          <p className="row-label">Live in the country</p>
          {js.filter((j) => j.community === "rural").map((j) => <Seat key={j.seat} j={j} />)}
          <p className="row-label">Live in Storm Lake</p>
          {js.filter((j) => j.community === "town").map((j) => <Seat key={j.seat} j={j} />)}
        </div>
        <p className="source-note">Each line: where the juror leans before deliberating, not guilty to guilty.</p>

        <div className="hist">
          <h3 className="panel-title">Hispanic jurors per jury, {fmt.format(jury.juries_drawn)} draws</h3>
          <div className="hist-bars" role="img" aria-label={shownBins.map((b) => `${b.n} Hispanic jurors: ${b.juries} juries`).join(", ")}>
            {shownBins.map((b) => (
              <div
                key={b.n}
                className={b.n === 0 ? "zero" : b.n === thisJury ? "this" : ""}
                style={{ height: `${(b.juries / maxBin) * 100}%` }}
                title={`${b.n}: ${fmt.format(b.juries)} juries`}
              />
            ))}
          </div>
          <div className="hist-axis">
            {shownBins.map((b) => (
              <span key={b.n}>{b.n}</span>
            ))}
          </div>
          <div className="legend">
            <span><i style={{ background: "var(--night)" }} />No Hispanic juror: {hisp.pct_zero}% of juries</span>
            <span><i className="outline" />This jury</span>
          </div>
        </div>
      </div>
    </section>
  );
}
