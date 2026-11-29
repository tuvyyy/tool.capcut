import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from playwright.sync_api import sync_playwright
from sqlalchemy import select

from app.core.state_machine import State, WorkflowError
from app.database import Database
from app.database.storage import SCHEMA_VERSION, V8_INSPECTION_COLUMNS, connection, integrity, migrate_schema
from app.models import Payment
from app.providers.capcut_live_provider import map_checker_output
from app.providers.billing_receipt import ReceiptSource
from app.providers.inspection_provider import VerificationRequired
from app.providers.mock_provider import MockOfferProvider
from app.providers.stripe_test_provider import StripeTestProvider
from app.providers.subscription_provider import parse_subscription_fields
from tools.background_account_checker import read_subscription_dom
from app.services.checkout_engine import CheckoutEngine
from app.services.payment_reconciliation import PaymentReconciliation
from app.services.subscription_engine import SubscriptionEngine
from app.services.tasks import TaskStore
from app.services.workspace import Workspace


class SubscriptionCheckoutTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = Database(self.root / 'fixture.sqlite3')
        self.addCleanup(self.db.engine.dispose)
        self.workspace = Workspace(self.db, True)
        self.workspace.add_accounts([('checkout@demo.example', '')], True)
        self.account = self.workspace.accounts(True)[0]
        self.workspace.refresh_offer(self.account.id, MockOfferProvider())
        self.workspace.save_settings(500000, 500000, 300000, 5, 1, 7, 'Light')
        self.payment_id = self.workspace.enqueue(self.account.id)
        self.payment = self.workspace.payment_history(self.account.id)[0]
        self.now = datetime.now(timezone.utc)
        self.session = {
            'id': 'cs_test_fixture', 'livemode': False, 'mode': 'subscription', 'status': 'open',
            'payment_status': 'unpaid', 'currency': 'vnd', 'amount_total': 22000,
            'amount_subtotal': 222000, 'total_details': {'amount_discount': 200000, 'amount_shipping': 0},
            'discounts': [{'coupon': {'duration': 'once'}}],
            'expires_at': int((self.now + timedelta(hours=1)).timestamp()),
            'customer_email': self.account.email, 'customer': 'cus_fixture', 'subscription': 'sub_fixture',
            'metadata': {'accre_reference': self.payment.reference, 'accre_plan': 'CapCut Pro'},
            'line_items': {'has_more': False, 'data': [{'quantity': 1, 'price': {
                'currency': 'vnd', 'unit_amount': 222000,
                'product': {'name': 'CapCut Pro'}, 'recurring': {'interval': 'month', 'interval_count': 1},
                'tax_behavior': 'inclusive'}}]},
        }
        self.invoice = {'id': 'in_fixture', 'livemode': False, 'status': 'paid', 'amount_paid': 22000,
                        'currency': 'vnd', 'subscription': 'sub_fixture', 'customer': 'cus_fixture'}
        self.subscription = {'id': 'sub_fixture', 'livemode': False, 'status': 'active',
                             'cancel_at_period_end': False,
                             'current_period_start': int(self.now.timestamp()),
                             'current_period_end': int((self.now + timedelta(days=30)).timestamp()),
                             'metadata': dict(self.session['metadata'], accre_email=self.account.email)}
        self.provider = StripeTestProvider('sk_test_fixture')
        self.requests = []

        def request(path, fields=None, idempotency_key=None):
            self.requests.append((path, fields, idempotency_key))
            if path.startswith('checkout/'):
                return self.session
            if path.startswith('invoices/'):
                return self.invoice
            if fields:
                return dict(self.subscription, cancel_at_period_end=True)
            return self.subscription

        patcher = patch.object(self.provider, '_request', side_effect=request)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.engine = CheckoutEngine(self.workspace, self.provider)

    def paid(self):
        self.engine.prepare(self.payment_id, 'cs_test_fixture', True)
        self.session.update(status='complete', payment_status='paid', invoice='in_fixture')
        self.assertEqual(self.engine.reconcile(self.payment_id), 'PAID')

    def test_final_quote_approval_price_currency_plan_expiry_and_budget(self):
        quote = self.provider.quote('cs_test_fixture')
        with self.assertRaises(WorkflowError):
            self.engine.prepare(self.payment_id, quote.session_id)
        for changes in ({'scope': 'MODAL_DISPLAY'}, {'total': 23000}, {'currency': 'USD'},
                        {'plan': 'Ultra'}, {'email': 'other@demo.example'},
                        {'expires_at': self.now - timedelta(seconds=1)}):
            with self.subTest(changes=changes), self.assertRaises(WorkflowError):
                replace(quote, **changes).checked(self.workspace.account(self.account.id), self.payment)
        self.workspace.save_settings(1, 1, 1, 5, 1, 7, 'Light')
        with self.assertRaises(WorkflowError):
            self.engine.prepare(self.payment_id, quote.session_id, True)
        self.assertEqual(self.workspace.payment_history(self.account.id)[0].status, 'QUEUED')

    def test_recurring_discount_and_wrong_product_require_another_quote(self):
        self.session['discounts'][0]['coupon']['duration'] = 'forever'
        with self.assertRaises(WorkflowError):
            self.provider.quote('cs_test_fixture')
        self.session['discounts'][0]['coupon']['duration'] = 'once'
        self.session['line_items']['data'][0]['price']['product']['name'] = 'Ultra'
        with self.assertRaises(WorkflowError):
            self.provider.quote('cs_test_fixture')

    def test_unknown_repeated_reconciliation_recovery_and_receipt(self):
        self.engine.prepare(self.payment_id, 'cs_test_fixture', True)
        self.assertEqual(self.workspace.recover(), 1)
        self.assertEqual(self.engine.reconcile(self.payment_id), 'UNKNOWN')
        self.assertEqual(self.engine.reconcile(self.payment_id), 'UNKNOWN')
        self.session.update(status='complete', payment_status='paid', invoice='in_fixture')
        self.invoice['amount_paid'] = 1
        self.assertEqual(self.engine.reconcile(self.payment_id), 'UNKNOWN')
        self.invoice['amount_paid'] = 22000
        self.assertEqual(self.engine.reconcile(self.payment_id), 'PAID')
        saved = self.workspace.payment_history(self.account.id)[0]
        self.assertEqual((saved.receipt_id, saved.actual_amount), ('in_fixture', 22000))
        with self.assertRaises(WorkflowError):
            self.engine.prepare(self.payment_id, 'cs_test_fixture', True)

    def test_network_failure_retains_hold_and_no_write_retry(self):
        self.engine.prepare(self.payment_id, 'cs_test_fixture', True)
        with patch.object(self.provider, 'receipt', side_effect=ConnectionError):
            self.assertEqual(self.engine.reconcile(self.payment_id), 'UNKNOWN')
        self.assertTrue(self.workspace.queue_block(True))
        self.assertEqual(self.workspace.payment_history(self.account.id)[0].status, 'UNKNOWN')

    def test_subscription_read_request_and_verification_are_independent(self):
        self.paid()
        engine = SubscriptionEngine(self.workspace, self.provider)
        engine.verify_active(self.account.id, 'sub_fixture')
        self.assertEqual(self.workspace.account(self.account.id).state, State.PRO_VERIFIED)
        with self.assertRaises(WorkflowError):
            engine.disable_renewal(self.account.id, 'sub_fixture', approved_email='wrong@demo.example')
        self.assertEqual(engine.disable_renewal(self.account.id, 'sub_fixture', approved_email=self.account.email), 'PENDING')
        with self.assertRaises(WorkflowError):
            engine.verify_cancellation(self.account.id, 'sub_fixture')
        self.assertEqual(self.workspace.account(self.account.id).state, State.CANCEL_PENDING)
        self.subscription['cancel_at_period_end'] = True
        engine.verify_cancellation(self.account.id, 'sub_fixture')
        saved = self.workspace.account(self.account.id)
        self.assertEqual((saved.state, saved.renewal_status), (State.CANCEL_VERIFIED, 'OFF'))
        self.assertIsNotNone(saved.expires_on)
        self.assertEqual(len([r for r in self.requests if r[1]]), 1)

    def test_cancellation_network_error_is_unknown_and_can_be_read_back(self):
        self.paid()
        engine = SubscriptionEngine(self.workspace, self.provider)
        engine.verify_active(self.account.id, 'sub_fixture')
        with patch.object(self.provider, 'disable_renewal', side_effect=ConnectionError):
            engine.disable_renewal(self.account.id, 'sub_fixture', approved_email=self.account.email)
        self.assertEqual(self.workspace.account(self.account.id).state, State.CANCEL_UNKNOWN)
        self.subscription['cancel_at_period_end'] = True
        engine.verify_cancellation(self.account.id, 'sub_fixture')
        self.assertEqual(self.workspace.account(self.account.id).state, State.CANCEL_VERIFIED)

    def test_restart_reads_back_effective_cancellation_without_resending(self):
        self.invoice.update(payment_intent='pi_fixture', status_transitions={'paid_at': int(self.now.timestamp())})
        self.paid()
        receipt = PaymentReconciliation(self.workspace).history(self.account.id)[0]
        self.assertEqual((receipt.transaction_id, receipt.invoice_id), ('pi_fixture', 'in_fixture'))
        self.assertEqual(receipt.source, ReceiptSource.PROVIDER_VERIFIED)
        self.assertIsNotNone(receipt.transaction_at)
        engine = SubscriptionEngine(self.workspace, self.provider)
        engine.verify_active(self.account.id, 'sub_fixture')
        engine.disable_renewal(self.account.id, 'sub_fixture', approved_email=self.account.email)
        self.workspace.recover()
        self.assertEqual(self.workspace.account(self.account.id).state, State.CANCEL_UNKNOWN)
        self.subscription.update(status='canceled', ended_at=int(self.now.timestamp()))
        engine.verify_cancellation(self.account.id, 'sub_fixture')
        self.assertEqual(self.workspace.account(self.account.id).state, State.CANCEL_VERIFIED)
        self.assertEqual(engine.history(self.account.id)[0].cancellation, 'EFFECTIVE')
        self.assertEqual(len([request for request in self.requests if request[1]]), 1)

    def test_live_credentials_and_accounts_are_rejected(self):
        with self.assertRaises(WorkflowError):
            StripeTestProvider('sk_live_fixture')
        account = self.workspace.account(self.account.id)
        account.demo = False
        with self.assertRaises(WorkflowError):
            self.provider.quote('cs_test_fixture').checked(account, self.payment)

    def test_test_transport_rejects_live_response_and_preserves_idempotency(self):
        from io import BytesIO
        provider = StripeTestProvider('sk_test_transport_fixture')
        with patch('app.providers.stripe_test_provider.urlopen', return_value=BytesIO(b'{"livemode":false}')) as send:
            provider._request('subscriptions/sub_fixture', {'cancel_at_period_end': 'true'}, 'stable-reference')
            request = send.call_args.args[0]
            self.assertEqual(request.get_method(), 'POST')
            self.assertEqual(request.headers['Idempotency-key'], 'stable-reference')
            self.assertEqual(request.data, b'cancel_at_period_end=true')
            self.assertEqual(send.call_count, 1)
        with patch('app.providers.stripe_test_provider.urlopen', return_value=BytesIO(b'{"livemode":true}')):
            with self.assertRaises(WorkflowError):
                provider._request('subscriptions/sub_fixture')

    def test_duplicate_receipt_is_rejected_atomically(self):
        self.engine.prepare(self.payment_id, 'cs_test_fixture', True)
        with self.db.write() as session:
            session.add(Payment(account_id=self.account.id, status='FAILED', amount=1, demo=True,
                                offer_revision=0, reference='other-fixture-ref', receipt_id='in_fixture'))
        self.session.update(status='complete', payment_status='paid', invoice='in_fixture')
        with self.assertRaises(WorkflowError):
            self.engine.reconcile(self.payment_id)
        self.assertEqual(self.workspace.payment_history(self.account.id)[-1].status, 'PROCESSING')

    def test_subscription_labels_hidden_values_and_ambiguous_dates(self):
        with sync_playwright() as p:
            with p.chromium.launch(headless=True) as browser:
                page = browser.new_page()
                page.set_content('<main><dl><dt>Expiration date</dt><dd>2027-01-02</dd>'
                                 '<dt>Auto-renewal</dt><dd>off</dd>'
                                 '<dt>Start date</dt><dd hidden>2026-01-01</dd></dl></main>')
                values = read_subscription_dom(page.locator('main'))
        fields = parse_subscription_fields(values)
        self.assertEqual(fields['expires_on'].isoformat(), '2027-01-02')
        self.assertEqual(values['renewal_status'], 'OFF')
        self.assertIsNone(fields['started_on'])
        self.assertIsNone(parse_subscription_fields({'expires_on': '01/02/2027'})['expires_on'])
        self.assertEqual(parse_subscription_fields({'state': None})['subscription_state'], 'UNKNOWN')

    def test_checker_preserves_captcha_mfa_and_otp_reasons(self):
        pages = {
            'CAPTCHA': '<div id="captcha-test">captcha</div>',
            'MFA': '<div role="dialog">Two-factor authentication</div>',
            'OTP_REQUIRED': '<input autocomplete="one-time-code">',
        }
        url = 'http://127.0.0.1:12345/account'
        from tools.background_account_checker import empty_steps, read_capcut_account_ui

        with sync_playwright() as p, p.chromium.launch(headless=True) as browser:
            page = browser.new_page()
            for reason, html in pages.items():
                with self.subTest(reason=reason):
                    page.route(url, lambda route: route.fulfill(body=html, content_type='text/html'))
                    raw = read_capcut_account_ui(page, url, self.account.email, 2_000, empty_steps())
                    page.unroute(url)
                    with self.assertRaises(VerificationRequired) as caught:
                        map_checker_output(self.account, raw)
                    self.assertEqual(caught.exception.reason, reason)

    def test_capcut_dom_preserves_current_ultra_and_missing_renewal(self):
        from tools.background_account_checker import empty_steps, read_capcut_account_ui

        html = '''<button class="user-avatar">Account</button>
          <div class="detail-item email">a@example.org</div>
          <button class="credit-section">Subscription</button>
          <div class="subscriptionModal-wrapper">
            <section class="subscriptionProductSection">
              <h2 class="subscriptionProductSection-title">Pro</h2>
              <div class="subscriptionProductSection-originPrice">100 VND</div>
              <div class="subscriptionProductSection-price">10 VND</div>
              <div class="subscriptionProductSection-priceSuffix">/month</div>
              <button class="subscriptionProductSection-actionMuted">Unavailable</button>
            </section>
            <section class="subscriptionProductSection">
              <h2 class="subscriptionProductSection-title">Ultra</h2>
              <div class="subscriptionProductSection-actionText">Current plan</div>
            </section>
          </div>'''
        with sync_playwright() as p:
            with p.chromium.launch(headless=True) as browser:
                page = browser.new_page()
                page.route('http://127.0.0.1:12345/**', lambda route: route.fulfill(body=html, content_type='text/html'))
                raw = read_capcut_account_ui(page, 'http://127.0.0.1:12345/account', 'a@example.org',
                                             2000, empty_steps())
        self.assertEqual(raw['tier'], 'ULTRA')
        self.assertNotIn('renewal', raw['prices'])

    def test_mapper_preserves_tiers_partial_prices_and_uid(self):
        account = SimpleNamespace(email='a@example.org', capcut_uid='')
        raw = dict(status='PARTIAL', authenticated=True, identity=account.email, identity_match_type='EXACT',
                   tier='ULTRA', plan_label='Ultra', price_source='account_upgrade_modal',
                   prices={'original': '100 VND', 'offer': '10 VND', 'billing_cycle': '/month'})
        inspection = map_checker_output(account, raw)
        self.assertEqual((inspection.membership, inspection.promotion, inspection.completeness), ('ULTRA', 'FOUND', 'PARTIAL'))
        self.assertEqual(inspection.price_scope, 'MODAL_DISPLAY')
        self.assertIsNone(inspection.renewal_price)
        for tier in ('PRO', 'TEAMS', 'STANDARD', 'FREE'):
            mapped = map_checker_output(account, dict(raw, tier=tier, prices={}))
            self.assertEqual(mapped.membership, tier)
            self.assertEqual(mapped.promotion, 'UNKNOWN')
        account.capcut_uid = 'uid1234'
        with self.assertRaises(VerificationRequired):
            map_checker_output(account, raw)

    def test_free_subscription_and_checkout_restriction_are_independent(self):
        account = SimpleNamespace(email='a@example.org', capcut_uid='uid1234')
        inspection = map_checker_output(account, {
            'status': 'PARTIAL', 'authenticated': True, 'identity': account.email,
            'identity_match_type': 'EXACT', 'account_uid': 'uid1234', 'tier': 'FREE', 'plan_label': 'Free',
            'subscription': {'state': 'NONE_ACTIVE', 'read_status': 'PASS', 'source': 'CapCut Web current plan'},
            'checkout': {'status': 'ACCESS_DENIED', 'scope': 'UNKNOWN',
                         'reason': 'CAPCUT_ACCOUNT_SECURITY_RESTRICTION'},
        })
        self.assertEqual((inspection.subscription_state, inspection.subscription_read_status), ('NONE_ACTIVE', 'PASS'))
        self.assertEqual(inspection.checkout_read_status, 'ACCESS_DENIED')
        self.assertEqual(inspection.price_scope, 'UNKNOWN')
        self.assertIsNone(inspection.renewal_on)
        self.assertEqual(inspection.renewal_status, 'UNKNOWN')

    def test_checkout_security_message_stops_entry_or_is_detected_after_entry(self):
        from tools.background_account_checker import read_capcut_checkout
        message = "We've noticed some unusual activity in your account. To protect security, you can't proceed for the moment."
        html = '''<div class="subscriptionModal-wrapper"><section class="subscriptionProductSection">
            <h2 class="subscriptionProductSection-title">Pro</h2>
            <button onclick="document.body.dataset.clicked='yes'">Upgrade</button>
            </section></div>'''
        with sync_playwright() as p:
            with p.chromium.launch(headless=True) as browser:
                page = browser.new_page()
                page.set_content(html + '<div>' + message + '</div>')
                self.assertEqual(read_capcut_checkout(page, 1000)['status'], 'ACCESS_DENIED')
                self.assertIsNone(page.locator('body').get_attribute('data-clicked'))
                page.set_content(html)
                page.locator('button').evaluate('(el, text) => el.onclick = () => document.body.append(text)', message)
                result = read_capcut_checkout(page, 3000)
                self.assertEqual(result['status'], 'ACCESS_DENIED')
                self.assertEqual(result['scope'], 'UNKNOWN')
                page.set_content(html + '<div role="dialog">Two-factor authentication</div>')
                self.assertEqual(read_capcut_checkout(page, 1000)['reason'], 'MFA')
                page.set_content('<main>Checkout unavailable</main>')
                self.assertEqual(read_capcut_checkout(page, 1000)['reason'], 'UPGRADE_ENTRY_NOT_VISIBLE')

    def test_checkout_reader_uses_only_new_summary_and_never_presses_pay(self):
        from tools.background_account_checker import read_capcut_checkout

        html = '''<div class="subscriptionModal-wrapper"><section class="subscriptionProductSection">
            <h2 class="subscriptionProductSection-title">Pro</h2>
            <dl><dt>Total due today</dt><dd>1 VND</dd></dl>
            <button onclick="document.querySelector('aside').hidden=false">Upgrade</button>
            </section></div><aside role="dialog" hidden><h2>Order summary</h2>
            <dl><dt>Total due today</dt><dd>24,000 VND</dd><dt>Plan</dt><dd>CapCut Pro</dd>
                <dt>Billing cycle</dt><dd>Monthly</dd><dt>Tax</dt><dd>2,000 VND</dd></dl>
            <button onclick="document.body.dataset.paid='yes'">Pay</button></aside>'''
        with sync_playwright() as p, p.chromium.launch(headless=True) as browser:
            page = browser.new_page()
            page.set_content(html)
            result = read_capcut_checkout(page, 3_000)
            self.assertEqual((result['status'], result['fields']['total']), ('CANDIDATE', '24,000 VND'))
            self.assertIsNone(page.locator('body').get_attribute('data-paid'))
            self.assertEqual(read_capcut_checkout(page, 3_000)['reason'], 'CHECKOUT_ALREADY_VISIBLE')

    def test_current_plan_scope_distinguishes_free_paid_and_missing(self):
        from tools.background_account_checker import read_capcut_account_ui, empty_steps
        with sync_playwright() as p:
            with p.chromium.launch(headless=True) as browser:
                for label, action, state, read_status in [
                    ('Free', 'Current plan', 'NONE_ACTIVE', 'PASS'),
                    ('Pro', 'Current plan', 'ACTIVE', 'PARTIAL'),
                    ('Pro', 'Upgrade', 'UNKNOWN', 'PARTIAL'),
                ]:
                    with self.subTest(label=label, action=action):
                        page = browser.new_page()
                        html = f'''<button class="user-avatar">Account</button>
                          <div class="detail-item email">a@example.org</div>
                          <button class="credit-section">Plans</button><div class="subscriptionModal-wrapper">
                          <section class="subscriptionProductSection">
                          <h2 class="subscriptionProductSection-title">{label}</h2>
                          <div class="subscriptionProductSection-actionText">{action}</div></section></div>'''
                        page.route('http://127.0.0.1:12345/**', lambda route: route.fulfill(
                            body=html, content_type='text/html'))
                        raw = read_capcut_account_ui(page, 'http://127.0.0.1:12345/account',
                                                     'a@example.org', 1000, empty_steps())
                        self.assertEqual((raw['subscription']['state'], raw['subscription']['read_status']), (state, read_status))
                        page.close()

    def test_checkout_requires_full_observed_settings_email_and_matching_uid(self):
        from tools.background_account_checker import empty_steps, read_capcut_account_ui

        home = 'http://127.0.0.1:12345'
        account_page = '''<button class="user-avatar">Account</button>
            <div class="detail-item email">a***e@example.org</div>'''
        with patch('tools.background_account_checker.CAPCUT_SETTINGS_URL', home + '/settings'), \
                sync_playwright() as playwright, playwright.chromium.launch(headless=True) as browser:
            for settings_uid, email_row, expected_status, expected_match in (
                    ('123456', '', 'NOT_RUN', 'MASKED_EMAIL'),
                    ('123456', '<dt hidden>Email</dt><dd hidden>alice@example.org</dd>', 'NOT_RUN', 'MASKED_EMAIL'),
                    ('123456', '<dt>Email</dt><dd>a***e@example.org</dd>', 'NOT_RUN', 'MASKED_EMAIL'),
                    ('123456', '<dt>Email</dt><dd>alice@example.org</dd>', 'CANDIDATE', 'EXACT'),
                    ('123456', '<dt>Email</dt><dd>another@example.org</dd>', 'IDENTITY_MISMATCH', None),
                    ('999999', '<dt>Email</dt><dd>alice@example.org</dd>', 'IDENTITY_MISMATCH', None)):
                with self.subTest(settings_uid=settings_uid, expected_status=expected_status, row=email_row):
                    with browser.new_context() as context:
                        context.route(home + '/account', lambda route: route.fulfill(
                            body=account_page, content_type='text/html'))
                        context.route(home + '/settings', lambda route: route.fulfill(
                            body=f'<p>User ID<br>{settings_uid}</p><dl>{email_row}</dl>', content_type='text/html'))
                        with patch('tools.background_account_checker.read_capcut_checkout',
                                   return_value={'status': 'CANDIDATE'}) as checkout:
                            result = read_capcut_account_ui(context.new_page(), home + '/account',
                                'alice@example.org', 3000, empty_steps(), inspect_checkout=True, expected_uid='123456')
                            self.assertEqual(checkout.called, expected_match == 'EXACT')
                        self.assertEqual(result.get('identity_match_type'), expected_match)
                        self.assertEqual(result.get('checkout', {}).get('status', result['status']), expected_status)
                        if expected_status == 'NOT_RUN':
                            self.assertEqual(result['checkout']['reason'], 'IDENTITY_NOT_VERIFIED_FOR_CHECKOUT')

    def test_checkout_http_denial_is_distinct_from_account_security_message(self):
        from tools.background_account_checker import read_capcut_checkout
        html = '''<div class="subscriptionModal-wrapper"><section class="subscriptionProductSection">
            <h2 class="subscriptionProductSection-title">Pro</h2>
            <button onclick="location.href='/denied'">Upgrade</button></section></div>'''
        with sync_playwright() as p:
            with p.chromium.launch(headless=True) as browser:
                for code in (403, 429):
                    page = browser.new_page()
                    def respond(route):
                        route.fulfill(status=code if route.request.url.endswith('/denied') else 200,
                                      body='Access denied' if route.request.url.endswith('/denied') else html,
                                      content_type='text/html')
                    page.route('http://127.0.0.1:12345/**', respond)
                    page.goto('http://127.0.0.1:12345/account')
                    result = read_capcut_checkout(page, 3000)
                    self.assertEqual(result['status'], 'ACCESS_DENIED')
                    self.assertEqual(result['reason'], f'HTTP_{code}')
                    page.close()

    def test_failed_latest_read_hides_old_result_preserves_history(self):
        self.workspace = Workspace(self.db, False)
        self.workspace.add_accounts([('live@example.org', '')])
        account = self.workspace.accounts(False)[0]
        store = TaskStore(self.workspace)
        task = store.prepare([account.id], 'CHECK_OFFER')[0][0]
        inspection = map_checker_output(account, dict(status='PARTIAL', authenticated=True,
            identity=account.email, identity_match_type='EXACT', tier='FREE', plan_label='Free'))
        store.finished(task, account.id, 'W01', 'SUCCESS', 'Fixture read', inspection)
        self.assertIn(account.id, self.workspace.latest_inspections())
        task2 = store.prepare([account.id], 'CHECK_OFFER')[0][0]
        store.finished(task2, account.id, 'W01', 'FAILED', 'Connection lost')
        saved = self.workspace.latest_inspections()
        self.assertTrue(saved[account.id].is_stale)
        self.assertEqual(saved[account.id].latest_attempt_detail, 'Connection lost')
        from app.ui.account_table import build_rows
        row = build_rows([account], {}, self.workspace.latest_tasks(), saved)[0]
        self.assertTrue(row.is_stale)
        self.assertEqual(row.text[4], 'Chưa đọc tự động')
        self.assertEqual(row.text[5], '—')
        self.assertIsNotNone(row.inspection)
        with self.db.read() as session:
            from app.models import InspectionRecord
            self.assertEqual(len(list(session.scalars(select(InspectionRecord)))), 1)

    def test_real_v7_migration_preserves_rows_and_null_receipts(self):
        path = self.root / 'old.sqlite3'
        with connection(path) as db, db:
            db.execute('CREATE TABLE accounts(id INTEGER PRIMARY KEY, email TEXT, capcut_uid TEXT)')
            db.execute("INSERT INTO accounts VALUES(7,'old@example.test','uid1234')")
            db.execute('CREATE TABLE payments(id INTEGER PRIMARY KEY, amount INTEGER)')
            db.execute('INSERT INTO payments VALUES(9,22000)')
            db.execute('CREATE TABLE account_inspections(id INTEGER PRIMARY KEY, membership TEXT)')
            db.execute("INSERT INTO account_inspections VALUES(4,'PRO')")
            db.execute('PRAGMA user_version=7')
        migrate_schema(path)
        migrate_schema(path)
        with connection(path, True) as db:
            integrity(db)
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
            self.assertEqual(db.execute('SELECT id,email,capcut_uid FROM accounts').fetchone(), (7,'old@example.test','uid1234'))
            self.assertEqual(db.execute('SELECT id,amount,receipt_id FROM payments').fetchone(), (9,22000,None))
            self.assertTrue(set(V8_INSPECTION_COLUMNS).issubset({r[1] for r in db.execute('PRAGMA table_info(account_inspections)')}))
        self.assertTrue(list((self.root / 'backups').glob('before-schema-v8-*.sqlite3')))
