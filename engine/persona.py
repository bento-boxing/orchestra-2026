"""Juror personas built from the synthetic jury pool (residents.csv).

Each resident gets:
- `excluded_reason`: "limited_english" if they speak English "Not well" or "Not at all".
  They stay in the pool data but are skipped at the jury draw.
- two 0-100 personality scores, `persuadability` and `assertiveness`, deterministic per
  resident (same resident, same values, every run). If residents.csv has the optional
  Big Five columns (pipeline/anes.py, fitted on ANES), both are derived from them and the
  persona text describes the five traits; otherwise they come from the rules below;
- `persona_text`: a second-person, plain-facts description used as the juror's system
  prompt. It describes the person only, never the case (see CASE_FILE.md §11).

The residents path comes from the argument, else the `RESIDENTS_CSV` env var, else the
venue's `data/<venue>/processed/residents.csv` (venue config: `JURY_CONFIG`, default
`config/storm_lake.toml`). Place names in the persona text (town, county, state) and the
key-industry workplace come from the same venue config.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
from dataclasses import dataclass, fields
from pathlib import Path
from statistics import NormalDist

import pandas as pd

from pipeline.config import Venue
from pipeline.config import current as current_venue

REPO_ROOT = Path(__file__).resolve().parent.parent
RESIDENTS_ENV_VAR = "RESIDENTS_CSV"

# ---------------------------------------------------------------------------
# Personality rules.
#
# These are HEURISTICS chosen to give jurors varied, explainable temperaments. They are
# not validated psychological measures. Every score starts at BASE_SCORE, gets the
# adjustments below, then stable per-resident noise in [-NOISE, +NOISE], then is
# clamped to 0..100.
#
# HARD RULE: race/ethnicity, Hispanic origin, ancestry, birthplace, home language and
# sex never influence either score. (English ability may, as listed below.)
# ---------------------------------------------------------------------------

BASE_SCORE = 50
NOISE = 15
NOISE_SALT = "orchestra-2026/persona/v1"

# (resident field, value) -> adjustment
PERSUADABILITY_RULES: dict[tuple[str, str], int] = {
    ("ideology", "moderate"): +10,
    ("ideology", "conservative"): -10,
    ("ideology", "liberal"): -10,
    ("party", "independent"): +10,
    ("trust_in_people", "cant_be_too_careful"): -5,
    ("trust_in_people", "can_trust"): +5,
}

# Census occupation group prefixes for jobs that involve speaking to, leading or
# persuading people: managers, teachers, sales, legal, business operations, and
# community/social service (clergy, counsellors, social workers).
SPEAKING_LEADING_GROUPS = frozenset({"MGR", "EDU", "SAL", "LGL", "BUS", "CMS"})
# First-line supervisors in any group also lead people.
SUPERVISOR_MARKER = "First-Line Supervisors"

ASSERTIVENESS_RULES: dict[str, int] = {
    # Only for people currently employed; retired / not working: no change.
    "speaking_or_leading_job": +10,
    # educ in DEGREE_EDUC
    "bachelor_or_graduate": +5,
    # english_ability == "Well": speaks English, but not "very well"
    "english_well_not_very_well": -10,
}
DEGREE_EDUC = frozenset({"bachelor", "graduate"})

# Personality bands used in the persona text: low < BAND_LOW_MAX < mid <= BAND_MID_MAX < high
BAND_LOW_MAX = 40
BAND_MID_MAX = 59

# ---------------------------------------------------------------------------
# Big Five (OCEAN), used instead of the rules above when residents.csv has the
# big5_*_pct columns (0-100 percentile among US adults; see pipeline/anes.py).
#
# - assertiveness = the Extraversion percentile (assertiveness is a facet of Extraversion).
# - persuadability: the TIPI has no such scale. ASSUMPTION (simple, not a validated
#   measure): agreeable people go along with others more, and low-Openness people defer
#   more to social pressure, so persuadability = 100 * Phi((zA - zO) / sqrt(2)), where
#   zA, zO are the normal scores of the Agreeableness and Openness percentiles. With
#   independent traits this is again a 0-100 percentile, equal weight on both.
# The hard rule above still holds: the ANES model gives race/ethnicity and sex no
# influence on a resident's scores (they are fitted as controls, then neutralised).
# ---------------------------------------------------------------------------

BIG_FIVE_TRAITS = ("openness", "conscientiousness", "extraversion", "agreeableness", "neuroticism")
# Trait bands in the persona text, on the percentile: low <= 30 < mid < 70 <= high
TRAIT_BAND_LOW_MAX = 30
TRAIT_BAND_HIGH_MIN = 70

LIMITED_ENGLISH = frozenset({"Not well", "Not at all"})
EXCLUDED_LIMITED_ENGLISH = "limited_english"

EMPLOYED_STATUSES = frozenset(
    {
        "Civilian employed, at work",
        "Civilian employed, with a job but not at work",
        "Armed forces, at work",
    }
)
NOT_IN_LABOR_FORCE = "Not in labor force"
UNEMPLOYED = "Unemployed"
RETIREMENT_AGE = 62  # "not in labor force" at or above this age is described as retired


@dataclass(frozen=True)
class Resident:
    """One jury-eligible synthetic resident (a row of residents.csv)."""

    resident_id: str
    area_id: str
    age: int
    sex: str
    ethnicity: str
    race_detail: str
    hispanic_origin: str
    citizenship: str
    born_in_us: bool
    born_in_state: bool
    birthplace: str
    year_of_entry_us: int | None
    ancestry: str
    home_language: str
    english_ability: str
    educ: str
    educ_detail: str
    marital_status: str
    employment_status: str
    class_of_worker: str
    industry: str
    occupation: str
    works_in_meatpacking: bool
    works_in_agriculture: bool
    veteran: bool
    in_group_quarters: bool
    lives_alone: bool
    children_in_household: bool
    homeowner: bool
    lot_10_acres_plus: bool
    relationship_to_householder: str
    party: str
    ideology: str
    gun_in_home: str
    gun_permit_law: str
    death_penalty: str
    courts_harshness: str
    police_force_ok: str
    afraid_at_night: str
    trust_in_people: str
    immigration_level: str
    confidence_supreme_court: str
    religious_attendance: str
    religion: str
    # Optional Big Five percentiles (0-100); None when residents.csv has no Big Five columns.
    big5_openness_pct: int | None = None
    big5_conscientiousness_pct: int | None = None
    big5_extraversion_pct: int | None = None
    big5_agreeableness_pct: int | None = None
    big5_neuroticism_pct: int | None = None


@dataclass(frozen=True)
class Persona:
    """What the jury engine needs for one juror."""

    resident_id: str
    text: str
    persuadability: int
    assertiveness: int
    excluded_reason: str | None


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def default_residents_path() -> Path:
    """$RESIDENTS_CSV, else the current venue's residents.csv."""
    return Path(os.environ.get(RESIDENTS_ENV_VAR, "").strip() or current_venue().residents_csv)


