"""
Centralized, Zero-Secret Typed Configuration & Dynamic Availability Resolver.

Loads ``config.yaml`` (plus an optional gitignored local overlay at
``data/profile/availability_override.json`` so production worktrees can flip
``serving_notice`` / ``last_working_day`` locally without causing
``git pull origin main`` conflicts).

Strict Invariants:
- Never reads or requires ``.env`` secrets or ``candidate_master_data.json`` at import time
  so GitHub Actions CI runners (``ubuntu-latest``) execute cleanly with zero local profile files.
- Preserves legacy ``discovery.*`` keys while giving top-level ``targeting.*`` runtime precedence.
- Zero CTC filtering knobs — prioritizes landing Tier-1 interviews.
"""

from __future__ import annotations

import json
import os
from datetime import date
from functools import lru_cache
from typing import Any

import yaml
from pydantic import BaseModel, Field

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_CONFIG_PATH = os.path.join(PROJECT_ROOT, "config.yaml")
DEFAULT_AVAILABILITY_OVERRIDE_PATH = os.path.join(PROJECT_ROOT, "data", "profile", "availability_override.json")

VALID_TARGETING_MODES = ("tier1_balanced", "tier1_strict", "denylist_ranked", "broad")
VALID_AVAILABILITY_STATUSES = ("employed_not_serving", "serving_notice", "immediate")


class TargetingConfig(BaseModel):
    """Configurable Tier-1 discovery aperture, anti-starvation floor, and track switches."""

    mode: str = Field(
        default="tier1_balanced",
        description="tier1_balanced | tier1_strict | denylist_ranked | broad",
    )
    allowed_tiers: list[str] = Field(
        default_factory=lambda: ["TIER_0_DREAM", "TIER_1A_FORTRESS", "TIER_1B_PRODUCT_GCC"]
    )
    strict_allowed_tiers: list[str] = Field(default_factory=lambda: ["TIER_0_DREAM", "TIER_1A_FORTRESS"])
    allow_high_signal_ai_qa_unknown_orgs: bool = True
    min_daily_staging_floor: int = Field(
        default=5,
        ge=0,
        description="Anti-starvation safety floor: backfill non-denied TIER_2_PRODUCT if daily yield < floor.",
    )
    auto_bank_discovered_ats: bool = False
    enable_hirist: bool = False
    enable_instahyre: bool = False
    enable_global_remote_aggregators: bool = False
    enable_ai_eval_platforms: bool = True
    enable_linkedin_recommended: bool = False
    enable_linkedin_similar: bool = False
    max_company_pages_per_run: int = Field(
        default=15,
        ge=1,
        le=35,
        description="Safe cap below LinkedIn's ~44-request HTTP 429 ceiling; rotates daily across priority slugs.",
    )
    priority_company_slugs: list[str] = Field(default_factory=list)
    extra_company_allowlist: list[str] = Field(default_factory=list)
    extra_company_denylist: list[str] = Field(default_factory=list)

    def effective_allowed_tiers(self) -> set[str]:
        """Returns the effective set of allowed company tiers for the active mode (honors user narrowing)."""
        m = (self.mode or "tier1_balanced").strip().lower()
        if m == "tier1_strict":
            return set(self.strict_allowed_tiers) if self.strict_allowed_tiers else {"TIER_0_DREAM", "TIER_1A_FORTRESS"}
        if m == "tier1_balanced":
            return (
                set(self.allowed_tiers)
                if self.allowed_tiers
                else {"TIER_0_DREAM", "TIER_1A_FORTRESS", "TIER_1B_PRODUCT_GCC"}
            )
        return {"TIER_0_DREAM", "TIER_1A_FORTRESS", "TIER_1B_PRODUCT_GCC", "TIER_2_MID"}


class AvailabilityConfig(BaseModel):
    """Dynamic notice-period & serving-notice availability config (zero CTC fields)."""

    status: str = Field(
        default="employed_not_serving",
        description="employed_not_serving | serving_notice | immediate",
    )
    base_notice_days: int = Field(default=60, ge=0, le=120)
    resignation_date: str | None = Field(default=None, description="Optional YYYY-MM-DD")
    last_working_day: str | None = Field(default=None, description="YYYY-MM-DD when serving_notice")
    buyout_available: bool = True
    buyout_days: int = Field(default=30, ge=0, le=90)
    holding_offer: bool = False


