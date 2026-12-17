import asyncio
import json
import subprocess
from pathlib import Path

import pytest
import relate
from backend.app.graph.actor import ReadOnlyViolation, StoreActor

ROOT = Path(__file__).resolve().parents[2]
PYTHON = ROOT / "backend/.venv/Scripts/python.exe"


@pytest.fixture(scope="module")
def demo_data_dir(tmp_path_factory):
    from backend.app.tools.judgekit import demo_data

    directory = tmp_path_factory.mktemp("judgekit") / "data"
    run_id = asyncio.run(demo_data(directory))
    return directory, run_id


def test_demo_data_builds_and_refuses_existing(demo_data_dir):
    from backend.app.tools.judgekit import demo_data

    directory, run_id = demo_data_dir
    assert run_id
    for suffix in [
        "household",
        "private/sarah",
        "private/william",
        "private/ellie",
        "private/emma",
    ]:
        assert (directory / suffix / "graph.json").is_file()
    before = (directory / "household/graph.json").read_bytes()
    with pytest.raises(FileExistsError, match="data"):
        asyncio.run(demo_data(directory))
    assert (directory / "household/graph.json").read_bytes() == before


def test_explore_queries_and_their_graphs_return_rows(demo_data_dir):
    directory, _run_id = demo_data_dir

    async def scenario():
        actor = StoreActor(directory / "household", read_only=True)
        try:
            files = sorted((ROOT / "queries/explore").glob("*.cypher"))
            assert len(files) == 7
            graphs = sorted((ROOT / "queries/explore/graph").glob("*.cypher"))
            # Every table preset except the family graph (already a graph) has a drawable companion.
            assert {g.name for g in graphs} == {f.name for f in files} - {"household_graph.cypher"}
            for file in files + graphs:
                rows = await actor.read(file.read_text("utf-8"), {"run_id": None})
                assert rows, file.name
        finally:
            await actor.close()

    asyncio.run(scenario())


def test_ledger_counts_the_cover_the_last_run_applied(demo_data_dir):
    directory, run_id = demo_data_dir

    async def scenario():
        actor = StoreActor(directory / "household", read_only=True)
        try:
            applied = await actor.read(
                "MATCH (a:Person)-[c:COVERED_FOR {run_id: $run_id}]->(:Person) RETURN a.name AS name, count(c) AS n",
                {"run_id": run_id},
            )
            ledger = await actor.read((ROOT / "queries/explore/ledger.cypher").read_text("utf-8"))
            drawn = await actor.read(
                (ROOT / "queries/explore/graph/ledger.cypher").read_text("utf-8")
            )
        finally:
            await actor.close()
        assert applied, "the demo run applied a plan, so someone covered"
        covers = {row["person"]: row["covers"] for row in ledger}
        for row in applied:
            assert covers[row["name"]] >= row["n"], row["name"]
        assert sum(covers.values()) == len(drawn)

    asyncio.run(scenario())


