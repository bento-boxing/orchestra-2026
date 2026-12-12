"""Big Five (OCEAN) personality for the synthetic residents, fitted on ANES.

The American National Election Studies (ANES) Time Series asked the Ten-Item
Personality Inventory (TIPI; Gosling, Rentfrow & Swann 2003) in 2012 and 2016
(not in 2020 or 2024). We fit the five traits jointly on demographics + party +
ideology + Midwest, then draw every resident's five scores together from the
fitted mean plus the residual covariance (multivariate normal, seeded).

ANES microdata needs a free registered account and may not be redistributed, so
the files are NOT in git. Put them in `data/anes/raw/` (any sub-folder layout;
override with the ANES_RAW_DIR env var). Without them the pipeline and the jury
engine behave exactly as before: no Big Five columns, rule-based personality.

Variable names and codes below were checked against the official codebooks:
  [CB16] "ANES 2016 Time Series Study: User Guide and Codebook", version 20190904
         (anes_timeseries_2016_userguidecodebook.pdf). Page = the codebook's own
         "ANES 2016 Codebook - page N" footer.
  [CB12] "ANES 2012 Time Series Study: User Guide and Codebook", version 20160504
         (anes_timeseries_2012_userguidecodebook.pdf), same convention.
Missing-data codes are negative in both years ([CB16] user guide p.7 "Missing
data": -1 inapplicable ... -5 breakoff, -6 no post-election interview, -7 post
data deleted, -8 don't know, -9 refused; [CB12] user guide "Missing data codes":
-1 ... -9 likewise, -2 = "missing, see documentation"). We treat every value
outside a variable's valid codes as missing.
"""

from __future__ import annotations

import hashlib
import os
import re
import warnings
import zlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from pipeline.config import ROOT
from pipeline.population import AGE_BANDS, EDUC_ACS, ETHNICITIES

ANES_DIR_ENV_VAR = "ANES_RAW_DIR"
DEFAULT_ANES_DIR = "data/anes/raw"
ANES_URL = "https://electionstudies.org/data-center/"

# OCEAN order: this is the column order everywhere (model, residents.csv, persona).
TRAITS = ("openness", "conscientiousness", "extraversion", "agreeableness", "neuroticism")
SCALE_MIN, SCALE_MAX = 1.0, 7.0  # TIPI 7-point scale

# TIPI scoring key (Gosling et al. 2003, p.525): item number (1-10, in the order
# asked) and +1 for a normal item, -1 for a reverse-scored one (8 - x).
# Items: 1 extraverted, enthusiastic | 2 critical, quarrelsome | 3 dependable,
# self-disciplined | 4 anxious, easily upset | 5 open to new experiences, complex |
# 6 reserved, quiet | 7 sympathetic, warm | 8 disorganized, careless |
# 9 calm, emotionally stable | 10 conventional, uncreative.
# TIPI scores Emotional Stability (4R, 9); we store its opposite, Neuroticism (4, 9R).
TIPI_KEY: dict[str, tuple[tuple[int, int], tuple[int, int]]] = {
    "openness": ((5, +1), (10, -1)),
    "conscientiousness": ((3, +1), (8, -1)),
    "extraversion": ((1, +1), (6, -1)),
    "agreeableness": ((7, +1), (2, -1)),
    "neuroticism": ((4, +1), (9, -1)),
}

# Party / ideology / education codes are the same in 2012 and 2016.
PARTY_CODES = {1: "democrat", 2: "democrat", 3: "democrat", 4: "independent",  # leaners with party,
               5: "republican", 6: "republican", 7: "republican"}             # as in the GSS model
IDEOLOGY_CODES = {1: "liberal", 2: "liberal", 3: "liberal", 4: "moderate",
                  5: "conservative", 6: "conservative", 7: "conservative"}