def _resolve_path(path: str | os.PathLike[str] | None) -> Path:
    raw = Path(path) if path is not None else default_residents_path()
    if raw.is_absolute() or raw.exists():
        return raw
    return REPO_ROOT / raw  # relative paths also work when run from outside the repo root


def _parse_bool(value: str, column: str) -> bool:
    if value == "True":
        return True
    if value in ("False", ""):  # blank = not applicable (e.g. group quarters)
        return False
    raise ValueError(f"{column}: expected True/False, got {value!r}")


def _parse_int(value: str) -> int | None:
    return int(value) if value != "" else None


_FIELD_TYPES = {f.name: f.type for f in fields(Resident)}
_OPTIONAL_FIELDS = frozenset(f"big5_{t}_pct" for t in BIG_FIVE_TRAITS)


def _resident_from_row(row: dict[str, str]) -> Resident:
    values: dict[str, object] = {}
    for name, type_ in _FIELD_TYPES.items():
        if name in _OPTIONAL_FIELDS and name not in row:
            continue  # older residents.csv without Big Five: keep the default (None)
        raw = row[name]
        if type_ == "bool":
            values[name] = _parse_bool(raw, name)
        elif type_ == "int":
            parsed = _parse_int(raw)
            if parsed is None:
                raise ValueError(f"{row['resident_id']}: {name} is blank")
            values[name] = parsed
        elif type_ == "int | None":
            values[name] = _parse_int(raw)
        else:
            values[name] = raw
    return Resident(**values)  # type: ignore[arg-type]


