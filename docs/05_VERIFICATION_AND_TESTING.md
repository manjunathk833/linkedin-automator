# Verification Suite & Testing Standards

Per Workspace Rule #2 and Rule #8, every browser interaction, DOM selector, LLM translation, data schema, and API endpoint must be verified via an executable script in `verify/` and pass the Standardized Multi-Tier Regression Runner (`100%` pass rate required before any commit or PR).

---

## 1. Standardized Multi-Tier Regression Runner (`verify/run_regressions.py`)

Execute the standardized test suite via `main.py`:

```bash
# Run Tier 1 Core Regression Suite (88 self-contained tests in ~30s — Mandatory before every commit/PR):
./venv/bin/python main.py test --tier core

# Run Tier 2 Playwright Autofill Simulation Suite (18 vendor form simulation gates):
./venv/bin/python main.py test --tier autofill

# Run All Tiers (Core + Autofill):
./venv/bin/python main.py test --tier all

# Run Ruff Linter & Formatter (0 errors required across 174+ files):
./venv/bin/python main.py lint
```

* **CI/CD Portability:** When `data/profile/candidate_master_data.json` is absent (e.g., on GitHub Actions Ubuntu runners where candidate PII is gitignored), `verify/synthetic_mock_fixtures.py` automatically deploys deterministic mock fixtures, and `src/browser/cdp_stealth.py` auto-switches to headless mode when `$DISPLAY` is unset.

---

## 2. Master Verification Gate Catalog (Gates 01 to 129)

### Gates 01–62: Foundation, Ingestion, Grounding, Vendor Schemas & Queue Governance
| Gate | Script Path | Subsystem Verified | Status |
| :---: | :--- | :--- | :---: |
| **01–06** | `verify/01` to `06_audit_resume_accuracy.py` | Playwright launch, `ResumeProfile` Pydantic schema, FastAPI approval gate, CDP connect, PDF engine, and canonical resume accuracy | **PASSED** |
| **07–21** | `verify/07` to `21_test_description_and_diff.py` | Multi-step Easy Apply, Boolean query optimization, 4-channel scraper, pagination guards, status sync, and visual diff badging | **PASSED** |
| **23–33** | `verify/23` to `33_test_resume_and_knowledge_regeneration.py` | STAR notes translation, deterministic fabrication detector, local Ollama client, keyless Greenhouse/Lever/Ashby ingestion, Typst PDF compiler, and SQLite governor | **PASSED** |
| **34–45** | `verify/34` to `45_test_staging_job_metadata_enrichment.py` | Dashboard data flow, type coercion, live queue status, inline PDF preview, static cache busting, multi-tab popup switching, standardized vendor schemas, 200/day governor, React-Select comboboxes, and `Manjunath_HK_*` PDF naming | **PASSED** |
| **46–54** | `verify/46` to `54_test_pdf_inline_preview_headers.py` | Okta, Databricks, and Coinbase custom Greenhouse schemas, LinkedIn External ATS pivot, Gemini rate pacer & 60s cooldown circuit-breaker, cross-company boundary isolation, zero-contamination queue audit, and side-by-side PDF comparison | **PASSED** |
| **55–62** | `verify/55` to `62_test_user_driven_applied_and_approved_purge.py` | Oracle Cloud HCM, Workday Standard & BEM DOM precision, `AutofillLogger` & Learning Vault (`autofill_learning_vault.json`), manual takeover cheat-sheet, SQLite indexing, and user-driven applied queue auto-purge | **PASSED** |

