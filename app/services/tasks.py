from collections import Counter
from datetime import datetime
from dataclasses import asdict
from time import monotonic
from uuid import uuid4

from sqlalchemy import func, insert, select, update

from app.core.security import redact
from app.models import Account, InspectionRecord, TaskRecord, utc_now
from app.services.workspace import log
from app.services.payment_reconciliation import PaymentReconciliation
from app.services.subscription_engine import SubscriptionEngine
from app.core.state_machine import WorkflowError
from app.providers.inspection_provider import VerificationRequired


WAITING = ('QUEUED', 'PAUSED')
TERMINAL = ('SUCCESS', 'FAILED', 'CANCELLED', 'MANUAL_REVIEW', 'UNKNOWN',
            'VERIFICATION_REQUIRED', 'PROVIDER_UNAVAILABLE', 'NEEDS_LOGIN')


class TaskStore:
    def __init__(self, workspace):
        self.workspace = workspace
        self.db = workspace.db

    def recover(self):
        with self.db.write() as session:
            interrupted = session.execute(update(TaskRecord).where(TaskRecord.status == 'RUNNING').values(
                status='UNKNOWN', detail='Phiên trước kết thúc khi tác vụ đang chạy.',
                failure_stage=TaskRecord.stage, updated_at=utc_now())).rowcount
            waiting = session.scalar(select(func.count()).select_from(TaskRecord).where(TaskRecord.status.in_(WAITING)))
            if interrupted:
                log(session, 'Khôi phục', f'{interrupted} tác vụ bị gián đoạn cần kiểm tra.', 'WARNING')
            return interrupted, waiting

    def prepare(self, identifiers, kind, recover=False):
        with self.db.write() as session:
            if recover:
                rows = list(session.execute(select(TaskRecord.id, TaskRecord.account_id, TaskRecord.kind)
                                            .where(TaskRecord.status.in_(WAITING))
                                            .order_by(TaskRecord.created_at, TaskRecord.id)))
                session.execute(update(TaskRecord).where(TaskRecord.status == 'PAUSED').values(status='QUEUED'))
                return rows
            batch = str(uuid4())
            now = utc_now()
            rows = []
            for offset in range(0, len(identifiers), 400):
                wanted = identifiers[offset:offset + 400]
                active = set(session.scalars(select(Account.id).where(Account.id.in_(wanted), Account.archived.is_(False))))
                pending = set(session.scalars(select(TaskRecord.account_id).where(
                    TaskRecord.account_id.in_(wanted), TaskRecord.status.in_((*WAITING, 'RUNNING')))))
                rows.extend((str(uuid4()), identifier, kind) for identifier in wanted if identifier in active - pending)
            if rows:
                session.execute(insert(TaskRecord), [
                    dict(id=identifier, batch=batch, account_id=account, kind=operation,
                         status='QUEUED', created_at=now, updated_at=now)
                    for identifier, account, operation in rows
                ])
                log(session, 'Tác vụ', f'Đã xếp {len(rows)} tác vụ {kind}.')
            return rows

    def state_for(self, identifiers):
        counts = {}
        with self.db.read() as session:
            for offset in range(0, len(identifiers), 400):
                result = session.execute(select(TaskRecord.status, func.count()).where(
                    TaskRecord.id.in_(identifiers[offset:offset + 400])).group_by(TaskRecord.status))
                for status, count in result:
                    counts[status] = counts.get(status, 0) + count
        return counts

    def pending_count(self):
        with self.db.read() as session:
            return session.scalar(select(func.count()).select_from(TaskRecord).where(TaskRecord.status.in_(WAITING)))

    def set_waiting(self, identifiers, new_status):
        with self.db.write() as session:
            for offset in range(0, len(identifiers), 400):
                session.execute(update(TaskRecord).where(TaskRecord.id.in_(identifiers[offset:offset + 400]),
                                                        TaskRecord.status.in_(WAITING)).values(
                    status=new_status, updated_at=utc_now()))

    def started(self, identifier, worker_id, attempts):
        with self.db.write() as session:
            session.execute(update(TaskRecord).where(TaskRecord.id == identifier).values(
                status='RUNNING', worker_id=worker_id, attempts=attempts, updated_at=utc_now()))

    def progress(self, identifier, account_id, worker_id, stage, *, outcome='RUNNING',
                 elapsed_ms=0, session_state=None, browser=None):
        with self.db.write() as session:
            task = session.get(TaskRecord, identifier)
            task.stage, task.stage_elapsed_ms, task.updated_at = stage, elapsed_ms, utc_now()
            task.detail = f'{stage} · {outcome} · {elapsed_ms} ms'
            account = session.get(Account, account_id)
            if session_state:
                account.session_state = session_state
                if stage in {'SESSION_CHECKED', 'IDENTITY_CHECKED'}:
                    account.session_checked_at = utc_now()
            if browser in {'msedge', 'chrome'}:
                account.session_browser = browser
            log(session, 'Inspection stage', task.detail, account_id=account_id,
                worker_id=worker_id, task_id=identifier)

    def abandon_running(self, identifiers):
        with self.db.write() as session:
            session.execute(update(TaskRecord).where(TaskRecord.id.in_(identifiers),
                TaskRecord.status == 'RUNNING').values(status='UNKNOWN', detail='WORKER_ABORTED',
                                                       failure_stage=TaskRecord.stage, updated_at=utc_now()))

    def finished(self, identifier, account_id, worker_id, status, detail, inspection=None, *, failure_stage=''):
        save_started = monotonic()
        detail = redact(detail)
        with self.db.write() as session:
            task = session.get(TaskRecord, identifier)
            account = session.get(Account, account_id)
            if status == 'SUCCESS' and task.kind in {'CHECK_OFFER', 'CHECK_CHECKOUT', 'SETUP_SESSION'} and account and not account.demo and inspection is None:
                status, detail = 'FAILED', 'Tác vụ chưa trả về kết quả đọc dữ liệu.'
            if status == 'SUCCESS' and inspection is not None:
                try:
                    if account is None:
                        raise ValueError('Account removed')
                    inspection = inspection.checked(account.email, expected_uid=account.capcut_uid)
                except (ValueError, VerificationRequired):
                    status, detail = 'VERIFICATION_REQUIRED', 'Dữ liệu đọc không khớp tài khoản tại thời điểm lưu.'
            if status == 'SUCCESS' and inspection is not None:
                if not account or account.archived or account.demo or account.email != inspection.email:
                    status, detail = 'VERIFICATION_REQUIRED', 'Tài khoản đã thay đổi trước khi lưu dữ liệu đọc.'
                elif account.capcut_uid and inspection.account_uid and account.capcut_uid != inspection.account_uid:
                    status, detail = 'VERIFICATION_REQUIRED', 'ID tài khoản CapCut không khớp hồ sơ đã liên kết.'
                else:
                    if (inspection.checkout_read_status in {'ACCESS_DENIED', 'CHECKOUT_RESTRICTED'} and
                            inspection.checkout_reason == 'CAPCUT_ACCOUNT_SECURITY_RESTRICTION'):
                        account.checkout_access_status = 'RESTRICTED'
                        account.checkout_access_reason = inspection.checkout_reason
                    if inspection.account_uid and not account.capcut_uid and inspection.identity_level == 'EXACT':
                        account.capcut_uid = inspection.account_uid
                    session.add(InspectionRecord(
                        account_id=account_id, task_id=identifier, membership=inspection.membership, plan=inspection.plan.strip(),
                        promotion=inspection.promotion, platform=inspection.platform, source=inspection.source.strip(),
                        currency=inspection.currency, period=inspection.period, original_price=inspection.original_price,
                        offer_price=inspection.offer_price, renewal_price=inspection.renewal_price,
                        renewal_status=inspection.renewal_status, session_status=inspection.session_status,
                        identity_level=inspection.identity_level, observed_identity=inspection.observed_identity,
                        observed_name=inspection.observed_name, account_uid=inspection.account_uid,
                        price_scope=inspection.price_scope, expires_on=inspection.expires_on, terms=inspection.terms,
                        purchase_price=inspection.purchase_price, completeness=inspection.completeness,
                        started_on=inspection.started_on, renewal_on=inspection.renewal_on,
                        purchase_platform=inspection.purchase_platform, cancellation_status=inspection.cancellation_status,
                        subscription_source=inspection.subscription_source,
                        subscription_state=inspection.subscription_state,
                        subscription_read_status=inspection.subscription_read_status,
                        checkout_read_status=inspection.checkout_read_status, checkout_reason=inspection.checkout_reason,
                        checkout_details=asdict(inspection.checkout_quote) if inspection.checkout_quote else None))
                    if (inspection.identity_level == 'EXACT' and account.capcut_uid
                            and account.capcut_uid == inspection.account_uid):
                        reconciliation = PaymentReconciliation(self.workspace)
                        receipts = dict.fromkeys(inspection.billing_receipts)
                        references = Counter(reference for reference, _ in receipts if reference)
                        for reference, receipt in receipts:
                            try:
                                if references[reference] > 1:
                                    raise WorkflowError('Biên nhận CapCut trùng tham chiếu.')
                                with session.begin_nested():
                                    reconciliation.record_live_observation(session, account, reference, receipt)
                            except WorkflowError:
                                log(session, 'Thanh toán', 'Biên nhận CapCut mâu thuẫn với lịch sử. Cần đối soát thủ công.',
                                    'WARNING', account_id=account.id, task_id=identifier)
                    if inspection.subscription_observation is not None:
                        try:
                            with session.begin_nested():
                                SubscriptionEngine(self.workspace).record_live_observation(session, account, inspection)
                        except WorkflowError:
                            log(session, 'Gói đăng ký', 'Quan sát gói mâu thuẫn với lịch sử đã lưu.',
                                'WARNING', account_id=account.id, task_id=identifier)
                    account.session_state, account.session_checked_at = 'SESSION_VALID', utc_now()
            if account and not account.demo and status != 'SUCCESS':
                reason = detail.split(' · ', 1)[0]
                states = {'PROFILE_NOT_CREATED': 'PROFILE_NOT_CREATED', 'NEEDS_LOGIN': 'NOT_AUTHENTICATED',
                          'NO_AUTH_SOURCE': 'NO_AUTH_SOURCE', 'INVALID_CREDENTIALS': 'INVALID_CREDENTIALS',
                          'PROFILE_BUSY': 'PROFILE_BUSY', 'SECURITY': 'IDENTITY_MISMATCH',
                          'CAPTCHA': 'CAPTCHA_REQUIRED', 'MFA': 'MFA_REQUIRED',
                          'OTP_REQUIRED': 'OTP_REQUIRED',
                          'HTTP_403': 'ACCESS_RESTRICTED', 'HTTP_429': 'ACCESS_RESTRICTED',
                          'ACCESS_DENIED': 'ACCESS_RESTRICTED', 'EXPIRED': 'SESSION_EXPIRED'}
                if reason != 'CHECKOUT_RESTRICTED':
                    fallback = 'TECHNICAL_ERROR' if status == 'FAILED' else 'SESSION_UNKNOWN'
                    account.session_state = states.get(reason, fallback)
                    account.session_checked_at = utc_now()
            if status == 'SUCCESS' and inspection is not None:
                task.stage, task.stage_elapsed_ms = 'DATA_SAVED', int((monotonic() - save_started) * 1000)
                log(session, 'Inspection stage', f'DATA_SAVED · OK · {task.stage_elapsed_ms} ms',
                    account_id=account_id, worker_id=worker_id, task_id=identifier)
            task.status, task.detail, task.updated_at = status, detail, utc_now()
            task.failure_stage = failure_stage if status != 'SUCCESS' else ''
            log(session, 'Tác vụ', detail, 'INFO' if status == 'SUCCESS' else 'WARNING',
                account_id=account_id, worker_id=worker_id, task_id=identifier)
        return status

    def history(self, account_id, limit=30):
        with self.db.read() as session:
            return list(session.scalars(select(TaskRecord).where(TaskRecord.account_id == account_id)
                                        .order_by(TaskRecord.updated_at.desc(), TaskRecord.id.desc()).limit(limit)))
