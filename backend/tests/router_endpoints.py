"""Build the app-wired routers again so tests can call their endpoints directly.

Dependencies are read from ``backend.app`` at call time, so a test that patches
an app helper before calling these functions sees the patched helper.
"""

from backend import app
from backend.api.image_renames import create_image_renames_router
from backend.api.images import create_images_router
from backend.api.person_batch import create_person_batch_router
from backend.api.persons import create_persons_router
from backend.api.reclustering import create_reclustering_router
from backend.api.suggestions import create_suggestions_router


def _endpoints(router):
    return {route.name: route.endpoint for route in router.routes}


def image_rename_endpoints():
    return _endpoints(
        create_image_renames_router(
            app.get_display_platform,
            app.notify_clusters_changed,
            app.safe_cluster_mutation,
        )
    )


def suggestion_endpoints():
    return _endpoints(
        create_suggestions_router(
            safe_cluster_mutation=app.safe_cluster_mutation,
            handle_sqlite_write_contention=app._handle_sqlite_write_contention,
            shared_library_preview=app.shared_library_preview,
            notify_clusters_changed=app.notify_clusters_changed,
            mark_cluster_assignments_dirty=app.mark_cluster_assignments_dirty,
            reset_import_resources=app.reset_import_resources,
        )
    )


def person_endpoints():
    return _endpoints(
        create_persons_router(
            safe_cluster_mutation=app.safe_cluster_mutation,
            handle_sqlite_write_contention=app._handle_sqlite_write_contention,
            shared_library_preview=app.shared_library_preview,
            reset_import_resources=app.reset_import_resources,
            notify_clusters_changed=app.notify_clusters_changed,
            mark_cluster_assignments_dirty=app.mark_cluster_assignments_dirty,
            person_suggestion_worker=app.person_suggestion_worker,
            get_display_platform=app.get_display_platform,
            group_image_rows=app._group_image_rows,
        )
    )


def image_endpoints():
    return _endpoints(create_images_router(app.get_display_platform, app._group_image_rows))


def recluster_endpoints():
    return _endpoints(
        create_reclustering_router(
            app.safe_cluster_mutation,
            app.idle_recluster_scheduler,
            app.schedule_full_recluster,
        )
    )


def person_batch_endpoints():
    return _endpoints(
        create_person_batch_router(
            safe_cluster_mutation=app.safe_cluster_mutation,
            handle_sqlite_write_contention=app._handle_sqlite_write_contention,
            shared_library_preview=app.shared_library_preview,
            notify_clusters_changed=app.notify_clusters_changed,
            mark_cluster_assignments_dirty=app.mark_cluster_assignments_dirty,
            reset_import_resources=app.reset_import_resources,
        )
    )


def assignment_review_endpoints():
    from backend.api.assignment_review import create_assignment_review_router

    return _endpoints(create_assignment_review_router(app.shared_library_preview, app._SHARED_FACE_HISTORY_BLOCK))


def api_assignment_review(**query):
    return assignment_review_endpoints()["api_assignment_review"](**query)
