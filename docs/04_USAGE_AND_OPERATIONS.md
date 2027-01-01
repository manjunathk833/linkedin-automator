# Operations & Usage Manual

This manual provides the complete operational reference for running, configuring, and maintaining the platform.

---

## 1. System Setup & Prerequisites

* **Operating System:** macOS (Apple Silicon recommended) or Linux (auto-headless fallback supported in CI).
* **Python Runtime:** Python 3.9+ virtual environment (`./venv/bin/python`).
* **Browser:** System Google Chrome (`/Applications/Google Chrome.app`), managed automatically via CDP Port `9222` reuse ([`src/browser/cdp_stealth.py`](file:///Users/yeshwinmanjunath/development/linkedinjobsearchautomation/src/browser/cdp_stealth.py)).
* **AI Engine:** Free-tier Google Gemini API Key in `.env` (`GEMINI_API_KEY="..."`) + optional local Ollama (`qwen2.5:7b`).

---

## 2. Primary CLI Command Reference (`main.py`)

| Subcommand | Description | Key Flags / Options |
| :--- | :--- | :--- |
| `python main.py daily` | Runs the comprehensive automated morning workflow: regression gate $\rightarrow$ notes sync $\rightarrow$ 3-track discovery $\rightarrow$ Naukri Resdex touch $\rightarrow$ HTML executive briefing $\rightarrow$ Command Center readiness. | `run` (default)<br/>`audit`: Recent run telemetry.<br/>`diagnose`: Full health check.<br/>`--headless`, `--skip-tests`, `--no-email` |
| `python main.py form-batch` | Runs the 2-Phase `UniversalBatchFormFiller` engine on an active ATS tab or approved job. | `inspect --job-id <id>`: Phase A batch fill + read-back verification + outputs `unmapped_fields` JSON.<br/>`apply --job-id <id> --actions '<json>'`: Phase B 1-turn custom fill + auto-learning. |
| `python main.py referral-scout` | Dynamically scouts verified current employees on LinkedIn over CDP port 9222 and ranks them with `score_referral_candidate`. | `--job-id <id>`: Scout a specific role.<br/>`--limit <n>`: Max leads per company. |
| `python main.py autofill` | Audits ATS autofill events, Phase A benchmark latencies, unmapped field backlogs, and Learning Vault rules. | `--audit`: Prints aggregated telemetry report. |
| `python main.py posts` | Discovers and manages Track 3 LinkedIn social hiring posts from EMs, QA Leads, and recruiters. | `discover`, `list`, `stats`, `--headless` |
| `python main.py search` | Runs unified discovery across Track 1 (Direct ATS: Greenhouse, Lever, Ashby, Workday, Oracle Cloud HCM, Atlassian, TalentBrew), Track 2 (LinkedIn Multi-Channel + `<24h` Sniper), and Track 3 (`<24h`/`<72h` Hiring Posts). | `--source [all|ats|linkedin|sniper|portals|posts]`, `--headless`, `--max-jobs` |
| `python main.py ats-ingest` | Directly polls keyless ATS boards and stages eligible QA/SDET roles into `data/pending_queue/`. | `--fortress-only` (Top-30 Fortress GCCs only), `--all-open`, `--max-age-days <n>`, `--no-ai` |
| `python main.py dashboard` | Launches the 4-Tab FastAPI Command Center at `http://127.0.0.1:8000`. | `--host 127.0.0.1`, `--port 8000` |
| `python main.py resume` | Validates `Manjunath_HK_Master_Resume.json` and deterministically syncs `resume_profile.json`, `allowed_tools_whitelist.json`, and `master_knowledge_bank.json`. | `sync` (default), `check`, `--dry-run` |
| `python main.py sync` | Translates plain-English notes in `data/candidate_notes.md` into employer-scoped STAR achievements in `data/master_knowledge_bank.json` (skipping `Learning Roadmap` sections). | None |
| `python main.py session` | Inspects or exports portable Playwright authentication cookies (`storage_state.json`). | `status`, `export` |
| `python main.py test` | Executes the Standardized Multi-Tier Regression Suite (88 Tier 1 Core gates). | `--tier [core|autofill|all]`, `--live` |
| `python main.py autopilot-audit-dump` | Outputs structured JSON of the latest autopilot run's completed/stuck jobs, deterministic bad-fill flags, and per-page JPEG paths for Agent multimodal vision review. | `--run-id <id>` |
| `python main.py autopilot-report` | Saves Agent multimodal vision audit findings and dispatches the Gmail inline-CID HTML observability digest (hard `15 MB` MIME ceiling + local HTML archive). | `--run-id <id>`, `--agent-audit-json '<json>'`, `--agent-audit-file <path>`, `--dry-run` |
| `python main.py autopilot-dnd` | Toggles or inspects persistent Interview Do-Not-Disturb mode (silences both `launchd` Chrome popups and Antigravity Autopilot). | `--on`, `--off`, `--status`, `--reason "..."` |
| `python main.py lint` | Runs Ruff auto-fix linter and formatter across all 235+ Python files in `<1s`. | None |

---

## 3. Configuration Reference

### `config.yaml` (Discovery, Sniper Windows & Rate Pacer)
```yaml
search_profiles:
  - keywords: '"Senior SDET" OR "Sr. SDET" OR "Lead QA" OR "Staff SDET" OR "SDET II"'
    location: "Bengaluru, Karnataka, India"
    distance: 25
    time_posted: "past_week" # Supports Sniper filters: past_1h, past_3h, past_6h, past_24h, past_week
    sort_by: "relevance"     # Options: relevance | date
    easy_apply_only: false
    recommendation_collections: ["recommended", "top-applicant", "still-hiring"]

llm:
  provider: "hybrid"
  primary_model: "models/gemini-flash-lite-latest"
  temperature: 0.0

safety_governor:
  daily_limit: 200
```

### `data/profile/allowed_tools_whitelist.json` (Evidence-Gated Whitelist & Learning Roadmap)
Generated deterministically via `python main.py resume sync` from `Manjunath_HK_Master_Resume.json`:
```json
{
  "allowed_tools": [
    "java", "python", "javascript", "sql",
    "selenium", "playwright", "appium", "rest assured", "ekam",
    "docker", "kubernetes", "k8s", "kafka", "dynatrace", "kibana",
    "testng", "pytest", "cucumber", "bdd", "jenkins", "harness", "teamcity", "github actions", "git"
  ],
  "learning_roadmap": [
    "typescript", "wiremock", "pact", "deepeval", "ragas", "promptfoo", "garak", "pyrit", "langsmith", "langfuse"
  ],
  "disallowed_hallucinations": [
    "cypress", "golang", "go", "rust", "ruby", "c#", ".net", "tosca", "katalon", "webdriverio"
  ]
}
```
*(Note: Each tool in `allowed_tools` is mapped in `tool_evidence` to the exact employer or project boundaries where the master resume evidences it. Tools in `learning_roadmap` are blocked everywhere until added to `Manjunath_HK_Master_Resume.json` with an experience/project bullet and synced via `python main.py resume sync`).*

---

## 4. Operational Playbooks

### Playbook A: High-Speed Batch Application Run (`/apply` — Referral-First Default)
1. Open `http://localhost:8000` (`Tab 1: 📋 Staging Review`) and click **Approve** on desired roles.
2. In Antigravity chat, type **`/apply`** (or run `./venv/bin/python main.py bulk-apply --batch-size 15`).
3. **Mandatory Referral-First Gate (Default Enforced):** `BulkApplyFastTrackEngine` defaults to `ignore_tiers=False`, automatically **holding** Fortress Top-30, Dream Enterprises (`is_dream_org: true`), `TIER_2_REFERRAL_SLA`, and major Workday/Eightfold portals instead of cold-applying. Non-referral roles are applied first via CDP Port `9222`, verified (`HTTP 412` gate + screenshot), and synced to SQLite.
4. **End-of-Run Flagging & On-Demand Referral Research:** Every held organization is surfaced in `referral_held_jobs` at the end of the sweep. Once you select which flagged orgs to pursue, run `./venv/bin/python main.py referral-scout --company "<Company>"` (or instruct the agent) to research 3–5 peer/alumni referral contacts (strictly rejecting `>3,000`-follower influencers and `"Ex-<Company>"` former employees) and draft `<300`-char outreach notes. Pass `--ignore-tiers` only when explicitly overriding a referral hold.

### Playbook B: Continuous Improvement Telemetry Audit
After a batch application session, review performance metrics and promote any recurring custom questions:
```bash
./venv/bin/python main.py autofill --audit
```

---

## 5. Troubleshooting & FAQ

* **Issue: Browser Profile Collision (`Opening in existing browser session`)**
  * *How it is handled automatically:* Do **not** run `pkill -f "Google Chrome"` (which would close your personal browser). `src/browser/cdp_stealth.py` automatically detects active Chrome on CDP Port `9222` and attaches via `connect_over_cdp`. If `.browser_data/` has a stale lock from a killed process, remove `.browser_data/Singleton*` locks while keeping Chrome open.
* **Issue: `HTTP 412 Precondition Failed` when marking a job applied**
  * *Explanation:* `SubmissionVerifier` blocked a premature `mark-applied` call because no `SUBMISSION_CONFIRMED` event or confirmation screenshot was found in `data/logs/screenshots/`. Complete the submission in Chrome first (or pass `?force=true` for manual human overrides).
