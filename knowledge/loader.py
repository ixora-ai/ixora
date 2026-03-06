"""Generic knowledge loader — seeds a Knowledge vector DB from a directory of files.

Scans all immediate subdirectories of the given path and inserts their files
into the Knowledge instance. Works for any domain (security, operations, etc.).

Usage as library:
    from knowledge.loader import load_knowledge_dir
    load_knowledge_dir(my_knowledge, my_dir)

Usage as CLI:
    Domains should provide their own thin CLI wrapper (see knowledge/security/scripts/).
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agno.knowledge import Knowledge


def load_knowledge_dir(
    knowledge: Knowledge,
    knowledge_dir: Path,
    *,
    recreate: bool = False,
    prefix: str = "",
) -> None:
    """Load all subdirectories of *knowledge_dir* into *knowledge*.

    Args:
        knowledge: The Knowledge instance to populate.
        knowledge_dir: Root directory containing subdirectories of files.
        recreate: If True, drop and recreate the vector DB first.
        prefix: Optional prefix for batch names (e.g. "security-").
    """
    if recreate and knowledge.vector_db:
        print("Recreating knowledge base (dropping existing data)...\n")
        knowledge.vector_db.drop()
        knowledge.vector_db.create()

    print(f"Loading knowledge from: {knowledge_dir}\n")

    for subdir in sorted(
        p for p in knowledge_dir.iterdir() if p.is_dir() and not p.name.startswith(".")
    ):
        files = [
            f for f in subdir.iterdir() if f.is_file() and not f.name.startswith(".")
        ]
        print(f"  {subdir.name}/: {len(files)} files")

        if files:
            batch_name = f"{prefix}{subdir.name}" if prefix else subdir.name
            knowledge.insert(name=batch_name, path=str(subdir))

    print("\nDone!")
