"""Load Security Knowledge — seeds vector DB from curated JSON files.

Usage:
    uv run python -m knowledge.security.scripts.load_knowledge             # Upsert
    uv run python -m knowledge.security.scripts.load_knowledge --recreate  # Drop + reload
"""

import argparse

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Load security knowledge into vector DB"
    )
    parser.add_argument(
        "--recreate",
        action="store_true",
        help="Drop existing knowledge and reload from scratch",
    )
    args = parser.parse_args()

    from knowledge.loader import load_knowledge_dir
    from knowledge.security.knowledge_base import security_knowledge
    from knowledge.security.paths import KNOWLEDGE_DIR

    load_knowledge_dir(
        security_knowledge,
        KNOWLEDGE_DIR,
        recreate=args.recreate,
        prefix="security-",
    )
