#!/bin/sh
# Generate the self-signed server certificate for the bundled PostgreSQL
# service. Runs once before postgres starts and reuses existing material, so a
# restart or upgrade never rotates the certificate under a running backend.
#
# There is deliberately no CA infrastructure: clients keep the production
# sslmode=require policy (encryption without chain verification), so the
# server only needs a self-signed certificate and key.
set -eu

tls_dir="${TLS_DIR:-/var/lib/postgresql/tls}"

if [ -s "$tls_dir/server.crt" ] && [ -s "$tls_dir/server.key" ]; then
    echo "PostgreSQL TLS material already exists in $tls_dir; leaving it unchanged."
    exit 0
fi

# The one-shot image must provide the openssl CLI (postgres:15 does; the
# Alpine server image does not). Fail loudly instead of installing at runtime.
if ! command -v openssl >/dev/null 2>&1; then
    echo "ERROR: openssl CLI is required to generate the PostgreSQL TLS certificate." >&2
    exit 1
fi

umask 077
mkdir -p "$tls_dir"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# Subject and SANs cover the Compose service DNS name and localhost (the
# container healthcheck). sslmode=require does not verify them today, but they
# make the certificate usable if a deployment later switches to a verifying
# mode and trusts this certificate.
cat > "$work/server.cnf" <<'EOF'
[req]
distinguished_name = dn
prompt = no
[dn]
CN = postgres
[server]
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = DNS:postgres,DNS:localhost,IP:127.0.0.1
EOF

openssl req -new -newkey rsa:2048 -nodes -sha256 \
    -keyout "$work/server.key" -out "$work/server.csr" -config "$work/server.cnf"
openssl x509 -req -in "$work/server.csr" -signkey "$work/server.key" \
    -days 825 -sha256 -extfile "$work/server.cnf" -extensions server \
    -out "$work/server.crt"

# The server runs postgres:15-alpine, whose postgres user is UID/GID 70.
# PostgreSQL refuses a key file that is not owned by its user or is readable by
# anyone else, so install the public certificate 0644 and the key 0600.
install -m 0644 -o 70 -g 70 "$work/server.crt" "$tls_dir/server.crt"
install -m 0600 -o 70 -g 70 "$work/server.key" "$tls_dir/server.key"

echo "Generated PostgreSQL server certificate in $tls_dir."
