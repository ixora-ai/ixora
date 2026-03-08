#!/bin/sh
set -e
echo "[entrypoint] Starting entrypoint script" >&2
if [ -n "$IBMI_AUTH_PRIVATE_KEY_B64" ]; then
    # Use /tmp/secrets since container may run as non-root
    SECRETS_DIR=/tmp/secrets
    mkdir -p "$SECRETS_DIR"
    echo "$IBMI_AUTH_PRIVATE_KEY_B64" | base64 -d > "$SECRETS_DIR/private.pem"
    echo "$IBMI_AUTH_PUBLIC_KEY_B64" | base64 -d > "$SECRETS_DIR/public.pem"
    chmod 600 "$SECRETS_DIR/private.pem"
    chmod 644 "$SECRETS_DIR/public.pem"

    # Update env vars to point at the decoded files
    export IBMI_AUTH_PRIVATE_KEY_PATH="$SECRETS_DIR/private.pem"
    export IBMI_AUTH_PUBLIC_KEY_PATH="$SECRETS_DIR/public.pem"

    echo "[entrypoint] RSA keys decoded to $SECRETS_DIR/" >&2
else
    echo "[entrypoint] No IBMI_AUTH_PRIVATE_KEY_B64 set, skipping key decode" >&2
fi
exec "$@"
