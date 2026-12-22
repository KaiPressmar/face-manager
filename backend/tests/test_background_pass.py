import unittest
from unittest.mock import Mock

from backend.services.background_pass import YieldingPass


class YieldingPassTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0

    def _wait(self, seconds):
        self.now += seconds

    def _gate(self, may_publish, may_continue=None, **options):
        return YieldingPass(
            may_publish, may_continue, clock=lambda: self.now, wait=self._wait, check_seconds=0.05, **options
        )

    def test_without_a_continue_gate_any_blocked_publication_stops_the_pass(self):
        self.assertFalse(self._gate(Mock(return_value=False))())
        self.assertTrue(self._gate(None)())

    def test_pauses_while_only_publication_is_blocked(self):
        publish = Mock(side_effect=[True, False, True])
        gate = self._gate(publish, lambda: True, may_progress=lambda: False)
        self.assertTrue(gate())
        self.assertTrue(gate())  # Throttled: no gate is consulted within the check interval.
        self.now += 0.05
        self.assertTrue(gate())
        self.assertEqual(publish.call_count, 3)
        self.assertAlmostEqual(gate.paused_seconds, 0.05)

    def test_a_steady_stream_of_reads_slows_the_pass_but_cannot_starve_it(self):
        gate = self._gate(lambda: False, lambda: True)
        work = 0.0
        for _ in range(100):
            self.assertTrue(gate())
            self.now += 0.2  # One chunk of work.
            work += 0.2
        # Every chunk is followed by a pause of about its own length.
        self.assertAlmostEqual(gate.paused_seconds, work, delta=0.3)
        self.assertIsNone(gate.stop_reason)

    def test_an_awaited_pass_ignores_reads_but_not_writes(self):
        writing = [False]
        gate = self._gate(lambda: False, lambda: True, may_progress=lambda: not writing[0])
        gate.stop_yielding_to_reads()
        for _ in range(10):
            self.assertTrue(gate.wait_until_publishable(strict=False))
            self.now += 0.2
        self.assertEqual(gate.paused_seconds, 0)
        writing[0] = True
        gate._wait = lambda seconds: (setattr(self, "now", self.now + seconds), writing.__setitem__(0, False))
        self.assertTrue(gate.wait_until_publishable(strict=False))
        self.assertGreater(gate.paused_seconds, 0)

    def test_writes_pause_completely_and_the_pause_budget_ends_yielding_to_reads(self):
        writing = [True]
        gate = self._gate(lambda: False, lambda: True, may_progress=lambda: not writing[0], max_pause_seconds=1)

        def finish_write(seconds):
            self.now += seconds
            if self.now >= 2:
                writing[0] = False

        gate._wait = finish_write
        self.assertTrue(gate.wait_until_publishable(strict=False))
        self.assertGreaterEqual(self.now, 2)  # Waited for the write although the budget was spent.
        self.now += 5
        started = self.now
        self.assertTrue(gate.wait_until_publishable(strict=False))  # Budget spent: no more pauses for reads.
        self.assertEqual(self.now, started)

    def test_the_strict_gate_waits_for_quiet_and_stops_after_the_pause_budget(self):
        publish = Mock(side_effect=[False, False, True])
        gate = self._gate(publish, lambda: True)
        self.assertTrue(gate.wait_until_publishable())
        self.assertAlmostEqual(gate.paused_seconds, 0.1)
        gate = self._gate(lambda: False, lambda: True, max_pause_seconds=1)
        self.assertFalse(gate.wait_until_publishable())
        self.assertEqual(gate.stop_reason, "pause_budget")

    def test_stops_for_writes_obsolete_results_or_without_a_continue_gate(self):
        gate = self._gate(lambda: False, lambda: False)
        self.assertFalse(gate())
        self.assertEqual(gate.stop_reason, "write")
        gate = self._gate(lambda: True, lambda: True, obsolete=lambda: True)
        self.assertFalse(gate())
        self.assertEqual(gate.stop_reason, "obsolete")
        gate = self._gate(lambda: False)
        self.assertFalse(gate())
        self.assertEqual(gate.stop_reason, "blocked")


if __name__ == "__main__":
    unittest.main()
