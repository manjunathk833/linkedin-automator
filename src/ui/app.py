from __future__ import annotations

import json
import os
import re
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

app = FastAPI(title="User Approval Gate")

_ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "testserver", "test"})


def _extract_host_only(raw_host: str) -> str:
    val = str(raw_host or "").strip().lower()
    if val.startswith("["):
        return val.split("]", 1)[0].lstrip("[")
    return val.split(":", 1)[0]


@app.middleware("http")
async def localhost_security_middleware(request: Request, call_next):
    """
    Defends the local Command Center against DNS rebinding and cross-site browser CSRF
    while preserving full compatibility with localhost/127.0.0.1 and FastAPI TestClient (`testserver`).
    """
    host_header = request.headers.get("host", "")
    if host_header:
        host_only = _extract_host_only(host_header)
        if host_only not in _ALLOWED_LOCAL_HOSTS:
            return JSONResponse(status_code=403, content={"detail": "Forbidden non-local Host header"})

    if request.method.upper() in ("POST", "PUT", "DELETE", "PATCH"):
        sec_fetch = request.headers.get("sec-fetch-site", "").strip().lower()
        if sec_fetch == "cross-site":
            return JSONResponse(status_code=403, content={"detail": "Forbidden cross-site mutation"})
        origin = request.headers.get("origin", "").strip()
        if origin and origin.lower() != "null":
            from urllib.parse import urlparse

            origin_host = (urlparse(origin).hostname or "").lower()
            if origin_host not in _ALLOWED_LOCAL_HOSTS:
                return JSONResponse(status_code=403, content={"detail": "Forbidden cross-origin mutation"})

    return await call_next(request)


@app.middleware("http")
async def add_no_cache_headers(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
        response.headers["Pragma"] = "no-cache"
    return response


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.abspath(os.path.join(BASE_DIR, "..", "..", "data"))
PENDING_DIR = os.path.join(DATA_DIR, "pending_queue")
APPROVED_DIR = os.path.join(DATA_DIR, "approved_queue")
RESUMES_DIR = os.path.join(DATA_DIR, "resumes")
MASTER_PROFILE_PATH = os.path.join(DATA_DIR, "resume_profile.json")
CANDIDATE_DATA_PATH = os.path.join(DATA_DIR, "profile", "candidate_master_data.json")
STANDARD_PDF_PATH = os.path.join(RESUMES_DIR, "Manjunath_HK_Standard_Resume.pdf")

os.makedirs(PENDING_DIR, exist_ok=True)
os.makedirs(APPROVED_DIR, exist_ok=True)
os.makedirs(RESUMES_DIR, exist_ok=True)

app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))


def _latest_pdf_template_mtime() -> float:
    """Returns latest mtime across PDF generator & templates so cached PDFs invalidate on template updates."""
    pdf_engine_dir = os.path.abspath(os.path.join(BASE_DIR, "..", "pdf_engine"))
    template_files = (
        os.path.join(pdf_engine_dir, "generator.py"),
        os.path.join(pdf_engine_dir, "templates", "resume.html.j2"),
        os.path.join(pdf_engine_dir, "templates", "style.css"),
    )
    return max((os.path.getmtime(p) for p in template_files if os.path.exists(p)), default=0.0)


async def get_or_create_standard_pdf() -> str:
    """Compiles and caches the candidate's canonical base resume PDF."""
    from src.pdf_engine.generator import PDFGenerator
    from src.resume_store.models import ResumeProfile

    need_generate = False
    if not os.path.exists(STANDARD_PDF_PATH):
        need_generate = True
    else:
        src_mtime = max(
            os.path.getmtime(MASTER_PROFILE_PATH) if os.path.exists(MASTER_PROFILE_PATH) else 0.0,
            _latest_pdf_template_mtime(),
        )
        if src_mtime > os.path.getmtime(STANDARD_PDF_PATH):
            need_generate = True

    if need_generate:
        with open(MASTER_PROFILE_PATH, "r", encoding="utf-8") as f:
            std_data = json.load(f)
        profile = ResumeProfile(**std_data)
        generator = PDFGenerator()
        await generator.generate_pdf_async(profile, STANDARD_PDF_PATH)

    return STANDARD_PDF_PATH


def get_candidate_name_slug(payload: dict | None = None) -> str:
    """Extracts a clean, professional candidate name slug (e.g., 'Manjunath_HK')."""
    if payload:
        name = payload.get("tailored_resume", {}).get("personal_details", {}).get("full_name")
        if name and name.strip():
            parts = name.strip().split()
            if len(parts) > 1:
                first = re.sub(r"[^a-zA-Z0-9]", "", parts[0])
                rest = "".join(re.sub(r"[^a-zA-Z0-9]", "", p) for p in parts[1:])
                return f"{first}_{rest}"
            return re.sub(r"[^a-zA-Z0-9]", "", name)

    if os.path.exists(CANDIDATE_DATA_PATH):
        try:
            with open(CANDIDATE_DATA_PATH, "r", encoding="utf-8") as f:
                cdata = json.load(f)
            personal = cdata.get("personal", {})
            first = personal.get("first_name", "").strip()
            last = personal.get("last_name", "").strip()
            if first and last:
                clean_first = re.sub(r"[^a-zA-Z0-9]", "", first)
                clean_last = re.sub(r"[^a-zA-Z0-9]", "", last)
                return f"{clean_first}_{clean_last}"
            full = personal.get("full_name", "").strip()
            if full:
                parts = full.split()
                if len(parts) > 1:
                    first = re.sub(r"[^a-zA-Z0-9]", "", parts[0])
                    rest = "".join(re.sub(r"[^a-zA-Z0-9]", "", p) for p in parts[1:])
                    return f"{first}_{rest}"
                return re.sub(r"[^a-zA-Z0-9]", "", full)
        except Exception:
            pass

    return "Manjunath_HK"


def extract_company_slug(job_id: str, payload: dict | None = None) -> str:
    """Extracts a clean company name slug (e.g. 'Coinbase', 'Zapier', 'Spotify')."""
    if payload:
        comp = payload.get("job_details", {}).get("company", "").strip()
        if comp and comp.lower() not in ("unknown", "unknown company"):
            clean = re.sub(r"[^a-zA-Z0-9]+", "_", comp).strip("_")
            return clean

    tokens = job_id.split("_")
    if len(tokens) >= 3 and tokens[0].lower() in ("greenhouse", "lever", "ashby", "workday"):
        clean = re.sub(r"[^a-zA-Z0-9]+", "_", tokens[1]).strip("_")
        return clean.capitalize()
    return "Company"


def extract_job_token(job_id: str) -> str:
    """Extracts a clean, short job token (e.g. '8095207' or first 8 chars of uuid)."""
    tokens = job_id.split("_")
    raw_token = tokens[-1] if tokens else job_id
    clean = re.sub(r"[^a-zA-Z0-9]", "", raw_token)
    if len(clean) > 8:
        return clean[:8]
    return clean or "ref"


def generate_professional_resume_filename(job_id: str, payload: dict | None = None) -> str:
    """Generates standard recruiter-friendly resume filename e.g. Manjunath_HK_Coinbase_8095207_Resume.pdf."""
    cand = get_candidate_name_slug(payload)
    comp = extract_company_slug(job_id, payload)
    tok = extract_job_token(job_id)
    return f"{cand}_{comp}_{tok}_Resume.pdf"


def resolve_job_pdf_path(job_id: str, payload: dict | None = None) -> tuple[str, str]:
    """
    Resolves the actual PDF path and display filename on disk for a job.
    Supports both professional candidate-named resumes and legacy {job_id}_resume.pdf.
    Returns (pdf_path, pdf_filename).
    """
    # 1. If payload contains an existing generated_pdf_path that exists on disk, use it
    if payload and payload.get("generated_pdf_path"):
        gen_path = payload["generated_pdf_path"]
        if os.path.exists(gen_path):
            return gen_path, os.path.basename(gen_path)

    # 2. Check if approved JSON file has generated_pdf_path
    approved_json = os.path.join(APPROVED_DIR, f"{job_id}.json")
    if os.path.exists(approved_json):
        try:
            with open(approved_json, "r", encoding="utf-8") as f:
                saved_payload = json.load(f)
            saved_pdf = saved_payload.get("generated_pdf_path")
            if saved_pdf and os.path.exists(saved_pdf):
                return saved_pdf, os.path.basename(saved_pdf)
        except Exception:
            pass

    search_dirs = [APPROVED_DIR, RESUMES_DIR]
    target_filename = generate_professional_resume_filename(job_id, payload)

    # 3. Check for modern candidate-named resume file in search directories
    for sdir in search_dirs:
        if os.path.exists(sdir):
            target_path = os.path.join(sdir, target_filename)
            if os.path.exists(target_path):
                return target_path, target_filename

    # 4. Check for pattern match in search directories using the job token
    token = extract_job_token(job_id)
    for sdir in search_dirs:
        if os.path.exists(sdir):
            for fname in os.listdir(sdir):
                if fname.endswith(".pdf") and (token in fname or job_id in fname):
                    found_path = os.path.join(sdir, fname)
                    return found_path, fname

    # 5. Fallback to legacy path for backward compatibility
    legacy_filename = f"{job_id}_resume.pdf"
    for sdir in search_dirs:
        if os.path.exists(sdir):
            legacy_path = os.path.join(sdir, legacy_filename)
            if os.path.exists(legacy_path):
                return legacy_path, legacy_filename

    return os.path.join(APPROVED_DIR, legacy_filename), legacy_filename


