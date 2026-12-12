"""Trial playbook: what should each side say to win, according to the simulated juries?

    uv run python -m analysis.playbook --dry-run          # facts only, no API call
    uv run python -m analysis.playbook                    # facts + one Claude Opus 5.5 call
    uv run python -m analysis.playbook --compare data/storm_lake/results/noD2.jsonl --compare-label "Without D2"

Step 1 (code, `analysis.facts`): statistics from runs.jsonl -> playbook_facts.json.
Step 2 (one Messages API call): the facts + a compact case summary -> a structured playbook
(JSON schema from `Playbook`, via `output_config.format`) -> playbook.json, and playbook.md
rendered here in code so the layout is fixed.

Paths default to the venue config (JURY_CONFIG, default config/storm_lake.toml): runs from
$RESULTS_JSONL or data/<venue>/results/runs.jsonl, the case from $CASE_JSON or the config's
[case] path, graph outputs from data/<venue>/graph/outputs/. Outputs go to
data/<venue>/results/playbook/ by default (`--out-dir`). Credentials come from
the SDK's normal resolution (`ant auth login`, or ANTHROPIC_API_KEY in the environment / .env).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Literal, Sequence

import anthropic
from pydantic import BaseModel, Field

from analysis.facts import compute_facts, load_segments, sha256_file
from engine.case import Case, load_case
from engine.persona import REPO_ROOT
from engine.results import read_runs
from pipeline.config import current as current_venue

DEFAULT_MODEL = "claude-opus-5-5"
EFFORT = "high"
# Adaptive thinking counts against max_tokens; streaming keeps a large cap safe from timeouts.
MAX_TOKENS = 32000
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# USD per million tokens (input, output). Check https://platform.claude.com/docs/en/about-claude/pricing
PRICES_PER_MTOK = {"claude-opus-5-5": (4.00, 20.00)}

FACTS_FILE = "playbook_facts.json"
PLAYBOOK_JSON = "playbook.json"
PLAYBOOK_MD = "playbook.md"


# --------------------------------------------------------------------------- output schema


class Point(BaseModel):
    point: str = Field(description="The recommendation or observation, concrete and actionable.")
    evidence: str = Field(description="The numbers from the facts that support it, each with its facts path, "
                                      "e.g. 'arguments[P3].mean_delta = -4.1, 95% CI [-6.0, -2.2], n = 240'.")


class ArgumentCall(BaseModel):
    argument_id: str = Field(description="P1-P7 or D1-D8.")
    action: Literal["lead", "keep", "rework", "cut"]
    rationale: str
    evidence: str


class SimulatedQuote(BaseModel):
    run_id: str
    turn_id: str
    quote: str = Field(description="Copied verbatim (may be shortened with …) from persuasive_moments.")
    why_it_worked: str
    evidence: str = Field(description="The listener's delta / verdict change from the facts.")


class SidePlaybook(BaseModel):
    realistic_goal: Point
    arguments: list[ArgumentCall]
    gaps_to_close: list[Point]
    evidence_to_emphasize: list[Point]
    phrasing_that_moved_jurors: list[SimulatedQuote]
    jury_selection: list[Point]
    watch_for_from_other_side: list[Point]


class Playbook(BaseModel):
    headline: str = Field(description="Two or three sentences: what the simulated juries say about this case.")
    prosecution: SidePlaybook
    defense: SidePlaybook
    cross_cutting_risks: list[Point]
    caveats: list[str]


# --------------------------------------------------------------------------- prompt

SYSTEM_PROMPT = """\
You are a trial-preparation analyst. A team simulated many mock juries for a FICTIONAL homicide \
case, using AI jurors built from synthetic residents of the real trial venue. You turn their \
statistics into a practical playbook for BOTH sides: what the prosecution and what the defense \
should say, emphasise, fix and watch for. Be even-handed: each side gets the best honest advice \
the data supports.

How to read the facts:
- leaning runs from -100 (certain not guilty) to +100 (certain guilty of Murder 2); a positive \
delta moves a juror toward guilty, which helps the prosecution; a negative delta helps the defense.
- Verdicts: A = Murder 2, B = involuntary manslaughter, C = not guilty; "hung" = no verdict \
under the decision rule. For hung juries, majority_verdict shows where the room ended up.
- An effect is "clear" only if its 95% interval excludes 0. Treat anything else as unproven and \
say so; never present an unclear effect as a finding. "backfire" means an argument clearly moved \
jurors against its own side.
- Segment contrasts are leads, not findings: many were tested (see tests and \
expected_false_positives_at_95), so some clear-looking ones are chance.
- Persuasive moments and holdout reasons are statements by SIMULATED jurors.

