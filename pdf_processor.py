"""PDF loading + AI-powered page scanning — hybrid text-first approach.

Strategy:
1. Extract text with PyMuPDF (free, instant).
2. Classify pages locally from text alone — most pages are decidable.
3. Only send images to AI for pages that are image-heavy (charts, scanned).
4. Two image resolutions: 100 DPI for display, 150 DPI for extraction.
"""

from __future__ import annotations

import base64
import json
import logging
import re
from typing import Callable

import fitz  # PyMuPDF
from openai import OpenAI

from models import CompanyProfile, PageInfo, PageType

log = logging.getLogger(__name__)

MINI = "gpt-5-mini"
SMART = "gpt-5.2"
SCAN_BATCH_SIZE = 5


# ---------------------------------------------------------------------------
# PDF → page data
# ---------------------------------------------------------------------------

class PageData:
    """Raw data for a single page: text + images at two resolutions."""
    __slots__ = ("page_num", "text", "img_display", "img_extract")

    def __init__(self, page_num: int, text: str, img_display: bytes, img_extract: bytes):
        self.page_num = page_num
        self.text = text              # raw extracted text
        self.img_display = img_display  # 100 DPI — readable in the UI
        self.img_extract = img_extract  # 150 DPI — sent to vision API


def load_pdf(pdf_bytes: bytes) -> list[PageData]:
    """Load PDF and return per-page text + dual-resolution images."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    pages: list[PageData] = []
    for i, page in enumerate(doc):
        text = page.get_text("text").strip()
        img_display = page.get_pixmap(dpi=100).tobytes("png")
        img_extract = page.get_pixmap(dpi=150).tobytes("png")
        pages.append(PageData(page_num=i + 1, text=text,
                              img_display=img_display, img_extract=img_extract))
    doc.close()
    log.info("Loaded %d pages from PDF", len(pages))
    return pages


def _b64(img: bytes) -> str:
    return base64.b64encode(img).decode()


# ---------------------------------------------------------------------------
# Local text-based classification (no API call)
# ---------------------------------------------------------------------------

_NUMBER_RE = re.compile(r"[\d.,]+\s*(%|mn|bn|million|billion|€|EUR|USD|\bx\b)", re.IGNORECASE)
_TABLE_ROW_RE = re.compile(
    r"[\w\s&.]+\s+[\d.,()-]+\s+[\d.,()-]+",  # "Metric  123  456" pattern
)
_METRIC_KEYWORDS = {
    "revenue", "ebitda", "ebit", "net income", "cash flow", "capex",
    "margin", "roce", "eps", "leverage", "debt", "equity", "assets",
    "liabilities", "working capital", "dividend", "free cash",
    "depreciation", "amortization", "inventories", "receivables",
    "net result", "tax", "operating", "gearing",
}
_SKIP_KEYWORDS = {"glossary", "disclaimer", "forward-looking", "calendar",
                  "subscribe", "investor relations", "roadshow", "upcoming events"}


def _local_classify(pd: PageData) -> PageInfo | None:
    """Classify from text alone. Return None only if genuinely uncertain."""
    text = pd.text
    lower = text.lower()
    word_count = len(text.split())

    # --- Definite skips ---
    if any(kw in lower for kw in _SKIP_KEYWORDS):
        return PageInfo(
            page_number=pd.page_num, page_type=PageType.OTHER,
            description=text[:80].replace("\n", " ") or "Auxiliary page",
            has_financial_data=False,
        )

    # --- Very short text: title/divider or image-heavy ---
    if word_count < 10:
        # Could be a chart page (image-heavy, little text) — needs vision
        if word_count < 4:
            # Almost certainly a section divider
            return PageInfo(
                page_number=pd.page_num, page_type=PageType.TITLE_OR_AGENDA,
                description=text.replace("\n", " ")[:80] or "Section divider",
                has_financial_data=False,
            )
        return None  # might be a chart — let AI decide

    # --- Check for financial content ---
    number_matches = _NUMBER_RE.findall(text)
    metric_hits = [kw for kw in _METRIC_KEYWORDS if kw in lower]
    table_rows = _TABLE_ROW_RE.findall(text)

    # Structured table with numbers
    if len(table_rows) >= 3 and metric_hits:
        return PageInfo(
            page_number=pd.page_num, page_type=PageType.FINANCIAL_TABLE,
            description=text[:100].replace("\n", " "),
            has_financial_data=True,
            key_metrics_found=metric_hits[:15],
        )

    # Text with scattered KPIs
    if len(number_matches) >= 2 and metric_hits:
        return PageInfo(
            page_number=pd.page_num, page_type=PageType.TEXT_WITH_KPIS,
            description=text[:100].replace("\n", " "),
            has_financial_data=True,
            key_metrics_found=metric_hits[:15],
        )

    # Pure qualitative text (lots of words, no numbers)
    if word_count > 30 and len(number_matches) == 0:
        return PageInfo(
            page_number=pd.page_num, page_type=PageType.QUALITATIVE_TEXT,
            description=text[:100].replace("\n", " "),
            has_financial_data=False,
        )

    # Has some numbers but no metric keywords — uncertain
    if number_matches and not metric_hits:
        return None  # could be a chart with data labels

    # Moderate text, no numbers — qualitative
    if word_count > 15:
        return PageInfo(
            page_number=pd.page_num, page_type=PageType.QUALITATIVE_TEXT,
            description=text[:100].replace("\n", " "),
            has_financial_data=False,
        )

    return None  # uncertain


# ---------------------------------------------------------------------------
# Batched AI scanning (vision) — only for pages that need it
# ---------------------------------------------------------------------------

_SCAN_SYSTEM = """\
You classify pages from corporate financial reports or investor presentations.
For EACH page, return a classification.

