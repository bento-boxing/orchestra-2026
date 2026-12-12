"""Build the synthetic jury pool for a venue.

Usage:
    uv run python -m pipeline.population config/storm_lake.toml

Steps (see DATA_SOURCES.md section 3):
  1. Filter ACS PUMS microdata to the jury-eligible (citizens 18+, not institutionalised).
  2. Rake (IPF) the record weights separately to the TOWN and the REST OF COUNTY
     jury-pool totals from the ACS tables.
  3. Integerise the weights -> one row per synthetic eligible resident.
  4. Fit an attitude model on the General Social Survey with partial pooling
     ("MRP-lite"), conditioned on party ID.
  5. Calibrate party ID so the population reproduces the county's 2024 vote.
  6. Sample every resident's party and attitudes (seeded).
  7. Optional: Big Five personality fitted on ANES (pipeline/anes.py), only if the
     registration-only ANES files are in data/anes/raw/.

Writes CSVs to data/<venue>/processed/ (see DATA_DICTIONARY.md).
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from pipeline.config import load

# --------------------------------------------------------------------------
# Category definitions shared by PUMS (population) and GSS (attitudes)
# --------------------------------------------------------------------------

AGE_BANDS = ["18-29", "30-44", "45-64", "65+"]
ETHNICITIES = ["white_nh", "hispanic", "black_nh", "asian_nh", "other_nh"]
EDUC_ACS = [  # matches ACS table B29002
    "less_than_9th", "9th_12th_no_diploma", "high_school", "some_college",
    "associate", "bachelor", "graduate",
]
# GSS has no separate Asian category; attitude cells fold asian_nh into other_nh.
ETH_FOR_ATTITUDES = {"white_nh": "white_nh", "hispanic": "hispanic", "black_nh": "black_nh",
                     "asian_nh": "other_nh", "other_nh": "other_nh"}
EDUC_GSS = {  # ACS education -> GSS 'degree' categories
    "less_than_9th": "less_than_hs", "9th_12th_no_diploma": "less_than_hs",
    "high_school": "high_school", "some_college": "high_school",
    "associate": "associate", "bachelor": "bachelor", "graduate": "graduate",
}

def areas(v) -> dict[str, dict[str, str]]:
    """The two parts of the county the pool is raked to: the town, and the rest of the county."""
    return {
        v.town_area_id: {"name": f"{v.town} ({v.place_type})", "community": v.town_community},
        v.rural_area_id: {"name": f"Rest of {v.county_name}", "community": "rural"},
    }

# Attitudes we model, with GSS source variable and category mapping.
ATTITUDES = {
    "party": ("partyid", {0: "democrat", 1: "democrat", 2: "democrat", 3: "independent",
                          4: "republican", 5: "republican", 6: "republican", 7: "independent"}),
    "ideology": ("polviews", {1: "liberal", 2: "liberal", 3: "liberal", 4: "moderate",
                              5: "conservative", 6: "conservative", 7: "conservative"}),
    "gun_in_home": ("owngun", {1: "yes", 2: "no"}),
    "gun_permit_law": ("gunlaw", {1: "favor", 2: "oppose"}),
    "death_penalty": ("cappun", {1: "favor", 2: "oppose"}),
    "courts_harshness": ("courts", {1: "too_harsh", 2: "not_harsh_enough", 3: "about_right"}),
    "police_force_ok": ("polhitok", {1: "yes", 2: "no"}),
    "afraid_at_night": ("fear", {1: "yes", 2: "no"}),
    "trust_in_people": ("trust", {1: "can_trust", 2: "cant_be_too_careful", 3: "depends"}),
    "immigration_level": ("letin1a", {1: "increase", 2: "increase", 3: "same",
                                      4: "reduce", 5: "reduce"}),
    "confidence_supreme_court": ("conjudge", {1: "great_deal", 2: "only_some", 3: "hardly_any"}),
    "religious_attendance": ("attend", {0: "rarely_never", 1: "rarely_never", 2: "rarely_never",
                                        3: "sometimes", 4: "sometimes", 5: "sometimes",
                                        6: "weekly_plus", 7: "weekly_plus", 8: "weekly_plus"}),
    "religion": ("relig", {1: "protestant", 2: "catholic", 3: "other", 4: "none", 5: "other",
                           6: "other", 7: "other", 8: "other", 9: "other", 10: "other",
                           11: "protestant", 12: "other", 13: "protestant"}),
}

# Back-off chains for partial pooling: most general first. A cell's estimate
# is shrunk toward its parent (one dimension fewer).
PARTY_CHAIN = ["ethnicity", "community", "educ", "age_band", "midwest", "sex"]
ATTITUDE_CHAIN = ["party"] + PARTY_CHAIN


# --------------------------------------------------------------------------
# 1. PUMS -> eligible templates
# --------------------------------------------------------------------------

def load_dictionary(path) -> dict[str, dict[str, str]]:
    df = pd.read_csv(path, header=None, dtype=str, encoding="latin-1",
                     names=list(range(7)), on_bad_lines="skip")
    df = df[(df[0] == "VAL") & (df[4] == df[5])]
    out: dict[str, dict[str, str]] = {}
    for var, code, label in zip(df[1], df[4], df[6]):
        out.setdefault(var, {})[code] = label
    return out


def code(series: pd.Series, width: int) -> pd.Series:
    return series.fillna("").astype(str).str.replace(r"\.0$", "", regex=True).str.zfill(width)


def works_in_key_industry(indp: pd.Series, v) -> pd.Series:
    """The `works_in_meatpacking` flag: PUMS INDP code is one of the venue's key-industry codes
    (config [economy] key_industry_codes; Storm Lake: 1180, animal slaughtering and processing).
    The column keeps its Storm Lake name for every venue so graph/ and web/ keep working."""
    return indp.isin(v.key_industry.codes)


def build_templates(v, dic) -> pd.DataFrame:
    raw = v.raw_dir
    p = pd.read_csv(raw / f"pums_{v.pums_year}_5yr_p_puma.csv", dtype=str)
    h = pd.read_csv(raw / f"pums_{v.pums_year}_5yr_h_puma.csv", dtype=str)
    h = h.drop(columns=[c for c in ("PUMA", "PUMA10", "PUMA20") if c in h.columns])
    p = p.merge(h, on="SERIALNO", how="left")

    age = p.AGEP.astype(int)
    elig = p[(age >= 18) & (p.CIT != "5") & (p.RELSHIPP != "37")].copy()

    t = pd.DataFrame(index=elig.index)
    t["template_id"] = elig.SERIALNO + "-" + elig.SPORDER.str.zfill(2)
    t["pums_serialno"] = elig.SERIALNO
    t["pums_weight"] = elig.PWGTP.astype(float)
    t["survey_year"] = elig.SERIALNO.str[:4].astype(int)
    t["age"] = elig.AGEP.astype(int)
    t["age_band"] = pd.cut(t.age, [17, 29, 44, 64, 200], labels=AGE_BANDS).astype(str)
    t["sex"] = elig.SEX.map({"1": "male", "2": "female"})

    rac = elig.RAC1P
    t["ethnicity"] = np.select(
        [elig.HISP != "01", rac == "1", rac == "2", rac == "6"],
        ["hispanic", "white_nh", "black_nh", "asian_nh"], "other_nh")
    t["race_detail"] = code(elig.RAC1P, 1).map(dic["RAC1P"])
    t["hispanic_origin"] = code(elig.HISP, 2).map(dic["HISP"])

    s = elig.SCHL.astype(int)
    t["educ"] = pd.cut(s, [0, 11, 15, 17, 19, 20, 21, 24], labels=EDUC_ACS).astype(str)
    t["educ_detail"] = code(elig.SCHL, 2).map(dic["SCHL"])

    t["citizenship"] = np.where(elig.CIT == "4", "naturalized", "native_born")
    pob = code(elig.POBP, 3)
    t["birthplace_code"] = pob
    t["birthplace"] = pob.map(dic["POBP"])
    t["born_in_state"] = pob.astype(int) == int(v.state_fips)
    t["born_in_us"] = pob.astype(int) < 100
    yoep = pd.to_numeric(elig.YOEP, errors="coerce")
    t["year_of_entry_us"] = yoep.astype("Int64")
    t["moved_in_last_year"] = elig.MIG.isin(["2", "3"])  # 1 = same house

    anc = code(elig.ANC1P, 3)
    t["ancestry_code"] = anc
    t["ancestry"] = anc.map(dic["ANC1P"])
    lan = code(elig.LANP, 4)
    t["home_language_code"] = np.where(elig.LANP.notna(), lan, "")
    t["home_language"] = np.where(elig.LANP.notna(), lan.map(dic["LANP"]), "English only")
    t["english_ability"] = code(elig.ENG, 1).map(dic["ENG"]).fillna("Speaks only English")

    t["marital_status"] = code(elig.MAR, 1).map(dic["MAR"])
    t["employment_status"] = code(elig.ESR, 1).map(dic["ESR"])
    t["class_of_worker"] = code(elig.COW, 1).map(dic["COW"])
    ind = code(elig.INDP, 4)
    t["industry_code"] = np.where(elig.INDP.notna(), ind, "")
    t["industry"] = np.where(elig.INDP.notna(), ind.map(dic["INDP"]), "")
    occ = code(elig.OCCP, 4)
    t["occupation_code"] = np.where(elig.OCCP.notna(), occ, "")
    t["occupation"] = np.where(elig.OCCP.notna(), occ.map(dic["OCCP"]), "")
    t["works_in_meatpacking"] = works_in_key_industry(elig.INDP, v)
    t["works_in_agriculture"] = elig.INDP.fillna("").str.startswith(("01", "02")) | (
        t.industry.str.startswith("AGR"))
    t["personal_income"] = pd.to_numeric(elig.PINCP, errors="coerce").astype("Int64")
    t["veteran"] = elig.MIL == "2"
    t["has_disability"] = elig.DIS == "1"
    t["hearing_difficulty"] = elig.DEAR == "1"

    t["in_group_quarters"] = elig.RELSHIPP == "38"  # e.g. college dorms
    t["household_size"] = pd.to_numeric(elig.NP, errors="coerce").astype("Int64")
    t["lives_alone"] = elig.HHT.isin(["4", "6"])
    t["children_in_household"] = elig.HUPAC.isin(["1", "2", "3"])
    t["homeowner"] = elig.TEN.isin(["1", "2"])
    t["lot_10_acres_plus"] = elig.ACR == "3"
    t["household_income"] = pd.to_numeric(elig.HINCP, errors="coerce").astype("Int64")
    t["relationship_to_householder"] = code(elig.RELSHIPP, 2).map(dic["RELSHIPP"])
    return t.reset_index(drop=True)


# --------------------------------------------------------------------------
# 2. Raking targets and IPF
# --------------------------------------------------------------------------

def acs_targets(v) -> dict[str, dict[str, dict[str, float]]]:
    acs = json.loads((v.raw_dir / f"acs_{v.acs_release}.json").read_text())
    town = acs["data"][f"16000US{v.state_fips}{v.place_fips}"]
    county = acs["data"][f"05000US{v.county_geoid}"]

    def margins(d):
        e = lambda c: float(d[c[:-3]]["estimate"][c])
        cit18 = lambda t: e(f"{t}009") + e(f"{t}011") + e(f"{t}020") + e(f"{t}022")
        total = e("B29001001")
        hisp, wnh = cit18("B05003I"), cit18("B05003H")
        return {
            "age_band": dict(zip(AGE_BANDS, [e(f"B2900100{i}") for i in range(2, 6)])),
            "sex": {"male": e("B05003009") + e("B05003011"),
                    "female": e("B05003020") + e("B05003022")},
            "eth3": {"hispanic": hisp, "white_nh": wnh, "other": total - hisp - wnh},
            "educ": dict(zip(EDUC_ACS, [e(f"B2900200{i}") for i in range(2, 9)])),
            "_total": {"total": total},
        }

    mt, mc = margins(town), margins(county)
    rural = {dim: {k: mc[dim][k] - mt[dim][k] for k in mc[dim]} for dim in mc}
    return {v.town_area_id: mt, v.rural_area_id: rural}


def rake(df: pd.DataFrame, base_w: np.ndarray, targets: dict, tol=1e-8, max_iter=500):
    total = targets["_total"]["total"]
    dims = [d for d in targets if not d.startswith("_")]
    # Make every margin sum to the same total (ACS tables differ slightly).
    norm = {d: {k: max(x, 0.0) * total / sum(max(y, 0) for y in targets[d].values())
                for k, x in targets[d].items()} for d in dims}
    w = base_w * total / base_w.sum()
    for it in range(max_iter):
        max_dev = 0.0
        for d in dims:
            cur = pd.Series(w).groupby(df[d].values).sum()
            for k, tgt in norm[d].items():
                c = cur.get(k, 0.0)
                if c > 0:
                    mask = (df[d] == k).values
                    w[mask] *= tgt / c
                    max_dev = max(max_dev, abs(c - tgt) / total)
        if max_dev < tol:
            return w, it + 1
    return w, max_iter


def integerise(w: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Truncate-replicate-sample: floor each weight, then fill the remainder
    by sampling records in proportion to their fractional parts."""
    n_total = int(round(w.sum()))
    counts = np.floor(w).astype(int)
    frac = w - counts
    need = n_total - counts.sum()
    if need > 0:
        extra = rng.choice(len(w), size=need, replace=False, p=frac / frac.sum())
        counts[extra] += 1
    return counts


