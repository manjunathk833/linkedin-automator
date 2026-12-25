#!/usr/bin/env python3
"""
Verification Gate 123: Referral-First Auto-SLA Graduation, Grounded Serving-Notice Outreach & UI Control Plane
==============================================================================================================
Validates all Sprint B deliverables strictly offline without mutating production config or DB files:
1. Unified `is_high_roi_referral_org()` + fixed `routing_strategy["routing_tier"]` detection without
   regressing selective direct-apply orgs (`OneTrust`, `Barclays`, `Vodafone`, `HP Inc`, `NielsenIQ`).
2. SQLite 48h/72h `evaluate_referral_sla_status()` across HOLD_WITHIN_SLA, SLA_EXPIRED_AUTO_RELEASED
   (both active-outreach timeout & untouched-queue timeout), and ALREADY_REFERRED lock +
   `BulkApplyFastTrackEngine` auto-graduation (`sla_graduated_count`, `sla_graduated_jobs`).
3. Grounded `PostOutreachComposer` & `ReferralNoteGenerator`: zero learning-roadmap tools
   (`TypeScript`/`Pact`/`WireMock`), canonical `manjunath-h-k` LinkedIn URL, `validate_referral_outreach_text()`,
   and dynamic `serving_notice` + `LWD` + `holding_offer=True` pitch injection within strict char limits.
4. FastAPI `/api/config/sniper`, `/api/config/availability` (isolated temp override path), and
   `/api/referral/sla-status` endpoints.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import os
import sys
import tempfile
from datetime import date

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, PROJECT_ROOT)

import httpx

import src.ui.app as ui_app_module
from src.autofill.bulk_apply_engine import BulkApplyFastTrackEngine, evaluate_referral_hold
from src.config import AvailabilityConfig, compute_effective_availability
from src.posts.outreach_composer import PostOutreachComposer
from src.storage.database import ApplicationDatabase
from src.tailor.referral_generator import (
    InterviewRouter,
    ReferralNoteGenerator,
    is_high_roi_referral_org,
    validate_referral_outreach_text,
)


def test_unified_high_roi_and_nested_routing_tier() -> None:
    print("🧪 [1/4] Testing Unified High-ROI Registry & Fixed routing_strategy['routing_tier']...")
    for org in ("Glean", "Rippling", "Cohesity", "MathWorks", "Palo Alto Networks", "Okta", "Swiggy", "Stripe"):
        ok, label, _ = is_high_roi_referral_org(org)
        assert ok and label, f"Expected {org} to be high-ROI referral org"

    # Lower-ROI / broad is_dream_org companies MUST still direct-apply even with nested TIER_2_REFERRAL_SLA
    for direct_org in ("OneTrust", "Barclays", "Vodafone", "HP Inc India", "NielsenIQ"):
        ok, _, _ = is_high_roi_referral_org(direct_org)
        assert not ok, f"Expected {direct_org} to direct-apply, not high-ROI hold"
        held, _ = evaluate_referral_hold(
            {
                "is_dream_org": True,
                "routing_strategy": {"routing_tier": "TIER_2_REFERRAL_SLA"},
                "job_details": {"company": direct_org},
            },
            company=direct_org,
        )
        assert not held, f"Expected {direct_org} to stay direct-apply even with nested TIER_2_REFERRAL_SLA"

    # Nested routing_strategy['routing_tier'] MUST trigger for Tier-0 / Tier-1A Fortress orgs (fixing blind-key bug)
    held_wd, reason_wd = evaluate_referral_hold(
        {
            "is_dream_org": True,
            "routing_strategy": {"routing_tier": "TIER_2_REFERRAL_SLA"},
            "job_details": {"company": "Glean"},
        },
        company="Glean",
    )
    assert held_wd and reason_wd, "Expected Glean nested TIER_2_REFERRAL_SLA to hold"

    # Fortress org gets 72h SLA while standard Elite gets 48h SLA in InterviewRouter
    r_fortress = InterviewRouter.classify_job_strategy(
        {"company_name": "Palo Alto Networks", "source": "workday", "is_dream_org": True}
    )
    r_elite = InterviewRouter.classify_job_strategy(
        {"company_name": "Swiggy", "source": "workday", "is_dream_org": True}
    )
    assert r_fortress["referral_sla_hours"] == 72.0, (
        f"Expected 72h Fortress SLA, got {r_fortress['referral_sla_hours']}"
    )
    assert r_elite["referral_sla_hours"] == 48.0, f"Expected 48h Elite SLA, got {r_elite['referral_sla_hours']}"
    print("   ✅ Unified High-ROI registry, nested routing_tier fix & 48h/72h SLA routing verified.")


def test_sqlite_sla_timer_and_auto_graduation() -> None:
    print("🧪 [2/4] Testing SQLite 48h/72h Auto-SLA Graduation & ALREADY_REFERRED Lock...")
    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, "test_sla.db")
        db = ApplicationDatabase(db_path=db_path)
        now = datetime.datetime.utcnow()

        # Case 1: Active outreach sent 20h ago for Okta (48h SLA) -> HOLD_WITHIN_SLA (~28h left)
        oid_fresh = db.log_referral_outreach(
            job_id="job_okta_fresh",
            company_name="Okta",
            job_title="Senior SDET",
            outreach_type="connection_note",
            note_content="Hi there",
            status="CONNECTION_SENT",
        )
        t_20h = (now - datetime.timedelta(hours=20)).isoformat() + "Z"
        with db._get_connection() as conn:
            conn.execute(
                "UPDATE referral_outreach SET created_at = ?, updated_at = ? WHERE outreach_id = ?",
                (t_20h, t_20h, oid_fresh),
            )
            conn.commit()
        sla_fresh = db.evaluate_referral_sla_status("job_okta_fresh", "Okta", is_fortress=False, now_utc=now)
        assert sla_fresh["state"] == "HOLD_WITHIN_SLA" and sla_fresh["should_hold"] is True
        assert 27.0 <= sla_fresh["remaining_hours"] <= 29.0

        # Case 2: Active outreach sent 50h ago for Okta (48h SLA) -> SLA_EXPIRED_AUTO_RELEASED!
        t_50h = (now - datetime.timedelta(hours=50)).isoformat() + "Z"
        with db._get_connection() as conn:
            conn.execute(
                "UPDATE referral_outreach SET created_at = ?, updated_at = ? WHERE outreach_id = ?",
                (t_50h, t_50h, oid_fresh),
            )
            conn.commit()
        sla_exp = db.evaluate_referral_sla_status("job_okta_fresh", "Okta", is_fortress=False, now_utc=now)
        assert (
            sla_exp["state"] == "SLA_EXPIRED_AUTO_RELEASED"
            and sla_exp["should_hold"] is False
            and sla_exp["sla_expired"] is True
        )

        # Case 3: Fortress Top-30 (Palo Alto Networks, 72h SLA) at 50h -> STILL HELD; at 75h -> AUTO-RELEASED
        oid_panw = db.log_referral_outreach(
            job_id="job_panw_1",
            company_name="Palo Alto Networks",
            job_title="Staff SDET",
            outreach_type="connection_note",
            note_content="Hi there",
            status="DM_SENT",
        )
        with db._get_connection() as conn:
            conn.execute(
                "UPDATE referral_outreach SET created_at = ?, updated_at = ? WHERE outreach_id = ?",
                (t_50h, t_50h, oid_panw),
            )
            conn.commit()
        sla_panw_50 = db.evaluate_referral_sla_status("job_panw_1", "Palo Alto Networks", is_fortress=True, now_utc=now)
        assert sla_panw_50["state"] == "HOLD_WITHIN_SLA" and sla_panw_50["should_hold"] is True

        t_75h = (now - datetime.timedelta(hours=75)).isoformat() + "Z"
        with db._get_connection() as conn:
            conn.execute(
                "UPDATE referral_outreach SET created_at = ?, updated_at = ? WHERE outreach_id = ?",
                (t_75h, t_75h, oid_panw),
            )
            conn.commit()
        sla_panw_75 = db.evaluate_referral_sla_status("job_panw_1", "Palo Alto Networks", is_fortress=True, now_utc=now)
        assert sla_panw_75["state"] == "SLA_EXPIRED_AUTO_RELEASED" and sla_panw_75["should_hold"] is False

        # Case 4: REFERRED contact -> ALWAYS holds as ALREADY_REFERRED (never cold-apply over referral!)
        db.update_referral_status(oid_panw, status="REFERRED")
        sla_ref = db.evaluate_referral_sla_status("job_panw_1", "Palo Alto Networks", is_fortress=True, now_utc=now)
        assert sla_ref["state"] == "ALREADY_REFERRED" and sla_ref["should_hold"] is True

        # Case 4b: Stale company outreach from 15 days ago (different job_id) MUST NOT expire a brand-new job queued today!
        t_15d = (now - datetime.timedelta(days=15)).isoformat() + "Z"
        oid_old_co = db.log_referral_outreach(
            job_id="old_req_stripe_001",
            company_name="Stripe",
            job_title="Senior SDET",
            outreach_type="connection_note",
            note_content="Hi there",
            status="CONNECTION_SENT",
        )
        with db._get_connection() as conn:
            conn.execute(
                "UPDATE referral_outreach SET created_at = ?, updated_at = ? WHERE outreach_id = ?",
                (t_15d, t_15d, oid_old_co),
            )
            conn.commit()
        sla_new_req = db.evaluate_referral_sla_status(
            "brand_new_stripe_002",
            "Stripe",
            is_fortress=True,
            queued_since_ts=datetime.datetime.now(datetime.timezone.utc).timestamp(),
            now_utc=now,
        )
        assert sla_new_req["state"] == "HOLD_WITHIN_SLA" and sla_new_req["should_hold"] is True, (
            f"15-day-old outreach from a prior req must not auto-release a brand-new job: {sla_new_req}"
        )

        # Case 5: evaluate_referral_hold(check_sla=True) & BulkApplyFastTrackEngine untouched-queue graduation
        held_ok, reason_ok = evaluate_referral_hold(
            {"job_id": "job_okta_fresh", "job_details": {"company": "Okta"}},
            company="Okta",
            check_sla=True,
            db=db,
        )
        assert held_ok is False and "SLA_EXPIRED_AUTO_RELEASED" in reason_ok

        held_ref, reason_ref = evaluate_referral_hold(
            {"job_id": "job_panw_1", "job_details": {"company": "Palo Alto Networks"}},
            company="Palo Alto Networks",
            check_sla=True,
            db=db,
        )
        assert held_ref is True and "ALREADY_REFERRED" in reason_ref

        # Untouched file aged 80h in approved_queue auto-graduates cleanly
        approved_dir = os.path.join(tmp, "approved")
        os.makedirs(approved_dir, exist_ok=True)
        old_file = os.path.join(approved_dir, "job_old_glean.json")
        with open(old_file, "w", encoding="utf-8") as fp:
            json.dump({"job_id": "job_old_glean", "job_details": {"company": "Glean", "title": "Senior SDET"}}, fp)
        old_ts = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=80)).timestamp()
        os.utime(old_file, (old_ts, old_ts))

        eng = BulkApplyFastTrackEngine(approved_dir=approved_dir)
        batch = eng.list_queue_batch(batch_size=10, ignore_tiers=False)
        assert len(batch) == 1 and batch[0]["job_id"] == "job_old_glean" and batch[0]["sla_graduated"] is True
        assert len(eng.last_sla_graduated_jobs) == 1

    print("   ✅ 48h/72h SQLite SLA timers, ALREADY_REFERRED lock & BulkApply auto-graduation verified.")


def test_grounded_outreach_and_serving_notice_injection() -> None:
    print("🧪 [3/4] Testing Grounded PostOutreachComposer & Serving-Notice Pitch Injection...")
    composer = PostOutreachComposer()
    post_sample = {
        "author_name": "Siddharth Rao",
        "author_headline": "QA Engineering Manager @ Stripe",
        "author_role_category": "LEADER",
        "company_name": "Stripe",
        "extracted_job_codes": ["REQ-4421"],
    }
    job_sample = {
        "job_id": "greenhouse_stripe_8045905",
        "company_name": "Stripe",
        "job_title": "Senior SDET",
        "requisition_id": "8045905",
        "url": "https://boards.greenhouse.io/stripe/jobs/8045905",
    }

    avail_emp = compute_effective_availability(
        AvailabilityConfig(status="employed_not_serving", base_notice_days=60, holding_offer=False),
        today=date(2026, 12, 24),
    )
    avail_srv = compute_effective_availability(
        AvailabilityConfig(status="serving_notice", last_working_day="2027-02-28", holding_offer=True),
        today=date(2027, 1, 15),
    )

    # 1. PostOutreachComposer default & serving_notice must be 100% grounded (ZERO TypeScript/Pact/WireMock/old URL)
    for avail_case, expect_serving in ((avail_emp, False), (avail_srv, True)):
        note = composer.generate_connection_note(post_sample, avail=avail_case)
        inmail = composer.generate_inmail_pitch(post_sample, avail=avail_case)
        email = composer.generate_email_draft(post_sample, "siddharth@stripe.com", avail=avail_case)

        assert len(note) <= 300, f"Post note too long ({len(note)}): {note}"
        assert len(inmail) <= 1000, f"Post inmail too long ({len(inmail)}): {inmail}"
        for text in (note, inmail, email["body"]):
            ok, viol = validate_referral_outreach_text(text)
            assert ok, f"Post outreach failed grounding guardrail: {viol}"
            for bad in ("typescript", "wiremock", "pact", "ab30b1146"):
                assert bad not in text.lower(), f"Forbidden token '{bad}' leaked into post outreach!"
        if expect_serving:
            assert "Serving notice" in note and "holding offer" in note.lower()
            assert "Serving notice (LWD: 28 Feb, 44d left) · holding offer" in inmail
            assert "Serving notice (LWD: 28 Feb, 44d left) · holding offer" in email["body"]
        else:
            assert "Serving notice" not in note and "Serving notice" not in inmail

    # 2. ReferralNoteGenerator serving_notice pitch injection stays <=300 / <=1000 & grounded
    ref_note_srv = ReferralNoteGenerator.generate_connection_note(job_sample, recipient_name="Priya", avail=avail_srv)
    ref_inmail_srv = ReferralNoteGenerator.generate_inmail_pitch(job_sample, recipient_name="Priya", avail=avail_srv)
    ref_dm_srv = ReferralNoteGenerator.generate_post_acceptance_dm(job_sample, recipient_name="Priya", avail=avail_srv)
    assert len(ref_note_srv) <= 300 and "Serving notice (44d left, holding offer)" in ref_note_srv
    assert len(ref_inmail_srv) <= 1000 and "Serving notice (LWD: 28 Feb, 44d left) · holding offer" in ref_inmail_srv
    assert "Serving notice (LWD: 28 Feb, 44d left) · holding offer" in ref_dm_srv
    for txt in (ref_note_srv, ref_inmail_srv, ref_dm_srv):
        ok, viol = validate_referral_outreach_text(txt)
        assert ok, f"Referral outreach failed grounding guardrail: {viol}"

    # 3. Ultra-long Workday URL + serving_notice condenses cleanly without slicing 'Best regards' mid-word
    long_url_job = {
        "job_id": "workday_panw_long",
        "company_name": "Palo Alto Networks",
        "job_title": "Principal Staff Software Development Engineer in Test (Cloud Security Platform)",
        "requisition_id": "JR-2026-999888",
        "url": (
            "https://paloaltonetworks.wd5.myworkdayjobs.com/en-US/External_Careers/job/"
            "Bengaluru-Karnataka-India/Principal-Staff-Software-Development-Engineer-in-Test-"
            "Cloud-Security-Platform-Automation-Framework-Architecture_JR-2026-999888"
            "?utm_source=linkedin&utm_medium=social_referral&utm_campaign=q1_2027_india_hiring_wave"
        ),
    }
    long_inmail = ReferralNoteGenerator.generate_inmail_pitch(long_url_job, recipient_name="Arundhati", avail=avail_srv)
    assert len(long_inmail) <= 1000, f"Long-URL inmail exceeded 1000 chars ({len(long_inmail)})"
    assert "Best regards" in long_inmail and "Manjunath H K" in long_inmail, (
        f"Expected closing CTA/signature preserved after condensation: {long_inmail[-120:]}"
    )
    ok_long, viol_long = validate_referral_outreach_text(long_inmail)
    assert ok_long, f"Condensed long-URL inmail failed grounding guardrail: {viol_long}"

    print(
        f"   ✅ PostOutreachComposer & ReferralNoteGenerator grounded + serving-notice hooks verified "
        f"(ref_note={len(ref_note_srv)}/300, ref_inmail={len(ref_inmail_srv)}/1000, long_inmail={len(long_inmail)}/1000)."
    )


async def test_fastapi_sniper_availability_and_sla_endpoints() -> None:
    print("🧪 [4/4] Testing FastAPI /api/config/sniper, /api/config/availability & /api/referral/sla-status...")
    orig_override = ui_app_module.AVAILABILITY_OVERRIDE_PATH
    with tempfile.TemporaryDirectory() as tmp:
        ui_app_module.AVAILABILITY_OVERRIDE_PATH = os.path.join(tmp, "availability_override.json")
        try:
            transport = httpx.ASGITransport(app=ui_app_module.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 1. GET /api/config/sniper
                r_cfg = await client.get("/api/config/sniper")
                assert r_cfg.status_code == 200
                cfg_data = r_cfg.json()
                assert cfg_data["targeting"]["mode"] == "tier1_balanced"
                assert cfg_data["routing"]["referral_sla_hours"] == 48
                assert cfg_data["routing"]["fortress_sla_hours"] == 72

                # 2. POST /api/config/availability -> serving_notice + LWD + holding_offer
                r_set = await client.post(
                    "/api/config/availability",
                    json={
                        "status": "serving_notice",
                        "last_working_day": "2027-02-28",
                        "base_notice_days": 60,
                        "holding_offer": True,
                    },
                )
                assert r_set.status_code == 200, f"Unexpected status {r_set.status_code}: {r_set.text}"
                set_data = r_set.json()
                assert set_data["override_active"] is True
                assert set_data["availability"]["is_serving_notice"] is True
                assert set_data["availability"]["holding_offer"] is True
                assert set_data["availability"]["last_working_day_iso"] == "2027-02-28"

                # 3. Reset removes temp override cleanly
                r_rst = await client.post("/api/config/availability", json={"reset": True})
                assert r_rst.status_code == 200
                assert r_rst.json()["override_active"] is False

                # 4. GET /api/referral/sla-status
                r_sla = await client.get("/api/referral/sla-status")
                assert r_sla.status_code == 200
                sla_data = r_sla.json()
                assert "queued_high_roi" in sla_data and "active_outreach_orgs" in sla_data
        finally:
            ui_app_module.AVAILABILITY_OVERRIDE_PATH = orig_override

    print("   ✅ FastAPI Sniper, Availability Override (isolated) & Referral SLA endpoints verified.")


def main() -> None:
    print("=" * 74)
    print("  GATE 123: REFERRAL AUTO-SLA, GROUNDED OUTREACH & UI CONTROL PLANE")
    print("=" * 74)
    test_unified_high_roi_and_nested_routing_tier()
    test_sqlite_sla_timer_and_auto_graduation()
    test_grounded_outreach_and_serving_notice_injection()
    asyncio.run(test_fastapi_sniper_availability_and_sla_endpoints())
    print("\n🎉 ALL GATE 123 CHECKS PASSED (100%)!")


if __name__ == "__main__":
    main()
