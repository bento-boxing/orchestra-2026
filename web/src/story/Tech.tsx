import { fmt, type AppData } from "../data";

const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 2 });

/** "claude-haiku-5-5" -> "Claude Haiku 5.5" */
function modelName(id = ""): string {
  const m = id.match(/^claude-([a-z]+)-(\d+)-(\d+)/);
  return m ? `Claude ${m[1][0].toUpperCase()}${m[1].slice(1)} ${m[2]}.${m[3]}` : id;
}

/** The hackathon slide: the four stages the story ran through, each with its own numbers. */
export function Tech({ data }: { data: AppData }) {
  const b = data.town.build;
  const m = data.metrics;
  const perJury = m.cost_usd_total / m.juries_simulated;

  const steps = [
    {
      title: "Public data",
      big: `${b.sources} sources`,
      body: `Census tables and ${fmt.format(b.templates)} microdata records, ${fmt.format(b.gss_respondents)} General Social Survey answers, and the 2024 county vote.`,
    },
    {
      title: "A synthetic jury pool",
      big: `${fmt.format(b.residents)} residents`,
      body: "Weighted to match the county's jury-eligible adults, each with 13 attitudes, from guns to the police.",
    },
    {
      title: "AI jurors",
      big: modelName(m.model),
      body: `One agent per juror, with structured output and prompt caching. The model reports; code applies Iowa's rules and counts the votes. About ${usd.format(perJury)} a jury.`,
    },
    {
      title: "A results graph",
      big: m.graph ? `${fmt.format(m.graph.nodes)} nodes` : "Knowledge graph",
      body: m.graph
        ? `${fmt.format(m.graph.relationships)} relationships in TuringDB's import format. Rankings come with ranges, resampled jury by jury.`
        : "Every leaning, argument and change of mind, linked.",
    },
  ];

  return (
    <section id="tech" className="chapter night">
      <div className="chapter-inner">
        <p className="kicker">How it's built</p>
        <h2 className="headline">From the census to a verdict, in four steps.</h2>
        <ol className="tech-steps">
          {steps.map((s, i) => (
            <li key={s.title}>
              <span className="tech-n">{i + 1}</span>
              <h3>{s.title}</h3>
              <b>{s.big}</b>
              <p>{s.body}</p>
            </li>
          ))}
        </ol>
        <p className="source-note">
          Built with Claude Code. Python, pandas and pydantic for the data and the engine; React and Vite for this site;
          the film in HyperFrames; design in Paper.
        </p>
      </div>
    </section>
  );
}
