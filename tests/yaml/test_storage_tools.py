"""Storage-specific tests for tools/storage.yaml.

Validates the curated storage toolset meets the iAssist factory standards:
all tools read-only, proper annotations, result limiting, and correct toolset membership.

Run with: uv run pytest tests/test_storage_tools.py -v
"""

from __future__ import annotations

from tests.yaml.conftest import (
    TOOLS_DIR,
    get_all_tools_from_yaml,
    get_all_toolsets_from_yaml,
    load_yaml,
)

STORAGE_YAML = TOOLS_DIR / "storage.yaml"

EXPECTED_TOOLS = [
    "get_asp_info",
    "get_asp_job_info",
    "get_asp_vary_info",
    "get_disk_status",
    "get_disk_status_detailed",
    "get_temp_storage",
    "get_user_storage",
    "get_nvme_info",
    "get_locking_policy_info",
]


class TestStorageToolInventory:
    """Verify the expected set of curated storage tools."""

    def test_expected_tool_count(self) -> None:
        data = load_yaml(STORAGE_YAML)
        tools = get_all_tools_from_yaml(data)
        assert len(tools) == 9, f"Expected 9 tools, got {len(tools)}"

    def test_expected_tool_names(self) -> None:
        data = load_yaml(STORAGE_YAML)
        tools = get_all_tools_from_yaml(data)
        for name in EXPECTED_TOOLS:
            assert name in tools, f"Missing expected tool: {name}"

    def test_no_unexpected_tools(self) -> None:
        data = load_yaml(STORAGE_YAML)
        tools = get_all_tools_from_yaml(data)
        unexpected = set(tools.keys()) - set(EXPECTED_TOOLS)
        assert not unexpected, f"Unexpected tools found: {unexpected}"


class TestStorageToolQuality:
    """Verify all storage tools meet factory quality standards."""

    def test_all_tools_readonly(self) -> None:
        data = load_yaml(STORAGE_YAML)
        for name, tool in get_all_tools_from_yaml(data).items():
            assert tool.get("security", {}).get("readOnly") is True, (
                f"Tool '{name}' must have security.readOnly: true"
            )

    def test_all_tools_readonly_hint(self) -> None:
        data = load_yaml(STORAGE_YAML)
        for name, tool in get_all_tools_from_yaml(data).items():
            assert tool.get("annotations", {}).get("readOnlyHint") is True, (
                f"Tool '{name}' must have annotations.readOnlyHint: true"
            )

    def test_all_tools_have_domain(self) -> None:
        data = load_yaml(STORAGE_YAML)
        for name, tool in get_all_tools_from_yaml(data).items():
            domain = tool.get("annotations", {}).get("domain")
            assert domain == "storage", (
                f"Tool '{name}' domain should be 'storage', got '{domain}'"
            )

    def test_all_tools_have_category(self) -> None:
        data = load_yaml(STORAGE_YAML)
        for name, tool in get_all_tools_from_yaml(data).items():
            category = tool.get("annotations", {}).get("category")
            assert category, f"Tool '{name}' must have a non-empty annotations.category"

    def test_all_statements_have_fetch_first(self) -> None:
        data = load_yaml(STORAGE_YAML)
        for name, tool in get_all_tools_from_yaml(data).items():
            statement = tool.get("statement", "").upper()
            assert "FETCH FIRST" in statement, (
                f"Tool '{name}' statement must include FETCH FIRST clause"
            )

    def test_all_statements_have_order_by(self) -> None:
        data = load_yaml(STORAGE_YAML)
        for name, tool in get_all_tools_from_yaml(data).items():
            statement = tool.get("statement", "").upper()
            assert "ORDER BY" in statement, (
                f"Tool '{name}' statement must include ORDER BY clause"
            )


class TestStorageToolset:
    """Verify the storage_management toolset configuration."""

    def test_single_toolset(self) -> None:
        data = load_yaml(STORAGE_YAML)
        toolsets = get_all_toolsets_from_yaml(data)
        assert len(toolsets) == 1, f"Expected 1 toolset, got {len(toolsets)}"
        assert "storage_management" in toolsets

    def test_toolset_contains_all_tools(self) -> None:
        data = load_yaml(STORAGE_YAML)
        toolsets = get_all_toolsets_from_yaml(data)
        ts_tools = toolsets["storage_management"]["tools"]
        assert set(ts_tools) == set(EXPECTED_TOOLS)

    def test_toolset_has_title_and_description(self) -> None:
        data = load_yaml(STORAGE_YAML)
        toolsets = get_all_toolsets_from_yaml(data)
        ts = toolsets["storage_management"]
        assert ts.get("title"), "Toolset must have a title"
        assert ts.get("description"), "Toolset must have a description"
