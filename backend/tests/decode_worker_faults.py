"""Run a decode helper that fails natively for photos with marker names.

``exit`` and ``abort`` in a file name end the helper while decoding that file,
``once`` only on the first attempt, ``late`` after the app created the pixel
block, and ``hang`` blocks the helper.
"""

import os
import sys
import time
from pathlib import Path

from backend.services import decode_workers

_decode_file = decode_workers.decode_file
_attach_buffer = decode_workers._attach_buffer
_late = False


def _faulty_decode(path, identity=None, *, describe=False):
    global _late
    name = Path(path).name
    _late = "late" in name
    if "once" in name:
        marker = Path(f"{path}.attempted")
        if not marker.exists():
            marker.touch()
            os._exit(3)
    elif "exit" in name:
        os._exit(3)
    elif "abort" in name:
        os.abort()
    elif "hang" in name:
        time.sleep(3600)
    return _decode_file(path, identity, describe=describe)


def _faulty_attach(name):
    if _late:
        os._exit(3)
    return _attach_buffer(name)


if __name__ == "__main__":
    decode_workers.decode_file = _faulty_decode
    decode_workers._attach_buffer = _faulty_attach
    sys.exit(decode_workers.worker_main(sys.argv[1:]))
