// Content from CASE_FILE.md. Keep argument IDs in step with that file:
// the engine, the metrics and this UI all key on them.

export type Argument = {
  id: string;
  side: "prosecution" | "defense";
  title: string;
  line: string;
  /** Words that map a lawyer's free-text argument to this one in the offline preview. */
  keywords: string[];
};

export const ARGUMENTS: Argument[] = [
  { id: "P1", side: "prosecution", title: "The locked door", line: "There was a locked, deadbolted door between them. No pry marks. No damage. Mateo was not breaking in. He was knocking.", keywords: ["lock", "deadbolt", "door", "pry", "damage", "knocking"] },
  { id: "P2", side: "prosecution", title: "A stranded kid asking for help", line: "His car was in a ditch. His phone was dying. His last words to his girlfriend were 'gonna find a house'. He walked toward the only light he could see.", keywords: ["ditch", "stranded", "phone", "help", "light", "cold", "car", "kid", "son"] },
  { id: "P3", side: "prosecution", title: "He never looked", line: "Dale had time to call 911, time to shout a warning, but never once turned on a light or looked out a window to see who it was.", keywords: ["look", "window", "see", "light on", "blind", "never"] },
  { id: "P4", side: "prosecution", title: "He said he would do it", line: "Weeks earlier, Dale told his friends the next person on his property at night wasn't leaving. On January 17th, he kept that promise.", keywords: ["said", "café", "cafe", "coffee", "promise", "leaving", "intent", "plan"] },
  { id: "P5", side: "prosecution", title: "Help was coming", line: "Deputies were already on their way. Mateo was outside, Dale was inside behind a locked door. Nothing forced him to fire.", keywords: ["deputies", "sheriff", "coming", "wait", "way", "minutes"] },
  { id: "P6", side: "prosecution", title: "“Please... help...”", line: "Listen to the recording. That is not a man threatening anyone. That is a man begging to be let in from the cold.", keywords: ["please", "recording", "begging", "voice", "911 audio"] },
  { id: "P7", side: "prosecution", title: "He grew up here", line: "Mateo was born in Storm Lake. He went to school here. He worked here. He was not a stranger to this town, only to that door.", keywords: ["born", "grew up", "school", "here", "stranger", "town", "soccer"] },
  { id: "D1", side: "defense", title: "Alone in the dark", line: "68 years old, widowed, alone, a mile from anyone, 2 a.m., in a blizzard. Help was 20 minutes away. Put yourself in that house.", keywords: ["alone", "dark", "widow", "blizzard", "storm", "68", "nobody", "isolated", "mile"] },
  { id: "D2", side: "defense", title: "The doorknob", line: "Dale heard the knob rattling hard. Someone was trying to get in. Under Iowa law, that is what makes fear reasonable.", keywords: ["knob", "rattl", "force", "get in", "trying"] },
  { id: "D3", side: "defense", title: "He warned him", line: "He called 911. He shouted that he was armed. Whoever was outside kept pounding instead of answering.", keywords: ["warn", "shout", "armed", "pounding", "911", "answer"] },
  { id: "D4", side: "defense", title: "The break-ins were real", line: "Two farms nearby had been robbed a month earlier. Nobody was ever caught. Fear on those farms wasn't paranoia.", keywords: ["break-in", "burglar", "robbed", "farms", "stolen", "december", "caught"] },
  { id: "D5", side: "defense", title: "Circling the house", line: "The footprints go to the window, then back to the door. From inside, that looks exactly like someone checking whether anyone's home before breaking in.", keywords: ["footprint", "circl", "window", "casing", "prints"] },
  { id: "D6", side: "defense", title: "Nobody can say what was said", line: "The State wants you to hear 'please help'. Their own experts can't say that. Dale heard 'open up'.", keywords: ["open up", "unclear", "expert", "audio", "heard"] },
  { id: "D7", side: "defense", title: "Coffee talk isn't intent", line: "Every person at that café said something like that after the break-ins. Talk isn't a plan. Dale's grief on the recording, 'Oh God', tells you who he really is.", keywords: ["talk", "oh god", "grief", "remorse", "character", "gentle"] },
  { id: "D8", side: "defense", title: "No duty to retreat at home", line: "Iowa law says a man in his own home doesn't have to wait and find out. He doesn't have to open the door to check.", keywords: ["retreat", "home", "castle", "law", "right", "property"] },
];

export const ARG = Object.fromEntries(ARGUMENTS.map((a) => [a.id, a]));

export const TIMELINE = [
  { time: "1:31", text: "Mateo clocks out of his night shift at the plant." },
  { time: "1:38", text: "Texts his girlfriend: “leaving now, roads bad, taking the gravel way.”" },
  { time: "1:52", text: "“stuck. phone dying. gonna find a house”" },
  { time: "1:55", text: "His car is in a ditch 0.4 miles from the Hendricks farmhouse. It is 4°F." },
  { time: "2:11:04", text: "Dale Hendricks calls 911: “There's someone at my door, they're trying to get in.”" },
  { time: "2:11:47", text: "One shotgun blast through the closed, deadbolted door." },
  { time: "2:31", text: "Deputies arrive. “I didn't know who it was. I thought they were coming in.”" },
];

export const PEOPLE = [
  {
    name: "Dale Hendricks, 68",
    role: "Defendant",
    lines: [
      "Fourth-generation farmer. The family has worked the same quarter-section since 1911.",
      "Widowed in 2024, lives alone a mile from the nearest neighbour.",
      "Army veteran, lifelong hunter, no criminal record.",
    ],
  },
  {
    name: "Mateo Reyes, 23",
    role: "Deceased",
    lines: [
      "Born in Storm Lake to parents who came for plant jobs in the 1990s.",
      "Night-shift sanitation crew, saving for an electrician apprenticeship.",
      "Unarmed, sober. Walking to the only house with a light on.",
    ],
  },
];

export const VERDICT_OPTIONS = [
  { id: "A", label: "Murder in the second degree", body: "Malice, and not justified." },
  { id: "B", label: "Involuntary manslaughter", body: "Reckless, unintended, and not justified." },
  { id: "C", label: "Not guilty", body: "He reasonably believed someone was forcing their way in." },
];

export const THE_QUESTION = "Was it reasonable for Dale to believe Mateo was forcing his way in?";