class AvailabilityState(BaseModel):
    """Computed point-in-time availability values for ATS forms, Workday, and Naukri."""

    status: str
    is_serving_notice: bool
    is_immediate: bool
    holding_offer: bool
    buyout_available: bool
    buyout_days: int
    remaining_days: int
    notice_days_numeric: str
    notice_text: str
    bucket_label: str
    dropdown_preferences: list[str]
    availability_phrase: str
    last_working_day_iso: str | None = None
    last_working_day_display: str | None = None

    def format_lwd(self, fmt: str = "ISO") -> str:
        """Formats LWD (or estimated start date) into ISO, US (MM/DD/YYYY), or IN (DD/MM/YYYY)."""
        if not self.last_working_day_iso:
            return self.notice_text
        dt = date.fromisoformat(self.last_working_day_iso)
        f_up = (fmt or "ISO").upper()
        if f_up in ("US", "MM/DD/YYYY"):
            return dt.strftime("%m/%d/%Y")
        if f_up in ("IN", "UK", "DD/MM/YYYY"):
            return dt.strftime("%d/%m/%Y")
        if f_up in ("DISPLAY", "SHORT"):
            return dt.strftime("%d %b %Y")
        return dt.isoformat()


class FilterConfig(BaseModel):
    """Configurable experience bounds for LinkedInJobFilter."""

    min_exp_years: int = Field(default=4, ge=0, le=20)
    max_exp_years: int = Field(default=9, ge=1, le=30)


class RoutingConfig(BaseModel):
    """Referral-first SLA windows."""

    referral_sla_hours: int = Field(default=48, ge=0, le=168)
    fortress_sla_hours: int = Field(default=72, ge=0, le=168)
    early_applicant_override_max: int = Field(default=25, ge=0, le=200)


class NaukriConfig(BaseModel):
    """Naukri Resdex headline & structured profile sync controls."""

    sync_structured_notice: bool = Field(
        default=False,
        description="Opt-in guard for Basic Details modal edits; headline rotation always stays active.",
    )


