"""Per-domain tests for the curated tool YAML files in tools/.

Each domain file must hold exactly its expected tools, every tool must be
read-only with the right annotations and a bounded, ordered statement, and
the file must define one toolset that contains all of its tools.
"""

from __future__ import annotations

import pytest

from tests.yaml.conftest import (
    TOOLS_DIR,
    get_all_tools_from_yaml,
    get_all_toolsets_from_yaml,
    load_yaml,
)

# (yaml file, annotations.domain, toolset name, expected tools)
DOMAINS: list[tuple[str, str, str, list[str]]] = [
    (
        "application.yaml",
        "application",
        "application_services",
        [
            "list_commands",
            "list_data_areas",
            "get_data_area_value",
            "list_data_queues",
            "list_environment_variables",
            "list_programs",
            "list_exit_programs",
            "list_watches",
        ],
    ),
    (
        "backup.yaml",
        "backup",
        "backup_recovery",
        [
            "get_save_file_info",
            "get_save_file_objects_view",
            "get_save_file_objects_detail",
            "get_media_library_info",
            "get_tape_cartridge_info",
        ],
    ),
    (
        "communication.yaml",
        "communication",
        "communication_services",
        [
            "get_netstat_info",
            "get_netstat_interface_info",
            "get_netstat_job_info",
            "get_netstat_route_info",
            "get_http_server_info",
            "get_tcpip_info",
            "get_network_attribute_info",
            "get_time_protocol_info",
        ],
    ),
    (
        "db-application.yaml",
        "db-application",
        "db_application",
        [
            "list_sql_error_log",
            "parse_sql_statement",
            "get_sqlcode_info",
            "delimit_name",
        ],
    ),
    (
        "db-performance.yaml",
        "db-performance",
        "db_performance",
        [
            "get_database_monitor_info",
            "get_query_supervisor_thresholds",
            "get_active_query_info",
            "get_mti_info",
        ],
    ),
    (
        "db-utility.yaml",
        "db-utility",
        "db_utility",
        [
            "list_sysfiles",
            "get_member_statistics",
            "analyze_catalog",
            "compare_file",
            "find_related_objects",
            "validate_data",
        ],
    ),
    (
        "migration.yaml",
        "migration",
        "migration_monitoring",
        [
            "get_migration_manager_info",
            "list_library_migration",
            "list_ifs_migration",
            "list_migrated_libraries",
            "list_migrated_ifs",
            "get_data_compression_factor",
            "estimate_final_sync_time",
            "check_migration_network_bandwidth",
        ],
    ),
    (
        "mirror.yaml",
        "mirror",
        "mirror_monitoring",
        [
            "list_mirror_status",
            "list_mirror_cluster",
            "list_mirror_health_monitor",
            "list_mirror_takeover",
            "list_nrg_info",
            "list_nrg_links",
            "list_rdma_links",
            "list_replication_criteria",
            "list_resync_status",
            "list_mirror_flight_recorder",
        ],
    ),
    (
        "spool.yaml",
        "spool",
        "spool_management",
        [
            "list_output_queues",
            "list_output_queue_entries",
            "list_output_queue_entries_basic",
            "get_spooled_file_info",
            "read_spooled_file_data",
            "top_spool_consumers",
            "get_printer_file_info",
        ],
    ),
    (
        "storage.yaml",
        "storage",
        "storage_management",
        [
            "get_asp_info",
            "get_asp_job_info",
            "get_asp_vary_info",
            "get_disk_status",
            "get_disk_status_detailed",
            "get_temp_storage",
            "get_user_storage",
            "get_nvme_info",
            "get_locking_policy_info",
        ],
    ),
    (
        "system-config.yaml",
        "system-config",
        "system_configuration",
        [
            "get_hardware_resources",
            "get_hardware_resource_detail",
            "get_configuration_status",
            "get_service_tools_server",
            "get_license_info",
            "get_software_products",
            "check_product_options",
            "get_jvm_info",
            "get_jvm_detail",
        ],
    ),
]

pytestmark = pytest.mark.parametrize(
    ("yaml_file", "domain", "toolset", "expected_tools"),
    DOMAINS,
    ids=[row[0] for row in DOMAINS],
)


