"""Authentication Engine for CapCut account sessions.

Separates five explicit stages:
1. Session detection (headless check on isolated account profile)
2. Authentication (owner-supplied email+password via Windows Credential Manager,
   or interactive owner sign-in for OAuth/MFA/QR)
3. Session persistence (graceful context close + disk verification)
4. Identity verification (DOM identity + stable UID cross-check)
5. Account inspection handoff (seamless headless Background Checker read)

Never bypasses CAPTCHA, OTP, MFA, or access restrictions. Never reads cookies
from other browsers or accounts. Never logs or persists plaintext passwords.
"""

from dataclasses import dataclass
from pathlib import Path
import re
from time import monotonic

from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeout, sync_playwright

from app.core.state_machine import WorkflowError
from app.providers.inspection_provider import VerificationRequired
from app.services.credential_vault import CredentialVault
from app.services.inspection_progress import InspectionProgress
from app.services.profile_lease import ProfileLease
from tools.background_account_checker import (
    CAPCUT_STATE_PROBE,
    DEFAULT_CAPCUT_URL,
    empty_steps,
    origin,
    read_capcut_account_ui,
)


CAPCUT_LOGIN_URL = 'https://www.capcut.com/login'
AUTH_METHODS = ('AUTO', 'EMAIL_PASSWORD', 'OWNER_INTERACTIVE')

LOGIN_CHALLENGE_PROBE = """() => {
    const visible = el => {
        if (!el) return false;
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden' && getComputedStyle(el).opacity !== '0';
    };
    const text = (document.body?.innerText || '').trim();
    const lower = text.toLowerCase();
    const hasCaptcha = [
        'iframe[src*="captcha"]',
        '[id*="captcha"]',
        '[class*="captcha-verify"]',
        '[class*="secsdk-captcha"]',
    ].some(sel => [...document.querySelectorAll(sel)].some(visible));
    const hasAvatar = [...document.querySelectorAll('.user-avatar, .lv-avatar')].some(visible);
    const hasPasswordInput = [...document.querySelectorAll('input[type="password"]')].some(visible);
    const hasEmailInput = [...document.querySelectorAll('input[name="username"], input[type="email"]')].some(visible);
    const hasOtpInput = (
        [...document.querySelectorAll('input[inputmode="numeric"], input[autocomplete="one-time-code"], input[maxlength="1"], input[maxlength="6"]')].some(visible)
        || /verification code|enter the code|mã xác minh|two-factor|2-step verification|verify your email/i.test(lower)
    );
    const hasInvalidCreds = /incorrect account or password|incorrect password|wrong password|invalid email or password|account or password.*incorrect|sai mật khẩu|mật khẩu không đúng|account does not exist/i.test(lower);
    const hasSecurityBlock = /unusual activity|too many attempts|temporarily locked|protect security|quá nhiều lần thử/i.test(lower);
    return {
        url: location.href,
        has_avatar: hasAvatar,
        has_captcha: hasCaptcha,
        has_password_input: hasPasswordInput,
        has_email_input: hasEmailInput,
        has_otp: hasOtpInput,
        has_invalid_creds: hasInvalidCreds,
        has_security_block: hasSecurityBlock,
    };
}"""


@dataclass(frozen=True)
class SessionDetectionResult:
    state: str
    http_status: int | None = None
    url: str = ''
    detail: str = ''


@dataclass(frozen=True)
class AuthAttemptResult:
    outcome: str
    reason: str = ''
    detail: str = ''


