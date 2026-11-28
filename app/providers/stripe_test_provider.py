"""Stripe test-mode reads for a merchant-owned sandbox checkout session."""

from datetime import datetime, timezone
import json
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.core.state_machine import WorkflowError
from app.providers.base_provider import PaymentResult
from app.services.checkout_engine import CheckoutQuote


class StripeTestProvider:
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
        if (meta.get('accre_reference') != reference or meta.get('accre_plan') != plan or observed_email != email
                or value.get('amount_total') != amount or str(value.get('currency') or '').upper() != currency):
            raise WorkflowError('Biên nhận không khớp giao dịch.')
        if value.get('status') == 'complete' and value.get('payment_status') == 'paid' and value.get('invoice'):
            invoice_id = value['invoice']
            if not re.fullmatch(r'in_[A-Za-z0-9]+', invoice_id):
                raise WorkflowError('Mã hóa đơn không hợp lệ.')
            invoice = self._request('invoices/' + invoice_id)
            if (invoice.get('status') == 'paid' and invoice.get('amount_paid') == amount
                    and str(invoice.get('currency') or '').upper() == currency
                    and invoice.get('subscription') == value.get('subscription')
                    and invoice.get('customer') == value.get('customer')
                    and value.get('subscription') and value.get('customer')):
                return PaymentResult('PAID', 'Stripe test invoice verified', amount, invoice_id, value['subscription'])
        # An expired or incomplete checkout can still require invoice reconciliation.
        return PaymentResult('UNKNOWN', 'Stripe test checkout chưa có biên nhận đã xác minh.')

    def subscription(self, subscription_id):
        if not re.fullmatch(r'sub_[A-Za-z0-9]+', subscription_id):
            raise WorkflowError('Mã subscription không hợp lệ.')
        return self._request('subscriptions/' + subscription_id)

    def disable_renewal(self, subscription_id, reference):
        self.subscription(subscription_id)
        return self._request('subscriptions/' + subscription_id, {'cancel_at_period_end': 'true'}, reference)
