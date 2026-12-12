import { fmt, type AppData, type Juror } from "../data";
import { LeanTrack, Shot } from "../ui";

const PARTY: Record<string, string> = { republican: "Republican", democrat: "Democrat", independent: "Independent" };
const IMMIGRATION: Record<string, string> = {
  reduce: "Wants less immigration",
  same: "Immigration as it is",
  increase: "Wants more immigration",
};

/** The survey answers that bear on this case, in plain words. */
function traits(j: Juror): string[] {
  return [
    `${PARTY[j.party] ?? j.party}, ${j.ideology}`,
    j.gun_in_home === "yes" ? "Gun at home" : "No gun at home",
    j.afraid_at_night === "yes" ? "Afraid out at night" : "Not afraid at night",
    IMMIGRATION[j.immigration_level] ?? j.immigration_level,
  ];
}

function Seat({ j }: { j: Juror }) {
  return (
    <div className="seat">
      <Shot ratio="1 / 1" src={`/gen/juror-${j.resident_id}.jpg`} alt={`Portrait of ${j.name}`} />
      <h3>{j.name}</h3>
      <p className="who">
        {j.age}, {j.occupation.toLowerCase() === "retired" ? "retired" : j.occupation}
      </p>
      <ul className="traits">
        {traits(j).map((t) => (
          <li key={t}>{t}</li>
        ))}
      </ul>
      <LeanTrack value={j.gut_leaning} />
    </div>
  );
}

export function Jury({ data }: { data: AppData }) {
  const { jury, metrics } = data;
  const js = jury.jurors;
  const count = (f: (j: Juror) => boolean) => js.filter(f).length;

  return (
    <section id="jury" className="chapter snow">
      <div className="chapter-inner">
        <div className="jury-head">
          <div>
            <p className="kicker">One of the {fmt.format(metrics.juries_simulated)} juries we ran</p>
            <h2 className="headline">Twelve AI personas from Buena Vista County.</h2>
            <p className="lede">Built from census data and calibrated to the county.</p>
          </div>
          <div className="jury-stats">
            <div>
              <b>{count((j) => j.community === "rural")}</b>
              <span>live in the country</span>
            </div>
            <div>
              <b>{count((j) => j.ethnicity === "hispanic")}</b>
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

        <div className="lean-key">
          <div className="lean-key-scale" aria-hidden="true">
            <div className="lean-track">
              <span className="lean-dot ng" style={{ left: "20%" }} />
              <span className="lean-dot g" style={{ left: "80%" }} />
            </div>
            <div className="lean-key-labels">
              <span>Not guilty</span>
              <span>Undecided</span>
              <span>Guilty</span>
            </div>
          </div>
        </div>

        <div className="jurybox">
          <p className="row-label">Live in the country</p>
          {js.filter((j) => j.community === "rural").map((j) => <Seat key={j.seat} j={j} />)}
          <p className="row-label">Live in Storm Lake</p>
          {js.filter((j) => j.community === "town").map((j) => <Seat key={j.seat} j={j} />)}
        </div>
        <p className="source-note">Names and photos are illustrations. Ages, jobs, views and leanings are each juror's own; views come from the General Social Survey model, calibrated to the county.</p>
      </div>
    </section>
  );
}
