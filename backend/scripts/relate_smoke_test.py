"""Exercise Relate contracts independently; retain all stores for inspection."""

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import relate

ROOT = Path(__file__).resolve().parents[2]
STORE = (
    ROOT
    / ".scratch"
    / "codex"
    / "smoke"
    / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + "-" + uuid.uuid4().hex)
)
STORE.mkdir(parents=True)
os.environ["RELATE_SNAPSHOT_FORMAT"] = "json"
failures = []


class ProbeUnavailable(Exception):
    """A behavior cannot be exercised through the available store interfaces."""


def check(name, function):
    try:
        detail = function()
        print(f"PASS {name}" + (f": {detail}" if detail is not None else ""), flush=True)
    except ProbeUnavailable as exc:
        print(f"SKIP {name}: {exc}", flush=True)
    except Exception as exc:  # noqa: BLE001 - keep running independent probes after failures
        failures.append(name)
        print(f"FAIL {name}: {type(exc).__name__}: {exc}", flush=True)


def expect_error(function, error_type, match=None):
    try:
        function()
    except error_type as exc:
        if match:
            assert match.lower() in str(exc).lower(), str(exc)
        return exc
    raise AssertionError(f"expected {error_type.__name__}, no error raised")


def memory_probe(query, expected=None, params=None):
    conn = relate.connect(":memory:")
    try:
        result = conn.execute(query, params or {}).fetchall()
        if expected is not None:
            assert result[0].data() == expected, result
        return result
    finally:
        conn.close()


def modes():
    for name in (":memory:", str(STORE / "modes-dir"), str(STORE / "modes.rl")):
        conn = relate.connect(name)
        conn.execute("CREATE (:Mode {id: 1})")
        conn.close()
    assert (STORE / "modes-dir" / "manifest.json").exists()
    assert (STORE / "modes-dir" / "graph.json").exists()
    manifest = json.loads((STORE / "modes-dir" / "manifest.json").read_text(encoding="utf-8"))
    assert "json" in json.dumps(manifest).lower(), manifest
    return f"manifest={manifest}"


def transactions():
    conn = relate.connect(":memory:")
    try:
        conn.autocommit = False
        empty = conn.commit()
        assert empty is None, empty
        conn.execute("CREATE (:T {id: 1})")
        bookmark = conn.commit()
        assert isinstance(bookmark, str) and bookmark.startswith("relate:"), bookmark
        conn.execute("CREATE (:T {id: 2})")
        conn.rollback()
        assert conn.execute("MATCH (n:T) RETURN count(n) AS n").fetchall()[0].data()["n"] == 1
        return f"write={bookmark!r}, empty={empty!r}"
    finally:
        conn.close()


def poison():
    conn = relate.connect(":memory:")
    try:
        conn.execute("CREATE CONSTRAINT FOR (p:P) REQUIRE p.id IS UNIQUE")
        conn.execute("CREATE (:P {id: 1})")
        conn.autocommit = False
        error = expect_error(lambda: conn.execute("CREATE (:P {id: 1})"), relate.IntegrityError)
        poisoned = expect_error(lambda: conn.execute("RETURN 1"), Exception)
        conn.rollback()
        conn.execute("RETURN 1").fetchall()
        return f"constraint={type(error).__name__}, poisoned={type(poisoned).__name__}: {poisoned}"
    finally:
        conn.close()


def writer_lock():
    path = str(STORE / "writer")
    conn = relate.connect(path)
    try:
        exc = expect_error(lambda: relate.connect(path), relate.OperationalError, "lock")
        return f"{type(exc).__name__}: {exc}"
    finally:
        conn.close()


def wrong_thread():
    assert relate.threadsafety == 1, relate.threadsafety
    conn = relate.connect(":memory:")
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            exc = expect_error(lambda: pool.submit(conn.execute, "RETURN 1").result(), Exception)
        assert isinstance(exc, relate.ProgrammingError), type(exc)
        assert exc.kind == "WrongThread", exc.kind
        return f"{type(exc).__name__}: {exc}; attributes={getattr(exc, '__dict__', {})}"
    finally:
        conn.close()


