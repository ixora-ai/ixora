"""ixora/v3: lower a manifest that carries its own database connections onto
the v2 compiler.

A v3 manifest names its connections (``sources``) and its tools in Toolbox's
schema. :func:`lower` checks the rules :class:`~app.manifest.schema.
AgentManifestV3` cannot express, then splits the manifest in two:

- the IBM i part becomes a synthetic v2 :class:`~app.manifest.schema.
  AgentManifest`: each ``type: ibmi`` source is a profile slot of the same
  name, each ``type: ibmi-sql`` tool an inline SQL tool on that slot, and the
  one ibmi ``prebuilt`` entry the default slot (``tools.profile``) with its
  curated toolsets. The v2 compiler then compiles it unchanged, so the
  read-only floor, ``run_write_tool``, the checks and the diff all hold;
- the Toolbox part (every other source type, its tools and its ``prebuilt``
  entries) is kept as written, for :mod:`toolbox` to render. It goes into the
  definition and, when there is a Toolbox source, ``dependencies.toolbox``.

Secrets never reach the manifest: a source names each one as ``${NAME}`` and
the bundle carries the values (:mod:`sources.service` stores them).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from app.manifest.bundle import resolve_v3_tools
from app.manifest.schema import (
    AgentManifest,
    AgentManifestV3,
    ManifestError,
    PrebuiltRef,
)
from connections.service import (
    DEFAULT_PORT,
    InvalidConnection,
    merged_options,
    normalize_fingerprint,
    normalize_host,
    normalize_user,
)

IBMI = "ibmi"
IBMI_SQL = "ibmi-sql"
ACCESS = ("read_only", "read_write")
REF = re.compile(r"\$\{([A-Z][A-Z0-9_]*)\}")
_WHOLE_REF = re.compile(r"\$\{[A-Z][A-Z0-9_]*\}")
_IBMI_KEYS = ("type", "host", "port", "user", "password", "fingerprint", "options")
# Ixora writes these on every Toolbox document; a manifest may not.
_RENDERED_KEYS = ("kind", "name")
# Names a reference may not take: the Toolbox child's environment holds
# exactly PATH, HOME and the declared names, so a declared name must not
# replace a variable the child or its loader reads.
_RESERVED_NAMES = frozenset(
    {
        "PATH",
        "HOME",
        "GODEBUG",
        "GOFLAGS",
        "TMPDIR",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
    }
)
# ``IXS``: the Toolbox child's own names for a source's references.
_RESERVED_PREFIXES = ("LD_", "DYLD_", "SSL_CERT_", "IXS")

Engine = Literal["toolbox", "ibmi"]


@dataclass(frozen=True)
class SourceSpec:
    """One source as the definition stores it, and the tools that run on it."""

    name: str
    type: str
    # The document, ``${NAME}`` references as text; ``port`` (ibmi) and
    # ``access`` (Toolbox) filled in.
    document: dict[str, Any]
    # The ``${NAME}`` references in its strings, in order.
    refs: list[str]
    tools: list[str]

    @property
    def engine(self) -> Engine:
        return "ibmi" if self.type == IBMI else "toolbox"


@dataclass(frozen=True)
class Lowered:
    """What :func:`lower` hands the v2 compiler."""

    manifest: AgentManifest
    sources: dict[str, SourceSpec]
    # Keys the definition gains: ``sources`` and ``toolbox``.
    definition: dict[str, Any]
    # ``dependencies.toolbox``; None when no source runs on Toolbox.
    toolbox: dict[str, Any] | None
    warnings: list[str]

    @property
    def ibmi(self) -> bool:
        """Whether any source is ``type: ibmi`` (else the agent has no IBM i tools)."""
        return any(s.engine == "ibmi" for s in self.sources.values())

    @property
    def secrets(self) -> list[str]:
        """Every ``${NAME}`` the sources reference, once, in order."""
        return list(dict.fromkeys(n for s in self.sources.values() for n in s.refs))


def _toolbox() -> Any:
    """``toolbox.service``, imported when a v3 manifest is compiled."""
    import toolbox.service

    return toolbox.service


def references(value: Any) -> list[str]:
    """The ``${NAME}`` references in ``value``'s strings, at any depth."""
    if isinstance(value, str):
        return REF.findall(value)
    if isinstance(value, Mapping):
        return [n for v in value.values() for n in references(v)]
    if isinstance(value, list):
        return [n for v in value for n in references(v)]
    return []


