"""Facts for the trial playbook, computed in code from runs.jsonl (no LLM).

Everything here is plain statistics on `engine.results.RunRecord`s, so every number the
playbook quotes can be traced back to a field in `playbook_facts.json`.

Intervals are 95% bootstrap intervals that resample whole juries (jurors in one room hear
the same arguments in the same order and talk to each other, so their shifts are not
independent), as in graph/analyse.py. Proportions over juries use a Wilson interval.

Jury-selection facts use attitude and life-circumstance columns only (`SEGMENT_COLUMNS`).
Race, ethnicity, origin, ancestry, birthplace, citizenship, language, English ability, sex
and religion are never read (Batson v. Kentucky; J.E.B. v. Alabama).
"""

from __future__ import annotations

import hashlib
import math
import os
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd

from engine.case import Case
from engine.persona import DEFAULT_RESIDENTS, REPO_ROOT, RESIDENTS_ENV_VAR
from engine.results import JurorRecord, Measurement, RunRecord, verdict_history

SEED = 42
RESAMPLES = 2000
MIN_GROUP = 20  # jurors per group (and in the rest) before a segment contrast is reported
MOVE_THRESHOLD = 15  # leaning points that count as "moved" (trial + arguments, persuasive moments)
TOP_MOMENTS = 8
TOP_QUESTION_TARGETS = 12
EXAMPLE_QUESTIONS = 3
TOP_REFS = 12
MAX_SEGMENT_CONTRASTS = 40
QUOTE_CHARS = 450
REASON_CHARS = 220

VERDICT_RANK = {"C": 0, "B": 1, "A": 2}  # higher = closer to Murder 2
VERDICTS = ("A", "B", "C")
SIDE_SIGN = {"prosecution": 1, "defense": -1}  # + leaning = toward guilty

# Attitude / life-circumstance columns of residents.csv that segment facts may use.
# `educ_group` is derived from `educ` (7 levels collapsed to 3).
SEGMENT_COLUMNS: tuple[str, ...] = (
    "community", "age_band", "party", "ideology", "educ_group",
    "gun_in_home", "gun_permit_law", "police_force_ok", "afraid_at_night",
    "trust_in_people", "courts_harshness", "death_penalty", "confidence_supreme_court",
    "lives_alone", "children_in_household", "homeowner", "lot_10_acres_plus",
    "works_in_meatpacking", "works_in_agriculture", "veteran",
)
# Never used for jury-selection facts. Listed so tests can check they never leak in.
# `segment_id`/`template_id` encode ethnicity and sex; `immigration_level` is left out as a
# likely proxy for national origin.
PROTECTED_COLUMNS: tuple[str, ...] = (
    "sex", "ethnicity", "race_detail", "hispanic_origin", "ancestry", "ancestry_code",
    "birthplace", "birthplace_code", "born_in_us", "born_in_state", "year_of_entry_us",
    "citizenship", "home_language", "home_language_code", "english_ability",
    "religion", "religious_attendance", "has_disability", "hearing_difficulty",
    "segment_id", "template_id", "immigration_level",
)
assert not set(SEGMENT_COLUMNS) & set(PROTECTED_COLUMNS)

_EDUC_GROUP = {
    "less_than_9th": "no_college", "9th_12th_no_diploma": "no_college", "high_school": "no_college",
    "some_college": "some_college_or_associate", "associate": "some_college_or_associate",
    "bachelor": "bachelor_or_higher", "graduate": "bachelor_or_higher",
}
_BOOL_TEXT = {"True": "yes", "False": "no"}


# --------------------------------------------------------------------------- inputs


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def residents_path() -> Path:
    raw = Path(os.environ.get(RESIDENTS_ENV_VAR, DEFAULT_RESIDENTS))
    return raw if raw.is_absolute() or raw.exists() else REPO_ROOT / raw


def load_segments(path: str | Path | None = None, resident_ids: Iterable[str] | None = None) -> dict[str, dict[str, str]]:
    """resident_id -> {segment column: value} for the allowed columns only.

    Only `SEGMENT_COLUMNS` (plus `educ`, to derive `educ_group`) are read from the CSV, so
    protected columns never enter the analysis. Booleans become "yes"/"no"; blanks are dropped.
    """
    wanted = [c for c in SEGMENT_COLUMNS if c != "educ_group"] + ["educ"]
    df = pd.read_csv(path or residents_path(), dtype=str, keep_default_na=False,
                     usecols=lambda c: c in {"resident_id", *wanted})
    if resident_ids is not None:
        df = df[df["resident_id"].isin(set(resident_ids))]
    out: dict[str, dict[str, str]] = {}
    for row in df.to_dict("records"):
        seg: dict[str, str] = {}
        for c in SEGMENT_COLUMNS:
            v = _EDUC_GROUP.get(row.get("educ", "")) if c == "educ_group" else row.get(c, "")
            v = _BOOL_TEXT.get(v, v) if v else v
            if v:
                seg[c] = v
        out[row["resident_id"]] = seg
    return out


# --------------------------------------------------------------------------- statistics


def _r(x: float | None, nd: int = 2) -> float | None:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    return round(float(x), nd)


