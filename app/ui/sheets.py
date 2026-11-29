"""Google Sheets 2-way sync configuration and action dialog."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QFormLayout, QFrame, QLineEdit, QVBoxLayout

from app.core.state_machine import WorkflowError
from app.services.google_sheets import (
    APPS_SCRIPT_TEMPLATE,
    has_sheet_token,
    load_sheet_token,
    pull_from_sheet,
    push_to_sheet,
    save_sheet_token,
    sync_with_sheet,
    validate_apps_script_url,
    validate_sheet_token,
)
from app.ui.common import button, field, label, row


class GoogleSheetDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle('Liên kết Google Sheets (Đồng bộ 2 chiều)')
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(640, 460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        layout.addWidget(label('Đồng bộ 2 chiều với Google Sheets', 'sectionTitle'))
        layout.addWidget(label(
            'Kéo email mới & cập nhật Nhãn/Ghi chú từ Google Sheet vào AccRe; đẩy kết quả thực tế (Free/Pro, Ưu đãi, Giá mua, '
            'Nguồn giá, Danh tính, Trạng thái dữ liệu, Thanh toán, Tự gia hạn, UID) lên Sheet mà không ghi đè Nhãn/Ghi chú vừa sửa trên Sheet. '
            'Tuyệt đối không đồng bộ mật khẩu.',
            'muted', True,
        ))

        card = QFrame()
        card.setObjectName('drawerCard')
        form = QFormLayout(card)
        form.setContentsMargins(12, 12, 12, 12)
        form.setSpacing(8)

        saved_url = str(window.preferences.value('google_sheet_url', '', str) or '')
        auto_push = bool(window.preferences.value('google_sheet_auto_push', True, bool))
        token_stored = has_sheet_token()

        self.url_input = field(saved_url, placeholder='https://script.google.com/macros/s/.../exec')
        self.token_input = field(placeholder='Bắt buộc (>= 8 ký tự) · khớp SHARED_TOKEN trong Apps Script (để trống nếu giữ nguyên)')
        self.token_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_status = label(
            'Đã lưu mã bảo mật trong Windows Credential Manager (ẩn giá trị)' if token_stored
            else 'Chưa đặt mã bảo mật (bắt buộc trước khi đồng bộ)',
            'muted', True,
        )
        self.clear_token = QCheckBox('Xóa mã bảo mật đã lưu')
        self.clear_token.setEnabled(token_stored)
        self.auto_push = QCheckBox('Tự động đẩy kết quả lên Google Sheet sau mỗi lượt kiểm tra / đối soát xong')
        self.auto_push.setChecked(auto_push)

        form.addRow('Apps Script URL *', self.url_input)
        form.addRow('Mã bảo mật *', self.token_input)
        form.addRow('Trạng thái mã', self.token_status)
        if token_stored:
            form.addRow('', self.clear_token)
        form.addRow('', self.auto_push)
        layout.addWidget(card)

        guide = QFrame()
        guide.setObjectName('drawerCard')
        gbox = QVBoxLayout(guide)
        gbox.setContentsMargins(12, 10, 12, 10)
        gbox.setSpacing(6)
        ghead = row(8)
        ghead.addWidget(label('Thiết lập nhanh trong 3 bước (tự động nâng cấp tiêu đề cũ, không lệch cột)', 'cardTitle'))
        ghead.addStretch()
        ghead.addWidget(button('Sao chép mã Apps Script', self.copy_script))
        gbox.addLayout(ghead)
        gbox.addWidget(label(
            '1. Mở Google Sheet -> Tiện ích mở rộng -> Apps Script.\n'
            '2. Dán mã vừa sao chép và ĐỔI SHARED_TOKEN thành chuỗi bí mật >= 8 ký tự -> bấm Lưu.\n'
            '3. Bấm Triển khai -> Triển khai mới -> Ứng dụng web -> Quyền truy cập: "Bất kỳ ai" -> dán URL /exec và đúng SHARED_TOKEN vào trên.',
            'muted', True,
        ))
        layout.addWidget(guide)

        self.feedback = label('', 'muted', True)
        layout.addWidget(self.feedback)
        layout.addStretch()

        actions = row(8)
        self.save_btn = button('Lưu cấu hình', self.save_only)
        self.pull_btn = button('Kéo email về', lambda: self.run_sync('pull'))
        self.push_btn = button('Đẩy kết quả lên', lambda: self.run_sync('push'))
        self.sync_btn = button('Đồng bộ 2 chiều', lambda: self.run_sync('both'), True)
        actions.addWidget(self.save_btn)
        actions.addStretch()
        actions.addWidget(self.pull_btn)
        actions.addWidget(self.push_btn)
        actions.addWidget(self.sync_btn)
        actions.addWidget(button('Đóng', self.reject))
        layout.addLayout(actions)

    def copy_script(self):
        QApplication.clipboard().setText(APPS_SCRIPT_TEMPLATE)
        self.feedback.setText('Đã sao chép mã Google Apps Script vào clipboard. Nhớ đổi SHARED_TOKEN (>= 8 ký tự) trước khi triển khai.')

    def _persist_settings(self, require_ready=True):
        raw_url = self.url_input.text().strip()
        clean_url = validate_apps_script_url(raw_url) if (require_ready or raw_url) else ''
        if self.clear_token.isChecked():
            save_sheet_token('')
        elif self.token_input.text():
            save_sheet_token(self.token_input.text())
        token = load_sheet_token()
        if require_ready:
            token = validate_sheet_token(token)
        self.window.preferences.setValue('google_sheet_url', clean_url)
        self.window.preferences.setValue('google_sheet_auto_push', self.auto_push.isChecked())
        self.window.preferences.sync()
        return clean_url, token

    def save_only(self):
        try:
            self._persist_settings(require_ready=False)
        except WorkflowError as error:
            self.feedback.setText(str(error))
            return
        self.feedback.setText('Đã lưu cấu hình Google Sheets.')
        self.window.notice('Đã lưu cấu hình Google Sheets.')

    def _set_busy(self, busy):
        for widget in (self.save_btn, self.pull_btn, self.push_btn, self.sync_btn, self.url_input, self.token_input):
            widget.setEnabled(not busy)

    def run_sync(self, mode):
        try:
            url, token = self._persist_settings(require_ready=True)
        except WorkflowError as error:
            self.feedback.setText(str(error))
            return
        self._set_busy(True)
        self.feedback.setText('Đang kết nối Google Sheets…')
        workspace = self.window.workspaces[False]

        def work():
            if mode == 'pull':
                return 'pull', pull_from_sheet(url, workspace, token=token)
            if mode == 'push':
                return 'push', push_to_sheet(url, workspace, token=token)
            return 'both', sync_with_sheet(url, workspace, token=token)

        def done(payload):
            if self.isVisible():
                self._set_busy(False)
            kind, res = payload
            if kind == 'pull':
                c_note = f" · {len(res['conflicts'])} xung đột (giữ bản Sheet)" if res['conflicts'] else ''
                msg = (f"Đã kéo từ Sheet: thêm {res['added']} email mới · cập nhật {res['updated_metadata']} Nhãn/Ghi chú"
                       f"{c_note} · bỏ qua {res['invalid']}.")
            elif kind == 'push':
                c_note = f" · giữ nguyên {len(res['conflicts'])} ô Nhãn/Ghi chú trên Sheet" if res['conflicts'] else ''
                msg = f"Đã đẩy {res['pushed']} tài khoản lên Google Sheet (cập nhật {res['updated']} · thêm mới {res['created']}{c_note})."
            else:
                p1, p2 = res['pulled'], res['pushed']
                c_count = len(res['conflicts'])
                c_note = f' · {c_count} xung đột đã giữ bản Sheet' if c_count else ''
                msg = (f"Đồng bộ 2 chiều xong: kéo về +{p1['added']} email · cập nhật {p1['updated_metadata']} Nhãn/Ghi chú · "
                       f"đẩy lên {p2['pushed']} tài khoản (cập nhật {p2['updated']}, thêm {p2['created']}{c_note}).")
            if self.isVisible():
                self.feedback.setText(msg)
            self.window.saved(msg)

        def failed(message):
            if self.isVisible():
                self._set_busy(False)
                self.feedback.setText(message)
            self.window.notice(message, True)

        self.window.background(work, done, failed)


def open_google_sheets(window):
    dialog = GoogleSheetDialog(window)
    window.sheets_dialog = dialog
    dialog.open()