# --------------------------------------------------------------------------
# 4. Attitude model on GSS (partial pooling)
# --------------------------------------------------------------------------

def load_gss(v) -> pd.DataFrame:
    g = pd.concat([pd.read_csv(v.raw_dir / f"gss_{y}_subset.csv") for y in v.gss_years],
                  ignore_index=True)
    out = pd.DataFrame(index=g.index)
    out["w"] = g.wtssps.fillna(1.0)
    out["age_band"] = pd.cut(g.age, [17, 29, 44, 64, 200], labels=AGE_BANDS).astype(str)
    out["sex"] = g.sex.map({1: "male", 2: "female"})
    out["ethnicity"] = np.select(
        [g.hispanic > 1, g.race == 1, g.race == 2], ["hispanic", "white_nh", "black_nh"],
        "other_nh")
    out["educ"] = g.degree.map({0: "less_than_hs", 1: "high_school", 2: "associate",
                                3: "bachelor", 4: "graduate"})
    out["midwest"] = np.where(g.region == 2, "midwest", "other_region")
    out["community"] = pd.cut(g.xnorcsiz, [0, 6, 8, 10],
                              labels=["urban_suburban", "small_city_town", "rural"]).astype(str)
    for name, (var, mapping) in ATTITUDES.items():
        out[name] = g[var].map(mapping)
    return out[out.age_band != "nan"]


