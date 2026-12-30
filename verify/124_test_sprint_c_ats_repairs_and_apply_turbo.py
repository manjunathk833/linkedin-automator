#!/usr/bin/env python3
"""
Verification Gate 124: Sprint C Tier-1 ATS Board Repairs, Persistent IMAP Reuse & Apply Agent Turbo-Upgrade
===========================================================================================================
Validates all Sprint C deliverables strictly offline with zero network calls:
1. 19 repaired Tier-1 boards in `data/config/target_companies.json` (0 duplicate slugs, 3 dead dupes deactivated)
   and `EightfoldCollector` parsing of both PCSX (`data.positions`) and v2 (`positions`) schemas.
2. `EmailAuthResolver` persistent TLS IMAP connection reuse (`NOOP` keepalive, transparent reconnect on
   `IMAP4.abort`, and clean context-manager logout).
3. `ATSVendorPattern.EIGHTFOLD_STANDARD` & expanded `ORACLE_CLOUD_HCM` URL classification + banked schemas.
4. Offline headless Playwright DOM verification for:
   - Greenhouse split 8-box security code auto-resolution (`_auto_resolve_greenhouse_security_code`),
   - Lever form-scoped autofill & hCaptcha HITL boundary (`_fill_lever_humanized`),
   - Oracle Cloud HCM email + 6-digit split PIN auto-resolution (`_fill_oracle_hcm`),
   - Eightfold AI portal autofill (`_fill_eightfold`).
"""

from __future__ import annotations

import asyncio
import imaplib
import json
import os
import sys
import tempfile
from unittest.mock import patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, PROJECT_ROOT)

from playwright.async_api import async_playwright

from src.autofill.ats_filler import ATSAssistedFiller
from src.autofill.bulk_apply_engine import BulkApplyFastTrackEngine
from src.autofill.email_auth_resolver import EmailAuthResolver
from src.autofill.vendor_schemas import (
    ATSVendorPattern,
    classify_ats_pattern,
    get_vendor_schema,
)
from src.ingestion.ats_discovery import load_processed_jobs_safe, save_processed_jobs_atomic
from src.ingestion.extended_providers import EightfoldCollector