def extract_job_experience(text: str) -> str:
    """Extracts required experience in years (e.g. '5+ years' or '6–8 years')."""
    if not text:
        return "Not specified"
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
    for m in re.finditer(r"(\d+)(?:\s*(?:\+|-\s*(\d+)|to\s*(\d+)))?\s*years?", text, re.IGNORECASE):
        start_idx = max(0, m.start() - 40)
        end_idx = min(len(text), m.end() + 40)
        snippet = text[start_idx:end_idx].lower()

        if any(kw in snippet for kw in context_keywords):
            val1 = int(m.group(1))
            val2 = int(m.group(2) or m.group(3)) if (m.group(2) or m.group(3)) else None
            if 0 < val1 < 30:
                if val2 and 0 < val2 < 30:
                    years.append(f"{min(val1, val2)}–{max(val1, val2)} years")
                else:
                    years.append(f"{val1}+ years")

    if years:
        return years[0]
    return "Not specified"


def classify_job_location(location: str, description: str = "") -> dict:
    """Classifies job location to detect US-only or non-India geographic restrictions vs India eligibility."""
    loc_clean = (location or "").strip()
    loc_lower = loc_clean.lower()
    desc_lower = description.lower() if description else ""

    # 1. India / Bengaluru check
    india_terms = [
        "bengaluru",
        "bangalore",
        "india",
        "karnataka",
        "mumbai",
        "delhi",
        "gurgaon",
        "hyderabad",
        "pune",
        "chennai",
    ]
    if any(term in loc_lower for term in india_terms):
        return {
            "location_text": loc_clean or "Bengaluru, India",
            "is_us_only": False,
            "is_india": True,
            "badge_type": "success",
            "badge_label": "🇮🇳 Bengaluru / India Eligible",
        }

    # 2. Explicit US-Only / North America / Non-India check
    us_terms = [
        "usa",
        "united states",
        "u.s.",
        "remote - usa",
        "remote - us",
        "us remote",
        "usa remote",
        "san francisco",
        "new york",
        "seattle",
        "austin",
        "chicago",
        "california",
        "texas",
        "washington",
        "ny",
        "ca",
        "canada",
        "toronto",
        "vancouver",
        "uk",
        "united kingdom",
        "london",
        "europe",
        "emea",
    ]
    is_us = any(re.search(rf"\b{re.escape(term)}\b", loc_lower) for term in us_terms)

    # Check description for US-only restrictions if location is ambiguous
    if not is_us and (
        "only open to candidates in the us" in desc_lower
        or "must be located in the united states" in desc_lower
        or "authorized to work in the us without sponsorship" in desc_lower
    ):
        is_us = True

    if is_us:
        return {
            "location_text": loc_clean or "US / Non-India Location",
            "is_us_only": True,
            "is_india": False,
            "badge_type": "warning",
            "badge_label": "⚠️ US / Non-India Location",
        }

    # 3. Global / Worldwide Remote
    if "worldwide" in loc_lower or "anywhere" in loc_lower or "global" in loc_lower:
        return {
            "location_text": loc_clean or "Worldwide Remote",
            "is_us_only": False,
            "is_india": True,
            "badge_type": "info",
            "badge_label": "🌐 Worldwide Remote Eligible",
        }

    # Default Remote or unverified location
    if "remote" in loc_lower:
        return {
            "location_text": loc_clean,
            "is_us_only": False,
            "is_india": False,
            "badge_type": "neutral",
            "badge_label": "📍 Remote (Check Eligibility)",
        }

    return {
        "location_text": loc_clean or "Not specified",
        "is_us_only": False,
        "is_india": False,
        "badge_type": "neutral",
        "badge_label": f"📍 {loc_clean}" if loc_clean else "📍 Location Not Specified",
    }


def extract_salary_estimate(job_details: dict) -> str:
    """Extracts salary range from job details or description text."""
    if not isinstance(job_details, dict):
        return "Competitive"
    if job_details.get("salary_range"):
        return str(job_details["salary_range"])

    desc = job_details.get("description") or job_details.get("requirements") or ""
    m = re.search(
        r"(\$\s*[\d,]+(?:\s*[kK])?\s*(?:—|-|to)\s*\$\s*[\d,]+(?:\s*[kK])?(?:\s*(?:USD|CAD))?)",
        desc,
    )
    if m:
        return m.group(1).strip()
    m_inr = re.search(
        r"((?:₹|INR)\s*[\d,]+(?:\s*(?:L|LPA))?\s*(?:—|-|to)\s*(?:₹|INR)?\s*[\d,]+(?:\s*(?:L|LPA))?)",
        desc,
    )
    if m_inr:
        return m_inr.group(1).strip()

    return "Competitive"


def normalize_job_source_metadata(payload: dict[str, Any]) -> tuple[str, str]:
    """
    Infers and normalizes the authentic source and application_type for a job payload.
    Provides retro-compatibility for historical files lacking explicit 'source' tags.
    Returns:
        (source, application_type)
        e.g. ("linkedin", "EASY_APPLY"), ("linkedin", "LINKEDIN_EXTERNAL"),
             ("greenhouse", "ATS_GREENHOUSE"), ("lever", "ATS_LEVER"),
             ("ashby", "ATS_ASHBY"), ("workday", "ATS_WORKDAY").
    """
    if not isinstance(payload, dict):
        return ("ats", "ATS")

    raw_source = str(payload.get("source") or "").strip().lower()
    app_type = str(payload.get("application_type") or "").strip().upper()
    job_id = str(payload.get("job_id") or payload.get("id") or "").strip().lower()
    url = str(payload.get("url") or payload.get("job_url") or "").strip().lower()

    global_remote_sources = (
        "mercor",
        "alignerr",
        "jobicy",
        "arbeitnow",
        "remoteok",
        "himalayas",
        "wwr",
        "workingnomads",
        "remotive",
        "global_remote",
    )

    # 1. Infer platform source
    if (
        raw_source in ("greenhouse", "lever", "ashby", "workday", "hirist", "instahyre")
        or raw_source in global_remote_sources
    ):
        source = raw_source
    elif any(job_id.startswith(f"{gr}_") for gr in global_remote_sources):
        source = next(gr for gr in global_remote_sources if job_id.startswith(f"{gr}_"))
    elif raw_source == "linkedin":
        source = "linkedin"
    elif (
        "greenhouse" in raw_source
        or job_id.startswith("greenhouse_")
        or "greenhouse.io" in url
        or app_type == "ATS_GREENHOUSE"
    ):
        source = "greenhouse"
    elif "lever" in raw_source or job_id.startswith("lever_") or "lever.co" in url or app_type == "ATS_LEVER":
        source = "lever"
    elif "ashby" in raw_source or job_id.startswith("ashby_") or "ashbyhq.com" in url or app_type == "ATS_ASHBY":
        source = "ashby"
    elif (
        "workday" in raw_source
        or job_id.startswith("workday_")
        or "myworkdayjobs.com" in url
        or "workday" in url
        or app_type == "ATS_WORKDAY"
    ):
        source = "workday"
    elif (
        "hirist" in raw_source
        or job_id.startswith("hirist_")
        or "hirist.tech" in url
        or "hirist.com" in url
        or app_type == "ATS_HIRIST"
    ):
        source = "hirist"
    elif (
        "instahyre" in raw_source
        or job_id.startswith("instahyre_")
        or "instahyre.com" in url
        or app_type == "ATS_INSTAHYRE"
    ):
        source = "instahyre"
    elif "amazon" in raw_source or job_id.startswith("amazon_") or "amazon.jobs" in url:
        source = "amazon"
    elif (
        "eightfold" in raw_source
        or job_id.startswith("eightfold_")
        or "eightfold.ai" in url
        or "careers.microsoft.com" in url
    ):
        source = "eightfold"
    elif "apple" in raw_source or job_id.startswith("apple_") or "jobs.apple.com" in url:
        source = "apple"
    elif "google" in raw_source or job_id.startswith("google_") or "google.com/about/careers" in url:
        source = "google"
    elif "comeet" in raw_source or job_id.startswith("comeet_") or "comeet.com" in url:
        source = "comeet"
    elif (
        "linkedin" in raw_source
        or job_id.startswith("p1_job_")
        or job_id.isdigit()
        or "linkedin.com" in url
        or app_type in ("EASY_APPLY", "LINKEDIN_EXTERNAL")
    ):
        source = "linkedin"
    else:
        source = raw_source if raw_source and raw_source not in ("ats", "manual", "manual_takeover") else "ats"

    # 2. Infer & normalize application_type
    if source == "linkedin":
        if app_type not in ("EASY_APPLY", "LINKEDIN_EXTERNAL"):
            app_type = "EASY_APPLY"
    elif source == "greenhouse":
        if not app_type or app_type in ("ATS", "UNKNOWN"):
            app_type = "ATS_GREENHOUSE"
    elif source == "lever":
        if not app_type or app_type in ("ATS", "UNKNOWN"):
            app_type = "ATS_LEVER"
    elif source == "ashby":
        if not app_type or app_type in ("ATS", "UNKNOWN"):
            app_type = "ATS_ASHBY"
    elif source == "workday":
        if not app_type or app_type in ("ATS", "UNKNOWN"):
            app_type = "ATS_WORKDAY"
    elif source == "hirist":
        if not app_type or app_type in ("ATS", "UNKNOWN"):
            app_type = "ATS_HIRIST"
    elif source == "instahyre":
        if not app_type or app_type in ("ATS", "UNKNOWN"):
            app_type = "ATS_INSTAHYRE"
    elif source in global_remote_sources:
        if not app_type or app_type in ("ATS", "UNKNOWN") or not app_type.startswith("GLOBAL_"):
            app_type = f"GLOBAL_{source.upper()}"
    elif not app_type:
        app_type = "ATS"

    return (source, app_type)