class TestDomainToolInventory:
    """Verify the expected set of curated tools."""

    def test_expected_tool_count(
        self, yaml_file: str, domain: str, toolset: str, expected_tools: list[str]
    ) -> None:
        tools = get_all_tools_from_yaml(load_yaml(TOOLS_DIR / yaml_file))
        expected = len(expected_tools)
        assert len(tools) == expected, f"Expected {expected} tools, got {len(tools)}"

    def test_expected_tool_names(
        self, yaml_file: str, domain: str, toolset: str, expected_tools: list[str]
    ) -> None:
        tools = get_all_tools_from_yaml(load_yaml(TOOLS_DIR / yaml_file))
        for name in expected_tools:
            assert name in tools, f"Missing expected tool: {name}"

    def test_no_unexpected_tools(
        self, yaml_file: str, domain: str, toolset: str, expected_tools: list[str]
    ) -> None:
        tools = get_all_tools_from_yaml(load_yaml(TOOLS_DIR / yaml_file))
        unexpected = set(tools.keys()) - set(expected_tools)
        assert not unexpected, f"Unexpected tools found: {unexpected}"


class TestDomainToolQuality:
    """Verify all tools meet factory quality standards."""

    def test_all_tools_readonly(
        self, yaml_file: str, domain: str, toolset: str, expected_tools: list[str]
    ) -> None:
        data = load_yaml(TOOLS_DIR / yaml_file)
        for name, tool in get_all_tools_from_yaml(data).items():
            assert "confirm" not in tool and "security" not in tool, (
                f"Tool '{name}' must be a read: no confirm, no security"
            )

    def test_all_tools_readonly_hint(
        self, yaml_file: str, domain: str, toolset: str, expected_tools: list[str]
    ) -> None:
        data = load_yaml(TOOLS_DIR / yaml_file)
        for name, tool in get_all_tools_from_yaml(data).items():
            assert tool.get("annotations", {}).get("readOnlyHint") is True, (
                f"Tool '{name}' must have annotations.readOnlyHint: true"
            )

    def test_all_tools_have_domain(
        self, yaml_file: str, domain: str, toolset: str, expected_tools: list[str]
    ) -> None:
        data = load_yaml(TOOLS_DIR / yaml_file)
        for name, tool in get_all_tools_from_yaml(data).items():
            actual = tool.get("annotations", {}).get("domain")
            assert actual == domain, (
                f"Tool '{name}' domain should be '{domain}', got '{actual}'"
            )

    def test_all_tools_have_category(
        self, yaml_file: str, domain: str, toolset: str, expected_tools: list[str]
    ) -> None:
        data = load_yaml(TOOLS_DIR / yaml_file)
        for name, tool in get_all_tools_from_yaml(data).items():
            category = tool.get("annotations", {}).get("category")
            assert category, f"Tool '{name}' must have a non-empty annotations.category"

    def test_all_statements_have_fetch_first(
        self, yaml_file: str, domain: str, toolset: str, expected_tools: list[str]
    ) -> None:
        data = load_yaml(TOOLS_DIR / yaml_file)
        for name, tool in get_all_tools_from_yaml(data).items():
            statement = tool.get("statement", "").upper()
            assert "FETCH FIRST" in statement, (
                f"Tool '{name}' statement must include FETCH FIRST clause"
            )

    def test_all_statements_have_order_by(
        self, yaml_file: str, domain: str, toolset: str, expected_tools: list[str]
    ) -> None:
        data = load_yaml(TOOLS_DIR / yaml_file)
        for name, tool in get_all_tools_from_yaml(data).items():
            statement = tool.get("statement", "").upper()
            assert "ORDER BY" in statement, (
                f"Tool '{name}' statement must include ORDER BY clause"
            )


class TestDomainToolset:
    """Verify the toolset configuration."""

    def test_single_toolset(
        self, yaml_file: str, domain: str, toolset: str, expected_tools: list[str]
    ) -> None:
        toolsets = get_all_toolsets_from_yaml(load_yaml(TOOLS_DIR / yaml_file))
        assert len(toolsets) == 1, f"Expected 1 toolset, got {len(toolsets)}"
        assert toolset in toolsets

    def test_toolset_contains_all_tools(
        self, yaml_file: str, domain: str, toolset: str, expected_tools: list[str]
    ) -> None:
        toolsets = get_all_toolsets_from_yaml(load_yaml(TOOLS_DIR / yaml_file))
        assert set(toolsets[toolset]["tools"]) == set(expected_tools)

    def test_toolset_has_title_and_description(
        self, yaml_file: str, domain: str, toolset: str, expected_tools: list[str]
    ) -> None:
        toolsets = get_all_toolsets_from_yaml(load_yaml(TOOLS_DIR / yaml_file))
        ts = toolsets[toolset]
        assert ts.get("title"), "Toolset must have a title"
        assert ts.get("description"), "Toolset must have a description"
