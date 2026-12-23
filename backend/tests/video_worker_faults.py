"""Exit a video helper on a synthetic request, independently of native codecs."""

import os
import sys

from backend.services import decode_workers
from backend.services.video_decode import _NativeVideoReader

_original_frame_at = _NativeVideoReader.frame_at


def _exit_at_half_second(self, timestamp_ms, *, step=0):
    if timestamp_ms == 500:
        os._exit(47)
    return _original_frame_at(self, timestamp_ms, step=step)


if __name__ == "__main__":
    _NativeVideoReader.frame_at = _exit_at_half_second
    sys.exit(decode_workers.worker_main(sys.argv[1:]))
