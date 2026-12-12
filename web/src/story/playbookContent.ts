// The trial playbook shown at the end of the story: at most five points a side, written from the
// simulation's facts (`uv run python -m analysis.playbook --dry-run` ->
// data/storm_lake/results/playbook/playbook_facts.json, 100 juries). Layout is in Playbook.tsx.
// Plain-language counts: "moved toward" = the juror's leaning moved that way after hearing the argument;
// "switched" = their verdict changed.

export type SidePlaybook = {
  side: "Prosecution" | "Defense";
  aim: string;
  points: string[]; // at most 5
};

export type Playbook = {
  headline: string;
  lede: string;
  sides: [SidePlaybook, SidePlaybook];
  caveat: string;
};

export const PLAYBOOK: Playbook = {
  headline: "Most rooms hang. They hang at manslaughter.",
  lede: "94 of 100 juries hung, but 82 of those had a manslaughter majority. Final votes: 69% manslaughter, 20% not guilty, 12% murder.",
  sides: [
    {
      side: "Prosecution",
      aim: "Aim for involuntary manslaughter. Murder is a long shot: only 1 in 8 jurors ended there.",
      points: [
        "Lead with “He never looked”, your strongest argument. 9 in 10 jurors moved toward guilty after hearing it.",
        "Follow with “Help was coming”. It changed more verdicts than any other prosecution argument: 99 jurors switched toward guilty.",
        "Answer the doorknob before the defense does. It is the strongest argument in the whole trial, and almost every juror asked about it.",
        "Drop “Please... help...” and “He grew up here”. After each, about as many jurors moved away from guilty as toward it.",
        "Pair “The locked door” with “He never looked”: no forced entry, and no look before firing. 2 in 3 jurors moved toward guilty after it.",
      ],
    },
    {
      side: "Defense",
      aim: "Keep murder off the table and hold the 1 in 5 jurors who ended at not guilty.",
      points: [
        "Open with the doorknob, the strongest argument in the trial. 9 in 10 jurors moved toward not guilty, and 122 switched their verdict, none the other way. It lands hardest early.",
        "Follow with “Alone in the dark” (8 in 10 jurors moved your way) and “He warned him” (7 in 10).",
        "Answer “Why didn't he look?”: 1,199 of 1,200 jurors asked whether Dale could see who it was.",
        "Cut “Coffee talk isn't intent” and fold “The break-ins were real” into “Alone in the dark”. They are your two weakest; the break-ins switched only 10 verdicts.",
        "In jury selection, look for self-described conservatives. They ended at not guilty twice as often as moderates (27% vs 14%) and were most of the jurors who held out.",
      ],
    },
  ],
  caveat:
    "Simulated jurors (AI personas built from Storm Lake data) and a fictional case. Counts from 100 juries of 12 (1,200 jurors). Jury selection advice uses attitudes only, never protected traits.",
};
