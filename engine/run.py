"""Batch runner: simulate many juries and append each finished run to runs.jsonl.

Runs `n` juries with seeds `seed .. seed+n-1` and run ids `<prefix>-<seed:04d>`, at most
`--jury-concurrency` juries at once (the LLM backend has its own call limit,
MAX_CONCURRENCY). Each run is checked (`check_run`), flagged (`mark_invalid`) and
appended as one line as soon as it finishes, so a crash loses only the juries still in
flight. A jury that raises is reported and skipped; the batch carries on. The batch
refuses to start if any run id it would write is already in the output file.

Examples (from the repo root, or any directory):

    # free dry run with the fake backend (records carry "mock": true)
    uv run python -m engine.run --n 3 --backend fake --out /tmp/mock_runs.jsonl

    # 20 real juries, seeds 101..120, run ids night-0101 .. night-0120
    uv run python -m engine.run --n 20 --seed 101 --prefix night --backend anthropic

    # "remove one argument" and "what if this came in" tests
    uv run python -m engine.run --n 10 --seed 201 --prefix noP4 --remove P4
    uv run python -m engine.run --n 10 --seed 301 --prefix x6 --wildcard X6

    # shorter deliberation, 4 juries at a time (the judge's instruction moves to round 2
    # if the config's instruction_by_round no longer fits; --no-judge-instruction: none)
    uv run python -m engine.run --n 8 --max-rounds 3 --jury-concurrency 4

    # watch juries as they run (--live=deliberation: only rounds and the stop line;
    # --live-run ID: only one jury; --live-jsonl PATH: also append events as JSON lines)
    uv run python -m engine.run --n 1 --backend fake --out /tmp/mock_runs.jsonl --live

Settings come from `.env` (see `.env.example`); real environment variables win over
`.env`. Paths in environment variables are relative to the repo root; a path given
with `--out` is relative to the current directory.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import os
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from engine.live import LIVE_MODES, LiveView
from engine.results import RunRecord, append_run, check_run, mark_invalid
from pipeline.config import current as current_venue

REPO_ROOT = Path(__file__).resolve().parent.parent

# Without RESULTS_JSONL / CASE_JSON, paths come from the venue config (JURY_CONFIG):
# data/<venue>/results/runs.jsonl and the config's [case] path.
RESULTS_ENV_VAR = "RESULTS_JSONL"
CASE_ENV_VAR = "CASE_JSON"
JURY_CONCURRENCY_ENV_VAR = "JURY_CONCURRENCY"
DEFAULT_JURY_CONCURRENCY = 10

# Rough upper bound per real jury (Haiku 5.5, up to 276 calls with a cached prefix).
EST_COST_PER_JURY_USD = 0.06
ESTIMATE_ABOVE_N = 5

VERDICTS = ("A", "B", "C", "hung")


class RunIdConflict(ValueError):
    """A run id the batch would write is already in the output file."""


def _resolve_repo_path(raw: str | os.PathLike[str]) -> Path:
    """Absolute or existing paths as given; other relative paths from the repo root."""
    path = Path(raw)
    if path.is_absolute() or path.exists():
        return path
    return REPO_ROOT / path


def run_id_for(prefix: str, seed: int) -> str:
    return f"{prefix}-{seed:04d}"


def existing_run_ids(path: str | Path) -> set[str]:
    """Run ids already in a JSONL file (empty if the file doesn't exist).

    Reads only the `run_id` key of each line, so it works on older or partly invalid
    files. Lines that aren't JSON objects are ignored.
    """
    path = Path(path)
    if not path.exists():
        return set()
    ids: set[str] = set()
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict) and isinstance(data.get("run_id"), str):
                ids.add(data["run_id"])
    return ids


# --------------------------------------------------------------------------- summary


@dataclass
class BatchSummary:
    completed: int = 0
    failed: int = 0
    failures: list[tuple[str, str]] = field(default_factory=list)  # (run_id, error)
    verdicts: dict[str, int] = field(default_factory=lambda: {v: 0 for v in VERDICTS})
    stop_reasons: dict[str, int] = field(default_factory=dict)
    judge_enabled: int = 0  # runs with the judge's instruction switched on
    instructed: int = 0  # runs where the judge gave it
    instructed_verdict: int = 0  # ... and the jury then reached a verdict (not hung)
    avg_rounds: float = 0.0
    invalid_measurements: int = 0
    runs_with_problems: int = 0
    total_cost_usd: float = 0.0
    avg_cost_usd: float = 0.0
    total_tokens_in: int = 0
    total_tokens_out: int = 0
    avg_tokens: float = 0.0
    wall_s: float = 0.0
    api_calls: int = 0
    api_avg_s: float = 0.0
    api_p90_s: float = 0.0
    retried_responses: int = 0
    retried_by_status: dict[int, int] = field(default_factory=dict)

    def verdict_pct(self, verdict: str) -> float:
        return 100.0 * self.verdicts.get(verdict, 0) / self.completed if self.completed else 0.0


def summarize(
    records: Sequence[RunRecord],
    failures: Sequence[tuple[str, str]] = (),
    wall_s: float = 0.0,
    problem_counts: Sequence[int] | None = None,
    call_stats: Mapping[str, float] | None = None,
) -> BatchSummary:
    """Batch totals for finished `records` and `(run_id, error)` failures.
    `call_stats` is the backend's `call_stats()` (real backend only)."""
    s = BatchSummary(completed=len(records), failed=len(failures), failures=list(failures), wall_s=wall_s)
    if call_stats:
        s.api_calls = int(call_stats["calls"])
        s.api_avg_s = float(call_stats["avg_s"])
        s.api_p90_s = float(call_stats["p90_s"])
        s.retried_responses = int(call_stats["retried_responses"])
        s.retried_by_status = dict(call_stats.get("retried_by_status") or {})
    for r in records:
        s.verdicts[r.final_verdict] = s.verdicts.get(r.final_verdict, 0) + 1
        s.stop_reasons[r.stop_reason] = s.stop_reasons.get(r.stop_reason, 0) + 1
        s.judge_enabled += r.judge_instruction
        if r.judge_instruction_round is not None:
            s.instructed += 1
            s.instructed_verdict += r.final_verdict != "hung"
        s.invalid_measurements += sum(
            1 for j in r.jurors for m in j.measurements if m.valid is False
        )
        s.total_cost_usd += r.cost_usd
        s.total_tokens_in += r.tokens_in
        s.total_tokens_out += r.tokens_out
    if problem_counts is None:
        problem_counts = [len(check_run(r)) for r in records]
    s.runs_with_problems = sum(1 for c in problem_counts if c)
    if records:
        s.avg_rounds = sum(r.rounds_used for r in records) / len(records)
        s.avg_cost_usd = s.total_cost_usd / len(records)
        s.avg_tokens = (s.total_tokens_in + s.total_tokens_out) / len(records)
    return s


def format_summary(s: BatchSummary) -> str:
    verdicts = "  ".join(f"{v}={s.verdicts.get(v, 0)} ({s.verdict_pct(v):.0f}%)" for v in VERDICTS)
    stops = "  ".join(f"{k}={v}" for k, v in sorted(s.stop_reasons.items())) or "-"
    lines = [
        "=== batch summary ===",
        f"runs:        {s.completed} completed, {s.failed} failed",
        f"verdicts:    {verdicts}",
        f"stop:        {stops}",
        f"rounds:      {s.avg_rounds:.2f} average",
        *(
            [f"judge:       {s.instructed} instructed, {s.instructed_verdict} then reached a verdict"]
            if s.judge_enabled
            else []
        ),
        f"quality:     {s.invalid_measurements} invalid measurements, "
        f"{s.runs_with_problems} runs with check problems",
        f"cost:        ${s.total_cost_usd:.4f} total, ${s.avg_cost_usd:.4f} per run",
        f"tokens:      {s.total_tokens_in:,} in + {s.total_tokens_out:,} out, "
        f"{s.avg_tokens:,.0f} per run",
        f"wall time:   {s.wall_s:.1f}s",
    ]
    if s.api_calls:
        lines.append(
            f"calls:       {s.api_calls:,} API calls, {s.api_avg_s:.1f}s average, {s.api_p90_s:.1f}s p90; "
            f"{s.retried_responses:,} rate-limit/overload/server errors retried"
            + (" (" + ", ".join(f"{c}: {n:,}" for c, n in sorted(s.retried_by_status.items())) + ")"
               if s.retried_by_status else "")
        )
    for run_id, error in s.failures:
        lines.append(f"FAILED       {run_id}: {error}")
    return "\n".join(lines)


def format_progress(done: int, n: int, record: RunRecord, problems: Sequence[str]) -> str:
    line = (
        f"[{done}/{n}] {record.run_id}  verdict={record.final_verdict}  "
        f"rounds={record.rounds_used}/{record.max_rounds}  stop={record.stop_reason}  "
        f"cost=${record.cost_usd:.4f}  tokens={record.tokens_in}+{record.tokens_out}  "
        f"{record.duration_s:.1f}s"
    )
    if problems:
        shown = "; ".join(problems[:2])
        more = f" (+{len(problems) - 2} more)" if len(problems) > 2 else ""
        line += f"  CHECK: {len(problems)} problem(s): {shown}{more}"
    return line


# --------------------------------------------------------------------------- batch


async def run_batch(
    n: int,
    base_seed: int,
    *,
    prefix: str,
    backend,
    case,
    residents,
    settings,
    out_path: str | Path,
    arguments_removed: Sequence[str] = (),
    wildcards: Sequence[str] = (),
    jury_concurrency: int,
    on_event=None,
) -> list[RunRecord]:
    """Run `n` juries (seeds base_seed..base_seed+n-1), appending each as it finishes.

    Returns the finished runs in seed order. Raises RunIdConflict (before running
    anything) if any run id it would write is already in `out_path`. `on_event` is
    passed to every run_jury (live events, see engine/events.py).
    """
    from engine.jury import RunOptions, run_jury

    if n < 1:
        raise ValueError(f"n must be >= 1, got {n}")
    if jury_concurrency < 1:
        raise ValueError(f"jury_concurrency must be >= 1, got {jury_concurrency}")

    out_path = Path(out_path)
    seeds = list(range(base_seed, base_seed + n))
    clashes = sorted(existing_run_ids(out_path) & {run_id_for(prefix, s) for s in seeds})
    if clashes:
        shown = ", ".join(clashes[:5]) + (f" (+{len(clashes) - 5} more)" if len(clashes) > 5 else "")
        raise RunIdConflict(
            f"{len(clashes)} run id(s) already in {out_path}: {shown}. "
            "Pick another --prefix or --seed so run ids stay unique."
        )

    sem = asyncio.Semaphore(jury_concurrency)
    finished: dict[int, RunRecord] = {}
    problem_counts: dict[int, int] = {}
    failures: list[tuple[str, str]] = []
    done = 0
    started = time.perf_counter()
    live = {"on_event": on_event} if on_event is not None else {}

    async def one(seed: int) -> None:
        nonlocal done
        run_id = run_id_for(prefix, seed)
        options = RunOptions(
            run_id=run_id,
            seed=seed,
            arguments_removed=tuple(arguments_removed),
            wildcards=tuple(wildcards),
        )
        try:
            async with sem:
                record = await run_jury(case, residents, backend, settings, options, **live)
            problems = check_run(record)
            mark_invalid(record)
            append_run(out_path, record)
        except Exception as exc:  # one bad jury must not stop the batch
            done += 1
            error = f"{type(exc).__name__}: {exc}"
            failures.append((run_id, error))
            print(f"[{done}/{n}] {run_id}  FAILED  {error}", flush=True)
            return
        done += 1
        finished[seed] = record
        problem_counts[seed] = len(problems)
        print(format_progress(done, n, record, problems), flush=True)

    await asyncio.gather(*(one(s) for s in seeds))

    records = [finished[s] for s in seeds if s in finished]
    summary = summarize(
        records,
        failures=sorted(failures),
        wall_s=time.perf_counter() - started,
        problem_counts=[problem_counts[s] for s in seeds if s in finished],
        call_stats=backend.call_stats() if hasattr(backend, "call_stats") else None,
    )
    print(format_summary(summary), flush=True)
    return records


# --------------------------------------------------------------------------- CLI


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m engine.run",
        description="Simulate a batch of juries and append each finished run to runs.jsonl.",
    )
    p.add_argument("--n", type=int, default=1, help="number of juries (default 1)")
    p.add_argument("--seed", type=int, default=1, help="first seed; juries use seed..seed+n-1 (default 1)")
    p.add_argument("--prefix", default="run", help="run id prefix: <prefix>-<seed:04d> (default 'run')")
    p.add_argument("--backend", choices=("fake", "anthropic"), help="LLM backend (overrides env LLM_BACKEND)")
    p.add_argument("--remove", nargs="+", default=[], metavar="ARG", help="arguments to leave out, e.g. P4 D2")
    p.add_argument("--wildcard", nargs="+", default=[], metavar="X", help="wildcard facts to admit, e.g. X6")
    p.add_argument(
        "--out",
        help=f"results file (default env {RESULTS_ENV_VAR} or data/<venue>/results/runs.jsonl)",
    )
    p.add_argument(
        "--jury-concurrency",
        type=int,
        help=f"max juries at once (default env {JURY_CONCURRENCY_ENV_VAR} or {DEFAULT_JURY_CONCURRENCY})",
    )
    p.add_argument("--max-rounds", type=int, help="override deliberation max_rounds from the config")
    p.add_argument(
        "--judge-instruction",
        action=argparse.BooleanOptionalAction,
        help="override the config's judge_instruction: a deadlocked jury gets the judge's "
        "verdict-urging instruction once before it is stopped",
    )
    p.add_argument(
        "--live",
        nargs="?",
        const="all",
        choices=LIVE_MODES,
        help="print what each juror says and decides as it happens: 'all' (default) or "
        "'deliberation' (rounds and the stop line only)",
    )
    p.add_argument("--live-run", metavar="RUN_ID", help="with --live / --live-jsonl: only this run id's events")
    p.add_argument(
        "--live-jsonl",
        metavar="PATH",
        help="also append each live event as one JSON line to PATH (unstable format, "
        "not runs.jsonl and not part of RESULTS_SCHEMA)",
    )
    return p


