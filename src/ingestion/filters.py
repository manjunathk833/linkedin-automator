"""
Standardized Ingestion Filtering Engine.
Centralized heuristics for SDET/QA role qualification, negative title exclusion,
and strict geographical/remote location matching across all ATS providers.
"""

from __future__ import annotations

import re
from typing import Any

# Positive matches for Software Development Engineer in Test & QA roles
POSITIVE_SDET_REGEX = re.compile(
    r"\b("
    r"sdet|"
    r"software development engineer in test|"
    r"software engineer in test|"
    r"software (?:development |dev\.? )?engineer[\s,-]+(?:[ivx123]+[\s,-]+)?test|"
    r"engineer in quality|"
    r"qa\b|"
    r"qe\b|"
    r"quality assurance|"
    r"quality engineer|"
    r"quality analyst|"
    r"test[\s,-]+automation|"
    r"automation testing|"
    r"playwright automation|"
    r"automation engineer|"
    r"automation architect|"
    r"automation(?: technical)? lead|"
    r"test engineer|"
    r"testing engineer|"
    r"software test(?:ing)?|"
    r"testing services|"
    r"platform testing|"
    r"test lead|"
    r"api tester|"
    r"test development engineer|"
    r"test infrastructure|"
    r"mobile qa|"
    r"ai qa|"
    r"ai test|"
    r"llm evaluation|"
    r"code evaluation|"
    r"(?:software|sdet|qa|test|code|swe|engineer|developer|benchmark)[^\n]{0,40}\bai evaluation|"
    r"ai evaluation\s*(?:&|and)?\s*(?:benchmarks?|engineer)|"
    r"evaluation engineer|"
    r"evaluations?\s+engineer|"
    r"engineer,\s*evaluations?\b|"
    r"swe-bench|"
    r"test systems|"
    r"automation builders?|"
    r"ai quality|"
    r"genai qa|"
    r"ml quality|"
    r"agentic qa|"
    r"qa lead\s*[-,\s]\s*ai|"
    r"devsecops qa|"
    r"security automation engineer|"
    r"ai red team|"
    r"red teaming|"
    r"browser automation engineer"
    r")\b",
    re.IGNORECASE,
)

# Negative exclusions: Non-SDET engineering, management, IT operations, or business roles
NEGATIVE_TITLE_REGEX = re.compile(
    r"\b("
    r"product manager|"
    r"program manager|"
    r"project manager|"
    r"engineering manager|"
    r"director|"
    r"vp\b|"
    r"vice president|"
    r"head of|"
    r"it automation|"
    r"it support|"
    r"internal it|"
    r"desktop support|"
    r"compliance|"
    r"financial automation|"
    r"revenue automation|"
    r"finance|"
    r"accounting|"
    r"tax|"
    r"sales|"
    r"account manager|"
    r"account executive|"
    r"customer success|"
    r"marketing|"
    r"recruiter|"
    r"recruiting|"
    r"talent acquisition|"
    r"people analytics|"
    r"hr\b|"
    r"search quality|"
    r"database automation|"
    r"automation specialist|"
    r"operations specialist|"
    r"dcsc|"
    r"soc analyst|"
    r"soc l1|"
    r"soc l2|"
    r"grc|"
    r"information security auditor|"
    r"iam administrator|"
    r"penetration tester|"
    r"ethical hacker|"
    r"dataset reviewer|"
    r"data annotator|"
    r"ai trainer|"
    r"manual tester|"
    r"audiobook qa|"
    r"design quality|"
    r"electrical\s+test|"
    r"entry[- ]level|"
    r"quality\s+assurance\s+raters?|"
    r"qa\s+raters?|"
    r"plc|"
    r"fpga|"
    r"dft|"
    r"typst|"
    r"network\s+automation|"
    r"it\s+infrastructure|"
    r"post-silicon|"
    r"high\s+speed\s+io|"
    r"bluetooth\s+automation|"
    r"firmware|"
    r"embedded|"
    r"hardware|"
    r"kernel|"
    r"bare[\s-]?metal|"
    r"pcie|"
    r"cxl|"
    r"chiller|"
    r"hvac|"
    r"process\s+quality|"
    r"supplier\s+quality|"
    r"production\s+quality|"
    r"manufacturing\s+quality|"
    r"mechanical\s+quality|"
    r"salesforce\s+(?:crm|qa|test|tester|automation|admin|functional)|"
    r"servicenow\s+(?:qa|test|tester|analyst|admin|functional)|"
    r"sap\s+(?:qa|test|tester|automation|functional|basis|fico|abap)|"
    r"dynamics\s+365|"
    r"peoplesoft|"
    r"tosca|"
    r"uipath|"
    r"mainframe|"
    r"cobol|"
    r"as400|"
    r"c#|\\.net|dotnet|"
    r"credit\s+underwriting|"
    r"in[-\s]business\s+quality|"
    r"clinical\s+quality|"
    r"pharma\s+quality|"
    r"voice\s+quality|"
    r"call\s+quality|"
    r"qa\s+manager|"
    r"quality\s+(?:assurance\s+)?manager|"
    r"test\s+manager|"
    r"qa\s+automation\s+manager|"
    r"avp"
    r")\b",
    re.IGNORECASE,
)

# Description-level non-software manufacturing / hardware / clinical QA guard
NON_SOFTWARE_QA_DESC_REGEX = re.compile(
    r"("
    r"mechanical\s+engineering|production\s+engineering|hvac|chiller\s+manufacturing|"
    r"lean\s+cell\s+design|value\s+stream\s+mapping|supplier\s+certification\s+program|"
    r"cpk/ppk|good\s+manufacturing\s+practice|clinical\s+trials\s+quality|gmp\s+compliance"
    r")",
    re.IGNORECASE,
)

