"""Load a venue config (config/*.toml) into a small typed object.

Everything that is specific to one town (names, FIPS codes, area ids, data folders, the
case file, the local key industry) lives in the config; the pipeline and the engine read
it from here. Most place names are derived from `[venue]` (see `load`), and every derived
value can be overridden in the config.

The engine finds its venue with `current()`: the path given, else the `JURY_CONFIG` env
var, else `config/storm_lake.toml`.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = "config/storm_lake.toml"
CONFIG_ENV_VAR = "JURY_CONFIG"

# Census region of each state (by state FIPS). The attitude model only distinguishes
# Midwest from elsewhere (GSS `region`), so only that matters today.
_REGIONS = {
    "northeast": "09 23 25 33 34 36 42 44 50",
    "midwest": "17 18 19 20 26 27 29 31 38 39 46 55",
    "south": "01 05 10 11 12 13 21 22 24 28 37 40 45 47 48 51 54",
    "west": "02 04 06 08 15 16 30 32 35 41 49 53 56",
}
STATE_REGION = {fips: region for region, codes in _REGIONS.items() for fips in codes.split()}

# Suffixes dropped from a county name to get its short form ("Buena Vista County" -> "Buena Vista").
_COUNTY_SUFFIXES = (" County", " Parish", " Borough", " Census Area", " Municipality", " city")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


@dataclass(frozen=True)
class KeyIndustry:
    """The venue's dominant local employer, flagged per resident as `works_in_meatpacking`.

    The column keeps its Storm Lake name so graph/ and web/ keep working; its meaning is
    "works in this venue's key industry". `codes` are ACS PUMS INDP codes; no codes = the
    flag is always False and persona text never mentions it.
    """

    codes: tuple[str, ...] = ()
    label: str = ""      # short, for one-line descriptions: "54M, white, laborer (meatpacking), rural"
    workplace: str = ""  # persona text: "You work as a laborer, at the meatpacking plant."
    naics: str = ""      # BLS QCEW industry code for the snapshot (optional)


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

    # --- names and ids (derived from [venue]; each can be set explicitly there) ---

    def _v(self, key: str, default: str) -> str:
        return str(self.raw.get("venue", {}).get(key, default))

    @property
    def id(self) -> str:
        """Folder name under data/: "storm_lake"."""
        return self._v("id", self.name.split(",")[0].lower().replace(" ", "_"))

    @property
    def slug(self) -> str:  # older name for `id`
        return self.id

    @property
    def town(self) -> str:
        """"Storm Lake": the town the jury pool is split around."""
        return self._v("town", self.name.split(",")[0].strip())

    @property
    def state_name(self) -> str:
        """"Iowa"."""
        return self._v("state_name", self.name.split(",", 1)[-1].strip())

    @property
    def county_short(self) -> str:
        """"Buena Vista" (county name without "County")."""
        name = self.county_name
        for suffix in _COUNTY_SUFFIXES:
            if name.endswith(suffix):
                return name[: -len(suffix)]
        return name

    @property
    def place_type(self) -> str:
        """Census place type, for the town's area name: "Storm Lake (city)"."""
        return self._v("place_type", "city")

    @property
    def town_community(self) -> str:
        """GSS community type of the town: urban_suburban, small_city_town or rural."""
        return self._v("town_community", "small_city_town")

    @property
    def town_area_id(self) -> str:
        return self._v("town_area_id", _slug(self.town))

    @property
    def rural_area_id(self) -> str:
        return self._v("rural_area_id", "rural_" + _slug(self.county_short))

    @property
    def county_area_id(self) -> str:
        return self._v("county_area_id", _slug(self.county_name))

    @property
    def state_area_id(self) -> str:
        return self._v("state_area_id", _slug(self.state_name))

    @property
    def census_region(self) -> str:
        return self._v("census_region", STATE_REGION.get(self.state_fips, "other"))

    @property
    def resident_id_prefix(self) -> str:
        """"BV" -> resident ids BV-00001...: county initials, or [population] resident_id_prefix."""
        words = self.county_short.split()
        default = "".join(w[0] for w in words).upper() if len(words) > 1 else words[0][:2].upper()
        return str(self.raw.get("population", {}).get("resident_id_prefix", default))

    @property
    def key_industry(self) -> KeyIndustry:
        e = self.raw.get("economy", {})
        return KeyIndustry(
            codes=tuple(str(c) for c in e.get("key_industry_codes", ())),
            label=str(e.get("key_industry_label", "")),
            workplace=str(e.get("key_industry_workplace", "")),
            naics=str(e.get("key_industry_naics", "")),
        )

    # --- paths ---

    @property
    def data_dir(self) -> Path:
        return ROOT / "data" / self.id

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def processed_dir(self) -> Path:
        return self.data_dir / "processed"

    @property
    def residents_csv(self) -> Path:
        return self.processed_dir / "residents.csv"

    @property
    def results_dir(self) -> Path:
        return self.data_dir / "results"

    @property
    def graph_dir(self) -> Path:
        return self.data_dir / "graph"

    @property
    def case_json(self) -> Path:
        """[case] path (relative to the repo root), else data/<id>/case/case.json."""
        raw = self.raw.get("case", {}).get("path")
        return ROOT / raw if raw else self.data_dir / "case" / "case.json"

    @property
    def county_geoid(self) -> str:
        return f"{self.state_fips}{self.county_fips}"


def load(path: str | Path) -> Venue:
    cfg = tomllib.loads(Path(path).read_text())
    v = cfg["venue"]
    c = cfg.get("census", {})
    return Venue(
        name=v["name"],
        county_name=v["county_name"],
        state_fips=v["state_fips"],
        state_abbr=v["state_abbr"],
        county_fips=v["county_fips"],
        place_fips=v["place_fips"],
        acs_release=c.get("acs_release", ""),
        pums_year=c.get("pums_year", 0),
        election_years=cfg.get("elections", {}).get("years", []),
        qcew_year=cfg.get("economy", {}).get("qcew_year", 0),
        gss_years=cfg.get("attitudes", {}).get("gss_years", []),
        raw=cfg,
    )


def config_path(path: str | os.PathLike[str] | None = None) -> Path:
    """`path`, else $JURY_CONFIG, else config/storm_lake.toml; relative paths also work
    from outside the repo root."""
    raw = Path(path if path is not None else (os.environ.get(CONFIG_ENV_VAR, "").strip() or DEFAULT_CONFIG))
    if raw.is_absolute() or raw.exists():
        return raw
    return ROOT / raw


@lru_cache(maxsize=8)
def _load_cached(path: str) -> Venue:
    return load(path)


def current(path: str | os.PathLike[str] | None = None) -> Venue:
    """The venue the engine runs for (see `config_path`)."""
    return _load_cached(str(config_path(path).resolve()))