def load_residents(path: str | os.PathLike[str] | None = None) -> list[Resident]:
    """Load all residents from `path`, else $RESIDENTS_CSV, else the venue's pool."""
    df = pd.read_csv(_resolve_path(path), dtype=str, keep_default_na=False)
    return [_resident_from_row(row) for row in df.to_dict("records")]


# ---------------------------------------------------------------------------
# Exclusion and personality scores
# ---------------------------------------------------------------------------


def excluded_reason(resident: Resident) -> str | None:
    """"limited_english" if the resident speaks English not well or not at all, else None."""
    if resident.english_ability in LIMITED_ENGLISH:
        return EXCLUDED_LIMITED_ENGLISH
    return None


def _noise(resident_id: str, trait: str) -> int:
    """Stable integer in [-NOISE, +NOISE] from a salted SHA-256 of the resident id."""
    digest = hashlib.sha256(f"{NOISE_SALT}:{trait}:{resident_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") % (2 * NOISE + 1) - NOISE


def _clamp(score: int) -> int:
    return max(0, min(100, score))


def _is_employed(resident: Resident) -> bool:
    return resident.employment_status in EMPLOYED_STATUSES


def has_speaking_or_leading_job(resident: Resident) -> bool:
    """Currently employed in a speaking/leading occupation group, or as a supervisor."""
    if not _is_employed(resident) or "-" not in resident.occupation:
        return False
    group = resident.occupation.split("-", 1)[0]
    return group in SPEAKING_LEADING_GROUPS or SUPERVISOR_MARKER in resident.occupation


def persuadability_adjustment(resident: Resident) -> int:
    """Sum of PERSUADABILITY_RULES that apply (before noise)."""
    return sum(
        delta
        for (field, value), delta in PERSUADABILITY_RULES.items()
        if getattr(resident, field) == value
    )


def assertiveness_adjustment(resident: Resident) -> int:
    """Sum of ASSERTIVENESS_RULES that apply (before noise)."""
    total = 0
    if has_speaking_or_leading_job(resident):
        total += ASSERTIVENESS_RULES["speaking_or_leading_job"]
    if resident.educ in DEGREE_EDUC:
        total += ASSERTIVENESS_RULES["bachelor_or_graduate"]
    if resident.english_ability == "Well":
        total += ASSERTIVENESS_RULES["english_well_not_very_well"]
    return total


def big_five(resident: Resident) -> dict[str, int] | None:
    """{trait: percentile 0-100} if the resident has all five Big Five scores, else None."""
    values = {t: getattr(resident, f"big5_{t}_pct") for t in BIG_FIVE_TRAITS}
    if any(v is None for v in values.values()):
        return None
    return values


def _normal_score(percentile: int) -> float:
    return NormalDist().inv_cdf(min(max(percentile, 1), 99) / 100)


def persuadability_from_big_five(agreeableness_pct: int, openness_pct: int) -> int:
    """ASSUMPTION (see top of module): high Agreeableness and low Openness -> persuadable."""
    z = (_normal_score(agreeableness_pct) - _normal_score(openness_pct)) / math.sqrt(2)
    return _clamp(round(100 * NormalDist().cdf(z)))


def persuadability(resident: Resident) -> int:
    """0-100: how readily this juror changes their mind. Deterministic per resident."""
    b5 = big_five(resident)
    if b5 is not None:
        return persuadability_from_big_five(b5["agreeableness"], b5["openness"])
    return _clamp(BASE_SCORE + persuadability_adjustment(resident) + _noise(resident.resident_id, "persuadability"))


def assertiveness(resident: Resident) -> int:
    """0-100: how readily this juror speaks up and pushes a view. Deterministic per resident."""
    b5 = big_five(resident)
    if b5 is not None:
        return _clamp(b5["extraversion"])  # assertiveness is a facet of Extraversion
    return _clamp(BASE_SCORE + assertiveness_adjustment(resident) + _noise(resident.resident_id, "assertiveness"))


def band(score: int) -> str:
    """"low", "mid" or "high"."""
    if score <= BAND_LOW_MAX:
        return "low"
    if score <= BAND_MID_MAX:
        return "mid"
    return "high"


# ---------------------------------------------------------------------------
# Persona text
# ---------------------------------------------------------------------------

