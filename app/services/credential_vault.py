"""Secure per-profile credential storage backed by Windows Credential Manager (win32cred)."""

import os
import re

from app.core.security import normalize_email
from app.core.state_machine import WorkflowError

try:
    import pywintypes
    import win32cred
    import win32timezone  # noqa: F401 - required at runtime by win32cred.CredRead (LastWritten) in PyInstaller EXEs
except ImportError:  # pragma: no cover - non-Windows fallback
    pywintypes = None
    win32cred = None
    win32timezone = None


TARGET_PREFIX = 'AccRe:CapCut:'
PROFILE_KEY_RE = re.compile(r'(account-\d+|profile-[a-f0-9]{32})')
ERROR_NOT_FOUND = 1168


def _target_name(profile_key):
    key = str(profile_key or '').strip()
    if not PROFILE_KEY_RE.fullmatch(key):
        raise WorkflowError('Khóa hồ sơ không hợp lệ để lưu thông tin xác thực.')
    return f'{TARGET_PREFIX}{key}'


class CredentialVault:
    """Store and retrieve owner-supplied CapCut credentials in Windows Credential Manager.

    Passwords are stored exclusively in the OS credential vault (CRED_TYPE_GENERIC,
    UTF-16-LE blob) and are never persisted to SQLite, CSV, or logs.
    """

    def __init__(self, prefix=TARGET_PREFIX):
        self.prefix = prefix

    def _target(self, profile_key):
        key = str(profile_key or '').strip()
        if not PROFILE_KEY_RE.fullmatch(key):
            raise WorkflowError('Khóa hồ sơ không hợp lệ để lưu thông tin xác thực.')
        return f'{self.prefix}{key}'

    @staticmethod
    def available():
        return os.name == 'nt' and win32cred is not None

    def store_password(self, profile_key, email, password):
        if not self.available():
            raise WorkflowError('Windows Credential Manager không khả dụng trên hệ thống này.')
        normalized = normalize_email(email)
        secret = str(password or '')
        if not secret or len(secret) > 512:
            raise WorkflowError('Mật khẩu phải có từ 1 đến 512 ký tự.')
        target = self._target(profile_key)
        credential = {
            'Type': win32cred.CRED_TYPE_GENERIC,
            'TargetName': target,
            'UserName': normalized,
            'CredentialBlob': secret,
            'Persist': win32cred.CRED_PERSIST_LOCAL_MACHINE,
            'Comment': 'AccRe CapCut account authentication credential',
        }
        try:
            win32cred.CredWrite(credential, 0)
        except Exception as error:
            raise WorkflowError(f'Không lưu được thông tin xác thực vào Windows Credential Manager ({type(error).__name__}).') from error

    def load_password(self, profile_key, expected_email=None):
        if not self.available():
            return None
        target = self._target(profile_key)
        try:
            cred = win32cred.CredRead(target, win32cred.CRED_TYPE_GENERIC, 0)
        except Exception as error:
            if pywintypes is not None and isinstance(error, pywintypes.error) and error.winerror == ERROR_NOT_FOUND:
                return None
            return None
        username = str(cred.get('UserName') or '').strip().lower()
        if expected_email and username != normalize_email(expected_email):
            return None
        blob = cred.get('CredentialBlob')
        if not blob:
            return None
        try:
            if isinstance(blob, bytes):
                return blob.decode('utf-16-le')
            return str(blob)
        except UnicodeDecodeError:
            return None

    def has_credential(self, profile_key, expected_email=None):
        if not self.available():
            return False
        target = self._target(profile_key)
        try:
            cred = win32cred.CredRead(target, win32cred.CRED_TYPE_GENERIC, 0)
        except Exception:
            return False
        username = str(cred.get('UserName') or '').strip().lower()
        if expected_email and username != normalize_email(expected_email):
            return False
        return bool(cred.get('CredentialBlob'))

    def credential_status(self, profile_key, expected_email=None):
        """Return safe non-secret status: 'STORED', 'MISSING', or 'UNAVAILABLE'."""
        if not self.available():
            return 'UNAVAILABLE'
        return 'STORED' if self.has_credential(profile_key, expected_email=expected_email) else 'MISSING'

    def delete_credential(self, profile_key):
        if not self.available():
            return False
        target = self._target(profile_key)
        try:
            win32cred.CredDelete(target, win32cred.CRED_TYPE_GENERIC, 0)
            return True
        except Exception as error:
            if pywintypes is not None and isinstance(error, pywintypes.error) and error.winerror == ERROR_NOT_FOUND:
                return False
            raise WorkflowError('Không xóa được thông tin xác thực khỏi Windows Credential Manager.') from error


class MemoryCredentialVault:
    """In-memory CredentialVault double for isolated automated tests."""

    def __init__(self):
        self._items = {}

    @staticmethod
    def available():
        return True

    def store_password(self, profile_key, email, password):
        target = _target_name(profile_key)
        normalized = normalize_email(email)
        secret = str(password or '')
        if not secret or len(secret) > 512:
            raise WorkflowError('Mật khẩu phải có từ 1 đến 512 ký tự.')
        self._items[target] = (normalized, secret)

    def load_password(self, profile_key, expected_email=None):
        target = _target_name(profile_key)
        entry = self._items.get(target)
        if not entry:
            return None
        username, secret = entry
        if expected_email and username != normalize_email(expected_email):
            return None
        return secret

    def has_credential(self, profile_key, expected_email=None):
        return bool(self.load_password(profile_key, expected_email=expected_email))

    def credential_status(self, profile_key, expected_email=None):
        return 'STORED' if self.has_credential(profile_key, expected_email=expected_email) else 'MISSING'

    def delete_credential(self, profile_key):
        target = _target_name(profile_key)
        return self._items.pop(target, None) is not None