Rules:
- Every claim cites numbers from the facts, in its evidence field, with the facts path. Use only \
numbers that appear in the facts (you may convert a share like 0.425 to 42.5%). Never invent, \
estimate or extrapolate a number. If the facts do not support a point, leave it out.
- Argument actions: "lead" = clear and strongest for its side; "keep" = helps or is needed for \
an element of the offence or defense even if unclear; "rework" = unclear or mixed, needs better \
framing (say how, using the questions jurors asked); "cut" = backfires or clearly does nothing \
useful. Cover every argument of each side once.
- Gaps to close come from open_questions (what jurors still want answered) and holdout reasons.
- Quotes in phrasing_that_moved_jurors must be copied from persuasive_moments (same run_id and \
turn_id), shortened only with "…". Explain why the phrasing worked.
- Jury selection: use only the attitude and life-circumstance groups in juror_segments, \
argument_segments and the holdout attitude_profile. Never mention or infer race, ethnicity, \
national origin, ancestry, citizenship, language, sex or religion (Batson v. Kentucky; J.E.B. v. \
Alabama). Frame it as topics to explore in voir dire, not as people to strike on sight.
- Realistic goal: what these simulated juries suggest is winnable for that side in this venue \
(e.g. a conviction on the lesser offence, or a hung jury), from verdicts and trial_effect.
- Caveats must include: simulated jurors built from synthetic residents; the number of juries and \
jurors; intervals and their width; a fictional case with simplified law; one jury model and \
prompt version; this is a preparation aid, not a prediction or legal advice. Add any warning \
from meta.warnings.
- Keep each text field tight: one to three sentences. Prefer 3-6 items per list."""


def case_summary(case: Case) -> dict[str, Any]:
    """The parts of the case the playbook needs, without the long descriptions."""
    return {
        "title": case.title, "court": case.court, "disclaimer": case.disclaimer,
        "charge": case.charge, "lesser_included": case.lesser_included, "defense": case.defense,
        "decision_rule": case.decision_rule, "jury_size": case.jury_size,
        "verdict_options": [{"code": v.code, "label": v.label, "elements": v.elements} for v in case.verdict_options],
        "legal_rules": case.legal_rules,
        "arguments": [{"id": a.id, "side": a.side, "title": a.title, "text": a.text, "relies_on": a.relies_on}
                      for a in case.arguments],
        "disputed_facts": [{"id": f.id, "point": f.point} for f in case.disputed_facts],
        "evidence": [{"id": e.id, "name": e.name} for e in case.evidence],
        "witnesses": [{"id": w.id, "name": w.name, "side": w.side, "role": w.role} for w in case.witnesses],
        "wildcards": [{"id": x.id, "fact": x.fact, "in_evidence": x.in_evidence} for x in case.wildcards],
    }


def build_user_prompt(facts: dict[str, Any], case: Case) -> str:
    return (
        "<case_summary>\n" + json.dumps(case_summary(case), ensure_ascii=False, indent=1) + "\n</case_summary>\n\n"
        "<facts>\n" + json.dumps(facts, ensure_ascii=False, indent=1) + "\n</facts>\n\n"
        "Write the trial playbook for both sides from these facts, following the rules."
    )


def build_request(facts: dict[str, Any], case: Case, model: str = DEFAULT_MODEL,
                  max_tokens: int = MAX_TOKENS, fallback: bool = True) -> dict[str, Any]:
    """Keyword arguments for `client.beta.messages.stream` (pure, no client needed).

    Adaptive thinking (Opus 5.5 cannot turn thinking off), effort high, structured output from
    `Playbook`'s JSON schema. No temperature/top_p/top_k and no assistant prefill. With
    `fallback`, a refusal is retried server-side on the model's default fallback.
    """
    request: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "system": SYSTEM_PROMPT,
        "messages": [{"role": "user", "content": build_user_prompt(facts, case)}],
        "thinking": {"type": "adaptive"},
        "output_config": {
            "effort": EFFORT,
            "format": {"type": "json_schema", "schema": anthropic.transform_schema(Playbook)},
        },
    }
    if fallback:
        request["betas"] = [FALLBACK_BETA]
        request["fallbacks"] = "default"
    return request


# --------------------------------------------------------------------------- the call


class PlaybookError(RuntimeError):
    pass


def cost_usd(model: str, input_tokens: int, output_tokens: int, cache_read: int = 0, cache_write: int = 0) -> float:
    in_rate, out_rate = PRICES_PER_MTOK.get(model, PRICES_PER_MTOK[DEFAULT_MODEL])
    return (input_tokens * in_rate + output_tokens * out_rate
            + cache_read * in_rate * 0.1 + cache_write * in_rate * 1.25) / 1_000_000


def usage_dict(model: str, message: Any) -> dict[str, Any]:
    u = getattr(message, "usage", None)

    def tok(name: str) -> int:
        return int(getattr(u, name, None) or 0) if u is not None else 0

    usage = {"input_tokens": tok("input_tokens"), "output_tokens": tok("output_tokens"),
             "cache_read_input_tokens": tok("cache_read_input_tokens"),
             "cache_creation_input_tokens": tok("cache_creation_input_tokens")}
    usage["cost_usd"] = round(cost_usd(model, usage["input_tokens"], usage["output_tokens"],
                                       usage["cache_read_input_tokens"], usage["cache_creation_input_tokens"]), 4)
    return usage


def call_claude(request: dict[str, Any], client: Any = None) -> tuple[Playbook, dict[str, Any]]:
    """Stream one request and return the parsed playbook and call info. Raises PlaybookError."""
    if client is None:
        client = anthropic.Anthropic(max_retries=5)
    api = client.beta.messages if "betas" in request else client.messages
    with api.stream(**request) as stream:
        message = stream.get_final_message()
    info = {"requested_model": request["model"], "served_model": getattr(message, "model", None),
            "stop_reason": message.stop_reason, "usage": usage_dict(request["model"], message),
            "request_id": getattr(message, "_request_id", None)}
    if message.stop_reason == "refusal":
        details = getattr(message, "stop_details", None)
        raise PlaybookError(f"Claude declined (category {getattr(details, 'category', None)!r}): "
                            f"{getattr(details, 'explanation', None)}; usage {info['usage']}")
    if message.stop_reason == "max_tokens":
        raise PlaybookError(f"output hit max_tokens={request['max_tokens']} before the playbook was complete; "
                            f"rerun with a larger --max-tokens. usage {info['usage']}")
    text = "".join(b.text for b in message.content if getattr(b, "type", None) == "text")
    try:
        return Playbook.model_validate_json(text), info
    except ValueError as exc:
        raise PlaybookError(f"response did not match the playbook schema: {exc}") from exc


# --------------------------------------------------------------------------- checks


_NUMBER = re.compile(r"(?<![A-Za-z0-9\-_.])-?\d+(?:\.\d+)?(?![A-Za-z0-9])")


def _fact_numbers(facts: Any) -> set[str]:
    nums: set[str] = set()

    def add(x: float) -> None:
        for v in (x, abs(x)):
            nums.update({f"{v:g}", f"{round(v)}", f"{v:.1f}", f"{v:.2f}"})
            if abs(v) <= 1:
                nums.update({f"{v * 100:g}", f"{round(v * 100)}", f"{v * 100:.1f}"})

    def walk(o: Any) -> None:
        if isinstance(o, bool) or o is None:
            return
        if isinstance(o, (int, float)):
            add(float(o))
        elif isinstance(o, str):
            for m in _NUMBER.findall(o):
                add(float(m))
        elif isinstance(o, dict):
            for k, v in o.items():
                walk(k)
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(facts)
    return nums


def check_playbook(playbook: Playbook, facts: dict[str, Any], case: Case) -> dict[str, list[str]]:
    """Cheap checks on the model's output: numbers not in the facts, unknown ids, quotes not found."""
    known = _fact_numbers(facts) | _fact_numbers(case_summary(case))
    data = playbook.model_dump()
    unverified: list[str] = []

    def walk(o: Any) -> None:
        if isinstance(o, str):
            for m in _NUMBER.findall(o):
                v = float(m)
                if f"{v:g}" not in known and f"{abs(v):g}" not in known and m not in known:
                    unverified.append(m)
        elif isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(data)
    argument_ids = {a.id for a in case.arguments}
    unknown_args = [c.argument_id for side in (playbook.prosecution, playbook.defense)
                    for c in side.arguments if c.argument_id not in argument_ids]
    moments = {(m["run_id"], m["turn_id"]): m["quote"] for d in ("toward_guilty", "toward_not_guilty")
               for m in facts.get("persuasive_moments", {}).get(d, {}).get("top", [])}

    def norm(s: str) -> str:
        return " ".join(s.replace("…", " ").replace('"', " ").split()).lower()

    bad_quotes = []
    for side in (playbook.prosecution, playbook.defense):
        for q in side.phrasing_that_moved_jurors:
            source = moments.get((q.run_id, q.turn_id))
            pieces = [p for p in (norm(x) for x in q.quote.split("…")) if p]
            if source is None or not all(p in norm(source) for p in pieces):
                bad_quotes.append(f"{q.run_id}/{q.turn_id}")
    return {"numbers_not_in_facts": sorted(set(unverified)), "unknown_argument_ids": unknown_args,
            "quotes_not_found": bad_quotes}


