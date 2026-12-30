"""
Multi-Friend Configurable 1,137-Org CI Career Portal Sniper Engine.

Design invariants:
1. Pure job search only — zero PII (emails, phone numbers, personal names, resumes, or autofill).
2. 100% isolated from owner Tier-1 Sniper (`daily_portal_sniper.yml`, `ci-job-drops`, `data/ci_inbox/`,
   `config.yaml`, `data/pending_queue/`, `data/app_database.db`).
3. 1 YAML file per profile (`config/friend_snipers/<profile_id>.yaml` + `_defaults.yaml`).
4. Dry-Run-First Lock enforced in code: every profile MUST carry a valid `dry_run_verified_at`
   date (`YYYY-MM-DD`) and `dry_run_summary.boards_tested > 0`.
5. Generates per-profile daily shareable docs: `latest.md`, `daily/YYYY-MM-DD.md` (+ cumulative
   same-day `daily/YYYY-MM-DD.json`), standalone `latest_report.html`, `latest_drops.csv`,
   `latest_drops.json`, and isolated `seen_ledger.json`.
"""

from __future__ import annotations

import asyncio
import csv
import html
import json
import os
import re
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from src.ingestion.ashby import AshbyCollector
from src.ingestion.extended_providers import (
    AmazonJobsCollector,
    AMDJibeCollector,
    AppleJobsCollector,
    AtlassianCareersCollector,
    ComeetCollector,
    EightfoldCollector,
    GoogleCareersCollector,
    OracleCloudHCMCollector,
    RecruiteeCollector,
    RipplingCollector,
    SmartRecruitersCollector,
    TalentBrewCollector,
    WorkableCollector,
)
from src.ingestion.filters import is_india_or_remote_location
from src.ingestion.global_remote_providers import GLOBAL_REMOTE_SOURCES, GlobalRemoteAggregatorCollector
from src.ingestion.greenhouse import GreenhouseCollector
from src.ingestion.lever import LeverCollector
from src.ingestion.portal_sniper import PortalSniperEngine
from src.ingestion.workday import WorkdayCollector
from src.storage.models import JobListing, TargetCompany

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_FRIEND_PROFILES_DIR = PROJECT_ROOT / "config" / "friend_snipers"
DEFAULT_TARGET_COMPANIES_PATH = PROJECT_ROOT / "data" / "config" / "target_companies.json"
DEFAULT_FRIEND_INBOX_ROOT = PROJECT_ROOT / "data" / "friend_ci_inbox"
IST_OFFSET = timedelta(hours=5, minutes=30)

# Zero-PII enforcement patterns
_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+\d{1,3}[\s-]?)?(?:\d[\s-]?){10,12}(?!\d)")
_FORBIDDEN_PII_KEYS = frozenset(
    {"email", "recipient", "recipient_email", "phone", "mobile", "friend_name", "person_name", "candidate_name"}
)
_PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# India-strict location patterns grounded in live 1,137-board dry run (eliminates Remote Sweden/Estonia/Islamabad/bare US Remote)
INDIA_STRICT_TOKEN_RE = re.compile(
    r"\b("
    r"india|bengaluru|bangalore|hyderabad|pune|mumbai|navi\s+mumbai|gurugram|gurgaon|noida|"
    r"new\s+delhi|delhi|chennai|kolkata|ahmedabad|kochi|coimbatore|jaipur|chandigarh|"
    r"ind[-,\s]|in,\s*ka|in,\s*ts|in,\s*mh|in,\s*tn|in,\s*dl|in,\s*hr|in,\s*up|apac"
    r")\b",
    re.IGNORECASE,
)
BENGALURU_OR_INDIA_REMOTE_RE = re.compile(
    r"\b(bengaluru|bangalore|in,\s*ka|remote\s*[-/,]\s*india|india\s*[-/,]\s*remote|remote\s*\(india\)|work\s+from\s+home\s*[-,]?\s*india)\b",
    re.IGNORECASE,
)
FOREIGN_CITY_OR_COUNTRY_RE = re.compile(
    r"\b("
    r"sweden|finland|estonia|cyprus|islamabad|lahore|pakistan|poland|germany|france|spain|"
    r"italy|netherlands|ireland|uk|united\s+kingdom|london|west\s+india\s+docks|canada|toronto|vancouver|brazil|"
    r"mexico|colombia|argentina|philippines|manila|singapore|australia|sydney|melbourne|"
    r"japan|tokyo|israel|tel\s+aviv|romania|ukraine|portugal|czech|austria|belgium|switzerland|"
    r"nyc|new\s+york|san\s+francisco|seattle|austin|boston|chicago|los\s+angeles|united\s+states|usa"
    r")\b|\(\s*(?:sf|ny|nyc|us|uk|eu)\s*\)",
    re.IGNORECASE,
)
WEST_INDIA_DOCKS_RE = re.compile(r"\bwest\s+india\s+docks\b", re.IGNORECASE)
EXPLICIT_INDIA_CITY_OR_COUNTRY_RE = re.compile(
    r"\b(india|bengaluru|bangalore|hyderabad|pune|mumbai|gurugram|gurgaon|noida|chennai|kolkata|delhi)\b",
    re.IGNORECASE,
)
GLOBAL_REMOTE_EXPLICIT_RE = re.compile(
    r"\b(worldwide|global\s+remote|remote\s*[-/,]\s*global|anywhere|remote\s*[-/,]\s*apac|apac\s+remote|remote\s*[-/,]\s*india)\b",
    re.IGNORECASE,
)
TRUE_SENIORITY_RE = re.compile(
    r"\b(senior|sr\.?|lead|staff|principal|group|head\s+of|iii|3|iv|4|ii|2|spm|gpm|dgm|"
    r"analytics\s+manager|manager[\s,-]+product\s+management|product\s+lead)\b",
    re.IGNORECASE,
)


