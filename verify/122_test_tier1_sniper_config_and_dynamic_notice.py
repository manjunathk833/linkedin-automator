#!/usr/bin/env python3
"""
Verification Gate 122: Configurable Tier-1 Sniper Architecture, CompanyTierGate & Dynamic Serving-Notice Engine
===============================================================================================================
Validates Sprint A deliverables strictly offline without mutating production config/data files:
1. Typed src/config.py (AppConfig, TargetingConfig, AvailabilityConfig, availability_override.json overlay,
   and rate-limit-safe <=15 daily LinkedIn company slug rotation).
2. CompanyTierGate & Re-Tiered Watchlist (TIER_0_DREAM, TIER_1A_FORTRESS, TIER_1B_PRODUCT_GCC,
   regex false-positive guards like 'Cohere Health'/'Publicis Sapient', High-Signal AI QA exception
   for unlisted startups, and unconditional IT-services/staffing/aggregator hard-denial).
3. Dynamic AvailabilityState countdown (employed_not_serving -> serving_notice LWD countdown -> immediate),
   Naukri <=250-char evidence-gated headline builder, and zero stale notice cache in learned_field_mappings.json.
4. Runtime config guards on OrgResearcher auto-banking and ATSDiscoveryCoordinator direct portals.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from datetime import date

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, PROJECT_ROOT)

from scripts.naukri_pinger import (
    HEADLINE_VARIANT_A,
    HEADLINE_VARIANT_B,
    build_naukri_headlines,
    get_next_headline,
)
from src.config import (
    AppConfig,
    AvailabilityConfig,
    TargetingConfig,
    clear_config_cache,
    compute_effective_availability,
    load_app_config,
)
from src.ingestion.ats_discovery import ATSDiscoveryCoordinator
from src.ingestion.filters import (
    classify_company_tier,
    evaluate_company_tier_gate,
    is_denied_services_or_staffing,
)
from src.ingestion.org_researcher import OrgResearcher


def test_typed_config_and_slug_rotation() -> None:
    print("🧪 [1/4] Testing src/config.py, Local Availability Overlay & <=15 LinkedIn Slug Rotation...")
    cfg = load_app_config()
    assert cfg.targeting.mode == "tier1_balanced", f"Expected tier1_balanced, got {cfg.targeting.mode}"
    assert cfg.targeting.min_daily_staging_floor == 5
    assert cfg.targeting.max_company_pages_per_run <= 15
    assert cfg.targeting.enable_hirist is False
    assert cfg.targeting.enable_instahyre is False
    assert cfg.targeting.enable_linkedin_recommended is False
    assert cfg.targeting.enable_linkedin_similar is False
    assert cfg.targeting.auto_bank_discovered_ats is False
    assert cfg.effective_enable_recommended_feed() is False
    assert cfg.effective_enable_similar_jobs() is False

    # Broad mode restores legacy discovery.* toggles without touching config.yaml
    broad_cfg = AppConfig.model_validate(
        {
            "discovery": {"enable_recommended_feed": True, "enable_similar_jobs": True},
            "targeting": {"mode": "broad", "enable_linkedin_recommended": False, "enable_linkedin_similar": False},
        }
    )
    assert broad_cfg.effective_enable_recommended_feed() is True
    assert broad_cfg.effective_enable_similar_jobs() is True

    # Deterministic daily slug rotation capped safely below LinkedIn's ~44-req HTTP 429 ceiling
    day1 = cfg.get_rotated_company_slugs(today=date(2027, 1, 1))
    day2 = cfg.get_rotated_company_slugs(today=date(2027, 1, 2))
    assert 1 <= len(day1) <= 15, f"Expected <=15 slugs on day 1, got {len(day1)}"
    assert 1 <= len(day2) <= 15, f"Expected <=15 slugs on day 2, got {len(day2)}"
    assert len(set(day1)) == len(day1), "Duplicate slugs in day 1 rotation"
    assert day1 != day2, "Expected daily rotation to advance slice between consecutive days"

    # Gitignored availability_override.json overlay works cleanly without mutating config.yaml
    with tempfile.TemporaryDirectory() as tmp:
        ov_path = os.path.join(tmp, "availability_override.json")
        with open(ov_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "status": "serving_notice",
                    "last_working_day": "2027-02-28",
                    "holding_offer": True,
                },
                f,
            )
        overlaid = load_app_config(override_path=ov_path)
        assert overlaid.availability.status == "serving_notice"
        assert overlaid.availability.last_working_day == "2027-02-28"
        assert overlaid.availability.holding_offer is True

        # Explicit null in override clears last_working_day & clear_config_cache() invalidates immediately
        with open(ov_path, "w", encoding="utf-8") as f:
            json.dump({"status": "immediate", "last_working_day": None, "holding_offer": False}, f)
        clear_config_cache()
        cleared = load_app_config(override_path=ov_path)
        assert cleared.availability.status == "immediate"
        assert cleared.availability.last_working_day is None
        assert cleared.availability.holding_offer is False

    # effective_allowed_tiers() honors explicit narrowing via allowed_tiers
    narrow_cfg = AppConfig.model_validate({"targeting": {"mode": "tier1_balanced", "allowed_tiers": ["TIER_0_DREAM"]}})
    assert narrow_cfg.targeting.effective_allowed_tiers() == {"TIER_0_DREAM"}

    print(f"   ✅ Typed config verified (mode={cfg.targeting.mode}, daily_slugs={len(day1)}, overlay=OK).")


def test_company_tier_gate_and_false_positive_guards() -> None:
    print("🧪 [2/4] Testing CompanyTierGate, Regex False-Positive Guards & Re-Tiered Watchlist...")
    cfg_balanced = TargetingConfig(mode="tier1_balanced")
    cfg_strict = TargetingConfig(mode="tier1_strict")
    cfg_denylist = TargetingConfig(mode="denylist_ranked")

    # Tier classifications
    assert classify_company_tier("Stripe")[0] == "TIER_0_DREAM"
    assert classify_company_tier("Anthropic")[0] == "TIER_0_DREAM"
    assert classify_company_tier("Datadog")[0] == "TIER_0_DREAM"
    assert classify_company_tier("Palo Alto Networks")[0] == "TIER_0_DREAM"
    assert classify_company_tier("Zscaler")[0] == "TIER_1A_FORTRESS"
    assert classify_company_tier("Okta")[0] == "TIER_1A_FORTRESS"
    assert classify_company_tier("GE HealthCare")[0] == "TIER_1A_FORTRESS"
    assert classify_company_tier("MathWorks")[0] == "TIER_1A_FORTRESS"
    assert classify_company_tier("OneTrust")[0] == "TIER_1B_PRODUCT_GCC"
    assert classify_company_tier("Amadeus")[0] == "TIER_1B_PRODUCT_GCC"
    assert classify_company_tier("Swiggy")[0] == "TIER_1B_PRODUCT_GCC"

    # Regex false-positive guards discovered during pre-plan dry run & audit hardening
    assert classify_company_tier("Cohere Health")[0] != "TIER_0_DREAM", "Cohere Health falsely matched Cohere AI!"
    assert classify_company_tier("Publicis Sapient")[0] == "DENY_SERVICES_STAFFING", (
        "Publicis Sapient must be denied as IT consulting, not matched as SAP!"
    )
    assert classify_company_tier("Metadata Inc")[0] != "TIER_0_DREAM", "Metadata falsely matched Meta!"
    assert classify_company_tier("Square Yards")[0] not in ("TIER_0_DREAM", "TIER_1A_FORTRESS"), (
        "Square Yards falsely matched Square/Block!"
    )
    assert classify_company_tier("Target Recruiting")[0] not in (
        "TIER_0_DREAM",
        "TIER_1A_FORTRESS",
        "TIER_1B_PRODUCT_GCC",
    ), "Target Recruiting falsely matched Target Corp!"
    assert classify_company_tier("Juniper Square")[0] == "TIER_2_MID", (
        "Juniper Square falsely matched Juniper Networks / Square!"
    )
    assert classify_company_tier("Mettler-Toledo Turing")[0] != "DENY_SERVICES_STAFFING", (
        "Mettler-Toledo Turing falsely hit Turing staffing denylist!"
    )

    # Legal / LinkedIn display-name completeness & IT services denylist hardening
    assert classify_company_tier("JPMorganChase")[0] == "TIER_1A_FORTRESS"
    assert classify_company_tier("J.P. Morgan Services India")[0] == "TIER_1A_FORTRESS"
    assert classify_company_tier("JPMC")[0] == "TIER_1A_FORTRESS"
    assert classify_company_tier("Analog Devices India")[0] == "TIER_1A_FORTRESS"
    assert classify_company_tier("Hewlett-Packard Enterprise")[0] == "TIER_1A_FORTRESS"
    assert classify_company_tier("The D. E. Shaw Group")[0] == "TIER_0_DREAM"
    assert classify_company_tier("Société Générale Global Solution Centre")[0] == "TIER_1B_PRODUCT_GCC"
    assert classify_company_tier("Citibank")[0] == "TIER_1B_PRODUCT_GCC"
    assert classify_company_tier("BNY")[0] == "TIER_1B_PRODUCT_GCC"
    assert classify_company_tier("JioStar")[0] == "TIER_1B_PRODUCT_GCC"
    assert classify_company_tier("Anysphere")[0] == "TIER_1B_PRODUCT_GCC"
    assert classify_company_tier("Sarvam AI")[0] == "TIER_1B_PRODUCT_GCC"
    assert classify_company_tier("BlackRock Aladdin Engineering")[0] == "TIER_1A_FORTRESS"
    assert classify_company_tier("L&T Technology Services")[0] == "DENY_SERVICES_STAFFING"
    assert classify_company_tier("LTTS")[0] == "DENY_SERVICES_STAFFING"
    assert classify_company_tier("Ernst and Young")[0] == "DENY_SERVICES_STAFFING"

    # Balanced vs Strict mode recall
    assert evaluate_company_tier_gate("OneTrust", "Senior QE", targeting_cfg=cfg_balanced)["allowed"] is True
    assert evaluate_company_tier_gate("Amadeus", "Senior SDET", targeting_cfg=cfg_balanced)["allowed"] is True
    assert evaluate_company_tier_gate("OneTrust", "Senior QE", targeting_cfg=cfg_strict)["allowed"] is False
    assert evaluate_company_tier_gate("Stripe", "Senior SDET", targeting_cfg=cfg_strict)["allowed"] is True

    # High-Signal AI QA exception for unlisted startups
    res_generic_startup = evaluate_company_tier_gate(
        "NovaAgent Labs", "Senior QA Engineer", "Selenium and Java testing", targeting_cfg=cfg_balanced
    )
    assert res_generic_startup["allowed"] is False
    res_ai_startup = evaluate_company_tier_gate(
        "NovaAgent Labs", "LLM Evaluation & Agentic AI QA Engineer", "RAG eval harness", targeting_cfg=cfg_balanced
    )
    assert (
        res_ai_startup["allowed"] is True
        and res_ai_startup["is_ai_exception"] is True
        and res_ai_startup["reason"] == "high_signal_ai_qa_exception"
    )

    # IT services / staffing / spam aggregators ALWAYS blocked even with AI QA title and even in denylist_ranked mode
    for bad_org in ("Deloitte", "UST", "Infosys", "TCS", "Jobgether", "Turing", "BairesDev", "Accenture"):
        assert is_denied_services_or_staffing(bad_org) is True
        g_bal = evaluate_company_tier_gate(
            bad_org, "LLM Evaluation AI QA Engineer", "Agentic AI evals", targeting_cfg=cfg_balanced
        )
        g_den = evaluate_company_tier_gate(
            bad_org, "LLM Evaluation AI QA Engineer", "Agentic AI evals", targeting_cfg=cfg_denylist
        )
        assert g_bal["allowed"] is False, f"{bad_org} must be blocked in tier1_balanced even with AI title"
        assert g_den["allowed"] is False, f"{bad_org} must be blocked in denylist_ranked"

    # User allowlist & denylist overrides (with word-boundary safety: 'ey' must NOT block 'Morgan Stanley')
    cfg_custom = TargetingConfig(
        mode="tier1_balanced",
        extra_company_allowlist=["Acme Robotics"],
        extra_company_denylist=["OneTrust", "ey"],
    )
    assert evaluate_company_tier_gate("Acme Robotics", "SDET", targeting_cfg=cfg_custom)["allowed"] is True
    assert evaluate_company_tier_gate("OneTrust", "SDET", targeting_cfg=cfg_custom)["allowed"] is False
    assert evaluate_company_tier_gate("EY", "SDET", targeting_cfg=cfg_custom)["allowed"] is False
    assert evaluate_company_tier_gate("Morgan Stanley", "Senior SDET", targeting_cfg=cfg_custom)["allowed"] is True

    # Re-tiered target_companies.json integrity
    companies = OrgResearcher().load_watchlist()
    active_dreams = [c for c in companies if c.active and c.is_dream_org]
    assert 150 <= len(active_dreams) <= 300, f"Expected 150..300 active Dream Orgs, got {len(active_dreams)}"
    seen_keys: set[tuple[str, str]] = set()
    for c in companies:
        key = (c.ats_provider.lower(), c.slug.lower())
        assert key not in seen_keys, f"Duplicate (provider, slug) key in target_companies.json: {key}"
        seen_keys.add(key)

    print(
        f"   ✅ CompanyTierGate + regex guards + re-tiered watchlist ({len(active_dreams)} active Tier-0/1 orgs) verified."
    )


def test_dynamic_availability_and_naukri_headlines() -> None:
    print("🧪 [3/4] Testing Dynamic Availability Countdown, Naukri Headlines & Stale Cache Purge...")
    # 1. employed_not_serving (default pre-resignation)
    st_emp = compute_effective_availability(
        AvailabilityConfig(status="employed_not_serving", base_notice_days=60, holding_offer=False),
        today=date(2026, 12, 24),
    )
    assert st_emp.remaining_days == 60
    assert st_emp.notice_text == "60 Days"
    assert st_emp.notice_days_numeric == "60"
    assert st_emp.is_serving_notice is False
    assert st_emp.is_immediate is False
    assert st_emp.holding_offer is False

    # 2. serving_notice countdowns: 42d, 22d, 10d, 3d, 0d
    st_42 = compute_effective_availability(
        AvailabilityConfig(status="serving_notice", last_working_day="2027-02-25", holding_offer=True),
        today=date(2027, 1, 14),
    )
    assert st_42.remaining_days == 42 and st_42.notice_text == "42 Days" and st_42.bucket_label == "45 Days"
    assert st_42.is_serving_notice is True and st_42.holding_offer is True
    assert st_42.dropdown_preferences[0] == "45 Days"
    assert st_42.format_lwd("ISO") == "2027-02-25"
    assert st_42.format_lwd("US") == "02/25/2027"
    assert st_42.format_lwd("IN") == "25/02/2027"

    st_22 = compute_effective_availability(
        AvailabilityConfig(status="serving_notice", last_working_day="2027-02-25", holding_offer=True),
        today=date(2027, 2, 3),
    )
    assert st_22.remaining_days == 22 and st_22.bucket_label == "30 Days"
    assert st_22.dropdown_preferences[0] == "30 Days"

    st_10 = compute_effective_availability(
        AvailabilityConfig(status="serving_notice", last_working_day="2027-02-25", holding_offer=True),
        today=date(2027, 2, 15),
    )
    assert st_10.remaining_days == 10 and st_10.bucket_label == "15 Days or less"

    st_0 = compute_effective_availability(
        AvailabilityConfig(status="serving_notice", last_working_day="2027-02-25", holding_offer=True),
        today=date(2027, 2, 25),
    )
    assert st_0.remaining_days == 0 and st_0.is_immediate is True and st_0.notice_text == "Immediate"

    st_imm = compute_effective_availability(
        AvailabilityConfig(status="immediate", holding_offer=True),
        today=date(2027, 3, 1),
    )
    assert st_imm.remaining_days == 0 and st_imm.is_immediate is True and st_imm.notice_text == "Immediate"

    # 3. Naukri headlines in employed_not_serving vs serving_notice vs immediate
    a_emp, b_emp = build_naukri_headlines(avail=st_emp)
    assert a_emp == HEADLINE_VARIANT_A and b_emp == HEADLINE_VARIANT_B
    assert get_next_headline("", avail=st_emp) == HEADLINE_VARIANT_B

    a_srv, b_srv = build_naukri_headlines(avail=st_42)
    for label, hl in (("serving_A", a_srv), ("serving_B", b_srv)):
        assert len(hl) <= 250, f"{label} exceeds 250 chars ({len(hl)}): {hl}"
        assert "Serving Notice (LWD: 25 Feb, 42d left)" in hl, f"Missing LWD tag in {label}: {hl}"
        assert "Holding Offer" in hl, f"Missing Holding Offer in {label}: {hl}"
        for kw in ("Java", "Python", "Selenium", "Playwright", "REST Assured", "Docker", "CI/CD"):
            assert kw in hl, f"Missing core keyword '{kw}' in {label}: {hl}"
        for forbidden in ("DeepEval", "RAGAS", "TypeScript", "Cypress", "WireMock", "Pact"):
            assert forbidden.lower() not in hl.lower(), f"Roadmap/disallowed tool '{forbidden}' leaked into {label}"
    assert "Agentic AI" in b_srv
    assert get_next_headline(b_srv, avail=st_42) == a_srv
    assert get_next_headline(a_srv, avail=st_42) == b_srv

    a_imm, b_imm = build_naukri_headlines(avail=st_imm)
    assert len(a_imm) <= 250 and len(b_imm) <= 250
    assert "Immediate Joiner | Holding Offer" in a_imm and "Immediate Joiner | Holding Offer" in b_imm

    # 4. Stale notice/offer cache purged from data/logs/learned_field_mappings.json
    learned_path = os.path.join(PROJECT_ROOT, "data", "logs", "learned_field_mappings.json")
    if os.path.exists(learned_path):
        with open(learned_path, encoding="utf-8") as f:
            learned = json.load(f).get("mappings", {})
        for bad_key in (
            "notice period days",
            "date available",
            "do you hold any other offers",
            "any offer in hand",
            "what is notice period 30, 60, 90 day, serving notice period or immediate joiner",
        ):
            assert bad_key not in learned, f"Stale availability cache key still present: '{bad_key}'"

    print(
        f"   ✅ Dynamic countdown + Naukri serving headlines verified "
        f"(A={len(a_srv)} chars, B={len(b_srv)} chars; 0 stale cache keys)."
    )


def test_runtime_config_guards() -> None:
    print("🧪 [4/4] Testing OrgResearcher Auto-Bank Guard & Disabled Portal Telemetry...")
    researcher = OrgResearcher()
    # auto_bank_discovered_ats is False in config.yaml -> respect_config=True skips banking cleanly
    blocked = researcher.extract_and_bank_ats_url(
        "https://job-boards.greenhouse.io/randommidtierco/jobs/99999",
        company_name="RandomMidTierCo",
        save=True,
        respect_config=True,
    )
    assert blocked is None, "Expected auto_bank_discovered_ats=False to skip auto-banking when respect_config=True"

    # respect_config=False (default) still parses without saving
    parsed = researcher.extract_and_bank_ats_url(
        "https://job-boards.greenhouse.io/randommidtierco/jobs/99999",
        company_name="RandomMidTierCo",
        save=False,
    )
    assert parsed is not None and parsed.slug == "randommidtierco"

    # Direct portals respect enable_hirist=False / enable_instahyre=False and report DISABLED cleanly
    coord = ATSDiscoveryCoordinator(use_ai=False)
    portal_res = asyncio.run(coord.ingest_direct_portals(filter_sdet=True))
    assert portal_res == []
    assert coord.last_portal_telemetry.get("hirist_status") == "DISABLED"
    assert coord.last_portal_telemetry.get("instahyre_status") == "DISABLED"
    print("   ✅ OrgResearcher auto-bank guard and disabled Hirist/Instahyre portal telemetry verified.")


def main() -> None:
    print("=" * 72)
    print("  GATE 122: TIER-1 SNIPER CONFIG, COMPANY TIER GATE & DYNAMIC NOTICE")
    print("=" * 72)
    test_typed_config_and_slug_rotation()
    test_company_tier_gate_and_false_positive_guards()
    test_dynamic_availability_and_naukri_headlines()
    test_runtime_config_guards()
    print("\n🎉 ALL GATE 122 CHECKS PASSED (100%)!")


if __name__ == "__main__":
    main()