def credential_key(key: str, parent: str | None = None) -> bool:
    """Whether a source field named ``key`` holds a credential: a password
    (``pass``, ``pwd``), secret, token, credential, private key, API key,
    authorization, auth header or cookie; or any field under ``headers``
    (``parent``), where a literal value is a credential as often as not."""
    lower = key.lower()
    if parent is not None and parent.lower() == "headers":
        return True
    return (
        lower.endswith("key")
        or lower.endswith("auth")
        or any(
            word in lower
            for word in (
                "pass",
                "pwd",
                "secret",
                "token",
                "credential",
                "private",
                "authorization",
                "cookie",
            )
        )
    )


def url_password(value: str) -> str | None:
    """The password of a URL written as ``scheme://user:password@host``, as
    a URL parser reads it (the authority ends at the first ``/``, ``?`` or
    ``#``, and the user info at its last ``@``); None when it has none."""
    from urllib.parse import urlsplit

    if "://" not in value:
        return None
    try:
        netloc = urlsplit(value.strip()).netloc
    except ValueError:
        return None
    userinfo, at, _ = netloc.rpartition("@")
    _, colon, password = userinfo.partition(":")
    return password if at and colon and password else None


def mask_url_password(value: str) -> str:
    """``value`` with a URL's literal password (not a ``${NAME}``) as
    ``***``."""
    password = url_password(value)
    if password is None or REF.fullmatch(password):
        return value
    return value.replace(f":{password}@", ":***@", 1)


def credential_literals(
    doc: Any, where: str = "", parent: str | None = None
) -> list[str]:
    """The paths in a source document where a credential is written as
    literal text: a credential field (:func:`credential_key`) whose string
    holds no ``${NAME}`` reference, or a URL whose password is not one."""
    found: list[str] = []
    if isinstance(doc, Mapping):
        for key, value in doc.items():
            path = f"{where}.{key}" if where else str(key)
            if (
                isinstance(key, str)
                and credential_key(key, parent)
                and isinstance(value, str)
                and value
                and not REF.search(value)
            ):
                found.append(path)
            else:
                found += credential_literals(
                    value, path, key if isinstance(key, str) else None
                )
    elif isinstance(doc, list):
        for index, value in enumerate(doc):
            found += credential_literals(value, f"{where}[{index}]")
    elif isinstance(doc, str):
        password = url_password(doc)
        if password is not None and not REF.fullmatch(password):
            found.append(where)
    return found


def _reserved(where: str, doc: Mapping[str, Any]) -> None:
    taken = sorted(
        n
        for n in set(references(doc))
        if n in _RESERVED_NAMES or n.startswith(_RESERVED_PREFIXES)
    )
    if taken:
        raise ManifestError(
            f"{where}: {', '.join(taken)} cannot name a secret: the Toolbox "
            "process reads that variable itself. Use another name, such as "
            "SHOP_PASSWORD."
        )


def _reference(where: str, value: Any) -> str:
    """``value``, which must be one whole ``${NAME}`` reference."""
    if not isinstance(value, str) or not _WHOLE_REF.fullmatch(value):
        raise ManifestError(
            f"{where}: must be a reference such as ${{SHOP_PASSWORD}}; the CLI "
            "sends its value and the instance keeps it in the vault, never in "
            "the manifest."
        )
    return value


