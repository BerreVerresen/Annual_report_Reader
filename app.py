"""
Annual Report Extractor - standalone Streamlit application.

Deploy this folder on its own. Secrets should be configured through Streamlit
settings or environment variables, never committed into the repository.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import streamlit as st
from openai import OpenAI

from consolidator import consolidate
from db import NullStore, build_store
from excel_writer import create_excel
from extractor import build_extraction_plan, chat_guide, extract_all
from models import CompanyProfile
from pdf_processor import PageData, load_pdf, profile_company, scan_all_pages
from persistence import AnnualReportPersistence
from app_secrets import get_secret

st.set_page_config(
    page_title="Annual Report Extractor",
    page_icon=":bar_chart:",
    layout="wide",
)

STEPS = [
    "Upload",
    "Scan & Profile",
    "Review",
    "Plan & Guide",
    "Extract",
    "Export",
]


def get_client() -> OpenAI:
    return OpenAI(api_key=get_secret("OPENAI_API_KEY"))


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _save_run_metadata() -> None:
    run_id = st.session_state.run_id
    if not run_id:
        return
    company = st.session_state.company
    created_at = st.session_state.run_created_at or datetime.now(timezone.utc)
    st.session_state.store.save_run(
        run_id=run_id,
        company=company.name or "Unknown company",
        ticker=(company.ticker or "UNKNOWN").upper(),
        created_at_utc=created_at,
        notes="streamlit_annual_report_extractor",
    )


def _save_uploaded_artifact(filename: str, page_count: int) -> None:
    run_id = st.session_state.run_id
    if not run_id:
        return
    st.session_state.store.save_source_artifact(
        artifact_id=f"{run_id}:uploaded_pdf",
        run_id=run_id,
        artifact_type="uploaded_report_pdf",
        source="reported_pdf",
        path=f"streamlit_upload://{filename}",
        metadata={"page_count": page_count},
    )


def _init() -> None:
    defaults = {
        "step": 0,
        "pdf_bytes": None,
        "uploaded_filename": "",
        "pages": [],
        "page_infos": [],
        "company": CompanyProfile(),
        "targets": [],
        "extracted_items": [],
        "chat_history": [],
        "scan_done": False,
        "plan_done": False,
        "extract_done": False,
        "run_id": "",
        "run_created_at": None,
        "store": build_store(),
        "persistence": None,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value
    if st.session_state.persistence is None:
        st.session_state.persistence = AnnualReportPersistence(st.session_state.store)
    st.session_state.store.ensure_schema()


_init()


with st.sidebar:
    st.title("Steps")
    for i, name in enumerate(STEPS):
        if i < st.session_state.step:
            st.markdown(f"~~{i+1}. {name}~~  :white_check_mark:")
        elif i == st.session_state.step:
            st.markdown(f"**-> {i+1}. {name}**")
        else:
            st.markdown(f"  {i+1}. {name}")

    st.divider()
    if st.session_state.step > 0 and st.button("<- Back"):
        st.session_state.step = max(0, st.session_state.step - 1)
        st.rerun()

    st.divider()
    st.caption("Standalone annual report extractor")
    if isinstance(st.session_state.store, NullStore):
        st.caption("Database: not configured")
    else:
        st.caption("Database: configured")
    if st.session_state.run_id:
        st.caption(f"Run: `{st.session_state.run_id}`")


def step_upload() -> None:
    st.header("Upload Annual Report")
    st.write("Drop a PDF annual report, investor presentation, or earnings release.")

    uploaded = st.file_uploader("Choose PDF", type=["pdf"], key="pdf_upload")
    if uploaded:
        st.session_state.pdf_bytes = uploaded.getvalue()
        st.session_state.uploaded_filename = uploaded.name
        pages = load_pdf(st.session_state.pdf_bytes)
        st.session_state.pages = pages
        if not st.session_state.run_id:
            stem = Path(uploaded.name).stem.upper().replace(" ", "_")
            st.session_state.run_id = f"ARX_{stem}_{_timestamp()}"
            st.session_state.run_created_at = datetime.now(timezone.utc)
        _save_run_metadata()
        _save_uploaded_artifact(uploaded.name, len(pages))
        st.success(f"Loaded **{uploaded.name}** - {len(pages)} pages")

        cols = st.columns(min(5, len(pages)))
        for i, pd in enumerate(pages[:15]):
            cols[i % len(cols)].image(pd.img_display, caption=f"p.{pd.page_num}", width=180)
        if len(pages) > 15:
            st.caption(f"... and {len(pages) - 15} more pages")

        if st.button("Next -> Scan & Profile", type="primary"):
            st.session_state.step = 1
            st.session_state.scan_done = False
            st.rerun()


def step_scan() -> None:
    st.header("Scanning Document")
    pages: list[PageData] = st.session_state.pages
    client = get_client()

    if not st.session_state.scan_done:
        st.subheader("Classifying pages...")
        progress = st.progress(0, text="Starting scan...")
        status_area = st.empty()

        def on_scan(page_num: int, total: int, info) -> None:
            progress.progress(page_num / total, text=f"Page {page_num}/{total}")
            status_area.caption(f"Page {info.page_number}: **{info.page_type.value}** - {info.description}")

        infos = scan_all_pages(client, pages, on_progress=on_scan)
        st.session_state.page_infos = infos
        progress.progress(1.0, text="Scan complete")

        st.subheader("Identifying company...")
        with st.spinner("Analyzing key pages..."):
            company = profile_company(client, pages, infos)
        st.session_state.company = company

        _save_run_metadata()
        st.session_state.persistence.save_page_scan(st.session_state.run_id, infos)

        st.session_state.scan_done = True
        st.rerun()

    company = st.session_state.company
    infos = st.session_state.page_infos

    col1, col2 = st.columns([1, 2])
    with col1:
        st.subheader("Company Profile")
        st.markdown(f"**{company.name}**")
        st.write(f"Fiscal Year: {company.fiscal_year}")
        st.write(f"Reported: {company.reporting_date}")
        st.write(f"Currency: {company.reporting_currency}")
        st.write(f"Segments: {', '.join(company.segments)}")
        if company.ticker:
            st.write(f"Ticker: {company.ticker}")

    with col2:
        st.subheader("Document Map")
        data_pages = [p for p in infos if p.has_financial_data]
        st.write(f"**{len(data_pages)}** pages with financial data out of {len(infos)} total")
        for p in infos:
            icon = {
                "financial_table": ":bar_chart:",
                "text_with_kpis": ":chart_with_upwards_trend:",
                "chart_with_data": ":chart_with_downwards_trend:",
                "title_or_agenda": ":clipboard:",
                "qualitative_text": ":memo:",
                "other": ":page_facing_up:",
            }.get(p.page_type.value, ":page_facing_up:")
            marker = " :star:" if p.has_financial_data else ""
            st.caption(f"{icon} Page {p.page_number}: {p.description}{marker}")

    if st.button("Next -> Review & Edit", type="primary"):
        st.session_state.step = 2
        st.rerun()


def step_review() -> None:
    st.header("Review & Edit")
    st.write("Verify the company profile and document classification. Edit anything that looks off.")

    company = st.session_state.company
    infos = st.session_state.page_infos
    pages: list[PageData] = st.session_state.pages

    st.subheader("Company Profile")
    col1, col2, col3 = st.columns(3)
    with col1:
        company.name = st.text_input("Company Name", value=company.name)
        company.fiscal_year = st.text_input("Fiscal Year", value=company.fiscal_year)
    with col2:
        company.reporting_currency = st.text_input("Currency", value=company.reporting_currency)
        company.reporting_date = st.text_input("Reporting Date", value=company.reporting_date)
    with col3:
        segments_str = st.text_area("Segments (one per line)", value="\n".join(company.segments), height=120)
        company.segments = [s.strip() for s in segments_str.split("\n") if s.strip()]

    st.session_state.company = company

    st.subheader("Pages with Financial Data")
    st.write("Toggle pages on or off for extraction.")

    data_pages = [p for p in infos if p.has_financial_data]
    non_data_pages = [p for p in infos if not p.has_financial_data]

    for p in data_pages:
        col_img, col_info, col_toggle = st.columns([2, 3, 1])
        idx = p.page_number - 1
        with col_img:
            if 0 <= idx < len(pages):
                st.image(pages[idx].img_display, width=250)
                with st.expander("Full size"):
                    st.image(pages[idx].img_extract)
        with col_info:
            st.markdown(f"**Page {p.page_number}** - {p.page_type.value}")
            st.caption(p.description)
            if p.key_metrics_found:
                st.caption(f"Metrics: {', '.join(p.key_metrics_found)}")
        with col_toggle:
            keep = st.checkbox("Include", value=True, key=f"keep_{p.page_number}")
            if not keep:
                p.has_financial_data = False

    with st.expander(f"Other pages ({len(non_data_pages)}) - click to add any missed"):
        for p in non_data_pages:
            col_img, col_info, col_toggle = st.columns([2, 3, 1])
            idx = p.page_number - 1
            with col_img:
                if 0 <= idx < len(pages):
                    st.image(pages[idx].img_display, width=200)
            with col_info:
                st.caption(f"Page {p.page_number}: {p.description}")
            with col_toggle:
                add = st.checkbox("Include", value=False, key=f"add_{p.page_number}")
                if add:
                    p.has_financial_data = True

    st.session_state.page_infos = infos

    if st.button("Next -> Plan Extraction", type="primary"):
        st.session_state.persistence.save_page_scan(st.session_state.run_id, infos)
        st.session_state.step = 3
        st.session_state.plan_done = False
        st.rerun()


def step_plan() -> None:
    st.header("Extraction Plan")
    client = get_client()
    company = st.session_state.company
    infos = st.session_state.page_infos
    pages: list[PageData] = st.session_state.pages

    if not st.session_state.plan_done:
        with st.spinner("Building the extraction plan..."):
            targets = build_extraction_plan(client, infos, company, pages)
        st.session_state.targets = targets
        st.session_state.persistence.save_extraction_plan(st.session_state.run_id, targets)
        st.session_state.plan_done = True
        st.rerun()

    targets = st.session_state.targets
    st.write(f"**{len(targets)} extraction targets** proposed. Toggle or adjust below.")

    for t in targets:
        col_check, col_info, col_pages = st.columns([0.5, 4, 2])
        with col_check:
            t.extract = st.checkbox("Extract", value=t.extract, key=f"target_{t.id}", label_visibility="collapsed")
        with col_info:
            st.markdown(f"**{t.description}**")
            st.caption(f"Segment: {t.segment} | Category: {t.category}")
        with col_pages:
            st.caption(f"Pages: {t.page_numbers}")
            thumb_cols = st.columns(min(3, max(1, len(t.page_numbers))))
            for j, pn in enumerate(t.page_numbers[:3]):
                idx = pn - 1
                if 0 <= idx < len(pages):
                    thumb_cols[j % len(thumb_cols)].image(pages[idx].img_display, width=80)

    st.session_state.targets = targets

    st.divider()
    st.subheader("Guide the Plan")
    st.caption(
        'Type instructions to adjust the plan. Examples: "Also extract the balance sheet on page 28", '
        '"Skip everything related to Recycling", "What data is on page 23?"'
    )

    for msg in st.session_state.chat_history:
        with st.chat_message(msg["role"]):
            st.write(msg["content"])

    user_input = st.chat_input("Adjust the extraction plan...")
    if user_input:
        st.session_state.chat_history.append({"role": "user", "content": user_input})
        with st.spinner("Thinking..."):
            reply, updated_targets = chat_guide(client, user_input, targets, infos, company, pages)
        st.session_state.targets = updated_targets
        st.session_state.persistence.save_extraction_plan(st.session_state.run_id, updated_targets)
        st.session_state.chat_history.append({"role": "assistant", "content": reply})
        st.rerun()

    st.divider()
    active = [t for t in targets if t.extract]
    st.write(f"**{len(active)}** targets selected for extraction.")

    if st.button("Next -> Extract Data", type="primary"):
        st.session_state.persistence.save_extraction_plan(st.session_state.run_id, targets)
        st.session_state.step = 4
        st.session_state.extract_done = False
        st.rerun()


def step_extract() -> None:
    st.header("Extracting Financial Data")
    client = get_client()
    pages: list[PageData] = st.session_state.pages
    targets = st.session_state.targets
    company = st.session_state.company
    page_infos = st.session_state.page_infos

    if not st.session_state.extract_done:
        active = [t for t in targets if t.extract]
        progress = st.progress(0, text="Starting extraction...")
        results_area = st.container()

        def on_extract(cur: int, total: int, items) -> None:
            progress.progress(cur / total, text=f"Target {cur}/{total}")
            with results_area:
                st.caption(f"Extracted {len(items)} items from target {cur}")
                for item in items[:5]:
                    periods = ", ".join(f"{p}: {v.raw}" for p, v in item.values.items())
                    st.text(f"  {item.segment} > {item.metric}: {periods}")

        raw_items = extract_all(client, pages, targets, company, page_infos, on_progress=on_extract)
        all_items = consolidate(raw_items)
        st.session_state.extracted_items = all_items
        st.session_state.persistence.save_provisional_extraction(
            run_id=st.session_state.run_id,
            company=company.name,
            ticker=(company.ticker or "UNKNOWN").upper(),
            items=all_items,
            reporting_currency=company.reporting_currency,
        )
        st.session_state.extract_done = True
        progress.progress(1.0, text="Extraction complete")
        st.rerun()

    extracted = st.session_state.extracted_items
    st.success(f"Extracted **{len(extracted)}** financial metrics.")

    if extracted:
        all_periods: set[str] = set()
        for item in extracted:
            all_periods.update(item.values.keys())
        periods = sorted(all_periods)

        rows = []
        for item in extracted:
            row = {
                "Segment": item.segment,
                "Category": item.category,
                "Metric": item.metric,
            }
            for period in periods:
                fv = item.values.get(period)
                if fv and fv.numeric is not None:
                    row[period] = fv.numeric
                elif fv:
                    row[period] = fv.raw
                else:
                    row[period] = None
            row["Unit"] = next((v.unit for v in item.values.values() if v.unit), "")
            rows.append(row)

        st.dataframe(rows, use_container_width=True, height=400)

    if st.button("Next -> Export to Excel", type="primary"):
        st.session_state.step = 5
        st.rerun()


def step_export() -> None:
    st.header("Export to Excel")
    extracted = st.session_state.extracted_items
    company = st.session_state.company

    if not extracted:
        st.warning("No data extracted yet.")
        return

    st.write(f"**{len(extracted)}** metrics ready for export.")
    st.write(f"Company: {company.name} | FY: {company.fiscal_year}")

    segments = set(item.segment for item in extracted)
    for seg in sorted(segments):
        count = sum(1 for i in extracted if i.segment == seg)
        st.caption(f"  {seg}: {count} metrics")

    excel_bytes = create_excel(extracted, company)
    filename = f"{company.name.replace(' ', '_')}_{company.fiscal_year}_extracted.xlsx"
    st.download_button(
        label=f"Download {filename}",
        data=excel_bytes,
        file_name=filename,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

    st.divider()
    st.caption("You can go back to any step using the sidebar to adjust and re-extract.")


step_fn = [step_upload, step_scan, step_review, step_plan, step_extract, step_export]
step_fn[st.session_state.step]()