def compute_resume_diff(payload: dict, master_profile: dict) -> dict:
    """Injects is_tailored diff flags into payload experience history achievements."""
    master_exp_map = {}
    for m_exp in master_profile.get("experience_history", []):
        company_norm = m_exp.get("company", "").strip().lower()
        role_norm = m_exp.get("role", "").strip().lower()
        master_exp_map[(company_norm, role_norm)] = m_exp.get("achievements", [])

    tailored_resume = payload.get("tailored_resume", {})
    for exp in tailored_resume.get("experience_history", []):
        c_norm = exp.get("company", "").strip().lower()
        r_norm = exp.get("role", "").strip().lower()

        base_bullets = []
        for (m_c, _m_r), bullets in master_exp_map.items():
            if m_c in c_norm or c_norm in m_c or r_norm in _m_r or _m_r in r_norm:
                base_bullets = bullets
                break

        achievements = exp.get("achievements", [])
        diff_bullets = []
        for idx, ach in enumerate(achievements):
            is_tailored = ach not in base_bullets
            diff_bullets.append({"text": ach, "is_tailored": is_tailored})
        exp["achievements_diff"] = diff_bullets

    return payload


@app.get("/", response_class=HTMLResponse)
async def read_root(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")


@app.get("/api/pending-jobs")
async def get_pending_jobs():
    master_profile = {}
    if os.path.exists(MASTER_PROFILE_PATH):
        try:
            with open(MASTER_PROFILE_PATH, "r") as f:
                master_profile = json.load(f)
        except Exception as e:
            print(f"⚠️ Error reading master profile: {e}")

    # Lazy-init tailorer only if needed
    _tailorer = None

    def get_tailorer():
        nonlocal _tailorer
        if _tailorer is None:
            from src.tailor.resume_tailorer import ResumeTailorer

            _tailorer = ResumeTailorer(use_ai=False)
        return _tailorer

    from src.storage.database import ApplicationDatabase

    db = ApplicationDatabase()
    applied_job_ids = db.get_applied_job_ids()

    jobs = []
    if os.path.exists(PENDING_DIR):
        for filename in os.listdir(PENDING_DIR):
            if filename.endswith(".json"):
                job_id_from_name = filename.replace(".json", "")
                file_path = os.path.join(PENDING_DIR, filename)

                # Check if job was already applied in the database; if so, purge and skip!
                if job_id_from_name in applied_job_ids:
                    print(f"🧹 Purging already applied job {job_id_from_name} from pending queue...")
                    try:
                        os.remove(file_path)
                    except Exception:
                        pass
                    continue

                try:
                    with open(file_path, "r") as f:
                        raw_payload = json.load(f)

                    payload_job_id = raw_payload.get("job_id") or job_id_from_name
                    if payload_job_id in applied_job_ids:
                        print(f"🧹 Purging already applied job {payload_job_id} from pending queue...")
                        try:
                            os.remove(file_path)
                        except Exception:
                            pass
                        continue

                    # On-demand tailoring fallback: if tailored_resume is missing, tailor now
                    if "tailored_resume" not in raw_payload:
                        jd = raw_payload.get("job_details", {})
                        # Ensure requirements text exists for keyword matching
                        if not jd.get("requirements") and jd.get("description"):
                            clean = re.sub(r"<[^>]+>", " ", jd["description"])
                            clean = (
                                clean.replace("&amp;", "&")
                                .replace("&nbsp;", " ")
                                .replace("&lt;", "<")
                                .replace("&gt;", ">")
                            )
                            clean = re.sub(r"\s+", " ", clean).strip()
                            jd["requirements"] = clean[:2000]

                        tailorer = get_tailorer()
                        raw_payload = tailorer.tailor_job_payload(raw_payload)

                        # Persist back so we don't re-tailor on every refresh
                        with open(file_path, "w") as fw:
                            json.dump(raw_payload, fw, indent=2)

                    diff_payload = compute_resume_diff(raw_payload, master_profile)

                    # Enrich metadata for upfront review
                    jd = raw_payload.get("job_details", {})
                    req_text = jd.get("requirements") or jd.get("description") or ""

                    diff_payload["experience_required"] = extract_job_experience(req_text)
                    diff_payload["location_info"] = classify_job_location(
                        jd.get("location", ""), jd.get("description", "")
                    )
                    diff_payload["salary_estimate"] = extract_salary_estimate(jd)
                    diff_payload["direct_link"] = raw_payload.get("url") or raw_payload.get("job_url") or ""
                    norm_source, norm_app_type = normalize_job_source_metadata(raw_payload)
                    raw_payload["source"] = norm_source
                    raw_payload["application_type"] = norm_app_type
                    diff_payload["source"] = norm_source
                    diff_payload["application_type"] = norm_app_type
                    diff_payload["source_platform"] = norm_source.upper()
                    diff_payload["discovery_track"] = raw_payload.get("discovery_track")
                    diff_payload["is_usd_eor_remote"] = bool(
                        raw_payload.get("is_usd_eor_remote") or jd.get("is_usd_eor_remote")
                    )
                    if raw_payload.get("routing_strategy"):
                        diff_payload["routing_strategy"] = raw_payload.get("routing_strategy")
                    if raw_payload.get("freshness_badge"):
                        diff_payload["freshness_badge"] = raw_payload.get("freshness_badge")

                    # Dream Org, Company Tier, Referral SLA & Fortress Top-30 / FY Unlock priority resolution
                    from src.ingestion.filters import classify_company_tier
                    from src.tailor.referral_generator import (
                        InterviewRouter,
                        classify_fortress_company,
                        is_high_roi_referral_org,
                    )

                    comp_name = jd.get("company", "")
                    fortress_info = classify_fortress_company(comp_name)
                    is_dream = bool(
                        raw_payload.get("is_dream_org") or jd.get("is_dream_org") or fortress_info["is_fortress_org"]
                    )
                    if not is_dream and comp_name and db.is_dream_company(comp_name):
                        is_dream = True
                    raw_payload["is_dream_org"] = is_dream
                    diff_payload["is_dream_org"] = is_dream
                    diff_payload["is_fortress_org"] = fortress_info["is_fortress_org"]
                    diff_payload["fortress_rank"] = fortress_info["fortress_rank"]
                    diff_payload["fy_unlock_wave"] = fortress_info["fy_unlock_wave"]
                    diff_payload["fortress_badge"] = fortress_info["fortress_badge"]
                    raw_slug = str(raw_payload.get("company_slug") or raw_payload.get("slug") or "")
                    c_tier = (
                        raw_payload.get("company_tier")
                        or classify_company_tier(comp_name, norm_source, slug=raw_slug)[0]
                    )
                    diff_payload["company_tier"] = c_tier

                    is_high_roi, hold_label, is_f_t0 = is_high_roi_referral_org(comp_name)
                    if is_high_roi:
                        sla_info = db.evaluate_referral_sla_status(
                            job_id=str(raw_payload.get("job_id") or ""),
                            company_name=comp_name,
                            is_fortress=is_f_t0,
                            queued_since_ts=os.path.getmtime(file_path),
                        )
                        diff_payload["referral_sla"] = {"hold_label": hold_label, **sla_info}
                    else:
                        diff_payload["referral_sla"] = None

                    routing_strat = raw_payload.get("routing_strategy")
                    if not isinstance(routing_strat, dict) or "is_fortress_org" not in routing_strat:
                        routing_strat = InterviewRouter.classify_job_strategy(raw_payload)
                    diff_payload["routing_strategy"] = routing_strat
                    diff_payload["priority_boost"] = int(routing_strat.get("priority_boost") or 0)

                    diff_payload["standard_resume"] = master_profile
                    diff_payload["standard_pdf_url"] = "/api/pdf/standard"
                    diff_payload["preview_pdf_url"] = f"/api/pdf/preview/{raw_payload.get('job_id')}"

                    jobs.append(diff_payload)
                except Exception as e:
                    print(f"Error reading {filename}: {e}")

    # Sort pending queue so 60-day-friendly Top-30 Fortress GCCs & FY-Unlocked roles surface first
    jobs.sort(
        key=lambda j: (
            1 if j.get("is_fortress_org") else 0,
            int(j.get("priority_boost") or 0),
            1 if j.get("is_usd_eor_remote") else 0,
            1 if j.get("is_dream_org") else 0,
        ),
        reverse=True,
    )

    approved_count = 0
    if os.path.exists(APPROVED_DIR):
        approved_count = len(
            [f for f in os.listdir(APPROVED_DIR) if f.endswith(".json") and not f.endswith("_resume.json")]
        )
    return {"jobs": jobs, "approved_count": approved_count}


def coerce_easy_apply_answers(ea: dict) -> dict:
    """Gracefully coerces easy apply form field inputs to expected types."""
    if not isinstance(ea, dict):
        return {}
    res = dict(ea)

    # Int fields (salary bounds)
    for int_field in ["salary_expectations_min", "salary_expectations_max"]:
        val = res.get(int_field)
        if val is None or val == "":
            res[int_field] = None
        else:
            try:
                res[int_field] = int(val)
            except (ValueError, TypeError):
                res[int_field] = None

    # Non-nullable string fields
    for str_field in ["notice_period", "current_location", "salary_currency"]:
        val = res.get(str_field)
        if val is None:
            res[str_field] = ""
        else:
            res[str_field] = str(val).strip()

    # Nullable string fields
    for opt_str_field in [
        "start_date_available",
        "clearance_level",
        "highest_education_level",
        "gender",
        "race_ethnicity",
        "veteran_status",
        "disability_status",
        "cover_letter_default",
    ]:
        val = res.get(opt_str_field)
        if val is not None:
            val_str = str(val).strip()
            res[opt_str_field] = val_str if val_str != "" else None

    # Boolean fields
    for bool_field in ["sponsorship_needed", "willing_to_relocate"]:
        val = res.get(bool_field)
        if isinstance(val, str):
            res[bool_field] = val.lower() in ("true", "1", "yes")
        elif val is not None:
            res[bool_field] = bool(val)

    # Work preference enum
    from src.resume_store.models import WorkPreference

    wp = res.get("work_preference")
    if isinstance(wp, str):
        try:
            res["work_preference"] = WorkPreference(wp.lower())
        except ValueError:
            res["work_preference"] = WorkPreference.FLEXIBLE

    return res


@app.post("/api/approve/{job_id}")
async def approve_job(job_id: str, payload: dict):
    from src.pdf_engine.generator import PDFGenerator
    from src.resume_store.models import ResumeProfile

    approved_path = os.path.join(APPROVED_DIR, f"{job_id}.json")
    pending_path = os.path.join(PENDING_DIR, f"{job_id}.json")
    try:
        if os.path.exists(pending_path):
            try:
                with open(pending_path, "r", encoding="utf-8") as pf:
                    pending_data = json.load(pf)
                for k, v in pending_data.items():
                    if k not in payload or payload[k] in (None, {}, ""):
                        payload[k] = v
            except Exception:
                pass
        resume_choice = payload.get("resume_choice", "tailored").lower()
        if resume_choice not in ["tailored", "standard"]:
            resume_choice = "tailored"

        print(f"Approving job {job_id} using '{resume_choice}' resume...")

        generator = PDFGenerator()
        pdf_filename = generate_professional_resume_filename(job_id, payload)
        pdf_path = os.path.join(APPROVED_DIR, pdf_filename)

        if resume_choice == "standard":
            with open(MASTER_PROFILE_PATH, "r", encoding="utf-8") as f:
                std_data = json.load(f)
            profile = ResumeProfile(**std_data)
            payload["chosen_resume_version"] = "standard"
            payload["approved_resume"] = std_data
        else:
            tailored_resume = payload.get("tailored_resume", {})
            if "easy_apply_answers" in tailored_resume:
                tailored_resume["easy_apply_answers"] = coerce_easy_apply_answers(tailored_resume["easy_apply_answers"])
            profile = ResumeProfile(**tailored_resume)
            payload["chosen_resume_version"] = "tailored"
            payload["approved_resume"] = tailored_resume

        await generator.generate_pdf_async(profile, pdf_path)
        payload["generated_pdf_path"] = pdf_path
        print(f"PDF generated at {pdf_path} (version: {payload['chosen_resume_version']})")

        with open(approved_path, "w") as f:
            json.dump(payload, f, indent=2)

        # Cleanly remove from pending queue once approved
        pending_path = os.path.join(PENDING_DIR, f"{job_id}.json")
        if os.path.exists(pending_path):
            os.remove(pending_path)

        return {
            "status": "success",
            "message": f"Job {job_id} approved with {payload['chosen_resume_version']} resume.",
            "path": approved_path,
            "pdf_path": payload.get("generated_pdf_path"),
            "chosen_resume_version": payload.get("chosen_resume_version", "tailored"),
        }
    except Exception as e:
        import traceback

        traceback.print_exc()
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/reject/{job_id}")
async def reject_job(job_id: str):
    pending_path = os.path.join(PENDING_DIR, f"{job_id}.json")
    if os.path.exists(pending_path):
        os.remove(pending_path)
    return {"status": "success", "message": f"Job {job_id} rejected."}


@app.post("/api/autofill/{job_id}")
async def autofill_job(job_id: str):
    from src.autofill.ats_filler import ATSAssistedFiller
    from src.autofill.governor import ApplicationGovernor
    from src.autofill.linkedin_filler import LinkedInAssistedFiller
    from src.storage.database import ApplicationDatabase

    # Enforce daily budget governor (≤200 applications/day)
    governor = ApplicationGovernor()
    budget = governor.check_budget()
    if not budget["allowed"]:
        raise HTTPException(status_code=429, detail=budget["message"])

    pending_file = os.path.join(PENDING_DIR, f"{job_id}.json")
    approved_file = os.path.join(APPROVED_DIR, f"{job_id}.json")
    target_file = pending_file if os.path.exists(pending_file) else approved_file

    if not os.path.exists(target_file):
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found in queues")

    with open(target_file, "r", encoding="utf-8") as f:
        job_data = json.load(f)

    job_url = job_data.get("url") or job_data.get("job_url") or f"https://www.linkedin.com/jobs/view/{job_id}/"
    app_type = job_data.get("application_type", "EASY_APPLY")
    pdf_path, _ = resolve_job_pdf_path(job_id, job_data)

    company_name = job_data.get("job_details", {}).get("company", "")
    job_title = job_data.get("job_details", {}).get("title", "")
    external_url = job_data.get("job_details", {}).get("external_url")

    # Routing logic:
    # 1. Direct external ATS link or ATS application type
    if ("ATS" in str(app_type) and "LINKEDIN" not in str(app_type)) or any(
        ats in job_url.lower() for ats in ["greenhouse", "lever", "ashby", "myworkdayjobs", "coinbase", "databricks"]
    ):
        ats_filler = ATSAssistedFiller(headless=False)
        result = await ats_filler.autofill_ats_application(
            job_url, pdf_path, company=company_name, job_id=job_id, job_title=job_title
        )
    # 2. LinkedIn External Apply (navigates to LinkedIn, clicks external apply, captures ATS popup)
    elif app_type == "LINKEDIN_EXTERNAL" or (app_type != "EASY_APPLY" and "linkedin.com" in job_url.lower()):
        ats_filler = ATSAssistedFiller(headless=False)
        if external_url and external_url.startswith("http"):
            result = await ats_filler.autofill_ats_application(
                external_url, pdf_path, company=company_name, job_id=job_id, job_title=job_title
            )
        else:
            result = await ats_filler.autofill_linkedin_external(
                job_url, pdf_path, company=company_name, job_id=job_id, job_title=job_title
            )
    # 3. LinkedIn Easy Apply
    else:
        li_filler = LinkedInAssistedFiller(headless=False)
        result = await li_filler.autofill_easy_apply(job_url, pdf_path, job_id=job_id, company=company_name)

    # Record application audit event
    if result.get("status") in ("ready_for_review", "applied", "success", "manual_takeover_activated"):
        db = ApplicationDatabase()
        job_details = job_data.get("job_details", {})
        norm_source, _ = normalize_job_source_metadata(job_data)
        raw_track = job_data.get("discovery_track") if isinstance(job_data.get("discovery_track"), str) else None
        raw_channel = (
            job_data.get("discovery_channel")
            if isinstance(job_data.get("discovery_channel"), str)
            else (job_data.get("channel") if isinstance(job_data.get("channel"), str) else None)
        )
        db.record_application(
            job_id=job_id,
            source=norm_source,
            company_name=job_details.get("company", "Unknown"),
            job_title=job_details.get("title", "Unknown"),
            job_url=job_url,
            resume_path=pdf_path or "",
            tailored_data=job_data.get("tailored_resume", {}),
            status="copilot_launched",
            discovery_track=raw_track,
            discovery_channel=raw_channel,
        )

    fields_n = result.get("fields_filled", 0)
    resume_ok = result.get("resume_attached", False)
    attach_str = "with PDF resume attached" if resume_ok else ""
    return {
        "status": "success",
        "result": result,
        "remaining_today": budget["remaining"] - 1,
        "message": f"Copilot active for {company_name or job_id}: {fields_n} fields pre-filled {attach_str}. Review in Chrome.",
    }


@app.post("/api/autofill/manual/{job_id}")
async def manual_apply_job(job_id: str):
    from src.autofill.ats_filler import ATSAssistedFiller
    from src.autofill.governor import ApplicationGovernor
    from src.storage.database import ApplicationDatabase

    # Enforce daily budget governor
    governor = ApplicationGovernor()
    budget = governor.check_budget()
    if not budget["allowed"]:
        raise HTTPException(status_code=429, detail=budget["message"])

    pending_file = os.path.join(PENDING_DIR, f"{job_id}.json")
    approved_file = os.path.join(APPROVED_DIR, f"{job_id}.json")
    target_file = pending_file if os.path.exists(pending_file) else approved_file

    if not os.path.exists(target_file):
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found in queues")

    with open(target_file, "r", encoding="utf-8") as f:
        job_data = json.load(f)

    job_url = job_data.get("url") or job_data.get("job_url") or f"https://www.linkedin.com/jobs/view/{job_id}/"
    pdf_path, _ = resolve_job_pdf_path(job_id, job_data)

    job_details = job_data.get("job_details", {})
    company_name = job_details.get("company", "")
    job_title = job_details.get("title", "")
    external_url = job_details.get("external_url")

    target_url = external_url if (external_url and external_url.startswith("http")) else job_url

    ats_filler = ATSAssistedFiller(headless=False)
    result = await ats_filler.launch_manual_takeover(
        job_url=target_url,
        resume_pdf_path=pdf_path,
        company=company_name,
        job_id=job_id,
        job_title=job_title,
    )

    norm_source, _ = normalize_job_source_metadata(job_data)
    raw_track = job_data.get("discovery_track") if isinstance(job_data.get("discovery_track"), str) else None
    raw_channel = (
        job_data.get("discovery_channel")
        if isinstance(job_data.get("discovery_channel"), str)
        else (job_data.get("channel") if isinstance(job_data.get("channel"), str) else None)
    )
    db = ApplicationDatabase()
    db.record_application(
        job_id=job_id,
        source=norm_source,
        company_name=company_name or "Unknown",
        job_title=job_title or "Unknown",
        job_url=target_url,
        resume_path=pdf_path or "",
        tailored_data=job_data.get("tailored_resume", {}),
        status="manual_takeover_opened",
        discovery_track=raw_track,
        discovery_channel=raw_channel,
    )

    return {
        "status": "success",
        "result": result,
        "remaining_today": budget["remaining"] - 1,
        "message": f"Manual Apply opened for {company_name or job_id}. Headful Chrome is open with Candidate Reference Card.",
    }


@app.get("/api/autofill/events/stream")
async def stream_autofill_events():
    """Streams real-time structured autofill events via Server-Sent Events (SSE)."""
    import asyncio

    from fastapi.responses import StreamingResponse

    from src.autofill.autofill_logger import AutofillLogger

    async def event_generator():
        queue: asyncio.Queue = asyncio.Queue()

        def _listener(evt: dict[str, Any]):
            queue.put_nowait(evt)

        logger = AutofillLogger.get_logger()
        logger.subscribe(_listener)
        try:
            yield 'data: {"type": "PING", "message": "connected"}\n\n'
            while True:
                try:
                    evt_data = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {json.dumps(evt_data)}\n\n"
                except asyncio.TimeoutError:
                    yield 'data: {"type": "KEEPALIVE"}\n\n'
        finally:
            logger.unsubscribe(_listener)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.get("/api/autofill/audit")
async def get_autofill_audit(limit: int = 20):
    from src.autofill.autofill_logger import AutofillLogger

    return AutofillLogger.get_logger().get_audit_summary(limit=limit)


def clean_approved_queue_temp_data():
    """
    Removes all temp files from data/approved_queue/ for jobs that are already marked applied,
    or orphaned PDFs whose JSON payload is missing.
    """
    if not os.path.exists(APPROVED_DIR):
        return
    from src.storage.database import ApplicationDatabase

    applied_ids = ApplicationDatabase().get_applied_job_ids()

    active_pdf_names = set()
    for fname in os.listdir(APPROVED_DIR):
        if fname == ".gitkeep":
            continue
        fpath = os.path.join(APPROVED_DIR, fname)
        if fname.endswith(".json"):
            jid = fname.replace(".json", "")
            if jid in applied_ids:
                try:
                    os.remove(fpath)
                except Exception:
                    pass
            else:
                try:
                    with open(fpath, "r", encoding="utf-8") as fp:
                        jp = json.load(fp)
                    _, p_name = resolve_job_pdf_path(jid, jp)
                    active_pdf_names.add(p_name)
                    active_pdf_names.add(f"{jid}_resume.pdf")
                except Exception:
                    pass

    for fname in os.listdir(APPROVED_DIR):
        if fname == ".gitkeep":
            continue
        if fname.endswith(".pdf") and fname not in active_pdf_names:
            try:
                os.remove(os.path.join(APPROVED_DIR, fname))
            except Exception:
                pass


@app.post("/api/approved/cleanup")
async def cleanup_approved_queue():
    """Manual trigger to clean up all orphaned temp files in data/approved_queue/."""
    clean_approved_queue_temp_data()
    return {"status": "success", "message": "Approved queue temporary data cleaned."}


@app.get("/api/tracking/verify/{job_id}")
async def verify_job_submission(job_id: str):
    """Audits log and visual evidence to verify if job submission was confirmed."""
    from src.autofill.autofill_verifier import SubmissionVerifier

    return SubmissionVerifier.verify_submission(job_id)


@app.post("/api/tracking/mark-applied/{job_id}")
async def mark_job_applied(job_id: str, force: bool = False):
    """Marks a job as APPLIED in SQLite database, archives PDF to resumes dir, and purges all temp data.
    Enforces log-grounded submission verification: rejects unverified applications with HTTP 412
    unless force=True is explicitly supplied for manual human override.
    """
    import shutil

    from src.autofill.autofill_verifier import SubmissionVerifier
    from src.storage.database import ApplicationDatabase

    # Enforce submission verification gate
    verif = SubmissionVerifier.verify_submission(job_id)
    if not verif.get("verified") and not force:
        raise HTTPException(
            status_code=412,
            detail={
                "error": "PRECONDITION_FAILED",
                "message": f"Cannot mark job {job_id} as applied: No verified SUBMISSION_CONFIRMED event found in autofill_events.jsonl. {verif.get('reason', '')}",
                "job_id": job_id,
                "hint": "Ensure application submission confirmation screen was displayed, or supply force=true for manual human override.",
            },
        )

    pending_file = os.path.join(PENDING_DIR, f"{job_id}.json")
    approved_file = os.path.join(APPROVED_DIR, f"{job_id}.json")
    target_file = pending_file if os.path.exists(pending_file) else approved_file

    job_data: dict[str, Any] = {}
    if os.path.exists(target_file):
        try:
            with open(target_file, "r", encoding="utf-8") as f:
                job_data = json.load(f)
        except Exception:
            pass

    job_details = job_data.get("job_details", {})
    company_name = job_details.get("company", "Unknown")
    job_title = job_details.get("title", "Senior SDET")
    job_url = job_data.get("url") or job_data.get("job_url") or f"https://www.linkedin.com/jobs/view/{job_id}/"
    pdf_path, pdf_filename = resolve_job_pdf_path(job_id, job_data) if job_data else ("", "")

    # Archive PDF into data/resumes/ so temp data in data/approved_queue/ can be purged completely
    os.makedirs(RESUMES_DIR, exist_ok=True)
    if pdf_path and os.path.exists(pdf_path):
        archived_pdf_path = os.path.join(RESUMES_DIR, pdf_filename)
        if os.path.abspath(pdf_path) != os.path.abspath(archived_pdf_path):
            try:
                shutil.copy2(pdf_path, archived_pdf_path)
            except Exception as e:
                print(f"Error copying PDF to resumes archive: {e}")
        if os.path.exists(archived_pdf_path):
            pdf_path = archived_pdf_path

    norm_source, _norm_app_type = normalize_job_source_metadata(job_data) if job_data else ("manual", "ATS")
    raw_track = job_data.get("discovery_track") if isinstance(job_data.get("discovery_track"), str) else None
    raw_channel = (
        job_data.get("discovery_channel")
        if isinstance(job_data.get("discovery_channel"), str)
        else (job_data.get("channel") if isinstance(job_data.get("channel"), str) else None)
    )
    inferred_mode = (
        "manual_override"
        if (force and not verif.get("verified"))
        else (job_data.get("application_mode") or "batch_autofill")
    )
    db = ApplicationDatabase()
    db.record_application(
        job_id=job_id,
        source=norm_source,
        company_name=company_name,
        job_title=job_title,
        job_url=job_url,
        resume_path=pdf_path or "",
        tailored_data=job_data.get("tailored_resume", {}),
        status="applied",
        discovery_track=raw_track,
        discovery_channel=raw_channel,
        application_mode=inferred_mode,
        funnel_stage="APPLIED",
    )

    # Purge file from pending queue
    if os.path.exists(pending_file):
        try:
            os.remove(pending_file)
        except Exception:
            pass

    # Purge file from approved queue
    if os.path.exists(approved_file):
        try:
            os.remove(approved_file)
        except Exception:
            pass

    # Purge any temp PDFs in approved_queue matching this job
    token = extract_job_token(job_id)
    if os.path.exists(APPROVED_DIR):
        for fname in os.listdir(APPROVED_DIR):
            if fname.endswith(".pdf") and (token in fname or job_id in fname):
                try:
                    os.remove(os.path.join(APPROVED_DIR, fname))
                except Exception:
                    pass

    # Run general cleanup for any orphaned temp data in approved queue
    clean_approved_queue_temp_data()

    # Record into processed_jobs deduplication ledger
    try:
        from src.scraper.job_finder import LinkedInJobFinder

        finder = LinkedInJobFinder()
        finder.mark_job_processed(job_id=job_id, company=company_name, title=job_title, status="APPLIED")
    except Exception:
        pass

    stats = db.get_application_stats()
    return {
        "status": "success",
        "message": f"Job {job_id} ({company_name}) marked as applied and moved to tracking.",
        "job_id": job_id,
        "stats": stats,
    }


@app.get("/api/tracking/applied")
async def get_applied_tracking(limit: int = 200, status: str | None = None):
    """Retrieves all tracked applications and summary KPIs from SQLite database."""
    from src.storage.database import ApplicationDatabase

    db = ApplicationDatabase()
    applications = db.get_all_applications(limit=limit, status_filter=status)
    for app_item in applications:
        curr_src = app_item.get("source")
        if not curr_src or curr_src in ("manual", "manual_takeover", "ATS", "ats"):
            inferred_src, inferred_app_type = normalize_job_source_metadata(app_item)
            if inferred_src and inferred_src != "ats":
                app_item["source"] = inferred_src
                app_item["application_type"] = inferred_app_type

    stats = db.get_application_stats()
    return {
        "status": "success",
        "total": len(applications),
        "applications": applications,
        "stats": stats,
    }


@app.delete("/api/tracking/{job_id}")
async def delete_tracked_job(job_id: str):
    """Deletes an application record from the tracking repository."""
    from src.storage.database import ApplicationDatabase

    db = ApplicationDatabase()
    deleted = db.delete_application(job_id)
    return {"status": "success" if deleted else "not_found", "job_id": job_id}


class StageUpdateRequest(BaseModel):
    stage: str
    notes: str | None = None
    recruiter_contact: str | None = None


@app.post("/api/tracking/update-stage/{job_id}")
async def update_job_funnel_stage(job_id: str, payload: StageUpdateRequest):
    """Updates the recruitment lifecycle funnel stage for a tracked application."""
    from src.storage.database import ApplicationDatabase

    db = ApplicationDatabase()
    updated = db.update_funnel_stage(
        job_id=job_id,
        new_stage=payload.stage,
        notes=payload.notes,
        recruiter_contact=payload.recruiter_contact,
    )
    if not updated:
        raise HTTPException(status_code=404, detail=f"Application {job_id} not found.")

    return {
        "status": "success",
        "job_id": job_id,
        "funnel_stage": payload.stage.upper().strip(),
        "stats": db.get_application_stats(),
    }


@app.get("/api/tracking/funnel-metrics")
async def get_funnel_metrics():
    """Retrieves conversion funnel analytics (stages, conversion rates, channel attribution)."""
    from src.storage.database import ApplicationDatabase

    db = ApplicationDatabase()
    return {
        "status": "success",
        "metrics": db.get_funnel_metrics(),
    }


@app.get("/api/approved-jobs")
async def get_approved_jobs():
    from src.autofill.governor import ApplicationGovernor
    from src.storage.database import ApplicationDatabase

    clean_approved_queue_temp_data()

    db = ApplicationDatabase()
    applied_job_ids = db.get_applied_job_ids()

    governor = ApplicationGovernor()
    budget = governor.check_budget()
    budget["used_today"] = budget.get("current_count", 0)

    approved_jobs = []
    if os.path.exists(APPROVED_DIR):
        files = [f for f in os.listdir(APPROVED_DIR) if f.endswith(".json") and not f.endswith("_resume.json")]
        # Sort by file mtime descending (most recently approved first)
        files.sort(key=lambda f: os.path.getmtime(os.path.join(APPROVED_DIR, f)), reverse=True)

        for filename in files:
            file_path = os.path.join(APPROVED_DIR, filename)
            job_id_from_name = filename.replace(".json", "")

            # Auto-purge if already marked as applied!
            if job_id_from_name in applied_job_ids:
                print(f"🧹 Purging already applied job {job_id_from_name} from approved queue...")
                try:
                    os.remove(file_path)
                except Exception:
                    pass
                continue

            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    payload = json.load(f)

                job_id = payload.get("job_id", job_id_from_name)
                if job_id in applied_job_ids:
                    print(f"🧹 Purging already applied job {job_id} from approved queue...")
                    try:
                        os.remove(file_path)
                    except Exception:
                        pass
                    continue
                jd = payload.get("job_details", {})
                pdf_path, pdf_filename = resolve_job_pdf_path(job_id, payload)

                norm_source, norm_app_type = normalize_job_source_metadata(payload)

                is_dream = bool(payload.get("is_dream_org") or jd.get("is_dream_org"))
                comp_name = jd.get("company", "Unknown Company")
                if not is_dream and comp_name:
                    is_dream = db.is_dream_company(comp_name)

                from src.ingestion.filters import classify_company_tier
                from src.tailor.referral_generator import is_high_roi_referral_org

                raw_slug = str(payload.get("company_slug") or payload.get("slug") or "")
                c_tier = payload.get("company_tier") or classify_company_tier(comp_name, norm_source, slug=raw_slug)[0]
                is_high_roi, hold_label, is_f_t0 = is_high_roi_referral_org(comp_name)
                referral_sla = None
                if is_high_roi:
                    sla_info = db.evaluate_referral_sla_status(
                        job_id=str(job_id),
                        company_name=comp_name,
                        is_fortress=is_f_t0,
                        queued_since_ts=os.path.getmtime(file_path),
                    )
                    referral_sla = {"hold_label": hold_label, **sla_info}

                approved_jobs.append(
                    {
                        "job_id": job_id,
                        "company": comp_name,
                        "title": jd.get("title", "Unknown Role"),
                        "location": jd.get("location", "Not specified"),
                        "source": norm_source,
                        "application_type": norm_app_type,
                        "is_dream_org": is_dream,
                        "company_tier": c_tier,
                        "referral_sla": referral_sla,
                        "job_url": payload.get("url") or payload.get("job_url", ""),
                        "matched_keywords": payload.get("matched_keywords", []),
                        "has_pdf": os.path.exists(pdf_path),
                        "pdf_filename": pdf_filename,
                        "approved_at": os.path.getmtime(file_path),
                    }
                )
            except Exception as e:
                print(f"Error reading approved job {filename}: {e}")

    return {
        "jobs": approved_jobs,
        "total_approved": len(approved_jobs),
        "budget": budget,
    }


@app.get("/api/pdf/standard")
async def get_standard_pdf():
    """Serves the compiled Standard Base Resume PDF from candidate canonical profile."""
    pdf_path = await get_or_create_standard_pdf()
    if not os.path.exists(pdf_path):
        raise HTTPException(status_code=404, detail="Standard resume PDF could not be generated")
    return FileResponse(
        path=pdf_path,
        media_type="application/pdf",
        filename="Manjunath_HK_Standard_Resume.pdf",
        content_disposition_type="inline",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@app.get("/api/pdf/preview/{job_id}")
async def get_preview_pdf(job_id: str, version: str = "tailored"):
    """Generates and serves a live preview PDF (tailored or standard) for a job."""
    if version.lower() == "standard":
        return await get_standard_pdf()

    # Look for job payload in pending_queue first, then approved_queue
    pending_file = os.path.join(PENDING_DIR, f"{job_id}.json")
    approved_file = os.path.join(APPROVED_DIR, f"{job_id}.json")
    target_file = pending_file if os.path.exists(pending_file) else approved_file

    if not os.path.exists(target_file):
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found for preview")

    with open(target_file, "r", encoding="utf-8") as f:
        job_data = json.load(f)

    tailored_resume = job_data.get("tailored_resume")
    if not tailored_resume:
        raise HTTPException(status_code=400, detail="Tailored resume not found in job payload")

    from src.pdf_engine.generator import PDFGenerator
    from src.resume_store.models import ResumeProfile

    preview_path = os.path.join(RESUMES_DIR, f"preview_{job_id}_tailored.pdf")

    # Re-generate if not cached, job file updated, or PDF template/CSS updated
    src_mtime = max(os.path.getmtime(target_file), _latest_pdf_template_mtime())
    need_gen = not os.path.exists(preview_path) or (src_mtime > os.path.getmtime(preview_path))
    if need_gen:
        t_copy = dict(tailored_resume)
        if "easy_apply_answers" in t_copy:
            t_copy["easy_apply_answers"] = coerce_easy_apply_answers(t_copy["easy_apply_answers"])
        profile = ResumeProfile(**t_copy)
        generator = PDFGenerator()
        await generator.generate_pdf_async(profile, preview_path)

    return FileResponse(
        path=preview_path,
        media_type="application/pdf",
        filename=f"Manjunath_HK_Preview_{job_id}_Tailored_Resume.pdf",
        content_disposition_type="inline",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@app.get("/api/pdf/{job_id}")
async def get_job_pdf(job_id: str):
    pdf_path, pdf_filename = resolve_job_pdf_path(job_id)
    if not os.path.exists(pdf_path):
        raise HTTPException(status_code=404, detail="Resume PDF not found for this job")

    tokens = pdf_filename.split("_")
    if len(tokens) >= 5 and tokens[-1].lower() == "resume.pdf":
        download_name = f"{tokens[0]}_{tokens[1]}_{tokens[2]}_Resume.pdf"
    else:
        download_name = pdf_filename

    return FileResponse(
        path=pdf_path,
        media_type="application/pdf",
        filename=download_name,
        content_disposition_type="inline",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@app.delete("/api/approved/{job_id}")
async def delete_approved_job(job_id: str):
    json_path = os.path.join(APPROVED_DIR, f"{job_id}.json")
    pdf_path, _ = resolve_job_pdf_path(job_id)

    deleted = False
    if os.path.exists(json_path):
        os.remove(json_path)
        deleted = True
    if os.path.exists(pdf_path):
        os.remove(pdf_path)

    legacy_pdf = os.path.join(APPROVED_DIR, f"{job_id}_resume.pdf")
    if os.path.exists(legacy_pdf):
        os.remove(legacy_pdf)

    if not deleted:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found in approved queue")

    return {"status": "success", "message": f"Job {job_id} removed from approved queue."}


@app.post("/api/discovery/run")
async def trigger_unified_discovery(
    source: str = "all",
    background_tasks: BackgroundTasks = None,
):
    """
    Triggers unified job search across ATS boards (Greenhouse, Lever, Ashby) and LinkedIn.
    Supports asynchronous execution from UI or CI/CD pipelines.
    """
    from main import load_config
    from src.pipeline.runner import JobSearchPipelineRunner

    config = load_config()

    async def _execute_discovery():
        runner = JobSearchPipelineRunner(config)
        await runner.run_search_stage(source=source)
        runner.run_filter_stage()

    if background_tasks:
        background_tasks.add_task(_execute_discovery)
        return {
            "status": "started",
            "message": f"Unified job discovery ({source}) initiated in background.",
            "source": source,
        }
    else:
        await _execute_discovery()
        return {
            "status": "success",
            "message": f"Unified job discovery ({source}) completed successfully.",
            "source": source,
        }


@app.get("/api/referral/generate/{job_id}")
@app.post("/api/referral/generate/{job_id}")
async def generate_referral_pack_endpoint(job_id: str, request: Request = None):
    """
    Generates a tailored referral reconnaissance pack (Connection note <300 chars,
    InMail <1000 chars, and targeted LinkedIn search URLs) citing exact Requisition ID.
    """
    from src.tailor.referral_generator import ReferralNoteGenerator

    recipient_name = "there"
    if request:
        try:
            body = await request.json()
            if isinstance(body, dict) and body.get("recipient_name"):
                recipient_name = body["recipient_name"].strip()
        except Exception:
            pass

    # Find job payload in pending or approved queues
    payload = None
    for qdir in [PENDING_DIR, APPROVED_DIR]:
        path = os.path.join(qdir, f"{job_id}.json")
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    payload = json.load(f)
                break
            except Exception:
                pass

    if not payload:
        # Check tracked_requisitions in SQLite
        from src.storage.database import ApplicationDatabase

        db = ApplicationDatabase()
        reqs = db.get_tracked_requisitions(limit=500)
        for r in reqs:
            if r.get("requisition_id") == job_id or job_id in (r.get("job_url") or ""):
                c_slug = r.get("company_slug", "")
                c_name = c_slug.replace("-", " ").replace("_", " ").title()
                cfg_path = os.path.join(DATA_DIR, "config", "target_companies.json")
                if os.path.exists(cfg_path):
                    try:
                        with open(cfg_path, "r", encoding="utf-8") as cfp:
                            t_cfg = json.load(cfp)
                            if isinstance(t_cfg, list):
                                for ent in t_cfg:
                                    if ent.get("slug") == c_slug:
                                        c_name = ent.get("name")
                                        break
                    except Exception:
                        pass

                payload = {
                    "job_id": job_id,
                    "company_name": c_name,
                    "job_title": r.get("job_title", ""),
                    "location": r.get("location", ""),
                    "url": r.get("job_url", ""),
                    "requisition_id": r.get("requisition_id", ""),
                }
                break

    if not payload:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found in queues or tracked requisitions.")

    pack = ReferralNoteGenerator.generate_referral_pack(payload, recipient_name=recipient_name)
    pack["job_id"] = job_id
    pack["is_dream_org"] = bool(payload.get("is_dream_org", True))

    # Attach any pre-scouted verified contacts from data/logs/referral_reconnaissance.json
    recon_file = os.path.join(DATA_DIR, "logs", "referral_reconnaissance.json")
    scouted_leads: list[dict] = []
    if os.path.exists(recon_file):
        try:
            with open(recon_file, "r", encoding="utf-8") as rf:
                recon_data = json.load(rf)
            comp_target = str(pack.get("company_name") or "").strip().lower()
            if isinstance(recon_data, dict) and comp_target:
                for comp_key, comp_entry in recon_data.items():
                    if comp_key.lower() in comp_target or comp_target in comp_key.lower():
                        if isinstance(comp_entry, dict):
                            scouted_leads = comp_entry.get("leads", [])
                        break
        except Exception:
            pass
    pack["scouted_leads"] = scouted_leads
    return {"status": "success", "referral_pack": pack}


@app.post("/api/referral/log")
async def log_referral_endpoint(request: Request):
    """Logs a generated or sent referral outreach attempt into SQLite."""
    from src.storage.database import ApplicationDatabase

    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON body")

    job_id = body.get("job_id")
    if not job_id:
        raise HTTPException(status_code=400, detail="job_id is required")

    db = ApplicationDatabase()
    outreach_id = db.log_referral_outreach(
        job_id=job_id,
        company_name=body.get("company_name", ""),
        job_title=body.get("job_title", ""),
        outreach_type=body.get("outreach_type", "connection_note"),
        note_content=body.get("note_content", ""),
        requisition_id=body.get("requisition_id"),
        contact_name=body.get("contact_name"),
        contact_title=body.get("contact_title"),
        contact_linkedin_url=body.get("contact_linkedin_url"),
        status=body.get("status", "SENT"),
    )
    return {"status": "success", "outreach_id": outreach_id}


@app.get("/api/referral/list")
async def list_referral_outreach_endpoint(status: str | None = None, limit: int = 100):
    """Retrieves all tracked referral outreach records from SQLite."""
    from src.storage.database import ApplicationDatabase

    db = ApplicationDatabase()
    records = db.get_referral_outreach(status=status, limit=limit)
    return {"status": "success", "records": records, "count": len(records)}


@app.post("/api/referral/update-status")
async def update_referral_status_endpoint(request: Request):
    """Updates the status and contact metadata of an existing referral outreach."""
    from src.storage.database import ApplicationDatabase

    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON body")

    outreach_id = body.get("outreach_id")
    status = body.get("status")
    if not outreach_id or not status:
        raise HTTPException(status_code=400, detail="outreach_id and status are required")

    db = ApplicationDatabase()
    updated = db.update_referral_status(
        outreach_id=outreach_id,
        status=status,
        contact_name=body.get("contact_name"),
        contact_title=body.get("contact_title"),
        contact_linkedin_url=body.get("contact_linkedin_url"),
    )
    if not updated:
        raise HTTPException(status_code=404, detail=f"Outreach record {outreach_id} not found")
    return {"status": "success", "outreach_id": outreach_id, "new_status": status}


# ==============================================================================
# Track 3: Recruiter, Lead & Peer Hiring Posts Endpoints
# ==============================================================================


@app.get("/api/posts")
async def get_hiring_posts_endpoint(
    limit: int = 50,
    status: str | None = None,
    dream_only: bool = False,
    fresh_only: bool = False,
    role_category: str | None = None,
    search: str | None = None,
):
    """Retrieves discovered hiring posts and aggregate stats from SQLite."""
    from src.storage.database import ApplicationDatabase

    db = ApplicationDatabase()
    posts = db.get_hiring_posts(
        limit=limit,
        status=status,
        dream_only=dream_only,
        fresh_only=fresh_only,
        role_category=role_category,
        search=search,
    )
    stats = db.get_hiring_posts_stats()
    return {"status": "success", "posts": posts, "count": len(posts), "stats": stats}


@app.post("/api/posts/discover")
async def trigger_post_discovery_endpoint(request: Request, background_tasks: BackgroundTasks):
    """Triggers automated post discovery across LinkedIn content search in the background."""
    from src.posts.post_tracker import LinkedInPostTracker

    body = {}
    try:
        body = await request.json()
    except Exception:
        pass

    date_filter = body.get("date_filter", "past-24h")
    max_scrolls = int(body.get("max_scrolls", 4))
    headless = bool(body.get("headless", True))

    async def _run_post_discovery():
        tracker = LinkedInPostTracker()
        await tracker.discover_posts(date_filter=date_filter, max_scrolls=max_scrolls, headless=headless)

    background_tasks.add_task(_run_post_discovery)
    return {
        "status": "started",
        "message": f"Post discovery initiated in background (date_filter: {date_filter}).",
    }


@app.post("/api/posts/status")
async def update_post_status_endpoint(request: Request):
    """Updates outreach status of a discovered post (e.g. DM_SENT, EMAIL_SENT, DISMISSED)."""
    from src.storage.database import ApplicationDatabase

    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON body")

    post_id = body.get("post_id")
    status = body.get("status")
    notes = body.get("notes")
    if not post_id or not status:
        raise HTTPException(status_code=400, detail="post_id and status are required")

    db = ApplicationDatabase()
    updated = db.update_hiring_post_status(post_id=post_id, status=status, notes=notes)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Post {post_id} not found")
    return {"status": "success", "post_id": post_id, "new_status": status}


@app.post("/api/posts/dm/{post_id}")
async def generate_post_dm_endpoint(post_id: str):
    """Regenerates or retrieves tailored DM note and InMail pitch for a post."""
    from src.posts.outreach_composer import PostOutreachComposer
    from src.storage.database import ApplicationDatabase

    db = ApplicationDatabase()
    target = db.get_hiring_post(post_id)
    if not target:
        raise HTTPException(status_code=404, detail=f"Post {post_id} not found")

    composer = PostOutreachComposer()
    dm_note = composer.generate_connection_note(target)
    inmail = composer.generate_inmail_pitch(target)

    emails = target.get("extracted_emails", [])
    email_draft = None
    if emails:
        email_draft = composer.generate_email_draft(target, emails[0])

    return {
        "status": "success",
        "post_id": post_id,
        "author_name": target.get("author_name"),
        "company_name": target.get("company_name"),
        "author_role_category": target.get("author_role_category"),
        "connection_note": dm_note,
        "inmail_pitch": inmail,
        "email_draft": email_draft,
    }


@app.delete("/api/posts/{post_id}")
async def delete_hiring_post_endpoint(post_id: str):
    """Deletes / dismisses a hiring post."""
    from src.storage.database import ApplicationDatabase

    db = ApplicationDatabase()
    deleted = db.delete_hiring_post(post_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Post {post_id} not found")
    return {"status": "success", "post_id": post_id, "message": "Post dismissed."}


@app.post("/api/ci-sync")
async def sync_ci_drops_endpoint(request: Request):
    """
    Onboards `<24h` fresh drops from `data/ci_inbox/latest_ci_drops.json` (or `origin/ci-job-drops`)
    into local SQLite `tracked_requisitions` and `data/pending_queue/` for Command Center review.
    """
    from src.ingestion.ci_sync import CISyncIngestor

    fetch_remote = False
    try:
        body = await request.json()
        if isinstance(body, dict):
            fetch_remote = bool(body.get("fetch_remote", False))
    except Exception:
        fetch_remote = False

    ingestor = CISyncIngestor(use_ai=False)
    return ingestor.sync_latest_drops(fetch_remote=fetch_remote, enforce_tier_gate=True)


class AvailabilityOverrideRequest(BaseModel):
    status: str = "employed_not_serving"
    last_working_day: str | None = None
    base_notice_days: int = 60
    holding_offer: bool = False
    reset: bool = False


AVAILABILITY_OVERRIDE_PATH = os.path.join(DATA_DIR, "profile", "availability_override.json")


@app.get("/api/config/sniper")
async def get_sniper_config_endpoint():
    """Returns live Tier-1 Sniper targeting configuration, routing SLA windows, and computed AvailabilityState."""
    from src.config import compute_effective_availability, load_app_config

    cfg = load_app_config(override_path=AVAILABILITY_OVERRIDE_PATH)
    avail = compute_effective_availability(cfg.availability)
    return {
        "status": "success",
        "targeting": {
            "mode": cfg.targeting.mode,
            "allowed_tiers": list(cfg.targeting.effective_allowed_tiers()),
            "min_daily_staging_floor": cfg.targeting.min_daily_staging_floor,
            "max_company_pages_per_run": cfg.targeting.max_company_pages_per_run,
            "allow_high_signal_ai_qa_unknown_orgs": cfg.targeting.allow_high_signal_ai_qa_unknown_orgs,
            "enable_hirist": cfg.targeting.enable_hirist,
            "enable_instahyre": cfg.targeting.enable_instahyre,
        },
        "routing": cfg.routing.model_dump(),
        "availability": avail.model_dump(),
        "availability_config": cfg.availability.model_dump(),
        "override_active": os.path.exists(AVAILABILITY_OVERRIDE_PATH),
    }


@app.post("/api/config/availability")
async def update_availability_override_endpoint(payload: AvailabilityOverrideRequest):
    """
    Updates the gitignored local availability overlay (`data/profile/availability_override.json`)
    so flipping `serving_notice` / `last_working_day` / `holding_offer` takes effect immediately across
    ATS autofill, Naukri Resdex, and outreach drafts without causing git conflicts on `config.yaml`.
    """
    import tempfile
    from datetime import date

    from src.config import (
        VALID_AVAILABILITY_STATUSES,
        clear_config_cache,
        compute_effective_availability,
        load_app_config,
    )

    if payload.reset:
        if os.path.exists(AVAILABILITY_OVERRIDE_PATH):
            os.remove(AVAILABILITY_OVERRIDE_PATH)
        clear_config_cache()
        cfg = load_app_config(override_path=AVAILABILITY_OVERRIDE_PATH)
        return {
            "status": "success",
            "reset": True,
            "override_active": False,
            "availability": compute_effective_availability(cfg.availability).model_dump(),
        }

    clean_status = (payload.status or "").strip().lower()
    if clean_status not in VALID_AVAILABILITY_STATUSES:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid availability status '{payload.status}'. Must be one of {VALID_AVAILABILITY_STATUSES}.",
        )

    lwd_clean: str | None = None
    if payload.last_working_day and str(payload.last_working_day).strip():
        raw_lwd = str(payload.last_working_day).strip()[:10]
        try:
            lwd_clean = date.fromisoformat(raw_lwd).isoformat()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="last_working_day must be YYYY-MM-DD") from exc

    ov_dir = os.path.dirname(AVAILABILITY_OVERRIDE_PATH)
    os.makedirs(ov_dir, exist_ok=True)
    override_doc = {
        "status": clean_status,
        "base_notice_days": max(0, min(120, int(payload.base_notice_days))),
        "last_working_day": lwd_clean,
        "holding_offer": bool(payload.holding_offer),
    }
    fd, tmp_ov = tempfile.mkstemp(prefix=".avail_ov_", suffix=".tmp", dir=ov_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(override_doc, fp, indent=2)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp_ov, AVAILABILITY_OVERRIDE_PATH)
    except Exception:
        if os.path.exists(tmp_ov):
            os.unlink(tmp_ov)
        raise

    clear_config_cache()
    cfg = load_app_config(override_path=AVAILABILITY_OVERRIDE_PATH)
    return {
        "status": "success",
        "override_active": True,
        "availability": compute_effective_availability(cfg.availability).model_dump(),
    }


@app.get("/api/referral/sla-status")
async def get_referral_sla_status_endpoint(company: str = ""):
    """Returns live 48h/72h Referral SLA hold & auto-graduation status across queues and SQLite outreach."""
    from src.storage.database import ApplicationDatabase

    summary = ApplicationDatabase().get_referral_sla_summary(
        approved_dir=APPROVED_DIR,
        pending_dir=PENDING_DIR,
        company_filter=company,
    )
    return {"status": "success", **summary}


class InterviewDndUpdateRequest(BaseModel):
    enabled: bool
    reason: str = "Interview / Prep focus mode"


@app.get("/api/system/health")
async def get_unified_system_health():
    """Returns unified 5-system health, Chrome RAM/tab metrics, Interview DND state, and autopilot scorecard."""
    from pathlib import Path

    from src.notifier.system_health import collect_system_health
    from src.storage.database import ApplicationDatabase

    data = collect_system_health(
        db=ApplicationDatabase(),
        pending_dir=Path(PENDING_DIR),
        approved_dir=Path(APPROVED_DIR),
    )
    return {"status": "success", **data}


@app.post("/api/system/interview-dnd")
async def toggle_interview_dnd(payload: InterviewDndUpdateRequest):
    """Toggles persistent Interview Do-Not-Disturb mode (`data/logs/.interview_dnd`)."""
    from src.notifier.system_health import set_interview_dnd_state

    state = set_interview_dnd_state(enabled=bool(payload.enabled), reason=payload.reason)
    return {"status": "success", "interview_dnd": state}