def _assert_zero_pii_recursive(obj: Any, path: str = "root") -> None:
    """Recursively verifies a friend sniper config contains zero emails, phone numbers, or PII keys."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            key_low = str(k).strip().lower()
            if key_low in _FORBIDDEN_PII_KEYS:
                raise ValueError(f"Zero-PII Violation: forbidden key '{k}' at {path}")
            _assert_zero_pii_recursive(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _assert_zero_pii_recursive(item, f"{path}[{idx}]")
    elif isinstance(obj, str):
        if _EMAIL_RE.search(obj):
            raise ValueError(f"Zero-PII Violation: email address detected at {path}")
        if _PHONE_RE.search(obj):
            raise ValueError(f"Zero-PII Violation: phone number detected at {path}")


class DryRunSummary(BaseModel):
    """Empirical provenance metadata proving live no-code API dry run completed before profile creation."""

    boards_tested: int = Field(ge=1)
    boards_returning_jobs: int = Field(default=0, ge=0)
    raw_jobs_scanned: int = Field(default=0, ge=0)
    calibrated_open_matches: int = Field(default=0, ge=0)
    analytics_track_matches: int | None = None
    pm_track_matches: int | None = None
    false_positives_pruned: list[str] = Field(default_factory=list)


class FriendProfileSection(BaseModel):
    """Optional named section in the daily shareable doc (e.g., Data/Product Analytics vs PM)."""

    id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=140)
    include_title_patterns: list[str] = Field(min_length=1)

    @field_validator("include_title_patterns")
    @classmethod
    def _validate_regexes(cls, patterns: list[str]) -> list[str]:
        for pat in patterns:
            re.compile(pat, re.IGNORECASE)
        return patterns


class FriendProfileConfig(BaseModel):
    """Validated zero-PII configuration for one isolated Friend CI Sniper profile."""

    profile_id: str
    display_name: str
    role_summary: str = ""
    enabled: bool = True

    # Mandatory Dry-Run-First Provenance Lock
    dry_run_verified_at: str
    dry_run_summary: DryRunSummary

    # Company pool & freshness
    company_scope: Literal["exclude_denylist", "all_active_ats", "all_active_including_remote"] = "exclude_denylist"
    include_global_remote_feeds: bool = False
    max_age_hours: float = Field(default=24.0, gt=0.0, le=720.0)
    recent_window_days: float = Field(default=7.0, gt=0.0, le=30.0)

    # Location filtering
    location_mode: Literal[
        "india_strict",
        "bengaluru_or_remote",
        "india_or_remote",
        "global_remote",
        "any",
    ] = "india_strict"
    custom_locations: list[str] = Field(default_factory=list)

    # Performance tuning
    max_concurrency: int = Field(default=60, ge=1, le=120)
    workday_max_pages: int = Field(default=1, ge=1, le=5)

    # Zero-PII email digest switches (actual sender/recipients live strictly in env / GitHub Secrets)
    enable_email_digest: bool = False
    send_email_when_empty: bool = False

    # Server-side search queries for Workday/Eightfold/Oracle/Amazon/Google/Apple/AMD/TalentBrew
    workday_search_terms: list[str] = Field(default_factory=list)
    search_terms: list[str] = Field(default_factory=list)

    # Title matching: either track-grouped `sections` or flat `include_title_patterns`
    sections: list[FriendProfileSection] = Field(default_factory=list)
    include_title_patterns: list[str] = Field(default_factory=list)
    exclude_title_patterns: list[str] = Field(default_factory=list)
    exclude_experience_patterns: list[str] = Field(default_factory=list)

    @field_validator("profile_id")
    @classmethod
    def _validate_profile_id(cls, val: str) -> str:
        clean = val.strip()
        if not _PROFILE_ID_RE.match(clean):
            raise ValueError(
                f"Invalid profile_id '{val}': must be lowercase alphanumeric/hyphen/underscore (2-64 chars)."
            )
        return clean

    @field_validator("dry_run_verified_at")
    @classmethod
    def _validate_dry_run_date(cls, val: str) -> str:
        clean = str(val or "").strip()
        if not _ISO_DATE_RE.match(clean):
            raise ValueError(f"Dry-Run-First Lock Violation: dry_run_verified_at must be YYYY-MM-DD, got '{val}'.")
        datetime.strptime(clean, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        return clean

    @field_validator("include_title_patterns", "exclude_title_patterns", "exclude_experience_patterns")
    @classmethod
    def _validate_optional_regexes(cls, patterns: list[str]) -> list[str]:
        for pat in patterns:
            re.compile(pat, re.IGNORECASE)
        return patterns

    @model_validator(mode="after")
    def _validate_has_patterns(self) -> FriendProfileConfig:
        if not self.sections and not self.include_title_patterns:
            raise ValueError("Profile must define either `sections` or `include_title_patterns`.")
        return self

    def effective_sections(self) -> list[FriendProfileSection]:
        if self.sections:
            return list(self.sections)
        return [
            FriendProfileSection(
                id="matched_roles",
                title=f"🔥 {self.display_name}",
                include_title_patterns=list(self.include_title_patterns),
            )
        ]

    def effective_workday_terms(self) -> list[str]:
        return list(self.workday_search_terms or self.search_terms or ["Software"])

    def effective_search_terms(self) -> list[str]:
        return list(self.search_terms or self.workday_search_terms or ["Software"])


def load_friend_defaults(config_dir: Path | str = DEFAULT_FRIEND_PROFILES_DIR) -> dict[str, Any]:
    """Loads optional `_defaults.yaml` from the friend profiles directory."""
    defaults_file = Path(config_dir) / "_defaults.yaml"
    if not defaults_file.exists():
        return {}
    raw = yaml.safe_load(defaults_file.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise TypeError(f"Expected YAML mapping in {defaults_file}")
    _assert_zero_pii_recursive(raw, str(defaults_file.name))
    return raw


def load_friend_profile(
    profile_path: Path | str,
    defaults: dict[str, Any] | None = None,
) -> FriendProfileConfig:
    """Loads, zero-PII checks, and validates a single friend profile YAML file."""
    path = Path(profile_path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise TypeError(f"Profile YAML {path} must be a mapping.")
    _assert_zero_pii_recursive(raw, path.name)

    merged: dict[str, Any] = {}
    if defaults:
        merged.update(defaults)
    merged.update(raw)

    # Ensure filename stem matches profile_id for crisp 1-to-1 discoverability
    cfg = FriendProfileConfig(**merged)
    if path.stem != cfg.profile_id:
        raise ValueError(f"Filename/profile_id mismatch: '{path.name}' declares profile_id='{cfg.profile_id}'.")
    return cfg


def discover_friend_profiles(
    config_dir: Path | str = DEFAULT_FRIEND_PROFILES_DIR,
    include_disabled: bool = False,
) -> list[FriendProfileConfig]:
    """Discovers and validates all 1-file-per-profile YAMLs under `config/friend_snipers/`."""
    root = Path(config_dir)
    if not root.exists():
        return []
    defaults = load_friend_defaults(root)
    profiles: list[FriendProfileConfig] = []
    seen_ids: set[str] = set()
    for yaml_file in sorted(root.glob("*.yaml")):
        if yaml_file.name.startswith("_"):
            continue
        cfg = load_friend_profile(yaml_file, defaults=defaults)
        if cfg.profile_id in seen_ids:
            raise ValueError(f"Duplicate friend profile_id '{cfg.profile_id}'")
        seen_ids.add(cfg.profile_id)
        if cfg.enabled or include_disabled:
            profiles.append(cfg)
    return profiles


class FriendLocationMatcher:
    """Location evaluator hardened against foreign-country remote leaks and foreign title overrides."""

    def __init__(self, location_mode: str = "india_strict", custom_locations: list[str] | None = None):
        self.location_mode = location_mode
        self.custom_patterns = [
            re.compile(rf"\b{re.escape(loc.strip())}\b", re.IGNORECASE)
            for loc in (custom_locations or [])
            if str(loc or "").strip()
        ]

    def matches(self, location: str, title: str = "") -> bool:
        loc = (location or "").strip()
        ttl = (title or "").strip()

        if self.location_mode == "any":
            return True

        if self.custom_patterns and any(rx.search(loc) for rx in self.custom_patterns):
            return not bool(FOREIGN_CITY_OR_COUNTRY_RE.search(ttl))

        if self.location_mode == "global_remote":
            return bool(GLOBAL_REMOTE_EXPLICIT_RE.search(loc) or GLOBAL_REMOTE_EXPLICIT_RE.search(ttl))

        if self.location_mode == "india_or_remote":
            if FOREIGN_CITY_OR_COUNTRY_RE.search(ttl):
                return False
            if FOREIGN_CITY_OR_COUNTRY_RE.search(loc) and not EXPLICIT_INDIA_CITY_OR_COUNTRY_RE.search(loc):
                return False
            return is_india_or_remote_location(loc)

        if self.location_mode == "bengaluru_or_remote":
            if FOREIGN_CITY_OR_COUNTRY_RE.search(ttl):
                return False
            if FOREIGN_CITY_OR_COUNTRY_RE.search(loc) and not EXPLICIT_INDIA_CITY_OR_COUNTRY_RE.search(loc):
                return False
            return bool(BENGALURU_OR_INDIA_REMOTE_RE.search(loc))

        # Default: "india_strict" — explicit India/APAC tokens required; blocks bare US "Remote",
        # foreign-country remotes (Sweden/Estonia/Islamabad), West India Docks (London), and "(SF)"/"(NY)" titles
        if WEST_INDIA_DOCKS_RE.search(loc):
            return False
        if not INDIA_STRICT_TOKEN_RE.search(loc):
            return False
        if FOREIGN_CITY_OR_COUNTRY_RE.search(ttl):
            return False
        return not (FOREIGN_CITY_OR_COUNTRY_RE.search(loc) and not EXPLICIT_INDIA_CITY_OR_COUNTRY_RE.search(loc))


class FriendTitleMatcher:
    """Evaluates job titles against compiled exclude + section include patterns."""

    def __init__(self, profile: FriendProfileConfig):
        self.profile = profile
        self.exclude_res = [re.compile(p, re.IGNORECASE) for p in profile.exclude_title_patterns]
        self.exclude_exp_res = [re.compile(p, re.IGNORECASE) for p in profile.exclude_experience_patterns]
        self.section_matchers: list[tuple[FriendProfileSection, list[re.Pattern[str]]]] = [
            (sec, [re.compile(p, re.IGNORECASE) for p in sec.include_title_patterns])
            for sec in profile.effective_sections()
        ]

    def match_section(self, title: str) -> FriendProfileSection | None:
        clean_title = (title or "").strip()
        if not clean_title:
            return None
        for rx in self.exclude_res:
            if rx.search(clean_title):
                return None
        for rx in self.exclude_exp_res:
            if rx.search(clean_title):
                return None
        for sec, regexes in self.section_matchers:
            if any(rx.search(clean_title) for rx in regexes):
                return sec
        return None

    @staticmethod
    def detect_seniority(title: str) -> str:
        clean = (title or "").strip()
        if TRUE_SENIORITY_RE.search(clean) or re.search(
            r"(?:5|6|7|8)\s*[-to]+\s*(?:8|9|10|12)\s*(?:yrs?|years?)", clean, re.IGNORECASE
        ):
            return "Senior / Lead"
        return "General / Mid"


class FriendPortalSniperEngine:
    """
    Isolated multi-provider career portal sniper for a single verified FriendProfileConfig.
    Polls the configured company pool (default: all 1,137 non-denylist active ATS orgs),
    maintains an isolated seen ledger, and writes daily shareable docs (Markdown + HTML + CSV + JSON).
    """

    def __init__(
        self,
        profile: FriendProfileConfig,
        output_dir: Path | str | None = None,
        target_companies_path: Path | str = DEFAULT_TARGET_COMPANIES_PATH,
        max_age_hours: float | None = None,
    ):
        self.profile = profile
        self.output_dir = Path(output_dir) if output_dir else (DEFAULT_FRIEND_INBOX_ROOT / profile.profile_id)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.daily_dir = self.output_dir / "daily"
        self.daily_dir.mkdir(parents=True, exist_ok=True)
        self.target_companies_path = Path(target_companies_path)
        self.max_age_hours = float(max_age_hours if max_age_hours is not None else profile.max_age_hours)

        self.ledger_path = self.output_dir / "seen_ledger.json"
        self.drops_json_path = self.output_dir / "latest_drops.json"
        self.drops_csv_path = self.output_dir / "latest_drops.csv"
        self.latest_md_path = self.output_dir / "latest.md"
        self.latest_html_path = self.output_dir / "latest_report.html"

        self.title_matcher = FriendTitleMatcher(profile)
        self.location_matcher = FriendLocationMatcher(
            location_mode=profile.location_mode,
            custom_locations=profile.custom_locations,
        )

        # Stateless ATS collectors reused strictly read-only
        self.greenhouse = GreenhouseCollector()
        self.lever = LeverCollector()
        self.ashby = AshbyCollector()
        self.workday = WorkdayCollector()
        self.smartrecruiters = SmartRecruitersCollector()
        self.rippling = RipplingCollector()
        self.workable = WorkableCollector()
        self.recruitee = RecruiteeCollector()
        self.comeet = ComeetCollector()
        self.atlassian = AtlassianCareersCollector()
        self.eightfold = EightfoldCollector()
        self.oracle_hcm = OracleCloudHCMCollector()
        self.talentbrew = TalentBrewCollector()
        self.amazon = AmazonJobsCollector()
        self.amd = AMDJibeCollector()
        self.apple = AppleJobsCollector()
        self.google = GoogleCareersCollector()
        self.global_remote = GlobalRemoteAggregatorCollector()
        self.last_ingestion_telemetry: dict[str, dict[str, Any]] = {}

    def load_company_pool(self, max_orgs: int | None = None) -> list[TargetCompany]:
        """Loads target companies honoring `profile.company_scope` (never forced through owner Tier-1 gate)."""
        if not self.target_companies_path.exists():
            return []
        raw_items = json.loads(self.target_companies_path.read_text(encoding="utf-8"))
        pool: list[TargetCompany] = []
        for item in raw_items:
            if not item.get("active", True):
                continue
            prov = str(item.get("ats_provider") or "").strip().lower()
            tier = str(item.get("tier") or "").strip().upper()
            if prov in ("hirist", "instahyre"):
                continue
            if (
                (prov in GLOBAL_REMOTE_SOURCES or prov == "global_remote")
                and not self.profile.include_global_remote_feeds
                and self.profile.company_scope != "all_active_including_remote"
            ):
                continue
            if self.profile.company_scope == "exclude_denylist" and tier in (
                "DENY_SERVICES_STAFFING",
                "DENY_AGGREGATOR",
            ):
                continue
            pool.append(TargetCompany(**item))
        if max_orgs is not None and max_orgs > 0:
            return pool[:max_orgs]
        return pool

    def load_seen_ledger(self) -> dict[str, dict[str, Any]]:
        if not self.ledger_path.exists():
            return {}
        try:
            data = json.loads(self.ledger_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
        return {}

    def save_seen_ledger(self, ledger: dict[str, dict[str, Any]]) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_path.write_text(json.dumps(ledger, indent=2), encoding="utf-8")

    async def _fetch_company_raw(
        self,
        company: TargetCompany,
        semaphore: asyncio.Semaphore,
    ) -> list[JobListing]:
        """Polls one company board with `filter_sdet=False` and profile-specific search terms."""
        async with semaphore:
            prov = (company.ats_provider or "").lower().strip()
            wd_terms = self.profile.effective_workday_terms()
            generic_terms = self.profile.effective_search_terms()
            try:
                if prov == "greenhouse":
                    coro = self.greenhouse.fetch_board_jobs(company.name, company.slug, filter_sdet=False)
                elif prov == "ashby":
                    coro = self.ashby.fetch_board_jobs(company.name, company.slug, filter_sdet=False)
                elif prov == "lever":
                    coro = self.lever.fetch_board_jobs(company.name, company.slug, filter_sdet=False)
                elif prov == "smartrecruiters":
                    coro = self.smartrecruiters.fetch_board_jobs(company.name, company.slug, filter_sdet=False)
                elif prov == "rippling":
                    coro = self.rippling.fetch_board_jobs(company.name, company.slug, filter_sdet=False)
                elif prov == "workable":
                    coro = self.workable.fetch_board_jobs(company.name, company.slug, filter_sdet=False)
                elif prov == "recruitee":
                    coro = self.recruitee.fetch_board_jobs(company.name, company.slug, filter_sdet=False)
                elif prov == "comeet":
                    coro = self.comeet.fetch_board_jobs(
                        company.name,
                        company.slug,
                        company_uid=company.site or "BA.005",
                        token=company.career_url or "",
                        filter_sdet=False,
                    )
                elif prov == "atlassian":
                    coro = self.atlassian.fetch_board_jobs(company.name, company.slug, filter_sdet=False)
                elif prov == "workday":
                    coro = self.workday.fetch_board_jobs(
                        company_name=company.name,
                        slug=company.slug,
                        site=company.site or company.slug,
                        datacenter=company.datacenter or "wd3",
                        search_terms=wd_terms,
                        filter_sdet=False,
                        filter_india=self.profile.location_mode
                        in ("india_strict", "bengaluru_or_remote", "india_or_remote"),
                        is_dream_org=company.is_dream_org,
                        max_pages=self.profile.workday_max_pages,
                    )
                elif prov == "eightfold":
                    coro = self.eightfold.fetch_board_jobs(
                        company_name=company.name,
                        slug=company.slug,
                        domain=company.domain or f"{company.slug}.com",
                        career_url=company.career_url,
                        filter_sdet=False,
                        search_terms=generic_terms,
                    )
                elif prov == "oracle_hcm":
                    coro = self.oracle_hcm.fetch_board_jobs(
                        company_name=company.name,
                        slug=company.slug,
                        base_url=company.career_url or "",
                        site_number=company.site or "CX",
                        filter_sdet=False,
                        search_terms=generic_terms,
                    )
                elif prov == "talentbrew":
                    coro = self.talentbrew.fetch_board_jobs(
                        company_name=company.name,
                        slug=company.slug,
                        base_url=company.career_url or "",
                        filter_sdet=False,
                        search_terms=generic_terms,
                    )
                elif prov == "amazon":
                    coro = self.amazon.fetch_board_jobs(
                        company.name, company.slug, filter_sdet=False, search_terms=generic_terms
                    )
                elif prov == "amd":
                    coro = self.amd.fetch_board_jobs(
                        company.name, company.slug, filter_sdet=False, search_terms=generic_terms
                    )
                elif prov == "apple":
                    coro = self.apple.fetch_board_jobs(
                        company.name, company.slug, filter_sdet=False, search_terms=generic_terms
                    )
                elif prov == "google":
                    coro = self.google.fetch_board_jobs(
                        company.name, company.slug, filter_sdet=False, search_terms=generic_terms
                    )
                elif prov in GLOBAL_REMOTE_SOURCES or prov == "global_remote":
                    coro = self.global_remote.fetch_board_jobs(company.name, company.slug)
                else:
                    return []
                timeout_sec = 22.0 if prov in ("oracle_hcm", "talentbrew", "eightfold") else 15.0
                return await asyncio.wait_for(coro, timeout=timeout_sec)
            except Exception:
                return []

    async def ingest_matching_listings(
        self, max_orgs: int | None = None
    ) -> tuple[list[tuple[JobListing, FriendProfileSection]], int]:
        """Concurrently polls configured company pool and returns matched `(JobListing, section)` pairs."""
        pool = self.load_company_pool(max_orgs=max_orgs)
        if not pool:
            return [], 0

        sem = asyncio.Semaphore(self.profile.max_concurrency)
        results = await asyncio.gather(*(self._fetch_company_raw(c, sem) for c in pool), return_exceptions=True)

        matched: list[tuple[JobListing, FriendProfileSection]] = []
        seen_ids: set[str] = set()
        telemetry: dict[str, dict[str, Any]] = {}

        for comp, res in zip(pool, results):
            prov = (comp.ats_provider or "unknown").lower().strip()
            pstat = telemetry.setdefault(
                prov,
                {
                    "orgs_polled": 0,
                    "orgs_active": 0,
                    "raw_jobs": 0,
                    "matches_found": 0,
                    "matched_orgs": [],
                },
            )
            pstat["orgs_polled"] += 1
            if not isinstance(res, list) or not res:
                continue
            pstat["orgs_active"] += 1
            pstat["raw_jobs"] += len(res)

            comp_matches = 0
            for item in res:
                if item.id in seen_ids:
                    continue
                if not self.location_matcher.matches(item.location or "", title=item.job_title or ""):
                    continue
                sec = self.title_matcher.match_section(item.job_title or "")
                if sec is None:
                    continue
                seen_ids.add(item.id)
                matched.append((item, sec))
                comp_matches += 1
            if comp_matches > 0:
                pstat["matches_found"] += comp_matches
                if len(pstat["matched_orgs"]) < 6:
                    pstat["matched_orgs"].append(f"{comp.name} ({comp_matches})")

        self.last_ingestion_telemetry = telemetry
        return matched, len(pool)

    def package_and_export(
        self,
        matched_pairs: list[tuple[JobListing, FriendProfileSection]],
        total_orgs_polled: int = 0,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """
        Applies per-profile freshness window + isolated anti-recycle `seen_ledger.json`,
        merges today's cumulative daily snapshot, and writes all shareable outputs:
        `latest.md`, `daily/YYYY-MM-DD.md`, `latest_report.html`, `latest_drops.csv`, `latest_drops.json`.
        """
        now = now_utc or datetime.utcnow()
        if now.tzinfo is not None:
            now = now.astimezone(timezone.utc).replace(tzinfo=None)
        now_iso = now.isoformat(timespec="seconds") + "Z"
        ist_now = now + IST_OFFSET
        today_str = ist_now.strftime("%Y-%m-%d")

        ledger = self.load_seen_ledger()
        fresh_drops: list[dict[str, Any]] = []
        recent_open: list[dict[str, Any]] = []
        recent_cutoff_hours = self.profile.recent_window_days * 24.0
        skipped_seen = 0
        skipped_stale = 0
        reopened_count = 0

        for item, sec in matched_pairs:
            age_hours = PortalSniperEngine.compute_listing_age_hours(item, now_utc=now)
            existing_entry = ledger.get(item.id)
            eff_max_hours = PortalSniperEngine.effective_max_age_hours(
                item, max_age_hours=self.max_age_hours, ledger_entry=existing_entry
            )

            row_base = {
                "job_id": item.id,
                "section_id": sec.id,
                "section_title": sec.title,
                "company": item.company_name,
                "title": item.job_title,
                "seniority": self.title_matcher.detect_seniority(item.job_title),
                "location": item.location or "India",
                "source": item.source,
                "posted_at": item.posted_at.isoformat() if item.posted_at else None,
                "age_hours": age_hours,
                "discovered_at": now_iso,
                "url": item.url,
            }

            if age_hours is not None and age_hours <= recent_cutoff_hours:
                recent_open.append({**row_base, "freshness_badge": "🕒 Recent (<=7d)"})

            reopened_fresh = False
            if existing_entry is not None:
                if PortalSniperEngine.is_reopened_fresh(
                    item, existing_entry, age_hours, max_age_hours=self.max_age_hours
                ):
                    reopened_fresh = True
                    reopened_count += 1
                    ledger[item.id] = {
                        **existing_entry,
                        "company": item.company_name,
                        "title": item.job_title,
                        "section_id": sec.id,
                        "source": item.source,
                        "posted_at": item.posted_at.isoformat() if item.posted_at else existing_entry.get("posted_at"),
                        "last_reopened_at": now_iso,
                        "reopen_count": int(existing_entry.get("reopen_count", 0)) + 1,
                    }
                else:
                    skipped_seen += 1
                    continue
            else:
                ledger[item.id] = {
                    "company": item.company_name,
                    "title": item.job_title,
                    "section_id": sec.id,
                    "source": item.source,
                    "first_seen_at": now_iso,
                    "posted_at": item.posted_at.isoformat() if item.posted_at else None,
                }

            if age_hours is not None and age_hours > eff_max_hours:
                skipped_stale += 1
                continue

            badge = (
                "🔄 REOPENED"
                if reopened_fresh
                else ("⚡ <24h" if (age_hours is None or age_hours <= 24.0) else "🆕 FRESH")
            )
            fresh_drops.append(
                {
                    **row_base,
                    "reopened_fresh": reopened_fresh,
                    "freshness_badge": badge,
                }
            )

        # Sort deterministically: section order, then newest first, then company name
        section_order = {sec.id: idx for idx, sec in enumerate(self.profile.effective_sections())}
        sort_key = lambda r: (
            section_order.get(r["section_id"], 99),
            float(r["age_hours"]) if r["age_hours"] is not None else 9999.0,
            str(r["company"]).lower(),
        )
        fresh_drops.sort(key=sort_key)
        recent_open.sort(key=sort_key)

        # Remove jobs already in fresh_drops from recent_open so the secondary table has zero duplicates
        fresh_ids = {r["job_id"] for r in fresh_drops}
        recent_only = [r for r in recent_open if r["job_id"] not in fresh_ids]

        self.save_seen_ledger(ledger)

        # Merge cumulative daily drops for `daily/YYYY-MM-DD.{json,md}` so all 3 runs on the same day accumulate cleanly
        daily_json_path = self.daily_dir / f"{today_str}.json"
        daily_drops_map: dict[str, dict[str, Any]] = {}
        if daily_json_path.exists():
            try:
                prev_daily = json.loads(daily_json_path.read_text(encoding="utf-8"))
                for item in prev_daily.get("drops", []):
                    if isinstance(item, dict) and item.get("job_id"):
                        daily_drops_map[item["job_id"]] = item
            except Exception:
                pass
        for item in fresh_drops:
            daily_drops_map[item["job_id"]] = item
        daily_cumulative = sorted(daily_drops_map.values(), key=sort_key)

        bundle: dict[str, Any] = {
            "profile_id": self.profile.profile_id,
            "display_name": self.profile.display_name,
            "role_summary": self.profile.role_summary,
            "generated_at_utc": now_iso,
            "generated_at_ist": ist_now.strftime("%Y-%m-%d %H:%M IST"),
            "report_date_ist": today_str,
            "max_age_hours": self.max_age_hours,
            "recent_window_days": self.profile.recent_window_days,
            "location_mode": self.profile.location_mode,
            "company_scope": self.profile.company_scope,
            "total_orgs_polled": total_orgs_polled,
            "total_open_matches": len(matched_pairs),
            "fresh_drops_count": len(fresh_drops),
            "daily_cumulative_count": len(daily_cumulative),
            "recent_window_count": len(recent_only),
            "reopened_fresh_count": reopened_count,
            "skipped_already_seen": skipped_seen,
            "skipped_older_than_window": skipped_stale,
            "provider_telemetry": self.last_ingestion_telemetry,
            "drops": fresh_drops,
            "daily_drops": daily_cumulative,
            "recent_open_roles": recent_only[:80],
        }

        self.drops_json_path.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
        daily_json_path.write_text(
            json.dumps(
                {
                    "profile_id": self.profile.profile_id,
                    "display_name": self.profile.display_name,
                    "report_date_ist": today_str,
                    "updated_at_ist": bundle["generated_at_ist"],
                    "drops": daily_cumulative,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self._write_csv(fresh_drops, recent_only[:80])
        self._write_markdown(self.latest_md_path, bundle, drops_to_show=fresh_drops, is_daily_archive=False)
        self._write_markdown(
            self.daily_dir / f"{today_str}.md",
            bundle,
            drops_to_show=daily_cumulative,
            is_daily_archive=True,
        )
        self._write_html(bundle, drops_to_show=daily_cumulative or fresh_drops)
        return bundle

    @staticmethod
    def _format_age(age_h: float | None) -> str:
        if age_h is None:
            return "New"
        if age_h < 24.0:
            return f"{age_h:.1f}h"
        return f"{age_h / 24.0:.1f}d"

    def _write_csv(self, fresh_drops: list[dict[str, Any]], recent_only: list[dict[str, Any]]) -> None:
        fieldnames = [
            "bucket",
            "section",
            "badge",
            "company",
            "title",
            "seniority",
            "location",
            "age",
            "source",
            "url",
            "posted_at",
        ]
        with self.drops_csv_path.open("w", encoding="utf-8", newline="") as fp:
            writer = csv.DictWriter(fp, fieldnames=fieldnames)
            writer.writeheader()
            for bucket, rows in (("fresh_24h", fresh_drops), ("recent_7d", recent_only)):
                for r in rows:
                    writer.writerow(
                        {
                            "bucket": bucket,
                            "section": r.get("section_title", ""),
                            "badge": r.get("freshness_badge", ""),
                            "company": r.get("company", ""),
                            "title": r.get("title", ""),
                            "seniority": r.get("seniority", ""),
                            "location": r.get("location", ""),
                            "age": self._format_age(r.get("age_hours")),
                            "source": r.get("source", ""),
                            "url": r.get("url", ""),
                            "posted_at": r.get("posted_at") or "",
                        }
                    )

    def _render_md_table(self, rows: list[dict[str, Any]]) -> list[str]:
        if not rows:
            return ["_No new openings in this track during this window._", ""]
        lines = [
            "| # | Status | Company | Role | Level | Location | Posted | Portal | Apply |",
            "| :---: | :---: | :--- | :--- | :---: | :--- | :---: | :---: | :---: |",
        ]
        for idx, r in enumerate(rows, 1):
            comp = str(r.get("company") or "").replace("|", "/")
            title = str(r.get("title") or "").replace("|", "/")
            loc = str(r.get("location") or "").replace("|", "/")
            age = self._format_age(r.get("age_hours"))
            src = str(r.get("source") or "")
            url = str(r.get("url") or "")
            lines.append(
                f"| {idx} | {r.get('freshness_badge', '⚡')} | **{comp}** | {title} | "
                f"`{r.get('seniority', '')}` | {loc} | `{age}` | `{src}` | [Apply ↗]({url}) |"
            )
        lines.append("")
        return lines

    def _write_markdown(
        self,
        out_path: Path,
        bundle: dict[str, Any],
        drops_to_show: list[dict[str, Any]],
        is_daily_archive: bool = False,
    ) -> None:
        heading = (
            f"# 📅 Daily Career Portal Drops — {bundle['report_date_ist']}"
            if is_daily_archive
            else "# 🎯 Fresh Career Portal Drops (`<24h` Sniper)"
        )
        lines = [
            heading,
            f"### {bundle['display_name']}",
            "",
        ]
        if bundle.get("role_summary"):
            lines.extend([f"> {bundle['role_summary']}", ""])

        lines.extend(
            [
                f"- **Last Updated:** `{bundle['generated_at_ist']}` (`{bundle['generated_at_utc']}`)",
                f"- **Career Portals Scanned:** `{bundle['total_orgs_polled']}` active company ATS boards (`{bundle['company_scope']}`)",
                f"- **New Drops (`<={int(bundle['max_age_hours'])}h`):** **`{len(drops_to_show)}`** | **Total Matching Open Roles:** `{bundle['total_open_matches']}`",
                f"- **Location Scope:** `{bundle['location_mode']}` | **Privacy:** Zero PII / Direct Company Career Links Only",
                "",
                "---",
                "",
            ]
        )

        # Track-grouped fresh drops sections
        for sec in self.profile.effective_sections():
            sec_rows = [r for r in drops_to_show if r.get("section_id") == sec.id]
            lines.append(f"## {sec.title} (`{len(sec_rows)}` new)")
            lines.append("")
            lines.extend(self._render_md_table(sec_rows))

        # Collapsible <=7d recent open roles table so Day-1 or quiet holiday runs are immediately actionable
        recent_rows = bundle.get("recent_open_roles") or []
        if recent_rows:
            lines.extend(
                [
                    "---",
                    "",
                    "<details>",
                    f"<summary><strong>📋 Additional Recently Posted Openings (Past {int(bundle['recent_window_days'])} Days — {len(recent_rows)} roles)</strong></summary>",
                    "",
                ]
            )
            for sec in self.profile.effective_sections():
                sec_recent = [r for r in recent_rows if r.get("section_id") == sec.id]
                if not sec_recent:
                    continue
                lines.append(f"### {sec.title} (`{len(sec_recent)}` recent)")
                lines.append("")
                lines.extend(self._render_md_table(sec_recent))
            lines.extend(["</details>", ""])

        # Compact provider health telemetry
        prov_tel = bundle.get("provider_telemetry") or {}
        if prov_tel:
            lines.extend(
                [
                    "---",
                    "",
                    "<details>",
                    "<summary>📊 Per-Provider ATS Scan Telemetry</summary>",
                    "",
                    "| Provider | Boards Polled | Active | Matches Found | Sample Matched Orgs |",
                    "| :--- | :---: | :---: | :---: | :--- |",
                ]
            )
            for prov, st in sorted(
                prov_tel.items(),
                key=lambda kv: (-int(kv[1].get("matches_found", 0)), -int(kv[1].get("orgs_polled", 0))),
            ):
                sample = ", ".join(st.get("matched_orgs", [])[:4]) or "—"
                lines.append(
                    f"| `{prov}` | `{st.get('orgs_polled', 0)}` | `{st.get('orgs_active', 0)}` | "
                    f"**`{st.get('matches_found', 0)}`** | {sample} |"
                )
            lines.extend(["", "</details>", ""])

        out_path.write_text("\n".join(lines), encoding="utf-8")

    def _write_html(self, bundle: dict[str, Any], drops_to_show: list[dict[str, Any]]) -> None:
        """Generates a clean standalone zero-dependency HTML doc suitable for direct sharing."""
        esc = html.escape
        recent_rows = bundle.get("recent_open_roles") or []

        def render_rows_html(rows: list[dict[str, Any]]) -> str:
            if not rows:
                return '<p class="empty">No new drops in this track during this window.</p>'
            trs = []
            for idx, r in enumerate(rows, 1):
                url = esc(str(r.get("url") or "#"), quote=True)
                trs.append(
                    "<tr>"
                    f"<td>{idx}</td>"
                    f"<td><span class='badge'>{esc(str(r.get('freshness_badge') or '⚡'))}</span></td>"
                    f"<td><strong>{esc(str(r.get('company') or ''))}</strong></td>"
                    f"<td>{esc(str(r.get('title') or ''))}</td>"
                    f"<td>{esc(str(r.get('location') or ''))}</td>"
                    f"<td>{esc(self._format_age(r.get('age_hours')))}</td>"
                    f"<td><code>{esc(str(r.get('source') or ''))}</code></td>"
                    f"<td><a class='apply-btn' href='{url}' target='_blank' rel='noopener'>Apply ↗</a></td>"
                    "</tr>"
                )
            return (
                "<table><thead><tr>"
                "<th>#</th><th>Status</th><th>Company</th><th>Role</th>"
                "<th>Location</th><th>Posted</th><th>Portal</th><th>Link</th>"
                "</tr></thead><tbody>" + "".join(trs) + "</tbody></table>"
            )

        sections_html = []
        for sec in self.profile.effective_sections():
            sec_rows = [r for r in drops_to_show if r.get("section_id") == sec.id]
            sections_html.append(
                f"<section><h2>{esc(sec.title)} <span class='count'>{len(sec_rows)}</span></h2>"
                f"{render_rows_html(sec_rows)}</section>"
            )

        recent_html = ""
        if recent_rows:
            rec_blocks = []
            for sec in self.profile.effective_sections():
                s_rec = [r for r in recent_rows if r.get("section_id") == sec.id]
                if s_rec:
                    rec_blocks.append(f"<h3>{esc(sec.title)} ({len(s_rec)})</h3>{render_rows_html(s_rec)}")
            recent_html = (
                f"<details class='recent'><summary>📋 Additional Openings Posted in Past "
                f"{int(bundle['recent_window_days'])} Days ({len(recent_rows)} roles)</summary>"
                + "".join(rec_blocks)
                + "</details>"
            )

        doc = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{esc(bundle["display_name"])} — Daily Job Drops ({esc(bundle["report_date_ist"])})</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif; margin: 0; background: #0f172a; color: #e2e8f0; }}
    .wrap {{ max-width: 1120px; margin: 0 auto; padding: 28px 20px 56px; }}
    header {{ background: #1e293b; border: 1px solid #334155; border-radius: 14px; padding: 20px 24px; margin-bottom: 24px; }}
    h1 {{ margin: 0 0 6px; font-size: 22px; color: #f8fafc; }}
    .sub {{ margin: 0 0 14px; color: #94a3b8; font-size: 14px; }}
    .kpis {{ display: flex; flex-wrap: wrap; gap: 10px; }}
    .kpi {{ background: #0f172a; border: 1px solid #334155; border-radius: 10px; padding: 8px 14px; font-size: 13px; }}
    .kpi strong {{ color: #38bdf8; }}
    section {{ background: #1e293b; border: 1px solid #334155; border-radius: 14px; padding: 18px 20px; margin-bottom: 20px; overflow-x: auto; }}
    h2 {{ margin: 0 0 12px; font-size: 17px; color: #f1f5f9; display: flex; align-items: center; gap: 8px; }}
    h3 {{ margin: 16px 0 8px; font-size: 15px; color: #cbd5e1; }}
    .count {{ background: #0284c7; color: #fff; border-radius: 999px; padding: 2px 9px; font-size: 12px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13.5px; }}
    th, td {{ text-align: left; padding: 9px 10px; border-bottom: 1px solid #334155; }}
    th {{ color: #94a3b8; font-weight: 600; font-size: 12px; text-transform: uppercase; letter-spacing: .04em; }}
    tr:hover td {{ background: rgba(56, 189, 248, 0.06); }}
    .badge {{ background: #064e3b; color: #6ee7b7; padding: 2px 8px; border-radius: 999px; font-size: 11.5px; white-space: nowrap; }}
    .apply-btn {{ display: inline-block; background: #2563eb; color: #fff; text-decoration: none; padding: 5px 11px; border-radius: 7px; font-weight: 600; font-size: 12px; white-space: nowrap; }}
    .apply-btn:hover {{ background: #1d4ed8; }}
    .empty {{ color: #94a3b8; font-style: italic; margin: 4px 0; }}
    details.recent {{ background: #1e293b; border: 1px solid #334155; border-radius: 14px; padding: 16px 20px; overflow-x: auto; }}
    details.recent summary {{ cursor: pointer; font-weight: 600; color: #38bdf8; }}
    code {{ background: #0f172a; padding: 2px 6px; border-radius: 5px; font-size: 12px; color: #cbd5e1; }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <h1>🎯 {esc(bundle["display_name"])}</h1>
      <p class="sub">{esc(bundle.get("role_summary") or "Direct company career portal sniper drops — Zero PII")}</p>
      <div class="kpis">
        <div class="kpi">Date: <strong>{esc(bundle["report_date_ist"])}</strong></div>
        <div class="kpi">Updated: <strong>{esc(bundle["generated_at_ist"])}</strong></div>
        <div class="kpi">Boards Scanned: <strong>{bundle["total_orgs_polled"]}</strong></div>
        <div class="kpi">Today's Drops: <strong>{len(drops_to_show)}</strong></div>
        <div class="kpi">Total Open Matches: <strong>{bundle["total_open_matches"]}</strong></div>
      </div>
    </header>
    {"".join(sections_html)}
    {recent_html}
  </div>
</body>
</html>
"""
        self.latest_html_path.write_text(doc, encoding="utf-8")

    async def execute_scan(self, max_orgs: int | None = None) -> dict[str, Any]:
        """Runs end-to-end live scan across configured company pool and exports all shareable docs."""
        matched, total_orgs = await self.ingest_matching_listings(max_orgs=max_orgs)
        return self.package_and_export(matched, total_orgs_polled=total_orgs)


