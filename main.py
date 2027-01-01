from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import os
import subprocess
import sys
from typing import Any

import yaml
from playwright.async_api import async_playwright

from src.automation.easy_apply import EasyApplyExecutor
from src.browser.cdp_connector import launch_persistent_browser
from src.pipeline.runner import JobSearchPipelineRunner


def load_config(config_path: str = "config.yaml") -> dict[str, Any]:
    """Loads settings from config.yaml."""
    if not os.path.exists(config_path):
        print(f"⚠️ Config file {config_path} not found. Creating default...")
        return {
            "search_profiles": [{"keywords": "Senior SDET", "location": "Remote", "max_jobs": 5}],
            "resume_path": "data/resume_profile.json",
            "browser_profile_dir": ".browser_data",
            "llm": {"use_ai": True, "primary_model": "gemini-3.6-flash"},
        }
    with open(config_path, "r") as f:
        return yaml.safe_load(f)


async def handle_login(config: dict[str, Any]):
    """Opens Chrome persistent profile for one-time manual LinkedIn login."""
    profile_dir = config.get("browser_profile_dir", ".browser_data")
    print("\n" + "=" * 50)
    print("  ONE-TIME LINKEDIN LOGIN MODE")
    print("=" * 50)
    print(f"🌐 Opening Chrome using persistent profile: {profile_dir}")
    print("👉 Please log into your LinkedIn account in the opened Chrome window.")

    async with async_playwright() as p:
        context, page = await launch_persistent_browser(p, profile_dir=profile_dir, headless=False)
        await page.goto("https://www.linkedin.com/login", wait_until="domcontentloaded")
        print("\n⏳ Browser is open and waiting...")
        print("💡 Once you are logged in, press [ENTER] in this terminal to save session and close.")
        input(">>> Press ENTER when finished logging in: ")
        state_file = os.path.join(profile_dir, "storage_state.json")
        await context.storage_state(path=state_file)
        await context.close()
        print(f"✅ LinkedIn session & cookies saved to {state_file} successfully!\n")


async def handle_apply(config: dict[str, Any], dry_run: bool = True):
    """Reads approved jobs from data/approved_queue/ and executes Easy Apply automation."""
    approved_dir = os.path.join("data", "approved_queue")
    history_file = os.path.join("data", "application_history.json")
    os.makedirs(approved_dir, exist_ok=True)

    json_files = [f for f in os.listdir(approved_dir) if f.endswith(".json")]
    if not json_files:
        print("\n" + "=" * 50)
        print("⚠️ No approved jobs found in data/approved_queue/.")
        print("👉 Run `python main.py dashboard` to approve pending jobs first.")
        print("=" * 50 + "\n")
        return

    print("\n" + "=" * 50)
    print(f"  EXECUTING EASY APPLY AUTOMATION (Dry Run: {dry_run})")
    print(f"  Found {len(json_files)} approved job payload(s).")
    print("=" * 50 + "\n")

    executor = EasyApplyExecutor()
    history = []
    if os.path.exists(history_file):
        try:
            with open(history_file, "r") as f:
                history = json.load(f)
        except Exception:
            history = []

    for fname in json_files:
        filepath = os.path.join(approved_dir, fname)
        with open(filepath, "r") as f:
            payload = json.load(f)

        job_id = payload.get("job_id", fname.replace(".json", ""))
        title = payload.get("job_details", {}).get("title", "Unknown Title")
        company = payload.get("job_details", {}).get("company", "Unknown Company")

        print(f"\n🚀 Applying for: {title} @ {company} (ID: {job_id})")
        result = await executor.execute_application(payload, dry_run=dry_run)

        # Log history entry
        log_entry = {
            "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
            "job_id": job_id,
            "company": company,
            "title": title,
            "status": result.get("status", "UNKNOWN"),
            "dry_run": dry_run,
            "details": result.get("reason", "Execution completed"),
        }
        history.append(log_entry)

        # Persist non-dry-run completions into SQLite ApplicationDatabase
        if not dry_run and result.get("status") in ("SUBMITTED", "APPLIED"):
            try:
                from src.storage.database import ApplicationDatabase

                ApplicationDatabase().record_application(
                    job_id=job_id,
                    company_name=company,
                    job_title=title,
                    job_url=payload.get("url") or payload.get("job_url") or "",
                    status="applied",
                    application_mode="batch_auto",
                )
            except Exception as db_err:
                print(f"⚠️ Warning recording application {job_id} to SQLite: {db_err}")

        # Write log back
        with open(history_file, "w") as f:
            json.dump(history, f, indent=2)

        print(f"✅ Result logged for {job_id}: Status={log_entry['status']}")

    print("\n" + "=" * 50)
    print("🎉 EASY APPLY AUTOMATION COMPLETE!")
    print(f"💾 Updated application history in: {history_file}")
    print("=" * 50 + "\n")


def handle_lint():
    """Runs Ruff auto-fix linter and code formatter across all project files."""
    print("\n" + "=" * 50)
    print("  RUNNING RUFF AUTO-FIX LINTER & FORMATTER")
    print("=" * 50 + "\n")
    script = os.path.join(os.path.dirname(__file__), "verify", "autofix_lint.sh")
    ret = subprocess.run(["bash", script])
    if ret.returncode != 0:
        sys.exit(ret.returncode)


def handle_resume(action: str = "sync", dry_run: bool = False):
    """Master resume (rxresu.me JSON) single-source-of-truth tooling."""
    from src.resume_store.master_resume import MASTER_RESUME_PATH, check_integrity, load_master_resume

    master = load_master_resume()
    if master is None:
        print(f"❌ Master resume not found: {MASTER_RESUME_PATH}")
        print("   Export it from rxresu.me (Export → JSON) and save it at that path, then re-run.")
        sys.exit(1)

    issues = check_integrity(master)
    if issues:
        print("⚠️  Master resume ATS / authenticity issues:")
        for issue in issues:
            print(f"   - {issue}")
    else:
        print("✅ Master resume passes all ATS & authenticity integrity checks.")
    if action == "check":
        sys.exit(1 if issues else 0)

    from src.resume_store.master_sync import format_report, run_sync

    report = run_sync(write=not dry_run)
    print()
    print(format_report(report))
    if dry_run:
        print("\nℹ️  Dry run: no files were written.")
    else:
        print(
            "\n💾 Updated data/resume_profile.json, data/profile/candidate_master_data.json, data/profile/allowed_tools_whitelist.json, data/master_knowledge_bank.json"
        )


def handle_test(tier: str = "core", live: bool = False):
    """Runs the standardized regression test suite across specified tiers."""
    script = os.path.join(os.path.dirname(__file__), "verify", "run_regressions.py")
    python_bin = os.path.join(os.path.dirname(__file__), "venv", "bin", "python")
    if not os.path.exists(python_bin):
        python_bin = sys.executable
    cmd = [python_bin, script, "--tier", tier]
    if live:
        cmd.append("--live")
    ret = subprocess.run(cmd)
    sys.exit(ret.returncode)


def handle_autofill_audit():
    """Prints a diagnostics audit report of recent autofill events, telemetry benchmarks, and learning vault lessons."""
    from src.autofill.autofill_logger import AutofillLogger

    logger = AutofillLogger.get_logger()
    summary = logger.get_audit_summary(limit=10)
    telemetry = summary.get("telemetry", {})

    print("\n" + "=" * 72)
    print("  ATS AUTOFILL CONTINUOUS TELEMETRY & LEARNING VAULT AUDIT")
    print("=" * 72)

    print("\n⚡ Phase A Batch Form Telemetry (data/logs/autofill_benchmarks.jsonl):")
    print(f"  • Total Batch Runs Logged : {telemetry.get('total_batch_runs', 0)}")
    print(f"  • Avg Phase A Coverage    : {telemetry.get('avg_coverage_pct', 0.0)}%")
    print(f"  • Avg Phase A Speed       : {telemetry.get('avg_duration_ms', 0.0)} ms")
    print(f"  • Auto-Learned Mappings   : {telemetry.get('total_learned_mappings', 0)} custom questions banked")

    learned_list = telemetry.get("learned_mappings", [])
    if learned_list:
        print("\n🔁 Recently Auto-Learned Custom Mappings (data/logs/learned_field_mappings.json):")
        for lm in learned_list[:5]:
            print(
                f"  • [{lm.get('control_type', 'text')}] '{lm.get('label')}' -> '{lm.get('value')}' (used {lm.get('use_count', 1)}x)"
            )

    top_unmapped = telemetry.get("top_unmapped_fields", [])
    if top_unmapped:
        print("\n📋 Top Recurring Unmapped Custom Questions (data/logs/unmapped_fields_backlog.jsonl):")
        for uf in top_unmapped[:5]:
            print(
                f"  • ({uf.get('count', 1)}x) [{uf.get('last_vendor', 'GENERIC')}] {uf.get('label')} ({uf.get('control_type')})"
            )

    print(f"\n🧠 Banked Lessons in Learning Vault ({summary['total_lessons_banked']} total):")
    for lesson in summary["lessons"]:
        print(f"  [{lesson['id']}] [{lesson['vendor']}]")
        print(f"     • Symptom:    {lesson['symptom']}")
        print(f"     • Root Cause: {lesson['root_cause']}")
        print(f"     • Fix Rule:   {lesson['fix_rule']}")
        print()

    recent_events = summary["recent_events"]
    print(f"📜 Recent Autofill Events ({len(recent_events)} captured):")
    if not recent_events:
        print("  (No recent events recorded in data/logs/autofill_events.jsonl)")
    else:
        for ev in recent_events[-5:]:
            ts = ev.get("timestamp", "")[:19]
            ev_type = ev.get("event_type", "INFO")
            vendor = ev.get("vendor", "UNKNOWN")
            st = ev.get("state", "N/A")
            msg = ev.get("message", "")
            print(f"  [{ts}] [{ev_type}] [{vendor}] [{st}]: {msg}")

    recent_screenshots = summary["recent_screenshots"]
    if recent_screenshots:
        print(f"\n📸 Recent Diagnostic Screenshots ({len(recent_screenshots)} captured):")
        for sc in recent_screenshots[:5]:
            print(f"  • {sc}")

    flight_records = summary.get("recent_flight_records", [])
    if flight_records:
        print(f"\n🛫 Recent Application Flight Recorder Entries ({len(flight_records)} captured):")
        for fr in flight_records[-5:]:
            ts = fr.get("timestamp", "")[:19]
            jid = fr.get("job_id", "")
            comp = fr.get("company", "")
            vnd = fr.get("vendor", "GENERIC")
            st = fr.get("status", "")
            ctrl_cnt = fr.get("visible_controls_count", 0)
            banners = len(fr.get("validation_banners", []))
            net_errs = len(fr.get("network_errors", []))
            print(
                f"  [{ts}] [{st}] {comp} ({jid}) [{vnd}] -> controls={ctrl_cnt}, banners={banners}, net_errs={net_errs}"
            )

    print("\n" + "=" * 72 + "\n")