Return **only** valid JSON:
{
  "pages": [
    {
      "page_number": 1,
      "page_type": "financial_table" | "text_with_kpis" | "chart_with_data" | "title_or_agenda" | "qualitative_text" | "other",
      "description": "<one-line summary>",
      "has_financial_data": true | false,
      "key_metrics_found": ["<metric name>", ...],
      "segments_mentioned": ["<segment name>", ...]
    }
  ]
}
"""


def _scan_batch_vision(client: OpenAI, batch: list[PageData]) -> list[PageInfo]:
    """Classify a batch via vision (100 DPI). Used only for image-heavy pages."""
    content: list[dict] = [
        {"type": "text", "text": (
            f"Classify these {len(batch)} pages. "
            f"Page numbers: {', '.join(str(p.page_num) for p in batch)}"
        )},
    ]
    for pd in batch:
        text_hint = f"\n[Page {pd.page_num} text: {pd.text[:150]}]" if pd.text else ""
        content.append({"type": "text", "text": f"--- Page {pd.page_num} ---{text_hint}"})
        content.append({
            "type": "image_url",
            "image_url": {"url": f"data:image/png;base64,{_b64(pd.img_display)}"},
        })

    resp = client.chat.completions.create(
        model=MINI,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": _SCAN_SYSTEM},
            {"role": "user", "content": content},
        ],
    )
    data = json.loads(resp.choices[0].message.content)

    results: list[PageInfo] = []
    for entry in data.get("pages", []):
        raw_type = entry.get("page_type", "other")
        try:
            ptype = PageType(raw_type)
        except ValueError:
            ptype = PageType.OTHER
        results.append(PageInfo(
            page_number=entry.get("page_number", 0),
            page_type=ptype,
            description=entry.get("description", ""),
            has_financial_data=entry.get("has_financial_data", False),
            key_metrics_found=entry.get("key_metrics_found", []),
            segments_mentioned=entry.get("segments_mentioned", []),
        ))
    return results


def scan_all_pages(
    client: OpenAI,
    pages: list[PageData],
    on_progress: Callable[[int, int, PageInfo], None] | None = None,
) -> list[PageInfo]:
    """Classify every page. Text-first, vision only when needed."""
    infos: dict[int, PageInfo] = {}
    needs_vision: list[PageData] = []

    # Pass 1: local text classification
    for pd in pages:
        local = _local_classify(pd)
        if local:
            infos[pd.page_num] = local
            log.info("Page %d: LOCAL → %s (financial=%s)",
                     pd.page_num, local.page_type.value, local.has_financial_data)
            if on_progress:
                on_progress(pd.page_num, len(pages), local)
        else:
            needs_vision.append(pd)

    log.info("%d/%d classified locally, %d need vision",
             len(infos), len(pages), len(needs_vision))

    # Pass 2: batched vision for uncertain pages
    for i in range(0, len(needs_vision), SCAN_BATCH_SIZE):
        batch = needs_vision[i:i + SCAN_BATCH_SIZE]
        results = _scan_batch_vision(client, batch)
        returned_nums = set()
        for info in results:
            infos[info.page_number] = info
            returned_nums.add(info.page_number)
            if on_progress:
                on_progress(info.page_number, len(pages), info)
        # Fill gaps
        for pd in batch:
            if pd.page_num not in returned_nums:
                fb = PageInfo(page_number=pd.page_num, page_type=PageType.OTHER,
                              description="Unclassified", has_financial_data=False)
                infos[pd.page_num] = fb
                if on_progress:
                    on_progress(pd.page_num, len(pages), fb)

    return [infos[i + 1] for i in range(len(pages)) if (i + 1) in infos]


# ---------------------------------------------------------------------------
# Company profiling  (GPT-5.2)
# ---------------------------------------------------------------------------

_PROFILE_SYSTEM = """\
You are a financial analyst. Given selected pages from an annual report or
investor presentation, identify the company and its reporting structure.

Return **only** valid JSON:
{
  "name": "<company name>",
  "ticker": "<stock ticker or null>",
  "fiscal_year": "<e.g. FY2025>",
  "reporting_date": "<e.g. 20 February 2026>",
  "segments": ["<segment1>", "<segment2>", ...],
  "reporting_currency": "<ISO code, e.g. EUR>",
  "description": "<one sentence about what the company does>"
}

Be precise.  List every distinct *reporting segment* (Business Group level).
"""


def profile_company(
    client: OpenAI,
    pages: list[PageData],
    page_infos: list[PageInfo],
) -> CompanyProfile:
    """Build company profile — prefers text, uses images only for key pages."""
    picks: set[int] = {0}
    for pi in page_infos:
        if pi.segments_mentioned or pi.has_financial_data:
            picks.add(pi.page_number - 1)
    picks_sorted = sorted(picks)[:6]

    # Build content: always include text, only add image for first 2 pages
    content: list[dict] = [
        {"type": "text", "text": "Analyze these pages and build the company profile."},
    ]
    for i, idx in enumerate(picks_sorted):
        pd = pages[idx]
        if pd.text:
            content.append({"type": "text", "text": f"[Page {pd.page_num} text]:\n{pd.text[:400]}"})
        # Only send image for first 2 picks (cover + one data page)
        if i < 2:
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{_b64(pd.img_extract)}"},
            })

    resp = client.chat.completions.create(
        model=SMART,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": _PROFILE_SYSTEM},
            {"role": "user", "content": content},
        ],
    )
    data = json.loads(resp.choices[0].message.content)
    log.info("Company profile: %s", json.dumps(data, indent=2))
    return CompanyProfile(**data)
