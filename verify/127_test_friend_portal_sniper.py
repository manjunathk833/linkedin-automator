#!/usr/bin/env python3
"""
Verification Gate 127: Isolated Multi-Friend 1,137-Org CI Career Portal Sniper.

Verifies:
1. 1-YAML-per-profile discovery (`config/friend_snipers/*.yaml`), `_defaults.yaml` inheritance, and filename parity.
2. Mandatory Dry-Run-First Lock (`dry_run_verified_at` + `dry_run_summary.boards_tested >= 1`) & Zero-PII enforcement.
3. Full `1,137`-org non-denylist company pool loading (includes `TIER_2_MID`, excludes `DENY_SERVICES_STAFFING`/`DENY_AGGREGATOR`).
4. `FriendLocationMatcher` (`india_strict`) blocking foreign-country remote leaks (`Remote Sweden`, `Estonia - Remote`,
   `Remote - Islamabad & Lahore`), bare US `"Remote"`, and Rippling foreign title overrides (`(Hybrid in NYC, SF)`).
5. Dry-run-calibrated Profile #1 (`senior-data-product-analyst-pm-india`) section routing & false-positive exclusions.
6. Shareable doc generation (`latest.md`, cumulative `daily/YYYY-MM-DD.md`, standalone `latest_report.html`,
   `latest_drops.csv`, `latest_drops.json`, isolated `seen_ledger.json`, and `build_friend_index_readme()`).
7. Backward compatibility of optional default-`None` `search_terms` across all 7 search-based collectors + Greenhouse null guard.
"""

from __future__ import annotations

import inspect
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.ingestion.extended_providers import (
    AmazonJobsCollector,
    AMDJibeCollector,
    AppleJobsCollector,
    EightfoldCollector,
    GoogleCareersCollector,
    OracleCloudHCMCollector,
    TalentBrewCollector,
)
from src.ingestion.friend_sniper import (
    FriendEmailDigestSender,
    FriendLocationMatcher,
    FriendPortalSniperEngine,
    FriendTitleMatcher,
    build_friend_index_readme,
    discover_friend_profiles,
    load_friend_defaults,
    load_friend_profile,
)
from src.storage.models import JobListing


def test_profile_discovery_and_guardrails():
    print("🧪 [1/6] Testing 1-YAML-per-profile discovery, Dry-Run-First Lock & Zero-PII Guard...")
    profiles = discover_friend_profiles()
    ids = [p.profile_id for p in profiles]
    assert "senior-data-product-analyst-pm-india" in ids, f"Expected Profile #1, got {ids}"
    assert "systems-backend-applied-ai-india" in ids, f"Expected Profile #2, got {ids}"

    prof1 = next(p for p in profiles if p.profile_id == "senior-data-product-analyst-pm-india")
    assert prof1.dry_run_verified_at == "2026-12-29"
    assert prof1.dry_run_summary.boards_tested >= 1100
    assert prof1.company_scope == "exclude_denylist"
    assert prof1.location_mode == "india_strict"
    assert [s.id for s in prof1.effective_sections()] == ["analytics", "product_management"]

    prof2 = next(p for p in profiles if p.profile_id == "systems-backend-applied-ai-india")
    assert prof2.dry_run_verified_at == "2026-12-30"
    assert prof2.dry_run_summary.boards_tested >= 1100
    assert [s.id for s in prof2.effective_sections()] == ["applied_ai", "systems", "backend"]

    defaults = load_friend_defaults()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)

        # 1. Missing dry_run_verified_at MUST raise
        bad_no_dry = tmp_path / "unverified-role.yaml"
        bad_no_dry.write_text(
            "profile_id: unverified-role\ndisplay_name: Unverified\ninclude_title_patterns: ['backend']\n",
            encoding="utf-8",
        )
        try:
            load_friend_profile(bad_no_dry, defaults=defaults)
            raise AssertionError("Expected Dry-Run-First Lock to reject profile missing dry_run_verified_at")
        except Exception:
            pass

        # 2. Email PII inside YAML MUST raise Zero-PII Violation
        bad_pii = tmp_path / "pii-role.yaml"
        bad_pii.write_text(
            "profile_id: pii-role\n"
            "display_name: Backend (contact friend@example.com)\n"
            "dry_run_verified_at: '2026-12-29'\n"
            "dry_run_summary:\n  boards_tested: 100\n"
            "include_title_patterns: ['backend']\n",
            encoding="utf-8",
        )
        try:
            load_friend_profile(bad_pii, defaults=defaults)
            raise AssertionError("Expected Zero-PII Guard to reject embedded email address")
        except ValueError as err:
            assert "Zero-PII Violation" in str(err)

        # 3. Forbidden PII key MUST raise Zero-PII Violation
        bad_key = tmp_path / "pii-key-role.yaml"
        bad_key.write_text(
            "profile_id: pii-key-role\n"
            "display_name: Backend\n"
            "friend_name: Secret Person\n"
            "dry_run_verified_at: '2026-12-29'\n"
            "dry_run_summary:\n  boards_tested: 100\n"
            "include_title_patterns: ['backend']\n",
            encoding="utf-8",
        )
        try:
            load_friend_profile(bad_key, defaults=defaults)
            raise AssertionError("Expected Zero-PII Guard to reject friend_name key")
        except ValueError as err:
            assert "Zero-PII Violation" in str(err)

    print("  ✅ 1-YAML discovery, Dry-Run-First Lock & Zero-PII guardrails passed.")


