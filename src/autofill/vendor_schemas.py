"""Vendor Form Schemas and Candidate Master Data Definitions.

Provides Pydantic models for the canonical candidate profile and verified
DOM selector mappings for Greenhouse, Lever, Ashby, Workday, and LinkedIn Easy Apply.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


class MasterPersonalDetails(BaseModel):
    """Personal contact information."""

    full_name: str
    first_name: str
    last_name: str
    email: str
    phone: str
    phone_country_code: str = "+91"
    address_line1: str = ""
    city: str = "Bengaluru"
    state: str = "Karnataka"
    country: str = "India"
    postal_code: str = "560001"
    location: str = "Bengaluru, Karnataka, India"
    prefix: str = "Mr."
    date_of_birth: str = ""
    workday_default_password: str = "CandidateMockSecret123!"


class MasterProfiles(BaseModel):
    """Professional online profile URLs."""

    linkedin: str = ""
    github: str = ""
    portfolio: str = ""
    twitter: str = ""


class MasterCurrentEmployment(BaseModel):
    """Candidate's current employment."""

    company: str
    title: str
    start_date: str
    is_current: bool = True
    location: str = "Bengaluru, India"


class MasterExperienceItem(BaseModel):
    """Single employment history entry."""

    company: str
    title: str
    start_date: str
    end_date: str | None = None
    is_current: bool = False
    location: str = "Bengaluru, India"
    start_month: str = ""
    start_month_num: str = ""
    start_year: str = ""
    end_month: str = ""
    end_month_num: str = ""
    end_year: str = ""
    bullets: list[str] = Field(default_factory=list)
    summary: str = ""


class MasterEducationItem(BaseModel):
    """Single education history entry."""

    institution: str
    degree: str
    discipline: str
    start_date: str
    end_date: str
    start_month_num: str = ""
    start_year: str = ""
    end_month_num: str = ""
    end_year: str = ""
    gpa: str = ""
    gpa_numeric: str = ""


class MasterLegalAndCompliance(BaseModel):
    """Standard legal compliance questions."""

    at_least_18: bool = True
    authorized_to_work_in_country: bool = True
    require_sponsorship: bool = False
    previously_employed: bool = False
    notice_period_days: int = 60
    notice_period_text: str = "60 Days"
    expected_ctc: str = "27,00,000 INR"
    expected_ctc_numeric: int = 2700000
    expected_ctc_lakhs: str = "27 LPA"
    current_ctc: str = "17,00,000 INR"
    current_ctc_numeric: int = 1700000
    current_ctc_lakhs: str = "17 LPA"
    company_acquaintance: bool = False
    company_acquaintance_details_if_no: str = "NA"
    ai_tools_usage: str = "I design or automate workflows with AI tools (e.g. prompt engineering, building AI bots/agents, automating workflows)"
    ai_acknowledgment: bool = True
    how_did_you_hear: str = "LinkedIn"
    government_official: bool = False
    relative_government_official: bool = False
    conflict_of_interest: bool = False
    senior_referral: bool = False
    data_privacy_receipt_confirmed: bool = True


class MasterVoluntaryEEOC(BaseModel):
    """Demographics and voluntary disclosures."""

    gender: str = "Male"
    race_ethnicity: str = "Asian"
    hispanic_latino: str = "No"
    veteran_status: str = "I am not a protected veteran"
    disability_status: str = "No, I do not have a disability"


