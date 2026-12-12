import { useEffect, useRef, useState } from "react";
import { VERDICT_LABEL, type AppData, type RunEvent, type Verdict } from "../data";
import { Delta, SampleTag, pos } from "../ui";

const HIGHLIGHTS = 4;
const moveOf = (e: RunEvent) => (e.shifts ?? []).reduce((t, s) => t + Math.abs(s.delta), 0);

/**
 * The transcript lines worth showing in the pitch: the moments where people move, or refuse to. The juror who
 * moved most (their biggest line), the one who moved least (their last line), then the turns with the biggest
 * moves, shown in the order they were said.
 */
function pickHighlights(turns: RunEvent[], mover: number, stayer: number): RunEvent[] {
  const byMove = turns.slice().sort((a, b) => moveOf(b) - moveOf(a) || a.i - b.i);
  const chosen = new Set<RunEvent>();
  const moverLine = byMove.find((e) => e.seat === mover);
  const stayerLine = turns.filter((e) => e.seat === stayer).pop();
  if (moverLine) chosen.add(moverLine);
  if (stayerLine) chosen.add(stayerLine);
  for (const e of byMove) {
    if (chosen.size >= HIGHLIGHTS) break;
    chosen.add(e);
  }
  return [...chosen].sort((a, b) => a.i - b.i);
}

export function Deliberation({ data }: { data: AppData }) {
  const { run, jury } = data;
  const turns = run.events.filter((e) => e.kind === "turn");

  const first = run.events[0].leanings;
  const last = run.events[run.events.length - 1].leanings;
  const votes = run.events[run.events.length - 1].votes ?? {};
  const travel = jury.jurors.map((j, i) => ({ seat: j.seat, d: Math.abs(last[i] - first[i]) }));
  const mover = travel.reduce((a, b) => (b.d > a.d ? b : a)).seat;
  const stayer = travel.reduce((a, b) => (b.d < a.d ? b : a)).seat;
  const firstName = (seat: number) => jury.jurors[seat - 1].name.split(" ")[0];
  const picked = pickHighlights(turns, mover, stayer);
  const tally = (["A", "B", "C"] as Verdict[])
    .map((v) => ({ v, n: Object.values(votes).filter((x) => x === v).length }))
    .filter((t) => t.n > 0);
  const hung = new Set(Object.values(votes)).size > 1;

  // The replay: step 0 is everyone's gut reaction, steps 1-4 the picked lines, the last step the vote.
  const FINAL = picked.length + 1;
  const { step, ref, done, replay, skip } = useReplay(FINAL);
  const now = step === 0 ? first : step === FINAL ? last : picked[step - 1].leanings;
  const moved = new Set(step > 0 && step < FINAL ? (picked[step - 1].shifts ?? []).map((s) => s.seat) : []);

  return (
    <section id="deliberation" className="chapter snow">
      <div className="chapter-inner">
        <p className="kicker">Inside one deliberation</p>
        <h2 className="headline">
          {firstName(mover)} moved. {firstName(stayer)} didn't.
        </h2>
        <p style={{ marginTop: "1rem" }}>
          <SampleTag source={run.source}>Sample transcript</SampleTag>
        </p>

        <div className={`delib-grid replay ${step === FINAL ? "final" : ""}`}>
          <div className="transcript" aria-label="Deliberation transcript excerpt">
            {picked.map((e, k) => (
              <div className={`t-line ${k < step ? "shown" : ""} ${k === step - 1 ? "active" : ""}`} key={e.i}>
                <div className="body">
                  <span className="spk">{e.speaker}:</span> {e.text}
                  <span className="chips">
                    {(e.shifts ?? []).map((s) => (
                      <span key={s.seat} className="chip">
                        {jury.jurors[s.seat - 1].name.split(" ")[0]} <Delta d={s.delta} />
                      </span>
                    ))}
                  </span>
                </div>
              </div>
            ))}
          </div>

          <div ref={ref}>
            <h3 className="panel-title">{step === 0 ? "Gut reactions" : step === FINAL ? "Start to finish" : "Who moved"}</h3>
            <p className="panel-sub">Dashed: gut reaction. Filled: leans guilty. Open: leans not guilty.</p>
            <div className="dumbbell">
              {jury.jurors.map((j, i) => {
                const a = first[i];
                const b = now[i];
                return (
                  <div className={`db-row ${moved.has(j.seat) ? "moved" : ""}`} key={j.seat}>
                    <span className="nm">{j.name}</span>
                    <div className="db-track" aria-label={`${j.name}: from ${a} to ${b}`} role="img">
                      <span className="db-line" style={{ left: pos(Math.min(a, b)), width: `${Math.abs(b - a) / 2}%` }} />
                      <span className="db-dot start" style={{ left: pos(a) }} />
                      <span className={`db-dot end ${b > 0 ? "g" : "ng"}`} style={{ left: pos(b) }} />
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
            <p className={`callout replay-verdict ${step === FINAL ? "shown" : ""}`}>
              <b>{run.outcome.verdict}.</b>{" "}
              {tally.map((t) => `${t.n} for ${VERDICT_LABEL[t.v].toLowerCase()}`).join(", ")}.
              {hung && !tally.some((t) => t.v === "A") ? " Nobody held out for murder." : ""}
            </p>
            <button type="button" className="replay-ctl" onClick={done ? replay : skip}>
              {done ? "Replay the deliberation" : "Skip to the vote"}
            </button>
          </div>
        </div>
      </div>
    </section>
  );
}

/** Steps through 0..last once the block is half in view, one step every 2.8 s. Reduced motion starts at the end. */
function useReplay(last: number) {
  const reduce = typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const [step, setStep] = useState(reduce ? last : 0);
  const [running, setRunning] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (reduce || !ref.current) return;
    const io = new IntersectionObserver(
      ([e]) => {
        if (e.isIntersecting) {
          setRunning(true);
          io.disconnect();
        }
      },
      { threshold: 0.45 },
    );
    io.observe(ref.current);
    return () => io.disconnect();
  }, [reduce]);

  useEffect(() => {
    if (!running) return;
    if (step >= last) {
      setRunning(false);
      return;
    }
    const t = window.setTimeout(() => setStep((s) => s + 1), step === 0 ? 1200 : 2800);
    return () => window.clearTimeout(t);
  }, [running, step, last]);

  return {
    step,
    ref,
    done: step >= last,
    replay: () => {
      setStep(0);
      setRunning(true);
    },
    skip: () => {
      setRunning(false);
      setStep(last);
    },
  };
}
