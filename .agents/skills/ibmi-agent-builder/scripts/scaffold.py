#!/usr/bin/env python3
"""Scaffold the IBM i agent workbench into a target directory.

Copies the bundled ``scaffold/`` template (a slim, IBM-i-flavored fork of the
AgentOS railway template) into the target directory, and creates ``.env`` from
``example.env`` if it doesn't exist yet. Refuses to clobber an existing
workbench. Deterministic file ops only — bringing the stack up and registering
the ``agno-cli`` context is left to the caller (see ``reference/init.md``) so
failures surface where they can be reacted to.

Usage:
    python scaffold.py [TARGET_DIR]      # default TARGET_DIR is the cwd
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = SKILL_DIR / "scaffold"


def main(argv: list[str]) -> int:
    target = Path(argv[1]).resolve() if len(argv) > 1 else Path.cwd()

    if not TEMPLATE_DIR.is_dir():
        print(f"error: template not found at {TEMPLATE_DIR}", file=sys.stderr)
        return 1

    target.mkdir(parents=True, exist_ok=True)
    if (target / "app" / "main.py").exists():
        print(
            f"error: {target / 'app' / 'main.py'} already exists — looks like a "
            "workbench is already scaffolded here. Aborting to avoid clobbering it.",
            file=sys.stderr,
        )
        return 1

    shutil.copytree(
        TEMPLATE_DIR,
        target,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    print(f"scaffolded workbench into {target}")

    env_path = target / ".env"
    if not env_path.exists():
        shutil.copy2(target / "example.env", env_path)
        print(f"created {env_path} from example.env")

    rel = target if target != Path.cwd() else Path(".")
    print(
        "\nNext steps:\n"
        f"  cd {rel}\n"
        "  # edit .env — set ANTHROPIC_API_KEY; make sure you have an `ibmi`\n"
        "  #   connection registered (`ibmi config add`) so agents can reach IBM i\n"
        "  docker compose up -d                       # or: podman compose up -d\n"
        "  curl -s localhost:8000/health\n"
        "  agno-cli config add ibmi-workbench --url http://localhost:8000\n"
        "  agno-cli config use ibmi-workbench\n"
        "  agno-cli agent list\n"
        "  agno-cli agent run ibmi-explorer 'What schemas are on this system?'\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
