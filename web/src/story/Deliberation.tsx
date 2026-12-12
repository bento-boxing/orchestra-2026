import type { AppData, RunEvent } from "../data";
import { Delta, SampleTag, pos } from "../ui";

/** The transcript lines worth showing in the pitch: the moments where people move, or refuse to. */
const HIGHLIGHT_SEATS_ORDER: [number, string][] = [
  [6, "find a house"],
  [4, "window first"],
  [2, "grandson"],
  [7, "hall light"],
  [10, "only his word"],
  [8, "reckless"],
  [4, "can't get there"],
];

export function Deliberation({ data }: { data: AppData }) {
  const { run, jury } = data;
  const turns = run.events.filter((e) => e.kind === "turn");
  const picked = HIGHLIGHT_SEATS_ORDER.map(([seat, phrase]) =>
    turns.find((e) => e.seat === seat && e.text?.toLowerCase().includes(phrase)),
  ).filter((e): e is RunEvent => Boolean(e));

  const first = run.events[0].leanings;
  const last = run.events[run.events.length - 1].leanings;
  const votes = run.events[run.events.length - 1].votes ?? {};

  return (
    <section id="deliberation" className="chapter snow">
      <div className="chapter-inner">
        <p className="kicker">Inside one deliberation</p>
        <h2 className="headline">Brenda moved. Wayne didn't.</h2>
        <p className="lede">
          Jurors read the neutral case packet, hear the openings, then talk it out. We record every juror's leaning
          after every line, and which argument they were answering.
        </p>
        <p style={{ marginTop: "1rem" }}>
          <SampleTag source={run.source}>Sample transcript: hand-written, using the real jury above</SampleTag>
        </p>

        <div className="delib-grid">
          <div className="transcript" aria-label="Deliberation transcript excerpt">
            {picked.map((e) => (
              <div className="t-line" key={e.i}>
                <div className="body">
                  <span className="spk">{e.speaker}:</span> {e.text}
                  <span className="chips">
                    {(e.shifts ?? []).map((s) => (
                      <span key={s.seat} className={`chip ${s.delta > 0 ? "g" : "ng"}`}>
                        {jury.jurors[s.seat - 1].name.split(" ")[0]} <Delta d={s.delta} />
                      </span>
                    ))}
                  </span>
                </div>
              </div>
            ))}
          </div>

          <div>
            <h3 className="panel-title">Where each juror started and finished</h3>
            <p className="panel-sub">Open circle: gut reaction. Filled: final vote.</p>
            <div className="dumbbell">
              {jury.jurors.map((j, i) => {
                const a = first[i];
                const b = last[i];
                return (
                  <div className="db-row" key={j.seat}>
                    <span className="nm">{j.name}</span>
                    <div className="db-track" aria-label={`${j.name}: from ${a} to ${b}`} role="img">
                      <span className="db-line" style={{ left: pos(Math.min(a, b)), width: `${Math.abs(b - a) / 2}%` }} />
                      <span className="db-dot start" style={{ left: pos(a) }} />
                      <span className="db-dot end" style={{ left: pos(b) }} />
                    </div>
                  </div>
                );
              })}
              <div className="db-axis">
                <span />
                <div>
                  <span>Not guilty</span>
                  <span>Guilty</span>
                </div>
              </div>
            </div>
            <p className="callout" style={{ fontSize: "1.05rem" }}>
              <b>Hung jury.</b> {Object.values(votes).filter((v) => v === "B").length} for involuntary manslaughter,{" "}
              {Object.values(votes).filter((v) => v === "C").length} for not guilty.
              {Object.values(votes).includes("A") ? "" : " Nobody held out for murder."}
            </p>
          </div>
        </div>
      </div>
    </section>
  );
}
