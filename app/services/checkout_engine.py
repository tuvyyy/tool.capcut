"""Checkout preparation and receipt reconciliation over the existing payment store."""

from dataclasses import dataclass
from datetime import datetime, timezone

from app.core.state_machine import WorkflowError
from app.providers.base_provider import PaymentResult
from app.services.workspace import get
from app.models import Account, Payment


@dataclass(frozen=True)
class CheckoutQuote:
    session_id: str
    reference: str
    email: str
    plan: str
    total: int
    renewal: int
    currency: str
    expires_at: datetime
    scope: str = 'CHECKOUT_FINAL'
    billing_period: str = 'UNKNOWN'

    def checked(self, account, payment):
        if not account.demo:
            raise WorkflowError('Checkout provider thử nghiệm chỉ nhận tài khoản mô phỏng.')
        if (self.scope != 'CHECKOUT_FINAL' or self.email != account.email or self.plan != account.plan
                or self.reference != payment.reference or self.currency != account.offer_currency
                or self.total != payment.amount or self.renewal != account.renewal_price
                or self.billing_period != account.offer_billing_period
                or not self.session_id or type(self.total) is not int or type(self.renewal) is not int
                or min(self.total, self.renewal) < 0):
            raise WorkflowError('Báo giá cuối không khớp tài khoản, gói, tiền tệ hoặc số tiền đã duyệt.')
        if self.expires_at.tzinfo is None or self.expires_at <= datetime.now(timezone.utc):
            raise WorkflowError('Báo giá checkout đã hết hạn.')
        return self


class CheckoutEngine:
    def __init__(self, workspace, provider):
        self.workspace, self.provider = workspace, provider

    def prepare(self, payment_id, session_id, confirmed=False):
        if not confirmed:
            raise WorkflowError('Cần phê duyệt giao dịch và báo giá checkout.')
        quote = self.provider.quote(session_id)
        with self.workspace.db.write() as session:
            payment = get(session, Payment, payment_id)
            account = get(session, Account, payment.account_id)
            quote.checked(account, payment)
            self.workspace._begin_payment(session, payment, account, False, quote.total, payment.offer_revision)
            payment.checkout_session_id = quote.session_id
        return quote

    def reconcile(self, payment_id):
        with self.workspace.db.read() as session:
            payment = get(session, Payment, payment_id)
            account = get(session, Account, payment.account_id)
            if not account.demo or not payment.checkout_session_id or payment.status not in {'PROCESSING', 'UNKNOWN'}:
                raise WorkflowError('Giao dịch không thuộc luồng đối soát checkout thử nghiệm.')
        try:
            result = self.provider.receipt(payment.checkout_session_id, payment.reference, account.email,
                                           account.plan, payment.amount, account.offer_currency)
        except Exception:
            result = PaymentResult('UNKNOWN', 'Chưa xác minh được biên nhận checkout thử nghiệm.')
        self.workspace.resolve_payment(payment_id, result)
        return result.outcome
