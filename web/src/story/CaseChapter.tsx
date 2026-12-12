import { PEOPLE, THE_QUESTION, TIMELINE, VERDICT_OPTIONS } from "../caseFile";

export function CaseChapter() {
  return (
    <section id="case" className="chapter night">
      <div className="chapter-inner">
        <p className="kicker">State of Iowa v. Dale Hendricks. A fictional case in a real place.</p>
        <h2 className="headline">The Night Knock</h2>
        <p className="lede">
          January, a blizzard, 4°F. A 23-year-old who grew up in Storm Lake slides his car into a ditch on a gravel road
          and walks to the only house with a light on. The 68-year-old widower inside fires a shotgun through the door.
        </p>

        <div className="case-grid">
          <ol className="timeline" aria-label="The night of 17 January 2026">
            {TIMELINE.map((e) => (
              <li key={e.time} className={e.time === "2:11:47" ? "shot" : ""}>
                <time>{e.time}</time>
                <span>{e.text}</span>
              </li>
            ))}
          </ol>
          <div className="people">
            {PEOPLE.map((p) => (
              <div className="person" key={p.name}>
                <small>{p.role}</small>
                <h3>{p.name}</h3>
                <ul>
                  {p.lines.map((l) => (
                    <li key={l}>{l}</li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </div>

        <p className="question">{THE_QUESTION}</p>
        <div className="verdicts">
          {VERDICT_OPTIONS.map((v) => (
            <span key={v.id}>
              <b>{v.label}.</b>
              {v.body}
            </span>
          ))}
        </div>
      </div>
    </section>
  );
}