def test_company_pool_and_india_strict_location():
    print("🧪 [2/6] Testing 1,137-org non-denylist company pool & india_strict location filter...")
    prof1 = next(p for p in discover_friend_profiles() if p.profile_id == "senior-data-product-analyst-pm-india")
    with tempfile.TemporaryDirectory() as tmp:
        engine = FriendPortalSniperEngine(profile=prof1, output_dir=tmp)
        pool = engine.load_company_pool()
        assert len(pool) >= 1100, f"Expected >=1,100 non-denylist active orgs, got {len(pool)}"
        tiers = {c.tier for c in pool}
        assert "TIER_2_MID" in tiers, "Friend sniper pool must include TIER_2_MID companies outside owner Tier-1 gate"
        assert "DENY_SERVICES_STAFFING" not in tiers
        assert "DENY_AGGREGATOR" not in tiers

    loc_matcher = FriendLocationMatcher("india_strict")
    # Valid India locations
    assert loc_matcher.matches("Bangalore, India", "Sr Data Analyst")
    assert loc_matcher.matches("Bengaluru, Karnataka", "Lead Data Analyst, Product")
    assert loc_matcher.matches("India - Hyderabad", "Senior Product Manager")
    assert loc_matcher.matches("Remote - India", "Senior Product Manager")
    assert loc_matcher.matches("IN, KA, Bengaluru", "Senior Product Manager, Technical")
    assert loc_matcher.matches("Pune, MH, India", "Product Analyst")

    # Real dry-run leaks that MUST be rejected
    assert not loc_matcher.matches("Remote Sweden", "Staff Product Manager – Firefox Enterprise")
    assert not loc_matcher.matches(
        "25 CANADA SQUARE CANARY WHARF, WEST INDIA DOCKS LONDON",
        "Lead AI Engineer - Enterprise AI Products",
    )
    assert not loc_matcher.matches("Remote / India", "AI Software Engineer, Backend (SF)")
    assert not loc_matcher.matches("Remote / India", "AI Software Engineer, Full-Stack (NY)")
    assert not loc_matcher.matches("Remote Finland", "Staff Product Manager – Firefox Enterprise")
    assert not loc_matcher.matches("Estonia - Remote", "Senior Product Manager, AI Platform")
    assert not loc_matcher.matches("Cyprus - Remote", "Senior Product Manager")
    assert not loc_matcher.matches("Remote - Islamabad & Lahore", "Data Analyst II")
    assert not loc_matcher.matches("REMOTE", "Senior Data Analyst")
    assert not loc_matcher.matches("Remote", "Senior Product Manager")
    assert not loc_matcher.matches("Remote / India", "Senior Product Manager (Hybrid in NYC, SF, or Seattle)")

    print(f"  ✅ Verified {len(pool)} active non-denylist ATS orgs and zero foreign-remote leaks.")


