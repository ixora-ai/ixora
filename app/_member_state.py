"""Keep the team's session state when a paused team member is continued.

A team hands its session state to a member when it delegates, and merges the
member's changes back afterwards. agno 3.3.6 does neither when it continues a
paused member: it expects the member to read the state from its session, but a
member has no stored session of its own, so the member resumes with an empty
state. The IBM i toolkit keeps the described tools there, so it refused every
YAML write a team member ran after a person approved it.

Four functions are wrapped. ``agno.team._run`` calls
``_member_continue_kwargs_from_run_context`` before each member continues and
``_replace_member_response`` after it, in the sync, async and streamed paths.
In between, the loaders (``agno.agent._storage.load_session_state`` and
``agno.team._storage._load_session_state``) give the member the keys its own
state lacks. A sub-team's members read the sub-team's state. The state is given only
to a load of the same session, so one left behind by a continue that failed
reaches no other session.

:func:`_install` stops the boot when one of them is gone.
"""

from __future__ import annotations

import functools
from contextvars import ContextVar
from typing import Any


_SENTINEL = "_ixora_member_state_patched"
# agno sets these on every run's state and strips them before it stores it.
_PER_RUN = frozenset({"current_user_id", "current_session_id", "current_run_id"})

# The session and state of each team run that is continuing a member, by run id,
# innermost last.
_continuing: ContextVar[dict[str, tuple[str, dict[str, Any]]]] = ContextVar(
    "ixora_continuing_teams", default={}
)


def _shared(state: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in state.items() if key not in _PER_RUN}


def _begin(run_context: Any) -> None:
    run_id = getattr(run_context, "run_id", None)
    state = getattr(run_context, "session_state", None)
    if run_id and isinstance(state, dict):
        others = {k: v for k, v in _continuing.get().items() if k != run_id}
        _continuing.set({**others, run_id: (run_context.session_id, state)})


def _end(run_response: Any, member_response: Any) -> None:
    from agno.utils.merge_dict import merge_dictionaries

    entries = dict(_continuing.get())
    entry = entries.pop(getattr(run_response, "run_id", None) or "", None)
    if entry is None:
        return
    _continuing.set(entries)
    changed = getattr(member_response, "session_state", None)
    if isinstance(changed, dict):
        merge_dictionaries(entry[1], _shared(changed))


def _fill(state: dict[str, Any], session_id: str) -> None:
    from copy import deepcopy

    entries = _continuing.get()
    if not entries:
        return
    team_session_id, team_state = list(entries.values())[-1]
    if team_session_id != session_id:
        return
    for key, value in _shared(team_state).items():
        if key not in state:
            state[key] = deepcopy(value)


def _install() -> None:
    import agno.agent._storage as agent_storage
    import agno.team._run as team_run
    import agno.team._storage as team_storage

    if getattr(team_run, _SENTINEL, False):
        return
    seams = (
        (team_run, "_member_continue_kwargs_from_run_context"),
        (team_run, "_replace_member_response"),
        (agent_storage, "load_session_state"),
        (team_storage, "_load_session_state"),
    )
    for module, name in seams:
        if not callable(getattr(module, name, None)):
            raise RuntimeError(
                f"{module.__name__}.{name} is gone: a continued team member would "
                "lose its session state (app._member_state)."
            )
    kwargs_for, replace, load_agent, load_team = (getattr(m, n) for m, n in seams)

    @functools.wraps(kwargs_for)
    def _kwargs_for(run_context: Any) -> Any:
        _begin(run_context)
        return kwargs_for(run_context)

    @functools.wraps(replace)
    def _replace(run_response: Any, member_response: Any) -> None:
        replace(run_response, member_response)
        _end(run_response, member_response)

    @functools.wraps(load_agent)
    def _load_agent(agent: Any, session: Any, session_state: dict[str, Any]) -> Any:
        state = load_agent(agent, session=session, session_state=session_state)
        if agent.team_id is not None:
            _fill(state, session.session_id)
        return state

    @functools.wraps(load_team)
    def _load_team(team: Any, session: Any, session_state: dict[str, Any]) -> Any:
        state = load_team(team, session=session, session_state=session_state)
        if team.parent_team_id is not None:
            _fill(state, session.session_id)
        return state

    for (module, name), wrapper in zip(
        seams, (_kwargs_for, _replace, _load_agent, _load_team), strict=True
    ):
        setattr(module, name, wrapper)
    setattr(team_run, _SENTINEL, True)


_install()
