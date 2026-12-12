"""Venue config: everything place-specific comes from config/*.toml (pipeline/config.py)."""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

import pandas as pd
import pytest

from engine import run as run_mod
from engine.events import describe_resident
from engine.persona import Resident, default_residents_path, persona_text
from pipeline.config import ROOT, KeyIndustry, config_path, current, load
from pipeline.population import areas, works_in_key_industry

STORM_LAKE = ROOT / "config" / "storm_lake.toml"

OTHER_COUNTY = """
[venue]
name = "Gainesville, Georgia"
county_name = "Hall County"
state_fips = "13"
state_abbr = "ga"
county_fips = "139"
place_fips = "31908"

[economy]
qcew_year = 2024
key_industry_codes = ["1180"]
key_industry_label = "poultry processing"
key_industry_workplace = "at a poultry processing plant"
"""


def write_config(tmp_path: Path, text: str = OTHER_COUNTY, name: str = "venue.toml") -> Path:
    path = tmp_path / name
    path.write_text(text)
    return path


@pytest.fixture
def other_county(tmp_path, monkeypatch):
    """The engine runs for Gainesville, Georgia (JURY_CONFIG)."""
    path = write_config(tmp_path)
    monkeypatch.setenv("JURY_CONFIG", str(path))
    monkeypatch.delenv("RESIDENTS_CSV", raising=False)
    return current()


@pytest.fixture
def storm_lake(monkeypatch):
    monkeypatch.delenv("JURY_CONFIG", raising=False)
    monkeypatch.delenv("RESIDENTS_CSV", raising=False)
    return current()


def make_resident(**overrides) -> Resident:
    base = dict(
        resident_id="TEST-00001", area_id="storm_lake", age=34, sex="male",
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
        in_group_quarters=False, lives_alone=False, children_in_household=False, homeowner=True,
        lot_10_acres_plus=False, relationship_to_householder="Reference person",
        party="republican", ideology="conservative", gun_in_home="no", gun_permit_law="favor",
        death_penalty="favor", courts_harshness="about_right", police_force_ok="no",
        afraid_at_night="no", trust_in_people="depends", immigration_level="same",
        confidence_supreme_court="only_some", religious_attendance="sometimes", religion="catholic",
    )
    base.update(overrides)
    return Resident(**base)


# config ---------------------------------------------------------------------


def test_storm_lake_config_reproduces_the_original_names_and_paths():
    v = load(STORM_LAKE)
    assert (v.id, v.town, v.state_name, v.county_short) == ("storm_lake", "Storm Lake", "Iowa", "Buena Vista")
    assert (v.town_area_id, v.rural_area_id) == ("storm_lake", "rural_buena_vista")
    assert (v.county_area_id, v.state_area_id) == ("buena_vista_county", "iowa")
    assert (v.resident_id_prefix, v.census_region, v.town_community) == ("BV", "midwest", "small_city_town")
    assert v.data_dir == ROOT / "data" / "storm_lake"
    assert v.case_json == ROOT / "data" / "storm_lake" / "case" / "night_knock.json"
    assert v.case_json.exists() and v.residents_csv.exists()
    assert v.key_industry == KeyIndustry(("1180",), "meatpacking", "at the meatpacking plant", "3116")
    assert areas(v) == {
        "storm_lake": {"name": "Storm Lake (city)", "community": "small_city_town"},
        "rural_buena_vista": {"name": "Rest of Buena Vista County", "community": "rural"},
    }


def test_other_county_names_are_derived(tmp_path):
    v = load(write_config(tmp_path))
    assert (v.id, v.town, v.state_name, v.county_short) == ("gainesville", "Gainesville", "Georgia", "Hall")
    assert (v.town_area_id, v.rural_area_id, v.county_area_id) == ("gainesville", "rural_hall", "hall_county")
    assert (v.resident_id_prefix, v.census_region) == ("HA", "south")
    assert v.case_json == ROOT / "data" / "gainesville" / "case" / "case.json"
    assert v.residents_csv == ROOT / "data" / "gainesville" / "processed" / "residents.csv"
    assert list(areas(v)) == ["gainesville", "rural_hall"]


def test_derived_names_can_be_overridden(tmp_path):
    text = OTHER_COUNTY.replace(
        'place_fips = "31908"',
        'place_fips = "31908"\nid = "hall_ga"\ntown_area_id = "gville"\nrural_area_id = "hall_rest"\n'
        'place_type = "town"\ntown_community = "urban_suburban"\n\n[case]\npath = "cases/ga.json"\n\n'
        '[population]\nresident_id_prefix = "HC"',
    )
    v = load(write_config(tmp_path, text))
    assert (v.id, v.town_area_id, v.rural_area_id, v.resident_id_prefix) == ("hall_ga", "gville", "hall_rest", "HC")
    assert v.case_json == ROOT / "cases" / "ga.json"
    assert areas(v)["gville"] == {"name": "Gainesville (town)", "community": "urban_suburban"}


