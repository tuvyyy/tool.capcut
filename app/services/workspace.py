from datetime import timedelta
from uuid import uuid4

from sqlalchemy import exists, func, insert, or_, select

from app.core.budget_manager import RESERVED, authorize, budget_lock, local_day, totals
from app.core.offer_check import OBSERVED_OFFERS, OfferCheckStatus, account_offer_status, offer_payment_block
from app.core.quote import FOREIGN_QUOTE, OBSERVED_PRICE_SCOPES, PERIODS, VND, LiveCheckoutQuote, currency_code, inspection_amounts
from app.core.security import normalize_email, redact, required_evidence, safe_text
from app.core.state_machine import OfferState, Platform, State, VERIFIED_CANCELLATION, WorkflowError, transition
from app.models import (Account, Activity, InspectionRecord, Payment, PaymentReview, RenewalReview, Settings,
                        SubscriptionObservation, TaskRecord, utc_now)
from app.providers.base_provider import OfferOrigin, OfferProvider, PaymentResult
from app.providers.billing_receipt import ReceiptSource
from app.providers.subscription_provider import CancellationStatus, SubscriptionSource
from app.services.payment_reconciliation import LIVE_CHECKOUT_PREFIX, UNRESOLVED_PAYMENTS, record_receipt


LIVE_CHECKOUT_TOTAL = 22_000
LIVE_CHECKOUT_REQUIRED = 'Cần đọc báo giá cuối CHECKOUT_FINAL trên đúng hồ sơ trước khi thanh toán.'


def live_checkout_quote(account, read):
    if account.checkout_access_status == 'RESTRICTED':
        raise WorkflowError('CHECKOUT_RESTRICTED · Tài khoản đang bị CapCut hạn chế checkout.')
    if account.platform != Platform.WEB:
        raise WorkflowError('Thanh toán Live cần báo giá cuối được xác minh trên CapCut Web.')
    now = utc_now()
    if read is not None:
        if getattr(read, 'is_stale', False) or not now - timedelta(minutes=5) <= read.checked_at <= now:
            raise WorkflowError('Báo giá checkout đã cũ. Hãy chạy lại Đọc checkout Live.')
        if read.checkout_reason == 'IDENTITY_NOT_VERIFIED_FOR_CHECKOUT':
            raise WorkflowError('Chưa xác minh email đầy đủ và UID CapCut để đọc checkout.')
    if not read or read.price_scope != 'CHECKOUT_FINAL' or read.checkout_read_status != 'PASS' or not read.checkout_details:
        raise WorkflowError(LIVE_CHECKOUT_REQUIRED)
    if (read.session_status != 'VALID' or read.identity_level != 'EXACT' or read.observed_identity != account.email
            or not account.capcut_uid or read.account_uid != account.capcut_uid):
        raise WorkflowError('Danh tính trong báo giá checkout không khớp hồ sơ CapCut đã liên kết.')
    quote = LiveCheckoutQuote(**read.checkout_details).checked()
    if quote.currency != VND or quote.currency != account.offer_currency:
        raise WorkflowError(FOREIGN_QUOTE)
    if quote.total != LIVE_CHECKOUT_TOTAL:
        total = f'{quote.total:,}'.replace(',', '.')
        raise WorkflowError(f'Tổng kỳ đầu tại checkout là {total} VND. Chỉ chấp nhận đúng 22.000 VND.')
    if (quote.plan != account.plan or quote.period != account.offer_billing_period
            or quote.renewal is None or quote.renewal != account.renewal_price):
        raise WorkflowError('Gói, chu kỳ hoặc giá gia hạn tại checkout chưa khớp ưu đãi đã đối chiếu.')
    return quote


def log(session, category, message, level='INFO', *, account_id=None, worker_id=None, task_id=None):
    session.add(Activity(category=category, message=redact(message), level=level, account_id=account_id,
                         worker_id=worker_id, task_id=task_id))


def get(session, model, identifier):
    obj = session.get(model, identifier)
    if obj is None:
        raise WorkflowError('Không tìm thấy dữ liệu đã chọn.')
    return obj


def validate_money(value):
    if type(value) is not int or not 0 <= value <= 1_000_000_000:
        raise WorkflowError('Số tiền phải là số nguyên từ 0 đến 1.000.000.000 VND.')
    return value


