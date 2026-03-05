"""Security Rules Context — severity criteria + compliance mappings as prompt context.

Converts the JSON rule files into structured prompt text that gives agents
consistent severity classification and compliance mapping capabilities.

Pattern adapted from Dash's business_rules.py (JSON -> prompt injection).
"""

from __future__ import annotations

import json

from knowledge.security.paths import RULES_DIR


def load_security_rules() -> dict[str, dict]:
    """Load all rule files keyed by filename stem."""
    rules: dict[str, dict] = {}
    for path in sorted(RULES_DIR.glob("*.json")):
        rules[path.stem] = json.loads(path.read_text(encoding="utf-8"))
    return rules


def build_security_context() -> str:
    """Build the full security rules context string for agent prompts."""
    rules = load_security_rules()

    parts: list[str] = []
    parts.append("# IBM i Security Rules & Context\n")

    # Severity classification
    if "severity" in rules:
        severity = rules["severity"]
        parts.append("## Severity Classification\n")
        for level, info in severity["levels"].items():
            parts.append(f"### {info['label']}")
            parts.append("**Criteria:**")
            for c in info["criteria"]:
                parts.append(f"  - {c}")
            parts.append("**Context Checks (before assigning this level):**")
            for check in info["context_checks"]:
                parts.append(f"  - {check}")
            parts.append("")

        parts.append("### Escalation Rules")
        for rule in severity["escalation_rules"]:
            parts.append(f"- {rule}")
        parts.append("")

    # Compliance mappings
    if "compliance" in rules:
        compliance = rules["compliance"]
        parts.append("## Compliance Framework Mappings\n")
        for framework in compliance["frameworks"].values():
            parts.append(f"### {framework['name']}")
            if "sections" in framework:
                for sid, section in framework["sections"].items():
                    parts.append(f"**Section {sid}: {section['title']}**")
                    for control in section["controls"]:
                        parts.append(f"  - {control}")
            if "key_controls" in framework:
                parts.append("**Key Controls:**")
                for control in framework["key_controls"]:
                    parts.append(f"  - {control}")
            if "relevant_requirements" in framework:
                parts.append("**Relevant Requirements:**")
                for req in framework["relevant_requirements"]:
                    parts.append(f"  - {req}")
            parts.append("")

    # IBM i security concepts
    if "ibmi_security" in rules:
        ibmi = rules["ibmi_security"]
        parts.append("## IBM i Security Domain Knowledge\n")

        parts.append("### Security Levels")
        for level, info in ibmi["security_levels"].items():
            parts.append(f"- **Level {level} ({info['name']}):** {info['description']}")
        parts.append("")

        parts.append("### Special Authorities")
        for auth, info in ibmi["special_authorities"].items():
            parts.append(f"- **{auth}** (Risk: {info['risk']}): {info['description']}")
        parts.append("")

        parts.append("### *PUBLIC Authority Types")
        for auth, info in ibmi["public_authority_types"].items():
            parts.append(f"- **{auth}** (Risk: {info['risk']}): {info['description']}")
        parts.append("")

        parts.append("### Key System Values")
        for sysval, info in ibmi["key_system_values"].items():
            parts.append(
                f"- **{sysval}** (Recommended: {info['recommended']}): {info['description']}"
            )
        parts.append("")

        parts.append("### Key Concepts")
        for concept, desc in ibmi["concepts"].items():
            parts.append(f"- **{concept}:** {desc}")
        parts.append("")

    return "\n".join(parts)


SECURITY_RULES_CONTEXT: str = build_security_context()