class CandidateMasterData(BaseModel):
    """Root model for centralized authentic candidate profile."""

    personal: MasterPersonalDetails
    profiles: MasterProfiles = Field(default_factory=MasterProfiles)
    current_employment: MasterCurrentEmployment
    experience_history: list[MasterExperienceItem] = Field(default_factory=list)
    education_history: list[MasterEducationItem] = Field(default_factory=list)
    skills_years_of_experience: dict[str, Any] = Field(default_factory=dict)
    legal_and_compliance: MasterLegalAndCompliance = Field(default_factory=MasterLegalAndCompliance)
    voluntary_eeoc: MasterVoluntaryEEOC = Field(default_factory=MasterVoluntaryEEOC)

    def get_total_experience_years_int(self, default: int = 7) -> int:
        """Computes clean integer total years of experience (never decimal like '6.8' that integer inputs strip to '68')."""
        from datetime import date

        earliest: date | None = None
        for exp in self.experience_history:
            sd = (exp.start_date or "").strip()
            if len(sd) >= 10:
                try:
                    y, m, d = (int(p) for p in sd[:10].split("-"))
                    dt = date(y, m, d)
                    if earliest is None or dt < earliest:
                        earliest = dt
                except ValueError:
                    pass
        if earliest is not None:
            return max(1, round((date.today() - earliest).days / 365.25))
        raw = self.skills_years_of_experience.get("total_years", default)
        try:
            return max(1, round(float(raw)))
        except (TypeError, ValueError):
            return default

    def get_effective_availability(self, today: Any = None) -> Any:
        """
        Returns the live computed `AvailabilityState` from `src/config.py`
        (config.yaml + optional gitignored availability_override.json), falling back
        cleanly to `self.legal_and_compliance` if config is unavailable.
        """
        from src.config import AvailabilityConfig, compute_effective_availability, get_effective_availability

        try:
            return get_effective_availability(today=today)
        except Exception:
            fallback_days = int(getattr(self.legal_and_compliance, "notice_period_days", 60) or 60)
            return compute_effective_availability(
                AvailabilityConfig(base_notice_days=fallback_days),
                today=today,
            )

    def get_skill_years(self, skill_name: str, default: int = 5) -> int:
        """Finds numerical integer years of experience for a skill query."""
        skill_lower = skill_name.strip().lower()
        if skill_lower in ("total", "total_years", "overall", "years_of_experience"):
            return self.get_total_experience_years_int(default=default)
        if skill_lower in self.skills_years_of_experience:
            val = self.skills_years_of_experience[skill_lower]
            return round(float(val)) if isinstance(val, (int, float)) else default
        for key, val in self.skills_years_of_experience.items():
            if key in skill_lower or skill_lower in key:
                return round(float(val)) if isinstance(val, (int, float)) else default
        return default


def load_candidate_master_data(file_path: Path | str | None = None) -> CandidateMasterData:
    """Loads and parses the candidate master data from disk."""
    if file_path is None:
        target = Path("data/profile/candidate_master_data.json")
    else:
        target = Path(file_path)

    if not target.exists():
        raise FileNotFoundError(f"Candidate master profile not found at {target.resolve()}")

    with open(target, "r", encoding="utf-8") as f:
        data = json.load(f)

    personal_dict = data.get("personal")
    if isinstance(personal_dict, dict) and not personal_dict.get("workday_default_password"):
        personal_dict["workday_default_password"] = os.getenv("WORKDAY_DEFAULT_PASSWORD", "CandidateMockSecret123!")

    return CandidateMasterData.model_validate(data)


class ATSVendorPattern:
    """Canonical ATS vendor pattern identifiers."""

    GREENHOUSE_STANDARD = "GREENHOUSE_STANDARD"
    LEVER_STANDARD = "LEVER_STANDARD"
    ASHBY_STANDARD = "ASHBY_STANDARD"
    WORKDAY_STANDARD = "WORKDAY_STANDARD"
    LINKEDIN_EASY_APPLY = "LINKEDIN_EASY_APPLY"
    OKTA_BRANDED_GREENHOUSE = "OKTA_BRANDED_GREENHOUSE"
    DATABRICKS_CUSTOM_GREENHOUSE = "DATABRICKS_CUSTOM_GREENHOUSE"
    COINBASE_CUSTOM_GREENHOUSE = "COINBASE_CUSTOM_GREENHOUSE"
    ORACLE_CLOUD_HCM = "ORACLE_CLOUD_HCM"
    EIGHTFOLD_STANDARD = "EIGHTFOLD_STANDARD"
    PHENOM_CISCO = "PHENOM_CISCO"
    SAP_SUCCESSFACTORS = "SAP_SUCCESSFACTORS"
    HIRIST_TECH_STANDARD = "HIRIST_TECH_STANDARD"
    GENERIC_ATS_FALLBACK = "GENERIC_ATS_FALLBACK"


