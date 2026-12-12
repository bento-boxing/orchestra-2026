import json
import re
import unicodedata
from pathlib import Path

import pytest
from pydantic import ValidationError

from engine.case import Case, load_case

ROOT = Path(__file__).resolve().parent.parent
CASE_JSON = ROOT / "data" / "storm_lake" / "case" / "night_knock.json"
CASE_MD = ROOT / "CASE_FILE.md"


@pytest.fixture(scope="module")
def case() -> Case:
    return load_case(CASE_JSON)


@pytest.fixture
def raw() -> dict:
    return json.loads(CASE_JSON.read_text(encoding="utf-8"))


def test_real_case_loads(case):
    sides = [a.side for a in case.arguments]
    assert len(case.arguments) == 15
    assert sides.count("prosecution") == 7
    assert sides.count("defense") == 8
    assert len(case.evidence) == 12
    assert len(case.disputed_facts) == 6
    assert len(case.witnesses) == 11
    assert len(case.wildcards) == 6
    assert case.argument("P1").title == "The locked door"


def test_ids_match_case_file(case):
    md_ids = set(re.findall(r"\*\*([PDEFWX]\d+)\*\*", CASE_MD.read_text(encoding="utf-8")))
    assert md_ids == case.all_ids()


def _norm(s: str) -> str:
    """Ignore markdown italics/bold, quote style (incl. quotes vs italics) and accents."""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[*\"'‘’“”]", "", s)
    return " ".join(s.split())


def _md_argument_rows() -> dict[str, list[str]]:
    """Rows of the section 8 argument tables: id -> [title, core line, relies on]."""
    rows = {}
    for line in CASE_MD.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\|\s*\*\*([PD]\d+)\*\*\s*\|(.*)\|\s*$", line)
        if m:
            rows[m.group(1)] = [c.strip() for c in m.group(2).split("|")]
    return rows


def test_argument_wording_matches_case_file(case):
    rows = _md_argument_rows()
    assert set(rows) == {a.id for a in case.arguments}
    for a in case.arguments:
        title, core_line, relies_on = rows[a.id]
        assert _norm(a.title) == _norm(title), a.id
        assert _norm(a.text) == _norm(core_line), a.id
        assert set(re.findall(r"[EFW]\d+", relies_on)) == set(a.relies_on), a.id


def test_unknown_relies_on_rejected(raw):
    raw["arguments"][0]["relies_on"].append("E99")
    with pytest.raises(ValidationError, match="E99"):
        Case.model_validate(raw)


def test_duplicate_id_rejected(raw):
    raw["wildcards"][0]["id"] = "E1"
    with pytest.raises(ValidationError, match="duplicate"):
        Case.model_validate(raw)


def test_extra_field_rejected(raw):
    raw["evidence"][0]["descripton"] = "typo"
    with pytest.raises(ValidationError, match="descripton"):
        Case.model_validate(raw)


def test_majority_larger_than_jury_rejected(raw):
    raw["decision_rule"] = "majority_13"
    with pytest.raises(ValidationError, match="majority_13"):
        Case.model_validate(raw)