def handle_session(action: str = "status", output: str | None = None):
    """Manages portable Playwright storageState sessions."""
    from src.browser.session_manager import SessionManager

    mgr = SessionManager()
    if action == "export":
        print("\n" + "=" * 50)
        print("  EXPORTING PLAYWRIGHT SESSION STORAGE STATE")
        print("=" * 50)
        asyncio.run(mgr.export_storage_state(output_path=output))
    else:
        print("\n" + "=" * 50)
        print("  LINKEDIN SESSION AUTHENTICATION STATUS")
        print("=" * 50)
        status = mgr.get_session_status()
        print(f"📁 State Path:    {status['path']}")
        print(f"🔑 Authenticated: {status['is_authenticated']}")
        print(f"🍪 Cookie Count:  {status.get('cookie_count', 0)}")
        print(f"⏳ li_at Expiry:  {status.get('li_at_expires', 'N/A')}")
        print(f"💬 Message:       {status['message']}")
        print("=" * 50 + "\n")


def handle_daily(
    config: dict[str, Any],
    headless: bool = True,
    send_email: bool = True,
    skip_tests: bool = False,
    launch_dashboard: bool = True,
):
    """Executes the automated morning daily run."""
    from src.pipeline.daily_runner import DailyPipelineRunner

    runner = DailyPipelineRunner(config)
    asyncio.run(
        runner.execute_daily_run(
            headless=headless,
            send_email=send_email,
            skip_tests=skip_tests,
            launch_dashboard=launch_dashboard,
        )
    )


def handle_daily_audit(limit: int = 5):
    """Prints diagnostic logs of recent daily runs."""
    from src.notifier.daily_logger import DailyRunLogger

    logger = DailyRunLogger()
    runs = logger.get_recent_runs(limit=limit)

    print("\n" + "=" * 65)
    print(f"  AUTOMATED DAILY RUNS AUDIT LOG (Last {len(runs)} events)")
    print("=" * 65)

    if not runs:
        print("  (No daily runs logged yet in data/logs/daily_runs.jsonl)")
    else:
        for r in runs:
            ts = r.get("timestamp", "")[:19]
            ev = r.get("event", "UNKNOWN")
            st = r.get("status", "N/A")
            rid = r.get("run_id", "N/A")
            staged = r.get("staged_count", 0)
            dream = r.get("dream_org_count", 0)
            reg = "PASS" if r.get("regression_passed") else "FAIL"
            em = "SENT" if r.get("email_sent") else "NO"
            dur = r.get("duration_sec", 0.0)
            err = r.get("error_message")

            print(f"  [{ts}] [{ev}] [{st}] RunID: {rid}")
            if ev == "RUN_COMPLETED":
                social = r.get("social_leads_count", 0)
                naukri = r.get("naukri_status", "N/A")
                print(f"     • Jobs Staged: {staged} ({dream} Dream Orgs) | Social Leads: {social}")
                print(f"     • Naukri Touch: {naukri} | Regressions: {reg} | Email: {em} | Duration: {dur}s")
            if err:
                print(f"     • Error: {err}")
            print()

    print("=" * 65 + "\n")


def handle_daily_diagnose():
    """Runs end-to-end system and environment diagnostics."""
    from src.notifier.daily_logger import DailyRunLogger

    logger = DailyRunLogger()
    diag = logger.diagnose_system()

    print("\n" + "=" * 65)
    print("  AUTOMATED DAILY PIPELINE SYSTEM DIAGNOSTICS")
    print("=" * 65)

    # 1. Session Health
    sess = diag.get("session", {})
    sess_auth = "AUTHENTICATED ✅" if sess.get("is_authenticated") else "NOT AUTHENTICATED ❌"
    print("\n🔑 1. Playwright StorageState & Session Health:")
    print(f"   • Status: {sess_auth}")
    print(f"   • Path: {sess.get('path')}")
    print(
        f"   • Cookies: {sess.get('cookie_count', 0)} total (li_at: {sess.get('has_li_at')}, JSESSIONID: {sess.get('has_jsessionid')})"
    )
    if not sess.get("is_authenticated"):
        print("   👉 TIP: Run `python main.py login` or `python main.py session export` to refresh cookies.")

    # 2. Environment Credentials
    env = diag.get("environment", {})
    print("\n📬 2. Zero-Cost Email & API Environment (.env):")
    for k, v in env.items():
        icon = "CONFIGURED ✅" if v else "MISSING ⚠️ (Will use offline archive)"
        print(f"   • {k}: {icon}")

    # 3. macOS launchd Daemon
    ld = diag.get("launchd", {})
    ld_icon = "ACTIVE & REGISTERED ✅" if ld.get("active") else "NOT REGISTERED ⚠️"
    print("\n⏰ 3. macOS launchd Scheduled Service:")
    print(f"   • Status: {ld_icon}")
    print(f"   • Details: {ld.get('info')}")
    if not ld.get("active"):
        print("   👉 TIP: Run `bash scripts/setup_daily_runner.sh` to register 8:00 AM daily job.")

    # 4. Latest Run Status
    last = diag.get("last_run")
    print("\n📊 4. Most Recent Pipeline Execution:")
    if not last:
        print("   • No past runs recorded.")
    else:
        print(f"   • Run ID: {last.get('run_id')} ({last.get('timestamp', '')[:19]})")
        print(f"   • Status: {last.get('status')} | Git: {last.get('git_commit')}")
        if last.get("error_message"):
            print(f"   • Error: {last.get('error_message')}")

    # 5. Diagnostic Log Paths
    paths = diag.get("log_paths", {})
    print("\n📂 5. Diagnostic Log Artifact Paths:")
    for name, p in paths.items():
        exists = "Exists" if os.path.exists(p) else "Pending"
        print(f"   • {name}: {p} [{exists}]")


def handle_posts(
    action: str = "list",
    date_filter: str = "past-24h",
    limit: int = 15,
    headless: bool = True,
):
    """Handles LinkedIn Hiring Posts Tracker CLI subcommands."""
    from src.storage.database import ApplicationDatabase

    db = ApplicationDatabase()

    if action == "discover":
        from src.posts.post_tracker import LinkedInPostTracker

        print("\n" + "=" * 65)
        print("  LINKEDIN HIRING POSTS DISCOVERY ENGINE (Track 3)")
        print(f"  Date Filter: {date_filter} | Headless: {headless}")
        print("=" * 65 + "\n")
        tracker = LinkedInPostTracker(db=db)
        discovered = asyncio.run(tracker.discover_posts(date_filter=date_filter, headless=headless))
        print(f"\n🎉 Finished! Discovered and banked {len(discovered)} new lead(s).")
    elif action == "stats":
        stats = db.get_hiring_posts_stats()
        print("\n" + "=" * 60)
        print("  LINKEDIN HIRING POSTS & INBOUND LEADS METRICS")
        print("=" * 60)
        for k, v in stats.items():
            print(f"  • {k.replace('_', ' ').title():24s}: {v}")
        print("=" * 60 + "\n")
    else:  # list
        posts = db.get_hiring_posts(limit=limit)
        print("\n" + "=" * 75)
        print(f"  SAVED HIRING POSTS & INBOUND OUTREACH LEADS (Top {len(posts)})")
        print("=" * 75)
        if not posts:
            print("  No hiring posts saved yet. Run `python main.py posts discover` to fetch leads.")
        for p in posts:
            author = p.get("author_name", "Unknown")
            role_cat = p.get("author_role_category", "PEER")
            company = p.get("company_name", "Enterprise")
            score = p.get("quality_score", 0)
            status = p.get("outreach_status", "NEW")
            rel_time = p.get("posted_at_relative", "")
            emails = ", ".join(p.get("extracted_emails", [])) or "None"
            dream_flag = "⭐ " if p.get("is_dream_org") else ""
            print(f"  [{status}] {dream_flag}{author} ({role_cat}) @ {company}")
            print(f"       Score: {score}/100 | Time: {rel_time} | Emails: {emails}")
            post_url = p.get("post_url", "")
            if post_url:
                print(f"       Link: {post_url}")
            print("-" * 75)
        print("\n")


