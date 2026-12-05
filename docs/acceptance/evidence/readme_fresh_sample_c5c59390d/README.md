# First-use sample and local document indexing

The sample was run on app source `c5c59390d` against two independently
bootstrapped SQLite databases on loopback. The verification used installed
Python 3.11 dependencies, the checked-in sample CSV, and the real
`make sample` command with a scratch port. It did not repeat dependency
installation or start the browser frontend.

In the first run, an empty embedding cache and denied network egress caused
the document upload to return HTTP 500. The backend recorded a FastEmbed
model-fetch failure. The admin sign-in and lesson writes had succeeded before
the upload failed.

The default public BAAI/bge-small-en-v1.5 files were fetched into a dedicated
cache without an account or API key. The second run used a fresh database,
the populated cache and explicit offline mode. The documented sum was
232990.00, and the authenticated DOCX download matched the recorded digest.
See the [captured result](proof.json).

[The README correction](https://github.com/rush86999/atom/pull/1214) distinguishes
this one-time embedding prerequisite from cloud or generative model access.
No live provider was called and no customer data or credentials were used.
