"""Check the commit and critical application code in a PyInstaller release."""

import argparse
from pathlib import Path
from types import CodeType

from PyInstaller.archive.readers import CArchiveReader


REQUIRED_ASSETS = ('assets/accre.ico', 'assets/capcut.ico')
REQUIRED_CODE = {
    'app.services.auth_engine': ('AuthenticationEngine',),
    'app.services.credential_vault': ('CredentialVault',),
    'app.providers.capcut_live_provider': ('CapCutLiveProvider',),
    'tools.background_account_checker': (
        'read_capcut_account_ui', 'read_capcut_settings_identity', 'read_capcut_checkout', 'read_billing_history',
    ),
    'app.core.quote': ('LiveCheckoutQuote',),
    'app.services.checkout_engine': ('CheckoutEngine',),
    'app.services.workspace': ('_approved_live_quote', 'live_checkout_quote'),
    'app.services.payment_reconciliation': ('PaymentReconciliation', 'record_live_observation'),
    'app.services.subscription_engine': ('SubscriptionEngine', 'record_live_observation'),
    'app.database.storage': ('migrate_schema', 'open_scopes'),
    'app.services.google_sheets': ('_auto_note', 'sync_with_sheet'),
    'app.ui.sheets': ('open_google_sheets',),
    'app.ui.window': ('auto_push_google_sheet', 'show_version'),
    'app.version': ('version_info',),
}


def definitions(code):
    yield code.co_name
    for constant in code.co_consts:
        if isinstance(constant, CodeType):
            yield from definitions(constant)


def verify(executable, commit):
    archive = CArchiveReader(str(executable))
    archives = [name for name in archive.toc if name.endswith('.pyz')]
    if len(archives) != 1:
        raise SystemExit('Expected one embedded Python archive.')
    pyz = archive.open_embedded_archive(archives[0])
    failures = []
    stamp = 'accre-build-commit.txt'
    if stamp not in archive.toc or archive.extract(stamp).decode('ascii').strip() != commit:
        failures.append('build commit resource')
    resources = {name.replace('\\', '/') for name in archive.toc}
    failures.extend(name for name in REQUIRED_ASSETS if name not in resources)
    for module, expected in REQUIRED_CODE.items():
        if module not in pyz.toc:
            failures.append(module)
            continue
        missing = set(expected) - set(definitions(pyz.extract(module)))
        failures.extend(f'{module}.{name}' for name in sorted(missing))
    if failures:
        raise SystemExit('Release verification failed: ' + ', '.join(failures))
    print(f'PASS packaged commit, {len(REQUIRED_CODE)} modules and {len(REQUIRED_ASSETS)} icons in {executable}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('executable', type=Path)
    parser.add_argument('commit')
    arguments = parser.parse_args()
    verify(arguments.executable, arguments.commit)