class Workspace:
    def __init__(self, database, demo=None):
        self.db = database
        self.demo = demo
        self.session_token = str(uuid4())

    def event(self, category, message, level='INFO', **metadata):
        with self.db.write() as session:
            log(session, category, message, level, **metadata)

    def accounts(self, demo, include_archived=False):
        with self.db.read() as session:
            query = select(Account).where(Account.demo == demo).order_by(Account.id)
            if not include_archived:
                query = query.where(Account.archived.is_(False))
            return list(session.scalars(query))

    def account(self, identifier):
        with self.db.read() as session:
            return get(session, Account, identifier)

    def account_by_email(self, email):
        normalized = normalize_email(email)
        with self.db.read() as session:
            return session.scalars(select(Account).where(Account.email == normalized)).first()

    def account_emails(self):
        with self.db.read() as session:
            return dict(session.execute(select(Account.email, Account.archived)).all())

    def payment_history(self, identifier):
        with self.db.read() as session:
            return list(session.scalars(select(Payment).where(Payment.account_id == identifier).order_by(Payment.id.desc())))

    def latest_payments(self, demo):
        with self.db.read() as session:
            latest = select(func.max(Payment.id).label('id')).where(
                Payment.demo == demo, Payment.status != 'REMOVED').group_by(Payment.account_id).subquery()
            return {p.account_id: p for p in session.scalars(select(Payment).join(latest, latest.c.id == Payment.id))}

    def latest_tasks(self):
        with self.db.read() as session:
            phase = func.coalesce(func.nullif(TaskRecord.failure_stage, ''), TaskRecord.stage).label('stage')
            ranked = select(TaskRecord.account_id, TaskRecord.status, TaskRecord.kind, phase, func.row_number().over(
                partition_by=TaskRecord.account_id, order_by=(TaskRecord.updated_at.desc(), TaskRecord.id.desc())
            ).label('rank')).subquery()
            result = session.execute(select(ranked.c.account_id, ranked.c.status, ranked.c.kind, ranked.c.stage).where(ranked.c.rank == 1))
            return {identifier: (state, kind, stage) for identifier, state, kind, stage in result}

    def latest_inspections(self):
        with self.db.read() as session:
            latest = select(func.max(InspectionRecord.id).label('id')).group_by(InspectionRecord.account_id).subquery()
            rows = list(session.scalars(select(InspectionRecord).join(latest, latest.c.id == InspectionRecord.id)))
            priced_latest = select(func.max(InspectionRecord.id).label('id')).where(
                InspectionRecord.price_scope.in_(OBSERVED_PRICE_SCOPES),
                or_(InspectionRecord.purchase_price.is_not(None), InspectionRecord.offer_price.is_not(None)),
            ).group_by(InspectionRecord.account_id).subquery()
            priced_map = {
                rec.account_id: rec
                for rec in session.scalars(select(InspectionRecord).join(priced_latest, priced_latest.c.id == InspectionRecord.id))
            }
            ranked = select(TaskRecord.id, TaskRecord.account_id, TaskRecord.status, TaskRecord.detail,
                            func.row_number().over(partition_by=TaskRecord.account_id,
                                order_by=(TaskRecord.created_at.desc(), TaskRecord.id.desc())).label('rank')
                            ).where(TaskRecord.kind.in_({'CHECK_OFFER', 'CHECK_CHECKOUT', 'SETUP_SESSION'})).subquery()
            attempts = {row.account_id: row for row in session.execute(select(ranked).where(ranked.c.rank == 1))}
            for record in rows:
                attempt = attempts.get(record.account_id)
                record.is_stale = bool(attempt and (attempt.id != record.task_id or attempt.status != 'SUCCESS'))
                record.latest_attempt_detail = attempt.detail if record.is_stale else ''
                has_fresh_price = inspection_amounts(record)[1] is not None
                previous = priced_map.get(record.account_id)
                record.last_priced = previous if (not has_fresh_price and previous and previous.id != record.id) else None
            return {record.account_id: record for record in rows}

    def set_auth_method(self, account_id, auth_method):
        if auth_method not in {'AUTO', 'EMAIL_PASSWORD', 'OWNER_INTERACTIVE'}:
            raise WorkflowError('Phương thức xác thực không hợp lệ.')
        with self.db.write() as session:
            account = get(session, Account, account_id)
            if account.demo or account.archived:
                raise WorkflowError('Chỉ thiết lập xác thực cho tài khoản Live đang hoạt động.')
            account.auth_method = auth_method
            log(session, 'Xác thực', f'Đã cập nhật phương thức xác thực: {auth_method}.', account_id=account.id)

    def record_checkout_restriction(self, account_id, observed_uid, evidence):
        """Record an identified account's restriction from an existing execution trace."""
        with self.db.write() as session:
            account = get(session, Account, account_id)
            if not observed_uid or observed_uid != account.capcut_uid:
                raise WorkflowError('Cần UID đã liên kết để ghi hạn chế checkout từ bằng chứng cũ.')
            account.checkout_access_status = 'RESTRICTED'
            account.checkout_access_reason = 'CAPCUT_ACCOUNT_SECURITY_RESTRICTION'
            log(session, 'Checkout access', required_evidence(evidence), 'WARNING', account_id=account_id)

    def activities(self, limit=250):
        with self.db.read() as session:
            return list(session.scalars(select(Activity).order_by(Activity.id.desc()).limit(limit)))

    def settings(self):
        with self.db.read() as session:
            return session.get(Settings, 1)

    def save_settings(self, daily, per_session, per_account, count, workers, expiry, theme):
        for value in (daily, per_session, per_account):
            validate_money(value)
        if not (0 <= count <= 1000 and 1 <= workers <= 12 and 1 <= expiry <= 90 and theme in {'Light', 'Dark'}):
            raise WorkflowError('Cấu hình nằm ngoài giới hạn cho phép.')
        with self.db.write() as session:
            settings = session.get(Settings, 1)
            settings.daily_budget, settings.session_budget, settings.account_limit = daily, per_session, per_account
            settings.transaction_limit, settings.worker_limit, settings.expiry_days = count, workers, expiry
            settings.theme = theme
            log(session, 'Cài đặt', 'Đã lưu cài đặt ứng dụng.')

    def save_session(self, daily, per_session, per_account, workers, tasks, timeout, browser_mode):
        for amount in (daily, per_session, per_account):
            validate_money(amount)
        if not (1 <= workers <= 12 and 1 <= tasks <= 10_000 and 1 <= timeout <= 180 and
                browser_mode in {'Visible', 'Background'}):
            raise WorkflowError('Cấu hình phiên nằm ngoài giới hạn cho phép.')
        with self.db.write() as session:
            obj = session.get(Settings, 1)
            obj.daily_budget, obj.session_budget, obj.account_limit = daily, per_session, per_account
            obj.worker_limit, obj.task_limit, obj.timeout_seconds, obj.browser_mode = workers, tasks, timeout, browser_mode
            log(session, 'Cài đặt', 'Đã lưu cấu hình phiên.')

    def save_advanced(self, count, expiry, theme):
        if not (0 <= count <= 1000 and 1 <= expiry <= 90 and theme in {'Light', 'Dark'}):
            raise WorkflowError('Cấu hình nâng cao không hợp lệ.')
        with self.db.write() as session:
            obj = session.get(Settings, 1)
            obj.transaction_limit, obj.expiry_days, obj.theme = count, expiry, theme
            log(session, 'Cài đặt', 'Đã lưu cấu hình nâng cao.')

    def emergency(self, enabled):
        with self.db.write() as session:
            settings = session.get(Settings, 1)
            settings.emergency = enabled
            log(session, 'Hàng đợi', 'Đã bật dừng khẩn cấp.' if enabled else 'Đã gỡ dừng khẩn cấp.', 'WARNING')

    def add_accounts(self, rows, demo=False):
        if self.demo is not None and self.demo != demo:
            raise WorkflowError('Chọn đúng không gian dữ liệu trước khi nhập.')
        added, duplicates, invalid = 0, 0, 0
        with self.db.write() as session:
            existing = set(session.scalars(select(Account.email)))
            records = []
            for row in rows:
                try:
                    raw_email, raw_notes, *extra = row
                    email, notes = normalize_email(raw_email), safe_text(raw_notes)
                    tags = safe_text(extra[0], 160) if extra else ''
                    auth_method = extra[1] if len(extra) > 1 and extra[1] else 'AUTO'
                    if auth_method not in {'AUTO', 'EMAIL_PASSWORD', 'OWNER_INTERACTIVE'}:
                        raise WorkflowError('Phương thức xác thực không hợp lệ.')
                    if demo != email.endswith('@demo.example'):
                        raise WorkflowError('Miền demo.example dành cho dữ liệu mẫu.')
                except WorkflowError:
                    invalid += 1
                    continue
                if email in existing:
                    duplicates += 1
                    continue
                records.append(dict(email=email, notes=notes, tags=tags, demo=demo,
                                    auth_method='AUTO' if demo else auth_method))
                existing.add(email)
                added += 1
            if records:
                session.execute(insert(Account), records)
            log(session, 'Tài khoản', f'Đã thêm {added} · Trùng {duplicates} · Không hợp lệ {invalid}.')
        return added, duplicates, invalid

    def update_accounts(self, identifiers, status=None, notes=None, tags=None):
        if status is not None and status not in {'ACTIVE', 'INACTIVE', 'REVIEW'}:
            raise WorkflowError('Trạng thái tài khoản không hợp lệ.')
        notes = safe_text(notes) if notes is not None else None
        tags = safe_text(tags, 160) if tags is not None else None
        with self.db.write() as session:
            accounts = self._bulk_accounts(session, identifiers)
            for account in accounts:
                if status is not None:
                    account.status = status
                if notes is not None:
                    account.notes = notes
                if tags is not None:
                    account.tags = tags
            log(session, 'Tài khoản', f'Đã cập nhật {len(accounts)} tài khoản.')

    @staticmethod
    def _bulk_accounts(session, identifiers):
        identifiers = list(dict.fromkeys(identifiers))
        accounts = []
        for offset in range(0, len(identifiers), 500):
            accounts.extend(session.scalars(select(Account).where(Account.id.in_(identifiers[offset:offset + 500]))))
        if len(accounts) != len(identifiers):
            raise WorkflowError('Một số tài khoản đã thay đổi. Hãy làm mới lựa chọn.')
        return accounts

    def archive_accounts(self, identifiers, archived=True):
        with self.db.write() as session:
            accounts = self._bulk_accounts(session, identifiers)
            if archived:
                for account in accounts:
                    if account.state in {State.PAYMENT_PENDING, State.PAYMENT_UNKNOWN, State.MANUAL_REVIEW,
                                         State.PAID, State.PRO_VERIFIED, State.PRO_NOT_VERIFIED, State.CANCEL_PENDING,
                                         State.CANCEL_FAILED, State.CANCEL_UNKNOWN}:
                        raise WorkflowError('Hãy đối soát thanh toán và xử lý gia hạn trước khi lưu trữ tài khoản.')
                for offset in range(0, len(accounts), 500):
                    batch = [a.id for a in accounts[offset:offset + 500]]
                    pending = session.scalar(select(TaskRecord.id).where(
                        TaskRecord.account_id.in_(batch), TaskRecord.status.in_(('QUEUED', 'PAUSED', 'RUNNING'))).limit(1))
                    queued = session.scalar(select(Payment.id).where(Payment.account_id.in_(batch), Payment.status == 'QUEUED').limit(1))
                    if pending or queued:
                        raise WorkflowError('Dừng tác vụ và bỏ giao dịch đang chờ trước khi lưu trữ.')
            for account in accounts:
                account.archived = archived
            log(session, 'Tài khoản', f'{"Đã lưu trữ" if archived else "Đã khôi phục"} {len(accounts)} tài khoản.')

    def audit_account(self, identifier):
        with self.db.write() as session:
            account = get(session, Account, identifier)
            if account.archived:
                raise WorkflowError('Tài khoản đang lưu trữ.')
            normalize_email(account.email)
            if account.expires_on and account.activated_on and account.expires_on < account.activated_on:
                raise WorkflowError('Ngày hết hạn trước ngày kích hoạt.')
            if account.offer_state == OfferState.OFFER_AVAILABLE and account.offer_expires_on and account.offer_expires_on < local_day():
                raise WorkflowError('Ưu đãi đã hết hạn.')
            account.checked_at = utc_now()
        return 'Đã kiểm tra dữ liệu cục bộ.'

    def apply_offer(self, account_id, offer, origin=None, observed_for=None, *,
                    finding=None, renewal_managed=False, verify_identity=None):
        plan, source = safe_text(offer.plan, 60), required_evidence(offer.source)
        state, platform = OfferState(offer.state), Platform(offer.platform)
        currency, terms = currency_code(offer.currency), safe_text(offer.terms)
        if offer.billing_period not in PERIODS:
            raise WorkflowError('Chu kỳ thanh toán không hợp lệ.')
        for price in (offer.original_price, offer.price, offer.renewal_price):
            if price is not None and currency == VND:
                validate_money(price)
            elif price is not None and (type(price) is not int or not 0 <= price <= 9_999_999_999_999):
                raise WorkflowError('Giá ngoại tệ nằm ngoài khoảng được hỗ trợ.')
        if offer.state == OfferState.OFFER_AVAILABLE:
            if not plan or None in (offer.price, offer.renewal_price):
                raise WorkflowError('Cần tên gói, giá ưu đãi và giá gia hạn.')
            if origin == OfferOrigin.ASSISTED and offer.billing_period == 'UNKNOWN':
                raise WorkflowError('Chọn chu kỳ thanh toán hiển thị trên nền tảng mua.')
            if offer.original_price is not None and offer.price > offer.original_price:
                raise WorkflowError('Giá ưu đãi cao hơn giá gốc.')
        if finding is not None:
            observed_pro = finding == OfferCheckStatus.NO_OFFER_FOUND and state == OfferState.ALREADY_PRO
            if ((OBSERVED_OFFERS.get(finding) != state and not observed_pro) or
                    origin != OfferOrigin.ASSISTED or verify_identity is None):
                raise WorkflowError('Cần kết quả quan sát và phiên CapCut đã đối chiếu.')
            if not plan or offer.billing_period not in {'MONTHLY', 'YEARLY'}:
                raise WorkflowError('Chọn gói và chu kỳ Monthly hoặc Yearly đã quan sát.')
        with self.db.write() as session:
            account = get(session, Account, account_id)
            expected_origin = OfferOrigin.SIMULATION if account.demo else OfferOrigin.ASSISTED
            if account.archived or (observed_for is not None and account.email != observed_for):
                raise WorkflowError('Tài khoản đã thay đổi hoặc đang lưu trữ.')
            if origin is not None and origin != expected_origin:
                raise WorkflowError('Nguồn ưu đãi không phù hợp với chế độ làm việc.')
            if finding is not None:
                self._check_offer_workflow(account)
                verify_identity(account)
                if account.offer_check_status != OfferCheckStatus.NEEDS_MANUAL_REVIEW:
                    raise WorkflowError('Mở bước Upgrade sau khi đối chiếu tài khoản rồi ghi kết quả quan sát.')
            fields = (state, plan, platform, offer.original_price, offer.price,
                      offer.renewal_price, offer.expires_on, currency, offer.billing_period, terms)
            previous = (account.offer_state, account.plan, account.platform, account.original_price,
                        account.offer_price, account.renewal_price, account.offer_expires_on,
                        account.offer_currency, account.offer_billing_period, account.offer_terms)
            if fields != previous or (finding is not None and account.offer_renewal_managed != renewal_managed):
                if account.state not in {State.PENDING, State.PAYMENT_FAILED}:
                    raise WorkflowError('Thông tin offer đã được ghi nhận trong giao dịch này.')
                account.offer_revision += 1
            (account.offer_state, account.plan, account.platform, account.original_price,
             account.offer_price, account.renewal_price, account.offer_expires_on, account.offer_currency,
             account.offer_billing_period, account.offer_terms) = fields
            account.offer_checked_at, account.offer_source = utc_now(), source
            account.offer_origin = expected_origin
            if finding is not None:
                account.offer_check_status = finding
                account.offer_check_status = account_offer_status(account)
                account.offer_renewal_managed = finding == OfferCheckStatus.OFFER_FOUND and bool(renewal_managed)
            elif not account.demo:
                account.offer_check_status = OfferCheckStatus.NOT_CHECKED
                account.offer_renewal_managed = False
            log(session, 'Ưu đãi', f'Đã ghi nhận {offer.state}.', account_id=account.id)

    @staticmethod
    def _check_offer_workflow(account):
        if account.demo or account.archived or account.state not in {State.PENDING, State.PAYMENT_FAILED}:
            raise WorkflowError('Bước kiểm tra ưu đãi cần tài khoản Live chưa có giao dịch đang xử lý.')

    def observe_offer_check(self, account_id, finding):
        if finding not in {OfferCheckStatus.PUBLIC_PRICE_ONLY, OfferCheckStatus.IDENTITY_UNVERIFIED,
                           OfferCheckStatus.IDENTITY_MISMATCH, OfferCheckStatus.NEEDS_MANUAL_REVIEW}:
            raise WorkflowError('Cần xác nhận quan sát trước khi ghi kết quả ưu đãi.')
        with self.db.write() as session:
            account = get(session, Account, account_id)
            self._check_offer_workflow(account)
            if account.offer_check_status != finding:
                account.offer_check_status = finding
                log(session, 'Ưu đãi', f'Kiểm tra giá · {finding}.', account_id=account_id)

    def refresh_offer(self, account_id, provider: OfferProvider, *, finding=None,
                      renewal_managed=False, verify_identity=None):
        with self.db.read() as session:
            account = get(session, Account, account_id)
            expected = OfferOrigin.SIMULATION if account.demo else OfferOrigin.ASSISTED
            if account.archived or getattr(provider, 'origin', None) != expected:
                raise WorkflowError('Nguồn ưu đãi không phù hợp với tài khoản.')
            if not account.demo and (finding is None or verify_identity is None):
                raise WorkflowError('Cần đối chiếu phiên và ghi kết quả từ Upgrade cho tài khoản Live.')
        self.apply_offer(account_id, provider.check(account.email), expected, observed_for=account.email, finding=finding,
                         renewal_managed=renewal_managed, verify_identity=verify_identity)

    @staticmethod
    def _check_offer(account):
        if account.archived or account.status != 'ACTIVE' or account.state not in {State.PENDING, State.PAYMENT_FAILED}:
            raise WorkflowError('Tài khoản chưa sẵn sàng để thanh toán.')
        if account.offer_state != OfferState.OFFER_AVAILABLE or account.offer_price is None:
            raise WorkflowError('Cần xác minh ưu đãi và giá trước khi thanh toán.')
        if account.offer_expires_on and account.offer_expires_on < local_day():
            raise WorkflowError('Ưu đãi đã hết hạn.')
        if account.offer_currency != VND:
            raise WorkflowError(FOREIGN_QUOTE)

    def enqueue(self, account_id):
        with self.db.write() as session:
            account = get(session, Account, account_id)
            return self._enqueue(session, account).id

    def _enqueue(self, session, account):
        if session.scalar(select(exists().where(Payment.account_id == account.id,
                                               Payment.status.in_(('QUEUED', *RESERVED))))):
            raise WorkflowError('Tài khoản đã có giao dịch trong hàng đợi hoặc lịch sử thanh toán.')
        self._check_offer(account)
        payment = Payment(account_id=account.id, demo=account.demo, amount=account.offer_price,
                          offer_revision=account.offer_revision, reference=str(uuid4()))
        session.add(payment)
        session.flush()
        log(session, 'Thanh toán', f'Đã đưa giao dịch #{payment.id} vào hàng đợi.', account_id=account.id)
        return payment

    def payments(self, demo):
        with self.db.read() as session:
            return list(session.execute(select(Payment, Account).join(Account)
                                        .where(Payment.demo == demo).order_by(Payment.id.desc())))

    def remove_queued(self, payment_id):
        with self.db.write() as session:
            payment = get(session, Payment, payment_id)
            if payment.status != 'QUEUED':
                raise WorkflowError('Chỉ có thể bỏ giao dịch chưa bắt đầu.')
            payment.status = 'REMOVED'
            log(session, 'Thanh toán', f'Đã bỏ giao dịch #{payment.id} khỏi hàng đợi.', account_id=payment.account_id)

    @staticmethod
    def _queue_block(session, demo):
        unresolved = session.scalar(select(Payment.id).where(
            Payment.demo == demo, Payment.status.in_(('PROCESSING', 'UNKNOWN'))).limit(1))
        if unresolved is not None:
            return f'Giao dịch #{unresolved} đang chờ đối soát.'
        unverified = session.scalar(Workspace._renewal_queue(demo).limit(1))
        if unverified:
            return f'{unverified} đã thanh toán và đang chờ xác minh tắt gia hạn.'
        return ''

    @staticmethod
    def _renewal_queue(demo):
        return select(Account.email).join(Payment).where(
            Payment.demo == demo, Payment.status == 'PAID',
            or_(Account.state.not_in(VERIFIED_CANCELLATION), Account.cancel_verified_at.is_(None),
                Account.cancel_evidence == '', Account.expires_on.is_(None), Account.renewal_status != 'OFF'))

    def queue_block(self, demo):
        with self.db.read() as session:
            return self._queue_block(session, demo)

    def begin_payment(self, payment_id, confirmed, manual, approved_amount=None, approved_revision=None):
        if not confirmed:
            raise WorkflowError('Cần xác nhận giao dịch.')
        with self.db.write() as session:
            payment = get(session, Payment, payment_id)
            account = get(session, Account, payment.account_id)
            return self._begin_payment(session, payment, account, manual, approved_amount, approved_revision)

    def begin_assisted_payment(self, account_id, observed_email, confirmed, approved_amount,
                               approved_renewal, approved_revision, queued_id=None, *, verify_identity=None,
                               checkout_inspection_id=None):
        if not confirmed:
            raise WorkflowError('Cần xác nhận giao dịch.')
        with self.db.write() as session:
            account = get(session, Account, account_id)
            if account.demo or normalize_email(observed_email) != account.email:
                raise WorkflowError('Email đã đối chiếu không khớp tài khoản Live.')
            if account.offer_origin != OfferOrigin.ASSISTED:
                raise WorkflowError('Ghi lại báo giá đã đối chiếu trong V4 trước khi giữ ngân sách.')
            if verify_identity is None:
                raise WorkflowError('Cần phiên CapCut đã đối chiếu trước khi giữ ngân sách.')
            verify_identity(account)
            block = offer_payment_block(account)
            if block:
                raise WorkflowError(block)
            if approved_revision != account.offer_revision:
                raise WorkflowError('Ưu đãi hoặc điều khoản đã thay đổi. Hãy xác nhận lại.')
            quote = self._approved_live_quote(session, account, checkout_inspection_id)
            if approved_amount != quote.total or approved_renewal != quote.renewal:
                raise WorkflowError('Giá trên nền tảng đã thay đổi. Ghi lại báo giá trước khi tiếp tục.')
            payment = self._enqueue(session, account) if queued_id is None else get(session, Payment, queued_id)
            if payment.account_id != account.id:
                raise WorkflowError('Giao dịch không thuộc tài khoản đã đối chiếu.')
            if quote.reference:
                reference = LIVE_CHECKOUT_PREFIX + quote.reference
                if session.scalar(select(Payment.id).where(Payment.checkout_session_id == reference)) is not None:
                    raise WorkflowError('Tham chiếu checkout đã được dùng. Kiểm tra lịch sử giao dịch.')
                payment.checkout_session_id = reference
            return self._begin_payment(session, payment, account, True, approved_amount, approved_revision,
                                       final_amount=quote.total)

    @staticmethod
    def _approved_live_quote(session, account, inspection_id):
        if inspection_id is None:
            raise WorkflowError(LIVE_CHECKOUT_REQUIRED)
        read = session.scalar(select(InspectionRecord).where(InspectionRecord.account_id == account.id)
                              .order_by(InspectionRecord.id.desc()).limit(1))
        task = session.scalar(select(TaskRecord).where(TaskRecord.account_id == account.id,
            TaskRecord.kind.in_({'CHECK_OFFER', 'CHECK_CHECKOUT', 'SETUP_SESSION'}))
            .order_by(TaskRecord.created_at.desc(), TaskRecord.id.desc()).limit(1))
        if (not read or read.id != inspection_id or not task or task.id != read.task_id or task.status != 'SUCCESS'
                or task.kind != 'CHECK_CHECKOUT'):
            raise WorkflowError('Báo giá checkout không còn là kết quả kiểm tra mới nhất. Hãy đọc lại.')
        return live_checkout_quote(account, read)

    def _begin_payment(self, session, payment, account, manual, approved_amount, approved_revision, *, final_amount=None):
        if not account.demo and account.checkout_access_status == 'RESTRICTED':
            raise WorkflowError('CHECKOUT_RESTRICTED · Tài khoản đang bị CapCut hạn chế checkout.')
        if payment.status != 'QUEUED' or manual == payment.demo:
            raise WorkflowError('Giao dịch không còn ở hàng đợi hoặc sai chế độ xử lý.')
        self._check_offer(account)
        if not account.demo and final_amount != LIVE_CHECKOUT_TOTAL:
            raise WorkflowError(LIVE_CHECKOUT_REQUIRED)
        if payment.offer_revision != account.offer_revision or payment.amount != account.offer_price:
            raise WorkflowError('Ưu đãi đã thay đổi. Bỏ mục này và thêm lại với giá mới.')
        if final_amount is not None:
            payment.amount = final_amount
        if ((approved_amount is not None and payment.amount != approved_amount) or
                (approved_revision is not None and payment.offer_revision != approved_revision)):
            raise WorkflowError('Giá đã thay đổi. Hãy xác nhận lại giao dịch.')
        reason = self._queue_block(session, payment.demo)
        if reason:
            raise WorkflowError(reason)
        self._reserve(session, payment, account)
        return payment

    def _reserve(self, session, payment, account):
        day = local_day()
        authorize(session, payment, self.session_token, day)
        transition(account, State.PAYMENT_PENDING)
        payment.status = 'PROCESSING'
        payment.budget_day, payment.session_token, payment.started_at = day, self.session_token, utc_now()
        session.add(PaymentReview(payment_id=payment.id, outcome='PROCESSING',
                                  evidence='Đã giữ ngân sách.', amount=payment.amount))
        log(session, 'Thanh toán', f'Đã giữ {payment.amount:,} VND cho giao dịch #{payment.id}.', account_id=account.id)

    def mock_payment(self, payment_id, confirmed, provider, approved_amount=None, approved_revision=None):
        payment = self.begin_payment(payment_id, confirmed, manual=False, approved_amount=approved_amount,
                                     approved_revision=approved_revision)
        try:
            result = provider.pay(payment.reference, payment.amount)
        except Exception:
            result = PaymentResult('UNKNOWN', 'Mô phỏng mất kết nối. Cần đối soát.')
        self.resolve_payment(payment.id, result)

    def resolve_assisted_payment(self, payment_id, result, observed_email):
        self._resolve_payment(payment_id, result, observed_email=normalize_email(observed_email))

    def resolve_payment(self, payment_id, result):
        self._resolve_payment(payment_id, result)

    def _resolve_payment(self, payment_id, result, observed_email=None):
        with self.db.write() as session:
            payment = get(session, Payment, payment_id)
            account = get(session, Account, payment.account_id)
            self._apply_payment_result(session, payment, account, result, observed_email)

    def _apply_payment_result(self, session, payment, account, result, observed_email=None):
        targets = {'PAID': State.PAID, 'FAILED': State.PAYMENT_FAILED, 'UNKNOWN': State.PAYMENT_UNKNOWN,
                   'REVIEW': State.MANUAL_REVIEW}
        if result.outcome not in targets:
            raise WorkflowError('Kết quả thanh toán không hợp lệ.')
        evidence = required_evidence(result.evidence)
        actual = validate_money(result.amount) if result.outcome == 'PAID' else None
        if payment.status not in UNRESOLVED_PAYMENTS:
            raise WorkflowError('Giao dịch đã được đối soát hoặc chưa bắt đầu.')
        if observed_email is not None and (account.demo or observed_email != account.email):
            raise WorkflowError('Email đã đối chiếu không khớp tài khoản Live.')
        if result.receipt_id:
            other = session.scalar(select(Payment.id).where(Payment.receipt_id == result.receipt_id,
                                                            Payment.id != payment.id))
            if other is not None:
                raise WorkflowError('Biên nhận đã được dùng cho giao dịch khác.')
            payment.receipt_id = result.receipt_id
            payment.subscription_id = result.subscription_id
        if result.receipt:
            receipt = result.receipt.checked()
            if (not account.demo or not payment.checkout_session_id or receipt.status != result.outcome
                    or (receipt.invoice_id or receipt.transaction_id) != result.receipt_id
                    or receipt.subscription_id != result.subscription_id or receipt.amount_minor != actual
                    or actual != payment.amount or receipt.currency != account.offer_currency
                    or receipt.plan != account.plan or receipt.platform != account.platform):
                raise WorkflowError('Chi tiết biên nhận không khớp kết quả checkout thử nghiệm.')
            record_receipt(session, account, receipt, payment.id, source=ReceiptSource.PROVIDER_VERIFIED)
        if result.outcome == 'UNKNOWN' and payment.status == 'UNKNOWN' and payment.evidence == evidence:
            return
        target = targets[result.outcome]
        if account.state != target and not (target == State.PAYMENT_UNKNOWN and account.state == State.MANUAL_REVIEW):
            transition(account, target)
        payment.status = 'UNKNOWN' if result.outcome == 'REVIEW' else result.outcome
        payment.evidence, payment.actual_amount, payment.reconciled_at = evidence, actual, utc_now()
        session.add(PaymentReview(payment_id=payment.id, outcome=result.outcome, evidence=evidence, amount=actual))
        summary = f'Giao dịch #{payment.id} · {result.outcome}.'
        if actual is not None and actual != payment.amount:
            summary += ' Số tiền đối soát khác giá đã giữ.'
        log(session, 'Thanh toán', summary, 'INFO' if result.outcome == 'PAID' and actual == payment.amount else 'WARNING',
            account_id=account.id)

    def recover(self):
        with self.db.write() as session:
            unfinished = session.scalars(select(Account).where(
                Account.demo.is_(False), Account.offer_check_status.in_((
                    OfferCheckStatus.IDENTITY_UNVERIFIED, OfferCheckStatus.IDENTITY_MISMATCH, OfferCheckStatus.PUBLIC_PRICE_ONLY))))
            for account in unfinished:
                account.offer_check_status = OfferCheckStatus.NEEDS_MANUAL_REVIEW
                log(session, 'Khôi phục', 'Kiểm tra ưu đãi cần đối chiếu lại sau khi mở ứng dụng.', account_id=account.id)
            processing = list(session.scalars(select(Payment).where(Payment.status == 'PROCESSING')))
            for payment in processing:
                account = get(session, Account, payment.account_id)
                transition(account, State.PAYMENT_UNKNOWN)
                payment.status = 'UNKNOWN'
                payment.evidence = 'Phiên trước kết thúc khi giao dịch còn đang xử lý.'
                session.add(PaymentReview(payment_id=payment.id, outcome='UNKNOWN', evidence=payment.evidence))
                log(session, 'Khôi phục', f'Giao dịch #{payment.id} cần đối soát.', 'WARNING', account_id=payment.account_id)
            cancelling = session.scalars(select(Account).where(Account.demo.is_(True), Account.archived.is_(False),
                Account.state == State.CANCEL_PENDING,
                exists().where(SubscriptionObservation.account_id == Account.id,
                               SubscriptionObservation.source == SubscriptionSource.SANDBOX_PROVIDER,
                               SubscriptionObservation.cancellation == CancellationStatus.REQUESTED)))
            for account in cancelling:
                self._apply_subscription(session, account, State.CANCEL_UNKNOWN,
                                         'Phiên trước kết thúc khi yêu cầu thử nghiệm còn chờ xác minh.')
            return len(processing)

    def subscription(self, account_id, target, evidence='', activated=None, expires=None):
        with self.db.write() as session:
            account = get(session, Account, account_id)
            self._apply_subscription(session, account, target, evidence, activated, expires)

    def _apply_subscription(self, session, account, target, evidence='', activated=None, expires=None):
        valid = {State.PRO_VERIFIED, State.PRO_NOT_VERIFIED, State.CANCEL_PENDING, State.CANCEL_VERIFIED,
                 State.CANCEL_FAILED, State.CANCEL_UNKNOWN, State.COMPLETED}
        if target not in valid:
            raise WorkflowError('Trạng thái gói đăng ký không hợp lệ.')
        if account.archived:
            raise WorkflowError('Tài khoản đang lưu trữ.')
        if target == State.PRO_VERIFIED:
            if not activated or not expires or activated > local_day() or expires < activated:
                raise WorkflowError('Cần ngày kích hoạt và ngày hết hạn hợp lệ.')
            account.activated_on, account.expires_on = activated, expires
        if target == State.CANCEL_VERIFIED:
            account.cancel_evidence = required_evidence(evidence)
            account.cancel_verified_at = utc_now()
            if expires:
                if not account.activated_on or expires < account.activated_on:
                    raise WorkflowError('Ngày hết hạn phải từ ngày kích hoạt trở đi.')
                account.expires_on = expires
            self._save_renewal(session, account, 'OFF', None, account.cancel_evidence)
        elif target == State.CANCEL_UNKNOWN:
            self._save_renewal(session, account, 'UNKNOWN', account.renewal_on, safe_text(evidence))
        elif target == State.CANCEL_PENDING:
            session.add(RenewalReview(account_id=account.id, status='REQUESTED', renewal_on=account.renewal_on,
                                      evidence=safe_text(evidence) or 'Đã ghi nhận yêu cầu hủy gia hạn.'))
        elif target == State.CANCEL_FAILED:
            session.add(RenewalReview(account_id=account.id, status='FAILED', renewal_on=account.renewal_on,
                                      evidence=safe_text(evidence)))
        if target == State.COMPLETED:
            if account.renewal_status != 'OFF':
                raise WorkflowError('Cần bằng chứng xác minh tự gia hạn đã tắt.')
            paid = session.scalar(select(Payment.id).where(Payment.account_id == account.id, Payment.status == 'PAID',
                                                           Payment.actual_amount.is_not(None)).limit(1))
            if paid is None:
                raise WorkflowError('Cần giao dịch thanh toán đã đối soát để hoàn tất.')
            if not account.activated_on or not account.expires_on or account.expires_on < account.activated_on:
                raise WorkflowError('Cần ngày kích hoạt Pro và ngày hết hạn hợp lệ.')
        transition(account, target)
        log(session, 'Gói đăng ký', f'Đã cập nhật {target}.',
            'WARNING' if target in {State.CANCEL_FAILED, State.CANCEL_UNKNOWN, State.PRO_NOT_VERIFIED} else 'INFO',
            account_id=account.id)

    @staticmethod
    def _save_renewal(session, account, status, renewal_on, evidence):
        now = utc_now()
        account.renewal_status, account.renewal_on, account.renewal_checked_at = status, renewal_on, now
        session.add(RenewalReview(account_id=account.id, status=status, renewal_on=renewal_on,
                                  evidence=evidence, checked_at=now))

    def review_renewal(self, account_id, status, renewal_on=None, evidence=''):
        if status not in {'ON', 'UNKNOWN'}:
            raise WorkflowError('Để ghi nhận đã tắt, dùng bước xác minh hủy và nhập bằng chứng.')
        proof = required_evidence(evidence) if status == 'ON' else safe_text(evidence)
        if status == 'UNKNOWN' and renewal_on is not None:
            raise WorkflowError('Chỉ ghi ngày gia hạn khi nền tảng cho biết tự gia hạn đang bật.')
        with self.db.write() as session:
            account = get(session, Account, account_id)
            if account.archived or (account.state not in {State.PAID, State.PRO_VERIFIED, State.PRO_NOT_VERIFIED,
                 State.CANCEL_PENDING, State.CANCEL_FAILED, State.CANCEL_UNKNOWN, *VERIFIED_CANCELLATION}
                 and account.offer_state != OfferState.ALREADY_PRO):
                raise WorkflowError('Cần tài khoản có gói đăng ký trước khi ghi trạng thái gia hạn.')
            if renewal_on and account.activated_on and renewal_on < account.activated_on:
                raise WorkflowError('Ngày gia hạn không thể trước ngày kích hoạt.')
            if account.state in VERIFIED_CANCELLATION:
                account.state = State.CANCEL_PENDING
            self._save_renewal(session, account, status, renewal_on, proof)
            log(session, 'Gia hạn', 'Cập nhật tình trạng gia hạn. Cần xác minh đã tắt.', 'WARNING', account_id=account.id)

    def renewal_history(self, account_id):
        with self.db.read() as session:
            return list(session.scalars(select(RenewalReview).where(RenewalReview.account_id == account_id)
                                        .order_by(RenewalReview.id.desc()).limit(20)))

    def payment_reviews(self, account_id):
        with self.db.read() as session:
            return list(session.scalars(select(PaymentReview).join(Payment).where(Payment.account_id == account_id)
                                        .order_by(PaymentReview.id.desc()).limit(20)))

    def checkout_interrupted(self, account_id, evidence):
        with self.db.read() as session:
            identifier = session.scalar(select(Payment.id).where(Payment.account_id == account_id,
                                                                  Payment.status == 'PROCESSING'))
        if identifier is not None:
            try:
                self.resolve_payment(identifier, PaymentResult('UNKNOWN', evidence))
            except WorkflowError:
                return False
            return True
        return False

    def dashboard(self, demo, accounts=None, inspections=None):
        today = local_day()
        accounts = self.accounts(demo) if accounts is None else accounts
        with self.db.read() as session:
            settings = session.get(Settings, 1)
            scope = (Payment.demo == demo,)
            spent, _ = totals(session, *scope, Payment.status == 'PAID')
            committed, _ = totals(session, *scope, Payment.status.in_(RESERVED), Payment.budget_day == today)
            current, _ = totals(session, *scope, Payment.status.in_(RESERVED), Payment.session_token == self.session_token)
            held, review_count = totals(session, *scope, Payment.status.in_(('PROCESSING', 'UNKNOWN')))
            _, pending = totals(session, *scope, Payment.status == 'QUEUED')
            renewal_blocks = session.scalar(select(func.count()).select_from(self._renewal_queue(demo).subquery()))
            paid = set(session.scalars(select(Payment.account_id).where(*scope, Payment.status == 'PAID')))
            block = self._queue_block(session, demo)
        pro = [a for a in accounts if (a.activated_on and a.expires_on and a.expires_on >= today) or
               (not a.activated_on and a.offer_state == OfferState.ALREADY_PRO)]
        at_risk = [a for a in accounts if (a.id in paid or a.offer_state == OfferState.ALREADY_PRO) and
                   (a.state not in VERIFIED_CANCELLATION or a.renewal_status != 'OFF')]
        available = [a for a in accounts if a.offer_state == OfferState.OFFER_AVAILABLE and
                     (a.demo or account_offer_status(a) == OfferCheckStatus.OFFER_FOUND) and
                     (not a.offer_expires_on or a.offer_expires_on >= today)]
        expiring = [a for a in pro if a.expires_on and a.expires_on <= today + timedelta(days=settings.expiry_days)]
        if demo:
            free_count, pro_count, offer_count = len(accounts) - len(pro), len(pro), len(available)
        else:
            inspections = self.latest_inspections() if inspections is None else inspections
            observed = [inspections[a.id] for a in accounts if a.id in inspections
                        and not getattr(inspections[a.id], 'is_stale', False)]
            free_count = sum(item.membership == 'FREE' for item in observed)
            pro_count = sum(item.membership == 'PRO' for item in observed)
            offer_count = sum(item.promotion == 'FOUND' and inspection_amounts(item)[1] is not None for item in observed)
        return dict(total=len(accounts), free=free_count, pro=pro_count, offers=offer_count,
                    paid=sum(a.id in paid for a in accounts), renewal=len(at_risk),
                    cancelled=sum(a.state in VERIFIED_CANCELLATION and a.renewal_status == 'OFF'
                                  and bool(a.cancel_verified_at) for a in accounts),
                    expiring=len(expiring), spent=spent,
                    remaining=max(0, settings.daily_budget - committed), session_remaining=max(0, settings.session_budget - current),
                    held=held, pending=pending, review_count=review_count, renewal_blocks=renewal_blocks,
                    daily_budget=settings.daily_budget, session_budget=settings.session_budget, account_limit=settings.account_limit,
                    budget_lock=budget_lock(settings), risk=sum(a.renewal_price or 0 for a in at_risk if a.offer_currency == VND),
                    unknown_risk=sum(a.renewal_price is None or a.offer_currency != VND for a in at_risk),
                    block=block, emergency=settings.emergency)
