import dataclasses
import random
import re
import statistics

import pandas as pd
import pytest

import engine.persona as persona_mod
from engine.persona import (
    BASE_SCORE,
    NOISE,
    REPO_ROOT,
    Resident,
    assertiveness,
    assertiveness_adjustment,
    band,
    big_five,
    build_persona,
    default_residents_path,
    excluded_reason,
    load_residents,
    persona_text,
    persuadability,
    persuadability_adjustment,
    persuadability_from_big_five,
    trait_band,
)

POOL_SIZE = 12_514
FORBIDDEN = ("guilty", "verdict", "hendricks", "mateo", "defendant", "trial", "jury", "juror")


@pytest.fixture(scope="module")
def residents() -> list[Resident]:
    return load_residents()


@pytest.fixture(scope="module")
def sample(residents) -> list[Resident]:
    return random.Random(2026).sample(residents, 200)


def make_resident(**overrides) -> Resident:
    """A neutral hand-built resident: every score rule is off unless overridden."""
    base = dict(
        resident_id="TEST-00001", area_id="storm_lake", age=40, sex="female",
        ethnicity="white_nh", race_detail="White alone",
        hispanic_origin="Not Spanish/Hispanic/Latino", citizenship="native_born",
        born_in_us=True, born_in_state=True, birthplace="Iowa/IA", year_of_entry_us=None,
        ancestry="German", home_language="English only", english_ability="Speaks only English",
        educ="high_school", educ_detail="Regular high school diploma", marital_status="Married",
        employment_status="Civilian employed, at work",
        class_of_worker="Employee of a private for-profit company or business, or of an individual, for wages, salary, or commissions",
        industry="MFG-Animal Slaughtering And Processing",
        occupation="PRD-Butchers And Other Meat, Poultry, And Fish Processing Workers",
        works_in_meatpacking=True, works_in_agriculture=False, veteran=False,
        in_group_quarters=False, lives_alone=False, children_in_household=True, homeowner=True,
        lot_10_acres_plus=False, relationship_to_householder="Reference person",
        party="republican", ideology="conservative", gun_in_home="no", gun_permit_law="favor",
        death_penalty="favor", courts_harshness="about_right", police_force_ok="no",
        afraid_at_night="no", trust_in_people="depends", immigration_level="same",
        confidence_supreme_court="only_some", religious_attendance="sometimes", religion="catholic",
    )
    base.update(overrides)
    return Resident(**base)


# loading

def test_loads_whole_pool_with_unique_ids(residents):
    assert len(residents) == POOL_SIZE
    assert len({r.resident_id for r in residents}) == POOL_SIZE
    assert residents[0].resident_id == "BV-00001"


def test_codes_and_types_parsed(residents):
    r = residents[0]
    assert isinstance(r.age, int) and isinstance(r.born_in_state, bool)
    assert all(r.year_of_entry_us is None for r in residents if r.born_in_state)


def test_path_from_env_var(tmp_path, monkeypatch):
    df = pd.read_csv(default_residents_path(), dtype=str, keep_default_na=False, nrows=3)
    small = tmp_path / "residents.csv"
    df.to_csv(small, index=False)
    monkeypatch.setenv("RESIDENTS_CSV", str(small))
    assert [r.resident_id for r in load_residents()] == ["BV-00001", "BV-00002", "BV-00003"]


# scores

def test_scores_in_range_and_deterministic(residents):
    for r in residents:
        p, a = persuadability(r), assertiveness(r)
        assert 0 <= p <= 100 and 0 <= a <= 100
        assert persuadability(r) == p and assertiveness(r) == a


def test_scores_stable_across_runs(residents):
    # Pinned: fails if the noise stops being a salted hashlib digest (e.g. Python's
    # randomized hash()) or if the rules change. Update deliberately if so.
    r = residents[0]
    if big_five(r) is not None:  # pool rebuilt with the optional ANES Big Five columns
        pytest.skip("rule-based scores are pinned; this pool has Big Five scores")
    assert (persuadability(r), assertiveness(r)) == (80, 48)


def test_noise_is_bounded(residents):
    for r in [r for r in residents if big_five(r) is None][:2000]:
        noise_p = persuadability(r) - BASE_SCORE - persuadability_adjustment(r)
        noise_a = assertiveness(r) - BASE_SCORE - assertiveness_adjustment(r)
        assert -NOISE <= noise_p <= NOISE and -NOISE <= noise_a <= NOISE


@pytest.mark.parametrize("score", [persuadability, assertiveness])
def test_score_distribution_not_degenerate(residents, score):
    values = [score(r) for r in residents]
    assert statistics.pstdev(values) > 5
    bands = {band(v) for v in values}
    assert bands == {"low", "mid", "high"}