_HISPANIC_ORIGIN_WORDS = {
    "Puerto Rican": "Puerto Rican",
    "Spaniard": "Spanish-American",
}
_NO_SPECIFIC_ANCESTRY = frozenset(
    {
        "Not reported", "Uncodable entries", "American", "White", "European", "Mixture",
        "United States", "Other responses", "North American", "Black", "Hispanic", "Latino",
        "Indian", "Western European", "Northern European", "Eastern European", "Germanic",
        "Other Pacific",
    }
)
_ANCESTRY_WORDS = {
    "Scotch Irish": "Scots-Irish",
    "Mexican State": "Mexican",
    "Mexicano": "Mexican",
    "Mexican American": "Mexican",
    "African American": "African-American",
}
_OTHER_RACE_WORDS = {
    "Two or More Races": "multiracial",
    "Native Hawaiian and Other Pacific Islander alone": "Pacific Islander",
    "American Indian alone": "Native American",
}
_BIRTHPLACE_WORDS = {
    "Tunisia, Western Sahara, South Sudan": "Africa",
    "Democratic Republic of the Congo": "the Democratic Republic of the Congo",
}

_EDUCATION = {
    "less_than_9th": "You left school before ninth grade.",
    "9th_12th_no_diploma": "You went to high school but did not finish.",
    "high_school": "You finished high school.",
    "some_college": "You took some college courses but did not finish a degree.",
    "associate": "You have an associate's degree.",
    "bachelor": "You have a bachelor's degree.",
    "graduate": "You have a graduate degree.",
}
_EDUC_DETAIL = {
    "No schooling completed": "You did not have formal schooling.",
    "GED or alternative credential": "You have a GED.",
    "Master's degree": "You have a master's degree.",
    "Professional degree beyond a bachelor's degree": "You have a professional degree beyond a bachelor's.",
    "Doctorate degree": "You have a doctorate.",
}

_ATTITUDES: dict[str, dict[str, str]] = {
    "gun_in_home": {
        "yes": "There is a gun in your home.",
        "no": "You don't keep a gun at home.",
    },
    "gun_permit_law": {
        "favor": "You would require a police permit to buy a gun.",
        "oppose": "You oppose requiring a police permit to buy a gun.",
    },
    "death_penalty": {
        "favor": "You favor the death penalty for murder.",
        "oppose": "You oppose the death penalty for murder.",
    },
    "courts_harshness": {
        "not_harsh_enough": "You think local courts are not harsh enough on criminals.",
        "too_harsh": "You think local courts are too harsh on criminals.",
        "about_right": "You think local courts treat criminals about right.",
    },
    "police_force_ok": {
        "yes": "You can imagine a police officer being justified in striking someone.",
        "no": "You can't imagine a police officer ever being justified in striking someone.",
    },
    "afraid_at_night": {
        "yes": "You would be afraid to walk alone at night near home.",
        "no": "You aren't afraid to walk alone at night near home.",
    },
    "trust_in_people": {
        "can_trust": "You believe most people can be trusted.",
        "cant_be_too_careful": "You feel you can't be too careful in dealing with people.",
        "depends": "Whether people can be trusted depends, you think.",
    },
    "immigration_level": {
        "increase": "You think immigration to the US should increase.",
        "same": "You think immigration to the US should stay about the same.",
        "reduce": "You think immigration to the US should be reduced.",
    },
    "confidence_supreme_court": {
        "great_deal": "You have a great deal of confidence in the Supreme Court.",
        "only_some": "You have only some confidence in the Supreme Court.",
        "hardly_any": "You have hardly any confidence in the Supreme Court.",
    },
}

_RELIGION = {
    "protestant": "You are Protestant",
    "catholic": "You are Catholic",
    "other": "You belong to a faith other than Protestant or Catholic",
    "none": "You have no religious affiliation",
}
_ATTENDANCE = {
    "weekly_plus": "and attend services every week",
    "sometimes": "and attend services now and then",
    "rarely_never": "and rarely or never attend services",
}
_ATTENDANCE_NO_RELIGION = {
    "weekly_plus": ", though you attend services every week",
    "sometimes": ", though you attend services now and then",
    "rarely_never": "",
}
_PARTY = {"republican": "a Republican", "democrat": "a Democrat", "independent": "an independent"}

