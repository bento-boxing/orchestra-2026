"""Analyse the graph across all juries: one JSON file per dashboard panel.

    uv run python -m graph.analyse [--graph data/storm_lake/graph] [--run RUN_ID]

Run `python -m graph.build` first. Writes to <graph>/outputs/:

  argument_ranking.json         mean shift per argument, with 95% intervals
  segment_shift.json            the same by age band, party, community and education
  trial_effect.json             shift from gut reaction to the end of the trial
  verdicts.json                 jury verdicts, stop reasons, rounds, jurors' final votes
  persuasion.json               who moves whom in deliberation
  gaps.json                     what jurors ask about
  replay.json                   the biggest change of mind credited to a speaker
  jury_subgraph_<run_id>.json   one jury as {nodes, links} (default: the replay's jury)

Every file says where the rows came from ("source") and which runs it describes ("runs").

Intervals resample whole juries, not measurements: jurors in one room hear the same arguments
in the same order and talk to each other, so their shifts aren't independent.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from engine.rules import STOP_REASONS, VERDICT_CODES
from graph.build import DEFAULT_OUT, REPORT_NAME
from graph.viewer import load_turns

SEED = 42
RESAMPLES = 2000
MIN_CELL = 10  # cells with fewer measurements are flagged
DIMENSIONS = ("age_band", "party", "community", "educ")
TOP_EDGES = 10
EXAMPLE_QUESTIONS = 3
RESIDENT_KEYS = ("age", "sex", "community", "party", "ideology", "educ", "occupation",
                 "gun_in_home", "trust_in_people")

PANDAS = "pandas_fallback"
TABLES = (
    "nodes_Jury", "nodes_Resident", "nodes_Segment", "nodes_Argument", "nodes_Fact",
    "nodes_Evidence", "nodes_Question", "edges_IN_SEGMENT", "edges_SEATED_ON", "edges_LEANING",
    "edges_SHIFTED", "edges_PERSUADED", "edges_ASKED", "edges_GAP_IN", "edges_RELIES_ON",
)


class Data:
    """The graph's tables, plus the joins every panel needs."""

    def __init__(self, tables: dict[str, pd.DataFrame], report: dict, source: str):
        self.t, self.report, self.source = tables, report, source
        self.run_ids = sorted(tables["nodes_Jury"]["key"])
        segment_of = tables["edges_IN_SEGMENT"].set_index("start_key")["end_key"]
        segments = tables["nodes_Segment"].set_index("key")
        self.segments = segments.loc[segment_of, list(DIMENSIONS)].set_index(segment_of.index)
        self.titles = {
            **tables["nodes_Argument"].set_index("key")["title"],
            **tables["nodes_Fact"].set_index("key")["point"],
            **tables["nodes_Evidence"].set_index("key")["name"],
        }

    def wrap(self, **content: Any) -> dict:
        runs = {"mock": self.report["mock"], "juries": len(self.run_ids),
                "sha256": self.report["inputs"]["runs"]["sha256"]}
        return {"source": self.source, "runs": runs, **content}


def load_csv(graph: Path) -> Data:
    report = json.loads((graph / REPORT_NAME).read_text(encoding="utf-8"))
    tables = {name: pd.read_csv(graph / f"{name}.csv", low_memory=False) for name in TABLES}
    return Data(tables, report, PANDAS)


# --- statistics ---------------------------------------------------------------

def mean_ci(df: pd.DataFrame, value: str, by: list[str], run_ids: list[str],
            seed: int = SEED, resamples: int = RESAMPLES) -> pd.DataFrame:
    """Mean of `value` per group with a 95% bootstrap interval that resamples juries.

    Returns `by` + mean, ci_low, ci_high, n (measurements), juries. The interval is NaN for a
    group seen in fewer than two juries, where there is nothing to resample.
    """
    df = df.dropna(subset=[value])
    grouped = df.groupby(["run_id", *by], observed=True)[value].agg(["sum", "count"])
    # juries x groups; a jury without a group contributes 0 to both sum and count.
    table = grouped.unstack(by).reindex(run_ids).fillna(0)
    total, count = table["sum"], table["count"]
    picks = np.random.default_rng(seed).integers(0, len(run_ids), (resamples, len(run_ids)))
    with np.errstate(invalid="ignore", divide="ignore"):
        boot = total.to_numpy()[picks].sum(axis=1) / count.to_numpy()[picks].sum(axis=1)
    juries = (count > 0).sum()
    boot[:, juries.to_numpy() < 2] = 0  # avoids an all-NaN warning; masked just below
    low, high = np.nanpercentile(boot, [2.5, 97.5], axis=0)
    out = pd.DataFrame({"mean": total.sum() / count.sum(), "ci_low": low, "ci_high": high,
                        "n": count.sum().astype(int), "juries": juries})
    out.loc[out["juries"] < 2, ["ci_low", "ci_high"]] = np.nan
    return out.reset_index()


