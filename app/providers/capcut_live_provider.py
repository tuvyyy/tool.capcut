"""Read-only InspectionProvider adapter reusing tools.background_account_checker."""

import re
from time import monotonic
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeout, sync_playwright

from app.core.price_parser import parse_prices
from app.core.quote import currency_code, parse_quote_price
from app.core.state_machine import Platform, WorkflowError
from app.providers.subscription_provider import parse_subscription_fields
from app.providers.inspection_provider import AccountInspection, RetryableInspectionError, VerificationRequired
from app.services.browser import ACTIVE as BROWSER_ACTIVE, Browser
from app.services.profile_lease import ProfileLease
from app.services.inspection_progress import InspectionProgress
from tools.background_account_checker import (
    DEFAULT_CAPCUT_URL,
    empty_steps,
    CAPCUT_STATE_PROBE,
    read_capcut_account_ui,
    validate_account_url,
)


PROFILE_KEY_RE = re.compile(r'(account-\d+|profile-[a-f0-9]{32})')
MODAL_SOURCE_LABEL = 'CapCut Web (Edge headless chỉ đọc · giá hiển thị modal, chưa phải checkout cuối)'
ACCOUNT_SOURCE_LABEL = 'CapCut Web (Edge headless chỉ đọc · trạng thái tài khoản)'


def parse_dom_money(raw_text, fallback_currency=None):
    """Parse a raw price string from CapCut DOM into (minor_int, currency) without hardcoded values."""
    if not raw_text:
        return None, fallback_currency
    candidates = parse_prices([str(raw_text)])
    if not candidates:
        return None, fallback_currency
    candidate = candidates[0]
    currency = candidate.currency or fallback_currency
    if not currency:
        return None, None
    try:
        code = currency_code(currency)
        amount = parse_quote_price(candidate.amount, code)
    except WorkflowError:
        return None, None
    return amount, code


def parse_dom_period(billing_cycle, active_tab=None, terms=None):
    """Map CapCut billing cycle text to AccRe billing period enum."""
    combined = ' '.join(filter(None, (billing_cycle, active_tab, terms))).casefold()
    if not combined:
        return None
    if 'one month' in combined or 'one year' in combined:
        return 'FIXED'
    if '/month' in combined or 'monthly' in combined or 'per month' in combined or 'first month' in combined:
        return 'MONTHLY'
    if '/year' in combined or 'yearly' in combined or 'per year' in combined or 'annually' in combined:
        return 'YEARLY'
    if '/week' in combined or 'weekly' in combined or 'per week' in combined:
        return 'WEEKLY'
    return None


