#!/usr/bin/env python3
"""
Setup Multi-User IBM i Authentication
======================================

One-command setup for multi-user IBM i auth: generates the credential
encryption key and a master API key, updates .env, and prints next steps.

Usage:
    uv run setup-auth
    uv run setup-auth --env-file .env.production
    uv run setup-auth --railway          # Output Railway CLI commands
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"


def generate_fernet_key() -> str:
    """Generate a Fernet encryption key for credential storage."""
    from cryptography.fernet import Fernet

    return Fernet.generate_key().decode()


def generate_master_api_key() -> str:
    """Generate a master API key with the ixr_ prefix."""
    import secrets

    return f"ixr_{secrets.token_urlsafe(32)}"


def read_env_file(env_file: Path) -> dict[str, str]:
    """Read existing .env file into a dict (preserving order is not critical)."""
    env: dict[str, str] = {}
    if not env_file.exists():
        return env
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            key, _, value = line.partition("=")
            env[key.strip()] = value.strip()
    return env


def update_env_file(
    env_file: Path,
    updates: dict[str, str],
) -> list[str]:
    """Update .env file with new values. Returns list of keys that were set."""
    existing = read_env_file(env_file)
    changed: list[str] = []

    # Read existing content to preserve comments and structure
    if env_file.exists():
        content = env_file.read_text()
    else:
        content = ""

    for key, value in updates.items():
        if key in existing and existing[key] == value:
            continue  # Already set correctly

        # Try to uncomment or update existing line
        import re

        # Match both commented and uncommented versions
        pattern = rf"^[#\s]*{re.escape(key)}\s*=.*$"
        replacement = f"{key}={value}"

        new_content, count = re.subn(
            pattern, replacement, content, count=1, flags=re.MULTILINE
        )
        if count > 0:
            content = new_content
        else:
            # Key not found at all — append it
            if not content.endswith("\n"):
                content += "\n"
            content += f"{replacement}\n"

        changed.append(key)

    if changed:
        env_file.write_text(content)

    return changed


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Setup multi-user IBM i authentication for Ixora",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV_FILE,
        help="Path to .env file (default: .env)",
    )
    parser.add_argument(
        "--skip-env",
        action="store_true",
        help="Skip updating .env file (just generate keys and print values)",
    )
    parser.add_argument(
        "--railway",
        action="store_true",
        help="Output Railway CLI commands for deployment",
    )
    args = parser.parse_args()

    env_file: Path = args.env_file

    print("=" * 60)
    print("Ixora Multi-User IBM i Auth Setup")
    print("=" * 60)
    print()

    # 1. Fernet encryption key
    print("[1/2] Fernet Encryption Key (credential storage)")
    try:
        encryption_key = generate_fernet_key()
        print(f"  Generated: {encryption_key[:20]}...")
    except ImportError:
        print("  ERROR: 'cryptography' package not installed.")
        print("  Run: uv pip install cryptography")
        sys.exit(1)
    print()

    # 2. Master API key
    print("[2/2] Master API Key")
    existing_env = read_env_file(env_file)
    if existing_env.get("AUTH_MASTER_KEY"):
        master_key = existing_env["AUTH_MASTER_KEY"]
        print(f"  Using existing: {master_key[:16]}...")
    else:
        master_key = generate_master_api_key()
        print(f"  Generated: {master_key[:16]}...")
    print()

    # Build env updates
    env_updates = {
        "AUTH_ENABLED": "true",
        "AUTH_MASTER_KEY": master_key,
        "MCP_AUTH_MODE": "ibmi",
        "AUTH_ENCRYPTION_KEY": encryption_key,
    }

    # Only set encryption key if not already set
    if existing_env.get("AUTH_ENCRYPTION_KEY"):
        print("  AUTH_ENCRYPTION_KEY already set — keeping existing value.")
        del env_updates["AUTH_ENCRYPTION_KEY"]
        encryption_key = existing_env["AUTH_ENCRYPTION_KEY"]

    if args.skip_env:
        print("Skipping .env update (--skip-env).")
        print()
        print("Add these to your .env manually:")
        for k, v in env_updates.items():
            print(f"  {k}={v}")
    else:
        if not env_file.exists():
            # Copy example.env as base
            example = PROJECT_ROOT / "example.env"
            if example.exists():
                import shutil

                shutil.copy(example, env_file)
                print(f"  Created {env_file} from example.env")

        changed = update_env_file(env_file, env_updates)
        if changed:
            print(f"  Updated {env_file}:")
            for k in changed:
                display = env_updates[k]
                if k in ("AUTH_MASTER_KEY", "AUTH_ENCRYPTION_KEY"):
                    display = display[:20] + "..."
                print(f"    {k}={display}")
        else:
            print(f"  {env_file} already up to date.")

    print()
    print("=" * 60)
    print("Setup complete!")
    print("=" * 60)

    if args.railway:
        print()
        print("=" * 60)
        print("Railway Deployment Commands")
        print("=" * 60)
        print()
        print("── API Server (ixora) ──")
        print()
        print("  railway variables --set \\")
        print('    "AUTH_ENABLED=true" \\')
        print(f'    "AUTH_MASTER_KEY={master_key}" \\')
        print('    "MCP_AUTH_MODE=ibmi" \\')
        print(f'    "AUTH_ENCRYPTION_KEY={encryption_key}" \\')
        print("    --service ixora")
        print()
        print("── Redeploy ──")
        print()
        print("  ./scripts/railway_redeploy.sh api")
        print()
    else:
        print()
        print("Next steps:")
        print()
        print("  1. Start services:")
        print("     docker compose up -d --build")
        print()
        print("  2. Register your first IBM i connection:")
        print("     uv run connections create \\")
        print('         --name "my-system" \\')
        print("         --host YOUR_IBMI_HOST \\")
        print("         --user YOUR_USER \\")
        print("         --default")
        print()
        print("  3. Test the connection:")
        print("     uv run connections test <connection-id>")
        print()
        print("  4. Start using agents — they will automatically use your")
        print("     default IBM i connection for every IBM i tool call.")
        print()
        print("  For more details, see auth/README.md")


if __name__ == "__main__":
    main()
