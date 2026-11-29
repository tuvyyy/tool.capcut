"""Read one authenticated account page with Playwright on Windows."""

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sys
from time import monotonic
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlsplit

from playwright.sync_api import Error, TimeoutError, sync_playwright


CAPCUT_HOSTS = {"www.capcut.com", "capcut.com"}
DEFAULT_CAPCUT_URL = "https://www.capcut.com/my-edit"
CAPCUT_SETTINGS_URL = "https://www.capcut.com/settings?settings_tab=info_page"
FIELDS = ("identity", "plan", "login", "verification")
PRICE_FIELDS = {"original", "offer", "purchase", "renewal", "currency", "billing_cycle"}
STEP_NAMES = (
    "BROWSER_STARTED",
    "PROFILE_LOADED",
    "PAGE_LOADED",
    "SESSION_VALID",
    "IDENTITY_VERIFIED",
    "MEMBERSHIP_READ",
    "PRICE_READ",
    "COMPLETED",
)
LABELS = {
    "free": "FREE", "capcut free": "FREE", "miễn phí": "FREE", "capcut miễn phí": "FREE",
    "pro": "PRO", "capcut pro": "PRO",
    "standard": "STANDARD", "capcut standard": "STANDARD",
    "ultra": "ULTRA", "capcut ultra": "ULTRA",
    "teams": "TEAMS", "capcut teams": "TEAMS",
}
CURRENCY_SYMBOLS = {"₫": "VND", "$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY"}
EMAIL_MASK = re.compile(r"[*•●…]+|\.{3,}")
SNAPSHOT = """({selectors, url}, waitForData) => {
    if (location.origin !== new URL(url).origin) return {unexpected_origin: true};
    const visible = element => element.checkVisibility({
        opacityProperty: true, visibilityProperty: true
    }) && [...element.getClientRects()].some(rect => rect.width > 0 && rect.height > 0);
    const data = {};
    for (const [name, selector] of Object.entries(selectors)) {
        let elements;
        try {
            elements = [...document.querySelectorAll(selector)].filter(visible);
        } catch {
            return {invalid_selector: name};
        }
        data[name] = name === "login" || name === "verification"
            ? elements.length > 0
            : elements.length === 1 ? elements[0].innerText?.trim() || null : null;
    }
    if (!waitForData || data.verification || (data.identity && data.plan &&
        Object.keys(selectors).every(name => !name.startsWith("price.") || data[name]))) {
        return data;
    }
    return false;
}"""

CAPCUT_STATE_PROBE = r"""() => {
    const visible = el => {
        if (!el) return false;
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden' && getComputedStyle(el).opacity !== '0';
    };
    const captchaSelectors = [
        'iframe[src*="captcha"]',
        '[id*="captcha"]',
        '[class*="captcha-verify"]',
        '[class*="secsdk-captcha"]',
    ];
    const captcha = captchaSelectors.some(sel => [...document.querySelectorAll(sel)].some(visible));
    const otp = [...document.querySelectorAll('input[autocomplete="one-time-code"]')].some(visible);
    const mfa = [...document.querySelectorAll('[role="dialog"], main')].some(el => visible(el) &&
        /two.factor authentication|two.step verification|multi.factor authentication|xác thực hai bước|xác thực nhiều bước/i.test(el.innerText || ''));
    const verification_reason = captcha ? 'CAPTCHA' : otp ? 'OTP_REQUIRED' : mfa ? 'MFA' : '';
    const avatar = [...document.querySelectorAll('.user-avatar, .lv-avatar')].find(visible);
    const upgradeBtn = [...document.querySelectorAll('button.credit-section')].find(visible);
    const loginButtons = [...document.querySelectorAll('button, a, [role="button"]')].filter(el => {
        if (!visible(el)) return false;
        const t = (el.innerText || '').trim().toLowerCase();
        return /^(sign in|log in|đăng nhập)(\b|$)/i.test(t);
    });
    return {
        url: location.href,
        title: document.title,
        verification: Boolean(verification_reason),
        verification_reason,
        has_avatar: Boolean(avatar),
        has_upgrade_button: Boolean(upgradeBtn),
        has_login_prompt: loginButtons.length > 0 && !avatar,
        public_landing: location.pathname === '/' && !avatar,
    };
}"""

CAPCUT_MENU_SNAPSHOT = """() => {
    const visible = el => {
        if (!el) return false;
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
    };
    const emailEl = [...document.querySelectorAll('.detail-item.email')].find(visible);
    const nameEl = [...document.querySelectorAll('.detail-item.nickname')].find(visible);
    const notVipEl = [...document.querySelectorAll('.lv-notVip-card--new, [class*="notVip"]')].find(visible);
    const vipEl = [...document.querySelectorAll('[class*="isVip"], [class*="vip-card"]:not([class*="notVip"])')].find(visible);
    const signOutEl = [...document.querySelectorAll('.user-menu-item')].find(
        el => visible(el) && /^(sign out|log out|đăng xuất)$/i.test((el.innerText || '').trim())
    );
    return {
        email: emailEl ? (emailEl.innerText || '').trim() : null,
        display_name: nameEl ? (nameEl.innerText || '').trim() : null,
        not_vip: Boolean(notVipEl),
        vip: Boolean(vipEl),
        has_sign_out: Boolean(signOutEl),
    };
}"""

CAPCUT_MODAL_SNAPSHOT = """() => {
    const root = document.querySelector('.subscriptionModal-wrapper');
    if (!root) return null;
    const r = root.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return null;
    const textOf = (parent, sel) => {
        const el = parent.querySelector(sel);
        return el ? (el.innerText || '').trim() || null : null;
    };
    const activeTab = root.querySelector('.subscriptionModal-tabActive');
    const plans = [...root.querySelectorAll('section.subscriptionProductSection')].map(section => ({
        title: textOf(section, '.subscriptionProductSection-title'),
        original_price: textOf(section, '.subscriptionProductSection-originPrice'),
        price: textOf(section, '.subscriptionProductSection-price'),
        price_suffix: textOf(section, '.subscriptionProductSection-priceSuffix'),
        helper: textOf(section, '.subscriptionProductSection-helper'),
        action_text: textOf(section, '.subscriptionProductSection-actionText'),
        action_muted: Boolean(section.querySelector('.subscriptionProductSection-actionMuted')),
    }));
    return {
        active_tab: activeTab ? textOf(activeTab, '.subscriptionModal-tabLabel') : null,
        active_tab_badge: activeTab ? textOf(activeTab, '.subscriptionModal-tabBadge') : null,
        plans,
    };
}"""


