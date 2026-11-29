from datetime import date

from PySide6.QtWidgets import QCheckBox

from app.core.security import required_evidence
from app.core.state_machine import OfferState, Platform, State, TRANSITIONS, WorkflowError
from app.models import utc_now
from app.providers.subscription_provider import (CancellationStatus, CancellationTiming, RenewalStatus,
                                                 SubscriptionSnapshot, SubscriptionStatus)
from app.services.browser import SUBSCRIPTIONS
from app.services.subscription_engine import AWAITING_CANCELLATION, SubscriptionEngine
from app.ui.common import Form, button, choices, field, status


SUBSCRIPTION_ACTIONS = {State.PRO_VERIFIED, State.PRO_NOT_VERIFIED, State.CANCEL_PENDING,
                        State.CANCEL_VERIFIED, State.CANCEL_FAILED, State.CANCEL_UNKNOWN, State.COMPLETED}

SUBSCRIPTION_LABELS = {SubscriptionStatus.ACTIVE: 'Đang hoạt động', SubscriptionStatus.EXPIRED: 'Đã hết hạn',
                       SubscriptionStatus.ENDED: 'Đã kết thúc', SubscriptionStatus.UNKNOWN: 'Chưa xác minh'}
RENEWAL_LABELS = {RenewalStatus.ON: 'Đang bật', RenewalStatus.OFF: 'Đã tắt', RenewalStatus.UNKNOWN: 'Chưa xác minh'}
CANCELLATION_LABELS = {CancellationStatus.NONE: 'Chưa có lịch hủy', CancellationStatus.REQUESTED: 'Đã yêu cầu',
                       CancellationStatus.SCHEDULED: 'Đã xác minh hủy cuối kỳ',
                       CancellationStatus.EFFECTIVE: 'Đã xác minh hủy có hiệu lực',
                       CancellationStatus.FAILED: 'Yêu cầu thất bại', CancellationStatus.UNKNOWN: 'Chưa xác minh'}
TIMING_LABELS = {CancellationTiming.PERIOD_END: 'Cuối kỳ', CancellationTiming.IMMEDIATE: 'Ngay lập tức',
                 CancellationTiming.UNKNOWN: 'Chưa xác minh'}


def read_live_subscription(window, account):
    if account.demo:
        raise WorkflowError('Chọn tài khoản CapCut Live để đọc subscription.')
    if window.job_active:
        raise WorkflowError('Đợi thao tác hiện tại hoàn tất.')
    if window.tasks.start(window.workspace, [account.id], 'CHECK_OFFER', 1,
                          window.workspace.settings().timeout_seconds):
        window.notice('Đang đọc gói và lịch sử thanh toán hiển thị trên CapCut.')
        return True
    raise WorkflowError('Chờ tác vụ hiện tại hoàn tất rồi đọc lại gói.')


def inspect_stripe_test(window, item, action):
    from app.ui.payments import stripe_test_provider

    account, payment = item.account, item.payment
    if not account.demo or not payment or not payment.subscription_id or not payment.receipt_id:
        raise WorkflowError('Cần biên nhận Stripe test đã xác minh.')
    engine = SubscriptionEngine(window.workspace, stripe_test_provider())
    if action == 'VERIFY_ACTIVE':
        callback = lambda: engine.verify_active(account.id, payment.subscription_id)
    elif action == 'VERIFY_CANCELLATION':
        callback = lambda: engine.verify_cancellation(account.id, payment.subscription_id)
    elif action == 'DISABLE_RENEWAL':
        form = Form(window, 'Tắt tự gia hạn Stripe test', f'{account.email} · {account.plan}')
        approval = QCheckBox('Phê duyệt tắt tự gia hạn của subscription thử nghiệm này')
        form.fields.addRow(approval)

        def submit():
            if not approval.isChecked():
                raise WorkflowError('Cần phê duyệt tài khoản và hành động tắt tự gia hạn.')
            window.background(lambda: engine.disable_renewal(account.id, payment.subscription_id,
                                                            approved_email=account.email),
                              lambda result: window.saved(f'Stripe test · {result}'))

        form.show_for(submit, 'Gửi yêu cầu')
        return
    else:
        raise WorkflowError('Hành động subscription không hợp lệ.')
    window.background(callback, lambda _: window.saved('Đã xác minh subscription Stripe test.'))
INSTRUCTIONS = {
    Platform.WEB: 'Trong CapCut, mở gói đăng ký hoặc thanh toán của đúng tài khoản.',
    Platform.APPLE: 'Đăng nhập Tài khoản Apple dùng khi mua. Trên iPhone, mở Cài đặt → Tài khoản Apple → Đăng ký.',
    Platform.GOOGLE: 'Mở mục Gói thuê bao của tài khoản Google dùng khi mua.',
}