def _ensure_cdp_page_target(cdp_url: str = "http://127.0.0.1:9222") -> None:
    """Ensures at least one browser window/page target exists on macOS Chrome before connect_over_cdp."""
    import urllib.request

    try:
        with urllib.request.urlopen(f"{cdp_url}/json/list", timeout=2) as resp:
            targets = json.loads(resp.read().decode("utf-8"))
        page_targets = [t for t in targets if t.get("type") == "page"]
        if not page_targets:
            req = urllib.request.Request(f"{cdp_url}/json/new?about:blank", method="PUT")
            urllib.request.urlopen(req, timeout=3).read()
    except Exception:
        pass


async def _run_form_batch_async(
    action: str = "inspect",
    job_id: str = "",
    url: str = "",
    resume_path: str = "",
    actions_json: str = "{}",
    batch_size: int = 5,
    ignore_tiers: bool = False,
    resume_tabs: bool = False,
    org_filter: str = "",
    cdp_url: str = "http://127.0.0.1:9222",
    autopilot: bool = False,
    close_idle_chrome: bool = False,
    pruned_count: int = 0,
) -> None:
    """Connects to persistent Chrome over CDP and runs 2-phase batch form inspection, custom action fill, bulk apply, or open-tab resume."""
    if resume_tabs or action == "resume":
        from src.autofill.bulk_apply_engine import BulkApplyFastTrackEngine

        engine = BulkApplyFastTrackEngine(cdp_url=cdp_url)
        res = await engine.resume_open_tabs(dry_run=False)
        print(json.dumps(res, indent=2))
        return

    if action == "bulk":
        from src.autofill.bulk_apply_engine import BulkApplyFastTrackEngine

        engine = BulkApplyFastTrackEngine(cdp_url=cdp_url)
        target_ids = [x.strip() for x in job_id.split(",") if x.strip()] if job_id else None
        # Safety invariant: unattended --autopilot ALWAYS enforces Referral-First holds,
        # caps batch volume at <=10 jobs, logs SQLite autopilot_runs telemetry, and reaps idle Chrome.
        effective_ignore_tiers = False if autopilot else ignore_tiers
        res = await engine.execute_batch(
            batch_size=batch_size,
            ignore_tiers=effective_ignore_tiers,
            dry_run=False,
            job_ids=target_ids,
            org_filter=org_filter,
            record_autopilot_run=bool(autopilot),
            trigger_source="antigravity_automation" if autopilot else "manual",
            close_idle_chrome=bool(close_idle_chrome or autopilot),
            max_jobs_cap=10 if autopilot else None,
            triage_pruned_count=max(0, int(pruned_count)),
        )
        print(json.dumps(res, indent=2))
        return

    from src.autofill.batch_form_engine import UniversalBatchFormFiller

    _ensure_cdp_page_target(cdp_url)

    # Resolve job_id from data/approved_queue if provided
    if job_id and not (url and resume_path):
        approved_file = os.path.join("data", "approved_queue", f"{job_id}.json")
        if os.path.exists(approved_file):
            with open(approved_file, encoding="utf-8") as f:
                payload = json.load(f)
            if not url:
                url = (
                    payload.get("url")
                    or payload.get("job_url")
                    or payload.get("direct_link")
                    or payload.get("job_details", {}).get("url", "")
                )
            if not resume_path:
                cand_pdf = payload.get("resume_pdf_path") or os.path.join(
                    "data", "approved_queue", f"resume_{job_id}.pdf"
                )
                if cand_pdf and os.path.exists(cand_pdf):
                    resume_path = os.path.abspath(cand_pdf)
                else:
                    import glob
                    import re as _re

                    comp = (payload.get("job_details", {}).get("company") or payload.get("company_name") or "").strip()
                    num_id = "".join(_re.findall(r"\d+", job_id))[:8]
                    for pdf_f in glob.glob(os.path.join("data", "approved_queue", "*.pdf")):
                        base_f = os.path.basename(pdf_f).lower()
                        if (num_id and num_id in base_f) or (comp and comp.lower().split()[0] in base_f):
                            resume_path = os.path.abspath(pdf_f)
                            break

    filler = UniversalBatchFormFiller()
    async with async_playwright() as p:
        _ensure_cdp_page_target(cdp_url)
        browser = await p.chromium.connect_over_cdp(cdp_url)
        context = browser.contexts[0] if browser.contexts else await browser.new_context()
        pages = context.pages
        page = None

        # 1. Priority match: check if an open tab is stamped for this job_id (window.__agy_job_id / window.name)
        if job_id:
            from src.autofill.bulk_apply_engine import find_tab_for_job

            page = await find_tab_for_job(context, job_id)

        # 2. Secondary match: check URL substring
        if page is None and url:
            for pg in pages:
                if url in (pg.url or ""):
                    page = pg
                    break
            if page is None:
                page = await context.new_page()
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(1.5)
                if job_id:
                    from src.autofill.bulk_apply_engine import stamp_tab_job_id

                    await stamp_tab_job_id(page, job_id)
        elif page is None:
            # Find the tab with the most visible interactive form fields (penalizing LinkedIn browse tabs without Easy Apply modal)
            best_score = -1000
            for pg in reversed(pages):
                try:
                    score = await pg.evaluate(
                        """() => {
                            const els = Array.from(document.querySelectorAll('input:not([type="hidden"]):not([type="submit"]):not([type="button"]), select, textarea'));
                            const visCnt = els.filter(el => {
                                const r = el.getBoundingClientRect();
                                return r.width > 0 && r.height > 0;
                            }).length;
                            if (visCnt === 0) return -1000;
                            const isLiBrowse = location.hostname.includes('linkedin.com') && !document.querySelector('.jobs-easy-apply-modal, .jobs-easy-apply-content');
                            return (visCnt * 10) - (isLiBrowse ? 500 : 0);
                        }"""
                    )
                    if score > best_score:
                        best_score = score
                        page = pg
                except Exception:
                    pass
            if page is None:
                page = pages[-1] if pages else await context.new_page()

        if action == "apply":
            parsed_actions = json.loads(actions_json) if actions_json else {}
            res = await filler.apply_custom_actions(page, parsed_actions)
            print(json.dumps(res, indent=2))
        else:
            res = await filler.inspect_and_autofill_step(page, resume_pdf_path=resume_path or None)
            print(json.dumps(res, indent=2))