LABELED_FIELDS = """(root, labels) => {
    const visible = el => el.checkVisibility({opacityProperty: true, visibilityProperty: true}) &&
        [...el.getClientRects()].some(r => r.width > 0 && r.height > 0);
    const observations = {};
    for (const label of root.querySelectorAll('dt, tr > th:first-child, tr > td:first-child')) {
        const key = labels[(label.innerText || '').trim().toLowerCase()];
        const value = label.nextElementSibling;
        if (key && value && visible(label) && visible(value)) {
            const text = value.innerText.trim();
            const time = value.querySelector('time[datetime]');
            if (text && text.length <= 300) (observations[key] ||= []).push(time?.dateTime || text);
        }
    }
    return Object.fromEntries(Object.entries(observations).filter(([, v]) => v.length === 1)
        .map(([k, v]) => [k, v[0]]));
}"""
SUBSCRIPTION_LABELS = {
    'start date': 'started_on', 'ngày bắt đầu': 'started_on',
    'expiration date': 'expires_on', 'expiry date': 'expires_on', 'ngày hết hạn': 'expires_on',
    'next renewal date': 'renewal_on', 'ngày gia hạn tiếp theo': 'renewal_on',
    'auto-renewal': 'renewal_status', 'tự động gia hạn': 'renewal_status',
    'purchase platform': 'purchase_platform', 'nền tảng mua': 'purchase_platform',
    'subscription status': 'state', 'trạng thái gói': 'state',
    'subscription id': 'subscription_id', 'mã gói đăng ký': 'subscription_id',
    'cancellation status': 'cancellation_status', 'trạng thái hủy': 'cancellation_status',
    'cancellation effective date': 'cancellation_on', 'ngày hủy có hiệu lực': 'cancellation_on',
    'refund status': 'refund_status', 'trạng thái hoàn tiền': 'refund_status',
}
CHECKOUT_LABELS = {
    'total due today': 'total', 'amount due today': 'total', 'total to pay': 'total',
    'tổng thanh toán hôm nay': 'total', 'tổng tiền phải trả': 'total',
    'plan': 'plan', 'subscription plan': 'plan', 'gói đăng ký': 'plan',
    'billing cycle': 'period', 'billing period': 'period', 'chu kỳ thanh toán': 'period',
    'currency': 'currency', 'tiền tệ': 'currency', 'renewal price': 'renewal', 'giá gia hạn': 'renewal',
    'tax': 'tax', 'thuế': 'tax', 'fees': 'fees', 'phụ phí': 'fees',
    'renewal terms': 'terms', 'điều khoản gia hạn': 'terms',
    'checkout reference': 'reference', 'mã tham chiếu checkout': 'reference',
}
RECEIPT_LABELS = {
    'transaction id': 'transaction_id', 'mã giao dịch': 'transaction_id',
    'invoice number': 'invoice_id', 'mã hóa đơn': 'invoice_id',
    'checkout reference': 'reference', 'mã tham chiếu checkout': 'reference',
    'subscription id': 'subscription_id', 'mã gói đăng ký': 'subscription_id',
    'plan': 'plan', 'subscription plan': 'plan', 'gói đăng ký': 'plan',
    'payment status': 'status', 'trạng thái thanh toán': 'status',
    'transaction time': 'transaction_at', 'thời điểm giao dịch': 'transaction_at',
    'total paid': 'total', 'tổng đã thanh toán': 'total', 'currency': 'currency', 'tiền tệ': 'currency',
}


def read_subscription_dom(root):
    """The caller supplies the current subscription panel, excluding offered plans."""
    values = root.evaluate(LABELED_FIELDS, SUBSCRIPTION_LABELS)
    renewal = {'on': 'ON', 'off': 'OFF', 'đang bật': 'ON', 'đã tắt': 'OFF'}
    values['renewal_status'] = renewal.get(str(values.get('renewal_status', '')).casefold(), 'UNKNOWN')
    values['source'] = 'CapCut current subscription DOM'
    return values


def billing_history_link(page):
    link = page.get_by_role('link', name=re.compile(r'^(payment history|transaction history|invoices|lịch sử thanh toán|hóa đơn)$', re.I))
    if link.count() != 1 or not link.is_visible():
        return None
    url = link.evaluate('(link) => link.href')
    return url if origin(url) == origin(page.url) and url != page.url else None


def read_billing_history(page, url, timeout_ms, checkpoint):
    if checkpoint:
        checkpoint()
    tab = page.context.new_page()
    try:
        response = tab.goto(url, wait_until='domcontentloaded', timeout=timeout_ms)
        if not response or response.status != 200 or origin(tab.url) != origin(page.url):
            return []
        if tab.evaluate(CAPCUT_STATE_PROBE).get('verification'):
            return []
        cards = tab.get_by_role('region').or_(tab.get_by_role('article')).filter(has=tab.get_by_role(
            'heading', name=re.compile(r'^(invoice|payment receipt|hóa đơn|biên nhận thanh toán)$', re.I)))
        rows = [card.evaluate(LABELED_FIELDS, RECEIPT_LABELS) for card in cards.all()[:25] if card.is_visible()]
        return [row for row in rows if row]
    except Error:
        return []
    finally:
        tab.close()


def empty_steps():
    return {step: "NOT_RUN" for step in STEP_NAMES}


def result(status, **details):
    return {
        "status": status,
        "authenticated": None,
        "identity": None,
        "tier": None,
        "plan_label": None,
        "prices": {},
        "price_status": "NOT_READ",
        "price_source": None,
        "http_status": None,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        **details,
    }


def load_selectors(path):
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict) or set(config) - {*FIELDS, "prices"}:
        raise ValueError("Selector file must contain identity, plan, login, verification and optional prices.")
    prices = config.get("prices", {})
    if not isinstance(prices, dict) or set(prices) - PRICE_FIELDS:
        raise ValueError("Unsupported price field in selector file.")
    selectors = {name: config.get(name) for name in FIELDS}
    selectors.update({f"price.{name}": selector for name, selector in prices.items()})
    if any(not isinstance(value, str) or not value.strip() for value in selectors.values()):
        raise ValueError("Each selector must be a non-empty CSS selector.")
    return selectors