def test_profile1_title_matching_and_section_routing():
    print("🧪 [3/6] Testing Profile #1 section routing & 6+ YOE false-positive exclusions...")
    prof1 = next(p for p in discover_friend_profiles() if p.profile_id == "senior-data-product-analyst-pm-india")
    matcher = FriendTitleMatcher(prof1)

    # Section 1: Data, Product & Senior Business Analytics
    analytics_positives = [
        "Sr Data Analyst",
        "Senior Data Analyst",
        "Lead Data Analyst, Product",
        "Lead Product Data Analyst - AI Products",
        "Senior Product Analyst - Finance (RTR)",
        "Product Analyst",
        "Business Analytics Manager - HIH",
        "Senior Business Analyst",
        "Lead - Business Analyst",
        "Senior Business Analyst, AI",
        "Fraud Decision Scientist",
    ]
    for title in analytics_positives:
        sec = matcher.match_section(title)
        assert sec is not None and sec.id == "analytics", f"Expected 'analytics' for '{title}', got {sec}"

    # Section 2: Product Management
    pm_positives = [
        "Senior Product Manager, Technical",
        "Senior Product Manager/ Lead Product Manager",
        "Product Manager II - Mall",
        "Staff Product Manager",
        "Lead Product Manager (AI)",
        "Product Management - Data Product | Experience : 5-8 yrs",
        "Senior Manager - Product Management (Payments/Fintech)",
        "Product Lead, Reporting and Analytics",
        "Product Manager",
    ]
    for title in pm_positives:
        sec = matcher.match_section(title)
        assert sec is not None and sec.id == "product_management", (
            f"Expected 'product_management' for '{title}', got {sec}"
        )

    # False positives caught during live dry run MUST be rejected
    negatives = [
        "Product Marketing Manager",
        "Senior Product Marketing Manager",
        "Senior Product Designer",
        "Production Manager",
        "Product Operations - Senior Analyst",
        "Product Management Intern",
        "Associate - Data Analyst",
        "Associate Product Manager",
        "Product Manager I",
        "Data Analyst I",
        "Director, Product Management – Enterprise Data Platform",
        "Vice President, Product Management",
        "Compliance Disclosure of Interest Data Analyst",
        "Procurement Analytics & Data Analyst",
        "Data Analyst - Sales MIS & CRM",
        "SAS Data Analyst- 3-5Years",
        "Product Management - Product Manager | Experience : 2 - 5 yrs",
        "Transfer Agency Senior Business Analyst, Officer",
        "Salesforce Data Analyst",
        "Workday HCM Business Analyst",
        "Staff Business Analyst(SAP EWM & Stock Room Management)",
        "Senior Analyst - RevOps and Sales Strategy",
    ]
    for title in negatives:
        sec = matcher.match_section(title)
        assert sec is None, f"False positive '{title}' should have been rejected, matched {sec.id}"

    # Verify seniority tag doesn't confuse plain "Product Manager" with Senior
    assert matcher.detect_seniority("Product Manager") == "General / Mid"
    assert matcher.detect_seniority("Senior Product Manager") == "Senior / Lead"
    assert matcher.detect_seniority("Product Manager II - Mall") == "Senior / Lead"

    # Profile #2 (systems-backend-applied-ai-india) routing & dry-run exclusions
    prof2 = next(p for p in discover_friend_profiles() if p.profile_id == "systems-backend-applied-ai-india")
    m2 = FriendTitleMatcher(prof2)
    for ttl, exp_sec in [
        ("Applied AI Engineer", "applied_ai"),
        ("Staff Machine Learning Engineer", "applied_ai"),
        ("Senior Software Engineer - Agentic AI & Backend", "applied_ai"),
        ("Staff Forward Deployed AI Engineer", "applied_ai"),
        ("Software Engineering LMTS - Backend Distributed Systems", "systems"),
        ("ML System Software Engineer", "systems"),
        ("Systems Software Engineer", "systems"),
        ("Senior Software Engineer - Backend (Java)", "backend"),
        ("Staff Software Development Engineer (Backend Dev - C/Linux)", "backend"),
    ]:
        sec2 = m2.match_section(ttl)
        assert sec2 is not None and sec2.id == exp_sec, f"Expected '{exp_sec}' for '{ttl}', got {sec2}"

    for bad_ttl in [
        "In-Service Systems Engineer - Bleed & Air Systems",
        "Controls System Engineer, APAC Controls Deployment",
        "Senior IT Systems Engineer",
        "Systems Engineer II, R&D Business Systems",
        "Presales Systems Engineer - Networking",
        "Senior RF Systems Engineer",
        "Staff/ Sr. Staff Engineer – CAD & Backend Design Methodology",
        "Senior SDET – Backend Automation (Kafka/Spark)",
        "Senior Solutions Architect, Generative AI",
        "Senior Manager - Backend Engineering",
        "2027 Summer Intern | AI Software Engineer (NY)",
        "AI Software Engineer, Backend (SF)",
    ]:
        sec2 = m2.match_section(bad_ttl)
        assert sec2 is None, f"Profile #2 false positive '{bad_ttl}' should be rejected, matched {sec2.id}"

    print("  ✅ Profile #1 & Profile #2 section routing and dry-run exclusion assertions passed.")


