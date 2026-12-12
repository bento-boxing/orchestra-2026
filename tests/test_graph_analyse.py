"""All-juries analysis: bootstrap intervals, hand-checked numbers, and the output files."""

import json

import numpy as np
import pandas as pd
import pytest

from graph.analyse import analyse, load_csv, main, mean_ci, replay
from graph.build import build
from graph.mock_runs import generate_runs
from graph.viewer import PANELS, load_turns, viewer_data


@pytest.fixture(scope="module")
def runs():
    return generate_runs(6)


@pytest.fixture(scope="module")
def graph(tmp_path_factory, runs):
    out = tmp_path_factory.mktemp("graph")
    path = out / "runs.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in runs), encoding="utf-8")
    build(path, out)
    return out


@pytest.fixture(scope="module")
def panels(graph):
    return analyse(graph)


def _rows(runs):
    """(run, juror, step, measurement, delta) for every measurement."""
    for run in runs:
        for juror in run["jurors"]:
            prev = None
            for step, m in enumerate(juror["measurements"]):
                yield run, juror, step, m, None if prev is None else m["leaning"] - prev
                prev = m["leaning"]


# bootstrap

def _toy(values_by_run):
    return pd.DataFrame([{"run_id": r, "g": "x", "v": v} for r, vs in values_by_run.items() for v in vs])


def test_ci_contains_the_mean_and_is_reproducible():
    rng = np.random.default_rng(1)
    df = _toy({f"r{i}": rng.normal(5, 10, 12) for i in range(20)})
    ids = [f"r{i}" for i in range(20)]
    a, b = mean_ci(df, "v", ["g"], ids), mean_ci(df, "v", ["g"], ids)
    pd.testing.assert_frame_equal(a, b)
    [row] = a.to_dict("records")
    assert row["mean"] == pytest.approx(df["v"].mean())
    assert row["ci_low"] < row["mean"] < row["ci_high"]
    assert (row["n"], row["juries"]) == (240, 20)
    assert mean_ci(df, "v", ["g"], ids, seed=7)["ci_low"][0] != row["ci_low"]


def test_bootstrap_resamples_juries_not_measurements():
    # Everyone in a jury agrees, so 100 rows hold only two independent values.
    df = _toy({"r0": [0.0] * 50, "r1": [10.0] * 50})
    [row] = mean_ci(df, "v", ["g"], ["r0", "r1"]).to_dict("records")
    assert (row["mean"], row["ci_low"], row["ci_high"]) == (5, 0, 10)


def test_no_interval_from_a_single_jury():
    [row] = mean_ci(_toy({"r0": [1.0, 3.0]}), "v", ["g"], ["r0", "r1"]).to_dict("records")
    assert row["mean"] == 2 and row["juries"] == 1
    assert np.isnan(row["ci_low"]) and np.isnan(row["ci_high"])


# panels against the raw runs

def test_argument_ranking(panels, runs):
    ranking = panels["argument_ranking"]["arguments"]
    assert len(ranking) == 15
    assert [a["mean"] for a in ranking] == sorted((a["mean"] for a in ranking), reverse=True)
    for a in ranking:
        deltas = [d for *_, m, d in _rows(runs) if m["trigger"] == a["id"]]
        assert a["n"] == len(deltas) == 72
        assert a["mean"] == pytest.approx(np.mean(deltas), abs=0.006)
        assert a["ci_low"] <= a["mean"] <= a["ci_high"]
        assert a["clear"] == (a["ci_low"] > 0 or a["ci_high"] < 0)


def test_segment_cells_add_up(panels):
    n = {a["id"]: a["n"] for a in panels["argument_ranking"]["arguments"]}
    for cells in panels["segment_shift"]["dimensions"].values():
        for argument, total in n.items():
            assert sum(c["n"] for c in cells if c["argument"] == argument) == total
        assert all(c["low_n"] == (c["n"] < 10) for c in cells)
        assert not any(c["clear"] and c["low_n"] for c in cells)


def test_trial_effect_and_verdicts(panels, runs):
    trial = [d for *_, m, d in _rows(runs) if m["phase"] == "evidence"]
    assert panels["trial_effect"]["overall"]["mean"] == pytest.approx(np.mean(trial), abs=0.006)
    v = panels["verdicts"]
    for field in ("final_verdict", "stop_reason", "rounds_used"):
        for x in v[field]:
            assert x["n"] == sum(r[field] == x["value"] for r in runs)
        assert sum(x["n"] for x in v[field]) == len(runs)
    assert all(sum(j["votes"].values()) == 12 for j in v["juries"])


