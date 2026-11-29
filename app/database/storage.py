import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import uuid4

from app.core.state_machine import WorkflowError


SCHEMA_VERSION = 12
BILLING_TABLES = ('billing_receipts', 'billing_subscription_observations')
COLUMNS = {
    'accounts': {
        'tags': "TEXT NOT NULL DEFAULT ''", 'archived': 'BOOLEAN NOT NULL DEFAULT 0',
        'checked_at': 'DATETIME', 'profile_key': "VARCHAR(50) NOT NULL DEFAULT ''",
    },
    'activity': {'account_id': 'INTEGER', 'worker_id': 'VARCHAR(20)', 'task_id': 'VARCHAR(36)'},
    'settings': {'task_limit': 'INTEGER NOT NULL DEFAULT 100', 'timeout_seconds': 'INTEGER NOT NULL DEFAULT 25',
                 'browser_mode': "VARCHAR(12) NOT NULL DEFAULT 'Visible'"},
}
V3_COLUMNS = {'renewal_status': "VARCHAR(16) NOT NULL DEFAULT 'UNVERIFIED'",
              'renewal_on': 'DATE', 'renewal_checked_at': 'DATETIME'}
V4_COLUMNS = {'offer_currency': "VARCHAR(3) NOT NULL DEFAULT 'VND'",
              'offer_billing_period': "VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN'",
              'offer_terms': "TEXT NOT NULL DEFAULT ''",
              'offer_origin': "VARCHAR(16) NOT NULL DEFAULT 'LEGACY'"}
V5_COLUMNS = {'offer_check_status': "VARCHAR(24) NOT NULL DEFAULT 'NOT_CHECKED'",
              'offer_renewal_managed': 'BOOLEAN NOT NULL DEFAULT 0'}
V7_ACCOUNT_COLUMNS = {'capcut_uid': "VARCHAR(64) NOT NULL DEFAULT ''"}
V7_INSPECTION_COLUMNS = {
    'session_status': "VARCHAR(24) NOT NULL DEFAULT 'UNKNOWN'",
    'identity_level': "VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN'",
    'observed_identity': "VARCHAR(254) NOT NULL DEFAULT ''",
    'observed_name': "VARCHAR(120) NOT NULL DEFAULT ''",
    'account_uid': "VARCHAR(64) NOT NULL DEFAULT ''",
    'price_scope': "VARCHAR(24) NOT NULL DEFAULT 'UNKNOWN'",
    'expires_on': 'DATE',
    'terms': "TEXT NOT NULL DEFAULT ''",
}


V8_INSPECTION_COLUMNS = {
    'purchase_price': 'INTEGER', 'completeness': "VARCHAR(16) NOT NULL DEFAULT 'PARTIAL'",
    'started_on': 'DATE', 'renewal_on': 'DATE',
    'purchase_platform': "VARCHAR(25) NOT NULL DEFAULT 'UNKNOWN'",
    'cancellation_status': "VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN'",
    'subscription_source': "TEXT NOT NULL DEFAULT ''",
}

V9_INSPECTION_COLUMNS = {
    'subscription_state': "VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN'",
    'subscription_read_status': "VARCHAR(16) NOT NULL DEFAULT 'NOT_RUN'",
    'checkout_read_status': "VARCHAR(24) NOT NULL DEFAULT 'NOT_RUN'",
    'checkout_reason': "VARCHAR(120) NOT NULL DEFAULT ''",
}

V10_ACCOUNT_COLUMNS = {
    'checkout_access_status': "VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN'",
    'checkout_access_reason': "VARCHAR(120) NOT NULL DEFAULT ''",
}

V11_ACCOUNT_COLUMNS = {
    'session_state': "VARCHAR(24) NOT NULL DEFAULT 'SESSION_UNKNOWN'",
    'session_browser': "VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN'",
    'session_checked_at': 'DATETIME',
}
V11_TASK_COLUMNS = {
    'stage': "VARCHAR(24) NOT NULL DEFAULT ''",
    'stage_elapsed_ms': 'INTEGER NOT NULL DEFAULT 0',
    'failure_stage': "VARCHAR(24) NOT NULL DEFAULT ''",
}
V12_ACCOUNT_COLUMNS = {
    'auth_method': "VARCHAR(24) NOT NULL DEFAULT 'AUTO'",
}


def _receipt_source_missing(db):
    columns = {field[1] for field in db.execute('PRAGMA table_info(billing_receipts)')}
    return bool(columns) and 'source' not in columns


def _checkout_details_missing(db):
    columns = {field[1] for field in db.execute('PRAGMA table_info(account_inspections)')}
    return bool(columns) and 'checkout_details' not in columns


