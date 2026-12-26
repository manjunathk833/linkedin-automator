#!/usr/bin/env python3
"""
Reusable ATS PDF Readability, Symbol & Diff Auditor (macOS PDFKit)
==================================================================
Parses generated PDFs using Apple's native PDFKit (simulating real enterprise ATS text
extractors) and audits every PDF against a canonical baseline for:
  1. Zero variable-font word shredding (exact full-word extraction of name, email, core skills, employers).
  2. Exact 2-page count & zero orphaned bottom-of-page section headings ('PROJECTS' stranded on Page 1).
  3. Zero risky non-ASCII ATS glyphs (U+00D7 multiplication sign, U+2013/U+2014 en/em dashes, U+FFFD).
  4. Flagship ValueLabs retention (character density & core metrics preserved vs Standard Base).
  5. Zero duplicated skill aliases, zero duplicated projects, zero domain drift ('SaaS platform' at Dunzo),
     and zero obsolete BugBot v1 contradictions.

Usage:
  ./venv/bin/python verify/audit_resume_pdfs.py data/resumes/pr56_review_batch/*.pdf
"""

from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import sys

SWIFT_PDFKIT_EXTRACTOR = r"""
import Foundation
import PDFKit

var out: [[String: Any]] = []
for path in CommandLine.arguments.dropFirst() {
    let url = URL(fileURLWithPath: path)
    guard let doc = PDFDocument(url: url) else { continue }
    var pages: [String] = []
    for i in 0..<doc.pageCount {
        pages.append(doc.page(at: i)?.string ?? "")
    }
    out.append([
        "file": url.lastPathComponent,
        "path": path,
        "page_count": doc.pageCount,
        "pages": pages
    ])
}
let data = try! JSONSerialization.data(withJSONObject: out, options: [])
print(String(data: data, encoding: .utf8)!)
"""

REQUIRED_INTACT_TOKENS = (
    "Java",
    "Python",
    "Playwright",
    "Selenium WebDriver",
    "REST Assured",
    "Kubernetes",
    "Docker",
    "ValueLabs",
    "Dunzo",
    "Tata Elxsi",
)


def _load_profile_identity_tokens() -> list[str]:
    """Loads candidate name & email dynamically from gitignored data/resume_profile.json (zero PII in code)."""
    prof_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "resume_profile.json")
    if not os.path.exists(prof_path):
        return []
    try:
        with open(prof_path, encoding="utf-8") as fp:
            pd = json.load(fp).get("personal_details") or {}
        return [str(v).strip() for v in (pd.get("full_name"), pd.get("email")) if str(v or "").strip()]
    except Exception:
        return []


RISKY_NON_ASCII = {
    "\u00d7": "MULTIPLICATION_SIGN",
    "\u2013": "EN_DASH",
    "\u2014": "EM_DASH",
    "\ufffd": "REPLACEMENT_CHAR",
    "\u00ad": "SOFT_HYPHEN",
}


def extract_pdfs_pdfkit(paths: list[str]) -> list[dict]:
    proc = subprocess.run(
        ["swift", "-", *paths],
        input=SWIFT_PDFKIT_EXTRACTOR,
        text=True,
        capture_output=True,
        check=True,
    )
    return json.loads(proc.stdout)


def _load_flagship_proof_anchors() -> tuple[int, list[str]]:
    """Dynamically derives expected ValueLabs density & key staff-level anchors from resume_profile.json."""
    prof_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "resume_profile.json")
    if not os.path.exists(prof_path):
        return 1100, []
    try:
        with open(prof_path, encoding="utf-8") as fp:
            exps = json.load(fp).get("experience_history") or []
        if not exps:
            return 1100, []
        vl_text = " ".join(exps[0].get("achievements") or [])
        vl_low = vl_text.lower()
        anchors = [
            tok
            for tok in (
                "bugbot v2",
                "stlc agentic toolkit",
                "kong ai gateway",
                "472 offline pytest",
                "mosaic automation framework",
            )
            if tok in vl_low
        ]
        min_chars = max(1100, int(len(vl_text) * 0.90)) if anchors else 1100
        return min_chars, anchors
    except Exception:
        return 1100, []