def readonly(name):
    path = str(STORE / name)
    writer = relate.connect(path)
    reader = None
    try:
        writer.execute("CREATE (:T {id: 1})")
        reader = relate.connect(path, read_only=True)
        before = reader.execute("MATCH (n:T) RETURN count(n) AS n").fetchall()[0].data()["n"]
        writer.execute("CREATE (:T {id: 2})")
        after = reader.execute("MATCH (n:T) RETURN count(n) AS n").fetchall()[0].data()["n"]
        assert (before, after) == (1, 1), (before, after)
        reader.close()
        reader = relate.connect(path, read_only=True)
        refreshed = reader.execute("MATCH (n:T) RETURN count(n) AS n").fetchall()[0].data()["n"]
        assert refreshed == 2, refreshed
        return f"before={before}, after={after}, reopened={refreshed}"
    finally:
        if reader:
            reader.close()
        writer.close()


def readonly_file_lock():
    path = str(STORE / "readonly.rl")
    writer = relate.connect(path)
    try:
        writer.execute("CREATE (:T {id: 1})")
        error = expect_error(
            lambda: relate.connect(path, read_only=True), relate.OperationalError, "storage locked"
        )
        return f"{type(error).__name__}: {error}"
    finally:
        writer.close()


def classify():
    conn = relate.connect(":memory:")
    try:
        types = {
            q: conn.classify(q).query_type
            for q in (
                "RETURN 1",
                "CREATE (:Probe)",
                "MATCH (n) SET n.x = 1 RETURN n",
                "CREATE CONSTRAINT FOR (p:Person) REQUIRE p.id IS UNIQUE",
            )
        }
        assert list(types.values()) == ["r", "w", "rw", "s"], types
        assert conn.execute("MATCH (n) RETURN count(n) AS n").fetchall()[0].data()["n"] == 0
        return repr(types)
    finally:
        conn.close()


def paths():
    conn = relate.connect(":memory:")
    try:
        conn.execute("CREATE (:N {id: 1})-[:A]->(:N {id: 2})-[:B]->(:N {id: 3})")
        rows = conn.execute(
            "MATCH (:N {id: 1})-[:A|B*1..3]->(n) RETURN n.id AS id ORDER BY id"
        ).fetchall()
        assert [r.data()["id"] for r in rows] == [2, 3]
    finally:
        conn.close()


def vectors():
    conn = relate.connect(":memory:")
    try:
        conn.execute(
            "CREATE VECTOR INDEX title IF NOT EXISTS FOR (c:Commitment) ON (c.emb) "
            "WITH [c.owner_id] OPTIONS {indexConfig: {`vector.dimensions`: 3, "
            "`vector.similarity_function`: 'cosine'}}"
        )
        conn.execute(
            "CREATE (c:Commitment {owner_id: 'sarah'})-[:FOR]->(:Person {name: 'Sarah'}) "
            "SET c.emb = vector($v, 3, FLOAT32)",
            {"v": [1.0, 0.0, 0.0]},
        )
        conn.execute(
            "CREATE (c:Commitment {owner_id: 'dev', kind: 'meeting'})"
            "-[:FOR]->(:Person {name: 'Dev'}) SET c.emb = vector($v, 3, FLOAT32)",
            {"v": [1.0, 0.0, 0.0]},
        )
        rows = conn.execute(
            "MATCH (c:Commitment) SEARCH c IN (VECTOR INDEX title FOR $q "
            "WHERE c.owner_id = 'sarah' LIMIT 3) SCORE AS score "
            "MATCH (c)-[:FOR]->(p) RETURN p.name AS name, score",
            {"q": [1.0, 0.0, 0.0]},
        ).fetchall()
        assert [r.data()["name"] for r in rows] == ["Sarah"], rows
        no_limit = expect_error(
            lambda: conn.execute(
                "MATCH (c:Commitment) SEARCH c IN (VECTOR INDEX title FOR $q) "
                "SCORE AS score RETURN c",
                {"q": [1.0, 0.0, 0.0]},
            ).fetchall(),
            relate.Error,
        )
        unlisted = expect_error(
            lambda: conn.execute(
                "MATCH (c:Commitment) SEARCH c IN (VECTOR INDEX title FOR $q "
                "WHERE c.kind = 'meeting' LIMIT 3) SCORE AS score RETURN c",
                {"q": [1.0, 0.0, 0.0]},
            ).fetchall(),
            relate.Error,
        )
        print(
            f"Vector rejections: no LIMIT={type(no_limit).__name__}: {no_limit}; "
            f"unlisted filter={type(unlisted).__name__}: {unlisted}"
        )
        return repr(rows[0].data())
    finally:
        conn.close()


