"""Export real venue data for the demo frontend (web/).

Reads the processed outputs of the population build and writes small JSON
files the web app loads at runtime:

    web/public/data/town.json   town / county / state figures + jury-pool funnel
    web/public/data/jury.json   10,000 random seated juries summarised, plus the
                                single most typical jury with persona previews

Everything here is computed from residents.csv and snapshot.json with a fixed
seed, so it rebuilds identically. Names and one-line bios are generated
placeholders until pipeline/personas.py exists.

    uv run python -m pipeline.demo_export config/storm_lake.toml
"""

from __future__ import annotations

import json
import sys
import numpy as np
import pandas as pd

from pipeline.config import ROOT, Venue, current, load

WEB_DATA = ROOT / "web" / "public" / "data"
N_JURIES = 10_000

# Placeholder names, chosen by ethnicity, sex and age. Deliberately avoids the
# names used for people in CASE_FILE.md.
NAMES = {
    ("white_nh", "female", "young"): ["Megan", "Ashley", "Kayla", "Jenna", "Brooke", "Taylor", "Morgan", "Hailey"],
    ("white_nh", "female", "old"): ["Marlys", "Deb", "Janet", "Brenda", "Kathy", "Joan", "Sharon", "Diane"],
    ("white_nh", "male", "young"): ["Tyler", "Jake", "Cody", "Austin", "Brett", "Logan", "Dylan", "Nate"],
    ("white_nh", "male", "old"): ["Gary", "Randy", "Doug", "Wayne", "Curt", "Dennis", "Lyle", "Merle"],
    ("hispanic", "female", "young"): ["Yesenia", "Daniela", "Karla", "Alejandra", "Jasmine", "Leslie"],
    ("hispanic", "female", "old"): ["Guadalupe", "Rosa", "María", "Graciela", "Leticia", "Silvia"],
    ("hispanic", "male", "young"): ["Diego", "Adrián", "Kevin", "Brandon", "Luis", "Óscar"],
    ("hispanic", "male", "old"): ["José", "Miguel", "Jorge", "Ramón", "Arturo", "Juan"],
    ("asian_nh", "female", "any"): ["Noy", "Phet", "Malee", "Kham"],
    ("asian_nh", "male", "any"): ["Somsak", "Bounmy", "Vong", "Khamphanh"],
    ("other", "female", "any"): ["Amina", "Grace", "Tasha", "Hope"],
    ("other", "male", "any"): ["Marcus", "Isaac", "Andre", "Samuel"],
}
SURNAMES = {
    "white_nh": ["Schroeder", "Lindquist", "Huebner", "Olson", "Meyer", "Brandt", "Nelson", "Kruse",
                 "Sievers", "Hansen", "Wagner", "Doyle", "Jensen", "Vogel", "Thiessen", "Larsen"],
    "hispanic": ["Hernández", "Ramírez", "Torres", "Mendoza", "Castillo", "Vargas", "Morales", "Rojas",
                 "Navarro", "Guzmán"],
    "asian_nh": ["Phommachanh", "Souvannarath", "Keomany", "Vilaysane"],
    "other": ["Okafor", "Johnson", "Abdi", "Williams"],
}

