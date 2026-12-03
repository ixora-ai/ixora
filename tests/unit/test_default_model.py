"""The platform default model in one process (``runtime.models``): the stored
value through a snapshot of at most ``DEFAULT_MODEL_TTL`` seconds, the
environment fallback, and applying a change to the holders built from the
default. ``tests/integration/test_default_model.py`` runs the writes against
Postgres."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest

import agents.base as base
import agents.utils.web_context as web_context
import learning.factory as learning_factory
import runtime.models as models_mod
from runtime.models import (
    DEFAULT_MODEL_TTL,
    DefaultModel,
    code_model,
    default_model,
    sync_default_model,
)

ENV = "anthropic:claude-env"
NEW = "anthropic:claude-new"


class _Store:
    """The stored ``default_model`` value, with its reads counted."""

    def __init__(self) -> None:
        self.model: str | None = None
        self.reads = 0

    def read(self, db: Any) -> str | None:
        self.reads += 1
        return self.model


class _Engine:
    @contextmanager
    def connect(self):  # type: ignore[no-untyped-def]
        yield None


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    now = [100.0]
    monkeypatch.setattr(models_mod, "time", SimpleNamespace(monotonic=lambda: now[0]))
    return now


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, clock: list[float]) -> _Store:
    fake = _Store()
    monkeypatch.setattr(models_mod, "get_engine", _Engine)
    monkeypatch.setattr(models_mod, "_read_stored_default", fake.read)
    monkeypatch.setattr(models_mod, "_snapshot", None)
    monkeypatch.setattr(models_mod, "_warned", None)
    monkeypatch.setattr(models_mod, "_applied", None)
    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: [ENV, NEW])
    monkeypatch.setattr(models_mod, "environment_default_model_id", lambda: ENV)
    monkeypatch.setattr(base, "DEFAULT_MODEL_ID", ENV)
    monkeypatch.setattr(base, "_stored_default", None)
    return fake


def test_with_nothing_stored_the_environment_default_applies(store: _Store) -> None:
    assert default_model() == DefaultModel(ENV, "environment")
    assert models_mod.default_model_id() == ENV


def test_a_stored_default_wins_through_a_snapshot(
    store: _Store, clock: list[float]
) -> None:
    store.model = NEW

    assert default_model() == DefaultModel(NEW, "api")
    assert default_model() == DefaultModel(NEW, "api")
    assert store.reads == 1

    clock[0] += DEFAULT_MODEL_TTL
    default_model()
    assert store.reads == 2

    default_model(fresh=True)
    assert store.reads == 3


def test_a_stored_default_that_left_the_catalog_falls_back_with_one_warning(
    store: _Store, caplog: pytest.LogCaptureFixture
) -> None:
    store.model = "openai:gone"

    assert default_model(fresh=True) == DefaultModel(ENV, "environment")
    assert default_model(fresh=True) == DefaultModel(ENV, "environment")

    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert [r.getMessage() for r in warnings] == [
        "The default model 'openai:gone' is no longer in the catalog; using the "
        f"environment default '{ENV}'"
    ]


def test_a_stored_default_that_no_longer_builds_falls_back(
    store: _Store, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def _build(model_id: str) -> Any:
        raise ValueError("no provider")

    monkeypatch.setattr(models_mod, "build_model", _build)
    store.model = NEW

    assert default_model(fresh=True) == DefaultModel(ENV, "environment")
    assert "no longer builds (no provider)" in caplog.text


def _component(model: Any) -> SimpleNamespace:
    return SimpleNamespace(
        obj=SimpleNamespace(model=model, memory_manager=None), default_model=model
    )


def test_a_change_applies_once_to_the_holders_on_the_default(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    on_default = _component(base.get_model())
    overridden = _component(base.get_model("anthropic:claude-override"))
    monkeypatch.setattr(
        models_mod, "all_code_components", lambda: [on_default, overridden]
    )
    followed: list[str] = []
    monkeypatch.setattr(
        learning_factory,
        "follow_default_model",
        lambda build: followed.append(f"learning {build().id}"),
    )
    monkeypatch.setattr(
        web_context,
        "follow_default_model",
        lambda build: followed.append(f"web {build().id}"),
    )

    store.model = NEW
    sync_default_model()

    assert on_default.obj.model.id == "claude-new"
    assert base.on_default(on_default.obj.model)
    assert overridden.obj.model.id == "claude-override"
    assert followed == ["learning claude-new", "web claude-new"]

    sync_default_model(fresh=True)  # unchanged: nothing to apply
    assert len(followed) == 2

    store.model = None
    sync_default_model(fresh=True)

    assert on_default.obj.model.id == "claude-env"
    assert followed[2:] == ["learning claude-env", "web claude-env"]


def _follow_nothing(monkeypatch: pytest.MonkeyPatch, holder: SimpleNamespace) -> None:
    monkeypatch.setattr(models_mod, "all_code_components", lambda: [holder])
    monkeypatch.setattr(learning_factory, "follow_default_model", lambda build: None)
    monkeypatch.setattr(web_context, "follow_default_model", lambda build: None)


def test_a_poll_that_read_before_a_write_does_not_undo_it(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The poller reads A; a write stores B and syncs while that read is in
    flight; the poller finishes. B stays applied and in the snapshot."""
    import threading

    holder = _component(base.get_model())
    _follow_nothing(monkeypatch, holder)
    store.model = "anthropic:claude-a"
    monkeypatch.setattr(
        models_mod, "catalog_model_ids", lambda: [ENV, NEW, "anthropic:claude-a"]
    )
    in_read, release = threading.Event(), threading.Event()

    def _read(db: Any) -> str | None:
        stored = store.model
        if threading.current_thread().name == "poller":
            in_read.set()
            assert release.wait(5)
        return stored

    monkeypatch.setattr(models_mod, "_read_stored_default", _read)
    poller = threading.Thread(
        target=sync_default_model, kwargs={"fresh": True}, name="poller"
    )
    poller.start()
    assert in_read.wait(5)

    store.model = NEW  # the write commits, then syncs as set_default does
    models_mod._invalidate_default()
    writer = threading.Thread(target=sync_default_model, kwargs={"fresh": True})
    writer.start()
    writer.join(0.2)  # the writer waits for the poller's apply to finish
    release.set()
    poller.join(5)
    writer.join(5)

    assert models_mod._applied == NEW
    assert holder.obj.model.id == "claude-new"
    assert default_model() == DefaultModel(NEW, "api")