# Indian tech hubs and geography
INDIAN_LOCATIONS_REGEX = re.compile(
    r"\b("
    r"bengaluru|"
    r"bangalore|"
    r"hyderabad|"
    r"pune|"
    r"gurgaon|"
    r"gurugram|"
    r"noida|"
    r"delhi|"
    r"delhi ncr|"
    r"chennai|"
    r"mumbai|"
    r"karnataka|"
    r"telangana|"
    r"maharashtra|"
    r"tamil nadu|"
    r"india|"
    r"ind\b"
    r")\b",
    re.IGNORECASE,
)

# Explicit foreign countries / overseas hubs to reject unless matched with an Indian office
FOREIGN_LOCATION_REGEX = re.compile(
    r"\b("
    r"usa|"
    r"united states|"
    r"u\.s\.|"
    r"u\.s\.a\.|"
    r"us\b|"
    r"america|"
    r"canada|"
    r"ontario|"
    r"quebec|"
    r"british columbia|"
    r"uk\b|"
    r"united kingdom|"
    r"great britain|"
    r"england|"
    r"london|"
    r"germany|"
    r"deutschland|"
    r"berlin|"
    r"munich|"
    r"australia|"
    r"sydney|"
    r"melbourne|"
    r"singapore|"
    r"hong kong|"
    r"taiwan|"
    r"south korea|"
    r"seoul|"
    r"taipei|"
    r"jakarta|"
    r"bangkok|"
    r"manila|"
    r"kuala lumpur|"
    r"netherlands|"
    r"amsterdam|"
    r"france|"
    r"paris|"
    r"spain|"
    r"madrid|"
    r"barcelona|"
    r"brazil|"
    r"sao paulo|"
    r"japan|"
    r"tokyo|"
    r"ireland|"
    r"dublin|"
    r"poland|"
    r"warsaw|"
    r"israel|"
    r"tel aviv|"
    r"california|"
    r"san francisco|"
    r"san jose|"
    r"santa clara|"
    r"sunnyvale|"
    r"mountain view|"
    r"palo alto|"
    r"new york|"
    r"seattle|"
    r"washington|"
    r"dc\b|"
    r"maryland|"
    r"virginia|"
    r"texas|"
    r"austin|"
    r"chicago|"
    r"illinois|"
    r"los angeles|"
    r"boston|"
    r"massachusetts|"
    r"denver|"
    r"colorado|"
    r"toronto|"
    r"vancouver|"
    r"montreal"
    r")\b",
    re.IGNORECASE,
)

# Verified worldwide / global remote indicators
GLOBAL_REMOTE_REGEX = re.compile(
    r"\b("
    r"worldwide|"
    r"anywhere|"
    r"anywhere in the world|"
    r"global remote|"
    r"global|"
    r"apac|"
    r"work from anywhere|"
    r"home[\s-]+based\s*-\s*(?:worldwide|apac|global|india)|"
    r"remote\s*[-–(]\s*(?:worldwide|global|apac|anywhere|india)|"
    r"remote - global|"
    r"remote - apac|"
    r"remote - emea/apac|"
    r"all locations"
    r")\b",
    re.IGNORECASE,
)

# Strict legal, citizenship, security clearance, or geographic exclusivity restrictions
JURISDICTION_RESTRICTIONS_REGEX = re.compile(
    r"\b("
    r"us citizens? only|"
    r"u\.s\. citizens? only|"
    r"security clearance|"
    r"ts/sci|"
    r"polygraph|"
    r"us or canada only|"
    r"must be located in the us|"
    r"must be based in the us|"
    r"must reside in (?:the )?(?:us|usa|united states|canada|uk|eu)|"
    r"us resident only|"
    r"us residency required|"
    r"authorized to work in the us without sponsorship|"
    r"authorized to work in the us only|"
    r"w-?2 only|"
    r"c2c not allowed|"
    r"no c2c|"
    r"no corp-to-corp|"
    r"itar|"
    r"fedramp|"
    r"must be based in north america|"
    r"north america only|"
    r"latin america only|"
    r"latam only|"
    r"must be based in the uk|"
    r"uk residents? only|"
    r"eu residents? only|"
    r"european union only"
    r")\b",
    re.IGNORECASE,
)

# Foreign Currency Regex for global remote compensation detection
FOREIGN_CURRENCY_REGEX = re.compile(
    r"(?:"
    r"\$\s?\d{2,3}(?:,\d{3})+(?:\s?-\s?\$\s?\d{2,3}(?:,\d{3})+)?|"
    r"\$\d{2,3}[kK]\s?-\s?\$\d{2,3}[kK]|"
    r"\bUSD\s?\d{2,3}[kK]?|"
    r"(?:EUR|€|GBP|£)\s?\d{2,3}(?:[,\d]{3}|[kK])+|"
    r"\$\s?\d{2,3}(?:\s?-\s?\$?\s?\d{2,3})?\s?/\s?(?:hr|hour)"
    r")",
    re.IGNORECASE,
)

# Cross-Border EOR & B2B Signal Regex
EOR_B2B_REGEX = re.compile(
    r"\b("
    r"deel|"
    r"oyster(?:\s?hr)?|"
    r"remote\.com|"
    r"multiplier|"
    r"papaya\s?global|"
    r"mercor|"
    r"turing|"
    r"proxify|"
    r"toptal|"
    r"testgorilla|"
    r"jobgether|"
    r"alignerr|"
    r"b2b\s+contract(?:or)?|"
    r"independent\s+contractor|"
    r"work\s+from\s+anywhere|"
    r"global\s+remote|"
    r"async-first|"
    r"anywhere in the world"
    r")\b",
    re.IGNORECASE,
)