def pooled_probs(gss: pd.DataFrame, outcome: str, chain: list[str], keys: pd.DataFrame,
                 k: float) -> tuple[pd.DataFrame, list[str]]:
    """For each row of `keys` (one per cell), return P(category) using a chain of
    nested cells, each shrunk toward its parent with prior strength k."""
    d = gss[gss[outcome].notna()]
    cats = sorted(d[outcome].unique())
    overall = d.groupby(outcome).w.sum().reindex(cats, fill_value=0)
    probs = np.tile((overall / overall.sum()).values, (len(keys), 1))
    for depth in range(1, len(chain) + 1):
        dims = chain[:depth]
        wsum = d.groupby(dims + [outcome]).w.sum().unstack(fill_value=0).reindex(
            columns=cats, fill_value=0)
        n = d.groupby(dims).size()
        idx = pd.MultiIndex.from_frame(keys[dims]) if depth > 1 else pd.Index(keys[dims[0]])
        cell_w = wsum.reindex(idx).fillna(0).values
        cell_n = n.reindex(idx).fillna(0).values[:, None]
        row_tot = cell_w.sum(axis=1, keepdims=True)
        p_hat = np.divide(cell_w, row_tot, out=np.zeros_like(cell_w), where=row_tot > 0)
        probs = (cell_n * p_hat + k * probs) / (cell_n + k)
    return pd.DataFrame(probs, columns=cats, index=keys.index), cats


