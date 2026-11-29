import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QSettings, Qt, QTimer
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QFileDialog, QFormLayout, QLineEdit, QMenu, QMessageBox, QPushButton
from shiboken6 import isValid

from app.core.offer_check import OfferCheckStatus as Check
from app.core.state_machine import OfferState, Platform, State
from app.database.storage import open_scopes
from app.models import utc_now
from app.providers.assisted_provider import AssistedOfferProvider
from app.providers.base_provider import Offer
from app.providers.capcut_live_provider import CapCutLiveProvider
from app.providers.inspection_provider import AccountInspection
from app.services.browser import ACCOUNT_URL, SUBSCRIPTIONS
from app.services.payment_reconciliation import PaymentReconciliation
from app.services.subscription_engine import SubscriptionEngine
from app.services.credential_vault import MemoryCredentialVault
from app.services.tasks import TaskStore
from app.services.workspace import Workspace
from app.ui.account_table import SESSION_COLUMN
from app.ui.common import Form
from app.ui.subscriptions import open_subscription
from app.ui.window import MainWindow
from live_checkout_fixture import begin_live_payment, prepare_live_payment, save_checkout
from qt_fixture import QtTestCase


def until(predicate, timeout=7):
    limit = monotonic() + timeout
    if predicate():
        return True
    loop = QEventLoop()
    watcher = QTimer(interval=15)

    def check():
        if predicate() or monotonic() >= limit:
            loop.quit()

    watcher.timeout.connect(check)
    watcher.start()
    loop.exec()
    watcher.stop()
    return predicate()