VENDOR_SCHEMAS: dict[str, dict[str, Any]] = {
    ATSVendorPattern.ORACLE_CLOUD_HCM: {
        "vendor_name": "Oracle Cloud HCM",
        "url_identifiers": ["oraclecloud.com", "fa.ocs.oraclecloud.com"],
        "url_patterns": [
            r"oraclecloud\.com/hcmUI/CandidateExperience",
            r".*\.fa\.ocs\.oraclecloud\.com",
        ],
        "dom_fingerprints": [
            "button.apply-now-button",
            "input#primary-email-0",
            "label.legal-disclaimer-container",
            ".application-container",
        ],
        "selectors": {
            "apply_button": [
                "button.apply-now-button.apply-now-button--apply-now",
                "button:has-text('Apply Now')",
                "button:has-text('Apply')",
            ],
            "cookie_accept": [
                "button#onetrust-accept-btn-handler",
                "button:has-text('Accept All')",
                "button:has-text('Accept Cookies')",
            ],
            "email": [
                "input#primary-email-0",
                "input[type='email']",
                "input[name*='email']",
            ],
            "consent_checkbox": [
                "label.legal-disclaimer-container input[type='checkbox']",
                "input[type='checkbox']#legal-terms",
                "input[type='checkbox']",
            ],
            "next_button": [
                "button:has-text('Next')",
                "button.next-button",
                "button[type='submit']",
            ],
            "resume": [
                "input[type='file'][name*='resume']",
                "input[type='file']",
            ],
            "title": [
                "label:has-text('Mr.')",
                "input[type='radio'][value='Mr.']",
                "input[type='radio'][value='MR']",
            ],
            "first_name": [
                "input[name*='firstName' i]",
                "input#first-name",
                "input[aria-label*='First Name' i]",
            ],
            "last_name": [
                "input[name*='lastName' i]",
                "input#last-name",
                "input[aria-label*='Last Name' i]",
            ],
            "middle_name": [
                "input[name*='middleName' i]",
                "input#middle-name",
                "input[aria-label*='Middle Name' i]",
            ],
            "phone": [
                "input[type='tel']",
                "input[name*='phone' i]",
                "input[aria-label*='Phone' i]",
            ],
            "website": [
                "input[name*='link' i]",
                "input[aria-label*='Link' i]",
                "input[placeholder*='Link' i]",
            ],
            "linkedin": [
                "input[name*='linkedin' i]",
                "input[aria-label*='LinkedIn' i]",
            ],
        },
    },
    ATSVendorPattern.OKTA_BRANDED_GREENHOUSE: {
        "vendor_name": "Okta Branded Greenhouse",
        "url_identifiers": ["okta.com"],
        "url_patterns": [r"okta\.com/.*/careers/", r"okta\.com/company/careers"],
        "dom_fingerprints": ["#edit-first-name", "#edit-resume-upload", "#okta-job-application"],
        "selectors": {
            "first_name": [
                "input#edit-first-name",
                "input[name='first_name']",
            ],
            "last_name": [
                "input#edit-last-name",
                "input[name='last_name']",
            ],
            "email": [
                "input#edit-email",
                "input[name='email']",
            ],
            "phone": [
                "input#edit-phone",
                "input[name='phone']",
            ],
            "resume": [
                "input#edit-resume-upload",
                "input#edit-resume",
                "input[type='file'][name*='resume']",
                "input[type='file']",
            ],
            "linkedin": [
                "input#edit-question-69483961",
                "div.form-item:has(label:has-text('LinkedIn Profile')) input",
                "input[name*='69483961']",
            ],
            "website": [
                "input#edit-question-69483962",
                "div.form-item:has(label:has-text('Website')) input",
                "input[name*='69483962']",
            ],
            "work_authorization": [
                "select#edit-question-69483963",
                "div.form-item:has(label:has-text('authorized to work')) select",
                "select[name*='69483963']",
            ],
            "visa_sponsorship": [
                "select#edit-question-69483964",
                "div.form-item:has(label:has-text('require Visa Sponsorship')) select",
                "select[name*='69483964']",
            ],
            "conflict_relatives": [
                "select#edit-question-69483965",
                "div.form-item:has(label:has-text('family members')) select",
                "select[name*='69483965']",
            ],
            "outside_activities": [
                "select#edit-question-69483967",
                "div.form-item:has(label:has-text('outside business activity')) select",
                "select[name*='69483967']",
            ],
            "previous_employment": [
                "select#edit-question-69483969",
                "div.form-item:has(label:has-text('employed by Okta')) select",
                "select[name*='69483969']",
            ],
            "consent_privacy": [
                "input#edit-question-69483970-753704919",
                "input[id*='69483970']",
                "div.form-item:has(label:has-text('I acknowledge')) input[type='checkbox']",
            ],
            "consent_evaluation": [
                "input#edit-question-69483971-753704920",
                "input[id*='69483971']",
                "div.form-item:has(label:has-text('Yes')) input[type='checkbox']",
            ],
            "eeoc_gender": [
                "select#edit-compliance-section-gender-0",
                "select[name*='gender']",
            ],
            "eeoc_race": [
                "select#edit-compliance-section-race-0",
                "select[name*='race']",
            ],
            "eeoc_veteran": [
                "select#edit-compliance-section-veteran-status-0",
                "select[name*='veteran']",
            ],
            "eeoc_disability": [
                "select#edit-compliance-section-disability-status-0",
                "select[name*='disability']",
            ],
        },
    },
    ATSVendorPattern.DATABRICKS_CUSTOM_GREENHOUSE: {
        "vendor_name": "Databricks Custom Greenhouse",
        "url_identifiers": ["databricks.com"],
        "url_patterns": [r"databricks\.com/.*/careers/", r"databricks\.com/company/careers"],
        "dom_fingerprints": ["iframe#grnhse_iframe", "iframe[src*='greenhouse.io']"],
        "selectors": {
            "first_name": ["input#first_name", "input[name='first_name']"],
            "last_name": ["input#last_name", "input[name='last_name']"],
            "preferred_name": ["input#preferred_name", "input[name='preferred_name']"],
            "email": ["input#email", "input[name='email']"],
            "country": ["input#country"],
            "phone": ["input#phone", "input[name='phone']"],
            "location": ["input#candidate-location"],
            "resume": ["input#resume[type='file']", "input[type='file'][name*='resume']", "input[type='file']"],
            "linkedin": ["input#question_35489440002", "input[aria-label*='LinkedIn' i]"],
            "current_firm": [
                "input#question_35489441002",
                "input[aria-label*='Current firm' i]",
            ],
            "work_authorization": [
                "input#question_35489442002",
                ".field-wrapper:has(label:has-text('authorized to work')) input",
                "input[aria-label*='authorized to work' i]",
            ],
            "previously_worked": [
                "input#question_35489443002",
                ".field-wrapper:has(label:has-text('worked for Databricks')) input",
                "input[aria-label*='worked for Databricks' i]",
            ],
        },
    },
    ATSVendorPattern.COINBASE_CUSTOM_GREENHOUSE: {
        "vendor_name": "Coinbase Custom Greenhouse",
        "url_identifiers": ["coinbase.com", "for=coinbase"],
        "url_patterns": [r"coinbase\.com/.*careers", r"job-boards\.greenhouse\.io/embed/job_app.*for=coinbase"],
        "dom_fingerprints": [
            "#first_name",
            "#last_name",
            "#email",
            "#phone",
            "#country",
            "#candidate-location",
            "input[type='file']",
        ],
        "selectors": {
            "first_name": ["input#first_name", "input[name='first_name']"],
            "last_name": ["input#last_name", "input[name='last_name']"],
            "email": ["input#email", "input[name='email']"],
            "phone": ["input#phone", "input[name='phone']"],
            "location": ["input#candidate-location", "div#candidate-location"],
            "phone_country": ["input#country", "div#country"],
            "resume": ["input#resume", "input[type='file'][name*='resume']", "input[type='file']"],
            "linkedin": ["input[name*='linkedin' i]", "input[id*='linkedin' i]"],
            "website": ["input[name*='website' i]", "input[id*='website' i]"],
        },
    },
    ATSVendorPattern.GREENHOUSE_STANDARD: {
        "vendor_name": "Greenhouse Standard",
        "url_identifiers": ["greenhouse.io"],
        "url_patterns": [r"boards\.greenhouse\.io", r"job-boards\.greenhouse\.io", r"greenhouse\.io"],
        "dom_fingerprints": ["form#application_form", "input#first_name"],
        "selectors": {
            "first_name": ["input#first_name", "input[name='first_name']"],
            "last_name": ["input#last_name", "input[name='last_name']"],
            "email": ["input#email", "input[name='email']"],
            "phone": ["input#phone", "input[name='phone']"],
            "resume": ["input[type='file'][name*='resume']", "input#resume"],
            "linkedin": ["input#job_application_answers_attributes_0_text_value", "input[id*='linkedin']"],
            "website": ["input[id*='website']", "input[id*='portfolio']"],
        },
    },
    ATSVendorPattern.LEVER_STANDARD: {
        "vendor_name": "Lever Standard",
        "url_identifiers": ["lever.co"],
        "url_patterns": [r"jobs\.lever\.co", r"lever\.co"],
        "dom_fingerprints": ["form#application-form", "input[name='name']"],
        "selectors": {
            "full_name": ["input[name='name']"],
            "email": ["input[name='email']"],
            "phone": ["input[name='phone']"],
            "org": ["input[name='org']"],
            "resume": ["input[type='file'][name='resume']"],
            "linkedin": ["input[name='urls[LinkedIn]']"],
            "github": ["input[name='urls[GitHub]']"],
            "portfolio": ["input[name='urls[Portfolio]']"],
        },
    },
    ATSVendorPattern.ASHBY_STANDARD: {
        "vendor_name": "Ashby Standard",
        "url_identifiers": ["ashbyhq.com"],
        "url_patterns": [r"jobs\.ashbyhq\.com", r"ashbyhq\.com"],
        "dom_fingerprints": ["input[name='name']", "input[type='file']"],
        "selectors": {
            "name": ["input[name='name']"],
            "email": ["input[name='email']"],
            "phone": ["input[name='phone']"],
            "resume": ["input[type='file']"],
        },
    },
    ATSVendorPattern.WORKDAY_STANDARD: {
        "vendor_name": "Workday Standard",
        "url_identifiers": ["workday.com", "myworkdayjobs.com"],
        "url_patterns": [r"myworkdayjobs\.com", r"workday"],
        "dom_fingerprints": [
            "[data-automation-id='legalNameSection_firstName']",
            "[data-automation-id='applyButton']",
            "[data-automation-id='applyManually']",
            "[data-automation-id='createAccountSubmitButton']",
            "[data-automation-id='signInSubmitButton']",
        ],
        "selectors": {
            "apply_button": [
                "[data-automation-id='applyButton']",
                "a[role='button']:has-text('Apply')",
                "button:has-text('Apply')",
                "a:has-text('Apply')",
                "[data-automation-id='adventureButton']",
                "a[href*='/apply']",
            ],
            "apply_manually": [
                "[data-automation-id='applyManually']",
                "a[href*='/apply/applyManually']",
                "button:has-text('Apply Manually')",
                "a:has-text('Apply Manually')",
                "[data-automation-id*='applyManually']",
            ],
            "autofill_with_resume": [
                "a[href*='/apply/autofillWithResume']",
                "[data-automation-id='autofillWithResume']",
                "button:has-text('Autofill with Resume')",
            ],
            "create_account_link": [
                "[data-automation-id='createAccountLink']",
                "a:has-text('Create Account')",
                "button:has-text('Create Account')",
            ],
            "create_account_email": [
                "input[data-automation-id='email']",
                "input#email",
                "input[type='email']",
            ],
            "create_account_password": [
                "input[data-automation-id='password']",
                "input#password",
                "input[type='password']",
            ],
            "create_account_verify_password": [
                "input[data-automation-id='verifyPassword']",
                "input#verifyPassword",
                "input[aria-label*='Verify' i]",
            ],
            "create_account_checkbox": [
                "input[data-automation-id='createAccountCheckbox']",
                "input[type='checkbox']#createAccountCheckbox",
                "label:has-text('I agree') input[type='checkbox']",
                "input[type='checkbox']",
            ],
            "create_account_submit": [
                "button[data-automation-id='createAccountSubmitButton']",
                "button:has-text('Create Account')",
            ],
            "sign_in_link": [
                "button:has-text('Sign In')",
                "a:has-text('Sign In')",
                "[data-automation-id='signInLink']",
            ],
            "sign_in_submit": [
                "button[data-automation-id='signInSubmitButton']",
                "button:has-text('Sign In')",
            ],
            "otp_input": [
                "input[data-automation-id='verificationCode']",
                "input[name*='verification' i]",
                "input[aria-label*='code' i]",
                "input[placeholder*='code' i]",
            ],
            "email_verification_notice": [
                "text='Please verify your account'",
                "text='An email has been sent to you'",
                "div:has-text('Please verify your account')",
                "div:has-text('An email has been sent to you')",
            ],
            "first_name": [
                "[data-automation-id='legalNameSection_firstName']",
                "input[id*='legalNameSection_firstName']",
                "input[name*='firstName' i]",
            ],
            "last_name": [
                "[data-automation-id='legalNameSection_lastName']",
                "input[id*='legalNameSection_lastName']",
                "input[name*='lastName' i]",
            ],
            "address_line1": [
                "[data-automation-id='addressSection_addressLine1']",
                "input[id*='addressSection_addressLine1']",
            ],
            "city": [
                "[data-automation-id='addressSection_city']",
                "input[id*='addressSection_city']",
            ],
            "state": [
                "[data-automation-id='addressSection_countryRegion']",
                "button[data-automation-id='addressSection_countryRegion']",
            ],
            "postal_code": [
                "[data-automation-id='addressSection_postalCode']",
                "input[id*='addressSection_postalCode']",
            ],
            "phone_device_type": [
                "[data-automation-id='phone-device-type']",
                "button[aria-label*='phone device' i]",
            ],
            "phone_country_code": [
                "[data-automation-id='countryPhoneCode']",
                "button[aria-label*='country phone code' i]",
            ],
            "phone_number": [
                "[data-automation-id='phone-number']",
                "input[type='tel']",
                "input[id*='phone-number']",
            ],
            "source": [
                "[data-automation-id='sourcePrompt']",
                "button[aria-label*='how did you hear' i]",
            ],
            "resume": [
                "input[type='file']",
                "[data-automation-id='file-upload-dropzone'] input[type='file']",
            ],
            "save_and_continue": [
                "button[data-automation-id='bottom-navigation-next-button']",
                "button:has-text('Save and Continue')",
                "button:has-text('Next')",
            ],
        },
    },
    ATSVendorPattern.HIRIST_TECH_STANDARD: {
        "vendor_name": "Hirist Tech",
        "url_identifiers": ["hirist.tech", "hirist.com"],
        "url_patterns": [r"hirist\.tech/j/", r"hirist\.com/j/"],
        "dom_fingerprints": [
            "input[name='phoneNumber']",
            "button:has-text('Save & Next')",
            "input[name='whatsappConsent']",
        ],
        "selectors": {
            "resume": ["input[type='file']"],
            "name": ["input[name='name']", "input#name"],
            "email": ["input[name='email']", "input#email"],
            "phone": ["input[name='phoneNumber']", "input[type='tel']", "input[name='phone']"],
            "linkedin": ["input[name='linkedin']", "input[placeholder*='linkedin' i]"],
            "github": ["input[name='github']", "input[placeholder*='github' i]"],
            "whatsapp_consent": ["input[name='whatsappConsent']"],
            "linkedin_consent": ["input[name='linkedinConsent']"],
            "save_and_next": [
                "button:has-text('Save & Next')",
                "button:has-text('Submit')",
                "button.btn-apply",
                "button[type='submit']",
            ],
            "company": [
                "input[name='company']",
                "input[name='organization']",
                "input[name='currentCompany']",
                "input[placeholder*='company' i]",
            ],
            "designation": [
                "input[name='designation']",
                "input[name='title']",
                "input[name='role']",
                "input[placeholder*='designation' i]",
            ],
            "current_ctc": [
                "input[name='currentCtc']",
                "input[name='ctc']",
                "input[placeholder*='current ctc' i]",
                "input[placeholder*='fixed' i]",
            ],
            "expected_ctc": [
                "input[name='expectedCtc']",
                "input[placeholder*='expected ctc' i]",
            ],
            "notice_period": [
                "input[name='noticePeriod']",
                "select[name='noticePeriod']",
                "[id*='noticePeriod']",
                "input[placeholder*='notice' i]",
            ],
            "total_experience": [
                "input[name='totalExperience']",
                "input[name='experience']",
                "select[name='experience']",
            ],
            "highest_qualification": [
                "input[name='highestDegree']",
                "select[name='qualification']",
                "input[placeholder*='qualification' i]",
                "input[name='degree']",
            ],
            "institute": [
                "input[name='institute']",
                "input[name='college']",
                "input[placeholder*='institute' i]",
                "input[placeholder*='college' i]",
            ],
            "passing_year": [
                "input[name='passingYear']",
                "select[name='year']",
                "input[placeholder*='passing year' i]",
            ],
            "skills": [
                "input[name='skills']",
                "input[placeholder*='skills' i]",
            ],
            "captcha_indicators": [
                "iframe[src*='recaptcha']",
                ".g-recaptcha",
                "[id*='captcha']",
                "input[name*='captcha']",
                "input[name*='otp']",
            ],
        },
    },
    ATSVendorPattern.EIGHTFOLD_STANDARD: {
        "vendor_name": "Eightfold AI Career Portal",
        "url_identifiers": [
            "eightfold.ai",
            "apply.careers.microsoft.com",
            "careers.qualcomm.com",
            "careers.micron.com",
        ],
        "url_patterns": [
            r".*\.eightfold\.ai/careers",
            r"/careers/apply\?pid=",
            r"apply\.careers\.microsoft\.com",
        ],
        "dom_fingerprints": [
            "[data-test-id='apply-button']",
            ".position-apply-button",
            "input[type='file'][accept*='pdf']",
            "[data-test-id*='candidate-profile']",
        ],
        "selectors": {
            "apply_button": [
                "[data-test-id='apply-button']",
                "button.position-apply-button",
                "button:has-text('Apply')",
                "a:has-text('Apply')",
            ],
            "resume": [
                "input[type='file'][accept*='pdf']",
                "input[type='file'][name*='resume' i]",
                "input[type='file']",
            ],
            "first_name": [
                "input[data-test-id*='first-name' i]",
                "input[name*='first_name' i]",
                "input[name*='firstName' i]",
                "input[aria-label*='First Name' i]",
            ],
            "last_name": [
                "input[data-test-id*='last-name' i]",
                "input[name*='last_name' i]",
                "input[name*='lastName' i]",
                "input[aria-label*='Last Name' i]",
            ],
            "full_name": [
                "input[name='name']",
                "input[aria-label*='Full Name' i]",
            ],
            "email": [
                "input[type='email']",
                "input[name*='email' i]",
                "input[aria-label*='Email' i]",
            ],
            "phone": [
                "input[type='tel']",
                "input[name*='phone' i]",
                "input[aria-label*='Phone' i]",
            ],
            "linkedin": [
                "input[name*='linkedin' i]",
                "input[aria-label*='LinkedIn' i]",
                "input[placeholder*='linkedin' i]",
            ],
            "portfolio": [
                "input[name*='portfolio' i]",
                "input[name*='website' i]",
                "input[aria-label*='Website' i]",
            ],
            "submit_button": [
                "button[data-test-id='submit-application']",
                "button:has-text('Submit Application')",
                "button:has-text('Submit')",
            ],
        },
    },
    ATSVendorPattern.PHENOM_CISCO: {
        "vendor_name": "Cisco Careers (Phenom 4-Step)",
        "url_identifiers": ["careers.cisco.com", "jobSeqNo=CISCISGLOBAL"],
        "url_patterns": [
            r"careers\.cisco\.com/.*/apply\?jobSeqNo=",
            r"careers\.cisco\.com",
        ],
        "dom_fingerprints": [
            "select#country",
            "select[id='cntryFields.region']",
            "input[id='phoneWidget.phoneNumber']",
            "input[id='previousWorkerConfirmation.No']",
        ],
        "selectors": {
            "resume": [
                "input[type='file']",
            ],
            "country": ["select#country"],
            "region": ["select[id='cntryFields.region']"],
            "first_name": ["input[id='cntryFields.firstName']"],
            "last_name": ["input[id='cntryFields.lastName']"],
            "city": ["input[id='cntryFields.city']"],
            "email": ["input#email"],
            "phone_country_code": ["select[id='phoneWidget.countryPhoneCode']"],
            "phone_local_10digit": ["input[id='phoneWidget.phoneNumber']"],
            "previous_worker_no": ["input[id='previousWorkerConfirmation.No']"],
            "privacy_consent": ["input#consent"],
            "email_opt_in": ["input#emailOptIn"],
            "education_degree": ["select[id='educationData[0].degree']"],
            "next_button": ["button:has-text('Next'):visible"],
            "submit_button": ["button:has-text('Submit'):visible"],
            "confirmation_url_token": "/applythankyou?status=success",
        },
        "step_rules": {
            "phone_strip_country_prefix": True,
            "default_region_label": "Karnataka",
            "default_degree_label": "Bachelor of Engineering",
            "step3_work_auth": "Yes",
            "step3_sponsorship": "No",
            "step3_relevant_experience": "4+ years",
        },
    },
    ATSVendorPattern.SAP_SUCCESSFACTORS: {
        "vendor_name": "SAP SuccessFactors (JUIC / PortalCareer)",
        "url_identifiers": ["sapsf.com", "successfactors", "portalcareer"],
        "url_patterns": [
            r"career\d*\.sapsf\.com",
            r"sapsf\.com/portalcareer",
            r"career_ns=job_application",
        ],
        "dom_fingerprints": [
            "#sfOverlayMgr",
            ".sfCascadingPicklist",
            "span[id$=':_attachIcon']",
            "input[name='disclaimerAcknowledge']",
        ],
        "selectors": {
            "expand_all": [
                "button:has-text('Expand all sections')",
                "a:has-text('Expand all sections')",
            ],
            "resume_trigger": [
                "span[id$=':_attachIcon']",
                "div.attachActions span[role='button']",
            ],
            "resume_file_input": [
                "input[type='file'][name^='fileData']",
                "input[type='file']",
            ],
            "overlay_options": [
                "#sfOverlayMgr a[role='menuitem']:visible",
                "#sfOverlayMgr li:visible",
            ],
            "phone": ["input[name='cellPhone']"],
            "address": ["input[name='address']"],
            "city": ["input[name='city']"],
            "state": ["input[name='state']"],
            "zip": ["input[name='zip']"],
            "salary_desired": ["input[name='cust_salaryDesired']"],
            "typed_signature": ["input[name='disclaimerAcknowledge']"],
            "apply_button": [
                "button:has-text('Apply'):visible",
                "input[value='Apply']:visible",
            ],
        },
        "skip_optional_picklist_labels": [
            "type of business",
        ],
    },
    ATSVendorPattern.LINKEDIN_EASY_APPLY: {
        "vendor_name": "LinkedIn Easy Apply",
        "url_identifiers": ["linkedin.com"],
        "url_patterns": [r"linkedin\.com"],
        "dom_fingerprints": [".jobs-easy-apply-modal"],
        "selectors": {
            "phone": ["input[id*='phoneNumber']"],
            "email": ["input[id*='email']"],
            "resume": ["input[type='file']"],
        },
    },
}