def solve_party_offset(p: pd.DataFrame, weights: np.ndarray, target_gop_2party: float) -> float:
    """Find delta so that, after multiplying P(rep) by e^delta and P(dem) by e^-delta
    (and renormalising), weighted R/(R+D) equals the county's vote."""
    def share(delta):
        q = adjust_party(p, delta)
        r = (q["republican"] * weights).sum()
        dm = (q["democrat"] * weights).sum()
        return r / (r + dm)
    lo, hi = -5.0, 5.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if share(mid) < target_gop_2party:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def adjust_party(p: pd.DataFrame, delta: float) -> pd.DataFrame:
    q = p.copy()
    q["republican"] *= np.exp(delta)
    q["democrat"] *= np.exp(-delta)
    return q.div(q.sum(axis=1), axis=0)


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main() -> None:
    v = load(sys.argv[1])
    seed = v.raw["population"]["seed"]
    k = float(v.raw["population"]["prior_strength"])
    rng = np.random.default_rng(seed)
    area_info = areas(v)
    out = v.processed_dir
    out.mkdir(parents=True, exist_ok=True)

    dic = load_dictionary(v.raw_dir / f"pums_{v.pums_year}_5yr_dictionary.csv")
    templates = build_templates(v, dic)
    templates["eth3"] = np.where(templates.ethnicity.isin(["hispanic", "white_nh"]),
                                 templates.ethnicity, "other")
    print(f"[1] {len(templates):,} jury-eligible PUMS records (templates)")

    # 2. rake per area
    targets = acs_targets(v)
    weights = {}
    for area, tg in targets.items():
        w, iters = rake(templates, templates.pums_weight.values.copy(), tg)
        weights[area] = w
        templates[f"weight_{area}"] = w.round(4)
        print(f"[2] raked {area}: {w.sum():,.0f} people, converged in {iters} iterations")

    # 3. integerise -> residents
    parts = []
    for area, w in weights.items():
        counts = integerise(w, rng)
        rows = templates.loc[templates.index.repeat(counts)].copy()
        rows["area_id"] = area
        rows["community"] = area_info[area]["community"]
        parts.append(rows)
    res = pd.concat(parts, ignore_index=True)
    res = res.sample(frac=1, random_state=seed).reset_index(drop=True)  # shuffle IDs
    res.insert(0, "resident_id", [f"{v.resident_id_prefix}-{i:05d}" for i in range(1, len(res) + 1)])
    print(f"[3] {len(res):,} synthetic residents "
          f"({(res.area_id == v.town_area_id).sum():,} town / "
          f"{(res.area_id == v.rural_area_id).sum():,} rural)")

    # 4. attitude model
    gss = load_gss(v)
    res["eth_att"] = res.ethnicity.map(ETH_FOR_ATTITUDES)
    res["educ_att"] = res.educ.map(EDUC_GSS)
    res["midwest"] = "midwest" if v.census_region == "midwest" else "other_region"  # GSS region split
    cell_cols = {"ethnicity": "eth_att", "educ": "educ_att", "community": "community",
                 "age_band": "age_band", "midwest": "midwest", "sex": "sex"}
    demo_keys = res[list(cell_cols.values())].rename(columns={v_: k_ for k_, v_ in cell_cols.items()})

    p_party, party_cats = pooled_probs(gss, "party", PARTY_CHAIN, demo_keys, k)

    # 5. calibrate to county two-party vote
    el = pd.read_csv(v.raw_dir / "county_pres_summary.csv")
    last = el.sort_values("year").iloc[-1]
    target = last.votes_gop / (last.votes_gop + last.votes_dem)
    before = (p_party.republican.sum() / (p_party.republican.sum() + p_party.democrat.sum()))
    delta = solve_party_offset(p_party, np.ones(len(res)), target)
    p_party = adjust_party(p_party, delta)
    print(f"[5] party calibration: uncalibrated R share {before:.1%} -> target {target:.1%} "
          f"({int(last.year)}), logit offset {delta:+.3f}")

    # 6. sample party, then all other attitudes conditioned on party
    def draw(probs: pd.DataFrame) -> np.ndarray:
        cum = probs.values.cumsum(axis=1)
        u = rng.random(len(probs))[:, None]
        return np.array(probs.columns)[(u > cum).sum(axis=1).clip(max=len(probs.columns) - 1)]

    res["party"] = draw(p_party)
    att_keys = demo_keys.copy()
    att_keys["party"] = res.party.values
    seg_cols = ["party"] + PARTY_CHAIN
    res["segment_id"] = att_keys[seg_cols].astype(str).agg("|".join, axis=1)

    seg_prob_rows = []
    for name in ATTITUDES:
        if name == "party":
            probs, cats = p_party, party_cats
            probs_seg = pd.concat([res[["segment_id"]], probs], axis=1)
        else:
            probs, cats = pooled_probs(gss, name, ATTITUDE_CHAIN, att_keys, k)
            res[name] = draw(probs)
            probs_seg = pd.concat([res[["segment_id"]], probs], axis=1)
        agg = probs_seg.groupby("segment_id")[cats].first()
        for seg, row in agg.iterrows():
            for c in cats:
                seg_prob_rows.append((seg, name, c, round(float(row[c]), 4)))
    print(f"[6] sampled {len(ATTITUDES)} attitudes for every resident")

    # 7. Big Five personality from ANES. Optional: skipped (outputs unchanged) without
    #    the registration-only ANES files. Own RNG stream, so steps 1-6 are unaffected.
    from pipeline import anes  # imported here: pipeline.anes imports this module
    big5 = anes.add_big_five(res, seed=seed, prior_strength=k)

    # ---- write outputs ----
    segments = att_keys.assign(segment_id=res.segment_id.values).drop_duplicates("segment_id")
    segments = segments[["segment_id"] + seg_cols]
    seg_size = res.segment_id.value_counts()
    segments["residents"] = segments.segment_id.map(seg_size).astype(int)
    segments.sort_values("residents", ascending=False).to_csv(out / "segments.csv", index=False)
    pd.DataFrame(seg_prob_rows, columns=["segment_id", "attitude", "category", "probability"]
                 ).to_csv(out / "segment_attitudes.csv", index=False)

    resident_cols = [
        "resident_id", "area_id", "community", "template_id", "segment_id",
        "age", "age_band", "sex", "ethnicity", "race_detail", "hispanic_origin",
        "citizenship", "born_in_us", "born_in_state", "birthplace_code", "birthplace",
        "year_of_entry_us", "moved_in_last_year", "ancestry_code", "ancestry",
        "home_language_code", "home_language", "english_ability",
        "educ", "educ_detail", "marital_status", "employment_status", "class_of_worker",
        "industry_code", "industry", "occupation_code", "occupation",
        "works_in_meatpacking", "works_in_agriculture", "personal_income", "veteran",
        "has_disability", "hearing_difficulty", "in_group_quarters", "household_size",
        "lives_alone", "children_in_household", "homeowner", "lot_10_acres_plus",
        "household_income", "relationship_to_householder",
    ] + list(ATTITUDES) + (anes.BIG_FIVE_COLUMNS if big5 else [])
    res[resident_cols].to_csv(out / "residents.csv", index=False)
    if big5:
        big5[1].to_csv(out / "big_five_effects.csv", index=False)

    tcols = [c for c in templates.columns if c != "eth3"]
    templates[tcols].to_csv(out / "templates.csv", index=False)

    # lookups (only codes that appear)
    lk = out / "lookups"
    lk.mkdir(exist_ok=True)
    for name, ccol, lcol in [("industries", "industry_code", "industry"),
                             ("occupations", "occupation_code", "occupation"),
                             ("birthplaces", "birthplace_code", "birthplace"),
                             ("ancestries", "ancestry_code", "ancestry"),
                             ("languages", "home_language_code", "home_language")]:
        t = res[[ccol, lcol]].drop_duplicates()
        t = t[t[ccol] != ""].rename(columns={ccol: "code", lcol: "label"})
        if name == "industries":
            t["sector"] = t.label.str.split("-").str[0]
        if name == "occupations":
            t["group"] = t.label.str.split("-").str[0]
        t["residents"] = t.code.map(res[ccol].value_counts()).astype(int)
        t.sort_values("residents", ascending=False).to_csv(lk / f"{name}.csv", index=False)

    acs = json.loads((v.raw_dir / f"acs_{v.acs_release}.json").read_text())
    tg = targets
    town, rural, county = v.town_area_id, v.rural_area_id, v.county_area_id
    area_rows = pd.DataFrame([
        {"area_id": v.state_area_id, "name": v.state_name, "level": "state", "parent_id": "",
         "acs_geoid": f"04000US{v.state_fips}"},
        {"area_id": county, "name": v.county_name, "level": "county",
         "parent_id": v.state_area_id, "acs_geoid": f"05000US{v.county_geoid}",
         "jury_pool_size": int(round(tg[town]["_total"]["total"]
                                     + tg[rural]["_total"]["total"]))},
        {"area_id": town, "name": area_info[town]["name"], "level": "town",
         "parent_id": county, "acs_geoid": f"16000US{v.state_fips}{v.place_fips}",
         "jury_pool_size": int(round(tg[town]["_total"]["total"]))},
        {"area_id": rural, "name": area_info[rural]["name"],
         "level": "county_remainder", "parent_id": county,
         "acs_geoid": "", "jury_pool_size": int(round(tg[rural]["_total"]["total"]))},
    ])
    counts = res.area_id.value_counts().to_dict()
    counts[county] = len(res)
    area_rows["synthetic_residents"] = area_rows.area_id.map(counts).fillna(0).astype(int)
    area_rows["jury_pool_size"] = area_rows.jury_pool_size.astype("Int64")
    area_rows.to_csv(out / "areas.csv", index=False)

    meta = {
        "venue": v.name,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "seed": seed,
        "prior_strength": k,
        "acs_release": acs["release"]["name"],
        "pums_year": v.pums_year,
        "gss_years": v.gss_years,
        "gss_respondents": int(len(gss)),
        "templates": int(len(templates)),
        "residents": int(len(res)),
        "segments": int(len(segments)),
        "party_calibration": {"election_year": int(last.year), "target_gop_two_party": round(target, 4),
                              "uncalibrated_gop_two_party": round(float(before), 4),
                              "logit_offset": round(delta, 4)},
        "input_manifest": json.loads((v.raw_dir / "manifest.json").read_text()),
    }
    if big5:
        meta["big_five"] = big5[0]
    (out / "population_meta.json").write_text(json.dumps(meta, indent=2, default=str))
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
