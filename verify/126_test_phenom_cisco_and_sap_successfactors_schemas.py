#!/usr/bin/env python3
"""
Verification Gate 126: Cisco Phenom & SAP SuccessFactors Vendor Schemas + Exact-First Picklist Matcher
======================================================================================================
Validates:
1. `classify_ats_pattern()` deterministically classifies Cisco Phenom (`careers.cisco.com`) and
   SAP SuccessFactors (`career*.sapsf.com`, `/portalcareer`, `career_ns=job_application`) URLs.
2. `VENDOR_SCHEMAS` banks complete selectors & rules for both `PHENOM_CISCO` and `SAP_SUCCESSFACTORS`.
3. `match_sapsf_picklist_option()` enforces exact-equality & word-boundary matching so `"No"`
   NEVER substring-matches `"Biotechnology and Pharmaceutical"` (the live Penguin Solutions catch).
4. Live offline Playwright DOM test verifies `_select_sapsf_overlay_option()` selects `"No"`
   (and never `"Biotechnology"`) from a real `#sfOverlayMgr` menu.
"""

from __future__ import annotations

import asyncio
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from playwright.async_api import async_playwright

from src.autofill.ats_filler import ATSAssistedFiller
from src.autofill.vendor_schemas import (
    ATSVendorPattern,
    classify_ats_pattern,
    get_vendor_schema,
    match_sapsf_picklist_option,
)


def test_vendor_classification_and_schemas():
    print("🔍 Step 1: Testing Cisco Phenom & SAP SuccessFactors URL Classification and Banked Schemas...")

    cisco_url = "https://careers.cisco.com/global/en/apply?jobSeqNo=CISCISGLOBAL2034067EXTERNALENGLOBAL&utm_source=linkedin&utm_medium=phenom-feeds&step=1"
    assert classify_ats_pattern(cisco_url) == ATSVendorPattern.PHENOM_CISCO
    cisco_schema = get_vendor_schema(ATSVendorPattern.PHENOM_CISCO)
    assert cisco_schema["selectors"]["region"] == ["select[id='cntryFields.region']"]
    assert cisco_schema["selectors"]["confirmation_url_token"] == "/applythankyou?status=success"
    assert cisco_schema["step_rules"]["phone_strip_country_prefix"] is True

    sf_urls = [
        "https://career41.sapsf.com/portalcareer?_s.crb=abc123",
        "https://career41.sapsf.com/career?company=smartmodul&career_ns=job_application&career_job_req_id=2190",
        "https://performancemanager8.successfactors.com/career?career_ns=job_application",
    ]
    for u in sf_urls:
        assert classify_ats_pattern(u) == ATSVendorPattern.SAP_SUCCESSFACTORS, f"Failed to classify SAP SF URL: {u}"

    sf_schema = get_vendor_schema(ATSVendorPattern.SAP_SUCCESSFACTORS)
    assert "span[id$=':_attachIcon']" in sf_schema["selectors"]["resume_trigger"]
    assert "#sfOverlayMgr a[role='menuitem']:visible" in sf_schema["selectors"]["overlay_options"]
    assert "type of business" in sf_schema["skip_optional_picklist_labels"]
    print("   ✅ Cisco Phenom & SAP SuccessFactors URL patterns and schemas verified!")


