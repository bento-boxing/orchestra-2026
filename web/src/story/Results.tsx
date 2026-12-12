import { ARG } from "../caseFile";
import { fmt, type AppData } from "../data";
import { SampleTag } from "../ui";

/** On night: heavier verdicts are brighter. A hung jury is an empty outline. No hue. */
const OUTCOME_STYLE: Record<string, React.CSSProperties> = {
  A: { background: "var(--snow)", color: "var(--night)" },
  B: { background: "var(--frost)", color: "var(--night)" },
  C: { background: "var(--slate)", color: "var(--snow)" },
  hung: { background: "transparent", color: "var(--frost)", boxShadow: "inset 0 0 0 1px var(--slate)" },
};

export function Results({ data }: { data: AppData }) {
  const m = data.metrics;
  const max = Math.max(...m.argument_impact.flatMap((a) => [Math.abs(a.rural), Math.abs(a.town)]));
  const scale = (v: number) => (Math.abs(v) / max) * 50;
  const bar = (v: number, cls: string) => (
    <i
      className={cls}
      style={{
        left: v >= 0 ? "50%" : `${50 - scale(v)}%`,
        width: `${scale(v)}%`,
      }}
    />
  );

  return (
    <section id="results" className="chapter night">
      <div className="chapter-inner">
        <p className="kicker">Across every run</p>
        <h2 className="headline">{fmt.format(m.juries_simulated)} juries in an afternoon.</h2>
        <p style={{ marginTop: "1rem" }}>
          <SampleTag source={m.source}>Sample metrics: the layout the engine's batch results will fill</SampleTag>
        </p>

        <div className="big-numbers">
          <div>
            <b>{fmt.format(m.juries_simulated)}</b>
            <span>juries deliberated, {m.parallel_workers} at a time</span>
          </div>
          <div>
            <b>{fmt.format(m.juror_agents)}</b>
            <span>juror agents, each a resident of the county</span>
          </div>
          <div>
            <b>{fmt.format(m.deliberation_turns)}</b>
            <span>lines of deliberation recorded</span>
          </div>
          <div>
            <b>{fmt.format(m.arguments_scripted + m.arguments_surfaced_by_jurors)}</b>
            <span>
              distinct arguments: {m.arguments_scripted} from counsel, {m.arguments_surfaced_by_jurors} raised by jurors
            </span>
          </div>
        </div>

        <div className="metrics-grid">
          <div>
            <h3 className="panel-title">How the juries ended</h3>
            <div className="outcome-bar" role="img" aria-label={m.outcomes.map((o) => `${o.label} ${o.pct}%`).join(", ")}>
              {m.outcomes.map((o) => (
                <div key={o.id} style={{ flexGrow: o.pct, ...OUTCOME_STYLE[o.id] }}>
                  {o.pct >= 10 ? `${o.pct}%` : ""}
                </div>
              ))}
            </div>
            <div className="outcome-keys">
              {m.outcomes.map((o) => (
                <span key={o.id}>
                  <i className="swatch" style={OUTCOME_STYLE[o.id]} />
                  <b>{o.pct}%</b>
                  {o.label}
                </span>
              ))}
            </div>
            <div className="findings">
              {m.findings.map((f) => (
                <div key={f.title}>
                  <h3>{f.title}</h3>
                  <p>{f.body}</p>
                </div>
              ))}
            </div>
          </div>

          <div>
            <h3 className="panel-title">What each argument does, rural jurors against town jurors</h3>
            <p className="panel-sub">Average change in a juror's leaning right after hearing the argument.</p>
            <div className="legend night-legend">
              <span><i style={{ background: "var(--frost)" }} />Rural jurors (upper bar)</span>
              <span><i style={{ background: "var(--frost)", opacity: 0.5 }} />Town jurors (lower bar)</span>
            </div>
            <div className="impact">
              {m.argument_impact.map((a) => (
                <div className="impact-row" key={a.id}>
                  <span className="nm">
                    <b>{a.id}</b>
                    {ARG[a.id]?.title}
                  </span>
                  <div className="impact-track" role="img" aria-label={`${a.id}: rural ${a.rural}, town ${a.town}`}>
                    {bar(a.rural, "rural")}
                    {bar(a.town, "town")}
                  </div>
                </div>
              ))}
              <div className="impact-axis">
                <span />
                <div>
                  <span>Toward not guilty</span>
                  <span>Toward guilty</span>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
