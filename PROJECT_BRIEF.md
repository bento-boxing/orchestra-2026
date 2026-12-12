# Synthetic Jury Simulator — Project Brief

> Shared starting point for the team. Edit freely, but keep this file as the single source of truth.

## 1. The problem

Trial lawyers spend a lot of time and money understanding how a jury in a specific venue will react to their case. Today that means:

- **Jury consultants** and **mock juries / focus groups**: recruiting locals who resemble the jury pool, paying them, running the case past them, and analysing the discussion.
- This is slow (weeks), expensive (often tens of thousands per exercise) and can only be done a handful of times per case.

## 2. Our idea

Simulate the mock jury with AI personas that reflect the **real makeup of the venue** where the case will be tried, and run as many simulated deliberations as we want.

1. **Model the venue.** Given a town or county, infer the population that could realistically be called for jury duty (demographics + attitudes).
2. **Generate personas.** Build a pool of synthetic jurors whose distribution matches that population.
3. **Seat a jury.** Randomly sample jurors from the pool, the way a real jury is drawn.
4. **Run the case.** Present case facts and both sides' arguments, then run multi-turn deliberations between the juror agents.
5. **Repeat many times.** Different random juries, different argument orderings, different framings.
6. **Extract insight.** Aggregate across runs: which arguments, questions and framings shift opinion, and for which kinds of juror.

**Who it's for:** a lawyer preparing a case to be tried in that specific venue.

## 3. Core pipeline

```
Venue (county)
   │
   ▼
[1] Population model ── census + attitudinal data, filtered to jury-eligible
   │
   ▼
[2] Persona generator ── N synthetic jurors matching the distribution
   │
   ▼
[3] Jury sampler ── draw 6–12 jurors per simulation
   │
   ▼
[4] Case input ── facts, prosecution/plaintiff args, defence args
   │
   ▼
[5] Deliberation engine ── multi-turn agent conversation (+ optional foreperson/moderator)
   │
   ▼
[6] Measurement ── per-juror verdict leaning + confidence, before/after each argument & round
   │
   ▼
[7] Aggregation & dashboard ── which arguments move which juror segments
```

## 4. Important details (read before building)

### 4.1 Demographics are not attitudes
Census data (e.g. US Census **ACS**) tells us who lives there: age, sex, race/ethnicity, education, income, occupation, household. It does **not** tell us how people feel about police, corporations, damages awards, etc.
- Add an **attitudinal layer**: local election results (county-level partisan lean), and published survey patterns by demographic group (e.g. Pew, General Social Survey).
- Each persona should carry explicit attitudes (trust in police, view of large companies, view of the justice system, risk tolerance, etc.), not just demographics.

### 4.2 The jury pool is not the whole town
- Jurors must be **citizens, 18+**, usually drawn from voter and/or DMV lists. Filter the population accordingly.
- Real pools also under-represent some groups (people who move often, hardship exemptions). Note this as a possible later refinement.
- **Venue = county** (or federal district) in most cases, not city. Decide our unit early.

### 4.3 Jury size and rules vary
- Criminal: usually 12 jurors, unanimous verdict.
- Civil: often 6–12, and some states allow non-unanimous verdicts.
- Make jury size and the decision rule **configurable**.

### 4.4 LLM jurors converge too easily
Out of the box, LLM agents are agreeable and get talked round, so every jury ends up at the same verdict. Countermeasures:
- Strong persona anchoring (backstory, life experiences, values) in each system prompt.
- Explicit trait for **stubbornness / openness to persuasion**, varied across jurors.
- Sampling diversity (temperature, varied models if possible).
- Sanity check: across many runs we should see **split juries and hung juries**, not 100% agreement.

### 4.5 Measure the shift, not just the verdict
The value is in *what moves people*. For every juror, record a structured leaning (e.g. -100 = strongly defence … +100 = strongly prosecution/plaintiff, plus confidence):
- Before deliberation (gut reaction to the case)
- After each argument is presented
- After each deliberation round
- Final vote

Then tag what happened between measurements (which argument, which juror spoke, what was said). This turns raw chats into findings like *"Argument X moved retirees +20 on average, but younger jurors not at all."*

### 4.6 Structured outputs everywhere
Conversations are for realism; **analysis needs structured data**. Each turn should produce JSON alongside the text: current leaning, confidence, key reason, which argument they referenced, questions they'd want answered.

### 4.7 Cost and speed
"Run indefinitely" means **a lot** of LLM calls (jurors × turns × rounds × simulations). For the hackathon:
- Use a cheaper/faster model for juror turns, a stronger model for analysis/summaries.
- Cap rounds per deliberation, run simulations in parallel.
- Track token cost per simulation from day one.

### 4.8 Ethics, legal and framing
- **Synthetic personas only.** We do **not** profile or simulate real, identifiable people or actual members of a venire. Personas are statistical composites.
- Position it as a **preparation and research aid**, not a predictor of verdicts and not legal advice.
- Be careful the tool doesn't reproduce stereotypes as "insight": present findings as *argument effectiveness across segments*, and be transparent about the data and assumptions behind personas.
- Expect judges to ask about this. Having a clear answer is a strength in the pitch.

## 5. Hackathon demo scope (MVP)

The demo arc:
1. Pick a county and show its jury-eligible population breakdown.
2. Generate a persona pool and show a few sample personas.
3. Load one sample case (one clear civil or criminal scenario, written by us).
4. Run ~20 simulated juries (live for one, pre-computed for the rest).
5. Show a dashboard with:
   - Verdict distribution across runs (incl. hung juries)
   - Ranking of arguments by average opinion shift
   - Shift broken down by juror segment (age, education, politics…)
   - Top questions jurors kept asking (= gaps in the case)
   - One replayable transcript highlighting the moment someone changed their mind

**Out of scope for the hackathon:** real case uploads, multiple venues at once, voir dire/jury selection strategy, accounts/auth.

## 6. Suggested work split (3 people)

| Person | Area | Deliverable |
|---|---|---|
| A | **Data & personas** | Venue → population model → persona pool (JSON) for one county |
| B | **Simulation engine** | Jury sampler + deliberation loop + structured leaning capture, runs N juries in parallel |
| C | **Analysis & UI** | Aggregation of results + dashboard + demo flow/pitch |

**Agree on these interfaces first** so we can work in parallel:
- `Persona` schema (demographics, attitudes, backstory, persuadability)
- `Case` schema (facts, arguments per side, each argument with an id)
- `SimulationResult` schema (jurors, transcript turns, per-juror leaning timeline, final verdict)

Person A and C can mock data against these schemas until B's engine is ready.

## 7. Open questions for the team

- [x] Which county/venue do we demo on? → **Storm Lake, Buena Vista County, Iowa.** Generations-old farming families plus 30 years of plant-driven immigration. Note: many recent workers are non-citizens and not jury-eligible, while their now-adult children are. "Town vs. jury pool" is a demo moment.
- [x] Sample case? → **Criminal: *State of Iowa v. Dale Hendricks* ("The Night Knock").** See [CASE_FILE.md](CASE_FILE.md).
- [ ] Which LLM(s) and what's our API budget?
- [ ] Do we include a foreperson/moderator agent, or let jurors self-organise?
- [ ] Tech stack (suggestion: TypeScript/Next.js or Python backend + simple web dashboard; pick whatever the team is fastest in).
- [ ] How do we validate realism? (e.g. compare simulated verdict splits against known patterns or published mock-jury research.)
