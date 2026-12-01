"""LLM tailoring: prompts, JSON contract, validation, and fact checking.

Prompt layout is deliberate: the system message (rules + candidate data + style guide) is identical
for every call, so the model server's prefix cache can skip re-reading it. Only the job + task part varies.
On this GPU, prompt reading dominates runtime, so this roughly halves per-call latency.
"""
from __future__ import annotations

import logging
import re

import yaml

from llm import LLM, parse_json

log = logging.getLogger("jobhunt.tailor")

MAX_RETRIES = 2            # per call, on top of the first try
JD_MAX_CHARS = 12000       # ~3k tokens; keeps total prompt well under num_ctx
SUMMARY_MAX_WORDS = 80
LETTER_WORDS = (250, 450)  # matches live cover_letter_style.md (~¾ page)
MAX_TOTAL_BULLETS = 20     # ~2 pages with education, skills, projects

# Always banned — style guide Avoid list is additive. These are the classic AI / template tells.
DEFAULT_AVOID = [
    "i am writing to express my interest",
    "i am writing to express my strong interest",
    "i am excited to contribute",
    "aligns perfectly",
    "perfect alignment",
    "strong foundation in",
    "make me a strong candidate",
    "equipped me with",
    "eager to contribute to your",
    "throughout my academic career",
    "i am confident that my skills",
    "leverage my skills",
    "hit the ground running",
    "passionate about this opportunity",
]

# Leftover prompt tokens the model sometimes pastes (<INSERT …>, [PLACEHOLDER], etc.).
PLACEHOLDER_RE = re.compile(
    r"(?i)[<\[]\s*(?:insert|placeholder|todo|replace|job\s*description)[^>\]]*[>\]]"
)

# Capitalized words the fact checker never questions.
ALLOWED_CAPS = {
    "i", "dear", "hiring", "manager", "team", "sincerely", "thank", "thanks", "regards", "best",
    "january", "february", "march", "april", "may", "june", "july", "august", "september",
    "october", "november", "december", "monday", "tuesday", "wednesday", "thursday", "friday",
    "associate", "bachelor", "degree", "science", "cybersecurity", "security", "engineer",
    "engineering", "product", "platform", "customer", "success", "analyst", "intern",
    "america", "american", "united", "states", "us", "usa", "u.s",
}


class ValidationError(Exception):
    pass


