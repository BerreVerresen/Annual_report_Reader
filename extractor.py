"""AI-powered extraction: plan building, data extraction, and chat guidance.

Optimization: uses text context alongside images, and routes simple pages
to 5-mini while reserving 5.2 for complex extractions.
"""

from __future__ import annotations

import base64
import json
import logging
import uuid
from typing import Callable

from openai import OpenAI

from models import (
    CompanyProfile,
    ExtractionTarget,
    FinancialItem,
    FinancialValue,
    PageInfo,
    PageType,
)
from pdf_processor import PageData

log = logging.getLogger(__name__)

SMART = "gpt-5.2"
MINI = "gpt-5-mini"


def _b64(img: bytes) -> str:
    return base64.b64encode(img).decode()


# ---------------------------------------------------------------------------
# 1.  Build extraction plan  (GPT-5.2, text-only — cheap)
# ---------------------------------------------------------------------------

_PLAN_SYSTEM = """\
You are a financial-data extraction planner.

Given:
- A company profile (name, segments, fiscal year)
- A document map (page-by-page descriptions with text excerpts)

Propose an extraction plan: a list of extraction *targets*.
Each target groups one or more pages that should be sent together to extract
a coherent set of financial data.

Return **only** valid JSON:
{
  "targets": [
    {
      "page_numbers": [9],
      "description": "Group-level key figures (Revenue, EBITDA, ROCE, FCF, Leverage)",
      "segment": "Group",
      "category": "Key Figures",
      "complexity": "simple"
    }
  ]
}

Rules:
- Only include pages that actually contain extractable numbers.
- Group pages that belong together (e.g. a segment's revenue + EBITDA on same slide).
- Use the company's actual segment names.
- category: Key Figures, Income Statement, Balance Sheet, Cash Flow,
  Segment Performance, KPI, Valuation, Capital Structure, Hedging, Other.
- complexity: "simple" if the page has a clean table or a few KPIs in text,
  "complex" if it has charts, waterfall bridges, or dense multi-period data.
- Be thorough — do not miss any page with financial data.
"""


def build_extraction_plan(
    client: OpenAI,
    page_infos: list[PageInfo],
    company: CompanyProfile,
    pages: list[PageData] | None = None,
) -> list[ExtractionTarget]:
    """Let GPT-5.2 propose which pages to extract and how to group them."""
    lines = []
    for p in page_infos:
        line = f"  Page {p.page_number}: [{p.page_type.value}] {p.description}"
        if p.key_metrics_found:
            line += f"  metrics={p.key_metrics_found}"
        if p.segments_mentioned:
            line += f"  segments={p.segments_mentioned}"
        # Add text excerpt if available
        if pages and 0 < p.page_number <= len(pages):
            text = pages[p.page_number - 1].text
            if text:
                line += f"\n    text_excerpt: {text[:150]}"
        lines.append(line)

    doc_map = "\n".join(lines)
    user_msg = (
        f"Company: {company.name}\n"
        f"Segments: {', '.join(company.segments)}\n"
        f"Fiscal year: {company.fiscal_year}\n"
        f"Currency: {company.reporting_currency}\n\n"
        f"Document map:\n{doc_map}"
    )

    resp = client.chat.completions.create(
        model=SMART,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": _PLAN_SYSTEM},
            {"role": "user", "content": user_msg},
        ],
    )
    data = json.loads(resp.choices[0].message.content)
    log.info("Extraction plan: %d targets", len(data.get("targets", [])))
    log.debug("Plan details: %s", json.dumps(data, indent=2)[:1000])

    targets: list[ExtractionTarget] = []
    for t in data.get("targets", []):
        targets.append(ExtractionTarget(
            id=uuid.uuid4().hex[:8],
            page_numbers=t["page_numbers"],
            description=t["description"],
            segment=t.get("segment", "Group"),
            category=t.get("category", "Other"),
            extract=True,
        ))
    return targets


# ---------------------------------------------------------------------------
# 2.  Extract financial data  (5.2 for complex, 5-mini for simple)
# ---------------------------------------------------------------------------

