"""Wire models for the subset of the Mapepire WebSocket protocol Ixora uses.

Source of truth: https://github.com/Mapepire-IBMi/mapepire-protocol
(``PROTOCOL.md``). Every request carries a client-chosen correlation ``id``
and a ``type`` discriminator; every response echoes ``id`` and carries
``success`` + ``execution_time``. The server serializes nulls explicitly, so
optional response fields are modelled as ``| None`` and normalized here.

Only the messages the toolkit needs are modelled (connect, sql,
prepare_sql_execute, sqlmore, sqlclose, cl, ping, exit). ``dove``,
``prepare_sql``/``execute``, ``getdbjob``, ``getversion``, ``setconfig`` and
``gettracedata`` are one model each away if ever needed.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------


class Request(BaseModel):
    """Base request: ``id`` (correlation + cursor handle); subclasses pin ``type``."""

    model_config = ConfigDict(extra="forbid")

    id: str

    @property
    def kind(self) -> str:
        """The ``type`` discriminator each subclass pins as a Literal field."""
        return str(self.model_dump(include={"type"}).get("type", ""))


class ConnectRequest(Request):
    type: Literal["connect"] = "connect"
    # Semicolon-delimited JDBC properties, e.g. "naming=system;libraries=MYLIB".
    props: str | None = None
    technique: Literal["tcp", "cli"] = "tcp"
    application: str | None = None


class SqlRequest(Request):
    """Execute SQL without parameters; ``id`` becomes the cursor handle."""

    type: Literal["sql"] = "sql"
    sql: str
    rows: int | None = None
    terse: bool | None = None


class PrepareSqlExecuteRequest(Request):
    """Prepare + execute in one round-trip with positional ``?`` binds."""

    type: Literal["prepare_sql_execute"] = "prepare_sql_execute"
    sql: str
    parameters: list[Any]
    rows: int | None = None
    terse: bool | None = None


class SqlMoreRequest(Request):
    type: Literal["sqlmore"] = "sqlmore"
    cont_id: str
    rows: int | None = None


class SqlCloseRequest(Request):
    type: Literal["sqlclose"] = "sqlclose"
    cont_id: str


class ClRequest(Request):
    type: Literal["cl"] = "cl"
    cmd: str
    terse: bool | None = None


class PingRequest(Request):
    type: Literal["ping"] = "ping"


class ExitRequest(Request):
    type: Literal["exit"] = "exit"


# ---------------------------------------------------------------------------
# Responses
# ---------------------------------------------------------------------------


class Response(BaseModel):
    """Common response envelope; error fields are present only on failure."""

    model_config = ConfigDict(extra="allow")

    id: str
    success: bool
    execution_time: float | None = None
    error: str | None = None
    sql_rc: int | None = None
    sql_state: str | None = None


class ConnectResponse(Response):
    job: str | None = None


class ColumnMetaData(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    type: str | None = None
    display_size: int | None = None
    label: str | None = None
    precision: int | None = None
    scale: int | None = None


class QueryMetaData(BaseModel):
    model_config = ConfigDict(extra="allow")

    column_count: int | None = None
    job: str | None = None
    columns: list[ColumnMetaData] = Field(default_factory=list)

    @field_validator("columns", mode="before")
    @classmethod
    def _none_to_empty(cls, value: Any) -> Any:
        return [] if value is None else value


class QueryResult(Response):
    """Response to ``sql`` / ``prepare_sql_execute`` / ``sqlmore`` / ``cl``.

    The server always sends ``is_done``; it is optional here only so a
    malformed frame is visible (``None``) instead of silently reading as a
    finished result. ``query_all`` normalizes it to a bool.
    """

    has_results: bool = False
    update_count: int | None = None
    metadata: QueryMetaData | None = None
    data: list[Any] = Field(default_factory=list)
    is_done: bool | None = None
    parameter_count: int | None = None
    # OUT / INOUT values from a ``CALL`` (``index``, ``name``, ``type``, ``value``).
    output_parms: list[dict[str, Any]] | None = None

    @field_validator("data", mode="before")
    @classmethod
    def _none_to_empty(cls, value: Any) -> Any:
        return [] if value is None else value


class PingResponse(Response):
    alive: bool | None = None
    db_alive: bool | None = None
