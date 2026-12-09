"""Build the app-wired routers again so tests can call their endpoints directly.

Dependencies are read from ``backend.app`` at call time, so a test that patches
an app helper before calling these functions sees the patched helper.
"""

from backend import app
from backend.api.image_renames import create_image_renames_router
from backend.api.suggestions import create_suggestions_router


def _endpoints(router):
    return {route.name: route.endpoint for route in router.routes}


def image_rename_endpoints():
    return _endpoints(create_image_renames_router(
        app.get_display_platform, app.notify_clusters_changed, app.safe_cluster_mutation,
    ))


def suggestion_endpoints():
    return _endpoints(create_suggestions_router(
        safe_cluster_mutation=app.safe_cluster_mutation,
        handle_sqlite_write_contention=app._handle_sqlite_write_contention,
        shared_library_preview=app.shared_library_preview,
        notify_clusters_changed=app.notify_clusters_changed,
        mark_cluster_assignments_dirty=app.mark_cluster_assignments_dirty,
        reset_import_resources=app.reset_import_resources,
    ))