def _records(df: pd.DataFrame) -> list[dict]:
    """Rows as plain JSON values: numbers rounded, NaN as null."""
    def plain(v: Any) -> Any:
        if isinstance(v, float | np.floating):
            return None if np.isnan(v) else round(float(v), 2)
        return v.item() if isinstance(v, np.generic) else v

    return [{k: plain(v) for k, v in row.items()} for row in df.to_dict("records")]


def _with_segments(d: Data, df: pd.DataFrame, resident: str) -> pd.DataFrame:
    return df.join(d.segments, on=resident)


def _counts(values: pd.Series, order: tuple[str, ...]) -> list[dict]:
    n = values.value_counts()
    return [{"value": v, "n": int(n.get(v, 0)), "share": round(float(n.get(v, 0) / len(values)), 3)}
            for v in order]


# --- panels -------------------------------------------------------------------

def argument_ranking(d: Data) -> dict:
    shifted = d.t["edges_SHIFTED"]
    main = mean_ci(shifted, "delta", ["start_key"], d.run_ids)

    # Second measure. Each leaning is asked for without showing the juror their last one, so a
    # delta carries the noise of two answers. Comparing with the juror's own average over all
    # arguments carries about one, and checks whether the ranking depends on the measure.
    heard = d.t["edges_LEANING"].query("phase == 'argument'").copy()
    heard["vs_own"] = heard["leaning"] - heard.groupby(["run_id", "start_key"])["leaning"].transform("mean")
    own = mean_ci(heard, "vs_own", ["trigger"], d.run_ids)

    # How often a juror moved the way the argument's side wanted.
    side = d.t["nodes_Argument"].set_index("key")["side"]
    wanted = shifted["start_key"].map(side).map({"prosecution": 1, "defense": -1})
    moves = (np.sign(shifted["delta"]) * wanted).groupby(shifted["start_key"])
    intended, against = moves.agg(lambda s: (s > 0).mean()), moves.agg(lambda s: (s < 0).mean())

    rows = main.rename(columns={"start_key": "id"})
    rows.insert(1, "side", rows["id"].map(side))
    rows.insert(2, "title", rows["id"].map(d.titles))
    rows["clear"] = (rows["ci_low"] > 0) | (rows["ci_high"] < 0)
    rows["share_moved_as_intended"] = rows["id"].map(intended)
    rows["share_moved_against"] = rows["id"].map(against)
    own = own.set_index("trigger")
    for column in ("mean", "ci_low", "ci_high"):
        rows[f"vs_own_average_{column}"] = rows["id"].map(own[column])
    agreement = rows["mean"].corr(rows["vs_own_average_mean"])
    return d.wrap(
        note="mean: average change in leaning right after the argument (+ = towards guilty). "
             "clear: the 95% interval excludes 0. vs_own_average: leaning after this argument "
             "minus the same juror's average over all arguments, a less noisy check.",
        bootstrap={"resamples": RESAMPLES, "seed": SEED, "unit": "jury"},
        measures_correlation=None if np.isnan(agreement) else round(float(agreement), 2),
        arguments=_records(rows.sort_values("mean", ascending=False)),
    )


def segment_shift(d: Data) -> dict:
    df = _with_segments(d, d.t["edges_SHIFTED"], "end_key")
    df["size"] = df["delta"].abs()
    cells, movement = {}, {}
    for dim in DIMENSIONS:
        c = mean_ci(df, "delta", ["start_key", dim], d.run_ids)
        c = c.rename(columns={"start_key": "argument", dim: "group"})
        c["low_n"] = c["n"] < MIN_CELL
        c["clear"] = ((c["ci_low"] > 0) | (c["ci_high"] < 0)) & ~c["low_n"]
        cells[dim] = _records(c)
        movement[dim] = _records(mean_ci(df, "size", [dim], d.run_ids).rename(columns={dim: "group"}))
    return d.wrap(
        note=f"low_n: fewer than {MIN_CELL} measurements. With {sum(map(len, cells.values()))} "
             "cells, about 1 in 20 will look clear by chance, so treat single cells as leads to "
             "check. movement: average size of a shift in either direction.",
        dimensions=cells, movement=movement,
    )


