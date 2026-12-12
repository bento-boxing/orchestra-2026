import { fmt, type AppData } from "../data";
import { SampleTag } from "../ui";

const COLS = 50;
const CELL = 8;
const SQUARE = 5;

/** One small square per jury, drawn to scale. */
function JuryField({ count, label }: { count: number; label: string }) {
  const rows = Math.ceil(count / COLS);
  const width = Math.min(count, COLS) * CELL - (CELL - SQUARE);
  const height = rows * CELL - (CELL - SQUARE);
  return (
    <svg
      className="jury-field"
      viewBox={`0 0 ${width} ${height}`}
      style={{ width: `${(width / (COLS * CELL - (CELL - SQUARE))) * 100}%` }}
      role="img"
      aria-label={label}
    >
      {Array.from({ length: count }, (_, i) => (
        <rect key={i} x={(i % COLS) * CELL} y={Math.floor(i / COLS) * CELL} width={SQUARE} height={SQUARE} />
      ))}
    </svg>
  );
}

export function Hero({ data }: { data: AppData }) {
  const m = data.metrics;
  const juries = m.juries_simulated;
  return (
    <section id="idea" className="chapter snow hero">
      <div className="chapter-inner">
        <h1 className="hero-title">Give your case a trial run.</h1>
        <p className="hero-lede">
          Test your argument on {fmt.format(juries)} juries, seated from the county's real jury pool, before the one that counts.
          See who it moves.
        </p>

        <div className="scale">
          <div className="scale-row">
            <h2>A mock trial today</h2>
            <JuryField count={3} label="Three squares: one to three juries" />
            <p>
              <b>1–3 juries</b>
              <span>Weeks to recruit and run</span>
              <span>$5k–$300k per study</span>
            </p>
          </div>
          <div className="scale-row ours">
            <h2>Trial Run</h2>
            <JuryField count={Math.min(juries, 1000)} label={`${fmt.format(juries)} squares: one per jury`} />
            <p>
              <b>{fmt.format(juries)} juries</b>
              <span>{fmt.format(m.wall_clock_minutes)} minutes to run them all</span>
              <span>${m.cost_usd_total.toFixed(2)} in AI costs</span>
            </p>
          </div>
        </div>
        <p className="source-note">
          <SampleTag source={m.source}>Sample figures</SampleTag> Each square is one jury of twelve. Mock trial costs:{" "}
          <a href="https://thedailyrecord.com/2004/11/30/dress-rehearsal/">The Daily Record</a>,{" "}
          <a href="https://imslegal.com/articles/what-does-a-mock-trial-cost">IMS Legal Strategies</a>.
        </p>
      </div>
    </section>
  );
}
