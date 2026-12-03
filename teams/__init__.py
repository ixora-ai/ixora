"""Team package.

Submodules are imported lazily so that ``importlib.util.find_spec``
on ``teams.*`` does not eagerly construct knowledge bases / Postgres
connections. Consumers should import the concrete team object directly:

    from teams.ibmi_team import ibmi_team
"""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    # Static-analysis-only re-exports.
    from teams.ibmi_team import ibmi_team as ibmi_team

__all__ = ["ibmi_team"]


def __getattr__(name: str) -> Any:
    if name == "ibmi_team":
        from teams.ibmi_team import ibmi_team

        return ibmi_team
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