NOT_THOUGHT = "not_thought"  # "Haven't thought much about this": kept as its own level
EDUC_CODES = {  # ANES "highest level of school" -> ACS B29002 categories (pipeline.population)
    1: "less_than_9th", 2: "less_than_9th", 3: "less_than_9th", 4: "less_than_9th",
    5: "9th_12th_no_diploma", 6: "9th_12th_no_diploma", 7: "9th_12th_no_diploma",
    8: "9th_12th_no_diploma",
    9: "high_school", 90: "high_school",  # 90 = "other specify given as: high school graduate"
    10: "some_college", 11: "associate", 12: "associate", 13: "bachelor",
    14: "graduate", 15: "graduate", 16: "graduate",
    # 95 "other specify" -> missing
}
RACE_CODES = {1: "white_nh", 2: "black_nh", 3: "asian_nh", 4: "other_nh", 5: "hispanic", 6: "other_nh"}
SEX_CODES = {1: "male", 2: "female"}  # 2016 also has 3 = "Other": missing (residents are binary)
MODE_CODES = {1: "face_to_face", 2: "web"}
MIDWEST_CODE = 2


@dataclass(frozen=True)
class AnesSpec:
    """Where each concept lives in one ANES Time Series year."""

    year: int
    weight: str
    mode: str
    age: str
    sex: str
    race: str
    educ: str
    party: str
    ideology: str
    ideology_not_thought: int
    region: str
    tipi: tuple[str, ...]  # the 10 TIPI items in TIPI order (1..10)

    @property
    def columns(self) -> list[str]:
        return [self.weight, self.mode, self.age, self.sex, self.race, self.educ, self.party,
                self.ideology, self.region, *self.tipi]


SPECS = {
    2016: AnesSpec(
        year=2016,
        weight="V160102",     # [CB16] p.15 post-election weight, full sample. TIPI is a post item;
                              # user guide p.6: "use the weight V160102" for post-election variables.
        mode="V160501",       # [CB16] p.24 mode of interview: 1 FTF/CASI, 2 web
        age="V161267",        # [CB16] p.426 respondent age (top-coded 90; -9 refused)
        sex="V161342",        # [CB16] p.556 self-identified gender: 1 male, 2 female, 3 other, -9
        race="V161310x",      # [CB16] p.511 summary race: 1 white nh, 2 black nh, 3 asian/NHPI nh,
                              #   4 native american nh, 5 hispanic, 6 other nh incl. multiple, -2
        educ="V161270",       # [CB16] p.434 highest level of school: 1-16, 90, 95, -9
        party="V161158x",     # [CB16] p.256 summary party ID: 1 strong Dem ... 7 strong Rep, -8, -9
        ideology="V161126",   # [CB16] p.203 7pt lib-con self-placement: 1-7, 99 haven't thought, -8, -9
        ideology_not_thought=99,
        region="V163003",     # [CB16] p.1407 census region: 1 NE, 2 Midwest, 3 South, 4 West
        # [CB16] pp.1338-1356, "POST: FTF CASI/WEB: TIPI ...": 1 extremely poorly ... 7 extremely
        # well; -5 breakoff, -6 no post interview, -7 post data deleted, -9 refused.
        tipi=("V162333",      # extraverted, enthusiastic   (TIPI_TIPIEXTRA, p.1338)
              "V162334",      # critical, quarrelsome       (TIPI_TIPICRIT,  p.1340)
              "V162335",      # dependable, self-disciplined (TIPI_TIPIDEP, p.1342)
              "V162336",      # anxious, easily upset       (TIPI_TIPIANX,   p.1344)
              "V162337",      # open to new experiences, complex (TIPI_TIPIOPEN, p.1346)
              "V162338",      # reserved, quiet             (TIPI_TIPIRESV,  p.1348)
              "V162339",      # sympathetic, warm           (TIPI_TIPIWARM,  p.1350)
              "V162340",      # disorganized, careless      (TIPI_TIPICLESS, p.1352)
              "V162341",      # calm, emotionally stable    (TIPI_TIPICALM,  p.1354)
              "V162342"),     # conventional, uncreative    (TIPI_TIPICONV,  p.1356)
    ),
    2012: AnesSpec(
        year=2012,
        weight="weight_full",          # [CB12] p.90 post-stratified weight, full sample (user guide
                                       #   §6: the one weight for combined FTF + web, pre or post)
        mode="mode",                   # [CB12] p.97: 1 FTF, 2 internet
        age="dem_age_r_x",             # [CB12] p.574 summary age (top-coded 90; -2 missing)
        sex="gender_respondent_x",     # [CB12] p.99 summary gender: 1 male, 2 female
        race="dem_raceeth_x",          # [CB12] p.692 summary race/ethnicity, same codes as 2016; -9
        educ="dem_edu",                # [CB12] p.579 highest level of school: 1-16, 95, -9
        party="pid_x",                 # [CB12] p.373 summary party ID: 1-7, -2 missing
        ideology="libcpre_self",       # [CB12] p.288 7pt lib-con: 1-7, -2 haven't thought, -8, -9
        ideology_not_thought=-2,
        region="sample_region",        # [CB12] p.1829 census region: 2 = North central (Midwest)
        # [CB12] pp.1754-1772, "CASI TIPI ...", post-election items 162.56-1..10, same 1-7 scale;
        # -6 no post interview, -7 partial post interview, -9 refused.
        tipi=("tipi_extra", "tipi_crit", "tipi_dep", "tipi_anx", "tipi_open",
              "tipi_resv", "tipi_warm", "tipi_disorg", "tipi_calm", "tipi_conv"),
    ),
}

