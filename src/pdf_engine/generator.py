from __future__ import annotations

import asyncio
import os
import re

from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup, escape
from playwright.async_api import async_playwright

from src.resume_store.models import ResumeProfile

# Bare short-form tokens appended by master_sync for exact-match lookups; hide when a richer
# display form in the same category already covers them (never hides unrelated tokens like SQL/Git).
_DISPLAY_SHORT_FORM_ALIASES = frozenset({"selenium", "cucumber", "bdd", "copilot"})

_ATS_CHAR_REPLACEMENTS = str.maketrans(
    {
        "\u00d7": "x",  # multiplication sign -> ASCII x (prevents legacy ATS metric loss)
        "\u2013": "-",  # en-dash -> ASCII hyphen (prevents tenure date parser failures)
        "\u2014": "-",  # em-dash -> ASCII hyphen
        "\u2018": "'",  # smart single quote -> ASCII
        "\u2019": "'",
        "\u201c": '"',  # smart double quote -> ASCII
        "\u201d": '"',
        "\u00a0": " ",  # non-breaking space -> normal space
        "\u00ad": "",  # soft hyphen -> strip
        "\u2022": "-",  # bullet glyph in text -> ASCII hyphen
    }
)


def sanitize_ats_text(text: str | None) -> str:
    """Normalizes risky non-ASCII punctuation into crisp, ATS-universal ASCII."""
    if not text:
        return ""
    cleaned = str(text).translate(_ATS_CHAR_REPLACEMENTS)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip()


def format_bullet_html(text: str | None) -> Markup:
    """Sanitizes a bullet and safely bolds a concise topic lead-in ('Topic: rest') for fast human skimming."""
    cleaned = sanitize_ats_text(text)
    m = re.match(r"^([A-Za-z0-9 &()+./-]{3,56}:)\s+(.+)$", cleaned)
    if m:
        lead, rest = m.group(1), m.group(2)
        return Markup(f"<strong>{escape(lead)}</strong> {escape(rest)}")
    return Markup(escape(cleaned))


def dedupe_display_skills(skills_list: list[str]) -> list[str]:
    """Deduplicates expanded alias tokens for clean human-facing PDF display without mutating stored data."""
    if not skills_list:
        return []
    cleaned = [sanitize_ats_text(s) for s in skills_list if sanitize_ats_text(s)]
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
        self.env = Environment(loader=FileSystemLoader(self.templates_dir), autoescape=True)
        self.env.filters["ats_clean"] = sanitize_ats_text
        self.env.filters["format_bullet"] = format_bullet_html
        self.env.filters["dedupe_display_skills"] = dedupe_display_skills
        self.env.globals["is_duplicate_project_highlights"] = is_duplicate_project_highlights
        self.template = self.env.get_template("resume.html.j2")
        self.css_path = os.path.join(self.templates_dir, "style.css")

    async def generate_pdf_async(self, profile: ResumeProfile, output_path: str):
        """Generates an ATS-safe PDF asynchronously using Playwright Chromium."""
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
                margin={"top": "11mm", "right": "14mm", "bottom": "11mm", "left": "14mm"},
                print_background=True,
            )

            await browser.close()

        return output_path

    def generate_pdf(self, profile: ResumeProfile, output_path: str):
        """Synchronous wrapper for PDF generation."""
        return asyncio.run(self.generate_pdf_async(profile, output_path))