def classify_ats_pattern(url: str) -> str:
    """Classifies an ATS application URL into an explicit ATS vendor pattern.

    Returns one of the constants from ATSVendorPattern.
    """
    clean_url = (url or "").lower().strip()

    # 1. Custom / Branded Organization ATS Pages
    if "databricks.com" in clean_url and ("careers" in clean_url or "gh_jid" in clean_url):
        return ATSVendorPattern.DATABRICKS_CUSTOM_GREENHOUSE
    if "okta.com" in clean_url and "careers" in clean_url:
        return ATSVendorPattern.OKTA_BRANDED_GREENHOUSE
    if "coinbase.com" in clean_url or ("job-boards.greenhouse.io" in clean_url and "for=coinbase" in clean_url):
        return ATSVendorPattern.COINBASE_CUSTOM_GREENHOUSE

    # 2. Standard ATS Job Boards
    if (
        "oraclecloud.com" in clean_url
        or "fa.ocs.oraclecloud.com" in clean_url
        or "candidateexperience" in clean_url
        or "/hcmui/" in clean_url
        or (
            "recruiting." in clean_url
            and ("/sites/cx" in clean_url or "/candidateexperience/" in clean_url)
            and not any(bad in clean_url for bad in ("successfactors", "ultipro", "paylocity", "ukg"))
        )
        or ("akamai" in clean_url and ("job" in clean_url or "career" in clean_url))
    ):
        return ATSVendorPattern.ORACLE_CLOUD_HCM
    if (
        "eightfold.ai" in clean_url
        or "apply.careers.microsoft.com" in clean_url
        or "/careers/apply?pid=" in clean_url
        or "careers.qualcomm.com/careers" in clean_url
        or "careers.micron.com/careers" in clean_url
    ):
        return ATSVendorPattern.EIGHTFOLD_STANDARD
    if "careers.cisco.com" in clean_url or ("phenom" in clean_url and "jobseqno=" in clean_url):
        return ATSVendorPattern.PHENOM_CISCO
    if (
        "sapsf.com" in clean_url
        or "successfactors.com" in clean_url
        or "successfactors.eu" in clean_url
        or "/portalcareer" in clean_url
        or "career_ns=job_application" in clean_url
    ):
        return ATSVendorPattern.SAP_SUCCESSFACTORS
    if "greenhouse.io" in clean_url:
        return ATSVendorPattern.GREENHOUSE_STANDARD
    if "lever.co" in clean_url:
        return ATSVendorPattern.LEVER_STANDARD
    if "ashbyhq.com" in clean_url:
        return ATSVendorPattern.ASHBY_STANDARD
    if "workday" in clean_url or "myworkdayjobs.com" in clean_url:
        return ATSVendorPattern.WORKDAY_STANDARD
    if "hirist.tech" in clean_url or "hirist.com" in clean_url:
        return ATSVendorPattern.HIRIST_TECH_STANDARD
    if "linkedin.com" in clean_url:
        return ATSVendorPattern.LINKEDIN_EASY_APPLY

    return ATSVendorPattern.GENERIC_ATS_FALLBACK


