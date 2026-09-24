"""Platform skills store — versioned, instance-wide SKILL.md bundles in Postgres.

A *platform skill* is an Anthropic-style skill folder (``SKILL.md`` plus
optional ``references/`` and ``scripts/``) uploaded to the stack so DB-backed
agents can reference it by name. agno 3.0 ships only a filesystem loader and
no store, so this module owns:

- the ``ixora_skills`` table (created idempotently at boot, see ``db/migrate.py``),
- parsing and validation of an uploaded bundle (agno's own frontmatter rules,
  via ``agno.skills.validator``),
- one owner per name: every skill is visible to everyone on the instance; the
  first push claims the name (``user_id`` on every row of it: the person's
  name, or ``sa:<name>`` for a service account), and only that owner or an
  admin may push it again,
- append-only versions per name, idempotent by content hash,
- a secret scan that refuses a bundle carrying a credential
  (``skills.secret_scan``),
- seeding the baked-in ``.skills/`` tree as ``builtin`` rows (``user_id``
  NULL) whose names are reserved.

Scripts are stored and readable but never executed by the platform (v1).
Tracking: ixora#275.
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
from typing import Any

import yaml
from agno.skills.validator import validate_metadata
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from db.engine import get_engine
from skills import secret_scan

logger = logging.getLogger(__name__)

SKILL_FILE = "SKILL.md"
ALLOWED_DIRS: tuple[str, ...] = ("references", "scripts")
MAX_FILES = 64
MAX_TOTAL_BYTES = 1024 * 1024

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)

# ---------------------------------------------------------------------------
# Table DDL — idempotent: the upgrade runs at boot (db/migrate.py), the create
# on every store
# ---------------------------------------------------------------------------

_CREATE_TABLE_SQL = text("""
CREATE TABLE IF NOT EXISTS ixora_skills (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name          VARCHAR(64) NOT NULL,
    version       INTEGER NOT NULL,
    user_id       VARCHAR,
    builtin       BOOLEAN NOT NULL DEFAULT FALSE,
    description   TEXT NOT NULL,
    instructions  TEXT NOT NULL,
    frontmatter   JSONB NOT NULL DEFAULT '{}'::jsonb,
    files         JSONB NOT NULL DEFAULT '{}'::jsonb,
    content_hash  VARCHAR(64) NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
)
""")

# One version number per name. Two first pushes of a name racing collide here.
_CREATE_UNIQUE_SQL = text("""
CREATE UNIQUE INDEX IF NOT EXISTS uq_ixora_skills_name_version
ON ixora_skills (name, version)
""")

# The per-owner index from before names were instance-wide.
_DROP_OWNER_UNIQUE_SQL = text("DROP INDEX IF EXISTS uq_ixora_skills_name_version_owner")

# Every (name, owner) group of a name held by more than one owner (NULL is one
# owner), the winner first: the builtin owner, else the one that pushed first.
_SHARED_NAMES_SQL = text("""
SELECT name, user_id, versions, ids FROM (
  SELECT name, user_id,
         bool_or(builtin) AS has_builtin,
         min(created_at) AS first_at,
         array_agg(version ORDER BY version) AS versions,
         array_agg(CAST(id AS text) ORDER BY version) AS ids,
         count(*) OVER (PARTITION BY name) AS owners
  FROM ixora_skills
  GROUP BY name, user_id
) g
WHERE owners > 1
ORDER BY name, has_builtin DESC, first_at, user_id NULLS FIRST
""")

_CREATE_INDEX_SQL = text("""
CREATE INDEX IF NOT EXISTS idx_ixora_skills_name ON ixora_skills (name)
""")

_COLUMNS = (
    "id, name, version, user_id, builtin, description, instructions, "
    "frontmatter, files, content_hash, created_at"
)


def ensure_skills_table(engine: Engine) -> None:
    """Create ``ixora_skills`` and its indexes if they do not exist."""
    with engine.begin() as conn:
        conn.execute(_CREATE_TABLE_SQL)
        conn.execute(_CREATE_UNIQUE_SQL)
        conn.execute(_CREATE_INDEX_SQL)


def migrate_skills_table(engine: Engine) -> None:
    """Boot (``db.migrate.migrate_databases``, under the boot lock): create
    ``ixora_skills``, bringing a database from before names were instance-wide
    to one owner per name.

    Such a database can hold one name under several owners;
    :func:`_keep_one_owner_per_name` resolves that, then the per-owner unique
    index is swapped for the per-name one, in one transaction.
    """
    with engine.begin() as conn:
        conn.execute(_CREATE_TABLE_SQL)
        _keep_one_owner_per_name(conn)
        conn.execute(_DROP_OWNER_UNIQUE_SQL)
        conn.execute(_CREATE_UNIQUE_SQL)
        conn.execute(_CREATE_INDEX_SQL)


def _keep_one_owner_per_name(conn: Connection) -> None:
    """Delete the rows of every owner but the winner of a shared name.

    Agents pinned to a deleted row load without that skill; the loader logs it.
    """
    kept: dict[str, str | None] = {}
    for name, owner, versions, ids in conn.execute(_SHARED_NAMES_SQL):
        if name not in kept:
            kept[name] = owner
            continue
        conn.execute(
            text("DELETE FROM ixora_skills WHERE CAST(id AS text) = ANY(:ids)"),
            {"ids": list(ids)},
        )
        logger.warning(
            "Skill %r had more than one owner: kept the rows of %s, deleted "
            "those of %s (versions %s, ids %s)",
            name,
            _owner_label(kept[name]),
            _owner_label(owner),
            list(versions),
            list(ids),
        )


def _owner_label(owner: str | None) -> str:
    return owner if owner is not None else "(no owner)"


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SkillRecord:
    id: str
    name: str
    version: int
    owner: str | None
    builtin: bool
    description: str
    instructions: str
    frontmatter: dict[str, Any]
    files: dict[str, str]
    content_hash: str
    created_at: datetime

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
        owner=d["user_id"],
        builtin=bool(d["builtin"]),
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

    Mirrors agno's ``LocalSkills`` (frontmatter regex, ``name`` falling back to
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

    match = _FRONTMATTER_RE.match(files[SKILL_FILE])
    if match is None:
        raise SkillParseError([f"{SKILL_FILE} must start with YAML frontmatter (---)"])
    try:
        frontmatter = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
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
        instructions=match.group(2).strip(),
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
    """CRUD over ``ixora_skills``: every skill is visible to every caller, and
    each name has one owner (see :meth:`push`)."""

    def __init__(self, engine: Engine | None = None) -> None:
        self.engine = engine or get_engine()
        ensure_skills_table(self.engine)

    # -- reads ---------------------------------------------------------------

    def list_skills(self) -> list[SkillRecord]:
        """The latest version of every skill name, sorted by name."""
        sql = text(f"""
            SELECT DISTINCT ON (name) {_COLUMNS} FROM ixora_skills
            ORDER BY name, version DESC
        """)
        with self.engine.connect() as conn:
            return [_row_to_record(r) for r in conn.execute(sql).mappings()]

    def get(self, name: str, version: int | None = None) -> SkillRecord | None:
        """One version of ``name``: the latest unless ``version``."""
        sql = text(f"""
            SELECT {_COLUMNS} FROM ixora_skills
            WHERE name = :name
              AND (CAST(:version AS INTEGER) IS NULL OR version = :version)
            ORDER BY version DESC
            LIMIT 1
        """)
        with self.engine.connect() as conn:
            row = (
                conn.execute(sql, {"name": name, "version": version}).mappings().first()
            )
        return _row_to_record(row) if row else None

    def get_by_id(self, skill_id: str) -> SkillRecord | None:
        sql = text(f"SELECT {_COLUMNS} FROM ixora_skills WHERE id = :id")
        with self.engine.connect() as conn:
            row = conn.execute(sql, {"id": skill_id}).mappings().first()
        return _row_to_record(row) if row else None

    def versions(self, name: str) -> list[int]:
        sql = text(
            "SELECT version FROM ixora_skills WHERE name = :name ORDER BY version"
        )
        with self.engine.connect() as conn:
            return [int(r[0]) for r in conn.execute(sql, {"name": name})]

    def version_ids(self, name: str) -> list[str]:
        sql = text("SELECT id FROM ixora_skills WHERE name = :name")
        with self.engine.connect() as conn:
            return [str(r[0]) for r in conn.execute(sql, {"name": name})]

    def owner_of(self, name: str) -> tuple[bool, str | None, bool]:
        """``(exists, owner, builtin)`` for ``name``; ``owner`` is ``None`` for
        a builtin skill."""
        sql = text("""
            SELECT user_id, bool_or(builtin) FROM ixora_skills
            WHERE name = :name GROUP BY user_id LIMIT 1
        """)
        with self.engine.connect() as conn:
            row = conn.execute(sql, {"name": name}).first()
        if row is None:
            return False, None, False
        return True, row[0], bool(row[1])

    # -- writes --------------------------------------------------------------

    def push(
        self,
        files: dict[str, str],
        *,
        owner: str | None,
        is_admin: bool,
        fallback_name: str | None = None,
        builtin: bool = False,
    ) -> tuple[SkillRecord, str]:
        """Store a bundle as the next version of its name.

        The first push of a name claims it for ``owner``. A later push by
        anyone but that owner raises :class:`SkillNameTakenError`, unless the
        caller is an admin, whose push appends under the existing owner.
        Returns ``(record, action)`` with ``action`` ``"unchanged"`` when the
        latest version already has this content hash, else ``"created"``.

        Raises :class:`SkillParseError` for an invalid bundle,
        :class:`SkillSecretError` when a non-builtin bundle looks like it
        carries a credential, and :class:`SkillNameReservedError` when a
        non-builtin push targets a builtin name.
        """
        parsed = parse_skill_files(files, fallback_name=fallback_name)
        # One read gives the owner and the next version, so a push that races
        # another can only collide on the unique (name, version) index.
        latest = self.get(parsed.name)
        if not builtin:
            findings = secret_scan.scan(parsed.files)
            if findings:
                raise SkillSecretError(findings)
            if latest is not None and latest.builtin:
                raise SkillNameReservedError(parsed.name)
        if latest is not None:
            if latest.owner != owner and not is_admin:
                raise SkillNameTakenError(parsed.name, latest.owner)
            owner = latest.owner
            if latest.content_hash == parsed.content_hash:
                return latest, "unchanged"
        version = (latest.version + 1) if latest else 1
        sql = text(f"""
            INSERT INTO ixora_skills
              (name, version, user_id, builtin, description, instructions,
               frontmatter, files, content_hash)
            VALUES
              (:name, :version, :user_id, :builtin, :description, :instructions,
               CAST(:frontmatter AS jsonb), CAST(:files AS jsonb), :content_hash)
            RETURNING {_COLUMNS}
        """)
        try:
            with self.engine.begin() as conn:
                row = (
                    conn.execute(
                        sql,
                        {
                            "name": parsed.name,
                            "version": version,
                            "user_id": owner,
                            "builtin": builtin,
                            "description": parsed.description,
                            "instructions": parsed.instructions,
                            "frontmatter": json.dumps(parsed.frontmatter),
                            "files": json.dumps(parsed.files),
                            "content_hash": parsed.content_hash,
                        },
                    )
                    .mappings()
                    .one()
                )
        except IntegrityError as exc:
            # Another push of this name committed the same version first.
            raise SkillNameTakenError(
                parsed.name, self.owner_of(parsed.name)[1]
            ) from exc
        return _row_to_record(row), "created"

    def delete(self, name: str) -> int:
        """Delete every non-builtin version of ``name``; returns the count."""
        sql = text("DELETE FROM ixora_skills WHERE name = :name AND NOT builtin")
        with self.engine.begin() as conn:
            result = conn.execute(sql, {"name": name})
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
        """Register every skill folder under ``skills_dir`` as a builtin row.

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
                _, action = self.push(
                    files,
                    owner=None,
                    is_admin=False,
                    fallback_name=folder.name,
                    builtin=True,
                )
            except (SkillParseError, SkillNameTakenError) as exc:
                logger.warning("Builtin skill %s skipped: %s", folder.name, exc)
                continue
            if action == "created":
                created += 1
        logger.info(
            "Builtin skills seeded from %s: %d new version(s)", skills_dir, created
        )
        return created


class SkillNameReservedError(ValueError):
    def __init__(self, name: str) -> None:
        super().__init__(f"Skill name {name!r} is reserved for a builtin skill.")
        self.name = name


class SkillNameTakenError(ValueError):
    """The name belongs to another owner; only they or an admin may push it."""

    def __init__(self, name: str, owner: str | None) -> None:
        if owner is None:
            message = f"Skill {name!r} has no owner; only an admin may push it."
        else:
            message = (
                f"Skill {name!r} belongs to {owner}; "
                "only its owner or an admin may push it."
            )
        super().__init__(message)
        self.name = name
        self.owner = owner


class SkillSecretError(ValueError):
    """The bundle looks like it carries a credential; findings say where."""

    def __init__(self, findings: list[secret_scan.Finding]) -> None:
        super().__init__("; ".join(str(f) for f in findings))
        self.findings = findings
