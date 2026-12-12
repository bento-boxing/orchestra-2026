# Data Dictionary: Synthetic Jury Pool (Buena Vista County, Iowa)

> Hand-off doc for graph modelling. Everything lives in `data/storm_lake/processed/`.
> How the data is built: [DATA_SOURCES.md](DATA_SOURCES.md). Checks: `data/storm_lake/processed/validation.md`.

## What this is

**12,514 synthetic residents**, one for every jury-eligible person (citizen, 18+) in Buena Vista County, Iowa. That is the county's whole jury pool. 6,195 live in Storm Lake and 6,319 in the rest of the county.

Each resident has:
- **Demographics and life circumstances** from Census microdata, weighted to match the county's real totals.
- **13 attitudes** (party, guns, death penalty, courts, police, immigration, trust, religion…) drawn from a model trained on the General Social Survey and calibrated to the county's 2024 vote.

No resident is a real person. Each is a statistical composite.

## Rebuild

```bash
uv sync
uv run python -m pipeline.fetch      config/storm_lake.toml   # download sources (cached)
uv run python -m pipeline.population config/storm_lake.toml   # build the pool (~3s)
uv run python -m pipeline.validate   config/storm_lake.toml   # write validation.md
```

The same seed (`config/storm_lake.toml`, `[population] seed = 42`) gives a byte-identical `residents.csv`.

---

## Files and keys

| File | Rows | Primary key | Foreign keys | What it is |
|---|---|---|---|---|
| `residents.csv` | 12,514 | `resident_id` | `area_id`, `template_id`, `segment_id`, `industry_code`, `occupation_code`, `birthplace_code`, `ancestry_code`, `home_language_code` | One row per synthetic jury-eligible resident. **The main table.** |
| `areas.csv` | 4 | `area_id` | `parent_id` → `area_id` | Geography hierarchy: Iowa → Buena Vista County → {Storm Lake, rest of county} |
| `segments.csv` | 608 | `segment_id` | | Demographic + party groups that share an attitude profile |
| `segment_attitudes.csv` | 21,280 | (`segment_id`, `attitude`, `category`) | `segment_id` | Probability of each attitude answer for each segment |
| `templates.csv` | 7,492 | `template_id` | | The Census microdata records residents were cloned from, with their raking weights. Provenance. |
| `lookups/industries.csv` | 213 | `code` | | Industry code → label, `sector` prefix (MFG, AGR, EDU…) |
| `lookups/occupations.csv` | 361 | `code` | | Occupation code → label, `group` prefix |
| `lookups/birthplaces.csv` | 80 | `code` | | US state or country of birth |
| `lookups/ancestries.csv` | 92 | `code` | | Ancestry (German, Norwegian, Mexican, Lao…) |
| `lookups/languages.csv` | 25 | `code` | | Language spoken at home (blank code = English only) |
| `big_five_effects.csv` | 155 | (`factor`, `level`, `trait`) | | Only with ANES: each covariate level's effect on each trait (1–7 points), `neutralised` = control only |
| `population_meta.json` | | | | Build metadata: seed, versions, calibration, input file hashes (+ `big_five` model summary with ANES) |

Lookup tables also carry a `residents` count column.

### Conventions
- **Codes are strings, zero-padded.** Keep them as strings: `birthplace_code` `019` is Iowa, not `19`.
- **Booleans** are `True` / `False`.
- **Blank** = not applicable. For example, `industry_code` is blank for people who haven't worked recently, and `year_of_entry_us` is blank for the US-born.
- **Snake_case categories** (`white_nh`, `not_harsh_enough`) are our own. **Title-case labels** (`MFG-Animal Slaughtering And Processing`) come straight from the Census.

---

## `residents.csv` columns

### Identity and links
| Column | Type | Example | Notes |
|---|---|---|---|
| `resident_id` | str | `BV-00001` | Stable for a given seed |
| `area_id` | str | `storm_lake` / `rural_buena_vista` | Where they live |
| `community` | str | `small_city_town` / `rural` | Community type used by the attitude model |
| `template_id` | str | `2024HU1385511-01` | Census microdata record this resident was cloned from. **Several residents share a template**: they are demographic twins with independently drawn attitudes, not the same household. |
| `segment_id` | str | `republican\|white_nh\|rural\|high_school\|65+\|midwest\|female` | Attitude segment. Join to `segments.csv` / `segment_attitudes.csv`. |

