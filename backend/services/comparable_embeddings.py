"""Keep face comparisons inside the embedding space of the active model.

Vectors from another model setup are not comparable with current ones. Until
the background refresh replaces them, comparisons treat such faces like faces
without a vector. A missing space means a vector from before spaces were
recorded; migration 2 labelled every such vector, so it stays comparable.
"""

from __future__ import annotations

from ..models.embedding_space import CANONICAL_EMBEDDING_SPACE


def active_embedding_space() -> str:
    """Return the space of the loaded model, or the standard space before loading."""
    # Imported lazily: model runtime libraries are heavy and optional for queries.
    from ..models.face_model import get_active_embedding_space

    return get_active_embedding_space() or CANONICAL_EMBEDDING_SPACE


def _quoted(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def comparable_embedding_condition(alias: str | None = "f", space: str | None = None) -> str:
    """Return an SQL condition that holds for faces whose vector is comparable."""
    column = f"{alias}.embedding_space" if alias else "embedding_space"
    return f"({column} IS NULL OR {column} = {_quoted(space or active_embedding_space())})"


def comparable_embedding(alias: str | None = "f", space: str | None = None) -> str:
    """Return an SQL expression yielding the stored vector, or NULL for a foreign space."""
    column = f"{alias}.embedding" if alias else "embedding"
    return f"CASE WHEN {comparable_embedding_condition(alias, space)} THEN {column} END"
