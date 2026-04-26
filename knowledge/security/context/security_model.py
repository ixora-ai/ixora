"""Security Semantic Model — attack vectors + SQL services as prompt context.

Converts the JSON knowledge files into a structured prompt string that gives
agents deep understanding of IBM i attack surfaces and available data sources.

Pattern adapted from Dash's semantic_model.py (JSON -> prompt injection).
"""

from __future__ import annotations

import json
from typing import Any

from knowledge.security.paths import ATTACK_VECTORS_DIR, SERVICES_DIR


def load_attack_vectors() -> list[dict[str, Any]]:
    """Load all attack vector definitions from JSON files."""
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(ATTACK_VECTORS_DIR.glob("*.json"))
    ]


def load_services() -> dict[str, list[dict[str, Any]]]:
    """Load all SQL service metadata grouped by category."""
    services: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(SERVICES_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        services[data["category"]] = data["services"]
    return services


def format_security_model() -> str:
    """Build the full security semantic model string for agent prompts."""
    vectors = load_attack_vectors()
    services = load_services()

    parts: list[str] = []
    parts.append("# IBM i Security Semantic Model\n")

    # Attack vectors
    parts.append("## Attack Vectors\n")
    parts.append(f"There are {len(vectors)} known attack vectors to assess.\n")

    for i, v in enumerate(vectors, 1):
        parts.append(f"### {i}. {v['name']} ({v['id']})")
        parts.append(
            f"**CWE:** {v['cwe']} | **Default Severity:** {v['severity_default']}"
        )
        parts.append(f"**Description:** {v['description']}")
        parts.append(f"**MCP Tool:** `{v['mcp_tool']}`")
        parts.append("**Authority Chain:**")
        for step in v["authority_chain"]:
            parts.append(f"  - {step}")
        parts.append("**Gotchas:**")
        for g in v["gotchas"]:
            parts.append(f"  - {g}")
        if "exploitation_steps" in v:
            parts.append("**Exploitation Steps:**")
            for step in v["exploitation_steps"]:
                parts.append(f"  - {step}")
        parts.append("")

    # SQL services
    parts.append("## Available SQL Services\n")
    parts.append("These QSYS2/SYSTOOLS services provide raw security data.\n")

    for category, svc_list in services.items():
        parts.append(f"### {category} ({len(svc_list)} services)")
        for svc in svc_list:
            parts.append(f"- **{svc['name']}** ({svc['type']}): {svc['description']}")
        parts.append("")

    return "\n".join(parts)


SECURITY_MODEL_STR: str = format_security_model()
