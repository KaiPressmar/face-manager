"""A separate catalog view: folder visibility does not change originals or photo records."""

from __future__ import annotations

import os
import sqlite3

from .folder_exclusions import absolute_folder


def directory_in_branch(directory: str, root: str, relative_path: str) -> bool:
    """Compare entire path components without accessing the original disk."""
    branch = os.path.normcase(os.path.normpath(absolute_folder(root, relative_path)))
    folder = os.path.normcase(os.path.normpath(directory))
    return folder == branch or folder.startswith(branch.rstrip(os.sep) + os.sep)


def register_catalog_functions(conn: sqlite3.Connection) -> None:
    conn.create_function("catalog_directory_in_branch", 3, directory_in_branch, deterministic=True)


def visible_location_sql(alias: str, *, skip_rule: bool = False) -> str:
    """Use a location alias from a static query, never user input."""
    exception = "AND (rule.source_id != ? OR rule.path_key != ?)" if skip_rule else ""
    return f"""NOT EXISTS (
        SELECT 1
        FROM catalog_hidden_branch rule JOIN import_source source ON source.id = rule.source_id
        WHERE (catalog_directory_in_branch({alias}.directory, source.folder_path, rule.relative_path)
               OR EXISTS (
                   SELECT 1 FROM json_each(source.previous_roots) previous
                   WHERE catalog_directory_in_branch({alias}.directory, previous.value, rule.relative_path)
               ))
          {exception}
    )"""


def visible_photo_sql(image_id: str) -> str:
    """Hide a photo only when every known location is hidden.

    A legacy record without any location behaves as it did before this feature.
    """
    return f"""(
        NOT EXISTS (SELECT 1 FROM catalog_hidden_branch)
        OR NOT EXISTS (SELECT 1 FROM image_location WHERE image_id = {image_id})
        OR EXISTS (SELECT 1 FROM catalog_image_location WHERE image_id = {image_id})
    )"""


def catalog_visibility_preview(
    conn: sqlite3.Connection,
    *,
    source_id: str,
    relative: str,
    path_key: str,
    hidden: bool,
    source_revision: int,
) -> dict:
    """Count changed locations and distinct photos using the current library snapshot."""
    visible_without_rule = visible_location_sql("location", skip_rule=True)
    visible_now = visible_location_sql("location")
    if hidden:
        affected_visibility = visible_now
        params = []
    else:
        affected_visibility = f"NOT ({visible_now}) AND {visible_without_rule}"
        params = [source_id, path_key]
    locations, photos, still_visible = conn.execute(
        f"""
        WITH roots AS (
            SELECT folder_path AS path FROM import_source WHERE id = ?
            UNION
            SELECT previous.value FROM import_source source, json_each(source.previous_roots) previous
            WHERE source.id = ?
        ), affected AS (
            SELECT location.image_id
            FROM image_location location
            WHERE EXISTS (
                SELECT 1 FROM roots WHERE catalog_directory_in_branch(location.directory, roots.path, ?)
            ) AND {affected_visibility}
        ), photos AS (
            SELECT DISTINCT image_id FROM affected
        )
        SELECT (SELECT count(*) FROM affected), count(*),
            coalesce(sum(EXISTS (
                SELECT 1 FROM catalog_image_location other
                WHERE other.image_id = photos.image_id
                    AND NOT EXISTS (
                        SELECT 1 FROM roots WHERE catalog_directory_in_branch(other.directory, roots.path, ?)
                    )
            )), 0)
        FROM photos
    """,
        [source_id, source_id, relative, *params, relative],
    ).fetchone()
    return {
        "source_revision": source_revision,
        "relative_path": relative,
        "hidden": hidden,
        "locations": locations,
        "photos": photos - still_visible,
        "photos_with_other_locations": still_visible,
    }