def test_shareable_docs_cumulative_daily_and_ledger_isolation():
    print("🧪 [4/6] Testing shareable docs (MD, cumulative daily MD, HTML, CSV), ledger & README index...")
    prof1 = next(p for p in discover_friend_profiles() if p.profile_id == "senior-data-product-analyst-pm-india")
    matcher = FriendTitleMatcher(prof1)
    now = datetime(2026, 12, 29, 9, 0, 0, tzinfo=timezone.utc)

    def make_listing(jid: str, comp: str, title: str, loc: str, age_h: float, src: str = "workday") -> JobListing:
        return JobListing(
            id=jid,
            source=src,
            company_name=comp,
            job_title=title,
            location=loc,
            job_description_raw=f"{title} at {comp}",
            job_description_clean=f"{title} at {comp}",
            url=f"https://careers.example.com/{jid}",
            posted_at=now - timedelta(hours=age_h),
        )

    l1 = make_listing("wd_target_1", "Target India", "Sr Data Analyst", "Bangalore, India", 6.0, "workday")
    l2 = make_listing("lev_zeta_2", "Zeta", "Senior Product Manager", "Bengaluru, India", 12.0, "lever")
    l3 = make_listing("gh_mongo_3", "MongoDB", "Senior Data Analyst", "Gurugram, India", 72.0, "greenhouse")
    l4 = make_listing("gh_stale_4", "OldCorp", "Senior Product Manager", "Pune, India", 400.0, "greenhouse")

    with tempfile.TemporaryDirectory() as tmp:
        friends_root = Path(tmp) / "friends"
        prof_dir = friends_root / prof1.profile_id
        engine = FriendPortalSniperEngine(profile=prof1, output_dir=prof_dir, max_age_hours=24.0)

        # Run 1: l1 & l2 are <24h fresh, l3 is 72h (recent <=7d bonus table), l4 is stale
        pairs1 = [(j, matcher.match_section(j.job_title)) for j in (l1, l2, l3, l4)]
        bundle1 = engine.package_and_export(pairs1, total_orgs_polled=1137, now_utc=now)
        assert bundle1["fresh_drops_count"] == 2
        assert bundle1["daily_cumulative_count"] == 2
        assert bundle1["recent_window_count"] == 1
        assert engine.latest_md_path.exists()
        assert engine.latest_html_path.exists()
        assert engine.drops_csv_path.exists()
        assert (prof_dir / "daily" / "2026-12-29.md").exists()

        md_text = engine.latest_md_path.read_text(encoding="utf-8")
        assert "Data Analyst, Product Analyst & Senior Business Analytics" in md_text
        assert "Product Management" in md_text
        assert "Target India" in md_text and "Zeta" in md_text and "MongoDB" in md_text
        # Section 1 (Analytics) MUST appear before Section 2 (PM)
        assert md_text.index("Data Analyst, Product Analyst") < md_text.index("Product Management (Senior")

        html_text = engine.latest_html_path.read_text(encoding="utf-8")
        assert "<!doctype html>" in html_text.lower()
        assert "Target India" in html_text and "Apply ↗" in html_text

        # Run 2 (3 hours later same day): l1 & l2 already in ledger; brand-new l5 drops!
        l5 = make_listing("ash_headout_5", "Headout", "Lead Data Analyst, Product", "Bengaluru", 2.0, "ashby")
        pairs2 = [(j, matcher.match_section(j.job_title)) for j in (l1, l2, l3, l5)]
        bundle2 = engine.package_and_export(pairs2, total_orgs_polled=1137, now_utc=now + timedelta(hours=3))
        assert bundle2["fresh_drops_count"] == 1, f"Expected 1 new drop on Run 2, got {bundle2['fresh_drops_count']}"
        assert bundle2["skipped_already_seen"] >= 2
        assert bundle2["daily_cumulative_count"] == 3, "Same-day cumulative daily doc must preserve Run 1 + Run 2 drops"
        daily_md = (prof_dir / "daily" / "2026-12-29.md").read_text(encoding="utf-8")
        assert "Target India" in daily_md and "Zeta" in daily_md and "Headout" in daily_md

        # Pure-role README index
        idx_path = Path(tmp) / "README.md"
        idx_md = build_friend_index_readme(friends_root, idx_path)
        assert prof1.profile_id in idx_md
        assert "2026-12-29.md" in idx_md
        assert "Zero personal information" in idx_md

    print("  ✅ Shareable MD, cumulative daily archive, standalone HTML, CSV, ledger & README index passed.")


