from __future__ import annotations

import hashlib
import re
from typing import Iterable

from models import FinancialItem

YEAR_RE = re.compile(r"(19\d{2}|20\d{2}|21\d{2})")
HALF_RE = re.compile(r"\b(H1|H2|1H|2H)\s*-?\s*(19\d{2}|20\d{2}|21\d{2})\b", re.IGNORECASE)
QUARTER_RE = re.compile(r"\b(Q[1-4])\s*-?\s*(19\d{2}|20\d{2}|21\d{2})\b", re.IGNORECASE)


def _stable_id(*parts: object) -> str:
    joined = "|".join(str(part or "") for part in parts)
    return hashlib.md5(joined.encode("utf-8")).hexdigest()


def _segment_name(segment: str | None) -> str | None:
    text = (segment or "").strip()
    if not text or text.lower() in {"group", "corporate"}:
        return None
    return text


def _scope(segment: str | None) -> str:
    return "consolidated" if _segment_name(segment) is None else "segment"


def _basis_from_label(label: str) -> str:
    lower = label.lower()
    if "adjusted" in lower:
        return "adjusted"
    if any(token in lower for token in ["underlying", "organic", "excluding", "excl.", "company defined"]):
        return "company_defined"
    return "reported"


def _statement_from_metric(metric_key: str) -> str:
    if metric_key in {"revenue", "gross_profit", "operating_income", "ebitda", "net_income"}:
        return "income_statement"
    if metric_key in {"cash_and_equivalents", "total_debt"}:
        return "balance_sheet"
    if metric_key in {"operating_cash_flow", "capital_expenditure", "free_cash_flow"}:
        return "cash_flow"
    return "kpi"


def _statement_from_category(category: str | None, metric_key: str) -> str:
    lower = (category or "").lower()
    if "income" in lower:
        return "income_statement"
    if "balance" in lower or "capital structure" in lower:
        return "balance_sheet"
    if "cash" in lower:
        return "cash_flow"
    if "kpi" in lower or "key figures" in lower or "valuation" in lower:
        return "kpi"
    return _statement_from_metric(metric_key)


def _canonical_metric_key(label: str) -> str:
    lower = label.lower().strip()
    if "turnover" in lower or lower in {"revenue", "revenues", "total revenue", "group revenue"}:
        return "revenue"
    if "gross profit" in lower:
        return "gross_profit"
    if "ebitda" in lower:
        return "ebitda"
    if "operating income" in lower or "operating result" in lower or lower == "ebit":
        return "operating_income"
    if "net income" in lower or "net result" in lower or "profit for the period" in lower:
        return "net_income"
    if "cash and cash equivalents" in lower or lower == "cash":
        return "cash_and_equivalents"
    if "total debt" in lower or "financial debt" in lower or "net debt" in lower:
        return "total_debt"
    if "cash flow from operations" in lower or "operating cash flow" in lower:
        return "operating_cash_flow"
    if "capital expenditure" in lower or "capex" in lower:
        return "capital_expenditure"
    if "free cash flow" in lower or lower == "fcf":
        return "free_cash_flow"
    slug = re.sub(r"[^a-z0-9]+", "_", lower).strip("_")
    return slug or "unknown_metric"


def _parse_period(period_label: str) -> tuple[str, int | None, str | None]:
    text = (period_label or "").strip()
    if not text:
        return "FY", None, None
    half_match = HALF_RE.search(text)
    if half_match:
        half, year = half_match.groups()
        return half.upper().replace("1H", "H1").replace("2H", "H2"), int(year), None
    quarter_match = QUARTER_RE.search(text)
    if quarter_match:
        quarter, year = quarter_match.groups()
        return quarter.upper(), int(year), None
    if "LTM" in text.upper() or "TTM" in text.upper():
        year_match = YEAR_RE.search(text)
        return "LTM", int(year_match.group(1)) if year_match else None, None
    year_match = YEAR_RE.search(text)
    if year_match:
        return "FY", int(year_match.group(1)), None
    return "FY", None, None


class AnnualReportPersistence:
    def __init__(self, store):
        self.store = store

    def save_page_scan(self, run_id: str, page_infos: Iterable[object]) -> None:
        records = []
        for page in page_infos:
            records.append(
                {
                    "page_record_id": _stable_id(run_id, "page", page.page_number),
                    "run_id": run_id,
                    "page_number": int(page.page_number),
                    "page_type": str(page.page_type.value),
                    "description": page.description or "",
                    "has_financial_data": bool(page.has_financial_data),
                    "key_metrics_found": list(page.key_metrics_found or []),
                    "segments_mentioned": list(page.segments_mentioned or []),
                    "extraction_included": bool(page.has_financial_data),
                    "metadata": {},
                }
            )
        self.store.save_document_pages(records)

    def save_extraction_plan(self, run_id: str, targets: Iterable[object]) -> None:
        records = []
        for target in targets:
            records.append(
                {
                    "target_id": str(target.id),
                    "run_id": run_id,
                    "description": target.description or "",
                    "segment_name": _segment_name(target.segment),
                    "category": target.category or "Other",
                    "complexity": getattr(target, "complexity", None),
                    "page_numbers": [int(page) for page in list(target.page_numbers or [])],
                    "extract": bool(target.extract),
                    "metadata": {},
                }
            )
        self.store.save_extraction_targets(records)

    def save_provisional_extraction(
        self,
        *,
        run_id: str,
        company: str,
        ticker: str,
        items: Iterable[FinancialItem],
        reporting_currency: str | None = None,
    ) -> None:
        records = []
        for item in items:
            metric_key = _canonical_metric_key(item.metric)
            for period_label, value in item.values.items():
                period_type, fiscal_year, period_end = _parse_period(period_label)
                records.append(
                    {
                        "provisional_row_id": _stable_id(run_id, item.metric, item.category, item.segment, period_label, item.source_page),
                        "run_id": run_id,
                        "source": "reported_pdf",
                        "company": company,
                        "ticker": ticker,
                        "raw_label": item.metric,
                        "statement_type": _statement_from_category(item.category, metric_key),
                        "metric_key": metric_key,
                        "value": float(value.numeric) if value.numeric is not None else None,
                        "currency": reporting_currency,
                        "unit_scale": value.unit or "native",
                        "period_type": period_type,
                        "fiscal_year": fiscal_year,
                        "period_end": period_end,
                        "basis": _basis_from_label(item.metric),
                        "scope": _scope(item.segment),
                        "segment_name": _segment_name(item.segment),
                        "source_locator": {
                            "file_name": "streamlit_annual_report_extractor",
                            "page_number": item.source_page if item.source_page > 0 else None,
                            "notes": value.raw or None,
                            "source_statement": item.category or None,
                        },
                        "review_status": "provisional",
                        "confidence": item.confidence,
                        "metadata": {},
                    }
                )
        self.store.save_provisional_rows(records)
