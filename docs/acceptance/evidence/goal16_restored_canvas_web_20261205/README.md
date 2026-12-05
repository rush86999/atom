# Restored Canvas through the web app

On `c5c59390d`, a fresh Chrome context visited the protected Canvas URL on a
served Next.js frontend, signed in through the canonical login flow and returned
to the exact Canvas. The normal API served the restored canvas ID and title.
Chrome displayed that title. The authenticated identity matched the restored
user and workspace.

The real backend used a byte-matched copy of the verified SQLite restore,
with outbound connections disabled. The original restored database hash was
rechecked after the browser run and remained identical. The backend and
frontend processes stopped after verification. The controlled run allowed
authentication writes and blocked other HTTP mutation requests. It did not
exercise Canvas writes, artifact bytes, vector recovery or PostgreSQL.

The retained local scratch world is identified by
`/private/tmp/atom-agent-cli/restored-canvas-chrome-world`. Raw browser logs
and synthetic sign-in material are excluded from this packet.