_PERSUADABILITY_TEXT = {
    "low": "You rarely change your mind once you've decided, unless the evidence is strong.",
    "mid": "You hold your views firmly but will change them for a good reason.",
    "high": "You are open to other people's views and willing to change your mind.",
}
_ASSERTIVENESS_TEXT = {
    "low": "In a group you listen more than you talk and rarely push your view.",
    "mid": "In a group you share your opinion when you have something to add.",
    "high": "You speak up readily in a group and are comfortable arguing your view.",
}


def _heritage(r: Resident) -> tuple[str, str | None]:
    """Factual (adjective, ancestry) for the identity line.

    e.g. ("Mexican-American", None), ("white", "German"), ("Burmese-American", None).
    """
    if r.ethnicity == "hispanic":
        origin = r.hispanic_origin
        if origin in _HISPANIC_ORIGIN_WORDS:
            return _HISPANIC_ORIGIN_WORDS[origin], None
        if origin.endswith("an") and " " not in origin:
            return f"{origin}-American", None
        return ("Latina" if r.sex == "female" else "Latino"), None
    specific = r.ancestry not in _NO_SPECIFIC_ANCESTRY and r.ancestry != ""
    ancestry = _ANCESTRY_WORDS.get(r.ancestry, r.ancestry) if specific else None
    if r.ethnicity == "asian_nh":
        return (f"{ancestry}-American" if ancestry else "Asian-American"), None
    if r.ethnicity == "black_nh":
        if ancestry == "African-American":
            return ("African-American" if r.born_in_us else "Black"), None
        return "Black", ancestry
    if r.ethnicity == "white_nh":
        race = "white"
    elif r.race_detail.startswith("American Indian"):
        race = "Native American"
    else:
        race = _OTHER_RACE_WORDS.get(r.race_detail, "")
    if ancestry in (race, "Native American", "American Indian") and race:
        ancestry = None
    return race, ancestry


def _place(label: str) -> str:
    label = _BIRTHPLACE_WORDS.get(label, label)
    return label.split("/", 1)[0]


def _identity(r: Resident) -> str:
    noun = "woman" if r.sex == "female" else "man"
    adjective, ancestry = _heritage(r)
    who = f"a {r.age}-year-old {adjective} {noun}".replace("  ", " ")
    if ancestry:
        who += f" of {ancestry} heritage"
    if r.born_in_state:
        born = f"born in {current_venue().state_name}"
    elif r.born_in_us:
        born = f"born in {_place(r.birthplace)}"
    elif r.year_of_entry_us is not None:
        born = f"born in {_place(r.birthplace)}; you came to the US in {r.year_of_entry_us} and are a US citizen"
    else:
        born = f"born in {_place(r.birthplace)} and now a US citizen"
    return f"You are {who}, {born}."


def _language(r: Resident) -> str:
    if r.home_language in ("", "English only"):
        return "You speak English at home."
    lang = r.home_language
    if lang.endswith(" languages"):
        lang = lang[: -len(" languages")].removeprefix("Other ")
        lang = f"a {lang} language"
    ability = {
        "Very well": "very well",
        "Well": "well, though not very well",
        "Not well": "not well",
        "Not at all": "hardly at all",
    }.get(r.english_ability, r.english_ability.lower())
    return f"At home you speak {lang}; you speak English {ability}."


def _where_you_live(r: Resident, venue: Venue) -> str:
    """"You live in the town of Storm Lake" / "You live in rural Buena Vista County, outside Storm Lake"."""
    if r.area_id == venue.town_area_id:
        return f"You live in the town of {venue.town}"
    return f"You live in rural {venue.county_name}, outside {venue.town}"


def _home(r: Resident) -> str:
    where = _where_you_live(r, current_venue())
    if r.in_group_quarters:
        return f"{where}, in group housing such as a college dormitory. {_marital(r)}"
    parts = [f"{where}."]
    if r.lot_10_acres_plus:
        parts.append("Your home sits on ten or more acres.")
    parts.append(_marital(r))
    if r.lives_alone:
        parts.append("You live alone.")
    if r.children_in_household:
        parts.append("There are children under 18 in your household.")
    if r.relationship_to_householder in ("Biological son or daughter", "Adopted son or daughter", "Stepson or stepdaughter"):
        parts.append("You live in your parents' home.")
    elif r.homeowner:
        parts.append("Your household owns its home.")
    else:
        parts.append("Your household rents.")
    return " ".join(parts)


