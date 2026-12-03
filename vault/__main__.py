"""Vault operations for operators.

    python -m vault generate-key   print a new key (one key-file line)
    python -m vault status         active key, key ids, secrets per key id
    python -m vault rotate         re-encrypt every secret under the active key

``status`` and ``rotate`` run inside the API container (they use its database
settings and ``IXORA_VAULT_KEY_FILE``). The vault audit records ``rotate``'s
actor as ``container-exec``.
"""

from __future__ import annotations

import argparse
import sys

from auth.audit import CONTAINER_EXEC
from vault.errors import VaultError
from vault.keyring import generate_key


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m vault", description=__doc__)
    parser.add_argument("command", choices=["generate-key", "status", "rotate"])
    args = parser.parse_args(argv)

    if args.command == "generate-key":
        print(generate_key())
        return 0

    from vault.boot import get_vault

    try:
        vault = get_vault()
        if args.command == "rotate":
            count = vault.rotate(actor=CONTAINER_EXEC)
            print(f"Re-encrypted {count} secret(s)")
            return 0
        status = vault.status()
    except VaultError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"active key  {status.active_key_id}")
    print(f"key ids     {', '.join(status.key_ids)}")
    print(f"secrets     {status.secrets}")
    for key, count in sorted(status.rows_by_key_id.items()):
        print(f"  {key}  {count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
