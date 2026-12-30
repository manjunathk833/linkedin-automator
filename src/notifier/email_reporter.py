"""
Zero-Cost Executive Email Reporter.
Dispatches responsive HTML briefing reports via Gmail SMTP SSL (Port 465) using an App Password.
Provides resilient offline/fallback behavior by archiving reports to data/logs/daily_report_YYYY-MM-DD.html.
"""

from __future__ import annotations

import datetime
import os
import re
import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

_ENV_CONCAT_TAIL_RE = re.compile(r"([A-Z][A-Z0-9_]{2,}=.*)$")
_EMAIL_EXTRACT_RE = re.compile(r"([a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z]{2,10})")


def _sanitize_email_address(raw: str | None) -> str | None:
    """
    Extracts a clean RFC 5321 email address from an env var value,
    protecting against missing newlines that concatenate adjacent KEY=VALUE lines
    (e.g. 'user@gmail.comWORKDAY_DEFAULT_PASSWORD=...').
    """
    if not raw:
        return None
    cleaned = str(raw).strip().strip("'").strip('"')
    # Strip any trailing UPPERCASE_KEY=value concatenation first
    cleaned = _ENV_CONCAT_TAIL_RE.sub("", cleaned).strip()
    match = _EMAIL_EXTRACT_RE.search(cleaned)
    if match:
        return match.group(1)
    return cleaned or None


def _sanitize_app_password(raw: str | None) -> str | None:
    """Normalizes a Gmail App Password by stripping quotes and internal whitespace."""
    if not raw:
        return None
    cleaned = str(raw).strip().strip("'").strip('"')
    cleaned = _ENV_CONCAT_TAIL_RE.sub("", cleaned).strip()
    return cleaned or None


