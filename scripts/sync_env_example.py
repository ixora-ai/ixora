"""Regenerate ``example.env`` from the Pydantic Settings schema.

Walks every domain sub-settings class in ``config.settings.Settings`` and
emits one ``ALIAS=default`` line per field, grouped by domain section.
Run via ``make sync-env`` after editing any field/alias/default to keep
docs and code in sync.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings

from config.settings import Settings

REPO_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_PATH = REPO_ROOT / "example.env"

HEADER = """\
# ============================================================================
# Ixora Environment Configuration
# ============================================================================
#
# Generated from config/settings.py by `make sync-env`. Edit the Pydantic
# fields in `config/*.py`, then regenerate this file. Do NOT hand-edit.
#
# Fields marked `<required>` must be set; all others fall back to the shown
# defaults. Empty defaults (`=`) mean "unset" / None.
# ============================================================================
"""

# Human-readable section titles per sub-settings attribute name.
SECTION_TITLES = {
    "api_keys": "AI model provider API keys",
    "models": "Model selection",
    "database": "Database (PostgreSQL)",
    "auth": "Authentication (IXORA_AUTH=token|none)",
    "features": "Feature flags",
    "system": "Multi-system identity",
    "tools": "External tools (IBM i via Mapepire, RAG, Slack, Parallel.ai)",
    "runtime": "Runtime / deployment paths / server",
    "vault": "Vault (encrypted secrets; key file never in env or DB)",
}


def _format_default(field: FieldInfo) -> str:
    default = field.default
    if default is None or default is ... or default == "PydanticUndefined":
        return ""
    if isinstance(default, bool):
        return "true" if default else "false"
    if isinstance(default, Path):
        return str(default)
    return str(default)


def _is_required(field: FieldInfo) -> bool:
    return field.is_required()


def _emit_section(
    name: str, settings_cls: type[BaseSettings], lines: list[str]
) -> None:
    title = SECTION_TITLES.get(name, name.replace("_", " ").title())
    lines.append("")
    lines.append(
        "# ---------------------------------------------------------------------------"
    )
    lines.append(f"# {title}")
    lines.append(
        "# ---------------------------------------------------------------------------"
    )
    for field_name, field in settings_cls.model_fields.items():
        alias = field.alias or field_name.upper()
        default = "<required>" if _is_required(field) else _format_default(field)
        # All-caps env-var convention; comment out empty defaults so users
        # opt in rather than accidentally setting None-as-string.
        if default in ("", "None"):
            lines.append(f"# {alias}=")
        else:
            lines.append(f"# {alias}={default}")


def _resolve_subclass(field: FieldInfo) -> type[BaseSettings] | None:
    """Return the BaseSettings subclass for a Settings sub-field, or None."""
    annotation: Any = field.annotation
    if isinstance(annotation, type) and issubclass(annotation, BaseSettings):
        return annotation
    return None


def render() -> str:
    lines: list[str] = [HEADER.rstrip()]
    for field_name, field in Settings.model_fields.items():
        sub = _resolve_subclass(field)
        if sub is None:
            continue
        _emit_section(field_name, sub, lines)
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    rendered = render()
    if OUTPUT_PATH.exists() and OUTPUT_PATH.read_text() == rendered:
        print(f"{OUTPUT_PATH.relative_to(REPO_ROOT)}: up to date")
        return 0
    OUTPUT_PATH.write_text(rendered)
    print(f"{OUTPUT_PATH.relative_to(REPO_ROOT)}: regenerated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
