#!/usr/bin/env python3
"""
Register IBM i Connection
=========================

Register an IBM i system connection and test it in one step.
Returns the connection ID for use with the Ixora API.

Usage:
    # Minimal — prompts for password
    uv run python scripts/register_connection.py \\
        --host my-ibmi.example.com --user MYUSER

    # Full — all args inline
    uv run python scripts/register_connection.py \\
        --host my-ibmi.example.com --user MYUSER --password MYPASS \\
        --token ixr_abc123 --name "Production LPAR"

    # Custom API URL
    uv run python scripts/register_connection.py \\
        --url http://my-server:8000 \\
        --host my-ibmi.example.com --user MYUSER

    # Use environment variables instead of flags
    IXORA_API_TOKEN=ixr_abc123 uv run python scripts/register_connection.py \\
        --host my-ibmi.example.com --user MYUSER

Environment variables:
    IXORA_API_URL     Base URL (default: http://localhost:8000)
    IXORA_API_TOKEN   Bearer token (API key)
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import urllib.error
import urllib.request


def api_request(
    url: str,
    token: str,
    method: str = "GET",
    data: dict | None = None,
) -> tuple[int, dict]:
    """Make an API request. Uses stdlib only — no extra dependencies."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    body = json.dumps(data).encode() if data else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req) as resp:  # noqa: S310
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode())
        except Exception:
            detail = {"detail": e.reason}
        return e.code, detail


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Register an IBM i system connection with Ixora",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  %(prog)s --host myibmi.com --user QSECOFR\n"
            "  %(prog)s --host myibmi.com --user DEV01 --password secret --name Dev\n"
            "  %(prog)s --host myibmi.com --user QSECOFR --token ixr_abc123\n"
        ),
    )
    parser.add_argument(
        "--host",
        required=True,
        help="IBM i hostname or IP address",
    )
    parser.add_argument(
        "--user",
        required=True,
        help="IBM i user profile",
    )
    parser.add_argument(
        "--password",
        default=None,
        help="IBM i password (omit to be prompted securely)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8076,
        help="Mapepire port (default: 8076)",
    )
    parser.add_argument(
        "--name",
        default=None,
        help="Connection name (default: USER@HOST)",
    )
    parser.add_argument(
        "--url",
        default=None,
        help="Ixora API base URL (default: $IXORA_API_URL or http://localhost:8000)",
    )
    parser.add_argument(
        "--token",
        default=None,
        help="API bearer token (default: $IXORA_API_TOKEN)",
    )
    parser.add_argument(
        "--default",
        action="store_true",
        help="Set as the default connection",
    )
    parser.add_argument(
        "--skip-test",
        action="store_true",
        help="Skip connection test after registering",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="output_json",
        help="Output raw JSON response",
    )
    args = parser.parse_args()

    # Resolve API URL
    api_url = (
        args.url or os.environ.get("IXORA_API_URL", "http://localhost:8000")
    ).rstrip("/")

    # Resolve token
    token = args.token or os.environ.get("IXORA_API_TOKEN", "")
    if not token:
        print("Error: No API token provided.", file=sys.stderr)
        print(
            "  Use --token FLAG or set IXORA_API_TOKEN environment variable.",
            file=sys.stderr,
        )
        sys.exit(1)

    # Resolve password (prompt if not provided)
    password = args.password
    if password is None:
        password = getpass.getpass(f"Password for {args.user}@{args.host}: ")
        if not password:
            print("Error: Password is required.", file=sys.stderr)
            sys.exit(1)

    # Connection name
    conn_name = args.name or f"{args.user}@{args.host}"

    # Register the connection
    payload = {
        "name": conn_name,
        "host": args.host,
        "port": args.port,
        "user": args.user,
        "password": password,
        "is_default": args.default,
    }

    status, body = api_request(
        f"{api_url}/auth/connections", token, method="POST", data=payload
    )

    if status == 409:
        print(f"Connection '{conn_name}' already exists.", file=sys.stderr)
        # Try to find the existing connection
        list_status, list_body = api_request(f"{api_url}/auth/connections", token)
        if list_status == 200:
            for conn in list_body:
                if conn.get("name") == conn_name:
                    body = conn
                    status = 200
                    print(f"Using existing connection: {conn['id']}")
                    break
        if status == 409:
            sys.exit(1)
    elif status != 201:
        print(f"Error creating connection: {body.get('detail', body)}", file=sys.stderr)
        sys.exit(1)

    connection_id = body.get("id", "unknown")

    if args.output_json and args.skip_test:
        print(json.dumps(body, indent=2, default=str))
        return

    if not args.skip_test:
        print(f"Connection registered: {connection_id}")
        print(f"Testing connection to {args.host}...")

        test_status, test_body = api_request(
            f"{api_url}/auth/connections/{connection_id}/test",
            token,
            method="POST",
        )

        if test_status == 200 and test_body.get("success"):
            print("Connection test: OK")
        else:
            msg = test_body.get("message", test_body.get("detail", "Unknown error"))
            print(f"Connection test: FAILED — {msg}", file=sys.stderr)
            print(
                "The connection was registered but could not authenticate.",
                file=sys.stderr,
            )
            print(
                "Check your credentials and ensure the MCP server is configured for auth.",
                file=sys.stderr,
            )
            sys.exit(1)

    if args.output_json:
        print(json.dumps(body, indent=2, default=str))
    else:
        print()
        print(f"  Connection ID:  {connection_id}")
        print(f"  Name:           {conn_name}")
        print(f"  Host:           {args.host}:{args.port}")
        print(f"  User:           {args.user}")
        print(f"  Default:        {body.get('is_default', args.default)}")
        print()
        print("Your agents will now use this connection for IBM i access.")
        if not body.get("is_default"):
            print()
            print("To make this the default connection:")
            print(
                f"  curl -X PUT {api_url}/auth/connections/{connection_id}/default \\"
            )
            print(f'    -H "Authorization: Bearer {token[:16]}..."')


if __name__ == "__main__":
    main()
