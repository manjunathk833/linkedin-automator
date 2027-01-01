"""
Verification Gate 129: Isolated Autopilot Observability, Per-Page JPEG Step Recording,
Deterministic Bad-Fill Auditing, Atomic Run Manifests, Gmail CID Mailer & Watchdog Fallback.

Covers:
1. ContextVar isolation across concurrent asyncio workers + `OBSERVABILITY_ENABLED=0` kill switch
   + auth-screen skip (`auth_sign_in`, `otp_pin`).
2. Offline Playwright JPEG step capture (valid JPEG magic bytes), strict password/OTP/token
   `[REDACTED]` masking, and deterministic ground-truth bad-fill detection (`Indiana`, `YOE=68`,
   wrong notice period, disallowed tool `Cypress`, cross-company resume PDF, blank required pre-submit).
3. Atomic `manifest.json` persistence, `build_agent_audit_dump()`, `save_agent_audit()`,
   `mark_report_sent()`, 14-day retention pruning, and `get_unreported_runs()` watchdog fallback.
4. Gmail inline CID HTML report rendering, strict MIME byte ceiling truncation, HTML escaping,
   stuck-job copy-paste resume prompt, and local HTML archive generation.
5. Wiring check across `ats_filler.py`, `bulk_apply_engine.py`, `system_health.py`, and `main.py`.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from playwright.async_api import async_playwright

from src.observability import (
    audit_step_fields_against_ground_truth,
    build_agent_audit_dump,
    dispatch_unreported_run_fallbacks,
    emit_step_checkpoint,
    finalize_run_manifest,
    get_unreported_runs,
    is_observability_enabled,
    load_run_manifest,
    mark_report_sent,
    observe_job_context,
    prune_old_run_artifacts,
    redact_sensitive_field,
    save_agent_audit,
    send_autopilot_audit_report,
)

MOCK_MASTER = {
    "personal": {
        "email": "candidate.mock@example.com",
        "phone": "+919876543210",
    },
    "legal_and_compliance": {
        "notice_period_days": 60,
    },
}

MOCK_WHITELIST = {
    "learning_roadmap": ["typescript", "wiremock", "deepeval"],
    "disallowed_hallucinations": ["cypress", "golang", "rust"],
}


def test_kill_switch_and_redaction() -> None:
    prev = os.environ.get("OBSERVABILITY_ENABLED")
    try:
        os.environ["OBSERVABILITY_ENABLED"] = "0"
        assert is_observability_enabled() is False
        with observe_job_context("run_disabled", {"job_id": "1"}) as rec:
            assert rec is None
        os.environ["OBSERVABILITY_ENABLED"] = "1"
        assert is_observability_enabled() is True
    finally:
        if prev is None:
            os.environ.pop("OBSERVABILITY_ENABLED", None)
        else:
            os.environ["OBSERVABILITY_ENABLED"] = prev

    assert redact_sensitive_field("Account Password", "pwd", "password", "SuperSecret123!") == "[REDACTED]"
    assert redact_sensitive_field("Email Verification Code", "otp_pin", "text", "654321") == "[REDACTED]"
    assert redact_sensitive_field("City", "city", "text", "Bengaluru") == "Bengaluru"
    print("✅ PASS [1/5]: Kill switch (`OBSERVABILITY_ENABLED=0`) and password/OTP redaction verified.")


def test_deterministic_bad_fill_auditor() -> None:
    bad_fields = [
        {"label": "Country / State", "name": "state", "type": "text", "value": "Indiana", "required": True},
        {
            "label": "Phone Country Code",
            "name": "dial",
            "type": "text",
            "value": "British Indian Ocean Territory (+246)",
            "required": True,
        },
        {"label": "Total Years of Experience", "name": "yoe", "type": "text", "value": "68", "required": True},
        {"label": "Email Address", "name": "email", "type": "email", "value": "wrong@example.com", "required": True},
        {"label": "Phone Number", "name": "phone", "type": "tel", "value": "+919999999999", "required": True},
        {"label": "Notice Period", "name": "notice", "type": "text", "value": "30 Days", "required": True},
        {
            "label": "Describe Automation Stack",
            "name": "stack",
            "type": "textarea",
            "value": "Built Cypress and WireMock suites",
            "required": False,
        },
        {
            "label": "Attached Resume File",
            "name": "resume_file",
            "type": "file",
            "value": "Manjunath_HK_WrongCorp_999_Resume.pdf",
            "required": False,
        },
        {"label": "Work Authorization *", "name": "work_auth", "type": "text", "value": "", "required": True},
        {"label": "Password", "name": "password", "type": "password", "value": "[REDACTED]", "required": True},
    ]
    flags = audit_step_fields_against_ground_truth(
        bad_fields,
        company="Nvidia",
        step_name="workday_review_pre_submit",
        is_pre_submit=True,
        master_data=MOCK_MASTER,
        whitelist_data=MOCK_WHITELIST,
    )
    codes = {f["code"] for f in flags}
    expected_codes = {
        "TERRITORY_HALLUCINATION",
        "YOE_SANITY_LEAK",
        "EMAIL_MISMATCH",
        "PHONE_MISMATCH",
        "NOTICE_PERIOD_MISMATCH",
        "DISALLOWED_TOOL_MENTION",
        "CROSS_COMPANY_RESUME_PDF",
        "BLANK_REQUIRED_PRE_SUBMIT",
    }
    missing = expected_codes - codes
    assert not missing, f"Missing expected bad-fill codes: {missing} (got {codes})"

    clean_fields = [
        {"label": "State", "name": "state", "type": "text", "value": "Karnataka", "required": True},
        {"label": "Total Years of Experience", "name": "yoe", "type": "text", "value": "7", "required": True},
        {"label": "Email", "name": "email", "type": "email", "value": "candidate.mock@example.com", "required": True},
        {"label": "Phone", "name": "phone", "type": "tel", "value": "+91 9876543210", "required": True},
        {"label": "Notice Period", "name": "notice", "type": "text", "value": "60 Days", "required": True},
        {
            "label": "Stack",
            "name": "stack",
            "type": "textarea",
            "value": "Java, Python, Playwright, REST Assured",
            "required": False,
        },
        {
            "label": "Attached Resume File",
            "name": "resume_file",
            "type": "file",
            "value": "Manjunath_HK_Nvidia_12345_Resume.pdf",
            "required": False,
        },
    ]
    clean_flags = audit_step_fields_against_ground_truth(
        clean_fields,
        company="Nvidia",
        step_name="workday_review_pre_submit",
        is_pre_submit=True,
        master_data=MOCK_MASTER,
        whitelist_data=MOCK_WHITELIST,
    )
    assert clean_flags == [], f"Expected 0 flags on clean form, got: {clean_flags}"
    print("✅ PASS [2/5]: Deterministic ground-truth bad-fill auditor (all 8 fault classes + clean pass) verified.")


async def _run_playwright_step_capture_checks(tmp_runs: Path) -> dict[str, dict]:
    job_artifacts: dict[str, dict] = {}
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(viewport={"width": 1280, "height": 800})

        async def _simulate_job(jid: str, company: str, html_pages: list[tuple[str, bool, str]]) -> None:
            page = await context.new_page()
            try:
                with observe_job_context(
                    "autopilot_20270101_184500", {"job_id": jid, "company": company}, runs_root=tmp_runs
                ) as rec:
                    assert rec is not None
                    # Auth screens must be skipped completely
                    skipped = await emit_step_checkpoint(page, "auth_sign_in", vendor="WORKDAY_STANDARD")
                    assert skipped is None, "Auth screen must never be screenshotted!"

                    for step_name, is_pre_submit, html_body in html_pages:
                        await page.set_content(html_body)
                        st = await emit_step_checkpoint(
                            page, step_name, vendor="WORKDAY_STANDARD", is_pre_submit=is_pre_submit
                        )
                        assert st is not None, f"Checkpoint returned None for {step_name}"
                        jpg = Path(st["screenshot_path"])
                        assert jpg.exists() and jpg.stat().st_size > 1000
                        assert jpg.read_bytes()[:3] == b"\xff\xd8\xff", "Screenshot must be valid JPEG!"
                        snap = json.loads(Path(st["snapshot_json_path"]).read_text(encoding="utf-8"))
                        for fld in snap["fields"]:
                            if fld["type"] == "password" or "otp" in fld["name"].lower():
                                assert fld["value"] == "[REDACTED]", f"Secret leaked in snapshot: {fld}"

                    job_artifacts[jid] = {
                        "steps": list(rec["steps"]),
                        "audit_flags": list(rec["audit_flags"]),
                        "vendor": rec["vendor"],
                    }
            finally:
                await page.close()

        step1_html = """
        <html><body style="font-family:Arial;padding:24px;">
          <h2>Step 1: My Information</h2>
          <label for="email">Email</label><input id="email" type="email" value="candidate.mock@example.com" required />
          <label for="pwd">Password</label><input id="pwd" type="password" value="DoNotLeakPassword!" />
          <label for="otp">Verification Code</label><input id="otp" name="otp" type="text" value="998877" />
          <label for="state">State</label><input id="state" type="text" value="Karnataka" required />
        </body></html>
        """
        step2_bad_html = """
        <html><body style="font-family:Arial;padding:24px;">
          <h2>Step 2: Review Before Submit</h2>
          <label for="yoe">Total Years of Experience</label><input id="yoe" type="text" value="68" required />
          <label for="req_empty">Current Notice Period *</label><input id="req_empty" type="text" value="" required />
          <div data-automation-id="file-upload-item-name">Manjunath_HK_OtherOrg_111_Resume.pdf</div>
        </body></html>
        """
        parked_html = """
        <html><body style="font-family:Arial;padding:24px;">
          <h2>hCaptcha Verification Required</h2>
          <label for="q1">Why do you want to join?</label><textarea id="q1" required></textarea>
        </body></html>
        """

        # Run 2 jobs concurrently via asyncio.gather to verify zero ContextVar leakage
        await asyncio.gather(
            _simulate_job(
                "job_completed_1",
                "AcmeCloud",
                [("workday_my_information", False, step1_html), ("workday_review_pre_submit", True, step2_bad_html)],
            ),
            _simulate_job("job_parked_2", "CaptchaCorp", [("final_needs_auth_or_hitl", False, parked_html)]),
        )
        await browser.close()

    assert len(job_artifacts["job_completed_1"]["steps"]) == 2
    assert len(job_artifacts["job_parked_2"]["steps"]) == 1
    assert any(f["code"] == "YOE_SANITY_LEAK" for f in job_artifacts["job_completed_1"]["audit_flags"])
    assert any(f["code"] == "BLANK_REQUIRED_PRE_SUBMIT" for f in job_artifacts["job_completed_1"]["audit_flags"])
    assert any(f["code"] == "CROSS_COMPANY_RESUME_PDF" for f in job_artifacts["job_completed_1"]["audit_flags"])
    print(
        "✅ PASS [3/5]: Concurrent Playwright JPEG capture, auth-skip, redaction & live DOM bad-fill detection verified."
    )
    return job_artifacts


def test_manifest_mailer_mime_cap_and_watchdog_fallback() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp_runs = Path(td) / "autopilot_runs"
        job_artifacts = asyncio.run(_run_playwright_step_capture_checks(tmp_runs))

        run_id = "autopilot_20270101_184500"
        mpath = finalize_run_manifest(
            run_id=run_id,
            trigger_source="antigravity_automation",
            status="COMPLETED",
            elapsed_sec=18.4,
            applied_items=[
                {
                    "job_id": "job_completed_1",
                    "company": "AcmeCloud",
                    "title": "Staff SDET <script>alert(1)</script>",
                    "vendor": "WORKDAY_STANDARD",
                    "url": "https://acme.myworkdayjobs.com/job/1",
                }
            ],
            parked_items=[
                {
                    "job_id": "job_parked_2",
                    "company": "CaptchaCorp",
                    "title": "Lead QA Engineer",
                    "vendor": "LEVER_STANDARD",
                    "url": "https://jobs.lever.co/captchacorp/2",
                    "reason": "HCAPTCHA_1_CLICK_SUBMIT",
                    "unmapped_fields": ["Why do you want to join?"],
                }
            ],
            error_items=[],
            referral_held_items=[
                {
                    "job_id": "job_ref_3",
                    "company": "Google",
                    "title": "Senior SWE in Test",
                    "hold_reason": "FORTRESS_TOP30",
                    "url": "https://careers.google.com/jobs/3",
                }
            ],
            pruned_count=4,
            job_artifacts=job_artifacts,
            runs_root=tmp_runs,
        )
        assert mpath is not None and mpath.exists()

        # Verify agent audit dump & multimodal audit persistence
        dump = build_agent_audit_dump(run_id=run_id, runs_root=tmp_runs)
        assert dump["status"] == "ok" and dump["counts"]["screenshots"] == 3
        assert len(dump["completed_jobs"][0]["screenshots"]) == 2
        assert len(dump["stuck_or_parked_jobs"][0]["screenshots"]) == 1

        saved = save_agent_audit(
            run_id,
            {
                "verdict": "FLAGGED",
                "summary": "Detected YOE=68 leak on AcmeCloud review page.",
                "reviewed_screenshots": 3,
                "findings": [
                    {
                        "job_id": "job_completed_1",
                        "company": "AcmeCloud",
                        "step_name": "workday_review_pre_submit",
                        "severity": "CRITICAL",
                        "field": "Total Years of Experience",
                        "issue": "Screenshot shows 68 instead of 7",
                        "expected": "7",
                    }
                ],
            },
            runs_root=tmp_runs,
        )
        assert saved is not None and saved["agent_audit"]["verdict"] == "FLAGGED"

        # Verify dry-run mailer: inline CIDs + HTML escaping + copy-paste resume prompt + archive
        mail_res = send_autopilot_audit_report(run_id=run_id, runs_root=tmp_runs, dry_run=True)
        assert mail_res["ok"] is True and mail_res["embedded_images"] == 3
        assert mail_res["omitted_images"] == 0 and mail_res["within_15mb_cap"] is True
        archive_html = Path(mail_res["archive_path"]).read_text(encoding="utf-8")
        assert "<script>alert(1)</script>" not in archive_html, "XSS escaping failed!"
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in archive_html
        assert f"Finish the stuck/parked applications from {run_id}: job_parked_2" in archive_html
        assert "Screenshot shows 68 instead of 7" in archive_html
        assert "Google" in archive_html

        # Verify strict MIME ceiling truncation when budget is tight (reserve is 256 KB)
        tight_res = send_autopilot_audit_report(
            run_id=run_id, runs_root=tmp_runs, dry_run=True, max_mime_bytes=270 * 1024
        )
        assert tight_res["omitted_images"] >= 1, f"Expected overflow omission under tight budget, got {tight_res}"

        # Verify unreported-run watchdog detection + mark_report_sent dedup
        manifest_raw = load_run_manifest(run_id, runs_root=tmp_runs)
        assert manifest_raw is not None
        ten_mins_ago = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(timespec="seconds")
        manifest_raw["completed_at_utc"] = ten_mins_ago
        mpath.write_text(json.dumps(manifest_raw), encoding="utf-8")

        unrep = get_unreported_runs(min_age_minutes=5.0, runs_root=tmp_runs)
        assert [u["run_id"] for u in unrep] == [run_id]

        fb_res = dispatch_unreported_run_fallbacks(min_age_minutes=5.0, runs_root=tmp_runs, dry_run=True)
        assert len(fb_res) == 1 and fb_res[0]["ok"] is True

        mark_report_sent(
            run_id, archive_path=mail_res["archive_path"], mime_bytes=mail_res["mime_bytes"], runs_root=tmp_runs
        )
        assert get_unreported_runs(min_age_minutes=5.0, runs_root=tmp_runs) == []

        # Verify 14-day retention pruning leaves fresh run intact and removes old directory
        old_dir = tmp_runs / "autopilot_20250101_000000"
        old_dir.mkdir(parents=True, exist_ok=True)
        (old_dir / "manifest.json").write_text("{}", encoding="utf-8")
        old_ts = time.time() - 20 * 86400
        os.utime(old_dir, (old_ts, old_ts))
        pruned_dirs = prune_old_run_artifacts(keep_days=14, runs_root=tmp_runs)
        assert pruned_dirs == 1 and not old_dir.exists() and (tmp_runs / run_id).exists()

    print(
        "✅ PASS [4/5]: Atomic manifest, agent vision merge, CID mailer, MIME cap, watchdog fallback & 14d pruning verified."
    )


def test_minimal_isolation_wiring() -> None:
    from src.autofill.ats_filler import resolve_canonical_ats_url
    from src.autofill.form_mapper import FormFieldMapper

    ats_src = (PROJECT_ROOT / "src" / "autofill" / "ats_filler.py").read_text(encoding="utf-8")
    bulk_src = (PROJECT_ROOT / "src" / "autofill" / "bulk_apply_engine.py").read_text(encoding="utf-8")
    health_src = (PROJECT_ROOT / "src" / "notifier" / "system_health.py").read_text(encoding="utf-8")
    main_src = (PROJECT_ROOT / "main.py").read_text(encoding="utf-8")
    wd_src = (PROJECT_ROOT / "src" / "ingestion" / "workday.py").read_text(encoding="utf-8")

    assert "emit_step_checkpoint" in ats_src
    assert "Workday Pass:" not in ats_src, "Fast-park cheat sheet must never display plaintext Workday password!"
    assert "observe_job_context" in bulk_src and "finalize_run_manifest" in bulk_src
    assert "dispatch_unreported_run_fallbacks" in health_src
    assert "autopilot-audit-dump" in main_src and "autopilot-report" in main_src
    assert "https://{active_host}/en-US/" in wd_src, "Workday fallback job_url must preserve datacenter subdomain!"

    # Verify /ja-JP/ -> /en-US/ Workday URL normalization
    jp_url = "https://mufgub.wd3.myworkdayjobs.com/ja-JP/MUFG-Careers/job/Bengaluru/Senior-Test-Engineer_10081744-WD"
    en_url = resolve_canonical_ats_url(jp_url, company="MUFG")
    assert "/en-US/" in en_url and "/ja-JP/" not in en_url, f"Expected /en-US/ normalization, got {en_url}"

    # Verify unit-aware monthly salary (/12) and weeks/months notice conversion in FormFieldMapper
    mapper = FormFieldMapper()
    mapper.master_data = {
        "personal": {},
        "profiles": {},
        "skills_years_of_experience": {"total_years": 7},
        "legal_and_compliance": {
            "current_ctc": "17,00,000 INR",
            "current_ctc_numeric": 1700000,
            "expected_ctc": "27,00,000 INR",
            "expected_ctc_numeric": 2700000,
            "notice_period_days": 60,
            "notice_period_text": "60 Days",
        },
    }
    assert mapper.resolve_field_value("Current monthly salary (optional)") == "141667"
    assert mapper.resolve_field_value("Expected monthly salary *") == "225000"
    assert mapper.resolve_field_value("Notice period - Please provide in number of weeks *") == "9"
    assert mapper.resolve_field_value("Notice period in months") == "2"

    print(
        "✅ PASS [5/5]: Surgical wiring, /en-US/ Workday rewrite, unit-aware salary/notice, password masking & .wd1. URL verified."
    )


if __name__ == "__main__":
    test_kill_switch_and_redaction()
    test_deterministic_bad_fill_auditor()
    test_manifest_mailer_mime_cap_and_watchdog_fallback()
    test_minimal_isolation_wiring()
    print("\n🎉 GATE 129 PASSED: Isolated Autopilot Observability, Visual Audit & Gmail CID Mailer verified!")