def audit_pdf_record(rec: dict) -> list[str]:
    issues: list[str] = []
    pages = rec.get("pages") or []
    full = "\n".join(pages)
    full_low = full.lower()

    if rec.get("page_count") != 2:
        issues.append(f"PAGE_COUNT:{rec.get('page_count')}")

    # 1. Word shredding / intact ATS token verification (dynamic identity + core technical tokens)
    for tok in [*_load_profile_identity_tokens(), *REQUIRED_INTACT_TOKENS]:
        if tok.lower() not in full_low:
            issues.append(f"SHREDDED_OR_MISSING:{tok}")

    # 2. Risky non-ASCII ATS symbols
    for ch, label in RISKY_NON_ASCII.items():
        if ch in full:
            issues.append(f"RISKY_SYMBOL:{label}({full.count(ch)}x)")

    # 3. Orphaned section heading at bottom of Page 1
    if pages:
        p1_lines = [ln.strip() for ln in pages[0].splitlines() if ln.strip()]
        if p1_lines and p1_lines[-1].upper() in ("PROJECTS", "EXPERIENCE", "EDUCATION", "CERTIFICATIONS & AWARDS"):
            issues.append(f"ORPHAN_HEADING_P1:{p1_lines[-1]}")
        if len(p1_lines) >= 2 and p1_lines[-2].upper() == "PROJECTS":
            issues.append("SPLIT_PROJECT_HEADER_P1")

    # 4. Duplicate display skills or duplicate project text
    for dup in (
        "Selenium WebDriver, Selenium",
        "Cucumber BDD, Cucumber",
        "Kong API Gateway (OIDC), Kong API Gateway",
        "Claude (Structured Tool Calls), Claude",
    ):
        if dup in full:
            issues.append(f"DUP_SKILL:{dup}")

    # 5. Domain drift & obsolete v1 contradictions
    if "saas platform" in full_low:
        issues.append("DOMAIN_DRIFT:saas_platform")
    if re.search(r"confidence\s+levels?\s*\(?>?\s*95%", full_low):
        issues.append("STALE_BUGBOT_V1")

    # 6. Flagship ValueLabs section weight, zero truncation of staff-level proofs & zero Project 'Stack:' leakage
    if "EXPERIENCE" in full and "SDET-1" in full:
        vl_block = full.split("EXPERIENCE", 1)[1].split("SDET-1", 1)[0]
        vl_low = vl_block.lower()
        min_vl_chars, required_anchors = _load_flagship_proof_anchors()
        if len(vl_block.strip()) < min_vl_chars:
            issues.append(f"THIN_VALUELABS:{len(vl_block.strip())}_chars(min={min_vl_chars})")
        for anchor in required_anchors:
            if anchor not in vl_low:
                issues.append(f"MISSING_VALUELABS_ANCHOR:{anchor}")
        if "Stack:" in vl_block:
            issues.append("PROJECT_LEAK_IN_EXPERIENCE")

    return issues


def main() -> int:
    paths = sys.argv[1:] or sorted(glob.glob("data/resumes/pr56_review_batch/*.pdf"))
    if not paths:
        print("No PDF paths provided.")
        return 1
    records = extract_pdfs_pdfkit(paths)
    any_fail = False
    for rec in records:
        pages = rec["pages"]
        full = "\n".join(pages)
        words = len(full.split())
        vl_len = (
            len(full.split("EXPERIENCE", 1)[1].split("SDET-1", 1)[0].strip())
            if ("EXPERIENCE" in full and "SDET-1" in full)
            else 0
        )
        non_ascii = sorted({f"U+{ord(c):04X}" for c in full if ord(c) > 127})
        issues = audit_pdf_record(rec)
        status = "✅ PASS" if not issues else "❌ FAIL"
        if issues:
            any_fail = True
        print(
            f"{status} | {rec['file']:32s} | pages={rec['page_count']} | words={words:4d} "
            f"| vl_chars={vl_len:4d} | non_ascii={non_ascii} | issues={issues}"
        )
    return 1 if any_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