def map_checker_output(account, raw):
    """Convert raw output dict from tools.background_account_checker into a validated AccountInspection."""
    status = raw.get('status')
    if status == 'NEEDS_LOGIN':
        raise VerificationRequired('EXPIRED' if raw.get('session_reason') == 'PREVIOUSLY_VALID' else 'NEEDS_LOGIN')
    if status == 'VERIFICATION_REQUIRED':
        raise VerificationRequired('CAPTCHA')
    if status == 'ACCESS_DENIED':
        code = raw.get('http_status')
        raise VerificationRequired(f'HTTP_{code}' if code in (403, 429) else 'ACCESS_DENIED')
    if status == 'IDENTITY_MISMATCH':
        raise VerificationRequired('SECURITY')
    if status == 'NAVIGATION_TIMEOUT':
        raise TimeoutError(raw.get('error_message') or 'Hết thời gian tải trang CapCut.')
    if status == 'NAVIGATION_FAILED':
        http_status = raw.get('http_status')
        if http_status is None or http_status >= 500:
            raise RetryableInspectionError(raw.get('error_message') or 'Kết nối tới CapCut tạm thời gián đoạn.')
        raise WorkflowError(f'Không tải được trang tài khoản CapCut (HTTP {http_status}).')
    if status in {'UNEXPECTED_ORIGIN', 'DOM_READ_FAILED', 'IDENTITY_NOT_VISIBLE', 'PROFILE_OPEN_FAILED', 'RUNTIME_ERROR'}:
        detail = raw.get('error_message') or status
        raise WorkflowError(f'Không đọc được DOM tài khoản CapCut ({detail}).')
    if status not in {'OK', 'PARTIAL'}:
        raise WorkflowError(f'Trạng thái đọc tài khoản không được hỗ trợ ({status}).')

    match_type = raw.get('identity_match_type') or 'UNKNOWN'
    if match_type == 'EXACT':
        identity_level = 'EXACT'
    elif match_type == 'MASKED_EMAIL':
        identity_level = 'MASKED_EMAIL'
    elif match_type == 'MISMATCH':
        raise VerificationRequired('SECURITY')
    else:
        identity_level = 'UNKNOWN'

    raw_tier = (raw.get('tier') or '').upper()
    membership = raw_tier if raw_tier in {'FREE', 'STANDARD', 'PRO', 'ULTRA', 'TEAMS'} else 'UNKNOWN'

    plan_label = (raw.get('plan_label') or '').strip()
    if not plan_label:
        plan_label = 'Free' if membership == 'FREE' else ('CapCut Pro' if membership == 'PRO' else 'UNKNOWN')

    prices = raw.get('prices') or {}
    fallback_currency = prices.get('currency')
    original_int, orig_currency = parse_dom_money(prices.get('original'), fallback_currency)
    purchase_raw = prices.get('offer') or prices.get('purchase')
    purchase_int, purchase_currency = parse_dom_money(purchase_raw, orig_currency or fallback_currency)
    renewal_int, renewal_currency = parse_dom_money(prices.get('renewal'), purchase_currency or orig_currency or fallback_currency)

    if len({c for c in (orig_currency, purchase_currency, renewal_currency, fallback_currency) if c}) > 1:
        raise WorkflowError('Giá đọc được có tiền tệ không nhất quán.')

    currency = purchase_currency or orig_currency or renewal_currency or (
        currency_code(fallback_currency) if fallback_currency else None
    )
    period = parse_dom_period(prices.get('billing_cycle'), prices.get('active_tab'), prices.get('terms'))

    price_source = raw.get('price_source')
    price_scope = 'MODAL_DISPLAY' if price_source == 'account_upgrade_modal' else 'UNKNOWN'

    original_price = original_int
    offer_price = purchase_int if prices.get('offer') else None
    renewal_price = renewal_int
    promotion = 'UNKNOWN'
    if original_int is not None and offer_price is not None and offer_price < original_int:
        promotion = 'FOUND'
    elif raw.get('promotion') == 'ABSENT':
        promotion = 'ABSENT'

    subscription = parse_subscription_fields(raw.get('subscription') or {})
    completeness = 'COMPLETE' if (
        raw.get('status') == 'OK' and membership != 'UNKNOWN' and identity_level == 'EXACT'
        and promotion != 'UNKNOWN' and renewal_price is not None
        and purchase_int is not None and period is not None
    ) else 'PARTIAL'

    observed_uid = str(raw.get('account_uid') or '').strip()
    expected_uid = str(getattr(account, 'capcut_uid', '') or '').strip()
    source = MODAL_SOURCE_LABEL if price_scope == 'MODAL_DISPLAY' else ACCOUNT_SOURCE_LABEL

    inspection = AccountInspection(
        email=account.email,
        membership=membership,
        plan=plan_label,
        promotion=promotion,
        platform=Platform.WEB,
        source=source,
        currency=currency,
        period=period,
        original_price=original_price,
        offer_price=offer_price,
        renewal_price=renewal_price,
        renewal_status=(raw.get('subscription') or {}).get('renewal_status', 'UNKNOWN'),
        session_status='VALID' if raw.get('authenticated') else 'UNKNOWN',
        identity_level=identity_level,
        observed_identity=str(raw.get('identity') or ''),
        observed_name=str(raw.get('display_name') or ''),
        account_uid=observed_uid,
        price_scope=price_scope,
        terms=str(prices.get('terms') or ''),
        purchase_price=purchase_int, completeness=completeness, **subscription,
        checkout_read_status=(raw.get('checkout') or {}).get('status', 'NOT_RUN'),
        checkout_reason=(raw.get('checkout') or {}).get('reason', ''),
        read_detail=('MODAL_READ_FAILED' if raw.get('price_error') else
                     'MODAL_PRICE_NOT_VISIBLE' if not raw.get('price_source') else ''),
    )
    return inspection.checked(account.email, expected_uid=expected_uid)


