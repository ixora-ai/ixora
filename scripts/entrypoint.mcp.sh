#!/bin/sh
set -e
if [ -n "$IBMI_AUTH_PRIVATE_KEY_B64" ]; then
    mkdir -p /secrets
    echo "$IBMI_AUTH_PRIVATE_KEY_B64" | base64 -d > /secrets/private.pem
    echo "$IBMI_AUTH_PUBLIC_KEY_B64" | base64 -d > /secrets/public.pem
    chmod 600 /secrets/private.pem
    chmod 644 /secrets/public.pem
    echo "[entrypoint] RSA keys decoded to /secrets/"
fi
exec "$@"
