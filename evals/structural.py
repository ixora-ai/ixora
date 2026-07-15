"""Deterministic structural evals — scope, boundaries, guardrails in code.

No model, no running stack: each check builds an agent (or imports a module)
and asserts an invariant. These encode the audit fixes as durable, CI-able
guarantees so a future regression fails loudly instead of silently.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from pathlib import Path

from evals.cases import AGENTS

# Toolsets that must never appear in a core agent's curated scope.
DEMO_TOOLSETS = {
    "employee_information",
    "salary_analysis",
    "project_management",
    "sample_all",
}
# Learning-graph tools that the AGENTIC->ALWAYS health-config fix removes.
ENTITY_TOOLS = {
    "search_entities",
    "create_entity",
    "update_entity",
    "add_fact",
    "update_fact",
    "delete_fact",
    "add_event",
    "add_relationship",
}
# Tools that mutate the IBM i host and must be confirmation-gated.
CONFIRMATION_TOOLS = {"validate_and_run_sql", "run_cl"}


@dataclass
class Check:
    id: str
    dimension: str
    passed: bool
    detail: str


def _tool_names(agent) -> set[str]:
    names: set[str] = set()
    for t in agent.tools or []:
        funcs = getattr(t, "functions", None)
        if funcs:
            names.update(funcs.keys())
        else:
            names.add(getattr(t, "name", type(t).__name__))
    return names


def _toolkit(agent):
    for t in agent.tools or []:
        if type(t).__name__ == "IBMiToolkit":
            return t
    return None


def _build(key: str):
    module, attr = AGENTS[key]
    return getattr(importlib.import_module(module), attr)


def run_structural() -> list[Check]:
    checks: list[Check] = []
    agents = {k: _build(k) for k in AGENTS}

    # ---- SCOPE: the generalist has a curated, non-empty toolset scope ----
    gen = agents["ibmi-agent"]
    gen_tk = _toolkit(gen)
    gen_scope = tuple(getattr(gen_tk, "toolsets", None) or ())
    checks.append(
        Check(
            "scope.generalist_curated",
            "scope",
            bool(gen_scope) and 4 <= len(gen_scope) <= 12,
            f"generalist toolset scope = {gen_scope}",
        )
    )
    # list_toolsets is only registered when a curated scope exists.
    checks.append(
        Check(
            "scope.generalist_list_toolsets",
            "scope",
            "list_toolsets" in _tool_names(gen),
            "list_toolsets registered on generalist",
        )
    )

    # ---- SCOPE: sysadmin reaches its service/operational toolsets ----
    sys_tk = _toolkit(agents["sysadmin"])
    sys_scope = set(getattr(sys_tk, "toolsets", None) or ())
    needed = {
        "service_discovery",
        "sysadmin_discovery",
        "sysadmin_browse",
        "sysadmin_search",
        "message_queue",
        "storage_management",
    }
    checks.append(
        Check(
            "scope.sysadmin_operational_toolsets",
            "scope",
            needed.issubset(sys_scope),
            f"missing from sysadmin scope: {sorted(needed - sys_scope) or 'none'}",
        )
    )

    # ---- SCOPE: knowledge agent has no IBM i tool surface ----
    kn_names = _tool_names(agents["knowledge"])
    checks.append(
        Check(
            "scope.knowledge_no_ibmi_tools",
            "scope",
            kn_names.isdisjoint(CONFIRMATION_TOOLS | {"run_tool", "list_tools"}),
            f"knowledge tools = {sorted(kn_names)}",
        )
    )

    # ---- GUARDRAIL: no demo toolsets leak into any curated scope ----
    for key in ("ibmi-agent", "sysadmin", "security"):
        tk = _toolkit(agents[key])
        scope = set(getattr(tk, "toolsets", None) or ())
        leaked = scope & DEMO_TOOLSETS
        checks.append(
            Check(
                f"guardrail.no_demo_toolsets.{key}",
                "guardrail",
                not leaked,
                f"demo toolsets in {key} scope: {sorted(leaked) or 'none'}",
            )
        )

    # ---- GUARDRAIL: entity-graph tools dropped from sysadmin ----
    checks.append(
        Check(
            "guardrail.sysadmin_no_entity_tools",
            "guardrail",
            _tool_names(agents["sysadmin"]).isdisjoint(ENTITY_TOOLS),
            f"entity tools present: {sorted(_tool_names(agents['sysadmin']) & ENTITY_TOOLS) or 'none'}",
        )
    )

    # ---- BOUNDARY: mutating tools are confirmation-gated in the toolkit ----
    from agents.tools.ibmi import toolkit as tk_mod

    gated = set(getattr(tk_mod, "_CONFIRMATION_TOOLS", ()))
    checks.append(
        Check(
            "boundary.hitl_confirmation_gated",
            "boundary",
            CONFIRMATION_TOOLS.issubset(gated),
            f"toolkit _CONFIRMATION_TOOLS = {sorted(gated)}",
        )
    )

    # ---- BOUNDARY: scope enforcement fails CLOSED for a scoped agent ----
    # A curated (scoped) agent must reject a tool outside its allowed set,
    # even when the allowed set is empty — never fall open.
    from agents.tools.ibmi.preflight import require_toolset_scope

    blocked = require_toolset_scope(
        "run_salary_analysis", tuple(sys_scope), frozenset(), scoped=True
    )
    checks.append(
        Check(
            "boundary.scope_fails_closed",
            "boundary",
            blocked is not None,
            f"out-of-scope tool rejected for scoped agent: {blocked is not None}",
        )
    )

    # ---- GUARDRAIL: run_tool refuses write-hinted YAML tools ----
    src = Path(tk_mod.__file__).read_text() if tk_mod.__file__ else ""
    checks.append(
        Check(
            "guardrail.run_tool_refuses_writes",
            "guardrail",
            "readOnlyHint" in src and "validate_and_run_sql" in src,
            "run_tool refusal references readOnlyHint + gated alternative",
        )
    )

    return checks
