// The trial playbook shown at the end of the story: at most five points a side, written from the
// simulation's facts (`uv run python -m analysis.playbook --dry-run` ->
// data/storm_lake/results/playbook/playbook_facts.json, 100 juries). Layout is in Playbook.tsx.
// Points are shifts on the jurors' -100 (certain not guilty) to +100 (certain murder) scale.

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
      aim: "Aim for involuntary manslaughter. Murder is a long shot (12% of jurors).",
      points: [
        "Lead with “He never looked”: your strongest argument, +7.6 points, and 87% of jurors moved toward guilty.",
        "Follow with “Help was coming” (+7.0): it moved 1 in 5 jurors 15 points or more.",
        "Answer the doorknob before the defense does. It is the strongest argument in the trial (−9.7), and almost every juror asked about it.",
        "Drop “Please... help...” (net zero, splits jurors) and “He grew up here” (+0.5).",
        "Pair “The locked door” (+4.2) with “He never looked”: no forced entry, no look before firing.",
      ],
    },
    {
      side: "Defense",
      aim: "Keep murder off the table and hold your not-guilty jurors (20%).",
      points: [
        "Open with the doorknob: −9.7 points. 122 jurors switched toward not guilty after it, none the other way. It lands hardest early.",
        "Follow with “Alone in the dark” (−6.2) and “He warned him” (−3.9).",
        "Answer “Why didn't he look?”: 1,199 of 1,200 jurors asked whether Dale could see who it was.",
        "Cut “Coffee talk isn't intent” and fold “The break-ins were real” into “Alone in the dark” (both −2.6).",
        "In jury selection, ask about views, not demographics: firing at a threat you can't see, and fear at night.",
      ],
    },
  ],
  caveat:
    "Simulated jurors (AI personas built from Storm Lake data) and a fictional case. Averages from 100 juries of 12. Jury selection advice uses attitudes only, never protected traits.",
};