def subscription_actions(account, payment):
    if account.archived:
        return []
    if account.state == State.PENDING and account.offer_state != OfferState.ALREADY_PRO:
        return []
    possible = TRANSITIONS.get(account.state, set()) & SUBSCRIPTION_ACTIONS
    if account.state == State.PRO_VERIFIED:
        possible.discard(State.CANCEL_VERIFIED)
    if account.state in {State.CANCEL_VERIFIED, State.COMPLETED}:
        possible.discard(State.CANCEL_UNKNOWN)
    if not payment or payment.status != 'PAID':
        possible = possible - {State.COMPLETED}
    return sorted(possible, key=lambda value: (value in {State.PRO_NOT_VERIFIED, State.CANCEL_FAILED, State.CANCEL_UNKNOWN}, value))


def open_subscription(window, account, platform=None):
    platform = platform or account.platform
    window.navigate_browser(account, SUBSCRIPTIONS[platform], interactive=True)
    window.notice(INSTRUCTIONS[platform])


def observe_platform_subscription(window, account):
    dialog = Form(window, 'Ghi trạng thái gói', account.email)
    platform = choices([(value, str(value)) for value in Platform], account.platform)
    plan, identifier = field(account.plan), field(placeholder='Mã đã che, nếu có')
    active = choices(list(SUBSCRIPTION_LABELS.items()), SubscriptionStatus.UNKNOWN)
    renewal = choices(list(RENEWAL_LABELS.items()), RenewalStatus.UNKNOWN)
    cancellation = choices(list(CANCELLATION_LABELS.items()), CancellationStatus.UNKNOWN)
    timing = choices(list(TIMING_LABELS.items()), CancellationTiming.UNKNOWN)
    refunded = choices([(None, 'Chưa xác minh'), (True, 'Đã hoàn tiền'), (False, 'Chưa hoàn tiền')])
    started, expiry, next_renewal, effective = (field(placeholder='YYYY-MM-DD') for _ in range(4))
    proof = field(placeholder='Mô tả nguồn đã đối chiếu hoặc mã tham chiếu đã che')
    checked = QCheckBox('Tôi đã đối chiếu đúng tài khoản CapCut và gói trên nền tảng mua')
    for title, control in (
            ('Nền tảng mua', platform), ('Tên gói', plan), ('Mã subscription', identifier), ('Trạng thái gói', active),
            ('Tự gia hạn', renewal), ('Ngày gia hạn', next_renewal), ('Ngày kích hoạt', started), ('Ngày hết kỳ', expiry),
            ('Hủy', cancellation), ('Thời điểm hủy', timing), ('Ngày hủy có hiệu lực', effective),
            ('Hoàn tiền', refunded), ('Bằng chứng', proof)):
        dialog.fields.addRow(title, control)
    dialog.fields.addRow(button('Mở trang quản lý gói', lambda: window.run(
        lambda: open_subscription(window, account, platform.currentData()))))
    if not account.demo:
        def read_from_capcut():
            if window.run(lambda: read_live_subscription(window, account)):
                dialog.reject()

        dialog.fields.addRow(button('Đọc lại gói từ CapCut', read_from_capcut))
    dialog.fields.addRow(checked)

    def toggle(*_):
        ended = cancellation.currentData() == CancellationStatus.EFFECTIVE
        timing.setEnabled(ended)
        effective.setEnabled(ended)
        next_renewal.setEnabled(renewal.currentData() == RenewalStatus.ON)

    cancellation.currentIndexChanged.connect(toggle)
    renewal.currentIndexChanged.connect(toggle)
    toggle()
    engine = SubscriptionEngine(window.workspace)

    def read_date(control):
        value = control.text().strip()
        try:
            return date.fromisoformat(value) if control.isEnabled() and value else None
        except ValueError as error:
            raise WorkflowError('Nhập ngày theo mẫu YYYY-MM-DD.') from error

    def save():
        cancellation_status = cancellation.currentData()
        scheduled = cancellation_status == CancellationStatus.SCHEDULED
        end = read_date(expiry)
        snapshot = SubscriptionSnapshot(
            account.email, Platform(platform.currentData()), plan.text().strip(), active.currentData(),
            renewal.currentData(), cancellation_status, proof.text().strip(), utc_now(), identifier.text().strip() or None,
            read_date(started), end, read_date(next_renewal), end if scheduled else read_date(effective),
            CancellationTiming.PERIOD_END if scheduled else timing.currentData() if timing.isEnabled()
            else CancellationTiming.UNKNOWN, refunded.currentData())
        engine.observe_platform(account.id, snapshot, confirmed=checked.isChecked())

    if dialog.show_for(save, 'Lưu trạng thái gói'):
        window.saved('Đã lưu trạng thái gói do người dùng đối chiếu.')


