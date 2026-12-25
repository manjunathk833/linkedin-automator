"""
Verification Gate 119 — Dynamic 7 YOE Source Truth, Decimal-Strip ('6.8' -> '68') Guardrail
& Upgraded Referral Contact Selection Scoring.

Validates:
1. `data/profile/candidate_master_data.json` computes and stores clean integer `total_years == 7`
   from earliest `experience_history.start_date` (`2019-12-01` -> Dec 2026).
2. `AutofillGroundTruthGuard.validate_field_value()` hard-blocks implausible YOE values
   such as `68`, `69`, `70`, or `60` (notice-period leak) on experience inputs while permitting `7`.
3. `AutofillGroundTruthGuard.format_yoe_value()` normalizes `"6.8"` / `6.8` / `7.0` / `68`
   into clean integer `"7"` so integer-masked web inputs can never strip decimals into `68`.
4. `FormFieldMapper.resolve_field_value()` returns integer `"7"` for total/relevant experience
   questions (never `"6.8"` or `"68"`).
5. `score_referral_candidate()` rejects influencers (`>3,000` followers or `"career coach"` / `"top voice"`),
   rejects `"Ex-<Company>"` former employees, penalizes `<50`-follower ghost profiles, and boosts
   warm SJCE/Ex-Dunzo/Bengaluru SDET peers and Engineering Managers with explicit `fallback_sla_hours`.
"""

from __future__ import annotations

import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.autofill.form_mapper import FormFieldMapper
from src.autofill.ground_truth_guard import AutofillGroundTruthGuard
from src.autofill.vendor_schemas import load_candidate_master_data
from src.tailor.referral_generator import CANDIDATE_EXPERIENCE, CANDIDATE_LINKEDIN, score_referral_candidate


def test_dynamic_total_yoe_and_master_data():
    master = load_candidate_master_data()
    total_int = master.get_total_experience_years_int()
    assert total_int >= 7 and total_int <= 10, f"Expected clean integer YOE >= 7, got {total_int}"
    assert master.skills_years_of_experience.get("total_years") == total_int, (
        f"Expected candidate_master_data.json total_years == {total_int}, got "
        f"{master.skills_years_of_experience.get('total_years')}"
    )
    assert CANDIDATE_EXPERIENCE == f"{total_int} YOE", f"Stale CANDIDATE_EXPERIENCE: {CANDIDATE_EXPERIENCE}"
    assert CANDIDATE_LINKEDIN == "https://www.linkedin.com/in/manjunath-h-k/", (
        f"Outdated LinkedIn URL in referral_generator: {CANDIDATE_LINKEDIN}"
    )
    print(f"  ✅ Dynamic total YOE verified: {total_int} years (source + referral constants aligned)")


def test_experience_sanity_guardrail_blocks_68():
    guard = AutofillGroundTruthGuard()

    # Catastrophic decimal-stripped values MUST be rejected
    for bad_val in ("68", "68 years", "69", "70", "60", "1997"):
        ok, reason = guard.validate_field_value("Total Years of Experience *", bad_val, control_type="number")
        assert not ok, f"Expected GroundTruthGuard to reject implausible YOE '{bad_val}', but it passed!"
        assert "15" in reason or "experience" in reason.lower(), f"Unexpected reason: {reason}"

    # Authentic integer YOE values MUST pass
    for good_val in ("7", "6", "5", "4", "2", "0"):
        ok, reason = guard.validate_field_value("Total Years of Experience *", good_val, control_type="number")
        assert ok, f"Expected authentic YOE '{good_val}' to pass, blocked with: {reason}"

    # Notice period & salary fields MUST NOT be falsely blocked by YOE cap
    ok_notice, r_notice = guard.validate_field_value("Notice Period (in days)", "60", control_type="number")
    assert ok_notice, f"Notice period 60 days falsely rejected: {r_notice}"
    ok_ctc, r_ctc = guard.validate_field_value("Expected Annual CTC (INR)", "2700000", control_type="number")
    assert ok_ctc, f"Expected CTC falsely rejected: {r_ctc}"
    ok_grad, r_grad = guard.validate_field_value("Year of Graduation", "2019", control_type="number")
    assert ok_grad, f"Graduation year falsely rejected: {r_grad}"

    # format_yoe_value normalizes decimals and recovers accidental 68 -> 7
    assert guard.format_yoe_value("6.8") == "7"
    assert guard.format_yoe_value(6.8) == "7"
    assert guard.format_yoe_value("7.0") == "7"
    assert guard.format_yoe_value("68") == "7"
    assert guard.format_yoe_value("7 years") == "7"
    print("  ✅ ExperienceSanityGuard blocks 68/70/60 leaks & normalizes 6.8/68 -> '7'")