# Model covariates. NEUTRAL ones are fitted as controls (so they don't bias the other
# effects) but every resident gets their national average, so they never shift a
# resident's personality: engine/persona.py's hard rule is that race/ethnicity and sex
# never influence personality scores. `year` and `mode` are survey artefacts.
FACTOR_LEVELS: dict[str, list[str]] = {
    "age_band": AGE_BANDS,
    "educ": EDUC_ACS,
    "party": ["democrat", "independent", "republican"],
    "ideology": ["liberal", "moderate", "conservative", NOT_THOUGHT],
    "midwest": ["midwest", "other_region"],
    "sex": ["male", "female"],
    "ethnicity": ETHNICITIES,
    "mode": list(MODE_CODES.values()),
    "year": [str(y) for y in sorted(SPECS)],
}
NEUTRAL = ("sex", "ethnicity", "mode", "year")
RESIDENT_FACTORS = tuple(f for f in FACTOR_LEVELS if f not in NEUTRAL)

# residents.csv columns (see DATA_DICTIONARY.md)
SCORE_COLUMNS = [f"big5_{t}" for t in TRAITS]          # 1-7 TIPI scale, 2 decimals
PCT_COLUMNS = [f"big5_{t}_pct" for t in TRAITS]        # 0-100 percentile among US adults
BIG_FIVE_COLUMNS = [c for t in TRAITS for c in (f"big5_{t}", f"big5_{t}_pct")]

STREAM = zlib.crc32(b"big_five")  # separate RNG stream: never disturbs the existing draws


def raw_dir() -> Path:
    """$ANES_RAW_DIR, else data/anes/raw (relative paths are taken from the repo root)."""
    p = Path(os.environ.get(ANES_DIR_ENV_VAR, DEFAULT_ANES_DIR))
    return p if p.is_absolute() else ROOT / p


