"""Create templates, fill them and convert them to PDF.

Résumé text always comes word for word from the profile. Only the order of
skills and projects changes between jobs.
"""

import copy
import re
import subprocess
import tempfile
from pathlib import Path

import pymupdf
from docx import Document
from docx.enum.text import WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt
from docx.text.paragraph import Paragraph

from app.services.profile import Fact, Profile
from app.settings import DATA_DIR

TEMPLATES = DATA_DIR / "resumes"
RESUME_TEMPLATE = TEMPLATES / "resume_template.docx"
LETTER_TEMPLATE = TEMPLATES / "cover_letter_template.docx"
SOFFICE = "/Applications/LibreOffice.app/Contents/MacOS/soffice"
MARKER = re.compile(r"\{\{\s*\w+\s*\}\}")


# Templates -----------------------------------------------------------------


def _new_document(margin: float, size: float) -> Document:
    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.left_margin = section.right_margin = Inches(margin)
    section.top_margin = section.bottom_margin = Inches(margin)
    style = document.styles["Normal"]
    style.font.name, style.font.size = "Times New Roman", Pt(size)
    style.paragraph_format.space_before = style.paragraph_format.space_after = Pt(0)
    return document


def _heading(document, text: str) -> None:
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_before, paragraph.paragraph_format.space_after = Pt(6), Pt(2)
    paragraph.paragraph_format.keep_with_next = True
    run = paragraph.add_run(text)
    run.bold, run.font.size = True, Pt(12)
    border = OxmlElement("w:pBdr")
    line = OxmlElement("w:bottom")
    for key, value in {"val": "single", "sz": "8", "space": "1", "color": "1F3864"}.items():
        line.set(qn(f"w:{key}"), value)
    border.append(line)
    paragraph._p.get_or_add_pPr().append(border)


def _entry(document, title: str, dates: str) -> None:
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_before = Pt(3)
    paragraph.paragraph_format.tab_stops.add_tab_stop(Inches(7.3), WD_TAB_ALIGNMENT.RIGHT)
    paragraph.add_run(f"{title}\t{dates}").bold = True


def _contact(profile: Profile) -> str:
    links = [re.sub(r"^https?://(www\.)?", "", link).rstrip("/") for link in profile.links]
    return " • ".join(p for p in [profile.location, profile.phone, profile.email, *links] if p)


def make_resume_template(profile: Profile, path: Path = RESUME_TEMPLATE) -> None:
    document = _new_document(0.6, 9)
    section = document.sections[0]
    section.top_margin = section.bottom_margin = Inches(0.5)
    name = document.add_paragraph().add_run(profile.name or "")
    name.bold, name.font.size = True, Pt(20)
    document.add_paragraph(_contact(profile))
    facts = profile.facts

    _heading(document, "EDUCATION")
    for degree in (f for f in facts if f.kind == "education"):
        _entry(document, degree.title, degree.dates)
        document.add_paragraph().add_run(degree.text).italic = True
        for course in facts:
            if course.kind == "coursework" and course.dates == degree.dates:
                document.add_paragraph(course.text)

    _heading(document, "SKILLS")
    document.add_paragraph("{{SKILLS}}")

    _heading(document, "EXPERIENCE")
    for job in (f for f in facts if f.kind == "employment"):
        _entry(document, job.title, job.dates)
        for line in job.text.splitlines():
            bullet = document.add_paragraph(line, style="List Bullet")
            bullet.paragraph_format.space_after = Pt(0)

    _heading(document, "PROJECTS")
    document.add_paragraph("{{PROJECTS}}")
    _heading(document, "CERTIFICATIONS")
    for cert in (f for f in facts if f.kind == "certification"):
        _entry(document, cert.title, cert.dates)
        if cert.text:
            document.add_paragraph(cert.text)
    document.save(path)


def make_letter_template(profile: Profile, path: Path = LETTER_TEMPLATE) -> None:
    document = _new_document(1.0, 11)
    name = document.add_paragraph().add_run(profile.name or "")
    name.bold, name.font.size = True, Pt(16)
    document.add_paragraph(_contact(profile))
    for text in ("{{DATE}}", "{{EMPLOYER}}\n{{TITLE}}", "Dear Hiring Team,", "{{BODY}}"):
        document.add_paragraph(text).paragraph_format.space_before = Pt(12)
    document.add_paragraph("Sincerely,").paragraph_format.space_before = Pt(12)
    document.add_paragraph(profile.name or "")
    document.save(path)