def wilson(k: int, n: int, z: float = 1.96) -> list[float | None]:
    """95% Wilson interval for k successes out of n."""
    if n == 0:
        return [None, None]
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [_r(max(0.0, centre - half), 3), _r(min(1.0, centre + half), 3)]


class JuryBootstrap:
    """Bootstrap over juries: one fixed matrix of resampled jury indices, reused for every test."""

    def __init__(self, run_ids: list[str], seed: int = SEED, resamples: int = RESAMPLES):
        self.run_ids = list(run_ids)
        self.index = {r: i for i, r in enumerate(self.run_ids)}
        n = len(self.run_ids)
        self.picks = np.random.default_rng(seed).integers(0, n, (resamples, n)) if n else np.zeros((0, 0), int)

    def _boot_mean(self, idx: np.ndarray, values: np.ndarray) -> np.ndarray:
        n = len(self.run_ids)
        sums = np.bincount(idx, weights=values, minlength=n)
        counts = np.bincount(idx, minlength=n).astype(float)
        with np.errstate(invalid="ignore", divide="ignore"):
            return sums[self.picks].sum(axis=1) / counts[self.picks].sum(axis=1)

    def mean_ci(self, run_ids: list[str], values: list[float]) -> dict[str, Any]:
        """{mean, ci: [low, high], n, juries}. ci is null when fewer than 2 juries have data."""
        if not values:
            return {"mean": None, "ci": [None, None], "n": 0, "juries": 0}
        idx = np.array([self.index[r] for r in run_ids])
        vals = np.asarray(values, dtype=float)
        juries = len(set(run_ids))
        ci: list[float | None] = [None, None]
        if juries >= 2:
            boot = self._boot_mean(idx, vals)
            lo, hi = np.nanpercentile(boot, [2.5, 97.5])
            ci = [_r(lo), _r(hi)]
        return {"mean": _r(vals.mean()), "ci": ci, "n": len(vals), "juries": juries}

    def diff_ci(self, run_ids: list[str], values: list[float], in_group: list[bool]) -> dict[str, Any]:
        """Mean(group) - mean(rest), with a jury-resampling interval."""
        idx = np.array([self.index[r] for r in run_ids])
        vals = np.asarray(values, dtype=float)
        g = np.asarray(in_group, dtype=bool)
        diff = vals[g].mean() - vals[~g].mean()
        boot = self._boot_mean(idx[g], vals[g]) - self._boot_mean(idx[~g], vals[~g])
        lo, hi = np.nanpercentile(boot, [2.5, 97.5])
        return {"diff": _r(diff), "ci": [_r(lo), _r(hi)]}


def excludes_zero(ci: list[float | None]) -> bool:
    lo, hi = ci
    return lo is not None and hi is not None and (lo > 0 or hi < 0)


# --------------------------------------------------------------------------- run helpers


def seated(run: RunRecord) -> list[JurorRecord]:
    return [j for j in run.jurors if j.excluded_reason is None and j.measurements]


def _ok(m: Measurement) -> bool:
    return m.valid is not False


def final_votes(run: RunRecord) -> dict[str, int]:
    c = Counter(j.measurements[-1].verdict for j in seated(run))
    return {v: c.get(v, 0) for v in VERDICTS}


def majority_verdict(votes: dict[str, int]) -> str:
    top = max(votes.values()) if votes else 0
    leaders = [v for v, n in votes.items() if n == top]
    return leaders[0] if len(leaders) == 1 else "split"


def strong_majority(run: RunRecord, votes: dict[str, int]) -> bool:
    mv = majority_verdict(votes)
    return mv != "split" and votes[mv] >= run.jury_size - 2


def split_label(votes: dict[str, int]) -> str:
    return "-".join(f"{votes[v]}{v}" for v in VERDICTS if votes[v])


def verdict_direction(before: str, after: str) -> str | None:
    """'toward_guilty' / 'toward_not_guilty' when the verdict moved, else None."""
    if before == after or before not in VERDICT_RANK or after not in VERDICT_RANK:
        return None
    return "toward_guilty" if VERDICT_RANK[after] > VERDICT_RANK[before] else "toward_not_guilty"


