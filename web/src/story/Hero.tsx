import { fmt, type AppData } from "../data";
import { SampleTag, Snowfall } from "../ui";

export function Hero({ data }: { data: AppData }) {
  const m = data.metrics;
  return (
    <section id="idea" className="chapter night hero">
      <Snowfall />
      <div className="chapter-inner">
        <h1 className="headline xl">Give your case a trial run on a thousand juries before the one that counts.</h1>
        <p className="lede">
          Trial lawyers rehearse with mock juries: a rented room, a dozen paid strangers, weeks of recruiting. We
          rebuild the real jury pool of a county from public data, seat juries from it, and let them deliberate. You
          see which arguments move which people, before the trial does.
        </p>

        <div className="compare">
          <div>
            <h3>A mock trial today</h3>
            <dl>
              <dt>$5k–$300k</dt>
              <dd>per study, depending on length and panel size</dd>
              <dt>~$250</dt>
              <dd>per mock juror, per day</dd>
              <dt>Weeks</dt>
              <dd>to recruit, run and debrief</dd>
              <dt>1–3</dt>
              <dd>juries, from whoever answers the ad</dd>
            </dl>
          </div>
          <div className="ours">
            <h3>Trial Run, one batch</h3>
            <dl>
              <dt>{fmt.format(m.juries_simulated)}</dt>
              <dd>juries, seated from the venue's real jury pool</dd>
              <dt>{m.wall_clock_minutes} min</dt>
              <dd>for all of them to deliberate, {m.parallel_workers} at a time</dd>
              <dt>~${fmt.format(m.cost_usd_total)}</dt>
              <dd>for the whole batch</dd>
              <dt>Overnight</dt>
              <dd>to re-run with a new argument, order or fact</dd>
            </dl>
            <p style={{ marginTop: "1rem" }}>
              <SampleTag source={m.source}>Sample figures until the engine's first full batch</SampleTag>
            </p>
          </div>
        </div>
        <p className="source-note">
          Mock trial costs: <a href="https://thedailyrecord.com/2004/11/30/dress-rehearsal/">The Daily Record</a>,{" "}
          <a href="https://imslegal.com/articles/what-does-a-mock-trial-cost">IMS Legal Strategies</a>. Industry figures,
          mostly older; current prices are likely higher.
        </p>
      </div>
    </section>
  );
}