@contextmanager
def connection(path, readonly=False):
    path = Path(path).resolve()
    uri = path.as_uri() + '?mode=ro' if readonly else str(path)
    with closing(sqlite3.connect(uri, uri=readonly, timeout=5)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        yield db


def integrity(db):
    if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)] or db.execute('PRAGMA foreign_key_check').fetchone():
        raise WorkflowError('Tệp SQLite có lỗi toàn vẹn hoặc khóa ngoại.')


def _new_backup(path, title):
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    return path.parent / 'backups' / f'{title}-{stamp}-{uuid4().hex[:8]}.sqlite3'


def backup(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    sidecars = [Path(str(source) + suffix).resolve() for suffix in ('-wal', '-shm', '-journal')]
    if destination == source or destination in sidecars:
        raise WorkflowError('Chọn tệp sao lưu khác cơ sở dữ liệu đang dùng.')
    if destination.exists() and destination.samefile(source):
        raise WorkflowError('Chọn tệp sao lưu khác cơ sở dữ liệu đang dùng.')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, delete=False, suffix='.sqlite3') as temporary:
        staging = Path(temporary.name)
    try:
        with connection(source, True) as reader, connection(staging) as writer:
            reader.backup(writer)
            integrity(writer)
        staging.replace(destination)
    finally:
        staging.unlink(missing_ok=True)
    return destination


def migrate_schema(path):
    if not path.exists():
        with connection(path) as db:
            db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
        return
    with connection(path, True) as db:
        version = db.execute('PRAGMA user_version').fetchone()[0]
        legacy = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='accounts'").fetchone()
        needs_additions = _receipt_source_missing(db) or _checkout_details_missing(db)
    if version > SCHEMA_VERSION:
        raise WorkflowError('Cơ sở dữ liệu do phiên bản AccRe mới hơn tạo.')
    if version == SCHEMA_VERSION and not needs_additions:
        return
    if legacy:
        title = f'before-schema-v{max(2, version + 1)}' if version < SCHEMA_VERSION else 'before-live-checkout-columns'
        backup(path, _new_backup(path, title))
    with connection(path) as db, db:
        db.execute('BEGIN IMMEDIATE')
        if legacy:
            tables = dict(COLUMNS) if version < 2 else {}
            tables['accounts'] = tables.get('accounts', {}) | (V3_COLUMNS if version < 3 else {}) | (
                V4_COLUMNS if version < 4 else {}) | (V5_COLUMNS if version < 5 else {}) | (
                V7_ACCOUNT_COLUMNS if version < 7 else {})
            if version < 10:
                tables['accounts'].update(V10_ACCOUNT_COLUMNS)
            if version < 11:
                tables['accounts'].update(V11_ACCOUNT_COLUMNS)
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='tasks' AND type='table'").fetchone():
                    tables['tasks'] = V11_TASK_COLUMNS
            if version < 12:
                tables['accounts'].update(V12_ACCOUNT_COLUMNS)
            has_inspections = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='account_inspections'"
            ).fetchone()
            if has_inspections and version < 7:
                tables['account_inspections'] = dict(V7_INSPECTION_COLUMNS)
            if has_inspections and version < 8:
                tables['account_inspections'] = tables.get('account_inspections', {}) | V8_INSPECTION_COLUMNS
            if has_inspections and version < 9:
                tables['account_inspections'] = tables.get('account_inspections', {}) | V9_INSPECTION_COLUMNS
            if version < 8:
                tables['payments'] = {'checkout_session_id': 'VARCHAR(255)', 'receipt_id': 'VARCHAR(255)',
                                      'subscription_id': 'VARCHAR(255)'}
            for table, columns in tables.items():
                existing = {row[1] for row in db.execute(f'PRAGMA table_info({table})')}
                for column, sql_type in columns.items():
                    if column not in existing:
                        db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {sql_type}')
            if version < 8:
                db.execute('CREATE UNIQUE INDEX IF NOT EXISTS checkout_session_once ON payments(checkout_session_id)')
                db.execute('CREATE UNIQUE INDEX IF NOT EXISTS receipt_once ON payments(receipt_id)')
            if version < 2:
                db.execute("UPDATE accounts SET profile_key='account-'||id WHERE profile_key=''")
                db.execute("""UPDATE accounts SET state='CANCEL_VERIFIED'
                        WHERE state='COMPLETED' AND NOT EXISTS (
                            SELECT 1 FROM payments WHERE payments.account_id=accounts.id AND status='PAID'
                            AND actual_amount IS NOT NULL)""")
            if version < 3:
                db.execute("""UPDATE accounts SET renewal_status='OFF', renewal_checked_at=cancel_verified_at
                    WHERE state IN ('CANCEL_VERIFIED','COMPLETED') AND cancel_verified_at IS NOT NULL
                          AND cancel_evidence != '' AND expires_on IS NOT NULL AND renewal_status='UNVERIFIED'""")
        if _receipt_source_missing(db):
            db.execute("ALTER TABLE billing_receipts ADD COLUMN source VARCHAR(20) NOT NULL DEFAULT 'LEGACY_UNKNOWN'")
        if _checkout_details_missing(db):
            db.execute('ALTER TABLE account_inspections ADD COLUMN checkout_details JSON')
        db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')


