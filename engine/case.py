"""Load and validate the machine-readable case file.

The JSON case (e.g. data/storm_lake/case/night_knock.json) must stay in sync
with the human-readable CASE_FILE.md: same ids (P/D/E/F/W/X) and same argument
wording. tests/test_case.py fails if the two drift apart.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

Side = Literal["prosecution", "defense"]
VerdictCode = Literal["A", "B", "C"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Person(_Strict):
    role: Literal["defendant", "deceased"]
    name: str
    age: int
    background: list[str]
    excluded_from_jury: str | None = None


class DisputedFact(_Strict):
    id: str
    point: str
    prosecution: str
    defense: str


class Evidence(_Strict):
    id: str
    name: str
    description: str


class Witness(_Strict):
    id: str
    name: str
    side: Side
    role: str
    testimony: str


class VerdictOption(_Strict):
    code: VerdictCode
    label: str
    elements: list[str]


class Argument(_Strict):
    id: str
    side: Side
    title: str
    text: str
    relies_on: list[str]


class Wildcard(_Strict):
    id: str
    fact: str
    expected_effect: str
    in_evidence: bool
    related: list[str]


class Case(_Strict):
    schema_version: str
    case_id: str
    title: str
    court: str
    disclaimer: str
    source: str
    charge: str
    lesser_included: str
    defense: str
    jury_size: int
    decision_rule: str
    neutral_packet: str
    people: list[Person]
    agreed_facts: list[str]
    disputed_facts: list[DisputedFact]
    evidence: list[Evidence]
    witnesses: list[Witness]
    verdict_options: list[VerdictOption]
    legal_rules: list[str]
    arguments: list[Argument]
    wildcards: list[Wildcard]

    @field_validator("decision_rule")
    @classmethod
    def _rule_format(cls, v: str) -> str:
        if v != "unanimous" and not re.fullmatch(r"majority_\d+", v):
            raise ValueError(f"decision_rule must be 'unanimous' or 'majority_N', got {v!r}")
        return v

    @model_validator(mode="after")
    def _check_consistency(self) -> Case:
        if self.decision_rule.startswith("majority_"):
            n = int(self.decision_rule.removeprefix("majority_"))
            if not 0 < n <= self.jury_size:
                raise ValueError(f"{self.decision_rule} needs 1..{self.jury_size} votes")

        ids = [x.id for group in self._groups() for x in group]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"duplicate ids: {dupes}")

        citable = {x.id for x in [*self.evidence, *self.disputed_facts, *self.witnesses]}
        for item, refs in [(a, a.relies_on) for a in self.arguments] + [
            (w, w.related) for w in self.wildcards
        ]:
            unknown = sorted(set(refs) - citable)
            if unknown:
                raise ValueError(f"{item.id} refers to unknown ids: {unknown}")

        codes = sorted(v.code for v in self.verdict_options)
        if codes != ["A", "B", "C"]:
            raise ValueError(f"verdict_options must be exactly A, B, C; got {codes}")
        return self

    def _groups(self) -> list[list]:
        return [self.disputed_facts, self.evidence, self.witnesses, self.arguments, self.wildcards]

    def all_ids(self) -> set[str]:
        """Every P/D/E/F/W/X id in the case."""
        return {x.id for group in self._groups() for x in group}

    def argument(self, id: str) -> Argument:
        for a in self.arguments:
            if a.id == id:
                return a
        raise KeyError(f"no argument {id!r}")


def load_case(path: str | Path) -> Case:
    return Case.model_validate_json(Path(path).read_text(encoding="utf-8"))