OCCUPATION_PLAIN = {
    "MGR-Farmers, Ranchers, And Other Agricultural Managers": "Farmer",
    "MED-Licensed Practical And Licensed Vocational Nurses": "Licensed practical nurse",
    "CMM-Computer Occupations, All Other": "Computer specialist",
    "CMM-Other Mathematical Science Occupations": "Mathematical scientist",
    "FFF-First-Line Supervisors Of Farming, Fishing, And Forestry Workers": "Farm supervisor",
    "CLN-First-Line Supervisors Of Housekeeping And Janitorial Workers": "Housekeeping supervisor",
    "CLN-First-Line Supervisors Of Landscaping, Lawn Service, And Groundskeeping Workers": "Landscaping supervisor",
    "PRD-Print Binding And Finishing Workers": "Print binder",
    "CON-Rail-Track Laying And Maintenance Equipment Operators": "Rail track worker",
    "SAL-Sales Representatives Of Services, Except Advertising, Insurance, Financial Services, And Travel": "Sales representative",
    "TRN-Driver/Sales Workers And Truck Drivers": "Truck driver",
    "TRN-Laborers And Freight, Stock, And Material Movers, Hand": "Warehouse worker",
    "PRD-Packaging And Filling Machine Operators And Tenders": "Packaging line operator",
    "SAL-Cashiers": "Cashier",
    "TRN-Packers And Packagers, Hand": "Packer",
    "EAT-Waiters And Waitresses": "Server",
    "MED-Other Healthcare Practitioners and Technical Occupations": "Hospital technician",
    "PRD-First-Line Supervisors Of Production And Operating Workers": "Production supervisor",
    "EDU-Secondary School Teachers": "High school teacher",
    "HLS-Nursing Assistants": "Nursing assistant",
    "EDU-Elementary And Middle School Teachers": "Teacher",
    "MED-Registered Nurses": "Nurse",
    "PRD-Dental And Ophthalmic Laboratory Technicians And Medical Appliance Technicians": "Dental lab technician",
    "SAL-First-Line Supervisors Of Retail Sales Workers": "Store supervisor",
    "MGR-Other Managers": "Manager",
    "CMS-Clergy": "Pastor",
}


def plain_occupation(row: pd.Series) -> str:
    occ = row["occupation"]
    if row["employment_status"] == "Not in labor force" and (pd.isna(occ) or row["age"] >= 62):
        return "Retired" if row["age"] >= 62 else "Not working"
    if pd.isna(occ):
        return "Between jobs"
    if occ in OCCUPATION_PLAIN:
        return OCCUPATION_PLAIN[occ]
    text = occ.split("-", 1)[-1]
    text = text.replace(", Including", "").replace(" And ", " and ").replace(", Except", "")
    text = text.split(",")[0].split("(")[0].split(" and ")[0].strip()
    if text.endswith("s") and not text.endswith("ss"):
        text = text[:-1]
    return text[0].upper() + text[1:].lower()


def gut_leaning(df: pd.DataFrame, rng: np.random.Generator) -> np.ndarray:
    """Rough first-read leaning on the case, −100 (not guilty) to +100 (guilty).

    A transparent heuristic from the CASE_FILE.md §11 hypotheses, used only to
    pick a jury with a realistic split and to seed the offline preview. The
    simulation engine replaces it with agent-reported leanings.
    """
    s = np.zeros(len(df))
    s += np.where(df.gun_in_home == "yes", -15, 12)
    s += df.party.map({"republican": -12, "independent": 0, "democrat": 14}).to_numpy()
    s += np.where(df.community == "rural", -10, 8)
    s += np.where(df.lives_alone & (df.age >= 60), -10, 0)
    s += df.ethnicity.map({"hispanic": 18, "white_nh": 0}).fillna(6).to_numpy()
    s += np.where(df.works_in_meatpacking, 12, 0)
    s += np.where(df.afraid_at_night == "yes", -6, 0)
    s += df.immigration_level.map({"reduce": -6, "same": 0, "increase": 6}).to_numpy()
    s += np.where(df.children_in_household, 5, 0)
    s += np.where(df.police_force_ok == "yes", -4, 4)
    s += rng.normal(0, 14, len(df))
    return np.clip(s, -90, 90).round()


def pick_name(row: pd.Series, used: set[str], rng: np.random.Generator) -> str:
    """Unique first and last names across the jury, so no two jurors look related."""
    eth = row["ethnicity"] if row["ethnicity"] in ("white_nh", "hispanic", "asian_nh") else "other"
    age_key = "any" if eth in ("asian_nh", "other") else ("young" if row["age"] < 45 else "old")
    firsts = NAMES[(eth, row["sex"], age_key)]
    for _ in range(200):
        first, last = rng.choice(firsts), rng.choice(SURNAMES[eth])
        if first not in used and last not in used:
            used.update((first, last))
            return f"{first} {last}"
    raise RuntimeError("ran out of names")


