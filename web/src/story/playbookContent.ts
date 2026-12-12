// The trial playbook shown at the end of the story. Written once from the simulation's facts
// (`uv run python -m analysis.playbook --dry-run`, data/storm_lake/results/playbook/), so every
// number here comes from real simulated juries. Edit the text here; the layout is in Playbook.tsx.
// Leaning moves are points on the jurors' -100 (certain not guilty) to +100 (certain murder) scale.

export type PlaybookItem = { label: string; detail: string };

export type SidePlaybook = {
  side: "Prosecution" | "Defense";
  goal: string;
  lead: PlaybookItem[];
  cut: PlaybookItem[];
  gap: PlaybookItem;
  quote: { text: string; effect: string };
  voirDire: string;
};

export type Playbook = {
  headline: string;
  lede: string;
  sides: [SidePlaybook, SidePlaybook];
  experiment?: { title: string; detail: string };
  caveat: string;
};

export const PLAYBOOK: Playbook = {
  headline: "Most rooms hang. They hang at manslaughter.",
  lede:
    "94 of 100 juries could not agree, but in 82 of those hung rooms most jurors were voting involuntary manslaughter. " +
    "Across all jurors, final votes were 69% manslaughter, 12% murder and 20% not guilty. " +
    "The evidence pushed jurors toward murder; the arguments pulled them back to the middle. Here is what moved them.",
  sides: [
    {
      side: "Prosecution",
      goal: "Realistic win: involuntary manslaughter. Murder is a long shot: 12% of jurors ended there.",
      lead: [
        { label: "He never looked (P3).", detail: "Your strongest argument: +7.6 points on average, and 87% of jurors moved toward guilty. It is also the line jurors repeat to each other in deliberation." },
        { label: "Help was coming (P5).", detail: "+7.0 points, and 20% of jurors moved 15 points or more, the most of any prosecution argument. Works best on moderates." },
        { label: "The locked door (P1).", detail: "+4.2 points. Pair it with P3: a deadbolted door with no pry marks, and a man who fired without looking." },
      ],
      cut: [
        { label: "\"Please... help...\" (P6).", detail: "Net +0.5 points, statistically zero: about half the jurors moved away from guilty after it, and Democrats on average moved away (−1.9 vs +1.2 for the rest)." },
        { label: "He grew up here (P7).", detail: "+0.5 points: barely registers. Spend the time on P3 and P5." },
      ],
      gap: {
        label: "Did Mateo try to open the door?",
        detail: "The defense's doorknob argument (D2) is the single strongest argument in the trial (−9.7 points). Nearly every juror asked about the doorknob. Answer it head on before the defense raises it.",
      },
      quote: {
        text: "I keep coming back to the same thing: Dale never looked out a window, never turned on a light, and fired through a locked door at chest height. … a deadbolted door with no pry marks doesn't match a man forcing his way in.",
        effect: "A simulated juror in round 1. The juror listening moved 35 points, from not guilty to manslaughter.",
      },
      voirDire:
        "Conservatives were 59% of the holdouts in hung rooms but 41% of the jurors in those rooms. Ask about views, not demographics: how should someone who fires at a threat they cannot see be judged, and is fear at night ever enough?",
    },
    {
      side: "Defense",
      goal: "Keep murder off the table, and hold the not-guilty jurors: 20% of jurors ended at not guilty, enough to hang most rooms.",
      lead: [
        { label: "The doorknob (D2).", detail: "Strongest argument in the trial: −9.7 points. After hearing it, 122 jurors switched their verdict toward not guilty and none switched toward guilty. It hits harder heard early (−10.7 vs −9.0 late), so open with it." },
        { label: "Alone in the dark (D1).", detail: "−6.2 points. A 68-year-old, a mile from neighbours, twenty minutes from deputies." },
        { label: "He warned him (D3).", detail: "−3.9 points. The shouted warning and the 911 call show fear, not malice." },
      ],
      cut: [
        { label: "Coffee talk isn't intent (D7).", detail: "One of the two weakest defense arguments (−2.6 points). It reminds jurors of the threat Dale made; keep it short." },
        { label: "The break-ins were real (D4).", detail: "−2.6 points, and it drops to −1.5 when heard late. Fold it into D1 rather than standing alone." },
      ],
      gap: {
        label: "He never looked.",
        detail: "The prosecution's best argument (+7.6 points) and the most asked question in the jury room: could Dale see who it was? Give jurors a reason he could not look: the frosted window, the dark porch, the seconds he had.",
      },
      quote: {
        text: "Juror 8 is right that a deadbolted door was between them … Dale had seconds, a shout, and a 911 call going. The Sheriff's own break-in reports from December mean Dale's fear wasn't invented.",
        effect: "A simulated juror in round 1. The juror listening moved from murder to not guilty.",
      },
      voirDire:
        "Moderates swing hardest both ways: the doorknob moved them −12.1 points (others −8.2), but 'Help was coming' moved them +9.3 the other way. Ask how long help takes to reach a farm at night and whether a homeowner must wait for it.",
    },
  ],
  experiment: {
    title: "The judge's instruction rarely breaks a deadlock",
    detail:
      "When a jury stalled, the simulated judge told it to keep trying (an Allen charge). 95 juries got the instruction; only 1 then reached a verdict. Real juries hang about 6% of the time, so treat the hung share as an upper bound and read the majorities.",
  },
  caveat:
    "Simulated jurors (AI personas built from Storm Lake survey-style data), a fictional case, and quotes written by simulated jurors. Averages come from 100 juries of 12 with 95% intervals; group differences are tested many times, so single small group effects may be chance. Jury selection advice uses attitudes only, never protected traits.",
};
