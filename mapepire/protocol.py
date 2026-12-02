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

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator

# IBM i limits (QSYS2.SQL_SIZING): 8,000 columns in a SELECT and 2,000
# parameters in a procedure. A longer list comes from no real daemon, and
# holding it as models costs the API far more than its size.
MAX_COLUMNS = 8000
MAX_OUTPUT_PARMS = 2000
# Longest daemon text a reply keeps outside its rows (an error message, a job
# name): Db2 for i messages run to a few hundred characters, a job name to 28.
# Such text outlives the reply, in exceptions, error envelopes and a pool's
# record of a failed open, where no budget counts it.
MAX_REPLY_TEXT = 8 * 1024


def reply_text(value: Any) -> Any:
    """``value`` cut to :data:`MAX_REPLY_TEXT` characters, and marked, when
    it is a longer string; anything else unchanged."""
    if isinstance(value, str) and len(value) > MAX_REPLY_TEXT:
        return value[:MAX_REPLY_TEXT] + " [truncated]"
    return value


def sql_state(value: Any) -> str | None:
    """A five-character SQLSTATE, else ``None``."""
    return value if isinstance(value, str) and len(value) == 5 else None


def sql_rc(value: Any) -> int | None:
    """A 32-bit SQLCODE, else ``None``."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value if -(2**31) <= value < 2**31 else None
    return None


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

    @field_validator("error", mode="before")
    @classmethod
    def _short_error(cls, value: Any) -> Any:
        return reply_text(value)

    @field_validator("sql_state", mode="before")
    @classmethod
    def _five_characters(cls, value: Any) -> Any:
        return None if value is None else sql_state(value)


class ConnectResponse(Response):
    job: str | None = None

    @field_validator("job", mode="before")
    @classmethod
    def _short_job(cls, value: Any) -> Any:
        return reply_text(value)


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
    columns: list[ColumnMetaData] = Field(default_factory=list, max_length=MAX_COLUMNS)

    @field_validator("job", mode="before")
    @classmethod
    def _short_job(cls, value: Any) -> Any:
        return reply_text(value)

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
    # The shared memory budget this result borrowed
    # (``mapepire.connection.ResultHold``): kept as long as the result is.
    # Never read from a reply.
    _hold: Any = PrivateAttr(default=None)
    # OUT / INOUT values from a ``CALL`` (``index``, ``name``, ``type``, ``value``).
    output_parms: list[dict[str, Any]] | None = Field(
        default=None, max_length=MAX_OUTPUT_PARMS
    )

    @property
    def hold(self) -> Any:
        """What keeps this result's share of the memory budget: whoever keeps
        the rows past the result keeps this too (``Envelope.hold``)."""
        return self._hold

    @field_validator("data", mode="before")
    @classmethod
    def _none_to_empty(cls, value: Any) -> Any:
        return [] if value is None else value


class PingResponse(Response):
    alive: bool | None = None
    db_alive: bool | None = None
