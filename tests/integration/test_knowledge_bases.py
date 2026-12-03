"""Knowledge bases people create (``knowledge.bases``) on real Postgres with
pgvector: create, registration with a running AgentOS (faked), shared reads,
names and limits, the built-in refusals, set-embedder's re-embedding, remove,
and loading at boot.

The embedders are fakes that hash words into the dimensions their model
string names (``fake:8`` has 8), so nothing reaches a network.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from agno.knowledge import Knowledge
from agno.knowledge.embedder.base import Embedder
from agno.registry import Registry
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

import knowledge.bases as bases
from agents.base import EMBEDDER_MODEL
from auth.principals import Principal
from tests.integration.conftest import add_principal

DEVUSER = Principal(UUID(int=11), "devuser", "member", False)
OPSUSER = Principal(UUID(int=12), "opsuser", "member", False)
ADMIN = Principal(UUID(int=13), "admin", "admin", True)
BUILTIN_TABLE = "kbtest_builtin"


@dataclass
class _HashEmbedder(Embedder):
    """Each word adds 1 to a dimension picked by its hash."""

    fail_after: int | None = None
    calls: int = 0

    def get_embedding(self, text: str) -> list[float]:
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise RuntimeError("embedding server went away")
        vector = [0.0] * (self.dimensions or 1)
        for word in text.lower().split():
            digest = hashlib.sha256(word.strip(".,").encode()).digest()
            vector[digest[0] % len(vector)] += 1.0
        return vector

    def get_embedding_and_usage(self, text: str) -> tuple[list[float], Any]:
        return self.get_embedding(text), None

    async def async_get_embedding(self, text: str) -> list[float]:
        return self.get_embedding(text)

    async def async_get_embedding_and_usage(self, text: str) -> tuple[list[float], Any]:
        return self.get_embedding(text), None


def _fake_embedder(model: str, *, dimensions: int | None = None) -> _HashEmbedder:
    provider, _, rest = model.partition(":")
    if provider != "fake" or not rest:
        raise ValueError(f"Unsupported embedding provider '{provider}'")
    size, _, flag = rest.partition("-")
    embedder = _HashEmbedder(
        dimensions=dimensions or int(size),
        enable_batch=False,
        fail_after=2 if flag == "flaky" else None,
    )
    setattr(embedder, EMBEDDER_MODEL, model)
    return embedder


def _probe(embedder: Any) -> int:
    if getattr(embedder, EMBEDDER_MODEL, "").endswith("-down"):
        raise ConnectionError("connection refused")
    return int(embedder.dimensions)


def _drop_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        for (name,) in conn.execute(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'ai' AND "
                "(tablename LIKE 'kb\\_%' OR tablename LIKE :b)"
            ),
            {"b": f"{BUILTIN_TABLE}%"},
        ):
            conn.execute(text(f'DROP TABLE IF EXISTS ai."{name}"'))


@pytest.fixture
def agent_os() -> SimpleNamespace:
    return SimpleNamespace(
        knowledge_instances=[], registry=Registry(), agents=[], teams=[]
    )


@pytest.fixture
def kb(
    test_engine: Engine,
    db_conn: Connection,
    monkeypatch: pytest.MonkeyPatch,
    agent_os: SimpleNamespace,
) -> Iterator[Engine]:
    import knowledge.factory
    from knowledge.factory import create_knowledge

    monkeypatch.setattr(
        knowledge.factory, "db_url", test_engine.url.render_as_string(False)
    )
    monkeypatch.setattr(bases, "get_embedder", _fake_embedder)
    monkeypatch.setattr(bases, "probe_dimensions", _probe)
    monkeypatch.setattr(bases, "EMBEDDING_MODEL", "fake:8")
    builtin = create_knowledge(
        "User Documents", BUILTIN_TABLE, embedder=_fake_embedder("fake:8")
    )
    monkeypatch.setattr(bases, "_builtins", lambda: [builtin])
    add_principal(db_conn, DEVUSER.id, DEVUSER.name, "member")
    add_principal(db_conn, OPSUSER.id, OPSUSER.name, "member")
    db_conn.commit()
    _drop_tables(test_engine)
    bases._reset_for_tests()
    bases.attach(agent_os)
    yield test_engine
    bases._reset_for_tests()
    _drop_tables(test_engine)


def _scalar(engine: Engine, sql: str, **params: Any) -> Any:
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalar()


def _dimensions(engine: Engine, table: str) -> int | None:
    return _scalar(
        engine,
        "SELECT atttypmod FROM pg_attribute WHERE attrelid = to_regclass(:t) "
        "AND attname = 'embedding'",
        t=f'ai."{table}"',
    )


def _live(slug: str) -> Knowledge:
    knowledge = bases._custom[slug]
    assert isinstance(knowledge, bases.SharedKnowledge)
    return knowledge


# --------------------------------------------------------------------------
# create and register
# --------------------------------------------------------------------------


def test_create_records_it_and_serves_it_at_once(
    kb: Engine, agent_os: SimpleNamespace
) -> None:
    base = bases.create(
        DEVUSER, name="Sales Docs", description="Product sheets", embedder="fake:16"
    )

    assert (base.id, base.name, base.created_by) == (
        "sales-docs",
        "Sales Docs",
        "devuser",
    )
    assert (base.embedder, base.dimensions, base.documents) == ("fake:16", 16, 0)
    assert base.table_name.startswith("kb_") and not base.builtin
    knowledge = _live("sales-docs")
    # agno's routes and registry hold the same live object.
    assert agent_os.knowledge_instances == [knowledge]
    assert agent_os.registry.get_knowledge("sales-docs") is knowledge
    assert _dimensions(kb, base.table_name) == 16
    assert (
        _scalar(
            kb,
            "SELECT embedder FROM ixora.knowledge_embedders WHERE table_name = :t",
            t=base.table_name,
        )
        == "fake:16"
    )
    assert base.knowledge_id is not None
    assert bases.get_base(base.knowledge_id).id == "sales-docs"


def test_without_an_embedder_create_uses_the_instance_default(kb: Engine) -> None:
    assert bases.create(DEVUSER, name="Runbooks").embedder == "fake:8"


def test_an_embedder_that_does_not_answer_is_refused_and_nothing_is_kept(
    kb: Engine,
) -> None:
    with pytest.raises(bases.EmbedderUnreachable, match="connection refused"):
        bases.create(DEVUSER, name="Runbooks", embedder="fake:8-down")
    with pytest.raises(bases.InvalidEmbedder, match="Unsupported"):
        bases.create(DEVUSER, name="Runbooks", embedder="nope:x")

    assert _scalar(kb, "SELECT count(*) FROM ixora.knowledge_bases") == 0


def test_every_person_reads_every_upload(kb: Engine) -> None:
    bases.create(DEVUSER, name="Field Notes")
    knowledge = _live("field-notes")
    knowledge.insert(
        name="fn-42",
        text_content="Late pallets go to dock seven on Fridays.",
        user_id="devuser",
    )

    found = knowledge.search("late pallets dock", user_id="opsuser")
    contents, count = knowledge.get_content(user_id="opsuser")

    assert [d.content for d in found] == ["Late pallets go to dock seven on Fridays."]
    assert count == 1 and contents[0].name == "fn-42"
    # A row's lookup by id stays the uploader's (agno's delete and patch use it).
    assert knowledge.get_content_by_id(contents[0].id, user_id="opsuser") is None
    assert bases.get_base("field-notes").documents == 1


# --------------------------------------------------------------------------
# names and limits
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["sales docs", "SALES DOCS", "Sales-Docs", "sales docs!", "user documents"]
)
def test_a_name_in_use_is_refused(kb: Engine, name: str) -> None:
    bases.create(DEVUSER, name="Sales Docs")

    with pytest.raises(bases.KnowledgeBaseNameTaken):
        bases.create(OPSUSER, name=name)


@pytest.mark.parametrize(
    ("name", "slug"),
    [
        ("Sales Docs", "sales-docs"),
        ("  Q3 / Q4 pricing  ", "q3-q4-pricing"),
        ("2027 plans", "kb-2027-plans"),
        ("日本語", "kb"),
    ],
)
def test_the_id_comes_from_the_name(name: str, slug: str) -> None:
    assert bases.slugify(name) == slug


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        ({"name": "  "}, "must not be empty"),
        ({"name": "x" * (bases.MAX_NAME + 1)}, "at most"),
        ({"name": "bad\x00name"}, "control characters"),
        ({"name": "ok", "description": "d" * (bases.MAX_DESCRIPTION + 1)}, "at most"),
    ],
)
def test_bad_names_and_descriptions_are_refused(
    kb: Engine, fields: dict[str, str], error: str
) -> None:
    with pytest.raises(bases.InvalidKnowledgeBase, match=error):
        bases.create(DEVUSER, **fields)


def test_the_limits_per_person_and_per_instance(
    kb: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bases, "MAX_PER_PERSON", 1)
    monkeypatch.setattr(bases, "MAX_KNOWLEDGE_BASES", 2)
    bases.create(DEVUSER, name="One")

    with pytest.raises(bases.KnowledgeBaseLimit, match="one person"):
        bases.create(DEVUSER, name="Two")
    bases.create(OPSUSER, name="Two")
    with pytest.raises(bases.KnowledgeBaseLimit, match="instance"):
        bases.create(Principal(UUID(int=0), "local", "admin", True), name="Three")


# --------------------------------------------------------------------------
# built-in knowledge bases
# --------------------------------------------------------------------------


def test_built_ins_are_listed_and_refused_for_changes(kb: Engine) -> None:
    bases.create(DEVUSER, name="Sales Docs")

    listed = bases.list_bases()

    assert [(b.id, b.builtin, b.embedder) for b in listed] == [
        ("kbtest-builtin", True, "fake:8"),
        ("sales-docs", False, "fake:8"),
    ]
    for change in (
        lambda: bases.update_base(OPSUSER, "User Documents", name="Mine"),
        lambda: bases.set_embedder(OPSUSER, "kbtest-builtin", "fake:16"),
        lambda: bases.remove(OPSUSER, "kbtest-builtin"),
    ):
        with pytest.raises(bases.KnowledgeBaseBuiltin):
            change()


# --------------------------------------------------------------------------
# update
# --------------------------------------------------------------------------


def test_a_rename_keeps_the_id_agents_name(kb: Engine) -> None:
    bases.create(DEVUSER, name="Sales Docs")

    base = bases.update_base(OPSUSER, "sales-docs", name="Sales", description="Prices")

    assert (base.id, base.name, base.description) == ("sales-docs", "Sales", "Prices")
    assert bases.resolve_name("sales") == "sales-docs"
    assert bases.resolve_name("sales-docs") == "sales-docs"
    assert bases.resolve_name("Sales Docs") is None
    assert bases.resolve_name("user documents") == "User Documents"
    assert bases.resolve_name("kbtest-builtin") == "User Documents"
    assert bases.available_names() == ["User Documents", "Sales"]
    with pytest.raises(bases.InvalidKnowledgeBase, match="Nothing to update"):
        bases.update_base(OPSUSER, "sales-docs")


# --------------------------------------------------------------------------
# set-embedder
# --------------------------------------------------------------------------


def test_set_embedder_re_embeds_every_chunk_and_searches_with_it(
    kb: Engine, agent_os: SimpleNamespace
) -> None:
    created = bases.create(DEVUSER, name="Sales Docs", embedder="fake:8")
    knowledge = _live("sales-docs")
    knowledge.insert(name="a", text_content="Volume discount of twelve percent.")
    knowledge.insert(name="b", text_content="Shipping is free over one thousand.")
    old_vector_db = knowledge.vector_db

    base, chunks = bases.set_embedder(OPSUSER, "Sales Docs", "fake:16")

    assert chunks == 2
    assert (base.embedder, base.dimensions, base.documents) == ("fake:16", 16, 2)
    assert _dimensions(kb, created.table_name) == 16
    assert (
        _scalar(
            kb,
            f'SELECT count(*) FROM ai."{created.table_name}" WHERE embedding IS NULL',
        )
        == 0
    )
    # The same live object, with the new vector db, everywhere.
    assert _live("sales-docs") is knowledge
    assert knowledge.vector_db is not old_vector_db
    assert knowledge.vector_db.dimensions == 16  # type: ignore[union-attr]
    assert agent_os.registry.vector_dbs == [knowledge.vector_db]
    found = knowledge.search("volume discount")
    assert found[0].content == "Volume discount of twelve percent."
    assert (
        _scalar(
            kb,
            "SELECT dimensions FROM ixora.knowledge_embedders WHERE table_name = :t",
            t=created.table_name,
        )
        == 16
    )


def test_a_failed_re_embedding_changes_nothing(kb: Engine) -> None:
    created = bases.create(DEVUSER, name="Sales Docs", embedder="fake:8")
    knowledge = _live("sales-docs")
    for n in range(4):
        knowledge.insert(name=f"c{n}", text_content=f"Chunk number {n} of the sheet.")

    with pytest.raises(bases.EmbedderUnreachable, match="went away"):
        bases.set_embedder(OPSUSER, "sales-docs", "fake:16-flaky")

    assert _dimensions(kb, created.table_name) == 8
    assert bases.get_base("sales-docs").embedder == "fake:8"
    assert knowledge.search("chunk number")  # still searches with the old vectors


def test_a_second_change_while_one_runs_is_refused(kb: Engine) -> None:
    bases.create(DEVUSER, name="Sales Docs")

    with bases._exclusive("sales-docs"), pytest.raises(bases.KnowledgeBaseBusy):
        bases.set_embedder(OPSUSER, "sales-docs", "fake:16")


# --------------------------------------------------------------------------
# remove
# --------------------------------------------------------------------------


def test_remove_drops_both_tables_and_names_the_agents(
    kb: Engine, agent_os: SimpleNamespace
) -> None:
    created = bases.create(DEVUSER, name="Sales Docs")
    knowledge = _live("sales-docs")
    knowledge.insert(name="a", text_content="Volume discount of twelve percent.")
    agent_os.agents.append(SimpleNamespace(id="sales-helper", knowledge=knowledge))

    base, agents = bases.remove(OPSUSER, "sales-docs")

    assert (base.id, agents) == ("sales-docs", ["sales-helper"])
    assert _scalar(kb, "SELECT to_regclass(:t)", t=f"ai.{created.table_name}") is None
    assert (
        _scalar(kb, "SELECT to_regclass(:t)", t=f"ai.{created.table_name}_contents")
        is None
    )
    assert _scalar(kb, "SELECT count(*) FROM ixora.knowledge_bases") == 0
    assert _scalar(kb, "SELECT count(*) FROM ixora.knowledge_embedders") == 0
    assert agent_os.knowledge_instances == []
    assert agent_os.registry.get_knowledge("sales-docs") is None
    assert bases.resolve_name("sales-docs") is None
    with pytest.raises(bases.KnowledgeBaseNotFound):
        bases.get_base("sales-docs")


# --------------------------------------------------------------------------
# boot
# --------------------------------------------------------------------------


def test_the_boot_loads_them_and_marks_an_unbuildable_one(
    kb: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    bases.create(DEVUSER, name="Sales Docs", embedder="fake:16")
    bases.create(DEVUSER, name="Runbooks")
    with kb.begin() as conn:
        conn.execute(
            text(
                "UPDATE ixora.knowledge_bases SET embedder = 'gone:x' WHERE id = 'runbooks'"
            )
        )
    bases._reset_for_tests()

    loaded = bases.custom_knowledge()

    assert [k.name for k in loaded] == ["sales-docs"]
    assert loaded[0].vector_db.dimensions == 16  # type: ignore[union-attr]
    listed = {b.id: b.available for b in bases.list_bases()}
    assert listed == {"kbtest-builtin": True, "sales-docs": True, "runbooks": False}
    assert bases.resolve_name("Runbooks") is None


def test_the_registry_and_manifests_see_created_knowledge_bases(
    kb: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    import registry.databases as databases

    bases.create(DEVUSER, name="Sales Docs")
    monkeypatch.setattr(databases, "create_knowledge_entries", bases._builtins)

    assert [k.name for k in databases.knowledge_entries()] == [
        "User Documents",
        "sales-docs",
    ]
    from app.manifest.compile import _validate_knowledge

    assert _validate_knowledge("Sales Docs") == "sales-docs"
    assert _validate_knowledge("sales-docs") == "sales-docs"


# --------------------------------------------------------------------------
# removing the person who created one
# --------------------------------------------------------------------------


def test_removing_its_creator_keeps_the_shared_knowledge_base(
    kb: Engine, db_conn: Connection
) -> None:
    from auth.removal import remove_user

    add_principal(db_conn, ADMIN.id, ADMIN.name, "admin")
    db_conn.commit()
    bases.create(DEVUSER, name="Sales Docs")

    remove_user(kb, DEVUSER.name, ADMIN, dry_run=False)

    base = bases.get_base("sales-docs")
    assert (base.id, base.created_by) == ("sales-docs", None)
    assert bases.resolve_name("sales-docs") == "sales-docs"
