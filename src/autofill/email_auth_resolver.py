"""Autonomous IMAP Email-Auth Resolver for ATS Application Flows.

Reads the candidate's own Gmail mailbox via read-only IMAP (``GMAIL_USER`` +
``GMAIL_APP_PASSWORD`` from ``.env``) to resolve routine email-based ATS auth
gates without blocking the application pipeline:

1. **Greenhouse** email security codes (``no-reply@us.greenhouse-mail.io``).
2. **Workday** candidate account activation links (``<tenant>@otp.workday.com``
   ``/activate/...``) and password-reset links (``Forgot your password?``).
3. **Oracle Cloud HCM** 6-digit email verification PINs.

Strict Boundary Policy:
    Human intervention is strictly reserved for CAPTCHAs (reCAPTCHA, hCaptcha,
    Cloudflare Turnstile) and third-party hardware 2FA (e.g., Apple ID). This
    module NEVER interacts with, solves, or bypasses any CAPTCHA or anti-bot
    challenge.
"""

from __future__ import annotations

import email
import html as html_lib
import imaplib
import os
import re
import threading
import time
from email.header import decode_header
from email.utils import parsedate_to_datetime
from typing import Any

from dotenv import load_dotenv
from typing_extensions import Self

# Coded boundary: gates that MUST always pause for human intervention
HUMAN_INTERVENTION_ONLY_GATES: frozenset[str] = frozenset(
    {
        "CAPTCHA",
        "RECAPTCHA",
        "HCAPTCHA",
        "TURNSTILE",
        "ANTI_BOT",
        "APPLE_ID_2FA",
        "HARDWARE_2FA",
    }
)

# Coded boundary: email-auth gates that CAN be resolved autonomously via IMAP
AUTONOMOUS_EMAIL_AUTH_GATES: frozenset[str] = frozenset(
    {
        "GREENHOUSE_SECURITY_CODE",
        "WORKDAY_EMAIL_ACTIVATION",
        "WORKDAY_PASSWORD_RESET",
        "ORACLE_HCM_EMAIL_PIN",
        "GENERIC_EMAIL_OTP",
    }
)

_STOPWORD_TOKENS: frozenset[str] = frozenset(
    {
        "security",
        "code",
        "verify",
        "account",
        "confirm",
        "password",
        "greenhouse",
        "workday",
        "application",
        "resubmit",
        "please",
        "thanks",
        "thank",
        "privacy",
        "support",
        "noreply",
        "candidate",
        "careers",
        "portal",
        "sign",
        "login",
    }
)


def requires_human_intervention(gate_type: str) -> bool:
    """Returns True ONLY for CAPTCHA / anti-bot / hardware 2FA gates."""
    normalized = re.sub(r"[^A-Z0-9]+", "_", (gate_type or "").upper()).strip("_")
    if normalized in HUMAN_INTERVENTION_ONLY_GATES:
        return True
    return any(tok in normalized for tok in ("CAPTCHA", "TURNSTILE", "APPLE_ID", "HARDWARE_2FA"))


def is_autonomous_email_auth_gate(gate_type: str) -> bool:
    """Returns True when the gate is a candidate-mailbox email verification step."""
    normalized = re.sub(r"[^A-Z0-9]+", "_", (gate_type or "").upper()).strip("_")
    return normalized in AUTONOMOUS_EMAIL_AUTH_GATES and not requires_human_intervention(normalized)


def _decode_mime_header(val: str | None) -> str:
    if not val:
        return ""
    out: list[str] = []
    for chunk, enc in decode_header(val):
        if isinstance(chunk, bytes):
            out.append(chunk.decode(enc or "utf-8", errors="replace"))
        else:
            out.append(str(chunk))
    return "".join(out)


