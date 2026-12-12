# Venue Data Engine: Sources & Stitching Plan

> How we turn public data about a real place into a jury pool of synthetic personas. Everything here is public, free, needs no API key, and is pulled by one command.

## TL;DR

```bash
uv sync
uv run python -m pipeline.fetch    config/storm_lake.toml   # download all sources (~30s)
uv run python -m pipeline.snapshot config/storm_lake.toml   # headline numbers
uv run python -m pipeline.population config/storm_lake.toml # build 12,514-resident jury pool
uv run python -m pipeline.validate config/storm_lake.toml   # check it against the Census
```

Output tables are documented in [DATA_DICTIONARY.md](DATA_DICTIONARY.md).

- **New venue = new config file.** Change the state, county and place codes in `config/*.toml` and rerun. Nothing is hard-coded to Storm Lake.
- **Reproducible.** Every downloaded file is logged in `data/<venue>/raw/manifest.json` with its URL, timestamp, size and sha256. Re-runs reuse the cache; pass `--refresh` to re-download.
- **Output so far:** `data/storm_lake/processed/snapshot.md`, with the headline numbers below.

---

## 1. The headline numbers (already computed)

| | Storm Lake (town) | Buena Vista County | Iowa |
|---|---|---|---|
| Population | 11,428 | 20,753 | 3.2M |
| Hispanic, % of population | **43.5%** | 29.4% | 7.3% |
| Hispanic, % of **jury pool** (citizens 18+) | **30.5%** | **18.7%** | 4.4% |
| Adults who are **not citizens** (can't serve) | 25.8% | 17.9% | 3.8% |
| Foreign-born | 30.3% | 21.3% | 5.9% |
| Born in Iowa | 46.7% | 58.4% | 69.6% |
| Workers in manufacturing | 42.3% | 32.4% | 14.7% |
| Speak a language other than English at home | 53.3% | 36.5% | 9.1% |
| 2024 presidential vote (county) | | 66.0% R / 32.8% D | |

Other facts the data surfaces:
- **Two worlds in one county.** Top ancestries are German, Irish, English, Swedish and Norwegian. Top countries of birth are Mexico, Laos, Cuba, Thailand, Burma and Micronesia.
- **Arrival waves.** Foreign-born residents of the town arrived steadily: about 680 before 1990, 670 in the 1990s, 1,120 in the 2000s and 1,000 since 2010.
- **A plant town.** About 41% of private-sector jobs in the county are in manufacturing (BLS). Meat-processing businesses are **12.6×** more concentrated than the US average.
- **County trending right.** Republican share rose from 59.8% (2016) to 61.9% (2020) to 66.0% (2024).

**Pitch line:** *"Storm Lake is 43% Hispanic. Its jury pool is 19% Hispanic, because the pool is drawn county-wide and a quarter of the town's adults aren't citizens. A lawyer who pictures 'the town' is picturing the wrong jury."*

---

## 2. Sources

### Fetched by the pipeline (`pipeline/fetch.py`)

| # | Source | What it gives us | Level | Role in the engine |
|---|---|---|---|---|
| 1 | **Census tract↔PUMA relationship files** (2010, 2020) | Which microdata area (PUMA) contains our county | Tract | Geography lookup. Buena Vista is in PUMA 01900 (10 NW Iowa counties). |
| 2 | **ACS 5-year tables 2020–2024** (20 tables, via Census Reporter's keyless API) | Counts: age, sex, race/ethnicity, **citizenship (who's jury-eligible)**, place of birth, arrival year, countries of origin, ancestry, education, industry, occupation, language, veterans, living alone, income, tenure | State / county / town | **Targets.** The totals our synthetic population must match. |
| 3 | **ACS PUMS 2020–2024** (person + household microdata) | ~9,900 real anonymised person records from the PUMA, each with age, sex, race, Hispanic origin, citizenship, birthplace, year of entry, education, industry, occupation, income, language, military service, household | PUMA (≈10 counties) | **Backbone.** Realistic combinations of traits (e.g. a 52-year-old naturalised Lao-born meatpacking supervisor). |
| 4 | **County presidential results** 2016/2020/2024 | Vote shares | County | **Calibration** of party ID and political attitudes. |
| 5 | **BLS QCEW 2024** | Jobs and establishments by industry | County + state | Context: the plant economy. Validates the industry mix. |
| 6 | **General Social Survey (GSS) 2022 + 2024** | ~8,100 respondents nationally with demographics **and attitudes**: gun ownership, gun laws, courts too harsh/lenient, capital punishment, confidence in courts, police use of force, fear of crime, trust in people, immigration views, party, ideology, religion. Includes **community size** (small city / town / open country) and **region** (Midwest). | National, individual | **Attitude model.** Learns how attitudes vary by demographic, applied to our synthetic people. |

| 7 | **ANES Time Series 2016 (+ 2012)**: *optional, manual download* | The Ten-Item Personality Inventory (TIPI; Gosling et al. 2003), the only Big Five measure in a large US probability sample with party and ideology. ~8,700 usable respondents (2012: 5,283, 2016: 3,404). Not in 2020/2024. | National, individual | **Big Five personality model** (step 7). Needs a free ANES account; terms forbid redistribution, so `fetch --only anes` only hashes files you put in `data/anes/raw/` (see README). |

### Not fetched yet (nice-to-have or manual)

| Source | What it adds | Why not yet |
|---|---|---|
| **Iowa SOS voter registration by county** | Party registration counts (R/D/No party) | Monthly PDFs. Easy to hand-enter one row. |
| **Iowa precinct results** | Town vs. rural vote split (Storm Lake wards vs. townships) | Needs scraping. Would sharpen in-town vs. rural politics. |
| **US Religion Census 2020** (county) | Catholic vs. Lutheran vs. other adherents | Download needs manual step. GSS covers religion at the individual level. |
| **Cooperative Election Study (CES)** | 60k respondents with county identifiers + gun/immigration/police attitudes | Large file. A stronger attitude source than GSS if we have time. |
| **ANES attitudes / Pew** | More attitude data (ANES is already used for Big Five, step 7) | Need registration or login. |
| **LEHD LODES** | Who commutes into the county to work | Nice for the "outsiders" narrative, not needed for personas. |
| **RAND state firearm ownership estimates** | State-level gun ownership for calibration | Single number. Can hand-enter. |
| **Census decennial 1990–2020** | "How the town changed" chart | Needs a free Census API key. |

---

## 3. How we stitch it together

This is the "engine". Each step is a well-established technique; what we've built is the pipeline that chains them for any venue.

```
 ┌─────────────────────┐   ┌───────────────────────┐   ┌──────────────────────┐
 │ ACS PUMS microdata  │   │ ACS county/town tables│   │ GSS attitude survey  │
 │ (real joint traits) │   │ (true local totals)   │   │ (attitudes by group) │
 └─────────┬───────────┘   └──────────┬────────────┘   └──────────┬───────────┘
           │ 1. filter to jury-eligible│                           │
           ▼                           ▼                           │
   ┌─────────────────────────────────────────┐                     │
   │ 2. RAKE weights so PUMA records match   │                     │
   │    county jury-pool totals (age, sex,   │                     │
   │    Hispanic, education, born-in-Iowa)   │                     │
   └─────────────────┬───────────────────────┘                     │
                     ▼                                             │
   ┌─────────────────────────────────────────┐                     │
   │ 3. Assign home: in town vs. rural       │                     │
   │    (town vs. county table ratios)       │                     │
   └─────────────────┬───────────────────────┘                     │
                     ▼                                             ▼
   ┌─────────────────────────────────────────────────────────────────────┐
   │ 4. IMPUTE attitudes: model P(attitude | age, sex, race, education,  │
   │    Midwest, town size) on GSS → sample for each synthetic person    │
   └─────────────────┬───────────────────────────────────────────────────┘
                     ▼
   ┌─────────────────────────────────────────┐   ┌───────────────────────┐
   │ 5. CALIBRATE party ID / ideology so the │◄──│ County election result│
   │    population reproduces 66/33 vote     │   └───────────────────────┘
   └─────────────────┬───────────────────────┘
                     ▼
   ┌─────────────────────────────────────────┐
   │ 6. SAMPLE persona pool (seeded)         │
   │ 7. LLM writes a backstory from the      │
   │    structured attributes (seeded)       │
   └─────────────────┬───────────────────────┘
                     ▼
            personas.jsonl  →  jury sampler (12 per trial)
```

### Step by step

1. **Filter to the jury-eligible population.** Use PUMS adults (`AGEP ≥ 18`) who are citizens (`CIT ≠ 5`), excluding people living in institutions. This mirrors Iowa's rule of citizen, 18+, county resident.

2. **Rake (iterative proportional fitting).** PUMS records come from 10 counties, so their weights are adjusted until the weighted totals match **Buena Vista County's** jury-pool totals:
   - age bands (`B29001`: 18–29 / 30–44 / 45–64 / 65+)
   - sex and citizenship (`B05003`)
   - Hispanic and White non-Hispanic citizens (`B05003I`, `B05003H`)
   - education (`B29002`)
   - optionally born in Iowa vs. elsewhere (`B05002`)

   The result keeps realistic *combinations* from the microdata with correct *totals* for the county.

3. **In town vs. rural.** The town holds about 49% of the county's jury pool, with very different composition (30.5% vs. 18.7% Hispanic). Assign each person a home location with probabilities derived from town vs. county tables, conditioned on ethnicity, age and industry. Rural also correlates with GSS town size (`xnorcsiz` 9–10 = open country / small places).

4. **Attitude imputation** (a lightweight version of **MRP**, multilevel regression and poststratification):
   - For each attitude (`owngun`, `gunlaw`, `courts`, `cappun`, `polhitok`, `fear`, `trust`, `letin1a`, `conjudge`, `partyid`, `polviews`, `attend`), estimate probabilities by demographic cell: age band × sex × race/Hispanic × education × Midwest × community size.
   - Use partial pooling (shrink sparse cells toward coarser cells) so tiny groups don't produce wild estimates.
   - Sample each person's attitudes from their cell's probabilities.

5. **Calibrate to local politics.** National survey data shows how attitudes vary by demographics, but not that this county voted 66% R. Shift the party/ideology model's baseline (a logit offset) until the synthetic population's implied vote matches the county result, and shift correlated attitudes (guns, immigration) through their correlation with party.

6. **Sample the persona pool** (e.g. 500–1,000 people) with a fixed random seed. Every persona carries a `source_trace`: which PUMS record it came from, its weight, and the attitude cell used.

7. **Big Five personality (optional, `pipeline/anes.py`).** If the ANES files are present:
   - Score the TIPI: ANES codes each item 1 ("extremely poorly") to 7 ("extremely well"); the reverse-keyed item of each pair becomes 8 − x; trait = mean of the pair. Negative ANES missing codes are dropped. We store Neuroticism (the opposite of TIPI's Emotional Stability).
   - Fit the five traits jointly: weighted (ANES post-election weights) linear regression on one-hot main effects for age band, education, party, ideology and Midwest, with a ridge penalty of `prior_strength` respondents on every level (partial pooling toward the overall mean). Sex, race/ethnicity, interview mode and survey year are fitted as controls and then held at their national average, so they never shift a resident's personality (the persona hard rule). Iowa alone is far too small; Midwest is the regional term.
   - Draw each resident's five scores together: fitted mean + multivariate-normal residual with the fitted 5×5 residual covariance, clipped to 1–7, on its own seeded random stream (steps 1–6 are unchanged). Also store each score's percentile among US adults.
   - Demographics explain little personality (R² ≈ 3–8% per trait), which is expected: most of the variation is the within-person draw.
   - Without the files this step is skipped and every output is byte-identical to before.

8. **LLM backstory.** Turn the structured row into a short first-person life story, with occupation, family, how long they've lived here, and experiences with police, guns and courts. The structured attributes are **ground truth**: the LLM may elaborate, not contradict.

### PUMS variables that give us the "locals vs. newcomers" axis
| Variable | Meaning | Use |
|---|---|---|
| `POBP` | Place of birth (19 = Iowa) | Born-and-raised local vs. moved here |
| `NATIVITY`, `CIT`, `YOEP` | Native/foreign-born, citizenship, year of entry | Naturalised immigrants; how long in the US |
| `MIGSP` / `MIG` | Where they lived a year ago | Recent arrivals |
| `ANC1P` | Ancestry (German, Norwegian, Mexican, Lao…) | Persona flavour |
| `INDP`, `OCCP` | Industry (1180 = meatpacking), occupation | Plant worker vs. farmer vs. teacher |
| `MIL` | Military service | Veterans |
| `LANP`, `ENG` | Language at home, English ability | Realism, and the English requirement for jurors |

---

## 4. "This is already done, at different levels"

Each step is standard practice somewhere; the novelty is chaining them per venue and feeding the result into multi-agent deliberation.

| Level | Who does it today | What they do |
|---|---|---|
| **Synthetic populations** | Transportation planners, epidemiologists, the Census Bureau itself | Build synthetic people that match census totals (IPF/raking on PUMS) to model traffic, pandemics and survey weights. |
| **MRP / small-area estimation** | Pollsters and political scientists | Estimate opinion in small areas from national surveys plus local demographics. |
| **Jury research** | Trial and jury consultants | Community attitude surveys, change-of-venue surveys, mock juries and focus groups with real locals. Slow and expensive, done a few times per case. |
| **LLM "silicon samples"** | Academic research (e.g. *Out of One, Many*, Argyle et al. 2023; *Generative Agent Simulations of 1,000 People*, Park et al. 2024) | Show that LLMs conditioned on demographic and attitude profiles can reproduce human survey response patterns. |

**Our claim:** we chain census → synthetic population → attitude model → LLM jurors → deliberation, automatically, for any US county, from a single config file.

---

## 5. Caveats (say them before a judge does)

- **ACS margins of error.** Town-level estimates have real uncertainty. For example, CVAP 12,514 ± 381 for the county.
- **PUMA ≠ county.** Microdata covers 10 counties. Raking fixes the totals, but combinations still reflect the wider region.
- **Attitudes are national patterns, locally calibrated.** GSS is a national sample (~1,800 Midwest respondents across 2022 and 2024), not a Storm Lake survey. A real product would add a local survey.
- **Jury-pool reality.** Real pools come from voter and DMV lists, and exemptions and no-shows skew who actually serves. We model eligibility, not turnout.
- **No real people.** Personas are statistical composites. Nothing identifies or profiles real residents or real venire members.
- **Big Five is national, self-reported and short.** The TIPI has two items per trait (low reliability), was asked in 2012/2016, and is applied to 2020–2024 residents. `persuadability` from Agreeableness and low Openness is our assumption, not a validated scale.
- **Stereotype check.** If simulated jurors vote along demographic lines exactly as the table predicts, the personas are too thin. We should measure **within-group variance**, not just between-group differences.

---

## 6. Files

```
config/storm_lake.toml           venue config (codes, years)
pipeline/config.py               config loader
pipeline/fetch.py                downloads every source + manifest
pipeline/snapshot.py             headline numbers (town vs county vs state)
pipeline/population.py           steps 1-5: filter, rake, home location, attitudes, calibration
pipeline/anes.py                 step 7 (optional): Big Five from ANES TIPI
data/anes/raw/                   ANES files you download yourself (git-ignored, not redistributable)
pipeline/validate.py             checks the pool against Census totals -> validation.md
data/storm_lake/raw/             raw downloads + manifest.json + GSS codebooks + PUMS dictionary
data/storm_lake/processed/       residents, segments, attitudes, areas, templates, lookups/
```

Step 3 is implemented by raking **separately** to Storm Lake's totals and to the rest-of-county totals (county minus town), rather than by assigning locations afterwards.

**Next build step:** `pipeline/personas.py` (steps 6–7: sample personas, LLM backstories).
