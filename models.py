"""Data models for the Annual Report Extractor."""

from __future__ import annotations

from enum import Enum
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Page classification
# ---------------------------------------------------------------------------

class PageType(str, Enum):
    FINANCIAL_TABLE = "financial_table"
    TEXT_WITH_KPIS = "text_with_kpis"
    CHART_WITH_DATA = "chart_with_data"
    TITLE_OR_AGENDA = "title_or_agenda"
    QUALITATIVE_TEXT = "qualitative_text"
    OTHER = "other"


class PageInfo(BaseModel):
    page_number: int
    page_type: PageType = PageType.OTHER
    description: str = ""
    has_financial_data: bool = False
    key_metrics_found: list[str] = Field(default_factory=list)
    segments_mentioned: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Company profile
# ---------------------------------------------------------------------------

class CompanyProfile(BaseModel):
    name: str = ""
    ticker: str | None = None
    fiscal_year: str = ""
    reporting_date: str = ""
    segments: list[str] = Field(default_factory=list)
    reporting_currency: str = "EUR"
    description: str = ""


# ---------------------------------------------------------------------------
# Extraction planning & results
# ---------------------------------------------------------------------------

class ExtractionTarget(BaseModel):
    id: str = ""
    page_numbers: list[int] = Field(default_factory=list)
    description: str = ""
    segment: str = "Group"
    category: str = ""          # Income Statement, Balance Sheet, Cash Flow, KPI, etc.
    extract: bool = True


class FinancialValue(BaseModel):
    raw: str = ""               # original string from the report
    numeric: float | None = None
    unit: str = ""              # "mn", "%", "x", "bn", etc.


class FinancialItem(BaseModel):
    metric: str
    category: str = ""
    segment: str = "Group"
    values: dict[str, FinancialValue] = Field(default_factory=dict)   # period -> value
    source_page: int = 0
    confidence: float = 1.0


class ExtractionResult(BaseModel):
    company: CompanyProfile = Field(default_factory=CompanyProfile)
    targets: list[ExtractionTarget] = Field(default_factory=list)
    items: list[FinancialItem] = Field(default_factory=list)
