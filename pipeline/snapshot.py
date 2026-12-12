"""Headline numbers for a venue: town vs. county vs. state, and town vs. jury pool.

Usage:
    uv run python -m pipeline.snapshot config/storm_lake.toml

Reads data/<venue>/raw/ (run pipeline.fetch first) and writes
data/<venue>/processed/snapshot.json + snapshot.md.
"""

from __future__ import annotations

import json
import sys

import pandas as pd

from pipeline.config import load



def puma_note(v) -> str:
    """'PUMA 01900 covers 10 NW Iowa counties; ...' ([census] puma_description, else counted)."""
    pumas = json.loads((v.raw_dir / "pumas.json").read_text())["2020"]
    desc = v.raw.get("census", {}).get("puma_description")
    if not desc:
        t = pd.read_csv(v.raw_dir / "tract_to_puma_2020.txt", dtype=str)
        t.columns = [c.strip().upper() for c in t.columns]
        puma_col = [c for c in t.columns if c.startswith("PUMA")][0]
        n = t[(t.STATEFP == v.state_fips) & t[puma_col].isin(pumas)].COUNTYFP.nunique()
        desc = f"{n} {v.state_name} count{'y' if n == 1 else 'ies'}"
    one = len(pumas) == 1
    return (f"PUMA{'' if one else 's'} {', '.join(pumas)} cover{'s' if one else ''} {desc}; "
            "used for joint distributions, not county totals.")


