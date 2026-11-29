import os
from pathlib import Path

from PySide6.QtWidgets import QCheckBox, QFileDialog

from app.core.offer_check import offer_payment_block
from app.core.quote import FOREIGN_QUOTE, VND, LiveCheckoutQuote, parse_quote_price
from app.core.state_machine import Platform, State, WorkflowError
from app.providers.base_provider import PaymentResult
from app.providers.billing_receipt import parse_receipt
from app.providers.mock_provider import MockPaymentProvider
from app.providers.stripe_test_provider import StripeTestProvider
from app.services.checkout_engine import CheckoutEngine
from app.services.payment_reconciliation import PaymentReconciliation, UNRESOLVED_PAYMENTS
from app.ui.common import Form, button, choices, field, label, money, time_text
from app.ui.subscriptions import read_live_subscription


RECEIPT_LABELS = {'PENDING': 'Đang xử lý', 'PAID': 'Đã thanh toán', 'FAILED': 'Thất bại',
                  'REFUNDED': 'Đã hoàn tiền', 'UNKNOWN': 'Chưa xác định'}


def receipt_amount(amount, currency):
    return money(amount) if currency == VND else f'{amount:,} đơn vị nhỏ nhất ({currency})'


def import_structured_receipt(window, item, *, attach=False):
    account, payment = item.account, item.payment
    if account.demo or account.archived:
        raise WorkflowError('Chọn tài khoản Live đang theo dõi để nhập biên nhận.')
    if attach and not payment:
        raise WorkflowError('Chọn giao dịch cần đối soát trước khi nhập biên nhận.')
    name, _ = QFileDialog.getOpenFileName(window, 'Chọn biên nhận có cấu trúc', '', 'Biên nhận JSON (*.json)')
    if not name:
        return False
    try:
        with Path(name).open('rb') as source:
            payload = source.read(32_769)
        if len(payload) > 32_768:
            raise WorkflowError('Tệp biên nhận JSON vượt quá 32 KiB.')
        receipt = parse_receipt(payload.decode('utf-8-sig'))
    except (OSError, UnicodeError):
        raise WorkflowError('Không đọc được tệp JSON UTF-8 đã chọn.') from None
    dialog = Form(window, 'Đối chiếu biên nhận', f'{account.email} · {receipt.platform} · {receipt.provider}')
    for title, value in (
            ('Email từ biên nhận', receipt.account_email), ('Gói', receipt.plan),
            ('Trạng thái', RECEIPT_LABELS[receipt.status]), ('Tổng tiền', receipt_amount(receipt.amount_minor, receipt.currency)),
            ('Thời điểm giao dịch', time_text(receipt.transaction_at, full=True)),
            ('Mã giao dịch', receipt.transaction_id), ('Mã hóa đơn', receipt.invoice_id),
            ('Mã subscription', receipt.subscription_id), ('Bằng chứng', receipt.evidence)):
        if value is not None:
            dialog.fields.addRow(title, label(value, wrap=True))
    approval = QCheckBox('Tôi đã đối chiếu biên nhận từ nền tảng mua với đúng gói và tài khoản CapCut')
    dialog.fields.addRow(approval)
    if attach:
        dialog.fields.addRow(label(f'Đối soát khoản đang giữ cho giao dịch #{payment.id}.', wrap=True))
    engine = PaymentReconciliation(window.workspace)
    if dialog.show_for(lambda: engine.import_receipt(account.id, receipt, confirmed=approval.isChecked(),
                                                     payment_id=payment.id if attach else None), 'Lưu biên nhận'):
        window.saved('Đã lưu biên nhận do người dùng đối chiếu.')
        return True
    return False


def stripe_test_provider():
    key = os.environ.get('ACCRE_STRIPE_TEST_KEY', '')
    if not key:
        raise WorkflowError('Thiết lập ACCRE_STRIPE_TEST_KEY bằng khóa test của merchant thử nghiệm.')
    return StripeTestProvider(key)


