from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QSizePolicy, QVBoxLayout, QWidget

from app.core.offer_check import offer_payment_block
from app.core.quote import FOREIGN_QUOTE, VND
from app.core.state_machine import OfferState, State, WorkflowError
from app.services.workspace import LIVE_CHECKOUT_TOTAL, live_checkout_quote
from app.ui.account_table import RECONCILE
from app.ui.common import button, label, row


STAGES = ('Nhập tài khoản', 'Kiểm tra', 'Xác minh ưu đãi', 'Thanh toán', 'Xác minh hủy gia hạn', 'Hoàn tất')


@dataclass(frozen=True)
class NextStep:
    index: int
    action: str | None
    detail: str
    disabled: str = ''
    unconfirmed: tuple[int, ...] = ()


def next_step(item, account_count, summary, identity='UNCHECKED', browser_open=False):
    if not item:
        return NextStep(0, 'import' if not account_count else None, 'Nhập email hoặc mở dữ liệu mẫu.' if not account_count
                        else 'Chọn một tài khoản để xem bước xử lý tiếp theo.',
                        '' if not account_count else 'Chọn đúng một tài khoản trước khi tiếp tục.')
    account, payment = item.account, item.payment
    if account.archived:
        return NextStep(0, None, 'Khôi phục tài khoản từ bộ lọc Đã lưu trữ.',
                        'Tài khoản đang lưu trữ.')
    if payment and payment.status in RECONCILE:
        return NextStep(3, 'reconcile', 'Kiểm tra biên nhận trên nền tảng rồi đối soát khoản đang giữ.')
    if account.state == State.COMPLETED:
        return NextStep(6, None, 'Đã đối soát, xác minh Pro và tắt gia hạn.',
                        'Tài khoản đã hoàn tất. Có thể mở chi tiết để xem bằng chứng.')
    if account.state == State.CANCEL_VERIFIED:
        if payment and payment.status == 'PAID':
            return NextStep(5, 'subscription_step', 'Kiểm tra bằng chứng đã lưu và đánh dấu hoàn tất.')
        return NextStep(4, None, 'Đã tắt gia hạn. Gói cũ cần biên nhận đã đối soát để hoàn tất.',
                        'Chưa có giao dịch đã đối soát trong AccRe.', (3,))
    if account.state in {State.PAID, State.PRO_NOT_VERIFIED, State.PRO_VERIFIED, State.CANCEL_PENDING,
                         State.CANCEL_FAILED, State.CANCEL_UNKNOWN} or account.offer_state == OfferState.ALREADY_PRO:
        detail = {
            State.PAID: 'Đối chiếu gói Pro và ghi ngày kích hoạt, ngày hết hạn.',
            State.PRO_NOT_VERIFIED: 'Kiểm tra lại gói Pro trên nền tảng mua.',
            State.PRO_VERIFIED: 'Mở quản lý gói, thực hiện yêu cầu hủy và ghi nhận bước đã yêu cầu.',
            State.CANCEL_PENDING: 'Đối chiếu đã tắt tự gia hạn rồi ghi bằng chứng.',
            State.CANCEL_FAILED: 'Mở quản lý gói và kiểm tra lại yêu cầu hủy.',
            State.CANCEL_UNKNOWN: 'Đối chiếu lại trạng thái với nền tảng mua.',
        }.get(account.state, 'Xác minh gói Pro hiện có và ngày hết hạn.')
        confirmed_payment = payment and payment.status == 'PAID'
        return NextStep(4, 'subscription_step', detail, unconfirmed=() if confirmed_payment else (3,))
    if account.status != 'ACTIVE':
        return NextStep(1, 'edit', 'Đối chiếu trạng thái tài khoản trước khi xử lý.')
    if account.demo and account.checked_at is None and account.offer_checked_at is None:
        return NextStep(1, 'check', 'Kiểm tra email và dữ liệu đang lưu trên máy.')
    if item.offer == OfferState.OFFER_AVAILABLE:
        if payment and payment.status == 'QUEUED' and payment.offer_revision != account.offer_revision:
            return NextStep(2, 'details', 'Giá đã đổi. Mở chi tiết và bỏ mục chờ trước khi xác nhận lại.')
        lock = ('Dừng khẩn cấp đang bật.' if summary.get('emergency') else
                summary.get('block') or summary.get('budget_lock') or '')
        if account.offer_currency != VND:
            return NextStep(3, 'checkout', 'Xem giá và đơn vị tiền tệ của ưu đãi.', FOREIGN_QUOTE)
        total = account.offer_price if account.demo else LIVE_CHECKOUT_TOTAL
        if not lock and total is not None:
            for key, reason in (('account_limit', 'Giá vượt giới hạn mỗi tài khoản.'),
                                ('remaining', 'Ngân sách ngày còn lại thấp hơn giá mua.'),
                                ('session_remaining', 'Ngân sách phiên còn lại thấp hơn giá mua.')):
                if key in summary and total > summary[key]:
                    lock = reason
                    break
        if not account.demo:
            reason = offer_payment_block(account)
            if reason:
                return NextStep(2, 'batch_offer', reason)
            try:
                live_checkout_quote(account, item.inspection)
            except WorkflowError as error:
                return NextStep(3, 'checkout', str(error), str(error))
            if not lock and (identity != 'MATCHED' or not browser_open):
                return NextStep(1, 'confirm_identity' if browser_open else 'account_session',
                                'Đối chiếu email trong hồ sơ CapCut trước khi giữ ngân sách.')
        return NextStep(3, 'checkout', 'Đối chiếu giá và giới hạn trước khi mở trang thanh toán.', lock)
    if account.demo:
        return NextStep(2, 'offer', 'Lấy giá từ dữ liệu mô phỏng.')
    return NextStep(2, 'batch_offer', 'Dùng Bắt đầu để chạy hàng đợi cho toàn bộ tài khoản đang hoạt động.')