def trial_effect(d: Data) -> dict:
    df = _with_segments(d, d.t["edges_SEATED_ON"], "start_key").assign(everyone="all")
    [overall] = _records(mean_ci(df, "trial_delta", ["everyone"], d.run_ids).drop(columns="everyone"))
    by = {}
    for dim in DIMENSIONS:
        rows = mean_ci(df, "trial_delta", [dim], d.run_ids).rename(columns={dim: "group"})
        rows["low_n"] = rows["n"] < MIN_CELL
        by[dim] = _records(rows)
    return d.wrap(note="Leaning after the trial minus gut reaction (+ = towards guilty).",
                  overall=overall, dimensions=by)


def verdicts(d: Data) -> dict:
    jury, seats = d.t["nodes_Jury"], d.t["edges_SEATED_ON"]
    votes = seats.groupby(["run_id", "final_verdict"]).size().unstack(fill_value=0)
    jury = jury.sort_values("key")
    return d.wrap(
        final_verdict=_counts(jury["final_verdict"], (*VERDICT_CODES, "hung")),
        stop_reason=_counts(jury["stop_reason"], STOP_REASONS),
        rounds_used=_counts(jury["rounds_used"], tuple(range(int(jury["max_rounds"].max()) + 1))),
        juror_final_votes=_counts(seats["final_verdict"].dropna(), VERDICT_CODES),
        juries=[{"run_id": j["key"], "final_verdict": j["final_verdict"],
                 "stop_reason": j["stop_reason"], "rounds_used": int(j["rounds_used"]),
                 "votes": {v: int(votes[v].get(j["key"], 0)) if v in votes else 0
                           for v in VERDICT_CODES}}
                for j in jury.to_dict("records")],
    )


def persuasion(d: Data) -> dict:
    edges = d.t["edges_PERSUADED"].copy()
    seats, leaning = d.t["edges_SEATED_ON"], d.t["edges_LEANING"]
    jury_rounds = int(d.t["nodes_Jury"]["rounds_used"].sum())
    seat = seats.set_index(["run_id", "start_key"])

    # Verdict each juror held going into a round: their reading one step before it.
    talk = leaning[leaning["phase"] == "deliberation"]
    before = leaning.set_index(["run_id", "start_key", "step"])["verdict"]
    step = talk.set_index(["run_id", "start_key", "round"])["step"]

    def lookup(who: str, round_: int, run_id: str, key: str) -> str | None:
        at = step.get((run_id, key, round_))
        return None if at is None else before.get((run_id, key, at - 1))

    for who, key in (("speaker", "start_key"), ("listener", "end_key")):
        edges[f"{who}_role"] = [seat["role"].get((r, k)) for r, k in zip(edges["run_id"], edges[key])]
        edges[f"{who}_seat"] = [seat["seat"].get((r, k)) for r, k in zip(edges["run_id"], edges[key])]
        edges[f"{who}_verdict_before"] = [
            lookup(who, n, r, k) for n, r, k in zip(edges["round"], edges["run_id"], edges[key])]
    edges["size"] = edges["delta"].abs()

    def flows(a: str, b: str) -> list[dict]:
        g = edges.groupby([a, b])["delta"].agg(mean_delta="mean", n="count").reset_index()
        g["n_per_round"] = g["n"] / jury_rounds
        return _records(g.rename(columns={a: "speaker", b: "listener"})
                        .sort_values(["n", "speaker", "listener"], ascending=[False, True, True]))

    top = edges.sort_values(["size", "run_id", "id"], ascending=[False, True, True]).head(TOP_EDGES)
    top = top.rename(columns={"start_key": "speaker", "end_key": "listener"})[
        ["run_id", "round", "speaker", "speaker_seat", "listener", "listener_seat", "delta", "turn_id"]]
    moved = talk["delta"].fillna(0) != 0
    return d.wrap(
        note="Jurors say who moved them; that is their own account, not proof of cause. "
             "Speakers rotate every round, so by_round1_role only says what a juror did in "
             "round 1. by_verdict uses the verdicts both held going into the round. "
             "n_per_round divides by all rounds held, so short deliberations don't skew it.",
        rounds_held=jury_rounds,
        readings=len(talk), readings_moved=int(moved.sum()),
        named=len(edges), named_and_moved=int((edges["delta"] != 0).sum()),
        by_verdict=flows("speaker_verdict_before", "listener_verdict_before"),
        by_round1_role=flows("speaker_role", "listener_role"),
        top=_records(top),
    )


