from __future__ import annotations

import asyncio
import os
import re

from jinja2 import Environment, FileSystemLoader
from playwright.async_api import async_playwright

from src.resume_store.models import ResumeProfile

# Bare short-form tokens appended by master_sync for exact-match lookups; hide when a richer
# display form in the same category already covers them (never hides unrelated tokens like SQL/Git).
_DISPLAY_SHORT_FORM_ALIASES = frozenset({"selenium", "cucumber", "bdd", "copilot"})


def dedupe_display_skills(skills_list: list[str]) -> list[str]:
    """Deduplicates expanded alias tokens for clean human-facing PDF display without mutating stored data."""
    if not skills_list:
        return []
    cleaned = [str(s).strip() for s in skills_list if str(s).strip()]
    paren_bases: set[str] = set()
    multi_word_lower: list[str] = []
    for item in cleaned:
        base = re.sub(r"\s*\(.*?\)", "", item).strip()
        if base and base.lower() != item.lower():
            paren_bases.add(base.lower())
        if " " in base:
            multi_word_lower.append(base.lower())

    out: list[str] = []
    seen_lower: set[str] = set()
    for item in cleaned:
        low = item.lower()
        if low in seen_lower:
            continue
        if low in paren_bases:
            continue
        if low in _DISPLAY_SHORT_FORM_ALIASES and any(
            re.search(rf"\b{re.escape(low)}\b", mw) for mw in multi_word_lower
        ):
            continue
        seen_lower.add(low)
        out.append(item)
    return out


def is_duplicate_project_highlights(description: str | None, highlights: list[str] | None) -> bool:
    """Returns True when project highlights are merely a sentence-split copy of description."""
    if not description or not highlights:
        return False
    norm_desc = re.sub(r"[^a-z0-9]+", "", description.lower())
    norm_hl = re.sub(r"[^a-z0-9]+", "", "".join(highlights).lower())
    if not norm_desc or not norm_hl:
        return False
    return norm_hl == norm_desc or norm_hl in norm_desc or norm_desc in norm_hl


class PDFGenerator:
    def __init__(self):
        self.base_dir = os.path.dirname(os.path.abspath(__file__))
        self.templates_dir = os.path.join(self.base_dir, "templates")
        self.env = Environment(loader=FileSystemLoader(self.templates_dir))
        self.env.filters["dedupe_display_skills"] = dedupe_display_skills
        self.env.globals["is_duplicate_project_highlights"] = is_duplicate_project_highlights
        self.template = self.env.get_template("resume.html.j2")
        self.css_path = os.path.join(self.templates_dir, "style.css")

    async def generate_pdf_async(self, profile: ResumeProfile, output_path: str):
        """Generates a PDF asynchronously using Playwright."""
        # 1. Render HTML with Jinja2
        rendered_html = self.template.render(profile=profile)

        # Read CSS content to inject it directly
        with open(self.css_path, "r") as f:
            css_content = f.read()

        # Inject CSS into HTML
        html_with_styles = rendered_html.replace(
            '<link rel="stylesheet" href="style.css">', f"<style>\n{css_content}\n</style>"
        )

        # 2. Use Playwright to render the HTML string to PDF
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()

            # Load the raw HTML
            await page.set_content(html_with_styles, wait_until="load")

            # Print to PDF
            await page.pdf(
                path=output_path,
                format="A4",
                margin={"top": "12mm", "right": "15mm", "bottom": "12mm", "left": "15mm"},
                print_background=True,
            )

            await browser.close()

        return output_path

    def generate_pdf(self, profile: ResumeProfile, output_path: str):
        """Synchronous wrapper for PDF generation."""
        return asyncio.run(self.generate_pdf_async(profile, output_path))