def bio(row: pd.Series, venue: Venue | None = None) -> str:
    venue = venue or current()
    where = "on a farm outside town" if row["lot_10_acres_plus"] else (
        "in the country" if row["community"] == "rural" else f"in {venue.town}")
    roots = f"{venue.state_name}-born" if row["born_in_state"] else (
        "US-born" if row["born_in_us"] else f"born in {row['birthplace']}")
    if row["works_in_meatpacking"]:
        work = "works at the plant"  # website bio; the Story text is written per venue
    else:
        work = row["occupation_plain"].lower()
        if work not in ("retired", "not working", "between jobs"):
            work = f"works as {'an' if work[0] in 'aeiou' else 'a'} {work}"
    if row["lives_alone"]:
        home = "lives alone"
    elif row["children_in_household"]:
        home = "kids at home" if row["age"] >= 25 else "lives with family"
    else:
        home = "married" if row["marital_status"] == "Married" else ""
    parts = [roots, f"lives {where}", work, home, "veteran" if row["veteran"] else ""]
    text = ", ".join(p for p in parts if p)
    return text[0].upper() + text[1:] + "."


def main(cfg_path: str) -> None:
    venue = load(cfg_path)
    seed = int(venue.raw["population"]["seed"])
    k = int(venue.raw["jury"]["jury_size"])
    proc = venue.processed_dir
    snap = json.loads((proc / "snapshot.json").read_text())
    meta = json.loads((proc / "population_meta.json").read_text())
    df = pd.read_csv(proc / "residents.csv", dtype={"resident_id": str})
    for col in ("lives_alone", "works_in_meatpacking", "children_in_household", "born_in_state",
                "born_in_us", "lot_10_acres_plus", "veteran", "homeowner"):
        df[col] = df[col].astype(str).eq("True")

    rng = np.random.default_rng(seed)
    df["gut"] = gut_leaning(df, rng)
    df["occupation_plain"] = df.apply(plain_occupation, axis=1)

    feats = pd.DataFrame({
        "hispanic": df.ethnicity.eq("hispanic"),
        "rural": df.community.eq("rural"),
        "female": df.sex.eq("female"),
        "republican": df.party.eq("republican"),
        "age65": df.age.ge(65),
        "gun": df.gun_in_home.eq("yes"),
        "college": df.educ.isin(["bachelor", "graduate"]),
        "meatpacking": df.works_in_meatpacking,
    }).astype(int)
    pool_share = feats.mean()

    draws = np.stack([rng.choice(len(df), size=k, replace=False) for _ in range(N_JURIES)])
    counts = {c: feats[c].to_numpy()[draws].sum(axis=1) for c in feats.columns}
    gut = df.gut.to_numpy()[draws]
    lean_g = (gut > 15).sum(axis=1)
    lean_ng = (gut < -15).sum(axis=1)

    # Most typical jury: closest to the pool's expected counts, with a genuine split
    # (so the deliberation has something to resolve).
    dist = sum(((counts[c] - k * pool_share[c]) / max(k * pool_share[c], 1)) ** 2 for c in feats.columns)
    dist = dist + 0.15 * np.abs(lean_g - lean_ng)
    best = int(np.argmin(dist))
    jury = df.iloc[draws[best]].copy()
    jury = jury.sort_values(["community", "age"], ascending=[True, False]).reset_index(drop=True)

    name_rng = np.random.default_rng(seed + 1)
    used: set[str] = set()
    jurors = []
    for i, row in jury.iterrows():
        row = row.copy()
        jurors.append({
            "seat": i + 1,
            "resident_id": row.resident_id,
            "name": pick_name(row, used, name_rng),
            "age": int(row.age),
            "sex": row.sex,
            "ethnicity": row.ethnicity,
            "community": "rural" if row.community == "rural" else "town",
            "occupation": row.occupation_plain,
            "works_in_meatpacking": bool(row.works_in_meatpacking),
            "educ": row.educ,
            "party": row.party,
            "ideology": row.ideology,
            "religion": row.religion,
            "gun_in_home": row.gun_in_home,
            "lives_alone": bool(row.lives_alone),
            "children_in_household": bool(row.children_in_household),
            "born_in_state": bool(row.born_in_state),
            "veteran": bool(row.veteran),
            "home_language": row.home_language,
            "afraid_at_night": row.afraid_at_night,
            "police_force_ok": row.police_force_ok,
            "immigration_level": row.immigration_level,
            "gut_leaning": int(row.gut),
            "bio": bio(row, venue),
        })

    def hist(values: np.ndarray) -> list[dict]:
        vc = pd.Series(values).value_counts().reindex(range(k + 1), fill_value=0)
        return [{"n": int(n), "juries": int(c)} for n, c in vc.items()]

    jury_out = {
        "venue": venue.name,
        "seed": seed,
        "pool_size": int(len(df)),
        "juries_drawn": N_JURIES,
        "jury_size": k,
        "pool_share": {c: round(float(v), 4) for c, v in pool_share.items()},
        "per_jury": {
            c: {
                "mean": round(float(counts[c].mean()), 2),
                "pct_zero": round(float((counts[c] == 0).mean() * 100), 1),
                "hist": hist(counts[c]),
            }
            for c in feats.columns
        },
        "typical_jury_index": best,
        "jurors": jurors,
        "note": "Names and bios are generated placeholders; gut_leaning is a heuristic seed, not an agent output.",
    }

    t, c = snap["compare"]["town"], snap["compare"]["county"]
    town_out = {
        "venue": venue.name,
        "acs_release": snap["acs_release"]["name"],
        "compare": snap["compare"],
        "arrival_waves": snap["town_foreign_born_by_arrival"],
        "countries_of_birth": snap["county_top_countries_of_birth"],
        "ancestries": snap["county_top_ancestries"],
        "presidential": snap["county_presidential"],
        "economy": snap["county_economy_qcew"],
        "pums_region": snap["pums_region"],
        "funnel": [
            {"label": f"{venue.town} residents", "pct_hispanic": t["pct_hispanic_population"]},
            {"label": f"{venue.town} adults", "pct_hispanic": t["pct_hispanic_adults"]},
            {"label": f"{venue.town} jury-eligible", "pct_hispanic": t["pct_hispanic_jury_pool"]},
            {"label": f"{venue.county_name} jury pool", "pct_hispanic": c["pct_hispanic_jury_pool"]},
        ],
        "build": {
            "residents": meta["residents"],
            "segments": meta["segments"],
            "templates": meta["templates"],
            "gss_respondents": meta["gss_respondents"],
            "sources": len(meta["input_manifest"]),
            "party_calibration": meta["party_calibration"],
        },
    }

    WEB_DATA.mkdir(parents=True, exist_ok=True)
    (WEB_DATA / "jury.json").write_text(json.dumps(jury_out, indent=1, ensure_ascii=False))
    (WEB_DATA / "town.json").write_text(json.dumps(town_out, indent=1, ensure_ascii=False))
    print(f"wrote {WEB_DATA}/jury.json and town.json")
    print(f"typical jury #{best}: hispanic={counts['hispanic'][best]} rural={counts['rural'][best]} "
          f"gop={counts['republican'][best]} lean G/NG={lean_g[best]}/{lean_ng[best]}")
    print(f"juries with no Hispanic juror: {jury_out['per_jury']['hispanic']['pct_zero']}%")
    for j in jurors:
        print(f"  {j['seat']:>2} {j['name']:<24} {j['age']:>2} {j['community']:<5} {j['ethnicity']:<9} "
              f"{j['party']:<11} gun={j['gun_in_home']:<3} gut={j['gut_leaning']:>4}  {j['bio']}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "config/storm_lake.toml")