def validate_account_url(url):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname not in CAPCUT_HOSTS
            or parsed.username is not None or parsed.password is not None
            or parsed.port not in (None, 443)):
        raise ValueError("Use an HTTPS account page on www.capcut.com or capcut.com.")


def origin(url):
    parsed = urlsplit(url)
    return parsed.scheme, parsed.hostname, parsed.port or {"https": 443, "http": 80}.get(parsed.scheme)


def matches_identity(value, expected):
    if not value or not expected:
        return False
    if "@" in expected:
        return value.casefold() == expected.casefold()
    return value == expected


def evaluate_identity(observed, expected):
    """Compare observed DOM identity against expected identity, distinguishing exact vs masked email."""
    if not observed or not expected:
        return False, "MISSING"
    masked = "@" in observed and bool(EMAIL_MASK.search(observed.rsplit("@", 1)[0]))
    if not masked and matches_identity(observed, expected):
        return True, "EXACT"
    if masked and "@" in expected:
        obs_local, obs_domain = observed.strip().casefold().rsplit("@", 1)
        exp_local, exp_domain = expected.strip().casefold().rsplit("@", 1)
        if obs_domain == exp_domain:
            parts = [re.escape(part) for part in EMAIL_MASK.split(obs_local)]
            if re.fullmatch(".+".join(parts), exp_local):
                return True, "MASKED_EMAIL"
    return False, "MISMATCH"


def infer_currency(*texts):
    for text in texts:
        if not text:
            continue
        for symbol, code in CURRENCY_SYMBOLS.items():
            if symbol in text:
                return code
        match = re.search(r"\b(VND|USD|EUR|GBP|JPY)\b", text)
        if match:
            return match.group(1)
    return None


def parse_renewal_price(helper_text):
    if not helper_text:
        return None
    match = re.search(r"renews?\s+at\s+([0-9][0-9.,]*\s*[₫$€£¥]?|[₫$€£¥]\s*[0-9][0-9.,]*)", helper_text, re.IGNORECASE)
    return match.group(1).strip() if match else None


CAPCUT_UID_SNAPSHOT = """() => {
    const text = document.body?.innerText || '';
    const matches = [...text.matchAll(/^\\s*(?:User ID|ID người dùng)\\s*\\n[ \\t]*([0-9]{6,30})[ \\t]*$/gim)];
    return matches.length === 1 ? matches[0][1] : null;
}"""
CAPCUT_SETTINGS_IDENTITY_LABELS = {
    'email': 'email', 'email address': 'email', 'login email': 'email',
    'địa chỉ email': 'email', 'email đăng nhập': 'email',
}


def read_capcut_settings_identity(page, timeout_ms, checkpoint=None):
    """Read only the visible account fields on the official Settings page."""
    if timeout_ms < 2_500:
        return {}
    if checkpoint:
        checkpoint()
    deadline = monotonic() + timeout_ms / 1000
    try:
        response = page.goto(CAPCUT_SETTINGS_URL, wait_until="domcontentloaded", timeout=min(timeout_ms, 4_500))
        if not response or origin(page.url) != origin(CAPCUT_SETTINGS_URL):
            return {}
        if response.status in (403, 429):
            return {"http_status": response.status}
        if response.status != 200 or urlsplit(page.url).path.rstrip("/") != "/settings":
            return {}
        snapshot = _wait_cancellable(page, f"""() => {{
            if (location.origin !== new URL({json.dumps(CAPCUT_SETTINGS_URL)}).origin ||
                !['/settings', '/settings/'].includes(location.pathname)) return false;
            const verification = ({CAPCUT_STATE_PROBE})().verification_reason;
            if (verification) return {{verification}};
            const uid = ({CAPCUT_UID_SNAPSHOT})();
            if (!uid) return false;
            const settings = ({LABELED_FIELDS})(document.body, {json.dumps(CAPCUT_SETTINGS_IDENTITY_LABELS)});
            return {{uid, email: settings.email || null}};
        }}""", max(1, min(5_000, int((deadline - monotonic()) * 1000))), checkpoint)
        return snapshot
    except (TimeoutError, Error):
        return {}


def _wait_cancellable(page, expression, timeout_ms, checkpoint=None, polling_ms=150):
    """Wait for a JS predicate in short slices so stop/timeout tokens abort promptly."""
    if checkpoint is None:
        return page.wait_for_function(expression, timeout=timeout_ms, polling=polling_ms).json_value()
    remaining = max(1, int(timeout_ms))
    slice_ms = 750
    while remaining > 0:
        checkpoint()
        step = min(slice_ms, remaining)
        try:
            return page.wait_for_function(expression, timeout=step, polling=polling_ms).json_value()
        except TimeoutError:
            remaining -= step
    raise TimeoutError(f"Timed out after {timeout_ms}ms")


def _dismiss_capcut_onboarding_modals(page, checkpoint=None):
    """Dismiss non-destructive CapCut welcome/survey modals that cover the account avatar."""
    for _ in range(2):
        if checkpoint:
            checkpoint()
        try:
            covered = page.evaluate("""() => {
                const av = document.querySelector('.user-avatar:not(#ssr-root *)');
                if (!av) return false;
                const r = av.getBoundingClientRect();
                if (!r.width || !r.height) return false;
                const stack = document.elementsFromPoint(r.x + r.width / 2, r.y + r.height / 2);
                return stack.some(el => el.closest && (el.closest('.lv-modal-wrapper') || el.closest('[class*="zoomModal"]')));
            }""")
        except Error:
            return
        if not covered:
            return
        try:
            if page.evaluate(CAPCUT_STATE_PROBE).get('verification'):
                return
            modal_scope = page.locator('.lv-modal-wrapper:visible, [class*="zoomModal"]:visible').first
            skip = modal_scope.get_by_text(re.compile(r'^(skip|bỏ qua|not now|để sau|got it|đã hiểu)$', re.IGNORECASE)).first
            if not skip.count() or not skip.is_visible():
                return
            skip.click(timeout=2_500)
        except (TimeoutError, Error):
            return
        page.wait_for_timeout(450)