class AppConfig(BaseModel):
    """Root typed configuration loaded from config.yaml."""

    discovery: dict[str, Any] = Field(default_factory=dict)
    search_profiles: list[dict[str, Any]] = Field(default_factory=list)
    targeting: TargetingConfig = Field(default_factory=TargetingConfig)
    availability: AvailabilityConfig = Field(default_factory=AvailabilityConfig)
    filters: FilterConfig = Field(default_factory=FilterConfig)
    routing: RoutingConfig = Field(default_factory=RoutingConfig)
    naukri: NaukriConfig = Field(default_factory=NaukriConfig)
    resume_path: str = "data/resume_profile.json"
    browser_profile_dir: str = ".browser_data"
    llm: dict[str, Any] = Field(default_factory=dict)
    safety_governor: dict[str, Any] = Field(default_factory=lambda: {"daily_limit": 200})

    def effective_enable_recommended_feed(self) -> bool:
        """Gives targeting.enable_linkedin_recommended precedence when in Sniper mode."""
        mode = (self.targeting.mode or "tier1_balanced").strip().lower()
        if mode in ("tier1_balanced", "tier1_strict"):
            return bool(self.targeting.enable_linkedin_recommended)
        return bool(self.discovery.get("enable_recommended_feed", True))

    def effective_enable_similar_jobs(self) -> bool:
        """Gives targeting.enable_linkedin_similar precedence when in Sniper mode."""
        mode = (self.targeting.mode or "tier1_balanced").strip().lower()
        if mode in ("tier1_balanced", "tier1_strict"):
            return bool(self.targeting.enable_linkedin_similar)
        return bool(self.discovery.get("enable_similar_jobs", True))

    def get_rotated_company_slugs(self, today: date | None = None) -> list[str]:
        """
        Returns a rate-limit-safe daily slice of LinkedIn company slugs
        (<= targeting.max_company_pages_per_run) to stay safely below LinkedIn's ~44-request HTTP 429 ceiling.
        """
        today_dt = today or date.today()
        mode = (self.targeting.mode or "tier1_balanced").strip().lower()
        base_slugs = list(self.discovery.get("target_company_slugs") or [])
        priority_slugs = list(self.targeting.priority_company_slugs or [])

        # Combine deduplicated list, preserving order
        combined: list[str] = []
        seen: set[str] = set()
        pool = (
            (priority_slugs + base_slugs)
            if mode in ("tier1_balanced", "tier1_strict")
            else (base_slugs + priority_slugs)
        )
        for s in pool:
            slug = str(s or "").strip()
            if slug and slug.lower() not in seen:
                seen.add(slug.lower())
                combined.append(slug)

        cap = max(1, int(self.targeting.max_company_pages_per_run or 15))
        if len(combined) <= cap:
            return combined

        # Deterministic daily round-robin rotation so all Tier-1 non-ATS orgs are covered every ~2 days
        day_idx = today_dt.toordinal()
        start = (day_idx * cap) % len(combined)
        rotated = combined[start:] + combined[:start]
        return rotated[:cap]


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def compute_effective_availability(
    avail: AvailabilityConfig | None = None,
    today: date | None = None,
) -> AvailabilityState:
    """
    Computes exact runtime notice days, bucket labels, and dropdown preference order
    from ``AvailabilityConfig`` and ``today``.

    - ``employed_not_serving``: returns ``base_notice_days`` (default ``60`` / ``"60 Days"``).
    - ``serving_notice`` with ``last_working_day``: dynamically counts down
      ``remaining_days = max(0, (lwd - today).days)`` and maps cleanly into
      Immediate / 15 Days / 30 Days / 45 Days / 60 Days ATS buckets.
    - ``immediate``: returns ``0`` / ``"Immediate"``.
    """
    cfg = avail or AvailabilityConfig()
    today_dt = today or date.today()
    status = (cfg.status or "employed_not_serving").strip().lower()
    if status not in VALID_AVAILABILITY_STATUSES:
        status = "employed_not_serving"

    lwd_dt = _parse_iso_date(cfg.last_working_day)
    lwd_iso = lwd_dt.isoformat() if lwd_dt else None
    lwd_disp = lwd_dt.strftime("%d %b %Y") if lwd_dt else None

    if status == "immediate":
        remaining = 0
        is_serving = False
        is_immediate = True
    elif status == "serving_notice":
        is_serving = True
        if lwd_dt is not None:
            remaining = max(0, (lwd_dt - today_dt).days)
        else:
            remaining = max(0, int(cfg.base_notice_days))
        is_immediate = remaining <= 7
    else:
        is_serving = False
        is_immediate = int(cfg.base_notice_days) == 0
        remaining = max(0, int(cfg.base_notice_days))

    # Map remaining days into clean ATS text + ordered dropdown match preferences
    if remaining == 0 or is_immediate:
        notice_text = "Immediate" if remaining == 0 else f"{remaining} Days"
        bucket_label = "Immediate"
        dropdown_prefs = [
            "Immediate",
            "Immediately",
            "0-15 Days",
            "15 Days or less",
            "Less than 15 days",
            "15 Days",
            "2 Weeks",
            "Serving Notice",
        ]
        avail_phrase = (
            "Immediately available" if remaining == 0 else f"Within {remaining} days (LWD: {lwd_disp or 'Immediate'})"
        )
    elif remaining <= 15:
        notice_text = f"{remaining} Days"
        bucket_label = "15 Days or less"
        dropdown_prefs = [
            "15 Days or less",
            "15 Days",
            "0-15 Days",
            "Less than 15 days",
            "2 Weeks",
            "Immediate",
            "30 Days",
            "1 Month",
        ]
        avail_phrase = f"Within 15 days ({remaining} days remaining)"
    elif remaining <= 30:
        notice_text = f"{remaining} Days" if is_serving else "30 Days"
        bucket_label = "30 Days"
        dropdown_prefs = [
            "30 Days",
            "1 Month",
            "One Month",
            "15-30 Days",
            "Less than 30 days",
            "4 Weeks",
            "Serving Notice",
        ]
        avail_phrase = f"Within 1 month ({remaining} days remaining)"
    elif remaining <= 45:
        notice_text = f"{remaining} Days" if is_serving else "45 Days"
        bucket_label = "45 Days"
        dropdown_prefs = [
            "45 Days",
            "31-45 Days",
            "30-45 Days",
            "1.5 Months",
            "60 Days",
            "2 Months",
        ]
        avail_phrase = f"Within 45 days ({remaining} days remaining)"
    else:
        notice_text = f"{remaining} Days" if is_serving else f"{int(cfg.base_notice_days)} Days"
        bucket_label = "60 Days"
        dropdown_prefs = [
            "60 Days",
            "2 Months",
            "Two Months",
            "31-60 Days",
            "60",
            "2 Month",
        ]
        avail_phrase = "Within 2 months after offer acceptance"

    return AvailabilityState(
        status=status,
        is_serving_notice=is_serving,
        is_immediate=is_immediate,
        holding_offer=bool(cfg.holding_offer),
        buyout_available=bool(cfg.buyout_available),
        buyout_days=int(cfg.buyout_days),
        remaining_days=remaining,
        notice_days_numeric=str(remaining),
        notice_text=notice_text,
        bucket_label=bucket_label,
        dropdown_preferences=dropdown_prefs,
        availability_phrase=avail_phrase,
        last_working_day_iso=lwd_iso,
        last_working_day_display=lwd_disp,
    )


