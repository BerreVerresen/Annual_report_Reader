"""Write extracted financial data to a styled Excel workbook."""

from __future__ import annotations

import io
from collections import defaultdict

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from models import CompanyProfile, FinancialItem

# ---------------------------------------------------------------------------
# Styling constants
# ---------------------------------------------------------------------------
HEADER_FONT = Font(name="Calibri", bold=True, size=11, color="FFFFFF")
HEADER_FILL = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
SEGMENT_FONT = Font(name="Calibri", bold=True, size=11, color="1F4E79")
SEGMENT_FILL = PatternFill(start_color="D6E4F0", end_color="D6E4F0", fill_type="solid")
NUMBER_FONT = Font(name="Calibri", size=11)
THIN_BORDER = Border(
    bottom=Side(style="thin", color="B0B0B0"),
)


def create_excel(
    items: list[FinancialItem],
    company: CompanyProfile,
) -> bytes:
    """Build an Excel workbook and return it as bytes."""
    wb = Workbook()
    wb.remove(wb.active)  # remove default sheet

    # ------------------------------------------------------------------
    # Collect all periods across every item, sort chronologically
    # ------------------------------------------------------------------
    all_periods: set[str] = set()
    for item in items:
        all_periods.update(item.values.keys())
    periods = _sort_periods(list(all_periods))

    # ------------------------------------------------------------------
    # Group items by segment
    # ------------------------------------------------------------------
    by_segment: dict[str, list[FinancialItem]] = defaultdict(list)
    for item in items:
        by_segment[item.segment].append(item)

    # Ensure "Group" comes first, then alphabetical
    segment_order = sorted(by_segment.keys(), key=lambda s: (s != "Group", s))

    # ------------------------------------------------------------------
    # Sheet 1: All Data (flat table)
    # ------------------------------------------------------------------
    ws_all = wb.create_sheet("All Data")
    headers = ["Segment", "Category", "Metric", "Source Page"] + periods + ["Unit", "Confidence"]
    for col, h in enumerate(headers, 1):
        cell = ws_all.cell(row=1, column=col, value=h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center")

    row = 2
    for seg in segment_order:
        for item in sorted(by_segment[seg], key=lambda x: (x.category, x.metric)):
            ws_all.cell(row=row, column=1, value=item.segment)
            ws_all.cell(row=row, column=2, value=item.category)
            ws_all.cell(row=row, column=3, value=item.metric)
            ws_all.cell(row=row, column=4, value=item.source_page)
            unit = ""
            for ci, period in enumerate(periods):
                fv = item.values.get(period)
                if fv and fv.numeric is not None:
                    cell = ws_all.cell(row=row, column=5 + ci, value=fv.numeric)
                    cell.number_format = '#,##0.0' if isinstance(fv.numeric, float) else '#,##0'
                    if not unit:
                        unit = fv.unit
                elif fv:
                    ws_all.cell(row=row, column=5 + ci, value=fv.raw)
            ws_all.cell(row=row, column=5 + len(periods), value=unit)
            conf_cell = ws_all.cell(row=row, column=6 + len(periods), value=item.confidence)
            conf_cell.number_format = '0%'
            # light border
            for c in range(1, len(headers) + 1):
                ws_all.cell(row=row, column=c).border = THIN_BORDER
            row += 1

    _auto_width(ws_all, headers)

    # ------------------------------------------------------------------
    # One sheet per segment (grouped by category)
    # ------------------------------------------------------------------
    for seg in segment_order:
        sheet_name = seg[:31]  # Excel 31-char limit
        ws = wb.create_sheet(sheet_name)

        # Header row
        seg_headers = ["Category", "Metric"] + periods + ["Unit"]
        for col, h in enumerate(seg_headers, 1):
            cell = ws.cell(row=1, column=col, value=h)
            cell.font = HEADER_FONT
            cell.fill = HEADER_FILL
            cell.alignment = Alignment(horizontal="center")

        seg_items = by_segment[seg]
        by_cat: dict[str, list[FinancialItem]] = defaultdict(list)
        for item in seg_items:
            by_cat[item.category].append(item)

        row = 2
        for cat in sorted(by_cat.keys()):
            # Category sub-header
            cell = ws.cell(row=row, column=1, value=cat)
            cell.font = SEGMENT_FONT
            cell.fill = SEGMENT_FILL
            for c in range(2, len(seg_headers) + 1):
                ws.cell(row=row, column=c).fill = SEGMENT_FILL
            row += 1

            for item in sorted(by_cat[cat], key=lambda x: x.metric):
                ws.cell(row=row, column=1, value="")
                ws.cell(row=row, column=2, value=item.metric)
                unit = ""
                for ci, period in enumerate(periods):
                    fv = item.values.get(period)
                    if fv and fv.numeric is not None:
                        cell = ws.cell(row=row, column=3 + ci, value=fv.numeric)
                        cell.number_format = '#,##0.0' if isinstance(fv.numeric, float) else '#,##0'
                        cell.font = NUMBER_FONT
                        if not unit:
                            unit = fv.unit
                    elif fv:
                        ws.cell(row=row, column=3 + ci, value=fv.raw)
                ws.cell(row=row, column=3 + len(periods), value=unit)
                for c in range(1, len(seg_headers) + 1):
                    ws.cell(row=row, column=c).border = THIN_BORDER
                row += 1
            row += 1  # gap between categories

        _auto_width(ws, seg_headers)

    # ------------------------------------------------------------------
    # Summary sheet (first tab)
    # ------------------------------------------------------------------
    ws_summary = wb.create_sheet("Summary", 0)
    ws_summary.cell(row=1, column=1, value="Company").font = Font(bold=True)
    ws_summary.cell(row=1, column=2, value=company.name)
    ws_summary.cell(row=2, column=1, value="Fiscal Year").font = Font(bold=True)
    ws_summary.cell(row=2, column=2, value=company.fiscal_year)
    ws_summary.cell(row=3, column=1, value="Reporting Date").font = Font(bold=True)
    ws_summary.cell(row=3, column=2, value=company.reporting_date)
    ws_summary.cell(row=4, column=1, value="Currency").font = Font(bold=True)
    ws_summary.cell(row=4, column=2, value=company.reporting_currency)
    ws_summary.cell(row=5, column=1, value="Segments").font = Font(bold=True)
    ws_summary.cell(row=5, column=2, value=", ".join(company.segments))
    ws_summary.cell(row=7, column=1, value="Periods Covered").font = Font(bold=True)
    ws_summary.cell(row=7, column=2, value=", ".join(periods))
    ws_summary.cell(row=8, column=1, value="Total Metrics Extracted").font = Font(bold=True)
    ws_summary.cell(row=8, column=2, value=len(items))
    ws_summary.column_dimensions["A"].width = 22
    ws_summary.column_dimensions["B"].width = 50

    # Write to bytes
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _sort_periods(periods: list[str]) -> list[str]:
    """Best-effort chronological sort of period strings."""
    def _key(p: str) -> tuple:
        # Extract year and half/quarter info for sorting
        import re
        nums = re.findall(r'\d+', p)
        year = int(nums[-1]) if nums else 9999
        # H1 before H2 before FY
        lower = p.lower()
        if "h1" in lower or "1h" in lower:
            sub = 0
        elif "h2" in lower or "2h" in lower:
            sub = 1
        elif "q1" in lower:
            sub = 0
        elif "q2" in lower:
            sub = 1
        elif "q3" in lower:
            sub = 2
        elif "q4" in lower:
            sub = 3
        else:
            sub = 5  # full year last
        return (year, sub)

    return sorted(periods, key=_key)


def _auto_width(ws, headers: list[str]) -> None:
    """Auto-fit column widths (approximation)."""
    for i, h in enumerate(headers, 1):
        col_letter = get_column_letter(i)
        ws.column_dimensions[col_letter].width = max(len(str(h)) + 4, 12)