def _trim(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + " …"


def _shares(values: list[str], order: Iterable[str]) -> dict[str, float]:
    n = len(values)
    c = Counter(values)
    return {k: _r(c.get(k, 0) / n, 3) if n else None for k in order}


@dataclass
class Labels:
    """id -> short title for every argument, fact, evidence, witness and wildcard."""

    titles: dict[str, str]
    sides: dict[str, str]

    @classmethod
    def from_case(cls, case: Case) -> Labels:
        titles = {a.id: a.title for a in case.arguments}
        titles |= {f.id: f.point for f in case.disputed_facts}
        titles |= {e.id: e.name for e in case.evidence}
        titles |= {w.id: f"{w.name} ({w.role})" for w in case.witnesses}
        titles |= {x.id: x.fact for x in case.wildcards}
        return cls(titles, {a.id: a.side for a in case.arguments})

    def get(self, id_: str | None) -> str | None:
        return self.titles.get(id_) if id_ else None


def _levels(values: Iterable[str | None]) -> list[str]:
    """Levels to contrast with the rest. A two-level column is tested once ("yes", else the first
    level), since its other level is the same contrast mirrored."""
    levels = sorted({v for v in values if v})
    if len(levels) == 2:
        return ["yes"] if "yes" in levels else levels[:1]
    return levels


def _kind(id_: str) -> str:
    return {"P": "argument", "D": "argument", "E": "evidence", "F": "disputed_fact",
            "W": "witness", "X": "wildcard", "t": "turn"}.get(id_[:1], "other")


# --------------------------------------------------------------------------- sections


def meta(runs: list[RunRecord], runs_path: Path | None, sha: str | None) -> dict[str, Any]:
    distinct = lambda f: sorted({str(f(r)) for r in runs})  # noqa: E731
    invalid = sum(1 for r in runs for j in r.jurors for m in j.measurements if not _ok(m))
    total = sum(len(j.measurements) for r in runs for j in r.jurors)
    warnings = []
    for label, values in (("model_juror", distinct(lambda r: r.model_juror)),
                          ("prompt_version", distinct(lambda r: r.prompt_version)),
                          ("decision_rule", distinct(lambda r: r.decision_rule)),
                          ("arguments_removed", distinct(lambda r: sorted(r.arguments_removed))),
                          ("wildcards", distinct(lambda r: sorted(r.wildcards))),
                          ("judge_instruction", distinct(lambda r: getattr(r, "judge_instruction", False)))):
        if len(values) > 1:
            warnings.append(f"runs mix several {label} values {values}: results pool different set-ups")
    if any(r.mock for r in runs):
        warnings.append("file contains MOCK runs: numbers say nothing about the case")
    return {
        "runs_file": str(runs_path) if runs_path else None,
        "runs_sha256": sha,
        "juries": len(runs),
        "jurors": sum(len(seated(r)) for r in runs),
        "mock": any(r.mock for r in runs),
        "model_juror": distinct(lambda r: r.model_juror),
        "prompt_version": distinct(lambda r: r.prompt_version),
        "schema_version": distinct(lambda r: r.schema_version),
        "decision_rule": distinct(lambda r: r.decision_rule),
        "arguments_removed": distinct(lambda r: ",".join(r.arguments_removed) or "none"),
        "wildcards": distinct(lambda r: ",".join(r.wildcards) or "none"),
        "invalid_measurements": {"n": invalid, "of": total},
        "warnings": warnings,
    }


def verdict_stats(runs: list[RunRecord], boot: JuryBootstrap) -> dict[str, Any]:
    n = len(runs)
    fv = Counter(r.final_verdict for r in runs)
    hung = [r for r in runs if r.final_verdict == "hung"]
    hung_views = []
    for r in hung:
        votes = final_votes(r)
        hung_views.append((majority_verdict(votes), strong_majority(r, votes), split_label(votes)))
    rows_run, rows_v = [], []
    for r in runs:
        for j in seated(r):
            rows_run.append(r.run_id)
            rows_v.append(j.measurements[-1].verdict)
    juror_votes = {}
    for v in VERDICTS:
        s = boot.mean_ci(rows_run, [1.0 if x == v else 0.0 for x in rows_v])
        juror_votes[v] = {"share": _r(s["mean"], 3), "ci": s["ci"], "n": rows_v.count(v)}
    return {
        "juries": n,
        "final_verdict": {v: {"n": fv.get(v, 0), "share": _r(fv.get(v, 0) / n, 3) if n else None,
                              "ci": wilson(fv.get(v, 0), n)} for v in (*VERDICTS, "hung")},
        "hang_rate": {"share": _r(len(hung) / n, 3) if n else None, "ci": wilson(len(hung), n), "n": len(hung)},
        "hung_juries": {
            "n": len(hung),
            "majority_verdict": dict(Counter(m for m, _, _ in hung_views)),
            "strong_majority": sum(1 for _, s, _ in hung_views if s),
            "splits": dict(Counter(s for _, _, s in hung_views).most_common()),
            "note": "majority_verdict = verdict with most final votes ('split' on a tie); "
                    "strong_majority = at least jury_size-2 jurors share it. Never the legal outcome.",
        },
        "juror_final_votes": juror_votes,
        "stop_reason": dict(Counter(r.stop_reason for r in runs)),
        "rounds_used": {"mean": _r(np.mean([r.rounds_used for r in runs])) if runs else None,
                        "distribution": dict(sorted(Counter(r.rounds_used for r in runs).items()))},
    }


def judge_instruction_stats(runs: list[RunRecord]) -> dict[str, Any]:
    """Schema 1.3 judge's verdict-urging instruction. 1.2 records have none of these fields."""
    enabled = [r for r in runs if getattr(r, "judge_instruction", False)]
    if not enabled:
        return {"present": False, "note": "no run in this file had the judge's instruction switched on "
                                          "(schema 1.2 behaviour: a deadlocked jury stops on the first stalemate)"}
    given = [r for r in enabled if getattr(r, "judge_instruction_round", None) is not None]
    changes = Counter()
    jurors_after = 0
    for r in given:
        k = r.judge_instruction_round
        hist = verdict_history(r)
        if k >= len(hist):
            continue
        at, last = hist[k], hist[-1]
        for rid, v in at.items():
            jurors_after += 1
            d = verdict_direction(v or "", last.get(rid) or "")
            if d:
                changes[d] += 1
    return {
        "present": True,
        "juries_enabled": len(enabled),
        "juries_given": len(given),
        "given_rate": {"share": _r(len(given) / len(enabled), 3), "ci": wilson(len(given), len(enabled))},
        "given_after_round": dict(sorted(Counter(r.judge_instruction_round for r in given).items())),
        "final_verdict_after_instruction": dict(Counter(r.final_verdict for r in given)),
        "reached_verdict_after_instruction": sum(1 for r in given if r.final_verdict != "hung"),
        "final_verdict_without_instruction": dict(Counter(r.final_verdict for r in enabled if r not in given)),
        "juror_verdict_changes_after_instruction": {"jurors": jurors_after, **dict(changes)},
    }


def _argument_rows(runs: list[RunRecord]) -> list[dict[str, Any]]:
    rows = []
    for r in runs:
        for j in seated(r):
            ms = j.measurements
            for prev, m in zip(ms, ms[1:]):
                if m.phase != "argument" or not (_ok(m) and _ok(prev)):
                    continue
                rows.append({"run_id": r.run_id, "resident_id": j.resident_id, "arg": m.trigger,
                             "pos": m.pos, "delta": m.leaning - prev.leaning,
                             "vchange": verdict_direction(prev.verdict, m.verdict)})
    return rows


def argument_effects(runs: list[RunRecord], labels: Labels, boot: JuryBootstrap) -> list[dict[str, Any]]:
    by_arg: dict[str, list[dict]] = defaultdict(list)
    for row in _argument_rows(runs):
        by_arg[row["arg"]].append(row)
    out = []
    for arg in sorted(by_arg, key=lambda a: (a[0] != "P", int(a[1:]) if a[1:].isdigit() else 0)):
        rows = by_arg[arg]
        side = labels.sides.get(arg, "unknown")
        sign = SIDE_SIGN.get(side, 0)
        s = boot.mean_ci([x["run_id"] for x in rows], [x["delta"] for x in rows])
        deltas = [x["delta"] for x in rows]
        n = len(rows)
        clear = excludes_zero(s["ci"])
        direction = ("toward_guilty" if s["mean"] > 0 else "toward_not_guilty") if clear else "unclear"
        own = None if s["mean"] is None else _r(s["mean"] * sign)
        own_ci = sorted(x * sign for x in s["ci"]) if None not in s["ci"] else [None, None]
        vc = Counter(x["vchange"] for x in rows if x["vchange"])
        positions = [x["pos"] for x in rows if x["pos"]]
        half = max(positions) / 2 if positions else 0
        early = [x for x in rows if x["pos"] and x["pos"] <= half]
        late = [x for x in rows if x["pos"] and x["pos"] > half]
        out.append({
            "id": arg, "side": side, "title": labels.get(arg),
            "n": n, "juries": s["juries"],
            "mean_delta": s["mean"], "ci": s["ci"],
            "effect_for_own_side": own, "effect_for_own_side_ci": own_ci,
            "clear": clear, "direction": direction,
            "backfire": clear and sign != 0 and (s["mean"] * sign) < 0,
            "share_moved_toward_guilty": _r(sum(d > 0 for d in deltas) / n, 3),
            "share_moved_toward_not_guilty": _r(sum(d < 0 for d in deltas) / n, 3),
            "share_unmoved": _r(sum(d == 0 for d in deltas) / n, 3),
            "share_moved_15_plus_toward_own_side": _r(sum(d * sign >= MOVE_THRESHOLD for d in deltas) / n, 3) if sign else None,
            "verdict_changes": {"toward_guilty": vc.get("toward_guilty", 0),
                                "toward_not_guilty": vc.get("toward_not_guilty", 0)},
            "mean_delta_heard_early": _r(np.mean([x["delta"] for x in early])) if early else None,
            "mean_delta_heard_late": _r(np.mean([x["delta"] for x in late])) if late else None,
        })
    return out


def trial_effect(runs: list[RunRecord], boot: JuryBootstrap) -> dict[str, Any]:
    stages: dict[str, list[tuple[str, Measurement]]] = defaultdict(list)
    for r in runs:
        for j in seated(r):
            ms = j.measurements
            gut = next((m for m in ms if m.phase == "gut"), None)
            ev = next((m for m in ms if m.phase == "evidence"), None)
            args = [m for m in ms if m.phase == "argument"]
            for name, m in (("gut", gut), ("after_trial", ev),
                            ("after_arguments", args[-1] if args else ev), ("final", ms[-1])):
                if m is not None:
                    stages[name].append((r.run_id, m))
    out: dict[str, Any] = {"stages": {}}
    for name in ("gut", "after_trial", "after_arguments", "final"):
        rows = stages.get(name, [])
        s = boot.mean_ci([x for x, _ in rows], [m.leaning for _, m in rows])
        out["stages"][name] = {"mean_leaning": s["mean"], "ci": s["ci"], "n": s["n"],
                               "verdict_mix": _shares([m.verdict for _, m in rows], VERDICTS)}
    out["note"] = "leaning -100 = certain not guilty, +100 = certain guilty of Murder 2"
    return out


def mover_refs(runs: list[RunRecord], labels: Labels) -> dict[str, Any]:
    """Evidence/facts/witnesses cited during trial + arguments by jurors who moved >= 15 points."""
    groups: dict[str, list[set[str]]] = defaultdict(list)
    for r in runs:
        for j in seated(r):
            ms = j.measurements
            gut = next((m for m in ms if m.phase == "gut"), None)
            pre = [m for m in ms if m.phase in ("evidence", "argument")]
            if gut is None or not pre:
                continue
            move = pre[-1].leaning - gut.leaning
            g = ("toward_guilty" if move >= MOVE_THRESHOLD else
                 "toward_not_guilty" if move <= -MOVE_THRESHOLD else "little_change")
            groups[g].append({ref for m in pre for ref in m.refs if _kind(ref) not in ("argument", "turn")})
    sizes = {g: len(v) for g, v in groups.items()}

    def share(g: str, ref: str) -> float:
        return sum(ref in s for s in groups.get(g, [])) / sizes[g] if sizes.get(g) else 0.0

    out: dict[str, Any] = {
        "definition": f"movement = leaning after the last argument minus gut leaning; moved = at least "
                      f"{MOVE_THRESHOLD} points. Refs counted once per juror across trial and argument measurements.",
        "jurors": sizes,
    }
    for g, other in (("toward_guilty", "toward_not_guilty"), ("toward_not_guilty", "toward_guilty")):
        counts = Counter(ref for s in groups.get(g, []) for ref in s)
        rows = [{"id": ref, "label": labels.get(ref), "jurors": n, "share": _r(share(g, ref), 3),
                 "share_in_other_group": _r(share(other, ref), 3),
                 "difference": _r(share(g, ref) - share(other, ref), 3)} for ref, n in counts.items()]
        out[g] = {
            "most_cited": sorted(rows, key=lambda x: (-x["jurors"], x["id"]))[:TOP_REFS // 2],
            "more_often_than_other_group": [x for x in sorted(rows, key=lambda x: (-x["difference"], x["id"]))
                                            if x["difference"] > 0][:TOP_REFS // 2],
        }
    return out


def open_questions(runs: list[RunRecord], labels: Labels) -> dict[str, Any]:
    by_target: dict[str, list[tuple[str, str, str, str]]] = defaultdict(list)
    total = untargeted = 0
    for r in runs:
        for j in seated(r):
            for m in j.measurements:
                if not m.question:
                    continue
                total += 1
                if not m.q_target:
                    untargeted += 1
                    continue
                by_target[m.q_target].append((r.run_id, j.resident_id, m.phase, m.question.strip()))
    targets = []
    for t, qs in by_target.items():
        examples, seen_runs = [], set()
        for run_id, _, _, text in sorted(qs, key=lambda q: (q[0], len(q[3]))):
            if run_id in seen_runs or len(text) > 220:
                continue
            seen_runs.add(run_id)
            examples.append(text)
            if len(examples) == EXAMPLE_QUESTIONS:
                break
        targets.append({
            "id": t, "kind": _kind(t), "label": labels.get(t), "questions": len(qs),
            "jurors": len({(q[0], q[1]) for q in qs}), "juries": len({q[0] for q in qs}),
            "by_phase": dict(Counter(q[2] for q in qs)), "examples": examples,
        })
    targets.sort(key=lambda x: (-x["jurors"], -x["questions"], x["id"]))
    return {"questions": total, "without_target": untargeted,
            "note": "a juror can ask about the same thing at every step, so `jurors` says more than `questions`",
            "targets": targets[:TOP_QUESTION_TARGETS]}


def persuasive_moments(runs: list[RunRecord]) -> dict[str, Any]:
    """Listener measurements naming who moved them, with |delta| >= 15 or a verdict change,
    joined to that speaker's turn in the same round."""
    found: dict[str, list[dict[str, Any]]] = {"toward_guilty": [], "toward_not_guilty": []}
    turn_refs: dict[str, Counter] = {"toward_guilty": Counter(), "toward_not_guilty": Counter()}
    credited = 0
    for r in runs:
        turns = {(t.speaker_id, t.round): t for t in r.turns}
        speaker_verdict = {}
        for j in seated(r):
            for m in j.measurements:
                if m.phase == "deliberation":
                    speaker_verdict[(j.resident_id, m.trigger)] = m.verdict
        for j in seated(r):
            ms = j.measurements
            for prev, m in zip(ms, ms[1:]):
                if m.phase != "deliberation" or not m.influenced_by or not (_ok(m) and _ok(prev)):
                    continue
                credited += 1
                delta = m.leaning - prev.leaning
                vdir = verdict_direction(prev.verdict, m.verdict)
                if abs(delta) < MOVE_THRESHOLD and not vdir:
                    continue
                direction = vdir or ("toward_guilty" if delta > 0 else "toward_not_guilty")
                turn = turns.get((m.influenced_by, m.round))
                if turn is None:
                    continue
                turn_refs[direction].update(set(turn.refs))
                found[direction].append({
                    "run_id": r.run_id, "round": m.round, "turn_id": turn.turn_id,
                    "speaker_id": turn.speaker_id,
                    "speaker_verdict": speaker_verdict.get((turn.speaker_id, turn.turn_id)),
                    "listener_id": j.resident_id,
                    "listener_before": {"leaning": prev.leaning, "verdict": prev.verdict},
                    "listener_after": {"leaning": m.leaning, "verdict": m.verdict},
                    "delta": delta, "verdict_changed": vdir is not None,
                    "quote": _trim(turn.text, QUOTE_CHARS), "turn_refs": turn.refs,
                    "listener_reason": _trim(m.reason, REASON_CHARS),
                })
    out: dict[str, Any] = {
        "definition": f"deliberation measurements with influenced_by where the listener's leaning moved "
                      f">= {MOVE_THRESHOLD} or their verdict changed; quote = that speaker's turn in the "
                      f"same round. Quotes are SIMULATED juror statements.",
        "credited_measurements": credited,
    }
    for d, rows in found.items():
        rows.sort(key=lambda x: (-x["verdict_changed"], -abs(x["delta"]), x["run_id"], x["turn_id"]))
        out[d] = {"n": len(rows), "top": rows[:TOP_MOMENTS],
                  "refs_in_persuasive_turns": dict(turn_refs[d].most_common(TOP_REFS))}
    return out


def holdouts(runs: list[RunRecord], segments: dict[str, dict[str, str]], labels: Labels) -> dict[str, Any]:
    rows, profile_all, profile_hold = [], defaultdict(Counter), defaultdict(Counter)
    ref_counts: Counter = Counter()
    splits = 0
    jurors_in_hung = 0
    for r in runs:
        if r.final_verdict != "hung":
            continue
        votes = final_votes(r)
        mv = majority_verdict(votes)
        if mv == "split":
            splits += 1
            continue
        for j in seated(r):
            jurors_in_hung += 1
            seg = segments.get(j.resident_id, {})
            for c in SEGMENT_COLUMNS:
                if c in seg:
                    profile_all[c][seg[c]] += 1
            last = j.measurements[-1]
            if last.verdict == mv:
                continue
            delib = [m for m in j.measurements if m.phase == "deliberation"]
            refs = sorted({ref for m in delib for ref in m.refs})
            ref_counts.update(refs)
            for c in SEGMENT_COLUMNS:
                if c in seg:
                    profile_hold[c][seg[c]] += 1
            rows.append({"run_id": r.run_id, "votes": split_label(votes), "majority_verdict": mv,
                         "holdout_verdict": last.verdict, "final_leaning": last.leaning,
                         "final_confidence": last.confidence, "persuadability": j.persuadability,
                         "final_reason": _trim(last.reason, REASON_CHARS), "refs": refs})
    n = len(rows)
    profile = {}
    for c in SEGMENT_COLUMNS:
        if not profile_hold[c]:
            continue
        total_c = sum(profile_all[c].values())
        profile[c] = {v: {"holdouts": k, "share_of_holdouts": _r(k / n, 3),
                          "share_of_all_jurors_in_hung_juries": _r(profile_all[c][v] / total_c, 3) if total_c else None}
                      for v, k in profile_hold[c].most_common()}
    return {
        "definition": "jurors in hung juries whose final verdict differs from the jury's majority_verdict "
                      "(juries tied between two verdicts are skipped)",
        "holdouts": n, "jurors_in_hung_juries": jurors_in_hung, "split_juries_skipped": splits,
        "by_verdict": dict(Counter(x["holdout_verdict"] for x in rows)),
        "by_majority_vs_holdout": dict(Counter(f"{x['majority_verdict']}->{x['holdout_verdict']}" for x in rows)),
        "top_refs": [{"id": ref, "label": labels.get(ref), "holdouts": k} for ref, k in ref_counts.most_common(TOP_REFS)],
        "attitude_profile": profile,
        "jurors": rows,
    }


def _juror_rows(runs: list[RunRecord], segments: dict[str, dict[str, str]]) -> list[dict[str, Any]]:
    rows = []
    for r in runs:
        for j in seated(r):
            ms = j.measurements
            gut = next((m for m in ms if m.phase == "gut"), ms[0])
            rows.append({"run_id": r.run_id, "resident_id": j.resident_id, "gut": gut.leaning,
                         "final": ms[-1].leaning, "final_verdict": ms[-1].verdict,
                         "seg": segments.get(j.resident_id, {})})
    return rows


def segment_leanings(runs: list[RunRecord], segments: dict[str, dict[str, str]], boot: JuryBootstrap) -> dict[str, Any]:
    """Who starts and ends where: gut and final leaning by attitude group, vs the rest of the jurors."""
    rows = _juror_rows(runs, segments)
    out = []
    tests = 0
    for c in SEGMENT_COLUMNS:
        values = [x["seg"].get(c) for x in rows]
        for level in _levels(values):
            keep = [i for i, v in enumerate(values) if v]
            g = [values[i] == level for i in keep]
            n_in, n_out = sum(g), len(g) - sum(g)
            if n_in < MIN_GROUP or n_out < MIN_GROUP:
                continue
            run_ids = [rows[i]["run_id"] for i in keep]
            item: dict[str, Any] = {"column": c, "level": level, "n": n_in, "n_rest": n_out}
            for stage in ("gut", "final"):
                vals = [rows[i][stage] for i in keep]
                tests += 1
                d = boot.diff_ci(run_ids, vals, g)
                item[f"{stage}_mean"] = _r(np.mean([v for v, gi in zip(vals, g) if gi]))
                item[f"{stage}_vs_rest"] = d["diff"]
                item[f"{stage}_vs_rest_ci"] = d["ci"]
                item[f"{stage}_clear"] = excludes_zero(d["ci"])
            item["final_verdict_mix"] = _shares([rows[i]["final_verdict"] for i, gi in zip(keep, g) if gi], VERDICTS)
            out.append(item)
    clear = [x for x in out if x["gut_clear"] or x["final_clear"]]
    clear.sort(key=lambda x: -max(abs(x["gut_vs_rest"] or 0), abs(x["final_vs_rest"] or 0)))
    return {
        "definition": f"mean leaning of jurors in a group minus the other jurors (+ = more toward guilty); "
                      f"groups need >= {MIN_GROUP} jurors on each side; attitude/life-circumstance columns only",
        "columns": list(SEGMENT_COLUMNS), "tests": tests,
        "expected_false_positives_at_95": _r(0.05 * tests, 1),
        "clear": clear, "all": out,
    }


def argument_segments(runs: list[RunRecord], segments: dict[str, dict[str, str]], labels: Labels,
                      boot: JuryBootstrap) -> dict[str, Any]:
    """Argument delta in a group minus the rest, per argument x attitude group. Only clear ones kept."""
    rows = _argument_rows(runs)
    by_arg: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_arg[row["arg"]].append(row)
    found, tests = [], 0
    for arg, arows in sorted(by_arg.items()):
        sign = SIDE_SIGN.get(labels.sides.get(arg, ""), 0)
        for c in SEGMENT_COLUMNS:
            values = [segments.get(x["resident_id"], {}).get(c) for x in arows]
            keep = [i for i, v in enumerate(values) if v]
            for level in _levels(values):
                g = [values[i] == level for i in keep]
                n_in, n_out = sum(g), len(g) - sum(g)
                if n_in < MIN_GROUP or n_out < MIN_GROUP:
                    continue
                tests += 1
                vals = [arows[i]["delta"] for i in keep]
                d = boot.diff_ci([arows[i]["run_id"] for i in keep], vals, g)
                if not excludes_zero(d["ci"]):
                    continue
                found.append({
                    "argument": arg, "side": labels.sides.get(arg), "title": labels.get(arg),
                    "column": c, "level": level, "n": n_in, "n_rest": n_out,
                    "mean_delta_in_group": _r(np.mean([v for v, gi in zip(vals, g) if gi])),
                    "mean_delta_rest": _r(np.mean([v for v, gi in zip(vals, g) if not gi])),
                    "diff": d["diff"], "ci": d["ci"],
                    "works_better_for_own_side_in_group": (d["diff"] or 0) * sign > 0 if sign else None,
                })
    found.sort(key=lambda x: (-abs(x["diff"] or 0), x["argument"], x["column"], x["level"]))
    return {
        "definition": f"mean argument delta for jurors in a group minus the other jurors who heard it "
                      f"(+ = group moved more toward guilty); groups need >= {MIN_GROUP} jurors on each side; "
                      f"only contrasts whose 95% interval excludes 0 are listed",
        "tests": tests, "clear": len(found),
        "expected_false_positives_at_95": _r(0.05 * tests, 1),
        "contrasts": found[:MAX_SEGMENT_CONTRASTS],
    }


def compare(base: list[RunRecord], other: list[RunRecord], label: str, path: Path | None,
            sha: str | None, seed: int = SEED, resamples: int = RESAMPLES) -> dict[str, Any]:
    """Verdict stats for an experiment file and its difference from the baseline."""
    rng = np.random.default_rng(seed + 1)

    def boot_share(runs: list[RunRecord], pred) -> np.ndarray:
        x = np.array([1.0 if pred(r) else 0.0 for r in runs])
        picks = rng.integers(0, len(runs), (resamples, len(runs)))
        return x[picks].mean(axis=1)

    def boot_juror(runs: list[RunRecord], f) -> tuple[float, np.ndarray]:
        sums = np.array([sum(f(j) for j in seated(r)) for r in runs], dtype=float)
        counts = np.array([len(seated(r)) for r in runs], dtype=float)
        picks = rng.integers(0, len(runs), (resamples, len(runs)))
        return sums.sum() / counts.sum(), sums[picks].sum(axis=1) / counts[picks].sum(axis=1)

    def diff(a: np.ndarray, b: np.ndarray, point: float) -> dict[str, Any]:
        lo, hi = np.percentile(a - b, [2.5, 97.5])
        ci = [_r(lo, 3), _r(hi, 3)]
        return {"diff": _r(point, 3), "ci": ci, "clear": excludes_zero(ci)}

    out_stats = verdict_stats(other, JuryBootstrap([r.run_id for r in other]))
    base_stats = verdict_stats(base, JuryBootstrap([r.run_id for r in base]))
    diffs: dict[str, Any] = {}
    if base and other:
        for v in (*VERDICTS, "hung"):
            pa = sum(r.final_verdict == v for r in other) / len(other)
            pb = sum(r.final_verdict == v for r in base) / len(base)
            diffs[f"jury_share_{v}"] = diff(boot_share(other, lambda r, v=v: r.final_verdict == v),
                                            boot_share(base, lambda r, v=v: r.final_verdict == v), pa - pb)
        for v in VERDICTS:
            pa, ba = boot_juror(other, lambda j, v=v: j.measurements[-1].verdict == v)
            pb, bb = boot_juror(base, lambda j, v=v: j.measurements[-1].verdict == v)
            diffs[f"juror_vote_share_{v}"] = diff(ba, bb, pa - pb)
        pa, ba = boot_juror(other, lambda j: j.measurements[-1].leaning)
        pb, bb = boot_juror(base, lambda j: j.measurements[-1].leaning)
        d = diff(ba, bb, pa - pb)
        diffs["mean_final_leaning"] = {**d, "diff": _r(pa - pb), "ci": [_r(x) for x in d["ci"]]}
    return {
        "label": label, "runs_file": str(path) if path else None, "runs_sha256": sha,
        "juries": len(other), "baseline_juries": len(base),
        "arguments_removed": sorted({a for r in other for a in r.arguments_removed}),
        "wildcards": sorted({w for r in other for w in r.wildcards}),
        "verdicts": out_stats,
        "difference_vs_baseline": diffs,
        "note": "difference = experiment minus baseline; intervals resample juries in each file independently. "
                "Compare only runs with the same seeds and settings.",
    }


# --------------------------------------------------------------------------- all facts


def graph_outputs_status(sha: str | None, outputs_dir: Path) -> dict[str, Any]:
    """Whether the teammate's graph/ outputs were built from this same runs file (for cross-checks)."""
    path = outputs_dir / "verdicts.json"
    try:
        import json
        built_from = json.loads(path.read_text(encoding="utf-8"))["runs"]["sha256"]
    except (OSError, KeyError, ValueError):
        return {"available": False}
    return {"available": True, "sha256_match": built_from == sha,
            "note": "facts here are computed directly from runs.jsonl; graph outputs are only a cross-check"
            + ("" if built_from == sha else "; they are stale: run `uv run python -m graph.run_all`")}


def compute_facts(
    runs: list[RunRecord],
    case: Case,
    segments: dict[str, dict[str, str]],
    *,
    runs_path: Path | None = None,
    sha: str | None = None,
    compare_runs: list[RunRecord] | None = None,
    compare_label: str = "experiment",
    compare_path: Path | None = None,
    compare_sha: str | None = None,
    graph_outputs: Path | None = None,
) -> dict[str, Any]:
    if not runs:
        raise ValueError("no runs to analyse")
    labels = Labels.from_case(case)
    boot = JuryBootstrap([r.run_id for r in runs])
    facts: dict[str, Any] = {
        "meta": {
            **meta(runs, runs_path, sha),
            "case": {"case_id": case.case_id, "title": case.title, "disclaimer": case.disclaimer},
            "method": {
                "intervals": f"95% bootstrap, {RESAMPLES} resamples of whole juries (seed {SEED}); "
                             "jury-level shares use Wilson intervals",
                "clear": "an interval that excludes 0",
                "noise": "jurors re-score after every argument without seeing their previous score, so single "
                         "shifts and verdict flips include noise; rely on means and intervals",
                "delta": "a juror's leaning after a step minus their previous leaning",
                "segment_columns": list(SEGMENT_COLUMNS),
                "never_used": "race, ethnicity, Hispanic origin, ancestry, birthplace, citizenship, home "
                              "language, English ability, sex, religion, disability (Batson; J.E.B.)",
            },
        },
        "verdicts": verdict_stats(runs, boot),
        "judge_instruction": judge_instruction_stats(runs),
        "trial_effect": trial_effect(runs, boot),
        "arguments": argument_effects(runs, labels, boot),
        "argument_segments": argument_segments(runs, segments, labels, boot),
        "juror_segments": segment_leanings(runs, segments, boot),
        "open_questions": open_questions(runs, labels),
        "evidence_cited_by_movers": mover_refs(runs, labels),
        "persuasive_moments": persuasive_moments(runs),
        "holdouts": holdouts(runs, segments, labels),
    }
    if graph_outputs is not None:
        facts["meta"]["graph_outputs"] = graph_outputs_status(sha, graph_outputs)
    if compare_runs is not None:
        facts["compare"] = compare(runs, compare_runs, compare_label, compare_path, compare_sha)
    return facts