class DesktopTests(QtTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.qt.setFont(QFont('Segoe UI', 10))

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.databases = open_scopes(self.root)
        for database in self.databases:
            self.addCleanup(database.engine.dispose)
        self.workspaces = {mode: Workspace(db, mode) for mode, db in zip((False, True), self.databases)}
        settings = QSettings(str(self.root / 'workspace.ini'), QSettings.Format.IniFormat)
        settings.setValue('onboarded', True)
        settings.setValue('simulation_v3', False)
        self.window = MainWindow(self.workspaces, self.root)
        vault = MemoryCredentialVault()
        self.window.tasks.inspector.vault = vault
        self.window.tasks.inspector.auth_engine.vault = vault
        self.addCleanup(self.close)
        self.window.show()
        self.assertTrue(until(lambda: self.window.read_job is None))

    def close(self):
        if isValid(self.window):
            self.window.close()

            def deleted():
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                return not isValid(self.window)

            self.assertTrue(until(deleted))

    def modal(self, callback, fill):
        errors = []

        def submit():
            dialog = QApplication.activeModalWidget()
            if not isinstance(dialog, Form):
                errors.append('Form không mở.')
                return
            try:
                fill(dialog)
                QTest.mouseClick(dialog.submit, Qt.MouseButton.LeftButton)
                if dialog.isVisible():
                    errors.append(dialog.error.text() or 'Form còn mở.')
            except Exception as error:
                errors.append(str(error))
            finally:
                if dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(65, submit)
        callback()
        self.assertEqual(errors, [])

    @staticmethod
    def control(dialog, row):
        return dialog.fields.itemAt(row, QFormLayout.ItemRole.FieldRole).widget()

    def capture(self, file):
        self.assertTrue(until(lambda: file.exists()))
        return file.read_text(encoding='utf-8-sig')

    def test_import_preview_mapping_checkbox_context_and_exports(self):
        source = self.root / 'input.csv'
        source.write_text('Nhãn;Account;Ghi chú;password\nAlpha;one@example.org;ghi nhận;hidden\n'
                          'Beta;ONE@example.org;trùng;hidden\nGamma;;thiếu;hidden\n', encoding='utf-8-sig')
        with patch.object(QFileDialog, 'getOpenFileName', return_value=(str(source), '')):
            QTest.mouseClick(self.window.actions['import'], Qt.MouseButton.LeftButton)
        self.assertTrue(until(lambda: hasattr(self.window, 'import_dialog') and not self.window.job_active))
        preview = self.window.import_dialog
        preview.selectors[0].setCurrentIndex(preview.selectors[0].findData(1))
        preview.preview()
        self.assertTrue(until(lambda: preview.commit_button.isEnabled()))
        self.assertEqual([event[2] for event in preview.model.rows], ['Hợp lệ', 'Trùng', 'Lỗi'])
        QTest.mouseClick(preview.commit_button, Qt.MouseButton.LeftButton)
        self.assertTrue(until(lambda: self.window.table.proxy.rowCount() == 1))
        self.assertEqual(self.window.table.item_at(self.window.table.proxy.index(0, 0)).account.tags, 'Alpha')
        self.window.search.setText('Alpha')
        self.assertEqual(self.window.table.proxy.rowCount(), 1)
        self.window.search.setText('missing')
        self.assertEqual(self.window.table.proxy.rowCount(), 0)
        self.window.search.clear()
        QTest.mouseClick(self.window.check_all, Qt.MouseButton.LeftButton)
        selected, = self.window.table.selected()
        self.assertEqual(selected.account.email, 'one@example.org')
        index = self.window.table.proxy.index(0, 2)
        point = self.window.table.visualRect(index).center()
        def activate_menu():
            popup = QApplication.activePopupWidget()
            if isinstance(popup, QMenu):
                popup.actions()[0].trigger()
                popup.close()
        QTimer.singleShot(80, activate_menu)
        self.window.context_menu(point)
        self.assertEqual(self.window.drawer.identifier, selected.account.id)
        self.window.drawer.dismiss()
        self.window.table.doubleClicked.emit(self.window.table.proxy.index(0, 2))
        self.assertEqual(self.window.drawer.identifier, selected.account.id)
        self.window.drawer.dismiss()
        export = self.root / 'selected.csv'
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(export), 'CSV (*.csv)')):
            from app.ui.accounts import export_accounts
            export_accounts(self.window, 'selected')
        self.assertIn('one@example.org', self.capture(export))
        self.assertNotIn('hidden', self.capture(export))

    def test_accounts_add_edit_archive_restore_and_session_fields(self):
        def fill_add(dialog):
            self.control(dialog, 0).setText('edit@example.org')
            self.control(dialog, 1).setText('test-vault-secret')
            for box in dialog.findChildren(QCheckBox):
                box.setChecked(False)

        self.modal(self.window.actions['add'].click, fill_add)
        self.assertTrue(until(lambda: self.window.table.proxy.rowCount() == 1))
        created = self.workspaces[False].account_by_email('edit@example.org')
        self.assertEqual(created.auth_method, 'EMAIL_PASSWORD')
        self.assertTrue(self.window.tasks.inspector.vault.has_credential(created.profile_key, 'edit@example.org'))
        self.window.table.selectRow(0)
        self.modal(self.window.actions['edit'].click, lambda dialog: self.control(dialog, 1).setText('SKU'))
        self.assertTrue(until(lambda: self.window.table.selected()[0].account.tags == 'SKU'))
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
            self.window.actions['delete'].click()
        self.assertTrue(until(lambda: self.window.table.proxy.rowCount() == 0))
        self.window.filter.setCurrentIndex(self.window.filter.findData('archived'))
        self.window.table.selectRow(0)
        self.window.actions['delete'].click()
        self.assertTrue(until(lambda: self.window.table.proxy.rowCount() == 0))
        self.window.filter.setCurrentIndex(0)
        self.assertEqual(self.window.table.proxy.rowCount(), 1)
        self.window.session.fields['daily_budget'].setValue(1000000000)
        self.window.session.browser_mode.setCurrentIndex(1)
        self.window.session.commit()
        cfg = self.workspaces[False].settings()
        self.assertEqual((cfg.daily_budget, cfg.browser_mode), (1000000000, 'Background'))
        for mode in ('Dark', 'Light'):
            self.window.workspace.save_advanced(10, 7, mode)
            self.window.apply_scope_theme()
            self.window.show_settings()
            QTest.qWait(25)
            spin = self.window.session.fields['daily_budget']
            editor = spin.findChild(QLineEdit)
            self.assertGreaterEqual(editor.width(), QFontMetrics(editor.font()).horizontalAdvance(editor.text()))
            self.assertEqual(editor.text().replace(',', '').replace('.', ''), '1000000000')
        self.window.drawer.dismiss()

    def test_account_details_import_receipt_and_observe_subscription(self):
        live = self.workspaces[False]
        live.add_accounts([('billing@example.org', '')])
        account = live.accounts(False)[0]
        self.window.refresh_data()
        self.assertTrue(until(lambda: self.window.table.item(account.id) is not None))
        self.window.show_detail(account.id)

        def action(title):
            return next(button for button in self.window.drawer.findChildren(QPushButton) if button.text() == title)

        path = self.root / 'receipt.json'
        path.write_text(json.dumps(dict(account_email=account.email, platform=Platform.APPLE, provider='App Store',
            plan='CapCut Pro', amount_minor=499, currency='USD', transaction_at=utc_now().isoformat() + 'Z',
            status='PAID', transaction_id='apple_fixture', evidence='App Store fixture')), encoding='utf-8')
        with patch.object(QFileDialog, 'getOpenFileName', return_value=(str(path), '')):
            self.modal(action('Nhập biên nhận JSON').click, lambda dialog: dialog.findChild(QCheckBox).setChecked(True))
        self.assertEqual(PaymentReconciliation(live).history(account.id)[0].amount_minor, 499)
        self.assertTrue(until(lambda: self.window.read_job is None))

        def observe(dialog):
            platform = self.control(dialog, 0)
            platform.setCurrentIndex(platform.findData(Platform.APPLE))
            membership = self.control(dialog, 3)
            membership.setCurrentIndex(membership.findData('ACTIVE'))
            self.control(dialog, 12).setText('Trang đăng ký App Store hiển thị gói đang hoạt động')
            dialog.findChild(QCheckBox).setChecked(True)

        self.modal(action('Ghi trạng thái gói').click, observe)
        observation = SubscriptionEngine(live).history(account.id)[0]
        self.assertEqual((observation.platform, observation.status, observation.renewal_status),
                         (Platform.APPLE, 'ACTIVE', 'UNKNOWN'))
        self.assertIsNone(observation.expires_on)
        self.assertEqual(live.account(account.id).state, State.PENDING)

    def test_simulation_checkout_unknown_reconcile_and_verify(self):
        self.window.load_demo()
        self.assertTrue(until(lambda: self.window.table.proxy.rowCount() == 9))
        self.assertEqual(self.workspaces[False].accounts(False), [])
        for key in ('daily_budget', 'session_budget', 'account_limit'):
            self.window.session.fields[key].setValue(500000)
        self.window.session.commit()
        self.window.workspace.save_advanced(20, 7, 'Light')
        self.window.search.setText('agency@')
        self.window.table.selectRow(0)
        self.assertTrue(self.window.actions['verify'].isEnabled())
        self.modal(self.window.actions['verify'].click,
                   lambda dialog: self.control(dialog, 3).setText('Bằng chứng màn hình mẫu'))
        self.assertTrue(until(lambda: self.window.single().account.state == State.CANCEL_VERIFIED))
        self.window.search.setText('editor@')
        self.window.table.selectRow(0)
        self.modal(self.window.actions['checkout'].click, lambda dialog: self.control(dialog, 0).setCurrentIndex(2))
        self.assertTrue(until(lambda: self.window.actions['reconcile'].isEnabled()))

        def paid(dialog):
            self.control(dialog, 0).setCurrentIndex(1)
            self.control(dialog, 1).setText('Biên nhận mô phỏng đã đối chiếu')
        self.modal(self.window.actions['reconcile'].click, paid)
        self.assertTrue(until(lambda: self.window.single().account.state == State.PAID))
        self.assertFalse(self.window.actions['checkout'].isEnabled())
        self.window.emergency_button.click()
        self.assertTrue(self.workspaces[False].settings().emergency)
        self.assertTrue(self.workspaces[True].settings().emergency)
        self.window.clear_emergency()
        self.assertFalse(self.window.workspace.settings().emergency)

    def test_live_browser_routes_logs_and_layout(self):
        self.workspaces[False].add_accounts([('live@example.org', '')])
        self.window.refresh_data()
        self.assertTrue(until(lambda: self.window.table.proxy.rowCount() == 1))
        self.window.table.selectRow(0)
        with patch.object(self.window.browser, 'navigate', side_effect=['account', 'request']) as navigate:
            record = self.window.single().account
            self.window.open_offer_browser(record)
            self.assertEqual(navigate.call_args.args[1], ACCOUNT_URL)
            self.assertIsNone(self.window.workspace.account(record.id).offer_checked_at)
            self.window.actions['subscription'].click()
            self.assertEqual(navigate.call_args.kwargs['visible'], True)
        self.window.browser_completed('request', True, 'Test browser · token=private')
        self.window.logs.update_events(True)
        self.window.logs.search.setText('browser')
        self.window.logs.copy()
        self.assertIn('Test browser', self.qt.clipboard().text())
        self.assertNotIn('private', self.qt.clipboard().text())
        self.window.logs.follow.setChecked(False)
        log = self.root / 'events.csv'
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(log), '')):
            self.window.logs.export()
        self.assertIn('Test browser', self.capture(log))
        self.window.logs.clear()
        self.assertEqual(self.window.logs.model.rowCount(), 0)
        self.assertTrue(self.window.workspace.activities())
        self.window.table.setColumnWidth(2, 254)
        self.window.table.setColumnHidden(6, True)
        self.window.resize(1100, 640)
        self.window.persist_layout()
        self.window.table.setColumnHidden(6, False)
        self.window.restore_layout()
        self.assertTrue(self.window.table.isColumnHidden(6))
        self.assertEqual(self.window.table.columnWidth(2), 254)

    def test_live_checkout_closing_existing_window_keeps_reservation(self):
        workspace = self.window.workspace
        workspace.add_accounts([('checkout@example.org', '')])
        account = workspace.accounts(False)[0]
        offer = Offer(OfferState.OFFER_AVAILABLE, 'CapCut Pro', Platform.WEB, 50000, 20000, 50000,
                      source='Official page fixture', billing_period='MONTHLY')
        self.window.browser._state(account.id, 'OPEN')
        token = self.window.browser.observation_token(account.id)
        self.window.browser.attest_identity(account, 'EMAIL', account.email, token)
        workspace.observe_offer_check(account.id, Check.NEEDS_MANUAL_REVIEW)
        workspace.refresh_offer(account.id, AssistedOfferProvider(account.email, offer), finding=Check.OFFER_FOUND,
                                renewal_managed=True, verify_identity=self.window.browser.require_verified)
        self.window.browser._state(account.id, 'CLOSED')
        workspace.save_advanced(5, 7, 'Light')
        for key in ('daily_budget', 'session_budget', 'account_limit'):
            self.window.session.fields[key].setValue(30000)
        self.window.session.commit()
        save_checkout(workspace, workspace.account(account.id), total='22001 VND', renewal='50000 VND')
        self.window.refresh_data()
        self.assertTrue(until(lambda: self.window.table.proxy.rowCount() == 1))
        self.window.table.selectRow(0)
        self.assertFalse(self.window.actions['checkout'].isEnabled())
        self.window.browser._state(account.id, 'OPEN')
        self.window.browser.attest_identity(account, 'EMAIL', account.email, self.window.browser.observation_token(account.id))
        self.assertTrue(until(lambda: '22.001 VND' in self.window.actions['checkout'].toolTip()))
        self.assertFalse(self.window.actions['checkout'].isEnabled())
        self.window.browser._state(account.id, 'CLOSED')
        save_checkout(workspace, workspace.account(account.id), renewal='50000 VND')
        self.window.refresh_data()
        self.window.browser._state(account.id, 'OPEN')
        self.window.browser.attest_identity(account, 'EMAIL', account.email, self.window.browser.observation_token(account.id))
        self.assertTrue(until(self.window.actions['checkout'].isEnabled))

        def confirm(dialog):
            self.assertIn('22.000', self.control(dialog, 0).text())
            self.assertIn('50.000', self.control(dialog, 1).text())
            dialog.findChild(QCheckBox).setChecked(True)

        with (patch.object(self.window.browser, 'focus') as focus,
              patch.object(self.window.browser, 'navigate') as navigate):
            self.modal(self.window.actions['checkout'].click, confirm)
            focus.assert_called_once_with(account.id)
            navigate.assert_not_called()
        self.window.browser._state(account.id, 'CLOSED')
        self.assertTrue(until(lambda: self.window.single().account.state == State.PAYMENT_UNKNOWN))
        self.assertEqual(workspace.dashboard(False)['remaining'], 8000)
        self.assertEqual(workspace.dashboard(False)['spent'], 0)
        self.assertFalse(self.window.actions['checkout'].isEnabled())

    def test_start_uses_all_active_live_accounts_without_selecting_or_opening_browser(self):
        window, workspace = self.window, self.window.workspace
        workspace.add_accounts([('first@example.org', ''), ('second@example.org', ''), ('third@example.org', '')])
        first, second, third = workspace.accounts(False)
        workspace.archive_accounts([third.id])
        window.refresh_data()
        self.assertTrue(until(lambda: window.table.proxy.rowCount() == 2 and not window.read_job))
        self.assertEqual(window.kind.currentData(), 'CHECK_OFFER')
        self.assertTrue(window.start.isEnabled())
        self.assertNotIn('read_price', window.actions)
        self.assertEqual(window.table.selected(), [])
        self.assertEqual(window.table.proxy.index(0, 7).data(), 'Chưa xác minh')

        self.assertIsInstance(window.tasks.inspector, CapCutLiveProvider)
        with patch.object(window.browser, 'navigate') as navigate:
            window.tasks.inspector = None
            window.start.click()
            self.assertIn('Chưa có nguồn tích hợp', window.hint.text())
            self.assertEqual(TaskStore(workspace).history(first.id), [])
            navigate.assert_not_called()

            class FixtureProvider:
                def inspect(self, account, token):
                    token.checkpoint()
                    return AccountInspection(account.email, 'PRO', 'CapCut Pro', 'FOUND', Platform.WEB, 'Local fixture',
                                             'VND', 'MONTHLY', 190000, 70000, 190000, 'ON',
                                             session_status='VALID', identity_level='EXACT',
                                             observed_identity=account.email, price_scope='MODAL_DISPLAY')

            window.tasks.inspector = FixtureProvider()
            window.search.setText(first.email)
            window.start.click()
            self.assertTrue(until(lambda: not window.tasks.busy and not window.read_job and
                                  window.table.proxy.index(0, 7).data() == 'Pro'))
            navigate.assert_not_called()
        self.assertEqual(set(workspace.latest_inspections()), {first.id, second.id})
        self.assertEqual(window.table.proxy.index(0, 4).data(), 'Có ưu đãi')
        self.assertEqual(window.table.proxy.index(0, 5).data(), '70.000 ₫')
        self.assertEqual(window.table.proxy.index(0, 15).data(), 'CapCut Pro')
        self.assertEqual(window.table.proxy.index(0, 16).data(), 'VND')
        self.assertEqual(window.table.proxy.index(0, 18).data(), 'Modal (chỉ đọc)')
        self.assertEqual(window.table.proxy.index(0, 19).data(), 'EXACT')
        self.assertIsNone(workspace.account(first.id).offer_checked_at)
        self.assertEqual(workspace.payment_history(first.id), [])

    def test_close_window_during_worker_drains_queued_actions(self):
        self.window.workspace.add_accounts([('one@example.org', ''), ('two@example.org', '')])
        self.window.session.fields['worker_limit'].setValue(1)
        self.window.kind.setCurrentIndex(self.window.kind.findData('CHECK_ACCOUNT'))
        self.window.refresh_data()
        self.assertTrue(until(lambda: self.window.start.isEnabled()))
        running = Event()

        def action(_service, _id, _kind, token):
            running.set()
            token.stopped.wait(3)
            token.checkpoint()
            return 'SUCCESS', 'OK'

        workspace = self.window.workspace
        identifiers = [record.id for record in workspace.accounts(False)]
        with patch.object(self.window.tasks, 'perform', side_effect=action):
            self.window.start.click()
            self.assertTrue(until(running.is_set))
            self.close()
        store = TaskStore(workspace)
        self.assertTrue(all(store.history(identifier)[0].status == 'CANCELLED' for identifier in identifiers))

    def test_model_sort_select_visible_and_hide_columns(self):
        self.window.workspace.add_accounts([('a@example.org', '', 'Team'), ('b@example.org', '', 'Other'),
                                            ('c@example.org', '', 'Team')])
        self.window.refresh_data()
        self.assertTrue(until(lambda: self.window.table.proxy.rowCount() == 3))
        self.window.table.sortByColumn(2, Qt.SortOrder.DescendingOrder)
        self.assertEqual([item.account.email[0] for item in self.window.table.visible()], ['c', 'b', 'a'])
        self.window.search.setText('Team')
        self.window.check_all.click()
        self.assertEqual([item.account.email[0] for item in self.window.table.selected()], ['c', 'a'])
        self.window.table.setColumnHidden(5, True)
        self.assertTrue(self.window.table.horizontalHeader().isSectionHidden(5))

    def test_first_launch_defaults_to_simulation_and_shows_empty_actions(self):
        fresh = self.root / 'fresh'
        databases = open_scopes(fresh)
        for database in databases:
            self.addCleanup(database.engine.dispose)
        stores = {mode: Workspace(db, mode) for mode, db in zip((False, True), databases)}
        fresh_window = MainWindow(stores, fresh)
        fresh_window.show()
        try:
            self.assertTrue(until(lambda: fresh_window.read_job is None))
            self.assertFalse(fresh_window.demo)
            self.assertFalse(fresh_window.scope.isVisible())
            self.assertFalse(fresh_window.empty_demo.isVisible())
            self.assertEqual(fresh_window.empty_heading.text(), 'Chưa có tài khoản nào.')
            self.assertTrue(all(w.isVisible() for w in (fresh_window.empty_import, fresh_window.empty_add,
                                                       fresh_window.empty_help)))
            self.assertFalse(fresh_window.start.isEnabled())
            self.assertIn('chưa có tài khoản', fresh_window.start.toolTip())
            fresh_window.kind.setCurrentIndex(fresh_window.kind.findData('CHECK_ACCOUNT'))
            self.assertFalse(fresh_window.start.isEnabled())
            self.assertIn('chưa có tài khoản', fresh_window.start.toolTip())
        finally:
            fresh_window.close()
            self.qt.processEvents()

    def test_guided_workflow_renewal_filter_and_busy_scope_lock(self):
        self.window.load_demo()
        self.assertTrue(until(lambda: self.window.table.proxy.rowCount() == 9))
        renewal = self.window.renewal_filter
        renewal.setCurrentIndex(renewal.findData('due'))
        self.assertEqual(self.window.table.proxy.rowCount(), 1)
        self.window.table.selectRow(0)
        self.assertEqual(self.window.next.index, 4)
        self.assertEqual(self.window.next.action, 'subscription_step')
        self.assertTrue(self.window.risk_hint.isVisible())
        self.modal(self.window.workflow.continue_button.click,
                   lambda dialog: self.control(dialog, 3).setText('Màn hình mô phỏng đã tắt'))
        self.assertTrue(until(lambda: self.window.table.proxy.rowCount() == 0))
        self.window.reset_filters()
        in_work = Event()

        def wait_task(_service, _id, _kind, token):
            in_work.set()
            token.stopped.wait(4)
            return 'SUCCESS', 'local'

        with patch.object(self.window.tasks, 'perform', side_effect=wait_task):
            self.window.kind.setCurrentIndex(self.window.kind.findData('CHECK_ACCOUNT'))
            self.window.start.click()
            self.assertTrue(until(in_work.is_set))
            self.window.scope.setCurrentIndex(self.window.scope.findData(False))
            self.assertTrue(self.window.demo)
            self.assertFalse(self.window.scope.isEnabled())
            self.window.tasks.stop()
            self.assertTrue(until(lambda: not self.window.tasks.busy))

    def test_user_report_cross_checks_email_and_detects_sign_out(self):
        service = self.window.workspace
        service.add_accounts([('right@example.org', '')])
        record = service.accounts(False)[0]
        self.window.refresh_data()
        self.assertTrue(until(lambda: self.window.table.proxy.rowCount() == 1))
        self.window.table.selectRow(0)
        self.window.browser._state(record.id, 'OPEN')
        self.modal(lambda: self.window.confirm_identity(record),
                   lambda dialog: self.control(dialog, 1).setText('wrong@example.org'))
        self.assertEqual(self.window.browser.identity_state(record.id), 'WRONG_ACCOUNT')
        self.assertEqual(self.window.next.action, 'batch_offer')
        self.assertNotIn('wrong@example.org', str([e.message for e in service.activities()]))
        self.modal(lambda: self.window.confirm_identity(record),
                   lambda dialog: self.control(dialog, 0).setCurrentIndex(1))
        self.assertEqual(self.window.browser.identity_state(record.id), 'SIGNED_OUT')
        self.assertTrue(until(lambda: self.window.table.proxy.index(0, SESSION_COLUMN).data() == 'Chưa đăng nhập'))
        self.assertFalse(self.window.actions['checkout'].isEnabled())
        self.window.browser._state(record.id, 'CLOSED')
        self.assertTrue(until(lambda: self.window.table.proxy.index(0, SESSION_COLUMN).data() == 'Đã đóng'))

    def test_subscription_routes_leave_verified_state_unchanged(self):
        workspace = self.window.workspace
        for platform in Platform:
            mailbox = f'{platform.name.lower()}@example.org'
            workspace.add_accounts([(mailbox, '')])
            record = next(account for account in workspace.accounts(False) if account.email == mailbox)
            workspace.apply_offer(record.id, Offer(OfferState.ALREADY_PRO, 'Pro', platform, source='Store fixture'))
            with patch.object(self.window, 'navigate_browser') as navigate:
                open_subscription(self.window, workspace.account(record.id))
                self.assertEqual(navigate.call_args.args[1], SUBSCRIPTIONS[platform])
            self.assertEqual(workspace.account(record.id).renewal_status, 'UNVERIFIED')
            self.assertEqual(workspace.renewal_history(record.id), [])

    def test_emergency_button_restores_reads_only_on_user_click_with_budget_still_locked(self):
        service = self.workspaces[False]
        service.add_accounts([('emergency@example.test', '')])
        service.emergency(True)
        self.window.refresh_data()
        self.assertTrue(until(lambda: self.window.read_job is None))
        self.assertFalse(self.window.start.isEnabled())
        self.assertIn('Dừng khẩn cấp', self.window.start.toolTip())
        self.assertEqual(self.window.emergency_button.text(), 'Gỡ dừng khẩn cấp')
        self.assertTrue(service.settings().emergency)
        self.window.emergency_button.click()
        self.assertTrue(until(lambda: self.window.read_job is None))
        self.assertFalse(service.settings().emergency)
        self.assertEqual(service.settings().daily_budget, 0)
        self.assertTrue(self.window.start.isEnabled())
        self.assertEqual(self.window.emergency_button.text(), 'Dừng khẩn cấp')

    def test_emergency_when_checkout_is_open_preserves_reserved_amount(self):
        workspace = self.window.workspace
        workspace.add_accounts([('hold@example.org', '')])
        account, quote = prepare_live_payment(workspace, workspace.accounts(False)[0].id)
        workspace.save_settings(100000, 100000, 100000, 2, 1, 7, 'Light')
        begin_live_payment(workspace, account, quote)
        self.window.checkout_windows.add(account.id)
        with patch.object(self.window.browser, 'close') as close:
            self.window.enable_emergency()
            close.assert_called_once_with(account.id)
        self.assertEqual(workspace.payment_history(account.id)[0].status, 'UNKNOWN')
        self.assertEqual(workspace.dashboard(False)['held'], 22000)
