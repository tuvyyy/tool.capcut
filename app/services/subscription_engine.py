"""Track observed subscription state and independently verify cancellation."""

from dataclasses import asdict, replace

from sqlalchemy import select

from app.core.state_machine import OfferState, Platform, State, VERIFIED_CANCELLATION, WorkflowError, transition
from app.models import Account, Payment, ReceiptRecord, SubscriptionObservation, utc_now
from app.providers.subscription_provider import (CancellationStatus, CancellationTiming, RenewalStatus,
                                                 SubscriptionProvider, SubscriptionSource, SubscriptionStatus,
                                                 SubscriptionTarget)
from app.services.workspace import get, log


AWAITING_CANCELLATION = {State.CANCEL_PENDING, State.CANCEL_UNKNOWN, State.CANCEL_FAILED}
CONFIRMED_CANCELLATIONS = {CancellationStatus.SCHEDULED, CancellationStatus.EFFECTIVE}


class SubscriptionEngine:
    def __init__(self, workspace, provider: SubscriptionProvider | None = None):
        self.workspace, self.provider = workspace, provider

    def _sandbox_target(self, session, account, subscription_id):
        if not account.demo or account.archived or self.provider is None or self.provider.test_mode is not True:
            raise WorkflowError('Chọn tài khoản mô phỏng đang hoạt động và provider thử nghiệm.')
        payment = session.scalar(select(Payment).where(Payment.account_id == account.id, Payment.status == 'PAID',
            Payment.subscription_id == subscription_id, Payment.receipt_id.is_not(None)))
        if payment is None:
            raise WorkflowError('Cần biên nhận đã xác minh trước khi đọc subscription thử nghiệm.')
        return SubscriptionTarget(subscription_id, payment.reference, account.email, account.plan, Platform(account.platform))

    def _read(self, account_id, subscription_id):
        with self.workspace.db.read() as session:
            target = self._sandbox_target(session, get(session, Account, account_id), subscription_id)
        snapshot = self.provider.observe_subscription(target).checked()
        if ((snapshot.subscription_id, snapshot.account_email, snapshot.plan, snapshot.platform)
                != (subscription_id, target.email, target.plan, target.platform)):
            raise WorkflowError('Subscription không khớp tài khoản và biên nhận đã xác minh.')
        return target, snapshot

    def _check_target(self, session, account, target):
        if self._sandbox_target(session, account, target.subscription_id) != target:
            raise WorkflowError('Tài khoản hoặc biên nhận thử nghiệm đã thay đổi khi đang đọc subscription.')

    @staticmethod
    def _record(session, account, snapshot, source):
        if account.archived or snapshot.account_email != account.email:
            raise WorkflowError('Bằng chứng cần khớp email CapCut của tài khoản đang theo dõi.')
        latest = session.scalar(select(SubscriptionObservation).where(SubscriptionObservation.account_id == account.id,
            SubscriptionObservation.source == source, SubscriptionObservation.platform == snapshot.platform,
            SubscriptionObservation.plan == snapshot.plan, SubscriptionObservation.subscription_id == snapshot.subscription_id
        ).order_by(SubscriptionObservation.observed_at.desc(), SubscriptionObservation.id.desc()).limit(1))
        if latest and snapshot.observed_at < latest.observed_at:
            raise WorkflowError('Đã có kết quả đọc mới hơn cho gói này.')
        fields = asdict(snapshot)
        del fields['account_email']
        observation = SubscriptionObservation(account_id=account.id, source=source, **fields)
        session.add(observation)
        return observation

    def observe_platform(self, account_id, snapshot, *, confirmed=False):
        if not confirmed:
            raise WorkflowError('Xác nhận đã đối chiếu đúng tài khoản CapCut và gói trên nền tảng mua.')
        snapshot.checked()
        with self.workspace.db.write() as session:
            account = get(session, Account, account_id)
            if account.demo:
                raise WorkflowError('Chọn tài khoản Live để ghi bằng chứng từ nền tảng mua.')
            self._record(session, account, snapshot, SubscriptionSource.USER_OBSERVED)
            supported = (account.platform == snapshot.platform and account.plan == snapshot.plan
                         and self._matches_paid_subscription(session, account, snapshot.subscription_id))
            if supported:
                self._apply_platform_status(session, account, snapshot)

    def record_live_observation(self, session, account, inspection):
        snapshot = inspection.subscription_observation.checked()
        if account.demo or inspection.session_status != 'VALID':
            raise WorkflowError('Cần phiên CapCut Live hợp lệ.')
        self._record(session, account, snapshot, SubscriptionSource.CAPCUT_LIVE)
        if (inspection.identity_level == 'EXACT' and account.capcut_uid and inspection.account_uid == account.capcut_uid
                and inspection.purchase_platform == snapshot.platform and snapshot.platform == account.platform
                and snapshot.plan == account.plan and self._matches_paid_subscription(session, account, snapshot.subscription_id)):
            self._apply_platform_status(session, account, snapshot, incomplete_read=True)

    @staticmethod
    def _matches_paid_subscription(session, account, subscription_id):
        linked = session.scalar(select(ReceiptRecord.subscription_id).join(Payment).where(
            Payment.account_id == account.id, Payment.status == 'PAID', ReceiptRecord.subscription_id.is_not(None)
        ).order_by(ReceiptRecord.id.desc()).limit(1))
        return linked is None or linked == subscription_id

    def _apply_platform_status(self, session, account, snapshot, *, incomplete_read=False):
        can_verify_pro = (account.state in {State.PAID, State.PRO_NOT_VERIFIED}
                          or (account.state == State.PENDING and account.offer_state == OfferState.ALREADY_PRO))
        if (can_verify_pro and snapshot.plan == 'CapCut Pro' and snapshot.status == SubscriptionStatus.ACTIVE
                and snapshot.started_on and snapshot.expires_on):
            self.workspace._apply_subscription(session, account, State.PRO_VERIFIED,
                                               activated=snapshot.started_on, expires=snapshot.expires_on)
        if snapshot.cancellation in CONFIRMED_CANCELLATIONS:
            self._verify_if_ready(session, account, snapshot)
        elif snapshot.cancellation == CancellationStatus.REQUESTED and account.state in {
                State.PRO_VERIFIED, State.CANCEL_UNKNOWN, State.CANCEL_FAILED}:
            self.workspace._apply_subscription(session, account, State.CANCEL_PENDING, snapshot.evidence)
        elif (snapshot.cancellation == CancellationStatus.UNKNOWN and account.state == State.CANCEL_PENDING
              and (not incomplete_read or snapshot.renewal_status == RenewalStatus.ON)):
            self.workspace._apply_subscription(session, account, State.CANCEL_UNKNOWN, snapshot.evidence)
        elif snapshot.cancellation == CancellationStatus.FAILED and account.state == State.CANCEL_PENDING:
            self.workspace._apply_subscription(session, account, State.CANCEL_FAILED, snapshot.evidence)
        if snapshot.renewal_status == RenewalStatus.ON and account.state in VERIFIED_CANCELLATION:
            transition(account, State.CANCEL_UNKNOWN)
            self.workspace._save_renewal(session, account, 'ON', snapshot.renewal_on, snapshot.evidence)
            log(session, 'Gia hạn', 'Nền tảng hiển thị tự gia hạn đã bật lại.', 'WARNING', account_id=account.id)

    def history(self, account_id):
        with self.workspace.db.read() as session:
            return list(session.scalars(select(SubscriptionObservation).where(SubscriptionObservation.account_id == account_id)
                                        .order_by(SubscriptionObservation.observed_at.desc(),
                                                  SubscriptionObservation.id.desc()).limit(20)))

    def verify_active(self, account_id, subscription_id):
        target, snapshot = self._read(account_id, subscription_id)
        verified = (snapshot.status == SubscriptionStatus.ACTIVE and snapshot.plan == 'CapCut Pro'
                    and snapshot.started_on is not None and snapshot.expires_on is not None)
        with self.workspace.db.write() as session:
            account = get(session, Account, account_id)
            self._check_target(session, account, target)
            self._record(session, account, snapshot, SubscriptionSource.SANDBOX_PROVIDER)
            if verified and account.state in {State.PAID, State.PRO_NOT_VERIFIED}:
                self.workspace._apply_subscription(session, account, State.PRO_VERIFIED,
                                                  activated=snapshot.started_on, expires=snapshot.expires_on)
        if not verified:
            raise WorkflowError('Chưa xác minh được gói Pro đang hoạt động và kỳ hiệu lực từ provider thử nghiệm.')

    def disable_renewal(self, account_id, subscription_id, *, approved_email=None):
        target, snapshot = self._read(account_id, subscription_id)
        if approved_email != target.email:
            raise WorkflowError('Cần phê duyệt đúng tài khoản cho hành động tắt tự gia hạn.')
        if snapshot.cancellation in CONFIRMED_CANCELLATIONS:
            with self.workspace.db.write() as session:
                account = get(session, Account, account_id)
                self._check_target(session, account, target)
                self._record(session, account, snapshot, SubscriptionSource.SANDBOX_PROVIDER)
                self._verify_if_ready(session, account, snapshot)
            return 'VERIFIED'
        if snapshot.status != SubscriptionStatus.ACTIVE or snapshot.renewal_status != RenewalStatus.ON:
            raise WorkflowError('Đọc lại trạng thái hủy của gói thử nghiệm này.')
        with self.workspace.db.write() as session:
            account = get(session, Account, account_id)
            self._check_target(session, account, target)
            if account.state != State.PRO_VERIFIED:
                raise WorkflowError('Yêu cầu thử nghiệm đã được ghi nhận hoặc gói chưa được xác minh.')
            proof = 'Đã phê duyệt yêu cầu tắt gia hạn thử nghiệm.'
            self.workspace._apply_subscription(session, account, State.CANCEL_PENDING, proof)
            self._record(session, account, replace(snapshot, cancellation=CancellationStatus.REQUESTED, cancellation_on=None,
                cancellation_timing=CancellationTiming.UNKNOWN, evidence=proof, observed_at=utc_now()),
                SubscriptionSource.SANDBOX_PROVIDER)
            key = f'cancel-{account.profile_key}-{subscription_id}'
        try:
            self.provider.disable_renewal(subscription_id, key)
        except Exception:
            with self.workspace.db.write() as session:
                account = get(session, Account, account_id)
                if account.state == State.CANCEL_PENDING:
                    self.workspace._apply_subscription(session, account, State.CANCEL_UNKNOWN,
                                                      'Chưa xác định được kết quả yêu cầu thử nghiệm.')
            return 'UNKNOWN'
        return 'PENDING'

    def _verify_if_ready(self, session, account, snapshot):
        end = snapshot.expires_on or snapshot.cancellation_on
        if (account.state in AWAITING_CANCELLATION | {State.PRO_VERIFIED} and end
                and account.activated_on and end >= account.activated_on):
            self.workspace._apply_subscription(session, account, State.CANCEL_VERIFIED,
                                              snapshot.evidence, expires=end)

    def verify_cancellation(self, account_id, subscription_id):
        target, snapshot = self._read(account_id, subscription_id)
        with self.workspace.db.write() as session:
            account = get(session, Account, account_id)
            self._check_target(session, account, target)
            self._record(session, account, snapshot, SubscriptionSource.SANDBOX_PROVIDER)
            if snapshot.cancellation in CONFIRMED_CANCELLATIONS:
                self._verify_if_ready(session, account, snapshot)
        if snapshot.cancellation not in CONFIRMED_CANCELLATIONS:
            raise WorkflowError('Provider thử nghiệm chưa xác nhận lịch hủy hoặc gói đã kết thúc.')
