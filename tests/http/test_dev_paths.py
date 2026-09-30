"""agno's API description is public only with ``RUNTIME_ENV=dev``
(``app.factory.require_credential_for_dev_paths``), ``/info`` always is, and
``app.multi_main``'s
``/instances`` needs a person's access token (``auth.dependencies``)."""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

import auth.dependencies
from app.factory import require_credential_for_dev_paths
from auth import issuer
from auth.dependencies import person_access_token
from auth.principals import Principal
from tests.http.conftest import Callers

MEMBER = Principal(uuid4(), "bob", "member", False, credential_id=str(uuid4()))


def _app() -> FastAPI:
    app = FastAPI()

    @app.get("/info")
    def _info() -> dict[str, str]:
        return {"os_version": "dev"}

    return app


@pytest.mark.parametrize("path", ["/openapi.json", "/docs"])
def test_outside_dev_they_need_a_credential(callers: Callers, path: str) -> None:
    app = callers.app(_app())
    require_credential_for_dev_paths(app)

    assert TestClient(app).get(path).status_code == 401
    member = TestClient(app, headers=callers.headers(MEMBER))
    assert member.get(path).status_code == 200


def test_info_is_public_outside_dev(callers: Callers) -> None:
    app = callers.app(_app())
    require_credential_for_dev_paths(app)

    assert TestClient(app).get("/info").status_code == 200


def test_in_dev_they_are_public(
    callers: Callers, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RUNTIME_ENV", "dev")
    app = callers.app(_app())
    require_credential_for_dev_paths(app)

    assert TestClient(app).get("/openapi.json").status_code == 200


def test_instances_needs_a_persons_access_token(
    callers: Callers, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        auth.dependencies, "get_principal_service", lambda: callers.store
    )
    app = FastAPI()

    @app.get("/instances", dependencies=[Depends(person_access_token)])
    def _instances() -> dict[str, list[str]]:
        return {"instances": []}

    client = TestClient(app)
    assert client.get("/instances").status_code == 401
    forged = issuer.issue("bob", "member", uuid4())  # no usable sign-in key
    assert (
        client.get("/instances", headers={"Authorization": f"Bearer {forged}"})
    ).status_code == 401
    assert client.get("/instances", headers=callers.headers(MEMBER)).status_code == 200