def _marital(r: Resident) -> str:
    return {
        "Married": "You are married.",
        "Widowed": "You are widowed.",
        "Divorced": "You are divorced.",
        "Separated": "You are separated.",
    }.get(r.marital_status, "You have never married.")


_PAREN_RE = re.compile(r"\s*\([^)]*\)")
_CENSUS_PREFIX_RE = re.compile(r"^[A-Z]{3}-\s*")
_TRAILING_QUALIFIERS = (", Except ", ", All Other", ", General", ", N.E.C", ", Hand", ", Including ")
_OCCUPATION_WORDS = {  # labels the singular rule can't handle
    "clergy": "member of the clergy",
    "computer occupations": "computer worker",
    "military, rank not specified": "member of the military",
    "bus drivers, school": "school bus driver",
    "bus drivers, transit and intercity": "transit bus driver",
    "cleaners of vehicles and equipment": "vehicle or equipment cleaner",
    "sales representatives of services": "sales representative",
    "helpers--production workers": "production helper",
    "mathematical science occupations": "mathematical science worker",
    "healthcare practitioners and technical occupations": "healthcare practitioner",
    "directors, religious activities and education": "director of religious activities or education",
}
_NOT_PLURAL = frozenset(
    {"clergy", "business", "glass", "press", "process", "chassis", "personnel", "bus", "sales", "news", "relations"}
)


def _plain_label(label: str) -> str:
    """'MFG-Animal Slaughtering And Processing' -> 'animal slaughtering and processing'."""
    label = _CENSUS_PREFIX_RE.sub("", label)
    label = _PAREN_RE.sub("", label).strip()
    for q in _TRAILING_QUALIFIERS:
        idx = label.find(q)
        if idx > 0:
            label = label[:idx]
    for prefix in ("Other ", "Miscellaneous "):
        label = label.removeprefix(prefix)
    return label.lower().strip()


def _singular_word(word: str) -> str:
    if word in _NOT_PLURAL or not word.endswith("s") or word.endswith("ss"):
        return word
    if word.endswith("wives"):
        return word[:-5] + "wife"
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("sses", "shes", "ches")):
        return word[:-2]
    return word[:-1]


def _singular_occupation(label: str) -> str:
    """'farmers, ranchers, and other agricultural managers' -> 'farmer, rancher, or agricultural manager'.

    Census occupation labels are plural lists; singularize the last word of each item.
    """
    if label in _OCCUPATION_WORDS:
        return _OCCUPATION_WORDS[label]
    for supervisors in ("first-line supervisors of ", "supervisors of "):
        if label.startswith(supervisors):  # keep the supervised group plural
            return supervisors.replace("supervisors", "supervisor") + label[len(supervisors):]
    label = label.replace(" and other ", " and ").replace(" and ", " or ")
    items = []
    for item in label.split(", "):
        words = item.split(" ")
        words = [_singular_word(w) if (i == len(words) - 1 or words[i + 1] == "or") else w for i, w in enumerate(words)]
        items.append(" ".join(words))
    return ", ".join(items)


def _with_article(phrase: str) -> str:
    return f"{'an' if phrase[:1] in 'aeiou' else 'a'} {phrase}"


def occupation_phrase(occupation: str) -> str:
    """Census occupation label in plain words, e.g. 'a janitor or building cleaner'. '' if none."""
    if _CENSUS_PREFIX_RE.match(occupation) is None:
        return ""  # blank, or "Unemployed, With No Work Experience ..."
    return _with_article(_singular_occupation(_plain_label(occupation)))


def industry_phrase(industry: str) -> str:
    """Census industry label in plain words, e.g. 'crop production'. '' if none."""
    if _CENSUS_PREFIX_RE.match(industry) is None:
        return ""
    return _plain_label(industry)


def _job_sentence(r: Resident, verb: str) -> str:
    """'You work as a cook, in food services and drinking places.' (verb: 'work' / 'last worked')."""
    occupation = occupation_phrase(r.occupation)
    industry = industry_phrase(r.industry)
    workplace = current_venue().key_industry.workplace
    if r.works_in_meatpacking and workplace:  # the venue's key industry (config [economy])
        where = workplace
    elif industry:
        where = f"in {industry}"
    else:
        where = ""
    if occupation and where:
        return f"You {verb} as {occupation}, {where}."
    if occupation or where:
        return f"You {verb} {('as ' + occupation) if occupation else where}."
    return ""