def has_jurisdiction_restriction(text: str | None) -> bool:
    """
    Evaluates whether job requirements or descriptions contain legal or geographic
    exclusivity clauses (e.g. US citizenship, security clearance, or North America only)
    that render international remote candidates ineligible.
    """
    if not text or not text.strip():
        return False
    if not JURISDICTION_RESTRICTIONS_REGEX.search(text):
        return False

    # Check for hard legal/clearance locks (citizenship, clearance, ITAR, FedRAMP, W2 only, C2C exclusion)
    is_hard_lock = bool(
        re.search(
            r"\b(us citizens? only|u\.s\. citizens? only|security clearance|ts/sci|polygraph|itar|fedramp|w-?2 only|no c2c|no corp-to-corp)\b",
            text,
            re.IGNORECASE,
        )
    )
    if is_hard_lock:
        return True

    # If general location restriction exists (e.g. must reside in US/EU) but India or Bengaluru is co-listed
    return not re.search(r"\b(india|bengaluru|bangalore)\b", text, re.IGNORECASE)


def is_incompatible_domain_or_seniority(title: str | None, description: str = "") -> tuple[bool, str | None]:
    """
    Fast deterministic guard rejecting non-software domains (hardware/firmware/HVAC/manufacturing,
    proprietary ERP/CRM-only QA, C#/.NET-only, banking underwriting QA) and management titles
    prior to spending Gemini tailoring calls.
    """
    clean_title = (title or "").strip()
    if clean_title:
        m = NEGATIVE_TITLE_REGEX.search(clean_title)
        if m:
            return True, f"Incompatible domain/role title keyword '{m.group(0)}' in '{clean_title}'"
        # Explicitly handle C# / .NET where '#' or '.' prevents standard word-boundary matching
        if re.search(r"(?:^|[\s(/|,])(c#|\.net)(?:$|[\s)/|,])", clean_title, re.IGNORECASE):
            return True, f"Incompatible stack (C#/.NET) in title '{clean_title}'"

    if (
        description
        and NON_SOFTWARE_QA_DESC_REGEX.search(description)
        and not re.search(
            r"\b(selenium|playwright|rest\s+assured|pytest|junit|testng|cucumber|api\s+automation|microservices)\b",
            description,
            re.IGNORECASE,
        )
    ):
        m_desc = NON_SOFTWARE_QA_DESC_REGEX.search(description)
        return True, f"Non-software manufacturing/hardware/clinical QA description ('{m_desc.group(0)}')"

    return False, None


def is_sdet_title(title: str | None) -> bool:
    """
    Evaluates whether a role title represents an authentic SDET / QA / Test Automation position,
    enforcing negative exclusions against IT support, management, and unrelated business roles.
    """
    if not title or not title.strip():
        return False
    clean_title = title.strip()
    # 1. Enforce negative exclusions first (including C# / .NET title symbols)
    incompat, _ = is_incompatible_domain_or_seniority(clean_title)
    if incompat:
        return False
    # 2. Check for positive SDET / QA qualification
    return bool(POSITIVE_SDET_REGEX.search(clean_title))


SWE_ELIGIBLE_TITLE_REGEX = re.compile(
    r"\b("
    r"software\s+engineers?|"
    r"software\s+engineering\s+experts?|"
    r"software\s+developers?|"
    r"sdet|qa|test|automation|evaluations?"
    r")\b",
    re.IGNORECASE,
)

AI_EVAL_CONTRACT_DESC_REGEX = re.compile(
    r"\b("
    r"ai\s+training\s+and\s+evaluation|"
    r"ai\s+coding\s+assistants?|"
    r"evaluate\s+ai\s+coding|"
    r"software\s+engineering\s+evaluations?|"
    r"frontier\s+(?:ai|coding\s+agents?|models?|model\s+training|large\s+language\s+models?)|"
    r"paid\s+expert\s+interviews?|"
    r"rubric\s+that\s+frontier\s+ai|"
    r"choose\s+the\s+best\s+of\s+the\s+responses|"
    r"build\s+and\s+refine\s+evaluations?|"
    r"benchmark\s+and\s+improve\s+cutting-edge\s+ai"
    r")\b",
    re.IGNORECASE,
)


def is_ai_coding_eval_contract(
    title: str | None,
    description: str | None = "",
    source: str | None = "",
) -> bool:
    """
    Evaluates whether a software/coding role on an AI-evaluation platform (e.g. Mercor, Alignerr)
    represents an authentic AI coding evaluation, RLHF preference, or benchmark engineering contract
    even when the title is a generic SWE title (e.g. 'Software Engineering Expert', 'Software Engineer - Project Creation').
    """
    if not title or not title.strip():
        return False
    clean_title = title.strip()
    if NEGATIVE_TITLE_REGEX.search(clean_title):
        return False
    combined = f"{clean_title} {description or ''}"
    if has_jurisdiction_restriction(combined):
        return False
    if is_sdet_title(clean_title):
        return True
    src_low = str(source or "").strip().lower()
    if src_low in ("mercor", "alignerr", "global_remote", ""):
        return bool(SWE_ELIGIBLE_TITLE_REGEX.search(clean_title) and AI_EVAL_CONTRACT_DESC_REGEX.search(combined))
    return False


