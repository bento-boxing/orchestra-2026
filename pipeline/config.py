"""Load a venue config (config/*.toml) into a small typed object."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Venue:
    name: str
    county_name: str
    state_fips: str
    state_abbr: str
    county_fips: str
    place_fips: str
    acs_release: str
    pums_year: int
    election_years: list[int]
    qcew_year: int
    gss_years: list[int]
    raw: dict

    @property
    def county_geoid(self) -> str:
        return f"{self.state_fips}{self.county_fips}"

    @property
    def slug(self) -> str:
        return self.name.split(",")[0].lower().replace(" ", "_")

    @property
    def raw_dir(self) -> Path:
        return ROOT / "data" / self.slug / "raw"

    @property
    def processed_dir(self) -> Path:
        return ROOT / "data" / self.slug / "processed"


def load(path: str | Path) -> Venue:
    cfg = tomllib.loads(Path(path).read_text())
    v, c = cfg["venue"], cfg["census"]
    return Venue(
        name=v["name"],
        county_name=v["county_name"],
        state_fips=v["state_fips"],
        state_abbr=v["state_abbr"],
        county_fips=v["county_fips"],
        place_fips=v["place_fips"],
        acs_release=c["acs_release"],
        pums_year=c["pums_year"],
        election_years=cfg["elections"]["years"],
        qcew_year=cfg["economy"]["qcew_year"],
        gss_years=cfg["attitudes"]["gss_years"],
        raw=cfg,
    )
