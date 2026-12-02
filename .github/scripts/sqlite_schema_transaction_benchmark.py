"""Hosted-only full-ORM-schema DDL timing; no production fixture changes.

Basis: https://docs.sqlalchemy.org/en/20/dialects/sqlite.html
Legacy sqlite3/aiosqlite DDL may autocommit each CREATE without explicit BEGIN.
Never disable durability, reuse schema/data, or omit a registered table.
"""
from __future__ import annotations
import asyncio
from collections import Counter
import json
import os
from pathlib import Path
import platform
import sqlite3
import statistics
import subprocess
import time

assert os.environ.get("GITHUB_ACTIONS") == "true", "Hosted runner required; no laptop database creation"
assert os.environ.get("TESTING") == "1"
root = Path(os.environ["RUNNER_TEMP"]).resolve() / "sqlite-schema-benchmark"
root.mkdir(mode=0o700, exist_ok=False)
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
import sqlalchemy
import core.models
import tests.test_workflow_event_reservation  # same fixture import neighborhood, no test invocation
from core.database import Base


def snapshot(path):
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
        schema = db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name,tbl_name,sql").fetchall()
        tables = [row[1] for row in schema if row[0] == "table"]
        counts = {}
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            counts[table] = db.execute("SELECT count(*) FROM " + quoted).fetchone()[0]
        pragmas = {name: db.execute("PRAGMA " + name).fetchone()[0]
                   for name in ("journal_mode", "synchronous", "foreign_keys")}
    assert all(value == 0 for value in counts.values()), counts
    return {"schema": schema, "row_counts": counts, "pragmas": pragmas}


async def trial(number, explicit):
    path = root / (str(number) + ("-explicit.sqlite" if explicit else "-legacy.sqlite"))
    engine = create_async_engine("sqlite+aiosqlite:///" + str(path),
                                 connect_args={"timeout": 30}, poolclass=NullPool)
    trace = []
    start = time.perf_counter()
    try:
        async with engine.begin() as conn:
            raw = await conn.get_raw_connection()
            driver = raw.driver_connection
            await driver.set_trace_callback(lambda sql: trace.append(sql.split(None, 1)[0].upper() if sql.strip() else ""))
            before = driver.in_transaction
            if explicit:
                await conn.exec_driver_sql("BEGIN")
            await conn.run_sync(Base.metadata.create_all)
            after_ddl = driver.in_transaction
        elapsed = time.perf_counter() - start
    finally:
        await engine.dispose()
    state = snapshot(path)
    (root / (str(number) + "-schema.json")).write_text(json.dumps(state, indent=2) + "\n")
    return {"number": number, "explicit_begin": explicit, "seconds": elapsed,
            "before_in_transaction": before, "after_ddl_in_transaction": after_ddl,
            "statement_counts": dict(Counter(trace)), "tables": len(state["row_counts"]),
            "empty_tables": all(value == 0 for value in state["row_counts"].values()),
            "state": state}


async def main():
    rows = []
    for number, explicit in enumerate((False, True, True, False, False, True), 1):
        row = await trial(number, explicit)
        rows.append(row)
        print(json.dumps({k:v for k,v in row.items() if k != "state"}), flush=True)
        (root / "PARTIAL.json").write_text(json.dumps([{k:v for k,v in x.items() if k != "state"} for x in rows], indent=2) + "\n")
    reference = rows[0]["state"]
    assert all(x["state"] == reference for x in rows), "Logical schema/data/pragmas differ"
    assert all(not x["before_in_transaction"] for x in rows)
    assert all(x["after_ddl_in_transaction"] is x["explicit_begin"] for x in rows)
    a = [x["seconds"] for x in rows if not x["explicit_begin"]]
    b = [x["seconds"] for x in rows if x["explicit_begin"]]
    result = {"source": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
              "python": platform.python_version(), "sqlalchemy": sqlalchemy.__version__,
              "sqlite": sqlite3.sqlite_version, "samples_per_mode": 3,
              "ordered_samples": [{k:v for k,v in x.items() if k != "state"} for x in rows],
              "all_logical_schema_rows_pragmas_equal": True,
              "legacy_median_seconds": statistics.median(a),
              "explicit_median_seconds": statistics.median(b),
              "median_ratio_legacy_over_explicit": statistics.median(a)/statistics.median(b),
              "limits": ["all tables registered by core.models plus event fixture import neighborhood; no changed fixture or affected suite yet",
                         "not app latency/throughput, migration, real workload or goal closure",
                         "runner DBs ephemeral; only schema/measurements/logs retained"],
              "production_changes": False, "app_complete": False}
    (root / "RESULT.json").write_text(json.dumps(result, indent=2) + "\n")

asyncio.run(main())