def _shown(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def missing_message(directory: Path | None = None) -> str:
    d = _shown(directory or raw_dir())
    return (
        f"Big Five personality skipped: no ANES 2012/2016 Time Series data file in {d}/ "
        f"(personality stays rule-based). To add it: register (free) at {ANES_URL}, download "
        f"the 2016 Time Series (and optionally 2012) in Stata .dta or CSV format, unzip into "
        f"{d}/, then run `uv run python -m pipeline.fetch config/storm_lake.toml --only anes` "
        f"and `uv run python -m pipeline.population config/storm_lake.toml`. See README.md."
    )


# --------------------------------------------------------------------------
# Finding and reading the files
# --------------------------------------------------------------------------

DATA_SUFFIXES = (".dta", ".csv", ".tsv", ".txt")
_VERSION_SUFFIX = re.compile(r"_stata\d+$", re.IGNORECASE)  # anes_..._Stata12.dta duplicates


@dataclass(frozen=True)
class AnesFile:
    path: Path
    year: int

    def sha256(self) -> str:
        h = hashlib.sha256()
        with open(self.path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()


def _sep(path: Path) -> str:
    with open(path, encoding="latin-1") as f:
        first = f.readline()
    return "|" if "|" in first else "\t" if "\t" in first else ","


def _header(path: Path) -> list[str]:
    try:
        if path.suffix.lower() == ".dta":
            with warnings.catch_warnings():  # ANES .dta labels trigger a latin-1 UnicodeWarning
                warnings.simplefilter("ignore")
                with pd.io.stata.StataReader(path) as r:
                    return list(r.variable_labels())
        return list(pd.read_csv(path, sep=_sep(path), nrows=0, encoding="latin-1").columns)
    except Exception:  # not a readable table (e.g. a readme .txt)
        return []


def _lookup(columns: list[str]) -> dict[str, str]:
    """Case-insensitive name -> actual column name (files differ: V162333 vs v162333)."""
    return {c.lower(): c for c in columns}


def detect_year(columns: list[str]) -> int | None:
    cols = _lookup(columns)
    for year, spec in SPECS.items():
        if all(c.lower() in cols for c in spec.columns):
            return year
    return None


def _preference(path: Path) -> tuple:
    # unsuffixed before _StataNN copies; .dta before text; then shorter, then alphabetical
    return (bool(_VERSION_SUFFIX.search(path.stem)), DATA_SUFFIXES.index(path.suffix.lower()),
            len(str(path)), str(path))


def find_files(directory: Path | None = None) -> list[AnesFile]:
    """One data file per ANES year found anywhere under `directory` (recursive)."""
    d = directory or raw_dir()
    if not d.is_dir():
        return []
    candidates = sorted((p for p in d.rglob("*") if p.is_file() and p.suffix.lower() in DATA_SUFFIXES),
                        key=_preference)
    found: dict[int, AnesFile] = {}
    for p in candidates:
        if len(found) == len(SPECS):
            break
        year = detect_year(_header(p))
        if year is not None and year not in found:
            found[year] = AnesFile(p, year)
    return [found[y] for y in sorted(found)]


def read_raw(f: AnesFile) -> pd.DataFrame:
    """The spec's columns from one file, numeric, renamed to the codebook spelling."""
    spec = SPECS[f.year]
    actual = _lookup(_header(f.path))
    use = [actual[c.lower()] for c in spec.columns]
    if f.path.suffix.lower() == ".dta":
        with warnings.catch_warnings():  # see _header
            warnings.simplefilter("ignore")
            df = pd.read_stata(f.path, columns=use, convert_categoricals=False)
    else:
        df = pd.read_csv(f.path, sep=_sep(f.path), usecols=use, encoding="latin-1", low_memory=False)
    df.columns = [spec.columns[use.index(c)] for c in df.columns]
    return df.apply(pd.to_numeric, errors="coerce")


# --------------------------------------------------------------------------
# Recoding
# --------------------------------------------------------------------------

def score_tipi(items: pd.DataFrame) -> pd.DataFrame:
    """10 TIPI items (columns in TIPI order 1..10, ANES codes) -> 5 trait scores on 1-7.

    Codes outside 1..7 (ANES missing codes -1..-9) are missing; a trait is missing if
    either of its two items is. Reverse-scored items become 8 - x; trait = mean of pair.
    """
    vals = items.to_numpy(dtype=float)
    vals = np.where((vals >= 1) & (vals <= 7) & (vals == np.round(vals)), vals, np.nan)
    out = {}
    for trait, pair in TIPI_KEY.items():
        scored = [vals[:, i - 1] if sign > 0 else 8 - vals[:, i - 1] for i, sign in pair]
        out[trait] = (scored[0] + scored[1]) / 2
    return pd.DataFrame(out, index=items.index)[list(TRAITS)]


def recode(raw: pd.DataFrame, spec: AnesSpec) -> pd.DataFrame:
    """ANES codes -> pipeline categories + 5 traits + weight. Rows with anything missing dropped."""
    out = pd.DataFrame(index=raw.index)
    out["year"] = str(spec.year)
    out["w"] = raw[spec.weight].where(raw[spec.weight] > 0)
    out["mode"] = raw[spec.mode].map(MODE_CODES)
    age = raw[spec.age].where(raw[spec.age] >= 18)
    out["age_band"] = pd.cut(age, [17, 29, 44, 64, 200], labels=AGE_BANDS).astype(object)
    out["sex"] = raw[spec.sex].map(SEX_CODES)
    out["ethnicity"] = raw[spec.race].map(RACE_CODES)
    out["educ"] = raw[spec.educ].map(EDUC_CODES)
    out["party"] = raw[spec.party].map(PARTY_CODES)
    ideo = raw[spec.ideology]
    out["ideology"] = ideo.map(IDEOLOGY_CODES).where(ideo != spec.ideology_not_thought, NOT_THOUGHT)
    out["midwest"] = np.where(raw[spec.region] == MIDWEST_CODE, "midwest",
                              np.where(raw[spec.region].between(1, 4), "other_region", None))
    out = out.join(score_tipi(raw[list(spec.tipi)]))
    return out.dropna().reset_index(drop=True)


def load_anes(files: list[AnesFile]) -> pd.DataFrame:
    """All years stacked. Weights are rescaled to mean 1 within each year, so each
    year counts by its number of usable respondents."""
    parts = []
    for f in files:
        d = recode(read_raw(f), SPECS[f.year])
        d["w"] = d.w / d.w.mean()
        parts.append(d)
    return pd.concat(parts, ignore_index=True)


# --------------------------------------------------------------------------
# Model: weighted multivariate ridge regression (partial pooling) + residual covariance
# --------------------------------------------------------------------------

def _design(keys: pd.DataFrame, factors: dict[str, list[str]],
            fixed: dict[str, np.ndarray] | None = None) -> np.ndarray:
    """Intercept + one-hot block per factor. A factor in `fixed` gets the given
    level shares for every row instead (used for the neutral covariates)."""
    blocks = [np.ones((len(keys), 1))]
    for f, levels in factors.items():
        if fixed and f in fixed:
            blocks.append(np.tile(fixed[f], (len(keys), 1)))
        else:
            col = keys[f].astype(str).to_numpy()
            unknown = set(col) - set(levels)
            if unknown:
                raise ValueError(f"{f}: unknown level(s) {sorted(unknown)}")
            blocks.append((col[:, None] == np.array(levels)[None, :]).astype(float))
    return np.hstack(blocks)


@dataclass
class BigFiveModel:
    factors: dict[str, list[str]]
    beta: np.ndarray            # (1 + sum levels) x 5
    resid_cov: np.ndarray       # 5 x 5
    neutral_shares: dict[str, np.ndarray]
    cdf_values: list[np.ndarray]   # per trait: sorted distinct national scores
    cdf_mid: list[np.ndarray]      # per trait: weighted mid-rank CDF at those values
    national_mean: np.ndarray
    national_sd: np.ndarray
    national_corr: np.ndarray
    n: int
    n_by_year: dict[str, int]
    prior_strength: float

    def mean(self, keys: pd.DataFrame) -> np.ndarray:
        """Conditional mean of the 5 traits for each row (columns RESIDENT_FACTORS)."""
        return _design(keys, self.factors, self.neutral_shares) @ self.beta

    def sample(self, keys: pd.DataFrame, rng: np.random.Generator) -> np.ndarray:
        """Joint draw: mean + residual ~ MVN(0, resid_cov), clipped to the 1-7 scale."""
        chol = np.linalg.cholesky(self.resid_cov)
        z = rng.standard_normal((len(keys), len(TRAITS)))
        return np.clip(self.mean(keys) + z @ chol.T, SCALE_MIN, SCALE_MAX)

    def percentile(self, scores: np.ndarray) -> np.ndarray:
        """0-100 percentile of each score among US adults (weighted ANES distribution)."""
        return np.column_stack([100 * np.interp(scores[:, i], self.cdf_values[i], self.cdf_mid[i])
                                for i in range(len(TRAITS))])

    def effects(self) -> pd.DataFrame:
        """Long table: factor, level, trait, effect in 1-7 scale points (shrunk one-hot
        coefficient; roughly the level's deviation from the overall mean)."""
        rows, j = [], 1
        for f, levels in self.factors.items():
            for lv in levels:
                for t, trait in enumerate(TRAITS):
                    rows.append((f, lv, trait, round(float(self.beta[j, t]), 4), f in NEUTRAL))
                j += 1
        return pd.DataFrame(rows, columns=["factor", "level", "trait", "effect", "neutralised"])

    def resid_corr(self) -> np.ndarray:
        sd = np.sqrt(np.diag(self.resid_cov))
        return self.resid_cov / np.outer(sd, sd)


def fit(data: pd.DataFrame, prior_strength: float) -> BigFiveModel:
    """Weighted multivariate regression of the 5 traits on one-hot main effects.

    Every level's effect gets a ridge penalty `prior_strength` (in respondents), i.e. a
    Gaussian prior centred on zero: small groups are pulled toward the overall mean,
    the same partial-pooling idea as the GSS attitude model. The intercept is free.
    Same design for all 5 outcomes, so the joint (SUR) fit equals 5 weighted fits;
    the joint part is the residual covariance used for sampling.
    """
    factors = {f: lv for f, lv in FACTOR_LEVELS.items()
               if f not in ("year", "mode") or data[f].nunique() > 1}
    w = data.w.to_numpy(dtype=float)
    w = w / w.mean()
    X = _design(data, factors)
    Y = data[list(TRAITS)].to_numpy(dtype=float)
    penalty = np.full(X.shape[1], float(prior_strength))
    penalty[0] = 0.0
    XtW = X.T * w
    beta = np.linalg.solve(XtW @ X + np.diag(penalty), XtW @ Y)
    resid = Y - X @ beta
    cov = (resid.T * w) @ resid / w.sum()

    neutral = {}
    for f in factors:
        if f in NEUTRAL:
            shares = pd.Series(w).groupby(data[f].to_numpy()).sum()
            neutral[f] = (shares.reindex(factors[f]).fillna(0) / w.sum()).to_numpy()

    values, mids = [], []
    for i in range(len(TRAITS)):
        s = pd.Series(w).groupby(Y[:, i]).sum().sort_index()
        p = s.to_numpy() / s.sum()
        values.append(s.index.to_numpy(dtype=float))
        mids.append(np.cumsum(p) - p / 2)
    mean = (Y.T * w).sum(axis=1) / w.sum()
    cov_all = ((Y - mean).T * w) @ (Y - mean) / w.sum()
    sd = np.sqrt(np.diag(cov_all))
    return BigFiveModel(
        factors=factors, beta=beta, resid_cov=cov, neutral_shares=neutral,
        cdf_values=values, cdf_mid=mids, national_mean=mean, national_sd=sd,
        national_corr=cov_all / np.outer(sd, sd), n=len(data),
        n_by_year={str(k): int(v) for k, v in data.year.value_counts().sort_index().items()},
        prior_strength=float(prior_strength),
    )


# --------------------------------------------------------------------------
# Pipeline entry point (called from pipeline.population)
# --------------------------------------------------------------------------

def add_big_five(res: pd.DataFrame, *, seed: int, prior_strength: float,
                 directory: Path | None = None) -> tuple[dict, pd.DataFrame] | None:
    """Add BIG_FIVE_COLUMNS to `res` in place. Returns (meta, effects table), or None
    (after printing how to get the data) when no ANES file is available."""
    files = find_files(directory)
    if not files:
        print(missing_message(directory))
        return None
    data = load_anes(files)
    model = fit(data, prior_strength)
    keys = pd.DataFrame({f: res[f].to_numpy() for f in RESIDENT_FACTORS if f != "midwest"})
    keys["midwest"] = res["midwest"].to_numpy() if "midwest" in res else "midwest"
    rng = np.random.default_rng([seed, STREAM])
    scores = model.sample(keys, rng)
    pct = model.percentile(scores)
    for i, t in enumerate(TRAITS):
        res[f"big5_{t}"] = scores[:, i].round(2)
        res[f"big5_{t}_pct"] = np.rint(pct[:, i]).astype(int)

    r = lambda a: np.round(a, 3).tolist()  # noqa: E731
    meta = {
        "source": "ANES Time Series TIPI (Gosling et al. 2003)",
        "files": [{"file": f.path.name, "year": f.year, "sha256": f.sha256()} for f in files],
        "respondents_used": model.n,
        "respondents_by_year": model.n_by_year,
        "traits": list(TRAITS),
        "scale": "1-7 TIPI scale; *_pct = percentile among US adults (weighted ANES)",
        "covariates": list(RESIDENT_FACTORS),
        "neutralised_covariates": [f for f in model.factors if f in NEUTRAL],
        "prior_strength": model.prior_strength,
        "national_mean": dict(zip(TRAITS, r(model.national_mean))),
        "national_sd": dict(zip(TRAITS, r(model.national_sd))),
        "national_corr": r(model.national_corr),
        "residual_sd": dict(zip(TRAITS, r(np.sqrt(np.diag(model.resid_cov))))),
        "residual_corr": r(model.resid_corr()),
        "residents_mean": dict(zip(TRAITS, r(scores.mean(axis=0)))),
    }
    print(f"[7] Big Five from ANES {', '.join(f'{y} (n={n:,})' for y, n in model.n_by_year.items())}: "
          f"sampled 5 traits for every resident")
    return meta, model.effects()