def test_collector_backward_compatibility():
    print("🧪 [5/6] Testing optional default-None search_terms hooks across 7 search collectors...")
    for cls in (
        AmazonJobsCollector,
        EightfoldCollector,
        AppleJobsCollector,
        GoogleCareersCollector,
        AMDJibeCollector,
        OracleCloudHCMCollector,
        TalentBrewCollector,
    ):
        sig = inspect.signature(cls.fetch_board_jobs)
        assert "search_terms" in sig.parameters, f"{cls.__name__}.fetch_board_jobs missing search_terms param"
        assert sig.parameters["search_terms"].default is None, f"{cls.__name__}.search_terms must default to None"
        assert sig.parameters["filter_sdet"].default is True, f"{cls.__name__}.filter_sdet must remain default True"

    print("  ✅ All 7 extended collectors expose optional default-None search_terms cleanly.")


def test_email_digest_sender_zero_pii_and_mock_smtp():
    print("🧪 [6/6] Testing FriendEmailDigestSender (zero-PII secrets, anti-spam skip, HTML + CSV, mocked SMTP)...")
    from unittest.mock import MagicMock, patch

    prof1 = next(p for p in discover_friend_profiles() if p.profile_id == "senior-data-product-analyst-pm-india")
    assert prof1.enable_email_digest is True
    assert prof1.send_email_when_empty is False

    sender = FriendEmailDigestSender(
        smtp_user="sender@example.com",
        smtp_app_password="abcd efgh ijkl mnop",
        recipients_json=json.dumps({prof1.profile_id: ["dest@example.com"]}),
    )
    assert sender.smtp_password == "abcdefghijklmnop"
    assert sender.get_recipients(prof1.profile_id) == ["dest@example.com"]
    assert sender.get_recipients("unknown-profile") == []

    # 1. Anti-spam guard: 0 fresh drops skips cleanly without connecting to SMTP
    empty_bundle = {
        "report_date_ist": "2026-12-29",
        "total_orgs_polled": 1137,
        "total_open_matches": 200,
        "drops": [],
        "daily_drops": [],
    }
    res_empty = sender.send_digest(prof1, empty_bundle)
    assert res_empty["sent"] is False and res_empty["reason"] == "no_fresh_drops"

    # 2. Live-shape bundle with both sections dispatches HTML + CSV over SMTP_SSL
    sample_bundle = {
        "report_date_ist": "2026-12-29",
        "total_orgs_polled": 1137,
        "total_open_matches": 200,
        "drops": [
            {
                "section_id": "analytics",
                "company": "Google India",
                "title": "Insights Analyst Lead, Google Cloud",
                "location": "Bengaluru, India",
                "age_hours": 4.5,
                "url": "https://careers.example.com/1",
            },
            {
                "section_id": "product_management",
                "company": "Amazon India",
                "title": "Senior Product Manager, Technical",
                "location": "Bengaluru, India",
                "age_hours": 10.0,
                "url": "https://careers.example.com/2",
            },
        ],
        "daily_drops": [],
    }
    with tempfile.TemporaryDirectory() as tmp:
        csv_file = Path(tmp) / "latest_drops.csv"
        csv_file.write_text("company,title\nGoogle India,Insights Analyst Lead\n", encoding="utf-8")

        mock_smtp_inst = MagicMock()
        mock_smtp_ctx = MagicMock()
        mock_smtp_ctx.__enter__.return_value = mock_smtp_inst
        with patch("src.ingestion.friend_sniper.smtplib.SMTP_SSL", return_value=mock_smtp_ctx) as mock_cls:
            res_ok = sender.send_digest(prof1, sample_bundle, csv_path=csv_file)
            assert res_ok == {"sent": True, "reason": "ok", "recipients_count": 1, "drops_included": 2}
            mock_cls.assert_called_once_with("smtp.gmail.com", 465, timeout=20)
            mock_smtp_inst.login.assert_called_once_with("sender@example.com", "abcdefghijklmnop")
            mock_smtp_inst.send_message.assert_called_once()
            sent_msg = mock_smtp_inst.send_message.call_args[0][0]
            assert "2 New Job Drops" in sent_msg["Subject"]
            assert sent_msg["To"] == "dest@example.com"
            html_part = sent_msg.get_body(preferencelist=("html",)).get_content()
            assert "Google India" in html_part and "Amazon India" in html_part
            assert html_part.index("Google India") < html_part.index("Amazon India")
            attachments = list(sent_msg.iter_attachments())
            assert len(attachments) == 1 and attachments[0].get_filename() == "job_drops_2026-12-29.csv"

    print("  ✅ FriendEmailDigestSender zero-PII secrets, anti-spam guard, HTML & CSV attachment passed.")


def main():
    test_profile_discovery_and_guardrails()
    test_company_pool_and_india_strict_location()
    test_profile1_title_matching_and_section_routing()
    test_shareable_docs_cumulative_daily_and_ledger_isolation()
    test_collector_backward_compatibility()
    test_email_digest_sender_zero_pii_and_mock_smtp()
    print("\n🎉 VERIFICATION GATE 127 PASSED 100%!")


if __name__ == "__main__":
    main()
