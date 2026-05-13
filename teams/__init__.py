"""IBM i Teams.

Submodules are imported directly by ``app/registry.py`` and other call
sites (``from teams.ibmi_team import ibmi_team``). The package itself
intentionally stays empty so that ``find_spec('teams.<sub>')`` — used by
``_extract_string_constant`` for manifest emission — does not trigger
``Team(...)`` construction (and its transitive PgVector setup) at AST
read time.
"""