def _ibmi_source(where: str, doc: Mapping[str, Any]) -> dict[str, Any]:
    """A ``type: ibmi`` source checked as ``ixora connections add`` checks
    one, with ``port`` filled in."""
    unknown = sorted(set(doc) - set(_IBMI_KEYS))
    if unknown:
        hint = (
            " (an IBM i source sets its access through options.access: "
            "'read only', 'read call' or 'all')"
            if "access" in unknown
            else ""
        )
        raise ManifestError(
            f"{where}: unknown keys {', '.join(unknown)}{hint}; an ibmi source "
            f"takes {', '.join(_IBMI_KEYS)}."
        )
    out: dict[str, Any] = {"type": IBMI}
    for key in ("host", "user"):
        value = doc.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ManifestError(f"{where}: needs `{key}`.")
        out[key] = value
    port = doc.get("port", DEFAULT_PORT)
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise ManifestError(f"{where}.port: must be a port number.")
    out["port"] = port
    out["password"] = _reference(f"{where}.password", doc.get("password"))
    try:
        if not REF.search(out["host"]):
            normalize_host(out["host"])
        if not REF.search(out["user"]):
            normalize_user(out["user"])
        if "fingerprint" in doc:
            fingerprint = doc["fingerprint"]
            if not isinstance(fingerprint, str):
                raise InvalidConnection("fingerprint must be sha256:<hex>")
            out["fingerprint"] = normalize_fingerprint(fingerprint)
        if "options" in doc:
            options = doc["options"]
            if not isinstance(options, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in options.items()
            ):
                raise InvalidConnection("options must map names to strings")
            merged_options({}, options)
            out["options"] = dict(options)
    except InvalidConnection as exc:
        raise ManifestError(f"{where}: {exc}") from None
    return out


def _toolbox_source(
    where: str, doc: Mapping[str, Any]
) -> tuple[dict[str, Any], list[str]]:
    """A Toolbox source with ``access`` filled in, and the warnings it carries."""
    type_ = str(doc["type"])
    if "password" in doc:
        _reference(f"{where}.password", doc["password"])
    access = doc.get("access", "read_only")
    if access not in ACCESS:
        raise ManifestError(f"{where}.access: must be read_only or read_write.")
    warnings = [
        f"{where}.{path}: a credential written as literal text is stored with "
        "the agent and shown to everyone who can read it; use a ${NAME} "
        "reference."
        for path in credential_literals(doc)
    ]
    if type_ == "sqlite":
        warning = (
            f"{where}: a SQLite file has no login, so the instance's own files "
            "are the boundary: ATTACH through execute_sql (or a tool "
            "statement) can create and write any file the API process can "
            "write, whatever the access. Leave execute_sql off."
        )
    elif access == "read_write":
        warning = (
            f"{where}: access: read_write; what its tools may change is "
            "decided by the login's grants."
        )
    elif _toolbox().session_read_only(type_):
        warning = (
            f"{where}: access: read_only sets a session default that SQL can "
            "change; only a read-only login keeps the source read-only."
        )
    else:
        warning = (
            f"{where}: access: read_only is not enforced for type {type_}; "
            "use a read-only login."
        )
    return {**doc, "access": access}, [*warnings, warning]


def source_document(
    where: str, doc: Mapping[str, Any]
) -> tuple[dict[str, Any], list[str]]:
    """One source document checked (a manifest's source, or a stored
    connection's document): its type, reserved names and keys, ``port``
    (ibmi) or ``access`` (Toolbox) filled in, and the warnings it carries.
    Raises :class:`ManifestError` naming ``where``."""
    type_ = doc.get("type")
    if not isinstance(type_, str) or not type_:
        raise ManifestError(f"{where}: needs a `type`.")
    _reserved(where, doc)
    if type_ == IBMI:
        return _ibmi_source(where, doc), []
    if not _toolbox().source_type_known(type_):
        raise ManifestError(
            f"{where}: {type_!r} is not a source type MCP Toolbox 1.19 knows (or ibmi)."
        )
    rendered = sorted(set(doc) & set(_RENDERED_KEYS))
    if rendered:
        raise ManifestError(
            f"{where}: {', '.join(rendered)} is set by Ixora (the source's name "
            "is its key under sources); leave it out."
        )
    return _toolbox_source(where, doc)