def test_query_table_and_write_guard(demo_data_dir, tmp_path, capsys):
    from backend.app.tools.judgekit import query

    directory, _run_id = demo_data_dir
    good = tmp_path / "good.cypher"
    good.write_text("MATCH (p:Person) RETURN p.name AS name ORDER BY name", encoding="utf-8")
    rows = asyncio.run(query(directory, good))
    assert len(rows) == 5
    output = capsys.readouterr().out
    assert "name" in output and "Sarah" in output
    bad = tmp_path / "bad.cypher"
    bad.write_text("CREATE (:Forbidden)", encoding="utf-8")
    before = (directory / "household/graph.json").read_bytes()
    with pytest.raises(ReadOnlyViolation):
        asyncio.run(query(directory, bad))
    result = subprocess.run(
        [str(PYTHON), "tasks.py", "query", f"Q={bad}", f"DIR={directory}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert (directory / "household/graph.json").read_bytes() == before


def test_viz_names_and_no_overwrite(demo_data_dir, tmp_path):
    from backend.app.tools.judgekit import viz

    directory, _ = demo_data_dir
    target = tmp_path / "household.html"
    asyncio.run(viz(directory, target))
    html = target.read_text("utf-8")
    for name in ["Sarah", "William", "Ellie", "Emma", "Sophie"]:
        assert name in html
    with pytest.raises(FileExistsError):
        asyncio.run(viz(directory, target))
    assert target.read_text("utf-8") == html


def test_export_readable_and_no_overwrite(demo_data_dir, tmp_path):
    from backend.app.tools.judgekit import export

    directory, _ = demo_data_dir
    target = tmp_path / "snapshot.rl"
    asyncio.run(export(directory, target))
    conn = relate.connect(str(target), read_only=True)
    try:
        assert conn.execute("MATCH (p:Person) RETURN count(p) AS n").fetchall()[0]["n"] == 5
        assert (
            conn.execute("MATCH (p:Plan {applied:true}) RETURN count(p) AS n").fetchall()[0]["n"]
            == 1
        )
    finally:
        conn.close()
    before = target.read_bytes()
    with pytest.raises(FileExistsError):
        asyncio.run(export(directory, target))
    assert target.read_bytes() == before


def test_checkpoint_current_and_missing_dir(demo_data_dir, tmp_path, capsys):
    from backend.app.tools.judgekit import checkpoint

    directory, _ = demo_data_dir
    asyncio.run(checkpoint(directory))
    output = capsys.readouterr().out
    assert "household" in output and "private" in output
    graph = (directory / "household/graph.json").read_text("utf-8")
    assert "16:30" in graph
    assert all(json.loads(p.read_text("utf-8")) for p in directory.glob("**/graph.json"))
    # Checkpoint must release every writer lock, so each store can be reopened.
    for path in [directory / "household", *sorted((directory / "private").iterdir())]:
        actor = StoreActor(path)
        try:
            asyncio.run(actor.start())
        finally:
            asyncio.run(actor.close())
    with pytest.raises(FileNotFoundError):
        asyncio.run(checkpoint(tmp_path / "missing"))


def test_mcp_config():
    config = json.loads((ROOT / ".mcp.json").read_text("utf-8"))
    args = config["mcpServers"]["wegotchu-household"]["args"]
    assert "--read-only=live" in args and "relate-data/household" in args


def test_demo_data_links_graph_to_baseline(demo_data_dir):
    directory, run_id = demo_data_dir

    async def scenario():
        actor = StoreActor(directory / "household", read_only=True)
        try:
            return await actor.read(
                "MATCH (g:Run {id: $id})-[:COMPARED_WITH]->(b:Run) "
                "RETURN g.mode AS graph_mode, b.mode AS baseline_mode",
                {"id": run_id},
            )
        finally:
            await actor.close()

    assert asyncio.run(scenario()) == [{"graph_mode": "graph", "baseline_mode": "baseline"}]


def test_demo_data_plan_end_states(demo_data_dir):
    directory, run_id = demo_data_dir

    async def scenario():
        actor = StoreActor(directory / "household", read_only=True)
        try:
            applied = await actor.read("MATCH (p:Plan) WHERE p.applied = true RETURN p.id AS id")
            others = await actor.read(
                "MATCH (:Run {id: $id})-[:PROPOSED]->(p:Plan) "
                "WHERE coalesce(p.applied, false) = false "
                "RETURN p.id AS id, p.superseded_by AS superseded_by",
                {"id": run_id},
            )
            breakdowns = await actor.read(
                "MATCH (p:Plan) WHERE p.score_breakdown_json IS NOT NULL "
                "RETURN p.score_breakdown_json AS raw"
            )
            return applied, others, breakdowns
        finally:
            await actor.close()

    applied, others, breakdowns = asyncio.run(scenario())
    assert len(applied) == 1
    assert others, "graph run should propose more than the applied plan"
    assert all(row["superseded_by"] == applied[0]["id"] for row in others)
    assert breakdowns
    for row in breakdowns:
        parsed = json.loads(row["raw"])
        assert "terms" in parsed
        keys = parsed["terms"].keys()
        assert "move" not in keys and "drop" not in keys
