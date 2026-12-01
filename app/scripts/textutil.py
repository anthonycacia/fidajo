"""Text hygiene for scraped job fields (names, titles, locations, descriptions).

Sources sometimes hand us HTML entities ("&amp;"), UTF-8 that was decoded as latin-1/cp1252
("MecÃ¡nico", "â€”"), zero-width characters, or non-breaking spaces. Clean once, at ingestion.
"""
from __future__ import annotations

import html
import re
import unicodedata

# cp1252 "continuation" glyphs that appear when UTF-8 bytes 0x80-0x9f were decoded as cp1252.
_CP1252_EXTRA = "\u20ac\u201a\u0192\u201e\u2026\u2020\u2021\u02c6\u2030\u0160\u2039\u0152\u017d" \
                "\u2018\u2019\u201c\u201d\u2022\u2013\u2014\u02dc\u2122\u0161\u203a\u0153\u017e\u0178"
# A UTF-8 lead byte rendered as a latin-1 letter, followed by 1-3 continuation bytes rendered as glyphs.
_MOJIBAKE_RUN = re.compile(rf"[\u00c2-\u00f4][\u0080-\u00bf{_CP1252_EXTRA}]{{1,3}}")
_C1 = re.compile(r"[\u0080-\u009f]")
_INVISIBLE = re.compile(r"[\u200b-\u200f\u2060\ufeff\u00ad]")
_SPACES = re.compile(r"[\u00a0\u2007\u2009\u202f]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _repair_run(m: re.Match) -> str:
    run = m.group(0)
    for enc in ("cp1252", "latin-1"):
        try:
            return run.encode(enc).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    # Undecodable and containing C1 control glyphs = truncated corruption; drop it rather than show junk.
    return "" if _C1.search(run) else run


def fix_text(s: str | None) -> str | None:
    """Entities, mojibake, and invisible characters; whitespace layout is preserved (for descriptions)."""
    if not s:
        return s
    s = html.unescape(s)
    for _ in range(3):  # double-encoded text needs more than one pass; stop once stable
        fixed = _MOJIBAKE_RUN.sub(_repair_run, s)
        if fixed == s:
            break
        s = fixed
    s = _INVISIBLE.sub("", s)
    s = _CONTROL.sub("", _SPACES.sub(" ", s))
    return unicodedata.normalize("NFC", s)


def clean_line(s: str | None) -> str | None:
    """fix_text plus collapsed whitespace: for single-line fields (company, title, location)."""
    s = fix_text(s)
    return re.sub(r"\s+", " ", _C1.sub("", s)).strip() if s else s
