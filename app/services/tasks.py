from datetime import datetime
from uuid import uuid4

from sqlalchemy import func, insert, select, update

from app.core.security import redact
from app.models import Account, InspectionRecord, TaskRecord, utc_now
from app.services.workspace import log
from app.providers.inspection_provider import VerificationRequired


WAITING = ('QUEUED', 'PAUSED')
TERMINAL = ('SUCCESS', 'FAILED', 'CANCELLED', 'MANUAL_REVIEW', 'UNKNOWN',
            'VERIFICATION_REQUIRED', 'PROVIDER_UNAVAILABLE')


class TaskStore:
    def __init__(self, workspace):
        self.db = workspace.db

    def recover(self):
        with self.db.write() as session:
            interrupted = session.execute(update(TaskRecord).where(TaskRecord.status == 'RUNNING').values(
                status='UNKNOWN', detail='Phiên trước kết thúc khi tác vụ đang chạy.', updated_at=utc_now())).rowcount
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

    def finished(self, identifier, account_id, worker_id, status, detail, inspection=None):
        detail = redact(detail)
        with self.db.write() as session:
            task = session.get(TaskRecord, identifier)
            account = session.get(Account, account_id)
            if status == 'SUCCESS' and task.kind in {'CHECK_OFFER', 'CHECK_CHECKOUT'} and account and not account.demo and inspection is None:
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
                    if (inspection.checkout_read_status == 'ACCESS_DENIED' and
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
                        checkout_read_status=inspection.checkout_read_status, checkout_reason=inspection.checkout_reason))
            task.status, task.detail, task.updated_at = status, detail, utc_now()
            log(session, 'Tác vụ', detail, 'INFO' if status == 'SUCCESS' else 'WARNING',
                account_id=account_id, worker_id=worker_id, task_id=identifier)
        return status

    def history(self, account_id, limit=30):
        with self.db.read() as session:
            return list(session.scalars(select(TaskRecord).where(TaskRecord.account_id == account_id)
                                        .order_by(TaskRecord.updated_at.desc(), TaskRecord.id.desc()).limit(limit)))
