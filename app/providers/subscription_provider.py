"""Normalize explicitly labelled subscription observations without changing a subscription."""

from datetime import date

from app.core.state_machine import Platform


def parse_subscription_fields(values):
    def iso_day(name):
        try:
            return date.fromisoformat(values[name])
        except (KeyError, TypeError, ValueError):
            return None

    platform = values.get('purchase_platform')
    cancellation = values.get('cancellation_status')
    return {
        'started_on': iso_day('started_on'),
        'expires_on': iso_day('expires_on'),
        'renewal_on': iso_day('renewal_on'),
        'purchase_platform': platform if platform in {p.value for p in Platform} else 'UNKNOWN',
        'cancellation_status': cancellation if cancellation in {
            'ACTIVE', 'SCHEDULED', 'CANCELLED', 'EXPIRED'} else 'UNKNOWN',
        'subscription_source': str(values.get('source') or '')[:300],
        'subscription_state': values.get('state', 'UNKNOWN'),
        'subscription_read_status': values.get('read_status', 'PARTIAL'),
    }
