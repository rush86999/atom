# DOCKER DEPLOYMENT

> **Status**: Template - Content needed
> **Last Updated**: 2025-11-10

## Overview

This documentation is currently being organized. Content will be added soon.

## TODO

- [ ] Add comprehensive content
- [ ] Include examples and use cases
- [ ] Add troubleshooting information
- [ ] Include best practices

## Quick Start

Content coming soon...

## Detailed Guide

Content coming soon...

## Troubleshooting

Content coming soon...

---

**Need Help?** Check the main [documentation index](../README.md) for more resources.

**Found an Issue?** Help us improve by contributing to the documentation.

## Personal Edition wheel startup

The source-built wheel supports the `atom-os` console command. Build it from
the repository root with `python -m pip wheel --no-deps -w dist ./backend`,
then install the resulting wheel into a dedicated Python 3.11 environment.
Run `atom-os --version` to verify the executable. For a local startup check,
run `atom-os start --host 127.0.0.1 --port 8000` and request
`http://127.0.0.1:8000/alive`. The command uses the current environment and
working directory for application configuration. Run it outside the source
checkout to verify installation independently.

The [clean Linux wheel qualification](https://github.com/rush86999/atom/actions/runs/47408719618)
installed only declared dependencies in a new environment, checked the
installed command, observed HTTP 200, and verified graceful shutdown. It
used scratch SQLite and loopback networking with no configured live
providers. Docker Compose remains the documented path for an operator
deployment with persistent volumes.