def _mode(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='accre_store' AND type='table'").fetchone():
        return db.execute('SELECT mode, origin FROM accre_store WHERE id=1').fetchone()
    return None


def _set_mode(db, mode, origin):
    db.execute('CREATE TABLE IF NOT EXISTS accre_store (id INTEGER PRIMARY KEY CHECK(id=1), mode TEXT, origin TEXT)')
    db.execute('INSERT OR REPLACE INTO accre_store VALUES(1,?,?)', (mode, origin))


def _split(db, mode, origin):
    other = 1 if mode == 'live' else 0
    for table in BILLING_TABLES:
        db.execute(f'DELETE FROM {table} WHERE account_id IN (SELECT id FROM accounts WHERE demo=?)', (other,))
    db.execute('DELETE FROM account_inspections WHERE account_id IN (SELECT id FROM accounts WHERE demo=?)', (other,))
    db.execute('DELETE FROM tasks WHERE account_id IN (SELECT id FROM accounts WHERE demo=?)', (other,))
    db.execute('DELETE FROM renewal_reviews WHERE account_id IN (SELECT id FROM accounts WHERE demo=?)', (other,))
    db.execute("""DELETE FROM payment_reviews WHERE payment_id IN
        (SELECT id FROM payments WHERE demo=? OR account_id IN (SELECT id FROM accounts WHERE demo=?))""", (other, other))
    db.execute('DELETE FROM payments WHERE demo=? OR account_id IN (SELECT id FROM accounts WHERE demo=?)', (other, other))
    db.execute('DELETE FROM accounts WHERE demo=?', (other,))
    db.execute('DELETE FROM activity')
    _set_mode(db, mode, origin)
    keep = 1 - other
    for table in ('accounts', 'payments'):
        for operation in ('INSERT', 'UPDATE'):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS scope_{table}_{operation.lower()}
                BEFORE {operation} ON {table} WHEN NEW.demo != {keep}
                BEGIN SELECT RAISE(ABORT, 'Invalid workspace scope'); END""")
    integrity(db)


def open_scopes(root):
    from app.database import Database

    live_path, demo_path = root / 'accre.sqlite3', root / 'simulation.sqlite3'
    live = Database(live_path)
    try:
        with connection(live_path) as source:
            marker = _mode(source)
            if marker is None:
                # Keep the combined V1 snapshot before any scope deletes.
                backup(live_path, _new_backup(live_path, 'before-scope-split'))
                with source:
                    _set_mode(source, 'legacy', uuid4().hex)
                marker = _mode(source)
        scope, origin = marker
        if scope == 'legacy':
            if not demo_path.exists():
                staging = live_path.parent / f'.scope-{uuid4().hex}.sqlite3'
                try:
                    backup(live_path, staging)
                    with connection(staging) as demo, demo:
                        demo.execute('BEGIN IMMEDIATE')
                        _split(demo, 'simulation', origin)
                    staging.replace(demo_path)
                finally:
                    staging.unlink(missing_ok=True)
            with connection(demo_path, True) as demo:
                if _mode(demo) != ('simulation', origin):
                    raise WorkflowError('Tệp Simulation không khớp với lần di trú đang phục hồi.')
                integrity(demo)
                counts = demo.execute('SELECT (SELECT count(*) FROM accounts), (SELECT count(*) FROM payments)').fetchone()
            with connection(live_path) as source, source:
                source.execute('BEGIN IMMEDIATE')
                expected = source.execute('SELECT (SELECT count(*) FROM accounts WHERE demo=1), '
                                          '(SELECT count(*) FROM payments WHERE demo=1)').fetchone()
                if counts != expected:
                    raise WorkflowError('Số bản ghi Simulation không khớp với dữ liệu V1.')
                _split(source, 'live', origin)
        elif scope != 'live':
            raise WorkflowError('Tệp Live đang ghi nhận sai phạm vi dữ liệu.')
        if not demo_path.exists():
            raise WorkflowError('Thiếu tệp Simulation. Hãy khôi phục tệp từ bản sao trước khi mở AccRe.')
        with connection(demo_path, True) as demo:
            if _mode(demo) != ('simulation', origin):
                raise WorkflowError('Tệp Simulation không thuộc bộ dữ liệu hiện tại.')
        return live, Database(demo_path)
    except Exception:
        live.engine.dispose()
        raise


def _financial_snapshot(db):
    return set(db.execute("""SELECT p.reference,p.status,p.amount,p.actual_amount,p.budget_day,
        p.offer_revision,p.session_token,p.created_at,p.started_at,p.reconciled_at,
        a.profile_key,a.email,a.state,a.activated_on,a.expires_on,a.cancel_verified_at,
        a.renewal_status,a.renewal_on,a.renewal_checked_at,p.evidence,a.cancel_evidence,
        p.checkout_session_id,p.receipt_id,p.subscription_id
        FROM payments p JOIN accounts a ON a.id=p.account_id"""))


def restore(database, candidate):
    path = database.path.resolve()
    candidate = Path(candidate).resolve()
    if candidate == path:
        raise WorkflowError('Chọn tệp sao lưu khác cơ sở dữ liệu đang dùng.')
    with connection(candidate, True) as source, connection(path, True) as active:
        version = source.execute('PRAGMA user_version').fetchone()[0]
        marker = _mode(active)
        if version not in range(2, SCHEMA_VERSION + 1) or marker is None or _mode(source) != marker:
            raise WorkflowError('Bản sao cần cùng phạm vi, nguồn dữ liệu và phiên bản schema được hỗ trợ.')
        tables = {name for name, in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        needs_billing = not tables.issuperset(BILLING_TABLES) or _receipt_source_missing(source) or _checkout_details_missing(source)
    if version < SCHEMA_VERSION or needs_billing:
        from app.database import Database

        with TemporaryDirectory(prefix='accre-restore-') as directory:
            staged = backup(candidate, Path(directory) / 'staged.sqlite3')
            migrated = Database(staged)
            migrated.engine.dispose()
            return _restore_current(database, staged)
    return _restore_current(database, candidate)


def _review_snapshot(db):
    return set(db.execute("""SELECT r.id,p.reference,r.outcome,r.evidence,r.amount,r.checked_at
        FROM payment_reviews r JOIN payments p ON p.id=r.payment_id"""))


def _billing_snapshot(db, table):
    return set(db.execute(f'SELECT a.profile_key, b.* FROM {table} b JOIN accounts a ON a.id=b.account_id'))


def _renewal_snapshot(db):
    return set(db.execute('SELECT a.profile_key, r.* FROM renewal_reviews r JOIN accounts a ON a.id=r.account_id'))


def _checkout_restrictions(db):
    return set(db.execute("SELECT profile_key, capcut_uid FROM accounts WHERE checkout_access_status='RESTRICTED'"))


def _checkout_evidence(db):
    return set(db.execute("""SELECT a.profile_key, i.* FROM account_inspections i
        JOIN accounts a ON a.id=i.account_id
        WHERE i.checkout_details IS NOT NULL AND i.checkout_details != 'null'"""))


def _auth_preferences(db):
    return set(db.execute("SELECT profile_key, email, auth_method FROM accounts WHERE auth_method != 'AUTO'"))


def _restore_current(database, candidate):
    database.engine.dispose()
    path = database.path.resolve()
    with connection(candidate, True) as incoming, connection(path, True) as active, incoming:
        incoming.execute('BEGIN')
        integrity(incoming)
        version = incoming.execute('PRAGMA user_version').fetchone()[0]
        marker = _mode(active)
        if version != SCHEMA_VERSION or marker is None or _mode(incoming) != marker:
            raise WorkflowError('Bản sao cần cùng phạm vi, nguồn dữ liệu và phiên bản schema.')
        lost_billing = any(not _billing_snapshot(active, table).issubset(_billing_snapshot(incoming, table))
                           for table in BILLING_TABLES)
        lost_renewal = not _renewal_snapshot(active).issubset(_renewal_snapshot(incoming))
        lost_finance = (not _financial_snapshot(active).issubset(_financial_snapshot(incoming))
                        or not _review_snapshot(active).issubset(_review_snapshot(incoming))
                        or not _checkout_evidence(active).issubset(_checkout_evidence(incoming)))
        if lost_billing or lost_renewal or lost_finance:
            raise WorkflowError('Bản sao sẽ làm lùi lịch sử thanh toán hoặc bằng chứng gói. Hãy chọn bản sao mới hơn.')
        active_emergency = active.execute('SELECT emergency FROM settings WHERE id=1').fetchone()
        incoming_emergency = incoming.execute('SELECT emergency FROM settings WHERE id=1').fetchone()
        if ((active_emergency == (1,) and incoming_emergency != (1,))
                or not _checkout_restrictions(active).issubset(_checkout_restrictions(incoming))):
            raise WorkflowError('Bản sao sẽ gỡ trạng thái dừng khẩn cấp hoặc hạn chế checkout đang áp dụng.')
        if not _auth_preferences(active).issubset(_auth_preferences(incoming)):
            raise WorkflowError('Bản sao sẽ làm mất phương thức xác thực đang dùng cho hồ sơ CapCut.')
        safety = backup(path, _new_backup(path, 'before-restore'))
        with connection(path) as target:
            incoming.backup(target)
            integrity(target)
    return safety