class CapCutLiveProvider:
    """Background read-only CapCut account inspector reusing tools.background_account_checker."""

    def __init__(self, profile_root, browser=None, *, url=DEFAULT_CAPCUT_URL, executable=None, read_uid=True):
        validate_account_url(url)
        self.profile_root = Path(profile_root)
        self.browser = browser
        self.url = url
        self.executable = Path(executable) if executable else None
        self.read_uid = read_uid

    def _resolve_profile(self, account, create=False):
        key = getattr(account, 'profile_key', '') or ''
        if not PROFILE_KEY_RE.fullmatch(key):
            raise WorkflowError('Khóa hồ sơ trình duyệt không hợp lệ.')
        if self.browser is not None and self.browser.state(account.id) in BROWSER_ACTIVE:
            raise WorkflowError('PROFILE_BUSY · Hồ sơ trình duyệt đang mở. Đóng cửa sổ trước khi kiểm tra nền.')
        profile_dir = (self.profile_root / key).resolve()
        if not create and not (profile_dir / 'Local State').is_file():
            raise VerificationRequired('PROFILE_NOT_CREATED')
        return profile_dir

    def _resolve_executable(self, account=None):
        preferred = getattr(account, 'session_browser', 'UNKNOWN')
        return self.executable or (Browser._executable(preferred) if preferred in {'msedge', 'chrome'}
                                   else Browser._executable())

    def _timeout_ms(self, token):
        return max(1_000, int(token.remaining() * 1000))

    def inspect(self, account, token) -> AccountInspection:
        return self._inspect(account, token, checkout=False)

    def setup_session(self, account, token) -> AccountInspection:
        """Owner signs in once, then the closed profile is verified headlessly."""
        token.report('PROFILE_RESOLVED')
        profile = self._resolve_profile(account, create=True)
        executable = self._resolve_executable(account)
        with ProfileLease(profile):
            token.report('PROFILE_RESOLVED', outcome='OK', browser=executable.stem.lower(),
                         session_state='PROFILE_CREATED' if (profile / 'Local State').exists()
                         else 'PROFILE_NOT_CREATED')
            with sync_playwright() as playwright:
                token.report('BROWSER_STARTED', outcome='OWNER_SIGN_IN')
                context = playwright.chromium.launch_persistent_context(
                    str(profile), executable_path=str(executable), headless=False, chromium_sandbox=True,
                    timeout=min(15_000, self._timeout_ms(token)), viewport={'width': 1440, 'height': 900})
                token.report('BROWSER_STARTED', outcome='OK', session_state='PROFILE_CREATED')
                try:
                    page = context.pages[0] if context.pages else context.new_page()
                    token.report('PAGE_LOADED')
                    started = monotonic()
                    page.goto(self.url, wait_until='domcontentloaded', timeout=min(15_000, self._timeout_ms(token)))
                    token.report('PAGE_LOADED', outcome='OK', elapsed_ms=int((monotonic() - started) * 1000))
                    token.report('SESSION_CHECKED', outcome='WAITING_FOR_OWNER')
                    authenticated_page = None
                    while token.remaining() > 45:
                        try:
                            pages = [p for p in context.pages if not p.is_closed() and p.url.startswith('https://www.capcut.com/')]
                        except PlaywrightError:
                            break
                        if not pages and not context.pages:
                            break
                        for candidate in pages:
                            try:
                                if candidate.evaluate(CAPCUT_STATE_PROBE).get('has_avatar'):
                                    authenticated_page = candidate
                                    break
                            except PlaywrightError:
                                continue
                        if authenticated_page:
                            break
                        token.stopped.wait(.25)
                        token.checkpoint()
                    if authenticated_page is None:
                        raise VerificationRequired('NEEDS_LOGIN')
                    raw = read_capcut_account_ui(
                        authenticated_page, self.url, account.email, min(20_000, self._timeout_ms(token)),
                        InspectionProgress(empty_steps(), token), read_uid=True,
                        expected_uid=getattr(account, 'capcut_uid', '') or '', checkpoint=token.checkpoint,
                        remaining_ms=lambda: int(token.remaining() * 1000))
                    map_checker_output(account, raw)
                finally:
                    token.failure_stage = token.stage
                    close_started = monotonic()
                    token.report('BROWSER_CLOSED')
                    try:
                        context.close()
                    except PlaywrightError as error:
                        token.failure_stage = 'BROWSER_CLOSED'
                        raise WorkflowError('BROWSER_CLOSE_FAILED') from error
                    token.report('BROWSER_CLOSED', outcome='SETUP_PROFILE_SAVED',
                                 elapsed_ms=int((monotonic() - close_started) * 1000))
            token.checkpoint()
            token.failure_stage = ''
            return self._inspect_locked(account, token, profile, checkout=False)

    def inspect_checkout(self, account, token) -> AccountInspection:
        if getattr(account, 'checkout_access_status', '') == 'RESTRICTED':
            raise VerificationRequired('CHECKOUT_RESTRICTED')
        return self._inspect(account, token, checkout=True)

    def _inspect(self, account, token, *, checkout):
        token.checkpoint()
        token.report('PROFILE_RESOLVED')
        profile_dir = self._resolve_profile(account)
        executable = self._resolve_executable(account)
        token.report('PROFILE_RESOLVED', outcome='OK', session_state='PROFILE_CREATED',
                     browser=executable.stem.lower())
        with ProfileLease(profile_dir):
            return self._inspect_locked(account, token, profile_dir, checkout=checkout)

    def _inspect_locked(self, account, token, profile_dir, *, checkout):
        executable = self._resolve_executable(account)
        steps = InspectionProgress(empty_steps(), token)

        with sync_playwright() as playwright:
            token.checkpoint()
            token.report('BROWSER_STARTED')
            launch_started = monotonic()
            try:
                context = playwright.chromium.launch_persistent_context(
                    str(profile_dir),
                    executable_path=str(executable),
                    headless=True,
                    chromium_sandbox=True,
                    timeout=self._timeout_ms(token),
                    viewport={'width': 1440, 'height': 900},
                )
            except PlaywrightTimeout as error:
                token.failure_stage = 'BROWSER_STARTED'
                raise TimeoutError('Hết thời gian mở hồ sơ trình duyệt nền.') from error
            except PlaywrightError as error:
                raise WorkflowError(f'Không mở được hồ sơ trình duyệt nền ({type(error).__name__}).') from error

            steps['BROWSER_STARTED'] = 'OK'
            token.report('BROWSER_STARTED', outcome='OK', elapsed_ms=int((monotonic() - launch_started) * 1000))
            steps['PROFILE_LOADED'] = 'OK'
            try:
                token.checkpoint()
                page = context.pages[0] if context.pages else context.new_page()
                should_read_uid = bool(account.capcut_uid) or (self.read_uid and token.remaining() > 7.0)
                raw = read_capcut_account_ui(
                    page,
                    self.url,
                    account.email,
                    self._timeout_ms(token),
                    steps,
                    checkpoint=token.checkpoint,
                    read_uid=should_read_uid,
                    inspect_checkout=checkout,
                    expected_uid=getattr(account, 'capcut_uid', '') or '',
                    remaining_ms=lambda: int(token.remaining() * 1000),
                )
                if raw.get('failed_step'):
                    token.failure_stage = InspectionProgress.NAMES.get(raw['failed_step'], raw['failed_step'])
                if raw.get('status') == 'NEEDS_LOGIN':
                    expired = getattr(account, 'session_state', '') == 'SESSION_VALID'
                    if expired:
                        raw['session_reason'] = 'PREVIOUSLY_VALID'
                    token.report('SESSION_CHECKED', outcome='NEEDS_LOGIN',
                                 session_state='SESSION_EXPIRED' if expired else 'NOT_AUTHENTICATED')
                inspection = map_checker_output(account, raw)
                token.read_completed()
            except PlaywrightTimeout as error:
                token.failure_stage = token.stage
                raise TimeoutError('Hết thời gian đọc dữ liệu tài khoản CapCut.') from error
            except TimeoutError:
                token.failure_stage = token.stage
                raise
            finally:
                close_started = monotonic()
                token.report('BROWSER_CLOSED', outcome='RUNNING')
                try:
                    context.close()
                    token.report('BROWSER_CLOSED', outcome='OK', elapsed_ms=int((monotonic() - close_started) * 1000))
                except PlaywrightError as error:
                    token.failure_stage = 'BROWSER_CLOSED'
                    raise WorkflowError('BROWSER_CLOSE_FAILED · Không xác nhận được context đã đóng.') from error

        return inspection