class WorkflowPanel(QFrame):
    def __init__(self, window):
        super().__init__()
        self.setObjectName('workflow')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(7)
        lead = row(10)
        self.stage_badge = label('Bước 1/6 · Nhập tài khoản', 'workflowStage')
        lead.addWidget(self.stage_badge)
        self.message = label('', 'workflowMessage')
        self.message.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.continue_button = button('Tiếp tục xử lý', window.continue_work, True)
        lead.addWidget(self.message, 1)
        lead.addWidget(self.continue_button)
        layout.addLayout(lead)
        steps = row(5)
        self.steps = []
        for index, name in enumerate(STAGES, 1):
            chip = label('', 'workflowStep')
            chip.setFixedHeight(5)
            chip.setToolTip(f'Bước {index}/6 · {name}')
            steps.addWidget(chip, 1)
            self.steps.append(chip)
        layout.addLayout(steps)

    def show_step(self, step):
        stage_index = min(max(step.index, 0), len(STAGES) - 1)
        if step.index >= len(STAGES):
            self.stage_badge.setText('Hoàn tất · 6/6')
        else:
            self.stage_badge.setText(f'Bước {stage_index + 1}/6 · {STAGES[stage_index]}')
        for index, chip in enumerate(self.steps):
            phase = ('unconfirmed' if index in step.unconfirmed else 'passed' if index < step.index else
                     'current' if index == step.index else 'upcoming')
            if chip.property('phase') != phase:
                chip.setProperty('phase', phase)
                chip.style().unpolish(chip)
                chip.style().polish(chip)
            chip.setToolTip(('Chưa có dữ liệu đối soát' if phase == 'unconfirmed' else
                             'Đã qua' if phase == 'passed' else 'Bước hiện tại' if phase == 'current' else 'Bước sau')
                            + f' · Bước {index + 1}/6: {STAGES[index]}')
        self.continue_button.setEnabled(bool(step.action and not step.disabled))
        self.continue_button.setToolTip(step.disabled or step.detail)
