"""docker-images.yml and the api Dockerfile agree on what ships in a release."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/docker-images.yml").read_text())


def _api_filter() -> list[str]:
    steps = WORKFLOW["jobs"]["detect-changes"]["steps"]
    step = next(s for s in steps if s.get("id") == "filter")
    return yaml.safe_load(step["with"]["filters"])["api"]


def _dockerignored() -> set[str]:
    lines = (ROOT / ".dockerignore").read_text().splitlines()
    return {
        ln.strip().rstrip("/") for ln in lines if ln.strip() and not ln.startswith("#")
    }


def test_api_filter_covers_every_package_in_the_image() -> None:
    # `COPY . .` ships every top-level package not in .dockerignore; a change
    # to one of them must rebuild ixora-api instead of re-tagging it.
    shipped = {
        p.name
        for p in ROOT.iterdir()
        if (p / "__init__.py").is_file() and p.name not in _dockerignored()
    }
    missing = {name for name in shipped if f"{name}/**" not in _api_filter()}
    assert not missing
    assert {".skills/**", "*.py"} <= set(_api_filter())


def test_release_never_moves_latest() -> None:
    text = (ROOT / ".github/workflows/docker-images.yml").read_text()
    assert ":latest" not in text


def test_api_image_carries_the_release_tag() -> None:
    build = next(
        s
        for s in WORKFLOW["jobs"]["build"]["steps"]
        if s.get("name") == "Build and push"
    )
    assert "IXORA_VERSION=${{ steps.tag.outputs.tag }}" in build["with"]["build-args"]
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert "ARG IXORA_VERSION=" in dockerfile
    assert "org.opencontainers.image.version=${IXORA_VERSION}" in dockerfile
    assert "IXORA_VERSION=${IXORA_VERSION}" in dockerfile.split("LABEL", 1)[1]