# ---------------------------------------------------------------- prompt construction
class Tailor:
    def __init__(self, llm: LLM, resume: dict, style_md: str, goals: str):
        self.llm = llm
        self.resume = resume
        self.roles = {r["role_id"]: r for r in resume["experience"]}
        self.bullet_role = {b["id"]: r["role_id"] for r in resume["experience"] for b in r["bullets"]}
        self.skills = [n for g in resume["skills"] for n in g["names"]]
        self.projects = {p["project_id"]: p for p in resume.get("projects", [])}
        self.avoid = _avoid_phrases(style_md)
        self.resume_corpus = yaml.safe_dump(resume, allow_unicode=True, sort_keys=False)
        self.system = self._system_prompt(style_md, goals)

    def _system_prompt(self, style_md: str, goals: str) -> str:
        data = {k: v for k, v in self.resume.items() if k != "contact"}
        return (
            "You are a careful career-document assistant for one candidate.\n"
            "HARD RULES:\n"
            "- Use only facts in CANDIDATE DATA and the job description. Never invent employers, titles, "
            "dates, numbers, metrics, tools, credentials, or achievements.\n"
            "- If the job needs something the candidate lacks, say so in keywords_missing; never imply it.\n"
            "- Follow the TASK at the end of the user message exactly.\n\n"
            f"=== CANDIDATE GOALS ===\n{goals.strip()}\n\n"
            f"=== CANDIDATE DATA (YAML) ===\n{yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=200)}\n"
            f"=== COVER LETTER STYLE GUIDE ===\n{style_md.strip()}\n"
        )

    def _jd_budget_chars(self) -> int:
        """Shrink the JD when on a small-context fallback so system+user fit num_ctx."""
        ctx = self.llm.options.get("num_ctx", 32768)
        # Rough chars→tokens (~4 chars/tok); reserve system, task, and output headroom.
        sys_tok = max(1, len(self.system) // 4)
        reserve = sys_tok + 500 + 1600
        avail_tok = max(400, ctx - reserve)
        return min(JD_MAX_CHARS, avail_tok * 4)

    def _job_block(self, job: dict) -> str:
        budget = self._jd_budget_chars()
        jd = (job["jd_text"] or "")[:budget]
        if len(job.get("jd_text") or "") > budget:
            log.info("truncated JD to %d chars for num_ctx=%s", budget, self.llm.options.get("num_ctx"))
        return (f"=== JOB ===\nCompany: {job['company']}\nTitle: {job['title']}\n"
                f"Location: {job['location']}\n\n{jd}\n\n")

    def _resume_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                # Caps keep output short: uncapped keyword lists nearly hit max_tokens (857/900 observed).
                "keywords_matched": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
                "keywords_missing": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
                "experience": {"type": "array", "items": {
                    "type": "object",
                    "properties": {
                        "role_id": {"type": "string", "enum": list(self.roles)},
                        "bullet_ids": {"type": "array", "items": {"type": "string", "enum": list(self.bullet_role)},
                                       "minItems": 1, "maxItems": 6},
                    },
                    "required": ["role_id", "bullet_ids"]}},
                "projects": {"type": "array", "items": {"type": "string", "enum": list(self.projects)}},
                "skills_order": {"type": "array", "items": {"type": "string", "enum": self.skills},
                                 "maxItems": 30},
                "summary": {"type": "string"},
                "fit_score": {"type": "integer"},
                "fit_rationale": {"type": "string"},
            },
            "required": ["keywords_matched", "keywords_missing", "experience", "projects",
                         "skills_order", "summary", "fit_score", "fit_rationale"],
        }

    def _resume_task(self) -> str:
        role_lines = "\n".join(f"  - {rid}: {r['title']} @ {r['company']} ({r['start']}-{r['end']})"
                               for rid, r in self.roles.items())
        return (
            "=== TASK: RESUME SELECTION ===\n"
            "Select and order pre-written resume content for this job. Output JSON only.\n"
            f"- experience: include EVERY role below, in this order:\n{role_lines}\n"
            "  For each role choose bullet_ids that belong to that role, most relevant first: "
            "3-6 for the first two roles, 2-3 for the helpdesk role.\n"
            "- projects: 0-2 project_ids worth showing for this job.\n"
            "- skills_order: 12-30 skill names from the skills list, most relevant to the job first.\n"
            "- summary: 2-3 sentences, at most 60 words, resume style (implied first person: start with a noun "
            "phrase or past-tense verb; never 'I', 'He', or 'Has'). Use only facts from summary_facts, "
            "approved_facts and bullets, keeping their wording close; do not upgrade claims (e.g. 'assignment' "
            "must not become 'provisioning'). Do not name the hiring company. Do not claim years of experience.\n"
            "- keywords_matched: up to 10 specific job requirements the candidate clearly has (skills/tools, "
            "not generic words). keywords_missing: up to 8 specific requirements the candidate lacks.\n"
            "- fit_score (0-100): combine (a) how well the candidate's real qualifications match and "
            "(b) how well the job matches CANDIDATE GOALS. Score low for pure software-development or pure "
            "SOC roles and roles needing far more experience; score higher for mission alignment and "
            "public service.\n"
            "- fit_rationale: 1-2 plain sentences explaining the score.\n"
        )

    def _letter_task(self, job: dict) -> str:
        return (
            "=== TASK: COVER LETTER ===\n"
            f"Write the body of a cover letter from the candidate for the {job['title']} role at "
            f"{job['company']}, following the COVER LETTER STYLE GUIDE.\n"
            "- ~320-400 words, 4 short paragraphs (blank line between each), first person, plain prose.\n"
            "- Follow the style guide's Lead / evidence / voice rules, but output ONLY the letter body.\n"
            "- Do NOT echo outline labels (Hook, Evidence 1, Evidence 2, Close), word counts, or Avoid lists.\n"
            "- Facts only from CANDIDATE DATA and the job text; never invent employers, products, or metrics.\n"
            "- No salutation, sign-off, subject, markdown headings/bullets, or placeholders "
            "([Company], <INSERT …>). Body paragraphs only.\n"
            "- Do not use any phrase from the style guide's Avoid list.\n"
        )

    # ---------------------------------------------------------------- calls
    def select_resume(self, job: dict) -> tuple[dict, list[str], list[dict]]:
        """Returns (selection, flags, call_stats)."""
        base_user = self._job_block(job) + self._resume_task()
        user, stats, last_err = base_user, [], None
        for attempt in range(MAX_RETRIES + 1):
            text, st = self.llm.chat(self.system, user, max_tokens=1400, schema=self._resume_schema())
            stats.append({"call": "resume", "try": attempt + 1, **st})
            try:
                sel = parse_json(text)
                flags = self.validate_selection(sel)
                bad = self.unsupported_terms(sel["summary"], job, sel.get("keywords_missing"))
                if not bad:
                    return sel, flags, stats
                last_err = f"unsupported terms in summary: {bad}"
                if attempt == MAX_RETRIES:
                    return sel, flags + [f"NEEDS_REVIEW: summary mentions {bad}"], stats
                user = base_user + (f"\nYour previous summary used terms not found in the candidate data or "
                                    f"job text: {', '.join(bad)}. Remove them.\n")
            except (ValueError, KeyError, TypeError, ValidationError) as e:
                last_err = f"{type(e).__name__}: {e}"
                user = base_user + f"\nYour previous answer was rejected: {last_err}. Fix it.\n"
            log.info("resume selection retry %d: %s", attempt + 1, last_err)
        raise ValidationError(f"resume selection failed after retries: {last_err}")

    def write_letter(self, job: dict, missing: list[str] | None = None) -> tuple[str, list[str], list[dict]]:
        # Tiny fallback (e.g. 1.7b) invents products; resume selection may still run on it.
        if getattr(self.llm, "using_fallback", False):
            return _deferred_letter()
        base_user = self._job_block(job) + self._letter_task(job)
        user, stats, last_err, body = base_user, [], None, ""
        for attempt in range(MAX_RETRIES + 1):
            if getattr(self.llm, "using_fallback", False):
                # Primary dropped mid-job; do not accept a fallback draft.
                return _deferred_letter(stats)
            text, st = self.llm.chat(self.system, user, max_tokens=750)
            stats.append({"call": "letter", "try": attempt + 1, **st})
            if getattr(self.llm, "using_fallback", False):
                return _deferred_letter(stats)
            body = clean_letter(text)
            problems = self.validate_letter(body)
            bad = self.unsupported_terms(body, job, missing)
            if not problems and not bad:
                return body, [], stats
            last_err = "; ".join(problems + ([f"unsupported terms: {bad}"] if bad else []))
            if attempt == MAX_RETRIES:
                if problems:  # structural failure, not just a fact-check doubt
                    raise ValidationError(f"cover letter failed after retries: {last_err}")
                return body, [f"NEEDS_REVIEW: cover letter mentions {bad}"], stats
            log.info("letter retry %d: %s", attempt + 1, last_err)
            user = base_user + f"\nYour previous letter was rejected: {last_err}. Rewrite it.\n"
        raise ValidationError(last_err or "unreachable")

    # ---------------------------------------------------------------- validation
    def validate_selection(self, sel: dict) -> list[str]:
        flags: list[str] = []
        seen_roles, total = set(), 0
        for exp in sel["experience"]:
            rid = exp["role_id"]
            if rid not in self.roles:
                raise ValidationError(f"unknown role_id {rid}")
            if rid in seen_roles:
                raise ValidationError(f"duplicate role_id {rid}")
            seen_roles.add(rid)
            ids = list(dict.fromkeys(exp["bullet_ids"]))  # dedupe, keep order
            for bid in ids:
                if self.bullet_role.get(bid) != rid:
                    raise ValidationError(f"bullet {bid} does not belong to role {rid}")
            if not 1 <= len(ids) <= 8:
                raise ValidationError(f"role {rid} has {len(ids)} bullets (need 1-8)")
            exp["bullet_ids"] = ids
            total += len(ids)
        # A resume must not hide a role (creates a timeline gap); fill with its first bullets.
        for rid, role in self.roles.items():
            if rid not in seen_roles:
                n = 2 if len(sel["experience"]) >= 2 else 3
                sel["experience"].append({"role_id": rid, "bullet_ids": [b["id"] for b in role["bullets"][:n]]})
                flags.append(f"autofilled role {rid}")
                total += n
        order = list(self.roles)
        sel["experience"].sort(key=lambda e: order.index(e["role_id"]))
        if total > MAX_TOTAL_BULLETS:
            raise ValidationError(f"{total} bullets total (max {MAX_TOTAL_BULLETS})")
        skills = list(dict.fromkeys(sel["skills_order"]))
        unknown = [s for s in skills if s not in self.skills]
        if unknown:
            raise ValidationError(f"unknown skills {unknown}")
        if len(skills) < 8:
            raise ValidationError(f"only {len(skills)} skills (need 12-30)")
        sel["skills_order"] = skills[:30]
        sel["projects"] = [p for p in dict.fromkeys(sel.get("projects", [])) if p in self.projects][:2]
        words = len(sel["summary"].split())
        if words > SUMMARY_MAX_WORDS:
            raise ValidationError(f"summary is {words} words (max {SUMMARY_MAX_WORDS})")
        sel["fit_score"] = max(0, min(100, int(sel["fit_score"])))
        return flags

    def validate_letter(self, body: str) -> list[str]:
        problems = []
        words = len(body.split())
        if not LETTER_WORDS[0] <= words <= LETTER_WORDS[1]:
            problems.append(f"letter is {words} words (need {LETTER_WORDS[0]}-{LETTER_WORDS[1]})")
        low = body.lower()
        used = [p for p in self.avoid if p in low]
        if used:
            problems.append(f"uses banned phrases {used}")
        if PLACEHOLDER_RE.search(body) or re.search(r"\[[^\]]{2,40}\]", body):
            problems.append("contains a leftover placeholder")
        if re.search(r"(?m)^\s{0,3}#{1,6}\s", body):
            problems.append("contains a markdown heading")
        # Tiny models sometimes dump the style-guide outline into the body.
        if re.search(r"(?i)\b(word\s*count|avoided)\s*:", body) or re.search(
                r"(?i)\*{0,2}\s*(hook|evidence\s*[12]|close)\s*\*{0,2}\s*:", body):
            problems.append("contains outline/scaffold labels")
        return problems

    def unsupported_terms(self, text: str, job: dict, missing: list[str] | None = None) -> list[str]:
        """Numbers and proper nouns in `text` that appear in neither the resume nor the job posting,
        plus any requirement the model itself listed as missing (catches lowercase tool claims)."""
        corpus = " ".join([self.resume_corpus, job.get("jd_text") or "", job.get("company") or "",
                           job.get("title") or "", job.get("location") or ""]).lower()
        corpus_digits = corpus.replace(",", "")
        vocab = set(re.findall(r"[a-z0-9+#]+", corpus))
        bad: list[str] = []
        for num in re.findall(r"\d[\d,.]*", text):
            n = num.replace(",", "").rstrip(".")
            if n and n not in corpus_digits:
                bad.append(num.rstrip("."))
        for m in re.finditer(r"\b[A-Z][A-Za-z0-9+#&./'-]*", text):
            word = m.group(0).rstrip(".'")
            prefix = text[:m.start()].rstrip()
            sentence_start = not prefix or prefix[-1] in ".!?:\n\"—-"
            is_acronym = sum(c.isupper() for c in word) >= 2
            if sentence_start and not is_acronym:
                continue  # can't tell a proper noun from an ordinary sentence opener
            parts = re.findall(r"[a-z0-9+#]+", word.lower())
            if not parts or word.lower() in ALLOWED_CAPS:
                continue
            if not all(p in vocab or p in ALLOWED_CAPS for p in parts):
                bad.append(word)
        resume_low = self.resume_corpus.lower()
        for kw in missing or []:
            k = kw.strip().lower()
            if len(k) >= 3 and k not in resume_low and re.search(rf"(?<!\w){re.escape(k)}(?!\w)", text, re.I):
                bad.append(kw.strip())
        return list(dict.fromkeys(bad))