def test_persuasion(panels, runs):
    p = panels["persuasion"]
    credited = [(m, d) for *_, m, d in _rows(runs) if "influenced_by" in m]
    assert p["named"] == len(credited)
    assert p["named_and_moved"] == sum(d != 0 for _, d in credited)
    assert p["rounds_held"] == sum(r["rounds_used"] for r in runs)
    for flow in (p["by_verdict"], p["by_round1_role"]):
        assert sum(f["n"] for f in flow) == len(credited)
    sizes = [abs(t["delta"]) for t in p["top"]]
    assert len(sizes) == 10 and sizes == sorted(sizes, reverse=True)


def test_persuasion_uses_verdicts_held_before_the_round(panels, runs):
    want = {}
    for run in runs:
        held = {(j["resident_id"], s): m["verdict"]
                for j in run["jurors"] for s, m in enumerate(j["measurements"])}
        for j in run["jurors"]:
            for s, m in enumerate(j["measurements"]):
                if "influenced_by" in m:
                    key = held[m["influenced_by"], s - 1], held[j["resident_id"], s - 1]
                    want[key] = want.get(key, 0) + 1
    assert {(f["speaker"], f["listener"]): f["n"] for f in panels["persuasion"]["by_verdict"]} == want


def test_gaps(panels, runs):
    asked = [(r["run_id"], j["resident_id"], m["q_target"])
             for r, j, _, m, _ in _rows(runs) if "question" in m]
    assert panels["gaps"]["questions"] == len(asked)
    for t in panels["gaps"]["targets"]:
        mine = [a for a in asked if a[2] == t["id"]]
        assert (t["questions"], t["jurors"]) == (len(mine), len(set(mine)))


def test_replay_is_the_largest_credited_shift(panels, runs):
    m = panels["replay"]["moment"]
    largest = max(abs(d) for *_, x, d in _rows(runs) if "influenced_by" in x)
    assert abs(m["delta"]) == largest == abs(m["after"]["leaning"] - m["before"]["leaning"])
    run = next(r for r in runs if r["run_id"] == m["run_id"])
    turn = next(t for t in run["turns"] if t["turn_id"] == m["turn_id"])
    assert (turn["text"], turn["speaker_id"], turn["round"]) == (
        m["text"], m["speaker"]["resident_id"], m["round"])


def test_replay_without_any_influence(graph):
    d = load_csv(graph)
    d.t = {**d.t, "edges_PERSUADED": d.t["edges_PERSUADED"].iloc[:0]}
    assert replay(d, load_turns(d.report))["moment"] is None


def test_jury_subgraph(panels):
    run_id = panels["replay"]["moment"]["run_id"]
    g = panels[f"jury_subgraph_{run_id}"]
    ids = [n["id"] for n in g["nodes"]]
    assert len(ids) == len(set(ids))
    assert all(x["source"] in ids and x["target"] in ids for x in g["links"])
    labels = [n["label"] for n in g["nodes"]]
    assert (labels.count("Jury"), labels.count("Resident"), labels.count("Argument")) == (1, 12, 15)
    assert sum(x["type"] == "SHIFTED" for x in g["links"]) == 180


# files

def test_every_output_is_labelled_and_reproducible(graph, panels):
    out = graph / "outputs"
    files = {p.name: p.read_bytes() for p in out.glob("*.json")}
    assert set(files) == {f"{name}.json" for name in panels} and set(PANELS) <= set(panels)
    for content in files.values():
        data = json.loads(content)
        assert data["source"] == "pandas_fallback"
        assert data["runs"]["mock"] is True and data["runs"]["juries"] == 6
    analyse(graph)
    assert {p.name: p.read_bytes() for p in out.glob("*.json")} == files


def test_choosing_another_jury(graph, panels, capsys):
    assert main(["--graph", str(graph), "--run", "run-002"]) == 0
    assert [p.name for p in (graph / "outputs").glob("jury_subgraph_*")] == ["jury_subgraph_run-002.json"]
    with pytest.raises(ValueError, match="no jury"):
        main(["--graph", str(graph), "--run", "nope"])


def test_viewer_only_shows_matching_analysis(graph, panels):
    assert set(viewer_data(graph)["impact"]) == set(PANELS)
    path = graph / "outputs" / "gaps.json"
    original = path.read_text(encoding="utf-8")
    stale = json.loads(original)
    stale["runs"]["sha256"] = "other"
    try:
        path.write_text(json.dumps(stale), encoding="utf-8")
        assert viewer_data(graph)["impact"] is None
    finally:
        path.write_text(original, encoding="utf-8")
