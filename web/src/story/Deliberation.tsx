import { useEffect, useRef, useState } from "react";
import type { AppData, RunEvent } from "../data";
import { Delta, SampleTag, pos } from "../ui";

/** The transcript lines worth showing in the pitch: the moments where people move, or refuse to. */
const HIGHLIGHT_SEATS_ORDER: [number, string][] = [
  [6, "find a house"],
  [2, "grandson"],
  [4, "window first"],
  [4, "can't get there"],
];

export function Deliberation({ data }: { data: AppData }) {
  const { run, jury } = data;
  const turns = run.events.filter((e) => e.kind === "turn");
  const picked = HIGHLIGHT_SEATS_ORDER.map(([seat, phrase]) =>
    turns.find((e) => e.seat === seat && e.text?.toLowerCase().includes(phrase)),
  ).filter((e): e is RunEvent => Boolean(e));

  const first = run.events[0].leanings;
  const last = run.events[run.events.length - 1].leanings;
  const votes = run.events[run.events.length - 1].votes ?? {};

  // The replay: step 0 is everyone's gut reaction, steps 1-4 the picked lines, the last step the vote.
  const FINAL = picked.length + 1;
  const { step, ref, done, replay, skip } = useReplay(FINAL);
  const now = step === 0 ? first : step === FINAL ? last : picked[step - 1].leanings;
  const moved = new Set(step > 0 && step < FINAL ? (picked[step - 1].shifts ?? []).map((s) => s.seat) : []);

  return (
    <section id="deliberation" className="chapter snow">
      <div className="chapter-inner">
        <p className="kicker">Inside one deliberation</p>
        <h2 className="headline">Brenda moved. Wayne didn't.</h2>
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
              <b>Hung jury.</b> {Object.values(votes).filter((v) => v === "B").length} for involuntary manslaughter,{" "}
              {Object.values(votes).filter((v) => v === "C").length} for not guilty.
              {Object.values(votes).includes("A") ? "" : " Nobody held out for murder."}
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
