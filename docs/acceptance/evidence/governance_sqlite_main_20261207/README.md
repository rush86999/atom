# Local SQLite governance decision latency

Source `2dab9c71f9d18c6b527a980044f9f8e943cdbcfc`, Python 3.11.16 on
macOS 26.5.2. The Python interpreter reported x86_64. The workload alternates
a workflow creation decision for a seeded Autonomous agent and a Student
agent. It uses the real registry lookup and budget entry point against one
synthetic tenant with a budget. Each call checks its expected decision.

| ORM session | Samples | Median | P95 | P99 |
| --- | ---: | ---: | ---: | ---: |
| Fresh per decision | 500 | 2.713 ms | 2.841 ms | 3.100 ms |
| Reused after 100 warm-up calls | 2,000 | 2.645 ms | 2.797 ms | 3.069 ms |

[Raw samples and source](result.json) are retained alongside the [script](measure.py).
From a checkout of the stated source with backend dependencies available,
run from `backend/`. Use a new scratch directory and an isolated synthetic
signing key for the process.

```sh
scratch_dir=$(mktemp -d)
SECRET_KEY=$(python -c 'import secrets; print(secrets.token_hex(48))') \
DATABASE_URL="sqlite:///$scratch_dir/default.db" PYTHONPATH="$PWD" \
python /path/to/measure.py "$scratch_dir/result.json"
```

A fresh ORM session uses the same running process and underlying database.
Cold process startup, HTTP transport, enrolled task-profile checks,
PostgreSQL, and concurrent workloads require separate measurements. An initial
fixture lacking a tenant produced fallback warnings and was excluded.
