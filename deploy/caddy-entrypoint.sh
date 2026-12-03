#!/bin/sh
set -eu

# Caddy refuses to parse `email {$ACME_EMAIL}` when ACME_EMAIL is empty (#233).
# Prepend the global email block only when a non-whitespace ACME_EMAIL is set.
CADDYFILE="${CADDYFILE_PATH:-/etc/caddy/Caddyfile}"
CONFIG="$CADDYFILE"
TRIMMED_EMAIL=$(printf '%s' "${ACME_EMAIL:-}" | tr -d '[:space:]')
if [ -n "$TRIMMED_EMAIL" ]; then
    CONFIG="/tmp/Caddyfile"
    {
        printf '{\n\temail {$ACME_EMAIL}\n}\n\n'
        cat "$CADDYFILE"
    } > "$CONFIG"
fi

exec caddy run --config "$CONFIG" --adapter caddyfile
