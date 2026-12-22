import unittest
from contextlib import closing
from unittest.mock import Mock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import app
from backend.services.cache import app_cache
from backend.services.idle_recluster import IdleReclusterScheduler
from backend.services.person_suggestions import StalePersonSuggestionError
from backend.tests.router_endpoints import recluster_endpoints, suggestion_endpoints


class ClusterApiTest(unittest.TestCase):
    def setUp(self):
        app_cache.clear()

    def tearDown(self):
        app._publish_imports_throttled.flush()
        app._publish_autocluster_throttled.flush()
        app._publish_background_cluster_progress_throttled.flush()

    @patch("backend.app.auto_cluster_queue")
    def test_autocluster_control_endpoints_delegate_to_queue(self, queue):
        queue.pause.return_value = {"id": "task-1", "status": "paused"}
        queue.resume.return_value = {"id": "task-1", "status": "running"}
        queue.cancel.return_value = {"id": "task-1", "status": "cancelling"}
        queue.dismiss.return_value = True

        self.assertEqual(app.api_pause_autocluster_task("task-1")["task"]["status"], "paused")
        self.assertEqual(app.api_resume_autocluster_task("task-1")["task"]["status"], "running")
        self.assertEqual(app.api_cancel_autocluster_task("task-1")["task"]["status"], "cancelling")
        self.assertEqual(app.api_delete_autocluster_task("task-1"), {"status": "removed"})

    @patch("backend.services.cluster_overview._library_generation", return_value=1)
    @patch("backend.services.cluster_overview.load_cluster_summaries")
    def test_clusters_returns_compact_summaries(self, load_cluster_summaries, _generation):
        load_cluster_summaries.return_value = [{"cluster_id": 7, "person_name": "Anna", "face_count": 12}]

        with closing(TestClient(app.app)) as client:
            result = client.get("/api/clusters").json()

        load_cluster_summaries.assert_called_once()
        self.assertEqual(result[0]["cluster_id"], 7)
        self.assertEqual(result[0]["face_count"], 12)

    @patch("backend.api.suggestions.accept_person_suggestion_assignments")
    def test_person_suggestions_reject_both_legacy_acceptance_formats(self, accept):
        for data in (
            {"personId": 3, "clusterIds": [9]},
            {"assignments": [{"person_id": 3, "cluster_ids": [9]}]},
        ):
            with self.subTest(data=data):
                with self.assertRaises(HTTPException) as error:
                    suggestion_endpoints()["api_accept_person_suggestions"](data)
                self.assertEqual(error.exception.status_code, 409)
        accept.assert_not_called()

    @patch("backend.api.suggestions.accept_person_suggestion_assignments")
    def test_person_suggestions_report_snapshot_conflicts(self, accept):
        accept.side_effect = StalePersonSuggestionError()
        decision = {
            "cluster_id": 9,
            "person_id": 3,
            "proposal_token": "reviewed-token",
            "face_ids": [22],
            "scope": "preview",
        }
        with self.assertRaises(HTTPException) as error:
            suggestion_endpoints()["api_accept_person_suggestions"]({"assignments": [decision]})
        self.assertEqual(error.exception.status_code, 409)
        accept.assert_called_once_with([decision])

    def test_quick_confirmations_keep_the_active_pass_and_queue_one_follow_up(self):
        for active in ("queued", "running"):
            with self.subTest(active=active):
                now = 100.0
                schedule = Mock(return_value={"status": "running"})
                scheduler = IdleReclusterScheduler(
                    app.is_backend_idle_for_reclustering,
                    schedule,
                    debounce_seconds=60,
                    retry_seconds=60,
                )
                try:
                    with (
                        patch.object(app, "idle_recluster_scheduler", scheduler),
                        patch.object(app, "auto_cluster_queue") as queue,
                        patch.object(app, "_source_scan_idle", return_value=True),
                        patch.object(app.photo_work, "may_start", return_value=True),
                        patch.object(app, "person_suggestion_worker"),
                        patch.object(app, "assignment_review_worker"),
                        patch.object(app, "notify_clusters_changed"),
                        patch.object(app, "reset_import_resources"),
                        patch("backend.api.suggestions.accept_person_suggestion_assignments", return_value=1) as accept,
                        patch("backend.services.idle_recluster.monotonic", side_effect=lambda: now),
                    ):
                        queue.snapshot.return_value = {"task": {"status": active}}
                        for face_id in range(1, 6):
                            now += 1
                            decision = {"proposal_token": f"reviewed-{face_id}", "face_ids": [face_id]}
                            result = suggestion_endpoints()["api_accept_person_suggestions"](
                                {"assignments": [decision]}
                            )
                            self.assertEqual(result["accepted_count"], 1)
                            self.assertFalse(scheduler.check_now())
                        self.assertEqual(accept.call_count, 5)
                        queue.request_cancel.assert_not_called()
                        schedule.assert_not_called()

                        queue.snapshot.return_value = {"task": {"status": "completed"}}
                        queue.blocks_background_work.return_value = False
                        now += app.REVIEW_QUIET_SECONDS - 1
                        self.assertFalse(app._person_suggestion_work_ready())
                        now += 1
                        self.assertTrue(app._person_suggestion_work_ready())
                        self.assertTrue(scheduler.check_now())
                        self.assertFalse(scheduler.check_now())
                        schedule.assert_called_once_with("idle:accept_person_suggestions")
                finally:
                    scheduler.stop()

    @patch("backend.app.assign_faces_to_person")
    @patch("backend.app.get_library_epoch", return_value="current-library")
    def test_batch_assignment_rejects_ids_from_prior_library(self, epoch, assign):
        with self.assertRaises(HTTPException) as rejected:
            app.api_batch_update_faces(
                {
                    "action": "assign_person",
                    "face_ids": [22],
                    "person_name": "Andrea",
                    "expected_library_id": "prior-library",
                }
            )
        self.assertEqual(rejected.exception.status_code, 409)
        assign.assert_not_called()

    def test_other_batch_actions_reject_ids_from_prior_library(self):
        for action, writer in (
            ("remove_from_cluster", "remove_faces_from_cluster"),
            ("create_cluster", "create_cluster_from_faces"),
            ("restore_to_manual_review", "restore_faces_to_manual_review"),
        ):
            with (
                self.subTest(action=action),
                patch.object(app, writer) as mutate,
                patch.object(app, "get_library_epoch", return_value="restored-library"),
            ):
                with self.assertRaises(HTTPException) as rejected:
                    app.api_batch_update_faces(
                        {
                            "action": action,
                            "face_ids": [22],
                            "cluster_id": 3,
                            "expected_library_id": "old-library",
                        }
                    )
                self.assertEqual(rejected.exception.status_code, 409)
                mutate.assert_not_called()

    @patch("backend.app.idle_recluster_scheduler")
    @patch("backend.app.auto_cluster_queue")
    @patch("backend.app.schedule_full_recluster")
    def test_manual_recluster_schedules_full_rebuild(self, schedule, auto_cluster_queue, idle_recluster_scheduler):
        schedule.return_value = {"id": "task-1", "status": "running"}

        result = recluster_endpoints()["api_recluster_clusters"]()

        schedule.assert_called_once_with("manual_recluster")
        self.assertTrue(result["scheduled"])
        self.assertEqual(result["status"], "running")
        self.assertEqual(result["task"]["id"], "task-1")

    @patch("backend.app.idle_recluster_scheduler")
    @patch("backend.app.auto_cluster_queue")
    @patch("backend.app.schedule_full_recluster")
    def test_manual_recluster_reports_queued_during_import(
        self, schedule, auto_cluster_queue, idle_recluster_scheduler
    ):
        schedule.return_value = {"id": "task-2", "status": "queued"}

        result = recluster_endpoints()["api_recluster_clusters"]()

        self.assertTrue(result["scheduled"])
        self.assertEqual(result["status"], "queued")

    @patch("backend.app.get_cluster_summary")
    def test_cluster_detail_returns_not_found_for_missing_cluster(self, get_cluster_summary):
        get_cluster_summary.return_value = None

        with self.assertRaises(HTTPException) as raised:
            app.api_cluster_detail(12)

        self.assertEqual(raised.exception.status_code, 404)

    @patch("backend.app.get_cluster_faces")
    @patch("backend.app.get_cluster_summary")
    def test_cluster_faces_returns_cluster_payload(
        self,
        get_cluster_summary,
        get_cluster_faces,
    ):
        get_cluster_summary.return_value = {
            "cluster_id": 5,
            "person_name": "Kai",
            "face_count": 2,
        }
        get_cluster_faces.return_value = [
            {
                "id": 1,
                "image_id": 11,
                "image_path": "/photos/a.jpg",
                "bbox_x": 1,
                "bbox_y": 2,
                "bbox_w": 3,
                "bbox_h": 4,
                "cluster_id": 5,
            }
        ]

        result = app.api_cluster_faces(5)

        get_cluster_summary.assert_called_once_with(5)
        get_cluster_faces.assert_called_once_with(5)
        self.assertEqual(result["cluster_id"], 5)
        self.assertEqual(len(result["faces"]), 1)

    @patch("backend.services.storage.get_cluster_faces")
    @patch("backend.services.storage.get_cluster_summary")
    @patch("backend.services.storage.list_face_review_groups")
    @patch("backend.services.storage.list_cluster_summaries")
    def test_cluster_overview_bundles_first_cluster_faces(
        self,
        list_cluster_summaries,
        list_face_review_groups,
        get_cluster_summary,
        get_cluster_faces,
    ):
        from backend.services import storage

        list_cluster_summaries.return_value = [
            {"cluster_id": 9, "cluster_label": None, "person_name": "Anna", "face_count": 3},
            {"cluster_id": 4, "cluster_label": None, "person_name": None, "face_count": 1},
        ]
        list_face_review_groups.return_value = [
            {"group_key": "unassigned", "label": "x", "face_count": 0, "cluster_count": 0},
        ]
        get_cluster_summary.return_value = {
            "cluster_id": 9,
            "person_name": "Anna",
            "face_count": 3,
        }
        get_cluster_faces.return_value = [{"id": 1, "cluster_id": 9}]

        result = storage.get_cluster_overview()

        # First (largest) cluster's faces are bundled, not the whole list.
        get_cluster_summary.assert_called_once_with(9)
        get_cluster_faces.assert_called_once_with(9)
        self.assertEqual(len(result["clusters"]), 2)
        self.assertEqual(result["review_groups"], list_face_review_groups.return_value)
        self.assertEqual(result["first_cluster"]["cluster_id"], 9)
        self.assertEqual(result["first_cluster"]["faces"], [{"id": 1, "cluster_id": 9}])

    @patch("backend.services.storage.list_face_review_groups")
    @patch("backend.services.storage.list_cluster_summaries")
    def test_cluster_overview_without_clusters_has_no_first_cluster(
        self,
        list_cluster_summaries,
        list_face_review_groups,
    ):
        from backend.services import storage

        list_cluster_summaries.return_value = []
        list_face_review_groups.return_value = []

        result = storage.get_cluster_overview()

        self.assertEqual(result["clusters"], [])
        self.assertIsNone(result["first_cluster"])

    @patch("backend.app.assign_cluster_to_person", side_effect=LookupError("Cluster 7 not found"))
    def test_assign_person_returns_not_found_for_missing_cluster(
        self,
        assign_cluster_to_person,
    ):
        with self.assertRaises(HTTPException) as raised:
            app.api_assign_person_to_cluster(7, {"person_name": "Kai"})

        assign_cluster_to_person.assert_called_once_with(7, "Kai")
        self.assertEqual(raised.exception.status_code, 404)

    @patch("backend.app.notify_clusters_changed")
    @patch("backend.app.mark_cluster_assignments_dirty")
    @patch("backend.app.reset_import_resources")
    @patch("backend.app.assign_cluster_to_person")
    def test_assignment_requests_idle_reclustering(
        self,
        assign_cluster_to_person,
        reset_import_resources,
        mark_dirty,
        notify_clusters_changed,
    ):
        result = app.api_assign_person_to_cluster(7, {"person_name": "Kai"})

        self.assertEqual(result, {"status": "ok"})
        assign_cluster_to_person.assert_called_once_with(7, "Kai")
        reset_import_resources.assert_called_once_with()
        mark_dirty.assert_called_once_with("assign_person")
        notify_clusters_changed.assert_called_once_with("assign_person")

    @patch("backend.app.notify_clusters_changed")
    @patch("backend.app.mark_cluster_assignments_dirty")
    @patch("backend.app.reset_import_resources")
    @patch("backend.app.assign_cluster_to_person")
    @patch.object(app, "import_queue")
    def test_cluster_mutation_is_not_blocked_during_import(
        self,
        import_queue,
        assign_cluster_to_person,
        reset_import_resources,
        mark_dirty,
        notify_clusters_changed,
    ):
        """A running import must never reject an interactive assignment."""
        import_queue.snapshot.return_value = {
            "running_count": 1,
            "queued_count": 0,
        }

        result = app.api_assign_person_to_cluster(7, {"person_name": "Kai"})

        self.assertEqual(result, {"status": "ok"})
        assign_cluster_to_person.assert_called_once_with(7, "Kai")

    @patch("backend.app.notify_clusters_changed")
    @patch("backend.app.rename_cluster")
    @patch.object(app, "auto_cluster_queue")
    @patch.object(app, "import_queue")
    def test_cluster_mutation_preempts_running_reclustering(
        self,
        import_queue,
        auto_cluster_queue,
        rename_cluster,
        notify_clusters_changed,
    ):
        """The write proceeds and asks the background pass to step aside."""
        import_queue.snapshot.return_value = {
            "running_count": 0,
            "queued_count": 0,
        }
        auto_cluster_queue.snapshot.return_value = {
            "task": {"status": "running", "kind": "full_recluster"},
        }

        result = app.api_rename_cluster(7, {"label": "Neu"})

        self.assertEqual(result, {"status": "ok"})
        rename_cluster.assert_called_once_with(7, "Neu")
        auto_cluster_queue.request_cancel.assert_called_once()

    @patch("backend.app.mark_cluster_assignments_dirty")
    @patch("backend.app.schedule_version_clustering_upgrade", return_value=False)
    @patch.object(app.event_hub, "publish")
    @patch.object(app, "import_queue")
    def test_import_completion_requests_idle_reclustering(
        self,
        import_queue,
        publish,
        schedule_version_upgrade,
        mark_dirty,
    ):
        import_queue.snapshot.side_effect = [
            {"running_count": 1, "queued_count": 0},
            {"running_count": 0, "queued_count": 0},
        ]
        app._import_was_busy = False

        app._publish_imports()
        app._publish_imports()

        mark_dirty.assert_called_once_with("import_completed")
        schedule_version_upgrade.assert_called_once_with()
        self.assertEqual(publish.call_count, 3)
        cluster_events = [call.args[1] for call in publish.call_args_list if call.args[0] == "clusters"]
        self.assertIn(
            {"reason": "import_completed", "library_id": app.get_library_epoch()},
            [{key: event.get(key) for key in ("reason", "library_id")} for event in cluster_events],
        )

    @patch.object(app, "auto_cluster_queue")
    @patch.object(app, "import_queue")
    @patch("backend.app.count_reclusterable_faces", return_value=12)
    @patch("backend.app.get_clustering_recipe_state", return_value="needed")
    def test_needed_clustering_recipe_schedules_one_upgrade(
        self,
        get_version,
        count_faces,
        import_queue,
        auto_cluster_queue,
    ):
        import_queue.has_work.return_value = False
        auto_cluster_queue.start.return_value = {
            "id": "upgrade-1",
            "reason": f"clustering_recipe:{app.CLUSTERING_RECIPE_VERSION}",
        }
        app._version_clustering_pending = False

        self.assertTrue(app.schedule_version_clustering_upgrade())

        auto_cluster_queue.start.assert_called_once_with(
            f"clustering_recipe:{app.CLUSTERING_RECIPE_VERSION}",
            kind="full_recluster",
            count_callable=app.count_reclusterable_faces,
            repair_callable=app._apply_version_clustering_upgrade,
            priority=app.PRIORITY_VERSION_UPGRADE,
            run_when_empty=False,
            yields_to_writes=True,
        )
        self.assertFalse(app._version_clustering_pending)

    @patch.object(app, "auto_cluster_queue")
    @patch("backend.app.get_clustering_recipe_state", return_value="current")
    def test_current_clustering_recipe_does_not_schedule_upgrade(
        self,
        get_version,
        auto_cluster_queue,
    ):
        app._version_clustering_pending = True

        self.assertFalse(app.schedule_version_clustering_upgrade())

        auto_cluster_queue.start.assert_not_called()
        self.assertFalse(app._version_clustering_pending)

    @patch("backend.app.get_clustering_recipe_state", return_value="needed")
    @patch("backend.app.prepare_clustering_recipe")
    @patch("backend.app.complete_clustering_recipe", return_value=True)
    @patch("backend.app.recluster_all_active_faces", return_value=8)
    @patch(
        "backend.app.auto_tune_cluster_distance_threshold",
        side_effect=ValueError("not enough labels"),
    )
    def test_upgrade_marks_recipe_only_after_successful_recluster(
        self,
        auto_tune,
        recluster,
        complete_recipe,
        prepare_recipe,
        get_state,
    ):
        progress = object()

        rebuilt = app._apply_version_clustering_upgrade(progress_callback=progress)

        self.assertEqual(rebuilt, 8)
        auto_tune.assert_called_once_with(keep_manual_profile=True)
        recluster.assert_called_once_with(
            progress_callback=progress,
            cancel_token=None,
            scoped=True,
            stage_callback=None,
            finalize_pending=True,
            commit_callback=app._notify_recluster_commit,
            work_slot=app._recluster_work_slot,
            observe=unittest.mock.ANY,
            may_write=app._pool_regroup_may_write,
            regroup_activity=None,
        )
        prepare_recipe.assert_called_once_with()
        complete_recipe.assert_called_once_with()

    @patch.object(app, "idle_recluster_scheduler")
    @patch("backend.app.get_clustering_recipe_state", return_value="pending")
    @patch("backend.app.complete_clustering_recipe", return_value=False)
    @patch("backend.app.recluster_all_active_faces", return_value=3)
    def test_upgrade_interrupted_by_review_stays_pending_without_failing(
        self,
        recluster,
        complete_recipe,
        get_state,
        scheduler,
    ):
        # Review writes do not cancel the upgrade, so a group that kept changing
        # leaves the recipe pending; the task must end normally and resume later.
        self.assertEqual(app._apply_version_clustering_upgrade(), 3)
        complete_recipe.assert_called_once_with()
        scheduler.mark_dirty.assert_called_once_with(f"clustering_recipe:{app.CLUSTERING_RECIPE_VERSION}")

    @patch.object(app, "auto_cluster_queue")
    @patch.object(app, "import_queue")
    @patch("backend.app.get_clustering_recipe_state", return_value="pending")
    def test_pending_clustering_recipe_resumes_with_scoped_count(self, get_state, import_queue, queue):
        import_queue.has_work.return_value = False
        queue.start.return_value = {"reason": f"clustering_recipe:{app.CLUSTERING_RECIPE_VERSION}"}

        self.assertTrue(app.schedule_version_clustering_upgrade())

        self.assertIs(queue.start.call_args.kwargs["count_callable"], app.count_scoped_reclusterable_faces)
        self.assertTrue(queue.start.call_args.kwargs["run_when_empty"])

    @patch.object(app, "auto_cluster_queue")
    @patch.object(app, "_source_scan_idle", return_value=True)
    @patch.object(app.photo_work, "may_start", return_value=True)
    def test_search_indexes_can_work_while_clustering_is_paused(self, may_start, source_idle, queue):
        queue.snapshot.return_value = {"task": {"status": "paused"}}

        self.assertTrue(app._visual_analysis_may_run())
        self.assertFalse(app.is_backend_idle_for_thumbnail_warmup())

    @patch.object(app, "auto_cluster_queue")
    def test_run_startup_repairs_schedules_background_task(
        self,
        auto_cluster_queue,
    ):
        auto_cluster_queue.start.return_value = {
            "id": "autocluster-1",
            "total_faces": 3,
        }

        task = app.run_startup_repairs()

        self.assertEqual(task["id"], "autocluster-1")
        auto_cluster_queue.start.assert_called_once_with("startup", priority=app.PRIORITY_STARTUP_REPAIR)

    @patch.object(app, "auto_cluster_queue")
    def test_run_startup_repairs_returns_none_when_no_cleanup_is_needed(
        self,
        auto_cluster_queue,
    ):
        auto_cluster_queue.start.return_value = None

        task = app.run_startup_repairs()

        self.assertIsNone(task)
        auto_cluster_queue.start.assert_called_once_with("startup", priority=app.PRIORITY_STARTUP_REPAIR)

    @patch.object(app, "auto_cluster_queue")
    def test_autocluster_tasks_returns_snapshot(self, auto_cluster_queue):
        auto_cluster_queue.snapshot.return_value = {
            "task": {"id": "autocluster-1", "status": "running"},
        }

        result = app.api_autocluster_tasks()

        auto_cluster_queue.snapshot.assert_called_once_with()
        self.assertEqual(result["task"]["id"], "autocluster-1")


if __name__ == "__main__":
    unittest.main()
