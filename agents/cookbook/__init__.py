"""Cookbook agents — example specialists not registered as defaults.

These modules ship with the project as **examples** of what an IBM i
specialist agent looks like, but are NOT registered by ``app/registry.py``
and so do not load at AgentOS startup. They serve two purposes:

1. **Reference for the Agent Builder** — each one is a worked example of
   how to compose toolsets, instructions, learning, and the two-variant
   pattern for a single IBM i domain. Use them as templates when crafting
   your own agents via the IBM i Agent Builder.

2. **Optional rehydration** — if you want any of these back as a default,
   move the module up to ``agents/`` and re-register it in
   ``app/registry.py:_AGENT_MODULES``.

Cookbook inventory:

- ``db_explorer``       — schema and data investigation
- ``db_performance``    — query optimization, indexes, MTI
- ``system_health``     — CPU, memory, ASP, top jobs
- ``work_management``   — jobs, queues, locks, spool, CL/PASE
- ``system_config``     — PTFs, hardware, licensing
- ``sql_service_guide`` — IBM-provided SQL Service discovery
- ``text2sql``          — NL → Db2 for i SQL

All of these are subsumed by the generalist **IBM i Assistant**
(``agents/ibmi_assistant.py``). The Assistant uses tool composition +
the knowledge sub-agent to cover the same surface area without a dedicated
agent per sub-domain.
"""
