"""Process-wide and cross-process ownership of a dedicated browser profile."""

import msvcrt
from pathlib import Path

from app.core.state_machine import WorkflowError


class ProfileLease:
    def __init__(self, profile):
        self.profile = Path(profile).resolve()
        self.stream = None

    def __enter__(self):
        self.profile.mkdir(parents=True, exist_ok=True)
        stream = (self.profile / '.accre-profile.lock').open('a+b')
        try:
            if stream.seek(0, 2) == 0:
                stream.write(b'0')
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            stream.close()
            raise WorkflowError('PROFILE_BUSY · Hồ sơ đang được một phiên AccRe khác sử dụng.') from error
        self.stream = stream
        return self

    def close(self):
        if self.stream is not None:
            # Closing the handle releases the Windows byte lock, including on process exit.
            self.stream.close()
            self.stream = None

    def __exit__(self, *_):
        self.close()
