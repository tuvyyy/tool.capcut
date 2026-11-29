from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFormLayout, QHeaderView, QLineEdit,
                               QMessageBox, QTableView, QVBoxLayout)

from app.core.security import normalize_email, safe_text
from app.core.state_machine import State, WorkflowError
from app.services.account_files import PRIVATE_HEADERS, load_source, preview_source, write_accounts
from app.ui.account_table import FAILURES
from app.ui.common import Form, RowsModel, button, choices, field, label, row, status


class ImportDialog(QDialog):
    def __init__(self, window, source, service):
        super().__init__(window)
        self.window = window
        self.service = service
        self.source = source
        self.records = []
        self.setWindowTitle('Xem trước tệp nhập')
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(680, 440)
        layout = QVBoxLayout(self)
        layout.addWidget(label('Ánh xạ cột và kiểm tra dữ liệu', 'sectionTitle'))
        header, self.guesses = source.mappings()
        self.header = QCheckBox('Dòng đầu là tiêu đề')
        self.header.setChecked(header)
        layout.addWidget(self.header)
        self.form = QFormLayout()
        self.selectors = [choices([]) for _ in range(3)]
        for name, widget in zip(('Email *', 'Ghi chú', 'Nhãn'), self.selectors):
            self.form.addRow(name, widget)
        layout.addLayout(self.form)
        self.header.toggled.connect(self.fill_columns)
        self.summary = label('', 'muted', True)
        layout.addWidget(self.summary)
        self.model = RowsModel(('Dòng', 'Email đã kiểm tra', 'Kết quả', 'Lý do'), self)
        table = QTableView()
        table.setModel(self.model)
        table.setAlternatingRowColors(True)
        table.verticalHeader().hide()
        table.horizontalHeader().setStretchLastSection(True)
        for index, width in enumerate((60, 195, 82)):
            table.setColumnWidth(index, width)
        layout.addWidget(table, 1)
        actions = row()
        actions.addStretch()
        self.preview_button = button('Xem trước', self.preview)
        self.commit_button = button('Nhập dòng hợp lệ', self.commit, True)
        actions.addWidget(button('Đóng', self.reject))
        actions.addWidget(self.preview_button)
        actions.addWidget(self.commit_button)
        layout.addLayout(actions)
        for widget in self.selectors:
            widget.currentIndexChanged.connect(self.invalidate)
        self.fill_columns()

    def fill_columns(self):
        for widget, default in zip(self.selectors, self.guesses):
            widget.blockSignals(True)
            widget.clear()
            widget.addItem('Bỏ qua', None)
            for index in range(self.source.width):
                name = self.source.headers[index] if self.header.isChecked() and index < len(self.source.headers) else ''
                private = any(fragment in name.casefold() for fragment in PRIVATE_HEADERS)
                if not private:
                    widget.addItem(f'Cột {index + 1}' + (f' · {name[:42]}' if name else ''), index)
            chosen = widget.findData(default)
            widget.setCurrentIndex(max(chosen, 0))
            widget.blockSignals(False)
        self.invalidate()

    def invalidate(self, *_):
        self.records = []
        self.commit_button.setEnabled(False)
        self.summary.setText('Xem trước để kiểm tra email trùng, trường thiếu và lỗi từng dòng.')

    def preview(self):
        mapping = tuple(widget.currentData() for widget in self.selectors)
        header = self.header.isChecked()
        self.preview_button.setEnabled(False)
        self.header.setEnabled(False)
        for widget in self.selectors:
            widget.setEnabled(False)
        self.summary.setText('Đang kiểm tra tệp…')

        def enabled():
            self.preview_button.setEnabled(True)
            self.header.setEnabled(True)
            for widget in self.selectors:
                widget.setEnabled(True)

        def show(data):
            if not self.isVisible():
                return
            enabled()
            self.records, lines = data
            self.model.replace(lines)
            valid = len(self.records)
            skipped = sum(line[2] == 'Trùng' for line in lines)
            self.summary.setText(f'{valid} hợp lệ · {skipped} trùng · {len(lines) - valid - skipped} lỗi')
            self.commit_button.setEnabled(bool(self.records))

        def failed(message):
            if self.isVisible():
                enabled()
                self.summary.setText(message)
                self.commit_button.setEnabled(False)

        self.window.background(lambda: preview_source(self.source, mapping, header, self.service.account_emails(),
                                                      self.service.demo), show, failed)

    def commit(self):
        if self.records:
            records = self.records
            self.accept()
            self.window.background(lambda: self.service.add_accounts(records, self.service.demo),
                                   lambda counts: self.window.saved(f'Đã nhập {counts[0]} · Trùng {counts[1]} · Lỗi {counts[2]}.'))


