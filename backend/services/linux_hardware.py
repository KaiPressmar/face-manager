"""Report Linux display devices independently of inference availability."""

import platform
import re
from functools import lru_cache
from pathlib import Path
from threading import Lock


_PCI_ID = re.compile(r"0x([0-9a-f]{4})", re.IGNORECASE)
_PCI_CLASS = re.compile(r"0x([0-9a-f]{6})", re.IGNORECASE)
_VENDORS = {
    "1002": "AMD",
    "10de": "NVIDIA",
    "8086": "Intel",
    "102b": "Matrox",
    "1a03": "ASPEED",
    "1af4": "Virtio",
    "15ad": "VMware",
}
_inventory_lock = Lock()


def _read(path: Path, size: int) -> str:
    with path.open(encoding="utf-8", errors="replace") as data:
        return data.read(size)


def _cpu_name(cpuinfo: Path) -> str | None:
    try:
        for line in _read(cpuinfo, 8192).splitlines():
            key, _, value = line.partition(":")
            value = " ".join(value.split())
            if key.strip().lower() in {"model name", "hardware", "processor"} and value and not value.isdecimal():
                return value[:160]
    except OSError:
        pass
    return None


def _display_devices(pci_root: Path) -> tuple[list[dict[str, str]], bool]:
    devices = []
    complete = True
    try:
        for path in pci_root.iterdir():
            try:
                category = _PCI_CLASS.fullmatch(_read(path / "class", 16).strip())
                if category is None:
                    complete = False
                    continue
                if not category[1].startswith("03"):
                    continue
                vendor = _PCI_ID.fullmatch(_read(path / "vendor", 16).strip())
                device = _PCI_ID.fullmatch(_read(path / "device", 16).strip())
            except OSError:
                complete = False
                continue
            if vendor and device:
                vendor_id = vendor[1].lower()
                devices.append({"vendor": _VENDORS.get(vendor_id, "PCI"), "pci_id": f"{vendor_id}:{device[1].lower()}"})
            else:
                complete = False
    except OSError:
        complete = False
    return devices, complete


@lru_cache(maxsize=4)
def _hardware_snapshot(cpuinfo: Path, pci_root: Path) -> dict:
    devices, complete = _display_devices(pci_root)
    return {
        "cpu_name": _cpu_name(cpuinfo),
        "architecture": platform.machine(),
        "graphics": devices,
        "graphics_complete": complete,
    }


def linux_hardware_inventory(
    cpuinfo: Path = Path("/proc/cpuinfo"),
    pci_root: Path = Path("/sys/bus/pci/devices"),
    *,
    refresh: bool = False,
) -> dict:
    """Keep OS identification cached between explicit diagnostic refreshes."""
    with _inventory_lock:
        if refresh:
            _hardware_snapshot.cache_clear()
        return _hardware_snapshot(cpuinfo, pci_root)
