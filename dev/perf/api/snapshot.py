"""Save what the catalog routes answer, to compare two builds:
``snapshot.py DIR``, then ``diff -r before after``.

Bodies are saved as an admin and as a member, in the order the API sends them.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from client import admin, member

PATHS = {
    "agents": "/agents",
    "agents-page": "/agents?limit=20&page=2",
    "agents-runtime": "/agents:runtime",
    "teams": "/teams",
    "team": "/teams/team-000",
    "agent": "/agents/perf-0100",
    "agent-inspect": "/agents/perf-0100/inspect",
    "agent-runtime": "/agents/perf-0100/runtime",
    "components": "/components?limit=100",
}

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
for who, client in (("admin", admin()), ("member", member())):
    for name, path in PATHS.items():
        _, status, content = client.send("GET", path)
        body = json.dumps(json.loads(content), indent=1, sort_keys=True)
        (out / f"{who}-{name}.json").write_text(f"{status}\n{body}\n")
