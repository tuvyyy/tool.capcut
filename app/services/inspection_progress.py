"""Stage timing shared by browser inspection and the worker journal."""

from time import monotonic


class InspectionProgress(dict):
    NAMES = {'PAGE_LOADED': 'PAGE_LOADED', 'SESSION_VALID': 'SESSION_CHECKED',
             'IDENTITY_VERIFIED': 'IDENTITY_CHECKED', 'MEMBERSHIP_READ': 'MEMBERSHIP_READ'}

    def __init__(self, steps, token):
        super().__init__(steps)
        self.token = token
        self.started = {}

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        stage = self.NAMES.get(key)
        if stage:
            now = monotonic()
            if value == 'RUNNING':
                self.started[stage] = now
            elapsed = int((now - self.started.get(stage, now)) * 1000)
            values = {'session_state': 'SESSION_VALID'} if key == 'SESSION_VALID' and value == 'OK' else {}
            self.token.report(stage, outcome=value, elapsed_ms=elapsed, **values)