def viz():
    from relate.viz import render_html, to_visualization_graph

    conn = relate.connect(":memory:")
    try:
        conn.execute("CREATE (:Person {name: 'Sarah'})-[:KNOWS]->(:Person {name: 'Dev'})")
        graph = to_visualization_graph(conn.execute("MATCH p=()-[]->() RETURN p"))
        html = render_html(graph)
        content = getattr(html, "data", html)
        assert "<html" in str(content).lower(), str(content)[:200]
    finally:
        conn.close()


def database():
    db = relate.Database(str(STORE / "database"))
    try:
        db.execute("CREATE (:Person)-[:KNOWS]->(:Person)")
        values = (db.labels(), db.relationship_types(), db.node_count(), db.memory_usage())
        db.set_statement_timeout(1000)
        assert db.statement_timeout() == 1000, db.statement_timeout()
        assert "Person" in values[0] and "KNOWS" in values[1] and values[2] == 2, values
        return repr(values)
    finally:
        db.close()


def close_checkpoint():
    path = STORE / "close"
    conn = relate.connect(str(path))
    conn.execute("CREATE (:T {id: 1})")
    conn.autocommit = False
    conn.execute("CREATE (:T {id: 2})")
    conn.close()
    assert (path / "graph.json").exists()
    conn = relate.connect(str(path))
    try:
        assert conn.execute("MATCH (n:T) RETURN count(n) AS n").fetchall()[0].data()["n"] == 1
    finally:
        conn.close()


def conflict():
    # The documented single-writer restriction prevents two concurrent writers here.
    path = str(STORE / "conflict")
    conn = relate.connect(path)
    try:
        conn.autocommit = False
        conn.execute("CREATE (:T {id: 1})")
        exc = expect_error(lambda: relate.connect(path), relate.OperationalError, "storage locked")
        detail = f"second connection: {type(exc).__name__}: {exc}"
    finally:
        conn.close()
    db = relate.Database(str(STORE / "native-conflict"))
    try:
        db.begin_transaction()
        try:
            native_exc = expect_error(
                db.begin_transaction, relate.RelateNativeError, "already in a transaction"
            )
            detail += (
                f"; overlapping native transactions: {type(native_exc).__name__}: {native_exc}"
            )
        finally:
            db.rollback_transaction()
    finally:
        db.close()
    raise ProbeUnavailable(f"not reachable under the single-writer lock; {detail}")


def find_cli():
    configured = os.environ.get("RELATE_CLI")
    if configured:
        return configured
    local = ROOT / ".tools" / "relate" / "relate.exe"
    return str(local) if local.is_file() else shutil.which("relate")