def detect_session(page, url, timeout_ms, checkpoint=None):
    """Stage 1: Detect whether the isolated profile already holds a valid CapCut session."""
    if checkpoint:
        checkpoint()
    try:
        response = page.goto(url, wait_until='domcontentloaded', timeout=timeout_ms)
    except PlaywrightTimeout:
        return SessionDetectionResult('TIMEOUT', detail='Hết thời gian kiểm tra phiên.')
    except PlaywrightError as error:
        return SessionDetectionResult('ERROR', detail=type(error).__name__)

    http_status = response.status if response else None
    if http_status in (403, 429):
        return SessionDetectionResult('ACCESS_RESTRICTED', http_status=http_status, url=page.url, detail=f'HTTP_{http_status}')
    if http_status == 401:
        return SessionDetectionResult('NEEDS_LOGIN', http_status=http_status, url=page.url, detail='HTTP_401')
    if origin(page.url) != origin(url):
        return SessionDetectionResult('NEEDS_LOGIN', http_status=http_status, url=page.url, detail='REDIRECTED_ORIGIN')

    deadline = monotonic() + max(1.0, timeout_ms / 1000.0)
    probe = None
    while monotonic() < deadline:
        if checkpoint:
            checkpoint()
        try:
            probe = page.evaluate(CAPCUT_STATE_PROBE)
        except PlaywrightError:
            probe = None
        if probe and (probe.get('verification') or probe.get('has_avatar') or probe.get('has_login_prompt')):
            break
        page.wait_for_timeout(200)

    if not probe:
        return SessionDetectionResult('NEEDS_LOGIN', http_status=http_status, url=page.url, detail='STATE_NOT_DETECTED')
    if probe.get('verification'):
        return SessionDetectionResult('VERIFICATION_REQUIRED', http_status=http_status, url=probe.get('url', page.url), detail='CAPTCHA')
    if probe.get('has_avatar'):
        return SessionDetectionResult('VALID', http_status=http_status, url=probe.get('url', page.url))
    return SessionDetectionResult('NEEDS_LOGIN', http_status=http_status, url=probe.get('url', page.url), detail='NOT_AUTHENTICATED')