# --------------------------------------------------------------------------- markdown


def _point(p: Point) -> str:
    return f"- {p.point}\n  - *Evidence:* {p.evidence}"


def _side_md(title: str, s: SidePlaybook, case: Case) -> list[str]:
    titles = {a.id: a.title for a in case.arguments}
    order = {"lead": 0, "keep": 1, "rework": 2, "cut": 3}
    out = [f"## {title}", "", "### Realistic goal", "", _point(s.realistic_goal), "",
           "### Arguments", "", "| Action | Argument | Why | Evidence |", "|---|---|---|---|"]
    for c in sorted(s.arguments, key=lambda c: (order[c.action], c.argument_id)):
        cell = lambda t: t.replace("|", "\\|").replace("\n", " ")  # noqa: E731
        out.append(f"| **{c.action.upper()}** | {c.argument_id} {cell(titles.get(c.argument_id, ''))} "
                   f"| {cell(c.rationale)} | {cell(c.evidence)} |")
    sections = [("Gaps to close", s.gaps_to_close), ("Evidence to emphasize", s.evidence_to_emphasize)]
    for name, points in sections:
        out += ["", f"### {name}", ""] + [_point(p) for p in points]
    out += ["", "### Phrasing that moved jurors (simulated)", ""]
    for q in s.phrasing_that_moved_jurors:
        out += [f"> \"{q.quote}\"", f">", f"> — simulated juror, {q.run_id} {q.turn_id}", "",
                f"{q.why_it_worked} *Evidence:* {q.evidence}", ""]
    for name, points in (("Jury selection (attitudes and life circumstances only)", s.jury_selection),
                         ("Watch for from the other side", s.watch_for_from_other_side)):
        out += ["", f"### {name}", ""] + [_point(p) for p in points]
    return out + [""]