def read_capcut_account_ui(page, url, expected_identity, timeout_ms, steps, *, checkpoint=None,
                           read_uid=False, inspect_checkout=False, expected_uid='', remaining_ms=None):
    """Read authenticated CapCut web account UI (identity, membership, in-app pricing) strictly read-only."""
    allowed_origin = origin(url)
    def budget(cap, reserve=1500):
        return max(1, min(cap, remaining_ms() - reserve)) if remaining_ms else min(cap, timeout_ms)

    if checkpoint:
        checkpoint()
    steps["PAGE_LOADED"] = "RUNNING"
    try:
        response = page.goto(url, wait_until="domcontentloaded", timeout=budget(12_000))
    except TimeoutError as exc:
        steps["PAGE_LOADED"] = "FAILED"
        return result("NAVIGATION_TIMEOUT", failed_step="PAGE_LOADED", error_message=str(exc), steps=steps)
    except Error as exc:
        steps["PAGE_LOADED"] = "FAILED"
        network_code = re.search(r"net::ERR_[A-Z0-9_]+", str(exc))
        return result(
            "NAVIGATION_FAILED",
            network_code=network_code[0] if network_code else None,
            failed_step="PAGE_LOADED",
            error_message=str(exc),
            steps=steps,
        )

    http_status = response.status if response else None
    details = {"http_status": http_status, "final_url": page.url}
    if origin(page.url) != allowed_origin:
        steps["PAGE_LOADED"] = "FAILED"
        return result("UNEXPECTED_ORIGIN", failed_step="PAGE_LOADED", steps=steps, **details)
    if http_status in (403, 429):
        steps["PAGE_LOADED"] = "FAILED"
        return result("ACCESS_DENIED", failed_step="PAGE_LOADED", steps=steps, **details)
    if http_status == 401:
        steps["PAGE_LOADED"] = "OK"
        steps["SESSION_VALID"] = "FAILED"
        return result("NEEDS_LOGIN", authenticated=False, failed_step="SESSION_VALID", steps=steps, **details)
    if http_status is None or http_status >= 400:
        steps["PAGE_LOADED"] = "FAILED"
        return result("NAVIGATION_FAILED", failed_step="PAGE_LOADED", steps=steps, **details)
    steps["PAGE_LOADED"] = "OK"
    steps["SESSION_VALID"] = "RUNNING"

    # Wait for authenticated workspace shell or login/verification prompt
    probe = None
    try:
        probe = _wait_cancellable(
            page,
            f"() => {{ const s = ({CAPCUT_STATE_PROBE})(); return (s.verification || s.has_avatar || s.has_login_prompt) ? s : false; }}",
            budget(6_000),
            checkpoint=checkpoint,
            polling_ms=200,
        )
    except TimeoutError:
        try:
            probe = page.evaluate(CAPCUT_STATE_PROBE)
        except Error as exc:
            steps["SESSION_VALID"] = "FAILED"
            return result("DOM_READ_FAILED", failed_step="SESSION_VALID", error_message=str(exc), steps=steps, **details)
    except Error as exc:
        steps["SESSION_VALID"] = "FAILED"
        return result("DOM_READ_FAILED", failed_step="SESSION_VALID", error_message=str(exc), steps=steps, **details)

    details["final_url"] = probe.get("url") or page.url
    details["page_title"] = probe.get("title")
    if origin(details["final_url"]) != allowed_origin:
        steps["SESSION_VALID"] = "FAILED"
        return result("UNEXPECTED_ORIGIN", failed_step="SESSION_VALID", steps=steps, **details)
    if probe.get("verification"):
        steps["SESSION_VALID"] = "BLOCKED"
        return result("VERIFICATION_REQUIRED", failed_step="SESSION_VALID", steps=steps,
                      verification_reason=probe.get("verification_reason"), **details)
    if not probe.get("has_avatar"):
        steps["SESSION_VALID"] = "FAILED"
        public_redirect = probe.get("public_landing") and urlsplit(url).path != '/'
        status = "NEEDS_LOGIN" if public_redirect or probe.get("has_login_prompt") or "/login" in details["final_url"].lower() else "IDENTITY_NOT_VISIBLE"
        details["session_reason"] = "PUBLIC_REDIRECT" if public_redirect else "AUTHENTICATION_NOT_CONFIRMED"
        return result(status, authenticated=False if status == "NEEDS_LOGIN" else None, failed_step="SESSION_VALID", steps=steps, **details)
    steps["SESSION_VALID"] = "OK"

    if checkpoint:
        checkpoint()
    # Open account dropdown menu (read-only) to read identity and VIP indicator
    steps["IDENTITY_VERIFIED"] = "RUNNING"
    try:
        # Dismiss CapCut first-login survey/welcome modals if covering the avatar,
        # while still letting Playwright wait cleanly for SSR hydration to settle.
        _dismiss_capcut_onboarding_modals(page, checkpoint=checkpoint)
        avatar = page.locator('.user-avatar:not(#ssr-root *)')
        target = avatar.first if avatar.count() else page.locator(".user-avatar, .lv-avatar").first
        try:
            target.click(timeout=budget(6_000))
        except TimeoutError:
            _dismiss_capcut_onboarding_modals(page, checkpoint=checkpoint)
            avatar = page.locator('.user-avatar:not(#ssr-root *)')
            target = avatar.first if avatar.count() else page.locator(".user-avatar, .lv-avatar").first
            target.click(timeout=budget(8_000))
        menu = _wait_cancellable(
            page,
            f"() => {{ const m = ({CAPCUT_MENU_SNAPSHOT})(); return (m.email || m.display_name || m.has_sign_out) ? m : false; }}",
            budget(5_000),
            checkpoint=checkpoint,
            polling_ms=150,
        )
    except (TimeoutError, Error) as exc:
        steps["IDENTITY_VERIFIED"] = "FAILED"
        return result(
            "IDENTITY_NOT_VISIBLE",
            authenticated=True,
            failed_step="IDENTITY_VERIFIED",
            error_message=str(exc),
            steps=steps,
            **details,
        )

    observed_email = menu.get("email")
    display_name = menu.get("display_name")
    matched, match_type = evaluate_identity(observed_email, expected_identity)
    details["display_name"] = display_name
    if observed_email and not matched:
        steps["IDENTITY_VERIFIED"] = "FAILED"
        return result(
            "IDENTITY_MISMATCH",
            authenticated=True,
            observed_identity=observed_email,
            identity_match_type=match_type,
            failed_step="IDENTITY_VERIFIED",
            steps=steps,
            **details,
        )
    if read_uid or inspect_checkout or expected_uid or (not observed_email and allowed_origin == origin(CAPCUT_SETTINGS_URL)):
        identity_page = page.context.new_page()
        try:
            settings = read_capcut_settings_identity(identity_page, budget(8_000), checkpoint=checkpoint)
        finally:
            identity_page.close()
        if settings.get("verification"):
            steps["IDENTITY_VERIFIED"] = "BLOCKED"
            return result("VERIFICATION_REQUIRED", authenticated=True, failed_step="IDENTITY_VERIFIED",
                          verification_reason=settings["verification"], steps=steps, **details)
        if settings.get("http_status"):
            steps["IDENTITY_VERIFIED"] = "BLOCKED"
            return result("ACCESS_DENIED", authenticated=True, failed_step="IDENTITY_VERIFIED", steps=steps,
                          **(details | {"http_status": settings["http_status"]}))
        uid = settings.get("uid")
        if uid:
            details["account_uid"] = uid
        if expected_uid and uid != expected_uid:
            steps["IDENTITY_VERIFIED"] = "FAILED"
            return result("IDENTITY_MISMATCH" if uid else "IDENTITY_NOT_VISIBLE", authenticated=True,
                          failed_step="IDENTITY_VERIFIED", error_message="UID_MISMATCH" if uid else "UID_NOT_VISIBLE",
                          steps=steps, **details)
        settings_email = settings.get("email")
        if uid and settings_email and allowed_origin == origin(CAPCUT_SETTINGS_URL):
            settings_matches, settings_type = evaluate_identity(settings_email, expected_identity)
            if not settings_matches:
                steps["IDENTITY_VERIFIED"] = "FAILED"
                return result("IDENTITY_MISMATCH", authenticated=True, failed_step="IDENTITY_VERIFIED",
                              steps=steps, **details)
            if settings_type == "EXACT" or not observed_email:
                observed_email, match_type = settings_email, settings_type
                details["identity_source"] = "CAPCUT_SETTINGS"
    if not observed_email:
        steps["IDENTITY_VERIFIED"] = "FAILED"
        return result("IDENTITY_NOT_VISIBLE", authenticated=True, failed_step="IDENTITY_VERIFIED", steps=steps, **details)
    details["identity_match_type"] = match_type
    details["exact_email_exposed"] = match_type == "EXACT"
    steps["IDENTITY_VERIFIED"] = "OK"

    exact_billing_identity = match_type == 'EXACT' and bool(details.get('account_uid'))
    history_url = billing_history_link(page) if exact_billing_identity and not inspect_checkout else None
    if checkpoint:
        checkpoint()
    # Read membership from menu signal, then open read-only Subscription modal to verify Current plan & prices
    menu_tier = "FREE" if menu.get("not_vip") else "PRO" if menu.get("vip") else None
    modal_data = None
    modal_error = None
    steps["MEMBERSHIP_READ"] = "RUNNING"
    try:
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        upgrade_trigger = page.locator("button.credit-section").first
        if upgrade_trigger.count() > 0 and (not remaining_ms or remaining_ms() > 3_000):
            upgrade_trigger.click(timeout=budget(4_000))
            modal_data = _wait_cancellable(
                page,
                f"() => {{ const m = ({CAPCUT_MODAL_SNAPSHOT})(); return (m && m.plans && m.plans.length > 0) ? m : false; }}",
                budget(5_000),
                checkpoint=checkpoint,
                polling_ms=200,
            )
    except (TimeoutError, Error) as exc:
        modal_error = str(exc)

    plan_label = None
    tier = menu_tier
    plans = (modal_data or {}).get("plans") or []
    current_plans = [plan for plan in plans
                     if (plan.get("action_text") or "").casefold() in {"current plan", "gói hiện tại"}]
    current_plan = current_plans[0] if len(current_plans) == 1 else None
    if current_plan and current_plan.get("title"):
        plan_label = current_plan["title"]
        tier = LABELS.get(plan_label.casefold())
    elif menu_tier:
        plan_label = "Free" if menu_tier == "FREE" else "Pro"

    # A Free menu badge alone does not establish subscription absence. Require
    # the account's explicit Current plan card in this Web management surface.
    subscription = {
        "state": "UNKNOWN", "read_status": "PARTIAL",
        "source": "CapCut Web current plan",
    }
    if current_plan and tier in LABELS.values():
        subscription["state"] = "NONE_ACTIVE" if tier == "FREE" else "ACTIVE"
        subscription["read_status"] = "PASS" if tier == "FREE" else "PARTIAL"
    details["subscription"] = subscription

    if tier:
        steps["MEMBERSHIP_READ"] = "OK"
    else:
        steps["MEMBERSHIP_READ"] = "FAILED"

    prices = {}
    price_status = "NOT_VISIBLE"
    price_source = None
    pro_plan = next((plan for plan in plans if (plan.get("title") or "").casefold() == "pro"), None)
    if pro_plan:
        original = pro_plan.get("original_price")
        offer_or_purchase = pro_plan.get("price")
        billing_cycle = pro_plan.get("price_suffix")
        helper = pro_plan.get("helper")
        renewal = parse_renewal_price(helper)
        currency = infer_currency(offer_or_purchase, original, helper)
        if original:
            prices["original"] = original
        if offer_or_purchase:
            prices["offer" if original and original != offer_or_purchase else "purchase"] = offer_or_purchase
            prices["purchase"] = offer_or_purchase
        if renewal:
            prices["renewal"] = renewal
        if currency:
            prices["currency"] = currency
        if billing_cycle:
            prices["billing_cycle"] = billing_cycle
        if helper:
            prices["terms"] = helper
        if modal_data.get("active_tab"):
            prices["active_tab"] = modal_data["active_tab"]
        if modal_data.get("active_tab_badge"):
            prices["active_tab_badge"] = modal_data["active_tab_badge"]
        if prices.get("purchase"):
            price_status = "READ"
            price_source = "account_upgrade_modal"
            steps["PRICE_READ"] = "OK"
        else:
            steps["PRICE_READ"] = "FAILED"
    else:
        steps["PRICE_READ"] = "FAILED"
        if modal_error:
            details["price_error"] = modal_error

    # Read only explicitly marked current subscription details. Offered product
    # cards are excluded from this observation.
    current_details = page.locator('.subscriptionModal-wrapper .subscription-details')
    if current_details.count() == 1 and current_details.is_visible():
        details['subscription'].update(read_subscription_dom(current_details))

    if exact_billing_identity and not inspect_checkout and (not remaining_ms or remaining_ms() > 6_000):
        history_url = history_url or billing_history_link(page)
        if history_url:
            details['billing_receipts'] = read_billing_history(page, history_url, budget(5_000), checkpoint)

    if inspect_checkout:
        if exact_billing_identity:
            try:
                details["checkout"] = read_capcut_checkout(page, budget(8_000), checkpoint=checkpoint)
            except Error:
                details["checkout"] = {"status": "FAILED", "scope": "UNKNOWN",
                                       "reason": "CHECKOUT_DOM_READ_FAILED"}
        else:
            details["checkout"] = {"status": "NOT_RUN", "scope": "UNKNOWN",
                                   "reason": "IDENTITY_NOT_VERIFIED_FOR_CHECKOUT"}

    overall = "OK" if tier and price_status == "READ" and not inspect_checkout else "PARTIAL"
    return result(
        overall,
        authenticated=True,
        identity=observed_email,
        tier=tier,
        plan_label=plan_label,
        prices=prices,
        price_status=price_status,
        price_source=price_source,
        steps=steps,
        **details,
    )


