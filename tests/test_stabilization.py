import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from playwright.sync_api import Error

from app.core.state_machine import WorkflowError
from app.core.task_manager import CancellationToken
from app.providers.capcut_live_provider import CapCutLiveProvider
from app.providers.inspection_provider import VerificationRequired
from app.services.profile_lease import ProfileLease


class ProfileOwnershipTests(unittest.TestCase):
    def test_lease_excludes_another_handle_and_process_then_releases(self):
        with TemporaryDirectory() as directory:
            profile = Path(directory) / 'account-1'
            script = (
                'import sys; from app.services.profile_lease import ProfileLease; '
                'lease=ProfileLease(sys.argv[1]); lease.__enter__(); lease.close()'
            )
            with ProfileLease(profile):
                with self.assertRaisesRegex(WorkflowError, 'PROFILE_BUSY'):
                    with ProfileLease(profile):
                        self.fail('Concurrent ownership')
                blocked = subprocess.run([sys.executable, '-c', script, str(profile)], capture_output=True)
                self.assertNotEqual(blocked.returncode, 0)
            available = subprocess.run([sys.executable, '-c', script, str(profile)], capture_output=True)
            self.assertEqual(available.returncode, 0, available.stderr)
            crashed = subprocess.run([sys.executable, '-c',
                script.replace('lease.close()', '__import__("os")._exit(0)'), str(profile)], capture_output=True)
            self.assertEqual(crashed.returncode, 0)
            with ProfileLease(profile):
                pass

    def test_startup_and_read_failure_release_profile_and_close_context(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            profile = root / 'account-1'
            profile.mkdir()
            (profile / 'Local State').write_text('{}')
            account = SimpleNamespace(id=1, email='lease@example.test', profile_key='account-1', capcut_uid='')
            provider = CapCutLiveProvider(root, executable=sys.executable)
            with patch('app.providers.capcut_live_provider.sync_playwright') as factory:
                runtime = factory.return_value.__enter__.return_value
                runtime.chromium.launch_persistent_context.side_effect = Error('startup failure')
                with self.assertRaises(WorkflowError):
                    provider.inspect(account, CancellationToken(Event(), 10))
                with ProfileLease(profile):
                    pass
                context = MagicMock()
                runtime.chromium.launch_persistent_context.side_effect = None
                runtime.chromium.launch_persistent_context.return_value = context
                with patch('app.providers.capcut_live_provider.read_capcut_account_ui', side_effect=OSError):
                    with self.assertRaises(OSError):
                        provider.inspect(account, CancellationToken(Event(), 10))
                context.close.assert_called_once()
                self.assertTrue(runtime.chromium.launch_persistent_context.call_args.kwargs['headless'])
                with ProfileLease(profile):
                    pass

    def test_known_checkout_restriction_stops_before_browser_creation(self):
        account = SimpleNamespace(checkout_access_status='RESTRICTED')
        with patch('app.providers.capcut_live_provider.sync_playwright') as factory:
            with self.assertRaises(VerificationRequired) as error:
                CapCutLiveProvider('.').inspect_checkout(account, CancellationToken(Event(), 10))
            self.assertEqual(error.exception.reason, 'CHECKOUT_RESTRICTED')
            factory.assert_not_called()