def prepare_stripe_test(window, item):
    payment, account = item.payment, item.account
    if not account.demo or not payment or payment.status != 'QUEUED':
        raise WorkflowError('Chọn giao dịch mô phỏng đang chờ checkout.')
    provider = stripe_test_provider()
    form = Form(window, 'Đọc checkout Stripe test',
                f'{account.email} · {account.plan}\nTham chiếu {payment.reference}')
    identifier = field(placeholder='cs_test_...')
    approval = QCheckBox('Phê duyệt giữ ngân sách nếu báo giá cuối khớp giao dịch đã chọn')
    form.fields.addRow('Checkout Session', identifier)
    form.fields.addRow(approval)

    def prepare():
        if not approval.isChecked():
            raise WorkflowError('Cần phê duyệt giữ ngân sách thử nghiệm.')
        session_id = identifier.text().strip()
        engine = CheckoutEngine(window.workspace, provider)
        window.background(lambda: engine.prepare(payment.id, session_id, True),
                          lambda _: window.saved('Đã đọc checkout và giữ ngân sách thử nghiệm.'))

    form.show_for(prepare, 'Đọc và giữ ngân sách')


def open_checkout(window, item):
    account, queued = item.account, item.payment
    observation = getattr(item, 'inspection', None)
    quote = None
    if not account.demo and account.checkout_access_status == 'RESTRICTED':
        window.notice('CapCut đang hạn chế checkout của tài khoản này.', True)
        return
    if account.offer_currency != VND:
        window.notice(FOREIGN_QUOTE, True)
        return
    token = None
    if not account.demo:
        reason = offer_payment_block(account)
        if reason:
            window.notice(reason, True)
            return
        token = window.browser.require_verified(account)
        if (account.platform == Platform.WEB and observation and not item.is_stale
                and observation.checkout_read_status == 'PASS' and observation.checkout_details):
            quote = LiveCheckoutQuote(**observation.checkout_details).checked()
    if queued and queued.status == 'QUEUED' and queued.offer_revision != account.offer_revision:
        window.notice('Giá hoặc điều khoản đã đổi. Mở chi tiết và bỏ mục chờ để xác nhận giá mới.', True)
        return
    description = (f'{account.email} · {account.platform}\n'
                   f'Gói {account.plan}\nƯu đãi {money(account.offer_price)} · Gia hạn {money(account.renewal_price)}\n'
                   f'Tổng dự kiến {money(account.offer_price)}.')
    if account.demo:
        description += ' Chọn kết quả mô phỏng.'
    elif quote:
        description += '\nKiểm tra giá cuối trong cửa sổ checkout trước khi thực hiện giao dịch.'
    elif account.platform == Platform.WEB:
        description += ' Nhập giá vừa thấy trên CapCut. Kiểm tra lại giá cuối cùng trước khi tự bấm mua.'
    else:
        description += ' Đọc giá trên thiết bị tương ứng. Sau khi giữ ngân sách, tự xác nhận giao dịch trên thiết bị đó.'
    form = Form(window, 'Xác nhận giao dịch', description)
    outcome = choices([('PAID', 'Thành công'), ('FAILED', 'Thất bại'), ('UNKNOWN', 'Mất kết nối sau giao dịch')])
    approval = QCheckBox('Tôi sẽ tự kiểm tra giá cuối cùng và quyết định có mua')
    email = field(placeholder='Email CapCut trên nền tảng mua')
    current_price, current_renewal = field(placeholder='VND'), field(placeholder='VND')
    if account.demo:
        form.fields.addRow('Kết quả', outcome)
    elif quote:
        form.fields.addRow('Tổng tiền từ checkout', label(money(quote.total)))
        form.fields.addRow('Giá gia hạn từ checkout', label(money(quote.renewal)))
        if quote.tax is not None:
            form.fields.addRow('Thuế', label(money(quote.tax)))
        if quote.fees is not None:
            form.fields.addRow('Phụ phí', label(money(quote.fees)))
        if quote.terms:
            form.fields.addRow('Điều khoản gia hạn', label(quote.terms, wrap=True))
        approval.setText('Tôi đã đối chiếu giá cuối và phê duyệt giữ ngân sách')
        form.fields.addRow(approval)
    else:
        form.fields.addRow('Email đã đối chiếu', email)
        form.fields.addRow('Giá ưu đãi đang thấy', current_price)
        form.fields.addRow('Giá gia hạn đang thấy', current_renewal)
        form.fields.addRow(approval)
    service = window.workspace

    def reserve():
        queued_id = queued.id if queued is not None and queued.status == 'QUEUED' else None
        try:
            if account.demo:
                identifier = service.enqueue(account.id) if queued_id is None else queued_id
                service.mock_payment(identifier, True, MockPaymentProvider(outcome.currentData()), account.offer_price,
                                     account.offer_revision)
                return
            payment = service.begin_assisted_payment(
                account.id, account.email if quote else email.text(), approval.isChecked(),
                quote.total if quote else parse_quote_price(current_price.text(), VND),
                quote.renewal if quote else parse_quote_price(current_renewal.text(), VND),
                account.offer_revision, queued_id,
                verify_identity=lambda current: window.browser.require_verified(current, token),
                checkout_inspection_id=observation.id if quote else None)
        except WorkflowError:
            window.refresh_data()
            raise
        if account.platform == Platform.WEB:
            try:
                window.checkout_windows.add(account.id)
                window.browser.focus(account.id)
            except WorkflowError:
                service.resolve_payment(payment.id, PaymentResult('UNKNOWN', 'Không xác nhận được phiên checkout. Cần đối soát.'))
                window.refresh_data()
                raise

    if form.show_for(reserve, 'Chạy mô phỏng' if account.demo else 'Giữ ngân sách'):
        window.saved('Đã lưu kết quả mô phỏng.' if account.demo else 'Đã giữ ngân sách. Quay lại để đối soát.')


