"""HTTP-tier tests for ``auth.dependencies.require_scope``.

Lifted from the original ``tests/test_auth.py``. With ``asyncio_mode=auto``
the helper that wrapped each coroutine in a fresh event loop is no longer
needed — pytest-asyncio drives async tests directly.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException


class TestRequireScope:
    async def test_admin_scope_bypasses_specific_scope_check(self) -> None:
        from auth.dependencies import require_scope

        check = require_scope("some:scope")
        request = MagicMock()
        request.state.scopes = ["admin"]
        await check(request)  # should not raise

    async def test_missing_scope_raises_403(self) -> None:
        from auth.dependencies import require_scope

        check = require_scope("admin")
        request = MagicMock()
        request.state.scopes = ["agents:run"]
        with pytest.raises(HTTPException) as exc_info:
            await check(request)
        assert exc_info.value.status_code == 403

    async def test_present_scope_passes(self) -> None:
        from auth.dependencies import require_scope

        check = require_scope("agents:run")
        request = MagicMock()
        request.state.scopes = ["agents:run", "teams:run"]
        await check(request)
