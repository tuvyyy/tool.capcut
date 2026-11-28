from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select

from app.core.budget_manager import local_day
from app.core.state_machine import OfferState, Platform, State
from app.models import Account, Payment, utc_now
from app.services.workspace import log


def seed_demo(workspace):
    today = local_day()
    fixture = (
        ('studio', OfferState.OFFER_AVAILABLE, State.PENDING, None, Platform.WEB),
        ('editor', OfferState.OFFER_AVAILABLE, State.PENDING, None, Platform.WEB),
        ('motion', OfferState.OFFER_AVAILABLE, State.PENDING, None, Platform.GOOGLE),
        ('clips', OfferState.NO_OFFER, State.PENDING, None, Platform.WEB),
        ('social', OfferState.OFFER_EXPIRED, State.PENDING, None, Platform.WEB),
        ('team', OfferState.UNKNOWN, State.PENDING, None, Platform.WEB),
        ('agency', OfferState.OFFER_AVAILABLE, State.CANCEL_PENDING, 5, Platform.WEB),
        ('creator', OfferState.OFFER_AVAILABLE, State.COMPLETED, 17, Platform.APPLE),
        ('media', OfferState.OFFER_AVAILABLE, State.COMPLETED, 3, Platform.GOOGLE),
    )
    with workspace.db.write() as session:
        existing = set(session.scalars(select(Account.email).where(Account.demo.is_(True))))
        added = 0
        for name, offer_state, state, expiry, platform in fixture:
            email = f'{name}@demo.example'
            if email in existing:
                continue
            account = Account(email=email, demo=True, offer_state=offer_state, state=state, platform=platform,
                              notes='Dữ liệu mô phỏng')
            if offer_state in {OfferState.OFFER_AVAILABLE, OfferState.OFFER_EXPIRED}:
                account.original_price, account.offer_price, account.renewal_price = 222_000, 22_000, 222_000
                account.offer_expires_on = today + timedelta(days=-1 if offer_state == OfferState.OFFER_EXPIRED else 7)
                account.offer_checked_at, account.offer_source, account.offer_revision = utc_now(), 'Dữ liệu mẫu', 1
            if expiry:
                account.activated_on, account.expires_on = today - timedelta(days=30 - expiry), today + timedelta(days=expiry)
                if state == State.COMPLETED:
                    account.cancel_evidence, account.cancel_verified_at = f'Xác nhận mẫu · {name}', utc_now()
                    account.renewal_status, account.renewal_checked_at = 'OFF', account.cancel_verified_at
                else:
                    account.renewal_status, account.renewal_on, account.renewal_checked_at = 'ON', account.expires_on, utc_now()
            session.add(account)
            session.flush()
            if expiry:
                session.add(Payment(account_id=account.id, demo=True, status='PAID', amount=account.offer_price,
                                    actual_amount=account.offer_price, offer_revision=1, reference=str(uuid4()),
                                    evidence='Biên nhận mô phỏng', budget_day=account.activated_on,
                                    started_at=utc_now(), reconciled_at=utc_now()))
            added += 1
        log(session, 'Mô phỏng', f'Đã nạp {added} tài khoản mẫu.')
        return added
