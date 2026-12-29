#!/usr/bin/env python3
"""
Verification Gate 125: Zero-Loss Flagship Tailoring & Workday Stale-Resume Purge Gate
=====================================================================================
Validates:
1. Canonical master roles (where vault == canonical bullets) preserve 100% of flagship bullets
   verbatim with deterministic JD-weighted ordering (zero LLM truncation or dropped proofs).
2. `TailoredBulletsResponse` schema guides 5-6 flagship bullets (never 3-4).
3. `_guard_ai_truncation()` restores full verbatim canonical proofs whenever a multi-variant AI
   rewrite cuts >20% of a flagship bullet (e.g., stripping Kong AI Gateway / 472 pytest tests).
4. `ATSAssistedFiller._ensure_workday_fresh_resume_attached()` purges stale carried-over Workday
   PDFs (from 'Use My Last Application') and duplicate PDFs before attaching the fresh target PDF,
   while skipping redundant re-uploads when ONLY the exact target PDF is already attached.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.autofill.ats_filler import ATSAssistedFiller
from src.tailor.llm_provider import TailoredBulletsResponse
from src.tailor.resume_tailorer import ResumeTailorer


class _FakeLocator:
    def __init__(self, target: _FakeWorkdayTarget, selector: str):
        self._target = target
        self._selector = selector
        self._index: int | None = None

    @property
    def first(self) -> _FakeLocator:
        clone = _FakeLocator(self._target, self._selector)
        clone._index = 0
        return clone

    def nth(self, idx: int) -> _FakeLocator:
        clone = _FakeLocator(self._target, self._selector)
        clone._index = idx
        return clone

    async def count(self) -> int:
        if "error" in self._selector:
            return 1 if self._target.has_upload_err else 0
        if "file-upload-item-name" in self._selector:
            return len(self._target.attached_files)
        if "delete-file" in self._selector or "Delete" in self._selector or "file-upload-item" in self._selector:
            return len(self._target.attached_files)
        if "input[type='file']" in self._selector:
            return 1
        return 0

    async def inner_text(self) -> str:
        idx = self._index or 0
        return self._target.attached_files[idx]

    async def click(self, force: bool = False, timeout: int = 3000) -> None:
        self._target.delete_clicks += 1
        if self._target.attached_files:
            self._target.attached_files.pop(0)

    async def set_input_files(self, path: str) -> None:
        fname = os.path.basename(path)
        self._target.uploaded_paths.append(path)
        self._target.attached_files.append(fname)


class _FakeWorkdayTarget:
    def __init__(self, attached_files: list[str], has_upload_err: bool = False):
        self.attached_files = list(attached_files)
        self.has_upload_err = has_upload_err
        self.delete_clicks = 0
        self.uploaded_paths: list[str] = []

    def locator(self, selector: str) -> _FakeLocator:
        return _FakeLocator(self, selector)


def test_zero_loss_flagship_tailoring():
    print("🔍 Step 1: Testing Zero-Loss Flagship Canonical Reordering & Anti-Truncation Guard...")

    # 1. Schema must request 5-6 flagship bullets (never 3-4)
    schema = TailoredBulletsResponse.model_json_schema()
    desc = schema["properties"]["tailored_bullets"]["description"]
    assert "3-4" not in desc and "5-6" in desc, f"Unexpected TailoredBulletsResponse description: {desc}"

    # 2. Deterministic JD-weighted ordering preserves 100% of canonical bullets verbatim
    sample_canon = [
        "Automation Practices & Code Review: Led automation standards and mentorship for a 10+ member QA team, reviewing 95% of pull requests.",
        "Mosaic Automation Framework: Architected the Mosaic UI and API automation framework using Java, REST Assured, Selenium with Page Object Model, and Cucumber BDD across 6+ airline programs; 1,500+ Docker-containerized tests cut regression effort by 90%.",
        "AI Defect Triage Platform (BugBot v2): Re-architected an in-framework listener into a decoupled Python 3.12 service on AWS EKS and Kubernetes Argo Workflows polling Harness CI with zero test-repo coupling. Built Azure DevOps duplicate and regression search, structured Claude tool calls via Kong AI Gateway with Opus and Haiku fallback, deterministic ID-grounding guardrails, and 472 offline pytest tests, cutting triage effort by 70%.",
        "STLC Agentic Toolkit (v2.0): Refactored a 12-agent prototype into a context-isolated Default Agent with lazy-loaded workflows, 2 isolated subagents, deterministic CLI and API probes, and code-enforced write-approval gates verified by 125 automated checks, cutting STLC delivery time by 60% with a 6x dry-run speedup.",
        "AI Quality Insights: Built an EQE compliance tracker in Python with Microsoft Teams webhooks, GitHub AI API, and Ollama cutting manual monitoring by 80%.",
        "Log Monitoring: Automated daily error-log analysis across 30+ microservices using Kibana, Dynatrace, and Kafka event logs, catching 2-4 critical defects before each release.",
    ]

    # AI / Forward-Deployed JD must float BugBot v2 & STLC v2.0 to top while keeping all 6 verbatim
    ai_ranked = ResumeTailorer._rank_canonical_bullets_for_jd(
        sample_canon,
        job_text="Senior Analyst, Forward Deployed Quality Engineer — Agentic AI, Python, Kubernetes, Argo Workflows, Claude, pytest",
        keywords=["Python", "Kubernetes", "Argo Workflows", "Pytest", "Agentic AI", "Claude"],
    )
    assert len(ai_ranked) == len(sample_canon), "Must preserve all 6 canonical bullets"
    assert set(ai_ranked) == set(sample_canon), "Zero verbatim text loss permitted"
    assert "BugBot v2" in ai_ranked[0], f"Expected BugBot v2 at #1 for AI/K8s JD, got: {ai_ranked[0][:60]}"
    assert any("STLC Agentic Toolkit" in b for b in ai_ranked[:3]), "Expected STLC v2.0 in top 3 for Agentic AI JD"

    # Java / REST Assured / Selenium JD must float Mosaic Automation Framework to #1 while keeping all 6 verbatim
    java_ranked = ResumeTailorer._rank_canonical_bullets_for_jd(
        sample_canon,
        job_text="Automation Test Engineer — Java, Selenium, REST Assured, Cucumber BDD, Docker, Harness CI/CD",
        keywords=["Java", "Selenium", "REST Assured", "Cucumber", "BDD", "Docker", "Harness"],
    )
    assert len(java_ranked) == len(sample_canon)
    assert "Mosaic Automation Framework" in java_ranked[0], (
        f"Expected Mosaic at #1 for Java/Selenium/BDD JD, got: {java_ranked[0][:60]}"
    )

    # 3. Anti-truncation guard restores verbatim proof if a multi-variant LLM cuts >20% of BugBot v2
    truncated_ai = [
        "AI Defect Triage Platform (BugBot v2): Re-architected an in-framework listener into a decoupled Python 3.12 service on AWS EKS and Kubernetes Argo Workflows, cutting triage effort by 70%.",
        sample_canon[1],
    ]
    guarded = ResumeTailorer._guard_ai_truncation(truncated_ai, sample_canon)
    assert "Kong AI Gateway" in guarded[0] and "472 offline pytest tests" in guarded[0], (
        f"Anti-truncation guard failed to restore stripped BugBot v2 architecture details: {guarded[0]}"
    )

    # 4. Top-up restores all 6 flagship proofs (including STLC Agentic Toolkit v2.0)
    topped = ResumeTailorer._top_up_unique_bullets(guarded, sample_canon, target_count=6)
    assert len(topped) == 6, f"Expected 6 flagship bullets after top-up, got {len(topped)}"
    assert any("STLC Agentic Toolkit" in b for b in topped), "STLC Agentic Toolkit v2.0 must be preserved!"

    # 5. Live ResumeTailorer against current profile preserves exact canonical flagship bullet count verbatim
    tailorer = ResumeTailorer(use_ai=True)
    orig_vl = list(tailorer.master_data["experience_history"][0]["achievements"])
    res = tailorer.tailor_job_payload(
        {
            "job_id": "mufg_fdqe_gate125",
            "job_details": {
                "title": "Senior Analyst, Forward Deployed Quality Engineer",
                "company": "MUFG",
                "requirements": "Python, Kubernetes, Agentic AI, Docker, REST Assured, Java, CI/CD.",
            },
        }
    )
    tailored_vl = res["tailored_resume"]["experience_history"][0]["achievements"]
    assert len(tailored_vl) == len(orig_vl), f"Expected {len(orig_vl)} flagship bullets, got {len(tailored_vl)}"
    assert set(tailored_vl) == set(orig_vl), "Canonical master bullets must not be dropped or truncated!"
    print(
        f"   ✅ Zero-loss flagship tailoring verified ({len(tailored_vl)}/{len(orig_vl)} canonical bullets verbatim)!"
    )


def test_workday_stale_resume_purge_gate():
    print("🔍 Step 2: Testing Workday 'Use My Last Application' Stale-Resume Purge Gate...")
    filler = ATSAssistedFiller.__new__(ATSAssistedFiller)

    with tempfile.TemporaryDirectory() as tmpdir:
        fresh_pdf = os.path.join(tmpdir, "Manjunath_HK_MUFG_45054048_Resume.pdf")
        with open(fresh_pdf, "wb") as fp:
            fp.write(b"%PDF-1.4 fresh-pr56")

        # Scenario A: Workday carried over stale Nov 5 PDF (44868433) via 'Use My Last Application'
        target_stale = _FakeWorkdayTarget(attached_files=["Manjunath_HK_MUFG_44868433_Resume.pdf"])
        attached_a, delta_a = asyncio.run(
            filler._ensure_workday_fresh_resume_attached(target_stale, resume_pdf_path=fresh_pdf, company="MUFG")
        )
        assert attached_a is True and delta_a == 1
        assert target_stale.delete_clicks == 1, (
            f"Expected stale PDF to be deleted once, got {target_stale.delete_clicks}"
        )
        assert target_stale.attached_files == ["Manjunath_HK_MUFG_45054048_Resume.pdf"], (
            f"Expected ONLY fresh PDF attached, got {target_stale.attached_files}"
        )

        # Scenario B: Workday has BOTH old Nov 5 PDF and fresh Dec 26 PDF attached simultaneously
        target_dup = _FakeWorkdayTarget(
            attached_files=[
                "Manjunath_HK_MUFG_44868433_Resume.pdf",
                "Manjunath_HK_MUFG_45054048_Resume.pdf",
            ]
        )
        attached_b, _ = asyncio.run(
            filler._ensure_workday_fresh_resume_attached(target_dup, resume_pdf_path=fresh_pdf, company="MUFG")
        )
        assert attached_b is True
        assert target_dup.attached_files == ["Manjunath_HK_MUFG_45054048_Resume.pdf"], (
            f"Duplicate stale attachment must be purged; got {target_dup.attached_files}"
        )

        # Scenario C: Exact fresh PDF is already the SOLE attached file -> zero deletions, zero re-upload
        target_exact = _FakeWorkdayTarget(attached_files=["Manjunath_HK_MUFG_45054048_Resume.pdf"])
        attached_c, delta_c = asyncio.run(
            filler._ensure_workday_fresh_resume_attached(target_exact, resume_pdf_path=fresh_pdf, company="MUFG")
        )
        assert attached_c is True and delta_c == 0
        assert target_exact.delete_clicks == 0 and len(target_exact.uploaded_paths) == 0

    print("   ✅ Workday stale-resume purge & exact-match verification passed all 3 scenarios!")


if __name__ == "__main__":
    print("=" * 72)
    print("  GATE 125: ZERO-LOSS FLAGSHIP TAILORING & WORKDAY STALE-PDF PURGE GATE")
    print("=" * 72)
    test_zero_loss_flagship_tailoring()
    test_workday_stale_resume_purge_gate()
    print("=" * 72)
    print("🎉 ALL GATE 125 ASSERTIONS PASSED!")
    print("=" * 72)