def test_repaired_tier1_watchlist_and_eightfold_v2() -> None:
    print("🧪 [1/4] Testing 19 Repaired Tier-1 Boards, Slug Uniqueness & Eightfold v2 Parser...")
    cfg_path = os.path.join(PROJECT_ROOT, "data", "config", "target_companies.json")
    with open(cfg_path, encoding="utf-8") as fp:
        comps = json.load(fp)

    slugs = [c["slug"] for c in comps]
    assert len(slugs) == len(set(slugs)), "Duplicate slugs detected in target_companies.json!"
    by_name = {c["name"].lower(): c for c in comps}

    expected_repairs = {
        "microsoft idc": ("eightfold", "microsoft"),
        "cisco": ("workday", "cisco"),
        "ge healthcare india": ("workday", "gehc"),
        "morgan stanley technology": ("workday", "ms"),
        "relx / elsevier tech hub": ("workday", "relx"),
        "broadcom": ("workday", "broadcom"),
        "doordash": ("greenhouse", "doordashusa"),
        "netapp india": ("eightfold", "netapp"),
        "cohesity": ("workday", "cohesity"),
        "sony india software centre": ("workday", "sonyglobal"),
        "plaid": ("ashby", "plaid"),
        "swiggy": ("smartrecruiters", "Swiggy"),
        "amplitude": ("ashby", "amplitude"),
        "hubspot": ("greenhouse", "hubspotjobs"),
        "canva": ("smartrecruiters", "Canva"),
        "docker": ("ashby", "docker"),
        "razorpay": ("greenhouse", "razorpaysoftwareprivatelimited"),
        "cred": ("lever", "cred"),
        "airtable": ("greenhouse", "airtable"),
    }
    for cname, (exp_prov, exp_slug) in expected_repairs.items():
        row = by_name.get(cname)
        assert row is not None, f"Missing repaired org: {cname}"
        assert row.get("active") is True and row.get("is_dream_org") is True
        assert row["ats_provider"] == exp_prov and row["slug"] == exp_slug, (
            f"{cname}: expected {(exp_prov, exp_slug)}, got {(row['ats_provider'], row['slug'])}"
        )

    for dead_slug in ("temporaltechnologies", "northerntrust", "experian", "microsoft-eightfold"):
        dead_rows = [c for c in comps if c["slug"] == dead_slug]
        assert dead_rows and all(not r.get("active", True) for r in dead_rows), (
            f"Expected dead duplicate '{dead_slug}' to be active=False"
        )

    # Zero duplicate active (ats_provider, career_url) pairs (prevents double polling same board)
    seen_active_boards: set[tuple[str, str]] = set()
    for c in comps:
        if not c.get("active", True):
            continue
        url_norm = (c.get("career_url") or "").strip().rstrip("/").lower()
        if url_norm:
            board_key = (c["ats_provider"].lower(), url_norm)
            assert board_key not in seen_active_boards, (
                f"Duplicate active (ats_provider, career_url) detected: {board_key} ({c['name']})"
            )
            seen_active_boards.add(board_key)

    # Atomic processed_jobs.json persistence: `.bak` recovery + empty-overwrite protection (>=20 entries)
    with tempfile.TemporaryDirectory() as tmp:
        ledger_path = os.path.join(tmp, "processed_jobs.json")
        seed = {"job_ids": {f"job_{i}": {"status": "PROCESSED"} for i in range(25)}, "composite_hashes": {}}
        save_processed_jobs_atomic(ledger_path, seed)
        loaded = load_processed_jobs_safe(ledger_path)
        assert len(loaded["job_ids"]) == 25

        # Accidental empty wipe must be blocked while >=20 entries exist
        save_processed_jobs_atomic(ledger_path, {"job_ids": {}, "composite_hashes": {}})
        still_intact = load_processed_jobs_safe(ledger_path)
        assert len(still_intact["job_ids"]) == 25, "Empty overwrite guard failed to protect >=20 entries!"

        # Corrupt primary recovers transparently from `.bak` snapshot
        save_processed_jobs_atomic(ledger_path, seed)
        with open(ledger_path, "w", encoding="utf-8") as fp:
            fp.write("{truncated-corrupt-json")
        recovered = load_processed_jobs_safe(ledger_path)
        assert len(recovered["job_ids"]) == 25, "Expected transparent `.bak` fallback on corrupt primary!"

    # EightfoldCollector parses both PCSX and v2 JSON shapes
    collector = EightfoldCollector()
    pcsx_payload = {
        "data": {
            "positions": [
                {
                    "id": "1001",
                    "name": "Senior SDET",
                    "locations": ["Bengaluru, India"],
                    "postedTs": 1766500000,
                    "positionUrl": "/careers/job/1001",
                }
            ]
        }
    }
    v2_payload = {
        "positions": [
            {
                "id": "2002",
                "name": "Lead QA Automation Engineer",
                "location": "Bengaluru, India",
                "t_create": 1766500000,
                "canonicalPositionUrl": "https://netapp.eightfold.ai/careers/job/2002",
            }
        ]
    }
    r1 = collector.parse_response("Microsoft IDC", "microsoft", pcsx_payload, "https://apply.careers.microsoft.com")
    r2 = collector.parse_response("NetApp India", "netapp", v2_payload, "https://netapp.eightfold.ai")
    assert len(r1) == 1 and r1[0].id == "eightfold_microsoft_1001"
    assert len(r2) == 1 and r2[0].id == "eightfold_netapp_2002" and r2[0].posted_at is not None
    print("   ✅ All 19 Tier-1 repairs, 0 duplicate slugs & Eightfold PCSX/v2 parser verified.")


