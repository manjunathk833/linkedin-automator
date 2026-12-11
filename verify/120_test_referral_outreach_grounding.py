"""
Verification Gate 120 — Referral Outreach Hallucination & Employer-Boundary Guardrail.

Validates:
1. `validate_referral_outreach_text()` blocks cross-employer misattribution
   (e.g., attributing ValueLabs' `30+ microservices` / `Dynatrace` / `Harness` / `BugBot`
   onto `Dunzo` or `Tata Elxsi`, or attributing Dunzo's `Ekam` / `Merchant Service` onto `ValueLabs`).
2. `validate_referral_outreach_text()` blocks `learning_roadmap` & `disallowed_hallucinations`
   tools (`TypeScript`, `Pact`, `WireMock`, `Cypress`, `Golang`, `Rust`) from ever leaking
   into connection notes, DMs, or InMails.
3. `validate_referral_outreach_text()` blocks confidential internal client identifiers
   (`UnitedAirlines`, `konnectvault`, `coair.com`) and stale `6.8 YOE` figures.
4. `ReferralNoteGenerator` outputs (connection note, InMail pitch, post-acceptance DM)
   all strictly pass `validate_referral_outreach_text()` with zero violations.
"""

from __future__ import annotations

import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.tailor.referral_generator import ReferralNoteGenerator, validate_referral_outreach_text


def test_blocks_cross_employer_misattribution():
    # Exact historical hallucination caught by user: attributing ValueLabs' 30+ microservices/Dynatrace onto Dunzo
    bad_dunzo = "• Daily observability across 30+ microservices (Kibana, Dynatrace, Kafka) + K8s at Dunzo"
    ok, violations = validate_referral_outreach_text(bad_dunzo)
    assert not ok, f"Expected cross-employer Dunzo hallucination to be blocked, got ok={ok}"
    assert any("ValueLabs" in v and "Dunzo" in v for v in violations), f"Unexpected violations: {violations}"

    # Attributing Dunzo's Ekam framework onto ValueLabs
    bad_vl = "• Built Merchant Service API tests using Ekam and Google Metrics Explorer at ValueLabs."
    ok2, v2 = validate_referral_outreach_text(bad_vl)
    assert not ok2, "Expected Dunzo -> ValueLabs misattribution to be blocked"
    assert any("Dunzo" in v and "ValueLabs" in v for v in v2), f"Unexpected violations: {v2}"

    # Attributing ValueLabs' Harness/BugBot onto Tata Elxsi
    bad_te = "• Built BugBot v2 and Harness CI pipelines at Tata Elxsi."
    ok3, _v3 = validate_referral_outreach_text(bad_te)
    assert not ok3, "Expected ValueLabs -> Tata Elxsi misattribution to be blocked"

    print("  ✅ Cross-employer misattribution traps strictly blocked.")


def test_blocks_roadmap_disallowed_client_and_stale_yoe():
    # Roadmap tools
    for bad_msg in (
        "Senior SDET with Playwright + TypeScript and Pact contract testing.",
        "Built WireMock stubs and Cypress E2E suites.",
        "Senior SDET (6.8 YOE) exploring QA roles.",
        "Automated UnitedAirlines konnectvault flows at ValueLabs.",
    ):
        ok, violations = validate_referral_outreach_text(bad_msg)
        assert not ok, f"Expected '{bad_msg}' to be rejected!"
        assert len(violations) >= 1

    print("  ✅ Roadmap tools, disallowed tools, client secrets, and stale 6.8 YOE strictly blocked.")


def test_grounded_outreach_passes():
    good_msg = (
        "Hi Ashish, thanks for connecting! Quick snapshot (7 YOE Senior SDET):\n"
        "• ValueLabs: Architected Java/REST Assured/Selenium/Docker/Harness CI framework (1,500+ tests, 90% regression cut).\n"
        "• ValueLabs: Built BugBot v2 (Python 3.12, Kubernetes/Argo, Kong AI Gateway, Claude, 472 offline pytest tests) "
        "and STLC v2.0 (74 probes, 125/125 checks).\n"
        "• ValueLabs: Daily observability across 30+ microservices (Kibana, Dynatrace, Kafka event logs).\n"
        "• Dunzo: Microservice API & PostgreSQL automation (Ekam Java), Docker/Jenkins CI, and Kubernetes (kubectl).\n"
        "• Tata Elxsi: Python/Appium/TestRail automation for a $12M+ OTT app."
    )
    ok, violations = validate_referral_outreach_text(good_msg)
    assert ok, f"Expected strictly grounded message to pass, got violations: {violations}"
    print("  ✅ Strictly employer-grounded outreach text passes guardrail cleanly.")


def test_referral_generator_outputs_pass_guardrail():
    sample_jobs = [
        {
            "job_id": "workday_paloaltonetworks_jr-025210",
            "company_name": "Palo Alto Networks",
            "job_title": "Staff Software Automation/Test Engineer",
            "requisition_id": "JR-025210",
            "url": "https://paloaltonetworks.myworkdayjobs.com/en-US/panwexternalcareers/job/Office---India---Bangalore-Bagmane-Tech-Park/Staff-Software-Automation-Test-Engineer_JR-025210-1",
        },
        {
            "job_id": "greenhouse_gitlab_8970804002",
            "company_name": "GitLab",
            "job_title": "Quality Assurance Engineer",
            "requisition_id": "8970804002",
        },
    ]
    for job in sample_jobs:
        pack = ReferralNoteGenerator.generate_referral_pack(job, recipient_name="Navaneeth")
        for key in ("connection_note", "inmail_pitch", "post_acceptance_dm"):
            ok, violations = validate_referral_outreach_text(pack[key])
            assert ok, f"ReferralNoteGenerator {key} failed guardrail: {violations}\nText: {pack[key]}"
    print("  ✅ ReferralNoteGenerator connection_note, inmail_pitch, and post_acceptance_dm all pass guardrail.")


if __name__ == "__main__":
    print("Running Verification Gate 120 (Referral Outreach Hallucination & Employer-Boundary Guardrail)...")
    test_blocks_cross_employer_misattribution()
    test_blocks_roadmap_disallowed_client_and_stale_yoe()
    test_grounded_outreach_passes()
    test_referral_generator_outputs_pass_guardrail()
    print("🎉 Verification Gate 120 PASSED!")