def get_vendor_schema(pattern: str) -> dict[str, Any]:
    """Retrieves selector mapping and metadata for a given vendor pattern."""
    return VENDOR_SCHEMAS.get(pattern, {})


def match_sapsf_picklist_option(options: list[str], preferred_keywords: list[str]) -> str | None:
    """Exact-first, word-boundary-safe matcher for SAP SuccessFactors `#sfOverlayMgr` picklists.

    Prevents short tokens like ``"No"`` or ``"Yes"`` from substring-matching unrelated
    options (e.g. ``"No"`` matching ``"BiotechNOlogy and Pharmaceutical"``).
    """
    import re

    placeholders = {"no selection", "- select -", "select", "select one", "please select", "loading...", ""}
    cleaned = [o.strip() for o in options if o and o.strip().lower() not in placeholders]
    if not cleaned or not preferred_keywords:
        return None

    # Pass 1: Strict case-insensitive exact equality
    for kw in preferred_keywords:
        kw_low = kw.strip().lower()
        for opt in cleaned:
            if opt.lower() == kw_low:
                return opt

    # Pass 2: Whole-word boundary match (never matches 'no' inside 'Biotechnology')
    for kw in preferred_keywords:
        kw_clean = kw.strip()
        if not kw_clean:
            continue
        pat = re.compile(rf"(?<!\w){re.escape(kw_clean)}(?!\w)", re.IGNORECASE)
        for opt in cleaned:
            if pat.search(opt):
                return opt

    # Pass 3: Substring fallback strictly for descriptive keywords (>= 4 chars)
    for kw in preferred_keywords:
        kw_low = kw.strip().lower()
        if len(kw_low) < 4:
            continue
        for opt in cleaned:
            if kw_low in opt.lower():
                return opt

    return None
