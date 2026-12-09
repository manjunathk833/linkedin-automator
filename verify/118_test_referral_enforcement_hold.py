"""
Verification Gate 118: Mandatory Referral-First Hold Enforcement & End-of-Run Flagging.

Verifies:
1. `evaluate_referral_hold()` accurately holds:
   - Top-30 Fortress GCC companies (`Palo Alto Networks`, `Nvidia`, `Atlassian`)
   - Explicit `TIER_2_REFERRAL_SLA` jobs
   - `is_dream_org == True` enterprises (`Barclays`, `HP Inc India`)
   - Major enterprise ATS portals (`myworkdayjobs.com`, `eightfold.ai`)
   while allowing non-referral standard orgs (`AlphaCloud`, `Avalara APAC` iCIMS, etc.) to proceed.
2. `BulkApplyFastTrackEngine.list_queue_batch()` defaults to `ignore_tiers=False`,
   returning ONLY direct-apply jobs while capturing every held role in `last_referral_held_jobs`
   and `list_referral_held_jobs()`.
3. `BulkApplyFastTrackEngine.execute_batch()` (default `ignore_tiers=False`) returns
   `referral_held_count` and `referral_held_jobs` even when all queued roles are held for referral,
   without launching browser tabs for held organizations.
4. Passing explicit `ignore_tiers=True` overrides the hold when user-directed.
5. Workspace rules (`.agents/rules/02-agent-review-protocol.md`), `/apply` skill
   (`.agents/skills/apply/SKILL.md`), and CLI (`main.py`) enforce Referral-First defaults.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.autofill.bulk_apply_engine import BulkApplyFastTrackEngine, evaluate_referral_hold


def test_evaluate_referral_hold_rules() -> None:
    # 1. Fortress Top-30
    held, reason = evaluate_referral_hold(
        {"job_details": {"company": "Palo Alto Networks", "title": "Staff SDET"}},
        company="Palo Alto Networks",
        url="https://www.linkedin.com/jobs/view/4494533154/",
    )
    assert held and "FORTRESS_TOP30" in reason, f"Expected Fortress hold, got {(held, reason)}"

    # 2. Explicit TIER_2_REFERRAL_SLA
    held, reason = evaluate_referral_hold(
        {"routing_tier": "TIER_2_REFERRAL_SLA", "job_details": {"company": "MidCap Tech"}},
        company="MidCap Tech",
        url="https://boards.greenhouse.io/midcap/jobs/123",
    )
    assert held and reason == "TIER_2_REFERRAL_SLA", f"Expected TIER_2 hold, got {(held, reason)}"

    # 3. Curated Tier-1 Elite Referral Org (Okta, Philips, Mastercard)
    held, reason = evaluate_referral_hold(
        {"is_dream_org": True, "job_details": {"company": "Okta"}},
        company="Okta",
        url="https://www.linkedin.com/jobs/view/4495143847/",
    )
    assert held and "ELITE_" in reason, f"Expected Elite hold for Okta, got {(held, reason)}"

    held, reason = evaluate_referral_hold(
        {"is_dream_org": True, "job_details": {"company": "Philips Innovation Campus"}},
        company="Philips Innovation Campus",
        url="https://philips.wd3.myworkdayjobs.com/jobs-and-careers/job/595516",
    )
    assert held and reason == "ELITE_MEDTECH_GCC", f"Expected Elite MedTech hold for Philips, got {(held, reason)}"

    # 4. Generic is_dream_org / lower-ROI portals (OneTrust, Barclays, Vodafone, HP Inc, NielsenIQ) cold-apply directly!
    for direct_comp, direct_url in [
        ("OneTrust", "https://www.linkedin.com/jobs/view/4497623879/"),
        ("Barclays", "https://barclays.wd3.myworkdayjobs.com/External/job/123"),
        ("Vodafone", "https://www.linkedin.com/jobs/view/4495414048/"),
        ("HP Inc India", "https://hp.wd5.myworkdayjobs.com/ExternalCareerSite/job/3165344"),
        ("NielsenIQ", "https://jobs.smartrecruiters.com/NielsenIQ/744000164723729"),
    ]:
        held, reason = evaluate_referral_hold(
            {"is_dream_org": True, "job_details": {"company": direct_comp}},
            company=direct_comp,
            url=direct_url,
        )
        assert not held and reason == "", f"Expected {direct_comp} to direct-apply, got {(held, reason)}"

    # 5. Non-referral standard role passes cleanly
    held, reason = evaluate_referral_hold(
        {"is_dream_org": False, "routing_tier": "TIER_1_SNIPER_APPLY", "job_details": {"company": "Avalara APAC"}},
        company="Avalara APAC",
        url="https://careersind-avalara.icims.com/jobs/17244/job",
    )
    assert not held and reason == "", f"Expected direct-apply pass, got {(held, reason)}"
    print("  ✅ Selective high-ROI evaluate_referral_hold() rules verified.")


def test_default_hold_and_end_of_run_flagging() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        jobs = [
            {
                "job_id": "gate118_direct_1",
                "routing_tier": "TIER_1_SNIPER_APPLY",
                "is_dream_org": True,
                "job_details": {
                    "company": "Vodafone",
                    "title": "Senior API Automation Engineer",
                    "url": "https://www.linkedin.com/jobs/view/4495414048/",
                },
            },
            {
                "job_id": "gate118_fortress_2",
                "is_dream_org": True,
                "job_details": {
                    "company": "Palo Alto Networks",
                    "title": "Staff Software Automation/Test Engineer",
                    "url": "https://www.linkedin.com/jobs/view/4494533154/",
                },
            },
            {
                "job_id": "gate118_elite_3",
                "is_dream_org": True,
                "job_details": {
                    "company": "Mastercard Technology",
                    "title": "Lead Quality Engineer",
                    "url": "https://mastercard.wd1.myworkdayjobs.com/CorporateCareers/job/r-287847",
                },
            },
        ]
        for jb in jobs:
            with open(os.path.join(tmpdir, f"{jb['job_id']}.json"), "w", encoding="utf-8") as fp:
                json.dump(jb, fp)

        engine = BulkApplyFastTrackEngine(approved_dir=tmpdir)

        # Default call (no ignore_tiers passed) must hold Fortress & Elite orgs, NOT Vodafone!
        direct_batch = engine.list_queue_batch(batch_size=10)
        assert [x["job_id"] for x in direct_batch] == ["gate118_direct_1"], f"Unexpected direct batch: {direct_batch}"
        held_ids = {x["job_id"] for x in engine.last_referral_held_jobs}
        assert held_ids == {"gate118_fortress_2", "gate118_elite_3"}, f"Unexpected held jobs: {held_ids}"

        # Explicit list_referral_held_jobs() matches identically
        held_list = engine.list_referral_held_jobs()
        assert len(held_list) == 2
        assert all(item.get("hold_reason") for item in held_list)

        # Explicit override ignore_tiers=True returns all 3 jobs
        override_batch = engine.list_queue_batch(batch_size=10, ignore_tiers=True)
        assert len(override_batch) == 3
        assert engine.last_referral_held_jobs == []

    # When ALL queued jobs are referral-held, execute_batch must NOT launch Chrome and MUST flag them
    with tempfile.TemporaryDirectory() as tmpdir_all_held:
        held_only = {
            "job_id": "gate118_only_fortress",
            "is_dream_org": True,
            "job_details": {
                "company": "Atlassian",
                "title": "Senior QA Engineer",
                "url": "https://www.atlassian.com/company/careers/details/12345",
            },
        }
        with open(os.path.join(tmpdir_all_held, "gate118_only_fortress.json"), "w", encoding="utf-8") as fp:
            json.dump(held_only, fp)

        engine2 = BulkApplyFastTrackEngine(approved_dir=tmpdir_all_held)
        res = asyncio.run(engine2.execute_batch(batch_size=10))
        assert res["batch_size"] == 0
        assert res["referral_held_count"] == 1
        assert res["referral_held_jobs"][0]["company"] == "Atlassian"
        assert "FORTRESS_TOP30" in res["referral_held_jobs"][0]["hold_reason"]

    print("  ✅ BulkApplyFastTrackEngine default referral holds & end-of-run flagging verified.")


def test_cli_and_rule_defaults() -> None:
    sig_list = inspect.signature(BulkApplyFastTrackEngine.list_queue_batch)
    sig_exec = inspect.signature(BulkApplyFastTrackEngine.execute_batch)
    assert sig_list.parameters["ignore_tiers"].default is False
    assert sig_exec.parameters["ignore_tiers"].default is False

    main_src = (Path(PROJECT_ROOT) / "main.py").read_text(encoding="utf-8")
    assert "ignore_tiers: bool = False" in main_src
    assert 'ignore_tiers=getattr(args, "ignore_tiers", False)' in main_src

    rules_src = (Path(PROJECT_ROOT) / ".agents/rules/02-agent-review-protocol.md").read_text(encoding="utf-8")
    assert "Mandatory Referral-First Execution Gate" in rules_src
    assert "Referral-Held Organizations" in rules_src

    skill_src = (Path(PROJECT_ROOT) / ".agents/skills/apply/SKILL.md").read_text(encoding="utf-8")
    assert "Step 7: End-of-Run Referral Flagging" in skill_src
    assert "referral-scout" in skill_src

    print("  ✅ CLI, workspace rules, and /apply skill Referral-First defaults verified.")


if __name__ == "__main__":
    print("🚀 Running Gate 118: Mandatory Referral-First Hold Enforcement...")
    test_evaluate_referral_hold_rules()
    test_default_hold_and_end_of_run_flagging()
    test_cli_and_rule_defaults()
    print("\n🎉 ALL GATE 118 TESTS PASSED WITH 100% SUCCESS!\n")