CHECKOUT_GUARD = """() => {
    const text = document.body?.innerText || '';
    const security = /we've noticed some unusual activity in your account/i.test(text) &&
        /you can't proceed for the moment/i.test(text);
    const captcha = [...document.querySelectorAll(
        'iframe[src*="captcha"], [class*="captcha-verify"], [class*="secsdk-captcha"]'
    )].some(e => e.checkVisibility());
    const login = [...document.querySelectorAll('[role="dialog"]')].some(
        e => e.checkVisibility() && /^(sign in|log in|đăng nhập)$/im.test(e.innerText || '')
    );
    const mfa = [...document.querySelectorAll('[role="dialog"]')].some(
        e => e.checkVisibility() &&
        /two.factor authentication|two.step verification|multi.factor authentication|xác thực hai bước|xác thực nhiều bước/i.test(e.innerText || '')
    );
    const otp = [...document.querySelectorAll('input[autocomplete="one-time-code"]')].some(e => e.checkVisibility());
    return {security, captcha, login, mfa, otp};
}"""


def read_capcut_checkout(page, timeout_ms, checkpoint=None):
    """Open the observed Pro Upgrade entry. Never activate a payment control."""
    def guarded_result(signals):
        if signals["security"]:
            return {"status": "ACCESS_DENIED", "scope": "UNKNOWN",
                    "reason": "CAPCUT_ACCOUNT_SECURITY_RESTRICTION"}
        if signals["captcha"]:
            return {"status": "VERIFICATION_REQUIRED", "scope": "UNKNOWN", "reason": "CAPTCHA"}
        if signals.get("otp"):
            return {"status": "VERIFICATION_REQUIRED", "scope": "UNKNOWN", "reason": "OTP_REQUIRED"}
        if signals.get("mfa"):
            return {"status": "VERIFICATION_REQUIRED", "scope": "UNKNOWN", "reason": "MFA"}
        if signals["login"]:
            return {"status": "NEEDS_LOGIN", "scope": "UNKNOWN", "reason": "CHECKOUT_SIGN_IN"}
        return None

    if checkpoint:
        checkpoint()
    blocked = guarded_result(page.evaluate(CHECKOUT_GUARD))
    if blocked:
        return blocked
    # Select exactly the currently observed Pro product's Upgrade entry.
    sections = page.locator('.subscriptionModal-wrapper section.subscriptionProductSection')
    product = sections.filter(has=page.locator('.subscriptionProductSection-title',
                                              has_text=re.compile(r'^Pro$')))
    entry = product.get_by_role('button', name='Upgrade', exact=True)
    if entry.count() > 1:
        return {"status": "FAILED", "scope": "UNKNOWN", "reason": "AMBIGUOUS_UPGRADE_SELECTOR"}
    if entry.count() == 0 or not entry.is_visible():
        return {"status": "NOT_VISIBLE", "scope": "UNKNOWN", "reason": "UPGRADE_ENTRY_NOT_VISIBLE"}
    navigation_status = []
    initial_origin = origin(page.url)
    entry_clicked = False
    heading = page.get_by_role('heading', name=re.compile(r'^(checkout|order summary|payment summary|thanh toán|tóm tắt đơn hàng)$', re.I))
    summary = page.get_by_role('dialog').or_(page.get_by_role('region')).filter(has=heading)
    if any(candidate.is_visible() for candidate in summary.all()):
        return {"status": "PARTIAL", "scope": "UNKNOWN", "reason": "CHECKOUT_ALREADY_VISIBLE"}

    def document_response(response):
        if (response.request.resource_type == 'document' and response.frame == page.main_frame):
            navigation_status.append(response.status)

    def navigation_denial():
        code = navigation_status[-1] if navigation_status else None
        if code in (403, 429):
            return {"status": "ACCESS_DENIED", "scope": "UNKNOWN", "reason": f"HTTP_{code}"}
        if code == 401:
            return {"status": "NEEDS_LOGIN", "scope": "UNKNOWN", "reason": "HTTP_401"}
        return None

    page.on('response', document_response)
    try:
        if checkpoint:
            checkpoint()
        blocked = guarded_result(page.evaluate(CHECKOUT_GUARD))
        if blocked:
            return blocked
        entry.click(timeout=min(timeout_ms, 5_000))
        entry_clicked = True
        signals = _wait_cancellable(
            page, f"() => {{ const s = ({CHECKOUT_GUARD})(); return "
            "(s.security || s.captcha || s.login || s.mfa || s.otp || "
            "[...document.querySelectorAll('h1,h2,h3,[role=heading]')].some(e => e.checkVisibility() && "
            "/^(checkout|order summary|payment summary|thanh toán|tóm tắt đơn hàng)$/i.test(e.innerText.trim()))) ? s : false; }",
            min(timeout_ms, 5_000), checkpoint=checkpoint,
        )
    except Error as error:
        denied = navigation_denial()
        if denied:
            return denied
        try:
            signals = page.evaluate(CHECKOUT_GUARD)
        except Error:
            signals = None
        if signals and (blocked := guarded_result(signals)):
            return blocked
        if not (signals is not None and entry_clicked and isinstance(error, TimeoutError)):
            network = re.search(r'net::ERR_[A-Z0-9_]+', str(error))
            reason = 'UPGRADE_ENTRY_TIMEOUT' if isinstance(error, TimeoutError) else 'CHECKOUT_DOM_READ_FAILED'
            return {"status": "FAILED", "scope": "UNKNOWN", "reason": network[0] if network else reason}
    finally:
        page.remove_listener('response', document_response)
    denied = navigation_denial()
    if denied:
        return denied
    blocked = guarded_result(signals)
    if blocked:
        return blocked
    if origin(page.url) != initial_origin:
        return {"status": "PARTIAL", "scope": "UNKNOWN", "reason": "CHECKOUT_ORIGIN_CHANGED"}
    if summary.count() == 1 and summary.is_visible():
        fields = summary.evaluate(LABELED_FIELDS, CHECKOUT_LABELS)
        if fields.get('total') and fields.get('plan') and fields.get('period'):
            return {"status": "CANDIDATE", "scope": "UNKNOWN", "fields": fields}
        return {"status": "PRICE_UNKNOWN", "scope": "UNKNOWN", "reason": "CHECKOUT_FIELDS_MISSING"}
    return {"status": "PARTIAL", "scope": "UNKNOWN", "reason": "FINAL_CHECKOUT_SOURCE_NOT_VERIFIED"}


