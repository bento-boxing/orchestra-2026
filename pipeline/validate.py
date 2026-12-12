"""Check the synthetic jury pool against the sources it was built from.

Usage:
    uv run python -m pipeline.validate config/storm_lake.toml

Writes data/<venue>/processed/validation.md
"""

from __future__ import annotations

import json
import sys

import pandas as pd

from pipeline.config import load
from pipeline.population import acs_targets


def pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def main() -> None:
    v = load(sys.argv[1])
    out = v.processed_dir
    res = pd.read_csv(out / "residents.csv", dtype={"birthplace_code": str})
    meta = json.loads((out / "population_meta.json").read_text())
    acs = json.loads((v.raw_dir / f"acs_{v.acs_release}.json").read_text())
    targets = acs_targets(v)
    res["eth3"] = res.ethnicity.where(res.ethnicity.isin(["hispanic", "white_nh"]), "other")

    md = [f"# Validation: synthetic jury pool, {v.name}", "",
          f"{meta['residents']:,} synthetic jury-eligible residents built from "
          f"{meta['templates']:,} Census microdata records, seed {meta['seed']}.", ""]

    # 1. Raked margins
    md += ["## 1. Matched to Census jury-pool totals (raking targets)", "",
           "Synthetic counts vs. ACS 2020-2024 targets for citizens 18+. Differences come "
           "only from rounding to whole people.", ""]
    for area, tg in targets.items():
        sub = res[res.area_id == area]
        md += [f"**{area}** ({len(sub):,} residents)", "",
               "| Dimension | Category | Census target | Synthetic | Diff |", "|---|---|---|---|---|"]
        for dim in ("age_band", "sex", "eth3", "educ"):
            tot = sum(max(x, 0) for x in tg[dim].values())
            for cat, t in tg[dim].items():
                t_norm = max(t, 0) * tg["_total"]["total"] / tot
                s = int((sub[dim] == cat).sum())
                md.append(f"| {dim} | {cat} | {t_norm:,.0f} | {s:,} | {s - t_norm:+.0f} |")
        md.append("")

    # 2. Untargeted checks
    def e(geo, col):
        return float(acs["data"][geo][col[:-3]]["estimate"][col])

    cty = f"05000US{v.county_geoid}"
    county_cvap = e(cty, "B29001001")
    vet_acs = e(cty, "B21001002") / county_cvap  # vets are ~all citizens
    md += ["## 2. Not used in fitting: does it still line up?", "",
           "| Check | Census / external | Synthetic | Note |", "|---|---|---|---|",
           f"| Veterans, % of county jury pool | {pct(vet_acs)} | {pct(res.veteran.mean())} "
           "| ACS B21001 (civilian 18+) over CVAP |",
           f"| Born in {v.state_name}, % of county pool | {pct(e(cty, 'B05002003') / e(cty, 'B05002001'))} "
           f"(all ages, all residents) | {pct(res.born_in_state.mean())} "
           "| Different universe: ACS figure includes children and non-citizens |",
           f"| Naturalized citizens, % of pool | "
           f"{pct((e(cty, 'B05003011') + e(cty, 'B05003022')) / county_cvap)} "
           f"| {pct((res.citizenship == 'naturalized').mean())} | ACS B05003 |",
           f"| 2024 vote, two-party GOP share | "
           f"{pct(meta['party_calibration']['target_gop_two_party'])} | "
           f"{pct((res.party == 'republican').sum() / res.party.isin(['republican', 'democrat']).sum())} "
           "| Calibrated (target). Before calibration the model alone gave "
           f"{pct(meta['party_calibration']['uncalibrated_gop_two_party'])} |",
           ""]

    # 3. Who is in the pool: the story
    def xtab(row, col, normalize="index"):
        t = pd.crosstab(res[row], res[col], normalize=normalize)
        return t

    def table(t: pd.DataFrame, title: str) -> list[str]:
        cols = list(t.columns)
        lines = [f"**{title}**", "", "| | " + " | ".join(map(str, cols)) + " |",
                 "|---|" + "---|" * len(cols)]
        for idx, r in t.iterrows():
            lines.append(f"| {idx} | " + " | ".join(pct(x) for x in r.values) + " |")
        return lines + [""]

    md += ["## 3. What the pool looks like (sanity check for plausibility)", ""]
    md += table(xtab("area_id", "ethnicity"), "Ethnicity by area")
    md += table(xtab("area_id", "party"), "Party ID by area")
    md += table(xtab("ethnicity", "party"), "Party ID by ethnicity")
    for att in ["gun_in_home", "death_penalty", "courts_harshness", "immigration_level",
                "police_force_ok", "afraid_at_night", "trust_in_people", "religion"]:
        md += table(xtab("area_id", att), f"{att} by area")
    md += table(xtab("party", "gun_in_home"), "gun_in_home by party")
    md += table(xtab("party", "immigration_level"), "immigration_level by party")

    # Case-relevant counts
    flags = {
        "Lives alone": res.lives_alone,
        "Age 65+": res.age >= 65,
        "Lives alone AND 65+ AND rural (Dale's profile)": res.lives_alone & (res.age >= 65)
        & (res.area_id == v.rural_area_id),
        f"Works in {v.key_industry.label or 'the key industry'}": res.works_in_meatpacking,
        "Hispanic, born in the US, age 18-29 (Mateo's profile)": (res.ethnicity == "hispanic")
        & res.born_in_us & (res.age <= 29),
        "Veteran": res.veteran,
        "Gun in home": res.gun_in_home == "yes",
    }
    md += ["## 4. Case-relevant groups in the pool", "", "| Group | Residents | % of pool |",
           "|---|---|---|"]
    for k, m in flags.items():
        md.append(f"| {k} | {int(m.sum()):,} | {pct(m.mean())} |")
    md.append("")

    # 4. Reproducibility
    md += ["## 5. Reproducibility", "",
           "Same config + same raw files (sha256 in `raw/manifest.json`) + same seed -> "
           "byte-identical `residents.csv`. Change `seed` in the config to draw a different "
           "but statistically equivalent population.", ""]

    (out / "validation.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
