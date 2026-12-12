import { fmt, type AppData } from "../data";
import { SampleTag, Shot, Snowfall } from "../ui";

export function Hero({ data }: { data: AppData }) {
  const m = data.metrics;
  return (
    <section id="idea" className="chapter night hero">
      <Snowfall />
      <div className="chapter-inner">
        <h1 className="headline xl">Give your case a trial run on a thousand juries before the one that counts.</h1>
        <p className="lede">Juries seated from the county's real jury pool. See who your argument moves.</p>

        <div className="compare">
          <div>
            <h3>A mock trial today</h3>
            <Shot ratio="5 / 2" src="/gen/hero-mock.jpg" alt="A rented conference room with twelve paid mock jurors" />
            <dl>
              <dt>1–3</dt>
              <dd>juries</dd>
              <dt>Weeks</dt>
              <dd>to recruit and run</dd>
              <dt>$5k–$300k</dt>
              <dd>per study</dd>
            </dl>
          </div>
          <div className="ours">
            <h3>Trial Run</h3>
            <Shot ratio="5 / 2" src="/gen/hero-thousand.jpg" alt="A thousand jury tables in a dark hall" />
            <dl>
              <dt>{fmt.format(m.juries_simulated)}</dt>
              <dd>juries</dd>
              <dt>An afternoon</dt>
              <dd>to run them all</dd>
              <dt>A fraction</dt>
              <dd>of the cost</dd>
            </dl>
            <p style={{ marginTop: "1rem" }}>
              <SampleTag source={m.source}>Sample figures</SampleTag>
            </p>
          </div>
        </div>
        <p className="source-note">
          Mock trial costs: <a href="https://thedailyrecord.com/2004/11/30/dress-rehearsal/">The Daily Record</a>,{" "}
          <a href="https://imslegal.com/articles/what-does-a-mock-trial-cost">IMS Legal Strategies</a>.
        </p>
      </div>
    </section>
  );
}
