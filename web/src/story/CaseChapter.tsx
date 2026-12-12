import { THE_QUESTION, TIMELINE, VERDICT_OPTIONS } from "../caseFile";
import { Shot } from "../ui";

/** The beats worth showing in the pitch; the full night is in the case file. */
const BEATS = ["1:52", "2:11:04", "2:11:47", "2:31"];

const PEOPLE = [
  { name: "Dale Hendricks, 68", role: "Defendant", line: "Widowed farmer, alone a mile from anyone.", portrait: "/gen/person-dale.jpg" },
  { name: "Mateo Reyes, 23", role: "Deceased", line: "Born in Storm Lake. Unarmed, sober.", portrait: "/gen/person-mateo.jpg" },
];

export function CaseChapter() {
  return (
    <section id="case" className="chapter night">
      <div className="chapter-inner">
        <p className="kicker">State of Iowa v. Dale Hendricks. A fictional case in a real place.</p>
        <h2 className="headline">The Night Knock</h2>

        <Shot
          className="visual-wide"
          ratio="21 / 9"
          src="/gen/case-farmhouse.jpg"
          alt="The Hendricks farmhouse at 2 a.m. in a blizzard, one window lit"
        />

        <div className="case-grid">
          <ol className="timeline" aria-label="The night of 17 January 2026">
            {TIMELINE.filter((e) => BEATS.includes(e.time)).map((e) => (
              <li key={e.time} className={e.time === "2:11:47" ? "shot" : ""}>
                <time>{e.time}</time>
                <span>{e.text}</span>
              </li>
            ))}
          </ol>
          <div className="people">
            {PEOPLE.map((p) => (
              <div className="person" key={p.name}>
                <Shot ratio="1 / 1" src={p.portrait} alt={`Portrait of ${p.name}`} />
                <div>
                  <small>{p.role}</small>
                  <h3>{p.name}</h3>
                  <p>{p.line}</p>
                </div>
              </div>
            ))}
          </div>
        </div>

        <p className="question">{THE_QUESTION}</p>
        <div className="verdicts">
          {VERDICT_OPTIONS.map((v) => (
            <span key={v.id}>{v.label}</span>
          ))}
        </div>
      </div>
    </section>
  );
}
