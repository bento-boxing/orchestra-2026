import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ARG, ARGUMENTS } from "../caseFile";
import { VERDICT_LABEL, verdictOf, type AppData, type RunEvent, type Verdict } from "../data";
import { present, type Shift } from "../engine";
import { Delta, LeanTrack, SampleTag } from "../ui";
import { LiveJury } from "./LiveJury";

type Line = RunEvent & { you?: boolean; note?: string; reasons?: Shift[] };

const STEP_MS = 1700;

type Mode = "replay" | "live";

/** Studio: the recorded replay (default) or a jury the engine is running right now. */
export function Studio({ data }: { data: AppData }) {
  const [mode, setMode] = useState<Mode>(() => (window.location.hash.includes("live") ? "live" : "replay"));
  const toggle = <ModeToggle mode={mode} setMode={setMode} />;
  if (mode === "replay") return <Replay data={data} toggle={toggle} />;
  return (
    <div className="studio">
      <header className="studio-head">
        <div>
          <p className="kicker" style={{ marginBottom: "0.25rem" }}>
            State of Iowa v. Dale Hendricks
          </p>
          <h1>Watch a live jury</h1>
          <p>A jury the engine is running right now. Jurors move as their readings come in.</p>
        </div>
        {toggle}
      </header>
      <LiveJury />
    </div>
  );
}

function ModeToggle({ mode, setMode }: { mode: Mode; setMode: (m: Mode) => void }) {
  return (
    <div className="mode-toggle" role="group" aria-label="Studio mode">
      <button className={`btn ${mode === "replay" ? "primary" : ""}`} aria-pressed={mode === "replay"} onClick={() => setMode("replay")}>
        Replay
      </button>
      <button className={`btn ${mode === "live" ? "primary" : ""}`} aria-pressed={mode === "live"} onClick={() => setMode("live")}>
        Live
      </button>
    </div>
  );
}