### Demographics (source: ACS PUMS 2020–2024, raked to ACS county/town totals)
| Column | Type | Values / notes |
|---|---|---|
| `age` | int | 18–95 (top-coded) |
| `age_band` | str | `18-29`, `30-44`, `45-64`, `65+` |
| `sex` | str | `male`, `female` |
| `ethnicity` | str | `white_nh`, `hispanic`, `black_nh`, `asian_nh`, `other_nh` (nh = not Hispanic) |
| `race_detail` | str | Census race label, e.g. `White alone`, `Asian alone` |
| `hispanic_origin` | str | e.g. `Mexican`, `Guatemalan`, `Not Spanish/Hispanic/Latino` |
| `citizenship` | str | `native_born`, `naturalized` |
| `born_in_us` | bool | |
| `born_in_state` | bool | Born in Iowa. The best proxy we have for a "generations-here local". |
| `birthplace_code`, `birthplace` | str | US state or country, e.g. `019` `Iowa/IA`, `303` `Mexico` |
| `year_of_entry_us` | int | Blank if US-born |
| `moved_in_last_year` | bool | Lived somewhere else a year ago |
| `ancestry_code`, `ancestry` | str | First reported ancestry |
| `home_language_code`, `home_language` | str | Blank code / `English only` if English |
| `english_ability` | str | `Very well`, `Well`, `Not well`, … or `Speaks only English` |

### Education, work, income
| Column | Type | Values / notes |
|---|---|---|
| `educ` | str | `less_than_9th`, `9th_12th_no_diploma`, `high_school`, `some_college`, `associate`, `bachelor`, `graduate` |
| `educ_detail` | str | Census label, e.g. `Master's degree` |
| `marital_status` | str | Census label |
| `employment_status` | str | e.g. `Civilian employed, at work`, `Not in labor force` |
| `class_of_worker` | str | Private / government / self-employed… |
| `industry_code`, `industry` | str | e.g. `1180` `MFG-Animal Slaughtering And Processing` |
| `occupation_code`, `occupation` | str | e.g. `4220` `CLN-Janitors And Building Cleaners` |
| `works_in_meatpacking` | bool | Works in the venue's key local industry (config `[economy] key_industry_codes`; Storm Lake: industry 1180, meatpacking). The name is kept for every venue. **1,002 residents.** |
| `works_in_agriculture` | bool | Industry sector AGR |
| `personal_income` | int | USD, survey-year dollars (not inflation-adjusted) |
| `veteran` | bool | Served on active duty in the past |
| `has_disability`, `hearing_difficulty` | bool | |

### Household (describes the template's household)
| Column | Type | Notes |
|---|---|---|
| `in_group_quarters` | bool | Dorms etc. (Buena Vista University students). Household fields blank. |
| `household_size` | int | |
| `lives_alone` | bool | |
| `children_in_household` | bool | Under 18 |
| `homeowner` | bool | |
| `lot_10_acres_plus` | bool | House on 10+ acres. Proxy for living on a farm or acreage. |
| `household_income` | int | USD |
| `relationship_to_householder` | str | Census label |

### Attitudes (source: General Social Survey 2022 + 2024, modelled; party calibrated to 2024 county vote)
Each value is **drawn** from the resident's segment probabilities (`segment_attitudes.csv`), so two residents in the same segment can differ.

| Column | Values | GSS question (paraphrased) |
|---|---|---|
| `party` | `republican`, `democrat`, `independent` | Party ID (leaners counted with party) |
| `ideology` | `conservative`, `moderate`, `liberal` | Self-placement |
| `gun_in_home` | `yes`, `no` | Gun in your home? |
| `gun_permit_law` | `favor`, `oppose` | Require a police permit to buy a gun? |
| `death_penalty` | `favor`, `oppose` | Death penalty for murder? |
| `courts_harshness` | `too_harsh`, `not_harsh_enough`, `about_right` | Do local courts deal with criminals too harshly? |
| `police_force_ok` | `yes`, `no` | Ever approve of a police officer striking a citizen? |
| `afraid_at_night` | `yes`, `no` | Afraid to walk alone at night nearby? |
| `trust_in_people` | `can_trust`, `cant_be_too_careful`, `depends` | Can most people be trusted? |
| `immigration_level` | `increase`, `same`, `reduce` | Immigration should be increased or reduced? |
| `confidence_supreme_court` | `great_deal`, `only_some`, `hardly_any` | Confidence in the Supreme Court |
| `religious_attendance` | `weekly_plus`, `sometimes`, `rarely_never` | How often attend services |
| `religion` | `protestant`, `catholic`, `none`, `other` | Religious preference |

How the model works:
- Each attitude is estimated by demographic cell, with small cells shrunk toward broader ones (partial pooling, `prior_strength = 20`).
- Every attitude except party is **conditioned on party**. So calibrating party to the 66.8% Republican two-party vote carries through to guns, immigration and the rest.

### Big Five personality (optional; source: ANES 2012 + 2016 TIPI, modelled)
**Only present if the ANES files were in `data/anes/raw/` when the pool was built** (see README). Without them these columns don't exist and the engine uses its rule-based personality.

| Column | Type | Values |
|---|---|---|
| `big5_openness` | float | 1–7 (TIPI scale, 2 decimals): curious, open to new ideas |
| `big5_conscientiousness` | float | 1–7: organised, dependable |
| `big5_extraversion` | float | 1–7: outgoing, talkative, assertive |
| `big5_agreeableness` | float | 1–7: warm, cooperative |
| `big5_neuroticism` | float | 1–7: worries, easily upset (= 8 − TIPI Emotional Stability) |
| `big5_<trait>_pct` | int | 0–100: percentile of the score among US adults (weighted ANES). The engine reads only these. |

