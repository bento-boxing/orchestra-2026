"""Write the web app's Jury and Deliberation data from one REAL simulated jury.

    uv run python -m analysis.web_story --runs data/storm_lake/results/runs.jsonl [--run-id ID]

Replaces the hand-written samples with engine output:

    web/public/data/jury.json           the featured jury's 12 jurors (names, bios and so on built
                                        exactly as pipeline/demo_export.py builds them, gut_leaning =
                                        the juror's real gut measurement) and per_jury stats over
                                        every jury in the runs file. Pool fields (venue, seed,
                                        pool_size, pool_share...) are kept from the existing file.
    web/public/data/runs/featured.json  that jury's run in the web `Run` format (web/src/data.ts),
                                        source "engine": gut, trial, arguments, every deliberation
                                        turn, each round's re-vote, the judge's instruction, verdict.

Featured jury, unless --run-id: among runs with no invalid measurement (if there are any),
1. a jury that got the judge's instruction and then reached a verdict, else
2. a jury that reached a verdict, else
3. a hung jury;
within the tier, the one with the most verdict changes during deliberation (ties: file order).
"""

from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from analysis.facts import residents_path
from engine.results import JurorRecord, RunRecord, read_runs
from pipeline.demo_export import bio, pick_name, plain_occupation

ROOT = Path(__file__).resolve().parents[1]
WEB_DATA = ROOT / "web" / "public" / "data"
DEFAULT_RUNS = "data/storm_lake/results/runs.jsonl"
DEFAULT_CASE = "data/storm_lake/case/night_knock.json"
FEATURED_NAME = "featured.json"

VERDICT_CODES = ("A", "B", "C")
VERDICT_LABEL = {"A": "Murder 2nd degree", "B": "Involuntary manslaughter", "C": "Not guilty", "hung": "Hung jury"}
VERDICT_SHORT = {"A": "murder", "B": "manslaughter", "C": "not guilty"}
STOP_TEXT = {
    "unanimous": "every juror agreed",
    "stalemate": "nobody had changed their vote for {n} rounds",
    "max_rounds": "the jury ran out of rounds",
}
BOOL_COLS = ("lives_alone", "works_in_meatpacking", "children_in_household", "born_in_state",
             "born_in_us", "lot_10_acres_plus", "veteran", "homeowner")


