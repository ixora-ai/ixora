"""Boot-time auth setup, run after the ``ixora`` tables exist."""

from __future__ import annotations

import logging

from auth.principals import get_principal_service
from config import settings

logger = logging.getLogger(__name__)


def bootstrap_auth() -> None:
    """Create the principals and tokens the configured auth mode needs.

    ``IXORA_AUTH=none`` needs the ``local`` admin. ``IXORA_ADMIN_TOKEN_SHA256``
    registers an admin token, generated outside the container, for principal
    ``admin``; restarting with the same hash changes nothing.
    """
    service = get_principal_service()
    if settings.auth.mode == "none":
        service.ensure_local_principal()
        logger.warning(
            "IXORA_AUTH=none: every request runs as the local admin without a "
            "token. Use it for local development only."
        )
    if settings.auth.admin_token_sha256:
        service.ensure_bootstrap_admin(settings.auth.admin_token_sha256)
