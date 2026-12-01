"""Platform skills store — versioned SKILL.md bundles in Postgres, in scopes.

A *platform skill* is an Anthropic-style skill folder (``SKILL.md`` plus
optional ``references/`` and ``scripts/``) uploaded to the stack so DB-backed
agents can reference it by name. agno 3.0 ships only a filesystem loader and
no store, so this module owns:

- the ``ixora_skills`` table (created or upgraded at boot, see
  ``db/migrate.py``),
- parsing and validation of an uploaded bundle (agno's own frontmatter rules,
  via ``agno.skills.validator``),
- scopes: every row lives in ``builtin`` (the baked-in ``.skills/`` tree),
  ``instance`` (shared, admins push) or ``personal`` (``user_id`` is the
  owner). Names are unique within a scope's namespace — ``builtin``,
  ``instance``, and each person's ``personal`` — never across them; a bare
  name resolves for a person to their personal skill, then the instance one,
  then the builtin one (:meth:`SkillsStore.resolve`). Every member reads
  every namespace; another person's personal skill is addressed by owner,
  never by a bare name,
- append-only versions per namespace and name, idempotent by content hash,
- a secret scan that refuses a bundle carrying a credential
  (``skills.secret_scan``),
- seeding the baked-in ``.skills/`` tree into the ``builtin`` scope.

Who may push or delete in which scope is the router's rule
(``skills.router``). Scripts are stored and readable but never executed by the
platform (v1). Tracking: ixora#275.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Literal

import yaml
from agno.skills.validator import validate_metadata
from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from app.yaml_safe import load_no_aliases
from db.engine import get_engine
from skills import secret_scan

logger = logging.getLogger(__name__)

SKILL_FILE = "SKILL.md"
ALLOWED_DIRS: tuple[str, ...] = ("references", "scripts")
MAX_FILES = 64
MAX_TOTAL_BYTES = 1024 * 1024

Scope = Literal["personal", "instance", "builtin"]
PERSONAL: Scope = "personal"
INSTANCE: Scope = "instance"
BUILTIN: Scope = "builtin"
# Most specific first: the order a bare name resolves in.
SCOPES: tuple[Scope, ...] = (PERSONAL, INSTANCE, BUILTIN)

_OPENING_RE = re.compile(r"---\s*\n")


def _split_frontmatter(text: str) -> tuple[str, str] | None:
    """``(frontmatter, body)`` of a ``SKILL.md``, or ``None`` when it has none.

    The same split as agno's ``LocalSkills`` regex
    ``^---\\s*\\n(.*?)\\n---\\s*\\n?(.*)$`` (DOTALL), in linear time. That regex
    tries every newline in the blank run after the opening ``---`` as the
    frontmatter's start and, from each, scans the rest of the text for a
    closing ``\\n---``: quadratic in a ``SKILL.md`` of ``---`` and blank lines.
    Its first try, from the run's last newline, finds the closing ``\\n---`` if
    any try does, except when the run itself ends in ``\\n---``: then the
    frontmatter is the blank lines before it.
    """
    opening = _OPENING_RE.match(text)
    if opening is None:
        return None
    start = opening.end()
    close = text.find("\n---", start)
    if close == -1:
        close = start - 1
        start = text.rfind("\n", 3, close) + 1
        if not start or not text.startswith("---", close + 1):
            return None
    return text[start:close], text[close + 4 :].lstrip()


# ---------------------------------------------------------------------------
# Table DDL — runs at boot (db/migrate.py), only when the table is not current
# ---------------------------------------------------------------------------

_CREATE_TABLE_SQL = text("""
CREATE TABLE IF NOT EXISTS ixora_skills (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name          VARCHAR(64) NOT NULL,
    version       INTEGER NOT NULL,
    scope         VARCHAR(16) NOT NULL
                  CHECK (scope IN ('builtin', 'instance', 'personal')),
    user_id       VARCHAR,
    pushed_by     VARCHAR,
    description   TEXT NOT NULL,
    instructions  TEXT NOT NULL,
    frontmatter   JSONB NOT NULL DEFAULT '{}'::jsonb,
    files         JSONB NOT NULL DEFAULT '{}'::jsonb,
    content_hash  VARCHAR(64) NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
)
""")

# One version number per namespace and name. Two pushes racing into the same
# namespace collide here; the loser retries.
_CREATE_UNIQUE_SQL = text("""
CREATE UNIQUE INDEX IF NOT EXISTS uq_ixora_skills_scope_owner_name_version
ON ixora_skills (scope, COALESCE(user_id, ''), name, version)
""")

_CREATE_INDEX_SQL = text("""
CREATE INDEX IF NOT EXISTS idx_ixora_skills_name ON ixora_skills (name)
""")

_COLUMNS = (
    "id, name, version, scope, user_id, description, instructions, "
    "frontmatter, files, content_hash, created_at"
)
_NAMESPACE = "scope = :scope AND COALESCE(user_id, '') = COALESCE(:owner, '')"


def migrate_skills_table(engine: Engine) -> None:
    """Boot (``db.migrate.migrate_databases``, under the boot lock): create
    ``ixora_skills``, or bring one from before scopes to them, in one
    transaction.

    Such a table has a ``builtin`` flag and no ``scope``. A builtin row goes
    to ``builtin``; a row with an owner to that owner's ``personal`` scope; a
    row with neither (pushed where agno recorded no caller, as under
    ``IXORA_AUTH=none``) to ``instance``, where it stays visible to everyone
    and writable by admins, as it was. The per-name (or per-owner) unique
    index gives way to the per-namespace one.

    A current table (the catalog says so) gets no DDL at all.
    """
    with engine.begin() as conn:
        if _skills_table_current(conn):
            return
        conn.execute(_CREATE_TABLE_SQL)
        conn.execute(
            text("ALTER TABLE ixora_skills ADD COLUMN IF NOT EXISTS scope VARCHAR(16)")
        )
        conn.execute(
            text("ALTER TABLE ixora_skills ADD COLUMN IF NOT EXISTS pushed_by VARCHAR")
        )
        legacy = conn.execute(
            text(
                "SELECT 1 FROM information_schema.columns WHERE table_name = "
                "'ixora_skills' AND column_name = 'builtin' "
                "AND table_schema = current_schema()"
            )
        ).first()
        if legacy is not None:
            conn.execute(
                text("""
                    UPDATE ixora_skills SET scope = CASE
                      WHEN builtin THEN 'builtin'
                      WHEN user_id IS NULL THEN 'instance'
                      ELSE 'personal' END
                    WHERE scope IS NULL
                """)
            )
            conn.execute(text("ALTER TABLE ixora_skills DROP COLUMN builtin"))
            conn.execute(
                text("ALTER TABLE ixora_skills ALTER COLUMN scope SET NOT NULL")
            )
            conn.execute(
                text(
                    "ALTER TABLE ixora_skills ADD CONSTRAINT ixora_skills_scope_check "
                    "CHECK (scope IN ('builtin', 'instance', 'personal'))"
                )
            )
        conn.execute(text("DROP INDEX IF EXISTS uq_ixora_skills_name_version"))
        conn.execute(text("DROP INDEX IF EXISTS uq_ixora_skills_name_version_owner"))
        conn.execute(_CREATE_UNIQUE_SQL)
        conn.execute(_CREATE_INDEX_SQL)


def _skills_table_current(conn: Connection) -> bool:
    """Whether ``ixora_skills`` already has what :func:`migrate_skills_table`
    would give it: the scope columns, no ``builtin`` flag, the current indexes
    and none of the old ones."""
    inspector = inspect(conn)
    if not inspector.has_table("ixora_skills"):
        return False
    columns = {c["name"] for c in inspector.get_columns("ixora_skills")}
    indexes = {i["name"] for i in inspector.get_indexes("ixora_skills")}
    return (
        {"scope", "pushed_by"} <= columns
        and "builtin" not in columns
        and {"uq_ixora_skills_scope_owner_name_version", "idx_ixora_skills_name"}
        <= indexes
        and not {"uq_ixora_skills_name_version", "uq_ixora_skills_name_version_owner"}
        & indexes
    )


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SkillRecord:
    id: str
    name: str
    version: int
    scope: Scope
    # The person whose personal skill it is; ``None`` in the other scopes.
    owner: str | None
    description: str
    instructions: str
    frontmatter: dict[str, Any]
    files: dict[str, str]
    content_hash: str
    created_at: datetime

    @property
    def builtin(self) -> bool:
        return self.scope == BUILTIN

    @property
    def scripts(self) -> list[str]:
        return _under(self.files, "scripts")

    @property
    def references(self) -> list[str]:
        return _under(self.files, "references")

    def to_public(self, *, include_files: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "scope": self.scope,
            "owner": self.owner,
            "builtin": self.builtin,
            "description": self.description,
            "frontmatter": self.frontmatter,
            "scripts": self.scripts,
            "references": self.references,
            "content_hash": self.content_hash,
            "created_at": self.created_at.isoformat(),
        }
        if include_files:
            data["files"] = self.files
        return data


def scope_label(scope: str, owner: str | None) -> str:
    """``personal: alice``, ``instance``, ``builtin``."""
    return f"{scope}: {owner}" if scope == PERSONAL else scope


def _under(files: dict[str, str], directory: str) -> list[str]:
    prefix = directory + "/"
    return sorted(p[len(prefix) :] for p in files if p.startswith(prefix))


def _row_to_record(row: Any) -> SkillRecord:
    d = dict(row)
    frontmatter = d["frontmatter"]
    files = d["files"]
    return SkillRecord(
        id=str(d["id"]),
        name=d["name"],
        version=int(d["version"]),
        scope=d["scope"],
        owner=d["user_id"],
        description=d["description"],
        instructions=d["instructions"],
        frontmatter=json.loads(frontmatter)
        if isinstance(frontmatter, str)
        else frontmatter,
        files=json.loads(files) if isinstance(files, str) else files,
        content_hash=d["content_hash"],
        created_at=d["created_at"],
    )


# ---------------------------------------------------------------------------
# Parsing & validation of an uploaded bundle
# ---------------------------------------------------------------------------


class SkillParseError(ValueError):
    """An uploaded bundle that is not a valid skill; ``errors`` lists why."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass(frozen=True)
