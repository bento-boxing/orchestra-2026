# Results Schema: Simulation Output

> Agreed contract between the **simulation engine** (writes results) and the **knowledge graph + dashboard** (read results).
> Change it only by agreement, and bump `schema_version` when you do.
>
> **v1.1:** jurors hear the trial (facts, evidence, witnesses, legal rules) before the arguments, with its own `evidence` measurement; each argument is measured in its own call; deliberation runs up to `max_rounds` (default 6) and stops early once the jury is unanimous; personality (`persuadability`, `assertiveness`) is derived from `residents.csv`. Adds `max_rounds`, `stop_reason`, `assertiveness` and the `evidence` phase.
>
> **v1.2:** speakers rotate each round, chosen from the current standings so every position is heard and different jurors get the floor; deliberation also stops early on a stalemate (no juror's verdict changed for `stalemate_rounds` rounds). Adds `stalemate_rounds`, `speaker_rule.rotate` and `stop_reason: "stalemate"`; `role` now means the juror's role in round 1; `influenced_by` must be someone who spoke in that same round. Jurors give their reason before their verdict and numbers (`prompt_version` `v2`).
>
> **v1.3:** a deadlocked jury is not stopped the first time: as in a real trial, the judge gives a supplemental verdict-urging ("Allen-type") instruction once and sends the jury back (stalemate, or still no verdict after `instruction_by_round`); stalemate then counts again from the instruction. `max_rounds` is 9 in `config/storm_lake.toml`. Adds the optional `judge_instruction`, `instruction_by_round` and `judge_instruction_round`; all three are absent when the instruction is off, so a 1.2 file is read as 1.3 without them (`prompt_version` `v4`).

## In one minute

- **One file:** `data/storm_lake/results/runs.jsonl`
- **One line = one finished jury run.** The engine appends a line only when a run is complete, so parallel runs never interleave and a crashed run leaves nothing half-written.
- **The LLM reports, code calculates.** Jurors return leaning, verdict, reasons and questions. Code computes `delta`, picks speakers, applies the decision rule and sets `final_verdict`.

## Simulation flow this schema assumes

1. **Gut reaction:** every juror reads the neutral packet (CASE_FILE §9). One measurement each.
2. **The trial:** every juror then hears the agreed facts, evidence, witness testimony and legal rules (CASE_FILE §3, §5, §6, §7; machine-readable in `data/storm_lake/case/night_knock.json`). One measurement each (`phase: "evidence"`, `trigger: "trial"`). This is the baseline the first argument is measured against, so an argument's `delta` doesn't include what the juror learned from the evidence.
3. **Argument phase (one call per argument):** arguments are presented in this run's order. After each one, every juror gets a separate call containing only the arguments heard so far, and returns one leaning. A single call with all arguments would let the model read the later arguments before scoring the earlier ones, which contaminates the argument ranking. The arguments already heard are a cached prompt prefix, so the extra calls are cheap.
4. **Speaker selection (code, not LLM), redone at the start of every round** from each juror's latest verdict, leaning and confidence:
   - group jurors by current verdict (A, B, C)
   - within a group, the next speaker is the one with the fewest turns so far, then one who didn't speak last round, then the more assertive, then a seeded random tie-break
   - every verdict group present gets one speaker, smallest group first; remaining slots (up to `2 × per_side`) go round the groups again, smallest first, so minority positions are always heard (7 A / 5 C gives 2 + 2)
   - plus `swing` extra speakers: the least-heard jurors (fewest turns, then didn't speak last round), and among them the lowest confidence, then leaning closest to 0
   - speakers talk in order of assertiveness; everyone else listens that round
   - a juror's `role` records their round-1 part (`speaker_guilty` for A/B, `speaker_not_guilty` for C, `swing`, `listener`); who spoke later is in `turns`
5. **Deliberation (up to `max_rounds`, 9 in `config/storm_lake.toml`):** each speaker makes one statement (a `turn`), hearing the earlier speakers of that round, and updates their own leaning in the same call. Each listener re-scores once per round and names who moved them (`influenced_by`). After each round, deliberation stops early if every juror's latest verdict is the same (`stop_reason: "unanimous"`), or if no juror's verdict has changed for `stalemate_rounds` rounds in a row (`"stalemate"`, default 3; the verdicts after the arguments count as round 0). Otherwise it continues until `max_rounds` (`"max_rounds"`). If more than one applies, unanimous wins, then stalemate.
   - **The judge's instruction** (`judge_instruction` on): the first time a jury with no verdict would stop on a stalemate, or is still without a verdict after round `instruction_by_round` (default 6), the judge instead gives a supplemental verdict-urging instruction, modelled on the ABA/Allen-type charge and addressed to every juror alike (deliberate with a view to agreeing if you can without violence to your own judgment; re-examine your views, but don't give up an honest conviction just because of the others or to return a verdict; otherwise the case may be tried again). The jury goes back; every later deliberation prompt ends with the instruction. Given at most once, recorded as `judge_instruction_round`. After it, a stalemate needs `stalemate_rounds` unchanged rounds counted from the instruction round (its verdicts are the new round 0), and `max_rounds` is still the hard stop. Stop reasons are unchanged. "No verdict" means the `decision_rule` gives `hung` (for `unanimous`: not every juror agrees).
6. **Final vote:** the last deliberation measurement is the vote. Code applies `decision_rule` to get `final_verdict`.

Calls per jury: 12 (gut) + 12 (trial) + 12 × 15 (one per argument) + up to 9 × 12 (deliberation: each juror speaks or listens once a round) = **at most 312**, fewer when the jury stops early (unanimous or stalemate). The trial and argument calls share a cached prompt prefix; check `cost_usd` after real runs.

**Personality (code, not LLM):** `persuadability` and `assertiveness` (0–100) come from `engine/persona.py`: transparent rules on `residents.csv` columns (ideology, party, trust in people, occupation, education, English ability) plus stable per-resident noise, so the same resident has the same personality in every run. Race/ethnicity, origin, ancestry, birthplace, home language and sex never affect either score. These are heuristics, not validated measures. **If `residents.csv` has the optional Big Five columns** (ANES TIPI, `pipeline/anes.py`), both are derived from them instead: `assertiveness` = Extraversion percentile; `persuadability` = 100·Φ((z_Agreeableness − z_Openness)/√2), a documented assumption (TIPI has no persuadability scale). The fields keep their names and 0–100 range, but the Big Five versions are spread wider (SD ≈ 26–28 vs. 10–15 for the rules).

> **Pitch note:** in a real jury everyone speaks. Limiting speakers is a deliberate cost simplification; the swing juror is there so doubts are still voiced.

## Scales and codes

| Field | Meaning |
|---|---|
| `leaning` | −100 = certain **Not Guilty** … 0 = undecided … +100 = certain **Guilty of Murder 2** (CASE_FILE §10) |
| `confidence` | 0–100, how sure the juror is |
| `verdict` | `A` = Murder 2, `B` = Involuntary Manslaughter, `C` = Not Guilty (CASE_FILE §7) |
| `final_verdict` | `A`, `B`, `C` or `hung` |
| IDs in `trigger`, `refs`, `q_target` | Arguments `P1–P7`, `D1–D8`; evidence `E…`; disputed facts `F1–F6`; witnesses `W…`; wildcards `X1–X6`; turns `t-NN` |

## The record (one line, shown expanded)

```json
{
  "schema_version": "1.3",
  "run_id": "run-007", "seed": 7, "case_id": "night_knock", "mock": false,
  "jury_size": 12, "decision_rule": "unanimous",
  "argument_order": ["D3", "P2", "P5"], "arguments_removed": [], "wildcards": [],
  "speaker_rule": {"threshold": 60, "per_side": 2, "swing": 1, "rotate": true},
  "max_rounds": 9, "stalemate_rounds": 3,
  "judge_instruction": true, "instruction_by_round": 6, "judge_instruction_round": 3,
  "rounds_used": 6, "stop_reason": "stalemate", "final_verdict": "hung",
  "model_juror": "…", "prompt_version": "v4",
  "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "duration_s": 0.0,
  "jurors": [
    {
      "resident_id": "BV-00417", "seat": 3, "foreperson": false,
      "persuadability": 35, "assertiveness": 70, "role": "speaker_guilty",
      "measurements": [
        {"phase": "gut", "trigger": "packet",
         "leaning": 20, "confidence": 40, "verdict": "B", "reason": "…", "refs": []},
        {"phase": "evidence", "trigger": "trial",
         "leaning": 30, "confidence": 50, "verdict": "B", "reason": "…", "refs": ["E2"]},
        {"phase": "argument", "trigger": "P2", "pos": 2,
         "leaning": 45, "confidence": 55, "verdict": "B", "reason": "…", "refs": ["E5"],
         "question": "Was the porch light on?", "q_target": "F4"},
        {"phase": "deliberation", "trigger": "t-04", "round": 1,
         "leaning": 30, "confidence": 50, "verdict": "B", "reason": "…", "refs": ["F5"],
         "influenced_by": "BV-08812"}
      ]
    }
  ],
  "turns": [
    {"turn_id": "t-04", "round": 1, "speaker_id": "BV-08812", "text": "…", "refs": ["D1", "F5"]}
  ]
}
```

## Field reference

### Run level

| Field | Type | Set by | What it is | Why it matters |
|---|---|---|---|---|
| `schema_version` | str | code | Version of this contract | Lets readers reject files written to an old format |
| `run_id` | str | code | Unique run key, e.g. `run-007` | Everything joins on it |
| `seed` | int | code | Seed for jury draw, argument order and sampling | Makes a run (and the replay) reproducible |
| `case_id` | str | code | `night_knock` | Room for a second case later |
| `mock` | bool | code | `true` for generated test data | Never mix mock and real runs in results |
| `jury_size` | int | config | Usually 12 | Needed to apply the decision rule |
| `decision_rule` | str | config | `unanimous` or `majority_N` (e.g. `majority_10`) | Hung juries only exist relative to the rule |
| `argument_order` | list | code | Order this jury heard the arguments | Separates "persuasive" from "heard last" (order effects) |
| `arguments_removed` | list | config | Arguments left out in this run | "Remove one argument" tests (CASE_FILE §10) |
| `wildcards` | list | config | Wildcard facts admitted, e.g. `["X1"]` | "What if this came in" tests |
| `speaker_rule` | obj | config | `threshold` (kept for reference, not used by rotation), `per_side`, `swing`, `rotate` (`true` = speakers re-picked every round) | Changing it changes who speaks: compare only runs with the same rule |
| `max_rounds` | int | config | Round limit for this run (9 in `config/storm_lake.toml` `[deliberation]`; 6 if the config doesn't set it) | Compare only runs with the same limit |
| `stalemate_rounds` | int | config | End early if no juror's verdict changed for this many rounds (default 3; 0 = off). With the judge's instruction, counted again from the instruction | Compare only runs with the same setting |
| `judge_instruction` | bool | config | Optional (1.3). `true` if the judge's verdict-urging instruction was switched on for this run; absent = `false` (1.2 behaviour: stop on the first stalemate) | Hung rates with and without the instruction are not comparable |
| `instruction_by_round` | int | config | Optional (1.3), only with `judge_instruction`. The instruction is given after this round at the latest if there is no verdict yet (default 6; always < `max_rounds`) | Needed to check when the instruction was due |
| `judge_instruction_round` | int | **code** | Optional (1.3). The round after which the judge gave the instruction; absent if it was never given | How many juries needed it, and whether they then agreed |
| `rounds_used` | int | code | Deliberation rounds actually run (≤ `max_rounds`) | 0 = no deliberation; fewer than `max_rounds` means the jury stopped early |
| `stop_reason` | str | **code** | `unanimous` (every juror's latest verdict matched after a round), `stalemate` (no verdict changed for `stalemate_rounds` rounds; after the judge's instruction, counted from it) or `max_rounds` | Separates early agreement from running out of rounds |
| `final_verdict` | str | **code** | `A`/`B`/`C`/`hung` from final votes + rule | Feeds the verdict chart; never let the LLM declare it |
| `model_juror`, `prompt_version` | str | code | What produced the run | Don't mix runs from different prompts |
| `tokens_in`, `tokens_out`, `cost_usd`, `duration_s` | num | code | Run cost | Cost tracking (PROJECT_BRIEF §4.7) and the pitch's "£ per mock jury" |

### Juror level (`jurors[]`, one per seat)

| Field | Type | Set by | What it is | Why it matters |
|---|---|---|---|---|
| `resident_id` | str | code | Links to `residents.csv` | Demographics, segment and attitudes come from the join. **Don't copy them into results.** |
| `seat` | int | code | 1–12 | |
| `foreperson` | bool | code | Foreperson flag | May carry extra influence: record before analysing |
| `persuadability` | int | code | 0–100, how readily the juror changes their mind (from `engine/persona.py`) | Main control against jurors converging (PROJECT_BRIEF §4.4); check stubborn jurors shift less |
| `assertiveness` | int | code | 0–100, how readily the juror speaks up (from `engine/persona.py`) | Check whether assertive speakers persuade more |
| `role` | str | **code** | Round-1 role: `speaker_guilty`, `speaker_not_guilty`, `swing`, `listener`. Speakers rotate, so use `turns` for who spoke in each round | Do speakers persuade or do listeners resist? |
| `excluded_reason` | str | code | Optional. e.g. `limited_english` if drawn then excused | Keeps the jury draw honest (726 limited-English residents) |
| `measurements` | list | engine | In time order. **Array order = step order.** | Delta is computed from consecutive entries |

### Measurement level (`jurors[].measurements[]`)

| Field | Type | Set by | When present | What it is / why it matters |
|---|---|---|---|---|
| `phase` | str | code | always | `gut`, `evidence`, `argument`, `deliberation`. Queries filter on it |
| `trigger` | str | code | always | What came just before: `packet`, `trial`, an argument ID, or a `turn_id`. Becomes the cause on the `SHIFTED` edge |
| `pos` | int | code | `argument` only | Position of that argument in this run's order (order effects) |
| `round` | int | code | `deliberation` only | Deliberation round |
| `leaning` | int | LLM | always | −100…+100. Reject out-of-range values |
| `confidence` | int | LLM | always | 0–100. Wavering vs settled at the same leaning |
| `verdict` | str | LLM | always | `A`/`B`/`C`. Should agree with leaning: flag +80 with `C` |
| `reason` | str | LLM | always | ≤ 25 words. Tooltips and replay; short keeps tokens down |
| `refs` | list | LLM | always (may be empty) | Evidence/facts relied on. Ranks disputed facts F1–F6, not just arguments |
| `question` | str | LLM | optional | What the juror still wants to know |
| `q_target` | str | LLM | with `question` | Argument or fact the question is about. Shows where the case is weak |
| `influenced_by` | str | LLM | optional, deliberation | `resident_id` of who moved them; always someone who spoke in that round. Becomes the `PERSUADED` edge. Ask directly; don't infer |
| `valid` / `error` | bool / str | code | only when a check failed | `"valid": false` + reason. Report a quality rate instead of silently dropping rows |

**Not stored, derived on read:** `delta` (this leaning minus the juror's previous one), `step` (array index), `is_speaker`, the turn that influenced a listener (match `influenced_by` + `round` to `turns`), and for each run:
- `final_votes`: count of each juror's last `verdict`, e.g. `{"A": 1, "B": 11, "C": 0}`
- `majority_verdict`: the verdict with the most final votes; `split` if two verdicts tie for most
- `strong_majority`: `true` if at least `jury_size − 2` jurors (10 of 12) share the `majority_verdict`

Use these to show where a `hung` jury ended up (e.g. "hung, 11–1 for B"). They never replace `final_verdict`, which is the legal outcome under `decision_rule`.

### Turn level (`turns[]`, deliberation utterances)

| Field | Type | What it is |
|---|---|---|
| `turn_id` | str | `t-01`, `t-02`… unique within a run |
| `round` | int | Deliberation round |
| `speaker_id` | str | `resident_id` of the speaker |
| `text` | str | What they said. Needed for transcript replay |
| `refs` | list | IDs mentioned. Which points dominate discussion |

## Graph mapping (DATA_DICTIONARY "Suggested graph shape")

| Graph element | Built from |
|---|---|
| `(:Jury {run_id, seed, final_verdict})-[:TRIED]->(:Case)` | run |
| `(:Resident)-[:SEATED_ON {seat, role, persuadability}]->(:Jury)` | juror |
| `(:Resident)-[:LEANING {step, phase, leaning, confidence, verdict}]->(:Jury)` | measurement |
| `(:Argument)-[:SHIFTED {run_id, delta, pos}]->(:Resident)` | `phase = argument` measurement + `delta` |
| `(:Resident)-[:PERSUADED {run_id, round, delta}]->(:Resident)` | deliberation measurement with `influenced_by` |
| `(:Resident)-[:ASKED {run_id}]->(:Question)-[:GAP_IN]->(:Argument\|:Fact)` | `question` + `q_target` |
| `(:Argument)-[:CITES]->(:Evidence\|:Fact)` | CASE_FILE §8 (static) |

## Checks the engine should run before writing a line

- `leaning` in −100…100, `confidence` in 0…100, `verdict` in A/B/C
- each juror's measurements start with exactly one `gut` then one `evidence` measurement
- every argument in `argument_order` has exactly one `argument` measurement per juror
- `influenced_by` is a juror who has a turn in the same round (and not the juror themself)
- `final_verdict` matches `decision_rule` applied to each juror's last verdict
- `rounds_used` ≤ `max_rounds`; `stop_reason` is `unanimous` only if every juror's last verdict is the same, `stalemate` only if no verdict changed over the last `stalemate_rounds` rounds, `max_rounds` only if `rounds_used` = `max_rounds`
- the judge's instruction (1.3): `instruction_by_round` and `judge_instruction_round` only with `judge_instruction`, and only with `schema_version` 1.3; 1 ≤ `judge_instruction_round` < `rounds_used`; the instruction was due (no verdict, and a stalemate or round `instruction_by_round`) and given at the first round it was due, once; deliberation went past a stalemate only at that round; afterwards it stopped exactly where the rules say (stalemate counted from the instruction). Checked by replaying the stop rules on the recorded verdicts
- readers accept `schema_version` 1.2 and 1.3
- on failure: keep the row, set `"valid": false` and `"error"`
