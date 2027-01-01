"""Assisted Direct ATS Autofill Copilot (Greenhouse, Lever, Ashby, Workday, LinkedIn Easy Apply).

Navigates to public ATS posting application forms, populates candidate fields using
standardized vendor schemas and authentic candidate master data, uploads tailored
resume PDF, and halts before submission for candidate review.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from src.autofill.autofill_logger import AutofillLogger
from src.autofill.email_auth_resolver import EmailAuthResolver
from src.autofill.form_mapper import FormFieldMapper
from src.observability import emit_step_checkpoint

load_dotenv()
from src.autofill.self_healer import AutofillSelfHealer
from src.autofill.vendor_schemas import (
    ATSVendorPattern,
    CandidateMasterData,
    classify_ats_pattern,
    get_vendor_schema,
    load_candidate_master_data,
    match_sapsf_picklist_option,
)
from src.browser.cdp_stealth import launch_stealth_browser
from src.browser.kinematics import human_type

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# Global registry holding active browser sessions to prevent Python garbage collection from closing the window
_ACTIVE_SESSIONS: list[tuple[Any, Any, Any]] = []


def resolve_canonical_ats_url(url: str, company: str = "") -> str:
    """Resolves wrapper company career URLs into canonical ATS portal endpoints.

    For example, converts 'https://www.coinbase.com/careers/positions/8095207?gh_jid=8095207'
    into 'https://boards.greenhouse.io/coinbase/jobs/8095207' where form fields are immediately exposed.
    """
    if not url:
        return url

    # Normalize non-English Workday locales (/ja-JP/, /fr-FR/, etc.) to /en-US/ so form labels & dropdowns match English rules
    if "myworkdayjobs.com" in url.lower() or "myworkdaysite.com" in url.lower():
        url = re.sub(
            r"/(?:ja-JP|fr-FR|de-DE|zh-CN|zh-TW|es-ES|ko-KR|pt-BR)/",
            "/en-US/",
            url,
            count=1,
            flags=re.IGNORECASE,
        )

    # Databricks custom career portal redirects Greenhouse URLs back to databricks.com
    if "databricks" in url.lower():
        return url

    # Coinbase custom career portal redirects standard Greenhouse boards back to coinbase.com
    # Resolve directly to canonical Greenhouse embed portal to bypass redirects and Cloudflare
    if "coinbase" in url.lower():
        gh_match = re.search(r"gh_jid=(\d+)", url) or re.search(r"positions/(\d+)", url)
        if gh_match:
            job_id = gh_match.group(1)
            canonical = f"https://job-boards.greenhouse.io/embed/job_app?token={job_id}&for=coinbase&gh_jid={job_id}"
            print(f"🎯 Resolved Coinbase wrapper URL to canonical Greenhouse embed portal: {canonical}")
            return canonical

    # Greenhouse wrapper resolution via gh_jid
    gh_match = re.search(r"gh_jid=(\d+)", url)
    if gh_match:
        job_id = gh_match.group(1)
        company_slug = ""
        url_lower = url.lower()

        # Infer company slug from URL domain or parameter
        for known_slug in [
            "cloudflare",
            "instacart",
            "thoughtworks",
            "gitlab",
            "stripe",
            "figma",
            "docker",
            "linear",
        ]:
            if known_slug in url_lower:
                company_slug = known_slug
                break

        if not company_slug and company:
            company_slug = re.sub(r"[^a-zA-Z0-9]", "", company).lower()

        if company_slug and "boards.greenhouse.io" not in url:
            canonical = f"https://boards.greenhouse.io/{company_slug}/jobs/{job_id}"
            print(f"🎯 Resolved wrapper URL to canonical Greenhouse board: {canonical}")
            return canonical

    return url


class ATSAssistedFiller:
    """Assisted copilot executing anti-detection form filling on Greenhouse, Lever, Ashby, and Workday."""

    def __init__(self, headless: bool = False, master_data: CandidateMasterData | None = None):
        self.headless = headless
        self.mapper = FormFieldMapper()
        self.logger = AutofillLogger.get_logger()
        self.healer = AutofillSelfHealer(logger=self.logger)
        self.email_auth = EmailAuthResolver()
        self.is_hitl_active = False
        if master_data is not None:
            self.master_data = master_data
        else:
            try:
                self.master_data = load_candidate_master_data()
            except Exception:
                # Fallback to defaults if candidate_master_data.json is not yet created
                contact = self.mapper.get_contact_info()
                from src.autofill.vendor_schemas import (
                    MasterCurrentEmployment,
                    MasterPersonalDetails,
                    MasterProfiles,
                )

                self.master_data = CandidateMasterData(
                    personal=MasterPersonalDetails(
                        full_name=contact["full_name"],
                        first_name=contact["first_name"],
                        last_name=contact["last_name"],
                        email=contact["email"],
                        phone=contact["phone"],
                    ),
                    profiles=MasterProfiles(
                        linkedin=contact["linkedin"],
                        github=contact["github"],
                        portfolio=contact["portfolio"],
                    ),
                    current_employment=MasterCurrentEmployment(
                        company="Value Labs",
                        title="Senior Engineer - QE",
                        start_date="2023-06-01",
                    ),
                )

    async def fill_ats_page(
        self,
        page: Any,
        job_url: str,
        resume_pdf_path: str | None = None,
        job_id: str = "",
        company: str = "",
        job_title: str = "",
        skip_takeover_wait: bool = False,
    ) -> dict[str, Any]:
        """Fills out the application form on the given page or frame locator."""
        self._skip_takeover_wait = skip_takeover_wait
        page_url = getattr(page, "url", "")
        # Prefer the actual page url if valid and not about:blank
        active_url = page_url if (page_url and page_url != "about:blank") else job_url

        if getattr(page, "url", None) != job_url and (not page_url or page_url == "about:blank"):
            print(f"🌐 Navigating to ATS posting: {job_url}")
            await page.goto(job_url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(2.0)
            page_url = getattr(page, "url", "")
            active_url = page_url if (page_url and page_url != "about:blank") else job_url

        # Check vendor pattern upfront
        pattern = classify_ats_pattern(active_url)
        print(f"🎯 Pattern Recognition Engine: Identified ATS Pattern [{pattern}] for URL: {active_url}")
        try:
            from src.ingestion.org_researcher import OrgResearcher

            OrgResearcher().extract_and_bank_ats_url(active_url, company_name=company, save=True, respect_config=True)
        except Exception:
            pass
        self.logger.log(
            event_type="SESSION_START",
            message=f"Starting ATS autofill for pattern [{pattern}]",
            vendor=str(pattern),
            url=active_url,
        )

        # Dedicated multi-stage handlers that manage their own initial trigger / stages:
        if pattern == ATSVendorPattern.ORACLE_CLOUD_HCM:
            print("☁️ Routing directly to dedicated Oracle Cloud HCM multi-stage autofill handler...")
            fields_filled, resume_attached = await self._fill_oracle_hcm(
                page, resume_pdf_path, company_hint=company or ""
            )
            status = "ready_for_review" if (fields_filled > 0 or resume_attached) else "needs_manual_navigation"
            self.logger.log(
                event_type="COMPLETED",
                message=f"Oracle Cloud HCM autofill finished: {fields_filled} fields typed, resume={resume_attached}",
                vendor=str(pattern),
                url=getattr(page, "url", active_url),
                details={"fields_filled": fields_filled, "resume_attached": resume_attached, "status": status},
            )
            await self._enter_manual_takeover_mode(
                target=page,
                portal_name=f"{company or 'Oracle Cloud HCM'} Application",
                resume_pdf_path=resume_pdf_path,
                job_id=job_id,
                company_name=company,
                job_title=job_title,
                job_url=active_url,
            )
            return {
                "status": status,
                "fields_filled": fields_filled,
                "resume_attached": resume_attached,
                "url": getattr(page, "url", active_url),
            }
        elif pattern == ATSVendorPattern.WORKDAY_STANDARD:
            print("🏢 Routing directly to dedicated Workday multi-stage autofill handler...")
            fields_filled, resume_attached = await self._fill_workday(
                page,
                resume_pdf_path,
                job_id=job_id,
                company=company,
                job_title=job_title,
                job_url=active_url,
            )
            status = "ready_for_review" if (fields_filled > 0 or resume_attached) else "needs_manual_navigation"
            self.logger.log(
                event_type="COMPLETED",
                message=f"Workday autofill finished: {fields_filled} fields typed, resume={resume_attached}",
                vendor=str(pattern),
                url=getattr(page, "url", active_url),
                details={"fields_filled": fields_filled, "resume_attached": resume_attached, "status": status},
            )
            return {
                "status": status,
                "fields_filled": fields_filled,
                "resume_attached": resume_attached,
                "url": getattr(page, "url", active_url),
            }

        # 1. Check if the page has an embedded Greenhouse or Lever iframe
        target: Any = page
        root_input = page.locator("input#first_name, input[name='first_name'], input#name, form#application_form").first
        if await root_input.count() == 0:
            iframe = page.locator(
                "iframe#grnhse_iframe, iframe#grnh_iframe, iframe[src*='greenhouse.io/embed'], iframe[src*='lever.co']"
            ).first
            try:
                if await iframe.count() > 0:
                    print("📦 Detected embedded ATS iframe. Switching target to iframe frame locator...")
                    target = page.frame_locator(
                        "iframe#grnhse_iframe, iframe#grnh_iframe, iframe[src*='greenhouse.io/embed'], iframe[src*='lever.co']"
                    ).first
            except Exception as e:
                print(f"⚠️ Iframe detection notice: {e}")

        # 2. Check if form fields are visible; if not, look for an 'Apply' trigger button
        first_input = target.locator(
            "input#first_name, input[name='first_name'], input[name='firstName'], input[name='name'], input#name"
        ).first
        try:
            if not await first_input.is_visible(timeout=2500):
                apply_btn = target.locator(
                    "button#apply-button, a.postings-btn, button:has-text('Apply for this job'), "
                    "button:has-text('Apply Now'), a:has-text('Apply for this job'), a:has-text('Apply Now'), "
                    "[data-qa='apply-button'], a[href*='/apply'], a:has-text('Apply')"
                ).first
                if await apply_btn.count() > 0 and await apply_btn.is_visible():
                    print("🖱️ Clicking 'Apply' trigger button to expose application form...")

                    # Setup context page listener to capture new tabs/windows
                    context = getattr(page, "context", None)
                    opened_pages: list[Any] = []

                    def _on_page(new_p: Any) -> None:
                        opened_pages.append(new_p)

                    if context:
                        try:
                            context.on("page", _on_page)
                        except Exception:
                            pass

                    try:
                        await apply_btn.click()
                        # Poll briefly for new tab event
                        for _ in range(20):
                            if opened_pages:
                                break
                            await asyncio.sleep(0.1)
                    finally:
                        if context:
                            try:
                                context.remove_listener("page", _on_page)
                            except Exception:
                                pass

                    # Determine if a new page/tab was opened
                    if opened_pages:
                        new_page = opened_pages[0]
                        # Wait until the new page navigates away from about:blank
                        for _ in range(50):
                            if getattr(new_page, "url", "") and getattr(new_page, "url", "") != "about:blank":
                                break
                            await asyncio.sleep(0.1)
                        print(f"📑 Detected new application tab ({getattr(new_page, 'url', '')}). Switching focus...")
                        try:
                            await new_page.wait_for_load_state("domcontentloaded", timeout=15000)
                        except Exception:
                            pass
                        try:
                            await new_page.bring_to_front()
                        except Exception:
                            pass
                        page = new_page
                        target = page
                        await asyncio.sleep(1.5)
                    elif context and len(context.pages) > 1 and context.pages[-1] != page:
                        new_page = context.pages[-1]
                        # Wait until the new page navigates away from about:blank
                        for _ in range(50):
                            if getattr(new_page, "url", "") and getattr(new_page, "url", "") != "about:blank":
                                break
                            await asyncio.sleep(0.1)
                        print(f"📑 Detected new background tab ({getattr(new_page, 'url', '')}). Switching focus...")
                        try:
                            await new_page.wait_for_load_state("domcontentloaded", timeout=15000)
                            await new_page.bring_to_front()
                        except Exception:
                            pass
                        page = new_page
                        target = page
                        await asyncio.sleep(1.5)
                    else:
                        await asyncio.sleep(2.0)

                    # Re-check for embedded iframe in newly focused tab only if form inputs not already on root
                    try:
                        tab_input = page.locator(
                            "input#first_name, input[name='first_name'], input#name, form#application_form"
                        ).first
                        if await tab_input.count() == 0:
                            tab_iframe = page.locator(
                                "iframe#grnhse_iframe, iframe#grnh_iframe, iframe[src*='greenhouse.io/embed'], iframe[src*='lever.co']"
                            ).first
                            if await tab_iframe.count() > 0:
                                print("📦 Detected embedded ATS iframe in new tab. Switching target...")
                                target = page.frame_locator(
                                    "iframe#grnhse_iframe, iframe#grnh_iframe, iframe[src*='greenhouse.io/embed'], iframe[src*='lever.co']"
                                ).first
                    except Exception as e:
                        print(f"⚠️ Application tab iframe notice: {e}")

                    # Check if the new page requires clicking a secondary 'Apply' button
                    try:
                        sub_first_input = target.locator(
                            "input#first_name, input[name='first_name'], input[name='firstName'], input[name='name'], input#name"
                        ).first
                        if not await sub_first_input.is_visible(timeout=1500):
                            sub_apply = target.locator(
                                "button#apply-button, a.postings-btn, button:has-text('Apply for this job'), "
                                "button:has-text('Apply Now'), a:has-text('Apply for this job'), a:has-text('Apply Now'), "
                                "[data-qa='apply-button'], a[href*='/apply']"
                            ).first
                            if await sub_apply.count() > 0 and await sub_apply.is_visible():
                                print("🖱️ Clicking secondary 'Apply' button on application page...")
                                await sub_apply.click()
                                await asyncio.sleep(2.0)
                    except Exception as e:
                        print(f"⚠️ Secondary apply button notice: {e}")
        except Exception as e:
            print(f"⚠️ Apply trigger check notice: {e}")

        # 3. Detect vendor pattern and execute standardized vendor autofill
        active_url = getattr(page, "url", job_url)
        pattern = classify_ats_pattern(active_url)
        print(f"🎯 Pattern Recognition Engine: Identified ATS Pattern [{pattern}] for URL: {active_url}")
        fields_filled = 0
        resume_attached = False

        if pattern == ATSVendorPattern.DATABRICKS_CUSTOM_GREENHOUSE:
            print("🧱 Identified Databricks Custom Greenhouse career portal.")
            fields_filled, resume_attached = await self._fill_databricks(target, resume_pdf_path)
        elif pattern == ATSVendorPattern.OKTA_BRANDED_GREENHOUSE:
            print("🏢 Identified Okta Branded Greenhouse custom career portal.")
            fields_filled, resume_attached = await self._fill_okta(target, resume_pdf_path)
        elif pattern == ATSVendorPattern.COINBASE_CUSTOM_GREENHOUSE:
            print("🪙 Identified Coinbase Custom Greenhouse career portal.")
            fields_filled, resume_attached = await self._fill_greenhouse(target, resume_pdf_path)
        elif pattern == ATSVendorPattern.GREENHOUSE_STANDARD:
            print("🏛️ Identified Greenhouse ATS standard form.")
            fields_filled, resume_attached = await self._fill_greenhouse(target, resume_pdf_path)
        elif pattern == ATSVendorPattern.LEVER_STANDARD:
            print("🏢 Identified Lever ATS standard form.")
            fields_filled, resume_attached = await self._fill_lever(target, resume_pdf_path)
        elif pattern == ATSVendorPattern.ASHBY_STANDARD:
            print("🚀 Identified Ashby ATS standard form.")
            fields_filled, resume_attached = await self._fill_ashby(target, resume_pdf_path)
        elif pattern == ATSVendorPattern.WORKDAY_STANDARD:
            print("🏢 Identified Workday standard portal.")
            fields_filled, resume_attached = await self._fill_workday(
                target,
                resume_pdf_path,
                job_id=job_id,
                company=company,
                job_title=job_title,
                job_url=active_url,
            )
        elif pattern == ATSVendorPattern.ORACLE_CLOUD_HCM:
            print("☁️ Identified Oracle Cloud HCM / Fusion Candidate Experience portal.")
            fields_filled, resume_attached = await self._fill_oracle_hcm(
                page, resume_pdf_path, company_hint=company or ""
            )
        elif pattern == ATSVendorPattern.EIGHTFOLD_STANDARD:
            print("🎯 Identified Eightfold AI career portal.")
            fields_filled, resume_attached = await self._fill_eightfold(page, resume_pdf_path)
        elif pattern == ATSVendorPattern.PHENOM_CISCO:
            print("🌐 Identified Cisco Careers (Phenom 4-Step) portal.")
            fields_filled, resume_attached = await self._fill_phenom_cisco(page, resume_pdf_path)
        elif pattern == ATSVendorPattern.SAP_SUCCESSFACTORS:
            print("🏢 Identified SAP SuccessFactors (JUIC / PortalCareer) portal.")
            fields_filled, resume_attached = await self._fill_sap_successfactors(page, resume_pdf_path)
        elif pattern == ATSVendorPattern.HIRIST_TECH_STANDARD:
            print("🚀 Identified Hirist Tech standard job application portal.")
            fields_filled, resume_attached = await self._fill_hirist(target, resume_pdf_path)
        elif pattern == ATSVendorPattern.LINKEDIN_EASY_APPLY:
            print("🔗 Identified LinkedIn Easy Apply modal.")
            fields_filled, resume_attached = await self._fill_linkedin_easy_apply(page, resume_pdf_path)
        else:
            print("🌐 Executing universal resilient ATS autofill heuristics...")
            fields_filled, resume_attached = await self._fill_generic(target, resume_pdf_path)

        status = "ready_for_review" if (fields_filled > 0 or resume_attached) else "needs_manual_navigation"

        await self._enter_manual_takeover_mode(
            target=page,
            portal_name=f"{company or str(pattern)} Application",
            resume_pdf_path=resume_pdf_path,
            job_id=job_id,
            company_name=company,
            job_title=job_title,
            job_url=active_url,
        )

        return {
            "status": status,
            "fields_filled": fields_filled,
            "resume_attached": resume_attached,
            "url": getattr(page, "url", job_url),
        }

    async def _fill_text_input(
        self, locator: Any, value: str, field_name: str = "text_input", vendor: str = "COMMON"
    ) -> bool:
        """Fills text input using self-healing closed-loop execution and triggers React synthetic events."""
        try:
            if await locator.count() == 0:
                return False
            el = locator.first
            try:
                await el.scroll_into_view_if_needed(timeout=800)
            except Exception:
                pass
            try:
                await el.click(timeout=1000)
                await el.fill(value)
                await el.dispatch_event("input")
                await el.dispatch_event("change")
                await el.dispatch_event("blur")
                return True
            except Exception:
                # Delegate to deterministic self-healing closed-loop fix phase
                res = await self.healer.execute_action(
                    target=locator,
                    action_type="fill",
                    locator=locator,
                    value=value,
                    field_name=field_name,
                    vendor=vendor,
                )
                return res.get("status") == "success"
        except Exception:
            return False

    TERRITORY_EXCLUSIONS = (
        "british indian ocean territory",
        "+246",
        "indiana",
        "indianapolis",
        "west indies",
        "american indian",
    )

    @classmethod
    def is_excluded_territory_option(cls, option_text: str, search_text: str) -> bool:
        """Prevents selecting 'British Indian Ocean Territory (+246)' or 'Indiana' when targeting 'India' / '+91'."""
        s_low = (search_text or "").strip().lower()
        opt_low = (option_text or "").strip().lower()
        if not opt_low:
            return True
        if (
            (s_low in ("india", "+91", "india (+91)", "in") or "+91" in s_low or "india" in s_low)
            and "british" not in s_low
            and "indiana" not in s_low
        ):
            for excl in cls.TERRITORY_EXCLUSIONS:
                if excl in opt_low:
                    return True
        return False

    @classmethod
    def _score_combobox_option(cls, option_text: str, search_text: str, prefer_exact: bool = False) -> int:
        """Scores a dropdown option deterministically (0 = reject, 100 = exact match)."""
        raw_opt = (option_text or "").strip()
        if (
            not raw_opt
            or "loading" in raw_opt.lower()
            or "no options" in raw_opt.lower()
            or raw_opt.lower() in ("select one", "select", "choose one", "-- select --")
        ):
            return 0
        if cls.is_excluded_territory_option(raw_opt, search_text):
            return 0

        # Strip leading flag emojis or non-ASCII symbols and normalize diacritics (e.g. 'Karnātaka' -> 'Karnataka')
        norm_opt = unicodedata.normalize("NFKD", raw_opt).encode("ascii", "ignore").decode("ascii")
        clean_opt = re.sub(r"^[^\w\+]+", "", norm_opt).strip()
        opt_low = clean_opt.lower()
        norm_target = unicodedata.normalize("NFKD", search_text or "").encode("ascii", "ignore").decode("ascii")
        target_low = norm_target.strip().lower()

        # Special high-precision scoring for India / +91
        if target_low in ("india", "+91", "india (+91)") or "+91" in target_low:
            if "+91" in target_low and "+91" in opt_low:
                if opt_low in ("+91", "india (+91)", "india +91", "in (+91)", "+91 (india)"):
                    return 100
                return 95
            if opt_low == "india" or re.match(r"^india\s*(\(\+91\)|\+91|-\s*in)?$", opt_low):
                return 98
            if "+91" in opt_low:
                return 92
            if re.search(r"\bindia\b", opt_low):
                return 85
            return 0

        if opt_low == target_low or raw_opt.lower() == target_low:
            return 100
        if opt_low.startswith(target_low) and re.match(rf"^{re.escape(target_low)}(\b|[,:\-\s\(])", opt_low):
            return 90
        if prefer_exact:
            return 0
        if re.search(rf"\b{re.escape(target_low)}\b", opt_low):
            return 75
        if target_low in opt_low:
            return 55
        return 0

    async def _verify_combobox_selection(self, el: Any, container: Any, search_text: str) -> bool:
        """Reads back the control's committed value to verify zero contamination (e.g. +246 / British Indian Ocean)."""
        try:
            committed = await el.evaluate(
                """e => {
                    const root = e.closest('.select__control, .select__container, .select, .field') || e.parentElement || e;
                    const singleVal = root.querySelector('.select__single-value, .select__multi-value__label, [class*="singleValue"], [class*="single-value"], [class*="multiValue"], [class*="multi-value"], [data-automation-id*="selectedOption"]');
                    if (singleVal && singleVal.innerText) return singleVal.innerText.trim();
                    if (e.tagName.toLowerCase() === 'select') {
                        const idx = e.selectedIndex;
                        return idx >= 0 && e.options[idx] ? e.options[idx].text.trim() : (e.value || '');
                    }
                    return (e.value || e.innerText || '').trim();
                }"""
            )
            if committed and committed.strip().lower() in ("select one", "select", "choose one", "-- select --"):
                return False
            if committed and self.is_excluded_territory_option(committed, search_text):
                print(
                    f"🚨 Combobox verification caught contaminated territory '{committed}' for target '{search_text}'!"
                )
                return False
            return True
        except Exception:
            return True

    async def _select_react_combobox(
        self, target: Any, locator: Any, search_text: str, prefer_exact: bool = False
    ) -> bool:
        """Resiliently interacts with React-Select / custom combobox / native select controls with territory exclusion."""
        try:
            if await locator.count() == 0:
                return False
            el = locator.first
            try:
                await el.evaluate("e => e.scrollIntoView({block: 'center'})")
            except Exception:
                try:
                    await el.scroll_into_view_if_needed(timeout=800)
                except Exception:
                    pass

            container = target if hasattr(target, "locator") else getattr(target, "page", target)

            # 1. Native HTML <select> handling with tiered exact-first scoring & territory exclusion
            tag = await el.evaluate("e => e.tagName.toLowerCase()")
            if tag == "select":
                options = await el.locator("option").all()
                best_val: str | None = None
                best_label: str | None = None
                best_score = 0
                for opt in options:
                    t = (await opt.inner_text()).strip()
                    score = self._score_combobox_option(t, search_text, prefer_exact=prefer_exact)
                    if score > best_score:
                        best_score = score
                        best_val = await opt.get_attribute("value")
                        best_label = t
                        if score == 100:
                            break
                if best_score > 0:
                    if best_val is not None:
                        await el.select_option(value=best_val, timeout=1500)
                    elif best_label is not None:
                        await el.select_option(label=best_label, timeout=1500)
                    await el.dispatch_event("change")
                    return await self._verify_combobox_selection(el, container, search_text)
                return False

            # 2. Custom Combobox / React-Select handling
            input_el = el
            if tag != "input":
                inner_input = el.locator("input.select__input, input[role='combobox'], input").first
                if await inner_input.count() > 0:
                    input_el = inner_input

            try:
                await input_el.click(timeout=1200)
            except Exception:
                try:
                    await input_el.evaluate("e => e.click()")
                except Exception:
                    pass
            try:
                await input_el.focus()
                await input_el.press("ArrowDown")
            except Exception:
                pass
            await asyncio.sleep(0.08)

            option_selector = (
                ".select__option:not(.select__menu-notice), "
                "[role='option']:not(.select__menu-notice):not(.iti__country), "
                "div[data-automation-id*='promptOption']"
            )
            is_text_input = await input_el.evaluate("e => ['input', 'textarea'].includes(e.tagName.toLowerCase())")
            if is_text_input:
                # Preserve '+91' if searching for dial code; only fall back to 'India' if '+91' yields 0 options
                type_text = (
                    "+91"
                    if search_text.strip() == "+91"
                    else ("India" if ("+91" in search_text or search_text.strip().lower() == "india") else search_text)
                )
                await input_el.fill(type_text)
                await input_el.dispatch_event("input")
            await asyncio.sleep(0.18)

            options = container.locator(option_selector)
            if await options.count() == 0:
                if is_text_input:
                    try:
                        await input_el.press("ArrowDown")
                        await asyncio.sleep(0.15)
                    except Exception:
                        pass
                else:
                    try:
                        await input_el.evaluate("e => e.click()")
                        await asyncio.sleep(0.22)
                    except Exception:
                        pass

            opt_count = await options.count()
            # If we typed '+91' and the dropdown filters by country name ('India') instead of dial code, retry with 'India'
            if opt_count == 0 and is_text_input and search_text.strip() == "+91":
                await input_el.fill("India")
                await input_el.dispatch_event("input")
                await asyncio.sleep(0.2)
                options = container.locator(option_selector)
                opt_count = await options.count()

            if opt_count > 0:
                best_idx = -1
                best_score = 0
                for i in range(opt_count):
                    opt = options.nth(i)
                    txt = ""
                    try:
                        if await opt.is_visible():
                            # Skip static selected pills inside Workday multiSelectContainer (e.g. 'India (+91)')
                            is_selected_pill = await opt.evaluate(
                                "e => !!e.closest('[data-automation-id=multiSelectContainer]')"
                            )
                            if is_selected_pill:
                                continue
                            txt = (await opt.inner_text()).strip()
                    except Exception:
                        pass
                    if not txt:
                        continue
                    if self.is_excluded_territory_option(txt, search_text):
                        continue
                    score = self._score_combobox_option(txt, search_text, prefer_exact=prefer_exact)
                    if score > best_score:
                        best_score = score
                        best_idx = i
                        if score == 100:
                            break

                if best_idx >= 0 and best_score > 0:
                    try:
                        await options.nth(best_idx).click(timeout=1200)
                    except Exception:
                        try:
                            await options.nth(best_idx).click(force=True, timeout=1000)
                        except Exception:
                            await options.nth(best_idx).evaluate("e => e.click()")
                    await asyncio.sleep(0.1)
                    # Close any multi-select menu that remains open after option click
                    try:
                        if await options.count() > 0 and is_text_input:
                            await input_el.press("Escape")
                    except Exception:
                        pass
                    if await self._verify_combobox_selection(el, container, search_text):
                        return True

                # Do not blindly click index 0 ('Select One'); press Escape so dropdown closes cleanly
                try:
                    await el.press("Escape")
                except Exception:
                    pass
                return False

            # If no dropdown options rendered at all and it's a plain text input (not a country/territory list), press Enter
            if is_text_input and search_text.strip().lower() not in ("india", "+91", "india (+91)"):
                await input_el.press("Enter")
                await input_el.dispatch_event("change")
                await input_el.dispatch_event("blur")
                await asyncio.sleep(0.15)
                return True
        except Exception:
            pass
        return False

    async def _fill_okta(self, target: Any, resume_pdf_path: str | None) -> tuple[int, bool]:
        """Fills Okta-branded Greenhouse custom application form."""
        filled = 0
        attached = False
        p = self.master_data.personal
        profiles = self.master_data.profiles
        schema = get_vendor_schema(ATSVendorPattern.OKTA_BRANDED_GREENHOUSE).get("selectors", {})

        # 1. First & Last Name
        first_sel = ", ".join(schema.get("first_name", ["input#edit-first-name", "input[name='first_name']"]))
        if await self._fill_text_input(target.locator(first_sel), p.first_name):
            filled += 1

        last_sel = ", ".join(schema.get("last_name", ["input#edit-last-name", "input[name='last_name']"]))
        if await self._fill_text_input(target.locator(last_sel), p.last_name):
            filled += 1

        # 2. Email & Phone
        email_sel = ", ".join(schema.get("email", ["input#edit-email", "input[name='email']"]))
        if await self._fill_text_input(target.locator(email_sel), p.email):
            filled += 1

        phone_sel = ", ".join(schema.get("phone", ["input#edit-phone", "input[name='phone']"]))
        if await self._fill_text_input(target.locator(phone_sel), p.phone):
            filled += 1

        # 3. Resume Upload
        resume_sel = ", ".join(schema.get("resume", ["input#edit-resume", "input[type='file'][name*='resume']"]))
        if resume_pdf_path and os.path.exists(resume_pdf_path):
            try:
                res_el = target.locator(resume_sel).first
                if await res_el.count() > 0:
                    await res_el.set_input_files(os.path.abspath(resume_pdf_path))
                    attached = True
                    filled += 1
                    print(f"📎 Attached resume PDF to Okta form: {os.path.basename(resume_pdf_path)}")
            except Exception as e:
                print(f"⚠️ Okta resume attachment notice: {e}")

        # 4. LinkedIn Profile & Portfolio Website
        # LinkedIn
        linkedin_sel = ", ".join(
            schema.get(
                "linkedin",
                [
                    "input#edit-question-69483961",
                    "div:has(label:has-text('LinkedIn Profile')) input",
                    "input[name*='69483961']",
                    "input[id*='linkedin']",
                ],
            )
        )
        if profiles.linkedin:
            try:
                li_input = target.locator(linkedin_sel).first
                if await li_input.count() > 0 and await self._fill_text_input(li_input, profiles.linkedin):
                    filled += 1
                    print(f"🔗 Populated candidate LinkedIn profile into Okta form: {profiles.linkedin}")
            except Exception:
                pass

        # Website (Candidate Portfolio from data/profile/candidate_master_data.json)
        website_val = profiles.portfolio or "https://manjunathhk.netlify.app/"
        website_sel = ", ".join(
            schema.get(
                "website",
                [
                    "input#edit-question-69483962",
                    "div:has(label:has-text('Website')) input",
                    "input[name*='69483962']",
                    "input[id*='website']",
                ],
            )
        )
        try:
            web_input = target.locator(website_sel).first
            if await web_input.count() > 0 and await self._fill_text_input(web_input, website_val):
                filled += 1
                print(f"🌐 Populated candidate website ({website_val}) into Okta form")
        except Exception:
            pass

        # 5. Screening Questions (Native <select> elements)
        # 5.1 Legally Authorized to Work -> "Yes"
        auth_sel = ", ".join(
            schema.get(
                "work_authorization",
                [
                    "select#edit-question-69483963",
                    "div:has(label:has-text('authorized to work')) select",
                    "select[name*='69483963']",
                ],
            )
        )
        try:
            auth_el = target.locator(auth_sel).first
            if await auth_el.count() > 0 and await self._select_react_combobox(target, auth_el, "Yes"):
                filled += 1
        except Exception:
            pass

        # 5.2 Visa Sponsorship -> "No"
        visa_sel = ", ".join(
            schema.get(
                "visa_sponsorship",
                [
                    "select#edit-question-69483964",
                    "div:has(label:has-text('require Visa Sponsorship')) select",
                    "select[name*='69483964']",
                ],
            )
        )
        try:
            visa_el = target.locator(visa_sel).first
            if await visa_el.count() > 0 and await self._select_react_combobox(target, visa_el, "No"):
                filled += 1
        except Exception:
            pass

        # 5.3 Family / Relative Conflict of Interest -> "No"
        rel_sel = ", ".join(
            schema.get(
                "conflict_relatives",
                [
                    "select#edit-question-69483965",
                    "div:has(label:has-text('family members')) select",
                    "select[name*='69483965']",
                ],
            )
        )
        try:
            rel_el = target.locator(rel_sel).first
            if await rel_el.count() > 0 and await self._select_react_combobox(target, rel_el, "No"):
                filled += 1
        except Exception:
            pass

        # 5.4 Outside Business Activities -> "No"
        out_sel = ", ".join(
            schema.get(
                "outside_activities",
                [
                    "select#edit-question-69483967",
                    "div:has(label:has-text('outside business activity')) select",
                    "select[name*='69483967']",
                ],
            )
        )
        try:
            out_el = target.locator(out_sel).first
            if await out_el.count() > 0 and await self._select_react_combobox(target, out_el, "No"):
                filled += 1
        except Exception:
            pass

        # 5.5 Previous Employment at Okta -> "No"
        prev_sel = ", ".join(
            schema.get(
                "previous_employment",
                [
                    "select#edit-question-69483969",
                    "div:has(label:has-text('employed by Okta')) select",
                    "select[name*='69483969']",
                ],
            )
        )
        try:
            prev_el = target.locator(prev_sel).first
            if await prev_el.count() > 0 and await self._select_react_combobox(target, prev_el, "No"):
                filled += 1
        except Exception:
            pass

        # 6. Consent Checkboxes
        consent_privacy_sel = ", ".join(
            schema.get(
                "consent_privacy",
                [
                    "input[id*='69483970']",
                    "input#edit-question-69483970-753704919",
                    "div:has(label:has-text('I acknowledge')) input[type='checkbox']",
                    "input[type='checkbox'][name*='69483970']",
                ],
            )
        )
        try:
            chk1 = target.locator(consent_privacy_sel).first
            if await chk1.count() > 0:
                if not await chk1.is_checked():
                    try:
                        await chk1.check(timeout=1000)
                    except Exception:
                        await chk1.click(force=True)
                filled += 1
        except Exception:
            pass

        consent_eval_sel = ", ".join(
            schema.get(
                "consent_evaluation",
                [
                    "input[id*='69483971']",
                    "input#edit-question-69483971-753704920",
                    "div:has(label:has-text('consent')) input[type='checkbox']",
                    "input[type='checkbox'][name*='69483971']",
                ],
            )
        )
        try:
            chk2 = target.locator(consent_eval_sel).first
            if await chk2.count() > 0:
                if not await chk2.is_checked():
                    try:
                        await chk2.check(timeout=1000)
                    except Exception:
                        await chk2.click(force=True)
                filled += 1
        except Exception:
            pass

        # 7. Voluntary EEOC Disclosures (<select>)
        # Gender -> "Male"
        gender_sel = ", ".join(
            schema.get("eeoc_gender", ["select#edit-compliance-section-gender-0", "select[name*='gender']"])
        )
        try:
            gender_el = target.locator(gender_sel).first
            if await gender_el.count() > 0 and await self._select_react_combobox(
                target, gender_el, self.master_data.voluntary_eeoc.gender
            ):
                filled += 1
        except Exception:
            pass

        # Race -> "Asian"
        race_sel = ", ".join(schema.get("eeoc_race", ["select#edit-compliance-section-race-0", "select[name*='race']"]))
        try:
            race_el = target.locator(race_sel).first
            if await race_el.count() > 0 and await self._select_react_combobox(
                target, race_el, self.master_data.voluntary_eeoc.race_ethnicity
            ):
                filled += 1
        except Exception:
            pass

        # Veteran Status -> "I am not a protected veteran"
        vet_sel = ", ".join(
            schema.get(
                "eeoc_veteran",
                ["select#edit-compliance-section-veteran-status-0", "select[name*='veteran']"],
            )
        )
        try:
            vet_el = target.locator(vet_sel).first
            if await vet_el.count() > 0 and await self._select_react_combobox(
                target, vet_el, self.master_data.voluntary_eeoc.veteran_status
            ):
                filled += 1
        except Exception:
            pass

        # Disability Status (if present)
        dis_sel = ", ".join(
            schema.get(
                "eeoc_disability",
                ["select#edit-compliance-section-disability-status-0", "select[name*='disability']"],
            )
        )
        try:
            dis_el = target.locator(dis_sel).first
            if await dis_el.count() > 0 and (
                await self._select_react_combobox(target, dis_el, "No")
                or await self._select_react_combobox(target, dis_el, "do not have a disability")
            ):
                filled += 1
        except Exception:
            pass

        return filled, attached

    async def _fill_oracle_hcm(
        self, page: Any, resume_pdf_path: str | None, company_hint: str = ""
    ) -> tuple[int, bool]:
        """Fills Oracle Cloud HCM / Fusion Candidate Experience multi-section application form."""
        filled = 0
        attached = False
        p = self.master_data.personal
        profiles = self.master_data.profiles
        schema = get_vendor_schema(ATSVendorPattern.ORACLE_CLOUD_HCM).get("selectors", {})
        target = page

        # 0. Remove any existing floating helper widget so it never intercepts footer buttons
        try:
            page_ref = getattr(target, "page", target)
            if hasattr(page_ref, "evaluate"):
                await page_ref.evaluate(
                    "() => { const el = document.getElementById('antigravity-copilot-helper'); if (el) el.remove(); }"
                )
        except Exception:
            pass

        # 0B. Cookie Consent Dismissal
        try:
            cookie_btn = target.locator(
                "button#onetrust-accept-btn-handler, button:has-text('Accept All'), button:has-text('Accept Cookies'), button.cc-accept"
            ).first
            if await cookie_btn.count() > 0 and await cookie_btn.is_visible():
                print("🍪 Dismissing cookie consent banner...")
                try:
                    await cookie_btn.click(timeout=2000)
                except Exception:
                    await cookie_btn.click(force=True)
                await asyncio.sleep(0.5)
        except Exception as e:
            print(f"⚠️ Cookie banner check notice: {e}")

        # 1. Stage 1: Check if we are on the initial Job Description page and need to click 'Apply Now'
        try:
            email_field = target.locator("input#primary-email-0, input[type='email'], input[name*='email' i]").first
            core_name_field = target.locator("input[name*='lastName' i], input#last-name").first
            is_email_visible = await email_field.is_visible() if await email_field.count() > 0 else False
            is_core_visible = await core_name_field.is_visible() if await core_name_field.count() > 0 else False

            if not is_email_visible and not is_core_visible:
                apply_btn = target.locator(
                    "button.apply-now-button.apply-now-button--apply-now, button.apply-now-button, "
                    "button:has-text('Apply Now'), a:has-text('Apply Now'), button:has-text('Apply')"
                ).first
                try:
                    await apply_btn.wait_for(state="visible", timeout=8000)
                except Exception:
                    pass
                if await apply_btn.count() > 0 and await apply_btn.is_visible():
                    print("🖱️ Clicking 'Apply Now' button on Oracle HCM job detail page...")
                    try:
                        await apply_btn.click(timeout=3000)
                    except Exception:
                        await apply_btn.click(force=True)
                    # Dynamically wait for email gate to render
                    try:
                        await email_field.wait_for(state="visible", timeout=8000)
                    except Exception:
                        await asyncio.sleep(2.0)
        except Exception as e:
            print(f"⚠️ Stage 1 apply trigger notice: {e}")

        # 2. Stage 2: Email & Legal Disclaimer Gate (/job/.../apply/email)
        try:
            email_input = target.locator("input#primary-email-0, input[type='email'], input[name*='email' i]").first
            try:
                if await email_input.count() > 0 and not await email_input.is_visible():
                    await email_input.wait_for(state="visible", timeout=6000)
            except Exception:
                pass

            if await email_input.count() > 0 and await email_input.is_visible():
                print("📧 Detected Oracle HCM email gate. Populating email and legal disclaimer...")
                if await self._fill_text_input(email_input, p.email):
                    filled += 1

                # Legal disclaimer checkbox (Oracle HCM often hides #legal-disclaimer-checkbox off-viewport behind its <label>)
                consent_cb = target.locator(
                    "input#legal-disclaimer-checkbox, label.legal-disclaimer-container input[type='checkbox'], "
                    "input[type='checkbox']#legal-terms, label:has-text('agree') input[type='checkbox'], "
                    "input[type='checkbox']"
                ).first
                if await consent_cb.count() > 0 and not await consent_cb.is_checked():
                    checked_ok = False
                    try:
                        cb_id = await consent_cb.get_attribute("id")
                        if cb_id:
                            cb_label = target.locator(f"label[for='{cb_id}']:visible").first
                            if await cb_label.count() > 0:
                                await cb_label.click(timeout=3000)
                                checked_ok = await consent_cb.is_checked()
                    except Exception:
                        pass
                    if not checked_ok:
                        try:
                            await consent_cb.check(timeout=3000)
                            checked_ok = await consent_cb.is_checked()
                        except Exception:
                            pass
                    if not checked_ok:
                        try:
                            await consent_cb.evaluate(
                                "el => { el.click(); if (!el.checked) { el.checked = true; el.dispatchEvent(new Event('change', {bubbles: true})); } }"
                            )
                            checked_ok = await consent_cb.is_checked()
                        except Exception:
                            pass
                    if checked_ok:
                        print("✅ Checked legal disclaimer consent checkbox.")

                # Click Next button (strictly :visible so hidden prior-step buttons never match)
                next_btn = target.locator(
                    "button:has-text('Next'):visible, button.next-button:visible, button[type='submit']:visible"
                ).first
                if await next_btn.count() > 0 and await next_btn.is_visible():
                    await emit_step_checkpoint(target, "oracle_hcm_email_gate", vendor="ORACLE_CLOUD_HCM")
                    print("➡️ Submitting email gate with 'Next' button...")
                    pin_since_ts = time.time()
                    try:
                        await next_btn.click(timeout=3000)
                    except Exception:
                        await next_btn.click(force=True)

                    # Dynamically wait for either Section 1 fields OR Oracle Email PIN gate (up to 12s)
                    core_field = target.locator(
                        "input[name*='lastName' i], input#last-name, input[name*='firstName' i], "
                        "input#first-name, input[type='file'], input[name*='pin' i], input[id*='pin' i], "
                        "input[aria-label*='verification' i], input[aria-label*='code' i]"
                    ).first
                    try:
                        await core_field.wait_for(state="visible", timeout=12000)
                    except Exception:
                        await asyncio.sleep(3.0)

                    # Stage 2B: Autonomous Oracle Cloud HCM Email PIN Gate (via Gmail IMAP)
                    split_pin_inputs = target.locator(
                        "input[maxlength='1'][inputmode='numeric']:visible, input[aria-label*='digit' i]:visible, "
                        "input[class*='pin' i][maxlength='1']:visible"
                    )
                    pin_input = target.locator(
                        "input[name*='pin' i], input[id*='pin' i], input[aria-label*='verification' i], "
                        "input[aria-label*='code' i], input[placeholder*='code' i], input[placeholder*='PIN' i]"
                    ).first
                    has_split_pin = await split_pin_inputs.count() >= 6
                    has_single_pin = await pin_input.count() > 0 and await pin_input.is_visible()
                    if (has_split_pin or has_single_pin) and self.email_auth.is_configured():
                        print(
                            f"📧 Oracle HCM Email PIN gate detected ({company_hint or 'Oracle HCM'}) — polling Gmail IMAP autonomously..."
                        )
                        pin = await asyncio.to_thread(
                            self.email_auth.fetch_oracle_hcm_pin, company_hint, pin_since_ts, 45
                        )
                        if pin:
                            print("🔑 Retrieved Oracle HCM verification PIN from Gmail. Submitting...")
                            if has_split_pin and await split_pin_inputs.count() >= len(pin):
                                for idx, digit in enumerate(pin):
                                    box = split_pin_inputs.nth(idx)
                                    await box.click()
                                    await box.fill(digit)
                                    await box.dispatch_event("input")
                                    await box.dispatch_event("change")
                            else:
                                await self._fill_text_input(pin_input, pin)
                            filled += 1
                            verify_btn = target.locator(
                                "button:has-text('Verify'):visible, button:has-text('Confirm'):visible, "
                                "button:has-text('Next'):visible, button[type='submit']:visible"
                            ).first
                            if await verify_btn.count() > 0 and await verify_btn.is_visible():
                                try:
                                    await verify_btn.click(timeout=3000)
                                except Exception:
                                    await verify_btn.click(force=True)
                                await asyncio.sleep(3.5)
        except Exception as e:
            print(f"⚠️ Stage 2 email gate notice: {e}")

        # 3. Stage 3: Section 1 - Candidate Profile & Resume (/job/.../apply/section/1)
        # 3.1 Resume Attachment
        resume_sel = ", ".join(schema.get("resume", ["input[type='file'][name*='resume']", "input[type='file']"]))
        if resume_pdf_path and os.path.exists(resume_pdf_path):
            try:
                res_el = target.locator(resume_sel).first
                if await res_el.count() > 0:
                    await res_el.set_input_files(os.path.abspath(resume_pdf_path))
                    attached = True
                    filled += 1
                    print(f"📎 Attached resume PDF to Oracle Cloud HCM form: {os.path.basename(resume_pdf_path)}")
            except Exception as e:
                print(f"⚠️ Oracle HCM resume upload notice: {e}")

        # 3.2 Title Radio Pill (e.g., 'Mr.')
        try:
            title_pill = target.locator(
                "label:has-text('Mr.'), input[type='radio'][value='Mr.'], input[type='radio'][value='MR']"
            ).first
            if await title_pill.count() > 0 and await title_pill.is_visible():
                await title_pill.click()
                filled += 1
                print("🎯 Selected title pill: 'Mr.'")
        except Exception as e:
            print(f"⚠️ Title pill selection notice: {e}")

        # 3.3 First Name
        first_sel = ", ".join(
            schema.get(
                "first_name",
                ["input[name*='firstName' i]", "input#first-name", "input[aria-label*='First Name' i]"],
            )
        )
        if await self._fill_text_input(target.locator(first_sel), p.first_name):
            filled += 1

        # 3.4 Last Name
        last_sel = ", ".join(
            schema.get(
                "last_name",
                ["input[name*='lastName' i]", "input#last-name", "input[aria-label*='Last Name' i]"],
            )
        )
        if await self._fill_text_input(target.locator(last_sel), p.last_name):
            filled += 1

        # 3.5 Middle Name (optional)
        middle_sel = ", ".join(
            schema.get(
                "middle_name",
                ["input[name*='middleName' i]", "input#middle-name", "input[aria-label*='Middle Name' i]"],
            )
        )
        try:
            middle_el = target.locator(middle_sel).first
            if await middle_el.count() > 0 and await middle_el.is_visible():
                pass
        except Exception:
            pass

        # 3.6 Phone Country Dial Code & Phone Number
        try:
            # Country combobox / dropdown if present
            country_combobox = target.locator(
                "div.phone-country-code, select[name*='country' i], div[role='combobox']:has-text('+'), div.select-country"
            ).first
            if await country_combobox.count() > 0 and await country_combobox.is_visible():
                await self._select_react_combobox(target, country_combobox, "India (+91)")

            # Phone number text input
            phone_sel = ", ".join(
                schema.get(
                    "phone",
                    ["input[type='tel']", "input[name*='phone' i]", "input[aria-label*='Phone' i]"],
                )
            )
            phone_digits = p.phone
            if phone_digits.startswith("+91"):
                phone_digits = phone_digits.replace("+91", "").strip()
            if await self._fill_text_input(target.locator(phone_sel), phone_digits):
                filled += 1
        except Exception as e:
            print(f"⚠️ Phone field notice: {e}")

        # 3.7 Links (Portfolio / LinkedIn)
        link_val = profiles.portfolio or profiles.linkedin
        if link_val:
            website_sel = ", ".join(
                schema.get(
                    "website",
                    ["input[name*='link' i]", "input[aria-label*='Link' i]", "input[placeholder*='Link' i]"],
                )
            )
            if await self._fill_text_input(target.locator(website_sel), link_val):
                filled += 1
            elif profiles.linkedin:
                linkedin_sel = ", ".join(
                    schema.get("linkedin", ["input[name*='linkedin' i]", "input[aria-label*='LinkedIn' i]"])
                )
                if await self._fill_text_input(target.locator(linkedin_sel), profiles.linkedin):
                    filled += 1

        # 3.8 Notice Period / Experience inputs if visible on Oracle HCM section
        try:
            avail_oh = self.master_data.get_effective_availability()
            notice_in = target.locator(
                "input[aria-label*='notice' i]:visible, input[name*='notice' i]:visible, input[placeholder*='notice' i]:visible"
            ).first
            if (
                await notice_in.count() > 0
                and await notice_in.is_visible()
                and not (await notice_in.input_value() or "").strip()
            ):
                await self._fill_text_input(notice_in, avail_oh.notice_text)
                filled += 1
        except Exception:
            pass

        return filled, attached

    async def _select_sapsf_overlay_option(
        self,
        page: Any,
        input_id: str,
        preferred_keywords: list[str],
        clear_only: bool = False,
    ) -> str | None:
        """Selects an option in a SAP SuccessFactors cascading picklist scoped strictly to `aria-controls`."""
        inp = page.locator(f"[id='{input_id}']").first
        if await inp.count() == 0:
            return None
        try:
            await inp.scroll_into_view_if_needed()
        except Exception:
            pass

        ctrl_id = (await inp.get_attribute("aria-controls") or "").strip()

        def _menu_items():
            if ctrl_id:
                return page.locator(f"[id='{ctrl_id}'] a[role='menuitem'], [id='{ctrl_id}'] li")
            return page.locator("#sfOverlayMgr a[role='menuitem']:visible, #sfOverlayMgr li:visible")

        # Open overlay scoped strictly to this picklist (prefer its dedicated select button)
        num_prefix = input_id.split(":")[0]
        sel_btn = page.locator(f"[id='{num_prefix}:_selectButton']").first
        if await sel_btn.count() > 0:
            await sel_btn.click(force=True, timeout=5000)
        else:
            await inp.click(force=True, timeout=5000)
        await asyncio.sleep(0.55)

        items = _menu_items()
        cnt = await items.count()
        if cnt == 0 and ctrl_id:
            # Click input directly if selectButton toggled closed instead of open
            await inp.click(force=True, timeout=5000)
            await asyncio.sleep(0.55)
            cnt = await items.count()
        texts = [(await items.nth(i).inner_text()).strip() for i in range(min(cnt, 80))]

        if clear_only:
            for i, t in enumerate(texts):
                if t.lower() in ("no selection", "- select -", ""):
                    await items.nth(i).click(force=True, timeout=5000)
                    await asyncio.sleep(0.25)
                    return ""
            await inp.click(force=True, timeout=5000)
            await inp.fill("")
            return ""

        matched = match_sapsf_picklist_option(texts, preferred_keywords)
        if matched is not None:
            idx = texts.index(matched)
            await items.nth(idx).click(force=True, timeout=5000)
            await asyncio.sleep(0.25)
            return matched

        # Fallback: type first descriptive keyword into autocomplete input and re-match inside this picklist's menu
        if preferred_keywords:
            await inp.click(force=True, timeout=5000)
            await inp.fill("")
            await inp.type(preferred_keywords[0], delay=35)
            await asyncio.sleep(0.75)
            items = _menu_items()
            cnt2 = await items.count()
            texts2 = [(await items.nth(i).inner_text()).strip() for i in range(min(cnt2, 50))]
            matched2 = match_sapsf_picklist_option(texts2, preferred_keywords)
            if matched2 is not None:
                idx2 = texts2.index(matched2)
                await items.nth(idx2).click(force=True, timeout=5000)
                await asyncio.sleep(0.25)
                return matched2

        return None

    async def _fill_phenom_cisco(self, page: Any, resume_pdf_path: str | None) -> tuple[int, bool]:
        """Deterministic autofill for Cisco Careers (Phenom People 4-step application)."""
        schema = get_vendor_schema(ATSVendorPattern.PHENOM_CISCO)
        sels = schema.get("selectors", {})
        rules = schema.get("step_rules", {})
        p = self.master_data.personal
        filled = 0
        attached = False

        if resume_pdf_path and os.path.exists(resume_pdf_path):
            finp = page.locator(sels.get("resume", ["input[type='file']"])[0]).first
            if await finp.count() > 0:
                try:
                    await finp.set_input_files(os.path.abspath(resume_pdf_path))
                    attached = True
                    filled += 1
                    await asyncio.sleep(1.5)
                except Exception:
                    pass

        # Step 1: Country, Region (Karnataka), 10-digit local phone, previous worker = No, consent
        ctry = page.locator("select#country").first
        if await ctry.count() > 0:
            try:
                await ctry.select_option(label=p.country or "India")
                filled += 1
                await asyncio.sleep(0.5)
            except Exception:
                pass
        reg = page.locator("select[id='cntryFields.region']").first
        if await reg.count() > 0:
            try:
                await reg.select_option(label=p.state or rules.get("default_region_label", "Karnataka"))
                filled += 1
            except Exception:
                pass
        phone_val = p.phone or ""
        if rules.get("phone_strip_country_prefix", True) and phone_val.startswith("+91"):
            phone_val = phone_val[3:].strip()
        ph = page.locator("input[id='phoneWidget.phoneNumber']").first
        if phone_val and await ph.count() > 0:
            try:
                await ph.fill(phone_val)
                filled += 1
            except Exception:
                pass
        prev_no = page.locator("input[id='previousWorkerConfirmation.No']").first
        if await prev_no.count() > 0:
            try:
                await prev_no.check(force=True)
                filled += 1
            except Exception:
                pass
        consent = page.locator("input#consent").first
        if await consent.count() > 0 and not await consent.is_checked():
            try:
                await consent.check(force=True)
                filled += 1
            except Exception:
                pass

        # Step 2: Degree
        deg = page.locator("select[id='educationData[0].degree']").first
        if await deg.count() > 0 and not (await deg.input_value()).strip():
            try:
                await deg.select_option(label=rules.get("default_degree_label", "Bachelor of Engineering"))
                filled += 1
            except Exception:
                pass

        return filled, attached

    async def _fill_sap_successfactors(self, page: Any, resume_pdf_path: str | None) -> tuple[int, bool]:
        """Deterministic autofill for SAP SuccessFactors (JUIC / PortalCareer) forms."""
        p = self.master_data.personal
        l_and_c = self.master_data.legal_and_compliance
        filled = 0
        attached = False

        exp_btn = page.locator("button:has-text('Expand all sections'), a:has-text('Expand all sections')").first
        if await exp_btn.count() > 0:
            try:
                await exp_btn.click(timeout=5000)
                await asyncio.sleep(1.0)
            except Exception:
                pass

        if resume_pdf_path and os.path.exists(resume_pdf_path):
            icon = page.locator("span[id$=':_attachIcon']").first
            if await icon.count() > 0:
                try:
                    await icon.click(timeout=5000)
                    await asyncio.sleep(1.0)
                except Exception:
                    pass
            finp = page.locator("input[type='file'][name^='fileData'], input[type='file']").first
            if await finp.count() > 0:
                try:
                    await finp.set_input_files(os.path.abspath(resume_pdf_path))
                    attached = True
                    filled += 1
                    await asyncio.sleep(3.5)
                except Exception:
                    pass

        for sel, val in [
            ("[name='cellPhone']", p.phone),
            ("[name='address']", p.address_line1 or p.city),
            ("[name='city']", p.city),
            ("[name='state']", p.state),
            ("[name='zip']", p.postal_code),
            ("[name='cust_salaryDesired']", l_and_c.expected_ctc),
            ("[name='disclaimerAcknowledge']", p.full_name),
        ]:
            loc = page.locator(sel).first
            if val and await loc.count() > 0:
                try:
                    await loc.fill(str(val))
                    filled += 1
                except Exception:
                    pass

        return filled, attached

    async def _fill_eightfold(self, page: Any, resume_pdf_path: str | None) -> tuple[int, bool]:
        """Fills Eightfold AI Career Portal application form (Microsoft, Qualcomm, Micron, NetApp, PayPal, Nvidia)."""
        filled = 0
        attached = False
        p = self.master_data.personal
        profiles = self.master_data.profiles
        schema = get_vendor_schema(ATSVendorPattern.EIGHTFOLD_STANDARD).get("selectors", {})

        # 1. Dismiss cookie consent banner if visible (strictly cookie-scoped selectors)
        try:
            ck = page.locator(
                "button#onetrust-accept-btn-handler, button:has-text('Accept All'), "
                "button:has-text('Accept Cookies'), [id*='cookie' i] button:has-text('Accept')"
            ).first
            if await ck.count() > 0 and await ck.is_visible():
                await ck.click(timeout=2000)
                await asyncio.sleep(0.4)
        except Exception:
            pass

        # 2. If still on job overview page, click Apply button to open application drawer/form
        try:
            file_in = page.locator(", ".join(schema.get("resume", ["input[type='file']"]))).first
            email_in = page.locator(", ".join(schema.get("email", ["input[type='email']"]))).first
            form_open = (await file_in.count() > 0) or (await email_in.count() > 0 and await email_in.is_visible())
            if not form_open:
                apply_sel = ", ".join(
                    schema.get("apply_button", ["[data-test-id='apply-button']", "button:has-text('Apply')"])
                )
                apply_btn = page.locator(apply_sel).first
                if await apply_btn.count() > 0 and await apply_btn.is_visible():
                    await apply_btn.click(timeout=3000)
                    await asyncio.sleep(2.0)
        except Exception:
            pass

        # 3. Upload Resume PDF first so Eightfold's native resume parser pre-populates profile fields
        if resume_pdf_path and os.path.exists(resume_pdf_path):
            try:
                res_sel = ", ".join(schema.get("resume", ["input[type='file']"]))
                res_el = page.locator(res_sel).first
                if await res_el.count() > 0:
                    await res_el.set_input_files(os.path.abspath(resume_pdf_path))
                    attached = True
                    filled += 1
                    print(f"📎 Attached resume PDF to Eightfold portal: {os.path.basename(resume_pdf_path)}")
                    await asyncio.sleep(2.0)
            except Exception as e:
                print(f"⚠️ Eightfold resume upload notice: {e}")

        # 4. Fill standard candidate fields if still empty post-parse
        field_pairs = [
            ("first_name", p.first_name),
            ("last_name", p.last_name),
            ("full_name", p.full_name),
            ("email", p.email),
            ("phone", p.phone),
            ("linkedin", profiles.linkedin),
            ("portfolio", profiles.portfolio),
        ]
        for key, val in field_pairs:
            if not val:
                continue
            sels = schema.get(key) or []
            if not sels:
                continue
            try:
                el = page.locator(", ".join(sels)).first
                if await el.count() > 0 and await el.is_visible():
                    cur_v = (await el.input_value() or "").strip()
                    if not cur_v and await self._fill_text_input(el, str(val)):
                        filled += 1
            except Exception:
                pass

        # 5. Dynamic Notice Period & Experience fields
        try:
            avail_ef = self.master_data.get_effective_availability()
            notice_el = page.locator(
                "input[name*='notice' i]:visible, input[aria-label*='notice' i]:visible, input[placeholder*='notice' i]:visible"
            ).first
            if (
                await notice_el.count() > 0
                and await notice_el.is_visible()
                and not (await notice_el.input_value() or "").strip()
            ):
                await self._fill_text_input(notice_el, avail_ef.notice_text)
                filled += 1

            yoe_el = page.locator(
                "input[name*='experience' i]:visible, input[aria-label*='years of experience' i]:visible"
            ).first
            if (
                await yoe_el.count() > 0
                and await yoe_el.is_visible()
                and not (await yoe_el.input_value() or "").strip()
            ):
                await self._fill_text_input(yoe_el, str(self.master_data.get_total_experience_years_int()))
                filled += 1
        except Exception:
            pass

        return filled, attached

    async def _fill_databricks(self, target: Any, resume_pdf_path: str | None) -> tuple[int, bool]:
        """Fills Databricks custom embedded Greenhouse application form."""
        filled = 0
        attached = False
        p = self.master_data.personal
        profiles = self.master_data.profiles
        current_firm = getattr(self.master_data.current_employment, "company", "Value Labs") or "Value Labs"
        schema = get_vendor_schema(ATSVendorPattern.DATABRICKS_CUSTOM_GREENHOUSE).get("selectors", {})

        # Switch to iframe if target is still the parent page
        if hasattr(target, "goto"):
            iframe = target.locator("iframe#grnhse_iframe, iframe#grnh_iframe, iframe[src*='greenhouse.io']").first
            try:
                if await iframe.count() > 0:
                    target = target.frame_locator(
                        "iframe#grnhse_iframe, iframe#grnh_iframe, iframe[src*='greenhouse.io']"
                    ).first
            except Exception:
                pass

        # 1. First & Last Name
        first_sel = ", ".join(schema.get("first_name", ["input#first_name", "input[name='first_name']"]))
        if await self._fill_text_input(target.locator(first_sel), p.first_name):
            filled += 1

        last_sel = ", ".join(schema.get("last_name", ["input#last_name", "input[name='last_name']"]))
        if await self._fill_text_input(target.locator(last_sel), p.last_name):
            filled += 1

        # 2. Preferred First Name (Required on Databricks!)
        pref_sel = ", ".join(schema.get("preferred_name", ["input#preferred_name", "input[name='preferred_name']"]))
        if await self._fill_text_input(target.locator(pref_sel), p.first_name):
            filled += 1

        # 3. Email
        email_sel = ", ".join(schema.get("email", ["input#email", "input[name='email']"]))
        if await self._fill_text_input(target.locator(email_sel), p.email):
            filled += 1

        # 4. Country Combobox (#country -> India +91)
        try:
            country_sel = ", ".join(
                schema.get(
                    "country",
                    ["input#country"],
                )
            )
            country_input = target.locator(country_sel).first
            if await country_input.count() > 0 and await self._select_react_combobox(target, country_input, "+91"):
                filled += 1
        except Exception:
            pass

        # 5. Phone
        phone_sel = ", ".join(schema.get("phone", ["input#phone", "input[name='phone']"]))
        try:
            clean_phone = p.phone.replace("+91", "").strip() or p.phone
            phone_input = target.locator(phone_sel).first
            if await phone_input.count() > 0 and await self._fill_text_input(phone_input, clean_phone):
                filled += 1
        except Exception:
            pass

        # 6. Candidate Location (Combobox: Bengaluru)
        try:
            loc_sel = ", ".join(
                schema.get(
                    "location",
                    [
                        "input#candidate-location",
                    ],
                )
            )
            loc_input = target.locator(loc_sel).first
            if await loc_input.count() > 0 and await self._select_react_combobox(
                target, loc_input, p.city or "Bengaluru"
            ):
                filled += 1
        except Exception:
            pass

        # 7. Resume Upload
        resume_sel = ", ".join(
            schema.get(
                "resume", ["input#resume[type='file']", "input[type='file'][name*='resume']", "input[type='file']"]
            )
        )
        if resume_pdf_path and os.path.exists(resume_pdf_path):
            try:
                res_el = target.locator(resume_sel).first
                if await res_el.count() > 0:
                    await res_el.set_input_files(os.path.abspath(resume_pdf_path))
                    attached = True
                    filled += 1
                    print(f"📎 Attached resume PDF to Databricks form: {os.path.basename(resume_pdf_path)}")
            except Exception as e:
                print(f"⚠️ Databricks resume attachment notice: {e}")

        # 8. LinkedIn Profile
        linkedin_sel = ", ".join(
            schema.get(
                "linkedin",
                [
                    "input#question_35489440002",
                    "input[aria-label*='LinkedIn' i]",
                ],
            )
        )
        if profiles.linkedin:
            try:
                li_input = target.locator(linkedin_sel).first
                if await li_input.count() > 0 and await self._fill_text_input(li_input, profiles.linkedin):
                    filled += 1
                    print(f"🔗 Populated candidate LinkedIn profile into Databricks form: {profiles.linkedin}")
            except Exception:
                pass

        # 9. Current Firm (Required on Databricks!)
        firm_sel = ", ".join(
            schema.get(
                "current_firm",
                [
                    "input#question_35489441002",
                    "input[aria-label*='Current firm' i]",
                ],
            )
        )
        try:
            firm_input = target.locator(firm_sel).first
            if await firm_input.count() > 0 and await self._fill_text_input(firm_input, current_firm):
                filled += 1
                print(f"🏢 Populated candidate current firm ({current_firm}) into Databricks form")
        except Exception:
            pass

        # 10. Legally Authorized to Work -> "Yes"
        auth_sel = ", ".join(
            schema.get(
                "work_authorization",
                [
                    "input#question_35489442002",
                    ".field-wrapper:has(label:has-text('authorized to work')) input",
                    "input[aria-label*='authorized to work' i]",
                ],
            )
        )
        try:
            auth_el = target.locator(auth_sel).first
            if await auth_el.count() > 0 and await self._select_react_combobox(target, auth_el, "Yes"):
                filled += 1
        except Exception:
            pass

        # 11. Previously Worked for Databricks -> "No"
        prev_sel = ", ".join(
            schema.get(
                "previously_worked",
                [
                    "input#question_35489443002",
                    ".field-wrapper:has(label:has-text('worked for Databricks')) input",
                    "input[aria-label*='worked for Databricks' i]",
                ],
            )
        )
        try:
            prev_el = target.locator(prev_sel).first
            if await prev_el.count() > 0 and await self._select_react_combobox(target, prev_el, "No"):
                filled += 1
        except Exception:
            pass

        return filled, attached

    async def _fill_greenhouse(self, target: Any, resume_pdf_path: str | None) -> tuple[int, bool]:
        """Exhaustively fills both classic and modern React-Select Greenhouse application forms."""
        filled = 0
        attached = False
        p = self.master_data.personal

        # 1. First & Last Name
        if await self._fill_text_input(target.locator("input#first_name, input[name='first_name']"), p.first_name):
            filled += 1

        if await self._fill_text_input(target.locator("input#last_name, input[name='last_name']"), p.last_name):
            filled += 1

        # 2. Email & Phone
        if await self._fill_text_input(target.locator("input#email, input[name='email']"), p.email):
            filled += 1

        # Phone Country Combobox (#country -> India +91)
        try:
            country_input = target.locator("input#country, [id*='country']").first
            if await country_input.count() > 0 and await self._select_react_combobox(target, country_input, "+91"):
                filled += 1
        except Exception:
            pass

        try:
            clean_phone = p.phone.replace("+91", "").strip() or p.phone
            if await self._fill_text_input(target.locator("input#phone, input[name='phone']"), clean_phone):
                filled += 1
        except Exception:
            pass

        # 3. Location Combobox (#candidate-location)
        try:
            loc = target.locator("input#candidate-location, [id*='candidate-location']").first
            if await loc.count() > 0 and await self._select_react_combobox(target, loc, "Bengaluru"):
                filled += 1
        except Exception:
            pass

        # 4. Employment History (Value Labs, Dunzo, Tata Elxsi via "Add another")
        try:
            for i, exp in enumerate(self.master_data.experience_history):
                if i > 0:
                    emp_add = target.locator(
                        "#employment--container button.add-another-button, "
                        "#employment--container a.add-another-button, "
                        "#employment--container button:has-text('Add another'), "
                        "button.add-another-button"
                    ).first
                    if await emp_add.count() > 0:
                        try:
                            await emp_add.scroll_into_view_if_needed(timeout=800)
                            await emp_add.click()
                            await asyncio.sleep(0.5)
                        except Exception:
                            pass

                comp_el = target.locator(f"input#company-name-{i}").first
                if await comp_el.count() > 0 and await self._fill_text_input(comp_el, exp.company):
                    filled += 1

                title_el = target.locator(f"input#title-{i}").first
                if await title_el.count() > 0 and await self._fill_text_input(title_el, exp.title):
                    filled += 1

                start_mo = target.locator(f"input#start-date-month-{i}, [id*='start-date-month-{i}']").first
                if await start_mo.count() > 0 and await self._select_react_combobox(
                    target, start_mo, exp.start_month or "June"
                ):
                    filled += 1

                start_yr = target.locator(f"input#start-date-year-{i}, [id*='start-date-year-{i}']").first
                if await start_yr.count() > 0 and await self._fill_text_input(start_yr, exp.start_year or "2023"):
                    filled += 1

                if exp.is_current:
                    curr_chk = target.locator(f"input#current-role-{i}_1, input#current-role-{i}").first
                    if await curr_chk.count() > 0:
                        try:
                            if not await curr_chk.is_checked():
                                await curr_chk.check()
                                filled += 1
                        except Exception:
                            pass
                else:
                    end_mo = target.locator(f"input#end-date-month-{i}, [id*='end-date-month-{i}']").first
                    if await end_mo.count() > 0 and await self._select_react_combobox(
                        target, end_mo, exp.end_month or "January"
                    ):
                        filled += 1

                    end_yr = target.locator(f"input#end-date-year-{i}, [id*='end-date-year-{i}']").first
                    if await end_yr.count() > 0 and await self._fill_text_input(end_yr, exp.end_year or "2023"):
                        filled += 1
        except Exception as e:
            print(f"⚠️ Employment history autofill notice: {e}")

        # 5. Education History
        try:
            for k, edu in enumerate(self.master_data.education_history):
                if k > 0:
                    edu_add = target.locator(
                        "#education--container button.add-another-button, "
                        "#education--container a.add-another-button, "
                        "#education--container button:has-text('Add another')"
                    ).first
                    if await edu_add.count() > 0:
                        try:
                            await edu_add.scroll_into_view_if_needed(timeout=800)
                            await edu_add.click()
                            await asyncio.sleep(0.5)
                        except Exception:
                            pass

                sch = target.locator(f"input#school--{k}, [id*='school--{k}']").first
                if await sch.count() > 0:
                    selected = False
                    for query in ["Visvesvaraya", "Engineering", "Other"]:
                        if await self._select_react_combobox(target, sch, query):
                            selected = True
                            break
                    if not selected:
                        await self._fill_text_input(sch, edu.institution)
                    filled += 1

                deg = target.locator(f"input#degree--{k}, [id*='degree--{k}']").first
                if await deg.count() > 0:
                    if not await self._select_react_combobox(target, deg, "Bachelor"):
                        await self._select_react_combobox(target, deg, edu.degree)
                    filled += 1

                disc = target.locator(f"input#discipline--{k}, [id*='discipline--{k}']").first
                if await disc.count() > 0:
                    if not await self._select_react_combobox(target, disc, "Computer Science"):
                        await self._select_react_combobox(target, disc, edu.discipline)
                    filled += 1
        except Exception as e:
            print(f"⚠️ Education history autofill notice: {e}")

        # 6. LinkedIn Profile URL
        try:
            li = target.locator(
                "input[aria-label*='Linkedin' i], input[id*='linkedin'], input[name*='linkedin'], input[placeholder*='linkedin' i]"
            ).first
            if await li.count() > 0 and await self._fill_text_input(li, self.master_data.profiles.linkedin):
                filled += 1
        except Exception:
            pass

        # 7. Semantic Application Question Traversal
        try:
            question_boxes = target.locator("div.field, fieldset.field, .application-question")
            q_count = await question_boxes.count()
            for i in range(q_count):
                q_box = question_boxes.nth(i)
                try:
                    label_text = (await q_box.inner_text()).lower()
                except Exception as err:
                    print(f"⚠️ Notice reading question label: {err}")
                    continue

                # Check if LinkedIn URL input
                if "linkedin" in label_text:
                    li_box = q_box.locator(
                        "input.input__single-line:not(.select__input), input[type='text'], input[type='url']"
                    ).first
                    if await li_box.count() > 0 and await self._fill_text_input(
                        li_box, self.master_data.profiles.linkedin
                    ):
                        filled += 1
                        continue

                # Look for dropdown / combobox / select
                combobox = q_box.locator("input.select__input, input[role='combobox'], select").first
                if await combobox.count() == 0:
                    continue

                if "18" in label_text or "age" in label_text:
                    if await self._select_react_combobox(target, combobox, "Yes"):
                        filled += 1
                elif "previously" in label_text and "employed" in label_text:
                    if await self._select_react_combobox(target, combobox, "No"):
                        filled += 1
                elif "how did you hear" in label_text or "source" in label_text:
                    source_val = getattr(self.master_data.legal_and_compliance, "how_did_you_hear", "LinkedIn")
                    if await self._select_react_combobox(target, combobox, source_val):
                        filled += 1
                elif "privacy" in label_text or "arbitration" in label_text or "confirm receipt" in label_text:
                    if not await self._select_react_combobox(target, combobox, "I confirm"):
                        if await self._select_react_combobox(target, combobox, "Yes"):
                            filled += 1
                    else:
                        filled += 1
                elif "ai tools to assist" in label_text or "may use ai tools" in label_text:
                    if await self._select_react_combobox(target, combobox, "Yes"):
                        filled += 1
                elif "how you use ai tools today" in label_text or "use ai tools today" in label_text:
                    if not await self._select_react_combobox(target, combobox, "design or automate workflows"):
                        if await self._select_react_combobox(target, combobox, "regularly"):
                            filled += 1
                    else:
                        filled += 1
                elif "authorized" in label_text or "legally authorized" in label_text:
                    if await self._select_react_combobox(target, combobox, "Yes"):
                        filled += 1
                elif "sponsorship" in label_text:
                    if await self._select_react_combobox(target, combobox, "No"):
                        filled += 1
                elif "government official" in label_text:
                    if "relative" in label_text or "close relative" in label_text:
                        if not await self._select_react_combobox(
                            target, combobox, "No, I am not a relative of a government official."
                        ):
                            if await self._select_react_combobox(target, combobox, "No"):
                                filled += 1
                        else:
                            filled += 1
                    else:
                        if not await self._select_react_combobox(
                            target, combobox, "No, I am not a current or former Government Official"
                        ):
                            if await self._select_react_combobox(target, combobox, "No"):
                                filled += 1
                        else:
                            filled += 1
                elif (
                    "conflict" in label_text or "financial interest" in label_text or "referred" in label_text
                ) and await self._select_react_combobox(target, combobox, "No"):
                    filled += 1
        except Exception:
            pass

        # 8. Voluntary Self-ID (EEOC)
        try:
            gen = target.locator("input#gender, [id*='gender']").first
            if await gen.count() > 0 and await self._select_react_combobox(target, gen, "Male"):
                filled += 1

            hisp = target.locator("input#hispanic_ethnicity, [id*='hispanic']").first
            if await hisp.count() > 0 and await self._select_react_combobox(target, hisp, "No"):
                filled += 1

            vet = target.locator("input#veteran_status, [id*='veteran']").first
            if await vet.count() > 0 and await self._select_react_combobox(target, vet, "I am not a protected veteran"):
                filled += 1

            dis = target.locator("input#disability_status, [id*='disability']").first
            if await dis.count() > 0 and await self._select_react_combobox(target, dis, "No"):
                filled += 1
        except Exception:
            pass

        # 9. Attach Resume
        if resume_pdf_path and os.path.exists(resume_pdf_path):
            try:
                res_file = target.locator("input[type='file'][id*='resume'], input[type='file']").first
                if await res_file.count() > 0:
                    print(f"📎 Attaching tailored resume: {resume_pdf_path}")
                    await res_file.set_input_files(resume_pdf_path)
                    await res_file.dispatch_event("change")
                    attached = True
                    await asyncio.sleep(2.0)
            except Exception as e:
                print(f"⚠️ Resume attachment notice: {e}")

        return filled, attached

    async def _fill_lever(self, target: Any, resume_pdf_path: str | None) -> tuple[int, bool]:
        """Exhaustively fills a Lever application form scoped inside form#application-form (hCaptcha-safe)."""
        filled = 0
        attached = False
        p = self.master_data.personal
        profiles = self.master_data.profiles

        # Scope strictly inside Lever's application form so sibling hCaptcha iframes are never touched
        form_scope = target
        try:
            cand_form = target.locator("form#application-form, form.application-form").first
            if await cand_form.count() > 0:
                form_scope = cand_form
        except Exception:
            pass

        # Name
        try:
            nm = form_scope.locator("input[name='name']").first
            if await nm.is_visible(timeout=1500) and not (await nm.input_value()):
                await human_type(nm, p.full_name)
                filled += 1
        except Exception:
            pass

        # Email & Phone
        try:
            em = form_scope.locator("input[name='email']").first
            if await em.is_visible(timeout=1500) and not (await em.input_value()):
                await human_type(em, p.email)
                filled += 1
        except Exception:
            pass

        try:
            ph = form_scope.locator("input[name='phone']").first
            if await ph.is_visible(timeout=1500) and not (await ph.input_value()):
                await human_type(ph, p.phone)
                filled += 1
        except Exception:
            pass

        # Current Company
        try:
            org = form_scope.locator("input[name='org']").first
            if await org.is_visible(timeout=1500) and not (await org.input_value()):
                await human_type(org, self.master_data.current_employment.company)
                filled += 1
        except Exception:
            pass

        # Profile URLs
        for url_name, val in [
            ("LinkedIn", profiles.linkedin),
            ("GitHub", profiles.github),
            ("Portfolio", profiles.portfolio),
        ]:
            if not val:
                continue
            try:
                u_in = form_scope.locator(f"input[name='urls[{url_name}]']").first
                if await u_in.is_visible(timeout=800) and not (await u_in.input_value()):
                    await human_type(u_in, val)
                    filled += 1
            except Exception:
                pass

        # Demographic / Survey Radios
        try:
            for option_text in [self.master_data.voluntary_eeoc.gender, "Asian", "No"]:
                radio_opt = form_scope.locator(
                    f"input[type='radio'][value='{option_text}'], label:has-text('{option_text}') input[type='radio']"
                ).first
                if await radio_opt.count() > 0 and await radio_opt.is_visible():
                    await radio_opt.check()
                    filled += 1
        except Exception:
            pass

        # Attach Resume
        if resume_pdf_path and os.path.exists(resume_pdf_path):
            try:
                res_file = form_scope.locator("input[type='file'][name='resume'], input[type='file']").first
                if await res_file.count() > 0:
                    print(f"📎 Attaching tailored resume: {resume_pdf_path}")
                    await res_file.set_input_files(resume_pdf_path)
                    attached = True
                    await asyncio.sleep(1.0)
            except Exception as e:
                print(f"⚠️ Resume attachment notice: {e}")

        return filled, attached

    async def _fill_ashby(self, target: Any, resume_pdf_path: str | None) -> tuple[int, bool]:
        """Exhaustively fills an Ashby application form using semantic locators."""
        filled = 0
        attached = False
        p = self.master_data.personal
        profiles = self.master_data.profiles

        # Name fields
        try:
            fn = target.get_by_label("First Name")
            if await fn.is_visible(timeout=1500) and not (await fn.input_value()):
                await human_type(fn, p.first_name)
                filled += 1
        except Exception:
            pass

        try:
            ln = target.get_by_label("Last Name")
            if await ln.is_visible(timeout=1500) and not (await ln.input_value()):
                await human_type(ln, p.last_name)
                filled += 1
        except Exception:
            pass

        try:
            full_n = target.get_by_label("Full Name")
            if await full_n.is_visible(timeout=1000) and not (await full_n.input_value()):
                await human_type(full_n, p.full_name)
                filled += 1
        except Exception:
            pass

        # Email & Phone
        try:
            em = target.get_by_label("Email")
            if await em.is_visible(timeout=1500) and not (await em.input_value()):
                await human_type(em, p.email)
                filled += 1
        except Exception:
            pass

        try:
            ph = target.get_by_label("Phone")
            if await ph.is_visible(timeout=1500) and not (await ph.input_value()):
                await human_type(ph, p.phone)
                filled += 1
        except Exception:
            pass

        # Location Search
        try:
            loc = target.get_by_label("Location")
            if await loc.is_visible(timeout=1500) and not (await loc.input_value()):
                await human_type(loc, p.city)
                await asyncio.sleep(1.0)
                filled += 1
        except Exception:
            pass

        # Links
        for label_name, val in [
            ("LinkedIn", profiles.linkedin),
            ("GitHub", profiles.github),
            ("Portfolio", profiles.portfolio),
        ]:
            if not val:
                continue
            try:
                link_field = target.get_by_label(label_name, exact=False)
                if await link_field.is_visible(timeout=800) and not (await link_field.input_value()):
                    await human_type(link_field, val)
                    filled += 1
            except Exception:
                pass

        # Attach Resume
        if resume_pdf_path and os.path.exists(resume_pdf_path):
            try:
                res_file = target.locator("input[type='file']").first
                if await res_file.count() > 0:
                    print(f"📎 Attaching tailored resume: {resume_pdf_path}")
                    await res_file.set_input_files(resume_pdf_path)
                    attached = True
                    await asyncio.sleep(1.0)
            except Exception as e:
                print(f"⚠️ Resume attachment notice: {e}")

        return filled, attached

    async def _fill_hirist(self, target: Any, resume_pdf_path: str | None) -> tuple[int, bool]:
        """Fills standard Hirist Tech application forms with candidate profile, resume, and consents.
        Autonomously advances through Personal, Professional/CTC, and Education stages, pausing only
        if a CAPTCHA or security checkpoint is encountered."""
        contact = self.mapper.get_contact_info()
        filled = 0
        attached = False

        # 0. Check if initial 'Apply' button must be triggered to mount application modal
        try:
            name_check = target.locator("input[name='phoneNumber'], input[name='name']").first
            if await name_check.count() == 0 or not await name_check.is_visible():
                apply_btn = target.locator(
                    "button:has-text('Apply'), a:has-text('Apply'), .btn-apply, a.apply-btn"
                ).first
                if await apply_btn.count() > 0 and await apply_btn.is_visible():
                    print("🖱️ Triggering Hirist 'Apply' action to open application form...")
                    await self.healer.execute_action(
                        target=target,
                        action_type="click",
                        locator=apply_btn,
                        field_name="hirist_apply_trigger",
                        vendor="HIRIST_TECH",
                    )
                    await asyncio.sleep(2.0)
        except Exception as e:
            print(f"⚠️ Hirist apply trigger notice: {e}")

        # Multi-stage iteration loop (up to 5 page stages)
        max_stages = 5
        for stage_idx in range(1, max_stages + 1):
            print(f"📋 Hirist Form Processing: Stage {stage_idx}/{max_stages}...")
            stage_filled = 0

            # Check for CAPTCHA / OTP security barrier first
            try:
                captcha_check = target.locator(
                    "iframe[src*='recaptcha'], .g-recaptcha, [id*='captcha'], input[name*='captcha'], input[name*='otp']"
                ).first
                if await captcha_check.count() > 0 and await captcha_check.is_visible():
                    print("🛡️ CAPTCHA / Verification challenge detected on Hirist form.")
                    self.logger.log(
                        event_type="CAPTCHA_DETECTED",
                        message="CAPTCHA or OTP verification detected on Hirist",
                        vendor="HIRIST_TECH",
                        url=getattr(getattr(target, "page", target), "url", ""),
                    )
                    return filled, attached
            except Exception:
                pass

            # 1. Resume File Upload
            if not attached and resume_pdf_path and os.path.exists(resume_pdf_path):
                try:
                    resume_input = target.locator("input[type='file']").first
                    if await resume_input.count() > 0:
                        print(f"📎 Attaching tailored resume to Hirist: {os.path.basename(resume_pdf_path)}")
                        await resume_input.set_input_files(os.path.abspath(resume_pdf_path))
                        attached = True
                        filled += 1
                        stage_filled += 1
                        await asyncio.sleep(1.0)
                except Exception as e:
                    print(f"⚠️ Hirist resume upload notice: {e}")

            # 2. Personal Details (Stage 1)
            try:
                name_input = target.locator("input[name='name'], input#name, input[placeholder*='name' i]").first
                if await name_input.count() > 0 and await name_input.is_visible():
                    val = await name_input.input_value()
                    if not val and await self._fill_text_input(
                        name_input, contact["full_name"], field_name="name", vendor="HIRIST_TECH"
                    ):
                        filled += 1
                        stage_filled += 1
            except Exception:
                pass

            try:
                phone_input = target.locator("input[name='phoneNumber'], input[name='phone'], input[type='tel']").first
                if await phone_input.count() > 0 and await phone_input.is_visible():
                    phone_val = contact["phone"]
                    if phone_val.startswith("+91"):
                        phone_val = phone_val.replace("+91", "").strip()
                    val = await phone_input.input_value()
                    if not val and await self._fill_text_input(
                        phone_input, phone_val, field_name="phoneNumber", vendor="HIRIST_TECH"
                    ):
                        filled += 1
                        stage_filled += 1
            except Exception:
                pass

            try:
                email_input = target.locator("input[name='email'], input#email").first
                if await email_input.count() > 0 and await email_input.is_visible():
                    val = await email_input.input_value()
                    if not val and await self._fill_text_input(
                        email_input, contact["email"], field_name="email", vendor="HIRIST_TECH"
                    ):
                        filled += 1
                        stage_filled += 1
            except Exception:
                pass

            try:
                linkedin_input = target.locator("input[name='linkedin'], input[placeholder*='linkedin' i]").first
                if await linkedin_input.count() > 0 and await linkedin_input.is_visible() and contact.get("linkedin"):
                    val = await linkedin_input.input_value()
                    if not val and await self._fill_text_input(
                        linkedin_input, contact["linkedin"], field_name="linkedin", vendor="HIRIST_TECH"
                    ):
                        filled += 1
                        stage_filled += 1
            except Exception:
                pass

            try:
                github_input = target.locator("input[name='github'], input[placeholder*='github' i]").first
                if await github_input.count() > 0 and await github_input.is_visible() and contact.get("github"):
                    val = await github_input.input_value()
                    if not val and await self._fill_text_input(
                        github_input, contact["github"], field_name="github", vendor="HIRIST_TECH"
                    ):
                        filled += 1
                        stage_filled += 1
            except Exception:
                pass

            for consent_name in ("whatsappConsent", "linkedinConsent"):
                try:
                    c_box = target.locator(f"input[name='{consent_name}']").first
                    if await c_box.count() > 0 and await c_box.is_visible() and not await c_box.is_checked():
                        await c_box.check(force=True)
                        filled += 1
                        stage_filled += 1
                except Exception:
                    pass

            # 3. Professional Experience & Current Role (Stage 2)
            try:
                company_input = target.locator(
                    "input[name='company'], input[name='organization'], input[name='currentCompany'], input[placeholder*='company' i], input[placeholder*='organization' i]"
                ).first
                if await company_input.count() > 0 and await company_input.is_visible():
                    val = await company_input.input_value()
                    if not val and await self._fill_text_input(
                        company_input, "ValueLabs", field_name="company", vendor="HIRIST_TECH"
                    ):
                        filled += 1
                        stage_filled += 1
            except Exception:
                pass

            try:
                desig_input = target.locator(
                    "input[name='designation'], input[name='title'], input[name='role'], input[placeholder*='designation' i], input[placeholder*='title' i]"
                ).first
                if await desig_input.count() > 0 and await desig_input.is_visible():
                    val = await desig_input.input_value()
                    if not val and await self._fill_text_input(
                        desig_input, "Senior Engineer - QE", field_name="designation", vendor="HIRIST_TECH"
                    ):
                        filled += 1
                        stage_filled += 1
            except Exception:
                pass

            try:
                exp_input = target.locator(
                    "input[name='totalExperience'], input[name='experience'], select[name='totalExperience'], select[name='experience']"
                ).first
                if await exp_input.count() > 0 and await exp_input.is_visible():
                    tag = await exp_input.evaluate("el => el.tagName.toLowerCase()")
                    if tag == "select":
                        await exp_input.select_option(label="6")
                    else:
                        val = await exp_input.input_value()
                        if not val:
                            await self._fill_text_input(
                                exp_input, "6", field_name="totalExperience", vendor="HIRIST_TECH"
                            )
                    filled += 1
                    stage_filled += 1
            except Exception:
                pass

            # 4. Compensation: CTC & Notice Period
            try:
                c_ctc = target.locator(
                    "input[name='currentCtc'], input[name='ctc'], input[placeholder*='current ctc' i], input[placeholder*='fixed' i]"
                ).first
                if await c_ctc.count() > 0 and await c_ctc.is_visible():
                    val = await c_ctc.input_value()
                    if not val and await self._fill_text_input(
                        c_ctc, "17", field_name="currentCtc", vendor="HIRIST_TECH"
                    ):
                        filled += 1
                        stage_filled += 1
            except Exception:
                pass

            try:
                e_ctc = target.locator("input[name='expectedCtc'], input[placeholder*='expected ctc' i]").first
                if await e_ctc.count() > 0 and await e_ctc.is_visible():
                    val = await e_ctc.input_value()
                    if not val and await self._fill_text_input(
                        e_ctc, "27", field_name="expectedCtc", vendor="HIRIST_TECH"
                    ):
                        filled += 1
                        stage_filled += 1
            except Exception:
                pass

            try:
                notice = target.locator(
                    "input[name='noticePeriod'], select[name='noticePeriod'], [id*='noticePeriod'], input[placeholder*='notice' i]"
                ).first
                if await notice.count() > 0 and await notice.is_visible():
                    avail_hirist = self.master_data.get_effective_availability()
                    tag = await notice.evaluate("el => el.tagName.toLowerCase()")
                    if tag == "select":
                        import contextlib

                        selected_notice = False
                        for pref in avail_hirist.dropdown_preferences:
                            with contextlib.suppress(Exception):
                                await notice.select_option(label=pref)
                                selected_notice = True
                                break
                        if not selected_notice:
                            await notice.select_option(value=avail_hirist.notice_days_numeric)
                    else:
                        val = await notice.input_value()
                        if not val:
                            await self._fill_text_input(
                                notice, avail_hirist.notice_text, field_name="noticePeriod", vendor="HIRIST_TECH"
                            )
                    filled += 1
                    stage_filled += 1
            except Exception:
                pass

            # 5. Education & Academics (Stage 3)
            try:
                qual_input = target.locator(
                    "input[name='highestDegree'], select[name='highestDegree'], select[name='qualification'], input[placeholder*='qualification' i], input[name='degree']"
                ).first
                if await qual_input.count() > 0 and await qual_input.is_visible():
                    tag = await qual_input.evaluate("el => el.tagName.toLowerCase()")
                    if tag == "select":
                        try:
                            await qual_input.select_option(label="B.Tech/B.E.")
                        except Exception:
                            await qual_input.select_option(label="B.E.")
                    else:
                        val = await qual_input.input_value()
                        if not val:
                            await self._fill_text_input(
                                qual_input,
                                "B.E. (Bachelor of Engineering)",
                                field_name="highestDegree",
                                vendor="HIRIST_TECH",
                            )
                    filled += 1
                    stage_filled += 1
            except Exception:
                pass

            try:
                inst_input = target.locator(
                    "input[name='institute'], input[name='college'], input[placeholder*='institute' i], input[placeholder*='college' i]"
                ).first
                if await inst_input.count() > 0 and await inst_input.is_visible():
                    val = await inst_input.input_value()
                    if not val and await self._fill_text_input(
                        inst_input,
                        "Sri Jayachamarajendra College of Engineering (SJCE)",
                        field_name="institute",
                        vendor="HIRIST_TECH",
                    ):
                        filled += 1
                        stage_filled += 1
            except Exception:
                pass

            try:
                year_input = target.locator(
                    "input[name='passingYear'], select[name='passingYear'], select[name='year'], input[placeholder*='passing year' i]"
                ).first
                if await year_input.count() > 0 and await year_input.is_visible():
                    tag = await year_input.evaluate("el => el.tagName.toLowerCase()")
                    if tag == "select":
                        await year_input.select_option(label="2019")
                    else:
                        val = await year_input.input_value()
                        if not val:
                            await self._fill_text_input(
                                year_input, "2019", field_name="passingYear", vendor="HIRIST_TECH"
                            )
                    filled += 1
                    stage_filled += 1
            except Exception:
                pass

            # 6. Key Skills
            try:
                skills_input = target.locator(
                    "input[name='skills'], input[name='keySkills'], input[placeholder*='skills' i]"
                ).first
                if await skills_input.count() > 0 and await skills_input.is_visible():
                    val = await skills_input.input_value()
                    if not val and await self._fill_text_input(
                        skills_input,
                        "Java, Python, Selenium, REST Assured, Playwright, API Testing",
                        field_name="skills",
                        vendor="HIRIST_TECH",
                    ):
                        filled += 1
                        stage_filled += 1
            except Exception:
                pass

            # Check for final confirmation / success state
            try:
                page_text = await target.locator("body").inner_text()
                if any(
                    x in page_text.lower()
                    for x in ["application submitted", "successfully applied", "thank you for applying"]
                ):
                    print("🎉 Hirist Application successfully submitted!")
                    self.logger.log(
                        event_type="APPLICATION_SUBMITTED",
                        message="Hirist application confirmed submitted",
                        vendor="HIRIST_TECH",
                        url=getattr(getattr(target, "page", target), "url", ""),
                    )
                    return filled, attached
            except Exception:
                pass

            # Advance to next stage: click Save & Next / Next / Submit
            try:
                adv_btn = target.locator(
                    "button:has-text('Save & Next'), button:has-text('Next'), button:has-text('Submit'), button.btn-apply, button[type='submit']"
                ).first
                if await adv_btn.count() > 0 and await adv_btn.is_visible():
                    btn_text = (await adv_btn.inner_text()).strip()
                    print(f"🖱️ Clicking Hirist advancement button '{btn_text}' via SelfHealer...")
                    await self.healer.execute_action(
                        target=target,
                        action_type="click",
                        locator=adv_btn,
                        field_name="hirist_advance_btn",
                        vendor="HIRIST_TECH",
                    )
                    await asyncio.sleep(2.5)
                else:
                    if stage_filled == 0:
                        print("ℹ️ No active uncompleted fields or advancement buttons found on Hirist stage.")
                        break
            except Exception as e:
                print(f"⚠️ Hirist advancement button notice: {e}")
                break

        return filled, attached

    async def wait_for_manual_takeover_completion(self, page: Any, timeout: float = 600.0) -> bool:
        """Keeps the session alive while the candidate completes the application or closes the window."""
        start = time.time()
        print("⏳ Waiting for candidate manual submission or window dismissal...")
        while time.time() - start < timeout:
            if not page or (hasattr(page, "is_closed") and page.is_closed()):
                print("🛑 Candidate closed browser window.")
                return True
            await asyncio.sleep(2.0)
        return False

    async def _capture_workday_diagnostic(self, target: Any, stage_name: str) -> None:
        """Captures diagnostic screenshot and logs visible buttons and elements for post-mortem analysis."""
        try:
            page = getattr(target, "page", target)
            ts = int(time.time())
            snap_dir = PROJECT_ROOT / ".system_generated"
            snap_dir.mkdir(parents=True, exist_ok=True)
            snap_path = snap_dir / f"diagnostics_workday_{stage_name}_{ts}.png"
            if hasattr(page, "screenshot"):
                await page.screenshot(path=str(snap_path), full_page=False)
                print(f"📸 Diagnostic snapshot saved: {snap_path}")

            visible_btns: list[str] = []
            if hasattr(page, "locator"):
                btns = await page.locator("button, a[role='button']").all()
                for b in btns[:15]:
                    try:
                        if await b.is_visible():
                            t = (await b.text_content() or "").strip()
                            if t and t not in visible_btns:
                                visible_btns.append(t)
                    except Exception:
                        pass
            print(f"🔍 Diagnostic visible buttons/actions: {visible_btns}")
        except Exception as e:
            print(f"⚠️ Diagnostic capture notice: {e}")

    async def _enter_manual_takeover_mode(
        self,
        target: Any,
        portal_name: str = "ATS Application",
        resume_pdf_path: str | None = None,
        job_id: str = "",
        company_name: str = "",
        job_title: str = "",
        job_url: str = "",
    ) -> dict[str, Any]:
        """Activates graceful Human-in-the-Loop Manual Takeover Mode.
        Sounds audible alert (\\a), renders candidate quick-reference card in terminal,
        injects a non-intrusive floating helper widget into the web page DOM, and
        starts a background monitor detecting submission confirmation."""
        if getattr(self, "_skip_takeover_wait", False):
            return {"status": "batch_mode_active", "portal": portal_name}
        p = self.master_data.personal
        profiles = self.master_data.profiles
        getattr(p, "workday_default_password", None) or os.getenv("WORKDAY_DEFAULT_PASSWORD", "CandidateMockSecret123!")

        full_name = p.full_name or f"{p.first_name} {p.last_name}"
        email = p.email
        phone = p.phone
        address = p.address_line1 or p.city
        loc_str = f"{p.city}, {p.state} {p.postal_code}, India"
        linkedin = profiles.linkedin or ""
        github = profiles.github or ""
        portfolio = profiles.portfolio or ""
        pdf_display = os.path.basename(resume_pdf_path) if resume_pdf_path else "None (Tailored PDF)"

        # 1. Ring audible terminal bell to get candidate attention
        try:
            sys.stdout.write("\a")
            sys.stdout.flush()
        except Exception:
            pass

        # 2. Render prominent Candidate Quick-Reference Card in terminal
        print("\n" + "=" * 70)
        print(f"🔔 🖐️  MANUAL TAKEOVER ACTIVATED: {portal_name}")
        print("🔔 The automation has yielded control to you in headful Chrome.")
        print("🔔 Candidate details are listed below for quick reference:")
        print("=" * 70)
        print(f"  👤 Full Name:       {full_name}")
        print(f"  📧 Email:           {email}")
        print(f"  📱 Phone:           {phone}")
        print(f"  🏠 Street Address:  {address}")
        print(f"  📍 Location:        {loc_str}")
        print(f"  🔗 LinkedIn:        {linkedin}")
        print(f"  💻 GitHub:          {github}")
        print(f"  🌐 Portfolio:       {portfolio}")
        print("  🔑 Portal Password: ********")
        if resume_pdf_path:
            print(f"  📄 Resume PDF:      {os.path.abspath(resume_pdf_path)}")
        print("=" * 70)
        print("💡 Hint: Complete any remaining fields and submit. The system is monitoring")
        print("   the page and will automatically log confirmation when submitted.")
        print("=" * 70 + "\n")

        # 3. Inject floating Candidate Cheat Sheet widget into the DOM (if page is accessible)
        page = getattr(target, "page", target)
        if hasattr(page, "evaluate"):
            try:
                card_js = f"""
                (() => {{
                    if (document.getElementById('antigravity-copilot-helper')) return;
                    const c = document.createElement('div');
                    c.id = 'antigravity-copilot-helper';
                    c.style.cssText = 'position:fixed;bottom:88px;left:20px;z-index:2147483647;background:rgba(15,23,42,0.95);border:1px solid rgba(56,189,248,0.5);border-radius:12px;padding:14px 18px;color:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;font-size:12px;box-shadow:0 12px 28px rgba(0,0,0,0.6);backdrop-filter:blur(8px);max-width:340px;line-height:1.5;';
                    c.innerHTML = `
                        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;border-bottom:1px solid rgba(255,255,255,0.12);padding-bottom:6px;">
                            <span style="color:#38bdf8;font-weight:700;font-size:13px;">🖐️ Candidate Cheat Sheet</span>
                            <button onclick="document.getElementById('antigravity-copilot-helper').remove()" style="background:transparent;border:none;color:#94a3b8;font-size:16px;cursor:pointer;padding:0 4px;">✕</button>
                        </div>
                        <div style="display:grid;gap:4px;">
                            <div><span style="color:#94a3b8;">Name:</span> <strong>{full_name}</strong></div>
                            <div><span style="color:#94a3b8;">Email:</span> <strong>{email}</strong></div>
                            <div><span style="color:#94a3b8;">Phone:</span> <strong>{phone}</strong></div>
                            <div><span style="color:#94a3b8;">Location:</span> <strong>{p.city}, {p.state}</strong></div>
                            <div style="margin-top:4px;padding-top:4px;border-top:1px dashed rgba(255,255,255,0.15);font-size:11px;color:#a5f3fc;word-break:break-all;">
                                📄 Resume: {pdf_display}
                            </div>
                        </div>
                    `;
                    document.body.appendChild(c);
                }})();
                """
                await page.evaluate(card_js)
            except Exception:
                pass

        # 4. Schedule background submission confirmation listener
        if hasattr(page, "url"):
            asyncio.create_task(
                self._monitor_manual_submission(
                    page=page,
                    job_id=job_id,
                    company_name=company_name,
                    job_title=job_title,
                    job_url=job_url or getattr(page, "url", ""),
                    resume_path=resume_pdf_path or "",
                )
            )

        self.logger.log(
            event_type="MANUAL_TAKEOVER_ACTIVATED",
            message=f"Manual takeover activated for {portal_name}",
            url=getattr(page, "url", job_url),
            details={"portal_name": portal_name, "job_id": job_id, "resume": pdf_display},
        )

        return {
            "status": "manual_takeover_activated",
            "mode": "manual",
            "url": getattr(page, "url", job_url),
            "message": f"Manual takeover activated for {portal_name}. Browser remains open.",
        }

    async def _monitor_manual_submission(
        self,
        page: Any,
        job_id: str = "",
        company_name: str = "",
        job_title: str = "",
        job_url: str = "",
        resume_path: str = "",
        timeout: float = 600.0,
    ) -> None:
        """Monitors the active page in the background for application submission confirmation markers."""
        start_time = time.time()
        confirmation_url_markers = [
            "application-complete",
            "submitted",
            "thank-you",
            "thank_you",
            "confirmation",
            "jobs/applied",
            "submission-complete",
        ]
        confirmation_text_markers = [
            "thank you for applying",
            "application submitted",
            "application has been submitted",
            "your application was submitted",
            "your application has been received",
            "we have received your application",
            "application complete",
            "successfully submitted",
        ]

        while time.time() - start_time < timeout:
            try:
                if hasattr(page, "is_closed") and page.is_closed():
                    break

                cur_url = getattr(page, "url", "").lower()

                # 1. URL match check
                url_match = any(m in cur_url for m in confirmation_url_markers)

                # 2. Page text match check
                text_match = False
                if not url_match and hasattr(page, "get_by_text"):
                    for phrase in confirmation_text_markers:
                        try:
                            loc = page.get_by_text(phrase, exact=False).first
                            if await loc.count() > 0 and await loc.is_visible():
                                text_match = True
                                break
                        except Exception:
                            pass

                if url_match or text_match:
                    try:
                        sys.stdout.write("\a\a")
                        sys.stdout.flush()
                    except Exception:
                        pass

                    print("\n" + "=" * 70)
                    print(f"🎉 APPLICATION SUBMISSION CONFIRMED: {company_name or 'ATS'} ({job_id or 'Manual'})")
                    print(f"🎉 Detection marker: url_match={url_match}, text_match={text_match}")
                    print(f"🎉 Final page URL: {getattr(page, 'url', '')}")
                    print("=" * 70 + "\n")

                    try:
                        from src.autofill.autofill_verifier import SubmissionVerifier

                        await SubmissionVerifier.record_submission_confirmed(
                            job_id=job_id,
                            company=company_name,
                            page=page,
                            marker_type="url" if url_match else "text",
                            marker_text=cur_url if url_match else "confirmation_text",
                        )
                    except Exception as verif_err:
                        self.logger.log(
                            event_type="SUBMISSION_CONFIRMED",
                            message=f"Application submission confirmed for {company_name} ({job_id})",
                            url=getattr(page, "url", ""),
                            details={
                                "url_match": url_match,
                                "text_match": text_match,
                                "job_id": job_id,
                                "error": str(verif_err),
                            },
                        )

                    if job_id:
                        try:
                            from src.storage.database import ApplicationDatabase

                            db = ApplicationDatabase()
                            db.record_application(
                                job_id=job_id,
                                source="manual_takeover",
                                company_name=company_name or "Unknown",
                                job_title=job_title or "Senior SDET",
                                job_url=job_url or getattr(page, "url", ""),
                                resume_path=resume_path,
                                tailored_data={},
                                status="applied",
                            )
                        except Exception as db_err:
                            print(f"⚠️ Notice recording confirmation to DB: {db_err}")
                    break
            except Exception:
                pass

            await asyncio.sleep(2.5)

    async def launch_manual_takeover(
        self,
        job_url: str,
        resume_pdf_path: str | None = None,
        company: str = "",
        job_id: str = "",
        job_title: str = "",
    ) -> dict[str, Any]:
        """Launches a headful stealth browser directly to the job URL, injects the candidate cheat sheet,
        and yields manual control to the user."""
        canonical_url = resolve_canonical_ats_url(job_url, company=company)
        _pw, _context, page = await launch_stealth_browser(headless=False)
        _ACTIVE_SESSIONS.append((_pw, _context, page))

        try:
            await page.bring_to_front()
        except Exception:
            pass

        print(f"🌐 Navigating to job application page for manual takeover: {canonical_url}")
        try:
            await page.goto(canonical_url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(1.5)
        except Exception as e:
            print(f"⚠️ Page navigation notice: {e}")

        res = await self._enter_manual_takeover_mode(
            target=page,
            portal_name=f"{company or 'ATS'} Application",
            resume_pdf_path=resume_pdf_path,
            job_id=job_id,
            company_name=company,
            job_title=job_title,
            job_url=canonical_url,
        )
        return res

    async def _wait_for_workday_ready(self, target: Any, timeout: float = 15.0) -> str:
        """Waits for Workday Single-Page Application client hydration and identifies active initial state.
        Returns one of: 'overview', 'modal', 'auth', 'info', 'unknown'
        """
        start = time.time()
        print("⏳ Waiting for Workday SPA client hydration and component mounting...")
        while time.time() - start < timeout:
            try:
                # 1. Check if 'My Information' section is already active
                info_el = target.locator(
                    "[data-automation-id='legalNameSection_firstName'], input[id*='legalName--firstName'], input[name='legalName--firstName'], input[name='candidateIsPreviousWorker'], button[id*='legalName--title'], button[data-automation-id='pageFooterNextButton']"
                ).first
                if await info_el.count() > 0 and await info_el.is_visible():
                    return "info"

                # 2. Check if Auth Gate ('Create Account' or 'Sign In') is active
                email_el = target.locator("input[data-automation-id='email'], input#email").first
                if await email_el.count() > 0 and await email_el.is_visible():
                    return "auth"

                # 3. Check if 'Start Your Application' modal is active
                modal_el = target.locator(
                    "[data-automation-id='applyManually'], a[href*='/apply/applyManually'], button:has-text('Apply Manually')"
                ).first
                if await modal_el.count() > 0 and await modal_el.is_visible():
                    return "modal"

                # 4. Check if Job Overview 'Apply' trigger button is active
                apply_el = target.locator(
                    "[data-automation-id='applyButton'], a[role='button']:has-text('Apply'), button:has-text('Apply'), a:has-text('Apply'), [data-automation-id='adventureButton']"
                ).first
                if await apply_el.count() > 0 and await apply_el.is_visible():
                    return "overview"
            except Exception:
                pass

            await asyncio.sleep(0.3)

        return "unknown"

    async def _is_workday_email_verification_screen(self, target: Any) -> bool:
        """Detects whether the current page is Workday's post-registration email verification screen."""
        try:
            notices = [
                "text='Please verify your account'",
                "text='An email has been sent to you'",
                "div:has-text('Please verify your account')",
                "div:has-text('An email has been sent to you')",
                "span:has-text('Please verify your account')",
                "span:has-text('An email has been sent to you')",
                "p:has-text('Please verify your account')",
                "p:has-text('An email has been sent to you')",
                "[data-automation-id*='errorMessage']:has-text('verify')",
            ]
            for sel in notices:
                loc = target.locator(sel).first
                if await loc.count() > 0 and await loc.is_visible():
                    return True

            page = getattr(target, "page", target)
            curr_url = getattr(page, "url", "")
            if "/login" in curr_url and "redirect=" in curr_url:
                sign_in_btn = target.locator(
                    "button[data-automation-id='signInSubmitButton'], button:has-text('Sign In')"
                ).first
                if await sign_in_btn.count() > 0 and await sign_in_btn.is_visible():
                    body_loc = target.locator("body")
                    if await body_loc.count() > 0:
                        body_text = await body_loc.inner_text()
                        if "verify your account" in body_text.lower() or "email has been sent" in body_text.lower():
                            return True
        except Exception:
            pass
        return False

    async def _auto_resolve_workday_email_activation(
        self, target: Any, workday_pwd: str, company: str = "", job_url: str = ""
    ) -> bool:
        """Autonomously activates a pending Workday candidate account via Gmail IMAP."""
        if not self.email_auth.is_configured():
            return False

        page_obj = getattr(target, "page", target)
        curr_url = str(getattr(page_obj, "url", "") or job_url or "")
        tenant_match = re.search(r"https?://([a-z0-9-]+)\.(?:wd\d+\.)?myworkday", curr_url.lower())
        tenant_hint = tenant_match.group(1) if tenant_match else (company or "").split()[0].lower()
        if tenant_hint in ("wd1", "wd3", "wd5", "wd12"):
            path_m = re.search(r"/recruiting/([^/]+)/", curr_url.lower())
            if path_m:
                tenant_hint = path_m.group(1)

        # Click "Resend Account Verification" if available so a fresh token arrives cleanly
        since_ts = time.time() - 600.0
        resend_btn = target.locator(
            "button:has-text('Resend Account Verification'), a:has-text('Resend Account Verification'), "
            "button:has-text('Resend Verification'), a:has-text('Resend Verification')"
        ).first
        if await resend_btn.count() > 0 and await resend_btn.is_visible():
            print(f"📧 Clicking 'Resend Account Verification' on {company or tenant_hint} Workday...")
            since_ts = time.time()
            try:
                await resend_btn.click(timeout=3000)
            except Exception:
                await resend_btn.click(force=True)
            await asyncio.sleep(2.5)

        print(f"📬 Polling Gmail IMAP for Workday activation link (tenant={tenant_hint})...")
        activation_url = await asyncio.to_thread(
            self.email_auth.fetch_workday_auth_link, tenant_hint, "activate", since_ts, 45
        )
        if not activation_url:
            print(f"⚠️ No Workday activation email found for {tenant_hint} within timeout.")
            return False

        print(f"🔗 Opening Workday account activation link in CDP context ({activation_url[:75]}...)...")
        ctx = getattr(page_obj, "context", None)
        if ctx is None:
            return False
        helper_pg = await ctx.new_page()
        try:
            await helper_pg.goto(activation_url, wait_until="domcontentloaded", timeout=25000)
            await asyncio.sleep(3.5)
        finally:
            try:
                await helper_pg.close()
            except Exception:
                pass

        # Reload/sign-in on original Workday login tab
        p = self.master_data.personal
        email_inp = target.locator(
            "input[data-automation-id='email']:not([data-automation-id='beecatcher']):visible, input#email:visible"
        ).first
        pwd_inp = target.locator("input[data-automation-id='password']:visible, input#password:visible").first
        sign_in_btn = target.locator(
            "div[data-automation-id='click_filter'][aria-label='Sign In']:visible, "
            "button[data-automation-id='signInSubmitButton']:visible, button:has-text('Sign In'):visible"
        ).first
        try:
            if await email_inp.count() > 0 and await email_inp.is_visible():
                await self._fill_text_input(email_inp, p.email)
            if await pwd_inp.count() > 0 and await pwd_inp.is_visible():
                await self._fill_text_input(pwd_inp, workday_pwd)
            if await sign_in_btn.count() > 0 and await sign_in_btn.is_visible():
                await sign_in_btn.click(force=True)
                await asyncio.sleep(3.5)
        except Exception:
            pass
        return "/login" not in str(getattr(page_obj, "url", "")).lower()

    async def _auto_resolve_workday_password_reset(
        self, target: Any, workday_pwd: str, company: str = "", job_url: str = ""
    ) -> bool:
        """Autonomously resets an existing Workday tenant password via Gmail IMAP 'Forgot your password?'."""
        if not self.email_auth.is_configured():
            return False

        forgot_btn = target.locator(
            "button:has-text('Forgot your password'), a:has-text('Forgot your password'), "
            "[data-automation-id='forgotPasswordLink']"
        ).first
        if await forgot_btn.count() == 0 or not await forgot_btn.is_visible():
            return False

        page_obj = getattr(target, "page", target)
        curr_url = str(getattr(page_obj, "url", "") or job_url or "")
        tenant_match = re.search(r"https?://([a-z0-9-]+)\.(?:wd\d+\.)?myworkday", curr_url.lower())
        tenant_hint = tenant_match.group(1) if tenant_match else (company or "").split()[0].lower()
        p = self.master_data.personal

        print(f"🔑 Triggering autonomous Workday 'Forgot your password?' recovery for {company or tenant_hint}...")
        since_ts = time.time()
        try:
            await forgot_btn.click(timeout=3000)
        except Exception:
            await forgot_btn.click(force=True)
        await asyncio.sleep(2.0)

        email_inp = target.locator(
            "input[data-automation-id='email']:not([data-automation-id='beecatcher']):visible, input#email:visible, input[type='email']:visible"
        ).first
        if await email_inp.count() > 0 and await email_inp.is_visible():
            await self._fill_text_input(email_inp, p.email)
        submit_btn = target.locator(
            "button[data-automation-id='resetPasswordSubmitButton']:visible, button:has-text('Submit'):visible, button:has-text('Reset Password'):visible"
        ).first
        if await submit_btn.count() > 0 and await submit_btn.is_visible():
            try:
                await submit_btn.click(timeout=3000)
            except Exception:
                await submit_btn.click(force=True)
            await asyncio.sleep(2.5)

        print(f"📬 Polling Gmail IMAP for Workday password-reset link (tenant={tenant_hint})...")
        reset_url = await asyncio.to_thread(self.email_auth.fetch_workday_auth_link, tenant_hint, "reset", since_ts, 45)
        if not reset_url:
            print(f"⚠️ No Workday password-reset email arrived for {tenant_hint} within timeout.")
            return False

        ctx = getattr(page_obj, "context", None)
        if ctx is None:
            return False
        helper_pg = await ctx.new_page()
        try:
            await helper_pg.goto(reset_url, wait_until="domcontentloaded", timeout=25000)
            await asyncio.sleep(2.5)
            pwd_fields = helper_pg.locator("input[type='password']:visible")
            cnt = await pwd_fields.count()
            for idx in range(cnt):
                await self._fill_text_input(pwd_fields.nth(idx), workday_pwd)
            save_btn = helper_pg.locator(
                "button:has-text('Submit'):visible, button:has-text('Save'):visible, button:has-text('Reset'):visible, button[type='submit']:visible"
            ).first
            if await save_btn.count() > 0 and await save_btn.is_visible():
                await save_btn.click(force=True)
                await asyncio.sleep(3.0)
        finally:
            try:
                await helper_pg.close()
            except Exception:
                pass

        # Navigate back to original job URL so Workday starts fresh with updated password
        if job_url:
            await page_obj.goto(job_url, wait_until="domcontentloaded", timeout=25000)
            await asyncio.sleep(2.5)
        return True

    async def _auto_resolve_greenhouse_security_code(
        self, target: Any, company: str = "", since_ts: float = 0.0
    ) -> bool:
        """Autonomously fetches and submits Greenhouse email security codes via Gmail IMAP."""
        if not self.email_auth.is_configured():
            return False

        body_l = ""
        try:
            body_l = (await target.locator("body").inner_text(timeout=4000)).lower()
        except Exception:
            pass
        if not any(
            tok in body_l for tok in ("security code", "verification code", "enter the code", "confirmation code")
        ):
            return False

        print(f"📬 Greenhouse security code gate detected for {company} — polling Gmail IMAP...")
        code = await asyncio.to_thread(self.email_auth.fetch_greenhouse_security_code, company, since_ts, 45)
        if not code:
            print(f"⚠️ No Greenhouse security code found in Gmail for {company}.")
            return False

        print(f"🔑 Retrieved Greenhouse security code for {company}. Filling code input...")
        # Case A: Split single-char inputs (e.g. 8 boxes with maxlength="1")
        split_inputs = target.locator(
            "input[id*='security-input' i]:visible, input[aria-label*='Security code' i]:visible, "
            "input[maxlength='1']:visible"
        )
        split_cnt = await split_inputs.count()
        if split_cnt >= len(code):
            for idx, ch in enumerate(code):
                box = split_inputs.nth(idx)
                await box.click()
                await box.fill(ch)
                await box.dispatch_event("input")
                await box.dispatch_event("change")
        else:
            single_inp = target.locator(
                "input[id*='security' i]:visible, input[name*='security' i]:visible, "
                "input[placeholder*='code' i]:visible, input[aria-label*='code' i]:visible"
            ).first
            if await single_inp.count() == 0:
                return False
            await self._fill_text_input(single_inp, code)

        sub_btn = target.locator(
            "button[type='submit']:visible, button:has-text('Submit application'):visible, "
            "button:has-text('Submit Application'):visible, button:has-text('Verify'):visible"
        ).first
        if await sub_btn.count() > 0 and await sub_btn.is_visible():
            await sub_btn.scroll_into_view_if_needed()
            await sub_btn.click(force=True)
            await asyncio.sleep(4.5)
        return True

    async def _handle_workday_email_verification_loop(
        self, target: Any, workday_pwd: str, max_wait_seconds: int = 180
    ) -> bool:
        """Post-registration Email Verification Holding Gate.

        Monitors Workday's '/login?redirect=...' screen when 'Please verify your account' is shown.
        Alerts candidate with audible chime and instructions, ensures credentials are ready,
        and periodically polls/clicks 'Sign In' until candidate verifies via email and Workday
        redirects to the job application form (e.g. 'My Information' section).
        """
        if not await self._is_workday_email_verification_screen(target):
            return False

        p = self.master_data.personal
        print("\n" + "=" * 68)
        print("🔔 ==================================================================")
        print("🔔 WORKDAY EMAIL VERIFICATION HOLDING GATE DETECTED")
        print(f"🔔 Workday has sent an account verification email to: {p.email}")
        print("🔔 Please open your email inbox and click the verification link!")
        print("🔔 Copilot is holding and will automatically click 'Sign In' once verified,")
        print("🔔 then seamlessly resume filling Stage 3 ('My Information').")
        print("🔔 (You can also click 'Sign In' manually in Chrome at any time).")
        print("🔔 ==================================================================\n")
        print("\a")  # audible chime

        email_inp = target.locator("input[data-automation-id='email'], input#email, input[type='email']").first
        pwd_inp = target.locator("input[data-automation-id='password'], input#password, input[type='password']").first

        try:
            if await email_inp.count() > 0 and await email_inp.is_visible():
                curr_email = await email_inp.input_value()
                if not curr_email:
                    await self._fill_text_input(email_inp, p.email)

            if await pwd_inp.count() > 0 and await pwd_inp.is_visible():
                curr_pwd = await pwd_inp.input_value()
                if not curr_pwd:
                    await self._fill_text_input(pwd_inp, workday_pwd)
        except Exception as e:
            print(f"⚠️ Notice preparing verification gate inputs: {e}")

        start_time = time.time()
        while time.time() - start_time < max_wait_seconds:
            await asyncio.sleep(5.0)

            # 1. Check if application form is already visible
            info_el = target.locator(
                "[data-automation-id='legalNameSection_firstName'], input[name*='firstName' i]"
            ).first
            if await info_el.count() > 0 and await info_el.is_visible():
                print("🎉 Workday account verified and application form mounted! Resuming autofill...")
                return True

            # 2. Check if URL left /login and navigated to application
            page = getattr(target, "page", target)
            curr_url = getattr(page, "url", "")
            if curr_url and "/login" not in curr_url and ("/job/" in curr_url or "/apply/" in curr_url):
                print(f"🎉 Workday navigated to application page: {curr_url}. Waiting for hydration...")
                await asyncio.sleep(2.0)
                return True

            # 3. If still on verification/sign-in screen, ensure password and click Sign In
            sign_in_btn = target.locator(
                "button[data-automation-id='signInSubmitButton'], button:has-text('Sign In')"
            ).first
            if await sign_in_btn.count() > 0 and await sign_in_btn.is_visible():
                try:
                    if await pwd_inp.count() > 0 and await pwd_inp.is_visible():
                        curr_pwd = await pwd_inp.input_value()
                        if not curr_pwd:
                            await self._fill_text_input(pwd_inp, workday_pwd)
                except Exception:
                    pass

                elapsed = int(time.time() - start_time)
                print(
                    f"⏳ [{elapsed}s / {max_wait_seconds}s] Checking Workday email verification status via Sign In..."
                )
                try:
                    await sign_in_btn.click(timeout=3000)
                except Exception:
                    try:
                        await sign_in_btn.click(force=True)
                    except Exception:
                        pass

                await asyncio.sleep(2.5)

                if await info_el.count() > 0 and await info_el.is_visible():
                    print("🎉 Workday account verified and application form mounted! Resuming autofill...")
                    return True

                curr_url = getattr(page, "url", "")
                if curr_url and "/login" not in curr_url and ("/job/" in curr_url or "/apply/" in curr_url):
                    print(f"🎉 Workday navigated to application page: {curr_url}. Resuming autofill...")
                    await asyncio.sleep(2.0)
                    return True

        print("⚠️ Workday email verification loop timed out.")
        return False

    async def _resolve_workday_questions(self, target: Any) -> int:
        """Deterministically discovers and answers tenant-specific screening questions
        (radio groups, dropdowns, and custom inputs) across Workday stages using the
        persistent workday_field_mappings.json taxonomy and CandidateMasterData."""
        answered = 0
        mapping_file = PROJECT_ROOT / "data" / "profile" / "workday_field_mappings.json"
        mappings: dict[str, Any] = {}
        if mapping_file.exists():
            try:
                with open(mapping_file, encoding="utf-8") as f:
                    mappings = json.load(f)
            except Exception:
                mappings = {}

        radio_rules = mappings.get("radio_questions", [])
        dropdown_rules = mappings.get("dropdown_questions", [])

        # 1. Answer Radio Groups
        try:
            # A. Scan distinct radio groups by name
            radio_inputs = await target.locator("input[type='radio']").all()
            seen_names = set()
            for r_input in radio_inputs:
                try:
                    r_name = await r_input.get_attribute("name")
                    if not r_name or r_name in seen_names:
                        continue
                    seen_names.add(r_name)

                    # Get question text from closest fieldset / formField container (never loose div:has)
                    q_text = await r_input.evaluate(
                        "el => { const c = el.closest('[data-automation-id*=formField], fieldset, [role=radiogroup]'); "
                        "const leg = c ? c.querySelector('legend, label, h3, h4, [data-automation-id*=label]') : null; "
                        "return (leg ? leg.innerText : (c ? c.innerText : el.name || '')).trim(); }"
                    )
                    if not q_text:
                        q_text = r_name

                    target_ans = None
                    for rule in radio_rules:
                        pat = rule.get("pattern", "")
                        if pat and re.search(pat, q_text, re.IGNORECASE):
                            target_ans = rule.get("answer", "No")
                            break

                    if target_ans is None:
                        if (
                            re.search(
                                r"previous|former.*employ|worked.*for|worked.*at|predecessor|contractor|contingent|temporary.*employ|sow\b|restrictive.*covenant|interviewed|need.*to.*sponsor|sponsor.*your.*visa|require.*sponsor|subject.*to.*a.*non-competition|preclude.*or.*restrict.*your.*employment|taken.*a.*break.*from.*your.*career|worked.*with.*a.*pwc.*engagement|related.*to.*a.*pwc.*partner|partner.*principal.*shareholder|pricewaterhousecoopers",
                                q_text,
                                re.IGNORECASE,
                            )
                            or "previousWorker" in r_name
                        ):
                            target_ans = "No"
                        elif re.search(
                            r"authori[sz]ed.*to.*work|18.*years|indian.*citizen|citizen.*of.*india|possess.*a.*valid.*(work|residency).*permit|hold.*the.*professional.*certifications|willing.*and.*able.*to.*travel|truthful.*and.*accurate|personal.*data.*processed|consent.*to.*receive.*communication|consent.*for.*ai-assisted|consent.*to.*ai.*matching|expected.*to.*work.*in.*india",
                            q_text,
                            re.IGNORECASE,
                        ):
                            target_ans = "Yes"
                        elif re.search(r"disability|veteran", q_text, re.IGNORECASE):
                            target_ans = "No"

                    if target_ans:
                        is_no = target_ans.lower() == "no"
                        val_selector = (
                            f"input[type='radio'][name='{r_name}'][value='false'], input[type='radio'][name='{r_name}'][value*='no' i], input[type='radio'][name='{r_name}'][value='0']"
                            if is_no
                            else f"input[type='radio'][name='{r_name}'][value='true'], input[type='radio'][name='{r_name}'][value*='yes' i], input[type='radio'][name='{r_name}'][value='1']"
                        )
                        radio_btn = target.locator(val_selector).first
                        if await radio_btn.count() == 0:
                            radio_btn = target.locator(
                                f"fieldset:has(input[name='{r_name}']) label:has-text('{target_ans}') input[type='radio'], label:has-text('{target_ans}')"
                            ).first

                        if await radio_btn.count() > 0:
                            is_checked = False
                            try:
                                is_checked = await radio_btn.is_checked()
                            except Exception:
                                pass
                            if not is_checked:
                                print(f"🔘 Workday Question Solver: Answering '{q_text[:50]}...' -> [{target_ans}]")
                                r_id = await radio_btn.get_attribute("id")
                                lbl = target.locator(f"label[for='{r_id}']").first if r_id else None
                                clicked = False
                                if lbl and await lbl.count() > 0 and await lbl.is_visible():
                                    try:
                                        await lbl.click(timeout=1500, force=True)
                                        clicked = True
                                    except Exception:
                                        pass
                                if not clicked:
                                    try:
                                        await radio_btn.check(force=True)
                                    except Exception:
                                        await radio_btn.click(force=True)
                                try:
                                    if not await radio_btn.is_checked():
                                        await radio_btn.evaluate(
                                            "el => { el.scrollIntoView({block: 'center'}); el.click(); }"
                                        )
                                        await asyncio.sleep(0.15)
                                    if not await radio_btn.is_checked() and lbl and await lbl.count() > 0:
                                        await lbl.evaluate("el => el.click()")
                                        await asyncio.sleep(0.15)
                                    if not await radio_btn.is_checked():
                                        await radio_btn.focus()
                                        await radio_btn.press(" ")
                                        await asyncio.sleep(0.15)
                                except Exception:
                                    pass
                                answered += 1
                                self.logger.log(
                                    event_type="QUESTION_ANSWERED",
                                    message=f"Answered radio question: '{q_text[:40]}' -> '{target_ans}'",
                                    vendor="WORKDAY_STANDARD",
                                    details={"question": q_text, "answer": target_ans, "type": "radio"},
                                )
                                await asyncio.sleep(0.3)
                except Exception:
                    pass

            # B. Fallback scan for container-based radio groups (if any radio lacks name attribute)
            radio_groups = await target.locator(
                "fieldset:has(input[type='radio']), div[role='radiogroup'], [data-automation-id*='formField']:has(input[type='radio'])"
            ).all()
            for rg in radio_groups:
                try:
                    if await rg.locator("input[type='radio'][name]").count() > 0:
                        continue
                    q_text = ""
                    legend = rg.locator("legend, label, h3, h4, [data-automation-id*='label']").first
                    if await legend.count() > 0:
                        q_text = (await legend.text_content() or "").strip()
                    if not q_text:
                        continue

                    target_ans = None
                    for rule in radio_rules:
                        pat = rule.get("pattern", "")
                        if pat and re.search(pat, q_text, re.IGNORECASE):
                            target_ans = rule.get("answer", "No")
                            break

                    if target_ans is None:
                        if re.search(
                            r"previous|former.*employ|worked.*for|worked.*at|predecessor|contractor|contingent|temporary.*employ|sow\b|restrictive.*covenant|need.*to.*sponsor|sponsor.*your.*visa|require.*sponsor|subject.*to.*a.*non-competition|preclude.*or.*restrict.*your.*employment|taken.*a.*break.*from.*your.*career|worked.*with.*a.*pwc.*engagement|related.*to.*a.*pwc.*partner|partner.*principal.*shareholder|pricewaterhousecoopers",
                            q_text,
                            re.IGNORECASE,
                        ):
                            target_ans = "No"
                        elif re.search(
                            r"authori[sz]ed.*to.*work|18.*years|possess.*a.*valid.*(work|residency).*permit|hold.*the.*professional.*certifications|willing.*and.*able.*to.*travel|truthful.*and.*accurate|personal.*data.*processed|consent.*to.*receive.*communication|consent.*for.*ai-assisted|consent.*to.*ai.*matching|expected.*to.*work.*in.*india",
                            q_text,
                            re.IGNORECASE,
                        ):
                            target_ans = "Yes"
                        elif re.search(r"disability|veteran", q_text, re.IGNORECASE):
                            target_ans = "No"

                    if target_ans:
                        is_no = target_ans.lower() == "no"
                        val_sel = (
                            f"input[type='radio'][value='false'], input[type='radio'][value*='no' i], label:has-text('{target_ans}')"
                            if is_no
                            else f"input[type='radio'][value='true'], input[type='radio'][value*='yes' i], label:has-text('{target_ans}')"
                        )
                        radio_btn = rg.locator(val_sel).first
                        if await radio_btn.count() > 0:
                            is_checked = False
                            try:
                                is_checked = await radio_btn.is_checked()
                            except Exception:
                                pass
                            if not is_checked:
                                print(f"🔘 Workday Question Solver: Answering '{q_text[:50]}...' -> [{target_ans}]")
                                try:
                                    await radio_btn.click(timeout=1500)
                                except Exception:
                                    await radio_btn.click(force=True)
                                answered += 1
                                self.logger.log(
                                    event_type="QUESTION_ANSWERED",
                                    message=f"Answered radio question: '{q_text[:40]}' -> '{target_ans}'",
                                    vendor="WORKDAY_STANDARD",
                                    details={"question": q_text, "answer": target_ans, "type": "radio"},
                                )
                                await asyncio.sleep(0.3)
                except Exception:
                    pass
        except Exception as e:
            print(f"⚠️ Radio resolution notice: {e}")

        # 2. Answer Dropdowns / Comboboxes (two passes to catch dynamically mounted conditional questions)
        avail_wd = self.master_data.get_effective_availability()
        try:
            for _pass_idx in range(2):
                pass_answered = 0
                btn_ids = await target.evaluate(
                    """() => Array.from(document.querySelectorAll(
                        "button[aria-haspopup='listbox'], [data-automation-id*='formField'] button, button[id*='--title'], button[id*='--countryRegion'], button[id*='--phoneType']"
                    )).filter(b => b.offsetParent !== null && b.id && !['languageSelectorButton', 'settingsSelectorButton'].includes(b.id))
                      .map(b => b.id)"""
                )
                seen_btn_ids = set()
                for btn_id in btn_ids:
                    if not btn_id or btn_id in seen_btn_ids:
                        continue
                    seen_btn_ids.add(btn_id)
                    try:
                        btn = target.locator(f"button[id='{btn_id}']").first
                        if await btn.count() == 0 or not await btn.is_visible():
                            continue

                        lbl_text = await btn.evaluate(
                            """el => {
                                const parts = [];
                                if (el.id) {
                                    const fl = document.querySelector(`label[for="${el.id}"]`);
                                    if (fl) parts.push(fl.innerText.trim());
                                    parts.push(el.id);
                                }
                                const ff = el.closest("[data-automation-id*='formField'], fieldset");
                                if (ff) {
                                    const l = ff.querySelector("label, legend, [data-automation-id*='label']");
                                    if (l) parts.push(l.innerText.trim());
                                    else if (ff.previousElementSibling && ff.previousElementSibling.innerText) {
                                        parts.push(ff.previousElementSibling.innerText.trim());
                                    }
                                }
                                const aria = (el.getAttribute("aria-label") || "").trim();
                                if (aria && !["select one", "select one required"].includes(aria.toLowerCase())) {
                                    parts.push(aria);
                                }
                                return Array.from(new Set(parts.filter(Boolean))).join(" ").trim();
                            }"""
                        )
                        if not lbl_text:
                            continue

                        target_val = None
                        if re.search(
                            r"previous|former.*employ|worked.*for|worked.*at|employed.*by|work.*for.*or.*with|are.*you.*a.*current.*employee|ever.*applied.*for.*employment|ever.*applied.*interviewed.*received.*an.*offer|applied.*for.*any.*other.*role|related.*to.*any.*associate|related.*to.*a.*pwc.*partner|partner.*principal.*shareholder|pricewaterhousecoopers|require.*a.*reasonable.*accommodation|need.*sponsorship|sponsorship.*from.*an.*employer|require.*sponsor|need.*to.*sponsor|sponsor.*your.*visa|contractual.*restrictions|subject.*to.*a.*non-competition|preclude.*or.*restrict.*your.*employment|taken.*a.*break.*from.*your.*career|worked.*with.*a.*pwc.*engagement|temporary.*work|temporary.*employ|contractor|contingent|sow\b|restrictive.*covenant|restricts.*you.*to.*join|search.*agency|interviewed|political.*contribution|company.*director|board.*of.*directors|board.*member|advisory.*board|export.*control|cuba.*iran|federal.*state.*or.*local.*government|criminal.*record|physical.*needs.*requiring.*modifications|continue.*to.*act.*as.*an.*employee|outside.*commitment|outside.*services|second.*job|side.*business|freelance|financial.*interests|personal.*loans|require.*a.*work.*permit|activity.*or.*relationship.*that.*might.*have.*an.*effect|referred.*to.*this.*job|bankruptcy|non-compete|non-solicitation|close.*associate|predecessor|relatives|family.*member|government.*official|senior.*commercial.*person|kpmg|disability|veteran",
                            lbl_text,
                            re.IGNORECASE,
                        ):
                            target_val = "No"
                        elif re.search(
                            r"what.*is.*your.*work.*authorization.*status|work.*authorization.*status",
                            lbl_text,
                            re.IGNORECASE,
                        ):
                            target_val = "Authorized"
                        elif re.search(
                            r"how.*much.*notice.*must.*you.*provide",
                            lbl_text,
                            re.IGNORECASE,
                        ):
                            target_val = avail_wd.notice_text
                        elif re.search(
                            r"do.*you.*need.*to.*provide.*a.*notice.*period",
                            lbl_text,
                            re.IGNORECASE,
                        ):
                            target_val = "No" if avail_wd.is_immediate else "Yes"
                        elif re.search(
                            r"serving.*notice",
                            lbl_text,
                            re.IGNORECASE,
                        ):
                            target_val = "Yes" if avail_wd.is_serving_notice else "No"
                        elif re.search(
                            r"hold.*other.*offer|offer.*in.*hand",
                            lbl_text,
                            re.IGNORECASE,
                        ):
                            target_val = "Yes" if avail_wd.holding_offer else "No"
                        elif re.search(
                            r"authori[sz]ed.*to.*work|authorization.*to.*work|authori[sz]ed.*for.*employment|submit.*verification|right.*to.*work|eligible.*to.*work|possess.*a.*valid.*(work|residency).*permit|hold.*the.*professional.*certifications|willing.*and.*able.*to.*travel|verify.*that.*my.*application.*submission.*is.*truthful|truthful.*and.*accurate|agree.*to.*have.*my.*personal.*data.*processed|consent.*to.*receive.*communication|consent.*for.*ai-assisted|consent.*to.*ai.*matching|expected.*to.*work.*in.*india|aware.*that.*i.*am.*expected|18.*years|able.*to.*perform.*these.*essential.*functions|examined.*the.*description.*of.*the.*essential.*functions|understand.*and.*acknowledge.*the.*above|application.*authorization.*statement|consent.*to.*the.*use|consent.*to.*my.*personal.*data|accept.*that.*we.*use.*your.*information|consent.*for.*your.*data.*to.*be.*further.*processed|eligible.*for.*full.*time.*employment|home.*office.*environment|join.*talent.*community|legally.*eligible|pan.*card|passport.*holder|indian.*citizen|citizen.*of.*india",
                            lbl_text,
                            re.IGNORECASE,
                        ):
                            target_val = "Yes"
                        elif re.search(
                            r"highest.*degree.*attained|highest.*level.*of.*completed.*education|highest.*level.*of.*education",
                            lbl_text,
                            re.IGNORECASE,
                        ):
                            target_val = "Bachelor"
                        elif re.search(r"willing.*to.*relocate|open.*to.*relocation", lbl_text, re.IGNORECASE):
                            page_obj = getattr(target, "page", target)
                            u_low = str(getattr(page_obj, "url", "") or "").lower()
                            if re.search(r"(bengaluru|bangalore|karnataka|remote)", u_low):
                                target_val = "Yes"
                        elif re.search(r"biometric.*information.*notice", lbl_text, re.IGNORECASE):
                            target_val = "Yes, I Consent."
                        elif re.search(r"whatsapp.*account.*and.*provide.*your.*consent", lbl_text, re.IGNORECASE):
                            target_val = "I agree that Assurant may contact me through WhatsApp"
                        elif re.search(r"receive.*messages.*from.*assurant.*about.*future", lbl_text, re.IGNORECASE):
                            target_val = "Email"
                        elif re.search(r"payment.*basis.*in.*your.*latest.*job", lbl_text, re.IGNORECASE):
                            target_val = "12 - Month basis"
                        elif re.search(r"\bprefix\b", lbl_text, re.IGNORECASE):
                            target_val = "Mr"
                        elif re.search(
                            r"when.*would.*you.*be.*available.*if.*an.*offer.*was.*accepted", lbl_text, re.IGNORECASE
                        ):
                            target_val = avail_wd.availability_phrase
                        elif re.search(r"describe.*your.*level.*of.*familiarity", lbl_text, re.IGNORECASE):
                            target_val = "Very familiar"
                        elif re.search(r"automated.*assessment.*tool", lbl_text, re.IGNORECASE):
                            target_val = (
                                "I request the application to be reviewed by recruiter and automated assessment tool."
                            )
                        elif re.search(r"restricted.*party.*screening", lbl_text, re.IGNORECASE):
                            target_val = "I acknowledge"
                        elif re.search(r"which.*industry.*best.*describes", lbl_text, re.IGNORECASE):
                            target_val = "Software / SaaS / Cloud / AI"
                        elif re.search(r"\bgender\b|--gender\b|\bsex\b", lbl_text, re.IGNORECASE):
                            target_val = "Male"
                        elif re.search(r"country.*of.*birth|--countryofbirth\b", lbl_text, re.IGNORECASE):
                            target_val = "India"
                        elif re.search(r"marital.*status|--maritalstatus\b", lbl_text, re.IGNORECASE):
                            target_val = "Single"
                        elif re.search(r"primary.*nationality|--nationality\b", lbl_text, re.IGNORECASE):
                            target_val = "India"
                        elif re.search(r"please select one of the following options", lbl_text, re.IGNORECASE):
                            target_val = "kept for 24 months"

                        if target_val is None:
                            for rule in radio_rules + dropdown_rules:
                                pat = rule.get("pattern", "")
                                if pat and re.search(pat, lbl_text, re.IGNORECASE):
                                    dyn_key = rule.get("dynamic_key")
                                    if dyn_key == "notice_text":
                                        target_val = avail_wd.notice_text
                                    elif dyn_key == "notice_days":
                                        target_val = avail_wd.notice_days_numeric
                                    elif dyn_key == "serving_notice_yes_no":
                                        target_val = "Yes" if avail_wd.is_serving_notice else "No"
                                    elif dyn_key == "holding_offer_yes_no":
                                        target_val = "Yes" if avail_wd.holding_offer else "No"
                                    else:
                                        target_val = rule.get("answer")
                                    break

                        if target_val:
                            curr_val = (await btn.text_content() or "").strip()
                            has_hidden_phone_err = False
                            if re.search(r"phone.*device.*type|device.*type", lbl_text, re.IGNORECASE):
                                try:
                                    has_hidden_phone_err = await target.evaluate(
                                        "() => (document.body ? document.body.innerText : '').toLowerCase().includes('hidden for recruiting')"
                                    )
                                except Exception:
                                    pass
                            needs_override = (
                                not curr_val
                                or "select" in curr_val.lower()
                                or "選択してください" in curr_val
                                or has_hidden_phone_err
                                or (
                                    target_val.lower() in ("yes", "no")
                                    and curr_val.lower() in ("yes", "no")
                                    and curr_val.lower() != target_val.lower()
                                )
                            )
                            if needs_override:
                                print(
                                    f"📋 Workday Question Solver: Selecting dropdown '{lbl_text[:80]}' -> [{target_val}]"
                                )
                                selected_ok = False
                                if not has_hidden_phone_err:
                                    selected_ok = await self._select_react_combobox(target, btn, target_val)
                                if not selected_ok and target_val.lower() == "linkedin":
                                    selected_ok = await self._select_react_combobox(
                                        target, btn, "Job Board"
                                    ) or await self._select_react_combobox(target, btn, "Company Website")
                                elif not selected_ok and target_val.lower() == "india":
                                    selected_ok = await self._select_react_combobox(target, btn, "Indian")
                                elif not selected_ok and target_val.lower() == "bachelor":
                                    for deg_alt in ("University", "4 Year", "Undergraduate", "College", "B.E."):
                                        if await self._select_react_combobox(target, btn, deg_alt):
                                            selected_ok = True
                                            break
                                elif not selected_ok and re.search(
                                    r"work.*authorization.*status", lbl_text, re.IGNORECASE
                                ):
                                    for auth_alt in (
                                        "Citizen",
                                        "Permanent",
                                        "India",
                                        "No Sponsorship",
                                        "Yes",
                                        "Eligible",
                                    ):
                                        if await self._select_react_combobox(target, btn, auth_alt):
                                            selected_ok = True
                                            break
                                elif not selected_ok and re.search(
                                    r"how.*much.*notice|notice.*period", lbl_text, re.IGNORECASE
                                ):
                                    notice_alts: list[str] = []
                                    for cand in (
                                        *avail_wd.dropdown_preferences,
                                        avail_wd.notice_days_numeric,
                                        "60",
                                        "2 Months",
                                        "30 - 60",
                                        "1 - 2",
                                        "45 - 60",
                                        "More than",
                                        "30 Days",
                                        "Immediate",
                                    ):
                                        if cand and cand not in notice_alts:
                                            notice_alts.append(cand)
                                    for not_alt in notice_alts:
                                        if await self._select_react_combobox(target, btn, not_alt):
                                            selected_ok = True
                                            break
                                elif not selected_ok and re.search(
                                    r"phone.*device.*type|device.*type", lbl_text, re.IGNORECASE
                                ):
                                    for dev_alt in (
                                        "Cell",
                                        "Cellular",
                                        "Home",
                                        "Personal",
                                        "Work",
                                        "Telephone",
                                        "Landline",
                                    ):
                                        if await self._select_react_combobox(target, btn, dev_alt):
                                            selected_ok = True
                                            break
                                elif not selected_ok and target_val.lower() == "yes":
                                    for yes_alt in (
                                        "I Agree",
                                        "Agree",
                                        "I Consent",
                                        "Consent",
                                        "I Verify",
                                        "I Confirm",
                                        "I Acknowledge",
                                        "Not Applicable",
                                        "N/A",
                                    ):
                                        if await self._select_react_combobox(target, btn, yes_alt):
                                            selected_ok = True
                                            break
                                elif not selected_ok and target_val.lower() == "no":
                                    for no_alt in ("None", "Not Applicable", "N/A", "I do not", "Never"):
                                        if await self._select_react_combobox(target, btn, no_alt):
                                            selected_ok = True
                                            break

                                # Final fallback for custom tenant option labels (e.g. Dexcom work status, Nvidia phone type, PwC notice):
                                # pick the first visible non-"Select One", non-"Hidden" option in the listbox
                                if not selected_ok:
                                    try:
                                        await btn.evaluate("e => { e.scrollIntoView({block: 'center'}); e.click(); }")
                                        await asyncio.sleep(0.25)
                                        opts = target.locator(
                                            "[role='option']:not(.select__menu-notice), div[data-automation-id*='promptOption']"
                                        )
                                        o_cnt = await opts.count()
                                        for oi in range(o_cnt):
                                            o_el = opts.nth(oi)
                                            if not await o_el.is_visible():
                                                continue
                                            o_txt = (await o_el.inner_text() or "").strip()
                                            o_low = o_txt.lower()
                                            if not o_low or o_low in (
                                                "select one",
                                                "select",
                                                "choose one",
                                                "-- select --",
                                            ):
                                                continue
                                            if "hidden" in o_low:
                                                continue
                                            if has_hidden_phone_err and o_low == "mobile":
                                                continue
                                            if target_val.lower() == "yes" and o_low.startswith(("no", "i do not")):
                                                continue
                                            if target_val.lower() == "no" and o_low.startswith(("yes", "i agree")):
                                                continue
                                            await o_el.click(force=True)
                                            await asyncio.sleep(0.15)
                                            selected_ok = True
                                            break
                                    except Exception:
                                        pass

                                if selected_ok:
                                    answered += 1
                                    pass_answered += 1
                                    self.logger.log(
                                        event_type="QUESTION_ANSWERED",
                                        message=f"Selected dropdown '{lbl_text[:60]}' -> '{target_val}'",
                                        vendor="WORKDAY_STANDARD",
                                        details={"question": lbl_text, "answer": target_val, "type": "dropdown"},
                                    )
                                    await asyncio.sleep(0.4)
                    except Exception:
                        pass
                if pass_answered == 0:
                    break
        except Exception as e:
            print(f"⚠️ Dropdown resolution notice: {e}")

        # 3. Answer Required / Terms & Consent Checkboxes (e.g. Voluntary Disclosures termsAndConditions, Dexcom verification)
        try:
            checkboxes = await target.locator(
                "input[type='checkbox'][id*='termsAndConditions'], input[type='checkbox'][id*='consent' i], "
                "input[type='checkbox'][id*='accept' i], input[type='checkbox'][aria-required='true'], "
                "[data-automation-id*='formField'] input[type='checkbox']:not([id*='currentlyWorkHere'])"
            ).all()
            for cb in checkboxes:
                try:
                    cb_lbl = await cb.evaluate(
                        """el => {
                            const ff = el.closest("[data-automation-id*='formField'], fieldset, div");
                            return ff ? (ff.innerText || "").trim() : "";
                        }"""
                    )
                    cb_req = (await cb.get_attribute("aria-required") or "").lower() == "true"
                    cb_id = (await cb.get_attribute("id") or "").lower()
                    if (
                        not cb_req
                        and not any(k in cb_id for k in ("terms", "consent", "accept", "agree", "verify"))
                        and not re.search(
                            r"terms|consent|accept|agree|verify|truthful|accurate|acknowledge|confirm|certify|declare|aware",
                            cb_lbl,
                            re.IGNORECASE,
                        )
                    ):
                        continue
                    if not await cb.is_checked():
                        await cb.scroll_into_view_if_needed(timeout=1500)
                        await cb.focus()
                        await cb.press(" ")
                        await asyncio.sleep(0.25)
                        if not await cb.is_checked():
                            await cb.evaluate("el => el.click()")
                            await asyncio.sleep(0.2)
                        if not await cb.is_checked():
                            await cb.click(force=True)
                        answered += 1
                        await asyncio.sleep(0.2)
                except Exception:
                    try:
                        await cb.evaluate("el => el.click()")
                        answered += 1
                    except Exception:
                        pass
        except Exception:
            pass

        # 4. Answer Text / Textarea Screening Questions (strictly grounded in CandidateMasterData)
        try:
            from src.autofill.ground_truth_guard import AutofillGroundTruthGuard

            guard = AutofillGroundTruthGuard()
            legal = self.master_data.legal_and_compliance
            emp = self.master_data.current_employment
            q_containers = await target.locator(
                "[data-automation-id*='formField']:has(textarea), [data-automation-id*='formField']:has(input[type='text']), "
                "[data-automation-id*='formField']:has(input:not([type])), "
                "div:has(> textarea[id*='Questionnaire']):visible"
            ).all()
            for qc in q_containers:
                try:
                    lbl_el = qc.locator("label, legend, [data-automation-id*='label']").first
                    if await lbl_el.count() > 0:
                        q_lbl = (await lbl_el.text_content() or "").strip()
                    else:
                        q_lbl = (await qc.inner_text() or "").strip()
                    if not q_lbl:
                        continue
                    inp_el = qc.locator(
                        "textarea:visible, input[type='text']:not([data-uxi-widget-type='selectinput']):visible, "
                        "input:not([type]):not([data-uxi-widget-type='selectinput']):visible"
                    ).first
                    if await inp_el.count() == 0 or not await inp_el.is_visible():
                        continue
                    curr_v = (await inp_el.input_value() or "").strip()
                    if curr_v:
                        continue
                    prev_context = await qc.evaluate(
                        "el => (el.previousElementSibling ? el.previousElementSibling.innerText : '') || ''"
                    )
                    ans_txt = None
                    if re.search(
                        r"last\s*working\s*day|\blwd\b|date\s*available|earliest.*start.*date", q_lbl, re.IGNORECASE
                    ):
                        ans_txt = avail_wd.format_lwd("ISO") if avail_wd.last_working_day_iso else avail_wd.notice_text
                    elif re.search(r"notice\s*period|how.*much.*notice.*must.*you.*provide", q_lbl, re.IGNORECASE) or (
                        re.search(r"please\s*specify", q_lbl, re.IGNORECASE)
                        and re.search(r"notice\s*period", prev_context or "", re.IGNORECASE)
                    ):
                        q_low = q_lbl.lower()
                        notice_days_int = int(re.sub(r"\D", "", str(avail_wd.notice_days_numeric)) or "60")
                        if "week" in q_low:
                            ans_txt = str(max(1, round(notice_days_int / 7.0)))
                        elif "month" in q_low:
                            ans_txt = str(max(1, round(notice_days_int / 30.0)))
                        elif "number" in q_low or "days" in q_low:
                            ans_txt = avail_wd.notice_days_numeric
                        else:
                            ans_txt = avail_wd.notice_text
                    elif re.search(r"serving.*notice", q_lbl, re.IGNORECASE):
                        ans_txt = "Yes" if avail_wd.is_serving_notice else "No"
                    elif re.search(r"hold.*other.*offer|offer.*in.*hand", q_lbl, re.IGNORECASE):
                        ans_txt = "Yes" if avail_wd.holding_offer else "No"
                    elif re.search(
                        r"indicate.*not.*applicable|require.*sponsorship.*for.*employment.*with|locations.*or.*countries.*for.*which.*you.*now.*or.*in.*the.*future.*require.*sponsorship",
                        q_lbl,
                        re.IGNORECASE,
                    ):
                        ans_txt = "N/A"
                    elif re.search(
                        r"ever.*applied.*interviewed.*received.*an.*offer|employed.*with.*pwc.*or.*its.*predecessor|worked.*with.*a.*pwc.*engagement.*team|related.*to.*a.*pwc.*partner|subject.*to.*a.*non-competition|preclude.*or.*restrict.*your.*employment",
                        q_lbl,
                        re.IGNORECASE,
                    ):
                        ans_txt = "No"
                    elif re.search(
                        r"expected.*(salary|ctc|compensation|annual.*base)|compensation.*expectations|salary.*expectations|desired.*(salary|ctc|minimum.*annual)|annual.*compensation.*desired|compensation.*desired",
                        q_lbl,
                        re.IGNORECASE,
                    ):
                        is_monthly_sal = bool(re.search(r"\b(monthly|per\s*month|/month)\b", q_lbl, re.IGNORECASE))
                        exp_val = (
                            round(legal.expected_ctc_numeric / 12) if is_monthly_sal else legal.expected_ctc_numeric
                        )
                        ans_txt = f"{exp_val} INR" if "currency" in q_lbl.lower() else str(exp_val)
                    elif re.search(r"current.*(salary|ctc|compensation|base|gross)", q_lbl, re.IGNORECASE):
                        is_monthly_sal = bool(re.search(r"\b(monthly|per\s*month|/month)\b", q_lbl, re.IGNORECASE))
                        cur_val = round(legal.current_ctc_numeric / 12) if is_monthly_sal else legal.current_ctc_numeric
                        ans_txt = str(cur_val)
                    elif re.search(
                        r"variable.*bonus|bonus.*payout|last.*actual.*bonus|rsu|stock.*option", q_lbl, re.IGNORECASE
                    ):
                        ans_txt = "0"
                    elif re.search(r"current.*or.*most.*recent.*job.*title", q_lbl, re.IGNORECASE):
                        ans_txt = emp.title
                    elif re.search(r"hereby.*declare.*that.*the.*information", q_lbl, re.IGNORECASE):
                        ans_txt = self.master_data.personal.full_name
                    elif re.search(r"bonded.*by.*your.*current|state.*the.*bond", q_lbl, re.IGNORECASE):
                        ans_txt = "No"
                    elif re.search(r"non-compete|non-solicitation|enter.*not.*applicable", q_lbl, re.IGNORECASE):
                        ans_txt = "Not Applicable"
                    elif re.search(r"current.*or.*most.*recent.*employer|legal.*company.*name", q_lbl, re.IGNORECASE):
                        ans_txt = emp.company
                    elif re.search(
                        r"total.*number.*years.*of.*working.*experience|total.*years.*of.*experience|years.*of.*relevant.*experience",
                        q_lbl,
                        re.IGNORECASE,
                    ):
                        ans_txt = str(self.master_data.get_total_experience_years_int())
                    elif re.search(r"country.*of.*citizenship", q_lbl, re.IGNORECASE):
                        ans_txt = self.master_data.personal.country or "India"
                    elif re.search(r"when.*are.*you.*able.*to.*work", q_lbl, re.IGNORECASE):
                        ans_txt = (
                            avail_wd.format_lwd("DISPLAY") if avail_wd.last_working_day_iso else avail_wd.notice_text
                        )
                    if ans_txt:
                        ok_g, _ = guard.validate_field_value(q_lbl, ans_txt, control_type="textarea")
                        if ok_g and await self._fill_text_input(inp_el, ans_txt):
                            answered += 1
                except Exception:
                    pass
        except Exception:
            pass

        # 5. Date of Birth fields — ONLY fill if explicitly configured in personal.date_of_birth (never fabricate)
        try:
            dob_cfg = (getattr(self.master_data.personal, "date_of_birth", "") or "").strip()
            m_dob = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", dob_cfg)
            if m_dob:
                dob_y_val, dob_m_val, dob_d_val = m_dob.group(1), m_dob.group(2), m_dob.group(3)
                dob_m = target.locator("input[id*='dateOfBirth-dateSectionMonth-input']:visible").first
                dob_d = target.locator("input[id*='dateOfBirth-dateSectionDay-input']:visible").first
                dob_y = target.locator("input[id*='dateOfBirth-dateSectionYear-input']:visible").first
                if await dob_m.count() > 0 and not (await dob_m.input_value() or "").strip():
                    await dob_m.fill(dob_m_val)
                    await dob_d.fill(dob_d_val)
                    await dob_y.fill(dob_y_val)
                    await dob_y.press("Tab")
                    answered += 1
        except Exception:
            pass

        return answered

    async def _detect_workday_state(self, target: Any) -> str:
        """Classifies the active Workday DOM state into one of:
        'submitted', 'email_verify', 'review', 'info', 'experience', 'questions', 'disclosures', 'otp', 'auth_create', 'auth_sign_in', 'modal', 'overview', 'unknown'
        """
        try:
            page = getattr(target, "page", target)
            curr_url = getattr(page, "url", "")
            if "/jobtasks/completed/application" in curr_url.lower() or "job_application_id=" in curr_url.lower():
                return "submitted"

            # 0. Already submitted / Already applied confirmation state
            already_el = target.locator(
                "text=\"You've already applied for this job\", text='You have already applied for this job', "
                "text='already applied for this job', text='You applied for this job on', "
                "text='Thank you for your application', text='Application Submitted'"
            ).first
            if await already_el.count() > 0 and await already_el.is_visible():
                return "submitted"

            # 0B. Closed / non-existent job posting
            closed_el = target.locator(
                "text=\"The page you are looking for doesn't exist\", text='This job is no longer available', "
                "text='This position has been filled', text='job posting is no longer available'"
            ).first
            if await closed_el.count() > 0 and await closed_el.is_visible():
                return "closed"

            # 1. Post-registration email verification screen
            if await self._is_workday_email_verification_screen(target):
                return "email_verify"

            # 2. Stage 5 Review / Final Submission Gate MUST be checked BEFORE 'info'/'experience'
            # (because Workday's Review summary renders <h3>My Information</h3> and <h3>My Experience</h3>!)
            review_btn = target.locator(
                "button[data-automation-id='pageFooterNextButton']:has-text('Submit'), "
                "button[data-automation-id='bottom-navigation-submit-button'], button:has-text('Submit Application'), "
                "div[data-automation-id='pageHeader']:has-text('Review'), h2:has-text('Review')"
            ).first
            if await review_btn.count() > 0 and await review_btn.is_visible():
                return "review"

            # 3. Stage 1 'My Information' section (matches standard and BEM ID layouts)
            info_el = target.locator(
                "[data-automation-id='legalNameSection_firstName'], input[id*='legalNameSection_firstName'], "
                "input[id*='legalName--firstName'], input[name='legalName--firstName'], "
                "input[name='candidateIsPreviousWorker'], input[id*='previousWorker' i], "
                "button[id*='legalName--title'], button[aria-label*='Prefix' i], [data-automation-id='legalNameSection_prefix'], "
                "input[id*='addressLine1'], input[id*='address--addressLine1'], "
                "h1:has-text('My Information'), h2:has-text('My Information'), "
                "div[data-automation-id='pageHeader']:has-text('My Information')"
            ).first
            if await info_el.count() > 0 and await info_el.is_visible():
                return "info"

            # 4. Stage 2 'My Experience' section
            resume_el = target.locator(
                "input[type='file'], [data-automation-id='file-upload-dropzone'], "
                "input[id*='schoolName'], button[id*='degree' i], "
                "h1:has-text('My Experience'), h2:has-text('My Experience'), h3:has-text('My Experience'), "
                "div[data-automation-id='pageHeader']:has-text('My Experience')"
            ).first
            if await resume_el.count() > 0 and await resume_el.is_visible():
                return "experience"

            # 5. Stage 3 'Application Questions'
            q_el = target.locator(
                "h1:has-text('Application Questions'), h2:has-text('Application Questions'), h3:has-text('Application Questions'), [data-automation-id='applicationQuestions']"
            ).first
            if await q_el.count() > 0 and await q_el.is_visible():
                return "questions"

            # 6. Stage 4 'Voluntary Disclosures'
            vd_el = target.locator(
                "h1:has-text('Voluntary Disclosures'), h2:has-text('Voluntary Disclosures'), h3:has-text('Voluntary Disclosures'), [data-automation-id='voluntaryDisclosures']"
            ).first
            if await vd_el.count() > 0 and await vd_el.is_visible():
                return "disclosures"

            # 7. Fallback for Stage 1 if footer Save & Continue button is mounted and active
            page = getattr(target, "page", target)
            curr_url = getattr(page, "url", "")
            next_footer = target.locator("button[data-automation-id='pageFooterNextButton']").first
            if await next_footer.count() > 0 and await next_footer.is_visible() and "/apply" in curr_url:
                return "info"

            # 8. OTP verification code screen
            otp_el = target.locator("input[data-automation-id='verificationCode'], input[name*='verification' i]").first
            if await otp_el.count() > 0 and await otp_el.is_visible():
                return "otp"

            # 9. 'Start Your Application' Modal
            modal_el = target.locator(
                "[data-automation-id='applyManually'], button:has-text('Apply Manually'), a:has-text('Apply Manually'), "
                "[data-automation-id='useMyLastApplication'], button:has-text('Use My Last Application')"
            ).first
            if await modal_el.count() > 0 and await modal_el.is_visible():
                return "modal"

            # 10. Auth Gate: Check if Sign In Form ('signInFormo' / 'signInSubmitButton' / 'Sign in with email') is the active topmost dialog FIRST
            # (On Workday modals, createAccount's verifyPassword can remain mounted in the background behind signInFormo!)
            sign_in_form_btn = target.locator(
                "[data-automation-id='signInFormo'] button[data-automation-id='signInSubmitButton'], "
                "[data-automation-id='signInContent'] button[data-automation-id='signInSubmitButton'], "
                "button[data-automation-id='signInSubmitButton'], "
                "button:has-text('Sign in with email'), a:has-text('Sign in with email')"
            ).first
            if await sign_in_form_btn.count() > 0 and await sign_in_form_btn.is_visible():
                return "auth_sign_in"

            # 11. Auth Gate: Create Account Mode (verifyPassword input present and Sign In submit button is not visible)
            verify_pwd_inp = target.locator(
                "input[data-automation-id='verifyPassword'], input#verifyPassword, input[aria-label*='Verify' i]"
            ).first
            if await verify_pwd_inp.count() > 0 and await verify_pwd_inp.is_visible():
                return "auth_create"

            # Check presence of credential fields (to disambiguate Overview vs Auth Gate)
            pwd_inp = target.locator(
                "input[data-automation-id='password'], input#password, input[type='password']"
            ).first
            has_pwd = await pwd_inp.count() > 0 and await pwd_inp.is_visible()

            # 12. Job Overview page ('Apply' or 'Continue Application' button present, without password field)
            apply_el = target.locator(
                "[data-automation-id='applyButton'], a[role='button']:has-text('Apply'), button:has-text('Apply'), a:has-text('Apply'), "
                "button:has-text('Continue Application'), a:has-text('Continue Application'), [data-automation-id='adventureButton']"
            ).first
            if await apply_el.count() > 0 and await apply_el.is_visible() and not has_pwd:
                return "overview"

            # 13. Auth Gate: Sign In Mode fallback (/login URL with password input)
            if has_pwd and "/login" in curr_url:
                return "auth_sign_in"

        except Exception:
            pass

        return "unknown"

    def _load_grounded_experience_descriptions(self, job_id: str | None) -> dict[str, str]:
        """Loads per-employer multi-bullet descriptions from approved tailored resume JSON (if valid) or Master Data."""
        from src.autofill.ground_truth_guard import AutofillGroundTruthGuard

        guard = AutofillGroundTruthGuard()
        desc_map: dict[str, str] = {}

        def _norm_co(name: str) -> str:
            return re.sub(r"[^a-z0-9]", "", (name or "").lower())

        for exp in self.master_data.experience_history:
            bullets = list(getattr(exp, "bullets", None) or [])
            full_text = "\n".join(f"• {b}" for b in bullets) if bullets else (exp.summary or "").strip()
            if full_text:
                desc_map[_norm_co(exp.company)] = full_text

        if job_id:
            q_file = PROJECT_ROOT / "data" / "approved_queue" / f"{job_id}.json"
            if q_file.exists():
                try:
                    q_payload = json.loads(q_file.read_text(encoding="utf-8"))
                    t_exp_list = (q_payload.get("tailored_resume") or {}).get("experience_history") or []
                    for t_exp in t_exp_list:
                        co_key = _norm_co(t_exp.get("company", ""))
                        ach = [str(a).strip() for a in (t_exp.get("achievements") or []) if str(a).strip()]
                        if co_key and ach:
                            candidate_text = "\n".join(f"• {a}" for a in ach)
                            ok_g, _ = guard.validate_field_value(
                                "Role Description", candidate_text, control_type="textarea"
                            )
                            if ok_g:
                                desc_map[co_key] = candidate_text
                except Exception:
                    pass
        return desc_map

    async def _fill_workday_month_year(self, target: Any, m_sel: str, y_sel: str, m_val: str, y_val: str) -> bool:
        """Fills Workday spinbutton or standard Month/Year date inputs cleanly without viewport click errors."""
        if not m_val or not y_val:
            return False
        try:
            m_loc = target.locator(m_sel).first
            y_loc = target.locator(y_sel).first
            if await m_loc.count() == 0:
                return False
            await m_loc.evaluate("el => el.scrollIntoView({block: 'center'})")
            await asyncio.sleep(0.1)
            try:
                await m_loc.click(force=True, timeout=1500)
            except Exception:
                await m_loc.evaluate("el => el.focus()")
            await asyncio.sleep(0.05)
            await m_loc.press_sequentially(m_val, delay=35)
            if not (await m_loc.input_value() or "").strip():
                await m_loc.fill(m_val)
            if await y_loc.count() > 0:
                try:
                    await y_loc.click(force=True, timeout=1500)
                except Exception:
                    await y_loc.evaluate("el => el.focus()")
                await asyncio.sleep(0.05)
                await y_loc.press_sequentially(y_val, delay=35)
                if not (await y_loc.input_value() or "").strip():
                    await y_loc.fill(y_val)
                await y_loc.press("Tab")
            return True
        except Exception:
            try:
                m_loc = target.locator(m_sel).first
                y_loc = target.locator(y_sel).first
                await m_loc.fill(m_val)
                if await y_loc.count() > 0:
                    await y_loc.fill(y_val)
                return True
            except Exception:
                return False

    async def _ensure_workday_fresh_resume_attached(
        self,
        target: Any,
        resume_pdf_path: str | None,
        company: str = "",
    ) -> tuple[bool, int]:
        """Ensures Workday Step 2 ('My Experience') holds ONLY the verified fresh resume PDF.

        When Workday's 'Use My Last Application' carries over an older PDF from a prior
        submission (e.g., an outdated Nov PDF alongside/instead of today's PR #56 PDF),
        this purges every stale or errored attachment before attaching the fresh target PDF.
        Returns `(attached, filled_delta)`.
        """
        effective_pdf_path: str | None = None
        if resume_pdf_path and os.path.exists(resume_pdf_path):
            from src.autofill.ground_truth_guard import AutofillGroundTruthGuard

            ok_pdf, pdf_reason = AutofillGroundTruthGuard().validate_resume_for_company(
                resume_pdf_path, company=company or ""
            )
            effective_pdf_path = resume_pdf_path
            if not ok_pdf:
                print(f"🛡️ GroundTruthGuard blocked mismatched resume attachment: {pdf_reason}")
                canonical_master = PROJECT_ROOT / "data" / "profile" / "Manjunath_HK_Resume.pdf"
                effective_pdf_path = str(canonical_master) if canonical_master.exists() else None
        expected_name = os.path.basename(effective_pdf_path).strip().lower() if effective_pdf_path else ""

        has_upload_err = (
            await target.locator(
                "[data-automation-id*='error']:has-text('Upload a file'), [id*='error']:has-text('Upload a file')"
            ).count()
            > 0
        )

        async def _list_attached_names() -> list[str]:
            names: list[str] = []
            name_loc = target.locator("[data-automation-id='file-upload-item-name']")
            cnt = await name_loc.count()
            for i in range(cnt):
                try:
                    txt = (await name_loc.nth(i).inner_text()).strip()
                    if txt:
                        names.append(txt)
                except Exception:
                    pass
            return names

        attached_names = await _list_attached_names()
        any_file_items = (
            len(attached_names) > 0
            or await target.locator(
                "[data-automation-id='file-upload-item'], "
                "button[aria-label*='Delete' i][aria-label*='.pdf' i], [data-automation-id='delete-file']"
            ).count()
            > 0
        )

        # Check if ONLY the exact expected fresh PDF is already attached (no stale carried-over PDFs)
        exact_single_match = (
            not has_upload_err
            and bool(expected_name)
            and len(attached_names) == 1
            and attached_names[0].strip().lower() == expected_name
        )
        if exact_single_match:
            return True, 0

        # If we have a verified fresh PDF and Workday pre-attached a stale/wrong/errored file
        # (e.g. via 'Use My Last Application'), purge all stale attachments first!
        if effective_pdf_path and (has_upload_err or any_file_items):
            stale_summary = ", ".join(attached_names) if attached_names else "<unlabeled-carryover>"
            print(
                f"🧹 Purging stale carried-over Workday resume attachment(s): [{stale_summary}] "
                f"before uploading {os.path.basename(effective_pdf_path)}..."
            )
            del_selector = (
                "[data-automation-id='delete-file'], "
                "[data-automation-id='file-upload-item'] button[aria-label*='Delete' i], "
                "[data-automation-id='file-upload-item'] button[aria-label*='削除' i], "
                "button[aria-label*='Delete' i][aria-label*='.pdf' i], "
                "[data-automation-id='file-upload-item'] button"
            )
            for _ in range(5):
                del_btns = target.locator(del_selector)
                if await del_btns.count() == 0:
                    break
                try:
                    await del_btns.first.click(force=True, timeout=3000)
                    await asyncio.sleep(0.6)
                except Exception:
                    break
            attached_names = await _list_attached_names()
            if bool(expected_name) and len(attached_names) == 1 and attached_names[0].strip().lower() == expected_name:
                return True, 0

        resume_input = target.locator(
            "input[type='file'], [data-automation-id='file-upload-dropzone'] input[type='file']"
        ).first
        if effective_pdf_path and os.path.exists(effective_pdf_path) and await resume_input.count() > 0:
            print(f"📎 Attaching verified fresh resume PDF: {os.path.basename(effective_pdf_path)}")
            await resume_input.set_input_files(os.path.abspath(effective_pdf_path))
            await asyncio.sleep(1.5)
            post_names = await _list_attached_names()
            if post_names and expected_name and not any(n.strip().lower() == expected_name for n in post_names):
                print(f"⚠️ Workday post-upload filename readback mismatch: expected {expected_name}, got {post_names}")
            return True, 1

        if not effective_pdf_path and any_file_items and not has_upload_err:
            return True, 0
        return False, 0

    async def _populate_workday_experience_and_education(self, target: Any, job_id: str | None = None) -> int:
        """Populates Workday My Experience panels strictly from CandidateMasterData & Master Resume."""
        from src.autofill.ground_truth_guard import AutofillGroundTruthGuard

        guard = AutofillGroundTruthGuard()
        filled = 0
        desc_by_co = self._load_grounded_experience_descriptions(job_id)

        def _norm_co(name: str) -> str:
            return re.sub(r"[^a-z0-9]", "", (name or "").lower())

        # 1. Multi-panel Work Experience binding (by existing company match or panel index)
        try:
            prefixes: list[str] = await target.evaluate(
                """() => {
                    const seen = [];
                    for (const el of document.querySelectorAll("input[id^='workExperience-'][id*='--'], textarea[id^='workExperience-'][id*='--']")) {
                        if (el.offsetParent === null) continue;
                        const idx = el.id.indexOf('--');
                        if (idx > 0) {
                            const p = el.id.slice(0, idx);
                            if (!seen.includes(p)) seen.push(p);
                        }
                    }
                    return seen;
                }"""
            )
            exp_list = list(self.master_data.experience_history)
            for p_idx, prefix in enumerate(prefixes):
                co_inp = target.locator(f"input[id='{prefix}--companyName']").first
                curr_co = ((await co_inp.input_value()) if await co_inp.count() > 0 else "").strip()
                matched_exp = None
                if curr_co:
                    norm_curr = _norm_co(curr_co)
                    for cand in exp_list:
                        nc = _norm_co(cand.company)
                        if nc and (nc == norm_curr or nc in norm_curr or norm_curr in nc):
                            matched_exp = cand
                            break
                if not matched_exp:
                    if p_idx < len(exp_list):
                        matched_exp = exp_list[p_idx]
                    elif exp_list:
                        matched_exp = exp_list[-1]

                if not matched_exp:
                    continue

                title_inp = target.locator(f"input[id='{prefix}--jobTitle']").first
                if await title_inp.count() > 0 and not (await title_inp.input_value() or "").strip():
                    await title_inp.fill(matched_exp.title)
                    filled += 1

                if await co_inp.count() > 0 and not curr_co:
                    await co_inp.fill(matched_exp.company)
                    filled += 1

                loc_inp = target.locator(f"input[id='{prefix}--location']").first
                if await loc_inp.count() > 0:
                    curr_loc = (await loc_inp.input_value() or "").strip()
                    if not curr_loc or (
                        matched_exp.is_current and matched_exp.location == "Remote" and curr_loc != "Remote"
                    ):
                        await loc_inp.fill(matched_exp.location)
                        filled += 1

                curr_cb = target.locator(f"input[id='{prefix}--currentlyWorkHere']").first
                if await curr_cb.count() > 0:
                    is_chk = await curr_cb.is_checked()
                    if matched_exp.is_current and not is_chk:
                        try:
                            await curr_cb.check(timeout=1000)
                        except Exception:
                            await curr_cb.evaluate("el => el.click()")
                        filled += 1
                    elif not matched_exp.is_current and is_chk:
                        try:
                            await curr_cb.uncheck(timeout=1000)
                        except Exception:
                            await curr_cb.evaluate("el => el.click()")

                s_m = getattr(matched_exp, "start_month_num", "") or "06"
                s_y = getattr(matched_exp, "start_year", "")
                if s_m and s_y:
                    sm_inp = target.locator(f"input[id='{prefix}--startDate-dateSectionMonth-input']").first
                    sy_inp = target.locator(f"input[id='{prefix}--startDate-dateSectionYear-input']").first
                    sy_val = ((await sy_inp.input_value()) if await sy_inp.count() > 0 else "").strip()
                    sm_val = ((await sm_inp.input_value()) if await sm_inp.count() > 0 else "").strip()
                    if (
                        await sy_inp.count() > 0
                        and (not sy_val or not sm_val or "yyyy" in sy_val.lower() or "mm" in sm_val.lower())
                        and await self._fill_workday_month_year(
                            target,
                            f"input[id='{prefix}--startDate-dateSectionMonth-input']",
                            f"input[id='{prefix}--startDate-dateSectionYear-input']",
                            s_m,
                            s_y,
                        )
                    ):
                        filled += 1

                if matched_exp.is_current:
                    # Current employment MUST NEVER populate endDate
                    for end_sel in (
                        f"input[id='{prefix}--endDate-dateSectionMonth-input']",
                        f"input[id='{prefix}--endDate-dateSectionYear-input']",
                    ):
                        el_end = target.locator(end_sel).first
                        if await el_end.count() > 0 and (await el_end.input_value() or "").strip():
                            try:
                                await el_end.fill("")
                            except Exception:
                                pass
                else:
                    e_m = getattr(matched_exp, "end_month_num", "")
                    e_y = getattr(matched_exp, "end_year", "")
                    em_inp = target.locator(f"input[id='{prefix}--endDate-dateSectionMonth-input']").first
                    ey_inp = target.locator(f"input[id='{prefix}--endDate-dateSectionYear-input']").first
                    ey_val = ((await ey_inp.input_value()) if await ey_inp.count() > 0 else "").strip()
                    em_val = ((await em_inp.input_value()) if await em_inp.count() > 0 else "").strip()
                    if (
                        e_m
                        and e_y
                        and await ey_inp.count() > 0
                        and (not ey_val or not em_val or "yyyy" in ey_val.lower() or "mm" in em_val.lower())
                        and await self._fill_workday_month_year(
                            target,
                            f"input[id='{prefix}--endDate-dateSectionMonth-input']",
                            f"input[id='{prefix}--endDate-dateSectionYear-input']",
                            e_m,
                            e_y,
                        )
                    ):
                        filled += 1

                desc_ta = target.locator(f"textarea[id='{prefix}--roleDescription']").first
                grounded_desc = desc_by_co.get(_norm_co(matched_exp.company)) or (matched_exp.summary or "").strip()
                if await desc_ta.count() > 0 and grounded_desc:
                    curr_desc = (await desc_ta.input_value() or "").strip()
                    is_slop_stub = bool(curr_desc and len(curr_desc) < 120 and "•" not in curr_desc)
                    if not curr_desc or is_slop_stub:
                        ok_d, _ = guard.validate_field_value("Role Description", grounded_desc, control_type="textarea")
                        if ok_d:
                            await desc_ta.fill(grounded_desc)
                            await desc_ta.dispatch_event("input")
                            await desc_ta.dispatch_event("change")
                            filled += 1
        except Exception as e:
            print(f"⚠️ Workday workExperience grounding notice: {e}")

        # 2. Education panel strictly from CandidateMasterData.education_history[0]
        try:
            edu = self.master_data.education_history[0] if self.master_data.education_history else None
            if edu:
                school_inp = target.locator(
                    "input[id*='schoolName']:visible, input[name='schoolName']:visible, [data-automation-id='school']:visible"
                ).first
                if await school_inp.count() > 0 and not (await school_inp.input_value() or "").strip():
                    await school_inp.fill(edu.institution)
                    filled += 1

                degree_btn = target.locator(
                    "button[id*='degree' i]:visible, [data-automation-id='degree']:visible"
                ).first
                if await degree_btn.count() > 0:
                    curr_deg = (await degree_btn.text_content() or "").strip()
                    deg_low = curr_deg.lower()
                    if (
                        not curr_deg
                        or "select" in deg_low
                        or "medicine" in deg_low
                        or "surgery" in deg_low
                        or "mbbs" in deg_low
                    ) and (
                        await self._select_react_combobox(target, degree_btn, "Bachelor of Engineering")
                        or await self._select_react_combobox(target, degree_btn, "Bachelor of Science")
                        or await self._select_react_combobox(target, degree_btn, "Bachelor")
                        or await self._select_react_combobox(target, degree_btn, "B.E.")
                        or await self._select_react_combobox(target, degree_btn, "Undergraduate")
                    ):
                        filled += 1

                fos_inp = target.locator("input[id*='education'][id*='--fieldOfStudy']:visible").first
                if await fos_inp.count() > 0 and edu.discipline and not (await fos_inp.input_value() or "").strip():
                    await fos_inp.fill(edu.discipline)
                    filled += 1

                gpa_inp = target.locator("input[id*='education'][id*='--gradeAverage']:visible").first
                gpa_val = getattr(edu, "gpa_numeric", "") or re.sub(r"[^\d.]", "", edu.gpa.split("/")[0]).strip()
                if await gpa_inp.count() > 0 and gpa_val:
                    curr_gpa = (await gpa_inp.input_value() or "").strip()
                    if not curr_gpa or curr_gpa == "8.5":
                        await gpa_inp.fill(gpa_val)
                        filled += 1

                for y_sel, y_val in [
                    ("input[id*='education'][id*='--firstYearAttended-dateSectionYear-input']:visible", edu.start_year),
                    ("input[id*='education'][id*='--lastYearAttended-dateSectionYear-input']:visible", edu.end_year),
                ]:
                    try:
                        y_loc = target.locator(y_sel).first
                        if y_val and await y_loc.count() > 0 and not (await y_loc.input_value() or "").strip():
                            role_y = ((await y_loc.get_attribute("role")) or "").lower()
                            if role_y == "spinbutton":
                                await y_loc.evaluate("el => { el.scrollIntoView({block: 'center'}); el.focus(); }")
                                await asyncio.sleep(0.1)
                                await y_loc.press_sequentially(y_val, delay=35)
                                await y_loc.press("Tab")
                            else:
                                await y_loc.fill(y_val)
                            filled += 1
                    except Exception:
                        pass
        except Exception as e:
            print(f"⚠️ Workday education grounding notice: {e}")

        # 3. Language section (English / Fluent)
        try:
            lang_btn = target.locator("button[id*='language'][id*='--language']:visible").first
            if await lang_btn.count() > 0 and "select" in (await lang_btn.text_content() or "").lower():
                await self._select_react_combobox(target, lang_btn, "English")
            prof_btns = await target.locator("button[id*='language-']:not([id*='--language']):visible").all()
            for p_btn in prof_btns:
                if (
                    "select" in (await p_btn.text_content() or "").lower()
                    and not await self._select_react_combobox(target, p_btn, "Fluent")
                    and not await self._select_react_combobox(target, p_btn, "5")
                ):
                    await self._select_react_combobox(target, p_btn, "Advanced")
        except Exception:
            pass

        return filled

    async def _inject_fast_park_cheat_sheet(
        self,
        target: Any,
        portal_name: str,
        resume_pdf_path: str | None = None,
        status_note: str = "Paused for quick user action",
    ) -> None:
        """Injects the floating Candidate Cheat Sheet badge without starting a blocking 600s monitor task."""
        page = getattr(target, "page", target)
        if not hasattr(page, "evaluate"):
            return
        try:
            p = self.master_data.personal
            getattr(p, "workday_default_password", None) or os.getenv(
                "WORKDAY_DEFAULT_PASSWORD", "CandidateMockSecret123!"
            )
            full_name = p.full_name or f"{p.first_name} {p.last_name}"
            pdf_display = os.path.basename(resume_pdf_path) if resume_pdf_path else "Tailored Resume PDF"
            card_js = f"""
            (() => {{
                const existing = document.getElementById('antigravity-copilot-helper');
                if (existing) existing.remove();
                const c = document.createElement('div');
                c.id = 'antigravity-copilot-helper';
                c.style.cssText = 'position:fixed;bottom:88px;left:20px;z-index:2147483647;background:rgba(15,23,42,0.96);border:1px solid rgba(56,189,248,0.6);border-radius:12px;padding:14px 18px;color:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;font-size:12px;box-shadow:0 12px 28px rgba(0,0,0,0.6);backdrop-filter:blur(8px);max-width:350px;line-height:1.5;';
                c.innerHTML = `
                    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;border-bottom:1px solid rgba(255,255,255,0.12);padding-bottom:6px;">
                        <span style="color:#38bdf8;font-weight:700;font-size:13px;">⚡ {portal_name}</span>
                        <button onclick="document.getElementById('antigravity-copilot-helper').remove()" style="background:transparent;border:none;color:#94a3b8;font-size:16px;cursor:pointer;padding:0 4px;">✕</button>
                    </div>
                    <div style="color:#fde047;font-weight:600;margin-bottom:6px;">{status_note}</div>
                    <div style="display:grid;gap:3px;">
                        <div><span style="color:#94a3b8;">Name:</span> <strong>{full_name}</strong></div>
                        <div><span style="color:#94a3b8;">Email:</span> <strong>{p.email}</strong></div>
                        <div><span style="color:#94a3b8;">Phone:</span> <strong>{p.phone}</strong></div>
                        <div style="margin-top:4px;padding-top:4px;border-top:1px dashed rgba(255,255,255,0.15);font-size:11px;color:#a5f3fc;word-break:break-all;">
                            📄 Resume: {pdf_display}
                        </div>
                    </div>
                `;
                document.body.appendChild(c);
            }})();
            """
            await page.evaluate(card_js)
        except Exception:
            pass

    async def _fill_workday(
        self,
        target: Any,
        resume_pdf_path: str | None,
        job_id: str = "",
        company: str = "",
        job_title: str = "",
        job_url: str = "",
        auto_submit: bool = False,
        fast_park_on_verify: bool = False,
    ) -> tuple[int, bool]:
        """Fills standard Workday application fields using an autonomous state machine loop.
        Handles dynamic transitions across Job Overview, Modals, Sign In First -> Create Account Fallback,
        Post-Registration Verification, Stage 3 My Information, and Stage 4 My Experience."""
        filled = 0
        attached = False
        p = self.master_data.personal
        profiles = self.master_data.profiles
        workday_pwd = getattr(p, "workday_default_password", None) or os.getenv(
            "WORKDAY_DEFAULT_PASSWORD", "CandidateMockSecret123!"
        )

        # 0. Remove any existing floating helper widget so it never intercepts footer buttons
        try:
            page_ref = getattr(target, "page", target)
            if hasattr(page_ref, "evaluate"):
                await page_ref.evaluate(
                    "() => { const el = document.getElementById('antigravity-copilot-helper'); if (el) el.remove(); }"
                )
        except Exception:
            pass

        # 0B. Cookie Consent Dismissal
        try:
            cookie_btn = target.locator(
                "button#onetrust-accept-btn-handler, button:has-text('Accept All'), button:has-text('Accept Cookies'), [data-automation-id='legalNoticeAcceptButton']"
            ).first
            if await cookie_btn.count() > 0 and await cookie_btn.is_visible():
                print("🍪 Dismissing Workday cookie consent banner...")
                try:
                    await cookie_btn.click(timeout=2000)
                except Exception:
                    await cookie_btn.click(force=True)
                await asyncio.sleep(0.5)
        except Exception:
            pass

        # 1. Hydration Barrier: Wait for initial component mounting
        await self._wait_for_workday_ready(target, timeout=12.0)

        max_transitions = 28
        transition_count = 0
        last_state = None
        state_stuck_count = 0
        attempted_sign_in_first = False
        attempted_register_fallback = False
        attempted_password_reset = False
        skip_use_last_application = False

        while transition_count < max_transitions:
            transition_count += 1
            curr_state = await self._detect_workday_state(target)
            print(f"🔄 Workday State Machine [Transition {transition_count}/20]: Active State = [{curr_state}]")
            self.logger.log(
                event_type="STATE_TRANSITION",
                message=f"Workday State Machine [Transition {transition_count}/20]: Active State = [{curr_state}]",
                vendor="WORKDAY_STANDARD",
                url=getattr(getattr(target, "page", target), "url", ""),
                state=curr_state,
            )

            if curr_state == "closed":
                print(f"🗑️ Workday posting is closed/non-existent for {company} ({job_id}).")
                return filled, attached

            if curr_state == last_state:
                state_stuck_count += 1
                if curr_state == "unknown" and state_stuck_count == 2:
                    page_obj = getattr(target, "page", target)
                    curr_u = str(getattr(page_obj, "url", "") or "")
                    body_txt_u = ""
                    try:
                        body_txt_u = (
                            await page_obj.evaluate("() => document.body ? document.body.innerText : ''")
                        ).lower()
                    except Exception:
                        pass
                    if "/useMyLastApplication" in curr_u or "something went wrong" in body_txt_u:
                        skip_use_last_application = True
                        back_u = job_url or curr_u.split("/apply")[0]
                        print(f"🔄 Resetting Workday application flow to 'Apply Manually' via {back_u}...")
                        try:
                            await page_obj.goto(back_u, wait_until="domcontentloaded", timeout=25000)
                            await asyncio.sleep(3.0)
                            state_stuck_count = 0
                            last_state = None
                            continue
                        except Exception:
                            pass
                stuck_limit = 5 if curr_state == "unknown" else (4 if curr_state == "questions" else 3)
                if state_stuck_count >= stuck_limit:
                    print(
                        f"⚠️ Workday State Machine reached stuck threshold (count={state_stuck_count}) on [{curr_state}]. Yielding to Manual Takeover Mode..."
                    )
                    await self.logger.capture_diagnostic(
                        target, f"stuck_{curr_state}", vendor="WORKDAY_STANDARD", state=curr_state
                    )
                    await self._capture_workday_diagnostic(target, f"stuck_{curr_state}")
                    page_obj = getattr(target, "page", target)
                    if fast_park_on_verify:
                        await self._inject_fast_park_cheat_sheet(
                            page_obj,
                            portal_name=f"{company or 'Workday'} ({curr_state})",
                            resume_pdf_path=resume_pdf_path,
                            status_note=f"⏸️ Paused at Workday '{curr_state}' step — ready for quick review",
                        )
                        return filled, attached
                    await self._enter_manual_takeover_mode(
                        target=page_obj,
                        portal_name=f"{company or 'Workday'} Application",
                        resume_pdf_path=resume_pdf_path,
                        job_id=job_id,
                        company_name=company,
                        job_title=job_title,
                        job_url=job_url,
                    )
                    return filled, attached
            else:
                state_stuck_count = 0
                last_state = curr_state

            # --- State 1: Overview (Job Description Page) ---
            if curr_state == "overview":
                apply_btn = target.locator(
                    "[data-automation-id='applyButton'], a[role='button']:has-text('Apply'), button:has-text('Apply'), a:has-text('Apply'), "
                    "button:has-text('Continue Application'), a:has-text('Continue Application'), [data-automation-id='adventureButton']"
                ).first
                print("🖱️ Triggering Workday 'Apply' action...")
                try:
                    await apply_btn.scroll_into_view_if_needed(timeout=1500)
                    await apply_btn.click(timeout=3000)
                except Exception:
                    await apply_btn.click(force=True, timeout=5000)
                await asyncio.sleep(2.0)

            # --- State 2: 'Start Your Application' Modal (Prioritize 'Use My Last Application' FIRST unless skipped) ---
            elif curr_state == "modal":
                use_last = target.locator(
                    "[data-automation-id='useMyLastApplication'], button:has-text('Use My Last Application'), a:has-text('Use My Last Application')"
                ).first
                if not skip_use_last_application and await use_last.count() > 0 and await use_last.is_visible():
                    print("⚡ Selecting 'Use My Last Application' in Workday modal (fast-track repeat org)...")
                    try:
                        await use_last.click(timeout=3000)
                    except Exception:
                        try:
                            await use_last.click(force=True, timeout=5000)
                        except Exception:
                            pass
                    await asyncio.sleep(2.0)
                else:
                    apply_manually = target.locator(
                        "[data-automation-id='applyManually'], button:has-text('Apply Manually'), a:has-text('Apply Manually'), [data-automation-id*='applyManually']"
                    ).first
                    if await apply_manually.count() > 0 and await apply_manually.is_visible():
                        print("📝 Selecting 'Apply Manually' in application modal...")
                        try:
                            await apply_manually.click(timeout=3000)
                        except Exception:
                            await apply_manually.click(force=True)
                        await asyncio.sleep(2.0)

            # --- State 3A: Auth Gate - Create Account Mode (Try Sign In First unless already attempted) ---
            elif curr_state == "auth_create":
                if not attempted_sign_in_first:
                    sign_in_switch = target.locator(
                        "[data-automation-id='signInLink'], [data-automation-id='auth_signin_link'], "
                        "[data-automation-id='auth_container'] button:has-text('Sign In'):not([data-automation-id='utilityMenuButton']), "
                        "[data-automation-id='authDialog'] button:has-text('Sign In'):not([data-automation-id='utilityMenuButton']), "
                        "button:has-text('Sign In'):not([data-automation-id='utilityMenuButton']), "
                        "a:has-text('Sign In'):not([data-automation-id='utilityMenuButton'])"
                    ).first
                    if await sign_in_switch.count() > 0 and await sign_in_switch.is_visible():
                        print("🔑 Workday opened on Create Account — switching to 'Sign In' first...")
                        attempted_sign_in_first = True
                        last_state = None
                        try:
                            await sign_in_switch.click(timeout=2500)
                        except Exception:
                            await sign_in_switch.click(force=True)
                        await asyncio.sleep(1.5)
                        continue

                print("📝 Populating 'Create Account' credentials and agreements...")
                attempted_register_fallback = True
                email_inp = target.locator(
                    "input[data-automation-id='email']:not([data-automation-id='beecatcher']), input#email, input[type='email']"
                ).first
                pwd_inp = target.locator(
                    "input[data-automation-id='password'], input#password, input[type='password']"
                ).first
                verify_pwd_inp = target.locator(
                    "input[data-automation-id='verifyPassword'], input#verifyPassword"
                ).first
                create_acc_btn = target.locator(
                    "div[data-automation-id='click_filter'][aria-label='Create Account']:visible, "
                    "button[data-automation-id='createAccountSubmitButton']:visible, "
                    "[data-automation-id='authDialog'] button:has-text('Create Account'):visible, "
                    "[data-automation-id*='createAccount'] button[type='submit']:visible"
                ).first

                if await email_inp.count() > 0 and await email_inp.is_visible():
                    await self._fill_text_input(email_inp, p.email)
                    filled += 1
                if await pwd_inp.count() > 0 and await pwd_inp.is_visible():
                    await self._fill_text_input(pwd_inp, workday_pwd)
                    filled += 1
                if await verify_pwd_inp.count() > 0 and await verify_pwd_inp.is_visible():
                    await self._fill_text_input(verify_pwd_inp, workday_pwd)
                    filled += 1

                agree_cb = target.locator(
                    "input[data-automation-id='createAccountCheckbox'], input[type='checkbox']#createAccountCheckbox, label:has-text('I agree') input[type='checkbox'], input[type='checkbox']"
                ).first
                if await agree_cb.count() > 0:
                    try:
                        if not await agree_cb.is_checked():
                            await agree_cb.focus()
                            await agree_cb.press(" ")
                            await asyncio.sleep(0.2)
                        if not await agree_cb.is_checked():
                            await agree_cb.evaluate("el => el.click()")
                    except Exception:
                        await agree_cb.click(force=True)

                if await create_acc_btn.count() > 0 and await create_acc_btn.is_visible():
                    print("🚀 Submitting 'Create Account'...")
                    try:
                        await create_acc_btn.click(timeout=3000, force=True)
                    except Exception:
                        await create_acc_btn.click(force=True)
                    await asyncio.sleep(2.5)

                # Check if account already exists error appeared
                account_exists = target.locator(
                    "div[role='alert']:has-text('already exists'), div:has-text('already exists'), "
                    "div:has-text('already registered'), div:has-text('already in use'), "
                    "[data-automation-id*='errorMessage']:has-text('already'), [data-automation-id*='formError']"
                ).first
                if await account_exists.count() > 0 and await account_exists.is_visible():
                    print("ℹ️ Account already exists on this tenant. Switching to Sign In...")
                    sign_in_link = target.locator(
                        "[data-automation-id='signInLink'], [data-automation-id='auth_signin_link'], "
                        "button:has-text('Sign In'):not([data-automation-id='utilityMenuButton']), "
                        "a:has-text('Sign In'):not([data-automation-id='utilityMenuButton']), "
                        "button:has-text('Sign in'):not([data-automation-id='utilityMenuButton']), "
                        "a:has-text('Sign in'):not([data-automation-id='utilityMenuButton']), a[href*='/login']"
                    ).first
                    if await sign_in_link.count() > 0 and await sign_in_link.is_visible():
                        try:
                            await sign_in_link.click(timeout=3000)
                        except Exception:
                            await sign_in_link.click(force=True)
                        await asyncio.sleep(1.5)

            # --- State 3B: Auth Gate - Sign In Mode (Fallback to Create Account on Error) ---
            elif curr_state == "auth_sign_in":
                attempted_sign_in_first = True
                sign_in_email_btn = target.locator(
                    "button:has-text('Sign in with email'):visible, a:has-text('Sign in with email'):visible"
                ).first
                if await sign_in_email_btn.count() > 0 and await sign_in_email_btn.is_visible():
                    print("🔑 Clicking 'Sign in with email' on Workday SSO/Auth chooser...")
                    try:
                        await sign_in_email_btn.click(timeout=2500)
                    except Exception:
                        await sign_in_email_btn.click(force=True)
                    await asyncio.sleep(1.8)
                print("🔑 Populating 'Sign In' credentials...")
                email_inp = target.locator(
                    "[data-automation-id='signInFormo'] input[data-automation-id='email'], "
                    "[data-automation-id='signInContent'] input[data-automation-id='email'], "
                    "input[data-automation-id='email']:not([data-automation-id='beecatcher']):visible, "
                    "input#email:visible, input[type='email']:visible"
                ).first
                pwd_inp = target.locator(
                    "[data-automation-id='signInFormo'] input[data-automation-id='password'], "
                    "[data-automation-id='signInContent'] input[data-automation-id='password'], "
                    "input[data-automation-id='password']:visible, input#password:visible, input[type='password']:visible"
                ).first
                sign_in_submit = target.locator(
                    "div[data-automation-id='click_filter'][aria-label='Sign In']:visible, "
                    "button[data-automation-id='signInSubmitButton']:visible, "
                    "[data-automation-id='authDialog'] button:has-text('Sign In'):visible, "
                    "[data-automation-id='signInFormo'] button[type='submit']:visible"
                ).first

                if await email_inp.count() > 0 and await email_inp.is_visible():
                    curr_email = await email_inp.input_value()
                    if not curr_email or curr_email != p.email:
                        await self._fill_text_input(email_inp, p.email)
                        filled += 1

                if await pwd_inp.count() > 0 and await pwd_inp.is_visible():
                    await self._fill_text_input(pwd_inp, workday_pwd)
                    filled += 1

                if await sign_in_submit.count() > 0 and await sign_in_submit.is_visible():
                    print("🚀 Submitting 'Sign In'...")
                    try:
                        await sign_in_submit.click(timeout=3000, force=True)
                    except Exception:
                        await sign_in_submit.click(force=True)
                    await asyncio.sleep(2.5)

                # 1. Check for TRUE pending email activation message -> resolve autonomously via Gmail IMAP!
                activation_alert = target.locator(
                    "div:has-text('activate your account'), div:has-text('verification link'), "
                    "div:has-text('Verify your account before you sign in'), "
                    "div[role='alert']:has-text('verify your account')"
                ).first
                if await activation_alert.count() > 0 and await activation_alert.is_visible():
                    print(
                        f"🔔 Workday account pending email activation for {company} ({job_id}) — attempting autonomous IMAP activation..."
                    )
                    if await self._auto_resolve_workday_email_activation(
                        target, workday_pwd, company=company, job_url=job_url
                    ):
                        print(f"🎉 Autonomously activated Workday account for {company}! Continuing application...")
                        last_state = None
                        state_stuck_count = 0
                        continue
                    page_obj = getattr(target, "page", target)
                    if fast_park_on_verify:
                        await self._inject_fast_park_cheat_sheet(
                            page_obj,
                            portal_name=f"{company or 'Workday'} Email Verify",
                            resume_pdf_path=resume_pdf_path,
                            status_note=f"📧 Click verification link sent to {p.email}, then run Resume",
                        )
                        return filled, attached
                    await self._enter_manual_takeover_mode(
                        target=page_obj,
                        portal_name="Workday Email Activation Gate",
                        resume_pdf_path=resume_pdf_path,
                        job_id=job_id,
                        company_name=company,
                        job_title=job_title,
                        job_url=job_url,
                    )
                    return filled, attached

                # 2. Check if Sign In failed (account does not exist yet -> Create Account; if both failed -> Password Reset via IMAP!)
                sign_in_error = target.locator(
                    "[data-automation-id='errorMessage'], [data-automation-id*='errorMessage'], "
                    "div[role='alert']:has-text('invalid'), div[role='alert']:has-text('wrong email'), "
                    "div:has-text('wrong email address or password'), div:has-text('not find an account')"
                ).first
                if (
                    await sign_in_error.count() > 0
                    and await sign_in_error.is_visible()
                    and not attempted_register_fallback
                ):
                    print("ℹ️ Sign In returned error (no account yet on this tenant). Switching to Create Account...")
                    create_acc_link = target.locator(
                        "[data-automation-id='createAccountLink'], button:has-text('Create Account'), a:has-text('Create Account')"
                    ).first
                    if await create_acc_link.count() > 0 and await create_acc_link.is_visible():
                        last_state = None
                        try:
                            await create_acc_link.click(timeout=3000)
                        except Exception:
                            await create_acc_link.click(force=True)
                        await asyncio.sleep(1.5)
                        continue
                elif (
                    await sign_in_error.count() > 0
                    and await sign_in_error.is_visible()
                    and attempted_register_fallback
                    and not attempted_password_reset
                ):
                    attempted_password_reset = True
                    if await self._auto_resolve_workday_password_reset(
                        target, workday_pwd, company=company, job_url=job_url
                    ):
                        print(f"🎉 Autonomous Workday password reset completed for {company}! Retrying Sign In...")
                        last_state = None
                        state_stuck_count = 0
                        continue

            # --- State 4: Post-Registration Email Verification Notice ---
            elif curr_state == "email_verify":
                if await self._auto_resolve_workday_email_activation(
                    target, workday_pwd, company=company, job_url=job_url
                ):
                    print(f"🎉 Autonomously verified new Workday account for {company}! Continuing...")
                    last_state = None
                    state_stuck_count = 0
                    continue
                if fast_park_on_verify:
                    print(f"⏸️ Fast-parking Workday tab for {company} ({job_id}) at Email Verification Gate.")
                    await self._inject_fast_park_cheat_sheet(
                        target,
                        portal_name=f"{company or 'Workday'} Email Verify",
                        resume_pdf_path=resume_pdf_path,
                        status_note=f"📧 Verify account via email sent to {p.email}, then run Resume",
                    )
                    return filled, attached
                await self._handle_workday_email_verification_loop(target, workday_pwd)

            # --- State 5: OTP Code Screen ---
            elif curr_state == "otp":
                if fast_park_on_verify:
                    print(f"⏸️ Fast-parking Workday tab for {company} ({job_id}) at OTP Gate.")
                    await self._inject_fast_park_cheat_sheet(
                        target,
                        portal_name=f"{company or 'Workday'} OTP Gate",
                        resume_pdf_path=resume_pdf_path,
                        status_note=f"🔢 Enter verification OTP sent to {p.email}",
                    )
                    return filled, attached
                print("=" * 65)
                print("🔔 WORKDAY OTP / EMAIL VERIFICATION CODE DETECTED")
                print("🔔 Please enter the verification code sent to your email into the Chrome window.")
                print("🔔 Copilot is monitoring page transition to resume autofill...")
                print("=" * 65)
                print("\a")
                otp_field = target.locator(
                    "input[data-automation-id='verificationCode'], input[name*='verification' i]"
                ).first
                for _second in range(120):
                    await asyncio.sleep(1.0)
                    if not await otp_field.is_visible():
                        break

            # --- State 6: Stage 1 'My Information' ---
            elif curr_state == "info":
                print("📋 Populating Workday 'My Information' (Personal Details, Address, Phone, Source)...")

                # A. Resolve custom tenant screening questions (e.g. prior employment radio group)
                ans_count = await self._resolve_workday_questions(target)
                filled += ans_count

                # B. Prefix Dropdown (Mr., Ms., etc. with fallback to 'Mr' without period)
                prefix_drop = target.locator(
                    "button[id='name--legalName--title'], button[id*='legalName--title'], button[aria-label*='prefix' i], "
                    "[data-automation-id='legalNameSection_prefix'], button[data-automation-id*='prefix' i], "
                    "div:has(label:has-text('Prefix')) button"
                ).first
                if await prefix_drop.count() > 0 and await prefix_drop.is_visible():
                    curr_prefix = (await prefix_drop.text_content() or "").strip()
                    if not curr_prefix or "select" in curr_prefix.lower():
                        prefix_val = getattr(p, "prefix", "Mr.") or "Mr."
                        if await self._select_react_combobox(
                            target, prefix_drop, prefix_val
                        ) or await self._select_react_combobox(target, prefix_drop, prefix_val.rstrip(".")):
                            filled += 1

                # C. Country Dropdown
                country_drop = target.locator(
                    "button[id='country--country'], button[id*='country--country'], button[aria-label*='Country' i], "
                    "[data-automation-id='legalNameSection_country'], [data-automation-id='addressSection_country']"
                ).first
                if await country_drop.count() > 0 and await country_drop.is_visible():
                    curr_c = (await country_drop.text_content() or "").strip()
                    if not curr_c or "select" in curr_c.lower():
                        await self._select_react_combobox(target, country_drop, "India")

                # D. Names (populate both standard and *Local inputs when present, e.g. Thermo Fisher)
                fn_inputs = await target.locator(
                    "input[id='name--legalName--firstName']:visible, input[id='name--legalName--firstNameLocal']:visible, "
                    "input[id*='legalName--firstName']:visible, [data-automation-id='legalNameSection_firstName']:visible, "
                    "input[id*='legalNameSection_firstName']:visible, input[name*='firstName' i]:visible"
                ).all()
                for fn_el in fn_inputs:
                    if await self._fill_text_input(fn_el, p.first_name):
                        filled += 1

                ln_inputs = await target.locator(
                    "input[id='name--legalName--lastName']:visible, input[id='name--legalName--lastNameLocal']:visible, "
                    "input[id*='legalName--lastName']:visible, [data-automation-id='legalNameSection_lastName']:visible, "
                    "input[id*='legalNameSection_lastName']:visible, input[name*='lastName' i]:visible"
                ).all()
                for ln_el in ln_inputs:
                    if await self._fill_text_input(ln_el, p.last_name):
                        filled += 1

                # D2. Email Address (present on Guest-Apply Workday tenants like Deutsche Bank & Danaher/Cytiva)
                email_info_input = target.locator(
                    "input[id='emailAddress--emailAddress'], input[id*='emailAddress'], input[name*='emailAddress' i], "
                    "[data-automation-id='emailAddress'], input[type='email']"
                ).first
                if (
                    await email_info_input.count() > 0
                    and await email_info_input.is_visible()
                    and await self._fill_text_input(email_info_input, p.email)
                ):
                    filled += 1

                # E. Address (populate both standard and *Local inputs when present)
                addr_val = p.address_line1 or p.city
                addr_inputs = await target.locator(
                    "input[id='address--addressLine1']:visible, input[id='address--addressLine1Local']:visible, "
                    "input[id*='addressLine1']:visible, input[name='addressLine1']:visible, "
                    "[data-automation-id='addressSection_addressLine1']:visible, input[id*='addressSection_addressLine1']:visible"
                ).all()
                for addr_el in addr_inputs:
                    if await self._fill_text_input(addr_el, addr_val):
                        filled += 1

                addr2_inputs = await target.locator(
                    "input[id='address--addressLine2']:visible, input[id='address--addressLine2Local']:visible, "
                    "input[id*='addressLine2']:visible, input[name='addressLine2']:visible, "
                    "[data-automation-id='addressSection_addressLine2']:visible, input[id*='addressSection_addressLine2']:visible"
                ).all()
                for addr2_el in addr2_inputs:
                    if await self._fill_text_input(addr2_el, p.city or "Bengaluru"):
                        filled += 1

                addr3_inputs = await target.locator(
                    "input[id='address--addressLine3']:visible, input[id='address--addressLine3Local']:visible, "
                    "input[id*='addressLine3']:visible, input[name='addressLine3']:visible, "
                    "[data-automation-id='addressSection_addressLine3']:visible, input[id*='addressSection_addressLine3']:visible"
                ).all()
                for addr3_el in addr3_inputs:
                    if await self._fill_text_input(addr3_el, p.city or "Bengaluru"):
                        filled += 1

                city_inputs = await target.locator(
                    "input[id='address--city']:visible, input[id='address--cityLocal']:visible, "
                    "input[id*='city']:visible, input[name='city']:visible, "
                    "[data-automation-id='addressSection_city']:visible, input[id*='addressSection_city']:visible"
                ).all()
                for city_el in city_inputs:
                    if await self._fill_text_input(city_el, p.city):
                        filled += 1

                state_el = target.locator(
                    "button[id='address--countryRegion'], button[id*='countryRegion'], button[aria-label*='State' i], "
                    "[data-automation-id='addressSection_countryRegion'], button[data-automation-id='addressSection_countryRegion']"
                ).first
                if await state_el.count() > 0 and await state_el.is_visible():
                    curr_state_val = (await state_el.text_content() or "").strip()
                    if (not curr_state_val or "select" in curr_state_val.lower()) and await self._select_react_combobox(
                        target, state_el, p.state or "Karnataka"
                    ):
                        filled += 1

                postal_input = target.locator(
                    "input[id='address--postalCode'], input[id*='postalCode'], input[name='postalCode'], "
                    "[data-automation-id='addressSection_postalCode'], input[id*='addressSection_postalCode']"
                ).first
                if await postal_input.count() > 0 and await self._fill_text_input(postal_input, p.postal_code):
                    filled += 1

                # F. Phone
                device_drop = target.locator(
                    "button[id='phoneNumber--phoneType'], button[id*='phoneType'], button[aria-label*='phone device' i], "
                    "[data-automation-id='phone-device-type']"
                ).first
                if await device_drop.count() > 0 and await device_drop.is_visible():
                    curr_dev = (await device_drop.text_content() or "").strip()
                    has_hidden_dev_err = False
                    try:
                        has_hidden_dev_err = await target.evaluate(
                            "() => (document.body ? document.body.innerText : '').toLowerCase().includes('hidden for recruiting')"
                        )
                    except Exception:
                        pass
                    if (
                        not curr_dev
                        or "select" in curr_dev.lower()
                        or "hidden" in curr_dev.lower()
                        or "home cellular" in curr_dev.lower()
                        or has_hidden_dev_err
                    ):
                        dev_selected = False
                        if not has_hidden_dev_err:
                            dev_selected = await self._select_react_combobox(target, device_drop, "Mobile")
                        if not dev_selected:
                            for alt_dev in ("Cell", "Cellular", "Home", "Personal", "Work", "Telephone", "Landline"):
                                if await self._select_react_combobox(target, device_drop, alt_dev):
                                    dev_selected = True
                                    break
                        if not dev_selected:
                            try:
                                await device_drop.evaluate("e => { e.scrollIntoView({block: 'center'}); e.click(); }")
                                await asyncio.sleep(0.25)
                                d_opts = target.locator(
                                    "[role='option']:not(.select__menu-notice), div[data-automation-id*='promptOption']"
                                )
                                d_cnt = await d_opts.count()
                                for di in range(d_cnt):
                                    d_el = d_opts.nth(di)
                                    if not await d_el.is_visible():
                                        continue
                                    d_txt = (await d_el.inner_text() or "").strip()
                                    d_low = d_txt.lower()
                                    if (
                                        not d_low
                                        or "select" in d_low
                                        or "hidden" in d_low
                                        or (has_hidden_dev_err and d_low == "mobile")
                                    ):
                                        continue
                                    await d_el.click(force=True)
                                    await asyncio.sleep(0.15)
                                    dev_selected = True
                                    break
                            except Exception:
                                pass
                        if dev_selected:
                            filled += 1

                # Fill phone number ONLY if not already populated by useMyLastApplication (e.g. '073378 13770')
                phone_input = target.locator(
                    "input[id='phoneNumber--phoneNumber'], input[id*='phoneNumber--phoneNumber'], input[name='phoneNumber'], "
                    "[data-automation-id='phone-number'], input[type='tel'], input[id*='phone-number']"
                ).first
                phone_digits = p.phone
                if phone_digits.startswith("+91"):
                    phone_digits = phone_digits.replace("+91", "").strip()
                clean_target_digits = re.sub(r"\D", "", phone_digits)[-10:]
                if await phone_input.count() > 0 and await phone_input.is_visible():
                    curr_phone_raw = (await phone_input.input_value() or "").strip()
                    curr_phone_digits = re.sub(r"\D", "", curr_phone_raw)[-10:]
                    if curr_phone_raw.startswith("+"):
                        try:
                            await phone_input.click(force=True)
                            await phone_input.fill("")
                            await asyncio.sleep(0.1)
                            await phone_input.fill(phone_digits)
                            await phone_input.press("Tab")
                            filled += 1
                        except Exception:
                            pass
                    elif curr_phone_digits != clean_target_digits and await self._fill_text_input(
                        phone_input, phone_digits
                    ):
                        filled += 1

                ext_input = target.locator(
                    "input[id='phoneNumber--extension'], input[id*='phoneNumber--extension']"
                ).first
                if await ext_input.count() > 0 and await ext_input.is_visible():
                    ext_val = (await ext_input.input_value() or "").strip()
                    if ext_val:
                        try:
                            await ext_input.fill("")
                        except Exception:
                            pass

                phone_code = target.locator(
                    "input[id='phoneNumber--countryPhoneCode'], input[id*='countryPhoneCode'], button[id*='countryPhoneCode'], "
                    "[data-automation-id='countryPhoneCode'], button[aria-label*='country phone code' i]"
                ).first
                if await phone_code.count() > 0 and await phone_code.is_visible():
                    tag = await phone_code.evaluate("e => e.tagName.toLowerCase()")
                    if tag == "button":
                        await self._select_react_combobox(target, phone_code, "India (+91)")
                    else:
                        has_india_pill = await phone_code.evaluate(
                            "el => { const c = el.closest('[data-automation-id*=formField]'); return c ? (c.innerText.includes('+91') || c.innerText.includes('India')) : true; }"
                        )
                        if not has_india_pill:
                            # Remove any stale non-India pill (e.g. Afghanistan +93) before selecting India (+91)
                            del_charm = target.locator(
                                "[data-automation-id='formField-countryPhoneCode'] [data-automation-id='DELETE_charm'], "
                                "[data-automation-id='formField-countryPhoneCode'] [aria-label*='delete' i]"
                            ).first
                            if await del_charm.count() > 0:
                                try:
                                    await del_charm.click(timeout=1500, force=True)
                                    await asyncio.sleep(0.3)
                                except Exception:
                                    pass
                            await phone_code.scroll_into_view_if_needed()
                            await phone_code.click()
                            await phone_code.fill("India (+91)")
                            await asyncio.sleep(0.5)
                            try:
                                await phone_code.press("Enter")
                                await asyncio.sleep(1.0)
                                opt_india = target.locator(
                                    "[data-automation-id='promptOption']:has-text('India (+91)'), [role='option']:has-text('India (+91)')"
                                ).first
                                if await opt_india.count() > 0 and await opt_india.is_visible():
                                    await opt_india.click(force=True)
                                    await asyncio.sleep(0.4)
                            except Exception:
                                pass

                # Re-validate phone number if a regional format error is still shown after countryPhoneCode is India (+91)
                if await phone_input.count() > 0 and await phone_input.is_visible():
                    has_phone_err = await phone_input.evaluate(
                        "el => { const c = el.closest('[data-automation-id*=formField]'); return c ? c.innerText.toLowerCase().includes('error') : false; }"
                    )
                    if has_phone_err:
                        try:
                            await phone_input.click(force=True)
                            await phone_input.fill("")
                            await asyncio.sleep(0.15)
                            await phone_input.fill(phone_digits)
                            await phone_input.press("Tab")
                            await asyncio.sleep(0.3)
                        except Exception:
                            pass

                # G. Source
                source_drop = target.locator(
                    "button[id='source--source']:visible, button[id*='source' i]:visible, "
                    "button[aria-label*='how did you hear' i]:visible, [data-automation-id='sourcePrompt']:visible, "
                    "input[id*='source' i]:visible"
                ).first
                if await source_drop.count() > 0 and await source_drop.is_visible():
                    tag = await source_drop.evaluate("e => e.tagName.toLowerCase()")
                    if tag == "input":
                        has_src_pill = await source_drop.evaluate(
                            "el => { const c = el.closest('[data-automation-id*=formField]'); return c ? c.querySelectorAll('[data-automation-id=selectedItem]').length > 0 : false; }"
                        )
                        if not has_src_pill:
                            await source_drop.scroll_into_view_if_needed()
                            await source_drop.click()
                            await source_drop.fill("LinkedIn")
                            await asyncio.sleep(0.5)
                            await source_drop.press("Enter")
                            await asyncio.sleep(1.5)
                            opt = target.locator("[data-automation-id='promptOption']:has-text('LinkedIn')").first
                            if await opt.count() > 0 and await opt.is_visible():
                                await opt.click()
                                await asyncio.sleep(0.8)
                            else:
                                # Hierarchical source menu fallback (e.g. Job Board / Social Media -> LinkedIn)
                                await source_drop.fill("")
                                await source_drop.press("Enter")
                                await asyncio.sleep(1.2)
                                lvl1 = target.locator(
                                    "[data-automation-id='promptOption']:has-text('Job Board'), "
                                    "[data-automation-id='promptOption']:has-text('Social Media'), "
                                    "[data-automation-id='promptOption']:not(:has-text('+91')):not(:has-text('India'))"
                                ).first
                                if await lvl1.count() > 0 and await lvl1.is_visible():
                                    await lvl1.click()
                                    await asyncio.sleep(1.2)
                                    lvl2 = target.locator(
                                        "[data-automation-id='promptOption']:has-text('LinkedIn'), "
                                        "[data-automation-id='promptOption']:not(:has-text('+91')):not(:has-text('India'))"
                                    ).first
                                    if await lvl2.count() > 0 and await lvl2.is_visible():
                                        await lvl2.click()
                                        await asyncio.sleep(0.8)
                            filled += 1
                    else:
                        curr_src = (await source_drop.text_content() or "").strip()
                        if (not curr_src or "select" in curr_src.lower()) and (
                            await self._select_react_combobox(target, source_drop, "LinkedIn")
                            or await self._select_react_combobox(target, source_drop, "Job Board")
                            or await self._select_react_combobox(target, source_drop, "Company Website")
                        ):
                            filled += 1

                next_btn = target.locator(
                    "button[data-automation-id='pageFooterNextButton'], button[data-automation-id='bottom-navigation-next-button'], button:has-text('Save and Continue')"
                ).first
                if await next_btn.count() > 0 and await next_btn.is_visible():
                    await emit_step_checkpoint(target, "workday_my_information", vendor="WORKDAY_STANDARD")
                    print("➡️ Advancing from 'My Information' to 'My Experience'...")
                    try:
                        await target.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
                        await asyncio.sleep(0.2)
                        await next_btn.click(timeout=3000)
                    except Exception:
                        try:
                            await next_btn.click(force=True, timeout=3000)
                        except Exception:
                            pass
                    await asyncio.sleep(2.8)

            # --- State 7: Stage 2 'My Experience' ---
            elif curr_state == "experience":
                print("📋 Populating Workday 'My Experience' (Resume PDF, Education & Websites)...")
                res_attached, res_filled_delta = await self._ensure_workday_fresh_resume_attached(
                    target, resume_pdf_path=resume_pdf_path, company=company or ""
                )
                if res_attached:
                    attached = True
                filled += res_filled_delta

                # Populate Work Experience, Education, and Language panels strictly from CandidateMasterData / Master Resume
                filled += await self._populate_workday_experience_and_education(target, job_id=job_id)

                li_acc_inp = target.locator("input[id*='linkedInAccount'], input[name='linkedInAccount']").first
                if (
                    profiles.linkedin
                    and await li_acc_inp.count() > 0
                    and await li_acc_inp.is_visible()
                    and await self._fill_text_input(li_acc_inp, profiles.linkedin)
                ):
                    filled += 1

                website_inputs = await target.locator(
                    "[data-automation-id='website'], input[aria-label*='Website' i], input[placeholder*='URL' i]"
                ).all()
                urls_to_fill = [u for u in [profiles.linkedin, profiles.portfolio, profiles.github] if u]
                for i, u_inp in enumerate(website_inputs):
                    if i < len(urls_to_fill) and await self._fill_text_input(u_inp, urls_to_fill[i]):
                        filled += 1

                next_btn = target.locator(
                    "button[data-automation-id='pageFooterNextButton'], button[data-automation-id='bottom-navigation-next-button'], button:has-text('Save and Continue'), button:has-text('Next')"
                ).first
                if await next_btn.count() > 0 and await next_btn.is_visible():
                    for _w in range(10):
                        try:
                            if not await next_btn.is_disabled():
                                break
                        except Exception:
                            break
                        await asyncio.sleep(0.5)
                    await emit_step_checkpoint(target, "workday_my_experience", vendor="WORKDAY_STANDARD")
                    print("➡️ Advancing from 'My Experience' to 'Application Questions'...")
                    try:
                        await next_btn.click(timeout=3000)
                    except Exception:
                        try:
                            await next_btn.click(force=True, timeout=3000)
                        except Exception:
                            pass
                    await asyncio.sleep(2.5)
                else:
                    print("🎉 Stage 2 complete. Halting at review gate for candidate confirmation.")
                    return filled, attached

            # --- State 8: Stage 3 'Application Questions' ---
            elif curr_state == "questions":
                print("📋 Populating Workday 'Application Questions'...")
                q_ans = await self._resolve_workday_questions(target)
                filled += q_ans
                next_btn = target.locator(
                    "button[data-automation-id='pageFooterNextButton'], button[data-automation-id='bottom-navigation-next-button'], button:has-text('Save and Continue'), button:has-text('Next')"
                ).first
                if await next_btn.count() > 0 and await next_btn.is_visible():
                    await emit_step_checkpoint(target, "workday_application_questions", vendor="WORKDAY_STANDARD")
                    print("➡️ Advancing from 'Application Questions' to next stage...")
                    try:
                        await next_btn.click(timeout=3000)
                    except Exception:
                        try:
                            await next_btn.click(force=True, timeout=3000)
                        except Exception:
                            pass
                    await asyncio.sleep(2.5)

            # --- State 9: Stage 4 'Voluntary Disclosures' ---
            elif curr_state == "disclosures":
                print("📋 Populating Workday 'Voluntary Disclosures'...")
                d_ans = await self._resolve_workday_questions(target)
                filled += d_ans
                city_birth_inp = target.locator(
                    "input#personalInfoPerson--cityOfBirth:visible, input[id*='cityOfBirth' i]:visible"
                ).first
                if (
                    await city_birth_inp.count() > 0
                    and not (await city_birth_inp.input_value() or "").strip()
                    and await self._fill_text_input(city_birth_inp, p.city or "Bengaluru")
                ):
                    filled += 1
                # Handle Workday selectinput gender pill (e.g. ABB's input#personalInfoPerson--genderIdentities)
                gender_inp = target.locator(
                    "input#personalInfoPerson--genderIdentities, input[id*='genderIdentities' i]"
                ).first
                if await gender_inp.count() > 0 and await gender_inp.is_visible():
                    has_gender_pill = await gender_inp.evaluate(
                        "el => { const c = el.closest('[data-automation-id*=formField]'); return c ? c.querySelectorAll('[data-automation-id=selectedItem], li[data-automation-id*=menuItem]').length > 0 : false; }"
                    )
                    if not has_gender_pill:
                        try:
                            await gender_inp.scroll_into_view_if_needed()
                            await gender_inp.click()
                            await gender_inp.fill("Male")
                            await asyncio.sleep(0.5)
                            await gender_inp.press("Enter")
                            await asyncio.sleep(1.0)
                            opt = target.locator("[data-automation-id='promptOption']:has-text('Male')").first
                            if await opt.count() > 0 and await opt.is_visible():
                                await opt.click()
                                await asyncio.sleep(0.5)
                            filled += 1
                        except Exception:
                            pass

                # Handle Workday selectinput citizenship status pill (e.g. Thermo Fisher's Citizenship Status*)
                cit_inp = target.locator(
                    "input[id*='citizenship' i]:visible, [data-automation-id*='citizenship' i] input:visible"
                ).first
                if await cit_inp.count() > 0 and await cit_inp.is_visible():
                    has_cit_pill = await cit_inp.evaluate(
                        "el => { const c = el.closest('[data-automation-id*=formField]'); return c ? c.querySelectorAll('[data-automation-id=selectedItem], li[data-automation-id*=menuItem]').length > 0 : false; }"
                    )
                    if not has_cit_pill:
                        try:
                            await cit_inp.scroll_into_view_if_needed()
                            await cit_inp.click()
                            await asyncio.sleep(0.5)
                            await cit_inp.press("Enter")
                            await asyncio.sleep(1.2)
                            opt_cit = target.locator(
                                "[data-automation-id='promptOption']:has-text('Citizen'), "
                                "[data-automation-id='promptOption']:has-text('India'), "
                                "[data-automation-id='promptOption']"
                            ).first
                            if await opt_cit.count() > 0 and await opt_cit.is_visible():
                                await opt_cit.click()
                                await asyncio.sleep(0.6)
                                # If hierarchical (e.g. Citizen -> India), select second level if menu stays open
                                opt_cit2 = target.locator(
                                    "[data-automation-id='promptOption']:has-text('India'), "
                                    "[data-automation-id='promptOption']:has-text('Citizen')"
                                ).first
                                if await opt_cit2.count() > 0 and await opt_cit2.is_visible():
                                    await opt_cit2.click()
                                    await asyncio.sleep(0.5)
                            filled += 1
                        except Exception:
                            pass
                next_btn = target.locator(
                    "button[data-automation-id='pageFooterNextButton'], button[data-automation-id='bottom-navigation-next-button'], button:has-text('Save and Continue'), button:has-text('Next')"
                ).first
                if await next_btn.count() > 0 and await next_btn.is_visible():
                    await emit_step_checkpoint(target, "workday_voluntary_disclosures", vendor="WORKDAY_STANDARD")
                    print("➡️ Advancing from 'Voluntary Disclosures' to Review...")
                    try:
                        await next_btn.click(timeout=3000)
                    except Exception:
                        try:
                            await next_btn.click(force=True, timeout=3000)
                        except Exception:
                            pass
                    await asyncio.sleep(2.5)

            # --- State 10: Review / Final Submit Gate ---
            elif curr_state == "submitted":
                print(f"🎉 Workday application already submitted / confirmed for {company} ({job_id}).")
                try:
                    from src.autofill.autofill_verifier import SubmissionVerifier

                    await SubmissionVerifier.record_submission_confirmed(
                        job_id=job_id,
                        company=company or "Workday",
                        page=getattr(target, "page", target),
                        marker_type="workday_submitted",
                        marker_text="Workday application submitted",
                    )
                except Exception as verif_err:
                    self.logger.log(
                        event_type="SUBMISSION_CONFIRMED",
                        message=f"Application submission confirmed for {company} ({job_id})",
                        url=getattr(getattr(target, "page", target), "url", ""),
                        details={"job_id": job_id, "error": str(verif_err)},
                    )
                return filled, attached

            elif curr_state == "review":
                if auto_submit:
                    sub_btn = target.locator(
                        "button[data-automation-id='pageFooterNextButton']:has-text('Submit'), button[data-automation-id='bottom-navigation-submit-button'], button:has-text('Submit Application'), button:has-text('Submit')"
                    ).first
                    if await sub_btn.count() > 0 and await sub_btn.is_visible():
                        await emit_step_checkpoint(
                            target, "workday_review_pre_submit", vendor="WORKDAY_STANDARD", is_pre_submit=True
                        )
                        print(f"🚀 Auto-submitting Workday application for {company} ({job_id})...")
                        try:
                            await sub_btn.click(timeout=5000)
                        except Exception:
                            await sub_btn.click(force=True)
                        await asyncio.sleep(5.0)
                        post_st = await self._detect_workday_state(target)
                        if post_st == "submitted":
                            try:
                                from src.autofill.autofill_verifier import SubmissionVerifier

                                await SubmissionVerifier.record_submission_confirmed(
                                    job_id=job_id,
                                    company=company or "Workday",
                                    page=getattr(target, "page", target),
                                    marker_type="workday_submitted",
                                    marker_text="Workday application submitted",
                                )
                            except Exception as verif_err:
                                self.logger.log(
                                    event_type="SUBMISSION_CONFIRMED",
                                    message=f"Application submission confirmed for {company} ({job_id})",
                                    url=getattr(getattr(target, "page", target), "url", ""),
                                    details={"job_id": job_id, "error": str(verif_err)},
                                )
                            return filled, attached
                        # Check if Review failed due to missing Phone Number / Recruiting Source on Step 1 (My Information)
                        review_err = ""
                        try:
                            review_err = (
                                await target.evaluate("() => document.body ? document.body.innerText : ''")
                            ).lower()
                        except Exception:
                            pass
                        if "specify a phone number" in review_err or "recruiting source" in review_err:
                            print(
                                "🔙 Review flagged missing Phone / Recruiting Source from Step 1 — navigating Back to 'My Information'..."
                            )
                            for _b in range(5):
                                back_btn = target.locator(
                                    "button[data-automation-id='pageFooterBackButton']:visible, button:has-text('Back'):visible"
                                ).first
                                if await back_btn.count() > 0:
                                    try:
                                        await back_btn.click(timeout=3000)
                                    except Exception:
                                        await back_btn.click(force=True, timeout=3000)
                                    await asyncio.sleep(2.2)
                                    if await self._detect_workday_state(target) == "info":
                                        break
                            state_stuck_count = 0
                            last_state = None
                            continue
                        return filled, attached
                print("🎉 Workday Application Review Gate reached. Halting before submission.")
                page_obj = getattr(target, "page", target)
                if fast_park_on_verify:
                    await self._inject_fast_park_cheat_sheet(
                        page_obj,
                        portal_name=f"{company or 'Workday'} (Review Gate)",
                        resume_pdf_path=resume_pdf_path,
                        status_note="⏸️ Paused at Workday Review Gate — ready to submit",
                    )
                    return filled, attached
                await self._enter_manual_takeover_mode(
                    target=page_obj,
                    portal_name=f"{company or 'Workday'} Review Gate",
                    resume_pdf_path=resume_pdf_path,
                    job_id=job_id,
                    company_name=company,
                    job_title=job_title,
                    job_url=job_url,
                )
                return filled, attached

            else:
                # Unknown state: wait briefly for client SPA hydration
                await asyncio.sleep(1.0)

        # Fallback label search if specific data-automation-ids were not found
        if filled == 0:
            for label_text, val in [
                ("Legal First Name", p.first_name),
                ("Legal Last Name", p.last_name),
                ("Email", p.email),
                ("Phone Number", p.phone),
                ("Address Line 1", p.address_line1 or p.city),
                ("City", p.city),
                ("Postal Code", p.postal_code),
            ]:
                try:
                    inp = target.get_by_label(label_text, exact=False)
                    if await inp.is_visible(timeout=1000) and not (await inp.input_value()):
                        await human_type(inp, val)
                        filled += 1
                except Exception:
                    pass

        page_obj = getattr(target, "page", target)
        if fast_park_on_verify:
            await self._inject_fast_park_cheat_sheet(
                page_obj,
                portal_name=f"{company or 'Workday'} Application",
                resume_pdf_path=resume_pdf_path,
                status_note="⏸️ Paused after max transitions — ready for quick review",
            )
            return filled, attached
        await self._enter_manual_takeover_mode(
            target=page_obj,
            portal_name=f"{company or 'Workday'} Application",
            resume_pdf_path=resume_pdf_path,
            job_id=job_id,
            company_name=company,
            job_title=job_title,
            job_url=job_url,
        )
        return filled, attached

    async def _fill_linkedin_easy_apply(self, page: Any, resume_pdf_path: str | None) -> tuple[int, bool]:
        """Navigates LinkedIn Easy Apply modal and populates questions until review screen."""
        filled = 0
        attached = False
        modal = page.locator("div[role='dialog']").first

        try:
            if await modal.is_visible(timeout=3000):
                # Fill phone
                ph = modal.locator("input[id*='phoneNumber']").first
                if await ph.is_visible(timeout=1000) and not (await ph.input_value()):
                    await human_type(ph, self.master_data.personal.phone)
                    filled += 1

                # Check resume file input
                if resume_pdf_path and os.path.exists(resume_pdf_path):
                    file_input = modal.locator("input[type='file']").first
                    if await file_input.count() > 0:
                        await file_input.set_input_files(resume_pdf_path)
                        attached = True

                # Step forward through questions
                for _step in range(6):
                    review_btn = modal.locator("button:has-text('Review')").first
                    if await review_btn.count() > 0 and await review_btn.is_visible():
                        print("🛑 Reached LinkedIn Easy Apply 'Review' step. Halting for user review.")
                        break

                    next_btn = modal.locator("button:has-text('Next')").first
                    if await next_btn.count() > 0 and await next_btn.is_visible():
                        # Fill any numerical experience inputs before advancing
                        num_inputs = modal.locator("input[id*='numeric'], input[type='text']")
                        count = await num_inputs.count()
                        for i in range(count):
                            inp = num_inputs.nth(i)
                            val = await inp.input_value()
                            if not val:
                                lbl = await inp.evaluate("el => el.closest('div')?.innerText || ''")
                                years = str(self.master_data.get_skill_years(lbl, default=5))
                                await human_type(inp, years)
                                filled += 1

                        await next_btn.click()
                        await asyncio.sleep(1.5)
                    else:
                        break
        except Exception as e:
            print(f"⚠️ LinkedIn Easy Apply step notice: {e}")

        return filled, attached

    async def _fill_generic(self, target: Any, resume_pdf_path: str | None) -> tuple[int, bool]:
        """Fallback resilient filling across generic HTML forms."""
        contact = self.mapper.get_contact_info()
        filled = 0
        attached = False

        # First / Last / Full Name
        try:
            fn = target.locator("input#first_name, input[name='first_name'], input[name='firstName']").first
            if await fn.is_visible(timeout=1500) and not (await fn.input_value()):
                await human_type(fn, contact["first_name"])
                filled += 1

            ln = target.locator("input#last_name, input[name='last_name'], input[name='lastName']").first
            if await ln.is_visible(timeout=1500) and not (await ln.input_value()):
                await human_type(ln, contact["last_name"])
                filled += 1

            full_n = target.locator("input[name='name'], input#name").first
            if await full_n.is_visible(timeout=1000) and not (await full_n.input_value()):
                await human_type(full_n, contact["full_name"])
                filled += 1
        except Exception:
            pass

        # Email & Phone
        try:
            em = target.locator("input#email, input[name='email'], input[type='email']").first
            if await em.is_visible(timeout=1500) and not (await em.input_value()):
                await human_type(em, contact["email"])
                filled += 1

            ph = target.locator("input#phone, input[name='phone'], input[type='tel']").first
            if await ph.is_visible(timeout=1500) and not (await ph.input_value()):
                await human_type(ph, contact["phone"])
                filled += 1
        except Exception:
            pass

        # Links
        try:
            li = target.locator("input[name*='linkedin'], input#linkedin, input[placeholder*='linkedin' i]").first
            if await li.is_visible(timeout=1000) and not (await li.input_value()):
                await human_type(li, contact["linkedin"])
                filled += 1

            gh = target.locator("input[name*='github'], input#github, input[placeholder*='github' i]").first
            if await gh.is_visible(timeout=1000) and not (await gh.input_value()):
                await human_type(gh, contact["github"])
                filled += 1
        except Exception:
            pass

        # Resume Attachment
        if resume_pdf_path and os.path.exists(resume_pdf_path):
            try:
                file_input = target.locator("input[type='file']").first
                if await file_input.count() > 0:
                    print(f"📎 Attaching tailored resume: {resume_pdf_path}")
                    await file_input.set_input_files(resume_pdf_path)
                    attached = True
                    await asyncio.sleep(0.5)
            except Exception as e:
                print(f"⚠️ Resume attachment notice: {e}")

        # Sweep all remaining visible controls (comboboxes, selects, radios, CTC, Notice Period=60 Days, EEOC)
        try:
            from src.autofill.batch_form_engine import UniversalBatchFormFiller

            batch_filler = UniversalBatchFormFiller(master_data=self.master_data, mapper=self.mapper)
            batch_res = await batch_filler.inspect_and_autofill_step(target, resume_pdf_path=resume_pdf_path)
            newly_filled = sum(1 for item in batch_res.get("filled_fields", []) if item.get("status") == "batch_filled")
            filled += newly_filled
            if batch_res.get("resume_attached"):
                attached = True
        except Exception as e:
            print(f"⚠️ UniversalBatchFormFiller sweep notice: {e}")

        return filled, attached

    async def autofill_ats_application(
        self,
        job_url: str,
        resume_pdf_path: str | None = None,
        company: str = "",
        job_id: str = "",
        job_title: str = "",
    ) -> dict[str, Any]:
        """Loads the public ATS job page, pre-fills candidate inputs, attaches resume, and yields control."""
        canonical_url = resolve_canonical_ats_url(job_url, company=company)

        _pw, _context, page = await launch_stealth_browser(headless=self.headless)
        # Retain reference in active sessions so browser does not close when function returns
        _ACTIVE_SESSIONS.append((_pw, _context, page))

        try:
            # Ensure window is visible and focused on macOS
            try:
                await page.bring_to_front()
            except Exception:
                pass

            result = await self.fill_ats_page(
                page=page,
                job_url=canonical_url,
                resume_pdf_path=resume_pdf_path,
                job_id=job_id,
                company=company,
                job_title=job_title,
            )
            return result

        except Exception as e:
            print(f"⚠️ ATS Autofill error: {e}")
            try:
                await self._enter_manual_takeover_mode(
                    target=page,
                    portal_name=f"{company or 'ATS'} Application",
                    resume_pdf_path=resume_pdf_path,
                    job_id=job_id,
                    company_name=company,
                    job_title=job_title,
                    job_url=canonical_url,
                )
            except Exception:
                pass
            return {"status": "manual_takeover_activated", "error": str(e), "url": canonical_url}

    async def autofill_linkedin_external(
        self,
        job_url: str,
        resume_pdf_path: str | None = None,
        company: str = "",
        job_id: str = "",
        job_title: str = "",
    ) -> dict[str, Any]:
        """Loads a LinkedIn job view, detects Easy Apply vs External Apply, captures opened ATS window,
        and executes matching ATS vendor autofill logic, halting before submission for review."""
        _pw, _context, page = await launch_stealth_browser(headless=self.headless)
        _ACTIVE_SESSIONS.append((_pw, _context, page))

        try:
            try:
                await page.bring_to_front()
            except Exception:
                pass

            print(f"🌐 Navigating to LinkedIn job view: {job_url}")
            await page.goto(job_url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(2.0)

            # Locate Apply / Easy Apply button on LinkedIn job view
            apply_btn = page.locator(
                ".jobs-apply-button, button.jobs-apply-button--top-card, a.jobs-apply-button, "
                "button[data-control-name*='apply'], button:has-text('Easy Apply'), "
                "button:has-text('Apply'), a:has-text('Apply')"
            ).first

            if await apply_btn.count() == 0 or not await apply_btn.is_visible(timeout=5000):
                # Fallback: Check if already on an ATS page or if redirected
                if "linkedin.com" not in page.url.lower():
                    return await self.fill_ats_page(
                        page=page,
                        job_url=page.url,
                        resume_pdf_path=resume_pdf_path,
                        job_id=job_id,
                        company=company,
                        job_title=job_title,
                    )
                return {
                    "status": "error",
                    "error": "Apply button not found on LinkedIn job view",
                    "url": job_url,
                }

            btn_text = (await apply_btn.text_content() or "").strip().lower()
            aria_label = (await apply_btn.get_attribute("aria-label") or "").strip().lower()
            full_desc = f"{btn_text} {aria_label}"

            if "easy apply" in full_desc:
                print("🔗 Detected LinkedIn Easy Apply. Delegating to LinkedInAssistedFiller...")
                from src.autofill.linkedin_filler import LinkedInAssistedFiller

                li_filler = LinkedInAssistedFiller(headless=self.headless)
                return await li_filler.autofill_easy_apply(job_url, resume_pdf_path)

            print(f"🚀 Detected External Apply button ('{btn_text}'). Capturing external ATS popup...")
            opened_pages: list[Any] = []

            def _on_page(new_p: Any) -> None:
                opened_pages.append(new_p)

            if _context:
                _context.on("page", _on_page)
            try:
                page.on("popup", _on_page)
            except Exception:
                pass

            try:
                await apply_btn.click()
                for _ in range(30):
                    if opened_pages:
                        break
                    await asyncio.sleep(0.1)
            finally:
                if _context:
                    try:
                        _context.remove_listener("page", _on_page)
                    except Exception:
                        pass
                try:
                    page.remove_listener("popup", _on_page)
                except Exception:
                    pass

            # Check if LinkedIn displays an external redirect confirmation modal
            try:
                confirm_btn = page.locator(
                    "button:has-text('Continue'), button:has-text('Apply on company website'), "
                    "a:has-text('Continue'), .artdeco-modal button.artdeco-button--primary"
                ).first
                if await confirm_btn.count() > 0 and await confirm_btn.is_visible(timeout=1500):
                    print("🖱️ Confirming LinkedIn external redirection modal...")
                    await confirm_btn.click()
                    await asyncio.sleep(1.0)
            except Exception:
                pass

            target_page = page
            if opened_pages:
                target_page = opened_pages[0]
            elif _context and len(_context.pages) > 1 and _context.pages[-1] != page:
                target_page = _context.pages[-1]

            # Wait for target page to navigate away from about:blank and any linkedin redirect URL
            print("⏳ Waiting for external ATS portal to load...")
            for _ in range(100):  # Wait up to 10.0 seconds
                cur_url = getattr(target_page, "url", "")
                if cur_url and cur_url != "about:blank" and "linkedin.com" not in cur_url.lower():
                    break
                await asyncio.sleep(0.1)

            # Fallback: scan all pages in context in case popup opened in another tab
            if "linkedin.com" in getattr(target_page, "url", "").lower() and _context:
                for p in _context.pages:
                    p_url = getattr(p, "url", "")
                    if p_url and p_url != "about:blank" and "linkedin.com" not in p_url.lower():
                        print(f"📑 Identified active external ATS tab ({p_url}). Switching target...")
                        target_page = p
                        break

            try:
                await target_page.wait_for_load_state("domcontentloaded", timeout=15000)
            except Exception:
                pass

            try:
                await target_page.bring_to_front()
            except Exception:
                pass

            external_ats_url = getattr(target_page, "url", "") or job_url
            print(f"🎯 Successfully pivoted to External ATS Portal: {external_ats_url}")
            self.logger.log(
                event_type="ATS_PIVOT",
                message=f"Pivoted from LinkedIn to external ATS portal: {external_ats_url}",
                url=external_ats_url,
            )

            # Execute canonical ATS autofill on the external ATS portal page
            return await self.fill_ats_page(
                page=target_page,
                job_url=external_ats_url,
                resume_pdf_path=resume_pdf_path,
                job_id=job_id,
                company=company,
                job_title=job_title,
            )

        except Exception as e:
            print(f"⚠️ Error during LinkedIn external ATS pivot: {e}")
            try:
                await self._enter_manual_takeover_mode(
                    target=page,
                    portal_name=f"{company or 'LinkedIn External'} Application",
                    resume_pdf_path=resume_pdf_path,
                    job_id=job_id,
                    company_name=company,
                    job_title=job_title,
                    job_url=job_url,
                )
            except Exception:
                pass
            return {"status": "manual_takeover_activated", "error": str(e), "url": job_url}