class ParsedSkill:
    name: str
    description: str
    instructions: str
    frontmatter: dict[str, Any]
    files: dict[str, str]
    content_hash: str = field(default="")


def _check_path(path: str) -> str | None:
    if not path or path != path.strip():
        return f"{path!r}: empty or padded path"
    if path == SKILL_FILE:
        return None
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts or "\\" in path:
        return f"{path!r}: must be a relative POSIX path without '..'"
    if len(pure.parts) < 2 or pure.parts[0] not in ALLOWED_DIRS:
        return f"{path!r}: only SKILL.md, references/… and scripts/… are stored"
    if any(not part for part in pure.parts):
        return f"{path!r}: empty path segment"
    return None


def content_hash(files: dict[str, str]) -> str:
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(files[path].encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def parse_skill_files(
    files: dict[str, str], *, fallback_name: str | None = None
) -> ParsedSkill:
    """Validate an uploaded bundle and split ``SKILL.md`` into frontmatter + body.

    Mirrors agno's ``LocalSkills`` (its frontmatter split, ``name`` falling back to
    the folder name) and runs agno's ``validate_metadata`` so a bundle the
    platform accepts is one ``LocalSkills`` would load.
    """
    errors: list[str] = []
    if not isinstance(files, dict) or not files:
        raise SkillParseError(["files: a non-empty mapping of path → text is required"])
    if len(files) > MAX_FILES:
        errors.append(f"files: at most {MAX_FILES} files per skill")
    total = 0
    for path, content in files.items():
        if not isinstance(content, str):
            errors.append(f"{path!r}: content must be text")
            continue
        total += len(content.encode("utf-8"))
        problem = _check_path(path)
        if problem:
            errors.append(problem)
    if total > MAX_TOTAL_BYTES:
        errors.append(f"files: bundle exceeds {MAX_TOTAL_BYTES} bytes")
    if SKILL_FILE not in files:
        errors.append(f"files: missing required {SKILL_FILE}")
    if errors:
        raise SkillParseError(errors)

    split = _split_frontmatter(files[SKILL_FILE])
    if split is None:
        raise SkillParseError([f"{SKILL_FILE} must start with YAML frontmatter (---)"])
    frontmatter_text, body = split
    try:
        # No anchors or aliases: the frontmatter is stored and returned as JSON.
        frontmatter = load_no_aliases(frontmatter_text) or {}
    except (yaml.YAMLError, RecursionError) as exc:  # too deeply nested
        raise SkillParseError([f"{SKILL_FILE} frontmatter is not valid YAML: {exc}"])
    if not isinstance(frontmatter, dict):
        raise SkillParseError([f"{SKILL_FILE} frontmatter must be a YAML mapping"])
    if "name" not in frontmatter and fallback_name:
        frontmatter["name"] = fallback_name
    metadata_errors = validate_metadata(frontmatter)
    if metadata_errors:
        raise SkillParseError(metadata_errors)

    name = unicodedata.normalize("NFKC", str(frontmatter["name"]).strip())
    return ParsedSkill(
        name=name,
        description=str(frontmatter.get("description", "")).strip(),
        instructions=body.strip(),
        frontmatter=frontmatter,
        files=dict(files),
        content_hash=content_hash(files),
    )


def read_skill_folder(folder: Path) -> dict[str, str]:
    """Read a skill folder into the ``{relative_path: text}`` upload shape."""
    files: dict[str, str] = {}
    skill_md = folder / SKILL_FILE
    if skill_md.is_file():
        files[SKILL_FILE] = skill_md.read_text(encoding="utf-8")
    for directory in ALLOWED_DIRS:
        base = folder / directory
        if not base.is_dir():
            continue
        for path in sorted(p for p in base.rglob("*") if p.is_file()):
            files[path.relative_to(folder).as_posix()] = path.read_text(
                encoding="utf-8"
            )
    return files


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


class SkillsStore:
    """CRUD over ``ixora_skills``, one namespace at a time: ``(scope, owner)``
    with ``owner`` the person for ``personal`` and ``None`` otherwise."""

    def __init__(self, engine: Engine | None = None) -> None:
        self.engine = engine or get_engine()

    # -- reads ---------------------------------------------------------------

    def list_skills(
        self, *, owner: str | None = None, scope: Scope | None = None
    ) -> list[SkillRecord]:
        """The latest version of every skill in every namespace — builtin,
        instance, and every person's personal ones — or only ``scope``'s, or
        only ``owner``'s personal ones. Sorted by name, then scope (most
        specific first), then owner."""
        sql = text(f"""
            SELECT DISTINCT ON (scope, COALESCE(user_id, ''), name) {_COLUMNS}
            FROM ixora_skills
            WHERE (CAST(:owner AS VARCHAR) IS NULL
                   OR (scope = 'personal' AND user_id = :owner))
              AND (CAST(:scope AS VARCHAR) IS NULL OR scope = :scope)
            ORDER BY scope, COALESCE(user_id, ''), name, version DESC
        """)
        params = {"owner": owner, "scope": scope}
        with self.engine.connect() as conn:
            records = [_row_to_record(r) for r in conn.execute(sql, params).mappings()]
        return sorted(
            records, key=lambda r: (r.name, SCOPES.index(r.scope), r.owner or "")
        )

    def resolve(
        self, name: str, *, person: str | None, scope: Scope | None = None
    ) -> tuple[Scope, str | None] | None:
        """The namespace ``name`` resolves to for ``person``: their personal
        skill, else the instance one, else the builtin one — or only
        ``scope``'s. ``None`` when no candidate namespace has the name."""
        sql = text("""
            SELECT DISTINCT scope, user_id FROM ixora_skills
            WHERE name = :name
              AND (scope <> 'personal' OR user_id = :person)
              AND (CAST(:scope AS VARCHAR) IS NULL OR scope = :scope)
        """)
        params = {"name": name, "person": person, "scope": scope}
        with self.engine.connect() as conn:
            found = {row[0]: row[1] for row in conn.execute(sql, params)}
        for candidate in SCOPES:
            if candidate in found:
                return candidate, found[candidate]
        return None

    def get(
        self,
        name: str,
        *,
        scope: Scope,
        owner: str | None = None,
        version: int | None = None,
    ) -> SkillRecord | None:
        """One version of ``name`` in a namespace: the latest unless ``version``."""
        sql = text(f"""
            SELECT {_COLUMNS} FROM ixora_skills
            WHERE name = :name AND {_NAMESPACE}
              AND (CAST(:version AS INTEGER) IS NULL OR version = :version)
            ORDER BY version DESC
            LIMIT 1
        """)
        params = {"name": name, "scope": scope, "owner": owner, "version": version}
        with self.engine.connect() as conn:
            row = conn.execute(sql, params).mappings().first()
        return _row_to_record(row) if row else None

    def get_by_id(self, skill_id: str) -> SkillRecord | None:
        sql = text(f"SELECT {_COLUMNS} FROM ixora_skills WHERE id = :id")
        with self.engine.connect() as conn:
            row = conn.execute(sql, {"id": skill_id}).mappings().first()
        return _row_to_record(row) if row else None

    def versions(
        self, name: str, *, scope: Scope, owner: str | None = None
    ) -> list[int]:
        sql = text(
            f"SELECT version FROM ixora_skills WHERE name = :name AND {_NAMESPACE} "
            "ORDER BY version"
        )
        params = {"name": name, "scope": scope, "owner": owner}
        with self.engine.connect() as conn:
            return [int(r[0]) for r in conn.execute(sql, params)]

    def version_ids(
        self, name: str, *, scope: Scope, owner: str | None = None
    ) -> list[str]:
        sql = text(f"SELECT id FROM ixora_skills WHERE name = :name AND {_NAMESPACE}")
        params = {"name": name, "scope": scope, "owner": owner}
        with self.engine.connect() as conn:
            return [str(r[0]) for r in conn.execute(sql, params)]

    # -- writes --------------------------------------------------------------

    def push(
        self,
        files: dict[str, str],
        *,
        scope: Scope,
        owner: str | None = None,
        pushed_by: str | None = None,
        fallback_name: str | None = None,
    ) -> tuple[SkillRecord, str]:
        """Store a bundle as the next version of its name in a namespace
        (``owner`` for ``personal``, ``pushed_by`` recorded for ``instance``).

        Returns ``(record, action)`` with ``action`` ``"unchanged"`` when the
        namespace's latest version already has this content hash, else
        ``"created"``. Raises :class:`SkillParseError` for an invalid bundle
        and :class:`SkillSecretError` when a non-builtin bundle looks like it
        carries a credential.
        """
        parsed = parse_skill_files(files, fallback_name=fallback_name)
        if scope != BUILTIN:
            findings = secret_scan.scan(parsed.files)
            if findings:
                raise SkillSecretError(findings)
        owner = owner if scope == PERSONAL else None
        sql = text(f"""
            INSERT INTO ixora_skills
              (name, version, scope, user_id, pushed_by, description, instructions,
               frontmatter, files, content_hash)
            VALUES
              (:name, :version, :scope, :user_id, :pushed_by, :description,
               :instructions, CAST(:frontmatter AS jsonb), CAST(:files AS jsonb),
               :content_hash)
            RETURNING {_COLUMNS}
        """)
        for attempt in range(3):
            latest = self.get(parsed.name, scope=scope, owner=owner)
            if latest is not None and latest.content_hash == parsed.content_hash:
                return latest, "unchanged"
            params = {
                "name": parsed.name,
                "version": (latest.version + 1) if latest else 1,
                "scope": scope,
                "user_id": owner,
                "pushed_by": pushed_by if scope == INSTANCE else None,
                "description": parsed.description,
                "instructions": parsed.instructions,
                "frontmatter": json.dumps(parsed.frontmatter),
                "files": json.dumps(parsed.files),
                "content_hash": parsed.content_hash,
            }
            try:
                with self.engine.begin() as conn:
                    row = conn.execute(sql, params).mappings().one()
            except IntegrityError:
                # Another push into this namespace took the version first.
                if attempt == 2:
                    raise
                continue
            return _row_to_record(row), "created"
        raise AssertionError("unreachable")

    def delete(self, name: str, *, scope: Scope, owner: str | None = None) -> int:
        """Delete every version of ``name`` in a namespace; returns the count."""
        sql = text(f"DELETE FROM ixora_skills WHERE name = :name AND {_NAMESPACE}")
        with self.engine.begin() as conn:
            result = conn.execute(sql, {"name": name, "scope": scope, "owner": owner})
        return int(result.rowcount or 0)

    def referenced_by(self, skill_ids: list[str]) -> list[dict[str, Any]]:
        """Components whose *current* config references any of ``skill_ids``.

        Reads agno's component tables directly (``<schema>.components`` joined
        to ``component_configs`` on ``current_version``) and matches the
        ``dependencies.skills[].id`` marker the manifest compiler writes. Each
        row is ``{component_id, name, version}`` — ``version`` being the skill
        version that component pins — so a push can tell the caller which
        agents still run an older version.
        """
        if not skill_ids:
            return []
        from db import get_postgres_db

        db = get_postgres_db()
        schema = db.db_schema
        sql = text(f"""
            SELECT DISTINCT c.component_id, c.name, k.version
            FROM "{schema}"."{db.components_table_name}" c
            JOIN "{schema}"."{db.component_configs_table_name}" cc
              ON cc.component_id = c.component_id AND cc.version = c.current_version
            JOIN LATERAL jsonb_array_elements(
              COALESCE(cc.config->'dependencies'->'skills', '[]'::jsonb)
            ) AS s ON TRUE
            JOIN ixora_skills k ON CAST(k.id AS text) = s->>'id'
            WHERE c.deleted_at IS NULL
              AND s->>'id' = ANY(CAST(:ids AS text[]))
            ORDER BY c.component_id, k.version
        """)
        with self.engine.connect() as conn:
            return [
                {"component_id": str(r[0]), "name": r[1], "version": int(r[2])}
                for r in conn.execute(sql, {"ids": list(skill_ids)})
            ]

    # -- builtin seeding -----------------------------------------------------

    def seed_builtin(self, skills_dir: Path) -> int:
        """Register every skill folder under ``skills_dir`` in the builtin scope.

        Idempotent by content hash: an unchanged folder is a no-op, a changed
        one becomes the next version. Returns the number of new versions.
        """
        created = 0
        if not skills_dir.is_dir():
            return 0
        for folder in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
            files = read_skill_folder(folder)
            if SKILL_FILE not in files:
                continue
            try:
                _, action = self.push(files, scope=BUILTIN, fallback_name=folder.name)
            except SkillParseError as exc:
                logger.warning("Builtin skill %s skipped: %s", folder.name, exc)
                continue
            if action == "created":
                created += 1
        logger.info(
            "Builtin skills seeded from %s: %d new version(s)", skills_dir, created
        )
        return created


class SkillSecretError(ValueError):
    """The bundle looks like it carries a credential; findings say where."""

    def __init__(self, findings: list[secret_scan.Finding]) -> None:
        super().__init__("; ".join(str(f) for f in findings))
        self.findings = findings
