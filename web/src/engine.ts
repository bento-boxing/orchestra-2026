// The seam between the UI and the simulation engine.
//
// If VITE_ENGINE_URL is set, `present` POSTs to `${VITE_ENGINE_URL}/present`
// and expects a PresentResult back. Otherwise it runs a small offline preview
// model: a transparent stand-in that scales the sample per-argument impact by
// juror traits. It is labelled "preview" everywhere it shows.

import { ARG, ARGUMENTS } from "./caseFile";
import type { Juror, Metrics } from "./data";

export type Shift = { seat: number; delta: number; reasons: string[] };

export type PresentResult = {
  source: "preview" | "engine";
  argumentId: string | null;
  leanings: number[];
  shifts: Shift[];
  replies?: { seat: number; text: string }[];
};

export type PresentInput = {
  text: string;
  argumentId?: string;
  leanings: number[];
  jurors: Juror[];
  takenSeat: number | null;
  alreadyUsed: string[];
};

const ENGINE_URL = import.meta.env.VITE_ENGINE_URL as string | undefined;

export function matchArgument(text: string): string | null {
  const t = text.toLowerCase();
  let best: string | null = null;
  let bestScore = 0;
  for (const a of ARGUMENTS) {
    const score = a.keywords.reduce((s, k) => s + (t.includes(k) ? 1 : 0), 0);
    if (score > bestScore) {
      best = a.id;
      bestScore = score;
    }
  }
  return best;
}

function jitter(seat: number, id: string): number {
  let h = seat * 2654435761;
  for (const ch of id) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
  return 0.8 + ((h >>> 0) % 1000) / 2500; // 0.8 – 1.2
}

function previewShift(j: Juror, argId: string, metrics: Metrics, leaning: number, used: boolean): Shift {
  const impact = metrics.argument_impact.find((x) => x.id === argId);
  let delta = impact ? (j.community === "rural" ? impact.rural : impact.town) : 0;
  const reasons: string[] = [j.community === "rural" ? "rural" : "lives in town"];
  const side = ARG[argId]?.side;
  const amp = (cond: boolean, k: number, why: string) => {
    if (cond) {
      delta *= k;
      reasons.push(why);
    }
  };
  if (side === "defense" && ["D1", "D4", "D8", "D2"].includes(argId)) {
    amp(j.lives_alone, 1.4, "lives alone");
    amp(j.gun_in_home === "yes", 1.2, "gun at home");
    amp(j.age >= 60, 1.2, `${j.age} years old`);
  }
  if (["P2", "P7"].includes(argId)) {
    amp(j.children_in_household && j.age >= 25, 1.3, "kids at home");
    amp(j.ethnicity === "hispanic", 1.3, "Hispanic");
    amp(j.works_in_meatpacking, 1.4, "works at the plant");
    amp(argId === "P2" && j.age >= 60, 1.25, "60 or older");
  }
  if (["P1", "P3", "P6"].includes(argId)) {
    amp(["bachelor", "graduate"].includes(j.educ), 1.3, "college-educated");
  }
  if (argId === "D6" || argId === "P5") amp(j.police_force_ok === "yes", 1.15, "trusts police");
  delta *= jitter(j.seat, argId) * (1 - Math.abs(leaning) / 200);
  if (used) {
    delta *= 0.4;
    reasons.push("already heard it");
  }
  return { seat: j.seat, delta: Math.round(delta), reasons };
}

export async function present(input: PresentInput, metrics: Metrics): Promise<PresentResult> {
  if (ENGINE_URL) {
    const res = await fetch(`${ENGINE_URL}/present`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text: input.text,
        argument_id: input.argumentId ?? null,
        leanings: input.leanings,
        taken_seat: input.takenSeat,
        juror_ids: input.jurors.map((j) => j.resident_id),
      }),
    });
    if (!res.ok) throw new Error(`Engine answered ${res.status}`);
    return { ...(await res.json()), source: "engine" } as PresentResult;
  }

  const argumentId = input.argumentId ?? matchArgument(input.text);
  if (!argumentId) {
    return { source: "preview", argumentId: null, leanings: input.leanings, shifts: [] };
  }
  const used = input.alreadyUsed.includes(argumentId);
  const shifts = input.jurors
    .filter((j) => j.seat !== input.takenSeat)
    .map((j) => previewShift(j, argumentId, metrics, input.leanings[j.seat - 1], used))
    .filter((s) => s.delta !== 0);
  const leanings = input.leanings.slice();
  for (const s of shifts) leanings[s.seat - 1] = Math.max(-100, Math.min(100, leanings[s.seat - 1] + s.delta));
  await new Promise((r) => setTimeout(r, 450)); // let the room "think" so the change reads as a response
  return { source: "preview", argumentId, leanings, shifts };
}