def is_india_or_remote_location(
    location_str: str | None,
    allow_unspecified: bool = False,
    text_snippet: str | None = None,
) -> bool:
    """
    Evaluates whether a location string corresponds to an Indian tech hub or a viable Global Remote role,
    strictly rejecting explicit US, UK, Canada, and overseas regions while avoiding blind 'Hybrid' traps.
    """
    if not location_str or not location_str.strip():
        return allow_unspecified
    loc = location_str.strip().lower()

    # Priority 0: Cross-border EOR/B2B override if remote context is present without jurisdiction lock
    if (
        text_snippet
        and re.search(r"\bremote\b", loc, re.IGNORECASE)
        and EOR_B2B_REGEX.search(text_snippet)
        and not has_jurisdiction_restriction(text_snippet)
    ):
        return True

    # Priority 1: Indian tech hub or explicit India reference
    if INDIAN_LOCATIONS_REGEX.search(loc):
        return True

    # Priority 2: Verified Global Remote / Worldwide / APAC (evaluates BEFORE foreign rejection so
    # 'United Kingdom (Remote - Worldwide)' or 'United States (Remote - Global)' is allowed,
    # while 'United States (Remote)' without Worldwide/Global/APAC is still rejected below)
    if GLOBAL_REMOTE_REGEX.search(loc):
        return True

    # Priority 3: Explicit Foreign Country rejection
    if FOREIGN_LOCATION_REGEX.search(loc):
        return False

    # Priority 4: Generic Remote without foreign territory
    return bool(re.search(r"\bremote\b", loc, re.IGNORECASE))


def evaluate_global_remote_signal(
    title: str | None,
    location: str | None,
    description: str | None,
    compensation_str: str | None = "",
) -> dict[str, Any]:
    """
    Evaluates 3-stage global remote eligibility:
    1. Foreign Currency / High USD/GBP/EUR compensation
    2. Cross-Border EOR / B2B Contractor signal
    3. Absence of hard jurisdiction / residency lock
    """
    title_str = str(title or "")
    loc_str = str(location or "").lower()
    full_text = f"{title_str} {location or ''} {description or ''} {compensation_str or ''}"

    has_currency = bool(FOREIGN_CURRENCY_REGEX.search(full_text))
    has_eor = bool(EOR_B2B_REGEX.search(full_text))
    has_jurisdiction = has_jurisdiction_restriction(full_text)

    is_remote_context = "remote" in loc_str or bool(GLOBAL_REMOTE_REGEX.search(loc_str))
    is_explicit_global_loc = bool(GLOBAL_REMOTE_REGEX.search(loc_str))

    reasons: list[str] = []
    if has_currency:
        reasons.append("Matches USD/EUR/GBP foreign currency compensation")
    if has_eor:
        reasons.append("Matches EOR / B2B contractor signal (Deel/Oyster/Mercor/B2B/global remote)")
    if has_jurisdiction:
        reasons.append("Flagged with jurisdiction or residency restriction")

    # Global remote override rule:
    # If remote context is present, has EOR/B2B signal (or explicit global location + foreign currency), and NO jurisdiction lock
    is_usd_eor = is_remote_context and (has_eor or (is_explicit_global_loc and has_currency)) and not has_jurisdiction
    eligible = is_usd_eor or is_india_or_remote_location(location, text_snippet=full_text)

    return {
        "is_usd_eor_remote": is_usd_eor,
        "has_foreign_currency": has_currency,
        "has_eor_signal": has_eor,
        "has_jurisdiction_lock": has_jurisdiction,
        "eligible": eligible,
        "reasons": reasons,
    }


def is_global_remote_eligible(
    location_str: str | None,
    text_snippet: str | None = None,
    allow_unspecified: bool = False,
) -> bool:
    """
    Determines whether a requisition is eligible for an international remote contractor
    based in India ($50k-$65k USD band).
    Checks both location string viability and filters out explicit legal/residency restrictions.
    """
    # 1. Reject if requirements or description contain hard jurisdiction locks
    if text_snippet and has_jurisdiction_restriction(text_snippet):
        return False

    # 2. Check for EOR / B2B global remote override
    if (
        text_snippet
        and location_str
        and re.search(r"\bremote\b", location_str, re.IGNORECASE)
        and EOR_B2B_REGEX.search(text_snippet)
    ):
        return True

    # 3. Evaluate location viability
    return is_india_or_remote_location(location_str, allow_unspecified=allow_unspecified, text_snippet=text_snippet)


