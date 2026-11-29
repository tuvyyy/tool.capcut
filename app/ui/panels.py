from collections import OrderedDict

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFormLayout, QFrame, QHBoxLayout, QScrollArea, QTableView, QVBoxLayout, QWidget

from app.core.quote import PERIODS, inspection_amounts
from app.core.state_machine import OfferState, State
from app.providers.billing_receipt import ReceiptSource
from app.providers.subscription_provider import SubscriptionSource
from app.services.payment_reconciliation import PaymentReconciliation
from app.services.subscription_engine import SubscriptionEngine
from app.services.tasks import TaskStore
from app.ui.common import (RowsModel, button, cancellation_label, choices, date_text, label, money, numeric, pill,
                           quote_money, row, status, task_status, time_text)
from app.ui.offers import edit_offer
from app.ui.payments import RECEIPT_LABELS, import_structured_receipt, prepare_stripe_test, receipt_amount
from app.ui.subscriptions import (CANCELLATION_LABELS, RENEWAL_LABELS, SUBSCRIPTION_LABELS, TIMING_LABELS,
                                  observe_platform_subscription, read_live_subscription, review_renewal,
                                  subscription_actions)
from tools.background_account_checker import CAPCUT_SETTINGS_URL


STATISTICS = OrderedDict([
    ('total', 'Tài khoản'), ('offers', 'Có ưu đãi'), ('free', 'Miễn phí'), ('pro', 'Pro'), ('paid', 'Đã thanh toán'),
    ('cancelled', 'Tắt gia hạn'), ('renewal', 'Cần xác minh'), ('spent', 'Tổng chi phí'),
])


def _card(title='', spacing=8):
    box = QFrame()
    box.setObjectName('drawerCard')
    layout = QVBoxLayout(box)
    layout.setContentsMargins(12, 10, 12, 10)
    layout.setSpacing(spacing)
    if title:
        layout.addWidget(label(title, 'cardTitle'))
    return box, layout