def test_form_mapper_returns_integer_yoe():
    mapper = FormFieldMapper()
    val = mapper.resolve_field_value("Total Years of Experience *", field_type="number")
    assert val == "7", f"Expected FormFieldMapper to return clean integer '7', got {val!r}"
    val2 = mapper.resolve_field_value("Relevant Experience", field_type="text")
    assert val2 == "7", f"Expected Relevant Experience == '7', got {val2!r}"
    val_pw = mapper.resolve_field_value("Playwright years of experience", field_type="number")
    assert val_pw == "2", f"Expected Playwright YOE == '2', got {val_pw!r}"
    # Format-aware Date of Birth mapping (synthetic test DOB)
    mapper.master_data.setdefault("personal", {})["date_of_birth"] = "1995-04-15"
    assert mapper.resolve_field_value("Please select your date of birth (MM/DD/YYYY)") == "04/15/1995"
    assert mapper.resolve_field_value("Date of Birth (DD/MM/YYYY)") == "15/04/1995"
    assert mapper.resolve_field_value("Date of Birth") == "1995-04-15"
    print("  ✅ FormFieldMapper returns integer-safe YOE ('7', Playwright '2') + format-aware DOB")


def test_upgraded_referral_scoring_guidelines():
    # 1. Hard-reject Career Coach / Influencer even with <3,000 followers
    coach = score_referral_candidate(
        {
            "name": "Viral Coach",
            "headline": "Senior Engineer at Cohesity | Career Coach & Resume Writer",
            "followers": 1800,
            "location": "Bengaluru, India",
        },
        "Cohesity",
    )
    assert not coach["eligible"] and coach["tier"] == "REJECTED_INFLUENCER", f"Expected reject: {coach}"

    # 2. Hard-reject Ex-Company former employee
    ex_emp = score_referral_candidate(
        {
            "name": "Former Staff",
            "headline": "Staff SDET | Ex-Palo Alto Networks",
            "followers": 900,
            "location": "Bengaluru, India",
        },
        "Palo Alto Networks",
    )
    assert not ex_emp["eligible"] and ex_emp["tier"] == "REJECTED_NOT_CURRENT_EMPLOYEE", f"Expected reject: {ex_emp}"

    # 3. Warm Bengaluru SJCE/Ex-Dunzo SDET peer scores Tier A with 48h SLA
    warm_peer = score_referral_candidate(
        {
            "name": "Warm Peer",
            "headline": "Senior SDET at Cohesity | Ex-Dunzo | Bengaluru",
            "followers": 750,
            "location": "Bengaluru, Karnataka, India",
        },
        "Cohesity",
    )
    assert warm_peer["eligible"] and warm_peer["tier"] == "TIER_A_WARM_PEER_OR_ALUMNI", f"Expected Tier A: {warm_peer}"
    assert warm_peer["fallback_sla_hours"] == 48

    # 4. Ghost profile (<50 followers) scores strictly lower than active peer (500 followers)
    ghost = score_referral_candidate(
        {"name": "Ghost", "headline": "SDET at Cohesity", "followers": 12, "location": "Bengaluru"},
        "Cohesity",
    )
    active = score_referral_candidate(
        {"name": "Active", "headline": "SDET at Cohesity", "followers": 500, "location": "Bengaluru"},
        "Cohesity",
    )
    assert active["responder_score"] > ghost["responder_score"], f"Expected active > ghost: {active} vs {ghost}"
    print("  ✅ Upgraded referral scoring enforces anti-influencer, anti-ghost, and Bengaluru/alumni tiers")


if __name__ == "__main__":
    print("Running Verification Gate 119 (7 YOE Guardrails & Referral Selection Scoring)...")
    test_dynamic_total_yoe_and_master_data()
    test_experience_sanity_guardrail_blocks_68()
    test_form_mapper_returns_integer_yoe()
    test_upgraded_referral_scoring_guidelines()
    print("🎉 Verification Gate 119 PASSED!")
