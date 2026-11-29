"""Tests for 2-way Google Sheets Apps Script sync, header migration, required token, and conflict resolution."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from app.core.state_machine import WorkflowError
from app.database.storage import open_scopes
from app.providers.capcut_live_provider import map_checker_output
from app.services.google_sheets import (
    SHEET_HEADERS,
    TOKEN_PLACEHOLDER,
    apply_sheet_push_matrix,
    build_sheet_rows,
    migrate_sheet_headers,
    pull_from_sheet,
    push_to_sheet,
    sync_with_sheet,
    validate_apps_script_url,
    validate_sheet_token,
)
from app.services.tasks import TaskStore
from app.services.workspace import Workspace


LEGACY_V1_HEADERS = [
    'Email', 'Phiên Live', 'Gói', 'Ưu đãi', 'Giá mua', 'Gia hạn',
    'Tiền tệ', 'Nguồn giá', 'Danh tính', 'CapCut UID',
    'Kiểm tra lúc', 'Tác vụ', 'Nhãn', 'Ghi chú',
]
LEGACY_V2_HEADERS = [
    'Email', 'Phiên Live', 'Gói', 'Ưu đãi', 'Giá mua', 'Gia hạn',
    'Thanh toán', 'Tự gia hạn', 'Hết hạn', 'CapCut UID',
    'Kiểm tra lúc', 'Ghi chú tự động', 'Nhãn', 'Ghi chú',
]


class GoogleSheetsTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db, self.demo = open_scopes(self.root)
        self.addCleanup(self.db.engine.dispose)
        self.addCleanup(self.demo.engine.dispose)
        self.workspace = Workspace(self.db, False)

    def test_url_and_mandatory_shared_token_validation(self):
        valid = 'https://script.google.com/macros/s/AKfycbxTest123/exec'
        self.assertEqual(validate_apps_script_url(valid), valid)
        for bad in (
            '',
            'http://script.google.com/macros/s/AKfycbxTest123/exec',
            'https://evil.example.com/macros/s/AKfycbxTest123/exec',
            'https://script.google.com/home',
            'http://127.0.0.1:8080/macros/s/test/exec',
        ):
            with self.assertRaises(WorkflowError):
                validate_apps_script_url(bad)

        self.assertEqual(validate_sheet_token('strong-token-123'), 'strong-token-123')
        for bad_token in ('', '   ', 'short', TOKEN_PLACEHOLDER):
            with self.assertRaises(WorkflowError):
                validate_sheet_token(bad_token)

    def test_legacy_v1_and_v2_header_migration_preserves_columns_and_user_data(self):
        # Legacy v1 sheet with extra user columns ('Khách', 'SĐT') at O, P
        v1_with_user_cols = [*LEGACY_V1_HEADERS, 'Khách', 'SĐT']
        existing_row = [
            'keep@example.org', 'Phiên hợp lệ', 'Miễn phí', 'Có ưu đãi', '22.000 ₫', '222.000 ₫',
            'VND', 'Giá modal', 'MASKED_EMAIL', '7309861338615841793',
            '29/11/2026 20:00:00', 'Đã đọc dữ liệu', 'VIP-Sheet', 'Khách đã đặt',
            'Anh Nam', '0909123456',
        ]
        migrated_headers, col_map, added = migrate_sheet_headers(v1_with_user_cols)
        # Original columns MUST NOT shift; user columns stay at indices 14, 15
        self.assertEqual(migrated_headers[:len(v1_with_user_cols)], v1_with_user_cols)
        self.assertEqual(migrated_headers[14], 'Khách')
        self.assertEqual(migrated_headers[15], 'SĐT')
        self.assertEqual(added, ['Trạng thái dữ liệu', 'Thanh toán', 'Tự gia hạn', 'Hết hạn', 'Ghi chú tự động'])

        # Push update to existing row -> user columns and user-edited Nhãn/Ghi chú must remain intact
        pushed = apply_sheet_push_matrix(
            v1_with_user_cols,
            [existing_row],
            [{
                'email': 'keep@example.org',
                'session_state': 'Phiên hợp lệ',
                'membership': 'Pro',
                'promotion': 'Đã có Pro',
                'purchase_price': '—',
                'renewal_price': '—',
                'currency': 'VND',
                'price_scope': 'Giá cuối checkout',
                'identity_level': 'EXACT',
                'data_state': 'Mới nhất',
                'payment_status': 'Đã thanh toán',
                'renewal_status': 'Đã tắt',
                'expires_on': '29/12/2026',
                'capcut_uid': '7309861338615841793',
                'checked_at': '29/11/2026 21:15:00',
                'task_status': 'Đã đọc dữ liệu',
                'auto_note': 'Đã thanh toán 22.000 ₫ · Đã tắt gia hạn',
                'tags': 'OLD-LOCAL-TAG',
                'notes': '',
            }],
            preserve_user_fields=True,
        )
        row = pushed['rows'][0]
        # Extra user columns untouched
        self.assertEqual(row[14], 'Anh Nam')
        self.assertEqual(row[15], '0909123456')
        # User-edited Nhãn & Ghi chú on Sheets NOT overwritten
        self.assertEqual(row[col_map['tags']], 'VIP-Sheet')
        self.assertEqual(row[col_map['notes']], 'Khách đã đặt')
        self.assertEqual({c['field'] for c in pushed['conflicts']}, {'tags', 'notes'})
        # Migrated fields written into appended columns without corrupting v1 columns
        self.assertEqual(row[col_map['price_scope']], 'Giá cuối checkout')
        self.assertEqual(row[col_map['payment_status']], 'Đã thanh toán')
        self.assertEqual(row[col_map['data_state']], 'Mới nhất')

        # Legacy v2 sheet also migrates cleanly, appending v1 audit fields to the right
        v2_headers, _, v2_added = migrate_sheet_headers(LEGACY_V2_HEADERS)
        self.assertEqual(v2_headers[:len(LEGACY_V2_HEADERS)], LEGACY_V2_HEADERS)
        self.assertEqual(set(v2_added), {'Tiền tệ', 'Nguồn giá', 'Danh tính', 'Trạng thái dữ liệu', 'Tác vụ'})
        self.assertEqual(set(SHEET_HEADERS), set(v2_headers))

    def test_build_sheet_rows_preserves_price_source_identity_timestamp_and_stale_state(self):
        self.workspace.add_accounts([('fresh@example.org', 'note1', 'tag1'), ('stale@example.org', '', '')])
        accs = {a.email: a for a in self.workspace.accounts(False)}
        store = TaskStore(self.workspace)

        t1 = store.prepare([accs['fresh@example.org'].id], 'CHECK_OFFER')[0][0]
        store.finished(t1, accs['fresh@example.org'].id, 'W01', 'SUCCESS', 'OK', map_checker_output(
            accs['fresh@example.org'], dict(
                status='OK', authenticated=True, identity='f***h@example.org', identity_match_type='MASKED_EMAIL',
                tier='FREE', plan_label='Free', price_source='account_upgrade_modal',
                prices={'purchase': '22,000₫', 'renewal': '222,000₫', 'currency': 'VND', 'billing_cycle': '/month'},
                account_uid='7309861338615841793',
            )))

        # Stale account: prior verified priced read, then latest attempt failed
        t2 = store.prepare([accs['stale@example.org'].id], 'CHECK_OFFER')[0][0]
        store.finished(t2, accs['stale@example.org'].id, 'W01', 'SUCCESS', 'OK', map_checker_output(
            accs['stale@example.org'], dict(
                status='OK', authenticated=True, identity='stale@example.org', identity_match_type='EXACT',
                tier='FREE', plan_label='Free', price_source='account_upgrade_modal',
                prices={'purchase': '22,000₫', 'renewal': '222,000₫', 'currency': 'VND', 'billing_cycle': '/month'},
            )))
        t3 = store.prepare([accs['stale@example.org'].id], 'CHECK_OFFER')[0][0]
        store.finished(t3, accs['stale@example.org'].id, 'W01', 'FAILED', 'TIMEOUT · PAGE_LOADED')

        by_email = {r['email']: r for r in build_sheet_rows(self.workspace)}

        fresh = by_email['fresh@example.org']
        self.assertEqual(fresh['purchase_price'], '22.000 ₫')
        self.assertIn('Giá modal', fresh['price_scope'])
        self.assertIn('MASKED_EMAIL', fresh['identity_level'])
        self.assertTrue(bool(fresh['checked_at']))
        self.assertTrue(fresh['data_state'].startswith('Mới nhất'))

        stale = by_email['stale@example.org']
        # Never show stale price as fresh current price, yet preserve audit fields + stale marker
        self.assertEqual(stale['purchase_price'], '—')
        self.assertEqual(stale['renewal_price'], '—')
        self.assertEqual(stale['data_state'], 'Dữ liệu cũ')
        self.assertTrue(stale['price_scope'].startswith('Cũ · '))
        self.assertTrue(stale['identity_level'].startswith('Cũ · '))
        self.assertTrue(bool(stale['checked_at']))
        self.assertIn('Dữ liệu cũ', stale['auto_note'])

    def test_two_way_sync_handles_conflicts_sheet_edits_and_migration_end_to_end(self):
        self.workspace.add_accounts([
            ('conflict@example.org', 'Local old note', 'LocalTag'),
            ('localonly@example.org', 'Keep me', 'LocalNew'),
        ])
        accs = {a.email: a for a in self.workspace.accounts(False)}
        store = TaskStore(self.workspace)
        t1 = store.prepare([accs['conflict@example.org'].id], 'CHECK_OFFER')[0][0]
        store.finished(t1, accs['conflict@example.org'].id, 'W01', 'SUCCESS', 'OK', map_checker_output(
            accs['conflict@example.org'], dict(
                status='OK', authenticated=True, identity='c***t@example.org', identity_match_type='MASKED_EMAIL',
                tier='PRO', plan_label='Pro', account_uid='7674801741979911188',
            )))

        # Simulated remote Google Sheet still using legacy v1 headers + custom 'Khách' column
        sheet_state = {
            'headers': [*LEGACY_V1_HEADERS, 'Khách'],
            'rows': [
                [
                    'conflict@example.org', 'Phiên hợp lệ', 'Miễn phí', '', '', '',
                    '', '', '', '', '', '', 'SheetTag', 'User edited on Sheet', 'Anh Minh',
                ],
                [
                    'fromsheet@example.org', '', '', '', '', '',
                    '', '', '', '', '', '', 'FromSheet', 'Added on Sheet', 'Chị Hoa',
                ],
            ],
        }
        received_requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                length = int(self.headers.get('Content-Length', 0))
                body = json.loads(self.rfile.read(length).decode('utf-8'))
                received_requests.append(body)
                if body.get('token') != 'shared-tok-999':
                    resp = {'ok': False, 'error': 'INVALID_TOKEN'}
                elif body.get('action') == 'pull':
                    hdrs, cmap, migrated = migrate_sheet_headers(sheet_state['headers'])
                    sheet_state['headers'] = hdrs
                    for r in sheet_state['rows']:
                        r.extend([''] * (len(hdrs) - len(r)))
                    out_rows = [
                        {
                            'email': r[cmap['email']],
                            'tags': r[cmap['tags']],
                            'notes': r[cmap['notes']],
                            'password': 'must-never-be-imported',
                        }
                        for r in sheet_state['rows']
                    ]
                    out_rows.append({'email': 'bad@demo.example', 'tags': '', 'notes': ''})
                    resp = {'ok': True, 'rows': out_rows, 'migrated_columns': migrated}
                else:
                    res = apply_sheet_push_matrix(
                        sheet_state['headers'],
                        sheet_state['rows'],
                        body.get('rows', []),
                        preserve_user_fields=body.get('preserve_user_fields', True),
                    )
                    sheet_state['headers'] = res['headers']
                    sheet_state['rows'] = res['rows']
                    resp = {
                        'ok': True,
                        'updated': res['updated'],
                        'created': res['created'],
                        'conflicts': res['conflicts'],
                        'migrated_columns': res['migrated_columns'],
                    }
                raw = json.dumps(resp).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = HTTPServer(('127.0.0.1', 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def close_server():
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

        self.addCleanup(close_server)
        url = f'http://127.0.0.1:{server.server_address[1]}/macros/s/test/exec'

        with patch('app.services.google_sheets.validate_apps_script_url', side_effect=lambda u: u):
            # Missing / wrong tokens rejected
            with self.assertRaises(WorkflowError):
                pull_from_sheet(url, self.workspace, token='')
            with self.assertRaises(WorkflowError):
                pull_from_sheet(url, self.workspace, token='wrong-tok-999')

            # Two-way sync
            result = sync_with_sheet(url, self.workspace, token='shared-tok-999')

            # Direct push when user edits Sheet AFTER pull must STILL preserve Sheet edits without overwriting
            _, cmap, _ = migrate_sheet_headers(sheet_state['headers'])
            sheet_state['rows'][0][cmap['notes']] = 'Fresh Sheet note after pull'
            direct_push = push_to_sheet(url, self.workspace, token='shared-tok-999')

        # Pull imported fromsheet@example.org, adopted Sheet's tags/notes for conflict@example.org, logged conflicts
        self.assertEqual(result['pulled']['added'], 1)
        self.assertEqual(result['pulled']['updated_metadata'], 1)
        self.assertEqual(len(result['pulled']['conflicts']), 2)
        updated_local = self.workspace.account_by_email('conflict@example.org')
        self.assertEqual((updated_local.tags, updated_local.notes), ('SheetTag', 'User edited on Sheet'))
        self.assertIsNotNone(self.workspace.account_by_email('fromsheet@example.org'))

        # Direct push preserved the brand-new Sheet edit and surfaced an explicit conflict
        self.assertEqual(len(direct_push['conflicts']), 1)
        self.assertEqual(direct_push['conflicts'][0]['resolution'], 'KEPT_SHEET')
        self.assertEqual(sheet_state['rows'][0][cmap['notes']], 'Fresh Sheet note after pull')
        # Custom 'Khách' column untouched across migration + multiple pushes
        self.assertEqual(sheet_state['rows'][0][14], 'Anh Minh')
        self.assertEqual(sheet_state['rows'][1][14], 'Chị Hoa')
        # No password leaked anywhere
        self.assertNotIn('must-never-be-imported', json.dumps(received_requests))


if __name__ == '__main__':
    unittest.main()