def gaps(d: Data) -> dict:
    asked = d.t["edges_ASKED"].merge(d.t["edges_GAP_IN"][["start_key", "end_key"]], how="left",
                                     left_on="end_key", right_on="start_key", suffixes=("", "_gap"))
    asked = asked.merge(d.t["nodes_Question"][["key", "text"]], left_on="end_key", right_on="key")
    kinds = {k: label.lower() for label in ("Argument", "Fact", "Evidence")
             for k in d.t[f"nodes_{label}"]["key"]}
    rows = []
    for target, q in asked.dropna(subset=["end_key_gap"]).groupby("end_key_gap"):
        rows.append({
            "id": target, "kind": kinds[target], "label": d.titles[target], "questions": len(q),
            "share": round(len(q) / len(asked), 3),
            "jurors": len(q[["run_id", "start_key"]].drop_duplicates()),
            "juries": int(q["run_id"].nunique()),
            "most_asked": q["text"].value_counts(sort=False).sort_index()
                           .sort_values(ascending=False, kind="stable").index[:EXAMPLE_QUESTIONS].tolist(),
        })
    return d.wrap(
        note="A juror can ask about the same thing at every step, so `jurors` (how many asked at "
             "least once) says more than `questions`.",
        questions=len(asked), without_target=int(asked["end_key_gap"].isna().sum()),
        jurors_seated=len(d.t["edges_SEATED_ON"]),
        targets=sorted(rows, key=lambda r: (-r["jurors"], -r["questions"], r["id"])),
    )


def replay(d: Data, turns: dict[str, dict[str, dict]]) -> dict:
    """The largest credited change of mind. `moment` is null if nobody named an influencer."""
    edges = d.t["edges_PERSUADED"]
    if edges.empty:
        return d.wrap(moment=None)
    e = edges.assign(size=edges["delta"].abs()).sort_values(
        ["size", "run_id", "id"], ascending=[False, True, True]).iloc[0]
    run_id, round_ = e["run_id"], int(e["round"])
    residents = d.t["nodes_Resident"].set_index("key")
    seats = d.t["edges_SEATED_ON"].query("run_id == @run_id").set_index("start_key")
    path = d.t["edges_LEANING"].query("run_id == @run_id and start_key == @e.end_key").set_index("step")
    after = path[(path["phase"] == "deliberation") & (path["round"] == round_)].iloc[0]
    before = path.loc[after.name - 1]

    def person(key: str) -> dict:
        info = residents.loc[key, list(RESIDENT_KEYS)]
        return {"resident_id": key, "seat": int(seats.loc[key, "seat"]),
                **_records(pd.DataFrame([info]).infer_objects())[0]}

    def reading(m: pd.Series) -> dict:
        return {k: (m[k].item() if hasattr(m[k], "item") else m[k])
                for k in ("leaning", "confidence", "verdict", "reason")}

    return d.wrap(moment={
        "run_id": run_id, "round": round_, "delta": int(e["delta"]), "turn_id": e["turn_id"],
        "speaker": person(e["start_key"]), "listener": person(e["end_key"]),
        "text": turns[run_id][e["turn_id"]]["text"],
        "before": reading(before), "after": reading(after),
    })


