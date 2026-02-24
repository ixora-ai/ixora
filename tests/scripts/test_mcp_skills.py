"""Test MCP client for verifying agent skill resources on a running AgentOS server.

Usage:
    uv run python tests/scripts/test_mcp_skills.py                           # default: http://localhost:8000/mcp
    uv run python tests/scripts/test_mcp_skills.py http://localhost:8000/mcp  # custom URL
"""

from __future__ import annotations

import asyncio
import json
import sys
from os import getenv

import httpx
from dotenv import load_dotenv
from fastmcp import Client

load_dotenv()


async def main(server_url: str) -> None:
    print(f"Connecting to {server_url} ...\n")

    # Build auth from AUTH_MASTER_KEY env var
    api_key = getenv("AUTH_MASTER_KEY", "")
    auth: httpx.Auth | None = None
    if api_key:
        auth = httpx.Auth  # placeholder — use BearerAuth below
        print("Using AUTH_MASTER_KEY for authentication\n")
    else:
        print("Warning: AUTH_MASTER_KEY not set — requests may fail with 401\n")

    # httpx built-in bearer auth
    class BearerAuth(httpx.Auth):
        def __init__(self, token: str) -> None:
            self.token = token

        def auth_flow(self, request: httpx.Request):  # type: ignore[override]
            request.headers["Authorization"] = f"Bearer {self.token}"
            yield request

    auth = BearerAuth(api_key) if api_key else None

    async with Client(server_url, auth=auth) as client:
        # ── 1. List all resources ──────────────────────────────────────
        resources = await client.list_resources()
        print(f"=== Resources ({len(resources)}) ===")
        for r in resources:
            print(f"  {r.uri}  ({r.mimeType or 'text/plain'})")
        print()

        if not resources:
            print("No resources found. Is _patch_mcp_skills loaded?")
            return

        # ── 2. Read the agent catalog ──────────────────────────────────
        catalog_uri = "agent://catalog"
        print(f"=== Reading {catalog_uri} ===")
        result = await client.read_resource(catalog_uri)
        catalog_text = result[0].text if hasattr(result[0], "text") else str(result[0])
        catalog = json.loads(catalog_text)
        print(f"  Agents:    {len(catalog.get('agents', []))}")
        print(f"  Teams:     {len(catalog.get('teams', []))}")
        print(f"  Workflows: {len(catalog.get('workflows', []))}")
        print()

        # ── 3. Read first agent's skill doc ────────────────────────────
        agents = catalog.get("agents", [])
        if agents:
            first = agents[0]
            aid = first["id"]

            skill_uri = f"agent://{aid}/skill"
            print(f"=== Reading {skill_uri} ===")
            result = await client.read_resource(skill_uri)
            skill_text = result[0].text if hasattr(result[0], "text") else str(result[0])
            # Show first 40 lines
            lines = skill_text.split("\n")
            for line in lines[:40]:
                print(f"  {line}")
            if len(lines) > 40:
                print(f"  ... ({len(lines) - 40} more lines)")
            print()

            tools_uri = f"agent://{aid}/tools"
            print(f"=== Reading {tools_uri} ===")
            result = await client.read_resource(tools_uri)
            tools_text = result[0].text if hasattr(result[0], "text") else str(result[0])
            tool_names = json.loads(tools_text)
            print(f"  Tools: {tool_names}")
            print()

        # ── 4. List tools (existing AgentOS tools) ────────────────────
        tools = await client.list_tools()
        print(f"=== Tools ({len(tools)}) ===")
        for t in tools:
            print(f"  {t.name}: {(t.description or '')[:80]}")

    print("\nDone.")


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000/mcp"
    asyncio.run(main(url))