class EmailReporter:
    """
    Constructs and dispatches HTML executive briefings for daily job search automation runs.
    """

    def __init__(
        self,
        sender_email: str | None = None,
        app_password: str | None = None,
        recipient_email: str | None = None,
    ):
        raw_sender = (
            sender_email
            if sender_email is not None
            else (os.environ.get("GMAIL_USER") or os.environ.get("GMAIL_SENDER"))
        )
        raw_password = app_password if app_password is not None else os.environ.get("GMAIL_APP_PASSWORD")
        self.sender = _sanitize_email_address(raw_sender)
        self.password = _sanitize_app_password(raw_password)
        raw_recipient = (
            recipient_email if recipient_email is not None else (os.environ.get("REPORT_RECIPIENT") or self.sender)
        )
        self.recipient = _sanitize_email_address(raw_recipient) or self.sender
        self.log_dir = PROJECT_ROOT / "data" / "logs"
        self.log_dir.mkdir(parents=True, exist_ok=True)

    def is_configured(self) -> bool:
        """Returns True if sender and app password credentials are provided."""
        return bool(self.sender and self.password and self.recipient)

    def build_report_html(
        self,
        staged_jobs: list[dict[str, Any]],
        regression_passed: bool = True,
        regression_summary: str = "55/55 Passed (100%)",
        execution_duration_sec: float = 0.0,
        run_date: str | None = None,
        hiring_posts: list[dict[str, Any]] | None = None,
        naukri_status: dict[str, Any] | None = None,
        linkedin_telemetry: dict[str, Any] | None = None,
        run_id: str | None = None,
        stage_summary: list[dict[str, str]] | None = None,
        system_health: dict[str, Any] | None = None,
    ) -> str:
        """Generates modern, responsive Glassmorphic HTML email body."""
        date_str = run_date or datetime.date.today().strftime("%B %d, %Y")
        active_run_id = run_id or f"daily_{datetime.date.today().strftime('%Y%m%d')}"
        total_jobs = len(staged_jobs)
        posts = hiring_posts or []
        dream_jobs = [j for j in staged_jobs if j.get("is_dream_org")]
        ats_jobs = [j for j in staged_jobs if str(j.get("source", "")).lower() != "linkedin"]
        linkedin_jobs = [j for j in staged_jobs if str(j.get("source", "")).lower() == "linkedin"]

        status_badge_color = "#10b981" if regression_passed else "#ef4444"
        status_text = "HEALTHY (100% REGRESSION PASS)" if regression_passed else "REGRESSION FAILURE"

        # LinkedIn Auth & Yield Banner
        lt = linkedin_telemetry or {}
        t2_verdict = lt.get("track2_verdict", "OK")
        t3_verdict = lt.get("track3_verdict", "OK")
        is_auth = lt.get("is_authenticated", True)
        if not is_auth or t2_verdict == "AUTH_FAILED" or t3_verdict == "AUTH_FAILED":
            linkedin_banner = (
                '<div style="background: #fee2e2; border: 1px solid #ef4444; color: #991b1b; padding: 10px 14px; '
                'border-radius: 6px; font-size: 12px; font-weight: 700; margin-bottom: 12px;">'
                "🚨 LinkedIn Session Expired / Logged Out: Track 2 & 3 skipped. "
                "Run `python main.py login` in terminal to re-authenticate.</div>"
            )
        elif t2_verdict == "ZERO_YIELD_SUSPECT" or t3_verdict == "ZERO_YIELD_SUSPECT":
            linkedin_banner = (
                '<div style="background: #fef3c7; border: 1px solid #f59e0b; color: #92400e; padding: 10px 14px; '
                'border-radius: 6px; font-size: 12px; font-weight: 700; margin-bottom: 12px;">'
                "⚠️ LinkedIn Zero-Yield Warning: Auth-only surfaces returned 0 cards. "
                "Investigate rate limits, selector shifts, or re-run `python main.py login`.</div>"
            )
        else:
            linkedin_banner = ""

        # Optional Unified 5-System Health & Autopilot Scorecard
        health_section = ""
        if isinstance(system_health, dict) and system_health.get("subsystems"):
            h_rows = []
            for sub in system_health.get("subsystems", []):
                st = str(sub.get("status") or "HEALTHY").upper()
                dot = "🟢" if st == "HEALTHY" else ("🔴" if st == "ALERT" else "🟠")
                h_rows.append(
                    f"<tr><td style='padding:6px 8px;font-weight:600;color:#0f172a;'>{dot} {sub.get('name', '')}</td>"
                    f"<td style='padding:6px 8px;font-size:12px;color:#475569;'>{sub.get('detail', '')}</td></tr>"
                )
            ap_data = system_health.get("autopilot") or {}
            t_roll = ap_data.get("today") or {}
            y_roll = ap_data.get("yesterday") or {}
            health_section = (
                "<div style='margin:0 0 18px 0;padding:12px 14px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;'>"
                f"<div style='font-size:13px;font-weight:700;color:#0f172a;margin-bottom:8px;'>"
                f"🩺 Unified System Health ({system_health.get('healthy_count', 0)}/{system_health.get('total_subsystems', 5)} Healthy)"
                f" &nbsp;·&nbsp; Yesterday Applied: {y_roll.get('verified_db_applied', y_roll.get('applied', 0))}"
                f" &nbsp;·&nbsp; Today Applied: {t_roll.get('verified_db_applied', t_roll.get('applied', 0))}"
                f" &nbsp;·&nbsp; Parked CAPTCHAs: {t_roll.get('captcha_parked', 0)}</div>"
                "<table style='width:100%;border-collapse:collapse;font-size:12px;'>"
                + "".join(h_rows)
                + "</table></div>"
            )

        # Naukri status badge
        n_st = (naukri_status or {}).get("status", "NOT_CONFIGURED")
        if n_st in ("SUCCESS", "dry_run"):
            naukri_badge = '<span style="background: #10b981; color: #ffffff; padding: 3px 8px; border-radius: 4px; font-size: 11px; font-weight: 700;">Naukri Resdex: Refreshed ✅</span>'
        elif n_st == "AUTH_REQUIRED":
            naukri_badge = '<span style="background: #f59e0b; color: #ffffff; padding: 3px 8px; border-radius: 4px; font-size: 11px; font-weight: 700;">Naukri Resdex: Login Required ⚠️</span>'
        else:
            naukri_badge = f'<span style="background: #64748b; color: #ffffff; padding: 3px 8px; border-radius: 4px; font-size: 11px; font-weight: 700;">Naukri Resdex: {n_st}</span>'

        # Stage-by-Stage Execution Summary table rows
        effective_stages = stage_summary or [
            {
                "stage": "Step 1: Regression Health",
                "status": "PASS" if regression_passed else "FAIL",
                "metrics": regression_summary,
            },
            {
                "stage": "Step 2B: Track 1 Direct ATS",
                "status": "PASS",
                "metrics": f"{len(ats_jobs)} enterprise & direct portal role(s) in queue",
            },
            {
                "stage": "Step 2C: Track 2 LinkedIn Jobs",
                "status": "PASS" if t2_verdict in ("OK", "NOT_RUN") else "WARN",
                "metrics": f"{len(linkedin_jobs)} LinkedIn role(s) in queue (verdict={t2_verdict})",
            },
            {
                "stage": "Step 2D: Track 3 Social Posts",
                "status": "PASS" if t3_verdict in ("OK", "NOT_RUN") else "WARN",
                "metrics": f"{len(posts)} social hiring lead(s) (verdict={t3_verdict})",
            },
            {
                "stage": "Step 3: Filter Engine",
                "status": "PASS",
                "metrics": f"{total_jobs} pending roles ready ({len(dream_jobs)} Dream Orgs)",
            },
            {
                "stage": "Step 4: Naukri Resdex",
                "status": "PASS" if n_st in ("SUCCESS", "dry_run") else ("SKIP" if n_st == "SKIPPED" else "WARN"),
                "metrics": (naukri_status or {}).get("message")
                or (naukri_status or {}).get("error")
                or f"Status: {n_st}",
            },
        ]

        stage_rows_html = []
        for s_item in effective_stages:
            s_name = s_item.get("stage", "Stage")
            s_raw_st = str(s_item.get("status", "PASS")).upper()
            s_metrics = s_item.get("metrics", "")
            if "FAIL" in s_raw_st or "ERR" in s_raw_st:
                st_bg, st_fg, st_label = "#fee2e2", "#b91c1c", "❌ FAIL"
            elif "WARN" in s_raw_st or "AUTH" in s_raw_st:
                st_bg, st_fg, st_label = "#fef3c7", "#b45309", "⚠️ WARN"
            elif "SKIP" in s_raw_st:
                st_bg, st_fg, st_label = "#f1f5f9", "#475569", "⏭️ SKIP"
            else:
                st_bg, st_fg, st_label = "#dcfce7", "#15803d", "✅ PASS"

            stage_rows_html.append(
                f"""
                <tr style="border-bottom: 1px solid #e2e8f0;">
                    <td style="padding: 8px 10px; font-weight: 600; color: #0f172a; white-space: nowrap;">{s_name}</td>
                    <td style="padding: 8px 10px; white-space: nowrap;">
                        <span style="background: {st_bg}; color: {st_fg}; font-size: 10.5px; padding: 2px 7px; border-radius: 4px; font-weight: 700;">{st_label}</span>
                    </td>
                    <td style="padding: 8px 10px; color: #334155; font-size: 11.5px;">{s_metrics}</td>
                </tr>
                """
            )

        stage_summary_section = f"""
        <div style="margin-bottom: 22px;">
            <h3 style="font-size: 14px; margin: 0 0 8px 0; color: #0f172a;">
                🧭 Stage-by-Stage Execution Summary (<code style="font-size: 12px; background: #f1f5f9; padding: 2px 6px; border-radius: 4px;">{active_run_id}</code>)
            </h3>
            <table>
                <thead>
                    <tr>
                        <th>Stage</th>
                        <th>Status</th>
                        <th>Key Metrics &amp; Verification</th>
                    </tr>
                </thead>
                <tbody>
                    {"".join(stage_rows_html)}
                </tbody>
            </table>
        </div>
        """

        # Sort jobs so Top-30 Fortress GCCs & FY-Unlocked roles surface at the top of the Morning Briefing
        from src.tailor.referral_generator import classify_fortress_company

        def _briefing_sort_key(j: dict[str, Any]) -> tuple[int, int, int]:
            comp = j.get("job_details", {}).get("company") or j.get("company", "")
            f_info = classify_fortress_company(comp)
            r_strat = j.get("routing_strategy") or {}
            p_boost = int(r_strat.get("priority_boost") or f_info.get("fortress_priority_boost") or 0)
            return (1 if f_info["is_fortress_org"] else 0, p_boost, 1 if j.get("is_dream_org") else 0)

        sorted_staged_jobs = sorted(staged_jobs, key=_briefing_sort_key, reverse=True)

        # Build job table rows (top 10 jobs)
        rows_html = []
        for job in sorted_staged_jobs[:10]:
            title = job.get("job_details", {}).get("title") or job.get("title", "SDET Role")
            company = job.get("job_details", {}).get("company") or job.get("company", "Tech Company")
            location = job.get("job_details", {}).get("location") or job.get("location", "Bengaluru / Remote")
            raw_source = str(job.get("source", "ATS"))
            source = raw_source.upper()
            src_lower = raw_source.lower()
            if "hirist" in src_lower:
                badge_bg, badge_fg, badge_text = "#fee2e2", "#dc2626", "🔴 Hirist"
            elif "instahyre" in src_lower:
                badge_bg, badge_fg, badge_text = "#e0e7ff", "#4338ca", "🔷 Instahyre"
            elif "linkedin" in src_lower:
                badge_bg, badge_fg, badge_text = "#dbeafe", "#1d4ed8", "LinkedIn"
            else:
                badge_bg, badge_fg, badge_text = "#f1f5f9", "#475569", source

            f_info = classify_fortress_company(company)
            is_dream = job.get("is_dream_org", False) or f_info["is_fortress_org"]
            if f_info["is_fortress_org"]:
                dream_tag = (
                    f'<span style="color:#059669;font-weight:700;"> ⭐ DREAM ORG · {f_info["fortress_badge"]}</span>'
                )
            elif is_dream:
                dream_tag = '<span style="color:#f59e0b;font-weight:700;"> ⭐ DREAM ORG</span>'
            else:
                dream_tag = ""
            job_link = (
                job.get("canonical_url")
                or job.get("apply_url")
                or job.get("job_details", {}).get("job_url", "http://localhost:8000")
            )

            row = f"""
            <tr style="border-bottom: 1px solid #e2e8f0;">
                <td style="padding: 10px 12px; font-weight: 600; color: #0f172a;">
                    {title}{dream_tag}<br>
                    <span style="font-size: 11px; color: #64748b; font-weight: normal;">{location}</span>
                </td>
                <td style="padding: 10px 12px; color: #334155; font-weight: 500;">{company}</td>
                <td style="padding: 10px 12px;">
                    <span style="font-size: 10px; background: {badge_bg}; color: {badge_fg}; padding: 2px 6px; border-radius: 4px; font-weight: 700;">
                        {badge_text}
                    </span>
                </td>
                <td style="padding: 10px 12px; text-align: right;">
                    <a href="{job_link}" style="display: inline-block; font-size: 11px; background: #0f172a; color: #ffffff; padding: 4px 10px; border-radius: 4px; text-decoration: none;">View ↗</a>
                </td>
            </tr>
            """
            rows_html.append(row)

        table_body = (
            "".join(rows_html)
            if rows_html
            else '<tr><td colspan="4" style="padding: 16px; text-align: center; color: #64748b;">No new jobs staged today. Queue is up to date!</td></tr>'
        )

        # Build Social Hiring Posts table rows (top 5 posts)
        posts_rows_html = []
        for p in posts[:5]:
            author = p.get("author_name", "Unknown")
            role_cat = p.get("author_role_category", "PEER")
            company = p.get("company_name", "Enterprise")
            score = p.get("quality_score", 0)
            post_link = p.get("post_url", "http://localhost:8000")
            is_dream_p = p.get("is_dream_org", False)
            dream_tag_p = '<span style="color:#f59e0b;font-weight:700;"> ⭐</span>' if is_dream_p else ""
            emails = p.get("extracted_emails", [])
            email_cta = (
                f'<a href="mailto:{emails[0]}" style="display: inline-block; font-size: 10.5px; background: #059669; color: #ffffff; padding: 3px 8px; border-radius: 4px; text-decoration: none; margin-right: 4px;">✉️ Email</a>'
                if emails
                else ""
            )

            p_row = f"""
            <tr style="border-bottom: 1px solid #e2e8f0;">
                <td style="padding: 10px 12px; font-weight: 600; color: #0f172a;">
                    {author}{dream_tag_p} <span style="font-size: 10px; background: #f1f5f9; color: #475569; padding: 2px 6px; border-radius: 4px;">{role_cat}</span><br>
                    <span style="font-size: 11px; color: #64748b; font-weight: normal;">Score: {score}/100</span>
                </td>
                <td style="padding: 10px 12px; color: #334155; font-weight: 500;">{company}</td>
                <td style="padding: 10px 12px; text-align: right;">
                    {email_cta}
                    <a href="{post_link}" style="display: inline-block; font-size: 10.5px; background: #0f172a; color: #ffffff; padding: 3px 8px; border-radius: 4px; text-decoration: none;">Post ↗</a>
                </td>
            </tr>
            """
            posts_rows_html.append(p_row)

        posts_table_body = (
            "".join(posts_rows_html)
            if posts_rows_html
            else '<tr><td colspan="3" style="padding: 12px; text-align: center; color: #64748b;">No new social hiring posts recorded today.</td></tr>'
        )

        posts_section = f"""
        <div style="margin-top: 24px;">
            <h3 style="font-size: 14px; margin: 0 0 10px 0; color: #0f172a; display: flex; align-items: center; justify-content: space-between;">
                <span>📢 Inbound Social Hiring Posts & Leads (Track 3)</span>
                <span style="font-size: 11px; color: #059669; font-weight: 700;">{len(posts)} Discovered</span>
            </h3>
            <table>
                <thead>
                    <tr>
                        <th>Author & Role</th>
                        <th>Company</th>
                        <th style="text-align: right;">Contact / Link</th>
                    </tr>
                </thead>
                <tbody>
                    {posts_table_body}
                </tbody>
            </table>
        </div>
        """

        return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f8fafc; color: #1e293b; margin: 0; padding: 20px; }}
  .card {{ max-width: 650px; margin: 0 auto; background: #ffffff; border-radius: 12px; border: 1px solid #e2e8f0; overflow: hidden; box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.05); }}
  .header {{ background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%); color: #ffffff; padding: 24px; text-align: center; }}
  .pill {{ display: inline-block; padding: 4px 12px; border-radius: 9999px; font-size: 11px; font-weight: 700; text-transform: uppercase; margin-bottom: 8px; }}
  .kpi-grid {{ display: flex; gap: 8px; padding: 16px 20px; background: #f1f5f9; border-bottom: 1px solid #e2e8f0; }}
  .kpi {{ flex: 1; background: #ffffff; padding: 12px; border-radius: 8px; border: 1px solid #cbd5e1; text-align: center; }}
  .kpi-num {{ font-size: 22px; font-weight: 800; color: #0f172a; margin: 0; }}
  .kpi-label {{ font-size: 10px; text-transform: uppercase; color: #64748b; font-weight: 700; margin: 0; }}
  .content {{ padding: 20px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
  th {{ background: #f8fafc; padding: 8px 12px; text-align: left; font-size: 10.5px; text-transform: uppercase; color: #64748b; border-bottom: 2px solid #e2e8f0; }}
  .btn-primary {{ display: block; width: fit-content; margin: 20px auto 0 auto; background: #2563eb; color: #ffffff; padding: 12px 28px; border-radius: 8px; font-weight: 700; text-decoration: none; text-align: center; font-size: 14px; box-shadow: 0 2px 4px rgba(37, 99, 235, 0.2); }}
  .footer {{ padding: 16px; background: #f8fafc; text-align: center; font-size: 11px; color: #94a3b8; border-top: 1px solid #e2e8f0; }}
</style>
</head>
<body>
<div class="card">
  <div class="header">
    <div class="pill" style="background: {status_badge_color}; color: #ffffff;">{status_text}</div>
    <div style="margin-top: 4px; margin-bottom: 6px;">{naukri_badge}</div>
    <h1 style="margin: 0; font-size: 20px; font-weight: 800;">🚀 Morning SDET Executive Briefing</h1>
    <p style="margin: 4px 0 0 0; font-size: 12.5px; color: #94a3b8;">{date_str} • Pipeline Execution: {execution_duration_sec:.1f}s</p>
  </div>

  <div class="kpi-grid">
    <div class="kpi">
      <p class="kpi-num">{total_jobs}</p>
      <p class="kpi-label">New Staged Jobs</p>
    </div>
    <div class="kpi">
      <p class="kpi-num" style="color: #f59e0b;">{len(dream_jobs)}</p>
      <p class="kpi-label">⭐ Dream Orgs</p>
    </div>
    <div class="kpi">
      <p class="kpi-num" style="color: #0284c7;">{len(ats_jobs)}</p>
      <p class="kpi-label">Enterprise ATS</p>
    </div>
    <div class="kpi">
      <p class="kpi-num" style="color: #4f46e5;">{len(linkedin_jobs)}</p>
      <p class="kpi-label">LinkedIn Roles</p>
    </div>
    <div class="kpi">
      <p class="kpi-num" style="color: #059669;">{len(posts)}</p>
      <p class="kpi-label">Social Leads</p>
    </div>
  </div>

  <div class="content">
    {linkedin_banner}
    {health_section}
    <p style="margin-top: 0; font-size: 13px; color: #475569;">
      <strong>Regression Health:</strong> {regression_summary}. All newly scraped roles have been deduplicated, experience-filtered, and enriched with AI-grounded STAR achievements.
    </p>

    {stage_summary_section}

    <h3 style="font-size: 14px; margin: 0 0 10px 0; color: #0f172a;">💼 Staged Job Requisitions (Tracks 1 & 2)</h3>
    <table>
      <thead>
        <tr>
          <th>Role Title & Location</th>
          <th>Company</th>
          <th>Source</th>
          <th style="text-align: right;">Action</th>
        </tr>
      </thead>
      <tbody>
        {table_body}
      </tbody>
    </table>

    {posts_section}

    <a href="http://localhost:8000" class="btn-primary">
      👉 Open Command Center (localhost:8000)
    </a>
  </div>

  <div class="footer">
    Automated zero-cost briefing generated by Antigravity SDET Job Automator • Single-Column ATS Ground Truth
  </div>
</div>
</body>
</html>
"""

    def send_report(
        self,
        staged_jobs: list[dict[str, Any]],
        regression_passed: bool = True,
        regression_summary: str = "55/55 Passed (100%)",
        execution_duration_sec: float = 0.0,
        hiring_posts: list[dict[str, Any]] | None = None,
        naukri_status: dict[str, Any] | None = None,
        linkedin_telemetry: dict[str, Any] | None = None,
        run_id: str | None = None,
        stage_summary: list[dict[str, str]] | None = None,
        system_health: dict[str, Any] | None = None,
    ) -> bool:
        """
        Builds report, saves fallback HTML to disk, and attempts SSL dispatch via Gmail SMTP.
        """
        today_slug = datetime.date.today().strftime("%Y-%m-%d")
        html_content = self.build_report_html(
            staged_jobs=staged_jobs,
            regression_passed=regression_passed,
            regression_summary=regression_summary,
            execution_duration_sec=execution_duration_sec,
            hiring_posts=hiring_posts,
            naukri_status=naukri_status,
            linkedin_telemetry=linkedin_telemetry,
            run_id=run_id,
            stage_summary=stage_summary,
            system_health=system_health,
        )

        # 1. Always save fallback archive HTML to disk
        archive_path = self.log_dir / f"daily_report_{today_slug}.html"
        with open(archive_path, "w", encoding="utf-8") as f:
            f.write(html_content)
        print(f"📄 Daily HTML report archived to: {archive_path}")

        # 2. Check if credentials are configured
        if not self.is_configured():
            print("ℹ️ Gmail SMTP credentials not configured in environment (GMAIL_USER / GMAIL_APP_PASSWORD).")
            print("   Saved local HTML archive. To receive email, set GMAIL_USER & GMAIL_APP_PASSWORD in .env.")
            return False

        # 3. Dispatch via SMTP_SSL
        try:
            msg = EmailMessage()
            posts_count = len(hiring_posts or [])
            msg["Subject"] = (
                f"🚀 Daily SDET Automation Briefing: {len(staged_jobs)} Jobs & {posts_count} Social Leads ({today_slug})"
            )
            msg["From"] = self.sender
            msg["To"] = self.recipient
            msg.set_content(
                f"Morning SDET Briefing: {len(staged_jobs)} new roles staged. View at http://localhost:8000\n"
                f"Full HTML report archived at: {archive_path}"
            )
            msg.add_alternative(html_content, subtype="html")

            print(f"📧 Connecting to smtp.gmail.com:465 to send briefing to {self.recipient}...")
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as server:
                server.login(self.sender, self.password)
                server.send_message(msg)

            print("✅ Executive briefing email dispatched successfully!")
            return True
        except Exception as e:
            print(f"⚠️ SMTP dispatch failed (network error or invalid password): {e}")
            print(f"   Report remains safely accessible at: {archive_path}")
            return False

    def send_alert(self, subject: str, html_body: str, archive_slug: str = "system_alert") -> bool:
        """Archives and sends a concise watchdog/autopilot alert email using existing Gmail SMTP."""
        today_slug = datetime.date.today().strftime("%Y-%m-%d")
        archive_path = self.log_dir / f"{archive_slug}_{today_slug}.html"
        full_html = (
            "<!doctype html><html><body style='font-family:Arial,Helvetica,sans-serif;color:#0f172a;padding:16px;'>"
            f"{html_body}</body></html>"
        )
        archive_path.write_text(full_html, encoding="utf-8")
        if not self.is_configured():
            return False
        try:
            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = self.sender
            msg["To"] = self.recipient
            msg.set_content(f"{subject}\nArchived at: {archive_path}")
            msg.add_alternative(full_html, subtype="html")
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as server:
                server.login(self.sender, self.password)
                server.send_message(msg)
            return True
        except Exception:
            return False