def main(argv: Sequence[str] | None = None) -> list[RunRecord]:
    from dotenv import load_dotenv

    from engine.case import load_case
    from engine.llm import make_backend
    from engine.persona import RESIDENTS_ENV_VAR, load_residents
    from engine.settings import load_settings

    parser = build_parser()
    args = parser.parse_args(argv)
    load_dotenv(REPO_ROOT / ".env", override=False)

    if args.n < 1:
        parser.error("--n must be >= 1")
    if args.backend:
        os.environ["LLM_BACKEND"] = args.backend
    if args.live_run and not (args.live or args.live_jsonl):
        parser.error("--live-run needs --live or --live-jsonl")

    if args.out:
        out_path = Path(args.out)
    else:
        out_path = _resolve_repo_path(
            os.environ.get(RESULTS_ENV_VAR, "").strip() or current_venue().results_dir / "runs.jsonl"
        )
    if args.live_jsonl and Path(args.live_jsonl).resolve() == out_path.resolve():
        parser.error("--live-jsonl must be a different file from the results file")

    if args.jury_concurrency is not None:
        jury_concurrency = args.jury_concurrency
    else:
        raw = os.environ.get(JURY_CONCURRENCY_ENV_VAR, "").strip()
        try:
            jury_concurrency = int(raw) if raw else DEFAULT_JURY_CONCURRENCY
        except ValueError:
            parser.error(f"{JURY_CONCURRENCY_ENV_VAR} must be an integer, got {raw!r}")
    if jury_concurrency < 1:
        parser.error("--jury-concurrency must be >= 1")

    settings = load_settings()
    if args.judge_instruction is not None or args.max_rounds is not None:
        changes: dict[str, object] = {}
        if args.judge_instruction is not None:
            changes["judge_instruction"] = args.judge_instruction
        if args.max_rounds is not None:
            changes["max_rounds"] = args.max_rounds
            # A shorter --max-rounds moves the instruction to the last round that leaves one
            # more to deliberate (none at all with --max-rounds 1).
            enabled = changes.get("judge_instruction", settings.judge_instruction)
            if enabled and settings.instruction_by_round >= args.max_rounds:
                if args.max_rounds > 1:
                    changes["instruction_by_round"] = args.max_rounds - 1
                else:
                    changes["judge_instruction"] = False
        try:
            settings = dataclasses.replace(settings, **changes)
        except ValueError as exc:
            parser.error(f"--max-rounds: {exc}")

    case = load_case(_resolve_repo_path(os.environ.get(CASE_ENV_VAR, "").strip() or current_venue().case_json))
    argument_ids = {a.id for a in case.arguments}
    wildcard_ids = {w.id for w in case.wildcards}
    unknown = sorted(set(args.remove) - argument_ids)
    if unknown:
        parser.error(f"--remove: unknown argument id(s) {unknown}; known: {sorted(argument_ids)}")
    unknown = sorted(set(args.wildcard) - wildcard_ids)
    if unknown:
        parser.error(f"--wildcard: unknown wildcard id(s) {unknown}; known: {sorted(wildcard_ids)}")

    try:
        backend = make_backend()
    except ValueError as exc:
        parser.error(str(exc))
    residents = load_residents()
    venue = current_venue()
    stray = sorted({r.area_id for r in residents} - {venue.town_area_id, venue.rural_area_id})
    if stray:  # e.g. RESIDENTS_CSV still points at another venue's pool
        parser.error(
            f"residents' area ids {stray} are not {venue.name}'s ({venue.town_area_id}, {venue.rural_area_id}); "
            f"check {RESIDENTS_ENV_VAR} and JURY_CONFIG"
        )

    last = args.seed + args.n - 1
    print(
        f"{args.n} jur{'y' if args.n == 1 else 'ies'}: run ids {run_id_for(args.prefix, args.seed)}"
        f"..{run_id_for(args.prefix, last)}, backend={backend.name} model={backend.model}, "
        f"max_rounds={settings.max_rounds}, "
        + (
            f"judge's instruction on stalemate or after round {settings.instruction_by_round}, "
            if settings.judge_instruction
            else "no judge's instruction, "
        )
        + f"{jury_concurrency} at once"
        + (f", removed={args.remove}" if args.remove else "")
        + (f", wildcards={args.wildcard}" if args.wildcard else ""),
        flush=True,
    )
    print(f"writing to {out_path}", flush=True)
    if backend.name == "fake":
        print("note: fake backend, so these runs are marked \"mock\": true (filter them out of real results)",
              flush=True)
    elif args.n > ESTIMATE_ABOVE_N:
        print(
            f"cost estimate: up to ~${args.n * EST_COST_PER_JURY_USD:.2f} "
            f"({args.n} juries x ~${EST_COST_PER_JURY_USD:.2f}, a rough upper bound, not a quote)",
            flush=True,
        )

    live = (
        LiveView(args.live, run_id=args.live_run, jsonl_path=args.live_jsonl)
        if args.live or args.live_jsonl
        else None
    )
    try:
        return asyncio.run(
            run_batch(
                args.n,
                args.seed,
                prefix=args.prefix,
                backend=backend,
                case=case,
                residents=residents,
                settings=settings,
                out_path=out_path,
                arguments_removed=tuple(args.remove),
                wildcards=tuple(args.wildcard),
                jury_concurrency=jury_concurrency,
                on_event=live,
            )
        )
    except RunIdConflict as exc:
        raise SystemExit(f"error: {exc}") from None
    finally:
        if live is not None:
            live.close()


if __name__ == "__main__":
    main()
