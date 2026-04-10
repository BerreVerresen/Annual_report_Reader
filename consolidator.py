"""Post-extraction consolidation: deduplicate metrics and normalize periods.

Problem: the same metric often appears on multiple pages with slightly different
names or period labels. This module merges them into a clean, canonical dataset.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict

from models import FinancialItem, FinancialValue

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Period normalization
# ---------------------------------------------------------------------------

_FY_RE = re.compile(r"(?:FY\s*)?(\d{4})", re.IGNORECASE)
_HALF_RE = re.compile(r"(H[12]|1H|2H)\s*(\d{4})", re.IGNORECASE)
_QUARTER_RE = re.compile(r"(Q[1-4])\s*(\d{4})", re.IGNORECASE)


def _normalize_period(raw: str) -> str:
    """Normalize period labels to canonical form: FY2025, H1 2025, Q3 2025."""
    raw = raw.strip()
    # Half-year: H1 2025, 1H2025, H2 2024 → H1 2025
    m = _HALF_RE.search(raw)
    if m:
        half = m.group(1).upper()
        if half.startswith(("1", "2")):
            half = f"H{half[0]}"
        return f"{half} {m.group(2)}"
    # Quarter
    m = _QUARTER_RE.search(raw)
    if m:
        return f"{m.group(1).upper()} {m.group(2)}"
    # Full year: FY2025, FY 2025, 2025, FY25
    m = _FY_RE.search(raw)
    if m:
        year = m.group(1)
        if len(year) == 2:
            year = f"20{year}"
        return f"FY{year}"
    return raw


# ---------------------------------------------------------------------------
# Metric name normalization
# ---------------------------------------------------------------------------

_METRIC_ALIASES: dict[str, str] = {
    # Revenue
    "revenues": "Revenue",
    "total revenue": "Revenue",
    "total revenues": "Revenue",
    "net revenue": "Revenue",
    "turnover": "Revenue",
    "group revenue": "Revenue",
    # EBITDA
    "adj. ebitda": "Adjusted EBITDA",
    "adjusted ebitda": "Adjusted EBITDA",
    "adj ebitda": "Adjusted EBITDA",
    "recurring ebitda": "Recurring EBITDA",
    "rec. ebitda": "Recurring EBITDA",
    # EBIT
    "adj. ebit": "Adjusted EBIT",
    "adjusted ebit": "Adjusted EBIT",
    "recurring ebit": "Recurring EBIT",
    "rec. ebit": "Recurring EBIT",
    "operating profit": "EBIT",
    "operating result": "EBIT",
    # Net income
    "net result": "Net Income",
    "net profit": "Net Income",
    "net income attributable": "Net Income",
    "profit for the period": "Net Income",
    "group net profit": "Net Income",
    # EPS
    "earnings per share": "EPS",
    "basic eps": "EPS",
    "diluted eps": "Diluted EPS",
    "adj. eps": "Adjusted EPS",
    # Cash flow
    "operating cash flow": "Operating Cash Flow",
    "cash flow from operations": "Operating Cash Flow",
    "free cash flow": "Free Cash Flow",
    "fcf": "Free Cash Flow",
    # Margins
    "ebitda margin": "EBITDA Margin",
    "adj. ebitda margin": "Adjusted EBITDA Margin",
    "ebit margin": "EBIT Margin",
    "gross margin": "Gross Margin",
    "net margin": "Net Margin",
    # Balance sheet
    "total assets": "Total Assets",
    "total equity": "Total Equity",
    "shareholders equity": "Shareholders' Equity",
    "shareholders' equity": "Shareholders' Equity",
    "net debt": "Net Debt",
    "net financial debt": "Net Debt",
    # Ratios
    "net debt/ebitda": "Net Debt / EBITDA",
    "leverage": "Net Debt / EBITDA",
    "leverage ratio": "Net Debt / EBITDA",
    "gearing": "Gearing",
    "gearing ratio": "Gearing",
    "roce": "ROCE",
    "return on capital employed": "ROCE",
    "roe": "ROE",
    "return on equity": "ROE",
    # CapEx
    "capital expenditure": "CapEx",
    "capital expenditures": "CapEx",
    "capex": "CapEx",
    # Dividend
    "dividend per share": "Dividend per Share",
    "dps": "Dividend per Share",
    # Working capital
    "working capital": "Working Capital",
    "net working capital": "Net Working Capital",
}


def _normalize_metric(name: str) -> str:
    """Normalize metric name using alias table + basic cleanup."""
    cleaned = name.strip()
    key = cleaned.lower()
    if key in _METRIC_ALIASES:
        return _METRIC_ALIASES[key]
    # Title case if no alias found
    return cleaned


def _dedup_key(item: FinancialItem) -> str:
    """Create a dedup key from segment + normalized metric."""
    return f"{item.segment}||{item.metric}"


# ---------------------------------------------------------------------------
# Main consolidation
# ---------------------------------------------------------------------------

def consolidate(items: list[FinancialItem]) -> list[FinancialItem]:
    """Deduplicate and consolidate extracted financial items.

    1. Normalize period labels (FY2025 vs 2025 vs FY 2025).
    2. Normalize metric names (aliases, casing).
    3. Merge duplicates: same segment + metric → keep highest-confidence values.
    """
    if not items:
        return []

    # Step 1+2: normalize in place
    for item in items:
        item.metric = _normalize_metric(item.metric)
        new_values: dict[str, FinancialValue] = {}
        for period, val in item.values.items():
            norm_period = _normalize_period(period)
            # If two raw periods map to same normalized, keep the one with numeric
            if norm_period in new_values:
                existing = new_values[norm_period]
                if val.numeric is not None and existing.numeric is None:
                    new_values[norm_period] = val
            else:
                new_values[norm_period] = val
        item.values = new_values

    # Step 3: merge duplicates
    groups: dict[str, list[FinancialItem]] = defaultdict(list)
    for item in items:
        groups[_dedup_key(item)].append(item)

    merged: list[FinancialItem] = []
    for key, group in groups.items():
        if len(group) == 1:
            merged.append(group[0])
            continue

        # Merge: pick best value per period (highest confidence, prefer numeric)
        base = max(group, key=lambda x: x.confidence)
        all_values: dict[str, tuple[FinancialValue, float]] = {}
        for item in group:
            for period, val in item.values.items():
                score = item.confidence
                if val.numeric is not None:
                    score += 0.1  # prefer entries with parsed numbers
                if period not in all_values or score > all_values[period][1]:
                    all_values[period] = (val, score)

        combined = FinancialItem(
            metric=base.metric,
            category=base.category,
            segment=base.segment,
            values={p: v for p, (v, _) in all_values.items()},
            source_page=base.source_page,
            confidence=base.confidence,
        )
        merged.append(combined)
        if len(group) > 1:
            log.info("Merged %d duplicates for %s > %s",
                     len(group), base.segment, base.metric)

    # Sort: by segment, then category, then metric
    merged.sort(key=lambda x: (x.segment, x.category, x.metric))

    log.info("Consolidation: %d items → %d items (%d removed)",
             len(items), len(merged), len(items) - len(merged))
    return merged
