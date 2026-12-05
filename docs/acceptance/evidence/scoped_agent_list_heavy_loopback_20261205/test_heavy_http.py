import concurrent.futures
import json
import math
import os
import socket
import statistics
import threading
import time
from pathlib import Path

import httpx
import uvicorn

from core.database import get_db
from core.models import AgentRegistry

from tests.integration.performance.test_api_latency_benchmarks import scoped_agent_benchmark


def test_concurrent_scoped_agent_list(scoped_agent_benchmark):
    fixture, _, visible = scoped_agent_benchmark
    session = fixture.app.dependency_overrides[get_db]()
    try:
        db = next(session)
        db.query(AgentRegistry).update(
            {AgentRegistry.configuration: {"synthetic_context": "0123456789abcdef" * 4096}},
            synchronize_session=False)
        db.commit()
    finally:
        session.close()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(
            fixture.app, lifespan="off", access_log=False, log_level="warning",
        ))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(.02)
            assert server.started
            with httpx.Client(base_url=address, trust_env=False, timeout=10) as client:
                def read(_):
                    started = time.perf_counter()
                    response = client.get("/api/agents/")
                    delta = (time.perf_counter() - started) * 1000
                    assert response.status_code == 200, response.text
                    rows = response.json()["data"]
                    assert {item["id"] for item in rows} == visible
                    assert all(set(item) == {"id", "name", "description", "status",
                                              "last_run", "category"} for item in rows)
                    return delta

                results = []
                for workers in (1, 4, 8):
                    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                        list(pool.map(read, range(8)))
                        start = time.perf_counter()
                        samples = sorted(pool.map(read, range(96)))
                        throughput = len(samples) / (time.perf_counter() - start)
                    results.append({
                        "clients": workers, "requests": len(samples),
                        "median_ms": round(statistics.median(samples), 2),
                        "p95_ms": round(samples[math.ceil(len(samples) * .95) - 1], 2),
                        "max_ms": round(samples[-1], 2),
                        "requests_per_second": round(throughput, 2),
                    })
                Path(os.environ["ATOM_LOAD_PROOF"]).write_text(json.dumps(results, indent=2) + "\n")
        finally:
            server.should_exit = True
            thread.join(12)
            assert not thread.is_alive()