### Gates 63–129: Career Transition Sprints, Social Posts, Self-Healing, CDP Reuse, Tier-1 Sniper & Autopilot Monitoring
| Gate | Script Path | Subsystem Verified | Status |
| :---: | :--- | :--- | :---: |
| **63** | `verify/63_test_unified_job_search.py` | Unified search coordinator pooling Direct ATS + LinkedIn channels with cross-source deduplication | **PASSED** |
| **64** | `verify/64_test_source_badge_accuracy.py` | Accurate source badge resolution (`Greenhouse`, `Lever`, `Ashby`, `Workday`, `LinkedIn`) in UI | **PASSED** |
| **65** | `verify/65_test_sprint1_stack_and_inbound.py` | Modern SDET tool whitelist (`Playwright`, `TypeScript`, `Docker`, `K8s`, `Kafka`, `Pact`, `WireMock`), `Technical Projects` boundary isolation, and Naukri pinger | **PASSED** |
| **66** | `verify/66_test_sprint2_workday_cxs_and_dream_orgs.py` | Keyless Workday CXS REST collector, 56-company registry (45 Dream Orgs), and SQLite `tracked_requisitions` SHA-256 change detection | **PASSED** |
| **67** | `verify/67_test_sprint2_enhanced_filtering_and_workday.py` | Centralized `is_sdet_title` and `is_india_or_remote_location` filters + multi-term Workday India search | **PASSED** |
| **68** | `verify/68_test_sprint3_dual_funnel_and_referral_generator.py` | Dual-funnel routing, `ReferralNoteGenerator` ($\le 300$-char notes, $\le 1000$-char InMails), and isolated SQLite `referral_outreach` lifecycle | **PASSED** |
| **69** | `verify/69_test_sprint4_global_remote_and_compliance.py` | Global remote heuristics, US-only jurisdiction exclusions, Section 44ADA / W-8BEN / GST LUT guides, and concurrency-safe SDET coding patterns | **PASSED** |
| **70** | `verify/70_test_session_and_email_reporter.py` | `SessionManager` cookie export, `EmailReporter` HTML briefing & archive fallback, and `DailyRunLogger` diagnostics | **PASSED** |
| **71** | `verify/71_test_referral_reconnaissance_pivot_and_job_links.py` | Parameterized LinkedIn People search links, clean job URL weaving, and dynamic recipient greeting reactivity | **PASSED** |
| **72** | `verify/72_test_hiring_posts_tracker_and_classifier.py` | Track 3 `HiringPostTracker`, two-tier `PostClassifier`, `PostOutreachComposer`, SQLite `hiring_posts`, and Tab 4 UI | **PASSED** |
| **73** | `verify/73_test_post_url_extraction_and_repair.py` | Multi-tier LinkedIn post permalink extraction, React Fiber SDUI inspection, and `repair_invalid_post_urls` migration | **PASSED** |
| **74** | `verify/74_test_posts_links_and_dream_org_precision.py` | Direct ATS career link extraction from posts, `mailto:` recruiter triggers, and word-boundary Dream Org matching | **PASSED** |
| **75** | `verify/75_test_post_formatting_and_permalink_resilience.py` | Post paragraph preservation, UI noise stripping, and permalink fallback resilience | **PASSED** |
| **76** | `verify/76_test_posts_optimization_and_deduplication.py` | Fast early-break post pagination, 5-query rotation, and cross-session SHA-256 post deduplication | **PASSED** |
| **77** | `verify/77_test_daily_pipeline_comprehensive_wiring.py` | End-to-end `DailyPipelineRunner` wiring across Track 1, Track 2, Track 3, Naukri Resdex touch, and morning HTML briefing | **PASSED** |
| **79** | `verify/79_test_autofill_logging_and_self_healing.py` | `AutofillLogger` atomic JSONL streaming, `AutofillSelfHealer` 5 remediation recipes, and `HIRIST_TECH_STANDARD` schema | **PASSED** |
| **80** | `verify/80_test_submission_verifier_and_guardrails.py` | `SubmissionVerifier` log-audit gate, `HTTP 412 Precondition Failed` protection on `/api/tracking/mark-applied/{job_id}`, and `force=true` override | **PASSED** |
| **81** | `verify/81_test_stealth_browser_cdp_reuse.py` | Seamless Chrome CDP Port `9222` session reuse, anti-collision fallback, and headless Linux CI compatibility | **PASSED** |
| **103** | `verify/103_test_expanded_collections_and_keywords.py` | Multi-collection discovery (`recommended`, `top-applicant`, `still-hiring`) and expanded Senior SDET boolean syntax | **PASSED** |
| **104** | `verify/104_test_search_sort_and_company_discovery.py` | Configurable relevance vs. date sorting (`sort_by: "relevance"`) and Channel 5 Company Jobs Tab scraper (`scrape_company_jobs`) | **PASSED** |
| **105** | `verify/105_test_interview_engine_and_batch_autofill.py` | Zero-contamination country/dial-code combobox scorer (`TERRITORY_EXCLUSIONS`, `+91`), `UniversalBatchFormFiller` Phase A & Phase B closed-loop learning, 60-Day Notice Lock, ATS publish timestamps, 3-Tier `InterviewRouter`, and Low-Key Referral Scorer | **PASSED** |
| **106** | `verify/106_test_portal_sniper_and_ci_auto_ingest.py` | Extended Collectors (`SmartRecruiters`, `Rippling`, `Workable`, `Recruitee`), `OrgResearcher` 107-org watchlist audit, `PortalSniperEngine` `<24h` delta & seen-ledger filter, and `CISyncIngestor` + `/api/ci-sync` onboarding | **PASSED** |
| **107** | `verify/107_test_mark_applied_force_override.py` | Manual human application override (`force=true`), `[object Object]` UI error guard, and 59-org remote onboarding audit | **PASSED** |
| **110** | `verify/110_test_master_resume_integrity.py` | `Manjunath_HK_Master_Resume.json` schema, ATS ligature/arrow invariants, and deterministic `master_sync` parity | **PASSED** |
| **111** | `verify/111_test_skill_graduation_and_evidence_gate.py` | Evidence-gated tool boundary isolation (`tool_evidence`, `learning_roadmap`, `disallowed_hallucinations`) & automatic graduation | **PASSED** |
| **112** | `verify/112_test_reopened_reposted_and_early_sniper.py` | Re-opened `<24h` requisition re-staging, `TIER_0_REPOST_FOLLOWUP`, `<25 applicants` priority boost, and pre-click location gate | **PASSED** |
| **113** | `verify/113_test_pipeline_speed_optimizations.py` | Single-pass multi-company Gemini tailoring (`50%` call reduction), pre-tailoring eligibility gate, and `<6h` Cloud-CI `skip_static_ats` | **PASSED** |
| **114** | `verify/114_test_global_usd_eur_gbp_remote_sniper.py` | `TRACK_4_GLOBAL_REMOTE` (`🌍 Track 4: Global Remote USD/GBP/EUR`), `GlobalRemoteAggregatorCollector` (`Mercor`, `Jobicy`, `Arbeitnow`, `RemoteOK`, `Himalayas`, `WWR`, `WorkingNomads`, `Remotive`), pre-click Worldwide/APAC location priority, `InterviewRouter` `+25` priority boost, and Tab 3 Track 4 analytics | **PASSED** |
| **115** | `verify/115_test_workday_fast_track_rules.py` | Workday multi-tenant fast-track question solver (`PwC`, `Nvidia`, `Dexcom`, `HPE`, `Thomson Reuters`), spinbutton `endDate` activation, `/useMyLastApplication` -> `Apply Manually` session reset, and `AutofillGroundTruthGuard` 1-line slop stub blocker | **PASSED** |
| **116** | `verify/116_test_fortress_priority_domain_filters_and_llm_resilience.py` | Top-30 Fortress GCC FY-Unlock classification (`FORTRESS_TOP30_RULES`), pre-tailoring hardware/ERP/9-YOE domain filters, `MORNING_SENTINEL` wake resilience, and `25s` Gemini 3.1 Flash-Lite timeout/fallback hardening | **PASSED** |
| **117** | `verify/117_test_fortress_ats_collectors.py` | Keyless `OracleCloudHCMCollector` (`JPMorgan Chase`, `Texas Instruments`), `AtlassianCareersCollector` (`Atlassian`), `TalentBrewCollector` (`Synopsys`, `Intuit`), repaired Fortress GCC `target_companies.json` config, and `--fortress-only` coordinator scoping | **PASSED** |
| **118** | `verify/118_test_referral_enforcement_hold.py` | Mandatory Referral-First hold enforcement (`evaluate_referral_hold`, `ignore_tiers=False` default in `BulkApplyFastTrackEngine` & `main.py`, end-of-run `referral_held_jobs` surfacing, `--ignore-tiers` explicit override, and `.agents/` rule/skill parity) | **PASSED** |
| **119** | `verify/119_test_experience_yoe_guardrail.py` | Dynamic `7` YOE source truth (`master_sync.py`), `ExperienceSanityGuard` rejecting `>15` YOE decimal-strip leaks (`68`/`70`/`60`), `format_yoe_value()` integer normalization, `FormFieldMapper` specific-skill YOE precedence, and hardened anti-influencer `score_referral_candidate()` + `fallback_sla_hours` | **PASSED** |
| **120** | `verify/120_test_referral_outreach_grounding.py` | Deterministic `validate_referral_outreach_text()` guardrail blocking cross-employer misattribution (`ValueLabs` vs `Dunzo` vs `Tata Elxsi`), `learning_roadmap`/`disallowed_hallucinations` tools (`TypeScript`/`Pact`/`WireMock`), client identifiers, and stale `6.8` YOE across all `ReferralNoteGenerator` outputs | **PASSED** |
| **121** | `verify/121_test_email_auth_resolver_and_stale_pruner.py` | Read-only Gmail IMAP `EmailAuthResolver` (Greenhouse security codes, Workday `@otp.workday.com` `/activate/` & password reset links, Oracle HCM 6-digit PINs), CAPTCHA-only human-intervention taxonomy, and stale queue pruning | **PASSED** |
| **122** | `verify/122_test_tier1_sniper_config_and_dynamic_notice.py` | Zero-secret typed `src/config.py` (`tier1_balanced`/`tier1_strict`/`broad`, `availability_override.json` overlay, `<=15` daily LinkedIn slug rotation), `CompanyTierGate` + regex false-positive lookaheads (`Cohere Health`, `Publicis Sapient`), High-Signal AI QA exception, unconditional IT-services/staffing block, dynamic `AvailabilityState` LWD countdowns, and `<=250`-char Naukri serving-notice headlines | **PASSED** |
| **123** | `verify/123_test_referral_auto_sla_and_outreach_hardening.py` | Unified `is_high_roi_referral_org()`, fixed `routing_strategy["routing_tier"]` lookup, SQLite 48h/72h `evaluate_referral_sla_status()` auto-graduation & `ALREADY_REFERRED` lock, grounded `PostOutreachComposer` & `ReferralNoteGenerator` with serving-notice/holding-offer pitch hooks, and FastAPI `/api/config/sniper`, `/api/config/availability`, `/api/referral/sla-status` | **PASSED** |
| **124** | `verify/124_test_sprint_c_ats_repairs_and_apply_turbo.py` | 19 live-verified Tier-1 ATS board repairs (`0` duplicate slugs) & `EightfoldCollector` PCSX/v2 fallback, persistent TLS IMAP connection reuse (`NOOP` keepalive + reconnect), `ATSVendorPattern.EIGHTFOLD_STANDARD` & expanded `ORACLE_CLOUD_HCM` classification, and offline Playwright verification for Greenhouse split security codes, Lever form-scoped hCaptcha HITL safety, Oracle Cloud HCM 6-digit PINs, and Eightfold autofill | **PASSED** |
| **125** | `verify/125_test_zero_loss_tailoring_and_workday_stale_pdf_purge.py` | Zero-loss JD-weighted canonical bullet reordering (`6/6` verbatim ValueLabs proofs), `TailoredBulletsResponse` `5-6` flagship schema, `_guard_ai_truncation()` anti-compression floor, and Workday `Use My Last Application` stale/duplicate resume purge gate (`_ensure_workday_fresh_resume_attached`) | **PASSED** |
| **126** | `verify/126_test_phenom_cisco_and_sap_successfactors_schemas.py` | Deterministic `ATSVendorPattern.PHENOM_CISCO` (`careers.cisco.com`) and `ATSVendorPattern.SAP_SUCCESSFACTORS` (`*.sapsf.com`/`portalcareer`) schema classification, exact-first word-boundary `match_sapsf_picklist_option()` anti-substring collision guard (`"No"` vs `"Biotechnology"`), and offline Playwright dual-mounted `#sfOverlayMgr` `aria-controls`-scoped dropdown isolation | **PASSED** |
| **127** | `verify/127_test_friend_portal_sniper.py` | Isolated Multi-Friend `1,137`-Org CI Career Portal Sniper (`1 YAML per profile`, Dry-Run-First `dry_run_verified_at` provenance lock, zero-PII enforcement, `india_strict` location + foreign title-override guard, dry-run-calibrated Profile #1 section routing & exclusions, shareable `latest.md`/`daily/YYYY-MM-DD.md`/`latest_report.html`/`CSV` + pure-role `README.md`, and optional default-`None` `search_terms` collector compatibility) | **PASSED** |
| **128** | `verify/128_test_autopilot_monitoring_and_security.py` | Localhost CSRF & DNS-rebinding middleware (`HTTP 403` on evil `Host`/`Origin`/`Sec-Fetch-Site`), SQLite `autopilot_runs` lifecycle & Dead-Man's-Switch verdicts (`RUNNING`/`COMPLETED`/`STALE_NO_RUN`/`STALLED_HEARTBEAT`/`LAST_RUN_FAILED`), untrusted JD prompt-injection sanitizer, dynamic 16 KB/4 KB macOS `vm_stat` parser & Interview DND/RAM pre-flight shield, `EmailReporter` 5-system health scorecard & `send_alert()` archive fallback, macOS Background QoS/Rule 8 carve-out, and `BulkApplyFastTrackEngine` backward compatibility | **PASSED** |
| **129** | `verify/129_test_autopilot_observability_and_email_audit.py` | Isolated 3-file `src/observability/` package: `ContextVar` concurrent wave isolation, `OBSERVABILITY_ENABLED=0` kill switch, auth-screen skip, offline Playwright JPEG step capture with `[REDACTED]` password/OTP masking, deterministic 8-class bad-fill ground-truth auditor, atomic `manifest.json` + 14-day retention pruning, Gmail inline-CID HTML digest + strict `15 MB` MIME truncation + XSS escaping, and Dead-Man's-Switch unreported-run fallback | **PASSED** |
