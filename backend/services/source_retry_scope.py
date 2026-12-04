"""SQL scope for photos registered below a recovered source directory."""

import os


def photo_location_scope(root: str) -> tuple[str, tuple[str, str]]:
    """Use a path range that excludes sibling folders with the same prefix."""
    prefix = os.path.normpath(root).rstrip(os.sep) + os.sep
    upper = prefix[:-1] + chr(ord(os.sep) + 1)
    collation = "NOCASE" if os.name == "nt" else "BINARY"
    return f"location.path COLLATE {collation} >= ? AND location.path COLLATE {collation} < ?", (prefix, upper)


def photo_source_scope(root: str) -> tuple[str, tuple[str, str]]:
    scope, bounds = photo_location_scope(root)
    return (
        f"EXISTS (SELECT 1 FROM image_location location WHERE location.image_id = image.id AND {scope})",
        bounds,
    )
