from __future__ import annotations

import datetime
import os
import time
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from typing import ClassVar

from dotenv import load_dotenv
from pydantic import BaseModel, Field

load_dotenv()

from src.resume_store.models import ResumeProfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOG_DIR = os.path.join(PROJECT_ROOT, "data", "logs")
LLM_LOG_FILE = os.path.join(LOG_DIR, "llm_requests.log")


def log_llm_request(
    provider: str,
    model: str,
    operation: str,
    status: str,
    duration_ms: float,
    details: str = "",
) -> None:
    """Logs LLM API request execution outcomes (success, failure, duration, errors) for easy diagnostics."""
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        timestamp = datetime.datetime.utcnow().isoformat() + "Z"
        log_line = (
            f"[{timestamp}] [{provider}] [{model}] [{operation}] "
            f"STATUS={status} DURATION={duration_ms:.1f}ms DETAILS={details}\n"
        )
        with open(LLM_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(log_line)
    except Exception as e:
        print(f"⚠️ Could not write to LLM log: {e}")


class TailoredBulletsResponse(BaseModel):
    tailored_bullets: list[str] = Field(
        description=(
            "List of STAR-formatted customized experience bullet points matching the job description: "
            "5-6 strong weighted bullets for flagship current role (Value Labs), 3 bullets for prior roles."
        )
    )


class CompanyTailoredSection(BaseModel):
    company_name: str = Field(
        description="Exact company name as provided in the request (e.g., 'Value Labs', 'Dunzo')."
    )
    tailored_bullets: list[str] = Field(
        description=(
            "List of STAR-formatted experience bullets strictly from this company's vault: "
            "5-6 strong weighted bullets for flagship current role (Value Labs), 3 bullets for prior roles."
        )
    )


class MultiCompanyTailoredBulletsResponse(BaseModel):
    companies: list[CompanyTailoredSection] = Field(
        description="Tailored STAR bullet sections per company, strictly isolated to each company's own vault."
    )


class ScreeningAnswerResponse(BaseModel):
    answer: str = Field(description="Concise, factual answer to the screening question based on candidate profile.")


class ParsedAchievement(BaseModel):
    domain: str = Field(
        description="Domain or technical category (e.g., Performance Testing, API Automation, Cloud Certification)"
    )
    company: str = Field(description="Associated company or 'Personal / Certification'")
    star_achievement: str = Field(description="STAR formatted accomplishment bullet point")
    tools: list[str] = Field(description="Extracted list of technical tools and frameworks")
    metric: str = Field(description="Extracted quantitative metric or outcome")


class ParsedKnowledgeResponse(BaseModel):
    achievements: list[ParsedAchievement] = Field(description="List of parsed STAR achievements from raw notes")


class LLMProvider(ABC):
    @abstractmethod
    def generate_tailored_bullets(
        self, job_description: str, profile: ResumeProfile, master_vault: list[dict] | None = None
    ) -> list[str]:
        pass

    @abstractmethod
    def generate_company_tailored_bullets(
        self, company_name: str, job_description: str, profile: ResumeProfile, company_vault: list[dict]
    ) -> list[str]:
        pass

    def generate_multi_company_tailored_bullets(
        self, company_vaults: dict[str, list[dict]], job_description: str, profile: ResumeProfile
    ) -> dict[str, list[str]]:
        """Tailors multiple company sections in a single pass (defaults to per-company calls if not overridden)."""
        return {
            comp_name: self.generate_company_tailored_bullets(comp_name, job_description, profile, vault)
            for comp_name, vault in company_vaults.items()
        }

    @abstractmethod
    def answer_screening_question(self, question: str, profile: ResumeProfile) -> str:
        pass

    @abstractmethod
    def translate_notes(self, raw_notes: str) -> list[dict]:
        pass


GROUNDED_STAR_PROMPT = """
You are a Senior SDET Talent Architect and Technical Resume Editor.
Your task is to select and polish the candidate's authentic technical achievements to match a target Job Description (JD).

### ABSOLUTE GROUNDING MANDATES (ZERO FABRICATION & ZERO HALLUCINATION):
1. NO TOOL HALLUCINATION: You may ONLY use tools, frameworks, and languages that appear in the Candidate's Master Vault or Resume Profile.
2. UNSUPPORTED & LEARNING-ROADMAP JD KEYWORDS: If the Target JD asks for a tool the candidate has NOT used (e.g., Cypress, Golang, C#, Rust, Tosca) or a tool on the candidate's learning roadmap (e.g., TypeScript, WireMock, Pact, DeepEval, RAGAS, Promptfoo, Garak), NEVER claim experience with that tool. Instead, highlight the candidate's closest authentic equivalent (e.g. REST Assured, Selenium, Playwright, Appium, Python, Java).
3. EVIDENCE-GATED EMPLOYER BOUNDARY ISOLATION: A tool may appear in a tailored bullet ONLY within the employer or project boundary where the Candidate's Vault contains explicit evidence for it (e.g., Docker in ValueLabs and Dunzo; Kubernetes in Dunzo; Dynatrace and Kafka event-log monitoring in ValueLabs; Appium in Tata Elxsi). Never leak tools across employers where they were not used.
4. FACTUAL METRICS & COMPANIES: Never invent companies, dates, or quantitative outcomes not present in the Candidate's Vault.

### GOOD vs BAD EXAMPLES:

❌ BAD (FABRICATED):
- Raw Candidate Skill: REST Assured, Java, Postman
- Target JD Requirement: Cypress, Golang, Rust
- Fabricated Output: "Spearheaded web UI automation using Cypress and Golang..." <-- REJECTED! Candidate never used Cypress or Golang!

✅ GOOD (GROUNDED & TRUTHFUL):
- Raw Candidate Skill: REST Assured, Java, Postman
- Target JD Requirement: Cypress, Golang, Microservices
- Grounded Output: "PNR Linking & SSR [REST Assured · ReadyAPI · BDD · Java]: Architected scalable API test automation suites cutting execution effort by 93% across airline microservice domains." <-- VALID! Grounded in authentic experience!

### CANDIDATE PROFILE:
Candidate: {candidate_name}
Summary: {candidate_summary}

### CANDIDATE MASTER KNOWLEDGE VAULT:
{candidate_vault_text}

### TARGET JOB DESCRIPTION:
{job_description}

Select 3-4 authentic STAR bullet points from the Candidate Vault that best match the Target JD requirements.
Return JSON strictly adhering to the schema.
"""


COMPANY_SCOPED_STAR_PROMPT = """
You are a Senior SDET Talent Architect and Technical Resume Editor.
Your task is to select and polish the candidate's authentic technical achievements for a SPECIFIC COMPANY ROLE to match a target Job Description (JD).

### ABSOLUTE GROUNDING & COMPANY BOUNDARY MANDATES:
1. STRICT COMPANY BOUNDARY: You are tailoring achievements SPECIFICALLY for the candidate's tenure at: {company_name}.
   You may ONLY select and polish achievements from the {company_name} Vault provided below.
   You must NEVER claim or incorporate achievements, projects, or tools from other employers.
2. NO TOOL HALLUCINATION: You may ONLY use tools, frameworks, and languages that appear in the {company_name} Vault.
3. FACTUAL METRICS & DOMAIN INTEGRITY: Never invent projects, dates, metrics, or domain labels not present in the Vault.
   Preserve exact employer domains (e.g., "airline programs" at Value Labs, "Merchant Service" at Dunzo, "OTT app" at Tata Elxsi — never rewrite Dunzo as a "SaaS platform").
4. HUMAN, DIRECT ENGINEERING VOICE (ZERO AI FLUFF): Avoid filler words like "leveraging", "comprehensive", "robust", "utilizing", "successfully owning", or "ensuring continuous quality governance". Use plain ASCII hyphens '-' and '6x' (never en-dash or multiplication symbols). Preserve concise topic lead-ins ("Topic: ...") when present in the vault.

### CANDIDATE:
Candidate: {candidate_name}
Target Role Tenure: {company_name}

### AUTHENTIC ACHIEVEMENTS VAULT FOR {company_name} ONLY:
{company_vault_text}

### TARGET JOB DESCRIPTION:
{job_description}

Select, order by JD relevance, and lightly polish 5-6 strong weighted STAR bullet points if {company_name} is the flagship current role (Value Labs / ValueLabs), or 3 bullets for prior roles, strictly from the {company_name} Vault while keeping all key metrics and concrete tools intact.
Return JSON strictly adhering to schema.
"""


MULTI_COMPANY_SCOPED_STAR_PROMPT = """
You are a Senior SDET Talent Architect and Technical Resume Editor.
Your task is to select and polish the candidate's authentic technical achievements across MULTIPLE COMPANY ROLES in a SINGLE pass to match a target Job Description (JD).

### ABSOLUTE GROUNDING & COMPANY BOUNDARY MANDATES:
1. STRICT COMPANY BOUNDARY ISOLATION: For each company section requested below, you may ONLY select and polish achievements from THAT specific company's vault.
   Never leak or mix achievements, projects, or tools across employers (e.g., Value Labs achievements must stay strictly in 'Value Labs'; Dunzo achievements must stay strictly in 'Dunzo').
2. NO TOOL HALLUCINATION: You may ONLY use tools, frameworks, and languages that appear in that specific company's vault. Never claim learning-roadmap or unsupported tools.
3. FACTUAL METRICS & DOMAIN INTEGRITY: Never invent projects, dates, metrics, or domain labels not present in the Vault.
   Preserve exact employer domains ("airline programs" at Value Labs, "Merchant Service" at Dunzo, "OTT app" at Tata Elxsi — never call Dunzo a "SaaS platform").
4. HUMAN, DIRECT ENGINEERING VOICE (ZERO AI FLUFF): Avoid filler words like "leveraging", "comprehensive", "robust", "utilizing", "successfully owning", or "ensuring continuous quality governance". Use plain ASCII hyphens '-' and '6x' (never en-dash or multiplication symbols). Preserve concise topic lead-ins ("Topic: ...") when present.

### CANDIDATE:
Candidate: {candidate_name}

### COMPANY-SCOPED ACHIEVEMENT VAULTS:
{multi_company_vault_text}

### TARGET JOB DESCRIPTION:
{job_description}

For EACH company listed above, select, order by JD relevance, and lightly polish authentic STAR bullet points strictly from that company's vault:
- For the flagship current role (Value Labs / ValueLabs): return 5-6 strong weighted bullets preserving hard metrics (1,500+, 90%, 70%, 60%, 95%, 30+, 500+) and concise topic lead-ins.
- For prior roles (Dunzo, Tata Elxsi): return 3 concise bullets.
Return JSON strictly adhering to the schema with the exact `company_name` for each section.
"""


TRANSLATION_PROMPT = """
You are an expert SDET Resume Knowledge Architect.
Your task is to convert raw candidate notes into structured STAR achievement objects.

### RAW CANDIDATE NOTES:
{raw_notes}

Convert each note into a structured JSON achievement containing:
- domain: Classified technical domain (e.g., Performance Testing, API Automation, Event-Driven Architecture, Cloud Certification)
- company: Associated company name (e.g. ValueLabs, Dunzo, Tata Elxsi) or "Personal / Certification".
  STRICT EVIDENCE-GATED BOUNDARY MANDATE: Assign each achievement strictly to the employer heading under which it appears. Never include unbuilt or learning-roadmap tools (TypeScript, WireMock, Pact, DeepEval, RAGAS, Promptfoo, Garak).
- star_achievement: STAR-formatted bullet point [Action Verb] + [Tools] + [Outcome]
- tools: Array of tech tools (e.g. ["Locust", "Python", "API"])
- metric: Extracted metric or ROI outcome (e.g. "35% latency reduction")

Return JSON matching schema.
"""


class GeminiLLMProvider(LLMProvider):
    _last_request_time: float = 0.0
    MIN_REQUEST_INTERVAL: float = 4.0  # Enforces maximum 15 requests per minute ceiling
    _model_cooldowns: ClassVar[dict[str, float]] = {}  # Tracks temporary quota exhaustion per model

    def __init__(
        self, api_key: str | None = None, model_name: str | None = None, context_window_limit: int | None = None
    ):
        self.api_key = api_key or os.getenv("GEMINI_API_KEY")
        cfg_model = None
        if model_name is None or context_window_limit is None:
            try:
                import yaml

                cfg_path = os.path.join(PROJECT_ROOT, "config.yaml")
                if os.path.exists(cfg_path):
                    with open(cfg_path, "r", encoding="utf-8") as f:
                        cfg = yaml.safe_load(f) or {}
                        llm_cfg = cfg.get("llm", {})
                        cfg_model = llm_cfg.get("primary_model")
                        if context_window_limit is None:
                            context_window_limit = llm_cfg.get("context_window_token_limit")
            except Exception:
                pass
        self.model_name = model_name or os.getenv("GEMINI_MODEL") or cfg_model or "models/gemini-flash-lite-latest"
        self.context_window_limit = context_window_limit or int(os.getenv("GEMINI_CONTEXT_WINDOW_LIMIT", "1000000"))
        self.client = None

        if self.api_key:
            try:
                os.environ["GEMINI_API_KEY"] = self.api_key
                from google import genai
                from google.genai import types

                self.client = genai.Client(
                    api_key=self.api_key,
                    http_options=types.HttpOptions(timeout=20000),
                )
            except Exception as e:
                print(f"⚠️ Failed to initialize Gemini Client: {e}")

    @classmethod
    def _is_model_in_cooldown(cls, model: str) -> bool:
        expiry = cls._model_cooldowns.get(model, 0.0)
        return time.time() < expiry

    @classmethod
    def _set_model_cooldown(cls, model: str, duration_sec: float = 60.0) -> None:
        cls._model_cooldowns[model] = time.time() + duration_sec
        print(f"🔒 [Circuit Breaker] Placed {model} in cooldown for {duration_sec:.0f}s due to quota limits.")

    def is_available(self) -> bool:
        return self.client is not None

    # Live-verified 2026 Gemini Flash-Lite & Flash models prioritized by availability and speed
    GA_FALLBACK_MODELS: ClassVar[tuple[str, ...]] = (
        "models/gemini-flash-lite-latest",
        "models/gemini-3.1-flash-lite",
        "models/gemini-3.5-flash-lite",
        "models/gemini-flash-latest",
    )
    TRANSIENT_COOLDOWN_SECONDS: ClassVar[float] = 90.0
    CALL_TIMEOUT_SECONDS: ClassVar[float] = 25.0

    def _build_models_to_try(self) -> list[str]:
        models_to_try = [self.model_name]
        for fallback in self.GA_FALLBACK_MODELS:
            if fallback not in models_to_try:
                models_to_try.append(fallback)
        return models_to_try

    def _call_generate_content_with_timeout(self, model: str, contents: str, config: dict):
        """Enforces a hard wall-clock timeout so stalled HTTP sockets never block tailoring for 300s+."""
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(
            self.client.models.generate_content,
            model=model,
            contents=contents,
            config=config,
        )
        try:
            return future.result(timeout=self.CALL_TIMEOUT_SECONDS)
        except FuturesTimeoutError as exc:
            future.cancel()
            raise TimeoutError(
                f"Gemini request timed out after {self.CALL_TIMEOUT_SECONDS:.0f}s (model={model})"
            ) from exc
        finally:
            executor.shutdown(wait=False)

    def _pace_request(self) -> None:
        """Enforces a strict 4.0-second delay between requests to guarantee adherence to 15 RPM limit."""
        now = time.time()
        elapsed = now - GeminiLLMProvider._last_request_time
        if elapsed < self.MIN_REQUEST_INTERVAL and GeminiLLMProvider._last_request_time > 0.0:
            sleep_duration = self.MIN_REQUEST_INTERVAL - elapsed
            print(f"⏳ Rate Pacer: Pausing {sleep_duration:.2f}s to respect 15 RPM Gemini free tier limits...")
            time.sleep(sleep_duration)
        GeminiLLMProvider._last_request_time = time.time()

    def generate_tailored_bullets(
        self, job_description: str, profile: ResumeProfile, master_vault: list[dict] | None = None
    ) -> list[str]:
        if not self.is_available():
            raise RuntimeError("Gemini API key not configured or client unavailable.")

        vault_source = master_vault if master_vault else [exp.achievements for exp in profile.experience_history]

        prompt = GROUNDED_STAR_PROMPT.format(
            candidate_name=profile.personal_details.full_name,
            candidate_summary=profile.personal_details.summary,
            candidate_vault_text=str(vault_source),
            job_description=job_description,
        )

        models_to_try = self._build_models_to_try()

        last_error = None
        for current_model in models_to_try:
            if self._is_model_in_cooldown(current_model):
                continue
            for attempt in range(2):
                self._pace_request()
                start_time = time.time()
                try:
                    response = self._call_generate_content_with_timeout(
                        model=current_model,
                        contents=prompt,
                        config={
                            "temperature": 0.0,
                            "response_mime_type": "application/json",
                            "response_schema": TailoredBulletsResponse,
                        },
                    )
                    duration_ms = (time.time() - start_time) * 1000.0
                    parsed = TailoredBulletsResponse.model_validate_json(response.text)
                    bullets = parsed.tailored_bullets
                    log_llm_request(
                        "Gemini",
                        current_model,
                        "generate_tailored_bullets",
                        "SUCCESS",
                        duration_ms,
                        details=f"bullets={len(bullets)}",
                    )
                    print(
                        f"✅ [Gemini] Successfully tailored {len(bullets)} bullets in {duration_ms:.0f}ms (model: {current_model})"
                    )
                    return bullets
                except Exception as e:
                    last_error = e
                    duration_ms = (time.time() - start_time) * 1000.0
                    err_str = str(e)
                    log_llm_request(
                        "Gemini",
                        current_model,
                        "generate_tailored_bullets",
                        "FAILED",
                        duration_ms,
                        details=err_str[:250].replace("\n", " "),
                    )
                    print(f"⚠️ [Gemini] Attempt {attempt + 1} failed on {current_model}: {err_str[:120]}")
                    if "404" in err_str or "NOT_FOUND" in err_str:
                        self._set_model_cooldown(current_model, 3600.0)
                        break
                    if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                        cd_sec = 3600.0 if ("PerDay" in err_str or "requests per day" in err_str.lower()) else 60.0
                        self._set_model_cooldown(current_model, cd_sec)
                        break
                    if ("503" in err_str or "UNAVAILABLE" in err_str) and attempt == 0:
                        backoff = 1.5
                        print(
                            f"⏳ Gemini transient demand spike encountered. Backing off {backoff:.1f}s before retry..."
                        )
                        time.sleep(backoff)
                        continue
                    if any(k in err_str for k in ("503", "UNAVAILABLE", "504", "DEADLINE_EXCEEDED", "timed out")):
                        self._set_model_cooldown(current_model, self.TRANSIENT_COOLDOWN_SECONDS)
                    break

        raise last_error or RuntimeError("Gemini failed to generate tailored bullets.")

    def generate_company_tailored_bullets(
        self, company_name: str, job_description: str, profile: ResumeProfile, company_vault: list[dict]
    ) -> list[str]:
        if not self.is_available():
            raise RuntimeError("Gemini API key not configured or client unavailable.")

        prompt = COMPANY_SCOPED_STAR_PROMPT.format(
            candidate_name=profile.personal_details.full_name,
            company_name=company_name,
            company_vault_text=str(company_vault),
            job_description=job_description,
        )

        models_to_try = self._build_models_to_try()

        last_error = None
        for current_model in models_to_try:
            if self._is_model_in_cooldown(current_model):
                continue
            for attempt in range(2):
                self._pace_request()
                start_time = time.time()
                try:
                    response = self._call_generate_content_with_timeout(
                        model=current_model,
                        contents=prompt,
                        config={
                            "temperature": 0.0,
                            "response_mime_type": "application/json",
                            "response_schema": TailoredBulletsResponse,
                        },
                    )
                    duration_ms = (time.time() - start_time) * 1000.0
                    parsed = TailoredBulletsResponse.model_validate_json(response.text)
                    bullets = parsed.tailored_bullets
                    log_llm_request(
                        "Gemini",
                        current_model,
                        f"generate_company_tailored_bullets[{company_name}]",
                        "SUCCESS",
                        duration_ms,
                        details=f"bullets={len(bullets)}",
                    )
                    print(
                        f"✅ [Gemini] Successfully tailored {len(bullets)} bullets for {company_name} in {duration_ms:.0f}ms (model: {current_model})"
                    )
                    return bullets
                except Exception as e:
                    last_error = e
                    duration_ms = (time.time() - start_time) * 1000.0
                    err_str = str(e)
                    log_llm_request(
                        "Gemini",
                        current_model,
                        f"generate_company_tailored_bullets[{company_name}]",
                        "FAILED",
                        duration_ms,
                        details=err_str[:250].replace("\n", " "),
                    )
                    print(
                        f"⚠️ [Gemini] Attempt {attempt + 1} failed on {current_model} for {company_name}: {err_str[:120]}"
                    )
                    if "404" in err_str or "NOT_FOUND" in err_str:
                        self._set_model_cooldown(current_model, 3600.0)
                        break
                    if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                        cd_sec = 3600.0 if ("PerDay" in err_str or "requests per day" in err_str.lower()) else 60.0
                        self._set_model_cooldown(current_model, cd_sec)
                        break
                    if ("503" in err_str or "UNAVAILABLE" in err_str) and attempt == 0:
                        backoff = 1.5
                        print(
                            f"⏳ Gemini transient demand spike encountered. Backing off {backoff:.1f}s before retry..."
                        )
                        time.sleep(backoff)
                        continue
                    if any(k in err_str for k in ("503", "UNAVAILABLE", "504", "DEADLINE_EXCEEDED", "timed out")):
                        self._set_model_cooldown(current_model, self.TRANSIENT_COOLDOWN_SECONDS)
                    break

        raise last_error or RuntimeError(f"Gemini failed to generate tailored bullets for {company_name}.")

    def generate_multi_company_tailored_bullets(
        self, company_vaults: dict[str, list[dict]], job_description: str, profile: ResumeProfile
    ) -> dict[str, list[str]]:
        if not self.is_available():
            raise RuntimeError("Gemini API key not configured or client unavailable.")

        vault_sections = []
        for comp_name, c_vault in company_vaults.items():
            vault_sections.append(f"--- COMPANY: {comp_name} ---\n{c_vault}")
        multi_vault_text = "\n\n".join(vault_sections)

        prompt = MULTI_COMPANY_SCOPED_STAR_PROMPT.format(
            candidate_name=profile.personal_details.full_name,
            multi_company_vault_text=multi_vault_text,
            job_description=job_description,
        )

        models_to_try = self._build_models_to_try()

        comp_names_label = "+".join(company_vaults.keys())
        last_error = None
        for current_model in models_to_try:
            if self._is_model_in_cooldown(current_model):
                continue
            for attempt in range(2):
                self._pace_request()
                start_time = time.time()
                try:
                    response = self._call_generate_content_with_timeout(
                        model=current_model,
                        contents=prompt,
                        config={
                            "temperature": 0.0,
                            "response_mime_type": "application/json",
                            "response_schema": MultiCompanyTailoredBulletsResponse,
                        },
                    )
                    duration_ms = (time.time() - start_time) * 1000.0
                    parsed = MultiCompanyTailoredBulletsResponse.model_validate_json(response.text)
                    result_map: dict[str, list[str]] = {}
                    for sec in parsed.companies:
                        c_key = sec.company_name.strip()
                        norm_key = "Value Labs" if "value" in c_key.lower() else c_key
                        result_map[norm_key] = sec.tailored_bullets
                    total_b = sum(len(v) for v in result_map.values())
                    log_llm_request(
                        "Gemini",
                        current_model,
                        f"generate_multi_company_tailored_bullets[{comp_names_label}]",
                        "SUCCESS",
                        duration_ms,
                        details=f"companies={len(result_map)},bullets={total_b}",
                    )
                    print(
                        f"✅ [Gemini] Single-pass tailored {total_b} bullets across {len(result_map)} companies ({comp_names_label}) in {duration_ms:.0f}ms (model: {current_model})"
                    )
                    return result_map
                except Exception as e:
                    last_error = e
                    duration_ms = (time.time() - start_time) * 1000.0
                    err_str = str(e)
                    log_llm_request(
                        "Gemini",
                        current_model,
                        f"generate_multi_company_tailored_bullets[{comp_names_label}]",
                        "FAILED",
                        duration_ms,
                        details=err_str[:250].replace("\n", " "),
                    )
                    print(
                        f"⚠️ [Gemini] Attempt {attempt + 1} failed on {current_model} for [{comp_names_label}]: {err_str[:120]}"
                    )
                    if "404" in err_str or "NOT_FOUND" in err_str:
                        self._set_model_cooldown(current_model, 3600.0)
                        break
                    if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                        cd_sec = 3600.0 if ("PerDay" in err_str or "requests per day" in err_str.lower()) else 60.0
                        self._set_model_cooldown(current_model, cd_sec)
                        break
                    if ("503" in err_str or "UNAVAILABLE" in err_str) and attempt == 0:
                        backoff = 1.5
                        print(
                            f"⏳ Gemini transient demand spike encountered. Backing off {backoff:.1f}s before retry..."
                        )
                        time.sleep(backoff)
                        continue
                    if any(k in err_str for k in ("503", "UNAVAILABLE", "504", "DEADLINE_EXCEEDED", "timed out")):
                        self._set_model_cooldown(current_model, self.TRANSIENT_COOLDOWN_SECONDS)
                    break

        raise last_error or RuntimeError(f"Gemini failed to generate multi-company bullets for {comp_names_label}.")

    def answer_screening_question(self, question: str, profile: ResumeProfile) -> str:
        if not self.is_available():
            raise RuntimeError("Gemini API key not configured or client unavailable.")

        prompt = f"""
        Answer the following recruiter screening question concisely and factually based ONLY on the candidate profile.

        Question: {question}

        Candidate Profile:
        Name: {profile.personal_details.full_name}
        Experience: {profile.get_total_experience_years()} years in SDET, API & UI Automation.
        Key Skills: {list(profile.skills_matrix.keys()) if isinstance(profile.skills_matrix, dict) else profile.skills_matrix}
        Location: {profile.personal_details.location}

        Return a direct, professional 1-2 sentence response.
        """

        self._pace_request()
        start_time = time.time()
        try:
            response = self.client.models.generate_content(
                model=self.model_name,
                contents=prompt,
                config={
                    "temperature": 0.0,
                    "response_mime_type": "application/json",
                    "response_schema": ScreeningAnswerResponse,
                },
            )
            duration_ms = (time.time() - start_time) * 1000.0
            parsed = ScreeningAnswerResponse.model_validate_json(response.text)
            log_llm_request(
                "Gemini",
                self.model_name,
                "answer_screening_question",
                "SUCCESS",
                duration_ms,
                details=f"ans_len={len(parsed.answer)}",
            )
            return parsed.answer
        except Exception as e:
            duration_ms = (time.time() - start_time) * 1000.0
            log_llm_request(
                "Gemini",
                self.model_name,
                "answer_screening_question",
                "FAILED",
                duration_ms,
                details=str(e)[:250].replace("\n", " "),
            )
            raise

    def translate_notes(self, raw_notes: str) -> list[dict]:
        if not self.is_available():
            raise RuntimeError("Gemini API key not configured or client unavailable.")

        prompt = TRANSLATION_PROMPT.format(raw_notes=raw_notes)
        self._pace_request()
        start_time = time.time()
        try:
            response = self.client.models.generate_content(
                model=self.model_name,
                contents=prompt,
                config={
                    "temperature": 0.0,
                    "response_mime_type": "application/json",
                    "response_schema": ParsedKnowledgeResponse,
                },
            )
            duration_ms = (time.time() - start_time) * 1000.0
            parsed = ParsedKnowledgeResponse.model_validate_json(response.text)
            achievements = [item.model_dump() for item in parsed.achievements]
            log_llm_request(
                "Gemini",
                self.model_name,
                "translate_notes",
                "SUCCESS",
                duration_ms,
                details=f"items={len(achievements)}",
            )
            return achievements
        except Exception as e:
            duration_ms = (time.time() - start_time) * 1000.0
            log_llm_request(
                "Gemini",
                self.model_name,
                "translate_notes",
                "FAILED",
                duration_ms,
                details=str(e)[:250].replace("\n", " "),
            )
            raise


class OllamaLLMProvider(LLMProvider):
    _cooldown_until: ClassVar[float] = 0.0

    def __init__(self, model_name: str = "qwen2.5:7b"):
        self.model_name = model_name

    def generate_tailored_bullets(
        self, job_description: str, profile: ResumeProfile, master_vault: list[dict] | None = None
    ) -> list[str]:
        if time.time() < OllamaLLMProvider._cooldown_until:
            raise RuntimeError("Ollama is in connection cooldown.")
        import ollama

        vault_source = master_vault if master_vault else [exp.achievements for exp in profile.experience_history]

        prompt = GROUNDED_STAR_PROMPT.format(
            candidate_name=profile.personal_details.full_name,
            candidate_summary=profile.personal_details.summary,
            candidate_vault_text=str(vault_source),
            job_description=job_description,
        )

        start_time = time.time()
        try:
            response = ollama.chat(
                model=self.model_name,
                messages=[{"role": "user", "content": prompt}],
                options={"temperature": 0.0},
                format=TailoredBulletsResponse.model_json_schema(),
            )
            duration_ms = (time.time() - start_time) * 1000.0
            parsed = TailoredBulletsResponse.model_validate_json(response["message"]["content"])
            log_llm_request(
                "Ollama",
                self.model_name,
                "generate_tailored_bullets",
                "SUCCESS",
                duration_ms,
                details=f"bullets={len(parsed.tailored_bullets)}",
            )
            return parsed.tailored_bullets
        except Exception as e:
            if "connect to ollama" in str(e).lower():
                OllamaLLMProvider._cooldown_until = time.time() + 300.0
            duration_ms = (time.time() - start_time) * 1000.0
            log_llm_request(
                "Ollama",
                self.model_name,
                "generate_tailored_bullets",
                "FAILED",
                duration_ms,
                details=str(e)[:250].replace("\n", " "),
            )
            raise

    def generate_company_tailored_bullets(
        self, company_name: str, job_description: str, profile: ResumeProfile, company_vault: list[dict]
    ) -> list[str]:
        if time.time() < OllamaLLMProvider._cooldown_until:
            raise RuntimeError("Ollama is in connection cooldown.")
        import ollama

        prompt = COMPANY_SCOPED_STAR_PROMPT.format(
            candidate_name=profile.personal_details.full_name,
            company_name=company_name,
            company_vault_text=str(company_vault),
            job_description=job_description,
        )

        start_time = time.time()
        try:
            response = ollama.chat(
                model=self.model_name,
                messages=[{"role": "user", "content": prompt}],
                options={"temperature": 0.0},
                format=TailoredBulletsResponse.model_json_schema(),
            )
            duration_ms = (time.time() - start_time) * 1000.0
            parsed = TailoredBulletsResponse.model_validate_json(response["message"]["content"])
            log_llm_request(
                "Ollama",
                self.model_name,
                f"generate_company_tailored_bullets[{company_name}]",
                "SUCCESS",
                duration_ms,
                details=f"bullets={len(parsed.tailored_bullets)}",
            )
            return parsed.tailored_bullets
        except Exception as e:
            if "connect to ollama" in str(e).lower():
                OllamaLLMProvider._cooldown_until = time.time() + 300.0
            duration_ms = (time.time() - start_time) * 1000.0
            log_llm_request(
                "Ollama",
                self.model_name,
                f"generate_company_tailored_bullets[{company_name}]",
                "FAILED",
                duration_ms,
                details=str(e)[:250].replace("\n", " "),
            )
            raise

    def answer_screening_question(self, question: str, profile: ResumeProfile) -> str:
        import ollama

        prompt = f"""
        Question: {question}
        Candidate: {profile.personal_details.full_name}, {profile.get_total_experience_years()} years SDET experience.
        Return JSON matching schema: {{"answer": "Your 1-2 sentence answer."}}
        """

        start_time = time.time()
        try:
            response = ollama.chat(
                model=self.model_name,
                messages=[{"role": "user", "content": prompt}],
                options={"temperature": 0.0},
                format=ScreeningAnswerResponse.model_json_schema(),
            )
            duration_ms = (time.time() - start_time) * 1000.0
            parsed = ScreeningAnswerResponse.model_validate_json(response["message"]["content"])
            log_llm_request(
                "Ollama",
                self.model_name,
                "answer_screening_question",
                "SUCCESS",
                duration_ms,
                details=f"ans_len={len(parsed.answer)}",
            )
            return parsed.answer
        except Exception as e:
            duration_ms = (time.time() - start_time) * 1000.0
            log_llm_request(
                "Ollama",
                self.model_name,
                "answer_screening_question",
                "FAILED",
                duration_ms,
                details=str(e)[:250].replace("\n", " "),
            )
            raise

    def translate_notes(self, raw_notes: str) -> list[dict]:
        import ollama

        prompt = TRANSLATION_PROMPT.format(raw_notes=raw_notes)
        start_time = time.time()
        try:
            response = ollama.chat(
                model=self.model_name,
                messages=[{"role": "user", "content": prompt}],
                options={"temperature": 0.0},
                format=ParsedKnowledgeResponse.model_json_schema(),
            )
            duration_ms = (time.time() - start_time) * 1000.0
            parsed = ParsedKnowledgeResponse.model_validate_json(response["message"]["content"])
            achievements = [item.model_dump() for item in parsed.achievements]
            log_llm_request(
                "Ollama",
                self.model_name,
                "translate_notes",
                "SUCCESS",
                duration_ms,
                details=f"items={len(achievements)}",
            )
            return achievements
        except Exception as e:
            duration_ms = (time.time() - start_time) * 1000.0
            log_llm_request(
                "Ollama",
                self.model_name,
                "translate_notes",
                "FAILED",
                duration_ms,
                details=str(e)[:250].replace("\n", " "),
            )
            raise


class HybridLLMProvider(LLMProvider):
    """
    Primary: Gemini Free Tier (models/gemini-flash-lite-latest) with 4-second rate pacer, circuit breaker, and request logging.
    Fallback: Local Ollama (qwen2.5:7b) if Gemini encounters persistent network outages.
    """

    def __init__(self, model_name: str | None = None, context_window_limit: int | None = None):
        self.gemini = GeminiLLMProvider(model_name=model_name, context_window_limit=context_window_limit)
        self.ollama = OllamaLLMProvider()

    def generate_tailored_bullets(
        self, job_description: str, profile: ResumeProfile, master_vault: list[dict] | None = None
    ) -> list[str]:
        if self.gemini.is_available():
            try:
                print("✨ Using Primary Gemini API Provider...")
                return self.gemini.generate_tailored_bullets(job_description, profile, master_vault=master_vault)
            except Exception as e:
                print(f"⚠️ Gemini API failed: {e}. Falling back to Ollama...")

        try:
            print("🦙 Using Local Ollama Fallback Provider...")
            return self.ollama.generate_tailored_bullets(job_description, profile, master_vault=master_vault)
        except Exception as e_ollama:
            print(f"⚠️ Local Ollama also failed: {e_ollama}")
            raise

    def generate_company_tailored_bullets(
        self, company_name: str, job_description: str, profile: ResumeProfile, company_vault: list[dict]
    ) -> list[str]:
        if self.gemini.is_available():
            try:
                print(f"✨ Using Primary Gemini API Provider for {company_name}...")
                return self.gemini.generate_company_tailored_bullets(
                    company_name, job_description, profile, company_vault
                )
            except Exception as e:
                print(f"⚠️ Gemini API failed for {company_name}: {e}. Falling back to Ollama...")

        try:
            print(f"🦙 Using Local Ollama Fallback Provider for {company_name}...")
            return self.ollama.generate_company_tailored_bullets(company_name, job_description, profile, company_vault)
        except Exception as e_ollama:
            print(f"⚠️ Local Ollama also failed for {company_name}: {e_ollama}")
            raise

    def generate_multi_company_tailored_bullets(
        self, company_vaults: dict[str, list[dict]], job_description: str, profile: ResumeProfile
    ) -> dict[str, list[str]]:
        comp_label = "+".join(company_vaults.keys())
        if self.gemini.is_available():
            try:
                print(f"✨ Using Primary Gemini API Provider (Single-Pass Multi-Company: {comp_label})...")
                return self.gemini.generate_multi_company_tailored_bullets(company_vaults, job_description, profile)
            except Exception as e:
                print(f"⚠️ Gemini Multi-Company API failed for {comp_label}: {e}. Falling back to Ollama...")

        return {
            comp_name: self.ollama.generate_company_tailored_bullets(comp_name, job_description, profile, vault)
            for comp_name, vault in company_vaults.items()
        }

    def answer_screening_question(self, question: str, profile: ResumeProfile) -> str:
        if self.gemini.is_available():
            try:
                return self.gemini.answer_screening_question(question, profile)
            except Exception:
                pass
        return self.ollama.answer_screening_question(question, profile)

    def translate_notes(self, raw_notes: str) -> list[dict]:
        if self.gemini.is_available():
            try:
                print("✨ Translating candidate notes via Gemini API...")
                return self.gemini.translate_notes(raw_notes)
            except Exception as e:
                print(f"⚠️ Gemini Translation failed: {e}. Falling back to Ollama...")

        try:
            print("🦙 Translating candidate notes via Local Ollama...")
            return self.ollama.translate_notes(raw_notes)
        except Exception as e_ollama:
            print(f"⚠️ Ollama Translation failed: {e_ollama}")
            raise