def _load_local_availability_override(override_path: str | None = None) -> dict[str, Any]:
    """Loads optional gitignored data/profile/availability_override.json cleanly if present."""
    path = override_path or DEFAULT_AVAILABILITY_OVERRIDE_PATH
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


@lru_cache(maxsize=8)
def _load_cached_app_config(config_path: str, override_path: str, cache_key: tuple[int, int, int, int]) -> AppConfig:
    del cache_key  # Included strictly for nanosecond mtime + size cache invalidation
    raw: dict[str, Any] = {}
    if os.path.exists(config_path):
        try:
            with open(config_path, encoding="utf-8") as f:
                loaded = yaml.safe_load(f)
            if isinstance(loaded, dict):
                raw = loaded
        except Exception:
            raw = {}

    # Merge optional local availability override (zero git conflict in production worktrees)
    override = _load_local_availability_override(override_path)
    if override:
        avail_raw = dict(raw.get("availability") or {})
        nullable_keys = {"last_working_day", "resignation_date"}
        for k, v in override.items():
            if v is not None or k in nullable_keys:
                avail_raw[k] = v
        raw["availability"] = avail_raw

    try:
        return AppConfig.model_validate(raw)
    except Exception:
        # Fallback cleanly if local override JSON had an out-of-range field
        raw.pop("availability", None)
        return AppConfig.model_validate(raw)


def clear_config_cache() -> None:
    """Explicitly clears cached AppConfig after writing availability_override.json."""
    _load_cached_app_config.cache_clear()


def _file_stat_key(path: str) -> tuple[int, int]:
    try:
        st = os.stat(path)
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return (0, 0)


def load_app_config(
    config_path: str | None = None,
    override_path: str | None = None,
) -> AppConfig:
    """Loads and caches AppConfig with nanosecond mtime + byte-size invalidation."""
    c_path = os.path.abspath(config_path or DEFAULT_CONFIG_PATH)
    o_path = os.path.abspath(override_path or DEFAULT_AVAILABILITY_OVERRIDE_PATH)
    c_mtime_ns, c_size = _file_stat_key(c_path)
    o_mtime_ns, o_size = _file_stat_key(o_path)
    return _load_cached_app_config(c_path, o_path, (c_mtime_ns, c_size, o_mtime_ns, o_size))


def get_effective_availability(
    config_path: str | None = None,
    today: date | None = None,
) -> AvailabilityState:
    """Convenience helper returning the live computed AvailabilityState."""
    cfg = load_app_config(config_path=config_path)
    return compute_effective_availability(cfg.availability, today=today)
