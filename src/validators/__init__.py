"""Schema validation, duplicate detection, and conflict analysis package."""

from src.validators.deduplicator import Deduplicator, VerificationEngine
from src.validators.schema_validator import SchemaValidator, ValidationResult

__all__ = [
    "SchemaValidator",
    "ValidationResult",
    "Deduplicator",
    "VerificationEngine",
]
