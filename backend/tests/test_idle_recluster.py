import unittest
from unittest.mock import Mock, patch

from backend.services.idle_recluster import IdleReclusterScheduler


class IdleReclusterSchedulerTest(unittest.TestCase):
    def test_waits_until_idle_and_coalesces_changes(self):
        idle = Mock(return_value=False)
        schedule = Mock()
        scheduler = IdleReclusterScheduler(
            idle,
            schedule,
            debounce_seconds=60,
            retry_seconds=60,
        )
        self.addCleanup(scheduler.stop)

        scheduler.mark_dirty("assign_person")
        scheduler.mark_dirty("remove_face")
        self.assertFalse(scheduler.check_now())
        schedule.assert_not_called()

        idle.return_value = True
        self.assertTrue(scheduler.check_now())
        schedule.assert_called_once_with("idle:remove_face")
        self.assertFalse(scheduler.check_now())

    def test_seconds_until_settled_counts_down_from_the_last_change(self):
        scheduler = IdleReclusterScheduler(lambda: False, Mock(), debounce_seconds=60, retry_seconds=60)
        self.addCleanup(scheduler.stop)
        self.assertEqual(scheduler.seconds_until_settled(4.0), 0.0)
        with patch("backend.services.idle_recluster.monotonic", return_value=1000.0):
            scheduler.mark_dirty("assign_person")
        with patch("backend.services.idle_recluster.monotonic", return_value=1001.5):
            self.assertAlmostEqual(scheduler.seconds_until_settled(4.0), 2.5)
            self.assertFalse(scheduler.changes_settled(4.0))
        with patch("backend.services.idle_recluster.monotonic", return_value=1004.0):
            self.assertEqual(scheduler.seconds_until_settled(4.0), 0.0)
            self.assertTrue(scheduler.changes_settled(4.0))

    def test_clear_prevents_pending_automatic_run(self):
        schedule = Mock()
        scheduler = IdleReclusterScheduler(
            lambda: True,
            schedule,
            debounce_seconds=60,
        )
        self.addCleanup(scheduler.stop)

        scheduler.mark_dirty("assign_person")
        scheduler.clear()

        self.assertFalse(scheduler.check_now())
        schedule.assert_not_called()

    def test_retries_when_background_race_prevents_scheduling(self):
        schedule = Mock(return_value=None)
        scheduler = IdleReclusterScheduler(
            lambda: True,
            schedule,
            debounce_seconds=60,
            retry_seconds=60,
        )
        self.addCleanup(scheduler.stop)

        scheduler.mark_dirty("assign_person")

        self.assertFalse(scheduler.check_now())
        self.assertFalse(scheduler.check_now())
        self.assertEqual(schedule.call_count, 2)

    def test_startup_checks_durable_work_without_repeating_an_empty_request(self):
        has_work = Mock(return_value=False)
        schedule = Mock()
        scheduler = IdleReclusterScheduler(lambda: True, schedule, debounce_seconds=60, has_work=has_work)
        self.addCleanup(scheduler.stop)

        scheduler.resume_pending()
        self.assertFalse(scheduler.check_now())
        self.assertFalse(scheduler.check_now())
        has_work.assert_called_once_with()
        schedule.assert_not_called()

        scheduler.stop()
        scheduler.start()
        has_work.return_value = True
        scheduler.resume_pending()
        self.assertTrue(scheduler.check_now())
        schedule.assert_called_once_with("idle:resume_pending")

    def test_stops_retrying_when_the_requested_groups_were_already_committed(self):
        has_work = Mock(side_effect=[True, False])
        schedule = Mock(return_value=None)
        scheduler = IdleReclusterScheduler(lambda: True, schedule, debounce_seconds=60, has_work=has_work)
        self.addCleanup(scheduler.stop)

        scheduler.mark_dirty("assignment")
        self.assertFalse(scheduler.check_now())
        self.assertFalse(scheduler.check_now())
        schedule.assert_called_once_with("idle:assignment")


if __name__ == "__main__":
    unittest.main()
