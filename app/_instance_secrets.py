"""Export vault instance secrets as env vars — the first step of every boot.

Imported by the entry points right after ``app._startup`` and before any
module that reads settings: ``agents.config`` and friends capture provider
keys and model settings at import. See :mod:`vault.env`.
"""

from db.url import refuse_default_db_password
from vault.env import inject_instance_secrets

# Before the first database use: exporting secrets migrates the ixora schema.
refuse_default_db_password()
inject_instance_secrets()