def main() -> None:
    v = load(sys.argv[1])
    raw = v.raw_dir
    acs = json.loads((raw / f"acs_{v.acs_release}.json").read_text())
    geos = {
        "town": f"16000US{v.state_fips}{v.place_fips}",
        "county": f"05000US{v.county_geoid}",
        "state": f"04000US{v.state_fips}",
    }

    def e(geo: str, col: str) -> float:
        table = col[:-3]
        return float(acs["data"][geos[geo]][table]["estimate"][col])

    def pct(a: float, b: float) -> float:
        return round(100 * a / b, 1) if b else 0.0

    rows = {}
    for g in geos:
        pop = e(g, "B01001001")
        adults = e(g, "B05003008") + e(g, "B05003019")
        cvap = e(g, "B29001001")
        hisp_adults = e(g, "B05003I008") + e(g, "B05003I019")
        hisp_cvap = sum(e(g, c) for c in ("B05003I009", "B05003I011", "B05003I020", "B05003I022"))
        wnh_cvap = sum(e(g, c) for c in ("B05003H009", "B05003H011", "B05003H020", "B05003H022"))
        noncit_adults = e(g, "B05003012") + e(g, "B05003023")
        emp = e(g, "C24030001")
        mfg = e(g, "C24030007") + e(g, "C24030034")
        rows[g] = {
            "population": int(pop),
            "adults_18plus": int(adults),
            "jury_eligible_cvap": int(cvap),
            "pct_adults_jury_eligible": pct(cvap, adults),
            "pct_adults_noncitizen": pct(noncit_adults, adults),
            "pct_hispanic_population": pct(e(g, "B03002012"), pop),
            "pct_hispanic_adults": pct(hisp_adults, adults),
            "pct_hispanic_jury_pool": pct(hisp_cvap, cvap),
            "pct_white_nonhispanic_jury_pool": pct(wnh_cvap, cvap),
            "pct_foreign_born": pct(e(g, "B05002013"), pop),
            "pct_born_in_state": pct(e(g, "B05002003"), pop),
            "pct_employed_in_manufacturing": pct(mfg, emp),
            "pct_households_living_alone": pct(e(g, "B11001008"), e(g, "B11001001")),
            "pct_veterans_18plus": pct(e(g, "B21001002"), e(g, "B21001001")),
            "pct_speak_non_english_at_home": pct(
                e(g, "C16001001") - e(g, "C16001002"), e(g, "C16001001")
            ),
            "median_household_income": int(e(g, "B19013001")),
        }

    # Foreign-born arrival waves (town)
    waves = {
        "before 1990": e("town", "B05005019"),
        "1990-1999": e("town", "B05005014"),
        "2000-2009": e("town", "B05005009"),
        "2010 or later": e("town", "B05005004"),
    }

    # Top countries of birth and ancestries (county)
    def top(table: str, geo: str, n: int, skip_words: tuple[str, ...]) -> list[tuple[str, int]]:
        cols = acs["tables"][table]["columns"]
        est = acs["data"][geos[geo]][table]["estimate"]
        items = [
            (cols[k]["name"].rstrip(":"), int(val))
            for k, val in est.items()
            if val and not cols[k]["name"].endswith(":")
            and not any(w in cols[k]["name"].lower() for w in skip_words)
        ]
        return sorted(items, key=lambda x: -x[1])[:n]

    countries = top("B05006", "county", 6, ("other", "n.e.c", "total"))
    ancestries = top("B04006", "county", 6, ("other", "unclassified", "total", "not reported"))

    # Elections
    el = pd.read_csv(raw / "county_pres_summary.csv")
    el["gop_pct"] = (100 * el.votes_gop / el.total_votes).round(1)
    el["dem_pct"] = (100 * el.votes_dem / el.total_votes).round(1)

    # QCEW: county private manufacturing share + key-industry concentration (config [economy])
    ki = v.key_industry
    key = ki.label.replace(" ", "_") or "key_industry"  # "meatpacking"
    q = pd.read_csv(raw / f"qcew_{v.qcew_year}_{v.county_geoid}.csv", dtype=str)
    priv = q[(q.own_code == "5") & (q.industry_code == "10")]
    mfgq = q[(q.own_code == "5") & (q.industry_code == "31-33")]
    meat = q[(q.own_code == "5") & (q.industry_code == ki.naics)] if ki.naics else q.iloc[0:0]
    qcew = {
        "private_jobs": int(priv.annual_avg_emplvl.iloc[0]),
        "manufacturing_jobs": int(mfgq.annual_avg_emplvl.iloc[0]),
        "pct_private_jobs_manufacturing": pct(
            float(mfgq.annual_avg_emplvl.iloc[0]), float(priv.annual_avg_emplvl.iloc[0])
        ),
        f"{key}_establishments": int(meat.annual_avg_estabs.iloc[0]) if len(meat) else None,
        f"{key}_establishment_location_quotient": (
            float(meat.lq_annual_avg_estabs.iloc[0]) if len(meat) else None
        ),
        "note": f"{key.replace('_', ' ').capitalize()} employment is suppressed by BLS for confidentiality; "
        "location quotient = how many times more concentrated than the US average "
        "(by establishments).",
    }
    if len(meat) and meat.disclosure_code.iloc[0] != "N":  # "N" = suppressed by BLS
        qcew[f"{key}_jobs"] = int(meat.annual_avg_emplvl.iloc[0])
        qcew["note"] = "Location quotient = how many times more concentrated than the US average (by establishments)."

    # PUMS: who works in the key industry, and are they jury-eligible?
    p = pd.read_csv(raw / f"pums_{v.pums_year}_5yr_p_puma.csv", dtype=str)
    p["w"] = p.PWGTP.astype(float)
    adults = p[p.AGEP.astype(int) >= 18]
    meatw = adults[adults.INDP.isin(ki.codes)]
    citizen = lambda d: d[d.CIT != "5"]
    pums = {
        "person_records_in_puma": len(p),
        "adult_records": len(adults),
        f"{key}_worker_records": len(meatw),
        f"pct_{key}_workers_jury_eligible": pct(citizen(meatw).w.sum(), meatw.w.sum()),
        f"pct_{key}_workers_hispanic": pct(meatw[meatw.HISP != "01"].w.sum(), meatw.w.sum()),
        "pct_jury_eligible_born_in_state": pct(
            citizen(adults)[citizen(adults).POBP.astype(int) == int(v.state_fips)].w.sum(),
            citizen(adults).w.sum(),
        ),
        "note": puma_note(v),
    }

    out = {
        "venue": v.name,
        "acs_release": acs["release"],
        "geographies": {g: acs["geography"][geos[g]]["name"] for g in geos},
        "compare": rows,
        "town_foreign_born_by_arrival": {k: int(x) for k, x in waves.items()},
        "county_top_countries_of_birth": countries,
        "county_top_ancestries": ancestries,
        "county_presidential": el[["year", "gop_pct", "dem_pct", "total_votes"]].to_dict("records"),
        "county_economy_qcew": qcew,
        "pums_region": pums,
    }
    v.processed_dir.mkdir(parents=True, exist_ok=True)
    (v.processed_dir / "snapshot.json").write_text(json.dumps(out, indent=2))

    # Markdown version for humans
    labels = list(rows["town"].keys())
    md = [f"# Venue snapshot: {v.name}", "", f"Source: {acs['release']['name']} unless noted.", ""]
    md += ["| Metric | " + " | ".join(out["geographies"].values()) + " |",
           "|---|" + "---|" * len(geos)]
    for k in labels:
        md.append(f"| {k} | " + " | ".join(str(rows[g][k]) for g in geos) + " |")
    md += ["", "## Town foreign-born by arrival period", ""]
    md += [f"- {k}: {x:,}" for k, x in out["town_foreign_born_by_arrival"].items()]
    md += ["", "## County top countries of birth (foreign-born)", ""]
    md += [f"- {k}: {x:,}" for k, x in countries]
    md += ["", "## County top ancestries", ""]
    md += [f"- {k}: {x:,}" for k, x in ancestries]
    md += ["", "## County presidential vote", "", "| Year | GOP % | DEM % | Votes |", "|---|---|---|---|"]
    md += [f"| {r['year']} | {r['gop_pct']} | {r['dem_pct']} | {int(r['total_votes']):,} |"
           for r in out["county_presidential"]]
    md += ["", "## County economy (BLS QCEW)", ""]
    md += [f"- {k}: {x}" for k, x in qcew.items()]
    md += ["", "## Regional microdata (ACS PUMS)", ""]
    md += [f"- {k}: {x}" for k, x in pums.items()]
    (v.processed_dir / "snapshot.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