def extract_linkedin_applicant_metrics(
    text: str | None,
    application_type: str = "LINKEDIN_EXTERNAL",
) -> dict[str, Any]:
    """
    Parses LinkedIn top-card header text to extract applicant competition metrics:
    - 'Be among the first 25 applicants' / 'Under 25 applicants'
    - 'N people clicked apply' / 'N applicants'
    - 'Over 100 people clicked apply' / 'Over 100 applicants'
    Distinguishes LINKEDIN_EASY_APPLY (true completed submissions) from LINKEDIN_EXTERNAL
    (outbound link clicks where only ~22% complete the external ATS form).
    """
    header_text = (text or "")[:1000]
    is_reposted = bool(re.search(r"\breposted\b", header_text, re.IGNORECASE))
    if "EASY_APPLY" in (application_type or "").upper():
        is_easy_apply = True
    elif "Responses managed off LinkedIn" in header_text:
        is_easy_apply = False
    elif "Easy Apply" in header_text:
        is_easy_apply = True
    else:
        is_easy_apply = False

    # 1. Check Over 100 saturation (note: SDUI text_content() often concatenates adjacent spans
    # like 'Over 100 people clicked applyPromoted' or 'Over 100 applicantsNo response', so do not
    # require a trailing word boundary \b after 'apply'/'applicants').
    if re.search(r"\bover\s+100\s+(?:people\s+clicked\s+apply|applicants?)", header_text, re.IGNORECASE):
        est_completed = 100 if is_easy_apply else 25
        return {
            "applicant_count": 100,
            "applicant_bucket": "100+",
            "is_early_applicant": False,
            "is_saturated": True,
            "is_reposted": is_reposted,
            "estimated_completed_applies": est_completed,
            "priority_boost": 0,
            "competition_badge": "🔥 100+ EASY APPLY" if is_easy_apply else "🔗 100+ CLICKS (~25 COMPLETED)",
        }

    # 2. Check explicit numeric count first ('0 applicantsCompany', '4 people clicked applyPromoted',
    # '37 people clicked applyResponses') so exact right-pane counts override generic left-card badges.
    num_match = re.search(
        r"(?<!\d)(\d{1,3})\s+(?:people\s+clicked\s+apply|applicants?)",
        header_text,
        re.IGNORECASE,
    )
    if num_match and not re.search(
        r"\b(?:first|under)\s+25\s+applicants",
        header_text[max(0, num_match.start() - 12) : num_match.end() + 5],
        re.IGNORECASE,
    ):
        cnt = int(num_match.group(1))
        if cnt < 10:
            bucket = "<10"
            is_early = True
            boost = 30
            badge = f"🎯 EARLY (<10: {cnt} APPLICANTS)"
        elif cnt < 25:
            bucket = "<25"
            is_early = True
            boost = 25
            badge = f"🎯 FIRST 25 ({cnt} APPLICANTS)"
        elif cnt <= 50:
            bucket = "25-50"
            is_early = False
            boost = 10
            badge = f"⚡ LOW COMPETITION ({cnt})"
        elif cnt <= 100:
            bucket = "50-100"
            is_early = False
            boost = 0
            badge = f"📊 MODERATE ({cnt})"
        else:
            bucket = "100+"
            is_early = False
            boost = 0
            badge = "🔥 100+ APPLICANTS"
        est_completed = cnt if is_easy_apply else max(1, round(cnt * 0.22))
        return {
            "applicant_count": cnt,
            "applicant_bucket": bucket,
            "is_early_applicant": is_early,
            "is_saturated": cnt >= 100,
            "is_reposted": is_reposted,
            "estimated_completed_applies": est_completed,
            "priority_boost": boost,
            "competition_badge": badge,
        }

    # 3. Check 'Be among the first 25 applicants', 'Under 25 applicants', or SDUI 'Be an early applicant'
    if re.search(
        r"\b(?:first\s+25\s+applicants|under\s+25\s+applicants|be\s+an\s+early\s+applicant)",
        header_text,
        re.IGNORECASE,
    ):
        return {
            "applicant_count": 12,
            "applicant_bucket": "<25",
            "is_early_applicant": True,
            "is_saturated": False,
            "is_reposted": is_reposted,
            "estimated_completed_applies": 12 if is_easy_apply else 4,
            "priority_boost": 25,
            "competition_badge": "🎯 FIRST 25 APPLICANTS",
        }

    return {
        "applicant_count": None,
        "applicant_bucket": "unknown",
        "is_early_applicant": False,
        "is_saturated": False,
        "is_reposted": is_reposted,
        "estimated_completed_applies": None,
        "priority_boost": 0,
        "competition_badge": "",
    }


def is_linkedin_posting_fresh_and_unsaturated(
    text: str | None,
    max_days: int = 3,
    is_sniper_24h: bool = False,
) -> tuple[bool, str]:
    """
    Inspects LinkedIn top-card / list-card metadata (first 800 characters of detail text)
    to enforce strict freshness and saturation invariants across all LinkedIn channels:
    1. Rejects any posting/reposting whose header age exceeds `effective_max_days`
       (`1` day for `sniper_fresh_24h`, `3` days for other channels).
    2. Rejects any recycled 'Reposted' job that is already saturated with
       'Over 100 people clicked apply' or 'Over 100 applicants'.
    Returns (is_valid, reason).
    """
    if not text or not text.strip():
        return True, "empty_metadata"

    effective_max_days = 1 if is_sniper_24h else max_days
    header_text = text[:800]

    # 1. Check relative age anchored to LinkedIn metadata separators ('·', 'Reposted', 'Posted', or line start)
    age_pattern = re.compile(
        r"(?:·|\b(?:re)?posted\b|^\s*)\s*(?:reposted\s+)?(\d+)\s+(minute|hour|day|week|month|year)s?\s+ago\b",
        re.IGNORECASE | re.MULTILINE,
    )
    for match in age_pattern.finditer(header_text):
        num = int(match.group(1))
        unit = match.group(2).lower()
        if unit in ("week", "month", "year"):
            return False, f"stale_age_{num}_{unit}s_ago"
        if unit == "day" and num > effective_max_days:
            return False, f"stale_age_{num}_days_ago"

    # 2. Check recycled Reposted + Over 100 applicants saturation
    metrics = extract_linkedin_applicant_metrics(header_text)
    if metrics["is_reposted"] and metrics["is_saturated"]:
        return False, "reposted_and_saturated_over_100_applicants"

    return True, "fresh"


# =============================================================================
# SPRINT A: 4-TIER COMPANY TAXONOMY & PRE-GEMINI COMPANY TIER GATE
# =============================================================================