def render_markdown(playbook: Playbook, facts: dict[str, Any], case: Case, info: dict[str, Any] | None = None,
                    checks: dict[str, list[str]] | None = None) -> str:
    m = facts["meta"]
    lines = [
        f"# Trial playbook: {case.title}",
        "",
        f"> **Simulation-based preparation aid, not a prediction or legal advice.** {case.disclaimer}",
        f"> Built from {m['juries']} simulated juries ({m['jurors']} simulated jurors; juror model "
        f"{', '.join(m['model_juror'])}, prompt {', '.join(m['prompt_version'])}); runs file sha256 "
        f"`{(m.get('runs_sha256') or 'n/a')[:12]}`."
        + (f" Written by {info.get('served_model') or info.get('requested_model')}." if info else ""),
        "",
        playbook.headline,
        "",
    ]
    lines += _side_md("Prosecution", playbook.prosecution, case)
    lines += _side_md("Defense", playbook.defense, case)
    lines += ["## Cross-cutting risks", ""] + [_point(p) for p in playbook.cross_cutting_risks]
    lines += ["", "## Caveats", ""] + [f"- {c}" for c in playbook.caveats]
    if checks and any(checks.values()):
        lines += ["", "## Automatic checks", ""]
        if checks.get("numbers_not_in_facts"):
            lines.append("- Numbers not found in playbook_facts.json (verify before quoting): "
                         + ", ".join(checks["numbers_not_in_facts"]))
        if checks.get("unknown_argument_ids"):
            lines.append("- Unknown argument ids: " + ", ".join(checks["unknown_argument_ids"]))
        if checks.get("quotes_not_found"):
            lines.append("- Quotes not matched to a persuasive moment: " + ", ".join(checks["quotes_not_found"]))
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- CLI