async def _run_referral_scout_async(
    company_filter: str = "",
    cdp_url: str = "http://127.0.0.1:9222",
) -> None:
    """Dynamically scouts low-key verified SDET/EM referral contacts on LinkedIn for approved/target jobs."""
    import re
    from pathlib import Path

    from src.tailor.referral_generator import ReferralNoteGenerator, score_referral_candidate

    targets: list[dict[str, str]] = []
    q_dir = Path("data/approved_queue")
    if q_dir.exists():
        for jf in sorted(q_dir.glob("*.json")):
            try:
                payload = json.loads(jf.read_text(encoding="utf-8"))
                jd = payload.get("job_details", payload)
                comp = (jd.get("company") or jd.get("company_name") or "").strip()
                if not comp:
                    continue
                if company_filter and company_filter.lower() not in comp.lower():
                    continue
                targets.append(
                    {
                        "company": comp,
                        "role": jd.get("title") or jd.get("job_title") or "Senior SDET",
                        "req_id": str(jd.get("job_id") or jf.stem),
                        "job_url": (
                            payload.get("url") or payload.get("job_url") or jd.get("url") or jd.get("job_url") or ""
                        ),
                    }
                )
            except Exception:
                pass

    if not targets and company_filter:
        targets.append(
            {
                "company": company_filter,
                "role": "Senior SDET",
                "req_id": "N/A",
                "job_url": "",
            }
        )

    if not targets:
        print("ℹ️ No target jobs found in data/approved_queue/. Pass --company <Name> or stage a job first.")
        return

    recon_path = Path("data/logs/referral_reconnaissance.json")
    recon_path.parent.mkdir(parents=True, exist_ok=True)
    recon_data: dict[str, Any] = {}
    if recon_path.exists():
        try:
            raw = json.loads(recon_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                recon_data = raw
            elif isinstance(raw, list):
                # Backwards compatible migration if previous file saved as list
                for item in raw:
                    cname = item.get("company") or item.get("company_name")
                    if cname:
                        recon_data[cname] = item
        except Exception:
            recon_data = {}

    async with async_playwright() as p:
        from src.browser.cdp_connector import launch_persistent_browser

        try:
            _ensure_cdp_page_target(cdp_url)
            browser = await p.chromium.connect_over_cdp(cdp_url)
            context = browser.contexts[0]
            page = context.pages[0]
        except Exception as cdp_err:
            print(
                f"ℹ️ Direct CDP port 9222 not reachable ({cdp_err}). Launching persistent session via .browser_data..."
            )
            context, page = await launch_persistent_browser(p, profile_dir=".browser_data", headless=False)

        for t in targets:
            comp = t["company"]
            urls = ReferralNoteGenerator.build_linkedin_search_urls(comp)
            people_url = urls["company_people_sdet"]
            print(f"🔍 Scouting verified SDET/QE peers for {comp} -> {people_url}")
            await page.goto(people_url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(3.5)
            await page.evaluate("() => window.scrollTo(0, 900)")
            await asyncio.sleep(1.5)

            raw_cards = await page.evaluate(
                """() => {
                    const cards = Array.from(document.querySelectorAll('.org-people-profile-card__profile-info, li.org-people-profiles-module__profile-item'));
                    return cards.map(c => {
                        const a = c.querySelector('a[href*="/in/"]');
                        return {
                            text: c.innerText.trim(),
                            href: a ? a.href.split('?')[0] : ''
                        };
                    }).filter(x => x.href);
                }"""
            )

            scored_leads = []
            seen = set()
            for item in raw_cards:
                href = item["href"]
                if href in seen:
                    continue
                seen.add(href)
                lines = [ln.strip() for ln in item["text"].split("\n") if ln.strip()]
                if len(lines) < 2:
                    continue
                name = re.sub(r"\s*(1st|2nd|3rd\+?|\bdegree connection\b).*", "", lines[0], flags=re.IGNORECASE).strip()
                deg = "1st" if "1st" in item["text"] else ("2nd" if "2nd" in item["text"] else "3rd")
                headline = next(
                    (
                        ln
                        for ln in lines[1:]
                        if not re.search(
                            r"(degree connection|mutual connection|^Connect$|^Message$|^Follow$|^[·•\s]*(1st|2nd|3rd)\b)",
                            ln,
                            re.IGNORECASE,
                        )
                    ),
                    lines[1],
                )
                mutual_m = re.search(r"(\d+)\s+other\s+mutual", item["text"], re.IGNORECASE)
                mutual_cnt = (
                    (int(mutual_m.group(1)) + 1)
                    if mutual_m
                    else (1 if "mutual connection" in item["text"].lower() else 0)
                )

                score_info = score_referral_candidate(
                    {
                        "name": name,
                        "headline": headline,
                        "connection_degree": deg,
                        "mutual_count": mutual_cnt,
                        "from_company_people_tab": True,
                    },
                    target_company=comp,
                )
                if not score_info.get("eligible", True):
                    continue

                payload = {
                    "company_name": comp,
                    "job_title": t["role"],
                    "requisition_id": t["req_id"],
                    "job_url": t["job_url"],
                }
                fname = name.split()[0] if name else "there"
                scored_leads.append(
                    {
                        "name": name,
                        "first_name": fname,
                        "url": href,
                        "connection_degree": deg,
                        "headline": headline,
                        "reply_score": score_info.get("responder_score", 0),
                        "tier": score_info.get("tier", "TIER_C_GENERAL_EMPLOYEE"),
                        "reasons": score_info.get("reasons", []),
                        "connection_note": ReferralNoteGenerator.generate_connection_note(
                            payload, recipient_name=fname
                        ),
                        "post_acceptance_dm": ReferralNoteGenerator.generate_post_acceptance_dm(
                            payload, recipient_name=fname
                        ),
                        "inmail_pitch": ReferralNoteGenerator.generate_inmail_pitch(payload, recipient_name=fname),
                    }
                )

            scored_leads.sort(key=lambda x: x["reply_score"], reverse=True)
            top_leads = scored_leads[:5]
            recon_data[comp] = {
                "target_role": t["role"],
                "target_req_id": t["req_id"],
                "job_url": t["job_url"],
                "leads": top_leads,
            }
            try:
                from src.storage.database import ApplicationDatabase

                db = ApplicationDatabase()
                existing_urls = {
                    str(r.get("contact_linkedin_url") or "")
                    for r in db.get_referral_outreach(job_id=str(t["req_id"]), limit=50)
                }
                for lead in top_leads:
                    if lead.get("url") and lead["url"] not in existing_urls:
                        db.log_referral_outreach(
                            job_id=str(t["req_id"]),
                            company_name=comp,
                            job_title=t["role"],
                            outreach_type="CONNECTION_NOTE",
                            note_content=lead.get("connection_note", ""),
                            requisition_id=str(t["req_id"]),
                            contact_name=lead.get("name"),
                            contact_title=lead.get("headline"),
                            contact_linkedin_url=lead.get("url"),
                            status="GENERATED",
                        )
            except Exception as db_e:
                print(f"⚠️ Warning syncing referral leads to SQLite for {comp}: {db_e}")
            print(f"✅ Discovered {len(scored_leads)} high-probability contacts for {comp} (saved top 5).")

    recon_path.write_text(json.dumps(recon_data, indent=2), encoding="utf-8")
    print(f"\n📂 Updated local referral reconnaissance pack: {recon_path}")


def main():
    parser = argparse.ArgumentParser(
        description="LinkedIn Job Search & Application Automation Orchestrator",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument("--config", default="config.yaml", help="Path to configuration file (default: config.yaml)")

    subparsers = parser.add_subparsers(dest="command", title="Subcommands", help="Available automation commands")

    # 1. run / pipeline (One-shot automated runner)
    parser_run = subparsers.add_parser(
        "run",
        aliases=["pipeline"],
        help="One-shot automated execution (sync notes -> unified search -> filter -> launch dashboard)",
    )
    parser_run.add_argument(
        "--skip-sync", action="store_true", help="Skip translating candidate notes to knowledge bank"
    )
    parser_run.add_argument(
        "--no-dashboard", action="store_false", dest="launch_ui", help="Do not auto-launch web dashboard server"
    )
    parser_run.add_argument(
        "--source",
        choices=["all", "linkedin", "ats", "hirist", "instahyre", "portals", "posts", "trio", "sniper"],
        default="all",
        help="Job discovery source: 'all', 'linkedin', 'ats', 'hirist', 'instahyre', 'portals', 'posts', 'trio', or 'sniper' (default: all)",
    )
    parser_run.add_argument(
        "--headless",
        action="store_true",
        default=False,
        help="Run browser in headless mode (ideal for CI/CD and daily scheduled runs)",
    )

    # 2. search
    parser_search = subparsers.add_parser(
        "search", help="Discover jobs across all sources (Direct ATS + LinkedIn) & tailor resumes"
    )
    parser_search.add_argument(
        "--source",
        choices=["all", "linkedin", "ats", "hirist", "instahyre", "portals", "posts", "trio", "sniper"],
        default="all",
        help="Job discovery source: 'all', 'linkedin', 'ats', 'hirist', 'instahyre', 'portals', 'posts', 'trio', or 'sniper' (default: all)",
    )
    parser_search.add_argument(
        "--headless",
        action="store_true",
        default=False,
        help="Run browser in headless mode (ideal for CI/CD and daily scheduled runs)",
    )

    # 3. sync / sync-knowledge
    subparsers.add_parser(
        "sync",
        aliases=["sync-knowledge"],
        help="Translate candidate_notes.md into master_knowledge_bank.json entries",
    )

    # 4. filter / filterjobs
    subparsers.add_parser(
        "filter", aliases=["filterjobs"], help="Run experience-level threshold filter on pending queue"
    )

    # 5. dashboard
    subparsers.add_parser("dashboard", help="Launch FastAPI Approval Gate Dashboard on http://127.0.0.1:8000")

    # 6. apply
    parser_apply = subparsers.add_parser("apply", help="Execute Easy Apply automation on approved queue jobs")
    parser_apply.add_argument(
        "--dry-run", action="store_true", default=True, help="Run Easy Apply in Dry Run mode (default: True)"
    )
    parser_apply.add_argument(
        "--no-dry-run", action="store_false", dest="dry_run", help="Disable Dry Run mode and submit real applications"
    )

    # 7. login
    subparsers.add_parser("login", help="Launch Chrome headful browser for one-time manual LinkedIn login")

    # 8. lint
    subparsers.add_parser("lint", help="Run Ruff auto-fix linter and code formatter")

    # 9. autofill (diagnostics and learning vault audit)
    parser_autofill = subparsers.add_parser("autofill", help="Inspect ATS autofill diagnostic logs and learning vault")
    parser_autofill.add_argument(
        "--audit", action="store_true", default=True, help="Display recent events and banked lessons"
    )

    # 10. test (standardized regression test suite)
    parser_test = subparsers.add_parser("test", help="Run standardized regression test runner")
    parser_test.add_argument(
        "--tier",
        choices=["core", "autofill", "all"],
        default="core",
        help="Test tier to execute: core (fast ~5-10s), autofill (~30s), or all",
    )
    parser_test.add_argument(
        "--live",
        action="store_true",
        help="Run live browser and remote career portal tests",
    )

    # 11. session (portable Playwright storageState)
    parser_session = subparsers.add_parser(
        "session", help="Manage portable Playwright storageState sessions without SingletonLock"
    )
    parser_session.add_argument(
        "action",
        choices=["status", "export"],
        nargs="?",
        default="status",
        help="Session action: 'status' (default) or 'export'",
    )
    parser_session.add_argument("--output", help="Optional output path for exported storage_state.json")

    # 12. daily (automated morning workflow + email briefing)
    parser_daily = subparsers.add_parser(
        "daily", help="Run automated morning workflow (regressions -> search -> email -> dashboard)"
    )
    parser_daily.add_argument(
        "action",
        choices=["run", "audit", "diagnose"],
        nargs="?",
        default="run",
        help="Action: 'run' (default), 'audit' (view history), or 'diagnose' (system health)",
    )
    parser_daily.add_argument(
        "--headless",
        action="store_true",
        default=True,
        help="Run browser in headless mode (default: True)",
    )
    parser_daily.add_argument(
        "--no-email",
        action="store_false",
        dest="send_email",
        help="Skip sending executive email briefing",
    )
    parser_daily.add_argument(
        "--skip-tests",
        action="store_true",
        help="Skip pre-run regression health checks",
    )
    parser_daily.add_argument(
        "--no-dashboard",
        action="store_false",
        dest="launch_dashboard",
        help="Do not auto-ensure dashboard on port 8000",
    )
    parser_daily.add_argument(
        "--limit",
        type=int,
        default=5,
        help="Limit number of runs to show in audit (default: 5)",
    )

    # 13. posts (Track 3: Recruiter, Lead & Peer Hiring Posts Tracker)
    parser_posts = subparsers.add_parser(
        "posts", help="Track 3: Discover, classify, and track hiring posts from engineers, leads, and recruiters"
    )
    parser_posts.add_argument(
        "action",
        choices=["discover", "list", "stats"],
        nargs="?",
        default="list",
        help="Action: 'list' (default), 'discover' (search LinkedIn feed/content), or 'stats'",
    )
    parser_posts.add_argument(
        "--date-filter",
        choices=["past-24h", "past-48h", "past-72h", "past-week", "past-month"],
        default="past-72h",
        help="Date filter for LinkedIn content search: 'past-72h' (default), 'past-48h', 'past-24h', or 'past-week'",
    )
    parser_posts.add_argument(
        "--limit",
        type=int,
        default=15,
        help="Limit number of posts to list (default: 15)",
    )
    parser_posts.add_argument(
        "--headless",
        action="store_true",
        default=False,
        help="Run browser in headless mode (default: False, runs headful visible)",
    )

    # 14. form-batch / bulk-apply (2-Phase Extract-Map-BatchExecute high-speed form engine)
    parser_batch = subparsers.add_parser(
        "form-batch",
        aliases=["bulk-apply"],
        help="High-speed 2-phase DOM schema extractor, deterministic batch filler & multi-job bulk applier",
    )
    parser_batch.add_argument(
        "action",
        choices=["inspect", "apply", "bulk", "resume"],
        nargs="?",
        default="inspect",
        help="Action: 'inspect' (extract schema & batch-fill), 'apply' (apply custom field JSON), 'bulk' (fast-track N approved jobs), or 'resume' (complete open signed-in tabs)",
    )
    parser_batch.add_argument("--job-id", default="", help="Job ID (or comma-separated IDs) from data/approved_queue/")
    parser_batch.add_argument("--url", default="", help="Optional target URL to open/inspect")
    parser_batch.add_argument("--resume", default="", help="Optional path to tailored resume PDF")
    parser_batch.add_argument("--actions", default="{}", help="JSON mapping of {field_id_or_label: value} for 'apply'")
    parser_batch.add_argument(
        "--batch-size",
        type=int,
        default=5,
        help="Number of approved jobs to stage/fast-track in 'bulk' mode (default: 5, max wave: 5)",
    )
    parser_batch.add_argument(
        "--org",
        default="",
        help="Filter approved queue by organization name or tenant host substring in 'bulk' mode",
    )
    parser_batch.add_argument(
        "--resume-tabs",
        action="store_true",
        default=False,
        help="Inspect and deterministically complete all open signed-in ATS/Workday tabs in Chrome",
    )
    parser_batch.add_argument(
        "--ignore-tiers",
        action="store_true",
        default=False,
        help="Explicitly override Referral-First hold and cold-apply to Fortress/Dream/Tier-2 roles (default: False)",
    )
    parser_batch.add_argument(
        "--respect-tiers",
        action="store_false",
        dest="ignore_tiers",
        help="Hold Fortress/Dream/Tier-2/Workday-Eightfold jobs for referral outreach (default behavior)",
    )
    parser_batch.add_argument(
        "--autopilot",
        action="store_true",
        default=False,
        help="Bounded unattended autopilot mode (records SQLite autopilot_runs, enforces referral holds, caps at <=10 jobs, reaps idle Chrome)",
    )
    parser_batch.add_argument(
        "--close-idle-chrome",
        action="store_true",
        default=False,
        help="Gracefully terminate dedicated .browser_data Chrome after batch if zero CAPTCHA tabs remain parked",
    )
    parser_batch.add_argument(
        "--pruned-count",
        type=int,
        default=0,
        help="Optional count of staging jobs pruned during autopilot triage to record in SQLite autopilot_runs",
    )

    # 15. referral-scout (Dynamic LinkedIn low-key referral contact scout)
    parser_scout = subparsers.add_parser(
        "referral-scout", help="Dynamically scout & score low-key SDET/EM referral contacts on LinkedIn via Chrome CDP"
    )
    parser_scout.add_argument(
        "--company", default="", help="Optional company name filter (defaults to all jobs in data/approved_queue/)"
    )

    # 15b. referral-sla (Inspect 48h/72h SQLite Referral SLA holds & auto-graduated cold-apply candidates)
    parser_sla = subparsers.add_parser(
        "referral-sla",
        help="Inspect live 48h/72h Referral SLA timers, active holds, and auto-graduated cold-apply roles",
    )
    parser_sla.add_argument("--company", default="", help="Optional company name filter")

    # 16. portal-sniper (Cycle 2: <24h Official Career Portal Delta Scanner for CI/CD & Local)
    parser_sniper = subparsers.add_parser(
        "portal-sniper",
        help="Cycle 2: Poll all 100+ explicit org portals & package <24h fresh SDET/QA drops into data/ci_inbox/",
    )
    parser_sniper.add_argument(
        "--hours",
        type=float,
        default=24.0,
        help="Maximum job age in hours to qualify as a fresh drop (default: 24.0)",
    )
    parser_sniper.add_argument(
        "--ci-mode",
        action="store_true",
        default=False,
        help="Run in headless CI mode (outputs data/ci_inbox/latest_ci_drops.json + latest_daily_report.md)",
    )
    parser_sniper.add_argument(
        "--auto-ingest",
        action="store_true",
        default=False,
        help="Immediately onboard discovered fresh drops into local SQLite and data/pending_queue/",
    )

    # 16b. friend-sniper (Isolated Multi-Friend 1,137-Org CI Career Portal Sniper — Zero PII)
    parser_friend = subparsers.add_parser(
        "friend-sniper",
        help="Isolated Multi-Friend 1,137-Org CI Career Portal Sniper (1 YAML per profile, zero PII)",
    )
    parser_friend.add_argument(
        "--profile",
        default="all",
        help="Profile ID from config/friend_snipers/<id>.yaml (or 'all' with --list-profiles)",
    )
    parser_friend.add_argument(
        "--profiles-dir",
        default="config/friend_snipers",
        help="Directory containing 1-file-per-profile friend sniper YAMLs",
    )
    parser_friend.add_argument(
        "--list-profiles",
        action="store_true",
        default=False,
        help="Print JSON array of enabled dry-run-verified profile IDs (for GitHub Actions matrix discovery)",
    )
    parser_friend.add_argument(
        "--hours",
        type=float,
        default=None,
        help="Optional freshness window override in hours (defaults to profile YAML setting)",
    )
    parser_friend.add_argument(
        "--output-dir",
        default="",
        help="Output directory for latest.md, daily/YYYY-MM-DD.md, latest_report.html, CSV, JSON, seen_ledger.json",
    )
    parser_friend.add_argument(
        "--max-orgs",
        type=int,
        default=None,
        help="Optional cap on orgs polled (for fast local smoke tests; omit for full 1,137-org scan)",
    )
    parser_friend.add_argument(
        "--build-index",
        action="store_true",
        default=False,
        help="Build pure-role README.md directory index across published friends/ folders",
    )
    parser_friend.add_argument(
        "--friends-root",
        default="data/friend_ci_inbox",
        help="Root directory of published per-profile folders when using --build-index",
    )
    parser_friend.add_argument(
        "--index-out",
        default="data/friend_ci_inbox/README.md",
        help="Target README.md path when using --build-index",
    )
    parser_friend.add_argument(
        "--send-email",
        action="store_true",
        default=False,
        help="Send Gmail SMTP digest using encrypted env secrets FRIEND_SMTP_USER/APP_PASSWORD/EMAIL_RECIPIENTS_JSON",
    )
    parser_friend.add_argument(
        "--force-email",
        action="store_true",
        default=False,
        help="Send email even if 0 new drops appeared in this run (uses today's cumulative drops)",
    )

    # 17. sync-ci (Cloud-to-Local CI Drop Auto-Ingestor)
    parser_syncci = subparsers.add_parser(
        "sync-ci",
        help="Onboard <24h fresh drops from data/ci_inbox/latest_ci_drops.json (or origin/ci-job-drops) into SQLite & pending_queue/",
    )
    parser_syncci.add_argument(
        "--fetch-remote",
        action="store_true",
        default=True,
        help="Fetch latest data/ci_inbox/latest_ci_drops.json from origin/ci-job-drops git branch first (default: True)",
    )
    parser_syncci.add_argument(
        "--local-only",
        action="store_false",
        dest="fetch_remote",
        help="Skip remote git fetch and sync strictly from local data/ci_inbox/latest_ci_drops.json",
    )

    # 18. org-research (Cycle 1: Explicit Organization Watchlist Auditor & Endpoint Fingerprinter)
    parser_orgres = subparsers.add_parser(
        "org-research",
        help="Cycle 1: Audit explicit organization watchlist coverage, expand from 700+ catalog, or bank an ATS URL",
    )
    parser_orgres.add_argument("--probe", default="", help="Optional company slug to probe across all ATS providers")
    parser_orgres.add_argument(
        "--expand",
        action="store_true",
        help="Probe all 700+ explicit orgs in master_org_catalog.json and expand target_companies.json",
    )
    parser_orgres.add_argument(
        "--bank-url",
        default="",
        help="Extract ATS provider & slug from a career URL and bank it into target_companies.json",
    )
    parser_orgres.add_argument("--audit", action="store_true", help="Audit live endpoint responsiveness for watchlist")
    parser_orgres.add_argument("--limit", type=int, default=15, help="Number of watchlist orgs to live-probe in audit")

    # 19. resume (Master Resume single source of truth: rxresu.me JSON -> profile, whitelist, knowledge bank)
    parser_resume = subparsers.add_parser(
        "resume",
        help="Master resume tools: 'sync' regenerates profile/whitelist/knowledge bank from the rxresu.me export",
    )
    parser_resume.add_argument(
        "action",
        choices=["sync", "check"],
        nargs="?",
        default="sync",
        help="'sync' (default) regenerates derived files; 'check' runs ATS integrity checks only (no writes)",
    )
    parser_resume.add_argument(
        "--dry-run", action="store_true", help="With 'sync': print the report without writing any files"
    )

    # 20. ats-ingest (Direct Keyless ATS Ingestion with optional --all-open backlog sweep)
    parser_ats = subparsers.add_parser(
        "ats-ingest",
        help="Poll all explicit ATS boards and stage eligible QA/SDET roles into data/pending_queue/",
    )
    parser_ats.add_argument(
        "--all-open",
        action="store_true",
        default=False,
        help="Stage ALL open unapplied QA/SDET roles regardless of posting age or prior RETAINED/seen status",
    )
    parser_ats.add_argument(
        "--max-age-days",
        type=float,
        default=3.0,
        help="Max age in days when --all-open is not set (default: 3.0)",
    )
    parser_ats.add_argument(
        "--no-ai",
        action="store_true",
        default=False,
        help="Use deterministic fast tailoring without LLM API calls",
    )
    parser_ats.add_argument(
        "--fortress-only",
        action="store_true",
        default=False,
        help="Restrict ATS polling exclusively to Top-30 Fortress GCC organizations",
    )

    # 21. health (Unified 5-System Health Scorecard & Autopilot Monitor)
    parser_health = subparsers.add_parser(
        "health",
        help="Display unified 5-system health scorecard (Owner CI, Friend CI, launchd, Autopilot, Chrome RAM & DND)",
    )
    parser_health.add_argument(
        "--json",
        action="store_true",
        default=False,
        dest="as_json",
        help="Emit raw JSON payload instead of formatted table",
    )

    # 22. autopilot-preflight (Fast <200ms pre-flight gate for scheduled Antigravity runs)
    parser_ap_pre = subparsers.add_parser(
        "autopilot-preflight",
        help="Check Interview DND, active Zoom call, launchd lock, available RAM, and queue counts before autopilot drain",
    )
    parser_ap_pre.add_argument(
        "--no-record",
        action="store_true",
        default=False,
        help="Do not write a SKIPPED heartbeat row to SQLite autopilot_runs when preflight skips",
    )
    parser_ap_pre.add_argument(
        "--min-ram-mb",
        type=float,
        default=1500.0,
        help="Minimum available macOS RAM in MB required to launch Chrome autopilot (default: 1500.0)",
    )

    # 23. autopilot-triage-dump (Prompt-injection-sanitized staging summary for unattended LLM triage)
    parser_ap_dump = subparsers.add_parser(
        "autopilot-triage-dump",
        help="Output prompt-injection-sanitized JSON summary of data/pending_queue/ for unattended triage",
    )
    parser_ap_dump.add_argument(
        "--max-chars",
        type=int,
        default=350,
        help="Maximum sanitized snippet length per job description (default: 350)",
    )

    # 24. autopilot-decide (Deterministic zero-curl approve/reject for staging jobs)
    parser_ap_dec = subparsers.add_parser(
        "autopilot-decide",
        help="Deterministically approve (compiles tailored ATS PDF) or reject staging jobs in data/pending_queue/",
    )
    parser_ap_dec.add_argument(
        "--approve",
        default="",
        help="Comma-separated pending job IDs to approve into data/approved_queue/",
    )
    parser_ap_dec.add_argument(
        "--reject",
        default="",
        help="Comma-separated pending job IDs to reject and archive into data/processed_jobs.json",
    )
    parser_ap_dec.add_argument(
        "--resume-choice",
        choices=["tailored", "standard"],
        default="tailored",
        help="Resume version for approved jobs (default: tailored)",
    )

    # 25. autopilot-watchdog (Dead-Man's-Switch check & optional alert notification)
    parser_ap_wd = subparsers.add_parser(
        "autopilot-watchdog",
        help="Check SQLite autopilot_runs freshness & heartbeats; optionally send macOS + Gmail alerts on stalls/failures",
    )
    parser_ap_wd.add_argument(
        "--notify",
        action="store_true",
        default=False,
        help="Send macOS Notification Center + EmailReporter alert when a stall/failure is detected",
    )
    parser_ap_wd.add_argument(
        "--stale-hours",
        type=float,
        default=26.0,
        help="Alert if no autopilot run occurred in this many hours while queues have work (default: 26.0)",
    )
    parser_ap_wd.add_argument(
        "--stall-minutes",
        type=float,
        default=25.0,
        help="Alert if a RUNNING autopilot job has not updated its heartbeat in this many minutes (default: 25.0)",
    )

    # 26. autopilot-dnd (Toggle persistent Interview Do-Not-Disturb mode)
    parser_ap_dnd = subparsers.add_parser(
        "autopilot-dnd",
        help="Toggle or inspect Interview Do-Not-Disturb mode (pauses unattended autopilot Chrome launches)",
    )
    dnd_grp = parser_ap_dnd.add_mutually_exclusive_group()
    dnd_grp.add_argument("--on", action="store_true", default=False, help="Enable Interview DND pause")
    dnd_grp.add_argument("--off", action="store_true", default=False, help="Disable Interview DND pause")
    dnd_grp.add_argument("--status", action="store_true", default=False, help="Show current Interview DND state")
    parser_ap_dnd.add_argument(
        "--reason",
        default="Interview / Prep focus mode",
        help="Optional reason saved alongside Interview DND state",
    )

    # 27. autopilot-audit-dump (Structured run manifest + JPEG paths for Agent multimodal vision review)
    parser_ap_audit = subparsers.add_parser(
        "autopilot-audit-dump",
        help="Output structured JSON of an autopilot run's completed/stuck jobs, DOM flags, and step JPEG paths",
    )
    parser_ap_audit.add_argument(
        "--run-id",
        default="",
        help="Specific autopilot run ID to inspect (defaults to latest recorded manifest)",
    )

    # 28. autopilot-report (Save agent vision audit + send Gmail CID HTML observability report)
    parser_ap_report = subparsers.add_parser(
        "autopilot-report",
        help="Save agent multimodal vision findings and dispatch the Gmail inline-JPEG Autopilot Audit Report",
    )
    parser_ap_report.add_argument(
        "--run-id",
        default="",
        help="Specific autopilot run ID to report (defaults to latest recorded manifest)",
    )
    parser_ap_report.add_argument(
        "--agent-audit-json",
        default="",
        help="Optional inline JSON string containing agent vision findings (`verdict`, `summary`, `findings`)",
    )
    parser_ap_report.add_argument(
        "--agent-audit-file",
        default="",
        help="Optional path to JSON file containing agent vision findings",
    )
    parser_ap_report.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Render & archive HTML + compute exact MIME size without sending SMTP email",
    )

    args = parser.parse_args()
    config = load_config(args.config)
    runner = JobSearchPipelineRunner(config)

    cmd = args.command
    if cmd in ["run", "pipeline"]:
        asyncio.run(
            runner.run_full_pipeline(
                skip_sync=args.skip_sync,
                launch_ui=args.launch_ui,
                source=args.source,
                headless=args.headless,
            )
        )
    elif cmd == "search":
        asyncio.run(runner.run_search_stage(source=args.source, headless=args.headless))
    elif cmd in ["sync", "sync-knowledge"]:
        runner.run_sync_stage()
    elif cmd == "resume":
        handle_resume(action=args.action, dry_run=getattr(args, "dry_run", False))
    elif cmd in ["filter", "filterjobs"]:
        runner.run_filter_stage()
    elif cmd == "dashboard":
        runner.run_dashboard_stage()
    elif cmd == "apply":
        asyncio.run(handle_apply(config, dry_run=args.dry_run))
    elif cmd == "login":
        asyncio.run(handle_login(config))
    elif cmd == "lint":
        handle_lint()
    elif cmd == "autofill":
        handle_autofill_audit()
    elif cmd == "test":
        handle_test(tier=args.tier, live=args.live)
    elif cmd == "session":
        handle_session(action=args.action, output=getattr(args, "output", None))
    elif cmd == "posts":
        handle_posts(
            action=args.action,
            date_filter=getattr(args, "date_filter", "past-24h"),
            limit=getattr(args, "limit", 15),
            headless=getattr(args, "headless", True),
        )
    elif cmd in ("form-batch", "bulk-apply"):
        default_act = "bulk" if (cmd == "bulk-apply" and args.action == "inspect") else args.action
        asyncio.run(
            _run_form_batch_async(
                action=default_act,
                job_id=getattr(args, "job_id", ""),
                url=getattr(args, "url", ""),
                resume_path=getattr(args, "resume", ""),
                actions_json=getattr(args, "actions", "{}"),
                batch_size=getattr(args, "batch_size", 5),
                ignore_tiers=getattr(args, "ignore_tiers", False),
                resume_tabs=getattr(args, "resume_tabs", False),
                org_filter=getattr(args, "org", ""),
                autopilot=getattr(args, "autopilot", False),
                close_idle_chrome=getattr(args, "close_idle_chrome", False),
                pruned_count=getattr(args, "pruned_count", 0),
            )
        )
    elif cmd == "referral-scout":
        asyncio.run(
            _run_referral_scout_async(
                company_filter=getattr(args, "company", ""),
            )
        )
    elif cmd == "referral-sla":
        from src.storage.database import ApplicationDatabase

        summary = ApplicationDatabase().get_referral_sla_summary(company_filter=getattr(args, "company", ""))
        print("\n" + "=" * 76)
        print("  🤝 REFERRAL-FIRST AUTO-SLA STATUS (48h ELITE / 72h FORTRESS)")
        print("=" * 76)
        print(
            f"  • Queued High-ROI Roles : {len(summary['queued_high_roi'])} "
            f"(Holding: {summary['holding_count']} | Auto-Released: {summary['auto_released_count']} | "
            f"Referred: {summary['already_referred_count']})"
        )
        for item in summary["queued_high_roi"]:
            icon = "🔓" if item["sla_expired"] else ("✅" if item["state"] == "ALREADY_REFERRED" else "⏳")
            print(
                f"    {icon} [{item['queue'].upper()}] {item['company']} — {item['title']} "
                f"| {item['state']} ({item['reason']})"
            )
        print(f"\n  • Active Outreach Orgs (SQLite): {len(summary['active_outreach_orgs'])}")
        for org in summary["active_outreach_orgs"][:15]:
            icon = "🔓" if org["sla_expired"] else ("✅" if org["state"] == "ALREADY_REFERRED" else "⏳")
            print(
                f"    {icon} {org['company']} ({org['contacts_count']} contact(s), "
                f"referred={org['referred_count']}) | {org['state']} — {org['reason']}"
            )
        print("=" * 76 + "\n")
    elif cmd == "portal-sniper":
        from src.ingestion.ci_sync import CISyncIngestor
        from src.ingestion.portal_sniper import PortalSniperEngine

        sniper = PortalSniperEngine(max_age_hours=getattr(args, "hours", 24.0))
        bundle = asyncio.run(sniper.execute_scan())
        print("\n" + "=" * 70)
        print("  🎯 PORTAL SNIPER (<24H FRESH DROPS) SCAN SUMMARY")
        print("=" * 70)
        print(f"  • Explicit Orgs Polled    : {bundle['total_orgs_polled']}")
        print(f"  • Total SDET/QA Matches   : {bundle['total_sdet_matches_scanned']}")
        print(f"  • Verified Fresh Drops    : {bundle['fresh_drops_count']} (<= {bundle['max_age_hours']}h)")
        print(f"  • Filtered (Already Seen) : {bundle['skipped_already_seen']}")
        print(f"  • Filtered (Older Window) : {bundle['skipped_older_than_window']}")
        print(f"  • Output JSON             : {sniper.drops_path}")
        print(f"  • Output Markdown Report  : {sniper.report_path}")
        print("=" * 70 + "\n")
        if getattr(args, "auto_ingest", False):
            ing = CISyncIngestor(use_ai=runner.use_ai).sync_latest_drops(fetch_remote=False, enforce_tier_gate=True)
            print(f"📥 Auto-Ingested {ing['ingested_count']} fresh drop(s) into local pending_queue/ & SQLite!")
    elif cmd == "friend-sniper":
        from src.ingestion.friend_sniper import (
            FriendEmailDigestSender,
            FriendPortalSniperEngine,
            build_friend_index_readme,
            discover_friend_profiles,
        )

        if getattr(args, "build_index", False):
            build_friend_index_readme(
                friends_root=getattr(args, "friends_root", "data/friend_ci_inbox"),
                index_out=getattr(args, "index_out", "data/friend_ci_inbox/README.md"),
            )
            print(f"✅ Built friend sniper index: {getattr(args, 'index_out', 'data/friend_ci_inbox/README.md')}")
        else:
            profiles_dir = getattr(args, "profiles_dir", "config/friend_snipers")
            requested = str(getattr(args, "profile", "all") or "all").strip()
            all_profiles = discover_friend_profiles(profiles_dir)
            if getattr(args, "list_profiles", False):
                if requested and requested.lower() != "all":
                    selected_ids = [p.profile_id for p in all_profiles if p.profile_id == requested]
                    if not selected_ids:
                        raise SystemExit(f"Friend profile '{requested}' not found or disabled in {profiles_dir}")
                else:
                    selected_ids = [p.profile_id for p in all_profiles]
                print(json.dumps(selected_ids))
            else:
                target_profiles = (
                    all_profiles
                    if requested.lower() == "all"
                    else [p for p in all_profiles if p.profile_id == requested]
                )
                if not target_profiles:
                    raise SystemExit(f"No enabled dry-run-verified friend profile matched '{requested}'.")
                for prof in target_profiles:
                    out_dir_arg = str(getattr(args, "output_dir", "") or "").strip()
                    out_dir = out_dir_arg if (out_dir_arg and len(target_profiles) == 1) else None
                    engine = FriendPortalSniperEngine(
                        profile=prof,
                        output_dir=out_dir,
                        max_age_hours=getattr(args, "hours", None),
                    )
                    bundle = asyncio.run(engine.execute_scan(max_orgs=getattr(args, "max_orgs", None)))
                    print("\n" + "=" * 72)
                    print(f"  🎯 FRIEND SNIPER REPORT — {prof.profile_id}")
                    print("=" * 72)
                    print(f"  • Boards Polled         : {bundle['total_orgs_polled']} ({bundle['company_scope']})")
                    print(f"  • Total Open Matches    : {bundle['total_open_matches']}")
                    print(f"  • New Drops (<={int(bundle['max_age_hours'])}h)     : {bundle['fresh_drops_count']}")
                    print(f"  • Today Cumulative      : {bundle['daily_cumulative_count']}")
                    print(f"  • Recent Window (<=7d)  : {bundle['recent_window_count']}")
                    print(f"  • Shareable Markdown    : {engine.latest_md_path}")
                    print(f"  • Shareable HTML        : {engine.latest_html_path}")
                    print(f"  • Shareable CSV         : {engine.drops_csv_path}")
                    if getattr(args, "send_email", False) or getattr(args, "force_email", False):
                        try:
                            from dotenv import load_dotenv

                            load_dotenv(override=False)
                        except Exception:
                            pass
                        mail_res = FriendEmailDigestSender().send_digest(
                            profile=prof,
                            bundle=bundle,
                            csv_path=engine.drops_csv_path,
                            force_send=getattr(args, "force_email", False),
                        )
                        print(
                            f"  • Email Digest          : sent={mail_res['sent']} "
                            f"(reason={mail_res['reason']}, recipients={mail_res['recipients_count']}, "
                            f"drops={mail_res['drops_included']})"
                        )
                    print("=" * 72 + "\n")
    elif cmd == "sync-ci":
        from src.ingestion.ci_sync import CISyncIngestor

        ing = CISyncIngestor(use_ai=False).sync_latest_drops(
            fetch_remote=getattr(args, "fetch_remote", False), enforce_tier_gate=True
        )
        print("\n" + "=" * 65)
        print("  📥 CLOUD-TO-LOCAL CI DROP SYNC SUMMARY")
        print("=" * 65)
        print(f"  • Remote Branch Pulled : {ing.get('pulled_remote')}")
        print(f"  • New Jobs Ingested    : {ing.get('ingested_count')}")
        print(f"  • Duplicates Skipped   : {ing.get('skipped_duplicates')}")
        if ing.get("ingested_job_ids"):
            for jid in ing["ingested_job_ids"][:15]:
                print(f"    + {jid}")
        print("=" * 65 + "\n")
    elif cmd == "org-research":
        from src.ingestion.org_researcher import OrgResearcher

        researcher = OrgResearcher()
        probe_slug = getattr(args, "probe", "").strip()
        bank_url = getattr(args, "bank_url", "").strip()
        if probe_slug:
            res = asyncio.run(researcher.probe_company_slug(probe_slug, probe_slug))
            print(json.dumps(res, indent=2))
        elif bank_url:
            banked = researcher.extract_and_bank_ats_url(bank_url, save=True)
            print(json.dumps(banked.model_dump(exclude_none=True) if banked else {"status": "unrecognized"}, indent=2))
        elif getattr(args, "expand", False):
            exp_res = asyncio.run(researcher.expand_watchlist_from_catalog(max_concurrency=35, save=True))
            print("\n" + "=" * 68)
            print("  🚀 MASTER CATALOG EXPANSION SUMMARY (Cycle 1)")
            print("=" * 68)
            print(f"  • Master Catalog Size   : {exp_res['catalog_size']}")
            print(f"  • Candidates Probed     : {exp_res['probed_count']}")
            print(f"  • Newly Verified Boards : {exp_res['newly_verified_count']}")
            print(f"  • Total Active Watchlist: {exp_res['total_watchlist_count']}")
            print("=" * 68 + "\n")
        elif getattr(args, "audit", False):
            audit_res = asyncio.run(researcher.audit_watchlist_health(limit=getattr(args, "limit", 15)))
            print(json.dumps(audit_res, indent=2))
        else:
            summary = researcher.get_watchlist_Breakdown()
            print("\n" + "=" * 65)
            print("  🔭 EXPLICIT ORGANIZATION WATCHLIST BREAKDOWN (Cycle 1)")
            print("=" * 65)
            print(f"  • Master Catalog Size : {summary['master_catalog_size']}")
            print(f"  • Verified Active Orgs: {summary['total_companies']}")
            print(f"  • Dream Organizations : {summary['dream_orgs']}")
            print("  • Adapter Distribution:")
            for prov, cnt in sorted(summary["by_provider"].items(), key=lambda x: x[1], reverse=True):
                print(f"    - {prov:18s}: {cnt}")
            print("=" * 65 + "\n")
    elif cmd == "daily":
        if args.action == "audit":
            handle_daily_audit(limit=args.limit)
        elif args.action == "diagnose":
            handle_daily_diagnose()
        else:
            handle_daily(
                config,
                headless=args.headless,
                send_email=args.send_email,
                skip_tests=args.skip_tests,
                launch_dashboard=args.launch_dashboard,
            )
    elif cmd == "ats-ingest":
        from src.ingestion.ats_discovery import ATSDiscoveryCoordinator

        all_open = bool(getattr(args, "all_open", False))
        fortress_only = bool(getattr(args, "fortress_only", False))
        age_limit = None if all_open else float(getattr(args, "max_age_days", 3.0))
        use_ai = False if getattr(args, "no_ai", False) else runner.use_ai
        coord = ATSDiscoveryCoordinator(use_ai=use_ai)
        listings = asyncio.run(
            coord.ingest_all_sources(
                filter_sdet=True,
                max_age_days=age_limit,
                fortress_only=fortress_only,
            )
        )
        saved = coord.save_listings_to_queue(listings, tailor=True, include_all_open=all_open)
        print(f"🎯 ATS Ingest Complete: {len(saved)} open QA/SDET job(s) staged into data/pending_queue/!")
    elif cmd == "health":
        from src.notifier.system_health import collect_system_health

        report = collect_system_health()
        if getattr(args, "as_json", False):
            print(json.dumps(report, indent=2))
        else:
            icons = {"HEALTHY": "🟢", "WARN": "🟡", "ALERT": "🔴"}
            ov = report["overall_status"]
            print("\n" + "=" * 78)
            print(
                f"  {icons.get(ov, '⚪')} UNIFIED 5-SYSTEM HEALTH MONITOR "
                f"({report['healthy_count']}/{report['total_subsystems']} Healthy · Overall: {ov})"
            )
            print("=" * 78)
            for sub in report["subsystems"]:
                ic = icons.get(sub["status"], "⚪")
                print(f"  {ic} [{sub['status']:7s}] {sub['name']:36s} | {sub['detail']}")
            ap = report["autopilot"]
            td = ap.get("today") or {}
            yd = ap.get("yesterday") or {}
            print("-" * 78)
            print(
                f"  📦 Queues     : Staging={report['queues']['pending']} | Ready to Apply={report['queues']['approved']}"
            )
            print(
                f"  🤖 Today      : Runs={td.get('runs', 0)} | Applied={td.get('applied', 0)} "
                f"(DB Verified={td.get('verified_db_applied', 0)}) | Pruned={td.get('pruned', 0)} | "
                f"Referral-Held={td.get('referral_held', 0)} | CAPTCHA-Parked={td.get('captcha_parked', 0)}"
            )
            print(
                f"  📅 Yesterday  : Runs={yd.get('runs', 0)} | Applied={yd.get('applied', 0)} "
                f"(DB Verified={yd.get('verified_db_applied', 0)}) | Pruned={yd.get('pruned', 0)} | "
                f"Referral-Held={yd.get('referral_held', 0)} | CAPTCHA-Parked={yd.get('captcha_parked', 0)}"
            )
            parked = ap.get("parked_items") or []
            if parked:
                print(f"  ⚠️ Parked CAPTCHA/HITL Items ({len(parked)}):")
                for p_item in parked[:8]:
                    print(
                        f"     • {p_item.get('company', 'Unknown')} — {p_item.get('title', '')} "
                        f"({p_item.get('reason', 'CAPTCHA')}) -> {p_item.get('url', '')}"
                    )
            print("=" * 78 + "\n")
    elif cmd == "autopilot-preflight":
        from src.notifier.system_health import run_autopilot_preflight

        res = run_autopilot_preflight(
            record_skip=not getattr(args, "no_record", False),
            min_ram_mb=float(getattr(args, "min_ram_mb", 1500.0)),
        )
        print(json.dumps(res, indent=2))
    elif cmd == "autopilot-triage-dump":
        from src.notifier.system_health import build_sanitized_staging_summary

        items = build_sanitized_staging_summary(max_chars=int(getattr(args, "max_chars", 350)))
        print(json.dumps({"pending_count": len(items), "jobs": items}, indent=2))
    elif cmd == "autopilot-decide":
        import datetime as _dt
        import re as _re
        import tempfile as _tf
        from pathlib import Path as _Path

        from src.ui.app import approve_job as _approve_job_fn

        safe_id_re = _re.compile(r"^[A-Za-z0-9_.-]+$")
        approve_ids = [x.strip() for x in str(getattr(args, "approve", "") or "").split(",") if x.strip()]
        reject_ids = [x.strip() for x in str(getattr(args, "reject", "") or "").split(",") if x.strip()]
        resume_choice = getattr(args, "resume_choice", "tailored")

        async def _execute_decisions() -> dict[str, Any]:
            approved_ok: list[str] = []
            rejected_ok: list[str] = []
            errors: list[dict[str, str]] = []
            pending_root = _Path("data/pending_queue")

            for jid in approve_ids:
                if not safe_id_re.match(jid):
                    errors.append({"job_id": jid, "action": "approve", "error": "invalid_job_id"})
                    continue
                pf = pending_root / f"{jid}.json"
                if not pf.exists():
                    errors.append({"job_id": jid, "action": "approve", "error": "not_in_pending_queue"})
                    continue
                try:
                    await _approve_job_fn(jid, {"resume_choice": resume_choice})
                    approved_ok.append(jid)
                except Exception as err:
                    errors.append({"job_id": jid, "action": "approve", "error": str(err)})

            if reject_ids:
                proc_path = _Path("data/processed_jobs.json")
                proc_data: dict[str, Any] = {}
                if proc_path.exists():
                    try:
                        loaded = json.loads(proc_path.read_text(encoding="utf-8"))
                        if isinstance(loaded, dict):
                            proc_data = loaded
                    except Exception:
                        proc_data = {}
                now_iso = _dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"
                for jid in reject_ids:
                    if not safe_id_re.match(jid):
                        errors.append({"job_id": jid, "action": "reject", "error": "invalid_job_id"})
                        continue
                    pf = pending_root / f"{jid}.json"
                    if pf.exists():
                        pf.unlink()
                    proc_data[jid] = {
                        "status": "REJECTED",
                        "reason": "autopilot_triage_pruned",
                        "updated_at": now_iso,
                    }
                    rejected_ok.append(jid)
                proc_path.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp_p = _tf.mkstemp(prefix=".proc_", suffix=".tmp", dir=str(proc_path.parent))
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as fp:
                        json.dump(proc_data, fp, indent=2)
                        fp.flush()
                        os.fsync(fp.fileno())
                    os.replace(tmp_p, proc_path)
                except Exception:
                    if os.path.exists(tmp_p):
                        os.unlink(tmp_p)
                    raise

            return {
                "status": "success",
                "approved": approved_ok,
                "rejected": rejected_ok,
                "errors": errors,
            }

        print(json.dumps(asyncio.run(_execute_decisions()), indent=2))
    elif cmd == "autopilot-watchdog":
        from src.notifier.system_health import run_autopilot_watchdog

        wd = run_autopilot_watchdog(
            notify=bool(getattr(args, "notify", False)),
            stale_after_hours=float(getattr(args, "stale_hours", 26.0)),
            stall_minutes=float(getattr(args, "stall_minutes", 25.0)),
        )
        print(json.dumps(wd, indent=2))
    elif cmd == "autopilot-dnd":
        from src.notifier.system_health import get_interview_dnd_state, set_interview_dnd_state

        if getattr(args, "on", False):
            st = set_interview_dnd_state(True, reason=getattr(args, "reason", "Interview / Prep focus mode"))
        elif getattr(args, "off", False):
            st = set_interview_dnd_state(False)
        else:
            st = get_interview_dnd_state()
        print(json.dumps(st, indent=2))
    elif cmd == "autopilot-audit-dump":
        from src.observability import build_agent_audit_dump

        rid = str(getattr(args, "run_id", "") or "").strip() or None
        print(json.dumps(build_agent_audit_dump(run_id=rid), indent=2))
    elif cmd == "autopilot-report":
        from pathlib import Path as _Path

        from src.observability import get_latest_run_id, save_agent_audit, send_autopilot_audit_report

        rid = str(getattr(args, "run_id", "") or "").strip() or get_latest_run_id()
        if not rid:
            print(json.dumps({"ok": False, "reason": "no_run_manifest_found"}, indent=2))
            return

        audit_raw = str(getattr(args, "agent_audit_json", "") or "").strip()
        audit_file = str(getattr(args, "agent_audit_file", "") or "").strip()
        parsed_audit = None
        if audit_file and _Path(audit_file).exists():
            parsed_audit = json.loads(_Path(audit_file).read_text(encoding="utf-8"))
        elif audit_raw:
            parsed_audit = json.loads(audit_raw)
        if isinstance(parsed_audit, dict):
            save_agent_audit(rid, parsed_audit)

        res = send_autopilot_audit_report(run_id=rid, dry_run=bool(getattr(args, "dry_run", False)))
        print(json.dumps(res, indent=2))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
