import unittest
from unittest.mock import Mock

from backend.services.background_pass import YieldingPass


class YieldingPassTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0

    def _wait(self, seconds):
        self.now += seconds

    def _gate(self, may_publish, may_continue=None, **options):
        return YieldingPass(may_publish, may_continue, clock=lambda: self.now, wait=self._wait,
                            check_seconds=.05, **options)

    def test_without_a_continue_gate_any_blocked_publication_stops_the_pass(self):
        self.assertFalse(self._gate(Mock(return_value=False))())
        self.assertTrue(self._gate(None)())

    def test_pauses_while_only_publication_is_blocked(self):
        publish = Mock(side_effect=[True, False, False, True])
        gate = self._gate(publish, lambda: True)
        self.assertTrue(gate())
        self.assertTrue(gate())  # Throttled: no gate is consulted within the check interval.
        self.now += .05
        self.assertTrue(gate())
        self.assertEqual(publish.call_count, 4)
        self.assertAlmostEqual(gate.paused_seconds, .1)

    def test_stops_for_writes_obsolete_results_or_an_exhausted_pause_budget(self):
        self.assertFalse(self._gate(lambda: False, lambda: False)())
        self.assertFalse(self._gate(lambda: True, lambda: True, obsolete=lambda: True)())
        gate = self._gate(lambda: False, lambda: True, max_pause_seconds=1)
        self.assertFalse(gate.wait_until_publishable())
        self.assertGreaterEqual(gate.paused_seconds, 1)
        self.assertLess(gate.paused_seconds, 1.1)


if __name__ == "__main__":
    unittest.main()
