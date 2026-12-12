// Types for the JSON files in public/data, written by pipeline/demo_export.py
// (real data) and pipeline/sample_run.py (sample deliberation and metrics until
// the simulation engine writes its own with source: "engine").

import { useEffect, useState } from "react";

export type Juror = {
  seat: number;
  resident_id: string;
  name: string;
  age: number;
  sex: "male" | "female";
  ethnicity: string;
  community: "rural" | "town";
  occupation: string;
  works_in_meatpacking: boolean;
  educ: string;
  party: string;
  ideology: string;
  religion: string;
  gun_in_home: string;
  lives_alone: boolean;
  children_in_household: boolean;
  born_in_state: boolean;
  veteran: boolean;
  afraid_at_night: string;
  police_force_ok: string;
  immigration_level: string;
  gut_leaning: number;
  bio: string;
};

export type HistBin = { n: number; juries: number };

export type JuryData = {
  venue: string;
  pool_size: number;
  juries_drawn: number;
  jury_size: number;
  pool_share: Record<string, number>;
  per_jury: Record<string, { mean: number; pct_zero: number; hist: HistBin[] }>;
  typical_jury_index: number;
  jurors: Juror[];
};

type Area = Record<string, number>;

export type TownData = {
  venue: string;
  acs_release: string;
  compare: { town: Area; county: Area; state: Area };
  arrival_waves: Record<string, number>;
  countries_of_birth: [string, number][];
  ancestries: [string, number][];
  presidential: { year: number; gop_pct: number; dem_pct: number }[];
  economy: Record<string, number | string>;
  funnel: { label: string; pct_hispanic: number }[];
  build: {
    residents: number;
    segments: number;
    templates: number;
    gss_respondents: number;
    sources: number;
  };
};

export type Source = "sample" | "engine";

export type RunEvent = {
  i: number;
  kind: "phase" | "argument" | "turn";
  leanings: number[]; // 12 seats, −100 not guilty … +100 guilty of murder 2
  shifts?: { seat: number; delta: number }[];
  label?: string;
  text?: string;
  argument?: string;
  side?: "prosecution" | "defense";
  title?: string;
  seat?: number;
  speaker?: string;
  cites?: string[];
  votes?: Record<string, "A" | "B" | "C">;
};

export type Run = {
  run_id: string;
  source: Source;
  case_id: string;
  argument_order: string[];
  outcome: { verdict: string; split: string };
  events: RunEvent[];
};

export type Metrics = {
  source: Source;
  juries_simulated: number;
  parallel_workers: number;
  wall_clock_minutes: number;
  deliberation_turns: number;
  juror_agents: number;
  arguments_scripted: number;
  arguments_surfaced_by_jurors: number;
  cost_usd_total: number;
  outcomes: { id: string; label: string; pct: number }[];
  argument_impact: { id: string; all: number; rural: number; town: number }[];
  findings: { title: string; body: string }[];
};

export type AppData = { town: TownData; jury: JuryData; run: Run; metrics: Metrics };

async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(`${import.meta.env.BASE_URL}data/${path}`);
  if (!res.ok) throw new Error(`Could not load data/${path} (${res.status}). Run the export scripts in pipeline/.`);
  return res.json() as Promise<T>;
}

export function useAppData(): { data?: AppData; error?: string } {
  const [state, setState] = useState<{ data?: AppData; error?: string }>({});
  useEffect(() => {
    Promise.all([
      getJson<TownData>("town.json"),
      getJson<JuryData>("jury.json"),
      getJson<Run>("runs/sample-0001.json"),
      getJson<Metrics>("metrics.json"),
    ])
      .then(([town, jury, run, metrics]) => setState({ data: { town, jury, run, metrics } }))
      .catch((e: Error) => setState({ error: e.message }));
  }, []);
  return state;
}

export type Verdict = "A" | "B" | "C";

/** Preferred verdict implied by a leaning. A = murder 2, B = manslaughter, C = not guilty. */
export function verdictOf(leaning: number): Verdict {
  if (leaning >= 50) return "A";
  if (leaning >= 0) return "B";
  return "C";
}

export const VERDICT_LABEL: Record<Verdict, string> = {
  A: "Murder 2nd degree",
  B: "Involuntary manslaughter",
  C: "Not guilty",
};

export const fmt = new Intl.NumberFormat("en-US");