def test_persistent_imap_connection_reuse() -> None:
    print("🧪 [2/4] Testing EmailAuthResolver Persistent IMAP Reuse & Transparent Reconnect...")
    stats = {"connects": 0, "noops": 0, "logouts": 0, "searches": 0}
    raw_msg = (
        b"From: no-reply@us.greenhouse-mail.io\r\n"
        b"Subject: Security code for Ping Identity\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
        b"Copy and paste this code into the security code field on your application: 43119197\r\n"
    )

    class FakeIMAP:
        def __init__(self, host: str, timeout: int = 15) -> None:
            _ = (host, timeout)
            stats["connects"] += 1
            self.alive = True

        def login(self, user: str, pwd: str) -> tuple[str, list[bytes]]:
            _ = (user, pwd)
            return ("OK", [b"Logged in"])

        def select(self, mailbox: str, readonly: bool = True) -> tuple[str, list[bytes]]:
            _ = (mailbox, readonly)
            return ("OK", [b"1"])

        def noop(self) -> tuple[str, list[bytes]]:
            stats["noops"] += 1
            return ("OK", [b"Still alive"])

        def search(self, charset: None, query: str) -> tuple[str, list[bytes]]:
            _ = (charset, query)
            stats["searches"] += 1
            if stats["searches"] == 3:
                # Simulate mid-poll socket abort to verify transparent reconnect
                raise imaplib.IMAP4.abort("Simulated socket reset")
            return ("OK", [b"101"])

        def fetch(self, mid: bytes, spec: str) -> tuple[str, list[tuple[bytes, bytes]]]:
            _ = (mid, spec)
            return ("OK", [(b"101 (BODY[] {120})", raw_msg)])

        def logout(self) -> tuple[str, list[bytes]]:
            stats["logouts"] += 1
            return ("BYE", [b"Logged out"])

    with patch("src.autofill.email_auth_resolver.imaplib.IMAP4_SSL", FakeIMAP):
        with EmailAuthResolver(gmail_user="test@example.com", gmail_app_password="app-password") as resolver:
            # 2 sequential queries with keep_open=True must reuse 1 single connection via NOOP
            m1 = resolver._search_recent_messages('(FROM "greenhouse-mail.io")', keep_open=True)
            m2 = resolver._search_recent_messages('(FROM "greenhouse-mail.io")', keep_open=True)
            assert len(m1) == 1 and len(m2) == 1
            assert stats["connects"] == 1, f"Expected 1 reused connection, got {stats['connects']}"
            assert stats["noops"] >= 1, f"Expected NOOP keepalive call, got {stats['noops']}"

            # 3rd query hits simulated IMAP4.abort -> transparently reconnects on attempt 2 & succeeds
            m3 = resolver._search_recent_messages('(FROM "greenhouse-mail.io")', keep_open=True)
            assert len(m3) == 1 and "43119197" in m3[0]["plain"]
            assert stats["connects"] == 2, f"Expected 1 reconnect (total 2), got {stats['connects']}"

        assert stats["logouts"] >= 1, "Expected clean logout on context-manager exit"

    print(
        f"   ✅ Persistent IMAP verified (connects={stats['connects']}, noops={stats['noops']}, logouts={stats['logouts']})."
    )


def test_vendor_pattern_classification() -> None:
    print("🧪 [3/4] Testing EIGHTFOLD_STANDARD & Expanded ORACLE_CLOUD_HCM Classification...")
    for ef_url in (
        "https://netapp.eightfold.ai/careers/job/12345",
        "https://apply.careers.microsoft.com/careers/apply?pid=99999",
        "https://careers.qualcomm.com/careers/job/446705",
        "https://careers.micron.com/careers/job/55123",
        "https://company.com/careers/apply?pid=888",
    ):
        assert classify_ats_pattern(ef_url) == ATSVendorPattern.EIGHTFOLD_STANDARD, (
            f"Expected EIGHTFOLD_STANDARD for {ef_url}, got {classify_ats_pattern(ef_url)}"
        )

    for oh_url in (
        "https://edbz.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX/job/55",
        "https://recruiting.example.com/sites/CX_1001/job/9876",
        "https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001",
    ):
        assert classify_ats_pattern(oh_url) == ATSVendorPattern.ORACLE_CLOUD_HCM, (
            f"Expected ORACLE_CLOUD_HCM for {oh_url}, got {classify_ats_pattern(oh_url)}"
        )

    # Non-Oracle recruiting subdomains (e.g. UKG/UltiPro/SuccessFactors/generic) MUST NOT misroute to ORACLE_CLOUD_HCM
    for non_oracle_url in (
        "https://recruiting.company.com/job/12345",
        "https://recruiting.ultipro.com/ORG1000/JobBoard/123",
        "https://recruiting.paylocity.com/recruiting/jobs/Details/123",
    ):
        assert classify_ats_pattern(non_oracle_url) != ATSVendorPattern.ORACLE_CLOUD_HCM, (
            f"Non-Oracle URL misrouted to ORACLE_CLOUD_HCM: {non_oracle_url}"
        )

    schema = get_vendor_schema(ATSVendorPattern.EIGHTFOLD_STANDARD)
    assert schema and "selectors" in schema
    for key in ("apply_button", "resume", "first_name", "email", "submit_button"):
        assert key in schema["selectors"], f"Missing selector '{key}' in EIGHTFOLD_STANDARD schema"
    print("   ✅ EIGHTFOLD_STANDARD & ORACLE_CLOUD_HCM classification and schemas verified.")


