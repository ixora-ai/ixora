"""Ixora Assistant knows the CLI exists and searches the docs for commands."""

from __future__ import annotations

import json

import httpx

from app import assistant_platform as platform

RESULT = '# Search results for "trace"\n' + "".join(
    f"\n## Section {n}\n\nSource: https://docs.example/p{n}\n\nixora traces get\n"
    + "x" * 5000
    for n in range(8)
)


def test_manager_gets_the_instructions_and_the_docs_tool():
    from app.company import company_options

    manager = company_options()["manager"]
    assert manager.instructions.endswith(platform.PLATFORM_INSTRUCTIONS)
    assert platform.search_ixora_docs in manager.tools


def test_instructions_name_no_subcommand():
    # Commands come from the documentation, so the prompt cannot go stale.
    assert "ixora traces" not in platform.PLATFORM_INSTRUCTIONS
    assert "search_ixora_docs" in platform.PLATFORM_INSTRUCTIONS
    assert "Never say you ran a CLI command" in platform.PLATFORM_INSTRUCTIONS


def test_search_asks_the_docs_site_and_keeps_the_best_sections(monkeypatch):
    asked = []

    def get(url, **kwargs):
        asked.append((url, kwargs["params"]))
        return httpx.Response(200, text=RESULT, request=httpx.Request("GET", url))

    monkeypatch.setattr(platform.httpx, "get", get)
    found = platform.search_ixora_docs("token usage of a trace")
    assert asked == [(platform.DOCS_SEARCH_URL, {"q": "token usage of a trace"})]
    assert found.count("\n## Section") == 5
    assert "## Section 0" in found and "ixora traces get" in found
    assert len(found) < 5 * 3100


def test_an_unreachable_site_is_an_error_result(monkeypatch):
    def get(url, **kwargs):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(platform.httpx, "get", get)
    assert "error" in json.loads(platform.search_ixora_docs("traces"))
