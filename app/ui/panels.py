from collections import OrderedDict

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFormLayout, QFrame, QHBoxLayout, QScrollArea, QTableView, QVBoxLayout, QWidget

from app.core.quote import PERIODS
from app.core.state_machine import OfferState, State
from app.services.tasks import TaskStore
from app.ui.common import (RowsModel, button, cancellation_label, choices, date_text, label, money, numeric, quote_money,
                           row, status, task_status, time_text)
from app.ui.offers import edit_offer
from app.ui.payments import prepare_stripe_test
from app.ui.subscriptions import read_live_subscription, review_renewal, subscription_actions


STATISTICS = OrderedDict([
    ('total', 'Tài khoản'), ('offers', 'Có ưu đãi'), ('free', 'Miễn phí'), ('pro', 'Pro'), ('paid', 'Đã thanh toán'),
    ('cancelled', 'Tắt gia hạn'), ('renewal', 'Cần xác minh'), ('spent', 'Tổng chi phí'),
])


class Statistics(QFrame):
    def __init__(self, window):
        super().__init__()
        self.setObjectName('strip')
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 7, 12, 7)
        layout.setSpacing(10)
        self.metrics = {}
        for key, title in STATISTICS.items():
            cell = QVBoxLayout()
            cell.setSpacing(0)
            caption = label(title, 'muted')
            value = label('0', 'statValue')
            if key in {'paid', 'cancelled'}:
                value.setProperty('tone', 'success')
            if key == 'renewal':
                value.setProperty('tone', 'attention')
            cell.addWidget(caption)
            cell.addWidget(value)
            if key == 'renewal':
                caption.setToolTip('Tài khoản còn cần xác minh đã tắt tự động gia hạn.')
            layout.addLayout(cell, 1)
            self.metrics[key] = value
        layout.addWidget(button('Ngân sách', window.show_funds, tip='Xem chi phí, tiền đang giữ và rủi ro gia hạn.'))

    def show_metrics(self, summary):
        for key, widget in self.metrics.items():
            widget.setText(money(summary[key]) if key == 'spent' else str(summary[key]))


SESSION_FIELDS = (
    ('worker_limit', 'Số luồng kiểm tra', 1, 12, 'Số tác vụ kiểm tra có thể chạy đồng thời.'),
    ('task_limit', 'Giới hạn tác vụ', 1, 10000, 'Số mục tối đa mỗi lần chạy. Ưu tiên lựa chọn trong bảng.'),
    ('session_budget', 'Ngân sách phiên', 0, 1000000000, 'VND. Phiên bắt đầu lại khi mở ứng dụng.'),
    ('daily_budget', 'Ngân sách ngày', 0, 1000000000, 'VND. Ngày tính theo giờ Việt Nam.'),
    ('account_limit', 'Giá tối đa', 0, 1000000000, 'VND cho mỗi tài khoản.'),
    ('timeout_seconds', 'Giới hạn thời gian (giây)', 1, 180, 'Áp dụng cho tác vụ kiểm tra và mở cửa sổ.'),
)


class SessionStrip(QFrame):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.setObjectName('strip')
        outer = QVBoxLayout(self)
        outer.setSpacing(7)
        outer.setContentsMargins(8, 5, 8, 5)
        self.fields = {}
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        for key, caption, low, high, tip in SESSION_FIELDS:
            widget = numeric(low, high, low)
            widget.setAccessibleName(caption)
            widget.setToolTip(tip)
            self.fields[key] = widget
            form.addRow(caption, widget)
        # Preserve the V2 preference. Official pages always use a regular visible browser.
        self.browser_mode = choices([('Visible', 'Hiện cửa sổ'), ('Background', 'Chạy nền')], 'Visible')
        self.browser_mode.hide()
        self.browser_mode.setParent(self)
        outer.addLayout(form)
        outer.addWidget(button('Lưu giới hạn và cấu hình', lambda: window.run(self.commit, 'Đã lưu cấu hình phiên.'), True))
        self.load()

    def load(self):
        settings = self.window.workspace.settings()
        for key, widget in self.fields.items():
            widget.setValue(getattr(settings, key))
        self.browser_mode.setCurrentIndex(self.browser_mode.findData(settings.browser_mode))

    def values(self):
        return {key: widget.value() for key, widget in self.fields.items()} | {'browser_mode': self.browser_mode.currentData()}

    def commit(self):
        settings = self.window.workspace.settings()
        values = self.values()
        if any(getattr(settings, key) != value for key, value in values.items()):
            self.window.workspace.save_session(values['daily_budget'], values['session_budget'], values['account_limit'],
                                               values['worker_limit'], values['task_limit'], values['timeout_seconds'],
                                               values['browser_mode'])
        return values


