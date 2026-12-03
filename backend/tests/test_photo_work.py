import unittest

from backend.services.photo_work import PhotoWork, WorkCost


class PhotoWorkTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.work = PhotoWork(clock=lambda: self.now, wall_time=lambda: 100 + self.now,
                              boost_workers=2, boost_seconds=10, memory_headroom=lambda: 2048)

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


    def test_device_budgets_are_shared_with_explicit_import_work(self):
        gpu = WorkCost(cpu=0, memory_mib=96, gpu=1)
        io = WorkCost(cpu=0, memory_mib=32, io=1)
        self.work.boost()
        with self.work.slot("import", cost=gpu, foreground_job=True) as admitted:
            self.assertTrue(admitted)
            with self.work.slot("other-gpu", cost=gpu, foreground_job=True) as denied:
                self.assertFalse(denied)
            with self.work.slot("source", cost=io) as independent:
                self.assertTrue(independent)
                self.assertEqual(self.work.measurements()["active_resources"],
                                 {"cpu": 0, "memory_mib": 128, "gpu": 1, "io": 1})
        self.assertTrue(self.work.drain_background(timeout=0))

    def test_memory_pressure_delays_index_and_releases_capacity_after_recovery(self):
        available = 300
        work = PhotoWork(clock=lambda: self.now, boost_workers=2, memory_headroom=lambda: available)
        with work.background_slot(lambda: True, "semantic") as denied:
            self.assertFalse(denied)
        available = 1024
        self.now = 2.1
        with work.background_slot(lambda: True, "semantic") as admitted:
            self.assertTrue(admitted)
            self.now += .1
        durations = work.measurements()["durations"]["semantic"]
        self.assertEqual(durations["wait"]["p95_ms"], 2100)
        self.assertEqual(durations["execution"]["p95_ms"], 100)

    def test_close_rejects_work_and_keeps_inflight_reservations_visible(self):
        with self.work.slot("job", foreground_job=True) as admitted:
            self.assertTrue(admitted)
            self.work.close()
            self.assertFalse(self.work.begin_request(foreground=True, mutation=False))
            self.assertFalse(self.work.drain_background(timeout=0))
            with self.work.slot("new-job", foreground_job=True) as denied:
                self.assertFalse(denied)
        self.assertTrue(self.work.drain_background(timeout=0))
        self.work.reopen()
        with self.work.slot("later-job", foreground_job=True) as admitted:
            self.assertTrue(admitted)
