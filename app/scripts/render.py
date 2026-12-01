"""Render resume + cover letter to .docx and .md from master_resume.yaml + LLM selection."""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt

from money import format_pay


def _letter_paragraphs(body: str) -> list[str]:
    """Split on blank lines so soft-wrapped model lines stay one paragraph."""
    return [re.sub(r"\s+", " ", p).strip()
            for p in re.split(r"\n\s*\n", (body or "").strip()) if p.strip()]


def _doc() -> Document:
    d = Document()
    for s in d.sections:
        s.top_margin = s.bottom_margin = Inches(0.6)
        s.left_margin = s.right_margin = Inches(0.7)
    st = d.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(10.5)
    st.paragraph_format.space_after = Pt(2)
    return d


def _heading(d: Document, text: str):
    p = d.add_paragraph()
    p.paragraph_format.space_before, p.paragraph_format.space_after = Pt(8), Pt(2)
    r = p.add_run(text.upper())
    r.bold, r.font.size = True, Pt(11.5)


def _contact_header(d: Document, c: dict, headline: str | None = None):
    p = d.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(c["name"])
    r.bold, r.font.size = True, Pt(16)
    if headline:
        d.add_paragraph(headline).alignment = WD_ALIGN_PARAGRAPH.CENTER
    line = " | ".join([c["location"], c["phone"], c["email"], *c.get("links", [])])
    d.add_paragraph(line).alignment = WD_ALIGN_PARAGRAPH.CENTER


def _grouped_skills(resume: dict, ordered: list[str]) -> list[tuple[str, list[str]]]:
    """Keep the LLM's priority order, grouped under the master resume's group names."""
    group_of = {n: g["group"] for g in resume["skills"] for n in g["names"]}
    groups: dict[str, list[str]] = {}
    for s in ordered:
        groups.setdefault(group_of[s], []).append(s)
    return list(groups.items())


def render_resume(resume: dict, sel: dict, out_dir: Path) -> None:
    roles = {r["role_id"]: r for r in resume["experience"]}
    bullets = {b["id"]: b["text"] for r in resume["experience"] for b in r["bullets"]}
    projects = {p["project_id"]: p for p in resume.get("projects", [])}
    c = resume["contact"]
    md = [f"# {c['name']}", c.get("headline", ""),
          " | ".join([c["location"], c["phone"], c["email"], *c.get("links", [])]), ""]

    d = _doc()
    _contact_header(d, c, c.get("headline"))

    _heading(d, "Professional Summary")
    d.add_paragraph(sel["summary"])
    md += ["## Professional Summary", sel["summary"], ""]

    _heading(d, "Professional Experience")
    md.append("## Professional Experience")
    for exp in sel["experience"]:
        r = roles[exp["role_id"]]
        p = d.add_paragraph()
        p.paragraph_format.space_before = Pt(4)
        p.add_run(r["title"]).bold = True
        p.add_run(f" | {r['company']} | {r['location']} | {r['start']} – {r['end']}")
        md.append(f"**{r['title']}** | {r['company']} | {r['location']} | {r['start']} – {r['end']}")
        for bid in exp["bullet_ids"]:
            d.add_paragraph(bullets[bid], style="List Bullet")
            md.append(f"- {bullets[bid]}")
        md.append("")

    _heading(d, "Technical Skills")
    md.append("## Technical Skills")
    for group, names in _grouped_skills(resume, sel["skills_order"]):
        p = d.add_paragraph(style="List Bullet")
        p.add_run(f"{group}: ").bold = True
        p.add_run(", ".join(names))
        md.append(f"- **{group}:** {', '.join(names)}")
    md.append("")

    _heading(d, "Education")
    md.append("## Education")
    for e in resume["education"]:
        p = d.add_paragraph()
        p.add_run(e["degree"]).bold = True
        tail = f" | {e['school']} | {e['year']}" + (f" | GPA: {e['gpa']}" if e.get("gpa") else "")
        p.add_run(tail)
        md.append(f"**{e['degree']}**{tail}")
    for label, key in (("Relevant Coursework", "coursework"), ("Activities", "activities")):
        if resume.get(key):
            p = d.add_paragraph()
            p.add_run(f"{label}: ").bold = True
            p.add_run(resume[key])
            md.append(f"{label}: {resume[key]}")
    md.append("")

    if resume.get("certifications"):
        _heading(d, "Certifications")
        md.append("## Certifications")
        for cert in resume["certifications"]:
            d.add_paragraph(cert, style="List Bullet")
            md.append(f"- {cert}")
        md.append("")

    if sel.get("projects"):
        _heading(d, "Selected Technical Projects")
        md.append("## Selected Technical Projects")
        for pid in sel["projects"]:
            pr = projects[pid]
            p = d.add_paragraph()
            p.add_run(pr["name"]).bold = True
            p.add_run(f" | {pr['stack']}")
            md.append(f"**{pr['name']}** | {pr['stack']}")
            for b in pr["bullets"]:
                d.add_paragraph(b, style="List Bullet")
                md.append(f"- {b}")
        md.append("")

    d.save(out_dir / "resume.docx")
    (out_dir / "resume.md").write_text("\n".join(md))


def render_cover_letter(resume: dict, job: dict, body: str, out_dir: Path) -> None:
    c = resume["contact"]
    today = date.today().strftime("%B %-d, %Y")
    paras = _letter_paragraphs(body)

    d = _doc()
    st = d.styles["Normal"]
    st.font.size = Pt(11)
    st.paragraph_format.space_after = Pt(8)
    _contact_header(d, c)
    d.add_paragraph(today)
    d.add_paragraph(f"Re: {job['title']} — {job['company']}")
    d.add_paragraph("Dear Hiring Manager,")
    for para in paras:
        d.add_paragraph(para)
    d.add_paragraph("Thank you for your consideration.")
    d.add_paragraph(f"Sincerely,\n{c['name']}")
    d.save(out_dir / "cover_letter.docx")

    # Plain text (no # markdown). The private board shows this inside <pre>, so headings
    # would otherwise look like code comments.
    md_parts = [
        c["name"],
        f"{c['email']} | {c['phone']}",
        "",
        today,
        "",
        f"Re: {job['title']} — {job['company']}",
        "",
        "Dear Hiring Manager,",
        "",
    ]
    for para in paras:
        md_parts += [para, ""]
    md_parts += ["Thank you for your consideration.", "", "Sincerely,", c["name"]]
    (out_dir / "cover_letter.md").write_text("\n".join(md_parts))


def render_job_md(job: dict, out_dir: Path) -> None:
    lines = [f"# {job['title']} — {job['company']}", "",
             f"- **Posting:** {job['url']}",
             f"- **Company:** {job['company']}",
             f"- **Title:** {job['title']}",
             f"- **Location:** {job['location']}",
             f"- **Source:** {job['source']}",
             f"- **First seen:** {job['first_seen']}"]
    if job.get("salary_min") or job.get("salary_max"):
        pay = format_pay(job.get("salary_min"), job.get("salary_max"), job.get("salary_currency"))
        lines.append(f"- **Salary (parsed):** {pay}")
    lines += ["", "## Job description", "", job["jd_text"] or "(no description available)"]
    (out_dir / "job.md").write_text("\n".join(lines))