_EXTRACT_SYSTEM = """\
You are a meticulous financial-data extractor.

Given page(s) from a {currency}-denominated report for **{company}** ({fiscal_year}),
extract every financial metric you can read.

Return **only** valid JSON:
{{
  "items": [
    {{
      "metric": "Revenue",
      "category": "Income Statement",
      "segment": "Group",
      "values": {{
        "FY2025": {{"raw": "3.6 bn", "numeric": 3600, "unit": "mn"}},
        "FY2024": {{"raw": "3.5 bn", "numeric": 3500, "unit": "mn"}}
      }},
      "confidence": 0.95
    }}
  ]
}}

Rules:
- **numeric** must be in the SAME unit for all values of a metric (usually millions).
- If the page shows H1/H2 splits, extract halves AND the full-year total.
- Include margins and ratios as separate items (unit "%").
- **segment** must be one of: {segments}, "Group", or "Corporate".
- **category**: Key Figures, Income Statement, Balance Sheet, Cash Flow,
  Segment Performance, KPI, Capital Structure, or Other.
- Do NOT hallucinate. If a value is unclear, set numeric=null, confidence<0.5.
- Extract ALL periods shown (e.g. 2021–2025 if a 5-year chart).
- If no financial data is found, return {{"items": []}}.
"""


def _needs_image(page_num: int, page_infos: list[PageInfo]) -> bool:
    """Decide whether a page needs its image sent for extraction.

    Text-rich pages (tables with clear text, KPI lists) can be extracted
    from text alone — skipping the image saves ~80% of token cost per page.
    """
    for pi in page_infos:
        if pi.page_number == page_num:
            # Charts ALWAYS need images — numbers are in the graphic
            if pi.page_type == PageType.CHART_WITH_DATA:
                return True
            # Text-with-KPIs and qualitative text never need images
            if pi.page_type in (PageType.TEXT_WITH_KPIS, PageType.QUALITATIVE_TEXT):
                return False
            # Financial tables: only need image if text is sparse
            # (handled below by text length check)
            break
    return True  # default: send image to be safe


def _pick_model(target: ExtractionTarget, page_infos: list[PageInfo]) -> str:
    """Route simple pages to 5-mini, complex ones to 5.2."""
    target_pages = set(target.page_numbers)
    for pi in page_infos:
        if pi.page_number in target_pages:
            if pi.page_type in (PageType.CHART_WITH_DATA, PageType.FINANCIAL_TABLE):
                return SMART
    return MINI


def extract_target(
    client: OpenAI,
    pages: list[PageData],
    target: ExtractionTarget,
    company: CompanyProfile,
    page_infos: list[PageInfo] | None = None,
    force_model: str | None = None,
) -> list[FinancialItem]:
    """Extract structured data for a single target."""
    model = force_model or (
        _pick_model(target, page_infos) if page_infos else SMART
    )
    log.info(
        "Extracting target [%s] pages=%s using %s: %s",
        target.id, target.page_numbers, model, target.description,
    )

    system = _EXTRACT_SYSTEM.format(
        currency=company.reporting_currency,
        company=company.name,
        fiscal_year=company.fiscal_year,
        segments=", ".join(company.segments),
    )

    content: list[dict] = [
        {"type": "text", "text": (
            f"Extract all financial data from these page(s).\n"
            f"Context: {target.description}\n"
            f"Expected segment: {target.segment}\n"
            f"Expected category: {target.category}"
        )},
    ]

    # Add text + conditionally image for each page
    for pn in target.page_numbers:
        idx = pn - 1
        if 0 <= idx < len(pages):
            pd = pages[idx]
            send_image = _needs_image(pn, page_infos) if page_infos else True
            # For text-rich pages with enough content, skip the image
            if pd.text and len(pd.text) > 200 and not send_image:
                content.append({
                    "type": "text",
                    "text": f"[Page {pn} — full extracted text]:\n{pd.text}",
                })
                log.info("  Page %d: TEXT-ONLY extraction (saving image tokens)", pn)
            else:
                if pd.text:
                    content.append({
                        "type": "text",
                        "text": f"[Page {pn} extracted text]:\n{pd.text[:500]}",
                    })
                content.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{_b64(pd.img_extract)}"},
                })
                log.info("  Page %d: TEXT+IMAGE extraction", pn)

    resp = client.chat.completions.create(
        model=model,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ],
    )
    raw_response = resp.choices[0].message.content
    log.debug("Raw extraction response (first 500 chars): %s", raw_response[:500])
    data = json.loads(raw_response)

    items: list[FinancialItem] = []
    for raw in data.get("items", []):
        values: dict[str, FinancialValue] = {}
        for period, v in raw.get("values", {}).items():
            if isinstance(v, dict):
                values[period] = FinancialValue(
                    raw=v.get("raw") or "",
                    numeric=v.get("numeric"),
                    unit=v.get("unit") or "",
                )
            else:
                values[period] = FinancialValue(raw=str(v), numeric=None)

        items.append(FinancialItem(
            metric=raw.get("metric", "Unknown"),
            category=raw.get("category", target.category),
            segment=raw.get("segment", target.segment),
            values=values,
            source_page=target.page_numbers[0] if target.page_numbers else 0,
            confidence=raw.get("confidence", 1.0),
        ))

    log.info("  → extracted %d items", len(items))
    return items