def _work(r: Resident) -> str:
    parts: list[str] = []
    if _is_employed(r):
        if r.employment_status.startswith("Armed forces"):
            parts.append("You serve in the armed forces.")
        else:
            parts.append(_job_sentence(r, "work") or "You have a job.")
            if r.works_in_agriculture:
                parts.append("Your work is in agriculture.")
            if r.class_of_worker.startswith("Self-employed"):
                parts.append("You are self-employed.")
    elif r.employment_status == UNEMPLOYED:
        parts.append("You are out of work and looking for a job.")
        parts.append(_job_sentence(r, "last worked"))
    elif r.employment_status == NOT_IN_LABOR_FORCE:
        parts.append("You are retired." if r.age >= RETIREMENT_AGE else "You are not currently working.")
        parts.append(_job_sentence(r, "last worked"))
    if r.veteran:
        parts.append("You are a military veteran.")
    return " ".join(p for p in parts if p)


def _education(r: Resident) -> str:
    return _EDUC_DETAIL.get(r.educ_detail) or _EDUCATION.get(r.educ, "")


def _beliefs(r: Resident) -> str:
    parts = [table[getattr(r, field)] for field, table in _ATTITUDES.items()]
    if r.religion == "none":
        parts.append(f"{_RELIGION['none']}{_ATTENDANCE_NO_RELIGION[r.religious_attendance]}.")
    else:
        parts.append(f"{_RELIGION[r.religion]} {_ATTENDANCE[r.religious_attendance]}.")
    parts.append(f"Politically you are {_PARTY[r.party]} and consider yourself {r.ideology}.")
    return " ".join(parts)


# Big Five in plain words, by trait band (low / mid / high percentile).
_BIG_FIVE_TEXT: dict[str, dict[str, str]] = {
    "openness": {
        "low": "You prefer the familiar and the practical to new ideas.",
        "mid": "You are open to some new ideas but like what you know.",
        "high": "You are curious and enjoy new ideas and ways of looking at things.",
    },
    "conscientiousness": {
        "low": "You are easygoing about details and plans, and sometimes careless.",
        "mid": "You are reasonably organized and reliable.",
        "high": "You are careful, organized and dependable, and you like to get details right.",
    },
    "extraversion": {
        "low": "You are quiet and reserved; in a group you listen more than you talk.",
        "mid": "In a group you speak up when you have something to add.",
        "high": "You are outgoing and talkative, and comfortable speaking up in a group.",
    },
    "agreeableness": {
        "low": "You can be blunt and critical, and you don't mind disagreeing with people.",
        "mid": "You are generally cooperative but will push back when you disagree.",
        "high": "You are warm and sympathetic, and you try to get along with people.",
    },
    "neuroticism": {
        "low": "You stay calm under pressure and rarely get upset.",
        "mid": "You are usually calm, though stress can get to you.",
        "high": "You worry easily and can get upset under pressure.",
    },
}


def trait_band(percentile: int) -> str:
    """"low", "mid" or "high" for a Big Five percentile."""
    if percentile <= TRAIT_BAND_LOW_MAX:
        return "low"
    if percentile < TRAIT_BAND_HIGH_MIN:
        return "mid"
    return "high"


def _personality(r: Resident) -> str:
    b5 = big_five(r)
    if b5 is not None:
        return " ".join(_BIG_FIVE_TEXT[t][trait_band(b5[t])] for t in BIG_FIVE_TRAITS)
    return f"{_PERSUADABILITY_TEXT[band(persuadability(r))]} {_ASSERTIVENESS_TEXT[band(assertiveness(r))]}"


def persona_text(resident: Resident) -> str:
    """Second-person description of the resident for the juror's system prompt.

    Plain facts and first-hand beliefs only: it never mentions the case or how to vote.
    """
    sections = [
        _identity(resident),
        _language(resident),
        _home(resident),
        _work(resident),
        _education(resident),
        _beliefs(resident),
        _personality(resident),
    ]
    return " ".join(s for s in sections if s)


def build_persona(resident: Resident) -> Persona:
    """Persona (text, scores, exclusion) for one resident."""
    return Persona(
        resident_id=resident.resident_id,
        text=persona_text(resident),
        persuadability=persuadability(resident),
        assertiveness=assertiveness(resident),
        excluded_reason=excluded_reason(resident),
    )
