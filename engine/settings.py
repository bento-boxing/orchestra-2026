"""Deliberation settings, read from the venue config (TOML).

The config path comes from the `JURY_CONFIG` env var, defaulting to
`config/storm_lake.toml` in the repo root.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from engine.rules import parse_rule

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = "config/storm_lake.toml"
CONFIG_ENV_VAR = "JURY_CONFIG"


@dataclass(frozen=True)
class DeliberationSettings:
    """Jury size, decision rule, stopping rules and speaker rule for one run.

    `stalemate_rounds`: stop once no juror's verdict has changed for this many rounds
    in a row (0 = off). `speaker_threshold` is kept for the schema's `speaker_rule` but
    no longer picks speakers: speakers rotate (`rules.pick_speakers`).

    `judge_instruction`: instead of stopping a deadlocked jury, the judge gives a
    verdict-urging instruction once and sends it back (`rules.deliberation_step`); it is
    given after a stalemate, or after round `instruction_by_round` if there is no verdict
    by then. Off (the default) = stop on stalemate as before.
    """

    jury_size: int = 12
    decision_rule: str = "unanimous"
    max_rounds: int = 6
    stop_when_unanimous: bool = True
    stalemate_rounds: int = 3
    speaker_threshold: int = 60
    speakers_per_side: int = 2
    swing_speakers: int = 1
    judge_instruction: bool = False
    instruction_by_round: int = 6

    def __post_init__(self) -> None:
        if self.jury_size < 1:
            raise ValueError(f"jury_size must be >= 1, got {self.jury_size}")
        parse_rule(self.decision_rule, self.jury_size)
        if self.max_rounds < 1:
            raise ValueError(f"max_rounds must be >= 1, got {self.max_rounds}")
        if self.stalemate_rounds < 0:
            raise ValueError(f"stalemate_rounds must be >= 0 (0 = off), got {self.stalemate_rounds}")
        if not 0 <= self.speaker_threshold <= 100:
            raise ValueError(f"speaker_threshold must be 0..100, got {self.speaker_threshold}")
        if self.speakers_per_side < 0:
            raise ValueError(f"speakers_per_side must be >= 0, got {self.speakers_per_side}")
        if self.swing_speakers < 0:
            raise ValueError(f"swing_speakers must be >= 0, got {self.swing_speakers}")
        if self.judge_instruction and not 1 <= self.instruction_by_round < self.max_rounds:
            raise ValueError(
                f"instruction_by_round must be 1..max_rounds-1 ({self.max_rounds - 1}) with "
                f"judge_instruction on, got {self.instruction_by_round}"
            )

    def speaker_rule(self) -> dict[str, int | bool]:
        """The run-level `speaker_rule` object from RESULTS_SCHEMA.md (speakers rotate)."""
        return {
            "threshold": self.speaker_threshold,
            "per_side": self.speakers_per_side,
            "swing": self.swing_speakers,
            "rotate": True,
        }


def _resolve_path(path: str | os.PathLike[str] | None) -> Path:
    raw = Path(path if path is not None else os.environ.get(CONFIG_ENV_VAR, DEFAULT_CONFIG))
    if raw.is_absolute() or raw.exists():
        return raw
    return REPO_ROOT / raw  # relative paths also work when run from outside the repo root


def load_settings(path: str | os.PathLike[str] | None = None) -> DeliberationSettings:
    """Load settings from `path`, else $JURY_CONFIG, else config/storm_lake.toml.

    Reads `[jury].jury_size` and the `[deliberation]` table; missing keys use the
    dataclass defaults. `decision_rule` may sit in either table.
    """
    with open(_resolve_path(path), "rb") as f:
        cfg = tomllib.load(f)
    jury = cfg.get("jury", {})
    delib = cfg.get("deliberation", {})
    defaults = DeliberationSettings()
    return DeliberationSettings(
        jury_size=int(jury.get("jury_size", defaults.jury_size)),
        decision_rule=str(
            delib.get("decision_rule", jury.get("decision_rule", defaults.decision_rule))
        ),
        max_rounds=int(delib.get("max_rounds", defaults.max_rounds)),
        stop_when_unanimous=bool(delib.get("stop_when_unanimous", defaults.stop_when_unanimous)),
        stalemate_rounds=int(delib.get("stalemate_rounds", defaults.stalemate_rounds)),
        speaker_threshold=int(delib.get("speaker_threshold", defaults.speaker_threshold)),
        speakers_per_side=int(delib.get("speakers_per_side", defaults.speakers_per_side)),
        swing_speakers=int(delib.get("swing_speakers", defaults.swing_speakers)),
        judge_instruction=bool(delib.get("judge_instruction", defaults.judge_instruction)),
        instruction_by_round=int(delib.get("instruction_by_round", defaults.instruction_by_round)),
    )
