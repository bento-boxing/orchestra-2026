import { PLAYBOOK, type SidePlaybook } from "./playbookContent";

function Side({ s }: { s: SidePlaybook }) {
  return (
    <div className="playbook-side">
      <h3 className="panel-title">{s.side}</h3>
      <p className="playbook-goal">{s.goal}</p>

      <h4>Lead with</h4>
      <ul>
        {s.lead.map((i) => (
          <li key={i.label}>
            <b>{i.label}</b> {i.detail}
          </li>
        ))}
      </ul>

      {s.cut.length > 0 && (
        <>
          <h4>Cut or rework</h4>
          <ul>
            {s.cut.map((i) => (
              <li key={i.label}>
                <b>{i.label}</b> {i.detail}
              </li>
            ))}
          </ul>
        </>
      )}

      <h4>Close this gap</h4>
      <p>
        <b>{s.gap.label}</b> {s.gap.detail}
      </p>

      <h4>Words that moved a juror</h4>
      <blockquote>
        “{s.quote.text}”<cite>{s.quote.effect}</cite>
      </blockquote>

      <h4>Ask in jury selection</h4>
      <p>{s.voirDire}</p>
    </div>
  );
}

/** What each side should do: written once from the simulated juries' facts. */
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

        {p.experiment && (
          <div className="playbook-experiment">
            <h3 className="panel-title">{p.experiment.title}</h3>
            <p>{p.experiment.detail}</p>
          </div>
        )}

        <p className="source-note">{p.caveat}</p>
      </div>
    </section>
  );
}
