import subprocess
from uuid import uuid4

import win32api
import win32con
import win32event
import win32gui
import win32job
import win32process
from app.services.profile_lease import ProfileLease


# Chromium reports this when the native profile lock is still held.
PROFILE_IN_USE_EXIT = 21


class BrowserProcess:
    """Own a regular Windows browser and its child processes for one AccRe profile."""

    def __init__(self, executable, profile, url):
        self.executable, self.profile = executable, profile
        self.lease = ProfileLease(profile)
        self.lease.__enter__()
        try:
            self.job = win32job.CreateJobObject(None, f'Local\\AccRe-{uuid4().hex}')
            limits = win32job.QueryInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation)
            limits['BasicLimitInformation']['LimitFlags'] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation, limits)
            self.handle, self.pid = self._launch(url)
        except Exception:
            if hasattr(self, 'job'):
                self.job.Close()
            self.lease.close()
            raise

    def _launch(self, url):
        flags = subprocess.list2cmdline([str(self.executable), f'--user-data-dir={self.profile}', '--disable-background-mode',
                                        '--no-first-run', '--new-window', url])
        handle, thread, pid, _ = win32process.CreateProcess(
            str(self.executable), flags, None, None, False, win32con.CREATE_SUSPENDED,
            None, None, win32process.STARTUPINFO())
        try:
            win32job.AssignProcessToJobObject(self.job, handle)
            win32process.ResumeThread(thread)
        except Exception:
            win32api.TerminateProcess(handle, 1)
            handle.Close()
            raise
        finally:
            thread.Close()
        return handle, pid

    def open_page(self, url):
        handle, _ = self._launch(url)
        handle.Close()

    def relaunch(self, url):
        handle, pid = self._launch(url)
        self.handle.Close()
        self.handle, self.pid = handle, pid

    def poll(self):
        if win32event.WaitForSingleObject(self.handle, 0) == win32event.WAIT_OBJECT_0:
            return win32process.GetExitCodeProcess(self.handle)
        return None

    def windows(self):
        handles = []

        def visit(hwnd, _):
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid == self.pid and win32gui.IsWindowVisible(hwnd):
                handles.append(hwnd)
            return True

        win32gui.EnumWindows(visit, None)
        return handles

    def request_close(self):
        for hwnd in self.windows():
            try:
                win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            except win32gui.error:
                # The user can close the window between enumeration and delivery.
                continue

    def focus(self):
        for hwnd in self.windows():
            try:
                if win32gui.GetClassName(hwnd) != 'Chrome_WidgetWin_1':
                    continue
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                win32gui.SetForegroundWindow(hwnd)
            except win32gui.error:
                # Windows can deny foreground activation. The taskbar can still bring the window forward.
                try:
                    win32gui.FlashWindow(hwnd, True)
                except win32gui.error:
                    return False
            return True
        return False

    def active(self):
        return win32job.QueryInformationJobObject(self.job, win32job.JobObjectBasicAccountingInformation)['ActiveProcesses'] > 0

    def terminate_remaining(self):
        win32job.TerminateJobObject(self.job, 1)

    def dispose(self):
        try:
            self.handle.Close()
            self.job.Close()
        finally:
            self.lease.close()
