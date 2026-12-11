"""The Company file instructions a manifest agent gets match agno 3.3.3:
agno seeds no brief.md, wiki/ is the only agreed direction, and the Company
tree has no notes/ folder (``filesystems.attach``)."""

from __future__ import annotations

from agno.tools.company_files import CompanyFileTools

from filesystems.attach import COMPANY_INSTRUCTIONS, COMPANY_WRITE


def test_the_instructions_name_no_brief_and_no_notes_folder() -> None:
    text = COMPANY_INSTRUCTIONS.format(write=COMPANY_WRITE)

    assert "brief.md" not in text
    assert "notes/" not in text
    assert "wiki/rules.md" in text
    assert "save_company_page" in text


def test_agnos_toolkit_has_no_notes_database() -> None:
    """The notes left the Company files in agno 3.3.1."""
    assert "notes_db" not in CompanyFileTools.__init__.__code__.co_varnames