def build_friend_index_readme(
    friends_root: Path | str,
    index_out: Path | str,
    repo_slug: str = "manjunathk833/linkedin-automator",
    branch: str = "ci-friend-drops",
) -> str:
    """Builds a pure-role directory `README.md` for the `ci-friend-drops` branch (Zero PII)."""
    root = Path(friends_root)
    out_file = Path(index_out)
    rows: list[dict[str, Any]] = []
    if root.exists():
        for prof_dir in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
            drops_file = prof_dir / "latest_drops.json"
            if not drops_file.exists():
                continue
            try:
                meta = json.loads(drops_file.read_text(encoding="utf-8"))
                rows.append(
                    {
                        "profile_id": prof_dir.name,
                        "display_name": meta.get("display_name") or prof_dir.name,
                        "report_date_ist": meta.get("report_date_ist") or "",
                        "updated_ist": meta.get("generated_at_ist") or "",
                        "daily_count": meta.get("daily_cumulative_count", meta.get("fresh_drops_count", 0)),
                        "open_count": meta.get("total_open_matches", 0),
                    }
                )
            except Exception as err:
                print(f"⚠️ Skipping unreadable friend sniper index file {drops_file}: {err}")
                continue

    lines = [
        "# 🎯 Career Portal Sniper — Daily Shareable Role Feeds",
        "",
        "> Pure job search feeds polling `1,137+` direct company career portals (Greenhouse, Workday, Ashby, Lever, SmartRecruiters, Rippling, Eightfold, Oracle HCM, Amazon, Google, Apple, etc.). **Zero personal information.**",
        "",
        "| Role Track | Latest Doc | Today's Snapshot | Today's Drops | Total Open | Last Updated |",
        "| :--- | :---: | :---: | :---: | :---: | :--- |",
    ]
    base = f"https://github.com/{repo_slug}/blob/{branch}/friends"
    for r in rows:
        pid = r["profile_id"]
        dt = r["report_date_ist"]
        latest_link = f"[Latest ↗]({base}/{pid}/latest.md)"
        daily_link = f"[{dt} ↗]({base}/{pid}/daily/{dt}.md)" if dt else "—"
        lines.append(
            f"| **{r['display_name']}** | {latest_link} | {daily_link} | "
            f"**`{r['daily_count']}`** | `{r['open_count']}` | `{r['updated_ist']}` |"
        )
    if not rows:
        lines.append("| _No published profiles yet_ | — | — | `0` | `0` | — |")
    lines.append("")

    content = "\n".join(lines)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(content, encoding="utf-8")
    return content


