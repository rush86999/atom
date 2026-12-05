# Dual-app frontend API forwarding

[PR #1217](https://github.com/rush86999/atom/pull/1217) adds a hosted assertion
that compares Atom's public product-profile endpoint directly and through the
frontend proxy.

On source `5fbfca0c2`, the [loopback probe](smoke.py) served the real Next.js
frontend and Atom's actual product-profile router. Direct and proxied HTTP
responses matched. The build-facing public API address used an unused port
while the frontend server used the real internal backend address. The probe
allowed the frontend to reach only the internal endpoint.

The first argument is the pinned frontend checkout with installed dependencies.
The second is a backend checkout with identical backend sources. The probe
starts and stops both processes in a private scratch directory on macOS.
The frontend ran in development mode. Docker Desktop did not start, so
the hosted image build and container smoke test remain separate checks.
