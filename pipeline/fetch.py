"""Fetch every public data source for a venue into data/<venue>/raw/.

Usage:
    uv run python -m pipeline.fetch config/storm_lake.toml [--refresh] [--only acs,gss]

Every downloaded file is recorded in data/<venue>/raw/manifest.json with its
source URL, retrieval time, size and sha256, so a run can be audited and
reproduced. Files already on disk are reused unless --refresh is passed.
No API keys are needed. ANES (optional, Big Five personality) is the exception:
it needs a free registration, so `anes` only records files you put in
data/anes/raw/ yourself (see README.md).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

from pipeline.config import Venue, load

UA = {"User-Agent": "jury-engine-hackathon/0.1 (research prototype)"}

# --- What we pull, and why --------------------------------------------------

# ACS 5-year summary tables (via Census Reporter's keyless API).
ACS_TABLES = {
    "B01001": "Sex by age (total population)",
    "B03002": "Hispanic or Latino origin by race",
    "B05001": "Nativity and citizenship status",
    "B05002": "Place of birth (born in the state / other state / abroad): locals vs. newcomers",
    "B05003": "Sex by age by citizenship: who is jury-eligible",
    "B05003H": "Same, White alone not Hispanic",
    "B05003I": "Same, Hispanic or Latino",
    "B05005": "Year of entry of foreign-born: arrival waves",
    "B05006": "Country of birth of foreign-born population",
    "B29001": "Citizen voting-age population (CVAP) by age: the jury pool",
    "B29002": "CVAP by educational attainment",
    "B04006": "Ancestry (German, Norwegian, Mexican, ...)",
    "B21001": "Veteran status",
    "B11001": "Household type (incl. living alone)",
    "C16001": "Language spoken at home",
    "C24030": "Industry by sex (manufacturing / key-industry share)",
    "C24010": "Occupation by sex",
    "B15003": "Educational attainment (25+)",
    "B19013": "Median household income",
    "B25003": "Housing tenure (own vs. rent)",
}

# ACS PUMS person variables kept (individual anonymised records).
PUMS_PERSON_COLS = [
    "SERIALNO", "SPORDER", "PUMA", "PUMA10", "PUMA20", "ST", "PWGTP",
    "AGEP", "SEX", "RAC1P", "HISP", "CIT", "NATIVITY", "POBP", "YOEP",
    "MIGSP", "MIG", "SCHL", "MAR", "ESR", "COW", "OCCP", "INDP", "WKHP",
    "PINCP", "WAGP", "MIL", "ANC1P", "ANC2P", "LANP", "ENG", "RELSHIPP",
    "DIS", "DEAR", "FER",
]
PUMS_HOUSING_COLS = [
    "SERIALNO", "PUMA", "PUMA10", "PUMA20", "WGTP", "NP", "TEN", "HUPAC",
    "HINCP", "VEH", "BLD", "YRBLT", "ACR", "HHT", "HHLANP", "FS",
]

# General Social Survey variables: demographics + attitudes relevant to
# a self-defense homicide trial. Missing ones are skipped silently.
GSS_VARS = [
    # survey design
    "year", "id", "wtssps", "wtssnrps", "wtssall", "ballot", "mode",
    # demographics (to link to PUMS)
    "age", "sex", "race", "hispanic", "educ", "degree", "marital", "wrkstat",
    "region", "xnorcsiz", "srcbelt", "size", "born", "parborn", "income16",
    "vetyears", "childs", "hompop", "relig", "attend", "fund",
    # politics
    "partyid", "polviews", "pres20",
    # guns, crime, justice
    "owngun", "gunlaw", "cappun", "courts", "fear", "natcrime", "natlaw",
    "conjudge", "conlegis", "confed", "polhitok", "polabuse", "polattak",
    "polescap", "polmurdr",
    # trust and outsiders
    "trust", "fair", "helpful", "letin1a", "immcrime", "immjobs",
    "racdif1", "racdif4", "natrace",
]


# --- helpers -----------------------------------------------------------------

class Manifest:
    def __init__(self, path: Path):
        self.path = path
        self.entries = json.loads(path.read_text()) if path.exists() else {}

    def record(self, source: str, file: Path, url: str, note: str = "") -> None:
        data = file.read_bytes()
        self.entries[str(file.relative_to(self.path.parent))] = {
            "source": source,
            "url": url,
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "note": note,
        }
        self.save()

    def record_local(self, key: str, file: Path, sha256: str, source: str, url: str,
                     note: str = "", **extra) -> None:
        """A file we may not download or redistribute (e.g. ANES): hash only."""
        self.entries[key] = {
            "source": source,
            "url": url,
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "bytes": file.stat().st_size,
            "sha256": sha256,
            "note": note,
            **extra,
        }
        self.save()

    def drop(self, prefix: str) -> None:
        stale = [k for k in self.entries if k.startswith(prefix)]
        for k in stale:
            del self.entries[k]
        if stale:
            self.save()

    def save(self) -> None:
        self.path.write_text(json.dumps(self.entries, indent=2, sort_keys=True))


def get(url: str, **kw) -> requests.Response:
    for attempt in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=120, **kw)
            r.raise_for_status()
            return r
        except requests.RequestException:
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))
    raise RuntimeError("unreachable")


def done(path: Path, refresh: bool) -> bool:
    if path.exists() and not refresh:
        print(f"  cached  {path.name}")
        return True
    return False


# --- sources -----------------------------------------------------------------

def fetch_geography(v: Venue, out: Path, m: Manifest, refresh: bool) -> dict:
    """Census tract-to-PUMA files: find which PUMA(s) hold our county."""
    pumas = {}
    for year, url in {
        2020: "https://www2.census.gov/geo/docs/maps-data/data/rel2020/2020_Census_Tract_to_2020_PUMA.txt",
        2010: "https://www2.census.gov/geo/docs/maps-data/data/rel/2010_Census_Tract_to_2010_PUMA.txt",
    }.items():
        f = out / f"tract_to_puma_{year}.txt"
        if not done(f, refresh):
            f.write_bytes(get(url).content)
            m.record("census_geography", f, url)
        df = pd.read_csv(f, dtype=str)
        df.columns = [c.strip().upper() for c in df.columns]
        puma_col = [c for c in df.columns if c.startswith("PUMA")][0]
        sel = df[(df["STATEFP"] == v.state_fips) & (df["COUNTYFP"] == v.county_fips)]
        pumas[year] = sorted(sel[puma_col].str.strip().unique())
    (out / "pumas.json").write_text(json.dumps(pumas, indent=2))
    print(f"  county {v.county_geoid} is in PUMA(s): {pumas}")
    return pumas


def fetch_acs(v: Venue, out: Path, m: Manifest, refresh: bool) -> None:
    """ACS 5-year tables for state, county and town via Census Reporter."""
    f = out / f"acs_{v.acs_release}.json"
    if done(f, refresh):
        return
    geos = [
        f"04000US{v.state_fips}",
        f"05000US{v.county_geoid}",
        f"16000US{v.state_fips}{v.place_fips}",
    ]
    merged: dict = {"release": None, "geography": {}, "data": {}, "tables": {}}
    tables = list(ACS_TABLES)
    for i in range(0, len(tables), 4):
        chunk = tables[i : i + 4]
        url = (
            f"https://api.censusreporter.org/1.0/data/show/{v.acs_release}"
            f"?table_ids={','.join(chunk)}&geo_ids={','.join(geos)}"
        )
        d = get(url).json()
        merged["release"] = d["release"]
        merged["geography"].update(d["geography"])
        merged["tables"].update(d.get("tables", {}))
        for geo, tbls in d["data"].items():
            merged["data"].setdefault(geo, {}).update(tbls)
        print(f"  acs     {','.join(chunk)}")
    merged["table_purpose"] = ACS_TABLES
    f.write_text(json.dumps(merged, indent=1))
    m.record(
        "acs_5yr_tables", f,
        f"https://api.censusreporter.org/1.0/data/show/{v.acs_release}",
        f"{len(tables)} tables x {len(geos)} geographies (state, county, town)",
    )


def _read_pums_zip(url: str, cols: list[str], v: Venue, pumas: dict) -> pd.DataFrame:
    z = zipfile.ZipFile(io.BytesIO(get(url).content))
    name = [n for n in z.namelist() if n.endswith(".csv")][0]
    header = pd.read_csv(z.open(name), nrows=0).columns
    use = [c for c in cols if c in header]
    df = pd.read_csv(z.open(name), usecols=use, dtype=str)
    # 5-year files mix 2010-PUMA years and 2020-PUMA years: keep rows in either.
    keep = pd.Series(False, index=df.index)
    for col, year in (("PUMA20", 2020), ("PUMA10", 2010), ("PUMA", 2020)):
        if col in df.columns:
            keep |= df[col].isin(pumas[year])
    return df[keep]


def fetch_pums(v: Venue, out: Path, m: Manifest, refresh: bool, pumas: dict) -> None:
    """ACS PUMS: anonymised person + household records for our PUMA."""
    base = f"https://www2.census.gov/programs-surveys/acs/data/pums/{v.pums_year}/5-Year"
    # Code dictionary: turns PUMS codes (industry, occupation, birthplace...) into labels.
    f = out / f"pums_{v.pums_year}_5yr_dictionary.csv"
    if not done(f, refresh):
        url = (
            "https://www2.census.gov/programs-surveys/acs/tech_docs/pums/data_dict/"
            f"PUMS_Data_Dictionary_{v.pums_year - 4}-{v.pums_year}.csv"
        )
        f.write_bytes(get(url).content)
        m.record("acs_pums_dictionary", f, url)
    for kind, cols in (("p", PUMS_PERSON_COLS), ("h", PUMS_HOUSING_COLS)):
        f = out / f"pums_{v.pums_year}_5yr_{kind}_puma.csv"
        if done(f, refresh):
            continue
        url = f"{base}/csv_{kind}{v.state_abbr}.zip"
        df = _read_pums_zip(url, cols, v, pumas)
        df.to_csv(f, index=False)
        m.record("acs_pums", f, url, f"filtered to PUMA {pumas}; {len(df)} rows")
        print(f"  pums    {kind}: {len(df):,} records")


def fetch_elections(v: Venue, out: Path, m: Manifest, refresh: bool) -> None:
    """County presidential results (compiled from state/AP/NYT results)."""
    base = "https://raw.githubusercontent.com/tonmcg/US_County_Level_Election_Results_08-24/master"
    rows = []
    for y in v.election_years:
        url = f"{base}/{y}_US_County_Level_Presidential_Results.csv"
        f = out / f"county_pres_{y}.csv"
        if not done(f, refresh):
            f.write_bytes(get(url).content)
            m.record("county_presidential_results", f, url)
        df = pd.read_csv(f, dtype=str)
        fips_col = "county_fips" if "county_fips" in df.columns else "combined_fips"
        df[fips_col] = df[fips_col].str.zfill(5)
        r = df[df[fips_col] == v.county_geoid].iloc[0]
        rows.append({"year": y, "votes_gop": r["votes_gop"], "votes_dem": r["votes_dem"],
                     "total_votes": r["total_votes"]})
    pd.DataFrame(rows).to_csv(out / "county_pres_summary.csv", index=False)


def fetch_qcew(v: Venue, out: Path, m: Manifest, refresh: bool) -> None:
    """BLS QCEW: employment by industry in the county and state (the local economy)."""
    for area in (v.county_geoid, f"{v.state_fips}000"):
        url = f"https://data.bls.gov/cew/data/api/{v.qcew_year}/a/area/{area}.csv"
        f = out / f"qcew_{v.qcew_year}_{area}.csv"
        if not done(f, refresh):
            f.write_bytes(get(url).content)
            m.record("bls_qcew", f, url)


def fetch_gss(v: Venue, out: Path, m: Manifest, refresh: bool) -> None:
    """General Social Survey: national attitude microdata, to model attitudes."""
    for y in v.gss_years:
        f = out / f"gss_{y}_subset.csv"
        if done(f, refresh):
            continue
        url = f"https://gss.norc.org/content/dam/gss/get-the-data/documents/stata/{y}_stata.zip"
        z = zipfile.ZipFile(io.BytesIO(get(url).content))
        name = [n for n in z.namelist() if n.lower().endswith(".dta")][0]
        reader = pd.io.stata.StataReader(io.BytesIO(z.read(name)))
        df = reader.read(convert_categoricals=False)
        labels = reader.value_labels()
        df.columns = [c.lower() for c in df.columns]
        keep = [c for c in GSS_VARS if c in df.columns]
        df[keep].to_csv(f, index=False)
        missing = sorted(set(GSS_VARS) - set(keep))
        # Save value labels for kept vars so codes are interpretable.
        varlab = {}
        for var, lbl in reader.variable_labels().items():
            if var.lower() in keep:
                varlab[var.lower()] = lbl
        val_map = {}
        lbl_names = reader._lbllist if hasattr(reader, "_lbllist") else []
        for var, lname in zip(reader._varlist if hasattr(reader, "_varlist") else [], lbl_names):
            if var.lower() in keep and lname in labels:
                val_map[var.lower()] = {str(k): v for k, v in labels[lname].items()}
        (out / f"gss_{y}_codebook.json").write_text(
            json.dumps({"variable_labels": varlab, "value_labels": val_map}, indent=1)
        )
        m.record("gss", f, url, f"{len(df)} respondents; {len(keep)} vars; missing: {missing}")
        print(f"  gss     {y}: {len(df):,} respondents, {len(keep)} vars (missing {len(missing)})")


def fetch_anes(v: Venue, out: Path, m: Manifest, refresh: bool) -> None:
    """ANES Time Series (Big Five / TIPI). Not downloaded: ANES needs a free registered
    account and forbids redistribution. We find the user's local files, hash them into
    the manifest, or print how to get them."""
    from pipeline import anes

    files = anes.find_files()
    m.drop("anes/")  # re-list from what is on disk now
    if not files:
        print("  " + anes.missing_message())
        return
    for f in files:
        m.record_local(
            f"anes/{f.year}/{f.path.name}", f.path, f.sha256(), "anes_time_series", anes.ANES_URL,
            "local file (registration required, not redistributed); TIPI Big Five", year=f.year,
        )
        print(f"  anes    {f.year}: {f.path.name}")


SOURCES = ["geography", "acs", "pums", "elections", "qcew", "gss", "anes"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("config")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--only", default=",".join(SOURCES))
    a = ap.parse_args()
    v = load(a.config)
    only = a.only.split(",")
    out = v.raw_dir
    out.mkdir(parents=True, exist_ok=True)
    m = Manifest(out / "manifest.json")
    print(f"Fetching data for {v.name} -> {out}")

    pumas = fetch_geography(v, out, m, a.refresh)
    steps = {
        "acs": lambda: fetch_acs(v, out, m, a.refresh),
        "pums": lambda: fetch_pums(v, out, m, a.refresh, pumas),
        "elections": lambda: fetch_elections(v, out, m, a.refresh),
        "qcew": lambda: fetch_qcew(v, out, m, a.refresh),
        "gss": lambda: fetch_gss(v, out, m, a.refresh),
        "anes": lambda: fetch_anes(v, out, m, a.refresh),
    }
    for name, fn in steps.items():
        if name in only:
            print(f"[{name}]")
            fn()
    print("Done. Manifest:", m.path)


if __name__ == "__main__":
    main()
