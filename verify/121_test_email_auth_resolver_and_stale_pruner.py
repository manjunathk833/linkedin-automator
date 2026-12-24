#!/usr/bin/env python3
"""Verification Gate 121: Autonomous Email-Auth Resolver & CAPTCHA-Only Boundary Guard.

Validates:
1. Greenhouse HTML-only security code parsing (exact live Ping Identity format).
2. Workday candidate activation & password-reset URL extraction (exact live
   ``<tenant>@otp.workday.com`` ``/activate/...`` format).
3. Oracle Cloud HCM 6-digit email verification PIN extraction.
4. Strict Coded Boundary: CAPTCHAs / anti-bot / Apple ID 2FA always require
   human intervention, whereas email OTP/activation/reset gates resolve
   autonomously via IMAP.
5. Wiring check: ``ATSAssistedFiller`` exposes ``email_auth`` and all 3
   autonomous email-auth hooks.
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.autofill.ats_filler import ATSAssistedFiller
from src.autofill.email_auth_resolver import (
    EmailAuthResolver,
    extract_greenhouse_security_code,
    extract_oracle_hcm_pin,
    extract_workday_auth_link,
    is_autonomous_email_auth_gate,
    requires_human_intervention,
)


def test_greenhouse_security_code_extraction() -> None:
    # Exact live payload observed from Greenhouse <no-reply@us.greenhouse-mail.io>
    live_html = (
        "<html><body><p>Copy and paste this code into the security code field on your application: "
        "<strong>43119197</strong></p>"
        "<p>After you enter the code, resubmit your application. &copy; 2026 Greenhouse</p></body></html>"
    )
    code = extract_greenhouse_security_code("", live_html)
    assert code == "43119197", f"Expected 43119197, got {code!r}"

    # Alphanumeric 8-char Greenhouse token variant
    alpha_text = "Your verification code is: aB9x7K2m. Enter it to submit."
    code2 = extract_greenhouse_security_code(alpha_text, "")
    assert code2 == "aB9x7K2m", f"Expected aB9x7K2m, got {code2!r}"

    # Should NOT match plain English words without digits
    assert extract_greenhouse_security_code("Thank you for applying to Ping Identity!", "") is None
    print("✅ PASS: Greenhouse HTML/text security code extraction verified.")


def test_workday_activation_and_reset_link_extraction() -> None:
    # Exact live link observed from fmr@otp.workday.com
    live_html = (
        "<html><body><p>Please verify your account:</p>"
        '<a href="https://wd1.myworkdaysite.com/recruiting/fmr/FidelityCareers/activate/9z158wav78zm4kzmwz9o8dbbktt4c4m1titflads">'
        "Verify Email</a></body></html>"
    )
    link = extract_workday_auth_link("", live_html, link_kind="activate", tenant_hint="fmr")
    assert (
        link
        == "https://wd1.myworkdaysite.com/recruiting/fmr/FidelityCareers/activate/9z158wav78zm4kzmwz9o8dbbktt4c4m1titflads"
    ), f"Unexpected Workday activation link: {link!r}"

    reset_html = (
        '<html><body><a href="https://salesforce.wd12.myworkdayjobs.com/en-US/External_Career_Site/resetPassword/abc123def456ghi789">'
        "Reset Password</a></body></html>"
    )
    reset_link = extract_workday_auth_link("", reset_html, link_kind="reset", tenant_hint="salesforce")
    assert reset_link is not None and "/resetPassword/" in reset_link, f"Unexpected reset link: {reset_link!r}"

    # Must ignore non-Workday / unsubscribe / image links
    bad_html = '<a href="https://evil.example.com/activate/123456">click</a><img src="https://workday.com/logo.png"/>'
    assert extract_workday_auth_link("", bad_html, link_kind="activate") is None
    print("✅ PASS: Workday activation & password-reset URL extraction verified.")


def test_oracle_hcm_pin_extraction() -> None:
    oracle_html = (
        "<div><p>Confirm Your Identity</p>"
        "<p>Please enter the following verification code to continue your application: <b>849201</b></p></div>"
    )
    pin = extract_oracle_hcm_pin("", oracle_html)
    assert pin == "849201", f"Expected 849201, got {pin!r}"

    oracle_plain = "Your one-time passcode is 517392. It expires in 15 minutes."
    assert extract_oracle_hcm_pin(oracle_plain, "") == "517392"
    print("✅ PASS: Oracle Cloud HCM email PIN extraction verified.")


def test_coded_human_intervention_boundary() -> None:
    # CAPTCHAs & Apple ID 2FA MUST always require human intervention
    for gate in ("CAPTCHA", "RECAPTCHA", "HCAPTCHA", "TURNSTILE", "APPLE_ID_2FA", "HARDWARE_2FA"):
        assert requires_human_intervention(gate), f"{gate} MUST require human intervention!"
        assert not is_autonomous_email_auth_gate(gate), f"{gate} MUST NOT be autonomous!"

    # Candidate-mailbox email-auth gates MUST resolve autonomously
    for gate in (
        "GREENHOUSE_SECURITY_CODE",
        "WORKDAY_EMAIL_ACTIVATION",
        "WORKDAY_PASSWORD_RESET",
        "ORACLE_HCM_EMAIL_PIN",
    ):
        assert is_autonomous_email_auth_gate(gate), f"{gate} MUST be autonomous!"
        assert not requires_human_intervention(gate), f"{gate} should NOT block user!"
    print("✅ PASS: Coded CAPTCHA-only human-intervention boundary verified.")


def test_ats_filler_email_auth_wiring() -> None:
    filler = ATSAssistedFiller(headless=True)
    assert isinstance(filler.email_auth, EmailAuthResolver)
    for method in (
        "_auto_resolve_workday_email_activation",
        "_auto_resolve_workday_password_reset",
        "_auto_resolve_greenhouse_security_code",
    ):
        assert hasattr(filler, method), f"ATSAssistedFiller missing {method}!"
    print("✅ PASS: ATSAssistedFiller email-auth resolver wiring verified.")


if __name__ == "__main__":
    test_greenhouse_security_code_extraction()
    test_workday_activation_and_reset_link_extraction()
    test_oracle_hcm_pin_extraction()
    test_coded_human_intervention_boundary()
    test_ats_filler_email_auth_wiring()
    print("\n🎉 ALL GATE 121 EMAIL-AUTH RESOLVER & BOUNDARY CHECKS PASSED!")