PROTECTED_VARIANTS = [
    dict(ethnicity="hispanic", race_detail="Some Other Race alone", hispanic_origin="Mexican",
         ancestry="Mexican", birthplace="Mexico", home_language="Spanish", sex="male",
         born_in_us=False, born_in_state=False, citizenship="naturalized", year_of_entry_us=1999),
    dict(ethnicity="asian_nh", race_detail="Asian alone", hispanic_origin="Not Spanish/Hispanic/Latino",
         ancestry="Burmese", birthplace="Myanmar", home_language="Karen languages", sex="female"),
    dict(ethnicity="black_nh", race_detail="Black or African American alone",
         hispanic_origin="Not Spanish/Hispanic/Latino", ancestry="Sudanese",
         birthplace="Tunisia, Western Sahara, South Sudan", home_language="Nilo-Saharan languages",
         sex="male"),
    dict(ethnicity="white_nh", race_detail="White alone", hispanic_origin="Not Spanish/Hispanic/Latino",
         ancestry="Norwegian", birthplace="Iowa/IA", home_language="English only", sex="female",
         born_in_us=True, born_in_state=True, citizenship="native_born", year_of_entry_us=None),
]


def test_scores_invariant_to_protected_traits(residents):
    for r in random.Random(11).sample(residents, 500):
        expected = (persuadability(r), assertiveness(r))
        for variant in PROTECTED_VARIANTS:
            changed = dataclasses.replace(r, **variant)
            assert (persuadability(changed), assertiveness(changed)) == expected, r.resident_id


# targeted rules

def test_persuadability_rules():
    open_minded = make_resident(ideology="moderate", party="independent", trust_in_people="can_trust")
    assert persuadability_adjustment(open_minded) == 10 + 10 + 5
    firm = make_resident(ideology="liberal", party="democrat", trust_in_people="cant_be_too_careful")
    assert persuadability_adjustment(firm) == -10 - 5
    assert persuadability_adjustment(make_resident()) == -10  # conservative only


def test_assertiveness_rules():
    assert assertiveness_adjustment(make_resident()) == 0  # meatpacking line worker, high school
    teacher = make_resident(
        occupation="EDU-Secondary School Teachers", industry="EDU-Elementary And Secondary Schools",
        works_in_meatpacking=False, educ="bachelor",
    )
    assert assertiveness_adjustment(teacher) == 10 + 5
    supervisor = make_resident(occupation="PRD-First-Line Supervisors Of Production And Operating Workers")
    assert assertiveness_adjustment(supervisor) == 10
    retired_manager = make_resident(
        employment_status="Not in labor force", occupation="MGR-Other Managers", educ="graduate", age=70,
    )
    assert assertiveness_adjustment(retired_manager) == 5  # past job doesn't count
    assert assertiveness_adjustment(make_resident(english_ability="Well")) == -10
    assert assertiveness_adjustment(make_resident(english_ability="Very well")) == 0


# exclusion

def test_limited_english_excluded(residents):
    excluded = [r for r in residents if excluded_reason(r) == "limited_english"]
    assert len(excluded) == 726  # DATA_DICTIONARY.md
    assert all(r.english_ability in ("Not well", "Not at all") for r in excluded)
    assert all(excluded_reason(r) is None for r in residents if r.english_ability not in ("Not well", "Not at all"))


# persona text

def test_persona_text_sample(sample):
    for r in sample:
        text = persona_text(r)
        words = text.split()
        assert 80 <= len(words) <= 300, (r.resident_id, len(words))
        assert text.startswith("You are ")
        assert f"{r.age}-year-old" in text
        lowered = text.lower()
        for word in FORBIDDEN:
            assert not re.search(rf"\b{word}", lowered), (r.resident_id, word)


def test_persona_text_whole_pool_has_no_forbidden_words(residents):
    pattern = re.compile(r"\b(" + "|".join(FORBIDDEN) + r")", re.IGNORECASE)
    assert not [r.resident_id for r in residents if pattern.search(persona_text(r))]


def test_persona_text_facts():
    text = persona_text(make_resident(sex="male", age=34, ethnicity="hispanic", hispanic_origin="Mexican",
                                      race_detail="Some Other Race alone", home_language="Spanish",
                                      english_ability="Very well"))
    assert text.startswith("You are a 34-year-old Mexican-American man, born in Iowa.")
    assert "Spanish" in text and "meatpacking plant" in text
    assert "butcher" in text and "PRD-" not in text

    rural = persona_text(make_resident(area_id="rural_buena_vista", employment_status="Not in labor force",
                                       age=72, occupation="", industry="", works_in_meatpacking=False,
                                       lot_10_acres_plus=True, veteran=True, marital_status="Widowed",
                                       lives_alone=True, children_in_household=False))
    for phrase in ("rural Buena Vista County", "retired", "ten or more acres", "veteran", "widowed", "live alone"):
        assert phrase in rural


