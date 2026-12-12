# Loading the graph into TuringDB (Stage 3, not built yet)

**You only need this if you want to query the graph in TuringDB.** The viewer, the analysis and every graph work without it.

Nothing on this page has been run: TuringDB doesn't install on Windows, where the rest was built. The facts about TuringDB come from its docs for version 3.1, so check them as you go.

## 1. Check your machine

TuringDB 3.1 installs on:
- macOS 15 or later on Apple silicon (M1 or newer)
- Linux with glibc 2.35 or later, such as Ubuntu 22.04 (x86_64 or arm64)

It needs Python 3.10–3.14; this repo needs 3.11 or later. There is no Windows version, and that includes the Python client.

## 2. Build the graph file

```bash
uv sync
uv run python -m graph.run_all
```

This writes `data/storm_lake/graph/graph.jsonl` (28 MB, 61,568 lines), the file to load.

## 3. Install TuringDB

Add it as an optional extra, so `uv sync` keeps working for people on Windows:

```bash
uv add --optional turingdb "turingdb>=3.1; sys_platform != 'win32'"
uv sync --extra turingdb
```

## 4. Load it by hand first

TuringDB reads import files only from the `data` folder inside its working folder (`$HOME/.turing` by default):

```bash
mkdir -p ~/.turing/data
cp data/storm_lake/graph/graph.jsonl ~/.turing/data/
```

Then, in TuringDB:

```
LOAD JSONL 'graph.jsonl' AS jury
```

Make `jury` the active graph and check it:

```
CALL db.labels()
CALL db.edgeTypes()
```

You should see the labels, relationship types and counts in `data/storm_lake/graph/build_report.json`: 17,936 nodes and 43,632 relationships. If the import fails, the error names the line.

## 5. Write `graph/load.py`

`python -m graph.load [--graph jury]` should:

1. Open TuringDB in embedded mode, `TuringDB(type="embedded", data_dir=...)`. If the `TURINGDB_URL` environment variable is set, connect to that server instead.
2. Copy `graph.jsonl` into the working folder's `data/`, load it and make it active. If the name is already taken, replace it.
3. Compare the labels, relationship types and counts with `build_report.json`, and fail if they differ.

Then:

- **Add it to `graph/run_all.py`**, after the build. If TuringDB isn't installed, print a warning and carry on.
- **Let the analysis read from it.** Every calculation in `graph/analyse.py` takes a `Data` object, which `load_csv` makes from the CSVs. Write a `load_turingdb` that returns a `Data` with the same tables (listed in `TABLES`, same columns) and `source="turingdb"`, and fall back to `load_csv`. The calculations then need no changes, and each output file records which source it used.
- **Test that both sources give the same numbers.** Put the tests in `tests/test_graph_load.py`, starting with `pytest.importorskip("turingdb")` so they are skipped on Windows.

The full brief is Stage 3 of [GRAPH_TASK.md](../GRAPH_TASK.md).

## Where the TuringDB docs differ from GRAPH_TASK.md

From <https://docs.turingdb.ai/import_data/jsonl>:

- **A property name must have one type across the whole graph.** The brief doesn't mention this. `graph/build.py` checks it, so keep to it if you add properties.
- **Ids don't have to be consecutive.** The brief says they do. Ours are, so both are fine.
- **Lists are allowed as properties.** The brief says only single values are. We join lists with `;`, which also works.

## Queries to try

```cypher
// Which jurors were moved most by another juror?
MATCH (a:Resident)-[p:PERSUADED]->(b:Resident)
RETURN a.key, b.key, p.run_id, p.round, p.delta
ORDER BY p.delta DESC LIMIT 10

// How did one argument move each juror?
MATCH (a:Argument)-[s:SHIFTED]->(r:Resident)
WHERE a.key = 'D2'
RETURN r.key, r.party, s.run_id, s.delta
```
