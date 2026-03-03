"""Monkey-patch Agno's Team.deep_copy to skip fields absent from __init__.

Agno 2.5.2's ``deep_copy()`` in ``agno/team/_utils.py`` iterates every
dataclass field and passes them all to ``Team.__init__()``.  However,
``Team`` is ``@dataclass(init=False)`` with a hand-written ``__init__``
that intentionally omits auto-managed fields like ``parent_team_id``,
``workflow_id``, and ``version``.  When a nested team already has
``parent_team_id`` set (common in triage/sub-team setups), ``deep_copy``
fails with:

    TypeError: Team.__init__() got an unexpected keyword argument 'parent_team_id'

This patch replaces ``agno.team._utils.deep_copy`` with a version that
inspects the target class's ``__init__`` signature and only passes fields
that the constructor actually accepts.

Remove once agno ships a version that fixes this (likely > 2.5.2).
"""

from __future__ import annotations

import inspect
from dataclasses import fields
from typing import Any, Dict, Optional, cast

from agno.team import _utils
from agno.utils.log import log_debug, log_error, log_warning

# Keep a reference to the original field copier
_deep_copy_field = _utils._deep_copy_field


def _patched_deep_copy(
    team: Any,
    *,
    update: Optional[Dict[str, Any]] = None,
) -> Any:
    """deep_copy that only passes fields accepted by __init__."""

    # Determine which parameter names __init__ actually accepts
    sig = inspect.signature(team.__class__.__init__)
    valid_params = set(sig.parameters.keys()) - {"self"}

    fields_for_new_team: Dict[str, Any] = {}

    for f in fields(cast(Any, team)):
        if f.name.startswith("_"):
            continue
        if f.name not in valid_params:
            continue

        field_value = getattr(team, f.name)
        if field_value is not None:
            try:
                fields_for_new_team[f.name] = _deep_copy_field(
                    team, f.name, field_value
                )
            except Exception as e:
                log_warning(
                    f"Failed to deep copy field '{f.name}': {e}. Using original value."
                )
                fields_for_new_team[f.name] = field_value

    if update:
        fields_for_new_team.update(update)

    try:
        new_team = team.__class__(**fields_for_new_team)
        log_debug(f"Created new {team.__class__.__name__}")
        return new_team
    except Exception as e:
        log_error(f"Failed to create deep copy of {team.__class__.__name__}: {e}")
        raise


# Apply the patch
_utils.deep_copy = _patched_deep_copy
