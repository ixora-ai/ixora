from __future__ import annotations

from pathlib import Path

import pytest

from app.instances import InstancesConfigError, load_multi_instance_config


def _write(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    return path


def test_load_valid_multi_instance_config(tmp_path: Path) -> None:
    config = _write(
        tmp_path / "instances.yaml",
        """
redirect_root_to_default: true
default_instance: full
instances:
  - id: full
    name: Full
    mount_path: /full
    deployment_config: app/config/deployments/full.yaml
  - id: ops
    name: Ops
    mount_path: /ops
    deployment_config: app/config/deployments/operations.yaml
""".strip(),
    )
    loaded = load_multi_instance_config(config)
    assert loaded.default_instance_id == "full"
    assert len(loaded.instances) == 2
    assert loaded.instances[0].mount_path == "/full"


def test_reject_duplicate_mount_paths(tmp_path: Path) -> None:
    config = _write(
        tmp_path / "instances.yaml",
        """
instances:
  - id: a
    name: A
    mount_path: /same
    deployment_config: app/config/deployments/full.yaml
  - id: b
    name: B
    mount_path: /same
    deployment_config: app/config/deployments/full.yaml
""".strip(),
    )
    with pytest.raises(InstancesConfigError):
        load_multi_instance_config(config)
