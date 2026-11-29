from app.core.offer_check import OfferCheckStatus
from app.core.state_machine import OfferState, Platform
from app.providers.base_provider import Offer, OfferOrigin
from app.providers.capcut_live_provider import map_checker_output
from app.services.tasks import TaskStore


def save_checkout(workspace, account, *, total='22000 VND', renewal='90000 VND', currency=None):
    store = TaskStore(workspace)
    task_id, _, _ = store.prepare([account.id], 'CHECK_CHECKOUT')[0]
    result = map_checker_output(account, dict(
        status='OK', authenticated=True, identity=account.email, identity_match_type='EXACT',
        account_uid=account.capcut_uid or f'uid-{account.id}', tier='FREE', plan_label='Free',
        checkout=dict(status='CANDIDATE', fields=dict(total=total, renewal=renewal, currency=currency,
                                                      plan='Pro', period='Monthly'))))
    assert store.finished(task_id, account.id, 'fixture', 'SUCCESS', 'Local checkout fixture', result) == 'SUCCESS'
    return workspace.latest_inspections()[account.id]


def prepare_live_payment(workspace, account_id, *, renewal=90000):
    account = workspace.account(account_id)
    workspace.observe_offer_check(account_id, OfferCheckStatus.NEEDS_MANUAL_REVIEW)
    offer = Offer(OfferState.OFFER_AVAILABLE, 'CapCut Pro', Platform.WEB, 90000, 22000, renewal,
                  source='Local offer fixture', billing_period='MONTHLY')
    workspace.apply_offer(account_id, offer, OfferOrigin.ASSISTED, account.email,
                          finding=OfferCheckStatus.OFFER_FOUND, renewal_managed=True, verify_identity=lambda _: None)
    account = workspace.account(account_id)
    quote = save_checkout(workspace, account, renewal=f'{renewal} VND')
    return account, quote


def begin_live_payment(workspace, account, quote, *, queued_id=None, **changes):
    fields = dict(observed_email=account.email, confirmed=True, approved_amount=22000,
                  approved_renewal=account.renewal_price, approved_revision=account.offer_revision,
                  queued_id=queued_id, verify_identity=lambda _: None, checkout_inspection_id=quote.id)
    return workspace.begin_assisted_payment(account.id, **(fields | changes))