def jury_subgraph(d: Data, run_id: str) -> dict:
    """One jury for a front-end graph view. Node ids are "<Label>:<key>"."""
    if run_id not in d.run_ids:
        raise ValueError(f"no jury {run_id!r} in the graph; it has {', '.join(d.run_ids)}")
    t = d.t
    seats = t["edges_SEATED_ON"].query("run_id == @run_id")
    residents = t["nodes_Resident"].set_index("key").loc[seats["start_key"], list(RESIDENT_KEYS)]
    asked = t["edges_ASKED"].query("run_id == @run_id")
    gap = t["edges_GAP_IN"][t["edges_GAP_IN"]["start_key"].isin(asked["end_key"])]
    questions = t["nodes_Question"][t["nodes_Question"]["key"].isin(asked["end_key"])]
    arguments = set(t["nodes_Argument"]["key"])
    others = sorted(set(gap["end_key"]) - arguments)
    facts = set(t["nodes_Fact"]["key"])
    kind = {**{a: "Argument" for a in arguments},
            **{o: "Fact" if o in facts else "Evidence" for o in others}}

    nodes: list[dict] = []

    def add_nodes(label: str, df: pd.DataFrame, columns: list[str]) -> None:
        for r in _records(df[["key", *columns]]):
            key = r.pop("key")
            nodes.append({"id": f"{label}:{key}", "label": label, "key": key,
                          **{k: v for k, v in r.items() if v is not None}})

    jury = t["nodes_Jury"].query("key == @run_id")
    add_nodes("Jury", jury, ["final_verdict", "stop_reason", "rounds_used", "mock"])
    people = residents.reset_index(names="key").merge(
        seats[["start_key", "seat", "final_leaning", "final_verdict"]],
        left_on="key", right_on="start_key")
    add_nodes("Resident", people, [*RESIDENT_KEYS, "seat", "final_leaning", "final_verdict"])
    add_nodes("Argument", t["nodes_Argument"], ["side", "title"])
    for o in others:
        nodes.append({"id": f"{kind[o]}:{o}", "label": kind[o], "key": o, "title": d.titles[o]})
    add_nodes("Question", questions, ["text", "phase"])

    links: list[dict] = []

    def add_links(type_: str, df: pd.DataFrame, start: Any, end: Any, columns: list[str]) -> None:
        for r in _records(df[["start_key", "end_key", *columns]]):
            a, b = r.pop("start_key"), r.pop("end_key")
            links.append({"source": f"{start(a)}:{a}", "target": f"{end(b)}:{b}", "type": type_,
                          **{k: v for k, v in r.items() if v is not None}})

    def is_(label: str) -> Any:
        return lambda _: label

    add_links("SEATED_ON", seats, is_("Resident"), is_("Jury"), ["seat", "role"])
    add_links("SHIFTED", t["edges_SHIFTED"].query("run_id == @run_id"), is_("Argument"),
              is_("Resident"), ["pos", "delta"])
    add_links("PERSUADED", t["edges_PERSUADED"].query("run_id == @run_id"), is_("Resident"),
              is_("Resident"), ["round", "delta", "turn_id"])
    add_links("ASKED", asked, is_("Resident"), is_("Question"), ["phase"])
    add_links("GAP_IN", gap, is_("Question"), kind.__getitem__, [])
    return d.wrap(run_id=run_id, nodes=nodes, links=links)


# --- running it ---------------------------------------------------------------

def analyse(graph: Path, run_id: str | None = None, data: Data | None = None) -> dict[str, dict]:
    """Compute every panel and write it to <graph>/outputs/. Returns {file stem: content}."""
    d = data or load_csv(graph)
    panels = {f.__name__: f(d) for f in (argument_ranking, segment_shift, trial_effect, verdicts,
                                         persuasion, gaps)}
    panels["replay"] = replay(d, load_turns(d.report))
    moment = panels["replay"]["moment"]
    run_id = run_id or (moment["run_id"] if moment else d.run_ids[0])
    panels[f"jury_subgraph_{run_id}"] = jury_subgraph(d, run_id)

    out = graph / "outputs"
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("jury_subgraph_*.json"):
        old.unlink()
    for name, content in panels.items():
        (out / f"{name}.json").write_text(
            json.dumps(content, indent=1, ensure_ascii=False, allow_nan=False) + "\n",
            encoding="utf-8", newline="\n")
    return panels


def summary(panels: dict[str, dict]) -> str:
    ranking = panels["argument_ranking"]["arguments"]
    mix = ", ".join(f"{v['value']}: {v['n']}" for v in panels["verdicts"]["final_verdict"])
    strongest = sorted(ranking, key=lambda a: -abs(a["mean"]))[:3]
    lines = [f"verdicts  {mix}", "strongest arguments (95% interval):"]
    lines += [f"  {a['id']} {a['title']}: {a['mean']:+.1f} ({a['ci_low']:+.1f} to {a['ci_high']:+.1f})"
              if a["ci_low"] is not None else f"  {a['id']} {a['title']}: {a['mean']:+.1f}"
              for a in strongest]
    if m := panels["replay"]["moment"]:
        lines.append(f"replay    {m['run_id']} round {m['round']}: juror {m['listener']['seat']} "
                     f"moved {m['delta']:+d} after juror {m['speaker']['seat']} spoke")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyse the graph across all juries.")
    parser.add_argument("--graph", type=Path, default=DEFAULT_OUT, help="folder from graph.build")
    parser.add_argument("--run", help="jury for jury_subgraph (default: the replay's jury)")
    args = parser.parse_args(argv)
    if not (args.graph / REPORT_NAME).exists():
        parser.error(f"no graph in {args.graph}; run `python -m graph.build` first")
    panels = analyse(args.graph, args.run)
    runs = panels["verdicts"]["runs"]
    print(f"{len(panels)} files in {args.graph / 'outputs'} from {runs['juries']} "
          f"{'MOCK' if runs['mock'] else 'real'} juries, using {panels['verdicts']['source']}")
    print(summary(panels))
    return 0


if __name__ == "__main__":
    sys.exit(main())