# Hard-blocked IT services, Big4 consulting, staffing/bodyshops, and low-ROI aggregators.
# Always blocked in Tier-1 / denylist modes even when AI keywords appear in the JD.
DENY_SERVICES_STAFFING_REGEX = re.compile(
    r"\b(?:"
    r"tcs|tata\s*consultancy|infosys|wipro|hcl\s*(?:tech|technologies)?\b|cognizant|accenture|"
    r"capgemini|dxc|ntt\s*data|kyndryl|deloitte|ey\b|ernst\s*(?:&|and)\s*young|kpmg|pwc|pricewaterhouse|"
    r"tech\s*mahindra|ltimindtree|lti\b|mindtree|ust\b|cgi\b|virtusa|epam|endava|brillio|"
    r"publicis\s*sapient|persistent\s*systems?|mphasis|hexaware|zensar|coforge|birlasoft|"
    r"sonata\s*software|cyient|l&t\s*(?:tech(?:nolog(?:y|ies))?|infotech)|ltts\b|concentrix|genpact|"
    r"wns\b|exl\b|teleperformance|kpit\b|mastek|infogain|apexon|altimetrik|encora|citiustech|"
    r"impetus\s*tech|sutherland|firstsource|"
    r"jobgether|(?<!mettler-toledo\s)turing\b|bairesdev|uplers|recro|flexiple|quess|acl\s*digital|"
    r"whitecrow|randstad|teamlease|adecco|kelly\s*services|manpower|robert\s*half|apex\s*it|baker\s*tilly|"
    r"synechron|nagarro|globallogic|thoughtworks|xoriant|cigniti|qualitest|quali\s*test|"
    r"trigent|happiest\s*minds|valuelabs|value\s*labs|tata\s*elxsi|crossover|proxify|"
    r"itjobnotify|hirequotient|talent500|capco|slalom|mastech|collabera|teksystems|"
    r"tek\s*systems|kforce|insight\s*global|centric\s*consulting|yash\s*technologies|"
    r"donyati|ravh-it|staffing\s+solutions|recruiting\s+agency"
    r")\b",
    re.IGNORECASE,
)

# Tier 0: MAANG, Frontier AI Labs, Quant Leaders, and Elite High-Comp Cloud / Security / Fintech Orgs
TIER_0_DREAM_REGEX = re.compile(
    r"\b(?:"
    r"google|alphabet\b|amazon|aws\b|apple|microsoft|meta(?!\s*(?:data|morph|verse))|facebook|netflix|"
    r"stripe|databricks|snowflake|confluent|rubrik|palo\s*alto\s*networks|crowdstrike|atlassian|uber|"
    r"airbnb|linkedin|nvidia|openai|anthropic|xai\b|glean|rippling|cloudflare|datadog|coinbase|"
    r"d\.?\s*e\.?\s*shaw|waymo|scale\s*ai|github\b|groq\b|tower\s*research|arcesium|citadel|"
    r"two\s*sigma|jane\s*street|worldquant|anduril"
    r")\b",
    re.IGNORECASE,
)

# Tier 1A: Top-35+ Fortress GCCs & Global Tier-1 Enterprise Software / Semiconductor / Security Leaders
TIER_1A_FORTRESS_REGEX = re.compile(
    r"\b(?:"
    r"zscaler|okta|cohesity|servicenow|salesforce|adobe|intuit|paypal|visa|mastercard|"
    r"goldman\s*sachs|jpmorgan(?:\s*chase)?|j\.?\s*p\.?\s*morgan|jpmc\b|morgan\s*stanley|"
    r"walmart|target(?!\s*(?:market|recruiting|process))|"
    r"cisco|arista|qualcomm|amd\b|advanced\s*micro\s*devices|broadcom|mathworks|netapp|"
    r"pure\s*storage|everpure|nutanix|elastic|mongodb|gitlab|twilio|autodesk|sap(?!\s*ient)\b|"
    r"oracle|synopsys|cadence|analog\s*devices|hewlett[\s-]*packard\s*enterprise|hpe\b|"
    r"arm(?!\s*(?:y|or|ed))\b|akamai|splunk|ge\s*healthcare|general\s*electric\s*healthcare|"
    r"philips|siemens\s*healthineers|juniper\s*networks|docusign|workday|shopify|"
    r"block(?!\s*chain)\b|(?<!juniper\s)square(?!\s*(?:space|yards|enix))|robinhood|palantir|"
    r"plaid|hashicorp|check\s*point|fortinet|sentinelone|dynatrace|new\s*relic|pagerduty|"
    r"texas\s*instruments|intel\b|blackrock|wiz\b|snyk\b|applied\s*materials|kla\b|lam\s*research"
    r")\b",
    re.IGNORECASE,
)

