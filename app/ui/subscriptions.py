from datetime import date

from PySide6.QtWidgets import QCheckBox

from app.core.security import required_evidence
from app.core.state_machine import OfferState, Platform, State, TRANSITIONS, WorkflowError
from app.services.browser import SUBSCRIPTIONS
from app.ui.common import Form, button, choices, field, status
from app.services.subscription_engine import SubscriptionEngine


SUBSCRIPTION_ACTIONS = {State.PRO_VERIFIED, State.PRO_NOT_VERIFIED, State.CANCEL_PENDING,
                        State.CANCEL_VERIFIED, State.CANCEL_FAILED, State.CANCEL_UNKNOWN, State.COMPLETED}


def read_live_subscription(window, account):
    if account.demo:
        raise WorkflowError('Chọn tài khoản CapCut Live để đọc subscription.')
    if window.job_active:
        raise WorkflowError('Đợi thao tác hiện tại hoàn tất.')
    if window.tasks.start(window.workspace, [account.id], 'CHECK_OFFER', 1,
                          window.workspace.settings().timeout_seconds):
        window.notice('Đang đọc subscription và gói hiện tại từ CapCut.')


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
    if not payment or payment.status != 'PAID':
        possible = possible - {State.COMPLETED}
    return sorted(possible, key=lambda value: (value in {State.PRO_NOT_VERIFIED, State.CANCEL_FAILED, State.CANCEL_UNKNOWN}, value))


def open_subscription(window, account):
    window.navigate_browser(account, SUBSCRIPTIONS[account.platform], interactive=True)
    window.notice(INSTRUCTIONS[account.platform])


def verify_subscription(window, item):
    account = item.account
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
