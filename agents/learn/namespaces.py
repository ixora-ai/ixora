"""
Learning Namespaces
====================

Single source of truth for all agent learning domain namespaces.

Each agent writes learnings to its own namespace. The team leader
uses ``GLOBAL`` for cross-domain learnings.
"""


class Namespace:
    """Learning domain namespace constants."""

    # Agent domains
    APPLICATION = "application"
    BACKUP = "backup"
    COMM = "comm"
    DB_APP = "db_app"
    DB_PERF = "db_perf"
    DB_UTIL = "db_util"
    HEALTH = "health"
    JOBS = "jobs"
    MIGRATION = "migration"
    MIRROR = "mirror"
    NAV = "nav"
    PERF = "perf"
    PTF = "ptf"
    SAMPLE = "sample"
    SECURITY = "security"
    SKILLS = "skills"
    SPOOL = "spool"
    SQL = "sql"
    STORAGE = "storage"
    SYS_CONFIG = "sys_config"
    SYSADMIN = "sysadmin"

    # Team domain
    GLOBAL = "global"

    @classmethod
    def all(cls) -> list[str]:
        """Return all namespace values sorted alphabetically."""
        return sorted(v for k, v in vars(cls).items() if k.isupper() and isinstance(v, str))