def authenticate_email_password(page, email, password, timeout_ms, checkpoint=None):
    """Stage 2A: Automated headless email+password login using owner-supplied vault credentials.

    Stops immediately on CAPTCHA, OTP/MFA, invalid credentials, or access denial.
    Never logs or returns the password.
    """
    if checkpoint:
        checkpoint()
    try:
        response = page.goto(CAPCUT_LOGIN_URL, wait_until='domcontentloaded', timeout=min(timeout_ms, 20_000))
    except PlaywrightTimeout:
        return AuthAttemptResult('TIMEOUT', 'TIMEOUT', 'Hết thời gian mở trang đăng nhập CapCut.')
    except PlaywrightError as error:
        return AuthAttemptResult('ERROR', 'NAVIGATION_FAILED', type(error).__name__)

    if response and response.status in (403, 429):
        return AuthAttemptResult('ACCESS_RESTRICTED', f'HTTP_{response.status}', f'CapCut trả HTTP {response.status}.')

    # Wait briefly for login UI or immediate already-signed-in redirect
    deadline = monotonic() + min(12.0, max(3.0, timeout_ms / 1000.0))
    while monotonic() < deadline:
        if checkpoint:
            checkpoint()
        try:
            probe = page.evaluate(LOGIN_CHALLENGE_PROBE)
        except PlaywrightError:
            probe = {}
        if probe.get('has_avatar'):
            return AuthAttemptResult('AUTHENTICATED', 'ALREADY_VALID')
        if probe.get('has_captcha'):
            return AuthAttemptResult('VERIFICATION_REQUIRED', 'CAPTCHA', 'CapCut yêu cầu CAPTCHA.')
        if probe.get('has_security_block'):
            return AuthAttemptResult('ACCESS_RESTRICTED', 'ACCESS_DENIED', 'CapCut tạm giới hạn đăng nhập để bảo vệ tài khoản.')
        if probe.get('has_email_input'):
            break
        try:
            entry = page.get_by_text(re.compile(r'continue with email|tiếp tục với email', re.IGNORECASE)).first
            if entry.count() > 0 and entry.is_visible():
                entry.click(timeout=3_000)
                page.wait_for_timeout(400)
                break
        except PlaywrightError:
            pass
        page.wait_for_timeout(250)

    # Enter email
    if checkpoint:
        checkpoint()
    try:
        email_input = page.locator('input[name="username"], input[type="email"]').first
        email_input.wait_for(state='visible', timeout=min(8_000, timeout_ms))
        email_input.fill(email)
        continue_btn = page.locator('button.lv-btn-primary, button[type="submit"]').first
        if continue_btn.count() > 0 and continue_btn.is_visible():
            continue_btn.click(timeout=4_000)
        else:
            email_input.press('Enter')
    except (PlaywrightTimeout, PlaywrightError):
        return AuthAttemptResult('AUTH_FAILED', 'NEEDS_LOGIN', 'Không thấy biểu mẫu nhập email đăng nhập của CapCut.')

    # Wait for password input, OTP/MFA challenge, CAPTCHA, or error
    step_deadline = monotonic() + min(12.0, max(4.0, timeout_ms / 1000.0))
    saw_password = False
    while monotonic() < step_deadline:
        if checkpoint:
            checkpoint()
        try:
            probe = page.evaluate(LOGIN_CHALLENGE_PROBE)
        except PlaywrightError:
            probe = {}
        if probe.get('has_avatar'):
            return AuthAttemptResult('AUTHENTICATED', 'OK')
        if probe.get('has_captcha'):
            return AuthAttemptResult('VERIFICATION_REQUIRED', 'CAPTCHA', 'CapCut yêu cầu CAPTCHA.')
        if probe.get('has_security_block'):
            return AuthAttemptResult('ACCESS_RESTRICTED', 'ACCESS_DENIED', 'CapCut yêu cầu bảo vệ bảo mật tài khoản.')
        if probe.get('has_otp') and not probe.get('has_password_input'):
            return AuthAttemptResult('MFA_REQUIRED', 'OTP_REQUIRED', 'CapCut yêu cầu mã xác minh email/OTP.')
        if probe.get('has_invalid_creds'):
            return AuthAttemptResult('AUTH_FAILED', 'INVALID_CREDENTIALS', 'Tài khoản hoặc thông tin đăng nhập không hợp lệ.')
        if probe.get('has_password_input'):
            saw_password = True
            break
        page.wait_for_timeout(250)

    if not saw_password:
        return AuthAttemptResult('AUTH_FAILED', 'NEEDS_LOGIN', 'CapCut không hiển thị ô nhập mật khẩu cho tài khoản này (có thể dùng Google OAuth hoặc OTP).')

    # Fill password from OS vault (never logged)
    if checkpoint:
        checkpoint()
    api_outcome = {'result': None}

    def _on_login_response(resp):
        if api_outcome['result'] is not None:
            return
        url_lower = (resp.url or '').lower()
        if '/passport/web/email/login' not in url_lower and '/passport/web/user/login' not in url_lower:
            return
        try:
            payload = resp.json()
        except Exception:
            return
        if not isinstance(payload, dict) or payload.get('message') != 'error':
            return
        data = payload.get('data') if isinstance(payload.get('data'), dict) else {}
        code = data.get('error_code')
        desc = str(data.get('description') or '').strip()
        desc_lower = desc.lower()
        if data.get('captcha') or code in {1105, 1109} or 'captcha' in desc_lower:
            api_outcome['result'] = AuthAttemptResult('VERIFICATION_REQUIRED', 'CAPTCHA', desc or 'CapCut yêu cầu CAPTCHA.')
        elif code in {1009, 1033} or 'incorrect account or password' in desc_lower or 'incorrect password' in desc_lower or 'wrong password' in desc_lower:
            api_outcome['result'] = AuthAttemptResult('AUTH_FAILED', 'INVALID_CREDENTIALS', desc or 'Sai tài khoản hoặc mật khẩu CapCut.')
        elif any(k in desc_lower for k in ('verification code', 'verify your email', 'two-factor', 'otp', 'mã xác minh')):
            api_outcome['result'] = AuthAttemptResult('MFA_REQUIRED', 'OTP_REQUIRED', desc or 'CapCut yêu cầu mã xác minh/OTP.')
        elif any(k in desc_lower for k in ('too many attempts', 'temporarily locked', 'unusual activity', 'frequency')):
            api_outcome['result'] = AuthAttemptResult('ACCESS_RESTRICTED', 'ACCESS_DENIED', desc or 'CapCut tạm giới hạn đăng nhập.')

    page.on('response', _on_login_response)
    try:
        try:
            pwd_input = page.locator('input[type="password"]').first
            pwd_input.fill(password)
            submit_btn = page.locator('button.lv-btn-primary, button[type="submit"]').first
            if submit_btn.count() > 0 and submit_btn.is_visible():
                submit_btn.click(timeout=4_000)
            else:
                pwd_input.press('Enter')
        except (PlaywrightTimeout, PlaywrightError):
            return AuthAttemptResult('AUTH_FAILED', 'NEEDS_LOGIN', 'Không thể gửi biểu mẫu mật khẩu.')

        # Wait for workspace or challenge
        finish_deadline = monotonic() + min(18.0, max(5.0, timeout_ms / 1000.0))
        verified_workspace = False
        while monotonic() < finish_deadline:
            if checkpoint:
                checkpoint()
            if api_outcome['result'] is not None:
                return api_outcome['result']
            try:
                probe = page.evaluate(LOGIN_CHALLENGE_PROBE)
            except PlaywrightError:
                probe = {}
            if probe.get('has_avatar'):
                return AuthAttemptResult('AUTHENTICATED', 'OK')
            if probe.get('has_captcha'):
                return AuthAttemptResult('VERIFICATION_REQUIRED', 'CAPTCHA', 'CapCut yêu cầu CAPTCHA sau khi đăng nhập.')
            if probe.get('has_otp'):
                return AuthAttemptResult('MFA_REQUIRED', 'OTP_REQUIRED', 'CapCut yêu cầu mã xác minh/MFA sau khi đăng nhập.')
            if probe.get('has_security_block'):
                return AuthAttemptResult('ACCESS_RESTRICTED', 'ACCESS_DENIED', 'CapCut tạm chặn đăng nhập vì lý do bảo mật.')
            if probe.get('has_invalid_creds'):
                return AuthAttemptResult('AUTH_FAILED', 'INVALID_CREDENTIALS', 'Mật khẩu không đúng.')
            # CapCut redirects successful email sign-in to https://www.capcut.com/?enter_from=login
            # (landing page without .user-avatar). Navigate to /my-edit once to confirm session.
            current_url = str(probe.get('url') or page.url or '')
            if (not verified_workspace and origin(current_url) == origin(DEFAULT_CAPCUT_URL)
                    and '/login' not in current_url.lower()
                    and not probe.get('has_password_input')
                    and not probe.get('has_email_input')):
                verified_workspace = True
                try:
                    page.goto(DEFAULT_CAPCUT_URL, wait_until='domcontentloaded',
                              timeout=min(12_000, max(4_000, int((finish_deadline - monotonic()) * 1000))))
                except PlaywrightError:
                    pass
                continue
            page.wait_for_timeout(300)
    finally:
        try:
            page.remove_listener('response', _on_login_response)
        except Exception:
            pass

    return AuthAttemptResult('AUTH_FAILED', 'NEEDS_LOGIN', 'Chưa xác nhận được trạng thái đăng nhập thành công.')