def test_config_path_from_env(tmp_path, monkeypatch):
    monkeypatch.delenv("JURY_CONFIG", raising=False)
    assert config_path().resolve() == STORM_LAKE
    monkeypatch.setenv("JURY_CONFIG", "")  # blank = default
    assert config_path().resolve() == STORM_LAKE
    path = write_config(tmp_path)
    monkeypatch.setenv("JURY_CONFIG", str(path))
    assert config_path() == path and current().town == "Gainesville"


# key-industry flag ----------------------------------------------------------


def test_key_industry_flag_uses_config_codes(tmp_path):
    indp = pd.Series(["1180", "0170", None, "8191"])
    assert works_in_key_industry(indp, load(STORM_LAKE)).tolist() == [True, False, False, False]
    hospitals = OTHER_COUNTY.replace('key_industry_codes = ["1180"]', 'key_industry_codes = ["8191", "0170"]')
    assert works_in_key_industry(indp, load(write_config(tmp_path, hospitals))).tolist() == [False, True, False, True]
    none = "\n".join(line for line in OTHER_COUNTY.splitlines() if not line.startswith("key_industry"))
    v = load(write_config(tmp_path, none, "none.toml"))
    assert v.key_industry == KeyIndustry()
    assert not works_in_key_industry(indp, v).any()


# persona text and juror description -----------------------------------------


def test_storm_lake_place_text(storm_lake):
    town = persona_text(make_resident())
    assert "born in Iowa." in town
    assert "You live in the town of Storm Lake." in town
    assert "at the meatpacking plant" in town
    rural = persona_text(make_resident(area_id="rural_buena_vista"))
    assert "You live in rural Buena Vista County, outside Storm Lake." in rural
    assert describe_resident(make_resident()) == "34M, white, butcher (meatpacking), Storm Lake"
    assert describe_resident(make_resident(area_id="rural_buena_vista")).endswith(", rural")


def test_other_county_place_text(other_county):
    town = persona_text(make_resident(area_id="gainesville", birthplace="Georgia/GA"))
    assert "born in Georgia." in town
    assert "You live in the town of Gainesville." in town
    assert "at a poultry processing plant" in town
    rural = persona_text(make_resident(area_id="rural_hall"))
    assert "You live in rural Hall County, outside Gainesville." in rural
    for text in (town, rural):
        for word in ("Iowa", "Storm Lake", "Buena Vista", "meatpacking"):
            assert word not in text
    assert describe_resident(make_resident(area_id="gainesville")) == "34M, white, butcher (poultry processing), Gainesville"
    assert describe_resident(make_resident(area_id="rural_hall")).endswith(", rural")
    # someone born in Iowa who moved to Georgia
    moved = persona_text(make_resident(area_id="rural_hall", born_in_state=False, birthplace="Iowa/IA"))
    assert "born in Iowa." in moved


def test_no_key_industry_falls_back_to_the_census_industry(tmp_path, monkeypatch):
    none = "\n".join(line for line in OTHER_COUNTY.splitlines() if not line.startswith("key_industry"))
    monkeypatch.setenv("JURY_CONFIG", str(write_config(tmp_path, none)))
    r = make_resident(area_id="gainesville")
    assert "You work as a butcher or meat, poultry, or fish processing worker, in animal slaughtering and processing." in persona_text(r)
    assert describe_resident(r) == "34M, white, butcher, Gainesville"


def test_default_residents_path_follows_the_venue(other_county, monkeypatch, tmp_path):
    assert default_residents_path() == ROOT / "data" / "gainesville" / "processed" / "residents.csv"
    monkeypatch.setenv("RESIDENTS_CSV", str(tmp_path / "mine.csv"))  # the env var still wins
    assert default_residents_path() == tmp_path / "mine.csv"


def test_resident_fields_unchanged():
    # graph/ and web/ read this column by name; the key industry keeps it for every venue.
    assert "works_in_meatpacking" in {f.name for f in dataclasses.fields(Resident)}


def test_run_refuses_a_pool_from_another_venue(tmp_path, monkeypatch):
    """JURY_CONFIG says Gainesville but RESIDENTS_CSV still points at Storm Lake's pool."""
    saved = dict(os.environ)  # main() loads .env and sets LLM_BACKEND
    try:
        monkeypatch.setenv("JURY_CONFIG", str(write_config(tmp_path)))
        monkeypatch.setenv("RESIDENTS_CSV", str(load(STORM_LAKE).residents_csv))
        monkeypatch.setenv("CASE_JSON", str(load(STORM_LAKE).case_json))
        out = tmp_path / "runs.jsonl"
        with pytest.raises(SystemExit):
            run_mod.main(["--backend", "fake", "--out", str(out)])
        assert not out.exists()
    finally:
        os.environ.clear()
        os.environ.update(saved)
