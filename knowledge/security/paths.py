"""Path constants for the security knowledge layer."""

from pathlib import Path

SECURITY_ROOT = Path(__file__).resolve().parent
KNOWLEDGE_DIR = SECURITY_ROOT / "knowledge"
ATTACK_VECTORS_DIR = KNOWLEDGE_DIR / "attack_vectors"
SERVICES_DIR = KNOWLEDGE_DIR / "services"
RULES_DIR = KNOWLEDGE_DIR / "rules"
