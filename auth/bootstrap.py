"""Boot-time auth setup, run after the ``ixora`` tables exist and before
``create_agent_os``."""

from __future__ import annotations

import logging
import os

from auth.principals import get_principal_service
from auth.roles import reconcile_templates
from auth.service_accounts import resync_service_accounts
from auth.control_plane import check_settings
from config import settings
from db.engine import get_engine

logger = logging.getLogger(__name__)

# agno trusts a key in either variable to verify access JWTs: a planted key
# would let its holder sign in as anyone.
_REFUSED_ENV = ("JWT_VERIFICATION_KEY", "JWT_JWKS_FILE")


def bootstrap_auth() -> None:
    """Refuse agno's JWT key variables, bring the shipped roles into agno's role
    store (:func:`auth.roles.reconcile_templates`), resync the service accounts
    that hold a role (:func:`auth.service_accounts.resync`: it heals a sync a
    crash interrupted and applies template additions), then create the
    principals and keys the configured auth mode needs.

    ``IXORA_AUTH=none`` boots only with ``RUNTIME_ENV=dev``, and needs the
    ``local`` admin (enabled). Token mode disables ``local``, so schedules
    created in none mode stop running as it. ``IXORA_ADMIN_TOKEN_SHA256``
    registers a bootstrap sign-in key the operator generated for principal
    ``admin``; restarting with the same hash changes nothing, and restarting
    without it revokes every bootstrap key. In token mode, when no admin can sign in, the
    log says how to invite one.
    """
    check_settings()
    if settings.auth.mode == "token":
        planted = [name for name in _REFUSED_ENV if os.environ.get(name)]
        if planted:
            raise RuntimeError(
                f"{' and '.join(planted)} set: ixora signs its own access tokens "
                "with a key derived from the vault key, and refuses other JWT "
                "keys. Unset them."
            )
    elif settings.runtime.runtime_env != "dev":
        raise RuntimeError(
            "IXORA_AUTH=none (no credentials, every request is the local admin) "
            "needs RUNTIME_ENV=dev. Use IXORA_AUTH=token and invite the first "
            "admin with `python -m auth invite <name> --role admin`."
        )
    reconcile_templates(get_engine())
    if resynced := resync_service_accounts(get_engine()):
        logger.info(
            "Resynced %d service account(s) to their roles: %s",
            len(resynced),
            ", ".join(resynced),
        )
    service = get_principal_service()
    if settings.auth.mode == "token":
        service.disable_local_principal()
    else:
        service.ensure_local_principal()
        logger.warning(
            "IXORA_AUTH=none: every request from this machine runs as the local "
            "admin without a credential. Use it for local development only."
        )
    if settings.auth.admin_token_sha256:
        service.ensure_bootstrap_admin(settings.auth.admin_token_sha256)
    else:
        service.revoke_bootstrap_keys()
    if settings.auth.mode == "token" and not service.admin_can_sign_in():
        logger.warning(
            "No admin can sign in. Run `python -m auth invite <name> --role admin` "
            "in the API container."
        )
