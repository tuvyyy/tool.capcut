"""Checkout preparation and receipt reconciliation over the existing payment store."""

from sqlalchemy import select

from app.core.quote import CheckoutQuote as CheckoutQuote
from app.core.state_machine import WorkflowError
from app.models import Account, Payment
from app.providers.base_provider import CheckoutProvider, PaymentResult
from app.services.payment_reconciliation import UNRESOLVED_PAYMENTS
from app.services.workspace import get


class CheckoutEngine:
    def __init__(self, workspace, provider: CheckoutProvider):
        if provider.test_mode is not True:
            raise WorkflowError('Checkout tích hợp chỉ hỗ trợ provider thử nghiệm.')
        self.workspace, self.provider = workspace, provider

    def prepare(self, payment_id, session_id, confirmed=False):
        if not confirmed:
            raise WorkflowError('Cần phê duyệt giao dịch và báo giá checkout.')
        with self.workspace.db.read() as session:
            payment = get(session, Payment, payment_id)
            account = get(session, Account, payment.account_id)
            if not account.demo or account.archived or payment.status != 'QUEUED':
                raise WorkflowError('Chọn giao dịch thử nghiệm đang chờ checkout.')
        quote = self.provider.quote(session_id)
        with self.workspace.db.write() as session:
            payment = get(session, Payment, payment_id)
            account = get(session, Account, payment.account_id)
            quote.checked(account, payment)
            if quote.session_id != session_id or session.scalar(select(Payment.id).where(
                    Payment.checkout_session_id == session_id, Payment.id != payment_id)) is not None:
                raise WorkflowError('Checkout session không khớp hoặc đã được dùng cho giao dịch khác.')
            self.workspace._begin_payment(session, payment, account, False, quote.total, payment.offer_revision)
            payment.checkout_session_id = quote.session_id
        return quote

    def reconcile(self, payment_id):
        with self.workspace.db.read() as session:
            payment = get(session, Payment, payment_id)
            account = get(session, Account, payment.account_id)
            if not account.demo or not payment.checkout_session_id:
                raise WorkflowError('Giao dịch không thuộc luồng đối soát checkout thử nghiệm.')
            if payment.status == 'PAID' and payment.receipt_id:
                return 'PAID'
            if payment.status not in UNRESOLVED_PAYMENTS:
                raise WorkflowError('Giao dịch không còn chờ đối soát.')
        try:
            result = self.provider.receipt(payment.checkout_session_id, payment.reference, account.email,
                                           account.plan, payment.amount, account.offer_currency)
        except Exception:
            result = None
        if result is None or (result.outcome != 'UNKNOWN' and (result.outcome != 'PAID' or not result.receipt)):
            result = PaymentResult('UNKNOWN', 'Chưa xác minh được biên nhận checkout thử nghiệm.')
        with self.workspace.db.write() as session:
            current = get(session, Payment, payment_id)
            if current.checkout_session_id != payment.checkout_session_id:
                raise WorkflowError('Checkout session đã thay đổi khi đang đối soát.')
            if current.status == 'PAID' and current.receipt_id:
                return 'PAID'
            self.workspace._apply_payment_result(session, current, get(session, Account, current.account_id), result)
        return result.outcome