def _resolve(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() or p.exists() else ROOT / p


# ---------------------------------------------------------------------------
# Residents (same preparation as pipeline/demo_export.py main())
# ---------------------------------------------------------------------------


def load_resident_frame(path: str | Path | None = None) -> pd.DataFrame:
    """residents.csv indexed by resident_id, with the columns demo_export's helpers expect."""
    df = pd.read_csv(path or residents_path(), dtype={"resident_id": str})
    for col in BOOL_COLS:
        df[col] = df[col].astype(str).eq("True")
    df["occupation_plain"] = df.apply(plain_occupation, axis=1)
    return df.set_index("resident_id", drop=False)


def features(df: pd.DataFrame) -> pd.DataFrame:
    """The per-jury count features of demo_export (0/1 per resident)."""
    return pd.DataFrame({
        "hispanic": df.ethnicity.eq("hispanic"),
        "rural": df.community.eq("rural"),
        "female": df.sex.eq("female"),
        "republican": df.party.eq("republican"),
        "age65": df.age.ge(65),
        "gun": df.gun_in_home.eq("yes"),
        "college": df.educ.isin(["bachelor", "graduate"]),
        "meatpacking": df.works_in_meatpacking,
    }, index=df.index).astype(int)


# ---------------------------------------------------------------------------
# Picking the featured jury
# ---------------------------------------------------------------------------


def seated(run: RunRecord) -> list[JurorRecord]:
    """Seated jurors in seat order."""
    return sorted((j for j in run.jurors if j.excluded_reason is None and j.measurements), key=lambda j: j.seat)


def verdict_changes(run: RunRecord) -> int:
    """How many times a juror's verdict changed during deliberation (from their pre-deliberation verdict on)."""
    n = 0
    for j in seated(run):
        pre = [m for m in j.measurements if m.phase != "deliberation"]
        seq = ([pre[-1].verdict] if pre else []) + [m.verdict for m in j.measurements if m.phase == "deliberation"]
        n += sum(a != b for a, b in zip(seq, seq[1:]))
    return n


def has_invalid(run: RunRecord) -> bool:
    return any(m.valid is False for j in run.jurors for m in j.measurements)


def pick_featured(runs: list[RunRecord], run_id: str | None = None) -> tuple[int, str]:
    """(index into runs, why it was picked)."""
    if not runs:
        raise ValueError("no runs to pick from")
    if run_id is not None:
        for i, r in enumerate(runs):
            if r.run_id == run_id:
                return i, f"{run_id} picked with --run-id"
        raise ValueError(f"run {run_id!r} not in the runs file")

    clean = [i for i, r in enumerate(runs) if not has_invalid(r)]
    pool = clean or list(range(len(runs)))
    tiers = [
        ("got the judge's instruction and then reached a verdict",
         lambda r: r.judge_instruction_round is not None and r.final_verdict != "hung"),
        ("reached a verdict", lambda r: r.final_verdict != "hung"),
        ("hung", lambda r: r.final_verdict == "hung"),
    ]
    for why, ok in tiers:
        cands = [i for i in pool if ok(runs[i])]
        if cands:
            best = max(cands, key=lambda i: (verdict_changes(runs[i]), -i))
            r = runs[best]
            note = "" if clean else " (every run has an invalid measurement)"
            return best, (f"{r.run_id}: {why}; most verdict changes in deliberation among {len(cands)} such "
                          f"jur{'y' if len(cands) == 1 else 'ies'} ({verdict_changes(r)}), "
                          f"{r.rounds_used} rounds, final {r.final_verdict}{note}")
    raise AssertionError("unreachable: the hung tier takes every non-verdict run")


# ---------------------------------------------------------------------------
# jury.json
# ---------------------------------------------------------------------------


def build_jurors(run: RunRecord, df: pd.DataFrame, name_seed: int) -> list[dict[str, Any]]:
    """The run's seated jurors in seat order, built as pipeline/demo_export.py builds them."""
    name_rng = np.random.default_rng(name_seed)
    used: set[str] = set()
    jurors = []
    for k, j in enumerate(seated(run)):
        if j.resident_id not in df.index:
            raise KeyError(f"{run.run_id}: resident {j.resident_id} not in residents.csv")
        row = df.loc[j.resident_id].copy()
        gut = next((m for m in j.measurements if m.phase == "gut"), j.measurements[0])
        jurors.append({
            "seat": k + 1,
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
            "gut_leaning": _clip(gut.leaning),
            "bio": bio(row),
        })
    return jurors


def per_jury_stats(runs: list[RunRecord], df: pd.DataFrame, jury_size: int) -> dict[str, Any]:
    """Count of each feature per simulated jury: mean, % of juries with none, histogram 0..jury_size."""
    feats = features(df)
    counts = {c: np.array([int(feats.loc[[j.resident_id for j in seated(r)], c].sum()) for r in runs])
              for c in feats.columns}

    def hist(values: np.ndarray) -> list[dict[str, int]]:
        vc = pd.Series(values).value_counts().reindex(range(jury_size + 1), fill_value=0)
        return [{"n": int(n), "juries": int(c)} for n, c in vc.items()]

    return {
        c: {
            "mean": round(float(v.mean()), 2),
            "pct_zero": round(float((v == 0).mean() * 100), 1),
            "hist": hist(v),
        }
        for c, v in counts.items()
    }


def build_jury_json(existing: dict[str, Any], runs: list[RunRecord], idx: int, df: pd.DataFrame) -> dict[str, Any]:
    """Existing pool fields kept; jurors, per_jury, juries_drawn, typical_jury_index and note replaced."""
    run = runs[idx]
    out = dict(existing)
    jury_size = int(existing.get("jury_size") or run.jury_size)
    name_seed = int(existing.get("seed", run.seed)) + 1  # demo_export names with population seed + 1
    out["jury_size"] = jury_size
    out["juries_drawn"] = len(runs)
    out["per_jury"] = per_jury_stats(runs, df, jury_size)
    out["typical_jury_index"] = idx
    out["featured_run_id"] = run.run_id
    out["jurors"] = build_jurors(run, df, name_seed)
    out["note"] = (f"Simulated juries: jurors are run {run.run_id}, one of {len(runs)} juries the engine "
                   "deliberated; per_jury counts those juries. gut_leaning is the juror's own first reading "
                   "of the case packet. Names and bios are generated placeholders; pool_size and pool_share "
                   "describe the whole jury pool.")
    return out


# ---------------------------------------------------------------------------
# runs/featured.json
# ---------------------------------------------------------------------------


def _clip(x: int) -> int:
    return max(-100, min(100, int(x)))


def split_text(verdicts: list[str]) -> str:
    c = Counter(v for v in verdicts if v in VERDICT_CODES)
    order = sorted(c, key=lambda v: (-c[v], VERDICT_CODES.index(v)))
    return ", ".join(f"{c[v]} {VERDICT_SHORT[v]}" for v in order)


def _first(names: list[str]) -> list[str]:
    return [n.split(" ")[0] for n in names]


def build_run(run: RunRecord, case: dict[str, Any], names: list[str]) -> dict[str, Any]:
    """The run as the web `Run`: every event carries all 12 leanings after it, shifts vs the previous event."""
    jurors = seated(run)
    seat_of = {j.resident_id: k + 1 for k, j in enumerate(jurors)}
    n = len(jurors)
    args = {a["id"]: a for a in case.get("arguments", [])}
    events: list[dict[str, Any]] = []
    cur = [0] * n
    verdict = [""] * n

    def emit(kind: str, **fields: Any) -> None:
        ev: dict[str, Any] = {"i": len(events), "kind": kind}
        ev.update({k: v for k, v in fields.items() if v is not None})
        ev["leanings"] = list(cur)
        if events:
            prev = events[-1]["leanings"]
            ev["shifts"] = [{"seat": s + 1, "delta": cur[s] - prev[s]} for s in range(n) if cur[s] != prev[s]]
        events.append(ev)

    def apply(k: int, m: Any) -> None:
        cur[k] = _clip(m.leaning)
        verdict[k] = m.verdict

    def votes() -> dict[str, str]:
        return {str(k + 1): v for k, v in enumerate(verdict) if v in VERDICT_CODES}

    def phase_ms(phase: str, trigger: str | None = None) -> None:
        for k, j in enumerate(jurors):
            for m in j.measurements:
                if m.phase == phase and (trigger is None or m.trigger == trigger):
                    apply(k, m)
                    break

    phase_ms("gut")
    emit("phase", label="Gut reaction", text="Each juror reads the neutral case packet.")
    phase_ms("evidence")
    emit("phase", label="The trial", text="The jury hears the evidence, the witnesses and the law.")
    for a in run.argument_order:
        phase_ms("argument", a)
        info = args.get(a, {})
        side = info.get("side") or ("prosecution" if a.startswith("P") else "defense")
        emit("argument", argument=a, side=side, title=info.get("title", a), cites=list(info.get("relies_on", [])))

    turns_by_round: dict[int, list[Any]] = {}
    for t in run.turns:
        turns_by_round.setdefault(t.round, []).append(t)
    for r in range(1, run.rounds_used + 1):
        turns = turns_by_round.get(r, [])
        speakers = [seat_of[t.speaker_id] for t in turns if t.speaker_id in seat_of]
        emit("phase", label=f"Round {r}",
             text=f"Speaking: {', '.join(_first([names[s - 1] for s in speakers]))}." if speakers else None)
        for t in turns:
            k = seat_of[t.speaker_id] - 1
            m = next((m for m in jurors[k].measurements if m.phase == "deliberation" and m.trigger == t.turn_id), None)
            if m is not None:
                apply(k, m)
            emit("turn", seat=k + 1, speaker=names[k], text=t.text, cites=list(t.refs))
        spoke = {t.speaker_id for t in turns}
        for k, j in enumerate(jurors):
            if j.resident_id in spoke:
                continue
            for m in j.measurements:
                if m.phase == "deliberation" and m.round == r:
                    apply(k, m)
        emit("phase", label=f"Round {r}: where everyone stands", text=f"{split_text(verdict)}.", votes=votes())
        if run.judge_instruction_round == r:
            emit("phase", label="The judge's instruction",
                 text="No verdict yet. The judge asks the jurors to keep talking and try to agree, "
                      "without giving up an honest conviction.")

    split = split_text(verdict)
    why = STOP_TEXT.get(run.stop_reason, run.stop_reason).format(n=run.stalemate_rounds)
    label = VERDICT_LABEL["hung"] if run.final_verdict == "hung" else f"Verdict: {VERDICT_LABEL[run.final_verdict].lower()}"
    emit("phase", label=label,
         text=f"After {run.rounds_used} round{'s' if run.rounds_used != 1 else ''}, {why}: {split}.", votes=votes())
    return {
        "run_id": run.run_id,
        "source": "engine",
        "case_id": run.case_id,
        "argument_order": list(run.argument_order),
        "outcome": {"verdict": VERDICT_LABEL[run.final_verdict], "split": split},
        "events": events,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--runs", default=os.environ.get("RESULTS_JSONL") or DEFAULT_RUNS, help="runs.jsonl to read")
    p.add_argument("--run-id", help="feature this run instead of picking one")
    p.add_argument("--out-dir", default=str(WEB_DATA), help="web data folder (default web/public/data)")
    a = p.parse_args(argv)

    runs = read_runs(_resolve(a.runs))
    out_dir = Path(a.out_dir)
    case = json.loads(_resolve(os.environ.get("CASE_JSON") or DEFAULT_CASE).read_text(encoding="utf-8"))
    df = load_resident_frame()
    idx, why = pick_featured(runs, a.run_id)
    print(f"featured jury: {why}")

    jury_path = out_dir / "jury.json"
    existing = json.loads(jury_path.read_text(encoding="utf-8")) if jury_path.exists() else {}
    jury = build_jury_json(existing, runs, idx, df)
    web_run = build_run(runs[idx], case, [j["name"] for j in jury["jurors"]])

    (out_dir / "runs").mkdir(parents=True, exist_ok=True)
    jury_path.write_text(json.dumps(jury, indent=1, ensure_ascii=False), encoding="utf-8")
    (out_dir / "runs" / FEATURED_NAME).write_text(json.dumps(web_run, indent=1, ensure_ascii=False), encoding="utf-8")
    kinds = Counter(e["kind"] for e in web_run["events"])
    print(f"wrote {jury_path} ({len(runs)} juries) and runs/{FEATURED_NAME}: {len(web_run['events'])} events "
          f"({', '.join(f'{v} {k}' for k, v in kinds.items())}); outcome {web_run['outcome']}")
    for j in jury["jurors"]:
        print(f"  {j['seat']:>2} {j['name']:<24} {j['age']:>2} {j['community']:<5} {j['ethnicity']:<9} "
              f"{j['party']:<11} gut={j['gut_leaning']:>4}  {j['bio']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