def _resolve(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() or p.exists() else REPO_ROOT / p


def _rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m analysis.playbook", description=__doc__.split("\n\n")[0])
    p.add_argument("--runs", default=None, help="runs file (default $RESULTS_JSONL or data/<venue>/results/runs.jsonl)")
    p.add_argument("--out-dir", default=None, help="output folder (default data/<venue>/results/playbook)")
    p.add_argument("--compare", default=None, help="an experiment runs file to compare with (e.g. --remove D2 runs)")
    p.add_argument("--compare-label", default=None, help='label for --compare, e.g. "Without D2"')
    p.add_argument("--dry-run", action="store_true", help="write playbook_facts.json and print the prompt size; no API call")
    p.add_argument("--max-tokens", type=int, default=MAX_TOKENS, help=f"output cap incl. thinking (default {MAX_TOKENS})")
    p.add_argument("--no-fallback", action="store_true",
                   help="don't send the server-side refusal fallback (for platforms without it)")
    return p


def build_facts(args: argparse.Namespace) -> tuple[dict[str, Any], Case]:
    venue = current_venue()
    runs_path = _resolve(args.runs or os.environ.get("RESULTS_JSONL") or venue.results_dir / "runs.jsonl")
    case = load_case(_resolve(os.environ.get("CASE_JSON") or venue.case_json))
    runs = read_runs(runs_path)
    compare_runs = compare_path = compare_sha = None
    if args.compare:
        compare_path = _resolve(args.compare)
        compare_runs = read_runs(compare_path)
        compare_sha = sha256_file(compare_path)
    ids = {j.resident_id for r in [*runs, *(compare_runs or [])] for j in r.jurors}
    facts = compute_facts(
        runs, case, load_segments(resident_ids=ids),
        runs_path=Path(_rel(runs_path)), sha=sha256_file(runs_path),
        compare_runs=compare_runs, compare_path=Path(_rel(compare_path)) if compare_path else None,
        compare_sha=compare_sha,
        compare_label=args.compare_label or (Path(args.compare).stem if args.compare else "experiment"),
        graph_outputs=venue.graph_dir / "outputs",
    )
    return facts, case


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    from dotenv import load_dotenv

    load_dotenv(REPO_ROOT / ".env", override=False)
    args = build_parser().parse_args(argv)
    out_dir = Path(args.out_dir) if args.out_dir else current_venue().results_dir / "playbook"
    if not out_dir.is_absolute():  # relative to the repo root, like the other paths
        out_dir = REPO_ROOT / out_dir

    facts, case = build_facts(args)
    _write(out_dir / FACTS_FILE, json.dumps(facts, ensure_ascii=False, indent=1) + "\n")
    m = facts["meta"]
    print(f"facts: {m['juries']} juries, {m['jurors']} jurors, sha256 {m['runs_sha256'][:12]} -> {_rel(out_dir / FACTS_FILE)}")
    for w in m["warnings"]:
        print(f"warning: {w}")

    model = os.environ.get("ANALYSIS_MODEL", "").strip() or DEFAULT_MODEL
    request = build_request(facts, case, model=model, max_tokens=args.max_tokens, fallback=not args.no_fallback)
    prompt_chars = len(request["system"]) + len(request["messages"][0]["content"])
    est_in = prompt_chars // 4
    print(f"prompt: {prompt_chars:,} characters (~{est_in:,} tokens est.); model {model}, effort {EFFORT}, "
          f"max_tokens {args.max_tokens}; est. input cost ${cost_usd(model, est_in, 0):.3f}, "
          f"output up to ${cost_usd(model, 0, args.max_tokens):.2f}")
    if args.dry_run:
        print("dry run: no API call")
        return 0

    try:
        playbook, info = call_claude(request)
    except PlaybookError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    checks = check_playbook(playbook, facts, case)
    payload = {"meta": {"model": info["requested_model"], "served_model": info["served_model"],
                        "effort": EFFORT, "usage": info["usage"], "request_id": info["request_id"],
                        "runs_sha256": m["runs_sha256"], "facts_file": FACTS_FILE, "checks": checks},
               "playbook": playbook.model_dump()}
    _write(out_dir / PLAYBOOK_JSON, json.dumps(payload, ensure_ascii=False, indent=1) + "\n")
    _write(out_dir / PLAYBOOK_MD, render_markdown(playbook, facts, case, info, checks))
    u = info["usage"]
    print(f"playbook -> {_rel(out_dir / PLAYBOOK_MD)}, {_rel(out_dir / PLAYBOOK_JSON)}")
    print(f"served by {info['served_model']}; tokens in {u['input_tokens']:,} / out {u['output_tokens']:,} "
          f"(incl. thinking); cost ${u['cost_usd']:.3f}")
    if info["served_model"] and info["served_model"] != model:
        print(f"note: {model} declined and the fallback {info['served_model']} wrote it; cost above uses {model} prices")
    for k, v in checks.items():
        if v:
            print(f"check {k}: {', '.join(v)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
