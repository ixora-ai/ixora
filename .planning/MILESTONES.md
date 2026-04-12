# Milestones

## v1.0 Release Pipeline & Deployment Hardening (Shipped: 2026-04-12)

**Phases completed:** 3 phases, 5 plans, 6 tasks

**Key accomplishments:**

- Selective CI builds — only rebuilds images for services that changed, re-tags unchanged images (~70% build time reduction)
- Version manifest (versions.json) published as GitHub Release asset with per-image digests and change flags
- Single-command release via workflow_dispatch with semver bump, tag creation, and selective-build-aware verification
- CLI upgrade hardening — pull-before-update ordering, automatic rollback on failure, health validation, previous version tracking

---