def test_a_read_that_straddles_a_write_does_not_hide_it_from_the_writer(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A request reads the old value while a write commits; its stale
    snapshot is not kept, so the writer's sync applies the new value."""
    holder = _component(base.get_model())
    _follow_nothing(monkeypatch, holder)

    def _read(db: Any) -> str | None:
        stored = store.model
        store.model = NEW  # the write commits during this read
        models_mod._invalidate_default()
        return stored

    monkeypatch.setattr(models_mod, "_read_stored_default", _read)
    assert default_model() == DefaultModel(ENV, "environment")
    monkeypatch.setattr(models_mod, "_read_stored_default", store.read)

    assert default_model() == DefaultModel(NEW, "api")  # the stale read was dropped
    sync_default_model(fresh=True)

    assert models_mod._applied == NEW
    assert holder.obj.model.id == "claude-new"
    assert default_model() == DefaultModel(NEW, "api")


def test_clearing_an_override_restores_the_current_default(store: _Store) -> None:
    base.use_stored_default(NEW)

    assert code_model(_component(base.get_model())).id == "claude-new"
    pinned = _component(base.get_model("anthropic:claude-code"))
    assert code_model(pinned) is pinned.default_model


def test_the_poller_applies_a_fresh_read_every_ttl(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import asyncio

    sleeps: list[float] = []
    reads: list[bool] = []

    async def _sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 3:
            raise asyncio.CancelledError

    async def _to_thread(func: Any, **kwargs: Any) -> None:
        reads.append(kwargs["fresh"])
        if len(reads) == 1:
            raise OSError("database unreachable")

    monkeypatch.setattr(
        models_mod, "asyncio", SimpleNamespace(sleep=_sleep, to_thread=_to_thread)
    )

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(models_mod.poll_default_model())

    assert sleeps == [DEFAULT_MODEL_TTL] * 3
    assert reads == [True, True]  # a failed read does not stop the poller
    assert "Could not read the default model: database unreachable" in caplog.text
