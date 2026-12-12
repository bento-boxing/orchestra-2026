/**
 * Live jury events (engine/events.py, written by `engine.run --live-jsonl`), folded into one
 * state for the Studio's live view. The format is unstable on the engine side, so every
 * field is read defensively. No imports: a node script can check this file on its own.
 */

export type LiveSeat = { seat: number; description: string; persuadability: number; assertiveness: number };

export type LiveJuror = {
  verdict: string | null; // latest verdict code (A/B/C), null before the first reading
  leaning: number | null; // −100 not guilty … +100 guilty
  prevLeaning: number | null;
  confidence: number | null;
  reason: string;
};

export type LiveLine =
  | { kind: "phase"; label: string }
  | { kind: "statement"; seat: number; round: number; text: string; verdict: string; leaningDelta: number | null }
  | { kind: "judge"; afterRound: number }
  | { kind: "round_end"; round: number; changes: number };

export type LiveState = {
  runId: string | null;
  seats: LiveSeat[];
  jurors: Record<number, LiveJuror>;
  phase: string; // current phase / round label
  lines: LiveLine[];
  lastStatement: Extract<LiveLine, { kind: "statement" }> | null;
  lastSeat: number | null; // seat of the latest measurement or statement
  judge: { afterRound: number } | null;
  stopped: { finalVerdict: string; stopReason: string; roundsUsed: number } | null;
  events: number; // events folded since the jury was drawn
};

export const emptyLive = (): LiveState => ({
  runId: null,
  seats: [],
  jurors: {},
  phase: "",
  lines: [],
  lastStatement: null,
  lastSeat: null,
  judge: null,
  stopped: null,
  events: 0,
});

type Ev = Record<string, unknown> & { kind?: string };

const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const str = (v: unknown): string => (typeof v === "string" ? v : "");

/** Parse JSONL text. Returns null if it isn't JSONL at all (e.g. the dev server's index.html fallback). */
export function parseLines(text: string): Ev[] | null {
  const out: Ev[] = [];
  const rows = text.split("\n");
  for (let i = 0; i < rows.length; i++) {
    const row = rows[i].trim();
    if (!row) continue;
    try {
      const v = JSON.parse(row);
      if (v && typeof v === "object" && typeof v.kind === "string") out.push(v as Ev);
    } catch {
      // The last line may be half-written while the engine appends; anything else means "not ours".
      if (i < rows.length - 1 && out.length === 0) return null;
    }
  }
  return out;
}

function phaseLabel(e: Ev): string {
  const phase = str(e.phase);
  if (phase === "gut") return "Gut reaction to the case packet";
  if (phase === "evidence") return "After the trial evidence";
  if (phase === "argument") {
    const side = str(e.side) === "prosecution" ? "Prosecution" : str(e.side) === "defense" ? "Defense" : "";
    const pos = num(e.pos);
    const of = num(e.of);
    const where = pos && of ? `Argument ${pos} of ${of}` : "Argument";
    return `${where}: ${side ? `${side}, ` : ""}${str(e.title) || str(e.trigger)}`;
  }
  return phase || "Phase";
}

/** Fold one event into the state (mutates and returns `s`). A jury_drawn starts over. */
export function applyEvent(s: LiveState, e: Ev): LiveState {
  if (e.kind === "jury_drawn") {
    const fresh = emptyLive();
    fresh.runId = str(e.run_id) || null;
    fresh.seats = (Array.isArray(e.seats) ? e.seats : []).map((x: Record<string, unknown>) => ({
      seat: num(x.seat) ?? 0,
      description: str(x.description),
      persuadability: num(x.persuadability) ?? 0,
      assertiveness: num(x.assertiveness) ?? 0,
    }));
    for (const seat of fresh.seats) {
      fresh.jurors[seat.seat] = { verdict: null, leaning: null, prevLeaning: null, confidence: null, reason: "" };
    }
    fresh.phase = "Jury drawn";
    fresh.lines.push({ kind: "phase", label: "Twelve jurors drawn" });
    fresh.events = 1;
    return fresh;
  }
  if (!s.seats.length) return s; // events from before the first jury_drawn we saw
  s.events += 1;
  switch (e.kind) {
    case "phase_started": {
      s.phase = phaseLabel(e);
      s.lines.push({ kind: "phase", label: s.phase });
      break;
    }
    case "measurement": {
      const seat = num(e.seat);
      if (seat == null) break;
      const prev = s.jurors[seat];
      const leaning = num(e.leaning);
      s.jurors[seat] = {
        verdict: str(e.verdict) || prev?.verdict || null,
        leaning: leaning ?? prev?.leaning ?? null,
        prevLeaning: prev?.leaning ?? null,
        confidence: num(e.confidence) ?? prev?.confidence ?? null,
        reason: str(e.reason) || prev?.reason || "",
      };
      s.lastSeat = seat;
      break;
    }
    case "round_started": {
      const round = num(e.round) ?? 0;
      s.phase = `Deliberation, round ${round}`;
      s.lines.push({ kind: "phase", label: s.phase });
      break;
    }
    case "statement": {
      const line = {
        kind: "statement" as const,
        seat: num(e.seat) ?? 0,
        round: num(e.round) ?? 0,
        text: str(e.text),
        verdict: str(e.verdict),
        leaningDelta: num(e.leaning_delta),
      };
      s.lines.push(line);
      s.lastStatement = line;
      s.lastSeat = line.seat;
      break;
    }
    case "round_ended": {
      s.lines.push({ kind: "round_end", round: num(e.round) ?? 0, changes: num(e.verdict_changes) ?? 0 });
      break;
    }
    case "judge_instruction": {
      s.judge = { afterRound: num(e.after_round) ?? 0 };
      s.lines.push({ kind: "judge", afterRound: s.judge.afterRound });
      break;
    }
    case "stopped": {
      s.stopped = {
        finalVerdict: str(e.final_verdict),
        stopReason: str(e.stop_reason),
        roundsUsed: num(e.rounds_used) ?? 0,
      };
      s.phase = "Verdict";
      break;
    }
  }
  return s;
}

/** Fold a whole file. Only the last jury in the file counts (every jury_drawn starts over). */
export function foldEvents(events: Ev[]): LiveState {
  let s = emptyLive();
  for (const e of events) s = applyEvent(s, e);
  return s;
}

/** Tally of the jurors' latest verdicts. */
export function liveTally(s: LiveState): Record<string, number> {
  const t: Record<string, number> = { A: 0, B: 0, C: 0 };
  for (const j of Object.values(s.jurors)) if (j.verdict) t[j.verdict] = (t[j.verdict] ?? 0) + 1;
  return t;
}
