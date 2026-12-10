"""Critical Relate contracts, exercised against real stores."""

from concurrent.futures import ThreadPoolExecutor

import pytest
import relate


def test_single_writer_lock(tmp_path):
    conn = relate.connect(str(tmp_path / "store"))
    try:
        with pytest.raises(relate.OperationalError, match="(?i)lock"):
            relate.connect(str(tmp_path / "store"))
    finally:
        conn.close()


def test_thread_binding(tmp_path):
    conn = relate.connect(str(tmp_path / "store"))
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(conn.execute, "RETURN 1")
            with pytest.raises(relate.ProgrammingError, match="(?i)thread"):
                future.result()
    finally:
        conn.close()


def test_classify_does_not_execute():
    conn = relate.connect(":memory:")
    try:
        assert conn.classify("CREATE (:Probe)").query_type == "w"
        assert conn.classify("MATCH (n) RETURN n").query_type == "r"
        assert conn.classify("MATCH (n) SET n.x = 1 RETURN n").query_type == "rw"
        assert (
            conn.classify("CREATE CONSTRAINT FOR (p:Person) REQUIRE p.id IS UNIQUE").query_type
            == "s"
        )
        assert conn.execute("MATCH (n:Probe) RETURN count(n) AS n").fetchall()[0].data()["n"] == 0
    finally:
        conn.close()


def test_transaction_bookmark_and_rollback():
    conn = relate.connect(":memory:")
    try:
        conn.autocommit = False
        conn.execute("CREATE (:Probe {id: 1})")
        bookmark = conn.commit()
        assert isinstance(bookmark, str) and bookmark.startswith("relate:")
        conn.execute("CREATE (:Probe {id: 2})")
        conn.rollback()
        assert conn.execute("MATCH (n:Probe) RETURN count(n) AS n").fetchall()[0].data()["n"] == 1
    finally:
        conn.close()


def test_unique_constraint():
    conn = relate.connect(":memory:")
    try:
        conn.execute("CREATE CONSTRAINT FOR (p:Person) REQUIRE p.id IS UNIQUE")
        conn.execute("CREATE (:Person {id: 'same'})")
        with pytest.raises(relate.IntegrityError):
            conn.execute("CREATE (:Person {id: 'same'})")
    finally:
        conn.close()
