# Results graph

Turns the jury runs into a knowledge graph, analyses it, and shows the results in one HTML page.

## See the results

Open [`data/storm_lake/graph/viewer.html`](../data/storm_lake/graph/viewer.html) in a browser. It works offline and needs no install. GitHub shows only its source code, so clone or download it first.

The page has two views. Choose one at the top:

| View | Use it to |
|---|---|
| **One jury: the story** | Follow 12 jurors step by step and see who changed whose mind |
| **All juries: the impact** | See what moves jurors on average, and which jurors it moves |

One jury is an example, not a finding. The two views can disagree: in `demo-0001`, "Circling the house" moved jurors 20 points towards guilty, but across all 20 juries it moves them 11 points towards not guilty.

### Main graphs

**Deliberation simulator** (`viewer.html#graph=deliberation`): who moved whom, and what they said.

![Deliberation simulator](../data/storm_lake/graph/images/deliberation.png)

**Which arguments move jurors** (`viewer.html#graph=arguments`): average shift per argument, with its 95% range.

![Which arguments move jurors](../data/storm_lake/graph/images/arguments.png)

**Compare jurors** (`viewer.html#graph=groups`): the same by age, party, community or education.

![Compare jurors](../data/storm_lake/graph/images/groups.png)

### Every graph on its own

Click a graph's name at the top of the page, or add its link to the end of `viewer.html`:

| Graph | View | Link | Data |
|---|---|---|---|
| ★ Deliberation simulator | One jury | `#graph=deliberation` | `edges_PERSUADED.csv`, `edges_SHIFTED.csv`, `edges_LEANING.csv` |
| Leanings over time | One jury | `#graph=leanings` | `edges_LEANING.csv` |
| Arguments in this jury | One jury | `#graph=jury-arguments` | `edges_SHIFTED.csv` |
| Table of every leaning | One jury | `#graph=table` | `edges_LEANING.csv` |
| ★ Which arguments move jurors | All juries | `#graph=arguments` | `outputs/argument_ranking.json` |
| ★ Compare jurors | All juries | `#graph=groups` | `outputs/segment_shift.json`, `outputs/trial_effect.json` |
| Verdicts | All juries | `#graph=verdicts` | `outputs/verdicts.json`, `outputs/trial_effect.json` |
| Biggest change of mind | All juries | `#graph=change-of-mind` | `outputs/replay.json` |
| What jurors ask | All juries | `#graph=questions` | `outputs/gaps.json` |
| Who changes minds | All juries | `#graph=persuasion` | `outputs/persuasion.json` |

Optional extras: `&jury=demo-0006`, `&step=17` (one-jury graphs), `&by=party` (or `age_band`, `community`, `educ`), and `&embed=1` to show the graph without the page header, for slides or an iframe. For example: `viewer.html#graph=groups&by=party&embed=1`.

## Rebuild everything

From the repo root, with [uv](https://docs.astral.sh/uv/) installed:

```bash
uv sync
uv run python -m graph.run_all
```

This reads `data/storm_lake/results/runs.jsonl` and takes under a minute. Run it again whenever that file changes. The same runs always give the same files. It needs no API key and no TuringDB.

**You need to run this once after cloning** if you want the graph itself (`graph.jsonl` and the CSVs): they are 40 MB, so they are not in git.

## Where everything is

Code, in `graph/`:

| File | Does |
|---|---|
| `run_all.py` | Runs the next three in order |
| `build.py` | `runs.jsonl` + residents + case → graph files |
| `analyse.py` | Graph files → one JSON file per graph, across all juries |
| `viewer.py`, `viewer_template.html` | Graph files + analysis → `viewer.html` |
| `validate.py` | Checks a runs file against [RESULTS_SCHEMA.md](../RESULTS_SCHEMA.md) |
| `mock_runs.py` | Makes free, made-up runs for testing |
| `TURINGDB.md` | How to load the graph into TuringDB (not built yet) |

Tests are in `tests/test_graph_*.py`; run them with `uv run pytest`.

Data, in `data/storm_lake/`:

| Path | What it is | In git |
|---|---|---|
| `results/runs.jsonl` | Input: the 20 real jury runs | yes |
| `processed/`, `case/` | Input: residents, areas, segments and the case | yes |
| `graph/viewer.html` | The page with every graph | yes |
| `graph/outputs/*.json` | Analysis results, for the dashboard | yes |
| `graph/images/*.png` | Screenshots of the main graphs | yes |
| `graph/build_report.json` | Counts, skipped rows and input fingerprints | yes |
| `graph/graph.jsonl` | **The whole database**, in TuringDB's import format | no, rebuild it |
| `graph/nodes_*.csv`, `graph/edges_*.csv` | The whole database as tables | no, rebuild it |
| `results/mock/`, `graph/mock/` | Made-up runs and their graph | no |

`outputs/jury_subgraph_<run>.json` holds one jury as `{nodes, links}` for a front-end graph view. For another jury: `uv run python -m graph.analyse --run demo-0006`.

## What's in the graph

17,936 nodes and 43,632 relationships from 20 juries.

```
(Resident)-[:SEATED_ON]->(Jury)-[:TRIED]->(Case)-[:HAS_ARGUMENT]->(Argument)
(Argument)-[:SHIFTED {delta}]->(Resident)          how far an argument moved a juror
(Resident)-[:PERSUADED {delta, round}]->(Resident) a juror named who moved them
(Resident)-[:LEANING {step, leaning}]->(Jury)      a juror's position at every step
(Resident)-[:ASKED]->(Question)-[:GAP_IN]->(Argument | Fact | Evidence)
(Argument)-[:RELIES_ON]->(Fact | Evidence | Witness)
(Resident)-[:LIVES_IN]->(Area)   (Resident)-[:IN_SEGMENT]->(Segment)
```

## Read the numbers with care

- Jurors are simulated, not real people.
- **Scores are noisy.** Jurors rate each argument without seeing their previous score, so some of every shift is chance. The ranges allow for this; single juries don't.
- **Ranges resample whole juries**, because jurors in one room influence each other. A range that crosses zero means we can't tell which way the argument pushes.
- **Groups are leads, not findings.** There are 210 argument and group combinations, so some look clear by luck.
- **"Persuaded by" is the juror's own account**, and covers only 158 of the 485 changes in deliberation.

## Mock data

```bash
uv run python -m graph.mock_runs
uv run python -m graph.run_all --runs data/storm_lake/results/mock/runs.jsonl
```

This writes to `graph/mock/`, separate from the real results, and the page is marked MOCK DATA.
