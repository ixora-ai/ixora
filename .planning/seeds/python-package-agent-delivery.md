---
title: Python Package Agent Delivery
trigger_condition: Container rebuild cycle becomes a bottleneck — 3+ agent releases/week with client complaints about pull frequency or download size
planted_date: 2026-04-11
---

# Python Package Agent Delivery

## When to Trigger

- Agent releases exceed 3/week consistently
- Clients complain about image pull size or frequency
- Need to deliver agent updates without any container restart

## Approach

Publish `ixora-agents` as a private Python package. Distribute via GitHub Releases (attach `.whl` file) — no package registry needed.

### Release Flow

```
fix agent → merge → CI builds .whl → attaches to GitHub Release
    → ixora agents upgrade → gh release download → pip install ./ixora_agents-x.y.z.whl
```

### Key Design Points

- **Private distribution:** `.whl` attached to private GitHub Releases. `gh release download` authenticates with existing tokens. No `pip.conf` or `--extra-index-url` needed.
- **Dependency management:** `pyproject.toml` declares agent deps. `pip install` resolves transitively.
- **Air-gapped:** Ship `.whl` file directly. Single artifact, fully offline install.
- **Rollback:** `pip install ixora-agents==0.3.1` to pin or rollback.
- **CLI integration:** New `ixora agents` subcommand tree: `upgrade`, `version`, `install`, `rollback`.

### Container Integration

- Agent code installed into the container via volume mount or pip install
- Container image becomes the "platform" — Python runtime, system deps, AgentOS framework
- Agent package is the "payload" — hot-swappable without image rebuild

### Research Already Done

- Compared Python package vs GitHub Release tarball vs OCI artifacts
- Python package wins on dependency management, versioning, rollback, air-gapped support
- Hybrid approach (publish to registry + attach .whl to releases) is best of both worlds if registry is needed later