def authenticate_owner_interactive(context, page, url, token, *, wait_budget_seconds=None):
    """Stage 2B: Open visible CapCut login page and wait for owner sign-in (Google/Email/MFA/QR).

    Fixes the previous remaining() > 45 bug by computing an explicit reserve window
    for post-auth verification and tolerating owner closing the window cleanly.
    """
    token.checkpoint()
    try:
        page.goto(CAPCUT_LOGIN_URL, wait_until='domcontentloaded', timeout=min(20_000, max(5_000, int(token.remaining() * 1000))))
    except PlaywrightError:
        # Fallback to workspace URL if login route redirected or errored
        try:
            page.goto(url, wait_until='domcontentloaded', timeout=min(20_000, max(5_000, int(token.remaining() * 1000))))
        except PlaywrightError as error:
            return None, AuthAttemptResult('ERROR', 'NAVIGATION_FAILED', type(error).__name__)

    token.report('SESSION_CHECKED', outcome='WAITING_FOR_OWNER')
    # Reserve 12s for post-login identity check + flush, but never lock out short timeouts
    remaining_now = token.remaining()
    reserve = min(12.0, max(3.0, remaining_now * 0.2))
    wait_seconds = max(5.0, remaining_now - reserve)
    if wait_budget_seconds is not None:
        wait_seconds = min(wait_seconds, float(wait_budget_seconds))
    wait_deadline = monotonic() + wait_seconds

    while monotonic() < wait_deadline:
        token.checkpoint()
        try:
            all_pages = [p for p in context.pages if not p.is_closed()]
        except PlaywrightError:
            return None, AuthAttemptResult('CANCELLED', 'NEEDS_LOGIN', 'Cửa sổ đăng nhập đã đóng trước khi hoàn tất.')
        if not all_pages:
            return None, AuthAttemptResult('CANCELLED', 'NEEDS_LOGIN', 'Chủ tài khoản đã đóng cửa sổ trước khi hoàn tất đăng nhập.')
        for candidate in all_pages:
            try:
                if not candidate.url.startswith('https://www.capcut.com/'):
                    continue
                if 'enter_from=login' in candidate.url.lower() and '/my-edit' not in candidate.url.lower():
                    candidate.goto(url, wait_until='domcontentloaded', timeout=10_000)
                if candidate.evaluate(CAPCUT_STATE_PROBE).get('has_avatar'):
                    return candidate, AuthAttemptResult('AUTHENTICATED', 'OWNER_SIGNED_IN')
            except PlaywrightError:
                continue
        token.stopped.wait(0.25)

    return None, AuthAttemptResult('TIMEOUT', 'NEEDS_LOGIN', 'Hết thời gian chờ chủ tài khoản hoàn tất đăng nhập.')


