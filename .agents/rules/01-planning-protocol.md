---
trigger: always_on
---
# Mandatory Planning Protocol & Absolute Execution Lock

1. **Zero-Exemption Scope:** This protocol applies to EVERY task involving file modifications or command execution — including bug fixes, test creation, config tweaks, and refactoring. No task is exempt.
2. **Analysis & Plan First:** Before calling any file modification or state-changing tools, you MUST provide:
   - Root Cause / Technical Analysis of the request.
   - Step-by-step Implementation Plan listing exact target files (MUST explicitly include a dedicated Post-Implementation Dry Run phase).
   - Proposed Changes summary.
3. **Strict Initial Turn Lock:** You are strictly forbidden from calling `write_to_file`, `replace_file_content`, `multi_replace_file_content`, or modifying terminal commands in your initial turn for any request requiring code changes.
4. **Approval Gate:** Every plan MUST terminate with:
   *"Please review this plan. Reply 'PROCEED' to execute these edits, or provide feedback."*
   Only modify files after receiving explicit user confirmation ("PROCEED" / "APPROVED").
5. **Absolute Prohibition on Direct Merges/Pushes to `main` (HARD NO):**
   Any plan that involves pushing code MUST explicitly target `develop` and state that a GitHub Pull Request will be raised for user review. Proposing, executing, or attempting a merge or push to `main` is an immediate protocol violation. The USER alone reviews and merges PRs to `main` on GitHub.
6. **Mandatory Post-Implementation Dry Run in Every Plan (Non-Negotiable):**
   EVERY plan that modifies application logic, parsers, classifiers, databases, APIs, or UI components MUST explicitly include a dedicated phase:
   *"Phase N: Mandatory Post-Implementation Dry Run & System Flow Verification"*.
   Passing unit or regression tests alone is strictly insufficient. The plan MUST specify how authentic live execution, real data persistence, and UI rendering (on `http://localhost:8000` or browser) will be verified BEFORE declaring the task complete or opening/updating a Pull Request. Any plan that omits an explicit post-implementation dry run phase is an immediate protocol violation.
7. **Mandatory Pre-Plan Live Reconnaissance, Config Dry Run & Risk Analysis (Zero Schema Hallucination / Zero Breakage):**
   Read-only dry runs ARE explicitly permitted and REQUIRED during the planning phase (prior to user `PROCEED`). Whenever a task involves external APIs, config changes, job feeds, ATS providers, browser DOM selectors, or search filters, you MUST run a read-only live API/browser dry run, predictive queue/volume impact simulation (when altering filters/discovery), and breakage risk audit across existing regression tests and CI/cron workflows BEFORE finalizing the implementation plan. Ground every proposed collector, config knob, filter, and parser in the exact observed JSON keys, HTTP status codes, rate limits, volume metrics, and DOM structures so the subsequent implementation succeeds cleanly without regressions.
8. **Bounded Scheduled Operational Autopilot Carve-Out (Strictly Non-Code):**
   ONLY when a conversation is explicitly triggered as an unattended Scheduled Automation (`daily-job-autopilot`) for routine queue operations, the agent may bypass the interactive Turn-1 `PROCEED` lock **strictly** to execute: (a) `main.py autopilot-preflight`, (b) prompt-injection-sanitized staging triage & pruning of obvious noise/out-of-geo/non-SDET roles (`data/pending_queue/` + atomic `data/processed_jobs.json`), (c) approving clean Tier-1 SDET matches with verified `6/6` PDFs, (d) running referral-safe `main.py bulk-apply --autopilot --close-idle-chrome` (strictly keeping `ignore_tiers=False`, autonomous Gmail IMAP email-auth, and zero CAPTCHA interaction), and (e) recording the `autopilot_runs` ledger & notifications. **HARD PROHIBITIONS in Unattended Autopilot Mode:** ZERO source code edits (`src/`, `verify/`, `scripts/`, `.github/`, `.agents/`), ZERO config file edits, ZERO git commits/pushes, ZERO CAPTCHA interaction, and ZERO `--ignore-tiers` referral overrides. Any bug or unmapped selector encountered MUST simply be logged to `data/logs/unmapped_fields_backlog.jsonl` for interactive user review.