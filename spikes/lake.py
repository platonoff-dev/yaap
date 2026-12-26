"""Run with uv run --with duckdb spikes/lake.py [isolated-postgres-container]."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import duckdb

start = time.perf_counter()


def lap(label):
    global start
    now = time.perf_counter()
    print(label, round((now - start) * 1000, 2), "ms")
    start = now


with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    rows = [
        (
            i // 100,
            i,
            json.dumps(
                {
                    "tool": "pytest",
                    "output": "x" * 512,
                    "status": "flaky" if i % 997 == 0 else "pass",
                }
            ),
        )
        for i in range(50000)
    ]
    db = sqlite3.connect(root / "lake.db")
    db.executescript("""
      PRAGMA journal_mode=WAL;
      CREATE TABLE events(run, seq INTEGER PRIMARY KEY, data);
      CREATE INDEX trace ON events(run, seq);
      CREATE VIRTUAL TABLE search USING fts5(data, content='events',content_rowid='seq');
      CREATE TRIGGER record AFTER INSERT ON events BEGIN
        INSERT INTO search(rowid,data) VALUES(new.seq,new.data);
      END;
    """)
    lap("setup")
    with db:
        db.executemany("INSERT INTO events VALUES(?,?,?)", rows)
    lap("sqlite insert with FTS")
    assert (
        len(db.execute("SELECT * FROM events WHERE run=9 ORDER BY seq").fetchall())
        == 100
    )
    lap("trace")
    assert (
        len(
            db.execute("SELECT rowid FROM search WHERE search MATCH 'flaky'").fetchall()
        )
        == 51
    )
    lap("FTS")
    assert (
        len(db.execute("SELECT seq FROM events WHERE data LIKE '%flaky%'").fetchall())
        == 51
    )
    lap("scan")
    db.close()
    lines = root / "lake.jsonl"
    with lines.open("w") as f:
        for run, seq, data in rows:
            f.write(f'{{"run":{run},"seq":{seq},"data":{data}}}\n')
    lap("JSONL write")
    con = duckdb.connect()
    con.execute(f"CREATE VIEW lake AS SELECT * FROM read_json_auto('{lines}')")
    assert con.execute(
        "SELECT count(*) FROM lake WHERE data.status='flaky'"
    ).fetchone() == (51,)
    lap("DuckDB JSONL incl schema")
    con.execute(f"COPY lake TO '{root}/lake.parquet' (FORMAT PARQUET)")
    lap("Parquet conversion")
    assert con.execute(
        f"SELECT count(*) FROM '{root}/lake.parquet' WHERE data.status='flaky'"
    ).fetchone() == (51,)
    lap("Parquet read")
    print({p.name: p.stat().st_size for p in root.iterdir()})
    if len(sys.argv) > 1:
        sql = (
            """\\timing
CREATE TEMP TABLE lake(run int, seq int primary key, data jsonb);
COPY lake FROM STDIN;
"""
            + "".join(f"{run}\t{seq}\t{data}\n" for run, seq, data in rows)
            + """\\.
CREATE INDEX ON lake(run,seq);
CREATE INDEX ON lake USING gin(to_tsvector('simple',data));
SELECT count(*) FROM lake WHERE to_tsvector('simple',data) @@ to_tsquery('simple','flaky');
SELECT count(*) FROM lake WHERE run=9;
"""
        )
        subprocess.run(
            [
                "docker",
                "exec",
                "-i",
                sys.argv[1],
                "psql",
                "-U",
                "postgres",
                "-v",
                "ON_ERROR_STOP=1",
            ],
            text=True,
            input=sql,
            check=True,
        )