# Tier 1B: Bengaluru Product Unicorns, High-Signal AI/DevTools Orgs & Quality Product GCCs
# Preserves 100% interview recall (OneTrust, Amadeus, Swiggy, CRED, Razorpay, Postman, etc.)
# and includes Gate 83 required AI/GCC targets + top Bengaluru product GCCs & AI startups.
TIER_1B_PRODUCT_GCC_REGEX = re.compile(
    r"\b(?:"
    r"swiggy|cred\b|razorpay|phonepe|flipkart|meesho|browserstack|postman|harness|tekion|"
    r"sprinklr|thoughtspot|freshworks|zeta\b|groww|zepto|deel\b|grammarly|canva|spotify|"
    r"doordash|instacart|figma|notion|vercel|supabase|linear|cursor|anysphere|perplexity|mistral|"
    r"cohere(?!\s+health)|hugging\s*face|huggingface|sarvam\s*ai|elevenlabs|runway|harvey\b|"
    r"sierra\b|cognition\b|together\s*ai|fireworks\s*ai|krutrim|"
    r"hubspot|zendesk|dropbox|box(?!\s*(?:ing|er))\b|slack|zoom\b|samsara|toast|brex|ramp|gusto|"
    r"chime|affirm|klarna|revolut|wise\b|adyen|n26|zomato|eternal\s*limited|dream11|myntra|nykaa|"
    r"urban\s*company|zoho\b|juspay|zerodha|wingify|makemytrip|goibibo|lenskart|ola\s*electric|"
    r"ather\s*energy|sharechat|games24x7|acko\b|bharatpe|cashfree|blinkit|bigbasket|rapido|"
    r"delhivery|policybazaar|whatfix|pine\s*labs|slice\b|glance\b|upstox|navi\b|porter\b|"
    r"cars24|ixigo|uniphore|observe\.?ai|kore\.?ai|pocket\s*fm|"
    r"docker|retool|airtable|zapier|hotstar|jiostar|jiohotstar|inmobi|pinterest|reddit|discord|"
    r"roblox|unity|miro|intercom|amplitude|mixpanel|sentry|launchdarkly|temporal|cockroach|"
    r"clickhouse|pinecone|weights\s*(?:&|and)\s*biases|w&b\b|modal|mercor|alignerr|langchain|"
    r"arize\s*ai|posthog|grafana|jfrog|sonarsource|circleci|dbt\s*labs|fivetran|asana|remote\.?com|"
    r"kraken|circle\b|nubank|zoox|c3\.?\s*ai|appian|veracode|tenable|qualys|cyberark|rapid7|"
    r"proofpoint|uipath|celonis|pegasystems|monday\.com|"
    r"ping\s*identity|amadeus|onetrust|rakuten|siemens|veeam|genesys|mcafee|"
    r"zebra\s*technologies|elsevier|prudential|fidelity|black\s*duck|solventum|dexcom|"
    r"amgen|illumina|alcon|nxp|micron|marvell|mediatek|western\s*digital|f5\s*networks|ciena|"
    r"seagate|infineon|keysight|teradyne|harman|"
    r"lowe'?s\s*india|tesco|expedia|booking\s*holdings|booking\.com|agoda|sabre|nike\s*tech|"
    r"wayfair|grab\b|gojek|lyft\b|bank\s*of\s*america|capital\s*one|fis\b|medtronic|stryker|"
    r"boston\s*scientific|optum|boeing|airbus|ge\s*aerospace|delta\s*air\s*lines|"
    r"electronic\s*arts|zynga|take-two|"
    r"thomson\s*reuters|lseg|london\s*stock|citi(?:bank|group)?\b|"
    r"barclays|bny(?:\s*mellon)?|bank\s*of\s*new\s*york|wells\s*fargo|american\s*express|amex|"
    r"hsbc|standard\s*chartered|mufg|bosch|hp(?:\s*inc)?\b|hewlett\s*packard|danaher|"
    r"thermo\s*fisher|honeywell|ge\s*vernova|volvo|mercedes|mbrdi|bmw|schneider|abb\b|"
    r"ericsson|nokia|motorola|samsung|sony|lg\s*soft|dell\b|ibm\b|red\s*hat|suse|canonical|"
    r"cloudera|teradata|informatica|veeva|citrix|vmware|chargebee|clevertap|moengage|gupshup|"
    r"druva|icertis|amagi|innovaccer|darwinbox|highradius|hasura|lambdatest|penguin\s*solutions|"
    r"sprinto|highlevel|experian|equifax|transunion|fiserv|chubb|allianz|swiss\s*re|natwest|ubs|"
    r"deutsche\s*bank|soci[eé]t[eé]\s*g[eé]n[eé]rale|bnp\s*paribas|state\s*street|northern\s*trust|"
    r"nasdaq|factset|bloomberg|s&p\s*global|sp\s*global|standard\s*(?:&|and)\s*poor'?s|"
    r"moody|morningstar|verisk|wolters\s*kluwer"
    r")\b",
    re.IGNORECASE,
)

# High-signal AI QA / LLM Evaluation keywords that qualify unlisted non-denied orgs
HIGH_SIGNAL_AI_QA_REGEX = re.compile(
    r"\b(?:"
    r"llm\s*eval(?:uation)?|ai\s*qa|genai\s*qa|agentic\s*(?:ai|qa|test(?:ing)?)|"
    r"ai\s*quality\s*engineer|ai\s*test\s*engineer|evaluation\s*engineer|"
    r"ai\s*red\s*team|ml\s*quality|llm\s*testing|ai\s*evaluation|"
    r"ai\s*automation\s*architect|genai\s*test(?:ing)?|rag\s*eval(?:uation)?"
    r")\b",
    re.IGNORECASE,
)

AI_EVAL_PLATFORM_SLUGS = {"mercor", "alignerr"}


def is_denied_services_or_staffing(company_name: str, extra_denylist: list[str] | None = None) -> bool:
    """Returns True if the company matches IT services, Big4 consulting, staffing, or job-board spam."""
    name = (company_name or "").strip()
    if not name:
        return False
    if DENY_SERVICES_STAFFING_REGEX.search(name):
        return True
    if extra_denylist:
        nl = name.lower()
        for tok in extra_denylist:
            t = str(tok or "").strip().lower()
            if t and re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", nl):
                return True
    return False


