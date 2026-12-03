#!/usr/bin/env python3
"""Scaffold a new dash domain from templates.

Creates ``agents/dash/examples/<domain_id>/`` inside the Ixora repo with
``domain.py`` substituted, plus a ``knowledge/{tables,queries,business}/``
skeleton pre-seeded from the skill's templates.

Example:

    scripts/scaffold_domain.py \\
        --domain-id toystore \\
        --domain-name "Toystore Analytics" \\
        --read-libs TOYSTORE3 \\
        --write-library dash_toystore \\
        --storage postgres \\
        --repo /path/to/ixora

Does **not** edit ``app/registry.py`` or insert real knowledge content
— those steps are intentional manual follow-up per the skill workflow.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

# DashDomainConfig allows hyphens, but the id is also the package name and the
# prefix of Python identifiers in domain.py (``<domain_id>_team``), so only
# lowercase letters and digits work end to end.
_DOMAIN_ID_RE = re.compile(r"[a-z][a-z0-9]*")
_POSTGRES_SCHEMA_RE = re.compile(r"[a-z_][a-z0-9_]*")
_IBMI_LIB_RE = re.compile(r"[A-Z][A-Z0-9_]*")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain-id", required=True, help="slug, [a-z][a-z0-9]*")
    parser.add_argument("--domain-name", required=True, help="human-readable name")
    parser.add_argument(
        "--read-libs",
        required=True,
        help="comma-separated IBM i libraries, e.g. TOYSTORE3 or FOO,BAR",
    )
    parser.add_argument(
        "--write-library",
        required=True,
        help="IBM i library name for ibmi / Postgres schema for postgres",
    )
    parser.add_argument(
        "--storage",
        choices=("ibmi", "postgres"),
        default="ibmi",
        help="storage_backend (default: ibmi)",
    )
    parser.add_argument(
        "--repo",
        required=True,
        type=Path,
        help="Path to the Ixora repo root",
    )
    args = parser.parse_args()

    if not _DOMAIN_ID_RE.fullmatch(args.domain_id):
        sys.exit(
            "error: --domain-id must be lowercase letters and digits "
            f"([a-z][a-z0-9]*): {args.domain_id!r}"
        )

    read_libs = [lib.strip() for lib in args.read_libs.split(",") if lib.strip()]
    if not read_libs:
        sys.exit("error: --read-libs is empty after splitting on ','")
    for lib in read_libs:
        if not _IBMI_LIB_RE.fullmatch(lib):
            sys.exit(
                f"error: read library {lib!r} must match [A-Z][A-Z0-9_]* "
                "(IBM i convention)"
            )

    if args.storage == "postgres":
        if not _POSTGRES_SCHEMA_RE.fullmatch(args.write_library):
            sys.exit(
                f"error: postgres schema {args.write_library!r} must match "
                "[a-z_][a-z0-9_]*"
            )
    else:
        if not _IBMI_LIB_RE.fullmatch(args.write_library):
            sys.exit(
                f"error: IBM i library {args.write_library!r} must match "
                "[A-Z][A-Z0-9_]*"
            )

    repo: Path = args.repo.expanduser().resolve()
    if not (repo / "agents" / "dash" / "__init__.py").is_file():
        sys.exit(
            f"error: {repo} does not look like an Ixora repo "
            "(missing agents/dash/__init__.py)"
        )

    dest = repo / "agents" / "dash" / "examples" / args.domain_id
    if dest.exists():
        sys.exit(f"error: {dest} already exists — remove it first or pick another id")

    skill_root = Path(__file__).resolve().parent.parent
    templates = skill_root / "assets" / "templates"

    substitutions = _build_substitutions(args, read_libs)

    _create_skeleton(dest, templates, substitutions)
    print(f"✅ Scaffolded {dest}")
    print()
    print("Next steps:")
    print("  1. Populate tables/, queries/, business/ using ibmi CLI evidence.")
    print("  2. Register in app/registry.py TEAMS (see references/registration.md).")
    print("  3. Run ruff + mypy, then docker compose restart agentos-api.")
    return 0


def _build_substitutions(
    args: argparse.Namespace, read_libs: list[str]
) -> dict[str, str]:
    read_libs_csv = ", ".join(read_libs)
    if len(read_libs) == 1:
        read_libs_tuple = f'"{read_libs[0]}",'
    else:
        read_libs_tuple = ", ".join(f'"{lib}"' for lib in read_libs)

    if args.storage == "postgres":
        storage_noun = "Postgres schema"
        storage_precreate_hint = (
            f'           docker compose exec agentos-db psql -U ai -d ai \\\\\n'
            f'               -c "CREATE SCHEMA IF NOT EXISTS {args.write_library};"'
        )
        prefix_view = "v"
        prefix_table = "t"
    else:
        storage_noun = "IBM i library"
        storage_precreate_hint = f"           CRTLIB {args.write_library}"
        prefix_view = "V"
        prefix_table = "T"

    return {
        "{{DOMAIN_ID}}": args.domain_id,
        "{{DOMAIN_NAME}}": args.domain_name,
        "{{READ_LIBS_CSV}}": read_libs_csv,
        "{{READ_LIBS_TUPLE}}": read_libs_tuple,
        "{{WRITE_LIBRARY}}": args.write_library,
        "{{WRITE_TARGET}}": args.write_library,
        "{{STORAGE_BACKEND}}": args.storage,
        "{{STORAGE_NOUN}}": storage_noun,
        "{{STORAGE_PRECREATE_HINT}}": storage_precreate_hint,
        "{{PREFIX_VIEW}}": prefix_view,
        "{{PREFIX_TABLE}}": prefix_table,
    }


def _create_skeleton(
    dest: Path,
    templates: Path,
    substitutions: dict[str, str],
) -> None:
    dest.mkdir(parents=True)
    (dest / "__init__.py").write_text("")

    # domain.py — substituted from .template (the .template suffix prevents
    # Pyright from diagnosing placeholder tokens as invalid Python).
    domain_py = _render(templates / "domain.py.template", substitutions)
    (dest / "domain.py").write_text(domain_py)

    # knowledge/ — copy template directories
    kdest = dest / "knowledge"
    kdest.mkdir()
    for subdir in ("tables", "queries", "business"):
        src = templates / "knowledge" / subdir
        dst = kdest / subdir
        shutil.copytree(src, dst)

    # Substitute inside business/conventions.md if it's the template file
    conventions = kdest / "business" / "conventions.md"
    if conventions.is_file():
        conventions.write_text(_render(conventions, substitutions))


def _render(path: Path, substitutions: dict[str, str]) -> str:
    text = path.read_text()
    for placeholder, value in substitutions.items():
        text = text.replace(placeholder, value)
    return text


if __name__ == "__main__":
    sys.exit(main())