class FriendEmailDigestSender:
    """
    Zero-PII SMTP SSL email digest dispatcher for Friend CI Sniper profiles.
    Reads sender, App Password, and per-profile recipient list strictly from environment
    variables / encrypted GitHub Secrets — never from tracked YAML or Git files, and never
    prints email addresses or passwords to stdout (safe for public GitHub Actions logs).
    """

    def __init__(
        self,
        smtp_user: str | None = None,
        smtp_app_password: str | None = None,
        recipients_json: str | None = None,
        repo_slug: str = "manjunathk833/linkedin-automator",
        branch: str = "ci-friend-drops",
    ):
        raw_user = smtp_user if smtp_user is not None else os.environ.get("FRIEND_SMTP_USER", "")
        raw_pw = smtp_app_password if smtp_app_password is not None else os.environ.get("FRIEND_SMTP_APP_PASSWORD", "")
        raw_rec = recipients_json if recipients_json is not None else os.environ.get("FRIEND_EMAIL_RECIPIENTS_JSON", "")
        self.smtp_user = str(raw_user or "").strip().strip('"').strip("'")
        self.smtp_password = "".join(str(raw_pw or "").strip().strip('"').strip("'").split())
        self.recipients_map = self._parse_recipients_map(str(raw_rec or ""))
        self.repo_slug = repo_slug
        self.branch = branch

    @staticmethod
    def _parse_recipients_map(raw_json: str) -> dict[str, list[str]]:
        cleaned = raw_json.strip()
        if (cleaned.startswith("'") and cleaned.endswith("'")) or (cleaned.startswith('"') and cleaned.endswith('"')):
            cleaned = cleaned[1:-1].strip()
        if not cleaned:
            return {}
        try:
            parsed = json.loads(cleaned)
        except Exception:
            return {}
        if not isinstance(parsed, dict):
            return {}
        out: dict[str, list[str]] = {}
        for k, v in parsed.items():
            pid = str(k or "").strip()
            if not pid:
                continue
            if isinstance(v, str) and "@" in v:
                out[pid] = [v.strip()]
            elif isinstance(v, list):
                emails = [str(e).strip() for e in v if isinstance(e, str) and "@" in e]
                if emails:
                    out[pid] = emails
        return out

    def get_recipients(self, profile_id: str) -> list[str]:
        return list(self.recipients_map.get(profile_id, []))

    def is_configured(self, profile_id: str) -> bool:
        return bool(self.smtp_user and self.smtp_password and self.get_recipients(profile_id))

    @staticmethod
    def _format_age(age_h: float | None) -> str:
        if age_h is None:
            return "New"
        if age_h < 24.0:
            return f"{age_h:.1f}h"
        return f"{age_h / 24.0:.1f}d"

    def build_email_html(
        self,
        profile: FriendProfileConfig,
        bundle: dict[str, Any],
        drops_to_send: list[dict[str, Any]],
    ) -> str:
        """Builds a Gmail-compatible inline-CSS HTML digest with clickable direct ATS links."""
        esc = html.escape
        base_url = f"https://github.com/{self.repo_slug}/blob/{self.branch}/friends/{profile.profile_id}"
        latest_url = f"{base_url}/latest.md"
        daily_url = f"{base_url}/daily/{bundle.get('report_date_ist', '')}.md"

        def render_table(rows: list[dict[str, Any]]) -> str:
            if not rows:
                return (
                    "<p style='color:#64748b;font-style:italic;margin:6px 0 14px;'>"
                    "No new openings in this track during this scan.</p>"
                )
            trs: list[str] = []
            for idx, r in enumerate(rows[:30], 1):
                url = esc(str(r.get("url") or "#"), quote=True)
                age_str = self._format_age(r.get("age_hours"))
                trs.append(
                    "<tr style='border-bottom:1px solid #e2e8f0;'>"
                    f"<td style='padding:8px 10px;color:#475569;'>{idx}</td>"
                    f"<td style='padding:8px 10px;font-weight:700;color:#0f172a;'>{esc(str(r.get('company') or ''))}</td>"
                    f"<td style='padding:8px 10px;color:#1e293b;'>{esc(str(r.get('title') or ''))}</td>"
                    f"<td style='padding:8px 10px;color:#475569;'>{esc(str(r.get('location') or ''))}</td>"
                    f"<td style='padding:8px 10px;color:#0369a1;white-space:nowrap;'>{esc(age_str)}</td>"
                    "<td style='padding:8px 10px;white-space:nowrap;'>"
                    f"<a href='{url}' style='background:#2563eb;color:#ffffff;text-decoration:none;"
                    "padding:5px 11px;border-radius:6px;font-weight:600;font-size:12px;display:inline-block;'>"
                    "Apply &#8599;</a></td></tr>"
                )
            return (
                "<table width='100%' cellpadding='0' cellspacing='0' "
                "style='border-collapse:collapse;font-size:13px;font-family:Arial,Helvetica,sans-serif;margin-bottom:18px;'>"
                "<thead><tr style='background:#f1f5f9;text-align:left;'>"
                "<th style='padding:8px 10px;color:#475569;'>#</th>"
                "<th style='padding:8px 10px;color:#475569;'>Company</th>"
                "<th style='padding:8px 10px;color:#475569;'>Role</th>"
                "<th style='padding:8px 10px;color:#475569;'>Location</th>"
                "<th style='padding:8px 10px;color:#475569;'>Posted</th>"
                "<th style='padding:8px 10px;color:#475569;'>Link</th>"
                "</tr></thead><tbody>" + "".join(trs) + "</tbody></table>"
            )

        section_blocks: list[str] = []
        for sec in profile.effective_sections():
            sec_rows = [r for r in drops_to_send if r.get("section_id") == sec.id]
            section_blocks.append(
                f"<h2 style='margin:18px 0 10px;font-size:16px;color:#0f172a;'>"
                f"{esc(sec.title)} ({len(sec_rows)})</h2>{render_table(sec_rows)}"
            )

        return (
            "<!doctype html><html><body style='margin:0;padding:16px;background:#f8fafc;"
            "font-family:Arial,Helvetica,sans-serif;color:#0f172a;'>"
            "<div style='max-width:780px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;"
            "border-radius:12px;overflow:hidden;'>"
            "<div style='background:#0f172a;color:#ffffff;padding:20px 24px;'>"
            "<div style='font-size:12px;color:#38bdf8;font-weight:700;letter-spacing:0.05em;'>"
            "DIRECT CAREER PORTAL SNIPER &middot; FRESH DROPS</div>"
            f"<h1 style='margin:6px 0 6px;font-size:20px;color:#ffffff;'>{esc(profile.display_name)}</h1>"
            "<div style='font-size:13px;color:#cbd5e1;'>"
            f"Date: <strong>{esc(str(bundle.get('report_date_ist', '')))}</strong> &nbsp;|&nbsp; "
            f"Boards Scanned: <strong>{int(bundle.get('total_orgs_polled', 0))}</strong> &nbsp;|&nbsp; "
            f"New Drops: <strong>{len(drops_to_send)}</strong> &nbsp;|&nbsp; "
            f"Total Open: <strong>{int(bundle.get('total_open_matches', 0))}</strong>"
            "</div>"
            "<div style='margin-top:14px;'>"
            f"<a href='{esc(latest_url, quote=True)}' style='background:#0284c7;color:#ffffff;text-decoration:none;"
            "padding:8px 14px;border-radius:7px;font-weight:600;font-size:13px;display:inline-block;margin-right:8px;'>"
            "Open Live Doc &#8599;</a>"
            f"<a href='{esc(daily_url, quote=True)}' style='background:#334155;color:#ffffff;text-decoration:none;"
            "padding:8px 14px;border-radius:7px;font-weight:600;font-size:13px;display:inline-block;'>"
            "Today's Snapshot &#8599;</a>"
            "</div></div>"
            "<div style='padding:14px 24px 22px;'>"
            + "".join(section_blocks)
            + "<p style='margin-top:18px;font-size:12px;color:#64748b;'>"
            "Automated direct career portal scan across 1,137+ company ATS boards. CSV attached for tracking.</p>"
            "</div></div></body></html>"
        )

    def build_message(
        self,
        profile: FriendProfileConfig,
        bundle: dict[str, Any],
        drops_to_send: list[dict[str, Any]],
        recipients: list[str],
        csv_path: Path | str | None = None,
    ) -> EmailMessage:
        report_date = str(bundle.get("report_date_ist") or "")
        base_url = f"https://github.com/{self.repo_slug}/blob/{self.branch}/friends/{profile.profile_id}"
        latest_url = f"{base_url}/latest.md"
        daily_url = f"{base_url}/daily/{report_date}.md"

        msg = EmailMessage()
        msg["Subject"] = f"🎯 {len(drops_to_send)} New Job Drops — {profile.display_name} ({report_date})"
        msg["From"] = self.smtp_user
        msg["To"] = ", ".join(recipients)
        msg.set_content(
            f"{profile.display_name} ({report_date})\n"
            f"New Drops: {len(drops_to_send)} | Boards Scanned: {bundle.get('total_orgs_polled', 0)}\n"
            f"Full Live Doc: {latest_url}\n"
            f"Today's Snapshot: {daily_url}\n"
        )
        msg.add_alternative(self.build_email_html(profile, bundle, drops_to_send), subtype="html")
        if csv_path:
            cpath = Path(csv_path)
            if cpath.exists():
                msg.add_attachment(
                    cpath.read_bytes(),
                    maintype="text",
                    subtype="csv",
                    filename=f"job_drops_{report_date or 'latest'}.csv",
                )
        return msg

    def send_digest(
        self,
        profile: FriendProfileConfig,
        bundle: dict[str, Any],
        csv_path: Path | str | None = None,
        force_send: bool = False,
    ) -> dict[str, Any]:
        """Sends Gmail SMTP SSL digest when enabled, configured, and fresh drops exist."""
        if not profile.enable_email_digest and not force_send:
            return {"sent": False, "reason": "disabled_in_profile", "recipients_count": 0, "drops_included": 0}
        recipients = self.get_recipients(profile.profile_id)
        if not recipients:
            return {"sent": False, "reason": "no_recipients_configured", "recipients_count": 0, "drops_included": 0}
        if not self.smtp_user or not self.smtp_password:
            return {
                "sent": False,
                "reason": "smtp_credentials_missing",
                "recipients_count": len(recipients),
                "drops_included": 0,
            }

        fresh_drops = list(bundle.get("drops") or [])
        drops_to_send = fresh_drops if fresh_drops else (list(bundle.get("daily_drops") or []) if force_send else [])
        if not drops_to_send and not (profile.send_email_when_empty or force_send):
            return {
                "sent": False,
                "reason": "no_fresh_drops",
                "recipients_count": len(recipients),
                "drops_included": 0,
            }

        msg = self.build_message(profile, bundle, drops_to_send, recipients, csv_path=csv_path)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as server:
            server.login(self.smtp_user, self.smtp_password)
            server.send_message(msg)
        return {
            "sent": True,
            "reason": "ok",
            "recipients_count": len(recipients),
            "drops_included": len(drops_to_send),
        }