def import_file(window):
    path, _ = QFileDialog.getOpenFileName(window, 'Nhập tài khoản', '', 'Danh sách (*.txt *.csv *.xlsx)')
    if not path:
        return
    service = window.workspace

    def opened(source):
        window.import_dialog = ImportDialog(window, source, service)
        window.import_dialog.open()
        window.import_dialog.preview()

    window.background(lambda: load_source(path), opened)


AUTH_METHOD_OPTIONS = [
    ('EMAIL_PASSWORD', 'Email + Mật khẩu (tự đăng nhập nền qua Credential Manager)'),
    ('OWNER_INTERACTIVE', 'Đăng nhập qua trình duyệt (Google / TikTok / MFA / QR)'),
    ('AUTO', 'Tự động (dùng phiên sẵn có hoặc thêm mật khẩu sau)'),
]


def add_account(window):
    description = ('Simulation dùng địa chỉ @demo.example.' if window.demo else
                   'Nhập Email và Mật khẩu CapCut để tự động đăng nhập nền.\n'
                   'Mật khẩu chỉ lưu trong Windows Credential Manager — không lưu vào SQLite, CSV hay nhật ký.')
    dialog = Form(window, 'Thêm tài khoản', description)
    email, notes, tags = field(placeholder='email@example.com'), field(), field()
    dialog.fields.addRow('Email *', email)

    auth_method = None
    password_input = None
    run_now = None
    vault = getattr(getattr(window, 'tasks', None), 'inspector', None)
    vault = getattr(vault, 'vault', None)
    created_state = {'id': None, 'stored_vault': False, 'method': 'EMAIL_PASSWORD'}

    if not window.demo:
        vault_ready = bool(vault and vault.available())
        default_method = 'EMAIL_PASSWORD' if vault_ready else 'OWNER_INTERACTIVE'
        auth_method = choices(AUTH_METHOD_OPTIONS, default_method)
        password_input = field(placeholder='Nhập mật khẩu CapCut (lưu vào Windows Credential Manager)')
        password_input.setEchoMode(QLineEdit.EchoMode.Password)
        vault_status = label(
            'Windows Credential Manager: Sẵn sàng (ẩn mật khẩu, không lưu SQLite)'
            if vault_ready else 'Windows Credential Manager: Không khả dụng trên hệ thống này',
            'muted', True,
        )
        run_now = QCheckBox('Tự động đăng nhập và kiểm tra ngay sau khi thêm')
        run_now.setChecked(not window.tasks.busy)
        user_toggled = {'manual': False}
        run_now.clicked.connect(lambda *_: user_toggled.__setitem__('manual', True))

        def sync_auth_fields(*_):
            chosen = auth_method.currentData()
            has_secret = bool(password_input.text())
            can_pwd = vault_ready and chosen in {'EMAIL_PASSWORD', 'AUTO'}
            password_input.setEnabled(can_pwd)
            if chosen == 'EMAIL_PASSWORD':
                password_input.setPlaceholderText('Bắt buộc · lưu an toàn vào Windows Credential Manager')
            elif chosen == 'AUTO':
                password_input.setPlaceholderText('Tùy chọn · nhập nếu muốn tự đăng nhập nền')
            else:
                password_input.setPlaceholderText('Không cần mật khẩu khi đăng nhập qua trình duyệt')
            if not can_pwd:
                password_input.clear()
            can_start = not window.tasks.busy and (
                chosen in {'EMAIL_PASSWORD', 'OWNER_INTERACTIVE'} or (can_pwd and has_secret)
            )
            run_now.setEnabled(can_start)
            if not can_start:
                run_now.setChecked(False)
                run_now.setToolTip('Nhập mật khẩu hoặc chọn Đăng nhập qua trình duyệt để chạy ngay.')
            else:
                if not user_toggled['manual']:
                    run_now.setChecked(True)
                run_now.setToolTip('Tự động xác thực rồi chuyển sang Background Checker mà không cần bấm Bắt đầu lần nữa.')

        auth_method.currentIndexChanged.connect(sync_auth_fields)
        password_input.textChanged.connect(sync_auth_fields)
        dialog.fields.addRow('Mật khẩu CapCut', password_input)
        dialog.fields.addRow('Phương thức', auth_method)
        dialog.fields.addRow('Kho bảo mật', vault_status)
        sync_auth_fields()

    dialog.fields.addRow('Nhãn', tags)
    dialog.fields.addRow('Ghi chú', notes)
    if run_now is not None:
        dialog.fields.addRow('', run_now)

    def save():
        address = normalize_email(email.text())
        if window.demo != address.endswith('@demo.example'):
            raise WorkflowError('Email không thuộc chế độ đang mở.')
        chosen = auth_method.currentData() if auth_method is not None else 'AUTO'
        secret = password_input.text() if (password_input is not None and password_input.isEnabled()) else ''
        if not window.demo:
            if chosen == 'EMAIL_PASSWORD' and not secret:
                raise WorkflowError('Nhập mật khẩu để lưu vào Windows Credential Manager cho chế độ Email + Mật khẩu.')
            if secret and (vault is None or not vault.available()):
                raise WorkflowError('Windows Credential Manager không khả dụng.')
        _, duplicate, _ = window.workspace.add_accounts([
            (address, safe_text(notes.text()), safe_text(tags.text(), 160), chosen)], window.demo)
        if duplicate:
            raise WorkflowError('Email đã tồn tại. Nếu đã lưu trữ, có thể khôi phục trong bảng.')
        if not window.demo:
            account = window.workspace.account_by_email(address)
            if account is not None:
                created_state['id'] = account.id
                created_state['method'] = chosen
                if secret:
                    vault.store_password(account.profile_key, account.email, secret)
                    created_state['stored_vault'] = True
        secret = ''

    if dialog.show_for(save, 'Thêm'):
        if window.demo:
            window.saved('Đã thêm tài khoản.')
            return
        if created_state['stored_vault']:
            msg = 'Đã thêm tài khoản và lưu mật khẩu an toàn trong Windows Credential Manager.'
        elif created_state['method'] == 'OWNER_INTERACTIVE':
            msg = 'Đã thêm tài khoản (chế độ đăng nhập trực tiếp qua trình duyệt).'
        else:
            msg = 'Đã thêm tài khoản (chưa có mật khẩu trong Windows Credential Manager).'
        window.saved(msg)
        if run_now is not None and run_now.isChecked() and created_state['id'] is not None:
            timeout = window.session.values()['timeout_seconds']
            if window.tasks.start(window.workspace, [created_state['id']], 'CHECK_OFFER', 1, timeout):
                window.notice('Đang xác thực và tự chuyển sang Background Checker…')


