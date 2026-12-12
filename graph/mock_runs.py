"""Write MOCK jury runs in the RESULTS_SCHEMA.md v1.2 format, for tests and demos without an LLM.

    uv run python -m graph.mock_runs --runs 20 --out data/storm_lake/results/mock/runs.jsonl

No LLM is involved. Leanings come from crude hand-set rules, so these runs are for testing
the graph and dashboard only: the numbers say nothing about the case or the venue. Every
record carries `"mock": true`.

Personality, speaker rotation, stopping and verdicts come from `engine`. Each run depends only on its own
seed, so run-007 is the same whether 7 or 700 runs are generated.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from engine.case import Argument, Case, load_case
from engine.persona import Resident, assertiveness, excluded_reason, load_residents, persuadability
from engine.results import SCHEMA_VERSION
from engine.rules import (
    ROLE_LISTENER,
    final_verdict,
    pick_speakers,
    round1_role,
    stop_reason_after_round,
)
from engine.settings import DeliberationSettings, load_settings
from graph.validate import CASE_PATH, MOCK_RUNS, RESIDENTS_PATH, read_lines, validate_run

# --- Made-up numbers behind the mock leanings ---------------------------------

# Attitude answer -> push on the gut leaning (+ = guilty).
GUT_PRIOR: dict[str, dict[str, int]] = {
    "gun_in_home": {"yes": -10, "no": 10},
    "gun_permit_law": {"oppose": -8, "favor": 4},
    "ideology": {"conservative": -8, "moderate": 0, "liberal": 10},
    "afraid_at_night": {"yes": -8, "no": 3},
    "trust_in_people": {"can_trust": 8, "depends": 0, "cant_be_too_careful": -4},
    "courts_harshness": {"not_harsh_enough": 6, "about_right": 0, "too_harsh": -6},
}
GUT_NOISE = 14.0
EVIDENCE_PUSH, EVIDENCE_NOISE = 4.0, 8.0  # the trial as a whole

# Push of each argument on a juror of average persuadability; the side sets the sign.
ARGUMENT_STRENGTH = {
    "P1": 8, "P2": 10, "P3": 8, "P4": 4, "P5": 7, "P6": 6, "P7": 3,
    "D1": 8, "D2": 6, "D3": 7, "D4": 5, "D5": 4, "D6": 3, "D7": 3, "D8": 6,
}
DEFAULT_STRENGTH = 5
ARGUMENT_NOISE = 3.0
SAME_SIDE_BOOST, OTHER_SIDE_DAMP = 1.2, 0.8  # jurors accept more of what they already believe

# How fast a jury converges. One level is drawn per run, so some hang and some agree.
CONVERGENCE_LEVELS = (0.1, 0.5, 1.0)
DELIBERATION_NOISE = 2.0
LISTENER_INFLUENCED = 0.8  # chance a listener names who moved them

QUESTION_RATE = 0.15
VERDICT_A_ABOVE, VERDICT_B_ABOVE = 40, -10


def verdict_for(leaning: int) -> str:
    if leaning > VERDICT_A_ABOVE:
        return "A"
    return "B" if leaning > VERDICT_B_ABOVE else "C"


def load_pool() -> list[Resident]:
    """Residents the engine would draw from (it excuses limited-English speakers)."""
    return [r for r in load_residents(RESIDENTS_PATH) if excluded_reason(r) is None]


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


@dataclass
class _Juror:
    resident_id: str
    seat: int
    foreperson: bool
    persuadability: int
    assertiveness: int
    prior: float
    role: str = ROLE_LISTENER
    measurements: list[dict] = field(default_factory=list)

    @property
    def leaning(self) -> int:
        return self.measurements[-1]["leaning"]

    @property
    def openness(self) -> float:
        """Persuadability rescaled to 0.2 (stubborn) .. 1.8 (easily moved), 1.0 on average."""
        return 2 * self.persuadability / 100

    def to_record(self) -> dict:
        return {
            "resident_id": self.resident_id, "seat": self.seat, "foreperson": self.foreperson,
            "persuadability": self.persuadability, "assertiveness": self.assertiveness,
            "role": self.role, "measurements": self.measurements,
        }


class MockRun:
    """Simulates one jury with hand-set rules. `record()` returns the runs.jsonl object."""

    def __init__(self, number: int, seed: int, pool: list[Resident],
                 case: Case, settings: DeliberationSettings):
        self.number, self.seed = number, seed
        self.case, self.settings = case, settings
        self.rng = rng = random.Random(seed)
        self.convergence = rng.choice(CONVERGENCE_LEVELS)
        self.arguments = rng.sample(case.arguments, len(case.arguments))
        self.turns: list[dict] = []

        foreperson = rng.randrange(settings.jury_size)
        self.jurors = []
        for i, resident in enumerate(rng.sample(pool, settings.jury_size)):
            prior = sum(scores[getattr(resident, name)] for name, scores in GUT_PRIOR.items())
            self.jurors.append(_Juror(resident.resident_id, i + 1, i == foreperson,
                                      persuadability(resident), assertiveness(resident), prior))

    def record(self) -> dict:
        self._trial()
        self._hear_arguments()
        rounds_used, stop_reason = self._deliberate()
        s = self.settings
        return {
            "schema_version": SCHEMA_VERSION,
            "run_id": f"run-{self.number:03d}", "seed": self.seed,
            "case_id": self.case.case_id, "mock": True,
            "jury_size": s.jury_size, "decision_rule": s.decision_rule,
            "argument_order": [a.id for a in self.arguments],
            "arguments_removed": [], "wildcards": [],
            "speaker_rule": s.speaker_rule(),
            "max_rounds": s.max_rounds, "stalemate_rounds": s.stalemate_rounds,
            "rounds_used": rounds_used, "stop_reason": stop_reason,
            "final_verdict": final_verdict(self._verdicts(), s.decision_rule, s.jury_size),
            "model_juror": "mock-rules", "prompt_version": "mock-v1",
            "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "duration_s": 0.0,
            "jurors": [j.to_record() for j in self.jurors],
            "turns": self.turns,
        }

    # --- phases ---------------------------------------------------------------

    def _trial(self) -> None:
        for j in self.jurors:
            self._measure(j, "gut", "packet", j.prior + self.rng.gauss(0, GUT_NOISE),
                          "First impression from the neutral packet.", [])
        for j in self.jurors:
            item = self.rng.choice(self.case.evidence)
            self._measure(j, "evidence", "trial",
                          j.leaning + self.rng.gauss(EVIDENCE_PUSH, EVIDENCE_NOISE),
                          f"What stood out at trial: {item.name}.", [item.id])

    def _hear_arguments(self) -> None:
        for pos, arg in enumerate(self.arguments, start=1):
            sign = 1 if arg.side == "prosecution" else -1
            push = sign * ARGUMENT_STRENGTH.get(arg.id, DEFAULT_STRENGTH)
            for j in self.jurors:
                fit = SAME_SIDE_BOOST if j.leaning * sign > 0 else OTHER_SIDE_DAMP
                target = j.leaning + push * j.openness * fit + self.rng.gauss(0, ARGUMENT_NOISE)
                reason = self._effect(f'"{arg.title}"', j, target)
                self._measure(j, "argument", arg.id, target, reason, self._refs(arg), pos=pos)

    def _deliberate(self) -> tuple[int, str]:
        """Run rounds until `engine.rules` says stop. Returns (rounds_used, stop_reason)."""
        turns_so_far: Counter[str] = Counter()
        spoke_last: frozenset[str] = frozenset()
        by_id = {j.resident_id: j for j in self.jurors}
        history = [self._verdicts()]
        while True:
            round_ = len(history)
            mean = sum(j.leaning for j in self.jurors) / len(self.jurors)
            standings = {j.resident_id: (j.leaning, j.measurements[-1]["confidence"],
                                         j.measurements[-1]["verdict"]) for j in self.jurors}
            pick = pick_speakers(standings, turns_so_far, spoke_last,
                                 {j.resident_id: j.assertiveness for j in self.jurors},
                                 self.settings, self.rng)
            if round_ == 1:
                for j in self.jurors:
                    j.role = round1_role(j.resident_id, pick, standings)
            turns_so_far.update(pick.speakers)
            spoke_last = frozenset(pick.speakers)

            speakers = [by_id[rid] for rid in pick.speakers]
            for j in speakers:
                self._discuss(j, mean, self._speak(j, round_))
            for j in self.jurors:
                if j not in speakers:
                    self._discuss(j, mean, self.turns[-1], speakers)
            history.append(self._verdicts())
            if stop := stop_reason_after_round(round_, history, self.settings):
                return round_, stop

    def _speak(self, j: _Juror, round_: int) -> dict:
        arg = self._argument_for(j)
        opener = "Here's where I start." if round_ == 1 else "I keep coming back to this."
        turn = {"turn_id": f"t-{len(self.turns) + 1:02d}", "round": round_,
                "speaker_id": j.resident_id, "text": f"{opener} {arg.text}",
                "refs": self._refs(arg)}
        self.turns.append(turn)
        return turn

    def _discuss(self, j: _Juror, mean: float, turn: dict, speakers: list[_Juror] = ()) -> None:
        """Re-score one juror: pulled towards one speaker, or drifting towards the jury mean.

        As in the engine, only listeners name who moved them, and `turn` (the juror's own,
        or the round's last for a listener) is the trigger either way.
        """
        rng = self.rng
        rate = min(0.9, self.convergence * 0.5 * j.openness)
        noise = rng.gauss(0, DELIBERATION_NOISE)
        # Only someone who disagrees with a juror can move them.
        candidates = [s for s in speakers if s.leaning != j.leaning]
        influence = {}
        if candidates and rng.random() < LISTENER_INFLUENCED:
            # Assertive speakers persuade more, and so do those close to the majority view.
            weights = [(1 + s.assertiveness) * math.exp(-abs(s.leaning - mean) / 30)
                       for s in candidates]
            speaker = rng.choices(candidates, weights)[0]
            pull, about = speaker.leaning, "Another juror's point"
            influence["influenced_by"] = speaker.resident_id
        else:
            pull, about = mean, "The discussion"
        target = j.leaning + rate * (pull - j.leaning) + noise
        self._measure(j, "deliberation", turn["turn_id"], target, self._effect(about, j, target),
                      turn["refs"], round=turn["round"], **influence)

    # --- helpers --------------------------------------------------------------

    def _measure(self, j: _Juror, phase: str, trigger: str, target: float, reason: str,
                 refs: list[str], *, influenced_by: str | None = None, **position: int) -> None:
        leaning = round(_clamp(target, -100, 100))
        confidence = 30 + abs(leaning) * 0.5 + len(j.measurements) + self.rng.gauss(0, 6)
        m = {"phase": phase, "trigger": trigger, **position,
             "leaning": leaning, "confidence": round(_clamp(confidence, 0, 100)),
             "verdict": verdict_for(leaning), "reason": reason, "refs": list(refs)}
        if self.rng.random() < QUESTION_RATE:
            m["question"], m["q_target"] = self._question(refs)
        if influenced_by:
            m["influenced_by"] = influenced_by
        j.measurements.append(m)

    @staticmethod
    def _effect(about: str, j: _Juror, target: float) -> str:
        delta = round(_clamp(target, -100, 100)) - j.leaning
        if delta == 0:
            return f"{about} didn't change my mind."
        return f"{about} moved me towards {'guilty' if delta > 0 else 'not guilty'}."

    def _question(self, refs: list[str]) -> tuple[str, str]:
        """A question about what the juror just heard (an argument, fact or evidence id)."""
        arguments = {a.id: a.title for a in self.case.arguments}
        facts = {f.id: f.point for f in self.case.disputed_facts}
        evidence = {e.id: e.name for e in self.case.evidence}
        options = [r for r in refs if r in arguments or r in facts or r in evidence]
        # The gut step has no refs (the packet has no id), so it asks about a disputed fact.
        target = self.rng.choice(options or list(facts))
        if target in arguments:
            return f'What backs up "{arguments[target]}"?', target
        if target in facts:
            return f"What more do we know about this: {facts[target].rstrip('?')}?", target
        return f"Can we go over this again: {evidence[target]}?", target

    def _argument_for(self, j: _Juror) -> Argument:
        """An argument that fits the speaker's leaning."""
        side = "prosecution" if j.leaning > 0 else "defense"
        return self.rng.choice([a for a in self.arguments if a.side == side])

    def _refs(self, arg: Argument) -> list[str]:
        """The argument, plus one item it relies on if it has any."""
        return [arg.id, *self.rng.sample(arg.relies_on, min(1, len(arg.relies_on)))]

    def _verdicts(self) -> list[str]:
        return [j.measurements[-1]["verdict"] for j in self.jurors]


def generate_runs(n: int, seed: int = 0) -> list[dict]:
    """`n` validated mock runs with seeds `seed + 1` .. `seed + n`."""
    case, pool, settings = load_case(CASE_PATH), load_pool(), load_settings()
    known = {r.resident_id for r in pool}
    runs = []
    for number in range(1, n + 1):
        run = MockRun(number, seed + number, pool, case, settings).record()
        # Mock runs must be clean: even a warning means the generator has a bug.
        if issues := validate_run(run, case, known):
            raise ValueError("mock run breaks the schema:\n" + "\n".join(map(str, issues)))
        runs.append(run)
    return runs


def write_runs(runs: list[dict], path: Path) -> None:
    """Write one run per line. Refuses to replace a file that holds real runs."""
    if path.exists() and any(r.get("mock") is not True for r in read_lines(path)):
        raise FileExistsError(f"{path} holds real (non-mock) runs; not overwriting it")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for run in runs:
            f.write(json.dumps(run, ensure_ascii=False, separators=(",", ":")) + "\n")


def listener_rows(runs: list[dict]) -> list[dict]:
    """Deliberation measurements of jurors who did not speak in that round."""
    rows = []
    for r in runs:
        spoke = {(t["speaker_id"], t["round"]) for t in r["turns"]}
        rows += [m for j in r["jurors"] for m in j["measurements"]
                 if m["phase"] == "deliberation" and (j["resident_id"], m["round"]) not in spoke]
    return rows


def summary(runs: list[dict]) -> str:
    def mix(key: str) -> str:
        return ", ".join(f"{k}: {n}" for k, n in sorted(Counter(r[key] for r in runs).items()))

    ms = [m for r in runs for j in r["jurors"] for m in j["measurements"]]
    listening = listener_rows(runs)
    asked = sum("question" in m for m in ms) / len(ms)
    influenced = sum("influenced_by" in m for m in listening) / max(1, len(listening))
    return "\n".join([
        f"final_verdict  {mix('final_verdict')}",
        f"stop_reason    {mix('stop_reason')}",
        f"rounds_used    {mix('rounds_used')}",
        f"{len(ms)} measurements: {asked:.0%} with a question; "
        f"{influenced:.0%} of listener re-scores name an influencer",
    ])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write mock jury runs (RESULTS_SCHEMA.md v1.2).")
    parser.add_argument("--runs", type=int, default=20, help="number of juries (default 20)")
    parser.add_argument("--seed", type=int, default=0, help="run N uses seed SEED + N (default 0)")
    parser.add_argument("--out", type=Path, default=MOCK_RUNS)
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")

    runs = generate_runs(args.runs, args.seed)
    write_runs(runs, args.out)
    print(f"wrote {len(runs)} MOCK runs to {args.out}\n{summary(runs)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