def verify_subscription(window, item):
    account = item.account
    if not account.demo and account.state in AWAITING_CANCELLATION:
        observe_platform_subscription(window, account)
        return
    if account.demo and item.payment and item.payment.subscription_id:
        action = {
            State.PAID: 'VERIFY_ACTIVE', State.PRO_NOT_VERIFIED: 'VERIFY_ACTIVE',
            State.PRO_VERIFIED: 'DISABLE_RENEWAL', State.CANCEL_PENDING: 'VERIFY_CANCELLATION',
            State.CANCEL_UNKNOWN: 'VERIFY_CANCELLATION', State.CANCEL_FAILED: 'VERIFY_CANCELLATION',
        }.get(account.state)
        if action:
            inspect_stripe_test(window, item, action)
            return
    targets = subscription_actions(account, item.payment)
    if not targets:
        window.notice('Chưa có bước xác minh gói phù hợp với trạng thái hiện tại.', True)
        return
    title = 'Xác minh Pro và tắt gia hạn'
    dialog = Form(window, title, f'{account.email} · {account.platform} · {status(account.state)}')
    target = choices([(value, 'Đã yêu cầu hủy trên nền tảng' if value == State.CANCEL_PENDING else status(value))
                      for value in targets])
    activated, expiry = field(account.activated_on, 'YYYY-MM-DD'), field(account.expires_on, 'YYYY-MM-DD')
    proof = field(placeholder='Mô tả chứng cứ đã che từ trang quản lý gói')
    checked = QCheckBox('Đã đối chiếu đúng gói CapCut trên nền tảng mua')
    for name, widget in [('Bước xác minh', target), ('Ngày kích hoạt', activated),
                         ('Ngày hết hạn', expiry), ('Bằng chứng', proof)]:
        dialog.fields.addRow(name, widget)
    if not account.demo:
        dialog.fields.addRow(button('Mở trang quản lý gói', lambda: window.run(lambda: open_subscription(window, account))))
        dialog.fields.addRow(checked)

    def toggle(*_):
        action = target.currentData()
        activated.setEnabled(action == State.PRO_VERIFIED)
        expiry.setEnabled(action in {State.PRO_VERIFIED, State.CANCEL_VERIFIED})
        proof.setEnabled(action in {State.CANCEL_VERIFIED, State.CANCEL_PENDING, State.CANCEL_FAILED, State.CANCEL_UNKNOWN})
        checked.setEnabled(action != State.COMPLETED)

    target.currentIndexChanged.connect(toggle)
    toggle()

    def save():
        action = target.currentData()
        if not account.demo and checked.isEnabled() and not checked.isChecked():
            raise WorkflowError('Xác nhận đã đối chiếu gói CapCut trên nền tảng mua.')
        evidence = proof.text() if proof.isEnabled() else ''
        if not account.demo and action == State.CANCEL_PENDING:
            evidence = required_evidence(evidence)
        try:
            start, end = [date.fromisoformat(widget.text().strip()) if widget.isEnabled() and widget.text().strip()
                          else None for widget in (activated, expiry)]
        except ValueError as error:
            raise WorkflowError('Nhập ngày theo mẫu YYYY-MM-DD.') from error
        window.workspace.subscription(account.id, action, evidence, start, end)

    if dialog.show_for(save, 'Lưu bước xác minh'):
        window.saved('Đã cập nhật trạng thái gói.')


def review_renewal(window, account):
    dialog = Form(window, 'Ghi tình trạng gia hạn',
                  f'{account.email} · {account.platform}. Đối chiếu trạng thái trong trang quản lý gói.')
    finding = choices([('ON', 'Đang bật'), ('UNKNOWN', 'Không xác định được')], account.renewal_status)
    renewal_date = field(account.renewal_on, 'YYYY-MM-DD')
    evidence = field(placeholder='Mô tả nguồn hoặc mã tham chiếu đã che')
    dialog.fields.addRow('Quan sát', finding)
    dialog.fields.addRow('Ngày gia hạn', renewal_date)
    dialog.fields.addRow('Bằng chứng', evidence)
    checked = QCheckBox('Đã đối chiếu đúng gói CapCut trên nền tảng mua')
    if not account.demo:
        dialog.fields.addRow(button('Mở trang quản lý gói', lambda: window.run(lambda: open_subscription(window, account))))
        dialog.fields.addRow(checked)
    finding.currentIndexChanged.connect(lambda *_: renewal_date.setEnabled(finding.currentData() == 'ON'))
    renewal_date.setEnabled(finding.currentData() == 'ON')

    def save():
        if not account.demo and not checked.isChecked():
            raise WorkflowError('Xác nhận đã đối chiếu gói CapCut trên nền tảng mua.')
        value = renewal_date.text().strip()
        try:
            renewal = date.fromisoformat(value) if renewal_date.isEnabled() and value else None
        except ValueError as error:
            raise WorkflowError('Nhập ngày gia hạn theo mẫu YYYY-MM-DD.') from error
        window.workspace.review_renewal(account.id, finding.currentData(), renewal, evidence.text())

    if dialog.show_for(save, 'Lưu tình trạng'):
        window.saved('Đã cập nhật trạng thái và ngày gia hạn.')
