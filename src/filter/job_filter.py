from __future__ import annotations

import json
import os
import re
from typing import Any


class LinkedInJobFilter:
    def __init__(
        self,
        queue_dir: str = "data/pending_queue",
        db_file: str = "data/processed_jobs.json",
        easy_apply_only: bool | None = None,
        enforce_tier_gate: bool = False,
    ):
        self.queue_dir = queue_dir
        self.db_file = db_file
        from src.config import load_app_config

        app_cfg = load_app_config()
        self.min_exp_years = int(app_cfg.filters.min_exp_years)
        self.max_exp_years = int(app_cfg.filters.max_exp_years)
        self.candidate_exp_years = 7.0  # Senior SDET candidate profile baseline (Dec 2019 -> Dec 2026)
        self.easy_apply_only = self._resolve_easy_apply_setting(easy_apply_only)
        self.enforce_tier_gate = bool(enforce_tier_gate)

    def _resolve_easy_apply_setting(self, override: bool | None) -> bool:
        if override is not None:
            return override
        config_path = "config.yaml"
        if os.path.exists(config_path):
            try:
                import yaml

                with open(config_path, "r", encoding="utf-8") as f:
                    cfg = yaml.safe_load(f) or {}
                return bool(cfg.get("discovery", {}).get("easy_apply_only", False))
            except Exception:
                pass
        return False

    def parse_required_years(self, text: str) -> list[int]:
        """
        Extracts experience year requirements (e.g., '5+ years experience', '8 years in SDET') using regex with context guards.
        Ignores false positives like '20+ years in business' or '15+ locations'.
        """
        context_keywords = [
            "exp",
            "experience",
            "testing",
            "sdet",
            "automation",
            "background",
            "working",
            "quality",
            "qa",
            "relevant",
            "required",
            "preferred",
            "qualification",
        ]
        years = []
        for m in re.finditer(r"(\d+)\+?\s*(?:-\s*\d+)?\s*years?", text, re.IGNORECASE):
            val_str = m.group(1)
            start_idx = max(0, m.start() - 40)
            end_idx = min(len(text), m.end() + 40)
            snippet = text[start_idx:end_idx].lower()

            if any(kw in snippet for kw in context_keywords):
                try:
                    val = int(val_str)
                    if 0 < val < 30:  # Sanity bound
                        years.append(val)
                except ValueError:
                    pass
        return years

    def evaluate_pre_tailoring_eligibility(
        self,
        title: str,
        location: str,
        requirements: str,
        description: str = "",
        company: str = "",
    ) -> tuple[bool, str | None]:
        """
        Fast (<1ms) deterministic pre-tailoring eligibility check so we never burn 12-20s of Gemini API
        calls tailoring a job that requires >9 YOE, fails CompanyTierGate, or has a jurisdiction lock.
        """
        if self.enforce_tier_gate and company:
            from src.ingestion.filters import evaluate_company_tier_gate

            gate = evaluate_company_tier_gate(
                company_name=company,
                title=title,
                description=f"{requirements or ''} {description or ''}",
            )
            if not gate["allowed"]:
                return False, f"Company tier gate rejected ({gate['reason']})"
        years_found = self.parse_required_years(requirements or "")
        if years_found:
            req_max = max(years_found)
            if req_max > self.max_exp_years:
                return False, f"Requires {req_max}+ years exp (exceeds max threshold of {self.max_exp_years} years)"
            if req_max < self.min_exp_years:
                return False, f"Requires {req_max} years exp (below min threshold of {self.min_exp_years} years)"

        from src.ingestion.filters import (
            evaluate_global_remote_signal,
            has_jurisdiction_restriction,
            is_incompatible_domain_or_seniority,
        )

        full_text = f"{requirements or ''} {description or ''}".strip()
        is_incompat, incompat_reason = is_incompatible_domain_or_seniority(title=title, description=full_text)
        if is_incompat:
            return False, incompat_reason

        if full_text:
            remote_eval = evaluate_global_remote_signal(title=title, location=location, description=full_text)
            if not remote_eval.get("is_usd_eor_remote") and has_jurisdiction_restriction(full_text):
                return False, "Ineligible due to jurisdiction / US-citizen / security clearance restriction"

        return True, None

    def update_processed_jobs_status(self, status_map: dict[str, str]):
        """Updates status field for job_ids in data/processed_jobs.json atomically."""
        if not os.path.exists(self.db_file):
            return
        try:
            from src.ingestion.ats_discovery import load_processed_jobs_safe, save_processed_jobs_atomic

            data = load_processed_jobs_safe(self.db_file)
            job_ids = data.get("job_ids", {})
            updated = False
            for jid, new_status in status_map.items():
                if jid in job_ids:
                    job_ids[jid]["status"] = new_status
                    updated = True
            if updated:
                save_processed_jobs_atomic(self.db_file, data)
                print(f"🔄 Synchronized {len(status_map)} status update(s) to {self.db_file}")
        except Exception as e:
            print(f"⚠️ Error updating processed_jobs.json status: {e}")

    def filter_pending_queue(self) -> dict[str, Any]:
        """
        Scans data/pending_queue/, evaluates experience, Easy Apply, and role alignment,
        removes unqualified jobs from queue, and updates processed_jobs.json status.
        """
        if not os.path.exists(self.queue_dir):
            print(f"⚠️ Pending queue directory {self.queue_dir} does not exist.")
            return {"retained": 0, "filtered": 0, "details": []}

        json_files = [f for f in os.listdir(self.queue_dir) if f.endswith(".json")]
        print("\n" + "=" * 50)
        print("  RUNNING STANDALONE JOB FILTER MODULE (filterjobs)")
        print(f"  Evaluating {len(json_files)} job(s) in {self.queue_dir}...")
        print("=" * 50)

        from src.storage.database import ApplicationDatabase

        applied_ids = ApplicationDatabase().get_applied_job_ids()

        retained = []
        filtered = []
        status_updates = {}

        for fname in json_files:
            filepath = os.path.join(self.queue_dir, fname)
            try:
                with open(filepath, "r") as f:
                    payload = json.load(f)
            except Exception as e:
                print(f"⚠️ Error reading {fname}: {e}")
                continue

            job_id = payload.get("job_id", fname.replace(".json", ""))
            details = payload.get("job_details", {})
            title = details.get("title", "")
            company = details.get("company", "")
            requirements = details.get("requirements", "")
            app_type = payload.get("application_type", "EASY_APPLY")

            rejection_reason = None

            # 0. Database Applied Filter
            if job_id in applied_ids:
                rejection_reason = "Already marked as APPLIED in application database"

            # 1. Easy Apply Filter (only applied if easy_apply_only is explicitly enabled)
            elif self.easy_apply_only and app_type != "EASY_APPLY":
                rejection_reason = "Missing Easy Apply flag (easy_apply_only filter active)"

            # 2. Role Title Keyword Alignment
            title_lower = title.lower()
            valid_role_keywords = [
                "sdet",
                "qa",
                "automation",
                "test",
                "quality",
                "software",
                "engineer",
                "lead",
                "staff",
            ]
            if not any(kw in title_lower for kw in valid_role_keywords):
                rejection_reason = f"Title '{title}' does not align with QA/SDET automation role"

            # 3. Context-Aware Experience Requirements Matching
            years_found = self.parse_required_years(requirements)
            if years_found:
                req_max = max(years_found)
                if req_max > self.max_exp_years:
                    rejection_reason = (
                        f"Requires {req_max}+ years exp (exceeds max threshold of {self.max_exp_years} years)"
                    )
                elif req_max < self.min_exp_years:
                    rejection_reason = (
                        f"Requires {req_max} years exp (below min threshold of {self.min_exp_years} years)"
                    )

            # 4. Strict Domain/Seniority Guard & Jurisdiction / Clearance Restrictions + USD/EOR Global Remote
            from src.ingestion.filters import (
                evaluate_company_tier_gate,
                evaluate_global_remote_signal,
                has_jurisdiction_restriction,
                is_incompatible_domain_or_seniority,
                is_india_or_remote_location,
            )

            if (
                not rejection_reason
                and self.enforce_tier_gate
                and company
                and payload.get("company_tier") != "TIER_2_BACKFILL"
            ):
                gate = evaluate_company_tier_gate(
                    company_name=company,
                    title=title,
                    description=f"{requirements} {details.get('description', '')}",
                )
                if not gate["allowed"]:
                    rejection_reason = f"Company tier gate rejected ({gate['reason']})"

            if not rejection_reason:
                loc = details.get("location", "")
                full_text = f"{requirements} {details.get('description', '')}"
                is_incompat, incompat_reason = is_incompatible_domain_or_seniority(title=title, description=full_text)
                if is_incompat:
                    rejection_reason = incompat_reason
                else:
                    remote_eval = evaluate_global_remote_signal(
                        title=title,
                        location=loc,
                        description=full_text,
                        compensation_str=details.get("salary") or details.get("compensation", ""),
                    )
                    if remote_eval.get("is_usd_eor_remote"):
                        payload["is_usd_eor_remote"] = True
                        details["is_usd_eor_remote"] = True
                    elif has_jurisdiction_restriction(full_text):
                        rejection_reason = (
                            "Ineligible due to jurisdiction / US-citizen / security clearance restriction"
                        )
                    elif loc and not is_india_or_remote_location(loc, text_snippet=full_text):
                        rejection_reason = f"Location '{loc}' is not India or Global Remote eligible"

            if rejection_reason:
                print(f"❌ FILTERED OUT: {title} @ {company} (ID: {job_id}) -> Reason: {rejection_reason}")
                os.remove(filepath)
                filtered.append({"job_id": job_id, "title": title, "company": company, "reason": rejection_reason})
                status_updates[job_id] = "FILTERED_OUT"
            else:
                print(f"✅ RETAINED: {title} @ {company} (ID: {job_id})")
                if payload.get("is_usd_eor_remote"):
                    try:
                        with open(filepath, "w") as f:
                            json.dump(payload, f, indent=2)
                    except Exception:
                        pass
                retained.append({"job_id": job_id, "title": title, "company": company})
                status_updates[job_id] = "RETAINED"

        if status_updates:
            self.update_processed_jobs_status(status_updates)

        print("\n" + "=" * 50)
        print(f"🎉 FILTERING COMPLETE: Retained {len(retained)} job(s), Filtered out {len(filtered)} job(s).")
        print("=" * 50 + "\n")

        return {
            "retained": len(retained),
            "filtered": len(filtered),
            "retained_list": retained,
            "filtered_list": filtered,
        }
