"""
Referral Reconnaissance & Dual-Funnel Outreach Engine.
Formulates high-conversion, proof-of-work referral requests citing exact Requisition IDs
and candidate architecture metrics while strictly enforcing platform character limits
(<300 chars for LinkedIn Connection Requests, <1000 chars for InMail pitches).
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
from datetime import datetime, timezone
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TARGET_COMPANIES_CONFIG = os.path.join(PROJECT_ROOT, "data", "config", "target_companies.json")
ALLOWED_TOOLS_WHITELIST = os.path.join(PROJECT_ROOT, "data", "profile", "allowed_tools_whitelist.json")

# Employer-exclusive claims/tools/metrics that MUST NEVER be attributed to a different past employer
# in referral connection notes, DMs, or InMails (prevents cross-employer hallucinations like
# attributing ValueLabs' "30+ microservices / Dynatrace / Kafka" onto Dunzo).
EMPLOYER_ALIASES: dict[str, tuple[str, ...]] = {
    "ValueLabs": ("valuelabs", "value labs"),
    "Dunzo": ("dunzo",),
    "Tata Elxsi": ("tata elxsi",),
}

EMPLOYER_EXCLUSIVE_SIGNATURES: dict[str, tuple[str, ...]] = {
    "ValueLabs": (
        "30+ microservices",
        "dynatrace",
        "harness",
        "bugbot",
        "stlc",
        "mosaic",
        "azure devops",
        "airline",
        "472 offline",
        "argo cronworkflows",
        "argo workflows",
        "kong ai gateway",
        "kong api gateway",
        "1,500+ tests",
        "1500+ tests",
        "1,125",
        "pnr linking",
        "readyapi",
        "teamcity",
    ),
    "Dunzo": (
        "ekam",
        "merchant service",
        "google metrics explorer",
        "postgresql",
        "kubectl",
        "quick-commerce",
    ),
    "Tata Elxsi": (
        "ott",
        "appium",
        "testrail",
        "charles proxy",
        "burp suite",
        "1.9 to 3.5",
        "5 man-days",
    ),
}

FORBIDDEN_CLIENT_IDENTIFIERS: tuple[str, ...] = (
    "unitedairlines",
    "united airlines",
    "konnectvault",
    "coair.com",
    "bos-bugbotv2",
    "mosaic_eqe",
    "ual.com",
)


def validate_referral_outreach_text(
    text: str,
    whitelist_path: str | None = None,
) -> tuple[bool, list[str]]:
    """
    Deterministic anti-hallucination and employer-boundary guardrail for LinkedIn referral
    connection notes, DMs, and InMails.

    Blocks:
    1. Any tool in `learning_roadmap` or `disallowed_hallucinations` (e.g. TypeScript, Pact, WireMock, Cypress).
    2. Cross-employer misattribution (e.g., citing ValueLabs' `30+ microservices` / `Dynatrace` / `Harness`
       inside a bullet/sentence that attributes the work to `Dunzo` or `Tata Elxsi`).
    3. Confidential internal client identifiers (`UnitedAirlines`, `konnectvault`, `coair.com`, etc.).
    4. Stale experience numbers (`6.8 YOE` / `6.8 years`).
    """
    violations: list[str] = []
    if not text or not text.strip():
        return False, ["Outreach text is empty."]

    low_full = text.lower()

    # 1. Stale YOE check
    if re.search(r"\b6\.8\s*(?:yoe|yrs?|years?)\b", low_full):
        violations.append("Stale experience figure '6.8' detected; must use dynamic '7 YOE'.")

    # 2. Confidential client identifiers
    for forbidden in FORBIDDEN_CLIENT_IDENTIFIERS:
        if forbidden in low_full:
            violations.append(f"Confidential client identifier '{forbidden}' must never appear in outreach.")

    # 3. Roadmap & disallowed hallucination tools from allowed_tools_whitelist.json
    wl_file = whitelist_path or ALLOWED_TOOLS_WHITELIST
    blocked_tools: list[str] = ["typescript", "pact", "wiremock", "cypress", "golang", "rust"]
    if os.path.exists(wl_file):
        try:
            with open(wl_file, "r", encoding="utf-8") as f:
                wl_data = json.load(f)
            blocked_tools = sorted(
                {
                    str(t).strip().lower()
                    for t in (wl_data.get("learning_roadmap") or []) + (wl_data.get("disallowed_hallucinations") or [])
                    if str(t).strip()
                }
            )
        except Exception:
            pass

    for tool in blocked_tools:
        if re.search(rf"(?<![a-z0-9]){re.escape(tool)}(?![a-z0-9])", low_full):
            violations.append(f"Blocked/ungrounded roadmap or disallowed tool '{tool}' found in outreach text.")

    # 4. Line/sentence-level strict employer-boundary attribution guard
    # Split by newline and sentence punctuation (preserving decimals/URLs safely)
    segments = [seg.strip() for seg in re.split(r"[\n]+|(?<=[.!?])\s+", text) if seg.strip()]
    for seg in segments:
        seg_low = seg.lower()
        mentioned_employers = [
            emp
            for emp, aliases in EMPLOYER_ALIASES.items()
            if any(re.search(rf"\b{re.escape(a)}\b", seg_low) for a in aliases)
        ]
        if not mentioned_employers:
            continue

        # Check whether any employer-exclusive signature belongs to an employer NOT named in this segment
        # (or if a segment mixes exclusive signatures from 2 different employers on the same attributed line)
        matched_owners: dict[str, list[str]] = {}
        for owner_emp, signatures in EMPLOYER_EXCLUSIVE_SIGNATURES.items():
            for sig in signatures:
                if re.search(rf"(?<![a-z0-9]){re.escape(sig)}(?![a-z0-9])", seg_low):
                    matched_owners.setdefault(owner_emp, []).append(sig)

        for owner_emp, sigs in matched_owners.items():
            if owner_emp not in mentioned_employers:
                violations.append(
                    f"Employer-boundary mismatch: {sigs} belong to {owner_emp}, "
                    f"not {', '.join(mentioned_employers)} in segment: '{seg[:110]}'"
                )

    return len(violations) == 0, violations


CANDIDATE_PORTFOLIO = "https://manjunathhk.netlify.app/"
CANDIDATE_LINKEDIN = "https://www.linkedin.com/in/manjunath-h-k/"
CANDIDATE_NAME = "Manjunath H K"
CANDIDATE_EXPERIENCE = "7 YOE"
CANDIDATE_PAST_COMPANIES = ("value labs", "valuelabs", "dunzo", "tata elxsi")
CANDIDATE_ALMA_MATER = ("sjce", "sri jayachamarajendra", "jss science and technology", "jssstu")
INFLUENCER_KEYWORDS = (
    "top voice",
    "influencer",
    "youtuber",
    "content creator",
    "keynote speaker",
    "tedx",
    "newsletter",
    "career coach",
    "hiring coach",
    "job coach",
    "resume writer",
    "podcast",
    "10k+",
    "20k+",
    "50k+",
    "100k+",
    "followers",
)

# Top-30 Fortress GCCs & Non-Calendar FY Unlock Orgs (60-day notice friendly, high balance-sheet stability)
# Tuple: (match_regex, exclude_regex_or_None, rank, fy_unlock_wave, priority_boost, badge_label)
FORTRESS_TOP30_RULES: tuple[tuple[str, str | None, int, str, int, str], ...] = (
    # Wave 1: Oct 31 FYE -> New FY Budgets Unlocked NOW (November)
    (r"\bsynopsys\b", None, 3, "WAVE_1_NOV", 40, "🏰 FORTRESS · FY UNLOCKED (NOV)"),
    (r"\b(hewlett[\s-]+packard enterprise|hpe)\b", None, 31, "WAVE_1_NOV", 40, "🏰 FORTRESS · FY UNLOCKED (NOV)"),
    (r"\banalog devices\b", None, 32, "WAVE_1_NOV", 40, "🏰 FORTRESS · FY UNLOCKED (NOV)"),
    # Wave 2: Nov FYE -> New FY Budgets Unlock Dec 1
    (r"\badobe\b", None, 8, "WAVE_2_DEC", 40, "🏰 FORTRESS · FY UNLOCK (DEC)"),
    # Wave 3: Jan 31 FYE -> Pipeline Screening Dec/Jan, Budgets Unlock Feb 1
    (r"\bnvidia\b", None, 1, "WAVE_3_JAN", 35, "🏰 FORTRESS #1 · JAN FY WAVE"),
    (r"\bcrowdstrike\b", None, 9, "WAVE_3_JAN", 35, "🏰 FORTRESS · JAN FY WAVE"),
    (r"\bwalmart\b", None, 12, "WAVE_3_JAN", 35, "🏰 FORTRESS · JAN FY WAVE"),
    (
        r"\btarget\b",
        r"\b(target\s+(?:process|market|recruiting)|targeting|retarget)\b",
        14,
        "WAVE_3_JAN",
        35,
        "🏰 FORTRESS · JAN FY WAVE",
    ),
    (r"\bworkday\b", None, 15, "WAVE_3_JAN", 35, "🏰 FORTRESS · JAN FY WAVE"),
    (r"\bdatabricks\b", None, 16, "WAVE_3_JAN", 35, "🏰 FORTRESS · JAN FY WAVE"),
    (r"\bsnowflake\b", None, 22, "WAVE_3_JAN", 35, "🏰 FORTRESS · JAN FY WAVE"),
    (r"\brubrik\b", None, 25, "WAVE_3_JAN", 35, "🏰 FORTRESS · JAN FY WAVE"),
    (r"\bautodesk\b", None, 26, "WAVE_3_JAN", 35, "🏰 FORTRESS · JAN FY WAVE"),
    (r"\bgitlab\b", None, 27, "WAVE_3_JAN", 35, "🏰 FORTRESS · JAN FY WAVE"),
    (r"\bsalesforce\b", None, 30, "WAVE_3_JAN", 35, "🏰 FORTRESS · JAN FY WAVE"),
    # Core Top-30 Fortress GCCs (Calendar / Mid-Year FY)
    (r"\bservicenow\b", None, 2, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
    (r"\barista\b", None, 4, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
    (r"\bcadence\b", None, 5, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
    (r"\bpalo alto networks\b", None, 6, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
    (r"\bsap\b", r"\b(publicis\s*sapient|sapient)\b", 7, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
    (r"\bapple\b", None, 10, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
    (r"\b(google|alphabet)\b", None, 11, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
    (r"\batlassian\b", None, 13, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
    (r"\bqualcomm\b", None, 17, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
    (r"\bamd\b", None, 18, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
    (r"\btexas instruments\b", None, 19, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
    (r"\bzscaler\b", None, 20, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
    (r"\bnutanix\b", None, 21, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
    (r"\bstripe\b", None, 23, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
    (r"\bdatadog\b", None, 24, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
    (r"\b(jpmorgan(?:\s*chase)?|j\.?\s*p\.?\s*morgan|jpmc)\b", None, 28, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
    (r"\bintuit\b", None, 29, "CORE_FORTRESS", 30, "🏰 FORTRESS TOP-30"),
)

# Unified Curated Tier-0/1 High-ROI Referral Organizations (used by InterviewRouter, BulkApply & SLA Engine).
# Deliberately excludes lower-ROI/broad dream_org companies (OneTrust, Barclays, Vodafone, HP Inc, NielsenIQ, Citi)
# so those cold-apply immediately without consuming referral bandwidth.
ELITE_REFERRAL_ORGS: tuple[tuple[str, str], ...] = (
    (r"\bamazon\b", "ELITE_PRODUCT_MAANG"),
    (r"\bmicrosoft\b", "ELITE_PRODUCT_MAANG"),
    (r"\bmeta(?!\s*(?:data|morph|verse))\b|\bfacebook\b", "ELITE_PRODUCT_MAANG"),
    (r"\bnetflix\b", "ELITE_PRODUCT_MAANG"),
    (r"\buber\b", "ELITE_PRODUCT_TIER1"),
    (r"\blinkedin\b", "ELITE_PRODUCT_TIER1"),
    (r"\bairbnb\b", "ELITE_PRODUCT_TIER1"),
    (r"\bcoinbase\b", "ELITE_PRODUCT_TIER1"),
    (r"\bconfluent\b", "ELITE_PRODUCT_TIER1"),
    (r"\bglean\b|\brippling\b|\bwaymo\b|\bscale\s+ai\b", "ELITE_AI_PRODUCT"),
    (r"\bopenai\b|\banthropic\b", "ELITE_AI_LAB"),
    (r"\bokta\b|\bcloudflare\b|\bsentinelone\b", "ELITE_SECURITY_TIER1"),
    (r"\bcohesity\b|\bnetapp\b|\bpure\s*storage\b|\beverpure\b|\bcisco\b|\bmathworks\b", "ELITE_INFRA_GCC"),
    (r"\belastic\b|\bmongodb\b|\btwilio\b|\bfigma\b", "ELITE_PRODUCT_TIER1"),
    (r"\bvisa\b|\bmastercard\b|\bpaypal\b", "ELITE_PAYMENTS_GCC"),
    (r"\bgoldman\s+sachs\b|\bmorgan\s+stanley\b|\bd\.?\s*e\.?\s*shaw\b", "ELITE_FINTECH_GCC"),
    (r"\brazorpay\b|\bphonepe\b|\bswiggy\b|\bflipkart\b|\bcred\b", "ELITE_INDIAN_UNICORN"),
    (r"\bge\s+healthcare\b|\bphilips\b|\bsiemens\s+healthineers\b", "ELITE_MEDTECH_GCC"),
)


def is_high_roi_referral_org(company_name: str | None) -> tuple[bool, str, bool]:
    """
    Unified High-ROI Referral Classifier.
    Returns ``(is_high_roi, reason_label, is_fortress_or_tier0)``:
      1. Top-30 Fortress GCC cohort (72h SLA)
      2. Curated `ELITE_REFERRAL_ORGS` (48h SLA, or 72h for MAANG/AI Labs)
    """
    comp = (company_name or "").strip()
    if not comp:
        return False, "", False

    fortress = classify_fortress_company(comp)
    if fortress.get("is_fortress_org"):
        rank = fortress.get("fortress_rank")
        badge = fortress.get("fortress_badge") or "FORTRESS TOP-30"
        return True, f"FORTRESS_TOP30 (#{rank} {badge})", True

    for pat, label in ELITE_REFERRAL_ORGS:
        if re.search(pat, comp, re.IGNORECASE):
            is_tier0 = label in ("ELITE_PRODUCT_MAANG", "ELITE_AI_LAB", "ELITE_AI_PRODUCT")
            return True, label, is_tier0

    return False, "", False


def classify_fortress_company(company_name: str | None) -> dict[str, Any]:
    """Identifies whether a company belongs to the 60-day-friendly Top-30 Fortress GCC / FY Unlock cohort."""
    name = (company_name or "").strip().lower()
    if not name:
        return {
            "is_fortress_org": False,
            "fortress_rank": None,
            "fy_unlock_wave": "",
            "fortress_priority_boost": 0,
            "fortress_badge": "",
        }
    for inc_pat, exc_pat, rank, wave, boost, badge in FORTRESS_TOP30_RULES:
        if re.search(inc_pat, name, re.IGNORECASE):
            if exc_pat and re.search(exc_pat, name, re.IGNORECASE):
                continue
            return {
                "is_fortress_org": True,
                "fortress_rank": rank,
                "fy_unlock_wave": wave,
                "fortress_priority_boost": boost,
                "fortress_badge": badge,
            }
    return {
        "is_fortress_org": False,
        "fortress_rank": None,
        "fy_unlock_wave": "",
        "fortress_priority_boost": 0,
        "fortress_badge": "",
    }


def parse_follower_count(text: str | int | None) -> int:
    """Parses follower counts like '12,400 followers', '15.2K followers', or integer values."""
    if isinstance(text, int):
        return text
    if not text or not isinstance(text, str):
        return 0
    m = re.search(r"(\d+(?:[\.,]\d+)?)\s*([kKmM])?\+?\s*followers", text, re.IGNORECASE)
    if not m:
        # Check bare number string if passed directly
        m2 = re.fullmatch(r"\s*(\d+(?:,\d+)*)\s*", text)
        if m2:
            return int(m2.group(1).replace(",", ""))
        return 0
    raw_num = m.group(1).replace(",", "")
    suffix = (m.group(2) or "").lower()
    try:
        val = float(raw_num)
        if suffix == "k":
            return int(val * 1000)
        if suffix == "m":
            return int(val * 1_000_000)
        return int(val)
    except Exception:
        return 0


def is_verified_current_employee(headline: str, target_company: str, experience_text: str = "") -> bool:
    """Verifies that a lead is currently employed at `target_company` and NOT a former ('Ex-') employee."""
    comp = (target_company or "").strip().lower()
    if not comp:
        return False
    hl = (headline or "").strip().lower()
    exp = (experience_text or "").strip().lower()
    combined = f"{hl} {exp}".strip()

    # Check if company name is present at all
    comp_tokens = [t for t in re.split(r"[^a-z0-9]+", comp) if len(t) >= 2]
    primary_token = comp_tokens[0] if comp_tokens else comp
    if comp not in combined and primary_token not in combined:
        return False

    # Reject explicit former-employee markers attached to target company (e.g., "Ex-Swiggy", "Ex Swiggy", "Formerly at Swiggy")
    for tok in {comp, primary_token}:
        ex_pattern = rf"\b(ex[-\s]+|former\s+.*?\b|previously\s+.*?\b|past\s+.*?\b|intern\s+at\s+){re.escape(tok)}\b"
        if re.search(ex_pattern, hl):
            # Only allow if they also explicitly state current role "@ <Company>" before the "Ex-" clause
            current_pattern = rf"^(?!.*\bex[-\s]+{re.escape(tok)}).*?(@|at\s+)\s*{re.escape(tok)}\b"
            if not re.search(current_pattern, hl):
                return False

    # Reject if headline starts with "Ex-" or "Former" for that company
    return not re.search(rf"\bex[-\s]*{re.escape(primary_token)}\b", hl)


def score_referral_candidate(candidate: dict[str, Any], target_company: str) -> dict[str, Any]:
    """Scores a potential referral contact (0-100) to prioritize 'Low-Key High-Responders' and reject influencers/ex-employees.

    Expected `candidate` keys:
      - name: str
      - headline: str
      - profile_url: str
      - followers: int | str (optional)
      - activity_snippet / post_text: str (optional)
      - is_post_author: bool (optional)
      - post_url: str (optional)
      - experience_text: str (optional)
      - tenure_months: int (optional)
    """
    headline = str(candidate.get("headline") or "").strip()
    hl_low = headline.lower()
    exp_text = str(candidate.get("experience_text") or "").strip()
    activity = str(candidate.get("activity_snippet") or candidate.get("post_text") or "").strip().lower()
    followers = parse_follower_count(candidate.get("followers") or headline)

    reasons: list[str] = []

    # 1. Hard Reject: Not a verified current employee (e.g. "Ex-Swiggy" or unverified company)
    if not is_verified_current_employee(headline, target_company, experience_text=exp_text):
        return {
            **candidate,
            "eligible": False,
            "responder_score": -100,
            "tier": "REJECTED_NOT_CURRENT_EMPLOYEE",
            "reasons": [f"Not verified as current employee at {target_company} (or matched 'Ex-{target_company}')"],
        }

    # 2. Hard Reject: High-follower LinkedIn Influencer (> 3,000 followers) or Creator/Top Voice headline
    if followers > 3000:
        return {
            **candidate,
            "eligible": False,
            "responder_score": -100,
            "tier": "REJECTED_INFLUENCER",
            "reasons": [f"High follower count ({followers} > 3,000 cap) -> <1% DM response rate"],
        }

    for inf_kw in INFLUENCER_KEYWORDS:
        if inf_kw in hl_low:
            return {
                **candidate,
                "eligible": False,
                "responder_score": -100,
                "tier": "REJECTED_INFLUENCER",
                "reasons": [f"Influencer/Creator headline marker ('{inf_kw}') -> low referral conversion"],
            }

    score = 20  # Base score for verified current employee

    # 3. Tier S Boost: Authored a Hiring / Referral Post (+45 pts) or 1st-Degree Connection (+40 pts)
    has_referral_post = bool(
        candidate.get("is_post_author")
        or candidate.get("post_url")
        or re.search(
            r"\b(hiring|happy to refer|dm for referral|open role|we're looking for|drop your resume)\b", activity
        )
    )
    is_first_degree = bool(
        candidate.get("is_first_degree")
        or str(candidate.get("degree") or "").strip().lower() in ("1st", "1")
        or re.search(r"\b1st(\s+degree)?\b", f"{hl_low} {exp_text.lower()}")
    )
    if has_referral_post:
        score += 45
        reasons.append("Authored hiring/referral post (+45)")
    if is_first_degree:
        score += 40
        reasons.append("1st-degree connection (free direct Message unlocked, 0 note cap) (+40)")

    # 4. Shared Warm Affinity: Ex-Dunzo / Ex-Value Labs / Ex-Tata Elxsi / SJCE Alumni (+35 pts)
    combined_bg = f"{hl_low} {exp_text.lower()}"
    if any(co in combined_bg for co in CANDIDATE_PAST_COMPANIES):
        score += 35
        reasons.append("Shared past employer overlap (Value Labs / Dunzo / Tata Elxsi) (+35)")
    elif any(sch in combined_bg for sch in CANDIDATE_ALMA_MATER):
        score += 35
        reasons.append("Shared alma mater (SJCE / JSS) (+35)")

    # 5. Role Relevance: Same-Function Peer IC vs Hiring Manager vs C-Suite
    if re.search(r"\b(vp|vice president|chief|cto|ceo|president|partner)\b", hl_low):
        score -= 30
        reasons.append("Executive/VP title (-30)")
    elif re.search(r"\b(sdet|qa|quality\s*engineer|test\s*engineer|automation\s*engineer)\b", hl_low):
        if re.search(r"\b(manager|lead|staff|principal|architect|head)\b", hl_low):
            score += 25
            reasons.append("QA/SDET Hiring Lead or Architect (+25)")
        else:
            score += 25
            reasons.append("Same-function Peer SDET/QA IC (+25)")
    elif re.search(r"\b(engineering\s*manager|talent\s*acquisition|technical\s*recruiter|recruiter)\b", hl_low):
        score += 20
        reasons.append("Engineering Manager / Technical Recruiter (+20)")
    elif re.search(r"\b(software\s*engineer|sde|member\s*of\s*technical\s*staff|mts|senior\s*engineer)\b", hl_low):
        score += 15
        reasons.append("Peer Software Engineer IC (+15)")

    # 6. Recent Joiner Empathy (< 18 months) (+15 pts)
    tenure = candidate.get("tenure_months")
    if isinstance(tenure, (int, float)) and 1 <= tenure <= 18:
        score += 15
        reasons.append(f"Recent joiner ({int(tenure)} mos) (+15)")

    # 7. Low-Key Follower Sweet Spot (50 to 2,500 followers -> +10; <50 ghost account -> -15)
    if 50 <= followers <= 2500:
        score += 10
        reasons.append(f"Low-key active follower count ({followers}) (+10)")
    elif 0 < followers < 50:
        score -= 15
        reasons.append(f"Inactive/ghost follower count ({followers} < 50) (-15)")

    # 8. Local Hub Proximity (Bengaluru / Karnataka) (+10 pts)
    loc_text = f"{str(candidate.get('location') or '').lower()} {hl_low}"
    if any(hub in loc_text for hub in ("bengaluru", "bangalore", "karnataka")):
        score += 10
        reasons.append("Local Bengaluru hub peer (+10)")

    final_score = max(0, min(100, score))
    if has_referral_post:
        tier = "TIER_S_POST_AUTHOR"
    elif final_score >= 70:
        tier = "TIER_A_WARM_PEER_OR_ALUMNI"
    elif final_score >= 45:
        tier = "TIER_B_VERIFIED_PEER"
    else:
        tier = "TIER_C_GENERAL_EMPLOYEE"

    return {
        **candidate,
        "eligible": True,
        "responder_score": final_score,
        "tier": tier,
        "reasons": reasons,
        "fallback_sla_hours": 48 if tier in ("TIER_S_POST_AUTHOR", "TIER_A_WARM_PEER_OR_ALUMNI") else 72,
    }


class InterviewRouter:
    """Determines whether a job should be Fast-Sniped immediately, routed via Post-Author DM, or held for a 36h Referral SLA."""

    @staticmethod
    def compute_job_age_hours(job_payload: dict[str, Any]) -> float | None:
        """Calculates job age in hours from `posted_at` timestamp if available."""
        details = job_payload.get("job_details") or {}
        raw_posted = job_payload.get("posted_at") or details.get("posted_at")
        if not raw_posted:
            return None
        try:
            if isinstance(raw_posted, datetime):
                dt = raw_posted
            else:
                dt = datetime.fromisoformat(str(raw_posted).replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
            delta = datetime.utcnow() - dt
            return max(0.0, round(delta.total_seconds() / 3600.0, 2))
        except Exception:
            return None

    @classmethod
    def classify_job_strategy(
        cls,
        job_payload: dict[str, Any],
        matched_posts: list[dict[str, Any]] | None = None,
        sla_hours: float | None = None,
    ) -> dict[str, Any]:
        """Classifies a job into the 3-Tier Interview Routing Matrix."""
        from src.config import load_app_config
        from src.ingestion.filters import classify_company_tier

        details = job_payload.get("job_details") or {}
        comp_name = extract_company_name(job_payload)
        fortress_info = classify_fortress_company(comp_name)
        is_high_roi, high_roi_label, is_fortress_or_t0 = is_high_roi_referral_org(comp_name)
        company_tier, _ = classify_company_tier(comp_name)
        if sla_hours is None:
            routing_cfg = load_app_config().routing
            resolved_sla = float(
                routing_cfg.fortress_sla_hours if is_fortress_or_t0 else routing_cfg.referral_sla_hours
            )
        else:
            resolved_sla = float(sla_hours)

        is_dream = bool(
            job_payload.get("is_dream_org") or details.get("is_dream_org") or fortress_info["is_fortress_org"]
        )
        url = extract_job_url(job_payload).lower()
        source = str(job_payload.get("source") or details.get("source") or "").lower()
        is_workday = "workday" in url or "myworkdayjobs" in url or source == "workday"
        age_hours = cls.compute_job_age_hours(job_payload)

        def _attach_fortress(res: dict[str, Any]) -> dict[str, Any]:
            if fortress_info["is_fortress_org"]:
                res["priority_boost"] = int(res.get("priority_boost") or 0) + int(
                    fortress_info["fortress_priority_boost"]
                )
            res["is_fortress_org"] = fortress_info["is_fortress_org"]
            res["fortress_rank"] = fortress_info["fortress_rank"]
            res["fy_unlock_wave"] = fortress_info["fy_unlock_wave"]
            res["fortress_badge"] = fortress_info["fortress_badge"]
            res["is_high_roi_referral"] = is_high_roi
            res["high_roi_label"] = high_roi_label
            res["company_tier"] = company_tier
            return res

        # Freshness priority boost
        if age_hours is not None and age_hours <= 3.0:
            freshness_badge = "🔥 SNIPER (<3h old)"
            priority_boost = 25
        elif age_hours is not None and age_hours <= 24.0:
            freshness_badge = "⚡ EARLY (<24h old)"
            priority_boost = 15
        elif age_hours is not None and age_hours > 72.0:
            freshness_badge = "🕒 STALE (>72h old)"
            priority_boost = -15
        else:
            freshness_badge = "📅 STANDARD"
            priority_boost = 0

        # Early-Applicant (<25 applicants) & Re-Opened (<24h) Priority Boosts
        app_metrics = job_payload.get("applicant_metrics") or details.get("applicant_metrics") or {}
        if isinstance(app_metrics, dict) and app_metrics.get("is_early_applicant"):
            priority_boost += int(app_metrics.get("priority_boost") or 25)
            if freshness_badge != "🔥 SNIPER (<3h old)":
                freshness_badge = str(app_metrics.get("competition_badge") or "🎯 FIRST 25 APPLICANTS")

        if job_payload.get("reopened_fresh") or details.get("reopened_fresh"):
            priority_boost += 20
            freshness_badge = "🔄 REOPENED (<24h)"

        # Tier 0B: Reposted Role Where Candidate Already Applied (<30d ago) -> Recruiter / HM Follow-Up + Direct ATS Bypass
        if job_payload.get("repost_of_applied") or details.get("repost_of_applied"):
            comp_name = extract_company_name(job_payload)
            days_ago = float(job_payload.get("days_since_applied") or details.get("days_since_applied") or 7.0)
            direct_portal = resolve_direct_ats_portal_url(comp_name)
            followup_note = ReferralNoteGenerator.generate_repost_followup_note(
                job_payload, days_since_applied=days_ago
            )
            return _attach_fortress(
                {
                    "routing_tier": "TIER_0_REPOST_FOLLOWUP",
                    "allow_immediate_apply": bool(direct_portal),
                    "referral_sla_hours": 0.0,
                    "age_hours": age_hours,
                    "freshness_badge": "🔄 REPOSTED — FOLLOW UP",
                    "priority_boost": priority_boost + 25,
                    "associated_post_url": "",
                    "post_author_name": "",
                    "post_author_url": "",
                    "direct_ats_portal_url": direct_portal or "",
                    "repost_followup_note": followup_note,
                    "rationale": (
                        f"Role reposted {round(days_ago)}d after initial application -> "
                        "Send <300-char Recruiter/HM follow-up note to surface existing application"
                        + (f" or apply directly via {direct_portal}." if direct_portal else ".")
                    ),
                }
            )

        # Tier 0: Direct Hiring Post Match exists!
        if matched_posts:
            best_post = matched_posts[0]
            return _attach_fortress(
                {
                    "routing_tier": "TIER_0_POST_AUTHOR",
                    "allow_immediate_apply": not (is_dream and is_workday),
                    "referral_sla_hours": resolved_sla if (is_dream and is_workday) else 0.0,
                    "age_hours": age_hours,
                    "freshness_badge": freshness_badge,
                    "priority_boost": priority_boost + 30,
                    "associated_post_url": best_post.get("post_url", ""),
                    "post_author_name": best_post.get("author_name", ""),
                    "post_author_url": best_post.get("author_profile_url", ""),
                    "rationale": "Direct hiring/referral post found -> message post author immediately.",
                }
            )

        # Fast-moving AI Evaluation or USD/EOR remote roles on non-Workday boards (<24h old) -> Fast-Snipe Immediately
        role_title = str(job_payload.get("title") or details.get("title") or "").lower()
        is_usd_remote = bool(
            job_payload.get("is_usd_eor_remote")
            or details.get("is_usd_eor_remote")
            or job_payload.get("discovery_track") == "TRACK_4_GLOBAL_REMOTE"
        )
        is_ai_eval_role = bool(
            re.search(
                r"\b(ai\s*qa|ai\s*test|llm\s*evaluation|code\s*evaluation|ai\s*evaluation|swe-bench|genai\s*qa|ai\s*quality|ml\s*quality|agentic\s*qa|ai\s*red\s*team|browser\s*automation)\b",
                role_title,
            )
        )
        if not is_workday and (is_usd_remote or is_ai_eval_role) and (age_hours is None or age_hours <= 24.0):
            reason_tag = "USD/GBP/EUR EOR global remote" if is_usd_remote else "High-priority AI Evaluation / QA"
            remote_badge = "🌍 USD/GBP/EUR REMOTE" if is_usd_remote else ""
            eff_badge = (
                remote_badge
                if (is_usd_remote and freshness_badge not in ("🔥 SNIPER (<3h old)", "🔄 REOPENED (<24h)"))
                else freshness_badge
            )
            return _attach_fortress(
                {
                    "routing_tier": "TIER_1_SNIPER_APPLY",
                    "allow_immediate_apply": True,
                    "referral_sla_hours": 0.0,
                    "age_hours": age_hours,
                    "freshness_badge": eff_badge,
                    "global_remote_badge": remote_badge,
                    "priority_boost": priority_boost + (25 if is_usd_remote else 20),
                    "associated_post_url": "",
                    "post_author_name": "",
                    "post_author_url": "",
                    "rationale": f"Fast-moving {reason_tag} role (<24h old) -> Fast-snipe immediately to prevent requisition closure.",
                }
            )

        # Tier 2: Dream Enterprise or Workday ATS -> Hold for configured Referral SLA (48h Elite / 72h Fortress)
        if is_dream or is_workday:
            return _attach_fortress(
                {
                    "routing_tier": "TIER_2_REFERRAL_SLA",
                    "allow_immediate_apply": False,
                    "referral_sla_hours": resolved_sla,
                    "age_hours": age_hours,
                    "freshness_badge": freshness_badge,
                    "priority_boost": priority_boost + 10,
                    "associated_post_url": "",
                    "post_author_name": "",
                    "post_author_url": "",
                    "rationale": f"Dream Org / Workday source ownership rule -> Scout 3 low-key referrers first; auto-unlock direct apply after {int(resolved_sla)}h SLA.",
                }
            )

        # Tier 1: Growth Startup / Scaleup (<24h old) -> Fast-Snipe Immediately
        if age_hours is None or age_hours <= 24.0:
            return _attach_fortress(
                {
                    "routing_tier": "TIER_1_SNIPER_APPLY",
                    "allow_immediate_apply": True,
                    "referral_sla_hours": 0.0,
                    "age_hours": age_hours,
                    "freshness_badge": freshness_badge,
                    "priority_boost": priority_boost,
                    "associated_post_url": "",
                    "post_author_name": "",
                    "post_author_url": "",
                    "rationale": "Fresh growth/scaleup drop -> Fast-snipe immediately (<3 min) for first-applicant 4x callback multiplier.",
                }
            )

        # Tier 1B: Older Non-Dream role -> Batch apply + ping 2 peers
        return _attach_fortress(
            {
                "routing_tier": "TIER_1B_APPLY_AND_PEER_PING",
                "allow_immediate_apply": True,
                "referral_sla_hours": 0.0,
                "age_hours": age_hours,
                "freshness_badge": freshness_badge,
                "priority_boost": priority_boost,
                "associated_post_url": "",
                "post_author_name": "",
                "post_author_url": "",
                "rationale": "Standard growth/scaleup role -> Batch apply immediately + ping 2 low-key team peers.",
            }
        )


def extract_company_name(job_payload: dict[str, Any]) -> str:
    """Extracts company name from payload across all schema variations."""
    details = job_payload.get("job_details") or {}
    company = (
        job_payload.get("company_name")
        or job_payload.get("company")
        or details.get("company")
        or details.get("company_name")
        or ""
    )
    return str(company).strip()


def extract_job_title(job_payload: dict[str, Any]) -> str:
    """Extracts job title from payload across all schema variations."""
    details = job_payload.get("job_details") or {}
    title = (
        job_payload.get("job_title")
        or job_payload.get("title")
        or details.get("title")
        or details.get("job_title")
        or "Senior SDET"
    )
    return str(title).strip()


def extract_location(job_payload: dict[str, Any]) -> str:
    """Extracts job location from payload across all schema variations."""
    details = job_payload.get("job_details") or {}
    location = job_payload.get("location") or details.get("location") or ""
    return str(location).strip()


def extract_job_url(job_payload: dict[str, Any]) -> str:
    """Extracts job posting URL from payload across all schema variations."""
    details = job_payload.get("job_details") or {}
    url = (
        job_payload.get("job_url")
        or job_payload.get("url")
        or details.get("job_url")
        or details.get("url")
        or details.get("external_url")
        or ""
    )
    return str(url).strip()


def clean_job_url(raw_url: str) -> str:
    """Cleans tracking query parameters from job URLs while preserving essential routing."""
    if not raw_url:
        return ""
    # Standardize clean LinkedIn job view link: https://www.linkedin.com/jobs/view/<id>/
    m = re.match(r"(https?://(?:www\.)?linkedin\.com/jobs/view/\d+/?)", raw_url)
    if m:
        return m.group(1).rstrip("/") + "/"

    # For standard web URLs, strip marketing & tracking query parameters
    try:
        parsed = urllib.parse.urlparse(raw_url)
        if parsed.query:
            query_params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            tracking_keys = {
                "utm_source",
                "utm_medium",
                "utm_campaign",
                "utm_term",
                "utm_content",
                "ref",
                "source",
                "gh_src",
                "trackingId",
                "refId",
                "alternateChannel",
            }
            # For career portals where job ID is already in the path (e.g. /opportunity/8236753), gh_jid is redundant
            if any(token in parsed.path for token in ["/opportunity/", "/jobs/", "/job/"]):
                tracking_keys.add("gh_jid")
            filtered_query = {k: v for k, v in query_params.items() if k not in tracking_keys}
            if not filtered_query:
                return urllib.parse.urlunparse(parsed._replace(query=""))
            return urllib.parse.urlunparse(parsed._replace(query=urllib.parse.urlencode(filtered_query, doseq=True)))
    except Exception:
        pass
    return raw_url


def extract_requisition_id(job_payload: dict[str, Any]) -> str:
    """
    Deterministically resolves external requisition ID from payload metadata,
    bullet fields, or job URLs.
    """
    # 1. Direct explicit requisition ID
    if job_payload.get("requisition_id"):
        return str(job_payload["requisition_id"]).strip()

    job_details = job_payload.get("job_details", {})
    bullet_fields = job_details.get("bullet_fields") or []
    if bullet_fields and isinstance(bullet_fields, list) and bullet_fields[0]:
        return str(bullet_fields[0]).strip()

    # 2. Check URL or job_id for common Workday/Greenhouse req patterns (e.g. R170647, 8045905, 26WD100857, R28268)
    url = extract_job_url(job_payload)
    job_id = job_payload.get("job_id") or job_payload.get("id") or ""
    combined_str = f"{job_id} {url}"

    # Pattern: R12345, 26WD123456, or 10081744-WD (handling preceding underscore, slash, hyphen, or boundary)
    m = re.search(
        r"(?:^|[^a-zA-Z0-9])(R\d{4,}|[0-9]{2}WD[0-9]{4,}|\d{5,}-WD)(?:[^a-zA-Z0-9]|$)",
        combined_str,
        re.IGNORECASE,
    )
    if m:
        return m.group(1).upper()

    # Pattern: Greenhouse/Lever numeric ID
    m = re.search(r"gh_jid=(\d{6,})", combined_str)
    if m:
        return m.group(1)

    m = re.search(r"/jobs/(\d{6,})", combined_str)
    if m:
        return m.group(1)

    # Fallback to sanitized suffix of job_id if alphanumeric
    clean_id = re.sub(
        r"^(workday|greenhouse|lever|ashby|linkedin|mercor|alignerr|jobicy|arbeitnow|remoteok|himalayas|wwr|workingnomads|remotive)_",
        "",
        job_id,
    )
    tokens = [t for t in re.split(r"[_-]", clean_id) if t]
    if tokens and len(tokens[-1]) >= 4 and tokens[-1].isalnum():
        return tokens[-1].upper()

    return "open req"


def resolve_direct_ats_portal_url(company_name: str) -> str | None:
    """
    Resolves the direct ATS career board URL (Greenhouse, Lever, Ashby, SmartRecruiters, Workday, etc.)
    for `company_name` from `data/config/target_companies.json`.
    Used to bypass locked LinkedIn 'Applied' buttons when a role is reposted on LinkedIn.
    """
    target = (company_name or "").strip().lower()
    if not target or not os.path.exists(TARGET_COMPANIES_CONFIG):
        return None
    try:
        with open(TARGET_COMPANIES_CONFIG, "r", encoding="utf-8") as f:
            companies = json.load(f)
        for c in companies:
            c_name = str(c.get("name") or "").strip().lower()
            c_slug = str(c.get("slug") or "").strip().lower()
            if target == c_name or target == c_slug or (len(target) >= 4 and (target in c_name or c_name in target)):
                if c.get("career_url"):
                    return str(c["career_url"]).strip()
                prov = str(c.get("ats_provider") or "").strip().lower()
                slug = str(c.get("slug") or "").strip()
                if prov == "greenhouse" and slug:
                    return f"https://boards.greenhouse.io/{slug}"
                if prov == "lever" and slug:
                    return f"https://jobs.lever.co/{slug}"
                if prov == "ashby" and slug:
                    return f"https://jobs.ashbyhq.com/{slug}"
                if prov == "smartrecruiters" and slug:
                    return f"https://careers.smartrecruiters.com/{slug}"
                if prov == "rippling" and slug:
                    return f"https://ats.rippling.com/{slug}/jobs"
                if prov == "workday" and slug:
                    dc = str(c.get("datacenter") or "wd3").strip()
                    site = str(c.get("site") or slug).strip()
                    return f"https://{slug}.{dc}.myworkdayjobs.com/{site}"
    except Exception:
        return None
    return None


def format_availability_outreach_hook(avail: Any | None = None, compact: bool = False) -> str:
    """
    Returns a concise, grounded availability hook when the candidate is serving notice or immediate,
    or empty string in default ``employed_not_serving`` mode (preserving backward compatibility).
    """
    if avail is None:
        from src.config import get_effective_availability

        avail = get_effective_availability()

    if not getattr(avail, "is_serving_notice", False) and not getattr(avail, "is_immediate", False):
        return ""

    offer_tag = " · holding offer" if getattr(avail, "holding_offer", False) else ""
    if getattr(avail, "is_immediate", False) or int(getattr(avail, "remaining_days", 60)) == 0:
        return f"Immediate joiner{offer_tag}"

    lwd_short = ""
    lwd_iso = getattr(avail, "last_working_day_iso", None)
    if lwd_iso:
        try:
            from datetime import date

            lwd_short = date.fromisoformat(str(lwd_iso)[:10]).strftime("%d %b")
        except ValueError:
            lwd_short = ""

    rem = int(getattr(avail, "remaining_days", 30))
    if compact:
        return f"Serving notice ({rem}d left{', holding offer' if getattr(avail, 'holding_offer', False) else ''})"
    if lwd_short:
        return f"Serving notice (LWD: {lwd_short}, {rem}d left){offer_tag}"
    return f"Serving notice ({rem}d left){offer_tag}"


class ReferralNoteGenerator:
    """Generates tailored LinkedIn Connection Notes and InMail pitches for Dream Org referrals."""

    @staticmethod
    def generate_repost_followup_note(
        job_payload: dict[str, Any],
        days_since_applied: float = 7.0,
        recipient_name: str = "there",
        max_chars: int = 300,
    ) -> str:
        """
        Generates a <300-character Recruiter / Hiring Manager follow-up note when a role
        the candidate already applied to (<30 days ago) is freshly reposted on LinkedIn.
        """
        company = extract_company_name(job_payload) or "your team"
        raw_title = extract_job_title(job_payload) or "Senior SDET"
        req_id = extract_requisition_id(job_payload)
        name = recipient_name.strip() if recipient_name and recipient_name.lower() != "there" else "there"
        portfolio = CANDIDATE_PORTFOLIO.replace("https://", "").rstrip("/")
        days_int = max(1, round(days_since_applied))
        title = raw_title if len(raw_title) <= 26 else raw_title[:23] + "..."

        note = (
            f"Hi {name}, noticed the {title} role (Req: {req_id}) at {company} was just reposted! "
            f"I applied {days_int}d ago & remain very keen ({CANDIDATE_EXPERIENCE} SDET, Java/Python/Playwright). "
            f"Portfolio: {portfolio} — would love to be considered!"
        )
        if len(note) > max_chars:
            note = (
                f"Hi {name}, saw the {title} role at {company} was just reposted! "
                f"I applied {days_int}d ago & remain very keen ({CANDIDATE_EXPERIENCE} SDET). "
                f"Portfolio: {portfolio} — would love to connect!"
            )
        return note[:max_chars].strip()

    @staticmethod
    def generate_connection_note(
        job_payload: dict[str, Any],
        recipient_name: str = "there",
        max_chars: int = 300,
        avail: Any | None = None,
    ) -> str:
        """
        Generates a concise LinkedIn connection request note citing the exact Req ID,
        clean job posting URL, and proof of work, strictly capped at 300 characters.
        When serving notice / immediate, automatically weaves in the availability hook if budget allows.
        """
        company = extract_company_name(job_payload) or "your team"
        raw_title = extract_job_title(job_payload) or "SDET"
        req_id = extract_requisition_id(job_payload)
        job_url = clean_job_url(extract_job_url(job_payload))
        name = recipient_name.strip() if recipient_name and recipient_name.lower() != "there" else "there"
        portfolio = CANDIDATE_PORTFOLIO.replace("https://", "").rstrip("/")
        avail_hook = format_availability_outreach_hook(avail=avail, compact=True)
        avail_clause = f" ({avail_hook})" if avail_hook else ""

        # Normalize title for concise rendering
        title = raw_title if len(raw_title) <= 28 else raw_title[:25] + "..."

        if job_url:
            # Format A0: Include availability hook + job link + portfolio when serving notice fits cleanly
            if avail_clause:
                cand_a0 = (
                    f"Hi {name}, SDET ({CANDIDATE_EXPERIENCE}){avail_clause} in Playwright & API testing. "
                    f"Saw {title} (Req: {req_id}) at {company}: {job_url} - "
                    f"open to referring? Portfolio: {portfolio}"
                )
                if len(cand_a0) <= max_chars:
                    final_note = cand_a0.strip()
                    ok, violations = validate_referral_outreach_text(final_note)
                    if not ok:
                        raise ValueError(f"Generated connection note failed grounding guardrail: {violations}")
                    return final_note
            # Format A: Include both job link and portfolio if within character limit
            note = (
                f"Hi {name}, I'm an SDET ({CANDIDATE_EXPERIENCE}) specializing in Playwright & API testing. "
                f"Saw the {title} role (Req: {req_id}) at {company}: {job_url} - "
                f"would love to connect and share my portfolio ({portfolio}) if open to referring!"
            )
            # Format B: Streamline call-to-action to keep portfolio + job URL within 300 chars
            if len(note) > max_chars:
                note = (
                    f"Hi {name}, I'm an SDET ({CANDIDATE_EXPERIENCE}) specializing in Playwright & API testing. "
                    f"Saw the {title} role (Req: {req_id}) at {company}: {job_url} - "
                    f"open to referring? Portfolio: {portfolio}"
                )
            # Format C: For long URLs (e.g. Workday >100 chars), prioritize the direct job link
            if len(note) > max_chars:
                note = (
                    f"Hi {name}, I'm an SDET ({CANDIDATE_EXPERIENCE}) specializing in Playwright & API testing. "
                    f"Saw the {title} opening (Req: {req_id}) at {company}: {job_url} - "
                    f"would love to connect if open to referring!"
                )
            # Format D: Shorten phrasing if still exceeding
            if len(note) > max_chars:
                diff = len(note) - max_chars + 3
                short_title = title[:-diff] + "..." if len(title) > diff + 4 else "SDET"
                note = (
                    f"Hi {name}, I'm an SDET ({CANDIDATE_EXPERIENCE}) in Playwright & API testing. "
                    f"Saw the {short_title} opening at {company}: {job_url} - "
                    f"would love to connect if open to referring!"
                )
            # Format E: Ultra-long Workday URLs (>180 chars) — preserve intact job URL inside 300-char limit
            if len(note) > max_chars:
                note = f"Hi {name}, SDET ({CANDIDATE_EXPERIENCE}) keen on {company}: {job_url} - open to referring?"
            if len(note) > max_chars:
                note = f"Hi {name}, SDET keen on {job_url} - open to referring?"
        else:
            # Fallback if no job URL available (100% grounded — zero roadmap tools)
            note = (
                f"Hi {name}, I'm an SDET ({CANDIDATE_EXPERIENCE}){avail_clause} specializing in Java, Python, "
                f"Playwright & API automation. Saw the open {title} role (Req: {req_id}) at {company} and would "
                f"love to connect and share my portfolio ({portfolio}) if you're open to referring!"
            )
            if len(note) > max_chars:
                diff = len(note) - max_chars + 3
                truncated_title = title[:-diff] + "..." if len(title) > diff + 4 else "SDET"
                note = (
                    f"Hi {name}, I'm an SDET ({CANDIDATE_EXPERIENCE}){avail_clause} in Playwright & API testing. "
                    f"Saw {truncated_title} (Req: {req_id}) at {company} & would love to connect if open to referring!"
                )

        final_note = note[:max_chars].strip()
        ok, violations = validate_referral_outreach_text(final_note)
        if not ok:
            raise ValueError(f"Generated connection note failed grounding guardrail: {violations}")
        return final_note

    @staticmethod
    def generate_inmail_pitch(
        job_payload: dict[str, Any],
        recipient_name: str = "there",
        max_chars: int = 1000,
        avail: Any | None = None,
    ) -> str:
        """
        Generates a comprehensive InMail or direct message pitch detailing strictly grounded,
        employer-boundary-isolated candidate architecture highlights, direct job posting link,
        portfolio link, and referral ask, strictly capped at 1,000 characters.
        """
        company = extract_company_name(job_payload) or "your team"
        title = extract_job_title(job_payload) or "Senior SDET"
        req_id = extract_requisition_id(job_payload)
        job_url = clean_job_url(extract_job_url(job_payload))
        name = recipient_name.strip() if recipient_name and recipient_name.lower() != "there" else "there"

        job_url_line = f"Job Posting: {job_url}\n" if job_url else ""
        avail_hook = format_availability_outreach_hook(avail=avail, compact=False)
        avail_line = f"Availability: {avail_hook}\n" if avail_hook else ""

        pitch = (
            f"Hi {name},\n\n"
            f"I hope you're having a great week.\n\n"
            f"I saw the {title} opening (Req #{req_id}) at {company} and wanted to reach out. "
            f"As a Senior SDET ({CANDIDATE_EXPERIENCE}) in API, UI, and AI-driven quality platforms, "
            f"my work aligns closely with your team:\n\n"
            f"• ValueLabs: Java/Python/REST Assured/Selenium/Playwright & Harness CI (1,500+ tests, 90% regression cut); BugBot v2 (Python/K8s/Argo/Claude, 472 pytest tests) & STLC v2.0.\n"
            f"• ValueLabs: Daily observability across 30+ microservices (Kibana, Dynatrace, Kafka event logs), catching 2–4 pre-release defects.\n"
            f"• Dunzo: Microservice API & PostgreSQL automation (Ekam Java), Docker/Jenkins CI, and Kubernetes (kubectl).\n\n"
            f"{avail_line}"
            f"{job_url_line}"
            f"Portfolio: {CANDIDATE_PORTFOLIO}\n"
            f"LinkedIn: {CANDIDATE_LINKEDIN}\n\n"
            f"Would you be open to reviewing my profile or referring me internally? Happy to share my resume PDF.\n\n"
            f"Best regards,\n"
            f"{CANDIDATE_NAME}"
        )
        if len(pitch) > max_chars:
            pitch = pitch.replace("I hope you're having a great week.\n\n", "")
        if len(pitch) > max_chars:
            pitch = pitch.replace("Happy to share my resume PDF.", "Happy to share my CV.")
        if len(pitch) > max_chars:
            pitch = pitch.replace(
                "• Dunzo: Microservice API & PostgreSQL automation (Ekam Java), Docker/Jenkins CI, and Kubernetes (kubectl).\n\n",
                "• Dunzo: Ekam Java API, PostgreSQL, Docker/Jenkins CI & kubectl.\n\n",
            )
        if len(pitch) > max_chars:
            pitch = pitch.replace(
                "• ValueLabs: Daily observability across 30+ microservices (Kibana, Dynatrace, Kafka event logs), catching 2–4 pre-release defects.\n",
                "• ValueLabs: Observability across 30+ microservices (Kibana, Dynatrace, Kafka), catching 2–4 pre-release bugs.\n",
            )
        if len(pitch) > max_chars and job_url_line:
            # Drop ultra-long Workday URL only after bullet condensation if still over cap
            pitch = pitch.replace(job_url_line, "")

        final_pitch = pitch[:max_chars].strip()
        ok, violations = validate_referral_outreach_text(final_pitch)
        if not ok:
            raise ValueError(f"Generated InMail pitch failed grounding guardrail: {violations}")
        return final_pitch

    @staticmethod
    def build_linkedin_search_urls(company_name: str, location: str = "", req_id: str = "") -> dict[str, str]:
        """
        Builds pre-scoped LinkedIn People & Content search URLs to identify:
        1. Hiring Posts / Active Referrers for the company (Content Search)
        2. Shared Past-Company & College Alumni (Dunzo, Value Labs, SJCE)
        3. Low-Key Peer SDETs & QA Leads at the target company.
        """
        clean_company = company_name.strip()
        quoted_company = urllib.parse.quote(f'"{clean_company}"') if clean_company else ""

        # Clean location to extract city or country if available
        loc_token = ""
        indian_hubs = [
            "bengaluru",
            "bangalore",
            "pune",
            "hyderabad",
            "india",
            "delhi",
            "noida",
            "gurgaon",
            "gurugram",
            "chennai",
            "mumbai",
        ]
        if location and any(k in location.lower() for k in indian_hubs):
            loc_token = "%20India"

        comp_token = f"%20{quoted_company}" if quoted_company else ""
        post_kw = urllib.parse.quote(
            f'"{clean_company}" ("hiring" OR "referral" OR "openings") ("SDET" OR "QA" OR "Automation")'
        )
        company_slug = re.sub(r"[^a-z0-9\-]+", "-", clean_company.lower()).strip("-")
        if clean_company.lower() == "swiggy":
            company_slug = "swiggy-in"

        return {
            "company_people_sdet": f"https://www.linkedin.com/company/{company_slug}/people/?keywords=SDET",
            "hiring_posts_content": f"https://www.linkedin.com/search/results/content/?datePosted=%22past-week%22&keywords={post_kw}&sortBy=%22date_posted%22",
            "peer_sdet_ics": f"https://www.linkedin.com/search/results/people/?keywords=Senior%20SDET{comp_token}{loc_token}&origin=GLOBAL_SEARCH_HEADER",
            "ex_dunzo_alumni": f"https://www.linkedin.com/search/results/people/?keywords=%22Dunzo%22{comp_token}{loc_token}&origin=GLOBAL_SEARCH_HEADER",
            "alumni": f"https://www.linkedin.com/search/results/people/?keywords=%22Value%20Labs%22{comp_token}{loc_token}&origin=GLOBAL_SEARCH_HEADER",
            "sjce_alumni": f"https://www.linkedin.com/search/results/people/?keywords=%22SJCE%22{comp_token}{loc_token}&origin=GLOBAL_SEARCH_HEADER",
            "engineering_managers": f"https://www.linkedin.com/search/results/people/?keywords=Engineering%20Manager{comp_token}{loc_token}&origin=GLOBAL_SEARCH_HEADER",
            "qa_leads": f"https://www.linkedin.com/search/results/people/?keywords=Quality%20Engineering%20Manager{comp_token}{loc_token}&origin=GLOBAL_SEARCH_HEADER",
            "tech_leads": f"https://www.linkedin.com/search/results/people/?keywords=Staff%20SDET{comp_token}{loc_token}&origin=GLOBAL_SEARCH_HEADER",
        }

    @staticmethod
    def generate_post_acceptance_dm(
        job_payload: dict[str, Any],
        recipient_name: str = "there",
        associated_post_url: str = "",
        avail: Any | None = None,
    ) -> str:
        """Generates a concise post-acceptance DM (used after a blank connection invite is accepted, bypassing the 5-note/month free cap)."""
        company = extract_company_name(job_payload) or "your company"
        title = extract_job_title(job_payload) or "Senior SDET"
        req_id = extract_requisition_id(job_payload)
        job_url = clean_job_url(extract_job_url(job_payload))
        name = recipient_name.strip() if recipient_name and recipient_name.lower() != "there" else "there"

        post_ref = (
            f"I saw your recent post ({associated_post_url}) and wanted to reach out! " if associated_post_url else ""
        )
        avail_hook = format_availability_outreach_hook(avail=avail, compact=False)
        avail_line = f"Availability: {avail_hook}.\n" if avail_hook else ""
        dm = (
            f"Hi {name}, thanks for connecting! {post_ref}"
            f"I'm a Senior SDET ({CANDIDATE_EXPERIENCE}, currently at Value Labs, previously Dunzo & Tata Elxsi) "
            f"specializing in Java/Python, REST Assured, Selenium & Playwright automation.\n\n"
            f"I'm very interested in the {title} role (Req: {req_id}) at {company}"
            f"{f' ({job_url})' if job_url else ''} and have held off on applying directly so an internal referral can be logged cleanly.\n\n"
            f"{avail_line}"
            f"Portfolio: {CANDIDATE_PORTFOLIO}\n"
            f"If you're open to referring me, I'd be grateful to share my resume PDF and details!"
        )
        ok, violations = validate_referral_outreach_text(dm)
        if not ok:
            raise ValueError(f"Generated post-acceptance DM failed grounding guardrail: {violations}")
        return dm

    @classmethod
    def generate_referral_pack(
        cls,
        job_payload: dict[str, Any],
        recipient_name: str = "there",
    ) -> dict[str, Any]:
        """
        Generates full referral reconnaissance pack including connection note,
        InMail pitch, requisition ID, and targeted search URLs.
        """
        req_id = extract_requisition_id(job_payload)
        company = extract_company_name(job_payload)
        title = extract_job_title(job_payload)
        location = extract_location(job_payload)
        job_url = clean_job_url(extract_job_url(job_payload))

        conn_note = cls.generate_connection_note(job_payload, recipient_name=recipient_name)
        inmail = cls.generate_inmail_pitch(job_payload, recipient_name=recipient_name)
        post_accept_dm = cls.generate_post_acceptance_dm(job_payload, recipient_name=recipient_name)
        search_urls = cls.build_linkedin_search_urls(company, location=location, req_id=req_id)
        routing = InterviewRouter.classify_job_strategy(job_payload)

        return {
            "requisition_id": req_id,
            "company_name": company,
            "job_title": title,
            "job_url": job_url,
            "location": location,
            "connection_note": conn_note,
            "connection_note_chars": len(conn_note),
            "inmail_pitch": inmail,
            "inmail_pitch_chars": len(inmail),
            "post_acceptance_dm": post_accept_dm,
            "routing_strategy": routing,
            "search_urls": search_urls,
        }