def extract_all(
    client: OpenAI,
    pages: list[PageData],
    targets: list[ExtractionTarget],
    company: CompanyProfile,
    page_infos: list[PageInfo] | None = None,
    on_progress: Callable[[int, int, list[FinancialItem]], None] | None = None,
) -> list[FinancialItem]:
    """Run extraction for every enabled target."""
    all_items: list[FinancialItem] = []
    active = [t for t in targets if t.extract]
    log.info("Extracting %d active targets (of %d total)", len(active), len(targets))

    for i, target in enumerate(active):
        try:
            items = extract_target(client, pages, target, company, page_infos)
            all_items.extend(items)
            if on_progress:
                on_progress(i + 1, len(active), items)
        except Exception as e:
            log.error("Failed to extract target %s: %s", target.id, e, exc_info=True)
            if on_progress:
                on_progress(i + 1, len(active), [])

    log.info("Total extracted: %d items", len(all_items))
    return all_items


# ---------------------------------------------------------------------------
# 3.  Chat guidance — adjust plan via natural language  (GPT-5.2)
# ---------------------------------------------------------------------------

_GUIDE_SYSTEM = """\
You help the user adjust a financial-data extraction plan.

Current company: {company} ({fiscal_year})
Segments: {segments}

Current extraction plan:
{plan_text}

Document map:
{doc_map}

The user will give you an instruction.  You may:
1. Answer a question about the document or plan.
2. Suggest modifications to the plan.

Return JSON:
{{
  "response": "<your message to the user>",
  "add_targets": [
    {{"page_numbers": [...], "description": "...", "segment": "...", "category": "..."}}
  ],
  "remove_target_ids": ["<id>", ...],
  "toggle_target_ids": ["<id>", ...]
}}

- add_targets: new targets to add (may be empty list)
- remove_target_ids: targets to delete entirely (may be empty list)
- toggle_target_ids: targets to flip extract on/off (may be empty list)
"""


def chat_guide(
    client: OpenAI,
    message: str,
    targets: list[ExtractionTarget],
    page_infos: list[PageInfo],
    company: CompanyProfile,
    pages: list[PageData] | None = None,
) -> tuple[str, list[ExtractionTarget]]:
    """Process a user chat message and return (reply, updated_targets)."""
    plan_text = "\n".join(
        f"  [{t.id}] pages={t.page_numbers} segment={t.segment} "
        f"category={t.category} extract={t.extract} — {t.description}"
        for t in targets
    )
    doc_map = "\n".join(
        f"  Page {p.page_number}: [{p.page_type.value}] {p.description}"
        for p in page_infos
    )
    system = _GUIDE_SYSTEM.format(
        company=company.name,
        fiscal_year=company.fiscal_year,
        segments=", ".join(company.segments),
        plan_text=plan_text,
        doc_map=doc_map,
    )

    resp = client.chat.completions.create(
        model=SMART,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": message},
        ],
    )
    data = json.loads(resp.choices[0].message.content)

    reply = data.get("response", "")
    updated = list(targets)

    for tid in data.get("toggle_target_ids", []):
        for t in updated:
            if t.id == tid:
                t.extract = not t.extract

    remove_ids = set(data.get("remove_target_ids", []))
    if remove_ids:
        updated = [t for t in updated if t.id not in remove_ids]

    for new in data.get("add_targets", []):
        updated.append(ExtractionTarget(
            id=uuid.uuid4().hex[:8],
            page_numbers=new.get("page_numbers", []),
            description=new.get("description", ""),
            segment=new.get("segment", "Group"),
            category=new.get("category", "Other"),
            extract=True,
        ))

    return reply, updated
