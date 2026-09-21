"""Unit tests for ``parse_mcp_tools.parse_yaml_tools`` and ``main``.

Golden-file tests against ``tests/fixtures/yaml_inputs/`` — any YAML→JSON
regression breaks the suite. Edge cases (empty dir, malformed YAML,
duplicates, commented-out tools) use ``tmp_path``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from parse_mcp_tools import main, parse_yaml_tools

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
GOLDEN_INPUTS = FIXTURES / "yaml_inputs"
GOLDEN_EXPECTED = FIXTURES / "yaml_expected" / "toolsets.json"


class TestGoldenFile:
    def test_known_yaml_inputs_produce_expected_json(self) -> None:
        toolsets, errors = parse_yaml_tools(GOLDEN_INPUTS)
        # Schema validation isn't run here (schema=None), so no errors expected
        assert errors == []
        expected = json.loads(GOLDEN_EXPECTED.read_text())
        assert toolsets == expected, (
            "Output diverged from golden file. "
            "If intentional, regenerate via:\n  uv run python -c "
            '"import json; from pathlib import Path; '
            "from parse_mcp_tools import parse_yaml_tools; "
            "p = Path('tests/fixtures/yaml_inputs'); "
            "ts, _ = parse_yaml_tools(p); "
            "Path('tests/fixtures/yaml_expected/toolsets.json').write_text("
            "json.dumps(ts, indent=2, sort_keys=True) + '\\n')\""
        )


class TestEdgeCases:
    def test_empty_directory_returns_empty(self, tmp_path: Path) -> None:
        toolsets, errors = parse_yaml_tools(tmp_path)
        assert toolsets == {}
        assert errors == []

    def test_yaml_parse_error_recorded(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.yaml"
        bad.write_text("key: value\n  bad-indent: oops:\n")
        toolsets, errors = parse_yaml_tools(tmp_path)
        assert toolsets == {}
        assert any("YAML parse error" in e for e in errors)

    def test_non_dict_root_recorded(self, tmp_path: Path) -> None:
        f = tmp_path / "list.yaml"
        f.write_text("- just\n- a\n- list\n")
        toolsets, errors = parse_yaml_tools(tmp_path)
        assert toolsets == {}
        assert any("YAML mapping" in e for e in errors)

    def test_other_files_succeed_when_one_fails(self, tmp_path: Path) -> None:
        good = tmp_path / "good.yaml"
        good.write_text(
            "tools:\n"
            "  good_tool:\n"
            "    description: ok\n"
            "    statement: SELECT 1\n"
            "toolsets:\n"
            "  good-set:\n"
            "    tools: [good_tool]\n"
        )
        bad = tmp_path / "bad.yaml"
        bad.write_text("- not a mapping\n")
        toolsets, errors = parse_yaml_tools(tmp_path)
        assert "good-set" in toolsets
        assert any("YAML mapping" in e for e in errors)

    def test_commented_tools_filtered(self, tmp_path: Path) -> None:
        f = tmp_path / "x.yaml"
        f.write_text(
            "tools:\n"
            "  real_tool:\n"
            "    statement: SELECT 1\n"
            "toolsets:\n"
            "  ts:\n"
            "    tools: [real_tool, '#commented_tool']\n"
        )
        toolsets, _ = parse_yaml_tools(tmp_path)
        assert toolsets["ts"]["tools"] == ["real_tool"]

    def test_disabled_tools_stay_defined_but_leave_toolsets(
        self, tmp_path: Path
    ) -> None:
        f = tmp_path / "x.yaml"
        f.write_text(
            "tools:\n"
            "  on_tool:\n"
            "    description: on\n"
            "    statement: SELECT 1\n"
            "  off_tool:\n"
            "    enabled: false\n"
            "    description: off\n"
            "    statement: SELECT 2\n"
            "toolsets:\n"
            "  ts:\n"
            "    tools: [on_tool, off_tool]\n"
        )
        toolsets, errors = parse_yaml_tools(tmp_path)
        assert errors == []  # the reference is still valid
        assert toolsets["ts"]["tools"] == ["on_tool"]
        assert "off_tool" not in toolsets["ts"]["tool_metadata"]

    def test_duplicate_toolset_recorded(self, tmp_path: Path) -> None:
        body = (
            "tools:\n"
            "  t:\n"
            "    statement: SELECT 1\n"
            "toolsets:\n"
            "  shared:\n"
            "    tools: [t]\n"
        )
        (tmp_path / "a.yaml").write_text(body)
        (tmp_path / "b.yaml").write_text(body)
        toolsets, errors = parse_yaml_tools(tmp_path)
        assert "shared" in toolsets
        assert any("Duplicate toolset" in e for e in errors)

    def test_toolset_metadata_extracted(self, tmp_path: Path) -> None:
        f = tmp_path / "x.yaml"
        f.write_text(
            "tools:\n"
            "  t:\n"
            "    description: A tool\n"
            "    parameters:\n"
            "      - name: p\n"
            "        type: string\n"
            "    statement: SELECT 1\n"
            "toolsets:\n"
            "  set:\n"
            "    title: My Toolset\n"
            "    description: Does things\n"
            "    tools: [t]\n"
        )
        toolsets, _ = parse_yaml_tools(tmp_path)
        entry = toolsets["set"]
        assert entry["title"] == "My Toolset"
        assert entry["description"] == "Does things"
        assert entry["source"] == "x.yaml"
        assert "t" in entry["tool_metadata"]
        assert entry["tool_metadata"]["t"]["description"] == "A tool"

    def test_yml_extension_supported(self, tmp_path: Path) -> None:
        f = tmp_path / "x.yml"
        f.write_text(
            "tools:\n  t:\n    statement: SELECT 1\ntoolsets:\n  s:\n    tools: [t]\n"
        )
        toolsets, _ = parse_yaml_tools(tmp_path)
        assert "s" in toolsets

    def test_non_dict_toolset_skipped(self, tmp_path: Path) -> None:
        f = tmp_path / "x.yaml"
        f.write_text("toolsets:\n  good:\n    tools: []\n  bad: not-a-dict\n")
        toolsets, _ = parse_yaml_tools(tmp_path)
        assert "good" in toolsets
        assert "bad" not in toolsets


class TestSchemaValidation:
    def test_schema_errors_reported(self, tmp_path: Path) -> None:
        f = tmp_path / "x.yaml"
        # Missing required fields per schema
        f.write_text("tools: {}\ntoolsets: {}\n")
        schema = {
            "type": "object",
            "required": ["sources"],
            "properties": {"sources": {"type": "object"}},
        }
        _, errors = parse_yaml_tools(tmp_path, schema=schema)
        assert any("sources" in e or "required" in e.lower() for e in errors)

    def test_schema_none_skips_validation(self, tmp_path: Path) -> None:
        f = tmp_path / "x.yaml"
        f.write_text(
            "tools:\n  t:\n    statement: SELECT 1\ntoolsets:\n  s:\n    tools: [t]\n"
        )
        _, errors = parse_yaml_tools(tmp_path, schema=None)
        assert errors == []


class TestMain:
    """Exercise the CLI entry point — covers argparse, file IO, exit codes."""

    def _run(self, argv: list[str], monkeypatch: pytest.MonkeyPatch) -> int | None:
        monkeypatch.setattr(sys, "argv", ["parse_mcp_tools.py", *argv])
        try:
            main()
            return 0
        except SystemExit as e:
            return int(e.code) if e.code is not None else 0

    def test_main_writes_output_json(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Set up a small valid YAML fixture
        (tmp_path / "good.yaml").write_text(
            "tools:\n  t:\n    statement: SELECT 1\ntoolsets:\n  s:\n    tools: [t]\n"
        )
        output = tmp_path / "out.json"
        rc = self._run(
            [
                "--tools-dir",
                str(tmp_path),
                "--output",
                str(output),
                "--skip-validation",
            ],
            monkeypatch,
        )
        assert rc == 0
        assert output.is_file()
        data = json.loads(output.read_text())
        assert "s" in data
        assert data["s"]["tools"] == ["t"]

    def test_main_skip_validation(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "x.yaml").write_text(
            "tools:\n  t:\n    statement: SELECT 1\ntoolsets:\n  s:\n    tools: [t]\n"
        )
        output = tmp_path / "out.json"
        rc = self._run(
            [
                "--tools-dir",
                str(tmp_path),
                "--output",
                str(output),
                "--skip-validation",
            ],
            monkeypatch,
        )
        assert rc == 0

    def test_main_invalid_tools_dir_exits_nonzero(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        rc = self._run(
            [
                "--tools-dir",
                str(tmp_path / "does-not-exist"),
                "--output",
                str(tmp_path / "out.json"),
            ],
            monkeypatch,
        )
        assert rc == 1

    def test_main_validation_failure_exits_nonzero(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Write YAML that fails the real schema (missing required sources)
        (tmp_path / "bad.yaml").write_text("- not-a-mapping\n")
        output = tmp_path / "out.json"
        rc = self._run(
            [
                "--tools-dir",
                str(tmp_path),
                "--output",
                str(output),
                "--skip-validation",
            ],
            monkeypatch,
        )
        # Validation skipped, but the YAML is still invalid (non-dict root)
        # → recorded as error → exit code 1
        assert rc == 1

    def test_main_missing_schema_warns(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "x.yaml").write_text(
            "tools:\n  t:\n    statement: SELECT 1\ntoolsets:\n  s:\n    tools: [t]\n"
        )
        rc = self._run(
            [
                "--tools-dir",
                str(tmp_path),
                "--output",
                str(tmp_path / "out.json"),
                "--schema",
                str(tmp_path / "no-schema.json"),
            ],
            monkeypatch,
        )
        # Schema missing → skips validation but otherwise succeeds
        assert rc == 0