def test_sapsf_exact_first_picklist_matcher():
    print("🔍 Step 2: Testing SAP SuccessFactors Exact-First Anti-Collision Picklist Matcher...")

    # Regression for Penguin Solutions catch: 'No' MUST NEVER match 'Biotechnology and Pharmaceutical'!
    business_types = [
        "No Selection",
        "Aerospace and Defense",
        "Biotechnology and Pharmaceutical",
        "Information Technology",
        "Software and Internet",
    ]
    assert match_sapsf_picklist_option(business_types, ["No"]) is None, (
        "CRITICAL REGRESSION: 'No' substring-matched 'Biotechnology and Pharmaceutical'!"
    )

    # When both 'Biotechnology and Pharmaceutical' AND 'No' appear, exact match 'No' MUST win!
    mixed_opts = ["No Selection", "Biotechnology and Pharmaceutical", "Yes", "No"]
    assert match_sapsf_picklist_option(mixed_opts, ["No"]) == "No"
    assert match_sapsf_picklist_option(mixed_opts, ["Yes"]) == "Yes"

    # Multi-word & word-boundary matching for Education & Job-Specific picklists
    assert (
        match_sapsf_picklist_option(
            ["No Selection", "Computer Engineering", "Computer Science", "Economics"],
            ["Computer Science", "Information"],
        )
        == "Computer Science"
    )
    assert (
        match_sapsf_picklist_option(
            ["No Selection", "Associate's Degree", "Bachelor's Degree", "Master's Degree"],
            ["Bachelor", "B.E"],
        )
        == "Bachelor's Degree"
    )
    assert (
        match_sapsf_picklist_option(
            ["No Selection", "Diversity Outreach", "Job Board - LinkedIn", "Referral"],
            ["LinkedIn", "Job Board"],
        )
        == "Job Board - LinkedIn"
    )
    print("   ✅ Exact-first & word-boundary SAP SF picklist matcher verified (zero 'No'->'Biotechnology' leaks)!")


def test_sapsf_overlay_playwright_dom():
    print("🔍 Step 3: Testing Live Offline Playwright DOM Selection on SAP SF #sfOverlayMgr...")

    async def _run():
        filler = ATSAssistedFiller.__new__(ATSAssistedFiller)
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content(
                """
                <html><body>
                  <input id="282:_input" aria-controls="283:_listSelect" type="text" value="Biotechnology and Pharmaceutical" />
                  <input id="305:_input" aria-controls="306:_listSelect" type="text" value="" />
                  <button id="305:_selectButton" onclick="document.getElementById('306:_listSelect').style.display='block'">Open</button>
                  <div id="sfOverlayMgr">
                    <!-- Previous field's stale menu stays mounted in DOM -->
                    <div id="283:_listSelect" style="display:block;">
                      <a role="menuitem" onclick="document.getElementById('282:_input').value='No Selection';">No Selection</a>
                      <a role="menuitem" onclick="document.getElementById('282:_input').value='Biotechnology and Pharmaceutical';">Biotechnology and Pharmaceutical</a>
                    </div>
                    <!-- Target field's own aria-controls menu -->
                    <div id="306:_listSelect" style="display:none;">
                      <a role="menuitem" onclick="document.getElementById('305:_input').value='No Selection';">No Selection</a>
                      <a role="menuitem" onclick="document.getElementById('305:_input').value='Yes';">Yes</a>
                      <a role="menuitem" onclick="document.getElementById('305:_input').value='No';">No</a>
                    </div>
                  </div>
                </body></html>
                """
            )
            picked = await filler._select_sapsf_overlay_option(page, "305:_input", ["No"])
            val = await page.locator("[id='305:_input']").input_value()
            cleared = await filler._select_sapsf_overlay_option(page, "282:_input", [], clear_only=True)
            val_282 = await page.locator("[id='282:_input']").input_value()
            await browser.close()
            assert picked == "No" and val == "No", f"Expected 'No', got picked={picked!r}, val={val!r}"
            assert cleared == "" and val_282 == "No Selection", f"Expected cleared 282, got {val_282!r}"

    asyncio.run(_run())
    print("   ✅ Live Playwright #sfOverlayMgr DOM test passed!")


if __name__ == "__main__":
    print("=" * 74)
    print("  GATE 126: CISCO PHENOM & SAP SUCCESSFACTORS SCHEMAS + PICKLIST GUARD")
    print("=" * 74)
    test_vendor_classification_and_schemas()
    test_sapsf_exact_first_picklist_matcher()
    test_sapsf_overlay_playwright_dom()
    print("=" * 74)
    print("🎉 ALL GATE 126 ASSERTIONS PASSED!")
    print("=" * 74)
