"""The agno Agent and Team constructor parameters this ixora was reviewed against.

agno's ``from_dict`` restores most constructor parameters from a stored
config, and members store configs through agno's component routes and
manifest ``options``. When an agno bump adds, renames or removes a
parameter, this test fails. For each new one, decide whether a stored value
can reach the host (a path, a process), another database or schema, or
storage that ``db.redacted`` does not mask. If it can, add it to
``runtime.agents.REFUSED_CONFIG_KEYS``. Then update the snapshot here.
"""

from __future__ import annotations

import inspect

from agno.agent import Agent
from agno.team import Team

from runtime.agents import REFUSED_CONFIG_KEYS

_AGENT_FIELDS = """
add_datetime_to_context add_dependencies_to_context add_history_to_context
add_knowledge_to_context add_learnings_to_context add_location_to_context
add_memories_to_context add_name_to_context add_search_knowledge_instructions
add_session_state_to_context add_session_summary_to_context additional_context
additional_input build_context build_user_context cache_callables cache_session
callable_knowledge_cache_key callable_tools_cache_key checkpoint compaction
compress_tool_results compression_manager context datetime_format db debug_level
debug_mode delay_between_retries dependencies description enable_agentic_knowledge_filters
enable_agentic_memory enable_agentic_state enable_session_summaries events_to_skip
expected_output exponential_backoff fallback_config fallback_models filesystem
followup_model followups id input_schema instructions introduction knowledge
knowledge_filters knowledge_retriever learning markdown max_tool_calls_from_history
media_storage memory_manager metadata model name num_followups num_history_messages
num_history_runs num_past_session_runs_in_search num_past_sessions_to_search
offload_tool_results output_model output_model_prompt output_schema
overwrite_db_session_state parse_response parser_model parser_model_prompt
post_hooks pre_hooks read_chat_history read_tool_call_history reasoning_agent
reasoning_model references_format resolve_in_context retries role
sandbox save_response_to_file search_chat_history search_knowledge
search_past_sessions
send_media_to_model session_id session_state session_summary_manager skills
store_events store_history_messages store_media store_tool_messages stream
stream_events structured_outputs system_message system_message_role telemetry timezone_identifier
tool_call_limit tool_choice tool_hooks tools update_knowledge update_memory_on_run
use_instruction_tags use_json_mode user_id user_message_role
""".split()

_TEAM_FIELDS = """
add_datetime_to_context add_dependencies_to_context add_history_to_context
add_knowledge_to_context add_learnings_to_context add_location_to_context
add_member_tools_to_context add_memories_to_context add_name_to_context
add_search_knowledge_instructions add_session_state_to_context
add_session_summary_to_context add_team_history_to_members additional_context
additional_input cache_callables cache_session callable_knowledge_cache_key
callable_members_cache_key callable_tools_cache_key checkpoint compaction
compress_tool_results compression_manager context datetime_format db debug_level debug_mode delay_between_retries
delegate_to_all_members dependencies description determine_input_for_members
enable_agentic_knowledge_filters enable_agentic_memory enable_agentic_state
enable_session_summaries events_to_skip expected_output exponential_backoff
fallback_config fallback_models followup_model followups get_member_information_tool
id input_schema instructions introduction knowledge knowledge_filters
knowledge_retriever learning markdown max_iterations max_tool_calls_from_history
media_storage members memory_manager metadata mode model name num_followups
num_history_messages num_history_runs num_past_session_runs_in_search
num_past_sessions_to_search num_team_history_runs offload_tool_results output_model
output_model_prompt output_schema overwrite_db_session_state parse_response
parser_model parser_model_prompt post_hooks pre_hooks read_chat_history
reasoning_agent reasoning_model references_format resolve_in_context
respond_directly retries role search_chat_history search_knowledge search_past_sessions
send_media_to_model session_id session_state session_summary_manager
share_member_interactions show_members_responses skills store_events
store_history_messages store_media store_member_responses store_tool_messages stream
stream_events stream_member_events system_message system_message_role telemetry
timezone_identifier tool_call_limit tool_choice tool_hooks tools update_knowledge
update_memory_on_run use_instruction_tags use_json_mode user_id
""".split()


def _parameters(cls: type) -> set[str]:
    return set(inspect.signature(cls.__init__).parameters) - {"self"}


def test_agent_parameters_match_the_reviewed_snapshot() -> None:
    assert _parameters(Agent) == set(_AGENT_FIELDS)


def test_team_parameters_match_the_reviewed_snapshot() -> None:
    assert _parameters(Team) == set(_TEAM_FIELDS)


def test_every_refused_key_is_an_agent_or_team_parameter() -> None:
    """A renamed parameter would leave its refusal matching nothing. ``db`` is
    held to the OS database (``runtime.agents.db_divergence``)."""
    watched = {*REFUSED_CONFIG_KEYS, "db"}
    assert watched <= _parameters(Agent) | _parameters(Team)