def read_account(page, url, selectors, expected_identity, timeout_ms):
    allowed_origin = origin(url)
    try:
        response = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
    except TimeoutError:
        return result("NAVIGATION_TIMEOUT")
    except Error as exc:
        network_code = re.search(r"net::ERR_[A-Z0-9_]+", str(exc))
        return result("NAVIGATION_FAILED", network_code=network_code[0] if network_code else None)

    if origin(page.url) != allowed_origin:
        return result("UNEXPECTED_ORIGIN")
    http_status = response.status if response else None
    details = {"http_status": http_status}
    if http_status in (403, 429):
        return result("ACCESS_DENIED", **details)
    if http_status == 401:
        return result("NEEDS_LOGIN", authenticated=False, **details)
    if http_status is None or http_status >= 400:
        return result("NAVIGATION_FAILED", **details)

    source = {"selectors": selectors, "url": url}
    try:
        try:
            snapshot = page.wait_for_function(
                f"source => ({SNAPSHOT})(source, true)",
                arg=source, timeout=timeout_ms, polling=100,
            ).json_value()
        except TimeoutError:
            snapshot = page.evaluate(f"source => ({SNAPSHOT})(source, false)", source)
    except Error:
        return result("DOM_READ_FAILED", **details)

    if snapshot.get("unexpected_origin") or origin(page.url) != allowed_origin:
        return result("UNEXPECTED_ORIGIN", **details)
    if "invalid_selector" in snapshot:
        return result("INVALID_SELECTOR", field=snapshot["invalid_selector"], **details)
    if snapshot["verification"]:
        return result("VERIFICATION_REQUIRED", **details)
    identity = snapshot["identity"]
    if not identity:
        if snapshot["login"]:
            return result("NEEDS_LOGIN", authenticated=False, **details)
        return result("IDENTITY_NOT_VISIBLE", **details)
    if not matches_identity(identity, expected_identity):
        return result("IDENTITY_MISMATCH", **details)

    label = snapshot["plan"]
    tier = LABELS.get(label.casefold()) if label else None
    price_keys = [name for name in selectors if name.startswith("price.")]
    prices = {name.removeprefix("price."): snapshot[name] for name in price_keys if snapshot[name]}
    if not price_keys:
        price_status = "NOT_REQUESTED"
    elif not prices:
        price_status = "NOT_VISIBLE"
    else:
        price_status = "READ" if len(prices) == len(price_keys) else "PARTIAL"
    return result(
        "OK" if tier and price_status in {"NOT_REQUESTED", "READ"} else "PARTIAL",
        authenticated=True, identity=identity, tier=tier, plan_label=label,
        prices=prices, price_status=price_status,
        price_source="account_ui" if prices else None, **details,
    )