class Statistics(QWidget):
    """Four crisp KPI cards keeping all 8 metric keys accessible without visual clutter."""

    def __init__(self, window):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.metrics = {}

        # Card 1: Accounts (total + free/pro breakdown)
        card1, box1 = self._kpi_card('Tài khoản')
        self.metrics['total'] = label('0', 'statValue')
        box1.addWidget(self.metrics['total'])
        sub1 = row(8)
        self.metrics['free'] = label('0', 'statSub')
        self.metrics['pro'] = label('0', 'statSub')
        self._free_line = label('0 Miễn phí  ·  0 Pro', 'statSub')
        self.metrics['free'].hide()
        self.metrics['pro'].hide()
        sub1.addWidget(self._free_line)
        sub1.addStretch()
        box1.addLayout(sub1)
        layout.addWidget(card1, 1)

        # Card 2: Offers found
        card2, box2 = self._kpi_card('Có ưu đãi')
        self.metrics['offers'] = label('0', 'statValue')
        self.metrics['offers'].setProperty('tone', 'success')
        box2.addWidget(self.metrics['offers'])
        self._offer_line = label('Tài khoản có giá khuyến mãi', 'statSub')
        box2.addWidget(self._offer_line)
        layout.addWidget(card2, 1)

        # Card 3: Payments & renewal status
        card3, box3 = self._kpi_card('Đã thanh toán')
        self.metrics['paid'] = label('0', 'statValue')
        self.metrics['paid'].setProperty('tone', 'success')
        box3.addWidget(self.metrics['paid'])
        self.metrics['cancelled'] = label('0', 'statSub')
        self.metrics['renewal'] = label('0', 'statSub')
        self.metrics['cancelled'].hide()
        self.metrics['renewal'].hide()
        self._renewal_line = label('0 đã tắt gia hạn  ·  0 cần xác minh', 'statSub')
        self._renewal_line.setToolTip('Số gói đã xác minh tắt gia hạn và số gói còn cần xác minh.')
        box3.addWidget(self._renewal_line)
        layout.addWidget(card3, 1)

        # Card 4: Spent + Budget button
        card4, box4 = self._kpi_card('Tổng chi phí')
        top4 = row(6)
        self.metrics['spent'] = label('0 ₫', 'statValue')
        top4.addWidget(self.metrics['spent'], 1)
        top4.addWidget(button('Ngân sách', window.show_funds, tip='Xem hạn mức ngày/phiên và rủi ro gia hạn.'))
        box4.addLayout(top4)
        self._budget_line = label('Còn lại trong ngày: —', 'statSub')
        box4.addWidget(self._budget_line)
        layout.addWidget(card4, 1)

    @staticmethod
    def _kpi_card(title):
        card = QFrame()
        card.setObjectName('kpiCard')
        box = QVBoxLayout(card)
        box.setContentsMargins(14, 8, 14, 8)
        box.setSpacing(2)
        box.addWidget(label(title, 'cardTitle'))
        return card, box

    def show_metrics(self, summary):
        for key, widget in self.metrics.items():
            widget.setText(money(summary[key]) if key == 'spent' else str(summary[key]))
        self._free_line.setText(f'{summary["free"]} Miễn phí  ·  {summary["pro"]} Pro')
        self._renewal_line.setText(f'{summary["cancelled"]} tắt gia hạn  ·  {summary["renewal"]} cần xác minh')
        remaining = summary.get('remaining')
        self._budget_line.setText(f'Còn lại hôm nay: {money(remaining)}')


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
        self.setObjectName('drawerCard')
        outer = QVBoxLayout(self)
        outer.setSpacing(8)
        outer.setContentsMargins(12, 10, 12, 10)
        self.fields = {}
        form = QFormLayout()
        form.setSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        for key, caption, low, high, tip in SESSION_FIELDS:
            widget = numeric(low, high, low)
            widget.setAccessibleName(caption)
            widget.setToolTip(tip)
            self.fields[key] = widget
            form.addRow(caption, widget)
        self.browser_mode = choices([('Visible', 'Hiện cửa sổ'), ('Background', 'Chạy nền')], 'Visible')
        self.browser_mode.hide()
        self.browser_mode.setParent(self)
        outer.addLayout(form)
        outer.addWidget(button('Lưu cấu hình phiên', lambda: window.run(self.commit, 'Đã lưu cấu hình phiên.'), True))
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
        self.setMinimumWidth(360)
        self.setMaximumWidth(500)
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
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(10)
        top = row(8)
        top.addWidget(label(title, 'sectionTitle'), 1)
        top.addWidget(button('Đóng', self.dismiss, ghost=True))
        layout.addLayout(top)
        self.setWidget(pane)
        self.show()
        return layout

    @staticmethod
    def _add_kv_form(parent_layout, pairs):
        form = QFormLayout()
        form.setSpacing(6)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        for key, value in pairs:
            if value not in (None, ''):
                form.addRow(label(key, 'muted'), label(str(value), 'bodyValue', True))
        parent_layout.addLayout(form)

    def details(self, item):
        window, account, payment = self.window, item.account, item.payment
        layout = self.create('Chi tiết tài khoản', 'detail', account.id)

        # Header summary card
        head_card, head_box = _card(spacing=8)
        head_box.addWidget(label(account.email, 'sectionTitle', True))
        badges = row(6)
        badges.addWidget(pill(f'#{account.id}'))
        badges.addWidget(pill(status(account.state), 'accent'))
        if item.inspection:
            read = item.inspection
            tier_text = {'FREE': 'Miễn phí', 'PRO': 'Pro', 'STANDARD': 'Standard',
                         'TEAMS': 'Teams', 'ULTRA': 'Ultra'}.get(read.membership, read.membership)
            badges.addWidget(pill(tier_text, 'success' if read.membership != 'FREE' else ''))
            id_tone = 'success' if read.identity_level == 'EXACT' else ('warn' if read.identity_level == 'MASKED_EMAIL' else 'danger')
            badges.addWidget(pill(read.identity_level, id_tone))
        badges.addStretch()
        head_box.addLayout(badges)

        # Quick primary actions right at the top
        if not account.demo and not account.archived:
            quick = row(6)
            quick.addWidget(button('Mở CapCut', lambda: window.run(lambda: window.open_offer_browser(account)), True))
            quick.addWidget(button('Đọc gói', lambda: window.run(lambda: read_live_subscription(window, account))))
            quick.addWidget(button('Sửa', lambda: window.edit_records([account])))
            head_box.addLayout(quick)
            auth_row = row(6)
            setup = button('Thiết lập phiên đăng nhập', lambda: window.setup_account_session(account),
                           tip='Đăng nhập lần đầu. AccRe tự lưu và kiểm tra lại hồ sơ bằng headless.')
            setup.setEnabled(not window.tasks.busy)
            auth_row.addWidget(setup)
            auth_row.addWidget(button('Thiết lập xác thực', lambda: window.configure_auth(account),
                                      tip='Chọn phương thức xác thực và lưu mật khẩu an toàn trong Windows Credential Manager.'))
            head_box.addLayout(auth_row)
            head_box.addWidget(label(f'{status(account.session_state)} · {account.session_browser}', 'muted', True))
            head_box.addWidget(label(window.auth_summary_text(account), 'muted', True))
            secondary = row(6)
            close = button('Đóng phiên', lambda: window.browser.close(account.id))
            close.setEnabled(account.id in window.browser.sessions() and window.browser.state(account.id) != 'CLOSING')
            secondary.addWidget(close)
            identity = button('Đối chiếu email', lambda: window.confirm_identity(account))
            identity.setEnabled(window.browser.state(account.id) == 'OPEN')
            secondary.addWidget(identity)
            secondary.addWidget(button('Kiểm tra mạng', lambda: window.run(lambda: window.probe_connection(account)), ghost=True))
            head_box.addLayout(secondary)
        else:
            controls = row(6)
            controls.addWidget(button('Sửa tài khoản', lambda: window.edit_records([account])))
            if account.demo:
                edit = button('Ghi ưu đãi mẫu', lambda: edit_offer(window, account))
                edit.setEnabled(not account.archived and account.state in {State.PENDING, State.PAYMENT_FAILED})
                controls.addWidget(edit)
            head_box.addLayout(controls)
        layout.addWidget(head_card)

        # Contextual alerts (only shown when actually relevant)
        if not account.demo and account.checkout_access_status == 'RESTRICTED':
            layout.addWidget(label('Checkout đang bị CapCut hạn chế (phiên đăng nhập vẫn được kiểm tra riêng).', 'warning', True))
        if item.inspection:
            read = item.inspection
            if item.is_stale:
                layout.addWidget(label(
                    f'Dữ liệu cũ từ {time_text(read.checked_at, True)} · {getattr(read, "latest_attempt_detail", "")}',
                    'warning', True))
            if read.checkout_reason == 'IDENTITY_NOT_VERIFIED_FOR_CHECKOUT':
                layout.addWidget(label(
                    'AccRe chưa mở checkout vì thiếu email đầy đủ đã đối chiếu hoặc UID CapCut.',
                    'warning', True))
                if not item.is_stale and account.checkout_access_status != 'RESTRICTED' and not account.archived:
                    layout.addWidget(button('Mở cài đặt tài khoản CapCut', lambda: window.run(
                        lambda: window.navigate_browser(account, CAPCUT_SETTINGS_URL, interactive=True))))
                    layout.addWidget(label(
                        'Kiểm tra email đăng nhập trong Settings. Nếu Web che email, xem Manage Account trên ứng dụng CapCut. '
                        'Lượt đọc checkout vẫn cần bằng chứng đầy đủ trong phiên Web.', 'muted', True))
            elif read.checkout_reason:
                layout.addWidget(label(read.checkout_reason, 'warning', True))
            if read.identity_level == 'MASKED_EMAIL':
                layout.addWidget(label(
                    'Email bị che (MASKED_EMAIL) — chỉ dùng để đọc thông tin, không dùng làm căn cứ thanh toán.',
                    'warning', True))

            # Card 2: Observed reading
            read_card, read_box = _card('Kết quả đọc trước (DỮ LIỆU CŨ)' if item.is_stale else 'Kết quả đọc gần nhất')
            original, observed_price, renewal = inspection_amounts(read)
            identity_text = ' · '.join(bit for bit in (
                read.observed_identity,
                read.observed_name,
                ('UID đã liên kết' if read.account_uid == account.capcut_uid else 'UID quan sát được')
                + f' {read.account_uid}' if read.account_uid else '',
            ) if bit) or 'UNKNOWN'
            self._add_kv_form(read_box, [
                ('Trạng thái phiên', status(read.session_status)),
                ('Tên gói', read.plan or 'UNKNOWN'),
                ('Ưu đãi', 'Có ưu đãi' if read.promotion == 'FOUND' else ('Không có ưu đãi' if read.promotion == 'ABSENT' else 'UNKNOWN')),
                ('Giá quan sát', quote_money(observed_price, read.currency)),
                ('Giá gốc / gia hạn', f'{quote_money(original, read.currency)}  /  {quote_money(renewal, read.currency)}'),
                ('Tiền tệ / Chu kỳ', f'{read.currency or "UNKNOWN"}  ·  {PERIODS.get(read.period, "UNKNOWN") if read.period else "UNKNOWN"}'),
                ('Phạm vi giá', status(read.price_scope)),
                ('Xác minh danh tính', f'{status(read.identity_level)} ({identity_text})'),
                ('Hết hạn đọc được', date_text(read.expires_on) if read.expires_on else 'UNKNOWN'),
                ('Tự gia hạn', f'{status(read.renewal_status)}' + (f' · {date_text(read.renewal_on)}' if read.renewal_on else '')),
                ('Subscription', f'{read.subscription_state} ({read.subscription_read_status}) · Checkout {read.checkout_read_status}'),
                ('Điều kiện', read.terms),
                ('Nguồn dữ liệu', read.source),
                ('Kiểm tra lúc', time_text(read.checked_at, True)),
            ])
            checkout = read.checkout_details or {}
            if checkout:
                self._add_kv_form(read_box, [
                    ('Gói trong checkout', checkout['plan']),
                    ('Thuế', quote_money(checkout['tax'], read.currency) if checkout.get('tax') is not None else None),
                    ('Phụ phí', quote_money(checkout['fees'], read.currency) if checkout.get('fees') is not None else None),
                ])
            last_priced = getattr(read, 'last_priced', None)
            if last_priced is not None:
                prev_buy = quote_money(last_priced.purchase_price if last_priced.purchase_price is not None else last_priced.offer_price,
                                       last_priced.currency)
                prev_ren = quote_money(last_priced.renewal_price, last_priced.currency)
                read_box.addWidget(label(
                    f'Lịch sử giá đọc trước (dữ liệu cũ lúc {time_text(last_priced.checked_at, True)}, không phải lượt mới nhất): '
                    f'{prev_buy} / gia hạn {prev_ren}.',
                    'warning', True))
            layout.addWidget(read_card)

        # Card 3: Local metadata / saved quote (only non-empty items)
        local_pairs = [
            ('Nhãn', account.tags),
            ('Ghi chú', account.notes),
            ('Phiên cửa sổ', status(window.browser.state(account.id)) if not account.demo else 'Mô phỏng'),
        ]
        if account.offer_checked_at or account.offer_price is not None:
            local_pairs.extend([
                ('Báo giá đã lưu', ' / '.join(quote_money(p, account.offer_currency) for p in
                                              (account.original_price, account.offer_price, account.renewal_price))),
                ('Chu kỳ đã lưu', PERIODS[account.offer_billing_period]),
            ])
        if account.activated_on or account.expires_on:
            local_pairs.append(('Kích hoạt / Hết hạn', f'{date_text(account.activated_on)} / {date_text(account.expires_on)}'))
        if account.cancel_evidence:
            local_pairs.append(('Bằng chứng hủy', account.cancel_evidence))
        meta_card, meta_box = _card('Thông tin lưu trong AccRe')
        self._add_kv_form(meta_box, local_pairs)
        layout.addWidget(meta_card)

        # Contextual workflow buttons (only when applicable)
        extra_actions = []
        if not account.demo and not account.archived:
            extra_actions.extend((button('Nhập biên nhận JSON', lambda: window.run(
                lambda: import_structured_receipt(window, item))), button('Ghi trạng thái gói', lambda: window.run(
                lambda: observe_platform_subscription(window, account)))))
        if subscription_actions(account, payment):
            extra_actions.append(button('Xác minh gói / tắt gia hạn', lambda: window.verify_item(item), True))
        if cancellation_label(account) != '—' and not account.archived:
            extra_actions.append(button('Ghi tình trạng gia hạn', lambda: review_renewal(window, account)))
        if payment and payment.status == 'QUEUED':
            if account.demo:
                extra_actions.append(button('Đọc checkout Stripe test', lambda: window.run(lambda: prepare_stripe_test(window, item))))
            extra_actions.append(button('Bỏ mục checkout đang chờ', lambda: window.run(
                lambda: window.workspace.remove_queued(payment.id), 'Đã bỏ mục đang chờ.')))
        if extra_actions:
            act_card, act_box = _card('Thao tác theo quy trình', spacing=6)
            for btn in extra_actions:
                act_box.addWidget(btn)
            layout.addWidget(act_card)

        # History cards (compact — only shown if records exist)
        history = window.workspace.payment_history(account.id)
        if history:
            pay_card, pay_box = _card(f'Giao dịch ({len(history)})', spacing=6)
            for record in history[:8]:
                pay_box.addWidget(label(
                    f'#{record.id} · {status(record.status)} · {money(record.amount)} · {time_text(record.created_at)}\n'
                    f'Thực trả: {money(record.actual_amount)} · {record.evidence or "—"}', 'muted', True))
            layout.addWidget(pay_card)

        receipts = PaymentReconciliation(window.workspace).history(account.id)
        if receipts:
            receipt_card, receipt_box = _card('Biên nhận', spacing=5)
            receipt_sources = {ReceiptSource.USER_SUPPLIED: 'Người dùng đối chiếu',
                               ReceiptSource.PROVIDER_VERIFIED: 'Đã đọc từ nhà cung cấp'}
            for receipt in receipts[:8]:
                references = [f'{title} {value}' for title, value in (
                    ('Giao dịch', receipt.transaction_id), ('Hóa đơn', receipt.invoice_id),
                    ('Subscription', receipt.subscription_id), ('AccRe #', receipt.payment_id)) if value]
                receipt_box.addWidget(label(
                    f'{receipt.provider} · {receipt.plan} · {RECEIPT_LABELS[receipt.status]}\n'
                    f'{receipt_sources.get(receipt.source, "Chưa rõ nguồn xác minh")}\n'
                    f'{receipt_amount(receipt.amount_minor, receipt.currency)} · {time_text(receipt.transaction_at, full=True)}\n'
                    f'{" · ".join(references)}\n{receipt.evidence}', 'muted', True))
            layout.addWidget(receipt_card)

        observations = SubscriptionEngine(window.workspace).history(account.id)
        if observations:
            sub_card, sub_box = _card('Bằng chứng trạng thái gói', spacing=5)
            for observed in observations[:8]:
                source = {SubscriptionSource.SANDBOX_PROVIDER: 'Provider thử nghiệm',
                          SubscriptionSource.CAPCUT_LIVE: 'Đọc trực tiếp từ CapCut'}.get(observed.source, 'Người dùng đối chiếu')
                details = [CANCELLATION_LABELS[observed.cancellation]]
                if observed.cancellation_on:
                    details.append(f'{TIMING_LABELS[observed.cancellation_timing]} · {date_text(observed.cancellation_on)}')
                if observed.refunded is not None:
                    details.append('Đã hoàn tiền' if observed.refunded else 'Chưa hoàn tiền')
                dates = [f'{title} {date_text(value)}' for title, value in (
                    ('Kích hoạt', observed.started_on), ('Hết kỳ', observed.expires_on), ('Gia hạn', observed.renewal_on)) if value]
                sub_box.addWidget(label(
                    f'{observed.platform} · {observed.plan} · {source} · {time_text(observed.observed_at, full=True)}\n'
                    f'{SUBSCRIPTION_LABELS[observed.status]} · Gia hạn {RENEWAL_LABELS[observed.renewal_status].lower()}'
                    f' · {" · ".join(details + dates)}\n{observed.evidence}', 'muted', True))
            layout.addWidget(sub_card)

        payment_reviews = window.workspace.payment_reviews(account.id)
        if payment_reviews:
            rev_card, rev_box = _card('Lịch sử đối soát', spacing=5)
            for review in payment_reviews[:6]:
                rev_box.addWidget(label(
                    f'#{review.payment_id} · {status(review.outcome)} · {money(review.amount)} · {time_text(review.checked_at)}\n{review.evidence}',
                    'muted', True))
            layout.addWidget(rev_card)

        reviews = window.workspace.renewal_history(account.id)
        if reviews:
            ren_card, ren_box = _card('Lịch sử gia hạn', spacing=5)
            for review in reviews[:5]:
                ren_box.addWidget(label(
                    f'{status(review.status)} · {date_text(review.renewal_on)} · {time_text(review.checked_at)}\n{review.evidence or "—"}',
                    'muted', True))
            layout.addWidget(ren_card)

        recent_tasks = TaskStore(window.workspace).history(account.id, 5)
        if recent_tasks:
            task_card, task_box = _card('Tác vụ gần đây', spacing=5)
            for task in recent_tasks:
                task_box.addWidget(label(
                    f'{status(task.kind)} · {task_status(task.status, task.kind)} ({task.worker_id or "—"})\n{task.detail or "—"}',
                    'muted', True))
            layout.addWidget(task_card)

        layout.addStretch()

    def settings(self):
        window = self.window
        layout = self.create('Cài đặt', 'settings')
        obj = window.workspace.settings()

        gen_card, gen_box = _card('Hiển thị & Giới hạn')
        count = numeric(0, 1000, obj.transaction_limit)
        expiry = numeric(1, 90, obj.expiry_days)
        theme = choices([('Light', 'Sáng'), ('Dark', 'Tối')], obj.theme)
        form = QFormLayout()
        form.setSpacing(8)
        form.addRow('Giao dịch tối đa/ngày', count)
        form.addRow('Báo trước hết hạn (ngày)', expiry)
        form.addRow('Giao diện', theme)
        gen_box.addLayout(form)

        def save():
            window.workspace.save_advanced(count.value(), expiry.value(), theme.currentData())
            window.apply_scope_theme()
        gen_box.addWidget(button('Lưu cài đặt', lambda: window.run(save, 'Đã lưu cài đặt.'), True))
        layout.addWidget(gen_card)

        layout.addWidget(label('Cấu hình luồng & ngân sách', 'cardTitle'))
        layout.addWidget(window.session)
        window.session.show()

        db_card, db_box = _card(f'Dữ liệu SQLite ({window.workspace.db.path.name})', spacing=6)
        db_row1 = row(6)
        db_row1.addWidget(button('Sao lưu', window.backup_data))
        db_row1.addWidget(button('Khôi phục', window.restore_data))
        db_box.addLayout(db_row1)
        db_row2 = row(6)
        db_row2.addWidget(button('Kiểm tra toàn vẹn', window.check_data))
        db_row2.addWidget(button('Mở thư mục', lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(window.data_root)))))
        db_box.addLayout(db_row2)
        clear = button('Gỡ dừng khẩn cấp', window.clear_emergency)
        clear.setEnabled(obj.emergency)
        db_box.addWidget(clear)
        if window.demo:
            db_box.addWidget(button('Nạp dữ liệu mẫu', window.load_demo))
        layout.addWidget(db_card)
        layout.addStretch()

    def finances(self):
        layout = self.create('Ngân sách & Hạn mức', 'funds')
        card, box = _card('Tổng quan hạn mức')
        form = QFormLayout()
        form.setSpacing(6)
        metrics = [
            ('daily_budget', 'Ngân sách ngày'), ('session_budget', 'Ngân sách phiên'), ('spent', 'Đã chi tổng cộng'),
            ('held', 'Đang giữ đối soát'), ('remaining', 'Còn lại hôm nay'), ('session_remaining', 'Còn lại trong phiên'),
            ('account_limit', 'Giá mua tối đa'), ('pending', 'Giao dịch chờ'), ('risk', 'Rủi ro gia hạn'),
        ]
        self.funds = {key: label('—', 'bodyValue') for key, _ in metrics}
        for key, title in metrics:
            form.addRow(label(title, 'muted'), self.funds[key])
        box.addLayout(form)
        layout.addWidget(card)
        self.funds_warning = label('', 'warning', True)
        layout.addWidget(self.funds_warning)
        layout.addWidget(label('Điều chỉnh ngân sách & luồng', 'cardTitle'))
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
            f'{unknown} tài khoản thiếu giá gia hạn VND.' if unknown else '',
        ])))
        self.funds_warning.setVisible(bool(lock or risk or unknown))

    def browser_sessions(self):
        window = self.window
        layout = self.create('Phiên trình duyệt đang mở', 'browser')
        layout.addWidget(label('Các cửa sổ CapCut đang mở từ AccRe. Bấm đóng khi không cần thao tác trực tiếp.', 'muted', True))
        self.browser_table = QTableView()
        self.browser_model = RowsModel(('Tài khoản', 'Cửa sổ', 'Đăng nhập'), self.browser_table)
        self.browser_table.setModel(self.browser_model)
        self.browser_table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.browser_table.verticalHeader().hide()
        self.browser_table.horizontalHeader().setStretchLastSection(True)
        self.browser_table.setColumnWidth(0, 165)
        self.browser_table.setColumnWidth(1, 88)
        self.browser_table.setMinimumHeight(150)
        layout.addWidget(self.browser_table)
        actions = row(8)

        def close_one():
            selected = self.browser_table.currentIndex()
            if selected.isValid():
                window.browser.close(self.browser_ids[selected.row()])

        self.close_one = button('Đóng phiên đã chọn', close_one, tip='Chọn một cửa sổ đang hoạt động.')
        self.close_all = button('Đóng tất cả', window.browser.close_all, tip='Đóng toàn bộ cửa sổ AccRe đã mở.')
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
        title = 'Hướng dẫn nhanh'
        layout = self.create(title, 'help')
        steps = [
            ('1. Thêm tài khoản', 'Bấm "Nhập tệp" hoặc "Thêm" để đưa danh sách email CapCut vào AccRe.'),
            ('2. Đăng nhập hồ sơ (lần đầu)', 'Nhấp vào tài khoản → bấm "Thiết lập phiên đăng nhập". AccRe tự lưu đúng hồ sơ, xác minh danh tính và kiểm tra lại bằng headless.'),
            ('3. Kiểm tra tự động chạy nền', 'Bấm nút "Bắt đầu" màu xanh trên thanh chính — AccRe tự đọc gói Free/Pro và giá ưu đãi chạy nền, không mở cửa sổ làm phiền.'),
            ('4. Xem chi tiết & xuất kết quả', 'Nhấp bất kỳ dòng nào để xem đầy đủ giá, chu kỳ, mức xác minh danh tính và xuất CSV/Excel.'),
        ]
        for heading, desc in steps:
            card, box = _card(heading, spacing=4)
            box.addWidget(label(desc, 'bodyValue', True))
            layout.addWidget(card)
        actions = row(8)
        actions.addWidget(button('Nhập tài khoản', self.window.choose_import, True))
        actions.addWidget(button('Thử dữ liệu mẫu', self.window.load_demo))
        layout.addLayout(actions)
        layout.addStretch()
