"""
Normalized Data Schemas for Multi-Source Ingestion & Application Copilot.
Supports Greenhouse, Lever, Ashby, and LinkedIn postings.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class JobListing(BaseModel):
    id: str = Field(description="Unique composite key: {source}_{company}_{external_id}")
    source: str = Field(
        description="greenhouse | lever | ashby | workday | smartrecruiters | rippling | workable | recruitee | oracle_hcm | atlassian | talentbrew | linkedin"
    )
    company_name: str
    job_title: str
    location: str
    is_remote: bool = False
    is_dream_org: bool = Field(default=False, description="Flag indicating tier-1 dream company status")
    company_tier: str | None = Field(
        default=None,
        description="TIER_0_DREAM | TIER_1A_FORTRESS | TIER_1B_PRODUCT_GCC | TIER_2_MID | AI_SIGNAL_EXCEPTION",
    )
    job_description_raw: str
    job_description_clean: str
    url: str
    salary_range: str | None = None
    extracted_skills: list[str] = Field(default_factory=list)
    screening_questions: list[dict[str, Any]] = Field(default_factory=list)
    posted_at: datetime | None = None
    discovered_at: datetime = Field(default_factory=datetime.utcnow)
    status: str = Field(default="pending", description="pending | approved | rejected | applied")


class TargetCompany(BaseModel):
    name: str
    ats_provider: str = Field(
        description="greenhouse | lever | ashby | workday | smartrecruiters | rippling | workable | recruitee | oracle_hcm | atlassian | talentbrew | hirist | instahyre"
    )
    slug: str
    domain: str | None = None
    active: bool = True
    industry: str | None = None
    is_dream_org: bool = Field(default=False, description="Whether company is tagged as an elite Dream Org")
    tier: str | None = Field(
        default=None,
        description="TIER_0_DREAM | TIER_1A_FORTRESS | TIER_1B_PRODUCT_GCC | TIER_2_MID | DENY_SERVICES_STAFFING | DENY_AGGREGATOR",
    )
    org_category: str | None = Field(
        default=None,
        description="dream_maang_ai | fortress_gcc | product_unicorn | quality_gcc | mid_tier | services_staffing | aggregator | ai_eval",
    )
    site: str | None = Field(default=None, description="Workday site name if applicable")
    datacenter: str | None = Field(default="wd3", description="Workday datacenter if applicable")
    career_url: str | None = Field(default=None, description="Explicit official career portal URL if applicable")
