"""Stripe test-mode reads for a merchant-owned sandbox checkout session."""

from datetime import datetime, timezone
import json
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.core.budget_manager import local_day
from app.core.quote import CheckoutQuote
from app.core.state_machine import Platform, WorkflowError
from app.models import utc_now
from app.providers.billing_receipt import PaymentReceipt
from app.providers.base_provider import PaymentResult
from app.providers.subscription_provider import (CancellationStatus, CancellationTiming, RenewalStatus,
                                                 SubscriptionSnapshot, SubscriptionStatus, SubscriptionTarget)


class StripeTestProvider:
    test_mode = True

    def __init__(self, secret_key):
        if not secret_key.startswith(('sk_test_', 'rk_test_')):
            raise WorkflowError('Cần khóa Stripe test của merchant sở hữu môi trường thử nghiệm.')
        self._secret_key = secret_key

    def _request(self, path, fields=None, idempotency_key=None):
        headers = {'Authorization': f'Bearer {self._secret_key}', 'Stripe-Version': '2024-06-20'}
        if idempotency_key:
            headers['Idempotency-Key'] = idempotency_key
        payload = urlencode(fields).encode() if fields is not None else None
        request = Request('https://api.stripe.com/v1/' + path, data=payload, headers=headers)
        # No automatic retry of subscription writes.
        with urlopen(request, timeout=15) as response:
            value = json.load(response)
        if value.get('livemode') is not False:
            raise WorkflowError('Nguồn Stripe không xác nhận test mode.')
        return value

    def _session(self, session_id):
        if not re.fullmatch(r'cs_test_[A-Za-z0-9_]+', session_id):
            raise WorkflowError('Checkout session thử nghiệm không hợp lệ.')
        value = self._request('checkout/sessions/' + session_id +
                              '?expand[]=line_items.data.price.product&expand[]=discounts.coupon')
        if value.get('id') != session_id or value.get('livemode') is not False:
            raise WorkflowError('Checkout session trả về không khớp nguồn test.')
        return value

    def quote(self, session_id):
        value = self._session(session_id)
        metadata = value.get('metadata') or {}
        items = (value.get('line_items') or {}).get('data', [])
        if (value.get('status') != 'open' or value.get('mode') != 'subscription' or len(items) != 1
                or value['line_items'].get('has_more') or items[0].get('quantity') != 1):
            raise WorkflowError('Checkout thử nghiệm cần một gói subscription đang mở.')
        price = items[0].get('price') or {}
        if not price.get('recurring') or value.get('currency') != price.get('currency'):
            raise WorkflowError('Thiếu giá gia hạn hoặc tiền tệ không nhất quán.')
        # Tax-inclusive recurring prices are required so a base price cannot be
        # mistaken for the total next recurring charge.
        if price.get('tax_behavior') != 'inclusive':
            raise WorkflowError('Chưa xác định được tổng gia hạn gồm thuế.')
        totals = value.get('total_details') or {}
        discount = totals.get('amount_discount')
        coupons = value.get('discounts') or []
        if (type(discount) is not int or discount < 0
                or (discount and (not coupons or any(
                    not isinstance(c.get('coupon'), dict) or c['coupon'].get('duration') != 'once'
                    for c in coupons)))
                or totals.get('amount_shipping') != 0
                or value.get('amount_subtotal') != price.get('unit_amount')
                or type(price.get('unit_amount')) is not int
                or value.get('amount_total') != price['unit_amount'] - discount):
            raise WorkflowError('Chưa xác định riêng tổng mua và tổng gia hạn của checkout.')
        product = price.get('product') or {}
        if not isinstance(product, dict) or product.get('name') != metadata.get('accre_plan'):
            raise WorkflowError('Sản phẩm checkout không khớp tên gói đã duyệt.')
        recurring = price['recurring']
        period = {'month': 'MONTHLY', 'year': 'YEARLY', 'week': 'WEEKLY'}.get(recurring.get('interval'))
        if recurring.get('interval_count') != 1 or not period:
            raise WorkflowError('Chu kỳ checkout chưa được hỗ trợ.')
        return CheckoutQuote(session_id, metadata.get('accre_reference'), value.get('customer_email'),
                             metadata.get('accre_plan'), value.get('amount_total'), price.get('unit_amount'),
                             str(value.get('currency') or '').upper(),
                             datetime.fromtimestamp(value['expires_at'], timezone.utc), billing_period=period)

    def receipt(self, session_id, reference, email, plan, amount, currency):
        value = self._session(session_id)
        meta = value.get('metadata') or {}
        observed_email = (value.get('customer_details') or {}).get('email') or value.get('customer_email')
        if (value.get('mode') != 'subscription' or meta.get('accre_reference') != reference
                or meta.get('accre_plan') != plan or observed_email != email
                or type(value.get('amount_total')) is not int or value['amount_total'] != amount
                or str(value.get('currency') or '').upper() != currency):
            raise WorkflowError('Biên nhận không khớp giao dịch.')
        if value.get('status') == 'complete' and value.get('payment_status') == 'paid' and value.get('invoice'):
            invoice_id = value['invoice']
            if not re.fullmatch(r'in_[A-Za-z0-9]+', invoice_id):
                raise WorkflowError('Mã hóa đơn không hợp lệ.')
            invoice = self._request('invoices/' + invoice_id)
            if (invoice.get('id') == invoice_id and invoice.get('livemode') is False
                    and invoice.get('status') == 'paid' and type(invoice.get('amount_paid')) is int
                    and invoice['amount_paid'] == amount
                    and str(invoice.get('currency') or '').upper() == currency
                    and invoice.get('subscription') == value.get('subscription')
                    and invoice.get('customer') == value.get('customer')
                    and value.get('subscription') and value.get('customer')):
                paid_at = (invoice.get('status_transitions') or {}).get('paid_at')
                transaction_at = datetime.fromtimestamp(paid_at, timezone.utc).replace(tzinfo=None) if type(paid_at) is int else None
                receipt = PaymentReceipt(email, Platform.WEB, 'Stripe test', plan, amount, currency, transaction_at,
                                         'PAID', 'Stripe test invoice verified', invoice.get('payment_intent'),
                                         invoice_id, value['subscription']).checked()
                return PaymentResult('PAID', receipt.evidence, amount, invoice_id, value['subscription'], receipt)
        # An expired or incomplete checkout can still require invoice reconciliation.
        return PaymentResult('UNKNOWN', 'Stripe test checkout chưa có biên nhận đã xác minh.')

    def subscription(self, subscription_id):
        if not re.fullmatch(r'sub_[A-Za-z0-9]+', subscription_id):
            raise WorkflowError('Mã subscription không hợp lệ.')
        return self._request('subscriptions/' + subscription_id)

    def observe_subscription(self, target: SubscriptionTarget):
        if target.platform != Platform.WEB:
            raise WorkflowError('Stripe test chỉ đọc subscription mua trên Web.')
        observed_at = utc_now()
        value = self.subscription(target.subscription_id)
        meta = value.get('metadata') or {}
        if (value.get('id') != target.subscription_id or value.get('livemode') is not False
                or meta.get('accre_reference') != target.reference
                or meta.get('accre_email') != target.email or meta.get('accre_plan') != target.plan):
            raise WorkflowError('Subscription không khớp tài khoản, gói và biên nhận Stripe test.')

        def source_day(field):
            stamp = value.get(field)
            if type(stamp) is int and stamp > 0:
                return local_day(datetime.fromtimestamp(stamp, timezone.utc))
            return None

        start, period_end = source_day('current_period_start'), source_day('current_period_end')
        status, renewal = SubscriptionStatus.UNKNOWN, RenewalStatus.UNKNOWN
        cancellation, timing, cancel_on = CancellationStatus.UNKNOWN, CancellationTiming.UNKNOWN, None
        expiry = None
        if (value.get('status') == 'active' and
                (period_end is None or value['current_period_end'] > observed_at.replace(tzinfo=timezone.utc).timestamp())):
            status, expiry = SubscriptionStatus.ACTIVE, period_end
            if value.get('cancel_at_period_end') is True:
                renewal = RenewalStatus.OFF
                if expiry and (value.get('cancel_at') in (None, value['current_period_end'])):
                    cancellation, timing, cancel_on = CancellationStatus.SCHEDULED, CancellationTiming.PERIOD_END, expiry
            elif value.get('cancel_at_period_end') is False and not value.get('cancel_at') and not value.get('pause_collection'):
                renewal, cancellation = RenewalStatus.ON, CancellationStatus.NONE
        elif value.get('status') == 'canceled':
            status, renewal, expiry = SubscriptionStatus.ENDED, RenewalStatus.OFF, source_day('ended_at')
            if expiry:
                cancellation, cancel_on = CancellationStatus.EFFECTIVE, expiry
                if value.get('cancel_at_period_end') is True and value.get('ended_at') == value.get('current_period_end'):
                    timing = CancellationTiming.PERIOD_END
        return SubscriptionSnapshot(target.email, Platform.WEB, target.plan, status, renewal, cancellation,
                                    'Stripe test subscription read', observed_at, target.subscription_id,
                                    start, expiry, cancellation_on=cancel_on, cancellation_timing=timing).checked()

    def disable_renewal(self, subscription_id, reference):
        if not re.fullmatch(r'sub_[A-Za-z0-9]+', subscription_id):
            raise WorkflowError('Mã subscription không hợp lệ.')
        self._request('subscriptions/' + subscription_id, {'cancel_at_period_end': 'true'}, reference)
