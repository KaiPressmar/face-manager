"""Library workers start once after recovery and never after the wait is cancelled."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

from backend.services import library_worker_start


def recovery_state(*, required=False):
    return SimpleNamespace(
        recovery_required=required,
        restoring=False,
        write_lock=Mock(),
    )


class LibraryWorkerStartTest(unittest.IsolatedAsyncioTestCase):
    async def test_waits_for_recovery_and_an_available_writer_then_starts_once(self):
        library = recovery_state(required=True)
        actions = Mock()
        actions.attach_mock(library.write_lock, "writer")
        library.write_lock.acquire.side_effect = [False, True]

        async def finish_recovery(_delay):
            if library.recovery_required:
                library.write_lock.acquire.assert_not_called()
                library.recovery_required = False
            actions.start_workers.assert_not_called()

        with patch.object(library_worker_start, "sleep", side_effect=finish_recovery) as sleep:
            await library_worker_start.start_workers_after_recovery(library, actions.start_workers)

        self.assertEqual(sleep.await_args_list, [call(0.25), call(0.25)])
        self.assertEqual(
            actions.mock_calls,
            [
                call.writer.acquire(blocking=False),
                call.writer.acquire(blocking=False),
                call.start_workers(),
                call.writer.release(),
            ],
        )

    async def test_rechecks_both_recovery_flags_after_acquiring_the_writer(self):
        for changed_flag in ("restoring", "recovery_required"):
            with self.subTest(changed_flag=changed_flag):
                library = recovery_state()
                start_workers = Mock()

                def acquire(*, blocking):
                    self.assertFalse(blocking)
                    if library.write_lock.acquire.call_count == 1:
                        setattr(library, changed_flag, True)
                    return True

                async def finish_restore(_delay):
                    start_workers.assert_not_called()
                    library.write_lock.release.assert_called_once_with()
                    setattr(library, changed_flag, False)

                library.write_lock.acquire.side_effect = acquire
                with patch.object(library_worker_start, "sleep", side_effect=finish_restore) as sleep:
                    await library_worker_start.start_workers_after_recovery(library, start_workers)

                sleep.assert_awaited_once_with(0.25)
                self.assertEqual(library.write_lock.acquire.call_count, 2)
                self.assertEqual(library.write_lock.release.call_count, 2)
                start_workers.assert_called_once_with()

    async def test_releases_writer_if_startup_fails_without_retrying(self):
        library = recovery_state()
        library.write_lock.acquire.return_value = True
        start_workers = Mock(side_effect=RuntimeError("startup failed"))
        with (
            patch.object(library_worker_start, "sleep", new_callable=AsyncMock) as sleep,
            self.assertRaisesRegex(RuntimeError, "startup failed"),
        ):
            await library_worker_start.start_workers_after_recovery(library, start_workers)

        library.write_lock.release.assert_called_once_with()
        start_workers.assert_called_once_with()
        sleep.assert_not_awaited()

    async def test_lifespan_cancels_and_joins_the_wait_before_stopping_workers(self):
        from backend import app

        waiting = asyncio.Event()
        recovery_task = None
        fake_app = SimpleNamespace(state=SimpleNamespace())
        library = recovery_state(required=True)

        async def wait_until_cancelled(delay):
            nonlocal recovery_task
            self.assertEqual(delay, 0.25)
            recovery_task = asyncio.current_task()
            waiting.set()
            await asyncio.Event().wait()

        def stop_background_workers(assist_thread):
            self.assertIsNone(assist_thread)
            self.assertIsNotNone(recovery_task)
            self.assertTrue(recovery_task.cancelled())

        with (
            patch.object(app, "library", library),
            patch.object(app, "photo_work"),
            patch.object(app, "load_ui_preferences", return_value={}),
            patch.object(app, "event_hub"),
            patch.object(app, "schedule_preview_cache_cleanup"),
            patch.object(app.update_manager, "cleanup_cache"),
            patch.object(app, "auto_cluster_queue") as clustering,
            patch.object(app, "notify_clusters_changed") as notify,
            patch.object(app, "_stop_background_workers", side_effect=stop_background_workers) as stop,
            patch.object(library_worker_start, "sleep", side_effect=wait_until_cancelled),
        ):
            async with app.lifespan(fake_app):
                await asyncio.wait_for(waiting.wait(), timeout=1.0)
                self.assertFalse(recovery_task.done())

        stop.assert_called_once_with(None)
        library.write_lock.acquire.assert_not_called()
        clustering.resume_after_shutdown.assert_not_called()
        notify.assert_not_called()
