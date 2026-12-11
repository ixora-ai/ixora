"""``app.manifest.apply.owner_notice``: the warning an admin's apply or diff
gets when it changes an agent or team that someone else owns."""

from __future__ import annotations

from app.manifest.apply import owner_notice


def test_the_notice_names_another_owner() -> None:
    assert owner_notice("agent", "alice", "admin", None, "updated") == (
        "Owned by alice, not you: this apply changes their agent and the owner "
        "stays alice."
    )


def test_no_notice_for_the_owner_a_member_or_an_unchanged_apply() -> None:
    assert owner_notice("agent", "admin", "admin", None, "updated") is None
    assert owner_notice("team", "alice", "devuser", "devuser", "updated") is None
    assert owner_notice("agent", "alice", "admin", None, "unchanged") is None
    assert owner_notice("agent", None, "admin", None, "created") is None


def test_no_notice_when_the_callers_own_id_is_unknown() -> None:
    """An admin request with no user id cannot tell whose component it is."""
    assert owner_notice("agent", "alice", None, None, "updated") is None
    assert owner_notice("team", "alice", None, None, "updated") is None