def persist_session(context, profile_dir, token=None, *, tolerate_closed=False):
    """Stage 3: Flush cookies/storage cleanly by closing persistent context and verify files on disk."""
    started = monotonic()
    if token:
        token.report('BROWSER_CLOSED', outcome='FLUSHING_SESSION')
    try:
        context.close()
    except PlaywrightError as error:
        if not tolerate_closed:
            if token:
                token.failure_stage = 'BROWSER_CLOSED'
            raise WorkflowError('BROWSER_CLOSE_FAILED · Không xác nhận được phiên trình duyệt đã đóng.') from error
    persisted = (Path(profile_dir) / 'Local State').is_file()
    if token:
        token.report('BROWSER_CLOSED', outcome='SESSION_SAVED' if persisted else 'CLOSED',
                     elapsed_ms=int((monotonic() - started) * 1000))
    return persisted


class AuthenticationEngine:
    """Coordinates Session Detection -> Authentication -> Persistence -> Identity -> Inspection handoff."""

    def __init__(self, profile_root, executable_resolver, vault=None, *, url=DEFAULT_CAPCUT_URL,
                 playwright_factory=None, ui_reader=None):
        self.profile_root = Path(profile_root)
        self.executable_resolver = executable_resolver
        self.vault = vault if vault is not None else CredentialVault()
        self.url = url
        self._playwright_factory = playwright_factory or sync_playwright
        self._ui_reader = ui_reader or read_capcut_account_ui

    def auth_source_summary(self, account):
        """Return a safe, non-secret description of configured authentication sources for UI/diagnostics."""
        profile_dir = (self.profile_root / account.profile_key).resolve()
        has_profile = (profile_dir / 'Local State').is_file()
        has_vault = self.vault.has_credential(account.profile_key, expected_email=account.email)
        method = getattr(account, 'auth_method', 'AUTO') or 'AUTO'
        return {
            'auth_method': method,
            'has_profile': has_profile,
            'has_vault_password': has_vault,
            'session_state': getattr(account, 'session_state', 'SESSION_UNKNOWN'),
        }

    def authenticate_and_inspect(self, account, token, *, profile_dir, inspect_locked, interactive_allowed=False,
                                 validator=None):
        """Run full lifecycle inside an already-acquired ProfileLease.

        1. Check existing session (if profile exists and not forcing setup).
        2. If missing/expired, run configured auth method (EMAIL_PASSWORD from vault or OWNER_INTERACTIVE).
        3. Verify identity and persist session to disk (context.close()).
        4. Automatically hand off to headless Background Checker (inspect_locked) without a 2nd click.
        """
        executable = self.executable_resolver(account)
        profile_exists = (profile_dir / 'Local State').is_file()
        auth_method = getattr(account, 'auth_method', 'AUTO') or 'AUTO'

        # Stage 1: Try reusing existing headless session directly when profile exists and not forced interactive
        if profile_exists and not interactive_allowed:
            try:
                return inspect_locked(account, token, profile_dir, checkout=False)
            except VerificationRequired as exc:
                if exc.reason not in {'NEEDS_LOGIN', 'EXPIRED', 'PROFILE_NOT_CREATED'}:
                    raise

        # Stage 2: Missing or expired session -> select legitimate owner-configured auth method
        password = self.vault.load_password(account.profile_key, expected_email=account.email)
        can_auto_email = bool(password) and auth_method in {'AUTO', 'EMAIL_PASSWORD'}
        use_interactive = interactive_allowed or auth_method == 'OWNER_INTERACTIVE'

        if can_auto_email and not interactive_allowed:
            token.report('AUTH_STARTED', outcome='EMAIL_PASSWORD')
            self._run_headless_email_auth(account, password, token, profile_dir, executable)
            # Clear secret reference immediately before inspection handoff
            password = None
            token.checkpoint()
            token.failure_stage = ''
            # Stage 5: Automatic handoff to headless Background Checker (verifies persisted session reuse!)
            return inspect_locked(account, token, profile_dir, checkout=False)

        if use_interactive:
            token.report('AUTH_STARTED', outcome='OWNER_INTERACTIVE')
            self._run_interactive_auth(account, token, profile_dir, executable, validator=validator)
            token.checkpoint()
            token.failure_stage = ''
            # Stage 5: Automatic handoff to headless Background Checker (verifies persisted session reuse!)
            return inspect_locked(account, token, profile_dir, checkout=False)

        # Neither valid session nor owner-configured credential/interactive mode
        if getattr(account, 'session_state', '') == 'SESSION_VALID':
            token.report('SESSION_CHECKED', outcome='EXPIRED', session_state='SESSION_EXPIRED')
            raise VerificationRequired('EXPIRED')
        token.report('SESSION_CHECKED', outcome='NO_AUTH_SOURCE',
                     session_state='NO_AUTH_SOURCE' if profile_exists else 'PROFILE_NOT_CREATED')
        raise VerificationRequired('NO_AUTH_SOURCE')

    def _run_headless_email_auth(self, account, password, token, profile_dir, executable):
        profile_dir.mkdir(parents=True, exist_ok=True)
        with self._playwright_factory() as playwright:
            token.checkpoint()
            token.report('BROWSER_STARTED', outcome='HEADLESS_AUTH')
            context = playwright.chromium.launch_persistent_context(
                str(profile_dir),
                executable_path=str(executable),
                headless=True,
                chromium_sandbox=True,
                timeout=min(20_000, max(5_000, int(token.remaining() * 1000))),
                viewport={'width': 1440, 'height': 900},
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                outcome = authenticate_email_password(
                    page, account.email, password,
                    max(5_000, int(token.remaining() * 1000)),
                    checkpoint=token.checkpoint,
                )
            finally:
                # Stage 3: Persist session cleanly even on challenge so profile is never left locked
                persist_session(context, profile_dir, token=token, tolerate_closed=True)

        if outcome.outcome == 'AUTHENTICATED':
            token.report('AUTH_COMPLETED', outcome='OK', session_state='SESSION_VALID')
            return
        if outcome.outcome == 'MFA_REQUIRED':
            token.report('AUTH_COMPLETED', outcome='MFA_REQUIRED', session_state='OTP_REQUIRED')
            raise VerificationRequired('OTP_REQUIRED' if outcome.reason == 'OTP_REQUIRED' else 'MFA')
        if outcome.outcome == 'VERIFICATION_REQUIRED':
            token.report('AUTH_COMPLETED', outcome='CAPTCHA', session_state='VERIFICATION_REQUIRED')
            raise VerificationRequired('CAPTCHA')
        if outcome.outcome == 'ACCESS_RESTRICTED':
            token.report('AUTH_COMPLETED', outcome='ACCESS_RESTRICTED', session_state='ACCESS_RESTRICTED')
            reason = outcome.reason if outcome.reason in VerificationRequired.MESSAGES else 'ACCESS_DENIED'
            raise VerificationRequired(reason)
        if outcome.outcome == 'TIMEOUT':
            raise TimeoutError(outcome.detail or 'Hết thời gian đăng nhập CapCut.')
        reason = outcome.reason if outcome.reason in VerificationRequired.MESSAGES else 'NEEDS_LOGIN'
        state_out = 'INVALID_CREDENTIALS' if reason == 'INVALID_CREDENTIALS' else 'NOT_AUTHENTICATED'
        token.report('AUTH_COMPLETED', outcome=reason, session_state=state_out)
        raise VerificationRequired(reason)

    def _run_interactive_auth(self, account, token, profile_dir, executable, *, validator=None):
        profile_dir.mkdir(parents=True, exist_ok=True)
        with self._playwright_factory() as playwright:
            token.checkpoint()
            token.report('BROWSER_STARTED', outcome='OWNER_SIGN_IN', browser=executable.stem.lower())
            context = playwright.chromium.launch_persistent_context(
                str(profile_dir),
                executable_path=str(executable),
                headless=False,
                chromium_sandbox=True,
                timeout=min(20_000, max(5_000, int(token.remaining() * 1000))),
                viewport={'width': 1440, 'height': 900},
            )
            token.report('BROWSER_STARTED', outcome='OK', session_state='PROFILE_CREATED')
            authenticated_page = None
            outcome = AuthAttemptResult('CANCELLED', 'NEEDS_LOGIN')
            try:
                page = context.pages[0] if context.pages else context.new_page()
                authenticated_page, outcome = authenticate_owner_interactive(context, page, self.url, token)
                if authenticated_page is not None and validator is not None:
                    # Stage 4: Pre-verify identity in the visible session before closing.
                    # If the owner closes the window immediately after signing in, let
                    # persist_session flush cookies and Stage 5 headless inspect verify identity.
                    try:
                        raw = self._ui_reader(
                            authenticated_page,
                            self.url,
                            account.email,
                            min(20_000, max(5_000, int(token.remaining() * 1000))),
                            InspectionProgress(empty_steps(), token),
                            read_uid=True,
                            expected_uid=getattr(account, 'capcut_uid', '') or '',
                            checkpoint=token.checkpoint,
                            remaining_ms=lambda: int(token.remaining() * 1000),
                        )
                    except PlaywrightError:
                        raw = None
                    if raw is not None:
                        err_msg = str(raw.get('error_message') or '').lower()
                        if not (raw.get('status') in {'IDENTITY_NOT_VISIBLE', 'DOM_READ_FAILED', 'NAVIGATION_FAILED'}
                                and ('closed' in err_msg or authenticated_page.is_closed())):
                            validator(account, raw)
            finally:
                token.failure_stage = token.stage
                # Stage 3: Tolerate owner-closed window without throwing BROWSER_CLOSE_FAILED
                persist_session(context, profile_dir, token=token, tolerate_closed=True)

        if outcome.outcome != 'AUTHENTICATED':
            token.report('AUTH_COMPLETED', outcome=outcome.reason or 'NEEDS_LOGIN', session_state='NOT_AUTHENTICATED')
            raise VerificationRequired('NEEDS_LOGIN')
        token.report('AUTH_COMPLETED', outcome='OWNER_SIGNED_IN', session_state='SESSION_VALID')
