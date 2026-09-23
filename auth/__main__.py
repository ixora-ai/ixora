"""Auth operations for operators, run inside the API container.

    python -m auth mint-admin [--name admin]   print a new admin token, once

The token does not expire; revoke it with ``DELETE /auth/tokens/{id}``. The
ixora CLI does not need this: it registers its own admin token at install
(``IXORA_ADMIN_TOKEN_SHA256``).
"""

from __future__ import annotations

import argparse
import sys

from auth.principals import BOOTSTRAP_ADMIN, get_principal_service


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m auth",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("command", choices=["mint-admin"])
    parser.add_argument(
        "--name", default=BOOTSTRAP_ADMIN, help="admin principal (default: admin)"
    )
    args = parser.parse_args(argv)

    try:
        issued = get_principal_service().issue_token(
            args.name, role="admin", label="mint-admin", expires_in_days=None
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(
        f"Admin token for {issued.user} ({issued.prefix}…). It is shown once and "
        "does not expire:",
        file=sys.stderr,
    )
    print(issued.token)
    return 0


if __name__ == "__main__":
    sys.exit(main())