def cli_checks(cli):
    help_text = subprocess.run(
        [cli, "--help"], capture_output=True, text=True, check=True, timeout=15
    ).stdout
    context = subprocess.run(
        [cli, "agent-context"], capture_output=True, text=True, check=True, timeout=15
    ).stdout
    assert "--database" in help_text and "query" in context.lower()
    path = STORE / "cli"
    writer = relate.connect(str(path))
    try:
        writer.execute("CREATE (:CliProbe {name: 'initial-probe'})")
        result = subprocess.run(
            [
                cli,
                "--database",
                str(path),
                "--read-only=live",
                "-c",
                "MATCH (n:CliProbe) RETURN n.name AS name",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        assert "initial-probe" in result.stdout, result.stdout
    finally:
        writer.close()


def mcp_checks(cli):
    path = STORE / "mcp"
    writer = relate.connect(str(path))
    process = None
    try:
        writer.execute("CREATE (:McpProbe {name: 'before-update'})")
        process = subprocess.Popen(
            [cli, "serve", "--mcp", "stdio", "--database", str(path), "--read-only=live"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        messages = queue.Queue()

        def read_lines():
            for line in process.stdout:
                messages.put(line)
            messages.put(None)

        threading.Thread(target=read_lines, daemon=True).start()

        def request(number, method, params):
            payload = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}
            process.stdin.write(json.dumps(payload) + "\n")
            process.stdin.flush()
            deadline = time.monotonic() + 10
            while True:
                line = messages.get(timeout=max(0.01, deadline - time.monotonic()))
                if line is None:
                    raise AssertionError(f"MCP exited before response to {method}")
                response = json.loads(line)
                if response.get("id") == number:
                    assert "error" not in response, response
                    return response["result"]

        init = request(
            1,
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "wegotchu-smoke", "version": "1"},
            },
        )
        assert "protocolVersion" in init, init
        process.stdin.write(
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
        )
        process.stdin.flush()
        listing = request(2, "tools/list", {})
        tools = {tool["name"]: tool for tool in listing["tools"]}
        assert {"read_cypher", "get_schema"} <= tools.keys(), tools.keys()
        assert "write_cypher" not in tools, tools.keys()
        schema = request(3, "tools/call", {"name": "get_schema", "arguments": {}})
        assert not schema.get("isError"), schema
        query_props = tools["read_cypher"]["inputSchema"]["properties"]
        query_key = next(
            (name for name in ("query", "cypher", "statement") if name in query_props), None
        )
        assert query_key, query_props

        def read(number):
            response = request(
                number,
                "tools/call",
                {
                    "name": "read_cypher",
                    "arguments": {
                        query_key: "MATCH (n:McpProbe) RETURN n.name AS name ORDER BY name"
                    },
                },
            )
            assert not response.get("isError"), response
            return json.dumps(response)

        assert "before-update" in read(4)
        writer.execute("CREATE (:McpProbe {name: 'after-update'})")
        deadline = time.monotonic() + 5
        number = 5
        while True:
            result = read(number)
            if "after-update" in result:
                break
            assert time.monotonic() < deadline, result
            number += 1
            time.sleep(0.1)
    finally:
        if process:
            process.stdin.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)
        writer.close()


def main():
    check("connect modes and JSON snapshot", modes)
    check(
        "params, fetchall and Record.data",
        lambda: memory_probe("RETURN $value AS v", {"v": 42}, {"value": 42}),
    )
    check("transactions bookmark and rollback", transactions)
    check("constraint and poisoned transaction", poison)
    check("single writer lock", writer_lock)
    check("thread binding", wrong_thread)
    check("directory read-only snapshot", lambda: readonly("readonly-dir"))
    check("single-file read-only writer lock", readonly_file_lock)
    check("classify without execution", classify)
    check("variable-length paths", paths)
    check(
        "datetime and duration.between minutes",
        lambda: memory_probe(
            "RETURN duration.between(datetime('2026-12-15T15:00:00'), datetime('2026-12-15T17:00:00')).minutes AS minutes",
            {"minutes": 120},
        ),
    )
    check(
        "date and duration.inDays days",
        lambda: memory_probe(
            "RETURN duration.inDays(date('2026-12-01'), date('2026-12-15')).days AS days",
            {"days": 14},
        ),
    )
    check(
        "overlap predicate",
        lambda: memory_probe(
            "RETURN datetime('2026-12-15T15:00:00') < datetime('2026-12-15T18:00:00') AND datetime('2026-12-15T16:00:00') < datetime('2026-12-15T17:00:00') AS overlaps",
            {"overlaps": True},
        ),
    )
    check("vector search and traversal", vectors)
    check("visualization HTML", viz)
    check("Database introspection and timeout", database)
    check("close rolls back and checkpoints", close_checkpoint)
    check("write conflict", conflict)
    cli = find_cli()
    if cli is None:
        print("SKIP cli: relate CLI not installed", flush=True)
    else:
        check("CLI help, agent-context and live read", lambda: cli_checks(cli))
        check("MCP tools and live update", lambda: mcp_checks(cli))
    print(f"Stores: {STORE}")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
