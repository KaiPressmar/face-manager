import unittest

from backend.services.photo_work import PhotoWork


class PhotoWorkTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.work = PhotoWork(clock=lambda: self.now, wall_time=lambda: 100 + self.now,
                              boost_workers=2, boost_seconds=10)

    def test_budget_is_shared_by_the_indices_and_released_after_exception(self):
        with self.assertRaises(RuntimeError):
            with self.work.background_slot(lambda: True) as mobile:
                self.assertTrue(mobile)
                with self.work.background_slot(lambda: True) as semantic:
                    self.assertFalse(semantic)
                raise RuntimeError("Stopped")
        with self.work.background_slot(lambda: True) as semantic:
            self.assertTrue(semantic)

    def test_boost_yields_on_foreground_and_expires(self):
        self.work.boost()
        self.assertEqual(self.work.status(), {"boosted": True, "workers": 2, "expires_at": 110})
        with self.work.background_slot(lambda: True) as first:
            with self.work.background_slot(lambda: True) as second:
                self.assertTrue(first and second)
                self.assertTrue(self.work.begin_request(foreground=True, mutation=False))
        with self.work.background_slot(lambda: True) as blocked:
            self.assertFalse(blocked)
        self.work.end_request(foreground=True, mutation=False)
        self.assertFalse(self.work.may_start())
        self.now = 1.0
        self.assertTrue(self.work.may_start())
        self.now = 10.0
        self.assertEqual(self.work.status(), {"boosted": False, "workers": 1, "expires_at": None})

    def test_install_admission_precedes_drain_and_blocks_new_mutations(self):
        self.work.begin_request(foreground=False, mutation=True)
        self.assertFalse(self.work.reserve_installer())
        self.work.end_request(foreground=False, mutation=True)
        self.work.boost()
        with self.work.background_slot(lambda: True) as started:
            self.assertTrue(started)
            self.assertTrue(self.work.reserve_installer())
            self.assertFalse(self.work.drain_background(timeout=0))
            self.assertFalse(self.work.begin_request(foreground=False, mutation=True))
            with self.work.background_slot(lambda: True) as blocked:
                self.assertFalse(blocked)
        self.assertTrue(self.work.drain_background(timeout=0))
        self.assertFalse(self.work.status()["boosted"])
        self.work.release_installer()
        self.assertTrue(self.work.begin_request(foreground=False, mutation=True))
        self.work.end_request(foreground=False, mutation=True)