def edit_accounts(window, records):
    single = records[0] if len(records) == 1 else None
    dialog = Form(window, 'Sửa tài khoản', single.email if single else f'Chỉnh sửa {len(records)} tài khoản.')
    values = [(value, status(value)) for value in ('ACTIVE', 'INACTIVE', 'REVIEW')]
    if single is None:
        values.insert(0, (None, 'Giữ trạng thái hiện tại'))
    account_status = choices(values, single.status if single else None)
    tags, note = field(single.tags if single else ''), field(single.notes if single else '')
    update_tags, update_note = QCheckBox('Thay nhãn đã có'), QCheckBox('Thay ghi chú đã có')
    dialog.fields.addRow('Trạng thái', account_status)
    for name, widget, option in [('Nhãn', tags, update_tags), ('Ghi chú', note, update_note)]:
        if single is None:
            widget.setEnabled(False)
            option.toggled.connect(widget.setEnabled)
            dialog.fields.addRow(option)
        dialog.fields.addRow(name, widget)

    def save():
        window.workspace.update_accounts([record.id for record in records], account_status.currentData(),
                                         note.text() if note.isEnabled() else None,
                                         tags.text() if tags.isEnabled() else None)
    if dialog.show_for(save):
        window.saved('Đã cập nhật tài khoản.')


def delete_accounts(window, records):
    archived = not all(record.archived for record in records)
    service = window.workspace
    if archived:
        answer = QMessageBox.question(window, 'Lưu trữ tài khoản',
                                      f'Bỏ {len(records)} mục khỏi danh sách đang làm việc? Có thể khôi phục từ bộ lọc Đã lưu trữ.',
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
    window.background(lambda: service.archive_accounts([record.id for record in records], archived),
                      lambda _: window.saved('Đã lưu trữ lựa chọn.' if archived else 'Đã khôi phục lựa chọn.'))


def export_accounts(window, kind):
    if kind == 'selected':
        items = window.table.selected()
    elif kind == 'success':
        items = [item for item in window.table.account_model.rows if item.account.state == State.COMPLETED and
                 item.payment and item.payment.status == 'PAID' and item.account.cancel_verified_at]
    elif kind == 'failed':
        items = [item for item in window.table.account_model.rows if item.account.state in FAILURES or
                 (item.task and item.task[0] == 'FAILED')]
    else:
        items = window.table.visible()
    if not items:
        window.notice('Danh sách xuất đang trống.', True)
        return
    path, chosen = QFileDialog.getSaveFileName(window, 'Xuất tài khoản', 'accre-tai-khoan',
                                               'Excel (*.xlsx);;CSV (*.csv);;Văn bản (*.txt)')
    if not path:
        return
    if not Path(path).suffix:
        path += chosen[chosen.index('*.') + 1:-1]
    records = [item.account for item in items]
    inspections = {item.account.id: item.inspection for item in items if item.inspection is not None}
    tasks = {item.account.id: item.task for item in items if item.task is not None}
    window.background(lambda: write_accounts(path, records, inspections, tasks),
                      lambda _: window.saved(f'Đã xuất {len(records)} tài khoản.'))
