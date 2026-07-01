"""Built-in pack catalog.

To ship a new pack: add its module here and one entry to ``ALL_PACKS``. This
explicit tuple is the single place the roster is defined — greppable,
deterministic, and no directory scan or entry-point magic (Ixora ships a
handful of in-repo packs). ``template`` is a worked example, intentionally not
listed until its modules exist — copy it to start a new pack.
"""

from __future__ import annotations

from app.packs import Pack
from app.packs.catalog.ibmi_core import IBMI_CORE

ALL_PACKS: tuple[Pack, ...] = (IBMI_CORE,)
