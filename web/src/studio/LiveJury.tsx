import { useEffect, useRef, useState } from "react";
import { VERDICT_LABEL, type Verdict } from "../data";
import { Delta, LeanTrack } from "../ui";
import { emptyLive, foldEvents, liveTally, parseLines, type LiveLine, type LiveState } from "./liveEvents";

const POLL_MS = 1000;
const LIVE_URL = `${import.meta.env.BASE_URL}live/events.jsonl`;
const COMMAND = "bash scripts/live_jury.sh --seed 1";

/** Same ordinal greys as the replay tally: darker means a heavier verdict. */
const TALLY_COLOR: Record<Verdict, string> = { A: "var(--night)", B: "var(--slate)", C: "var(--frost)" };

const label = (v: string) => (v in VERDICT_LABEL ? VERDICT_LABEL[v as Verdict] : v === "hung" ? "Hung jury" : v);

type Status = "waiting" | "live" | "error";

/** Polls the engine's --live-jsonl file and shows the jury it describes as it runs. */
export function LiveJury() {
  const [state, setState] = useState<LiveState>(emptyLive);
  const [status, setStatus] = useState<Status>("waiting");
  const lastText = useRef<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const res = await fetch(LIVE_URL, { cache: "no-store" });
        const text = res.ok ? await res.text() : "";
        const events = res.ok && !(res.headers.get("content-type") ?? "").includes("html") ? parseLines(text) : null;
        if (!alive) return;
        if (!events || events.length === 0) {
          lastText.current = null;
          setStatus("waiting");
          setState(emptyLive());
        } else if (text !== lastText.current) {
          // Refold the whole file: a cleared file (new run) or a new jury_drawn resets on its own.
          lastText.current = text;
          const s = foldEvents(events);
          setState(s);
          setStatus(s.seats.length ? "live" : "waiting");
        }
      } catch {
        if (alive) setStatus("error");
      }
      if (alive) timer = setTimeout(poll, POLL_MS);
    }
    poll();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, []);

  useEffect(() => {
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [state.lines.length]);

  if (status !== "live") {
    return (
      <div className="studio-body live-waiting">
        <div className="box">
          <h2>Waiting for a live jury…</h2>
          <p className="hint">
            {status === "error" ? "Couldn't reach the dev server. " : ""}From the repo root, run:
          </p>
          <pre className="live-cmd">{COMMAND}</pre>
          <p className="hint">
            Add <code>--backend fake</code> for a free dry run. The view picks the jury up within a second.
          </p>
        </div>
      </div>
    );
  }

  const tally = liveTally(state);
  const last = state.lastStatement;
  const lastSeatInfo = last ? state.seats.find((x) => x.seat === last.seat) : undefined;

  return (
    <div className="studio-body">
      <section aria-label="Live deliberation">
        <div className="controls">
          <span className={`live-dot ${state.stopped ? "done" : ""}`} aria-hidden="true" />
          <b>{state.phase}</b>
          <span className="note">
            {state.runId} · {state.events} events
          </span>
        </div>

        {state.judge && !state.stopped && (
          <div className="live-banner" role="status">
            The judge has instructed the jury after round {state.judge.afterRound}: keep deliberating and try to reach a
            unanimous verdict.
          </div>
        )}
        {state.stopped && (
          <div className="live-banner verdict" role="status">
            Final verdict: <b>{label(state.stopped.finalVerdict)}</b> after {state.stopped.roundsUsed} rounds (
            {state.stopped.stopReason.replace(/_/g, " ")}).
          </div>
        )}

        {last && (
          <blockquote className="live-bubble" aria-live="polite">
            <p>{last.text}</p>
            <cite>
              Seat {last.seat}
              {lastSeatInfo ? `, ${lastSeatInfo.description}` : ""} · round {last.round} · now {label(last.verdict).toLowerCase()}
            </cite>
          </blockquote>
        )}

        <div className="transcript" ref={scroller}>
          {state.lines.map((l, i) => (
            <LiveTranscriptLine key={i} l={l} active={i === state.lines.length - 1} />
          ))}
        </div>
      </section>

      <aside className="side">
        <div className="box">
          <h2>The jury right now</h2>
          <p className="hint">Each juror's latest reading, as the engine reports it.</p>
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
            {state.seats.map((s) => {
              const j = state.jurors[s.seat];
              const l = j?.leaning ?? 0;
              const d = j?.leaning != null && j.prevLeaning != null ? j.leaning - j.prevLeaning : 0;
              return (
                <div
                  key={s.seat}
                  className={`seat-row live-seat ${state.lastSeat === s.seat ? "speaking" : ""}`}
                  title={j?.reason || undefined}
                  aria-label={`Seat ${s.seat}, ${s.description}, ${j?.verdict ? label(j.verdict) : "no reading yet"}`}
                >
                  <span className="no">{s.seat}</span>
                  <span className="nm">{s.description}</span>
                  {j?.leaning != null ? <LeanTrack value={l} /> : <span className="note">waiting</span>}
                  <span className="val">
                    {j?.verdict && <span className={`live-verdict v${j.verdict}`}>{j.verdict}</span>} <Delta d={d} />{" "}
                    {j?.leaning ?? ""}
                  </span>
                </div>
              );
            })}
          </div>
        </div>
      </aside>
    </div>
  );
}

function LiveTranscriptLine({ l, active }: { l: LiveLine; active: boolean }) {
  const a = active ? " active" : "";
  if (l.kind === "phase") {
    return (
      <div className={`t-line phase${a}`}>
        <div className="body">{l.label}</div>
      </div>
    );
  }
  if (l.kind === "judge") {
    return (
      <div className={`t-line arg${a}`}>
        <div className="body">The judge instructs the jury after round {l.afterRound}.</div>
      </div>
    );
  }
  if (l.kind === "round_end") {
    return (
      <div className={`t-line arg${a}`}>
        <div className="body">
          End of round {l.round}: {l.changes} {l.changes === 1 ? "juror" : "jurors"} changed verdict.
        </div>
      </div>
    );
  }
  return (
    <div className={`t-line${a}`}>
      <div className="body">
        <span className="spk">Seat {l.seat}:</span> {l.text}
        {l.leaningDelta != null && (
          <span className="chips">
            <span className="chip">
              {l.verdict} <Delta d={l.leaningDelta} />
            </span>
          </span>
        )}
      </div>
    </div>
  );
}
