import json
import os
import sys

# Add project root to python path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.pdf_engine.generator import (
    PDFGenerator,
    dedupe_display_skills,
    format_bullet_html,
    is_duplicate_project_highlights,
    sanitize_ats_text,
)
from src.resume_store.models import ResumeProfile


def test_pdf_generation():
    # Load test data
    json_path = os.path.join(os.path.dirname(__file__), "..", "data", "resume_profile.json")
    print(f"Loading data from {json_path}...")

    with open(json_path, "r") as f:
        data = json.load(f)

    # Parse via Pydantic
    profile = ResumeProfile(**data)

    # Generate PDF
    output_pdf = os.path.join(os.path.dirname(__file__), "resume_test_output.pdf")
    generator = PDFGenerator()

    print("Generating PDF...")
    generator.generate_pdf(profile, output_pdf)

    if os.path.exists(output_pdf):
        size = os.path.getsize(output_pdf)
        print("✅ PDF generated successfully!")
        print(f"   Path: {output_pdf}")
        print(f"   Size: {size / 1024:.2f} KB")
    else:
        print("❌ PDF generation failed, file not found.")
        sys.exit(1)

    # Validate section sequence in rendered HTML
    rendered_html = generator.template.render(profile=profile)
    idx_sum = rendered_html.find("Professional Summary")
    idx_skills = rendered_html.find("Core Technical Skills")
    idx_exp = rendered_html.find("Experience")
    idx_proj = rendered_html.find("Projects")
    idx_awards = rendered_html.find("Certifications & Awards")
    idx_edu = rendered_html.find("Education")

    assert idx_sum != -1, "Professional Summary section not found"
    assert idx_skills != -1, "Core Technical Skills section not found"
    assert idx_exp != -1, "Experience section not found"
    assert idx_proj != -1, "Projects section not found"
    assert idx_awards != -1, "Certifications & Awards section not found"
    assert idx_edu != -1, "Education section not found"

    assert idx_sum < idx_skills < idx_exp < idx_proj < idx_awards < idx_edu, (
        f"Incorrect section order! Expected Summary -> Skills -> Experience -> Projects -> Awards -> Education, "
        f"got indices: sum={idx_sum}, skills={idx_skills}, exp={idx_exp}, proj={idx_proj}, awards={idx_awards}, edu={idx_edu}"
    )
    print("✅ Verified senior SDET section sequence:")
    print(
        "   1. Professional Summary -> 2. Core Technical Skills -> 3. Experience -> 4. Projects -> 5. Certifications & Awards -> 6. Education (bottom)"
    )

    # Verify ATS fixes in CSS & HTML template (no variable Google Fonts, no justify, no orphan headings)
    with open(generator.css_path, "r", encoding="utf-8") as css_f:
        css_text = css_f.read()
    assert "font-variant-ligatures: none" in css_text, "CSS must disable font ligatures for ATS parsing"
    assert "fonts.googleapis.com" not in css_text, (
        "Variable Google Fonts (@import) shred Chromium PDF glyph runs for ATS parsers!"
    )
    assert "text-align: justify" not in css_text, "text-align: justify causes word-splitting in ATS PDF extraction!"
    assert "break-after: avoid" in css_text and "break-inside: avoid" in css_text, (
        "CSS must prevent orphaned section/project headings across page breaks!"
    )
    assert sanitize_ats_text("6× speedup — Jun 2023 – Present") == "6x speedup - Jun 2023 - Present"
    assert "<strong>Mosaic:</strong>" in str(format_bullet_html("Mosaic: Built 1,500+ tests"))
    for bad_glyph in ("\u00d7", "\u2013", "\u2014"):
        assert bad_glyph not in rendered_html, f"Risky non-ASCII ATS glyph {bad_glyph!r} found in rendered HTML!"
    for social in profile.personal_details.profiles:
        stripped_url = (
            str(social.url)
            .replace("https://www.", "")
            .replace("http://www.", "")
            .replace("https://", "")
            .replace("http://", "")
            .rstrip("/")
        )
        assert stripped_url in rendered_html, f"Expected visible URL '{stripped_url}' in rendered HTML"

    # Verify display skill deduplication & zero duplicated project descriptions
    deduped = dedupe_display_skills(
        [
            "Selenium WebDriver",
            "Selenium",
            "Cucumber BDD",
            "Cucumber",
            "BDD",
            "Kong API Gateway (OIDC)",
            "Kong API Gateway",
            "Claude (Structured Tool Calls)",
            "Claude",
            "SQL",
            "PostgreSQL",
            "Git",
            "GitHub Actions",
        ]
    )
    assert deduped == [
        "Selenium WebDriver",
        "Cucumber BDD",
        "Kong API Gateway (OIDC)",
        "Claude (Structured Tool Calls)",
        "SQL",
        "PostgreSQL",
        "Git",
        "GitHub Actions",
    ], f"Unexpected deduped skills: {deduped}"
    assert "Selenium WebDriver, Selenium" not in rendered_html, "Duplicated Selenium alias rendered in PDF HTML!"
    assert "Claude (Structured Tool Calls), Claude" not in rendered_html, (
        "Duplicated Claude alias rendered in PDF HTML!"
    )
    assert is_duplicate_project_highlights("Built X. Stack: Python.", ["Built X.", "Stack: Python."]) is True
    assert is_duplicate_project_highlights("Summary of X.", ["Distinct metric bullet 1"]) is False
    for proj in profile.projects:
        clean_desc = sanitize_ats_text(proj.description)
        if clean_desc:
            assert rendered_html.count(clean_desc) == 1, (
                f"Project description duplicated in rendered HTML ({rendered_html.count(clean_desc)}x): {clean_desc[:60]!r}"
            )

    # Also verify CI synthetic mock fixture + explicit sentence-split project highlights suppression
    from verify.synthetic_mock_fixtures import get_mock_resume_profile

    ci_mock_raw = get_mock_resume_profile()
    ci_mock_copy = json.loads(json.dumps(ci_mock_raw))
    ci_mock_copy["projects"][0]["description"] = "Decoupled Python triage service. Stack: Python, Docker."
    ci_mock_copy["projects"][0]["highlights"] = ["Decoupled Python triage service.", "Stack: Python, Docker."]
    ci_mock_profile = ResumeProfile(**ci_mock_copy)
    ci_mock_html = generator.template.render(profile=ci_mock_profile)
    assert ci_mock_html.count("Decoupled Python triage service.") == 1, (
        "Sentence-split duplicate highlights were rendered twice on CI mock profile!"
    )
    # Render unmodified CI mock profile too so CI-only regressions are always caught locally
    ci_orig_profile = ResumeProfile(**ci_mock_raw)
    ci_orig_html = generator.template.render(profile=ci_orig_profile)
    for proj in ci_orig_profile.projects:
        clean_desc = sanitize_ats_text(proj.description)
        if clean_desc:
            assert ci_orig_html.count(clean_desc) == 1, (
                f"CI mock project description duplicated ({ci_orig_html.count(clean_desc)}x): {clean_desc[:60]!r}"
            )

    print(
        "✅ Verified ATS anti-ligature CSS, deduplicated display skills, zero duplicated projects (local + CI mock), and visible URLs."
    )


if __name__ == "__main__":
    test_pdf_generation()
