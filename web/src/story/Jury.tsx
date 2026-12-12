import { fmt, type AppData, type Juror } from "../data";
import { LeanTrack } from "../ui";

function Seat({ j }: { j: Juror }) {
  return (
    <div className="seat">
      <span className="seat-no">Seat {j.seat}</span>
      <h3>{j.name}</h3>
      <p className="who">
        {j.age}, {j.occupation.toLowerCase() === "retired" ? "retired" : j.occupation}
      </p>
      <p className="bio">{j.bio}</p>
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
            <p className="lede">
              Every juror is a synthetic resident, built from census microdata and calibrated to the county's real
              makeup and its 2024 vote. Each one carries attitudes from national survey data: guns, police, courts,
              immigration.
            </p>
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
        <p className="source-note">
          Each bar shows where a juror leans after reading the neutral case packet, from not guilty (left) to guilty
          (right). Names and bios are generated placeholders for the synthetic residents.
        </p>

        <div className="hist">
          <h3 className="panel-title">Hispanic jurors per jury, across {fmt.format(jury.juries_drawn)} random draws</h3>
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
            <span><i style={{ background: "var(--g)" }} />No Hispanic juror: {hisp.pct_zero}% of juries</span>
            <span><i style={{ background: "var(--ink)" }} />This jury</span>
          </div>
        </div>
      </div>
    </section>
  );
}
