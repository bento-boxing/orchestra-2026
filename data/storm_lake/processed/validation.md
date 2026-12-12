# Validation: synthetic jury pool, Storm Lake, Iowa

12,514 synthetic jury-eligible residents built from 7,492 Census microdata records, seed 42.

## 1. Matched to Census jury-pool totals (raking targets)

Synthetic counts vs. ACS 2020-2024 targets for citizens 18+. Differences come only from rounding to whole people.

**storm_lake** (6,195 residents)

| Dimension | Category | Census target | Synthetic | Diff |
|---|---|---|---|---|
| age_band | 18-29 | 1,918 | 1,909 | -9 |
| age_band | 30-44 | 1,437 | 1,432 | -5 |
| age_band | 45-64 | 1,601 | 1,581 | -20 |
| age_band | 65+ | 1,239 | 1,273 | +34 |
| sex | male | 2,927 | 2,928 | +1 |
| sex | female | 3,268 | 3,267 | -1 |
| eth3 | hispanic | 1,888 | 1,875 | -13 |
| eth3 | white_nh | 3,359 | 3,388 | +29 |
| eth3 | other | 948 | 932 | -16 |
| educ | less_than_9th | 629 | 627 | -2 |
| educ | 9th_12th_no_diploma | 477 | 475 | -2 |
| educ | high_school | 2,136 | 2,140 | +4 |
| educ | some_college | 1,164 | 1,167 | +3 |
| educ | associate | 618 | 618 | +0 |
| educ | bachelor | 736 | 741 | +5 |
| educ | graduate | 435 | 427 | -8 |

**rural_buena_vista** (6,319 residents)

| Dimension | Category | Census target | Synthetic | Diff |
|---|---|---|---|---|
| age_band | 18-29 | 987 | 1,012 | +25 |
| age_band | 30-44 | 1,265 | 1,258 | -7 |
| age_band | 45-64 | 2,143 | 2,122 | -21 |
| age_band | 65+ | 1,924 | 1,927 | +3 |
| sex | male | 3,301 | 3,294 | -7 |
| sex | female | 3,018 | 3,025 | +7 |
| eth3 | hispanic | 446 | 442 | -4 |
| eth3 | white_nh | 5,529 | 5,540 | +11 |
| eth3 | other | 344 | 337 | -7 |
| educ | less_than_9th | 135 | 132 | -3 |
| educ | 9th_12th_no_diploma | 325 | 335 | +10 |
| educ | high_school | 1,953 | 1,966 | +13 |
| educ | some_college | 1,296 | 1,317 | +21 |
| educ | associate | 945 | 939 | -6 |
| educ | bachelor | 1,168 | 1,148 | -20 |
| educ | graduate | 497 | 482 | -15 |

## 2. Not used in fitting: does it still line up?

| Check | Census / external | Synthetic | Note |
|---|---|---|---|
| Veterans, % of county jury pool | 5.0% | 6.7% | ACS B21001 (civilian 18+) over CVAP |
| Born in Iowa, % of county pool | 58.4% (all ages, all residents) | 65.3% | Different universe: ACS figure includes children and non-citizens |
| Naturalized citizens, % of pool | 11.7% | 9.3% | ACS B05003 |
| 2024 vote, two-party GOP share | 66.8% | 66.9% | Calibrated (target). Before calibration the model alone gave 63.2% |

## 3. What the pool looks like (sanity check for plausibility)

**Ethnicity by area**

| | asian_nh | black_nh | hispanic | other_nh | white_nh |
|---|---|---|---|---|---|
| rural_buena_vista | 0.7% | 0.9% | 7.0% | 3.7% | 87.7% |
| storm_lake | 2.4% | 3.4% | 30.3% | 9.3% | 54.7% |

**Party ID by area**

| | democrat | independent | republican |
|---|---|---|---|
| rural_buena_vista | 22.6% | 23.4% | 54.1% |
| storm_lake | 23.6% | 37.3% | 39.2% |

**Party ID by ethnicity**

| | democrat | independent | republican |
|---|---|---|---|
| asian_nh | 24.5% | 47.4% | 28.1% |
| black_nh | 59.7% | 30.6% | 9.7% |
| hispanic | 25.6% | 56.5% | 17.8% |
| other_nh | 28.0% | 42.7% | 29.3% |
| white_nh | 20.8% | 21.9% | 57.3% |

**gun_in_home by area**

| | no | yes |
|---|---|---|
| rural_buena_vista | 31.0% | 69.0% |
| storm_lake | 57.6% | 42.4% |

**death_penalty by area**

| | favor | oppose |
|---|---|---|
| rural_buena_vista | 77.7% | 22.3% |
| storm_lake | 68.0% | 32.0% |

**courts_harshness by area**

| | about_right | not_harsh_enough | too_harsh |
|---|---|---|---|
| rural_buena_vista | 25.1% | 65.5% | 9.4% |
| storm_lake | 25.9% | 60.0% | 14.1% |

**immigration_level by area**

| | increase | reduce | same |
|---|---|---|---|
| rural_buena_vista | 12.6% | 60.3% | 27.1% |
| storm_lake | 16.2% | 48.4% | 35.4% |

**police_force_ok by area**

| | no | yes |
|---|---|---|
| rural_buena_vista | 27.9% | 72.1% |
| storm_lake | 30.7% | 69.3% |

**afraid_at_night by area**

| | no | yes |
|---|---|---|
| rural_buena_vista | 72.0% | 28.0% |
| storm_lake | 64.0% | 36.0% |

**trust_in_people by area**

| | can_trust | cant_be_too_careful | depends |
|---|---|---|---|
| rural_buena_vista | 26.3% | 67.4% | 6.3% |
| storm_lake | 18.6% | 71.4% | 10.0% |

**religion by area**

| | catholic | none | other | protestant |
|---|---|---|---|---|
| rural_buena_vista | 15.9% | 20.5% | 4.0% | 59.7% |
| storm_lake | 19.0% | 28.0% | 7.7% | 45.3% |

**gun_in_home by party**

| | no | yes |
|---|---|---|
| democrat | 57.7% | 42.3% |
| independent | 57.7% | 42.3% |
| republican | 28.8% | 71.2% |

**immigration_level by party**

| | increase | reduce | same |
|---|---|---|---|
| democrat | 30.4% | 32.5% | 37.1% |
| independent | 14.7% | 40.3% | 45.0% |
| republican | 6.2% | 74.4% | 19.4% |

## 4. Case-relevant groups in the pool

| Group | Residents | % of pool |
|---|---|---|
| Lives alone | 2,120 | 16.9% |
| Age 65+ | 3,200 | 25.6% |
| Lives alone AND 65+ AND rural (Dale's profile) | 605 | 4.8% |
| Works in meatpacking | 1,002 | 8.0% |
| Hispanic, born in the US, age 18-29 (Mateo's profile) | 681 | 5.4% |
| Veteran | 836 | 6.7% |
| Gun in home | 6,984 | 55.8% |

## 5. Reproducibility

Same config + same raw files (sha256 in `raw/manifest.json`) + same seed -> byte-identical `residents.csv`. Change `seed` in the config to draw a different but statistically equivalent population.