def classify_company_tier(
    company_name: str,
    ats_provider: str = "",
    slug: str = "",
    extra_allowlist: list[str] | None = None,
    extra_denylist: list[str] | None = None,
) -> tuple[str, str]:
    """
    Classifies any organization into ``(tier, org_category)``:
      - ``("DENY_AGGREGATOR", "aggregator")``
      - ``("DENY_SERVICES_STAFFING", "services_staffing")``
      - ``("TIER_0_DREAM", "dream_maang_ai")``
      - ``("TIER_1A_FORTRESS", "fortress_gcc")``
      - ``("TIER_1B_PRODUCT_GCC", "product_unicorn" | "ai_eval")``
      - ``("TIER_2_MID", "mid_tier")``
    """
    prov = (ats_provider or "").strip().lower()
    sl = (slug or "").strip().lower()
    name = (company_name or "").strip()

    if prov == "global_remote":
        if sl in AI_EVAL_PLATFORM_SLUGS:
            return "TIER_1B_PRODUCT_GCC", "ai_eval"
        return "DENY_AGGREGATOR", "aggregator"

    if is_denied_services_or_staffing(name, extra_denylist=extra_denylist):
        return "DENY_SERVICES_STAFFING", "services_staffing"

    if extra_allowlist:
        nl = name.lower()
        for tok in extra_allowlist:
            t = str(tok or "").strip().lower()
            if t and re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", nl):
                return "TIER_1B_PRODUCT_GCC", "product_unicorn"

    if TIER_0_DREAM_REGEX.search(name):
        return "TIER_0_DREAM", "dream_maang_ai"
    if TIER_1A_FORTRESS_REGEX.search(name):
        return "TIER_1A_FORTRESS", "fortress_gcc"
    if TIER_1B_PRODUCT_GCC_REGEX.search(name):
        return "TIER_1B_PRODUCT_GCC", "product_unicorn"
    return "TIER_2_MID", "mid_tier"


def evaluate_company_tier_gate(
    company_name: str,
    title: str = "",
    description: str = "",
    ats_provider: str = "",
    slug: str = "",
    targeting_cfg: Any = None,
) -> dict[str, Any]:
    """
    Unified Pre-Gemini Company Tier Gate across all 4 discovery tracks & Cloud CI.
    Returns:
      ``{"allowed": bool, "tier": str, "org_category": str, "reason": str, "is_ai_exception": bool}``
    """
    if targeting_cfg is None:
        from src.config import load_app_config

        targeting_cfg = load_app_config().targeting

    mode = (getattr(targeting_cfg, "mode", "tier1_balanced") or "tier1_balanced").strip().lower()
    extra_allow = list(getattr(targeting_cfg, "extra_company_allowlist", []) or [])
    extra_deny = list(getattr(targeting_cfg, "extra_company_denylist", []) or [])
    allow_ai_unknown = bool(getattr(targeting_cfg, "allow_high_signal_ai_qa_unknown_orgs", True))
    enable_aggs = bool(getattr(targeting_cfg, "enable_global_remote_aggregators", False))
    enable_ai_eval = bool(getattr(targeting_cfg, "enable_ai_eval_platforms", True))

    tier, cat = classify_company_tier(
        company_name=company_name,
        ats_provider=ats_provider,
        slug=slug,
        extra_allowlist=extra_allow,
        extra_denylist=extra_deny,
    )

    if mode == "broad":
        return {"allowed": True, "tier": tier, "org_category": cat, "reason": "broad_mode", "is_ai_exception": False}

    # Global remote aggregators & AI eval platforms
    if tier == "DENY_AGGREGATOR":
        if enable_aggs:
            return {
                "allowed": True,
                "tier": tier,
                "org_category": cat,
                "reason": "aggregators_enabled",
                "is_ai_exception": False,
            }
        return {
            "allowed": False,
            "tier": tier,
            "org_category": cat,
            "reason": "denied_aggregator",
            "is_ai_exception": False,
        }
    if cat == "ai_eval" and not enable_ai_eval:
        return {
            "allowed": False,
            "tier": tier,
            "org_category": cat,
            "reason": "ai_eval_disabled",
            "is_ai_exception": False,
        }

    # Hard block IT services, Big4 consulting, staffing, and spam (even if JD mentions AI)
    if tier == "DENY_SERVICES_STAFFING":
        return {
            "allowed": False,
            "tier": tier,
            "org_category": cat,
            "reason": f"denied_services_or_staffing:{company_name}",
            "is_ai_exception": False,
        }

    if mode == "denylist_ranked":
        return {
            "allowed": True,
            "tier": tier,
            "org_category": cat,
            "reason": f"passed_denylist:{tier}",
            "is_ai_exception": False,
        }

    allowed_tiers = (
        targeting_cfg.effective_allowed_tiers()
        if hasattr(targeting_cfg, "effective_allowed_tiers")
        else {"TIER_0_DREAM", "TIER_1A_FORTRESS", "TIER_1B_PRODUCT_GCC"}
    )
    if tier in allowed_tiers:
        return {
            "allowed": True,
            "tier": tier,
            "org_category": cat,
            "reason": f"tier_match:{tier}",
            "is_ai_exception": False,
        }

    # High-signal AI QA / LLM Evaluation exception for non-denied unlisted product startups
    if allow_ai_unknown:
        probe_text = f"{title or ''} {(description or '')[:800]}"
        if HIGH_SIGNAL_AI_QA_REGEX.search(probe_text):
            return {
                "allowed": True,
                "tier": "AI_SIGNAL_EXCEPTION",
                "org_category": "ai_startup",
                "reason": "high_signal_ai_qa_exception",
                "is_ai_exception": True,
            }

    return {
        "allowed": False,
        "tier": tier,
        "org_category": cat,
        "reason": f"below_tier_threshold:{tier}_in_{mode}",
        "is_ai_exception": False,
    }