function Replay({ data, toggle }: { data: AppData; toggle: ReactNode }) {
  const { run, jury, metrics } = data;
  const last = run.events.length - 1;

  const [step, setStep] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [branch, setBranch] = useState<Line[] | null>(null);
  const [seat, setSeat] = useState<number | null>(null);
  const [argId, setArgId] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);

  // Replay clock
  useEffect(() => {
    if (!playing || branch) return;
    if (step >= last) {
      setPlaying(false);
      return;
    }
    const t = setTimeout(() => setStep((s) => s + 1), STEP_MS);
    return () => clearTimeout(t);
  }, [playing, step, last, branch]);

  const lines: Line[] = useMemo(() => [...run.events.slice(0, step + 1), ...(branch ?? [])], [run.events, step, branch]);
  const current = lines[lines.length - 1];
  const previous = lines.length > 1 ? lines[lines.length - 2] : current;
  const leanings = current.leanings;

  useEffect(() => {
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lines.length]);

  const tally = useMemo(() => {
    const t: Record<Verdict, number> = { A: 0, B: 0, C: 0 };
    leanings.forEach((l, i) => {
      if (i + 1 !== seat || !branch) t[verdictOf(l)] += 1;
    });
    return t;
  }, [leanings, seat, branch]);

  const usedArgs = lines.flatMap((l) => (l.argument ? [l.argument] : l.cites ?? [])).filter((c) => ARG[c]);

  async function say() {
    if (!seat || (!text.trim() && !argId)) return;
    setBusy(true);
    setError(null);
    setPlaying(false);
    const juror = jury.jurors[seat - 1];
    const spoken = text.trim() || ARG[argId!].line;
    try {
      const res = await present(
        { text: spoken, argumentId: argId ?? undefined, leanings, jurors: jury.jurors, takenSeat: seat, alreadyUsed: usedArgs },
        metrics,
      );
      const line: Line = {
        i: lines.length,
        kind: "turn",
        seat,
        speaker: `${juror.name} (you)`,
        text: spoken,
        cites: res.argumentId ? [res.argumentId] : [],
        leanings: res.leanings,
        shifts: res.shifts.map(({ seat, delta }) => ({ seat, delta })),
        reasons: res.shifts,
        you: true,
        note: res.argumentId
          ? undefined
          : "Nobody connected that to the evidence. Try naming a fact from the case, or pick an argument.",
      };
      setBranch((b) => [...(b ?? []), line]);
      setText("");
      setArgId(null);
    } catch (e) {
      setError(`The engine didn't answer: ${(e as Error).message}. Your argument wasn't sent; try again.`);
    } finally {
      setBusy(false);
    }
  }

  const lastYou = branch?.[branch.length - 1];
  const movers = (lastYou?.reasons ?? []).slice().sort((a, b) => Math.abs(b.delta) - Math.abs(a.delta)).slice(0, 4);

  return (
    <div className="studio">
      <header className="studio-head">
        <div>
          <p className="kicker" style={{ marginBottom: "0.25rem" }}>
            State of Iowa v. Dale Hendricks
          </p>
          <h1>Jury room replay</h1>
          <p>
            Run {run.run_id}, jury {jury.typical_jury_index + 1} of {jury.juries_drawn.toLocaleString("en-US")}.{" "}
            <SampleTag source={run.source}>Sample transcript</SampleTag>
          </p>
        </div>
        <p style={{ maxWidth: "32rem" }}>
          Play the deliberation, pause anywhere, then pick a seat on the right to speak as that juror. Your words go to
          the other eleven.
        </p>
        {toggle}
      </header>

      <div className="studio-body">
        <section aria-label="Replay">
          <div className="controls">
            <button className="btn primary" onClick={() => setPlaying((p) => !p)} disabled={!!branch || step >= last}>
              {playing ? "Pause" : step === 0 ? "Play" : "Resume"}
            </button>
            <button className="btn" onClick={() => setStep((s) => Math.max(0, s - 1))} disabled={!!branch || step === 0}>
              Back
            </button>
            <button className="btn" onClick={() => setStep((s) => Math.min(last, s + 1))} disabled={!!branch || step >= last}>
              Next
            </button>
            <input
              className="scrub"
              type="range"
              min={0}
              max={last}
              value={step}
              disabled={!!branch}
              onChange={(e) => {
                setPlaying(false);
                setStep(Number(e.target.value));
              }}
              aria-label="Position in the deliberation"
            />
            <span className="step-count">
              {step + 1} / {last + 1}
            </span>
          </div>
          {branch && (
            <div className="controls">
              <span className="note">
                You joined at line {step + 1}. The rest of the original run is set aside while you talk.
              </span>
              <button className="btn" onClick={() => setBranch(null)}>
                Back to the original run
              </button>
            </div>
          )}

          <div className="transcript" ref={scroller} aria-live="polite">
            {lines.map((e, idx) => (
              <TranscriptLine key={`${e.i}-${idx}`} e={e} active={idx === lines.length - 1} names={jury.jurors.map((j) => j.name)} />
            ))}
          </div>
        </section>

        <aside className="side">
          <div className="box">
            <h2>The jury right now</h2>
            <p className="hint">{seat ? "Your seat is marked. Click another juror to switch." : "Click a juror to take their seat."}</p>
            <div className="tally" role="img" aria-label={`${tally.A} murder, ${tally.B} manslaughter, ${tally.C} not guilty`}>
              <div style={{ flexGrow: tally.C, background: TALLY_COLOR.C }} />
              <div style={{ flexGrow: tally.B, background: TALLY_COLOR.B }} />
              <div style={{ flexGrow: tally.A, background: TALLY_COLOR.A }} />
            </div>
            <div className="tally-keys">
              {(["C", "B", "A"] as Verdict[]).map((v) => (
                <span key={v}>
                  <i style={{ background: TALLY_COLOR[v] }} />
                  <b>{tally[v]}</b> {VERDICT_LABEL[v].toLowerCase()}
                </span>
              ))}
            </div>
            <div className="seats">
              {jury.jurors.map((j) => {
                const l = leanings[j.seat - 1];
                const d = l - previous.leanings[j.seat - 1];
                const cls = [current.seat === j.seat ? "speaking" : "", seat === j.seat ? "taken" : ""].join(" ");
                return (
                  <button
                    key={j.seat}
                    className={`seat-row ${cls}`}
                    onClick={() => {
                      setSeat(j.seat);
                      setPlaying(false);
                    }}
                    aria-pressed={seat === j.seat}
                    aria-label={`Seat ${j.seat}, ${j.name}, leaning ${l}`}
                  >
                    <span className="no">{j.seat}</span>
                    <span className="nm" title={`${j.age}, ${j.community === "rural" ? "lives in the country" : "lives in Storm Lake"}, ${j.occupation.toLowerCase()}`}>
                      {j.name}, {j.age}
                    </span>
                    <LeanTrack value={l} />
                    <span className="val">
                      <Delta d={d} /> {l}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="box">
            <h2>{seat ? `Speak as ${jury.jurors[seat - 1].name}` : "Join the deliberation"}</h2>
            <p className="hint">Pick an argument from the case file, or write your own.</p>
            <div className="arg-picker">
              {ARGUMENTS.map((a) => (
                <button
                  key={a.id}
                  className={`arg-btn ${a.side}`}
                  aria-pressed={argId === a.id}
                  onClick={() => {
                    setArgId(argId === a.id ? null : a.id);
                    setText(argId === a.id ? "" : a.line);
                  }}
                >
                  <b>{a.id}</b>
                  <span>
                    {a.title}
                    <small>{usedArgs.includes(a.id) ? "Already heard in this room" : a.side === "prosecution" ? "Prosecution" : "Defense"}</small>
                  </span>
                </button>
              ))}
            </div>
            <label className="sr-only" htmlFor="say">Your argument</label>
            <textarea
              id="say"
              className="say"
              placeholder="Say it the way a juror would, in your own words."
              value={text}
              onChange={(e) => {
                setText(e.target.value);
                if (argId && e.target.value !== ARG[argId].line) setArgId(null);
              }}
            />
            <div className="say-row">
              <span className="note">
                {import.meta.env.VITE_ENGINE_URL ? "Live engine" : "Offline preview model. Connect the engine for live juror replies."}
              </span>
              <button className="btn porch" onClick={say} disabled={!seat || busy || (!text.trim() && !argId)}>
                {busy ? "The room is listening..." : "Say it to the room"}
              </button>
            </div>
            {!seat && <p className="note" style={{ marginTop: "0.5rem" }}>Take a seat in the jury list first.</p>}
            {error && <p className="result-line" role="alert">{error}</p>}
            {lastYou && !lastYou.note && (
              <div>
                <p className="result-line">
                  Heard as <b>{lastYou.cites?.[0]}</b>, {ARG[lastYou.cites?.[0] ?? ""]?.title.toLowerCase()}.{" "}
                  {lastYou.shifts?.length ?? 0} jurors moved.
                </p>
                <div className="reasons">
                  {movers.map((m) => (
                    <span key={m.seat}>
                      {jury.jurors[m.seat - 1].name} <Delta d={m.delta} />: {m.reasons.join(", ")}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}

/** Verdicts are an ordinal scale, not sides: darker means a heavier verdict. No hue. */
const TALLY_COLOR: Record<Verdict, string> = { A: "var(--night)", B: "var(--slate)", C: "var(--frost)" };

function TranscriptLine({ e, active, names }: { e: Line; active: boolean; names: string[] }) {
  const cls = ["t-line", e.kind === "phase" ? "phase" : e.kind === "argument" ? "arg" : "", e.you ? "you" : "", active ? "active" : ""].join(" ");
  const chips = (e.shifts ?? []).map((s) => (
    <span key={s.seat} className="chip">
      {names[s.seat - 1].split(" ")[0]} <Delta d={s.delta} />
    </span>
  ));
  if (e.kind === "phase") {
    return (
      <div className={cls}>
        <div className="body">{e.label}</div>
      </div>
    );
  }
  if (e.kind === "argument") {
    return (
      <div className={cls}>
        <div className="body">
          {e.side === "prosecution" ? "Prosecution" : "Defense"} argues {e.argument}, {e.title}.
          <span className="chips">{chips}</span>
        </div>
      </div>
    );
  }
  return (
    <>
      <div className={cls}>
        <div className="body">
          <span className="spk">{e.speaker}:</span> {e.text}
          <span className="chips">{chips}</span>
        </div>
      </div>
      {e.note && (
        <div className="t-line arg">
          <div className="body">{e.note}</div>
        </div>
      )}
    </>
  );
}
