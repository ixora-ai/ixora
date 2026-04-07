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
    IBMI_SERVICES = "ibmi_services"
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

    # RAG domains
    KNOWLEDGE = "knowledge"

    # Security v2 domains
    SECURITY_RESEARCH = "security_research"
    SECURITY_ANALYSIS = "security_analysis"
    SECURITY_REVIEW = "security_review"

    # Security posture scanner domains
    SECURITY_AUTHORITY = "security_authority"
    SECURITY_IDENTITY = "security_identity"
    SECURITY_LIBLIST = "security_liblist"
    SECURITY_SYSCONFIG = "security_sysconfig"
    SECURITY_NETWORK = "security_network"
    SECURITY_AUDIT_COMPLIANCE = "security_audit_compliance"
    SECURITY_REMEDIATION = "security_remediation"

    # Team domain
    GLOBAL = "global"

    # Namespace → agent label(s) for display purposes
    AGENTS: dict[str, list[str]] = {
        APPLICATION: ["Application Services"],
        BACKUP: ["Backup & Recovery"],
        COMM: ["Communication & Network"],
        DB_APP: ["Database Application"],
        DB_PERF: ["Database Performance"],
        DB_UTIL: ["Database Utility"],
        GLOBAL: ["IBM i Team (cross-domain)"],
        HEALTH: ["System Health"],
        IBMI_SERVICES: ["IBM i SQL Services"],
        JOBS: ["Job Management"],
        MIGRATION: ["Migration Monitor"],
        MIRROR: ["Db2 Mirror Monitor"],
        NAV: [
            "IFS Navigator",
            "Object Navigator",
            "Message Queue Monitor",
            "Journal Inspector",
        ],
        PERF: ["Performance Monitor"],
        PTF: ["PTF Management"],
        SAMPLE: ["Sample Database"],
        KNOWLEDGE: ["Knowledge Agent"],
        SECURITY: [
            "Security Assessment",
            "Security Remediation",
            "Library List Security",
        ],
        SECURITY_RESEARCH: ["Security Assistant"],
        SECURITY_ANALYSIS: ["Security Analyst"],
        SECURITY_REVIEW: ["Security Devil's Advocate"],
        SECURITY_AUTHORITY: ["Security Authority Scanner"],
        SECURITY_IDENTITY: ["Security Identity Scanner"],
        SECURITY_LIBLIST: ["Security Library List Scanner"],
        SECURITY_SYSCONFIG: ["Security System Config Scanner"],
        SECURITY_NETWORK: ["Security Network Scanner"],
        SECURITY_AUDIT_COMPLIANCE: ["Security Audit & Compliance Scanner"],
        SECURITY_REMEDIATION: ["Security Remediation Planner"],
        SKILLS: ["Management Skills"],
        SPOOL: ["Spool File Manager"],
        SQL: ["Text-to-SQL"],
        STORAGE: ["Storage Management"],
        SYS_CONFIG: ["System Configuration"],
        SYSADMIN: ["SQL Services Explorer"],
    }

    @classmethod
    def all(cls) -> list[str]:
        """Return all namespace values sorted alphabetically."""
        return sorted(
            v for k, v in vars(cls).items() if k.isupper() and isinstance(v, str)
        )
