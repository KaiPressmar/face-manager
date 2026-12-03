import tempfile
import unittest
from pathlib import Path

from backend.services.linux_hardware import linux_hardware_inventory


class LinuxHardwareTest(unittest.TestCase):
    def test_explicit_refresh_replaces_the_cached_snapshot_after_hotplug(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cpuinfo = root / "cpuinfo"
            cpuinfo.write_text("model name : First CPU\n", encoding="ascii")
            pci = root / "pci"
            pci.mkdir()
            cached = linux_hardware_inventory(cpuinfo, pci)
            cpuinfo.write_text("model name : Second CPU\n", encoding="ascii")
            gpu = pci / "0000:01:00.0"
            gpu.mkdir()
            (gpu / "class").write_text("0x030200\n", encoding="ascii")
            (gpu / "vendor").write_text("0x10de\n", encoding="ascii")
            (gpu / "device").write_text("0x2601\n", encoding="ascii")

            self.assertEqual(linux_hardware_inventory(cpuinfo, pci), cached)
            refreshed = linux_hardware_inventory(cpuinfo, pci, refresh=True)
            self.assertEqual(refreshed["cpu_name"], "Second CPU")
            self.assertEqual(refreshed["graphics"], [{"vendor": "NVIDIA", "pci_id": "10de:2601"}])
            self.assertEqual(linux_hardware_inventory(cpuinfo, pci), refreshed)

    def test_inventory_reports_cpu_and_display_devices_before_model_setup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cpuinfo = root / "cpuinfo"
            cpuinfo.write_text("processor\t: 0\nmodel name\t: Example CPU\n", encoding="ascii")
            pci = root / "pci"
            pci.mkdir()
            gpu = pci / "0000:01:00.0"
            gpu.mkdir()
            (gpu / "class").write_text("0x030200\n", encoding="ascii")
            (gpu / "vendor").write_text("0x10de\n", encoding="ascii")
            (gpu / "device").write_text("0x2601\n", encoding="ascii")
            network = pci / "0000:02:00.0"
            network.mkdir()
            (network / "class").write_text("0x020000\n", encoding="ascii")

            inventory = linux_hardware_inventory(cpuinfo, pci)
            self.assertEqual(inventory["cpu_name"], "Example CPU")
            self.assertEqual(inventory["graphics"], [{"vendor": "NVIDIA", "pci_id": "10de:2601"}])
            self.assertTrue(inventory["graphics_complete"])

    def test_no_display_devices_and_unavailable_inventory_remain_distinct(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            absent = linux_hardware_inventory(root / "absent-cpuinfo", root / "absent-pci")
            self.assertIsNone(absent["cpu_name"])
            self.assertEqual(absent["graphics"], [])
            self.assertFalse(absent["graphics_complete"])
            pci = root / "pci"
            pci.mkdir()
            cpu_only = linux_hardware_inventory(root / "absent-cpuinfo", pci)
            self.assertEqual(cpu_only["graphics"], [])
            self.assertTrue(cpu_only["graphics_complete"])
