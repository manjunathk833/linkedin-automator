from __future__ import annotations

import json
import os
import re
from typing import Any

from src.resume_store.models import ResumeProfile
from src.tailor.fabrication_detector import FabricationDetector
from src.tailor.llm_provider import HybridLLMProvider

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


class ResumeTailorer:
    def __init__(
        self,
        master_resume_path: str = "data/resume_profile.json",
        knowledge_bank_path: str = "data/master_knowledge_bank.json",
        use_ai: bool = True,
    ):
        self.master_resume_path = os.path.abspath(master_resume_path)
        self.knowledge_bank_path = os.path.abspath(knowledge_bank_path)
        if not os.path.exists(self.master_resume_path) or not os.path.exists(self.knowledge_bank_path):
            try:
                from verify.synthetic_mock_fixtures import deploy_mock_fixtures_if_missing

                deploy_mock_fixtures_if_missing()
            except Exception:
                pass

        with open(self.master_resume_path, "r", encoding="utf-8") as f:
            self.master_data = json.load(f)
        self.master_profile = ResumeProfile(**self.master_data)

        self.knowledge_bank = {}
        if os.path.exists(self.knowledge_bank_path):
            try:
                with open(self.knowledge_bank_path, "r", encoding="utf-8") as f:
                    self.knowledge_bank = json.load(f)
            except Exception as e:
                print(f"⚠️ Could not load Master Knowledge Bank: {e}")

        self.use_ai = use_ai
        self.llm_provider = HybridLLMProvider() if use_ai else None
        self.fabrication_detector = FabricationDetector(self.master_profile, self.knowledge_bank)

    def extract_keywords(self, text: str) -> list[str]:
        """Extracts key tech stack keywords from job text, gated by allowed_tools."""
        known_keywords = [
            "REST Assured",
            "Python",
            "Java",
            "FastAPI",
            "Selenium",
            "Playwright",
            "TypeScript",
            "Appium",
            "Cucumber",
            "BDD",
            "Kibana",
            "Dynatrace",
            "GCP",
            "Docker",
            "Kubernetes",
            "Argo Workflows",
            "Kong",
            "AWS EKS",
            "Kafka",
            "WireMock",
            "Pact",
            "Jenkins",
            "Harness",
            "TeamCity",
            "GitHub Actions",
            "Azure DevOps",
            "PostgreSQL",
            "Allure",
            "Postman",
            "ReadyAPI",
            "Groovy",
            "JMeter",
            "Locust",
            "TestNG",
            "Pytest",
            "Microservices",
            "Agentic AI",
            "Claude",
            "Ollama",
        ]
        roadmap_lower = getattr(self.fabrication_detector, "learning_roadmap", set())
        text_lower = text.lower()
        matched = [kw for kw in known_keywords if kw.lower() in text_lower and kw.lower() not in roadmap_lower]
        return matched if matched else ["API Testing", "Automation", "Python", "Java"]

    @staticmethod
    def _rank_canonical_bullets_for_jd(canonical_bullets: list[str], job_text: str, keywords: list[str]) -> list[str]:
        """Deterministically reorders canonical bullets by JD relevance with 0% text loss."""
        job_lower = (job_text or "").lower()
        # High-signal domain/architecture phrases that align roles to specific ValueLabs/Dunzo/Tata proofs
        signal_groups: tuple[tuple[tuple[str, ...], tuple[str, ...], int], ...] = (
            (
                ("agentic", "ai ", "llm", "genai", "claude", "copilot", "forward deployed", "evaluation", "eval"),
                ("bugbot", "stlc agentic", "claude", "ollama", "agentic", "guardrails"),
                4,
            ),
            (
                ("kubernetes", "k8s", "eks", "argo", "cloud", "aws", "distributed", "platform", "infrastructure"),
                ("kubernetes", "eks", "argo workflows", "docker", "kong"),
                3,
            ),
            (
                ("observability", "monitoring", "dynatrace", "kibana", "kafka", "logging", "sre", "reliability"),
                ("kibana", "dynatrace", "kafka", "google metrics", "observability"),
                3,
            ),
            (
                ("selenium", "rest assured", "java", "bdd", "cucumber", "ui automation", "api automation"),
                ("mosaic", "rest assured", "selenium", "cucumber", "ekam"),
                3,
            ),
            (
                ("lead", "staff", "principal", "mentor", "code review", "standards", "architect"),
                ("code review", "mentorship", "architected", "re-architected"),
                2,
            ),
        )

        scored: list[tuple[int, int, str]] = []
        for idx, bullet in enumerate(canonical_bullets):
            b_lower = bullet.lower()
            score = 0
            for kw in keywords:
                if kw.lower() in b_lower:
                    score += 3
            for jd_terms, bullet_terms, weight in signal_groups:
                if any(t in job_lower for t in jd_terms) and any(bt in b_lower for bt in bullet_terms):
                    score += weight
            scored.append((score, -idx, bullet))

        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [b for _, _, b in scored]

    @staticmethod
    def _guard_ai_truncation(ai_bullets: list[str], canonical_bullets: list[str]) -> list[str]:
        """Replaces any AI bullet that strips >20% of a matching canonical proof with the full verbatim canonical bullet."""
        stopwords = {"with", "from", "that", "this", "across", "using", "into", "over", "each", "team", "test"}

        def sig_tokens(text: str) -> set[str]:
            return {t for t in re.findall(r"[a-z0-9]{3,}", text.lower()) if t not in stopwords}

        def lead_key(text: str) -> str:
            m = re.match(r"^([^:]{3,52}):", text.strip())
            return re.sub(r"[^a-z0-9]+", "", m.group(1).lower()) if m else ""

        canon_meta = [(c, lead_key(c), sig_tokens(c)) for c in canonical_bullets]
        guarded: list[str] = []
        for ab in ai_bullets:
            ab_lead = lead_key(ab)
            ab_sig = sig_tokens(ab)
            replacement = ab
            for c_text, c_lead, c_sig in canon_meta:
                same_lead = bool(ab_lead and c_lead and ab_lead == c_lead)
                overlap = (len(ab_sig & c_sig) / max(1, min(len(ab_sig), len(c_sig)))) if (ab_sig and c_sig) else 0.0
                if (same_lead or overlap >= 0.55) and len(ab.strip()) < int(len(c_text.strip()) * 0.80):
                    replacement = c_text
                    break
            guarded.append(replacement)
        return guarded

    @staticmethod
    def _top_up_unique_bullets(ai_bullets: list[str], canonical_bullets: list[str], target_count: int = 6) -> list[str]:
        """Tops up AI bullets with non-overlapping canonical proofs so flagship roles never collapse or drop key projects."""
        stopwords = {"with", "from", "that", "this", "across", "using", "into", "over", "each", "team", "test"}

        def sig_tokens(text: str) -> set[str]:
            return {t for t in re.findall(r"[a-z0-9]{3,}", text.lower()) if t not in stopwords}

        def lead_key(text: str) -> str:
            m = re.match(r"^([^:]{3,52}):", text.strip())
            return re.sub(r"[^a-z0-9]+", "", m.group(1).lower()) if m else ""

        result = list(ai_bullets)
        existing_sigs = [sig_tokens(b) for b in result]
        existing_leads = {lead_key(b) for b in result if lead_key(b)}

        for canon in canonical_bullets:
            if len(result) >= target_count:
                break
            c_lead = lead_key(canon)
            if c_lead and c_lead in existing_leads:
                continue
            c_sig = sig_tokens(canon)
            if not c_sig:
                continue
            is_dup = False
            for es in existing_sigs:
                if not es:
                    continue
                overlap = len(c_sig & es) / max(1, min(len(c_sig), len(es)))
                if overlap >= 0.40:
                    is_dup = True
                    break
            if not is_dup:
                result.append(canon)
                existing_sigs.append(c_sig)
                if c_lead:
                    existing_leads.add(c_lead)
        return result

    def tailor_job_payload(self, job_payload: dict[str, Any]) -> dict[str, Any]:
        """
        Enriches a raw job payload with a tailored resume payload derived from
        master resume profile, master knowledge bank, and matched job requirements.
        Passed through deterministic FabricationDetector verification gate.
        """
        job_details = job_payload.get("job_details", {}) or {}
        job_title = str(job_details.get("title", "") or "")
        job_reqs = str(job_details.get("requirements", "") or "")
        full_job_text = f"{job_title}\n{job_reqs}".strip()
        keywords = self.extract_keywords(full_job_text)
        job_payload["matched_keywords"] = keywords

        # Clone master profile data
        tailored_data = json.loads(json.dumps(self.master_data))

        # Partition Master Knowledge Vault by normalized company name (exclude Project 'Stack:' summaries
        # so Experience bullets never copy-paste the Projects section verbatim).
        master_vault = self.knowledge_bank.get("master_achievements_vault", [])
        vault_by_company: dict[str, list[dict]] = {}
        for item in master_vault:
            star_txt = str(item.get("star_achievement", ""))
            if "Stack:" in star_txt:
                continue
            c_name = item.get("company", "").strip()
            norm = "Value Labs" if "value" in c_name.lower() else c_name
            vault_by_company.setdefault(norm, []).append(item)

        any_ai_applied = False
        total_custom_bullets = 0

        # Pre-compute eligible companies for AI tailoring STRICTLY when the company's vault has more
        # achievement variants than its canonical resume bullets. When vault == canonical bullets (e.g.
        # ValueLabs' 6 canonical master proofs), deterministic JD-weighted reordering preserves 100%
        # of flagship architecture depth (BugBot v2, STLC v2.0, Mosaic) with zero LLM truncation.
        eligible_company_vaults: dict[str, list[dict]] = {}
        if self.use_ai and self.llm_provider:
            for exp in tailored_data.get("experience_history", []):
                comp_raw = exp.get("company", "").strip()
                comp_norm = "Value Labs" if "value" in comp_raw.lower() else comp_raw
                comp_vault = vault_by_company.get(comp_norm, [])
                canonical_bullets = exp.get("achievements", [])
                if len(comp_vault) > len(canonical_bullets):
                    eligible_company_vaults[comp_norm] = comp_vault

        # Single-pass multi-company AI tailoring when 2+ company sections are eligible
        batch_ai_bullets: dict[str, list[str]] = {}
        if len(eligible_company_vaults) >= 2 and self.llm_provider:
            try:
                raw_batch = self.llm_provider.generate_multi_company_tailored_bullets(
                    company_vaults=eligible_company_vaults,
                    job_description=full_job_text,
                    profile=self.master_profile,
                )
                if isinstance(raw_batch, dict) and any(isinstance(v, list) for v in raw_batch.values()):
                    batch_ai_bullets = raw_batch
            except Exception as e:
                print(f"⚠️ Single-pass multi-company AI tailoring skipped (using fallback): {e}")

        # Tailor each experience block strictly within its own company scope
        for exp in tailored_data.get("experience_history", []):
            comp_raw = exp.get("company", "").strip()
            comp_norm = "Value Labs" if "value" in comp_raw.lower() else comp_raw
            comp_vault = vault_by_company.get(comp_norm, [])
            canonical_bullets = exp.get("achievements", [])
            tailored_bullets = []

            # 1. AI Tailoring: Only for multi-variant company vaults
            if self.use_ai and self.llm_provider and comp_norm in eligible_company_vaults:
                try:
                    ai_bullets = batch_ai_bullets.get(comp_norm)
                    if not isinstance(ai_bullets, list):
                        if len(eligible_company_vaults) >= 2 and batch_ai_bullets:
                            ai_bullets = []
                        else:
                            ai_bullets = self.llm_provider.generate_company_tailored_bullets(
                                company_name=comp_norm,
                                job_description=full_job_text,
                                profile=self.master_profile,
                                company_vault=comp_vault,
                            )
                    # Validate against both Tool Fabrication AND Cross-Company Contamination
                    clean_ai = self.fabrication_detector.validate_company_bullets(comp_norm, ai_bullets)
                    if clean_ai and len(clean_ai) >= 2:
                        clean_canon = self.fabrication_detector.validate_company_bullets(comp_norm, canonical_bullets)
                        # Guard against AI stripping staff-level proof from canonical bullets (>20% length drop)
                        clean_ai = self._guard_ai_truncation(clean_ai, clean_canon)
                        # Flagship role retention floor: preserve ALL canonical bullets for >=5-bullet flagship roles
                        min_flagship = len(clean_canon) if len(clean_canon) >= 5 else 0
                        if min_flagship and len(clean_ai) < min_flagship:
                            ordered_canon = self._rank_canonical_bullets_for_jd(clean_canon, full_job_text, keywords)
                            clean_ai = self._top_up_unique_bullets(clean_ai, ordered_canon, target_count=min_flagship)
                        tailored_bullets = clean_ai
                        any_ai_applied = True
                        total_custom_bullets += len(clean_ai)
                except Exception as e:
                    print(f"⚠️ AI tailoring skipped for {comp_raw} (using company heuristics): {e}")

            # 2. Zero-Loss JD-Weighted Canonical Reordering: preserves 100% of this company's proofs verbatim
            if not tailored_bullets:
                clean_canon = self.fabrication_detector.validate_company_bullets(comp_norm, canonical_bullets)
                tailored_bullets = self._rank_canonical_bullets_for_jd(clean_canon, full_job_text, keywords)

            exp["achievements"] = tailored_bullets

        job_payload["tailoring_method"] = "ai_grounded_star" if any_ai_applied else "heuristic_reordered"
        job_payload["tailored_bullets_count"] = total_custom_bullets

        # 2. Attach JSON Resume Standard Schema Metadata
        tailored_data["$schema"] = "https://raw.githubusercontent.com/jsonresume/resume-schema/v1.0.0/schema.json"
        tailored_data["basics"] = {
            "name": self.master_profile.personal_details.full_name,
            "label": self.master_profile.personal_details.label,
            "email": self.master_profile.personal_details.email,
            "phone": self.master_profile.personal_details.phone,
            "summary": self.master_profile.personal_details.summary,
            "location": {"address": self.master_profile.personal_details.location},
        }

        # Embed tailored payload into job structure
        job_payload["tailored_resume"] = tailored_data
        return job_payload