def fixture_handler():
    class AccountFixture(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            status = 200
            cookie = None
            signed_in = "poc_session=demo" in (self.headers.get("Cookie") or "").split("; ")
            if self.path == "/seed":
                cookie = "poc_session=demo; Max-Age=3600; Path=/; HttpOnly; SameSite=Lax"
                body = "Session created"
            elif self.path == "/verification":
                body = '<main id="verification">Verification required</main>'
            elif self.path == "/forbidden":
                status, body = 403, "Forbidden"
            elif self.path == "/unavailable":
                status, body = 503, "Service unavailable"
            elif not signed_in:
                body = '<main id="login">Sign in</main>'
            else:
                label = {"/pro": "CapCut Pro", "/free": "Free", "/unknown": "Unrecognized plan"}.get(self.path)
                body = '<main><div id="identity">checker@example.test</div>'
                if label:
                    body += (
                        "<script>setTimeout(() => document.querySelector('main')"
                        f".insertAdjacentHTML('beforeend', '<div id=plan>{label}</div>'), 250)</script>"
                    )
                if self.path == "/pro":
                    body += '<div id="renewal">$19.99 / month</div>'
                body += '<div id="offer" hidden>$0.01</div></main>'

            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(body.encode())

    return AccountFixture


def self_test(playwright):
    selectors = {name: f"#{name}" for name in FIELDS}
    expected = "checker@example.test"
    cases = [
        ("recovered_pro", "/pro", {"price.renewal": "#renewal"}, expected,
         {"status": "OK", "authenticated": True, "identity": expected, "tier": "PRO",
          "prices": {"renewal": "$19.99 / month"}, "price_status": "READ"}),
        ("free_without_price", "/free", {"price.offer": "#offer"}, expected,
         {"status": "PARTIAL", "tier": "FREE", "prices": {}, "price_status": "NOT_VISIBLE"}),
        ("partially_visible_prices", "/pro", {"price.renewal": "#renewal", "price.offer": "#offer"}, expected,
         {"status": "PARTIAL", "tier": "PRO", "prices": {"renewal": "$19.99 / month"}, "price_status": "PARTIAL"}),
        ("unknown_plan", "/unknown", {}, expected, {"status": "PARTIAL", "tier": None, "plan_label": "Unrecognized plan"}),
        ("missing_plan", "/missing", {}, expected, {"status": "PARTIAL", "tier": None, "plan_label": None}),
        ("identity_mismatch", "/pro", {}, "different@example.test",
         {"status": "IDENTITY_MISMATCH", "identity": None, "prices": {}}),
        ("verification", "/verification", {}, expected, {"status": "VERIFICATION_REQUIRED", "identity": None}),
        ("access_denied", "/forbidden", {}, expected, {"status": "ACCESS_DENIED", "http_status": 403}),
        ("service_unavailable", "/unavailable", {}, expected, {"status": "NAVIGATION_FAILED", "http_status": 503}),
    ]
    with ThreadingHTTPServer(("127.0.0.1", 0), fixture_handler()) as server, TemporaryDirectory() as profile:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        checks = {}
        try:
            launch = {"channel": "msedge", "headless": True, "timeout": 15_000}
            with playwright.chromium.launch_persistent_context(profile, **launch) as context:
                browser_version = context.browser.version
                page = context.pages[0] if context.pages else context.new_page()
                checks["signed_out"] = read_account(page, f"{base}/pro", selectors, expected, 1_500)
                page.goto(f"{base}/seed")
            with playwright.chromium.launch_persistent_context(profile, **launch) as context:
                page = context.pages[0] if context.pages else context.new_page()
                for name, path, extra, identity, _ in cases:
                    checks[name] = read_account(page, f"{base}{path}", selectors | extra, identity, 1_500)
        finally:
            server.shutdown()
            thread.join()

    criteria = {"signed_out": {"status": "NEEDS_LOGIN", "authenticated": False}}
    criteria.update({name: values for name, _, _, _, values in cases})
    failures = [name for name, values in criteria.items()
                if any(checks[name].get(key) != value for key, value in values.items())]
    return {"status": "FAIL" if failures else "PASS", "source": "loopback_fixture",
            "browser": "msedge", "browser_version": browser_version, "headless": True,
            "failed_checks": failures, "checks": checks}


def live_check(playwright, args):
    steps = empty_steps()
    try:
        validate_account_url(args.url)
        profile = args.profile.resolve(strict=True)
        if not (profile / "Local State").is_file():
            raise ValueError("Point --profile to an existing dedicated Edge/Chromium user-data directory.")
        if not args.expected_identity.strip() or args.timeout_ms < 1:
            raise ValueError("Supply an expected identity and a positive timeout.")
        selectors = load_selectors(args.selectors) if args.selectors else None
    except (OSError, ValueError) as exc:
        message = str(exc) if type(exc) is ValueError else f"{type(exc).__name__}: {exc}"
        steps["PROFILE_LOADED"] = "FAILED"
        return result("INVALID_INPUT", failed_step="PROFILE_LOADED", error_message=message, detail=message, steps=steps)

    launch_kwargs = {"headless": True, "timeout": args.timeout_ms, "viewport": {"width": 1440, "height": 900}}
    if args.browser == "msedge":
        launch_kwargs["channel"] = "msedge"

    try:
        context = playwright.chromium.launch_persistent_context(profile, **launch_kwargs)
    except Error as exc:
        steps["BROWSER_STARTED"] = "FAILED"
        steps["PROFILE_LOADED"] = "FAILED"
        return result(
            "PROFILE_OPEN_FAILED",
            browser=args.browser,
            headless=True,
            failed_step="BROWSER_STARTED",
            error_message=str(exc),
            steps=steps,
        )

    browser_version = context.browser.version if context.browser else None
    steps["BROWSER_STARTED"] = "OK"
    steps["PROFILE_LOADED"] = "OK"
    close_error = None
    try:
        page = context.pages[0] if context.pages else context.new_page()
        if selectors is not None:
            output = read_account(page, args.url, selectors, args.expected_identity.strip(), args.timeout_ms)
            output["steps"] = steps
        else:
            output = read_capcut_account_ui(page, args.url, args.expected_identity.strip(), args.timeout_ms, steps)
    finally:
        try:
            context.close()
        except Error as exc:
            close_error = str(exc)

    output["browser"] = args.browser
    output["browser_version"] = browser_version
    output["headless"] = True
    output["profile"] = str(profile)
    if close_error:
        steps["COMPLETED"] = "FAILED"
        output["close_error"] = close_error
    else:
        steps["COMPLETED"] = "OK"
    output["steps"] = steps
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("self-test", help="Test session reuse and DOM extraction against a loopback fixture.")
    live = modes.add_parser("live", help="Read a CapCut account page within authorized Playwright scope.")
    live.add_argument("--url", default=DEFAULT_CAPCUT_URL)
    live.add_argument("--profile", required=True, type=Path)
    live.add_argument("--selectors", type=Path, default=None)
    live.add_argument("--expected-identity", required=True)
    live.add_argument("--browser", choices=("msedge", "chromium"), default="msedge")
    live.add_argument("--timeout-ms", type=int, default=25_000)
    args = parser.parse_args()
    try:
        with sync_playwright() as playwright:
            output = self_test(playwright) if args.mode == "self-test" else live_check(playwright, args)
    except (Error, OSError) as exc:
        output = result("RUNTIME_ERROR", error_type=type(exc).__name__, error_message=str(exc))
    print(json.dumps(output, ensure_ascii=True, indent=2))
    return 0 if output["status"] in {"OK", "PASS"} else 2 if output["status"] == "PARTIAL" else 1


if __name__ == "__main__":
    sys.exit(main())
