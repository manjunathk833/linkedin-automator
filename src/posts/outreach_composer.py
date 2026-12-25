"""
Dynamic Outreach Message Composer for LinkedIn Hiring Posts.
Generates strictly grounded, employer-boundary-isolated connection request notes (<=300 chars),
InMail pitches (<=1000 chars), and direct email drafts tailored to Engineers, Hiring Managers,
and Recruiters citing their exact post. All outputs pass ``validate_referral_outreach_text()``.
"""

from __future__ import annotations

from typing import Any

from src.tailor.referral_generator import (
    CANDIDATE_EXPERIENCE,
    CANDIDATE_LINKEDIN,
    CANDIDATE_NAME,
    format_availability_outreach_hook,
    validate_referral_outreach_text,
)

PORTFOLIO_URL = "manjunathhk.netlify.app/"


class PostOutreachComposer:
    """
    Crafts customized, strictly grounded outreach communications for discovered LinkedIn hiring posts.
    """

    def generate_connection_note(self, post_data: dict[str, Any], avail: Any | None = None) -> str:
        """
        Generates a personalized connection request note strictly <= 300 characters.
        Adapts dynamically based on whether author is an Engineer, Leader, or Recruiter,
        and weaves in active serving-notice / holding-offer urgency when configured.
        """
        raw_name = post_data.get("author_name", "there").strip()
        first_name = raw_name.split()[0] if raw_name else "there"
        if len(first_name) > 15 or not first_name.isalpha():
            first_name = "there"

        company = post_data.get("company_name", "").strip()
        role_category = post_data.get("author_role_category", "ENGINEER")
        job_codes = post_data.get("extracted_job_codes", [])
        job_code_str = f" (Req: {job_codes[0]})" if job_codes else ""

        if role_category == "ENGINEER":
            if company and company != "Tech Enterprise":
                hook = f"Saw your post on {company} SDET referrals{job_code_str}."
            else:
                hook = f"Saw your post on SDET referrals{job_code_str}."
        elif role_category == "LEADER":
            if company and company != "Tech Enterprise":
                hook = f"Saw you're expanding your SDET team at {company}{job_code_str}."
            else:
                hook = f"Saw you're hiring for your SDET team{job_code_str}."
        elif role_category == "RECRUITER":
            if company and company != "Tech Enterprise":
                hook = f"Saw the {company} SDET role you posted{job_code_str}."
            else:
                hook = f"Saw the open SDET role you posted{job_code_str}."
        else:
            if company and company != "Tech Enterprise":
                hook = f"Saw your post on {company} openings{job_code_str}."
            else:
                hook = f"Saw your post on open team roles{job_code_str}."

        avail_hook = format_availability_outreach_hook(avail=avail, compact=True)
        avail_part = f" {avail_hook}." if avail_hook else ""
        pitch = f"I bring {CANDIDATE_EXPERIENCE} in Java, Python, Playwright & REST Assured API automation.{avail_part}"
        ask = f"Portfolio: {PORTFOLIO_URL} - would love to connect!"

        full_note = f"Hi {first_name}, {hook} {pitch} {ask}".strip()
        if len(full_note) <= 300:
            final_note = full_note
        else:
            condensed = (
                f"Hi {first_name}, {hook} SDET ({CANDIDATE_EXPERIENCE}){f' · {avail_hook}' if avail_hook else ''} "
                f"in Playwright & API automation. Portfolio: {PORTFOLIO_URL} - would love to connect!"
            )
            if len(condensed) <= 300:
                final_note = condensed
            else:
                final_note = (
                    f"Hi {first_name}, saw your SDET hiring post! SDET ({CANDIDATE_EXPERIENCE}) in Playwright & "
                    f"API automation. Portfolio: {PORTFOLIO_URL} - would love to connect!"
                )[:300]

        ok, violations = validate_referral_outreach_text(final_note)
        if not ok:
            raise ValueError(f"Generated post connection note failed grounding guardrail: {violations}")
        return final_note

    def generate_inmail_pitch(self, post_data: dict[str, Any], avail: Any | None = None) -> str:
        """
        Generates a strictly grounded InMail or direct message pitch capped at 1,000 characters.
        """
        raw_name = post_data.get("author_name", "there").strip()
        first_name = raw_name.split()[0] if raw_name else "there"
        company = post_data.get("company_name", "your team")
        job_codes = post_data.get("extracted_job_codes", [])
        job_ref = f" (Ref: {job_codes[0]})" if job_codes else ""
        avail_hook = format_availability_outreach_hook(avail=avail, compact=False)
        avail_line = f"Availability: {avail_hook}\n" if avail_hook else ""

        pitch = (
            f"Hi {first_name},\n\n"
            f"I came across your LinkedIn post regarding the open SDET / QA role at {company}{job_ref} and wanted to reach out directly.\n\n"
            f"I am a Senior SDET ({CANDIDATE_EXPERIENCE}) specializing in resilient, high-speed test architecture:\n"
            f"• UI & API Automation: Java, Python, Playwright, Selenium, REST Assured, and BDD frameworks in CI/CD pipelines.\n"
            f"• Microservice & Observability QA: Event-driven Kafka validation, Kibana/Dynatrace diagnostics, and Docker/Kubernetes.\n"
            f"• AI-Driven Quality Tooling: Automated triage and STLC workflows built in Python.\n\n"
            f"{avail_line}"
            f"Portfolio: https://{PORTFOLIO_URL}\n"
            f"LinkedIn: {CANDIDATE_LINKEDIN}\n\n"
            f"If your team is still reviewing profiles, I'd welcome the opportunity to share my resume and discuss how I can contribute to {company}'s quality goals.\n\n"
            f"Best regards,\n"
            f"{CANDIDATE_NAME}\n"
            f"Senior SDET | Bengaluru / Remote"
        )

        final_pitch = pitch[:1000].strip()
        ok, violations = validate_referral_outreach_text(final_pitch)
        if not ok:
            raise ValueError(f"Generated post InMail pitch failed grounding guardrail: {violations}")
        return final_pitch

    def generate_email_draft(
        self, post_data: dict[str, Any], recipient_email: str, avail: Any | None = None
    ) -> dict[str, str]:
        """
        Generates a strictly grounded direct email subject and body for posts containing contact emails.
        """
        raw_name = post_data.get("author_name", "Hiring Team").strip()
        first_name = raw_name.split()[0] if raw_name else "Hiring Team"
        company = post_data.get("company_name", "your team")
        job_codes = post_data.get("extracted_job_codes", [])
        code_str = f" - Job Code {job_codes[0]}" if job_codes else ""
        avail_hook = format_availability_outreach_hook(avail=avail, compact=False)
        avail_line = f"Availability: {avail_hook}\n" if avail_hook else ""

        subject = f"Application: Senior SDET / QA Automation Lead - {CANDIDATE_NAME}{code_str}"
        body = (
            f"Dear {first_name},\n\n"
            f"I hope this note finds you well.\n\n"
            f"I am writing in response to your recent LinkedIn update regarding the Senior SDET / QA opening at {company}.\n\n"
            f"With {CANDIDATE_EXPERIENCE} in quality engineering, I design scalable UI and API automation frameworks using "
            f"Java, Python, Playwright, Selenium, and REST Assured, alongside Kafka event validation, Docker/Kubernetes CI/CD, "
            f"and AI-assisted defect triage.\n\n"
            f"{avail_line}"
            f"Portfolio: https://{PORTFOLIO_URL}\n"
            f"LinkedIn: {CANDIDATE_LINKEDIN}\n\n"
            f"I have attached my resume for your review and would love to connect for a quick conversation.\n\n"
            f"Thank you for your time and consideration.\n\n"
            f"Sincerely,\n"
            f"{CANDIDATE_NAME}\n"
            f"Bengaluru, India"
        )

        ok, violations = validate_referral_outreach_text(body)
        if not ok:
            raise ValueError(f"Generated post email draft failed grounding guardrail: {violations}")
        return {
            "to": recipient_email,
            "subject": subject,
            "body": body,
        }
