"""Early-boot monkey-patches for Agno framework bugs, and the log handler for
the ixora schema sync.

Import this module before anything else in the entry point (main.py).
Each sub-module applies its patch at import time.

Remove individual patches as upstream fixes land.

Patches applied:
    - _anthropic_strict_tools: Strip unsupported JSON Schema keywords from tool
      input_schemas when Anthropic ``output_config.format`` is active
    - _agent_load: Finish DB-backed agents on load — attach platform skills
      (``dependencies.skills``, which ``Agent.from_dict`` otherwise drops) and
      set a manifest agent's model from the runtime wiring
    - _describe_no_connect: A listing describes an agent's tools without
      connecting its MCP toolkits (agno's describe path connected them and
      never closed them)
    - _pin_toolkit_connect: A toolkit held to public addresses connects only
      to an address it resolved and checked (no DNS rebinding past the check)
    - _approval_mode: An agent whose approval mode is ``bypass``, or the
      leader of a team Ixora knows under an instance default of ``bypass``,
      runs its confirmation-required tools without pausing
      (``runtime.approvals``)
    - _member_state: A team member continued after an approval keeps the team's
      session state, where the IBM i toolkit keeps the described tools
    - _schedule_owner: A schedule created before its owner (a name freed by
      a removal and given again) never fires
    - company_evidence: A Finding may cite the agent's own tool results in the
      run, not only documents read from a Goal's Sources
    - _company_executor_kind: A stored agent is not also found as a team or a
      workflow, so a Routine's auto-accept policy can name it
"""

import logging
import sys

import app._agent_load  # noqa: F401
import app._approval_mode  # noqa: F401
import app._anthropic_strict_tools  # noqa: F401
import app._describe_no_connect  # noqa: F401
import app._schedule_owner  # noqa: F401
import app.company_evidence  # noqa: F401
import app._company_executor_kind  # noqa: F401
import app._member_state  # noqa: F401
import app._pin_toolkit_connect  # noqa: F401

# A sync of the ixora schema (db.tables) prints each change to stdout at INFO,
# whatever LOG_LEVEL says: it runs only when the schema changed, and first from
# app._instance_secrets, before app.factory configures logging. uvicorn sets up
# only its own loggers, and the root logger has no handler.
_schema_handler = logging.StreamHandler(sys.stdout)
_schema_handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
_schema_logger = logging.getLogger("db.tables")
_schema_logger.setLevel(logging.INFO)
_schema_logger.addHandler(_schema_handler)