async def test_offline_playwright_apply_turbo_flows() -> None:
    print("🧪 [4/4] Testing Offline Playwright DOM Flows (Greenhouse PIN, Lever hCaptcha, Oracle PIN, Eightfold)...")
    filler = ATSAssistedFiller(headless=True)
    bulk = BulkApplyFastTrackEngine()

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        page = await browser.new_page()

        # 1. Greenhouse 8-box split security code auto-resolution
        gh_html = """
        <html><body>
          <h2>Enter the security code sent to your email</h2>
          <form onsubmit="event.preventDefault(); document.getElementById('gh-status').innerText='Application Submitted';">
            <input id="security-input-0" maxlength="1" />
            <input id="security-input-1" maxlength="1" />
            <input id="security-input-2" maxlength="1" />
            <input id="security-input-3" maxlength="1" />
            <input id="security-input-4" maxlength="1" />
            <input id="security-input-5" maxlength="1" />
            <input id="security-input-6" maxlength="1" />
            <input id="security-input-7" maxlength="1" />
            <button type="submit">Submit application</button>
          </form>
          <div id="gh-status"></div>
        </body></html>
        """
        await page.set_content(gh_html)
        with (
            patch.object(filler.email_auth, "is_configured", return_value=True),
            patch.object(filler.email_auth, "fetch_greenhouse_security_code", return_value="43119197"),
        ):
            ok_gh = await filler._auto_resolve_greenhouse_security_code(page, company="Ping Identity")
        assert ok_gh is True
        vals = [await page.locator(f"#security-input-{i}").input_value() for i in range(8)]
        assert "".join(vals) == "43119197", f"Expected 43119197 across split boxes, got {vals}"
        assert (await page.locator("#gh-status").inner_text()).strip() == "Application Submitted"

        # 2. Lever form-scoped autofill ignores sibling hCaptcha iframe & decoy input, NEVER clicks submit
        lever_html = """
        <html><body>
          <input name="name" id="decoy-outside" value="" />
          <form id="application-form" onsubmit="event.preventDefault(); window.__leverSubmitted=true;">
            <input name="name" id="lever-name" />
            <input name="email" id="lever-email" />
            <input name="phone" id="lever-phone" />
            <input name="org" id="lever-org" />
            <input id="location-input" />
            <input type="hidden" id="selected-location" />
            <button id="btn-submit" type="submit">SUBMIT APPLICATION</button>
          </form>
          <iframe src="https://newassets.hcaptcha.com/captcha/v1/fake"></iframe>
        </body></html>
        """
        await page.set_content(lever_html)
        lever_res = await bulk._fill_lever_humanized(
            page,
            "",
            {"job_id": "lever_cred_1", "company": "Cred", "title": "Senior SDET"},
        )
        assert lever_res["status"] == "NEEDS_AUTH_OR_HITL"
        assert lever_res["hitl_reason"] == "HCAPTCHA_1_CLICK_SUBMIT"
        assert lever_res["hcaptcha_detected"] is True
        assert await page.locator("#decoy-outside").input_value() == "", "Form scoping leaked onto outside decoy!"
        assert await page.locator("#lever-email").input_value() == bulk.master_data.personal.email
        assert not await page.evaluate("() => Boolean(window.__leverSubmitted)"), "Lever submit MUST NOT auto-click!"

        # 3. Oracle Cloud HCM email + off-viewport hidden checkbox + split 6-digit PIN gate autonomous resolution
        oracle_html = """
        <html><body>
          <div id="step-email">
            <input id="primary-email-0" type="email" />
            <input id="legal-disclaimer-checkbox" type="checkbox" class="input-row__hidden-control"
                   style="position:fixed; left:-9999px; width:1px; height:1px; opacity:0;" />
            <label for="legal-disclaimer-checkbox" id="legal-disclaimer-checkbox-label">I agree with the terms and conditions</label>
            <button type="button" id="btn-email-next" onclick="
              if (!document.getElementById('legal-disclaimer-checkbox').checked) return;
              document.getElementById('step-email').style.display='none';
              document.getElementById('step-pin').style.display='block';
            ">Next</button>
          </div>
          <div id="step-pin" style="display:none;">
            <input class="pin-box" maxlength="1" inputmode="numeric" id="pin-0" />
            <input class="pin-box" maxlength="1" inputmode="numeric" id="pin-1" />
            <input class="pin-box" maxlength="1" inputmode="numeric" id="pin-2" />
            <input class="pin-box" maxlength="1" inputmode="numeric" id="pin-3" />
            <input class="pin-box" maxlength="1" inputmode="numeric" id="pin-4" />
            <input class="pin-box" maxlength="1" inputmode="numeric" id="pin-5" />
            <button type="button" id="btn-pin-verify" onclick="
              document.getElementById('step-pin').style.display='none';
              document.getElementById('step-profile').style.display='block';
            ">Verify</button>
          </div>
          <div id="step-profile" style="display:none;">
            <input id="first-name" name="firstName" />
            <input id="last-name" name="lastName" />
            <input id="notice-period" aria-label="Notice Period" />
          </div>
        </body></html>
        """
        await page.set_content(oracle_html)
        with (
            patch.object(filler.email_auth, "is_configured", return_value=True),
            patch.object(filler.email_auth, "fetch_oracle_hcm_pin", return_value="849201"),
        ):
            oh_filled, _ = await filler._fill_oracle_hcm(page, None, company_hint="Texas Instruments")
        assert oh_filled >= 4, f"Expected >=4 Oracle HCM fields filled, got {oh_filled}"
        pin_vals = [await page.locator(f"#pin-{i}").input_value() for i in range(6)]
        assert "".join(pin_vals) == "849201", f"Expected Oracle PIN 849201, got {pin_vals}"
        assert await page.locator("#first-name").input_value() == filler.master_data.personal.first_name
        assert (
            await page.locator("#notice-period").input_value()
            == filler.master_data.get_effective_availability().notice_text
        )

        # 4. Eightfold AI career form autofill
        ef_html = """
        <html><body>
          <input data-test-id="first-name-input" />
          <input data-test-id="last-name-input" />
          <input type="email" name="email" />
          <input type="tel" name="phone" />
          <input name="noticePeriod" aria-label="Notice Period" />
          <input name="yearsExperience" aria-label="Years of Experience" />
        </body></html>
        """
        await page.set_content(ef_html)
        ef_filled, _ = await filler._fill_eightfold(page, None)
        assert ef_filled >= 5, f"Expected >=5 Eightfold fields filled, got {ef_filled}"
        assert (
            await page.locator("input[data-test-id='first-name-input']").input_value()
            == filler.master_data.personal.first_name
        )
        assert await page.locator("input[name='yearsExperience']").input_value() == str(
            filler.master_data.get_total_experience_years_int()
        )

        await browser.close()

    print("   ✅ Offline Playwright DOM flows verified (Greenhouse PIN, Lever hCaptcha, Oracle PIN, Eightfold).")


def main() -> None:
    print("=" * 76)
    print("  GATE 124: SPRINT C ATS BOARD REPAIRS, PERSISTENT IMAP & APPLY AGENT TURBO")
    print("=" * 76)
    test_repaired_tier1_watchlist_and_eightfold_v2()
    test_persistent_imap_connection_reuse()
    test_vendor_pattern_classification()
    asyncio.run(test_offline_playwright_apply_turbo_flows())
    print("\n🎉 ALL GATE 124 CHECKS PASSED (100%)!")


if __name__ == "__main__":
    main()
