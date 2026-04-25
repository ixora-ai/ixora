"""Application-specific tests for tools/application.yaml.

Validates the curated application toolset meets the iAssist factory standards:
all tools read-only, proper annotations, result limiting, and correct toolset membership.

Run with: uv run pytest tests/test_application_tools.py -v
"""

from __future__ import annotations

from tests.yaml.conftest import (
    TOOLS_DIR,
    get_all_tools_from_yaml,
    get_all_toolsets_from_yaml,
    load_yaml,
)

APPLICATION_YAML = TOOLS_DIR / "application.yaml"

EXPECTED_TOOLS = [
    "list_commands",
    "list_data_areas",
    "get_data_area_value",
    "list_data_queues",
    "list_environment_variables",
    "list_programs",
    "list_exit_programs",
    "list_watches",
]


class TestApplicationToolInventory:
    """Verify the expected set of curated application tools."""

    def test_expected_tool_count(self) -> None:
        data = load_yaml(APPLICATION_YAML)
        tools = get_all_tools_from_yaml(data)
        assert len(tools) == 8, f"Expected 8 tools, got {len(tools)}"

    def test_expected_tool_names(self) -> None:
        data = load_yaml(APPLICATION_YAML)
        tools = get_all_tools_from_yaml(data)
        for name in EXPECTED_TOOLS:
            assert name in tools, f"Missing expected tool: {name}"

    def test_no_unexpected_tools(self) -> None:
        data = load_yaml(APPLICATION_YAML)
        tools = get_all_tools_from_yaml(data)
        unexpected = set(tools.keys()) - set(EXPECTED_TOOLS)
        assert not unexpected, f"Unexpected tools found: {unexpected}"


class TestApplicationToolQuality:
    """Verify all application tools meet factory quality standards."""

    def test_all_tools_readonly(self) -> None:
        data = load_yaml(APPLICATION_YAML)
        for name, tool in get_all_tools_from_yaml(data).items():
            assert tool.get("security", {}).get("readOnly") is True, (
                f"Tool '{name}' must have security.readOnly: true"
            )

    def test_all_tools_readonly_hint(self) -> None:
        data = load_yaml(APPLICATION_YAML)
        for name, tool in get_all_tools_from_yaml(data).items():
            assert tool.get("annotations", {}).get("readOnlyHint") is True, (
                f"Tool '{name}' must have annotations.readOnlyHint: true"
            )

    def test_all_tools_have_domain(self) -> None:
        data = load_yaml(APPLICATION_YAML)
        for name, tool in get_all_tools_from_yaml(data).items():
            domain = tool.get("annotations", {}).get("domain")
            assert domain == "application", (
                f"Tool '{name}' domain should be 'application', got '{domain}'"
            )

    def test_all_tools_have_category(self) -> None:
        data = load_yaml(APPLICATION_YAML)
        for name, tool in get_all_tools_from_yaml(data).items():
            category = tool.get("annotations", {}).get("category")
            assert category, f"Tool '{name}' must have a non-empty annotations.category"

    def test_all_statements_have_fetch_first(self) -> None:
        data = load_yaml(APPLICATION_YAML)
        for name, tool in get_all_tools_from_yaml(data).items():
            statement = tool.get("statement", "").upper()
            assert "FETCH FIRST" in statement, (
                f"Tool '{name}' statement must include FETCH FIRST clause"
            )

    def test_all_statements_have_order_by(self) -> None:
        data = load_yaml(APPLICATION_YAML)
        for name, tool in get_all_tools_from_yaml(data).items():
            statement = tool.get("statement", "").upper()
            assert "ORDER BY" in statement, (
                f"Tool '{name}' statement must include ORDER BY clause"
            )


class TestApplicationToolset:
    """Verify the application_services toolset configuration."""

    def test_single_toolset(self) -> None:
        data = load_yaml(APPLICATION_YAML)
        toolsets = get_all_toolsets_from_yaml(data)
        assert len(toolsets) == 1, f"Expected 1 toolset, got {len(toolsets)}"
        assert "application_services" in toolsets

    def test_toolset_contains_all_tools(self) -> None:
        data = load_yaml(APPLICATION_YAML)
        toolsets = get_all_toolsets_from_yaml(data)
        ts_tools = toolsets["application_services"]["tools"]
        assert set(ts_tools) == set(EXPECTED_TOOLS)

    def test_toolset_has_title_and_description(self) -> None:
        data = load_yaml(APPLICATION_YAML)
        toolsets = get_all_toolsets_from_yaml(data)
        ts = toolsets["application_services"]
        assert ts.get("title"), "Toolset must have a title"
        assert ts.get("description"), "Toolset must have a description"