def test_persona_text_immigrant_arrival_year():
    text = persona_text(make_resident(born_in_us=False, born_in_state=False, birthplace="Guatemala",
                                      year_of_entry_us=2004, ethnicity="hispanic",
                                      hispanic_origin="Guatemalan", citizenship="naturalized"))
    assert "Guatemalan-American" in text and "born in Guatemala" in text and "2004" in text


def test_build_persona(residents):
    r = residents[0]
    p = build_persona(r)
    assert p.resident_id == r.resident_id
    assert p.text == persona_text(r)
    assert (p.persuadability, p.assertiveness) == (persuadability(r), assertiveness(r))
    assert p.excluded_reason == excluded_reason(r)


# Big Five (optional columns from pipeline/anes.py)

BIG5 = dict(big5_openness_pct=20, big5_conscientiousness_pct=50, big5_extraversion_pct=85,
            big5_agreeableness_pct=75, big5_neuroticism_pct=10)
LEGACY_SENTENCES = [s for table in (persona_mod._PERSUADABILITY_TEXT, persona_mod._ASSERTIVENESS_TEXT)
                    for s in table.values()]
TRAIT_SENTENCES = [s for table in persona_mod._BIG_FIVE_TEXT.values() for s in table.values()]


def test_no_big_five_by_default(residents):
    r = make_resident()
    assert big_five(r) is None
    text = persona_text(r)
    assert not any(s in text for s in TRAIT_SENTENCES)
    assert sum(s in text for s in LEGACY_SENTENCES) == 2
    assert big_five(residents[0]) is None or set(big_five(residents[0])) == set(persona_mod.BIG_FIVE_TRAITS)


def test_big_five_text_replaces_rule_text():
    text = persona_text(make_resident(**BIG5))
    assert not any(s in text for s in LEGACY_SENTENCES)
    for sentence in (persona_mod._BIG_FIVE_TEXT["openness"]["low"],
                     persona_mod._BIG_FIVE_TEXT["conscientiousness"]["mid"],
                     persona_mod._BIG_FIVE_TEXT["extraversion"]["high"],
                     persona_mod._BIG_FIVE_TEXT["agreeableness"]["high"],
                     persona_mod._BIG_FIVE_TEXT["neuroticism"]["low"]):
        assert sentence in text
    lowered = text.lower()
    assert not any(re.search(rf"\b{w}", lowered) for w in FORBIDDEN)


def test_big_five_needs_all_five():
    partial = make_resident(**{**BIG5, "big5_neuroticism_pct": None})
    assert big_five(partial) is None
    assert (persuadability(partial), assertiveness(partial)) == (
        persuadability(make_resident()), assertiveness(make_resident()))


def test_scores_derived_from_big_five():
    r = make_resident(**BIG5)
    assert assertiveness(r) == 85  # = Extraversion percentile
    assert persuadability(r) == persuadability_from_big_five(75, 20)
    assert persuadability_from_big_five(50, 50) == 50
    assert persuadability_from_big_five(90, 10) > 90  # agreeable, closed: easily swayed
    assert persuadability_from_big_five(10, 90) < 10
    assert persuadability_from_big_five(0, 100) == persuadability_from_big_five(1, 99)  # clamped
    # Big Five mode has no rule adjustments: ideology, job, English don't matter.
    other = make_resident(**BIG5, ideology="moderate", party="independent", english_ability="Well",
                          educ="graduate")
    assert (persuadability(other), assertiveness(other)) == (persuadability(r), assertiveness(r))


def test_trait_bands():
    assert [trait_band(p) for p in (0, 30, 31, 69, 70, 100)] == ["low", "low", "mid", "mid", "high", "high"]


def test_load_residents_with_big_five_columns(tmp_path):
    df = pd.read_csv(REPO_ROOT / DEFAULT_RESIDENTS, dtype=str, keep_default_na=False, nrows=3)
    for i, col in enumerate(BIG5):
        df[col] = [str(10 * i), str(10 * i + 1), str(10 * i + 2)]
        df[col.removesuffix("_pct")] = "4.5"  # the 1-7 score columns are ignored by the engine
    path = tmp_path / "residents.csv"
    df.to_csv(path, index=False)
    loaded = load_residents(path)
    assert big_five(loaded[1]) == {"openness": 1, "conscientiousness": 11, "extraversion": 21,
                                   "agreeableness": 31, "neuroticism": 41}
    assert build_persona(loaded[1]).assertiveness == 21
