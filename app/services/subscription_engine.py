"""Verify sandbox subscriptions independently of payment and cancellation requests."""

from datetime import datetime, timezone

from sqlalchemy import select

from app.core.state_machine import State, WorkflowError
from app.models import Payment


class SubscriptionEngine:
    def __init__(self, workspace, provider):
        self.workspace, self.provider = workspace, provider

    def _read(self, account_id, subscription_id):
        account = self.workspace.account(account_id)
        if not account.demo or account.archived:
            raise WorkflowError('Provider subscription thử nghiệm chỉ nhận tài khoản mô phỏng đang hoạt động.')
        with self.workspace.db.read() as session:
            payment = session.scalar(select(Payment).where(Payment.account_id == account_id, Payment.status == 'PAID'))
        if payment is None or not payment.receipt_id or payment.subscription_id != subscription_id:
            raise WorkflowError('Cần biên nhận đã xác minh trước khi xác minh subscription thử nghiệm.')
        value = self.provider.subscription(subscription_id)
        meta = value.get('metadata') or {}
        if (value.get('id') != subscription_id or value.get('livemode') is not False
                or meta.get('accre_reference') != payment.reference
                or meta.get('accre_email') != account.email or meta.get('accre_plan') != account.plan):
            raise WorkflowError('Subscription không khớp tài khoản, gói và biên nhận.')
        return account, value

    @staticmethod
    def _dates(value):
        # Multiple item periods are ambiguous. Require the source's subscription
        # period explicitly rather than deriving an end date from an interval.
        try:
            start = value['current_period_start']
            end = value['current_period_end']
            if (type(start) is not int or type(end) is not int or end < start
                    or end <= datetime.now(timezone.utc).timestamp()):
                raise ValueError
            return (datetime.fromtimestamp(start, timezone.utc).date(),
                    datetime.fromtimestamp(end, timezone.utc).date())
        except (KeyError, ValueError, OverflowError, OSError) as error:
            raise WorkflowError('Nguồn chưa trả kỳ hiệu lực subscription rõ ràng.') from error

    def verify_active(self, account_id, subscription_id):
        account, value = self._read(account_id, subscription_id)
        if value.get('status') != 'active' or account.plan != 'CapCut Pro':
            raise WorkflowError('Chưa xác minh gói Pro đang hoạt động.')
        start, end = self._dates(value)
        self.workspace.subscription(account_id, State.PRO_VERIFIED, activated=start, expires=end)

    def disable_renewal(self, account_id, subscription_id, *, approved_email=None):
        account, _ = self._read(account_id, subscription_id)
        if approved_email != account.email:
            raise WorkflowError('Cần phê duyệt đúng tài khoản cho hành động tắt tự gia hạn.')
        self.workspace.subscription(account_id, State.CANCEL_PENDING, 'Approved Stripe test renewal cancellation')
        try:
            self.provider.disable_renewal(subscription_id, f'cancel-{account.profile_key}-{subscription_id}')
        except Exception:
            self.workspace.subscription(account_id, State.CANCEL_UNKNOWN, 'Stripe test request outcome unknown')
            return 'UNKNOWN'
        return 'PENDING'

    def verify_cancellation(self, account_id, subscription_id):
        account, value = self._read(account_id, subscription_id)
        _, end = self._dates(value)
        if value.get('cancel_at_period_end') is not True or value.get('status') != 'active':
            raise WorkflowError('Chưa xác minh đã tắt gia hạn và hiệu lực còn lại.')
        if account.state in {State.CANCEL_UNKNOWN, State.CANCEL_FAILED}:
            self.workspace.subscription(account_id, State.CANCEL_PENDING, 'Stripe test read reconciliation')
        self.workspace.subscription(account_id, State.CANCEL_VERIFIED,
                                    'Stripe test cancel_at_period_end verified; active through period end', expires=end)
