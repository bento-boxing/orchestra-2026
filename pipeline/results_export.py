"""Real jury runs -> the story site's data files.

    uv run python -m pipeline.results_export [--run demo-0001]

Reads the engine's runs (data/<venue>/results/runs.jsonl) and the graph
team's analysis of them (data/<venue>/graph/outputs/*.json), and writes, in
web/public/data/:

- runs/<run_id>.json  one real jury, step by step, in the site's event format
- jury.json           that jury's twelve jurors (keeps the pool statistics that
                      pipeline.demo_export wrote, so run that first)
- metrics.json        totals and findings across every run

The venue comes from JURY_CONFIG (default config/storm_lake.toml).

Code calculates every number here; nothing is typed in by hand. Names and bios
are generated placeholders (residents have none), chosen the same way as in
pipeline.demo_export.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter

import numpy as np
import pandas as pd

from pipeline.config import ROOT, current
from pipeline.demo_export import bio, pick_name, plain_occupation

VENUE = current()  # JURY_CONFIG, default config/storm_lake.toml
RESULTS = VENUE.results_dir / "runs.jsonl"
OUTPUTS = VENUE.graph_dir / "outputs"
CASE = VENUE.case_json
RESIDENTS = VENUE.residents_csv
WEB = ROOT / "web/public/data"

VERDICT = {"A": "Murder 2nd degree", "B": "Involuntary manslaughter", "C": "Not guilty", "hung": "Hung jury"}
SPLIT_WORD = {"A": "murder", "B": "manslaughter", "C": "not guilty"}


def read_json(name: str) -> dict:
    return json.loads((OUTPUTS / f"{name}.json").read_text())


def distinct_name(row: pd.Series, used: set[str], initials: set[str], rng: np.random.Generator) -> str:
    """A placeholder name whose first initial no other juror has, so no Kayla and Karla in one headline."""
    for _ in range(100):
        trial = set(used)
        name = pick_name(row, trial, rng)
        if name[0] not in initials:
            break
    used.update(trial)
    initials.add(name[0])
    return name


def jurors_for(run: dict) -> list[dict]:
    df = pd.read_csv(RESIDENTS, dtype={"resident_id": str})
    for col in ("lives_alone", "works_in_meatpacking", "children_in_household", "born_in_state", "veteran"):
        df[col] = df[col].astype(str).eq("True")
    df = df.set_index("resident_id", drop=False)
    rng = np.random.default_rng(int(run["seed"]) + 1)
    used: set[str] = set()
    initials: set[str] = set()
    out = []
    for j in sorted(run["jurors"], key=lambda j: j["seat"]):
        row = df.loc[j["resident_id"]].copy()
        row["occupation_plain"] = plain_occupation(row)
        out.append({
            "seat": j["seat"],
            "resident_id": row.resident_id,
            "name": distinct_name(row, used, initials, rng),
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
            "gut_leaning": int(j["measurements"][0]["leaning"]),
            "bio": bio(row, VENUE),
        })
    return out


def split_text(votes: Counter) -> str:
    return ", ".join(f"{n} {SPLIT_WORD[v]}" for v, n in votes.most_common())


def events_for(run: dict, names: dict[int, str], case: dict) -> list[dict]:
    """The run as the site's events. Each step carries all twelve leanings after it.

    Listeners re-score once a round. Their change is shown on the line of the
    speaker they named (influenced_by); with no name, at the round's last line.
    """
    args = {a["id"]: a for a in case["arguments"]}
    seat = {j["resident_id"]: j["seat"] for j in run["jurors"]}
    ms = {j["resident_id"]: j["measurements"] for j in run["jurors"]}
    lean = {rid: m[0]["leaning"] for rid, m in ms.items()}
    by_seat = sorted(seat, key=seat.get)
    events: list[dict] = []

    def emit(ev: dict, updates: dict[str, int] | None = None) -> None:
        shifts = []
        for rid, value in (updates or {}).items():
            if value != lean[rid]:
                shifts.append({"seat": seat[rid], "delta": value - lean[rid]})
            lean[rid] = value
        ev = {"i": len(events), **ev, "leanings": [lean[r] for r in by_seat]}
        if updates is not None:
            ev["shifts"] = sorted(shifts, key=lambda s: s["seat"])
        events.append(ev)

    def at(phase: str, trigger: str) -> dict[str, int]:
        return {rid: next(x["leaning"] for x in m if x["phase"] == phase and x["trigger"] == trigger) for rid, m in ms.items()}

    emit({"kind": "phase", "label": "Gut reaction", "text": "Each juror reads the neutral case packet."})
    emit({"kind": "phase", "label": "The trial", "text": "Every juror hears the agreed facts, the evidence and the witnesses."},
         at("evidence", "trial"))
    for aid in run["argument_order"]:
        a = args[aid]
        emit({"kind": "argument", "argument": aid, "side": a["side"], "title": a["title"], "cites": a.get("relies_on", [])},
             at("argument", aid))
    emit({"kind": "phase", "label": "Deliberation", "text": "The jurors talk it through, round by round."})

    turn_ev: dict[str, int] = {}
    for r in range(1, run["rounds_used"] + 1):
        turns = [t for t in run["turns"] if t["round"] == r]
        speaker_turn = {t["speaker_id"]: t["turn_id"] for t in turns}
        pending: dict[str, dict[str, int]] = {t["turn_id"]: {} for t in turns}
        for rid, m in ms.items():
            x = next((x for x in m if x["phase"] == "deliberation" and x.get("round") == r), None)
            if x is None:
                continue
            target = speaker_turn.get(rid) or speaker_turn.get(x.get("influenced_by", "")) or turns[-1]["turn_id"]
            pending[target][rid] = x["leaning"]
        for t in turns:
            turn_ev[t["turn_id"]] = len(events)
            emit({"kind": "turn", "round": r, "turn_id": t["turn_id"], "seat": seat[t["speaker_id"]],
                  "speaker": names[seat[t["speaker_id"]]], "text": t["text"], "cites": t.get("refs", [])},
                 pending[t["turn_id"]])

    last = {rid: m[-1] for rid, m in ms.items()}
    votes = {str(seat[rid]): x["verdict"] for rid, x in last.items()}
    emit({"kind": "phase", "label": "The vote", "votes": votes})

    return events


def outcomes(verdicts: dict) -> list[dict]:
    rows = [r for r in verdicts["final_verdict"] if r["n"]]
    return [{"id": r["value"], "label": VERDICT[r["value"]], "n": r["n"], "pct": round(r["share"] * 100)}
            for r in sorted(rows, key=lambda r: -r["n"])]


def findings(runs: list[dict], verdicts: dict, ranking: dict, trial: dict) -> list[dict]:
    n = len(runs)
    jv = {r["value"]: r["n"] for r in verdicts["juror_final_votes"]}
    total = sum(jv.values())
    hung = sum(r["final_verdict"] == "hung" for r in runs)
    reached = Counter(r["final_verdict"] for r in runs if r["final_verdict"] != "hung")
    args = ranking["arguments"]
    top = max(args, key=lambda a: a["mean"])
    low = min(args, key=lambda a: a["mean"])
    t = trial["overall"]
    holdouts = Counter(sum(j["votes"].values()) - max(j["votes"].values())
                       for j in verdicts["juries"] if j["final_verdict"] == "hung")
    close = sum(n for k, n in holdouts.items() if k <= 2)
    out = [
        {"title": f"{jv.get('B', 0)} of {total} jurors land on manslaughter",
         "body": f"At the final vote {round(jv.get('B', 0) / total * 100)}% chose involuntary manslaughter. "
                 + ("Every jury that reached a verdict chose it." if set(reached) == {"B"} else "")},
        {"title": f"{hung} of {n} juries hung",
         "body": f"{close} of them were one or two votes short of a verdict."},
        {"title": f"The trial moves jurors {round(t['mean'])} points toward guilty",
         "body": f"Hearing the evidence moved jurors {round(t['ci_low'])} to {round(t['ci_high'])} points on average, "
                 f"more than any single argument."},
        {"title": f"“{top['title']}” is the prosecution's strongest argument",
         "body": f"{'+' if top['mean'] > 0 else ''}{round(top['mean'])} points on average "
                 f"({round(top['ci_low'])} to {round(top['ci_high'])}). The defense's strongest, "
                 f"“{low['title']}”, moves them {abs(round(low['mean']))} points the other way"
                 + (", the most of any argument." if abs(low['mean']) > abs(top['mean']) else ".")},
    ]
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="demo-0001", help="the jury the story follows")
    run_id = ap.parse_args().run

    runs = [json.loads(line) for line in RESULTS.read_text().splitlines() if line.strip()]
    if any(r.get("mock") for r in runs):
        raise SystemExit("runs.jsonl holds mock runs; the site shows real runs only")
    run = next(r for r in runs if r["run_id"] == run_id)
    case = json.loads(CASE.read_text())

    jurors = jurors_for(run)
    names = {j["seat"]: j["name"] for j in jurors}
    events = events_for(run, names, case)
    votes = Counter(events[-1]["votes"].values())
    (WEB / "runs").mkdir(parents=True, exist_ok=True)
    (WEB / "runs" / f"{run_id}.json").write_text(json.dumps({
        "run_id": run_id,
        "source": "engine",
        "case_id": run["case_id"],
        "model": run["model_juror"],
        "argument_order": run["argument_order"],
        "outcome": {"verdict": run["final_verdict"], "split": split_text(votes)},
        "events": events,
    }, indent=1, ensure_ascii=False))

    jury = json.loads((WEB / "jury.json").read_text())
    jury.update({
        "jurors": jurors,
        "run_id": run_id,
        "note": "Jurors and their leanings are from a real engine run. Names and bios are generated placeholders.",
    })
    (WEB / "jury.json").write_text(json.dumps(jury, indent=1, ensure_ascii=False))

    verdicts, ranking, trial = read_json("verdicts"), read_json("argument_ranking"), read_json("trial_effect")
    seg = read_json("segment_shift")["dimensions"]["community"]
    by_comm = {(r["argument"], r["group"]): r["mean"] for r in seg}
    secs = [r["duration_s"] for r in runs]
    graph = json.loads((VENUE.graph_dir / "build_report.json").read_text())
    metrics = {
        "source": "engine",
        "runs_sha256": verdicts["runs"]["sha256"],
        "featured_run": run_id,
        "model": run["model_juror"],
        "juries_simulated": len(runs),
        "juror_agents": sum(len(r["jurors"]) for r in runs),
        "deliberation_turns": sum(len(r["turns"]) for r in runs),
        "cost_usd_total": round(sum(r["cost_usd"] for r in runs), 2),
        "minutes_per_jury": round(float(np.mean(secs)) / 60, 1),
        # One batch with every jury running in parallel, so the longest jury is the batch's wall time.
        "wall_clock_minutes": round(max(secs) / 60),
        "graph": {"nodes": graph["nodes"]["total"], "relationships": graph["edges"]["total"]},
        "outcomes": outcomes(verdicts),
        "trial_effect": trial["overall"],
        "argument_impact": [
            {"id": a["id"], "all": round(a["mean"], 1), "ci_low": a["ci_low"], "ci_high": a["ci_high"], "clear": a["clear"],
             "rural": round(by_comm[(a["id"], "rural")], 1), "town": round(by_comm[(a["id"], "small_city_town")], 1)}
            for a in sorted(ranking["arguments"], key=lambda a: -a["mean"])
        ],
        "findings": findings(runs, verdicts, ranking, trial),
    }
    (WEB / "metrics.json").write_text(json.dumps(metrics, indent=1, ensure_ascii=False))

    print(f"{len(runs)} runs, featuring {run_id}: {run['final_verdict']} ({split_text(votes)})")
    for f in metrics["findings"]:
        print(" -", f["title"], "|", f["body"])


if __name__ == "__main__":
    main()