def reconcile(window, item):
    payment, account = item.payment, item.account
    if not payment or payment.status not in UNRESOLVED_PAYMENTS:
        window.notice('Tài khoản chưa có giao dịch cần đối soát.', True)
        return
    if account.demo and payment.checkout_session_id:
        provider = stripe_test_provider()
        engine = CheckoutEngine(window.workspace, provider)
        window.background(lambda: engine.reconcile(payment.id),
                          lambda outcome: window.saved(f'Stripe test · {outcome}'))
        return
    options = [('PAID', 'Đã xác minh thanh toán'), ('FAILED', 'Đã xác nhận không phát sinh giao dịch')]
    if account.state == State.PAYMENT_PENDING:
        options.insert(0, ('UNKNOWN', 'Chưa xác định'))
    elif account.state == State.PAYMENT_UNKNOWN:
        options.insert(0, ('REVIEW', 'Đưa vào kiểm tra thủ công'))
    dialog = Form(window, 'Đối soát giao dịch',
                  f'{account.email} · #{payment.id} · {account.platform}. Kiểm tra biên nhận trên nền tảng mua.')
    result, evidence, amount = choices(options), field(placeholder='Mã biên nhận đã che hoặc mô tả'), field(payment.amount)
    email = field(placeholder='Email CapCut gắn với giao dịch')
    dialog.fields.addRow('Kết quả', result)
    dialog.fields.addRow('Bằng chứng', evidence)
    dialog.fields.addRow('Thực trả (VND)', amount)
    if not account.demo:
        dialog.fields.addRow('Email đã đối chiếu', email)

        def import_receipt():
            if window.run(lambda: import_structured_receipt(window, item, attach=True)):
                dialog.reject()

        dialog.fields.addRow(button('Nhập biên nhận JSON', import_receipt))
        if account.platform == Platform.WEB:
            def read_receipts():
                if window.run(lambda: read_live_subscription(window, account)):
                    dialog.reject()

            dialog.fields.addRow(button('Đọc lại biên nhận CapCut', read_receipts))

    def toggle(*_):
        outcome = result.currentData()
        amount.setEnabled(outcome == 'PAID')
        email.setEnabled(outcome in {'PAID', 'FAILED'})

    result.currentIndexChanged.connect(toggle)
    toggle()

    def save():
        try:
            actual = int(amount.text()) if amount.isEnabled() else None
        except ValueError as error:
            raise WorkflowError('Nhập số tiền thực trả bằng số nguyên VND.') from error
        finding = PaymentResult(result.currentData(), evidence.text(), actual)
        if not account.demo and email.isEnabled():
            window.workspace.resolve_assisted_payment(payment.id, finding, email.text())
        else:
            window.workspace.resolve_payment(payment.id, finding)

    if dialog.show_for(save, 'Ghi đối soát'):
        window.saved('Đã lưu kết quả đối soát.')