class Drawer(QScrollArea):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setMinimumWidth(310)
        self.setMaximumWidth(480)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.kind = ''
        self.identifier = None
        self.hide()

    def dismiss(self):
        self.kind, self.identifier = '', None
        self.hide()

    def create(self, title, kind, identifier=None):
        old = self.takeWidget()
        if old:
            if old.isAncestorOf(self.window.session):
                self.window.session.setParent(self.window.centralWidget())
                self.window.session.hide()
            old.deleteLater()
        self.kind, self.identifier = kind, identifier
        pane = QWidget()
        pane.setObjectName('drawer')
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(7)
        top = row()
        top.addWidget(label(title, 'sectionTitle'), 1)
        top.addWidget(button('Đóng', self.dismiss))
        layout.addLayout(top)
        self.setWidget(pane)
        self.show()
        return layout

    def details(self, item):
        window, account, payment = self.window, item.account, item.payment
        layout = self.create('Chi tiết tài khoản', 'detail', account.id)
        layout.addWidget(label(account.email, 'sectionTitle', True))
        layout.addWidget(label(f'#{account.id} · {status(account.state)} · {account.platform}', 'muted', True))
        if not account.demo and account.checkout_access_status == 'RESTRICTED':
            layout.addWidget(label('Checkout bị CapCut hạn chế · phiên đăng nhập được kiểm tra riêng.',
                                   'warning', True))
        if item.inspection:
            read = item.inspection
            if item.is_stale:
                layout.addWidget(label(
                    f'Dữ liệu cũ · {time_text(read.checked_at, True)} · '
                    f'{getattr(read, "latest_attempt_detail", "")}', 'warning', True))
            layout.addWidget(label(
                f'Subscription {read.subscription_state} · {read.subscription_read_status}'
                f' · Checkout {read.checkout_read_status}', 'muted', True))
            if read.checkout_reason:
                layout.addWidget(label(read.checkout_reason, 'warning', True))
            observed_price = read.purchase_price if read.purchase_price is not None else read.offer_price
            read_prices = ' / '.join(quote_money(price, read.currency) for price in
                                     (read.original_price, observed_price, read.renewal_price))
            layout.addWidget(label(f'{read.plan} · {read.platform} · {time_text(read.checked_at, True)}', 'sectionTitle', True))
            layout.addWidget(label(
                f'Phiên: {status(read.session_status)} · Xác minh danh tính: {status(read.identity_level)}',
                'muted', True))
            layout.addWidget(label(
                f'Dữ liệu {read.completeness} · Bắt đầu {date_text(read.started_on)}'
                f' · Gia hạn tiếp theo {date_text(read.renewal_on)}'
                f' · Nền tảng mua {read.purchase_platform} · Trạng thái hủy {read.cancellation_status}',
                'muted', True))
            if read.observed_identity or read.observed_name or read.account_uid:
                identity_bits = [bit for bit in (
                    read.observed_identity,
                    read.observed_name,
                    f'UID {read.account_uid}' if read.account_uid else '',
                ) if bit]
                layout.addWidget(label(f'Quan sát từ hồ sơ · {" · ".join(identity_bits)}', 'muted', True))
            if read.identity_level == 'MASKED_EMAIL':
                layout.addWidget(label('Email hiển thị bị che (MASKED_EMAIL) — chỉ dùng để đọc, không dùng làm căn cứ thanh toán.',
                                       'warning', True))
            layout.addWidget(label(f'Giá quan sát (gốc / hiển thị / gia hạn) · {read_prices}', 'muted', True))
            layout.addWidget(label(
                f'Tiền tệ: {read.currency or "UNKNOWN"} · Chu kỳ: {PERIODS.get(read.period, "UNKNOWN") if read.period else "UNKNOWN"}'
                f' · Phạm vi: {status(read.price_scope)}',
                'muted', True))
            layout.addWidget(label(
                f'Hết hạn đọc được: {date_text(read.expires_on) if read.expires_on else "UNKNOWN"}'
                f' · Gia hạn: {status(read.renewal_status)}',
                'muted', True))
            if read.terms:
                layout.addWidget(label(f'Điều kiện hiển thị · {read.terms}', 'muted', True))
            layout.addWidget(label(f'Nguồn đọc · {read.source}', 'muted', True))
        for caption, value in (
            ('Nhãn', account.tags), ('Ghi chú', account.notes),
            ('Báo giá đã lưu (gốc / ưu đãi / gia hạn)', ' / '.join(
                quote_money(price, account.offer_currency) for price in
                (account.original_price, account.offer_price, account.renewal_price))),
            ('Chu kỳ', PERIODS[account.offer_billing_period]),
            ('Điều kiện ưu đãi', account.offer_terms),
            ('Hạn ưu đãi', date_text(account.offer_expires_on)),
            ('Kích hoạt / hết hạn', f'{date_text(account.activated_on)} / {date_text(account.expires_on)}'),
            ('Tự gia hạn', f'{cancellation_label(account)} · Kiểm tra {time_text(account.renewal_checked_at)}'),
            ('Ngày gia hạn', date_text(account.renewal_on)),
            ('Bằng chứng hủy', account.cancel_evidence),
            ('Nguồn ưu đãi', f'{status(account.offer_origin)} · {time_text(account.offer_checked_at)} · {account.offer_source}'
             if account.offer_checked_at else ''),
            ('Phiên trình duyệt', status(window.browser.state(account.id)) if not account.demo else 'Mô phỏng'),
        ):
            if value:
                layout.addWidget(label(f'{caption}  ·  {value}', 'muted', True))
        controls = row()
        controls.addWidget(button('Sửa tài khoản', lambda: window.edit_records([account])))
        if account.demo:
            edit = button('Ghi ưu đãi mô phỏng', lambda: edit_offer(window, account))
            edit.setEnabled(not account.archived and account.state in {State.PENDING, State.PAYMENT_FAILED})
            controls.addWidget(edit)
        layout.addLayout(controls)
        if not account.demo and not account.archived:
            layout.addWidget(button('Đọc subscription', lambda: window.run(
                lambda: read_live_subscription(window, account))))
            actions = row()
            actions.addWidget(button('Mở CapCut', lambda: window.run(lambda: window.open_offer_browser(account))))
            actions.addWidget(button('Thử kết nối', lambda: window.run(lambda: window.probe_connection(account))))
            close = button('Đóng phiên', lambda: window.browser.close(account.id))
            close.setEnabled(account.id in window.browser.sessions() and window.browser.state(account.id) != 'CLOSING')
            close.setToolTip('Đóng cửa sổ AccRe đã mở. Cần có phiên đang hoạt động.')
            actions.addWidget(close)
            layout.addLayout(actions)
            layout.addWidget(label(status(window.browser.identity_state(account.id)), 'muted', True))
            identity = button('Ghi kết quả đăng nhập', lambda: window.confirm_identity(account))
            identity.setEnabled(window.browser.state(account.id) == 'OPEN')
            identity.setToolTip('Mở CapCut rồi đối chiếu email hiển thị trên trang chính thức.')
            layout.addWidget(identity)
        if subscription_actions(account, payment):
            layout.addWidget(button('Xác minh gói', lambda: window.verify_item(item)))
        if cancellation_label(account) != '—' and not account.archived:
            layout.addWidget(button('Ghi tình trạng / ngày gia hạn', lambda: review_renewal(window, account)))
        if payment and payment.status == 'QUEUED':
            if account.demo:
                layout.addWidget(button('Đọc checkout Stripe test', lambda: window.run(
                    lambda: prepare_stripe_test(window, item))))
            layout.addWidget(button('Bỏ mục checkout đang chờ', lambda: window.run(
                lambda: window.workspace.remove_queued(payment.id), 'Đã bỏ mục đang chờ.')))
        layout.addWidget(label('Lịch sử giao dịch', 'sectionTitle'))
        history = window.workspace.payment_history(account.id)
        if not history:
            layout.addWidget(label('Chưa có giao dịch.', 'muted'))
        for record in history[:20]:
            layout.addWidget(label(f'#{record.id} · {status(record.status)} · {money(record.amount)} · {time_text(record.created_at)}'
                                   f'\nThực trả {money(record.actual_amount)} · {record.evidence or "—"}', 'muted', True))
        payment_reviews = window.workspace.payment_reviews(account.id)
        if payment_reviews:
            layout.addWidget(label('Lịch sử đối soát', 'sectionTitle'))
            for review in payment_reviews:
                layout.addWidget(label(f'#{review.payment_id} · {status(review.outcome)} · {money(review.amount)}'
                                       f' · {time_text(review.checked_at)}\n{review.evidence}', 'muted', True))
        reviews = window.workspace.renewal_history(account.id)
        if reviews:
            layout.addWidget(label('Lịch sử xác minh gia hạn', 'sectionTitle'))
            for review in reviews[:5]:
                layout.addWidget(label(f'{status(review.status)} · {date_text(review.renewal_on)} · {time_text(review.checked_at)}'
                                       f'\n{review.evidence or "—"}', 'muted', True))
        layout.addWidget(label('Tác vụ gần đây', 'sectionTitle'))
        for task in TaskStore(window.workspace).history(account.id, 8):
            layout.addWidget(label(f'{task.id[:8]} · {status(task.kind)} · {task_status(task.status, task.kind)} · {task.worker_id or "—"}\n'
                                   f'{task.detail or "—"}', 'muted', True))
        layout.addStretch()

    def settings(self):
        window = self.window
        layout = self.create('Cài đặt nâng cao', 'settings')
        obj = window.workspace.settings()
        count = numeric(0, 1000, obj.transaction_limit)
        expiry = numeric(1, 90, obj.expiry_days)
        theme = choices([('Light', 'Sáng'), ('Dark', 'Tối')], obj.theme)
        form = QFormLayout()
        form.addRow('Giao dịch tối đa/ngày', count)
        form.addRow('Báo trước hết hạn (ngày)', expiry)
        form.addRow('Giao diện', theme)
        layout.addLayout(form)

        def save():
            window.workspace.save_advanced(count.value(), expiry.value(), theme.currentData())
            window.apply_scope_theme()
        layout.addWidget(button('Lưu cài đặt', lambda: window.run(save, 'Đã lưu cài đặt nâng cao.'), True))
        layout.addWidget(label('Cơ sở dữ liệu hiện tại', 'sectionTitle'))
        layout.addWidget(label(window.workspace.db.path.name, 'muted'))
        layout.addWidget(button('Sao lưu SQLite', window.backup_data))
        layout.addWidget(button('Khôi phục từ bản sao', window.restore_data))
        layout.addWidget(button('Kiểm tra toàn vẹn', window.check_data))
        layout.addWidget(button('Mở thư mục dữ liệu', lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(window.data_root)))))
        clear = button('Gỡ dừng khẩn cấp', window.clear_emergency)
        clear.setEnabled(obj.emergency)
        layout.addWidget(clear)
        if window.demo:
            layout.addWidget(button('Nạp dữ liệu mẫu', window.load_demo))
        layout.addWidget(button('Ngân sách và cấu hình tác vụ', window.show_funds))
        layout.addWidget(label('Cấu hình phiên', 'sectionTitle'))
        layout.addWidget(window.session)
        window.session.show()
        layout.addStretch()

    def finances(self):
        layout = self.create('Ngân sách và thanh toán', 'funds')
        form = QFormLayout()
        metrics = [
            ('daily_budget', 'Ngân sách ngày'), ('session_budget', 'Ngân sách phiên'), ('spent', 'Đã chi tổng cộng'),
            ('held', 'Đang giữ để đối soát'), ('remaining', 'Còn lại trong ngày'), ('session_remaining', 'Còn lại trong phiên'),
            ('account_limit', 'Giá mua tối đa'), ('pending', 'Giao dịch đang chờ'), ('risk', 'Rủi ro gia hạn'),
        ]
        self.funds = {key: label('—') for key, _ in metrics}
        for key, title in metrics:
            form.addRow(title, self.funds[key])
        layout.addLayout(form)
        self.funds_warning = label('', 'warning', True)
        layout.addWidget(self.funds_warning)
        layout.addWidget(label('Cấu hình phiên', 'sectionTitle'))
        layout.addWidget(self.window.session)
        self.window.session.show()
        self.update_funds(self.window.summary)
        layout.addStretch()

    def update_funds(self, summary):
        for key, widget in self.funds.items():
            value = summary.get(key)
            widget.setText(str(value or 0) if key == 'pending' else money(value))
        lock = summary.get('budget_lock') or ''
        risk = summary.get('renewal_blocks', 0)
        unknown = summary.get('unknown_risk', 0)
        self.funds_warning.setText('\n'.join(filter(None, [
            lock, f'{risk} khoản đã thanh toán đang chờ xác minh hủy.' if risk else '',
            f'{unknown} tài khoản thiếu giá gia hạn tính bằng VND.' if unknown else '',
        ])))
        self.funds_warning.setVisible(bool(lock or risk or unknown))

    def browser_sessions(self):
        window = self.window
        layout = self.create('Phiên trình duyệt', 'browser')
        layout.addWidget(label('AccRe theo dõi cửa sổ do ứng dụng mở. Đối chiếu trạng thái đăng nhập trên CapCut.', 'muted', True))
        self.browser_table = QTableView()
        self.browser_model = RowsModel(('Tài khoản', 'Cửa sổ', 'Đăng nhập'), self.browser_table)
        self.browser_table.setModel(self.browser_model)
        self.browser_table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.browser_table.verticalHeader().hide()
        self.browser_table.horizontalHeader().setStretchLastSection(True)
        self.browser_table.setColumnWidth(0, 145)
        self.browser_table.setColumnWidth(1, 85)
        self.browser_table.setMinimumHeight(132)
        layout.addWidget(self.browser_table)
        actions = row()

        def close_one():
            selected = self.browser_table.currentIndex()
            if selected.isValid():
                window.browser.close(self.browser_ids[selected.row()])

        self.close_one = button('Đóng phiên đã chọn', close_one, tip='Chọn một cửa sổ đang hoạt động.')
        self.close_all = button('Đóng tất cả của AccRe', window.browser.close_all, tip='Cần ít nhất một cửa sổ đang hoạt động.')
        actions.addWidget(self.close_one)
        actions.addWidget(self.close_all)
        layout.addLayout(actions)
        self.browser_table.selectionModel().currentChanged.connect(
            lambda index, _: self.close_one.setEnabled(index.isValid()))
        self.update_browser_sessions()
        layout.addStretch()

    def update_browser_sessions(self):
        window = self.window
        records = window.browser.sessions()
        self.browser_ids = list(records)
        rows = []
        for key, state in records.items():
            account = window.workspaces[False].account(key)
            rows.append((account.email, status(state), status(window.browser.identity_state(key))))
        self.browser_model.replace(rows)
        self.close_one.setEnabled(False)
        self.close_all.setEnabled(bool(rows))

    def help(self, first=False):
        title = 'Bắt đầu với AccRe' if first else 'Hướng dẫn nhanh'
        layout = self.create(title, 'help')
        messages = [
            '1. Chọn Tài khoản thật để nhập email thật hoặc Mô phỏng để thử dữ liệu mẫu.',
            '2. Chọn một dòng rồi bấm Tiếp tục xử lý. Nhấp đúp để xem chi tiết.',
            '3. Mở trang giá chính thức rồi ghi ưu đãi. Đặt ngân sách và xác nhận trước khi mở checkout.',
            '4. Đối soát biên nhận, xác minh Pro và ghi bằng chứng đã tắt gia hạn để hoàn tất.',
            'Hàng đợi checkout tạm dừng trong khi có giao dịch chưa đối soát hoặc chờ xác minh hủy.',
        ]
        for message in messages:
            layout.addWidget(label(message, '', True))
        layout.addWidget(button('Nhập tài khoản', self.window.choose_import, True))
        layout.addWidget(button('Thử dữ liệu mô phỏng', self.window.load_demo))
        layout.addWidget(button('Đã hiểu', self.dismiss))
        layout.addStretch()
