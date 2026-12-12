import { PLAYBOOK, type SidePlaybook } from "./playbookContent";

function Side({ s }: { s: SidePlaybook }) {
  return (
    <div className="playbook-side">
      <h3 className="panel-title">{s.side}</h3>
      <p className="playbook-goal">{s.aim}</p>
      <ul>
        {s.points.slice(0, 5).map((p) => (
          <li key={p}>{p}</li>
        ))}
      </ul>
    </div>
  );
}

/** What each side should do: at most five points a side, from the simulated juries' facts. */
export function Playbook() {
  const p = PLAYBOOK;
  return (
    <section id="playbook" className="chapter night">
      <div className="chapter-inner">
        <p className="kicker">What each side should do</p>
        <h2 className="headline">{p.headline}</h2>
        <p className="lede">{p.lede}</p>
        <div className="playbook-grid">
          {p.sides.map((s) => (
            <Side key={s.side} s={s} />
          ))}
        </div>
        <p className="source-note">{p.caveat}</p>
      </div>
    </section>
  );
}