# Outline labels tiny models paste from the style guide (drop whole line or strip prefix).
_SCAFFOLD_LINE = re.compile(
    r"(?i)^\s*(\*{0,2}\s*)?(hook|evidence\s*[12]?|close|word\s*count|avoided)\s*\*{0,2}\s*:?\s*"
)


def _deferred_letter(stats: list[dict] | None = None) -> tuple[str, list[str], list[dict]]:
    """Placeholder body when only the fallback model is available — no LLM letter call."""
    body = ("Letter deferred — primary model unavailable. "
            "Regenerate this job when the GPU endpoint is up.")
    return body, ["NEEDS_REVIEW: fallback model — letter deferred"], list(stats or [])


def clean_letter(text: str) -> str:
    """Strip salutation/sign-off, # headings, placeholders, and outline labels; join soft-wraps."""
    lines = []
    for ln in text.strip().splitlines():
        s = ln.strip()
        if re.match(r"^#{1,6}\s+", s):
            continue
        if re.match(r"(?i)^(word\s*count|avoided)\s*:", s):
            continue  # meta lines, never prose
        s = PLACEHOLDER_RE.sub("", s)
        s = _SCAFFOLD_LINE.sub("", s)  # "**Hook**: We …" → "We …"
        s = re.sub(r"\s{2,}", " ", s).strip()
        lines.append(s)
    while lines and not lines[0]:
        lines.pop(0)
    while lines and re.match(r"^(dear\b|to whom|subject:|re:)", lines[0].lower()):
        lines.pop(0)
        while lines and not lines[0]:
            lines.pop(0)
    # Strip closing salutations only — never bake a personal name into this pattern.
    while lines and (not lines[-1] or re.match(
            r"^(sincerely|best|regards|thank you|warm regards|respectfully)\b",
            lines[-1].lower())):
        lines.pop()
    paras, buf = [], []
    for ln in lines:
        if not ln:
            if buf:
                paras.append(" ".join(buf))
                buf = []
            continue
        buf.append(ln)
    if buf:
        paras.append(" ".join(buf))
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(paras).strip())


def _avoid_phrases(style_md: str) -> list[str]:
    """DEFAULT_AVOID plus quoted phrases under the style guide's '## Avoid' heading."""
    section = style_md.split("## Avoid", 1)[-1] if "## Avoid" in style_md else ""
    section = section.split("\n## ", 1)[0]
    from_guide = [p.lower() for p in re.findall(r'"([^"]+)"', section)]
    return list(dict.fromkeys([*DEFAULT_AVOID, *from_guide]))
