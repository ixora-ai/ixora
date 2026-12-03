"""Feature flags — opt-in gates for agent variants and runtime behavior."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from ._types import BoolEnv


class FeatureFlags(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    enable_builder: BoolEnv = Field(default=True, alias="IXORA_ENABLE_BUILDER")
    a2a_interface: BoolEnv = Field(default=False, alias="A2A_INTERFACE")
    # The agno schedule poller (app.main only): schedules and Company Routines
    # fire, and Company's automation tick runs.
    scheduler: BoolEnv = Field(default=True, alias="IXORA_SCHEDULER")
    # agno's durable run queue on the main database (app.main only): a
    # background run becomes a row of ai.agno_jobs that a worker claims.
    # Company Tasks run only through it.
    durable_queue: BoolEnv = Field(default=True, alias="IXORA_DURABLE_QUEUE")
    # Company OS (/company routes, Mini Agent) and Ixora Assistant with Platform
    # Builder (app.main only).
    company: BoolEnv = Field(default=True, alias="IXORA_COMPANY")
    agno_tracing: BoolEnv = Field(default=True, alias="AGNO_TRACING")
    # Off: members cannot add personal toolkits (external MCP servers); only
    # admins add toolkits. Instance toolkits and members' existing personal
    # ones keep working.
    member_toolkits: BoolEnv = Field(default=True, alias="IXORA_MEMBER_TOOLKITS")
