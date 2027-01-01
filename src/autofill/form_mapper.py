"""
Form field mapping heuristics and candidate response resolver.
Parses field labels, attributes, and screening questions to resolve grounded candidate data.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROFILE_PATH = os.path.join(PROJECT_ROOT, "data", "resume_profile.json")
MASTER_DATA_PATH = os.path.join(PROJECT_ROOT, "data", "profile", "candidate_master_data.json")


class FormFieldMapper:
    """
    Resolves standard application inputs and screening questions using authentic candidate profile facts.
    """

    def __init__(self, profile_path: str = PROFILE_PATH, master_path: str = MASTER_DATA_PATH):
        self.profile_path = profile_path
        self.master_path = master_path
        self.master_data: dict[str, Any] = self._load_master_data()
        self.profile: dict[str, Any] = self._load_profile()

    def _load_master_data(self) -> dict[str, Any]:
        if os.path.exists(self.master_path):
            with open(self.master_path, "r", encoding="utf-8") as f:
                return json.load(f)
        return {}

    def _load_profile(self) -> dict[str, Any]:
        if not os.path.exists(self.profile_path):
            return {}
        with open(self.profile_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def get_contact_info(self) -> dict[str, str]:
        """Returns standard personal details."""
        if self.master_data:
            personal = self.master_data.get("personal", {})
            profiles = self.master_data.get("profiles", {})
            return {
                "full_name": personal.get("full_name", ""),
                "first_name": personal.get("first_name", ""),
                "last_name": personal.get("last_name", ""),
                "email": personal.get("email", ""),
                "phone": personal.get("phone", ""),
                "phone_country_code": personal.get("phone_country_code", "+91"),
                "location": personal.get("location", "Bengaluru, Karnataka, India"),
                "city": personal.get("city", "Bengaluru"),
                "country": personal.get("country", "India"),
                "linkedin": profiles.get("linkedin", ""),
                "github": profiles.get("github", ""),
                "portfolio": profiles.get("portfolio", ""),
            }

        personal = self.profile.get("personal_details", {})
        full_name = personal.get("full_name", "")
        parts = full_name.split()
        first_name = parts[0] if parts else ""
        last_name = " ".join(parts[1:]) if len(parts) > 1 else ""

        links = {p.get("network", "").lower(): p.get("url", "") for p in personal.get("profiles", [])}

        return {
            "full_name": full_name,
            "first_name": first_name,
            "last_name": last_name,
            "email": personal.get("email", ""),
            "phone": personal.get("phone", ""),
            "phone_country_code": "+91",
            "location": personal.get("location", "Bengaluru, Karnataka, India"),
            "city": personal.get("city", "Bengaluru"),
            "country": personal.get("country", "India"),
            "linkedin": links.get("linkedin", ""),
            "github": links.get("github", ""),
            "portfolio": links.get("portfolio", ""),
        }

    def resolve_field_value(self, label: str, field_type: str = "text") -> str | None:
        """
        Determines the appropriate pre-fill answer for a form field label.
        """
        contact = self.get_contact_info()
        norm_label = label.lower().strip()

        # 1. Names
        if re.search(r"\b(first\s*name|given\s*name)\b", norm_label):
            return contact["first_name"]
        if re.search(r"\b(last\s*name|family\s*name|surname)\b", norm_label):
            return contact["last_name"]
        if re.search(r"\b(full\s*name|your\s*name|name)\b", norm_label):
            return contact["full_name"]

        # 2. Contact details
        if re.search(r"\b(email|e-mail)\b", norm_label):
            return contact["email"]
        if re.search(r"\b(phone\s*country|country\s*code|dial\s*code)\b", norm_label):
            return contact["phone_country_code"]
        if re.search(r"\b(phone|mobile|cell|contact\s*number)\b", norm_label):
            return contact["phone"]
        if re.search(r"\b(city|current\s*city)\b", norm_label):
            return contact["city"]
        if re.search(r"\b(state|province)\b", norm_label):
            return self.master_data.get("personal", {}).get("state", "Karnataka")
        if re.search(r"\b(postal\s*code|zip\s*code|pincode|pin\s*code)\b", norm_label):
            return self.master_data.get("personal", {}).get("postal_code", "560076")
        if re.search(r"\b(country|country/region)\b", norm_label):
            return contact["country"]
        if re.search(r"\b(location|address)\b", norm_label):
            return contact["location"]
        if re.search(r"\b(date\s*of\s*birth|birth\s*date|dob|birthday)\b", norm_label):
            dob = str(self.master_data.get("personal", {}).get("date_of_birth", "")).strip()
            if dob:
                m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", dob)
                if m:
                    yyyy, mm, dd = m.groups()
                    if "mm/dd/yyyy" in norm_label:
                        return f"{mm}/{dd}/{yyyy}"
                    if "dd/mm/yyyy" in norm_label:
                        return f"{dd}/{mm}/{yyyy}"
                return dob

        # 3. URLs
        if re.search(r"\blinkedin\b", norm_label):
            return contact["linkedin"]
        if re.search(r"\bgithub\b", norm_label):
            return contact["github"]
        if re.search(r"\b(portfolio|website|site|personal\s*url)\b", norm_label):
            return contact["portfolio"]

        # 4. Current Employment & Education
        if re.search(r"\b(current\s*company|current\s*employer|present\s*employer|organization)\b", norm_label):
            return self.master_data.get("current_employment", {}).get("company", "Value Labs")
        if re.search(r"\b(current\s*title|current\s*role|job\s*title|designation)\b", norm_label):
            return self.master_data.get("current_employment", {}).get("title", "Senior Engineer - QE")

        # 5. Standard Experience Questions (specific skills FIRST, then generic total YOE — always clean integer)
        skills_yoe = self.master_data.get("skills_years_of_experience", {})
        if re.search(r"\b(playwright)\b", norm_label) and re.search(r"\b(years|exp)\b", norm_label):
            return str(round(float(skills_yoe.get("playwright", 2))))
        if re.search(r"\b(python)\b", norm_label) and re.search(r"\b(years|exp)\b", norm_label):
            return str(round(float(skills_yoe.get("python", 4))))
        if re.search(r"\b(java|core\s*java)\b", norm_label) and re.search(r"\b(years|exp)\b", norm_label):
            return str(round(float(skills_yoe.get("java", 7))))
        if re.search(r"\b(rest\s*assured|api\s*testing|api\s*automation)\b", norm_label) and re.search(
            r"\b(years|exp)\b", norm_label
        ):
            return str(round(float(skills_yoe.get("api testing", 7))))
        if re.search(r"\b(selenium|ui\s*automation)\b", norm_label) and re.search(r"\b(years|exp)\b", norm_label):
            return str(round(float(skills_yoe.get("selenium", 7))))
        if re.search(r"\b(jenkins|ci/cd|cicd)\b", norm_label) and re.search(r"\b(years|exp)\b", norm_label):
            return str(round(float(skills_yoe.get("ci/cd", 5))))
        if re.search(
            r"\b(years\s*of\s*(relevant\s*|total\s*|overall\s*|work\s*)?experience|total\s*(work\s*)?experience|overall\s*experience|relevant\s*experience)\b",
            norm_label,
        ):
            total_y = skills_yoe.get("total_years", 7)
            return str(round(float(total_y)))

        # 6. Authorization & Sponsorship (India)
        if re.search(r"\b(legally\s*authorized|authorized\s*to\s*work|right\s*to\s*work)\b", norm_label):
            return "Yes"
        if re.search(
            r"\b(require\s*sponsorship|visa\s*sponsorship|sponsorship\s*now\s*or\s*in\s*the\s*future)\b", norm_label
        ):
            return "No"

        # 7. Dynamic Notice Period, LWD, Serving Notice & Offer Status (Sprint A)
        if re.search(
            r"\b(are\s*you\s*currently\s*serving|serving\s*(?:your\s*)?notice|on\s*notice\s*period)\b",
            norm_label,
        ):
            from src.config import get_effective_availability

            return "Yes" if get_effective_availability().is_serving_notice else "No"

        if re.search(
            r"\b(hold(?:ing)?\s*(?:any\s*)?(?:other\s*)?offer|have\s*(?:any\s*)?offer\s*in\s*hand|competing\s*offer)\b",
            norm_label,
        ):
            from src.config import get_effective_availability

            return "Yes" if get_effective_availability().holding_offer else "No"

        if re.search(
            r"\b(last\s*working\s*day|lwd|earliest\s*start\s*date|available\s*start\s*date|date\s*available)\b",
            norm_label,
        ):
            from src.config import get_effective_availability

            avail = get_effective_availability()
            if avail.last_working_day_iso:
                if "dd/mm/yyyy" in norm_label:
                    return avail.format_lwd("DD/MM/YYYY")
                if "mm/dd/yyyy" in norm_label:
                    return avail.format_lwd("MM/DD/YYYY")
                return avail.last_working_day_iso
            return avail.notice_text

        if re.search(r"\b(notice\s*period|how\s*soon|joining\s*time|days\s*to\s*join)\b", norm_label):
            from src.config import get_effective_availability

            avail = get_effective_availability()
            notice_days_int = int(re.sub(r"\D", "", str(avail.notice_days_numeric)) or "60")
            if "week" in norm_label:
                return str(max(1, round(notice_days_int / 7.0)))
            if "month" in norm_label:
                return str(max(1, round(notice_days_int / 30.0)))
            if field_type in ("number", "numeric") or "in days" in norm_label or "number" in norm_label:
                return avail.notice_days_numeric
            return avail.notice_text

        # 8. Compensation / CTC (unit-aware for monthly vs annual fields)
        if re.search(r"\b(current\s*(?:monthly\s*)?(?:ctc|salary|compensation)|present\s*ctc)\b", norm_label):
            legal = self.master_data.get("legal_and_compliance", {})
            cur_annual = int(legal.get("current_ctc_numeric", 1700000))
            if re.search(r"\b(monthly|per\s*month|/month)\b", norm_label):
                return str(round(cur_annual / 12))
            if field_type in ("number", "numeric"):
                return str(cur_annual)
            return str(legal.get("current_ctc", "17,00,000 INR"))
        if re.search(
            r"\b(expected\s*(?:monthly\s*)?(?:ctc|salary|compensation)|desired\s*(?:monthly\s*)?salary)\b", norm_label
        ):
            legal = self.master_data.get("legal_and_compliance", {})
            exp_annual = int(legal.get("expected_ctc_numeric", 2700000))
            if re.search(r"\b(monthly|per\s*month|/month)\b", norm_label):
                return str(round(exp_annual / 12))
            if field_type in ("number", "numeric"):
                return str(exp_annual)
            return str(legal.get("expected_ctc", "27,00,000 INR"))

        return None