def _sources(
    manifest: AgentManifestV3,
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    sources: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    for name, doc in manifest.sources.items():
        sources[name], found = source_document(f"sources.{name}", doc)
        warnings += found
    return sources, warnings


def _check_tools(
    tools: Mapping[str, dict[str, Any]], sources: Mapping[str, dict[str, Any]]
) -> None:
    declared = ", ".join(sources) or "none"
    for name, tool in tools.items():
        where = f"tools.{name}"
        type_, source = tool.get("type"), tool.get("source")
        if not isinstance(type_, str) or not type_:
            raise ManifestError(f"{where}: needs a `type`.")
        if not isinstance(source, str) or source not in sources:
            raise ManifestError(
                f"{where}: `source` must name a declared source ({declared})."
            )
        description = tool.get("description")
        if not isinstance(description, str) or not description.strip():
            raise ManifestError(f"{where}: needs a `description`.")
        rendered = sorted(set(tool) & set(_RENDERED_KEYS))
        if rendered:
            raise ManifestError(
                f"{where}: {', '.join(rendered)} is set by Ixora (the tool's "
                "name is its key under tools); leave it out."
            )
        on_ibmi = sources[source]["type"] == IBMI
        if (type_ == IBMI_SQL) != on_ibmi:
            raise ManifestError(
                f"{where}: a {type_} tool cannot run on {source}, a "
                f"{sources[source]['type']} source; ibmi-sql tools run on "
                "ibmi sources and only there."
            )
        if on_ibmi and "profile" in tool:
            raise ManifestError(
                f"{where}: an ibmi-sql tool runs on its `source`; leave out `profile`."
            )
        if "confirm" in tool:
            if on_ibmi:
                raise ManifestError(
                    f"{where}: confirm is for Toolbox tools; an ibmi-sql tool "
                    "declared `security: {readOnly: false}` pauses for approval "
                    "through run_write_tool."
                )
            if not isinstance(tool["confirm"], bool):
                raise ManifestError(f"{where}.confirm: must be true or false.")


def _prebuilt(
    entries: list[str | PrebuiltRef], sources: Mapping[str, dict[str, Any]]
) -> tuple[str | None, list[str], list[dict[str, Any]]]:
    """``(ibmi default slot, its toolsets, the Toolbox entries)``."""
    ibmi_slot: str | None = None
    toolsets: list[str] = []
    toolbox: list[dict[str, Any]] = []
    for raw in entries:
        entry = PrebuiltRef(source=raw) if isinstance(raw, str) else raw
        where = f"prebuilt[{entry.source}]"
        source = sources.get(entry.source)
        if source is None:
            raise ManifestError(
                f"{where}: {entry.source!r} is not a declared source "
                f"({', '.join(sources) or 'none'})."
            )
        if source["type"] != IBMI:
            toolbox.append(entry.model_dump(exclude_none=True))
            continue
        if entry.exclude or entry.confirm:
            raise ManifestError(
                f"{where}: exclude and confirm are for Toolbox sources; the "
                "IBM i built-in tools pause for approval on their own "
                "(run_write_tool, validate_and_run_sql, run_cl)."
            )
        if ibmi_slot not in (None, entry.source):
            raise ManifestError(
                f"prebuilt: {ibmi_slot!r} and {entry.source!r} are both ibmi "
                "sources; the built-in IBM i tools and toolsets run on one."
            )
        ibmi_slot = entry.source
        toolsets += [t for t in entry.toolsets or [] if t not in toolsets]
    return ibmi_slot, toolsets, toolbox


def lower(manifest: AgentManifestV3, files: Mapping[str, str]) -> Lowered:
    """Check a v3 manifest and split it for the v2 compiler (module docs).

    Raises :class:`ManifestError` for a source, tool or prebuilt entry the
    rules refuse: an unknown source type, a password that is not a
    ``${NAME}`` reference, a tool on an undeclared source or of the wrong
    family, an unknown prebuilt collection or tool, or two tools of the
    agent with one name.
    """
    from agents.tools.ibmi_studio_shared import _IBMI_TOOLS

    service = _toolbox()
    sources, warnings = _sources(manifest)
    tools = resolve_v3_tools(manifest.tools, manifest.tool_files, files)
    _check_tools(tools, sources)
    ibmi_slot, toolsets, toolbox_prebuilt = _prebuilt(manifest.prebuilt, sources)
    try:
        attached = service.resolve_prebuilt(sources, toolbox_prebuilt)
    except service.PrebuiltInvalid as exc:
        raise ManifestError(f"prebuilt: {exc}") from None

    ibmi_sources = [n for n, s in sources.items() if s["type"] == IBMI]
    toolbox_sources = {n: s for n, s in sources.items() if s["type"] != IBMI}
    ibmi_tools = {n: t for n, t in tools.items() if t["type"] == IBMI_SQL}
    toolbox_tools = {n: t for n, t in tools.items() if t["type"] != IBMI_SQL}
    prebuilt_names = {t: s for s, a in attached.items() for t in a.tools}
    # One agent, one tool namespace (agno keeps the first tool of a name).
    for name in toolbox_tools:
        if name in prebuilt_names:
            raise ManifestError(
                f"tools.{name}: {prebuilt_names[name]!r} attaches a prebuilt "
                "tool of that name; rename the tool or exclude the prebuilt one."
            )
    builtins = {t["name"] for t in _IBMI_TOOLS} if ibmi_sources else set()
    clash = sorted(
        (builtins | set(ibmi_tools)) & (set(toolbox_tools) | set(prebuilt_names))
    )
    if clash:
        raise ManifestError(
            f"{', '.join(clash)}: the agent has an IBM i tool and a Toolbox tool "
            "of that name; rename the tool or exclude the prebuilt one."
        )

    # The built-in IBM i tools run on the prebuilt ibmi source, else on the
    # only ibmi source (the v2 compiler's only-slot rule).
    default = ibmi_slot or (ibmi_sources[0] if len(ibmi_sources) == 1 else None)
    specs: dict[str, SourceSpec] = {}
    for name, doc in sources.items():
        if doc["type"] == IBMI:
            on = [t for t, spec in ibmi_tools.items() if spec["source"] == name]
            if name == default:
                on = [t["name"] for t in _IBMI_TOOLS] + on
        else:
            on = [t for t, spec in toolbox_tools.items() if spec["source"] == name]
            on += attached[name].tools if name in attached else []
        specs[name] = SourceSpec(name, doc["type"], doc, references(doc), on)

    synthetic = AgentManifest.model_validate(
        {
            "kind": "Agent",
            "id": manifest.id,
            "name": manifest.name,
            "description": manifest.description,
            "instructions": manifest.instructions,
            "model": manifest.model,
            "reasoning_model": manifest.reasoning_model,
            "followup_model": manifest.followup_model,
            "profiles": dict.fromkeys(ibmi_sources, {}),
            "tools": {
                "profile": ibmi_slot,
                "toolsets": toolsets,
                "ibmi": {
                    name: {
                        **{k: v for k, v in t.items() if k not in ("type", "source")},
                        "profile": t["source"],
                    }
                    for name, t in ibmi_tools.items()
                },
                "toolkits": manifest.toolkits,
            },
            "skills": manifest.skills,
            "knowledge": manifest.knowledge,
            "learning": manifest.learning,
            "company": manifest.company,
            "filesystem": manifest.filesystem,
            "options": manifest.options,
            "metadata": manifest.metadata,
        }
    )
    return Lowered(
        manifest=synthetic,
        sources=specs,
        definition={
            "sources": sources,
            "toolbox": {"tools": toolbox_tools, "prebuilt": toolbox_prebuilt},
        },
        toolbox=(
            {
                "sources": toolbox_sources,
                "tools": toolbox_tools,
                "prebuilt": toolbox_prebuilt,
            }
            if toolbox_sources
            else None
        ),
        warnings=warnings,
    )
