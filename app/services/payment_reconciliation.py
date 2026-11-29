"""Append receipt evidence and optionally settle an existing VND reservation."""

from dataclasses import asdict, replace

from sqlalchemy import or_, select

from app.core.quote import VND
from app.core.state_machine import Platform, WorkflowError
from app.models import Account, Payment, ReceiptRecord
from app.providers.base_provider import PaymentResult
from app.providers.billing_receipt import ReceiptSource, billing_identifier


UNRESOLVED_PAYMENTS = {'PROCESSING', 'UNKNOWN'}
LIVE_CHECKOUT_PREFIX = 'capcut:'
RECEIPT_TRANSITIONS = {
    'UNKNOWN': {'PENDING', 'PAID', 'FAILED', 'REFUNDED'},
    'PENDING': {'PAID', 'FAILED', 'REFUNDED'},
    'PAID': {'REFUNDED'},
}


def _receipt_identity(receipt):
    return or_(*(getattr(ReceiptRecord, field) == getattr(receipt, field)
                 for field in ('transaction_id', 'invoice_id') if getattr(receipt, field)))


def record_receipt(session, account, receipt, payment_id=None, *, source: ReceiptSource):
    if account.archived or receipt.account_email != account.email:
        raise WorkflowError('Biên nhận cần khớp email CapCut của tài khoản đang theo dõi.')
    history = list(session.scalars(select(ReceiptRecord).where(ReceiptRecord.provider == receipt.provider,
                                                               _receipt_identity(receipt)).order_by(ReceiptRecord.id.desc())))
    for row in history:
        if (row.account_id != account.id or row.platform != receipt.platform or row.plan != receipt.plan
                or row.amount_minor != receipt.amount_minor or row.currency != receipt.currency
                or row.transaction_at != receipt.transaction_at
                or (row.payment_id is not None and payment_id is not None and row.payment_id != payment_id)):
            raise WorkflowError('Mã biên nhận đã được ghi với giao dịch hoặc thông tin khác.')
        payment_id = payment_id or row.payment_id
        for name in ('transaction_id', 'invoice_id', 'subscription_id'):
            known, supplied = getattr(row, name), getattr(receipt, name)
            if known and supplied and known != supplied:
                raise WorkflowError('Mã giao dịch, hóa đơn hoặc gói mâu thuẫn với lịch sử đã lưu.')
            if known and not supplied:
                receipt = replace(receipt, **{name: known})

    if payment_id is not None and not any(row.payment_id == payment_id for row in history):
        linked = session.scalar(select(ReceiptRecord.id).where(ReceiptRecord.payment_id == payment_id).limit(1))
        if linked is not None:
            raise WorkflowError('Giao dịch này đã được liên kết với một biên nhận khác.')
    prior = history[0] if history else None
    if prior and receipt.status != prior.status and receipt.status not in RECEIPT_TRANSITIONS.get(prior.status, ()):
        raise WorkflowError('Trạng thái biên nhận mâu thuẫn với lịch sử mới nhất.')
    if prior and all(getattr(prior, name) == getattr(receipt, name) for name in (
            'status', 'transaction_id', 'invoice_id', 'subscription_id', 'evidence')
            ) and prior.payment_id == payment_id and prior.source == source:
        return prior

    fields = asdict(receipt)
    del fields['account_email']
    record = ReceiptRecord(account_id=account.id, payment_id=payment_id, source=source, **fields)
    session.add(record)
    session.flush()
    return record


class PaymentReconciliation:
    def __init__(self, workspace):
        self.workspace = workspace

    def import_receipt(self, account_id, receipt, *, confirmed=False, payment_id=None):
        receipt.checked()
        if not confirmed or receipt.transaction_at is None or receipt.provider.lower() == 'stripe test':
            raise WorkflowError('Cần đối chiếu biên nhận từ nền tảng mua và xác nhận đúng tài khoản CapCut.')
        with self.workspace.db.write() as session:
            account = session.get(Account, account_id)
            if account is None or account.demo:
                raise WorkflowError('Chọn tài khoản Live để nhập biên nhận.')
            payment = session.get(Payment, payment_id) if payment_id is not None else None
            if payment_id is not None:
                if (payment is None or payment.account_id != account.id or payment.demo
                        or payment.status not in UNRESOLVED_PAYMENTS | {'PAID'}
                        or (payment.checkout_session_id and not payment.checkout_session_id.startswith(LIVE_CHECKOUT_PREFIX))
                        or payment.started_at is None or receipt.transaction_at < payment.started_at.replace(microsecond=0)
                        or receipt.platform != account.platform or receipt.plan != account.plan
                        or receipt.currency != VND or receipt.amount_minor != payment.amount):
                    raise WorkflowError('Biên nhận không khớp giao dịch được chọn. Khoản ngân sách được giữ nguyên.')
                if payment.status == 'PAID':
                    attached = session.scalar(select(ReceiptRecord.id).where(ReceiptRecord.payment_id == payment.id,
                        ReceiptRecord.status == 'PAID', ReceiptRecord.provider == receipt.provider, _receipt_identity(receipt)
                    ).limit(1))
                    if attached is None or payment.actual_amount != receipt.amount_minor:
                        raise WorkflowError('Giao dịch đã được đối soát. Nhập biên nhận vào lịch sử tài khoản.')

            record = record_receipt(session, account, receipt, payment_id, source=ReceiptSource.USER_SUPPLIED)
            if payment is not None and receipt.status == 'PAID' and payment.status in UNRESOLVED_PAYMENTS:
                self.workspace._apply_payment_result(session, payment, account,
                    PaymentResult('PAID', receipt.evidence, receipt.amount_minor), account.email)
            return record

    def record_live_observation(self, session, account, checkout_reference, receipt):
        receipt.checked()
        if (account.demo or receipt.provider != 'CapCut Web' or receipt.platform != Platform.WEB
                or receipt.account_email != account.email or receipt.transaction_at is None):
            raise WorkflowError('Biên nhận không khớp nguồn CapCut Web.')
        payment = None
        if checkout_reference:
            identifier = LIVE_CHECKOUT_PREFIX + billing_identifier(checkout_reference)
            payment = session.scalar(select(Payment).where(Payment.checkout_session_id == identifier))
            if payment and (payment.account_id != account.id or payment.demo
                            or payment.status not in UNRESOLVED_PAYMENTS | {'PAID'} or not payment.started_at
                            or receipt.transaction_at < payment.started_at.replace(microsecond=0)
                            or receipt.plan != account.plan or receipt.platform != account.platform
                            or receipt.currency != VND or receipt.amount_minor != payment.amount
                            or (payment.status == 'PAID' and payment.actual_amount != receipt.amount_minor)):
                raise WorkflowError('Biên nhận có tham chiếu mâu thuẫn với khoản giữ.')
        record = record_receipt(session, account, receipt, payment.id if payment else None,
                                source=ReceiptSource.PROVIDER_VERIFIED)
        if payment and receipt.status == 'PAID' and payment.status in UNRESOLVED_PAYMENTS:
            self.workspace._apply_payment_result(session, payment, account,
                PaymentResult('PAID', receipt.evidence, receipt.amount_minor), account.email)
        return record

    def history(self, account_id):
        with self.workspace.db.read() as session:
            return list(session.scalars(select(ReceiptRecord).where(ReceiptRecord.account_id == account_id)
                                        .order_by(ReceiptRecord.id.desc()).limit(20)))
