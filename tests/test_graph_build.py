"""Graph files: ids, counts and deltas, and what is left out. Also the HTML viewer."""

import copy
import csv
import json
import re
from collections import Counter

import pytest

from graph.build import EDGE_TYPES, NODE_LABELS, Graph, build, default_out
from graph.mock_runs import generate_runs
from graph.run_all import run_all
from graph.viewer import TEMPLATE, render, viewer_data, write_viewer


@pytest.fixture(scope="module")
def runs():
    return generate_runs(3)


def _write(path, runs):
    path.write_text("".join(json.dumps(r) + "\n" for r in runs), encoding="utf-8")
    return path


def _csv(out, name):
    with open(out / f"{name}.csv", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _rows(run):
    return [m for j in run["jurors"] for m in j["measurements"]]


@pytest.fixture(scope="module")
def built(tmp_path_factory, runs):
    out = tmp_path_factory.mktemp("graph")
    report = build(_write(out / "runs.jsonl", runs), out)
    lines = [json.loads(x) for x in (out / "graph.jsonl").read_text(encoding="utf-8").splitlines()]
    nodes = [x for x in lines if x["type"] == "node"]
    edges = [x for x in lines if x["type"] == "relationship"]
    return out, report, nodes, edges


def test_ids_are_contiguous_and_endpoints_exist(built):
    _, _, nodes, edges = built
    assert [x["id"] for x in nodes] == [str(i) for i in range(len(nodes))]
    assert [x["id"] for x in edges] == [str(i) for i in range(len(edges))]
    ids = {x["id"] for x in nodes}
    assert all(e["start"]["id"] in ids and e["end"]["id"] in ids for e in edges)


def test_counts_match_the_runs(built, runs):
    out, report, nodes, edges = built
    rows = [m for r in runs for m in _rows(r)]
    n_q = sum("question" in m for m in rows)
    want_nodes = {"Resident": 12514, "Segment": 608, "Area": 4, "Case": 1, "Argument": 15, "Fact": 6,
                  "Evidence": 12, "Witness": 11, "Jury": 3, "Question": n_q}
    want_edges = {"PART_OF": 3, "LIVES_IN": 12514, "IN_SEGMENT": 12514, "HAS_ARGUMENT": 15,
                  "RELIES_ON": 32, "TRIED": 3, "SEATED_ON": 36, "LEANING": len(rows),
                  "SHIFTED": 3 * 12 * 15, "PERSUADED": sum("influenced_by" in m for m in rows),
                  "ASKED": n_q, "GAP_IN": n_q}
    assert Counter(x["labels"][0] for x in nodes) == want_nodes
    assert Counter(x["label"] for x in edges) == want_edges
    assert report["nodes"] == {"total": len(nodes), **want_nodes}
    assert report["edges"] == {"total": len(edges), **want_edges}
    assert report["skipped"] == {} and report["mock"] is True
    for name, want in [*((f"nodes_{k}", want_nodes[k]) for k in NODE_LABELS),
                       *((f"edges_{k}", want_edges[k]) for k in EDGE_TYPES)]:
        assert len(_csv(out, name)) == want


def test_turingdb_property_rules(built):
    """Scalars only, no nulls, and one type per property name across the graph."""
    types = {}
    for x in built[2] + built[3]:
        for name, value in x["properties"].items():
            assert type(value) in (str, int, float, bool)
            assert types.setdefault(name, type(value)) is type(value), name


def test_graph_rejects_mixed_property_types():
    g = Graph()
    g.node("Jury", "a", cost=0.5)
    with pytest.raises(TypeError, match="cost"):
        g.node("Jury", "b", cost=1)


@pytest.fixture
def hand_made(runs):
    """One run whose first juror has known leanings: gut 0, trial 10, arguments 15, 5, 25, 25..."""
    run = copy.deepcopy(next(r for r in runs if r["final_verdict"] == "hung"))
    rows = run["jurors"][0]["measurements"]
    for m, leaning in zip(rows, [0, 10, 15, 5, *[25] * len(rows)]):
        m["leaning"] = leaning
    return run


def _of(rows, run, key="end_key"):
    return [r for r in rows if r[key] == run["jurors"][0]["resident_id"]]


def test_hand_computed_deltas(tmp_path, hand_made):
    build(_write(tmp_path / "runs.jsonl", [hand_made]), tmp_path)
    shifted = _of(_csv(tmp_path, "edges_SHIFTED"), hand_made)
    # The first argument is compared with the trial reading, not the gut one.
    assert [int(e["delta"]) for e in shifted] == [5, -10, 20] + [0] * 12
    assert [e["start_key"] for e in shifted] == hand_made["argument_order"]
    [seat] = _of(_csv(tmp_path, "edges_SEATED_ON"), hand_made, "start_key")
    got = {k: int(seat[k]) for k in ("gut_leaning", "evidence_leaning", "trial_delta",
                                     "post_argument_leaning", "final_leaning", "deliberation_delta")}
    assert got == {"gut_leaning": 0, "evidence_leaning": 10, "trial_delta": 10,
                   "post_argument_leaning": 25, "final_leaning": 25, "deliberation_delta": 0}


def test_persuaded_points_at_the_speakers_turn(built, runs):
    turns = {(r["run_id"], t["turn_id"]): t for r in runs for t in r["turns"]}
    persuaded = _csv(built[0], "edges_PERSUADED")
    assert persuaded
    for e in persuaded:
        turn = turns[e["run_id"], e["turn_id"]]
        assert (turn["speaker_id"], str(turn["round"])) == (e["start_key"], e["round"])


@pytest.mark.parametrize("change", [
    {"valid": False, "error": "call failed"},  # marked by the engine
    {"leaning": 140},                          # bad but not marked
])
def test_invalid_rows_are_skipped_and_counted(tmp_path, hand_made, change):
    hand_made["jurors"][0]["measurements"][3].update(change)  # the second argument
    report = build(_write(tmp_path / "runs.jsonl", [hand_made]), tmp_path)
    # The next argument's delta would cover two arguments, so it is left out too.
    assert report["skipped"] == {"measurements_invalid": 1, "shifted_no_delta": 1}
    shifted = _of(_csv(tmp_path, "edges_SHIFTED"), hand_made)
    assert [int(e["pos"]) for e in shifted] == [1, *range(4, 16)]
    leaning = _of(_csv(tmp_path, "edges_LEANING"), hand_made, "start_key")
    assert "3" not in [e["step"] for e in leaning]
    assert next(e for e in leaning if e["step"] == "4")["delta"] == ""


def test_broken_and_repeated_runs_are_skipped(tmp_path, runs):
    broken = {k: v for k, v in runs[1].items() if k != "seed"}
    report = build(_write(tmp_path / "runs.jsonl", [runs[0], broken, runs[0]]), tmp_path)
    assert (report["runs_read"], report["runs_in_graph"]) == (3, 1)
    assert report["skipped"] == {"runs_broken_structure": 1, "runs_duplicate_id": 1}


def test_mock_and_real_stay_apart(tmp_path, runs):
    mixed = _write(tmp_path / "runs.jsonl", [runs[0], {**runs[1], "mock": False}])
    with pytest.raises(ValueError, match="mixes mock and real"):
        build(mixed, tmp_path)
    assert default_out(mock=True) != default_out(mock=False)


def test_build_is_deterministic(tmp_path, built, runs):
    build(_write(tmp_path / "runs.jsonl", runs), tmp_path)
    assert (tmp_path / "graph.jsonl").read_bytes() == (built[0] / "graph.jsonl").read_bytes()


# viewer

def test_viewer_matches_the_runs(built, runs):
    data = viewer_data(built[0])
    assert data["mock"] is True
    for got, run in zip(data["runs"], runs, strict=True):
        assert (got["id"], got["verdict"]) == (run["run_id"], run["final_verdict"])
        for juror, source in zip(got["jurors"], run["jurors"], strict=True):
            assert [r["l"] for r in juror["rows"]] == [m["leaning"] for m in source["measurements"]]
        # Every arrow agrees with the reading of the juror it points at.
        by_id = {j["id"]: j for j in got["jurors"]}
        assert all(by_id[to]["rows"][step]["d"] == delta for step, _, to, delta, _ in got["arrows"])
        assert all(t is None or t in got["turns"] for *_, t in got["arrows"])


def test_viewer_escapes_juror_text(built):
    data = viewer_data(built[0])
    data["caseTitle"] = "</script><script>alert(1)</script>"
    assert "</script><script>alert" not in render(data)


def test_viewer_refuses_changed_runs(tmp_path, runs):
    path = _write(tmp_path / "runs.jsonl", runs[:1])
    build(path, tmp_path)
    write_viewer(tmp_path)
    _write(path, runs[:2])
    with pytest.raises(ValueError, match="build"):
        write_viewer(tmp_path)


def test_line_endings_do_not_change_the_fingerprint(tmp_path, runs):
    # git checks files out with CRLF on Windows and LF elsewhere.
    path = _write(tmp_path / "runs.jsonl", runs[:1])
    path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
    build(path, tmp_path)
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    write_viewer(tmp_path)


def test_every_graph_has_a_place_on_the_page():
    page = TEMPLATE.read_text(encoding="utf-8")
    listed = page[page.index("const GRAPHS = {"):]
    listed = re.findall(r'^  "?([a-z-]+)"?: \{ view:', listed[:listed.index("};")], re.M)
    assert len(listed) == 10
    assert sorted(listed) == sorted(re.findall(r'data-graph="([a-z-]+)"', page))


def test_run_all_makes_everything(tmp_path, runs):
    folder = run_all(_write(tmp_path / "runs.jsonl", runs), tmp_path / "out")
    assert folder == tmp_path / "out"
    page = (folder / "viewer.html").read_text(encoding="utf-8")
    assert '"impact":{' in page and (folder / "outputs" / "replay.json").exists()
