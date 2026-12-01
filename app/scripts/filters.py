"""Rule-based filtering and scoring (cheap, no LLM). Returns (score, skip_reason|None).

Skip reasons are prefixed "filter:" so `--refilter` can re-evaluate them after preference changes.
"""
from __future__ import annotations

import re

from money import to_usd
from store import norm

_YEARS = re.compile(
    r"(\d{1,2})\s*\+?\s*(?:-|to)?\s*(?:\d{1,2})?\s*\+?\s*years?\b[^.\n]{0,40}?experience"
    r"|experience[^.\n]{0,25}?(\d{1,2})\s*\+?\s*years?", re.I)


def _has(term: str, text_n: str) -> bool:
    return f" {norm(term)} " in f" {text_n} "


def min_years_required(jd: str) -> int | None:
    found = [int(a or b) for a, b in _YEARS.findall(jd or "") if (a or b)]
    found = [y for y in found if 0 < y <= 20]
    return min(found) if found else None


class RuleFilter:
    def __init__(self, prefs: dict, resume_skills: list[str]):
        self.p = prefs
        # title_targets is {group: {title: weight}}; flatten to {title: (weight, group)}.
        self.targets = {t: (w, g) for g, titles in prefs["title_targets"].items() for t, w in titles.items()}
        self.skill_res = [re.compile(rf"(?<![\w]){re.escape(s)}(?![\w])", re.I)
                          for s in resume_skills if len(s) >= 2]

    def title_group(self, title: str) -> str:
        """Role group of the highest-weighted matching title target (used as the output sub-folder)."""
        title_n = norm(title)
        hits = [(w, g) for t, (w, g) in self.targets.items() if _has(t, title_n)]
        return max(hits)[1] if hits else "Other"

    def classify_location(self, location: str) -> str:
        """home | remote | remote_foreign | elsewhere | unknown"""
        loc = self.p["locations"]
        n = norm(location)
        if not n:
            return "unknown"
        home = any(_has(t, n) for t in loc["home_area"])
        if home:
            return "home"
        if n in {"united states", "us", "usa", "united states of america"}:
            return "remote"
        if "remote" in n or "anywhere" in n:
            rest = n.replace("remote", "").strip()
            if not rest or any(_has(r, n) for r in loc["remote_ok_regions"]):
                return "remote"
            return "remote_foreign"
        return "elsewhere"

    def score(self, job: dict) -> tuple[float, str | None]:
        p = self.p
        title_n = norm(job["title"])
        company_n = norm(job["company"])
        jd = job.get("jd_text") or ""
        blob_n = norm(f"{job['company']} {job['title']} {jd}")

        if any(_has(c, company_n) for c in p.get("companies_exclude") or []):
            return 0, "filter: company excluded"
        hit = [t for t in p["title_exclude"] if _has(t, title_n)]
        if hit:
            return 0, f"filter: title excludes '{hit[0]}'"
        title_w = max((w for t, (w, _) in self.targets.items() if _has(t, title_n)), default=0)
        if not title_w:
            return 0, "filter: title not targeted"
        hit = [k for k in p["jd_exclude"] if _has(k, blob_n)]
        if hit:
            return 0, f"filter: posting mentions '{hit[0]}'"

        score = float(title_w)

        yrs = min_years_required(jd)
        if yrs is not None and yrs > p["max_years_required"]:
            return 0, f"filter: requires {yrs}+ years"
        if yrs is not None and yrs >= 3:
            score -= 10

        sal = p["salary"]
        # Thresholds are USD; foreign-currency pay is compared at approximate FX.
        cur = job.get("salary_currency")
        lo, hi = to_usd(job.get("salary_min"), cur), to_usd(job.get("salary_max"), cur)
        if hi and hi < sal["hard_floor"]:
            return 0, f"filter: salary max ~${hi:,.0f} < floor"
        if hi and hi < sal["target"]:
            score -= 10
        elif lo and lo >= sal["target"]:
            score += 5

        mission = sum(w for k, w in p["mission_keywords"].items() if _has(k, blob_n))
        score += min(mission, p.get("mission_cap", 30))
        public = job.get("source") == "usajobs" or \
            any(_has(m, company_n) for m in p["public_sector_company_markers"]) or \
            any(_has(m, blob_n) for m in p["public_sector_jd_markers"])
        if public:
            score += p["public_sector_bonus"]
        score += sum(w for c, w in (p.get("companies_boost") or {}).items() if _has(c, company_n))
        score += min(2 * sum(1 for r in self.skill_res if r.search(jd)), 16)

        where = self.classify_location(job.get("location") or "")
        loc = p["locations"]
        if where == "home":
            score += loc["home_bonus"]
        elif where == "remote":
            score += loc["remote_bonus"]
        elif where == "remote_foreign":
            return score, "filter: remote but not open to US"
        elif where == "elsewhere":
            starting = lo or hi
            if not ((starting and starting >= loc["relocate_min_salary"]) or score >= loc["relocate_min_rule_score"]):
                return score, "filter: outside home area without relocate salary/score threshold"
        return round(score, 1), None
