"""Pay parsing and currency handling shared by the pipeline, the private board and the demo.

Pay is stored in its native currency (salary_min/salary_max + salary_currency) so nothing is
silently treated as dollars. Comparisons (hard floor, pay filter, sorting) go through to_usd()
using the static, approximate rates below — good enough for ranking, not for accounting.
"""
from __future__ import annotations

import re

# Approximate USD value of one unit. Update occasionally; only used for filtering and ranking.
FX_TO_USD = {
    "USD": 1.0, "GBP": 1.30, "EUR": 1.12, "CAD": 0.73, "AUD": 0.65, "NZD": 0.60, "SGD": 0.77,
    "INR": 0.012, "CHF": 1.20, "SEK": 0.10, "NOK": 0.095, "DKK": 0.15, "PLN": 0.26,
    "BRL": 0.18, "MXN": 0.053, "ZAR": 0.055, "AED": 0.272,
}
_SYMBOLS = {"US$": "USD", "$": "USD", "£": "GBP", "€": "EUR", "₹": "INR", "C$": "CAD", "CA$": "CAD",
            "A$": "AUD", "AU$": "AUD", "NZ$": "NZD", "S$": "SGD"}
_HOURS_PER_YEAR = 2080
# Annual USD-equivalent bounds; outside this a figure is a bonus/stipend/typo, not base pay.
MIN_ANNUAL_USD, MAX_ANNUAL_USD = 20_000, 600_000

_PRE = r"US\$|CA\$|AU\$|NZ\$|C\$|A\$|S\$|\$|£|€|₹"
_CODE = "|".join(k for k in FX_TO_USD)
_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"


def _amount(i: int) -> str:
    """One amount: [currency] number [k] [currency code]; `i` keeps group names unique."""
    return (rf"(?:(?P<pre{i}>{_PRE}|(?<![A-Za-z]){_CODE})\s?)?(?P<num{i}>{_NUM})\s?(?P<k{i}>[kK]\b)?"
            rf"(?:\s?(?P<post{i}>{_CODE})\b)?")


# "$120-150k", "£55,000 - £65,000", "120,000 - 150,000 SGD", "$15 to $25 per hour", "AUD 150,000"
_PAY = re.compile(rf"(?<![\w.,]){_amount(0)}(?:\s*(?:-|–|—|to)\s*{_amount(1)})?"
                  r"(?P<hr>\+?\s*(?:/|per)\s*(?:hr|hour))?", re.I)
# Amounts introduced by these words, or directly followed by them ("$20,000 signing bonus"), are not base pay.
_BONUS_AFTER = re.compile(r"^\s*(?:(?:annual|performance|sign-on|signing|retention|referral)\s+)*"
                          r"(?:signing|sign-on|bonus|commission|equity|stipend)\b", re.I)
_NOT_BASE = re.compile(r"\b(?:ote|on[- ]target|bonus|commission|equity|stipend|signing|sign-on|referral)\b", re.I)


def _code(tok: str | None) -> str | None:
    if not tok:
        return None
    return _SYMBOLS.get(tok) or (tok.upper() if tok.upper() in FX_TO_USD else None)


_DISPLAY_SYMBOL = {"USD": "$", "GBP": "£", "EUR": "€", "INR": "₹", "CAD": "C$", "AUD": "A$", "NZD": "NZ$", "SGD": "S$"}


def format_pay(lo: float | None, hi: float | None, currency: str | None) -> str:
    """Compact display: '$120k–$150k', '£60k', 'CHF 130k–150k'. Empty string when there's no pay."""
    lo, hi = lo or hi, hi or lo
    if not lo:
        return ""
    cur = (currency or "USD").upper()
    sym = _DISPLAY_SYMBOL.get(cur)
    k = lambda v: f"{v / 1000:.0f}k"  # noqa: E731
    if lo == hi or round(lo / 1000) == round(hi / 1000):
        return f"{sym}{k(lo)}" if sym else f"{cur} {k(lo)}"
    return f"{sym}{k(lo)}–{sym}{k(hi)}" if sym else f"{cur} {k(lo)}–{k(hi)}"


def to_usd(amount: float | None, currency: str | None) -> float | None:
    """Approximate USD value (unknown currencies are assumed USD, matching pre-currency data)."""
    if amount is None:
        return None
    return amount * FX_TO_USD.get((currency or "USD").upper(), 1.0)


def parse_pay(text: str | None) -> tuple[float | None, float | None, str | None]:
    """Extract (low, high, currency) annual base pay from free text.

    Hourly rates are annualised (x2080). A number is only read as pay when a currency marker
    (symbol or ISO code) is attached, so bare numbers such as "401k" or years are ignored.
    Ranges are parsed as a unit, so a suffix written once ("$120-150k") applies to both ends.
    """
    text = text or ""
    found: list[tuple[str, float]] = []
    for m in _PAY.finditer(text):
        if _NOT_BASE.search(text[max(0, m.start() - 28):m.start()]) or _BONUS_AFTER.match(text[m.end():m.end() + 30]):
            continue
        cur = next((c for c in (_code(m.group(g)) for g in ("pre0", "post0", "pre1", "post1")) if c), None)
        if not cur:
            continue
        hourly = bool(m.group("hr"))
        a_k = m.group("k0") or (m.group("k1") if float(m.group("num0").replace(",", "")) < 1000 else None)
        pairs = [(m.group("num0"), a_k)]
        if m.group("num1"):
            pairs.append((m.group("num1"), m.group("k1")))
        for num, k in pairs:
            v = float(num.replace(",", "")) * (1000 if k else 1) * (_HOURS_PER_YEAR if hourly else 1)
            if MIN_ANNUAL_USD <= to_usd(v, cur) <= MAX_ANNUAL_USD:
                found.append((cur, v))
    if not found:
        return None, None, None
    cur = found[0][0]  # first currency mentioned wins; don't mix units
    vals = [v for c, v in found if c == cur]
    return min(vals), max(vals), cur


def annualize(value: float | None, period: str | None) -> float | None:
    """Convert a structured pay figure (yearly/monthly/weekly/hourly) to annual."""
    if value is None:
        return None
    mult = {"hourly": _HOURS_PER_YEAR, "hour": _HOURS_PER_YEAR, "weekly": 52, "week": 52,
            "monthly": 12, "month": 12}.get((period or "").lower(), 1)
    return float(value) * mult
