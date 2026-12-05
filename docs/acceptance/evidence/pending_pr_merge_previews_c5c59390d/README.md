# Local merge previews against current main

Both checks use main `c5c59390d` and the exact submitted PR head. The cases
ran on separate detached checkouts of the resulting merge trees.

| PR | Head | Preview tree | Python 3.11 |
| --- | --- | --- | --- |
| [#1205](https://github.com/rush86999/atom/pull/1205) | `971dacdd2` | `ab273d302da262e7a02307b4c36ec52f4404a1ce` | 728 passed |
| [#1212](https://github.com/rush86999/atom/pull/1212) | `36d655837` | `c5973d4b509e0e0b8663e110b68ab0310a2562b0` | 12 passed |

The quote preview changes a source revision fixture and enrolls its test file
in CI. Its selection was `test_assignment_quote.py` and
`test_ci_backend_lane_contract.py`. The artifact preview changes the download
route and its tests. Its selection was `test_office_path_launch_anchor.py`.
Both invocations used fresh SQLite files, disabled the local pytest-randomly
and rerun plugins, and ran each selected test once.

Reproduce the tree with `git merge-tree --write-tree --merge-base=<merge-base>
<main> <head>`. Check out the result in a scratch location and run the
listed tests from the backend directory. Hosted checks and a fresh main
identity check remain required before merge.

## Verified download temporary files

Five additional tests passed on the same #1212 preview and Python 3.11.
They exercise the ASGI response lifecycle with an 8 MiB synthetic artifact.
Temporary verification snapshots are removed after a full response, a
successful byte range, an unsatisfiable byte range, and a simulated transport
close during either a full or a partial response. The original artifact is
preserved. Successful responses match the expected bytes.

Run [the lifecycle probe](test_snapshot_lifetime.py) from the preview's
backend directory with the repository on `PYTHONPATH`, the local network guard
enabled, and an isolated pytest temporary directory. The control simulates
the ASGI send failure directly. Concurrent download capacity and temporary
disk use under production load remain unmeasured.
