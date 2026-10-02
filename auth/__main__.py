"""Auth operations for operators, run inside the API container.

    python -m auth invite <name> --role <role> [--expires-in-hours 72]

<role> is any existing role: admin, member, or one an admin created. For a new
name, creates an invited user with that role. For an existing name,
sets the role, re-enables the user, and issues a new code: an invite code if
they never signed in, otherwise a reset code. Either way the user redeems it
with ``ixora instances add … --invite <code>`` or under "Have an invite code?"
on the UI sign-in page. It is also the lockout recovery: container access
already means control of the database and the vault key.

The code is printed once on stdout; the message goes to stderr.
"""

from __future__ import annotations

import argparse
import logging
import sys

from auth.principals import INVITE_HOURS, get_principal_service


def _hours(value: str) -> int:
    hours = int(value)
    if not 1 <= hours <= 720:
        raise argparse.ArgumentTypeError("must be 1-720")
    return hours


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m auth",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    invite = commands.add_parser("invite", help="invite a user, or recover one")
    invite.add_argument("name")
    invite.add_argument("--role", required=True, help="an existing role")
    invite.add_argument("--expires-in-hours", type=_hours, default=INVITE_HOURS)
    args = parser.parse_args(argv)
    # agno's role engine logs each decision at INFO through agno's stdout
    # handler, and the role checks in recover() would land on stdout ahead of
    # the code. The API quiets this logger too (app/factory.py).
    logging.getLogger("agno.authz.engine").setLevel(logging.WARNING)

    try:
        issued = get_principal_service().recover(
            args.name, args.role, hours=args.expires_in_hours
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    what = "Invited" if issued.purpose == "invite" else "New reset code for"
    print(
        f"{what} {issued.name} ({issued.role}). One-time code, expires "
        f"{issued.expires_at:%Y-%m-%d %H:%M} UTC ({args.expires_in_hours} h):",
        file=sys.stderr,
    )
    print(issued.code)
    print(
        "Redeem it with: ixora instances add … --invite <code>   "
        '(or "Have an invite code?" in the UI)',
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