# Filling -------------------------------------------------------------------


def _find(document, marker: str) -> Paragraph:
    for paragraph in document.paragraphs:
        if marker in paragraph.text:
            return paragraph
    raise ValueError(f"the template has no {marker} marker")


def _insert_after(paragraph: Paragraph) -> Paragraph:
    """Add a paragraph that copies the formatting of the one before it."""
    element = copy.deepcopy(paragraph._p)
    paragraph._p.addnext(element)
    added = Paragraph(element, paragraph._parent)
    for run in added.runs:
        run._r.getparent().remove(run._r)
    return added


def _fill_block(document, marker: str, rows: list[list[tuple[str, bool]]]) -> None:
    """Replace a marker with paragraphs made of (text, bold) runs."""
    first = _find(document, marker)
    last = first
    for row in rows:
        last = _insert_after(last)
        for text, bold in row:
            last.add_run(text).bold = bold
    first._p.getparent().remove(first._p)


def _replace(document, values: dict[str, str]) -> None:
    for paragraph in document.paragraphs:
        for marker, value in values.items():
            if marker in paragraph.text:
                text = paragraph.text.replace(marker, value)
                for run in paragraph.runs[1:]:
                    run._r.getparent().remove(run._r)
                paragraph.runs[0].text = text


def ordered(facts: list[Fact], evidence: list[str]) -> list[Fact]:
    """Put the most relevant first. The profile's order breaks ties."""
    counts = {f.id: evidence.count(f.id) for f in facts}
    return sorted(facts, key=lambda f: -counts[f.id])


def fill_resume(profile: Profile, evidence: list[str], target: Path) -> None:
    document = Document(RESUME_TEMPLATE)
    skills = ordered([f for f in profile.facts if f.kind == "skill"], evidence)
    projects = ordered([f for f in profile.facts if f.kind == "project"], evidence)
    _fill_block(document, "{{SKILLS}}", [[(f"{f.title}: ", True), (f.text, False)] for f in skills])
    rows = []
    for project in projects:
        rows.append([(project.title, True), (f"  ({project.dates})", True)])
        rows.append([(project.text, False)])
    _fill_block(document, "{{PROJECTS}}", rows)
    document.save(target)


def fill_letter(values: dict[str, str], paragraphs: list[str], target: Path) -> None:
    document = Document(LETTER_TEMPLATE)
    _fill_block(document, "{{BODY}}", [[(p, False)] for p in paragraphs])
    _replace(document, {f"{{{{{k}}}}}": v for k, v in values.items()})
    document.save(target)


# Conversion and checks -----------------------------------------------------


def to_pdf(files: list[Path]) -> list[Path]:
    folder = files[0].parent
    targets = [f.with_suffix(".pdf") for f in files]
    for target in targets:
        target.unlink(missing_ok=True)
    # A separate profile lets this run while LibreOffice is open.
    with tempfile.TemporaryDirectory() as home:
        subprocess.run(
            [SOFFICE, f"-env:UserInstallation=file://{home}", "--headless",
             "--convert-to", "pdf", "--outdir", str(folder), *map(str, files)],
            check=True, capture_output=True, timeout=120,
        )
    missing = [t.name for t in targets if not t.exists()]
    if missing:
        raise RuntimeError(f"LibreOffice did not create {', '.join(missing)}")
    return targets


def squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def check_pdf(path: Path, must_contain: list[str]) -> list[str]:
    with pymupdf.open(path) as pdf:
        text = "".join(page.get_text() for page in pdf)
        problems = [] if len(pdf) == 1 else [f"{path.name} has {len(pdf)} pages instead of 1"]
    if "{{" in text or "}}" in text:
        problems.append(f"{path.name} still has a placeholder")
    for value in must_contain:
        if squash(value) not in squash(text):
            problems.append(f"{path.name} is missing: {value[:60]}")
    return problems