def _strip_html(raw_html: str) -> str:
    cleaned = re.sub(r"<style[^>]*>.*?</style>", " ", raw_html, flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"<script[^>]*>.*?</script>", " ", cleaned, flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html_lib.unescape(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _extract_bodies(msg: email.message.Message) -> tuple[str, str]:
    """Returns ``(plain_text, raw_html)`` from an email message."""
    plain_parts: list[str] = []
    html_parts: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            disp = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                continue
            ct = part.get_content_type()
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            decoded = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
            if ct == "text/plain":
                plain_parts.append(decoded)
            elif ct == "text/html":
                html_parts.append(decoded)
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            decoded = payload.decode(msg.get_content_charset() or "utf-8", errors="replace")
            if msg.get_content_type() == "text/html":
                html_parts.append(decoded)
            else:
                plain_parts.append(decoded)
    return "\n".join(plain_parts).strip(), "\n".join(html_parts).strip()


def _message_epoch(msg: email.message.Message) -> float:
    date_hdr = msg.get("Date")
    if not date_hdr:
        return 0.0
    try:
        dt = parsedate_to_datetime(date_hdr)
        return dt.timestamp()
    except Exception:
        return 0.0


def extract_greenhouse_security_code(plain_text: str, raw_html: str = "") -> str | None:
    """Parses the 6–10 character Greenhouse security code from plain text or HTML."""
    combined = plain_text.strip() or _strip_html(raw_html)
    if not combined:
        return None

    patterns = [
        r"security\s+code\s+field(?:\s+on\s+your\s+application)?\s*[:\-]\s*([A-Za-z0-9]{6,10})\b",
        r"(?:security|verification)\s+code\s*(?:is)?\s*[:\-]\s*([A-Za-z0-9]{6,10})\b",
        r"enter\s+(?:this|the)\s+code[^A-Za-z0-9]{0,25}([A-Za-z0-9]{6,10})\b",
    ]
    for pat in patterns:
        m = re.search(pat, combined, flags=re.IGNORECASE)
        if m:
            tok = m.group(1).strip()
            if tok.lower() not in _STOPWORD_TOKENS and any(ch.isdigit() for ch in tok):
                return tok

    # Fallback: look for an 8-char code with at least one digit near "code"
    for m in re.finditer(r"\b([A-Za-z0-9]{6,10})\b", combined):
        tok = m.group(1)
        if tok.lower() in _STOPWORD_TOKENS:
            continue
        if re.fullmatch(r"\d{6,8}", tok) or (
            len(tok) == 8 and any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok)
        ):
            window = combined[max(0, m.start() - 80) : min(len(combined), m.end() + 80)].lower()
            if "code" in window:
                return tok
    return None


def extract_workday_auth_link(
    plain_text: str,
    raw_html: str = "",
    link_kind: str = "activate",
    tenant_hint: str = "",
) -> str | None:
    """Extracts a verified HTTPS Workday account activation or password-reset URL."""
    haystack = html_lib.unescape(f"{raw_html}\n{plain_text}")
    urls = re.findall(r'https://[^\s"\'<>)\]]+', haystack)
    if not urls:
        return None

    clean_tenant = re.sub(r"[^a-z0-9]", "", (tenant_hint or "").lower())
    kind = (link_kind or "activate").lower()

    if kind == "reset":
        path_tokens = ("reset", "forgot", "password", "recover", "change-password", "changepassword", "token")
    else:
        path_tokens = ("activate", "verify", "confirm", "validate")

    scored: list[tuple[int, str]] = []
    for raw_u in urls:
        u = raw_u.rstrip(".,;:")
        ul = u.lower()
        if not any(dom in ul for dom in ("myworkdayjobs.com", "myworkdaysite.com", "workday.com")):
            continue
        if any(skip in ul for skip in ("unsubscribe", "privacy", "linkedin.com", ".png", ".jpg", ".css")):
            continue
        score = 0
        if any(tok in ul for tok in path_tokens):
            score += 10
        if clean_tenant and clean_tenant in re.sub(r"[^a-z0-9]", "", ul):
            score += 5
        if len(u) > 45:
            score += 2
        if score >= 10:
            scored.append((score, u))

    if not scored:
        return None
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[0][1]


def extract_oracle_hcm_pin(plain_text: str, raw_html: str = "") -> str | None:
    """Extracts a 6–8 digit Oracle Cloud HCM email verification PIN."""
    combined = plain_text.strip() or _strip_html(raw_html)
    if not combined:
        return None

    patterns = [
        r"(?:verification\s+code|security\s+code|one[- ]time\s+(?:passcode|code|pin)|pin)\s*(?:is)?\s*[:\-]?\s*(\d{6,8})\b",
        r"enter\s+(?:the\s+)?(?:following\s+)?(?:code|pin)[^0-9]{0,30}(\d{6,8})\b",
    ]
    for pat in patterns:
        m = re.search(pat, combined, flags=re.IGNORECASE)
        if m:
            return m.group(1)

    for m in re.finditer(r"\b(\d{6})\b", combined):
        window = combined[max(0, m.start() - 100) : min(len(combined), m.end() + 100)].lower()
        if any(k in window for k in ("verify", "verification", "code", "pin", "identity", "confirm")):
            return m.group(1)
    return None


class EmailAuthResolver:
    """Read-only Gmail IMAP resolver with persistent TLS session reuse for ATS email-verification codes & links."""

    def __init__(
        self,
        gmail_user: str | None = None,
        gmail_app_password: str | None = None,
        imap_host: str = "imap.gmail.com",
    ) -> None:
        load_dotenv(".env")
        self.gmail_user = (
            gmail_user or os.getenv("GMAIL_USER") or os.getenv("EMAIL_USER") or os.getenv("SMTP_USER") or ""
        ).strip()
        raw_pwd = (
            gmail_app_password
            or os.getenv("GMAIL_APP_PASSWORD")
            or os.getenv("EMAIL_PASS")
            or os.getenv("SMTP_PASSWORD")
            or ""
        )
        self.gmail_app_password = raw_pwd.strip()
        self.imap_host = imap_host
        self._conn: imaplib.IMAP4_SSL | None = None
        self._selected_mailbox: str = ""
        self._connect_count: int = 0
        self._lock = threading.RLock()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def is_configured(self) -> bool:
        return bool(self.gmail_user and self.gmail_app_password)

    def close(self) -> None:
        """Cleanly logs out and tears down any open persistent IMAP session."""
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.logout()
                except Exception:
                    pass
                finally:
                    self._conn = None
                    self._selected_mailbox = ""

    def _ensure_connection(self, mailbox: str = '"[Gmail]/All Mail"') -> imaplib.IMAP4_SSL:
        """
        Reuses an existing TLS IMAP connection via NOOP keepalive when healthy,
        transparently reconnecting if the socket dropped or no session is open yet.
        """
        with self._lock:
            if self._conn is not None:
                try:
                    typ, _ = self._conn.noop()
                    if typ == "OK":
                        if self._selected_mailbox != mailbox:
                            s_typ, _ = self._conn.select(mailbox, readonly=True)
                            if s_typ != "OK":
                                self._conn.select("INBOX", readonly=True)
                            self._selected_mailbox = mailbox
                        return self._conn
                except Exception:
                    self.close()

            conn = imaplib.IMAP4_SSL(self.imap_host, timeout=15)
            try:
                conn.login(self.gmail_user, self.gmail_app_password)
                typ, _ = conn.select(mailbox, readonly=True)
                if typ != "OK":
                    conn.select("INBOX", readonly=True)
            except Exception:
                try:
                    conn.logout()
                except Exception:
                    try:
                        conn.shutdown()
                    except Exception:
                        pass
                raise
            self._conn = conn
            self._selected_mailbox = mailbox
            self._connect_count += 1
            return conn

    def _search_recent_messages(
        self,
        imap_query: str,
        limit: int = 8,
        mailbox: str = '"[Gmail]/All Mail"',
        keep_open: bool = False,
    ) -> list[dict[str, Any]]:
        """Fetches recent matching messages read-only via BODY.PEEK[] (never marks read)."""
        if not self.is_configured():
            return []

        results: list[dict[str, Any]] = []
        with self._lock:
            try:
                for attempt in range(2):
                    results = []
                    try:
                        conn = self._ensure_connection(mailbox=mailbox)
                        typ, data = conn.search(None, imap_query)
                        if typ != "OK" or not data or not data[0]:
                            return []
                        ids = data[0].split()[-limit:]
                        for mid in reversed(ids):
                            f_typ, msg_data = conn.fetch(mid, "(BODY.PEEK[])")
                            if f_typ != "OK" or not msg_data or not msg_data[0]:
                                continue
                            raw_bytes = msg_data[0][1]
                            if not isinstance(raw_bytes, (bytes, bytearray)):
                                continue
                            msg = email.message_from_bytes(raw_bytes)
                            plain, raw_html = _extract_bodies(msg)
                            results.append(
                                {
                                    "id": mid.decode("ascii", errors="ignore"),
                                    "from": _decode_mime_header(msg.get("From")),
                                    "subject": _decode_mime_header(msg.get("Subject")),
                                    "epoch": _message_epoch(msg),
                                    "plain": plain,
                                    "html": raw_html,
                                }
                            )
                        break
                    except (imaplib.IMAP4.abort, OSError):
                        self.close()
                        if attempt == 1:
                            raise
            except Exception as exc:
                print(f"⚠️ EmailAuthResolver IMAP query notice ({imap_query}): {exc}")
                self.close()
            finally:
                if not keep_open:
                    self.close()
        return results

    def fetch_greenhouse_security_code(
        self,
        company_hint: str = "",
        since_ts: float = 0.0,
        timeout_seconds: int = 45,
        poll_interval: float = 4.0,
    ) -> str | None:
        """Polls Gmail (reusing 1 persistent IMAP connection) for a Greenhouse security code."""
        deadline = time.time() + max(1, timeout_seconds)
        clean_co = re.sub(r"[^a-z0-9]", "", (company_hint or "").lower())
        min_epoch = max(0.0, since_ts - 120.0) if since_ts > 0 else 0.0

        try:
            while True:
                msgs = self._search_recent_messages('(FROM "greenhouse-mail.io")', limit=8, keep_open=True)
                for m in msgs:
                    if min_epoch and m["epoch"] and m["epoch"] < min_epoch:
                        continue
                    subj_norm = re.sub(r"[^a-z0-9]", "", m["subject"].lower())
                    if clean_co and clean_co[:6] not in subj_norm and "securitycode" not in subj_norm:
                        continue
                    code = extract_greenhouse_security_code(m["plain"], m["html"])
                    if code:
                        return code
                if time.time() >= deadline:
                    return None
                time.sleep(poll_interval)
        finally:
            self.close()

    def fetch_workday_auth_link(
        self,
        tenant_hint: str = "",
        link_kind: str = "activate",
        since_ts: float = 0.0,
        timeout_seconds: int = 45,
        poll_interval: float = 4.0,
    ) -> str | None:
        """Polls Gmail (reusing 1 persistent IMAP connection) for a Workday activation or reset link."""
        deadline = time.time() + max(1, timeout_seconds)
        clean_tenant = re.sub(r"[^a-z0-9]", "", (tenant_hint or "").lower())
        min_epoch = max(0.0, since_ts - 120.0) if since_ts > 0 else 0.0

        query = '(OR (FROM "otp.workday.com") (FROM "myworkday.com"))'
        try:
            while True:
                msgs = self._search_recent_messages(query, limit=10, keep_open=True)
                for m in msgs:
                    if min_epoch and m["epoch"] and m["epoch"] < min_epoch:
                        continue
                    meta_norm = re.sub(r"[^a-z0-9]", "", f"{m['from']} {m['subject']}".lower())
                    if clean_tenant and clean_tenant[:5] not in meta_norm:
                        url = extract_workday_auth_link(
                            m["plain"], m["html"], link_kind=link_kind, tenant_hint=tenant_hint
                        )
                        if url and clean_tenant[:5] in re.sub(r"[^a-z0-9]", "", url.lower()):
                            return url
                        continue
                    url = extract_workday_auth_link(m["plain"], m["html"], link_kind=link_kind, tenant_hint=tenant_hint)
                    if url:
                        return url
                if time.time() >= deadline:
                    return None
                time.sleep(poll_interval)
        finally:
            self.close()

    def fetch_oracle_hcm_pin(
        self,
        company_hint: str = "",
        since_ts: float = 0.0,
        timeout_seconds: int = 45,
        poll_interval: float = 4.0,
    ) -> str | None:
        """Polls Gmail (reusing 1 persistent IMAP connection) for an Oracle Cloud HCM 6-digit PIN."""
        deadline = time.time() + max(1, timeout_seconds)
        clean_co = re.sub(r"[^a-z0-9]", "", (company_hint or "").lower())
        min_epoch = max(0.0, since_ts - 120.0) if since_ts > 0 else 0.0

        query = '(OR (SUBJECT "Confirm Your Identity") (SUBJECT "Verification Code") (SUBJECT "Verify Your Email") (FROM "oraclecloud"))'
        try:
            while True:
                msgs = self._search_recent_messages(query, limit=8, keep_open=True)
                for m in msgs:
                    if min_epoch and m["epoch"] and m["epoch"] < min_epoch:
                        continue
                    meta_norm = re.sub(r"[^a-z0-9]", "", f"{m['from']} {m['subject']} {m['plain'][:200]}".lower())
                    if (
                        clean_co
                        and clean_co[:4] not in meta_norm
                        and "oracle" not in meta_norm
                        and "identity" not in meta_norm
                    ):
                        continue
                    pin = extract_oracle_hcm_pin(m["plain"], m["html"])
                    if pin:
                        return pin
                if time.time() >= deadline:
                    return None
                time.sleep(poll_interval)
        finally:
            self.close()
