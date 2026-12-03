# Workspace vector-store recovery

The hosted restore job passed at source `db3d73f813cbafa41f5ad7bb96efab55b025b1ca`. The proof uses PostgreSQL 15.20 and a synthetic document in one isolated workspace. The upload and search go through the public Documents API. The embedding call returns controlled vectors.

The job stopped the source API, copied and checked seven LanceDB files, and moved the original workspace directory out of the search path. An authenticated search returned zero results after SQL recovery alone. After restoring the LanceDB files and checking their manifest, two fresh API processes found the original document with the same identifier and content. Each rejected unauthenticated search with HTTP 401. The source and restored SQL snapshots agreed on the 383 compared tables.

This qualifies the tested logical SQL and workspace file recovery path. Production volumes, point-in-time recovery, concurrent workers, and embedding quality remain outside this run.

- [Hosted job](https://github.com/rush86999/atom/actions/runs/47121361118/job/144305952434)
- [Proof artifact](https://github.com/rush86999/atom/actions/runs/47121361118/artifacts/15730984309)

## Canvas-bound Office file recovery

The predecessor `a1a34e39ff7c9ba7b9c4d389dffff2e906ac751e` passed a separate hosted run using a synthetic DOCX. After the original file was quarantined, the authenticated read returned HTTP 404 with only the SQL data restored. After the file was restored, two fresh API processes each returned the exact 1,137 bytes to the authorized caller and HTTP 401 to an unauthenticated caller. The two probes ran separately against their recorded sources.

- [Hosted Office restore run](https://github.com/rush86999/atom/actions/runs/47120240513)