How the model works (`pipeline/anes.py`, details in DATA_SOURCES.md step 7):
- Each ANES trait = mean of its two TIPI items (one reverse-scored). National means (1–7): O 4.89, C 5.63, E 4.16, A 5.12, N 3.10.
- Weighted regression of the five traits on age band, education, party, ideology and Midwest, shrunk with `prior_strength`. Sex, race/ethnicity, survey mode and year are controls only: they never move a resident's scores.
- Each resident's five scores are **drawn together** (mean + correlated residual), so two residents with the same demographics differ, and the traits keep their real correlations (e.g. Neuroticism vs. Conscientiousness ≈ −0.35).
- In the engine: `assertiveness` = Extraversion percentile; `persuadability` = 100·Φ((z_A − z_O)/√2) (agreeable and less open → more persuadable; an assumption). The persona text describes each trait in plain words (low ≤ 30th percentile, high ≥ 70th).

---

## Other tables

### `areas.csv`
`area_id, name, level (state|county|town|county_remainder), parent_id, acs_geoid, jury_pool_size, synthetic_residents`

### `segments.csv`
`segment_id, party, ethnicity, community, educ, age_band, midwest, sex, residents`
- `educ` here uses the **GSS** categories: `less_than_hs`, `high_school` (includes some college), `associate`, `bachelor`, `graduate`.
- `ethnicity` here folds `asian_nh` into `other_nh`, because GSS has no separate Asian category.

### `segment_attitudes.csv`
`segment_id, attitude, category, probability`
Long format. Probabilities sum to 1 per (`segment_id`, `attitude`).

### `templates.csv`
Same demographic columns as residents, plus:
- `pums_serialno`: Census household serial. Templates with the same serial **were real members of the same household** in the survey.
- `pums_weight`: original Census weight.
- `survey_year`: 2020–2024.
- `weight_storm_lake`, `weight_rural_buena_vista`: raked weights, i.e. how many residents each template represents in each area.

---

## Suggested graph shape (starting point, yours to change)

```
(:Area {area_id, name, level})-[:PART_OF]->(:Area)
(:Resident {resident_id, age, sex, ...})-[:LIVES_IN]->(:Area)
(:Resident)-[:BORN_IN]->(:Birthplace {code, label})
(:Resident)-[:WORKS_IN]->(:Industry {code, label, sector})
(:Resident)-[:HAS_OCCUPATION]->(:Occupation {code, label})
(:Resident)-[:HAS_ANCESTRY]->(:Ancestry {code, label})
(:Resident)-[:SPEAKS]->(:Language {code, label})
(:Resident)-[:IN_SEGMENT]->(:Segment {segment_id, party, ...})
(:Segment)-[:LIKELY {probability}]->(:AttitudeValue {attitude, category})
(:Resident)-[:HOLDS]->(:AttitudeValue)                   // the sampled answer
(:Resident)-[:CLONED_FROM]->(:Template)-[:SAME_HOUSEHOLD_AS]->(:Template)   // provenance
```

**Where the simulation plugs in later** (argument IDs from [CASE_FILE.md](CASE_FILE.md)):
```
(:Case {id:"night_knock"})-[:HAS_ARGUMENT]->(:Argument {id:"P1", side:"prosecution"})
(:Jury {run_id, seed})-[:TRIED]->(:Case)
(:Resident)-[:SEATED_ON {seat}]->(:Jury)
(:Resident)-[:LEANING {round, score, confidence}]->(:Jury)
(:Argument)-[:SHIFTED {run_id, delta}]->(:Resident)
(:Resident)-[:PERSUADED {run_id, round}]->(:Resident)   // who changed whose mind
```
This is the payoff of a graph: queries like *"which argument moved rural, 65+, gun-owning Republicans the most, and who persuaded them in deliberation?"*

---

## Known limitations

- **Microdata comes from 10 counties**, not just Buena Vista, raked to county totals. Combinations of traits reflect NW Iowa as a region.
- **Attitudes are national survey patterns**, adjusted for demographics, community type and local vote. This is not a Storm Lake survey.
- **Religion looks low on Catholics** (Hispanic residents ~32% Catholic). Calibrating to the US Religion Census is a planned improvement.
- **Veterans run slightly high** (6.7% vs. ~5.0% in Census), because the wider region is older.
- **Party calibration uses one county-wide vote total**; the town vs. rural split comes only from demographics. Precinct results would sharpen it.
- **Eligibility, not attendance.** Real summons lists come from voter and driver's-licence records, and exemptions and no-shows change who actually serves.
- **Big Five personality** (if built) is a national model from a two-item-per-trait inventory asked in 2012/2016. Demographics explain only 3–8% of each trait, so most of a resident's personality is a random (seeded) draw.
- **Limited English.** 726 residents speak English "not well" or "not at all". They are citizens and in the pool, but a real court would likely excuse many of them. The persona/jury step can filter on `english_ability`.
