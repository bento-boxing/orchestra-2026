"""Big Five from ANES (pipeline/anes.py), on a synthetic ANES-shaped fixture.

The fixture uses the real 2016 variable names and missing-data codes, with a planted
age effect and planted trait correlations, so the tests need no ANES download.
"""

import numpy as np
import pandas as pd
import pytest

from pipeline import anes
from pipeline.anes import SPECS, TRAITS

S16 = SPECS[2016]
CORR = np.array([  # planted latent correlation, OCEAN order
    [1.0, 0.2, 0.3, 0.1, -0.2],
    [0.2, 1.0, 0.1, 0.3, -0.3],
    [0.3, 0.1, 1.0, 0.0, -0.5],
    [0.1, 0.3, 0.0, 1.0, -0.3],
    [-0.2, -0.3, -0.5, -0.3, 1.0],
])
MEANS = np.array([4.8, 5.4, 4.2, 5.1, 3.2])
AGE_EFFECT_C = 1.0  # conscientiousness: 65+ vs everyone else
RESIDENT_KEYS = ["age_band", "educ", "party", "ideology", "midwest"]


def items_for(traits: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Latent traits (n x 5, OCEAN) -> the 10 TIPI items (TIPI order), ANES codes 1-7."""
    n = len(traits)
    items = np.zeros((n, 10))
    for t, trait in enumerate(TRAITS):
        for item, sign in anes.TIPI_KEY[trait]:
            x = np.clip(np.rint(traits[:, t] + rng.normal(0, 0.3, n)), 1, 7)
            items[:, item - 1] = x if sign > 0 else 8 - x
    return items


def make_anes_2016(n: int = 600, seed: int = 0, missing: bool = True) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    age = rng.integers(18, 91, n).astype(float)
    latent = MEANS + rng.multivariate_normal(np.zeros(5), CORR * 0.8, n)
    latent[:, 1] += np.where(age >= 65, AGE_EFFECT_C, 0) - AGE_EFFECT_C * (age >= 65).mean()
    df = pd.DataFrame({
        S16.weight: rng.uniform(0.3, 2.0, n),
        S16.mode: rng.choice([1, 2], n),
        S16.age: age,
        S16.sex: rng.choice([1, 2], n),
        S16.race: rng.choice([1, 2, 3, 4, 5, 6], n, p=[0.6, 0.1, 0.05, 0.05, 0.15, 0.05]),
        S16.educ: rng.choice([3, 7, 9, 10, 11, 13, 14], n),
        S16.party: rng.choice(range(1, 8), n),
        S16.ideology: rng.choice([1, 2, 3, 4, 5, 6, 7, 99], n),
        S16.region: rng.choice([1, 2, 3, 4], n),
    })
    df[list(S16.tipi)] = items_for(latent, rng)
    if missing:  # ANES missing codes on a few rows each
        df.loc[0:9, S16.tipi[0]] = -9            # refused one TIPI item
        df.loc[10:19, list(S16.tipi)] = -6        # no post-election interview
        df.loc[20:24, list(S16.tipi)] = -7        # post data deleted
        df.loc[25:29, S16.tipi[4]] = -5           # breakoff
        df.loc[30:34, S16.party] = -8             # don't know
        df.loc[35:39, S16.educ] = 95              # other, specify
        df.loc[40:44, S16.sex] = 3                # other gender
        df.loc[45:49, S16.age] = -9
        df.loc[50:54, S16.weight] = 0.0           # no post weight
    return df


def write_dta(df: pd.DataFrame, path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_stata(path, write_index=False)


@pytest.fixture
def anes_dir(tmp_path):
    d = tmp_path / "anes_raw"
    write_dta(make_anes_2016(), d / "anes_timeseries_2016" / "anes_timeseries_2016.dta")
    return d


def residents(n: int = 50) -> pd.DataFrame:
    rng = np.random.default_rng(1)
    return pd.DataFrame({
        "age_band": rng.choice(anes.FACTOR_LEVELS["age_band"], n),
        "educ": rng.choice(anes.FACTOR_LEVELS["educ"], n),
        "party": rng.choice(["democrat", "independent", "republican"], n),
        "ideology": rng.choice(["liberal", "moderate", "conservative"], n),
        "midwest": "midwest",
        "sex": rng.choice(["male", "female"], n),
        "ethnicity": rng.choice(anes.FACTOR_LEVELS["ethnicity"], n),
    })


# scoring

def test_score_tipi_reverse_items_and_missing_codes():
    # TIPI order: 1 E+, 2 A-, 3 C+, 4 N+, 5 O+, 6 E-, 7 A+, 8 C-, 9 N-(calm), 10 O-
    rows = pd.DataFrame([
        [7, 1, 7, 1, 7, 1, 7, 1, 7, 1],      # every trait at the top except neuroticism
        [7, 7, 7, 7, 7, 7, 7, 7, 7, 7],      # "describes me extremely well" to everything
        [5, 3, -9, 2, 6, 2, 4, 3, 6, -6],    # refused item 3 and no post interview on item 10
    ], dtype=float)
    s = anes.score_tipi(rows)
    assert list(s.columns) == list(TRAITS)
    assert s.iloc[0].tolist() == [7, 7, 7, 7, 1]
    assert s.iloc[1].tolist() == [4, 4, 4, 4, 4]  # each pair cancels: x and 8 - x
    r = s.iloc[2]
    assert np.isnan(r.openness) and np.isnan(r.conscientiousness)
    assert r.extraversion == (5 + 8 - 2) / 2
    assert r.agreeableness == (4 + 8 - 3) / 2
    assert r.neuroticism == (2 + 8 - 6) / 2


def test_recode_maps_categories_and_drops_missing():
    raw = make_anes_2016(n=200, seed=3)
    d = anes.recode(raw, S16)
    assert len(d) == 200 - 55  # rows 0..54 each carry a missing code
    assert d.notna().all().all()
    assert set(d.sex) <= {"male", "female"} and set(d.midwest) <= {"midwest", "other_region"}
    assert set(d.ideology) <= {"liberal", "moderate", "conservative", "not_thought"}
    assert "not_thought" in set(d.ideology)  # code 99 kept as its own level, not dropped
    assert set(d.educ) <= set(anes.FACTOR_LEVELS["educ"])
    assert d[list(TRAITS)].stack().between(1, 7).all()
    one = anes.recode(pd.DataFrame([{
        S16.weight: 1.0, S16.mode: 2, S16.age: 70, S16.sex: 2, S16.race: 5, S16.educ: 12,
        S16.party: 3, S16.ideology: 6, S16.region: 2, **{c: 4 for c in S16.tipi}}]), S16).iloc[0]
    assert (one.age_band, one.sex, one.ethnicity, one.educ, one.party, one.ideology, one.midwest,
            one["mode"]) == ("65+", "female", "hispanic", "associate", "democrat", "conservative",
                             "midwest", "web")


# finding files

def test_find_files_recursive_one_per_year(tmp_path):
    df = make_anes_2016(n=60, missing=False)
    d = tmp_path / "raw"
    write_dta(df, d / "anes_timeseries_2016" / "anes_timeseries_2016_Stata12.dta")
    write_dta(df, d / "anes_timeseries_2016" / "anes_timeseries_2016.dta")
    (d / "anes_timeseries_2016" / "anes_timeseries_2016_userguidecodebook.pdf").write_bytes(b"%PDF")
    (d / "readme.txt").write_text("not a table\n")
    # 2012 file: lower-case names, as text; only the columns the spec needs
    s12 = SPECS[2012]
    df12 = df.rename(columns=dict(zip(S16.columns, s12.columns)))
    (d / "anes_timeseries_2012").mkdir()
    df12.to_csv(d / "anes_timeseries_2012" / "anes_timeseries_2012_rawdata.txt", sep="|", index=False)
    found = anes.find_files(d)
    assert [(f.year, f.path.name) for f in found] == [
        (2012, "anes_timeseries_2012_rawdata.txt"), (2016, "anes_timeseries_2016.dta")]
    data = anes.load_anes(found)
    assert set(data.year) == {"2012", "2016"}
    assert data.groupby("year").w.mean().round(6).tolist() == [1.0, 1.0]


def test_find_files_case_insensitive_csv(tmp_path):
    df = make_anes_2016(n=40, missing=False)
    df.columns = [c.lower() for c in df.columns]
    df.to_csv(tmp_path / "anes2016.csv", index=False)
    [f] = anes.find_files(tmp_path)
    assert f.year == 2016
    assert len(anes.read_raw(f)) == 40


def test_default_dir_from_env(tmp_path, monkeypatch, anes_dir):
    monkeypatch.setenv("ANES_RAW_DIR", str(anes_dir))
    assert anes.raw_dir() == anes_dir
    assert [f.year for f in anes.find_files()] == [2016]
    monkeypatch.setenv("ANES_RAW_DIR", str(tmp_path / "nowhere"))
    assert anes.find_files() == []


# model

@pytest.fixture(scope="module")
def big_fit():
    data = anes.recode(make_anes_2016(n=4000, seed=7, missing=False), S16)
    return data, anes.fit(data, prior_strength=20)


def test_fit_recovers_planted_age_effect(big_fit):
    _, model = big_fit
    e = model.effects().set_index(["factor", "level", "trait"]).effect
    old_minus_young = e["age_band", "65+", "conscientiousness"] - e["age_band", "30-44", "conscientiousness"]
    assert 0.75 < old_minus_young < 1.15
    for trait in ("openness", "extraversion", "agreeableness", "neuroticism"):
        assert abs(e["age_band", "65+", trait] - e["age_band", "30-44", trait]) < 0.25


def test_fit_recovers_trait_correlations(big_fit):
    _, model = big_fit
    # Item rounding adds noise, so correlations are attenuated a little.
    assert np.abs(model.resid_corr() - CORR).max() < 0.15
    assert model.resid_corr()[2, 4] < -0.35  # extraversion-neuroticism, planted -0.5


def test_small_sample_shrinks_toward_mean():
    data = anes.recode(make_anes_2016(n=300, seed=2, missing=False), S16)
    loose = anes.fit(data, prior_strength=0.01).effects()
    tight = anes.fit(data, prior_strength=1000).effects()
    assert tight.effect.abs().max() < 0.1 < loose.effect.abs().max()


def test_neutral_covariates_do_not_move_residents(big_fit):
    _, model = big_fit
    keys = residents(2)
    keys.loc[1, RESIDENT_KEYS] = keys.loc[0, RESIDENT_KEYS]
    keys.loc[0, ["sex", "ethnicity"]] = ["male", "white_nh"]
    keys.loc[1, ["sex", "ethnicity"]] = ["female", "hispanic"]
    m = model.mean(keys[RESIDENT_KEYS])
    assert np.allclose(m[0], m[1])
    with pytest.raises(KeyError):
        model.mean(keys[["sex", "ethnicity"]])


def test_percentiles(big_fit):
    data, model = big_fit
    pct = model.percentile(data[list(TRAITS)].to_numpy())
    assert pct.min() >= 0 and pct.max() <= 100
    assert np.allclose(np.average(pct, axis=0, weights=data.w), 50, atol=1.5)


# pipeline step

def test_add_big_five_deterministic(anes_dir):
    a, b, c = residents(), residents(), residents()
    meta, effects = anes.add_big_five(a, seed=42, prior_strength=20, directory=anes_dir)
    anes.add_big_five(b, seed=42, prior_strength=20, directory=anes_dir)
    anes.add_big_five(c, seed=43, prior_strength=20, directory=anes_dir)
    assert a.equals(b) and not a.equals(c)
    assert set(anes.BIG_FIVE_COLUMNS) <= set(a.columns)
    assert a[anes.SCORE_COLUMNS].stack().between(1, 7).all()
    assert a[anes.PCT_COLUMNS].stack().between(0, 100).all()
    assert a[anes.PCT_COLUMNS].dtypes.map(pd.api.types.is_integer_dtype).all()
    assert meta["respondents_by_year"] == {"2016": 600 - 55}
    assert set(effects.trait) == set(TRAITS)


def test_gating_without_files(tmp_path, capsys):
    res = residents()
    before = res.copy()
    assert anes.add_big_five(res, seed=42, prior_strength=20, directory=tmp_path) is None
    assert res.equals(before)  # no new columns
    out = capsys.readouterr().out
    assert "electionstudies.org" in out and "--only anes" in out and out.count("\n") == 1
