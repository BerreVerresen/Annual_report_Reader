from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Iterable

import psycopg

from app_secrets import get_secret


class NullStore:
    def ensure_schema(self) -> None:
        return None

    def save_run(self, **kwargs) -> None:
        return None

    def save_source_artifact(self, **kwargs) -> None:
        return None

    def save_document_pages(self, records: Iterable[dict]) -> None:
        return None

    def save_extraction_targets(self, records: Iterable[dict]) -> None:
        return None

    def save_provisional_rows(self, records: Iterable[dict]) -> None:
        return None


class PostgresStore:
    def __init__(self, database_url: str):
        self.database_url = database_url

    def ensure_schema(self) -> None:
        schema_path = Path(__file__).with_name("schema.sql")
        sql = schema_path.read_text(encoding="utf-8")
        with psycopg.connect(self.database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
            conn.commit()

    def save_run(self, *, run_id: str, company: str, ticker: str, created_at_utc: datetime, notes: str | None = None) -> None:
        sql = """
        insert into financial_runs (run_id, company, ticker, created_at_utc, benchmark_ticker, industry_context_ref, notes)
        values (%s, %s, %s, %s, null, null, %s)
        on conflict (run_id) do update set
          company = excluded.company,
          ticker = excluded.ticker,
          created_at_utc = excluded.created_at_utc,
          notes = excluded.notes
        """
        with psycopg.connect(self.database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (run_id, company, ticker, created_at_utc, notes))
            conn.commit()

    def save_source_artifact(self, *, artifact_id: str, run_id: str, artifact_type: str, source: str, path: str, metadata: dict) -> None:
        sql = """
        insert into financial_source_artifacts (artifact_id, run_id, artifact_type, source, path, metadata)
        values (%s, %s, %s, %s, %s, %s::jsonb)
        on conflict (artifact_id) do update set
          run_id = excluded.run_id,
          artifact_type = excluded.artifact_type,
          source = excluded.source,
          path = excluded.path,
          metadata = excluded.metadata
        """
        with psycopg.connect(self.database_url) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (artifact_id, run_id, artifact_type, source, path, json.dumps(metadata)))
            conn.commit()

    def save_document_pages(self, records: Iterable[dict]) -> None:
        rows = list(records)
        if not rows:
            return
        sql = """
        insert into financial_document_pages (
          page_record_id, run_id, page_number, page_type, description, has_financial_data,
          key_metrics_found, segments_mentioned, extraction_included, metadata
        )
        values (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s::jsonb)
        on conflict (run_id, page_number) do update set
          page_record_id = excluded.page_record_id,
          page_type = excluded.page_type,
          description = excluded.description,
          has_financial_data = excluded.has_financial_data,
          key_metrics_found = excluded.key_metrics_found,
          segments_mentioned = excluded.segments_mentioned,
          extraction_included = excluded.extraction_included,
          metadata = excluded.metadata
        """
        with psycopg.connect(self.database_url) as conn:
            with conn.cursor() as cur:
                cur.executemany(
                    sql,
                    [
                        (
                            row["page_record_id"],
                            row["run_id"],
                            row["page_number"],
                            row["page_type"],
                            row["description"],
                            row["has_financial_data"],
                            json.dumps(row["key_metrics_found"]),
                            json.dumps(row["segments_mentioned"]),
                            row["extraction_included"],
                            json.dumps(row.get("metadata", {})),
                        )
                        for row in rows
                    ],
                )
            conn.commit()

    def save_extraction_targets(self, records: Iterable[dict]) -> None:
        rows = list(records)
        if not rows:
            return
        sql = """
        insert into financial_extraction_targets (
          target_id, run_id, description, segment_name, category, complexity, page_numbers, extract, metadata
        )
        values (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s::jsonb)
        on conflict (target_id) do update set
          run_id = excluded.run_id,
          description = excluded.description,
          segment_name = excluded.segment_name,
          category = excluded.category,
          complexity = excluded.complexity,
          page_numbers = excluded.page_numbers,
          extract = excluded.extract,
          metadata = excluded.metadata
        """
        with psycopg.connect(self.database_url) as conn:
            with conn.cursor() as cur:
                cur.executemany(
                    sql,
                    [
                        (
                            row["target_id"],
                            row["run_id"],
                            row["description"],
                            row["segment_name"],
                            row["category"],
                            row.get("complexity"),
                            json.dumps(row["page_numbers"]),
                            row["extract"],
                            json.dumps(row.get("metadata", {})),
                        )
                        for row in rows
                    ],
                )
            conn.commit()

    def save_provisional_rows(self, records: Iterable[dict]) -> None:
        rows = list(records)
        if not rows:
            return
        sql = """
        insert into financial_provisional_rows (
          provisional_row_id, run_id, source, company, ticker, raw_label, statement_type, metric_key,
          value, currency, unit_scale, period_type, fiscal_year, period_end, basis, scope, segment_name,
          source_locator, review_status, confidence, metadata
        )
        values (
          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s::jsonb
        )
        on conflict (provisional_row_id) do update set
          run_id = excluded.run_id,
          source = excluded.source,
          company = excluded.company,
          ticker = excluded.ticker,
          raw_label = excluded.raw_label,
          statement_type = excluded.statement_type,
          metric_key = excluded.metric_key,
          value = excluded.value,
          currency = excluded.currency,
          unit_scale = excluded.unit_scale,
          period_type = excluded.period_type,
          fiscal_year = excluded.fiscal_year,
          period_end = excluded.period_end,
          basis = excluded.basis,
          scope = excluded.scope,
          segment_name = excluded.segment_name,
          source_locator = excluded.source_locator,
          review_status = excluded.review_status,
          confidence = excluded.confidence,
          metadata = excluded.metadata
        """
        with psycopg.connect(self.database_url) as conn:
            with conn.cursor() as cur:
                cur.executemany(
                    sql,
                    [
                        (
                            row["provisional_row_id"],
                            row["run_id"],
                            row["source"],
                            row["company"],
                            row["ticker"],
                            row["raw_label"],
                            row["statement_type"],
                            row["metric_key"],
                            row["value"],
                            row["currency"],
                            row["unit_scale"],
                            row["period_type"],
                            row["fiscal_year"],
                            row["period_end"],
                            row["basis"],
                            row["scope"],
                            row["segment_name"],
                            json.dumps(row["source_locator"]),
                            row["review_status"],
                            row["confidence"],
                            json.dumps(row.get("metadata", {})),
                        )
                        for row in rows
                    ],
                )
            conn.commit()


def build_store():
    database_url = (
        get_secret("SUPABASE_DB_URL")
        or get_secret("DATABASE_URL")
        or get_secret("FINANCIAL_DATABASE_URL")
    )
    if not database_url:
        return NullStore()
    return PostgresStore(database_url)
